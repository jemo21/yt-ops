# YouTube automation starter kit

Goes with the "YouTube automation playbook" doc. Follow its Option A steps 1–6, using this kit.

## Channel codes

Every channel has a 3-letter code used everywhere: sheet tab, workflow name prefix, Telegram tag, row id prefix.

| Code | Channel | Board `channel` value |
| --- | --- | --- |
| GAF | Gullu & Friends (English kids) | kids_en |
| GAD | Gullu Aur Dost (Hindi kids) | kids_hi |
| TIN | Things I Noticed (GTA) | gta |

Shared pieces use **ALL**, one-off repair tools **TOOLS**. Channels, their YouTube logins and playlists live in one table, `CHANNELS` in `tools/build_n8n.py`; edit it and run the script to regenerate every workflow.

## What is inside

| Path | What it is |
| --- | --- |
| `docker-compose.yml`, `Caddyfile`, `.env.example` | Server: n8n + producer + HTTPS |
| `producer/` | Python service: images (Nano Banana), motion (Seedance), voice (ElevenLabs / Azure), captions (Whisper), render (FFmpeg), thumbnail |
| `n8n/ALL_01_scripts.json` | **ALL · 01 Scripts**: daily 6 am, trends → Claude scripts → each channel's tab |
| `n8n/ALL_render_approve.json` | **ALL · Render & approve**: shared; renders one video, asks on Telegram, writes back to the channel tab |
| `n8n/<CODE>_02_publish.json` | **GAF / GAD / TIN · 02 Publish**: every 2 h; hands scripted rows to Render & approve, uploads approved ones with that channel's YouTube login |
| `n8n/ALL_09_archive.json` | **ALL · 09 Archive**: Sundays; published rows older than 60 days move to the ARCHIVE tab |
| `content_board_template.csv` | Import into Google Sheets; one tab per channel code (GAF, GAD, TIN) plus ARCHIVE. Holds the first 4 Gullu & Friends episodes and 3 teaser Shorts, ready to produce |
| `GTA_SHOT_LIST.md` | What to record each week for the GTA channel |
| `n8n/TIN_03_clips_from_drive.json` | **TIN · 03 Clips from Drive**: copies new clips from your Drive folder "GTA clips" to the server |
| `prompts/scriptwriter.md` | Channel rules + output format, shared by n8n and Claude |
| `strategy.md` | Living strategy file; the weekly analyst updates it |
| `claude-tasks/` | The 4 Claude scheduled task prompts (Option B) |
| `tools/board.py`, `tools/publish.py` | Sheet and YouTube helpers for Claude tasks |

## Server install (the easy way)

1. Create a DuckDNS subdomain and copy your DuckDNS token.
2. Fill in `deploy/cloud-config.template.yml` (subdomain, token, a long random setup code).
3. Create a Hetzner server (Ubuntu 24.04, 4 GB RAM) and paste that into **Cloud config**.
4. After about 5 minutes, open `https://<subdomain>.duckdns.org/keys?code=<setup code>` and paste your keys. The system then starts itself and loads the n8n workflows.

## Server quick start (manual)

```bash
curl -fsSL https://get.docker.com | sh
cp .env.example .env && nano .env      # fill in domain + keys
mkdir -p data/files data/clips data/music/gta data/music/kids_en
docker compose up -d --build
```

Open `https://<your-domain>`, create the n8n owner account, add credentials, then import the 3 workflow files.

## Things to know

- **One YouTube credential per channel.** In workflow 02a choose the credential signed in as the GTA channel; in 02b, the kids channel.
- **Gameplay clips:** put your own GTA 6 recordings in `data/clips/` with descriptive names, e.g. `lucia_beach_01.mp4` or `police_chase_night_02.mp4`. The script picks clips by these words. To sync from Google Drive automatically, install `rclone` and add a cron job: `rclone sync gdrive:GTA-clips ./data/clips`.
- **Music:** drop YouTube Audio Library mp3 files into `data/music/<channel>/`.
- **Facebook Reels:** in Instagram, open Accounts Center and turn on automatic sharing of Reels to your Facebook Page. Every Reel the workflow posts then appears on Facebook too.
- **Check model names once.** Google and fal rename models often. Confirm `IMAGE_MODEL` and `THUMB_MODEL` in AI Studio, and the Seedance model ID for your motion provider (`OPENROUTER_VIDEO_MODEL`, `ARK_VIDEO_MODEL` or `SEEDANCE_MODEL`), before the first run.
- **Stuck row?** If a row stays in `Rendering` for more than an hour, set it back to `Scripted`.
- **Test mode:** with `PUBLISH_MODE=private` everything uploads as private. Switch to `public` after 5 good test videos.
- **Errors:** in n8n Settings, set an Error Workflow that sends a Telegram message, so failures reach your phone.

## Option B (Claude scheduled tasks)

1. Push this folder to a private GitHub repo called `yt-ops`.
2. Create a Google service account, share the Sheet with its email as Editor, and keep its JSON key.
3. In Claude's scheduled tasks, create one task per file in `claude-tasks/`. Select the repo and the vidIQ connector, and add these environment variables:
   - `SHEET_ID`, `GOOGLE_SA_JSON`
   - `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN_GTA`, `YT_REFRESH_TOKEN_KIDS_EN`
   - `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
   - the API keys from `.env`
4. Keep the backup producer and publisher paused while n8n is healthy.
