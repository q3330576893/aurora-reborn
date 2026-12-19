package com.adgod.app

import android.util.Base64
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.CharsetDecoder
import java.nio.charset.CodingErrorAction
import java.util.concurrent.atomic.AtomicLong

// 同一路径可能出现多次。每次扫描独立持有结果和勾选，行标识不随滚动或勾选改变。
internal class ScanItem(val bytes: Long, val path: String) {
    val rowId = nextRowId.incrementAndGet()

    private companion object {
        val nextRowId = AtomicLong()
    }
}

internal class ScanSelection(val id: String, val label: String) {
    var items by mutableStateOf<List<ScanItem>>(emptyList())
    val checked = mutableStateMapOf<Long, ScanItem>()
}

private fun isProtocolBase64(encoded: String): Boolean {
    if (encoded.isEmpty()) return false
    var pad = 0
    for (i in 0 until encoded.length) {
        val c = encoded[i]
        if ((c in 'A'..'Z') || (c in 'a'..'z') || (c in '0'..'9') || c == '+' || c == '/') {
            if (pad > 0) return false
        } else if (c == '=') {
            pad++
            if (pad > 2) return false
        } else {
            return false
        }
    }
    return pad < encoded.length
}
private val protocolUtf8Decoder = object : ThreadLocal<CharsetDecoder>() {
    override fun initialValue(): CharsetDecoder = Charsets.UTF_8.newDecoder()
        .onMalformedInput(CodingErrorAction.REPORT)
        .onUnmappableCharacter(CodingErrorAction.REPORT)
}

/** Decode the versioned root-shell path field without accepting malformed or lossy UTF-8. */
internal fun decodeProtocolPath(encoded: String): String? {
    if (encoded.isEmpty() || !isProtocolBase64(encoded)) return null
    val bytes = try {
        Base64.decode(encoded, Base64.NO_WRAP)
    } catch (_: IllegalArgumentException) {
        return null
    }
    // Reject alternate spellings so every path has one protocol representation.
    if (Base64.encodeToString(bytes, Base64.NO_WRAP) != encoded) return null
    val decoder = protocolUtf8Decoder.get()
    decoder.reset()
    val path = try {
        decoder.decode(ByteBuffer.wrap(bytes)).toString()
    } catch (_: CharacterCodingException) {
        return null
    }
    if (!path.startsWith('/') || '\u0000' in path) return null
    return path
}

internal fun displayCandidatePath(path: String): String = buildString(path.length) {
    for (ch in path) when {
        ch == '\n' -> append("\\n")
        ch == '\r' -> append("\\r")
        ch == '\t' -> append("\\t")
        Character.isISOControl(ch) -> append("\\u").append(ch.code.toString(16).padStart(4, '0'))
        else -> append(ch)
    }
}
