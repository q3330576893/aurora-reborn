#!/usr/bin/env python3
"""Round 6 (theme F) size/startup regressions.

Checks the startup path moved off the main thread (config release, log load/write,
root check deferral, icon data warm-up, window background), compiles/runs the real
RootEnv.java to verify ensureAllAsync/awaitEnsure behavior, and statically checks
the dependency trims and the material3-free LiquidDock text/icon replacement.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_common import APP_SRC, REPO, extract_fun_body  # noqa: E402

MAIN = APP_SRC / "MainActivity.kt"
ROOT_ENV = APP_SRC / "RootEnv.java"
LIQUID_DOCK = REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/LiquidDock.kt"
LIQUID_BUILD = REPO / "liquid-dock/build.gradle.kts"
APP_BUILD = REPO / "app/build.gradle.kts"
CATALOG = REPO / "gradle/libs.versions.toml"

ROOT_ENV_STUBS = {
    "android/content/Context.java": """package android.content;
import android.content.res.AssetManager;
public class Context {
  private final java.io.File filesDir;
  private final AssetManager assets;
  public Context(java.io.File filesDir, AssetManager assets) {
    this.filesDir = filesDir;
    this.assets = assets;
  }
  public java.io.File getFilesDir() { return filesDir; }
  public AssetManager getAssets() { return assets; }
}
""",
    "android/content/res/AssetManager.java": """package android.content.res;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
public class AssetManager {
  private final long delayMs;
  public AssetManager(long delayMs) { this.delayMs = delayMs; }
  public InputStream open(String name) throws IOException {
    if (delayMs > 0) {
      try { Thread.sleep(delayMs); }
      catch (InterruptedException e) {
        Thread.currentThread().interrupt();
        throw new IOException("interrupted", e);
      }
    }
    return new ByteArrayInputStream(("content:" + name).getBytes(StandardCharsets.UTF_8));
  }
}
""",
}

HARNESS = """package com.adgod.app;

import android.content.Context;
import android.content.res.AssetManager;

public class StartupHarness {
  public static void main(String[] args) throws Exception {
    long delayMs = Long.parseLong(args[0]);
    java.io.File filesDir = new java.io.File(args[1]);
    Context ctx = new Context(filesDir, new AssetManager(delayMs));

    long t0 = System.nanoTime();
    RootEnv.ensureAllAsync(ctx);
    long submitMs = (System.nanoTime() - t0) / 1_000_000L;

    String cfg = RootEnv.readForTask(ctx, "config.md");
    long readMs = (System.nanoTime() - t0) / 1_000_000L;

    java.io.File admin = new java.io.File(filesDir, "admin");
    java.io.File[] files = admin.listFiles();
    int fileCount = files == null ? 0 : files.length;

    long t1 = System.nanoTime();
    RootEnv.ensureAllAsync(ctx);
    long secondMs = (System.nanoTime() - t1) / 1_000_000L;

    System.out.println("submit_ms=" + submitMs);
    System.out.println("read_ms=" + readMs);
    System.out.println("second_ms=" + secondMs);
    System.out.println("files=" + fileCount);
    System.out.println("cfg=" + cfg);
  }
}
"""


class SizeStartupTest(unittest.TestCase):
    def test_startup_work_off_main_thread(self):
        main = MAIN.read_text()

        on_create = extract_fun_body(main, "onCreate", marker="override fun ")
        self.assertIn("window.setBackgroundDrawable(ColorDrawable(BgTop.toArgb()))", on_create)
        self.assertLess(
            on_create.index("window.setBackgroundDrawable(ColorDrawable(BgTop.toArgb()))"),
            on_create.index("mochiEnableEdgeToEdge()"),
        )
        self.assertLess(
            on_create.index("mochiEnableEdgeToEdge()"),
            on_create.index("super.onCreate(savedInstanceState)"),
        )
        self.assertIn("RootEnv.ensureAllAsync(applicationContext)", on_create)
        self.assertNotIn("RootEnv.ensureAll(this)", on_create)
        self.assertIn('MochiIonicons.exists(applicationContext, "trash")', on_create)
        self.assertIn("catch (_: Throwable)", on_create)
        self.assertIn('"adgod-icon-warmup"', on_create)
        self.assertNotIn("MochiIonicons.preload", main)
        self.assertIn("import ui.feice.mochi.icons.MochiIonicons", main)

        init = extract_fun_body(main, "init")
        self.assertIn("initStartupLog()", init)
        self.assertNotIn("loadRecentLogLines()", init)
        self.assertNotIn("checkRoot()", init)
        self.assertNotIn("log(\"adgod 3.4.9 就绪", init)
        # Stats reset reads/writes config.md off the main thread too.
        self.assertNotIn("RootEnv.read", init)
        self.assertNotIn("RootEnv.write", init)
        self.assertNotIn("统计清零", init)
        # SharedPreferences (XML + disk) must not be touched on the main thread either.
        self.assertNotIn("prefs.", init)
        self.assertNotIn("frameMetricsRecorder.setEnabled", init)

        self.assertNotIn('RootEnv.read(activity, "config.md")', init)
        self.assertIn("resetStatsIfRequested()", init)
        stats_reset = extract_fun_body(main, "resetStatsIfRequested", marker="private fun ")
        self.assertIn("Thread({", stats_reset)
        self.assertIn('RootEnv.read(activity, "config.md")', stats_reset)
        self.assertIn("activity.runOnUiThread", stats_reset)
        self.assertIn('}, "adgod-stats-reset").apply { isDaemon = true }.start()', stats_reset)
        self.assertIn("catch (_: Throwable)", stats_reset)

        startup_log = extract_fun_body(main, "initStartupLog")
        self.assertIn("Thread({", startup_log)
        self.assertIn("val statsRevisionAtStart = statsRevision.get()", startup_log)
        self.assertLess(
            startup_log.index("prefs.getLong(\"total_items\", 0).coerceAtLeast(0L)"),
            startup_log.index("activity.runOnUiThread {"),
        )
        self.assertIn("activity.runOnUiThread {", startup_log)
        self.assertIn("if (statsRevision.get() == statsRevisionAtStart) {", startup_log)
        self.assertIn("Cleaner.saturatingAdd(storedItems, totalItems)", startup_log)
        self.assertIn("if (!performanceSettingTouched) {", startup_log)
        self.assertIn("performanceSettingTouched = true", main)
        self.assertLess(
            startup_log.index("activity.runOnUiThread {"),
            startup_log.index("resetStartupStatsIfRequested(statsRevisionAtStart)"),
        )
        self.assertIn("resetStartupStatsIfRequested(statsRevisionAtStart)", startup_log)
        self.assertLess(
            startup_log.index("resetStartupStatsIfRequested(statsRevisionAtStart)"),
            startup_log.index("val recent = loadRecentLogLines()"),
        )
        stats_reset = extract_fun_body(main, "resetStartupStatsIfRequested")
        self.assertIn('RootEnv.read(activity, "config.md")', stats_reset)
        self.assertIn('if ("1" != valueOf(cfg, "统计清零")) return', stats_reset)
        self.assertIn("if (statsRevision.get() == revision)", stats_reset)
        self.assertIn("if (updated != cfg) RootEnv.write(activity, \"config.md\", updated)", stats_reset)
        self.assertIn("statsRevision.incrementAndGet()", main)
        self.assertIn("val recent = loadRecentLogLines()", startup_log)
        self.assertIn("if (generation == logGeneration) logLines = recent", startup_log)
        self.assertIn('log("adgod 3.4.9 就绪 · 28 项任务 · 全部本地执行")', startup_log)
        self.assertIn("isDaemon = true", startup_log)
        self.assertIn("catch (_: Throwable)", startup_log)

        ready = extract_fun_body(main, "onUiReady")
        self.assertIn("checkRoot()", ready)
        app = extract_fun_body(main, "AdgodApp")
        self.assertIn("LaunchedEffect(Unit) { state.onUiReady() }", app)

        env = ROOT_ENV.read_text()
        self.assertIn("public static void ensureAllAsync(Context c)", env)
        self.assertIn("private static void awaitEnsure(long timeoutMs)", env)
        read_task = extract_fun_body(env, "readForTask", marker="static String ")
        self.assertIn("awaitEnsure(5000L)", read_task)

    def test_rootenv_async_release_and_wait(self):
        with tempfile.TemporaryDirectory(prefix="adgod-startup-java-") as tmp:
            root = Path(tmp)
            sources = []
            for rel, content in ROOT_ENV_STUBS.items():
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
                sources.append(str(path))
            harness = root / "com/adgod/app/StartupHarness.java"
            harness.parent.mkdir(parents=True, exist_ok=True)
            harness.write_text(HARNESS)
            classes = root / "classes"
            classes.mkdir()
            compile_result = subprocess.run(
                ["javac", "--release", "17", "-d", str(classes)]
                + sources + [str(ROOT_ENV), str(harness)],
                capture_output=True, text=True,
            )
            self.assertEqual(compile_result.returncode, 0, compile_result.stderr)

            files_dir = root / "files"
            files_dir.mkdir()
            run = subprocess.run(
                ["java", "-cp", str(classes), "com.adgod.app.StartupHarness",
                 "60", str(files_dir)],
                check=True, capture_output=True, text=True, timeout=30,
            )
            values = dict(line.split("=", 1) for line in run.stdout.splitlines() if "=" in line)
            self.assertLess(int(values["submit_ms"]), 250, run.stdout)
            self.assertGreaterEqual(int(values["read_ms"]), 300, run.stdout)
            self.assertEqual(values["cfg"], "content:admin/config.md")
            self.assertEqual(int(values["files"]), 7)
            self.assertLess(int(values["second_ms"]), 100, run.stdout)

    def test_dependency_trim_and_material3_free_dock(self):
        app_build = APP_BUILD.read_text()
        dock_build = LIQUID_BUILD.read_text()
        catalog = CATALOG.read_text()
        self.assertNotIn("mochi.ios", app_build)
        self.assertNotIn("mochi-ios", catalog)
        self.assertIn("libs.mochi.icons", app_build)
        self.assertIn("libs.mochi", app_build)
        self.assertNotIn("compose.material3", dock_build)
        self.assertNotIn("compose-material3", catalog)

        dock = LIQUID_DOCK.read_text()
        self.assertNotIn("androidx.compose.material3", dock)
        self.assertIn("import androidx.compose.foundation.Image", dock)
        self.assertIn("import androidx.compose.foundation.text.BasicText", dock)
        self.assertIn("import androidx.compose.ui.graphics.ColorFilter", dock)
        self.assertIn("import androidx.compose.ui.graphics.vector.rememberVectorPainter", dock)
        self.assertIn("import androidx.compose.ui.semantics.role", dock)
        self.assertEqual(dock.count("BasicText("), 2)
        self.assertIn("style = labelStyle", dock)
        self.assertIn("style = badgeStyle", dock)
        self.assertIn("painter = rememberVectorPainter(icon)", dock)
        self.assertIn("colorFilter = if (foreground == Color.Unspecified) null", dock)
        self.assertIn("else ColorFilter.tint(foreground)", dock)
        self.assertIn("contentDescription = label", dock)
        self.assertIn("role = Role.Image", dock)

        for path in list((REPO / "app/src").rglob("*.kt")) + list((REPO / "liquid-dock/src").rglob("*.kt")):
            self.assertNotIn("androidx.compose.material3", path.read_text(), str(path))


if __name__ == "__main__":
    unittest.main(verbosity=2)
