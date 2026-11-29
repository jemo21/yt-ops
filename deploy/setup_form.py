"""One-time setup form. Lets you paste API keys in your own browser so they are
written straight into /opt/yt-ops/.env on the server (never into a chat).

Protected by SETUP_CODE. Shuts itself off after a successful save.
Open:  https://<your-domain>/setup?code=<SETUP_CODE>
"""
import html
import os
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ENV = Path("/opt/yt-ops/.env")
DONE = Path("/opt/yt-ops/.configured")
CODE = os.environ["SETUP_CODE"]

FIELDS = [
    ("SHEET_ID", "Google Sheet ID (from the content board URL)", False),
    ("TELEGRAM_BOT_TOKEN", "Telegram bot token (from @BotFather)", True),
    ("TELEGRAM_CHAT_ID", "Your Telegram chat ID", False),
    ("GEMINI_API_KEY", "Google AI Studio API key (Nano Banana)", True),
    ("FAL_KEY", "fal.ai API key (Seedance)", True),
    ("ELEVENLABS_API_KEY", "ElevenLabs API key", True),
    ("ELEVENLABS_VOICE_ID", "ElevenLabs voice ID", False),
    ("AZURE_SPEECH_KEY", "Azure Speech key (Hindi, Urdu)", True),
    ("AZURE_SPEECH_REGION", "Azure Speech region, e.g. centralindia", False),
    ("ANTHROPIC_API_KEY", "Anthropic API key", True),
    ("IG_USER_ID", "Instagram business user ID (can add later)", False),
]

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>YT Ops setup</title>
<style>body{{font-family:system-ui,sans-serif;max-width:640px;margin:40px auto;padding:0 16px;color:#16171B}}
label{{display:block;margin:18px 0 6px;font-weight:600}}input{{width:100%;padding:10px;font-size:16px;box-sizing:border-box;border:1px solid #bbb;border-radius:8px}}
button{{margin-top:24px;padding:14px 24px;font-size:17px;border:0;border-radius:8px;background:#2B4BD6;color:#fff}}p.note{{color:#555}}</style></head>
<body><h1>YT Ops setup</h1><p class="note">Paste each key. Leave a box empty to add it later. Keys are saved only on this server.</p>
<form method="post" action="/setup?code={code}">{inputs}<button type="submit">Save and start</button></form></body></html>"""


class H(BaseHTTPRequestHandler):
    def ok_code(self):
        q = parse_qs(urlparse(self.path).query)
        return secrets.compare_digest(q.get("code", [""])[0], CODE)

    def send(self, status, body):
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        if DONE.exists():
            return self.send(410, "<h1>Setup is already done.</h1>")
        if not self.ok_code():
            return self.send(403, "<h1>Wrong or missing code.</h1>")
        inputs = "".join(
            f'<label for="{k}">{html.escape(label)}</label>'
            f'<input id="{k}" name="{k}" type="{"password" if secret else "text"}" autocomplete="off">'
            for k, label, secret in FIELDS)
        self.send(200, PAGE.format(code=html.escape(CODE), inputs=inputs))

    def do_POST(self):
        if DONE.exists() or not self.ok_code():
            return self.send(403, "<h1>Not allowed.</h1>")
        length = int(self.headers.get("Content-Length", 0))
        form = parse_qs(self.rfile.read(length).decode())
        lines = ENV.read_text().splitlines() if ENV.exists() else []
        values = {k: form.get(k, [""])[0].strip().replace("\n", "") for k, _, _ in FIELDS}
        out, seen = [], set()
        for line in lines:
            key = line.split("=", 1)[0]
            if key in values and values[key]:
                out.append(f"{key}={values[key]}")
                seen.add(key)
            else:
                out.append(line)
        out += [f"{k}={v}" for k, v in values.items() if v and k not in seen]
        ENV.write_text("\n".join(out) + "\n")
        os.chmod(ENV, 0o600)
        DONE.touch()
        self.send(200, "<h1>Saved.</h1><p>The system is starting. In about 3 minutes, open your domain to create the n8n account.</p>")

    def log_message(self, *a):
        pass


HTTPServer(("0.0.0.0", 9000), H).serve_forever()
