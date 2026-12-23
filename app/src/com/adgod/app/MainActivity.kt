package com.adgod.app

import android.Manifest
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.drawable.ColorDrawable
import android.os.Build
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.AnimationSpec
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.snap
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.LocalIndication
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.FlowRowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.sizeIn
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicText
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.snapshots.Snapshot
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.drawscope.ContentDrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.ProgressBarRangeInfo
import androidx.compose.ui.semantics.progressBarRangeInfo
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.text
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.paneTitle
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.toggleableState
import androidx.compose.ui.state.ToggleableState
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLayoutResult
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import com.kyant.backdrop.backdrops.layerBackdrop
import com.kyant.backdrop.backdrops.rememberLayerBackdrop
import io.github.allenyelgerhash.liquiddock.DockBottomGap
import io.github.allenyelgerhash.liquiddock.LiquidDock
import io.github.allenyelgerhash.liquiddock.LiquidDockDefaults
import io.github.allenyelgerhash.liquiddock.LiquidDockTab
import io.github.allenyelgerhash.liquiddock.dockClear
import kotlinx.collections.immutable.persistentListOf
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.runInterruptible
import ui.feice.mochi.basic.MochiButton
import ui.feice.mochi.basic.MochiButtonStyle
import ui.feice.mochi.basic.MochiConfirmationDialog
import ui.feice.mochi.basic.MochiDialogAction
import ui.feice.mochi.basic.MochiDialogActionRole
import ui.feice.mochi.basic.MochiSwitch
import ui.feice.mochi.basic.MochiTextField
import ui.feice.mochi.basic.Text
import ui.feice.mochi.list.MochiListRow
import ui.feice.mochi.list.MochiListSection
import ui.feice.mochi.theme.ColorSchemeMode
import ui.feice.mochi.icons.MochiIonicons
import ui.feice.mochi.icons.MochiIonicon
import ui.feice.mochi.theme.MochiMaterials
import ui.feice.mochi.theme.MochiMaterialsScope
import ui.feice.mochi.theme.MochiTheme
import ui.feice.mochi.theme.ThemeController
import ui.feice.mochi.theme.mochiGlassMaterials
import ui.feice.mochi.anim.mochiReduceMotion
import ui.feice.mochi.utils.mochiEnableEdgeToEdge
import java.io.File
import java.io.RandomAccessFile
import java.math.BigInteger
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong

private val Gold = Color(0xFFC9A227)
private val GoldLight = Color(0xFFE8C874)
private val Cyan = Color(0xFF7EE8D8)
private val CardShape = RoundedCornerShape(20.dp)
private val RowLinkShape = RoundedCornerShape(8.dp)
private val DialogShape = RoundedCornerShape(22.dp)
private val BgTop = Color(0xFF0A0C16)
private val BgBottom = Color(0xFF05060B)
private const val RULE_DOC_TITLE = "规则说明与模板"
private const val FULL_LOG_TITLE = "日志预览（本地保存）"
private val TabNames = listOf("清理", "优化", "分析", "设置")
private val CleanTaskCount = Cleaner.TASKS.count { it[2] != "analysis" }

// 第二项是 config.md 的键名（与界面显示名不同）。
private val OneClickTaskConfigKeys = listOf(
    "trash1" to "清理垃圾", "scan" to "扫描清理", "empty" to "清理空文件",
    "f2fs" to "清理脏块", "logcat" to "logcat清理", "app" to "应用缓存清理",
    "system" to "系统缓存清理", "wx" to "微信清理", "qq" to "QQ清理",
    "sjk" to "数据库优化", "dy" to "短视频清理", "dex2" to "自动编译",
    "guilei" to "文件归类", "mover" to "文件归档", "apkclean" to "安装包清理",
    "thumbclean" to "缩略图清理", "dbvacuum" to "数据库瘦身",
    "memtrim" to "内存整理", "emptydir" to "空文件夹清理",
    "logfiles" to "日志文件清理",
)

class MainActivity : ComponentActivity() {
    private lateinit var appState: AppState

    private companion object {
        // 图标表预热每进程只做一次：Activity 重建/多实例时不重复起线程读资源。
        val iconWarmupStarted = AtomicBoolean(false)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        // 首帧前窗口底色与页面背景一致，避免主题默认底色闪现。
        window.setBackgroundDrawable(ColorDrawable(BgTop.toArgb()))
        mochiEnableEdgeToEdge()
        super.onCreate(savedInstanceState)
        RootEnv.ensureAllAsync(applicationContext)
        // 只预热图标数据表（lucide.txt + 别名）；catalog 搜索索引当前页面不用，避免额外读取。
        if (iconWarmupStarted.compareAndSet(false, true)) {
            Thread({
                try {
                    MochiIonicons.exists(applicationContext, "trash")
                } catch (_: Throwable) {
                }
            }, "adgod-icon-warmup").apply { isDaemon = true }.start()
        }
        appState = AppState(this)
        appState.restoreUiState(savedInstanceState)
        appState.init()
        setContent { AdgodApp(appState) }
    }

    override fun onResume() {
        super.onResume()
        if (::appState.isInitialized) appState.refreshPerformanceTargetPeriod()
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        if (::appState.isInitialized) appState.refreshPerformanceTargetPeriod()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        if (::appState.isInitialized) appState.saveUiState(outState)
    }

    override fun onDestroy() {
        if (::appState.isInitialized) appState.close()
        super.onDestroy()
    }
}

/** 配置文件的一行：开关(键=0/1)、参数(键=值)、规则(源|目标)、路径、注释/空行。 */
class ConfigLine(
    val kind: String,
    var key: String = "",
    initialValue: String = "",
    val raw: String = "",
    val note: String = "",
) {
    // 仅供列表识别同名或重复路径，编辑、删除其他行时保持不变。
    val rowId = nextRowId.incrementAndGet()
    var value by mutableStateOf(initialValue)
    fun serialize(): String = when (kind) {
        "switch", "param" -> "$key=$value"
        "rule", "path" -> value.replace("\r", "").replace("\n", "").trim()
        else -> raw
    }

    private companion object {
        val nextRowId = AtomicLong()
    }
}

/** 全局状态与业务动作：清理引擎仍是 Java 的 Cleaner/RootShell，UI 全 Compose。 */
class AppState(private val activity: ComponentActivity) {
    var tab by mutableIntStateOf(0)
    var running by mutableStateOf(false)
    var rootOk by mutableStateOf<Boolean?>(null)
    var totalItems by mutableLongStateOf(0)
    var totalBytes by mutableLongStateOf(0)
    var lastMs by mutableLongStateOf(-1)
    var logExpanded by mutableStateOf(false)
    var logLines by mutableStateOf<List<String>>(emptyList())
    var performanceRecordingEnabled by mutableStateOf(false)
        private set
    private val frameMetricsRecorder = FrameMetricsRecorder(activity)
    var exportInProgress by mutableStateOf(false)
        private set
    var exportStatus by mutableStateOf<String?>(null)
        private set
    private val exportBusy = AtomicBoolean(false)
    private val rootCheckBusy = AtomicBoolean(false)
    // 入场动效每个页面只播一次：切回已看过的 Tab 不重放，避免每次切换都重启弹簧。
    private val introSeen = HashSet<String>()

    internal fun claimIntro(key: String): Boolean = introSeen.add(key)

    var confirmTitle by mutableStateOf<String?>(null)
        private set
    var confirmMsg by mutableStateOf("")
        private set
    var confirmLabel by mutableStateOf("确认执行")
        private set
    var confirmDestructive by mutableStateOf(false)
        private set
    var confirmRevision by mutableLongStateOf(0L)
        private set
    internal var confirmItems by mutableStateOf<List<ScanItem>>(emptyList())
        private set
    private var confirmAction: (() -> Unit)? = null

    var textDialogTitle by mutableStateOf<String?>(null)
    var textDialogAnnotated by mutableStateOf(buildAnnotatedString { })
    var fullLogLoading by mutableStateOf(false)
        private set
    internal val logAnnotationCache = LogAnnotationCache()
    var ruleDocOpen by mutableStateOf<String?>(null)
    var showTrash by mutableStateOf(false)
    var trashLoading by mutableStateOf(false)
        private set
    var trashLoadError by mutableStateOf<String?>(null)
        private set
    private var trashOpenRevision = 0L
    val trashItems = mutableStateListOf<Triple<Long, String, String>>()
    val trashChecked = mutableStateListOf<Boolean>()

    var configName by mutableStateOf<String?>(null)
    var configText by mutableStateOf("")
    var configRawMode by mutableStateOf(false)
    val configLines = mutableStateListOf<ConfigLine>()
    var editLine by mutableStateOf<ConfigLine?>(null)
    var showConfigMenu by mutableStateOf(false)
    var showCmd by mutableStateOf(false)
    var cmdText by mutableStateOf("")

    internal var selection by mutableStateOf<ScanSelection?>(null)
        private set
    internal var browseTarget by mutableStateOf<File?>(null)
    internal var logBrowsePaths by mutableStateOf<List<String>?>(null)

    internal fun openLogPaths(text: AnnotatedString) {
        logBrowsePaths = text.getStringAnnotations("path", 0, text.length).map { it.item }.distinct()
    }

    internal fun browse(path: String) {
        if (!path.startsWith('/') || '\u0000' in path || browseTarget != null) return
        if (requireRoot()) browseTarget = File(path)
    }

    fun switchTab(index: Int) {
        if (index !in TabNames.indices || tab == index) return
        trashOpenRevision++
        Snapshot.withMutableSnapshot {
            if (confirmItems.isNotEmpty()) dismissConfirm()
            browseTarget = null
            logBrowsePaths = null
            selection = null
            tab = index
        }
    }

    internal fun dismissSelection(batch: ScanSelection) {
        if (selection === batch) {
            if (confirmItems.isNotEmpty()) dismissConfirm()
            selection = null
        }
    }

    private val prefs get() = activity.getSharedPreferences("adgod_ui", Context.MODE_PRIVATE)

    fun restoreUiState(state: Bundle?) {
        if (state == null) return
        tab = state.getInt(STATE_TAB, 0).coerceIn(0, TabNames.lastIndex)
        logExpanded = state.getBoolean(STATE_LOG_EXPANDED, false)
        lastMs = state.getLong(STATE_LAST_MS, -1L)
    }

    fun saveUiState(state: Bundle) {
        state.putInt(STATE_TAB, tab.coerceIn(0, TabNames.lastIndex))
        state.putBoolean(STATE_LOG_EXPANDED, logExpanded)
        state.putLong(STATE_LAST_MS, lastMs)
    }

    fun refreshPerformanceTargetPeriod() {
        if (performanceRecordingEnabled) frameMetricsRecorder.refreshTargetPeriod()
    }

    fun init() {
        totalItems = prefs.getLong("total_items", 0).coerceAtLeast(0L)
        totalBytes = prefs.getLong("total_bytes", 0).coerceAtLeast(0L)
        performanceRecordingEnabled = prefs.getBoolean("performance_recording_enabled", false)
        frameMetricsRecorder.setEnabled(performanceRecordingEnabled)
        resetStatsIfRequested()
        initStartupLog()
    }

    // 读取 config.md 与「统计清零」处理放在后台线程，避免启动时在主线程做磁盘 IO；
    // 清零后的累计值回主线程更新，配置回写仍在同一后台流程内完成。
    private fun resetStatsIfRequested() {
        Thread({
            try {
                val cfg = RootEnv.read(activity, "config.md")
                if ("1" == valueOf(cfg, "统计清零")) {
                    prefs.edit().putLong("total_items", 0).putLong("total_bytes", 0).apply()
                    activity.runOnUiThread {
                        totalItems = 0; totalBytes = 0
                    }
                    val updated = statsResetPattern.replace(cfg) { it.groupValues[1] + "0" + it.groupValues[2] }
                    if (updated != cfg) RootEnv.write(activity, "config.md", updated)
                }
            } catch (_: Throwable) {
            }
        }, "adgod-stats-reset").apply { isDaemon = true }.start()
    }

    // 读取历史日志和追加“就绪”日志都在后台线程，避免启动路径上打开/写入日志文件。
    private fun initStartupLog() {
        val generation = logGeneration
        Thread({
            try {
                val recent = loadRecentLogLines()
                activity.runOnUiThread {
                    if (generation == logGeneration) logLines = recent
                }
                log("adgod 3.6.1 就绪 · 28 项任务 · 全部本地执行")
            } catch (_: Throwable) {
            }
        }, "adgod-startup-log").apply { isDaemon = true }.start()
    }

    /** 首次组合提交后再检测 root，避免与首帧组合/绘制争抢启动资源。 */
    fun onUiReady() {
        checkRoot()
    }


    fun toast(s: String) = Toast.makeText(activity, s, Toast.LENGTH_SHORT).show()

    private fun guardIdle(): Boolean {
        if (!running) return true
        toast("正在执行，请稍候")
        return false
    }

    private val logFile: File get() = File(activity.filesDir, "adgod.log")

    fun updatePerformanceRecordingEnabled(enabled: Boolean) {
        if (performanceRecordingEnabled == enabled) return
        performanceRecordingEnabled = enabled
        prefs.edit().putBoolean("performance_recording_enabled", enabled).apply()
        frameMetricsRecorder.setEnabled(enabled)
        log(if (enabled) "🎞 已启用窗口帧时间记录与导出" else "⏸ 已暂停帧时间记录并从导出中排除")
    }

    internal fun updatePerformanceUiContext(surfaceType: String, uiLocation: String) {
        frameMetricsRecorder.updateUiContext(surfaceType, uiLocation)
    }

    fun close() {
        trashOpenRevision++
        frameMetricsRecorder.close()
    }

    // 时间格式器按线程复用，避免每次写日志/任务结束都重新编译 SimpleDateFormat 图案。
    private val logStampFormat = ThreadLocal.withInitial {
        SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US)
    }
    private val clockFormat = ThreadLocal.withInitial {
        SimpleDateFormat("HH:mm:ss", Locale.US)
    }

    // 清空可发生在后台写入和主线程回调之间，已清空的预览不能重新显示。
    private var logGeneration = 0L
    private var fullLogSeq = 0L

    @Synchronized
    private fun writeLogEntry(s: String, body: String = ""): Long {
        try {
            val logLength = logFile.length()
            if (logLength > LOG_TRUNCATE_BYTES) {
                val tail = ByteArray(LOG_KEEP_BYTES)
                RandomAccessFile(logFile, "r").use { raf ->
                    raf.seek(logLength - tail.size)
                    raf.readFully(tail)
                }
                var from = 0
                while (from < tail.size && tail[from] != '\n'.code.toByte()) from++
                if (from < tail.size) from++
                RandomAccessFile(logFile, "rw").use { raf ->
                    raf.setLength(0)
                    raf.write(tail, from, tail.size - from)
                }
            }
            java.io.FileOutputStream(logFile, true).bufferedWriter().use { writer ->
                if (body.isNotEmpty()) writer.appendLine(body)
                writer.append(logStampFormat.get()!!.format(Date()))
                writer.append("  ").appendLine(s)
            }
        } catch (_: Throwable) {}
        return logGeneration
    }

    fun log(s: String) {
        val generation = writeLogEntry(s)
        activity.runOnUiThread {
            if (generation == logGeneration) appendLogLines(listOf(s))
        }
    }

    private fun appendLogLines(lines: List<String>) {
        val visible = lines.filter { it.isNotBlank() }
        if (visible.isNotEmpty()) logLines = (logLines + visible).takeLast(400)
    }

    private fun loadRecentLogLines(): List<String> = try {
        if (!logFile.isFile || logFile.length() == 0L) emptyList() else {
            val maxBytes = 64 * 1024
            val length = logFile.length()
            val start = (length - maxBytes).coerceAtLeast(0L)
            // start > 0 时多读前一个字节：它若为 '\n'，窗口起点正是完整一行的行首。
            val offset = if (start > 0L) start - 1L else 0L
            val bytes = ByteArray((length - offset).toInt())
            RandomAccessFile(logFile, "r").use { raf ->
                raf.seek(offset)
                raf.readFully(bytes)
            }
            var from = if (start > 0L) 1 else 0
            if (start > 0L && bytes[0] != '\n'.code.toByte()) {
                var i = from
                while (i < bytes.size && bytes[i] != '\n'.code.toByte()) i++
                from = if (i < bytes.size) i + 1 else bytes.size
            }
            val text = String(bytes, from, bytes.size - from, Charsets.UTF_8)
            text.lineSequence().filter { it.isNotBlank() }.toList().takeLast(400)
        }
    } catch (_: Throwable) { emptyList() }

    fun fullLogText(): String = try {
        val logText = synchronized(this) {
            if (logFile.exists()) LogTail.read(logFile).ifBlank { "暂无日志" }
            else "暂无日志"
        }
        val preview = "本窗口仅预览最近 20 万字符。全部本地记录请在设置中选择“导出日志到 Download”。\n\n" + logText
        if (performanceRecordingEnabled) preview + "\n\n" + frameMetricsRecorder.formatForExport()
        else preview
    } catch (t: Throwable) { "读取日志失败：${t.message}" }

    /** 日志预览对话框：读文件与路径注解都放在后台线程，请求序号防止过期回写。 */
    fun openFullLog() {
        if (fullLogLoading && textDialogTitle == FULL_LOG_TITLE) return
        val seq = ++fullLogSeq
        textDialogTitle = FULL_LOG_TITLE
        textDialogAnnotated = buildAnnotatedString { append("正在读取日志…") }
        fullLogLoading = true
        try {
            Thread({
                val annotated = try {
                    annotatedLog(fullLogText())
                } catch (_: Exception) {
                    buildAnnotatedString { append("读取日志失败，请点刷新重试。") }
                }
                activity.runOnUiThread {
                    if (seq == fullLogSeq && textDialogTitle == FULL_LOG_TITLE) {
                        textDialogAnnotated = annotated
                        fullLogLoading = false
                    }
                }
            }, "adgod-full-log").apply { isDaemon = true }.start()
        } catch (_: RuntimeException) {
            fullLogLoading = false
            textDialogAnnotated = buildAnnotatedString { append("无法启动日志读取，请点刷新重试。") }
        }
    }

    /** 用 root 把完整日志导出到 Download/adgod.log，文件管理器可直接打开。 */
    fun exportLog() {
        if (!exportBusy.compareAndSet(false, true)) {
            toast("正在导出，请稍候")
            return
        }
        exportInProgress = true
        exportStatus = null
        val includePerformance = performanceRecordingEnabled
        try {
            Thread({
                var exportFile: File? = null
                try {
                    val dst = "/storage/emulated/0/Download/adgod.log"
                    val logSnapshot = synchronized(this) {
                        if (logFile.exists()) logFile.readText() else ""
                    }
                    val performanceSnapshot = if (includePerformance) {
                        "\n\n" + frameMetricsRecorder.formatForExport()
                    } else ""
                    val source = File.createTempFile("adgod-export-", ".log", activity.cacheDir).also {
                        exportFile = it
                        it.writeText(logSnapshot + performanceSnapshot)
                    }
                    val exportScript = """
                        src=${RootShell.quote(source.absolutePath)}
                        dst=${RootShell.quote(dst)}
                        dir=${'$'}{dst%/*}
                        mkdir -p "${'$'}dir" || exit 1
                        [ ! -d "${'$'}dst" ] || exit 1
                        stage=${'$'}(mktemp "${'$'}dir/.adgod-export.XXXXXX") || exit 1
                        trap 'rm -f "${'$'}stage"' EXIT
                        trap 'exit 1' HUP INT TERM
                        cp "${'$'}src" "${'$'}stage" &&
                        cmp -s "${'$'}src" "${'$'}stage" &&
                        chmod 644 "${'$'}stage" &&
                        mv -fT "${'$'}stage" "${'$'}dst"
                    """.trimIndent()
                    val r = RootShell.run(exportScript, 30000L)
                    activity.runOnUiThread {
                        if (r.ok()) {
                            exportStatus = "已导出到 Download/adgod.log"
                            toast("已导出到 Download/adgod.log")
                            log("日志已导出到 Download/adgod.log")
                        } else {
                            exportStatus = "导出失败，请检查 ROOT 权限后重试"
                            toast("导出失败（需要 ROOT 权限）")
                        }
                    }
                } catch (t: Throwable) {
                    activity.runOnUiThread {
                        exportStatus = "导出失败，请重试"
                        toast("导出失败：${t.message ?: "未知错误"}")
                    }
                } finally {
                    try { exportFile?.delete() } catch (_: Throwable) {}
                    activity.runOnUiThread {
                        exportInProgress = false
                        exportBusy.set(false)
                    }
                }
            }, "adgod-export-log").start()
        } catch (_: RuntimeException) {
            exportInProgress = false
            exportBusy.set(false)
            exportStatus = "无法启动导出，请重试"
            toast("无法启动导出，请重试")
        }
    }

    private fun now(): String =
        clockFormat.get()!!.format(Date())

    fun checkRoot() {
        if (!rootCheckBusy.compareAndSet(false, true)) return
        rootOk = null
        try {
            Thread({
                val ok = try { RootShell.hasRoot() } catch (_: Exception) { false }
                activity.runOnUiThread {
                    rootOk = ok
                    rootCheckBusy.set(false)
                    log(if (ok) "✔ ROOT 已授权" else "✘ 未检测到 ROOT，请在 root 管理器中授权 adgod")
                }
            }, "adgod-root-check").start()
        } catch (_: RuntimeException) {
            rootOk = false
            rootCheckBusy.set(false)
            toast("无法启动 ROOT 检测，请重试")
        }
    }

    private fun requireRoot(): Boolean {
        if (rootOk == true) return true
        toast("未检测到 ROOT 权限，请重新检测")
        checkRoot()
        return false
    }

    fun confirm(
        title: String,
        msg: String,
        actionLabel: String = "确认执行",
        destructive: Boolean = false,
        action: () -> Unit,
    ) {
        if (!guardIdle()) return
        confirmRevision++
        confirmItems = emptyList()
        confirmMsg = msg
        confirmLabel = actionLabel
        confirmDestructive = destructive
        confirmAction = action
        confirmTitle = title
    }

    fun dismissConfirm(revision: Long = confirmRevision) {
        if (revision != confirmRevision) return
        confirmTitle = null
        confirmItems = emptyList()
        confirmAction = null
        confirmRevision++
    }

    fun acceptConfirm(revision: Long) {
        if (revision != confirmRevision || confirmTitle == null) return
        val action = confirmAction
        // 先消耗本次授权；旧弹窗的重复点击/关闭回调不能确认或关闭下一阶段。
        dismissConfirm(revision)
        if (!guardIdle()) return
        action?.invoke()
    }

    private fun runAsync(
        label: String,
        countStats: Boolean = true,
        batch: ScanSelection? = null,
        block: () -> RootShell.Result,
    ) {
        if (!guardIdle()) return
        val line = "▶ $label  ${now()}"
        Snapshot.withMutableSnapshot {
            running = true
            selection = batch
            appendLogLines(listOf(line))
        }
        writeLogEntry(line)
        val t0 = System.nanoTime()
        Thread {
            val r = try { block() } catch (t: Throwable) {
                RootShell.Result(-1, "", t.message ?: "error")
            }
            // 候选清单只交给所属弹窗，不把路径协议当日志或清理统计。
            if (batch != null) {
                val elapsed = ((System.nanoTime() - t0) / 1_000_000L).coerceAtLeast(0L)
                finishScan(batch, r, elapsed)
                return@Thread
            }
            val body = r.combined().trim()
            val stats = if (countStats) {
                if (r.timeout) {
                    val partial = Cleaner.parsePartialStats(body)
                    if (partial[0] > 0 || partial[1] > 0) partial else Cleaner.parseStats(body)
                } else {
                    Cleaner.parseStats(body)
                }
            } else null
            val elapsed = ((System.nanoTime() - t0) / 1_000_000L).coerceAtLeast(0L)
            val ok = r.ok() && !r.truncated
            val status = when {
                r.timeout -> "✘ 超时（${r.exit}）"
                !r.ok() -> "✘ 失败（${r.exit}）"
                r.truncated -> "✘ 输出不完整"
                else -> "✔ 完成"
            }
            val end = "$status $label · 耗时 ${formatDuration(elapsed)}  ${now()}"
            // 只在后台拆分预览。落盘仍保留完整输出，包括超过 120 行的报告。
            val lines = buildList {
                if (body.isNotEmpty()) addAll(body.lineSequence().take(120).toList())
                add(end)
            }
            val generation = writeLogEntry(end, body)
            val summary = when {
                r.timeout -> "$label：执行超时，请查看日志" +
                    (if (stats != null && (stats[0] > 0 || stats[1] > 0)) "（已处理 ${stats[0]} 项，释放 ${human(stats[1])}）" else "")
                !r.ok() -> "$label：执行失败，请查看日志"
                r.truncated -> "$label：输出不完整，请查看日志"
                stats != null -> "$label：处理 ${stats[0]} 项，释放 ${human(stats[1])}"
                else -> "$label：已完成"
            }
            val notifyTitle = if (ok) "adgod 完成" else "adgod 执行失败"
            activity.runOnUiThread {
                Snapshot.withMutableSnapshot {
                    if (stats != null) {
                        totalItems = Cleaner.saturatingAdd(totalItems, stats[0])
                        totalBytes = Cleaner.saturatingAdd(totalBytes, stats[1])
                    }
                    if (generation == logGeneration) appendLogLines(lines)
                    lastMs = elapsed
                    running = false
                }
                if (stats != null) {
                    prefs.edit().putLong("total_items", totalItems)
                        .putLong("total_bytes", totalBytes).apply()
                }
            }
            // 通知需要读配置并调用系统服务，留在后台线程，避免主线程磁盘 IO/绑定调用。
            Notifier.maybeNotify(activity, notifyTitle, summary)
        }.start()
    }

    fun enabledIds(): List<String> {
        val cfg = RootEnv.read(activity, "config.md")
        return OneClickTaskConfigKeys.filter { (_, configKey) ->
            val value = valueOf(cfg, configKey)
            value.isEmpty() || value == "1"
        }.map { it.first }
    }

    fun confirmAll() {
        if (!guardIdle()) return
        if (selection != null) return
        if (!requireRoot()) return
        val enabled = enabledIds()
        if (enabled.isEmpty()) { toast("未启用任何清理任务"); return }
        val ids = enabled.filterNot { Cleaner.isSelectable(it) }
        val manual = enabled.filter { Cleaner.isSelectable(it) }
        if (ids.isEmpty()) {
            toast("已开启的任务都需要先扫描并逐项勾选，未执行一键清理")
            return
        }
        fun taskNames(items: List<String>) = items.map { id ->
            Cleaner.TASKS.firstOrNull { it[0] == id }?.get(1) ?: id
        }.joinToString("、")
        val candidateNames = taskNames(ids)
        val skippedNames = if (manual.isEmpty()) "无" else taskNames(manual)
        val preview = "将直接执行 ${ids.size} 项：\n$candidateNames\n\n" +
            "需要扫描后逐项勾选的任务（本次跳过）：\n$skippedNames\n\n" +
            "继续后还会出现最后确认。删除类动作不可撤销（回收站开启时可恢复）。"
        confirm("一键清理候选清单", preview, actionLabel = "继续检查") {
            confirm("最后确认开始一键清理",
                "本次只直接执行以下 ${ids.size} 项：\n$candidateNames\n\n" +
                    "需要逐项勾选的任务仍会跳过：$skippedNames\n\n" +
                    "删除类动作不可撤销（回收站开启时可恢复）。确认开始？", actionLabel = "开始清理", destructive = true) {
                val currentEnabled = runCatching { enabledIds() }.getOrNull()
                if (selection != null || currentEnabled != enabled) {
                    toast("任务配置已变化，请重新确认一键清理")
                } else {
                    runAsync("一键清理（${ids.size} 项）") {
                        Cleaner.runAllOnce(activity, ids.toTypedArray())
                    }
                }
            }
        }
    }

    fun runTask(id: String, label: String, select: Boolean = false) {
        if (!guardIdle()) return
        if (selection != null) return
        if (!requireRoot()) return
        when {
            select -> {
                if (!Cleaner.isSelectable(id)) return
                runAsync("扫描 $label", countStats = false, batch = ScanSelection(id, label)) {
                    RootShell.run(Cleaner.scanListScript(activity, id), 240000L)
                }
            }
            Cleaner.isAnalysisTask(id) -> runAsync("分析 $label（只报告，不删除）", countStats = false) {
                Cleaner.run(activity, id)
            }
            !Cleaner.isSelectable(id) -> confirm(label, "执行「$label」？删除类动作不可撤销（回收站开启时可恢复）。", destructive = true) {
                runAsync(label) { Cleaner.run(activity, id) }
            }
        }
    }

    private fun finishScan(batch: ScanSelection, result: RootShell.Result, elapsedMs: Long) {
        // 路径使用 Base64 编码，文件名中的 TAB/换行不能伪造协议字段或记录。
        var invalidProtocol = false
        val complete = result.out.lineSequence().any { it == "ADGOD_SCAN_DONE" }
        val parsed = ArrayList<ScanItem>()
        if (result.ok() && !result.truncated && complete) {
            for (line in result.out.lineSequence()) {
                if (!line.startsWith("ADGOD_ITEM_B64")) continue
                val fields = line.split('\t', limit = 4)
                if (fields.size != 3 || fields[0] != "ADGOD_ITEM_B64") {
                    invalidProtocol = true
                    continue
                }
                val size = fields[1].toLongOrNull()?.takeIf { it >= 0L }
                if (size == null) {
                    invalidProtocol = true
                    continue
                }
                val path = decodeProtocolPath(fields[2])
                if (path == null) {
                    invalidProtocol = true
                    continue
                }
                if (!Cleaner.isSelectionPathAllowed(batch.id, path)) {
                    invalidProtocol = true
                    continue
                }
                parsed.add(ScanItem(size, path))
            }
        }
        val items = if (invalidProtocol) emptyList() else parsed
        val message = when {
            !result.ok() -> "扫描失败（${result.exit}）"
            result.truncated || !complete -> "扫描结果不完整，已停止处理"
            invalidProtocol -> "扫描协议无效，已停止处理"
            items.isEmpty() -> "无可处理项目"
            else -> "${items.size} 项，勾选后删除"
        }
        activity.runOnUiThread {
            val active = selection === batch
            val line = "扫描 ${batch.label}（耗时 ${formatDuration(elapsedMs)}）：" +
                if (active) message else "已退出勾选"
            Snapshot.withMutableSnapshot {
                if (active) {
                    if (items.isEmpty()) selection = null else batch.items = items
                }
                appendLogLines(listOf(line))
                lastMs = elapsedMs
                running = false
            }
            writeLogEntry(line)
            if (active && items.isEmpty()) toast(message)
        }
    }

    internal fun deleteSelected(batch: ScanSelection, visibleRows: List<ScanItem>) {
        if (selection !== batch || running) return
        val chosenItems = batch.items.filter { it.rowId in batch.checked }
        val chosen = chosenItems.map { it.path }
        if (chosen.isEmpty()) { toast("未勾选任何项目"); return }
        val id = batch.id
        val visibleIds = visibleRows.mapTo(HashSet<Long>()) { it.rowId }
        val hiddenCount = chosenItems.count { it.rowId !in visibleIds }
        val totalBytes = chosenItems.fold(BigInteger.ZERO) { total, item ->
            total.add(BigInteger.valueOf(item.bytes))
        }
        confirm("二次确认处理勾选项", "将处理 ${chosen.size} 项，扫描大小合计 $totalBytes 字节。\n" +
            "筛选隐藏已勾选 $hiddenCount 项，全部列在下方。实际释放空间以处理结果为准。", actionLabel = "删除勾选项", destructive = true) {
            val current = batch.items.filter { it.rowId in batch.checked }.map { it.path }
            if (selection !== batch || running || current != chosen) {
                toast("候选清单已变化，请重新勾选确认")
            } else {
                runAsync("处理 ${batch.label}（${chosen.size} 项）") {
                    RootShell.run(
                        Cleaner.deleteSelectedScript(activity, id, chosen), 240000L)
                }
            }
        }
        confirmItems = chosenItems
    }

    fun openTrash() {
        if (running || !requireRoot()) return
        val request = ++trashOpenRevision
        running = true
        trashLoading = true
        trashLoadError = null
        try {
            Thread({
                try {
                    val r = RootShell.run(Cleaner.trashListScript(), 60000L)
                    val items = mutableListOf<Triple<Long, String, String>>()
                    var invalidProtocol = false
                    if (r.ok() && !r.truncated) {
                        for (line in r.out.lineSequence()) {
                            if (!line.startsWith("ADGOD_ITEM_B64")) continue
                            val p = line.split('\t', limit = 5)
                            val size = p.getOrNull(1)?.toLongOrNull()?.takeIf { it >= 0L }
                            val dest = p.getOrNull(2)?.let(::decodeProtocolPath)
                            val orig = p.getOrNull(3)?.let(::decodeProtocolPath)
                            if (p.size != 4 || p[0] != "ADGOD_ITEM_B64" || size == null || dest == null || orig == null) {
                                invalidProtocol = true
                            } else {
                                items.add(Triple(size, dest, orig))
                            }
                        }
                    }
                    activity.runOnUiThread {
                        running = false
                        trashLoading = false
                        if (request != trashOpenRevision) return@runOnUiThread
                        if (!r.ok() || r.truncated || invalidProtocol) {
                            trashLoadError = "回收站清单读取失败或不完整，点此重试"
                            toast("回收站清单读取失败或不完整，请重试")
                            return@runOnUiThread
                        }
                        trashItems.clear(); trashItems.addAll(items)
                        trashChecked.clear(); repeat(items.size) { trashChecked.add(false) }
                        showTrash = true
                    }
                } catch (t: Throwable) {
                    activity.runOnUiThread {
                        running = false
                        trashLoading = false
                        if (request != trashOpenRevision) return@runOnUiThread
                        trashLoadError = "回收站清单读取失败，点此重试"
                        toast("回收站清单读取失败：${t.message ?: "未知错误"}")
                    }
                }
            }, "adgod-trash-list").start()
        } catch (_: RuntimeException) {
            running = false
            trashLoading = false
            trashLoadError = "无法启动回收站读取，点此重试"
            toast("无法启动回收站读取，请重试")
        }
    }

    fun trashSelected(restore: Boolean) {
        if (!guardIdle() || !showTrash) return
        val chosen = trashItems.filterIndexed { i, _ -> trashChecked.getOrElse(i) { false } }
        if (chosen.isEmpty()) { toast("未勾选任何项目"); return }
        val pairs = chosen.map { arrayOf(it.second, it.third) }
        val total = chosen.fold(BigInteger.ZERO) { sum, item ->
            sum.add(BigInteger.valueOf(item.first))
        }
        confirm(if (restore) "确认恢复勾选" else "确认永久删除",
            if (restore) "将恢复 ${chosen.size} 项，共 $total 字节。\n" +
                "下方列出原路径。同名冲突或恢复失败的条目会保留，可之后重试。是否继续？"
            else "将永久删除 ${chosen.size} 项，共 $total 字节。\n" +
                "下方列出原路径。永久删除不可恢复；失败项会保留在回收站索引中。是否继续？",
            actionLabel = if (restore) "恢复勾选项" else "永久删除", destructive = !restore) {
            val current = trashItems.filterIndexed { i, _ -> trashChecked.getOrElse(i) { false } }
            if (!showTrash || current != chosen) {
                toast("回收站勾选已变化，请重新确认")
            } else if (requireRoot()) {
                startTrashSelected(pairs, restore = restore, count = chosen.size)
            }
        }
        confirmItems = chosen.map { ScanItem(it.first, it.third) }
    }

    private fun startTrashSelected(pairs: List<Array<String>>, restore: Boolean, count: Int) {
        showTrash = false
        runAsync(if (restore) "恢复勾选项目（$count 项）"
                 else "永久删除勾选项目（$count 项）", countStats = !restore) {
            RootShell.run(Cleaner.trashSelectedScript(pairs, restore), 120000L)
        }
    }

    fun runTrash(script: String, label: String, countStats: Boolean = false) {
        if (!requireRoot()) return
        runAsync(label, countStats = countStats) { RootShell.run(script, 120000L) }
    }

    fun runCmd() {
        if (!guardIdle()) return
        val cmd = cmdText.trim()
        if (cmd.isEmpty()) { toast("命令内容为空"); return }
        if (!requireRoot()) return
        showCmd = false
        runAsync("自定义命令", countStats = false) { RootShell.run(cmd, 120000L) }
    }

    fun copyLog() {
        if (logLines.isEmpty()) { toast("暂无日志"); return }
        val cm = activity.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        cm.setPrimaryClip(ClipData.newPlainText("adgod log", logLines.joinToString("\n")))
        toast("已复制最近 ${logLines.size} 行")
    }

    @Synchronized
    fun clearLog() {
        try {
            logFile.writeText("")
        } catch (_: Exception) {
            toast("清空日志失败，请重试")
            return
        }
        logGeneration++
        fullLogSeq++
        logLines = emptyList()
        logBrowsePaths = null
        fullLogLoading = false
        if (textDialogTitle == FULL_LOG_TITLE) {
            textDialogAnnotated = buildAnnotatedString { append("日志已清空。点击刷新可查看之后新增的记录。") }
        }
        frameMetricsRecorder.clear()
        toast("日志已清空（含本地日志文件）")
    }

    fun confirmClearLog() {
        confirm("清空执行日志", "删除全部记录（含本地日志文件）？", actionLabel = "清空日志", destructive = true) { clearLog() }
    }

    fun openConfig(display: String) {
        val name = RootEnv.fileNameOf(display)
        configName = display
        configText = RootEnv.read(activity, name)
        configRawMode = false
        editLine = null
        parseConfig()
        showConfigMenu = false
    }

    fun parseConfig() {
        configLines.clear()
        var pendingNote = ""
        for (line in configText.lines()) {
            val t = line.trim()
            when {
                t.isEmpty() -> {
                    pendingNote = ""
                    configLines.add(ConfigLine("raw", raw = line))
                }
                t.startsWith("#") -> {
                    val note = t.removePrefix("#").trim()
                    if (note.isNotEmpty() && !note.startsWith("=") &&
                        !note.startsWith("-")) pendingNote = note
                    configLines.add(ConfigLine("raw", raw = line))
                }
                t.contains("|") -> {
                    configLines.add(ConfigLine("rule", initialValue = t, note = pendingNote))
                    pendingNote = ""
                }
                else -> {
                    val kv = parseKeyValue(t)
                    if (kv != null) {
                        val (k, v) = kv
                        configLines.add(ConfigLine(
                            if (v == "0" || v == "1") "switch" else "param", k, v,
                            note = pendingNote.ifEmpty { explainKey(k) }))
                    } else {
                        configLines.add(ConfigLine("path", initialValue = t, note = pendingNote))
                    }
                    pendingNote = ""
                }
            }
        }
    }

    fun addConfigRule() {
        if (configName == null || editLine != null) return
        editLine = ConfigLine("rule")
    }

    /** 每个参数的通俗解释，显示在参数名下面；用户只改值，不用懂规则原文。 */
    private fun explainKey(k: String): String = when {
        k.endsWith("时间") -> "每天自动执行（时:分，省电时可能延后）"
        k == "定时任务" -> "总开关：开启后按设定时间自动执行"
        k == "通知" -> "任务完成后发通知提醒"
        k == "回收站" -> "开启后删除文件先移入回收站，可恢复"
        k == "统计清零" -> "开启后下次启动时累计统计清零"
        k == "脏段完成阈值" -> "脏段占比低于此值时跳过 GC（%）"
        k == "重复最小MB" -> "小于该大小的文件不参与重复检测"
        k == "大文件阈值MB" -> "超过该大小判定为大文件"
        k == "旧文件天数" -> "超过该天数未修改判定为旧文件"
        k == "截图天数" -> "超过该天数的截图判定为旧截图"
        k == "编译模式" -> "speed-profile 均衡 / speed 最快 / verify 校验 / quicken 快速 / everything 全量"
        k == "编译应用" -> "app：仅第三方应用；all：全部应用"
        k == "加速编译" -> "多线程并行编译，提升速度"
        k == "强制重新编译" -> "1=强制全部重编；0=只补编译未编译的"
        k == "SQLite额外优化" -> "额外执行 ANALYZE 优化查询"
        else -> "开启后纳入一键清理执行"
    }

    fun serializeConfig(): String =
        configLines.joinToString("\n") { it.serialize() }

    fun saveConfig() {
        val display = configName ?: return
        val name = RootEnv.fileNameOf(display)
        val ok = RootEnv.write(activity, name,
            if (configRawMode) configText else serializeConfig())
        if (ok) {
            val n = AdgodScheduler.rescheduleAll(activity)
            toast(when {
                n < 0 -> "已保存 $display，定时排程失败：读取配置失败"
                n > 0 -> "已保存 $display，已排程 $n 个定时任务"
                else -> "已保存 $display"
            })
            log("✎ 保存配置 $display")
            editLine = null
            configName = null
        } else toast("保存失败，请重试")
    }

    fun resetConfig() {
        val display = configName ?: return
        val defaults = RootEnv.defaultForEdit(activity, RootEnv.fileNameOf(display))
        if (defaults == null) {
            toast("读取默认配置失败，草稿未更改")
            return
        }
        configText = defaults
        editLine = null
        parseConfig()
        toast("已载入默认 $display，保存后生效")
    }

    fun requestNotify() {
        if (Build.VERSION.SDK_INT >= 33 &&
            activity.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
            != PackageManager.PERMISSION_GRANTED) {
            activity.requestPermissions(
                arrayOf(Manifest.permission.POST_NOTIFICATIONS), 7)
        } else toast("通知权限已授予")
    }

    companion object {
        private const val STATE_TAB = "ui_tab"
        private const val STATE_LOG_EXPANDED = "ui_log_expanded"
        private const val STATE_LAST_MS = "ui_last_ms"
        private const val LOG_TRUNCATE_BYTES = 4_000_000L
        private const val LOG_KEEP_BYTES = 1_000_000

        fun parseKeyValue(line: String): Pair<String, String>? {
            if (line.isEmpty()) return null
            val ascii = line.indexOf('=')
            val full = line.indexOf('＝')
            val idx = when {
                ascii < 0 -> full
                full < 0 -> ascii
                else -> minOf(ascii, full)
            }
            if (idx <= 0) return null
            val key = line.substring(0, idx).trim()
            if (key.isEmpty()) return null
            return key to line.substring(idx + 1).trim()
        }

        fun valueOf(cfg: String, key: String): String {
            if (cfg.isEmpty() || key.isEmpty()) return ""
            for (line in cfg.lines()) {
                val t = line.trim()
                if (t.isEmpty() || t.startsWith("#")) continue
                val kv = parseKeyValue(t) ?: continue
                if (kv.first == key) return kv.second
            }
            return ""
        }

        private const val HUMAN_EXACT_LIMIT = 9_007_199_254_740_992L

        fun human(b: Long): String {
            if (b < 1024) return "$b B"
            // Above 2^53 doubles are no longer exact; keep the original formatter for those rare values.
            if (b > HUMAN_EXACT_LIMIT) return String.format(Locale.US, "%.2f GB", b / 1073741824.0)
            return when {
                b < 1024 * 1024 -> humanScaled(b, 1024L, 10L, " KB")
                b < 1024L * 1024 * 1024 -> humanScaled(b, 1048576L, 10L, " MB")
                else -> humanScaled(b, 1073741824L, 100L, " GB")
            }
        }

        private fun humanScaled(b: Long, divisor: Long, scale: Long, unit: String): String {
            var whole = b / divisor
            val remainder = b % divisor
            var frac = (remainder * scale + divisor / 2) / divisor
            if (frac >= scale) {
                whole++
                frac = 0
            }
            val digits = if (scale == 10L) frac.toString()
                else if (frac < 10) "0$frac" else frac.toString()
            return "$whole.$digits$unit"
        }

        fun formatDuration(ms: Long): String {
            val elapsed = ms.coerceAtLeast(0L)
            val seconds = elapsed / 1000L
            return when {
                seconds < 60L -> {
                    var whole = seconds
                    var frac = (elapsed % 1000L * 10L + 500L) / 1000L
                    if (frac >= 10L) {
                        whole++
                        frac = 0L
                    }
                    "$whole.$frac 秒"
                }
                seconds < 3600L -> "${seconds / 60} 分 ${seconds % 60} 秒"
                else -> "${seconds / 3600} 小时 ${seconds % 3600 / 60} 分"
            }
        }
    }
}

@Composable
fun AdgodApp(state: AppState) {
    LaunchedEffect(Unit) { state.onUiReady() }
    val controller = remember {
        ThemeController(ColorSchemeMode.Dark, keyColor = Gold)
    }
    val dockColors = remember { LiquidDockDefaults.colors() }
    val dockSelect = remember(state) { { index: Int -> state.switchTab(index) } }
    val performanceRecordingEnabled = state.performanceRecordingEnabled
    MochiTheme(
        controller = controller,
        materials = remember { mochiGlassMaterials() },
    ) {
        SideEffect {
            // Frame recording is opt-in; when disabled, skip building the page/overlay
            // context strings that would otherwise be allocated on every recomposition.
            if (!performanceRecordingEnabled) return@SideEffect
            val page = when (state.tab) {
                0 -> "首页 / Column 滚动"
                1 -> "深度优化 / Column 滚动"
                2 -> "空间分析 / Column 滚动"
                else -> "设置页 / LazyColumn"
            }
            val overlay = when {
                state.textDialogTitle != null -> "弹窗 ${state.textDialogTitle}"
                state.selection != null -> "扫描选择弹窗 ${state.selection?.label}"
                state.browseTarget != null -> "文件夹浏览弹窗"
                state.showTrash -> "回收站弹窗"
                state.configName != null -> "配置编辑弹窗"
                state.showConfigMenu -> "配置选择弹窗"
                state.showCmd -> "ROOT 命令弹窗"
                else -> "无弹窗"
            }
            val surfaces = when (state.tab) {
                0 -> "LiquidDock 液态玻璃 + Mochi mochiGlassMaterials + ProminentGlass"
                3 -> "LiquidDock 液态玻璃 + Mochi mochiGlassMaterials + MochiListSection"
                else -> "LiquidDock 液态玻璃 + Mochi mochiGlassMaterials + StaticCard"
            }
            state.updatePerformanceUiContext(surfaces, "$page / $overlay")
        }
        // 底栏留白只依赖窗口宽度，页面无需在测量时子组合。
        val bottomPad = dockClear(LocalConfiguration.current.screenWidthDp.dp, hasAction = false)
        // 页面正文每次绘制只执行一次：RecordOnce 图层负责上屏与 backdrop 回放两遍。
        val pageReplay = remember { BackdropReplay() }
        val pageOnDraw: ContentDrawScope.() -> Unit = remember(pageReplay) {
            val onDraw: ContentDrawScope.() -> Unit = {
                pageReplay.replay = true
                try {
                    drawContent()
                } finally {
                    pageReplay.replay = false
                }
            }
            onDraw
        }
        val backdrop = if (Build.VERSION.SDK_INT >= 31) {
            rememberLayerBackdrop(onDraw = pageOnDraw)
        } else null
        val capture = if (backdrop == null) Modifier else Modifier
            .graphicsLayer { }
            .layerBackdrop(backdrop)
            .backdropRecordOnce(pageReplay)
        Box(Modifier.fillMaxSize()) {
            // 背景和滚动内容一起采样，底栏留在同级，避免透镜采到自身。
            Box(Modifier.fillMaxSize().then(capture)) {
                BackdropArt()
                Column(Modifier.fillMaxSize().statusBarsPadding()) {
                    TopBar(state)
                    when (state.tab) {
                        0 -> HomePage(state, bottomPad)
                        1 -> TaskPage(state, "深度优化", "opt",
                            "Dex2oat 全量编译耗时较长（3~10 分钟），建议插电时执行；" +
                                "数据库瘦身先 WAL 合并 + integrity_check 通过才 VACUUM，绝不删库；" +
                                "安装包与日志文件先扫描勾选，确认后删除。", bottomPad)
                        2 -> TaskPage(state, "空间分析", "analysis",
                            "分析本身不会删除任何文件。重复文件用 SHA256 验真、残留与已安装包名比对、" +
                                "大文件列出 TOP100，缓存与占用排行定位空间占用来源。" +
                                "重复/残留/旧文件/缓存排行/失效链接可点「处理」勾选删除。", bottomPad)
                        else -> SettingsPage(state, bottomPad)
                    }
                }
            }

            LiquidDock(
                backdrop = backdrop,
                tabs = remember { TabNames.map { LiquidDockTab(it) } },
                selectedIndex = state.tab,
                onSelect = dockSelect,
                colors = dockColors,
                modifier = Modifier
                    .align(Alignment.BottomCenter)
                    .fillMaxWidth()
                    .navigationBarsPadding()
                    .padding(bottom = DockBottomGap),
            )
        }
        Dialogs(state)
    }
}

@Composable
private fun BackdropArt() {
    Box(
        Modifier.fillMaxSize()
            // 静态背景单独保留硬件层；页面滚动和底栏采样复用纹理。
            .graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }
            .drawWithCache {
                val background = Brush.verticalGradient(listOf(BgTop, BgBottom))
                val glows = listOf(
                    Triple(Offset(size.width * 0.85f, size.height * 0.08f), size.width * 0.55f, Gold),
                    Triple(Offset(size.width * 0.05f, size.height * 0.35f), size.width * 0.5f, Color(0xFF4ECDC4)),
                    Triple(Offset(size.width * 0.95f, size.height * 0.62f), size.width * 0.5f, Color(0xFFA855F7)),
                    Triple(Offset(size.width * 0.15f, size.height * 0.9f), size.width * 0.55f, Color(0xFFFF2D92)),
                ).map { (center, radius, color) ->
                    Triple(center, radius, Brush.radialGradient(
                        listOf(color.copy(alpha = 0.16f), Color.Transparent), center = center, radius = radius))
                }
                onDrawBehind {
                    drawRect(background)
                    for ((center, radius, brush) in glows) {
                        drawCircle(brush = brush, radius = radius, center = center)
                    }
                }
            },
    )
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun TopBar(state: AppState) {
    val reduceMotion = mochiReduceMotion()
    val fontScale = LocalDensity.current.fontScale
    BoxWithConstraints(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 12.dp)) {
        FlowRow(
            Modifier.fillMaxWidth(),
            maxItemsInEachRow = if (maxWidth >= 320.dp * fontScale) 2 else 1,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Column(Modifier.weight(1f).align(Alignment.CenterVertically)) {
                Text(TabNames[state.tab], style = MochiTheme.textStyles.titleLarge,
                    modifier = Modifier.tabSwap(state.tab).semantics { heading() })
                Text("adgod 3.6.1 · 全部本地执行",
                    style = MochiTheme.textStyles.footnote,
                    color = MochiTheme.colorScheme.onSurfaceVariant)
            }
            val (targetDot, label) = when (state.rootOk) {
                true -> Color(0xFF34C759) to "ROOT 已授权"
                false -> Color(0xFFFF5A52) to "未授权"
                null -> Color(0xFFA8B0C0) to "检测中"
            }
            // 状态点只在绘制/图层读动画；减少动效时颜色与缩放直接落位。
            val dot = animateColorAsState(
                targetValue = targetDot,
                animationSpec = if (reduceMotion) snap() else tween(durationMillis = 240, easing = FastOutSlowInEasing),
                label = "rootDot",
            )
            val dotScale = animateFloatAsState(
                targetValue = if (state.rootOk == null) 0.7f else 1f,
                animationSpec = if (reduceMotion) snap() else spring(dampingRatio = 0.5f, stiffness = 520f),
                label = "rootDotScale",
            )
            val pill = remember { MutableInteractionSource() }
            val indication = LocalIndication.current
            Row(
                Modifier.heightIn(min = 48.dp).clip(CircleShape)
                    .align(Alignment.CenterVertically)
                    .pressRebound(pill, depth = 0.04f)
                    .background(Color.White.copy(alpha = 0.10f))
                    .semantics {
                        contentDescription = if (state.rootOk == null) "ROOT 状态：$label，请稍候"
                            else "ROOT 状态：$label，点击重新检测"
                        if (state.rootOk == null) progressBarRangeInfo = ProgressBarRangeInfo.Indeterminate
                        role = Role.Button
                    }
                    .clickable(
                        interactionSource = pill, indication = indication, role = Role.Button,
                        enabled = state.rootOk != null,
                        onClickLabel = "重新检测 ROOT 权限",
                    ) { state.checkRoot() }
                    .padding(horizontal = 12.dp, vertical = 7.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Box(
                    Modifier.size(8.dp).clip(CircleShape).graphicsLayer {
                        scaleX = dotScale.value
                        scaleY = dotScale.value
                    }.drawBehind { drawCircle(dot.value) },
                )
                Text(label, style = MochiTheme.textStyles.footnote,
                    modifier = Modifier.clearAndSetSemantics { })
            }
        }
    }
}

@Composable
private fun Modifier.pageScroll(bottomPad: Dp): Modifier =
    fillMaxSize().verticalScroll(rememberScrollState(), overscrollEffect = null)
        .padding(start = 16.dp, end = 16.dp, top = 8.dp, bottom = bottomPad)

private val LiteralInputOptions = KeyboardOptions(
    capitalization = KeyboardCapitalization.None,
    autoCorrectEnabled = false,
)

private fun Modifier.targetText(value: String): Modifier =
    clearAndSetSemantics { text = AnnotatedString(value) }

@Composable
private fun DialogNote(text: String, modifier: Modifier = Modifier, semanticText: String = text) {
    Text(
        text,
        style = MochiTheme.textStyles.footnote,
        color = MochiTheme.colorScheme.onSurfaceVariant,
        modifier = modifier.padding(horizontal = 8.dp, vertical = 6.dp).targetText(semanticText),
    )
}

@Composable
private fun ListEmptyState(icon: String, title: String, message: String) {
    Column(
        Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 24.dp)
            // 空态/加载态是异步到达的：不给 liveRegion 时 TalkBack 停在打开时的焦点上，
            // 不会知道“正在扫描”已经变成“没有匹配”或“读取失败”。
            .semantics(mergeDescendants = true) { liveRegion = LiveRegionMode.Polite },
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        GoldIcon(icon)
        Text(title, color = GoldLight,
            style = MochiTheme.textStyles.titleMedium.copy(textAlign = TextAlign.Center))
        Text(message, color = MochiTheme.colorScheme.onSurfaceVariant,
            style = MochiTheme.textStyles.footnote.copy(textAlign = TextAlign.Center))
    }
}

// 弹窗尺寸指标：上限取自真实窗口，而不是写死的 640dp。横屏、分屏、大字体矮窗口里，
// 固定 640dp 的卡片会越过 Dialog 可视区，标题和底部动作被裁掉。
// 参数对照 GitHub Primer Dialog.module.css:139 `max-height: calc(100dvh - 64px)`，
// 以及同文件 242-244 的短窗口档 `@media (max-height: 280px)` → `calc(100dvh - 12px)`；
// 内容上限仍沿用本地的 640dp，不因窗口更大就无限制拉长。
// 下限只兜底非正数：自由窗口/分屏能压到 120dp 以下，固定 120dp 下限反而会越过窗口。
// 光有上限还不够：Primer 的 header/footer 是 flex-shrink:0，正文独占滚动区，所以
// 「标题 + 动作条」的预算必须显式从上限里扣掉；dp 不随 fontScale 缩放，大字号下
// 同样的 dp 能装下的行数更少，因此按 fontScale 折算 chrome 预算，扣掉后不足 160dp
// 进入紧凑档（标题单行省略、内边距收窄、动作条更早两列并排）。
// 正文预算不足 48dp 时标题让位：Primer Dialog.tsx:283 的 MIN_BODY_HEIGHT 就是 48，
// 正文被挤到 48 以下时它降级动作条而不是留空正文；本地对应做法是保住正文与动作，
// 标题只保留 paneTitle 朗读，视觉上不再占行。
private class DialogMetrics(val maxHeight: Dp, val compact: Boolean, val hideTitle: Boolean)

// 纯函数：窗口高 + 字号 → 卡片上限与两档降级，便于用数值表核对。
private fun dialogMetricsOf(windowHeight: Dp, fontScale: Float): DialogMetrics {
    val margin = if (windowHeight < 280.dp) 12.dp else 64.dp
    val maxHeight = (windowHeight - margin).coerceAtLeast(1.dp).coerceAtMost(640.dp)
    // 标题一行 + 动作条一行 + 内外间距在 1x 下约 132dp，随字号等比放大。
    val bodyBudget = maxHeight - 132.dp * fontScale
    return DialogMetrics(
        maxHeight = maxHeight,
        compact = bodyBudget < 160.dp,
        hideTitle = bodyBudget < 48.dp,
    )
}

// 实测约束与配置值取小：分屏/自由窗口下 screenHeightDp 可能滞后，软键盘弹起时
// 配置也不含 IME；Dialog 窗口当帧的 maxHeight 才是真正能用的高度。
// 实测值非正时退回配置值，避免测量异常把卡片压成 1dp。
@Composable
private fun dialogMetrics(measuredHeight: Dp): DialogMetrics {
    val configured = LocalConfiguration.current.screenHeightDp.dp
    val windowHeight = if (measuredHeight > 0.dp) minOf(configured, measuredHeight) else configured
    return dialogMetricsOf(windowHeight, LocalDensity.current.fontScale)
}

// Dialog 自带窗口；这里只读取当帧可用高度，不铺满窗口。铺满会让整屏都落在
// 对话框窗口内，系统就再也判定不出「点在窗外」，点遮罩关闭会失效。
@Composable
private fun DialogFrame(
    onDismissRequest: () -> Unit,
    content: @Composable (Dp) -> Unit,
) {
    Dialog(onDismissRequest = onDismissRequest) {
        BoxWithConstraints(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
            content(maxHeight)
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun FormDialog(
    title: String,
    onDismissRequest: () -> Unit,
    actions: @Composable FlowRowScope.() -> Unit,
    content: @Composable ColumnScope.() -> Unit,
) {
    DialogFrame(onDismissRequest) { measured ->
        val metrics = dialogMetrics(measured)
        StaticCard(
            modifier = Modifier.heightIn(max = metrics.maxHeight)
                .padding(vertical = if (metrics.compact) 6.dp else 12.dp)
                .popIn()
                .semantics { paneTitle = title },
        ) {
            if (!metrics.hideTitle) {
                Text(title, style = MochiTheme.textStyles.titleMedium, color = GoldLight,
                    maxLines = if (metrics.compact) 1 else Int.MAX_VALUE,
                    overflow = if (metrics.compact) TextOverflow.Ellipsis else TextOverflow.Clip,
                    modifier = Modifier.padding(horizontal = 18.dp,
                        vertical = if (metrics.compact) 8.dp else 14.dp)
                        .semantics { heading() })
            }
            Column(
                Modifier.weight(1f, fill = false)
                    .verticalScroll(rememberScrollState(), overscrollEffect = null)
                    .padding(horizontal = 18.dp, vertical = 6.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
                content = content,
            )
            val formFontScale = LocalDensity.current.fontScale
            // 紧凑档把两列阈值一起下调：按钮本身不会缩小，矮窗口里更需要它们并排。
            val twoColumnAt = if (metrics.compact) 200.dp else 260.dp
            BoxWithConstraints(
                Modifier.fillMaxWidth().padding(if (metrics.compact) 10.dp else 18.dp),
            ) {
                FlowRow(
                    Modifier.fillMaxWidth(),
                    maxItemsInEachRow = if (maxWidth >= twoColumnAt * formFontScale) 2 else 1,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                    content = actions,
                )
            }
        }
    }
}

@Composable
private fun HomePage(state: AppState, bottomPad: Dp) {
    Column(
        Modifier.pageScroll(bottomPad),
        verticalArrangement = Arrangement.spacedBy(20.dp),
    ) {
        Hero(state)
        StatsRow(state)
        TaskSection(state, "基础清理", "basic")
        TaskSection(state, "缓存清理", "cache")
        LogCard(state)
    }
}

// Mochi 0.3.0 的列表卡片在测量普通 Column 时会查询子树对齐线。
// 报告、说明和统计只需背景，避免在父节点放置前触发子树布局。
// rim=true 时叠加液态玻璃沿边高光（金→青→紫渐变 + 顶部高光），不额外增加布局层级。
@Composable
private fun StaticCard(
    modifier: Modifier = Modifier,
    rim: Boolean = false,
    rimLive: Boolean = false,
    content: @Composable ColumnScope.() -> Unit,
) {
    Column(
        modifier.fillMaxWidth()
            .background(MochiTheme.colorScheme.surfaceContainer, CardShape)
            .border(1.dp, Color.White.copy(alpha = 0.10f), CardShape)
            .then(if (rim) Modifier.glassRim(rimLive) else Modifier),
        content = content,
    )
}

@Composable
private fun Hero(state: AppState) {
    val intro = remember { state.claimIntro("home.hero") }
    val itemsSemantic = remember(state.totalItems) { "${state.totalItems} 项" }
    val releasedSemanticText = remember(state.totalBytes) {
        "释放 ${AppState.human(state.totalBytes)}"
    }
    val cleanButtonModifier: Modifier = remember { Modifier.fillMaxWidth().heightIn(min = 54.dp) }
    val startClean = remember(state) {
        { if (state.running) state.toast("正在执行，请稍候") else state.confirmAll() }
    }
    StaticCard(
        modifier = Modifier.enterRise(0, intro),
        rim = true,
        rimLive = state.running,
    ) {
        Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("累计处理", style = MochiTheme.textStyles.footnote,
                color = MochiTheme.colorScheme.onSurfaceVariant)
            val onSurfaceVariant = MochiTheme.colorScheme.onSurfaceVariant
            val onSurface = MochiTheme.colorScheme.onSurface
            val bodyStyle = MochiTheme.textStyles.body
            val displayStyle = MochiTheme.textStyles.displayMedium
            val unitStyle = remember(onSurfaceVariant, bodyStyle) {
                bodyStyle.toSpanStyle().copy(color = onSurfaceVariant)
            }
            val countStyle = remember(onSurface, displayStyle) {
                displayStyle.copy(color = onSurface)
            }
            RollingHeroCount(
                target = state.totalItems,
                semanticText = itemsSemantic,
                unitStyle = unitStyle,
                countStyle = countStyle,
            )
            RollingReleasedText(
                target = state.totalBytes,
                semanticText = releasedSemanticText,
            )
            Row(verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Box(
                    Modifier.size(7.dp)
                        .then(if (state.running) Modifier.statusPulse() else Modifier)
                        .clip(CircleShape)
                        .background(if (state.running) Cyan
                            else MochiTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.6f)),
                )
                Text(if (state.running) "执行中…" else "就绪",
                    style = MochiTheme.textStyles.footnote,
                    color = MochiTheme.colorScheme.onSurfaceVariant)
            }
            Spacer(Modifier.height(8.dp))
            MochiButton(
                onClick = startClean,
                style = MochiButtonStyle.ProminentGlass,
                enabled = !state.running,
                modifier = cleanButtonModifier,
            ) { Text(if (state.running) "执行中…" else "开始一键清理") }
        }
    }
}

// 滚动数字叶子组件：状态读取限制在此处，目标值变化时父 Hero 不参与每帧重组。
@Composable
private fun RollingHeroCount(
    target: Long,
    semanticText: String,
    unitStyle: SpanStyle,
    countStyle: TextStyle,
) {
    val items = rollingCount(target)
    val countText = buildAnnotatedString {
        append(items.toString())
        pushStyle(unitStyle)
        append(" 项")
        pop()
    }
    BasicText(countText,
        style = countStyle,
        modifier = Modifier.targetText(semanticText))
}

@Composable
private fun RollingReleasedText(target: Long, semanticText: String) {
    val released = rollingCount(target)
    Text("释放 ${AppState.human(released)}",
        modifier = Modifier.targetText(semanticText),
        style = MochiTheme.textStyles.body, color = Cyan)
}

@Composable
private fun RollingBytesStatCell(
    label: String,
    target: Long,
    modifier: Modifier,
    semanticValue: String,
) {
    val released = rollingCount(target)
    StatCell(label, AppState.human(released), modifier, semanticValue)
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun StatsRow(state: AppState) {
    val intro = remember { state.claimIntro("home.stats") }
    val lastDuration = remember(state.lastMs) {
        if (state.lastMs < 0) "—" else AppState.formatDuration(state.lastMs)
    }
    val totalSemantic = remember(state.totalBytes) { AppState.human(state.totalBytes) }
    val fontScale = LocalDensity.current.fontScale
    BoxWithConstraints(Modifier.fillMaxWidth().enterRise(1, intro)) {
        // 110dp 文字与内边距预算，另留两处 10dp 间隔；窄屏/大字号改为纵排。
        val columns = if (maxWidth >= 110.dp * fontScale * 3 + 20.dp) 3 else 1
        FlowRow(
            Modifier.fillMaxWidth(),
            maxItemsInEachRow = columns,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            StatCell("清理任务", "$CleanTaskCount 项", Modifier.weight(1f))
            RollingBytesStatCell("已释放", state.totalBytes, Modifier.weight(1f),
                semanticValue = totalSemantic)
            StatCell("上次耗时", lastDuration, Modifier.weight(1f))
        }
    }
}

@Composable
private fun StatCell(label: String, value: String, modifier: Modifier, semanticValue: String = value) {
    Box(modifier.targetText("$label $semanticValue")) {
        StaticCard {
            Column(Modifier.padding(horizontal = 14.dp, vertical = 14.dp)) {
                Text(value, style = MochiTheme.textStyles.titleMedium, color = GoldLight)
                Text(label, style = MochiTheme.textStyles.footnote,
                    color = MochiTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

@Composable
private fun TaskSection(state: AppState, header: String, group: String) {
    val tasks = remember(group) { Cleaner.TASKS.filter { it[2] == group } }
    val intro = remember { state.claimIntro("tasks.$group") }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(header, style = MochiTheme.textStyles.titleMedium, color = GoldLight,
            modifier = Modifier.semantics { heading() })
        tasks.forEachIndexed { index, task ->
            // 任务行逐行 45ms 错峰上浮，最多 6 级；首屏后不再重放。
            TaskRow(state, task[0], task[1], task[4], Modifier.enterRise(index + 1, intro))
        }
    }
}

/** 任务 id -> mochi-icons Ionicons 名称（金色描边，替代 emoji）。 */
private fun taskIcon(id: String): String = when (id) {
    "trash1" -> "trash"; "scan" -> "brush"; "empty" -> "document"
    "logcat" -> "reader"; "f2fs" -> "hardware-chip"; "app" -> "phone-portrait"
    "system" -> "settings"; "wx" -> "chatbubble"; "qq" -> "chatbubbles"
    "dy" -> "play"; "dex2" -> "flash"; "sjk" -> "server"; "guilei" -> "folder-open"
    "mover" -> "archive"; "apkclean" -> "cube"; "thumbclean" -> "image"
    "dbvacuum" -> "layers"; "memtrim" -> "speedometer"; "emptydir" -> "folder"
    "logfiles" -> "document-text"; "dupscan" -> "copy"; "bigfiles" -> "file-tray-full"
    "corpse" -> "skull"; "storage" -> "pie-chart"; "oldfile" -> "time"
    "cachetop" -> "trophy"; "apptop" -> "bar-chart"; "brokenlink" -> "unlink"
    else -> "help-circle"
}

@Composable
private fun GoldIcon(name: String) {
    MochiIonicon(name, tint = GoldLight, size = 22.dp)
}

// 动效参数取自 LeiBox 动效收藏的实测帧（弹簧 400/26 ≈ 阻尼比 0.65、胶囊滑动
// cubic-bezier(.18,.95,.25,1.08) 过冲 8%）与 mochi-compose / Jetchat 的同类实现：
// 按下 90ms 快速内缩、松手用欠阻尼弹簧弹回；入场统一 0.65/400。
// 全部只改 graphicsLayer / draw 阶段，不参与测量，也不做实时模糊。
private val PressIn: AnimationSpec<Float> = tween(durationMillis = 90, easing = FastOutSlowInEasing)
private val PressOut: AnimationSpec<Float> = spring(dampingRatio = 0.55f, stiffness = 480f)
private val EntrySpring: AnimationSpec<Float> = spring(dampingRatio = 0.65f, stiffness = 400f)
private val RollSpring: AnimationSpec<Float> = spring(dampingRatio = 0.82f, stiffness = 240f)
// 勾选回弹：mochi-compose MarkSpring response 0.3s / damping 0.6 → 刚度 (2π/0.3)² ≈ 439，
// 过冲约 9.5%，与 LeiBox 复选框 linear() 的 9.4% 过冲一致。
private val CheckSpring: AnimationSpec<Float> = spring(dampingRatio = 0.6f, stiffness = 439f)
private val TabSwap: AnimationSpec<Float> = tween(durationMillis = 220, easing = FastOutSlowInEasing)

// 按压进度 0..1：收集按下状态，只驱动图层，不换布局节点。
@Composable
private fun pressProgress(source: MutableInteractionSource): State<Float> {
    val pressed by source.collectIsPressedAsState()
    val reduceMotion = mochiReduceMotion()
    return animateFloatAsState(
        targetValue = if (pressed) 1f else 0f,
        animationSpec = if (reduceMotion) snap() else if (pressed) PressIn else PressOut,
        label = "pressProgress",
    )
}

@Composable
private fun Modifier.pressRebound(
    source: MutableInteractionSource,
    depth: Float,
): Modifier {
    val press = pressProgress(source)
    return graphicsLayer {
        val scale = 1f - depth * press.value
        scaleX = scale
        scaleY = scale
    }
}

// 弹性入场：首屏卡片 14dp 上浮 + 0.98→1 缩放 + 渐显，最多 6 级、每级 45ms。
// animate=false 时返回原 Modifier（切回看过的页面不重放）。
@Composable
private fun Modifier.enterRise(order: Int, animate: Boolean): Modifier {
    if (!animate || mochiReduceMotion()) return this
    val density = LocalDensity.current
    val risePx = remember(density) { with(density) { 14.dp.toPx() } }
    val progress = remember { Animatable(0f) }
    LaunchedEffect(progress) {
        delay((order.coerceIn(0, 6) * 45).toLong())
        progress.animateTo(1f, EntrySpring)
    }
    return graphicsLayer {
        val p = progress.value.coerceIn(0f, 1f)
        alpha = p
        translationY = (1f - p) * risePx
        val scale = 0.98f + 0.02f * p
        scaleX = scale
        scaleY = scale
    }
}

// 弹窗弹入：0.94→1 缩放 + 渐显，方向与底栏胶囊一致（共享元素展开的轻量版）。
@Composable
private fun Modifier.popIn(): Modifier {
    if (mochiReduceMotion()) return this
    val progress = remember { Animatable(0f) }
    LaunchedEffect(progress) { progress.animateTo(1f, EntrySpring) }
    return graphicsLayer {
        val p = progress.value.coerceIn(0f, 1f)
        alpha = p
        val scale = 0.94f + 0.06f * p
        scaleX = scale
        scaleY = scale
    }
}

// 数字滚动：只对数值本身做弹簧插值，再交给原格式化函数，不逐位排版（date-reel 的等价实现）。
@Composable
private fun rollingCount(target: Long): Long {
    if (mochiReduceMotion()) return target
    val animated = animateFloatAsState(
        targetValue = target.toFloat(),
        animationSpec = RollSpring,
        label = "rollingCount",
    )
    val value = animated.value
    // Float 只能精确表示 2^24 以内的整数，落位必须恢复真实 Long。
    return if (value == target.toFloat()) target else value.toLong().coerceAtLeast(0L)
}

// 顶栏标题换页：key 变化时从 0.25 透明度 + 6dp 下方位移淡入，只写图层，不参与测量。
// 首次组合保持稳定，避免首帧闪烁；系统减少动效时直接落在终态。
@Composable
private fun Modifier.tabSwap(key: Any): Modifier {
    val reduceMotion = mochiReduceMotion()
    val density = LocalDensity.current
    val swapPx = remember(density) { with(density) { 6.dp.toPx() } }
    val progress = remember { Animatable(1f) }
    val first = remember { booleanArrayOf(true) }
    LaunchedEffect(key, reduceMotion) {
        if (reduceMotion) {
            progress.snapTo(1f)
            first[0] = false
            return@LaunchedEffect
        }
        if (first[0]) {
            first[0] = false
            progress.snapTo(1f)
            return@LaunchedEffect
        }
        progress.snapTo(0f)
        progress.animateTo(1f, TabSwap)
    }
    return graphicsLayer {
        val p = progress.value.coerceIn(0f, 1f)
        alpha = 0.25f + 0.75f * p
        translationY = (1f - p) * swapPx
    }
}

// 执行中状态点呼吸：只有运行中且未开启减少动效才创建无期限动画；亮度 0.45↔1，
// 缩放 0.94↔1.04，往返 1.8s；只在图层阶段变化，不触发重组或测量。
@Composable
private fun Modifier.statusPulse(): Modifier {
    if (mochiReduceMotion()) return this
    val transition = rememberInfiniteTransition(label = "statusPulse")
    val pulse: State<Float> = transition.animateFloat(
        initialValue = 0.45f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 900, easing = FastOutSlowInEasing),
            repeatMode = RepeatMode.Reverse,
        ),
        label = "statusPulseAlpha",
    )
    return graphicsLayer {
        val value = pulse.value.coerceIn(0f, 1f)
        alpha = value
        val scale = 0.86f + 0.18f * value
        scaleX = scale
        scaleY = scale
    }
}

// 液态玻璃沿边高光：金→青→紫 1.2dp 渐变描边 + 顶部 0.42 高度白色高光。
// brush 按尺寸缓存；运行中只让描边透明度在 0.35..0.9 呼吸，不做模糊/阴影重建。
@Composable
private fun Modifier.glassRim(live: Boolean): Modifier {
    // 呼吸属于无期限动画：系统/应用关掉动态效果时直接停在静态高光。
    val rimAlpha: State<Float> = if (live && !mochiReduceMotion()) {
        val transition = rememberInfiniteTransition(label = "glassRim")
        transition.animateFloat(
            initialValue = 0.35f,
            targetValue = 0.9f,
            animationSpec = infiniteRepeatable(
                animation = tween(durationMillis = 1800, easing = FastOutSlowInEasing),
                repeatMode = RepeatMode.Reverse,
            ),
            label = "glassRimAlpha",
        )
    } else {
        remember { mutableStateOf(0.55f) }
    }
    // 卡片（如流式日志）重组时复用同一个 drawWithCache 元素，避免重建画笔与描边缓存。
    return remember(rimAlpha) {
        drawWithCache {
            if (size.minDimension <= 0f) return@drawWithCache onDrawBehind { }
            val rim = Brush.linearGradient(
                colors = listOf(
                    Gold.copy(alpha = 0.75f),
                    Cyan.copy(alpha = 0.45f),
                    Color(0xFFA855F7).copy(alpha = 0.6f),
                ),
                start = Offset.Zero,
                end = Offset(size.width, size.height),
            )
            val gloss = Brush.verticalGradient(
                colors = listOf(Color.White.copy(alpha = 0.10f), Color.Transparent),
                startY = 0f,
                endY = size.height * 0.42f,
            )
            val stroke = Stroke(width = 1.2.dp.toPx())
            val radius = CornerRadius(20.dp.toPx(), 20.dp.toPx())
            onDrawBehind {
                val alpha = rimAlpha.value.coerceIn(0f, 1f)
                drawRoundRect(brush = rim, cornerRadius = radius, style = stroke, alpha = alpha)
                drawRoundRect(
                    brush = gloss,
                    size = Size(size.width, size.height * 0.42f),
                    cornerRadius = radius,
                    alpha = alpha * 0.9f,
                )
            }
        }
    }
}

// 按下 90ms 回弹到 0.94（弹簧松手），底色插值只发生在绘制阶段，避免整页重组。
@Composable
private fun FlatButton(
    text: String,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    destructive: Boolean = false,
    onClick: () -> Unit,
) {
    val source = remember { MutableInteractionSource() }
    val press = pressProgress(source)
    val focused by source.collectIsFocusedAsState()
    val density = LocalDensity.current
    val backgroundColor = if (destructive) MochiTheme.colorScheme.error else Gold
    val contentColor = if (destructive) MochiTheme.colorScheme.error else GoldLight
    val focusRing = remember(enabled, focused, contentColor, density) {
        Modifier.drawWithCache {
            if (!enabled || !focused) return@drawWithCache onDrawBehind { }
            val inset = 1.dp.toPx()
            val radius = CornerRadius(size.height / 2f, size.height / 2f)
            val stroke = Stroke(width = 2.dp.toPx())
            onDrawBehind {
                drawRoundRect(
                    color = contentColor,
                    topLeft = Offset(inset, inset),
                    size = Size((size.width - 2 * inset).coerceAtLeast(0f),
                        (size.height - 2 * inset).coerceAtLeast(0f)),
                    cornerRadius = radius,
                    style = stroke,
                )
            }
        }
    }
    val fill = remember(press, backgroundColor, enabled, density) {
        Modifier.drawWithCache {
            val radius = CornerRadius(size.height / 2f, size.height / 2f)
            onDrawBehind {
                val amount = if (enabled) press.value else 0f
                drawRoundRect(
                    color = backgroundColor.copy(alpha = 0.14f + 0.18f * amount),
                    cornerRadius = radius,
                )
            }
        }
    }
    Box(
        modifier.sizeIn(minWidth = 48.dp, minHeight = 48.dp)
            .clickable(interactionSource = source, indication = null, enabled = enabled,
                role = Role.Button, onClick = onClick)
            .then(focusRing)
            .padding(vertical = 5.dp),
        contentAlignment = Alignment.Center,
        propagateMinConstraints = true,
    ) {
        Box(
            Modifier.graphicsLayer {
                val scale = if (enabled) 1f - 0.06f * press.value else 1f
                scaleX = scale
                scaleY = scale
            }.then(fill).padding(horizontal = 8.dp, vertical = 6.dp),
            contentAlignment = Alignment.Center,
        ) {
            Text(text, style = MochiTheme.textStyles.footnote,
                color = if (enabled) contentColor else contentColor.copy(alpha = 0.45f))
        }
    }
}

@Composable
private fun TaskRow(
    state: AppState,
    id: String,
    title: String,
    desc: String,
    modifier: Modifier = Modifier,
) {
    val analysis = Cleaner.isAnalysisTask(id)
    val selectable = Cleaner.isSelectable(id)
    val taskFontScale = LocalDensity.current.fontScale
    BoxWithConstraints(modifier.fillMaxWidth().rowSurface(null).padding(horizontal = 12.dp, vertical = 10.dp)) {
        FlowRow(
            Modifier.fillMaxWidth(),
            maxItemsInEachRow = if (maxWidth >= 400.dp * taskFontScale) 2 else 1,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
            itemVerticalAlignment = Alignment.CenterVertically,
        ) {
            Row(Modifier.weight(1f), horizontalArrangement = Arrangement.spacedBy(10.dp),
                verticalAlignment = Alignment.CenterVertically) {
                GoldIcon(taskIcon(id))
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text(title, style = MochiTheme.textStyles.body, color = MochiTheme.colorScheme.onSurface)
                    if (desc.isNotEmpty()) {
                        Text(desc, style = MochiTheme.textStyles.footnote,
                            color = MochiTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp)) {
                if (selectable) {
                    FlatButton(if (analysis) "处理" else "选择",
                        modifier = Modifier.semantics { contentDescription = "$title：选择候选项目" },
                        enabled = !state.running) {
                        state.runTask(id, title, select = true)
                    }
                }
                if (analysis || !selectable) {
                    FlatButton(if (analysis) "分析" else "清理",
                        modifier = Modifier.semantics {
                            contentDescription = if (analysis) "$title：只分析不删除" else "$title：开始清理"
                        },
                        enabled = !state.running) { state.runTask(id, title) }
                }
            }
        }
    }
}

@Composable
private fun TaskPage(state: AppState, title: String, group: String,
                     tip: String, bottomPad: Dp) {
    // 任务数固定，滚动时保留任务行、说明和日志，避免离屏预取和复用。
    val tipIntro = remember { state.claimIntro("tasks.$group.tip") }
    Column(
        Modifier.pageScroll(bottomPad),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        if (group == "analysis") LogCard(state, "分析结果与执行日志")
        TaskSection(state, title, group)
        StaticCard(modifier = Modifier.enterRise(0, tipIntro), rim = true) {
            Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("说明", style = MochiTheme.textStyles.titleMedium, color = GoldLight)
                Text(tip, style = MochiTheme.textStyles.body,
                    color = MochiTheme.colorScheme.onSurfaceVariant)
            }
        }
        if (group != "analysis") LogCard(state)
    }
}

@Composable
private fun LogCard(state: AppState, header: String = "执行日志") {
    val reduceMotion = mochiReduceMotion()
    val lines = state.logLines
    val text = remember(lines) {
        state.logAnnotationCache.annotate(if (lines.isEmpty()) listOf("暂无日志") else lines)
    }
    StaticCard(rim = true) {
        Column(Modifier.padding(horizontal = 16.dp, vertical = 12.dp)) {
            val logFontScale = LocalDensity.current.fontScale
            BoxWithConstraints(Modifier.fillMaxWidth()) {
                FlowRow(
                    Modifier.fillMaxWidth(),
                    maxItemsInEachRow = if (maxWidth >= 360.dp * logFontScale) 2 else 1,
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                    itemVerticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(header, style = MochiTheme.textStyles.body, color = GoldLight,
                        modifier = Modifier.weight(1f).semantics { heading() })
                    Row(Modifier.weight(1f), horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically) {
                        Text("最近 ${lines.size} 行", style = MochiTheme.textStyles.footnote,
                            color = MochiTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
                        FlatButton(if (state.logExpanded) "收起" else "展开",
                            modifier = Modifier.semantics {
                                contentDescription = "$header：调整预览高度"
                                stateDescription = if (state.logExpanded) "已展开" else "已收起"
                            }) {
                            state.logExpanded = !state.logExpanded
                        }
                    }
                }
            }
            // 展开/收起用轻微过冲的高度弹簧，取代原来的 110↔340dp 硬跳。
            val logHeight by animateDpAsState(
                targetValue = if (state.logExpanded) 340.dp else 110.dp,
                animationSpec = if (reduceMotion) snap() else spring(dampingRatio = 0.9f, stiffness = 320f),
                label = "logHeight",
            )
            LogText(state, text, Modifier.height(logHeight), fromEnd = true)
            Text("仅显示与复制最近记录；清空会删除全部本地日志",
                style = MochiTheme.textStyles.footnote,
                color = MochiTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(vertical = 8.dp))
            FlowRow(
                Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                FlatButton("复制最近") { state.copyLog() }
                FlatButton("日志预览") { state.openFullLog() }
                FlatButton("浏览路径") { state.openLogPaths(text) }
                FlatButton("清空全部", destructive = true) { state.confirmClearLog() }
            }
        }
    }
}

private val logPath = Regex("""(?m)(?:^|[ \t:：])(/(?!/|[ \t])[^\r\n]*)""")
private val dfPaths = Regex("""^(/\S+)\s+\S+\s+\S+\s+\S+\s+\d+%\s+(/.*)$""")
private val duplicateSize = Regex(""" \(\d+ 字节\)$""")
private val statsResetPattern = Regex("""(?m)^([ \t]*统计清零[ \t]*[=＝][ \t]*)1([ \t]*)$""")

// 按行缓存注解结果：日志追加时只对新增行跑正则，未变化行直接复用。
internal class LogAnnotationCache(private val limit: Int = 1024) {
    private val entries = LinkedHashMap<String, AnnotatedString>(128, 0.75f, true)

    fun annotate(lines: List<String>): AnnotatedString = buildAnnotatedString {
        for ((index, line) in lines.withIndex()) {
            if (index > 0) append("\n")
            val item = entries[line] ?: annotatedLog(line).also { fresh ->
                entries[line] = fresh
                if (entries.size > limit) {
                    val eldest = entries.entries.iterator()
                    if (eldest.hasNext()) {
                        eldest.next()
                        eldest.remove()
                    }
                }
            }
            append(item)
        }
    }
}

// Cleaner 的路径通常占到行尾。只剥离已知报告格式，文件名中的空格和括号原样保留。
private fun annotatedLog(body: String) = buildAnnotatedString {
    append(body)
    val style = SpanStyle(color = Cyan, textDecoration = TextDecoration.Underline)
    fun mark(start: Int, path: String) {
        addStyle(style, start, start + path.length)
        addStringAnnotation("path", path, start, start + path.length)
    }
    for (match in logPath.findAll(body)) {
        val field = match.groups[1] ?: continue
        val start = field.range.first
        val path = field.value
        val df = dfPaths.matchEntire(path)
        when {
            df != null -> {
                mark(start, df.groupValues[1])
                val mount = df.groupValues[2]
                mark(start + path.length - mount.length, mount)
            }
            body.startsWith("重复: ", start - 4) -> mark(start, path.replace(duplicateSize, ""))
            path.endsWith(" TOP20 ==") && body.startsWith("== ", body.lastIndexOf('\n', start) + 1) ->
                mark(start, path.removeSuffix(" TOP20 =="))
            else -> mark(start, path)
        }
    }
}

// 保持滚动正文为单个布局节点，不为每条路径创建可点击子布局。点击按实际折行后的字形命中。
@Composable
private fun LogText(state: AppState, text: AnnotatedString, modifier: Modifier, fromEnd: Boolean = false) {
    // 日志追加会频繁更新 text：布局结果与最新文本走状态/rememberUpdatedState，
    // 点击手势协程用 pointerInput(Unit) 常驻，避免每追加一行就重启手势检测。
    var layout by remember { mutableStateOf<TextLayoutResult?>(null) }
    val latestText by rememberUpdatedState(text)
    val baseStyle = MochiTheme.textStyles.footnote
    val logStyle = remember(baseStyle) {
        baseStyle.copy(
            fontFamily = FontFamily.Monospace, lineHeight = 17.sp, color = Color(0xFFD6DBE6))
    }
    BasicText(
        text = text,
        onTextLayout = { layout = it },
        modifier = modifier.fillMaxWidth().verticalScroll(
            rememberScrollState(), reverseScrolling = fromEnd, overscrollEffect = null)
            .pointerInput(Unit) {
                detectTapGestures { point ->
                    val result = layout ?: return@detectTapGestures
                    val current = latestText
                    val caret = result.getOffsetForPosition(point)
                    for (i in caret downTo caret - 1) {
                        if (i !in current.indices || !result.getBoundingBox(i).contains(point)) continue
                        val link = current.getStringAnnotations("path", i, i + 1).firstOrNull()
                        if (link != null) state.browse(link.item)
                        break
                    }
                }
            },
        style = logStyle,
    )
}

@Composable
private fun SettingsPage(state: AppState, bottomPad: Dp) {
    val ctx = LocalContext.current
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = bottomPad),
        verticalArrangement = Arrangement.spacedBy(20.dp),
    ) {
        item(key = "rules") {
            val intro = remember { state.claimIntro("settings.rules") }
            MochiListSection(modifier = Modifier.enterRise(0, intro), header = "规则与配置") {
                MochiListRow(title = "规则说明与模板", subtitle = "7 份配置文件的填写说明",
                    leading = { GoldIcon("book") }, chevron = true,
                    onClick = { state.textDialogTitle = RULE_DOC_TITLE })
                MochiListRow(title = "编辑配置文件", subtitle = "规则、名单与清理参数",
                    leading = { GoldIcon("pencil") }, chevron = true,
                    onClick = { state.showConfigMenu = true })
                MochiListRow(title = "自定义 ROOT 命令", subtitle = "以 ROOT 权限直接执行",
                    leading = { GoldIcon("terminal") }, chevron = true,
                    onClick = { state.showCmd = true })
                MochiListRow(title = "重新检测 ROOT",
                    subtitle = when (state.rootOk) {
                        true -> "已获得 ROOT 权限，可重新检测"
                        false -> "未获得 ROOT 权限，点此重试"
                        null -> "正在检测 ROOT 权限，请稍候…"
                    },
                    enabled = state.rootOk != null,
                    modifier = Modifier.semantics {
                        if (state.rootOk == null) progressBarRangeInfo = ProgressBarRangeInfo.Indeterminate
                    },
                    leading = { GoldIcon("search") }, chevron = true,
                    onClick = { state.checkRoot() })
            }
        }
        item(key = "schedule") {
            val intro = remember { state.claimIntro("settings.schedule") }
            MochiListSection(modifier = Modifier.enterRise(1, intro), header = "定时与通知") {
                MochiListRow(title = "重新排程定时任务",
                    subtitle = "按配置文件设定时间重新排程，保存配置时自动更新",
                    leading = { GoldIcon("alarm") }, chevron = true,
                    onClick = {
                        val n = AdgodScheduler.rescheduleAll(ctx)
                        val msg = when {
                            n > 0 -> "已排程 $n 个定时任务"
                            n < 0 -> "排程失败：读取配置文件.md 失败"
                            else -> "未排程：总开关/任务开关未开，或时间格式无效（配置文件.md）"
                        }
                        state.toast(msg); state.log("⏰ $msg")
                    })
                MochiListRow(title = "通知权限", subtitle = "清理完成通知所需权限",
                    leading = { GoldIcon("notifications") }, chevron = true,
                    onClick = { state.requestNotify() })
            }
        }
        item(key = "performance") {
            val intro = remember { state.claimIntro("settings.performance") }
            MochiListSection(modifier = Modifier.enterRise(2, intro), header = "性能记录") {
                MochiListRow(
                    title = "帧时间记录与导出",
                    subtitle = if (state.performanceRecordingEnabled) {
                        "已启用：记录帧时间、掉帧位置和玻璃表面类型，并纳入日志导出"
                    } else {
                        "已关闭：暂停性能记录，并从日志导出中排除"
                    },
                    leading = { GoldIcon("pulse") },
                    trailing = {
                        // 名称来自这一行真实可见的标题文字（MochiListRow 合并子节点），
                        // 开关只补自己的真实开/关状态，不再重复一遍同一个名字。
                        val recording = state.performanceRecordingEnabled
                        MochiSwitch(
                            checked = recording,
                            onCheckedChange = state::updatePerformanceRecordingEnabled,
                            modifier = Modifier.semantics {
                                stateDescription = if (recording) "已开启" else "已关闭"
                            },
                        )
                    },
                )
            }
        }
        item(key = "trash") {
            val intro = remember { state.claimIntro("settings.trash") }
            MochiListSection(modifier = Modifier.enterRise(3, intro), header = "回收站") {
                MochiListRow(title = "查看回收站内容",
                    subtitle = if (state.trashLoading) "正在读取回收站，请稍候…"
                        else state.trashLoadError ?: "查看文件清单，勾选恢复或永久删除",
                    leading = { GoldIcon("archive") }, chevron = true,
                    enabled = !state.running,
                    modifier = Modifier.semantics {
                        if (state.trashLoading) progressBarRangeInfo = ProgressBarRangeInfo.Indeterminate
                    },
                    onClick = { state.openTrash() })
                MochiListRow(title = "恢复回收站全部", subtitle = "按索引把文件移回原位置",
                    leading = { GoldIcon("refresh") }, chevron = true,
                    onClick = {
                        state.confirm("恢复回收站",
                            "把有索引的回收站文件移回原位置。\n同名冲突或恢复失败的条目会保留，之后可重试。是否继续？", actionLabel = "恢复全部") {
                            state.runTrash(Cleaner.trashRestoreScript(), "恢复回收站")
                        }
                    })
                MochiListRow(title = "清空回收站", subtitle = "永久删除已索引的条目，失败项保留重试",
                    leading = { GoldIcon("trash") }, chevron = true,
                    destructive = true,
                    onClick = {
                        state.confirm("清空回收站", "永久删除已索引的回收站条目，不可恢复。\n失败项会保留；未索引或无法安全导入的旧文件会保留供手动检查。", actionLabel = "永久清空", destructive = true) {
                            state.runTrash(Cleaner.trashEmptyScript(), "清空回收站", countStats = true)
                        }
                    })
            }
        }
        item(key = "danger") {
            val intro = remember { state.claimIntro("settings.danger") }
            MochiListSection(modifier = Modifier.enterRise(4, intro), header = "危险操作") {
                MochiListRow(title = "恢复全部默认", subtitle = "覆盖 7 份配置文件的全部修改",
                    leading = { GoldIcon("refresh-circle") }, chevron = true,
                    destructive = true,
                    onClick = {
                        state.confirm("恢复全部默认", "覆盖 7 份配置文件的全部修改，不可撤销。", actionLabel = "覆盖配置", destructive = true) {
                            val n = RootEnv.resetAll(ctx)
                            AdgodScheduler.rescheduleAll(ctx)
                            state.toast("已恢复 $n 个配置文件")
                            state.log("↺ 已恢复全部默认配置（$n 个）")
                        }
                    })
                MochiListRow(title = "查看日志预览", subtitle = "最近 20 万字符；全部本地记录可导出",
                    leading = { GoldIcon("document-text") }, chevron = true,
                    onClick = { state.openFullLog() })
                MochiListRow(title = "导出日志到 Download",
                    subtitle = if (state.exportInProgress) "正在导出，请稍候…"
                        else state.exportStatus ?: "导出为 Download/adgod.log",
                    leading = { GoldIcon("download") }, chevron = true,
                    enabled = !state.exportInProgress,
                    modifier = Modifier.semantics {
                        if (state.exportInProgress) progressBarRangeInfo = ProgressBarRangeInfo.Indeterminate
                    },
                    onClick = { state.exportLog() })
                MochiListRow(title = "清空执行日志", subtitle = "删除全部记录（含本地日志文件）",
                    leading = { GoldIcon("trash") }, chevron = true,
                    destructive = true,
                    onClick = { state.confirmClearLog() })
            }
        }
        item(key = "about") {
            val intro = remember { state.claimIntro("settings.about") }
            StaticCard(modifier = Modifier.enterRise(5, intro), rim = true) {
                Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("adgod 3.6.1", style = MochiTheme.textStyles.titleMedium,
                        color = GoldLight)
                    Text("纯本地清理引擎 · 无服务器 · 无账号 · 不采集任何数据\n" +
                        "界面：mochi-compose + LiquidDock（Apache-2.0）\n" +
                        "所有清理动作都在本机 root 权限下完成，规则完全透明可改。",
                        style = MochiTheme.textStyles.body,
                        color = MochiTheme.colorScheme.onSurfaceVariant)
                }
            }
        }
    }
}

@Composable
private fun CheckRow(path: String, subtitle: String, checked: Boolean, enabled: Boolean = true,
                     onBrowse: (() -> Unit)? = null, onCheckedChange: (Boolean) -> Unit) {
    val source = remember { MutableInteractionSource() }
    StaticRow(
        title = displayCandidatePath(path.substringAfterLast('/').ifEmpty { path }),
        subtitle = subtitle,
        pathLink = {
            if (onBrowse != null) {
                Box(
                    modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)
                        .clip(RowLinkShape)
                        .clickable(role = Role.Button, onClickLabel = "浏览所在目录", onClick = onBrowse)
                        .padding(vertical = 8.dp),
                    contentAlignment = Alignment.CenterStart,
                ) {
                    Text(displayCandidatePath(path),
                        style = MochiTheme.textStyles.footnote.copy(textDecoration = TextDecoration.Underline),
                        color = Cyan)
                }
            }
        },
        // 整行点击切换 + 勾选框独立 48dp 点击区：不依赖 toggleable 手势，
        // 真机上单点勾选框无反应时两条路径任一命中都能切换。
        modifier = Modifier.semantics {
            role = Role.Checkbox
            toggleableState = if (checked) ToggleableState.On else ToggleableState.Off
        },
        interactionSource = source,
        highlighted = checked,
        onClick = if (enabled) ({ onCheckedChange(!checked) }) else null,
        trailing = {
            Box(
                Modifier.size(48.dp)
                    .clickable(enabled = enabled, role = Role.Checkbox,
                        onClickLabel = if (checked) "取消勾选" else "勾选") {
                        onCheckedChange(!checked)
                    },
                contentAlignment = Alignment.Center,
            ) { CheckMark(checked) }
        },
    )
}

// 勾选框：填充/描边在 draw 阶段插值，✓ 用 CheckSpring 从 0.55 弹到 1（可过冲），
// 只驱动图层与绘制；减少动效时直接 snap 到终态。
@Composable
private fun CheckMark(checked: Boolean, modifier: Modifier = Modifier) {
    val reduceMotion = mochiReduceMotion()
    val progress = animateFloatAsState(
        targetValue = if (checked) 1f else 0f,
        animationSpec = if (reduceMotion) snap() else CheckSpring,
        label = "checkMark",
    )
    // 勾选弹窗滚动/点击触发重组时复用绘制元素，圆角与描边只在重组或尺寸变化时重建。
    val mark = remember(progress) {
        Modifier.drawWithCache {
            val radius = CornerRadius(6.dp.toPx(), 6.dp.toPx())
            val stroke = Stroke(width = 1.dp.toPx())
            onDrawBehind {
                val p = progress.value.coerceIn(0f, 1f)
                drawRoundRect(color = Gold.copy(alpha = 0.08f + 0.18f * p), cornerRadius = radius)
                drawRoundRect(
                    color = GoldLight.copy(alpha = (0.5f + 0.45f * p).coerceIn(0f, 1f)),
                    cornerRadius = radius,
                    style = stroke,
                )
            }
        }
    }
    Box(
        modifier.size(24.dp).clearAndSetSemantics { }.then(mark),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            "✓",
            color = GoldLight,
            modifier = Modifier.graphicsLayer {
                val p = progress.value
                alpha = p.coerceIn(0f, 1f)
                val scale = 0.55f + 0.45f * p
                scaleX = scale
                scaleY = scale
            },
        )
    }
}

// 扫描和勾选共用一个弹窗，底下的任务页和滚动位置保持不变。
// 勾选摘要/按钮/行各自订阅勾选状态，切换一项时不再重组整个弹窗。
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun SelectionDialog(state: AppState, batch: ScanSelection) {
    StaticListDialog("${batch.label} · 勾选删除", onDismissRequest = { state.dismissSelection(batch) }) {
        val rows = batch.items
        var filter by remember(batch) { mutableStateOf("") }
        var largestFirst by remember(batch) { mutableStateOf(false) }
        val listState = rememberLazyListState()
        fun changeFilter(value: String) {
            if (value.trim() != filter.trim()) listState.requestScrollToItem(0)
            filter = value
        }
        val query = filter.trim()
        val visibleRows = remember(rows, query, largestFirst) {
            val matchingRows = if (query.isEmpty()) rows else
                rows.filter { it.path.contains(query, ignoreCase = true) }
            if (largestFirst) {
                matchingRows.sortedWith(compareByDescending<ScanItem> { it.bytes }.thenBy { it.path })
            } else matchingRows
        }
        SelectionSummary(batch, rows)
        LazyColumn(
            state = listState,
            modifier = Modifier.fillMaxWidth().weight(1f, fill = false),
            verticalArrangement = Arrangement.spacedBy(8.dp),
            overscrollEffect = null,
        ) {
            if (rows.isNotEmpty()) {
                item(key = "filters", contentType = "controls") {
                    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        DialogNote("筛选路径")
                        MochiTextField(
                            keyboardOptions = LiteralInputOptions,
                            value = filter,
                            onValueChange = { changeFilter(it) },
                            placeholder = "按路径筛选",
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp),
                        )
                        SelectionCountText(batch, visibleRows, rows.size, Modifier.padding(horizontal = 8.dp))
                        FlowRow(
                            Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            verticalArrangement = Arrangement.spacedBy(4.dp),
                        ) {
                            SelectionVisibleToggle(state, batch, visibleRows)
                            if (filter.isNotEmpty()) {
                                FlatButton("清除筛选") { changeFilter("") }
                            }
                            FlatButton(if (largestFirst) "恢复原序" else "按大小↓") {
                                largestFirst = !largestFirst
                                listState.requestScrollToItem(0)
                            }
                        }
                        DialogNote("全选/取消当前只更改当前筛选结果，隐藏勾选保留；删除前仍需确认。")
                    }
                }
            }
            items(visibleRows, key = { it.rowId }, contentType = { "scan" }) { item ->
                val checked by remember(batch, item.rowId) {
                    derivedStateOf { item.rowId in batch.checked }
                }
                CheckRow(item.path, AppState.human(item.bytes), checked = checked, enabled = !state.running,
                    onBrowse = { state.browse(item.path) }) { value ->
                    if (state.selection !== batch || state.running) return@CheckRow
                    if (value) batch.checked[item.rowId] = item else batch.checked.remove(item.rowId)
                }
            }
            if (rows.isEmpty()) {
                item(key = "scanning", contentType = "pending") {
                    Column(Modifier.fillMaxWidth().padding(top = 24.dp),
                        horizontalAlignment = Alignment.CenterHorizontally) {
                        Box(Modifier.size(12.dp).semantics {
                            contentDescription = "扫描进度"
                            progressBarRangeInfo = ProgressBarRangeInfo.Indeterminate
                        }.statusPulse().clip(CircleShape).background(Cyan))
                        ListEmptyState("search", "正在扫描候选文件",
                            "只生成候选清单，不删除文件。关闭窗口不会中断扫描，但会放弃本次勾选结果。")
                    }
                }
            }
            if (rows.isNotEmpty() && visibleRows.isEmpty()) {
                item(key = "no_matches", contentType = "empty") {
                    ListEmptyState("search", "没有匹配的候选路径", "试试更短的路径，或清除筛选。已勾选项目仍会保留。")
                }
            }
        }
        val selectionFontScale = LocalDensity.current.fontScale
        BoxWithConstraints(Modifier.fillMaxWidth()) {
            FlowRow(
                Modifier.fillMaxWidth(),
                maxItemsInEachRow = if (maxWidth >= 260.dp * selectionFontScale) 2 else 1,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                FlatButton(if (rows.isEmpty()) "关闭窗口" else "取消", Modifier.weight(1f)) {
                    state.dismissSelection(batch)
                }
                SelectionDeleteButton(state, batch, visibleRows, Modifier.weight(1f))
            }
        }
    }
}

// 液态玻璃进度条：金→青横向渐变填充，进度用 RollSpring 从旧值滚到新值；
// track/fill brush 按尺寸缓存，只在 draw 阶段读进度；reduce motion 直接 snap。
@Composable
private fun GlassProgressBar(fraction: Float, modifier: Modifier = Modifier) {
    val reduceMotion = mochiReduceMotion()
    val target = if (fraction.isFinite()) fraction.coerceIn(0f, 1f) else 0f
    val progress = animateFloatAsState(
        targetValue = target,
        animationSpec = if (reduceMotion) snap() else RollSpring,
        label = "glassProgress",
    )
    // 勾选/进度变化触发重组时复用同一个 drawWithCache 元素，避免重建 track/fill 画笔缓存。
    val bar = remember(progress) {
        Modifier.drawWithCache {
            val trackRadius = CornerRadius(size.height / 2f, size.height / 2f)
            val fillBrush = Brush.horizontalGradient(
                colors = listOf(Gold, Cyan),
                startX = 0f,
                endX = size.width.coerceAtLeast(1f),
            )
            onDrawBehind {
                drawRoundRect(color = Color.White.copy(alpha = 0.08f), cornerRadius = trackRadius)
                val p = progress.value.coerceIn(0f, 1f)
                if (p > 0.001f) {
                    val fillWidth = size.width * p
                    val fillRadius = CornerRadius(
                        minOf(size.height / 2f, fillWidth / 2f),
                        minOf(size.height / 2f, fillWidth / 2f),
                    )
                    drawRoundRect(
                        brush = fillBrush,
                        topLeft = Offset(if (layoutDirection == LayoutDirection.Rtl) size.width - fillWidth else 0f, 0f),
                        size = Size(fillWidth, size.height),
                        cornerRadius = fillRadius,
                    )
                }
            }
        }
    }
    Box(
        modifier.fillMaxWidth().height(4.dp).semantics {
            contentDescription = "已勾选占比"
            progressBarRangeInfo = ProgressBarRangeInfo(target, 0f..1f)
        }.then(bar),
    )
}

// 弹窗摘要的滚动数字同样下沉叶子：勾选/删除动画期间只重组这一行文本。
@Composable
private fun RollingSummaryNote(
    empty: Boolean,
    emptyNote: String,
    totalItems: Int,
    checkedCount: Int,
    totalBytes: Long,
    semanticText: String,
) {
    val count = rollingCount(checkedCount.toLong())
    val rolledTotal = rollingCount(totalBytes)
    DialogNote(
        if (empty) emptyNote
        else "共 $totalItems 项 · 已勾选 $count 项 · ${AppState.human(rolledTotal)}",
        semanticText = semanticText,
    )
}

@Composable
private fun SelectionSummary(batch: ScanSelection, rows: List<ScanItem>) {
    val checked = batch.checked
    val total by remember(batch) {
        derivedStateOf { checked.values.fold(0L) { sum, item -> Cleaner.saturatingAdd(sum, item.bytes) } }
    }
    val semanticText = remember(rows, checked.size, total) {
        if (rows.isEmpty()) "正在扫描…"
        else "共 ${rows.size} 项 · 已勾选 ${checked.size} 项 · ${AppState.human(total)}"
    }
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        RollingSummaryNote(
            empty = rows.isEmpty(),
            emptyNote = "正在扫描…",
            totalItems = rows.size,
            checkedCount = checked.size,
            totalBytes = total,
            semanticText = semanticText,
        )
        if (rows.isNotEmpty()) {
            val allBytes = remember(rows) { rows.sumOf { it.bytes.toDouble() } }
            val fraction by remember(batch, rows) {
                derivedStateOf {
                    if (allBytes > 0.0) (checked.values.sumOf { it.bytes.toDouble() } / allBytes).toFloat()
                    else checked.size.toFloat() / rows.size
                }
            }
            GlassProgressBar(fraction, Modifier.padding(horizontal = 8.dp))
        }
    }
}

@Composable
private fun SelectionCountText(
    batch: ScanSelection,
    visibleRows: List<ScanItem>,
    rowsSize: Int,
    modifier: Modifier = Modifier,
) {
    val checked = batch.checked
    val visibleIds = remember(visibleRows) { visibleRows.mapTo(HashSet<Long>()) { it.rowId } }
    val hiddenChecked = checked.keys.count { it !in visibleIds }
    Text(
        buildString {
            append("显示 ${visibleRows.size}/$rowsSize 项")
            if (hiddenChecked > 0) append(" · 筛选隐藏已勾选 $hiddenChecked 项")
        },
        style = MochiTheme.textStyles.footnote,
        color = MochiTheme.colorScheme.onSurfaceVariant,
        modifier = modifier,
    )
}

@Composable
private fun SelectionVisibleToggle(state: AppState, batch: ScanSelection, visibleRows: List<ScanItem>) {
    val allSelected by remember(batch, visibleRows) {
        derivedStateOf { visibleRows.isNotEmpty() && visibleRows.all { it.rowId in batch.checked } }
    }
    FlatButton(if (allSelected) "取消当前" else "全选当前",
        enabled = visibleRows.isNotEmpty() && !state.running) {
        if (state.selection !== batch || state.running || visibleRows.isEmpty()) return@FlatButton
        Snapshot.withMutableSnapshot {
            val select = !visibleRows.all { it.rowId in batch.checked }
            for (item in visibleRows) {
                if (select) batch.checked[item.rowId] = item else batch.checked.remove(item.rowId)
            }
        }
    }
}

@Composable
private fun SelectionDeleteButton(
    state: AppState,
    batch: ScanSelection,
    visibleRows: List<ScanItem>,
    modifier: Modifier = Modifier,
) {
    FlatButton("删除勾选项", modifier, enabled = batch.checked.isNotEmpty() && !state.running, destructive = true) {
        state.deleteSelected(batch, visibleRows)
    }
}

private class FolderVisit(val target: File) {
    var index = 0
    var offset = 0
}

@Composable
private fun FolderDialog(target: File, close: () -> Unit) {
    val visits = remember(target) { mutableStateListOf(FolderVisit(target)) }
    val visit = visits.last()
    fun back() {
        if (visits.size > 1) visits.removeAt(visits.lastIndex) else close()
    }
    StaticListDialog("文件夹 · 只读", onDismissRequest = { back() }) {
        key(visit) {
            var listing by remember { mutableStateOf<DirectoryListing?>(null) }
            val listState = rememberLazyListState(visit.index, visit.offset)
            val sizes = remember { mutableStateMapOf<String, Long?>() }
            fun navigate(next: File) {
                if (visits.last() !== visit) return
                visit.index = listState.firstVisibleItemIndex
                visit.offset = listState.firstVisibleItemScrollOffset
                visits.add(FolderVisit(next))
            }
            LaunchedEffect(visit) {
                val page = try {
                    runInterruptible(Dispatchers.IO) { RootDirectory.read(visit.target) }
                } catch (cancel: CancellationException) {
                    throw cancel
                } catch (_: Exception) {
                    DirectoryListing(visit.target, notice = "目录读取失败，请检查 ROOT 授权后刷新。", failed = true)
                }
                listing = page
                snapshotFlow {
                    listState.layoutInfo.visibleItemsInfo.mapNotNull { item ->
                        page.entries.getOrNull(item.index)?.takeIf { it.isDirectory }?.name
                    }
                }.collectLatest { visible ->
                    val pending = visible.filterNot { it in sizes }
                    if (pending.isEmpty()) return@collectLatest
                    delay(250)
                    for (batch in pending.chunked(4)) {
                        val measured = try {
                            runInterruptible(Dispatchers.IO) { RootDirectory.sizes(page.directory, batch) }
                        } catch (cancel: CancellationException) {
                            throw cancel
                        } catch (_: Exception) {
                            batch.associateWith { null }
                        }
                        sizes.putAll(measured)
                    }
                }
            }

            val page = listing
            val directory = page?.directory ?: visit.target
            val parent = directory.parentFile
            Text(displayCandidatePath(directory.path), color = Cyan, style = MochiTheme.textStyles.footnote,
                modifier = Modifier.fillMaxWidth().heightIn(max = 72.dp)
                    .verticalScroll(rememberScrollState(), reverseScrolling = true, overscrollEffect = null)
                    .padding(horizontal = 8.dp))
            DialogNote(page?.notice ?: if (page == null) "正在读取…" else "共 ${page.entries.size} 项")
            LazyColumn(
                modifier = Modifier.fillMaxWidth().weight(1f, fill = false), state = listState,
                verticalArrangement = Arrangement.spacedBy(8.dp), overscrollEffect = null,
            ) {
                if (page == null) {
                    item(key = "loading", contentType = "pending") {
                        Column(Modifier.fillMaxWidth().padding(top = 24.dp),
                            horizontalAlignment = Alignment.CenterHorizontally) {
                            Box(Modifier.size(12.dp).semantics {
                                contentDescription = "目录读取进度"
                                progressBarRangeInfo = ProgressBarRangeInfo.Indeterminate
                            }.statusPulse().clip(CircleShape).background(Cyan))
                            ListEmptyState("folder-open", "正在读取目录",
                                "仅浏览文件与大小，不修改文件。可以返回或关闭窗口。")
                        }
                    }
                }
                if (page != null && page.entries.isEmpty()) {
                    item(key = "empty", contentType = "empty") {
                        ListEmptyState(
                            if (page.failed) "alert-circle" else "folder",
                            if (page.failed) "无法读取目录" else "没有可显示的项目",
                            page.notice ?: "此目录为空，可以返回上一级或刷新。",
                        )
                    }
                }
                if (page != null) items(page.entries, key = { it.name }, contentType = { it.type }) { entry ->
                    val kind = when (entry.type) {
                        'd' -> "文件夹"
                        'l' -> "符号链接"
                        '-' -> "文件"
                        else -> "特殊文件"
                    }
                    val size = when {
                        !entry.isDirectory -> AppState.human(entry.bytes)
                        entry.name !in sizes -> "计算中…"
                        else -> sizes[entry.name]?.let { AppState.human(it) } ?: "大小未知"
                    }
                    val prefix = if (entry.name == page.focus) "所选路径 · " else ""
                    val entryPath = File(directory, entry.name).path
                    StaticRow(
                        title = displayCandidatePath(entry.name), subtitle = "$prefix$kind · $size",
                        modifier = Modifier.semantics {
                            contentDescription = "${displayCandidatePath(entryPath)} · $kind · $size"
                        },
                        leading = { GoldIcon(if (entry.isDirectory) "folder" else "document") },
                        onClickLabel = if (entry.isDirectory) "进入文件夹" else null,
                        onClick = if (entry.isDirectory) ({ navigate(File(directory, entry.name)) }) else null,
                    )
                }
            }
            val folderFontScale = LocalDensity.current.fontScale
            BoxWithConstraints(Modifier.fillMaxWidth()) {
                val boxMaxWidth = maxWidth
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    FlowRow(
                        Modifier.fillMaxWidth(),
                        maxItemsInEachRow = if (boxMaxWidth >= 260.dp * folderFontScale) 2 else 1,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        FlatButton("上一级", Modifier.weight(1f), enabled = parent != null) {
                            if (visits.last() !== visit) return@FlatButton
                            if (visits.size > 1) back() else if (parent != null) visits[0] = FolderVisit(parent)
                        }
                        FlatButton("刷新", Modifier.weight(1f), enabled = page != null) {
                            if (visits.last() === visit) visits[visits.lastIndex] = FolderVisit(visit.target)
                        }
                    }
                    FlatButton("关闭", Modifier.fillMaxWidth(), onClick = close)
                }
            }
        }
    }
}

// Dialog 独立绘制，避免列表卡片的图层裁切和高度动画影响内容布局。
@Composable
private fun StaticListDialog(
    title: String,
    onDismissRequest: () -> Unit,
    content: @Composable ColumnScope.() -> Unit,
) {
    DialogFrame(onDismissRequest) { measured ->
        val metrics = dialogMetrics(measured)
        MochiMaterialsScope(MochiMaterials(scrollEdge = null)) {
            Column(
                Modifier.fillMaxWidth().heightIn(max = metrics.maxHeight)
                    .popIn()
                    .background(MochiTheme.colorScheme.surfaceContainer, DialogShape)
                    .border(1.dp, Color.White.copy(alpha = 0.14f), DialogShape)
                    .padding(if (metrics.compact) 8.dp else 12.dp)
                    .semantics { paneTitle = title },
            ) {
                if (!metrics.hideTitle) {
                    Text(title, style = MochiTheme.textStyles.titleMedium, color = GoldLight,
                        maxLines = if (metrics.compact) 1 else Int.MAX_VALUE,
                        overflow = if (metrics.compact) TextOverflow.Ellipsis else TextOverflow.Clip,
                        modifier = Modifier.padding(horizontal = 8.dp,
                            vertical = if (metrics.compact) 2.dp else 6.dp)
                            .semantics { heading() })
                }
                content()
            }
        }
    }
}

// 行底板：普通行走静态缓存绘制（无动画状态）；勾选行用 CheckSpring 在金边/金底间过渡，
// 只重绘不重组、不改尺寸。圆角与描边在 drawWithCache 内按 density 缓存。
@Composable
private fun Modifier.rowSurface(highlighted: Boolean?): Modifier {
    val density = LocalDensity.current
    if (highlighted == null) {
        return remember(density) {
            Modifier.drawWithCache {
                val radius = CornerRadius(14.dp.toPx(), 14.dp.toPx())
                val stroke = Stroke(width = 1.dp.toPx())
                onDrawBehind {
                    drawRoundRect(color = Color.White.copy(alpha = 0.07f), cornerRadius = radius)
                    drawRoundRect(
                        color = Color.White.copy(alpha = 0.13f),
                        cornerRadius = radius,
                        style = stroke,
                    )
                }
            }
        }
    }
    val reduceMotion = mochiReduceMotion()
    val progress = animateFloatAsState(
        targetValue = if (highlighted) 1f else 0f,
        animationSpec = if (reduceMotion) snap() else CheckSpring,
        label = "rowSurface",
    )
    val surface = remember(progress, density) {
        Modifier.drawWithCache {
            val radius = CornerRadius(14.dp.toPx(), 14.dp.toPx())
            val stroke = Stroke(width = 1.dp.toPx())
            onDrawBehind {
                val p = progress.value.coerceIn(0f, 1f)
                drawRoundRect(color = Color.White.copy(alpha = 0.07f), cornerRadius = radius)
                if (p > 0.001f) {
                    drawRoundRect(color = Gold.copy(alpha = 0.11f * p), cornerRadius = radius)
                }
                drawRoundRect(
                    color = Color.White.copy(alpha = 0.13f + 0.09f * p),
                    cornerRadius = radius,
                    style = stroke,
                )
            }
        }
    }
    return surface
}

@Composable
private fun StaticRow(
    title: String,
    subtitle: String,
    modifier: Modifier = Modifier,
    leading: (@Composable () -> Unit)? = null,
    trailing: (@Composable () -> Unit)? = null,
    pathLink: (@Composable () -> Unit)? = null,
    highlighted: Boolean? = null,
    interactionSource: MutableInteractionSource? = null,
    onClickLabel: String? = null,
    onClick: (() -> Unit)? = null,
) {
    val source = interactionSource ?: remember { MutableInteractionSource() }
    val indication = LocalIndication.current
    val density = LocalDensity.current
    val interactive = onClick != null || interactionSource != null
    val focused = if (interactive) source.collectIsFocusedAsState().value else false
    val focusRing = remember(focused, density) {
        Modifier.drawWithCache {
            if (!focused) return@drawWithCache onDrawBehind { }
            val inset = 1.dp.toPx()
            val radius = CornerRadius(14.dp.toPx(), 14.dp.toPx())
            val stroke = Stroke(width = 2.dp.toPx())
            onDrawBehind {
                drawRoundRect(
                    color = Cyan,
                    topLeft = Offset(inset, inset),
                    size = Size((size.width - 2 * inset).coerceAtLeast(0f),
                        (size.height - 2 * inset).coerceAtLeast(0f)),
                    cornerRadius = radius,
                    style = stroke,
                )
            }
        }
    }
    Row(
        modifier.fillMaxWidth().heightIn(min = 56.dp)
            // 按下只缩 1.5%，保留行内文字清晰度，不回弹到相邻行。
            .then(if (onClick != null || interactionSource != null)
                Modifier.pressRebound(source, depth = 0.015f) else Modifier)
            .rowSurface(highlighted)
            .then(focusRing)
            .then(if (onClick == null) Modifier else Modifier.clickable(
                interactionSource = source, indication = indication,
                role = Role.Button, onClickLabel = onClickLabel, onClick = onClick))
            .padding(horizontal = 12.dp, vertical = 10.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        leading?.invoke()
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(title, style = MochiTheme.textStyles.body, color = MochiTheme.colorScheme.onSurface)
            pathLink?.invoke()
            if (subtitle.isNotEmpty()) {
                Text(subtitle, style = MochiTheme.textStyles.footnote,
                    color = MochiTheme.colorScheme.onSurfaceVariant)
            }
        }
        trailing?.invoke()
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Dialogs(state: AppState) {
    state.selection?.let { batch -> SelectionDialog(state, batch) }

    // 回收站内容：勾选恢复 / 永久删除
    if (state.showTrash) TrashDialog(state)

    // 每组回调绑定当前授权代次，旧弹窗回调不能跨阶段生效。
    val confirmRevision = state.confirmRevision
    if (state.confirmTitle != null && state.confirmItems.isNotEmpty()) {
        StaticListDialog(state.confirmTitle.orEmpty(), onDismissRequest = { state.dismissConfirm(confirmRevision) }) {
            LazyColumn(
                modifier = Modifier.fillMaxWidth().weight(1f, fill = false),
                verticalArrangement = Arrangement.spacedBy(8.dp),
                overscrollEffect = null,
            ) {
                item(key = "warning", contentType = "warning") { DialogNote(state.confirmMsg) }
                items(state.confirmItems, key = { it.rowId }, contentType = { "confirmation" }) { item ->
                    StaticRow(
                        title = displayCandidatePath(item.path),
                        subtitle = "${AppState.human(item.bytes)} · ${item.bytes} 字节",
                    )
                }
            }
            val confirmFontScale = LocalDensity.current.fontScale
            BoxWithConstraints(Modifier.fillMaxWidth()) {
                FlowRow(
                    Modifier.fillMaxWidth(),
                    maxItemsInEachRow = if (maxWidth >= 260.dp * confirmFontScale) 2 else 1,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    FlatButton("返回检查", Modifier.weight(1f)) { state.dismissConfirm(confirmRevision) }
                    FlatButton(state.confirmLabel, Modifier.weight(1f), destructive = state.confirmDestructive) {
                        state.acceptConfirm(confirmRevision)
                    }
                }
            }
        }
    }
    MochiConfirmationDialog(
        visible = state.confirmTitle != null && state.confirmItems.isEmpty(),
        onDismissRequest = { state.dismissConfirm(confirmRevision) },
        title = state.confirmTitle,
        message = state.confirmMsg,
        actions = persistentListOf(
            MochiDialogAction("取消", MochiDialogActionRole.Cancel) {
                state.dismissConfirm(confirmRevision)
            },
            MochiDialogAction(state.confirmLabel,
                if (state.confirmDestructive) MochiDialogActionRole.Destructive else MochiDialogActionRole.Primary) {
                state.acceptConfirm(confirmRevision)
            },
        ),
    )

    // 规则说明行列表，点开看每份文件说明
    if (state.textDialogTitle == RULE_DOC_TITLE) {
        val docs = listOf(
            Triple("settings", "配置文件.md", "一键清理开关、定时、通知、回收站"),
            Triple("flash", "Dex2oat.md", "编译模式、目标应用、强制重编"),
            Triple("folder-open", "文件归类.md", "下载文件按源|目标移动归档"),
            Triple("archive", "MounterMover.md", "聊天接收文件归档规则"),
            Triple("shield", "白名单.md", "永不删除的路径，优先级最高"),
            Triple("trash", "黑名单.md", "额外要清理的垃圾路径"),
            Triple("search", "扫描规则.md", "分析阈值：重复/大文件/旧文件"),
        )
        StaticListDialog(RULE_DOC_TITLE, onDismissRequest = { state.textDialogTitle = null }) {
            DialogNote("7 份本地规则文件驱动全部清理行为，保存后下一次执行立即生效；保存配置文件会自动重排定时任务。")
            LazyColumn(
                modifier = Modifier.fillMaxWidth().weight(1f, fill = false),
                verticalArrangement = Arrangement.spacedBy(8.dp),
                overscrollEffect = null,
            ) {
                docs.forEach { (icon, name, desc) ->
                    val expanded = state.ruleDocOpen == name
                    item(key = name, contentType = "header") {
                        StaticRow(
                            title = name, subtitle = desc,
                            modifier = Modifier.semantics {
                                stateDescription = if (expanded) "已展开" else "已收起"
                            },
                            leading = { GoldIcon(icon) },
                            trailing = {
                                MochiIonicon(if (expanded) "chevron-down" else "chevron-forward",
                                    tint = MochiTheme.colorScheme.onSurfaceVariant, size = 16.dp)
                            },
                            onClickLabel = if (expanded) "收起规则说明" else "展开规则说明",
                            onClick = { state.ruleDocOpen = if (state.ruleDocOpen == name) null else name },
                        )
                    }
                    // 正文独立插入，标题始终保持原高度和列表身份。
                    if (expanded) {
                        item(key = "doc:$name", contentType = "body") {
                            Text(RuleDoc.docFor(name),
                                style = MochiTheme.textStyles.footnote.copy(lineHeight = 18.sp),
                                color = MochiTheme.colorScheme.onSurface,
                                modifier = Modifier.padding(horizontal = 12.dp, vertical = 4.dp))
                        }
                    }
                }
                item(key = "warning", contentType = "warning") {
                    StaticRow(title = "⚠ 危险项", subtitle = "黑名单路径填写错误将导致真实删除；回收站关闭时删除不可撤销；定时任务默认关闭，启用前请确认开关设置")
                }
            }
            MochiButton(onClick = { state.textDialogTitle = null },
                modifier = Modifier.fillMaxWidth()
                    .padding(horizontal = 10.dp, vertical = 8.dp)) { Text("关闭") }
        }
    }

    // 纯文本对话框（有限日志预览）
    state.textDialogTitle?.takeUnless { it == RULE_DOC_TITLE }?.let { title ->
        StaticListDialog(title, onDismissRequest = { state.textDialogTitle = null }) {
            if (state.fullLogLoading) {
                Column(Modifier.fillMaxWidth().weight(1f, fill = false),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.Center) {
                    Box(Modifier.size(12.dp).semantics {
                        contentDescription = "日志读取进度"
                        progressBarRangeInfo = ProgressBarRangeInfo.Indeterminate
                    }.statusPulse().clip(CircleShape).background(Cyan))
                    ListEmptyState("document-text", "正在读取本地日志",
                        "只读取日志与帧时间记录，不会修改或清空日志。")
                }
            } else {
                LogText(state, state.textDialogAnnotated, Modifier.weight(1f, fill = false).padding(horizontal = 8.dp))
            }
            FlatButton("浏览路径", Modifier.fillMaxWidth(), enabled = !state.fullLogLoading) {
                state.openLogPaths(state.textDialogAnnotated)
            }
            val logFontScale = LocalDensity.current.fontScale
            BoxWithConstraints(Modifier.fillMaxWidth()) {
                FlowRow(
                    Modifier.fillMaxWidth(),
                    maxItemsInEachRow = if (maxWidth >= 260.dp * logFontScale) 2 else 1,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    FlatButton("刷新", Modifier.weight(1f), enabled = !state.fullLogLoading) { state.openFullLog() }
                    FlatButton("关闭", Modifier.weight(1f)) { state.textDialogTitle = null }
                }
            }
        }
    }

    // 配置文件选择
    if (state.showConfigMenu) {
        StaticListDialog("编辑配置文件", onDismissRequest = { state.showConfigMenu = false }) {
            val names = remember { RootEnv.displayNames().toList() }
            LazyColumn(
                modifier = Modifier.fillMaxWidth().weight(1f, fill = false),
                verticalArrangement = Arrangement.spacedBy(8.dp),
                overscrollEffect = null,
            ) {
                items(names, key = { it }, contentType = { "config" }) { name ->
                    StaticRow(title = name, subtitle = "点击编辑本地规则",
                        onClick = { state.openConfig(name) })
                }
            }
            FlatButton("取消", Modifier.fillMaxWidth()) { state.showConfigMenu = false }
        }
    }

    // 配置编辑器：结构化 UI（开关/参数/规则列表），可切原文
    state.configName?.let { name ->
        StaticListDialog(name, onDismissRequest = { state.editLine = null; state.configName = null }) {
            val configFontScale = LocalDensity.current.fontScale
            BoxWithConstraints(Modifier.fillMaxWidth().padding(horizontal = 10.dp)) {
                FlowRow(
                    Modifier.fillMaxWidth(),
                    maxItemsInEachRow = if (maxWidth >= 320.dp * configFontScale) 2 else 1,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                    itemVerticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(if (state.configRawMode) "原文模式" else "开关控制、参数设置、规则管理",
                        style = MochiTheme.textStyles.footnote,
                        color = MochiTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.weight(1f))
                    MochiButton(
                        onClick = {
                            if (state.configRawMode) {
                                state.parseConfig()
                            } else {
                                state.configText = state.serializeConfig()
                            }
                            state.configRawMode = !state.configRawMode
                        },
                        modifier = Modifier.weight(1f),
                        style = MochiButtonStyle.Text, minHeight = 48.dp,
                    ) { Text(if (state.configRawMode) "切换到结构化" else "切换到原文") }
                }
            }
            if (state.configRawMode) {
                MochiTextField(
                    keyboardOptions = LiteralInputOptions,
                    value = state.configText,
                    onValueChange = { state.configText = it },
                    singleLine = false,
                    maxLines = 18,
                    modifier = Modifier.fillMaxWidth().weight(1f, fill = false)
                        .padding(horizontal = 10.dp),
                )
            } else {
                val visibleLines = state.configLines.filterNot { it.kind == "raw" }
                LazyColumn(
                    modifier = Modifier.fillMaxWidth().weight(1f, fill = false),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                    overscrollEffect = null,
                ) {
                    items(visibleLines, key = { it.rowId }, contentType = { it.kind }) { line ->
                        when (line.kind) {
                            "switch" -> StaticRow(
                                title = line.key,
                                subtitle = line.note,
                                // 标题、说明与开关合成一个可访问节点：读屏一次读到名字和状态，
                                // 动作只有那一个开关，不额外造焦点，也不重复朗读同一个名字。
                                modifier = Modifier.semantics(mergeDescendants = true) {},
                                trailing = {
                                    val on = line.value == "1"
                                    MochiSwitch(
                                        checked = on,
                                        modifier = Modifier.semantics {
                                            stateDescription = if (on) "已开启" else "已关闭"
                                        },
                                        onCheckedChange = {
                                            line.value = if (it) "1" else "0"
                                        },
                                    )
                                },
                            )
                            "param" -> Column(
                                Modifier.fillMaxWidth().rowSurface(null).padding(12.dp),
                                verticalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                Text(line.key, style = MochiTheme.textStyles.body,
                                    color = MochiTheme.colorScheme.onSurface)
                                if (line.note.isNotEmpty()) {
                                    Text(line.note, style = MochiTheme.textStyles.footnote,
                                        color = MochiTheme.colorScheme.onSurfaceVariant)
                                }
                                MochiTextField(
                                    keyboardOptions = LiteralInputOptions,
                                    value = line.value,
                                    onValueChange = { line.value = it },
                                    modifier = Modifier.fillMaxWidth(),
                                )
                            }
                            "rule", "path" -> Column(
                                Modifier.fillMaxWidth().rowSurface(null).padding(12.dp),
                                verticalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                val ruleTitle = line.note.ifEmpty {
                                    line.value.substringBefore("|")
                                        .substringAfterLast('/')
                                        .ifEmpty { line.value }
                                }
                                Text(displayCandidatePath(ruleTitle), style = MochiTheme.textStyles.body,
                                    color = MochiTheme.colorScheme.onSurface)
                                Text(displayCandidatePath(line.value), style = MochiTheme.textStyles.footnote,
                                    color = MochiTheme.colorScheme.onSurfaceVariant)
                                Text("仅修改草稿，保存后生效；不会删除磁盘文件",
                                    style = MochiTheme.textStyles.footnote,
                                    color = MochiTheme.colorScheme.onSurfaceVariant)
                                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp),
                                    verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                    MochiButton(onClick = { state.editLine = line },
                                        modifier = Modifier.semantics {
                                            contentDescription = "编辑规则：${displayCandidatePath(line.value)}"
                                        },
                                        style = MochiButtonStyle.Text, minHeight = 48.dp,
                                    ) { Text("编辑规则") }
                                    MochiButton(
                                        onClick = { state.configLines.remove(line) },
                                        modifier = Modifier.semantics {
                                            contentDescription = "从草稿移除规则：${displayCandidatePath(line.value)}"
                                        },
                                        style = MochiButtonStyle.Text,
                                        minHeight = 48.dp,
                                    ) { Text("移除规则") }
                                }
                            }
                            else -> Unit
                        }
                    }
                    item(key = "add", contentType = "add") {
                        StaticRow(
                            title = "添加规则 / 路径",
                            subtitle = "源路径|目标路径，或单个路径条目",
                            leading = { GoldIcon("add") },
                            onClick = { state.addConfigRule() },
                        )
                    }
                }
            }
            val actionFontScale = LocalDensity.current.fontScale
            BoxWithConstraints(Modifier.fillMaxWidth().padding(horizontal = 10.dp, vertical = 8.dp)) {
                val boxMaxWidth = maxWidth
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    FlowRow(
                        Modifier.fillMaxWidth(),
                        maxItemsInEachRow = if (boxMaxWidth >= 240.dp * actionFontScale) 2 else 1,
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        MochiButton(onClick = { state.resetConfig() },
                            style = MochiButtonStyle.Tonal,
                            modifier = Modifier.weight(1f)) { Text("载入默认") }
                        MochiButton(onClick = { state.editLine = null; state.configName = null },
                            style = MochiButtonStyle.Tonal,
                            modifier = Modifier.weight(1f)) { Text("取消") }
                    }
                    MochiButton(onClick = { state.saveConfig() },
                        modifier = Modifier.fillMaxWidth()) { Text("保存") }
                }
            }
        }
    }

    // 规则/路径单行编辑
    state.editLine?.let { line -> ConfigRuleDialog(state, line) }

    // 自定义命令
    if (state.showCmd) {
        FormDialog("自定义 ROOT 命令", onDismissRequest = { state.showCmd = false }, actions = {
            MochiButton(onClick = { state.showCmd = false },
                style = MochiButtonStyle.Tonal,
                modifier = Modifier.weight(1f)) { Text("取消") }
            MochiButton(onClick = { state.runCmd() },
                enabled = !state.running && state.cmdText.isNotBlank(),
                modifier = Modifier.weight(1f)) { Text("执行") }
        }) {
            Text("ROOT 命令",
                style = MochiTheme.textStyles.footnote,
                color = MochiTheme.colorScheme.onSurfaceVariant)
            if (state.running) {
                DialogNote("有任务正在执行。草稿保留，任务结束后可执行。")
            }
            MochiTextField(
                keyboardOptions = LiteralInputOptions,
                value = state.cmdText,
                onValueChange = { state.cmdText = it },
                placeholder = "例如：df -h /data",
                supportingText = "以 ROOT 权限直接执行，输出写入执行日志。",
                singleLine = false,
                maxLines = 4,
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }

    state.logBrowsePaths?.let { paths -> LogPathsDialog(state, paths) }
    state.browseTarget?.let { target ->
        FolderDialog(target) { state.browseTarget = null }
    }
}

@Composable
private fun LogPathsDialog(state: AppState, paths: List<String>) {
    var filter by remember(paths) { mutableStateOf("") }
    val listState = rememberLazyListState()
    val visiblePaths = remember(paths, filter) {
        if (filter.isEmpty()) paths else paths.filter { it.contains(filter, ignoreCase = true) }
    }
    fun changeFilter(value: String) {
        if (value != filter) listState.requestScrollToItem(0)
        filter = value
    }
    fun dismiss() {
        if (state.logBrowsePaths === paths) state.logBrowsePaths = null
    }
    StaticListDialog("日志路径 · 只读", onDismissRequest = { dismiss() }) {
        LazyColumn(
            modifier = Modifier.fillMaxWidth().weight(1f, fill = false), state = listState,
            verticalArrangement = Arrangement.spacedBy(8.dp),
            overscrollEffect = null,
        ) {
            item(key = "filter", contentType = "controls") {
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    DialogNote("打开时的预览快照；选择后只读浏览，不修改文件。")
                    if (paths.isNotEmpty()) {
                        DialogNote("筛选日志路径")
                        MochiTextField(
                            keyboardOptions = LiteralInputOptions,
                            value = filter,
                            onValueChange = { changeFilter(it) },
                            placeholder = "按完整路径或片段筛选",
                            modifier = Modifier.fillMaxWidth(),
                        )
                        DialogNote("显示 ${visiblePaths.size} / ${paths.size} 条路径")
                        if (filter.isNotEmpty()) {
                            FlatButton("清除筛选") { changeFilter("") }
                        }
                    }
                }
            }
            if (paths.isEmpty()) {
                item(key = "empty", contentType = "empty") {
                    ListEmptyState("folder-open", "当前预览没有可浏览路径",
                        "仅列出当前显示日志中识别的路径；未扫描其他文件。")
                }
            } else if (visiblePaths.isEmpty()) {
                item(key = "no_matches", contentType = "empty") {
                    ListEmptyState("search", "没有匹配的日志路径", "试试更短的片段，或清除筛选。")
                }
            }
            items(visiblePaths, key = { it }, contentType = { "log-path" }) { path ->
                StaticRow(title = displayCandidatePath(path), subtitle = "只读浏览路径或所在目录",
                    leading = { GoldIcon("folder-open") },
                    onClickLabel = "只读浏览路径或所在目录", onClick = {
                        if (state.logBrowsePaths === paths) state.browse(path)
                    })
            }
        }
        FlatButton("关闭", Modifier.fillMaxWidth()) { dismiss() }
    }
}

@Composable
private fun ConfigRuleDialog(state: AppState, line: ConfigLine) {
    val adding = remember(line) { line !in state.configLines }
    var draft by remember(line) { mutableStateOf(line.value) }
    var attempted by remember(line) { mutableStateOf(false) }
    val ruleError = if (attempted && draft.isBlank()) "规则不能为空" else null
    FormDialog(if (adding) "添加规则 / 路径" else "编辑规则", onDismissRequest = { state.editLine = null }, actions = {
        MochiButton(onClick = { state.editLine = null },
            style = MochiButtonStyle.Tonal, modifier = Modifier.weight(1f)) { Text("取消") }
        MochiButton(onClick = {
            attempted = true
            val trimmed = draft.trim()
            if (trimmed.isEmpty()) state.toast("规则不能为空")
            else if (state.editLine === line && state.configName != null) {
                if (!adding && line !in state.configLines) return@MochiButton
                line.value = trimmed
                if (adding) {
                    val lastStructured = state.configLines.indexOfLast { it.kind != "raw" }
                    val insertAt = if (lastStructured >= 0) lastStructured + 1 else 0
                    state.configLines.add(insertAt, line)
                }
                state.editLine = null
            }
        }, modifier = Modifier.weight(1f)) { Text("完成") }
    }) {
        Text("规则 / 路径",
            style = MochiTheme.textStyles.footnote,
            color = MochiTheme.colorScheme.onSurfaceVariant)
        MochiTextField(
            keyboardOptions = LiteralInputOptions,
            value = draft,
            onValueChange = { draft = it.replace("\r", "").replace("\n", "") },
            error = ruleError,
            supportingText = "格式：源路径|目标路径；名单类填写单个路径",
            singleLine = true,
            maxLines = 1,
            modifier = Modifier.fillMaxWidth(),
        )
    }
}

@Composable
private fun TrashDialog(state: AppState) {
    StaticListDialog("回收站内容", onDismissRequest = { state.showTrash = false }) {
        TrashSummary(state)
        LazyColumn(
            modifier = Modifier.fillMaxWidth().weight(1f, fill = false),
            verticalArrangement = Arrangement.spacedBy(8.dp),
            overscrollEffect = null,
        ) {
            if (state.trashItems.isEmpty()) {
                item(key = "empty", contentType = "empty") {
                    ListEmptyState("archive", "回收站暂无文件", "开启回收站后，移入的文件会显示在这里。")
                }
            }
            if (state.trashItems.isNotEmpty()) {
                item(key = "selection", contentType = "controls") {
                    Column(Modifier.fillMaxWidth()) {
                        TrashSelectionToggle(state)
                        DialogNote("只更改本次清单的勾选；恢复或永久删除前仍会显示确认清单。")
                    }
                }
            }
            // 打开期间清单顺序固定，按勾选数组的下标区分重复路径。
            items(state.trashItems.size, key = { it }, contentType = { "trash" }) { i ->
                val item = state.trashItems[i]
                val checked by remember(i) {
                    derivedStateOf { state.trashChecked.getOrElse(i) { false } }
                }
                CheckRow(item.third,
                    "${AppState.human(item.first)} · 原路径 ${displayCandidatePath(item.third)}",
                    checked = checked, enabled = !state.running) {
                    if (!state.showTrash || state.running || state.trashItems.getOrNull(i) != item) return@CheckRow
                    state.trashChecked[i] = it
                }
            }
        }
        val trashFontScale = LocalDensity.current.fontScale
        BoxWithConstraints(Modifier.fillMaxWidth()) {
            val boxMaxWidth = maxWidth
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                FlowRow(
                    Modifier.fillMaxWidth(),
                    maxItemsInEachRow = if (boxMaxWidth >= 260.dp * trashFontScale) 2 else 1,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    TrashActionButton(state, restore = true, modifier = Modifier.weight(1f))
                    TrashActionButton(state, restore = false, modifier = Modifier.weight(1f))
                }
                FlatButton("取消", Modifier.fillMaxWidth()) { state.showTrash = false }
            }
        }
    }
}

@Composable
private fun TrashSelectionToggle(state: AppState) {
    val allSelected by remember(state) {
        derivedStateOf {
            state.trashItems.isNotEmpty() && state.trashItems.indices.all { state.trashChecked.getOrElse(it) { false } }
        }
    }
    FlatButton(if (allSelected) "取消全选" else "全选清单",
        modifier = Modifier.fillMaxWidth(), enabled = !state.running && state.trashItems.isNotEmpty()) {
        if (!state.showTrash || state.running || state.trashItems.isEmpty()) return@FlatButton
        Snapshot.withMutableSnapshot {
            val select = !state.trashItems.indices.all { state.trashChecked.getOrElse(it) { false } }
            for (i in state.trashItems.indices) state.trashChecked[i] = select
        }
    }
}

@Composable
private fun TrashActionButton(state: AppState, restore: Boolean, modifier: Modifier = Modifier) {
    val hasSelection by remember(state) { derivedStateOf { state.trashChecked.any { it } } }
    FlatButton(if (restore) "恢复勾选" else "永久删除", modifier,
        enabled = hasSelection && !state.running, destructive = !restore) { state.trashSelected(restore) }
}

@Composable
private fun TrashSummary(state: AppState) {
    val items = state.trashItems
    val total by remember(state) {
        derivedStateOf {
            items.indices.fold(0L) { sum, i ->
                if (state.trashChecked.getOrElse(i) { false }) Cleaner.saturatingAdd(sum, items[i].first) else sum
            }
        }
    }
    val checkedCount by remember(state) {
        derivedStateOf { items.indices.count { state.trashChecked.getOrElse(it) { false } } }
    }
    val emptyNote = "回收站为空。提示：回收站默认关闭，删除将直接执行；可在配置文件中开启「回收站」，开启后删除文件先移入此处。"
    val semanticText = remember(items, checkedCount, total) {
        if (items.isEmpty()) emptyNote
        else "共 ${items.size} 项 · 已勾选 $checkedCount 项 · ${AppState.human(total)}"
    }
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        RollingSummaryNote(
            empty = items.isEmpty(),
            emptyNote = emptyNote,
            totalItems = items.size,
            checkedCount = checkedCount,
            totalBytes = total,
            semanticText = semanticText,
        )
        if (items.isNotEmpty()) {
            val allBytes by remember(state) { derivedStateOf { state.trashItems.sumOf { it.first.toDouble() } } }
            val selectedBytes by remember(state) {
                derivedStateOf {
                    items.indices.sumOf { i ->
                        if (state.trashChecked.getOrElse(i) { false }) items[i].first.toDouble() else 0.0
                    }
                }
            }
            val fraction = if (allBytes > 0.0) (selectedBytes / allBytes).toFloat()
                else checkedCount.toFloat() / items.size
            GlassProgressBar(fraction, Modifier.padding(horizontal = 8.dp))
        }
    }
}
