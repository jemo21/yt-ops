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


# Built-in copy of prices.json, used if that file is missing (it once was left out of the image,
# and every call was priced at $0). prices.json, when present, overrides these.
DEFAULT_PRICES = {
    "usd_to_inr": 95.0,
    "gemini-nano-banana-2.1": {"input_per_m": 1.50, "text_out_per_m": 7.50, "image_out_per_m": 30.00,
                               "per_image_fallback": 0.0336, "batch_discount": 0.5},
    "gemini-nano-banana-3": {"input_per_m": 1.50, "text_out_per_m": 7.50, "image_out_per_m": 30.00,
                               "per_image_fallback": 0.0336, "batch_discount": 0.5},
    "gemini-3.1-flash-tts-preview": {"input_per_m": 1.00, "audio_out_per_m": 20.00},
    "gemini-2.5-flash-preview-tts": {"input_per_m": 0.50, "audio_out_per_m": 10.00},
    "gemini-3.8-flash-tts": {"input_per_m": 0.50, "audio_out_per_m": 9.00, "flex_discount": 0.5,
                             "from_date": {"2027-01-01": {"input_per_m": 1.00, "audio_out_per_m": 18.00}}},
    "claude-sonnet-5-5": {"input_per_m": 2.00, "output_per_m": 10.00, "cache_read_per_m": 0.10,
                          "cache_write_per_m": 2.50, "batch_discount": 0.5},
    "motion_clip_estimate": 0.40,
    "elevenlabs_marginal": 0.0,
}
FREE_MODELS = ("elevenlabs",)  # paid by monthly plan: $0 per call is correct


def prices():
    out = dict(DEFAULT_PRICES)
    try:
        out.update(json.loads(PRICES_FILE.read_text()))
    except Exception:
        pass
    return out


def price_for(model, table=None):
    """Price entry for a model id, tolerating 'models/' prefixes and dated suffixes."""
    table = table or prices()
    m = (model or "").split("/")[-1].lower()
    if isinstance(table.get(m), dict):
        return table[m]
    keys = [k for k, v in table.items() if isinstance(v, dict)]
    for k in sorted(keys, key=len, reverse=True):
        if m.startswith(k) or k.startswith(m):
            return table[k]
    for word, k in (("sonnet", "claude-sonnet-5-5"), ("banana", "gemini-nano-banana-2.1"),
                    ("image", "gemini-nano-banana-2.1"), ("3.1-flash-tts", "gemini-3.1-flash-tts-preview"),
                    ("tts", "gemini-2.5-flash-preview-tts")):
        if word in m and k in table:
            return table[k]
    return {}


def on_date(p, date):
    """Price entry as it stands on an ISO date ("from_date" holds announced price changes)."""
    out = dict(p)
    for start, change in sorted((p.get("from_date") or {}).items()):
        if date >= start:
            out.update(change)
    return out


def voice_cost(p, date, input_tokens, audio_tokens, tier="standard"):
    p = on_date(p, date)
    cost = _m(input_tokens, p.get("input_per_m")) + _m(audio_tokens, p.get("audio_out_per_m"))
    return cost * p.get("flex_discount", 1) if tier == "flex" else cost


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


def gemini(kind, model, reply, fallback_image=False, tier="standard", batch=False, row=None, channel=None):
    """Gemini image or speech reply -> ledger line from usageMetadata."""
    p = price_for(model)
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
        extra = {"batch": True} if batch else {}
        if row is not None:  # the batch collector runs beside renders: name its own video
            extra.update(row=row, channel=channel or "")
        record("image", model, cost * (p.get("batch_discount", 0.5) if batch else 1),
               input_tokens=prompt, image_tokens=image_tokens, text_tokens=text_tokens, **extra)
    else:
        today = f"{datetime.datetime.now(IST):%Y-%m-%d}"
        record("voice", model, voice_cost(p, today, prompt, out, tier), input_tokens=prompt, audio_tokens=out,
               audio_seconds=round(out / 25, 1), tier=tier)


def anthropic(kind, model, usage_block, batch=False):
    p = price_for(model)
    u = usage_block or {}
    cost = (_m(u.get("input_tokens"), p.get("input_per_m")) + _m(u.get("output_tokens"), p.get("output_per_m"))
            + _m(u.get("cache_read_input_tokens"), p.get("cache_read_per_m"))
            + _m(u.get("cache_creation_input_tokens"), p.get("cache_write_per_m")))
    if batch:
        cost *= p.get("batch_discount", 0.5)
    record(kind, model, cost, input_tokens=u.get("input_tokens", 0), output_tokens=u.get("output_tokens", 0),
           cache_read=u.get("cache_read_input_tokens", 0), cache_write=u.get("cache_creation_input_tokens", 0),
           batch=bool(batch))


def cost_of(ln, table):
    """Re-price one ledger line from its recorded units with today's price list.
    Returns (usd, priced). Lines without token units (motion, ElevenLabs) keep their stored cost."""
    model = ln.get("model", "")
    if ln["kind"] == "motion" or any(f in model for f in FREE_MODELS):
        return ln.get("usd", 0.0), True
    p = price_for(model, table)
    if not p:
        return ln.get("usd", 0.0), bool(ln.get("usd"))
    if ln["kind"] == "image":
        if not (ln.get("input_tokens") or ln.get("image_tokens") or ln.get("text_tokens")):
            return p.get("per_image_fallback", 0.0), True
        cost = (_m(ln.get("input_tokens"), p.get("input_per_m")) + _m(ln.get("image_tokens"), p.get("image_out_per_m"))
                + _m(ln.get("text_tokens"), p.get("text_out_per_m")))
        return cost * (p.get("batch_discount", 0.5) if ln.get("batch") else 1), True
    if ln["kind"] == "voice":
        return voice_cost(p, str(ln.get("ts", ""))[:10], ln.get("input_tokens"), ln.get("audio_tokens"),
                          ln.get("tier", "standard")), True
    cost = (_m(ln.get("input_tokens"), p.get("input_per_m")) + _m(ln.get("output_tokens"), p.get("output_per_m"))
            + _m(ln.get("cache_read"), p.get("cache_read_per_m")) + _m(ln.get("cache_write"), p.get("cache_write_per_m")))
    if ln.get("batch") or (ln["kind"] == "scripts" and "batch" not in ln):
        cost *= p.get("batch_discount", 0.5)
    return cost, True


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
    table = prices()
    unpriced = set()
    for ln in lines:
        ln["usd"], ok = cost_of(ln, table)
        if not ok:
            unpriced.add(ln.get("model", "?"))
    by_kind, by_channel, by_row = {}, {}, {}
    image_modes = {"batch": {"calls": 0, "usd": 0.0}, "live": {"calls": 0, "usd": 0.0}}
    for ln in lines:
        if ln["kind"] == "image":
            m = image_modes["batch" if ln.get("batch") else "live"]
            m["calls"] += 1
            m["usd"] += ln["usd"]
        k = by_kind.setdefault(ln["kind"], {"calls": 0, "usd": 0.0})
        k["calls"] += 1
        k["usd"] += ln["usd"]
        ch = ln.get("channel") or "other"
        by_channel[ch] = by_channel.get(ch, 0.0) + ln["usd"]
        if ln.get("row"):
            by_row[ln["row"]] = by_row.get(ln["row"], 0.0) + ln["usd"]
    total = sum(ln["usd"] for ln in lines)
    rate = table.get("usd_to_inr", 95.0)
    return {"date": date, "calls": len(lines), "total_usd": round(total, 2), "total_inr": round(total * rate),
            "usd_to_inr": rate,
            "by_kind": {k: {"calls": v["calls"], "usd": round(v["usd"], 2)} for k, v in by_kind.items()},
            "by_channel": {k: round(v, 2) for k, v in by_channel.items()},
            "image_modes": {k: {"calls": v["calls"], "usd": round(v["usd"], 2)} for k, v in image_modes.items()},
            "top_videos": dict(sorted(((k, round(v, 2)) for k, v in by_row.items()), key=lambda x: -x[1])[:5]),
            "unpriced_models": sorted(unpriced),
            "not_included": "fixed monthly costs (server, ElevenLabs plan, subscriptions); motion clips are a per-clip estimate"}
