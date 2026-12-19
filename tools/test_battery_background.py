#!/usr/bin/env python3
"""Round 7 (theme G) battery/background regressions.

Compiles the real AdgodScheduler/BootReceiver/ScheduleReceiver/Notifier/RootEnv
sources against tiny Android stubs and exercises:
- next-day alarm rescheduling and disabled-task cancellation
- bounded config-read retry with retry_attempt persisted in the PendingIntent
- schedule failure surfacing (no silent stop)
- boot/timezone/time-set/package-replaced restore actions
- receiver notifications for retry/stop/clean success/failure/exception
- notification channel created once per process
Static checks cover manifest actions, Doze wording, and off-main-thread notify.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_common import APP_SRC, REPO, extract_fun_body  # noqa: E402

SCHEDULER = APP_SRC / "AdgodScheduler.java"
SCHEDULE_RECEIVER = APP_SRC / "ScheduleReceiver.java"
BOOT_RECEIVER = APP_SRC / "BootReceiver.java"
NOTIFIER = APP_SRC / "Notifier.java"
ROOT_ENV = APP_SRC / "RootEnv.java"
MAIN = APP_SRC / "MainActivity.kt"
RULE_DOC = APP_SRC / "RuleDoc.java"
MANIFEST = REPO / "app/AndroidManifest.xml"
CONFIG_ASSET = REPO / "app/assets/admin/config.md"

STUBS = {
    "android/R.java": """package android;
public final class R {
  public static final class drawable {
    public static final int stat_sys_download_done = 1;
  }
}
""",
    "android/content/Context.java": """package android.content;
import android.content.res.AssetManager;
public class Context {
  public static final String NOTIFICATION_SERVICE = "notification";
  public static final String ALARM_SERVICE = "alarm";
  public static final String POWER_SERVICE = "power";
  public final java.io.File filesDir;
  public android.app.AlarmManager alarmManager;
  public android.app.NotificationManager notificationManager;
  public android.os.PowerManager powerManager;
  public Context(java.io.File filesDir) { this.filesDir = filesDir; }
  public java.io.File getFilesDir() { return filesDir; }
  public AssetManager getAssets() { return new AssetManager(); }
  public Object getSystemService(String name) {
    if (ALARM_SERVICE.equals(name)) return alarmManager;
    if (NOTIFICATION_SERVICE.equals(name)) return notificationManager;
    if (POWER_SERVICE.equals(name)) return powerManager;
    return null;
  }
  public int checkSelfPermission(String permission) { return 0; }
}
""",
    "android/content/res/AssetManager.java": """package android.content.res;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
public class AssetManager {
  public InputStream open(String name) throws IOException {
    return new ByteArrayInputStream("定时任务=0\\n通知=1\\n".getBytes(StandardCharsets.UTF_8));
  }
}
""",
    "android/content/Intent.java": """package android.content;
import java.util.HashMap;
import java.util.Map;
public class Intent {
  public static final String ACTION_BOOT_COMPLETED = "android.intent.action.BOOT_COMPLETED";
  public static final String ACTION_TIME_CHANGED = "android.intent.action.TIME_SET";
  public static final String ACTION_TIMEZONE_CHANGED = "android.intent.action.TIMEZONE_CHANGED";
  public static final String ACTION_MY_PACKAGE_REPLACED = "android.intent.action.MY_PACKAGE_REPLACED";
  private String action = "";
  private final Map<String, Object> extras = new HashMap<>();
  public Intent(Context context, Class<?> cls) {}
  public Intent setAction(String action) { this.action = action; return this; }
  public Intent putExtra(String key, String value) { extras.put(key, value); return this; }
  public Intent putExtra(String key, int value) { extras.put(key, value); return this; }
  public String getAction() { return action; }
  public String getStringExtra(String key) {
    Object v = extras.get(key);
    return v instanceof String ? (String) v : null;
  }
  public int getIntExtra(String key, int def) {
    Object v = extras.get(key);
    return v instanceof Integer ? (Integer) v : def;
  }
}
""",
    "android/content/BroadcastReceiver.java": """package android.content;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
public abstract class BroadcastReceiver {
  public PendingResult lastPending;
  public abstract void onReceive(Context context, Intent intent);
  public final PendingResult goAsync() {
    lastPending = new PendingResult();
    return lastPending;
  }
  public static class PendingResult {
    private final CountDownLatch done = new CountDownLatch(1);
    public void finish() { done.countDown(); }
    public boolean await(long ms) throws InterruptedException {
      return done.await(ms, TimeUnit.MILLISECONDS);
    }
  }
}
""",
    "android/content/pm/PackageManager.java": """package android.content.pm;
public class PackageManager { public static final int PERMISSION_GRANTED = 0; }
""",
    "android/os/PowerManager.java": """package android.os;
public class PowerManager {
  public static final int PARTIAL_WAKE_LOCK = 1;
  public int wakeLocksCreated = 0;
  public int acquireCount = 0;
  public int releaseCount = 0;
  public boolean lastHeld = false;
  public long lastTimeoutMs = -1L;
  public String lastTag = "";
  public WakeLock newWakeLock(int levelAndFlags, String tag) {
    wakeLocksCreated++;
    return new WakeLock(tag);
  }
  public class WakeLock {
    private boolean held = false;
    public WakeLock(String tag) { lastTag = tag; }
    public void setReferenceCounted(boolean value) {}
    public void acquire(long timeout) {
      held = true; lastHeld = true; lastTimeoutMs = timeout; acquireCount++;
    }
    public boolean isHeld() { return held; }
    public void release() {
      if (!held) throw new IllegalStateException("not held");
      held = false; lastHeld = false; releaseCount++;
    }
  }
}
""",
    "android/os/Build.java": """package android.os;
public class Build {
  public static class VERSION { public static int SDK_INT = 33; }
}
""",
    "android/util/Log.java": """package android.util;
public class Log {
  public static int w(String tag, String msg) { return 0; }
  public static int w(String tag, String msg, Throwable t) { return 0; }
}
""",
    "android/app/AlarmManager.java": """package android.app;
import java.util.ArrayList;
import java.util.List;
public class AlarmManager {
  public static final int RTC_WAKEUP = 1;
  public static class Alarm {
    public final int type;
    public final long at;
    public final PendingIntent pi;
    public Alarm(int type, long at, PendingIntent pi) {
      this.type = type; this.at = at; this.pi = pi;
    }
  }
  public final List<Alarm> setCalls = new ArrayList<>();
  public final List<Integer> cancelCodes = new ArrayList<>();
  public boolean failSet = false;
  public void setAndAllowWhileIdle(int type, long at, PendingIntent pi) {
    if (failSet) throw new IllegalStateException("alarm failed");
    setCalls.add(new Alarm(type, at, pi));
  }
  public void cancel(PendingIntent pi) { cancelCodes.add(pi.requestCode); }
}
""",
    "android/app/PendingIntent.java": """package android.app;
import android.content.Context;
import android.content.Intent;
public class PendingIntent {
  public static final int FLAG_UPDATE_CURRENT = 1;
  public static final int FLAG_IMMUTABLE = 2;
  public final int requestCode;
  public final Intent intent;
  public final int flags;
  private PendingIntent(int requestCode, Intent intent, int flags) {
    this.requestCode = requestCode; this.intent = intent; this.flags = flags;
  }
  public static PendingIntent getBroadcast(Context c, int code, Intent i, int flags) {
    return new PendingIntent(code, i, flags);
  }
  public static PendingIntent getActivity(Context c, int code, Intent i, int flags) {
    return new PendingIntent(code, i, flags);
  }
}
""",
    "android/app/Notification.java": """package android.app;
import android.content.Context;
public class Notification {
  public String title = "";
  public String text = "";
  public static class Builder {
    private final Notification n = new Notification();
    public Builder(Context c, String channel) {}
    public Builder setSmallIcon(int icon) { return this; }
    public Builder setContentTitle(CharSequence title) { n.title = String.valueOf(title); return this; }
    public Builder setContentText(CharSequence text) { n.text = String.valueOf(text); return this; }
    public Builder setAutoCancel(boolean cancel) { return this; }
    public Builder setContentIntent(PendingIntent intent) { return this; }
    public Notification build() { return n; }
  }
}
""",
    "android/app/NotificationChannel.java": """package android.app;
public class NotificationChannel {
  public NotificationChannel(String id, CharSequence name, int importance) {}
}
""",
    "android/app/NotificationManager.java": """package android.app;
import java.util.ArrayList;
import java.util.List;
public class NotificationManager {
  public static final int IMPORTANCE_LOW = 2;
  public int channelsCreated = 0;
  public final List<Notification> posted = new ArrayList<>();
  public void createNotificationChannel(NotificationChannel channel) { channelsCreated++; }
  public boolean areNotificationsEnabled() { return true; }
  public void notify(int id, Notification notification) { posted.add(notification); }
}
""",
    "com/adgod/app/MainActivity.java": """package com.adgod.app;
public class MainActivity {}
""",
    "com/adgod/app/RootShell.java": """package com.adgod.app;
public final class RootShell {
  public static final class Result {
    private final boolean ok;
    public final boolean timeout;
    public final boolean truncated;
    public final String out;
    public Result(boolean ok, boolean timeout, boolean truncated, String out) {
      this.ok = ok; this.timeout = timeout; this.truncated = truncated; this.out = out;
    }
    public boolean ok() { return ok; }
  }
}
""",
    "com/adgod/app/Cleaner.java": """package com.adgod.app;
public final class Cleaner {
  public static final String[][] TASKS = {{"trash1", "清理垃圾"}};
  public static final class RunControl {
    public static volatile int runs = 0;
    public static volatile String lastId = "";
    public static volatile boolean ok = true;
    public static volatile boolean timeout = false;
    public static volatile boolean truncated = false;
    public static volatile String out = "";
    public static volatile boolean throwOnRun = false;
  }
  public static RootShell.Result run(android.content.Context c, String id) {
    RunControl.runs++;
    RunControl.lastId = id;
    if (RunControl.throwOnRun) throw new IllegalStateException("boom");
    return new RootShell.Result(RunControl.ok, RunControl.timeout,
        RunControl.truncated, RunControl.out);
  }
  public static long[] parseStats(String out) {
    if (out == null || out.isEmpty()) return new long[]{0L, 0L};
    String[] p = out.split("\\\\|");
    return new long[]{Long.parseLong(p[0]), Long.parseLong(p[1])};
  }
}
""",
    "com/adgod/app/BatteryHarness.java": """package com.adgod.app;
import android.app.AlarmManager;
import android.app.Notification;
import android.content.Context;
import android.content.Intent;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;

public class BatteryHarness {
  static void writeCfg(File base, String text) throws Exception {
    File admin = new File(base, "admin");
    admin.mkdirs();
    Files.write(new File(admin, "config.md").toPath(), text.getBytes(StandardCharsets.UTF_8));
  }
  static Context ctx(File base) {
    Context c = new Context(base);
    c.alarmManager = new AlarmManager();
    c.notificationManager = new android.app.NotificationManager();
    c.powerManager = new android.os.PowerManager();
    return c;
  }
  static Intent alarmIntent(String id, int retry) {
    Intent it = new Intent(null, null);
    it.setAction(AdgodScheduler.ACTION);
    it.putExtra(AdgodScheduler.EXTRA_TASK_ID, id);
    it.putExtra(AdgodScheduler.EXTRA_RETRY, retry);
    return it;
  }
  public static void main(String[] args) throws Exception {
    String mode = args[0];
    File base = new File(args[1]);
    if ("alarm_success".equals(mode)) {
      writeCfg(base, "定时任务=1\\n清理垃圾=1\\n垃圾时间=03:15\\n扫描清理=0\\n");
      Context c = ctx(base);
      long before = System.currentTimeMillis();
      int st = AdgodScheduler.onAlarm(c, "trash1", 0);
      long after = System.currentTimeMillis();
      System.out.println("status=" + st);
      System.out.println("sets=" + c.alarmManager.setCalls.size());
      System.out.println("cancels=" + c.alarmManager.cancelCodes.size());
      AlarmManager.Alarm a = c.alarmManager.setCalls.get(0);
      System.out.println("at_future=" + (a.at > before));
      System.out.println("at_sane=" + (a.at < after + 2L * 24 * 3600 * 1000));
      System.out.println("retry=" + a.pi.intent.getIntExtra(AdgodScheduler.EXTRA_RETRY, -1));
      System.out.println("task=" + a.pi.intent.getStringExtra(AdgodScheduler.EXTRA_TASK_ID));
      System.out.println("action=" + a.pi.intent.getAction());
      System.out.println("type=" + a.type);
      int n = AdgodScheduler.rescheduleAll(c);
      System.out.println("reschedule_n=" + n);
      System.out.println("total_sets=" + c.alarmManager.setCalls.size());
      System.out.println("total_cancels=" + c.alarmManager.cancelCodes.size());
    } else if ("config_failure_retry".equals(mode)) {
      Context c = ctx(base);
      int s0 = AdgodScheduler.onAlarm(c, "trash1", 0);
      long now = System.currentTimeMillis();
      AlarmManager.Alarm r1 = c.alarmManager.setCalls.get(0);
      System.out.println("s0=" + s0);
      System.out.println("retry1=" + r1.pi.intent.getIntExtra(AdgodScheduler.EXTRA_RETRY, -1));
      System.out.println("delay_ms=" + (r1.at - now));
      int s1 = AdgodScheduler.onAlarm(c, "trash1", 1);
      int s2 = AdgodScheduler.onAlarm(c, "trash1", 2);
      int s3 = AdgodScheduler.onAlarm(c, "trash1", 3);
      System.out.println("s1=" + s1);
      System.out.println("s2=" + s2);
      System.out.println("s3=" + s3);
      System.out.println("sets=" + c.alarmManager.setCalls.size());
      System.out.println("retries="
          + c.alarmManager.setCalls.get(1).pi.intent.getIntExtra(AdgodScheduler.EXTRA_RETRY, -1) + ","
          + c.alarmManager.setCalls.get(2).pi.intent.getIntExtra(AdgodScheduler.EXTRA_RETRY, -1));
      int n = AdgodScheduler.rescheduleAll(c);
      System.out.println("reschedule_n=" + n);
      System.out.println("cancels_after_reschedule=" + c.alarmManager.cancelCodes.size());
      System.out.println("sets_after_reschedule=" + c.alarmManager.setCalls.size());
    } else if ("reschedule_report".equals(mode)) {
      writeCfg(base, "定时任务=0\\n清理垃圾=1\\n垃圾时间=03:15\\n");
      Context c0 = ctx(base);
      AdgodScheduler.RescheduleReport r0 = AdgodScheduler.rescheduleAllReport(c0);
      System.out.println("disabled_all=" + r0.disabled + "," + r0.scheduled + "," + r0.invalidTime + "," + r0.failed);
      writeCfg(base, "定时任务=1\\n清理垃圾=0\\n扫描清理=1\\n扫描时间=99:99\\n");
      Context c1 = ctx(base);
      AdgodScheduler.RescheduleReport r1 = AdgodScheduler.rescheduleAllReport(c1);
      System.out.println("invalid=" + r1.disabled + "," + r1.invalidTime + "," + r1.scheduled + "," + r1.failed);
      writeCfg(base, "定时任务=1\\n清理垃圾=1\\n垃圾时间=03:15\\n");
      Context c2 = ctx(base);
      c2.alarmManager.failSet = true;
      AdgodScheduler.RescheduleReport r2 = AdgodScheduler.rescheduleAllReport(c2);
      System.out.println("failed=" + r2.disabled + "," + r2.invalidTime + "," + r2.scheduled + "," + r2.failed);
      Context c3 = ctx(base);
      AdgodScheduler.RescheduleReport r3 = AdgodScheduler.rescheduleAllReport(c3);
      System.out.println("scheduled=" + r3.disabled + "," + r3.invalidTime + "," + r3.scheduled + "," + r3.failed);
    } else if ("schedule_failure".equals(mode)) {
      writeCfg(base, "定时任务=1\\n清理垃圾=1\\n垃圾时间=03:15\\n");
      Context c = ctx(base);
      c.alarmManager.failSet = true;
      int st = AdgodScheduler.onAlarm(c, "trash1", 0);
      System.out.println("status=" + st);
      System.out.println("sets=" + c.alarmManager.setCalls.size());
    } else if ("boot_actions".equals(mode)) {
      writeCfg(base, "定时任务=1\\n清理垃圾=1\\n垃圾时间=03:15\\n");
      Context c = ctx(base);
      System.out.println("boot=" + BootReceiver.handlesAction(Intent.ACTION_BOOT_COMPLETED));
      System.out.println("tz=" + BootReceiver.handlesAction(Intent.ACTION_TIMEZONE_CHANGED));
      System.out.println("time=" + BootReceiver.handlesAction(Intent.ACTION_TIME_CHANGED));
      System.out.println("replaced=" + BootReceiver.handlesAction(Intent.ACTION_MY_PACKAGE_REPLACED));
      System.out.println("other=" + BootReceiver.handlesAction("android.intent.action.SCREEN_ON"));
      BootReceiver br = new BootReceiver();
      Intent tz = new Intent(null, null);
      tz.setAction(Intent.ACTION_TIMEZONE_CHANGED);
      br.onReceive(c, tz);
      boolean done = br.lastPending != null && br.lastPending.await(3000);
      System.out.println("done=" + done);
      System.out.println("sets=" + c.alarmManager.setCalls.size());
      System.out.println("cancels=" + c.alarmManager.cancelCodes.size());
      int setsBefore = c.alarmManager.setCalls.size();
      BootReceiver ignored = new BootReceiver();
      Intent other = new Intent(null, null);
      other.setAction("android.intent.action.SCREEN_ON");
      ignored.onReceive(c, other);
      System.out.println("ignored_pending=" + (ignored.lastPending != null));
      System.out.println("ignored_sets_same=" + (c.alarmManager.setCalls.size() == setsBefore));
    } else if ("receiver_run".equals(mode)) {
      writeCfg(base, "定时任务=1\\n清理垃圾=1\\n垃圾时间=03:15\\n通知=1\\n");
      Context c = ctx(base);
      Cleaner.RunControl.runs = 0;
      Cleaner.RunControl.ok = true;
      Cleaner.RunControl.timeout = false;
      Cleaner.RunControl.truncated = false;
      Cleaner.RunControl.out = "2|1048576";
      Cleaner.RunControl.throwOnRun = false;
      ScheduleReceiver sr = new ScheduleReceiver();
      sr.onReceive(c, alarmIntent("trash1", 0));
      boolean done = sr.lastPending != null && sr.lastPending.await(3000);
      System.out.println("done=" + done);
      System.out.println("runs=" + Cleaner.RunControl.runs);
      System.out.println("last_id=" + Cleaner.RunControl.lastId);
      System.out.println("sets=" + c.alarmManager.setCalls.size());
      System.out.println("posted=" + c.notificationManager.posted.size());
      Notification n = c.notificationManager.posted.get(c.notificationManager.posted.size() - 1);
      System.out.println("title=" + n.title);
      System.out.println("text=" + n.text);
    } else if ("receiver_failure".equals(mode)) {
      writeCfg(base, "定时任务=1\\n清理垃圾=1\\n垃圾时间=03:15\\n通知=1\\n");
      Context c = ctx(base);
      Cleaner.RunControl.ok = false;
      Cleaner.RunControl.timeout = false;
      Cleaner.RunControl.truncated = false;
      Cleaner.RunControl.out = "";
      Cleaner.RunControl.throwOnRun = false;
      ScheduleReceiver sr = new ScheduleReceiver();
      sr.onReceive(c, alarmIntent("trash1", 0));
      sr.lastPending.await(3000);
      Notification n1 = c.notificationManager.posted.get(c.notificationManager.posted.size() - 1);
      System.out.println("fail_title=" + n1.title);
      System.out.println("fail_text=" + n1.text);
      Cleaner.RunControl.ok = false;
      Cleaner.RunControl.timeout = true;
      ScheduleReceiver sr2 = new ScheduleReceiver();
      sr2.onReceive(c, alarmIntent("trash1", 0));
      sr2.lastPending.await(3000);
      Notification n2 = c.notificationManager.posted.get(c.notificationManager.posted.size() - 1);
      System.out.println("timeout_title=" + n2.title);
      System.out.println("timeout_text=" + n2.text);
      Cleaner.RunControl.timeout = false;
      Cleaner.RunControl.throwOnRun = true;
      ScheduleReceiver sr3 = new ScheduleReceiver();
      sr3.onReceive(c, alarmIntent("trash1", 0));
      boolean done3 = sr3.lastPending.await(3000);
      Notification n3 = c.notificationManager.posted.get(c.notificationManager.posted.size() - 1);
      System.out.println("throw_done=" + done3);
      System.out.println("throw_title=" + n3.title);
      System.out.println("throw_text=" + n3.text);
    } else if ("receiver_config_retry".equals(mode)) {
      Context c = ctx(base);
      Cleaner.RunControl.runs = 0;
      Cleaner.RunControl.ok = true;
      Cleaner.RunControl.timeout = false;
      Cleaner.RunControl.truncated = false;
      Cleaner.RunControl.out = "";
      Cleaner.RunControl.throwOnRun = false;
      ScheduleReceiver sr = new ScheduleReceiver();
      sr.onReceive(c, alarmIntent("trash1", 0));
      boolean done = sr.lastPending.await(3000);
      System.out.println("done=" + done);
      System.out.println("runs=" + Cleaner.RunControl.runs);
      System.out.println("sets=" + c.alarmManager.setCalls.size());
      System.out.println("retry=" + c.alarmManager.setCalls.get(0).pi.intent.getIntExtra(AdgodScheduler.EXTRA_RETRY, -1));
      System.out.println("posted=" + c.notificationManager.posted.size());
      System.out.println("title=" + c.notificationManager.posted.get(0).title);
      ScheduleReceiver srRetry = new ScheduleReceiver();
      srRetry.onReceive(c, alarmIntent("trash1", 1));
      srRetry.lastPending.await(3000);
      System.out.println("posted_after_retry=" + c.notificationManager.posted.size());
      ScheduleReceiver srStop = new ScheduleReceiver();
      srStop.onReceive(c, alarmIntent("trash1", 3));
      srStop.lastPending.await(3000);
      System.out.println("sets_after_stop=" + c.alarmManager.setCalls.size());
      System.out.println("posted_after_stop=" + c.notificationManager.posted.size());
      Notification last = c.notificationManager.posted.get(c.notificationManager.posted.size() - 1);
      System.out.println("stop_title=" + last.title);
    } else if ("receiver_reschedule_fail".equals(mode)) {
      writeCfg(base, "定时任务=1\\n清理垃圾=1\\n垃圾时间=03:15\\n通知=1\\n");
      Context c = ctx(base);
      c.alarmManager.failSet = true;
      Cleaner.RunControl.runs = 0;
      Cleaner.RunControl.ok = true;
      Cleaner.RunControl.timeout = false;
      Cleaner.RunControl.truncated = false;
      Cleaner.RunControl.out = "1|0";
      Cleaner.RunControl.throwOnRun = false;
      ScheduleReceiver sr = new ScheduleReceiver();
      sr.onReceive(c, alarmIntent("trash1", 0));
      boolean done = sr.lastPending.await(3000);
      Notification n = c.notificationManager.posted.get(c.notificationManager.posted.size() - 1);
      System.out.println("done=" + done);
      System.out.println("runs=" + Cleaner.RunControl.runs);
      System.out.println("title=" + n.title);
      System.out.println("text=" + n.text);
    } else if ("receiver_wakelock".equals(mode)) {
      writeCfg(base, "定时任务=1\\n清理垃圾=1\\n垃圾时间=03:15\\n通知=1\\n");
      Context c = ctx(base);
      Cleaner.RunControl.runs = 0;
      Cleaner.RunControl.ok = true;
      Cleaner.RunControl.timeout = false;
      Cleaner.RunControl.truncated = false;
      Cleaner.RunControl.out = "1|2048";
      Cleaner.RunControl.throwOnRun = false;
      ScheduleReceiver sr = new ScheduleReceiver();
      sr.onReceive(c, alarmIntent("trash1", 0));
      boolean done = sr.lastPending.await(3000);
      System.out.println("done=" + done);
      System.out.println("runs=" + Cleaner.RunControl.runs);
      System.out.println("wake_locks=" + c.powerManager.wakeLocksCreated);
      System.out.println("acquired=" + c.powerManager.acquireCount);
      System.out.println("released=" + c.powerManager.releaseCount);
      System.out.println("held_after=" + c.powerManager.lastHeld);
      System.out.println("timeout_ms=" + c.powerManager.lastTimeoutMs);
      System.out.println("tag=" + c.powerManager.lastTag);
    } else if ("notifier_channel_once".equals(mode)) {
      writeCfg(base, "通知=1\\n");
      Context c = ctx(base);
      Notifier.maybeNotify(c, "t1", "m1");
      Notifier.maybeNotify(c, "t2", "m2");
      System.out.println("channels=" + c.notificationManager.channelsCreated);
      System.out.println("posted=" + c.notificationManager.posted.size());
    }
  }
}
""",
}


class BatteryBackgroundTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compiled = tempfile.TemporaryDirectory(prefix="adgod-battery-java-")
        root = Path(cls.compiled.name)
        paths = []
        for rel, content in STUBS.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)
            paths.append(str(p))
        real = [str(SCHEDULER), str(BOOT_RECEIVER), str(SCHEDULE_RECEIVER),
                str(NOTIFIER), str(ROOT_ENV)]
        cls.classes = root / "classes"
        cls.classes.mkdir()
        result = subprocess.run(
            ["javac", "--release", "17", "-d", str(cls.classes)] + paths + real,
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            raise AssertionError("javac failed:\n" + result.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.compiled.cleanup()

    def run_harness(self, mode: str):
        with tempfile.TemporaryDirectory(prefix="adgod-battery-run-") as tmp:
            result = subprocess.run(
                ["java", "-cp", str(self.classes), "com.adgod.app.BatteryHarness",
                 mode, tmp],
                check=True, capture_output=True, text=True, timeout=30,
            )
            return dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)

    def test_alarm_reschedule_and_disabled_cancel(self):
        v = self.run_harness("alarm_success")
        self.assertEqual(v["status"], "1")
        self.assertEqual(v["sets"], "1")
        self.assertEqual(v["cancels"], "0")
        self.assertEqual(v["at_future"], "true")
        self.assertEqual(v["at_sane"], "true")
        self.assertEqual(v["retry"], "0")
        self.assertEqual(v["task"], "trash1")
        self.assertEqual(v["action"], "com.adgod.app.SCHEDULED_CLEAN")
        self.assertEqual(v["type"], "1")
        self.assertEqual(v["reschedule_n"], "1")
        self.assertEqual(v["total_sets"], "2")
        self.assertEqual(v["total_cancels"], "11")

    def test_config_failure_bounded_retry_and_strict_reschedule(self):
        v = self.run_harness("config_failure_retry")
        self.assertEqual(v["s0"], "2")
        self.assertEqual(v["retry1"], "1")
        delay = int(v["delay_ms"])
        self.assertGreaterEqual(delay, 29 * 60 * 1000)
        self.assertLessEqual(delay, 31 * 60 * 1000)
        self.assertEqual(v["s1"], "2")
        self.assertEqual(v["s2"], "2")
        self.assertEqual(v["s3"], "3")
        self.assertEqual(v["sets"], "3")
        self.assertEqual(v["retries"], "2,3")
        self.assertEqual(v["reschedule_n"], "-1")
        self.assertEqual(v["cancels_after_reschedule"], "0")
        self.assertEqual(v["sets_after_reschedule"], "3")

    def test_schedule_failure_is_surfaced(self):
        v = self.run_harness("schedule_failure")
        self.assertEqual(v["status"], "4")
        self.assertEqual(v["sets"], "0")

    def test_reschedule_report_separates_disabled_invalid_and_failed(self):
        v = self.run_harness("reschedule_report")
        self.assertEqual(v["disabled_all"], "12,0,0,0")
        self.assertEqual(v["invalid"], "11,1,0,0")
        self.assertEqual(v["failed"], "11,0,0,1")
        self.assertEqual(v["scheduled"], "11,0,1,0")

    def test_boot_timezone_time_and_package_actions(self):
        v = self.run_harness("boot_actions")
        self.assertEqual(v["boot"], "true")
        self.assertEqual(v["tz"], "true")
        self.assertEqual(v["time"], "true")
        self.assertEqual(v["replaced"], "true")
        self.assertEqual(v["other"], "false")
        self.assertEqual(v["done"], "true")
        self.assertEqual(v["sets"], "1")
        self.assertEqual(v["cancels"], "11")
        self.assertEqual(v["ignored_pending"], "false")
        self.assertEqual(v["ignored_sets_same"], "true")

    def test_receiver_success_and_failure_notifications(self):
        v = self.run_harness("receiver_run")
        self.assertEqual(v["done"], "true")
        self.assertEqual(v["runs"], "1")
        self.assertEqual(v["last_id"], "trash1")
        self.assertEqual(v["sets"], "1")
        self.assertEqual(v["posted"], "1")
        self.assertEqual(v["title"], "adgod 定时清理完成")
        self.assertIn("清理 2 项", v["text"])
        self.assertIn("1.0 MB", v["text"])

        f = self.run_harness("receiver_failure")
        self.assertEqual(f["fail_title"], "adgod 定时清理未完成")
        self.assertIn("执行失败或输出不完整", f["fail_text"])
        self.assertEqual(f["timeout_title"], "adgod 定时清理未完成")
        self.assertIn("执行超时", f["timeout_text"])
        self.assertEqual(f["throw_done"], "true")
        self.assertEqual(f["throw_title"], "adgod 定时清理失败")
        self.assertIn("执行异常", f["throw_text"])

    def test_receiver_config_retry_and_stop_notifications(self):
        v = self.run_harness("receiver_config_retry")
        self.assertEqual(v["done"], "true")
        self.assertEqual(v["runs"], "0")
        self.assertEqual(v["sets"], "1")
        self.assertEqual(v["retry"], "1")
        self.assertEqual(v["posted"], "1")
        self.assertEqual(v["title"], "adgod 定时任务已延后")
        self.assertEqual(v["posted_after_retry"], "1")
        self.assertEqual(v["sets_after_stop"], "2")
        self.assertEqual(v["posted_after_stop"], "2")
        self.assertEqual(v["stop_title"], "adgod 定时任务已暂停")

    def test_receiver_runs_task_when_next_reschedule_fails(self):
        v = self.run_harness("receiver_reschedule_fail")
        self.assertEqual(v["done"], "true")
        self.assertEqual(v["runs"], "1")
        self.assertEqual(v["title"], "adgod 定时清理完成")
        self.assertIn("下次排程失败", v["text"])

    def test_receiver_holds_partial_wake_lock_and_releases_it(self):
        v = self.run_harness("receiver_wakelock")
        self.assertEqual(v["done"], "true")
        self.assertEqual(v["runs"], "1")
        self.assertEqual(v["wake_locks"], "1")
        self.assertEqual(v["acquired"], "1")
        self.assertEqual(v["released"], "1")
        self.assertEqual(v["held_after"], "false")
        self.assertGreaterEqual(int(v["timeout_ms"]), 240000)
        self.assertEqual(v["tag"], "adgod:schedule-trash1")

    def test_notification_channel_created_once_per_process(self):
        v = self.run_harness("notifier_channel_once")
        self.assertEqual(v["channels"], "1")
        self.assertEqual(v["posted"], "2")

    def test_static_background_contracts(self):
        manifest = ET.fromstring(MANIFEST.read_text())
        android_ns = "{http://schemas.android.com/apk/res/android}"
        receivers = {el.attrib.get(android_ns + "name"): el for el in manifest.findall("application/receiver")}
        boot = receivers[".BootReceiver"]
        actions = {
            action.attrib.get(android_ns + "name")
            for action in boot.findall("intent-filter/action")
        }
        for expected in (
            "android.intent.action.BOOT_COMPLETED",
            "android.intent.action.MY_PACKAGE_REPLACED",
            "android.intent.action.TIME_SET",
            "android.intent.action.TIMEZONE_CHANGED",
        ):
            self.assertIn(expected, actions)
        self.assertNotIn("android.intent.action.DATE_CHANGED", actions)

        scheduler = SCHEDULER.read_text()
        self.assertGreaterEqual(scheduler.count('RootEnv.readForTask(c, "config.md")'), 2)
        self.assertIn("MAX_CONFIG_RETRIES = 3", scheduler)
        self.assertIn("RETRY_DELAY_MS", scheduler)
        self.assertIn("RESULT_RUN_RESCHEDULE_FAILED", scheduler)
        self.assertIn("boolean armed = schedule(c, i, at)", scheduler)
        self.assertNotIn("延迟几分钟", scheduler)

        boot_src = BOOT_RECEIVER.read_text()
        for token in ("ACTION_BOOT_COMPLETED", "ACTION_TIMEZONE_CHANGED",
                      "ACTION_TIME_CHANGED", "ACTION_MY_PACKAGE_REPLACED"):
            self.assertIn(token, boot_src)
        self.assertNotIn("DATE_CHANGED", boot_src)

        recv = SCHEDULE_RECEIVER.read_text()
        for token in ("RESULT_CONFIG_RETRY", "RESULT_CONFIG_STOPPED",
                      "RESULT_RUN_RESCHEDULE_FAILED", "EXTRA_RETRY"):
            self.assertIn(token, recv)
        self.assertIn("pending.finish()", recv)
        self.assertIn("adgod 定时任务已暂停", recv)
        self.assertIn("PowerManager.PARTIAL_WAKE_LOCK", recv)
        self.assertIn("lock.acquire(WAKE_LOCK_TIMEOUT_MS)", recv)
        self.assertIn("if (wakeLock.isHeld()) wakeLock.release()", recv)
        permissions = {
            el.attrib.get(android_ns + "name")
            for el in manifest.findall("uses-permission")
        }
        self.assertIn("android.permission.WAKE_LOCK", permissions)

        notifier = NOTIFIER.read_text()
        self.assertIn("channelReady", notifier)
        self.assertIn("new Notification.Builder(c, CHANNEL)", notifier)
        self.assertIn("FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE", notifier)

        config_asset = CONFIG_ASSET.read_text()
        self.assertNotIn("延迟几分钟", config_asset)
        self.assertIn("一小时以上", config_asset)
        self.assertIn("时区/时间变更", config_asset)
        rule_doc = RULE_DOC.read_text()
        self.assertIn("时区/时间变更", rule_doc)
        self.assertIn("Doze", rule_doc)

        main = MAIN.read_text()
        run_async = extract_fun_body(main, "runAsync", marker="private fun ")
        self.assertLess(
            run_async.index("activity.runOnUiThread"),
            run_async.index("Notifier.maybeNotify(activity, notifyTitle, summary)"),
        )
        self.assertIn("val report = AdgodScheduler.rescheduleAllReport(activity)", main)
        self.assertIn('toast(scheduleReportText(report, "已保存 $display，"))', main)
        self.assertIn("val report = AdgodScheduler.rescheduleAllReport(ctx)", main)
        self.assertIn("val msg = scheduleReportText(report)", main)
        self.assertIn("report.configFailed", main)
        self.assertIn("项时间格式无效", main)
        self.assertIn("项排程失败", main)
        self.assertIn("项未开启", main)
        self.assertIn("省电时可能延后", main)


if __name__ == "__main__":
    unittest.main(verbosity=2)
