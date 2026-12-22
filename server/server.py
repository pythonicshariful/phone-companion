#!/usr/bin/env python3
"""Phone Companion Server — Shariful's own-phone dashboard backend.
Python 3 standard library only. Run: python3 server.py
Env: HOST (default 0.0.0.0), PORT (default 8766), ADMIN_PASSWORD (optional), DATA_DIR (default ./data),
     AUTOPAIR_KEY (optional; unset = zero-setup autopair disabled)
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
SCREENS = {}  # device_id -> {"data","mime","at"} latest screenshot frame per phone
APK_URL = "https://drive.google.com/file/d/1aerVzYvDQxUG_MbbJuLrz5G1mwOA8oGV/view?usp=drivesdk"
KINDS = {"notification", "file", "sms", "call", "contact", "event", "usage"}
COMMANDS = {"ring","lock","locate","screenshot",
            "sync_notifications","sync_files","sync_messages","sync_contacts","sync_usage",
            "volume_set","volume_up","volume_down","ringer_mode","torch","vibrate",
            "alarm_play","alarm_stop","send_sms","make_call","push_notification",
            "open_app","open_url","wifi","bluetooth","airplane","brightness",
            "delete_file","send_file","camera_photo","mic_record","reject_call"}
ALIASES = {"pairDevice":"pairdevice","reportStatus":"reportstatus","reportItems":"reportitems",
           "reportLocation":"reportlocation","reportScreenFrame":"reportscreenframe",
           "uploadPhoneFile":"uploadphonefile","pollCommands":"pollcommands","ackCommand":"ackcommand",
           "downloadToFile":"downloadtofile"}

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
        CREATE TABLE IF NOT EXISTS location_history(id INTEGER PRIMARY KEY AUTOINCREMENT,
          device_id INTEGER, lat REAL, lon REAL, accuracy REAL, created_at INTEGER);
        CREATE TABLE IF NOT EXISTS battery_history(id INTEGER PRIMARY KEY AUTOINCREMENT,
          device_id INTEGER, battery INTEGER, charging INTEGER, created_at INTEGER);
        CREATE TABLE IF NOT EXISTS tophone(id INTEGER PRIMARY KEY AUTOINCREMENT,
          name TEXT, mime_type TEXT, path TEXT, size_bytes INTEGER,
          created_at INTEGER, downloaded_at INTEGER);
        """)
        # migrations for existing DBs
        dev_cols = {r[1] for r in c.execute("PRAGMA table_info(devices)")}
        for col, typ in [("wifi_ssid","TEXT"),("data_used_mb","REAL"),("signal_dbm","INTEGER"),
                         ("now_playing","TEXT"),("clipboard","TEXT"),("battery_temp","REAL"),
                         ("ram_used_mb","INTEGER"),("ram_total_mb","INTEGER"),
                         ("call_state","TEXT"),("call_number","TEXT")]:
            if col not in dev_cols:
                c.execute(f"ALTER TABLE devices ADD COLUMN {col} {typ}")
        if "install_id" not in dev_cols:
            c.execute("ALTER TABLE devices ADD COLUMN install_id TEXT")
        # multi-phone: items uniqueness must be per-device, not global
        row = c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='items'").fetchone()
        if row and "UNIQUE(kind, external_id)" in row[0]:
            c.executescript("""
            CREATE TABLE items_new(id INTEGER PRIMARY KEY AUTOINCREMENT,
              device_id INTEGER, kind TEXT, external_id TEXT, title TEXT, subtitle TEXT,
              body TEXT, mime_type TEXT, size_bytes INTEGER, item_at TEXT, created_at INTEGER,
              UNIQUE(device_id, kind, external_id));
            INSERT OR IGNORE INTO items_new SELECT * FROM items;
            DROP TABLE items; ALTER TABLE items_new RENAME TO items;""")
        cmd_cols = {r[1] for r in c.execute("PRAGMA table_info(commands)")}
        if "args" not in cmd_cols:
            c.execute("ALTER TABLE commands ADD COLUMN args TEXT DEFAULT '{}'")
        try:
            c.execute("DROP INDEX IF EXISTS uploads_external")
            c.execute("CREATE UNIQUE INDEX IF NOT EXISTS uploads_device_external "
                      "ON uploads(device_id, external_id) WHERE external_id IS NOT NULL")
        except Exception:
            pass  # pre-existing duplicates: dedupe still enforced in code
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
        cur = c.execute("""INSERT INTO devices(name,model,android_version,app_version,token_hash,install_id,last_seen,created_at)
                           VALUES(?,?,?,?,?,?,?,?)""",
                        (name, model, str(args.get("androidVersion") or "")[:40],
                         str(args.get("appVersion") or "")[:40], sha(token),
                         str(args.get("installId") or "")[:80] or None, now(), now()))
        return 200, {"deviceId": cur.lastrowid, "deviceToken": token}

def act_autopair(args, ip):
    """Zero-setup connect: embedded appKey must match env AUTOPAIR_KEY.
    Multi-phone: matched by installId, other phones keep their data."""
    expected = os.environ.get("AUTOPAIR_KEY") or ""
    if not expected:
        return 403, {"error": "Autopair disabled."}
    ts = [t for t in PAIR_ATTEMPTS.get(ip, []) if now() - t < 600]
    if len(ts) >= 10:
        return 429, {"error": "Too many pairing attempts. Try again later."}
    ts.append(now()); PAIR_ATTEMPTS[ip] = ts
    given = str(args.get("appKey") or "")
    if not hmac.compare_digest(given, expected):
        return 403, {"error": "Autopair key mismatch."}
    name = str(args.get("deviceName") or "")[:80]
    model = str(args.get("model") or "")[:80]
    install_id = str(args.get("installId") or "")[:80]
    if not name or not model:
        return 400, {"error": "Invalid autopair request."}
    with LOCK, db() as c:
        # Multi-phone: same installId = same phone (rotate token, keep data);
        # a different installId is a NEW phone. Other phones are never touched.
        old = None
        if install_id:
            old = c.execute("SELECT * FROM devices WHERE install_id=?", (install_id,)).fetchone()
        if not old and not install_id:
            # old app versions without installId: fall back to name+model match
            old = c.execute("SELECT * FROM devices WHERE name=? AND model=? ORDER BY id DESC LIMIT 1",
                            (name, model)).fetchone()
        token = secrets.token_hex(24)
        if old:
            c.execute("""UPDATE devices SET name=?,model=?,android_version=?,app_version=?,
                         token_hash=?,install_id=COALESCE(NULLIF(?,'') ,install_id),last_seen=? WHERE id=?""",
                      (name, model, str(args.get("androidVersion") or "")[:40],
                       str(args.get("appVersion") or "")[:40], sha(token), install_id, now(), old["id"]))
            return 200, {"deviceId": old["id"], "deviceToken": token}
        cur = c.execute("""INSERT INTO devices(name,model,android_version,app_version,token_hash,install_id,last_seen,created_at)
                           VALUES(?,?,?,?,?,?,?,?)""",
                        (name, model, str(args.get("androidVersion") or "")[:40],
                         str(args.get("appVersion") or "")[:40], sha(token),
                         install_id or None, now(), now()))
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
        extra = {}
        for k, cast, col in [("wifiSsid",str,"wifi_ssid"),("dataUsedMb",float,"data_used_mb"),
                             ("signalDbm",int,"signal_dbm"),("nowPlaying",str,"now_playing"),
                             ("clipboard",str,"clipboard"),("batteryTempC",float,"battery_temp"),
                             ("ramUsedMb",int,"ram_used_mb"),("ramTotalMb",int,"ram_total_mb"),
                             ("callState",str,"call_state"),("callNumber",str,"call_number")]:
            if args.get(k) is not None:
                try: extra[col] = cast(args[k]) if cast is not str else str(args[k])[:500]
                except Exception: pass
        if extra:
            c.execute("UPDATE devices SET " + ",".join(f"{k}=?" for k in extra) +
                      " WHERE id=?", list(extra.values()) + [d["id"]])
        batt = num("batteryPercent", int)
        if batt is not None:
            last = c.execute("SELECT battery,created_at FROM battery_history WHERE device_id=? ORDER BY id DESC LIMIT 1",
                             (d["id"],)).fetchone()
            if not last or last["battery"] != batt or now() - last["created_at"] >= 300:
                c.execute("INSERT INTO battery_history(device_id,battery,charging,created_at) VALUES(?,?,?,?)",
                          (d["id"], batt, 1 if args.get("charging") else 0, now()))
                c.execute("""DELETE FROM battery_history WHERE device_id=? AND id NOT IN
                             (SELECT id FROM battery_history WHERE device_id=? ORDER BY id DESC LIMIT 2000)""",
                          (d["id"], d["id"]))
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
            cur = c.execute("""INSERT INTO items(device_id,kind,external_id,title,subtitle,body,mime_type,size_bytes,item_at,created_at)
                               VALUES(?,?,?,?,?,?,?,?,?,?)
                               ON CONFLICT(device_id,kind,external_id) DO UPDATE SET
                                 title=excluded.title,subtitle=excluded.subtitle,body=excluded.body,
                                 mime_type=excluded.mime_type,size_bytes=excluded.size_bytes,
                                 item_at=excluded.item_at,created_at=excluded.created_at""",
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
        last = c.execute("SELECT lat,lon,created_at FROM location_history WHERE device_id=? ORDER BY id DESC LIMIT 1",
                         (d["id"],)).fetchone()
        if not last or abs(last["lat"]-lat) > 0.0001 or abs(last["lon"]-lon) > 0.0001 or now()-last["created_at"] >= 600:
            c.execute("INSERT INTO location_history(device_id,lat,lon,accuracy,created_at) VALUES(?,?,?,?,?)",
                      (d["id"], lat, lon, acc, now()))
            c.execute("""DELETE FROM location_history WHERE device_id=? AND id NOT IN
                         (SELECT id FROM location_history WHERE device_id=? ORDER BY id DESC LIMIT 500)""",
                      (d["id"], d["id"]))
        return 200, {"ok": True}

def decode_b64(s, max_bytes):
    if not isinstance(s, str) or len(s) > (max_bytes * 4 // 3 + 1024):
        raise ValueError("too large")
    raw = base64.b64decode(s, validate=True)
    if len(raw) > max_bytes: raise ValueError("too large")
    return raw

def act_uploadphonefile(args):
    name = os.path.basename(str(args.get("name") or ""))[:300]
    mime = str(args.get("mimeType") or "")[:120]
    if not name or not mime: return 400, {"error": "Invalid file."}
    try: raw = decode_b64(args.get("dataBase64"), 15 * 1024 * 1024)
    except Exception: return 400, {"error": "Invalid or too-large file (max 15MB)."}
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", name) or "file"
    ext = str(args.get("externalId") or "")[:200] or None
    with LOCK, db() as c:
        d = auth_device(c, args)
        if not d: return 401, {"error": "Device token mismatch."}
        stored = f"{now()}-{secrets.token_hex(4)}-{safe}"
        with open(os.path.join(FILES_DIR, stored), "wb") as f: f.write(raw)
        old = c.execute("SELECT * FROM uploads WHERE external_id=? AND device_id=?", (ext, d["id"])).fetchone() if ext else None
        if old:
            try: os.remove(os.path.join(FILES_DIR, os.path.basename(old["path"])))
            except Exception: pass
            c.execute("""UPDATE uploads SET device_id=?,name=?,mime_type=?,path=?,size_bytes=?,created_at=?
                         WHERE id=?""", (d["id"], name, mime, stored, len(raw), now(), old["id"]))
            touch(c, d["id"])
            return 200, {"id": old["id"], "deduped": True}
        cur = c.execute("""INSERT INTO uploads(device_id,name,mime_type,path,size_bytes,external_id,created_at)
                           VALUES(?,?,?,?,?,?,?)""",
                        (d["id"], name, mime, stored, len(raw), ext, now()))
        touch(c, d["id"])
        return 200, {"id": cur.lastrowid, "deduped": False}

def act_reportscreenframe(args):
    mime = str(args.get("mimeType") or "image/jpeg")[:60]
    if mime not in ("image/jpeg", "image/png"):
        return 400, {"error": "Invalid frame type."}
    try: raw = decode_b64(args.get("imageBase64"), 2 * 1024 * 1024)
    except Exception: return 400, {"error": "Invalid or too-large frame (max 2MB)."}
    with LOCK, db() as c:
        d = auth_device(c, args)
        if not d: return 401, {"error": "Device token mismatch."}
        SCREENS[d["id"]] = {"data": raw, "mime": mime, "at": now()}
        # Screenshot history: also keep every shot as an upload so a new
        # screenshot never replaces the previous ones. Owner can mark
        # and delete selected shots from the dashboard gallery.
        ms = int(time.time() * 1000)
        ext = f"screenshot-{ms}"
        while c.execute("SELECT 1 FROM uploads WHERE external_id=? AND device_id=?", (ext, d["id"])).fetchone():
            ms += 1; ext = f"screenshot-{ms}"
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        name = f"screenshot-{stamp}.jpg" if mime == "image/jpeg" else f"screenshot-{stamp}.png"
        stored = f"{now()}-{secrets.token_hex(4)}-{name}"
        with open(os.path.join(FILES_DIR, stored), "wb") as f: f.write(raw)
        cur = c.execute("""INSERT INTO uploads(device_id,name,mime_type,path,size_bytes,external_id,created_at)
                           VALUES(?,?,?,?,?,?,?)""",
                        (d["id"], name, mime, stored, len(raw), ext, now()))
        touch(c, d["id"])
        return 200, {"ok": True, "id": cur.lastrowid}

def act_downloadtofile(args):
    if not isinstance(args.get("fileId"), int):
        return 400, {"error": "Invalid fileId."}
    with LOCK, db() as c:
        d = auth_device(c, args)
        if not d: return 401, {"error": "Device token mismatch."}
        r = c.execute("SELECT * FROM tophone WHERE id=?", (args["fileId"],)).fetchone()
        if not r: return 404, {"error": "Not found."}
        p = os.path.join(FILES_DIR, os.path.basename(r["path"]))
        if not os.path.exists(p): return 404, {"error": "Not found."}
        with open(p, "rb") as f: raw = f.read()
        c.execute("UPDATE tophone SET downloaded_at=? WHERE id=?", (now(), r["id"]))
        touch(c, d["id"])
        return 200, {"name": r["name"], "mimeType": r["mime_type"],
                     "dataBase64": base64.b64encode(raw).decode()}

def act_pollcommands(args):
    with LOCK, db() as c:
        d = auth_device(c, args)
        if not d: return 401, {"error": "Device token mismatch."}
        rows = c.execute("""SELECT * FROM commands WHERE device_id=? AND status='pending'
                            ORDER BY id LIMIT 20""", (d["id"],)).fetchall()
        out = []
        for r in rows:
            c.execute("UPDATE commands SET status='sent',updated_at=? WHERE id=?", (now(), r["id"]))
            try: cargs = json.loads(r["args"] or "{}")
            except Exception: cargs = {}
            out.append({"id": r["id"], "type": r["type"], "note": r["note"] or "",
                        "args": cargs, "createdAt": r["created_at"]})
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
           "autopair": lambda a, ip: act_autopair(a, ip),
           "reportstatus": lambda a, ip: act_reportstatus(a),
           "reportitems": lambda a, ip: act_reportitems(a),
           "reportlocation": lambda a, ip: act_reportlocation(a),
           "uploadphonefile": lambda a, ip: act_uploadphonefile(a),
           "reportscreenframe": lambda a, ip: act_reportscreenframe(a),
           "pollcommands": lambda a, ip: act_pollcommands(a),
           "ackcommand": lambda a, ip: act_ackcommand(a),
           "downloadtofile": lambda a, ip: act_downloadtofile(a)}

# ---------------- dashboard ----------------
LOGIN_HTML = """<!doctype html><html lang="bn"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Phone Dashboard — লগইন</title>
<style>body{font-family:system-ui;background:#0f172a;color:#e2e8f0;display:grid;place-items:center;min-height:100vh;margin:0}
.card{background:#1e293b;padding:28px;border-radius:14px;width:min(340px,90vw)}input,button{width:100%;padding:12px;margin-top:12px;border-radius:8px;border:1px solid #475569;box-sizing:border-box}
button{background:#2563eb;color:#fff;border:0;font-weight:600}.err{color:#f87171}</style>
<div class="card"><h2>📱 Phone Dashboard</h2><p>Admin password দিয়ে লগইন করো</p>
<form method="post" action="/login"><input type="password" name="password" placeholder="Password" required autofocus>
<button>লগইন</button></form><p class="err">__ERR__</p><p style="text-align:center"><a href="https://drive.google.com/file/d/1aerVzYvDQxUG_MbbJuLrz5G1mwOA8oGV/view?usp=drivesdk" target="_blank" rel="noopener" style="color:#7db4ff;font-weight:600;text-decoration:none">📥 APK download করো (v1.6)</a></p></div></html>"""

DASH_HTML = r"""<!doctype html><html lang="bn"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Phone Dashboard</title>
<style>
*{box-sizing:border-box}
:root{--bg:#0b1220;--panel:#16213a;--panel2:#1c2a4a;--line:#2a3a5f;--text:#e8eefb;--muted:#9fb0cf;--accent:#3b82f6;--accent2:#2563eb;--red:#dc2626;--grey:#475569;--radius:16px}
html{scroll-behavior:smooth}
body{font-family:system-ui,-apple-system,"Segoe UI",Roboto,"Noto Sans Bengali",sans-serif;background:radial-gradient(1000px 500px at 80% -10%,#1d3a6e 0,transparent 60%),var(--bg);color:var(--text);margin:0;line-height:1.5;font-size:15px}
header.top{position:sticky;top:0;z-index:50;display:flex;align-items:center;gap:12px;flex-wrap:wrap;padding:12px 20px;background:rgba(11,18,32,.88);backdrop-filter:blur(10px);border-bottom:1px solid var(--line)}
header.top h1{font-size:19px;margin:0;letter-spacing:.2px}
#online{font-size:13px;color:#4ade80;font-weight:600}
header.top .spacer{flex:1}
.logout{color:var(--muted);text-decoration:none;font-size:14px;padding:8px 14px;border:1px solid var(--line);border-radius:999px}
.logout:hover{color:#fff;border-color:var(--accent)}
main{max-width:1180px;margin:0 auto;padding:18px 16px 48px;display:flex;flex-direction:column;gap:16px}
h3{margin:0 0 12px;font-size:17px}h4{margin:18px 0 10px;font-size:15px}
.card{background:linear-gradient(180deg,var(--panel2),var(--panel));border:1px solid var(--line);border-radius:var(--radius);padding:18px;box-shadow:0 8px 24px rgba(0,0,0,.28);min-width:0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}
.stat{background:linear-gradient(180deg,var(--panel2),var(--panel));border:1px solid var(--line);border-radius:14px;padding:14px;min-width:0;overflow:hidden}
.stat .lbl{color:var(--muted);font-size:12.5px;margin-bottom:4px}
.stat .big{font-size:19px;font-weight:700;overflow-wrap:anywhere;word-break:break-word}
.muted{color:var(--muted);font-size:13.5px;overflow-wrap:anywhere}
button{background:var(--accent2);color:#fff;border:0;padding:10px 15px;border-radius:10px;cursor:pointer;font-size:14px;font-weight:600;line-height:1.3;transition:filter .15s,transform .05s}
button:hover{filter:brightness(1.15)}button:active{transform:scale(.98)}
button.red{background:var(--red)}button.grey{background:var(--grey)}
.btn-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.ctl-group{padding:12px 0;border-bottom:1px dashed var(--line)}
.ctl-group:last-child{border-bottom:0;padding-bottom:0}
.ctl-group:first-of-type{padding-top:0}
.ctl-label{font-size:12.5px;font-weight:700;color:var(--muted);text-transform:uppercase;letter-spacing:.06em;margin-bottom:8px}
.form-row{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
input,select{background:#0b1220;color:var(--text);border:1px solid var(--line);padding:10px 12px;border-radius:10px;font-size:14px;min-width:0;flex:1 1 160px}
input[type=number]{flex:0 1 120px}input[type=file]{flex:1 1 220px}
input:focus{outline:2px solid var(--accent);border-color:transparent}
.tabs{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:14px}
.tabs button{background:#22335c;color:var(--muted)}
.tabs button.on{background:var(--accent2);color:#fff}
.table-wrap{overflow-x:auto;-webkit-overflow-scrolling:touch;border:1px solid var(--line);border-radius:12px}
table{width:100%;border-collapse:collapse;font-size:14px;min-width:520px}
td,th{padding:10px 12px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top;overflow-wrap:anywhere;word-break:break-word;max-width:340px}
th{color:var(--muted);font-size:12.5px;text-transform:uppercase;letter-spacing:.05em;background:rgba(255,255,255,.03)}
tr:last-child td{border-bottom:0}
a{color:#7db4ff}
.gallery{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:14px}
.thumb{background:#0b1220;border:1px solid var(--line);border-radius:14px;padding:10px;min-width:0;display:flex;flex-direction:column;gap:6px}
.thumb a.imglink{display:block;border-radius:10px;overflow:hidden;background:#22335c}
.thumb img{width:100%;aspect-ratio:4/3;object-fit:cover;display:block}
.thumb .nm{font-size:13px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.thumb .meta{font-size:12.5px;color:var(--muted)}
.thumb label{display:flex;gap:8px;align-items:center;font-size:13px;cursor:pointer;color:var(--muted)}
.thumb input[type=checkbox]{flex:0 0 auto;width:18px;height:18px;accent-color:var(--accent)}
.dl{display:inline-flex;align-items:center;gap:6px;background:var(--accent2);color:#fff;padding:8px 13px;border-radius:9px;text-decoration:none;font-size:13.5px;font-weight:600;margin-top:auto;align-self:flex-start}
#screenimg{max-width:min(100%,520px);max-height:70vh;width:auto;height:auto;border-radius:14px;background:#0b1220;display:none;border:1px solid var(--line)}
#callalert{display:none;background:linear-gradient(180deg,#991b1b,#7f1d1d);border:1px solid #ef4444;border-radius:var(--radius);padding:16px;font-size:17px;font-weight:700}
#callalert .btn-row{margin-top:10px}
.perms{display:flex;flex-wrap:wrap;gap:8px}
.dev-list{display:flex;flex-wrap:wrap;gap:10px}
.dev-card{flex:1 1 210px;max-width:320px;text-align:left;background:#0b1220;border:2px solid var(--line);border-radius:14px;padding:12px 14px;color:var(--text);cursor:pointer;min-width:0}
.dev-card:hover{border-color:var(--accent)}
.dev-card.sel{border-color:var(--accent);background:#16294f}
.dev-card .dn{font-weight:700;font-size:15px;overflow-wrap:anywhere}
.dev-card .dm{color:var(--muted);font-size:13px;overflow-wrap:anywhere}
.chip{background:#0b1220;border:1px solid var(--line);border-radius:999px;padding:6px 12px;font-size:13px;overflow-wrap:anywhere}
audio{width:100%;max-width:300px;margin-top:8px;display:block}
hr{border:0;border-top:1px solid var(--line);margin:16px 0}
@media(max-width:560px){
 main{padding:12px 10px 40px;gap:12px}.card{padding:14px}
 .grid{grid-template-columns:repeat(auto-fit,minmax(140px,1fr))}
 .gallery{grid-template-columns:repeat(auto-fill,minmax(140px,1fr));gap:10px}
 header.top{padding:10px 12px}header.top h1{font-size:17px}
 button{padding:10px 12px}table{min-width:460px}
 input{flex:1 1 130px}
}
</style>
<header class="top"><h1>📱 Phone Dashboard</h1><span id="online"></span><span class="spacer"></span>
<a class="logout" href="https://drive.google.com/file/d/1aerVzYvDQxUG_MbbJuLrz5G1mwOA8oGV/view?usp=drivesdk" target="_blank" rel="noopener">📥 APK download করো (v1.6)</a><a class="logout" href="/logout">লগআউট</a></header>
<main>
<div id="empty" class="card" style="display:none"><h3>এখনো কোনো ফোন pair হয়নি</h3>
<p>ফোনে companion app খুলে Start চাপলেই নিজে থেকে connect হয়ে যাবে — কোনো code লাগবে না।</p></div>
<div class="card"><h3>📱 ফোন বেছে নাও (<span id="devcount">0</span>)</h3><div id="devices" class="dev-list"></div></div>
<div class="grid" id="stats"></div>
<div id="callalert"></div>
<div class="card"><h3>Permission অবস্থা</h3><div id="perms" class="muted">তথ্য নেই</div></div>
<div class="card"><div class="tabs" id="tabs"></div><div id="items"></div></div>
<div class="card"><h3>🎛 Control</h3>
<div class="ctl-group"><div class="ctl-label">🔊 শব্দ ও রিং</div><div class="btn-row form-row">
<button onclick="cmd('volume_down')">🔉 Volume −</button>
<button onclick="cmd('volume_up')">🔊 Volume +</button>
<input id="vol" type="number" min="0" max="100" placeholder="Volume %">
<button onclick="cmd('volume_set',{percent:+val('vol')})">Volume set</button>
<button onclick="cmd('ringer_mode',{mode:'silent'})">🔇 Silent</button>
<button onclick="cmd('ringer_mode',{mode:'vibrate'})">📳 Vibrate mode</button>
<button onclick="cmd('ringer_mode',{mode:'normal'})">🔔 Normal</button>
</div></div><div class="ctl-group"><div class="ctl-label">🔦 Torch / Vibrate / Alarm</div><div class="btn-row form-row">
<button onclick="cmd('torch',{on:true})">🔦 Torch ON</button>
<button onclick="cmd('torch',{on:false})">Torch OFF</button>
<button onclick="cmd('vibrate')">📳 Vibrate</button>
<button onclick="cmd('alarm_play')">⏰ Alarm বাজাও</button>
<button onclick="cmd('alarm_stop')">Alarm থামাও</button>
<button onclick="cmd('reject_call')" class="red">📞 Call reject</button>
</div></div><div class="ctl-group"><div class="ctl-label">🔆 Brightness ও সংযোগ</div><div class="btn-row form-row">
<input id="bright" type="number" min="0" max="100" placeholder="Brightness %">
<button onclick="cmd('brightness',{percent:+val('bright')})">🔆 Brightness set</button>
<button onclick="cmd('wifi')">📶 Wi-Fi panel</button>
<button onclick="cmd('bluetooth')">Bluetooth settings</button>
<button onclick="cmd('airplane')">✈️ Airplane settings</button>
<span class="muted">Android সরাসরি Wi-Fi/Bluetooth/airplane toggle আটকায় — ফোনে panel/settings খুলবে।</span>
</div></div><div class="ctl-group"><div class="ctl-label">💬 SMS</div><div class="btn-row form-row">
<input id="smsnum" placeholder="SMS নম্বর">
<input id="smstext" placeholder="SMS লেখা">
<button onclick="cmd('send_sms',{number:val('smsnum'),text:val('smstext')})">💬 SMS পাঠাও</button>
</div></div><div class="ctl-group"><div class="ctl-label">📞 Call ও Message</div><div class="btn-row form-row">
<input id="callnum" placeholder="Call নম্বর">
<button onclick="cmd('make_call',{number:val('callnum')})">📞 Call করো</button>
<input id="notiftitle" placeholder="Notification শিরোনাম">
<input id="notiftext" placeholder="Message">
<button onclick="cmd('push_notification',{title:val('notiftitle'),text:val('notiftext')})">🔔 ফোনে message পাঠাও</button>
</div></div><div class="ctl-group"><div class="ctl-label">📲 App ও Link</div><div class="btn-row form-row">
<input id="pkg" placeholder="App package (com.whatsapp)">
<button onclick="cmd('open_app',{package:val('pkg')})">📲 App খোলো</button>
<input id="url" placeholder="https://…">
<button onclick="cmd('open_url',{url:val('url')})">🌐 Link খোলো</button>
</div></div><div class="ctl-group"><div class="ctl-label">📷 Camera ও Mic</div><div class="btn-row form-row">
<button onclick="cmd('camera_photo',{facing:'back'})">📷 পেছনের camera ছবি</button>
<button onclick="cmd('camera_photo',{facing:'front'})">🤳 সামনের camera ছবি</button>
<button onclick="cmd('mic_record',{seconds:10})">🎤 10s record</button>
<span class="muted">Camera/mic চললে ফোনে notification দেখা যাবে। ছবি/record File tab-এ আসবে।</span>
</div></div><div class="ctl-group"><div class="ctl-label">📤 File পাঠাও</div><div class="btn-row form-row">
<input type="file" id="tofile">
<button onclick="sendFileToPhone()">📤 File ফোনে পাঠাও (Downloads)</button>
<span class="muted" id="tofilestat"></span>
</div></div></div>
<div class="card"><h3>🔋 Battery ইতিহাস (24h)</h3><div id="battgraph" class="muted">তথ্য নেই</div></div>
<div class="card"><h3>📍 Location ইতিহাস</h3><div id="lochist" class="muted">তথ্য নেই</div></div>
<div class="card"><h3>📸 Screenshot</h3>
<p class="muted">বাটন চাপলেই সেই মুহূর্তের screenshot ছবি এখানে আসবে (v1.4-এ accessibility চালু থাকলে ফোনে অনুমতি চাপতে হবে না)। প্রতিটা screenshot ইতিহাসে থেকে যাবে — নতুনটা এলে আগেরটা মুছবে না। যেগুলো মুছতে চাও checkbox-এ mark করে delete করো। Banking/password জাতীয় সুরক্ষিত screen কালো দেখাতে পারে।</p>
<div class="btn-row"><button onclick="cmd('screenshot')">📸 Screenshot নাও</button>
<button class="grey" onclick="downloadScreenshot()">⬇ সর্বশেষটা Download</button>
<button class="red" onclick="deleteMarkedShots()">🗑 নির্বাচিত delete করো</button></div>
<p class="muted" id="screenage">এখনো screenshot নেওয়া হয়নি</p>
<div style="margin-top:10px"><img id="screenimg" alt="screenshot"></div>
<h4>🖼 Screenshot ইতিহাস (<span id="shotcount">0</span>)</h4>
<div id="shotgallery" class="muted">এখনো কোনো screenshot জমা হয়নি।</div></div>
<div class="card"><h3>অবস্থান (Location)</h3><div id="loc" class="muted">তথ্য নেই</div></div>
<div class="card"><h3>Command পাঠাও</h3><div id="cmds" class="btn-row"></div>
<h4>Command history</h4><div id="cmdhist" class="muted">নেই</div></div>
<div class="card"><h3>সেটআপ ও Pairing</h3>
<p>Zero-setup: companion app-এ Server URL আগে থেকেই বসানো (<b id="srv"></b>) — Start চাপলেই auto-connect ও sync হবে, pairing code লাগবে না।</p>
<hr><div class="btn-row"><button class="grey" onclick="clearKind()">Synced data মুছো (সব)</button>
<button class="red" onclick="revoke()">ফোন unpair করো</button></div></div>
</main>
<script>
let DATA=null, TAB='notification';
let SEL=parseInt(new URLSearchParams(location.search).get('device')||localStorage.getItem('selDevice')||'0')||null;
function selQS(){return SEL?('?device='+SEL):'';}
function selectDevice(id){SEL=id;localStorage.setItem('selDevice',id);history.replaceState(null,'','?device='+id);frameAt=0;let img=document.getElementById('screenimg');img.style.display='none';img.removeAttribute('src');markedShots.clear();markedFiles.clear();load();pollScreen();}
const TABS=[['notification','Notification'],['file','File/ছবি'],['sms','SMS'],['call','Call'],['contact','Contacts'],['event','Calendar'],['usage','App ব্যবহার']];
const CMDS=[['ring','🔔 ফোন বাজাও'],['lock','🔒 লক'],['locate','📍 Location'],
['sync_notifications','Notification sync'],
['sync_files','File sync'],['sync_messages','SMS/Call sync'],['sync_contacts','Contacts sync'],['sync_usage','Usage sync']];
document.getElementById('srv').textContent=location.origin;
document.getElementById('cmds').innerHTML=CMDS.map(c=>`<button onclick="cmd('${c[0]}')">${c[1]}</button>`).join('');
document.getElementById('tabs').innerHTML=TABS.map(t=>`<button data-t="${t[0]}" onclick="TAB='${t[0]}';render()">${t[1]}</button>`).join('');
const esc=s=>String(s??'').replace(/[&<>"]/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[m]));
const fmt=t=>t?new Date(t*1000).toLocaleString():'—';
const val=id=>document.getElementById(id).value.trim();
async function cmd(t,args){await fetch('/api/command',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:t,args:args||{},deviceId:SEL})});setTimeout(load,800);}
async function sendFileToPhone(){
 let f=document.getElementById('tofile').files[0];
 if(!f){alert('আগে file বেছে নাও');return;}
 if(f.size>15*1024*1024){alert('File 15MB-এর বেশি');return;}
 document.getElementById('tofilestat').textContent='পাঠানো হচ্ছে…';
 let buf=await f.arrayBuffer();let bin='';let bytes=new Uint8Array(buf);
 for(let i=0;i<bytes.length;i+=32768)bin+=String.fromCharCode.apply(null,bytes.subarray(i,i+32768));
 let r=await fetch('/api/send-file',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({name:f.name,mimeType:f.type||'application/octet-stream',dataBase64:btoa(bin),deviceId:SEL})});
 document.getElementById('tofilestat').textContent=r.ok?'✅ পাঠানো হয়েছে — ফোন Downloads-এ save করবে':'❌ পাঠানো যায়নি';
 load();
}
async function clearKind(){if(confirm('সব synced data মুছবে? ফোনের data মুছবে না।'))
 await fetch('/api/clear',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind:'all',deviceId:SEL})});load();}
async function revoke(){if(confirm('ফোন unpair হবে, token বাতিল হবে। নিশ্চিত?'))
 await fetch('/api/revoke',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({deviceId:SEL})});SEL=null;localStorage.removeItem('selDevice');load();}
const kb=n=>n==null?'—':n>1048576?(n/1048576).toFixed(1)+' MB':Math.round(n/1024)+' KB';
let frameAt=0, frameUrl=null;
async function pollScreen(){
 try{
  let r=await fetch('/api/screen'+selQS(),{cache:'no-store'});
  if(r.ok){
   frameAt=parseInt(r.headers.get('X-Frame-At')||'0');
   let blob=await r.blob();
   let url=URL.createObjectURL(blob);
   let img=document.getElementById('screenimg');
   img.src=url; img.style.display='block';
   if(frameUrl)URL.revokeObjectURL(frameUrl);
   frameUrl=url;
  }
 }catch(e){}
 let age=frameAt?Math.max(0,Math.round(Date.now()/1000-frameAt)):null;
 document.getElementById('screenage').textContent=age==null?'এখনো screenshot নেওয়া হয়নি':'শেষ screenshot '+age+'s আগে · '+fmt(frameAt);
}
async function downloadScreenshot(){
 try{
  let r=await fetch('/api/screen'+selQS(),{cache:'no-store'});
  if(!r.ok){alert('এখনো কোনো screenshot আসেনি — আগে Screenshot নাও চেপে ফোনে Allow করো।');return;}
  let blob=await r.blob();
  let a=document.createElement('a');
  a.href=URL.createObjectURL(blob);
  a.download='screenshot-'+new Date().toISOString().replace(/[:.]/g,'-')+'.jpg';
  a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),5000);
 }catch(e){alert('Screenshot নেওয়া যায়নি।');}
}
async function deleteOneUpload(id){
 if(!confirm('এইটা website থেকে মুছে যাবে। ফোনের আসল file থেকে যাবে। নিশ্চিত?'))return;
 let r=await fetch('/api/delete-uploads',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ids:[id]})});
 if(r.ok){markedShots.delete(id);markedFiles.delete(id);}
 else alert('Delete করা যায়নি।');
 load();
}
function phoneDelBtn(r){
 let m=/^media-(\d+)$/.exec(r.external_id||'');
 return m?`<button class="red" onclick="if(confirm('ফোন থেকে এই file মুছে যাবে। নিশ্চিত?'))cmd('delete_file',{mediaId:${m[1]}})">🗑 ফোন থেকে মুছো</button>`:'';
}
let markedShots=new Set();
function markShot(id,on){if(on)markedShots.add(id);else markedShots.delete(id);}
async function deleteMarkedShots(){
 let ids=[...markedShots];
 if(!ids.length){alert('আগে মুছতে চাওয়া screenshot-গুলোতে mark (✓) দাও।');return;}
 if(!confirm(ids.length+'টা screenshot মুছে যাবে। নিশ্চিত?'))return;
 let r=await fetch('/api/delete-uploads',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ids:ids})});
 if(r.ok){let j=await r.json();markedShots.clear();alert(j.deleted+'টা screenshot delete হয়েছে।');}
 else alert('Delete করা যায়নি।');
 load();
}
let markedFiles=new Set();
function markFile(id,on){if(on)markedFiles.add(id);else markedFiles.delete(id);}
async function deleteMarkedFiles(){
 let ids=[...markedFiles];
 if(!ids.length){alert('আগে মুছতে চাওয়া ছবি/file-গুলোতে mark (✓) দাও।');return;}
 if(!confirm(ids.length+'টা ছবি/file website থেকে মুছে যাবে। ফোনের আসল file থেকে যাবে। নিশ্চিত?'))return;
 let r=await fetch('/api/delete-uploads',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ids:ids})});
 if(r.ok){let j=await r.json();markedFiles.clear();alert(j.deleted+'টা website থেকে delete হয়েছে। ফোনের আসল file থেকে গেছে।');}
 else alert('Delete করা যায়নি।');
 load();
}
function renderShots(){
 let shots=(DATA.uploads||[]).filter(r=>(r.name||'').startsWith('screenshot-')||(r.external_id||'').startsWith('screenshot-'));
 document.getElementById('shotcount').textContent=shots.length;
 document.getElementById('shotgallery').innerHTML=shots.length?
  '<div class="gallery">'+shots.map(r=>
   `<div class="thumb"><label><input type="checkbox" ${markedShots.has(r.id)?'checked':''} onchange="markShot(${r.id},this.checked)"> mark করো</label><a class="imglink" href="/api/file/${r.id}?inline=1" target="_blank"><img loading="lazy" src="/api/file/${r.id}?inline=1" alt="${esc(r.name)}"></a><div class="nm" title="${esc(r.name)}">${esc(r.name)}</div><div class="meta">${fmt(r.created_at)} · ${kb(r.size_bytes)}</div><a class="dl" href="/api/file/${r.id}">⬇ Download</a><button class="red" onclick="deleteOneUpload(${r.id})">🗑 Delete</button></div>`).join('')+'</div>'
  :'এখনো কোনো screenshot জমা হয়নি।';
}
function battSvg(bh){
 let w=720,h=140,t0=bh[0].created_at,t1=bh[bh.length-1].created_at||t0+1;
 let pts=bh.map(r=>((r.created_at-t0)/Math.max(1,t1-t0)*w).toFixed(1)+','+(h-r.battery/100*h).toFixed(1)).join(' ');
 return '<svg viewBox="0 0 '+w+' '+h+'" style="width:100%;height:140px;background:#0f172a;border-radius:8px">'+
  '<polyline fill="none" stroke="#38bdf8" stroke-width="2" points="'+pts+'"/></svg>'+
  '<div class="muted">এখন '+bh[bh.length-1].battery+'% · '+bh.length+'টা point</div>';
}
async function load(){DATA=await(await fetch('/api/dashboard'+selQS())).json();if(DATA.selectedDeviceId){SEL=DATA.selectedDeviceId;localStorage.setItem('selDevice',SEL);}render();}
function render(){let d=DATA.device;
 let devs=DATA.devices||[];
 document.getElementById('devcount').textContent=devs.length;
 document.getElementById('devices').innerHTML=devs.length?devs.map(x=>
  `<button class="dev-card ${x.id==SEL?'sel':''}" onclick="selectDevice(${x.id})"><div class="dn">${x.online?'🟢':'⚪'} ${esc(x.name)}</div><div class="dm">${esc(x.model)} · app v${esc(x.app_version||'?')}</div><div class="dm">Battery ${x.battery??'—'}%${x.charging?' ⚡':''} · ${x.online?'Online':'Offline'}</div><div class="dm">শেষ দেখা: ${fmt(x.last_seen)}</div></button>`).join('')
  :'<span class="muted">এখনো কোনো ফোন connect হয়নি — app install করে Start চাপলেই এখানে আসবে।</span>';
 document.querySelectorAll('#tabs button').forEach(b=>b.className=b.dataset.t==TAB?'on':'');
 document.getElementById('empty').style.display=d?'none':'block';
 document.getElementById('online').textContent=d?(d.online?'● Online':'○ Offline — শেষ দেখা '+fmt(d.last_seen)):'';
 let st=d?[['ডিভাইস',esc(d.name)+' ('+esc(d.model)+')'],['Battery',(d.battery??'—')+'%'+(d.charging?' ⚡':'')],
 ['Storage',(d.storage_used??'—')+' / '+(d.storage_total??'—')+' GB'],['Network',esc(d.network||'—')],
 ['Wi-Fi',esc(d.wifi_ssid||'—')],['Mobile data (boot থেকে)',d.data_used_mb!=null?d.data_used_mb+' MB':'—'],
 ['Signal',d.signal_dbm!=null?d.signal_dbm+' dBm':'—'],
 ['তাপমাত্রা',d.battery_temp!=null?d.battery_temp+'°C':'—'],
 ['RAM',(d.ram_used_mb??'—')+' / '+(d.ram_total_mb??'—')+' MB'],
 ['🎵 চলছে',esc(d.now_playing||'—')],['📋 Clipboard',esc(d.clipboard||'—')],
 ['Android',esc(d.android_version||'—')],['শেষ sync',fmt(d.last_seen)]]:[];
 let ca=document.getElementById('callalert');
 if(d&&d.call_state=='ringing'){ca.style.display='block';
  ca.innerHTML='📞 Incoming call'+(d.call_number?' — '+esc(d.call_number):'')+
   '<div class="btn-row"><button class="red" onclick="cmd(\'reject_call\')">Reject</button></div>';}
 else ca.style.display='none';
 let bh=DATA.batteryHistory||[];
 document.getElementById('battgraph').innerHTML=bh.length>1?battSvg(bh):'তথ্য জমছে — কিছুক্ষণ পর graph আসবে।';
 let lh=DATA.locationHistory||[];
 document.getElementById('lochist').innerHTML=lh.length?'<div class="table-wrap"><table><tr><th>সময়</th><th>জায়গা</th><th></th></tr>'+
  lh.slice(0,30).map(r=>`<tr><td>${fmt(r.created_at)}</td><td>${r.lat.toFixed(5)}, ${r.lon.toFixed(5)}</td><td><a target="_blank" href="https://www.google.com/maps?q=${r.lat},${r.lon}">Map</a></td></tr>`).join('')+'</table></div>':'তথ্য নেই';
 document.getElementById('stats').innerHTML=st.map(s=>`<div class="stat"><div class="lbl">${s[0]}</div><div class="big">${s[1]}</div></div>`).join('');
 document.getElementById('loc').innerHTML=d&&d.lat!=null?
  `${d.lat}, ${d.lon} (±${d.accuracy??'?'}m, ${fmt(d.loc_at)}) — <a target="_blank" href="https://www.google.com/maps?q=${d.lat},${d.lon}">Map-এ দেখো</a>`:'তথ্য নেই';
 document.getElementById('perms').innerHTML=d?'<div class="perms">'+Object.entries(d.permissions||{}).map(([k,v])=>
  `<span class="chip">${esc(k)}: <b>${v=='granted'?'✅ দেওয়া আছে':v=='denied'?'❌ দেওয়া নেই':'❔ জানা নেই'}</b></span>`).join('')+'</div>'||'তথ্য নেই':'তথ্য নেই';
 renderShots();
 document.getElementById('cmdhist').innerHTML=DATA.commands.length?
  '<div class="table-wrap"><table>'+DATA.commands.map(c=>`<tr><td>${esc(c.type)}</td><td>${esc(c.status)}</td><td>${esc(c.note||'')}</td><td>${fmt(c.created_at)}</td></tr>`).join('')+'</table></div>':'নেই';
 if(TAB=='file'){
  let ups=DATA.uploads||[];
  let imgs=ups.filter(r=>(r.mime_type||'').startsWith('image/'));
  let others=ups.filter(r=>!(r.mime_type||'').startsWith('image/'));
  let h='';
  h+='<p class="muted">"🗑 Delete" শুধু website-এর copy মুছবে, ফোনের আসল ছবি/file থেকে যাবে। ছবি/file-এর card-এ "🗑 ফোন থেকে মুছো" button থাকলে সেটা ফোনের আসল file-টাই মুছবে (camera/screenshot ছবিতে এই button নেই, কারণ সেগুলোর ফোনে আলাদা original নেই)। একসাথে মুছতে checkbox-এ mark করে "নির্বাচিত delete করো" চাপো।</p>';
  h+='<div class="btn-row"><button class="red" onclick="deleteMarkedFiles()">🗑 নির্বাচিত delete করো</button></div>';
  h+='<h4>🖼 ছবি preview ('+imgs.length+')</h4>';
  h+=imgs.length?'<div class="gallery">'+imgs.map(r=>
   `<div class="thumb"><label><input type="checkbox" ${markedFiles.has(r.id)?'checked':''} onchange="markFile(${r.id},this.checked)"> mark করো</label><a class="imglink" href="/api/file/${r.id}?inline=1" target="_blank"><img loading="lazy" src="/api/file/${r.id}?inline=1" alt="${esc(r.name)}"></a><div class="nm" title="${esc(r.name)}">${esc(r.name)}</div><div class="meta">${kb(r.size_bytes)} · ${fmt(r.created_at)}</div><a class="dl" href="/api/file/${r.id}">⬇ Download</a><button class="red" onclick="deleteOneUpload(${r.id})">🗑 Delete</button>${phoneDelBtn(r)}</div>`).join('')+'</div>'
   :'<p class="muted">এখনো ছবি upload হয়নি — ফোনে app Start/Sync করলে সর্বশেষ ছবি এখানে preview সহ আসবে।</p>';
  h+='<h4>📄 অন্য file ('+others.length+')</h4>';
  h+=others.length?'<div class="table-wrap"><table><tr><th>mark</th><th>নাম</th><th>বিবরণ</th><th>সময়</th><th></th></tr>'+
   others.map(r=>`<tr><td><input type="checkbox" ${markedFiles.has(r.id)?'checked':''} onchange="markFile(${r.id},this.checked)"></td><td>${esc(r.name)}${(r.mime_type||'').startsWith('audio/')?'<br><audio controls src="/api/file/'+r.id+'?inline=1"></audio>':''}</td><td>${esc(r.mime_type)} · ${kb(r.size_bytes)}</td><td>${fmt(r.created_at)}</td><td><a class="dl" href="/api/file/${r.id}">⬇ Download</a> <button class="red" onclick="deleteOneUpload(${r.id})">🗑 Delete</button> ${phoneDelBtn(r)}</td></tr>`).join('')+'</table></div>'
   :'<p class="muted">অন্য file এখনো আসেনি।</p>';
  let meta=DATA.items.file||[];
  if(meta.length){
   h+='<h4>ফোনের সব file-এর তালিকা ('+meta.length+')</h4><table><tr><th>নাম</th><th>বিবরণ</th><th>সময়</th></tr>'+
    meta.map(r=>{let mid=(r.external_id||'').replace('media-','');
     return `<tr><td>${esc(r.title)}<div class="muted">${esc(r.subtitle||'')}</div></td><td>${esc(r.mime_type||'')} · ${kb(r.size_bytes)}</td><td>${esc(r.item_at||fmt(r.created_at))}</td><td>${/^\d+$/.test(mid)?'<button class="red" onclick="if(confirm(\'ফোন থেকে file মুছবে?\'))cmd(\'delete_file\',{mediaId:'+mid+'})">🗑 ফোন থেকে মুছো</button>':''}</td></tr>`;}).join('')+'</table></div>';
  }
  document.getElementById('items').innerHTML=h;
 }else{
  let rows=DATA.items[TAB]||[];
  document.getElementById('items').innerHTML=rows.length?'<div class="table-wrap"><table><tr><th>শিরোনাম</th><th>বিবরণ</th><th>সময়</th></tr>'+
   rows.map(r=>`<tr><td>${esc(r.title)}<div class="muted">${esc(r.subtitle||'')}</div></td><td>${esc(r.body||'')}</td><td>${esc(r.item_at||fmt(r.created_at))}</td></tr>`).join('')+'</table></div>'
   :'<p class="muted">কোনো তথ্য আসেনি — ফোন pair করে permission দিলে এখানে আসবে।</p>';
 }
}
load();setInterval(load,10000);pollScreen();setInterval(pollScreen,2000);
</script></html>"""

def resolve_device(c, device_id):
    """Selected device row: explicit id if valid, else most recently seen.
    Returns (row, error_bool)."""
    if device_id is not None:
        try: did = int(device_id)
        except Exception: return None, True
        r = c.execute("SELECT * FROM devices WHERE id=?", (did,)).fetchone()
        return (r, False) if r else (None, True)
    return c.execute("SELECT * FROM devices ORDER BY COALESCE(last_seen,0) DESC, id DESC LIMIT 1").fetchone(), False

def dashboard_data(device_id=None):
    with LOCK, db() as c:
        devices = []
        for r in c.execute("SELECT * FROM devices ORDER BY COALESCE(last_seen,0) DESC, id DESC"):
            devices.append({"id": r["id"], "name": r["name"], "model": r["model"],
                            "app_version": r["app_version"], "battery": r["battery"],
                            "charging": r["charging"], "last_seen": r["last_seen"],
                            "online": bool(r["last_seen"] and now() - r["last_seen"] < 180)})
        d, _err = resolve_device(c, device_id)
        dev = None; did = d["id"] if d else -1
        if d:
            dev = {k: d[k] for k in ("id","name","model","android_version","app_version","battery",
                   "charging","storage_used","storage_total","network","lat","lon","accuracy",
                   "loc_at","last_seen","wifi_ssid","data_used_mb","signal_dbm","now_playing",
                   "clipboard","battery_temp","ram_used_mb","ram_total_mb","call_state","call_number")}
            dev["permissions"] = json.loads(d["permissions"] or "{}")
            dev["online"] = bool(d["last_seen"] and now() - d["last_seen"] < 180)
        items = {}
        for kind in KINDS:
            rows = c.execute("""SELECT external_id,title,subtitle,body,mime_type,size_bytes,item_at,created_at
                                FROM items WHERE kind=? AND device_id=? ORDER BY id DESC LIMIT 200""",
                             (kind, did)).fetchall()
            items[kind] = [dict(r) for r in rows]
        uploads = [dict(r) for r in c.execute(
            "SELECT id,name,mime_type,size_bytes,external_id,created_at FROM uploads WHERE device_id=? ORDER BY id DESC LIMIT 200", (did,))]
        commands = [dict(r) for r in c.execute(
            "SELECT id,type,status,note,created_at FROM commands WHERE device_id=? ORDER BY id DESC LIMIT 50", (did,))]
        loc_hist = [dict(r) for r in c.execute(
            "SELECT lat,lon,accuracy,created_at FROM location_history WHERE device_id=? ORDER BY id DESC LIMIT 100", (did,))]
        batt_hist = [dict(r) for r in c.execute(
            "SELECT battery,charging,created_at FROM battery_history WHERE device_id=? AND created_at>=? ORDER BY id",
            (did, now() - 86400))]
        scr = SCREENS.get(did) or {}
        return {"device": dev, "devices": devices, "selectedDeviceId": d["id"] if d else None,
                "items": items, "uploads": uploads,
                "commands": commands, "locationHistory": loc_hist,
                "batteryHistory": batt_hist,
                "screen": {"has": scr.get("data") is not None, "at": scr.get("at", 0)}}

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
            qs = parse_qs(urlparse(self.path).query)
            return self.send_body(200, dashboard_data((qs.get("device") or [None])[0]))
        if path == "/api/screen":
            qs = parse_qs(urlparse(self.path).query)
            with LOCK, db() as c:
                d, err = resolve_device(c, (qs.get("device") or [None])[0])
            scr = SCREENS.get(d["id"]) if d and not err else None
            if not scr or scr.get("data") is None:
                return self.send_body(404, {"error": "No frame yet."})
            return self.send_body(200, scr["data"], scr["mime"],
                {"Cache-Control": "no-store", "X-Frame-At": str(scr["at"])})
        m = re.match(r"^/api/file/(\d+)$", path)
        if m:
            with LOCK, db() as c:
                r = c.execute("SELECT * FROM uploads WHERE id=?", (int(m.group(1)),)).fetchone()
            if not r: return self.send_body(404, {"error": "Not found."})
            p = os.path.join(FILES_DIR, os.path.basename(r["path"]))
            if not os.path.exists(p): return self.send_body(404, {"error": "Not found."})
            with open(p, "rb") as f: raw = f.read()
            qs = parse_qs(urlparse(self.path).query)
            disp = "inline" if (qs.get("inline") or [""])[0] == "1" else "attachment"
            return self.send_body(200, raw, r["mime_type"] or "application/octet-stream",
                {"Content-Disposition": f"{disp}; filename*=UTF-8''{quote(r['name'])}",
                 "Cache-Control": "private, max-age=3600"})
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
                cargs = body.get("args") if isinstance(body.get("args"), dict) else {}
                if len(json.dumps(cargs)) > 4000:
                    return self.send_body(400, {"error": "Args too large."})
                with LOCK, db() as c:
                    d, err = resolve_device(c, body.get("deviceId"))
                    if err: return self.send_body(400, {"error": "Unknown device."})
                    if not d: return self.send_body(400, {"error": "No paired phone."})
                    cur = c.execute("INSERT INTO commands(device_id,type,args,created_at,updated_at) VALUES(?,?,?,?,?)",
                                    (d["id"], body["type"], json.dumps(cargs), now(), now()))
                return self.send_body(200, {"id": cur.lastrowid, "ok": True})
            if path == "/api/send-file":
                body = self.read_json()
                name = os.path.basename(str(body.get("name") or ""))[:300]
                mime = str(body.get("mimeType") or "application/octet-stream")[:120]
                if not name: return self.send_body(400, {"error": "Invalid file."})
                try: raw = decode_b64(body.get("dataBase64"), 15 * 1024 * 1024)
                except Exception: return self.send_body(400, {"error": "Invalid or too-large file (max 15MB)."})
                safe = re.sub(r"[^A-Za-z0-9._-]", "_", name) or "file"
                with LOCK, db() as c:
                    d, err = resolve_device(c, body.get("deviceId"))
                    if err: return self.send_body(400, {"error": "Unknown device."})
                    if not d: return self.send_body(400, {"error": "No paired phone."})
                    stored = f"to-{now()}-{secrets.token_hex(4)}-{safe}"
                    with open(os.path.join(FILES_DIR, stored), "wb") as f: f.write(raw)
                    cur = c.execute("""INSERT INTO tophone(name,mime_type,path,size_bytes,created_at)
                                       VALUES(?,?,?,?,?)""", (name, mime, stored, len(raw), now()))
                    fid = cur.lastrowid
                    c.execute("INSERT INTO commands(device_id,type,args,created_at,updated_at) VALUES(?,?,?,?,?)",
                              (d["id"], "send_file", json.dumps({"fileId": fid, "name": name}), now(), now()))
                return self.send_body(200, {"id": fid, "ok": True})
            if path == "/api/delete-uploads":
                body = self.read_json()
                ids = body.get("ids")
                if not isinstance(ids, list) or not ids or len(ids) > 500 or \
                        not all(isinstance(i, int) for i in ids):
                    return self.send_body(400, {"error": "Invalid ids."})
                deleted = 0
                with LOCK, db() as c:
                    for uid in ids:
                        r = c.execute("SELECT path FROM uploads WHERE id=?", (uid,)).fetchone()
                        if not r: continue
                        try: os.remove(os.path.join(FILES_DIR, os.path.basename(r["path"])))
                        except Exception: pass
                        c.execute("DELETE FROM uploads WHERE id=?", (uid,))
                        deleted += 1
                return self.send_body(200, {"ok": True, "deleted": deleted})
            if path == "/api/clear":
                body = self.read_json(); kind = body.get("kind")
                with LOCK, db() as c:
                    d, err = resolve_device(c, body.get("deviceId"))
                    if err: return self.send_body(400, {"error": "Unknown device."})
                    if not d: return self.send_body(400, {"error": "No paired phone."})
                    if kind == "all":
                        c.execute("DELETE FROM items WHERE device_id=?", (d["id"],))
                        for u in c.execute("SELECT path FROM uploads WHERE device_id=?", (d["id"],)).fetchall():
                            try: os.remove(os.path.join(FILES_DIR, os.path.basename(u["path"])))
                            except Exception: pass
                        c.execute("DELETE FROM uploads WHERE device_id=?", (d["id"],))
                        c.execute("DELETE FROM location_history WHERE device_id=?", (d["id"],))
                        c.execute("DELETE FROM battery_history WHERE device_id=?", (d["id"],))
                        SCREENS.pop(d["id"], None)
                    elif kind in KINDS:
                        c.execute("DELETE FROM items WHERE kind=? AND device_id=?", (kind, d["id"]))
                    else: return self.send_body(400, {"error": "Unknown kind."})
                return self.send_body(200, {"ok": True})
            if path == "/api/revoke":
                try: body = self.read_json()
                except Exception: body = {}
                with LOCK, db() as c:
                    d, err = resolve_device(c, body.get("deviceId") if isinstance(body, dict) else None)
                    if err: return self.send_body(400, {"error": "Unknown device."})
                    if d:
                        for u in c.execute("SELECT path FROM uploads WHERE device_id=?", (d["id"],)).fetchall():
                            try: os.remove(os.path.join(FILES_DIR, os.path.basename(u["path"])))
                            except Exception: pass
                        for tbl in ("items", "commands", "uploads", "location_history", "battery_history"):
                            c.execute(f"DELETE FROM {tbl} WHERE device_id=?", (d["id"],))
                        SCREENS.pop(d["id"], None)
                        c.execute("DELETE FROM devices WHERE id=?", (d["id"],))
                return self.send_body(200, {"ok": True})
            return self.send_body(404, {"error": "Not found."})
        except Exception as e:
            return self.send_body(400, {"error": "Bad request."})

if __name__ == "__main__":
    init_db()
    print(f"Phone Companion Server: http://{HOST}:{PORT}  (dashboard at /)")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
