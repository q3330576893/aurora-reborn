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

import io.github.allenyelgerhash.liquiddock.drawDockFallbackSurface

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.GraphicsLayerScope
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.isSpecified
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import androidx.compose.ui.util.fastCoerceAtMost
import androidx.compose.ui.util.lerp
import com.kyant.backdrop.Backdrop
import com.kyant.backdrop.drawBackdrop
import com.kyant.shapes.Capsule
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.tanh

private val ButtonShape = Capsule()

private data class ButtonTransform(
    val translationX: Float,
    val translationY: Float,
    val scaleX: Float,
    val scaleY: Float,
)

private fun computeButtonTransform(
    size: Size,
    maxDragScalePx: Float,
    pressProgress: Float,
    offset: Offset,
): ButtonTransform {
    val maxDragScale = maxDragScalePx / size.height
    val scale = lerp(1f, 1f + maxDragScale, pressProgress)
    val maxOffset = size.minDimension
    val initialDerivative = 0.05f
    val tx = maxOffset * tanh(initialDerivative * offset.x / maxOffset)
    val ty = maxOffset * tanh(initialDerivative * offset.y / maxOffset)
    val maxDim = size.maxDimension
    val offsetAngle = atan2(offset.y, offset.x)
    val sx = scale +
        maxDragScale * abs(cos(offsetAngle) * tanh(offset.x / maxDim)) *
        (size.width / size.height).fastCoerceAtMost(1f)
    val sy = scale +
        maxDragScale * abs(sin(offsetAngle) * tanh(offset.y / maxDim)) *
        (size.height / size.width).fastCoerceAtMost(1f)
    return ButtonTransform(tx, ty, sx, sy)
}

/**
 * Per-frame shared cache: the graphics layer block and the ground-shadow draw both run
 * per frame while a press/drag animation is active, and the transform depends only on
 * (size, pressProgress, offset). Compute once and share instead of twice per frame.
 * [LiquidButton]'s `4.dp` maxDragScale is constant for the node lifetime, and a density
 * change always arrives with a different pixel size, so it is safe to leave out of the guard.
 */
private class ButtonTransformCache {
    private var hasValue = false
    private var size: Size = Size.Unspecified
    private var pressProgress: Float = 0f
    private var offset: Offset = Offset.Zero
    private var value = ButtonTransform(0f, 0f, 0f, 0f)

    fun transformFor(
        size: Size,
        pressProgress: Float,
        offset: Offset,
        compute: () -> ButtonTransform,
    ): ButtonTransform {
        if (!hasValue || size != this.size || pressProgress != this.pressProgress ||
            offset != this.offset
        ) {
            hasValue = true
            this.size = size
            this.pressProgress = pressProgress
            this.offset = offset
            value = compute()
        }
        return value
    }
}

@Composable
internal fun LiquidButton(
    onClick: () -> Unit,
    backdrop: Backdrop?,
    modifier: Modifier = Modifier,
    surfaceColor: Color = Color.Unspecified,
    content: @Composable RowScope.() -> Unit
) {
    val density = LocalDensity.current
    val maxDragScalePx = with(density) { 4f.dp.toPx() }
    val animationScope = rememberCoroutineScope()
    val rim = remember { dockRimHighlight() }
    val shadowCache = remember { DockFloatingShadowCache() }

    val interactiveHighlight = remember(animationScope) {
        InteractiveHighlight(
            animationScope = animationScope
        )
    }
    val transformCache = remember { ButtonTransformCache() }

    fun buttonTransform(size: Size, maxDragScalePx: Float): ButtonTransform {
        val press = interactiveHighlight.pressProgress
        val offset = interactiveHighlight.offset
        return transformCache.transformFor(size, press, offset) {
            computeButtonTransform(
                size = size,
                maxDragScalePx = maxDragScalePx,
                pressProgress = press,
                offset = offset,
            )
        }
    }

    // Layer block is remembered so dock/ribbon recomposition keeps the same
    // graphicsLayer/drawBackdrop lambda element instead of reallocating it.
    val layerBlock: GraphicsLayerScope.() -> Unit = remember(
        maxDragScalePx, interactiveHighlight, transformCache,
    ) {
        val block: GraphicsLayerScope.() -> Unit = {
            if (size.width > 0f && size.height > 0f) {
                val t = buttonTransform(size, maxDragScalePx)
                translationX = t.translationX
                translationY = t.translationY
                scaleX = t.scaleX
                scaleY = t.scaleY
            }
        }
        block
    }

    // 第 292 轮：地面阴影 + 玻璃/底色绘制链只依赖稳定对象，随组合复用同一 Modifier，
    // 重组时不再重新分配 drawBehind/drawBackdrop 元素与四个绘制 lambda。
    val glassModifier: Modifier = remember(
        backdrop, surfaceColor, rim, shadowCache, layerBlock, interactiveHighlight, maxDragScalePx,
    ) {
        val shadow = Modifier.drawBehind {
            if (size.width <= 0f || size.height <= 0f) return@drawBehind
            val t = buttonTransform(size, maxDragScalePx)
            shadowCache.draw(
                scope = this,
                cx = size.width * 0.5f + t.translationX,
                bodyCy = size.height * 0.5f + t.translationY,
                w = size.width * t.scaleX,
                h = size.height * t.scaleY,
            )
        }
        if (backdrop != null) {
            shadow.then(
                Modifier.drawBackdrop(
                    backdrop = backdrop,
                    shape = { ButtonShape },
                    effects = {
                        dockBaseGlass(pressProgress = interactiveHighlight.pressProgress * 0.6f)
                    },
                    highlight = { rim },
                    shadow = null,
                    innerShadow = null,
                    layerBlock = layerBlock,
                    onDrawSurface = {
                        if (surfaceColor.isSpecified) drawDockFallbackSurface(surfaceColor)
                    }
                )
            )
        } else {
            shadow.graphicsLayer(layerBlock)
                .background(if (surfaceColor.isSpecified) surfaceColor else Color.DarkGray, ButtonShape)
        }
    }

    Row(
        modifier
            .then(glassModifier)
            .clickable(
                interactionSource = null,
                indication = null,
                role = Role.Button,
                onClick = onClick
            )
            .clip(ButtonShape)
            .then(interactiveHighlight.modifier)
            .then(interactiveHighlight.gestureModifier),
        horizontalArrangement = Arrangement.spacedBy(8f.dp, Alignment.CenterHorizontally),
        verticalAlignment = Alignment.CenterVertically,
        content = content
    )
}
