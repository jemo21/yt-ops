"""Director checks for kids videos.

1. lint(scenes): rules the script must follow before anything is drawn or recorded.
2. shot_prompt(scene): turns a scene into an image prompt that names exactly who may appear.
3. review(image, scene): an AI reviewer looks at a finished picture and says whether it matches
   the shot (right characters, no extra animals, right object counts, nothing anatomically odd).
   The producer redraws a picture that fails, up to two times, before anyone sees it.
"""
import base64
import json
import os
import re

import requests

import continuity

ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
QA_MODEL = os.environ.get("QA_MODEL", "claude-sonnet-5-5")
QA_VERSION = 9  # bump when the review rules change, so every picture is checked again
QA = os.environ.get("VISUAL_QA", "on").lower() != "off"

CAST = ["Gullu", "Jugnu", "Granny Tortoise", "Daadi Kachhua"]
ALIASES = {"Granny": "Granny Tortoise", "Daadi": "Daadi Kachhua"}
# TIN (board value "gta"): the AI art never draws the game's own characters, mobs or logos, or real
# people. Those are shown only through the owner's own gameplay clips (Minecraft usage guidelines).
TIN_CHANNELS = ("gta",)
TIN_BLOCKED = re.compile(
    r"\b(minecraft|mojang|microsoft|creepers?|endermen|enderman|ender dragon|the wither|wither skeleton|villagers?|"
    r"piglins?|ghasts?|the warden|steve|alex|herobrine|notch|markus persson|persson|jeb|jens bergensten|"
    r"bergensten|dinnerbone|rockstar|grand theft auto|logo|logos)\b", re.I)


def tin_blocked(text):
    """Protected names in a TIN picture prompt (empty string = fine)."""
    found = sorted({m.group(0).lower() for m in TIN_BLOCKED.finditer(text or "")})
    return ", ".join(found)


ANIMAL_WORDS = r"\b(frog|bird|birds|squirrel|monkey|cat|dog|rabbit|hare|fish|duck|ducks|cow|goat|peacock|parrot|owl|butterfly|butterflies|bee|bees|snake|crow|mouse|deer|tiger|lion|bear|horse|hen|chicken|insect|insects)\b"


def shot_of(sc):
    return sc.get("shot") or sc.get("prompt", "")


def world_of(sc):
    """A scene's own look of the pond world (a dry summer, a flood, winter fog). It replaces the usual
    green pond for that picture, in the drawing prompt and in the reviewer's check."""
    return str(sc.get("world") or "").strip()


def cast_of(sc):
    names = sc.get("cast")
    if names is None:  # older rows: work out who is named in the shot
        shot = shot_of(sc)
        names = [n for n in CAST if n in shot] + [ALIASES[a] for a in ALIASES
                                                    if re.search(rf"\b{a}\b", shot) and ALIASES[a] not in shot]
    return [ALIASES.get(n, n) for n in names]


def shot_prompt(sc, channel=""):
    """Image prompt: the shot plus a hard rule about who and what may appear."""
    shot = shot_of(sc)
    cast, extras = cast_of(sc), sc.get("extras", [])
    allowed = cast + list(extras)
    if channel in TIN_CHANNELS:
        rule = (("Only these figures or creatures appear: " + ", ".join(allowed) + ". Nothing else alive anywhere."
                 if allowed else "No figures, people or creatures anywhere: places and objects only.") +
                " Any figure is a faceless blocky figure with no facial features. No text, letters, numbers, logos "
                "or interface anywhere, including on screens and signs.")
    elif allowed:
        rule = ("Only these appear in the picture: " + ", ".join(allowed) +
                ". No people, and no other characters, animals, insects or creatures anywhere, not even in the background.")
    else:
        rule = "Scenery only: no people, characters, animals, insects or creatures anywhere."
    when = str(sc.get("time", "")).strip()
    if when:
        rule += f" Time of day: {when}; the light and the sky must clearly show it."
    world = world_of(sc)
    if world:
        rule += f" Setting in this picture: {world}."
    must = must_of(sc)
    if must:
        rule += " These must be exactly true in the picture: " + "; ".join(must) + "."
    return f"{shot}. {rule}"


def must_of(sc):
    """Story facts the picture has to show, e.g. "Gullu is not wearing his red scarf",
    "exactly three pebbles in the bag". The drawing step and the reviewer both use them."""
    must = sc.get("must") or []
    return [must] if isinstance(must, str) else [str(m) for m in must if str(m).strip()]


def without_scarf(sc):
    text = " ".join(must_of(sc)).lower() + " " + shot_of(sc).lower()
    return "scarf" in text and any(w in text for w in ("not wearing", "without his", "no scarf", "lost his scarf", "bare neck"))


def lint(scenes, fmt="long", language="en", channel=""):
    """Problems a script must not have. Returns a list of strings (empty = fine)."""
    problems = []
    if not scenes:
        return ["no scenes"]
    locked = all("say" in s for s in scenes)
    tin = channel in TIN_CHANNELS
    for i, sc in enumerate(scenes):
        if "clip" in sc and not (tin and sc.get("shot")):
            continue
        shot, say = shot_of(sc), sc.get("say", "")
        if tin:  # game-history scenes: no named cast; protected names never reach the image model
            bad = tin_blocked(shot + " " + " ".join(map(str, sc.get("extras", []))))
            if bad:
                problems.append(f"scene {i}: picture brief names {bad} (draw an original, faceless or generic version)")
            if sc.get("cast"):
                problems.append(f"scene {i}: TIN scenes have no cast; put faceless blocky figures in extras")
            limit = 100 if fmt == "sleep" else 60
            if locked and not say.strip():
                problems.append(f"scene {i}: no narration line")
            if locked and len(say.split()) > limit:
                problems.append(f"scene {i}: narration too long for one picture ({len(say.split())} words); split it")
            if not shot:
                problems.append(f"scene {i}: no shot description")
            continue
        if not shot:
            problems.append(f"scene {i}: no shot description")
        if locked and not say.strip():
            problems.append(f"scene {i}: no narration line")
        # Hindi spells out small words (का, की, है, को) as their own words: the same line runs ~1.3x the count
        limit = 80 if language in ("hi", "ur") else 60
        if locked and len(say.split()) > limit:
            problems.append(f"scene {i}: narration too long for one picture ({len(say.split())} words); split it")
        for name in cast_of(sc):
            if name not in CAST:
                problems.append(f"scene {i}: unknown cast member {name!r}")
        if "cast" in sc:  # a character named in the shot but not cast is left out of the picture
            cast = cast_of(sc)
            for name in CAST + list(ALIASES):
                full = ALIASES.get(name, name)
                if re.search(rf"\b{name}\b", shot) and full not in cast:
                    problems.append(f"scene {i}: shot mentions {full} but cast does not list them")
                    break
        animals = set(re.findall(ANIMAL_WORDS, shot.lower()))
        listed = " ".join(sc.get("extras", [])).lower()
        stray = [a for a in animals if a not in listed]
        if stray and "extras" in sc:
            problems.append(f"scene {i}: shot shows {', '.join(stray)} but extras does not list it")
    if not tin:
        problems += continuity.lint(scenes)  # only storyboards with an episode bible
    return problems


REVIEW_RULES = (
        "You are the director of a children's picture-book cartoon. You check one picture at a time against its shot.\n"
        "Cast looks: Gullu is a small grey baby elephant with a red knitted scarf, exactly one trunk and no tusks; Jugnu is a small round "
        "green firefly with striped antennae and a glowing tail; Granny Tortoise is an old tortoise with "
        "round gold glasses.\n"
        "The story world is a green Indian village pond with a banyan tree, lotus leaves, reeds and mango trees. "
        "There are no humans in this world. When a scene gives its own Setting (a dry summer, a flood, winter), that "
        "Setting replaces the green pond look for that picture: then fail lush green grass, lotus leaves or a full pond "
        "if the Setting says they are dried up or gone.\n"
        "First count carefully: how many elephants, fireflies, tortoises, other animals, people, and how many "
        "of each important object (mangoes, glasses, pots), including small ones in trees and the background.\n"
        "Fail the picture only for clear problems a parent or child would notice: a required character "
        "missing; the same character shown twice (two Jugnus, two Gullus); more of an object than the shot or "
        "narration allows (when the story is about one or the last mango, any second mango anywhere, even "
        "hanging on a tree, is a fail); any human or person anywhere, even tiny in the background; an extra animal or creature "
        "that is not allowed; a setting that does not belong to the pond world (desert, cactus, city, snow); "
        "the picture drawn as a sticker, cut-out, circle or card on a plain or white background instead of "
        "a full scene; the wrong number of an important "
        "object (for example more than one mango when the shot says one); an object that looks wrong "
        "(a mango cut open showing orange segments); visible text or letters; a white frame or border; "
        "lighting that clearly contradicts the time of day (bright midday sun when it should be evening or night); "
        "a cast member who looks clearly different from the official design above (different colour, missing "
        "glasses or scarf, tusks on Gullu, wearing clothes such as a shawl, a different species look); an art style that clearly "
        "differs from bright, clean-outlined, saturated 2D picture-book art (watercolour, pencil sketch, muted "
        "washed-out colours); houses, huts, buildings, furniture or an indoor room; "
        "broken anatomy (extra limbs, merged bodies, an elephant with two trunks or two heads, an extra tail, a front leg lifted and curled like an arm so that it looks like a second trunk); "
        "a picture that contradicts the narration: a character's face showing a different feeling from the "
        "one the narration describes (smiling when the line says sad, scared, wobbly or sorry); a character "
        "the narration says is there, speaking or acting who is missing; an action the narration describes "
        "not being shown (both friends eating when it says they ate together); something the story says is "
        "lost or gone still being worn or visible; a count that does not match the story (pebbles, steps, "
        "stars); bright moonlight or daylight when the narration says it is dark. "
        "Ignore small style differences.\n"
        'Reply with your counts in one short line, then the verdict as JSON: {"ok": true or false, "problems": ["short fix instruction", ...]}')


TIN_REVIEW_RULES = (
        "You are the art director of a gaming-history documentary channel drawn in an original voxel style "
        "(everything built from small cubes, clean stylised 3D render). You check one picture at a time against its shot.\n"
        "First count carefully: how many figures/people, creatures and important objects (computers, screens, "
        "trophies, coins) are in the picture, including small ones in the background.\n"
        "Being blocky is expected: never fail a picture just for looking like a block-building game.\n"
        "Fail the picture only for clear problems a viewer would notice: a figure with a visible face (eyes, mouth) "
        "or a realistic human or a recognisable real person; anything that copies a well-known game character, mob "
        "or mascot (for example a green four-legged creature with a frowning face, a tall black creature with purple "
        "eyes, a default player character in a cyan shirt and blue trousers, a big-nosed villager); any logo, "
        "readable text, letters or numbers anywhere, including on screens, signs, boxes and clothes; blood, gore or "
        "graphic violence; a style that is not clean voxel art (flat cartoon, photo, watercolour, pixel sprite); "
        "more or fewer figures, creatures or important objects than the shot allows; objects from the wrong era "
        "(a modern smartphone in a 2009 scene) when the shot gives a time; lighting that clearly contradicts the "
        "time of day; a white frame or border; broken or merged shapes; a picture that does not show what the "
        "narration is about at that moment. Ignore small style differences.\n"
        'Reply with your counts in one short line, then the verdict as JSON: {"ok": true or false, "problems": ["short fix instruction", ...]}')


def review(image_path, sc, style_note="", refs=(), channel="", continuity_note="", earlier=None):
    """Ask a vision model whether the picture matches the shot. Returns (ok, problems).
    continuity_note: the episode bible's words for this scene; earlier: the opening picture of the moment
    this scene continues, to compare against (storyboards with a bible only)."""
    if not (QA and ANTHROPIC_KEY):
        return True, []
    cast, extras = cast_of(sc), sc.get("extras", [])
    # The fixed rules go in a cached system prompt and the cast portraits in a cached prefix, so the
    # 20-30 checks of one video pay full price for them once (Anthropic prompt caching, same answers).
    scene = (
        "Check the LAST picture against the shot.\n"
        f"Shot: {shot_of(sc)}\n"
        f"Narration during this shot: {sc.get('say', '(none)')}\n"
        f"Characters that must appear: {', '.join(cast) or 'none'}\n"
        f"Other animals allowed: {', '.join(extras) or 'none'}\n"
        f"Time of day: {sc.get('time') or 'not specified'}\n"
        f"Setting: {world_of(sc) or 'the usual green village pond'}\n"
        f"Must be exactly true (fail the picture if not): {'; '.join(must_of(sc)) or 'nothing extra'}")
    if continuity_note:
        scene += ("\nContinuity with the rest of the story (fail the picture if a recurring object or the place "
                  "clearly differs from this): " + continuity_note)
    rules = TIN_REVIEW_RULES if channel in TIN_CHANNELS else REVIEW_RULES
    def part(path):
        raw = open(path, "rb").read()
        media = ("image/png" if raw[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg" if raw[:3] == b"\xff\xd8\xff"
                 else "image/webp" if raw[8:12] == b"WEBP" else "image/png")
        return {"type": "image", "source": {"type": "base64", "media_type": media,
                                            "data": base64.b64encode(raw).decode()}}
    content = []
    for r in refs:
        content += [part(r), {"type": "text", "text": "Above: the official design of " +
                              {"gullu": "Gullu", "jugnu": "Jugnu", "daadi": "Granny Tortoise"}.get(
                              os.path.splitext(os.path.basename(str(r)))[0], "a cast member") + " (reference only)."}]
    if content:  # cache the portraits too: the same ones come with most scenes of a video
        content[-1]["cache_control"] = {"type": "ephemeral"}
    if earlier:  # after the cached prefix: it changes from scene to scene
        content += [part(earlier), {"type": "text", "text": (
            "Above: the EARLIER picture of this same moment (reference only). Fail the LAST picture if the place, "
            "camera side, lighting, or any recurring object's size, shape, colour, position or tilt differs from "
            "the earlier picture, or a character's look differs (scarf, which leg is tied, what they hold), except "
            "for what the shot and the change say is different.")}]
    raw = open(image_path, "rb").read()
    data = base64.b64encode(raw).decode()
    media = ("image/png" if raw[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg" if raw[:3] == b"\xff\xd8\xff"
             else "image/webp" if raw[8:12] == b"WEBP" else "image/png")
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=120, headers={
        "x-api-key": ANTHROPIC_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": QA_MODEL, "max_tokens": 600,
              "system": [{"type": "text", "text": rules, "cache_control": {"type": "ephemeral"}}],
              "messages": [{"role": "user", "content": content + [
                  {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}},
                  {"type": "text", "text": scene}]}]})
    r.raise_for_status()
    try:
        import usage
        usage.anthropic("review", QA_MODEL, r.json().get("usage"))
    except Exception:
        pass
    text = "".join(b.get("text", "") for b in r.json().get("content", []))
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return True, []
    try:
        verdict = json.loads(m.group(0))
    except ValueError:
        return True, []
    return bool(verdict.get("ok", True)), [str(p) for p in verdict.get("problems", [])][:5]
