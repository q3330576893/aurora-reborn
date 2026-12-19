package com.adgod.app

import java.io.File

internal data class DirectoryEntry(val name: String, val type: Char, val bytes: Long) {
    val isDirectory get() = type == 'd'
}

internal data class DirectoryListing(
    val directory: File,
    val entries: List<DirectoryEntry> = emptyList(),
    val focus: String? = null,
    val notice: String? = null,
    val failed: Boolean = false,
)

/** 只读。调用方在 IO 线程执行，不走清理任务、日志或统计。 */
internal object RootDirectory {
    fun read(target: File): DirectoryListing {
        val script = $$"""
            target=$${RootShell.quote(target.path)}
            if [ -d "$target" ]; then
                cd "$target" || exit 3
                printf 'D\n'
            else
                cd $${RootShell.quote(target.parent ?: "/")} || exit 3
                printf 'F\n'
            fi
            find . -mindepth 1 -maxdepth 1 -exec stat -c '%A %s %n//' {} +
        """
        val result = RootShell.run(script, 15000L)
        val header = result.out.take(2)
        val failure = when {
            result.timeout -> "读取目录超时"
            result.exit == RootShell.Result.NO_SU -> "未获得 ROOT 权限"
            result.exit == 3 -> "目录不存在或无法访问"
            header != "D\n" && header != "F\n" -> "无法读取目录，请检查 ROOT 授权"
            else -> null
        }
        if (failure != null) return DirectoryListing(target, notice = failure, failed = true)

        val focus = if (header == "F\n") target.name else null
        val directory = if (focus == null) target else target.parentFile ?: File("/")
        // 仅列一层，文件名中不可能出现 /。按 // 加换行分帧，保留空格、制表符和换行，丢弃截断的末条。
        val entries = ArrayList<DirectoryEntry>()
        var start = header.length
        var incomplete = !result.ok() || result.truncated
        while (start < result.out.length) {
            val end = result.out.indexOf("//\n", start)
            if (end < 0) {
                incomplete = true
                break
            }
            val record = result.out.substring(start, end)
            start = end + 3
            val sp1 = record.indexOf(' ')
            val sp2 = if (sp1 > 0) record.indexOf(' ', sp1 + 1) else -1
            if (sp1 <= 0 || sp2 < 0) {
                incomplete = true
                continue
            }
            val mode = record[0]
            val bytes = record.substring(sp1 + 1, sp2).toLongOrNull()
            val name = record.substring(sp2 + 1).removePrefix("./")
            if (name.isEmpty() || '/' in name || name == "." || name == ".." || '\u0000' in name ||
                bytes == null || bytes < 0L) {
                incomplete = true
                continue
            }
            entries.add(DirectoryEntry(name, mode, bytes))
        }
        entries.sortWith(compareByDescending<DirectoryEntry> { it.name == focus }
            .thenByDescending { it.isDirectory }.thenBy(String.CASE_INSENSITIVE_ORDER) { it.name })
        val notice = when {
            incomplete -> "目录读取不完整，部分项目可能未显示"
            focus != null && entries.firstOrNull()?.name != focus -> "原路径已不存在，已打开所在目录"
            entries.isEmpty() -> "空文件夹"
            else -> null
        }
        return DirectoryListing(directory, entries, focus, notice)
    }

    // 仅统计可见子目录，按参数顺序返回数字，不用 du 输出的文件名重新拼路径。
    fun sizes(directory: File, names: List<String>): Map<String, Long?> {
        val args = names.joinToString(" ") { RootShell.quote("./$it") }
        val script = $$"""
            cd $${RootShell.quote(directory.path)} || exit 3
            for f in $$args; do
                if size=$(timeout 2 du -skx "$f" 2>/dev/null); then
                    printf '%s\n' "${size%%[!0-9]*}"
                else
                    printf '?\n'
                fi
            done
        """
        val result = RootShell.run(script, 10000L)
        val lines = result.out.lines()
        return names.mapIndexed { index, name ->
            val kb = if (result.ok() && !result.truncated && lines.size == names.size + 1)
                lines[index].toLongOrNull()?.takeIf { it >= 0L && it <= Long.MAX_VALUE / 1024L } else null
            name to kb?.times(1024L)
        }.toMap()
    }
}
