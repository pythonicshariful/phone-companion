package com.shariful.phonecompanion;

import android.content.Context;
import android.content.SharedPreferences;
import java.security.SecureRandom;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

public final class Prefs {
    private static final String NAME = "phone_companion";
    private Prefs() {}

    public static SharedPreferences sp(Context c) {
        return c.getApplicationContext().getSharedPreferences(NAME, Context.MODE_PRIVATE);
    }

    public static String serverUrl(Context c) { return sp(c).getString("serverUrl", ""); }
    public static void setServerUrl(Context c, String v) { sp(c).edit().putString("serverUrl", v == null ? "" : v.trim()).apply(); }

    public static long deviceId(Context c) { return sp(c).getLong("deviceId", 0); }
    public static String token(Context c) { return sp(c).getString("token", ""); }
    public static boolean paired(Context c) { return deviceId(c) > 0 && token(c).length() > 0 && serverUrl(c).length() > 0; }
    public static void setPairing(Context c, long id, String tok) {
        sp(c).edit().putLong("deviceId", id).putString("token", tok).apply();
    }

    public static boolean autoStartEnabled(Context c) { return sp(c).getBoolean("autoStartEnabled", false); }
    public static void setAutoStartEnabled(Context c, boolean v) { sp(c).edit().putBoolean("autoStartEnabled", v).apply(); }

    /** Random 6-digit PIN for the local dashboard, generated once and kept. */
    public static synchronized String pin(Context c) {
        String p = sp(c).getString("localPin", "");
        if (p == null || p.length() != 6) {
            int n = 100000 + new SecureRandom().nextInt(900000);
            p = String.valueOf(n);
            sp(c).edit().putString("localPin", p).apply();
        }
        return p;
    }

    public static void log(Context c, String msg) {
        String t = new SimpleDateFormat("HH:mm:ss", Locale.US).format(new Date());
        sp(c).edit().putString("lastLog", t + " " + msg).apply();
    }
    public static String lastLog(Context c) { return sp(c).getString("lastLog", "—"); }

    public static void setFrameCount(Context c, long n) { sp(c).edit().putLong("frameCount", n).apply(); }
    public static long frameCount(Context c) { return sp(c).getLong("frameCount", 0); }
}
