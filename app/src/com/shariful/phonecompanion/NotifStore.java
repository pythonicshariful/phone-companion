package com.shariful.phonecompanion;

import android.content.Context;
import org.json.JSONArray;
import org.json.JSONObject;

/** Last 100 notifications, kept in SharedPreferences as a JSON array. */
public final class NotifStore {
    private NotifStore() {}

    public static synchronized void add(Context c, JSONObject item) {
        try {
            JSONArray arr = list(c);
            // de-dupe by externalId
            String id = item.optString("externalId", "");
            JSONArray kept = new JSONArray();
            kept.put(item);
            for (int i = 0; i < arr.length() && kept.length() < 100; i++) {
                JSONObject o = arr.optJSONObject(i);
                if (o == null) continue;
                if (id.length() > 0 && id.equals(o.optString("externalId", ""))) continue;
                kept.put(o);
            }
            Prefs.sp(c).edit().putString("notifications", kept.toString()).apply();
        } catch (Exception ignored) {}
    }

    public static synchronized JSONArray list(Context c) {
        try {
            String s = Prefs.sp(c).getString("notifications", "[]");
            return new JSONArray(s == null ? "[]" : s);
        } catch (Exception e) {
            return new JSONArray();
        }
    }
}
