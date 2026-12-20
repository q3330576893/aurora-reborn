package com.adgod.app;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;

import java.util.Calendar;
import java.util.HashMap;
import java.util.Map;

/**
 * 定时清理排程：读 config.md 的「定时任务」总开关 + 每项开关 + 时间键，
 * 用 AlarmManager 非精确闹钟（setAndAllowWhileIdle；省电/Doze 下可能延后数分钟到一小时以上）每天触发。
 * 保存配置、开机、时区/时间变更、应用更新、每次触发后都会重新排程；总开关关时全部取消。
 * 触发时若配置读取失败，不执行清理，按 30 分钟间隔最多重试 3 次并通知，避免静默永久停排。
 */
public final class AdgodScheduler {

    private AdgodScheduler() {}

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

    /**
     * 重新排全部定时任务，返回已排程数量；配置读取失败返回 -1 并保留现有闹钟，
     * 不用 assets 默认值（定时任务=0）静默取消用户排程。
     */
    public static synchronized int rescheduleAll(Context c) {
        if (c == null) return -1;
        String cfg;
        try {
            cfg = RootEnv.readForTask(c, "config.md");
        } catch (RuntimeException e) {
            android.util.Log.w("adgod", "读取配置失败，保留现有定时排程", e);
            return -1;
        }
        Map<String, String> values = configValues(cfg);
        // 一次重排共享同一时钟与 Calendar，避免每个启用任务各建日历/各读一次系统时间。
        Calendar cal = Calendar.getInstance();
        long now = System.currentTimeMillis();
        int n = 0;
        for (int i = 0; i < SCHEDULE.length; i++) {
            long at = trigger(values, i, cal, now);
            if (at > 0) {
                if (schedule(c, i, at)) n++;
            } else {
                schedule(c, i, at);
            }
        }
        return n;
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
        for (int i = 0; i < SCHEDULE.length; i++) {
            if (!SCHEDULE[i][0].equals(id)) continue;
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
            long at = trigger(configValues(cfg), i, Calendar.getInstance(), System.currentTimeMillis());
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
        return RESULT_SKIP;
    }

    private static long trigger(Map<String, String> cfg, int index, Calendar cal, long now) {
        String[] task = SCHEDULE[index];
        if (!"1".equals(cfg.get("定时任务")) || !"1".equals(cfg.get(task[1]))) return -1;
        return nextTrigger(cfg.get(task[2]), cal, now);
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
        return nextTrigger(hhmm, Calendar.getInstance(), System.currentTimeMillis());
    }

    private static long nextTrigger(String hhmm, Calendar cal, long now) {
        if (hhmm == null || hhmm.length() == 0) return -1;
        String trimmed = hhmm.trim();
        if (trimmed.length() == 0) return -1;
        int colon = trimmed.indexOf(':');
        int len = trimmed.length();
        if (colon < 1 || colon > 2 || len != colon + 3) return -1;
        int h = 0;
        for (int i = 0; i < colon; i++) {
            char ch = trimmed.charAt(i);
            if (ch < '0' || ch > '9') return -1;
            h = h * 10 + (ch - '0');
        }
        int m = 0;
        for (int i = colon + 1; i < len; i++) {
            char ch = trimmed.charAt(i);
            if (ch < '0' || ch > '9') return -1;
            m = m * 10 + (ch - '0');
        }
        if (h > 23 || m > 59) return -1;
        // 复用 Calendar 前先按 now 重置日期，避免上一任务跨天 +1 残留到下一条。
        cal.setTimeInMillis(now);
        cal.set(Calendar.HOUR_OF_DAY, h);
        cal.set(Calendar.MINUTE, m);
        cal.set(Calendar.SECOND, 0);
        cal.set(Calendar.MILLISECOND, 0);
        if (cal.getTimeInMillis() <= now) {
            cal.add(Calendar.DAY_OF_YEAR, 1);
        }
        return cal.getTimeInMillis();
    }

    private static int configLineEnd(String text, int start) {
        if (text == null) return 0;
        int nl = text.indexOf('\n', start);
        return nl < 0 ? text.length() : nl;
    }

    private static int configEquals(String line) {
        if (line == null || line.length() == 0) return -1;
        int eq = line.indexOf('=');
        return eq < 0 ? line.indexOf('＝') : eq;
    }

    /** 一次遍历解析整份配置；同名键保留首次出现，与 configValue 的逐键扫描口径一致。 */
    static Map<String, String> configValues(String text) {
        Map<String, String> values = new HashMap<>();
        if (text == null || text.length() == 0) return values;
        int len = text.length();
        int start = 0;
        while (start <= len) {
            int end = configLineEnd(text, start);
            String line = text.substring(start, end).trim();
            if (line.length() == 0 || line.charAt(0) != '#') {
                int eq = configEquals(line);
                if (eq >= 0) {
                    String key = line.substring(0, eq).trim();
                    if (!values.containsKey(key)) values.put(key, line.substring(eq + 1).trim());
                }
            }
            if (end == len) break;
            start = end + 1;
        }
        return values;
    }

    static String configValue(String text, String key) {
        if (text == null || text.length() == 0) return "";
        int len = text.length();
        int start = 0;
        while (start <= len) {
            int end = configLineEnd(text, start);
            String line = text.substring(start, end).trim();
            if (line.length() == 0 || line.charAt(0) != '#') {
                int eq = configEquals(line);
                if (eq >= 0 && line.substring(0, eq).trim().equals(key)) {
                    return line.substring(eq + 1).trim();
                }
            }
            if (end == len) break;
            start = end + 1;
        }
        return "";
    }
}
