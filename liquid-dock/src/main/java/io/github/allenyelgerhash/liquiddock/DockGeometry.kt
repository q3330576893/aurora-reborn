package io.github.allenyelgerhash.liquiddock

import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp

private const val K_DOCK_BODY = 4.5800f      // W_base / H_base (plump 393/412dp native calibration)
private const val K_DOCK_FAB = 1.0000f       // D_fab / H_base
private const val K_DOCK_GAP = 0.1860f       // gap / H_base
private const val K_DOCK_TOTAL = K_DOCK_BODY + K_DOCK_FAB + K_DOCK_GAP // 5.7660f
private const val K_STRIP_FILL = 0.9000f     // W_total / W_screen (~64.2dp @ 411.4dp, ~65.9dp @ 430dp)
private const val K_INSET_H = 0.2150f        // listInsetH / H_base (slotWidth = 1.0375 * H_base)
private const val K_PILL_H = 0.8560f         // H_pill / H_base (concentric margin 0.0720 * H_base)
private const val K_PILL_INSET_Y = (1f - K_PILL_H) * 0.5f // 0.0720f
private const val K_LENS_H = 1.1940f         // H_lens / H_base (223.5 / 187.2)
private const val K_SLOT_4 = (K_DOCK_BODY - 2f * K_INSET_H) / 4f       // 1.0375f
private const val K_REST_WIDTH_RATIO = (2f * (K_INSET_H + K_SLOT_4 * 0.5f - K_PILL_INSET_Y)) / K_SLOT_4 // 1.27566f -> W_pill / H_pill == 1.5461, pillInsetX == pillInsetY
private const val K_PRESSED_WIDTH_RATIO = (1.4150f * K_LENS_H) / K_SLOT_4 // 1.62844f -> W_lens / H_lens == 1.4150

/** Single-scale responsive geometry driven by H_base(stripWidth), locking plump aspect ratios across widths. */
internal data class DockGeometry(
    val stripWidth: Dp,
    val bodyWidth: Dp,
    val height: Dp = 64.dp,
    val fabSize: Dp = height,
    val listInsetH: Dp = height * K_INSET_H,
    val pillHeight: Dp = height * K_PILL_H,
    val actionGap: Dp = height * K_DOCK_GAP,
    val hasAction: Boolean = true,
) {
    val baseExpansionX: Float get() = 0.045f
    val baseExpansionY: Float get() = 0.045f
    val pressedPillHeight: Dp get() = height * K_LENS_H
    val restWidthRatio: Float get() = K_REST_WIDTH_RATIO
    val pressedWidthRatio: Float get() = K_PRESSED_WIDTH_RATIO
    val maxPanelShift: Dp get() = height * 0.055f
    val maxVelocityStretch: Float get() {
        val totalWidth = if (hasAction) bodyWidth + actionGap + fabSize else bodyWidth
        val sideRoom = (stripWidth - totalWidth) / 2
        val endExpansionShift = slotWidth(4) * (1.5f * baseExpansionX)
        val safeWidth = slotWidth(4) + (sideRoom + listInsetH - maxPanelShift - endExpansionShift - 0.5.dp) * 2
        return (safeWidth / (slotWidth(4) * pressedWidthRatio) - 1f).coerceIn(0f, 0.157f)
    }
    val opticalInset: Dp get() = (height * 0.145f + 9.0.dp).coerceAtLeast(18.dp)
    val layoutHeight: Dp get() = height + opticalInset * 2
    val maxPillHeight: Dp get() = pressedPillHeight * 1.04f
    fun maxPillWidth(tabCount: Int): Dp = slotWidth(tabCount) * pressedWidthRatio * (1f + maxVelocityStretch)
    fun horizontalOverhang(tabCount: Int): Dp = ((maxPillWidth(tabCount) - slotWidth(tabCount)) / 2 - listInsetH).coerceAtLeast(0.dp)
    val pillInsetY: Dp get() = (height - pillHeight) / 2
    fun slotWidth(tabCount: Int): Dp = (bodyWidth - listInsetH * 2) / tabCount
}

internal fun dockGeometry(stripWidth: Dp, hasAction: Boolean = true): DockGeometry {
    val effectiveStrip = stripWidth.coerceIn(308.dp, 422.dp)
    val calibratedHeight = effectiveStrip * (K_STRIP_FILL / K_DOCK_TOTAL)
    val visibleWidthRatio = if (hasAction) K_DOCK_TOTAL else K_DOCK_BODY
    val h = minOf(calibratedHeight, stripWidth * (K_STRIP_FILL / visibleWidthRatio))
    return DockGeometry(
        stripWidth = stripWidth,
        bodyWidth = h * K_DOCK_BODY,
        height = h,
        fabSize = h * K_DOCK_FAB,
        listInsetH = h * K_INSET_H,
        pillHeight = h * K_PILL_H,
        actionGap = h * K_DOCK_GAP,
        hasAction = hasAction,
    )
}

/** Recommended vertical spacing between the dock layout container and the navigation bar inset. */
public val DockBottomGap: Dp = 12.dp

/** Total vertical space occupied by the dock container, including its optical overhang and [DockBottomGap]. */
public fun dockOccupiedHeight(stripWidth: Dp, hasAction: Boolean = true): Dp =
    dockGeometry(stripWidth, hasAction).layoutHeight + DockBottomGap

/** Recommended bottom clearance for scrollable content displayed behind the dock. */
public fun dockClear(stripWidth: Dp, hasAction: Boolean = true): Dp =
    dockOccupiedHeight(stripWidth, hasAction) + 30.dp
