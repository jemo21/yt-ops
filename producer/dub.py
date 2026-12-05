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


def shorten(line, words, english):
    """Ask Claude for a shorter way to say the same line, in at most `words` Hindi words."""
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
    """Speak one line and trim the silence the speech model leaves at both ends."""
    trimmed = dest.with_name(dest.stem + "_t.wav")
    if not trimmed.exists():
        if not dest.exists():
            pr.tts_gemini(line, "hi", dest, style=STYLE.get(fmt, STYLE["long"]))
        pr.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(dest), "-af",
                "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.05,"
                "areverse,silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.08,areverse",
                "-ar", "44100", "-ac", "1", str(trimmed)])
    return trimmed, pr.media_duration(trimmed)


DRIFT = 0.8   # a line may run this far into the next picture, if the next line has room to catch up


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
    total = sum(durs)
    starts = [sum(durs[:i]) for i in range(len(durs))]

    pieces, said, report, cursor = [], [], [], 0.0
    for i, (sc, dur) in enumerate(zip(scenes, durs)):
        start = max(starts[i] + (LEAD if i == 0 else 0.0), cursor + 0.12)
        last = i == len(scenes) - 1
        deadline = (total - 0.3) if last else (starts[i] + dur - MIN_GAP + DRIFT)
        room = deadline - start
        line, original_line = sc["say"].strip(), sc["say"].strip()
        for attempt in range(3):
            key = hashlib.sha1(f"{line}|{fmt}|{pr.GEMINI_TTS_VOICE}".encode()).hexdigest()[:10]
            clip, speech = speak(line, fmt, work / f"line_{i:03}_{key}.mp3")
            tempo = speech / room if room > 0 else 9
            if tempo <= MAX_TEMPO or (attempt == 2 and tempo <= HARD_TEMPO):
                break
            if attempt < 2:  # aim a little under the room, measured from this voice's own pace
                words = max(3, int(len(line.split()) * (room * MAX_TEMPO) / speech * (0.92 if attempt == 0 else 0.8)))
                line = shorten(line, words, sc.get("en", ""))
        if tempo > HARD_TEMPO:
            raise RuntimeError(f"dub: scene {i} still too long after shortening ({tempo:.2f}x): {line}")
        tempo = max(1.0, tempo)
        out = work / f"fit_{i:03}_{key}_{int(tempo * 1000)}.wav"
        if not out.exists():
            pr.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(clip), "-af", f"atempo={tempo:.4f}",
                    "-ar", "44100", "-ac", "1", str(out)])
        length = pr.media_duration(out)
        pieces.append((start, out))
        said.append((line, start, length))
        cursor = start + length
        report.append({"scene": i, "seconds": round(dur, 2), "tempo": round(tempo, 2),
                       "late_by": round(max(0.0, start - starts[i] - (LEAD if i == 0 else 0)), 2),
                       "shortened": line != original_line})

    # lay the lines on a silent timeline exactly as long as the video
    parts, pos, n = [], 0.0, 0
    listing = work / "timeline.txt"
    for start, clip in pieces:
        gap = start - pos
        if gap > 0.001:
            sil = work / f"sil_{n:03}_{int(gap * 1000)}.wav"
            pr.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                    "-t", f"{gap:.3f}", str(sil)])
            parts.append(sil)
            n += 1
        parts.append(clip)
        pos = start + pr.media_duration(clip)
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    raw = work / "voice-raw.wav"
    pr.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(raw)])
    voice = work / "voice.wav"
    pr.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-af", f"apad=whole_dur={total:.3f}",
            "-t", f"{total:.3f}", str(voice)])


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
    lines, n = [], 1
    for line, start, speech in said:
        words = line.split()
        chunks = [" ".join(words[k:k + 7]) for k in range(0, len(words), 7)] or [""]
        chars = sum(len(c) for c in chunks) or 1
        t = start
        for c in chunks:
            d = speech * len(c) / chars
            lines += [str(n), f"{pr._srt_time(t)} --> {pr._srt_time(t + d)}", c, ""]
            n += 1
            t += d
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
