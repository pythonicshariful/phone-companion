#!/usr/bin/env python3
"""Phone Companion Server — Shariful's own-phone dashboard backend.
Python 3 standard library only. Run: python3 server.py
Env: HOST (default 0.0.0.0), PORT (default 8766), ADMIN_PASSWORD (optional), DATA_DIR (default ./data)
"""
import base64, hashlib, hmac, html, json, os, re, secrets, sqlite3, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
from urllib.parse import urlparse, parse_qs, quote

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(BASE, "data")
FILES_DIR = os.path.join(DATA_DIR, "files")
DB_PATH = os.path.join(DATA_DIR, "phone.db")
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8766"))
LOCK = threading.RLock()
PAIR_ATTEMPTS = {}  # ip -> [timestamps]
KINDS = {"notification", "file", "sms", "call", "contact", "event"}
COMMANDS = {"ring","lock","screenshot","locate","start_screen","stop_screen",
            "sync_notifications","sync_files","sync_messages","sync_contacts"}
ALIASES = {"pairDevice":"pairdevice","reportStatus":"reportstatus","reportItems":"reportitems",
           "reportLocation":"reportlocation","reportScreenFrame":"reportscreenframe",
           "uploadPhoneFile":"uploadphonefile","pollCommands":"pollcommands","ackCommand":"ackcommand"}

def now(): return int(time.time())
def sha(s): return hashlib.sha256(s.encode()).hexdigest()

def db():
    os.makedirs(FILES_DIR, exist_ok=True)
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    with LOCK, db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS devices(id INTEGER PRIMARY KEY AUTOINCREMENT,
          name TEXT, model TEXT, android_version TEXT, app_version TEXT, token_hash TEXT,
          battery INTEGER, charging INTEGER, storage_used REAL, storage_total REAL,
          network TEXT, permissions TEXT DEFAULT '{}', lat REAL, lon REAL, accuracy REAL,
          loc_at INTEGER, last_seen INTEGER, created_at INTEGER);
        CREATE TABLE IF NOT EXISTS pairing_codes(id INTEGER PRIMARY KEY AUTOINCREMENT,
          code_hash TEXT, expires_at INTEGER, used_at INTEGER);
        CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY AUTOINCREMENT,
          device_id INTEGER, kind TEXT, external_id TEXT, title TEXT, subtitle TEXT,
          body TEXT, mime_type TEXT, size_bytes INTEGER, item_at TEXT, created_at INTEGER,
          UNIQUE(kind, external_id));
        CREATE TABLE IF NOT EXISTS commands(id INTEGER PRIMARY KEY AUTOINCREMENT,
          device_id INTEGER, type TEXT, status TEXT DEFAULT 'pending', note TEXT,
          created_at INTEGER, updated_at INTEGER);
        CREATE TABLE IF NOT EXISTS uploads(id INTEGER PRIMARY KEY AUTOINCREMENT,
          device_id INTEGER, name TEXT, mime_type TEXT, path TEXT, size_bytes INTEGER,
          external_id TEXT, created_at INTEGER);
        """)
        if not c.execute("SELECT v FROM meta WHERE k='secret'").fetchone():
            c.execute("INSERT INTO meta VALUES('secret',?)", (secrets.token_hex(32),))
        # admin password
        row = c.execute("SELECT v FROM meta WHERE k='admin_hash'").fetchone()
        env_pw = os.environ.get("ADMIN_PASSWORD")
        if env_pw:
            salt = secrets.token_hex(16)
            h = hashlib.pbkdf2_hmac("sha256", env_pw.encode(), bytes.fromhex(salt), 200_000).hex()
            c.execute("INSERT OR REPLACE INTO meta VALUES('admin_hash',?)", (salt + ":" + h,))
        elif not row:
            pw = secrets.token_urlsafe(12)
            salt = secrets.token_hex(16)
            h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()
            c.execute("INSERT INTO meta VALUES('admin_hash',?)", (salt + ":" + h,))
            p = os.path.join(BASE, "FIRST-RUN-PASSWORD.txt")
            with open(p, "w") as f:
                f.write("Phone Companion dashboard admin password (first run):\n" + pw +
                        "\nNote it down, then DELETE this file.\n")
            print("=" * 60)
            print("FIRST-RUN ADMIN PASSWORD:", pw)
            print("Also written to FIRST-RUN-PASSWORD.txt — delete it after noting.")
            print("=" * 60)

def meta(k):
    with LOCK, db() as c:
        r = c.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return r["v"] if r else None

def check_password(pw):
    stored = meta("admin_hash") or ""
    if ":" not in stored: return False
    salt, h = stored.split(":", 1)
    calc = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000).hex()
    return hmac.compare_digest(calc, h)

def make_session():
    exp = str(now() + 7 * 24 * 3600)
    sig = hmac.new(meta("secret").encode(), exp.encode(), hashlib.sha256).hexdigest()
    return exp + "." + sig

def valid_session(val):
    if not val or "." not in val: return False
    exp, sig = val.rsplit(".", 1)
    if not exp.isdigit() or int(exp) < now(): return False
    calc = hmac.new(meta("secret").encode(), exp.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(calc, sig)

def auth_device(c, args):
    did, token = args.get("deviceId"), args.get("token") or ""
    if not isinstance(did, int) or len(str(token)) < 10: return None
    r = c.execute("SELECT * FROM devices WHERE id=?", (did,)).fetchone()
    if not r or not hmac.compare_digest(r["token_hash"], sha(str(token))): return None
    return r

def touch(c, did):
    c.execute("UPDATE devices SET last_seen=? WHERE id=?", (now(), did))

# ---------------- companion actions ----------------
def act_pairdevice(args, ip):
    ts = [t for t in PAIR_ATTEMPTS.get(ip, []) if now() - t < 600]
    if len(ts) >= 10:
        return 429, {"error": "Too many pairing attempts. Try again later."}
    ts.append(now()); PAIR_ATTEMPTS[ip] = ts
    code = str(args.get("code") or "")
    name = str(args.get("deviceName") or "")[:80]
    model = str(args.get("model") or "")[:80]
    if len(code) != 6 or not name or not model:
        return 400, {"error": "Invalid pairing request."}
    with LOCK, db() as c:
        r = c.execute("SELECT * FROM pairing_codes WHERE code_hash=? AND used_at IS NULL AND expires_at>?",
                      (sha(code), now())).fetchone()
        if not r:
            return 401, {"error": "Pairing code invalid or expired."}
        c.execute("UPDATE pairing_codes SET used_at=? WHERE id=?", (now(), r["id"]))
        token = secrets.token_hex(24)  # 48 hex chars
        cur = c.execute("""INSERT INTO devices(name,model,android_version,app_version,token_hash,last_seen,created_at)
                           VALUES(?,?,?,?,?,?,?)""",
                        (name, model, str(args.get("androidVersion") or "")[:40],
                         str(args.get("appVersion") or "")[:40], sha(token), now(), now()))
        return 200, {"deviceId": cur.lastrowid, "deviceToken": token}

def act_reportstatus(args):
    with LOCK, db() as c:
        d = auth_device(c, args)
        if not d: return 401, {"error": "Device token mismatch."}
        perms = args.get("permissions") if isinstance(args.get("permissions"), dict) else {}
        clean = {k: (v if v in ("granted","denied","unknown") else "unknown")
                 for k, v in list(perms.items())[:20]}
        def num(k, cast):
            try: return cast(args[k]) if args.get(k) is not None else None
            except Exception: return None
        c.execute("""UPDATE devices SET battery=COALESCE(?,battery), charging=COALESCE(?,charging),
          storage_used=COALESCE(?,storage_used), storage_total=COALESCE(?,storage_total),
          network=COALESCE(?,network), android_version=COALESCE(NULLIF(?,'') ,android_version),
          app_version=COALESCE(NULLIF(?,'') ,app_version), permissions=?, last_seen=? WHERE id=?""",
          (num("batteryPercent", int), (1 if args["charging"] else 0) if isinstance(args.get("charging"), bool) else None,
           num("storageUsedGb", float), num("storageTotalGb", float),
           str(args["network"])[:60] if args.get("network") else None,
           str(args.get("androidVersion") or "")[:40], str(args.get("appVersion") or "")[:40],
           json.dumps(clean), now(), d["id"]))
        return 200, {"ok": True}

def act_reportitems(args):
    kind = args.get("kind"); items = args.get("items")
    if kind not in KINDS or not isinstance(items, list) or not (1 <= len(items) <= 200):
        return 400, {"error": "Invalid items."}
    with LOCK, db() as c:
        d = auth_device(c, args)
        if not d: return 401, {"error": "Device token mismatch."}
        ins = skip = 0
        for it in items:
            if not isinstance(it, dict) or not str(it.get("title") or "").strip():
                skip += 1; continue
            ext = str(it["externalId"])[:200] if it.get("externalId") else None
            cur = c.execute("""INSERT OR IGNORE INTO items(device_id,kind,external_id,title,subtitle,body,mime_type,size_bytes,item_at,created_at)
                               VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (d["id"], kind, ext, str(it["title"])[:300], str(it.get("subtitle") or "")[:300],
                 str(it.get("body") or "")[:4000], str(it.get("mimeType") or "")[:120],
                 it.get("sizeBytes") if isinstance(it.get("sizeBytes"), int) else None,
                 str(it.get("itemAt") or "")[:40], now()))
            if cur.rowcount: ins += 1
            else: skip += 1
        touch(c, d["id"])
        return 200, {"inserted": ins, "skipped": skip}

def act_reportlocation(args):
    try:
        lat, lon = float(args["latitude"]), float(args["longitude"])
        acc = float(args["accuracyM"]) if args.get("accuracyM") is not None else None
    except Exception:
        return 400, {"error": "Invalid location."}
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return 400, {"error": "Invalid location."}
    with LOCK, db() as c:
        d = auth_device(c, args)
        if not d: return 401, {"error": "Device token mismatch."}
        c.execute("UPDATE devices SET lat=?,lon=?,accuracy=?,loc_at=?,last_seen=? WHERE id=?",
                  (lat, lon, acc, now(), now(), d["id"]))
        return 200, {"ok": True}

def decode_b64(s, max_bytes):
    if not isinstance(s, str) or len(s) > (max_bytes * 4 // 3 + 1024):
        raise ValueError("too large")
    raw = base64.b64decode(s, validate=True)
    if len(raw) > max_bytes: raise ValueError("too large")
    return raw

def act_reportscreenframe(args):
    mime = args.get("mimeType")
    if mime not in ("image/jpeg", "image/png"):
        return 400, {"error": "Invalid image type."}
    try: raw = decode_b64(args.get("imageBase64"), 6 * 1024 * 1024)
    except Exception: return 400, {"error": "Invalid image data."}
    if len(raw) < 100: return 400, {"error": "Invalid image data."}
    with LOCK, db() as c:
        d = auth_device(c, args)
        if not d: return 401, {"error": "Device token mismatch."}
        ext = "jpg" if mime == "image/jpeg" else "png"
        for old in ("jpg", "png"):
            p = os.path.join(DATA_DIR, f"screen-{d['id']}.{old}")
            if old != ext and os.path.exists(p): os.remove(p)
        with open(os.path.join(DATA_DIR, f"screen-{d['id']}.{ext}"), "wb") as f: f.write(raw)
        touch(c, d["id"])
        return 200, {"ok": True}

def act_uploadphonefile(args):
    name = os.path.basename(str(args.get("name") or ""))[:300]
    mime = str(args.get("mimeType") or "")[:120]
    if not name or not mime: return 400, {"error": "Invalid file."}
    try: raw = decode_b64(args.get("dataBase64"), 15 * 1024 * 1024)
    except Exception: return 400, {"error": "Invalid or too-large file (max 15MB)."}
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", name) or "file"
    with LOCK, db() as c:
        d = auth_device(c, args)
        if not d: return 401, {"error": "Device token mismatch."}
        stored = f"{now()}-{secrets.token_hex(4)}-{safe}"
        with open(os.path.join(FILES_DIR, stored), "wb") as f: f.write(raw)
        cur = c.execute("""INSERT INTO uploads(device_id,name,mime_type,path,size_bytes,external_id,created_at)
                           VALUES(?,?,?,?,?,?,?)""",
                        (d["id"], name, mime, stored, len(raw),
                         str(args.get("externalId") or "")[:200] or None, now()))
        touch(c, d["id"])
        return 200, {"id": cur.lastrowid}

def act_pollcommands(args):
    with LOCK, db() as c:
        d = auth_device(c, args)
        if not d: return 401, {"error": "Device token mismatch."}
        rows = c.execute("""SELECT * FROM commands WHERE device_id=? AND status='pending'
                            ORDER BY id LIMIT 20""", (d["id"],)).fetchall()
        out = []
        for r in rows:
            c.execute("UPDATE commands SET status='sent',updated_at=? WHERE id=?", (now(), r["id"]))
            out.append({"id": r["id"], "type": r["type"], "note": r["note"] or "",
                        "createdAt": r["created_at"]})
        touch(c, d["id"])
        return 200, {"commands": out}

def act_ackcommand(args):
    if args.get("status") not in ("done", "failed") or not isinstance(args.get("commandId"), int):
        return 400, {"error": "Invalid ack."}
    with LOCK, db() as c:
        d = auth_device(c, args)
        if not d: return 401, {"error": "Device token mismatch."}
        c.execute("UPDATE commands SET status=?,note=?,updated_at=? WHERE id=? AND device_id=?",
                  (args["status"], str(args.get("note") or "")[:300], now(),
                   args["commandId"], d["id"]))
        touch(c, d["id"])
        return 200, {"ok": True}

ACTIONS = {"pairdevice": lambda a, ip: act_pairdevice(a, ip),
           "reportstatus": lambda a, ip: act_reportstatus(a),
           "reportitems": lambda a, ip: act_reportitems(a),
           "reportlocation": lambda a, ip: act_reportlocation(a),
           "reportscreenframe": lambda a, ip: act_reportscreenframe(a),
           "uploadphonefile": lambda a, ip: act_uploadphonefile(a),
           "pollcommands": lambda a, ip: act_pollcommands(a),
           "ackcommand": lambda a, ip: act_ackcommand(a)}

# ---------------- dashboard ----------------
LOGIN_HTML = """<!doctype html><html lang="bn"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Phone Dashboard — লগইন</title>
<style>body{font-family:system-ui;background:#0f172a;color:#e2e8f0;display:grid;place-items:center;min-height:100vh;margin:0}
.card{background:#1e293b;padding:28px;border-radius:14px;width:min(340px,90vw)}input,button{width:100%;padding:12px;margin-top:12px;border-radius:8px;border:1px solid #475569;box-sizing:border-box}
button{background:#2563eb;color:#fff;border:0;font-weight:600}.err{color:#f87171}</style>
<div class="card"><h2>📱 Phone Dashboard</h2><p>Admin password দিয়ে লগইন করো</p>
<form method="post" action="/login"><input type="password" name="password" placeholder="Password" required autofocus>
<button>লগইন</button></form><p class="err">__ERR__</p></div></html>"""

DASH_HTML = r"""<!doctype html><html lang="bn"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Phone Dashboard</title>
<style>body{font-family:system-ui;background:#0f172a;color:#e2e8f0;margin:0;padding:16px}
h1{font-size:20px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
.card{background:#1e293b;border-radius:12px;padding:14px;margin:10px 0}.big{font-size:24px;font-weight:700}
button{background:#2563eb;color:#fff;border:0;padding:9px 13px;border-radius:8px;margin:3px;cursor:pointer}
button.red{background:#dc2626}button.grey{background:#475569}
table{width:100%;border-collapse:collapse;font-size:14px}td,th{padding:6px;border-bottom:1px solid #334155;text-align:left;vertical-align:top}
.tabs button{background:#334155}.tabs button.on{background:#2563eb}.muted{color:#94a3b8}
img.screen{max-width:100%;border-radius:10px}a{color:#60a5fa}.code{font-size:36px;letter-spacing:8px;font-weight:800}
</style>
<h1>📱 Phone Dashboard <span class="muted" id="online"></span>
<a href="/logout" style="float:right;font-size:14px">লগআউট</a></h1>
<div id="empty" class="card" style="display:none"><h3>এখনো কোনো ফোন pair হয়নি</h3>
<p>নিচের সেটআপ অংশ থেকে pairing code বানিয়ে ফোনের companion app-এ দাও।</p></div>
<div class="grid" id="stats"></div>
<div class="card"><h3>অবস্থান (Location)</h3><div id="loc" class="muted">তথ্য নেই</div></div>
<div class="card"><h3>Permission অবস্থা</h3><div id="perms" class="muted">তথ্য নেই</div></div>
<div class="card"><h3>লাইভ স্ক্রিন</h3><div id="screenbox"><span class="muted">কোনো frame আসেনি — ফোনে consent দিয়ে screen capture চালু করলে এখানে দেখা যাবে।</span></div></div>
<div class="card"><h3>Command পাঠাও</h3><div id="cmds"></div>
<h4>Command history</h4><div id="cmdhist" class="muted">নেই</div></div>
<div class="card"><div class="tabs" id="tabs"></div><div id="items"></div></div>
<div class="card"><h3>সেটআপ ও Pairing</h3>
<p>Companion app-এ Server URL দাও: <b id="srv"></b> (একই Wi-Fi হলে PC-র IP ব্যবহার করো)</p>
<button onclick="mkcode()">Pairing code বানাও</button>
<div id="codebox"></div>
<hr><button class="grey" onclick="clearKind()">Synced data মুছো (সব)</button>
<button class="red" onclick="revoke()">ফোন unpair করো</button></div>
<script>
let DATA=null, TAB='notification';
const TABS=[['notification','Notification'],['file','File/ছবি'],['sms','SMS'],['call','Call'],['contact','Contacts'],['event','Calendar'],['uploads','Download']];
const CMDS=[['ring','🔔 ফোন বাজাও'],['lock','🔒 লক'],['screenshot','📸 Screenshot'],['locate','📍 Location'],
['start_screen','▶️ Live screen'],['stop_screen','⏹️ Screen বন্ধ'],['sync_notifications','Notification sync'],
['sync_files','File sync'],['sync_messages','SMS/Call sync'],['sync_contacts','Contacts sync']];
document.getElementById('srv').textContent=location.origin;
document.getElementById('cmds').innerHTML=CMDS.map(c=>`<button onclick="cmd('${c[0]}')">${c[1]}</button>`).join('');
document.getElementById('tabs').innerHTML=TABS.map(t=>`<button data-t="${t[0]}" onclick="TAB='${t[0]}';render()">${t[1]}</button>`).join('');
const esc=s=>String(s??'').replace(/[&<>"]/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[m]));
const fmt=t=>t?new Date(t*1000).toLocaleString():'—';
async function cmd(t){await fetch('/api/command',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:t})});load();}
async function mkcode(){let r=await(await fetch('/api/pairing-code',{method:'POST'})).json();
 document.getElementById('codebox').innerHTML=`<p>Companion app-এ এই code-টা দাও (১০ মিনিট valid):</p><div class="code">${esc(r.code)}</div>`;}
async function clearKind(){if(confirm('সব synced data মুছবে? ফোনের data মুছবে না।'))
 await fetch('/api/clear',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind:'all'})});load();}
async function revoke(){if(confirm('ফোন unpair হবে, token বাতিল হবে। নিশ্চিত?'))
 await fetch('/api/revoke',{method:'POST'});load();}
async function load(){DATA=await(await fetch('/api/dashboard')).json();render();}
function render(){let d=DATA.device;
 document.querySelectorAll('#tabs button').forEach(b=>b.className=b.dataset.t==TAB?'on':'');
 document.getElementById('empty').style.display=d?'none':'block';
 document.getElementById('online').textContent=d?(d.online?'● Online':'○ Offline — শেষ দেখা '+fmt(d.last_seen)):'';
 let st=d?[['ডিভাইস',esc(d.name)+' ('+esc(d.model)+')'],['Battery',(d.battery??'—')+'%'+(d.charging?' ⚡':'')],
 ['Storage',(d.storage_used??'—')+' / '+(d.storage_total??'—')+' GB'],['Network',esc(d.network||'—')],
 ['Android',esc(d.android_version||'—')],['শেষ sync',fmt(d.last_seen)]]:[];
 document.getElementById('stats').innerHTML=st.map(s=>`<div class="card"><div class="muted">${s[0]}</div><div class="big">${s[1]}</div></div>`).join('');
 document.getElementById('loc').innerHTML=d&&d.lat!=null?
  `${d.lat}, ${d.lon} (±${d.accuracy??'?'}m, ${fmt(d.loc_at)}) — <a target="_blank" href="https://www.google.com/maps?q=${d.lat},${d.lon}">Map-এ দেখো</a>`:'তথ্য নেই';
 document.getElementById('perms').innerHTML=d?Object.entries(d.permissions||{}).map(([k,v])=>
  `${esc(k)}: <b>${v=='granted'?'✅ দেওয়া আছে':v=='denied'?'❌ দেওয়া নেই':'❔ জানা নেই'}</b>`).join(' &nbsp; ')||'তথ্য নেই':'তথ্য নেই';
 if(DATA.has_screen)document.getElementById('screenbox').innerHTML=`<img class="screen" src="/api/screen?t=${Date.now()}">`;
 document.getElementById('cmdhist').innerHTML=DATA.commands.length?
  '<table>'+DATA.commands.map(c=>`<tr><td>${esc(c.type)}</td><td>${esc(c.status)}</td><td>${esc(c.note||'')}</td><td>${fmt(c.created_at)}</td></tr>`).join('')+'</table>':'নেই';
 let rows=TAB=='uploads'?DATA.uploads:(DATA.items[TAB]||[]);
 document.getElementById('items').innerHTML=rows.length?'<table><tr><th>শিরোনাম</th><th>বিবরণ</th><th>সময়</th></tr>'+
  rows.map(r=>TAB=='uploads'
   ?`<tr><td><a href="/api/file/${r.id}">${esc(r.name)}</a></td><td>${esc(r.mime_type)} · ${r.size_bytes} bytes</td><td>${fmt(r.created_at)}</td></tr>`
   :`<tr><td>${esc(r.title)}<div class="muted">${esc(r.subtitle||'')}</div></td><td>${esc(r.body||'')}</td><td>${esc(r.item_at||fmt(r.created_at))}</td></tr>`).join('')+'</table>'
  :'<p class="muted">কোনো তথ্য আসেনি — ফোন pair করে permission দিলে এখানে আসবে।</p>';
}
load();setInterval(load,10000);
</script></html>"""

def dashboard_data():
    with LOCK, db() as c:
        d = c.execute("SELECT * FROM devices ORDER BY id DESC LIMIT 1").fetchone()
        dev = None
        if d:
            dev = {k: d[k] for k in ("id","name","model","android_version","app_version","battery",
                   "charging","storage_used","storage_total","network","lat","lon","accuracy",
                   "loc_at","last_seen")}
            dev["permissions"] = json.loads(d["permissions"] or "{}")
            dev["online"] = bool(d["last_seen"] and now() - d["last_seen"] < 180)
        items = {}
        for kind in KINDS:
            rows = c.execute("""SELECT title,subtitle,body,mime_type,size_bytes,item_at,created_at
                                FROM items WHERE kind=? ORDER BY id DESC LIMIT 200""", (kind,)).fetchall()
            items[kind] = [dict(r) for r in rows]
        uploads = [dict(r) for r in c.execute(
            "SELECT id,name,mime_type,size_bytes,created_at FROM uploads ORDER BY id DESC LIMIT 200")]
        commands = [dict(r) for r in c.execute(
            "SELECT id,type,status,note,created_at FROM commands ORDER BY id DESC LIMIT 50")]
        has_screen = bool(dev) and any(os.path.exists(os.path.join(DATA_DIR, f"screen-{dev['id']}.{e}"))
                                       for e in ("jpg", "png"))
        return {"device": dev, "items": items, "uploads": uploads,
                "commands": commands, "has_screen": has_screen}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send_body(self, code, body, ctype="application/json", extra=None):
        if isinstance(body, (dict, list)): body = json.dumps(body).encode()
        elif isinstance(body, str): body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)
    def is_admin(self):
        cookie = SimpleCookie(self.headers.get("Cookie") or "")
        return "session" in cookie and valid_session(cookie["session"].value)
    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 25 * 1024 * 1024: raise ValueError("too large")
        return json.loads(self.rfile.read(n) or b"{}")
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/logout":
            return self.send_body(302, b"", "text/html",
                {"Location": "/", "Set-Cookie": "session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"})
        if path == "/":
            return self.send_body(200, DASH_HTML if self.is_admin()
                                  else LOGIN_HTML.replace("__ERR__", ""), "text/html; charset=utf-8")
        if not self.is_admin():
            return self.send_body(401, {"error": "Login required."})
        if path == "/api/dashboard":
            return self.send_body(200, dashboard_data())
        if path == "/api/screen":
            data = dashboard_data()
            if not data["device"]: return self.send_body(404, {"error": "No device."})
            for ext, mime in (("jpg", "image/jpeg"), ("png", "image/png")):
                p = os.path.join(DATA_DIR, f"screen-{data['device']['id']}.{ext}")
                if os.path.exists(p):
                    with open(p, "rb") as f: return self.send_body(200, f.read(), mime)
            return self.send_body(404, {"error": "No frame."})
        m = re.match(r"^/api/file/(\d+)$", path)
        if m:
            with LOCK, db() as c:
                r = c.execute("SELECT * FROM uploads WHERE id=?", (int(m.group(1)),)).fetchone()
            if not r: return self.send_body(404, {"error": "Not found."})
            p = os.path.join(FILES_DIR, os.path.basename(r["path"]))
            if not os.path.exists(p): return self.send_body(404, {"error": "Not found."})
            with open(p, "rb") as f: raw = f.read()
            return self.send_body(200, raw, r["mime_type"] or "application/octet-stream",
                {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(r['name'])}"})
        return self.send_body(404, {"error": "Not found."})
    def do_POST(self):
        path = urlparse(self.path).path
        try:
            if path == "/login":
                n = int(self.headers.get("Content-Length") or 0)
                form = parse_qs(self.rfile.read(n).decode())
                if check_password((form.get("password") or [""])[0]):
                    return self.send_body(302, b"", "text/html", {"Location": "/",
                        "Set-Cookie": f"session={make_session()}; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800"})
                return self.send_body(401, LOGIN_HTML.replace("__ERR__", "ভুল password"), "text/html; charset=utf-8")
            if path == "/actions":
                body = self.read_json()
                action = ALIASES.get(body.get("action"), body.get("action"))
                args = body.get("args") if isinstance(body.get("args"), dict) else {}
                if action not in ACTIONS:
                    return self.send_body(400, {"error": "Unknown action."})
                code, out = ACTIONS[action](args, self.client_address[0])
                return self.send_body(code, out)
            if not self.is_admin():
                return self.send_body(401, {"error": "Login required."})
            if path == "/api/pairing-code":
                code = f"{secrets.randbelow(1000000):06d}"
                with LOCK, db() as c:
                    c.execute("INSERT INTO pairing_codes(code_hash,expires_at) VALUES(?,?)",
                              (sha(code), now() + 600))
                return self.send_body(200, {"code": code, "expiresInSeconds": 600})
            if path == "/api/command":
                body = self.read_json()
                if body.get("type") not in COMMANDS:
                    return self.send_body(400, {"error": "Unknown command."})
                with LOCK, db() as c:
                    d = c.execute("SELECT id FROM devices ORDER BY id DESC LIMIT 1").fetchone()
                    if not d: return self.send_body(400, {"error": "No paired phone."})
                    cur = c.execute("INSERT INTO commands(device_id,type,created_at,updated_at) VALUES(?,?,?,?)",
                                    (d["id"], body["type"], now(), now()))
                return self.send_body(200, {"id": cur.lastrowid, "ok": True})
            if path == "/api/clear":
                body = self.read_json(); kind = body.get("kind")
                with LOCK, db() as c:
                    if kind == "all": c.execute("DELETE FROM items")
                    elif kind in KINDS: c.execute("DELETE FROM items WHERE kind=?", (kind,))
                    else: return self.send_body(400, {"error": "Unknown kind."})
                return self.send_body(200, {"ok": True})
            if path == "/api/revoke":
                with LOCK, db() as c:
                    d = c.execute("SELECT id FROM devices ORDER BY id DESC LIMIT 1").fetchone()
                    if d:
                        for tbl in ("items", "commands", "uploads"):
                            c.execute(f"DELETE FROM {tbl} WHERE device_id=?", (d["id"],))
                        c.execute("DELETE FROM devices WHERE id=?", (d["id"],))
                        for ext in ("jpg", "png"):
                            p = os.path.join(DATA_DIR, f"screen-{d['id']}.{ext}")
                            if os.path.exists(p): os.remove(p)
                return self.send_body(200, {"ok": True})
            return self.send_body(404, {"error": "Not found."})
        except Exception as e:
            return self.send_body(400, {"error": "Bad request."})

if __name__ == "__main__":
    init_db()
    print(f"Phone Companion Server: http://{HOST}:{PORT}  (dashboard at /)")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
