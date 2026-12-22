package com.shariful.phonecompanion;

import android.content.Context;
import android.graphics.Bitmap;
import android.net.Uri;
import android.os.Build;
import android.util.Size;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.BufferedReader;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;

/** Local dashboard served by the phone itself on port 8765 (same Wi-Fi only).
 *  Every route requires the 6-digit PIN shown in the app (?pin= or X-PIN header). */
public final class LocalServer {
    public static final int PORT = 8765;
    private final Context ctx;
    private ServerSocket socket;
    private Thread thread;
    private volatile boolean running = false;

    public LocalServer(Context ctx) { this.ctx = ctx.getApplicationContext(); }

    public synchronized void start() {
        if (running) return;
        running = true;
        thread = new Thread(new Runnable() {
            @Override public void run() { serve(); }
        }, "local-dashboard");
        thread.setDaemon(true);
        thread.start();
    }

    public synchronized void stop() {
        running = false;
        try { if (socket != null) socket.close(); } catch (Exception ignored) {}
        socket = null;
    }

    private void serve() {
        try {
            socket = new ServerSocket(PORT);
            Prefs.log(ctx, "local dashboard on port " + PORT);
            while (running) {
                final Socket client = socket.accept();
                Thread t = new Thread(new Runnable() {
                    @Override public void run() { handle(client); }
                });
                t.setDaemon(true);
                t.start();
            }
        } catch (Exception e) {
            if (running) Prefs.log(ctx, "local dashboard error: " + e.getMessage());
        }
    }

    private void handle(Socket client) {
        try {
            client.setSoTimeout(15000);
            BufferedReader br = new BufferedReader(
                    new InputStreamReader(client.getInputStream(), StandardCharsets.UTF_8));
            String requestLine = br.readLine();
            if (requestLine == null) { client.close(); return; }
            Map<String, String> headers = new HashMap<String, String>();
            String line;
            while ((line = br.readLine()) != null && line.length() > 0) {
                int i = line.indexOf(':');
                if (i > 0) headers.put(line.substring(0, i).trim().toLowerCase(),
                        line.substring(i + 1).trim());
            }
            String[] parts = requestLine.split(" ");
            String target = parts.length >= 2 ? parts[1] : "/";
            String path = target;
            Map<String, String> query = new HashMap<String, String>();
            int q = target.indexOf('?');
            if (q >= 0) {
                path = target.substring(0, q);
                for (String pair : target.substring(q + 1).split("&")) {
                    int eq = pair.indexOf('=');
                    if (eq > 0) query.put(URLDecoder.decode(pair.substring(0, eq), "UTF-8"),
                            URLDecoder.decode(pair.substring(eq + 1), "UTF-8"));
                }
            }
            OutputStream out = client.getOutputStream();
            String pin = query.get("pin");
            if (pin == null) pin = headers.get("x-pin");
            if (pin == null || !pin.equals(Prefs.pin(ctx))) {
                respond(out, 401, "application/json; charset=utf-8",
                        "{\"ok\":false,\"error\":\"wrong PIN\"}".getBytes(StandardCharsets.UTF_8), null);
                client.close();
                return;
            }

            if ("/".equals(path) || "/index.html".equals(path)) {
                respond(out, 200, "text/html; charset=utf-8",
                        HTML.getBytes(StandardCharsets.UTF_8), null);
            } else if ("/api/status".equals(path)) {
                json(out, Collectors.statusJson(ctx));
            } else if ("/api/notifications".equals(path)) {
                jsonItems(out, Collectors.notifications(ctx));
            } else if ("/api/files".equals(path)) {
                jsonItems(out, Collectors.files(ctx));
            } else if ("/api/sms".equals(path)) {
                jsonItems(out, Collectors.sms(ctx));
            } else if ("/api/calls".equals(path)) {
                jsonItems(out, Collectors.calls(ctx));
            } else if ("/api/contacts".equals(path)) {
                jsonItems(out, Collectors.contacts(ctx));
            } else if ("/api/calendar".equals(path)) {
                jsonItems(out, Collectors.calendar(ctx));
            } else if ("/api/apps".equals(path)) {
                jsonItems(out, Collectors.apps(ctx));
            } else if ("/api/location".equals(path)) {
                json(out, Collectors.locationJson(ctx));
            } else if ("/download".equals(path)) {
                download(out, query.get("id"));
            } else if ("/thumb".equals(path)) {
                thumb(out, query.get("id"));
            } else {
                respond(out, 404, "application/json; charset=utf-8",
                        "{\"ok\":false,\"error\":\"not found\"}".getBytes(StandardCharsets.UTF_8), null);
            }
            out.flush();
            client.close();
        } catch (Exception ignored) {
            try { client.close(); } catch (Exception ignored2) {}
        }
    }

    private void json(OutputStream out, JSONObject o) throws Exception {
        respond(out, 200, "application/json; charset=utf-8",
                o.toString().getBytes(StandardCharsets.UTF_8), null);
    }

    private void jsonItems(OutputStream out, JSONArray items) throws Exception {
        JSONObject o = new JSONObject();
        o.put("ok", true);
        o.put("count", items.length());
        o.put("items", items);
        json(out, o);
    }

    /** Download a MediaStore item by numeric id only (path-traversal-safe). */
    private void download(OutputStream out, String idStr) throws Exception {
        long id = parseId(idStr);
        if (id < 0) {
            respond(out, 400, "application/json; charset=utf-8",
                    "{\"ok\":false,\"error\":\"bad id\"}".getBytes(StandardCharsets.UTF_8), null);
            return;
        }
        String[] nameMime = Collectors.mediaNameMime(ctx, id);
        InputStream is = null;
        try {
            is = ctx.getContentResolver().openInputStream(Collectors.mediaUriForId(id));
        } catch (Exception ignored) {}
        if (is == null) {
            respond(out, 404, "application/json; charset=utf-8",
                    "{\"ok\":false,\"error\":\"file not found / no permission\"}".getBytes(StandardCharsets.UTF_8), null);
            return;
        }
        String safeName = nameMime[0] == null ? ("file-" + id)
                : nameMime[0].replaceAll("[^A-Za-z0-9._-]", "_");
        String mime = nameMime[1] == null ? "application/octet-stream" : nameMime[1];
        writeHead(out, 200, mime, -1, "Content-Disposition: attachment; filename=\"" + safeName + "\"");
        byte[] buf = new byte[16384];
        int n;
        while ((n = is.read(buf)) > 0) out.write(buf, 0, n);
        is.close();
    }

    private void thumb(OutputStream out, String idStr) throws Exception {
        long id = parseId(idStr);
        if (id < 0 || Build.VERSION.SDK_INT < 29) {
            respond(out, 404, "application/json; charset=utf-8",
                    "{\"ok\":false}".getBytes(StandardCharsets.UTF_8), null);
            return;
        }
        try {
            Uri uri = Collectors.mediaUriForId(id);
            Bitmap bmp = ctx.getContentResolver().loadThumbnail(uri, new Size(240, 240), null);
            ByteArrayOutputStream baos = new ByteArrayOutputStream();
            bmp.compress(Bitmap.CompressFormat.JPEG, 70, baos);
            respond(out, 200, "image/jpeg", baos.toByteArray(), null);
        } catch (Exception e) {
            respond(out, 404, "application/json; charset=utf-8",
                    "{\"ok\":false}".getBytes(StandardCharsets.UTF_8), null);
        }
    }

    private static long parseId(String s) {
        if (s == null) return -1;
        String v = s.trim();
        if (v.startsWith("media-")) v = v.substring(6);
        try {
            long id = Long.parseLong(v);
            return id >= 0 ? id : -1;
        } catch (Exception e) { return -1; }
    }

    private void respond(OutputStream out, int code, String type, byte[] body,
                         String extraHeader) throws Exception {
        writeHead(out, code, type, body.length, extraHeader);
        out.write(body);
    }

    private void writeHead(OutputStream out, int code, String type, long length,
                           String extraHeader) throws Exception {
        String status = code == 200 ? "OK" : code == 401 ? "Unauthorized"
                : code == 404 ? "Not Found" : "Error";
        StringBuilder h = new StringBuilder();
        h.append("HTTP/1.1 ").append(code).append(' ').append(status).append("\r\n");
        h.append("Content-Type: ").append(type).append("\r\n");
        if (length >= 0) h.append("Content-Length: ").append(length).append("\r\n");
        if (extraHeader != null) h.append(extraHeader).append("\r\n");
        h.append("Cache-Control: no-store\r\nConnection: close\r\n\r\n");
        out.write(h.toString().getBytes(StandardCharsets.UTF_8));
    }

    private static final String HTML =
        "<!DOCTYPE html><html lang=\"bn\"><head><meta charset=\"utf-8\">"
        + "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        + "<title>Phone Dashboard (local)</title>"
        + "<style>body{font-family:system-ui,sans-serif;margin:16px;background:#f6f7f8;color:#111}"
        + "h1{font-size:20px}h2{font-size:16px;margin:22px 0 8px}"
        + ".card{background:#fff;border-radius:10px;padding:12px;box-shadow:0 1px 3px rgba(0,0,0,.12)}"
        + "table{width:100%;border-collapse:collapse;font-size:13px}"
        + "td,th{border-bottom:1px solid #eee;padding:6px;text-align:left;vertical-align:top;word-break:break-word}"
        + "img.thumb{width:64px;height:64px;object-fit:cover;border-radius:6px}"
        + ".muted{color:#666;font-size:12px}button{padding:8px 14px;border:0;border-radius:8px;background:#0a5a69;color:#fff}"
        + "</style></head><body>"
        + "<h1>📱 আমার ফোন — Local Dashboard</h1>"
        + "<p class=\"muted\">একই Wi-Fi থেকে চলছে। PIN ছাড়া কেউ খুলতে পারবে না।</p>"
        + "<button onclick=\"loadAll()\">🔄 Refresh</button>"
        + "<h2>অবস্থা (Status)</h2><div class=\"card\" id=\"status\">লোড হচ্ছে…</div>"
        + "<h2>লোকেশন (Location)</h2><div class=\"card\" id=\"location\">—</div>"
        + "<h2>নোটিফিকেশন (Notifications)</h2><div class=\"card\" id=\"notifications\">—</div>"
        + "<h2>ছবি / ফাইল (Photos &amp; files)</h2><div class=\"card\" id=\"files\">—</div>"
        + "<h2>SMS</h2><div class=\"card\" id=\"sms\">—</div>"
        + "<h2>কল (Calls)</h2><div class=\"card\" id=\"calls\">—</div>"
        + "<h2>Contacts</h2><div class=\"card\" id=\"contacts\">—</div>"
        + "<h2>Calendar</h2><div class=\"card\" id=\"calendar\">—</div>"
        + "<h2>Installed Apps</h2><div class=\"card\" id=\"apps\">—</div>"
        + "<script>"
        + "const pin=new URLSearchParams(location.search).get('pin')||'';"
        + "function esc(s){return String(s==null?'':s).replace(/[&<>\"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','\"':'&quot;',\"'\":'&#39;'}[c]))}"
        + "async function get(p){const r=await fetch(p+'?pin='+encodeURIComponent(pin));return r.json()}"
        + "function table(items,files){if(!items||!items.length)return '<span class=muted>কিছু নেই / permission দেওয়া হয়নি</span>';"
        + "let h='<table><tr><th>নাম</th><th>বিবরণ</th><th>সময়</th>'+(files?'<th></th>':'')+'</tr>';"
        + "for(const it of items){h+='<tr><td>'+esc(it.title)+'</td><td>'+esc(it.subtitle||'')+(it.body?'<br>'+esc(it.body):'')"
        + "+(it.sizeBytes?' <span class=muted>('+Math.round(it.sizeBytes/1024)+' KB)</span>':'')+'</td><td>'+esc(it.itemAt||'')+'</td>';"
        + "if(files){const id=esc(it.externalId||'');h+='<td><img class=thumb src=\"/thumb?id='+id+'&pin='+encodeURIComponent(pin)+'\" onerror=\"this.remove()\"><br>'"
        + "+'<a href=\"/download?id='+id+'&pin='+encodeURIComponent(pin)+'\">Download</a></td>'}h+='</tr>'}return h+'</table>'}"
        + "async function loadAll(){"
        + "try{const s=await get('/api/status');document.getElementById('status').innerHTML="
        + "'<b>'+esc(s.model)+'</b> · Android '+esc(s.androidVersion)+'<br>Battery: '+esc(s.batteryPercent)+'%'+(s.charging?' (charging)':'')"
        + "+'<br>Storage: '+esc(s.storageUsedGb)+' / '+esc(s.storageTotalGb)+' GB<br>Network: '+esc(s.network)"
        + "+'<br>Paired: '+(s.paired?'হ্যাঁ':'না')+' · Service: '+(s.serviceRunning?'চলছে':'বন্ধ')"
        + "+' · Screen: '+(s.screenCaptureActive?'চলছে':'বন্ধ')+'<br><span class=muted>'+esc(s.lastLog||'')+'</span>'}catch(e){}"
        + "try{const l=await get('/api/location');document.getElementById('location').innerHTML=l.ok?"
        + "esc(l.latitude)+', '+esc(l.longitude)+' (±'+esc(Math.round(l.accuracyM||0))+'m) <a target=_blank href=\"'+esc(l.mapsUrl)+'\">Map-এ দেখো</a>'"
        + ":esc(l.note||'পাওয়া যায়নি')}catch(e){}"
        + "for(const k of ['notifications','files','sms','calls','contacts','calendar','apps']){"
        + "try{const d=await get('/api/'+k);document.getElementById(k).innerHTML=table(d.items,k==='files')}catch(e){}}"
        + "}loadAll();</script></body></html>";
}
