"""Upload one approved row to YouTube (used by the Claude publisher task, Option B).

  python tools/publish.py --row row.json

Environment variables (one refresh token per YouTube channel):
  YT_CLIENT_ID, YT_CLIENT_SECRET
  YT_REFRESH_TOKEN_GTA, YT_REFRESH_TOKEN_KIDS_EN, YT_REFRESH_TOKEN_KIDS_HI
  PUBLISH_MODE = private | public
Get refresh tokens once with Google's OAuth Playground (scope:
https://www.googleapis.com/auth/youtube.upload and .../auth/youtube), signed in as each channel.
"""
import argparse
import json
import os

import requests


def token(channel):
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": os.environ["YT_CLIENT_ID"],
        "client_secret": os.environ["YT_CLIENT_SECRET"],
        "refresh_token": os.environ[f"YT_REFRESH_TOKEN_{channel.upper()}"],
        "grant_type": "refresh_token"}, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


def truthy(v):
    return str(v).lower() == "true"


def upload(row):
    auth = {"Authorization": f"Bearer {token(row['channel'])}"}
    public = os.environ.get("PUBLISH_MODE", "private") == "public"
    meta = {
        "snippet": {"title": row["title"][:100], "description": row.get("description", ""),
                    "tags": [t.strip() for t in row.get("tags", "").split(",") if t.strip()],
                    "categoryId": "20" if row["channel"] == "gta" else "1",
                    "defaultLanguage": row.get("language", "en")},
        "status": {"privacyStatus": "public" if public else "private",
                   "selfDeclaredMadeForKids": truthy(row.get("made_for_kids")),
                   "containsSyntheticMedia": truthy(row.get("synthetic"))},
    }
    video = requests.get(row["video_url"], timeout=600).content
    start = requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos",
        params={"uploadType": "resumable", "part": "snippet,status"},
        headers={**auth, "X-Upload-Content-Type": "video/mp4",
                 "X-Upload-Content-Length": str(len(video))},
        json=meta, timeout=60)
    start.raise_for_status()
    done = requests.put(start.headers["Location"], data=video,
                        headers={**auth, "Content-Type": "video/mp4"}, timeout=3600)
    done.raise_for_status()
    vid = done.json()["id"]
    if row.get("thumbnail_url"):
        img = requests.get(row["thumbnail_url"], timeout=120).content
        requests.post("https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
                      params={"videoId": vid}, headers={**auth, "Content-Type": "image/png"},
                      data=img, timeout=120).raise_for_status()
    return vid


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--row", required=True)
    row = json.load(open(ap.parse_args().row))
    print(json.dumps({"id": row["id"], "youtube_id": upload(row)}))
