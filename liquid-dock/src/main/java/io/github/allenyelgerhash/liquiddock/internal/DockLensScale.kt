package io.github.allenyelgerhash.liquiddock.internal

import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import io.github.allenyelgerhash.liquiddock.DockGeometry
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.sqrt

private val QuarterPi = (PI * 0.25).toFloat()
private val CapCorrection = 1f - QuarterPi

internal fun capsuleArea(w: Float, h: Float): Float =
    h * (w - h).coerceAtLeast(0f) + QuarterPi * h * h

internal fun capsuleAreaState(w: SpringState, h: SpringState): SpringState = SpringState(
    capsuleArea(w.position, h.position),
    h.position * w.velocity + (w.position - 2f * CapCorrection * h.position) * h.velocity,
)

internal fun Density.dockMotionDimensions(
    geometry: DockGeometry,
    tabsCount: Int,
    hasAction: Boolean,
): DockMotionDimensions {
    val slotWidth = geometry.slotWidth(tabsCount).toPx()
    val actionWidth = if (hasAction) geometry.actionGap + geometry.fabSize else 0.dp
    val sideRoom = ((geometry.stripWidth - geometry.bodyWidth - actionWidth).toPx() / 2f)
        .coerceIn(0f, geometry.actionGap.toPx())
    return DockMotionDimensions(
        baseHeight = geometry.height.toPx(),
        slotWidth = slotWidth,
        restWidth = slotWidth * geometry.restWidthRatio,
        restHeight = geometry.pillHeight.toPx(),
        holdWidth = slotWidth * geometry.pressedWidthRatio,
        holdHeight = geometry.pressedPillHeight.toPx(),
        maxWidth = geometry.maxPillWidth(tabsCount).toPx(),
        maxHeight = geometry.maxPillHeight.toPx(),
        lastCenter = (tabsCount - 1) * slotWidth,
        maxPanelShift = geometry.maxPanelShift.toPx(),
        outerRoom = geometry.bodyWidth.toPx() / 2f + sideRoom,
        expansionX = geometry.baseExpansionX,
    )
}

internal data class DockMotionDimensions(
    val baseHeight: Float,
    val slotWidth: Float,
    val restWidth: Float,
    val restHeight: Float,
    val holdWidth: Float,
    val holdHeight: Float,
    val maxWidth: Float,
    val maxHeight: Float,
    val lastCenter: Float,
    val maxPanelShift: Float,
    val outerRoom: Float,
    val expansionX: Float,
) {
    val restArea = capsuleArea(restWidth, restHeight)
    val holdArea = capsuleArea(holdWidth, holdHeight)
    val holdRatio = holdWidth / holdHeight
    private val usableMaxWidth = Math.nextDown(maxWidth)
    val tapWidth = minOf(holdWidth * 1.1153f, usableMaxWidth)
    private val minHeight = 0.93f * restHeight

    fun rubberBand(delta: Float): Float {
        val length = 0.55f * baseHeight
        return length * (0.35f * delta) / (length + 0.35f * abs(delta))
    }

    fun boundPanel(panel: SpringState) = panel.bounded(-maxPanelShift, maxPanelShift)

    fun boundWidth(w: SpringState) = w.bounded(minHeight, usableMaxWidth)

    fun boundHeight(h: SpringState, width: Float) = h.bounded(minHeight, minOf(maxHeight, width))

    fun boundCenter(center: SpringState, width: Float, base: Float, panel: Float): SpringState {
        val sx = 1f + expansionX * base
        val mid = lastCenter * 0.5f
        // On subpixel margins the resting end slot uses some of the usual rounding allowance.
        val roundingRoom = (outerRoom - restWidth * 0.5f - mid).coerceIn(0f, 0.5f)
        val room = (outerRoom - width * 0.5f - roundingRoom).coerceAtLeast(0f) / sx
        return center.bounded(mid - room - panel / sx, mid + room - panel / sx)
    }

    fun dragShape(area: SpringState, strain: SpringState): Pair<SpringState, SpringState> {
        val usableWidth = usableMaxWidth
        val raw = holdRatio * exp(2f * strain.position)
        val lowerHeight = area.position / (usableWidth + sqrt((usableWidth * usableWidth -
            4f * CapCorrection * area.position).coerceAtLeast(0f))) * 2f
        val lowRatio = maxOf(1f, area.position / (maxHeight * maxHeight) + CapCorrection)
        val minAreaHeight = maxOf(minHeight, lowerHeight)
        val highRatio = maxOf(lowRatio, area.position / (minAreaHeight * minAreaHeight) + CapCorrection)
        val rho = (holdRatio * exp(2f * strain.position.coerceIn(-0.14f, 0.18f))).coerceIn(lowRatio, highRatio)
        val h = sqrt(area.position / (rho - CapCorrection))
        val w = rho * h
        if (w >= usableWidth - 0.0001f) {
            val hv = area.velocity / (w - 2f * CapCorrection * h)
            return SpringState(w) to SpringState(h, hv)
        }
        val rhoVelocity = when {
            h >= maxHeight - 0.0001f || h <= minHeight + 0.0001f -> area.velocity / (h * h)
            rho == raw -> 2f * rho * strain.velocity
            else -> 0f
        }
        val hv = 0.5f * h * (area.velocity / area.position - rhoVelocity / (rho - CapCorrection))
        return SpringState(w, rhoVelocity * h + rho * hv) to SpringState(h, hv)
    }

    fun heightForArea(width: SpringState, area: SpringState): SpringState {
        val w = width.position
        val h = 2f * area.position / (w + sqrt((w * w - 4f * CapCorrection * area.position).coerceAtLeast(0f)))
        return boundHeight(SpringState(
            h,
            (area.velocity - h * width.velocity) / (w - 2f * CapCorrection * h).coerceAtLeast(1f),
        ), w)
    }
}

private fun SpringState.bounded(low: Float, high: Float): SpringState {
    val q = position.coerceIn(low, high)
    return if (position == q) this else SpringState(q, if ((q - position) * velocity > 0f) velocity else 0f)
}
