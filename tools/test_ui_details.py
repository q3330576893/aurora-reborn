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
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_common import (  # noqa: E402
    CLEANER, MAIN, REPO, extract_fun_body, extract_kotlin_block, kotlin_string_literal_to_python,
)

RULEDOC = REPO / "app/src/com/adgod/app/RuleDoc.java"
NOTIFIER = REPO / "app/src/com/adgod/app/Notifier.java"
MANIFEST = REPO / "app/AndroidManifest.xml"
LIQUID_DOCK = REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/LiquidDock.kt"
LIQUID_BUTTON = REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/LiquidButton.kt"
FRAME_METRICS = REPO / "app/src/com/adgod/app/FrameMetricsRecorder.kt"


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
        self.assertIn("val offset = if (start > 0L) start - 1L else 0L", main)
        self.assertNotIn("substringAfter('\\n', \"\")", main)
        self.assertIn("val visible = lines.filter { it.isNotBlank() }", main)
        self.assertIn("loadRecentLogLines", main)
        self.assertIn('LogTail.read(logFile).ifBlank { "暂无日志" }', main)
        self.assertIn("File.createTempFile(\"adgod-export-\", \".log\", activity.cacheDir)", main)
        self.assertIn("exportBusy.compareAndSet(false, true)", main)
        self.assertIn("exportBusy.set(false)", main)
        self.assertIn("exportFile?.delete()", main)

    def test_log_window_boundary_keeps_complete_first_line(self):
        main = MAIN.read_text()
        body = extract_fun_body(main, "loadRecentLogLines")
        for token in (
            "val maxBytes = 64 * 1024",
            "val length = logFile.length()",
            "val offset = if (start > 0L) start - 1L else 0L",
            "val bytes = ByteArray((length - offset).toInt())",
            "raf.seek(offset)",
            "var from = if (start > 0L) 1 else 0",
            "if (start > 0L && bytes[0] != '\\n'.code.toByte()) {",
            "while (i < bytes.size && bytes[i] != '\\n'.code.toByte()) i++",
            "from = if (i < bytes.size) i + 1 else bytes.size",
            "val text = String(bytes, from, bytes.size - from, Charsets.UTF_8)",
            "text.lineSequence().filter { it.isNotBlank() }.toList().takeLast(400)",
        ):
            self.assertIn(token, body, token)
        self.assertNotIn("substringAfter", body)

        max_bytes = 64 * 1024

        def model(data: bytes):
            length = len(data)
            start = max(length - max_bytes, 0)
            offset = start - 1 if start > 0 else 0
            buf = data[offset:]
            frm = 1 if start > 0 else 0
            if start > 0 and buf[0] != 0x0A:
                i = frm
                while i < len(buf) and buf[i] != 0x0A:
                    i += 1
                frm = i + 1 if i < len(buf) else len(buf)
            text = buf[frm:].decode("utf-8", errors="replace")
            lines = re.split(r"\r\n|\n|\r", text)
            return [line for line in lines if line.strip()][-400:]

        # 小文件整体保留。
        self.assertEqual(model(b"one\ntwo\nthree\n"), ["one", "two", "three"])
        # 窗口起点落在行中：丢弃不完整的首行，保留后续完整行。
        self.assertEqual(model(b"x" * 70000 + b"\ntail1.old\ntail2.old\n"), ["tail1.old", "tail2.old"])
        # 窗口起点恰好是行首（前一字节为换行）：第一条完整行不能丢。
        tail = b"keep1.old\n" + b"z" * (max_bytes - 10 - 1) + b"\n"
        self.assertEqual(len(tail), max_bytes)
        data = b"a" * 100 + b"\n" + tail
        self.assertEqual(data[-max_bytes - 1:-max_bytes], b"\n")
        self.assertEqual(model(data), ["keep1.old", "z" * (max_bytes - 10 - 1)])
        # 行首起点且窗口内无换行：整窗是一条完整行。
        single = b"z" * max_bytes
        self.assertEqual(model(b"a" * 100 + b"\n" + single), ["z" * max_bytes])
        # 行中起点且窗口内无换行：整窗都是不完整行，返回空。
        self.assertEqual(model(b"q" * 70000), [])
        # 恰好 64KB 与小于 64KB 都从 0 开始读。
        self.assertEqual(model(b"z" * max_bytes), ["z" * max_bytes])
        self.assertEqual(model(b"single"), ["single"])
        self.assertEqual(model(b""), [])
        # CRLF 行拆分与最后 400 行截断保持原行为。
        self.assertEqual(model(b"a\r\nb\r\n"), ["a", "b"])
        many = b"".join(f"line{i}\n".encode() for i in range(450))
        self.assertEqual(model(many), [f"line{i}" for i in range(50, 450)])
        # 边界落在多字节字符中时不得产生替换字符（被丢弃的半行不参与解码）。
        cjk = ("中" * 30000).encode() + b"\n" + b"tail.old\n"
        self.assertEqual(model(cjk), ["tail.old"])
        self.assertNotIn("\ufffd", "".join(model(cjk)))

    def test_annotated_log_per_line_equivalence_and_background_full_log(self):
        main = MAIN.read_text()
        log_path = re.compile(re.search(r'private val logPath = Regex\("""(.*?)"""\)', main, re.S).group(1))
        df_paths = re.compile(re.search(r'private val dfPaths = Regex\("""(.*?)"""\)', main, re.S).group(1))
        duplicate_size = re.compile(re.search(r'private val duplicateSize = Regex\("""(.*?)"""\)', main, re.S).group(1))

        def whole_spans(body: str):
            spans = []
            for match in log_path.finditer(body):
                start = match.start(1)
                path = match.group(1)
                df = df_paths.fullmatch(path)
                if df:
                    spans.append((start, df.group(1)))
                    mount = df.group(2)
                    spans.append((start + len(path) - len(mount), mount))
                elif start >= 4 and body[start - 4:start] == "重复: ":
                    spans.append((start, duplicate_size.sub("", path)))
                elif path.endswith(" TOP20 ==") and body[body.rfind("\n", 0, start) + 1:].startswith("== "):
                    spans.append((start, path[:-len(" TOP20 ==")]))
                else:
                    spans.append((start, path))
            return spans

        def per_line_spans(body: str):
            spans = []
            offset = 0
            for line in body.split("\n"):
                for start, item in whole_spans(line):
                    spans.append((offset + start, item))
                offset += len(line) + 1
            return spans

        samples = [
            "已删除 /storage/emulated/0/Download/a.tmp",
            "重复: /p (12 字节)",
            "== /data/a TOP20 ==",
            "/dev/block/dm-1 100G 50G 50G 50% /data",
            "看到 http://x/y 和 a：/中文/路径",
            "pre\r/path (12 字节)",
            "",
            "复制 /a/b /c/d",
        ]
        body = "\n".join(samples)
        self.assertEqual(per_line_spans(body), whole_spans(body))
        self.assertTrue(whole_spans(body))
        self.assertEqual(whole_spans(""), [])

        # 逐行缓存与拼接：未变化行复用，LRU 上限 1024。
        for token in (
            "internal class LogAnnotationCache(private val limit: Int = 1024)",
            "private val entries = LinkedHashMap<String, AnnotatedString>(128, 0.75f, true)",
            "if (index > 0) append(\"\\n\")",
            "val item = entries[line] ?: annotatedLog(line).also { fresh ->",
            "if (entries.size > limit) {",
            "append(item)",
            "import androidx.compose.ui.text.AnnotatedString",
            "private fun LogText(state: AppState, text: AnnotatedString, modifier: Modifier, fromEnd: Boolean = false)",
        ):
            self.assertIn(token, main, token)
        log_card = extract_fun_body(main, "LogCard")
        self.assertIn("internal val logAnnotationCache = LogAnnotationCache()", main)
        self.assertIn("state.logAnnotationCache.annotate(if (lines.isEmpty()) listOf(\"暂无日志\") else lines)", log_card)
        self.assertIn("LogText(state, text,", log_card)
        self.assertNotIn("annotatedLog(", log_card)
        self.assertNotIn("joinToString", log_card)
        log_text = extract_fun_body(main, "LogText")
        self.assertNotIn("annotatedLog(body)", log_text)

        # 完整日志：后台读文件与注解，序号 + 弹窗标题双守卫防过期回写。
        self.assertNotIn("textDialogBody", main)
        self.assertIn('private const val FULL_LOG_TITLE = "日志预览（本地保存）"', main)
        self.assertIn("onClick = { state.openFullLog() }", main)
        self.assertIn("LogText(state, state.textDialogAnnotated", main)
        open_full = extract_fun_body(main, "openFullLog")
        for token in (
            "val seq = ++fullLogSeq",
            "textDialogTitle = FULL_LOG_TITLE",
            'textDialogAnnotated = buildAnnotatedString { append("正在读取日志…") }',
            "Thread({",
            "annotatedLog(fullLogText())",
            "if (seq == fullLogSeq && textDialogTitle == FULL_LOG_TITLE)",
            "textDialogAnnotated = annotated",
            '"adgod-full-log"',
            "isDaemon = true",
        ):
            self.assertIn(token, open_full, token)

    def test_config_parse_blank_comments_fullwidth_and_rule_insert(self):
        main = MAIN.read_text()
        parse = extract_fun_body(main, "parseConfig")
        self.assertIn("pendingNote = \"\"", parse.split("t.startsWith(\"#\")")[0])
        self.assertIn("parseKeyValue(t)", parse)
        add_rule = extract_fun_body(main, "addConfigRule")
        self.assertIn('editLine = ConfigLine("rule")', add_rule)
        self.assertNotIn("configLines.add(", add_rule)
        editor = extract_fun_body(main, "ConfigRuleDialog", marker="private fun ")
        self.assertIn('state.configLines.indexOfLast { it.kind != "raw" }', editor)
        self.assertIn("state.configLines.add(insertAt, line)", editor)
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
            r'private val statsResetPattern = Regex\("""(.*?)"""\)', main, re.S)
        self.assertIsNotNone(match, "stats reset regex not found")
        self.assertIn("statsResetPattern.replace(cfg)", main)
        pattern = re.compile(match.group(1))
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
        self.assertEqual(pairs["bigfiles"], "file-tray-full")
        self.assertEqual(pairs["dbvacuum"], "layers")
        self.assertEqual(pairs["memtrim"], "speedometer")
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
        self.assertIn("{ if (latestSelectedIndex != index) handleSelect(index) }", dock)
        self.assertIn("onClick = onSlotClick,", dock)
        self.assertIn("selected = safeSelectedIndex == index", dock)

        button = LIQUID_BUTTON.read_text()
        clickable = button.index(".clickable(")
        clip = button.index(".clip(ButtonShape)")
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

    def test_motion_layer_press_roll_entry_and_glass_rim(self):
        """Round 15 (theme D): press rebound, number roll, staggered entry, glass rim.

        All four effects must stay on the draw/layer path: no relayout per frame, no
        runtime blur, and one animation spec set shared by every call site.
        """
        main = MAIN.read_text()

        # 1) 动效参数单一来源（LeiBox 实测帧换算的弹簧值）。
        self.assertIn(
            "private val PressIn: AnimationSpec<Float> = tween(durationMillis = 90, "
            "easing = FastOutSlowInEasing)", main)
        self.assertIn(
            "private val PressOut: AnimationSpec<Float> = spring(dampingRatio = 0.55f, "
            "stiffness = 480f)", main)
        self.assertIn(
            "private val EntrySpring: AnimationSpec<Float> = spring(dampingRatio = 0.65f, "
            "stiffness = 400f)", main)
        self.assertIn(
            "private val RollSpring: AnimationSpec<Float> = spring(dampingRatio = 0.82f, "
            "stiffness = 240f)", main)

        press = extract_fun_body(main, "pressProgress", marker="private fun ")
        self.assertIn("val pressed by source.collectIsPressedAsState()", press)
        self.assertIn("targetValue = if (pressed) 1f else 0f", press)
        self.assertIn("animationSpec = if (reduceMotion) snap() else if (pressed) PressIn else PressOut", press)
        self.assertIn("val reduceMotion = mochiReduceMotion()", press)

        # FlatButton：图层缩放 + 绘制阶段底色插值，不再在按下时重组或改尺寸。
        button = extract_fun_body(main, "FlatButton", marker="private fun ")
        layer = button.index(".graphicsLayer {")
        clickable = button.index(".clickable(")
        fill = button.index(".then(fill)")
        ring = button.index(".then(focusRing)")
        self.assertLess(clickable, layer)
        self.assertLess(clickable, ring)
        self.assertLess(layer, fill)
        self.assertIn("val focusRing = remember(enabled, focused, contentColor, density) {", button)
        self.assertIn("val fill = remember(press, backgroundColor, enabled, density) {", button)
        self.assertIn("Modifier.drawWithCache {", button)
        self.assertIn("val stroke = Stroke(width = 2.dp.toPx())", button)
        self.assertIn("style = stroke", button)
        self.assertIn("val scale = if (enabled) 1f - 0.06f * press.value else 1f", button)
        self.assertIn("backgroundColor.copy(alpha = 0.14f + 0.18f * amount)", button)
        self.assertEqual(button.count("pressProgress(source)"), 1)
        self.assertNotIn("background(", button)
        self.assertNotIn("Modifier.size", button)

        # StaticRow：点得下去的行只缩 1.5%，保留原 ripple indication。
        row = extract_fun_body(main, "StaticRow", marker="private fun ")
        self.assertIn("val indication = LocalIndication.current", row)
        self.assertIn(".pressRebound(source, depth = 0.015f)", row)
        self.assertIn("interactionSource = source, indication = indication", row)

        rebound = extract_fun_body(main, "pressRebound", marker="private fun Modifier.")
        self.assertIn("val scale = 1f - depth * press.value", rebound)
        self.assertIn("scaleX = scale", rebound)
        self.assertIn("scaleY = scale", rebound)

        # 2) 弹性入场：0..6 级 45ms 错峰，只驱动图层；每页只播一次。
        rise = extract_fun_body(main, "enterRise", marker="private fun Modifier.")
        self.assertIn("if (!animate || mochiReduceMotion()) return this", rise)
        self.assertIn("delay((order.coerceIn(0, 6) * 45).toLong())", rise)
        self.assertIn("progress.animateTo(1f, EntrySpring)", rise)
        self.assertIn("val risePx = remember(density) { with(density) { 14.dp.toPx() } }", rise)
        self.assertIn("translationY = (1f - p) * risePx", rise)
        self.assertIn("alpha = p", rise)
        self.assertNotIn("Modifier.height", rise)

        self.assertIn("private val introSeen = HashSet<String>()", main)
        self.assertIn("internal fun claimIntro(key: String): Boolean = introSeen.add(key)", main)

        hero = extract_fun_body(main, "Hero", marker="private fun ")
        self.assertIn('remember { state.claimIntro("home.hero") }', hero)
        self.assertIn("Modifier.enterRise(0, intro)", hero)
        stats = extract_fun_body(main, "StatsRow", marker="private fun ")
        self.assertIn('remember { state.claimIntro("home.stats") }', stats)
        self.assertIn("Modifier.fillMaxWidth().enterRise(1, intro)", stats)
        section = extract_fun_body(main, "TaskSection", marker="private fun ")
        self.assertIn('state.claimIntro("tasks.$group")', section)
        self.assertIn("forEachIndexed", section)
        self.assertIn("Modifier.enterRise(index + 1, intro)", section)

        delays = [min(order, 6) * 45 for order in range(12)]
        self.assertEqual(delays[:7], [0, 45, 90, 135, 180, 225, 270])
        self.assertEqual(delays, sorted(delays))
        self.assertTrue(all(delay <= 270 for delay in delays))

        # 3) 数字滚动：只插值数值本身，Hero 与 StatsRow 共用 rollingCount。
        roll = extract_fun_body(main, "rollingCount", marker="private fun ")
        self.assertIn("animateFloatAsState(", roll)
        self.assertIn("if (mochiReduceMotion()) return target", roll)
        self.assertIn("animationSpec = RollSpring", roll)
        self.assertIn("if (value == target.toFloat()) target else value.toLong().coerceAtLeast(0L)", roll)
        hero_count = extract_fun_body(main, "RollingHeroCount", marker="private fun ")
        self.assertIn("val items = rollingCount(target)", hero_count)
        self.assertIn("RollingHeroCount(", hero)
        released_text = extract_fun_body(main, "RollingReleasedText", marker="private fun ")
        self.assertIn("val released = rollingCount(target)", released_text)
        self.assertIn("AppState.human(released)", released_text)
        released_cell = extract_fun_body(main, "RollingBytesStatCell", marker="private fun ")
        self.assertIn("val released = rollingCount(target)", released_cell)
        self.assertIn('StatCell(label, AppState.human(released)', released_cell)
        self.assertIn("RollingBytesStatCell(", stats)
        self.assertNotIn("state.totalItems.toString()", main)
        self.assertNotRegex(hero, r'\bText\("释放 \$\{AppState\.human\(state\.totalBytes\)\}"')
        self.assertNotIn('StatCell("已释放", AppState.human(state.totalBytes)', stats)

        # 4) 液态玻璃沿边高光：brush 按尺寸缓存、无模糊滤镜、只有运行中才呼吸。
        rim = extract_fun_body(main, "glassRim", marker="private fun Modifier.")
        self.assertIn("return remember(rimAlpha) {", rim)
        self.assertNotIn("return drawWithCache {", rim)
        self.assertIn("drawWithCache {", rim)
        self.assertIn("if (size.minDimension <= 0f) return@drawWithCache onDrawBehind { }", rim)
        self.assertIn("Brush.linearGradient(", rim)
        self.assertIn("Color(0xFFA855F7).copy(alpha = 0.6f)", rim)
        self.assertIn("Stroke(width = 1.2.dp.toPx())", rim)
        self.assertIn("if (live && !mochiReduceMotion()) {", rim)
        self.assertIn('rememberInfiniteTransition(label = "glassRim")', rim)
        self.assertIn("remember { mutableStateOf(0.55f) }", rim)
        self.assertIn("import ui.feice.mochi.anim.mochiReduceMotion", main)
        self.assertIn("rimLive = state.running", hero)
        self.assertNotIn("BlurMaskFilter", main)
        self.assertNotIn("Modifier.blur", main)

        # 5) 弹窗弹入与日志展开弹簧，取代硬跳。
        pop = extract_fun_body(main, "popIn", marker="private fun Modifier.")
        self.assertIn("if (mochiReduceMotion()) return this", pop)
        self.assertIn("progress.animateTo(1f, EntrySpring)", pop)
        self.assertIn("val scale = 0.94f + 0.06f * p", pop)
        form = extract_fun_body(main, "FormDialog", marker="private fun ")
        self.assertIn(".heightIn(max = metrics.maxHeight)", form)
        self.assertIn(".popIn()", form)
        self.assertIn("Modifier.weight(1f, fill = false)", form)
        self.assertIn("content = actions", form)
        list_dialog = extract_fun_body(main, "StaticListDialog", marker="private fun ")
        self.assertIn(".popIn()", list_dialog)
        log_card = extract_fun_body(main, "LogCard", marker="private fun ")
        self.assertIn("val logHeight by animateDpAsState(", log_card)
        self.assertIn("targetValue = if (state.logExpanded) 340.dp else 110.dp", log_card)
        self.assertIn("LogText(state, text, Modifier.height(logHeight), fromEnd = true)", log_card)

        # 6) 顶栏 ROOT 状态点：颜色郑和过渡 + 检测完成弹出；胶囊保留原 ripple。
        top = extract_fun_body(main, "TopBar", marker="private fun ")
        self.assertIn("val dot = animateColorAsState(", top)
        self.assertIn("targetValue = if (state.rootOk == null) 0.7f else 1f", top)
        self.assertIn("pressRebound(pill, depth = 0.04f)", top)
        self.assertIn("interactionSource = pill, indication = indication", top)
        self.assertIn('else "ROOT 状态：$label，点击重新检测"', top)

    def test_round16_reduce_motion_check_mark_tab_swap_and_summary_roll(self):
        """Round 16 (themes D/B): reduce-motion gate on every animation, spring check mark,
        tab-title layer swap, running-dot breathing, and rolled selection/trash summaries.

        CheckBox overshoot derives from mochi MarkSpring response 0.3 / damping 0.6
        (stiffness (2π/0.3)^2 ≈ 439), matching LeiBox checkbox linear() ~9.4% overshoot.
        """
        main = MAIN.read_text()

        # 1) 参数单一来源 + 数值核验。
        self.assertIn(
            "private val CheckSpring: AnimationSpec<Float> = spring(dampingRatio = 0.6f, stiffness = 439f)",
            main)
        self.assertIn(
            "private val TabSwap: AnimationSpec<Float> = tween(durationMillis = 220, easing = FastOutSlowInEasing)",
            main)
        response_stiffness = (2 * math.pi / 0.3) ** 2
        self.assertAlmostEqual(439.0, response_stiffness, delta=1.0)
        zeta = 0.6
        overshoot = math.exp(-math.pi * zeta / math.sqrt(1 - zeta * zeta))
        self.assertGreater(overshoot, 0.08)
        self.assertLess(overshoot, 0.11)

        # 2) 所有无期限/入场/按压/滚动动效均受 mochiReduceMotion 闸门保护。
        self.assertEqual(main.count("rememberInfiniteTransition(label ="), 2)
        for name, marker in (
            ("glassRim", "private fun Modifier."),
            ("statusPulse", "private fun Modifier."),
            ("pressProgress", "private fun "),
            ("enterRise", "private fun Modifier."),
            ("popIn", "private fun Modifier."),
            ("rollingCount", "private fun "),
            ("tabSwap", "private fun Modifier."),
        ):
            body = extract_fun_body(main, name, marker=marker)
            self.assertIn("mochiReduceMotion()", body, name)
            self.assertLess(body.index("mochiReduceMotion()"),
                            body.index("rememberInfiniteTransition") if "rememberInfiniteTransition" in body else 10**9,
                            name)
        self.assertIn("import androidx.compose.animation.core.snap", main)

        # 3) 勾选框：CheckSpring + drawBehind 插值 + 图层缩放，不再写死 Text(if(checked) "✓")。
        self.assertNotIn('Text(if (checked) "✓" else "", color = GoldLight)', main)
        check_row = extract_fun_body(main, "CheckRow", marker="private fun ")
        self.assertIn(") { CheckMark(checked) }", check_row)
        self.assertIn("onClick = if (enabled) ({ onCheckedChange(!checked) }) else null", check_row)
        mark = extract_fun_body(main, "CheckMark", marker="private fun ")
        self.assertIn("animationSpec = if (reduceMotion) snap() else CheckSpring", mark)
        self.assertIn("val progress = animateFloatAsState(", mark)
        self.assertIn("val mark = remember(progress) {", mark)
        self.assertIn("Modifier.drawWithCache {", mark)
        self.assertIn("onDrawBehind {", mark)
        self.assertIn("val stroke = Stroke(width = 1.dp.toPx())", mark)
        self.assertIn("style = stroke", mark)
        self.assertIn("Gold.copy(alpha = 0.08f + 0.18f * p)", mark)
        self.assertIn("val scale = 0.55f + 0.45f * p", mark)
        self.assertIn('"✓"', mark)
        self.assertIn("modifier.size(24.dp).clearAndSetSemantics { }.then(mark)", mark)

        # 4) 顶栏标题换页：key 变化时只写图层；首次组合不闪；减少动效直接终态。
        top = extract_fun_body(main, "TopBar", marker="private fun ")
        self.assertIn("modifier = Modifier.tabSwap(state.tab)", top)
        swap = extract_fun_body(main, "tabSwap", marker="private fun Modifier.")
        self.assertIn("private fun Modifier.tabSwap(key: Any): Modifier", main)
        self.assertIn("val first = remember { booleanArrayOf(true) }", swap)
        self.assertIn("progress.snapTo(0f)", swap)
        self.assertIn("progress.animateTo(1f, TabSwap)", swap)
        self.assertIn("alpha = 0.25f + 0.75f * p", swap)
        self.assertIn("val swapPx = remember(density) { with(density) { 6.dp.toPx() } }", swap)
        self.assertIn("translationY = (1f - p) * swapPx", swap)

        # 5) 执行中状态点：仅在 running 时接 statusPulse；呼吸走图层，无模糊。
        hero = extract_fun_body(main, "Hero", marker="private fun ")
        self.assertIn(".then(if (state.running) Modifier.statusPulse() else Modifier)", hero)
        self.assertIn("if (state.running) Cyan", hero)
        pulse = extract_fun_body(main, "statusPulse", marker="private fun Modifier.")
        self.assertIn('rememberInfiniteTransition(label = "statusPulse")', pulse)
        self.assertIn("alpha = value", pulse)
        self.assertIn("val scale = 0.86f + 0.18f * value", pulse)
        self.assertIn("缩放 0.94↔1.04", main)
        self.assertNotIn("Modifier.blur", pulse)

        # 6) 勾选摘要与回收站摘要：数量与字节都走 rollingCount（下沉到叶子 Note）。
        summary = extract_fun_body(main, "SelectionSummary", marker="private fun ")
        self.assertIn("derivedStateOf { checked.values.fold(0L) { sum, item -> Cleaner.saturatingAdd(sum, item.bytes) } }", summary)
        self.assertEqual(len(re.findall(r"\brollingCount\s*\(", summary)), 0)
        self.assertIn("RollingSummaryNote(", summary)
        trash_summary = extract_fun_body(main, "TrashSummary", marker="private fun ")
        self.assertIn("derivedStateOf { items.indices.count", trash_summary)
        self.assertEqual(len(re.findall(r"\brollingCount\s*\(", trash_summary)), 0)
        self.assertIn("RollingSummaryNote(", trash_summary)
        note = extract_fun_body(main, "RollingSummaryNote", marker="private fun ")
        self.assertIn("val count = rollingCount(checkedCount.toLong())", note)
        self.assertIn("val rolledTotal = rollingCount(totalBytes)", note)
        self.assertIn("已勾选 $count 项 · ${AppState.human(rolledTotal)}", note)
        self.assertEqual(len(re.findall(r"\brollingCount\s*\(", note)), 2)

        # 7) 静态玻璃高光也覆盖日志卡、任务说明卡和设置页信息卡（不增加布局层级）。
        log_card = extract_fun_body(main, "LogCard", marker="private fun ")
        self.assertIn("StaticCard(rim = true)", log_card)
        task_page = extract_fun_body(main, "TaskPage", marker="private fun ")
        self.assertIn("StaticCard(modifier = Modifier.enterRise(0, tipIntro), rim = true)", task_page)
        settings = extract_fun_body(main, "SettingsPage", marker="private fun ")
        self.assertIn("StaticCard(modifier = Modifier.enterRise(5, intro), rim = true)", settings)

        # 8) 数值模型：勾选弹簧过冲峰值在 1 附近（约 1.095），透明度/绘制端始终裁剪。
        self.assertIn("progress.value.coerceIn(0f, 1f)", mark)
        def spring_overshoot_peak(ratio: float) -> float:
            decay = math.exp(-math.pi * ratio / math.sqrt(1 - ratio * ratio))
            return 1.0 + decay
        peak = spring_overshoot_peak(0.6)
        self.assertAlmostEqual(peak, 1.09478022484, places=8)
        # 未裁剪的图层缩放保留过冲：1 - 0.45 + 0.45 * peak ≈ 1.04265。
        self.assertAlmostEqual(1.0 - 0.45 + 0.45 * peak, 1.04265110118, places=8)
        self.assertGreater(peak, 1.08)
        self.assertLess(peak, 1.11)

        # 9) 动效辅助函数只用图层/绘制，不新增布局动画。
        for name, marker in (
            ("enterRise", "private fun Modifier."),
            ("popIn", "private fun Modifier."),
            ("rollingCount", "private fun "),
            ("CheckMark", "private fun "),
            ("statusPulse", "private fun Modifier."),
            ("tabSwap", "private fun Modifier."),
        ):
            body = extract_fun_body(main, name, marker=marker)
            for banned in ("animateContentSize", "animateDpAsState", "AnimatedContent",
                           "AnimatedVisibility", "animateBounds"):
                self.assertNotIn(banned, body, f"{name} uses {banned}")

    def test_round17_row_highlight_glass_progress_and_staggered_settings(self):
        """Round 17 (theme D): animated checked-row surface, glass progress bars in
        selection/trash summaries, and staggered entry for settings/task cards.
        """
        main = MAIN.read_text()

        # 1) 勾选行底板：CheckRow 传 highlighted=checked；普通行不创建动画状态。
        check_row = extract_fun_body(main, "CheckRow", marker="private fun ")
        self.assertIn("highlighted = checked", check_row)
        row = extract_fun_body(main, "StaticRow", marker="private fun ")
        self.assertIn(".rowSurface(highlighted)", row)
        self.assertNotIn(".background(Color.White.copy(alpha = 0.07f)", row)
        surface = extract_fun_body(main, "rowSurface", marker="private fun Modifier.")
        self.assertIn("if (highlighted == null)", surface)
        self.assertIn("return remember(density) {", surface)
        self.assertIn("val surface = remember(progress, density) {", surface)
        self.assertIn("Modifier.drawWithCache {", surface)
        self.assertEqual(surface.count("onDrawBehind {"), 2)
        self.assertIn("val stroke = Stroke(width = 1.dp.toPx())", surface)
        self.assertEqual(surface.count("style = stroke"), 2)
        self.assertIn("animationSpec = if (reduceMotion) snap() else CheckSpring", surface)
        self.assertIn("val progress = animateFloatAsState(", surface)
        self.assertIn("val p = progress.value.coerceIn(0f, 1f)", surface)
        self.assertIn("drawRoundRect(color = Gold.copy(alpha = 0.11f * p), cornerRadius = radius)", surface)
        self.assertIn("color = Color.White.copy(alpha = 0.13f + 0.09f * p)", surface)
        self.assertIn("mochiReduceMotion()", surface)

        # 2) 玻璃进度条：drawWithCache 缓存 track/fill brush，进度只写 draw 阶段。
        bar = extract_fun_body(main, "GlassProgressBar", marker="private fun ")
        self.assertIn("val bar = remember(progress) {", bar)
        self.assertIn("Modifier.drawWithCache {", bar)
        self.assertIn("}.then(bar),", bar)
        self.assertIn("modifier.fillMaxWidth().height(4.dp).semantics {", bar)
        self.assertIn("progressBarRangeInfo = ProgressBarRangeInfo(target, 0f..1f)", bar)
        self.assertIn('contentDescription = "已勾选占比"', bar)
        self.assertIn("if (fraction.isFinite()) fraction.coerceIn(0f, 1f) else 0f", bar)
        self.assertIn("layoutDirection == LayoutDirection.Rtl", bar)
        self.assertIn("size.width - fillWidth else 0f", bar)
        self.assertIn("Brush.horizontalGradient(", bar)
        self.assertIn("listOf(Gold, Cyan)", bar)
        self.assertIn("animationSpec = if (reduceMotion) snap() else RollSpring", bar)
        self.assertIn("val p = progress.value.coerceIn(0f, 1f)", bar)
        self.assertIn("val fillWidth = size.width * p", bar)
        self.assertIn("minOf(size.height / 2f, fillWidth / 2f)", bar)
        self.assertIn("mochiReduceMotion()", bar)
        selection = extract_fun_body(main, "SelectionSummary", marker="private fun ")
        self.assertIn("GlassProgressBar(fraction, Modifier.padding(horizontal = 8.dp))", selection)
        self.assertIn("remember(rows) { rows.sumOf { it.bytes.toDouble() } }", selection)
        self.assertIn("checked.values.sumOf { it.bytes.toDouble() } / allBytes", selection)
        self.assertIn("else checked.size.toFloat() / rows.size", selection)
        trash = extract_fun_body(main, "TrashSummary", marker="private fun ")
        self.assertIn("GlassProgressBar(fraction, Modifier.padding(horizontal = 8.dp))", trash)
        self.assertIn("derivedStateOf { state.trashItems.sumOf { it.first.toDouble() } }", trash)
        self.assertIn("(selectedBytes / allBytes).toFloat()", trash)
        self.assertIn("else checkedCount.toFloat() / items.size", trash)
        # 仅为几何/公式模型；实际 Kotlin UI 接线由以上源码契约锁定。
        def frac(selected, all_b, checked=0, count=1):
            return min(1.0, max(0.0, selected / all_b if all_b > 0 else checked / count))
        self.assertEqual(frac(0, 0), 0.0)
        self.assertEqual(frac(0, 0, 3, 3), 1.0)
        self.assertEqual(frac(0, 0, 1, 4), 0.25)
        self.assertEqual(frac(1024, 3072), 1 / 3)
        self.assertEqual(frac(4096, 3072), 1.0)
        self.assertEqual(frac(float(2**63 - 1), 2 * float(2**63 - 1)), 0.5)
        for width in (0, 1, 100, 1920):
            for p in (0, 0.001, 0.5, 1):
                fill_width = width * p
                rtl_left = width - fill_width
                self.assertGreaterEqual(rtl_left, 0)
                self.assertLessEqual(rtl_left + fill_width, width)
        self.assertEqual(min(2.0, min(2.0, 1.0 / 2)), 0.5)

        # 3) 设置页与任务说明卡错峰入场，首屏后不重播。
        settings = extract_fun_body(main, "SettingsPage", marker="private fun ")
        self.assertNotIn('state.claimIntro("settings")', settings)
        for order, section in enumerate(("rules", "schedule", "performance", "trash", "danger", "about")):
            self.assertIn(f'item(key = "{section}") {{\n            val intro = remember {{ state.claimIntro("settings.{section}") }}', settings)
            self.assertIn(f"Modifier.enterRise({order}, intro)", settings)
        task_page = extract_fun_body(main, "TaskPage", marker="private fun ")
        self.assertIn('val tipIntro = remember { state.claimIntro("tasks.$group.tip") }', task_page)
        self.assertIn("Modifier.enterRise(0, tipIntro)", task_page)
        rise = extract_fun_body(main, "enterRise", marker="private fun Modifier.")
        self.assertIn("if (!animate || mochiReduceMotion()) return this", rise)

    def test_round18_shared_checkbox_interactions_and_draw_only_alpha(self):
        main = MAIN.read_text()
        check_row = extract_fun_body(main, "CheckRow", marker="private fun ")
        self.assertIn("val source = remember { MutableInteractionSource() }", check_row)
        self.assertIn("onClick = if (enabled) ({ onCheckedChange(!checked) }) else null", check_row)
        self.assertIn("interactionSource = source,\n        highlighted = checked", check_row)
        self.assertEqual(check_row.count("Modifier.toggleable("), 0)
        self.assertEqual(check_row.count(".clickable("), 2)  # browse link + checkbox target
        self.assertIn('onClickLabel = "浏览所在目录", onClick = onBrowse', check_row)
        self.assertIn("role = Role.Checkbox", check_row)
        row = extract_fun_body(main, "StaticRow", marker="private fun ")
        self.assertIn("val source = interactionSource ?: remember { MutableInteractionSource() }", row)
        self.assertIn("if (onClick != null || interactionSource != null)", row)
        self.assertIn("Modifier.pressRebound(source, depth = 0.015f) else Modifier", row)
        mark = extract_fun_body(main, "CheckMark", marker="private fun ")
        self.assertNotIn("val progress by", mark)
        self.assertIn('"✓",\n            color = GoldLight,', mark)
        self.assertNotIn("GoldLight.copy(alpha = progress", mark)
        layer = extract_kotlin_block(mark, "Modifier.graphicsLayer {")
        self.assertIn("val p = progress.value", layer)
        self.assertIn("alpha = p.coerceIn(0f, 1f)", layer)
        self.assertIn("val scale = 0.55f + 0.45f * p", layer)
        self.assertEqual(mark.count("progress.value"), 2)
        self.assertIn("animationSpec = if (reduceMotion) snap() else CheckSpring", mark)

    def test_round19_motion_policy_and_exact_counter_settlement(self):
        main = MAIN.read_text()
        top = extract_fun_body(main, "TopBar", marker="private fun ")
        self.assertIn("val reduceMotion = mochiReduceMotion()", top)
        self.assertIn("animationSpec = if (reduceMotion) snap() else tween(durationMillis = 240", top)
        self.assertIn("animationSpec = if (reduceMotion) snap() else spring(dampingRatio = 0.5f", top)
        self.assertIn("scaleX = dotScale.value", top)
        self.assertIn(".drawBehind { drawCircle(dot.value) }", top)
        self.assertNotIn(".background(dot)", top)
        log = extract_fun_body(main, "LogCard", marker="private fun ")
        self.assertIn("val reduceMotion = mochiReduceMotion()", log)
        self.assertIn("animationSpec = if (reduceMotion) snap() else spring(dampingRatio = 0.9f", log)
        swap = extract_fun_body(main, "tabSwap", marker="private fun Modifier.")
        self.assertIn("LaunchedEffect(key, reduceMotion)", swap)
        effect = extract_kotlin_block(swap, "LaunchedEffect(")
        self.assertNotIn("mochiReduceMotion()", effect)  # @Composable is not legal in a suspend effect
        self.assertIn("if (reduceMotion)", effect)
        roll = extract_fun_body(main, "rollingCount", marker="private fun ")
        self.assertIn("if (value == target.toFloat()) target else value.toLong().coerceAtLeast(0L)", roll)
        import struct
        def float32(value):
            return struct.unpack("f", struct.pack("f", value))[0]
        for target in (0, 1, 2**24 + 1, 10**12 + 12345, 2**63 - 1):
            settled = float32(target)
            # Model of the settlement guard; Kotlin execution is not available on this host.
            result = target if settled == float32(target) else max(0, int(settled))
            self.assertEqual(result, target)
        self.assertNotEqual(int(float32(2**24 + 1)), 2**24 + 1)

    def test_round20_list_empty_states_filter_reset_and_trash_action_gates(self):
        main = MAIN.read_text()
        selection = extract_fun_body(main, "SelectionDialog", marker="private fun ")
        self.assertIn('if (filter.isNotEmpty())', selection)
        self.assertIn('FlatButton("清除筛选") { changeFilter("") }', selection)
        self.assertIn('ListEmptyState("search", "没有匹配的候选路径"', selection)
        self.assertNotIn("checked.clear()", selection)
        self.assertIn("已勾选项目仍会保留", selection)
        trash = extract_fun_body(main, "TrashDialog", marker="private fun ")
        self.assertIn("if (state.trashItems.isEmpty())", trash)
        self.assertIn('ListEmptyState("archive", "回收站暂无文件"', trash)
        self.assertIn("TrashActionButton(state, restore = true", trash)
        self.assertIn("TrashActionButton(state, restore = false", trash)
        self.assertNotIn("state.trashChecked.any", trash)
        action = extract_fun_body(main, "TrashActionButton", marker="private fun ")
        self.assertIn("derivedStateOf { state.trashChecked.any { it } }", action)
        self.assertIn("enabled = hasSelection && !state.running", action)
        self.assertIn("state.trashSelected(restore)", action)
        folder = extract_fun_body(main, "FolderDialog", marker="private fun ")
        self.assertIn("page != null && page.entries.isEmpty()", folder)
        self.assertIn('if (page.failed) "无法读取目录" else "没有可显示的项目"', folder)
        self.assertIn('page.notice ?: "此目录为空，可以返回上一级或刷新。"', folder)
        empty = extract_fun_body(main, "ListEmptyState", marker="private fun ")
        self.assertIn("TextAlign.Center", empty)
        self.assertIn("GoldIcon(icon)", empty)

    def test_round21_rule_editor_keeps_draft_until_explicit_completion(self):
        main = MAIN.read_text()
        editor = extract_fun_body(main, "ConfigRuleDialog", marker="private fun ")
        self.assertIn("var draft by remember(line) { mutableStateOf(line.value) }", editor)
        self.assertIn("value = draft", editor)
        self.assertIn('onValueChange = { draft = it.replace("\\r", "").replace("\\n", "") }', editor)
        self.assertIn('onDismissRequest = { state.editLine = null }', editor)
        self.assertIn('Text("取消")', editor)
        self.assertIn("val trimmed = draft.trim()", editor)
        self.assertIn("state.editLine === line && state.configName != null", editor)
        self.assertIn("if (!adding && line !in state.configLines) return@MochiButton", editor)
        self.assertEqual(editor.count("line.value ="), 1)
        self.assertNotIn("line.value =", editor.split("val trimmed = draft.trim()")[0])
        self.assertIn("line.value = trimmed", editor)
        self.assertIn('if (trimmed.isEmpty()) state.toast("规则不能为空")', editor)
        dialogs = extract_fun_body(main, "Dialogs", marker="private fun ")
        self.assertIn("state.editLine?.let { line -> ConfigRuleDialog(state, line) }", dialogs)
        self.assertNotIn("state.editLine!!", dialogs)

    def test_round22_new_rules_require_completed_nonempty_draft(self):
        main = MAIN.read_text()
        add = extract_fun_body(main, "addConfigRule")
        self.assertIn("if (configName == null || editLine != null) return", add)
        self.assertIn('editLine = ConfigLine("rule")', add)
        self.assertNotIn("configLines.add", add)
        self.assertNotIn("/storage/emulated/0/", add)
        editor = extract_fun_body(main, "ConfigRuleDialog", marker="private fun ")
        self.assertIn("val adding = remember(line) { line !in state.configLines }", editor)
        self.assertIn('FormDialog(if (adding) "添加规则 / 路径" else "编辑规则"', editor)
        self.assertIn('if (trimmed.isEmpty()) state.toast("规则不能为空")', editor)
        self.assertEqual(editor.count("state.configLines.add("), 1)
        self.assertLess(editor.index("val trimmed = draft.trim()"), editor.index("state.configLines.add("))
        self.assertIn('val lastStructured = state.configLines.indexOfLast { it.kind != "raw" }', editor)
        self.assertIn("if (lastStructured >= 0) lastStructured + 1 else 0", editor)
        # Ordered insertion model: preserve trailing comments and all pre-existing relative order.
        for kinds, expected in (([], 0), (["raw"], 0), (["path", "raw", "raw"], 1),
                                (["raw", "rule", "raw", "path", "raw"], 4)):
            positions = [i for i, kind in enumerate(kinds) if kind != "raw"]
            insert_at = positions[-1] + 1 if positions else 0
            self.assertEqual(insert_at, expected)
            updated = kinds[:insert_at] + ["new"] + kinds[insert_at:]
            self.assertEqual([kind for kind in updated if kind != "new"], kinds)

    def test_round24_animated_text_reports_targets_and_checkmark_is_decorative(self):
        # Source contracts only: actual TalkBack traversal still needs an Android device.
        main = MAIN.read_text()
        target = extract_fun_body(main, "targetText", marker="private fun Modifier.")
        self.assertIn("clearAndSetSemantics { text = AnnotatedString(value) }", target)
        self.assertIn("clearAndSetSemantics", main.split("private fun Modifier.targetText", 1)[1].split("@Composable", 1)[0])
        self.assertIn("import androidx.compose.ui.semantics.text", main)
        note = extract_fun_body(main, "DialogNote", marker="private fun ")
        self.assertIn(".targetText(semanticText)", note)
        self.assertIn("semanticText: String = text", main)

        hero = extract_fun_body(main, "Hero", marker="private fun ")
        self.assertIn("val itemsSemantic = remember(state.totalItems) { \"${state.totalItems} 项\" }", hero)
        self.assertIn("val releasedSemanticText = remember(state.totalBytes) {", hero)
        self.assertIn('"释放 ${AppState.human(state.totalBytes)}"', hero)
        self.assertIn("semanticText = itemsSemantic", hero)
        self.assertIn("semanticText = releasedSemanticText", hero)
        hero_count = extract_fun_body(main, "RollingHeroCount", marker="private fun ")
        self.assertIn("append(items.toString())", hero_count)
        self.assertIn("Modifier.targetText(semanticText)", hero_count)
        released_text = extract_fun_body(main, "RollingReleasedText", marker="private fun ")
        self.assertIn('Text("释放 ${AppState.human(released)}"', released_text)
        self.assertIn("Modifier.targetText(semanticText)", released_text)
        stats = extract_fun_body(main, "StatsRow", marker="private fun ")
        self.assertIn("val totalSemantic = remember(state.totalBytes) { AppState.human(state.totalBytes) }", stats)
        self.assertIn("semanticValue = totalSemantic", stats)
        cell = extract_fun_body(main, "StatCell", marker="private fun ")
        self.assertIn('Box(modifier.targetText("$label $semanticValue"))', cell)
        self.assertIn("Text(value,", cell)

        summary_note = extract_fun_body(main, "RollingSummaryNote", marker="private fun ")
        self.assertIn("if (empty) emptyNote", summary_note)
        self.assertIn("已勾选 $count 项", summary_note)
        self.assertIn("val count = rollingCount(checkedCount.toLong())", summary_note)
        self.assertIn("val rolledTotal = rollingCount(totalBytes)", summary_note)
        for name, empty_target, target_count in (
            ("SelectionSummary", 'if (rows.isEmpty()) "正在扫描…"', "${checked.size}"),
            ("TrashSummary", "if (items.isEmpty()) emptyNote", "$checkedCount"),
        ):
            body = extract_fun_body(main, name, marker="private fun ")
            semantic = extract_kotlin_block(body, "val semanticText = remember")
            self.assertIn(empty_target, semantic)
            self.assertIn(f"已勾选 {target_count} 项", semantic)
            self.assertIn("AppState.human(total)", semantic)
            for intermediate in ("$count", "rolledTotal", "rollingCount("):
                self.assertNotIn(intermediate, semantic)
            self.assertIn("RollingSummaryNote(", body)
            self.assertIn("semanticText = semanticText", body)
            self.assertNotIn("rollingCount(", body)
            self.assertIn("GlassProgressBar(fraction", body)

        mark = extract_fun_body(main, "CheckMark", marker="private fun ")
        self.assertIn(".clearAndSetSemantics { }.then(mark)", mark)
        self.assertIn("Modifier.drawWithCache {", mark)
        self.assertIn('"✓"', mark)
        row = extract_fun_body(main, "CheckRow", marker="private fun ")
        self.assertIn("toggleableState = if (checked) ToggleableState.On else ToggleableState.Off", row)
        self.assertNotIn("clearAndSetSemantics", row)
        self.assertIn('onClickLabel = "浏览所在目录"', row)

    def test_round25_path_browse_reserves_a_separate_touch_target(self):
        main = MAIN.read_text()
        row = extract_fun_body(main, "CheckRow", marker="private fun ")
        link = extract_kotlin_block(row, "if (onBrowse != null)")
        self.assertIn("Modifier.fillMaxWidth().heightIn(min = 48.dp)", link)
        self.assertIn(".clip(RowLinkShape)", link)
        self.assertIn('role = Role.Button, onClickLabel = "浏览所在目录", onClick = onBrowse', link)
        self.assertIn("contentAlignment = Alignment.CenterStart", link)
        self.assertIn(".padding(vertical = 8.dp)", link)
        # Layout reserves the target rather than relying on overlapping touch expansion.
        self.assertLess(link.index("heightIn("), link.index(".clickable("))
        self.assertLess(link.index(".clickable("), link.index(".padding("))
        self.assertIn("Text(displayCandidatePath(path)", link)
        self.assertIn("TextDecoration.Underline", link)
        for removed_behavior in ("onCheckedChange", "toggleable", "pointerInput", "maxLines", "ellipsis"):
            self.assertNotIn(removed_behavior, link)
        self.assertEqual(row.count(".clickable("), 2)
        self.assertEqual(row.count(".toggleable("), 0)
        self.assertIn("onCheckedChange(!checked)", row)
        self.assertIn("interactionSource = source", row)
        static_row = extract_fun_body(main, "StaticRow", marker="private fun ")
        self.assertLess(static_row.index("Text(title,"), static_row.index("pathLink?.invoke()"))
        self.assertLess(static_row.index("pathLink?.invoke()"), static_row.index("trailing?.invoke()"))

    def test_round26_forms_keep_actions_outside_scrollable_content(self):
        main = MAIN.read_text()
        form = extract_fun_body(main, "FormDialog", marker="private fun ")
        self.assertIn("actions: @Composable FlowRowScope.() -> Unit", form)
        self.assertIn("StaticCard(\n            modifier = Modifier.heightIn(max = metrics.maxHeight)", form)
        self.assertIn(".popIn()", form)
        self.assertIn("Modifier.weight(1f, fill = false)", form)
        self.assertIn(".verticalScroll(rememberScrollState(), overscrollEffect = null)", form)
        self.assertIn("content = content", form)
        self.assertIn("content = actions", form)
        self.assertLess(form.index("content = content"), form.index("content = actions"))
        actions_row = extract_kotlin_block(form, "BoxWithConstraints(")
        self.assertNotIn("verticalScroll", actions_row)
        self.assertNotIn("weight(", actions_row)
        self.assertIn(".semantics { heading() }", form)
        self.assertNotIn("requiredHeight", form)
        self.assertNotIn("screenHeightDp", form)

        editor = extract_fun_body(main, "ConfigRuleDialog", marker="private fun ")
        actions = extract_kotlin_block(editor, "actions =")
        self.assertIn('Text("取消")', actions)
        self.assertIn('Text("完成")', actions)
        self.assertIn("line.value = trimmed", actions)
        self.assertNotIn("MochiTextField", actions)
        self.assertIn("MochiTextField", editor.split("    }) {", 1)[1])
        dialogs = extract_fun_body(main, "Dialogs", marker="private fun ")
        command = extract_kotlin_block(dialogs, "if (state.showCmd)")
        command_actions = extract_kotlin_block(command, "actions =")
        self.assertEqual(command_actions.count("state.runCmd()"), 1)
        self.assertIn('Text("取消")', command_actions)
        self.assertNotIn("MochiTextField", command_actions)
        config_menu = extract_kotlin_block(dialogs, "if (state.showConfigMenu)")
        self.assertIn('StaticListDialog("编辑配置文件"', config_menu)
        self.assertIn("LazyColumn(", config_menu)
        self.assertIn('items(names, key = { it }, contentType = { "config" })', config_menu)
        self.assertIn("state.openConfig(name)", config_menu)
        self.assertIn('FlatButton("取消"', config_menu)

    def test_round27_filter_sort_reset_scroll_only_on_user_changes(self):
        main = MAIN.read_text()
        selection = extract_fun_body(main, "SelectionDialog", marker="private fun ")
        self.assertIn("val listState = rememberLazyListState()", selection)
        self.assertIn("state = listState", selection)
        change = extract_kotlin_block(selection, "fun changeFilter(value: String)")
        self.assertIn("if (value.trim() != filter.trim()) listState.requestScrollToItem(0)", change)
        self.assertIn("filter = value", change)
        self.assertIn("onValueChange = { changeFilter(it) }", selection)
        self.assertIn('FlatButton("清除筛选") { changeFilter("") }', selection)
        sort = extract_kotlin_block(selection, 'FlatButton(if (largestFirst) "恢复原序"')
        self.assertIn("largestFirst = !largestFirst", sort)
        self.assertIn("listState.requestScrollToItem(0)", sort)
        self.assertEqual(selection.count("requestScrollToItem(0)"), 2)
        self.assertNotIn("LaunchedEffect", selection)
        self.assertNotIn("animateScrollToItem", selection)
        # Selection/browse updates must not reset the anchor or clear the query.
        items = selection.split('items(visibleRows, key = { it.rowId }', 1)[1].split('if (rows.isNotEmpty() && visibleRows.isEmpty())', 1)[0]
        for forbidden in ("requestScrollToItem", "changeFilter", "filter =", "checked.clear()"):
            self.assertNotIn(forbidden, items)
        self.assertIn("if (value) batch.checked[item.rowId] = item", items)
        self.assertIn("state.browse(item.path)", items)

    def test_round28_fields_keep_visible_labels_and_rule_errors_preserve_draft(self):
        main = MAIN.read_text()
        selection = extract_fun_body(main, "SelectionDialog", marker="private fun ")
        self.assertIn('DialogNote("筛选路径")', selection)
        self.assertLess(selection.index('DialogNote("筛选路径")'), selection.index('value = filter'))
        self.assertIn('placeholder = "按路径筛选"', selection)
        dialogs = extract_fun_body(main, "Dialogs", marker="private fun ")
        command = extract_kotlin_block(dialogs, "if (state.showCmd)")
        self.assertIn('Text("ROOT 命令"', command)
        self.assertIn('supportingText = "以 ROOT 权限直接执行，输出写入执行日志。"', command)
        self.assertLess(command.index('Text("ROOT 命令"'), command.index('value = state.cmdText'))
        editor = extract_fun_body(main, "ConfigRuleDialog", marker="private fun ")
        self.assertIn('Text("规则 / 路径"', editor)
        self.assertIn('supportingText = "格式：源路径|目标路径；名单类填写单个路径"', editor)
        self.assertIn("var attempted by remember(line) { mutableStateOf(false) }", editor)
        self.assertIn('val ruleError = if (attempted && draft.isBlank()) "规则不能为空" else null', editor)
        self.assertIn("error = ruleError", editor)
        actions = extract_kotlin_block(editor, "actions =")
        self.assertLess(actions.index("attempted = true"), actions.index("val trimmed = draft.trim()"))
        self.assertIn('if (trimmed.isEmpty()) state.toast("规则不能为空")', actions)
        self.assertIn("else if (state.editLine === line && state.configName != null)", actions)
        self.assertNotIn("draft =", actions)
        self.assertNotIn('state.editLine = null', actions.split("attempted = true", 1)[1].split("else if", 1)[0])
        # Never replace native text editing semantics with the animated-text helper.
        for body in (selection, command, editor):
            self.assertNotIn("clearAndSetSemantics", body)
            self.assertNotIn(".targetText(", body)

    def test_round30_root_detection_is_single_flight_and_recovers(self):
        main = MAIN.read_text()
        self.assertIn("private val rootCheckBusy = AtomicBoolean(false)", main)
        check = extract_fun_body(main, "checkRoot")
        self.assertIn("if (!rootCheckBusy.compareAndSet(false, true)) return", check)
        self.assertLess(check.index("compareAndSet(false, true)"), check.index("rootOk = null"))
        self.assertLess(check.index("compareAndSet(false, true)"), check.index("Thread({"))
        self.assertIn("val ok = try { RootShell.hasRoot() } catch (_: Exception) { false }", check)
        self.assertIn('}, "adgod-root-check").start()', check)
        callback = extract_kotlin_block(check, "activity.runOnUiThread")
        self.assertLess(callback.index("rootOk = ok"), callback.index("rootCheckBusy.set(false)"))
        self.assertLess(callback.index("rootCheckBusy.set(false)"), callback.index("log("))
        failure = check.split("catch (_: RuntimeException)", 1)[1]
        self.assertIn("rootOk = false", failure)
        self.assertIn("rootCheckBusy.set(false)", failure)
        self.assertIn('toast("无法启动 ROOT 检测，请重试")', failure)
        self.assertEqual(check.count("RootShell.hasRoot()"), 1)
        self.assertEqual(check.count("rootCheckBusy.set(false)"), 2)
        top = extract_fun_body(main, "TopBar", marker="private fun ")
        self.assertIn("enabled = state.rootOk != null", top)
        self.assertIn('if (state.rootOk == null) "ROOT 状态：$label，请稍候"', top)
        self.assertIn('else "ROOT 状态：$label，点击重新检测"', top)
        self.assertIn("state.checkRoot()", top)
        require = extract_fun_body(main, "requireRoot")
        self.assertIn("checkRoot()", require)

    def test_round31_busy_commands_preserve_dialog_and_draft(self):
        main = MAIN.read_text()
        run = extract_fun_body(main, "runCmd")
        close = run.index("showCmd = false")
        for guard in ("if (!guardIdle()) return", 'if (cmd.isEmpty())', "if (!requireRoot()) return"):
            self.assertLess(run.index(guard), close)
        self.assertLess(close, run.index('runAsync("自定义命令"'))
        self.assertIn("countStats = false", run)
        self.assertIn("RootShell.run(cmd, 120000L)", run)
        self.assertNotIn("cmdText =", run)
        dialogs = extract_fun_body(main, "Dialogs", marker="private fun ")
        command = extract_kotlin_block(dialogs, "if (state.showCmd)")
        actions = extract_kotlin_block(command, "actions =")
        self.assertIn("enabled = !state.running && state.cmdText.isNotBlank()", actions)
        self.assertIn("onClick = { state.runCmd() }", actions)
        self.assertIn('onClick = { state.showCmd = false }', actions)
        self.assertIn('Text("取消")', actions)
        self.assertIn("if (state.running)", command)
        self.assertIn("草稿保留，任务结束后可执行", command)
        self.assertIn("onValueChange = { state.cmdText = it }", command)
        self.assertNotIn("LaunchedEffect", command)

    def test_round32_scan_wait_state_does_not_promise_cancellation_or_fake_progress(self):
        main = MAIN.read_text()
        selection = extract_fun_body(main, "SelectionDialog", marker="private fun ")
        pending = extract_kotlin_block(selection, 'item(key = "scanning", contentType = "pending")')
        self.assertIn('ListEmptyState("search", "正在扫描候选文件"', pending)
        self.assertIn("只生成候选清单，不删除文件", pending)
        self.assertIn("关闭窗口不会中断扫描", pending)
        self.assertIn("会放弃本次勾选结果", pending)
        self.assertIn("progressBarRangeInfo = ProgressBarRangeInfo.Indeterminate", pending)
        self.assertIn(".statusPulse().clip(CircleShape).background(Cyan)", pending)
        self.assertNotIn("GlassProgressBar", pending)
        self.assertNotIn("animateFloat", pending)
        self.assertIn('FlatButton(if (rows.isEmpty()) "关闭窗口" else "取消"', selection)
        dismiss = extract_fun_body(main, "dismissSelection")
        self.assertIn("selection = null", dismiss)
        self.assertNotIn("running = false", dismiss)
        self.assertNotIn("kill", dismiss)
        finish = extract_fun_body(main, "finishScan")
        self.assertIn("val active = selection === batch", finish)
        self.assertIn("if (active)", finish)
        self.assertIn('else "已退出勾选"', finish)
        pulse = extract_fun_body(main, "statusPulse", marker="private fun Modifier.")
        self.assertLess(pulse.index("if (mochiReduceMotion()) return this"), pulse.index("rememberInfiniteTransition"))

    def test_round33_directory_display_escapes_controls_without_changing_identity(self):
        main = MAIN.read_text()
        folder = extract_fun_body(main, "FolderDialog", marker="private fun ")
        self.assertIn("Text(displayCandidatePath(directory.path), color = Cyan", folder)
        self.assertIn("title = displayCandidatePath(entry.name)", folder)
        self.assertIn("items(page.entries, key = { it.name }, contentType = { it.type })", folder)
        self.assertNotIn("Text(directory.path,", folder)
        self.assertNotIn("title = entry.name,", folder)
        self.assertNotIn("key = { displayCandidatePath", folder)
        self.assertIn("navigate(File(directory, entry.name))", folder)
        self.assertIn("entry.name !in sizes", folder)
        self.assertIn("sizes[entry.name]", folder)
        self.assertIn("entry.name == page.focus", folder)
        self.assertIn("val listState = rememberLazyListState(visit.index, visit.offset)", folder)
        self.assertIn("visit.index = listState.firstVisibleItemIndex", folder)
        self.assertIn("visit.offset = listState.firstVisibleItemScrollOffset", folder)
        self.assertIn("RootDirectory.read(visit.target)", folder)
        self.assertIn("RootDirectory.sizes(page.directory, batch)", folder)
        for forbidden in ("File(directory, displayCandidatePath", "File(displayCandidatePath", "entry.copy("):
            self.assertNotIn(forbidden, folder)

    def test_round35_literal_fields_disable_automatic_text_mutation(self):
        main = MAIN.read_text()
        self.assertIn("import androidx.compose.foundation.text.KeyboardOptions", main)
        self.assertIn("import androidx.compose.ui.text.input.KeyboardCapitalization", main)
        options = main.split("private val LiteralInputOptions = KeyboardOptions(", 1)[1].split("\n)", 1)[0]
        self.assertIn("capitalization = KeyboardCapitalization.None", options)
        self.assertIn("autoCorrectEnabled = false", options)
        self.assertNotIn("KeyboardType.Ascii", options)
        self.assertNotIn("KeyboardType.Number", options)
        self.assertNotIn("imeAction", options)
        fields = main.split("MochiTextField(")[1:]
        self.assertEqual(len(fields), 6)
        for field in fields:
            arguments_before_value = field.split("value =", 1)[0]
            self.assertIn("keyboardOptions = LiteralInputOptions", arguments_before_value)
        self.assertEqual(main.count("keyboardOptions = LiteralInputOptions"), len(fields))
        dialogs = extract_fun_body(main, "Dialogs", marker="private fun ")
        command = extract_kotlin_block(dialogs, "if (state.showCmd)")
        self.assertIn("singleLine = false", command)
        self.assertIn("maxLines = 4", command)
        self.assertNotIn("keyboardActions", command)
        self.assertNotIn("ImeAction.Go", command)
        self.assertIn("onClick = { state.runCmd() }", command)
        self.assertIn("onValueChange = { state.configText = it }", dialogs)
        self.assertIn("onValueChange = { line.value = it }", dialogs)

    def test_round36_busy_task_actions_are_disabled_without_losing_guards(self):
        main = MAIN.read_text()
        hero = extract_fun_body(main, "Hero", marker="private fun ")
        self.assertIn("enabled = !state.running", hero)
        self.assertIn('Text(if (state.running) "执行中…" else "开始一键清理")', hero)
        self.assertIn("state.confirmAll()", hero)
        task = extract_fun_body(main, "TaskRow", marker="private fun ")
        self.assertEqual(task.count("enabled = !state.running"), 2)
        self.assertRegex(task, r'FlatButton\(if \(analysis\) "处理" else "选择",[\s\S]*?enabled = !state.running\)')
        self.assertRegex(task, r'FlatButton\(if \(analysis\) "分析" else "清理",[\s\S]*?enabled = !state.running\)')
        self.assertIn("state.runTask(id, title, select = true)", task)
        self.assertIn("state.runTask(id, title)", task)
        for name in ("confirmAll", "runTask", "runAsync"):
            body = extract_fun_body(main, name)
            self.assertIn("if (!guardIdle()) return", body)
        log = extract_fun_body(main, "LogCard", marker="private fun ")
        self.assertNotIn("enabled = !state.running", log)
        self.assertIn('FlatButton("复制最近"', log)

    def test_round37_directory_failures_recover_without_swallowing_cancellation(self):
        main = MAIN.read_text()
        self.assertIn("import kotlinx.coroutines.CancellationException", main)
        folder = extract_fun_body(main, "FolderDialog", marker="private fun ")
        effect = extract_kotlin_block(folder, "LaunchedEffect(visit)")
        self.assertEqual(effect.count("catch (cancel: CancellationException)"), 2)
        self.assertEqual(effect.count("throw cancel"), 2)
        self.assertEqual(effect.count("catch (_: Exception)"), 2)
        self.assertNotIn("catch (_: Throwable)", effect)
        self.assertNotIn("runCatching", effect)
        self.assertIn('DirectoryListing(visit.target, notice = "目录读取失败，请检查 ROOT 授权后刷新。", failed = true)', effect)
        self.assertLess(effect.index("DirectoryListing(visit.target"), effect.index("listing = page"))
        self.assertIn("batch.associateWith { null }", effect)
        self.assertIn("sizes.putAll(measured)", effect)
        self.assertLess(effect.index("batch.associateWith { null }"), effect.index("sizes.putAll(measured)"))
        for part in effect.split("catch (cancel: CancellationException)")[1:]:
            cancel_body = part.split("catch (_: Exception)", 1)[0]
            self.assertIn("throw cancel", cancel_body)
        self.assertIn('FlatButton("刷新", Modifier.weight(1f), enabled = page != null)', folder)
        self.assertIn("visits[visits.lastIndex] = FolderVisit(visit.target)", folder)
        self.assertIn('page.notice ?: "此目录为空，可以返回上一级或刷新。"', folder)

    def test_round38_directory_errors_are_not_presented_as_successful_empty_folders(self):
        directory = (REPO / "app/src/com/adgod/app/RootDirectory.kt").read_text()
        self.assertIn("val failed: Boolean = false", directory)
        self.assertIn("if (failure != null) return DirectoryListing(target, notice = failure, failed = true)", directory)
        self.assertIn("return DirectoryListing(directory, entries, focus, notice)", directory)
        self.assertIn('incomplete -> "目录读取不完整，部分项目可能未显示"', directory)
        folder = extract_fun_body(MAIN.read_text(), "FolderDialog", marker="private fun ")
        self.assertIn('notice = "目录读取失败，请检查 ROOT 授权后刷新。", failed = true', folder)
        self.assertIn('if (page.failed) "alert-circle" else "folder"', folder)
        self.assertIn('if (page.failed) "无法读取目录" else "没有可显示的项目"', folder)
        self.assertIn('page.notice ?: "此目录为空，可以返回上一级或刷新。"', folder)
        self.assertNotIn('notice.contains(', folder)
        self.assertNotIn('notice.startsWith(', folder)
        self.assertIn('FlatButton("刷新", Modifier.weight(1f), enabled = page != null)', folder)
        self.assertIn("if (page != null && page.entries.isEmpty())", folder)
        self.assertIn("if (page != null) items(page.entries", folder)

    def test_round39_topbar_has_reserved_touch_height_and_single_status_label(self):
        top = extract_fun_body(MAIN.read_text(), "TopBar", marker="private fun ")
        self.assertIn("Modifier.tabSwap(state.tab).semantics { heading() }", top)
        self.assertIn("horizontalArrangement = Arrangement.spacedBy(12.dp)", top)
        pill = top[top.index("val pill = remember"):]
        self.assertIn("Modifier.heightIn(min = 48.dp).clip(CircleShape)", pill)
        self.assertLess(pill.index("heightIn(min = 48.dp)"), pill.index(".clickable("))
        self.assertIn('contentDescription = if (state.rootOk == null) "ROOT 状态：$label，请稍候"', pill)
        self.assertIn('else "ROOT 状态：$label，点击重新检测"', pill)
        self.assertRegex(pill, r'Text\(label, style = MochiTheme\.textStyles\.footnote,\s+modifier = Modifier\.clearAndSetSemantics \{ \}\)')
        self.assertIn("enabled = state.rootOk != null", pill)
        self.assertIn("state.checkRoot()", pill)
        self.assertEqual(pill.count(".clickable("), 1)
        self.assertIn('onClickLabel = "重新检测 ROOT 权限"', pill)
        self.assertNotIn("requiredHeight", pill)
        self.assertIn(".pressRebound(pill, depth = 0.04f)", pill)
        self.assertIn("interactionSource = pill", pill)

    def test_round40_stats_reflow_uses_available_width_and_system_font_scale(self):
        main = MAIN.read_text()
        stats = extract_fun_body(main, "StatsRow", marker="private fun ")
        self.assertIn("val fontScale = LocalDensity.current.fontScale", stats)
        self.assertIn("BoxWithConstraints(Modifier.fillMaxWidth().enterRise(1, intro))", stats)
        self.assertIn("maxWidth >= 110.dp * fontScale * 3 + 20.dp", stats)
        self.assertIn("3 else 1", stats)
        self.assertIn("FlowRow(", stats)
        self.assertIn("maxItemsInEachRow = columns", stats)
        self.assertIn("verticalArrangement = Arrangement.spacedBy(10.dp)", stats)
        self.assertEqual(stats.count("Modifier.weight(1f)"), 3)
        self.assertIn("val totalSemantic = remember(state.totalBytes) { AppState.human(state.totalBytes) }", stats)
        self.assertIn("semanticValue = totalSemantic", stats)
        self.assertNotIn("screenWidthDp", stats)
        cell = extract_fun_body(main, "StatCell", marker="private fun ")
        for block in (stats, cell):
            self.assertNotIn("maxLines = 1", block)
            self.assertNotIn("TextOverflow.Ellipsis", block)
            self.assertNotIn("fontSize =", block)
            self.assertNotIn(".height(", block)
        # Layout policy arithmetic only; this is not Compose measurement execution.
        for width, scale, columns in ((288, 1, 1), (350, 1, 3), (349, 1, 1),
                                      (400, 1.5, 1), (515, 1.5, 3), (700, 2, 3)):
            with self.subTest(width=width, scale=scale):
                self.assertEqual(3 if width >= 110 * scale * 3 + 20 else 1, columns)

    def test_round41_topbar_reflows_without_replacing_status_controls(self):
        top = extract_fun_body(MAIN.read_text(), "TopBar", marker="private fun ")
        self.assertIn("BoxWithConstraints(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 12.dp))", top)
        self.assertIn("val fontScale = LocalDensity.current.fontScale", top)
        self.assertIn("maxItemsInEachRow = if (maxWidth >= 320.dp * fontScale) 2 else 1", top)
        self.assertIn("verticalArrangement = Arrangement.spacedBy(8.dp)", top)
        self.assertIn("Column(Modifier.weight(1f).align(Alignment.CenterVertically))", top)
        self.assertEqual(top.count("val pill = remember"), 1)
        self.assertEqual(top.count("state.checkRoot()"), 1)
        self.assertEqual(top.count("label = \"rootDot\""), 1)
        self.assertIn("if (reduceMotion) snap()", top)
        for hidden in ("maxLines = 1", "fontSize =", "TextOverflow.Ellipsis", "screenWidthDp"):
            self.assertNotIn(hidden, top)
        # Independent width-budget model, not runtime layout or focus testing.
        for width, scale, expected in ((280, 1, 1), (320, 1, 2), (319, 1, 1),
                                       (400, 1.5, 1), (480, 1.5, 2), (640, 2, 2)):
            with self.subTest(width=width, scale=scale):
                self.assertEqual(2 if width >= 320 * scale else 1, expected)

    def test_round42_bulk_selection_only_changes_current_filter_results(self):
        main = MAIN.read_text()
        selection = extract_fun_body(main, "SelectionDialog", marker="private fun ")
        self.assertIn("SelectionVisibleToggle(state, batch, visibleRows)", selection)
        self.assertIn("FlowRow(", selection)
        self.assertIn("隐藏勾选保留；删除前仍需确认", selection)
        toggle = extract_fun_body(main, "SelectionVisibleToggle", marker="private fun ")
        self.assertIn("remember(batch, visibleRows)", toggle)
        self.assertIn("derivedStateOf { visibleRows.isNotEmpty() && visibleRows.all", toggle)
        self.assertIn('FlatButton(if (allSelected) "取消当前" else "全选当前"', toggle)
        self.assertIn("enabled = visibleRows.isNotEmpty() && !state.running", toggle)
        self.assertIn("if (state.selection !== batch || state.running || visibleRows.isEmpty()) return@FlatButton", toggle)
        self.assertIn("Snapshot.withMutableSnapshot", toggle)
        self.assertIn("val select = !visibleRows.all { it.rowId in batch.checked }", toggle)
        self.assertIn("for (item in visibleRows)", toggle)
        self.assertIn("if (select) batch.checked[item.rowId] = item else batch.checked.remove(item.rowId)", toggle)
        self.assertNotIn(".clear()", toggle)
        self.assertNotIn("deleteSelected", toggle)
        confirm = extract_fun_body(main, "deleteSelected", marker="internal fun ")
        self.assertIn('confirm("二次确认处理勾选项"', confirm)
        self.assertIn("hiddenCount", confirm)
        # Independent identity/scope model; no claim of Kotlin execution.
        def toggle_visible(checked, visible):
            if not visible:
                return checked.copy()
            return checked - set(visible) if all(row in checked for row in visible) else checked | set(visible)
        checked = {99}
        self.assertEqual(toggle_visible(checked, [1, 2]), {1, 2, 99})
        self.assertEqual(toggle_visible({1, 2, 99}, [1, 2]), {99})
        self.assertEqual(toggle_visible({1, 99}, [1, 2]), {1, 2, 99})
        self.assertEqual(toggle_visible(checked, []), checked)
        self.assertEqual(toggle_visible({1, 99}, [2, 1]), {1, 2, 99})
        self.assertEqual(toggle_visible({1, 99}, [2]), {1, 2, 99})  # duplicate paths keep distinct row ids

    def test_round43_directory_loading_is_readonly_indeterminate_and_not_a_row_offset(self):
        main = MAIN.read_text()
        folder = extract_fun_body(main, "FolderDialog", marker="private fun ")
        pending_branch = extract_kotlin_block(folder, "if (page == null) {")
        pending = extract_kotlin_block(pending_branch, 'item(key = "loading", contentType = "pending")')
        self.assertIn('contentDescription = "目录读取进度"', pending)
        self.assertIn("progressBarRangeInfo = ProgressBarRangeInfo.Indeterminate", pending)
        self.assertIn(".statusPulse().clip(CircleShape).background(Cyan)", pending)
        self.assertIn('ListEmptyState("folder-open", "正在读取目录"', pending)
        self.assertIn("仅浏览文件与大小，不修改文件", pending)
        self.assertIn("可以返回或关闭窗口", pending)
        self.assertNotIn("GlassProgressBar", pending)
        self.assertNotIn("RootDirectory", pending)
        self.assertIn("if (page != null) items(page.entries", folder)
        self.assertIn("page.entries.getOrNull(item.index)", folder)
        # The placeholder exists only before page publication, so size lookup remains zero-based.
        self.assertNotIn("item.index -", folder)
        self.assertIn('FlatButton("关闭", Modifier.fillMaxWidth(), onClick = close)', folder)
        self.assertIn('FlatButton("刷新", Modifier.weight(1f), enabled = page != null)', folder)
        pulse = extract_fun_body(main, "statusPulse", marker="private fun Modifier.")
        self.assertLess(pulse.index("if (mochiReduceMotion()) return this"), pulse.index("rememberInfiniteTransition"))

    def test_round44_repeated_actions_and_switches_have_context_without_erasing_native_semantics(self):
        main = MAIN.read_text()
        task = extract_fun_body(main, "TaskRow", marker="private fun ")
        self.assertIn('contentDescription = "$title：选择候选项目"', task)
        self.assertIn('contentDescription = if (analysis) "$title：只分析不删除" else "$title：开始清理"', task)
        self.assertEqual(task.count("enabled = !state.running"), 2)
        settings = extract_fun_body(main, "SettingsPage", marker="private fun ")
        # Round 83 replaced the duplicated contentDescription with the switch's real state;
        # the row already carries the name, so it is announced once.
        self.assertNotIn('contentDescription = "帧时间记录与导出"', settings)
        self.assertIn('stateDescription = if (recording) "已开启" else "已关闭"', settings)
        self.assertIn("onCheckedChange = state::updatePerformanceRecordingEnabled", settings)
        dialogs = extract_fun_body(main, "Dialogs", marker="private fun ")
        self.assertNotIn("contentDescription = line.key", dialogs)
        self.assertIn('stateDescription = if (on) "已开启" else "已关闭"', dialogs)
        self.assertIn('contentDescription = "从草稿移除规则：${displayCandidatePath(line.value)}"', dialogs)
        self.assertIn("onClick = { state.configLines.remove(line) }", dialogs)
        self.assertIn('line.value = if (it) "1" else "0"', dialogs)
        for block in (task, settings, dialogs):
            self.assertNotIn("clearAndSetSemantics", block)
        flat = extract_fun_body(main, "FlatButton", marker="private fun ")
        self.assertIn("role = Role.Button, onClick = onClick", flat)
        self.assertIn("enabled = enabled", flat)

    def test_round45_trash_restore_and_delete_preview_exact_items_and_reject_stale_choices(self):
        main = MAIN.read_text()
        action = extract_fun_body(main, "trashSelected")
        self.assertIn("if (!guardIdle() || !showTrash) return", action)
        self.assertIn('confirm(if (restore) "确认恢复勾选" else "确认永久删除"', action)
        self.assertIn("chosen.fold(BigInteger.ZERO)", action)
        self.assertIn("BigInteger.valueOf(item.first)", action)
        self.assertIn("永久删除不可恢复", action)
        self.assertIn("同名冲突或恢复失败的条目会保留", action)
        self.assertIn("confirmItems = chosen.map { ScanItem(it.first, it.third) }", action)
        callback = action[action.index("val current ="):action.index("confirmItems =")]
        self.assertIn("val current = trashItems.filterIndexed", callback)
        self.assertIn("if (!showTrash || current != chosen)", callback)
        self.assertIn("else if (requireRoot())", callback)
        self.assertIn("startTrashSelected(pairs, restore = restore, count = chosen.size)", callback)
        self.assertEqual(action.count("startTrashSelected("), 1)
        self.assertNotIn("showTrash = false", action[:action.index("confirm(")])
        accept = extract_fun_body(main, "acceptConfirm")
        self.assertLess(accept.index("dismissConfirm(revision)"), accept.index("action?.invoke()"))
        dialogs = extract_fun_body(main, "Dialogs", marker="private fun ")
        self.assertIn('FlatButton("返回检查"', dialogs)
        self.assertIn("state.dismissConfirm(confirmRevision)", dialogs)
        # Independent authorization-snapshot model; production Kotlin is not executed here.
        original = [(1, "private-a", "path"), (2, "private-b", "path")]
        def accepts(opened, current):
            return opened and current == original
        self.assertTrue(accepts(True, original.copy()))
        self.assertFalse(accepts(False, original))
        self.assertFalse(accepts(True, original[:1]))
        self.assertFalse(accepts(True, list(reversed(original))))
        self.assertFalse(accepts(True, [(1, "private-c", "path"), original[1]]))

    def test_round46_confirmation_labels_come_from_explicit_action_not_title_guessing(self):
        main = MAIN.read_text()
        state = main.split("class AppState", 1)[1]
        self.assertIn('var confirmLabel by mutableStateOf("确认执行")\n        private set', state)
        confirm = extract_fun_body(main, "confirm")
        self.assertIn('actionLabel: String = "确认执行"', confirm)
        self.assertIn("confirmLabel = actionLabel", confirm)
        self.assertLess(confirm.index("confirmLabel = actionLabel"), confirm.index("confirmTitle = title"))
        self.assertNotIn("title.contains", confirm)
        self.assertNotIn("title.startsWith", confirm)
        dialogs = extract_fun_body(main, "Dialogs", marker="private fun ")
        self.assertIn("FlatButton(state.confirmLabel, Modifier.weight(1f), destructive = state.confirmDestructive)", dialogs)
        self.assertIn("MochiDialogAction(state.confirmLabel,", dialogs)
        self.assertIn("if (state.confirmDestructive) MochiDialogActionRole.Destructive else MochiDialogActionRole.Primary", dialogs)
        self.assertIn('FlatButton("返回检查"', dialogs)
        self.assertIn('MochiDialogAction("取消", MochiDialogActionRole.Cancel)', dialogs)
        trash = extract_fun_body(main, "trashSelected")
        self.assertIn('actionLabel = if (restore) "恢复勾选项" else "永久删除"', trash)
        all_tasks = extract_fun_body(main, "confirmAll")
        self.assertIn('actionLabel = "继续检查"', all_tasks)
        self.assertIn('actionLabel = "开始清理"', all_tasks)
        delete = extract_fun_body(main, "deleteSelected", marker="internal fun ")
        self.assertIn('actionLabel = "删除勾选项"', delete)
        for label in ("恢复全部", "永久清空", "覆盖配置", "清空日志"):
            self.assertIn(f'actionLabel = "{label}"', main)

    def test_round47_config_footer_reserves_a_full_width_save_action(self):
        main = MAIN.read_text()
        dialogs = extract_fun_body(main, "Dialogs", marker="private fun ")
        footer_start = dialogs.index("val actionFontScale = LocalDensity.current.fontScale")
        footer = extract_kotlin_block(dialogs[footer_start:], "BoxWithConstraints(")
        self.assertIn("Modifier.fillMaxWidth().padding(horizontal = 10.dp, vertical = 8.dp)", footer)
        self.assertIn("maxItemsInEachRow = if (boxMaxWidth >= 240.dp * actionFontScale) 2 else 1", footer)
        self.assertIn('MochiButton(onClick = { state.saveConfig() },\n                        modifier = Modifier.fillMaxWidth()) { Text("保存") }', footer)
        secondary = extract_kotlin_block(footer, "FlowRow(")
        self.assertIn("state.resetConfig()", secondary)
        self.assertIn("state.editLine = null; state.configName = null", secondary)
        self.assertNotIn("state.saveConfig()", secondary)
        self.assertEqual(secondary.count("Modifier.weight(1f)"), 2)
        self.assertNotIn("verticalScroll", footer)
        self.assertNotIn("LazyColumn", footer)
        self.assertNotIn("MochiTextField", footer)
        self.assertNotIn("fontSize =", footer)
        self.assertLess(dialogs.index("if (state.configRawMode) {\n                MochiTextField"), footer_start)
        # Independent content-width budget, not Compose or keyboard layout execution.
        for width, scale, expected in ((200, 1, 1), (240, 1, 2), (300, 1.5, 1), (360, 1.5, 2)):
            with self.subTest(width=width, scale=scale):
                self.assertEqual(2 if width >= 240 * scale else 1, expected)

    def test_round48_candidate_controls_scroll_without_hiding_summary_or_final_actions(self):
        selection = extract_fun_body(MAIN.read_text(), "SelectionDialog", marker="private fun ")
        lazy = extract_kotlin_block(selection, "LazyColumn(")
        controls = extract_kotlin_block(lazy, 'item(key = "filters", contentType = "controls")')
        for control in ('DialogNote("筛选路径")', 'value = filter',
                        "SelectionCountText(batch, visibleRows", "SelectionVisibleToggle(state, batch, visibleRows)",
                        'FlatButton("清除筛选")', 'FlatButton(if (largestFirst) "恢复原序"'):
            self.assertIn(control, controls)
        self.assertIn("隐藏勾选保留；删除前仍需确认", controls)
        self.assertNotIn("SelectionSummary", lazy)
        self.assertNotIn("SelectionDeleteButton", lazy)
        self.assertLess(selection.index("SelectionSummary(batch, rows)"), selection.index("LazyColumn("))
        self.assertGreater(selection.index("SelectionDeleteButton(state, batch"), selection.index(lazy) + len(lazy))
        self.assertEqual(selection.count("LazyColumn("), 1)
        self.assertNotIn(".verticalScroll(", selection)
        self.assertIn("var filter by remember(batch)", selection)
        self.assertIn("var largestFirst by remember(batch)", selection)
        self.assertIn("val listState = rememberLazyListState()", selection)
        self.assertEqual(selection.count("requestScrollToItem(0)"), 2)
        self.assertIn('items(visibleRows, key = { it.rowId }, contentType = { "scan" })', lazy)
        self.assertNotIn("batch.checked.clear", selection)

    def test_round49_confirmation_warning_scrolls_and_actions_reflow_outside_body(self):
        dialogs = extract_fun_body(MAIN.read_text(), "Dialogs", marker="private fun ")
        confirm = extract_kotlin_block(dialogs, "if (state.confirmTitle != null && state.confirmItems.isNotEmpty())")
        lazy = extract_kotlin_block(confirm, "LazyColumn(")
        self.assertIn('item(key = "warning", contentType = "warning") { DialogNote(state.confirmMsg) }', lazy)
        self.assertLess(lazy.index("DialogNote(state.confirmMsg)"), lazy.index("items(state.confirmItems"))
        self.assertIn('subtitle = "${AppState.human(item.bytes)} · ${item.bytes} 字节"', lazy)
        self.assertIn("title = displayCandidatePath(item.path)", lazy)
        self.assertNotIn("FlatButton", lazy)
        footer = extract_kotlin_block(confirm, "BoxWithConstraints(")
        self.assertIn("maxItemsInEachRow = if (maxWidth >= 260.dp * confirmFontScale) 2 else 1", footer)
        self.assertIn("val confirmFontScale = LocalDensity.current.fontScale", confirm)
        self.assertEqual(footer.count("Modifier.weight(1f)"), 2)
        self.assertIn('FlatButton("返回检查"', footer)
        self.assertIn("FlatButton(state.confirmLabel", footer)
        self.assertIn("state.dismissConfirm(confirmRevision)", footer)
        self.assertIn("state.acceptConfirm(confirmRevision)", footer)
        self.assertNotIn("verticalScroll", footer)
        self.assertGreater(confirm.index(footer), confirm.index(lazy) + len(lazy))
        self.assertEqual(confirm.count("DialogNote(state.confirmMsg)"), 1)

    def test_round50_trash_bulk_selection_is_explicit_scoped_and_never_executes_tasks(self):
        main = MAIN.read_text()
        trash = extract_fun_body(main, "TrashDialog", marker="private fun ")
        lazy = extract_kotlin_block(trash, "LazyColumn(")
        controls = extract_kotlin_block(lazy, 'item(key = "selection", contentType = "controls")')
        self.assertIn("TrashSelectionToggle(state)", controls)
        self.assertIn("恢复或永久删除前仍会显示确认清单", controls)
        self.assertIn('items(state.trashItems.size, key = { it }, contentType = { "trash" })', lazy)
        toggle = extract_fun_body(main, "TrashSelectionToggle", marker="private fun ")
        self.assertIn("derivedStateOf", toggle)
        self.assertIn('FlatButton(if (allSelected) "取消全选" else "全选清单"', toggle)
        self.assertIn("enabled = !state.running && state.trashItems.isNotEmpty()", toggle)
        self.assertIn("if (!state.showTrash || state.running || state.trashItems.isEmpty()) return@FlatButton", toggle)
        self.assertIn("Snapshot.withMutableSnapshot", toggle)
        self.assertIn("for (i in state.trashItems.indices) state.trashChecked[i] = select", toggle)
        for forbidden in ("RootShell", "trashSelected(", "runAsync", "showTrash =", ".clear()"):
            self.assertNotIn(forbidden, toggle)
        opened = extract_fun_body(main, "openTrash")
        self.assertIn("repeat(items.size) { trashChecked.add(false) }", opened)
        # Independent list model; same original path may occupy separate index identities.
        def toggle_all(values):
            return [not all(values)] * len(values) if values else []
        for before, after in (([], []), ([False], [True]), ([True], [False]),
                              ([True, False, True], [True] * 3), ([True] * 3, [False] * 3)):
            self.assertEqual(toggle_all(before), after)

    def test_round51_trash_footer_separates_cancel_and_reflows_final_actions(self):
        main = MAIN.read_text()
        trash = extract_fun_body(main, "TrashDialog", marker="private fun ")
        lazy = extract_kotlin_block(trash, "LazyColumn(")
        footer = extract_kotlin_block(trash, "BoxWithConstraints(")
        actions = extract_kotlin_block(footer, "FlowRow(")
        self.assertIn("val trashFontScale = LocalDensity.current.fontScale", trash)
        self.assertIn("maxItemsInEachRow = if (boxMaxWidth >= 260.dp * trashFontScale) 2 else 1", actions)
        self.assertEqual(actions.count("TrashActionButton("), 2)
        self.assertIn("restore = true, modifier = Modifier.weight(1f)", actions)
        self.assertIn("restore = false, modifier = Modifier.weight(1f)", actions)
        self.assertNotIn('FlatButton("取消"', actions)
        self.assertIn('FlatButton("取消", Modifier.fillMaxWidth()) { state.showTrash = false }', footer)
        self.assertGreater(trash.index(footer), trash.index(lazy) + len(lazy))
        self.assertNotIn("TrashActionButton", lazy)
        for forbidden in ("verticalScroll", "LazyColumn", "fontSize =", "RootShell", "startTrashSelected"):
            self.assertNotIn(forbidden, footer)
        action = extract_fun_body(main, "TrashActionButton", marker="private fun ")
        self.assertIn("enabled = hasSelection && !state.running", action)
        self.assertIn("state.trashSelected(restore)", action)
        # Independent width budget, not an actual Compose measurement test.
        for width, scale, expected in ((200, 1, 1), (259, 1, 1), (260, 1, 2),
                                       (320, 1.5, 1), (390, 1.5, 2), (520, 2, 2)):
            with self.subTest(width=width, scale=scale):
                self.assertEqual(2 if width >= 260 * scale else 1, expected)

    def test_round52_summary_aggregates_are_snapshot_derived_not_animation_frame_work(self):
        main = MAIN.read_text()
        selection = extract_fun_body(main, "SelectionSummary", marker="private fun ")
        total = extract_kotlin_block(selection, "val total by remember(batch)")
        fraction = extract_kotlin_block(selection, "val fraction by remember(batch, rows)")
        for block in (total, fraction):
            self.assertIn("derivedStateOf", block)
            self.assertIn("checked.values", block)
        self.assertIn("Cleaner.saturatingAdd(sum, item.bytes)", total)
        self.assertIn("checked.size.toFloat() / rows.size", fraction)
        self.assertIn("remember(rows) { rows.sumOf { it.bytes.toDouble() } }", selection)
        # Every selection-wide walk is cached; the rolling values only feed display text.
        remaining = selection.replace(total, "").replace(fraction, "")
        self.assertNotIn("checked.values", remaining)
        self.assertIn("GlassProgressBar(fraction", remaining)
        self.assertIn("AppState.human(total)", remaining)

        trash = extract_fun_body(main, "TrashSummary", marker="private fun ")
        for declaration, walk in (
            ("total", "items.indices.fold(0L)"),
            ("checkedCount", "items.indices.count"),
            ("allBytes", "state.trashItems.sumOf"),
            ("selectedBytes", "items.indices.sumOf"),
        ):
            block = extract_kotlin_block(trash, f"val {declaration} by remember(state)")
            self.assertIn("derivedStateOf", block)
            self.assertIn(walk, block)
            trash = trash.replace(block, "")
        self.assertNotRegex(trash, r"items\.indices\.(?:fold|count|sumOf)")
        self.assertIn("selectedBytes / allBytes", trash)
        self.assertIn("checkedCount.toFloat() / items.size", trash)
        self.assertIn("AppState.human(total)", trash)
        self.assertNotIn("batch.checked.clear", selection)
        self.assertNotIn("state.trashChecked.clear", trash)
        # Static cache/dependency contract only: this does not measure Compose recompositions.
        state = main.split("class AppState", 1)[1]
        self.assertIn("val trashItems = mutableStateListOf<Triple<Long, String, String>>()", state)
        self.assertIn("val trashChecked = mutableStateListOf<Boolean>()", state)

    def test_round53_candidate_final_actions_reflow_without_losing_cancel_or_confirmation(self):
        main = MAIN.read_text()
        dialog = extract_fun_body(main, "SelectionDialog", marker="private fun ")
        lazy = extract_kotlin_block(dialog, "LazyColumn(")
        footer = extract_kotlin_block(dialog, "BoxWithConstraints(")
        actions = extract_kotlin_block(footer, "FlowRow(")
        self.assertIn("val selectionFontScale = LocalDensity.current.fontScale", dialog)
        self.assertIn("maxItemsInEachRow = if (maxWidth >= 260.dp * selectionFontScale) 2 else 1", actions)
        self.assertIn('FlatButton(if (rows.isEmpty()) "关闭窗口" else "取消", Modifier.weight(1f))', actions)
        self.assertIn("state.dismissSelection(batch)", actions)
        self.assertIn("SelectionDeleteButton(state, batch, visibleRows, Modifier.weight(1f))", actions)
        self.assertEqual(footer.count("SelectionDeleteButton("), 1)
        self.assertGreater(dialog.index(footer), dialog.index(lazy) + len(lazy))
        for forbidden in ("LazyColumn", "verticalScroll", "fontSize =", "RootShell", "deleteSelected("):
            self.assertNotIn(forbidden, footer)
        action = extract_fun_body(main, "SelectionDeleteButton", marker="private fun ")
        self.assertIn("state.deleteSelected(batch, visibleRows)", action)
        self.assertIn("enabled = batch.checked.isNotEmpty()", action)
        # Independent width budget; not an emulator layout test.
        for width, scale, columns in ((200, 1, 1), (259, 1, 1), (260, 1, 2),
                                       (320, 1.5, 1), (390, 1.5, 2), (520, 2, 2)):
            self.assertEqual(2 if width >= 260 * scale else 1, columns)

    def test_round54_busy_checklists_disable_native_toggles_and_reject_stale_callbacks(self):
        main = MAIN.read_text()
        row = extract_fun_body(main, "CheckRow", marker="private fun ")
        self.assertIn("enabled: Boolean = true", row)
        self.assertIn("enabled = enabled", row)
        self.assertIn("role = Role.Checkbox", row)
        self.assertNotIn("clearAndSetSemantics", row)
        selection = extract_fun_body(main, "SelectionDialog", marker="private fun ")
        self.assertIn("checked = checked, enabled = !state.running", selection)
        guard = "if (state.selection !== batch || state.running) return@CheckRow"
        self.assertLess(selection.index(guard), selection.index("if (value) batch.checked"))
        action = extract_fun_body(main, "SelectionDeleteButton", marker="private fun ")
        self.assertIn("enabled = batch.checked.isNotEmpty() && !state.running", action)
        self.assertIn("state.deleteSelected(batch, visibleRows)", action)
        trash = extract_fun_body(main, "TrashDialog", marker="private fun ")
        self.assertIn("checked = checked, enabled = !state.running", trash)
        callback = trash[trash.index("return@CheckRow") - 180:trash.index("state.trashChecked[i] = it")]
        self.assertIn("!state.showTrash || state.running", callback)
        self.assertIn("state.trashItems.getOrNull(i) != item", callback)
        self.assertIn('FlatButton("取消", Modifier.fillMaxWidth()) { state.showTrash = false }', trash)
        self.assertIn("state.dismissSelection(batch)", selection)
        # Disabled UI is not the authorization boundary; event-time guards remain.
        delete = extract_fun_body(main, "deleteSelected", marker="internal fun ")
        self.assertIn("if (selection !== batch || running) return", delete)
        self.assertIn("current != chosen", delete)

    def test_round55_log_export_exposes_progress_result_and_retry_without_losing_single_flight(self):
        main = MAIN.read_text()
        self.assertIn("var exportInProgress by mutableStateOf(false)\n        private set", main)
        self.assertIn("var exportStatus by mutableStateOf<String?>(null)\n        private set", main)
        export = extract_fun_body(main, "exportLog")
        self.assertLess(export.index("exportBusy.compareAndSet(false, true)"), export.index("exportInProgress = true"))
        self.assertLess(export.index("exportInProgress = true"), export.index("Thread"))
        self.assertIn("exportStatus = null", export)
        cleanup = extract_kotlin_block(export, "finally")
        self.assertIn("exportFile?.delete()", cleanup)
        release = extract_kotlin_block(cleanup, "activity.runOnUiThread")
        self.assertIn("exportInProgress = false", release)
        self.assertIn("exportBusy.set(false)", release)
        self.assertLess(cleanup.index("exportFile?.delete()"), cleanup.index("activity.runOnUiThread"))
        self.assertIn('exportStatus = "已导出到 Download/adgod.log"', export)
        self.assertIn('exportStatus = "导出失败，请检查 ROOT 权限后重试"', export)
        self.assertIn('exportStatus = "导出失败，请重试"', export)
        start_failure = extract_kotlin_block(export, "catch (_: RuntimeException)")
        self.assertIn("exportInProgress = false", start_failure)
        self.assertIn("exportBusy.set(false)", start_failure)
        self.assertIn("exportStatus =", start_failure)
        settings = extract_fun_body(main, "SettingsPage", marker="private fun ")
        start = settings.index('MochiListRow(title = "导出日志到 Download"')
        row = settings[start:settings.index('MochiListRow(title = "清空执行日志"', start)]
        self.assertIn("enabled = !state.exportInProgress", row)
        self.assertIn('if (state.exportInProgress) "正在导出，请稍候…"', row)
        self.assertIn("state.exportStatus", row)
        self.assertIn("ProgressBarRangeInfo.Indeterminate", row)
        self.assertIn("state.exportLog()", row)
        self.assertNotIn("state.running", row)
        self.assertNotIn("requestFocus", row)
        # Wiring/lifecycle contract; no Android thread scheduling or root IO runs in this test.

    def test_round56_full_log_load_settles_errors_and_offers_an_idle_only_refresh(self):
        main = MAIN.read_text()
        self.assertIn("var fullLogLoading by mutableStateOf(false)\n        private set", main)
        opened = extract_fun_body(main, "openFullLog")
        self.assertIn("if (fullLogLoading && textDialogTitle == FULL_LOG_TITLE) return", opened)
        self.assertLess(opened.index("fullLogLoading = true"), opened.index("Thread({"))
        self.assertIn('append("读取日志失败，请点刷新重试。")', opened)
        self.assertNotIn("catch (_: Throwable) {}", opened)
        publish = extract_kotlin_block(opened, "activity.runOnUiThread")
        self.assertIn("if (seq == fullLogSeq && textDialogTitle == FULL_LOG_TITLE)", publish)
        self.assertIn("textDialogAnnotated = annotated", publish)
        self.assertIn("fullLogLoading = false", publish)
        start_failure = extract_kotlin_block(opened, "catch (_: RuntimeException)")
        self.assertIn("fullLogLoading = false", start_failure)
        self.assertIn("textDialogAnnotated = buildAnnotatedString", start_failure)
        dialogs = extract_fun_body(main, "Dialogs", marker="private fun ")
        start = dialogs.index("state.textDialogTitle?.takeUnless")
        dialog = extract_kotlin_block(dialogs[start:], "?.let { title ->")
        loading = extract_kotlin_block(dialog, "if (state.fullLogLoading)")
        self.assertIn("ProgressBarRangeInfo.Indeterminate", loading)
        self.assertIn(".statusPulse()", loading)
        self.assertIn("不会修改或清空日志", loading)
        self.assertIn("LogText(state, state.textDialogAnnotated", dialog)
        self.assertIn('FlatButton("刷新", Modifier.weight(1f), enabled = !state.fullLogLoading)', dialog)
        self.assertIn("state.openFullLog()", dialog)
        self.assertIn('FlatButton("关闭", Modifier.weight(1f)) { state.textDialogTitle = null }', dialog)
        # Request-sequence acceptance examples, not Android scheduling execution.
        accepts = lambda request, current, title: request == current and title == "full"
        self.assertTrue(accepts(4, 4, "full"))
        self.assertFalse(accepts(4, 5, "full"))
        self.assertFalse(accepts(4, 4, None))
        self.assertFalse(accepts(4, 4, "rules"))

    def test_round57_log_preview_declares_its_limit_without_limiting_export(self):
        main = MAIN.read_text()
        preview = extract_fun_body(main, "fullLogText")
        self.assertIn("LogTail.read(logFile)", preview)
        self.assertIn("本窗口仅预览最近 20 万字符", preview)
        self.assertIn("导出日志到 Download", preview)
        self.assertIn("全部本地记录", preview)
        self.assertIn("logText", preview)
        self.assertIn("frameMetricsRecorder.formatForExport()", preview)
        self.assertIn('private const val FULL_LOG_TITLE = "日志预览（本地保存）"', main)
        settings = extract_fun_body(main, "SettingsPage", marker="private fun ")
        self.assertIn('title = "查看日志预览"', settings)
        self.assertIn('subtitle = "最近 20 万字符；全部本地记录可导出"', settings)
        self.assertNotIn('subtitle = "本地日志全部记录，含每次删除明细"', settings)
        export = extract_fun_body(main, "exportLog")
        self.assertIn("logFile.readText()", export)
        self.assertNotIn("takeLast", export)
        self.assertNotIn("fullLogText()", export)
        self.assertIn("RootShell.quote(source.absolutePath)", export)

    def test_round58_log_preview_reads_a_bounded_utf8_tail_without_splitting_surrogates(self):
        main = MAIN.read_text()
        preview = extract_fun_body(main, "fullLogText")
        locked = extract_kotlin_block(preview, 'synchronized(this)')
        self.assertIn('LogTail.read(logFile).ifBlank { "暂无日志" }', locked)
        reader = (REPO / 'app/src/com/adgod/app/LogTail.java').read_text()
        for token in ('MAX_CHARS = 200000', 'MAX_BYTES = MAX_CHARS * 4 + 4',
                      'new RandomAccessFile(file, "r")', 'input.seek(offset)',
                      'input.readFully(bytes)', '(bytes[from] & 0xC0) == 0x80',
                      'Character.isLowSurrogate(text.charAt(start))'):
            self.assertIn(token, reader)
        self.assertNotIn('logFile.readText()', preview)
        self.assertNotIn('readBytes()', preview)
        self.assertIn('else "暂无日志"', preview)
        self.assertIn('本窗口仅预览最近 20 万字符', preview)
        self.assertIn('} catch (t: Throwable) { "读取日志失败：${t.message}" }', main)
        export = extract_fun_body(main, "exportLog")
        self.assertIn('logFile.readText()', export)
        self.assertNotIn('maxBytes', export)
        # Unicode, long-line, read-failure and small-heap behavior now execute
        # this exact production Java reader in test_core_logic.py.

    def test_round59_clear_log_invalidates_preview_only_after_successful_disk_clear(self):
        main = MAIN.read_text()
        clear = extract_fun_body(main, "clearLog")
        self.assertIn('logFile.writeText("")', clear)
        failure = extract_kotlin_block(clear, "catch (_: Exception)")
        self.assertIn('toast("清空日志失败，请重试")', failure)
        self.assertIn("return", failure)
        self.assertLess(clear.index('logFile.writeText("")'), clear.index("logGeneration++"))
        self.assertLess(clear.index("catch (_: Exception)"), clear.index("fullLogSeq++"))
        self.assertIn("fullLogLoading = false", clear)
        preview = extract_kotlin_block(clear, "if (textDialogTitle == FULL_LOG_TITLE)")
        self.assertIn("textDialogAnnotated = buildAnnotatedString", preview)
        self.assertIn("日志已清空", preview)
        self.assertNotRegex(preview, r"textDialogTitle\s*=(?!=)")
        self.assertIn("frameMetricsRecorder.clear()", clear)
        self.assertNotIn("exportBusy", clear)
        self.assertNotIn("exportStatus", clear)
        opened = extract_fun_body(main, "openFullLog")
        self.assertIn("seq == fullLogSeq", opened)
        # Clearing bumps the request generation even when the preview was closed.
        self.assertLess(clear.index("fullLogSeq++"), clear.index("if (textDialogTitle"))

    def test_round60_recent_log_actions_describe_scope_and_keep_reading_available(self):
        main = MAIN.read_text()
        card = extract_fun_body(main, "LogCard", marker="private fun ")
        self.assertIn("最近 ${lines.size} 行", card)
        self.assertIn("仅显示与复制最近记录；清空会删除全部本地日志", card)
        footer = extract_kotlin_block(card[card.index('Text("仅显示与复制最近记录'):], "FlowRow(")
        self.assertIn('FlatButton("复制最近"', footer)
        self.assertIn("state.copyLog()", footer)
        self.assertIn('FlatButton("日志预览"', footer)
        self.assertIn("state.openFullLog()", footer)
        self.assertIn('FlatButton("清空全部"', footer)
        self.assertIn("state.confirmClearLog()", footer)
        self.assertNotIn("state.clearLog()", footer)
        self.assertNotIn("state.running", card)
        self.assertIn("Arrangement.spacedBy(8.dp)", footer)
        self.assertNotIn("Modifier.weight", footer)
        copy = extract_fun_body(main, "copyLog")
        self.assertIn('logLines.joinToString("\\n")', copy)
        self.assertIn("已复制最近 ${logLines.size} 行", copy)
        self.assertNotIn("fullLogText()", copy)
        self.assertIn("if (reduceMotion) snap()", card)

    def test_round61_task_rows_reserve_text_width_and_keep_one_set_of_actions(self):
        main = MAIN.read_text()
        task = extract_fun_body(main, "TaskRow", marker="private fun ")
        self.assertIn("val taskFontScale = LocalDensity.current.fontScale", task)
        surface = extract_kotlin_block(task, "BoxWithConstraints(")
        self.assertIn(".rowSurface(null)", surface)
        layout = extract_kotlin_block(surface, "FlowRow(")
        self.assertIn("maxItemsInEachRow = if (maxWidth >= 400.dp * taskFontScale) 2 else 1", layout)
        self.assertIn("GoldIcon(taskIcon(id))", layout)
        self.assertIn("Text(title,", layout)
        self.assertIn("Text(desc,", layout)
        self.assertIn("Column(Modifier.weight(1f)", layout)
        self.assertEqual(task.count("state.runTask(id, title, select = true)"), 1)
        self.assertEqual(task.count("state.runTask(id, title)"), 1)
        self.assertEqual(task.count("enabled = !state.running"), 2)
        for forbidden in ("TextOverflow.Ellipsis", "maxLines =", "fontSize =", "animateContentSize", "StaticRow("):
            self.assertNotIn(forbidden, task)
        self.assertIn("if (selectable)", task)
        self.assertIn("if (analysis || !selectable)", task)
        self.assertIn("$title：只分析不删除", task)
        for width, scale, columns in ((280, 1, 1), (399, 1, 1), (400, 1, 2),
                                       (600, 1.5, 2), (500, 2, 1), (800, 2, 2)):
            self.assertEqual(2 if width >= 400 * scale else 1, columns)

    def test_round62_config_mode_toolbar_reflows_without_saving_or_resetting_drafts(self):
        dialogs = extract_fun_body(MAIN.read_text(), "Dialogs", marker="private fun ")
        start = dialogs.index("val configFontScale = LocalDensity.current.fontScale")
        toolbar = extract_kotlin_block(dialogs[start:], "BoxWithConstraints(")
        flow = extract_kotlin_block(toolbar, "FlowRow(")
        self.assertIn("maxItemsInEachRow = if (maxWidth >= 320.dp * configFontScale) 2 else 1", flow)
        self.assertIn("state.parseConfig()", flow)
        self.assertIn("state.configText = state.serializeConfig()", flow)
        self.assertIn("state.configRawMode = !state.configRawMode", flow)
        self.assertEqual(flow.count("MochiButton("), 1)
        self.assertIn('Text(if (state.configRawMode) "切换到结构化" else "切换到原文")', flow)
        self.assertIn("minHeight = 48.dp", flow)
        self.assertEqual(flow.count("Modifier.weight(1f)"), 2)
        for forbidden in ("state.saveConfig()", "state.resetConfig()", "configName = null", "maxLines =", "fontSize ="):
            self.assertNotIn(forbidden, flow)
        self.assertIn("if (state.configRawMode)", dialogs[dialogs.index(toolbar) + len(toolbar):])
        for width, scale, expected in ((280, 1, 1), (320, 1, 2), (400, 1.5, 1), (480, 1.5, 2)):
            self.assertEqual(2 if width >= 320 * scale else 1, expected)

    def test_round63_config_parameters_use_full_width_without_mutating_literal_input(self):
        dialogs = extract_fun_body(MAIN.read_text(), "Dialogs", marker="private fun ")
        param = extract_kotlin_block(dialogs, '"param" -> Column(')
        self.assertIn("Modifier.fillMaxWidth().rowSurface(null).padding(12.dp)", param)
        self.assertIn("Text(line.key,", param)
        self.assertIn("if (line.note.isNotEmpty())", param)
        self.assertIn("Text(line.note,", param)
        self.assertLess(param.index("Text(line.key,"), param.index("MochiTextField("))
        self.assertIn("keyboardOptions = LiteralInputOptions", param)
        self.assertIn("value = line.value", param)
        self.assertIn("onValueChange = { line.value = it }", param)
        self.assertIn("modifier = Modifier.fillMaxWidth()", param)
        self.assertEqual(param.count("MochiTextField("), 1)
        for forbidden in ("fillMaxWidth(0.30f)", "RootEnv", "saveConfig", "trim()", "toInt", "fontSize =", "maxLines ="):
            self.assertNotIn(forbidden, param)
        self.assertNotIn("fillMaxWidth(0.30f)", dialogs)
        self.assertIn("items(visibleLines, key = { it.rowId }, contentType = { it.kind })", dialogs)

    def test_round64_rule_cards_show_full_rules_and_separate_draft_actions(self):
        dialogs = extract_fun_body(MAIN.read_text(), "Dialogs", marker="private fun ")
        rule = extract_kotlin_block(dialogs, '"rule", "path" -> Column(')
        self.assertIn("Modifier.fillMaxWidth().rowSurface(null).padding(12.dp)", rule)
        self.assertIn("Text(displayCandidatePath(line.value)", rule)
        self.assertIn("仅修改草稿，保存后生效；不会删除磁盘文件", rule)
        actions = extract_kotlin_block(rule, "FlowRow(")
        self.assertIn("state.editLine = line", actions)
        self.assertIn("state.configLines.remove(line)", actions)
        self.assertIn('Text("编辑规则")', actions)
        self.assertIn('Text("移除规则")', actions)
        self.assertIn('contentDescription = "编辑规则：${displayCandidatePath(line.value)}"', actions)
        self.assertIn('contentDescription = "从草稿移除规则：${displayCandidatePath(line.value)}"', actions)
        self.assertEqual(rule.count("state.editLine = line"), 1)
        self.assertEqual(rule.count("state.configLines.remove(line)"), 1)
        self.assertEqual(actions.count("minHeight = 48.dp"), 2)
        for forbidden in ("state.saveConfig()", "RootShell", "RootEnv", "File(", "maxLines =", "TextOverflow", "Modifier.weight"):
            self.assertNotIn(forbidden, rule)

    def test_round83_rows_with_switches_announce_real_state_once(self):
        """R83 (D/H): a row whose only control is a switch must expose one action whose name
        comes from the visible row text and whose state comes from the real boolean —
        not a second copy of the name, and not a click on the row as well."""
        main = MAIN.read_text()
        settings = extract_fun_body(main, "SettingsPage", marker="private fun ")
        perf = extract_kotlin_block(settings, 'item(key = "performance")')
        dialogs = extract_fun_body(main, "Dialogs", marker="private fun ")
        config = dialogs[dialogs.index('"switch" -> StaticRow('):]
        config = config[: config.index('"param" -> Column(')]

        for name, block, title in (
            ("performance", perf, '"帧时间记录与导出"'),
            ("config", config, "line.key"),
        ):
            with self.subTest(row=name):
                # Exactly one control, exactly one way to change the value.
                self.assertEqual(block.count("MochiSwitch("), 1)
                self.assertEqual(block.count("onCheckedChange ="), 1)
                # The row itself is not a second action.
                self.assertNotIn("onClick =", block)
                self.assertNotIn(".clickable(", block)
                self.assertNotIn(".toggleable(", block)
                # No extra focus node and no wiping of the switch's native semantics.
                for forbidden in (".focusable(", ".focusTarget(", "clearAndSetSemantics"):
                    self.assertNotIn(forbidden, block)
                # The switch does not repeat the row's own name as a description.
                self.assertNotIn("contentDescription =", block)
                # The visible text is still there (not deleted to silence duplication).
                self.assertIn("title =", block)

                # State description is derived from the same boolean the switch is drawn from.
                checked = re.search(r"checked = (\w+),", block)
                self.assertIsNotNone(checked, block)
                state = re.search(
                    r'stateDescription = if \((\w+)\) "已开启" else "已关闭"', block)
                self.assertIsNotNone(state, block)
                self.assertEqual(state.group(1), checked.group(1))
                self.assertEqual(block.count("stateDescription ="), 1)

        # The switch's checked source is the real app value / the real draft value.
        self.assertIn("val recording = state.performanceRecordingEnabled", perf)
        self.assertIn("checked = recording,", perf)
        self.assertIn("onCheckedChange = state::updatePerformanceRecordingEnabled", perf)
        self.assertIn("val on = line.value == \"1\"", config)
        self.assertIn("checked = on,", config)
        self.assertIn('line.value = if (it) "1" else "0"', config)

        # The config editor row merges its title/description with the single switch so a
        # screen reader reaches one node, and adds nothing else to the row.
        self.assertIn("Modifier.semantics(mergeDescendants = true) {}", config)
        self.assertNotIn("mergeDescendants = true) {\n", config)
        self.assertIn("title = line.key,", config)
        self.assertIn("subtitle = line.note,", config)
        # The performance row still describes what the switch does.
        self.assertIn('"已启用：记录帧时间、掉帧位置和玻璃表面类型，并纳入日志导出"', perf)
        self.assertIn('"已关闭：暂停性能记录，并从日志导出中排除"', perf)

    def test_round84_dialog_height_follows_real_window_not_a_fixed_640dp(self):
        """R84 (D/H): a list dialog must be bounded by the real window, not a hard 640dp.

        Element-margin budget borrowed from GitHub Primer Dialog.module.css:139
        `max-height: calc(100dvh - 64px)` plus its short-window step at 242-245
        (`@media (max-height: 280px)` -> `calc(100dvh - 12px)`); the 640dp content
        ceiling stays, so a taller window does not stretch the card further.
        """
        main = MAIN.read_text()
        metrics = extract_fun_body(main, "dialogMetricsOf", marker="private fun ")

        # 1) The cap is derived from the real window and clamped both ways.
        self.assertIn("val margin = if (windowHeight < 280.dp) 12.dp else 64.dp", metrics)
        self.assertIn(
            "val maxHeight = (windowHeight - margin).coerceAtLeast(1.dp).coerceAtMost(640.dp)", metrics)
        self.assertEqual(metrics.count("640.dp"), 1)
        self.assertNotIn("coerceAtLeast(120.dp)", main)
        self.assertNotIn("dialogMaxHeight", main)
        # Same arithmetic the modifier performs, for the screens we care about. Tiny
        # free-form windows matter: a fixed 120dp floor would put a 120dp card inside a
        # 96dp window, which is exactly the overflow this cap exists to prevent.
        for window, expected in ((96, 84), (120, 108), (132, 120), (240, 228), (280, 216),
                                 (360, 296), (420, 356), (640, 576), (800, 640), (1200, 640)):
            margin = 12 if window < 280 else 64
            self.assertEqual(max(1, min(640, window - margin)), expected)

        # 2) Both dialog shells use the cap and keep their pop-in motion.
        frame = extract_fun_body(main, "DialogFrame", marker="private fun ")
        form = extract_fun_body(main, "FormDialog", marker="private fun ")
        listing = extract_fun_body(main, "StaticListDialog", marker="private fun ")
        self.assertIn("DialogFrame(onDismissRequest) { measured ->", form)
        self.assertIn("DialogFrame(onDismissRequest) { measured ->", listing)
        self.assertIn("val metrics = dialogMetrics(measured)", form)
        self.assertIn("val metrics = dialogMetrics(measured)", listing)
        self.assertIn("Modifier.heightIn(max = metrics.maxHeight)", form)
        self.assertIn("Modifier.fillMaxWidth().heightIn(max = metrics.maxHeight)", listing)
        self.assertIn(".popIn()", form)
        self.assertIn(".popIn()", listing)
        self.assertNotIn(".height(640.dp)", listing)
        self.assertNotIn(".height(640.dp)", main)
        # DialogFrame must not fill the whole window: touch-outside dismissal relies on
        # the system seeing a touch outside the dialog window.
        self.assertIn("BoxWithConstraints(Modifier.fillMaxWidth()", frame)
        self.assertNotIn("fillMaxSize", frame)
        self.assertIn("Dialog(onDismissRequest = onDismissRequest)", frame)

        # 3) Scrollable bodies stop claiming the full remaining space, so a short list
        #    produces a short card instead of a 640dp card with empty space.
        dialogs = extract_fun_body(main, "Dialogs", marker="private fun ")
        bounded = dialogs.count("weight(1f, fill = false)")
        self.assertGreaterEqual(bounded, 7, dialogs.count("weight(1f, fill = false)"))
        self.assertNotIn("Modifier.fillMaxWidth().weight(1f),", dialogs)
        self.assertIn("Modifier.fillMaxWidth().weight(1f, fill = false)", dialogs)
        # Action bars still take their own measured height after the body.
        self.assertIn("FlatButton(state.confirmLabel, Modifier.weight(1f)", dialogs)
        self.assertIn("TrashActionButton(state, restore = true, modifier = Modifier.weight(1f))",
                      extract_fun_body(main, "TrashDialog", marker="private fun "))
        # Fixed-height free-scrolling regions elsewhere are untouched.
        self.assertIn("Modifier.height(logHeight)", main)
        self.assertIn("modifier.fillMaxWidth().height(4.dp)", main)

    def test_round85_dialog_metrics_gradate_header_and_actions_on_tiny_windows(self):
        """R85 (D/H): chrome budget follows fontScale so tiny windows keep the actions.

        Primer Dialog.tsx:283 `MIN_BODY_HEIGHT = 48` is the floor below which it stops
        giving the body space; header/footer are flex-shrink:0. Local equivalents:
        compact under 160dp of body budget and dropping the visual title under 48dp
        while keeping it as paneTitle.
        """
        main = MAIN.read_text()
        metrics = extract_fun_body(main, "dialogMetricsOf", marker="private fun ")
        self.assertIn("private class DialogMetrics(val maxHeight: Dp, val compact: Boolean, val hideTitle: Boolean)",
                      main)
        self.assertIn("val bodyBudget = maxHeight - 132.dp * fontScale", metrics)
        self.assertIn("compact = bodyBudget < 160.dp", metrics)
        self.assertIn("hideTitle = bodyBudget < 48.dp", metrics)

        # Same formula as the composable for a table of windows and font scales.
        def expected(window, scale):
            margin = 12 if window < 280 else 64
            cap = max(1, min(640, window - margin))
            budget = cap - 132 * scale
            return cap, budget < 160, budget < 48

        self.assertEqual(expected(420, 1.0), (356, False, False))
        self.assertEqual(expected(360, 1.0), (296, False, False))
        self.assertEqual(expected(280, 1.0), (216, True, False))
        self.assertEqual(expected(240, 2.0), (228, True, True))
        self.assertEqual(expected(132, 1.0), (120, True, True))
        self.assertEqual(expected(96, 1.0), (84, True, True))

        # Measured height wins over the configured one, but a non-positive measurement
        # falls back to the configuration instead of collapsing the card.
        measured = extract_fun_body(main, "dialogMetrics", marker="private fun ")
        self.assertIn("val configured = LocalConfiguration.current.screenHeightDp.dp", measured)
        self.assertIn("if (measuredHeight > 0.dp) minOf(configured, measuredHeight) else configured",
                      measured)
        self.assertIn("dialogMetricsOf(windowHeight, LocalDensity.current.fontScale)", measured)

        # Title hides only in the extreme tier; paneTitle stays on the card in both shells.
        form = extract_fun_body(main, "FormDialog", marker="private fun ")
        listing = extract_fun_body(main, "StaticListDialog", marker="private fun ")
        for shell in (form, listing):
            self.assertIn("if (!metrics.hideTitle) {", shell)
            self.assertIn("paneTitle = title", shell)
            self.assertIn("maxLines = if (metrics.compact) 1 else Int.MAX_VALUE", shell)
            self.assertIn("overflow = if (metrics.compact) TextOverflow.Ellipsis else TextOverflow.Clip", shell)
        # Compact tier pulls action columns together instead of wrapping into a tall stack.
        self.assertIn("val twoColumnAt = if (metrics.compact) 200.dp else 260.dp", form)
        self.assertIn("maxItemsInEachRow = if (maxWidth >= twoColumnAt * formFontScale) 2 else 1", form)
        self.assertNotIn("260.dp * formFontScale", form)
        # Compact shells also reduce outer vertical padding.
        self.assertIn(".padding(vertical = if (metrics.compact) 6.dp else 12.dp)", form)
        self.assertIn(".padding(if (metrics.compact) 10.dp else 18.dp)", form)
        self.assertIn(".padding(if (metrics.compact) 8.dp else 12.dp)", listing)

    def test_round82_hero_counter_and_unit_share_one_wrapping_text_layout(self):
        main = MAIN.read_text()
        hero = extract_fun_body(main, "Hero", marker="private fun ")
        self.assertIn("val unitStyle = remember(onSurfaceVariant, bodyStyle) {", hero)
        self.assertIn("val bodyStyle = MochiTheme.textStyles.body", hero)
        self.assertIn("bodyStyle.toSpanStyle().copy(color = onSurfaceVariant)", hero)
        counter_owner = extract_fun_body(main, "RollingHeroCount", marker="private fun ")
        counter = extract_kotlin_block(counter_owner, "val countText = buildAnnotatedString")
        self.assertIn("append(items.toString())", counter)
        self.assertIn("pushStyle(unitStyle)", counter)
        self.assertIn('append(" 项")', counter)
        self.assertIn("pop()", counter)
        self.assertLess(counter.index("append(items.toString())"), counter.index("pushStyle(unitStyle)"))
        self.assertIn("BasicText(countText,", counter_owner)
        self.assertIn("val countStyle = remember(onSurface, displayStyle) {", hero)
        self.assertIn("val displayStyle = MochiTheme.textStyles.displayMedium", hero)
        self.assertIn("displayStyle.copy(color = onSurface)", hero)
        self.assertIn("style = countStyle,", counter_owner)
        self.assertNotIn("\n            Text(countText,", counter_owner)
        self.assertIn("Modifier.targetText(semanticText)", counter_owner)
        self.assertNotIn('Text(" 项"', counter_owner)
        self.assertNotIn("verticalAlignment = Alignment.Bottom", counter_owner)
        for forbidden in ("maxLines =", "softWrap = false", "TextOverflow.Ellipsis", "fontSize =", "substring("):
            self.assertNotIn(forbidden, counter_owner)
        self.assertIn("rollingCount(target)", counter_owner)
        self.assertNotIn("rollingCount(", hero)
        self.assertIn("enabled = !state.running", hero)
        self.assertIn("state.confirmAll()", hero)

    def test_round81_rule_disclosure_exposes_real_expanded_state_and_action(self):
        dialogs = extract_fun_body(MAIN.read_text(), "Dialogs", marker="private fun ")
        docs = dialogs[dialogs.index('docs.forEach { (icon, name, desc) ->'):]
        header = extract_kotlin_block(docs, 'item(key = name, contentType = "header")')
        self.assertIn("val expanded = state.ruleDocOpen == name", docs)
        self.assertIn('stateDescription = if (expanded) "已展开" else "已收起"', header)
        self.assertIn('onClickLabel = if (expanded) "收起规则说明" else "展开规则说明"', header)
        self.assertIn('state.ruleDocOpen = if (state.ruleDocOpen == name) null else name', header)
        self.assertNotIn("state.ruleDocOpen = if (expanded)", header)
        self.assertEqual(header.count("onClick ="), 1)
        self.assertIn('item(key = "doc:$name", contentType = "body")', docs)
        self.assertIn("if (expanded)", docs)
        self.assertIn("RuleDoc.docFor(name)", docs)
        self.assertNotIn("clearAndSetSemantics", header)
        self.assertNotIn(".clickable(", header)

    def test_round80_interactive_rows_show_focus_without_extra_focus_nodes(self):
        row = extract_fun_body(MAIN.read_text(), "StaticRow", marker="private fun ")
        self.assertIn("val interactive = onClick != null || interactionSource != null", row)
        self.assertIn("val focused = if (interactive) source.collectIsFocusedAsState().value else false", row)
        self.assertIn(".rowSurface(highlighted)", row)
        focus = extract_kotlin_block(row, "val focusRing = remember(focused, density) {")
        self.assertIn("if (!focused) return@drawWithCache onDrawBehind { }", focus)
        self.assertIn("Modifier.drawWithCache {", focus)
        self.assertIn("color = Cyan", focus)
        self.assertIn("val inset = 1.dp.toPx()", focus)
        self.assertIn("val radius = CornerRadius(14.dp.toPx(), 14.dp.toPx())", focus)
        self.assertIn("val stroke = Stroke(width = 2.dp.toPx())", focus)
        self.assertIn("style = stroke", focus)
        self.assertNotIn(".drawBehind {", row)
        self.assertLess(row.index(".rowSurface(highlighted)"), row.index(".then(focusRing)"))
        self.assertLess(row.index(".then(focusRing)"), row.index(".padding(horizontal = 12.dp"))
        self.assertEqual(row.count("Modifier.clickable("), 1)
        for forbidden in (".focusable(", "onKeyEvent", "clearAndSetSemantics", "rememberInfiniteTransition"):
            self.assertNotIn(forbidden, row)
        check = extract_fun_body(MAIN.read_text(), "CheckRow", marker="private fun ")
        self.assertIn("interactionSource = source", check)
        self.assertIn(".clickable(enabled = enabled, role = Role.Checkbox,", check)

    def test_round79_readonly_rows_keep_context_and_native_click_action_labels(self):
        main = MAIN.read_text()
        row = extract_fun_body(main, "StaticRow", marker="private fun ")
        self.assertIn("onClickLabel: String? = null", row)
        self.assertIn("role = Role.Button, onClickLabel = onClickLabel, onClick = onClick", row)
        self.assertNotIn("clearAndSetSemantics", row)
        folder = extract_fun_body(main, "FolderDialog", marker="private fun ")
        self.assertIn("val entryPath = File(directory, entry.name).path", folder)
        self.assertIn('contentDescription = "${displayCandidatePath(entryPath)} · $kind · $size"', folder)
        self.assertIn('onClickLabel = if (entry.isDirectory) "进入文件夹" else null', folder)
        self.assertIn("onClick = if (entry.isDirectory) ({ navigate(File(directory, entry.name)) }) else null", folder)
        self.assertIn("if (visits.last() !== visit) return", folder)
        self.assertNotIn("clearAndSetSemantics", folder)
        picker = extract_fun_body(main, "LogPathsDialog", marker="private fun ")
        self.assertIn('onClickLabel = "只读浏览路径或所在目录"', picker)
        self.assertIn("if (state.logBrowsePaths === paths) state.browse(path)", picker)

    def test_round78_trash_results_settle_busy_state_without_reopening_after_navigation(self):
        main = MAIN.read_text()
        opened = extract_fun_body(main, "openTrash")
        self.assertIn("val request = ++trashOpenRevision", opened)
        self.assertIn("private var trashOpenRevision = 0L", main)
        callback = extract_kotlin_block(opened, "activity.runOnUiThread")
        guard = "if (request != trashOpenRevision) return@runOnUiThread"
        self.assertLess(callback.index("running = false"), callback.index(guard))
        self.assertLess(callback.index("trashLoading = false"), callback.index(guard))
        self.assertLess(callback.index(guard), callback.index("trashItems.clear()"))
        failure = extract_kotlin_block(opened, "catch (t: Throwable)")
        self.assertIn(guard, failure)
        switch = extract_fun_body(main, "switchTab")
        self.assertLess(switch.index("tab == index) return"), switch.index("trashOpenRevision++"))
        self.assertNotIn("running = false", switch)
        close = extract_fun_body(main, "close")
        self.assertIn("trashOpenRevision++", close)
        self.assertIn("frameMetricsRecorder.close()", close)
        self.assertIn("trashLoading = false", opened)

    def test_round77_trash_load_shows_local_wait_and_recovers_thread_start_failure(self):
        main = MAIN.read_text()
        for declaration in ('var trashLoading by mutableStateOf(false)',
                            'var trashLoadError by mutableStateOf<String?>(null)'):
            self.assertIn(declaration + '\n        private set', main)
        opened = extract_fun_body(main, "openTrash")
        self.assertLess(opened.index("if (running || !requireRoot()) return"), opened.index("trashLoading = true"))
        self.assertLess(opened.index("trashLoadError = null"), opened.index("Thread"))
        self.assertIn('}, "adgod-trash-list").start()', opened)
        failure = extract_kotlin_block(opened, 'catch (_: RuntimeException)')
        self.assertIn("running = false", failure)
        self.assertIn("trashLoading = false", failure)
        self.assertIn('trashLoadError = "无法启动回收站读取，点此重试"', failure)
        self.assertIn('trashLoadError = "回收站清单读取失败或不完整，点此重试"', opened)
        callback = extract_kotlin_block(opened, "activity.runOnUiThread")
        self.assertIn("trashLoading = false", callback)
        self.assertLess(callback.index("invalidProtocol"), callback.index("trashItems.clear()"))
        self.assertEqual(opened.count("showTrash = true"), 1)
        settings = extract_fun_body(main, "SettingsPage", marker="private fun ")
        start = settings.index('MochiListRow(title = "查看回收站内容"')
        row = settings[start:settings.index('MochiListRow(title = "恢复回收站全部"', start)]
        self.assertIn('if (state.trashLoading) "正在读取回收站，请稍候…"', row)
        self.assertIn("state.trashLoadError", row)
        self.assertIn("enabled = !state.running", row)
        self.assertIn("ProgressBarRangeInfo.Indeterminate", row)
        self.assertEqual(row.count("state.openTrash()"), 1)
        self.assertNotIn("loading = true", row)

    def test_round76_log_path_filter_is_literal_and_rejects_closed_snapshot_callbacks(self):
        picker = extract_fun_body(MAIN.read_text(), "LogPathsDialog", marker="private fun ")
        self.assertIn('var filter by remember(paths) { mutableStateOf("") }', picker)
        self.assertIn("val visiblePaths = remember(paths, filter)", picker)
        self.assertIn("paths.filter { it.contains(filter, ignoreCase = true) }", picker)
        change = extract_kotlin_block(picker, "fun changeFilter(value: String)")
        self.assertIn("if (value != filter) listState.requestScrollToItem(0)", change)
        self.assertIn("filter = value", change)
        lazy = extract_kotlin_block(picker, "LazyColumn(")
        controls = extract_kotlin_block(lazy, 'item(key = "filter", contentType = "controls")')
        self.assertIn('DialogNote("筛选日志路径")', controls)
        self.assertIn("keyboardOptions = LiteralInputOptions", controls)
        self.assertIn("onValueChange = { changeFilter(it) }", controls)
        self.assertIn('FlatButton("清除筛选") { changeFilter("") }', controls)
        self.assertIn("显示 ${visiblePaths.size} / ${paths.size} 条路径", controls)
        self.assertIn("没有匹配的日志路径", lazy)
        self.assertIn('items(visiblePaths, key = { it }, contentType = { "log-path" })', lazy)
        self.assertIn("if (state.logBrowsePaths === paths) state.browse(path)", lazy)
        dismiss = extract_kotlin_block(picker, "fun dismiss()")
        self.assertIn("if (state.logBrowsePaths === paths) state.logBrowsePaths = null", dismiss)
        self.assertEqual(picker.count("LazyColumn("), 1)
        self.assertNotIn(".verticalScroll(", picker)
        self.assertNotIn(".trim()", picker)
        self.assertNotIn("LaunchedEffect", picker)
        self.assertGreater(picker.index('FlatButton("关闭"'), picker.index(lazy) + len(lazy))

    def test_round75_log_paths_have_an_explicit_lazy_readonly_browser(self):
        main = MAIN.read_text()
        opened = extract_fun_body(main, "openLogPaths", marker="internal fun ")
        self.assertIn('text.getStringAnnotations("path", 0, text.length)', opened)
        self.assertIn(".map { it.item }.distinct()", opened)
        for forbidden in ("RootShell", "readText", "displayCandidatePath", "trim()"):
            self.assertNotIn(forbidden, opened)
        card = extract_fun_body(main, "LogCard", marker="private fun ")
        self.assertIn('FlatButton("浏览路径") { state.openLogPaths(text) }', card)
        dialogs = extract_fun_body(main, "Dialogs", marker="private fun ")
        self.assertIn("state.openLogPaths(state.textDialogAnnotated)", dialogs)
        self.assertIn('FlatButton("浏览路径", Modifier.fillMaxWidth(), enabled = !state.fullLogLoading)', dialogs)
        self.assertLess(dialogs.index("LogPathsDialog(state, paths)"), dialogs.index("FolderDialog(target)"))
        picker = extract_fun_body(main, "LogPathsDialog", marker="private fun ")
        lazy = extract_kotlin_block(picker, "LazyColumn(")
        self.assertIn('items(visiblePaths, key = { it }, contentType = { "log-path" })', lazy)
        self.assertIn("title = displayCandidatePath(path)", lazy)
        self.assertIn("if (state.logBrowsePaths === paths) state.browse(path)", lazy)
        self.assertIn("当前预览没有可浏览路径", lazy)
        self.assertIn("state.logBrowsePaths = null", picker)
        for forbidden in ("RootShell", "deleteSelected", "runAsync", "running", ".targetText("):
            self.assertNotIn(forbidden, picker)
        log = extract_fun_body(main, "LogText", marker="private fun ")
        self.assertEqual(log.count("BasicText("), 1)
        self.assertIn("detectTapGestures", log)
        self.assertIn("logBrowsePaths = null", extract_fun_body(main, "switchTab"))

    def test_round74_button_hit_target_is_not_scaled_and_focus_is_visible(self):
        button = extract_fun_body(MAIN.read_text(), "FlatButton", marker="private fun ")
        click = button.index(".clickable(")
        layer = button.index(".graphicsLayer {")
        self.assertLess(click, layer)
        self.assertNotIn("graphicsLayer", button[:click])
        self.assertIn("modifier.sizeIn(minWidth = 48.dp, minHeight = 48.dp)", button)
        self.assertIn("propagateMinConstraints = true", button)
        self.assertIn("val focused by source.collectIsFocusedAsState()", button)
        self.assertIn("if (!enabled || !focused) return@drawWithCache onDrawBehind { }", button[:layer])
        self.assertIn("val stroke = Stroke(width = 2.dp.toPx())", button[:layer])
        self.assertIn("style = stroke", button[:layer])
        self.assertIn("val scale = if (enabled) 1f - 0.06f * press.value else 1f", button)
        self.assertIn("if (enabled) press.value else 0f", button)
        self.assertEqual(button.count(".clickable("), 1)
        self.assertEqual(button.count(".graphicsLayer {"), 1)
        self.assertNotIn(".focusable(", button)
        self.assertNotIn("clearAndSetSemantics", button)
        self.assertIn("role = Role.Button, onClick = onClick", button)

    def test_round73_confirmation_tone_is_explicit_and_does_not_change_authorization(self):
        main = MAIN.read_text()
        self.assertIn("var confirmDestructive by mutableStateOf(false)\n        private set", main)
        confirm = extract_fun_body(main, "confirm")
        self.assertIn("destructive: Boolean = false", confirm)
        self.assertIn("confirmDestructive = destructive", confirm)
        self.assertLess(confirm.index("confirmDestructive = destructive"), confirm.index("confirmTitle = title"))
        self.assertNotIn("title.contains", confirm)
        dialogs = extract_fun_body(main, "Dialogs", marker="private fun ")
        self.assertIn("destructive = state.confirmDestructive", dialogs)
        self.assertIn("if (state.confirmDestructive) MochiDialogActionRole.Destructive else MochiDialogActionRole.Primary", dialogs)
        self.assertEqual(dialogs.count("state.acceptConfirm(confirmRevision)"), 2)
        self.assertIn('MochiDialogAction("取消", MochiDialogActionRole.Cancel)', dialogs)
        for name, marker in (("deleteSelected", "internal fun "), ("confirmClearLog", "fun ")):
            self.assertIn("destructive = true", extract_fun_body(main, name, marker=marker))
        trash = extract_fun_body(main, "trashSelected")
        self.assertIn("destructive = !restore", trash)
        all_tasks = extract_fun_body(main, "confirmAll")
        self.assertIn('actionLabel = "继续检查")', all_tasks)
        self.assertIn('actionLabel = "开始清理", destructive = true)', all_tasks)
        accept = extract_fun_body(main, "acceptConfirm")
        self.assertIn("revision != confirmRevision", accept)
        self.assertLess(accept.index("dismissConfirm(revision)"), accept.index("action?.invoke()"))
        self.assertNotIn("confirmDestructive", accept)

    def test_round72_destructive_entry_points_have_explicit_tone_and_keep_confirmation(self):
        main = MAIN.read_text()
        button = extract_fun_body(main, "FlatButton", marker="private fun ")
        self.assertIn("destructive: Boolean = false", button)
        self.assertIn("val backgroundColor = if (destructive) MochiTheme.colorScheme.error else Gold", button)
        self.assertIn("val contentColor = if (destructive) MochiTheme.colorScheme.error else GoldLight", button)
        self.assertIn("backgroundColor.copy(alpha = 0.14f + 0.18f * amount)", button)
        self.assertIn("if (enabled) contentColor else contentColor.copy(alpha = 0.45f)", button)
        self.assertIn("enabled = enabled", button)
        self.assertIn("role = Role.Button, onClick = onClick", button)
        delete = extract_fun_body(main, "SelectionDeleteButton", marker="private fun ")
        self.assertIn("destructive = true", delete)
        self.assertIn("state.deleteSelected(batch, visibleRows)", delete)
        trash = extract_fun_body(main, "TrashActionButton", marker="private fun ")
        self.assertIn("destructive = !restore", trash)
        self.assertIn("state.trashSelected(restore)", trash)
        card = extract_fun_body(main, "LogCard", marker="private fun ")
        self.assertIn('FlatButton("清空全部", destructive = true) { state.confirmClearLog() }', card)
        self.assertNotIn("state.clearLog()", card)
        for action in (delete, trash, card):
            self.assertNotIn("RootShell.run", action)
        self.assertNotIn("rememberInfiniteTransition", button)

    def test_round70_directory_navigation_reflows_separately_from_close(self):
        folder = extract_fun_body(MAIN.read_text(), "FolderDialog", marker="private fun ")
        lazy = extract_kotlin_block(folder, "LazyColumn(")
        footer = extract_kotlin_block(folder, "BoxWithConstraints(")
        actions = extract_kotlin_block(footer, "FlowRow(")
        self.assertIn("val folderFontScale = LocalDensity.current.fontScale", folder)
        self.assertIn("maxItemsInEachRow = if (boxMaxWidth >= 260.dp * folderFontScale) 2 else 1", actions)
        self.assertIn('FlatButton("上一级", Modifier.weight(1f), enabled = parent != null)', actions)
        self.assertIn('FlatButton("刷新", Modifier.weight(1f), enabled = page != null)', actions)
        self.assertIn("if (visits.last() !== visit) return@FlatButton", actions)
        self.assertIn("if (visits.last() === visit) visits[visits.lastIndex] = FolderVisit(visit.target)", actions)
        self.assertIn("if (visits.size > 1) back()", actions)
        self.assertNotIn('FlatButton("关闭"', actions)
        self.assertIn('FlatButton("关闭", Modifier.fillMaxWidth(), onClick = close)', footer)
        self.assertGreater(folder.index(footer), folder.index(lazy) + len(lazy))
        self.assertEqual(footer.count("onClick = close"), 1)
        self.assertNotIn("verticalScroll", footer)
        self.assertNotIn("RootShell", footer)
        self.assertNotIn("fontSize", footer)
        self.assertIn("rememberLazyListState(visit.index, visit.offset)", folder)

    def test_round69_root_settings_waits_in_place_and_reports_actual_result(self):
        main = MAIN.read_text()
        settings = extract_fun_body(main, "SettingsPage", marker="private fun ")
        start = settings.index('MochiListRow(title = "重新检测 ROOT"')
        row = settings[start:settings.index('item(key = "schedule")', start)]
        self.assertIn("subtitle = when (state.rootOk)", row)
        for message in ("已获得 ROOT 权限，可重新检测", "未获得 ROOT 权限，点此重试", "正在检测 ROOT 权限，请稍候…"):
            self.assertIn(message, row)
        self.assertIn("enabled = state.rootOk != null", row)
        self.assertIn("if (state.rootOk == null)", row)
        self.assertIn("progressBarRangeInfo = ProgressBarRangeInfo.Indeterminate", row)
        self.assertEqual(row.count("state.checkRoot()"), 1)
        self.assertNotIn("state.running", row)
        self.assertNotIn("loading = true", row)
        self.assertNotIn("LaunchedEffect", row)
        self.assertNotIn("clearAndSetSemantics", row)
        top = extract_fun_body(main, "TopBar", marker="private fun ")
        self.assertIn("if (state.rootOk == null) progressBarRangeInfo = ProgressBarRangeInfo.Indeterminate", top)
        check = extract_fun_body(main, "checkRoot")
        self.assertIn("rootCheckBusy.compareAndSet(false, true)", check)
        self.assertEqual(check.count("RootShell.hasRoot()"), 1)

    def test_round68_log_header_reflows_and_toggle_exposes_the_target_state(self):
        main = MAIN.read_text()
        card = extract_fun_body(main, "LogCard", marker="private fun ")
        header = extract_kotlin_block(card, "BoxWithConstraints(")
        self.assertIn("maxItemsInEachRow = if (maxWidth >= 360.dp * logFontScale) 2 else 1", header)
        self.assertIn("val logFontScale = LocalDensity.current.fontScale", card)
        self.assertIn("itemVerticalAlignment = Alignment.CenterVertically", header)
        self.assertIn("Text(header,", header)
        self.assertIn(".semantics { heading() }", header)
        self.assertIn('Text("最近 ${lines.size} 行"', header)
        self.assertIn('contentDescription = "$header：调整预览高度"', header)
        self.assertIn('stateDescription = if (state.logExpanded) "已展开" else "已收起"', header)
        self.assertEqual(header.count("state.logExpanded = !state.logExpanded"), 1)
        self.assertEqual(card.count("LogText(state, text"), 1)
        for forbidden in ("maxLines", "fontSize", "clearAndSetSemantics", "requestFocus", "RootShell"):
            self.assertNotIn(forbidden, header)
        self.assertIn("if (reduceMotion) snap() else spring(dampingRatio = 0.9f, stiffness = 320f)", card)
        # Width budget only, not actual Compose measurement.
        for width, scale, columns in ((220, 1, 1), (359, 1, 1), (360, 1, 2),
                                       (400, 1.5, 1), (540, 1.5, 2), (720, 2, 2)):
            self.assertEqual(2 if width >= 360 * scale else 1, columns)

    def test_round67_form_and_log_actions_reflow_outside_scrollable_bodies(self):
        main = MAIN.read_text()
        form = extract_fun_body(main, "FormDialog", marker="private fun ")
        self.assertIn("actions: @Composable FlowRowScope.() -> Unit", form)
        footer = extract_kotlin_block(form, "BoxWithConstraints(")
        actions = footer[footer.index("FlowRow("):]
        self.assertIn("val formFontScale = LocalDensity.current.fontScale", form)
        self.assertIn("val twoColumnAt = if (metrics.compact) 200.dp else 260.dp", form)
        self.assertIn("maxItemsInEachRow = if (maxWidth >= twoColumnAt * formFontScale) 2 else 1", actions)
        self.assertIn("verticalArrangement = Arrangement.spacedBy(8.dp)", actions)
        self.assertEqual(actions.count("content = actions"), 1)
        self.assertGreater(form.index(footer), form.index("content = content"))
        self.assertNotIn("verticalScroll", footer)
        self.assertNotIn("remember", footer)
        editor = extract_fun_body(main, "ConfigRuleDialog", marker="private fun ")
        self.assertEqual(editor.count("line.value = trimmed"), 1)
        self.assertIn("var draft by remember(line)", editor)
        dialogs = extract_fun_body(main, "Dialogs", marker="private fun ")
        command = extract_kotlin_block(dialogs, "if (state.showCmd)")
        self.assertEqual(command.count("state.runCmd()"), 1)
        self.assertIn("enabled = !state.running && state.cmdText.isNotBlank()", command)
        log = extract_kotlin_block(dialogs[dialogs.index("state.textDialogTitle?.takeUnless"):], "?.let { title ->")
        log_footer = extract_kotlin_block(log, "BoxWithConstraints(")
        self.assertIn("maxItemsInEachRow = if (maxWidth >= 260.dp * logFontScale) 2 else 1", log_footer)
        self.assertEqual(log_footer.count("state.openFullLog()"), 1)
        self.assertIn("enabled = !state.fullLogLoading", log_footer)
        self.assertIn("state.textDialogTitle = null", log_footer)
        for footer in (footer, log_footer):
            self.assertNotIn("fontSize", footer)
            self.assertNotIn("maxLines", footer)
            self.assertNotIn("verticalScroll", footer)

    def test_round65_export_read_failures_are_not_reported_as_successful_files(self):
        export = extract_fun_body(MAIN.read_text(), "exportLog")
        snapshot = extract_kotlin_block(export, "val logSnapshot = synchronized(this)")
        self.assertIn('if (logFile.exists()) logFile.readText() else ""', snapshot)
        self.assertNotIn("catch", snapshot)
        self.assertNotIn("日志读取失败", snapshot)
        self.assertLess(export.index(snapshot), export.index("File.createTempFile"))
        self.assertLess(export.index("it.writeText(logSnapshot + performanceSnapshot)"), export.index("RootShell.run("))
        worker = extract_kotlin_block(export, "Thread({")
        failure = extract_kotlin_block(worker, "catch (t: Throwable)")
        self.assertIn('exportStatus = "导出失败，请重试"', failure)
        self.assertNotIn("RootShell.run", failure)
        self.assertNotIn("已导出到", failure)
        self.assertIn("exportFile?.delete()", worker)
        self.assertIn("exportBusy.set(false)", worker)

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

    def test_round124_focus_rings_and_button_fill_use_draw_with_cache(self):
        main = MAIN.read_text()
        button = extract_fun_body(main, "FlatButton", marker="private fun ")
        ring = extract_kotlin_block(button, "val focusRing = remember(")
        self.assertIn("if (!enabled || !focused) return@drawWithCache onDrawBehind { }", ring)
        self.assertLess(ring.index("val radius = CornerRadius(size.height / 2f"),
                        ring.rindex("onDrawBehind {"))
        self.assertLess(ring.index("val stroke = Stroke(width = 2.dp.toPx())"),
                        ring.rindex("onDrawBehind {"))
        fill = extract_kotlin_block(button, "val fill = remember(")
        self.assertIn("Modifier.drawWithCache {", fill)
        self.assertLess(fill.index("val radius = CornerRadius(size.height / 2f"),
                        fill.rindex("onDrawBehind {"))
        self.assertIn("press.value", fill[fill.rindex("onDrawBehind {"):])

        row = extract_fun_body(main, "StaticRow", marker="private fun ")
        row_ring = extract_kotlin_block(row, "val focusRing = remember(")
        self.assertIn("if (!focused) return@drawWithCache onDrawBehind { }", row_ring)
        self.assertLess(row_ring.index("val radius = CornerRadius(14.dp.toPx"),
                        row_ring.rindex("onDrawBehind {"))
        self.assertLess(row_ring.index("val stroke = Stroke(width = 2.dp.toPx())"),
                        row_ring.rindex("onDrawBehind {"))
        self.assertIn(".then(focusRing)", row)
        self.assertNotIn(".drawBehind {", row)



    def test_round127_static_shapes_reused_across_compose_frames(self):
        main = MAIN.read_text()
        self.assertIn("private val RowLinkShape = RoundedCornerShape(8.dp)", main)
        self.assertIn("private val DialogShape = RoundedCornerShape(22.dp)", main)
        self.assertEqual(main.count("RoundedCornerShape(8.dp)"), 1)
        self.assertEqual(main.count("RoundedCornerShape(22.dp)"), 1)
        dialog = extract_fun_body(main, "StaticListDialog", marker="private fun ")
        self.assertNotIn("RoundedCornerShape(", dialog)
        self.assertEqual(dialog.count("DialogShape"), 2)

        button = LIQUID_BUTTON.read_text()
        self.assertEqual(button.count("Capsule()"), 1)
        self.assertIn("private val ButtonShape = Capsule()", button)
        tabs = (REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/LiquidBottomTabs.kt").read_text()
        self.assertEqual(tabs.count("Capsule()"), 1)
        self.assertIn("private val DockLensShape = Capsule()", tabs)
        self.assertIn("shape = { DockLensShape }", tabs)
        self.assertIn(".background(surfaceColor, DockLensShape)", tabs)



    def test_round136_static_stats_regex_and_review_stroke_reused(self):
        main = MAIN.read_text()
        self.assertIn('private val statsResetPattern = Regex("""(?m)^([ \\t]*统计清零', main)
        reset = extract_fun_body(main, "resetStatsIfRequested", marker="private fun ")
        self.assertIn("statsResetPattern.replace(cfg)", reset)
        self.assertNotIn("Regex(", reset)
        tabs = (REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/LiquidBottomTabs.kt").read_text()
        self.assertIn("val reviewStroke = remember(density) { Stroke(width = with(density) { 1.dp.toPx() }) }", tabs)
        self.assertIn("style = reviewStroke", tabs)
        self.assertNotIn("Stroke(width = 1.dp.toPx())", tabs)

    def test_round143_entry_and_tab_swap_layer_offsets_precomputed(self):
        main = MAIN.read_text()
        self.assertIn("val risePx = remember(density) { with(density) { 14.dp.toPx() } }", main)
        self.assertIn("val swapPx = remember(density) { with(density) { 6.dp.toPx() } }", main)
        self.assertIn("translationY = (1f - p) * risePx", main)
        self.assertIn("translationY = (1f - p) * swapPx", main)
        self.assertNotIn("(1f - p) * 14.dp.toPx()", main)
        self.assertNotIn("(1f - p) * 6.dp.toPx()", main)

    def test_round140_dock_fallback_pill_metrics_precomputed(self):
        tabs = (REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/LiquidBottomTabs.kt").read_text()
        self.assertIn("val pillHeightPx = remember(density, geometry) { with(density) { geometry.pillHeight.toPx() } }", tabs)
        self.assertIn("val restPillWidth = remember(tabWidth, geometry) { tabWidth * geometry.restWidthRatio }", tabs)
        self.assertIn("pillHalfSize = Offset(restPillWidth / 2f, pillHeightPx / 2f)", tabs)
        self.assertIn("val width = restPillWidth * lerp(1f, 1.06f, press)", tabs)
        self.assertIn("val height = pillHeightPx", tabs)
        self.assertEqual(tabs.count("geometry.pillHeight.toPx()"), 1)


    def test_round149_liquid_dock_remembers_geometry_and_text_styles(self):
        dock = LIQUID_DOCK.read_text()
        self.assertIn("import androidx.compose.runtime.remember", dock)
        self.assertIn(
            "val geometry = remember(maxWidth, hasAction) { dockGeometry(maxWidth, hasAction = hasAction) }",
            dock)
        self.assertIn("val labelStyle = remember(density, geometry.height, foreground) {", dock)
        self.assertIn("val badgeStyle = remember(density, geometry.height, colors.badgeContent) {", dock)
        self.assertEqual(dock.count("DockTextStyle.copy("), 2)
        self.assertNotIn("val labelFontSize =", dock)
        self.assertNotIn("val badgeFontSize =", dock)


    def test_round151_dock_remembers_modifier_factories_and_select_handler(self):
        tabs = (REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/LiquidBottomTabs.kt").read_text()
        self.assertIn(
            "val lensFrameModifier = remember(animation, density, dimensions, geometry, bodyWidth, tabWidth, isLtr) {",
            tabs)
        self.assertIn(
            "val recordingCanvasModifier = remember(density, geometry, dimensions, bodyWidth) {",
            tabs)
        self.assertNotIn("fun lensFrameModifier()", tabs)
        self.assertNotIn("fun recordingCanvasModifier()", tabs)
        self.assertNotIn("lensFrameModifier()", tabs)
        self.assertNotIn("recordingCanvasModifier()", tabs)
        self.assertEqual(tabs.count("recordingCanvasModifier,"), 2)
        dock = LIQUID_DOCK.read_text()
        self.assertIn("val currentOnSelect by rememberUpdatedState(onSelect)", dock)
        self.assertIn("val handleSelect: (Int) -> Unit = remember(haptic, hapticFeedbackEnabled) {", dock)
        self.assertIn("currentOnSelect(index)", dock)


    def test_round153_log_text_keeps_gesture_and_caches_style(self):
        main = MAIN.read_text()
        log_text = extract_fun_body(main, "LogText")
        self.assertIn("val latestText by rememberUpdatedState(text)", log_text)
        self.assertIn("pointerInput(Unit)", log_text)
        self.assertNotIn("pointerInput(text)", log_text)
        self.assertIn("var layout by remember { mutableStateOf<TextLayoutResult?>(null) }", log_text)
        self.assertIn("val baseStyle = MochiTheme.textStyles.footnote", log_text)
        self.assertIn("val logStyle = remember(baseStyle) {", log_text)
        self.assertIn("style = logStyle", log_text)
        self.assertNotIn("MochiTheme.textStyles.footnote.copy(", log_text)
        self.assertIn("val current = latestText", log_text)


    def test_round156_dock_slot_clicks_remembered_and_highlight_drag_state(self):
        dock = LIQUID_DOCK.read_text()
        self.assertIn("val latestSelectedIndex by rememberUpdatedState(safeSelectedIndex)", dock)
        self.assertIn(
            "val onSlotClick: () -> Unit = remember(index, handleSelect) {",
            dock)
        self.assertIn("{ if (latestSelectedIndex != index) handleSelect(index) }", dock)
        self.assertIn("onClick = onSlotClick,", dock)
        self.assertNotIn("onClick = { if (safeSelectedIndex != index) handleSelect(index) }", dock)
        highlight = (REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/InteractiveHighlight.kt").read_text()
        self.assertIn("import androidx.compose.runtime.mutableStateOf", highlight)
        self.assertIn("private val dragPosition = mutableStateOf<Offset?>(null)", highlight)
        self.assertIn("val offset: Offset get() = (dragPosition.value ?: positionAnimation.value) - startPosition", highlight)
        self.assertIn("val shaderPosition = position(size, offset)", highlight)
        self.assertIn("dragPosition.value = change.position", highlight)
        self.assertNotIn("positionAnimation.snapTo(change.position)", highlight)
        self.assertNotIn("positionAnimation.snapTo(startPosition)", highlight)
        self.assertIn("positionAnimation.snapTo(from)", highlight)
        self.assertIn("dragPosition.value = null", highlight)
        self.assertIn("positionAnimation.animateTo(startPosition, positionAnimationSpec)", highlight)


    def test_round161_lens_mix_cache_button_layer_block_and_hero_styles(self):
        tabs = (REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/LiquidBottomTabs.kt").read_text()
        self.assertIn("private class LensMixCache", tabs)
        self.assertIn("var frame: DockMotionFrame? = null", tabs)
        self.assertIn("val mixCache = remember(animation, geometry, bodyWidth, baseHeightPx, dimensions, isLtr) {", tabs)
        self.assertIn("if (frame === mixCache.frame) return mixCache.value", tabs)
        self.assertIn("mixCache.frame = frame", tabs)
        self.assertIn("mixCache.value = value", tabs)
        self.assertEqual(tabs.count("fun mix(): Float"), 1)
        button = (REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/internal/LiquidButton.kt").read_text()
        self.assertIn("val layerBlock: GraphicsLayerScope.() -> Unit = remember(", button)
        self.assertIn("maxDragScalePx, interactiveHighlight, transformCache,", button)
        self.assertIn("val block: GraphicsLayerScope.() -> Unit = {", button)
        self.assertEqual(button.count("val layerBlock"), 1)

    def test_round174_ui_recomposition_caches_dock_colors_and_stats(self):
        main = MAIN.read_text()
        self.assertIn("import io.github.allenyelgerhash.liquiddock.LiquidDockDefaults", main)
        app = extract_fun_body(main, "AdgodApp")
        self.assertIn("val dockColors = remember { LiquidDockDefaults.colors() }", app)
        self.assertIn("val dockSelect = remember(state) { { index: Int -> state.switchTab(index) } }", app)
        self.assertIn("onSelect = dockSelect", app)
        self.assertIn("colors = dockColors", app)
        self.assertNotIn("onSelect = { state.switchTab(it) }", app)
        self.assertIn("private val CleanTaskCount = Cleaner.TASKS.count { it[2] != \"analysis\" }", main)
        stats = extract_fun_body(main, "StatsRow", marker="private fun ")
        self.assertNotIn("Cleaner.TASKS.count", stats)
        self.assertIn('StatCell("清理任务", "$CleanTaskCount 项"', stats)
        self.assertIn("val lastDuration = remember(state.lastMs) {", stats)
        self.assertIn('if (state.lastMs < 0) "—" else AppState.formatDuration(state.lastMs)', stats)
        self.assertIn('StatCell("上次耗时", lastDuration', stats)

    def test_round175_animated_semantics_are_cached_per_target_value(self):
        main = MAIN.read_text()
        hero = extract_fun_body(main, "Hero", marker="private fun ")
        self.assertIn("val itemsSemantic = remember(state.totalItems) { \"${state.totalItems} 项\" }", hero)
        self.assertIn("val releasedSemanticText = remember(state.totalBytes) {", hero)
        self.assertIn("semanticText = itemsSemantic", hero)
        self.assertIn("semanticText = releasedSemanticText", hero)
        self.assertIn("Modifier.targetText(semanticText)", extract_fun_body(main, "RollingHeroCount", marker="private fun "))
        self.assertIn("Modifier.targetText(semanticText)", extract_fun_body(main, "RollingReleasedText", marker="private fun "))
        self.assertNotIn('targetText("${state.totalItems} 项")', hero)
        self.assertNotIn('targetText("释放 ${AppState.human(state.totalBytes)}")', hero)
        stats = extract_fun_body(main, "StatsRow", marker="private fun ")
        self.assertIn("val totalSemantic = remember(state.totalBytes) { AppState.human(state.totalBytes) }", stats)
        self.assertIn("semanticValue = totalSemantic", stats)
        self.assertNotIn("semanticValue = AppState.human(state.totalBytes)", stats)

    def test_round176_summary_semantics_are_cached_across_roll_animation(self):
        main = MAIN.read_text()
        selection = extract_fun_body(main, "SelectionSummary", marker="private fun ")
        self.assertIn("val semanticText = remember(rows, checked.size, total) {", selection)
        self.assertIn('else "共 ${rows.size} 项 · 已勾选 ${checked.size} 项 · ${AppState.human(total)}"', selection)
        self.assertIn("semanticText = semanticText", selection)
        self.assertNotIn("semanticText = if (rows.isEmpty())", selection)
        trash = extract_fun_body(main, "TrashSummary", marker="private fun ")
        self.assertIn("val semanticText = remember(items, checkedCount, total) {", trash)
        self.assertIn("else \"共 ${items.size} 项 · 已勾选 $checkedCount 项 · ${AppState.human(total)}\"", trash)
        self.assertIn("semanticText = semanticText", trash)
        self.assertNotIn("semanticText = if (items.isEmpty())", trash)
        note = extract_fun_body(main, "RollingSummaryNote", marker="private fun ")
        self.assertIn("semanticText = semanticText", note)
        self.assertNotIn("semanticText = if", note)

    def test_round177_human_formats_without_formatter_on_exact_range(self):
        main = MAIN.read_text()
        human = extract_fun_body(main, "human", marker="fun ")
        self.assertIn("private const val HUMAN_EXACT_LIMIT = 9_007_199_254_740_992L", main)
        self.assertIn("if (b > HUMAN_EXACT_LIMIT) return String.format", human)
        self.assertIn('humanScaled(b, 1024L, 10L, " KB")', human)
        self.assertIn('humanScaled(b, 1048576L, 10L, " MB")', human)
        self.assertIn('humanScaled(b, 1073741824L, 100L, " GB")', human)
        self.assertNotIn("%.1f KB", human)
        self.assertNotIn("%.1f MB", human)
        scaled = extract_fun_body(main, "humanScaled", marker="private fun ")
        self.assertIn("var frac = (remainder * scale + divisor / 2) / divisor", scaled)
        self.assertIn("if (frac >= scale) {", scaled)
        self.assertIn('if (scale == 10L) frac.toString()', scaled)
        self.assertIn('else if (frac < 10) "0$frac" else frac.toString()', scaled)
        self.assertIn('return "$whole.$digits$unit"', scaled)
        # Same half-up rounding as Locale.US String.format for all exact-double byte values.
        for b, expected in (
            (0, "0 B"), (1023, "1023 B"), (1024, "1.0 KB"),
            (1535, "1.5 KB"), (1024 * 1024 - 1, "1024.0 KB"),
            (1024 * 1024, "1.0 MB"), (1048576 + 52429, "1.1 MB"),
            (1073741824, "1.00 GB"), (1073741824 + 16106128, "1.02 GB"),
        ):
            if b < 1024:
                got = f"{b} B"
            elif b < 1024 * 1024:
                got = self.human_scaled(b, 1024, 10, " KB")
            elif b < 1024 * 1024 * 1024:
                got = self.human_scaled(b, 1048576, 10, " MB")
            else:
                got = self.human_scaled(b, 1073741824, 100, " GB")
            self.assertEqual(got, expected, b)

    @staticmethod
    def human_scaled(b, divisor, scale, unit):
        whole = b // divisor
        rem = b % divisor
        frac = (rem * scale + divisor // 2) // divisor
        if frac >= scale:
            whole += 1
            frac = 0
        digits = str(frac) if scale == 10 else (f"0{frac}" if frac < 10 else str(frac))
        return f"{whole}.{digits}{unit}"

    def test_round208_log_truncation_reads_tail_only_with_hysteresis(self):
        main = MAIN.read_text()
        write_log = extract_fun_body(main, "writeLogEntry", marker="private fun ")
        self.assertIn("private const val LOG_TRUNCATE_BYTES = 4_000_000L", main)
        self.assertIn("private const val LOG_KEEP_BYTES = 1_000_000", main)
        self.assertIn("val logLength = logFile.length()", write_log)
        self.assertIn("if (logLength > LOG_TRUNCATE_BYTES) {", write_log)
        self.assertIn("val tail = ByteArray(LOG_KEEP_BYTES)", write_log)
        self.assertIn("raf.seek(logLength - tail.size)", write_log)
        self.assertIn("raf.readFully(tail)", write_log)
        self.assertIn("while (from < tail.size && tail[from] != '\\n'.code.toByte()) from++", write_log)
        self.assertIn("raf.setLength(0)", write_log)
        self.assertIn("raf.write(tail, from, tail.size - from)", write_log)
        self.assertNotIn("logFile.readText()", write_log)
        self.assertNotIn("logFile.writeText(", write_log)

    def test_round179_log_and_clock_formatters_are_reused_per_thread(self):
        main = MAIN.read_text()
        self.assertIn("private val logStampFormat = ThreadLocal.withInitial {", main)
        self.assertIn('SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US)', main)
        self.assertIn("private val clockFormat = ThreadLocal.withInitial {", main)
        self.assertIn('SimpleDateFormat("HH:mm:ss", Locale.US)', main)
        write_log = extract_fun_body(main, "writeLogEntry", marker="private fun ")
        self.assertIn("logStampFormat.get()!!.format(Date())", write_log)
        self.assertNotIn("SimpleDateFormat(", write_log)
        now = extract_fun_body(main, "now", marker="private fun ")
        self.assertIn("clockFormat.get()!!.format(Date())", now)
        self.assertNotIn("SimpleDateFormat(", now)

    def test_round181_hero_clean_button_callback_and_modifier_are_remembered(self):
        hero = extract_fun_body(MAIN.read_text(), "Hero", marker="private fun ")
        self.assertIn("val cleanButtonModifier: Modifier = remember { Modifier.fillMaxWidth().heightIn(min = 54.dp) }", hero)
        self.assertIn("val startClean = remember(state) {", hero)
        self.assertIn('if (state.running) state.toast("正在执行，请稍候") else state.confirmAll()', hero)
        self.assertIn("onClick = startClean,", hero)
        self.assertIn("modifier = cleanButtonModifier,", hero)
        self.assertIn('Text(if (state.running) "执行中…" else "开始一键清理")', hero)
        self.assertNotIn("minHeight = 54.dp,\n            ) {", hero)

    def test_round182_duration_subminute_formats_without_formatter(self):
        main = MAIN.read_text()
        duration = extract_fun_body(main, "formatDuration", marker="fun ")
        self.assertNotIn("String.format", duration)
        self.assertIn("var frac = (elapsed % 1000L * 10L + 500L) / 1000L", duration)
        self.assertIn("if (frac >= 10L) {", duration)
        self.assertIn('"$whole.$frac 秒"', duration)
        self.assertIn('seconds < 3600L -> "${seconds / 60} 分 ${seconds % 60} 秒"', duration)
        for ms, expected in (
            (0, "0.0 秒"), (49, "0.0 秒"), (50, "0.1 秒"), (950, "1.0 秒"),
            (59949, "59.9 秒"), (59950, "60.0 秒"), (60000, "1 分 0 秒"),
            (3600000, "1 小时 0 分"), (3720000, "1 小时 2 分"),
        ):
            elapsed = max(ms, 0)
            seconds = elapsed // 1000
            if seconds < 60:
                whole = seconds
                frac = ((elapsed % 1000) * 10 + 500) // 1000
                if frac >= 10:
                    whole += 1
                    frac = 0
                got = f"{whole}.{frac} 秒"
            elif seconds < 3600:
                got = f"{seconds // 60} 分 {seconds % 60} 秒"
            else:
                got = f"{seconds // 3600} 小时 {seconds % 3600 // 60} 分"
            self.assertEqual(got, expected, ms)

    def test_round185_liquid_dock_default_palette_is_shared(self):
        colors = (REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/LiquidDockColors.kt").read_text()
        self.assertIn("public val defaultColors: LiquidDockColors = LiquidDockColors(", colors)
        self.assertIn("badge: Color = defaultColors.badge", colors)
        self.assertIn("content: Color = defaultColors.content", colors)
        self.assertIn("dockContainerColor(colors: LiquidDockColors = LiquidDockDefaults.defaultColors)", colors)
        dock = (REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/LiquidDock.kt").read_text()
        self.assertIn("colors: LiquidDockColors = LiquidDockDefaults.defaultColors,", dock)
        self.assertNotIn("colors: LiquidDockColors = LiquidDockDefaults.colors(),", dock)

    def test_round187_liquid_dock_remembers_surface_color(self):
        dock = (REPO / "liquid-dock/src/main/java/io/github/allenyelgerhash/liquiddock/LiquidDock.kt").read_text()
        self.assertIn("val surfaceColor = remember(colors) { dockContainerColor(colors) }", dock)
        self.assertNotIn("val surfaceColor = dockContainerColor(colors)", dock)

    def test_round188_hero_and_stats_roll_numbers_in_leaf_composables(self):
        main = MAIN.read_text()
        hero = extract_fun_body(main, "Hero", marker="private fun ")
        stats = extract_fun_body(main, "StatsRow", marker="private fun ")
        for parent in (hero, stats):
            self.assertNotIn("rollingCount(", parent)
        self.assertIn("RollingHeroCount(", hero)
        self.assertIn("RollingReleasedText(", hero)
        self.assertIn("RollingBytesStatCell(", stats)
        for leaf in ("RollingHeroCount", "RollingReleasedText", "RollingBytesStatCell"):
            body = extract_fun_body(main, leaf, marker="private fun ")
            self.assertIn("rollingCount(target)", body)

    def test_round189_summary_roll_animation_recomposes_leaf_note_only(self):
        main = MAIN.read_text()
        for name in ("SelectionSummary", "TrashSummary"):
            body = extract_fun_body(main, name, marker="private fun ")
            self.assertNotIn("rollingCount(", body)
            self.assertIn("RollingSummaryNote(", body)
        note = extract_fun_body(main, "RollingSummaryNote", marker="private fun ")
        self.assertIn("val count = rollingCount(checkedCount.toLong())", note)
        self.assertIn("val rolledTotal = rollingCount(totalBytes)", note)
        self.assertIn('else "共 $totalItems 项 · 已勾选 $count 项 · ${AppState.human(rolledTotal)}"', note)


    def test_round461_ui_context_strings_skipped_when_recording_disabled(self):
        main = MAIN.read_text()
        app = extract_fun_body(main, "AdgodApp")
        self.assertIn("val performanceRecordingEnabled = state.performanceRecordingEnabled", app)
        self.assertIn("if (!performanceRecordingEnabled) return@SideEffect", app)
        guard = app.index("if (!performanceRecordingEnabled) return@SideEffect")
        self.assertLess(guard, app.index("val page = when (state.tab)"))
        self.assertLess(guard, app.index("val overlay = when"))
        self.assertLess(guard, app.index("val surfaces = when"))
        self.assertGreater(app.index("state.updatePerformanceUiContext(surfaces"), guard)


if __name__ == "__main__":
    unittest.main(verbosity=2)
