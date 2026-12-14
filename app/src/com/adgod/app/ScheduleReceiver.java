package com.adgod.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** 定时任务到点执行：后台线程跑 root 清理，完成后通知并排明天的。 */
public class ScheduleReceiver extends BroadcastReceiver {

    @Override
    public void onReceive(final Context context, Intent intent) {
        final String id = intent == null ? null : intent.getStringExtra("task_id");
        if (id == null || id.length() == 0) return;
        final PendingResult pending = goAsync();
        new Thread(new Runnable() {
            public void run() {
                try {
                    String cfg = RootEnv.read(context, "config.md");
                    if ("1".equals(AdgodScheduler.valueOf(cfg, "定时任务"))) {
                        RootShell.Result r = Cleaner.run(context, id);
                        long[] st = Cleaner.parseStats(r.combined());
                        Notifier.maybeNotify(context, "adgod 定时清理完成",
                                titleOf(id) + "：清理 " + st[0] + " 项，释放 "
                                        + String.format(java.util.Locale.US, "%.1f MB", st[1] / 1048576.0));
                    }
                } catch (Throwable ignored) {
                } finally {
                    AdgodScheduler.rescheduleAll(context);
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
