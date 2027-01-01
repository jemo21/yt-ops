"""Side-by-side picture test of image models on real storyboard scenes (cost scout, Jan 2027).

POST /model-test {"row": {...board row...}, "scenes": [3, 7, 12], "models": ["gemini-nano-banana-2.1",
"gemini-nano-banana-3"]} draws each chosen scene once with every model, from exactly the request a render
would send (same prompt, cast portraits and continuity references), and runs the usual picture review on
each. Nothing in the video's own work folder is written or replaced: results go to
/files/compare/<row id>/<model>/scene_NNN.png, with a summary in /files/compare/<row id>/result.json.

Every draw and review is paid and lands in the cost ledger as usual (about Rs 7 per scene for two models).
"""
import json
import threading
import time

import continuity
import director
import produce as pr

DEFAULT_MODELS = ["gemini-nano-banana-2.1", "gemini-nano-banana-3"]
MAX_SCENES = 12


def _dir(rid):
    return pr.OUT_DIR / "compare" / str(rid)


def _url(path):
    return f"{pr.PUBLIC_BASE_URL}/files/{path.relative_to(pr.OUT_DIR)}"


def _scenes(row):
    sp = row["scene_prompts"]
    return json.loads(sp) if isinstance(sp, str) else sp


def run(row, picks, models):
    rid = str(row["id"])
    out = _dir(rid)
    out.mkdir(parents=True, exist_ok=True)
    channel, fmt = row.get("channel", ""), row.get("format", "long")
    style = row.get("style") or pr.STYLES.get(channel, "")
    aspect = pr.SIZES[fmt][2]
    scenes = continuity.prepare(_scenes(row))
    work = pr.OUT_DIR / "work" / rid  # read only: continuity references come from the finished pictures
    result = {"row": rid, "title": row.get("title", ""), "models": models, "state": "running",
              "started": time.strftime("%Y-%m-%d %H:%M"), "scenes": []}
    summary = out / "result.json"
    try:
        for i in picks:
            if i >= len(scenes):
                continue
            sc = scenes[i]
            if not isinstance(sc, dict) or "clip" in sc or sc.get("from") or sc.get("fix"):
                continue
            prompt, refs = pr.first_draw(sc, style, channel, scenes, i, work, pr.scene_picture(work))
            entry = {"scene": i, "say": str(sc.get("say", ""))[:160], "shot": director.shot_of(sc)[:240],
                     "by_model": {}}
            for model in models:
                dest = out / model / f"scene_{i:03}.png"
                dest.parent.mkdir(parents=True, exist_ok=True)
                try:
                    pr.gemini_image(prompt, aspect, dest, model=model, refs=refs)
                    ok, problems = director.review(dest, sc, refs=[r for r in refs if not isinstance(r, tuple)],
                                                   channel=channel)
                    entry["by_model"][model] = {"url": _url(dest), "passed_review": bool(ok), "problems": problems}
                except Exception as e:
                    entry["by_model"][model] = {"error": str(e)[:300]}
            result["scenes"].append(entry)
            summary.write_text(json.dumps(result, indent=1))
        result["pass_rate"] = {}
        for model in models:
            tried = [s["by_model"].get(model, {}) for s in result["scenes"]]
            result["pass_rate"][model] = f"{sum(1 for t in tried if t.get('passed_review'))}/{len(tried)}"
        result["state"] = "done"
    except Exception as e:
        result["state"], result["error"] = "failed", str(e)[:300]
    finally:
        summary.write_text(json.dumps(result, indent=1))
    return result


def start(body):
    row = body.get("row") or {}
    if not row.get("id") or not row.get("scene_prompts"):
        raise ValueError("row with id and scene_prompts is required")
    models = [str(m) for m in (body.get("models") or DEFAULT_MODELS)][:3]
    picks = [int(i) for i in (body.get("scenes") or [])][:MAX_SCENES]
    if not picks:
        n = len(_scenes(row))
        picks = list(range(0, n, max(1, n // 6)))[:6]  # six scenes spread through the video
    threading.Thread(target=run, args=(row, picks, models), daemon=True).start()
    return {"row": row["id"], "scenes": picks, "models": models,
            "result": _url(_dir(row["id"]) / "result.json")}


def status(rid):
    path = _dir(rid) / "result.json"
    return json.loads(path.read_text()) if path.exists() else {"row": rid, "state": "not started"}
