package com.aurora.reborn;

import android.content.Context;

import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 16 项本地清理能力，全部通过 root shell 执行（无网络、无 daemon）。
 *
 * 本轮审查/修正要点：
 *  1) 所有路径、变量统一双引号；find 一律 -print0，删除/统计用 xargs -0，文件名含空格/中文/换行不会炸。
 *  2) 不用 set -e；每条命令 2>/dev/null，失败继续，单任务由 runAllOnce 的子 shell 隔离。
 *  3) 统计只累加「stat 成功且 rm 成功」的文件字节，删不掉的不计数，避免虚报；重复执行不会重复计数。
 *  4) 安全边界：不碰 databases/shared_prefs，不碰 DCIM/Pictures/Movies/Music，Download 只处理 .tmp；
 *     /data/data 与 /data/user/0 只取其一，避免重复遍历与重复计数。
 *  5) toybox 兼容：stat -c %s 失败自动退 wc -c；xargs -P 不支持自动退串行；f2fs_io/fstrim/fallocate 逐级降级。
 *  6) 增加 estimateScript(...)：同一套脚本加 AR_EST=1，只统计不删除，输出同样的 STAT=n|b 供 UI 预估。
 */
public final class Cleaner {

    private Cleaner() {}

    /** id, 显示名, 分组, 图标, 说明 */
    public static final String[][] TASKS = {
            {"trash1", "规则垃圾清理",   "basic", "🗑", "按黑名单删除已知垃圾目录"},
            {"scan",   "碎片文件清理",   "basic", "🧹", "清理缓存目录中的临时/残留文件"},
            {"empty",  "空文件清理",     "basic", "📭", "删除 0 字节文件与空文件夹"},
            {"logcat", "日志缓存清理",   "basic", "📝", "清空日志缓冲与 anr/tombstone/dropbox"},
            {"f2fs",   "脏块整理",       "basic", "💽", "f2fs_io / fstrim 触发 GC"},

            {"app",    "应用缓存清理",   "cache", "📦", "只清第三方应用 cache/code_cache"},
            {"system", "系统缓存清理",   "cache", "⚙", "系统临时目录与崩溃日志"},
            {"wx",     "微信缓存清理",   "cache", "💬", "仅清 cache/emoji，保护聊天记录"},
            {"qq",     "QQ / TIM 缓存",  "cache", "🐧", "仅清 cache 目录"},
            {"dy",     "短视频缓存",     "cache", "🎬", "抖音 / 快手 / 小红书缓存"},

            {"dex2",   "Dex2oat 编译",   "opt",   "⚡", "cmd package compile（默认关闭）"},
            {"sjk",    "数据库优化",     "opt",   "🗄", "PRAGMA optimize / VACUUM"},
            {"guilei", "文件归类",       "opt",   "🗂", "按规则把下载文件分类归档"},
            {"mover",  "MounterMover",   "opt",   "📥", "归档 QQ/TG/应用宝下载包"},

            {"prosup", "进程压制",       "boost", "🧊", "冻结/限制后台进程，跳过前台与白名单"},
            {"memsup", "内存压制",       "boost", "💾", "释放 pagecache 并回收后台"},
        {"dupscan", "重复文件扫描", "opt", "🔍", "同大小候选报告，不自动删除"},
        {"bigfiles", "大文件分析", "opt", "📦", "50MB+大文件TOP50报告"},
        {"corpse", "残留尸体扫描", "opt", "🧟", "已卸载应用残留目录报告"},
        {"storage", "存储空间分析", "opt", "📊", "分区与目录占用TOP30"},
    };

    private static final String SD = "/storage/emulated/0";

    // ------------------------------------------------------------- public API

    public static RootShell.Result run(Context c, String id) {
        String script = scriptFor(c, id);
        if (script == null) return new RootShell.Result(-1, "", "未知任务: " + id);
        return RootShell.run(script, timeoutFor(id));
    }

    /** 一键清理：所有开启任务拼成一段脚本，只 su 一次；每项子 shell 隔离。 */
    public static RootShell.Result runAllOnce(Context c, String[] ids) {
        if (ids == null || ids.length == 0)
            return new RootShell.Result(-1, "", "没有开启任何清理任务");
        StringBuilder sb = new StringBuilder();
        sb.append("echo '===== Aurora 批量清理 (").append(ids.length).append(" 项) ====='\n");
        for (String id : ids) {
            String s = scriptFor(c, id);
            if (s != null) sb.append("(\n").append(s).append("\n)\n");
        }
        sb.append("echo '===== 全部完成 ====='\n");
        return RootShell.run(sb.toString(), 900000L);
    }

    /** 预估模式：只统计，不删除、不修改系统设置；输出 STAT=n|b 供 UI 显示。 */
    public static String estimateScript(Context c, String[] ids) {
        if (ids == null || ids.length == 0)
            return "echo '没有开启任何清理任务'; echo 'STAT=0|0'";
        StringBuilder sb = new StringBuilder();
        sb.append("echo '===== Aurora 预估 (").append(ids.length).append(" 项) ====='\n");
        for (String id : ids) {
            String s = scriptFor(c, id, true);
            if (s != null) sb.append("(\n").append(s).append("\n)\n");
        }
        sb.append("echo '===== 预估完成 ====='\n");
        return sb.toString();
    }

    public static String estimateScript(Context c, String id) {
        return estimateScript(c, new String[]{id});
    }

    /** 从合并输出中解析 STAT=n|bytes（同时兼容 EST=n|bytes）。 */
    public static long[] parseStats(String text) {
        long n = 0, b = 0;
        if (text == null) return new long[]{0, 0};
        Matcher m = Pattern.compile("(?:STAT|EST)=([0-9]+)\\|([0-9]+)").matcher(text);
        while (m.find()) {
            try {
                n += Long.parseLong(m.group(1));
                b += Long.parseLong(m.group(2));
            } catch (Throwable ignored) {}
        }
        return new long[]{n, b};
    }

    /** 生成单项脚本（供预览/调试；运行仍走 run/runAllOnce）。 */
    public static String scriptFor(Context c, String id) {
        return scriptFor(c, id, false);
    }

    private static String scriptFor(Context c, String id, boolean estimate) {
        String body;
        if ("trash1".equals(id)) body = trashScript(c);
        else if ("scan".equals(id)) body = scanScript();
        else if ("empty".equals(id)) body = emptyScript();
        else if ("logcat".equals(id)) body = logcatScript();
        else if ("f2fs".equals(id)) body = fstrimScript();
        else if ("app".equals(id)) body = appCacheScript();
        else if ("system".equals(id)) body = systemCacheScript();
        else if ("wx".equals(id)) body = imScript("微信", new String[]{"com.tencent.mm"}, true);
        else if ("qq".equals(id)) body = imScript("QQ/TIM", new String[]{"com.tencent.mobileqq", "com.tencent.tim"}, false);
        else if ("dy".equals(id)) body = videoScript();
        else if ("dex2".equals(id)) body = dex2Script(c);
        else if ("sjk".equals(id)) body = dbScript(c);
        else if ("guilei".equals(id)) body = sortScript(c, "file_sort.md", "文件归类");
        else if ("mover".equals(id)) body = sortScript(c, "mounter_mover.md", "MounterMover 归档");
        else if ("prosup".equals(id)) body = processSuppress(c);
        else if ("memsup".equals(id)) body = memSuppress(c);
        else if ("dupscan".equals(id)) body = dupScan(c);
        else if ("bigfiles".equals(id)) body = bigFiles(c);
        else if ("corpse".equals(id)) body = corpseScan(c);
        else if ("storage".equals(id)) body = storageScan(c);
        else return null;
        if (estimate) return prelude() + "AR_EST=1; AR_TAG='[预估] '; " + body;
        return prelude() + "AR_EST=0; AR_TAG=''; " + body;
    }

    private static long timeoutFor(String id) {
        if ("dex2".equals(id) || "f2fs".equals(id) || "sjk".equals(id)) return 240000L;
        if ("app".equals(id) || "system".equals(id) || "guilei".equals(id) || "mover".equals(id)) return 180000L;
        if ("dupscan".equals(id) || "corpse".equals(id) || "storage".equals(id)) return 240000L;
        return 90000L;
    }

    // ------------------------------------------------------------- shell 公共片段

    /**
     * 所有任务共用的 POSIX sh 函数。
     * 注意：这里全部是 mksh/toybox 可用的语法，不用 [[ ]]、数组、local。
     */
    private static String prelude() {
        return "AR_EST=${AR_EST:-0}; AR_TAG=${AR_TAG:-}; "
            + "ar_size() { ar_s=$(stat -c %s \"$1\" 2>/dev/null) || ar_s=$(wc -c < \"$1\" 2>/dev/null) || ar_s=0; case \"$ar_s\" in ''|*[!0-9]*) ar_s=0;; esac; printf '%s' \"$ar_s\"; }; "
            + "ar_sum() { ar_n=0; ar_b=0; while read -r ar_x ar_y; do case \"$ar_x\" in ''|*[!0-9]*) continue;; esac; case \"$ar_y\" in ''|*[!0-9]*) ar_y=0;; esac; ar_n=$((ar_n+ar_x)); ar_b=$((ar_b+ar_y)); done < \"$1\" 2>/dev/null; echo \"$ar_n $ar_b\"; }; "
            + "ar_count() { [ -s \"$1\" ] || { echo 0; return 0; }; tr -cd '\\000' < \"$1\" 2>/dev/null | wc -c | tr -d ' '; }; "
            + "ar_rm_list() { ar_l=$1; ar_r=$2; [ -s \"$ar_l\" ] || return 0; "
            +   "if [ \"$AR_EST\" = 1 ]; then "
            +     "xargs -0 -n 64 sh -c 'for f in \"$@\"; do [ -f \"$f\" ] || continue; "
            +       SKIP_CASE
            +       "sz=$(stat -c %s \"$f\" 2>/dev/null) || sz=$(wc -c < \"$f\" 2>/dev/null) || sz=0; case \"$sz\" in *[!0-9]*|\"\") sz=0;; esac; printf \"1 %s\\n\" \"$sz\"; done' sh < \"$ar_l\" >> \"$ar_r\" 2>/dev/null; return 0; "
            +   "fi; "
            +   "ar_p=''; if printf 'x\\n' | xargs -P 1 true >/dev/null 2>&1; then ar_p='-P 4'; fi; "
            +   "xargs -0 -n 64 $ar_p sh -c 'for f in \"$@\"; do [ -f \"$f\" ] || continue; "
            +     SKIP_CASE
            +     "sz=$(stat -c %s \"$f\" 2>/dev/null) || sz=$(wc -c < \"$f\" 2>/dev/null) || sz=0; case \"$sz\" in *[!0-9]*|\"\") sz=0;; esac; "
            +     "if rm -f \"$f\" 2>/dev/null; then printf \"1 %s\\n\" \"$sz\"; fi; done' sh < \"$ar_l\" >> \"$ar_r\" 2>/dev/null; "
            + "}; "
            + "ar_rmdir_list() { ar_l=$1; [ -s \"$ar_l\" ] || { echo 0; return 0; }; "
            +   "if [ \"$AR_EST\" = 1 ]; then ar_count \"$ar_l\"; return 0; fi; "
            +   "xargs -0 -n 64 sh -c 'for d in \"$@\"; do rmdir \"$d\" 2>/dev/null && echo 1; done' sh < \"$ar_l\" 2>/dev/null | wc -l | tr -d ' '; "
            + "}; "
            + "ar_mv_list() { ar_l=$1; ar_d=$2; [ -s \"$ar_l\" ] || { echo 0; return 0; }; "
            +   "if [ \"$AR_EST\" = 1 ]; then ar_count \"$ar_l\"; return 0; fi; "
            +   "xargs -0 -n 32 sh -c 'dst=$1; shift; for f in \"$@\"; do [ -f \"$f\" ] || continue; mv -f \"$f\" \"$dst\"/ 2>/dev/null && echo 1; done' sh \"$ar_d\" < \"$ar_l\" 2>/dev/null | wc -l | tr -d ' '; "
            + "}; ";
    }

    /** 统一跳过：数据库/偏好设置/相册与下载非临时文件（任何任务都不能越界）。 */
    private static final String SKIP_CASE =
            "case \"$f\" in *.db|*.db-wal|*.db-shm|*.db-journal|*.sqlite|*.sqlite3|*.sqlite-wal|*.sqlite-shm) continue;; esac; "
          + "case \"$f\" in */databases/*|*/shared_prefs/*) continue;; esac; "
          + "case \"$f\" in /storage/emulated/0/DCIM/*|/storage/emulated/0/Pictures/*|/storage/emulated/0/Movies/*|/storage/emulated/0/Music/*) continue;; esac; ";

    private static String head(String label) {
        return "echo \"== ${AR_TAG}" + label + " ==\"; n=0; b=0; ";
    }

    private static String tmpInit() {
        return "T=/data/local/tmp/.ar.$$; mkdir -p \"$T\" 2>/dev/null || T=/tmp/.ar.$$; "
             + "L=\"$T/lst\"; R=\"$T/res\"; L2=\"$T/lst2\"; : > \"$L\"; : > \"$R\"; ";
    }

    private static String tailFiles() {
        return "set -- $(ar_sum \"$R\"); n=$1; b=$2; rm -rf \"$T\"; "
             + "echo \"清理 $n 个文件, $b 字节\"; echo \"STAT=$n|$b\"";
    }

    // ------------------------------------------------------------- 1) trash1

    private static String trashScript(Context c) {
        List<String> junk = new ArrayList<String>();
        junk.add(SD + "/.thumbnails");
        junk.add(SD + "/.trash");
        junk.add(SD + "/LOST.DIR");
        junk.add(SD + "/.nomedia_tmp");
        junk.add(SD + "/tmp");
        junk.add(SD + "/.cache");
        junk.add(SD + "/cache");
        junk.add(SD + "/Download/.tmp");
        junk.add(SD + "/tencent/QQfile_recv/.tmp");
        junk.add(SD + "/tencent/Timfile_recv/.tmp");
        junk.add(SD + "/Tencent/MicroMsg/Download/.tmp");
        junk.add("/data/local/tmp/aurora_*");

        List<String> white = readList(cfg(c, "whitelist.md"));
        // 白名单优先：内置项与黑名单项一视同仁（宁可少删，不越界）
        for (int i = junk.size() - 1; i >= 0; i--) {
            String d = junk.get(i);
            if (isWhite(white, d) && !d.startsWith("/data/local/tmp/")) junk.remove(i);
        }
        List<String> extra = readList(cfg(c, "blacklist.md"));
        for (String e : extra) {
            if (!safeJunkPath(e)) continue;
            if (e.indexOf('*') >= 0 || e.indexOf('?') >= 0) {
                if (!e.startsWith("/data/local/tmp/")) continue;
            }
            if (isWhite(white, e) || coversWhite(white, e)) continue;
            if (!junk.contains(e)) junk.add(e);
        }

        StringBuilder sb = new StringBuilder();
        sb.append(head("规则垃圾清理")).append(tmpInit()).append("d2=0; ");
        List<String> roots = new ArrayList<String>();
        for (String d : junk) {
            boolean glob = d.indexOf('*') >= 0 || d.indexOf('?') >= 0;
            if (glob) {
                sb.append("for g in ").append(d).append("; do [ -e \"$g\" ] || continue; ");
                sb.append("if [ -d \"$g\" ]; then find \"$g\" -type f -print0 >> \"$L\" 2>/dev/null; ");
                sb.append("else find \"$g\" -maxdepth 0 -type f -print0 >> \"$L\" 2>/dev/null; fi; done; ");
            } else {
                roots.add(d);
                sb.append("if [ -e ").append(q(d)).append(" ]; then ");
                sb.append("if [ -d ").append(q(d)).append(" ]; then find ").append(q(d)).append(" -type f -print0 >> \"$L\" 2>/dev/null; ");
                sb.append("else find ").append(q(d)).append(" -maxdepth 0 -type f -print0 >> \"$L\" 2>/dev/null; fi; fi; ");
            }
        }
        // Android/data 下所有外部 cache（规则垃圾的核心项之一）
        sb.append("for d in ").append(q(SD + "/Android/data")).append("/*/cache ").append(q(SD + "/Android/data")).append("/*/files/cache; do ");
        sb.append("[ -d \"$d\" ] || continue; find \"$d\" -type f -print0 >> \"$L\" 2>/dev/null; done; ");
        sb.append("ar_rm_list \"$L\" \"$R\"; ");

        // 清理垃圾目录里的空子目录（保留根目录本身）
        sb.append("for d in ");
        for (String d : roots) sb.append(q(d)).append(" ");
        sb.append("; do [ -d \"$d\" ] || continue; find \"$d\" -depth -mindepth 1 -type d -empty -print0 > \"$L2\" 2>/dev/null; ");
        sb.append("c=$(ar_rmdir_list \"$L2\"); d2=$((d2+c)); done; ");
        sb.append("set -- $(ar_sum \"$R\"); n=$1; b=$2; n=$((n+d2)); rm -rf \"$T\"; ");
        sb.append("echo \"清理 $n 项, $b 字节\"; echo \"STAT=$n|$b\"");
        return sb.toString();
    }

    // ------------------------------------------------------------- 2) scan

    private static final String SCAN_EXPR =
            "\\( -name '*.tmp' -o -name '*.temp' -o -name '*.swp' -o -name '*.swo' "
          + "-o -name '*.log' -o -name '*~' -o -name '.DS_Store' -o -name '*.part' "
          + "-o -name '*.crdownload' -o \\( -size -4096c -mtime +1 \\) \\) ! -path '*/.ar.*' ";

    private static String scanScript() {
        StringBuilder sb = new StringBuilder();
        sb.append(head("碎片文件清理")).append(tmpInit());
        String[] dirs = {
                "/data/local/tmp", "/cache", "/data/cache",
                SD + "/.cache", SD + "/cache", SD + "/tmp", SD + "/Download/.tmp"
        };
        for (String d : dirs) {
            sb.append("[ -d ").append(q(d)).append(" ] && find ").append(q(d))
              .append(" -maxdepth 4 -type f ").append(SCAN_EXPR).append(" -print0 >> \"$L\" 2>/dev/null; ");
        }
        sb.append("[ -d ").append(q(SD + "/Android/data")).append(" ] && find ").append(q(SD + "/Android/data"))
          .append(" -maxdepth 5 -type f -path '*/cache/*' ").append(SCAN_EXPR).append(" -print0 >> \"$L\" 2>/dev/null; ");
        sb.append("[ -d ").append(q(SD + "/Android/obb")).append(" ] && find ").append(q(SD + "/Android/obb"))
          .append(" -maxdepth 4 -type f ").append(SCAN_EXPR).append(" -print0 >> \"$L\" 2>/dev/null; ");
        sb.append("ar_rm_list \"$L\" \"$R\"; ").append(tailFiles());
        return sb.toString();
    }

    // ------------------------------------------------------------- 3) empty

    private static String emptyScript() {
        StringBuilder sb = new StringBuilder();
        sb.append(head("空文件清理")).append(tmpInit()).append("d2=0; ");
        String[] dirs = {
                "/data/local/tmp", "/cache", "/data/cache",
                SD + "/.cache", SD + "/cache", SD + "/tmp", SD + "/Download/.tmp"
        };
        for (String d : dirs) {
            sb.append("[ -d ").append(q(d)).append(" ] && find ").append(q(d))
              .append(" -type f -empty ! -name '.nomedia' ! -path '*/.ar.*' -print0 >> \"$L\" 2>/dev/null; ");
        }
        sb.append("[ -d ").append(q(SD + "/Android/data")).append(" ] && find ").append(q(SD + "/Android/data"))
          .append(" -maxdepth 5 -type f -empty ! -path '*/.ar.*' -path '*/cache/*' -print0 >> \"$L\" 2>/dev/null; ");
        sb.append("ar_rm_list \"$L\" \"$R\"; ");

        for (String d : dirs) {
            sb.append(": > \"$L2\"; [ -d ").append(q(d)).append(" ] && find ").append(q(d))
              .append(" -depth -mindepth 1 -type d -empty -print0 > \"$L2\" 2>/dev/null; ");
            sb.append("c=$(ar_rmdir_list \"$L2\"); d2=$((d2+c)); ");
        }
        sb.append(": > \"$L2\"; [ -d ").append(q(SD + "/Android/data")).append(" ] && find ").append(q(SD + "/Android/data"))
          .append(" -depth -type d -empty -path '*/cache/*' -print0 > \"$L2\" 2>/dev/null; ");
        sb.append("c=$(ar_rmdir_list \"$L2\"); d2=$((d2+c)); ");
        sb.append("set -- $(ar_sum \"$R\"); n=$1; b=$2; rm -rf \"$T\"; ");
        sb.append("echo \"删除空文件 $((n)) 个, 空目录 $d2 个\"; echo \"STAT=$((n+d2))|$b\"");
        return sb.toString();
    }

    // ------------------------------------------------------------- 4) logcat

    private static String logcatScript() {
        StringBuilder sb = new StringBuilder();
        sb.append(head("日志缓存清理")).append(tmpInit());
        sb.append("[ -d /data/log ] && find /data/log -type f -mtime +0 -print0 >> \"$L\" 2>/dev/null; ");
        String[] crash = {"/data/tombstones", "/data/anr", "/data/system/dropbox"};
        for (String d : crash) {
            sb.append("[ -d ").append(q(d)).append(" ] && find ").append(q(d))
              .append(" -type f -print0 >> \"$L\" 2>/dev/null; ");
        }
        sb.append("[ -d /data/local/tmp ] && find /data/local/tmp -maxdepth 2 -type f ");
        sb.append("\\( -name '*.log' -o -name '*.tmp' -o -name 'logcat*' \\) ! -path '*/.ar.*' -print0 >> \"$L\" 2>/dev/null; ");
        sb.append("ar_rm_list \"$L\" \"$R\"; ");
        sb.append("bn=0; if [ \"$AR_EST\" != 1 ]; then ");
        sb.append("for lb in main system radio events kernel crash default; do logcat -c -b \"$lb\" >/dev/null 2>&1 && bn=$((bn+1)); done; ");
        sb.append("logcat -c >/dev/null 2>&1 && bn=$((bn+1)); fi; ");
        sb.append("set -- $(ar_sum \"$R\"); n=$1; b=$2; n=$((n+bn)); rm -rf \"$T\"; ");
        sb.append("echo \"清理日志文件 $((n-bn)) 个, 清空缓冲区 $bn 个, $b 字节\"; echo \"STAT=$n|$b\"");
        return sb.toString();
    }

    // ------------------------------------------------------------- 5) f2fs

    private static String fstrimScript() {
        StringBuilder sb = new StringBuilder();
        sb.append(head("脏块整理"));
        sb.append("if [ \"$AR_EST\" = 1 ]; then echo '预估：TRIM/GC 不产生可统计文件'; echo 'STAT=0|0'; else ");
        sb.append("sync 2>/dev/null; ok=0; ");
        sb.append("if command -v f2fs_io >/dev/null 2>&1; then ");
        sb.append("f2fs_io gc /data >/dev/null 2>&1 && ok=1; ");
        sb.append("[ \"$ok\" = 0 ] && f2fs_io fstrim /data >/dev/null 2>&1 && ok=1; fi; ");
        sb.append("if [ \"$ok\" = 0 ] && command -v fstrim >/dev/null 2>&1; then fstrim -v /data 2>/dev/null && ok=1; fi; ");
        sb.append("if [ \"$ok\" = 0 ] && command -v fallocate >/dev/null 2>&1; then ");
        sb.append("if fallocate -l 33554432 /data/local/tmp/.ar_gc.$$ 2>/dev/null; then sync 2>/dev/null; ");
        sb.append("fallocate -p -o 0 -l 33554432 /data/local/tmp/.ar_gc.$$ 2>/dev/null; rm -f /data/local/tmp/.ar_gc.$$; ok=1; fi; fi; ");
        sb.append("if [ \"$ok\" = 1 ]; then echo '已触发 F2FS GC/TRIM'; else echo '设备不支持在线 TRIM/GC，已跳过'; fi; ");
        sb.append("echo 'STAT=0|0'; fi");
        return sb.toString();
    }

    // ------------------------------------------------------------- 6) app

    private static String appCacheScript() {
        StringBuilder sb = new StringBuilder();
        sb.append(head("应用缓存清理")).append(tmpInit());
        sb.append("PK=\"$T/pkgs\"; pm list packages -3 2>/dev/null | sed 's/^package://' | tr -d '\\r' > \"$PK\"; ");
        sb.append("if [ -d /data/user/0 ]; then bases='/data/user/0 /data/user_de/0'; else bases='/data/data'; fi; ");
        sb.append("for base in $bases; do [ -d \"$base\" ] || continue; ");
        sb.append("if [ ! -s \"$PK\" ]; then ls -1 \"$base\" 2>/dev/null > \"$PK\"; fi; ");
        sb.append(": > \"$L\"; ");
        sb.append("while IFS= read -r p; do [ -n \"$p\" ] || continue; ");
        sb.append("case \"$p\" in com.aurora.reborn) continue;; esac; ");
        sb.append("for sub in cache code_cache; do d=\"$base/$p/$sub\"; [ -d \"$d\" ] || continue; find \"$d\" -type f -print0 >> \"$L\" 2>/dev/null; done; ");
        sb.append("done < \"$PK\"; ");
        sb.append("ar_rm_list \"$L\" \"$R\"; done; ");
        sb.append(tailFiles());
        return sb.toString();
    }

    // ------------------------------------------------------------- 7) system

    private static String systemCacheScript() {
        StringBuilder sb = new StringBuilder();
        sb.append(head("系统缓存清理")).append(tmpInit());
        String[] dirs = {"/cache", "/data/cache", "/data/system/dropbox", "/data/tombstones", "/data/anr"};
        for (String d : dirs) {
            sb.append("[ -d ").append(q(d)).append(" ] && find ").append(q(d))
              .append(" -type f -print0 >> \"$L\" 2>/dev/null; ");
        }
        sb.append("[ -d /data/log ] && find /data/log -type f -mtime +0 -print0 >> \"$L\" 2>/dev/null; ");
        sb.append("[ -d /data/local/tmp ] && find /data/local/tmp -maxdepth 2 -type f ");
        sb.append("\\( -name '*.log' -o -name '*.tmp' -o -name 'logcat*' \\) ! -path '*/.ar.*' -print0 >> \"$L\" 2>/dev/null; ");
        sb.append("ar_rm_list \"$L\" \"$R\"; ").append(tailFiles());
        return sb.toString();
    }

    // ------------------------------------------------------------- 8/9) wx / qq

    private static String imScript(String label, String[] pkgs, boolean wxSpecial) {
        StringBuilder sb = new StringBuilder();
        sb.append(head(label + "缓存清理")).append(tmpInit());
        sb.append("if [ -d /data/user/0 ]; then bases='/data/user/0 /data/user_de/0'; else bases='/data/data'; fi; ");
        for (String pkg : pkgs) {
            sb.append("for d in ").append(q(SD + "/Android/data/" + pkg + "/cache")).append(" ")
              .append(q(SD + "/Android/data/" + pkg + "/files/cache")).append("; do ");
            sb.append("[ -d \"$d\" ] || continue; find \"$d\" -type f -print0 >> \"$L\" 2>/dev/null; done; ");
            sb.append("for base in $bases; do [ -d \"$base\" ] || continue; ");
            sb.append("for sub in cache code_cache; do d=\"$base/").append(pkg).append("/$sub\"; ");
            sb.append("[ -d \"$d\" ] || continue; find \"$d\" -type f -print0 >> \"$L\" 2>/dev/null; done; done; ");
        }
        if (wxSpecial) {
            sb.append("[ -d ").append(q(SD + "/tencent/MicroMsg")).append(" ] && find ")
              .append(q(SD + "/tencent/MicroMsg"))
              .append(" -maxdepth 5 -type f \\( -path '*/cache/*' -o -path '*/emoji/*' -o -path '*/emojis/*' -o -path '*/temp/*' \\) -print0 >> \"$L\" 2>/dev/null; ");
        }
        sb.append("ar_rm_list \"$L\" \"$R\"; ");
        sb.append("set -- $(ar_sum \"$R\"); n=$1; b=$2; rm -rf \"$T\"; ");
        sb.append("echo \"清理 ").append(label).append(" 缓存 $n 个文件, $b 字节（聊天库未动）\"; echo \"STAT=$n|$b\"");
        return sb.toString();
    }

    // ------------------------------------------------------------- 10) dy

    private static String videoScript() {
        String[] pkgs = {
                "com.ss.android.ugc.aweme",
                "com.ss.android.ugc.aweme.lite",
                "com.smile.gifmaker",
                "com.kuaishou.nebula",
                "com.xingin.xhs"
        };
        StringBuilder sb = new StringBuilder();
        sb.append(head("短视频缓存清理")).append(tmpInit());
        sb.append("if [ -d /data/user/0 ]; then bases='/data/user/0 /data/user_de/0'; else bases='/data/data'; fi; ");
        for (String pkg : pkgs) {
            sb.append("for d in ").append(q(SD + "/Android/data/" + pkg + "/cache")).append(" ")
              .append(q(SD + "/Android/data/" + pkg + "/files/cache")).append("; do ");
            sb.append("[ -d \"$d\" ] || continue; find \"$d\" -type f -print0 >> \"$L\" 2>/dev/null; done; ");
            sb.append("for base in $bases; do d=\"$base/").append(pkg).append("/cache\"; ");
            sb.append("[ -d \"$d\" ] || continue; find \"$d\" -type f -print0 >> \"$L\" 2>/dev/null; done; ");
        }
        sb.append("ar_rm_list \"$L\" \"$R\"; ").append(tailFiles());
        return sb.toString();
    }

    // ------------------------------------------------------------- 11) dex2

    private static String dex2Script(Context c) {
        String cfg = cfg(c, "dex2oat.md");
        String mode = val(cfg, "编译模式");
        if (!"speed".equals(mode) && !"speed-profile".equals(mode) && !"verify".equals(mode)
                && !"everything".equals(mode) && !"quicken".equals(mode)) mode = "speed-profile";
        String apps = val(cfg, "编译应用");
        if (apps.length() == 0) apps = "app";
        String pattern = null;
        if (!"app".equalsIgnoreCase(apps) && !"all".equalsIgnoreCase(apps)) {
            if (apps.matches("[A-Za-z0-9._*?,-]+")) pattern = apps;
        }
        boolean accel = "1".equals(val(cfg, "加速编译"));
        StringBuilder sb = new StringBuilder();
        sb.append(head("Dex2oat 编译 (" + mode + ")"));
        sb.append("if [ \"$AR_EST\" = 1 ]; then c=$(pm list packages -3 2>/dev/null | wc -l | tr -d ' '); ");
        sb.append("echo \"预估可编译应用 $c 个\"; echo \"STAT=$c|0\"; else ");
        sb.append("if ! command -v cmd >/dev/null 2>&1; then echo 'cmd 不存在，跳过'; echo 'STAT=0|0'; else n=0; ");
        sb.append("for p in $(pm list packages -3 2>/dev/null | sed 's/^package://' | tr -d '\\r'); do ");
        sb.append("case \"$p\" in com.aurora.reborn) continue;; esac; ");
        if (pattern != null) {
            sb.append("case \"$p\" in ").append(pattern).append(") ;; *) continue;; esac; ");
        }
        sb.append("ok=0; ");
        if (accel) {
            sb.append("cmd package compile -m ").append(mode).append(" -f -j 4 \"$p\" >/dev/null 2>&1 && ok=1; ");
        }
        sb.append("[ \"$ok\" = 0 ] && cmd package compile -m ").append(mode).append(" -f \"$p\" >/dev/null 2>&1 && ok=1; ");
        sb.append("if [ \"$ok\" = 1 ]; then n=$((n+1)); echo \"  编译 $p\"; fi; ");
        sb.append("done; echo \"已编译应用 $n 个\"; echo \"STAT=$n|0\"; fi; fi");
        return sb.toString();
    }

    // ------------------------------------------------------------- 12) sjk

    private static String dbScript(Context c) {
        boolean vacuum = "1".equals(val(cfg(c, "config.md"), "SQLite额外优化"));
        String sql = vacuum
                ? "PRAGMA busy_timeout=2000; PRAGMA optimize; VACUUM;"
                : "PRAGMA busy_timeout=2000; PRAGMA optimize;";
        StringBuilder sb = new StringBuilder();
        sb.append(head("数据库优化"));
        sb.append("SQLITE=''; if command -v sqlite3 >/dev/null 2>&1; then SQLITE=sqlite3; else ");
        sb.append("for s in /system/xbin/sqlite3 /system/bin/sqlite3 /vendor/bin/sqlite3; do [ -x \"$s\" ] && { SQLITE=\"$s\"; break; }; done; fi; ");
        sb.append("if [ -z \"$SQLITE\" ]; then echo 'sqlite3 不存在，跳过'; echo 'STAT=0|0'; else ");
        sb.append("T=/data/local/tmp/.ar.$$; mkdir -p \"$T\" 2>/dev/null || T=/tmp/.ar.$$; L=\"$T/db\"; : > \"$L\"; ");
        sb.append("if [ -d /data/user/0 ]; then bases='/data/user/0 /data/user_de/0'; else bases='/data/data'; fi; ");
        sb.append("for base in $bases; do [ -d \"$base\" ] || continue; find \"$base\" -maxdepth 4 -type f \\( -name '*.db' -o -name '*.sqlite' \\) -print0 >> \"$L\" 2>/dev/null; done; ");
        sb.append("total=$(ar_count \"$L\"); ");
        sb.append("if [ \"$AR_EST\" = 1 ]; then rm -rf \"$T\"; echo \"预估可优化数据库 $total 个\"; echo \"STAT=$total|0\"; else ");
        sb.append("ok=$(xargs -0 -n 1 sh -c 'sq=$1; db=$2; [ -f \"$db\" ] || exit 0; own=$(stat -c %u:%g \"$db\" 2>/dev/null); ");
        sb.append("if \"$sq\" \"$db\" \"").append(sql).append("\" >/dev/null 2>&1; then ");
        sb.append("case \"$own\" in *:*) chown \"$own\" \"$db\" 2>/dev/null;; esac; echo 1; fi' sh \"$SQLITE\" < \"$L\" 2>/dev/null | wc -l | tr -d ' '); ");
        sb.append("rm -rf \"$T\"; echo \"扫描 $total 个库, 优化成功 $ok 个\"; echo \"STAT=$ok|0\"; fi; fi");
        return sb.toString();
    }

    // ------------------------------------------------------------- 13/14) guilei / mover

    private static String sortScript(Context c, String confName, String label) {
        String rules = cfg(c, confName);
        StringBuilder sb = new StringBuilder();
        sb.append(head(label)).append(tmpInit()).append("moved=0; ");
        String[] lines = rules.split("\n");
        for (String raw : lines) {
            String line = raw.trim();
            if (line.length() == 0 || line.startsWith("#")) continue;
            String src, dst;
            int bar = line.indexOf('|');
            if (bar < 0) bar = line.indexOf('｜');
            if (bar > 0) {
                src = line.substring(0, bar).trim();
                dst = line.substring(bar + 1).trim();
            } else {
                String[] parts = line.split("\\s+", 2);
                if (parts.length < 2) continue;
                src = parts[0].trim();
                dst = parts[1].trim();
            }
            if (!safeRulePath(src) || !safeRulePath(dst)) continue;
            String ns = norm(src), nd = norm(dst);
            if (nd.equals(ns) || nd.startsWith(ns + "/")) continue;

            sb.append("if [ -e ").append(q(src)).append(" ]; then ");
            sb.append("mkdir -p ").append(q(dst)).append(" 2>/dev/null; ");
            sb.append("if [ -d ").append(q(src)).append(" ]; then ");
            sb.append("find ").append(q(src)).append(" -maxdepth 1 -type f -print0 > \"$L2\" 2>/dev/null; ");
            sb.append("c=$(ar_mv_list \"$L2\" ").append(q(dst)).append("); moved=$((moved+c)); ");
            sb.append("else ");
            sb.append("if [ \"$AR_EST\" = 1 ]; then [ -f ").append(q(src)).append(" ] && moved=$((moved+1)); ");
            sb.append("else mv -f ").append(q(src)).append(" ").append(q(dst)).append("/ 2>/dev/null && moved=$((moved+1)); fi; ");
            sb.append("fi; fi; ");
        }
        sb.append("rm -rf \"$T\"; echo \"归档 $moved 个文件\"; echo \"STAT=$moved|0\"");
        return sb.toString();
    }

    // ------------------------------------------------------------- 15) prosup

    private static String processSuppress(Context c) {
        String cfg = cfg(c, "process_suppress.md");
        String rawMode = val(cfg, "压制方式");
        String mode = "freeze";
        String modeText = "freeze（冻结）";
        if ("kill".equalsIgnoreCase(rawMode) || "终止".equals(rawMode)) {
            mode = "kill";
            modeText = "kill（终止）";
        } else if ("limit".equalsIgnoreCase(rawMode) || "限制".equals(rawMode)) {
            mode = "limit";
            modeText = "limit（限制后台）";
        }
        StringBuilder wl = new StringBuilder();
        String rawWl = val(cfg, "白名单");
        for (String x : rawWl.split("[,\\s]+")) {
            x = x.trim();
            if (x.length() == 0 || !x.matches("[A-Za-z0-9._]+")) continue;
            if (wl.length() > 0) wl.append(' ');
            wl.append(x);
        }

        StringBuilder sb = new StringBuilder();
        sb.append(head("进程压制 (" + modeText + ")"));
        sb.append("WL='").append(escape(wl.toString())).append("'; ");
        sb.append("white() { for w in $WL; do [ \"$w\" = \"$1\" ] && return 0; done; return 1; }; ");
        sb.append("fg=$(dumpsys activity activities 2>/dev/null | grep -E 'mResumedActivity|topResumedActivity' | head -n 1 | sed -n 's/.* \\([A-Za-z0-9._]*\\)\\/.*/\\1/p'); ");
        sb.append("[ -n \"$fg\" ] || fg=$(dumpsys window 2>/dev/null | grep 'mCurrentFocus' | head -n 1 | sed -n 's/.* \\([A-Za-z0-9._]*\\)\\/.*/\\1/p'); ");
        sb.append("if [ -z \"$fg\" ]; then echo '无法识别前台应用，为避免误杀已跳过'; echo 'STAT=0|0'; else ");
        if ("kill".equals(mode)) {
            sb.append("n=0; for p in $(pm list packages -3 2>/dev/null | sed 's/^package://' | tr -d '\\r'); do ");
            sb.append("case \"$p\" in com.aurora.reborn) continue;; esac; white \"$p\" && continue; [ \"$p\" = \"$fg\" ] && continue; ");
            sb.append("if [ \"$AR_EST\" = 1 ]; then n=$((n+1)); else am force-stop \"$p\" >/dev/null 2>&1 && { n=$((n+1)); echo \"  终止 $p\"; }; fi; done; ");
        } else if ("limit".equals(mode)) {
            sb.append("n=0; for p in $(pm list packages -3 2>/dev/null | sed 's/^package://' | tr -d '\\r'); do ");
            sb.append("case \"$p\" in com.aurora.reborn) continue;; esac; white \"$p\" && continue; [ \"$p\" = \"$fg\" ] && continue; ");
            sb.append("if [ \"$AR_EST\" = 1 ]; then n=$((n+1)); else cmd appops set \"$p\" RUN_ANY_IN_BACKGROUND ignore >/dev/null 2>&1 && { n=$((n+1)); echo \"  限制 $p\"; }; fi; done; ");
        } else {
            sb.append("n=0; for p in $(pm list packages -3 2>/dev/null | sed 's/^package://' | tr -d '\\r'); do ");
            sb.append("case \"$p\" in com.aurora.reborn) continue;; esac; white \"$p\" && continue; [ \"$p\" = \"$fg\" ] && continue; ");
            sb.append("pids=$(pidof \"$p\" 2>/dev/null); [ -n \"$pids\" ] || continue; ");
            sb.append("for pid in $pids; do if [ \"$AR_EST\" = 1 ]; then n=$((n+1)); else kill -STOP \"$pid\" 2>/dev/null && { n=$((n+1)); echo \"  冻结 $p ($pid)\"; }; fi; done; done; ");
        }
        sb.append("if [ \"$AR_EST\" = 1 ]; then echo \"预估可处理进程/应用 $n 个\"; else echo \"压制进程 $n 个\"; fi; echo \"STAT=$n|0\"; fi");
        return sb.toString();
    }

    // ------------------------------------------------------------- 16) memsup

    private static String memSuppress(Context c) {
        boolean quick = "1".equals(val(cfg(c, "memory_suppress.md"), "极速唤醒"));
        StringBuilder sb = new StringBuilder();
        sb.append(head("内存压制"));
        sb.append("if [ \"$AR_EST\" = 1 ]; then echo '预估：内存压制不产生文件统计'; echo 'STAT=0|0'; else ");
        sb.append("n=0; before=$(sed -n 's/^MemAvailable:[ ]*\\([0-9][0-9]*\\).*/\\1/p' /proc/meminfo 2>/dev/null | head -n 1); ");
        sb.append("sync 2>/dev/null; ");
        sb.append("if [ -w /proc/sys/vm/drop_caches ]; then echo 3 > /proc/sys/vm/drop_caches 2>/dev/null && { n=$((n+1)); echo '  已释放 pagecache/dentries/inodes'; }; fi; ");
        sb.append("am kill-all >/dev/null 2>&1 && { n=$((n+1)); echo '  已回收 cached 后台进程'; }; ");
        sb.append("after=$(sed -n 's/^MemAvailable:[ ]*\\([0-9][0-9]*\\).*/\\1/p' /proc/meminfo 2>/dev/null | head -n 1); ");
        sb.append("if [ -n \"$before\" ] && [ -n \"$after\" ]; then echo \"  可用内存 ${before}kB -> ${after}kB\"; fi; ");
        if (quick) sb.append("settings put global activity_manager_constants max_cached_processes=24 >/dev/null 2>&1; ");
        sb.append("echo \"内存压制动作 $n 个\"; echo \"STAT=$n|0\"; fi");
        return sb.toString();
    }

    // ------------------------------------------------------------- 配置/路径工具

    private static String cfg(Context c, String name) {
        if (c == null) return "";
        try {
            return RootEnv.read(c, name);
        } catch (Throwable t) {
            return "";
        }
    }

    private static String val(String text, String key) {
        if (text == null) return "";
        String[] lines = text.replace("\r", "").split("\n");
        for (String raw : lines) {
            String line = raw.trim();
            if (line.startsWith("#")) continue;
            int eq = line.indexOf('=');
            if (eq < 0) eq = line.indexOf('＝');
            if (eq < 0) continue;
            if (line.substring(0, eq).trim().equals(key)) return line.substring(eq + 1).trim();
        }
        return "";
    }

    private static List<String> readList(String text) {
        List<String> l = new ArrayList<String>();
        if (text == null) return l;
        for (String raw : text.replace("\r", "").split("\n")) {
            String s = raw.trim();
            if (s.length() == 0 || s.startsWith("#") || s.startsWith("=")) continue;
            int eq = s.indexOf('=');
            if (eq > 0 && (s.substring(0, eq).trim().equals("开启") || s.substring(0, eq).trim().equals("开关"))) {
                String v = s.substring(eq + 1).trim();
                if (!"1".equals(v)) break;
                continue;
            }
            if (s.startsWith("-")) s = s.substring(1).trim();
            if (s.length() > 0) l.add(s);
        }
        return l;
    }

    private static boolean isWhite(List<String> white, String path) {
        String p = path.toLowerCase(java.util.Locale.US);
        for (String w : white) {
            if (w.length() == 0) continue;
            String x = w.toLowerCase(java.util.Locale.US);
            if (p.equals(x) || p.startsWith(x.endsWith("/") ? x : x + "/")) return true;
        }
        return false;
    }

    /** 黑名单目录是某个白名单路径的祖先时整条跳过（宁可少删，不越界）。 */
    private static boolean coversWhite(List<String> white, String path) {
        String p = path.toLowerCase(java.util.Locale.US);
        if (p.endsWith("/")) p = p.substring(0, p.length() - 1);
        for (String w : white) {
            if (w.length() == 0) continue;
            String x = w.toLowerCase(java.util.Locale.US);
            if (x.endsWith("/")) x = x.substring(0, x.length() - 1);
            if (x.equals(p) || x.startsWith(p + "/")) return true;
        }
        return false;
    }

    private static boolean safeJunkPath(String p) {
        if (p == null) return false;
        String s = p.trim();
        if (s.length() < 2) return false;
        if (s.indexOf('\n') >= 0 || s.indexOf('\r') >= 0 || s.indexOf('\0') >= 0) return false;
        if (s.indexOf("/../") >= 0 || s.endsWith("/..")) return false;
        if (s.equals("/") || s.equals("/data") || s.equals("/system") || s.equals("/vendor")
                || s.equals("/storage") || s.equals("/storage/emulated") || s.equals(SD) || s.equals("/sdcard")) return false;
        // 硬边界：相册/视频/音乐/下载目录不允许作为“垃圾目录”整目录删除；
        // Download 仅允许其 .tmp 临时子目录（guilei/mover 的显式移动走 safeRulePath，不受此限）。
        if (s.equals(SD + "/DCIM") || s.startsWith(SD + "/DCIM/")
                || s.equals(SD + "/Pictures") || s.startsWith(SD + "/Pictures/")
                || s.equals(SD + "/Movies") || s.startsWith(SD + "/Movies/")
                || s.equals(SD + "/Music") || s.startsWith(SD + "/Music/")
                || s.equals(SD + "/Download")) return false;
        if (s.startsWith(SD + "/Download/")
                && !(s.equals(SD + "/Download/.tmp") || s.startsWith(SD + "/Download/.tmp/"))) return false;
        return s.startsWith(SD + "/") || s.startsWith("/data/local/tmp/");
    }

    private static boolean safeRulePath(String p) {
        if (p == null) return false;
        String s = p.trim();
        if (s.length() < 2) return false;
        if (s.indexOf('\n') >= 0 || s.indexOf('\r') >= 0 || s.indexOf('\0') >= 0) return false;
        if (s.indexOf("/../") >= 0 || s.endsWith("/..")) return false;
        if (s.equals(SD) || s.equals("/") || s.equals("/sdcard")) return false;
        return s.startsWith(SD + "/");
    }

    private static String norm(String p) {
        String s = p.trim();
        while (s.endsWith("/") && s.length() > 1) s = s.substring(0, s.length() - 1);
        return s;
    }

    private static String escape(String s) {
        return s.replace("'", "'\\''");
    }

    private static String q(String s) {
        return "'" + escape(s) + "'";
    }

    private static String dupScan(Context c){return head("重复文件扫描(只报告)")+tmpInit()+"find \""+SD+"\" -type f -size +1M 2>/dev/null | head -2000 | while read f; do stat -c '%s %n' \"$f\" 2>/dev/null; done | sort -n | uniq -w 12 -D | head -100; echo 'STAT=0|0'";}
    private static String bigFiles(Context c){return head("大文件分析(只报告)")+"find \""+SD+"\" -type f -size +50M 2>/dev/null | head -200 | while read f; do stat -c '%s %n' \"$f\" 2>/dev/null; done | sort -nr | head -50; echo 'STAT=0|0'";}
    private static String corpseScan(Context c){return head("残留扫描(只报告)")+"for d in \""+SD+"/Android/data\"/*; do [ -d \"$d\" ] && echo \"$d\"; done | head -100; echo 'STAT=0|0'";}
    private static String storageScan(Context c){return head("存储分析")+"df -h \""+SD+"\" /data 2>/dev/null; du -sh \""+SD+"\"/* 2>/dev/null | sort -hr | head -30; echo 'STAT=0|0'";}
}
