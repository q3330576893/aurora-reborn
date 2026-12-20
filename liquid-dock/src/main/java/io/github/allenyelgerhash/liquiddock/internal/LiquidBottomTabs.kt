/*
 * Copyright 2025 Kyant
 * Modifications Copyright 2026 allenyelger-hash
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     https://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */
package io.github.allenyelgerhash.liquiddock.internal

import android.graphics.BlurMaskFilter
import android.os.Build
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.layout.absoluteOffset
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.RoundRect
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.ClipOp
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Paint
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.addOutline
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.clipRect
import androidx.compose.ui.graphics.drawscope.clipPath
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.SemanticsPropertyKey
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.util.fastRoundToInt
import androidx.compose.ui.util.lerp
import androidx.compose.ui.zIndex
import io.github.allenyelgerhash.liquiddock.DockGeometry
import io.github.allenyelgerhash.liquiddock.dockContainerColor
import io.github.allenyelgerhash.liquiddock.drawDockFallbackSurface
import com.kyant.backdrop.Backdrop
import com.kyant.backdrop.backdrops.layerBackdrop
import com.kyant.backdrop.backdrops.rememberCombinedBackdrop
import com.kyant.backdrop.backdrops.rememberLayerBackdrop
import com.kyant.backdrop.drawBackdrop
import com.kyant.backdrop.drawPlainBackdrop
import com.kyant.shapes.Capsule
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.min

// Non-accessibility test probes; they expose the single animation, never store another copy.
internal val DockSelectedIndex = SemanticsPropertyKey<Int>("DockSelectedIndex")
internal val DockLensPressProgress = SemanticsPropertyKey<Float>("DockLensPressProgress")
internal val DockLensClarity = SemanticsPropertyKey<Float>("DockLensClarity")
internal val DockLensPosition = SemanticsPropertyKey<Float>("DockLensPosition")
internal val DockDragVelocity = SemanticsPropertyKey<Float>("DockDragVelocity")
internal val DockLensWidthScale = SemanticsPropertyKey<Float>("DockLensWidthScale")
internal val DockLensHeightScale = SemanticsPropertyKey<Float>("DockLensHeightScale")

// Native blur kernels are rebuilt only when the quantized radius changes. Animated capsule
// sizes previously recreated a BlurMaskFilter on nearly every frame for each shadow layer;
// half-pixel steps keep the kernel visually identical (shadow softness is insensitive to
// sub-pixel radius changes) while cutting native filter allocations during motion.
private const val ShadowBlurQuantumPx = 0.5f

private class BlurShadowLayer(initialAlpha: Float) {
    var blurPx: Float = -1f
    var currentAlpha: Float = initialAlpha
    val paint: Paint = Paint().apply {
        isAntiAlias = true
        color = Color.Black.copy(alpha = initialAlpha)
    }

    fun prepare(targetBlurPx: Float, targetAlpha: Float = currentAlpha) {
        val quantizedBlurPx =
            (targetBlurPx / ShadowBlurQuantumPx).fastRoundToInt() * ShadowBlurQuantumPx
        if (abs(quantizedBlurPx - blurPx) > 1e-4f) {
            blurPx = quantizedBlurPx
            paint.asFrameworkPaint().maskFilter =
                BlurMaskFilter(quantizedBlurPx, BlurMaskFilter.Blur.NORMAL)
        }
        if (abs(targetAlpha - currentAlpha) > 0.0005f) {
            currentAlpha = targetAlpha
            paint.color = Color.Black.copy(alpha = targetAlpha.coerceIn(0f, 1f))
        }
    }
}

/**
 * Shared 3-layer physical floating shadow cache for the dock base capsule and action button.
 * Blurred draws stay outside the recorded glass layers and are masked by `ClipOp.Difference`
 * so 0% shadow darkness enters the glass interior.
 */
internal class DockFloatingShadowCache {
    private val ambientHalo = BlurShadowLayer(0.14f)
    private val midCushion = BlurShadowLayer(0.12f)
    private val contactOcclusion = BlurShadowLayer(0.10f)
    private var pathCx: Float = 0f
    private var pathCy: Float = 0f
    private var pathW: Float = -1f
    private var pathH: Float = -1f
    private val bodyPath: Path = Path()

    fun draw(
        scope: DrawScope,
        cx: Float,
        bodyCy: Float,
        w: Float,
        h: Float,
    ) {
        if (w <= 0f || h <= 0f) return
        val halfW = w * 0.5f
        val halfH = h * 0.5f
        val r = min(w, h) * 0.5f
        if (
            abs(cx - pathCx) > 0.01f ||
            abs(bodyCy - pathCy) > 0.01f ||
            abs(w - pathW) > 0.01f ||
            abs(h - pathH) > 0.01f
        ) {
            pathCx = cx
            pathCy = bodyCy
            pathW = w
            pathH = h
            bodyPath.reset()
            bodyPath.addRoundRect(
                RoundRect(
                    left = cx - halfW,
                    top = bodyCy - halfH,
                    right = cx + halfW,
                    bottom = bodyCy + halfH,
                    cornerRadius = CornerRadius(r, r),
                ),
            )
        }
        ambientHalo.prepare((h * 0.195f).coerceAtLeast(1f))
        midCushion.prepare((h * 0.062f).coerceAtLeast(1f))
        contactOcclusion.prepare((h * 0.020f).coerceAtLeast(0.8f))

        scope.clipPath(bodyPath, ClipOp.Difference) {
            val canvas = drawContext.canvas
            val left = cx - halfW
            val right = cx + halfW
            fun drawLayer(cy: Float, paint: Paint) {
                canvas.drawRoundRect(
                    left = left,
                    top = cy - halfH,
                    right = right,
                    bottom = cy + halfH,
                    radiusX = r,
                    radiusY = r,
                    paint = paint,
                )
            }
            drawLayer(bodyCy + h * 0.075f, ambientHalo.paint)
            drawLayer(bodyCy + h * 0.026f, midCushion.paint)
            drawLayer(bodyCy + h * 0.009f, contactOcclusion.paint)
        }
    }
}

private val DockLensShape = Capsule()

/** Caches the per-frame lens glass mix so base/label/shadow draws share one computation. */
private class LensMixCache {
    var frame: DockMotionFrame? = null
    var value: Float = 0f
}

/** Caches the raised G2 [Capsule] outline path for zero-allocation shadow and label cutouts. */
private class DockLensOutlineCache {
    private var left: Float = Float.NaN
    private var top: Float = Float.NaN
    private var width: Float = -1f
    private var height: Float = -1f
    private var density: Float = -1f
    private var layoutDirection: LayoutDirection? = null
    private val path = Path()

    fun pathFor(scope: DrawScope, w: Float, h: Float, offsetX: Float = 0f, offsetY: Float = 0f): Path {
        if (
            abs(offsetX - left) > 0.01f ||
            abs(offsetY - top) > 0.01f ||
            abs(w - width) > 0.01f ||
            abs(h - height) > 0.01f ||
            scope.density != density ||
            scope.layoutDirection != layoutDirection
        ) {
            left = offsetX
            top = offsetY
            width = w
            height = h
            density = scope.density
            layoutDirection = scope.layoutDirection
            path.reset()
            path.addOutline(DockLensShape.createOutline(Size(w, h), scope.layoutDirection, scope))
            if (offsetX != 0f || offsetY != 0f) {
                path.translate(Offset(offsetX, offsetY))
            }
        }
        return path
    }
}

/** Soft downward shadow for the raised capsule, entirely outside its G2 continuous clip. */
internal class DockLensShadowCache {
    private val shadow = BlurShadowLayer(0f)
    private val outlineCache = DockLensOutlineCache()

    fun draw(scope: DrawScope, w: Float, h: Float, baseHeight: Float, mix: Float) {
        if (w <= 0f || h <= 0f) return
        val castPath = outlineCache.pathFor(scope, w, h)
        val offsetY = 0.0699f * baseHeight
        shadow.prepare((0.0860f * baseHeight).coerceAtLeast(1f), 0.083f * mix)
        scope.clipPath(castPath, ClipOp.Difference) {
            // Match the lower cast while excluding the upper exterior arc from the shadow.
            val blurRoom = baseHeight * 0.35f
            clipRect(left = -blurRoom, top = h * 0.5f, right = w + blurRoom, bottom = h + blurRoom) {
                val canvas = drawContext.canvas
                canvas.save()
                canvas.translate(0f, offsetY)
                canvas.drawPath(castPath, shadow.paint)
                canvas.restore()
            }
        }
    }
}

/** Two clean 1:1 recorded layers (base glass & transparent labels, zero external shadow pollution); foreground lens sits outside. */
@Composable
internal fun LiquidBottomTabs(
    selectedTabIndex: () -> Int,
    onTabSelected: (index: Int) -> Unit,
    backdrop: Backdrop?,
    tabsCount: Int,
    hasAction: Boolean,
    geometry: DockGeometry,
    modifier: Modifier = Modifier,
    surfaceColor: Color = dockContainerColor(),
    content: @Composable RowScope.() -> Unit,
) {
    require(tabsCount > 0)
    val density = LocalDensity.current
    val isLtr = LocalLayoutDirection.current == LayoutDirection.Ltr
    val dimensions = remember(density, geometry, tabsCount, hasAction) {
        density.dockMotionDimensions(geometry, tabsCount, hasAction)
    }
    val tabWidth = dimensions.slotWidth
    val inset = with(density) { geometry.listInsetH.toPx() }
    val bodyWidth = with(density) { geometry.bodyWidth.toPx() }
    val baseHeightPx = dimensions.baseHeight
    val reviewStroke = remember(density) { Stroke(width = with(density) { 1.dp.toPx() }) }
    val pillHeightPx = remember(density, geometry) { with(density) { geometry.pillHeight.toPx() } }
    val restPillWidth = remember(tabWidth, geometry) { tabWidth * geometry.restWidthRatio }
    val scope = rememberCoroutineScope()
    val latestIndex by rememberUpdatedState(selectedTabIndex())
    val latestSelected by rememberUpdatedState(onTabSelected)
    val (animation, notifySelectionObserved) = remember(scope, tabsCount, dimensions, isLtr) {
        createDockDragAnimation(
            scope = scope,
            tabsCount = tabsCount,
            dimensions = dimensions,
            selectedTabIndex = { latestIndex },
            onTabSelected = { latestSelected(it) },
            insetPx = inset,
            bodyWidthPx = bodyWidth,
            isLtr = isLtr,
        )
    }
    DisposableEffect(animation) {
        onDispose { animation.dispose() }
    }
    // A host can decline onSelect without changing selectedIndex. Reconcile after the
    // release has been composed, so a synchronous acceptance keeps its original trajectory.
    LaunchedEffect(latestIndex, animation, animation.releaseSequence) {
        notifySelectionObserved(latestIndex)
    }

    val direction = if (isLtr) 1f else -1f
    fun sx() = 1f + geometry.baseExpansionX * animation.frame.base.position
    fun sy() = 1f + geometry.baseExpansionY * animation.frame.base.position
    fun panelX() = direction * animation.frame.panel.position
    fun unscaledCenterX() = bodyWidth * 0.5f +
        direction * (animation.frame.center.position - dimensions.lastCenter * 0.5f)
    fun centerX() = bodyWidth * 0.5f + (unscaledCenterX() - bodyWidth * 0.5f) * sx() + panelX()
    fun lensWidthPx() = minOf(animation.frame.width.position.fastRoundToInt(), dimensions.maxWidth.toInt()).coerceAtLeast(1)
    fun lensHeightPx() = minOf(animation.frame.height.position.fastRoundToInt(), dimensions.maxHeight.toInt()).coerceAtLeast(1)
    fun lensLeftPx() = (centerX() - lensWidthPx() * 0.5f).fastRoundToInt()
    val mixCache = remember(animation, geometry, bodyWidth, baseHeightPx, dimensions, isLtr) {
        LensMixCache()
    }
    fun mix(): Float {
        val frame = animation.frame
        if (frame === mixCache.frame) return mixCache.value
        val value = if (frame.isSettled) {
            0f
        } else {
            // For two coaxial stadiums, the radius and the outermost cap bound containment.
            // Leave one pixel for the rounding of the lens frame and base.
            val dx = abs(centerX() - bodyWidth / 2f - panelX())
            val overhang = maxOf((lensHeightPx() - baseHeightPx * sy()) * 0.5f,
                dx + (lensWidthPx() - bodyWidth * sx()) * 0.5f)
            val resized = abs(lensWidthPx() - dimensions.restWidth.fastRoundToInt()) > 1 ||
                abs(lensHeightPx() - dimensions.restHeight.fastRoundToInt()) > 1
            if (frame.glassMix <= 0f && overhang <= -1f && !resized) {
                0f
            } else {
                maxOf(frame.glassMix, (overhang / (0.18f * baseHeightPx)).coerceIn(0f, 1f) * 0.35f,
                    if (overhang > -1f || resized) 0.002f else 0f)
            }
        }
        mixCache.frame = frame
        mixCache.value = value
        return value
    }
    val lensVisible by remember(animation, geometry, backdrop, isLtr) {
        derivedStateOf { backdrop != null && Build.VERSION.SDK_INT >= 33 && mix() > 0.001f }
    }
    val supportsLiveLens = backdrop != null && Build.VERSION.SDK_INT >= 33
    val baseReplay = remember { BackdropReplay() }
    val labelReplay = remember { BackdropReplay() }
    val baseOnDraw = remember(baseReplay) { replayOnDraw(baseReplay) }
    val labelOnDraw = remember(labelReplay) { replayOnDraw(labelReplay) }
    val recordedBase = if (supportsLiveLens) rememberLayerBackdrop(onDraw = baseOnDraw) else null
    val recordedLabels = if (supportsLiveLens) rememberLayerBackdrop(onDraw = labelOnDraw) else null
    val lensBackdrop = if (backdrop != null && recordedBase != null) {
        rememberCombinedBackdrop(backdrop, recordedBase)
    } else null
    // Snapshot mount ownership in composition so dockBaseGlass flips showRestPill in the exact
    // same frame that the foreground lens Box enters or leaves the tree (no 1-frame gap/double tint).
    val lensMounted = lensVisible && recordedBase != null && lensBackdrop != null && recordedLabels != null
    val baseRim = remember { dockRimHighlight() }
    val shadowCache = remember { DockFloatingShadowCache() }
    val lensShadowCache = remember { DockLensShadowCache() }
    val labelCutoutCache = remember { DockLensOutlineCache() }

    // Modifier factories are remembered: tab switches and release-sequence changes recompose the
    // dock without allocating new layout/offset modifier elements or re-applying their lambdas.
    val lensFrameModifier = remember(animation, density, dimensions, geometry, bodyWidth, tabWidth, isLtr) {
        Modifier
            .absoluteOffset { IntOffset(lensLeftPx(), 0) }
            .layout { measurable, _ ->
                val width = lensWidthPx()
                val height = lensHeightPx()
                val child = measurable.measure(Constraints.fixed(width, height))
                layout(width, height) { child.place(0, 0) }
            }
    }
    // Match (bodyW, bodyH) parity with symmetric integer padding so Layer 1/2 never pick up
    // a (+1, +1) px shift from requiredSize truncation + Alignment.Center rounding when (rec - body) is odd.
    val recordingCanvasModifier = remember(density, geometry, dimensions, bodyWidth) {
        Modifier.layout { measurable, constraints ->
            val bodyW = constraints.maxWidth.takeIf { it != Constraints.Infinity }
                ?: geometry.bodyWidth.roundToPx()
            val bodyH = constraints.maxHeight.takeIf { it != Constraints.Infinity }
                ?: geometry.height.roundToPx()
            val padX = ceil(bodyWidth * 0.08f + dimensions.maxPanelShift).toInt().coerceAtLeast(0)
            val padY = ceil(geometry.opticalInset.toPx()).toInt().coerceAtLeast(0)
            val child = measurable.measure(Constraints.fixed(bodyW + padX * 2, bodyH + padY * 2))
            layout(bodyW, bodyH) { child.place(-padX, -padY) }
        }
    }

    // 第 292 轮：复用的绘制 Modifier 工厂。依赖（动画、几何、缓存、玻璃开关）稳定时，
    // 标签页切换/父级重组不再重新分配 drawBehind/drawBackdrop/drawWithContent 元素与 lambda。
    val panelLayerModifier = remember(animation, geometry, isLtr) {
        Modifier.graphicsLayer {
            translationX = panelX()
            scaleX = sx()
            scaleY = sy()
        }
    }
    val baseShadowModifier = remember(
        animation, geometry, bodyWidth, baseHeightPx, dimensions, isLtr,
        shadowCache, lensMounted, recordedBase, baseReplay,
    ) {
        Modifier
            .drawBehind {
                shadowCache.draw(
                    scope = this,
                    cx = size.width * 0.5f + panelX(),
                    bodyCy = size.height * 0.5f,
                    w = bodyWidth * sx(),
                    h = baseHeightPx * sy(),
                )
            }
            .then(if (lensMounted) Modifier.layerBackdrop(recordedBase) else Modifier)
            .then(if (lensMounted) Modifier.backdropReplay(baseReplay) else Modifier)
    }
    val baseGlassModifier = remember(
        backdrop, lensMounted, surfaceColor, baseRim, animation, geometry, bodyWidth,
        baseHeightPx, dimensions, isLtr, restPillWidth, pillHeightPx, reviewStroke, panelLayerModifier,
    ) {
        Modifier
            .selectableGroup()
            .then(panelLayerModifier)
            .then(if (backdrop != null) {
                Modifier.drawBackdrop(
                    backdrop = backdrop, shape = { DockLensShape },
                    effects = {
                        val p = animation.frame.base.position.coerceAtLeast(0f)
                        dockBaseGlass(
                            pressProgress = p,
                            glassMix = mix(),
                            bubbleCenterX = unscaledCenterX() - bodyWidth * 0.5f,
                            pillCenter = Offset(unscaledCenterX() - size.width / 2f, 0f),
                            pillHalfSize = Offset(restPillWidth / 2f, pillHeightPx / 2f),
                            drawSelectionPill = !lensMounted,
                        )
                    },
                    highlight = { baseRim },
                    shadow = null,
                    innerShadow = null,
                    onDrawSurface = {
                        drawDockFallbackSurface(surfaceColor)
                    },
                )
            } else {
                Modifier.background(surfaceColor, DockLensShape)
            })
            .drawWithContent {
                // API 33+ renders the per-pixel luminance-adaptive resting dark capsule inside dockBaseGlass;
                // below 33 or without a backdrop there is no runtime-shader foreground lens, so keep the dark
                // selection pill visible and highlighted throughout press & cross-tab drag instead of vanishing.
                if (Build.VERSION.SDK_INT < 33 || backdrop == null) {
                    val press = animation.frame.base.position.coerceIn(0f, 1f)
                    val width = restPillWidth * lerp(1f, 1.06f, press)
                    val height = pillHeightPx
                    val localCenterX = unscaledCenterX()
                    val topLeft = Offset(localCenterX - width / 2f, (size.height - height) / 2f)
                    val pillSize = Size(width, height)
                    val corner = CornerRadius(height / 2f)
                    drawRoundRect(
                        Color.Black.copy(alpha = lerp(0.28f, 0.36f, press)),
                        topLeft = topLeft,
                        size = pillSize,
                        cornerRadius = corner,
                    )
                    if (press > 0.01f) {
                        drawRoundRect(
                            Color.White.copy(alpha = 0.22f * press),
                            topLeft = topLeft,
                            size = pillSize,
                            cornerRadius = corner,
                            style = reviewStroke,
                        )
                    }
                }
                drawContent()
            }
    }
    val lensShadowModifier = remember(lensFrameModifier, lensShadowCache, baseHeightPx) {
        lensFrameModifier.drawBehind {
            lensShadowCache.draw(this, size.width, size.height, baseHeightPx, mix())
        }
    }
    val labelsSurfaceModifier = remember(
        lensMounted, labelCutoutCache, recordedLabels, labelReplay, bodyWidth, baseHeightPx,
        animation, geometry, dimensions, isLtr,
    ) {
        (if (lensMounted) Modifier.drawWithContent {
            // Clip only the displayed labels. LayerBackdrop records drawContent
            // into its own canvas, where this outer clip does not apply.
            val w = lensWidthPx().toFloat()
            val h = lensHeightPx().toFloat()
            val left = (size.width - bodyWidth.fastRoundToInt()) * 0.5f + lensLeftPx()
            val bodyH = baseHeightPx.fastRoundToInt()
            val top = ((size.height - bodyH) * 0.5f) + ((bodyH - h) * 0.5f).fastRoundToInt()
            val path = labelCutoutCache.pathFor(this, w, h, left, top)
            clipPath(path, ClipOp.Difference) { this@drawWithContent.drawContent() }
        } else Modifier)
            .then(if (lensMounted) Modifier.layerBackdrop(recordedLabels) else Modifier)
            .then(if (lensMounted) Modifier.backdropReplay(labelReplay) else Modifier)
    }

    // This envelope reserves optical overhang; zIndex(1f) keeps the lifted lens above the
    // sibling action button's ground shadow in LiquidDock's Row.
    Box(modifier.zIndex(1f).height(geometry.layoutHeight), contentAlignment = Alignment.Center) {
        Box(
            Modifier.height(geometry.height).fillMaxWidth()
                .testTag("dock-tabs")
                .semantics {
                    this[DockSelectedIndex] = latestIndex
                    this[DockLensPressProgress] = animation.frame.base.position
                    this[DockLensClarity] = mix()
                    this[DockLensPosition] = animation.value
                    this[DockDragVelocity] = animation.frame.center.velocity / tabWidth
                    this[DockLensWidthScale] = animation.frame.width.position / dimensions.restWidth
                    this[DockLensHeightScale] = animation.frame.height.position / dimensions.restHeight
                }
                .then(animation.modifier),
            contentAlignment = if (isLtr) Alignment.CenterStart else Alignment.CenterEnd,
        ) {
            // Outer unscaled 1:1 recording wrappers (no scaleX/scaleY!) so LayerBackdrop.drawBackdrop
            // replays recordedBase and recordedLabels at exact 1:1 screen scale without right/bottom drift,
            // while keeping the multi-layer shadow strictly BEFORE .layerBackdrop(recordedBase) (0.0% shadow pollution).
            // Layer 1: Base frosted glass capsule ONLY (no tab glyphs/badges) so the foreground lens
            // refracts page backdrop + dock base with unbroken 360-deg concentric meniscus and zero endcap adhesion.
            Box(
                recordingCanvasModifier,
                contentAlignment = Alignment.Center,
            ) {
                Box(
                    Modifier.matchParentSize().then(baseShadowModifier),
                    contentAlignment = Alignment.Center,
                ) {
                    Box(
                        Modifier.width(geometry.bodyWidth).height(geometry.height)
                            .then(baseGlassModifier),
                    )
                }
            }
            // Lifted droplet cast shadow sits strictly between Layer 1 (recordedBase) and Layer 2 (recordedLabels)
            // so 0% shadow leaks into recordedBase refraction and 0% darkens neighboring white tab glyphs.
            if (lensMounted) {
                Box(lensShadowModifier)
            }
            // Layer 2: Transparent tab labels & badges ONLY at 1:1 scale so the foreground droplet lens
            // refracts and disperses swept glyphs/badges independently over the refracted base bar.
            Box(
                recordingCanvasModifier,
                contentAlignment = Alignment.Center,
            ) {
                Box(
                    Modifier.matchParentSize().then(labelsSurfaceModifier),
                    contentAlignment = Alignment.Center,
                ) {
                    Row(
                        Modifier.width(geometry.bodyWidth).height(geometry.height)
                            .selectableGroup()
                            .then(panelLayerModifier)
                            .padding(horizontal = geometry.listInsetH, vertical = geometry.pillInsetY),
                        verticalAlignment = Alignment.CenterVertically,
                        content = content,
                    )
                }
            }
            // Opaque backdrop replaces the raw glyphs inside the clip. Only the second pass
            // puts glyphs back inside the lens, including during the spring handoff.
            // 第 294 轮：前景透镜的两个 drawPlainBackdrop 也改为 remembered Modifier，挂载/重组时
            // 不再重建 effects/shape lambda，effects 内的透镜参数仍每帧从 animation.frame 计算。
            val lensBd = lensBackdrop
            val labelBd = recordedLabels
            if (lensMounted && lensBd != null && labelBd != null) {
                val lensBackdropModifier = remember(
                    lensBd, baseHeightPx, bodyWidth, animation, geometry, dimensions, isLtr,
                ) {
                    Modifier.drawPlainBackdrop(
                        backdrop = lensBd,
                        shape = { DockLensShape },
                        effects = {
                            val baseCenter = Offset(
                                bodyWidth * 0.5f + panelX() - (lensLeftPx() + lensWidthPx() * 0.5f), 0f)
                            val baseHalf = Offset(bodyWidth * sx() * 0.5f, baseHeightPx * sy() * 0.5f)
                            dockLens(mix(), baseHeightPx, baseCenter, baseHalf)
                        },
                    )
                }
                val labelBackdropModifier = remember(
                    labelBd, baseHeightPx, bodyWidth, tabWidth, tabsCount,
                    animation, geometry, dimensions, isLtr, direction,
                ) {
                    Modifier.drawPlainBackdrop(
                        backdrop = labelBd,
                        shape = { DockLensShape },
                        effects = {
                            val step = direction * tabWidth * sx()
                            val slotOrigin = bodyWidth * 0.5f + panelX() -
                                (lensLeftPx() + lensWidthPx() * 0.5f) - step * (tabsCount - 1) * 0.5f
                            dockLabelLens(mix(), baseHeightPx, slotOrigin, step, tabsCount)
                        },
                    )
                }
                Box(lensFrameModifier) {
                    Box(Modifier.matchParentSize().then(lensBackdropModifier))
                    Box(Modifier.matchParentSize().then(labelBackdropModifier))
                }
            }
        }
    }
}

internal const val DockHoldDwellNanos = 95_000_000L

internal fun createDockDragAnimation(
    scope: CoroutineScope,
    tabsCount: Int,
    dimensions: DockMotionDimensions,
    selectedTabIndex: () -> Int,
    onTabSelected: (Int) -> Unit,
    insetPx: Float,
    bodyWidthPx: Float,
    isLtr: Boolean = true,
): Pair<DampedDragAnimation, (Int) -> Unit> {
    var acceptedIndex = selectedTabIndex()
    var inFlightDispatchedIndex = -1
    var externalOverride = false
    var pressedSlot = 0
    var dwellJob: Job? = null
    var dwellCandidate = -1
    lateinit var animation: DampedDragAnimation

    fun cancelDwell() {
        dwellJob?.cancel()
        dwellJob = null
        dwellCandidate = -1
    }

    fun observeSelection(currentSelected: Int): Boolean {
        if (!externalOverride) {
            if (inFlightDispatchedIndex != -1 && currentSelected == inFlightDispatchedIndex) {
                acceptedIndex = inFlightDispatchedIndex
                inFlightDispatchedIndex = -1
            } else if (currentSelected != acceptedIndex && currentSelected != inFlightDispatchedIndex) {
                externalOverride = true
                cancelDwell()
            }
        }
        return externalOverride
    }

    fun effectiveSelectedIndex(): Int =
        if (inFlightDispatchedIndex != -1) inFlightDispatchedIndex else acceptedIndex

    fun dispatchSelectionFromGesture(index: Int) {
        val currentSelected = selectedTabIndex()
        if (observeSelection(currentSelected)) return
        if (index == effectiveSelectedIndex()) return
        acceptedIndex = currentSelected
        inFlightDispatchedIndex = index
        onTabSelected(index)
        if (selectedTabIndex() == index) {
            acceptedIndex = index
            inFlightDispatchedIndex = -1
        }
    }

    fun updateDwellForTarget(anim: DampedDragAnimation) {
        if (!anim.isPressed) {
            cancelDwell()
            return
        }
        if (observeSelection(selectedTabIndex())) {
            cancelDwell()
            return
        }
        val candidate = dockTargetIndex(anim.targetValue, tabsCount)
        if (candidate == effectiveSelectedIndex()) {
            cancelDwell()
            return
        }
        if (dwellJob?.isActive == true && dwellCandidate == candidate) {
            return
        }
        cancelDwell()
        dwellCandidate = candidate
        dwellJob = scope.launch {
            val startNanos = withFrameNanos { it }
            var nowNanos = startNanos
            while (nowNanos - startNanos < DockHoldDwellNanos) {
                nowNanos = withFrameNanos { it }
            }
            if (!anim.isPressed) return@launch
            if (observeSelection(selectedTabIndex())) return@launch
            val settledCandidate = dockTargetIndex(anim.targetValue, tabsCount)
            if (settledCandidate == candidate && settledCandidate != effectiveSelectedIndex()) {
                dispatchSelectionFromGesture(settledCandidate)
            }
        }
    }

    fun fingerSlot(x: Float): Float {
        val logicalX = if (isLtr) x else bodyWidthPx - x
        return (logicalX - insetPx) / dimensions.slotWidth - 0.5f
    }

    animation = DampedDragAnimation(
        animationScope = scope,
        dimensions = dimensions,
        initialSlot = selectedTabIndex().toFloat(),
        onDispose = { cancelDwell() },
        onDragStarted = { position ->
            val currentSelected = selectedTabIndex()
            acceptedIndex = currentSelected
            inFlightDispatchedIndex = -1
            externalOverride = false
            cancelDwell()
            pressedSlot = dockTargetIndex(fingerSlot(position.x), tabsCount)
            lift(currentSelected.toFloat())
        },
        onDragStopped = {
            cancelDwell()
            val overridden = observeSelection(selectedTabIndex())
            val index = when {
                overridden -> selectedTabIndex()
                isDragging -> dockTargetIndex(targetValue, tabsCount)
                else -> pressedSlot
            }
            if (!overridden && !isDragging && index != effectiveSelectedIndex()) animateToValue(index.toFloat())
            else release(index.toFloat())
            if (!overridden) dispatchSelectionFromGesture(index)
        },
        onDragCancelled = {
            cancelDwell()
            release(selectedTabIndex().toFloat())
        },
        onDrag = { position ->
            if (!observeSelection(selectedTabIndex())) {
                val finger = fingerSlot(position.x)
                drag(finger.coerceIn(0f, (tabsCount - 1).toFloat()), finger)
                updateDwellForTarget(this)
            }
        },
    )

    val onSelectionObserved: (Int) -> Unit = { currentSelected ->
        if (animation.isPressed) {
            if (observeSelection(currentSelected) && animation.targetValue != currentSelected.toFloat()) {
                if (!animation.isDragging && pressedSlot == currentSelected) animation.lift(currentSelected.toFloat())
                else animation.animateToValue(currentSelected.toFloat())
            }
        } else {
            val rejected = inFlightDispatchedIndex != -1 && currentSelected == acceptedIndex &&
                currentSelected != inFlightDispatchedIndex
            acceptedIndex = currentSelected
            inFlightDispatchedIndex = -1
            externalOverride = false
            if (animation.targetValue != currentSelected.toFloat()) {
                if (rejected) animation.release(currentSelected.toFloat())
                else animation.animateToValue(currentSelected.toFloat())
            }
        }
    }
    return animation to onSelectionObserved
}

internal fun dockTargetIndex(value: Float, tabsCount: Int): Int =
    value.fastRoundToInt().coerceIn(0, tabsCount - 1)
