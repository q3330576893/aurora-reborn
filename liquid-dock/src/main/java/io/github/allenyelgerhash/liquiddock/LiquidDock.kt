package io.github.allenyelgerhash.liquiddock

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicText
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ColorFilter
import androidx.compose.ui.graphics.Shadow
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.rememberVectorPainter
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.PlatformTextStyle
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.LineHeightStyle
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.allenyelgerhash.liquiddock.internal.LiquidBottomTab
import io.github.allenyelgerhash.liquiddock.internal.LiquidBottomTabs
import io.github.allenyelgerhash.liquiddock.internal.LiquidButton
import com.kyant.backdrop.Backdrop

private val DockTextStyle = TextStyle(
    platformStyle = PlatformTextStyle(includeFontPadding = false),
    lineHeightStyle = LineHeightStyle(
        alignment = LineHeightStyle.Alignment.Center,
        trim = LineHeightStyle.Trim.None,
    ),
)

/**
 * A labeled dock slot with an optional count badge.
 *
 * @property label The visible tab label.
 * @property badgeCount Counts above zero are shown. Counts above 99 appear as 99+.
 */
@Immutable
public data class LiquidDockTab(public val label: String, public val badgeCount: Int = 0)

/**
 * Displays the responsive LiquidDock over the provided page backdrop.
 *
 * Four tabs are calibrated. Three and five tabs are experimental and their proportions
 * are uncalibrated. API 33+ supports the full optical treatment.
 *
 * @param backdrop Live background captured by the caller, or null for a tinted dock.
 * @param tabs Slot labels and optional badges, in display order.
 * @param selectedIndex Currently selected slot, owned by the caller.
 * @param onSelect Receives new selections, including a slot reached after a drag hover.
 * @param modifier Modifier applied to the centered dock container.
 * @param actionIcon Optional icon for the separate circular action.
 * @param actionLabel Accessibility label for the action icon.
 * @param onAction Optional action callback. An icon and callback are both required to show the button.
 * @param colors Foreground, badge, and fallback surface colors.
 * @param hapticFeedbackEnabled Whether tab selection changes emit subtle haptic feedback.
 */
@Composable
public fun LiquidDock(
    backdrop: Backdrop?,
    tabs: List<LiquidDockTab>,
    selectedIndex: Int,
    onSelect: (Int) -> Unit,
    modifier: Modifier = Modifier,
    actionIcon: ImageVector? = null,
    actionLabel: String? = null,
    onAction: (() -> Unit)? = null,
    colors: LiquidDockColors = LiquidDockDefaults.defaultColors,
    hapticFeedbackEnabled: Boolean = true,
) {
    if (tabs.isEmpty()) return
    require(tabs.size in 3..5) { "LiquidDock accepts three to five tabs." }
    val safeSelectedIndex = selectedIndex.coerceIn(tabs.indices)
    val supportedBackdrop = backdrop?.takeIf { android.os.Build.VERSION.SDK_INT >= 31 }
    val hasAction = actionIcon != null && onAction != null
    val haptic = LocalHapticFeedback.current
    val currentOnSelect by rememberUpdatedState(onSelect)
    val latestSelectedIndex by rememberUpdatedState(safeSelectedIndex)
    val handleSelect: (Int) -> Unit = remember(haptic, hapticFeedbackEnabled) {
        { index ->
            if (hapticFeedbackEnabled) {
                haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove)
            }
            currentOnSelect(index)
        }
    }
    BoxWithConstraints(modifier, contentAlignment = Alignment.Center) {
        if (maxWidth <= 0.dp) return@BoxWithConstraints
        // Geometry and both text styles only depend on width/density/colors; cache them so a
        // selected-index recomposition (e.g. tab switch) does not rebuild Dp/Sp/TextStyle objects.
        val geometry = remember(maxWidth, hasAction) { dockGeometry(maxWidth, hasAction = hasAction) }
        val density = LocalDensity.current
        val foreground = colors.content
        val surfaceColor = remember(colors) { dockContainerColor(colors) }
        val labelStyle = remember(density, geometry.height, foreground) {
            // Subtle ambient halo keeps white labels crisp when the raised lens crosses pure light pages,
            // while staying virtually imperceptible over dark/colorful video feeds.
            DockTextStyle.copy(
                color = foreground,
                fontSize = with(density) { (geometry.height * 0.228f).toSp() },
                fontWeight = FontWeight.SemiBold,
                lineHeight = with(density) { (geometry.height * 0.375f).toSp() },
                shadow = Shadow(
                    color = Color.Black.copy(alpha = 0.16f),
                    offset = Offset(0f, 0.5f),
                    blurRadius = 2.2f,
                ),
            )
        }
        val badgeStyle = remember(density, geometry.height, colors.badgeContent) {
            DockTextStyle.copy(
                color = colors.badgeContent,
                fontSize = with(density) { (geometry.height * 0.18f).toSp() },
                lineHeight = with(density) { (geometry.height * 0.215f).toSp() },
                fontWeight = FontWeight.SemiBold,
            )
        }
        Row(
            horizontalArrangement = Arrangement.spacedBy(geometry.actionGap),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            LiquidBottomTabs(
                selectedTabIndex = { safeSelectedIndex },
                onTabSelected = handleSelect,
                backdrop = supportedBackdrop,
                tabsCount = tabs.size,
                hasAction = hasAction,
                geometry = geometry,
                modifier = Modifier.width(geometry.bodyWidth),
                surfaceColor = surfaceColor,
            ) {
                tabs.forEachIndexed { index, tab ->
                    // Remember each slot's click lambda; it reads the latest selection through
                    // rememberUpdatedState so tab switches do not allocate four new closures.
                    val onSlotClick: () -> Unit = remember(index, handleSelect) {
                        { if (latestSelectedIndex != index) handleSelect(index) }
                    }
                    LiquidBottomTab(
                        onClick = onSlotClick,
                        modifier = Modifier.semantics { selected = safeSelectedIndex == index },
                    ) {
                        Box(contentAlignment = Alignment.Center) {
                            BasicText(
                                text = tab.label,
                                style = labelStyle,
                                maxLines = 1,
                                softWrap = false,
                                overflow = TextOverflow.Ellipsis,
                            )
                            if (tab.badgeCount > 0) {
                                BasicText(
                                    text = if (tab.badgeCount > 99) "99+" else tab.badgeCount.toString(),
                                    style = badgeStyle,
                                    modifier = Modifier
                                        .align(Alignment.TopEnd)
                                        .offset(x = geometry.height * 0.24f, y = -geometry.height * 0.145f)
                                        .defaultMinSize(minWidth = geometry.height * 0.295f)
                                        .background(colors.badge, CircleShape)
                                        .padding(horizontal = geometry.height * 0.062f, vertical = geometry.height * 0.018f),
                                )
                            }
                        }
                    }
                }
            }
            if (hasAction) {
                val icon = actionIcon
                val click = onAction
                if (icon != null && click != null) {
                    LiquidButton(
                        onClick = click,
                        backdrop = supportedBackdrop,
                        modifier = Modifier.size(geometry.fabSize),
                        surfaceColor = surfaceColor,
                    ) {
                        val label = actionLabel
                        val iconModifier = if (label != null) {
                            Modifier.size(geometry.fabSize * 0.415f).semantics {
                                contentDescription = label
                                role = Role.Image
                            }
                        } else {
                            Modifier.size(geometry.fabSize * 0.415f)
                        }
                        Image(
                            painter = rememberVectorPainter(icon),
                            contentDescription = null,
                            modifier = iconModifier,
                            colorFilter = if (foreground == Color.Unspecified) null
                            else ColorFilter.tint(foreground),
                        )
                    }
                }
            }
        }
    }
}
