package com.adgod.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;

/** 清理完成通知：config.md「通知=1」且已授予通知权限时才发。 */
public final class Notifier {

    private Notifier() {}

    private static final String CHANNEL = "adgod_clean";
    private static final int NOTIFICATION_ID = 1001;
    private static volatile boolean channelReady;

    public static boolean enabled(Context c) {
        if (c == null) return false;
        return "1".equals(AdgodScheduler.configValue(RootEnv.read(c, "config.md"), "通知"));
    }

    public static boolean hasPermission(Context c) {
        if (c == null) return false;
        if (Build.VERSION.SDK_INT < 33) return true;
        return c.checkSelfPermission("android.permission.POST_NOTIFICATIONS")
                == PackageManager.PERMISSION_GRANTED;
    }

    public static void maybeNotify(Context c, String title, String text) {
        try {
            if (c == null || !hasPermission(c) || !enabled(c)) return;
            NotificationManager nm =
                    (NotificationManager) c.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm == null || !nm.areNotificationsEnabled()) return;
            if (!channelReady) {
                NotificationChannel ch = new NotificationChannel(
                        CHANNEL, "adgod 清理通知", NotificationManager.IMPORTANCE_LOW);
                nm.createNotificationChannel(ch);
                channelReady = true;
            }
            Notification.Builder b = new Notification.Builder(c, CHANNEL);
            Intent open = new Intent(c, MainActivity.class);
            int flags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE;
            b.setSmallIcon(android.R.drawable.stat_sys_download_done)
                    .setContentTitle(title)
                    .setContentText(text)
                    .setAutoCancel(true)
                    .setContentIntent(PendingIntent.getActivity(c, 7, open, flags));
            nm.notify(NOTIFICATION_ID, b.build());
        } catch (RuntimeException e) {
            android.util.Log.w("adgod", "发送通知失败", e);
        }
    }
}
