package io.github.allenyelgerhash.liquiddock.internal

import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.drawscope.ContentDrawScope
import androidx.compose.ui.graphics.layer.GraphicsLayer
import androidx.compose.ui.graphics.layer.drawLayer
import androidx.compose.ui.node.DrawModifierNode
import androidx.compose.ui.node.ModifierNodeElement
import androidx.compose.ui.node.requireGraphicsContext

/**
 * Shared flag between a Kyant Backdrop source modifier and its onDraw replay pass.
 *
 * LayerBackdropNode draws its content once to the screen and then once more while recording
 * the backdrop layer. Wrapping the inner content in a recorded GraphicsLayer lets the second
 * pass replay that layer instead of executing the content again (e.g. the base glass render
 * effect while the foreground lens is mounted).
 */
internal class BackdropReplay {
    var replay: Boolean = false
}

internal fun replayOnDraw(replay: BackdropReplay): ContentDrawScope.() -> Unit = {
    replay.replay = true
    try {
        drawContent()
    } finally {
        replay.replay = false
    }
}

private data class BackdropReplayElement(
    val replay: BackdropReplay,
) : ModifierNodeElement<BackdropReplayNode>() {
    override fun create() = BackdropReplayNode(replay)

    override fun update(node: BackdropReplayNode) {
        node.replay = replay
    }
}

internal fun Modifier.backdropReplay(replay: BackdropReplay): Modifier =
    this then BackdropReplayElement(replay)

private class BackdropReplayNode(
    var replay: BackdropReplay,
) : Modifier.Node(), DrawModifierNode {
    private var layer: GraphicsLayer? = null

    override fun onAttach() {
        layer = requireGraphicsContext().createGraphicsLayer()
    }

    override fun onDetach() {
        layer?.let { requireGraphicsContext().releaseGraphicsLayer(it) }
        layer = null
    }

    override fun ContentDrawScope.draw() {
        val l = layer ?: return drawContent()
        if (!replay.replay) l.record { this@draw.drawContent() }
        drawLayer(l)
    }
}
