"""Producer: turns one content-board row into a finished video + thumbnail.

Used two ways:
  * by n8n, through the small web API in app.py (POST /produce)
  * by the Claude backup task, from the command line:
        python produce.py --row row.json

Row fields (JSON):
  id, channel, language ("en" | "hi" | "ur"), format ("long" | "short"),
  script (narration text), scene_prompts (list), thumbnail_prompt, style

Each scene in scene_prompts is one of:
  {"prompt": "...", "motion": false}            -> AI still image with slow zoom
  {"prompt": "...", "motion": true}             -> AI image animated by Seedance
  {"clip": "file.mp4", "start": 12}             -> your own gameplay clip from CLIPS_DIR
  {"clip": "auto", "keywords": ["lucia"]}       -> picks a clip whose file name matches
"""
import argparse
import base64
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import requests

import continuity
import director
import parallax
import usage
import thumbs

OUT_DIR = Path(os.environ.get("OUT_DIR", "/data/files"))
CLIPS_DIR = Path(os.environ.get("CLIPS_DIR", "/data/clips"))
MUSIC_DIR = Path(os.environ.get("MUSIC_DIR", "/data/music"))
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")
# Nano Banana 2.1 (GA Oct 2026): half the price of Nano Banana 2 and better character consistency.
# Older model ids found in .env are upgraded here, so the server needs no .env edit.
MODEL_UPGRADES = {"gemini-3.1-flash-image-preview": "gemini-nano-banana-2.1",
                  "gemini-3.1-flash-image": "gemini-nano-banana-2.1",
                  "gemini-3-pro-image-preview": "gemini-nano-banana-2.1"}
IMAGE_MODEL = os.environ.get("IMAGE_MODEL", "gemini-nano-banana-2.1")
THUMB_MODEL = os.environ.get("THUMB_MODEL", "gemini-nano-banana-2.1")
IMAGE_MODEL = MODEL_UPGRADES.get(IMAGE_MODEL, IMAGE_MODEL)
THUMB_MODEL = MODEL_UPGRADES.get(THUMB_MODEL, THUMB_MODEL)
# Scene pictures use Nano Banana 3 from 1 Jan 2027: same price, and in the A/B test (POST /model-test)
# it passed review 12/12 like 2.1 and kept "faceless" figures that 2.1 drew with faces.
# Thumbnails stay on 2.1 (not tested). Set IMAGE_MODEL_KEEP=1 to keep 2.1 for scenes.
if IMAGE_MODEL == "gemini-nano-banana-2.1" and not os.environ.get("IMAGE_MODEL_KEEP"):
    IMAGE_MODEL = "gemini-nano-banana-3"
# Seedance motion shots: three interchangeable providers. The first one with a key is used,
# unless MOTION_PROVIDER names one (openrouter | byteplus | fal | off).
OPENROUTER_KEY = os.environ.get("OPENROUTER_API_KEY", "")
OPENROUTER_VIDEO_MODEL = os.environ.get("OPENROUTER_VIDEO_MODEL", "bytedance/seedance-2.0-fast")
ARK_KEY = os.environ.get("ARK_API_KEY", "")
ARK_BASE_URL = os.environ.get("ARK_BASE_URL", "https://ark.ap-southeast.bytepluses.com/api/v3").rstrip("/")
ARK_VIDEO_MODEL = os.environ.get("ARK_VIDEO_MODEL", "dreamina-seedance-2-0-fast-260128")
FAL_KEY = os.environ.get("FAL_KEY", "")
SEEDANCE_MODEL = os.environ.get("SEEDANCE_MODEL", "bytedance/seedance-2.0/fast/image-to-video")
MOTION_RESOLUTION = os.environ.get("MOTION_RESOLUTION", "480p")


def motion_provider():
    choice = os.environ.get("MOTION_PROVIDER", "").strip().lower()
    keys = {"openrouter": OPENROUTER_KEY, "byteplus": ARK_KEY, "fal": FAL_KEY}
    if choice == "off":
        return None
    if choice in keys:
        return choice if keys[choice] else None
    return next((name for name, key in keys.items() if key), None)
ELEVEN_KEY = os.environ.get("ELEVENLABS_API_KEY", "")
ELEVEN_VOICE = os.environ.get("ELEVENLABS_VOICE_ID", "")
AZURE_KEY = os.environ.get("AZURE_SPEECH_KEY", "")
AZURE_REGION = os.environ.get("AZURE_SPEECH_REGION", "centralindia")
AZURE_VOICES = {"hi": "hi-IN-SwaraNeural", "ur": "ur-PK-UzmaNeural"}
MAX_MOTION_SHOTS = int(os.environ.get("MAX_MOTION_SHOTS", "3"))
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "base")

SIZES = {"long": (1920, 1080, "16:9"), "short": (1080, 1920, "9:16"), "sleep": (1920, 1080, "16:9")}

# The usual look of the pond world. A scene's "world" (a dry summer, a flood) replaces it for that picture.
KIDS_WORLD = ("The story world is a green Indian village pond with a banyan tree, lotus "
              "leaves, reeds and mango trees")
# Matches the official cast portraits in data/files/cast/ (approved 1 Dec 2026).
KIDS_STYLE = ("Bright, warm 2D picture-book illustration with clean outlines, rich friendly colours, "
              "soft glowing light, rounded shapes, original characters, no text. Everyday objects look "
              "like the real thing (a cut mango shows yellow flesh and one flat seed, never orange "
              "segments) and appear only as many times as the scene says. Full-bleed scene that "
              "fills the whole frame edge to edge: no border, no white frame, no rounded corners, "
              "not a sticker or card. " + KIDS_WORLD + ", and there are no humans or people anywhere in it. Always outdoors: no houses, huts, buildings, "
              "furniture or rooms. Characters wear nothing except Gullu's red scarf (unless the scene says he has lost it) "
              "and Granny's round glasses. When a scene gives a number of objects, draw exactly that many")
# TIN (board channel value "gta", kept for old rows): game-history channel, Minecraft first (6 Dec 2026).
# Original voxel art only: never the game's own characters, mobs or logo, never a real person's face.
TIN_STYLE = ("Original voxel-art illustration, a clean stylised 3D render where everything is built from "
             "small cubes: soft global illumination, gentle depth of field, rich but natural colours, cinematic "
             "documentary framing. An original blocky world, not a screenshot of any real game. Any person is a "
             "faceless blocky figure with no eyes, mouth or facial features and plain clothes. No text, letters, "
             "numbers, logos, watermarks or user-interface elements anywhere, including on screens, signs and "
             "books (screens show simple shapes or blocky landscapes). Full-bleed scene that fills the frame: no "
             "border, no white frame. When a scene gives a number of objects, draw exactly that many")
STYLES = {"kids_en": KIDS_STYLE, "kids_hi": KIDS_STYLE, "gta": TIN_STYLE}
TIN_CHANNELS = ("gta",)
# Expanded inside every image prompt so the cast looks the same in every scene.
CHARACTERS = {
    "Gullu": "Gullu (a small grey baby elephant with big pink-lined ears, exactly ONE trunk, NO tusks, and a red knitted scarf; he stands and walks on all four legs like a real elephant and never lifts a front leg like an arm)",
    "Jugnu": "Jugnu (a small round green firefly with big brown eyes, striped antennae and a glowing yellow tail)",
    # English stories call her Granny Tortoise; Hindi-Urdu stories call her Daadi Kachhua.
    "Granny Tortoise": "Granny Tortoise (an old grandmother tortoise with a brown patterned shell and round gold glasses)",
    "Daadi Kachhua": "Daadi Kachhua (an old grandmother tortoise with a brown patterned shell and round gold glasses)",
    "the pond": "the village pond with lotus leaves beside a giant banyan tree",
}


GULLU_NO_SCARF = ("Gullu (a small grey baby elephant with big pink-lined ears, exactly ONE trunk and NO tusks, NOT wearing his red scarf in "
                  "this picture: his neck is bare)")


def expand_cast(prompt, sc=None):
    if sc is not None and director.without_scarf(sc) and "Gullu" in prompt:
        prompt = prompt.replace("Gullu", GULLU_NO_SCARF, 1)
    for name, desc in CHARACTERS.items():
        if name == "the pond" and sc is not None and director.world_of(sc):
            continue  # the scene's own world says how the pond looks (no lotus leaves in a drought)
        if name in prompt and desc not in prompt:
            prompt = prompt.replace(name, desc, 1)
    return prompt
BLOCKED_WORDS = ["disney", "pixar", "naruto", "goku", "pokemon", "pikachu", "marvel",
                 "spider-man", "elsa", "mickey", "peppa", "bluey", "doraemon", "shinchan"]


def log(msg):
    print(f"[producer] {msg}", flush=True)


def run(cmd):
    log(" ".join(str(c) for c in cmd[:6]) + " ...")
    subprocess.run(cmd, check=True, capture_output=True)


def media_duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nw=1:nk=1", str(path)],
                         check=True, capture_output=True, text=True).stdout
    return float(out.strip())


def check_prompt(prompt):
    low = prompt.lower()
    for w in BLOCKED_WORDS:
        if w in low:
            raise ValueError(f"Prompt names protected character or brand '{w}': {prompt[:80]}")


# ---------- generation ----------

def gemini_parts(reply):
    """The parts of Gemini's first candidate, or (None, reason) when the reply has no content
    (blocked, stopped early, empty). Gemini does this now and then; callers retry."""
    cands = reply.get("candidates") or []
    if not cands:
        fb = reply.get("promptFeedback", {})
        return None, f"no candidates ({fb.get('blockReason', 'no reason given')})"
    parts = (cands[0].get("content") or {}).get("parts")
    if not parts:
        return None, f"empty reply (finishReason {cands[0].get('finishReason', '?')})"
    return parts, ""


def image_request(prompt, aspect, refs=(), size=None, edit=False):
    """The request body for one picture. Shared by live drawing and batch_pictures, so a batch draft is
    made from exactly the request a live draw would send."""
    check_prompt(prompt)
    # refs: cast portraits as plain paths; continuity references (a place's plate, the opening picture of
    # the moment) as (path, label) pairs, each sent after its label. Rows without them send exactly what they did.
    def inline(path, mime="image/png"):
        return {"inline_data": {"mime_type": mime, "data": base64.b64encode(Path(path).read_bytes()).decode()}}
    portraits = [r for r in refs if not isinstance(r, tuple)]
    labelled = [r for r in refs if isinstance(r, tuple)]
    parts = [inline(r) for r in portraits]
    if portraits and not edit:
        prompt = ("The " + ("first attached images" if labelled else "attached images") + " are the official "
                  "character designs. Draw any of these characters "
                  "exactly as they look there (same shape, colours and clothes). " + prompt)
    for path, label in labelled:
        parts += [{"text": label}, inline(path, "image/jpeg" if str(path).lower().endswith((".jpg", ".jpeg"))
                                          else "image/png")]
    return {"contents": [{"parts": parts + [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["IMAGE"],
                                 "imageConfig": {"aspectRatio": aspect, **({"imageSize": size} if size else {})}}}


def gemini_image(prompt, aspect, dest, model=IMAGE_MODEL, refs=(), size=None, edit=False):
    """refs: image files the model should copy characters from (keeps the cast on-model).
    edit=True: the first ref is a picture to change, and the prompt says how (no cast preface)."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = image_request(prompt, aspect, refs, size, edit)
    # key in a header, never in the URL: error messages quote the URL and travel to the board and Telegram
    why = ""
    for attempt in range(3):
        r = requests.post(url, headers={"x-goog-api-key": GEMINI_KEY}, json=body, timeout=180)
        if r.status_code == 402:
            raise RuntimeError("Gemini billing: 402 Payment Required (top up or fix billing in Google AI Studio)")
        if r.status_code in (429, 500, 503):
            why = f"HTTP {r.status_code}"
            time.sleep(5 * (attempt + 1))
            continue
        r.raise_for_status()
        reply = r.json()
        parts, why = gemini_parts(reply)
        usage.gemini("image", model, reply, fallback_image=bool(parts))
        for part in parts or []:
            data = part.get("inlineData") or part.get("inline_data")
            if data:
                dest.write_bytes(base64.b64decode(data["data"]))
                return dest
        why = why or "no image in reply"
        log(f"Gemini image: {why}, retrying")
        time.sleep(3)
    raise RuntimeError(f"Gemini returned no image after 3 tries ({why})")


def public_copy(image_path):
    """Copy an image under /files so a video provider can download it."""
    public = OUT_DIR / "tmp_public" / image_path.name
    public.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(image_path, public)
    return f"{PUBLIC_BASE_URL}/files/tmp_public/{public.name}"


def poll(fetch, done, failed, what, tries=90, every=10):
    """Call fetch() every few seconds until done(status) or failed(status)."""
    for _ in range(tries):  # up to ~15 minutes
        time.sleep(every)
        s = fetch()
        if done(s):
            return s
        if failed(s):
            raise RuntimeError(f"{what} failed: {str(s)[:300]}")
    raise TimeoutError(f"{what} took too long")


def seedance_openrouter(image_path, prompt, seconds, aspect, dest):
    headers = {"Authorization": f"Bearer {OPENROUTER_KEY}"}
    data_url = "data:image/png;base64," + base64.b64encode(image_path.read_bytes()).decode()
    body = {"model": OPENROUTER_VIDEO_MODEL, "prompt": prompt, "duration": int(seconds),
            "resolution": MOTION_RESOLUTION, "aspect_ratio": aspect, "generate_audio": False,
            "frame_images": [{"type": "image_url", "image_url": {"url": data_url},
                              "frame_type": "first_frame"}]}
    r = requests.post("https://openrouter.ai/api/v1/videos", json=body, headers=headers, timeout=120)
    r.raise_for_status()
    job_id = r.json()["id"]
    poll(lambda: requests.get(f"https://openrouter.ai/api/v1/videos/{job_id}",
                              headers=headers, timeout=30).json(),
         lambda s: s.get("status") == "completed",
         lambda s: s.get("status") in ("failed", "cancelled", "expired"), "Seedance (OpenRouter)")
    video = requests.get(f"https://openrouter.ai/api/v1/videos/{job_id}/content",
                         headers=headers, timeout=300)
    video.raise_for_status()
    dest.write_bytes(video.content)


def seedance_byteplus(image_path, prompt, seconds, aspect, dest):
    headers = {"Authorization": f"Bearer {ARK_KEY}"}
    body = {"model": ARK_VIDEO_MODEL,
            "content": [{"type": "text", "text": prompt},
                        {"type": "image_url", "role": "first_frame",
                         "image_url": {"url": public_copy(image_path)}}],
            "ratio": aspect, "duration": int(seconds), "resolution": MOTION_RESOLUTION,
            "generate_audio": False, "watermark": False}
    r = requests.post(f"{ARK_BASE_URL}/contents/generations/tasks", json=body,
                      headers=headers, timeout=120)
    r.raise_for_status()
    task_id = r.json()["id"]
    s = poll(lambda: requests.get(f"{ARK_BASE_URL}/contents/generations/tasks/{task_id}",
                                  headers=headers, timeout=30).json(),
             lambda s: s.get("status") == "succeeded",
             lambda s: s.get("status") in ("failed", "cancelled", "expired"), "Seedance (BytePlus)")
    video = requests.get(s["content"]["video_url"], timeout=300)
    video.raise_for_status()
    dest.write_bytes(video.content)


def seedance_fal(image_path, prompt, seconds, aspect, dest):
    headers = {"Authorization": f"Key {FAL_KEY}"}
    body = {"prompt": prompt, "image_url": public_copy(image_path), "duration": str(int(seconds)),
            "resolution": MOTION_RESOLUTION, "aspect_ratio": aspect}
    r = requests.post(f"https://queue.fal.run/{SEEDANCE_MODEL}", json=body,
                      headers=headers, timeout=60)
    r.raise_for_status()
    job = r.json()
    poll(lambda: requests.get(job["status_url"], headers=headers, timeout=30).json(),
         lambda s: s.get("status") == "COMPLETED",
         lambda s: s.get("status") in ("FAILED", "ERROR"), "Seedance (fal)")
    res = requests.get(job["response_url"], headers=headers, timeout=30).json()
    dest.write_bytes(requests.get(res["video"]["url"], timeout=300).content)


SEEDANCE = {"openrouter": seedance_openrouter, "byteplus": seedance_byteplus, "fal": seedance_fal}


def seedance_clip(image_path, prompt, seconds, aspect, dest):
    """Animate one image with Seedance through whichever provider has a key."""
    check_prompt(prompt)
    provider = motion_provider()
    if not provider:
        raise RuntimeError("no motion provider key set")
    seconds = min(max(round(seconds), 4), 10)
    log(f"motion shot via {provider}: {seconds}s {aspect}")
    SEEDANCE[provider](image_path, prompt, seconds, aspect, dest)
    usage.record("motion", f"{provider}:seedance", usage.prices().get("motion_clip_estimate", 0.4), seconds=seconds)
    return dest


TIN_TTS_VOICE = os.environ.get("TIN_TTS_VOICE", "Charon")  # clear, informative documentary voice
TIN_READ = ("Read this aloud in clear, natural English like a friendly documentary narrator telling a "
            "fascinating story: curious, warm, confident, medium pace, never shouting.")
TIN_SHORT_READ = ("Read this aloud in clear, natural English like an energetic gaming-history narrator on a "
                  "short video: lively, quick, punchy pace with tight pauses, never shouting.")
TIN_SLEEP_READ = ("Read this aloud in English like a calm late-night documentary narrator helping someone "
                  "drift off to sleep: slow, soft, low and even, relaxed pauses, no excitement.")


def voice_for(channel, sleep=False, fmt="long"):
    """(voice name, reading style) for Gemini speech, or None for the default engine."""
    if channel in TIN_CHANNELS:
        return TIN_TTS_VOICE, (TIN_SLEEP_READ if sleep else TIN_SHORT_READ if fmt == "short" else TIN_READ)
    return None


def tts(text, language, dest, previous_text="", next_text="", channel="", sleep=False, fmt="long"):
    """previous_text / next_text let ElevenLabs keep one natural flow across scene-by-scene lines."""
    gem = voice_for(channel, sleep, fmt)
    if gem:  # TIN narrates with Gemini speech (owner, 6 Dec 2026)
        return tts_gemini(text, language, dest, previous_text, style=gem[1], voice=gem[0])
    if language == "en":
        body = {"text": text, "model_id": "eleven_multilingual_v2"}
        if previous_text:
            body["previous_text"] = previous_text[-400:]
        if next_text:
            body["next_text"] = next_text[:400]
        r = requests.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{ELEVEN_VOICE}",
            params={"output_format": "mp3_44100_128"},
            headers={"xi-api-key": ELEVEN_KEY},
            json=body, timeout=300)
        if r.ok:  # plan-based: characters are counted, marginal cost is 0 (see prices.json)
            usage.record("voice", "elevenlabs", usage.prices().get("elevenlabs_marginal", 0), characters=len(text))
    elif not (AZURE_KEY and os.environ.get("TTS_HI", "gemini").lower() == "azure"):
        return tts_gemini(text, language, dest, previous_text)
    else:
        voice = AZURE_VOICES[language]
        lang = "hi-IN" if language == "hi" else "ur-PK"
        safe = text.replace("&", "and").replace("<", "").replace(">", "")
        ssml = (f"<speak version='1.0' xml:lang='{lang}'><voice name='{voice}'>"
                f"<prosody rate='-8%'>{safe}</prosody></voice></speak>")
        r = requests.post(
            f"https://{AZURE_REGION}.tts.speech.microsoft.com/cognitiveservices/v1",
            headers={"Ocp-Apim-Subscription-Key": AZURE_KEY,
                     "Content-Type": "application/ssml+xml",
                     "X-Microsoft-OutputFormat": "audio-24khz-96kbitrate-mono-mp3"},
            data=ssml.encode("utf-8"), timeout=300)
    r.raise_for_status()
    dest.write_bytes(r.content)
    return dest


# Owner, 9 Dec 2026: Gemini 3.8 Flash TTS is the only speech model (the preview models retire from 18 Dec).
# No fallback to the old models, so a video never mixes two voices; a failed line fails the render, which
# resumes from the finished lines on the next run.
RETIRED_TTS = {"gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts", "gemini-2.5-pro-preview-tts"}
GEMINI_TTS_MODELS = [m.strip() for m in os.environ.get("GEMINI_TTS_MODELS", "gemini-3.8-flash-tts").split(",")
                     if m.strip() and m.strip() not in RETIRED_TTS] or ["gemini-3.8-flash-tts"]
GEMINI_TTS_VOICE = os.environ.get("GEMINI_TTS_VOICE", "Sulafat")  # warm, gentle storyteller
GEMINI_TTS_TIER = os.environ.get("GEMINI_TTS_TIER", "flex").strip().lower()  # 3.8 only: flex = half price
FLEX_TIMEOUT = 120      # seconds to wait for a half-price reply before paying the standard price
FLEX_PAUSE = 600        # after Flex was busy or slow, use the standard tier this long
_flex_off_until = 0.0
LANG_NAMES = {"hi": "simple, warm Hindi (Hindustani)", "ur": "simple, warm Urdu (Hindustani)"}


def speech_body(model, text, style, voice):
    """Request for one spoken line. Gemini 3.8 takes the reading style beside the text; the preview
    models take it as an instruction in front of the text."""
    if model.startswith("gemini-3.8"):
        return {"contents": [{"role": "user", "parts": [{
                    "text": text, "speech_metadata": {"style": re.sub(r"^Read this aloud\s+", "", style.strip())}}]}],
                "generationConfig": {"responseModalities": ["AUDIO"],
                                     "speechConfig": {"voiceConfig": {"voice": voice}}}}
    return {"contents": [{"parts": [{"text": f"{style.strip()} Say exactly these words and nothing else:\n{text}"}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}}


def speech_post(model, body):
    """One speech request -> (reply, tier). Gemini 3.8 tries half-price Flex first, then standard."""
    global _flex_off_until
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    headers = {"x-goog-api-key": GEMINI_KEY}
    if model.startswith("gemini-3.8") and GEMINI_TTS_TIER == "flex" and time.time() >= _flex_off_until:
        try:
            r = requests.post(url, headers=headers, json={**body, "service_tier": "flex"}, timeout=FLEX_TIMEOUT)
            if r.ok or r.status_code == 402:
                return r, "flex"
            why = f"HTTP {r.status_code}"
        except requests.exceptions.RequestException as e:
            why = type(e).__name__
        _flex_off_until = time.time() + FLEX_PAUSE
        log(f"Gemini speech: Flex not available ({why}), using the standard tier")
    return requests.post(url, headers=headers, json=body, timeout=300), "standard"


def save_speech(audio, dest):
    """Gemini audio bytes -> mp3. 3.8 sends WAV; the preview models send raw 24 kHz 16-bit mono PCM."""
    wav = audio[:4] == b"RIFF"
    raw = dest.with_suffix(".src.wav" if wav else ".pcm")
    raw.write_bytes(audio)
    run(["ffmpeg", "-y", *([] if wav else ["-f", "s16le", "-ar", "24000", "-ac", "1"]), "-i", str(raw),
         "-ac", "1", "-b:a", "128k", str(dest)])
    raw.unlink(missing_ok=True)
    return dest


def tts_gemini(text, language, dest, previous_text="", style=None, voice=None, models=None):
    """Narration with Gemini's speech models, on the same Gemini key as the pictures."""
    style = style or (f"Read this aloud in {LANG_NAMES.get(language, language)} like a loving grandmother telling a "
                      "bedtime story to a small child: calm, slow, soft and warm, with gentle expression.")
    last = None
    for model in models or GEMINI_TTS_MODELS:
        body = speech_body(model, text, style, voice or GEMINI_TTS_VOICE)
        for attempt in range(3):
            r, tier = speech_post(model, body)
            if r.status_code == 402:
                raise RuntimeError("Gemini billing: 402 Payment Required (top up or fix billing in Google AI Studio)")
            if r.status_code in (429, 500, 503):
                last = f"{model}: HTTP {r.status_code}"
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code in (400, 404):  # model name not available on this key: try the next one
                last = f"{model}: HTTP {r.status_code}"
                break
            r.raise_for_status()
            reply = r.json()
            parts, why = gemini_parts(reply)
            usage.gemini("voice", model, reply, tier=tier)
            audio = next((p["inlineData"]["data"] for p in parts or [] if "inlineData" in p), None)
            if not audio:
                last = f"{model}: {why or 'no audio in reply'}"
                log(f"Gemini speech: {last}, retrying")
                time.sleep(3)
                continue
            return save_speech(base64.b64decode(audio), dest)
    raise RuntimeError(f"Gemini speech failed ({last})")


def captions(audio, language, dest):
    from faster_whisper import WhisperModel
    model = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(str(audio), language=language)

    def ts(t):
        h, m = int(t // 3600), int(t % 3600 // 60)
        s, ms = int(t % 60), int((t - int(t)) * 1000)
        return f"{h:02}:{m:02}:{s:02},{ms:03}"

    lines = []
    for i, seg in enumerate(segments, 1):
        lines += [str(i), f"{ts(seg.start)} --> {ts(seg.end)}", seg.text.strip(), ""]
    dest.write_text("\n".join(lines), encoding="utf-8")
    return dest


GAP_SEC = 0.45   # breath between scenes
TAIL_SEC = 1.5   # quiet hold on the last picture


def _srt_time(t):
    h, m = int(t // 3600), int(t % 3600 // 60)
    s, ms = int(t % 60), int(round((t - int(t)) * 1000)) % 1000
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


SLEEP_GAP_SEC = 1.2  # slower breath between lines in sleep videos
SHORT_GAP_SEC = 0.2  # TIN Shorts: tight cuts


def narrate_scenes(scenes, lang, work, channel="", sleep=False, fmt="long"):
    """Record each scene's line on its own (with neighbouring lines as context), so every picture
    lasts exactly as long as its narration. Returns (voice_track, durations, captions_srt)."""
    vdir = work / "voice"
    vdir.mkdir(exist_ok=True)
    says = [sc["say"].strip() for sc in scenes]
    clips, durations = [], []
    for i, say in enumerate(says):
        prev, nxt = " ".join(says[max(0, i - 2):i]), " ".join(says[i + 1:i + 3])
        gem = voice_for(channel, sleep, fmt)
        speaker = (f"gemini:{GEMINI_TTS_MODELS[0]}:{gem[0]}:{hashlib.sha1(gem[1].encode()).hexdigest()[:6]}"
                   if gem else ELEVEN_VOICE)  # model in the key: a new voice model re-records every line
        key = hashlib.sha1(f"{say}|{prev}|{nxt}|{lang}|{speaker}".encode()).hexdigest()[:10]
        mp3 = vdir / f"line_{i:03}_{key}.mp3"
        if not mp3.exists():
            tts(say, lang, mp3, prev, nxt, channel=channel, sleep=sleep, fmt=fmt)
        speech = media_duration(mp3)
        lead = 0.25 if i == 0 else 0.0
        gap = SLEEP_GAP_SEC if sleep else (SHORT_GAP_SEC if gem and fmt == "short" else GAP_SEC)
        dur = lead + speech + (TAIL_SEC if i == len(says) - 1 else gap)
        dur = math.ceil(dur * 30) / 30  # whole video frames, so picture and sound never drift
        wav = vdir / f"line_{i:03}_{key}_{int(dur * 1000)}.wav"
        if not wav.exists():  # speech placed in a block of exactly the scene's length
            run(["ffmpeg", "-y", "-i", str(mp3), "-af",
                 f"adelay={int(lead * 1000)}:all=1,apad=whole_dur={dur:.3f}",
                 "-ar", "44100", "-ac", "1", "-t", f"{dur:.3f}", str(wav)])
        clips.append((wav, lead, speech))
        durations.append(dur)
    key = hashlib.sha1("|".join(str(c[0].name) for c in clips).encode()).hexdigest()[:10]
    voice = work / f"voice-locked-{key}.wav"
    if not voice.exists():
        listing = vdir / f"lines-{key}.txt"
        listing.write_text("".join(f"file '{c[0].resolve()}'\n" for c in clips))
        run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(voice)])

    # Captions come from the script text, timed inside each scene's own speech.
    lines, n, start = [], 1, 0.0
    for (wav, lead, speech), say, dur in zip(clips, says, durations):
        words = say.split()
        chunks = [" ".join(words[k:k + 7]) for k in range(0, len(words), 7)] or [""]
        total_chars = sum(len(c) for c in chunks) or 1
        t = start + lead
        for c in chunks:
            d = speech * len(c) / total_chars
            lines += [str(n), f"{_srt_time(t)} --> {_srt_time(t + d)}", c, ""]
            n += 1
            t += d
        start += dur
    srt = work / f"captions-locked-{key}.srt"
    srt.write_text("\n".join(lines), encoding="utf-8")
    return voice, durations, srt


QA_STATS = {}


def first_draw(sc, style, channel, scenes=None, i=None, work=None, picture=None):
    """(prompt, reference pictures) for a scene's first try. batch_pictures uses the same.
    With the whole storyboard (scenes, i), a storyboard that has an episode bible also gets its
    continuity text and reference pictures (continuity.py); picture(j) finds scene j's picture."""
    base_style, style = style, world_style(style, director.world_of(sc))
    base = f"{style}. {expand_cast(director.shot_prompt(sc, channel), sc)}"
    refs = cast_refs(channel, " ".join(director.cast_of(sc)) + " " + director.shot_of(sc))
    if scenes is not None and i is not None and continuity.bible_of(scenes):
        extra = continuity.text(scenes, i)
        if extra:
            base += " " + extra
        if work is not None:
            refs = refs + continuity.scene_refs(scenes, i, work, plate_style(base_style, scenes),
                                                picture or (lambda j: None))
    return base, refs


def world_style(style, world):
    """The kids style with the usual green pond replaced by a scene's own world (a drought, a flood)."""
    if world and KIDS_WORLD in style:
        style = style.replace(KIDS_WORLD, "The story world is an Indian village pond with a banyan tree. "
                              "In this picture the world looks like this: " + world)
    return style


def plate_style(style, scenes):
    """The style the place plates are drawn in: the bible's world for the whole episode."""
    return world_style(style, str(continuity.bible_of(scenes).get("world") or "").strip())


def scene_picture(work):
    """picture(j) for first_draw at render time: the scene's finished picture."""
    return lambda j: work / f"scene_{j:03}.png"


def review_scene(img, sc, channel, scenes=None, i=None, work=None):
    """The director's review, with the bible text and the moment's opening picture when there are any."""
    refs = cast_refs(channel, " ".join(director.cast_of(sc)) + " " + director.shot_of(sc))
    note, earlier = "", None
    if scenes is not None and i is not None and continuity.bible_of(scenes):
        note = continuity.text(scenes, i)
        a = continuity.anchor_of(scenes, i)
        if a is not None and work is not None and (work / f"scene_{a:03}.png").exists():
            earlier = continuity.ref_copy(work / f"scene_{a:03}.png", work)
    return director.review(img, sc, refs=refs, channel=channel, continuity_note=note, earlier=earlier)


def ensure_plates(scenes, style, aspect, work, channel):
    """Draw (and review) the reference picture of each place the bible names, once per episode."""
    for place, (prompt, name) in continuity.plate_specs(scenes, plate_style(style, scenes)).items():
        dest = work / name
        if dest.exists():
            continue
        fixes = []
        for attempt in range(3):
            ask = prompt if not fixes else prompt + " Fix these problems from the last try: " + "; ".join(fixes)
            tmp = work / (name + ".tmp.png")
            gemini_image(ask, aspect, tmp)
            try:
                ok, fixes = director.review(tmp, continuity.plate_scene(prompt, scenes), channel=channel)
            except Exception as e:
                log(f"plate {place}: review skipped ({e})")
                ok = True
            if ok or attempt == 2:
                tmp.replace(dest)
                log(f"plate {place}: drawn ({attempt + 1} tries{'' if ok else ', review still unhappy'})")
                break
            log(f"plate {place}: redraw: {fixes}")


def use_batch_draft(prompt, aspect, refs, img, work, i):
    """Use the half-price batch draft for this scene if it was made from exactly this request."""
    draft, keyf = work / f"scene_{i:03}.batch.png", work / f"scene_{i:03}.batch.key"
    if not draft.exists():
        return False
    import batch_pictures
    same = keyf.exists() and keyf.read_text().strip() == batch_pictures.request_key(image_request(prompt, aspect, refs))
    if same:
        draft.replace(img)
        log(f"scene {i}: using the batch draft")
    else:
        draft.unlink(missing_ok=True)  # the scene was edited after the batch: draw it fresh
        log(f"scene {i}: batch draft is for an older version of this scene, drawing live")
    keyf.unlink(missing_ok=True)
    return same


def draw_scene(sc, style, aspect, img, channel, work, i, scenes=None):
    """Draw one picture, then let the director's reviewer check it; redraw up to twice if it fails."""
    base, refs = first_draw(sc, style, channel, scenes, i, work, scene_picture(work))
    fixes, verdict = [], {"ok": True, "problems": [], "attempts": 0}
    for attempt in range(3):
        prompt = base if not fixes else base + " Fix these problems from the last try: " + "; ".join(fixes)
        if not (attempt == 0 and use_batch_draft(prompt, aspect, refs, img, work, i)):
            gemini_image(prompt, aspect, img, refs=refs)
        try:
            if scenes is not None and continuity.bible_of(scenes):
                ok, problems = review_scene(img, sc, channel, scenes, i, work)
            else:
                ok, problems = director.review(img, sc, refs=refs, channel=channel)
            QA_STATS["checked"] += 1
        except Exception as e:  # the reviewer being down must never stop a render
            log(f"scene {i}: review skipped ({e})")
            QA_STATS["skipped"] += 1
            QA_STATS["last_error"] = str(e)[:200]
            ok, problems = True, []
        verdict = {"ok": ok, "problems": problems, "attempts": attempt + 1}
        if ok:
            break
        log(f"scene {i}: reviewer asked for a redraw: {problems}")
        fixes = problems
    (work / f"scene_{i:03}.qa-{director.QA_VERSION}.json").write_text(json.dumps(verdict))
    return verdict


def fix_scene(sc, img, work, i, channel, aspect):
    """A scene with "fix": {"ask": "...", "like": [scene numbers]} keeps its picture and has the
    image model change only what "ask" says, copying the "like" scenes of the same video.
    It always edits the picture as it was before the first fix, so repeated tries never drift.
    Cheaper and safer than a redraw: composition, faces and background stay as approved."""
    fix = sc["fix"]
    base = work / f"scene_{i:03}.before-fix.png"
    if not base.exists():
        shutil.copy2(img, base)
    likes = [work / f"scene_{int(n):03}.png" for n in fix.get("like", [])]
    likes = [l for l in likes if l.exists()]
    prompt = ("Edit the FIRST attached picture. Keep everything in it exactly as it is: the same framing, "
              "camera angle, background, lighting, characters, poses, faces and art style. Change only this: "
              + fix["ask"])
    if likes:
        prompt += (" The other attached picture" + ("s show" if len(likes) > 1 else " shows")
                   + " the same characters with this detail drawn correctly; copy that detail from there,"
                   " but keep the first picture's scene.")
    refs = [base] + likes
    fixes, verdict = [], {"ok": True, "problems": [], "attempts": 0}
    for attempt in range(3):
        ask = prompt if not fixes else prompt + " Also fix these problems: " + "; ".join(fixes)
        gemini_image(ask, aspect, img, refs=refs, edit=True)
        try:
            ok, problems = director.review(img, sc, refs=cast_refs(channel, " ".join(director.cast_of(sc)) + " " + director.shot_of(sc)), channel=channel)
            QA_STATS["checked"] += 1
        except Exception as e:
            log(f"scene {i}: review of the fix skipped ({e})")
            QA_STATS["skipped"] += 1
            ok, problems = True, []
        verdict = {"ok": ok, "problems": problems, "attempts": attempt + 1, "fixed": True}
        if ok:
            break
        log(f"scene {i}: fix needs another try: {problems}")
        fixes = problems
    (work / f"scene_{i:03}.qa-{director.QA_VERSION}.json").write_text(json.dumps(verdict))
    for old in [work / f"scene_{i:03}_clean.png", work / f"motion_{i:03}.mp4", *work.glob(f"part_{i:03}_*")]:
        old.unlink(missing_ok=True)
    log(f"scene {i}: picture fixed ({verdict['attempts']} tries, review {'passed' if verdict['ok'] else 'still unhappy'})")
    return verdict


# ---------- rendering ----------

def still_to_clip(image, seconds, w, h, dest):
    frames = max(int(seconds * 30), 30)
    vf = (f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,"
          f"crop={w * 2}:{h * 2},"
          f"zoompan=z='min(zoom+0.0006,1.12)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
          f":d={frames}:s={w}x{h}:fps=30,format=yuv420p")
    run(["ffmpeg", "-y", "-loop", "1", "-i", str(image), "-vf", vf, "-t", f"{seconds:.2f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-an", str(dest)])
    return dest


PARALLAX = os.environ.get("PARALLAX", "on").lower() != "off" and parallax.available()
CAMERA = ("px2" if PARALLAX else "zoom2")  # bump when clip rendering changes


def frame_trim(image):
    """Pixels to cut from each side when the model drew a white frame or rounded white corners.
    Walks inward along each corner's diagonal until the picture starts; 0 when there's no frame."""
    import cv2
    img = cv2.imread(str(image))
    if img is None:
        return 0
    h, w = img.shape[:2]
    limit = int(min(h, w) * 0.15)
    hits = []
    for cx, cy, dx, dy in ((0, 0, 1, 1), (w - 1, 0, -1, 1), (0, h - 1, 1, -1), (w - 1, h - 1, -1, -1)):
        t = 0
        while t < limit and img[cy + dy * t, cx + dx * t].min() > 225:
            t += 1
        hits.append(t)
    framed = sorted(hits)[1]  # at least three corners must be white, so one cloud can't fool it
    return framed + 6 if framed > 2 else 0


def clean_picture(img, work, i):
    """Copy of the scene picture with any white frame trimmed off, plus the trim as a fraction."""
    trim = frame_trim(img)
    if not trim:
        return img, (0.0, 0.0)
    import cv2
    pic = cv2.imread(str(img))
    h, w = pic.shape[:2]
    # keyed to this exact picture: a redrawn picture never reuses an old trimmed copy
    out = work / f"scene_{i:03}_clean_{hashlib.sha1(img.read_bytes()).hexdigest()[:10]}.png"
    if not out.exists():
        cv2.imwrite(str(out), pic[trim:h - trim, trim:w - trim])
    log(f"scene {i}: trimmed a {trim}px white frame")
    return out, (trim / w, trim / h)


def still_scene(image, seconds, w, h, dest, seed="", index=0):
    """Still picture -> clip. Parallax camera when the depth model is installed, else slow zoom."""
    if PARALLAX:
        try:
            moves = parallax.MOVES
            start = int(hashlib.sha1(str(seed).encode()).hexdigest(), 16) % len(moves)
            # rotate through the moves so two scenes in a row never move the same way
            return parallax.render(image, seconds, w, h, dest, move=moves[(start + index) % len(moves)])
        except Exception as e:
            log(f"parallax failed, using slow zoom: {e}")
    return still_to_clip(image, seconds, w, h, dest)


def video_to_clip(video, seconds, w, h, dest, start=0.0, trim=(0.0, 0.0)):
    fx, fy = trim  # cut a white frame the source picture had (fraction of width, height)
    pre = f"crop=iw*{1 - 2 * fx:.4f}:ih*{1 - 2 * fy:.4f}," if fx or fy else ""
    vf = (f"{pre}scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
          f"fps=30,format=yuv420p")
    # loop short source clips so they always fill the slot
    run(["ffmpeg", "-y", "-stream_loop", "-1", "-ss", str(start), "-i", str(video),
         "-vf", vf, "-t", f"{seconds:.2f}", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "23", "-an", str(dest)])
    return dest


def pick_clip(scene, rid, i):
    """Choose a gameplay clip by keywords in its file name, e.g. lucia_beach_01.mp4."""
    clips = sorted(CLIPS_DIR.rglob("*.mp4"))
    if not clips:
        if scene.get("shot"):
            return None
        raise FileNotFoundError(f"No gameplay clips in {CLIPS_DIR}")
    words = [k.lower() for k in scene.get("keywords", [])]
    matches = [c for c in clips if any(k in c.name.lower() for k in words)]
    if not matches:
        if scene.get("shot"):  # TIN: no matching footage yet, draw the scene's own shot instead
            return None
        matches = clips
    return matches[(sum(map(ord, rid)) + i) % len(matches)]


def pick_music(channel):
    folder = MUSIC_DIR / channel
    tracks = sorted(folder.glob("*.mp3")) if folder.exists() else []
    return tracks[int(time.time()) % len(tracks)] if tracks else None


# Burned-in captions: "short" (default) = only on Shorts, where parents scroll muted; "all"; "none".
# Every video also gets the exact script as a separate YouTube caption track (CC), uploaded by n8n.
BURN_CAPTIONS = os.environ.get("BURN_CAPTIONS", "short").strip().lower()


def burn_captions_for(fmt):
    return BURN_CAPTIONS == "all" or (BURN_CAPTIONS == "short" and fmt == "short")


def srt_to_ass(srt, w, h):
    """Captions laid out in real pixels of this video. An SRT is drawn on a hidden 384x288 canvas that
    libass fits inside the frame, which pushes 'top' and 'bottom' text towards the middle of a tall Short."""
    if w > h:   # wide: small line at the bottom edge
        size, align, margin = round(h * 0.040), 2, round(h * 0.045)
    else:       # Short: top of the frame, below YouTube's top icons; characters stand in the lower half
        size, align, margin = round(w * 0.042), 8, round(h * 0.085)
    head = ("[Script Info]\nScriptType: v4.00+\n"
            f"PlayResX: {w}\nPlayResY: {h}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
            "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, "
            "Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: Default,Noto Sans,{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,"
            f"{max(2, size // 14)},0,{align},{round(w * 0.08)},{round(w * 0.08)},{margin},1\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")

    def t(stamp):  # 00:01:02,345 -> 0:01:02.34
        hh, mm, rest = stamp.strip().split(":")
        sec, ms = rest.split(",")
        return f"{int(hh)}:{mm}:{sec}.{ms[:2]}"

    lines = []
    for block in Path(srt).read_text(encoding="utf-8").strip().split("\n\n"):
        rows = block.splitlines()
        if len(rows) < 3 or "-->" not in rows[1]:
            continue
        start, end = rows[1].split("-->")
        text = "\\N".join(r.strip() for r in rows[2:]).replace("{", "(").replace("}", ")")
        lines.append(f"Dialogue: 0,{t(start)},{t(end)},Default,,0,0,0,,{text}")
    out = Path(srt).with_suffix(f".{w}x{h}.ass")
    out.write_text(head + "\n".join(lines) + "\n", encoding="utf-8")
    return out


TARGET_LUFS = float(os.environ.get("TARGET_LUFS", "-16"))  # YouTube plays at about -14 LUFS


def assemble(parts, voice, srt, music, w, h, dest):
    listing = dest.with_suffix(".txt")
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    joined = dest.with_name(dest.stem + "_joined.mp4")
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
         "-c", "copy", str(joined)])

    vf = f"subtitles={srt_to_ass(srt, w, h)}" if srt else "null"
    cmd = ["ffmpeg", "-y", "-i", str(joined), "-i", str(voice)]
    # Voice raised to a standard loudness (TIN's soft sleep voice came out far too quiet, 6 Dec), and
    # amix no longer halves the voice when music is mixed under it.
    loud = f"loudnorm=I={TARGET_LUFS}:TP=-1.5:LRA=11,aresample=48000"
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(music),
                "-filter_complex",
                f"[0:v]{vf}[v];[1:a]{loud}[vo];[2:a]volume=0.10[m];"
                "[vo][m]amix=inputs=2:duration=first:normalize=0[a]",
                "-map", "[v]", "-map", "[a]"]
    else:
        cmd += ["-filter_complex", f"[0:v]{vf}[v];[1:a]{loud}[a]", "-map", "[v]", "-map", "[a]"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-c:a", "aac",
            "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(dest)]
    run(cmd)
    return dest


# ---------- main entry ----------

CAST_DIR = OUT_DIR / "cast"  # served at /files/cast/ so the owner can look at them


def cast_portraits():
    """One fixed portrait per character, made once and reused on every thumbnail.
    To redesign a character, delete its file in data/files/cast/ and the next render makes a new one."""
    CAST_DIR.mkdir(parents=True, exist_ok=True)
    out = {}
    for slug, name, bg in thumbs.CAST_ORDER:
        path = CAST_DIR / f"{slug}.png"
        if not path.exists():
            try:
                desc = CHARACTERS[name]
                gemini_image(thumbs.CAST_PORTRAIT.format(desc=desc, bg=bg), "1:1", path, THUMB_MODEL)
                log(f"made cast portrait {path.name}")
            except Exception as e:  # a missing sticker never blocks a render
                log(f"cast portrait {slug} failed: {e}")
                continue
        out[slug] = path
    return out


def cast_refs(channel, prompt):
    """Official portraits of the characters named in a kids prompt, so every scene stays on-model."""
    if not str(channel).startswith("kids"):
        return []
    cast = cast_portraits()
    return [cast[slug] for slug in thumbs.names_in(prompt) if slug in cast]


THUMB_DESIGN_VERSION = "3"  # bump to redraw every thumbnail with a new design


def make_thumbnail(row, safe, style, work):
    """Kids: bright art from the image model + branded words drawn by thumbs.py.
    Other channels: the model's art as it comes. The file name carries a short hash of the
    prompt, words and design version, so editing any of them on the board makes a new one."""
    prompt = row.get("thumbnail_prompt")
    if not prompt:
        return None
    channel = row.get("channel", "")
    words = str(row.get("thumbnail_text") or "").strip()
    key = hashlib.sha1(f"{THUMB_DESIGN_VERSION}|{prompt}|{words}|{channel}".encode()).hexdigest()[:6]
    thumb = OUT_DIR / f"{safe}-thumb-{key}.png"
    if thumb.exists():
        return thumb
    if channel in TIN_CHANNELS:  # voxel art + bold words + "Things I Noticed" badge
        art = work / f"thumb-art-{key}.png"
        bad = director.tin_blocked(prompt)
        if bad:
            raise ValueError(f"thumbnail prompt names {bad}: the AI art never draws game characters, logos or real people")
        if not art.exists():
            gemini_image(f"{thumbs.TIN_THUMB_STYLE}. {prompt}", "16:9", art, THUMB_MODEL)
        thumbs.design(art, thumb, words, channel, row.get("format", "long"), [])
    elif channel in thumbs.BRAND:
        cast = cast_portraits()
        refs = cast_refs(channel, prompt)
        art = work / f"thumb-art-{key}.png"
        twin = re.search(r"pictures from ([\w\-]+)", str(row.get("notes", "")))
        if not art.exists() and twin:  # a translated twin keeps the original's thumbnail picture
            olds = sorted((OUT_DIR / "work" / twin.group(1)).glob("thumb-art-*.png"), key=lambda f: f.stat().st_mtime)
            if olds:
                shutil.copy2(olds[-1], art)
        if not art.exists():
            gemini_image(f"{thumbs.KIDS_THUMB_STYLE}. {expand_cast(prompt)}", "16:9", art, THUMB_MODEL, refs)
        thumbs.design(art, thumb, words, channel, row.get("format", "long"),
                      [cast.get(slug) for slug, _, _ in thumbs.CAST_ORDER])
    else:
        gemini_image(f"{style}. {expand_cast(prompt)}", "16:9", thumb, THUMB_MODEL)
    return thumb


def srt_shift(text, offset):
    """Shift every timestamp in an SRT by `offset` seconds."""
    def fmt(t):
        ms = int(round(t * 1000))
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

    def parse(s):
        hh, mm, rest = s.strip().split(":")
        ss, ms = rest.split(",")
        return int(hh) * 3600 + int(mm) * 60 + int(ss) + int(ms) / 1000

    out = []
    for line in text.splitlines():
        if "-->" in line:
            a, b = line.split("-->")
            line = f"{fmt(parse(a) + offset)} --> {fmt(parse(b) + offset)}"
        out.append(line)
    return out


def compile_episodes(row):
    """A compilation row: scene_prompts is [{"compile": "<row id>"}, ...]. Joins those finished
    videos end to end (no new pictures, voice or review), merges their caption tracks and
    returns the chapter start times so the description can list them."""
    rid = str(row["id"])
    scenes = row["scene_prompts"]
    if isinstance(scenes, str):
        scenes = json.loads(scenes)
    sources = [OUT_DIR / f"{str(sc['compile']).replace('_', '-')}.mp4" for sc in scenes]
    missing = [s.name for s in sources if not s.exists()]
    if missing:
        raise ValueError("compilation: finished videos not found: " + ", ".join(missing))
    safe = rid.replace("_", "-")
    final = OUT_DIR / f"{safe}.mp4"
    if final.exists():
        backup = OUT_DIR / "backup"
        backup.mkdir(exist_ok=True)
        shutil.copy2(final, backup / f"{safe}-{int(final.stat().st_mtime)}.mp4")
    listing = OUT_DIR / "work" / rid / "compile.txt"
    listing.parent.mkdir(parents=True, exist_ok=True)
    listing.write_text("".join(f"file '{s.resolve()}'\n" for s in sources))
    try:  # the episodes share one encoding, so they join without re-encoding
        run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
             "-c", "copy", "-movflags", "+faststart", str(final)])
    except Exception as e:
        log(f"compilation: stream copy failed ({e}), re-encoding")
        run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-c:a", "aac", "-b:a", "160k",
             "-movflags", "+faststart", str(final)])
    chapters, srt_lines, offset, n = [], [], 0.0, 0
    for s in sources:
        chapters.append({"start": round(offset, 2), "source": s.stem})
        cap = s.with_suffix(".srt")
        if cap.exists():
            lines = srt_shift(cap.read_text(encoding="utf-8"), offset)
            for k, line in enumerate(lines):
                if line.strip().isdigit() and k + 1 < len(lines) and "-->" in lines[k + 1]:
                    n += 1  # renumber the cues across the whole compilation
                    line = str(n)
                srt_lines.append(line)
            srt_lines.append("")
        offset += media_duration(s)
    captions_file = None
    if srt_lines:
        captions_file = OUT_DIR / f"{safe}.srt"
        captions_file.write_text("\n".join(srt_lines), encoding="utf-8")
    thumb = make_thumbnail(row, safe, row.get("style") or STYLES.get(row.get("channel", ""), ""),
                           listing.parent)
    log(f"row {rid}: compilation of {len(sources)} videos, {offset / 60:.1f} min")
    return {
        "id": rid,
        "video_url": f"{PUBLIC_BASE_URL}/files/{final.name}",
        "thumbnail_url": f"{PUBLIC_BASE_URL}/files/{thumb.name}" if thumb and thumb.exists() else "",
        "video_path": str(final),
        "thumbnail_path": str(thumb) if thumb and thumb.exists() else "",
        "captions_url": f"{PUBLIC_BASE_URL}/files/{captions_file.name}" if captions_file else "",
        "burned_captions": False,
        "duration_sec": round(media_duration(final), 1),
        "chapters": chapters,
        "timing": "compilation",
        "motion_shots": 0, "redrawn_by_reviewer": 0, "review_flags": [],
        "picture_review": {"checked": 0, "skipped": 0, "failed_existing": 0, "enabled": False},
    }


def copy_pictures(src_id, work, count):
    """Hindi twins reuse the English video's approved pictures and motion shots, scene by scene.
    Only what the twin does not have yet is copied, so a redrawn twin scene is kept."""
    src = OUT_DIR / "work" / src_id
    if not (src / "scene_000.png").exists():
        raise RuntimeError(f"pictures from {src_id}: that video has no pictures yet, render it first")
    copied = 0
    for i in range(count):
        if (work / f"scene_{i:03}.png").exists():
            continue
        for f in [src / f"scene_{i:03}.png", src / f"scene_{i:03}.prompt.txt", src / f"motion_{i:03}.mp4",
                  *src.glob(f"scene_{i:03}.qa-*.json")]:
            if f.exists():
                shutil.copy2(f, work / f.name)
        # the owner approved these pictures in the original video: count them as reviewed
        qa = work / f"scene_{i:03}.qa-{director.QA_VERSION}.json"
        if not qa.exists():
            qa.write_text(json.dumps({"ok": True, "problems": [], "attempts": 0, "approved_in": src_id}))
        copied += 1
    log(f"pictures from {src_id}: {copied} scenes copied")


def reuse_pictures(scenes, work):
    """Scenes with "from": "<row id>:<scene number>" reuse an approved picture of a finished video
    (TIN sleep videos from week 3), so they cost only the voice. The copy counts as reviewed."""
    used = 0
    for i, sc in enumerate(scenes):
        ref = sc.get("from")
        if not ref:
            continue
        src_id, _, n = str(ref).rpartition(":")
        src = OUT_DIR / "work" / src_id
        pic = src / f"scene_{int(n):03}.png"
        if not pic.exists():
            raise ValueError(f"scene {i}: picture {ref} not found (render that video first)")
        note = src / f"scene_{int(n):03}.prompt.txt"
        sc["shot"] = note.read_text().split("|redraw=")[0] if note.exists() else "reused picture"
        dst, marker = work / f"scene_{i:03}.png", work / f"scene_{i:03}.from"
        if not dst.exists() or not marker.exists() or marker.read_text() != str(ref):
            shutil.copy2(pic, dst)
            for old in work.glob(f"part_{i:03}_*"):  # a different picture: rebuild this scene's clip
                old.unlink()
            # a "fix" on this scene now edits the copied picture, not the one it replaced
            for old in (work / f"scene_{i:03}.before-fix.png", work / f"scene_{i:03}.fix",
                        work / f"scene_{i:03}_clean.png", work / f"motion_{i:03}.mp4"):
                old.unlink(missing_ok=True)
            marker.write_text(str(ref))
        (work / f"scene_{i:03}.prompt.txt").write_text(f"{sc['shot']}|redraw={sc.get('redraw', 0)}")
        (work / f"scene_{i:03}.qa-{director.QA_VERSION}.json").write_text(
            json.dumps({"ok": True, "problems": [], "attempts": 0, "approved_in": src_id}))
        used += 1
    if used:
        log(f"reused {used} approved pictures")


def produce(row, skip_ai=False):
    """Produce one video. Returns dict with public URLs and local paths."""
    QA_STATS.clear(); QA_STATS.update(checked=0, skipped=0, failed_existing=0, enabled=bool(director.QA and director.ANTHROPIC_KEY))
    scenes0 = row.get("scene_prompts")
    if isinstance(scenes0, str):
        try:
            scenes0 = json.loads(scenes0)
        except ValueError:
            scenes0 = None
    if scenes0 and all(isinstance(sc, dict) and "compile" in sc for sc in scenes0):
        return compile_episodes(row)
    if "dub of " in str(row.get("notes", "")):  # a soundtrack in another language for an existing video
        import dub
        return dub.make_dub(row)
    rid = str(row["id"])
    # "keep pictures" in the board notes: rebuild the video from the approved pictures, clips and voice
    # only (no drawing, no re-review) - for fixes such as captions that must not change approved art
    if "keep pictures" in str(row.get("notes", "")).lower():
        skip_ai = True
        log(f"row {rid}: keep-pictures rebuild, approved art reused as-is")
    fmt = row.get("format", "long")
    lang = row.get("language", "en")
    channel = row.get("channel", "")
    usage.CURRENT.update(row=row.get("id", ""), channel=channel)
    sleep = fmt == "sleep"  # TIN's 1-3 hour calm videos: slower voice, longer pauses, gentle zoom
    w, h, aspect = SIZES[fmt]
    work = OUT_DIR / "work" / rid
    work.mkdir(parents=True, exist_ok=True)
    if not skip_ai:
        try:  # collect half-price batch drafts made for this row, or cancel a batch that is too late
            import batch_pictures
            batch_pictures.before_render(rid)
        except Exception as e:
            log(f"batch pictures: {e}")
    style = row.get("style") or STYLES.get(row.get("channel", ""), "")
    scenes = row["scene_prompts"]
    if isinstance(scenes, str):
        scenes = json.loads(scenes)
    twin = re.search(r"pictures from ([\w\-]+)", str(row.get("notes", "")))
    if twin:  # a translated twin: same pictures as the original, new voice
        copy_pictures(twin.group(1), work, len(scenes))

    reuse_pictures(scenes, work)
    scenes = continuity.prepare(scenes)  # the bible's world on every scene that gives none
    problems = director.lint(scenes, fmt, language=lang, channel=channel)
    if problems:
        raise ValueError("script check failed: " + "; ".join(problems[:6]))

    locked = all(str(sc.get("say", "")).strip() for sc in scenes)
    if locked:  # every picture is timed to its own line: no drift possible
        voice, durations, srt = narrate_scenes(scenes, lang, work, channel=channel, sleep=sleep, fmt=fmt)
        script_key = None
    else:       # older rows: one recording split evenly across the pictures
        script_key = hashlib.sha1(f"{row['script']}|{lang}".encode()).hexdigest()[:8]
        voice = work / f"voice-{script_key}.mp3"  # new script text = new recording
        if not voice.exists():
            tts(row["script"], lang, voice, channel=channel)
        durations = [media_duration(voice) / len(scenes)] * len(scenes)
        srt = None
    total = sum(durations)
    log(f"row {rid}: {len(scenes)} scenes, {total:.1f}s narration, {'scene-locked' if locked else 'even split'}")
    reviews = []
    bible = bool(continuity.bible_of(scenes))
    # not "w": that is the frame width used by every ffmpeg call below
    for note in continuity.warnings(row["scene_prompts"] if isinstance(row["scene_prompts"], list)
                                    else json.loads(row["scene_prompts"]))[:10]:
        log(f"continuity: {note}")
    if bible and not skip_ai:
        ensure_plates(scenes, style, aspect, work, channel)

    parts, motion_used, motion_errors = [], 0, []
    for i, sc in enumerate(scenes):
        per_scene = durations[i]
        clip_file = None
        if "clip" in sc:
            clip_file = pick_clip(sc, rid, i) if sc["clip"] == "auto" else CLIPS_DIR / sc["clip"]
            if clip_file is None:  # no footage for this scene yet: it becomes a drawn scene
                sc = {k: v for k, v in sc.items() if k not in ("clip", "keywords", "start")}
        if sc.get("fix") and "clip" not in sc and (work / f"scene_{i:03}.png").exists():
            fix_key = hashlib.sha1(json.dumps(sc["fix"], sort_keys=True).encode()).hexdigest()[:10]
            fix_mark = work / f"scene_{i:03}.fix"
            if not fix_mark.exists() or fix_mark.read_text() != fix_key:
                reviews.append(fix_scene(sc, work / f"scene_{i:03}.png", work, i, channel, aspect))
                fix_mark.write_text(fix_key)
        # new camera style or new timing = new clip; pictures are reused
        part = work / f"part_{i:03}_{CAMERA}_{int(per_scene * 1000)}.mp4"
        note = work / f"scene_{i:03}.prompt.txt"
        # what the picture was drawn from; "redraw": 1 (or any new number) in a scene forces a redraw
        wanted = f"{director.shot_of(sc)}|redraw={sc.get('redraw', 0)}" + (f"|time={sc['time']}" if sc.get("time") else "")
        if director.must_of(sc):
            wanted += "|must=" + ";".join(director.must_of(sc))
        if bible and continuity.key(scenes, i):  # a bible edit redraws the scenes it touches
            wanted += "|bible=" + continuity.key(scenes, i)
        changed = not sc.get("from") and ("prompt" in sc or "shot" in sc) and (
            note.read_text() != wanted if note.exists() else bool(sc.get("redraw")))
        reviewed = "clip" in sc or skip_ai or (work / f"scene_{i:03}.qa-{director.QA_VERSION}.json").exists()
        if part.exists() and not changed and (reviewed or not QA_STATS["enabled"]):
            parts.append(part)
            continue
        if "clip" in sc:
            video_to_clip(clip_file, per_scene, w, h, part, sc.get("start", 0))
        else:
            img = work / f"scene_{i:03}.png"
            # Editing a scene's prompt on the board redraws just that scene (and its clip and motion shot).
            if img.exists() and changed:
                log(f"scene {i}: prompt changed, redrawing")
                for old in (img, work / f"scene_{i:03}_clean.png", work / f"motion_{i:03}.mp4", part):
                    old.unlink(missing_ok=True)
            review_file = work / f"scene_{i:03}.qa-{director.QA_VERSION}.json"
            if img.exists() and not review_file.exists() and not skip_ai:
                # a picture drawn before the reviewer existed gets checked once too
                try:
                    if bible:
                        ok, problems = review_scene(img, sc, channel, scenes, i, work)
                    else:
                        ok, problems = director.review(img, sc, refs=cast_refs(row.get("channel", ""), " ".join(director.cast_of(sc)) + " " + director.shot_of(sc)), channel=channel)
                    review_file.write_text(json.dumps({"ok": ok, "problems": problems, "attempts": 0}))
                    QA_STATS["checked"] += 1
                except Exception as e:  # not cached: it is checked again next render
                    log(f"scene {i}: review skipped ({e})")
                    QA_STATS["skipped"] += 1
                    QA_STATS["last_error"] = str(e)[:200]
                    ok, problems = True, []
                if not ok:
                    QA_STATS["failed_existing"] += 1
                    log(f"scene {i}: existing picture failed review, redrawing: {problems}")
                    for old in (img, work / f"scene_{i:03}_clean.png", work / f"motion_{i:03}.mp4"):
                        old.unlink(missing_ok=True)
            if not img.exists():
                reviews.append(draw_scene(sc, style, aspect, img, row.get("channel", ""), work, i,
                                          scenes if bible else None))
            if not note.exists() or note.read_text() != wanted:
                note.write_text(wanted)
            pic, trim = clean_picture(img, work, i)
            animated = False
            if sc.get("motion") and motion_used < MAX_MOTION_SHOTS and not skip_ai and motion_provider():
                raw = work / f"motion_{i:03}.mp4"
                try:
                    if not raw.exists():
                        seedance_clip(img, director.shot_of(sc), per_scene, aspect, raw)
                    video_to_clip(raw, per_scene, w, h, part, trim=trim)
                    motion_used += 1
                    animated = True
                except Exception as e:  # a failed motion shot falls back to a still, never fails the video
                    log(f"motion shot {i} fell back to still: {e}")
                    motion_errors.append(f"scene {i + 1}: {str(e)[:200]}")
                    raw.unlink(missing_ok=True)
            if not animated and sleep:  # long, calm holds: a gentle zoom renders far faster than parallax
                still_to_clip(pic, per_scene, w, h, part)
            elif not animated:
                still_scene(pic, per_scene, w, h, part, seed=rid, index=i)
        parts.append(part)

    if srt is None:  # older rows: captions from speech recognition
        srt = work / f"captions-{script_key}.srt"
        if not srt.exists():
            try:
                captions(voice, lang, srt)
            except Exception as e:  # captions are nice-to-have
                log(f"captions skipped: {e}")
                srt = None

    safe = rid.replace("_", "-")  # underscores break Telegram links
    final = OUT_DIR / f"{safe}.mp4"
    if final.exists():  # never overwrite a reviewed video without a copy
        backup = OUT_DIR / "backup"
        backup.mkdir(exist_ok=True)
        shutil.copy2(final, backup / f"{safe}-{int(final.stat().st_mtime)}.mp4")
    captions_file = None
    if srt and Path(srt).exists():  # the exact script, uploaded to YouTube as a caption track
        captions_file = OUT_DIR / f"{safe}.srt"
        shutil.copyfile(srt, captions_file)
    assemble(parts, voice, srt if burn_captions_for(fmt) else None,
             pick_music(row.get("channel", "default")), w, h, final)

    thumb = make_thumbnail(row, safe, style, work)

    return {
        "id": rid,
        "video_url": f"{PUBLIC_BASE_URL}/files/{final.name}",
        "thumbnail_url": f"{PUBLIC_BASE_URL}/files/{thumb.name}" if thumb and thumb.exists() else "",
        "video_path": str(final),
        "thumbnail_path": str(thumb) if thumb and thumb.exists() else "",
        "captions_url": f"{PUBLIC_BASE_URL}/files/{captions_file.name}" if captions_file else "",
        "burned_captions": bool(srt) and burn_captions_for(fmt),
        "duration_sec": round(media_duration(final), 1),
        "motion_shots": motion_used,
        "motion_wanted": sum(1 for sc in scenes if sc.get("motion")),
        "motion_provider": motion_provider() or "none",
        "motion_errors": motion_errors[:5],
        "timing": "scene-locked" if locked else "even split",
        "redrawn_by_reviewer": sum(1 for r in reviews if r["attempts"] > 1),
        "review_flags": [r["problems"] for r in reviews if not r["ok"]][:5],
        "picture_review": dict(QA_STATS),
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--row", required=True, help="Path to a JSON file with one row")
    args = ap.parse_args()
    print(json.dumps(produce(json.loads(Path(args.row).read_text())), indent=2))
