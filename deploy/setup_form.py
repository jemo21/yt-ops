"""Key form. Paste API keys in your own browser; they are written straight into
/opt/yt-ops/.env on the server (never into a chat). Reusable any time:
empty boxes keep the value already saved.

Open:  https://<your-domain>/keys?code=<SETUP_CODE>
Saving changes .env; a systemd watcher on the server then restarts the services.
"""
import html
import os
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ENV = Path("/opt/yt-ops/.env")
CODE = os.environ.get("SETUP_CODE", "")

FIELDS = [
    ("SHEET_ID", "Google Sheet ID (from the content board URL)", False),
    ("TELEGRAM_BOT_TOKEN", "Telegram bot token (from @BotFather)", True),
    ("TELEGRAM_CHAT_ID", "Your Telegram chat ID", False),
    ("GEMINI_API_KEY", "Google AI Studio API key (Nano Banana)", True),
    ("OPENROUTER_API_KEY", "OpenRouter API key (Seedance motion, option 1)", True),
    ("ARK_API_KEY", "BytePlus ModelArk API key (Seedance motion, option 2)", True),
    ("FAL_KEY", "fal.ai API key (Seedance motion, option 3)", True),
    ("MOTION_PROVIDER", "Motion provider: openrouter, byteplus, fal or off (blank = first key found)", False),
    ("ELEVENLABS_API_KEY", "ElevenLabs API key", True),
    ("ELEVENLABS_VOICE_ID", "ElevenLabs voice ID", False),
    ("AZURE_SPEECH_KEY", "Azure Speech key (Hindi, Urdu)", True),
    ("AZURE_SPEECH_REGION", "Azure Speech region, e.g. centralindia", False),
    ("ANTHROPIC_API_KEY", "Anthropic API key", True),
    ("IG_USER_ID", "Instagram business user ID", False),
    ("PUBLISH_MODE", "Publish mode: private (testing) or public (live)", False),
]

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>YT Ops keys</title>
<style>body{{font-family:system-ui,sans-serif;max-width:640px;margin:40px auto;padding:0 16px;color:#16171B}}
label{{display:block;margin:18px 0 6px;font-weight:600}}input{{width:100%;padding:10px;font-size:16px;box-sizing:border-box;border:1px solid #bbb;border-radius:8px}}
.sec{{-webkit-text-security:disc}}.s{{color:#1E7A55;font-weight:400}}.m{{color:#B4235A;font-weight:400}}
button{{margin-top:24px;padding:14px 24px;font-size:17px;border:0;border-radius:8px;background:#2B4BD6;color:#fff}}p.note{{color:#555}}</style></head>
<body><h1>YT Ops keys</h1>{msg}<p class="note">Paste only the keys you want to add or change. Empty boxes keep what is saved. Keys stay on this server.</p>
<form method="post" action="/keys?code={code}" autocomplete="off" onkeydown="return event.key!='Enter'">{inputs}<button type="submit">Save</button></form></body></html>"""


def current():
    vals = {}
    if ENV.exists():
        for line in ENV.read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                vals[k] = v
    return vals


class H(BaseHTTPRequestHandler):
    def ok_code(self):
        q = parse_qs(urlparse(self.path).query)
        return bool(CODE) and secrets.compare_digest(q.get("code", [""])[0], CODE)

    def send(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body.encode())

    def page(self, msg=""):
        vals = current()
        inputs = "".join(
            f'<label for="f_{k}">{html.escape(label)} '
            f'{"<span class=s>(saved)</span>" if vals.get(k) else "<span class=m>(missing)</span>"}</label>'
            f'<input id="f_{k}" name="{k}" type="text" autocomplete="off" data-lpignore="true" data-1p-ignore '
            f'spellcheck="false" {"class=sec" if secret else ""} readonly onfocus="this.removeAttribute(\'readonly\')">'
            for k, label, secret in FIELDS)
        return PAGE.format(code=html.escape(CODE), inputs=inputs, msg=msg)

    def do_GET(self):
        if not self.ok_code():
            return self.send(403, "<h1>Wrong or missing code.</h1>")
        self.send(200, self.page())

    def do_POST(self):
        if not self.ok_code():
            return self.send(403, "<h1>Not allowed.</h1>")
        length = int(self.headers.get("Content-Length", 0))
        form = parse_qs(self.rfile.read(length).decode())
        new = {k: form.get(k, [""])[0].strip().replace("\n", "") for k, _, _ in FIELDS}
        new = {k: v for k, v in new.items() if v}
        lines = ENV.read_text().splitlines() if ENV.exists() else []
        out, seen = [], set()
        for line in lines:
            key = line.split("=", 1)[0]
            if key in new:
                out.append(f"{key}={new[key]}")
                seen.add(key)
            else:
                out.append(line)
        out += [f"{k}={v}" for k, v in new.items() if k not in seen]
        ENV.write_text("\n".join(out) + "\n")
        os.chmod(ENV, 0o600)
        Path("/opt/yt-ops/.configured").touch()
        names = ", ".join(new) or "nothing"
        self.send(200, self.page(f"<p class=s><b>Saved: {html.escape(names)}.</b> Services restart in about a minute.</p>"))

    def log_message(self, *a):
        pass


HTTPServer(("0.0.0.0", 9000), H).serve_forever()
