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

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Modifier
import androidx.compose.ui.MotionDurationScale
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.input.pointer.pointerInput
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.hypot
import kotlin.math.ln
import kotlin.math.sin
import kotlin.math.sqrt

internal data class SpringState(val position: Float, val velocity: Float = 0f)

internal fun stepSpringExact(
    q: Float, v: Float, target: Float, w0: Float, zeta: Float, dt: Float,
): SpringState {
    val time = dt.coerceIn(1e-5f, 0.05f).toDouble()
    val w = w0.toDouble()
    val damping = zeta.toDouble()
    val x = q.toDouble() - target
    val velocity = v.toDouble()
    val decay = damping * w
    val nextX: Double
    val nextV: Double
    when {
        abs(damping - 1.0) <= 1e-6 -> {
            val e = exp(-w * time)
            val c = velocity + w * x
            nextX = e * (x + c * time)
            nextV = e * (velocity - w * c * time)
        }
        damping < 1.0 -> {
            val wd = w * sqrt(1.0 - damping * damping)
            val e = exp(-decay * time)
            val cs = cos(wd * time)
            val sn = sin(wd * time)
            val b = (velocity + decay * x) / wd
            nextX = e * (x * cs + b * sn)
            nextV = e * (velocity * cs - (x * wd + b * decay) * sn)
        }
        else -> {
            val r = w * sqrt(damping * damping - 1.0)
            val s1 = -decay + r
            val s2 = -decay - r
            val c1 = (velocity - s2 * x) / (s1 - s2)
            val c2 = x - c1
            val e1 = exp(s1 * time)
            val e2 = exp(s2 * time)
            nextX = c1 * e1 + c2 * e2
            nextV = c1 * s1 * e1 + c2 * s2 * e2
        }
    }
    return SpringState((target + nextX).toFloat(), nextV.toFloat())
}

private const val ReleaseCenterOmega = 11.31f
private const val GlassLiftOmega = 22.0f
private const val GlassReleaseOmega = 26.0f
private const val ReleaseHoldEndSlot = 0.06f
private const val ReleaseHoldStartSlot = 0.36f

private fun SpringState.step(target: Float, w0: Float, zeta: Float, dt: Float) =
    stepSpringExact(position, velocity, target, w0, zeta, dt)

private fun SpringState.near(target: Float, tolerance: Float) =
    abs(position - target) <= tolerance && abs(velocity) <= 4f * tolerance

private fun releaseEnergyRadius(state: SpringState, target: Float): Float =
    hypot(state.position - target, state.velocity / ReleaseCenterOmega)

private fun releaseTravelHold(distance: Float, slotWidth: Float): Float {
    if (slotWidth <= 0f) return 0f
    val t = ((distance / slotWidth - ReleaseHoldEndSlot) /
        (ReleaseHoldStartSlot - ReleaseHoldEndSlot)).coerceIn(0f, 1f)
    return t * t * (3f - 2f * t)
}

internal data class DockMotionFrame(
    val center: SpringState,
    val width: SpringState,
    val height: SpringState,
    val base: SpringState = SpringState(0f),
    val panel: SpringState = SpringState(0f),
    val glass: SpringState = SpringState(0f),
    val isSettled: Boolean = false,
) {
    val glassMix: Float get() = glass.position.coerceIn(0f, 1f)
}

private enum class DockMotionPhase { Idle, Lift, Drag, Release, Tap }

internal class DockMotion(private val dimensions: DockMotionDimensions, initialSlot: Float) {
    var frame = rest(initialSlot)
        private set
    var targetSlot = initialSlot
        private set
    private val idle: Boolean get() = phase == DockMotionPhase.Idle
    var needsFrame = false
        private set
    private var phase = DockMotionPhase.Idle
    private var finger = initialSlot * dimensions.slotWidth
    private var fingerTrack = frame.center
    private var area = SpringState(dimensions.restArea)
    private var strain = SpringState(0f)
    private var quietFrames = 0
    private var leadingEdge = SpringState(0f)
    private var tapDirection = 1f
    private var tapTime = 0f

    private fun rest(slot: Float) = DockMotionFrame(
        SpringState(slot * dimensions.slotWidth),
        SpringState(dimensions.restWidth),
        SpringState(dimensions.restHeight),
        isSettled = true,
    )

    fun lift(slot: Float) {
        targetSlot = slot
        phase = DockMotionPhase.Lift
        needsFrame = true
    }

    fun release(slot: Float) {
        targetSlot = slot
        phase = DockMotionPhase.Release
        needsFrame = true
    }

    fun drag(slot: Float, fingerSlot: Float) {
        targetSlot = slot
        finger = fingerSlot * dimensions.slotWidth
        needsFrame = true
        if (phase == DockMotionPhase.Drag) return
        fingerTrack = frame.center
        area = capsuleAreaState(frame.width, frame.height)
        val w = frame.width
        val h = frame.height
        strain = SpringState(
            (0.5 * ln(w.position / (h.position * dimensions.holdRatio).toDouble())).toFloat(),
            0.5f * (w.velocity / w.position - h.velocity / h.position),
        )
        phase = DockMotionPhase.Drag
        needsFrame = true
    }

    fun tap(slot: Float) {
        targetSlot = slot
        val delta = slot * dimensions.slotWidth - frame.center.position
        tapDirection = if (delta < 0f) -1f else 1f
        val halfDirection = 0.5f * tapDirection
        leadingEdge = SpringState(
            frame.center.position + halfDirection * frame.width.position,
            frame.center.velocity + halfDirection * frame.width.velocity,
        )
        area = capsuleAreaState(frame.width, frame.height)
        tapTime = 0f
        phase = DockMotionPhase.Tap
        needsFrame = true
    }

    private fun wallOffset() = dimensions.rubberBand(finger - finger.coerceIn(0f, dimensions.lastCenter))

    fun snapToTarget(): DockMotionFrame {
        val d = dimensions
        if (phase == DockMotionPhase.Drag || phase == DockMotionPhase.Lift) {
            val dragging = phase == DockMotionPhase.Drag
            val wall = if (dragging) wallOffset() else 0f
            val center = SpringState(targetSlot * d.slotWidth + wall)
            val panel = d.boundPanel(SpringState(0.25f * wall))
            fingerTrack = center
            area = SpringState(d.holdArea)
            strain = SpringState(wallStrain(wall))
            val (w, h) = if (dragging) d.dragShape(area, strain)
                else SpringState(d.holdWidth) to SpringState(d.holdHeight)
            val width = d.boundWidth(w)
            frame = DockMotionFrame(d.boundCenter(center, width.position, 1f, panel.position),
                width, d.boundHeight(h, width.position), SpringState(1f), panel, SpringState(1f))
        } else {
            frame = rest(targetSlot)
            phase = DockMotionPhase.Idle
        }
        needsFrame = false
        quietFrames = 0
        return frame
    }

    private fun wallStrain(wall: Float) =
        -0.06f * (abs(wall) / (0.25f * dimensions.baseHeight)).coerceAtMost(1f)

    fun step(elapsed: Float): DockMotionFrame {
        if (idle) return frame
        val dt = elapsed.coerceIn(1e-5f, 0.05f)
        val d = dimensions
        val target = targetSlot * d.slotWidth
        var (center, width, height, base, panel, glass) = frame
        val lifting = phase == DockMotionPhase.Lift || phase == DockMotionPhase.Drag
        var panelTarget = 0f
        var baseTarget = if (lifting) 1f else 0f
        var shapeQuiet = true
        when (phase) {
            DockMotionPhase.Drag -> {
                val wall = wallOffset()
                val fingerTarget = finger.coerceIn(0f, d.lastCenter) + wall
                fingerTrack = fingerTrack.step(fingerTarget, 45f, 1f, dt)
                center = fingerTrack
                panelTarget = (0.25f * wall).coerceIn(-d.maxPanelShift, d.maxPanelShift)
                val speed = abs(fingerTrack.velocity).takeIf { it >= 0.18f * d.baseHeight } ?: 0f
                val drive = 0.00986f * speed / d.baseHeight + wallStrain(wall)
                area = area.step(d.holdArea, 25f, 1f, dt)
                strain = strain.step(drive, 12.24f, 0.22f, dt)
                // Width and height can be stationary at a hard stop while strain still rings.
                shapeQuiet = fingerTrack.near(fingerTarget, 0.0001f * d.baseHeight) &&
                    area.near(d.holdArea, 0.0001f * d.holdArea) && strain.near(drive, 0.0001f)
                val shape = d.dragShape(area, strain)
                width = shape.first
                height = shape.second
                glass = glass.step(1f, GlassLiftOmega, 1f, dt)
            }
            DockMotionPhase.Tap -> {
                val prevCenterX = center.position
                val halfDirection = 0.5f * tapDirection
                leadingEdge = leadingEdge.step(target + halfDirection * d.restWidth, 17.10f, 0.739f, dt)
                width = stepPulse(width, d.tapWidth, d.restWidth, 0.1524f, 21.40f, 1.555f, 12.54f, 0.532f, dt)
                area = stepPulse(area, d.holdArea, d.restArea, 0.1327f, 22.55f, 0.954f, 15.31f, 0.860f, dt)
                width = d.boundWidth(width)
                height = d.heightForArea(width, area)
                center = SpringState(leadingEdge.position - halfDirection * width.position, leadingEdge.velocity - halfDirection * width.velocity)
                val glassRise = (0.158f - tapTime).coerceIn(0f, dt)
                val glassFall = dt - glassRise
                if (glassRise > 0f) glass = glass.step(1f, GlassLiftOmega, 1f, glassRise)
                if (glassFall > 0f) {
                    val midFraction = (glassRise + 0.5f * glassFall) / dt
                    val midCenterX = prevCenterX + (center.position - prevCenterX) * midFraction
                    val travelHold = releaseTravelHold(abs(midCenterX - target), d.slotWidth)
                    glass = glass.step(travelHold, GlassReleaseOmega, 1f, glassFall)
                }
                baseTarget = if (glassRise > 0f) 0.65f else 0f
                tapTime += dt
            }
            else -> {
                val prevCenter = center
                center = center.step(target, if (lifting) 45f else ReleaseCenterOmega, if (lifting) 1f else 0.861f, dt)
                if (lifting) {
                    width = width.step(d.holdWidth, 22.84f, 0.890f, dt)
                    height = height.step(d.holdHeight, 29.65f, 1.172f, dt)
                    glass = glass.step(1f, GlassLiftOmega, 1f, dt)
                } else {
                    // Use the midpoint energy radius of the release center spring so hold decays
                    // monotonically through brisk target-crossing flicks without dipping and
                    // re-inflating, while shrinking and cross-tinting together near arrival.
                    val midRadius = 0.5f * (releaseEnergyRadius(prevCenter, target) + releaseEnergyRadius(center, target))
                    val travelHold = releaseTravelHold(midRadius, d.slotWidth)
                    width = width.step(d.restWidth + (d.holdWidth - d.restWidth) * travelHold, 25.43f, 0.998f, dt)
                    height = height.step(d.restHeight + (d.holdHeight - d.restHeight) * travelHold, 17.27f, 0.772f, dt)
                    baseTarget = travelHold
                    glass = glass.step(travelHold, GlassReleaseOmega, 1f, dt)
                }
            }
        }
        val baseDamping = if (lifting || (phase == DockMotionPhase.Tap && baseTarget > 0f)) 0.648f else 0.750f
        base = base.step(baseTarget, 20.74f, baseDamping, dt)
        panel = d.boundPanel(panel.step(panelTarget, 20.74f, 0.750f, dt))
        width = d.boundWidth(width)
        height = d.boundHeight(height, width.position)
        center = d.boundCenter(center, width.position, base.position, panel.position)
        val tolerance = 0.0001f * d.baseHeight
        val quiet = lifting && shapeQuiet && glass.near(1f, 0.001f) && base.near(1f, 0.001f) &&
            center.near(frame.center.position, tolerance) &&
            width.near(frame.width.position, tolerance) &&
            height.near(frame.height.position, tolerance) &&
            panel.near(panelTarget, tolerance)
        quietFrames = if (quiet) quietFrames + 1 else 0
        if (quietFrames >= 4) {
            glass = SpringState(1f)
            needsFrame = false
        }
        frame = DockMotionFrame(center, width, height, base, panel, glass)
        if (!lifting && glass.near(0f, 0.001f) &&
            center.near(target, 0.001f * d.baseHeight) &&
            width.near(d.restWidth, 0.001f * d.baseHeight) &&
            height.near(d.restHeight, 0.001f * d.baseHeight) &&
            base.near(0f, 0.001f) && panel.near(0f, 0.001f * d.baseHeight)
        ) {
            frame = rest(targetSlot)
            phase = DockMotionPhase.Idle
            needsFrame = false
        }
        return frame
    }

    private fun stepPulse(
        state: SpringState, peak: Float, rest: Float, turn: Float,
        riseW: Float, riseZ: Float, fallW: Float, fallZ: Float, dt: Float,
    ): SpringState {
        val rise = (turn - tapTime).coerceIn(0f, dt)
        val charged = if (rise > 0f) state.step(peak, riseW, riseZ, rise) else state
        val fall = dt - rise
        return if (fall > 0f) charged.step(rest, fallW, fallZ, fall) else charged
    }
}

internal class DampedDragAnimation(
    private val animationScope: CoroutineScope,
    private val dimensions: DockMotionDimensions,
    initialSlot: Float,
    private val onDispose: () -> Unit,
    private val onDragStarted: DampedDragAnimation.(Offset) -> Unit,
    private val onDragStopped: DampedDragAnimation.() -> Unit,
    private val onDragCancelled: DampedDragAnimation.() -> Unit,
    private val onDrag: DampedDragAnimation.(Offset) -> Unit,
) {
    private val motion = DockMotion(dimensions, initialSlot)
    private var loop: Job? = null
    private var downX = 0f
    private var disposed = false

    var frame by mutableStateOf(motion.frame)
        private set
    var isPressed = false
        private set
    var isDragging = false
        private set
    var releaseSequence by mutableIntStateOf(0)
        private set
    val value: Float get() = frame.center.position / dimensions.slotWidth
    val targetValue: Float get() = motion.targetSlot

    val modifier = Modifier.pointerInput(this) {
        inspectDragGestures(
            consume = true,
            onDragStart = { handleDragStart(it.position) },
            onDragEnd = { handleDragEnd() },
            onDragCancel = { handleDragCancel() },
        ) { change -> handleDrag(change.position) }
    }

    fun handleDragStart(position: Offset) {
        isPressed = true
        isDragging = false
        downX = position.x
        onDragStarted(position)
    }

    fun handleDrag(position: Offset) {
        if (abs(position.x - downX) > 0.043f * dimensions.baseHeight) isDragging = true
        if (isDragging) onDrag(position)
    }

    fun handleDragEnd() {
        isPressed = false
        onDragStopped()
        isDragging = false
        releaseSequence++
    }

    fun handleDragCancel() {
        isPressed = false
        onDragCancelled()
        isDragging = false
    }

    fun lift(slot: Float) {
        motion.lift(slot)
        runFrames()
    }

    fun drag(slot: Float, fingerSlot: Float) {
        motion.drag(slot, fingerSlot)
        runFrames()
    }

    fun release(slot: Float) {
        motion.release(slot)
        runFrames()
    }

    fun animateToValue(slot: Float) {
        motion.tap(slot)
        runFrames()
    }

    fun dispose() {
        disposed = true
        loop?.cancel()
        onDispose()
    }

    private fun runFrames() {
        if (disposed || loop?.isActive == true) return
        loop = animationScope.launch {
            val durationScale = coroutineContext[MotionDurationScale]
            var previous: Long? = null
            while (motion.needsFrame) {
                val now = withFrameNanos { it }
                val scale = durationScale?.scaleFactor ?: 1f
                if (scale == 0f) {
                    frame = motion.snapToTarget()
                } else if (previous != null) {
                    var remaining = ((now - previous) * 1e-9f).coerceAtMost(0.05f) / scale
                    while (motion.needsFrame && remaining > 0.05f) {
                        motion.step(0.05f)
                        remaining -= 0.05f
                    }
                    frame = if (motion.needsFrame) motion.step(remaining) else motion.frame
                }
                previous = now
            }
        }
    }
}
