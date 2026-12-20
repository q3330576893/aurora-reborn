package com.adgod.app;

import java.io.File;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;

/** Bounded preview only; callers retain the log writer's lock while reading. */
public final class LogTail {
    private static final int MAX_CHARS = 200000;
    private static final int MAX_BYTES = MAX_CHARS * 4 + 4;

    private LogTail() {}

    public static String read(File file) throws IOException {
        if (file == null) return "";
        try (RandomAccessFile input = new RandomAccessFile(file, "r")) {
            long length = input.length();
            long offset = Math.max(0L, length - MAX_BYTES);
            byte[] bytes = new byte[(int) (length - offset)];
            input.seek(offset);
            input.readFully(bytes);
            int from = 0;
            if (offset > 0L) {
                while (from < bytes.length && (bytes[from] & 0xC0) == 0x80) from++;
            }
            String text = new String(bytes, from, bytes.length - from, StandardCharsets.UTF_8);
            int start = Math.max(0, text.length() - MAX_CHARS);
            if (start < text.length() && Character.isLowSurrogate(text.charAt(start))) start++;
            return text.substring(start);
        }
    }
}
