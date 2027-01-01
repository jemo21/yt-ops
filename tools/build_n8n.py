import json, uuid
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
SCRIPT_PROMPT = (KIT / "prompts/scriptwriter.md").read_text()

SHEET_DOC = {"__rl": True, "value": "={{ $env.SHEET_ID }}", "mode": "id"}
SHEET_TAB = {"__rl": True, "value": "board", "mode": "name"}


CREDS = {
    "googleSheetsOAuth2Api": {"id": "28VfHH4O8tTNKd3K", "name": "ALL · Google Sheets (content board)"},
    "youTubeOAuth2Api": {"id": "OtYbO9YrVOZy3NcQ", "name": "TIN · YouTube (Things I Noticed)"},
    "googleDriveOAuth2Api": {"id": "54bLeH4pbcSPaud1", "name": "TIN · Google Drive (gameplay clips)"},
    "telegramApi": {"id": "riCGUYsdP7ASsKu7", "name": "ALL · Telegram (approvals and alerts)"},
}
SKIP_YOUTUBE = False  # True = use the Gullu & Friends YouTube login instead of the GTA one
KIDS_YOUTUBE = {"id": "2rQElvF91W9BSlk9", "name": "GAF · YouTube (Gullu & Friends)"}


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


# ======================= Channels: the single source of truth =======================
# Short code -> everything that differs per channel. The code is the sheet tab name, the workflow
# name prefix and the Telegram tag. Add a channel = add one entry here and run this script.
CHANNELS = {
    "GAF": {"channel": "kids_en", "name": "Gullu & Friends", "lang": "en", "caption": "English",
            "youtube": {"id": "2rQElvF91W9BSlk9", "name": "GAF · YouTube (Gullu & Friends)"},
            "playlists": {"long": "PLG2aMC7cvXrs", "short": "PLbc1d1AMprEI"},
            # paused (owner, 1 Jan 2027): nothing is written or rendered; approved videos still upload.
            # To resume: remove this line AND set enabled: true on the GAF job in BUILD_JOBS.
            "paused": True,
            # release calendar (IST, weekday 0 = Sunday): episodes Tue/Fri 19:30, Shorts Mon/Wed/Fri 12:30
            "slots": {"long": [[2, 5], "19:30"], "short": [[1, 3, 5], "12:30"]}},
    "GAD": {"channel": "kids_hi", "name": "Gullu Aur Dost", "lang": "hi", "caption": "Hindi",
            "youtube": {"id": "Ir02ranGMU1cDuqk", "name": "GAD · YouTube (Gullu Aur Dost)"},
            "playlists": {"long": "PLNKvOC6p0j8g", "short": "PLVWeSsEq6BtI"},
            # every GAF video gets a Hindi twin: same pictures, Hindi voice, same publish time
            "twin_of": "GAF", "renders_per_run": 3},
    "TIN": {"channel": "gta", "name": "Things I Noticed", "lang": "en", "caption": "English",
            "youtube": {"id": "OtYbO9YrVOZy3NcQ", "name": "TIN · YouTube (Things I Noticed)"},
            # Minecraft series playlists (6 Dec 2026), filled by format
            "playlists": {"long": "PLZ_cvOPTkYZI", "short": "PLGiJTpsXMLnc", "sleep": "PLWygUTqEB5UQ"},
            # release calendar (IST, weekday 0 = Sunday): an approved video with no future publish_at
            # gets the next free slot for its format when it uploads, so nothing is left private by accident
            # a second time is the same-day fallback: without it, two Shorts already scheduled ahead would
            # keep every hot-lane Short two days late for good
            # long is written once a week for Saturday (1 Jan 2027); Wednesday is its fallback when approval is late
            "slots": {"short": [[0, 1, 2, 3, 4, 5, 6], "18:00", "21:00"], "long": [[3, 6], "17:30"], "sleep": [[0], "21:30"]}},
}
CODE_OF = {v["channel"]: k for k, v in CHANNELS.items()}
TWIN_PROMPT = (KIT / "prompts/twin_hi.md").read_text()
RENDER_WF_ID = "__ALL_RENDER_ID__"  # replaced with the real id when the workflows are imported


def retry_sheets(wf):
    """Google Sheets sometimes answers 503 for a moment: retry those nodes instead of failing the run."""
    for n in wf.nodes:
        if n["type"] == "n8n-nodes-base.googleSheets":
            n.update(retryOnFail=True, maxTries=3, waitBetweenTries=5000)


def tab(name):
    return {"__rl": True, "value": name, "mode": "name"}


def sheets_read_tab(wf, name, tabname, pos, **extra):
    return wf.add(name, "n8n-nodes-base.googleSheets", 4.5,
                  {"operation": "read", "documentId": SHEET_DOC, "sheetName": tab(tabname),
                   "options": {}}, pos, alwaysOutputData=True, **extra)


def sheets_update_tab(wf, name, tabname, pos):
    return wf.add(name, "n8n-nodes-base.googleSheets", 4.5,
                  {"operation": "update", "documentId": SHEET_DOC, "sheetName": tab(tabname),
                   "columns": {"mappingMode": "autoMapInputData", "value": {},
                               "matchingColumns": ["id"]}, "options": {}}, pos)


def sheets_append_tab(wf, name, tabname, pos):
    return wf.add(name, "n8n-nodes-base.googleSheets", 4.5,
                  {"operation": "append", "documentId": SHEET_DOC, "sheetName": tab(tabname),
                   "columns": {"mappingMode": "autoMapInputData", "value": {}}, "options": {}}, pos)


def use_youtube(wf, cred):
    """Point every YouTube node of a workflow at one channel's login (None = leave unset)."""
    for n in wf.nodes:
        uses = n["type"] == "n8n-nodes-base.youTube" or n["parameters"].get("nodeCredentialType") == "youTubeOAuth2Api"
        if uses:
            n["_youtube"] = cred


_attach = attach_creds
def attach_creds(node):  # noqa: F811  per-channel YouTube login wins over the default
    _attach(node)
    if "_youtube" in node:
        cred = node.pop("_youtube")
        if cred:
            node["credentials"] = {"youTubeOAuth2Api": cred}
        else:
            node.pop("credentials", None)


def add_twin_nodes(w, src_node, twin_code, x, y):
    """English rows in -> Hindi twin rows appended to the twin channel's tab (same pictures)."""
    jobs, ask, parse = f"Twin jobs {twin_code}", f"Claude: Hindi twin {twin_code}", f"Twin rows {twin_code}"
    code(w, jobs, r"""
const r = $json;
let sp = []; try { sp = JSON.parse(r.scene_prompts); } catch (e) {}
const compile = sp.length && sp.every(s => s.compile);
return { json: { src: r, compile, user: JSON.stringify({ format: r.format, title: r.title, description: r.description,
  tags: r.tags, thumbnail_text: r.thumbnail_text, says: compile ? [] : sp.map(s => s.say || '') }) } };
""", [x, y], each=True)
    body = "={{ JSON.stringify({ model: $env.CLAUDE_MODEL, max_tokens: 16000, system: [{ type: 'text', cache_control: { type: 'ephemeral' }, text: " + json.dumps(TWIN_PROMPT) + " }]" + \
           ", messages: [{ role: 'user', content: $json.user }] }) }}"
    http(w, ask, [x + 220, y], "POST", "https://api.anthropic.com/v1/messages",
         headers=[("x-api-key", "={{ $env.ANTHROPIC_API_KEY }}"), ("anthropic-version", "2023-06-01")],
         json_body=body, onError="continueRegularOutput")
    code(w, parse, r"""
// one Hindi row per English row; a row whose lines do not match one-to-one is skipped and reported
const jobs = $('""" + jobs + r"""').all();
const twinId = id => 'gad-twin-' + String(id).replace(/^(gaf|kids_en)-/, '').replace(/_/g, '-');
const out = [];
$input.all().forEach((item, k) => {
  const { src, compile } = jobs[k].json;
  const text = (item.json.content || []).map(c => c.text || '').join('');
  let t; try { t = JSON.parse(text.slice(text.indexOf('{'), text.lastIndexOf('}') + 1)); } catch (e) { return; }
  const sp = JSON.parse(src.scene_prompts);
  let scenes, notes;
  if (compile) { scenes = sp.map(s => ({ compile: twinId(s.compile) })); notes = 'twin of ' + src.id; }
  else {
    if (!Array.isArray(t.says) || t.says.length !== sp.length) return;
    scenes = sp.map((s, i) => ({ ...s, en: s.say, say: t.says[i] }));
    notes = 'pictures from ' + src.id;
  }
  out.push({ json: { id: twinId(src.id), status: 'Scripted', created: new Date().toISOString().slice(0, 10),
    channel: 'kids_hi', language: 'hi', format: src.format, topic: src.topic, title: t.title,
    description: t.description, tags: t.tags, script: compile ? '' : t.says.join(' '),
    scene_prompts: JSON.stringify(scenes), thumbnail_prompt: src.thumbnail_prompt, thumbnail_text: t.thumbnail_text,
    made_for_kids: true, synthetic: false, job_id: '', video_url: '', thumbnail_url: '', youtube_id: '',
    instagram_id: '', published: '', views_48h: '', notes, publish_at: '' } });
});
return out;
""", [x + 440, y])
    w.link(src_node, jobs)
    w.chain(jobs, ask, parse, f"Add to {twin_code}")
    return parse


# ======================= ALL · 01 Scripts =======================
w = WF("ALL · 01 Scripts")
w.add("Daily 6 am IST", "n8n-nodes-base.scheduleTrigger", 1.2,
      {"rule": {"interval": [{"field": "cronExpression", "expression": "0 6 * * *"}]}}, [0, 300])
x = 220
for code_ in CHANNELS:
    sheets_read_tab(w, f"Read {code_}", code_, [x, 300], executeOnce=True)
    x += 160
http(w, "List gameplay clips", [x, 480], "GET", "http://producer:8000/clips",
     headers=[("x-token", "={{ $env.PRODUCER_TOKEN }}")], executeOnce=True)

OUR_IDS = r"""
// Our own videos uploaded in the last 45 days (the newest 50), for "Build channel jobs": follow-ups look at
// the last 14 days, the weekly long video at all of them.
const CODES = """ + json.dumps(list(CHANNELS)) + r""";
const cutoff = Date.now() - 45 * 864e5, ids = [];
for (const code of CODES) for (const r of $('Read ' + code).all().map(i => i.json))
  if (r.youtube_id && Date.parse(r.published) > cutoff) ids.push(r.youtube_id);
return [{ json: { ids: ids.slice(-50).join(',') || 'none' } }];
"""
code(w, "Our recent video ids", OUR_IDS, [x + 160, 480])
http(w, "YouTube: our recent videos", [x + 160, 660], "GET", "https://www.googleapis.com/youtube/v3/videos",
     query=[("part", "snippet,statistics,status"), ("id", "={{ $json.ids }}"), ("maxResults", "50")],
     cred="youTubeOAuth2Api", executeOnce=True, alwaysOutputData=True, onError="continueRegularOutput")
w.nodes[-1]["_youtube"] = CHANNELS["TIN"]["youtube"]  # public stats only; 1 quota unit

BUILD_JOBS = r"""
// Decide what to write today and collect past titles per channel. One output item per YouTube search;
// each carries its job, and "Pack trend context" puts the searches of one job back together.
// Evergreen videos are written two days ahead (since 9 Dec 2026): their first pictures go to the
// half-price Gemini Batch API (producer/batch_pictures.py). The TIN hot lane (17 Dec 2026) is written for
// "as soon as approved". Since 1 Jan 2027 its first pictures go to the batch too, but its render waits at
// most an hour for them (a batch usually comes back in 10-25 minutes), then draws the rest live.
const CODES = """ + json.dumps({k: v["channel"] for k, v in CHANNELS.items()}) + r""";
const rowsOf = {}, past = {};
for (const [code, ch] of Object.entries(CODES)) {
  rowsOf[code] = $('Read ' + code).all().map(i => i.json);
  past[ch] = rowsOf[code].filter(r => r.title).map(r => r.title);
}
const clips = ($('List gameplay clips').first().json.clips || []);
// TIN sleep videos from week 3 (owner, 6 Dec 2026): reuse the pictures of finished long episodes,
// so a sleep video costs only its voice. Before that, or with fewer than 3 episodes, it gets new art.
const tinRows = rowsOf.TIN;
const tinDone = tinRows.filter(r => r.format === 'long' && ['Approved', 'Published'].includes(r.status))
  .slice(-4).map(r => { let sp = []; try { sp = JSON.parse(r.scene_prompts); } catch (e) {}
    return { id: r.id, title: r.title, scenes: sp.map((s, n) => ({ n, s })).filter(x => x.s.shot && !x.s.clip && !x.s.from) }; })
  .filter(e => e.scenes.length);
const reuseSleep = new Date() >= new Date('2026-12-26T00:00:00+05:30') && tinDone.length >= 3;
const reuseText = reuseSleep ? tinDone.map(e => `Episode ${e.id}: ${e.title}\n` + e.scenes.map(x =>
  `- ${e.id}:${x.n} | ${x.s.shot} | ${String(x.s.say || '').split(' ').slice(0, 25).join(' ')}`).join('\n')).join('\n\n') : '';
const clipText = clips.map(c => `- ${c.file}${c.note ? ': ' + c.note : ''}`).join('\n');
const tomorrow = new Date(Date.now() + 2 * 864e5).getDay(); // posting day: 0 Sun ... 6 Sat (name kept)
const todayIst = new Date(Date.now() + 5.5 * 3600e3).getUTCDay();
const weekAgo = new Date(Date.now() - 7 * 864e5).toISOString();

// ---- Follow-ups (17 Dec 2026): a public video 1-14 days old with at least twice its channel's usual
// views per hour (median of the same format) gets one follow-up. Done once per winner: the follow-up's
// topic starts "[sequel of <youtube id>]". A follow-up never gets its own follow-up (owner, 1 Jan 2027).
const stats = {};
for (const v of ($('YouTube: our recent videos').first().json.items || [])) {
  if (!v.status || v.status.privacyStatus !== 'public' || !v.snippet || !v.statistics) continue;
  const ageH = (Date.now() - Date.parse(v.snippet.publishedAt)) / 3600e3, views = Number(v.statistics.viewCount || 0);
  if (ageH >= 24) stats[v.id] = { views, vph: views / ageH, ageH };
}
const followedUp = new Set();
for (const rows of Object.values(rowsOf)) for (const r of rows)
  for (const m of String((r.topic || '') + ' ' + (r.notes || '')).matchAll(/sequel of ([\w-]{11})/g)) followedUp.add(m[1]);
const sequelOf = r => (String(r.topic || '').match(/sequel of ([\w-]{11})/) || [])[1] || null;
const median = a => { const s = [...a].sort((x, y) => x - y), n = s.length; return n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2; };
const winner = (codes, format) => {
  const rows = codes.flatMap(c => rowsOf[c]).filter(r => r.format === format && stats[r.youtube_id] && stats[r.youtube_id].ageH <= 14 * 24);
  if (rows.length < 3) return null;  // too few videos to know what "usual" is
  const usual = median(rows.map(r => stats[r.youtube_id].vph));
  const best = rows.map(r => ({ r, s: stats[r.youtube_id] }))
    .filter(x => usual > 0 && x.s.vph >= 2 * usual && x.s.views >= 300 && !followedUp.has(x.r.youtube_id) && !sequelOf(x.r))
    .sort((a, b) => b.s.vph - a.s.vph)[0];
  return best ? { youtube_id: best.r.youtube_id, title: best.r.title, topic: best.r.topic, format,
                  vph: Math.round(best.s.vph), times: Math.round(best.s.vph / usual * 10) / 10 } : null;
};

// ---- The weekly long video (owner, 1 Jan 2027) expands a Short that did well: the most viewed one of the last
// 45 days with at least LONG_MIN_VIEWS. A Short and its follow-ups are one subject, used once; the long video's
// topic starts "[long version of <first Short's id>]". With no such Short left, no long is written that week.
const LONG_MIN_VIEWS = 900;
const shortToExpand = () => {
  const byId = {}, families = {}, used = new Set();
  for (const r of rowsOf.TIN) if (r.youtube_id) byId[r.youtube_id] = r;
  const root = id => { for (let n = 0; n < 20 && byId[id] && sequelOf(byId[id]); n++) id = sequelOf(byId[id]); return id; };
  for (const r of rowsOf.TIN) for (const m of String(r.topic || '').matchAll(/long version of ([\w-]{11})/g)) used.add(root(m[1]));
  for (const r of rowsOf.TIN) if (r.format === 'short' && stats[r.youtube_id]) (families[root(r.youtube_id)] ||= []).push(r);
  const top = Object.entries(families).filter(([id]) => !used.has(id))
    .map(([id, rows]) => ({ id, rows: rows.sort((a, b) => stats[b.youtube_id].views - stats[a.youtube_id].views) }))
    .filter(f => stats[f.rows[0].youtube_id].views >= LONG_MIN_VIEWS)
    .sort((a, b) => stats[b.rows[0].youtube_id].views - stats[a.rows[0].youtube_id].views)[0];
  return top ? { youtube_id: top.id, shorts: top.rows.map(r => ({ title: r.title, topic: String(r.topic || '').replace(/^\[[^\]]*\]\s*/, ''),
                 script: r.script, views: stats[r.youtube_id].views })) } : null;
};
const longDay = [6].includes(tomorrow), expand = longDay ? shortToExpand() : null;

// ---- TIN hot lane: one Short a day on the thing inside Minecraft rising fastest. Searches rotate by weekday
// (each search costs 100 of the 10,000 daily YouTube units). Only things in the game since 1 Jan 2027 (owner):
// 8 of 16 such Shorts passed 900 views, none of 7 about people, sales or release history did.
const HOT_QUERIES = ['minecraft mobs', 'minecraft', 'minecraft secrets', 'minecraft update', 'minecraft blocks', 'minecraft theory', 'minecraft facts'];

// Weekly plan per channel. Edit here to change what is written and when.
const ON_GAD = """ + ("true" if CHANNELS["GAD"]["youtube"] and not CHANNELS["GAD"].get("twin_of") else "false") + r""";
const jobs = [
  // TIN long: one a week, for Saturday (written two days ahead), built from a Short that did well.
  { code: 'TIN', channel: 'gta', language: 'en', lane: 'evergreen', enabled: true,
    searches: [{ q: 'minecraft history', lang: 'en', label: 'Search "minecraft history"' }],
    formats: expand ? ['long'] : [], expand },
  // TIN sleep video on Sun (its own job: a one-hour script needs the whole answer to itself).
  // Stopped (owner, 1 Jan 2027); the last one goes out on 3 Jan.
  { code: 'TIN', channel: 'gta', language: 'en', lane: 'evergreen', enabled: false,
    searches: [{ q: 'minecraft facts to fall asleep to', lang: 'en', label: 'Search "minecraft facts to fall asleep to"' }],
    formats: [0].includes(tomorrow) ? ['sleep'] : [] },
  // TIN hot lane: the daily Short, published as soon as it is approved.
  { code: 'TIN', channel: 'gta', language: 'en', lane: 'hot', enabled: true,
    searches: [{ q: HOT_QUERIES[todayIst], lang: 'en', label: `Search "${HOT_QUERIES[todayIst]}"` }],
    formats: ['short'], sequel: winner(['TIN'], 'short') },
  // GAF: paused (owner, 1 Jan 2027). Rendering is off too: node "Render & approve" in GAF · 02 is disabled.
  { code: 'GAF', channel: 'kids_en', language: 'en', lane: 'evergreen', enabled: false,
    searches: [{ q: 'bedtime story for kids', lang: 'en', label: '' }],
    formats: [...([2, 5].includes(tomorrow) ? ['long'] : []), ...([1, 3, 5].includes(tomorrow) ? ['short'] : [])] },
  { code: 'GAD', channel: 'kids_hi', language: 'hi', lane: 'evergreen', enabled: ON_GAD, // off while GAD is made as Hindi twins of GAF
    searches: [{ q: 'hindi moral stories for kids', lang: 'hi', label: 'Search "hindi moral stories for kids"' }],
    formats: [...([0].includes(tomorrow) ? ['long'] : []), ...([2, 4].includes(tomorrow) ? ['short'] : [])] },
];
return jobs.filter(c => c.enabled && c.formats.length).flatMap((c, k) => {
  const job = { ...c, k, no_long: longDay && !expand, past_titles: (past[c.channel] || []).slice(-30),
                clips: c.channel === 'gta' ? clipText : '', reuse: c.formats.includes('sleep') ? reuseText : '' };
  delete job.searches;
  return c.searches.map(s => ({ json: { k, q: s.q, lang: s.lang, label: s.label, publishedAfter: weekAgo, job } }));
});
"""
code(w, "Build channel jobs", BUILD_JOBS, [x + 380, 480])
http(w, "YouTube: what is trending", [x + 380, 300], "GET",
     "https://www.googleapis.com/youtube/v3/search",
     query=[("part", "snippet"), ("q", "={{ $json.q }}"), ("type", "video"),
            ("order", "viewCount"), ("maxResults", "25"),
            ("publishedAfter", "={{ $json.publishedAfter }}"),
            ("relevanceLanguage", "={{ $json.lang }}")],
     cred="youTubeOAuth2Api")
w.nodes[-1]["_youtube"] = CHANNELS["TIN"]["youtube"]  # search only; any channel's login works
code(w, "Trend ids", r"""
const items = $json.items || [];
return { json: { ids: items.map(v => v.id && v.id.videoId).filter(Boolean).join(',') || 'none',
                 channels: [...new Set(items.map(v => v.snippet && v.snippet.channelId).filter(Boolean))].join(',') || 'none' } };
""", [x + 600, 120], each=True)
# Views and channel sizes, so outliers (small channel, big views) can be told apart. 1 unit each.
http(w, "YouTube: trend stats", [x + 820, 120], "GET", "https://www.googleapis.com/youtube/v3/videos",
     query=[("part", "snippet,statistics"), ("id", "={{ $json.ids }}"), ("maxResults", "50")],
     cred="youTubeOAuth2Api", alwaysOutputData=True, onError="continueRegularOutput")
w.nodes[-1]["_youtube"] = CHANNELS["TIN"]["youtube"]
http(w, "YouTube: trend channels", [x + 1040, 120], "GET", "https://www.googleapis.com/youtube/v3/channels",
     query=[("part", "statistics"), ("id", "={{ $('Trend ids').item.json.channels }}"), ("maxResults", "50")],
     cred="youTubeOAuth2Api", alwaysOutputData=True, onError="continueRegularOutput")
w.nodes[-1]["_youtube"] = CHANNELS["TIN"]["youtube"]
code(w, "Score trends", r"""
// One search's videos with views, views per hour and channel size. ratio = views / channel size
// (at least 1,000): a high ratio means the topic, not the channel, is pulling the views.
const s = $('Build channel jobs').item.json;
const subs = {};
for (const c of ($json.items || [])) subs[c.id] = c.statistics && !c.statistics.hiddenSubscriberCount ? Number(c.statistics.subscriberCount || 0) : null;
const vids = ($('YouTube: trend stats').item.json.items || []).filter(v => v.snippet && v.statistics).map(v => {
  const views = Number(v.statistics.viewCount || 0), ageH = Math.max(1, (Date.now() - Date.parse(v.snippet.publishedAt)) / 3600e3);
  const sb = subs[v.snippet.channelId] ?? null;
  return { title: v.snippet.title, channel: v.snippet.channelTitle, views, vph: Math.round(views / ageH), subs: sb,
           ratio: sb === null ? null : views / Math.max(sb, 1000) };
});
return { json: { k: s.k, label: s.label, vids } };
""", [x + 1260, 120], each=True)

PACK = r"""
// Put each job's searches back together and write its request to Claude.
const jobs = {};
for (const it of $('Build channel jobs').all()) jobs[it.json.k] = it.json.job;
const searches = $input.all().map(i => i.json);
const n = v => v >= 1e6 ? (v / 1e6).toFixed(1) + 'M' : v >= 1e3 ? Math.round(v / 1e3) + 'k' : String(v);
const line = v => `- ${v.title} (${v.channel}; ${n(v.views)} views, ${n(v.vph)}/hour, ` +
  (v.subs === null ? 'subscribers hidden' : n(v.subs) + ' subscribers') + (v.ratio >= 3 ? `, ${Math.round(v.ratio)}x its channel size` : '') + ')';
const out = [];
// Kids channels keep the request they had before the TIN trial, word for word.
const plain = (job, vids) => `Channel: ${job.channel}\nLanguage: ${job.language}\nWrite these videos for the day after tomorrow: ${job.formats.join(', ')}\n\n` +
  `Top videos on this subject in the last 7 days (learn what topics and hooks work; never copy):\n${vids.slice(0, 20).map(v => `- ${v.title} (${v.channel})`).join('\n')}\n\n` +
  `Our last 30 titles on this channel (do not repeat):\n${job.past_titles.map(t => '- ' + t).join('\n') || '- none yet'}`;
for (const k of Object.keys(jobs).map(Number).sort((a, b) => a - b)) {
  const job = jobs[k];
  if (job.channel !== 'gta') {
    out.push({ json: { ...job, user_prompt: plain(job, searches.filter(s => s.k === k).flatMap(s => s.vids || [])) } });
    continue;
  }
  const trends = searches.filter(s => s.k === k).map(s => {
    const vids = s.vids || [];
    const outliers = vids.filter(v => v.ratio !== null && v.ratio >= 3 && v.views >= 5000).sort((a, b) => b.ratio - a.ratio).slice(0, 8);
    const rest = vids.filter(v => !outliers.includes(v)).sort((a, b) => b.vph - a.vph).slice(0, 10);
    return `${s.label}, last 7 days\nOutliers: small channels with far more views than subscribers (the topic is pulling the views, not the channel; the strongest signal):\n` +
      (outliers.map(line).join('\n') || '- none this week') + `\nOther top videos, fastest first:\n` + (rest.map(line).join('\n') || '- none');
  }).join('\n\n');
  const lane = job.lane === 'hot'
    ? `Lane: HOT. Write the Short on the thing inside Minecraft that is rising fastest in the trend list below: a mob, block, item, biome, structure, mechanic, glitch or world secret, never people, companies, sales or release history (see "Hot lane" in your rules). It is published as soon as it is approved, usually today.`
    : `Write these videos for the day after tomorrow.`;
  const sq = job.sequel ? `\n\nFollow-up: our ${job.sequel.format} "${job.sequel.title}" (topic: ${job.sequel.topic}) is getting ${job.sequel.vph} views per hour, ` +
      `${job.sequel.times}x our usual. Make the ${job.sequel.format} you write today its follow-up (see "Follow-ups" in your rules) and set "sequel_of": "${job.sequel.youtube_id}".` +
      (job.lane === 'hot' ? ' Today the follow-up takes the place of a new rising topic.' : '') : '';
  const ex = job.expand ? `\n\nExpand a Short: viewers picked this subject, so make the long video about it (see "Long videos from Shorts" in your rules). Our Shorts on it, most viewed first:\n` +
      job.expand.shorts.map(s => `- "${s.title}" (${s.views} views; topic: ${s.topic})\n  Script: ${s.script}`).join('\n') : '';
  const user = `Channel: ${job.channel}\nLanguage: ${job.language}\n${lane}\nFormats: ${job.formats.join(', ')}${sq}${ex}\n\n` +
    `Trends (learn which topics and hooks work; never copy):\n${trends}\n\n` +
    `Our last 30 titles on this channel (do not repeat):\n${job.past_titles.map(t => '- ' + t).join('\n') || '- none yet'}` +
    (job.clips ? `\n\nOur recorded gameplay clips (write only about these):\n${job.clips}` : '') +
    (job.reuse ? `\n\nPictures you may reuse for the sleep video (id:scene | picture | what it showed):\n${job.reuse}` : '');
  out.push({ json: { ...job, user_prompt: user } });
}
return out;
"""
code(w, "Pack trend context", PACK, [x + 600, 300])
# Scripts go through Anthropic's Message Batches API: half price, same model and answers, ready
# within minutes to a few hours (always long before the videos are due). The system prompt is cached.
code(w, "Batch request", r"""
const system = [{ type: 'text', text: """ + json.dumps(SCRIPT_PROMPT) + r""", cache_control: { type: 'ephemeral' } }];
return [{ json: { requests: $input.all().map((it, i) => ({ custom_id: 'job-' + i,
  // medium effort: Sonnet 5.5 defaults to high and spent 28-32k tokens thinking on long TIN scripts (6 Dec)
  params: { model: $env.CLAUDE_MODEL, max_tokens: 64000, output_config: { effort: 'medium' }, system, messages: [{ role: 'user', content: it.json.user_prompt }] } })) } }];
""", [x + 820, 300])
ANTH = [("x-api-key", "={{ $env.ANTHROPIC_API_KEY }}"), ("anthropic-version", "2023-06-01")]
http(w, "Claude: submit batch", [x + 820, 480], "POST", "https://api.anthropic.com/v1/messages/batches",
     headers=ANTH, json_body="={{ JSON.stringify($json) }}")
w.add("Wait 10 min", "n8n-nodes-base.wait", 1.1, {"amount": 10, "unit": "minutes"}, [x + 1040, 480], webhookId=str(uuid.uuid4()))
http(w, "Claude: batch status", [x + 1260, 480], "GET",
     "=https://api.anthropic.com/v1/messages/batches/{{ $('Claude: submit batch').first().json.id }}", headers=ANTH)
if_node(w, "Batch done?", "={{ $json.processing_status }}", "equals", "ended", [x + 1480, 480])
http(w, "Claude: batch results", [x + 1700, 480], "GET", "={{ $json.results_url }}", headers=ANTH, text_response=True)
code(w, "Unpack results", r"""
// JSONL, one line per job; keep the jobs' order and pass on only the answers that succeeded
const lines = String($json.data || '').split('\n').filter(l => l.trim()).map(l => JSON.parse(l));
lines.sort((a, b) => Number(a.custom_id.split('-')[1]) - Number(b.custom_id.split('-')[1]));
// cost ledger: report each answer's token usage to the producer (never blocks the scripts)
for (const l of lines) {
  const u = l.result && l.result.type === 'succeeded' && l.result.message && l.result.message.usage;
  if (!u) continue;
  try {
    await this.helpers.httpRequest({ method: 'POST', url: 'http://producer:8000/usage/add', json: true,
      headers: { 'x-token': $env.PRODUCER_TOKEN },
      body: { kind: 'scripts', model: $env.CLAUDE_MODEL, usage: u, batch: true, channel: 'all', row: 'daily scripts' } });
  } catch (e) { /* ledger is best-effort */ }
}
// _job: which job (= its "Pack trend context" item) the answer belongs to
return lines.filter(l => l.result && l.result.type === 'succeeded')
  .map(l => ({ json: { ...l.result.message, _job: Number(l.custom_id.split('-')[1]) } }));
""", [x + 1920, 480])

PARSE = r"""
// Turn Claude's JSON answer into one Sheet row per video. Row ids start with the channel code.
const CODE_OF = """ + json.dumps(CODE_OF) + r""";
const JOBS = $('Pack trend context').all().map(i => i.json);
const out = [];
// drop empty defaults so long sleep storyboards fit in one Sheets cell (max 50,000 characters)
const compact = sp => JSON.stringify((sp || []).map(s => Object.fromEntries(Object.entries(s).filter(([k, v]) =>
  !(Array.isArray(v) && !v.length) && !(k === 'motion' && v === false) && v !== ''))));
for (const item of $input.all()) {
  const text = (item.json.content || []).map(c => c.text || '').join('');
  const start = text.indexOf('['), end = text.lastIndexOf(']');
  let videos = [];
  try { videos = JSON.parse(text.slice(start, end + 1)); } catch (e) { continue; }
  const job = JOBS[item.json._job] || {};
  // hot lane: first pictures also go to the half-price batch (1 Jan 2027), but its render waits at most an hour
  const notes = job.lane === 'hot' ? 'written by n8n; hot lane; batch pictures' : 'written by n8n; batch pictures';
  for (const v of videos) {
    const code = CODE_OF[v.channel] || 'ALL';
    if (compact(v.scene_prompts).length > 49000) continue;  // too big for a Sheets cell: skipped, never half-written
    // An answer can come back with an empty storyboard (21 Dec: a TIN long video had script "" and no scenes).
    // Such a row goes on the board as Error, never Scripted, so it can't block that channel's render queue.
    const sp = v.scene_prompts || [];
    const empty = !sp.length || !sp.every(s => s && s.say && (s.shot || s.clip || s.from || s.compile));
    out.push({ json: {
      tab: code,
      id: `${code.toLowerCase()}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
      status: empty ? 'Error' : 'Scripted', created: new Date().toISOString().slice(0, 10),
      channel: v.channel, language: v.language, format: v.format,
      // a follow-up is marked in its topic (notes are overwritten at publishing), so a winner gets only one
      // the same for the Short that a long video expands
      topic: job.expand && v.format === 'long' ? `[long version of ${job.expand.youtube_id}] ${v.topic}` : job.sequel && v.sequel_of === job.sequel.youtube_id && v.format === job.sequel.format ? `[sequel of ${v.sequel_of}] ${v.topic}` : v.topic,
      title: v.title, description: v.description, tags: v.tags,
      // the spoken script is always exactly the scene lines, so the board never disagrees with the video
      script: (v.scene_prompts || []).every(s => s.say) ? v.scene_prompts.map(s => s.say.trim()).join(' ') : v.script,
      scene_prompts: compact(v.scene_prompts), thumbnail_prompt: v.thumbnail_prompt,
      thumbnail_text: v.thumbnail_text || '', made_for_kids: !!v.made_for_kids,
      synthetic: !!v.synthetic, job_id: '', video_url: '', thumbnail_url: '',
      youtube_id: '', instagram_id: '', published: '', views_48h: '', notes: empty ? 'scriptwriter returned an empty storyboard; ask Claude to rewrite it' : notes, publish_at: ''
    }});
  }
}
return out;
"""
code(w, "Parse scripts into rows", PARSE, [x + 1040, 300])
w.chain("Batch request", "Claude: submit batch", "Wait 10 min", "Claude: batch status", "Batch done?")
w.link("Batch done?", "Claude: batch results", 0)
w.link("Batch done?", "Wait 10 min", 1)
w.chain("Claude: batch results", "Unpack results", "Parse scripts into rows")
y = 120
for code_ in CHANNELS:
    code(w, f"Rows for {code_}", "return $input.all().filter(i => i.json.tab === '" + code_ +
         "').map(i => { const { tab, ...row } = i.json; return { json: row }; });", [x + 1260, y])
    sheets_append_tab(w, f"Add to {code_}", code_, [x + 1480, y])
    w.link("Parse scripts into rows", f"Rows for {code_}")
    w.link(f"Rows for {code_}", f"Add to {code_}")
    y += 180
code(w, "Count", r"""
const n = {}; for (const i of $('Parse scripts into rows').all()) n[i.json.tab] = (n[i.json.tab] || 0) + 1;
const parts = Object.entries(n).map(([k, v]) => `[${k}] ${v}`);
const bad = $('Parse scripts into rows').all().map(i => i.json).filter(r => r.status === 'Error');
const warn = bad.length ? '\n⚠️ Empty script, marked Error (ask Claude to rewrite): ' + bad.map(r => `[${r.tab}] ${r.title}`).join('; ') : '';
const noLong = $('Build channel jobs').first().json.job.no_long ? '\nNo long video this week: no Short above 900 views is left to expand.' : '';
return [{ json: { text: (parts.length ? '📝 New scripts on the board: ' + parts.join(', ') : '📝 No scripts due today.') + warn + noLong } }];
""", [x + 1260, y + 60])
telegram(w, "Tell me", "={{ $json.text }}", [x + 1480, y + 60])
http(w, "Send first pictures to batch", [x + 1260, y + 240], "POST", "http://producer:8000/prefetch",
     headers=[("x-token", "={{ $env.PRODUCER_TOKEN }}")], executeOnce=True,
     json_body="={{ JSON.stringify({ rows: $('Parse scripts into rows').all().map(i => i.json).filter(r => /batch pictures/.test(r.notes)) }) }}")
w.nodes[-1]["onError"] = "continueRegularOutput"  # a batch problem only means the render draws at full price
w.link("Parse scripts into rows", "Send first pictures to batch")
w.link("Parse scripts into rows", "Count")
w.link("Count", "Tell me")
for code_, cfg_ in CHANNELS.items():
    if cfg_.get("twin_of"):
        add_twin_nodes(w, f"Rows for {cfg_['twin_of']}", code_, x + 1700, y + 240)
reads = [f"Read {c}" for c in CHANNELS]
w.chain("Daily 6 am IST", *reads, "List gameplay clips", "Our recent video ids", "YouTube: our recent videos",
        "Build channel jobs", "YouTube: what is trending", "Trend ids", "YouTube: trend stats", "YouTube: trend channels",
        "Score trends", "Pack trend context", "Batch request")
retry_sheets(w)
w.dump(KIT / "n8n/ALL_01_scripts.json")


# ======================= ALL · Render & approve (shared, called by each channel) =======================
# Input: one board row plus "tab" (the channel code). Renders it, asks for approval on Telegram and
# writes every step back to that channel's tab. Each call is its own run, so each video gets its
# own approval message.
w = WF("ALL · Render & approve")
w.add("Render request", "n8n-nodes-base.executeWorkflowTrigger", 1.1, {"inputSource": "passthrough"}, [0, 300])
REQ = "$('Render request').first().json"
TABX = {"__rl": True, "value": "={{ " + REQ + ".tab }}", "mode": "name"}
def upd(name, pos):
    return w.add(name, "n8n-nodes-base.googleSheets", 4.5,
                 {"operation": "update", "documentId": SHEET_DOC, "sheetName": TABX,
                  "columns": {"mappingMode": "autoMapInputData", "value": {}, "matchingColumns": ["id"]},
                  "options": {}}, pos)
http(w, "Producer: start render", [220, 300], "POST", "http://producer:8000/produce",
     headers=[("x-token", "={{ $env.PRODUCER_TOKEN }}")],
     json_body="={{ JSON.stringify((({ tab, row_number, ...r }) => ({ ...r, scene_prompts: JSON.parse(r.scene_prompts) }))($json)) }}")
code(w, "Mark rendering", "return { json: { id: " + REQ + ".id, status: 'Rendering', job_id: $json.job_id } };", [440, 300], each=True)
upd("Board: rendering", [660, 300])
w.add("Wait 4 min", "n8n-nodes-base.wait", 1.1, {"amount": 4, "unit": "minutes"}, [880, 300], webhookId=str(uuid.uuid4()))
http(w, "Producer: check job", [1100, 300], "GET", "=http://producer:8000/jobs/{{ $json.job_id }}",
     headers=[("x-token", "={{ $env.PRODUCER_TOKEN }}")])
code(w, "Keep job id", r"""
const prev = $('Wait 4 min').item.json;
return { json: { ...$json, id: prev.id, job_id: prev.job_id } };
""", [1320, 300], each=True)
if_node(w, "Done?", "={{ $json.status }}", "equals", "done", [1540, 300])
if_node(w, "Error?", "={{ $json.status }}", "equals", "error", [1760, 440])
code(w, "Mark error", "return { json: { id: $json.id, status: 'Error', notes: $json.error } };", [1980, 380], each=True)
upd("Board: error", [2200, 380])
telegram(w, "Error alert", "={{ '[' + " + REQ + ".tab + '] ⚠️ Render failed for ' + $json.id + '. Reason is in the notes column.' }}", [2420, 380])
code(w, "Mark review", r"""
return { json: { id: $json.id, status: 'Review', video_url: $json.result.video_url,
  thumbnail_url: $json.result.thumbnail_url } };
""", [1760, 180], each=True)
upd("Board: review", [1980, 180])
w.add("Telegram: approve?", "n8n-nodes-base.telegram", 1.2,
      {"operation": "sendAndWait", "chatId": "={{ $env.TELEGRAM_CHAT_ID }}",
       # The title says which video this is; ?v=<job> makes phones fetch this render, not a cached older cut.
       "message": "={{ '[' + " + REQ + ".tab + '] 🎬 Ready to review\\n' + (" + REQ + ".title || $json.id) + '\\n(' + (" + REQ + ".format || 'video') + ', ' + $json.id + ')' + (" + REQ + ".publish_at ? '\\nGoes live: ' + " + REQ + ".publish_at : '') + '\\n\\nVideo: ' + $('Mark review').item.json.video_url + '?v=' + $('Mark rendering').item.json.job_id + '\\nThumbnail: ' + $('Mark review').item.json.thumbnail_url + '?v=' + $('Mark rendering').item.json.job_id + '\\n\\nWatch it fully. Approve to publish, Decline to redo. You will get a confirmation message.' }}",
       "approvalOptions": {"values": {"approvalType": "double"}},
       "options": {"appendAttribution": False,
                   "limitWaitTime": {"values": {"limitType": "afterTimeInterval", "resumeAmount": 24, "resumeUnit": "hours"}}}},
      [2200, 180], webhookId=str(uuid.uuid4()))
code(w, "Approved or redo", r"""
const id = $('Mark review').item.json.id;
const answered = $json.data && typeof $json.data.approved === 'boolean';
const ok = answered && $json.data.approved === true;
// no answer within 24 hours: leave it in Review (not Redo) so it is never lost
return { json: answered ? { id, status: ok ? 'Approved' : 'Redo', notes: ok ? 'approved on Telegram' : 'declined on Telegram' }
                        : { id, status: 'Review', notes: 'approval request expired after 24 h; set Scripted to send it again' } };
""", [2420, 180], each=True)
upd("Board: decision", [2640, 180])
# Confirms each decision in its own message, so the owner can see what they already answered.
code(w, "Confirm text", r"""
const r = $('Render request').first().json, d = $('Approved or redo').item.json;
const esc = t => String(t || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const name = '<b>' + esc(r.title || d.id) + '</b>\n(' + esc(d.id) + ')';
const text = d.status === 'Approved'
  ? '✅ Approved: ' + name + '\nIt uploads on the next ' + esc(r.tab) + ' run (every 2 hours)' + (r.publish_at ? ' and goes live ' + esc(r.publish_at) : '') + '. Nothing more to press.'
  : d.status === 'Redo'
  ? '❌ Declined: ' + name + '\nMarked Redo. Tell Claude what to change.'
  : '⏰ No answer in 24 hours: ' + name + '\nIt stays in Review. Ask Claude to send it again.';
return { json: { text: '[' + esc(r.tab) + '] ' + text } };
""", [2860, 180], each=True)
telegram(w, "Telegram: confirm", "={{ $json.text }}", [3080, 180])
w.chain("Render request", "Producer: start render", "Mark rendering", "Board: rendering", "Wait 4 min",
        "Producer: check job", "Keep job id", "Done?")
w.link("Done?", "Mark review", 0)
w.link("Done?", "Error?", 1)
w.link("Error?", "Mark error", 0)
w.link("Error?", "Wait 4 min", 1)
w.chain("Mark error", "Board: error", "Error alert")
w.chain("Mark review", "Board: review", "Telegram: approve?", "Approved or redo", "Board: decision",
        "Confirm text", "Telegram: confirm")
w.dump(KIT / "n8n/ALL_render_approve.json")


# ======================= <CODE> · 02 Publish (one small workflow per channel) =======================
def build_publish(code_):
    cfg = CHANNELS[code_]
    w = WF(f"{code_} · 02 Publish")
    w.add("Every 2 hours", "n8n-nodes-base.scheduleTrigger", 1.2,
          {"rule": {"interval": [{"field": "hours", "hoursInterval": 2}]}}, [0, 300])
    sheets_read_tab(w, f"Read {code_}", code_, [220, 300])

    # ---- render: hand one scripted video to the shared workflow ----
    src = cfg.get("twin_of")
    if src:  # twins wait until the original's pictures exist
        sheets_read_tab(w, f"Read {src}", src, [330, 0], executeOnce=True)
    code(w, "Pick a scripted row", r"""
    const own = $('Read """ + code_ + r"""').all().map(i => i.json);
    const src = """ + (f"$('Read {src}').all().map(i => i.json)" if src else "[]") + r""";
    const done = s => ['Review', 'Approved', 'Published'].includes(s);
    const ready = new Set(src.filter(r => done(r.status)).map(r => r.id));
    const ownDone = new Set(own.filter(r => ['Approved', 'Published'].includes(r.status)).map(r => r.id));
    // Scripts are written two days ahead and their first pictures go to the half-price Gemini batch.
    // A row renders as soon as its batch is back (or failed, or had nothing to draw), so the owner has
    // about two days for approval and fixes. A batch still running after 20 h is not waited for (the
    // render draws the rest live); a row the producer knows nothing about waits until the next IST day.
    // Hot-lane Shorts (1 Jan 2027) wait at most an hour for their batch, and never for a day.
    const todayIst = new Date(Date.now() + 5.5 * 3600e3).toISOString().slice(0, 10);
    const batchRows = own.filter(r => r.status === 'Scripted' && /batch pictures/.test(String(r.notes || '')));
    let batch = null;
    if (batchRows.length) {
      try {
        batch = await this.helpers.httpRequest({ method: 'GET', json: true, timeout: 20000,
          url: 'http://producer:8000/prefetch?ids=' + encodeURIComponent(batchRows.map(r => r.id).join(',')),
          headers: { 'x-token': $env.PRODUCER_TOKEN } });
      } catch (e) { batch = null; }  // producer unreachable: fall back to waiting a day
    }
    const picturesReady = r => {
      const st = batch && batch[r.id];
      const hot = /hot lane/.test(String(r.notes || ''));
      if (!st) return hot || String(r.created || '').slice(0, 10) < todayIst;
      if (['PENDING', 'RUNNING'].includes(st.state)) return Date.now() / 1000 - (st.submitted_ts || 0) > (hot ? 3600 : 20 * 3600);
      return true;
    };
    const rows = own.filter(r => r.status === 'Scripted').filter(r => {
      if (/batch pictures/.test(String(r.notes || '')) && !picturesReady(r)) return false;
      const m = String(r.notes || '').match(/pictures from ([\w\-]+)/);
      if (m) return ready.has(m[1]);
      let sp = []; try { sp = JSON.parse(r.scene_prompts); } catch (e) {}
      if (sp.length && sp.every(s => s.compile)) return sp.every(s => ownDone.has(s.compile)); // a compilation waits for its episodes
      return true;
    });
    rows.sort((a, b) => /hot lane/.test(String(b.notes || '')) - /hot lane/.test(String(a.notes || '')));  // hot-lane Shorts render first
    return rows.slice(0, """ + str(cfg.get("renders_per_run", 1)) + r""").map(r => ({ json: { ...r, tab: '""" + code_ + r"""' } }));
    """, [440, 120])
    w.add("Render & approve", "n8n-nodes-base.executeWorkflow", 1.2,
          {"source": "database", "workflowId": {"__rl": True, "value": RENDER_WF_ID, "mode": "id"},
           "mode": "each", "options": {"waitForSubWorkflow": False}}, [660, 120],  # each video: its own run and its own approval
          **({"disabled": True} if cfg.get("paused") else {}))
    if src:
        w.chain("Every 2 hours", f"Read {code_}", f"Read {src}", "Pick a scripted row", "Render & approve")
    else:
        w.chain("Every 2 hours", f"Read {code_}", "Pick a scripted row", "Render & approve")

    # ---- publish: upload approved videos to this channel ----
    code(w, "Pick approved rows", r"""
    const all = $input.all().map(i => i.json);
    const rows = all.filter(r => r.status === 'Approved' && !r.youtube_id).slice(0, 4); // never upload twice
    const SLOTS = """ + json.dumps(cfg.get("slots", {})) + r""";
    const IST = 5.5 * 3600e3, taken = new Set(all.map(r => Date.parse(r.publish_at)).filter(t => t > 0));
    const nextSlot = fmt => {  // next free calendar slot at least 2 h away (time to process)
      const s = SLOTS[fmt]; if (!s) return '';
      const now = new Date(Date.now() + IST);
      for (let d = 0; d < 60; d++) for (const time of s.slice(1)) {
        const [h, m] = time.split(':').map(Number);
        const t = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + d, h, m) - IST;
        if (!s[0].includes(new Date(t + IST).getUTCDay()) || t < Date.now() + 2 * 3600e3 || taken.has(t)) continue;
        taken.add(t);
        return new Date(t + IST).toISOString().slice(0, 19) + '+05:30';
      }
      return '';
    };
    return rows.map(r => ({ json: Date.parse(r.publish_at) > Date.now() + 30 * 60e3 ? r
      : { ...r, publish_at: nextSlot(r.format) || r.publish_at } }));
    """, [440, 560])
    http(w, "Download video", [660, 560], "GET", "={{ $json.video_url }}", file_response=True)
    w.add("YouTube: upload", "n8n-nodes-base.youTube", 1,
          {"resource": "video", "operation": "upload",
           "title": "={{ $('Pick approved rows').item.json.title }}",
           "regionCode": "IN",
           "categoryId": "20" if cfg["channel"] == "gta" else "1",
           "binaryProperty": "data",
           "options": {
               "description": "={{ $('Pick approved rows').item.json.description }}",
               "tags": "={{ $('Pick approved rows').item.json.tags }}",
               "privacyStatus": "={{ $env.PUBLISH_MODE === 'public' ? 'public' : 'private' }}",
               "selfDeclaredMadeForKids": "={{ String($('Pick approved rows').item.json.made_for_kids).toLowerCase() === 'true' }}",
               "defaultLanguage": "={{ $('Pick approved rows').item.json.language }}",
               "notifySubscribers": True}},
          [880, 560])  # no retry: a failed-looking upload can still land, and a retry would duplicate it
    http(w, "YouTube: set kids + AI flags", [1100, 560], "PUT", "https://www.googleapis.com/youtube/v3/videos",
         query=[("part", "status")], cred="youTubeOAuth2Api", onError="continueRegularOutput",
         json_body="={{ JSON.stringify({ id: $('YouTube: upload').item.json.uploadId, status: { privacyStatus: $env.PUBLISH_MODE === 'public' && !(Date.parse($('Pick approved rows').item.json.publish_at) > Date.now()) ? 'public' : 'private', ...(Date.parse($('Pick approved rows').item.json.publish_at) > Date.now() + 10 * 60e3 ? { publishAt: new Date(Date.parse($('Pick approved rows').item.json.publish_at)).toISOString() } : {}), selfDeclaredMadeForKids: String($('Pick approved rows').item.json.made_for_kids).toLowerCase() === 'true', containsSyntheticMedia: String($('Pick approved rows').item.json.synthetic).toLowerCase() === 'true' } }) }}")
    http(w, "Download thumbnail", [1320, 560], "GET", "={{ $('Pick approved rows').item.json.thumbnail_url }}",
         file_response=True, onError="continueRegularOutput")
    http(w, "YouTube: set thumbnail", [1540, 560], "POST", "https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
         query=[("videoId", "={{ $('YouTube: upload').item.json.uploadId }}")],
         cred="youTubeOAuth2Api", binary_body="data", onError="continueRegularOutput")
    pls = cfg["playlists"]
    if pls:
        http(w, "YouTube: add to playlist", [1650, 680], "POST", "https://www.googleapis.com/youtube/v3/playlistItems",
             query=[("part", "snippet")], cred="youTubeOAuth2Api", onError="continueRegularOutput",
             json_body="={{ JSON.stringify({ snippet: { playlistId: (" + json.dumps(pls) +
                       ")[$('Pick approved rows').item.json.format] || '" + pls.get("long", "") +
                       "', resourceId: { kind: 'youtube#video', videoId: $('YouTube: upload').item.json.uploadId } } }) }}")
    http(w, "Download captions", [1760, 760], "GET",
         "={{ $('Pick approved rows').item.json.video_url.replace(/\\.mp4$/, '.srt') }}",
         retry=False, onError="continueRegularOutput", text_response=True)
    http(w, "YouTube: add captions", [1980, 760], "POST", "https://www.googleapis.com/upload/youtube/v3/captions",
         query=[("part", "snippet"), ("uploadType", "multipart")], cred="youTubeOAuth2Api",
         retry=False, onError="continueRegularOutput",
         raw_body=("multipart/related; boundary=ytopscaptions",
                   "={{ '--ytopscaptions\\r\\nContent-Type: application/json; charset=UTF-8\\r\\n\\r\\n' + "
                   "JSON.stringify({ snippet: { videoId: $('YouTube: upload').item.json.uploadId, "
                   "language: $('Pick approved rows').item.json.language || '" + cfg["lang"] + "', name: '" + cfg["caption"] + "', isDraft: false } }) + "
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
    http(w, "Instagram: create Reel", [2200, 480], "POST", "=https://graph.facebook.com/v21.0/{{ $env.IG_USER_ID }}/media",
         query=[("media_type", "REELS"), ("video_url", "={{ $json.video_url }}"),
                ("caption", "={{ $json.caption }}"), ("share_to_feed", "true")], cred="facebookGraphApi")
    w.add("Wait 90 sec", "n8n-nodes-base.wait", 1.1, {"amount": 90, "unit": "seconds"}, [2420, 480], webhookId=str(uuid.uuid4()))
    http(w, "Instagram: publish Reel", [2640, 480], "POST", "=https://graph.facebook.com/v21.0/{{ $env.IG_USER_ID }}/media_publish",
         query=[("creation_id", "={{ $json.id }}")], cred="facebookGraphApi")
    code(w, "Mark published", r"""
    const r = $('Pick approved rows').item.json;
    return { json: { id: r.id, status: 'Published', youtube_id: $('YouTube: upload').item.json.uploadId,
      published: new Date().toISOString().slice(0, 16), publish_at: r.publish_at || '', notes: Date.parse(r.publish_at) > Date.now() + 10 * 60e3 ? 'scheduled for ' + r.publish_at
           : $env.PUBLISH_MODE === 'public' ? 'live' : 'uploaded private (schedule it in Studio, or set publish_at)' } };
    """, [2860, 600], each=True)
    sheets_update_tab(w, "Board: published", code_, [3080, 600])
    telegram(w, "Published alert", "={{ '[" + code_ + "] ✅ Uploaded ' + $json.id + ': https://youtu.be/' + $json.youtube_id }}", [3300, 600])
    w.link(f"Read {code_}", "Pick approved rows")
    w.chain("Pick approved rows", "Download video", "YouTube: upload", "YouTube: set kids + AI flags",
            "Download thumbnail", "YouTube: set thumbnail", *(["YouTube: add to playlist"] if pls else []),
            "Download captions", "YouTube: add captions", "Short and Instagram set up?")
    w.link("Short and Instagram set up?", "Instagram caption", 0)
    w.link("Short and Instagram set up?", "Mark published", 1)
    w.chain("Instagram caption", "Instagram: create Reel", "Wait 90 sec", "Instagram: publish Reel", "Mark published")
    w.chain("Mark published", "Board: published", "Published alert")
    use_youtube(w, cfg["youtube"])
    w.dump(KIT / f"n8n/{code_}_02_publish.json")


for c in CHANNELS:
    build_publish(c)


# ======================= ALL · 10 Sync twin schedules =======================
# Hourly: each Hindi twin follows its English original. Original scheduled -> twin scheduled for the
# same minute; original public -> twin goes public. Nothing happens until the original is scheduled.
for code_, cfg_ in CHANNELS.items():
    src = cfg_.get("twin_of")
    if not src:
        continue
    w = WF(f"ALL · 10 Sync twin schedules")
    w.add("Every hour", "n8n-nodes-base.scheduleTrigger", 1.2,
          {"rule": {"interval": [{"field": "hours", "hoursInterval": 1}]}}, [0, 300])
    sheets_read_tab(w, f"Read {code_}", code_, [220, 300], executeOnce=True)
    sheets_read_tab(w, f"Read {src}", src, [440, 300], executeOnce=True)
    code(w, "Pairs", r"""
const srcRows = Object.fromEntries($('Read """ + src + r"""').all().map(i => [i.json.id, i.json]));
const pairs = [];
for (const r of $('Read """ + code_ + r"""').all().map(i => i.json)) {
  const m = String(r.notes || '').match(/(?:pictures from|twin of) ([\w\-]+)/);
  const o = m && srcRows[m[1]];
  if (r.youtube_id && o && o.youtube_id) pairs.push({ id: r.id, twin: r.youtube_id, original: o.youtube_id });
}
return pairs.length ? [{ json: { pairs, originals: pairs.map(p => p.original).join(','), twins: pairs.map(p => p.twin).join(',') } }] : [];
""", [660, 300])
    http(w, "Originals status", [880, 300], "GET", "https://www.googleapis.com/youtube/v3/videos",
         query=[("part", "status"), ("id", "={{ $json.originals }}")], cred="youTubeOAuth2Api")
    w.nodes[-1]["_youtube"] = CHANNELS[src]["youtube"]
    http(w, "Twins status", [1100, 300], "GET", "https://www.googleapis.com/youtube/v3/videos",
         query=[("part", "status"), ("id", "={{ $('Pairs').first().json.twins }}")], cred="youTubeOAuth2Api")
    w.nodes[-1]["_youtube"] = cfg_["youtube"]
    code(w, "What to change", r"""
const st = list => Object.fromEntries((list.items || []).map(v => [v.id, v.status]));
const orig = st($('Originals status').first().json), twin = st($json);
const out = [];
for (const p of $('Pairs').first().json.pairs) {
  const o = orig[p.original], t = twin[p.twin];
  if (!o || !t || t.privacyStatus === 'public') continue;
  const base = { privacyStatus: 'private', selfDeclaredMadeForKids: true, containsSyntheticMedia: false };
  if (o.privacyStatus === 'public') out.push({ json: { id: p.id, video: p.twin, status: { ...base, privacyStatus: 'public' }, why: 'original is live, twin published now' } });
  else if (o.publishAt && o.publishAt !== t.publishAt && Date.parse(o.publishAt) > Date.now() + 5 * 60e3)
    out.push({ json: { id: p.id, video: p.twin, status: { ...base, publishAt: o.publishAt }, why: 'scheduled for ' + o.publishAt + ' like the original' } });
}
return out;
""", [1320, 300])
    http(w, "Set twin status", [1540, 300], "PUT", "https://www.googleapis.com/youtube/v3/videos",
         query=[("part", "status")], cred="youTubeOAuth2Api", onError="continueRegularOutput",
         json_body="={{ JSON.stringify({ id: $json.video, status: $json.status }) }}")
    w.nodes[-1]["_youtube"] = cfg_["youtube"]
    telegram(w, "Tell me", "={{ '[" + code_ + "] 🗓 ' + $('What to change').item.json.id + ': ' + $('What to change').item.json.why }}", [1760, 300])
    w.chain("Every hour", f"Read {code_}", f"Read {src}", "Pairs", "Originals status", "Twins status",
            "What to change", "Set twin status", "Tell me")
    w.dump(KIT / "n8n/ALL_10_sync_twin_schedules.json")

    # ---- TOOLS: make twins of everything the original channel already published ----
    w = WF(f"TOOLS · Make {code_} twins of {src} videos")
    w.add("Start", "n8n-nodes-base.manualTrigger", 1, {}, [0, 300])
    sheets_read_tab(w, f"Read {src}", src, [220, 300], executeOnce=True)
    sheets_read_tab(w, f"Read {code_}", code_, [440, 300], executeOnce=True)
    code(w, "Originals without a twin", r"""
const have = new Set($('Read """ + code_ + r"""').all().map(i => String(i.json.notes || '').match(/(?:pictures from|twin of) ([\w\-]+)/)).filter(Boolean).map(m => m[1]));
const rows = $('Read """ + src + r"""').all().map(i => i.json)
  .filter(r => r.youtube_id && ['Approved', 'Published'].includes(r.status) && !have.has(r.id));
const isCompile = r => { try { return JSON.parse(r.scene_prompts).every(s => s.compile); } catch (e) { return false; } };
return [...rows.filter(r => !isCompile(r)), ...rows.filter(isCompile)].map(r => ({ json: r }));  // episodes first
""", [660, 300])
    sheets_append_tab(w, f"Add to {code_}", code_, [1760, 300])
    add_twin_nodes(w, "Originals without a twin", code_, 880, 300)
    w.chain("Start", f"Read {src}", f"Read {code_}", "Originals without a twin")
    w.dump(KIT / f"n8n/TOOLS_make_{code_}_twins.json")


# ======================= ALL · 09 Archive =======================
# Every Sunday: published videos older than 60 days move from each channel tab to ARCHIVE,
# so the working tabs stay short. Deletes run bottom-up so row numbers stay correct.
w = WF("ALL · 09 Archive")
w.add("Sundays 3 am IST", "n8n-nodes-base.scheduleTrigger", 1.2,
      {"rule": {"interval": [{"field": "cronExpression", "expression": "0 3 * * 0"}]}}, [0, 300])
prev = "Sundays 3 am IST"
y = 300
for code_ in CHANNELS:
    rd = sheets_read_tab(w, f"Read {code_}", code_, [220, y], executeOnce=True)
    old = code(w, f"Old in {code_}", r"""
    const cutoff = Date.now() - 60 * 864e5;
    return $input.all().map(i => i.json)
      .filter(r => r.status === 'Published' && r.published && Date.parse(r.published) < cutoff)
      .sort((a, b) => b.row_number - a.row_number)
      .map(r => ({ json: r }));
    """, [440, y])
    keep = code(w, f"Archive row {code_}", "const { row_number, ...r } = $json; return { json: { tab: '" + code_ + "', ...r } };", [660, y], each=True)
    sheets_append_tab(w, f"Add to ARCHIVE {code_}", "ARCHIVE", [880, y])
    w.add(f"Delete from {code_}", "n8n-nodes-base.googleSheets", 4.5,
          {"operation": "delete", "documentId": SHEET_DOC, "sheetName": tab(code_), "toDelete": "rows",
           "startIndex": "={{ $('Old in " + code_ + "').item.json.row_number }}", "numberToDelete": 1}, [1100, y])
    w.link(prev, rd)
    w.chain(rd, old, keep, f"Add to ARCHIVE {code_}", f"Delete from {code_}")
    prev = rd
    y += 200
retry_sheets(w)
w.dump(KIT / "n8n/ALL_09_archive.json")


# ======================= TIN · 03 Clips from Drive =======================
w = WF("TIN · 03 Clips from Drive")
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
w.dump(KIT / "n8n/TIN_03_clips_from_drive.json")
print("ok")
