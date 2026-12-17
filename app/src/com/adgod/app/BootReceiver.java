package com.adgod.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** 系统恢复广播：开机、时区/时间变更、应用更新后幂等重排定时清理（只重排，不执行清理）。 */
public class BootReceiver extends BroadcastReceiver {

    static boolean handlesAction(String action) {
        return Intent.ACTION_BOOT_COMPLETED.equals(action)
                || Intent.ACTION_TIMEZONE_CHANGED.equals(action)
                || Intent.ACTION_TIME_CHANGED.equals(action)
                || Intent.ACTION_MY_PACKAGE_REPLACED.equals(action);
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null || !handlesAction(intent.getAction())) return;
        final PendingResult pending = goAsync();
        new Thread(() -> {
            try {
                AdgodScheduler.rescheduleAll(context);
            } catch (RuntimeException e) {
                android.util.Log.w("adgod", "系统排程恢复失败", e);
            } finally {
                pending.finish();
            }
        }, "adgod-restore-schedule").start();
    }
}
