#!/usr/bin/env python3
"""Round 5 (theme E) code-quality regressions.

Compiles all real Java sources against tiny Android stubs (so dead-API removals and
refactors are type-checked), executes generated Cleaner shell with `sh -n`, runs
RuleDoc/RootEnv/RootShell/AdgodScheduler harnesses, and statically checks the Kotlin
refactor boundaries that cannot be compiled on this host.
"""

from __future__ import annotations

import datetime
import os
from pathlib import Path
import sys
import re
import shlex
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

REPO = Path(__file__).resolve().parents[1]
APP_SRC = REPO / "app/src/com/adgod/app"
CLEANER = APP_SRC / "Cleaner.java"
ROOT_ENV = APP_SRC / "RootEnv.java"
ROOT_SHELL = APP_SRC / "RootShell.java"
NOTIFIER = APP_SRC / "Notifier.java"
SCHEDULER = APP_SRC / "AdgodScheduler.java"
RULE_DOC = APP_SRC / "RuleDoc.java"
MAIN = APP_SRC / "MainActivity.kt"
SCAN_MODELS = APP_SRC / "ScanModels.kt"
MANIFEST = REPO / "app/AndroidManifest.xml"
ASSETS = REPO / "app/assets/admin"
DOCK_DIR = REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock"
DOCK_INTERNAL = DOCK_DIR / "internal"
SHELL = shlex.split(os.environ.get("ADGOD_TEST_SHELL", "/bin/sh"))

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_common  # noqa: E402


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
  public java.io.File getFilesDir() {
    return new java.io.File(System.getProperty("adgod.cfg.dir", "/tmp"));
  }
  public AssetManager getAssets() { return new AssetManager(); }
  public Object getSystemService(String name) { return null; }
  public int checkSelfPermission(String permission) { return 0; }
}
""",
    "android/content/res/AssetManager.java": """package android.content.res;
import java.io.IOException;
import java.io.InputStream;
public class AssetManager {
  public InputStream open(String name) throws IOException { throw new IOException("stub"); }
}
""",
    "android/content/Intent.java": """package android.content;
public class Intent {
  public static final String ACTION_BOOT_COMPLETED = "android.intent.action.BOOT_COMPLETED";
  public static final String ACTION_TIME_CHANGED = "android.intent.action.TIME_SET";
  public static final String ACTION_TIMEZONE_CHANGED = "android.intent.action.TIMEZONE_CHANGED";
  public static final String ACTION_MY_PACKAGE_REPLACED = "android.intent.action.MY_PACKAGE_REPLACED";
  public Intent(Context context, Class<?> cls) {}
  public Intent setAction(String action) { return this; }
  public Intent putExtra(String key, String value) { return this; }
  public Intent putExtra(String key, int value) { return this; }
  public String getAction() { return ""; }
  public String getStringExtra(String key) { return null; }
  public int getIntExtra(String key, int def) { return def; }
}
""",
    "android/content/BroadcastReceiver.java": """package android.content;
public abstract class BroadcastReceiver {
  public abstract void onReceive(Context context, Intent intent);
  public final PendingResult goAsync() { return new PendingResult(); }
  public static class PendingResult { public void finish() {} }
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
    "android/util/Base64.java": """package android.util;
public class Base64 {
  public static final int NO_WRAP = 2;
  public static String encodeToString(byte[] input, int flags) {
    return java.util.Base64.getEncoder().encodeToString(input);
  }
}
""",
    "android/util/Log.java": """package android.util;
public class Log {
  public static int w(String tag, String msg) { return 0; }
  public static int w(String tag, String msg, Throwable t) { return 0; }
}
""",
    "android/app/AlarmManager.java": """package android.app;
import android.content.Context;
import android.content.Intent;
public class AlarmManager {
  public static final int RTC_WAKEUP = 1;
  public void setAndAllowWhileIdle(int type, long at, PendingIntent pi) {}
  public void cancel(PendingIntent pi) {}
}
""",
    "android/app/PendingIntent.java": """package android.app;
import android.content.Context;
import android.content.Intent;
public class PendingIntent {
  public static final int FLAG_UPDATE_CURRENT = 1;
  public static final int FLAG_IMMUTABLE = 2;
  public static PendingIntent getBroadcast(Context c, int code, Intent i, int flags) {
    return new PendingIntent();
  }
  public static PendingIntent getActivity(Context c, int code, Intent i, int flags) {
    return new PendingIntent();
  }
}
""",
    "android/app/Notification.java": """package android.app;
import android.content.Context;
public class Notification {
  public static class Builder {
    public Builder(Context c, String channel) {}
    public Builder setSmallIcon(int icon) { return this; }
    public Builder setContentTitle(CharSequence title) { return this; }
    public Builder setContentText(CharSequence text) { return this; }
    public Builder setAutoCancel(boolean cancel) { return this; }
    public Builder setContentIntent(PendingIntent intent) { return this; }
    public Notification build() { return new Notification(); }
  }
}
""",
    "android/app/NotificationChannel.java": """package android.app;
public class NotificationChannel {
  public NotificationChannel(String id, CharSequence name, int importance) {}
}
""",
    "android/app/NotificationManager.java": """package android.app;
public class NotificationManager {
  public static final int IMPORTANCE_LOW = 2;
  public void createNotificationChannel(NotificationChannel channel) {}
  public boolean areNotificationsEnabled() { return true; }
  public void notify(int id, Notification notification) {}
}
""",
    "com/adgod/app/MainActivity.java": """package com.adgod.app;
public class MainActivity {}
""",
    "com/adgod/app/QualityHarness.java": """package com.adgod.app;
public class QualityHarness {
  public static void main(String[] args) {
    android.content.Context ctx = new android.content.Context();
    if ("ruledoc".equals(args[0])) {
      System.out.print(RuleDoc.docFor(args[1]));
    } else if ("rootenv".equals(args[0])) {
      System.out.print(RootEnv.fileNameOf(args[1]) + "|" + RootEnv.displayNameOf(args[2]) + "|" + RootEnv.CONF.length);
    } else if ("rootshell".equals(args[0])) {
      RootShell.Result ok = new RootShell.Result(0, "out", "err");
      RootShell.Result timeout = new RootShell.Result(RootShell.Result.TIMEOUT, "", "");
      System.out.print(RootShell.quote("a'b") + "|" + ok.ok() + "|" + timeout.timeout + "|" + ok.combined());
    } else if ("rootlock".equals(args[0])) {
      final java.util.concurrent.CountDownLatch go = new java.util.concurrent.CountDownLatch(1);
      final long[] ends = new long[2];
      final String[] outs = new String[2];
      Thread[] th = new Thread[2];
      for (int i = 0; i < 2; i++) {
        final int k = i;
        th[i] = new Thread(new Runnable() { public void run() {
          try { go.await(); } catch (InterruptedException e) { return; }
          RootShell.Result r = RootShell.exec("echo " + k, 8000L);
          outs[k] = r.out.trim();
          ends[k] = System.currentTimeMillis();
        } });
        th[i].start();
      }
      long t0 = System.currentTimeMillis();
      go.countDown();
      for (Thread t : th) { try { t.join(15000L); } catch (InterruptedException e) {} }
      System.out.print((ends[0] - t0) + "|" + (ends[1] - t0) + "|"
          + outs[0] + "," + outs[1] + "|" + RootShell.execBusy());
    } else if ("rootlong".equals(args[0])) {
      char[] padding = new char[512 * 1024];
      java.util.Arrays.fill(padding, 'x');
      String payload = "#" + new String(padding) + "\\nprintf payload-ok\\n";
      RootShell.Result result = RootShell.exec(payload, 15000L);
      System.out.print(result.exit + "|" + result.out.trim());
    } else if ("trigger".equals(args[0])) {
      System.out.print(AdgodScheduler.nextTrigger(args[1]));
    } else if ("script".equals(args[0])) {
      System.out.print(Cleaner.scriptFor(ctx, args[1]));
    } else if ("scanlist".equals(args[0])) {
      System.out.print(Cleaner.scanListScript(ctx, args[1]));
    } else if ("estimate".equals(args[0])) {
      System.out.print(Cleaner.estimateScript(ctx, new String[]{args[1]}));
    } else if ("dump".equals(args[0])) {
      for (String[] task : Cleaner.TASKS) {
        String id = task[0];
        System.out.print("<<<SCRIPT:" + id + ">>>\\n");
        System.out.print(Cleaner.scriptFor(ctx, id));
        if (Cleaner.isSelectable(id)) {
          System.out.print("\\n<<<SCANLIST:" + id + ">>>\\n");
          System.out.print(Cleaner.scanListScript(ctx, id));
        }
        System.out.print("\\n<<<END>>>\\n");
      }
      System.out.print("<<<ESTIMATE:trash1>>>\\n");
      System.out.print(Cleaner.estimateScript(ctx, new String[]{"trash1"}));
      System.out.print("\\n<<<END>>>\\n");
    }
  }
}
""",
}


class CodeQualityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compiled = tempfile.TemporaryDirectory(prefix="adgod-quality-java-")
        root = Path(cls.compiled.name)
        stub_paths = []
        for rel, content in STUBS.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)
            stub_paths.append(str(p))
        real_java = [str(p) for p in sorted(APP_SRC.glob("*.java"))]
        cls.classes = root / "classes"
        cls.classes.mkdir()
        result = subprocess.run(
            ["javac", "--release", "17", "-d", str(cls.classes)] + stub_paths + real_java,
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            raise AssertionError("javac failed:\n" + result.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.compiled.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="adgod-quality-run-")
        self.addCleanup(self.temp.cleanup)
        self.cfg = Path(self.temp.name) / "cfg"
        self.admin = self.cfg / "admin"
        self.admin.mkdir(parents=True)
        self.write_cfg("config.md", "回收站=0\nSQLite额外优化=0\n")
        self.write_cfg("scan.md", "重复最小MB=1\n大文件阈值MB=50\n旧文件天数=90\n截图天数=180\n")
        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=app\n强制重新编译=1\n加速编译=1\n")
        for name in ("whitelist.md", "blacklist.md", "file_sort.md", "mounter_mover.md"):
            self.write_cfg(name, "")

    def write_cfg(self, name, text):
        (self.admin / name).write_text(text)

    def java(self, *args):
        r = subprocess.run(
            ["java", "-Dadgod.cfg.dir=" + str(self.cfg), "-cp", str(self.classes),
             "com.adgod.app.QualityHarness"] + list(args),
            check=True, capture_output=True, text=True,
        )
        return r.stdout

    def assert_shell_syntax(self, script, label):
        r = subprocess.run(SHELL + ["-n"], input=script, text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, f"{label}: {r.stderr}")

    # ------------------------------------------------------------ Cleaner.java

    def test_cleaner_dead_code_removed_and_dedup_contract(self):
        source = CLEANER.read_text()
        for dead in (
            "adgod_size", "coversWhite", "trashInfoScript",
            "public static String estimateScript(Context c, String id)",
            "oldFile(Context c, boolean selection)", "boolean selection",
        ):
            self.assertNotIn(dead, source, f"dead Cleaner token still present: {dead}")
        self.assertNotIn("diff=$((after-before))", source)
        self.assertGreaterEqual(source.count("APP_DATA_BASES"), 5)
        self.assertGreaterEqual(source.count("COMMON_SCAN_DIRS"), 4)
        self.assertGreaterEqual(source.count("LOG_FIND"), 3)
        self.assertGreaterEqual(source.count("TMP_LOG_FIND"), 3)
        # Round 14: shared package-dir accumulation and dex2 loop constants.
        self.assertEqual(source.count("StringBuilder dirs = new StringBuilder();"), 1)
        self.assertIn(
            "private static void appendPackageCacheDirs(StringBuilder sb, String[] pkgs, boolean codeCache)",
            source,
        )
        self.assertIn("appendPackageCacheDirs(sb, pkgs, true)", source)
        self.assertIn("appendPackageCacheDirs(sb, pkgs, false)", source)
        self.assertEqual(source.count("appendPackageCacheDirs"), 3)
        self.assertEqual(
            source.count('String pmListLoop = "while IFS= read -r p; do '), 1)
        self.assertEqual(source.count("sb.append(pmListLoop)"), 2)
        # 第 289 轮：packageParseSh 拆成 packageLinesSh（app/dex2）与 packageIndexSh（corpse）两变体。
        self.assertNotIn("packageParseSh()", source)
        self.assertEqual(source.count("packageLinesSh()"), 3)
        self.assertEqual(source.count("packageIndexSh()"), 3)
        self.assertEqual(
            source.count('String selfSkip = "case \\"$p\\" in com.adgod.app) continue;; esac; "'), 1)
        self.assertEqual(source.count("append(selfSkip)"), 2)

        dump = self.java("dump")
        markers = list(re.finditer(r"<<<(SCRIPT|SCANLIST|ESTIMATE):([^>]+)>>>\n", dump))
        blocks = []
        for i, marker in enumerate(markers):
            end = markers[i + 1].start() if i + 1 < len(markers) else len(dump)
            body = dump[marker.end():end]
            if body.endswith("\n"):
                body = body[:-1]
            if body.endswith("\n<<<END>>>"):
                body = body[:-len("\n<<<END>>>")]
            elif body.endswith("<<<END>>>"):
                body = body[:-len("<<<END>>>")]
            blocks.append((marker.group(1), marker.group(2), body))
        self.assertEqual(len(blocks), 28 + 7 + 1)
        for kind, task_id, script in blocks:
            self.assertNotIn("adgod_size", script, f"{kind}:{task_id}")
            self.assert_shell_syntax(script, f"{kind}:{task_id}")

        scripts = {(kind, task_id): body for kind, task_id, body in blocks}
        oldfile = scripts[("SCRIPT", "oldfile")]
        self.assertIn("旧文件报告（只报告）", oldfile)
        self.assertIn('printf "%s 字节  %s\\n"', oldfile)
        self.assertNotIn("ADGOD_ITEM\t", oldfile)
        oldfile_scan = scripts[("SCANLIST", "oldfile")]
        self.assertIn("ADGOD_ITEM_B64", oldfile_scan)
        self.assertIn("ADGOD_SCAN_DONE", oldfile_scan)

    def test_root_shell_serializes_concurrent_exec(self):
        import os
        bindir = Path(self.temp.name) / "su-bin"
        bindir.mkdir()
        su = bindir / "su"
        su.write_text("#!/bin/sh\n[ $# -eq 0 ] || { echo \"argv-too-long:$#\" >&2; exit 7; }\ncmd=$(cat)\nsleep 0.8\necho \"ran:$cmd\"\n")
        su.chmod(0o755)
        env = os.environ.copy()
        env["PATH"] = str(bindir) + ":" + env.get("PATH", "")
        r = subprocess.run(
            ["java", "-Dadgod.cfg.dir=" + str(self.cfg), "-cp", str(self.classes),
             "com.adgod.app.QualityHarness", "rootlock"],
            check=True, capture_output=True, text=True, env=env,
        )
        e0, e1, outs, busy = r.stdout.strip().split("|", 3)
        self.assertEqual(sorted(outs.split(",")), ["ran:echo 0", "ran:echo 1"], r.stdout)
        # 两次调用同时发起：串行执行时总时长约 1.6s，且两者完成时间相差约 0.8s。
        self.assertGreaterEqual(max(int(e0), int(e1)), 1400, r.stdout)
        self.assertGreaterEqual(abs(int(e0) - int(e1)), 500, r.stdout)
        self.assertEqual(busy, "false")
        source = ROOT_SHELL.read_text()
        self.assertIn("private static final ReentrantLock EXEC_LOCK = new ReentrantLock(true);", source)
        self.assertIn("EXEC_LOCK.lock();", source)
        self.assertIn("private static Result execRaw(String cmd, long timeoutMs)", source)
        self.assertIn("Result r = execRaw(\"id -u\", 6000L);", source)

    def test_dex2_force_recompile_flag_follows_config(self):
        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=app\n强制重新编译=0\n加速编译=1\n")
        no_force = self.java("script", "dex2")
        self.assert_shell_syntax(no_force, "dex2 force=0")
        no_force_cmds = [part for part in no_force.split(";") if "cmd package compile" in part]
        self.assertEqual(len(no_force_cmds), 2, no_force_cmds)
        for cmd in no_force_cmds:
            self.assertNotRegex(cmd, r"\s-f(?:\s|\"|$)", cmd)

        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=app\n强制重新编译=1\n加速编译=1\n")
        forced = self.java("script", "dex2")
        self.assert_shell_syntax(forced, "dex2 force=1")
        forced_cmds = [part for part in forced.split(";") if "cmd package compile" in part]
        self.assertEqual(len(forced_cmds), 2, forced_cmds)
        self.assertIn("-f -j 4", forced_cmds[0])
        self.assertIn("-f \"$p\"", forced_cmds[1])

    # ------------------------------------------------------- docs & RuleDoc

    def test_rule_doc_and_assets_are_consistent(self):
        scheduler = SCHEDULER.read_text()
        time_keys = re.findall(r'\{"[a-z0-9]+", "[^"]+", "([^"]+)"\}', scheduler)
        self.assertEqual(len(time_keys), 12)
        config_doc = self.java("ruledoc", "配置文件.md")
        for key in time_keys:
            self.assertIn(key + "=", config_doc, f"config template missing {key}")

        mover_doc = self.java("ruledoc", "MounterMover.md")
        mover_rules = [
            line.strip() for line in (ASSETS / "mounter_mover.md").read_text().splitlines()
            if "|" in line and not line.strip().startswith("#")
        ]
        self.assertGreaterEqual(len(mover_rules), 5)
        for rule in mover_rules:
            self.assertIn(rule, mover_doc, f"mover template missing {rule}")

        dex_doc = self.java("ruledoc", "Dex2oat.md")
        for token in ("quicken", "通配", "强制重新编译", "0=只补编译未编译的"):
            self.assertIn(token, dex_doc)
        black_doc = self.java("ruledoc", "黑名单.md")
        self.assertIn("白名单子路径在删除时仍受保护", black_doc)
        self.assertNotIn("作为白名单祖先", black_doc)
        scan_doc = self.java("ruledoc", "扫描规则.md")
        self.assertIn("分析八项", scan_doc)
        rule_doc_src = RULE_DOC.read_text()
        self.assertNotIn("templateFor", rule_doc_src)

        # RuleDoc stays Android-free (standalone javac), so its name table is a
        # deliberate copy; lock it to RootEnv.CONF so the two cannot drift.
        internal = re.findall(
            r'"([a-z0-9_]+\.md)"',
            re.search(r"String\[\] INTERNAL = \{(.*?)\};", rule_doc_src, re.S).group(1),
        )
        display = re.findall(
            r'"([^"]+)"',
            re.search(r"String\[\] DISPLAY = \{(.*?)\};", rule_doc_src, re.S).group(1),
        )
        conf = re.findall(r'\{"([a-z0-9_]+\.md)",\s*"([^"]+)"\}', ROOT_ENV.read_text())
        self.assertEqual(len(conf), 7)
        self.assertEqual(list(zip(internal, display)), conf)

        scan_asset = (ASSETS / "scan.md").read_text()
        self.assertIn("分析八项", scan_asset)
        self.assertNotIn("分析五项", scan_asset)
        dex_asset = (ASSETS / "dex2oat.md").read_text()
        for token in ("quicken", "通配", "等同于 app"):
            self.assertIn(token, dex_asset)
        self.assertNotIn("包名正则", dex_asset)
        self.assertNotIn("但会打印明细", dex_asset)
        black_asset = (ASSETS / "blacklist.md").read_text()
        self.assertIn("不支持 /data/data", black_asset)
        self.assertIn("写入会被忽略", black_asset)
        sort_asset = (ASSETS / "file_sort.md").read_text()
        self.assertIn("文件名前加时间戳", sort_asset)
        self.assertNotIn("自动追加时间戳", sort_asset)

    # --------------------------------------------------------- Java helpers

    def test_java_helpers_compile_and_dead_apis_removed(self):
        env_source = ROOT_ENV.read_text()
        shell_source = ROOT_SHELL.read_text()
        notifier_source = NOTIFIER.read_text()
        scheduler_source = SCHEDULER.read_text()
        for dead in ("dirOf(", "fileOf(", "readRaw(", "readDefault(", "writeRaw("):
            self.assertNotIn(dead, env_source)
        self.assertNotIn("pair[0].equals(pair[1])", env_source)
        for dead in (
            "execSh", "execQuiet", "suAvailable", "runOnce", "rootCheck",
            "pathExists", "SU_CANDIDATES", "closeQuietly(OutputStream",
            "public static String which(",
        ):
            self.assertNotIn(dead, shell_source)
        self.assertIn('whichInPath("su")', shell_source)
        self.assertIn("-101 中断", shell_source)
        self.assertNotIn("SDK_INT >= 26", notifier_source)
        self.assertNotIn("SDK_INT >= 23", notifier_source)
        self.assertIn("new Notification.Builder(c, CHANNEL)", notifier_source)
        self.assertIn("FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE", notifier_source)
        self.assertNotIn("static String valueOf(", scheduler_source)
        self.assertIn("static String configValue(", scheduler_source)

        self.assertEqual(self.java("rootenv", "配置文件.md", "scan.md"), "config.md|扫描规则.md|7")
        self.assertEqual(self.java("rootenv", "../config.md", "unknown"), "config.md|unknown|7")
        self.assertEqual(
            self.java("rootshell"), "'a'\\''b'|true|true|out\nerr",
        )

        for bad in ("", "abc", "1:2", "24:00", "23:60", "1:23:45", "-1:00"):
            self.assertEqual(self.java("trigger", bad), "-1", bad)
        ts = int(self.java("trigger", "12:30"))
        self.assertGreater(ts, int(datetime.datetime.now().timestamp() * 1000))
        dt = datetime.datetime.fromtimestamp(ts / 1000.0)
        self.assertEqual((dt.hour, dt.minute, dt.second), (12, 30, 0))

        manifest = ET.fromstring(MANIFEST.read_text())
        self.assertNotIn("{http://schemas.android.com/apk/res/android}versionCode", manifest.attrib)
        self.assertNotIn("{http://schemas.android.com/apk/res/android}versionName", manifest.attrib)
        gradle = (REPO / "app/build.gradle.kts").read_text()
        self.assertIn('versionName = "3.5.1"', gradle)
        self.assertIn("versionCode = 54", gradle)
        perms = {el.attrib.get("{http://schemas.android.com/apk/res/android}name") for el in manifest.findall("uses-permission")}
        self.assertIn("android.permission.RECEIVE_BOOT_COMPLETED", perms)
        self.assertIn("android.permission.POST_NOTIFICATIONS", perms)

    # ------------------------------------------------------- MainActivity

    def test_main_activity_dedup_and_scan_models_split(self):
        main = MAIN.read_text()
        self.assertIn('private const val RULE_DOC_TITLE = "规则说明与模板"', main)
        self.assertIn("state.textDialogTitle = RULE_DOC_TITLE", main)
        self.assertIn("if (state.textDialogTitle == RULE_DOC_TITLE)", main)
        self.assertIn("takeUnless { it == RULE_DOC_TITLE }", main)
        self.assertNotIn("RuleDoc.intro() +", main)
        self.assertNotIn("RuleDoc.templateFor", main)

        self.assertIn("fun confirmClearLog()", main)
        self.assertGreaterEqual(main.count("state.confirmClearLog()"), 2)
        self.assertIn("private fun DialogNote(", main)
        self.assertGreaterEqual(main.count("DialogNote("), 6)
        self.assertIn("private fun FormDialog(", main)
        self.assertGreaterEqual(main.count("FormDialog("), 3)
        self.assertIn("private fun guardIdle()", main)
        self.assertGreaterEqual(main.count("guardIdle()"), 7)
        self.assertNotIn('if (running) { toast("正在执行，请稍候"); return }', main)

        self.assertIn("private val OneClickTaskConfigKeys = listOf(", main)
        enabled = re.search(r"fun enabledIds\(\): List<String> \{(.*?)\n    \}", main, re.S).group(1)
        self.assertIn("OneClickTaskConfigKeys.filter", enabled)
        self.assertIn("configKey", enabled)
        self.assertNotIn("val map = listOf(", enabled)

        self.assertIn("private fun Modifier.pageScroll(bottomPad: Dp): Modifier", main)
        self.assertEqual(main.count("Modifier.pageScroll(bottomPad)"), 2)
        self.assertEqual(main.count("fillMaxSize().verticalScroll(rememberScrollState(), overscrollEffect = null)"), 1)
        self.assertIn("displayCandidatePath(item.third)", main)

        self.assertIn("import androidx.compose.ui.unit.Dp", main)
        self.assertIn("import java.math.BigInteger", main)
        for unused in ("import android.util.Base64", "import java.nio.ByteBuffer",
                       "import java.nio.charset.CharacterCodingException",
                       "import java.nio.charset.CodingErrorAction"):
            self.assertNotIn(unused, main)
        self.assertNotIn("androidx.compose.ui.unit.Dp", main.replace("import androidx.compose.ui.unit.Dp", ""))
        self.assertNotIn("java.math.BigInteger", main.replace("import java.math.BigInteger", ""))

        scan_models = SCAN_MODELS.read_text()
        for token in (
            "internal class ScanItem", "internal class ScanSelection",
            "internal fun decodeProtocolPath", "internal fun displayCandidatePath",
        ):
            self.assertIn(token, scan_models)
        for moved in ("class ScanItem(", "class ScanSelection(", "fun decodeProtocolPath(", "fun displayCandidatePath("):
            self.assertNotIn(moved, main)

    # ---------------------------------------------------------- liquid-dock

    def test_liquid_dock_dead_code_and_dedup(self):
        geometry = (DOCK_DIR / "DockGeometry.kt").read_text()
        self.assertNotIn("horizontalOverhang", geometry)
        self.assertNotIn("height: Dp = 64.dp", geometry)
        self.assertNotIn("fabSize: Dp = height", geometry)
        self.assertIn("fabSize: Dp,", geometry)

        lens_scale = (DOCK_INTERNAL / "DockLensScale.kt").read_text()
        self.assertIn("private val usableMaxWidth = Math.nextDown(maxWidth)", lens_scale)
        self.assertEqual(lens_scale.count("Math.nextDown(maxWidth)"), 1)
        self.assertGreaterEqual(lens_scale.count("usableMaxWidth"), 4)

        tabs = (DOCK_INTERNAL / "LiquidBottomTabs.kt").read_text()
        for gone in ("DockSettledPage", "BaseContactShadowCache", "AnimatedVisibility", "Slot 3"):
            self.assertNotIn(gone, tabs)
        self.assertIn("fun drawLayer(cy: Float, paint: Paint)", tabs)
        for call in (
            "drawLayer(bodyCy + h * 0.075f, ambientHalo.paint)",
            "drawLayer(bodyCy + h * 0.026f, midCushion.paint)",
            "drawLayer(bodyCy + h * 0.009f, contactOcclusion.paint)",
        ):
            self.assertIn(call, tabs)
        self.assertIn("remember(baseReplay) { replayOnDraw(baseReplay) }", tabs)
        self.assertIn("remember(labelReplay) { replayOnDraw(labelReplay) }", tabs)
        self.assertIn("drawDockFallbackSurface(surfaceColor)", tabs)
        self.assertNotIn("drawRect(surfaceColor)", tabs)

        replay = (DOCK_INTERNAL / "BackdropReplay.kt").read_text()
        self.assertIn("internal fun replayOnDraw(replay: BackdropReplay): ContentDrawScope.() -> Unit", replay)
        self.assertIn("replay.replay = true", replay)
        self.assertIn("replay.replay = false", replay)

        highlight = (DOCK_INTERNAL / "InteractiveHighlight.kt").read_text()
        self.assertNotIn("uniform float2 size", highlight)
        self.assertNotIn('setFloatUniform("size"', highlight)
        self.assertIn("private val animationScope: CoroutineScope", highlight)
        self.assertIn("private val position: (size: Size, offset: Offset) -> Offset", highlight)
        self.assertIn("val shaderPosition = position(size, offset)", highlight)
        self.assertNotIn("val position = position(", highlight)

        gesture = (DOCK_INTERNAL / "DragGestureInspector.kt").read_text()
        self.assertIn("onDragEnd: () -> Unit", gesture)
        self.assertIn("onDrag: (change: PointerInputChange) -> Unit", gesture)
        self.assertNotIn("positionChange", gesture)
        self.assertNotIn("Offset", gesture)
        self.assertIn("onDrag(drag)", gesture)
        self.assertIn("onDrag(it)", gesture)
        self.assertIn("onDragEnd()", gesture)

        damped = (DOCK_INTERNAL / "DampedDragAnimation.kt").read_text()
        self.assertIn("fun lift(slot: Float) {\n        targetSlot = slot\n        phase = DockMotionPhase.Lift", damped)
        self.assertIn("motion.lift(slot)", damped)
        self.assertNotIn("motion.release(slot)\n        motion.lift()", damped)
        self.assertIn("{ change -> handleDrag(change.position) }", damped)

        colors = (DOCK_DIR / "LiquidDockColors.kt").read_text()
        self.assertIn("internal fun DrawScope.drawDockFallbackSurface(surfaceColor: Color)", colors)
        button = (DOCK_INTERNAL / "LiquidButton.kt").read_text()
        self.assertIn("fun buttonTransform(size: Size, maxDragScalePx: Float): ButtonTransform", button)
        self.assertEqual(button.count("buttonTransform(size, maxDragScalePx)"), 2)
        self.assertIn("val maxDragScalePx = with(density) { 4f.dp.toPx() }", button)
        self.assertNotIn("buttonTransform(size, 4f.dp.toPx())", button)
        self.assertEqual(button.count("computeButtonTransform("), 2)
        self.assertIn("drawDockFallbackSurface(surfaceColor)", button)
        self.assertNotIn("drawRect(surfaceColor)", button)
        self.assertIn("if (surfaceColor.isSpecified) drawDockFallbackSurface(surfaceColor)", button)

    # ------------------------------------------------------ shared test fixtures

    def test_shared_test_fixtures_single_source_of_truth(self):
        tools_dir = Path(__file__).resolve().parent
        common = (tools_dir / "test_common.py").read_text()
        for token in (
            "class CleanerSandboxTest(unittest.TestCase)",
            "def compile_cleaner(workdir: Path) -> Path",
            "def trash_shell_helper(include_move: bool = True) -> str",
            "def extract_kotlin_block(source: str, signature_prefix: str) -> str",
            'def extract_fun_body(source: str, name: str, marker: str = "fun ") -> str',
            "def kotlin_string_literal_to_python(literal: str) -> str",
            "def record(dest: Path | str, orig: Path | str) -> str",
            "def b64(text: str) -> str",
            "CLEANER_STUBS = {",
        ):
            self.assertIn(token, common)
        self.assertEqual(common.count("depth = 0"), 1)

        dependents = [
            "test_battery_background.py", "test_cleanup_perf.py", "test_core_logic.py",
            "test_glass_render.py", "test_security_safety.py", "test_size_startup.py",
            "test_trash_legacy_warnings.py", "test_ui_details.py",
        ]
        for name in dependents:
            src = (tools_dir / name).read_text()
            self.assertIn("from test_common import", src, name)
            for dup in (
                "def kotlin_string_literal_to_python(", "def record(",
                "def b64(", "def unb64(", "def esc(", "class CleanerSandboxTest",
                "def compile_cleaner(", "def trash_shell_helper(",
                "private class Export", "public class Export",
            ):
                self.assertNotIn(dup, src, f"{name} duplicates {dup}")
        stub_owners = [
            p.name for p in tools_dir.glob("test_*.py")
            if p.name != "test_code_quality.py"
            and "com/adgod/app/Export.java" in p.read_text()
        ]
        self.assertEqual(stub_owners, ["test_common.py"])

        self.assertEqual(
            test_common.extract_fun_body("fun a() {\n  if (x) {\n  }\n}", "a"),
            "fun a() {\n  if (x) {\n  }\n}",
        )
        self.assertEqual(
            test_common.kotlin_string_literal_to_python(r'a\tb\\c\"d'),
            'a\tb\\c"d',
        )
        rec = test_common.record("/dest 目录", "/orig")
        self.assertTrue(rec.startswith("ADGOD_TRASH_V2\t"))
        fields = rec.rstrip("\n").split("\t")
        self.assertEqual(test_common.unb64(fields[1]), "/dest 目录")
        self.assertEqual(len(test_common.unb64(fields[2])), len("/orig"))
        self.assertEqual(test_common.esc(None), "<null>")
        self.assertEqual(test_common.esc("a\nb\tc"), "a\\nb\\tc")

        with tempfile.TemporaryDirectory(prefix="adgod-common-check-") as tmp:
            classes = test_common.compile_cleaner(Path(tmp))
            cfg = Path(tmp) / "cfg"
            cfg.mkdir()
            (cfg / "config.md").write_text("回收站=0\n")
            r = subprocess.run(
                ["java", "-Dadgod.cfg.dir=" + str(cfg), "-cp", str(classes),
                 "com.adgod.app.Export", "script", "trash1"],
                check=True, capture_output=True, text=True,
            )
            # 第 284 轮：零引用的 adgod_disp() 死函数已删除，仅保留 ADGOD_LF/CR 变量。
            self.assertNotIn("adgod_disp", r.stdout)
            self.assertIn("ADGOD_LF=", r.stdout)
        helper = test_common.trash_shell_helper(include_move=False)
        self.assertIn("adgod_lock_index()", helper)
        self.assertIn("adgod_index_key()", helper)
        self.assertNotIn("adgod_disp", helper)
        # 恢复/清空/列表用的 shell helper 不携带移动函数库。
        self.assertNotIn("adgod_trash_move_locked()", helper)


class SuArgLengthRegressionTest(unittest.TestCase):
    """v3.5.0 真机全任务 error=7: 脚本整段作 su -c 参数超长。死规矩回归。"""

    def test_script_never_in_argv(self):
        src = (REPO / "app/src/com/adgod/app/RootShell.java").read_text()
        self.assertNotIn('"-c", cmd', src)
        self.assertNotIn('"-c",cmd', src)
        self.assertIn('spawn(new String[]{su}, cmd, timeoutMs)', src)
        # 脚本经 stdin 写入
        self.assertIn('p.getOutputStream()', src)
        self.assertIn('stdin.write(scriptBytes)', src)

    def test_no_other_process_spawn_with_dash_c(self):
        for f in (REPO / "app/src").rglob("*"):
            if f.suffix in (".java", ".kt"):
                self.assertNotIn('"-c"', f.read_text(), str(f))


class SuArgLengthRegressionTest(unittest.TestCase):
    """v3.5.0 真机全任务 error=7: 脚本整段作 su -c 参数超长。死规矩回归。"""

    def test_script_never_in_argv(self):
        src = (REPO / "app/src/com/adgod/app/RootShell.java").read_text()
        self.assertNotIn('"-c", cmd', src)
        self.assertNotIn('"-c",cmd', src)
        self.assertIn('spawn(new String[]{su}, cmd, timeoutMs)', src)
        # 脚本经 stdin 写入
        self.assertIn('p.getOutputStream()', src)
        self.assertIn('stdin.write(scriptBytes)', src)

    def test_no_other_process_spawn_with_dash_c(self):
        for f in (REPO / "app/src").rglob("*"):
            if f.suffix in (".java", ".kt"):
                self.assertNotIn('"-c"', f.read_text(), str(f))

    def test_long_script_is_fed_to_su_over_stdin(self):
        import os

        bindir = Path(self.temp.name) / "long-su-bin"
        bindir.mkdir()
        su = bindir / "su"
        su.write_text("#!/bin/sh\n[ $# -eq 0 ] || exit 7\nexec /bin/sh\n")
        su.chmod(0o755)
        env = os.environ.copy()
        env["PATH"] = str(bindir) + ":" + env.get("PATH", "")
        result = subprocess.run(
            ["java", "-Dadgod.cfg.dir=" + str(self.cfg), "-cp", str(self.classes),
             "com.adgod.app.QualityHarness", "rootlong"],
            check=True, capture_output=True, text=True, env=env, timeout=20,
        )
        self.assertEqual(result.stdout, "0|payload-ok", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class SuArgLengthRegressionTest(unittest.TestCase):
    """v3.5.0 真机全任务 error=7: 脚本整段作 su -c 参数超长。死规矩回归。"""

    def test_script_never_in_argv(self):
        src = (REPO / "app/src/com/adgod/app/RootShell.java").read_text()
        self.assertNotIn('"-c", cmd', src)
        self.assertNotIn('"-c",cmd', src)
        self.assertIn('spawn(new String[]{su}, cmd, timeoutMs)', src)
        # 脚本经 stdin 写入
        self.assertIn('p.getOutputStream()', src)
        self.assertIn('stdin.write(scriptBytes)', src)

    def test_no_other_process_spawn_with_dash_c(self):
        for f in (REPO / "app/src").rglob("*"):
            if f.suffix in (".java", ".kt"):
                self.assertNotIn('"-c"', f.read_text(), str(f))
