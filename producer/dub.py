"""Second-language soundtrack for an existing video (YouTube "multi-language audio").

The English video stays as it is. For each scene, the translated line is spoken and fitted into the
exact time that scene's picture is on screen: slightly sped up if needed (at most MAX_TEMPO), and
if it still does not fit, Claude shortens that one line and it is spoken again. The lines are laid
on the same music bed, so the track is exactly as long as the video and lines up picture by picture.

A row asks for a dub with notes "dub of <original row id>" and Hindi lines in scene_prompts[].say.
Result: the soundtrack (mp3) to upload in YouTube Studio > Languages, a preview MP4 (the English
pictures with the new soundtrack) for approval, and captions in the new language.
"""
import hashlib
import json
import re
from pathlib import Path

import requests

import director
import produce as pr

MAX_TEMPO = 1.15        # faster than this starts to sound hurried
HARD_TEMPO = 1.30       # last resort after two shortenings
LEAD = 0.25             # the first line starts this far in, as in the original
MIN_GAP = 0.15          # silence kept before the next picture

STYLE = {
    "long": ("Read this aloud in simple, warm Hindi (Hindustani) like a loving storyteller reading a bedtime "
             "story to a small child: gentle and expressive, at a natural unhurried pace (not slow)."),
    "short": ("Read this aloud in simple, warm Hindi (Hindustani) like a friendly storyteller in a short "
              "kids' video: lively, expressive, natural conversational pace."),
}


def scene_durations(original_id):
    """Each picture's exact on-screen time, read from the original video's part list."""
    listing = pr.OUT_DIR / f"{original_id.replace('_', '-')}.txt"
    if not listing.exists():
        raise RuntimeError(f"dub: no part list for {original_id}; render the original first")
    durs = []
    for line in listing.read_text().splitlines():
        m = re.search(r"part_\d+_[^/]*?_(\d+)\.mp4'", line)
        if m:
            durs.append(int(m.group(1)) / 1000)
    if not durs:
        raise RuntimeError(f"dub: part list of {original_id} has no timings")
    return durs


def shorten(line, seconds, english):
    """Ask Claude for a shorter way to say the same line, to fit a number of seconds."""
    words = max(3, int(seconds * 2.4))
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=120, headers={
        "x-api-key": director.ANTHROPIC_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": director.QA_MODEL, "max_tokens": 400, "messages": [{"role": "user", "content": (
            "This Hindi (Hindustani) line from a children's story is too long to say in the time its picture is "
            f"on screen. Rewrite it in at most {words} Hindi words, in Devanagari, keeping the meaning, the names "
            "and the warm tone. Simple words a small child knows. Reply with only the new line.\n"
            f"English original: {english}\nHindi line: {line}")}]})
    r.raise_for_status()
    text = "".join(b.get("text", "") for b in r.json().get("content", [])).strip()
    return text.strip('"').strip() or line


def speak(line, fmt, dest):
    if not dest.exists():
        pr.tts_gemini(line, "hi", dest, style=STYLE.get(fmt, STYLE["long"]))
    return pr.media_duration(dest)


def make_dub(row):
    original = re.search(r"dub of ([\w\-]+)", str(row.get("notes", ""))).group(1)
    rid = str(row["id"])
    fmt = row.get("format", "long")
    scenes = row["scene_prompts"]
    if isinstance(scenes, str):
        scenes = json.loads(scenes)
    durs = scene_durations(original)
    if len(durs) != len(scenes):
        raise RuntimeError(f"dub: {len(scenes)} lines but the original has {len(durs)} pictures")
    work = pr.OUT_DIR / "work" / rid / "dub"
    work.mkdir(parents=True, exist_ok=True)

    blocks, said, report = [], [], []
    for i, (sc, dur) in enumerate(zip(scenes, durs)):
        lead = LEAD if i == 0 else 0.0
        room = dur - lead - MIN_GAP
        line = sc["say"].strip()
        tempo = 1.0
        for attempt in range(3):
            key = hashlib.sha1(f"{line}|{fmt}|{pr.GEMINI_TTS_VOICE}".encode()).hexdigest()[:10]
            mp3 = work / f"line_{i:03}_{key}.mp3"
            speech = speak(line, fmt, mp3)
            tempo = speech / room if room > 0 else 9
            if tempo <= MAX_TEMPO or (attempt == 2 and tempo <= HARD_TEMPO):
                break
            if attempt < 2:
                line = shorten(line, room, sc.get("en", ""))
        if tempo > HARD_TEMPO:
            raise RuntimeError(f"dub: scene {i} still too long after shortening ({tempo:.2f}x): {line}")
        tempo = max(1.0, tempo)
        speech_out = speech / tempo
        wav = work / f"block_{i:03}_{key}_{int(dur * 1000)}.wav"
        if not wav.exists():
            pr.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp3), "-af",
                    f"atempo={tempo:.4f},adelay={int(lead * 1000)}:all=1,apad=whole_dur={dur:.3f}",
                    "-ar", "44100", "-ac", "1", "-t", f"{dur:.3f}", str(wav)])
        blocks.append(wav)
        said.append((line, lead, speech_out, dur))
        report.append({"scene": i, "seconds": round(dur, 2), "tempo": round(tempo, 2),
                       "shortened": line != sc["say"].strip()})

    voice = work / "voice.wav"
    listing = work / "blocks.txt"
    listing.write_text("".join(f"file '{b.resolve()}'\n" for b in blocks))
    pr.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
            "-c", "copy", str(voice)])

    safe = rid.replace("_", "-")
    track = pr.OUT_DIR / f"{safe}-hindi-audio.mp3"
    music = pr.pick_music("kids_en")
    if music:
        pr.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(voice), "-stream_loop", "-1", "-i", str(music),
                "-filter_complex", "[1:a]volume=0.10[m];[0:a][m]amix=inputs=2:duration=first[a]",
                "-map", "[a]", "-b:a", "192k", str(track)])
    else:
        pr.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(voice), "-b:a", "192k", str(track)])

    # captions in Hindi, timed inside each line
    lines, n, start = [], 1, 0.0
    for line, lead, speech, dur in said:
        words = line.split()
        chunks = [" ".join(words[k:k + 7]) for k in range(0, len(words), 7)] or [""]
        total = sum(len(c) for c in chunks) or 1
        t = start + lead
        for c in chunks:
            d = speech * len(c) / total
            lines += [str(n), f"{pr._srt_time(t)} --> {pr._srt_time(t + d)}", c, ""]
            n += 1
            t += d
        start += dur
    srt = pr.OUT_DIR / f"{safe}-hindi.srt"
    srt.write_text("\n".join(lines), encoding="utf-8")

    # preview for the approval: the original pictures with the new soundtrack
    video = pr.OUT_DIR / f"{original.replace('_', '-')}.mp4"
    preview = pr.OUT_DIR / f"{safe}-preview.mp4"
    pr.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-i", str(track), "-map", "0:v", "-map", "1:a",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(preview)])
    (work / "lines-used.json").write_text(json.dumps([s[0] for s in said], ensure_ascii=False, indent=1))

    return {
        "id": rid,
        "video_url": f"{pr.PUBLIC_BASE_URL}/files/{preview.name}",
        "thumbnail_url": "",
        "audio_url": f"{pr.PUBLIC_BASE_URL}/files/{track.name}",
        "captions_url": f"{pr.PUBLIC_BASE_URL}/files/{srt.name}",
        "duration_sec": round(pr.media_duration(track), 1),
        "original_duration_sec": round(pr.media_duration(video), 1),
        "lines_used": [s[0] for s in said],
        "fit": report,
    }
