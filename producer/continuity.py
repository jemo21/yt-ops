"""Picture continuity for kids stories (9 Dec 2026).

Why GAF drifted while TIN (Minecraft) did not: a TIN video is a documentary, each picture stands on its own
and nothing has to look the same from one picture to the next. A GAF episode is one continuous story: the
same pot, pond, tied leg and season must hold across 30 pictures. Those pictures are drawn independently
(in parallel through the Batch API) from text alone, with only the cast portraits as shared references,
and each one was reviewed alone, so drift between pictures was invisible to every step.

What this module adds, only for storyboards that carry an episode "bible" (older rows draw exactly as before):

1. The bible, written once by the scriptwriter on the first scene:
     "bible": {"world": "how the whole story world looks (season, weather)",
               "places": {"banyan roots": "where things are in this place"},
               "props":  {"pot": "shape, size next to each cast member, colour, where it stands"}}
   Every scene names its "place" and the "props" it shows. The same bible words go into every prompt, so
   no picture depends on the scriptwriter repeating them perfectly.
2. Shot-to-shot context: each scene says whether it "continues" the previous picture's moment and what
   "change"s. The prompt quotes the previous shot and the change.
3. Pictures as references:
   - a "plate" per place: one picture of the place and its props with no characters, drawn and reviewed
     once per episode and attached to every scene in that place, so the pot is the same pot everywhere;
   - for a scene that continues a moment, the opening picture of that moment, so the camera side, the
     tied leg and the props' positions carry over. The Batch API draws these in a second wave, after the
     opening pictures are back (see batch_pictures.py).
4. The reviewer gets the same bible text and, for a continuing scene, the earlier picture to compare with.
"""
import hashlib
import io
import re
from pathlib import Path

REF_SIZE = 1024  # reference pictures are sent at most this wide: enough for layout and shapes


def bible_of(scenes):
    for sc in scenes or []:
        if isinstance(sc, dict) and isinstance(sc.get("bible"), dict):
            return sc["bible"]
    return {}


def _named(d):
    return {str(k).strip(): str(v).strip() for k, v in (d or {}).items()
            if str(k).strip() and str(v).strip()} if isinstance(d, dict) else {}


def places(bible):
    return _named(bible.get("places"))


def props(bible):
    return _named(bible.get("props"))


def prepare(scenes):
    """Scenes ready to draw. Unchanged without a bible. With one: the bible's world on every scene that gives
    none, and "continues" switched off where a scene is in another place or time than the one before it
    (a writing slip must not make a picture copy the wrong moment)."""
    bible = bible_of(scenes)
    if not bible:
        return scenes
    world = str(bible.get("world") or "").strip()
    out = []
    for i, sc in enumerate(scenes):
        if isinstance(sc, dict) and "clip" not in sc:
            sc = dict(sc)
            if world and not sc.get("world"):
                sc["world"] = world
            if i > 0 and sc.get("continues") is True and _breaks(sc, scenes[i - 1]):
                sc["continues"] = False
        out.append(sc)
    return out


def _breaks(sc, prev):
    if not isinstance(prev, dict):
        return True
    p, q = str(sc.get("place") or "").strip(), str(prev.get("place") or "").strip()
    return bool((p and q and p != q) or (sc.get("time") and prev.get("time") and sc["time"] != prev["time"]))


def place_of(sc, bible):
    p = str(sc.get("place") or "").strip()
    return p if p in places(bible) else ""


def props_in(sc, bible):
    """Bible props this scene shows: the ones it lists plus any the shot names."""
    known = props(bible)
    listed = sc.get("props") or []
    listed = [listed] if isinstance(listed, str) else [str(p).strip() for p in listed]
    shot = str(sc.get("shot") or "").lower()
    return [name for name in known
            if name in listed or re.search(rf"\b{re.escape(name.lower())}\b", shot)]


def drawn(sc):
    return isinstance(sc, dict) and "clip" not in sc and not sc.get("from") and not sc.get("compile")


def anchor_of(scenes, i):
    """Index of the opening picture of the moment scene i continues, or None for a new moment."""
    j = i
    while j > 0 and isinstance(scenes[j], dict) and scenes[j].get("continues") is True:
        j -= 1
    return j if j != i and drawn(scenes[j]) else None


def text(scenes, i):
    """Continuity sentences for scene i's prompt and review ("" without a bible)."""
    bible = bible_of(scenes)
    if not bible:
        return ""
    sc, out = scenes[i], []
    place = place_of(sc, bible)
    if place:
        out.append(f"Place: {place}: {places(bible)[place]}.")
    used = props_in(sc, bible)
    if used:
        out.append("Recurring objects of this story, drawn exactly the same in every picture: "
                   + "; ".join(f"{p}: {props(bible)[p]}" for p in used) + ".")
    change = str(sc.get("change") or "").strip()
    if i > 0 and sc.get("continues") is True:
        prev = scenes[i - 1]
        prev_shot = str(prev.get("shot") or prev.get("prompt") or "").strip() if isinstance(prev, dict) else ""
        out.append("This picture continues the same moment as the previous picture"
                   + (f", which showed: {prev_shot}" if prev_shot else "")
                   + ". Keep the same place, camera side, lighting and time of day, every object's size, shape, "
                     "colour, position and tilt, and every character's look (scarf, anything tied or held)"
                   + (f". Only this changes: {change}." if change else "."))
    elif i > 0 and change:
        out.append(f"This picture starts a new moment: {change}.")
    return " ".join(out)


def key(scenes, i):
    """Short hash of what the bible adds to scene i, so editing the bible redraws the scenes it touches."""
    t = text(scenes, i)
    return hashlib.sha1(t.encode()).hexdigest()[:10] if t else ""


# ---------- plates: one reference picture per place ----------

def plate_specs(scenes, style):
    """{place: (prompt, file name)} for places shown in at least two drawn scenes."""
    bible = bible_of(scenes)
    if not bible:
        return {}
    by_place = {}
    for sc in scenes:
        if drawn(sc) and place_of(sc, bible):
            by_place.setdefault(place_of(sc, bible), []).append(sc)
    out = {}
    for place, scs in by_place.items():
        if len(scs) < 2:
            continue
        used = []
        for sc in scs:
            used += [p for p in props_in(sc, bible) if p not in used]
        world = str(bible.get("world") or "").strip()
        prompt = (f"{style}. A wide, empty establishing view of {place}: {places(bible)[place]}."
                  + (f" Setting: {world}." if world else "")
                  + (" Show these objects clearly, each exactly once: "
                     + "; ".join(f"{p}: {props(bible)[p]}" for p in used) + "." if used else "")
                  + " Soft neutral daylight. Scenery and objects only: no characters, people, animals, "
                    "insects or creatures anywhere (sizes given next to a character are for scale only; "
                    "that character is not in this picture).")
        slug = re.sub(r"[^a-z0-9]+", "-", place.lower()).strip("-")[:30] or "place"
        out[place] = (prompt, f"plate-{slug}-{hashlib.sha1(prompt.encode()).hexdigest()[:8]}.png")
    return out


def plate_scene(prompt, scenes):
    """A scene-like dict so the director can review a plate like any other picture."""
    bible = bible_of(scenes)
    return {"shot": prompt.split(". A wide, empty", 1)[-1].strip(), "cast": [], "extras": [],
            "world": str(bible.get("world") or ""), "must": ["no characters or animals anywhere"]}


PLATE_LABEL = ("Reference picture of this place and its objects (no characters). Copy the place's layout and "
               "each object's shape, size, colour and position from it; do NOT copy its camera angle, framing, "
               "lighting or time of day.")
ANCHOR_LABEL = ("Reference picture: the opening picture of this same moment. Keep its place, camera side, "
                "lighting, objects and the characters' looks; draw the new action described below, not a copy.")


def ref_copy(path, work):
    """A small JPEG copy of a reference picture, named by the source's content so it is stable and never stale."""
    from PIL import Image
    raw = Path(path).read_bytes()
    dest = Path(work) / "refs" / f"{hashlib.sha1(raw).hexdigest()[:16]}.jpg"
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        img.thumbnail((REF_SIZE, REF_SIZE))
        tmp = dest.with_suffix(".tmp")
        img.save(tmp, "JPEG", quality=88)
        tmp.replace(dest)
    return dest


def scene_refs(scenes, i, work, style, picture):
    """[(file, label)] reference pictures for scene i: its place's plate and, when it continues a moment,
    that moment's opening picture. picture(j) returns the file of scene j's picture or None."""
    bible = bible_of(scenes)
    if not bible or not drawn(scenes[i]):
        return []
    out = []
    place = place_of(scenes[i], bible)
    spec = plate_specs(scenes, style).get(place)
    if spec and (Path(work) / spec[1]).exists():
        out.append((ref_copy(Path(work) / spec[1], work), PLATE_LABEL))
    a = anchor_of(scenes, i)
    if a is not None:
        pic = picture(a)
        if pic and Path(pic).exists():
            out.append((ref_copy(pic, work), ANCHOR_LABEL))
    return out


def lint(scenes):
    """Bible problems that stop a render: only a bible the code cannot read. Empty without a bible."""
    bible = bible_of(scenes)
    return [f"bible: {k} must be an object of name: description" for k in ("places", "props")
            if bible and k in bible and not isinstance(bible[k], dict)]


def warnings(scenes):
    """Slips that are drawn around rather than failed (logged): unknown names, a 'continues' across places."""
    bible = bible_of(scenes)
    if not bible:
        return []
    problems = []
    for i, sc in enumerate(scenes):
        if not drawn(sc):
            continue
        p = str(sc.get("place") or "").strip()
        if p and p not in places(bible):
            problems.append(f"scene {i}: place {p!r} is not in the bible's places")
        listed = sc.get("props") or []
        for name in ([listed] if isinstance(listed, str) else listed):
            if str(name).strip() not in props(bible):
                problems.append(f"scene {i}: prop {name!r} is not in the bible's props")
        if i > 0 and sc.get("continues") is True and isinstance(scenes[i - 1], dict):
            prev = scenes[i - 1]
            if p and prev.get("place") and p != str(prev.get("place")).strip():
                problems.append(f"scene {i}: continues the previous moment but is in another place")
            if sc.get("time") and prev.get("time") and sc["time"] != prev["time"]:
                problems.append(f"scene {i}: continues the previous moment but at another time of day")
    return problems
