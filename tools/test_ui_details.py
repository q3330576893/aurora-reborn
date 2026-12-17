#!/usr/bin/env python3
"""Round 4 (theme D) UI detail/state-restoration regressions.

Kotlin UI code has no host compiler here, so this suite combines:
- static wiring checks against the real MainActivity.kt / LiquidDock / LiquidButton,
- numeric checks for the FAB drag-scale saturation formula,
- compiling and running the real RuleDoc.java (no Android dependencies),
- XML/source checks for manifest configuration handling and notification IDs.
"""

from __future__ import annotations

import math
import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MAIN = REPO / "app/src/com/adgod/app/MainActivity.kt"
CLEANER = REPO / "app/src/com/adgod/app/Cleaner.java"
RULEDOC = REPO / "app/src/com/adgod/app/RuleDoc.java"
NOTIFIER = REPO / "app/src/com/adgod/app/Notifier.java"
MANIFEST = REPO / "app/AndroidManifest.xml"
LIQUID_DOCK = REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/LiquidDock.kt"
LIQUID_BUTTON = REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/LiquidButton.kt"
FRAME_METRICS = REPO / "app/src/com/adgod/app/FrameMetricsRecorder.kt"


def extract_fun_body(source: str, name: str, marker: str = "fun ") -> str:
    start = source.find(f"{marker}{name}(")
    assert start != -1, f"function {name} not found"
    brace = source.find("{", start)
    depth = 0
    for index in range(brace, len(source)):
        ch = source[index]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    raise AssertionError(f"unbalanced braces in {name}")


def kotlin_string_literal_to_python(literal: str) -> str:
    """Decode the simple Kotlin string escapes used in the stats-reset regex."""
    out = []
    i = 0
    while i < len(literal):
        ch = literal[i]
        if ch == "\\" and i + 1 < len(literal):
            nxt = literal[i + 1]
            mapping = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"'}
            if nxt in mapping:
                out.append(mapping[nxt])
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


class UiDetailsTest(unittest.TestCase):
    def test_activity_state_restoration_and_config_changes(self):
        main = MAIN.read_text()
        self.assertIn("appState.restoreUiState(savedInstanceState)", main)
        self.assertLess(
            main.index("appState.restoreUiState(savedInstanceState)"),
            main.index("appState.init()"),
        )
        self.assertIn("override fun onSaveInstanceState(outState: Bundle)", main)
        self.assertIn("appState.saveUiState(outState)", main)
        self.assertIn("override fun onConfigurationChanged(newConfig: Configuration)", main)
        self.assertIn("appState.refreshPerformanceTargetPeriod()", main)
        self.assertIn("fun restoreUiState(state: Bundle?)", main)
        self.assertIn("fun saveUiState(state: Bundle)", main)
        self.assertIn("coerceIn(0, TabNames.lastIndex)", main)
        self.assertIn("if (index !in TabNames.indices || tab == index) return", main)
        self.assertIn("if (performanceRecordingEnabled) frameMetricsRecorder.refreshTargetPeriod()", main)

        manifest = ET.fromstring(MANIFEST.read_text())
        ns = "{http://schemas.android.com/apk/res/android}"
        activity = manifest.find("application/activity")
        self.assertIsNotNone(activity)
        config_changes = set(activity.attrib[ns + "configChanges"].split("|"))
        for required in (
            "orientation", "screenSize", "screenLayout", "smallestScreenSize",
            "density", "fontScale", "locale", "layoutDirection", "uiMode",
        ):
            self.assertIn(required, config_changes)

    def test_log_restore_blank_lines_and_full_log_fallback(self):
        main = MAIN.read_text()
        self.assertIn("val recent = loadRecentLogLines()", main)
        self.assertIn("if (generation == logGeneration) logLines = recent", main)
        self.assertIn("Thread({", main)
        self.assertIn("RandomAccessFile(logFile, \"r\")", main)
        self.assertIn("64 * 1024", main)
        self.assertIn("text.substringAfter('\\n', \"\")", main)
        self.assertIn("val visible = lines.filter { it.isNotBlank() }", main)
        self.assertIn("loadRecentLogLines", main)
        self.assertIn(".takeLast(200000).ifBlank { \"暂无日志\" }", main)
        self.assertIn("File.createTempFile(\"adgod-export-\", \".log\", activity.cacheDir)", main)
        self.assertIn("exportBusy.compareAndSet(false, true)", main)
        self.assertIn("exportBusy.set(false)", main)
        self.assertIn("exportFile?.delete()", main)

    def test_config_parse_blank_comments_fullwidth_and_rule_insert(self):
        main = MAIN.read_text()
        parse = extract_fun_body(main, "parseConfig")
        self.assertIn("pendingNote = \"\"", parse.split("t.startsWith(\"#\")")[0])
        self.assertIn("parseKeyValue(t)", parse)
        add_rule = extract_fun_body(main, "addConfigRule")
        self.assertIn("configLines.indexOfLast { it.kind != \"raw\" }", add_rule)
        self.assertIn("configLines.add(insertAt, ConfigLine(\"rule\"", add_rule)
        self.assertIn("onClick = { state.addConfigRule() }", main)
        self.assertRegex(main, r"singleLine = true,\s+maxLines = 1,")
        self.assertIn("it.replace(\"\\r\", \"\").replace(\"\\n\", \"\")", main)
        self.assertIn("if (trimmed.isEmpty()) state.toast(\"规则不能为空\")", main)
        self.assertIn('"rule", "path" -> value.replace("\\r", "").replace("\\n", "").trim()', main)
        self.assertIn("ascii = line.indexOf('=')", main)
        self.assertIn("full = line.indexOf('＝')", main)
        self.assertIn("if (t.isEmpty() || t.startsWith(\"#\")) continue", main)
        self.assertIn("AAdgodScheduler.rescheduleAll(activity)" if False else "AdgodScheduler.rescheduleAll(activity)", main)
        self.assertIn("AdgodScheduler.rescheduleAll(ctx)", main)

        # Exercise the actual stats-reset regex literal against whitespace/full-width variants.
        match = re.search(
            r'val updated = Regex\("((?:[^"\\]|\\.)*)"\)\s*'
            r'\.replace\(cfg\) \{ it\.groupValues\[1\] \+ "0" \+ it\.groupValues\[2\] \}',
            main,
        )
        self.assertIsNotNone(match, "stats reset regex not found")
        pattern = re.compile(kotlin_string_literal_to_python(match.group(1)))
        cases = [
            ("统计清零=1\n清理垃圾=1\n", "统计清零=0\n清理垃圾=1\n"),
            (" 统计清零 = 1 \n", " 统计清零 = 0 \n"),
            ("\t统计清零＝1\n", "\t统计清零＝0\n"),
            ("统计清零=10\n统计清零=0\n", "统计清零=10\n统计清零=0\n"),
        ]
        for src, expected in cases:
            actual = pattern.sub(lambda m: m.group(1) + "0" + m.group(2), src)
            self.assertEqual(actual, expected, src)

    def test_task_icons_complete_and_distinct(self):
        cleaner = CLEANER.read_text()
        tasks_block = re.search(r"TASKS = \{(.*?)\n    \};", cleaner, re.S).group(1)
        ids = re.findall(r'\{"([^"]+)"\s*,', tasks_block)
        self.assertEqual(len(ids), 28)
        icon_body = extract_fun_body(MAIN.read_text(), "taskIcon", marker="fun ")
        pairs = dict(re.findall(r'"([a-z0-9]+)"\s*->\s*"([^"]+)"', icon_body))
        for task_id in ids:
            self.assertIn(task_id, pairs, f"missing icon for {task_id}")
            self.assertNotEqual(pairs[task_id], "help-circle")
        self.assertEqual(pairs["bigfiles"], "file-box")
        self.assertEqual(pairs["dbvacuum"], "database")
        self.assertEqual(pairs["memtrim"], "memory-stick")
        self.assertNotEqual(pairs["mover"], pairs["bigfiles"])
        self.assertNotEqual(pairs["sjk"], pairs["dbvacuum"])
        self.assertNotEqual(pairs["f2fs"], pairs["memtrim"])

    def test_open_trash_and_command_dialog_crash_paths(self):
        main = MAIN.read_text()
        open_trash = extract_fun_body(main, "openTrash")
        self.assertIn("try {", open_trash)
        self.assertIn("} catch (t: Throwable) {", open_trash)
        catch_block = open_trash.split("} catch (t: Throwable) {", 1)[1]
        self.assertIn("running = false", catch_block)
        self.assertIn("回收站清单读取失败：", catch_block)

        run_cmd = extract_fun_body(main, "runCmd")
        self.assertLess(run_cmd.index("if (!requireRoot()) return"), run_cmd.index("showCmd = false"))

        run_async = extract_fun_body(main, "runAsync")
        self.assertIn("val ok = r.ok() && !r.truncated", run_async)
        self.assertIn("r.truncated -> \"✘ 输出不完整\"", run_async)
        self.assertIn("r.timeout -> \"$label：执行超时，请查看日志\"", run_async)
        self.assertIn("if (ok) \"adgod 完成\" else \"adgod 执行失败\"", run_async)

    def test_liquid_dock_guard_and_fab_highlight_clip(self):
        dock = LIQUID_DOCK.read_text()
        self.assertIn("if (tabs.isEmpty()) return", dock)
        self.assertNotIn("require(selectedIndex in tabs.indices)", dock)
        self.assertIn("val safeSelectedIndex = selectedIndex.coerceIn(tabs.indices)", dock)
        self.assertIn("selectedTabIndex = { safeSelectedIndex }", dock)
        self.assertIn("onClick = { if (safeSelectedIndex != index) handleSelect(index) }", dock)
        self.assertIn("selected = safeSelectedIndex == index", dock)

        button = LIQUID_BUTTON.read_text()
        clickable = button.index(".clickable(")
        clip = button.index(".clip(Capsule())")
        highlight = button.index(".then(interactiveHighlight.modifier)")
        self.assertLess(clickable, clip)
        self.assertLess(clip, highlight)
        self.assertIn("import androidx.compose.ui.draw.clip", button)

    def test_fab_drag_scale_saturates(self):
        button = LIQUID_BUTTON.read_text()
        self.assertIn("tanh(offset.x / maxDim)", button)
        self.assertIn("tanh(offset.y / maxDim)", button)
        self.assertNotIn("cos(offsetAngle) * offset.x / maxDim", button)
        self.assertNotIn("sin(offsetAngle) * offset.y / maxDim", button)

        def scale_terms(width: float, height: float, max_drag_px: float, press: float, ox: float, oy: float):
            max_drag_scale = max_drag_px / height
            scale = 1.0 + (1.0 + max_drag_scale - 1.0) * press
            max_dim = max(width, height)
            angle = math.atan2(oy, ox)
            sx = scale + max_drag_scale * abs(math.cos(angle) * math.tanh(ox / max_dim)) * min(width / height, 1.0)
            sy = scale + max_drag_scale * abs(math.sin(angle) * math.tanh(oy / max_dim)) * min(height / width, 1.0)
            return sx, sy

        # Far drags are bounded (old linear term grew without bound).
        for distance in (100.0, 10_000.0, 1_000_000.0):
            sx, sy = scale_terms(64.0, 64.0, 4.0, 1.0, distance, 0.0)
            self.assertLessEqual(sx, 1.0 + 2.0 * (4.0 / 64.0) + 1e-9)
            self.assertLessEqual(sy, 1.0 + 2.0 * (4.0 / 64.0) + 1e-9)
        # Small drags remain close to the old linear response.
        old = 1.0625 + (4.0 / 64.0) * abs(1.0 * 1.0 / 64.0)
        new, _ = scale_terms(64.0, 64.0, 4.0, 1.0, 1.0, 0.0)
        self.assertAlmostEqual(new, old, places=4)

    def test_rule_doc_and_notifier(self):
        doc = RULEDOC.read_text()
        self.assertIn("一键清理任务开关缺行等于 1", doc)
        self.assertIn("定时任务/通知/回收站等开关必须显式写 1", doc)
        self.assertIn("安装包清理与日志文件清理需先扫描逐项勾选，一键清理会自动跳过", doc)
        self.assertNotIn("开关键整行删掉等于 1（开启），要关闭必须显式写 0", doc)
        self.assertNotIn("安装包清理在一键里是全删 Download 安装包", doc)

        notifier = NOTIFIER.read_text()
        self.assertIn("private static final int NOTIFICATION_ID = 1001;", notifier)
        self.assertIn("nm.notify(NOTIFICATION_ID, b.build())", notifier)
        self.assertNotIn("System.currentTimeMillis() & 0x7fffffff", notifier)

        # RuleDoc has no Android dependencies: compile and run the real class.
        with tempfile.TemporaryDirectory(prefix="adgod-ruledoc-") as tmp:
            out = Path(tmp)
            subprocess.run(
                ["javac", "--release", "17", "-d", str(out), str(RULEDOC)],
                check=True, capture_output=True, text=True,
            )
            harness = out / "RuleDocHarness.java"
            harness.write_text(
                "public class RuleDocHarness {\n"
                "  public static void main(String[] args) {\n"
                "    System.out.print(com.adgod.app.RuleDoc.intro() + \"\\n\""
                " + com.adgod.app.RuleDoc.docFor(\"配置文件.md\"));\n"
                "  }\n}\n"
            )
            subprocess.run(
                ["javac", "--release", "17", "-cp", str(out), "-d", str(out), str(harness)],
                check=True, capture_output=True, text=True,
            )
            result = subprocess.run(
                ["java", "-cp", str(out), "RuleDocHarness"],
                check=True, capture_output=True, text=True,
            )
            self.assertIn("一键清理任务开关缺行等于 1", result.stdout)
            self.assertIn("定时任务/通知/回收站等开关必须显式写 1", result.stdout)
            self.assertIn("安装包清理与日志文件清理需先扫描逐项勾选", result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
