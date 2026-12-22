package com.shariful.phonecompanion;

import android.Manifest;
import android.app.NotificationManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkInfo;
import android.net.Uri;
import android.net.wifi.WifiInfo;
import android.net.wifi.WifiManager;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.StatFs;
import android.provider.CalendarContract;
import android.provider.CallLog;
import android.provider.ContactsContract;
import android.provider.MediaStore;
import android.provider.Settings;
import android.provider.Telephony;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.File;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.TimeZone;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

/** On-device collectors. Every collector checks its permission first and
 *  returns an empty list when it is not granted. Capped at 100 items. */
public final class Collectors {
    public static final int CAP = 100;
    private Collectors() {}

    public static boolean has(Context c, String perm) {
        return c.checkSelfPermission(perm) == PackageManager.PERMISSION_GRANTED;
    }

    public static String iso(long ms) {
        if (ms <= 0) return null;
        SimpleDateFormat f = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.US);
        f.setTimeZone(TimeZone.getTimeZone("UTC"));
        return f.format(new Date(ms));
    }

    private static JSONObject item(String extId, String title, String subtitle,
                                   String body, String mime, long size, long atMs) {
        JSONObject o = new JSONObject();
        try {
            if (extId != null) o.put("externalId", extId);
            o.put("title", title == null || title.length() == 0 ? "(no title)" : title);
            if (subtitle != null) o.put("subtitle", subtitle);
            if (body != null) o.put("body", body.length() > 2000 ? body.substring(0, 2000) : body);
            if (mime != null) o.put("mimeType", mime);
            if (size >= 0) o.put("sizeBytes", size);
            String t = iso(atMs);
            if (t != null) o.put("itemAt", t);
        } catch (Exception ignored) {}
        return o;
    }

    private static String col(Cursor cur, String name) {
        int i = cur.getColumnIndex(name);
        if (i < 0 || cur.isNull(i)) return null;
        return cur.getString(i);
    }
    private static long colLong(Cursor cur, String name) {
        int i = cur.getColumnIndex(name);
        if (i < 0 || cur.isNull(i)) return -1;
        return cur.getLong(i);
    }

    // ---------- device status ----------
    public static JSONObject statusJson(Context c) {
        JSONObject o = new JSONObject();
        try {
            o.put("deviceName", Build.MODEL);
            o.put("model", Build.MANUFACTURER + " " + Build.MODEL);
            o.put("androidVersion", Build.VERSION.RELEASE + " (API " + Build.VERSION.SDK_INT + ")");
            o.put("appVersion", "1.0");

            Intent batt = c.registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            if (batt != null) {
                int level = batt.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
                int scale = batt.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
                int st = batt.getIntExtra(BatteryManager.EXTRA_STATUS, -1);
                if (level >= 0 && scale > 0) o.put("batteryPercent", Math.round(level * 100f / scale));
                o.put("charging", st == BatteryManager.BATTERY_STATUS_CHARGING
                        || st == BatteryManager.BATTERY_STATUS_FULL);
            }
            try {
                StatFs fs = new StatFs(Environment.getDataDirectory().getPath());
                long total = fs.getTotalBytes();
                long free = fs.getAvailableBytes();
                o.put("storageTotalGb", round2(total / 1e9));
                o.put("storageUsedGb", round2((total - free) / 1e9));
            } catch (Exception ignored) {}
            o.put("network", networkName(c));
            String ip = wifiIp(c);
            if (ip != null) o.put("wifiIp", ip);
            o.put("permissions", permissionsJson(c));
            o.put("paired", Prefs.paired(c));
            o.put("serviceRunning", CompanionService.running);
            o.put("screenCaptureActive", ScreenCapture.isActive());
            o.put("frameCount", ScreenCapture.frameCount());
            o.put("lastLog", Prefs.lastLog(c));
            o.put("time", iso(System.currentTimeMillis()));
        } catch (Exception ignored) {}
        return o;
    }

    private static double round2(double v) { return Math.round(v * 100.0) / 100.0; }

    public static String networkName(Context c) {
        try {
            ConnectivityManager cm = (ConnectivityManager) c.getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm == null) return "unknown";
            if (Build.VERSION.SDK_INT >= 23) {
                Network n = cm.getActiveNetwork();
                if (n == null) return "offline";
                NetworkCapabilities cap = cm.getNetworkCapabilities(n);
                if (cap == null) return "unknown";
                if (cap.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) {
                    String ssid = wifiSsid(c);
                    return ssid != null ? "Wi-Fi: " + ssid : "Wi-Fi";
                }
                if (cap.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) return "Mobile data";
                if (cap.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)) return "Ethernet";
                return "online";
            }
            NetworkInfo ni = cm.getActiveNetworkInfo();
            return ni != null && ni.isConnected() ? ni.getTypeName() : "offline";
        } catch (Exception e) { return "unknown"; }
    }

    public static String wifiSsid(Context c) {
        try {
            WifiManager wm = (WifiManager) c.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            if (wm == null) return null;
            WifiInfo info = wm.getConnectionInfo();
            if (info == null) return null;
            String ssid = info.getSSID();
            if (ssid == null || ssid.contains("unknown")) return null;
            return ssid.replace("\"", "");
        } catch (Exception e) { return null; }
    }

    public static String wifiIp(Context c) {
        try {
            WifiManager wm = (WifiManager) c.getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            if (wm != null) {
                WifiInfo info = wm.getConnectionInfo();
                if (info != null && info.getIpAddress() != 0) {
                    int ip = info.getIpAddress();
                    return (ip & 0xff) + "." + ((ip >> 8) & 0xff) + "."
                            + ((ip >> 16) & 0xff) + "." + ((ip >> 24) & 0xff);
                }
            }
        } catch (Exception ignored) {}
        try {
            List<NetworkInterface> ifs = Collections.list(NetworkInterface.getNetworkInterfaces());
            for (NetworkInterface ni : ifs) {
                if (!ni.isUp() || ni.isLoopback()) continue;
                for (InetAddress a : Collections.list(ni.getInetAddresses())) {
                    if (a instanceof Inet4Address && !a.isLoopbackAddress()) return a.getHostAddress();
                }
            }
        } catch (Exception ignored) {}
        return null;
    }

    public static JSONObject permissionsJson(Context c) {
        JSONObject p = new JSONObject();
        try {
            p.put("notifications", notificationAccessGranted(c) ? "granted" : "denied");
            boolean files = has(c, Manifest.permission.READ_MEDIA_IMAGES)
                    || has(c, Manifest.permission.READ_EXTERNAL_STORAGE);
            p.put("files", files ? "granted" : "denied");
            p.put("location", has(c, Manifest.permission.ACCESS_FINE_LOCATION) ? "granted" : "denied");
            p.put("sms", has(c, Manifest.permission.READ_SMS) ? "granted" : "denied");
            p.put("callLog", has(c, Manifest.permission.READ_CALL_LOG) ? "granted" : "denied");
            p.put("contacts", has(c, Manifest.permission.READ_CONTACTS) ? "granted" : "denied");
            p.put("calendar", has(c, Manifest.permission.READ_CALENDAR) ? "granted" : "denied");
            p.put("accessibility", LockAccessibilityService.instance != null ? "granted" : "denied");
            p.put("screenCapture", ScreenCapture.isActive() ? "granted" : "unknown");
        } catch (Exception ignored) {}
        return p;
    }

    public static boolean notificationAccessGranted(Context c) {
        try {
            String flat = Settings.Secure.getString(c.getContentResolver(),
                    "enabled_notification_listeners");
            if (flat == null) return false;
            ComponentName cn = new ComponentName(c, NotifListener.class);
            for (String s : flat.split(":")) {
                ComponentName n = ComponentName.unflattenFromString(s);
                if (n != null && n.equals(cn)) return true;
            }
        } catch (Exception ignored) {}
        return false;
    }

    // ---------- items ----------
    public static JSONArray notifications(Context c) {
        return NotifStore.list(c);
    }

    public static JSONArray sms(Context c) {
        JSONArray out = new JSONArray();
        if (!has(c, Manifest.permission.READ_SMS)) return out;
        Cursor cur = null;
        try {
            cur = c.getContentResolver().query(Telephony.Sms.Inbox.CONTENT_URI,
                    new String[]{Telephony.Sms._ID, Telephony.Sms.ADDRESS, Telephony.Sms.BODY,
                            Telephony.Sms.DATE, Telephony.Sms.READ},
                    null, null, Telephony.Sms.DATE + " DESC");
            while (cur != null && cur.moveToNext() && out.length() < CAP) {
                out.put(item("sms-" + colLong(cur, Telephony.Sms._ID),
                        col(cur, Telephony.Sms.ADDRESS),
                        colLong(cur, Telephony.Sms.READ) == 1 ? "read" : "unread",
                        col(cur, Telephony.Sms.BODY), null, -1,
                        colLong(cur, Telephony.Sms.DATE)));
            }
        } catch (Exception ignored) {} finally { if (cur != null) cur.close(); }
        return out;
    }

    public static JSONArray calls(Context c) {
        JSONArray out = new JSONArray();
        if (!has(c, Manifest.permission.READ_CALL_LOG)) return out;
        Cursor cur = null;
        try {
            cur = c.getContentResolver().query(CallLog.Calls.CONTENT_URI,
                    new String[]{CallLog.Calls._ID, CallLog.Calls.NUMBER, CallLog.Calls.CACHED_NAME,
                            CallLog.Calls.TYPE, CallLog.Calls.DATE, CallLog.Calls.DURATION},
                    null, null, CallLog.Calls.DATE + " DESC");
            while (cur != null && cur.moveToNext() && out.length() < CAP) {
                long type = colLong(cur, CallLog.Calls.TYPE);
                String typeName = type == CallLog.Calls.INCOMING_TYPE ? "incoming"
                        : type == CallLog.Calls.OUTGOING_TYPE ? "outgoing"
                        : type == CallLog.Calls.MISSED_TYPE ? "missed" : "call";
                String name = col(cur, CallLog.Calls.CACHED_NAME);
                String number = col(cur, CallLog.Calls.NUMBER);
                out.put(item("call-" + colLong(cur, CallLog.Calls._ID),
                        name != null ? name : number,
                        typeName + " · " + colLong(cur, CallLog.Calls.DURATION) + "s",
                        number, null, -1, colLong(cur, CallLog.Calls.DATE)));
            }
        } catch (Exception ignored) {} finally { if (cur != null) cur.close(); }
        return out;
    }

    public static JSONArray contacts(Context c) {
        JSONArray out = new JSONArray();
        if (!has(c, Manifest.permission.READ_CONTACTS)) return out;
        Cursor cur = null;
        try {
            cur = c.getContentResolver().query(
                    ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
                    new String[]{ContactsContract.CommonDataKinds.Phone._ID,
                            ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME,
                            ContactsContract.CommonDataKinds.Phone.NUMBER},
                    null, null, ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME + " ASC");
            while (cur != null && cur.moveToNext() && out.length() < CAP) {
                out.put(item("contact-" + colLong(cur, ContactsContract.CommonDataKinds.Phone._ID),
                        col(cur, ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME),
                        col(cur, ContactsContract.CommonDataKinds.Phone.NUMBER),
                        null, null, -1, 0));
            }
        } catch (Exception ignored) {} finally { if (cur != null) cur.close(); }
        return out;
    }

    public static JSONArray calendar(Context c) {
        JSONArray out = new JSONArray();
        if (!has(c, Manifest.permission.READ_CALENDAR)) return out;
        Cursor cur = null;
        try {
            long now = System.currentTimeMillis();
            cur = c.getContentResolver().query(CalendarContract.Events.CONTENT_URI,
                    new String[]{CalendarContract.Events._ID, CalendarContract.Events.TITLE,
                            CalendarContract.Events.DTSTART, CalendarContract.Events.DTEND,
                            CalendarContract.Events.EVENT_LOCATION, CalendarContract.Events.DESCRIPTION},
                    CalendarContract.Events.DTSTART + " >= ?",
                    new String[]{String.valueOf(now - 86400000L)},
                    CalendarContract.Events.DTSTART + " ASC");
            while (cur != null && cur.moveToNext() && out.length() < CAP) {
                out.put(item("event-" + colLong(cur, CalendarContract.Events._ID),
                        col(cur, CalendarContract.Events.TITLE),
                        col(cur, CalendarContract.Events.EVENT_LOCATION),
                        col(cur, CalendarContract.Events.DESCRIPTION), null, -1,
                        colLong(cur, CalendarContract.Events.DTSTART)));
            }
        } catch (Exception ignored) {} finally { if (cur != null) cur.close(); }
        return out;
    }

    /** MediaStore files/images/videos metadata. externalId = "media-<id>" for download lookup. */
    public static JSONArray files(Context c) {
        JSONArray out = new JSONArray();
        boolean ok = has(c, Manifest.permission.READ_MEDIA_IMAGES)
                || has(c, Manifest.permission.READ_EXTERNAL_STORAGE);
        if (!ok) return out;
        Cursor cur = null;
        try {
            Uri uri = MediaStore.Files.getContentUri("external");
            String[] proj = Build.VERSION.SDK_INT >= 29
                    ? new String[]{MediaStore.Files.FileColumns._ID,
                        MediaStore.Files.FileColumns.DISPLAY_NAME,
                        MediaStore.Files.FileColumns.MIME_TYPE,
                        MediaStore.Files.FileColumns.SIZE,
                        MediaStore.Files.FileColumns.DATE_MODIFIED,
                        MediaStore.Files.FileColumns.RELATIVE_PATH}
                    : new String[]{MediaStore.Files.FileColumns._ID,
                        MediaStore.Files.FileColumns.DISPLAY_NAME,
                        MediaStore.Files.FileColumns.MIME_TYPE,
                        MediaStore.Files.FileColumns.SIZE,
                        MediaStore.Files.FileColumns.DATE_MODIFIED};
            cur = c.getContentResolver().query(uri, proj,
                    MediaStore.Files.FileColumns.MIME_TYPE + " IS NOT NULL",
                    null, MediaStore.Files.FileColumns.DATE_MODIFIED + " DESC");
            while (cur != null && cur.moveToNext() && out.length() < CAP) {
                long id = colLong(cur, MediaStore.Files.FileColumns._ID);
                long modifiedSec = colLong(cur, MediaStore.Files.FileColumns.DATE_MODIFIED);
                String rel = Build.VERSION.SDK_INT >= 29
                        ? col(cur, MediaStore.Files.FileColumns.RELATIVE_PATH) : null;
                out.put(item("media-" + id,
                        col(cur, MediaStore.Files.FileColumns.DISPLAY_NAME),
                        rel,
                        null,
                        col(cur, MediaStore.Files.FileColumns.MIME_TYPE),
                        colLong(cur, MediaStore.Files.FileColumns.SIZE),
                        modifiedSec > 0 ? modifiedSec * 1000L : 0));
            }
        } catch (Exception ignored) {} finally { if (cur != null) cur.close(); }
        return out;
    }

    /** Installed apps (local dashboard only; protocol has no apps kind). */
    public static JSONArray apps(Context c) {
        JSONArray out = new JSONArray();
        try {
            PackageManager pm = c.getPackageManager();
            List<PackageInfo> pkgs = pm.getInstalledPackages(0);
            List<JSONObject> rows = new ArrayList<JSONObject>();
            for (PackageInfo pi : pkgs) {
                ApplicationInfo ai = pi.applicationInfo;
                if (ai == null) continue;
                boolean system = (ai.flags & ApplicationInfo.FLAG_SYSTEM) != 0;
                JSONObject o = new JSONObject();
                o.put("title", String.valueOf(pm.getApplicationLabel(ai)));
                o.put("subtitle", pi.packageName);
                o.put("body", "version " + (pi.versionName == null ? "?" : pi.versionName)
                        + (system ? " · system" : " · user"));
                o.put("externalId", "app-" + pi.packageName);
                rows.add(o);
            }
            Collections.sort(rows, new java.util.Comparator<JSONObject>() {
                public int compare(JSONObject a, JSONObject b) {
                    return a.optString("title").compareToIgnoreCase(b.optString("title"));
                }
            });
            for (JSONObject o : rows) out.put(o);
        } catch (Exception ignored) {}
        return out;
    }

    // ---------- location ----------
    /** Last-known first; if stale/missing, wait up to ~8s for one fresh fix. Blocking: call off UI thread. */
    public static Location location(Context c) {
        if (!has(c, Manifest.permission.ACCESS_FINE_LOCATION)
                && !has(c, Manifest.permission.ACCESS_COARSE_LOCATION)) return null;
        final LocationManager lm = (LocationManager) c.getSystemService(Context.LOCATION_SERVICE);
        if (lm == null) return null;
        Location best = null;
        try {
            List<String> providers = lm.getProviders(true);
            for (String p : providers) {
                try {
                    Location l = lm.getLastKnownLocation(p);
                    if (l != null && (best == null || l.getTime() > best.getTime())) best = l;
                } catch (SecurityException ignored) {}
            }
            if (best != null && System.currentTimeMillis() - best.getTime() < 5 * 60 * 1000L) return best;

            final Location[] fresh = new Location[1];
            final CountDownLatch latch = new CountDownLatch(1);
            final LocationListener listener = new LocationListener() {
                public void onLocationChanged(Location l) { fresh[0] = l; latch.countDown(); }
                public void onStatusChanged(String p, int s, Bundle b) {}
                public void onProviderEnabled(String p) {}
                public void onProviderDisabled(String p) {}
            };
            String provider = lm.isProviderEnabled(LocationManager.GPS_PROVIDER)
                    ? LocationManager.GPS_PROVIDER
                    : lm.isProviderEnabled(LocationManager.NETWORK_PROVIDER)
                    ? LocationManager.NETWORK_PROVIDER : null;
            if (provider != null) {
                final android.os.HandlerThread ht = new android.os.HandlerThread("loc");
                ht.start();
                lm.requestLocationUpdates(provider, 0, 0, listener, ht.getLooper());
                latch.await(8, TimeUnit.SECONDS);
                try { lm.removeUpdates(listener); } catch (Exception ignored) {}
                ht.quitSafely();
                if (fresh[0] != null) return fresh[0];
            }
        } catch (Exception ignored) {}
        return best;
    }

    public static JSONObject locationJson(Context c) {
        JSONObject o = new JSONObject();
        Location l = location(c);
        try {
            if (l == null) {
                o.put("ok", false);
                o.put("note", "location unavailable (permission/GPS off?)");
            } else {
                o.put("ok", true);
                o.put("latitude", l.getLatitude());
                o.put("longitude", l.getLongitude());
                if (l.hasAccuracy()) o.put("accuracyM", (double) l.getAccuracy());
                o.put("itemAt", iso(l.getTime()));
                o.put("mapsUrl", "https://maps.google.com/?q=" + l.getLatitude() + "," + l.getLongitude());
            }
        } catch (Exception ignored) {}
        return o;
    }

    /** Resolve a MediaStore id safely (numeric id only, no path traversal). */
    public static Uri mediaUriForId(long id) {
        return Uri.withAppendedPath(MediaStore.Files.getContentUri("external"), String.valueOf(id));
    }

    public static String[] mediaNameMime(Context c, long id) {
        Cursor cur = null;
        try {
            cur = c.getContentResolver().query(mediaUriForId(id),
                    new String[]{MediaStore.Files.FileColumns.DISPLAY_NAME,
                            MediaStore.Files.FileColumns.MIME_TYPE},
                    null, null, null);
            if (cur != null && cur.moveToFirst()) {
                return new String[]{col(cur, MediaStore.Files.FileColumns.DISPLAY_NAME),
                        col(cur, MediaStore.Files.FileColumns.MIME_TYPE)};
            }
        } catch (Exception ignored) {} finally { if (cur != null) cur.close(); }
        return new String[]{"file-" + id, "application/octet-stream"};
    }
}
