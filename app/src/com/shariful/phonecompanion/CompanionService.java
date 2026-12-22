package com.shariful.phonecompanion;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.location.Location;
import android.media.AudioManager;
import android.media.Ringtone;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.os.VibrationEffect;
import android.os.Vibrator;
import org.json.JSONArray;
import org.json.JSONObject;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Visible foreground service: persistent notification, local dashboard,
 *  ~60s status report + command poll when paired. Nothing is hidden. */
public class CompanionService extends Service {
    public static final String ACTION_START = "com.shariful.phonecompanion.START";
    public static final String ACTION_STOP = "com.shariful.phonecompanion.STOP";
    public static final String ACTION_SYNC = "com.shariful.phonecompanion.SYNC";
    public static final String ACTION_SCREEN_ON = "com.shariful.phonecompanion.SCREEN_ON";
    public static final String ACTION_SCREEN_OFF = "com.shariful.phonecompanion.SCREEN_OFF";

    private static final int NOTIF_ID = 1001;
    private static final int CONSENT_NOTIF_ID = 1002;
    private static final String CHANNEL = "companion_service";
    private static final String ALERT_CHANNEL = "companion_alerts";

    public static volatile boolean running = false;

    private LocalServer localServer;
    private Handler handler;
    private ExecutorService net;
    private Ringtone ringtone;
    private boolean foregroundStarted = false;

    private final Runnable tick = new Runnable() {
        @Override public void run() {
            syncAndPoll();
            if (handler != null && running) handler.postDelayed(this, 60000);
        }
    };

    @Override
    public void onCreate() {
        super.onCreate();
        running = true;
        handler = new Handler(Looper.getMainLooper());
        net = Executors.newSingleThreadExecutor();
        createChannels();
        startForegroundWithType(false);
        localServer = new LocalServer(this);
        localServer.start();
        handler.post(tick);
        Prefs.log(this, "service started");
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? ACTION_START : intent.getAction();
        if (action == null) action = ACTION_START;
        if (!foregroundStarted) startForegroundWithType(false);

        if (ACTION_STOP.equals(action)) {
            Prefs.setAutoStartEnabled(this, false);
            ScreenCapture.stop();
            stopRing();
            Prefs.log(this, "service stopped by user (auto-start off)");
            stopSelf();
            return START_NOT_STICKY;
        } else if (ACTION_SYNC.equals(action)) {
            syncAndPoll();
        } else if (ACTION_SCREEN_ON.equals(action)) {
            int resultCode = intent.getIntExtra("resultCode", 0);
            Intent data = intent.getParcelableExtra("data");
            if (data != null) {
                // Android 14: FGS must carry mediaProjection type before capture.
                startForegroundWithType(true);
                ScreenCapture.start(this, resultCode, data);
            }
        } else if (ACTION_SCREEN_OFF.equals(action)) {
            ScreenCapture.stop();
            startForegroundWithType(false);
            Prefs.log(this, "screen capture stopped");
        }
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        if (handler != null) handler.removeCallbacks(tick);
        if (localServer != null) localServer.stop();
        ScreenCapture.stop();
        stopRing();
        if (net != null) net.shutdownNow();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }

    // ---------- foreground notification ----------
    private void createChannels() {
        if (Build.VERSION.SDK_INT < 26) return;
        NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        if (nm == null) return;
        NotificationChannel ch = new NotificationChannel(CHANNEL,
                "Phone Companion service", NotificationManager.IMPORTANCE_LOW);
        ch.setDescription("Phone Companion চলছে — এই notification সবসময় দেখা যাবে");
        nm.createNotificationChannel(ch);
        nm.createNotificationChannel(new NotificationChannel(ALERT_CHANNEL,
                "Phone Companion alerts", NotificationManager.IMPORTANCE_DEFAULT));
    }

    private Notification buildNotification() {
        Intent open = new Intent(this, MainActivity.class);
        open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent openPi = PendingIntent.getActivity(this, 1, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Intent stop = new Intent(this, CompanionService.class);
        stop.setAction(ACTION_STOP);
        PendingIntent stopPi = PendingIntent.getService(this, 2, stop,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        String ip = Collectors.wifiIp(this);
        String text = ip != null
                ? "Local dashboard: http://" + ip + ":" + LocalServer.PORT + "  PIN " + Prefs.pin(this)
                : "Local dashboard port " + LocalServer.PORT + "  PIN " + Prefs.pin(this);
        Notification.Builder b = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, CHANNEL)
                : new Notification.Builder(this);
        return b.setSmallIcon(android.R.drawable.stat_sys_upload_done)
                .setContentTitle("Phone Companion চলছে")
                .setContentText(text)
                .setContentIntent(openPi)
                .setOngoing(true)
                .addAction(android.R.drawable.ic_menu_close_clear_cancel, "Stop", stopPi)
                .build();
    }

    private void startForegroundWithType(boolean mediaProjection) {
        try {
            Notification n = buildNotification();
            if (Build.VERSION.SDK_INT >= 29) {
                int type = ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC;
                if (mediaProjection) type |= ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION;
                startForeground(NOTIF_ID, n, type);
            } else {
                startForeground(NOTIF_ID, n);
            }
            foregroundStarted = true;
        } catch (Exception e) {
            Prefs.log(this, "startForeground failed: " + e.getMessage());
            // Fall back to plain startForeground so the service still shows.
            try {
                startForeground(NOTIF_ID, buildNotification());
                foregroundStarted = true;
            } catch (Exception ignored) {}
        }
    }

    // ---------- sync + commands ----------
    public void syncAndPoll() {
        if (net == null) return;
        net.execute(new Runnable() {
            @Override public void run() {
                PowerManager.WakeLock wl = null;
                try {
                    PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
                    if (pm != null) {
                        wl = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "PhoneCompanion:sync");
                        wl.acquire(60000);
                    }
                    if (!Prefs.paired(CompanionService.this)) {
                        Prefs.log(CompanionService.this,
                                "local dashboard only (not paired with a server yet)");
                        return;
                    }
                    reportStatus();
                    pollCommands();
                } catch (Exception e) {
                    Prefs.log(CompanionService.this, "sync error: " + e.getMessage());
                } finally {
                    try { if (wl != null && wl.isHeld()) wl.release(); } catch (Exception ignored) {}
                }
            }
        });
    }

    private void reportStatus() throws Exception {
        JSONObject st = Collectors.statusJson(this);
        JSONObject args = Api.authArgs(this);
        copyIfPresent(st, args, "batteryPercent");
        copyIfPresent(st, args, "charging");
        copyIfPresent(st, args, "storageUsedGb");
        copyIfPresent(st, args, "storageTotalGb");
        copyIfPresent(st, args, "network");
        copyIfPresent(st, args, "androidVersion");
        copyIfPresent(st, args, "appVersion");
        args.put("permissions", Collectors.permissionsJson(this));
        Api.call(this, "reportstatus", args);
        Prefs.log(this, "status reported");
    }

    private static void copyIfPresent(JSONObject from, JSONObject to, String key) throws Exception {
        if (from.has(key)) to.put(key, from.get(key));
    }

    private void reportItems(String kind, JSONArray items) throws Exception {
        if (items == null || items.length() == 0) return;
        // protocol: 1-200 items per call
        for (int start = 0; start < items.length(); start += 200) {
            JSONArray chunk = new JSONArray();
            for (int i = start; i < Math.min(start + 200, items.length()); i++) {
                chunk.put(items.get(i));
            }
            JSONObject args = Api.authArgs(this);
            args.put("kind", kind);
            args.put("items", chunk);
            Api.call(this, "reportitems", args);
        }
        Prefs.log(this, "reported " + items.length() + " " + kind + " items");
    }

    private void reportLocation() throws Exception {
        Location l = Collectors.location(this);
        if (l == null) throw new Exception("location unavailable");
        JSONObject args = Api.authArgs(this);
        args.put("latitude", l.getLatitude());
        args.put("longitude", l.getLongitude());
        if (l.hasAccuracy()) args.put("accuracyM", (double) l.getAccuracy());
        Api.call(this, "reportlocation", args);
        Prefs.log(this, "location reported");
    }

    private void pollCommands() {
        try {
            JSONObject res = Api.call(this, "pollcommands", Api.authArgs(this));
            JSONArray commands = res.optJSONArray("commands");
            if (commands == null || commands.length() == 0) return;
            for (int i = 0; i < commands.length(); i++) {
                JSONObject cmd = commands.optJSONObject(i);
                if (cmd == null) continue;
                long id = cmd.optLong("id", -1);
                String type = cmd.optString("type", "");
                String error = null;
                try {
                    executeCommand(type);
                } catch (Exception e) {
                    error = e.getMessage() == null ? "failed" : e.getMessage();
                }
                try {
                    JSONObject ack = Api.authArgs(this);
                    ack.put("commandId", id);
                    ack.put("status", error == null ? "done" : "failed");
                    if (error != null) ack.put("note", error);
                    Api.call(this, "ackcommand", ack);
                } catch (Exception e) {
                    Prefs.log(this, "ack failed for " + type + ": " + e.getMessage());
                }
            }
        } catch (Exception e) {
            Prefs.log(this, "poll error: " + e.getMessage());
        }
    }

    private void executeCommand(String type) throws Exception {
        if ("ring".equals(type)) {
            ring();
        } else if ("lock".equals(type)) {
            if (!LockAccessibilityService.lock()) {
                throw new Exception("accessibility lock not enabled");
            }
        } else if ("locate".equals(type)) {
            reportLocation();
        } else if ("sync_notifications".equals(type)) {
            reportItems("notification", Collectors.notifications(this));
        } else if ("sync_files".equals(type)) {
            reportItems("file", Collectors.files(this));
        } else if ("sync_messages".equals(type)) {
            reportItems("sms", Collectors.sms(this));
            reportItems("call", Collectors.calls(this));
        } else if ("sync_contacts".equals(type)) {
            reportItems("contact", Collectors.contacts(this));
            reportItems("event", Collectors.calendar(this));
        } else if ("start_screen".equals(type)) {
            postConsentNotification();
        } else if ("stop_screen".equals(type)) {
            ScreenCapture.stop();
            startForegroundWithType(false);
        } else if ("screenshot".equals(type)) {
            if (!ScreenCapture.sendScreenshotNow(this)) {
                throw new Exception("no active screen capture session; start_screen + consent first");
            }
        } else {
            throw new Exception("unknown command type: " + type);
        }
        Prefs.log(this, "command done: " + type);
    }

    private void postConsentNotification() {
        try {
            NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
            if (nm == null) return;
            Intent consent = new Intent(this, ConsentActivity.class);
            consent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            PendingIntent pi = PendingIntent.getActivity(this, 3, consent,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            Notification.Builder b = Build.VERSION.SDK_INT >= 26
                    ? new Notification.Builder(this, ALERT_CHANNEL)
                    : new Notification.Builder(this);
            Notification n = b.setSmallIcon(android.R.drawable.ic_menu_view)
                    .setContentTitle("Live screen চালু করতে tap করো")
                    .setContentText("Website থেকে live screen চাওয়া হয়েছে — consent ছাড়া চালু হবে না")
                    .setContentIntent(pi)
                    .setAutoCancel(true)
                    .build();
            nm.notify(CONSENT_NOTIF_ID, n);
        } catch (Exception e) {
            Prefs.log(this, "consent notification failed: " + e.getMessage());
        }
    }

    private void ring() {
        handler.post(new Runnable() {
            @Override public void run() {
                try {
                    stopRing();
                    AudioManager am = (AudioManager) getSystemService(AUDIO_SERVICE);
                    if (am != null) {
                        int max = am.getStreamMaxVolume(AudioManager.STREAM_ALARM);
                        am.setStreamVolume(AudioManager.STREAM_ALARM, max, 0);
                    }
                    Uri uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM);
                    if (uri == null) uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE);
                    ringtone = RingtoneManager.getRingtone(CompanionService.this, uri);
                    if (ringtone != null) {
                        if (Build.VERSION.SDK_INT >= 28) {
                            ringtone.setAudioAttributes(new android.media.AudioAttributes.Builder()
                                    .setUsage(android.media.AudioAttributes.USAGE_ALARM)
                                    .setContentType(android.media.AudioAttributes.CONTENT_TYPE_SONIFICATION)
                                    .build());
                        }
                        ringtone.play();
                    }
                    Vibrator v = (Vibrator) getSystemService(VIBRATOR_SERVICE);
                    if (v != null) {
                        if (Build.VERSION.SDK_INT >= 26) {
                            v.vibrate(VibrationEffect.createWaveform(
                                    new long[]{0, 500, 300, 500, 300, 500}, -1));
                        } else {
                            v.vibrate(1500);
                        }
                    }
                    handler.postDelayed(new Runnable() {
                        @Override public void run() { stopRing(); }
                    }, 15000);
                } catch (Exception e) {
                    Prefs.log(CompanionService.this, "ring failed: " + e.getMessage());
                }
            }
        });
    }

    private void stopRing() {
        try { if (ringtone != null && ringtone.isPlaying()) ringtone.stop(); } catch (Exception ignored) {}
        ringtone = null;
    }

    public static void startService(Context ctx, String action) {
        Intent svc = new Intent(ctx, CompanionService.class);
        svc.setAction(action);
        if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(svc);
        else ctx.startService(svc);
    }
}
