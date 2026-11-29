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
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import requests

OUT_DIR = Path(os.environ.get("OUT_DIR", "/data/files"))
CLIPS_DIR = Path(os.environ.get("CLIPS_DIR", "/data/clips"))
MUSIC_DIR = Path(os.environ.get("MUSIC_DIR", "/data/music"))
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")
IMAGE_MODEL = os.environ.get("IMAGE_MODEL", "gemini-3.1-flash-image-preview")
THUMB_MODEL = os.environ.get("THUMB_MODEL", "gemini-3-pro-image-preview")
FAL_KEY = os.environ.get("FAL_KEY", "")
SEEDANCE_MODEL = os.environ.get("SEEDANCE_MODEL", "bytedance/seedance-2.0/fast/image-to-video")
ELEVEN_KEY = os.environ.get("ELEVENLABS_API_KEY", "")
ELEVEN_VOICE = os.environ.get("ELEVENLABS_VOICE_ID", "")
AZURE_KEY = os.environ.get("AZURE_SPEECH_KEY", "")
AZURE_REGION = os.environ.get("AZURE_SPEECH_REGION", "centralindia")
AZURE_VOICES = {"hi": "hi-IN-SwaraNeural", "ur": "ur-PK-UzmaNeural"}
MAX_MOTION_SHOTS = int(os.environ.get("MAX_MOTION_SHOTS", "3"))
WHISPER_MODEL = os.environ.get("WHISPER_MODEL", "base")

SIZES = {"long": (1920, 1080, "16:9"), "short": (1080, 1920, "9:16")}

KIDS_STYLE = ("Soft 2D picture-book illustration, warm watercolour textures, gentle pastel "
              "palette, rounded friendly shapes, original characters, no text")
STYLES = {"kids_en": KIDS_STYLE, "kids_hi": KIDS_STYLE}
# Expanded inside every image prompt so the cast looks the same in every scene.
CHARACTERS = {
    "Gullu": "Gullu (a small grey baby elephant with big pink-lined ears and a red knitted scarf)",
    "Jugnu": "Jugnu (a tiny round firefly with big shy eyes and a soft yellow glowing tail)",
    "Daadi Kachhua": "Daadi Kachhua (an old grandmother tortoise with a brown patterned shell and round gold glasses)",
    "the pond": "the village pond with lotus leaves beside a giant banyan tree",
}


def expand_cast(prompt):
    for name, desc in CHARACTERS.items():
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

def gemini_image(prompt, aspect, dest, model=IMAGE_MODEL):
    check_prompt(prompt)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseModalities": ["IMAGE"],
                                 "imageConfig": {"aspectRatio": aspect}}}
    r = requests.post(url, params={"key": GEMINI_KEY}, json=body, timeout=180)
    r.raise_for_status()
    for part in r.json()["candidates"][0]["content"]["parts"]:
        data = part.get("inlineData") or part.get("inline_data")
        if data:
            dest.write_bytes(base64.b64decode(data["data"]))
            return dest
    raise RuntimeError("Gemini returned no image")


def seedance_clip(image_path, prompt, seconds, aspect, dest):
    """Animate one image with Seedance through fal's queue API."""
    check_prompt(prompt)
    public = OUT_DIR / "tmp_public" / image_path.name
    public.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(image_path, public)
    image_url = f"{PUBLIC_BASE_URL}/files/tmp_public/{public.name}"
    headers = {"Authorization": f"Key {FAL_KEY}"}
    body = {"prompt": prompt, "image_url": image_url, "duration": str(int(seconds)),
            "resolution": "480p", "aspect_ratio": aspect}
    r = requests.post(f"https://queue.fal.run/{SEEDANCE_MODEL}", json=body,
                      headers=headers, timeout=60)
    r.raise_for_status()
    job = r.json()
    for _ in range(90):  # up to ~15 minutes
        time.sleep(10)
        s = requests.get(job["status_url"], headers=headers, timeout=30).json()
        if s.get("status") == "COMPLETED":
            res = requests.get(job["response_url"], headers=headers, timeout=30).json()
            video = requests.get(res["video"]["url"], timeout=300)
            dest.write_bytes(video.content)
            return dest
        if s.get("status") in ("FAILED", "ERROR"):
            raise RuntimeError(f"Seedance failed: {s}")
    raise TimeoutError("Seedance took too long")


def tts(text, language, dest):
    if language == "en":
        r = requests.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{ELEVEN_VOICE}",
            params={"output_format": "mp3_44100_128"},
            headers={"xi-api-key": ELEVEN_KEY},
            json={"text": text, "model_id": "eleven_multilingual_v2"}, timeout=300)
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


def video_to_clip(video, seconds, w, h, dest, start=0.0):
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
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
        raise FileNotFoundError(f"No gameplay clips in {CLIPS_DIR}")
    words = [k.lower() for k in scene.get("keywords", [])]
    matches = [c for c in clips if any(k in c.name.lower() for k in words)] or clips
    return matches[(sum(map(ord, rid)) + i) % len(matches)]


def pick_music(channel):
    folder = MUSIC_DIR / channel
    tracks = sorted(folder.glob("*.mp3")) if folder.exists() else []
    return tracks[int(time.time()) % len(tracks)] if tracks else None


def assemble(parts, voice, srt, music, w, h, dest):
    listing = dest.with_suffix(".txt")
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    joined = dest.with_name(dest.stem + "_joined.mp4")
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
         "-c", "copy", str(joined)])

    font_size = 16 if w > h else 12
    style = (f"FontName=Noto Sans,FontSize={font_size},PrimaryColour=&H00FFFFFF,"
             f"OutlineColour=&H00000000,BorderStyle=1,Outline=2,Alignment=2,MarginV=60")
    vf = f"subtitles={srt}:force_style='{style}'" if srt else "null"
    cmd = ["ffmpeg", "-y", "-i", str(joined), "-i", str(voice)]
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(music),
                "-filter_complex",
                f"[0:v]{vf}[v];[2:a]volume=0.10[m];[1:a][m]amix=inputs=2:duration=first[a]",
                "-map", "[v]", "-map", "[a]"]
    else:
        cmd += ["-filter_complex", f"[0:v]{vf}[v]", "-map", "[v]", "-map", "1:a"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-c:a", "aac",
            "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(dest)]
    run(cmd)
    return dest


# ---------- main entry ----------

def produce(row, skip_ai=False):
    """Produce one video. Returns dict with public URLs and local paths."""
    rid = str(row["id"])
    fmt = row.get("format", "long")
    lang = row.get("language", "en")
    w, h, aspect = SIZES[fmt]
    work = OUT_DIR / "work" / rid
    work.mkdir(parents=True, exist_ok=True)
    style = row.get("style") or STYLES.get(row.get("channel", ""), "")
    scenes = row["scene_prompts"]
    if isinstance(scenes, str):
        scenes = json.loads(scenes)

    voice = work / "voice.mp3"
    if not voice.exists():
        tts(row["script"], lang, voice)
    total = media_duration(voice)
    per_scene = total / len(scenes)
    log(f"row {rid}: {len(scenes)} scenes, {total:.1f}s narration")

    parts, motion_used = [], 0
    for i, sc in enumerate(scenes):
        part = work / f"part_{i:03}.mp4"
        if part.exists():
            parts.append(part)
            continue
        if "clip" in sc:
            clip = pick_clip(sc, rid, i) if sc["clip"] == "auto" else CLIPS_DIR / sc["clip"]
            video_to_clip(clip, per_scene, w, h, part, sc.get("start", 0))
        else:
            img = work / f"scene_{i:03}.png"
            if not img.exists():
                gemini_image(f"{style}. {expand_cast(sc['prompt'])}", aspect, img)
            if sc.get("motion") and motion_used < MAX_MOTION_SHOTS and not skip_ai and FAL_KEY:
                raw = work / f"motion_{i:03}.mp4"
                seedance_clip(img, sc["prompt"], min(max(per_scene, 4), 10), aspect, raw)
                video_to_clip(raw, per_scene, w, h, part)
                motion_used += 1
            else:
                still_to_clip(img, per_scene, w, h, part)
        parts.append(part)

    srt = work / "captions.srt"
    if not srt.exists():
        try:
            captions(voice, lang, srt)
        except Exception as e:  # captions are nice-to-have
            log(f"captions skipped: {e}")
            srt = None

    safe = rid.replace("_", "-")  # underscores break Telegram links
    final = OUT_DIR / f"{safe}.mp4"
    assemble(parts, voice, srt, pick_music(row.get("channel", "default")), w, h, final)

    thumb = OUT_DIR / f"{safe}-thumb.png"
    if row.get("thumbnail_prompt") and not thumb.exists():
        gemini_image(f"{style}. {expand_cast(row['thumbnail_prompt'])}", "16:9", thumb, THUMB_MODEL)

    return {
        "id": rid,
        "video_url": f"{PUBLIC_BASE_URL}/files/{final.name}",
        "thumbnail_url": f"{PUBLIC_BASE_URL}/files/{thumb.name}" if thumb.exists() else "",
        "video_path": str(final),
        "thumbnail_path": str(thumb) if thumb.exists() else "",
        "duration_sec": round(media_duration(final), 1),
        "motion_shots": motion_used,
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--row", required=True, help="Path to a JSON file with one row")
    args = ap.parse_args()
    print(json.dumps(produce(json.loads(Path(args.row).read_text())), indent=2))
