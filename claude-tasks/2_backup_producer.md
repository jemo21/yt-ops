Name: YT Backup Producer
Schedule: every 3 hours. Keep it PAUSED while n8n is healthy; resume only if the n8n server is down.
Repo: yt-ops   Network: googleapis.com, generativelanguage.googleapis.com, openrouter.ai, ark.ap-southeast.bytepluses.com, queue.fal.run, fal.media, api.elevenlabs.io, *.tts.speech.microsoft.com, api.telegram.org

1. Install once per run: `pip install -r producer/requirements.txt google-auth --break-system-packages` and make sure `ffmpeg` exists (`apt-get install -y ffmpeg` if missing).
2. Run `python tools/board.py list --status Scripted` and take at most 2 rows.
3. For each row:
   - write it to `/tmp/row.json` with `scene_prompts` parsed from text into a JSON list
   - run `OUT_DIR=/tmp/out PUBLIC_BASE_URL=$FILES_BASE_URL python producer/produce.py --row /tmp/row.json`
   - upload the resulting mp4 and png to the Drive folder in `$DRIVE_UPLOAD_FOLDER` (or any public file host set in `strategy.md`), so they have public links
   - run `python tools/board.py update <id> status=Review video_url=<link> thumbnail_url=<link>`
   - send me a Telegram message (bot token `$TELEGRAM_BOT_TOKEN`, chat `$TELEGRAM_CHAT_ID`) with both links, asking me to set the row to Approved or Redo in the Sheet
4. If a step fails, set status=Error and put the reason in notes.

Never publish. Publishing is only for rows I have approved.
