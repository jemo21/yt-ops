"""Read and write the Google Sheet content board from the command line.

Used by the Claude scheduled tasks (Option B). Needs two environment variables:
  SHEET_ID         the Sheet ID from its URL
  GOOGLE_SA_JSON   the full JSON key of a Google service account that has
                   Editor access to the Sheet (share the Sheet with its email)

Examples:
  python tools/board.py list --status Scripted
  python tools/board.py titles --channel gta --last 30
  python tools/board.py append rows.json          # JSON array of row objects
  python tools/board.py update <id> status=Approved notes="ok"
"""
import json
import os
import sys

import requests
from google.oauth2 import service_account
from google.auth.transport.requests import Request

TAB = os.environ.get("BOARD_TAB", "GAF")  # one tab per channel: GAF, GAD, TIN (ARCHIVE holds old rows)
COLUMNS = ["id", "status", "created", "channel", "language", "format", "topic", "title",
           "description", "tags", "script", "scene_prompts", "thumbnail_prompt",
           "thumbnail_text", "made_for_kids", "synthetic", "job_id", "video_url",
           "thumbnail_url", "youtube_id", "instagram_id", "published", "views_48h", "notes"]


def session():
    info = json.loads(os.environ["GOOGLE_SA_JSON"])
    creds = service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/spreadsheets"])
    creds.refresh(Request())
    s = requests.Session()
    s.headers["Authorization"] = f"Bearer {creds.token}"
    return s


BASE = "https://sheets.googleapis.com/v4/spreadsheets/" + os.environ.get("SHEET_ID", "")


def rows(s):
    values = s.get(f"{BASE}/values/{TAB}").json().get("values", [])
    if not values:
        return [], []
    head = values[0]
    return head, [dict(zip(head, r + [""] * (len(head) - len(r)))) for r in values[1:]]


def main():
    cmd, args = sys.argv[1], sys.argv[2:]
    s = session()
    head, data = rows(s)
    if cmd == "list":
        status = args[args.index("--status") + 1] if "--status" in args else None
        print(json.dumps([r for r in data if not status or r.get("status") == status],
                         ensure_ascii=False, indent=1))
    elif cmd == "titles":
        ch = args[args.index("--channel") + 1]
        n = int(args[args.index("--last") + 1]) if "--last" in args else 30
        titles = [r["title"] for r in data if r.get("channel") == ch]
        print("\n".join(titles[-n:]))
    elif cmd == "append":
        new = json.load(open(args[0]))
        cols = head or COLUMNS
        body = {"values": [[str(r.get(c, "")) for c in cols] for r in new]}
        if not head:
            body["values"].insert(0, cols)
        r = s.post(f"{BASE}/values/{TAB}!A1:append", params={"valueInputOption": "RAW"},
                   json=body)
        r.raise_for_status()
        print(f"appended {len(new)} rows")
    elif cmd == "update":
        rid, changes = args[0], dict(a.split("=", 1) for a in args[1:])
        idx = next(i for i, r in enumerate(data) if r.get("id") == rid)
        row = {**data[idx], **changes}
        rng = f"{TAB}!A{idx + 2}"
        r = s.put(f"{BASE}/values/{rng}", params={"valueInputOption": "RAW"},
                  json={"values": [[row.get(c, "") for c in head]]})
        r.raise_for_status()
        print(f"updated {rid}: {changes}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
