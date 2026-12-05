import json, uuid
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
SCRIPT_PROMPT = (KIT / "prompts/scriptwriter.md").read_text()

SHEET_DOC = {"__rl": True, "value": "={{ $env.SHEET_ID }}", "mode": "id"}
SHEET_TAB = {"__rl": True, "value": "board", "mode": "name"}


CREDS = {
    "googleSheetsOAuth2Api": {"id": "28VfHH4O8tTNKd3K", "name": "Google Sheets account"},
    "youTubeOAuth2Api": {"id": "OtYbO9YrVOZy3NcQ", "name": "YouTube account"},
    "googleDriveOAuth2Api": {"id": "54bLeH4pbcSPaud1", "name": "Google Drive account"},
    "telegramApi": {"id": "riCGUYsdP7ASsKu7", "name": "Telegram account"},
}
SKIP_YOUTUBE = False  # True = use the Gullu & Friends YouTube login instead of the GTA one
KIDS_YOUTUBE = {"id": "2rQElvF91W9BSlk9", "name": "YouTube account 2"}


def attach_creds(node):
    t = node["type"]; p = node["parameters"]
    def put(kind):
        if kind == "youTubeOAuth2Api" and SKIP_YOUTUBE:
            node["credentials"] = {kind: KIDS_YOUTUBE}
            return
        node["credentials"] = {kind: CREDS[kind]}
    if t == "n8n-nodes-base.googleSheets":
        p["authentication"] = "oAuth2"; put("googleSheetsOAuth2Api")
    elif t in ("n8n-nodes-base.googleDrive", "n8n-nodes-base.googleDriveTrigger"):
        p["authentication"] = "oAuth2"; put("googleDriveOAuth2Api")
    elif t == "n8n-nodes-base.telegram":
        put("telegramApi")
    elif t == "n8n-nodes-base.youTube":
        put("youTubeOAuth2Api")
    elif t == "n8n-nodes-base.httpRequest" and p.get("nodeCredentialType") in CREDS:
        put(p["nodeCredentialType"])


class WF:
    def __init__(self, name):
        self.name, self.nodes, self.conn = name, [], {}

    def add(self, name, type_, ver, params, pos, **extra):
        n = {"parameters": params, "id": str(uuid.uuid4()), "name": name,
             "type": type_, "typeVersion": ver, "position": pos}
        n.update(extra)
        self.nodes.append(n)
        return name

    def link(self, a, b, out=0):
        outs = self.conn.setdefault(a, {"main": []})["main"]
        while len(outs) <= out:
            outs.append([])
        outs[out].append({"node": b, "type": "main", "index": 0})

    def chain(self, *names):
        for a, b in zip(names, names[1:]):
            self.link(a, b)

    def dump(self, path):
        # n8n (v1 order) runs sibling branches top to bottom and finishes one before the next. Draw the
        # publish branch above the render branch so approved videos upload before the render branch
        # sits waiting for Telegram approvals.
        if any(n["name"] == "Pick approved rows" for n in self.nodes):
            seen, todo = set(), ["Pick approved rows"]
            while todo:
                x = todo.pop()
                if x in seen:
                    continue
                seen.add(x)
                for outs in self.conn.get(x, {}).get("main", []):
                    todo += [c["node"] for c in outs]
            for n in self.nodes:
                if n["name"] in seen and n["position"][1] >= 0:
                    n["position"] = [n["position"][0], n["position"][1] - 1100]
        for n in self.nodes:
            attach_creds(n)
            if n["name"].startswith("Instagram: "):
                n["disabled"] = True  # switch on after connecting Instagram
        data = {"name": self.name, "nodes": self.nodes, "connections": self.conn,
                "settings": {"executionOrder": "v1", "timezone": "Asia/Kolkata"},
                "active": False, "pinData": {}}
        Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False))


def sheets_read(wf, name, pos):
    return wf.add(name, "n8n-nodes-base.googleSheets", 4.5,
                  {"operation": "read", "documentId": SHEET_DOC, "sheetName": SHEET_TAB,
                   "options": {}}, pos, alwaysOutputData=True)


def sheets_update(wf, name, pos):
    return wf.add(name, "n8n-nodes-base.googleSheets", 4.5,
                  {"operation": "update", "documentId": SHEET_DOC, "sheetName": SHEET_TAB,
                   "columns": {"mappingMode": "autoMapInputData", "value": {},
                               "matchingColumns": ["id"]}, "options": {}}, pos)


def code(wf, name, js, pos, each=False):
    p = {"jsCode": js}
    if each:
        p["mode"] = "runOnceForEachItem"
    return wf.add(name, "n8n-nodes-base.code", 2, p, pos)


def http(wf, name, pos, method, url, query=None, headers=None, json_body=None,
         cred=None, file_response=False, binary_body=None, retry=True, raw_body=None,
         text_response=False, **more):
    p = {"method": method, "url": url, "options": {}}
    if cred:
        p["authentication"] = "predefinedCredentialType"
        p["nodeCredentialType"] = cred
    if query:
        p["sendQuery"] = True
        p["queryParameters"] = {"parameters": [{"name": k, "value": v} for k, v in query]}
    if headers:
        p["sendHeaders"] = True
        p["headerParameters"] = {"parameters": [{"name": k, "value": v} for k, v in headers]}
    if json_body:
        p["sendBody"] = True
        p["specifyBody"] = "json"
        p["jsonBody"] = json_body
    if binary_body:
        p["sendBody"] = True
        p["contentType"] = "binaryData"
        p["inputDataFieldName"] = binary_body
    if raw_body:
        p["sendBody"] = True
        p["contentType"] = "raw"
        p["rawContentType"], p["body"] = raw_body
    if file_response:
        p["options"]["response"] = {"response": {"responseFormat": "file"}}
    if text_response:
        p["options"]["response"] = {"response": {"responseFormat": "text", "outputPropertyName": "data"}}
    extra = {"retryOnFail": True, "maxTries": 3, "waitBetweenTries": 5000} if retry else {}
    extra.update(more)
    return wf.add(name, "n8n-nodes-base.httpRequest", 4.2, p, pos, **extra)


def if_node(wf, name, left, op, right, pos, typ="string"):
    cond = {"id": str(uuid.uuid4()), "leftValue": left, "rightValue": right,
            "operator": {"type": typ, "operation": op}}
    if typ == "boolean":
        cond["operator"]["singleValue"] = True
        cond.pop("rightValue")
    return wf.add(name, "n8n-nodes-base.if", 2,
                  {"conditions": {"options": {"caseSensitive": True, "leftValue": "",
                                              "typeValidation": "loose"},
                                  "conditions": [cond], "combinator": "and"},
                   "options": {}}, pos)


def telegram(wf, name, text, pos):
    return wf.add(name, "n8n-nodes-base.telegram", 1.2,
                  {"chatId": "={{ $env.TELEGRAM_CHAT_ID }}", "text": text,
                   # HTML mode: underscores in ids like kids_en-ep02 stay plain text
                   "additionalFields": {"appendAttribution": False, "parse_mode": "HTML"}}, pos)


# ======================= 01 Research and script =======================
w = WF("01 Research and script")
w.add("Daily 6 am IST", "n8n-nodes-base.scheduleTrigger", 1.2,
      {"rule": {"interval": [{"field": "cronExpression", "expression": "0 6 * * *"}]}}, [0, 300])
sheets_read(w, "Read past videos", [220, 300])
http(w, "List gameplay clips", [330, 480], "GET", "http://producer:8000/clips",
     headers=[("x-token", "={{ $env.PRODUCER_TOKEN }}")], executeOnce=True)

BUILD_JOBS = r"""
// Decide what to write today (for tomorrow's posts) and collect past titles.
const past = $('Read past videos').all().map(i => i.json).filter(r => r.title);
const clips = ($('List gameplay clips').first().json.clips || []);
const clipText = clips.map(c => `- ${c.file}${c.note ? ': ' + c.note : ''}`).join('\n');
const recent = (ch) => past.filter(r => r.channel === ch).slice(-30).map(r => r.title);
const tomorrow = new Date(Date.now() + 864e5).getDay(); // 0 Sun ... 6 Sat
const weekAgo = new Date(Date.now() - 7 * 864e5).toISOString();

// Edit this table to change channels and frequency.
const channels = [
  { channel: 'gta', language: 'en', query: 'GTA 6', enabled: true,
    formats: ['short', ...([3, 6].includes(tomorrow) ? ['long'] : [])] },
  { channel: 'kids_en', language: 'en', query: 'bedtime story for kids', enabled: true,
    formats: [...([2, 5].includes(tomorrow) ? ['long'] : []), ...([1, 3, 5].includes(tomorrow) ? ['short'] : [])] },
  { channel: 'kids_hi', language: 'hi', query: 'hindi moral stories for kids', enabled: true, // Gullu Aur Dost: 1 episode + 2 Shorts a week
    formats: [...([0].includes(tomorrow) ? ['long'] : []), ...([2, 4].includes(tomorrow) ? ['short'] : [])] },
];
return channels.filter(c => c.enabled && c.formats.length)
  .filter(c => c.channel !== 'gta' || clips.length > 0)  // no footage, no GTA scripts
  .map(c => ({ json: { ...c, publishedAfter: weekAgo, past_titles: recent(c.channel),
                       clips: c.channel === 'gta' ? clipText : '' } }));
"""
code(w, "Build channel jobs", BUILD_JOBS, [440, 300])

http(w, "YouTube: what is trending", [660, 300], "GET",
     "https://www.googleapis.com/youtube/v3/search",
     query=[("part", "snippet"), ("q", "={{ $json.query }}"), ("type", "video"),
            ("order", "viewCount"), ("maxResults", "20"),
            ("publishedAfter", "={{ $json.publishedAfter }}"),
            ("relevanceLanguage", "={{ $json.language }}")],
     cred="youTubeOAuth2Api")

PACK = r"""
const job = $('Build channel jobs').item.json;
const trending = ($json.items || []).map(v => `- ${v.snippet.title} (${v.snippet.channelTitle})`).join('\n');
const user = `Channel: ${job.channel}\nLanguage: ${job.language}\nWrite these videos for tomorrow: ${job.formats.join(', ')}\n\n` +
  `Top videos on this subject in the last 7 days (learn what topics and hooks work; never copy):\n${trending}\n\n` +
  `Our last 30 titles on this channel (do not repeat):\n${job.past_titles.map(t => '- ' + t).join('\n') || '- none yet'}` +
  (job.clips ? `\n\nOur recorded gameplay clips (write only about these):\n${job.clips}` : '');
return { json: { ...job, user_prompt: user } };
"""
code(w, "Pack trend context", PACK, [880, 300], each=True)

claude_body = "={{ JSON.stringify({ model: $env.CLAUDE_MODEL, max_tokens: 32000, system: " + \
    json.dumps(SCRIPT_PROMPT) + ", messages: [{ role: 'user', content: $json.user_prompt }] }) }}"
http(w, "Claude: write scripts", [1100, 300], "POST", "https://api.anthropic.com/v1/messages",
     headers=[("x-api-key", "={{ $env.ANTHROPIC_API_KEY }}"),
              ("anthropic-version", "2023-06-01")],
     json_body=claude_body)

PARSE = r"""
// Turn Claude's JSON answer into one Sheet row per video.
const out = [];
for (const item of $input.all()) {
  const text = (item.json.content || []).map(c => c.text || '').join('');
  const start = text.indexOf('['), end = text.lastIndexOf(']');
  let videos = [];
  try { videos = JSON.parse(text.slice(start, end + 1)); } catch (e) { continue; }
  for (const v of videos) {
    out.push({ json: {
      id: `${v.channel}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
      status: 'Scripted', created: new Date().toISOString().slice(0, 10),
      channel: v.channel, language: v.language, format: v.format, topic: v.topic,
      title: v.title, description: v.description, tags: v.tags,
      // the spoken script is always exactly the scene lines, so the board never disagrees with the video
      script: (v.scene_prompts || []).every(s => s.say) ? v.scene_prompts.map(s => s.say.trim()).join(' ') : v.script,
      scene_prompts: JSON.stringify(v.scene_prompts), thumbnail_prompt: v.thumbnail_prompt,
      thumbnail_text: v.thumbnail_text || '', made_for_kids: !!v.made_for_kids,
      synthetic: !!v.synthetic, job_id: '', video_url: '', thumbnail_url: '',
      youtube_id: '', instagram_id: '', notes: 'written by n8n'
    }});
  }
}
return out;
"""
code(w, "Parse scripts into rows", PARSE, [1320, 300])
w.add("Add rows to board", "n8n-nodes-base.googleSheets", 4.5,
      {"operation": "append", "documentId": SHEET_DOC, "sheetName": SHEET_TAB,
       "columns": {"mappingMode": "autoMapInputData", "value": {}}, "options": {}}, [1540, 300])
code(w, "Count", "return [{ json: { n: $input.all().length } }];", [1760, 300])
telegram(w, "Tell me", "={{ '📝 ' + $json.n + ' new scripts are on the board.' }}", [1980, 300])
w.chain("Daily 6 am IST", "Read past videos", "List gameplay clips", "Build channel jobs", "YouTube: what is trending",
        "Pack trend context", "Claude: write scripts", "Parse scripts into rows",
        "Add rows to board", "Count", "Tell me")
w.dump(KIT / "n8n/01_research_and_script.json")

def build02(label, fname, chans, playlists=None):
    # ======================= 02 Produce, approve, publish =======================
    w = WF(f"02 Produce, approve, publish ({label})")
    w.add("Every 2 hours", "n8n-nodes-base.scheduleTrigger", 1.2,
          {"rule": {"interval": [{"field": "hours", "hoursInterval": 2}]}}, [0, 300])
    sheets_read(w, "Read board", [220, 300])

    # ---- produce branch ----
    code(w, "Pick 2 scripted rows", (r"""
    const MY_CHANNELS = """ + json.dumps(chans) + r"""; // one copy of this workflow per YouTube channel
    const rows = $input.all().map(i => i.json).filter(r => r.status === 'Scripted' && MY_CHANNELS.includes(r.channel));
    return rows.slice(0, 1).map(r => ({ json: r })); // one per run: Telegram send-and-wait asks only once per run
    """), [440, 120])
    http(w, "Producer: start render", [660, 120], "POST", "http://producer:8000/produce",
         headers=[("x-token", "={{ $env.PRODUCER_TOKEN }}")],
         json_body="={{ JSON.stringify({ ...$json, scene_prompts: JSON.parse($json.scene_prompts) }) }}")
    code(w, "Mark rendering", r"""
    const row = $('Pick 2 scripted rows').item.json;
    return { json: { id: row.id, status: 'Rendering', job_id: $json.job_id } };
    """, [880, 120], each=True)
    sheets_update(w, "Board: rendering", [1100, 120])
    w.add("Wait 4 min", "n8n-nodes-base.wait", 1.1, {"amount": 4, "unit": "minutes"}, [1320, 120],
          webhookId=str(uuid.uuid4()))
    http(w, "Producer: check job", [1540, 120], "GET",
         "=http://producer:8000/jobs/{{ $json.job_id }}",
         headers=[("x-token", "={{ $env.PRODUCER_TOKEN }}")])
    code(w, "Keep job id", r"""
    const prev = $('Wait 4 min').item.json;
    return { json: { ...$json, id: prev.id, job_id: prev.job_id } };
    """, [1760, 120], each=True)
    if_node(w, "Done?", "={{ $json.status }}", "equals", "done", [1980, 120])
    if_node(w, "Error?", "={{ $json.status }}", "equals", "error", [2200, 260])
    code(w, "Mark error", r"""
    return { json: { id: $json.id, status: 'Error', notes: $json.error } };
    """, [2420, 200], each=True)
    sheets_update(w, "Board: error", [2640, 200])
    telegram(w, "Error alert", "={{ '⚠️ Render failed for ' + $json.id + '. Reason is in the notes column.' }}", [2860, 200])
    code(w, "Mark review", r"""
    return { json: { id: $json.id, status: 'Review', video_url: $json.result.video_url,
      thumbnail_url: $json.result.thumbnail_url } };
    """, [2200, 0], each=True)
    sheets_update(w, "Board: review", [2420, 0])
    w.add("Telegram: approve?", "n8n-nodes-base.telegram", 1.2,
          {"operation": "sendAndWait", "chatId": "={{ $env.TELEGRAM_CHAT_ID }}",
           "message": "={{ '🎬 Ready to review: ' + $json.id.replace(/_/g, '\\\\_') + '\\n' + $('Mark review').item.json.video_url + '\\nThumbnail: ' + $('Mark review').item.json.thumbnail_url + '\\n\\nWatch it fully. Approve to publish, Decline to redo.' }}",
           "approvalOptions": {"values": {"approvalType": "double"}},
           "options": {"appendAttribution": False,
                       "limitWaitTime": {"values": {"limitType": "afterTimeInterval",
                                                     "resumeAmount": 24, "resumeUnit": "hours"}}}},
          [2640, 0], webhookId=str(uuid.uuid4()))
    code(w, "Approved or redo", r"""
    const id = $('Mark review').item.json.id;
    const ok = $json.data && $json.data.approved === true;
    return { json: { id, status: ok ? 'Approved' : 'Redo', notes: ok ? 'approved on Telegram' : 'declined on Telegram' } };
    """, [2860, 0], each=True)
    sheets_update(w, "Board: decision", [3080, 0])

    w.link("Every 2 hours", "Read board")
    w.link("Read board", "Pick 2 scripted rows")
    w.chain("Pick 2 scripted rows", "Producer: start render", "Mark rendering", "Board: rendering",
            "Wait 4 min", "Producer: check job", "Keep job id", "Done?")
    w.link("Done?", "Mark review", 0)
    w.link("Done?", "Error?", 1)
    w.link("Error?", "Mark error", 0)
    w.link("Error?", "Wait 4 min", 1)  # still running -> wait again
    w.chain("Mark error", "Board: error", "Error alert")
    w.chain("Mark review", "Board: review", "Telegram: approve?", "Approved or redo", "Board: decision")

    # ---- publish branch ----
    code(w, "Pick approved rows", (r"""
    const MY_CHANNELS = """ + json.dumps(chans) + r"""; // one copy of this workflow per YouTube channel
    const rows = $input.all().map(i => i.json).filter(r => r.status === 'Approved' && !r.youtube_id && MY_CHANNELS.includes(r.channel)); // never upload twice
    return rows.slice(0, 4).map(r => ({ json: r }));
    """), [440, 560])
    http(w, "Download video", [660, 560], "GET", "={{ $json.video_url }}", file_response=True)
    w.add("YouTube: upload", "n8n-nodes-base.youTube", 1,
          {"resource": "video", "operation": "upload",
           "title": "={{ $('Pick approved rows').item.json.title }}",
           "regionCode": "IN",
           "categoryId": "={{ $('Pick approved rows').item.json.channel === 'gta' ? '20' : '1' }}",
           "binaryProperty": "data",
           "options": {
               "description": "={{ $('Pick approved rows').item.json.description }}",
               "tags": "={{ $('Pick approved rows').item.json.tags }}",
               "privacyStatus": "={{ $env.PUBLISH_MODE === 'public' ? 'public' : 'private' }}",
               "selfDeclaredMadeForKids": "={{ String($('Pick approved rows').item.json.made_for_kids).toLowerCase() === 'true' }}",
               "defaultLanguage": "={{ $('Pick approved rows').item.json.language }}",
               "notifySubscribers": True}},
          [880, 560])  # no retry: a failed-looking upload can still land, and a retry would duplicate it
    http(w, "YouTube: set kids + AI flags", [1100, 560], "PUT",
         "https://www.googleapis.com/youtube/v3/videos",
         query=[("part", "status")], cred="youTubeOAuth2Api",
         onError="continueRegularOutput",
         json_body="={{ JSON.stringify({ id: $('YouTube: upload').item.json.uploadId, status: { privacyStatus: $env.PUBLISH_MODE === 'public' ? 'public' : 'private', selfDeclaredMadeForKids: String($('Pick approved rows').item.json.made_for_kids).toLowerCase() === 'true', containsSyntheticMedia: String($('Pick approved rows').item.json.synthetic).toLowerCase() === 'true' } }) }}")
    http(w, "Download thumbnail", [1320, 560], "GET",
         "={{ $('Pick approved rows').item.json.thumbnail_url }}", file_response=True,
         onError="continueRegularOutput")
    http(w, "YouTube: set thumbnail", [1540, 560], "POST",
         "https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
         query=[("videoId", "={{ $('YouTube: upload').item.json.uploadId }}")],
         cred="youTubeOAuth2Api", binary_body="data", onError="continueRegularOutput")
    if playlists:  # add each upload to the channel's playlist for its format
        http(w, "YouTube: add to playlist", [1650, 680], "POST",
             "https://www.googleapis.com/youtube/v3/playlistItems",
             query=[("part", "snippet")], cred="youTubeOAuth2Api", onError="continueRegularOutput",
             json_body="={{ JSON.stringify({ snippet: { playlistId: (" + json.dumps(playlists) +
                       ")[$('Pick approved rows').item.json.format] || '" + playlists.get("long", "") +
                       "', resourceId: { kind: 'youtube#video', videoId: $('YouTube: upload').item.json.uploadId } } }) }}")
    # the exact script as a YouTube caption track (CC); the producer publishes it next to the video
    http(w, "Download captions", [1760, 760], "GET",
         "={{ $('Pick approved rows').item.json.video_url.replace(/\\.mp4$/, '.srt') }}",
         retry=False, onError="continueRegularOutput", text_response=True)
    http(w, "YouTube: add captions", [1980, 760], "POST",
         "https://www.googleapis.com/upload/youtube/v3/captions",
         query=[("part", "snippet"), ("uploadType", "multipart")], cred="youTubeOAuth2Api",
         retry=False, onError="continueRegularOutput",
         raw_body=("multipart/related; boundary=ytopscaptions",
                   "={{ '--ytopscaptions\\r\\nContent-Type: application/json; charset=UTF-8\\r\\n\\r\\n' + "
                   "JSON.stringify({ snippet: { videoId: $('YouTube: upload').item.json.uploadId, "
                   "language: $('Pick approved rows').item.json.language || 'en', name: 'English', isDraft: false } }) + "
                   "'\\r\\n--ytopscaptions\\r\\nContent-Type: application/octet-stream\\r\\n\\r\\n' + "
                   "String($json.data || '') + '\\r\\n--ytopscaptions--' }}"))
    if_node(w, "Short and Instagram set up?", "={{ $('Pick approved rows').item.json.format === 'short' && !!$env.IG_USER_ID && $env.IG_USER_ID !== '0' }}", "true", None, [1760, 560], typ="boolean")
    code(w, "Instagram caption", r"""
    const r = $('Pick approved rows').item.json;
    const kids = String(r.made_for_kids).toLowerCase() === 'true';
    const caption = kids
      ? `Tonight's bedtime story for your little one 🌙 ${r.title}\nFull episode on our YouTube channel.`
      : `${r.title}\n${r.description}`;
    return { json: { video_url: r.video_url, caption } };
    """, [1980, 480], each=True)
    http(w, "Instagram: create Reel", [2200, 480], "POST",
         "=https://graph.facebook.com/v21.0/{{ $env.IG_USER_ID }}/media",
         query=[("media_type", "REELS"), ("video_url", "={{ $json.video_url }}"),
                ("caption", "={{ $json.caption }}"), ("share_to_feed", "true")],
         cred="facebookGraphApi")
    w.add("Wait 90 sec", "n8n-nodes-base.wait", 1.1, {"amount": 90, "unit": "seconds"}, [2420, 480],
          webhookId=str(uuid.uuid4()))
    http(w, "Instagram: publish Reel", [2640, 480], "POST",
         "=https://graph.facebook.com/v21.0/{{ $env.IG_USER_ID }}/media_publish",
         query=[("creation_id", "={{ $json.id }}")], cred="facebookGraphApi")
    code(w, "Mark published", r"""
    const r = $('Pick approved rows').item.json;
    return { json: { id: r.id, status: 'Published', youtube_id: $('YouTube: upload').item.json.uploadId,
      published: new Date().toISOString().slice(0, 16), notes: $env.PUBLISH_MODE === 'public' ? 'live' : 'uploaded private (test mode)' } };
    """, [2860, 600], each=True)
    sheets_update(w, "Board: published", [3080, 600])
    telegram(w, "Published alert",
             "={{ '✅ Published ' + $json.id + ': https://youtu.be/' + $json.youtube_id }}", [3300, 600])

    w.link("Read board", "Pick approved rows")
    w.chain("Pick approved rows", "Download video", "YouTube: upload", "YouTube: set kids + AI flags",
            "Download thumbnail", "YouTube: set thumbnail",
            *(["YouTube: add to playlist"] if playlists else []), "Download captions",
            "YouTube: add captions", "Short and Instagram set up?")
    w.link("Short and Instagram set up?", "Instagram caption", 0)
    w.link("Short and Instagram set up?", "Mark published", 1)
    w.chain("Instagram caption", "Instagram: create Reel", "Wait 90 sec", "Instagram: publish Reel",
            "Mark published")
    w.chain("Mark published", "Board: published", "Published alert")
    w.dump(KIT / f"n8n/{fname}")

build02("GTA channel", "02a_produce_publish_gta.json", ["gta"])
SKIP_YOUTUBE = True
build02("kids channel", "02b_produce_publish_kids.json", ["kids_en"],
        playlists={"long": "PLG2aMC7cvXrs", "short": "PLbc1d1AMprEI"})  # Bedtime Stories / Story Shorts
build02("Hindi kids channel", "02c_produce_publish_kids_hi.json", ["kids_hi"])  # Gullu Aur Dost
SKIP_YOUTUBE = False
print("ok")

# ======================= 03 Gameplay clips from Google Drive =======================
w = WF("03 Copy gameplay clips from Google Drive")
w.add("New file in Drive folder", "n8n-nodes-base.googleDriveTrigger", 1,
      {"pollTimes": {"item": [{"mode": "everyHour"}]}, "triggerOn": "specificFolder",
       "folderToWatch": {"__rl": True, "value": "1IgcbuTtLsj5UU74A-cYHHDNRohlZYhRk", "mode": "id"}, "event": "fileCreated",
       "options": {}}, [0, 300])
w.add("Download from Drive", "n8n-nodes-base.googleDrive", 3,
      {"operation": "download", "fileId": {"__rl": True, "value": "={{ $json.id }}", "mode": "id"},
       "options": {}}, [220, 300])
w.add("Save to clip bank", "n8n-nodes-base.readWriteFile", 1,
      {"operation": "write", "fileName": "=/data/clips/{{ $('New file in Drive folder').item.json.name }}",
       "dataPropertyName": "data", "options": {}}, [440, 300])
w.chain("New file in Drive folder", "Download from Drive", "Save to clip bank")
w.dump(KIT / "n8n/03_clips_from_drive.json")
print("03 ok")
