package com.shariful.phonecompanion;

import android.content.Context;
import org.json.JSONObject;
import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** POSTs {action, args} to <serverUrl>/actions . No endpoint is invented:
 *  the server URL is whatever the user typed in the app. */
public final class Api {
    private Api() {}

    public static String endpoint(String serverUrl) {
        String u = serverUrl == null ? "" : serverUrl.trim();
        while (u.endsWith("/")) u = u.substring(0, u.length() - 1);
        if (u.endsWith("/actions")) return u;
        return u + "/actions";
    }

    public static JSONObject call(Context ctx, String action, JSONObject args) throws Exception {
        String url = endpoint(Prefs.serverUrl(ctx));
        JSONObject body = new JSONObject();
        body.put("action", action);
        body.put("args", args);
        byte[] payload = body.toString().getBytes(StandardCharsets.UTF_8);

        HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
        conn.setRequestMethod("POST");
        conn.setConnectTimeout(15000);
        conn.setReadTimeout(30000);
        conn.setDoOutput(true);
        conn.setRequestProperty("Content-Type", "application/json");
        OutputStream os = conn.getOutputStream();
        os.write(payload);
        os.close();

        int code = conn.getResponseCode();
        InputStream is = code >= 200 && code < 300 ? conn.getInputStream() : conn.getErrorStream();
        StringBuilder sb = new StringBuilder();
        if (is != null) {
            BufferedReader br = new BufferedReader(new InputStreamReader(is, StandardCharsets.UTF_8));
            String line;
            while ((line = br.readLine()) != null) sb.append(line);
            br.close();
        }
        conn.disconnect();
        String text = sb.toString().trim();
        if (code < 200 || code >= 300) {
            throw new Exception("HTTP " + code + (text.length() > 0 ? ": " + truncate(text) : ""));
        }
        if (text.length() == 0) return new JSONObject().put("ok", true);
        JSONObject json = new JSONObject(text);
        // Tolerate common envelopes: {result:{...}} or {data:{...}}
        JSONObject inner = json.optJSONObject("result");
        if (inner != null) return inner;
        inner = json.optJSONObject("data");
        if (inner != null && !json.has("deviceId") && !json.has("commands")) return inner;
        return json;
    }

    /** args pre-filled with deviceId + token for paired calls. Token is never logged. */
    public static JSONObject authArgs(Context ctx) throws Exception {
        JSONObject a = new JSONObject();
        a.put("deviceId", Prefs.deviceId(ctx));
        a.put("token", Prefs.token(ctx));
        return a;
    }

    private static String truncate(String s) { return s.length() > 200 ? s.substring(0, 200) : s; }
}
