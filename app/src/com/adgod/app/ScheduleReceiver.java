package com.adgod.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.PowerManager;

/** 定时任务到点执行：后台线程跑 root 清理，完成后通知；配置失败/排程失败显式提示。 */
public class ScheduleReceiver extends BroadcastReceiver {

    /** 任务 id → 显示名，避免 titleOf 每次线性扫描 Cleaner.TASKS。 */
    private static final java.util.Map<String, String> TASK_TITLES =
            new java.util.HashMap<String, String>();
    static {
        for (String[] t : Cleaner.TASKS) TASK_TITLES.put(t[0], t[1]);
    }

    /** 单次定时任务最长执行时间（与 Cleaner 超时上限一致），唤醒锁以此兜底自动释放。 */
    private static final long WAKE_LOCK_TIMEOUT_MS = 15L * 60L * 1000L;

    /** 任务执行期间持有 partial wake lock，避免 Doze 下 CPU 休眠打断长时间清理。 */
    private static PowerManager.WakeLock acquireWakeLock(Context context, String id) {
        try {
            PowerManager pm = (PowerManager) context.getSystemService(Context.POWER_SERVICE);
            if (pm == null) return null;
            PowerManager.WakeLock lock = pm.newWakeLock(
                    PowerManager.PARTIAL_WAKE_LOCK, "adgod:schedule-" + id);
            lock.setReferenceCounted(false);
            lock.acquire(WAKE_LOCK_TIMEOUT_MS);
            return lock;
        } catch (RuntimeException e) {
            android.util.Log.w("adgod", "定时任务唤醒锁获取失败：" + id, e);
            return null;
        }
    }

    @Override
    public void onReceive(final Context context, Intent intent) {
        if (intent == null || !AdgodScheduler.ACTION.equals(intent.getAction())) return;
        final String id = intent.getStringExtra(AdgodScheduler.EXTRA_TASK_ID);
        if (id == null || id.length() == 0) return;
        final int retryAttempt = intent.getIntExtra(AdgodScheduler.EXTRA_RETRY, 0);
        final PendingResult pending = goAsync();
        new Thread(new Runnable() {
            public void run() {
                PowerManager.WakeLock wakeLock = null;
                try {
                    wakeLock = acquireWakeLock(context, id);
                    int status = AdgodScheduler.onAlarm(context, id, retryAttempt);
                    if (status == AdgodScheduler.RESULT_CONFIG_RETRY) {
                        // 只在首次失败时提示，后续重试不重复打扰；最终停止时再明确通知。
                        if (retryAttempt == 0) {
                            Notifier.maybeNotify(context, "adgod 定时任务已延后",
                                    titleOf(id) + "：配置读取失败，稍后自动重试");
                        }
                        return;
                    }
                    if (status == AdgodScheduler.RESULT_CONFIG_STOPPED) {
                        Notifier.maybeNotify(context, "adgod 定时任务已暂停",
                                titleOf(id) + "：配置读取失败，已停止重试，请检查 配置文件.md 后重新排程");
                        return;
                    }
                    if (status != AdgodScheduler.RESULT_RUN
                            && status != AdgodScheduler.RESULT_RUN_RESCHEDULE_FAILED) {
                        return;
                    }
                    String suffix = status == AdgodScheduler.RESULT_RUN_RESCHEDULE_FAILED
                            ? "（下次排程失败，请手动重新排程）" : "";
                    RootShell.Result r = Cleaner.run(context, id);
                    if (!r.ok() || r.truncated) {
                        Notifier.maybeNotify(context, "adgod 定时清理未完成",
                                titleOf(id) + (r.timeout ? "：执行超时" : "：执行失败或输出不完整") + suffix);
                        return;
                    }
                    long[] st = Cleaner.parseStats(r.out);
                    Notifier.maybeNotify(context, "adgod 定时清理完成",
                            titleOf(id) + "：清理 " + st[0] + " 项，释放 "
                                    + String.format(java.util.Locale.US, "%.1f MB", st[1] / 1048576.0) + suffix);
                } catch (RuntimeException e) {
                    android.util.Log.w("adgod", "定时清理失败：" + id, e);
                    Notifier.maybeNotify(context, "adgod 定时清理失败",
                            titleOf(id) + "：执行异常，请查看日志");
                } finally {
                    if (wakeLock != null) {
                        try {
                            if (wakeLock.isHeld()) wakeLock.release();
                        } catch (RuntimeException ignored) {
                        }
                    }
                    pending.finish();
                }
            }
        }, "adgod-schedule-" + id).start();
    }

    private static String titleOf(String id) {
        String title = TASK_TITLES.get(id);
        return title == null ? id : title;
    }
}
