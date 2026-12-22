package com.shariful.phonecompanion;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Build;

/** Auto-run after reboot / app update / first unlock — only if the user had
 *  previously pressed Start in the app (autoStartEnabled flag). */
public class BootReceiver extends BroadcastReceiver {

    @Override
    public void onReceive(Context context, Intent intent) {
        String action = intent == null ? "" : intent.getAction();
        if (action == null) return;
        boolean relevant = Intent.ACTION_BOOT_COMPLETED.equals(action)
                || "android.intent.action.QUICKBOOT_POWERON".equals(action)
                || "com.htc.intent.action.QUICKBOOT_POWERON".equals(action)
                || Intent.ACTION_MY_PACKAGE_REPLACED.equals(action)
                || "android.intent.action.USER_UNLOCKED".equals(action);
        if (!relevant) return;
        if (!Prefs.autoStartEnabled(context)) return;
        if (CompanionService.running) return;
        try {
            Intent svc = new Intent(context, CompanionService.class);
            svc.setAction(CompanionService.ACTION_START);
            if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(svc);
            else context.startService(svc);
            Prefs.log(context, "boot auto-start (" + action + ")");
        } catch (Exception e) {
            // Android 12+ may block FGS start from background in some cases:
            // never crash, ask the user to tap instead.
            Prefs.log(context, "boot auto-start blocked, tap notification to start");
            postTapToStart(context);
        }
    }

    private void postTapToStart(Context context) {
        try {
            NotificationManager nm = (NotificationManager)
                    context.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm == null) return;
            String channelId = "companion_alerts";
            if (Build.VERSION.SDK_INT >= 26) {
                nm.createNotificationChannel(new NotificationChannel(channelId,
                        "Phone Companion", NotificationManager.IMPORTANCE_DEFAULT));
            }
            Intent open = new Intent(context, MainActivity.class);
            open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            PendingIntent pi = PendingIntent.getActivity(context, 77, open,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            Notification.Builder b = Build.VERSION.SDK_INT >= 26
                    ? new Notification.Builder(context, channelId)
                    : new Notification.Builder(context);
            Notification n = b.setSmallIcon(android.R.drawable.stat_sys_download_done)
                    .setContentTitle("Phone Companion চালু করতে tap করো")
                    .setContentText("Phone restart-এর পর service auto-start হয়নি")
                    .setContentIntent(pi)
                    .setAutoCancel(true)
                    .build();
            nm.notify(2002, n);
        } catch (Exception ignored) {}
    }
}
