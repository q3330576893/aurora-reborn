package com.adgod.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** 定时任务到点执行：后台线程跑 root 清理，完成后通知并排明天的。 */
public class ScheduleReceiver extends BroadcastReceiver {

    @Override
    public void onReceive(final Context context, Intent intent) {
        if (intent == null || !AdgodScheduler.ACTION.equals(intent.getAction())) return;
        final String id = intent.getStringExtra("task_id");
        if (id == null || id.length() == 0) return;
        final PendingResult pending = goAsync();
        new Thread(new Runnable() {
            public void run() {
                try {
                    if (AdgodScheduler.onAlarm(context, id)) {
                        RootShell.Result r = Cleaner.run(context, id);
                        if (!r.ok() || r.truncated) {
                            Notifier.maybeNotify(context, "adgod 定时清理未完成",
                                    titleOf(id) + (r.timeout ? "：执行超时" : "：执行失败或输出不完整"));
                            return;
                        }
                        long[] st = Cleaner.parseStats(r.out);
                        Notifier.maybeNotify(context, "adgod 定时清理完成",
                                titleOf(id) + "：清理 " + st[0] + " 项，释放 "
                                        + String.format(java.util.Locale.US, "%.1f MB", st[1] / 1048576.0));
                    }
                } catch (RuntimeException e) {
                    android.util.Log.w("adgod", "定时清理失败：" + id, e);
                } finally {
                    pending.finish();
                }
            }
        }, "adgod-schedule-" + id).start();
    }

    private static String titleOf(String id) {
        for (String[] t : Cleaner.TASKS) if (t[0].equals(id)) return t[1];
        return id;
    }
}
