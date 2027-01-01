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
            import usage
            usage.CURRENT.update(row="brand-art", channel="all")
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


def start_batch_poller():
    try:
        import batch_pictures
        batch_pictures.poller()
    except Exception:
        traceback.print_exc()


threading.Thread(target=start_batch_poller, daemon=True).start()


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


@app.get("/usage")
def usage_day(date: str = "", x_token: str = Header(default="")):
    """Spend for one IST day (default yesterday), from the cost ledger. date=YYYY-MM-DD."""
    check(x_token)
    import usage
    if date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD")
    return usage.day_summary(date or None)


@app.post("/usage/add")
def usage_add(body: dict, x_token: str = Header(default="")):
    """n8n reports Claude script-batch usage: {"kind": "scripts", "model", "usage": {...}, "batch": true}."""
    check(x_token)
    import usage
    usage.CURRENT.update(row=str(body.get("row", ""))[:80], channel=str(body.get("channel", "all"))[:20])
    usage.anthropic(str(body.get("kind", "scripts"))[:20], str(body.get("model", "claude-sonnet-5-5"))[:60],
                    body.get("usage") or {}, batch=bool(body.get("batch", True)))
    return {"ok": True}


@app.post("/voice-samples")
def voice_samples(body: dict, x_token: str = Header(default="")):
    """Make short narration samples to compare voices: {"text", "label", "voices": [{"engine","voice",...}]}."""
    check(x_token)
    import voices
    return {"samples": voices.make_samples(str(body.get("text", ""))[:1500], body.get("voices", [])[:8],
                                           str(body.get("label", "sample")))}


@app.post("/prefetch")
def prefetch(body: dict, x_token: str = Header(default="")):
    """ALL · 01 sends the rows it just wrote: {"rows": [...]}. Their first drafts go to the half-price
    Gemini Batch API in the background (see batch_pictures.py)."""
    check(x_token)
    import batch_pictures
    rows = [r for r in (body.get("rows") or []) if isinstance(r, dict) and r.get("id")][:20]
    threading.Thread(target=lambda: [batch_pictures.submit(r) for r in rows], daemon=True).start()
    return {"queued": [r["id"] for r in rows]}


@app.get("/prefetch")
def prefetch_status(ids: str = "", x_token: str = Header(default="")):
    check(x_token)
    import batch_pictures
    return batch_pictures.status(set(filter(None, ids.split(","))) or None)


@app.post("/model-test")
def model_test_start(body: dict, x_token: str = Header(default="")):
    """Draw chosen scenes of a board row with two image models side by side (model_test.py). Paid."""
    check(x_token)
    import model_test
    try:
        return model_test.start(body)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/model-test")
def model_test_status(row: str, x_token: str = Header(default="")):
    check(x_token)
    import model_test
    return model_test.status(row)


@app.get("/health")
def health():
    """busy = a video is being made, or a finished one has not been collected by n8n yet
    (n8n checks every few minutes; a restart in between would lose the result)."""
    now = time.time()
    busy = any(j.get("status") in ("queued", "running")
               or (not j.get("fetched") and now - j.get("finished", 0) < 1800)
               for j in JOBS.values())
    return {"ok": True, "busy": busy, "features": ["twins", "voice-samples", "review-cache", "hindi-lint", "dub", "dub2", "dub3", "tin-minecraft", "reuse-pictures", "gemini-retry", "loudnorm", "usage-ledger", "dub4", "no-tusks", "one-trunk", "fix-edit", "from-fix", "motion-status", "tts-3.8", "tts-3.8-only", "batch-pictures", "batch-state-none", "continuity-bible"]}  # features: lets n8n/Claude check the deployed code


@app.get("/motion-status")
def motion_status(x_token: str = Header(default="")):
    """Which motion provider is active and, for OpenRouter, whether the key works and has credit.
    Free: makes no video. Never returns the key."""
    check(x_token)
    import requests
    import produce
    out = {"provider": produce.motion_provider() or "none", "max_motion_shots": produce.MAX_MOTION_SHOTS,
           "env_choice": os.environ.get("MOTION_PROVIDER", ""), "keys_set": {
               "openrouter": bool(produce.OPENROUTER_KEY), "byteplus": bool(produce.ARK_KEY), "fal": bool(produce.FAL_KEY)},
           "openrouter_model": produce.OPENROUTER_VIDEO_MODEL}
    if produce.OPENROUTER_KEY:
        try:
            h = {"Authorization": f"Bearer {produce.OPENROUTER_KEY}"}
            k = requests.get("https://openrouter.ai/api/v1/key", headers=h, timeout=20)
            out["openrouter_key"] = {"http": k.status_code, **({kk: k.json().get("data", {}).get(kk) for kk in
                                     ("label", "limit", "limit_remaining", "usage", "is_free_tier")} if k.ok else {"error": k.text[:200]})}
            c = requests.get("https://openrouter.ai/api/v1/credits", headers=h, timeout=20)
            out["openrouter_credits"] = c.json().get("data") if c.ok else {"http": c.status_code, "error": c.text[:200]}
        except Exception as e:
            out["openrouter_error"] = str(e)[:200]
    return out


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
