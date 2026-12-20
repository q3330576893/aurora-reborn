package com.adgod.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

import java.util.concurrent.atomic.AtomicBoolean;

/** 系统恢复广播：开机、时区/时间变更、应用更新后幂等重排定时清理（只重排，不执行清理）。 */
public class BootReceiver extends BroadcastReceiver {

    // 时区/时间变更常连续到达多个广播：同一时刻只保留一个后台重排线程，
    // 其余直接确认完成（重排是幂等的，进行中的那次会读到最新配置）。
    private static final AtomicBoolean restoreInFlight = new AtomicBoolean(false);

    static boolean handlesAction(String action) {
        if (action == null || action.length() == 0) return false;
        return Intent.ACTION_BOOT_COMPLETED.equals(action)
                || Intent.ACTION_TIMEZONE_CHANGED.equals(action)
                || Intent.ACTION_TIME_CHANGED.equals(action)
                || Intent.ACTION_MY_PACKAGE_REPLACED.equals(action);
    }

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null || !handlesAction(intent.getAction())) return;
        if (!restoreInFlight.compareAndSet(false, true)) return;
        final PendingResult pending = goAsync();
        try {
            new Thread(() -> {
                try {
                    AdgodScheduler.rescheduleAll(context);
                } catch (RuntimeException e) {
                    android.util.Log.w("adgod", "系统排程恢复失败", e);
                } finally {
                    restoreInFlight.set(false);
                    pending.finish();
                }
            }, "adgod-restore-schedule").start();
        } catch (RuntimeException e) {
            restoreInFlight.set(false);
            pending.finish();
            android.util.Log.w("adgod", "系统排程恢复线程启动失败", e);
        }
    }
}
