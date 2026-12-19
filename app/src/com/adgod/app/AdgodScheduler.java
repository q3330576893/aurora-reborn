package com.adgod.app;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;

import java.util.Calendar;
import java.util.regex.Pattern;

/**
 * 定时清理排程：读 config.md 的「定时任务」总开关 + 每项开关 + 时间键，
 * 用 AlarmManager 非精确闹钟（setAndAllowWhileIdle；省电/Doze 下可能延后数分钟到一小时以上）每天触发。
 * 保存配置、开机、时区/时间变更、应用更新、每次触发后都会重新排程；总开关关时全部取消。
 * 触发时若配置读取失败，不执行清理，按 30 分钟间隔最多重试 3 次并通知，避免静默永久停排。
 */
public final class AdgodScheduler {

    private AdgodScheduler() {}

    /** 预编译的时间格式校验正则，避免 nextTrigger 每次重新编译。 */
    private static final Pattern TIME_PATTERN = Pattern.compile("[0-9]{1,2}:[0-9]{2}");

    static final String ACTION = "com.adgod.app.SCHEDULED_CLEAN";
    static final String EXTRA_TASK_ID = "task_id";
    static final String EXTRA_RETRY = "retry_attempt";

    /** 配置读取失败后的重试间隔与上限（次数有上限，避免无限唤醒耗电）。 */
    static final long RETRY_DELAY_MS = 30L * 60L * 1000L;
    static final int MAX_CONFIG_RETRIES = 3;

    /** onAlarm 结果：跳过、已续排并执行、配置失败稍后重试、配置失败停止重试、已执行但下次排程失败。 */
    static final int RESULT_SKIP = 0;
    static final int RESULT_RUN = 1;
    static final int RESULT_CONFIG_RETRY = 2;
    static final int RESULT_CONFIG_STOPPED = 3;
    static final int RESULT_RUN_RESCHEDULE_FAILED = 4;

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

    /** 任务 id → SCHEDULE 下标，避免 onAlarm 每次线性扫描。 */
    private static final java.util.Map<String, Integer> SCHEDULE_INDEX =
            new java.util.HashMap<String, Integer>();
    static {
        for (int i = 0; i < SCHEDULE.length; i++) SCHEDULE_INDEX.put(SCHEDULE[i][0], i);
    }

    /** 每项任务的排程结果，供 UI 区分未开启、时间无效与系统排程失败。 */
    static final class RescheduleReport {
        boolean configFailed;
        int scheduled;
        int disabled;
        int invalidTime;
        int failed;
    }

    /**
     * 重新排全部定时任务，返回已排程数量；配置读取失败返回 -1 并保留现有闹钟，
     * 不用 assets 默认值（定时任务=0）静默取消用户排程。
     */
    public static synchronized int rescheduleAll(Context c) {
        RescheduleReport report = rescheduleAllReport(c);
        if (report.configFailed) return -1;
        return report.scheduled;
    }

    /** 与 rescheduleAll 相同的排程动作，但返回每类结果的数量；配置失败时不改动现有闹钟。 */
    static synchronized RescheduleReport rescheduleAllReport(Context c) {
        RescheduleReport report = new RescheduleReport();
        String cfg;
        try {
            cfg = RootEnv.readForTask(c, "config.md");
        } catch (RuntimeException e) {
            android.util.Log.w("adgod", "读取配置失败，保留现有定时排程", e);
            report.configFailed = true;
            return report;
        }
        boolean master = "1".equals(configValue(cfg, "定时任务"));
        for (int i = 0; i < SCHEDULE.length; i++) {
            String[] task = SCHEDULE[i];
            if (!master || !"1".equals(configValue(cfg, task[1]))) {
                schedule(c, i, -1);
                report.disabled++;
                continue;
            }
            long at = nextTrigger(configValue(cfg, task[2]));
            if (at <= 0) {
                schedule(c, i, -1);
                report.invalidTime++;
                continue;
            }
            if (schedule(c, i, at)) report.scheduled++;
            else report.failed++;
        }
        return report;
    }

    /** 兼容旧调用：视为正常首次触发（非配置失败重试）。 */
    static int onAlarm(Context c, String id) {
        return onAlarm(c, id, 0);
    }

    /**
     * 只续排本次触发的任务，不取消同一时间尚待投递的其他闹钟。
     * retryAttempt 为配置读取失败后的重试序号（0=正常触发）。
     */
    static synchronized int onAlarm(Context c, String id, int retryAttempt) {
        Integer found = SCHEDULE_INDEX.get(id);
        if (found == null) return RESULT_SKIP;
        int i = found;
        String cfg;
            try {
                cfg = RootEnv.readForTask(c, "config.md");
            } catch (RuntimeException e) {
                android.util.Log.w("adgod", "定时任务配置读取失败：" + id, e);
                if (retryAttempt < MAX_CONFIG_RETRIES
                        && scheduleRetry(c, i, id, retryAttempt + 1)) {
                    return RESULT_CONFIG_RETRY;
                }
                return RESULT_CONFIG_STOPPED;
            }
            long at = trigger(cfg, i);
            if (at <= 0) {
                schedule(c, i, at); // 取消已关闭/时间非法的任务闹钟
                return RESULT_SKIP;
            }
            boolean armed = schedule(c, i, at);
            if (!armed) {
                android.util.Log.w("adgod", "下次定时排程失败：" + id);
                return RESULT_RUN_RESCHEDULE_FAILED;
            }
            return RESULT_RUN;
    }

    private static long trigger(String cfg, int index) {
        String[] task = SCHEDULE[index];
        if (!"1".equals(configValue(cfg, "定时任务")) || !"1".equals(configValue(cfg, task[1]))) return -1;
        return nextTrigger(configValue(cfg, task[2]));
    }

    private static boolean schedule(Context c, int index, long at) {
        try {
            AlarmManager am = (AlarmManager) c.getSystemService(Context.ALARM_SERVICE);
            if (am == null) return false;
            PendingIntent pi = pending(c, SCHEDULE[index][0], index, 0);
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

    /** 配置暂时不可读时延后重试；重试序号写入 PendingIntent extra，随进程重启保留。 */
    private static boolean scheduleRetry(Context c, int index, String id, int attempt) {
        try {
            AlarmManager am = (AlarmManager) c.getSystemService(Context.ALARM_SERVICE);
            if (am == null) return false;
            long at = System.currentTimeMillis() + RETRY_DELAY_MS;
            am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at,
                    pending(c, id, index, attempt));
            return true;
        } catch (RuntimeException e) {
            android.util.Log.w("adgod", "配置重试排程失败：" + id, e);
            return false;
        }
    }

    private static PendingIntent pending(Context c, String id, int code, int retryAttempt) {
        Intent it = new Intent(c, ScheduleReceiver.class);
        it.setAction(ACTION);
        it.putExtra(EXTRA_TASK_ID, id);
        it.putExtra(EXTRA_RETRY, retryAttempt);
        int flags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE;
        return PendingIntent.getBroadcast(c, 1000 + code, it, flags);
    }

    /** "H:mm" → 下一次触发的毫秒时间戳；格式非法返回 -1。 */
    static long nextTrigger(String hhmm) {
        if (hhmm == null) return -1;
        String s = hhmm.trim();
        if (!TIME_PATTERN.matcher(s).matches()) return -1;
        int colon = s.indexOf(':');
        if (colon < 0) return -1;
        int h = Integer.parseInt(s.substring(0, colon));
        int m = Integer.parseInt(s.substring(colon + 1));
        if (h > 23 || m > 59) return -1;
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

    /** 去掉所有回车符；无回车时直接返回原串。 */
    private static String stripCr(String text) {
        if (text == null) return null;
        int cr = text.indexOf('\r');
        if (cr < 0) return text;
        StringBuilder sb = new StringBuilder(text.length());
        int start = 0;
        while (cr >= 0) {
            sb.append(text, start, cr);
            start = cr + 1;
            cr = text.indexOf('\r', start);
        }
        sb.append(text, start, text.length());
        return sb.toString();
    }

    static String configValue(String text, String key) {
        if (text == null) return "";
        String t = stripCr(text);
        int n = t.length();
        int start = 0;
        while (start <= n) {
            int end = t.indexOf('\n', start);
            if (end < 0) end = n;
            String line = t.substring(start, end).trim();
            if (!line.startsWith("#")) {
                int eq = line.indexOf('=');
                if (eq < 0) eq = line.indexOf('＝');
                if (eq >= 0 && line.substring(0, eq).trim().equals(key)) {
                    return line.substring(eq + 1).trim();
                }
            }
            if (end == n) break;
            start = end + 1;
        }
        return "";
    }
}
