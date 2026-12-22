package com.shariful.phonecompanion;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import org.json.JSONObject;
import java.util.ArrayList;
import java.util.List;

/** Programmatic UI (no AndroidX). Bengali labels, explicit permissions. */
public class MainActivity extends Activity {
    private EditText serverField;
    private EditText codeField;
    private TextView statusView;
    private Handler handler;
    private final Runnable refresher = new Runnable() {
        @Override public void run() {
            refreshStatus();
            handler.postDelayed(this, 2000);
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        handler = new Handler(Looper.getMainLooper());

        ScrollView scroll = new ScrollView(this);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(16);
        root.setPadding(pad, pad, pad, pad);
        scroll.addView(root);

        root.addView(title("📱 Phone Companion"));
        root.addView(label("তোমার নিজের ফোনের তথ্য তোমার website / local dashboard-এ দেখার app। "
                + "Service চললে notification সবসময় দেখা যাবে — কিছুই লুকানো নয়।"));

        root.addView(section("১) Server pairing (website)"));
        root.addView(label("Server URL (যেমন http://192.168.1.10:8787 বা https://তোমার-server)। "
                + "App ওই ঠিকানায় /actions-এ তথ্য পাঠাবে।"));
        serverField = new EditText(this);
        serverField.setHint("http://192.168.1.10:8787");
        serverField.setText(Prefs.serverUrl(this));
        serverField.setSingleLine(true);
        root.addView(serverField);

        root.addView(label("Pairing code (website-এর Setup ট্যাব থেকে ৬ সংখ্যার code):"));
        codeField = new EditText(this);
        codeField.setHint("123456");
        codeField.setSingleLine(true);
        root.addView(codeField);

        root.addView(button("Pair করো", new View.OnClickListener() {
            @Override public void onClick(View v) { pair(); }
        }));

        root.addView(section("২) Service"));
        root.addView(button("▶ Start service (auto-start on)", new View.OnClickListener() {
            @Override public void onClick(View v) {
                Prefs.setServerUrl(MainActivity.this, serverField.getText().toString());
                Prefs.setAutoStartEnabled(MainActivity.this, true);
                CompanionService.startService(MainActivity.this, CompanionService.ACTION_START);
                toast("Service চালু হচ্ছে — restart-এর পরও auto-run হবে");
                refreshStatus();
            }
        }));
        root.addView(button("⏹ Stop service (auto-start off)", new View.OnClickListener() {
            @Override public void onClick(View v) {
                CompanionService.startService(MainActivity.this, CompanionService.ACTION_STOP);
                toast("Service বন্ধ");
                refreshStatus();
            }
        }));
        root.addView(button("🔄 Sync now", new View.OnClickListener() {
            @Override public void onClick(View v) {
                Prefs.setServerUrl(MainActivity.this, serverField.getText().toString());
                Prefs.setAutoStartEnabled(MainActivity.this, true);
                CompanionService.startService(MainActivity.this, CompanionService.ACTION_SYNC);
                toast("Sync শুরু");
            }
        }));

        root.addView(section("৩) Permission সব দাও"));
        root.addView(button("সব runtime permission দাও (SMS, call, contacts, calendar, photo, location…)",
                new View.OnClickListener() {
                    @Override public void onClick(View v) { requestRuntimePermissions(); }
                }));
        root.addView(button("Notification access চালু করো (Settings খুলবে)",
                new View.OnClickListener() {
                    @Override public void onClick(View v) {
                        openSettings(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS);
                    }
                }));
        root.addView(button("Accessibility চালু করো — শুধু lock command-এর জন্য",
                new View.OnClickListener() {
                    @Override public void onClick(View v) {
                        openSettings(Settings.ACTION_ACCESSIBILITY_SETTINGS);
                    }
                }));
        root.addView(button("Battery optimization বন্ধ করো (background-এ চলার জন্য)",
                new View.OnClickListener() {
                    @Override public void onClick(View v) { requestBatteryExemption(); }
                }));
        root.addView(button("App settings খুলো (realme Auto-launch এখান থেকে)",
                new View.OnClickListener() {
                    @Override public void onClick(View v) {
                        try {
                            Intent i = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                                    Uri.parse("package:" + getPackageName()));
                            startActivity(i);
                        } catch (Exception e) { toast(e.getMessage()); }
                    }
                }));

        root.addView(section("৪) Live screen"));
        root.addView(label("প্রতিবার consent চাইবে — এটা Android-এর নিয়ম, এড়ানো যায় না।"));
        root.addView(button("🖥 Live screen চালু করো", new View.OnClickListener() {
            @Override public void onClick(View v) {
                Prefs.setAutoStartEnabled(MainActivity.this, true);
                CompanionService.startService(MainActivity.this, CompanionService.ACTION_START);
                startActivity(new Intent(MainActivity.this, ConsentActivity.class));
            }
        }));
        root.addView(button("Live screen বন্ধ করো", new View.OnClickListener() {
            @Override public void onClick(View v) {
                CompanionService.startService(MainActivity.this, CompanionService.ACTION_SCREEN_OFF);
            }
        }));

        root.addView(section("অবস্থা"));
        statusView = label("—");
        statusView.setTextIsSelectable(true);
        root.addView(statusView);

        setContentView(scroll);
    }

    @Override
    protected void onResume() {
        super.onResume();
        handler.post(refresher);
    }

    @Override
    protected void onPause() {
        super.onPause();
        handler.removeCallbacks(refresher);
        Prefs.setServerUrl(this, serverField.getText().toString());
    }

    private void refreshStatus() {
        if (statusView == null) return;
        String ip = Collectors.wifiIp(this);
        StringBuilder sb = new StringBuilder();
        sb.append("Paired: ").append(Prefs.paired(this)
                ? "হ্যাঁ (deviceId " + Prefs.deviceId(this) + ")" : "না").append("\n");
        sb.append("Service: ").append(CompanionService.running ? "চলছে" : "বন্ধ")
                .append(" · Auto-start (restart-এর পর): ")
                .append(Prefs.autoStartEnabled(this) ? "ON" : "OFF").append("\n");
        sb.append("Local dashboard (একই Wi-Fi): ");
        if (ip != null) {
            sb.append("http://").append(ip).append(":").append(LocalServer.PORT)
                    .append("/?pin=").append(Prefs.pin(this));
        } else {
            sb.append("Wi-Fi IP পাওয়া যায়নি (Wi-Fi চালু করো), port ")
                    .append(LocalServer.PORT).append(", PIN ").append(Prefs.pin(this));
        }
        sb.append("\nPIN: ").append(Prefs.pin(this)).append("\n");
        sb.append("Live screen: ").append(ScreenCapture.isActive()
                ? "চলছে (" + ScreenCapture.frameCount() + " frame)" : "বন্ধ").append("\n");
        sb.append("Notification access: ")
                .append(Collectors.notificationAccessGranted(this) ? "ON" : "OFF").append("\n");
        sb.append("Accessibility (lock): ")
                .append(LockAccessibilityService.instance != null ? "ON" : "OFF").append("\n");
        sb.append("শেষ log: ").append(Prefs.lastLog(this));
        statusView.setText(sb.toString());
    }

    private void pair() {
        final String server = serverField.getText().toString().trim();
        final String code = codeField.getText().toString().trim();
        if (server.length() == 0) { toast("আগে Server URL দাও"); return; }
        if (code.length() != 6) { toast("Pairing code ৬ সংখ্যার হতে হবে"); return; }
        Prefs.setServerUrl(this, server);
        toast("Pairing হচ্ছে…");
        new Thread(new Runnable() {
            @Override public void run() {
                try {
                    JSONObject args = new JSONObject();
                    args.put("code", code);
                    args.put("deviceName", Build.MODEL);
                    args.put("model", Build.MANUFACTURER + " " + Build.MODEL);
                    args.put("androidVersion", Build.VERSION.RELEASE);
                    args.put("appVersion", "1.0");
                    JSONObject res = Api.call(MainActivity.this, "pairdevice", args);
                    long deviceId = res.optLong("deviceId", 0);
                    String token = res.optString("deviceToken", "");
                    if (token.length() == 0) token = res.optString("token", "");
                    if (deviceId <= 0 || token.length() == 0) {
                        throw new Exception("server pairing উত্তর দেয়নি: " + res.toString());
                    }
                    Prefs.setPairing(MainActivity.this, deviceId, token);
                    Prefs.setAutoStartEnabled(MainActivity.this, true);
                    Prefs.log(MainActivity.this, "paired, deviceId " + deviceId);
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            toast("✅ Paired! Service চালু হচ্ছে");
                            CompanionService.startService(MainActivity.this,
                                    CompanionService.ACTION_SYNC);
                            refreshStatus();
                        }
                    });
                } catch (final Exception e) {
                    Prefs.log(MainActivity.this, "pairing failed: " + e.getMessage());
                    runOnUiThread(new Runnable() {
                        @Override public void run() {
                            toast("Pairing ব্যর্থ: " + e.getMessage());
                            refreshStatus();
                        }
                    });
                }
            }
        }).start();
    }

    private void requestRuntimePermissions() {
        List<String> perms = new ArrayList<String>();
        perms.add(Manifest.permission.READ_SMS);
        perms.add(Manifest.permission.READ_CALL_LOG);
        perms.add(Manifest.permission.READ_CONTACTS);
        perms.add(Manifest.permission.READ_CALENDAR);
        perms.add(Manifest.permission.ACCESS_FINE_LOCATION);
        perms.add(Manifest.permission.ACCESS_COARSE_LOCATION);
        if (Build.VERSION.SDK_INT >= 33) {
            perms.add(Manifest.permission.READ_MEDIA_IMAGES);
            perms.add(Manifest.permission.READ_MEDIA_VIDEO);
            perms.add(Manifest.permission.READ_MEDIA_AUDIO);
            perms.add(Manifest.permission.POST_NOTIFICATIONS);
        } else {
            perms.add(Manifest.permission.READ_EXTERNAL_STORAGE);
        }
        List<String> missing = new ArrayList<String>();
        for (String p : perms) {
            if (checkSelfPermission(p) != PackageManager.PERMISSION_GRANTED) missing.add(p);
        }
        if (missing.isEmpty()) {
            toast("সব runtime permission ইতিমধ্যে দেওয়া আছে");
            return;
        }
        requestPermissions(missing.toArray(new String[0]), 100);
    }

    private void requestBatteryExemption() {
        try {
            PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
            if (pm != null && pm.isIgnoringBatteryOptimizations(getPackageName())) {
                toast("Battery optimization ইতিমধ্যে বন্ধ আছে এই app-এর জন্য");
                return;
            }
            Intent i = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                    Uri.parse("package:" + getPackageName()));
            startActivity(i);
        } catch (Exception e) {
            openSettings(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS);
        }
    }

    private void openSettings(String action) {
        try {
            startActivity(new Intent(action));
        } catch (Exception e) {
            toast("Settings খোলা গেল না: " + e.getMessage());
        }
    }

    // ---------- tiny UI helpers ----------
    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private TextView title(String text) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextSize(22);
        t.setPadding(0, 0, 0, dp(8));
        return t;
    }

    private TextView section(String text) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextSize(17);
        t.setPadding(0, dp(20), 0, dp(6));
        return t;
    }

    private TextView label(String text) {
        TextView t = new TextView(this);
        t.setText(text);
        t.setTextSize(14);
        t.setPadding(0, dp(4), 0, dp(4));
        return t;
    }

    private Button button(String text, View.OnClickListener listener) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setOnClickListener(listener);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.setMargins(0, dp(4), 0, dp(4));
        b.setLayoutParams(lp);
        return b;
    }

    private void toast(String msg) {
        Toast.makeText(this, msg, Toast.LENGTH_LONG).show();
    }
}
