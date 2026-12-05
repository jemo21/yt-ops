"""Voice samples, so the owner can compare narration voices before a channel commits to one.

Engines:
  kokoro  - free, open-source (Apache-2.0) Kokoro-82M via ONNX, runs on this server's CPU.
            Model files (~340 MB) are fetched from GitHub on first use into OUT_DIR/models/.
  gemini  - Gemini speech model on the same key as the pictures (a few rupees a month).
"""
import base64
import re
import subprocess
import time
import urllib.request
from pathlib import Path

import requests

import produce as pr

KOKORO_FILES = {
    "kokoro-v1.0.onnx": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx",
    "voices-v1.0.bin": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
}
_kokoro = None


def kokoro_model():
    global _kokoro
    if _kokoro is None:
        from kokoro_onnx import Kokoro
        models = pr.OUT_DIR / "models"
        models.mkdir(parents=True, exist_ok=True)
        for name, url in KOKORO_FILES.items():
            if not (models / name).exists():
                tmp = models / (name + ".part")
                urllib.request.urlretrieve(url, tmp)
                tmp.rename(models / name)
        _kokoro = Kokoro(str(models / "kokoro-v1.0.onnx"), str(models / "voices-v1.0.bin"))
    return _kokoro


def kokoro_tts(text, voice, dest, speed=1.0):
    import soundfile as sf
    samples, rate = kokoro_model().create(text, voice=voice, speed=float(speed), lang="en-us")
    wav = dest.with_suffix(".wav")
    sf.write(str(wav), samples, rate)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-b:a", "128k", str(dest)], check=True)
    wav.unlink(missing_ok=True)
    return dest


def gemini_tts(text, voice, dest, style):
    body = {"contents": [{"parts": [{"text": f"{style}\nSay exactly these words and nothing else:\n{text}"}]}],
            "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}}
    last = None
    for model in pr.GEMINI_TTS_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for attempt in range(3):
            r = requests.post(url, headers={"x-goog-api-key": pr.GEMINI_KEY}, json=body, timeout=300)
            if r.status_code in (429, 500, 503):
                last = f"{model}: HTTP {r.status_code}"
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code in (400, 404):
                last = f"{model}: HTTP {r.status_code}"
                break
            r.raise_for_status()
            parts = r.json()["candidates"][0]["content"]["parts"]
            audio = next((p["inlineData"]["data"] for p in parts if "inlineData" in p), None)
            if not audio:
                last = f"{model}: no audio"
                continue
            pcm = dest.with_suffix(".pcm")
            pcm.write_bytes(base64.b64decode(audio))
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "s16le", "-ar", "24000", "-ac", "1",
                            "-i", str(pcm), "-b:a", "128k", str(dest)], check=True)
            pcm.unlink(missing_ok=True)
            return dest
    raise RuntimeError(f"Gemini speech failed ({last})")


def make_samples(text, voices, label="sample"):
    """voices: [{"engine": "kokoro"|"gemini", "voice": "...", "style": "...", "speed": 1.0}]"""
    out_dir = pr.OUT_DIR / "voice-samples"
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for v in voices:
        name = re.sub(r"[^a-z0-9]+", "-", f"{label}-{v['engine']}-{v['voice']}".lower()).strip("-") + ".mp3"
        dest = out_dir / name
        try:
            if v["engine"] == "kokoro":
                kokoro_tts(text, v["voice"], dest, v.get("speed", 1.0))
            elif v["engine"] == "gemini":
                gemini_tts(text, v["voice"], dest, v.get("style", "Read this aloud clearly and naturally."))
            else:
                raise ValueError("unknown engine")
            results.append({**v, "url": f"{pr.PUBLIC_BASE_URL}/files/voice-samples/{name}",
                            "seconds": round(pr.media_duration(dest), 1)})
        except Exception as e:
            results.append({**v, "error": str(e)[:300]})
    return results
