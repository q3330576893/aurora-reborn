#!/usr/bin/env python3
"""Round 8 (theme H) core-logic regression tests.

The host has no Android SDK or Kotlin compiler, so this suite combines:
- compiling the real Java sources (Cleaner/RootEnv/RootShell/AdgodScheduler) against
  tiny Android stubs and executing them through a harness;
- running the real generated shell scripts and embedded Kotlin shell templates in
  isolated temporary filesystems with `sh -n` syntax checks;
- source-contract assertions for Kotlin logic that cannot be executed here
  (ScanModels/FrameMetricsRecorder/MainActivity parsing and UI state).

Deliberately not covered here because they require a device/Android build:
FrameMetricsRecorder callback threading, Compose recomposition, real root shell
timing/Doze behavior, and APK startup metrics.
"""

from __future__ import annotations

import base64
import os
import sys
from pathlib import Path
import re
import shlex
import subprocess
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_common import (  # noqa: E402
    APP_SRC, CLEANER, MAIN, REPO, SHELL,
    b64, esc, extract_fun_body, kotlin_string_literal_to_python, record, unb64,
)

ROOT_ENV = APP_SRC / "RootEnv.java"
ROOT_SHELL = APP_SRC / "RootShell.java"
SCHEDULER = APP_SRC / "AdgodScheduler.java"
ROOT_DIRECTORY = APP_SRC / "RootDirectory.kt"
SCAN_MODELS = APP_SRC / "ScanModels.kt"
FRAME_METRICS = APP_SRC / "FrameMetricsRecorder.kt"
ASSETS = REPO / "app/assets"
CONFIG_ASSET = ASSETS / "admin/config.md"


STUBS = {
    "android/content/Context.java": """package android.content;
import android.content.res.AssetManager;
public class Context {
  public static final String ALARM_SERVICE = "alarm";
  public static final String NOTIFICATION_SERVICE = "notification";
  public java.io.File getFilesDir() {
    return new java.io.File(System.getProperty("adgod.files.dir", "/tmp/adgod-files"));
  }
  public AssetManager getAssets() { return new AssetManager(); }
  public Object getSystemService(String name) { return null; }
  public int checkSelfPermission(String permission) { return 0; }
}
""",
    "android/content/res/AssetManager.java": """package android.content.res;
import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.io.InputStream;
public class AssetManager {
  public InputStream open(String name) throws IOException {
    String dir = System.getProperty("adgod.assets.dir");
    if (dir == null) throw new IOException("no assets dir");
    File f = new File(dir, name);
    if (!f.isFile()) throw new IOException("missing asset " + name);
    return new FileInputStream(f);
  }
}
""",
    "android/content/Intent.java": """package android.content;
public class Intent {
  public Intent(Context context, Class<?> cls) {}
  public Intent setAction(String action) { return this; }
  public Intent putExtra(String key, String value) { return this; }
  public Intent putExtra(String key, int value) { return this; }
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
    "com/adgod/app/ScheduleReceiver.java": """package com.adgod.app;
public class ScheduleReceiver {}
""",
    "com/adgod/app/LogicHarness.java": r"""package com.adgod.app;

import android.content.Context;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.List;

public class LogicHarness {
  private static Context ctx() { return new Context(); }
  private static String b64(String s) {
    return Base64.getEncoder().encodeToString(s.getBytes(StandardCharsets.UTF_8));
  }
  private static String unb64(String s) {
    return new String(Base64.getDecoder().decode(s), StandardCharsets.UTF_8);
  }
  private static String esc(String s) {
    if (s == null) return "<null>";
    return s.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t");
  }
  private static Object call(String name, Class<?>[] types, Object... args) throws Exception {
    Method m = Cleaner.class.getDeclaredMethod(name, types);
    m.setAccessible(true);
    return m.invoke(null, args);
  }
  public static void main(String[] args) throws Exception {
    String mode = args[0];
    if ("saturatingadd".equals(mode)) {
      System.out.print(Cleaner.saturatingAdd(Long.parseLong(args[1]), Long.parseLong(args[2])));
    } else if ("logtail".equals(mode)) {
      System.out.print(b64(LogTail.read(new java.io.File(args[1]))));
    } else if ("parsestats".equals(mode)) {
      long[] r = Cleaner.parseStats(unb64(args[1]));
      System.out.print(r[0] + "|" + r[1]);
    } else if ("parsestatsnull".equals(mode)) {
      long[] r = Cleaner.parseStats(null);
      System.out.print(r[0] + "|" + r[1]);
    } else if ("parsepartialstats".equals(mode)) {
      long[] r = Cleaner.parsePartialStats(unb64(args[1]));
      System.out.print(r[0] + "|" + r[1]);
    } else if ("parsepartialstatsnull".equals(mode)) {
      long[] r = Cleaner.parsePartialStats(null);
      System.out.print(r[0] + "|" + r[1]);
    } else if ("val".equals(mode)) {
      System.out.print(esc((String) call("val", new Class<?>[]{String.class, String.class},
          unb64(args[1]), unb64(args[2]))));
    } else if ("valint".equals(mode)) {
      System.out.print(call("valInt", new Class<?>[]{String.class, String.class, int.class},
          unb64(args[1]), unb64(args[2]), Integer.parseInt(args[3])));
    } else if ("readlist".equals(mode)) {
      @SuppressWarnings("unchecked")
      List<String> l = (List<String>) call("readList", new Class<?>[]{String.class}, unb64(args[1]));
      StringBuilder sb = new StringBuilder();
      for (int i = 0; i < l.size(); i++) {
        if (i > 0) sb.append("\u001f");
        sb.append(l.get(i));
      }
      System.out.print(sb);
    } else if ("normalizewhite".equals(mode)) {
      Object v = call("normalizeWhitePath", new Class<?>[]{String.class}, unb64(args[1]));
      System.out.print(esc((String) v));
    } else if ("iswhite".equals(mode)) {
      @SuppressWarnings("unchecked")
      List<String> l = (List<String>) call("readList", new Class<?>[]{String.class}, unb64(args[1]));
      System.out.print(call("isWhite", new Class<?>[]{List.class, String.class}, l, unb64(args[2])));
    } else if ("safepath".equals(mode)) {
      String method = "junk".equals(args[1]) ? "safeJunkPath" : "safeRulePath";
      System.out.print(call(method, new Class<?>[]{String.class}, unb64(args[2])));
    } else if ("selectionroot".equals(mode)) {
      Object v = call("selectionRoot", new Class<?>[]{String.class, String.class},
          args[1], unb64(args[2]));
      System.out.print(v == null ? "<null>" : esc((String) v));
    } else if ("selectionallowed".equals(mode)) {
      System.out.print(Cleaner.isSelectionPathAllowed(args[1], unb64(args[2])));
    } else if ("norm".equals(mode)) {
      System.out.print(esc((String) call("norm", new Class<?>[]{String.class}, unb64(args[1]))));
    } else if ("classify".equals(mode)) {
      System.out.print(Cleaner.isAnalysisTask(args[1]) + "|" + Cleaner.isSelectable(args[1]));
    } else if ("tasks".equals(mode)) {
      for (String[] t : Cleaner.TASKS) System.out.println(t[0] + "|" + t[1] + "|" + t[2]);
    } else if ("configvalue".equals(mode)) {
      System.out.print(esc(AdgodScheduler.configValue(unb64(args[1]), unb64(args[2]))));
    } else if ("schedule".equals(mode)) {
      for (String[] s : AdgodScheduler.SCHEDULE) System.out.println(s[0] + "|" + s[1] + "|" + s[2]);
    } else if ("rootshell".equals(mode)) {
      RootShell.Result ok = new RootShell.Result(0, "out", "err");
      RootShell.Result onlyErr = new RootShell.Result(0, "", "err");
      RootShell.Result onlyOut = new RootShell.Result(0, "out", "");
      RootShell.Result timeout = new RootShell.Result(RootShell.Result.TIMEOUT, "", "");
      RootShell.Result spawn = new RootShell.Result(RootShell.Result.SPAWN_FAILED, null, null);
      RootShell.Result interrupted = new RootShell.Result(RootShell.Result.INTERRUPTED, "x", "y");
      System.out.print(RootShell.quote(null) + "|" + RootShell.quote("") + "|"
          + RootShell.quote("a'b") + "|" + ok.ok() + "|" + timeout.timeout + "|"
          + spawn.timeout + "|" + interrupted.timeout + "|" + esc(ok.combined()) + "|"
          + esc(onlyErr.combined()) + "|" + esc(onlyOut.combined()) + "|"
          + spawn.out.length() + "|" + spawn.err.length());
    } else if ("envnames".equals(mode)) {
      String n = args.length > 1 ? unb64(args[1]) : null;
      System.out.print(esc(RootEnv.fileNameOf(n)) + "|" + esc(RootEnv.displayNameOf(n))
          + "|" + RootEnv.isKnown(n) + "|" + RootEnv.displayNames().size());
    } else if ("envwrite".equals(mode)) {
      System.out.print(RootEnv.write(ctx(), args[1], unb64(args[2])));
    } else if ("envread".equals(mode)) {
      System.out.print(b64(RootEnv.read(ctx(), args[1])));
    } else if ("envdefault".equals(mode)) {
      String value = RootEnv.defaultForEdit(ctx(), args[1]);
      System.out.print(value == null ? "ERR" : "OK:" + b64(value));
    } else if ("envreset".equals(mode)) {
      System.out.print(RootEnv.reset(ctx(), args[1]));
    } else if ("envensure".equals(mode)) {
      System.out.print(RootEnv.ensureAll(ctx()));
    } else if ("envreadtask".equals(mode)) {
      try {
        String v = RootEnv.readForTask(ctx(), args[1]);
        System.out.print("OK:" + b64(v));
      } catch (Throwable t) {
        System.out.print("ERR:" + t.getClass().getSimpleName() + ":" + esc(t.getMessage()));
      }
    } else if ("envoversize".equals(mode)) {
      char[] big = new char[8 * 1024 * 1024 + 1];
      java.util.Arrays.fill(big, 'x');
      System.out.print(RootEnv.write(ctx(), "config.md", new String(big)));
    } else if ("script".equals(mode)) {
      System.out.print(Cleaner.scriptFor(ctx(), args[1]));
    } else if ("batchscript".equals(mode)) {
      int count = Integer.parseInt(args[1]);
      java.util.List<String> ids = new java.util.ArrayList<>();
      java.util.List<String> scripts = new java.util.ArrayList<>();
      for (int i = 0; i < count; i++) ids.add(args[2 + i]);
      for (int i = 0; i < count; i++) scripts.add(unb64(args[2 + count + i]));
      System.out.print(call("runAllScript",
          new Class<?>[]{List.class, List.class, List.class}, ids,
          new java.util.ArrayList<String>(), scripts));
    } else if ("estimate".equals(mode)) {
      String[] ids = new String[args.length - 1];
      System.arraycopy(args, 1, ids, 0, ids.length);
      System.out.print(Cleaner.estimateScript(ctx(), ids));
    } else if ("scanlist".equals(mode)) {
      System.out.print(Cleaner.scanListScript(ctx(), args[1]));
    } else if ("delete".equals(mode)) {
      java.util.List<String> paths = new java.util.ArrayList<>();
      for (int i = 2; i < args.length; i++) paths.add(unb64(args[i]));
      System.out.print(Cleaner.deleteSelectedScript(ctx(), args[1], paths));
    } else if ("trashlist".equals(mode)) {
      System.out.print(Cleaner.trashListScript());
    } else if ("trashrestore".equals(mode)) {
      System.out.print(Cleaner.trashRestoreScript());
    } else if ("trashempty".equals(mode)) {
      System.out.print(Cleaner.trashEmptyScript());
    } else if ("trashselected".equals(mode)) {
      boolean restore = Boolean.parseBoolean(args[1]);
      java.util.List<String[]> items = new java.util.ArrayList<>();
      for (int i = 2; i < args.length; i++) {
        if ("<null>".equals(args[i])) { items.add(null); continue; }
        String[] p = unb64(args[i]).split("\u001f", -1);
        if (p.length == 2) items.add(p); else items.add(new String[]{p[0]});
      }
      System.out.print(Cleaner.trashSelectedScript(items, restore));
    } else if ("protocol".equals(mode)) {
      Method m = Cleaner.class.getDeclaredMethod("selectionProtocolFunctions");
      m.setAccessible(true);
      System.out.print((String) m.invoke(null));
    } else if ("trashfuncs".equals(mode)) {
      Method m = Cleaner.class.getDeclaredMethod("trashShellFunctions");
      m.setAccessible(true);
      System.out.print((String) m.invoke(null));
    } else {
      throw new IllegalArgumentException("unknown mode " + mode);
    }
  }
}
""",
}


class CoreLogicTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compiled = tempfile.TemporaryDirectory(prefix="adgod-core-java-")
        root = Path(cls.compiled.name)
        stub_paths = []
        for rel, content in STUBS.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)
            stub_paths.append(str(p))
        real_java = [str(CLEANER), str(ROOT_ENV), str(ROOT_SHELL), str(SCHEDULER),
                     str(APP_SRC / "LogTail.java")]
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
        self.temp = tempfile.TemporaryDirectory(prefix="adgod-core-run-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sd = self.root / "sd"
        self.restricted = self.root / "restricted"
        self.index_dir = self.root / "private" / "recycle"
        self.cache = self.root / "cache"
        self.data = self.root / "data"
        self.user0 = self.data / "user" / "0"
        self.user_de = self.data / "user_de" / "0"
        self.files_dir = self.root / "files"
        self.admin = self.files_dir / "admin"
        for d in (
            self.sd, self.restricted, self.cache, self.data, self.user0,
            self.user_de, self.admin, self.data / "system" / "dropbox",
            self.data / "tombstones", self.data / "anr", self.data / "cache",
            self.data / "log", self.data / "data",
        ):
            d.mkdir(parents=True, exist_ok=True)
        self.write_cfg("config.md", "回收站=0\nSQLite额外优化=0\n")
        self.write_cfg("scan.md", "重复最小MB=1\n大文件阈值MB=50\n旧文件天数=90\n截图天数=180\n")
        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=app\n强制重新编译=1\n加速编译=1\n")
        for name in ("whitelist.md", "blacklist.md", "file_sort.md", "mounter_mover.md"):
            self.write_cfg(name, "")

    def test_log_export_publishes_only_verified_complete_files(self):
        source = self.root / "source ' ; $ log.txt"
        source.write_bytes(("完整日志\n".encode("utf-8") + bytes(range(256))) * 100)
        directory = self.root / "Download ' ; $ space"
        destination = directory / "adgod.log"
        main = MAIN.read_text()
        match = re.search(r'val exportScript = """(.*?)"""\.trimIndent\(\)', main, re.S)
        self.assertIsNotNone(match, "execute the actual Kotlin export shell template")
        template = match.group(1).replace("${'$'}", "$")
        script = template.replace("${RootShell.quote(source.absolutePath)}", shlex.quote(str(source)))
        script = script.replace("${RootShell.quote(dst)}", shlex.quote(str(destination)))
        self.assertNotIn("${RootShell", script)
        cases = (
            ("", True),
            ('cp() { printf partial > "$2"; return 1; }', False),
            ('cp() { printf corrupt > "$2"; }', False),
            ('chmod() { return 1; }', False),
            ('mv() { return 1; }', False),
            ('mkdir() { return 1; }', False),
            ('mktemp() { return 1; }', False),
        )
        directory.mkdir()
        for injected, success in cases:
            with self.subTest(injected=injected):
                destination.write_bytes(b"previous successful export")
                result = self.run_script(injected + "\n" + script)
                self.assertEqual(result.returncode == 0, success, result.stderr)
                self.assertEqual(destination.read_bytes(),
                                 source.read_bytes() if success else b"previous successful export")
                self.assertEqual(sorted(path.name for path in directory.iterdir()), ["adgod.log"])
                self.assertEqual(source.read_bytes()[:len("完整日志\n".encode("utf-8"))], "完整日志\n".encode("utf-8"))
        destination.unlink()
        destination.mkdir()
        sentinel = destination / "keep.txt"
        sentinel.write_bytes(b"not a log file")
        result = self.run_script(script)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list(destination.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b"not a log file")
        self.assertEqual(sorted(path.name for path in directory.iterdir()), ["adgod.log"])

    def test_log_tail_executes_production_reader_on_unicode_boundaries(self):
        cases = (
            ("", ""), ("one\n两行", "one\n两行"), (" \t\n\u2003", " \t\n\u2003"),
            ("x" * 1000000, "x" * 200000),
            ("中" * 300000, "中" * 200000),
            ("𐐀" * 250000, "𐐀" * 100000),
            ("𐐀" * 250000 + "z", "𐐀" * 99999 + "z"),
            ("prefix" * 200000 + "末尾\n", ("prefix" * 200000 + "末尾\n")[-200000:]),
        )
        path = self.root / "preview.log"
        for text, expected in cases:
            with self.subTest(chars=len(text), ending=text[-6:]):
                path.write_text(text, encoding="utf-8")
                actual = unb64(self.java("logtail", str(path)))
                self.assertEqual(actual, expected)
                self.assertLessEqual(len(actual.encode("utf-16-le")) // 2, 200000)
                self.assertNotIn("\ufffd", actual)

    def test_log_tail_large_sparse_file_fits_a_small_heap(self):
        path = self.root / "sparse.log"
        with path.open("wb") as stream:
            stream.seek(3 * 1024 * 1024 * 1024)
            stream.write(b"z" * 200000)
        result = subprocess.run(
            ["java", "-Xmx32m", "-cp", str(self.classes),
             "com.adgod.app.LogicHarness", "logtail", str(path)],
            check=True, capture_output=True, text=True,
        )
        self.assertEqual(unb64(result.stdout), "z" * 200000)

    def test_log_tail_propagates_real_read_failures(self):
        for path in (self.root / "missing.log", self.root):
            with self.subTest(path=path), self.assertRaises(subprocess.CalledProcessError):
                self.java("logtail", str(path))

    def write_cfg(self, name: str, text: str):
        (self.admin / name).write_text(text, encoding="utf-8")

    def device_path(self, path: Path) -> str:
        return "/storage/emulated/0/" + str(path.relative_to(self.sd))

    def java(self, *args: str, files_dir: Path | None = None, assets_dir: Path | None = None) -> str:
        fd = files_dir if files_dir is not None else self.files_dir
        ad = assets_dir if assets_dir is not None else ASSETS
        # 字节模式解码：text=True 的 universal newlines 会把脚本里的 \r 文件名转成 \n，
        # 与 base64 编码的真实路径不一致，导致安全守卫把候选当作越界跳过。
        result = subprocess.run(
            ["java", "-Dadgod.files.dir=" + str(fd), "-Dadgod.assets.dir=" + str(ad),
             "-cp", str(self.classes), "com.adgod.app.LogicHarness"] + list(args),
            check=True, capture_output=True,
        )
        return result.stdout.decode("utf-8", errors="replace")

    def sandbox(self, script: str) -> str:
        mapping = {
            "/storage/emulated/0": str(self.sd),
            "/data/data/com.adgod.app/files/.adgod-recycle": str(self.index_dir),
            "/data/local/tmp": str(self.restricted),
            "/data/user_de/0": str(self.user_de),
            "/data/user/0": str(self.user0),
            "/data/system/dropbox": str(self.data / "system" / "dropbox"),
            "/data/tombstones": str(self.data / "tombstones"),
            "/data/anr": str(self.data / "anr"),
            "/data/cache": str(self.data / "cache"),
            "/data/log": str(self.data / "log"),
            "/data/data": str(self.data / "data"),
        }
        keys = sorted(mapping, key=len, reverse=True)
        pattern = re.compile("|".join(re.escape(k) for k in keys))
        script = pattern.sub(lambda m: mapping[m.group(0)], script)
        # Map the root /cache path but leave find patterns such as '*/cache/*' intact.
        return re.sub(r"(?<![A-Za-z0-9_.*])/cache(?![A-Za-z0-9_])", str(self.cache), script)

    def run_script(self, script: str, bindir: Path | None = None):
        script_bytes = script.encode("utf-8")
        syntax = subprocess.run(SHELL + ["-n"], input=script_bytes, capture_output=True)
        self.assertEqual(syntax.returncode, 0, syntax.stderr.decode("utf-8", errors="replace"))
        env = os.environ.copy()
        if bindir is not None:
            env["PATH"] = str(bindir) + ":" + env.get("PATH", "")
        result = subprocess.run(SHELL, input=script_bytes, capture_output=True, env=env)
        return subprocess.CompletedProcess(
            result.args, result.returncode,
            result.stdout.decode("utf-8", errors="replace"),
            result.stderr.decode("utf-8", errors="replace"),
        )

    # ------------------------------------------------------------- Java core

    def test_saturating_add_shared_by_parser_summaries_and_history(self):
        maximum = 2**63 - 1
        for a, b in ((0, 0), (0, maximum), (maximum, 0), (1, 2),
                     (maximum - 1, 1), (maximum - 1, 2), (maximum, maximum),
                     (maximum // 2, maximum // 2), (maximum // 2 + 1, maximum // 2 + 1)):
            with self.subTest(a=a, b=b):
                self.assertEqual(int(self.java("saturatingadd", str(a), str(b))), min(maximum, a + b))
        main = MAIN.read_text()
        self.assertIn("totalItems = Cleaner.saturatingAdd(totalItems, stats[0])", main)
        self.assertIn("totalBytes = Cleaner.saturatingAdd(totalBytes, stats[1])", main)
        self.assertIn('prefs.getLong("total_items", 0).coerceAtLeast(0L)', main)
        self.assertIn('prefs.getLong("total_bytes", 0).coerceAtLeast(0L)', main)
        self.assertIn("Cleaner.saturatingAdd(sum, item.bytes)", main)
        self.assertIn("Cleaner.saturatingAdd(sum, items[i].first)", main)
        self.assertIn("chosenItems.fold(BigInteger.ZERO)", main)
        self.assertIn("chosen.fold(BigInteger.ZERO)", main)
        self.assertNotIn("totalItems += stats", main)
        self.assertNotIn("totalBytes += stats", main)

    def test_parse_stats_anchored_and_saturating(self):
        cases = [
            ("", "0|0"),
            ("no stats here", "0|0"),
            ("STAT=2|100\nEST=3|200\n", "5|300"),
            ("  STAT=1|5\r\nSTAT=2|7\r\n", "3|12"),
            ("STAT=abc|1\nSTAT=1|x\n", "0|0"),
            ("/tmp/STAT=9|99\nXSTAT=1|2\nSTAT=1|2STAT=3|4\n", "0|0"),
            ("STAT=9223372036854775807|9223372036854775807\nSTAT=1|1\n",
             f"{2**63 - 1}|{2**63 - 1}"),
            ("STAT=999999999999999999999999|0\n", "0|0"),
        ]
        self.assertEqual(self.java("parsestatsnull"), "0|0")
        for text, expected in cases:
            self.assertEqual(self.java("parsestats", b64(text)), expected, repr(text))

    def test_parse_partial_stats_progress_and_timeout_ui(self):
        self.assertEqual(self.java("parsepartialstatsnull"), "0|0")
        text = ("PARTIAL=3|100\nPARTIAL=2|50\n  PARTIAL=0|0 \n"
                "STAT=5|150\nBADPARTIAL=9|9\nPARTIAL=abc|1\nPARTIAL=1|x\n")
        self.assertEqual(self.java("parsepartialstats", b64(text)), "5|150")
        huge = ("PARTIAL=1|9223372036854775807\nPARTIAL=1|10\n")
        self.assertEqual(self.java("parsepartialstats", b64(huge)), f"2|{2**63 - 1}")
        run_async = extract_fun_body(MAIN.read_text(), "runAsync")
        self.assertIn("val partial = Cleaner.parsePartialStats(body)", run_async)
        self.assertIn("已处理 ${stats[0]} 项，释放 ${human(stats[1])}", run_async)
        self.assertIn("r.timeout -> \"$label：执行超时，请查看日志\"", run_async)

    def test_run_all_reports_child_failures_and_continues(self):
        failed_batch = self.java(
            "batchscript", "3", "app", "system", "trash1",
            b64("echo first-ran"), b64("echo failed-ran; exit 7"),
            b64("echo last-ran"),
        )
        failed = self.run_script(failed_batch)
        self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
        self.assertIn("first-ran", failed.stdout)
        self.assertIn("failed-ran", failed.stdout)
        self.assertIn("last-ran", failed.stdout)
        self.assertIn("system", failed.stderr)
        self.assertIn("退出码 7", failed.stderr)
        self.assertIn("批量清理结束，但有任务失败", failed.stdout)
        self.assertNotIn("===== 全部完成 =====", failed.stdout)

        successful_batch = self.java(
            "batchscript", "2", "app", "system",
            b64("echo first-ran"), b64("echo last-ran"),
        )
        successful = self.run_script(successful_batch)
        self.assertEqual(successful.returncode, 0, successful.stdout + successful.stderr)
        self.assertIn("===== 全部完成 =====", successful.stdout)
        self.assertNotIn("任务失败", successful.stderr)

    def test_cleaner_config_and_path_helpers(self):
        j = self.java
        self.assertEqual(j("val", b64("回收站＝1\n"), b64("回收站")), "1")
        self.assertEqual(j("val", b64("回收站 = 1 \r\n"), b64("回收站")), "1")
        self.assertEqual(j("val", b64("# 回收站=0\n回收站=1\n回收站=0\n"), b64("回收站")), "1")
        self.assertEqual(j("val", b64("回收站=1\n"), b64("不存在")), "")

        self.assertEqual(j("valint", b64("脏段完成阈值=42\n"), b64("脏段完成阈值"), "100"), "42")
        for text in ("脏段完成阈值=0\n", "脏段完成阈值=-1\n", "脏段完成阈值=abc\n",
                     "脏段完成阈值=999999999999\n"):
            self.assertEqual(j("valint", b64(text), b64("脏段完成阈值"), "100"), "100", text)

        listing = j("readlist", b64("# c\n\n/a\n-b\n开启=1\n/c\n开启=0\n/d\n"))
        self.assertEqual(listing.split("\u001f"), ["/a", "b", "/c"])
        self.assertEqual(j("readlist", b64("=x\n/a\n")).split("\u001f"), ["/a"])

        self.assertEqual(j("normalizewhite", b64("/storage/emulated/0/a/./b/../c/")),
                         "/storage/emulated/0/a/c")
        self.assertEqual(j("normalizewhite", b64("relative/x")), "<null>")
        self.assertEqual(j("normalizewhite", b64("/a/\n")), "<null>")
        self.assertEqual(j("normalizewhite", b64("/a/\x00")), "<null>")

        white = b64("/storage/emulated/0/Pictures\n")
        self.assertEqual(j("iswhite", white, b64("/storage/emulated/0/Pictures/a")), "true")
        self.assertEqual(j("iswhite", white, b64("/storage/emulated/0/PicturesBackup/a")), "false")
        self.assertEqual(j("iswhite", white, b64("/storage/emulated/0/pictures/a")), "true")
        self.assertEqual(j("iswhite", b64("/storage/emulated/0/Pictures/\n"),
                           b64("/storage/emulated/0/Pictures/a")), "true")

        sd = "/storage/emulated/0"
        junk_cases = {
            sd + "/foo": "true",
            sd + "/foo/": "false",
            "/data/local/tmp/foo": "true",
            "/data/local/tmp/": "false",
            sd: "false",
            sd + "/": "false",
            "/": "false",
            "/system/foo": "false",
            sd + "/DCIM/x": "false",
            sd + "/Pictures/x": "false",
            sd + "/Movies/x": "false",
            sd + "/Music/x": "false",
            sd + "/Download": "false",
            sd + "/Download/.tmp": "true",
            sd + "/Download/.tmp/x": "true",
            sd + "/Download/x": "false",
            sd + "/a//b": "false",
            sd + "/a/../b": "false",
            sd + "/a\nb": "false",
        }
        for path, expected in junk_cases.items():
            self.assertEqual(j("safepath", "junk", b64(path)), expected, path)

        rule_cases = {
            sd + "/Download": "true",
            sd + "/Download/": "false",
            sd: "false",
            sd + "/": "false",
            "/sdcard": "false",
            "/": "false",
            "/data/x": "false",
            sd + "/a/../b": "false",
            sd + "/a//b": "false",
            sd + "/a\nb": "false",
        }
        for path, expected in rule_cases.items():
            self.assertEqual(j("safepath", "rule", b64(path)), expected, path)

        root_cases = [
            ("apkclean", sd + "/Download/a.apk", sd + "/Download"),
            ("apkclean", sd + "/Download/sub/a.apk", sd + "/Download"),
            ("apkclean", sd + "/Download/../x", "<null>"),
            ("apkclean", sd + "/Download/.adgod-trash/x", "<null>"),
            ("apkclean", sd + "/Download/x/", "<null>"),
            ("apkclean", sd + "/DCIM/a.apk", "<null>"),
            ("apkclean", "relative", "<null>"),
            ("apkclean", sd + "/Download//a", "<null>"),
            ("oldfile", sd + "/DCIM/Screenshots/a.png", sd + "/DCIM/Screenshots"),
            ("logfiles", sd + "/Android/data/x/a.log", sd + "/Android/data"),
            ("corpse", sd + "/Android/data/com.foo.bar", sd + "/Android/data"),
            ("corpse", sd + "/Android/data/com.foo", sd + "/Android/data"),
            ("corpse", sd + "/Android/data/comfoo", "<null>"),
            ("corpse", sd + "/Android/data/com.foo.bar/sub", "<null>"),
            ("corpse", sd + "/Android/data/com..bar", "<null>"),
            ("corpse", sd + "/Android/data/.com.bar", "<null>"),
            ("cachetop", "/data/data/com.foo.bar/cache", "/data/data"),
            ("cachetop", "/data/data/com.foo.bar/code_cache", "/data/data"),
            ("cachetop", "/data/data/com.foo.bar/cache/extra", "<null>"),
            ("cachetop", "/data/data/com.foo.bar/cachex", "<null>"),
            ("cachetop", "/data/data/com.foo.bar/files", "<null>"),
            ("brokenlink", sd + "/a/link", sd),
            ("unknown", sd + "/a", "<null>"),
            ("apkclean", "", "<null>"),
        ]
        for task_id, path, expected in root_cases:
            self.assertEqual(j("selectionroot", task_id, b64(path)), expected, (task_id, path))
            allowed = "true" if expected != "<null>" else "false"
            self.assertEqual(j("selectionallowed", task_id, b64(path)), allowed, (task_id, path))

        self.assertEqual(j("norm", b64(sd + "/a///")), sd + "/a")
        self.assertEqual(j("classify", "dupscan"), "true|true")
        self.assertEqual(j("classify", "apkclean"), "false|true")
        self.assertEqual(j("classify", "trash1"), "false|false")
        self.assertEqual(j("classify", "null"), "false|false")

    def test_rootenv_names_io_and_error_boundaries(self):
        j = self.java
        self.assertEqual(j("envnames", b64("scan.md")), "scan.md|扫描规则.md|true|7")
        self.assertEqual(j("envnames", b64("CONFIG.MD")), "config.md|CONFIG.MD|true|7")
        self.assertEqual(j("envnames", b64("config")), "config.md|config|true|7")
        self.assertEqual(j("envnames", b64("../config.md")),
                         "config.md|配置文件.md|true|7")
        self.assertEqual(j("envnames", b64("unknown")), "unknown|unknown|false|7")
        self.assertEqual(j("envnames", b64("a..b")), "|a..b|false|7")
        self.assertEqual(j("envnames"), "||false|7")

        with tempfile.TemporaryDirectory(prefix="adgod-rootenv-") as tmp:
            base = Path(tmp)
            files = base / "files"
            admin = files / "admin"
            admin.mkdir(parents=True)

            # BOM is stripped on write and tolerated on read.
            self.assertEqual(j("envwrite", "config.md", b64("\ufeffhello"), files_dir=files), "true")
            self.assertEqual((admin / "config.md").read_bytes(), b"hello")
            self.assertEqual(unb64(j("envread", "config.md", files_dir=files)), "hello")
            (admin / "scan.md").write_bytes(b"\xef\xbb\xbfabc")
            self.assertEqual(unb64(j("envread", "scan.md", files_dir=files)), "abc")

            # Missing/empty/oversized private files fall back to assets for read,
            # while readForTask fails closed instead of returning defaults.
            self.assertTrue(unb64(j("envread", "whitelist.md", files_dir=files)).startswith("#"))
            self.assertEqual(j("envreadtask", "unknown", files_dir=files),
                             "ERR:IllegalArgumentException:配置文件无效")
            self.assertEqual(j("envreadtask", "config.md", files_dir=files),
                             "OK:" + b64("hello"))
            (admin / "config.md").write_bytes(b"")
            self.assertEqual(j("envreadtask", "config.md", files_dir=files),
                             "ERR:IllegalStateException:读取配置失败：配置文件.md")
            (admin / "config.md").write_bytes(b"x" * (8 * 1024 * 1024 + 1))
            self.assertIn("清理垃圾=1", unb64(j("envread", "config.md", files_dir=files)))
            self.assertEqual(j("envreadtask", "config.md", files_dir=files),
                             "ERR:IllegalStateException:读取配置失败：配置文件.md")
            self.assertEqual(j("envoversize", files_dir=files), "false")

            # reset restores asset defaults and rejects unknown names.
            self.assertEqual(j("envreset", "config.md", files_dir=files), "true")
            self.assertEqual(unb64(j("envread", "config.md", files_dir=files)),
                             CONFIG_ASSET.read_text(encoding="utf-8"))
            self.assertEqual(j("envreset", "unknown", files_dir=files), "false")

            # ensureAll migrates legacy Chinese-named files without overwriting.
            legacy_dir = base / "legacy-files"
            legacy_admin = legacy_dir / "admin"
            legacy_admin.mkdir(parents=True)
            (legacy_admin / "配置文件.md").write_text("legacy-config", encoding="utf-8")
            self.assertEqual(j("envensure", files_dir=legacy_dir), "6")
            self.assertEqual((legacy_admin / "config.md").read_text(encoding="utf-8"),
                             "legacy-config")
            self.assertFalse((legacy_admin / "配置文件.md").exists())
            for name in ("dex2oat.md", "file_sort.md", "mounter_mover.md",
                         "whitelist.md", "blacklist.md", "scan.md"):
                self.assertTrue((legacy_admin / name).is_file(), name)

            keep_dir = base / "keep-files"
            keep_admin = keep_dir / "admin"
            keep_admin.mkdir(parents=True)
            (keep_admin / "config.md").write_text("custom", encoding="utf-8")
            (keep_admin / "配置文件.md").write_text("legacy", encoding="utf-8")
            self.assertEqual(j("envensure", files_dir=keep_dir), "6")
            self.assertEqual((keep_admin / "config.md").read_text(encoding="utf-8"), "custom")
            self.assertEqual((keep_admin / "配置文件.md").read_text(encoding="utf-8"), "legacy")

    def test_default_editor_draft_never_writes_saved_configuration(self):
        with tempfile.TemporaryDirectory(prefix="adgod-default-draft-") as tmp:
            base = Path(tmp)
            files = base / "files"
            expected = CONFIG_ASSET.read_text(encoding="utf-8")
            self.assertEqual(self.java("envdefault", "配置文件.md", files_dir=files), "OK:" + b64(expected))
            self.assertFalse(files.exists(), "Reading a draft must not create files/admin")
            admin = files / "admin"
            admin.mkdir(parents=True)
            saved = admin / "config.md"
            saved.write_bytes(b"custom-user-configuration")
            before = saved.stat()
            self.assertEqual(self.java("envdefault", "config", files_dir=files), "OK:" + b64(expected))
            self.assertEqual(saved.read_bytes(), b"custom-user-configuration")
            self.assertEqual(saved.stat().st_mtime_ns, before.st_mtime_ns)
            self.assertEqual(sorted(p.name for p in admin.iterdir()), ["config.md"])

            assets = base / "assets"
            assets_admin = assets / "admin"
            assets_admin.mkdir(parents=True)
            for payload, expected_value in ((b"\xef\xbb\xbfdefault", "OK:" + b64("default")), (b"", "ERR")):
                (assets_admin / "config.md").write_bytes(payload)
                self.assertEqual(self.java("envdefault", "config.md", files_dir=files, assets_dir=assets), expected_value)
            (assets_admin / "config.md").unlink()
            self.assertEqual(self.java("envdefault", "config.md", files_dir=files, assets_dir=assets), "ERR")
            (assets_admin / "unknown.md").write_bytes(b"not-an-editable-default")
            self.assertEqual(self.java("envdefault", "unknown.md", files_dir=files, assets_dir=assets), "ERR")
            self.assertEqual(saved.read_bytes(), b"custom-user-configuration")

        main = MAIN.read_text()
        reset = extract_fun_body(main, "resetConfig")
        self.assertIn("RootEnv.defaultForEdit(activity, RootEnv.fileNameOf(display))", reset)
        self.assertIn("configText = defaults", reset)
        self.assertIn("editLine = null", reset)
        self.assertIn("保存后生效", reset)
        self.assertLess(reset.index("if (defaults == null)"), reset.index("configText = defaults"))
        for forbidden in ("RootEnv.reset(", "RootEnv.write(", "rescheduleAll", "configName = null"):
            self.assertNotIn(forbidden, reset)
        save = extract_fun_body(main, "saveConfig")
        self.assertIn("RootEnv.write(activity, name,", save)
        self.assertIn("AdgodScheduler.rescheduleAll(activity)", save)
        self.assertIn('Text("载入默认")', main)

    def test_rootshell_and_scheduler_helpers(self):
        expected_rootshell = "|".join([
            "''", "''", "'a'\\''b'",
            "true", "true", "false", "false",
            esc("out\nerr"), esc("err"), esc("out"), "0", "0",
        ])
        self.assertEqual(self.java("rootshell"), expected_rootshell)

        config_cases = [
            ("定时任务=1\n", "定时任务", "1"),
            ("定时任务=1\r\n", "定时任务", "1"),
            ("定时任务＝1\n", "定时任务", "1"),
            ("# 定时任务=0\n定时任务=1\n定时任务=0\n", "定时任务", "1"),
            ("定时任务 = 1 \n", "定时任务", "1"),
            ("扫描时间=02:30\n", "扫描时间", "02:30"),
            ("扫描时间=02:30\n", "不存在", ""),
        ]
        for text, key, expected in config_cases:
            self.assertEqual(self.java("configvalue", b64(text), b64(key)), esc(expected),
                             (text, key))

    def test_task_metadata_consistency(self):
        tasks = []
        for line in self.java("tasks").splitlines():
            task_id, name, group = line.split("|")
            tasks.append((task_id, name, group))
        self.assertEqual(len(tasks), 28)
        ids = [t[0] for t in tasks]
        self.assertEqual(len(set(ids)), 28)
        groups = {}
        for _, _, group in tasks:
            groups[group] = groups.get(group, 0) + 1
        self.assertEqual(groups, {"basic": 5, "cache": 5, "opt": 10, "analysis": 8})

        schedule = []
        for line in self.java("schedule").splitlines():
            schedule.append(line.split("|"))
        self.assertEqual(len(schedule), 12)
        for task_id, switch_key, time_key in schedule:
            self.assertIn(task_id, ids)
            self.assertTrue(switch_key)
            self.assertTrue(time_key)

        main = MAIN.read_text(encoding="utf-8")
        block = re.search(r"OneClickTaskConfigKeys = listOf\((.*?)\n\)", main, re.S).group(1)
        pairs = re.findall(r'"([a-z0-9]+)" to "([^"]+)"', block)
        self.assertEqual(len(pairs), 20)
        self.assertEqual(len({p[0] for p in pairs}), 20)
        self.assertEqual(len({p[1] for p in pairs}), 20)
        non_analysis = {t[0] for t in tasks if t[2] != "analysis"}
        self.assertEqual({p[0] for p in pairs}, non_analysis)

        config_keys = set(re.findall(
            r"^([^#=\s][^=\n]*?)=", CONFIG_ASSET.read_text(encoding="utf-8"), re.M))
        for _, key in pairs:
            self.assertIn(key, config_keys, key)
        for _, switch_key, time_key in schedule:
            self.assertIn(switch_key, config_keys, switch_key)
            self.assertIn(time_key, config_keys, time_key)

    # ------------------------------------------------------- generated shell

    def test_delete_selected_scope_dedupe_and_special_names(self):
        download = self.sd / "Download"
        download.mkdir(parents=True)
        pkg = download / "pkg.apk"
        pkg.write_bytes(b"12345")
        special = download / "a'b\tc\n.apk"
        special.write_bytes(b"abc")
        wrong = download / "wrong.txt"
        wrong.write_bytes(b"x")
        link = download / "link.apk"
        link.symlink_to(pkg)
        dcim = self.sd / "DCIM"
        dcim.mkdir(parents=True)
        outside = dcim / "x.apk"
        outside.write_bytes(b"y")

        device = lambda p: "/storage/emulated/0/" + str(p.relative_to(self.sd))
        device_paths = [
            device(pkg), device(pkg), device(special), device(wrong), device(link),
            device(outside), "/storage/emulated/0/Download/../DCIM/x.apk",
        ]
        script = self.java("delete", "apkclean", *[b64(p) for p in device_paths])
        script = self.sandbox(script)
        replacements = [
            (device(pkg), pkg), (device(special), special), (device(wrong), wrong),
            (device(link), link), (device(outside), outside),
        ]
        for dev, actual in replacements:
            script = script.replace(b64(dev), b64(str(actual)))
        self.assertIn("FILENAME==ARGV[1]{a[$0]=1;next}", script)
        self.assertIn('exec 4< "$ADGOD_SELECTION_DIR/hits" || exit 1;', script)
        self.assertNotIn('grep -Fxq "$e"', script)
        self.assertNotIn('$(adgod_disp "$f")', script)
        self.assertIn('adgod_name=${adgod_name%%"$ADGOD_LF"*}', script)
        self.assertIn('adgod_name=${adgod_name%%"$ADGOD_CR"*}', script)
        import shlex
        import shutil
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "calls.log"
        self.assertIn("adgod_root_real_0=$ADGOD_REAL", script)
        self.assertIn("adgod_ereal=$adgod_root_real_0", script)
        real_grep = shutil.which("grep")
        wrapper = bindir / "grep"
        wrapper.write_text("#!/bin/sh\n"
                           f"printf 'grep %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                           f"exec {shlex.quote(real_grep)} \"$@\"\n")
        wrapper.chmod(0o755)
        real_readlink = shutil.which("readlink")
        link_wrapper = bindir / "readlink"
        link_wrapper.write_text("#!/bin/sh\n"
                                f"printf 'readlink %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                                f"exec {shlex.quote(real_readlink)} \"$@\"\n")
        link_wrapper.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|8", result.stdout)
        self.assertEqual(result.stdout.count("已删除 "), 2, result.stdout)
        self.assertFalse(pkg.exists())
        self.assertFalse(special.exists())
        self.assertTrue(wrong.exists())
        self.assertTrue(link.is_symlink())
        self.assertTrue(outside.exists())
        calls = log.read_text().splitlines()
        greps = [l for l in calls if l.startswith("grep ")]
        self.assertEqual(len(greps), 1, greps)
        self.assertIn("ADGOD_SCAN_DONE", greps[0])
        # round 144: 同一目录下的勾选项共用一次父目录 realpath，不再逐文件 readlink。
        readlinks = [l for l in calls if l.startswith("readlink ")]
        self.assertEqual(len(readlinks), 2, readlinks)
        self.assertEqual(len(set(readlinks)), 1, readlinks)

        big = self.java("delete", "apkclean", *([b64(device_paths[0])] * 300))
        self.assertIn("FILENAME==ARGV[1]{a[$0]=1;next}", big)
        self.assertNotIn('grep -Fxq "$e"', big)
        self.assertNotIn("adgod_allowed='|'", big)

        empty_script = self.java("delete", "apkclean")
        result = self.run_script(empty_script)
        self.assertEqual(result.returncode, 1)
        self.assertIn("没有已授权的勾选项目", result.stderr)

    def test_trash_index_reads_reuse_canonical_base64_without_key_subshells(self):
        import shutil
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        count = 8
        records = []
        targets = []
        for i in range(count):
            dest = trash / f"obj{i}"
            orig = self.sd / f"restore{i}.txt"
            dest.write_text("payload", encoding="utf-8")
            records.append(record(dest, orig))
            targets.append((dest, orig))
        index.write_text("".join(records), encoding="utf-8")
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "base64.log"
        real = shutil.which("base64")
        wrapper = bindir / "base64"
        wrapper.write_text("#!/bin/sh\n"
                           f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                           f"exec {shlex.quote(real)} \"$@\"\n")
        wrapper.chmod(0o755)

        restore_script = self.sandbox(self.java("trashrestore"))
        self.assertIn("adgod_index_key", restore_script)
        self.assertIn("ADGOD_PARSED_DEST_B64", restore_script)
        self.assertNotIn('$(adgod_b64 "', restore_script)
        self.assertIn("ADGOD_B64_RESULT", restore_script)
        result = self.run_script(restore_script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT={count}|0", result.stdout)
        for dest, orig in targets:
            self.assertEqual(orig.read_text(encoding="utf-8"), "payload")
            self.assertFalse(dest.exists())
        restore_calls = [l for l in log.read_text().splitlines() if l.startswith("base64 ")]
        # Round 171: pure-shell decoder removes both per-field base64 -d forks; only the one-time
        # -w 0 capability probe remains.
        self.assertIn("adgod_b64_dec()", restore_script)
        self.assertEqual(sum(l.startswith("base64 -d") for l in restore_calls), 0, restore_calls)
        self.assertEqual(sum(l.startswith("base64 -w 0") for l in restore_calls), 1, restore_calls)

        # Trash listing must reuse the validated tokens instead of re-encoding.
        log.unlink()
        for i in range(count):
            dest, orig = targets[i]
            dest.write_text("again", encoding="utf-8")
            orig.unlink()
        index.write_text("".join(records), encoding="utf-8")
        list_script = self.sandbox(self.java("trashlist"))
        self.assertIn("adgod_d64=$ADGOD_PARSED_DEST_B64", list_script)
        result = self.run_script(list_script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(items), count, result.stdout)
        list_calls = [l for l in log.read_text().splitlines() if l.startswith("base64 ")]
        self.assertEqual(sum(l.startswith("base64 -d") for l in list_calls), 0, list_calls)
        self.assertEqual(sum(l.startswith("base64 -w 0") for l in list_calls), 1, list_calls)

    def test_trash_base64_uses_work_files_and_cleans_up_on_unlock(self):
        import shutil
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        orig = self.sd / "-weird\n\t中文 名.\n"
        dest = trash / "obj-special"
        dest.write_bytes(b"payload-special")
        index.write_text(record(dest, orig), encoding="utf-8")
        script = self.sandbox(self.java("trashrestore"))
        self.assertIn('adgod_bin="$ADGOD_INDEX_DIR/.work.$$.in"', script)
        self.assertIn('if printf \'%s\' "$1" > "$adgod_bin"', script)
        self.assertIn('base64 -w 0 < "$adgod_bin"', script)
        self.assertIn("adgod_b64_dec", script)
        self.assertNotIn('base64 -d < "$adgod_din"', script)
        self.assertIn("adgod_read_var", script)
        self.assertIn('adgod_b64_dec "$1" "$adgod_dout" 1', script)
        self.assertNotIn('printf \'.\' >> "$adgod_dout"', script)
        self.assertIn("adgod_cleanup_work", script)
        self.assertIn(".work.$$.in", script)
        self.assertIn(".work.$$.dec.out", script)
        self.assertIn("trap 'adgod_cleanup_work' EXIT", script)
        self.assertIn("adgod_unlock_index() { exec 9>&-; }", script)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertEqual(orig.read_bytes(), b"payload-special")
        self.assertFalse(dest.exists())
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # base64 without -w support still restores long paths via file input + read loop.
        long_orig = self.sd / (("长" * 70) + ".txt")
        dest2 = trash / "obj-long"
        dest2.write_bytes(b"long-payload")
        index.write_text(record(dest2, long_orig), encoding="utf-8")
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        real = shutil.which("base64")
        wrapper = bindir / "base64"
        wrapper.write_text("#!/bin/sh\n"
                           "for a do [ \"$a\" != \"-w\" ] || exit 1; done\n"
                           f"exec {shlex.quote(real)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.sandbox(self.java("trashrestore")), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertEqual(long_orig.read_bytes(), b"long-payload")
        self.assertFalse(dest2.exists())
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_trash_parent_safe_caches_root_realpath_per_root(self):
        import shlex
        import shutil
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        targets = []
        for i in range(4):
            dest = trash / f"obj{i}"
            orig = self.sd / f"restore{i}" / "file.txt"
            orig.parent.mkdir(parents=True)
            dest.write_text("payload", encoding="utf-8")
            targets.append((dest, orig))
        data_root = self.data / "data"
        for i in range(2):
            dest = trash / f"data-obj{i}"
            orig = data_root / "com.test" / f"d{i}" / "file.txt"
            orig.parent.mkdir(parents=True)
            dest.write_text("data-payload", encoding="utf-8")
            targets.append((dest, orig))
        index.write_text("".join(record(dest, orig) for dest, orig in targets),
                         encoding="utf-8")
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "readlink.log"
        real = shutil.which("readlink")
        wrapper = bindir / "readlink"
        wrapper.write_text("#!/bin/sh\n"
                           f"printf 'readlink %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                           f"exec {shlex.quote(real)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.sandbox(self.java("trashrestore")), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT={len(targets)}|0", result.stdout)
        for dest, orig in targets:
            self.assertEqual(orig.read_text(encoding="utf-8"),
                             "data-payload" if str(orig).startswith(str(data_root)) else "payload")
            self.assertFalse(dest.exists())
        calls = log.read_text().splitlines()
        root_calls = [l for l in calls if l == f"readlink -f {self.sd}"
                      or l == f"readlink -f {data_root}"]
        self.assertEqual(len(root_calls), 2, calls)
        self.assertLessEqual(len(calls), 2 * len(targets) + 2, calls)

    def test_trash_selected_generated_script_and_index_guards(self):
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"

        def device(path: Path) -> str:
            return "/storage/emulated/0/" + str(path.relative_to(self.sd))

        def run_trash_selected(items, restore, records):
            index.write_text("".join(records), encoding="utf-8")
            args = ["trashselected", "true" if restore else "false"]
            for item in items:
                if item is None:
                    args.append("<null>")
                elif len(item) != 2:
                    args.append(b64(item[0]))
                else:
                    args.append(b64(item[0] + "\u001f" + item[1]))
            script = self.java(*args)
            script = self.sandbox(script)
            for dev, actual in replacements:
                script = script.replace(b64(dev), b64(str(actual)))
            return self.run_script(script)

        # Restore one item.
        dest = trash / "obj1"
        dest.write_text("payload", encoding="utf-8")
        orig = self.sd / "restored.txt"
        replacements = [(device(dest), dest), (device(orig), orig)]
        result = run_trash_selected([(device(dest), device(orig))], True,
                                    [record(dest, orig)])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertEqual(orig.read_text(encoding="utf-8"), "payload")
        self.assertFalse(dest.exists())
        self.assertEqual(index.read_text(encoding="utf-8"), "")

        # Permanent delete one item, counting bytes.
        dest2 = trash / "obj2"
        dest2.write_bytes(b"1234567")
        orig2 = self.sd / "orig2.txt"
        replacements = [(device(dest2), dest2), (device(orig2), orig2)]
        result = run_trash_selected([(device(dest2), device(orig2))], False,
                                    [record(dest2, orig2)])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|7", result.stdout)
        self.assertFalse(dest2.exists())
        self.assertEqual(index.read_text(encoding="utf-8"), "")

        # Invalid items are ignored without deleting anything or breaking the script.
        dest3 = trash / "obj3"
        dest3.write_text("x", encoding="utf-8")
        orig3 = self.sd / "orig3.txt"
        replacements = [(device(dest3), dest3), (device(orig3), orig3)]
        valid_record = record(dest3, orig3)
        result = run_trash_selected([None, ["only-one-field"]], False, [valid_record])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertTrue(dest3.exists())
        self.assertEqual(index.read_text(encoding="utf-8"), valid_record)

        # Restore must reject original paths ending in '/' (would move into a directory).
        dest4 = trash / "obj4"
        dest4.write_text("payload", encoding="utf-8")
        orig4 = self.sd / "dir"
        bad_record = record(dest4, str(orig4) + "/")
        index.write_text(bad_record, encoding="utf-8")
        script = self.sandbox(self.java("trashrestore"))
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertTrue(dest4.exists())
        self.assertFalse(orig4.exists())
        self.assertEqual(index.read_text(encoding="utf-8"), bad_record)

        # trashListScript skips missing destinations and invalid records.
        valid_dest = trash / "obj5"
        valid_dest.write_bytes(b"12345")
        valid_orig = self.sd / "orig5.txt"
        missing_dest = trash / "missing"
        index.write_text(
            record(valid_dest, valid_orig)
            + record(missing_dest, self.sd / "orig-missing")
            + bad_record,
            encoding="utf-8",
        )
        script = self.sandbox(self.java("trashlist"))
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = [line for line in result.stdout.splitlines()
                 if line.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(lines), 1, result.stdout)
        fields = lines[0].split("\t")
        self.assertEqual(len(fields), 4, fields)
        self.assertEqual(fields[1], "5")
        self.assertEqual(base64.b64decode(fields[2]).decode("utf-8"), str(valid_dest))
        self.assertEqual(base64.b64decode(fields[3]).decode("utf-8"), str(valid_orig))

    def test_protocol_decode_item_and_trash_pair_guards(self):
        protocol = self.java("protocol")
        script = protocol + (
            "\nadgod_decode_item ''; echo \"empty=$?\"\n"
            "adgod_decode_item 'YQ=='; echo \"ok=$? decoded=$ADGOD_DECODED\"\n"
            "adgod_decode_item 'YQ'; echo \"nopad=$?\"\n"
            "adgod_decode_item '%%%'; echo \"bad=$?\"\n"
            "adgod_decode_item 'YQ==='; echo \"pad=$?\"\n"
            "adgod_emit_item 5 '/a b'; echo \"emit=$?\"\n"
        )
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("empty=1", result.stdout)
        self.assertIn("ok=0 decoded=a", result.stdout)
        self.assertIn("nopad=1", result.stdout)
        self.assertIn("bad=1", result.stdout)
        self.assertIn("pad=1", result.stdout)
        self.assertIn("emit=0", result.stdout)
        self.assertIn("ADGOD_ITEM_B64\t5\t" + b64("/a b"), result.stdout)

        sel_tmp = self.root / "sel-tmp"
        sel_tmp.mkdir()
        weird = "a\n.b.\n"
        sel_script = (
            f"ADGOD_SEL_TMP={shlex.quote(str(sel_tmp))}; " + protocol
            + f"\nadgod_decode_item {shlex.quote(b64(weird))}; echo \"seldec=$?\"\n"
            + f"[ \"$ADGOD_DECODED\" = {shlex.quote(weird)} ] && echo selmatch\n"
        )
        sel_result = self.run_script(sel_script)
        self.assertEqual(sel_result.returncode, 0, sel_result.stderr)
        self.assertIn("seldec=0", sel_result.stdout)
        self.assertIn("selmatch", sel_result.stdout)

        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        funcs = self.java("trashfuncs")
        overrides = (
            f"\nADGOD_SD={shlex.quote(str(self.sd))}\n"
            f"ADGOD_TRASH_DIR={shlex.quote(str(trash))}\n"
            f"ADGOD_INDEX_DIR={shlex.quote(str(self.index_dir))}\n"
        )
        cmd = funcs + overrides + (
            f"adgod_pair_safe {shlex.quote(str(trash / 'obj'))} "
            f"{shlex.quote(str(self.sd / 'dir') + '/')}; echo trailing=$?\n"
            f"adgod_pair_safe {shlex.quote(str(trash / 'obj'))} "
            f"{shlex.quote(str(self.sd / 'file'))}; echo normal=$?\n"
            f"adgod_pair_safe {shlex.quote(str(trash / 'obj'))} "
            f"{shlex.quote(str(self.sd / '..' / 'x'))}; echo traversal=$?\n"
            f"adgod_pair_safe {shlex.quote(str(trash / '.indexX'))} "
            f"{shlex.quote(str(self.sd / 'file'))}; echo leaf=$?\n"
        )
        result = self.run_script(cmd)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("trailing=1", result.stdout)
        self.assertIn("normal=0", result.stdout)
        self.assertIn("traversal=1", result.stdout)
        self.assertIn("leaf=1", result.stdout)

    def test_trash1_rejects_trailing_slash_blacklist_roots(self):
        self.write_cfg("blacklist.md", "/storage/emulated/0/\n/data/local/tmp/\n")
        (self.sd / "Documents").mkdir(parents=True)
        (self.sd / "Documents" / "keep.txt").write_text("keep", encoding="utf-8")
        (self.restricted / "keep.txt").write_text("keep2", encoding="utf-8")
        script = self.sandbox(self.java("script", "trash1"))
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertTrue((self.sd / "Documents" / "keep.txt").exists())
        self.assertTrue((self.restricted / "keep.txt").exists())

    def test_dex2_actual_filter_and_self_exclusion(self):
        bindir = self.root / "bin"
        bindir.mkdir()
        cmd_log = self.root / "cmd.log"
        (bindir / "pm").write_text(
            "#!/bin/sh\n"
            "if [ \"$1\" = list ]; then\n"
            "  printf 'package:com.example.a\\npackage:com.other.b\\npackage:com.adgod.app\\n'\n"
            "  exit 0\n"
            "fi\n"
            "exit 1\n"
        )
        (bindir / "cmd").write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$*\" >> {shlex.quote(str(cmd_log))}\n"
            "exit 0\n"
        )
        for p in bindir.iterdir():
            p.chmod(0o755)

        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=com.example.*\n"
                       "强制重新编译=0\n加速编译=0\n")
        dex_script = self.sandbox(self.java("script", "dex2"))
        self.assertNotIn("| sed 's/^package://'", dex_script)
        self.assertNotIn("| tr -d", dex_script)
        self.assertIn("adgod_pkg_lines", dex_script)
        result = self.run_script(dex_script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertEqual(list(self.restricted.glob(".adgod.*")), [])
        calls = cmd_log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(calls), 1, calls)
        self.assertIn("package compile -m speed-profile com.example.a", calls[0])
        self.assertNotIn("-f", calls[0])
        self.assertNotIn("com.other.b", calls[0])
        self.assertNotIn("com.adgod.app", calls[0])

        cmd_log.write_text("", encoding="utf-8")
        self.write_cfg("dex2oat.md",
                       "编译模式=speed\n编译应用=app\n强制重新编译=1\n加速编译=1\n")
        result = self.run_script(self.sandbox(self.java("script", "dex2")), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|0", result.stdout)
        calls = cmd_log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(calls), 2, calls)
        self.assertTrue(all("com.adgod.app" not in line for line in calls), calls)
        self.assertTrue(any("com.example.a" in line for line in calls), calls)
        self.assertTrue(any("com.other.b" in line for line in calls), calls)
        self.assertTrue(all("-f -j 4" in line for line in calls), calls)

    def test_dex2_invalid_compile_apps_fails_closed(self):
        # 第 12 轮：编译应用写了无法识别的值时必须跳过任务，
        # 绝不能退化为“编译全部第三方应用”（最小授权）。
        bindir = self.tool_dir({
            "pm": "#!/bin/sh\nprintf 'package:com.example.a\\npackage:com.other.b\\n'\n",
            "cmd": "#!/bin/sh\nexit 0\n",
        })
        for bad in ("com example.*", "com;rm -rf /data", "com$(id)", "com\t.tencent.*"):
            self.write_cfg("dex2oat.md",
                           "编译模式=speed-profile\n编译应用=" + bad + "\n"
                           "强制重新编译=1\n加速编译=1\n")
            script = self.sandbox(self.java("script", "dex2"))
            self.assertNotIn("rm -rf", script, bad)
            self.assertNotIn("cmd package compile", script, bad)
            self.assertNotIn("pm list packages", script, bad)
            result = self.run_script(script, bindir)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("STAT=0|0", result.stdout)
            self.assertIn("已跳过本次编译", result.stdout)
        # 预估入口同样跳过，口径一致。
        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=com example.*\n"
                       "强制重新编译=1\n加速编译=1\n")
        result = self.run_script(self.sandbox(self.java("estimate", "dex2")), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertIn("已跳过本次编译", result.stdout)

    # ------------------------------------------------ round 12 display sanitizing

    OLD_EPOCH = 1_000_000_000  # 2001-09，保证命中 -mtime +7

    def make_old_logfile(self, name: str, size: int) -> Path:
        self.sd.joinpath("Download").mkdir(parents=True, exist_ok=True)
        f = self.sd / "Download" / name
        f.write_bytes(b"a" * size)
        os.utime(f, (self.OLD_EPOCH, self.OLD_EPOCH))
        return f

    def test_delete_output_sanitizes_stat_forging_names(self):
        # 文件名可含换行/回车：原始回显会把 "STAT=n|b" 行混进输出，
        # 被 parseStats 误加进统计。显示行必须截断到首个换行/回车前。
        f1 = self.make_old_logfile("evil.tmp\nSTAT=7|7\njunk.old", 6)
        f2 = self.make_old_logfile("cr.log\rSTAT=3|3\rz.tmp", 1)
        script = self.java("delete", "logfiles", b64(self.device_path(f1)), b64(self.device_path(f2)))
        script = self.sandbox(script)
        for path in (f1, f2):
            script = script.replace(b64(self.device_path(path)), b64(str(path)))
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(f1.exists())
        self.assertFalse(f2.exists())
        lines = result.stdout.splitlines()
        self.assertNotIn("STAT=7|7", lines, lines)
        self.assertNotIn("STAT=3|3", lines, lines)
        self.assertTrue(any(l.startswith("已删除 ") and l.endswith("evil.tmp") for l in lines), lines)
        self.assertTrue(any(l.startswith("已删除 ") and l.endswith("cr.log") for l in lines), lines)
        self.assertEqual(self.java("parsestats", b64(result.stdout)), "2|7")

    def test_trash_restore_output_sanitizes_stat_forging_names(self):
        self.write_cfg("config.md", "回收站=1\nSQLite额外优化=0\n")
        f = self.make_old_logfile("evil2.log\rSTAT=6|6\rk.old", 5)
        script = self.java("delete", "logfiles", b64(self.device_path(f)))
        script = self.sandbox(script).replace(b64(self.device_path(f)), b64(str(f)))
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(f.exists())
        lines = result.stdout.splitlines()
        self.assertNotIn("STAT=6|6", lines, lines)
        self.assertTrue(any(l.startswith("已移入回收站 ") and l.endswith("evil2.log") for l in lines), lines)
        self.assertEqual(self.java("parsestats", b64(result.stdout)), "1|0")
        # 恢复路径同样不得回显伪造统计行，且显示名内联清洗不再每项起子壳。
        restore_script = self.sandbox(self.java("trashrestore"))
        self.assertNotIn('$(adgod_disp "$orig")', restore_script)
        self.assertIn('adgod_name=$orig; adgod_name=${adgod_name%%"$ADGOD_LF"*}; adgod_name=${adgod_name%%"$ADGOD_CR"*}', restore_script)
        restore = self.run_script(restore_script)
        self.assertEqual(restore.returncode, 0, restore.stderr)
        self.assertTrue(f.exists())
        self.assertEqual(f.read_bytes(), b"a" * 5)
        restore_lines = restore.stdout.splitlines()
        self.assertNotIn("STAT=6|6", restore_lines, restore_lines)
        self.assertTrue(any(l.startswith("已恢复 ") and l.endswith("evil2.log") for l in restore_lines), restore_lines)
        self.assertEqual(self.java("parsestats", b64(restore.stdout)), "1|0")

    def test_trash_mode_selection_delete_skips_size_probe(self):
        import shlex
        import shutil
        self.write_cfg("config.md", "回收站=1\nSQLite额外优化=0\n")
        download = self.sd / "Download"
        download.mkdir(parents=True)
        pkg = download / "pkg.apk"
        pkg.write_bytes(b"12345")
        device = "/storage/emulated/0/Download/pkg.apk"
        script = self.java("delete", "apkclean", b64(device))
        script = self.sandbox(script).replace(b64(device), b64(str(pkg)))
        # 第 281/284 轮：回收站核心函数只写一份库文本（xargs worker 从库文件 source），
        # 零引用的 adgod_disp() 已删除，只保留 ADGOD_LF/CR 分隔符变量。
        self.assertNotIn("adgod_disp()", script)
        self.assertIn("ADGOD_LF=", script)
        self.assertEqual(script.count("adgod_lock_index() {"), 1)
        self.assertNotIn('sz=$(stat -c %s "$f")', script)
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "calls.log"
        for tool in ("stat", "du"):
            real = shutil.which(tool)
            p = bindir / tool
            p.write_text("#!/bin/sh\n"
                         f"printf '{tool} %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                         f"exec {shlex.quote(real)} \"$@\"\n")
            p.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertFalse(pkg.exists())
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse([l for l in calls if l.startswith(("stat ", "du "))], calls)

    # ------------------------------------------------ round 9 empty/estimate safety

    def tool_dir(self, tools: dict[str, str]) -> Path:
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        for name, body in tools.items():
            p = bindir / name
            p.write_text(body, encoding="utf-8")
            p.chmod(0o755)
        return bindir

    def test_empty_preserves_nomedia_and_counts_estimate(self):
        cache = self.sd / "Android" / "data" / "com.example.app" / "cache"
        cache.mkdir(parents=True)
        (cache / ".nomedia").write_bytes(b"")
        (cache / "empty.tmp").write_bytes(b"")
        (cache / "sub").mkdir()
        common = self.sd / ".cache"
        common.mkdir(parents=True)
        (common / ".nomedia").write_bytes(b"")
        (common / "empty.bin").write_bytes(b"")
        (common / "empty_sub").mkdir()

        estimate = self.run_script(self.sandbox(self.java("estimate", "empty")))
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        self.assertIn("STAT=4|0", estimate.stdout)
        self.assertTrue((cache / ".nomedia").exists())
        self.assertTrue((cache / "empty.tmp").exists())

        result = self.run_script(self.sandbox(self.java("script", "empty")))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|0", result.stdout)
        self.assertTrue((cache / ".nomedia").exists(), "Android/data cache .nomedia was deleted")
        self.assertTrue((common / ".nomedia").exists(), ".cache .nomedia was deleted")
        self.assertFalse((cache / "empty.tmp").exists())
        self.assertFalse((common / "empty.bin").exists())
        self.assertFalse((cache / "sub").exists())
        self.assertFalse((common / "empty_sub").exists())

    def test_trash1_preserves_nomedia_markers(self):
        thumb = self.sd / ".thumbnails"
        thumb.mkdir(parents=True)
        (thumb / ".nomedia").write_bytes(b"")
        (thumb / "junk.tmp").write_bytes(b"abc")

        estimate = self.run_script(self.sandbox(self.java("estimate", "trash1")))
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        self.assertIn("STAT=1|3", estimate.stdout)

        result = self.run_script(self.sandbox(self.java("script", "trash1")))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|3", result.stdout)
        self.assertTrue((thumb / ".nomedia").exists(), ".nomedia marker was deleted")
        self.assertFalse((thumb / "junk.tmp").exists())

    def test_emptydir_protects_android_and_markers_and_estimates_once(self):
        download = self.sd / "Download"
        (download / "empty1" / "empty2").mkdir(parents=True)
        (download / "keep.txt").write_text("keep", encoding="utf-8")
        protected = [
            self.sd / "Android" / "data" / "com.app" / "files",
            self.sd / "Android" / "obb" / "com.game",
            self.sd / "Android" / "media" / "com.media",
            self.sd / "Android" / "data" / "empty_pkg",
            self.sd / "Documents" / ".stfolder",
            self.sd / ".trash-storage" / "DCIM",
            self.sd / ".adgod-trash" / "old",
            self.sd / "DCIM" / "Camera",
        ]
        for p in protected:
            p.mkdir(parents=True, exist_ok=True)

        estimate = self.run_script(self.sandbox(self.java("estimate", "emptydir")))
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        # Only Download/empty1/empty2 is an unprotected empty leaf; the old
        # three-pass estimate triple-counted it and counted protected dirs.
        self.assertIn("STAT=1|0", estimate.stdout)

        result = self.run_script(self.sandbox(self.java("script", "emptydir")))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|0", result.stdout)
        self.assertFalse((download / "empty1").exists())
        self.assertTrue((download / "keep.txt").exists())
        for p in protected:
            self.assertTrue(p.exists(), f"protected directory removed: {p}")

    def test_trash1_rmdir_estimate_respects_whitelist(self):
        custom = self.sd / "custom"
        (custom / "keepdir").mkdir(parents=True)
        (custom / "other").mkdir(parents=True)
        (custom / "file.txt").write_text("x", encoding="utf-8")
        self.write_cfg("whitelist.md", "/storage/emulated/0/custom/keepdir\n")
        self.write_cfg("blacklist.md", "/storage/emulated/0/custom\n")

        estimate = self.run_script(self.sandbox(self.java("estimate", "trash1")))
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        self.assertIn("STAT=2|1", estimate.stdout)

        result = self.run_script(self.sandbox(self.java("script", "trash1")))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|1", result.stdout)
        self.assertTrue((custom / "keepdir").exists(), "whitelisted empty dir was removed")
        self.assertFalse((custom / "other").exists())
        self.assertFalse((custom / "file.txt").exists())

    def test_estimate_dex2_applies_pattern_and_self_exclusion(self):
        bindir = self.tool_dir({
            "pm": (
                "#!/bin/sh\n"
                "if [ \"$1\" = list ]; then\n"
                "  printf 'package:com.example.a\\npackage:com.other.b\\npackage:com.adgod.app\\n'\n"
                "  exit 0\n"
                "fi\n"
                "exit 1\n"
            ),
            "cmd": "#!/bin/sh\nexit 0\n",
        })
        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=com.example.*\n"
                       "强制重新编译=0\n加速编译=0\n")
        result = self.run_script(self.sandbox(self.java("estimate", "dex2")), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)

        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=app\n"
                       "强制重新编译=0\n加速编译=0\n")
        result = self.run_script(self.sandbox(self.java("estimate", "dex2")), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|0", result.stdout)

    def test_estimate_dbvacuum_scope_and_self_exclusion(self):
        data_dir = self.data / "data"
        (data_dir / "com.example.app" / "databases").mkdir(parents=True)
        (data_dir / "com.example.app" / "databases" / "a.db").write_bytes(b"db")
        nested = data_dir / "com.example.app" / "databases" / "nested"
        nested.mkdir()
        (nested / "b.db").write_bytes(b"db")
        (data_dir / "com.adgod.app" / "databases").mkdir(parents=True)
        (data_dir / "com.adgod.app" / "databases" / "self.db").write_bytes(b"db")
        bindir = self.tool_dir({"sqlite3": "#!/bin/sh\nexit 0\n"})
        result = self.run_script(self.sandbox(self.java("estimate", "dbvacuum")), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)

    # ----------------------------------------------------- Kotlin shell/template

    def test_rootdirectory_shell_templates(self):
        source = ROOT_DIRECTORY.read_text(encoding="utf-8")
        templates = re.findall(r'\$\$"""\n(.*?)\n\s*"""', source, re.S)
        self.assertEqual(len(templates), 2, templates)
        read_tpl, sizes_tpl = templates

        entries_dir = self.root / "entries"
        entries_dir.mkdir()
        names = ["normal.txt", "space name.txt", "tab\tname.txt", "newline\nname.txt",
                 "中文.txt", "-dash", "quote'name", "dir"]
        (entries_dir / "normal.txt").write_bytes(b"abc")
        (entries_dir / "space name.txt").write_bytes(b"12345")
        (entries_dir / "tab\tname.txt").write_bytes(b"123")
        (entries_dir / "newline\nname.txt").write_bytes(b"1")
        (entries_dir / "中文.txt").write_bytes(b"12")
        (entries_dir / "-dash").write_bytes(b"1")
        (entries_dir / "quote'name").write_bytes(b"1")
        (entries_dir / "dir").mkdir()
        (entries_dir / "dir" / "sub.txt").write_text("x", encoding="utf-8")
        (entries_dir / "link").symlink_to(entries_dir / "normal.txt")

        def render_read(target: Path) -> str:
            parent = target.parent if target.parent is not None else Path("/")
            script = read_tpl.replace("$${RootShell.quote(target.path)}", shlex.quote(str(target)))
            script = script.replace('$${RootShell.quote(target.parent ?: "/")}',
                                    shlex.quote(str(parent)))
            return script

        result = self.run_script(render_read(entries_dir))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("D\n"))
        body = result.stdout[2:]
        self.assertTrue(body.endswith("//\n"), repr(body[-40:]))
        records = body.split("//\n")[:-1]
        self.assertEqual(len(records), len(names) + 1)  # + symlink
        parsed = {}
        for rec in records:
            mode, size, raw_name = rec.split(" ", 2)
            name = raw_name.removeprefix("./")
            parsed[name] = (mode[0], int(size))
        for name in names:
            self.assertIn(name, parsed, parsed)
        self.assertEqual(parsed["normal.txt"], ("-", 3))
        self.assertEqual(parsed["space name.txt"], ("-", 5))
        self.assertEqual(parsed["newline\nname.txt"], ("-", 1))
        self.assertEqual(parsed["dir"][0], "d")
        self.assertEqual(parsed["link"][0], "l")

        file_target = entries_dir / "normal.txt"
        result = self.run_script(render_read(file_target))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("F\n"))
        self.assertIn("./normal.txt//", result.stdout)

        missing_target = entries_dir / "gone.txt"
        result = self.run_script(render_read(missing_target))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("F\n"))
        self.assertNotIn("./gone.txt//", result.stdout)

        missing_parent = self.root / "no-such-dir" / "target"
        result = self.run_script(render_read(missing_parent))
        self.assertEqual(result.returncode, 3, result.stderr)

        sizes_dir = self.root / "sizes"
        sizes_dir.mkdir()
        for name, content in (("a", b"x" * 5000), ("space dir", b"y" * 6000),
                              ("中文", b"z" * 7000), ("quote'name", b"q" * 8000)):
            p = sizes_dir / name
            p.mkdir()
            (p / "f.bin").write_bytes(content)
        names_for_sizes = ["a", "space dir", "missing", "中文", "quote'name"]
        args = " ".join(shlex.quote("./" + n) for n in names_for_sizes)
        script = sizes_tpl.replace("$${RootShell.quote(directory.path)}",
                                   shlex.quote(str(sizes_dir))).replace("$$args", args)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.split("\n")
        self.assertEqual(len(lines), len(names_for_sizes) + 1)
        self.assertEqual(lines[-1], "")
        for idx, name in enumerate(names_for_sizes):
            if name == "missing":
                self.assertEqual(lines[idx], "?")
            else:
                self.assertRegex(lines[idx], r"^[0-9]+$")
                self.assertGreater(int(lines[idx]), 0)
        empty_script = sizes_tpl.replace("$${RootShell.quote(directory.path)}",
                                         shlex.quote(str(sizes_dir))).replace("$$args", "")
        result = self.run_script(empty_script)
        self.assertEqual((result.returncode, result.stdout), (0, ""))

        parser = source
        self.assertIn("val header = result.out.take(2)", parser)
        self.assertLess(parser.index("result.timeout ->"), parser.index("result.exit == RootShell.Result.NO_SU"))
        self.assertLess(parser.index("result.exit == RootShell.Result.NO_SU"), parser.index("result.exit == 3"))
        self.assertIn('header != "D\\n" && header != "F\\n"', parser)
        self.assertIn('result.out.indexOf("//\\n", start)', parser)
        self.assertIn("start = end + 3", parser)
        self.assertNotIn("split(' ', limit = 3)", parser)
        self.assertIn("val record = result.out.substring(start, end)", parser)
        self.assertIn("val sp1 = record.indexOf(' ')", parser)
        self.assertIn("val sp2 = if (sp1 > 0) record.indexOf(' ', sp1 + 1) else -1", parser)
        self.assertIn("if (sp1 <= 0 || sp2 < 0)", parser)
        self.assertIn("val mode = record[0]", parser)
        self.assertIn('removePrefix("./")', parser)
        for guard in ("name.isEmpty()", "'/' in name", 'name == "."', 'name == ".."',
                      "'\\u0000' in name", "bytes == null", "bytes < 0L"):
            self.assertIn(guard, parser)
        self.assertIn("compareByDescending<DirectoryEntry> { it.name == focus }", parser)
        self.assertIn("thenByDescending { it.isDirectory }", parser)
        self.assertIn("thenBy(String.CASE_INSENSITIVE_ORDER) { it.name }", parser)
        self.assertIn('incomplete -> "目录读取不完整，部分项目可能未显示"', parser)
        self.assertIn('focus != null && entries.firstOrNull()?.name != focus -> "原路径已不存在，已打开所在目录"', parser)
        self.assertIn('entries.isEmpty() -> "空文件夹"', parser)
        self.assertIn("result.ok() && !result.truncated && lines.size == names.size + 1", parser)
        self.assertIn("kb?.times(1024L)", parser)

    def test_directory_size_range_contract_prevents_negative_or_wrapped_display(self):
        # Kotlin source contract plus arithmetic model, not host execution of Kotlin.
        source = ROOT_DIRECTORY.read_text(encoding="utf-8")
        read = extract_fun_body(source, "read")
        self.assertIn("bytes == null || bytes < 0L", read)
        self.assertIn("if (sp1 <= 0 || sp2 < 0)", read)
        sizes = extract_fun_body(source, "sizes")
        guard = "lines[index].toLongOrNull()?.takeIf { it >= 0L && it <= Long.MAX_VALUE / 1024L }"
        self.assertIn(guard, sizes)
        self.assertLess(sizes.index(guard), sizes.index("name to kb?.times(1024L)"))
        self.assertIn("result.ok() && !result.truncated && lines.size == names.size + 1", sizes)
        maximum = 2**63 - 1
        largest_kb = maximum // 1024
        for kb, expected in ((-1, None), (0, 0), (1, 1024),
                             (largest_kb, maximum - 1023), (largest_kb + 1, None), (maximum, None)):
            converted = kb * 1024 if 0 <= kb <= largest_kb else None
            self.assertEqual(converted, expected)
            if converted is not None:
                self.assertLessEqual(converted, maximum)
        folder = extract_fun_body(MAIN.read_text(), "FolderDialog", marker="private fun ")
        self.assertIn('sizes[entry.name]?.let { AppState.human(it) } ?: "大小未知"', folder)

    def test_scanmodels_protocol_and_display_contract(self):
        source = SCAN_MODELS.read_text(encoding="utf-8")
        body = extract_fun_body(source, "decodeProtocolPath")
        self.assertNotIn("Regex(", source)
        self.assertIn("private fun isProtocolBase64(encoded: String): Boolean", source)
        b64chars = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/")
        def valid(encoded):
            if not encoded:
                return False
            pad = 0
            for c in encoded:
                if c in b64chars:
                    if pad > 0:
                        return False
                elif c == "=":
                    pad += 1
                    if pad > 2:
                        return False
                else:
                    return False
            return pad < len(encoded)
        for ok in (b64("/data/local/tmp/a"), b64("/a"), "YQ==", "YQ"):
            self.assertTrue(valid(ok), ok)
        for bad in ("", "YQ===", "Y Q==", "YQ--", "YQ\n", "a=b=", "YQ==\t", "=", "==", "===", "YQ=Q"):
            self.assertFalse(valid(bad), bad)

        self.assertIn('if (encoded.isEmpty() || !isProtocolBase64(encoded)) return null', body)
        self.assertNotIn('Regex(', body)
        self.assertNotIn('matches(', body)
        self.assertIn("Base64.decode(encoded, Base64.NO_WRAP)", body)
        self.assertIn("catch (_: IllegalArgumentException)", body)
        self.assertIn("Base64.encodeToString(bytes, Base64.NO_WRAP) != encoded", body)
        self.assertIn("Charsets.UTF_8.newDecoder()", source)
        self.assertIn(".onMalformedInput(CodingErrorAction.REPORT)", source)
        self.assertIn(".onUnmappableCharacter(CodingErrorAction.REPORT)", source)
        self.assertIn("val decoder = protocolUtf8Decoder.get()", body)
        self.assertIn("decoder.reset()", body)
        self.assertNotIn("newDecoder()", body)
        self.assertIn("catch (_: CharacterCodingException)", body)
        self.assertIn("if (!path.startsWith('/') || '\\u0000' in path) return null", body)

        display = extract_fun_body(source, "displayCandidatePath")
        order = [
            "ch == '\\n' -> append(\"\\\\n\")",
            "ch == '\\r' -> append(\"\\\\r\")",
            "ch == '\\t' -> append(\"\\\\t\")",
            "Character.isISOControl(ch) -> append(\"\\\\u\").append(ch.code.toString(16).padStart(4, '0'))",
            "else -> append(ch)",
        ]
        positions = [display.index(token) for token in order]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("nextRowId.incrementAndGet()", source)
        self.assertIn("val nextRowId = AtomicLong()", source)
        self.assertIn("mutableStateMapOf<Long, ScanItem>()", source)

    def test_frame_metrics_contract(self):
        source = FRAME_METRICS.read_text(encoding="utf-8")
        header_block = re.search(
            r'appendLine\(\n\s*("elapsed_ms.*?),\n\s*\)', source, re.S).group(1)
        literals = re.findall(r'"((?:[^"\\]|\\.)*)"', header_block)
        header = "".join(kotlin_string_literal_to_python(x) for x in literals)
        columns = header.split("\t")
        self.assertEqual(columns, [
            "elapsed_ms", "intended_vsync_ns", "frame_ms", "deadline_ms",
            "target_period_ms", "first_draw", "deadline_miss", "deadline_basis",
            "estimated_missed_vsyncs", "largest_stage_hint", "collection_callback_drops",
            "surface_type", "ui_location", "input_ms", "animation_ms", "layout_measure_ms",
            "draw_ms", "sync_ms", "command_issue_ms", "swap_buffers_ms", "unknown_delay_ms",
            "gpu_ms",
        ])
        row_block = source[source.index("for (sample in snapshot) {"):source.index("if (snapshot.isEmpty())")]
        field_lines = re.findall(r"^\s*(?:append|appendLine)\(", row_block, re.M)
        self.assertEqual(len(field_lines), 22)
        self.assertEqual(row_block.count(".append('\\t')"), 21)
        self.assertIn("appendLine(formatMillis(sample.gpuNanos))", row_block)
        self.assertIn("append(tsv(sample.surfaceType)).append('\\t')", row_block)
        self.assertIn("append(tsv(sample.uiLocation)).append('\\t')", row_block)
        self.assertIn("append(sample.elapsedNanos / NANOS_PER_MILLI)", row_block)
        for token in (
            'appendLine("[帧时间记录]")',
            'appendLine("started_at=" + startedAt)',
            'appendLine("enabled=" + captured.enabled)',
            'appendLine("retained=" + snapshot.size + "/" + capacity + "; total_samples=" + captured.totalSamples)',
            'appendLine("ui_deadline_misses=" + captured.totalDeadlineMisses +',
            'appendLine("collection_callback_drops=" + captured.totalListenerCallbackDrops)',
            'if (snapshot.isEmpty()) appendLine("暂无帧采样")',
        ):
            self.assertIn(token, source)

        for token in (
            "private val capacity = maxSamples.coerceAtLeast(1)",
            "val input = nonNegative(frame.getMetric(FrameMetrics.INPUT_HANDLING_DURATION))",
            "if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {",
            "nonNegative(frame.getMetric(FrameMetrics.GPU_DURATION))",
            "nonNegative(frame.getMetric(FrameMetrics.DEADLINE))",
            "val periodNanos = targetPeriodNanos.coerceAtLeast(1L)",
            'val deadlineBasis = if (deadlineNanos > 0L) "frame_deadline" else "display_period_fallback"',
            "val frameBudgetNanos = if (deadlineNanos > 0L) deadlineNanos else periodNanos",
            "val deadlineMiss = !firstDraw && frameNanos > frameBudgetNanos",
            "(ceil(frameNanos.toDouble() / periodNanos).toInt() - 1).coerceAtLeast(1)",
            "if (samples.size == capacity) samples.removeFirst()",
            "samples.addLast(sample)",
            "totalSamples++",
            "totalDeadlineMisses++",
            "totalEstimatedMissedVsyncs += missedVsyncs",
            "totalListenerCallbackDrops += callbackDrops",
            "val frame = FrameMetrics(metrics)",
            "catch (_: Throwable) {",
            "samples.clear()",
            "totalSamples = 0L",
            "totalDeadlineMisses = 0L",
            "totalEstimatedMissedVsyncs = 0L",
            "totalListenerCallbackDrops = 0L",
            "if (closed) return",
            "callbackThread?.quitSafely()",
            "processingThread?.quitSafely()",
            'const val DEFAULT_MAX_SAMPLES = 1_200',
            'const val NANOS_PER_MILLI = 1_000_000L',
            'const val DEFAULT_FRAME_PERIOD_NANOS = 16_666_667L',
            "if (nanos < 0L || nanos > MILLIS_EXACT_LIMIT) {",
            'String.format(Locale.US, "%.3f", nanos.toDouble() / NANOS_PER_MILLI)',
            "var frac = (nanos % NANOS_PER_MILLI + 500L) / 1000L",
            'frac >= 100L -> frac.toString()',
            'return "$whole.$digits"',
            "value.filterNot { it.isISOControl() }.trim().take(96)",
            "cleaned.ifEmpty { fallback }",
            "value.replace('\\t', ' ').replace('\\r', ' ').replace('\\n', ' ')",
            "val refreshRate = activity.window.decorView.display?.refreshRate",
            "refreshRate != null && refreshRate.isFinite() && refreshRate > 0f",
            "(1_000_000_000.0 / refreshRate.toDouble()).toLong().coerceAtLeast(1L)",
        ):
            self.assertIn(token, source, token)

        self.assertNotIn("maxByOrNull", source)
        self.assertNotIn("arrayOf(", source)
        self.assertIn('var best = "unknown"', source)
        self.assertIn("var bestNanos = 0L", source)
        chain = re.findall(
            r'if \((\w+) > bestNanos\) \{ bestNanos = \1; best = "([a-z_]+)" \}', source)
        self.assertEqual([(var, stage) for var, stage in chain], [
            ("unknownDelay", "unknown_delay"), ("input", "input"),
            ("animation", "animation"), ("layoutMeasure", "layout_measure"),
            ("draw", "draw"), ("sync", "sync"), ("commandIssue", "command_issue"),
            ("swapBuffers", "swap_buffers"), ("gpu", "gpu"),
        ])

    def test_main_activity_regexes_and_contracts(self):
        main = MAIN.read_text(encoding="utf-8")

        def regex_literal(name: str) -> re.Pattern:
            literal = re.search(
                rf'private val {name} = Regex\("""(.*?)"""\)', main, re.S).group(1)
            return re.compile(literal)

        log_path = regex_literal("logPath")
        df_paths = regex_literal("dfPaths")
        duplicate_size = regex_literal("duplicateSize")

        cases = [
            ("/data/a", "/data/a"),
            ("== /data/a TOP20 ==", "/data/a TOP20 =="),
            ("重复: /p (12 字节)", "/p (12 字节)"),
            ("path /a/b", "/a/b"),
            ("a\t/path", "/path"),
            ("a：/path", "/path"),
            ("a\r\n/path", "/path"),
            ("a /p1 /p2", "/p1 /p2"),
        ]
        for text, expected in cases:
            match = log_path.search(text)
            self.assertIsNotNone(match, text)
            self.assertEqual(match.group(1), expected, text)
        for text in ("http://x/y", "//foo", " / foo"):
            self.assertIsNone(log_path.search(text), text)

        df = df_paths.match("/dev/block/dm-1 100G 50G 50G 50% /data")
        self.assertIsNotNone(df)
        self.assertEqual((df.group(1), df.group(2)), ("/dev/block/dm-1", "/data"))
        self.assertIsNone(df_paths.match("/dev/block/dm-1 100G 50G 50G 50%"))
        self.assertIsNotNone(duplicate_size.search("x (12 字节)"))
        self.assertIsNone(duplicate_size.search("x (12 字节) y"))
        self.assertIsNone(duplicate_size.search("x (字节)"))

        for token in (
            "val ascii = line.indexOf('=')",
            "val full = line.indexOf('＝')",
            "else -> minOf(ascii, full)",
            "if (idx <= 0) return null",
            "val key = line.substring(0, idx).trim()",
            "if (key.isEmpty()) return null",
            "return key to line.substring(idx + 1).trim()",
            'if (t.isEmpty() || t.startsWith("#")) continue',
            "if (kv.first == key) return kv.second",
            "if (v == \"0\" || v == \"1\") \"switch\" else \"param\"",
            'note = pendingNote.ifEmpty { explainKey(k) }',
            't.contains("|") -> {',
            "configLines.add(ConfigLine(\"rule\", initialValue = t, note = pendingNote))",
            "pendingNote = \"\"",
            'configLines.add(ConfigLine("raw", raw = line))',
            "fun addConfigRule()",
            "val lastStructured = state.configLines.indexOfLast { it.kind != \"raw\" }",
            "val insertAt = if (lastStructured >= 0) lastStructured + 1 else 0",
            "state.configLines.add(insertAt, line)",
            'editLine = ConfigLine("rule")',
            '"switch", "param" -> "$key=$value"',
            '"rule", "path" -> value.replace("\\r", "").replace("\\n", "").trim()',
            "private const val STATE_TAB = \"ui_tab\"",
            "private const val STATE_LOG_EXPANDED = \"ui_log_expanded\"",
            "private const val STATE_LAST_MS = \"ui_last_ms\"",
            "tab = state.getInt(STATE_TAB, 0).coerceIn(0, TabNames.lastIndex)",
            "logExpanded = state.getBoolean(STATE_LOG_EXPANDED, false)",
            "lastMs = state.getLong(STATE_LAST_MS, -1L)",
            "state.putInt(STATE_TAB, tab.coerceIn(0, TabNames.lastIndex))",
            "if (index !in TabNames.indices || tab == index) return",
            "if (!path.startsWith('/') || '\\u0000' in path || browseTarget != null) return",
            "val maxBytes = 64 * 1024",
            "val offset = if (start > 0L) start - 1L else 0L",
            "raf.seek(offset)",
            "raf.readFully(bytes)",
            "if (start > 0L && bytes[0] != '\\n'.code.toByte()) {",
            "from = if (i < bytes.size) i + 1 else bytes.size",
            "val text = String(bytes, from, bytes.size - from, Charsets.UTF_8)",
            "text.lineSequence().filter { it.isNotBlank() }.toList().takeLast(400)",
            "val visible = lines.filter { it.isNotBlank() }",
            "logLines = (logLines + visible).takeLast(400)",
            "private const val LOG_TRUNCATE_BYTES = 4_000_000L",
            "private const val LOG_KEEP_BYTES = 1_000_000",
            "if (logLength > LOG_TRUNCATE_BYTES) {",
            "raf.seek(logLength - tail.size)",
            'LogTail.read(logFile).ifBlank { "暂无日志" }',
            "val complete = result.out.lineSequence().any { it == \"ADGOD_SCAN_DONE\" }",
            "val fields = line.split('\\t', limit = 4)",
            "if (fields.size != 3 || fields[0] != \"ADGOD_ITEM_B64\")",
            "val size = fields[1].toLongOrNull()?.takeIf { it >= 0L }",
            "val path = decodeProtocolPath(fields[2])",
            "if (!Cleaner.isSelectionPathAllowed(batch.id, path))",
            "if (invalidProtocol) emptyList() else parsed",
            "val p = line.split('\\t', limit = 5)",
            "if (p.size != 4 || p[0] != \"ADGOD_ITEM_B64\" || size == null || dest == null || orig == null)",
            "if (!r.ok() || r.truncated || invalidProtocol)",
            'if (b < 1024) return "$b B"',
            "private const val HUMAN_EXACT_LIMIT = 9_007_199_254_740_992L",
            'if (b > HUMAN_EXACT_LIMIT) return String.format(Locale.US, "%.2f GB", b / 1073741824.0)',
            'b < 1024 * 1024 -> humanScaled(b, 1024L, 10L, " KB")',
            'b < 1024L * 1024 * 1024 -> humanScaled(b, 1048576L, 10L, " MB")',
            'else -> humanScaled(b, 1073741824L, 100L, " GB")',
            "private fun humanScaled(b: Long, divisor: Long, scale: Long, unit: String): String {",
            "var frac = (remainder * scale + divisor / 2) / divisor",
            "val elapsed = ms.coerceAtLeast(0L)",
            "val seconds = elapsed / 1000L",
            "var frac = (elapsed % 1000L * 10L + 500L) / 1000L",
            "if (frac >= 10L) {",
            '"$whole.$frac 秒"',
            'seconds < 3600L -> "${seconds / 60} 分 ${seconds % 60} 秒"',
            'else -> "${seconds / 3600} 小时 ${seconds % 3600 / 60} 分"',
        ):
            self.assertIn(token, main, token)


    # ------------------------------------------------ round 146 pure-shell canonical base64 / restore mkdir skip

    def test_round146_canonical_base64_shell_validation_matches_roundtrip(self):
        import base64 as _b64

        def noncanonical(token: str) -> str:
            alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
            body = token.rstrip("=")
            pad = len(token) - len(body)
            assert pad in (1, 2) and body
            idx = alphabet.index(body[-1])
            step = 16 if pad == 2 else 4
            assert idx % step == 0
            return body[:-1] + alphabet[idx + 1] + "=" * pad

        protocol = self.java("protocol")
        cases_ok = ["YQ==", "YWI=", "YWJj", "AAAA", _b64.b64encode(b"/a/b c").decode()]
        cases_bad = ["", "YQ", "YQ===", "====", "=AAA", "Y Q==", "YQ--", "YQ\n", "YQ==\t",
                     "a=b=", noncanonical("YQ=="), noncanonical("YWI=")]
        lines = [protocol]
        for tok in cases_ok:
            lines.append(f"adgod_b64_canon {shlex.quote(tok)}; echo \"ok:$?\"")
        for tok in cases_bad:
            lines.append(f"adgod_b64_canon {shlex.quote(tok)}; echo \"bad:$?\"")
        result = self.run_script("\n".join(lines))
        self.assertEqual(result.returncode, 0, result.stderr)
        out = result.stdout.splitlines()
        self.assertEqual(out[:len(cases_ok)], ["ok:0"] * len(cases_ok), out)
        self.assertEqual(out[len(cases_ok):], ["bad:1"] * len(cases_bad), out)

        # A non-canonical field in a V2 index row must be rejected like the old re-encode check.
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        dest = trash / "obj-noncanon"
        dest.write_bytes(b"payload")
        orig = self.sd / "orig-noncanon.txt"
        good_dest = _b64.b64encode(str(dest).encode()).decode()
        good_orig = _b64.b64encode(str(orig).encode()).decode()
        index.write_text(
            f"ADGOD_TRASH_V2\t{good_dest}\t{noncanonical(good_orig)}\n",
            encoding="utf-8")
        listed = self.run_script(self.sandbox(self.java("trashlist")))
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual(
            [l for l in listed.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")], [])
        restored = self.run_script(self.sandbox(self.java("trashrestore")))
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertIn("STAT=0|0", restored.stdout)
        self.assertTrue(dest.exists())
        self.assertFalse(orig.exists())

        # Same rejection in the selection protocol decode helper.
        noncanon_item = noncanonical(_b64.b64encode(b"/a b").decode())
        canon_item = _b64.b64encode(b"/a b").decode()
        sel = (protocol
               + f"\nadgod_decode_item {shlex.quote(noncanon_item)}; echo \"itembad=$?\"\n"
               + f"adgod_decode_item {shlex.quote(canon_item)}; echo \"itemok=$? $ADGOD_DECODED\"\n")
        sel_result = self.run_script(sel)
        self.assertIn("itembad=1", sel_result.stdout)
        self.assertIn("itemok=0 /a b", sel_result.stdout)

    def test_round146_restore_skips_mkdir_when_parent_exists(self):
        import shutil
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        existing_dir = self.sd / "restore-same"
        existing_dir.mkdir(parents=True)
        records = []
        for i in range(6):
            dest = trash / f"obj{i}"
            orig = existing_dir / f"file{i}.txt"
            dest.write_text(f"payload-{i}", encoding="utf-8")
            records.append(record(dest, orig))
        missing_dest = trash / "obj-missing-parent"
        missing_orig = self.sd / "new-parent" / "nested" / "file.txt"
        missing_dest.write_text("nested", encoding="utf-8")
        records.append(record(missing_dest, missing_orig))
        index.write_text("".join(records), encoding="utf-8")
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "mkdir.log"
        real = shutil.which("mkdir")
        wrapper = bindir / "mkdir"
        wrapper.write_text("#!/bin/sh\n"
                           f"printf 'mkdir %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                           f"exec {shlex.quote(real)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.sandbox(self.java("trashrestore")), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=7|0", result.stdout)
        for i in range(6):
            self.assertEqual((existing_dir / f"file{i}.txt").read_text(), f"payload-{i}")
        self.assertEqual(missing_orig.read_text(), "nested")
        calls = [l for l in log.read_text().splitlines() if l.startswith("mkdir ")]
        # Only the lock-directory init and the missing nested parent need mkdir;
        # the six existing parents are skipped.
        self.assertEqual(len(calls), 2, calls)
        self.assertEqual(len([l for l in calls if "new-parent" in l]), 1, calls)


    # ------------------------------------------------ round 150 batched du/rm in recycle consume delete

    def test_round150_trash_empty_batches_du_and_rm(self):
        import base64 as _b64
        import shlex
        import shutil
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        records = []
        total = 0
        for i in range(40):
            dest = trash / f"obj{i}"
            dest.write_bytes(b"x" * (i + 1))
            total += i + 1
            records.append(record(dest, self.sd / f"orig{i}.txt"))
        index.write_text("".join(records), encoding="utf-8")
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "calls.log"
        for tool in ("du", "rm"):
            real = shutil.which(tool)
            wrapper = bindir / tool
            wrapper.write_text("#!/bin/sh\n"
                               f"printf '{tool} %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                               f"exec {shlex.quote(real)} \"$@\"\n")
            wrapper.chmod(0o755)
        result = self.run_script(self.sandbox(self.java("trashempty")), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=40|{total}", result.stdout)
        self.assertEqual(result.stdout.count("已永久删除 "), 40)
        self.assertEqual(list(trash.iterdir()), [])
        self.assertEqual(index.read_text(encoding="utf-8"), "")
        calls = log.read_text().splitlines()
        du_calls = [l for l in calls if l.startswith("du ")]
        rm_calls = [l for l in calls if l.startswith("rm -rf -- ")]
        # 40 objects: one batched du -sb call (64 limit covers all 40) and one batched rm -rf call.
        self.assertEqual(len(du_calls), 1, du_calls)
        self.assertEqual(len(rm_calls), 1, rm_calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round150_trash_selected_delete_keeps_failed_record_and_retries(self):
        import base64 as _b64
        import shlex
        import shutil
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        records = []
        items = []
        total = 0
        selected = []
        for i in range(6):
            dest = trash / f"obj{i}"
            dest.write_bytes(b"y" * (i + 2))
            orig = self.sd / f"pick{i}.txt"
            rec = record(dest, orig)
            records.append(rec)
            key = (str(dest), str(orig))
            selected.append(key)
            items.append(key)
        bad_dest = trash / "badobj"
        bad_dest.write_bytes(b"b" * 99)
        bad_orig = self.sd / "bad.txt"
        bad_rec = record(bad_dest, bad_orig)
        records.append(bad_rec)
        items.append((str(bad_dest), str(bad_orig)))
        for i in range(2):
            dest = trash / f"keep{i}"
            dest.write_bytes(b"k")
            records.append(record(dest, self.sd / f"keep{i}.txt"))
        index.write_text("".join(records), encoding="utf-8")
        for i in range(6):
            total += i + 2
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "calls.log"
        real_rm = shutil.which("rm")
        wrapper = bindir / "rm"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'rm %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "for a in \"$@\"; do case \"$a\" in *badobj) exit 1;; esac; done\n"
            f"exec {shlex.quote(real_rm)} \"$@\"\n")
        wrapper.chmod(0o755)
        args = ["trashselected", "false"]
        for dest, orig in items:
            args.append(b64(dest + "\u001f" + orig))
        script = self.sandbox(self.java(*args))
        result = self.run_script(script, bindir)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"STAT=6|{total}", result.stdout)
        self.assertTrue(any(l.startswith("删除失败，索引已保留 ") and l.endswith("bad.txt")
                            for l in result.stderr.splitlines()), result.stderr)
        self.assertTrue(bad_dest.exists())
        for i in range(6):
            self.assertFalse((trash / f"obj{i}").exists())
        for i in range(2):
            self.assertTrue((trash / f"keep{i}").exists())
        remaining = [l for l in index.read_text(encoding="utf-8").splitlines() if l]
        self.assertEqual(len(remaining), 3, remaining)
        self.assertIn(bad_rec.strip(), remaining)
        self.assertIn(record(trash / "keep0", self.sd / "keep0.txt").strip(), remaining)
        self.assertIn(record(trash / "keep1", self.sd / "keep1.txt").strip(), remaining)
        rm_calls = [l for l in log.read_text().splitlines() if l.startswith("rm ")]
        self.assertTrue(any(len(l.split()) > 4 for l in rm_calls), rm_calls)
        self.assertGreaterEqual(len(rm_calls), 4, rm_calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round154_trash_empty_size_batch_misalignment_falls_back_per_item(self):
        import shlex
        import shutil
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        records = []
        total = 0
        for i in range(3):
            dest = trash / f"obj{i}"
            dest.write_bytes(b"m" * (i + 4))
            total += i + 4
            records.append(record(dest, self.sd / f"orig{i}.txt"))
        index.write_text("".join(records), encoding="utf-8")
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "calls.log"
        real_du = shutil.which("du")
        wrapper = bindir / "du"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'du %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "if [ $# -gt 2 ]; then exit 1; fi\n"
            f"exec {shlex.quote(real_du)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.sandbox(self.java("trashempty")), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=3|{total}", result.stdout)
        self.assertEqual(list(trash.iterdir()), [])
        self.assertEqual(index.read_text(encoding="utf-8"), "")
        du_calls = [l for l in log.read_text().splitlines() if l.startswith("du ")]
        # One failed batch attempt plus one du -sb per object.
        self.assertEqual(len(du_calls), 4, du_calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round216_consume_index_keeps_append_fd_for_next_index(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        self.assertIn('exec 8>> \\"$adgod_next\\"', source)
        self.assertIn('exec 8>&-', source)
        self.assertNotIn('printf \'%s\\\\n\' \\"$adgod_raw\\" >> \\"$adgod_next\\"', source)
        self.assertNotIn('printf \'%s\\\\n\' \\"$adgod_rline\\" >> \\"$adgod_next\\"', source)
        self.assertIn('printf \'%s\\\\n\' \\"$adgod_raw\\" >&8', source)

    def test_round232_b64_dec_writes_marker_in_single_printf(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        self.assertIn(r"if [ \"$3\" = 1 ]; then printf '%b.' \"$adgod_out\" > \"$adgod_bo\"", source)
        self.assertIn(r'adgod_b64_dec \"$1\" \"$adgod_dout\" 1', source)
        self.assertIn(r'adgod_b64_dec \"$adgod_encoded\" \"$T/p.$adgod_i\" 1', source)
        self.assertIn(r'adgod_b64_dec \"$1\" \"$adgod_sdout\" 1', source)
        self.assertNotIn(r"printf '.' >> \"$adgod_dout\"", source)
        self.assertNotIn(r"printf '.' >> \"$adgod_sdout\"", source)
        self.assertNotIn(r"printf '.' >> \"$T/b64\"", source)
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        orig = self.sd / "-tail\n\tspace 名.\n"
        dest = trash / "obj-marker"
        dest.write_bytes(b"payload-marker")
        index.write_text(record(dest, orig), encoding="utf-8")
        script = self.sandbox(self.java("trashrestore"))
        self.assertNotIn('printf \'.\' >> "$adgod_dout"', script)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertEqual(orig.read_bytes(), b"payload-marker")
        self.assertFalse(dest.exists())

    def test_round222_consume_index_purge_reuses_append_fds_for_work_lists(self):
        script = self.sandbox(self.java("trashempty"))
        self.assertIn('then adgod_purge=1; exec 6>> "$adgod_pw.d"; exec 7>> "$adgod_pw.r"; exec 4>> "$adgod_pw.m"; fi', script)
        self.assertIn('"$dest" >&6 2>/dev/null && printf', script)
        self.assertIn('"$adgod_raw" >&7 2>/dev/null && printf', script)
        self.assertIn('"$adgod_d64" "$adgod_name" >&4 2>/dev/null; then', script)
        self.assertIn('if [ "$adgod_purge" = 1 ]; then exec 6>&- 7>&- 4>&-; fi', script)
        self.assertIn('adgod_unlock_index() { exec 9>&-; }', script)
        self.assertNotIn('exec 9>> "$adgod_pw', script)
        self.assertNotIn('>> "$adgod_pw.d" 2>/dev/null', script)
        self.assertNotIn('>> "$adgod_pw.r" 2>/dev/null', script)
        self.assertNotIn('>> "$adgod_pw.m" 2>/dev/null', script)
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        records = []
        total = 0
        for i in range(10):
            dest = trash / f"obj{i}"
            dest.write_bytes(b"z" * (i + 2))
            total += i + 2
            records.append(record(dest, self.sd / f"orig{i}.txt"))
        index.write_text("".join(records), encoding="utf-8")
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=10|{total}", result.stdout)
        self.assertEqual(list(trash.iterdir()), [])
        self.assertEqual(index.read_text(encoding="utf-8"), "")

    def test_round214_restore_rechecks_parent_safety_only_after_mkdir(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        self.assertIn('{ [ -d \\"${orig%/*}\\" ] || { mkdir -p \\"${orig%/*}\\" 2>/dev/null && adgod_parent_safe \\"$orig\\"; }; }', source)
        self.assertNotIn('{ [ -d \\"${orig%/*}\\" ] || mkdir -p \\"${orig%/*}\\" 2>/dev/null; } && adgod_parent_safe', source)

    def test_round206_trash_empty_invokes_du_directly_without_sh_wrapper(self):
        import shlex
        import shutil
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        records = []
        total = 0
        for i in range(5):
            dest = trash / f"obj{i}"
            dest.write_bytes(b"y" * (i + 2))
            total += i + 2
            records.append(record(dest, self.sd / f"orig{i}.txt"))
        index.write_text("".join(records), encoding="utf-8")
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "calls.log"
        for tool in ("du", "sh", "rm"):
            real = shutil.which(tool)
            wrapper = bindir / tool
            wrapper.write_text("#!/bin/sh\n"
                               f"printf '{tool} %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                               f"exec {shlex.quote(real)} \"$@\"\n")
            wrapper.chmod(0o755)
        script = self.sandbox(self.java("trashempty"))
        self.assertIn('xargs -0 -n 256 du -sb < "$adgod_pw.d" > "$adgod_pw.s"', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=5|{total}", result.stdout)
        self.assertEqual(list(trash.iterdir()), [])
        self.assertEqual(index.read_text(encoding="utf-8"), "")
        lines = log.read_text().splitlines()
        du_calls = [l for l in lines if l.startswith("du ")]
        self.assertEqual(len(du_calls), 1, du_calls)
        self.assertEqual(len([l for l in lines if l.startswith("sh ")]), 0, lines)
        self.assertEqual(len([l for l in lines if l.startswith("rm -rf -- ")]), 1, lines)


    # ------------------------------------------------ round 171 pure-shell base64 decoder

    def test_round171_pure_shell_base64_decoder_byte_matrix(self):
        import base64 as _b64
        import shlex
        import shutil
        protocol = self.java("protocol")
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "b64.log"
        real = shutil.which("base64")
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh" + chr(10) +
            f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(log))}" + chr(10) +
            f"exec {shlex.quote(real)} \"$@\"" + chr(10))
        wrapper.chmod(0o755)
        outdir = self.root / "decoded"
        outdir.mkdir()
        cases = [
            b"a", b"ab", b"abc", b"abcd", b"abcde",
            "中文/路径 空格.txt".encode(),
            b"line\nbreak\ttab",
            b"$(id)`quote`'\"\\end\\",
            bytes(range(1, 128)),
            bytes(range(128, 256)),
            bytes(range(1, 256)),
            b"x" * 257,
        ]
        script = protocol + chr(10)
        for i, raw in enumerate(cases):
            enc = _b64.b64encode(raw).decode()
            out = outdir / f"c{i}.bin"
            script += f"adgod_b64_dec {shlex.quote(enc)} {shlex.quote(str(out))} || exit 1" + chr(10)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        for i, raw in enumerate(cases):
            self.assertEqual((outdir / f"c{i}.bin").read_bytes(), raw, i)
        self.assertFalse(log.exists(), log.read_text() if log.exists() else "")

    def test_round178_pure_shell_decoder_buffers_groups_into_one_write(self):
        import base64 as _b64
        import shlex
        protocol = self.java("protocol")
        self.assertIn("adgod_out=''; adgod_brem=$adgod_bin;", protocol)
        self.assertIn('adgod_out="$adgod_out$adgod_e"; done;', protocol)
        self.assertIn('printf \'%b\' "$adgod_out" > "$adgod_bo" || return 1;', protocol)
        self.assertNotIn('printf \'%b\' "$adgod_e" >> "$adgod_bo"', protocol)
        raw = bytes((i * 37 + 11) % 256 for i in range(4096)) + b"\n\t/\xff\x00"
        enc = _b64.b64encode(raw).decode()
        out = self.root / "round178-decoded.bin"
        script = protocol + chr(10) + f"adgod_b64_dec {shlex.quote(enc)} {shlex.quote(str(out))} || exit 1" + chr(10)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(out.read_bytes(), raw)
        empty = self.root / "round178-empty.bin"
        empty.write_bytes(b"stale")
        result = self.run_script(protocol + chr(10) + f"adgod_b64_dec '' {shlex.quote(str(empty))} || exit 1" + chr(10))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(empty.read_bytes(), b"")

    def test_round183_format_millis_uses_integer_scaling_on_exact_range(self):
        source = FRAME_METRICS.read_text(encoding="utf-8")
        self.assertIn("const val MILLIS_EXACT_LIMIT = 9_007_199_254_740_992L", source)
        fmt = extract_fun_body(source, "formatMillis", marker="fun ")
        self.assertIn("if (nanos < 0L || nanos > MILLIS_EXACT_LIMIT) {", fmt)
        self.assertIn("var frac = (nanos % NANOS_PER_MILLI + 500L) / 1000L", fmt)
        self.assertIn("if (frac >= 1000L) {", fmt)
        self.assertIn('frac >= 100L -> frac.toString()', fmt)
        self.assertIn('frac >= 10L -> "0$frac"', fmt)
        self.assertIn('else -> "00$frac"', fmt)
        self.assertIn('return "$whole.$digits"', fmt)
        for nanos, expected in (
            (0, "0.000"), (499, "0.000"), (500, "0.001"), (999, "0.001"),
            (1500, "0.002"), (16_666_667, "16.667"), (999_499, "0.999"),
            (999_500, "1.000"), (1_000_500, "1.001"),
        ):
            whole = nanos // 1_000_000
            frac = (nanos % 1_000_000 + 500) // 1000
            if frac >= 1000:
                whole += 1
                frac = 0
            digits = str(frac) if frac >= 100 else (f"0{frac}" if frac >= 10 else f"00{frac}")
            self.assertEqual(f"{whole}.{digits}", expected, nanos)

    def test_round184_frame_export_preallocates_builder_capacity(self):
        source = FRAME_METRICS.read_text(encoding="utf-8")
        self.assertIn("return buildString(1024 + snapshot.size * 320) {", source)
        self.assertIn("const val DEFAULT_MAX_SAMPLES = 1_200", source)
        self.assertIn("const val MILLIS_EXACT_LIMIT = 9_007_199_254_740_992L", source)

    def test_round184_trash_cleanup_work_includes_batch_temp_files(self):
        script = self.java("trashfuncs")
        for suffix in ("in", "raw", "mk"):
            self.assertIn(f".work.$$.tb.{suffix}", script)
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        shell = self.sandbox(script) + chr(10) + (
            'for adgod_s in in raw mk; do printf x > "$ADGOD_INDEX_DIR/.work.$$.tb.$adgod_s"; done' + chr(10) +
            'adgod_cleanup_work' + chr(10) +
            'for adgod_s in in raw mk; do [ ! -e "$ADGOD_INDEX_DIR/.work.$$.tb.$adgod_s" ] || exit 7; done' + chr(10))
        result = self.run_script(shell)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round187_export_timestamp_formatter_is_reused_per_thread(self):
        source = FRAME_METRICS.read_text()
        self.assertIn("val ExportTimeFormat: ThreadLocal<SimpleDateFormat> = ThreadLocal.withInitial {", source)
        self.assertIn('SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US)', source)
        self.assertIn("val startedAt = ExportTimeFormat.get().format(Date(sessionStartWallMillis))", source)
        self.assertNotIn('val startedAt = SimpleDateFormat(', source)

    def test_round191_trash_selected_skips_parse_for_unselected_v2_records(self):
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"

        def device(path: Path) -> str:
            return "/storage/emulated/0/" + str(path.relative_to(self.sd))

        records = []
        pairs = []
        for i in range(40):
            dest = trash / f"obj{i}"
            dest.write_text(f"v{i}", encoding="utf-8")
            orig = self.sd / f"r{i}.txt"
            records.append(record(dest, orig))
            pairs.append((dest, orig))
        index.write_text("".join(records), encoding="utf-8")

        sel_dest, sel_orig = pairs[39]
        args = ["trashselected", "true", b64(device(sel_dest) + "\u001f" + device(sel_orig))]
        script = self.java(*args)
        script = self.sandbox(script)
        for dest, orig in pairs:
            script = script.replace(b64(device(dest)), b64(str(dest)))
            script = script.replace(b64(device(orig)), b64(str(orig)))
        self.assertIn('adgod_selected "$adgod_fastd$ADGOD_TAB$adgod_fasto"', script)
        counter = self.root / "parse.count"
        marker = "adgod_parse_index_line() {"
        self.assertEqual(script.count(marker), 1)
        script = script.replace(marker, marker + f"\n    printf 'x' >> '{counter}'", 1)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertEqual(sel_orig.read_text(encoding="utf-8"), "v39")
        self.assertFalse(sel_dest.exists())
        self.assertEqual(counter.read_text(), "x")
        kept = [idx for idx in range(39) if (self.sd / f"r{idx}.txt").exists() is False]
        self.assertEqual(kept, list(range(39)))
        self.assertEqual(index.read_text(encoding="utf-8"), "".join(records[:39]))


    def test_round192_protocol_check_and_scan_parsing_avoid_extra_passes(self):
        source = SCAN_MODELS.read_text(encoding="utf-8")
        self.assertNotIn("Regex(", source)
        self.assertIn("private fun isProtocolBase64(encoded: String): Boolean", source)
        self.assertIn("if (encoded.isEmpty() || !isProtocolBase64(encoded)) return null", source)
        main = MAIN.read_text(encoding="utf-8")
        finish = extract_fun_body(main, "finishScan", marker="private fun ")
        self.assertNotIn('.filter { it.startsWith("ADGOD_ITEM_B64") }', finish)
        self.assertIn("for (line in result.out.lineSequence())", finish)
        self.assertIn("val parsed = ArrayList<ScanItem>()", finish)
        self.assertIn("val items = if (invalidProtocol) emptyList() else parsed", finish)
        self.assertIn("val complete = result.out.lineSequence().any { it == \"ADGOD_SCAN_DONE\" }", finish)


    def test_round193_directory_and_path_lookup_avoid_split_allocations(self):
        directory = ROOT_DIRECTORY.read_text(encoding="utf-8")
        self.assertNotIn(".split(", directory)
        self.assertIn("val record = result.out.substring(start, end)", directory)
        self.assertIn("val sp1 = record.indexOf(' ')", directory)
        shell = ROOT_SHELL.read_text(encoding="utf-8")
        self.assertNotIn("path.split(\":\")", shell)
        self.assertIn("int end = path.indexOf(':', start);", shell)
        self.assertIn("if (end > start) {", shell)
        self.assertIn("if (end == len) break;", shell)


    def test_round195_selection_root_avoids_per_call_arrays_and_concat(self):
        source = CLEANER.read_text()
        root_body = source.split("private static String selectionRoot(", 1)[1].split("\n    }", 1)[0]
        self.assertIn("private static boolean pathUnderRoot(String path, String root)", source)
        self.assertIn("pathUnderRoot(path, SD + \"/Download\")", root_body)
        self.assertIn("path.charAt(root.length()) == '/'", source)
        self.assertNotIn("new String[]{", root_body)
        self.assertNotIn('root + "/"', root_body)
        self.assertNotIn("for (String root : roots)", root_body)


    def test_round196_batch_script_generation_shares_config_reads(self):
        source = CLEANER.read_text()
        self.assertIn("private static String cfg(Context c, String name, java.util.Map<String, String> cfgCache)", source)
        self.assertIn("if (cfgCache.containsKey(name)) return cfgCache.get(name);", source)
        run_all = source.split("public static RootShell.Result runAllOnce", 1)[1].split("\n    }", 1)[0]
        # 第 274 轮：一键批量脚本改用共享前奏，配置缓存与任务体构建移到 batchScriptFor。
        self.assertIn("batchScriptFor(c, ids, safeIds, skippedIds)", run_all)
        batch = source.split("static String batchScriptFor(Context c, String[] ids,", 1)[1].split("\n    }", 1)[0]
        self.assertIn("java.util.Map<String, String> cfgCache = new java.util.HashMap<String, String>();", batch)
        # 第 279 轮：任务体按 est 只生成可达分支，批量/预估调用带上 est 参数。
        # 第 287 轮：批量体不写白名单函数库（wlLib=false）；单项 trash1 才写。
        self.assertIn("scriptBody(c, id, cfgCache, false, \"trash1\".equals(id))", batch)
        est = source.split("public static String estimateScript", 1)[1].split("\n    }", 1)[0]
        self.assertIn("scriptFor(c, id, true, cfgCache)", est)
        script_for = source.split("private static String scriptFor(Context c, String id, boolean estimate,", 1)[1].split("\n    }", 1)[0]
        self.assertIn("scriptBody(c, id, cfgCache, est, white)", script_for)
        script_body = source.split("private static String scriptBody(Context c, String id,", 1)[1].split("\n    }", 1)[0]
        for call in ("trashScript(c, cfgCache, est, wlLib)", "fstrimScript(c, cfgCache, est)",
                     "dex2Script(c, cfgCache, est)", "dbScript(c, cfgCache, est)",
                     "sortScript(c, \"file_sort.md\", \"文件归类\", cfgCache, est)",
                     "oldFile(c, cfgCache)", "dupScan(c, cfgCache)", "bigFiles(c, cfgCache)"):
            self.assertIn(call, script_body)
        self.assertNotIn('cfg(c, "config.md")', source)
        self.assertNotIn('cfg(c, "scan.md")', source)
        scan_list = source.split("private static String scanListScript(Context c, String id, java.util.Map<String, String> cfgCache,", 1)[1].split("\n    }", 1)[0]
        self.assertIn("cfg(c, \"scan.md\", cfgCache)", scan_list)
        delete_sel = source.split("private static String deleteSelectedScript(Context c, String id, List<String> paths, java.util.Map<String, String> cfgCache)", 1)[1].split("\n    }", 1)[0]
        self.assertIn("cfg(c, \"config.md\", cfgCache)", delete_sel)
        # 第 289 轮：勾选删除内嵌扫描不再重复带 adgod_pf 定义（前奏已提供）。
        self.assertIn("scanListScript(c, id, cfgCache, false)", delete_sel)


    def test_round248_trash_selected_precomputes_awk_index_marks(self):
        from test_common import record as _record
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        records = []
        expected_remaining = []
        pairs = []
        selected = []
        selected_total = 0
        for i in range(60):
            dest = trash / f"obj{i}"
            size = i + 1
            dest.write_bytes(b"x" * size)
            orig = self.sd / f"r{i}.txt"
            rec = _record(dest, orig)
            pairs.append((dest, orig))
            records.append(rec)
            if i % 2 == 0:
                selected.append((dest, orig))
                selected_total += size
            else:
                expected_remaining.append(rec)
        index.write_text("".join(records), encoding="utf-8")
        args = ["trashselected", "false"]
        for dest, orig in selected:
            args.append(b64(self.device_path(dest) + "\u001f" + self.device_path(orig)))
        script = self.java(*args)
        self.assertIn("ADGOD_SEL_CHOSEN=\"$ADGOD_INDEX_DIR/.work.$$.chosen\"", script)
        self.assertIn("printf '%s\\n'", script)
        self.assertNotIn("grep -Fxq --", script)
        self.assertIn("ADGOD_SEL_KEYS='';", script)
        self.assertIn('adgod_selected() { case "$ADGOD_SEL_KEYS$ADGOD_LF" in *"$ADGOD_LF$1$ADGOD_LF"*) return 0;; esac; return 1; };', script)
        self.assertIn("adgod_marks=1", script)
        self.assertIn("FILENAME==ARGV[1]{m[$0]=1;next}", script)
        script = self.sandbox(script)
        for dest, orig in pairs:
            script = script.replace(b64(self.device_path(dest)), b64(str(dest)))
            script = script.replace(b64(self.device_path(orig)), b64(str(orig)))
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT={len(selected)}|{selected_total}", result.stdout)
        for i, (dest, _orig) in enumerate(pairs):
            self.assertEqual(dest.exists(), i % 2 == 1, i)
        self.assertEqual(index.read_text(encoding="utf-8"), "".join(expected_remaining))
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round327_trashselected_fallback_matches_keys_without_grep(self):
        # 第 327 轮：勾选键一次读入 ADGOD_SEL_KEYS，慢速回退用换行界定 case 精确匹配，
        # 去掉逐条外部 grep；仅完全相等的键命中，前缀/子串不算。
        import shlex
        import shutil
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        records, pairs, selected = [], [], []
        for i in range(30):
            dest = trash / f"g327-{i}"
            dest.write_bytes(b"z")
            orig = self.sd / f"g327-{i}.txt"
            records.append(record(dest, orig))
            pairs.append((dest, orig))
            if i % 3 == 0:
                selected.append((dest, orig))
        index.write_text("".join(records), encoding="utf-8")
        args = ["trashselected", "true"]
        for dest, orig in selected:
            args.append(b64(self.device_path(dest) + "\u001f" + self.device_path(orig)))
        script = self.sandbox(self.java(*args))
        self.assertNotIn("grep -Fxq --", script)
        self.assertIn("ADGOD_SEL_KEYS='';", script)
        self.assertIn('adgod_selected() { case "$ADGOD_SEL_KEYS$ADGOD_LF" in *"$ADGOD_LF$1$ADGOD_LF"*) return 0;; esac; return 1; };', script)
        for dest, orig in pairs:
            script = script.replace(b64(self.device_path(dest)), b64(str(dest)))
            script = script.replace(b64(self.device_path(orig)), b64(str(orig)))
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "calls.log"
        for tool in ("grep", "awk"):
            real = shutil.which(tool)
            wrapper = bindir / tool
            body = ("#!/bin/sh\n"
                    f"printf '%s %s\\n' {shlex.quote(tool)} \"$*\" >> {shlex.quote(str(log))}\n")
            if tool == "awk":
                # 让合并预扫描（带 marksf=）失败，强制走慢速逐条回退路径触发 adgod_selected。
                body += 'for a in "$@"; do case "$a" in *marksf=*) exit 1;; esac; done\n'
            body += f"exec {shlex.quote(real)} \"$@\"\n"
            wrapper.write_text(body)
            wrapper.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT={len(selected)}|0", result.stdout)
        for i, (dest, orig) in enumerate(pairs):
            if i % 3 == 0:
                self.assertFalse(dest.exists(), i)
                self.assertTrue(orig.exists(), i)
            else:
                self.assertTrue(dest.exists(), i)
                self.assertFalse(orig.exists(), i)
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertEqual([l for l in calls if l.startswith("grep ")], [], calls)
        self.assertEqual(index.read_text(encoding="utf-8"),
                         "".join(records[i] for i in range(30) if i % 3 != 0))
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round252_delete_batches_index_decode_and_worker_validation(self):
        import shlex
        import shutil
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        records = []
        expected_deleted = []
        total = 0
        for i in range(76):
            if i % 15 == 0:
                rec_name = f"删除 中文 {i}\t名\n尾.bin"
            elif i % 15 == 1:
                rec_name = ("长" * (30 + i % 5)) + f"-{i}.dat"
            else:
                rec_name = f"del{i}.txt"
            orig = self.sd / rec_name
            dest = trash / f"obj{i}"
            size = (i % 7) + 1
            dest.write_bytes(b"d" * size)
            total += size
            records.append(record(dest, orig))
            expected_deleted.append((dest, orig, size))
        missing_dest = trash / "missing-obj"
        missing_orig = self.sd / "missing-orig.txt"
        missing_rec = record(missing_dest, missing_orig)
        records.append(missing_rec)
        escape_dest = trash / "escape-obj"
        escape_dest.write_bytes(b"e" * 5)
        escape_orig = str(self.sd) + "/x/../escape.txt"
        escape_rec = record(escape_dest, escape_orig)
        records.append(escape_rec)
        index.write_text("".join(records), encoding="utf-8")
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "calls.log"
        for tool in ("base64", "du", "rm"):
            real = shutil.which(tool)
            wrapper = bindir / tool
            wrapper.write_text("#!/bin/sh\n"
                               f"printf '{tool} %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                               f"exec {shlex.quote(real)} \"$@\"\n")
            wrapper.chmod(0o755)
        script = self.sandbox(self.java("trashempty"))
        for needle in (
            'adgod_del_fast=0',
            'base64 -d < "$adgod_fb64"',
            'xargs -0 -n 512 "$adgod_self" -c',
            'adgod_dfile=$1; shift; exec 6>> "$adgod_dfile"',
            '.work.$$.fb64',
            '.work.$$.fres',
        ):
            self.assertIn(needle, script)
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=76|{total}", result.stdout)
        self.assertEqual(result.stdout.count("已永久删除 "), 76)
        self.assertIn(f"跳过（回收站对象不存在）{missing_orig}", result.stderr)
        for dest, orig, _size in expected_deleted:
            self.assertFalse(dest.exists())
        self.assertTrue(escape_dest.exists())
        self.assertEqual(index.read_text(encoding="utf-8"), missing_rec + escape_rec)
        calls = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -d")), 1, calls)
        self.assertEqual(sum(1 for l in calls if l.startswith("du ")), 1, calls)
        self.assertEqual(sum(1 for l in calls if l.startswith("rm -rf -- ")), 1, calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 勾选删除走批量解码快路径：未勾选项原样保留，缺失/越界勾选项保留。
        records = []
        selected = []
        expected_remaining = []
        selected_total = 0
        for i in range(100):
            dest = trash / f"sel{i}"
            orig = self.sd / f"sel-orig-{i}.txt"
            size = (i % 5) + 1
            if i < 38:
                dest.write_bytes(b"s" * size)
                selected_total += size
                selected.append((dest, orig))
                records.append(record(dest, orig))
            elif i == 38:
                selected.append((dest, orig))
                records.append(record(dest, orig))
            elif i == 39:
                dest.write_bytes(b"z" * 3)
                bad_orig = str(self.sd) + "/q/../bad.txt"
                selected.append((dest, bad_orig))
                records.append(record(dest, bad_orig))
            else:
                dest.write_bytes(b"k" * 2)
                records.append(record(dest, orig))
                expected_remaining.append(record(dest, orig))
        index.write_text("".join(records), encoding="utf-8")
        args = ["trashselected", "false"]
        for dest, orig in selected:
            args.append(b64(self.device_path(dest) + "\u001f" + self.device_path(Path(orig))))
        script2 = self.java(*args)
        script2 = self.sandbox(script2)
        for dest, orig in selected:
            script2 = script2.replace(b64(self.device_path(dest)), b64(str(dest)))
            script2 = script2.replace(b64(self.device_path(Path(orig))), b64(str(orig)))
        log.write_text("")
        result2 = self.run_script(script2, bindir)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertIn(f"STAT=38|{selected_total}", result2.stdout)
        missing_selected = trash / "sel38"
        self.assertFalse(missing_selected.exists())
        keep_lines = index.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(keep_lines), 62, keep_lines[:3])
        self.assertIn(record(missing_selected, self.sd / "sel-orig-38.txt").strip(), keep_lines)
        self.assertIn(record(trash / "sel39", str(self.sd) + "/q/../bad.txt").strip(), keep_lines)
        for rec in expected_remaining:
            self.assertIn(rec.strip(), keep_lines)
        calls2 = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls2 if l.startswith("base64 -d")), 1, calls2)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 混入旧格式行时回退旧逐条循环，不启用批量解码。
        mixed = []
        mixed_targets = []
        for i in range(40):
            dest = trash / f"mix{i}"
            orig = self.sd / f"mix-orig-{i}.txt"
            dest.write_bytes(b"m")
            mixed.append(record(dest, orig))
            mixed_targets.append((dest, orig))
        legacy = f"{self.sd / 'legacy-dest.txt'}\t{self.sd / 'legacy-orig.txt'}\n"
        index.write_text("".join(mixed) + legacy, encoding="utf-8")
        log.write_text("")
        result3 = self.run_script(self.sandbox(self.java("trashempty")), bindir)
        self.assertEqual(result3.returncode, 0, result3.stderr)
        self.assertIn("STAT=40|40", result3.stdout)
        for dest, _orig in mixed_targets:
            self.assertFalse(dest.exists())
        self.assertEqual(index.read_text(encoding="utf-8"), legacy)
        calls3 = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls3 if l.startswith("base64 -d")), 0, calls3)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round253_selected_restore_batches_decode_and_preserves_order(self):
        import shlex
        import shutil
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        records = []
        selected = []
        expected_restored = []
        expected_remaining = []
        conflict_orig = self.sd / "conflict-file.txt"
        conflict_orig.write_text("existing", encoding="utf-8")
        for i in range(100):
            dest = trash / f"selr{i}"
            if i % 17 == 0:
                name = f"恢复 中文 {i}\t名\n尾.txt"
            elif i % 17 == 1:
                name = ("长" * (30 + i % 5)) + f"-{i}.dat"
            else:
                name = f"restore-{i}.txt"
            orig = self.sd / name
            rec = record(dest, orig)
            records.append(rec)
            if i < 57:
                dest.write_bytes(b"p-%d" % i)
                selected.append((dest, orig))
                expected_restored.append((dest, orig))
            elif i == 57:
                selected.append((dest, orig))
                expected_remaining.append((i, rec))
            elif i == 58:
                dest.write_bytes(b"conflict")
                conflict_rec = record(dest, conflict_orig)
                records[-1] = conflict_rec
                selected.append((dest, conflict_orig))
                expected_remaining.append((i, conflict_rec))
            elif i == 59:
                dest.write_bytes(b"escape")
                escape_orig = str(self.sd) + "/m/../escape.txt"
                escape_rec = record(dest, escape_orig)
                records[-1] = escape_rec
                selected.append((dest, escape_orig))
                expected_remaining.append((i, escape_rec))
            else:
                dest.write_bytes(b"keep")
                expected_remaining.append((i, rec))
        index.write_text("".join(records), encoding="utf-8")
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "calls.log"
        real = shutil.which("base64")
        wrapper = bindir / "base64"
        wrapper.write_text("#!/bin/sh\n"
                           f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                           f"exec {shlex.quote(real)} \"$@\"\n")
        wrapper.chmod(0o755)
        args = ["trashselected", "true"]
        for dest, orig in selected:
            args.append(b64(self.device_path(dest) + "\u001f" + self.device_path(Path(orig))))
        script = self.java(*args)
        script = self.sandbox(script)
        for dest, orig in selected:
            script = script.replace(b64(self.device_path(dest)), b64(str(dest)))
            script = script.replace(b64(self.device_path(Path(orig))), b64(str(orig)))
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=57|0", result.stdout)
        self.assertEqual(result.stdout.count("已恢复 "), 57)
        self.assertIn(f"跳过（回收站对象不存在）{self.sd / 'restore-57.txt'}", result.stderr)
        self.assertIn(f"跳过（原位置已有文件）{conflict_orig}", result.stdout)
        for dest, orig in expected_restored:
            self.assertFalse(dest.exists())
            self.assertTrue(orig.exists())
        self.assertEqual(conflict_orig.read_text(encoding="utf-8"), "existing")
        self.assertTrue((trash / "selr58").exists())
        self.assertTrue((trash / "selr59").exists())
        remaining = index.read_text(encoding="utf-8").splitlines()
        self.assertEqual(remaining, [rec.strip() for _, rec in expected_remaining])
        calls = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -d")), 1, calls)
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -w 0")), 1, calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 少于 32 条勾选恢复回退旧逐条循环，不调用外部 base64 -d。
        records = []
        pairs = []
        for i in range(40):
            dest = trash / f"small{i}"
            orig = self.sd / f"small-{i}.txt"
            dest.write_bytes(b"s")
            records.append(record(dest, orig))
            pairs.append((dest, orig))
        index.write_text("".join(records), encoding="utf-8")
        small_args = ["trashselected", "true"]
        for dest, orig in pairs[:20]:
            small_args.append(b64(self.device_path(dest) + "\u001f" + self.device_path(orig)))
        small_script = self.sandbox(self.java(*small_args))
        for dest, orig in pairs[:20]:
            small_script = small_script.replace(b64(self.device_path(dest)), b64(str(dest)))
            small_script = small_script.replace(b64(self.device_path(orig)), b64(str(orig)))
        log.write_text("")
        result2 = self.run_script(small_script, bindir)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertIn("STAT=20|0", result2.stdout)
        for dest, orig in pairs[:20]:
            self.assertFalse(dest.exists())
            self.assertTrue(orig.exists())
        calls2 = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls2 if l.startswith("base64 -d")), 0, calls2)
        self.assertEqual(index.read_text(encoding="utf-8"), "".join(records[20:]))
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round291_selected_prep_merges_marks_and_decode_single_index_pass(self):
        import shlex
        import shutil
        # 源码层：canon/补位改写由三个 awk 共用一份 Java 源；勾选消费路径改用合并预扫描。
        source = CLEANER.read_text()
        self.assertIn("private static String awkCanonFunction()", source)
        self.assertIn("private static String awkPadFix(String v)", source)
        self.assertIn("private static String consumeDecodeAwkScript()", source)
        self.assertNotIn("batchDecodeAwkScript()", source)
        self.assertNotIn("selectedPrepAwkScript()", source)
        self.assertEqual(source.count("if (s !~ /^[A-Za-z0-9+\\\\/=]+$/) return 0"), 1)
        consume = source.split("private static String trashConsumeCore(boolean restore, boolean delete)", 1)[1].split("\n    }", 1)[0]
        self.assertNotIn("print ((k in m)?1:0)", consume)
        self.assertIn("consumeDecodeAwkScript()", consume)

        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "calls.log"
        for tool in ("awk", "grep"):
            real = shutil.which(tool)
            wrapper = bindir / tool
            body = "#!/bin/sh\n"
            body += "printf '%s\\n' " + shlex.quote(tool) + " >> " + shlex.quote(str(log)) + "\n"
            if tool == "awk":
                body += "for a in \"$@\"; do case \"$a\" in *marksf=*) printf 'awk:prep\\n' >> " + shlex.quote(str(log)) + ";; *nextf=*) printf 'awk:second\\n' >> " + shlex.quote(str(log)) + ";; *'getline m < mf'*) printf 'awk:batchdecode\\n' >> " + shlex.quote(str(log)) + ";; esac; done\n"
            body += "exec " + shlex.quote(real) + " \"$@\"\n"
            wrapper.write_text(body)
            wrapper.chmod(0o755)

        def selected_script(restore, pairs, chosen):
            args = ["trashselected", "true" if restore else "false"]
            for dest, orig in chosen:
                args.append(b64(self.device_path(dest) + "\u001f" + self.device_path(orig)))
            script = self.sandbox(self.java(*args))
            for dest, orig in pairs:
                script = script.replace(b64(self.device_path(dest)), b64(str(dest)))
                script = script.replace(b64(self.device_path(orig)), b64(str(orig)))
            return script

        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"

        # 勾选恢复 40/60：只跑一次合并预扫描 + 第二遍合并 awk，不再跑 batchDecode。
        records, pairs = [], []
        for i in range(60):
            dest = trash / f"r291-{i}"
            dest.write_bytes(b"p-%d" % i)
            orig = self.sd / f"r291-{i}.txt"
            records.append(record(dest, orig))
            pairs.append((dest, orig))
        index.write_text("".join(records), encoding="utf-8")
        restore_script = selected_script(True, pairs, pairs[:40])
        for needle in ('-v marksf="$adgod_marks_file"', '-v outok=1', 'print n "|" bad'):
            self.assertIn(needle, restore_script)
        log.write_text("")
        result = self.run_script(restore_script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=40|0", result.stdout)
        for i, (dest, orig) in enumerate(pairs):
            self.assertEqual(dest.exists(), i >= 40, i)
            if i < 40:
                self.assertEqual(orig.read_bytes(), b"p-%d" % i)
        self.assertEqual(index.read_text(encoding="utf-8"), "".join(records[40:]))
        calls = log.read_text().splitlines()
        self.assertEqual(calls.count("awk:prep"), 1, calls)
        self.assertEqual(calls.count("awk:second"), 1, calls)
        self.assertNotIn("awk:batchdecode", calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 勾选删除 40/60：同样只跑合并预扫描 + 删除第二遍。
        records, pairs = [], []
        total = 0
        for i in range(60):
            dest = trash / f"d291-{i}"
            size = (i % 5) + 1
            dest.write_bytes(b"d" * size)
            orig = self.sd / f"d291-{i}.txt"
            records.append(record(dest, orig))
            pairs.append((dest, orig))
            if i < 40:
                total += size
        index.write_text("".join(records), encoding="utf-8")
        delete_script = selected_script(False, pairs, pairs[:40])
        log.write_text("")
        result2 = self.run_script(delete_script, bindir)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertIn(f"STAT=40|{total}", result2.stdout)
        for i, (dest, _orig) in enumerate(pairs):
            self.assertEqual(dest.exists(), i >= 40, i)
        self.assertEqual(index.read_text(encoding="utf-8"), "".join(records[40:]))
        calls2 = log.read_text().splitlines()
        self.assertEqual(calls2.count("awk:prep"), 1, calls2)
        self.assertEqual(calls2.count("awk:second"), 1, calls2)
        self.assertNotIn("awk:batchdecode", calls2)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 混入旧格式行：bad=1 保留完整 marks 并回退慢速逐条，慢循环不再逐行 grep 勾选文件。
        records, pairs = [], []
        for i in range(60):
            dest = trash / f"m291-{i}"
            dest.write_bytes(b"m")
            orig = self.sd / f"m291-{i}.txt"
            records.append(record(dest, orig))
            pairs.append((dest, orig))
        legacy = "legacy-291-row\n"
        index.write_text("".join(records) + legacy, encoding="utf-8")
        mixed_script = selected_script(True, pairs, pairs[:40])
        log.write_text("")
        result3 = self.run_script(mixed_script, bindir)
        self.assertEqual(result3.returncode, 0, result3.stderr)
        self.assertIn("STAT=40|0", result3.stdout)
        for i, (dest, orig) in enumerate(pairs):
            self.assertEqual(dest.exists(), i >= 40, i)
            if i < 40:
                self.assertTrue(orig.exists(), i)
        self.assertEqual(index.read_text(encoding="utf-8"), "".join(records[40:]) + legacy)
        calls3 = log.read_text().splitlines()
        self.assertEqual(calls3.count("awk:prep"), 1, calls3)
        self.assertEqual(calls3.count("awk:second"), 0, calls3)
        self.assertNotIn("awk:batchdecode", calls3)
        self.assertEqual(calls3.count("grep"), 0, calls3)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round293_path_guards_single_source_java_helpers(self):
        # 第 293 轮：核心库与三个 xargs worker 共用的路径守卫函数改为单一 Java 源。
        source = CLEANER.read_text()
        for helper in (
            "private static String pathPresentSh(String tail)",
            "private static String rootForPathSh(String tail)",
            "private static String pairSafeSh(String tail)",
            "private static String parentSafeSh()",
        ):
            self.assertIn(helper, source)
        self.assertEqual(source.count('"adgod_root_for_path() {\\n"'), 1)
        self.assertEqual(source.count('"adgod_pair_safe() {\\n"'), 1)
        self.assertEqual(source.count('"adgod_parent_safe() {\\n"'), 1)
        self.assertEqual(source.count('"adgod_path_present() { [ -e \\"$1\\" ] || [ -L \\"$1\\" ]; }"'), 1)
        core = source.split("private static String trashCoreFunctions(boolean move, boolean consume, boolean list)", 1)[1].split("\n    }", 1)[0]
        for call in ("pathPresentSh(\"\\n\")", "rootForPathSh(\"}\\n\")", "parentSafeSh()", "pairSafeSh(\"}\\n\")"):
            self.assertIn(call, core)
        delete_w = source.split("private static String deleteWorkerSh()", 1)[1].split("\n    }", 1)[0]
        self.assertIn('pathPresentSh("; ")', delete_w)
        self.assertIn('rootForPathSh("}\\n")', delete_w)
        self.assertIn('pairSafeSh("}\\n")', delete_w)
        restore_w = source.split("private static String restoreWorkerSh()", 1)[1].split("\n    }", 1)[0]
        self.assertIn('rootForPathSh("}\\n")', restore_w)
        self.assertIn('pairSafeSh("}\\n")', restore_w)
        self.assertIn("parentSafeSh()", restore_w)
        list_w = source.split("private static String trashListWorkerSh()", 1)[1].split("\n    }", 1)[0]
        self.assertIn('rootForPathSh("}; ")', list_w)
        self.assertIn('pairSafeSh("}; ")', list_w)
        self.assertNotIn("adgod_root_for_path() {", list_w)

        # 生成的脚本仍按入口携带所需守卫副本（core 1 份，worker 内再嵌 1 份）。
        restore = self.java("trashrestore")
        empty = self.java("trashempty")
        tl = self.java("trashlist")
        sel = self.java("trashselected", "true")
        self.assertEqual(restore.count("adgod_root_for_path() {"), 2)
        self.assertEqual(restore.count("adgod_pair_safe() {"), 2)
        self.assertEqual(restore.count("adgod_parent_safe() {"), 2)
        self.assertEqual(empty.count("adgod_root_for_path() {"), 2)
        self.assertEqual(empty.count("adgod_pair_safe() {"), 2)
        self.assertEqual(empty.count("adgod_parent_safe() {"), 1)
        self.assertEqual(tl.count("adgod_root_for_path() {"), 2)
        self.assertEqual(tl.count("adgod_pair_safe() {"), 2)
        self.assertEqual(tl.count("adgod_parent_safe() {"), 1)
        self.assertEqual(sel.count("adgod_root_for_path() {"), 2)
        self.assertEqual(sel.count("adgod_parent_safe() {"), 2)
        # worker 不需要换行结尾时保留 `}; ` 连接形式（列表 worker）。
        self.assertIn('    esac\n}; adgod_pair_safe() {\n', tl)
        self.assertIn('    adgod_root_for_path "$adgod_orig"\n}; adgod_st=$1;', tl)


    def test_round295_hash_shards_split_cand_once_and_read_own_shard(self):
        # 第 295 轮：dupscan 的 4 个 hash worker 不再各读整份 cand 并逐行 i%4 过滤，
        # 改为一次 awk 切成 cand.0..3 分片后各读自己的分片；分片归属与原 i%4 一致。
        report = self.java("script", "dupscan")
        scan = self.java("scanlist", "dupscan")
        # 第 320 轮：分组 awk 改为两遍读文件（先统计同大小数量），仍一次切成 4 个分片；
        # 第 378 轮：报告版改为管道流式单遍缓存后写出同样 4 个分片。
        group = 'awk -v d="$T" -F\'\\t\' \'BEGIN{for(k=0;k<4;k++) printf "" > (d "/cand." k); f=ARGV[1];'
        report_group = 'adgod_cand_awk() { awk -v d="$T" \'BEGIN{for(k=0;k<4;k++) printf "" > (d "/cand." k); n=0}'
        self.assertIn(group, scan)
        self.assertEqual(scan.count(group), 1, scan)
        self.assertIn(report_group, report)
        self.assertEqual(report.count(report_group), 1, report)
        self.assertIn('{ if(cnt[$1] > 1){ cn++; print > (d "/cand." (cn%4)) } }', scan)
        self.assertIn('if(cnt[a[1]] > 1){ cn++; print lines[i] > (d "/cand." (cn%4)) }', report)
        for script in (report, scan):
            self.assertIn("done < \"$T/cand.$k\"; exec 6>&-; exit 0 )", script)
            self.assertIn('exec 6>> "$T/hashed.$k" || exit 1;', script)
            self.assertNotIn('i=$((i+1)); [ $((i%4)) -eq "$k" ] || continue;', script)
            self.assertNotIn('done < "$T/cand";', script)
            self.assertNotIn('{print > (d "/cand." (NR%4))}', script)
        # 空候选时不启动 4 个 hash worker，直接建好 4 个空 hashed 分片。
        self.assertIn('if [ ! -s "$T/cand.0" ] && [ ! -s "$T/cand.1" ] && [ ! -s "$T/cand.2" ] && [ ! -s "$T/cand.3" ]; then for k in 0 1 2 3; do : > "$T/hashed.$k"', report)

    def test_round296_hash_shards_sort_four_shards_directly_without_hashed_concat(self):
        # 第 296 轮去 cat 中转；第 334 轮进一步去掉外部 sort 与 hsorted，4 份 hashed 分片直读。
        report = self.java("script", "dupscan")
        scan = self.java("scanlist", "dupscan")
        for script in (report, scan):
            self.assertNotIn('sort "$T/hashed', script)
            self.assertNotIn('$T/hsorted', script)
            self.assertNotIn('cat "$T/hashed.$k" >> "$T/hashed"', script)
            self.assertNotIn('$T/hashed"', script)
            self.assertNotIn(': > "$T/hashed"', script)
            # worker 输出分片仍经 FD 6，分片文件直接作为最终 awk 输入。
            self.assertIn('exec 6>> "$T/hashed.$k" || exit 1;', script)
            self.assertIn('dir "/hashed." k', script)

    def test_round297_android_data_deadline_checked_per_batch_and_every_64_dirs(self):
        # 第 297 轮：Android/data 缓存枚举循环不再每个目录取一次 date。
        #  - androidDataCacheBatches：预算检查移到每 16 目录一批的 find 前与最后一批 find 前；
        #  - thumbClean：每 64 个应用目录检查一次，find 前再查一次。
        batch_check = ('if [ "$#" -ge 16 ]; then if [ "$(date +%s)" -ge "$ADGOD_DEADLINE" ]; '
                       'then adgod_expired=1; adgod_as=1; break; fi; adgod_timeout 10 find')
        scan_batch_check = batch_check.replace('"$(date +%s)"', '"$adgod_an"')
        old_per_dir = ('|| continue; if [ "$(date +%s)" -ge "$ADGOD_DEADLINE" ]; '
                       'then adgod_expired=1; adgod_as=1; break; fi; set --')
        for task in ("scan", "empty", "logfiles"):
            script = self.java("script", task)
            # 第 344 轮：logfiles 也复用 adgod_deadline_now/adgod_an；第 361 轮：empty 空目录阶段同样复用。
            reused = task in ("scan", "logfiles", "empty")
            self.assertIn(scan_batch_check if reused else batch_check, script, task)
            self.assertNotIn(old_per_dir, script, task)
            final_check = ('if [ "$(date +%s)" -ge "$ADGOD_DEADLINE" ]; then adgod_expired=1; else adgod_timeout 10 find')
            if reused:
                final_check = final_check.replace('"$(date +%s)"', '"$adgod_an"')
            self.assertIn(final_check, script, task)
        # 每 16 目录一批：循环体内只在批次边界前查时间，收集目录的 `set --` 后紧跟批次判断。
        scan = self.java("script", "scan")
        self.assertIn('set -- "$@" "$adgod_ac"; if [ "$#" -ge 16 ]; then if [ "$adgod_an" -ge "$ADGOD_DEADLINE" ]; then '
                      'adgod_expired=1; adgod_as=1; break; fi; adgod_timeout 10 find', scan)
        self.assertIn('adgod_scan_flush; adgod_an=$(date +%s); set --; fi;', scan)
        empty = self.java("script", "empty")
        self.assertIn("adgod_deadline_now=$(date +%s); ADGOD_DEADLINE=${ADGOD_DEADLINE:-$((adgod_deadline_now+70))}", empty)
        self.assertIn('adgod_an=$adgod_deadline_now;', empty)
        self.assertIn('adgod_an=$(date +%s); set --; fi;', empty)
        logfiles = self.java("script", "logfiles")
        self.assertIn("adgod_deadline_now=$(date +%s); ADGOD_DEADLINE=${ADGOD_DEADLINE:-$((adgod_deadline_now+180))}", logfiles)
        self.assertIn('adgod_an=$adgod_deadline_now;', logfiles)
        self.assertIn('adgod_scan_flush; adgod_an=$(date +%s); set --; fi;', logfiles)
        self.assertIn('if [ "$adgod_an" -ge "$ADGOD_DEADLINE" ]; then adgod_expired=1; else adgod_timeout 10 find', logfiles)
        self.assertEqual(scan.count('if [ "$adgod_as" != 1 ] && [ "$#" -gt 0 ]; then if [ "$adgod_an" -ge "$ADGOD_DEADLINE" ]; '
                                  'then adgod_expired=1; else adgod_timeout 10 find'), 1, scan)
        self.assertNotIn('continue; if [ "$(date +%s)"', scan)
        thumb = self.java("script", "thumbclean")
        self.assertIn('adgod_img_n=$((adgod_img_n+1)); if [ $((adgod_img_n % 64)) -eq 0 ]; then ', thumb)
        self.assertNotIn('|| continue; if [ "$(date +%s)" -ge "$ADGOD_DEADLINE" ]; then adgod_expired=1; adgod_img_stop=1; break; fi; ', thumb)
        self.assertIn('adgod_img_now=${adgod_deadline_now:-$(date +%s)}; ', thumb)
        self.assertIn('if [ "$adgod_img_first" = 1 ]; then adgod_img_first=0; else adgod_img_now=$(date +%s); fi; if [ "$adgod_img_now" -ge "$ADGOD_DEADLINE" ]; then adgod_expired=1; adgod_img_stop=1; break; fi; fi; ', thumb)
        self.assertIn('if [ "$adgod_img_stop" != 1 ] && [ "$#" -gt 0 ]; then if [ "$adgod_img_first" = 1 ]; then adgod_img_first=0; else adgod_img_now=$(date +%s); fi; if [ "$adgod_img_now" -ge "$ADGOD_DEADLINE" ]; then adgod_expired=1; else adgod_timeout 15 find', thumb)
        # 动态：预算已用完时 scan 不跑任何 find，直接返回部分结果提示。
        result = self.run_script(self.sandbox("ADGOD_DEADLINE=1; export ADGOD_DEADLINE; " + scan))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", result.stdout)
        self.assertIn("STAT=0|0", result.stdout)

    def test_round299_dupscan_hash_worker_and_candidate_group_single_source(self):
        # 第 299 轮：dupscan 报告版与勾选版共用 dupHashEmitSh / dupCandidateGroupSh，
        # 哈希校验与候选分组只在 Java 源里存在一份；生成脚本文本与旧版等价。
        src = CLEANER.read_text(encoding="utf-8")
        self.assertEqual(src.count("sha256sum <"), 1, src.count("sha256sum <"))
        # 第 308 轮：dupHashEmitSh 只被哈希 worker 模板的逐文件回退段调用一次（2 = 1 定义 + 1 调用）。
        self.assertEqual(src.count("dupHashEmitSh("), 2, src.count("dupHashEmitSh("))
        # 第 378 轮：报告版改用管道流式分组 awk，dupCandidateGroupSh 仅剩定义与勾选版调用。
        self.assertEqual(src.count("dupCandidateGroupSh("), 2, src.count("dupCandidateGroupSh("))
        self.assertEqual(src.count("dupCandidateStreamAwk()"), 2, src.count("dupCandidateStreamAwk()"))
        self.assertEqual(src.count("dupCandidateAwk()"), 2, src.count("dupCandidateAwk()"))
        report = self.java("script", "dupscan")
        scan = self.java("scanlist", "dupscan")
        for script, third in ((report, "$f"), (scan, "$e")):
            self.assertIn("h=$(sha256sum < \"$f\" 2>/dev/null) || { [ -f \"$f\" ] && [ -r \"$f\" ] && exit 1; continue; }; ", script)
            self.assertIn("h=${h%% *}; [ \"${#h}\" -eq 64 ] || continue; ", script)
            self.assertIn("printf \"%s\\t%s\\t%s\\n\" \"$h\" \"$sz\" \"" + third + "\" >&6 || exit 1; ", script)
        # 第 320 轮：候选分组自行统计同大小；第 378 轮报告版直接流式，无 $T/sized 临时文件。
        self.assertNotIn("$T/sized", report)
        self.assertIn('"$T/sized" || exit 1; ', scan)
        self.assertNotIn("sort -n \"$T/sized\"", report)
        self.assertNotIn("sort -n \"$T/sized.raw\"", scan)
        self.assertNotIn("while((getline line < f) > 0)", report)
        self.assertIn("lines[++n]=$0", report)
        self.assertIn("while((getline line < f) > 0)", scan)

    def test_round300_cachetop_and_corpse_du_batch_bodies_single_source(self):
        # 第 300 轮：勾选候选的 du 批处理骨架（一次 du -sk 批、行数对齐判定、回退循环、
        # 临时文件收尾）在 Java 源里只保留一份 duBatchBodySh，cachetop/corpse 只提供每行处理段。
        src = CLEANER.read_text(encoding="utf-8")
        self.assertEqual(src.count("duBatchBodySh("), 3, src.count("duBatchBodySh("))
        self.assertEqual(src.count("adgod_tmp/du.$$"), 1, src.count("adgod_tmp/du.$$"))
        top = self.java("scanlist", "cachetop")
        corpse = self.java("scanlist", "corpse")
        skeleton = ('adgod_tmp=$1; shift; adgod_n=$#; adgod_dup="$adgod_tmp/du.$$"; adgod_ok=0; '
                    'adgod_b64_batch_open "$adgod_tmp" "$@"; '
                    'if [ "$adgod_n" -gt 0 ]; then du -sk "$@" > "$adgod_dup" 2>/dev/null; ')
        for script, per_line in (
                (top, '[ "$sz" -gt 1024 ] || continue; adgod_path_b64 "$f" || exit 1; e=$ADGOD_B64_RESULT; [ -n "$e" ] || exit 1; '
                        'printf \'%s\\t%s\\n\' "$((sz*1024))" "$e"; '),
                (corpse, 'sz=$((sz*1024)); adgod_emit_item "$sz" "$f" || exit 1; ')):
            self.assertEqual(script.count('adgod_dup="$adgod_tmp/du.$$"'), 1, script[-400:])
            self.assertIn(skeleton, script)
            # worker 体经 q() 单引号转义后内嵌在 sh -c 参数里。
            self.assertIn(per_line.replace("'", "'\\''"), script)
            self.assertIn("adgod_b64_batch_close; rm -f \"$adgod_dup\" 2>/dev/null; ", script)

    def test_round301_storage_rank_single_awk_and_shared_escape_fn(self):
        # 第 301 轮：storage TOP30 的条形/转义/标签输出合并为一次 awk（原每条一个 awk 进程），
        # 路径解码仍走无 fork 的 Shell 实现写入 $T/p.<行号>；失败列表与排名共用同一 awk 转义体。
        src = CLEANER.read_text(encoding="utf-8")
        self.assertEqual(src.count("storageAwkEscapeFn()"), 3, src.count("storageAwkEscapeFn()"))
        script = self.java("script", "storage")
        # 两份自包含 awk 程序（第 313 轮起失败列表也批处理为一次 awk + 排名）各带一份函数定义与一处调用。
        self.assertEqual(script.count("adgod_esc("), 4, script.count("adgod_esc("))
        self.assertIn("function adgod_esc(s,  i,c,e)", script)
        # 失败列表与排名各自只跑一次 awk，共用转义体；均带 dir=$T 读取每项路径文件。
        self.assertIn('f=dir "/failp." FNR', script)
        self.assertEqual(script.count('LC_ALL=C awk -v dir="$T"'), 2, script)
        self.assertNotIn("awk -v size=", script)
        self.assertNotIn('> "$T/fmt"', script)
        self.assertNotIn('> "$T/shown"', script)
        self.assertNotIn("adgod_read_var", script)
        self.assertIn('adgod_b64_dec "$adgod_encoded" "$T/p.$adgod_i" 1', script)
        self.assertIn('if ! LC_ALL=C awk -v dir="$T"', script)
        self.assertIn('printf "%.1f MB %s [%s] %s\\n", $1/1048576, bar, $3, adgod_esc(path)', script)
        # 标签/符号链接标注在主循环算好写入 sizes 第三列。
        self.assertIn('printf \'%s\\t%s\\t%s\\n\' "$sz" "$ADGOD_STORAGE_ENC" "$adgod_tag" >&6; then', script)
        self.assertIn('[ ! -L "$d" ] || adgod_tag=\'符号链接自身（未跟随目标）\'', script)

    def test_round301_storage_rank_output_matches_expected(self):
        for name, size in (("Alpha", 10), ("Beta", 30), ("Gamma", 20)):
            d = self.sd / name
            d.mkdir()
            (d / "f.bin").write_bytes(b"x" * size)
        weird = self.sd / "A\nB\tC"
        weird.mkdir()
        (weird / "f.bin").write_bytes(b"y" * 25)
        result = self.run_script(self.sandbox(self.java("script", "storage")))
        self.assertEqual(result.returncode, 0, result.stderr)
        ranked = [l for l in result.stdout.splitlines() if " MB " in l]
        self.assertEqual(len(ranked), 4, result.stdout)
        self.assertIn(str(self.sd / "Beta"), ranked[0])
        self.assertTrue(any("A\\nB\\tC" in l for l in ranked), ranked)
        self.assertIn("归属未知", ranked[0])
        self.assertIn("STAT=0|0", result.stdout)

    def test_round302_budget_notice_rm_stat_head_and_trash_move_single_source(self):
        # 第 302 轮（纯 Java 源去重，生成脚本文本与第 301 轮逐字节一致）：
        #  - 时间预算耗尽提示文案只存于 budgetNoticeSh（第 355 轮 bigfiles/oldfile 共用
        #    collectSizesAnalyze 后为 20 处调用）；
        #  - adgod_rm_list 估计/删除两个 body 共用 rmBatchStatHeadSh 的批量 stat 前奏；
        #  - adgod_trash_move_locked / _b64 共用 trashMoveLockedSh 模板。
        src = CLEANER.read_text(encoding="utf-8")
        self.assertEqual(src.count("已达单次时间预算，已返回部分结果，剩余项目下次继续"), 1)
        self.assertEqual(src.count("budgetNoticeSh("), 20, src.count("budgetNoticeSh("))
        self.assertEqual(src.count("rmBatchStatHeadSh("), 3, src.count("rmBatchStatHeadSh("))
        self.assertEqual(src.count("adgod_sn=0; while IFS= read -r adgod_ln"), 1)
        self.assertEqual(src.count("trashMoveLockedSh("), 3, src.count("trashMoveLockedSh("))
        self.assertNotIn('"adgod_trash_move_locked() {\\n"', src)
        self.assertNotIn('"adgod_trash_move_locked_b64() {\\n"', src)
        self.assertEqual(src.count('adgod_path_present \\"$adgod_src\\" && ! adgod_path_present \\"$adgod_target\\"'), 1)
        # 生成脚本里的两个移动函数、批量 stat 前奏与提示仍按名称/内容存在。
        self.write_cfg("config.md", "回收站=1\n")
        trash = self.java("script", "trash1")
        for fn in ("adgod_trash_move_locked() {", "adgod_trash_move_locked_b64() {"):
            self.assertEqual(trash.count(fn), 1, fn)
        self.assertIn("if [ -e \"$T/stop\" ]; then echo '已达单次时间预算，已返回部分结果，剩余项目下次继续'; fi; ", trash)
        # 批量 stat 前奏在删除模式的 adgod_rm_list body（回收站=0）里。
        self.write_cfg("config.md", "回收站=0\n")
        scan = self.java("script", "scan")
        self.assertEqual(scan.count("stat -c %s -- \"$@\" > \"$adgod_sf\" 2>/dev/null; "), 1, scan)
        self.assertIn("adgod_pf=\"$ADGOD_RM_TMP/rm.$$\"; adgod_mf=\"$ADGOD_RM_TMP/meta.$$\"; adgod_n=$#; adgod_bok=0; adgod_idx=0; stat -c %s", scan)

    def test_round303_du_size_workers_single_template(self):
        # 第 303 轮（纯 Java 源去重，生成脚本文本与第 302 轮逐字节一致）：
        # purgeSizeWorker / corpseSizeWorker 共用 duSizeWorkerSh，只传 du 命令、变量名与失败口径。
        src = CLEANER.read_text(encoding="utf-8")
        self.assertEqual(src.count("duSizeWorkerSh("), 3, src.count("duSizeWorkerSh("))
        self.assertEqual(src.count(r'for adgod_dd in \"$@\"; do adgod_u=$('), 2)
        self.assertIn('duSizeWorkerSh("du -sb", "adgod_sz", false)', src)
        self.assertIn('duSizeWorkerSh("timeout 10 du -sk", "adgod_kb", true)', src)
        # 生成脚本里的回退 worker 仍保留各自的无效值处理。
        corpse = self.java("script", "corpse")
        snippet = "adgod_kb=${adgod_u%%[!0-9]*}; case \"$adgod_kb\" in ''|*[!0-9]*) printf '%s\\n' '?';;"
        # worker 体经 q() 单引号转义后内嵌在 sh -c 参数里。
        self.assertIn(snippet.replace("'", "'\\''"), corpse)

    def test_round304_storage_path_encoding_single_batch(self):
        # 第 304 轮：storageScan 已测量项目路径由逐条 base64 改为整批一次 `base64 -w 4`
        #（按 3 字节补位写 $T/enc.in，纯 Shell 按组数还原 + 共用 pad 函数），
        # 逐条 adgod_storage_enc 仅保留为 -w 不支持 / 非字节长度时的回退分支。
        src = CLEANER.read_text(encoding="utf-8")
        # 路径补位用 NUL 字节（零位天然规范）；补位表已在第 305 轮整体删除。
        self.assertNotIn("base64PadFunction", src)
        script = self.java("script", "storage")
        self.assertEqual(script.count("base64 -w 4 < \"$T/enc.in\" > \"$T/enc.raw\""), 1)
        self.assertIn("adgod_enc_batch=0; adgod_enc_groups=0", script)
        self.assertIn("exec 8>> \"$T/enc.in\"", script)
        self.assertIn("case \"$adgod_tpad\" in 1) adgod_tnul='\\000';; 2) adgod_tnul='\\000\\000';;", script)
        self.assertIn('printf "%s$adgod_tnul" "$d" >&8', script)
        self.assertIn('case "$adgod_rrem" in 1) adgod_rb="${adgod_rb%??}==";; 2) adgod_rb="${adgod_rb%?}=";; esac', script)
        # 批量分支写入组数与余数，逐条回退分支仍保留。
        self.assertIn('printf \'%s\\t%s\\t%s\\t%s\\n\' "$sz" "$adgod_trem" "$adgod_tg" "$adgod_tag"', script)
        self.assertIn('adgod_storage_enc "$T/dpath" "$T/enc"', script)
        self.assertIn("路径编码失败：扫描未完成", script)

    def test_round305_batch_base64_nul_padding_single_source(self):
        # 第 305 轮：全部批量 Base64 编码（回收站移动、勾选 worker/批量 open、勾选回收站删除）
        # 补位由空格改为 NUL 字节（零位使末组高 6 位天然规范）；pad 查表函数整体删除，
        # 还原统一改为按余数去掉末 1/2 字符补 = / ==。
        src = CLEANER.read_text(encoding="utf-8")
        for gone in ("base64PadFunction", "adgod_b64_pad1", "adgod_b64_pad2", "ADGOD_B64_PAD"):
            self.assertNotIn(gone, src)
        self.write_cfg("config.md", "回收站=1\nSQLite额外优化=0\n")
        scripts = [
            self.java("script", "trash1"),
            self.java("scanlist", "apkclean"),
            self.java("scanlist", "cachetop"),
            self.java("scanlist", "corpse"),
            self.java("delete", "apkclean", b64("/storage/emulated/0/Download/x.apk")),
        ]
        for script in scripts:
            unfolded = script.replace("'\\''", "'")
            for gone in ("adgod_b64_pad1", "adgod_b64_pad2", "ADGOD_B64_PAD", "%s%*s"):
                self.assertNotIn(gone, unfolded)
            self.assertNotIn("adgod_b64_pad", unfolded)
        # NUL 补位与后缀还原四处单一写法均在生成脚本中出现。
        trash1 = scripts[0].replace("'\\''", "'")
        self.assertIn('printf "%s$adgod_tbnu" "$adgod_tbd" >&7 2>/dev/null', trash1)
        self.assertIn('adgod_tbout="${adgod_tbe%??}=="', trash1)
        self.assertIn('adgod_tbout="${adgod_tbe%?}="', trash1)
        sc = scripts[1].replace("'\\''", "'")
        self.assertIn('printf "%s$adgod_rnul" "$adgod_rp" >&6 2>/dev/null', sc)
        self.assertIn('adgod_pre_enc="${adgod_eb%??}=="', sc)
        self.assertIn('printf "%s$adgod_bnul" "$adgod_bp" >&7 2>/dev/null', scripts[2].replace("'\\''", "'"))
        dl = scripts[4].replace("'\\''", "'")
        self.assertIn('printf "%s$adgod_tbnu" "$adgod_tbd" >&6 2>/dev/null', dl)
        self.assertIn('adgod_db64="${adgod_de%??}=="', dl)
        self.write_cfg("config.md", "回收站=0\nSQLite额外优化=0\n")

    def test_round307_trash_v2_awk_fragments_single_source(self):
        # 第 307 轮（纯 Java 源去重，136 份导出脚本与第 306 轮逐字节一致）：
        # 列表预扫描与消费预扫描共用 V2 行结构判定 / 规范字段判定 / d,o 成对补位 / 解码流前缀。
        src = CLEANER.read_text(encoding="utf-8")
        self.assertEqual(src.count("awkV2LineBadCond("), 4, src.count("awkV2LineBadCond("))
        self.assertEqual(src.count("awkV2CanonBadCond("), 4, src.count("awkV2CanonBadCond("))
        self.assertEqual(src.count("awkPadFixPair("), 3, src.count("awkPadFixPair("))
        self.assertEqual(src.count("awkV2EmitB64("), 4, src.count("awkV2EmitB64("))
        self.assertEqual(src.count('NF != 3 || $1 != \\"ADGOD_TRASH_V2\\"'), 1)
        self.assertEqual(src.count("!canon(d) || !canon(o)"), 1)
        self.assertEqual(src.count('printf \\"%sAAAA%sAAAA\\", d, o > '), 1)
        trashlist = self.java("trashlist")
        self.assertEqual(trashlist.count('NF != 3 || $1 != "ADGOD_TRASH_V2"'), 1)
        self.assertEqual(trashlist.count('printf "%sAAAA%sAAAA", d, o > b64'), 1)
        restore = self.java("trashrestore")
        self.assertEqual(restore.count('NF != 3 || $1 != "ADGOD_TRASH_V2"'), 2)
        self.assertEqual(restore.count('printf "%sAAAA%sAAAA", d, o > '), 2)
        self.assertIn('if (!canon(d) || !canon(o)) { bad=1; exit 1 }', restore)


if __name__ == "__main__":
    unittest.main(verbosity=2)
