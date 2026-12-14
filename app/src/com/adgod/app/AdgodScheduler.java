package com.adgod.app;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;

import java.util.Calendar;

/**
 * 定时清理排程：读 config.md 的「定时任务」总开关 + 每项开关 + 时间键，
 * 用 AlarmManager 非精确闹钟（省电策略下可延迟几分钟）每天触发。
 * 保存配置、开机、每次触发后都会重新排程；总开关关时全部取消。
 */
public final class AdgodScheduler {

    private AdgodScheduler() {}

    static final String ACTION = "com.adgod.app.SCHEDULED_CLEAN";

    /** 任务 id, config 开关键, config 时间键 */
    static final String[][] SCHEDULE = {
            {"trash1", "清理垃圾", "垃圾时间"},
            {"scan", "扫描清理", "扫描时间"},
            {"empty", "清理空文件", "空文件时间"},
            {"f2fs", "清理脏块", "脏块检查时间"},
            {"logcat", "logcat清理", "logcat时间"},
            {"app", "应用缓存清理", "应用缓存时间"},
            {"system", "系统缓存清理", "系统缓存时间"},
            {"wx", "微信清理", "微信时间"},
            {"qq", "QQ清理", "QQ时间"},
            {"dy", "短视频清理", "短视频时间"},
            {"sjk", "数据库优化", "数据库时间"},
            {"guilei", "文件归类", "归类时间"},
    };

    /** 重新排全部定时任务，返回已排程数量。 */
    public static synchronized int rescheduleAll(Context c) {
        String cfg = RootEnv.read(c, "config.md");
        int n = 0;
        for (int i = 0; i < SCHEDULE.length; i++) {
            if (schedule(c, i, trigger(cfg, i))) n++;
        }
        return n;
    }

    /** 只续排本次触发的任务，不取消同一时间尚待投递的其他闹钟。 */
    static synchronized boolean onAlarm(Context c, String id) {
        for (int i = 0; i < SCHEDULE.length; i++) {
            if (!SCHEDULE[i][0].equals(id)) continue;
            long at = trigger(RootEnv.readForTask(c, "config.md"), i);
            schedule(c, i, at);
            return at > 0;
        }
        return false;
    }

    private static long trigger(String cfg, int index) {
        String[] task = SCHEDULE[index];
        if (!"1".equals(valueOf(cfg, "定时任务")) || !"1".equals(valueOf(cfg, task[1]))) return -1;
        return nextTrigger(valueOf(cfg, task[2]));
    }

    private static boolean schedule(Context c, int index, long at) {
        try {
            AlarmManager am = (AlarmManager) c.getSystemService(Context.ALARM_SERVICE);
            if (am == null) return false;
            PendingIntent pi = pending(c, SCHEDULE[index][0], index);
            if (at <= 0) {
                am.cancel(pi);
                return false;
            }
            am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
            return true;
        } catch (RuntimeException e) {
            android.util.Log.w("adgod", "排程失败：" + SCHEDULE[index][0], e);
            return false;
        }
    }

    private static PendingIntent pending(Context c, String id, int code) {
        Intent it = new Intent(c, ScheduleReceiver.class);
        it.setAction(ACTION);
        it.putExtra("task_id", id);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE;
        return PendingIntent.getBroadcast(c, 1000 + code, it, flags);
    }

    /** "H:mm" → 下一次触发的毫秒时间戳；格式非法返回 -1。 */
    static long nextTrigger(String hhmm) {
        if (hhmm == null || !hhmm.trim().matches("[0-9]{1,2}:[0-9]{2}")) return -1;
        String[] p = hhmm.trim().split(":");
        if (p.length != 2) return -1;
        int h, m;
        try {
            h = Integer.parseInt(p[0].trim());
            m = Integer.parseInt(p[1].trim());
        } catch (Throwable t) {
            return -1;
        }
        if (h < 0 || h > 23 || m < 0 || m > 59) return -1;
        Calendar cal = Calendar.getInstance();
        cal.set(Calendar.HOUR_OF_DAY, h);
        cal.set(Calendar.MINUTE, m);
        cal.set(Calendar.SECOND, 0);
        cal.set(Calendar.MILLISECOND, 0);
        if (cal.getTimeInMillis() <= System.currentTimeMillis()) {
            cal.add(Calendar.DAY_OF_YEAR, 1);
        }
        return cal.getTimeInMillis();
    }

    static String valueOf(String text, String key) {
        if (text == null) return "";
        for (String raw : text.split("\n")) {
            String line = raw.trim();
            if (line.startsWith("#")) continue;
            int eq = line.indexOf('=');
            if (eq < 0) eq = line.indexOf('＝');
            if (eq < 0) continue;
            if (line.substring(0, eq).trim().equals(key)) {
                return line.substring(eq + 1).trim();
            }
        }
        return "";
    }
}
