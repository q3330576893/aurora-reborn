package com.adgod.app

import android.app.Activity
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
import android.os.SystemClock
import android.view.FrameMetrics
import android.view.Window
import java.io.Closeable
import java.text.SimpleDateFormat
import java.util.ArrayDeque
import java.util.Date
import java.util.Locale
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.ceil

/**
 * Opt-in, bounded frame timing capture for this Activity's window. The callback copies
 * FrameMetrics before reading it and records into an in-memory ring without touching Compose state.
 *
 * Call [updateUiContext] when the visible page/surface changes, for example with surfaceType
 * "LiquidDock liquid glass" and uiLocation "设置页 / LazyColumn".
 */
internal class FrameMetricsRecorder(
    private val activity: Activity,
    maxSamples: Int = DEFAULT_MAX_SAMPLES,
) : Closeable {
    private val capacity = maxSamples.coerceAtLeast(1)
    private val lock = Any()
    // Default-sized deque: avoids allocating a 1200-slot backing array on app startup
    // while opt-in frame recording is disabled; capacity is still enforced below.
    private val samples = ArrayDeque<FrameSample>()
    private val uiContext = AtomicReference(UiContext(UNKNOWN_SURFACE, UNKNOWN_LOCATION))
    private val sessionStartElapsedNanos = SystemClock.elapsedRealtimeNanos()
    private val sessionStartWallMillis = System.currentTimeMillis()

    @Volatile private var enabled = false
    @Volatile private var closed = false
    @Volatile private var targetPeriodNanos = DEFAULT_FRAME_PERIOD_NANOS
    private var callbackThread: HandlerThread? = null
    private var callbackHandler: Handler? = null
    private var processingThread: HandlerThread? = null
    @Volatile private var processingHandler: Handler? = null
    private var listenerAttached = false
    private var lastSurfaceInput: String? = null
    private var lastLocationInput: String? = null

    private var totalSamples = 0L
    private var totalDeadlineMisses = 0L
    private var totalEstimatedMissedVsyncs = 0L
    private var totalListenerCallbackDrops = 0L

    private val listener = Window.OnFrameMetricsAvailableListener { _, metrics, dropCountSinceLastInvocation ->
        if (!enabled || closed) return@OnFrameMetricsAvailableListener

        // The framework may reuse its FrameMetrics instance after this callback returns.
        val frame = FrameMetrics(metrics)
        val context = uiContext.get()
        val callbackDrops = dropCountSinceLastInvocation.coerceAtLeast(0)
        val elapsedNanos = (SystemClock.elapsedRealtimeNanos() - sessionStartElapsedNanos).coerceAtLeast(0L)
        val processor = processingHandler ?: return@OnFrameMetricsAvailableListener
        processor.post {
            try {
                recordFrame(frame, callbackDrops, context, elapsedNanos)
            } catch (_: Throwable) {
                // Diagnostics must never interrupt rendering if a device omits a metric.
            }
        }
    }

    private fun recordFrame(
        frame: FrameMetrics,
        callbackDrops: Int,
        context: UiContext,
        elapsedNanos: Long,
    ) {
        val input = nonNegative(frame.getMetric(FrameMetrics.INPUT_HANDLING_DURATION))
        val animation = nonNegative(frame.getMetric(FrameMetrics.ANIMATION_DURATION))
        val layoutMeasure = nonNegative(frame.getMetric(FrameMetrics.LAYOUT_MEASURE_DURATION))
        val draw = nonNegative(frame.getMetric(FrameMetrics.DRAW_DURATION))
        val sync = nonNegative(frame.getMetric(FrameMetrics.SYNC_DURATION))
        val commandIssue = nonNegative(frame.getMetric(FrameMetrics.COMMAND_ISSUE_DURATION))
        val swapBuffers = nonNegative(frame.getMetric(FrameMetrics.SWAP_BUFFERS_DURATION))
        val unknownDelay = nonNegative(frame.getMetric(FrameMetrics.UNKNOWN_DELAY_DURATION))
        val frameNanos = nonNegative(frame.getMetric(FrameMetrics.TOTAL_DURATION))
        val intendedVsyncNanos = nonNegative(frame.getMetric(FrameMetrics.INTENDED_VSYNC_TIMESTAMP))
        val gpu = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            nonNegative(frame.getMetric(FrameMetrics.GPU_DURATION))
        } else 0L
        val firstDraw = frame.getMetric(FrameMetrics.FIRST_DRAW_FRAME) != 0L
        val deadlineNanos = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            nonNegative(frame.getMetric(FrameMetrics.DEADLINE))
        } else 0L
        val periodNanos = targetPeriodNanos.coerceAtLeast(1L)
        val deadlineBasis = if (deadlineNanos > 0L) "frame_deadline" else "display_period_fallback"
        val frameBudgetNanos = if (deadlineNanos > 0L) deadlineNanos else periodNanos
        // FIRST_DRAW_FRAME is retained for diagnostics, but excluded from jank totals.
        val deadlineMiss = !firstDraw && frameNanos > frameBudgetNanos
        val missedVsyncs = if (deadlineMiss) {
            (ceil(frameNanos.toDouble() / periodNanos).toInt() - 1).coerceAtLeast(1)
        } else 0
        val stage = dominantStage(
            unknownDelay, input, animation, layoutMeasure, draw, sync, commandIssue, swapBuffers, gpu,
        )
        val sample = FrameSample(
            elapsedNanos = elapsedNanos,
            intendedVsyncNanos = intendedVsyncNanos,
            frameNanos = frameNanos,
            targetPeriodNanos = periodNanos,
            deadlineNanos = deadlineNanos,
            isFirstDraw = firstDraw,
            isDeadlineMiss = deadlineMiss,
            deadlineBasis = deadlineBasis,
            estimatedMissedVsyncs = missedVsyncs,
            listenerCallbackDrops = callbackDrops,
            dominantStage = stage,
            surfaceType = context.surfaceType,
            uiLocation = context.uiLocation,
            inputNanos = input,
            animationNanos = animation,
            layoutMeasureNanos = layoutMeasure,
            drawNanos = draw,
            syncNanos = sync,
            commandIssueNanos = commandIssue,
            swapBuffersNanos = swapBuffers,
            unknownDelayNanos = unknownDelay,
            gpuNanos = gpu,
        )
        synchronized(lock) {
            if (!enabled || closed) return
            if (samples.size == capacity) samples.removeFirst()
            samples.addLast(sample)
            totalSamples++
            if (deadlineMiss) {
                totalDeadlineMisses++
                totalEstimatedMissedVsyncs += missedVsyncs
            }
            totalListenerCallbackDrops += callbackDrops
        }
    }

    /** Enable or disable collection. Buffered samples remain available while disabled. */
    fun setEnabled(value: Boolean) {
        if (closed || enabled == value) return
        enabled = value
        if (value) refreshTargetPeriod()
        onMainThread {
            synchronized(lock) {
                if (closed) return@synchronized
                val window = activity.window
                if (enabled && !listenerAttached) {
                    window.addOnFrameMetricsAvailableListener(listener, ensureCallbackHandler())
                    listenerAttached = true
                } else if (!enabled && listenerAttached) {
                    window.removeOnFrameMetricsAvailableListener(listener)
                    listenerAttached = false
                }
            }
        }
    }

    /** Update labels on page/surface changes; this method does not publish Compose state. */
    @Synchronized
    fun updateUiContext(surfaceType: String, uiLocation: String) {
        // SideEffect repeats on recomposition; skip the sanitizing allocations when raw input is unchanged.
        if (surfaceType == lastSurfaceInput && uiLocation == lastLocationInput) return
        lastSurfaceInput = surfaceType
        lastLocationInput = uiLocation
        val nextSurface = cleanLabel(surfaceType, UNKNOWN_SURFACE)
        val nextLocation = cleanLabel(uiLocation, UNKNOWN_LOCATION)
        val current = uiContext.get()
        if (current.surfaceType == nextSurface && current.uiLocation == nextLocation) return
        uiContext.set(
            UiContext(
                surfaceType = nextSurface,
                uiLocation = nextLocation,
            ),
        )
    }

    /** Refresh the expected display period after a display mode/configuration change. */
    fun refreshTargetPeriod() {
        val refreshRate = activity.window.decorView.display?.refreshRate
        targetPeriodNanos = if (refreshRate != null && refreshRate.isFinite() && refreshRate > 0f) {
            (1_000_000_000.0 / refreshRate.toDouble()).toLong().coerceAtLeast(1L)
        } else DEFAULT_FRAME_PERIOD_NANOS
    }

    /** Clear retained records and counters without changing whether capture is enabled. */
    fun clear() {
        synchronized(lock) {
            samples.clear()
            totalSamples = 0L
            totalDeadlineMisses = 0L
            totalEstimatedMissedVsyncs = 0L
            totalListenerCallbackDrops = 0L
        }
    }

    /** Format a TSV snapshot for inclusion in the app log export. */
    fun formatForExport(): String {
        val snapshot: List<FrameSample>
        val captured: CaptureSummary
        synchronized(lock) {
            snapshot = samples.toList()
            captured = CaptureSummary(
                totalSamples = totalSamples,
                totalDeadlineMisses = totalDeadlineMisses,
                totalEstimatedMissedVsyncs = totalEstimatedMissedVsyncs,
                totalListenerCallbackDrops = totalListenerCallbackDrops,
                enabled = enabled,
            )
        }

        val startedAt = ExportTimeFormat.get().format(Date(sessionStartWallMillis))
        return buildString(1024 + snapshot.size * 320) {
            appendLine("[帧时间记录]")
            appendLine("started_at=" + startedAt)
            appendLine("enabled=" + captured.enabled)
            appendLine("retained=" + snapshot.size + "/" + capacity + "; total_samples=" + captured.totalSamples)
            appendLine("ui_deadline_misses=" + captured.totalDeadlineMisses +
                "; estimated_missed_vsyncs=" + captured.totalEstimatedMissedVsyncs)
            appendLine("collection_callback_drops=" + captured.totalListenerCallbackDrops)
            appendLine("miss_location=largest measured stage hint + UI surface/context captured at callback")
            appendLine("collection_callback_drops are missing listener reports, separate from UI deadline misses")
            appendLine(
                "elapsed_ms\tintended_vsync_ns\tframe_ms\tdeadline_ms\ttarget_period_ms\tfirst_draw\t" +
                    "deadline_miss\tdeadline_basis\testimated_missed_vsyncs\tlargest_stage_hint\t" +
                    "collection_callback_drops\tsurface_type\tui_location\tinput_ms\tanimation_ms\t" +
                    "layout_measure_ms\tdraw_ms\tsync_ms\tcommand_issue_ms\tswap_buffers_ms\t" +
                    "unknown_delay_ms\tgpu_ms",
            )
            for (sample in snapshot) {
                append(sample.elapsedNanos / NANOS_PER_MILLI).append('\t')
                append(sample.intendedVsyncNanos).append('\t')
                append(formatMillis(sample.frameNanos)).append('\t')
                append(formatMillis(sample.deadlineNanos)).append('\t')
                append(formatMillis(sample.targetPeriodNanos)).append('\t')
                append(sample.isFirstDraw).append('\t')
                append(sample.isDeadlineMiss).append('\t')
                append(sample.deadlineBasis).append('\t')
                append(sample.estimatedMissedVsyncs).append('\t')
                append(sample.dominantStage).append('\t')
                append(sample.listenerCallbackDrops).append('\t')
                append(tsv(sample.surfaceType)).append('\t')
                append(tsv(sample.uiLocation)).append('\t')
                append(formatMillis(sample.inputNanos)).append('\t')
                append(formatMillis(sample.animationNanos)).append('\t')
                append(formatMillis(sample.layoutMeasureNanos)).append('\t')
                append(formatMillis(sample.drawNanos)).append('\t')
                append(formatMillis(sample.syncNanos)).append('\t')
                append(formatMillis(sample.commandIssueNanos)).append('\t')
                append(formatMillis(sample.swapBuffersNanos)).append('\t')
                append(formatMillis(sample.unknownDelayNanos)).append('\t')
                appendLine(formatMillis(sample.gpuNanos))
            }
            if (snapshot.isEmpty()) appendLine("暂无帧采样")
        }
    }

    override fun close() {
        if (closed) return
        closed = true
        enabled = false
        onMainThread {
            synchronized(lock) {
                if (listenerAttached) {
                    activity.window.removeOnFrameMetricsAvailableListener(listener)
                    listenerAttached = false
                }
            }
        }
        synchronized(lock) {
            callbackThread?.quitSafely()
            callbackThread = null
            callbackHandler = null
            processingThread?.quitSafely()
            processingThread = null
            processingHandler = null
        }
    }

    private fun ensureCallbackHandler(): Handler {
        callbackHandler?.let { return it }
        val processor = HandlerThread("adgod-frame-metrics-process").apply { start() }
        processingThread = processor
        processingHandler = Handler(processor.looper)
        val thread = HandlerThread("adgod-frame-metrics").apply { start() }
        return Handler(thread.looper).also {
            callbackThread = thread
            callbackHandler = it
        }
    }

    private fun onMainThread(block: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) block() else activity.runOnUiThread(block)
    }

    private data class UiContext(val surfaceType: String, val uiLocation: String)

    private data class FrameSample(
        val elapsedNanos: Long,
        val intendedVsyncNanos: Long,
        val frameNanos: Long,
        val targetPeriodNanos: Long,
        val deadlineNanos: Long,
        val isFirstDraw: Boolean,
        val isDeadlineMiss: Boolean,
        val deadlineBasis: String,
        val estimatedMissedVsyncs: Int,
        val listenerCallbackDrops: Int,
        val dominantStage: String,
        val surfaceType: String,
        val uiLocation: String,
        val inputNanos: Long,
        val animationNanos: Long,
        val layoutMeasureNanos: Long,
        val drawNanos: Long,
        val syncNanos: Long,
        val commandIssueNanos: Long,
        val swapBuffersNanos: Long,
        val unknownDelayNanos: Long,
        val gpuNanos: Long,
    )

    private data class CaptureSummary(
        val totalSamples: Long,
        val totalDeadlineMisses: Long,
        val totalEstimatedMissedVsyncs: Long,
        val totalListenerCallbackDrops: Long,
        val enabled: Boolean,
    )

    private companion object {
        const val DEFAULT_MAX_SAMPLES = 1_200
        const val NANOS_PER_MILLI = 1_000_000L
        const val MILLIS_EXACT_LIMIT = 9_007_199_254_740_992L
        const val DEFAULT_FRAME_PERIOD_NANOS = 16_666_667L
        const val UNKNOWN_SURFACE = "unknown"
        const val UNKNOWN_LOCATION = "unknown"

        val ExportTimeFormat: ThreadLocal<SimpleDateFormat> = ThreadLocal.withInitial {
            SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.US)
        }

        fun nonNegative(value: Long): Long = value.coerceAtLeast(0L)

        fun formatMillis(nanos: Long): String {
            if (nanos < 0L || nanos > MILLIS_EXACT_LIMIT) {
                return String.format(Locale.US, "%.3f", nanos.toDouble() / NANOS_PER_MILLI)
            }
            var whole = nanos / NANOS_PER_MILLI
            var frac = (nanos % NANOS_PER_MILLI + 500L) / 1000L
            if (frac >= 1000L) {
                whole++
                frac = 0L
            }
            val digits = when {
                frac >= 100L -> frac.toString()
                frac >= 10L -> "0$frac"
                else -> "00$frac"
            }
            return "$whole.$digits"
        }

        fun cleanLabel(value: String, fallback: String): String {
            val cleaned = value.filterNot { it.isISOControl() }.trim().take(96)
            return cleaned.ifEmpty { fallback }
        }

        fun tsv(value: String): String = value.replace('\t', ' ').replace('\r', ' ').replace('\n', ' ')

        fun dominantStage(
            unknownDelay: Long,
            input: Long,
            animation: Long,
            layoutMeasure: Long,
            draw: Long,
            sync: Long,
            commandIssue: Long,
            swapBuffers: Long,
            gpu: Long,
        ): String {
            // Allocation-free equivalent of the previous stage-array max scan, executed once
            // per recorded frame. Strict > keeps the earlier stage on ties, preserving the
            // previous iteration order (unknown_delay, input, animation, layout_measure,
            // draw, sync, command_issue, swap_buffers, gpu); all-zero input yields "unknown".
            var best = "unknown"
            var bestNanos = 0L
            if (unknownDelay > bestNanos) { bestNanos = unknownDelay; best = "unknown_delay" }
            if (input > bestNanos) { bestNanos = input; best = "input" }
            if (animation > bestNanos) { bestNanos = animation; best = "animation" }
            if (layoutMeasure > bestNanos) { bestNanos = layoutMeasure; best = "layout_measure" }
            if (draw > bestNanos) { bestNanos = draw; best = "draw" }
            if (sync > bestNanos) { bestNanos = sync; best = "sync" }
            if (commandIssue > bestNanos) { bestNanos = commandIssue; best = "command_issue" }
            if (swapBuffers > bestNanos) { bestNanos = swapBuffers; best = "swap_buffers" }
            if (gpu > bestNanos) { bestNanos = gpu; best = "gpu" }
            return best
        }
    }
}
