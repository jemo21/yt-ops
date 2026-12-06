"""Tiny web API so n8n can ask the producer to make a video.

POST /produce   body = one content-board row (JSON)  -> {"job_id": "..."}
GET  /jobs/{id} -> {"status": "running" | "done" | "error", "result": {...}, "error": "..."}
GET  /health    -> {"ok": true}
Finished files are served by Caddy at https://<your-domain>/files/<name>.
"""
import re
import os
import threading
import time
import traceback
import uuid
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException

from produce import produce


def make_brand():
    """Channel artwork, made once in the background at start-up (see brand.py)."""
    try:
        import brand
        import produce as pr

        def draw_art(prompt, aspect, dest):
            try:
                pr.gemini_image(prompt, aspect, dest, pr.THUMB_MODEL, size="2K")
            except Exception:
                pr.gemini_image(prompt, aspect, dest, pr.THUMB_MODEL)

        with LOCK:
            made = brand.make_all(pr.OUT_DIR, pr.cast_portraits(), draw_art)
        if made:
            print(f"[producer] brand artwork made: {made}", flush=True)
    except Exception:
        traceback.print_exc()

app = FastAPI()
JOBS = {}
TOKEN = os.environ.get("PRODUCER_TOKEN", "")
LOCK = threading.Semaphore(1)  # one render at a time on a small VPS
threading.Thread(target=lambda: make_brand(), daemon=True).start()


def check(token):
    if TOKEN and token != TOKEN:
        raise HTTPException(status_code=401, detail="bad token")


def worker(job_id, row):
    with LOCK:
        try:
            JOBS[job_id] = {"status": "running", "row_id": row.get("id")}
            JOBS[job_id] = {"status": "done", "result": produce(row), "finished": time.time()}
        except Exception as e:
            traceback.print_exc()
            msg = re.sub(r"(key=|token=|api[_-]?key=)[^&\s\"']+", r"\1***", str(e))  # never leak secrets
            JOBS[job_id] = {"status": "error", "error": msg[:500], "row_id": row.get("id"), "finished": time.time()}


@app.post("/voice-samples")
def voice_samples(body: dict, x_token: str = Header(default="")):
    """Make short narration samples to compare voices: {"text", "label", "voices": [{"engine","voice",...}]}."""
    check(x_token)
    import voices
    return {"samples": voices.make_samples(str(body.get("text", ""))[:1500], body.get("voices", [])[:8],
                                           str(body.get("label", "sample")))}


@app.get("/health")
def health():
    """busy = a video is being made, or a finished one has not been collected by n8n yet
    (n8n checks every few minutes; a restart in between would lose the result)."""
    now = time.time()
    busy = any(j.get("status") in ("queued", "running")
               or (not j.get("fetched") and now - j.get("finished", 0) < 1800)
               for j in JOBS.values())
    return {"ok": True, "busy": busy, "features": ["twins", "voice-samples", "review-cache", "hindi-lint", "dub", "dub2", "dub3", "tin-minecraft", "reuse-pictures", "gemini-retry", "loudnorm", "dub4"]}  # features: lets n8n/Claude check the deployed code


@app.get("/clips")
def clips(x_token: str = Header(default="")):
    """List gameplay clips with their notes, so scripts describe only real footage."""
    check(x_token)
    root = Path(os.environ.get("CLIPS_DIR", "/data/clips"))
    out = []
    for f in sorted(root.rglob("*.mp4")):
        note = f.with_suffix(".txt")
        out.append({"file": f.name,
                    "note": note.read_text(encoding="utf-8").strip() if note.exists() else "",
                    "added": int(f.stat().st_mtime)})
    return {"clips": out[-150:]}


@app.post("/produce")
def start(row: dict, x_token: str = Header(default="")):
    check(x_token)
    if not row.get("id") or not row.get("script") or not row.get("scene_prompts"):
        raise HTTPException(status_code=400, detail="row needs id, script, scene_prompts")
    job_id = uuid.uuid4().hex[:12]
    JOBS[job_id] = {"status": "queued", "row_id": row.get("id")}
    threading.Thread(target=worker, args=(job_id, row), daemon=True).start()
    return {"job_id": job_id}


@app.get("/jobs/{job_id}")
def status(job_id: str, x_token: str = Header(default="")):
    check(x_token)
    if job_id not in JOBS:
        raise HTTPException(status_code=404, detail="unknown job")
    job = JOBS[job_id]
    if job.get("status") in ("done", "error"):
        job["fetched"] = True
    return {k: v for k, v in job.items() if k not in ("fetched", "finished")}
