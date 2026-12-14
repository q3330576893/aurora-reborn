package com.adgod.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** 开机后恢复定时清理排程（闹钟重启即失效）。 */
public class BootReceiver extends BroadcastReceiver {

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent != null && Intent.ACTION_BOOT_COMPLETED.equals(intent.getAction())) {
            final PendingResult pending = goAsync();
            new Thread(() -> {
                try {
                    AdgodScheduler.rescheduleAll(context);
                } catch (RuntimeException e) {
                    android.util.Log.w("adgod", "开机排程失败", e);
                } finally {
                    pending.finish();
                }
            }, "adgod-boot").start();
        }
    }
}
