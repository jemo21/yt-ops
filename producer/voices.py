"""Voice samples, so the owner can compare narration voices before a channel commits to one.

Engines:
  kokoro  - free, open-source (Apache-2.0) Kokoro-82M via ONNX, runs on this server's CPU.
            Model files (~340 MB) are fetched from GitHub on first use into OUT_DIR/models/.
  gemini  - Gemini speech model on the same key as the pictures (a few rupees a month).
"""
import re
import subprocess
import urllib.request
from pathlib import Path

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


def make_samples(text, voices, label="sample"):
    """voices: [{"engine": "kokoro"|"gemini", "voice": "...", "style": "...", "speed": 1.0,
    "model": "gemini-3.8-flash-tts" (gemini only; default = the live list)}]"""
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
                pr.tts_gemini(text, "", dest, style=v.get("style", "Read this aloud clearly and naturally."),
                              voice=v["voice"], models=[v["model"]] if v.get("model") else None)
            else:
                raise ValueError("unknown engine")
            results.append({**v, "url": f"{pr.PUBLIC_BASE_URL}/files/voice-samples/{name}",
                            "seconds": round(pr.media_duration(dest), 1)})
        except Exception as e:
            results.append({**v, "error": str(e)[:300]})
    return results
