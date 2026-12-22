package com.shariful.phonecompanion;

import android.app.Notification;
import android.content.pm.PackageManager;
import android.os.Bundle;
import android.service.notification.NotificationListenerService;
import android.service.notification.StatusBarNotification;
import org.json.JSONObject;

public class NotifListener extends NotificationListenerService {

    @Override
    public void onNotificationPosted(StatusBarNotification sbn) {
        try {
            if (sbn == null) return;
            if (getPackageName().equals(sbn.getPackageName())) return; // skip our own
            Notification n = sbn.getNotification();
            Bundle ex = n == null ? null : n.extras;
            String title = ex == null ? null : str(ex.getCharSequence(Notification.EXTRA_TITLE));
            String text = ex == null ? null : str(ex.getCharSequence(Notification.EXTRA_TEXT));
            String big = ex == null ? null : str(ex.getCharSequence(Notification.EXTRA_BIG_TEXT));
            String app = appLabel(sbn.getPackageName());
            JSONObject item = new JSONObject();
            item.put("externalId", "notif-" + sbn.getKey().hashCode() + "-" + sbn.getPostTime());
            item.put("title", title != null ? title : app);
            item.put("subtitle", app);
            String body = big != null ? big : text;
            if (body != null) item.put("body", body);
            item.put("itemAt", Collectors.iso(sbn.getPostTime()));
            NotifStore.add(this, item);
        } catch (Exception ignored) {}
    }

    @Override
    public void onListenerConnected() {
        try {
            StatusBarNotification[] active = getActiveNotifications();
            if (active != null) {
                for (StatusBarNotification sbn : active) onNotificationPosted(sbn);
            }
        } catch (Exception ignored) {}
    }

    private String appLabel(String pkg) {
        try {
            PackageManager pm = getPackageManager();
            return String.valueOf(pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0)));
        } catch (Exception e) {
            return pkg;
        }
    }

    private static String str(CharSequence cs) {
        return cs == null ? null : cs.toString();
    }
}
