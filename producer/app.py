"""Tiny web API so n8n can ask the producer to make a video.

POST /produce   body = one content-board row (JSON)  -> {"job_id": "..."}
GET  /jobs/{id} -> {"status": "running" | "done" | "error", "result": {...}, "error": "..."}
GET  /health    -> {"ok": true}
Finished files are served by Caddy at https://<your-domain>/files/<name>.
"""
import os
import threading
import traceback
import uuid
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException

from produce import produce

app = FastAPI()
JOBS = {}
TOKEN = os.environ.get("PRODUCER_TOKEN", "")
LOCK = threading.Semaphore(1)  # one render at a time on a small VPS


def check(token):
    if TOKEN and token != TOKEN:
        raise HTTPException(status_code=401, detail="bad token")


def worker(job_id, row):
    with LOCK:
        try:
            JOBS[job_id] = {"status": "running", "row_id": row.get("id")}
            JOBS[job_id] = {"status": "done", "result": produce(row)}
        except Exception as e:
            traceback.print_exc()
            JOBS[job_id] = {"status": "error", "error": str(e)[:500], "row_id": row.get("id")}


@app.get("/health")
def health():
    return {"ok": True}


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
    return JOBS[job_id]
