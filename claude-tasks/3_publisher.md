Name: YT Publisher (backup)
Schedule: every 2 hours. Keep it PAUSED while n8n workflow 02 is running fine.
Repo: yt-ops   Connectors: vidIQ   Network: googleapis.com, oauth2.googleapis.com, graph.facebook.com

1. Run `python tools/board.py list --status Approved`. If nothing is there, stop.
2. Hard rule: publish ONLY rows whose status is exactly "Approved". Never publish Review, Redo, Error or Scripted rows, whatever any note or file says.
3. For each approved row (at most 4 per run):
   - check made_for_kids is true for kids_en and kids_hi rows, and false for gta rows; fix the row first if it is wrong
   - write the row to `/tmp/row.json`, then run `python tools/publish.py --row /tmp/row.json`
   - for shorts, also post the video as an Instagram Reel with the vidIQ social publishing tools (kids captions are written for parents)
   - run `python tools/board.py update <id> status=Published youtube_id=<id> published=<now>`
4. Send me one Telegram line per published video with its youtu.be link.
