"""Cost ledger: every paid API call writes one line with its measured usage and its cost in USD.

Lines go to /data/usage/YYYY-MM-DD.jsonl (IST dates). Usage numbers come from the API's own reply
(Gemini usageMetadata, Anthropic usage), so totals track the real bill; prices come from prices.json.
GET /usage?date=YYYY-MM-DD in app.py sums a day for the morning health check.
"""
import datetime
import json
import os
import threading
from pathlib import Path

USAGE_DIR = Path(os.environ.get("USAGE_DIR", "/data/usage"))
PRICES_FILE = Path(__file__).with_name("prices.json")
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
CURRENT = {"row": "", "channel": ""}  # set by produce() so each cost is tied to a video
_lock = threading.Lock()


def prices():
    try:
        return json.loads(PRICES_FILE.read_text())
    except Exception:
        return {}


def _m(n, rate):
    return (n or 0) / 1_000_000 * (rate or 0)


def record(kind, model, cost_usd, **units):
    """Never raises: a ledger problem must not stop a render."""
    try:
        now = datetime.datetime.now(IST)
        line = {"ts": now.isoformat(timespec="seconds"), "kind": kind, "model": model,
                "row": CURRENT.get("row", ""), "channel": CURRENT.get("channel", ""),
                "usd": round(float(cost_usd), 6), **units}
        USAGE_DIR.mkdir(parents=True, exist_ok=True)
        with _lock, open(USAGE_DIR / f"{now:%Y-%m-%d}.jsonl", "a") as f:
            f.write(json.dumps(line) + "\n")
    except Exception as e:
        print(f"[producer] usage ledger: {e}", flush=True)


def gemini(kind, model, reply, fallback_image=False):
    """Gemini image or speech reply -> ledger line from usageMetadata."""
    p = prices().get(model, {})
    um = reply.get("usageMetadata") or {}
    prompt = um.get("promptTokenCount", 0)
    out = um.get("candidatesTokenCount", 0)
    thoughts = um.get("thoughtsTokenCount", 0)
    if kind == "image":
        image_tokens = sum(d.get("tokenCount", 0) for d in um.get("candidatesTokensDetails", [])
                           if d.get("modality") == "IMAGE") or out
        text_tokens = max(out - image_tokens, 0) + thoughts
        cost = (_m(prompt, p.get("input_per_m")) + _m(image_tokens, p.get("image_out_per_m"))
                + _m(text_tokens, p.get("text_out_per_m")))
        if not um and fallback_image:
            cost = p.get("per_image_fallback", 0)
        record("image", model, cost, input_tokens=prompt, image_tokens=image_tokens, text_tokens=text_tokens)
    else:
        cost = _m(prompt, p.get("input_per_m")) + _m(out, p.get("audio_out_per_m"))
        record("voice", model, cost, input_tokens=prompt, audio_tokens=out, audio_seconds=round(out / 25, 1))


def anthropic(kind, model, usage_block, batch=False):
    p = prices().get(model, {})
    u = usage_block or {}
    cost = (_m(u.get("input_tokens"), p.get("input_per_m")) + _m(u.get("output_tokens"), p.get("output_per_m"))
            + _m(u.get("cache_read_input_tokens"), p.get("cache_read_per_m"))
            + _m(u.get("cache_creation_input_tokens"), p.get("cache_write_per_m")))
    if batch:
        cost *= p.get("batch_discount", 0.5)
    record(kind, model, cost, input_tokens=u.get("input_tokens", 0), output_tokens=u.get("output_tokens", 0),
           cache_read=u.get("cache_read_input_tokens", 0), cache_write=u.get("cache_creation_input_tokens", 0))


def day_summary(date=None):
    """Totals for one IST day (default: yesterday)."""
    if not date:
        date = (datetime.datetime.now(IST) - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    path = USAGE_DIR / f"{date}.jsonl"
    lines = []
    if path.exists():
        for raw in path.read_text().splitlines():
            try:
                lines.append(json.loads(raw))
            except ValueError:
                pass
    by_kind, by_channel, by_row = {}, {}, {}
    for ln in lines:
        k = by_kind.setdefault(ln["kind"], {"calls": 0, "usd": 0.0})
        k["calls"] += 1
        k["usd"] += ln["usd"]
        ch = ln.get("channel") or "other"
        by_channel[ch] = by_channel.get(ch, 0.0) + ln["usd"]
        if ln.get("row"):
            by_row[ln["row"]] = by_row.get(ln["row"], 0.0) + ln["usd"]
    total = sum(ln["usd"] for ln in lines)
    rate = prices().get("usd_to_inr", 95.0)
    return {"date": date, "calls": len(lines), "total_usd": round(total, 2), "total_inr": round(total * rate),
            "usd_to_inr": rate,
            "by_kind": {k: {"calls": v["calls"], "usd": round(v["usd"], 2)} for k, v in by_kind.items()},
            "by_channel": {k: round(v, 2) for k, v in by_channel.items()},
            "top_videos": dict(sorted(((k, round(v, 2)) for k, v in by_row.items()), key=lambda x: -x[1])[:5]),
            "not_included": "fixed monthly costs (server, ElevenLabs plan, subscriptions); motion clips are a per-clip estimate"}
