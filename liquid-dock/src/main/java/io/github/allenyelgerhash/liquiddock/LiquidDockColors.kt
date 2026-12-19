package io.github.allenyelgerhash.liquiddock

import android.os.Build
import androidx.compose.runtime.Immutable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.unit.Dp

/**
 * User-supplied colors for parts of the dock outside its calibrated optical material.
 *
 * @property badge Badge background color.
 * @property translucentFallback Surface tint for blur-capable devices and for a missing backdrop.
 * @property legacyFallback Surface color for devices below API 31.
 * @property content Foreground color for tab labels and the circular action icon.
 * @property badgeContent Foreground color for badge text.
 */
@Immutable
public data class LiquidDockColors(
    public val badge: Color,
    public val translucentFallback: Color,
    public val legacyFallback: Color,
    public val content: Color = Color.White,
    public val badgeContent: Color = Color.White,
)

/** Default colors and layout clearance helpers for [LiquidDock]. */
public object LiquidDockDefaults {
    /**
     * Builds a dock palette with optional color overrides.
     *
     * @param badge Badge background color.
     * @param translucentFallback Surface tint for API 31–32 and for a missing backdrop on API 33+.
     * @param legacyFallback Surface color for API 26–30.
     * @param content Foreground color for tab labels and the circular action icon.
     * @param badgeContent Foreground color for badge text.
     */
    /** Shared default palette; callers that do not override colors can reuse this instance. */
    public val defaultColors: LiquidDockColors = LiquidDockColors(
        badge = Color(0xFFFE2C55),
        translucentFallback = Color.Black.copy(alpha = 0.24f),
        legacyFallback = Color(0xFF373737).copy(alpha = 0.92f),
        content = Color.White,
        badgeContent = Color.White,
    )

    public fun colors(
        badge: Color = defaultColors.badge,
        translucentFallback: Color = defaultColors.translucentFallback,
        legacyFallback: Color = defaultColors.legacyFallback,
        content: Color = defaultColors.content,
        badgeContent: Color = defaultColors.badgeContent,
    ): LiquidDockColors = LiquidDockColors(
        badge = badge,
        translucentFallback = translucentFallback,
        legacyFallback = legacyFallback,
        content = content,
        badgeContent = badgeContent,
    )

    /**
     * Total vertical height occupied by the dock's optical envelope and standard bottom gap
     * at the given available [stripWidth].
     */
    public fun occupiedHeight(stripWidth: Dp): Dp = dockOccupiedHeight(stripWidth)

    /**
     * Recommended bottom content padding so scrollable host content clears the dock, its raised
     * lens overhang, and its floating shadow at the given available [stripWidth].
     */
    public fun contentClearance(stripWidth: Dp): Dp = dockClear(stripWidth)
}

internal fun dockContainerColor(colors: LiquidDockColors = LiquidDockDefaults.defaultColors): Color =
    if (Build.VERSION.SDK_INT >= 31) colors.translucentFallback else colors.legacyFallback

/** API <33 (or missing backdrop) has no runtime-shader glass, so draw the flat fallback tint. */
internal fun DrawScope.drawDockFallbackSurface(surfaceColor: Color) {
    if (Build.VERSION.SDK_INT < 33) {
        drawRect(surfaceColor)
        if (Build.VERSION.SDK_INT >= 31) drawRect(Color.White.copy(alpha = 0.08f))
    }
}
