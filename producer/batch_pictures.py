"""Half-price first drafts of scene pictures through the Gemini Batch API (owner, 9 Dec 2026).

When ALL · 01 writes a script (two days before it goes out), it calls POST /prefetch. Here every scene
that will be drawn gets the exact request draw_scene would send for its first try. They go to Google
as one batch job, at half the normal price. A background thread collects the results and saves each one
as work/<row>/scene_NNN.batch.png, next to the hash of the request that made it.

At render time draw_scene uses a saved draft only if its hash matches the request it would send now, so
an edited scene is drawn fresh. The reviewer checks the draft exactly like a normally drawn picture,
and every redraw is made the normal way. If a batch is not ready in time, the render draws live and the
batch is cancelled. Pictures are therefore the same as before; only the first draft is cheaper.

Storyboards with an episode bible (continuity.py) go in two waves: first the place plates are drawn live,
then every scene that opens a moment goes in wave 1 with its plate attached. When wave 1 is back, the scenes
that continue a moment go in wave 2 with that moment's opening picture attached. Both waves are half price.
"""
import base64
import datetime
import hashlib
import json
import threading
import time
import traceback

import requests

import continuity
import director
import produce as pr
import usage

API = "https://generativelanguage.googleapis.com"
STATE_DIR = pr.OUT_DIR / "batches"
POLL_EVERY = 300            # seconds between checks of pending batches
GIVE_UP_AFTER = 47 * 3600   # Google expires a batch after 48 h
_lock = threading.Lock()


def _headers():
    return {"x-goog-api-key": pr.GEMINI_KEY}


def request_key(body):
    return hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()[:16]


def _scenes(row):
    sc = row.get("scene_prompts")
    return json.loads(sc) if isinstance(sc, str) else (sc or [])


def first_drafts(row, wave=1):
    """[(scene index, request body)] for the scenes a render of this row would draw. Mirrors produce():
    clips, reused pictures, fixes, twins, dubs and compilations are left to the normal render.
    wave 2: scenes that continue a moment whose opening picture came back in wave 1."""
    notes = str(row.get("notes", "")).lower()
    if any(w in notes for w in ("dub of ", "pictures from ", "keep pictures")):
        return []
    scenes = _scenes(row)
    if not scenes or any("compile" in s for s in scenes if isinstance(s, dict)):
        return []
    fmt, channel = row.get("format", "long"), row.get("channel", "")
    if director.lint(scenes, fmt, language=row.get("language", "en"), channel=channel):
        return []  # the render will refuse this script; drawing it would be wasted
    style = row.get("style") or pr.STYLES.get(channel, "")
    aspect = pr.SIZES[fmt][2]
    work = pr.OUT_DIR / "work" / str(row["id"])
    scenes = continuity.prepare(scenes)
    bible = bool(continuity.bible_of(scenes))
    if bible and wave == 1:
        work.mkdir(parents=True, exist_ok=True)
        try:  # drawn live, once: every scene in that place carries it as a reference
            pr.ensure_plates(scenes, style, aspect, work, channel)
        except Exception as e:
            pr.log(f"batch pictures: {row['id']}: plates failed ({e}); scenes go without them")

    def picture(j):  # wave 2 uses wave 1's drafts; at render they are the scene pictures, byte for byte
        done = work / f"scene_{j:03}.png"
        return done if done.exists() else work / f"scene_{j:03}.batch.png"
    out = []
    for i, sc in enumerate(scenes):
        if not isinstance(sc, dict) or "clip" in sc or sc.get("from") or sc.get("fix"):
            continue
        if (work / f"scene_{i:03}.png").exists():
            continue
        a = continuity.anchor_of(scenes, i) if bible else None
        waits = a is not None and not (work / f"scene_{a:03}.png").exists()
        if waits != (wave == 2):
            continue
        if wave == 2 and not picture(a).exists():
            continue  # its opening picture did not come back: the render draws both live
        prompt, refs = pr.first_draw(sc, style, channel, scenes, i, work, picture)
        try:
            out.append((i, pr.image_request(prompt, aspect, refs)))
        except ValueError:  # a blocked word: the render reports it
            continue
    return out


def _state_path(rid):
    return STATE_DIR / f"{rid}.json"


def _save_state(st):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = _state_path(st["row"]).with_suffix(".tmp")
    tmp.write_text(json.dumps(st))
    tmp.replace(_state_path(st["row"]))


def submit(row):
    """Upload one JSONL file with the row's first drafts and start a batch job. Never raises."""
    rid = str(row.get("id", ""))
    try:
        if not rid or _state_path(rid).exists():
            return {"row": rid, "skipped": "already submitted" if rid else "no id"}
        drafts = first_drafts(row)
        if not drafts:  # recorded, so 02 Publish knows this row needn't wait for pictures
            _save_state({"row": rid, "channel": row.get("channel", ""), "keys": {}, "submitted": time.time(),
                         "state": "NONE", "detail": "nothing to draw in batch"})
            return {"row": rid, "skipped": "nothing to draw"}
        st = {"row": rid, "channel": row.get("channel", ""), **_start(rid, drafts), "submitted": time.time(),
              "state": "PENDING", "wave": 1}
        if continuity.bible_of(_scenes(row)):
            st["row_data"] = row  # wave 2 is worked out from it when wave 1 is back
        _save_state(st)
        pr.log(f"batch pictures: {rid}: {len(drafts)} first drafts sent ({st['batch']})")
        return {"row": rid, "batch": st["batch"], "pictures": len(drafts)}
    except Exception as e:
        traceback.print_exc()
        if rid and not _state_path(rid).exists():  # the render draws live; it needn't wait
            _save_state({"row": rid, "channel": row.get("channel", ""), "keys": {}, "submitted": time.time(),
                         "state": "ERROR", "detail": str(e)[:300]})
        return {"row": rid, "error": str(e)[:300]}


def _start(rid, drafts, wave=1):
    """Upload the requests as one JSONL file and start a batch job. Returns batch, input_file and keys."""
    lines = "".join(json.dumps({"key": f"{rid}|{i}", "request": body}) + "\n" for i, body in drafts)
    data = lines.encode()
    start = requests.post(f"{API}/upload/v1beta/files", timeout=60, json={"file": {"display_name": f"{rid}.jsonl"}},
                          headers={**_headers(), "X-Goog-Upload-Protocol": "resumable",
                                   "X-Goog-Upload-Command": "start",
                                   "X-Goog-Upload-Header-Content-Length": str(len(data)),
                                   "X-Goog-Upload-Header-Content-Type": "application/jsonl"})
    start.raise_for_status()
    up = requests.post(start.headers["x-goog-upload-url"], data=data, timeout=600,
                       headers={"Content-Length": str(len(data)), "X-Goog-Upload-Offset": "0",
                                "X-Goog-Upload-Command": "upload, finalize"})
    up.raise_for_status()
    file_name = up.json()["file"]["name"]
    name = f"pictures {rid}" + (f" wave {wave}" if wave > 1 else "")
    r = requests.post(f"{API}/v1beta/models/{pr.IMAGE_MODEL}:batchGenerateContent", headers=_headers(), timeout=60,
                      json={"batch": {"display_name": name, "input_config": {"file_name": file_name}}})
    r.raise_for_status()
    return {"batch": r.json()["name"], "input_file": file_name,
            "keys": {str(i): request_key(body) for i, body in drafts}}


def _field(job, *paths):
    """The batch API's JSON shape differs between its own examples: try each path."""
    for path in paths:
        v = job
        for k in path:
            v = v.get(k) if isinstance(v, dict) else None
        if v:
            return v
    return None


def _collect(st, job):
    out_file = _field(job, ("response", "responsesFile"), ("dest", "fileName"), ("metadata", "output", "responsesFile"),
                      ("response", "dest", "fileName"), ("metadata", "dest", "fileName"), ("dest", "file_name"))
    if not out_file:
        raise RuntimeError(f"no results file in {json.dumps(job)[:400]}")
    r = requests.get(f"{API}/download/v1beta/{out_file}:download", params={"alt": "media"}, headers=_headers(),
                     timeout=900)
    r.raise_for_status()
    work = pr.OUT_DIR / "work" / st["row"]
    work.mkdir(parents=True, exist_ok=True)
    saved, failed = 0, 0
    for raw in r.text.splitlines():
        if not raw.strip():
            continue
        line = json.loads(raw)
        key = str(line.get("key") or (line.get("metadata") or {}).get("key", ""))
        i = key.split("|")[-1]
        reply = line.get("response") or {}
        parts, _why = pr.gemini_parts(reply) if reply else (None, "error")
        usage.gemini("image", pr.IMAGE_MODEL, reply, fallback_image=bool(parts), batch=True,
                     row=st["row"], channel=st.get("channel", ""))
        data = next(((p.get("inlineData") or p.get("inline_data"))["data"] for p in parts or []
                     if p.get("inlineData") or p.get("inline_data")), None)
        if not data or i not in st["keys"]:
            failed += 1
            continue
        (work / f"scene_{int(i):03}.batch.png").write_bytes(base64.b64decode(data))
        (work / f"scene_{int(i):03}.batch.key").write_text(st["keys"][i])
        saved += 1
    saved += st.get("saved") or 0
    failed += st.get("failed") or 0
    st.update(state="SUCCEEDED", saved=saved, failed=failed, finished=time.time())
    pr.log(f"batch pictures: {st['row']}: {saved} drafts saved, {failed} missing")
    if st.get("row_data") and st.get("wave", 1) == 1:
        _second_wave(st)


def _second_wave(st):
    """Send the scenes that continue a moment, now that their opening pictures are back."""
    try:
        drafts = first_drafts(st["row_data"], wave=2)
        if not drafts:
            return
        started = _start(st["row"], drafts, wave=2)
        st.update(batch=started["batch"], input_file=started["input_file"], keys={**st["keys"], **started["keys"]},
                  state="PENDING", wave=2, wave_submitted=time.time())
        pr.log(f"batch pictures: {st['row']}: wave 2, {len(drafts)} continuing scenes sent ({st['batch']})")
    except Exception as e:  # the render draws those scenes live
        traceback.print_exc()
        st["detail"] = f"wave 2 not sent: {str(e)[:250]}"


def check_all():
    """Check every pending batch once."""
    if not STATE_DIR.exists():
        return
    for path in sorted(STATE_DIR.glob("*.json")):
        with _lock:
            try:
                st = json.loads(path.read_text())
                if st.get("state") not in ("PENDING", "RUNNING"):
                    continue
                r = requests.get(f"{API}/v1beta/{st['batch']}", headers=_headers(), timeout=60)
                r.raise_for_status()
                job = r.json()
                state = str(_field(job, ("metadata", "state"), ("state",)) or "")
                if state.endswith("SUCCEEDED"):
                    _collect(st, job)
                elif any(state.endswith(s) for s in ("FAILED", "CANCELLED", "EXPIRED")):
                    st.update(state=state.split("_")[-1], finished=time.time(), detail=json.dumps(job)[:500])
                    pr.log(f"batch pictures: {st['row']}: batch {state}; the render will draw live")
                elif time.time() - st.get("wave_submitted", st["submitted"]) > GIVE_UP_AFTER:
                    cancel(st, "too old")
                else:
                    st["state"] = "RUNNING" if "RUNNING" in state else "PENDING"
                _save_state(st)
            except Exception as e:
                pr.log(f"batch pictures: check of {path.name} failed: {e}")


def cancel(st, why):
    try:
        requests.post(f"{API}/v1beta/{st['batch']}:cancel", headers=_headers(), timeout=60)
    except Exception:
        pass
    st.update(state="CANCELLED", finished=time.time(), detail=why)
    pr.log(f"batch pictures: {st['row']}: cancelled ({why})")


def before_render(rid):
    """Called by produce(): collect a finished batch now; cancel one still running (the render draws live)."""
    path = _state_path(rid)
    if not path.exists():
        return
    check_all()
    with _lock:
        st = json.loads(path.read_text())
        if st.get("state") in ("PENDING", "RUNNING"):
            cancel(st, "render started before the batch finished")
            _save_state(st)


def status(ids=None):
    out = {}
    if STATE_DIR.exists():
        for path in STATE_DIR.glob("*.json"):
            st = json.loads(path.read_text())
            if ids and st["row"] not in ids:
                continue
            out[st["row"]] = {k: st.get(k) for k in ("state", "batch", "saved", "failed", "detail", "wave")} | {
                "pictures": len(st.get("keys", {})), "submitted_ts": st["submitted"],
                "submitted": datetime.datetime.fromtimestamp(st["submitted"]).isoformat(timespec="minutes")}
    return out


def poller():
    while True:
        time.sleep(POLL_EVERY)
        try:
            check_all()
        except Exception:
            traceback.print_exc()
