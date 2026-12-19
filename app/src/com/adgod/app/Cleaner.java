package com.adgod.app;

import android.content.Context;

import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 28 项本地清理能力（20 项清理/优化 + 8 项只报告分析），全部通过 root shell 执行（无网络、无 daemon）。
 *
 * 本轮审查/修正要点：
 *  1) 所有路径、变量统一双引号；find 一律 -print0，删除/统计用 xargs -0，文件名含空格/中文/换行不会炸。
 *     例外：app/wx/qq/dy 等任务把纯包名路径累积进 adgod_dirs 后对 find 无引号展开（包名只含
 *     [A-Za-z0-9_.]，另有 case 字符集守卫），见各处注释；多个扫描根合并为一次 find 的多个路径参数。
 *  2) 不用 set -e；每条命令 2>/dev/null，失败继续，单任务由 runAllOnce 的子 shell 隔离。
 *  3) 累计字节只记录实际删除或数据库瘦身释放的空间；移入回收站和 RAM 变化不算存储释放。
 *  4) 安全边界：不碰 databases/shared_prefs，不碰 DCIM/Pictures/Movies/Music（缩略图任务显式放行），
 *     Download 仅规则垃圾的 .tmp 子目录可整目录清理，其余任务按各自候选规则处理；
 *     /data/data 与 /data/user/0 只取其一，避免重复遍历与重复计数。
 *  5) toybox 兼容：stat -c %s 失败自动退 wc -c；xargs -P 不支持自动退串行；f2fs_io/fstrim/fallocate 逐级降级。
 *  6) estimateScript(...)：同一套脚本加 ADGOD_EST=1，只统计不删除，输出同样的 STAT=n|b 供调试/回归预估。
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

            {"apkclean", "安装包清理",   "opt",   "📦", "扫描 Download 安装包，勾选才删"},
            {"thumbclean","缩略图清理",  "opt",   "🖼", ".thumbnails 与图片磁盘缓存"},
            {"dbvacuum", "数据库瘦身",   "opt",   "🗄", "WAL 合并 + integrity_check 后 VACUUM"},
            {"memtrim",  "内存整理",     "opt",   "🧠", "drop_caches + 结束后台，一次性"},
            {"emptydir", "空文件夹清理", "opt",   "📂", "全存储空目录深度清理，护相册"},
            {"logfiles", "日志文件清理", "opt",   "🧾", "7天前 log/tmp/bak，勾选才删"},

            {"dupscan",  "重复文件扫描", "analysis", "🔍", "大小分组+SHA256，只报告不删除"},
            {"bigfiles", "大文件分析",   "analysis", "📦", "50MB+ 大文件 TOP100，只报告"},
            {"corpse",   "残留尸体扫描", "analysis", "🧟", "比对已安装包名，只报告"},
            {"storage",  "存储空间分析", "analysis", "📊", "分区与一级目录 TOP30，只报告"},
            {"oldfile",  "旧文件报告",   "analysis", "🕰", "久未动下载/截图，只报告可勾选删"},
            {"cachetop", "应用缓存排行", "analysis", "🏆", "缓存 TOP30，可勾选清缓存"},
            {"apptop",   "应用占用排行", "analysis", "📊", "内部/外部数据 TOP20，只报告"},
            {"brokenlink","失效链接扫描","analysis", "🔗", "指向已删文件的软链接，可勾选删"},
    };

    private static final String SD = "/storage/emulated/0";

    /** 预编译的垃圾通配符路径字符集，避免 safeGlobPath 每次重新编译正则。 */
    private static final Pattern SAFE_GLOB_PATTERN =
            Pattern.compile("/data/local/tmp/[A-Za-z0-9._*?/-]+");

    /** 预编译的选择根相对路径校验正则。 */
    private static final Pattern SELECTION_CORPSE_PATTERN =
            Pattern.compile("[A-Za-z0-9_]+(?:\\.[A-Za-z0-9_]+)+");

    /** 预编译的 Dex2oat 编译应用配置校验正则。 */
    private static final Pattern DEX2_APPS_PATTERN =
            Pattern.compile("[A-Za-z0-9._*?,-]+");
    private static final Pattern SELECTION_CACHETOP_PATTERN =
            Pattern.compile("[A-Za-z0-9_]+(?:\\.[A-Za-z0-9_]+)+/(?:cache|code_cache)");

    private static final String APP_DATA_BASES =
            "if [ -d /data/user/0 ]; then bases='/data/user/0 /data/user_de/0'; else bases='/data/data'; fi; ";

    private static final String[] COMMON_SCAN_DIRS = {
            "/data/local/tmp", "/cache", "/data/cache",
            SD + "/.cache", SD + "/cache", SD + "/tmp", SD + "/Download/.tmp"
    };

    private static final String LOG_FIND =
            "[ -d /data/log ] && adgod_find /data/log -type f -mtime +0 >> \"$L\"; ";

    private static final String TMP_LOG_FIND =
            "[ -d /data/local/tmp ] && adgod_find /data/local/tmp -maxdepth 2 -type f "
          + "\\( -name '*.log' -o -name '*.tmp' -o -name 'logcat*' \\) ! -path '*/.adgod.*' >> \"$L\"; ";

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
        List<String> safeIds = new ArrayList<String>();
        List<String> skippedIds = new ArrayList<String>();
        List<String> scripts = new ArrayList<String>();
        for (String id : ids) {
            if (isSelectable(id) || isAnalysisTask(id)) {
                if (!skippedIds.contains(id)) skippedIds.add(id);
                continue;
            }
            if (safeIds.contains(id)) continue;
            String script = scriptFor(c, id);
            if (script != null) {
                safeIds.add(id);
                scripts.add(script);
            }
        }
        if (safeIds.isEmpty()) {
            return new RootShell.Result(0, "没有可直接执行的任务；只读分析及需逐项勾选的任务已跳过。", "");
        }
        return RootShell.run(runAllScript(safeIds, skippedIds, scripts), 900000L);
    }

    /**
     * 批量执行时各任务脚本携带同一份公共前奏（函数定义/回收站初始化）；
     * 仅当全部脚本都以该前奏开头时提取出来只输出一次，避免每项重复解析数 KB shell。
     */
    private static String sharedBatchPrelude(List<String> scripts) {
        if (scripts == null || scripts.size() < 2) return null;
        String first = scripts.get(0);
        if (first == null || !first.startsWith("ADGOD_LF=")) return null;
        String marker = "ADGOD_EST=0; ADGOD_TAG=''; ";
        int at = first.lastIndexOf(marker);
        if (at <= 0) return null;
        String prefix = first.substring(0, at + marker.length());
        if (!prefix.contains("adgod_read_sum()")) return null;
        for (String s : scripts) {
            if (s == null || s.length() <= prefix.length() || !s.startsWith(prefix)) return null;
        }
        return prefix;
    }

    /** 保留逐任务隔离与继续执行，同时把子脚本明确的非零退出状态传回 UI。 */
    private static String runAllScript(List<String> safeIds, List<String> skippedIds, List<String> scripts) {
        StringBuilder sb = new StringBuilder();
        sb.append("echo '===== adgod 批量清理 (").append(safeIds.size()).append(" 项) ====='\n");
        if (!skippedIds.isEmpty()) {
            sb.append("echo '已跳过只读分析及需逐项勾选的任务: ")
              .append(String.join("、", skippedIds)).append("'\n");
        }
        sb.append("adgod_batch_failed=0\n");
        String shared = sharedBatchPrelude(scripts);
        if (shared != null) sb.append(shared).append('\n');
        for (int i = 0; i < scripts.size(); i++) {
            String body = shared == null ? scripts.get(i) : scripts.get(i).substring(shared.length());
            sb.append("(\n").append(body).append("\n)\n");
            sb.append("adgod_batch_status=$?\n")
              .append("if [ \"$adgod_batch_status\" -ne 0 ]; then adgod_batch_failed=1; ")
              .append("printf '任务失败：%s（退出码 %s）\\n' ")
              .append(RootShell.quote(safeIds.get(i)))
              .append(" \"$adgod_batch_status\" >&2; fi\n");
        }
        sb.append("if [ \"$adgod_batch_failed\" -ne 0 ]; then echo '批量清理结束，但有任务失败'; exit 1; fi\n");
        sb.append("echo '===== 全部完成 ====='\n");
        return sb.toString();
    }

    /** 预估模式：只统计，不删除、不修改系统设置；输出 STAT=n|b 供调试/回归预估。 */
    public static String estimateScript(Context c, String[] ids) {
        if (ids == null || ids.length == 0)
            return "echo '没有开启任何清理任务'; echo 'STAT=0|0'";
        StringBuilder sb = new StringBuilder();
        sb.append("echo '===== adgod 预估 (").append(ids.length).append(" 项) ====='\n");
        for (String id : ids) {
            String s = scriptFor(c, id, true);
            if (s != null) sb.append("(\n").append(s).append("\n)\n");
        }
        sb.append("echo '===== 预估完成 ====='\n");
        return sb.toString();
    }

    /** 预编译的统计行匹配器，避免 parseStats 每次重新编译。 */
    private static final Pattern STATS_LINE_PATTERN =
            Pattern.compile("(?m)^[ \\t]*(?:STAT|EST)=([0-9]+)\\|([0-9]+)[ \\t\\r]*$");

    /** 从合并输出中解析 STAT=n|bytes（同时兼容 EST=n|bytes）；只认整行统计标记，累加饱和不溢出。 */
    public static long[] parseStats(String text) {
        long n = 0, b = 0;
        if (text == null) return new long[]{0, 0};
        Matcher m = STATS_LINE_PATTERN.matcher(text);
        while (m.find()) {
            try {
                long dn = Long.parseLong(m.group(1));
                long db = Long.parseLong(m.group(2));
                n = saturatingAdd(n, dn);
                b = saturatingAdd(b, db);
            } catch (Throwable ignored) {}
        }
        return new long[]{n, b};
    }

    // 统计计数与字节均为非负值；UI 累计与解析使用同一溢出边界。
    static long saturatingAdd(long a, long b) {
        return a > Long.MAX_VALUE - b ? Long.MAX_VALUE : a + b;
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
        else if ("f2fs".equals(id)) body = fstrimScript(c);
        else if ("app".equals(id)) body = appCacheScript();
        else if ("system".equals(id)) body = systemCacheScript();
        else if ("wx".equals(id)) body = imScript("微信", new String[]{"com.tencent.mm"}, true);
        else if ("qq".equals(id)) body = imScript("QQ/TIM", new String[]{"com.tencent.mobileqq", "com.tencent.tim"}, false);
        else if ("dy".equals(id)) body = videoScript();
        else if ("dex2".equals(id)) body = dex2Script(c);
        else if ("sjk".equals(id)) body = dbScript(c);
        else if ("guilei".equals(id)) body = sortScript(c, "file_sort.md", "文件归类");
        else if ("mover".equals(id)) body = sortScript(c, "mounter_mover.md", "MounterMover 归档");
        else if ("apkclean".equals(id)) body = apkClean();
        else if ("thumbclean".equals(id)) body = thumbClean();
        else if ("oldfile".equals(id)) body = oldFile(c);
        else if ("dbvacuum".equals(id)) body = dbVacuum();
        else if ("dupscan".equals(id)) body = dupScan(c);
        else if ("bigfiles".equals(id)) body = bigFiles(c);
        else if ("corpse".equals(id)) body = corpseScan();
        else if ("storage".equals(id)) body = storageScan();
        else if ("memtrim".equals(id)) body = memTrimScript();
        else if ("emptydir".equals(id)) body = emptyDirScript();
        else if ("logfiles".equals(id)) body = logFilesScript();
        else if ("cachetop".equals(id)) body = cacheTopScan();
        else if ("apptop".equals(id)) body = appTopScan();
        else if ("brokenlink".equals(id)) body = brokenLinkScan();
        else return null;
        // 逐项授权的任务从通用入口只能分析；真正删除必须走带任务 id 的勾选接口。
        boolean reportOnly = isAnalysisTask(id) || isSelectable(id);
        boolean trash = !estimate && !reportOnly
                && "1".equals(val(cfg(c, "config.md"), "回收站"));
        if (estimate || reportOnly)
            return prelude(false) + "ADGOD_EST=1; ADGOD_TAG='[分析] '; " + body;
        return prelude(trash) + "ADGOD_EST=0; ADGOD_TAG=''; " + body;
    }

    /** 预计算的只读分析任务 id 集合，避免 isAnalysisTask 每次遍历 TASKS。 */
    private static final java.util.Set<String> ANALYSIS_TASK_IDS = new java.util.HashSet<String>();
    static {
        for (String[] task : TASKS) {
            if ("analysis".equals(task[2])) ANALYSIS_TASK_IDS.add(task[0]);
        }
    }

    public static boolean isAnalysisTask(String id) {
        if (id == null) return false;
        return ANALYSIS_TASK_IDS.contains(id);
    }

    private static final java.util.Set<String> TIMEOUT_240_TASK_IDS =
            new java.util.HashSet<String>(java.util.Arrays.asList(
                    "dex2", "f2fs", "sjk", "dupscan", "bigfiles", "corpse", "storage",
                    "oldfile", "dbvacuum", "cachetop", "apptop", "emptydir", "logfiles"));
    private static final java.util.Set<String> TIMEOUT_180_TASK_IDS =
            new java.util.HashSet<String>(java.util.Arrays.asList("app", "system", "guilei", "mover"));

    private static long timeoutFor(String id) {
        if (id == null) return 90000L;
        if (TIMEOUT_240_TASK_IDS.contains(id)) return 240000L;
        if (TIMEOUT_180_TASK_IDS.contains(id)) return 180000L;
        return 90000L;
    }

    // ------------------------------------------------------------- shell 公共片段

    /**
     * 所有任务共用的 POSIX sh 函数。
     * 注意：这里全部是 mksh/toybox 可用的语法，不用 [[ ]]、数组、local。
     */
    /** 重名时生成唯一目标名，配合 mv -n 防止覆盖已有文件或悬空软链接。 */
    private static String uniqueMvFunction() {
        return "adgod_unique_dest() { adgod_mv_dir=$1; adgod_mv_src=$2; adgod_mv_base=${adgod_mv_src##*/}; "
            + "adgod_mv_dest=\"$adgod_mv_dir/$adgod_mv_base\"; "
            + "if [ -e \"$adgod_mv_dest\" ] || [ -L \"$adgod_mv_dest\" ]; then "
            + "[ -n \"${adgod_mv_stamp-}\" ] || adgod_mv_stamp=$(date +%Y%m%d%H%M%S); adgod_mv_seq=0; "
            + "while :; do "
            + "if [ \"$adgod_mv_seq\" = 0 ]; then adgod_mv_dest=\"$adgod_mv_dir/${adgod_mv_stamp}_$adgod_mv_base\"; "
            + "else adgod_mv_dest=\"$adgod_mv_dir/${adgod_mv_stamp}_${adgod_mv_seq}_$adgod_mv_base\"; fi; "
            + "if [ ! -e \"$adgod_mv_dest\" ] && [ ! -L \"$adgod_mv_dest\" ]; then break; fi; "
            + "adgod_mv_seq=$((adgod_mv_seq+1)); "
            + "if [ \"$adgod_mv_seq\" -ge 1000 ]; then adgod_mv_dest=\"\"; break; fi; "
            + "done; fi; ADGOD_MV_DEST=$adgod_mv_dest; }; ";
    }

    /**
     * 显示用路径清洗：截断到首个换行/回车之前。
     * 文件名可以合法包含换行；原始回显会把 "STAT=9|9" 这类行混进任务输出，
     * 被 parseStats 误加进统计，也会拆乱日志行。仅清洗显示，真实删除/恢复路径不变。
     */
    private static String displayShFunction() {
        return "ADGOD_LF='\n'; ADGOD_CR='\r'; export ADGOD_LF ADGOD_CR; "
            + "adgod_sanitize() { ADGOD_DISP=$1; ADGOD_DISP=${ADGOD_DISP%%\"$ADGOD_LF\"*}; "
            + "ADGOD_DISP=${ADGOD_DISP%%\"$ADGOD_CR\"*}; }; "
            + "adgod_disp() { adgod_sanitize \"$1\"; printf '%s\\n' \"$ADGOD_DISP\"; }; ";
    }

    /**
     * 公共 shell 前奏。trash=true 时删除改为移入 /storage/emulated/0/.adgod-trash，
     * 并在应用私有目录记录 Base64 路径索引，设置页可恢复/清空。
     * 回收站模式删除阶段串行执行，避免并行写索引互相覆盖；预估只读不写索引，仍可并行。
     */
    private static String prelude(boolean trash) {
        String trashInit = trash
            ? "ADGOD_TRASH=1; ADGOD_TRASH_DIR='" + SD + "/.adgod-trash'; "
              + "mkdir -p \"$ADGOD_TRASH_DIR\" 2>/dev/null; export ADGOD_TRASH ADGOD_TRASH_DIR; "
            : "ADGOD_TRASH=0; ADGOD_TRASH_DIR=''; export ADGOD_TRASH ADGOD_TRASH_DIR; ";
        return displayShFunction()
            + "ADGOD_EST=${ADGOD_EST:-0}; ADGOD_TAG=${ADGOD_TAG:-}; " + trashInit
            + "ADGOD_WHITE_LIST=''; ADGOD_WHITE_NORM=''; ADGOD_WHITE_NORM_VAR=''; export ADGOD_WHITE_LIST ADGOD_WHITE_NORM ADGOD_WHITE_NORM_VAR; "
            + (trash ? trashShellFunctions() + "adgod_lock_index || exit 1; adgod_unlock_index; " : "")
            + uniqueMvFunction()
            + sizeProbeFunction()
            + tabVar()
            + "adgod_find() { if adgod_pf; then find \"$@\" -printf 'S%s\\t%p\\0' 2>/dev/null; else find \"$@\" -print0 2>/dev/null; fi; }; "
            + "adgod_read_sum() { adgod_n=0; adgod_b=0; while read -r adgod_x adgod_y; do case \"$adgod_x\" in ''|*[!0-9]*) continue;; esac; case \"$adgod_y\" in ''|*[!0-9]*) adgod_y=0;; esac; adgod_n=$((adgod_n+adgod_x)); adgod_b=$((adgod_b+adgod_y)); done < \"$1\" 2>/dev/null; }; "
            + "adgod_sum() { adgod_read_sum \"$1\"; echo \"$adgod_n $adgod_b\"; }; "
            + "adgod_sum1() { adgod_n=0; while read -r adgod_x; do case \"$adgod_x\" in ''|*[!0-9]*) continue;; esac; adgod_n=$((adgod_n+adgod_x)); done; echo \"$adgod_n\"; }; "
            + "adgod_count() { [ -s \"$1\" ] || { echo 0; return 0; }; adgod_c=$(tr -cd '\\000' < \"$1\" 2>/dev/null | wc -c); set -- $adgod_c; echo \"${1:-0}\"; }; "
            + "adgod_rm_list() { adgod_l=$1; adgod_r=$2; [ -s \"$adgod_l\" ] || return 0; "
            +   "adgod_p=''; if [ \"$ADGOD_TRASH\" != 1 ] || [ \"$ADGOD_EST\" = 1 ]; then printf 'x\\n' | xargs -P 1 true >/dev/null 2>&1 && adgod_p='-P 4'; fi; "
            +   "if [ \"$ADGOD_EST\" = 1 ]; then "
            +     "xargs -0 -n 256 $adgod_p sh -c " + q(selectionRecordSplit()
            +       "adgod_n=0; adgod_b=0; for r in \"$@\"; do adgod_rec \"$r\"; [ -f \"$f\" ] || continue; "
            +       SKIP_CASE
            +       "adgod_n=$((adgod_n+1)); adgod_b=$((adgod_b+sz)); done; echo \"$adgod_n $adgod_b\"")
            +     " sh < \"$adgod_l\" >> \"$adgod_r\" 2>/dev/null; return 0; "
            +   "fi; "
            +   "xargs -0 -n 256 $adgod_p sh -c " + q((trash ? trashShellFunctions() : "")
            +     selectionRecordSplit()
            +     "if [ \"$ADGOD_TRASH\" = 1 ] && ! adgod_lock_index; then exit 1; fi; "
            // 非回收站：先筛出可删文件放进位置参数，每个 xargs 批次只调用一次 rm -f；
            // 批量失败（竞态/权限）时逐项回退，缺失项按已删除统计，口径与逐文件一致。
            +     "i=0; adgod_stamp=''; adgod_left=$#; adgod_n=0; adgod_b=0; adgod_szlist=''; "
            +     "while [ \"$adgod_left\" -gt 0 ]; do r=$1; shift; adgod_left=$((adgod_left-1)); adgod_rec \"$r\"; [ -f \"$f\" ] || continue; " + SKIP_CASE
            +     "if [ \"$ADGOD_TRASH\" = 1 ]; then [ -n \"$adgod_stamp\" ] || adgod_stamp=$(date +%Y%m%d%H%M%S); i=$((i+1)); dest=\"$ADGOD_TRASH_DIR/${adgod_stamp}_$$_${i}\"; "
            +       "if adgod_trash_move_locked \"$f\" \"$dest\"; then adgod_n=$((adgod_n+1)); fi; "
            +     "else set -- \"$@\" \"$f\"; adgod_n=$((adgod_n+1)); adgod_b=$((adgod_b+sz)); "
            +       "adgod_szlist=\"$adgod_szlist$sz \"; fi; done; "
            +     "if [ \"$ADGOD_TRASH\" = 1 ]; then adgod_unlock_index; [ \"$adgod_n\" = 0 ] || printf \"%s 0\\n\" \"$adgod_n\"; "
            +     "elif [ \"$adgod_n\" -gt 0 ]; then "
            +       "if rm -f \"$@\" 2>/dev/null; then printf \"%s %s\\n\" \"$adgod_n\" \"$adgod_b\"; "
            +       "else adgod_szleft=$adgod_szlist; for f in \"$@\"; do adgod_sz=${adgod_szleft%% *}; adgod_szleft=${adgod_szleft#* }; "
            +         "if [ ! -e \"$f\" ] && [ ! -L \"$f\" ]; then printf \"1 %s\\n\" \"$adgod_sz\"; "
            +         "elif rm -f \"$f\" 2>/dev/null; then printf \"1 %s\\n\" \"$adgod_sz\"; fi; done; fi; fi")
            +     " sh < \"$adgod_l\" >> \"$adgod_r\" 2>/dev/null; "
            + "}; "
            + "adgod_rmdir_list() { adgod_l=$1; [ -s \"$adgod_l\" ] || { echo 0; return 0; }; "
            +   "if [ \"$ADGOD_EST\" = 1 ]; then adgod_p=''; printf 'x\\n' | xargs -P 1 true >/dev/null 2>&1 && adgod_p='-P 4'; "
            +     "adgod_c=$(xargs -0 -n 256 $adgod_p sh -c 'adgod_n=0; for d in \"$@\"; do f=$d; " + RMDIR_SKIP_CASE + WHITE_SKIP_CASE
            +     "adgod_n=$((adgod_n+1)); done; echo \"$adgod_n\"' sh < \"$adgod_l\" 2>/dev/null | adgod_sum1); set -- $adgod_c; echo \"${1:-0}\"; return 0; fi; "
            // 每个 xargs 批次只调用一次 rmdir；失败（非空/权限）时逐项回退并统计实际已移除项。
            +   "adgod_c=$(xargs -0 -n 256 sh -c 'adgod_rmdir_batch() { [ $# -gt 0 ] || { echo 0; return 0; }; "
            +     "if rmdir \"$@\" 2>/dev/null; then echo \"$#\"; return 0; fi; adgod_ok=0; for adgod_d in \"$@\"; do "
            +     "if [ ! -e \"$adgod_d\" ] && [ ! -L \"$adgod_d\" ]; then adgod_ok=$((adgod_ok+1)); "
            +     "elif rmdir \"$adgod_d\" 2>/dev/null; then adgod_ok=$((adgod_ok+1)); fi; done; echo \"$adgod_ok\"; }; "
            +     "adgod_left=$#; while [ \"$adgod_left\" -gt 0 ]; do d=$1; shift; adgod_left=$((adgod_left-1)); f=$d; " + RMDIR_SKIP_CASE + WHITE_SKIP_CASE
            +     "set -- \"$@\" \"$d\"; done; adgod_rmdir_batch \"$@\"' sh < \"$adgod_l\" 2>/dev/null | adgod_sum1); set -- $adgod_c; echo \"${1:-0}\"; "
            + "}; "
            + "adgod_mv_list() { adgod_l=$1; adgod_d=$2; [ -s \"$adgod_l\" ] || { echo 0; return 0; }; "
            +   "if [ \"$ADGOD_EST\" = 1 ]; then adgod_count \"$adgod_l\"; return 0; fi; "
            +   "adgod_c=$(xargs -0 -n 256 sh -c " + q(uniqueMvFunction()
            +     "dst=$1; shift; adgod_n=0; for f in \"$@\"; do [ -f \"$f\" ] || continue; "
            +     "adgod_unique_dest \"$dst\" \"$f\"; [ -n \"$ADGOD_MV_DEST\" ] || continue; "
            +     "if mv -n \"$f\" \"$ADGOD_MV_DEST\" 2>/dev/null && [ ! -e \"$f\" ] && [ ! -L \"$f\" ] "
            +     "&& { [ -e \"$ADGOD_MV_DEST\" ] || [ -L \"$ADGOD_MV_DEST\" ]; }; then adgod_n=$((adgod_n+1)); fi; done; echo \"$adgod_n\"")
            +     " sh \"$adgod_d\" < \"$adgod_l\" 2>/dev/null | adgod_sum1); set -- $adgod_c; echo \"${1:-0}\"; "
            + "}; ";
    }

    /**
     * 私有编码索引；所有操作通过 flock 串行，进程退出自动释放锁。
     * mksh 可能在执行外部命令时关闭 FD 9。shell 保留它持锁，仅为 flock 复制到 FD 1。
     */
    private static String trashShellFunctions() {
        return displayShFunction()
            + "ADGOD_TRASH_DIR='/storage/emulated/0/.adgod-trash'\n"
            + "ADGOD_INDEX_DIR='/data/data/com.adgod.app/files/.adgod-recycle'\n"
            + "ADGOD_SD='/storage/emulated/0'\n"
            + "ADGOD_TAB='\t'\n"
            + "ADGOD_SAFE_ROOT_KEY=''; ADGOD_SAFE_ROOT_REAL=''; ADGOD_SAFE_PARENT_KEY=''; ADGOD_SAFE_PARENT_REAL=''\n"
            + base64Functions() + "\n"
            + "adgod_path_present() { [ -e \"$1\" ] || [ -L \"$1\" ]; }\n"
            + "adgod_decode_path() {\n"
            + "    adgod_b64_valid \"$1\" || return 1\n"
            + "    ADGOD_DECODED=$(printf '%s' \"$1\" | base64 -d 2>/dev/null && printf '.') || return 1\n"
            + "    ADGOD_DECODED=${ADGOD_DECODED%.}\n"
            + "    [ -n \"$ADGOD_DECODED\" ]\n"
            + "}\n"
            + "adgod_root_for_path() {\n"
            + "    case \"$1\" in\n"
            + "        \"$ADGOD_SD\"/*) ADGOD_PATH_ROOT=$ADGOD_SD;;\n"
            + "        /cache/*) ADGOD_PATH_ROOT=/cache;;\n"
            + "        /data/cache/*) ADGOD_PATH_ROOT=/data/cache;;\n"
            + "        /data/data/*) ADGOD_PATH_ROOT=/data/data;;\n"
            + "        /data/user/0/*) ADGOD_PATH_ROOT=/data/user/0;;\n"
            + "        /data/user_de/0/*) ADGOD_PATH_ROOT=/data/user_de/0;;\n"
            + "        /data/local/tmp/*) ADGOD_PATH_ROOT=/data/local/tmp;;\n"
            + "        /data/log/*) ADGOD_PATH_ROOT=/data/log;;\n"
            + "        /data/tombstones/*) ADGOD_PATH_ROOT=/data/tombstones;;\n"
            + "        /data/anr/*) ADGOD_PATH_ROOT=/data/anr;;\n"
            + "        /data/system/dropbox/*) ADGOD_PATH_ROOT=/data/system/dropbox;;\n"
            + "        *) return 1;;\n"
            + "    esac\n"
            + "}\n"
            + "adgod_parent_safe() {\n"
            + "    adgod_root_for_path \"$1\" || return 1\n"
            + "    adgod_parent=${1%/*}\n"
            + "    while ! adgod_path_present \"$adgod_parent\"; do\n"
            + "        [ \"$adgod_parent\" != \"$ADGOD_PATH_ROOT\" ] && [ -n \"$adgod_parent\" ] || return 1\n"
            + "        adgod_parent=${adgod_parent%/*}\n"
            + "    done\n"
            + "    [ -d \"$adgod_parent\" ] || return 1\n"
            // 批量清理同目录文件时根/父目录不变：缓存上次 readlink -f 结果，失败不写缓存。
            + "    if [ \"$ADGOD_SAFE_ROOT_KEY\" = \"$ADGOD_PATH_ROOT\" ]; then adgod_real_root=$ADGOD_SAFE_ROOT_REAL; else\n"
            + "        adgod_real_root=$(readlink -f \"$ADGOD_PATH_ROOT\" && printf '.') || return 1\n"
            + "        adgod_real_root=${adgod_real_root%.}; adgod_real_root=${adgod_real_root%?}\n"
            + "        [ -n \"$adgod_real_root\" ] || return 1\n"
            + "        ADGOD_SAFE_ROOT_KEY=$ADGOD_PATH_ROOT; ADGOD_SAFE_ROOT_REAL=$adgod_real_root\n"
            + "    fi\n"
            + "    if [ \"$ADGOD_SAFE_PARENT_KEY\" = \"$adgod_parent\" ]; then adgod_real_parent=$ADGOD_SAFE_PARENT_REAL; else\n"
            + "        adgod_real_parent=$(readlink -f \"$adgod_parent\" && printf '.') || return 1\n"
            + "        adgod_real_parent=${adgod_real_parent%.}; adgod_real_parent=${adgod_real_parent%?}\n"
            + "        [ -n \"$adgod_real_parent\" ] || return 1\n"
            + "        ADGOD_SAFE_PARENT_KEY=$adgod_parent; ADGOD_SAFE_PARENT_REAL=$adgod_real_parent\n"
            + "    fi\n"
            + "    case \"$adgod_real_parent\" in \"$adgod_real_root\"|\"$adgod_real_root\"/*) return 0;; *) return 1;; esac\n"
            + "}\n"
            + "adgod_pair_safe() {\n"
            + "    adgod_dest=$1; adgod_orig=$2\n"
            + "    case \"$adgod_dest\" in \"$ADGOD_TRASH_DIR\"/*) ;; *) return 1;; esac\n"
            + "    adgod_leaf=${adgod_dest#\"$ADGOD_TRASH_DIR\"/}\n"
            + "    case \"$adgod_leaf\" in ''|.|..|*/*|index.tsv|.index*|.record*|.decode*) return 1;; esac\n"
            + "    case \"$adgod_orig\" in /*) ;; *) return 1;; esac\n"
            + "    case \"$adgod_orig\" in */) return 1;; esac\n"
            + "    case \"$adgod_orig\" in *'/../'*|*'/./'*|*/..|*/.|*//*|/|\"$ADGOD_SD\"|/data|\"$ADGOD_TRASH_DIR\"|\"$ADGOD_TRASH_DIR\"/*) return 1;; esac\n"
            + "    adgod_root_for_path \"$adgod_orig\"\n"
            + "}\n"
            + "adgod_parse_index_line() {\n"
            + "    adgod_line=$1; ADGOD_PARSED_DEST=''; ADGOD_PARSED_ORIG=''\n"
            + "    ADGOD_PARSED_DEST_B64=''; ADGOD_PARSED_ORIG_B64=''\n"
            + "    case \"$adgod_line\" in\n"
            + "        ADGOD_TRASH_V2\"$ADGOD_TAB\"*)\n"
            + "            adgod_rest=${adgod_line#*\"$ADGOD_TAB\"}; adgod_d64=${adgod_rest%%\"$ADGOD_TAB\"*}\n"
            + "            [ \"$adgod_d64\" != \"$adgod_rest\" ] || return 1\n"
            + "            adgod_o64=${adgod_rest#*\"$ADGOD_TAB\"}\n"
            + "            case \"$adgod_o64\" in *\"$ADGOD_TAB\"*) return 1;; esac\n"
            + "            adgod_decode_path \"$adgod_d64\" || return 1; ADGOD_PARSED_DEST=$ADGOD_DECODED\n"
            + "            adgod_decode_path \"$adgod_o64\" || return 1; ADGOD_PARSED_ORIG=$ADGOD_DECODED\n"
            + "            ADGOD_PARSED_DEST_B64=$adgod_d64; ADGOD_PARSED_ORIG_B64=$adgod_o64;;\n"
            + "        *)\n"
            + "            case \"$adgod_line\" in\n"
            + "                *\"$ADGOD_TAB\"*) ADGOD_PARSED_DEST=${adgod_line%%\"$ADGOD_TAB\"*}; ADGOD_PARSED_ORIG=${adgod_line#*\"$ADGOD_TAB\"};;\n"
            + "                *) return 1;;\n"
            + "            esac\n"
            + "            case \"$ADGOD_PARSED_ORIG\" in *\"$ADGOD_TAB\"*) return 1;; esac;;\n"
            + "    esac\n"
            + "    adgod_pair_safe \"$ADGOD_PARSED_DEST\" \"$ADGOD_PARSED_ORIG\"\n"
            + "}\n"
            + "adgod_write_record() { adgod_pair=$(adgod_b64 \"$1\" && printf '%s' \"$ADGOD_TAB\" && adgod_b64 \"$2\") || return 1; "
            + "case \"$adgod_pair\" in *\"$ADGOD_TAB\"*) ;; *) return 1;; esac; "
            + "adgod_d64_out=${adgod_pair%%\"$ADGOD_TAB\"*}; adgod_o64_out=${adgod_pair#*\"$ADGOD_TAB\"}; "
            + "[ -n \"$adgod_d64_out\" ] && [ -n \"$adgod_o64_out\" ] || return 1; "
            + "printf 'ADGOD_TRASH_V2\\t%s\\t%s\\n' \"$adgod_d64_out\" \"$adgod_o64_out\"; }\n"
            + "adgod_lock_index() {\n"
            + "    [ ! -L \"$ADGOD_INDEX_DIR\" ] && [ ! -L \"$ADGOD_TRASH_DIR\" ] || return 1\n"
            + "    umask 077\n"
            + "    [ -d \"$ADGOD_INDEX_DIR\" ] || mkdir -p \"$ADGOD_INDEX_DIR\" 2>/dev/null || return 1\n"
            + "    [ -d \"$ADGOD_TRASH_DIR\" ] || mkdir -p \"$ADGOD_TRASH_DIR\" 2>/dev/null || return 1\n"
            + "    command -v flock >/dev/null 2>&1 || { echo '缺少 flock，回收站未执行' >&2; return 1; }\n"
            + "    [ ! -L \"$ADGOD_INDEX_DIR/lock\" ] || return 1\n"
            + "    exec 9>>\"$ADGOD_INDEX_DIR/lock\" || return 1\n"
            + "    flock -x 1 >&9 || { exec 9>&-; return 1; }\n"
            + "    ADGOD_INDEX_FILE=\"$ADGOD_INDEX_DIR/index.tsv\"\n"
            + "    if adgod_path_present \"$ADGOD_INDEX_FILE\"; then\n"
            + "        [ -f \"$ADGOD_INDEX_FILE\" ] && [ ! -L \"$ADGOD_INDEX_FILE\" ] || { adgod_unlock_index; return 1; }\n"
            + "    else\n"
            + "        adgod_migration=$(mktemp \"$ADGOD_INDEX_DIR/.index.XXXXXX\") || { adgod_unlock_index; return 1; }\n"
            + "        adgod_legacy=\"$ADGOD_TRASH_DIR/index.tsv\"\n"
            + "        if [ -f \"$adgod_legacy\" ] && [ ! -L \"$adgod_legacy\" ]; then\n"
            + "            adgod_legacy_invalid=0; adgod_legacy_restricted=0\n"
            + "            while IFS= read -r adgod_raw || [ -n \"$adgod_raw\" ]; do\n"
            + "                if adgod_parse_index_line \"$adgod_raw\" && adgod_parent_safe \"$ADGOD_PARSED_ORIG\"; then\n"
            + "                    case \"$ADGOD_PARSED_ORIG\" in \"$ADGOD_SD\"/*)\n"
            + "                        adgod_write_record \"$ADGOD_PARSED_DEST\" \"$ADGOD_PARSED_ORIG\" >> \"$adgod_migration\" || { rm -f \"$adgod_migration\"; adgod_unlock_index; return 1; };;\n"
            + "                        *) adgod_legacy_restricted=$((adgod_legacy_restricted+1));;\n"
            + "                    esac\n"
            + "                else adgod_legacy_invalid=$((adgod_legacy_invalid+1)); fi\n"
            + "            done < \"$adgod_legacy\"\n"
            + "            if [ $((adgod_legacy_invalid+adgod_legacy_restricted)) -gt 0 ]; then echo \"旧索引警告汇总：共 $((adgod_legacy_invalid+adgod_legacy_restricted)) 条（受限原路径 $adgod_legacy_restricted 条，无效记录 $adgod_legacy_invalid 条）；已保留旧索引供手动检查：$adgod_legacy\" >&2; fi\n"
            + "        fi\n"
            + "        mv -f \"$adgod_migration\" \"$ADGOD_INDEX_FILE\" || { rm -f \"$adgod_migration\"; adgod_unlock_index; return 1; }\n"
            + "    fi\n"
            + "}\n"
            + "adgod_unlock_index() { flock -u 1 >&9; exec 9>&-; }\n"
            + "adgod_index_append_locked() {\n"
            + "    # Append the single write-ahead record in place; the index lock serializes writers and\n"
            + "    # the parser rejects malformed partial lines. This avoids copying the whole index\n"
            + "    # on every trashed item.\n"
            + "    adgod_write_record \"$1\" \"$2\" >> \"$ADGOD_INDEX_FILE\"\n"
            + "}\n"
            + "adgod_index_drop_record_locked() {\n"
            + "    adgod_drop_dest=$1; adgod_drop_orig=$2\n"
            + "    adgod_drop_tmp=$(mktemp \"$ADGOD_INDEX_DIR/.index.XXXXXX\") || return 1\n"
            + "    while IFS= read -r adgod_raw || [ -n \"$adgod_raw\" ]; do\n"
            + "        adgod_drop=0\n"
            + "        if adgod_parse_index_line \"$adgod_raw\"; then\n"
            + "            if [ \"$ADGOD_PARSED_DEST\" = \"$adgod_drop_dest\" ] && [ \"$ADGOD_PARSED_ORIG\" = \"$adgod_drop_orig\" ]; then adgod_drop=1; fi\n"
            + "        fi\n"
            + "        if [ \"$adgod_drop\" = 0 ]; then printf '%s\\n' \"$adgod_raw\" >> \"$adgod_drop_tmp\" || { rm -f \"$adgod_drop_tmp\"; return 1; }; fi\n"
            + "    done < \"$ADGOD_INDEX_FILE\"\n"
            + "    mv -f \"$adgod_drop_tmp\" \"$ADGOD_INDEX_FILE\" || { rm -f \"$adgod_drop_tmp\"; return 1; }\n"
            + "}\n"
            + "adgod_trash_move_locked() {\n"
            + "    adgod_src=$1; adgod_target=$2\n"
            + "    adgod_pair_safe \"$adgod_target\" \"$adgod_src\" && adgod_parent_safe \"$adgod_src\" || return 1\n"
            + "    if ! adgod_path_present \"$adgod_src\" || adgod_path_present \"$adgod_target\"; then return 1; fi\n"
            + "    # Write-ahead: an interrupted move never leaves an unindexed recycle object.\n"
            + "    adgod_index_append_locked \"$adgod_target\" \"$adgod_src\" || return 1\n"
            + "    if mv -n \"$adgod_src\" \"$adgod_target\" 2>/dev/null && ! adgod_path_present \"$adgod_src\" && adgod_path_present \"$adgod_target\"; then\n"
            + "        return 0\n"
            + "    fi\n"
            + "    if adgod_path_present \"$adgod_src\" && ! adgod_path_present \"$adgod_target\"; then adgod_index_drop_record_locked \"$adgod_target\" \"$adgod_src\" || true; fi\n"
            + "    return 1\n"
            + "}\n"
            + "adgod_trash_move() {\n"
            + "    adgod_tm_src=$1; adgod_tm_target=$2\n"
            + "    adgod_lock_index || return 1\n"
            + "    adgod_trash_move_locked \"$adgod_tm_src\" \"$adgod_tm_target\"\n"
            + "    adgod_tm_rc=$?\n"
            + "    adgod_unlock_index\n"
            + "    return $adgod_tm_rc\n"
            + "}\n"
            + "adgod_consume_index() {\n"
            + "    adgod_mode=$1; adgod_all=$2; n=0; b=0; adgod_failure=0\n"
            + "    adgod_lock_index || { echo '回收站索引加锁失败' >&2; return 1; }\n"
            + "    adgod_next=$(mktemp \"$ADGOD_INDEX_DIR/.index.XXXXXX\") || { adgod_unlock_index; return 1; }\n"
            + "    while IFS= read -r adgod_raw || [ -n \"$adgod_raw\" ]; do\n"
            + "        adgod_keep=1\n"
            + "        if adgod_parse_index_line \"$adgod_raw\"; then\n"
            + "            dest=$ADGOD_PARSED_DEST; orig=$ADGOD_PARSED_ORIG\n"
            + "            adgod_take=0\n"
            + "            if [ \"$adgod_all\" = 1 ]; then adgod_take=1\n"
            + "            else adgod_db64=$ADGOD_PARSED_DEST_B64; adgod_ob64=$ADGOD_PARSED_ORIG_B64\n"
            + "                [ -n \"$adgod_db64\" ] || adgod_db64=$(adgod_b64 \"$dest\") || adgod_db64=''\n"
            + "                [ -n \"$adgod_ob64\" ] || adgod_ob64=$(adgod_b64 \"$orig\") || adgod_ob64=''\n"
            + "                adgod_key=\"$adgod_db64$ADGOD_TAB$adgod_ob64\"\n"
            + "                adgod_selected \"$adgod_key\" && adgod_take=1\n"
            + "            fi\n"
            + "            if [ \"$adgod_take\" = 1 ]; then\n"
            + "                if ! adgod_path_present \"$dest\"; then adgod_sanitize \"$orig\"; echo \"跳过（回收站对象不存在）$ADGOD_DISP\" >&2\n"
            + "                elif [ \"$adgod_mode\" = restore ]; then\n"
            + "                    if adgod_path_present \"$orig\"; then adgod_sanitize \"$orig\"; echo \"跳过（原位置已有文件）$ADGOD_DISP\"\n"
            + "                    elif adgod_parent_safe \"$orig\" && mkdir -p \"${orig%/*}\" 2>/dev/null && adgod_parent_safe \"$orig\" && mv -n \"$dest\" \"$orig\" 2>/dev/null && ! adgod_path_present \"$dest\" && adgod_path_present \"$orig\"; then\n"
            + "                        n=$((n+1)); adgod_keep=0; adgod_sanitize \"$orig\"; echo \"已恢复 $ADGOD_DISP\"\n"
            + "                    else adgod_failure=1; adgod_sanitize \"$orig\"; echo \"恢复失败，索引已保留 $ADGOD_DISP\" >&2; fi\n"
            + "                else\n"
                                + "                    adgod_du=$(du -sb \"$dest\" 2>/dev/null) || adgod_du=''; adgod_sz=${adgod_du%%[!0-9]*}; case \"$adgod_sz\" in ''|*[!0-9]*) adgod_sz=0;; esac\n"
            + "                    if rm -rf \"$dest\" 2>/dev/null && ! adgod_path_present \"$dest\"; then\n"
            + "                        n=$((n+1)); b=$((b+adgod_sz)); adgod_keep=0; adgod_sanitize \"$orig\"; echo \"已永久删除 $ADGOD_DISP\"\n"
            + "                    else adgod_failure=1; adgod_sanitize \"$orig\"; echo \"删除失败，索引已保留 $ADGOD_DISP\" >&2; fi\n"
            + "                fi\n"
            + "            fi\n"
            + "        fi\n"
            + "        if [ \"$adgod_keep\" = 1 ]; then\n"
            + "            printf '%s\\n' \"$adgod_raw\" >> \"$adgod_next\" || { rm -f \"$adgod_next\"; adgod_unlock_index; return 1; }\n"
            + "        fi\n"
            + "    done < \"$ADGOD_INDEX_FILE\"\n"
            + "    if ! mv -f \"$adgod_next\" \"$ADGOD_INDEX_FILE\"; then\n"
            + "        rm -f \"$adgod_next\"; adgod_unlock_index; echo '索引提交失败，旧索引已保留' >&2; return 1\n"
            + "    fi\n"
            + "    adgod_unlock_index\n"
            + "    echo \"处理 $n 项\"; echo \"STAT=$n|$b\"\n"
            + "    [ \"$adgod_failure\" = 0 ]\n"
            + "}\n";
    }

    /** 规则垃圾的所有候选统一经过白名单；同时比较词法路径与解析链接后的路径。 */
    private static final String WHITE_SKIP_CASE =
            "if [ -n \"$ADGOD_WHITE_LIST\" ]; then [ -r \"$ADGOD_WHITE_LIST\" ] || continue; "
          // 空白名单文件没有保护项，省去逐候选的大小写归一化与父目录 realpath 解析。
          + "if [ -s \"$ADGOD_WHITE_LIST\" ]; then "
          + "case \"$f\" in *[ABCDEFGHIJKLMNOPQRSTUVWXYZ]*) adgod_fp=$(printf \"%s.\" \"$f\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_fp=${adgod_fp%.};; *) adgod_fp=$f;; esac; "
          // 同目录批量候选缓存父目录 realpath；非符号链接文件直接用父目录 realpath + 文件名。
          + "adgod_fdir=${f%/*}; [ -n \"$adgod_fdir\" ] || adgod_fdir=/; [ \"$adgod_fdir\" != \"$f\" ] || adgod_fdir=.; "
          + "if [ \"$adgod_fdir\" = \"${ADGOD_WF_KEY-}\" ]; then adgod_freal=$ADGOD_WF_REAL; else "
          + "adgod_freal=$(readlink -f \"$adgod_fdir\" 2>/dev/null && printf '.'); "
          + "if [ -n \"$adgod_freal\" ]; then adgod_freal=${adgod_freal%.}; adgod_freal=${adgod_freal%?}; "
          + "ADGOD_WF_KEY=$adgod_fdir; ADGOD_WF_REAL=$adgod_freal; else adgod_freal=''; fi; fi; "
          + "if [ -z \"$adgod_freal\" ]; then adgod_fc=$f; elif [ -L \"$f\" ]; then "
          + "adgod_fc=$(readlink -f \"$f\" 2>/dev/null && printf '.'); "
          + "if [ -n \"$adgod_fc\" ]; then adgod_fc=${adgod_fc%.}; adgod_fc=${adgod_fc%?}; else adgod_fc=$f; fi; "
          + "elif [ \"$adgod_freal\" = / ]; then adgod_fc=\"/${f##*/}\"; else adgod_fc=\"$adgod_freal/${f##*/}\"; fi; "
          + "if [ \"$adgod_fc\" = \"$f\" ]; then adgod_fc=$adgod_fp; else "
          + "case \"$adgod_fc\" in *[ABCDEFGHIJKLMNOPQRSTUVWXYZ]*) adgod_fc=$(printf \"%s.\" \"$adgod_fc\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_fc=${adgod_fc%.};; esac; fi; "
          + "adgod_ws=0; "
          // 预计算白名单优先放在导出变量里：候选检查直接做参数切片，
          // 不再为每个候选重新 open/read 白名单文件；过大时退回文件循环。
          + "if [ -n \"$ADGOD_WHITE_NORM_VAR\" ] && [ -n \"$ADGOD_LF\" ]; then adgod_wlf=$ADGOD_WHITE_NORM_VAR; "
          + "while [ -n \"$adgod_wlf\" ]; do case \"$adgod_wlf\" in *\"$ADGOD_LF\"*) "
          + "adgod_protected=${adgod_wlf%%\"$ADGOD_LF\"*}; adgod_wlf=${adgod_wlf#*\"$ADGOD_LF\"};; "
          + "*) adgod_protected=$adgod_wlf; adgod_wlf='';; esac; "
          + "[ -n \"$adgod_protected\" ] || continue; "
          + "case \"$adgod_protected\" in /) adgod_ws=1;; *) for adgod_check in \"$adgod_fp\" \"$adgod_fc\"; do "
          + "case \"$adgod_check\" in \"$adgod_protected\"|\"$adgod_protected\"/*) adgod_ws=1;; esac; done;; esac; "
          + "[ \"$adgod_ws\" = 1 ] && break; done; "
          + "elif [ -n \"$ADGOD_WHITE_NORM\" ] && [ -r \"$ADGOD_WHITE_NORM\" ]; then "
          + "while IFS= read -r adgod_protected; do [ -n \"$adgod_protected\" ] || continue; "
          + "case \"$adgod_protected\" in /) adgod_ws=1;; *) for adgod_check in \"$adgod_fp\" \"$adgod_fc\"; do "
          + "case \"$adgod_check\" in \"$adgod_protected\"|\"$adgod_protected\"/*) adgod_ws=1;; esac; done;; esac; "
          + "[ \"$adgod_ws\" = 1 ] && break; done < \"$ADGOD_WHITE_NORM\"; "
          + "else "
          + "while IFS= read -r adgod_w; do [ -n \"$adgod_w\" ] || continue; "
          + "adgod_wc=$(readlink -f \"$adgod_w\" 2>/dev/null && printf \".\"); "
          + "if [ -n \"$adgod_wc\" ]; then adgod_wc=${adgod_wc%.}; adgod_wc=${adgod_wc%?}; else adgod_wc=$adgod_w; fi; "
          + "case \"$adgod_w\" in *[ABCDEFGHIJKLMNOPQRSTUVWXYZ]*) adgod_w=$(printf \"%s.\" \"$adgod_w\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_w=${adgod_w%.};; esac; "
          + "case \"$adgod_wc\" in *[ABCDEFGHIJKLMNOPQRSTUVWXYZ]*) adgod_wc=$(printf \"%s.\" \"$adgod_wc\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_wc=${adgod_wc%.};; esac; "
          + "for adgod_check in \"$adgod_fp\" \"$adgod_fc\"; do for adgod_protected in \"$adgod_w\" \"$adgod_wc\"; do "
          + "case \"$adgod_protected\" in /) adgod_ws=1;; *) case \"$adgod_check\" in \"$adgod_protected\"|\"$adgod_protected\"/*) adgod_ws=1;; esac;; esac; "
          + "done; done; [ \"$adgod_ws\" = 1 ] && break; done < \"$ADGOD_WHITE_LIST\"; fi; "
          + "[ \"$adgod_ws\" = 1 ] && continue; fi; fi; ";

    /** 空目录清理统一保护：回收站、Syncthing 标记目录、Android 17 媒体回收站（含子树）。 */
    private static final String RMDIR_SKIP_CASE =
            "case \"$d\" in */.adgod-trash|*/.adgod-trash/*|*/.stfolder|*/.stfolder/*"
          + "|*/.trash-storage|*/.trash-storage/*) continue;; esac; ";

    /** 统一跳过：数据库/偏好设置/相册媒体（.thumbnails 例外放行）。 */
    private static final String SKIP_CASE =
            "case \"$f\" in */.nomedia|.nomedia) continue;; esac; "
          + "case \"$f\" in *.db|*.db-wal|*.db-shm|*.db-journal|*.sqlite|*.sqlite3|*.sqlite-wal|*.sqlite-shm) continue;; esac; "
          + "case \"$f\" in */databases/*|*/shared_prefs/*) continue;; esac; "
          + "case \"$f\" in */DCIM/.thumbnails/*|*/Pictures/.thumbnails/*) ;; "
          + "/storage/emulated/0/DCIM/*|/storage/emulated/0/Pictures/*|/storage/emulated/0/Movies/*|/storage/emulated/0/Music/*) continue;; esac; "
          + "case \"$f\" in */.adgod-trash|*/.adgod-trash/*) continue;; esac; "
          + WHITE_SKIP_CASE;

    private static String head(String label) {
        return "echo \"== ${ADGOD_TAG}" + label + " ==\"; n=0; b=0; ";
    }

    private static String tmpInit() {
        return "T=/data/local/tmp/.adgod.$$; mkdir -p \"$T\" 2>/dev/null || T=/tmp/.adgod.$$; "
             + "L=\"$T/lst\"; R=\"$T/res\"; L2=\"$T/lst2\"; : > \"$L\"; : > \"$R\"; ";
    }

    private static String tailFiles() {
        return "adgod_read_sum \"$R\"; n=$adgod_n; b=$adgod_b; rm -rf \"$T\"; "
             + "echo \"清理 $n 个文件, $b 字节\"; echo \"STAT=$n|$b\"";
    }

    /**
     * `find -printf` 能力探测（结果缓存进环境变量，每个脚本只探测一次）。
     * Android toybox（toys/posix/find.c:598-661）与 GNU 都支持 %s/%p；不支持时退回
     * 逐文件 stat。不能用 find 的退出码判断能力：只要有子目录不可读，find 也会非零退出。
     */
    private static String sizeProbeFunction() {
        return "adgod_pf() { if [ -z \"${ADGOD_PF:-}\" ]; then ADGOD_PF=0; "
             + "find / -maxdepth 0 -printf '%s\\t%p\\n' >/dev/null 2>&1 && ADGOD_PF=1; export ADGOD_PF; fi; "
             + "[ \"$ADGOD_PF\" = 1 ]; }; ";
    }

    /**
     * 收集 `大小<TAB>路径` 行。
     * 支持 `find -printf` 时一次 find 直接输出，省掉“每文件一个 stat 子进程”；
     * 否则退回 -print0 + 逐文件 stat，口径相同（非数字/取不到大小即跳过）。
     * 只报告分支沿用旧的换行/TAB 分隔展示格式，不保证特殊文件名完整展示；
     * 需要严格保留换行文件名的勾选协议路径不走这里（见 selectionWorker 的 Base64 记录）。
     */
    private static String collectSizes(String findArgs, String outFile) {
        // 回退分支用自己的临时文件，不复用 $L：调用方之后还可能用 $L 装候选清单。
        return "if adgod_pf; then find " + findArgs + " -printf '%s\\t%p\\n' > \"" + outFile + "\" 2>/dev/null; "
             + "else : > \"" + outFile + "\"; find " + findArgs + " -print0 2>/dev/null > \"$T/psz\"; "
             + "xargs -0 -n 256 sh -c 'for f in \"$@\"; do s=$(stat -c %s \"$f\" 2>/dev/null); "
             + "case \"$s\" in \"\"|*[!0-9]*) continue;; esac; printf \"%s\\t%s\\n\" \"$s\" \"$f\"; done' sh < \"$T/psz\" 2>/dev/null >> \"" + outFile + "\"; fi; ";
    }

    /**
     * 从按大小排序的 `$T/sized.n` 只保留出现至少两次的大小组，写入 `$T/cand`。
     * 与旧 awk 单次相邻分组等价（首次遇到组内第二行时补印首行），全程在 shell 内完成，
     * 少启动一次 awk；用 `adgod_cur` 保留整行，路径字段不被重新拼接。
     */
    private static String groupSizesScript() {
        return tabVar()
            + ": > \"$T/cand\"; adgod_p=''; adgod_b=''; adgod_s=0; "
            + "while IFS= read -r adgod_cur || [ -n \"$adgod_cur\" ]; do "
            + "adgod_sz=${adgod_cur%%\"$ADGOD_TAB\"*}; "
            + "if [ \"$adgod_sz\" = \"$adgod_p\" ]; then "
            + "if [ \"$adgod_s\" = 0 ]; then printf '%s\\n' \"$adgod_b\"; adgod_s=1; fi; "
            + "printf '%s\\n' \"$adgod_cur\"; "
            + "else adgod_p=$adgod_sz; adgod_b=$adgod_cur; adgod_s=0; fi; "
            + "done < \"$T/sized.n\" > \"$T/cand\"; ";
    }

    /**
     * 同大小候选的 4 路并行哈希。
     *
     * 串行 while-read 逐文件哈希时，每个候选要 fork 多个子进程（哈希、解码、截取），
     * 在大批同尺寸文件（连拍、聊天图）上是重复扫描的主要耗时。这里 4 个后台 worker
     * 各自顺序读一遍候选表，只处理「行号 % 4 == 分片号」的行，wait 后合并再排序：
     * 输出仍按哈希排序，与串行版保持分组顺序；最多 4 个文件同时哈希，
     * 不按候选数创建进程，也不把全表读进 shell 内存。
     *
     * 两点必须注意：
     *  - IFS 用预置的 ADGOD_TAB，不写 `IFS=$(printf '\t')`：后者在 while 条件里
     *    每读一行都会起一个命令替换子进程，候选多时等于给每个文件加一次 fork。
     *  - 不再先分流到 chunk 文件：那要额外一轮逐行 printf + open/close，且多一次
     *    候选表的串行写；4 个 worker 各读一遍小文件更便宜。
     * 逐 PID wait 检查退出码；解码、哈希或写入失败时拒绝整批结果。
     * 不带 PID 的 wait 返回值不能代表全部 worker 成功。
     */
    private static String hashShards(String candFile, String readVars, String workerBody) {
        return tabVar()
            + "for k in 0 1 2 3; do : > \"$T/hashed.$k\" || exit 1; done; adgod_pids=''; "
            + "trap 'kill $adgod_pids 2>/dev/null; wait; exit 1' HUP INT TERM; "
            + "for k in 0 1 2 3; do ( i=0; while IFS=\"$ADGOD_TAB\" read -r " + readVars
            + "; do i=$((i+1)); [ $((i%4)) -eq \"$k\" ] || continue; " + workerBody
            + "done < \"" + candFile + "\"; exit 0 ) & adgod_pids=\"$adgod_pids $!\"; done; "
            + "adgod_hash_failed=0; for adgod_pid in $adgod_pids; do wait \"$adgod_pid\" || adgod_hash_failed=1; done; "
            + "trap 'exit 1' HUP INT TERM; [ \"$adgod_hash_failed\" = 0 ] || exit 1; "
            // 四个分片直接交给一次多文件 sort（省掉逐个 cat 拼接与中间文件）。
            + "sort \"$T/hashed.0\" \"$T/hashed.1\" \"$T/hashed.2\" \"$T/hashed.3\" > \"$T/hsorted\" || exit 1; ";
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
        junk.add("/data/local/tmp/adgod_*");

        List<String> white = new ArrayList<String>();
        for (String entry : readList(cfg(c, "whitelist.md"))) {
            String normalized = normalizeWhitePath(entry);
            if (normalized != null && !white.contains(normalized)) white.add(normalized);
        }
        // 白名单优先：内置项与黑名单项一视同仁（宁可少删，不越界）
        for (int i = junk.size() - 1; i >= 0; i--) {
            String d = junk.get(i);
            if (isWhite(white, d) && !d.startsWith("/data/local/tmp/")) junk.remove(i);
        }
        List<String> extra = readList(cfg(c, "blacklist.md"));
        for (String e : extra) {
            if (!safeJunkPath(e)) continue;
            if (e.indexOf('*') >= 0 || e.indexOf('?') >= 0) {
                if (!safeGlobPath(e)) continue;
            }
            if (isWhite(white, e)) continue;
            if (!junk.contains(e)) junk.add(e);
        }
        // 互为祖先/后代的非 glob 根只保留祖先，避免预估模式把同一文件计数两次。
        // 该去重同时用于文件扫描与空目录阶段（祖先根遍历已覆盖后代）。
        List<String> filtered = new ArrayList<String>(junk);
        for (int i = filtered.size() - 1; i >= 0; i--) {
            String d = filtered.get(i);
            if (d.indexOf('*') >= 0 || d.indexOf('?') >= 0) continue;
            for (int j = 0; j < filtered.size(); j++) {
                if (i == j) continue;
                String e = filtered.get(j);
                if (e.indexOf('*') >= 0 || e.indexOf('?') >= 0) continue;
                if (d.startsWith(e.endsWith("/") ? e : e + "/")) { filtered.remove(i); break; }
            }
        }
        // 空目录阶段使用去重后的完整根；文件扫描剔除已被 Android/data 缓存广扫覆盖的显式根。
        List<String> emptyRoots = filtered;
        List<String> fileJunk = new ArrayList<String>();
        for (String d : filtered) {
            boolean glob = d.indexOf('*') >= 0 || d.indexOf('?') >= 0;
            if (!glob && androidDataCacheCovered(d)) continue;
            fileJunk.add(d);
        }
        junk = fileJunk;

        StringBuilder sb = new StringBuilder();
        sb.append(head("规则垃圾清理")).append(tmpInit()).append("d2=0; : > \"$T/white\"; ");
        // 白名单条目合并为一次 printf 写入：每条目不再单独开关一次目标文件。
        StringBuilder whiteArgs = new StringBuilder();
        for (String w : white) {
            if (w.startsWith("/") && w.indexOf('\0') < 0) {
                whiteArgs.append(' ').append(q(w));
            }
        }
        if (whiteArgs.length() > 0) {
            sb.append("printf '%s\\n'").append(whiteArgs).append(" >> \"$T/white\"; ");
        }
        sb.append(": > \"$T/white.lc\"; while IFS= read -r adgod_w; do [ -n \"$adgod_w\" ] || continue; ");
        sb.append("case \"$adgod_w\" in *[ABCDEFGHIJKLMNOPQRSTUVWXYZ]*) adgod_wl=$(printf \"%s.\" \"$adgod_w\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_wl=${adgod_wl%.};; *) adgod_wl=$adgod_w;; esac; printf \"%s\\n\" \"$adgod_wl\" >> \"$T/white.lc\"; ");
        sb.append("adgod_wc=$(readlink -f \"$adgod_w\" 2>/dev/null && printf \".\"); if [ -n \"$adgod_wc\" ]; then adgod_wc=${adgod_wc%.}; adgod_wc=${adgod_wc%?}; else adgod_wc=$adgod_w; fi; ");
        sb.append("case \"$adgod_wc\" in *[ABCDEFGHIJKLMNOPQRSTUVWXYZ]*) adgod_wc=$(printf \"%s.\" \"$adgod_wc\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_wc=${adgod_wc%.};; esac; [ \"$adgod_wc\" = \"$adgod_wl\" ] || printf \"%s\\n\" \"$adgod_wc\" >> \"$T/white.lc\"; done < \"$T/white\"; ");
        sb.append("adgod_wlv=''; adgod_wlv_ok=1; while IFS= read -r adgod_w || [ -n \"$adgod_w\" ]; do ");
        sb.append("[ -n \"$adgod_w\" ] || continue; ");
        // 白名单过大时不导出到环境变量，退回逐候选读文件，避免超出环境变量长度限制。
        sb.append("if [ \"$adgod_wlv_ok\" = 1 ] && [ ${#adgod_wlv} -le 8192 ]; then adgod_wlv=\"$adgod_wlv$adgod_w$ADGOD_LF\"; ");
        sb.append("else adgod_wlv=''; adgod_wlv_ok=0; fi; done < \"$T/white.lc\"; ");
        sb.append("ADGOD_WHITE_LIST=\"$T/white\"; ADGOD_WHITE_NORM=\"$T/white.lc\"; ADGOD_WHITE_NORM_VAR=\"$adgod_wlv\"; ");
        sb.append("export ADGOD_WHITE_LIST ADGOD_WHITE_NORM ADGOD_WHITE_NORM_VAR; ");
        // 全部根合并为一次 find 的多个路径参数（SD Maid SystemCrawler：共享区域只走一遍）：
        // 目录根被遍历；文件根自身匹配 -type f（与旧 -maxdepth 0 回退一致）；缺失根只打印
        // stderr（已丢弃）并继续其余路径——toybox find 对每个路径独立 dirtree_flagread。
        // glob 根不加引号，由 shell 在 find 启动前展开；未匹配时字面量传入仅产生抑制的错误。
        List<String> roots = new ArrayList<String>();
        StringBuilder findArgs = new StringBuilder();
        for (String d : junk) {
            boolean glob = d.indexOf('*') >= 0 || d.indexOf('?') >= 0;
            if (glob) findArgs.append(d).append(" ");
            else {
                roots.add(d);
                findArgs.append(q(d)).append(" ");
            }
        }
        sb.append("adgod_find ").append(findArgs).append("-type f >> \"$L\"; ");
        // Android/data 下所有外部 cache（规则垃圾的核心项之一）：两次循环 find 合并为
        // 一次 find 的两个 glob 路径。-mindepth 1 排除名为 cache 的普通文件根，
        // 等价于旧 [ -d ] 过滤（目录根子项深度 ≥1 不受影响）。
        sb.append("adgod_find ").append(q(SD + "/Android/data")).append("/*/cache ")
          .append(q(SD + "/Android/data")).append("/*/files/cache ")
          .append("-mindepth 1 -type f >> \"$L\"; ");
        sb.append("adgod_rm_list \"$L\" \"$R\"; ");

        // 清理垃圾目录里的空子目录（保留根目录本身）：全部根一次 find + 一次 rmdir_list。
        // 文件根起点深度 0 被 -mindepth 1 排除，等价于旧 [ -d ] 过滤；glob 根不参与
        //（与旧行为一致）。重叠根产生的重复条目在实际删除时被 rmdir 失败天然去重，
        // 预估口径与旧逐根遍历相同（同样逐条计数）。
        List<String> emptyRootsArgs = new ArrayList<String>();
        for (String d : emptyRoots) {
            if (d.indexOf('*') >= 0 || d.indexOf('?') >= 0) continue;
            emptyRootsArgs.add(d);
        }
        if (!emptyRootsArgs.isEmpty()) {
            sb.append(": > \"$L2\"; find ");
            for (String d : emptyRootsArgs) sb.append(q(d)).append(" ");
            sb.append("-depth -mindepth 1 -type d -empty -print0 > \"$L2\" 2>/dev/null; ");
            sb.append("c=$(adgod_rmdir_list \"$L2\"); d2=$((d2+c)); ");
        }
        sb.append("adgod_read_sum \"$R\"; n=$adgod_n; b=$adgod_b; n=$((n+d2)); rm -rf \"$T\"; ");
        sb.append("echo \"清理 $n 项, $b 字节\"; echo \"STAT=$n|$b\"");
        return sb.toString();
    }

    // ------------------------------------------------------------- 2) scan

    private static final String SCAN_EXPR =
            "\\( -name '*.tmp' -o -name '*.temp' -o -name '*.swp' -o -name '*.swo' "
          + "-o -name '*.log' -o -name '*~' -o -name '.DS_Store' -o -name '*.part' "
          + "-o -name '*.crdownload' -o \\( -size -4096c -mtime +1 \\) \\) ! -path '*/.adgod.*' ";

    private static String scanScript() {
        StringBuilder sb = new StringBuilder();
        sb.append(head("碎片文件清理")).append(tmpInit());
        // 公共目录合并为一次 find：缺失目录只打印 stderr 并继续其余路径；
        // -maxdepth/-mindepth 深度按各路径根独立计算（toybox find 语义），谓词对每个
        // 路径一致。-mindepth 1 排除同名普通文件根，等价于旧 [ -d ] 过滤。
        sb.append("adgod_find ");
        for (String d : COMMON_SCAN_DIRS) sb.append(q(d)).append(" ");
        sb.append("-mindepth 1 -maxdepth 4 -type f ").append(SCAN_EXPR).append(">> \"$L\"; ");
        sb.append("[ -d ").append(q(SD + "/Android/data")).append(" ] && adgod_find ").append(q(SD + "/Android/data"))
          .append(" -maxdepth 5 -type f -path '*/cache/*' ").append(SCAN_EXPR).append(">> \"$L\"; ");
        sb.append("adgod_rm_list \"$L\" \"$R\"; ").append(tailFiles());
        return sb.toString();
    }

    // ------------------------------------------------------------- 3) empty

    private static String emptyScript() {
        StringBuilder sb = new StringBuilder();
        sb.append(head("空文件清理")).append(tmpInit()).append("d2=0; ");
        // 文件阶段：公共目录合并为一次 find（缺失目录报 stderr 后继续其余路径），
        // -mindepth 1 排除同名普通文件根，等价于旧 [ -d ] 过滤。
        sb.append("adgod_find ");
        for (String d : COMMON_SCAN_DIRS) sb.append(q(d)).append(" ");
        sb.append("-mindepth 1 -type f -empty ! -name '.nomedia' ! -path '*/.adgod.*' >> \"$L\"; ");
        sb.append("[ -d ").append(q(SD + "/Android/data")).append(" ] && adgod_find ").append(q(SD + "/Android/data"))
          .append(" -maxdepth 5 -type f -empty ! -name '.nomedia' ! -path '*/.adgod.*' -path '*/cache/*' >> \"$L\"; ");
        sb.append("adgod_rm_list \"$L\" \"$R\"; ");

        // 空目录阶段：公共目录与 Android/data 缓存合并为一次 find + 一次 rmdir_list。
        // 谓词：不在 Android/data 下的空目录全收；Android/data 下仅收 */cache/* 子树。
        // 公共扫描根不含 Android/data，因此单个 -path 判断不会误伤公共根候选。
        sb.append(": > \"$L2\"; find ");
        for (String d : COMMON_SCAN_DIRS) sb.append(q(d)).append(" ");
        sb.append(q(SD + "/Android/data"));
        sb.append(" -depth -mindepth 1 -type d -empty \\( ! -path '*/Android/data/*' -o -path '*/cache/*' \\) -print0 > \"$L2\" 2>/dev/null; ");
        sb.append("c=$(adgod_rmdir_list \"$L2\"); d2=$((d2+c)); ");
        sb.append("adgod_read_sum \"$R\"; n=$adgod_n; b=$adgod_b; rm -rf \"$T\"; ");
        sb.append("echo \"删除空文件 $((n)) 个, 空目录 $d2 个\"; echo \"STAT=$((n+d2))|$b\"");
        return sb.toString();
    }

    // ------------------------------------------------------------- 4) logcat

    private static String logcatScript() {
        StringBuilder sb = new StringBuilder();
        sb.append(head("日志缓存清理")).append(tmpInit());
        sb.append(LOG_FIND);
        String[] crash = {"/data/tombstones", "/data/anr", "/data/system/dropbox"};
        sb.append("adgod_find ");
        for (String d : crash) sb.append(q(d)).append(" ");
        sb.append("-mindepth 1 -type f >> \"$L\"; ");
        sb.append(TMP_LOG_FIND);
        sb.append("adgod_rm_list \"$L\" \"$R\"; ");
        sb.append("bn=0; if [ \"$ADGOD_EST\" != 1 ]; then ");
        sb.append("for lb in main system radio events kernel crash default; do logcat -c -b \"$lb\" >/dev/null 2>&1 && bn=$((bn+1)); done; ");
        sb.append("logcat -c >/dev/null 2>&1 && bn=$((bn+1)); fi; ");
        sb.append("adgod_read_sum \"$R\"; n=$adgod_n; b=$adgod_b; n=$((n+bn)); rm -rf \"$T\"; ");
        sb.append("echo \"清理日志文件 $((n-bn)) 个, 清空缓冲区 $bn 个, $b 字节\"; echo \"STAT=$n|$b\"");
        return sb.toString();
    }

    // ------------------------------------------------------------- 5) f2fs

    private static String fstrimScript(Context c) {
        String cfg = cfg(c, "config.md");
        int dirtyLimit = valInt(cfg, "脏段完成阈值", 100);
        StringBuilder sb = new StringBuilder();
        sb.append(head("脏块整理"));
        sb.append("if [ \"$ADGOD_EST\" = 1 ]; then echo '预估：TRIM/GC 不产生可统计文件'; echo 'STAT=0|0'; else ");
        // 脏段低于阈值时跳过 GC，避免无意义的写放大；读不到 sysfs 则照常执行
        sb.append("dirty=''; for f in /sys/fs/f2fs/*/dirty_segments; do [ -r \"$f\" ] && { read -r dirty < \"$f\" 2>/dev/null || dirty=''; } && [ -n \"$dirty\" ] && break; done; ");
        sb.append("case \"$dirty\" in ''|*[!0-9]*) dirty='';; esac; ");
        sb.append("if [ -n \"$dirty\" ] && [ \"$dirty\" -lt ").append(dirtyLimit)
          .append(" ]; then echo \"脏段 $dirty 低于阈值 ").append(dirtyLimit)
          .append("，跳过 GC\"; echo 'STAT=0|0'; else ");
        sb.append("sync 2>/dev/null; ok=0; ");
        sb.append("if command -v f2fs_io >/dev/null 2>&1; then ");
        sb.append("f2fs_io gc /data >/dev/null 2>&1 && ok=1; ");
        sb.append("[ \"$ok\" = 0 ] && f2fs_io fstrim /data >/dev/null 2>&1 && ok=1; fi; ");
        sb.append("if [ \"$ok\" = 0 ] && command -v fstrim >/dev/null 2>&1; then fstrim -v /data 2>/dev/null && ok=1; fi; ");
        sb.append("if [ \"$ok\" = 0 ] && command -v fallocate >/dev/null 2>&1; then ");
        sb.append("if fallocate -l 33554432 /data/local/tmp/.adgod_gc.$$ 2>/dev/null; then sync 2>/dev/null; ");
        sb.append("fallocate -p -o 0 -l 33554432 /data/local/tmp/.adgod_gc.$$ 2>/dev/null; rm -f /data/local/tmp/.adgod_gc.$$; ok=1; fi; fi; ");
        sb.append("if [ \"$ok\" = 1 ]; then echo '已触发 F2FS GC/TRIM'; else echo '设备不支持在线 TRIM/GC，已跳过'; fi; ");
        sb.append("echo 'STAT=0|0'; fi; fi");
        return sb.toString();
    }

    // ------------------------------------------------------------- 6) app

    private static String appCacheScript() {
        StringBuilder sb = new StringBuilder();
        sb.append(head("应用缓存清理")).append(tmpInit());
        sb.append("PK=\"$T/pkgs\"; pm list packages -3 2>/dev/null > \"$PK\"; ");
        sb.append(APP_DATA_BASES);
        sb.append(": > \"$L\"; adgod_dirs=''; ");
        sb.append("for base in $bases; do [ -d \"$base\" ] || continue; ");
        sb.append("if [ ! -s \"$PK\" ]; then ls -1 \"$base\" 2>/dev/null > \"$PK\"; fi; ");
        sb.append("while IFS= read -r p; do [ -n \"$p\" ] || continue; p=${p#package:}; ");
        sb.append("case \"$p\" in *\"$ADGOD_CR\") p=${p%?};; esac; ");
        sb.append("case \"$p\" in com.adgod.app) continue;; esac; ");
        // 包名只含 [A-Za-z0-9_.]，不含 IFS 字符；非此字符集的行跳过，保证下面
        // find $adgod_dirs 无引号展开按词切分安全（有意为之：数百包各 2 次 find
        // 与逐 base 清理合并为整个任务一次 find、一次批量删除；缺失路径只报 stderr）。
        sb.append("case \"$p\" in *[!A-Za-z0-9_.]*) continue;; esac; ");
        sb.append("adgod_dirs=\"$adgod_dirs $base/$p/cache $base/$p/code_cache\"; ");
        sb.append("done < \"$PK\"; done; ");
        sb.append("[ -n \"$adgod_dirs\" ] && adgod_find $adgod_dirs -mindepth 1 -type f >> \"$L\"; ");
        sb.append("adgod_rm_list \"$L\" \"$R\"; ");
        sb.append(tailFiles());
        return sb.toString();
    }

    // ------------------------------------------------------------- 7) system

    private static String systemCacheScript() {
        StringBuilder sb = new StringBuilder();
        sb.append(head("系统缓存清理")).append(tmpInit());
        String[] dirs = {"/cache", "/data/cache", "/data/system/dropbox", "/data/tombstones", "/data/anr"};
        sb.append("adgod_find ");
        for (String d : dirs) sb.append(q(d)).append(" ");
        sb.append("-mindepth 1 -type f >> \"$L\"; ");
        sb.append(LOG_FIND);
        sb.append(TMP_LOG_FIND);
        sb.append("adgod_rm_list \"$L\" \"$R\"; ").append(tailFiles());
        return sb.toString();
    }

    // ------------------------------------------------------------- 8/9) wx / qq

    /**
     * 包缓存候选目录累积：全部候选路径累积为一次 find 的多个参数（SD Maid SystemCrawler：共享区域只走一遍）。
     * 外部路径为生成期常量、内部路径只拼接常量包名与 $bases，均不含 IFS 字符，
     * 无引号展开按词切分安全；缺失路径只报 stderr 并继续其余路径。
     */
    private static void appendPackageCacheDirs(StringBuilder sb, String[] pkgs, boolean codeCache) {
        StringBuilder dirs = new StringBuilder();
        for (String pkg : pkgs) {
            dirs.append(SD + "/Android/data/" + pkg + "/cache").append(" ")
                .append(SD + "/Android/data/" + pkg + "/files/cache").append(" ");
        }
        sb.append("adgod_dirs=").append(q(dirs.toString().trim())).append("; ");
        sb.append("for base in $bases; do ");
        for (String pkg : pkgs) {
            sb.append("adgod_dirs=\"$adgod_dirs $base/").append(pkg).append("/cache");
            if (codeCache) sb.append(" $base/").append(pkg).append("/code_cache");
            sb.append("\"; ");
        }
        sb.append("done; ");
    }

    private static String imScript(String label, String[] pkgs, boolean wxSpecial) {
        StringBuilder sb = new StringBuilder();
        sb.append(head(label + "缓存清理")).append(tmpInit());
        sb.append(APP_DATA_BASES);
        appendPackageCacheDirs(sb, pkgs, true);
        sb.append("adgod_find $adgod_dirs -mindepth 1 -type f >> \"$L\"; ");
        if (wxSpecial) {
            sb.append("[ -d ").append(q(SD + "/tencent/MicroMsg")).append(" ] && adgod_find ")
              .append(q(SD + "/tencent/MicroMsg"))
              .append(" -maxdepth 5 -type f \\( -path '*/cache/*' -o -path '*/emoji/*' -o -path '*/emojis/*' -o -path '*/temp/*' \\) >> \"$L\"; ");
        }
        sb.append("adgod_rm_list \"$L\" \"$R\"; ");
        sb.append("adgod_read_sum \"$R\"; n=$adgod_n; b=$adgod_b; rm -rf \"$T\"; ");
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
        sb.append(APP_DATA_BASES);
        // 同 imScript：全部候选路径累积为一次 find（外部路径常量 + $bases 运行期拼接）。
        appendPackageCacheDirs(sb, pkgs, false);
        sb.append("adgod_find $adgod_dirs -mindepth 1 -type f >> \"$L\"; ");
        sb.append("adgod_rm_list \"$L\" \"$R\"; ").append(tailFiles());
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
        boolean appsInvalid = false;
        if (!"app".equalsIgnoreCase(apps) && !"all".equalsIgnoreCase(apps)) {
            if (DEX2_APPS_PATTERN.matcher(apps).matches()) pattern = apps;
            else appsInvalid = true;
        }
        if (appsInvalid) {
            // fail-closed：编译应用写了无法识别的值时绝不退化为全量编译。
            StringBuilder skip = new StringBuilder();
            skip.append(head("Dex2oat 编译 (已跳过)"));
            skip.append("echo '编译应用配置无法识别（支持 app/all/包名通配），已跳过本次编译'; echo 'STAT=0|0'");
            return skip.toString();
        }
        boolean accel = "1".equals(val(cfg, "加速编译"));
        String force = "0".equals(val(cfg, "强制重新编译")) ? "" : " -f";
        String patternCase = pattern == null ? "" : "case \"$p\" in " + pattern + ") ;; *) continue;; esac; ";
        // 直接用 shell 参数展开过滤 pm 输出，不再为每个循环起 sed/tr 两个子进程。
        String pmListLoop = "while IFS= read -r p; do [ -n \"$p\" ] || continue; p=${p#package:}; "
                + "case \"$p\" in *\"$ADGOD_CR\") p=${p%?};; esac; ";
        String pmFetch = "PM=\"$T/pm\"; pm list packages -3 2>/dev/null > \"$PM\"; ";
        String selfSkip = "case \"$p\" in com.adgod.app) continue;; esac; ";
        StringBuilder sb = new StringBuilder();
        sb.append(head("Dex2oat 编译 (" + mode + ")")).append(tmpInit());
        sb.append("if ! command -v cmd >/dev/null 2>&1; then rm -rf \"$T\"; echo 'cmd 不存在，跳过'; echo 'STAT=0|0'; ");
        sb.append("elif [ \"$ADGOD_EST\" = 1 ]; then c=0; ").append(pmFetch);
        sb.append(pmListLoop).append(selfSkip).append(patternCase);
        sb.append("c=$((c+1)); done < \"$PM\"; rm -rf \"$T\"; echo \"预估可编译应用 $c 个\"; echo \"STAT=$c|0\"; else n=0; ").append(pmFetch);
        sb.append(pmListLoop).append(selfSkip).append(patternCase);
        sb.append("ok=0; ");
        if (accel) {
            sb.append("cmd package compile -m ").append(mode).append(force).append(" -j 4 \"$p\" >/dev/null 2>&1 && ok=1; ");
        }
        sb.append("[ \"$ok\" = 0 ] && cmd package compile -m ").append(mode).append(force).append(" \"$p\" >/dev/null 2>&1 && ok=1; ");
        sb.append("if [ \"$ok\" = 1 ]; then n=$((n+1)); echo \"  编译 $p\"; fi; ");
        sb.append("done < \"$PM\"; rm -rf \"$T\"; echo \"已编译应用 $n 个\"; echo \"STAT=$n|0\"; fi");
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
        // 多库并行优化（最多 4 个 worker，每个 worker 仍批量处理 32 个库）；xargs 不支持 -P 时退串行。
        sb.append("adgod_db_par=''; printf 'x\\n' | xargs -P 1 true >/dev/null 2>&1 && adgod_db_par='-P 4'; ");
        sb.append("T=/data/local/tmp/.adgod.$$; mkdir -p \"$T\" 2>/dev/null || T=/tmp/.adgod.$$; L=\"$T/db\"; : > \"$L\"; ");
        sb.append(APP_DATA_BASES);
        // 全部数据目录合并为一次 find（两个 user 目录共享一次遍历）；缺失目录只报 stderr。
        sb.append("find $bases -maxdepth 4 -type f \\( -name '*.db' -o -name '*.sqlite' \\) -print0 >> \"$L\" 2>/dev/null; ");
        sb.append("total=$(adgod_count \"$L\"); ");
        sb.append("if [ \"$ADGOD_EST\" = 1 ]; then rm -rf \"$T\"; echo \"预估可优化数据库 $total 个\"; echo \"STAT=$total|0\"; else ");
        sb.append("adgod_c=$(xargs -0 -n 32 $adgod_db_par sh -c 'sq=$1; shift; adgod_n=0; for db in \"$@\"; do [ -f \"$db\" ] || continue; own=$(stat -c %u:%g \"$db\" 2>/dev/null); ");
        sb.append("if \"$sq\" \"$db\" \"").append(sql).append("\" >/dev/null 2>&1; then ");
        sb.append("case \"$own\" in *:*) chown \"$own\" \"$db\" 2>/dev/null;; esac; adgod_n=$((adgod_n+1)); fi; done; echo \"$adgod_n\"' sh \"$SQLITE\" < \"$L\" 2>/dev/null | adgod_sum1); set -- $adgod_c; ok=${1:-0}; ");
        sb.append("rm -rf \"$T\"; echo \"扫描 $total 个库, 优化成功 $ok 个\"; echo \"STAT=$ok|0\"; fi; fi");
        return sb.toString();
    }

    // ------------------------------------------------------------- 13/14) guilei / mover

    private static String sortScript(Context c, String confName, String label) {
        String rules = cfg(c, confName);
        StringBuilder sb = new StringBuilder();
        sb.append(head(label)).append(tmpInit()).append("moved=0; ");
        String t = rules == null ? "" : stripCr(rules);
        int n = t.length();
        int start = 0;
        while (start <= n) {
            int end = t.indexOf('\n', start);
            if (end < 0) end = n;
            String line = t.substring(start, end).trim();
            start = (end == n) ? n + 1 : end + 1;
            if (line.length() == 0 || line.startsWith("#")) continue;
            String src, dst;
            int bar = line.indexOf('|');
            if (bar < 0) bar = line.indexOf('｜');
            if (bar > 0) {
                src = line.substring(0, bar).trim();
                dst = line.substring(bar + 1).trim();
            } else {
                // 用单遍扫描拆分空白，避免 split 分配。
                int i = 0;
                while (i < line.length() && Character.isWhitespace(line.charAt(i))) i++;
                int firstStart = i;
                while (i < line.length() && !Character.isWhitespace(line.charAt(i))) i++;
                if (i == firstStart) continue;
                int secondStart = i;
                while (secondStart < line.length() && Character.isWhitespace(line.charAt(secondStart))) secondStart++;
                if (secondStart >= line.length()) continue;
                src = line.substring(firstStart, i).trim();
                dst = line.substring(secondStart).trim();
            }
            if (!safeRulePath(src) || !safeRulePath(dst)) continue;
            String ns = norm(src), nd = norm(dst);
            if (nd.equals(ns) || nd.startsWith(ns + "/")) continue;

            sb.append("if [ -e ").append(q(ns)).append(" ]; then ");
            sb.append("if [ \"$ADGOD_EST\" != 1 ]; then mkdir -p ").append(q(nd)).append(" 2>/dev/null; fi; ");
            sb.append("if [ -d ").append(q(ns)).append(" ]; then ");
            sb.append("find ").append(q(ns)).append(" -maxdepth 1 -type f -print0 > \"$L2\" 2>/dev/null; ");
            sb.append("c=$(adgod_mv_list \"$L2\" ").append(q(nd)).append("); moved=$((moved+c)); ");
            sb.append("else ");
            sb.append("if [ \"$ADGOD_EST\" = 1 ]; then [ -f ").append(q(ns)).append(" ] && moved=$((moved+1)); ");
            sb.append("else if [ -f ").append(q(ns)).append(" ]; then adgod_unique_dest ").append(q(nd)).append(" ").append(q(ns)).append("; ");
            sb.append("[ -n \"$ADGOD_MV_DEST\" ] && mv -n ").append(q(ns)).append(" \"$ADGOD_MV_DEST\" 2>/dev/null ");
            sb.append("&& [ ! -e ").append(q(ns)).append(" ] && [ ! -L ").append(q(ns)).append(" ] ");
            sb.append("&& { [ -e \"$ADGOD_MV_DEST\" ] || [ -L \"$ADGOD_MV_DEST\" ]; } && moved=$((moved+1)); fi; fi; ");
            sb.append("fi; fi; ");
        }
        sb.append("rm -rf \"$T\"; echo \"归档 $moved 个文件\"; echo \"STAT=$moved|0\"");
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
        String t = stripCr(text);
        int n = t.length();
        int start = 0;
        while (start <= n) {
            int end = t.indexOf('\n', start);
            if (end < 0) end = n;
            String line = t.substring(start, end).trim();
            if (!line.startsWith("#")) {
                int eq = line.indexOf('=');
                if (eq < 0) eq = line.indexOf('＝');
                if (eq >= 0) {
                    String k = line.substring(0, eq).trim();
                    if (k.equals(key)) return line.substring(eq + 1).trim();
                }
            }
            if (end == n) break;
            start = end + 1;
            continue;
        }
        return "";
    }

    private static int valInt(String text, String key, int def) {
        try {
            int v = Integer.parseInt(val(text, key).trim());
            return v > 0 ? v : def;
        } catch (Throwable t) {
            return def;
        }
    }

    private static List<String> readList(String text) {
        List<String> l = new ArrayList<String>();
        if (text == null) return l;
        String t = stripCr(text);
        int n = t.length();
        int start = 0;
        while (start <= n) {
            int end = t.indexOf('\n', start);
            if (end < 0) end = n;
            String s = t.substring(start, end).trim();
            if (s.length() != 0 && !s.startsWith("#") && !s.startsWith("=")) {
                int eq = s.indexOf('=');
                if (eq > 0 && (s.substring(0, eq).trim().equals("开启")
                        || s.substring(0, eq).trim().equals("开关"))) {
                    String v = s.substring(eq + 1).trim();
                    if (!"1".equals(v)) break;
                } else {
                    if (s.startsWith("-")) s = s.substring(1).trim();
                    if (s.length() > 0) l.add(s);
                }
            }
            if (end == n) break;
            start = end + 1;
        }
        return l;
    }

    /** 白名单是绝对路径前缀；先消除多余斜线及 . / ..，不展开通配符。 */
    private static String normalizeWhitePath(String path) {
        if (path == null || !path.startsWith("/") || path.indexOf('\0') >= 0
                || path.indexOf('\n') >= 0 || path.indexOf('\r') >= 0) return null;
        try {
            return java.nio.file.Paths.get(path).normalize().toString();
        } catch (RuntimeException invalidPath) {
            return null;
        }
    }

    private static boolean isWhite(List<String> white, String path) {
        String p = path.toLowerCase(java.util.Locale.US);
        int plen = p.length();
        for (String w : white) {
            if (w.length() == 0) continue;
            String x = w.toLowerCase(java.util.Locale.US);
            int xlen = x.length();
            if (xlen > plen) continue;
            if (p.equals(x) || p.startsWith(x.endsWith("/") ? x : x + "/")) return true;
        }
        return false;
    }

    private static boolean hasUnsafePathComponents(String s) {
        if (s == null || s.indexOf("//") >= 0) return true;
        int start = 0;
        for (int i = 0; i <= s.length(); i++) {
            if (i == s.length() || s.charAt(i) == '/') {
                int len = i - start;
                if (len == 1 && s.charAt(start) == '.') return true;
                if (len == 2 && s.charAt(start) == '.' && s.charAt(start + 1) == '.') return true;
                start = i + 1;
            }
        }
        return false;
    }

    /** 显式根是否已完全被 trashScript 的 Android/data 缓存广扫覆盖。 */
    private static boolean androidDataCacheCovered(String p) {
        String base = SD + "/Android/data/";
        if (!p.startsWith(base)) return false;
        int slash = p.indexOf('/', base.length());
        if (slash <= base.length()) return false;
        int restStart = slash + 1;
        if (p.regionMatches(restStart, "cache", 0, 5)) {
            int after = restStart + 5;
            return after == p.length() || p.charAt(after) == '/';
        }
        if (p.regionMatches(restStart, "files/cache", 0, 11)) {
            int after = restStart + 11;
            return after == p.length() || p.charAt(after) == '/';
        }
        return false;
    }

    private static boolean safeGlobPath(String p) {
        if (p == null || !p.startsWith("/data/local/tmp/")) return false;
        if (p.endsWith("/") || hasUnsafePathComponents(p)) return false;
        return SAFE_GLOB_PATTERN.matcher(p).matches();
    }

    private static boolean safeJunkPath(String p) {
        if (p == null) return false;
        String s = p.trim();
        if (s.length() < 2) return false;
        if (s.endsWith("/")) return false;
        if (s.indexOf('\n') >= 0 || s.indexOf('\r') >= 0 || s.indexOf('\0') >= 0) return false;
        if (hasUnsafePathComponents(s)) return false;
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
        if (s.endsWith("/")) return false;
        if (s.indexOf('\n') >= 0 || s.indexOf('\r') >= 0 || s.indexOf('\0') >= 0) return false;
        if (hasUnsafePathComponents(s)) return false;
        if (s.equals(SD) || s.equals("/") || s.equals("/sdcard")) return false;
        return s.startsWith(SD + "/");
    }

    private static String norm(String p) {
        String s = p.trim();
        int end = s.length();
        while (end > 1 && s.charAt(end - 1) == '/') end--;
        return end == s.length() ? s : s.substring(0, end);
    }

    /** 去掉所有回车符；无回车时直接返回原串，避免 String.replace 的整串分配。 */
    private static String stripCr(String text) {
        if (text == null) return null;
        int cr = text.indexOf('\r');
        if (cr < 0) return text;
        StringBuilder sb = new StringBuilder(text.length());
        int start = 0;
        while (cr >= 0) {
            sb.append(text, start, cr);
            start = cr + 1;
            cr = text.indexOf('\r', start);
        }
        sb.append(text, start, text.length());
        return sb.toString();
    }

    private static String escape(String s) {
        // 单遍扫描，避免 String.replace 的整串扫描与中间字符串。
        int idx = s.indexOf("'");
        if (idx < 0) return s;
        StringBuilder sb = new StringBuilder(s.length() + 8);
        int start = 0;
        while (idx >= 0) {
            sb.append(s, start, idx).append("'\\''");
            start = idx + 1;
            idx = s.indexOf("'", start);
        }
        sb.append(s, start, s.length());
        return sb.toString();
    }

    private static String q(String s) {
        return "'" + escape(s) + "'";
    }

    // ------------------------------------------------- 分析扫描（只报告）
    // 全部 ADGOD_EST=1 强制（见 scriptFor reportOnly），只清本次扫描的临时目录，不删候选数据。

    /** 真重复：>1MB 先按大小分组，同大小再 SHA256，哈希同才报组；可释放=组内除排序首份外之和。 */
    private static String dupScan(Context c) {
        int minMb = valInt(cfg(c, "scan.md"), "重复最小MB", 1);
        String findArgs = "'" + SD + "' -type f -size +" + minMb + "M ! -path '*/.adgod-trash/*'";
        return head("重复文件扫描（SHA256，只报告）") + tmpInit()
            + ": > \"$T/sized\"; " + collectSizes(findArgs, "$T/sized")
            + "sort -n \"$T/sized\" > \"$T/sized.n\"; "
            + groupSizesScript()
            + hashShards("$T/cand", "sz f",
                "[ -f \"$f\" ] || continue; "
                + "h=$(sha256sum < \"$f\" 2>/dev/null) || exit 1; h=${h%% *}; [ \"${#h}\" -eq 64 ] || continue; "
                + "case \"$h\" in *[!a-f0-9]*) continue;; esac; "
                + "printf \"%s\\t%s\\t%s\\n\" \"$h\" \"$sz\" \"$f\" >> \"$T/hashed.$k\" || exit 1; ")
            // 分组输出在 shell 内完成：组首哈希前 12 位、每组保留首份，与旧 awk 输出/计数一致。
            + "n=0; b=0; adgod_ph=''; adgod_pf=''; adgod_shown=0; "
            + "while IFS=\"$ADGOD_TAB\" read -r adgod_h adgod_sz adgod_f || [ -n \"$adgod_h\" ]; do "
            + "if [ \"$adgod_h\" = \"$adgod_ph\" ]; then "
            + "if [ \"$adgod_shown\" = 0 ]; then "
            + "adgod_tail=${adgod_ph#????????????}; adgod_p12=${adgod_ph%$adgod_tail}; "
            + "printf '组 %s… 首份保留: %s\\n' \"$adgod_p12\" \"$adgod_pf\"; adgod_shown=1; fi; "
            + "n=$((n+1)); b=$((b+adgod_sz)); "
            + "printf '  重复: %s (%s 字节)\\n' \"$adgod_f\" \"$adgod_sz\"; "
            + "else adgod_ph=$adgod_h; adgod_pf=$adgod_f; adgod_shown=0; fi; "
            + "done < \"$T/hsorted\"; printf 'STAT=%s|%s\\n' \"$n\" \"$b\"; "
            + "echo '只报告未删除；保留每组首份，点「处理」可勾选删除其余'; rm -rf \"$T\"";
    }

    /** 大文件 TOP100：全盘 find 不截断，stat 排序，分类标注，>100MB 高亮标记。 */
    private static String bigFiles(Context c) {
        int minMb = valInt(cfg(c, "scan.md"), "大文件阈值MB", 50);
        String findArgs = "'" + SD + "' -type f -size +" + minMb + "M ! -path '*/.adgod-trash/*'";
        return head("大文件分析 TOP100（只报告）") + tmpInit() + tabVar()
            + ": > \"$T/sized\"; " + collectSizes(findArgs, "$T/sized")
            // 排序结果直接流入格式化循环，读满 100 条即停止：省掉 head 进程与 $T/top 中间文件。
            // 分类、>100MB 高亮与 MB 格式均在 shell 内完成，与旧 awk 输出、舍入一致。
            + "sort -rn \"$T/sized\" | { adgod_bn=0; adgod_bb=0; "
            + "while IFS=\"$ADGOD_TAB\" read -r adgod_sz adgod_path; do "
            + "case \"$adgod_sz\" in ''|*[!0-9]*) continue;; esac; "
            + "adgod_tag='其他'; case \"$adgod_path\" in "
            + "*.mp4|*.mkv|*.mov|*.avi|*.webm) adgod_tag='视频';; "
            + "*.apk|*.apks|*.xapk) adgod_tag='安装包';; "
            + "*.zip|*.rar|*.7z|*.tar|*.gz) adgod_tag='压缩包';; esac; "
            + "adgod_q=$((adgod_sz*10/1048576)); adgod_r=$((adgod_sz*10%1048576)); "
            + "if [ \"$adgod_r\" -gt 524288 ] || { [ \"$adgod_r\" -eq 524288 ] && [ $((adgod_q%2)) -eq 1 ]; }; then adgod_q=$((adgod_q+1)); fi; "
            + "adgod_star=' '; [ \"$adgod_sz\" -gt 104857600 ] && adgod_star='★'; "
            + "printf '%s%s.%sMB [%s] %s\\n' \"$adgod_star\" \"$((adgod_q/10))\" \"$((adgod_q%10))\" \"$adgod_tag\" \"$adgod_path\"; "
            + "adgod_bn=$((adgod_bn+1)); adgod_bb=$((adgod_bb+adgod_sz)); "
            + "[ \"$adgod_bn\" -lt 100 ] || break; done; "
            + "printf 'STAT=%s|%s\\n' \"$adgod_bn\" \"$adgod_bb\"; }; rm -rf \"$T\"";
    }

    /** 由 `$T/packages` 构建已安装包查找表；用 shell 参数展开代替 sed/tr/sort/cat。 */
    private static String installedPackagesInit() {
        return "ADGOD_INSTALLED=''; ADGOD_HAS_PKG=0; while IFS= read -r adgod_ip || [ -n \"$adgod_ip\" ]; do "
            + "case \"$adgod_ip\" in package:*) ADGOD_HAS_PKG=1;; esac; "
            + "adgod_ip=${adgod_ip#package:}; case \"$adgod_ip\" in *\"$ADGOD_CR\") adgod_ip=${adgod_ip%?};; esac; "
            + "[ -n \"$adgod_ip\" ] || continue; ADGOD_INSTALLED=\"$ADGOD_INSTALLED$ADGOD_LF$adgod_ip\"; "
            + "done < \"$T/packages\"; ADGOD_INSTALLED=\"$ADGOD_LF$ADGOD_INSTALLED$ADGOD_LF\"; "
            + "adgod_is_installed() { case \"$ADGOD_INSTALLED\" in *\"$ADGOD_LF$1$ADGOD_LF\"*) return 0;; *) return 1;; esac; }; ";
    }

    /** 包名缺席只能作为疑似残留证据；包管理器查询失败时停止推断。 */
    private static String corpseScan() {
        return head("疑似残留扫描（归属未确认，只报告）")
            + "T=$(mktemp -d /data/local/tmp/.adgod-corpse.XXXXXX 2>/dev/null) || T=$(mktemp -d /tmp/.adgod-corpse.XXXXXX) || exit 1; "
            + "trap 'rm -rf \"$T\"' EXIT; trap 'exit 1' HUP INT TERM; "
            + "if ! pm list packages --user 0 > \"$T/packages\" 2>/dev/null; then "
            + "echo '包名查询失败或结果为空，无法判断归属；未生成残留结论，未删除文件。'; echo 'STAT=0|0'; exit 1; fi; "
            + installedPackagesInit()
            + "if [ \"$ADGOD_HAS_PKG\" != 1 ]; then "
            + "echo '包名查询失败或结果为空，无法判断归属；未生成残留结论，未删除文件。'; echo 'STAT=0|0'; exit 1; fi; "
            + "echo '范围：主用户（user 0）的 Android/data、Android/obb 和 /data/data 一级包名目录；不跟随符号链接。'; "
            + "echo '依据：目录名与 user 0 已安装包名精确比对；未匹配不代表可安全删除，可能是保留数据、其他用户数据或自定义目录。'; "
            + "echo '体积口径：du -sk 已分配空间估算；测量失败显示未知，不计入已知体积。'; "
            + "n=0; b=0; unknown=0; matched=0; system=0; skipped=0; bases=0; : > \"$T/corpse_dirs\"; "
            + "for base in '" + SD + "/Android/data' '" + SD + "/Android/obb' /data/data; do "
            + "if [ ! -d \"$base\" ] || [ ! -r \"$base\" ] || [ ! -x \"$base\" ]; then "
            + "printf '范围未完成：%s（不存在或不可读）\\n' \"$base\"; bases=$((bases+1)); continue; fi; "
            + "for d in \"$base\"/*; do [ -d \"$d\" ] && [ ! -L \"$d\" ] || continue; "
            + "pkg=${d##*/}; case \"$pkg\" in *[!A-Za-z0-9_.]*) skipped=$((skipped+1)); continue;; esac; "
            + "case \"$pkg\" in *.*) ;; *) skipped=$((skipped+1)); continue;; esac; "
            + "case \"$pkg\" in .*|*.|*..*) skipped=$((skipped+1)); continue;; esac; "
            + "if adgod_is_installed \"$pkg\"; then matched=$((matched+1)); continue; fi; "
            + "case \"$pkg\" in android|com.android.*|com.google.android.*) system=$((system+1)); continue;; esac; "
            + "printf '%s\\n' \"$d\" >> \"$T/corpse_dirs\"; "
            + "done; done; "
            // 批量 du：每 256 个目录一次，行数与候选数一致时逐个输出；不一致（超时/不可读）
            // 时退回逐项 timeout 10 du，体积口径与顺序不变。
            + "if [ -s \"$T/corpse_dirs\" ]; then "
            + "xargs -n 256 timeout 10 du -sk 2>/dev/null < \"$T/corpse_dirs\" > \"$T/corpse_sizes\" || true; "
            + "xargs -n 256 stat -c '%y' 2>/dev/null < \"$T/corpse_dirs\" > \"$T/corpse_mtimes\" || true; "
            + "adgod_want=$(wc -l < \"$T/corpse_dirs\"); adgod_got=$(wc -l < \"$T/corpse_sizes\"); adgod_mgot=$(wc -l < \"$T/corpse_mtimes\"); "
            + "if [ \"$adgod_got\" = \"$adgod_want\" ] && [ \"$adgod_mgot\" = \"$adgod_want\" ]; then "
            + "exec 3< \"$T/corpse_dirs\"; exec 4< \"$T/corpse_sizes\"; exec 5< \"$T/corpse_mtimes\"; "
            + "while IFS= read -r d <&3; do IFS= read -r adgod_line <&4; IFS= read -r mt <&5; kb=${adgod_line%%[!0-9]*}; "
            + "size_label='大小未知（不可读、命令失败或超时）'; "
            + "case \"$kb\" in ''|*[!0-9]*) ;; *) sz=$((kb*1024)); size_label=\"$sz 字节\"; b=$((b+sz));; esac; "
            + "case \"$size_label\" in 大小未知*) unknown=$((unknown+1));; esac; n=$((n+1)); "
            + "pkg=${d##*/}; mt=${mt%% *}; "
            + "printf '疑似残留 %s  %s  最后修改 %s  %s\\n  归属未确认；依据：该目录名未出现在 user 0 已安装包名列表。\\n' \"$pkg\" \"$size_label\" \"${mt:-未知}\" \"$d\"; "
            + "done; exec 3<&-; exec 4<&-; exec 5<&-; "
            + "else while IFS= read -r d; do size_label='大小未知（不可读、命令失败或超时）'; "
            + "if usage=$(timeout 10 du -sk \"$d\" 2>/dev/null); then kb=${usage%%[!0-9]*}; "
            + "case \"$kb\" in ''|*[!0-9]*) ;; *) sz=$((kb*1024)); size_label=\"$sz 字节\"; b=$((b+sz));; esac; fi; "
            + "case \"$size_label\" in 大小未知*) unknown=$((unknown+1));; esac; n=$((n+1)); "
            + "pkg=${d##*/}; mt=$(stat -c %y \"$d\" 2>/dev/null); mt=${mt%% *}; "
            + "printf '疑似残留 %s  %s  最后修改 %s  %s\\n  归属未确认；依据：该目录名未出现在 user 0 已安装包名列表。\\n' \"$pkg\" \"$size_label\" \"${mt:-未知}\" \"$d\"; "
            + "done < \"$T/corpse_dirs\"; fi; fi; "
            + "printf '疑似残留 %s 处，已知体积 %s 字节；大小未知 %s 处；未完成范围 %s 处。\\n' \"$n\" \"$b\" \"$unknown\" \"$bases\"; "
            + "printf '已匹配安装包 %s 处；跳过系统目录 %s 处、非标准包名目录 %s 处。\\n' \"$matched\" \"$system\" \"$skipped\"; "
            + "echo '只报告未删除；需核实归属后再通过「处理」逐项勾选。'; echo \"STAT=$n|$b\"";
    }

    /** 只读存储分析：可枚举一级项目覆盖率、失败原因和总时间预算，路径编码后排名。 */
    private static String storageScan() {
        return head("存储空间分析（只报告）")
            + base64Functions()
            + "adgod_storage_root='" + SD
            + "'\n"
            + "umask 077\n"
            + "T=$(mktemp -d /data/local/tmp/.adgod-storage.XXXXXX 2>/dev/null) || T=$(mktemp -d /tmp/.adgod-storage.XXXXXX) || { echo '分析临时目录创建失败'; exit 1; }\n"
            + "trap 'rm -rf \"$T\"' EXIT\n"
            + "trap 'exit 1' HUP INT TERM\n"
            + "adgod_storage_show() {\n"
            // 常见纯可打印路径无需转义，直接输出；异常路径在 shell 内逐字符转义，
            // 不启动 awk，也不再要求设备存在 awk。
            + "    adgod_bs='\\'\n"
            + "    case \"$1\" in *\"$adgod_bs\"*|*\"$ADGOD_TAB\"*|*\"$ADGOD_LF\"*|*\"$ADGOD_CR\"*|*[[:cntrl:]]*) ;;\n"
            + "    *) printf '%s\\n' \"$1\"; return 0;; esac\n"
            + "    adgod_s=$1; adgod_out=''\n"
            + "    while [ -n \"$adgod_s\" ]; do\n"
            + "        adgod_c=${adgod_s%\"${adgod_s#?}\"}\n"
            + "        adgod_s=${adgod_s#?}\n"
            + "        case \"$adgod_c\" in\n"
            + "            \"$adgod_bs\") adgod_out=\"${adgod_out}${adgod_bs}${adgod_bs}\";;\n"
            + "            \"$ADGOD_TAB\") adgod_out=\"${adgod_out}${adgod_bs}t\";;\n"
            + "            \"$ADGOD_LF\") adgod_out=\"${adgod_out}${adgod_bs}n\";;\n"
            + "            \"$ADGOD_CR\") adgod_out=\"${adgod_out}${adgod_bs}r\";;\n"
            + "            [[:cntrl:]]) adgod_out=\"${adgod_out}?\";;\n"
            + "            *) adgod_out=\"${adgod_out}${adgod_c}\";;\n"
            + "        esac\n"
            + "    done\n"
            + "    printf '%s\\n' \"$adgod_out\"\n"
            + "}\n"
            + "adgod_storage_now() {\n"
            + "    IFS=' ' read -r adgod_up adgod_rest < /proc/uptime || return 1\n"
            + "    ADGOD_STORAGE_NOW=${adgod_up%%.*}\n"
            + "    case \"$ADGOD_STORAGE_NOW\" in ''|*[!0-9]*) return 1;; esac\n"
            + "}\n"
            + "for adgod_tool in timeout du base64 sort; do\n"
            + "    command -v \"$adgod_tool\" >/dev/null 2>&1 || { printf '分析工具不可用：%s；未完成扫描\\n' \"$adgod_tool\"; echo 'STAT=0|0'; exit 1; }\n"
            + "done\n"
            + "printf '范围：%s 的一级项目（含隐藏项，排除 .adgod-trash）；不跟随链接。\\n' \"$adgod_storage_root\"\n"
            + "echo '只报告占用，不判断是否可删除。单项最多10秒，扫描总预算210秒。'\n"
            + "[ -d \"$adgod_storage_root\" ] && [ -r \"$adgod_storage_root\" ] && [ -x \"$adgod_storage_root\" ] || { echo '共享存储根不可读取：未完成扫描'; echo 'STAT=0|0'; exit 1; }\n"
            + "adgod_storage_now || { echo '单调计时不可用：未完成扫描'; echo 'STAT=0|0'; exit 1; }\n"
            + "adgod_deadline=$((ADGOD_STORAGE_NOW+210))\n"
            + "echo '== 分区容量（df，可能与目录逻辑大小不同）=='\n"
            + "adgod_df_failed=0\n"
            + "for adgod_partition in \"$adgod_storage_root\" /data; do\n"
            + "    timeout 5 df -h \"$adgod_partition\" > \"$T/df\" 2> \"$T/dferr\"\n"
            + "    adgod_rc=$?\n"
            + "    if [ \"$adgod_rc\" = 0 ]; then cat \"$T/df\"; else\n"
            + "        adgod_df_failed=$((adgod_df_failed+1))\n"
            + "        printf '分区容量读取失败（退出码 %s）：%s\\n' \"$adgod_rc\" \"$adgod_partition\"\n"
            + "    fi\n"
            + "done\n"
            + ": > \"$T/sizes\" && : > \"$T/fail\" || { echo '分析临时记录创建失败'; exit 1; }\n"
            + "adgod_total=0; adgod_done=0; adgod_failed=0; adgod_sum_bytes=0\n"
            + "for d in \"$adgod_storage_root\"/* \"$adgod_storage_root\"/.[!.]* \"$adgod_storage_root\"/..?*; do\n"
            + "    [ -e \"$d\" ] || [ -L \"$d\" ] || continue\n"
            + "    [ \"$d\" != \"$adgod_storage_root/.adgod-trash\" ] || continue\n"
            + "    adgod_total=$((adgod_total+1))\n"
            + "    adgod_reason=''\n"
            + "    if ! adgod_storage_now; then adgod_reason='未扫描：单调计时不可用';\n"
            + "    elif [ \"$ADGOD_STORAGE_NOW\" -ge \"$adgod_deadline\" ]; then adgod_reason='未扫描：总时间预算已用尽';\n"
            + "    elif [ ! -r \"$d\" ] && [ ! -L \"$d\" ]; then adgod_reason='不可读：权限不足';\n"
            + "    else\n"
            + "        adgod_limit=$((adgod_deadline-ADGOD_STORAGE_NOW))\n"
            + "        [ \"$adgod_limit\" -le 10 ] || adgod_limit=10\n"
            + "        timeout \"$adgod_limit\" du -sb \"$d\" > \"$T/du\" 2> \"$T/duerr\"\n"
            + "        adgod_rc=$?\n"
            + "        if [ \"$adgod_rc\" = 124 ] || [ \"$adgod_rc\" = 137 ] || [ \"$adgod_rc\" = 143 ]; then adgod_reason='超时：本项未完成';\n"
            + "        elif [ \"$adgod_rc\" != 0 ]; then adgod_reason=\"不可读或测量失败（du退出码 $adgod_rc）\";\n"
            + "        else\n"
            + "            sz=''; read -r sz adgod_du_rest < \"$T/du\"\n"
            + "            case \"$sz\" in ''|*[!0-9]*) adgod_reason='无效大小：未取得有效字节数';;\n"
            + "            *)\n"
            + "                adgod_encoded=$(adgod_b64 \"$d\") || adgod_encoded=''\n"
            + "                if [ -z \"$adgod_encoded\" ]; then adgod_reason='路径编码失败'; else\n"
            + "                    if printf '%s\\t%s\\n' \"$sz\" \"$adgod_encoded\" >> \"$T/sizes\"; then\n"
            + "                        adgod_done=$((adgod_done+1))\n"
            + "                        adgod_sum_bytes=$((adgod_sum_bytes+sz))\n"
            + "                    else adgod_reason='分析临时记录写入失败'; fi\n"
            + "                fi;;\n"
            + "            esac\n"
            + "        fi\n"
            + "    fi\n"
            + "    if [ -n \"$adgod_reason\" ]; then\n"
            + "        adgod_failed=$((adgod_failed+1))\n"
            + "        { printf '%s：' \"$adgod_reason\" >> \"$T/fail\" && adgod_storage_show \"$d\" >> \"$T/fail\"; } || { echo '未完成路径记录写入失败：扫描未完成'; exit 1; }\n"
            + "    fi\n"
            + "done\n"
            + "printf '== 已测量项目 TOP30（相对最大项条形，非全盘占比）==\\n'\n"
            + "sort -rn \"$T/sizes\" > \"$T/sorted\" || { echo '排名生成失败：扫描未完成'; exit 1; }\n"
            // 排序结果直接读入格式化循环，只处理前 30 条（与 head -n 30 同口径）：
            // 不再生成 $T/top 中间文件，也省去 head 进程。
            + "adgod_max=0; adgod_rows=0\n"
            + "while IFS=\"$ADGOD_TAB\" read -r sz adgod_encoded; do\n"
            + "    adgod_rows=$((adgod_rows+1)); [ \"$adgod_rows\" -le 30 ] || break\n"
            + "    [ -n \"$sz\" ] || continue\n"
            + "    adgod_path=$(printf '%s' \"$adgod_encoded\" | base64 -d && printf '.') || { echo '排名路径解码失败：结果不完整'; adgod_failed=$((adgod_failed+1)); continue; }\n"
            + "    adgod_path=${adgod_path%.}\n"
            + "    [ \"$adgod_max\" != 0 ] || adgod_max=$sz\n"
            + "    adgod_k=0; [ \"$adgod_max\" = 0 ] || adgod_k=$((sz*20/adgod_max)); adgod_bar='';\n"
            + "    while [ \"$adgod_k\" -gt 0 ]; do adgod_bar=\"${adgod_bar}█\"; adgod_k=$((adgod_k-1)); done\n"
            + "    adgod_tenths=$(( (sz*10 + 524288) / 1048576 ))\n"
            + "    adgod_mb=\"$((adgod_tenths/10)).$((adgod_tenths%10))\"\n"
            + "    case \"$adgod_path\" in\n"
            + "        \"$adgod_storage_root\"/Android) adgod_tag='应用共享数据（按目录位置，未逐包核验）';;\n"
            + "        \"$adgod_storage_root\"/DCIM|\"$adgod_storage_root\"/Pictures|\"$adgod_storage_root\"/Movies|\"$adgod_storage_root\"/Music) adgod_tag='媒体（按标准目录位置）';;\n"
            + "        \"$adgod_storage_root\"/Download|\"$adgod_storage_root\"/Documents) adgod_tag='下载/文档（按标准目录位置）';;\n"
            + "        *) adgod_tag='归属未知';;\n"
            + "    esac\n"
            + "    [ ! -L \"$adgod_path\" ] || adgod_tag='符号链接自身（未跟随目标）'\n"
            + "    printf '%s MB %s [%s] ' \"$adgod_mb\" \"$adgod_bar\" \"$adgod_tag\"; adgod_storage_show \"$adgod_path\"\n"
            + "done < \"$T/sorted\"\n"
            + "if [ \"$adgod_failed\" = 0 ] && [ \"$adgod_df_failed\" = 0 ]; then\n"
            + "    printf '扫描完成：一级项目 %s/%s；已测量总量 %s 字节。\\n' \"$adgod_done\" \"$adgod_total\" \"$adgod_sum_bytes\"\n"
            + "else\n"
            + "    printf '部分结果：一级项目 %s/%s；未完成 %s 项，分区容量失败 %s 处；已测量总量 %s 字节。\\n' \"$adgod_done\" \"$adgod_total\" \"$adgod_failed\" \"$adgod_df_failed\" \"$adgod_sum_bytes\"\n"
            + "fi\n"
            + "[ ! -s \"$T/fail\" ] || { echo '== 未完成路径及原因 =='; cat \"$T/fail\"; }\n"
            + "echo '覆盖率仅针对本次可枚举的一级项目；子目录变化、已删除项目与不可枚举内容可能影响结果。'\n"
            + "echo '体积为 du -sb 逻辑大小按项相加，跨项目硬链接可能重复计数；不能据此直接推算 df 可用空间。'\n"
            + "echo 'STAT=0|0'\n";
    }

    // ------------------------------------------------- 新增四项（先报告勾选再删）

    /** 安装包：Download 等处 apk/apks/xapk 报告大小；ADGOD_EST 只统计，执行才删。 */
    private static String apkClean() {
        return head("安装包清理") + tmpInit()
            + "adgod_find '" + SD + "/Download' -type f ! -path '*/.adgod-trash/*' "
            + "\\( -iname '*.apk' -o -iname '*.apks' -o -iname '*.xapk' \\) > \"$L\"; "
            + "adgod_rm_list \"$L\" \"$R\"; " + tailFiles();
    }

    /** 缩略图/图片磁盘缓存：已知安全目录内文件，ADGOD_EST 只统计。 */
    private static String thumbClean() {
        return head("缩略图清理") + tmpInit()
            + "adgod_find '" + SD + "/.thumbnails' '" + SD + "/DCIM/.thumbnails' "
            + "'" + SD + "/Pictures/.thumbnails' -mindepth 1 -type f >> \"$L\"; "
            + "find '" + SD + "/Android/data' -maxdepth 4 -type d -name 'image_manager_disk_cache' -print0 2>/dev/null "
            + "| xargs -0 -n 256 sh -c '[ $# -gt 0 ] && { if [ \"${ADGOD_PF:-0}\" = 1 ]; then find \"$@\" -type f -printf \"S%s\\t%p\\0\" 2>/dev/null; else find \"$@\" -type f -print0 2>/dev/null; fi; }' sh >> \"$L\"; "
            + "adgod_rm_list \"$L\" \"$R\"; " + tailFiles();
    }

    /** 旧文件报告：与勾选候选使用同一份扫描规则，截图也计入报告；内联大小免逐文件 stat。 */
    private static String oldFile(Context c) {
        String scan = cfg(c, "scan.md");
        int dlDays = valInt(scan, "旧文件天数", 90);
        int shotDays = valInt(scan, "截图天数", 180);
        String worker = "out=$1; shift; adgod_n=0; adgod_b=0; for r in \"$@\"; do adgod_rec \"$r\"; [ -f \"$f\" ] || continue; "
            + "printf \"%s 字节  %s\\n\" \"$sz\" \"$f\"; adgod_n=$((adgod_n+1)); adgod_b=$((adgod_b+sz)); done; "
            + "if [ \"$adgod_n\" -gt 0 ]; then printf \"%s %s\\n\" \"$adgod_n\" \"$adgod_b\" >> \"$out\"; fi";
        return head("旧文件报告（只报告）") + tmpInit() + tabVar()
            + selectionFind(SD + "/Download", "-type f -size +10M -mtime +" + dlDays, false, false)
            + selectionFindPair(SD + "/DCIM/Screenshots", SD + "/Pictures/Screenshots", "-type f -mtime +" + shotDays, true, false)
            + "xargs -0 -n 256 sh -c " + q(selectionProtocolFunctions() + selectionRecordSplit() + worker)
            + " sh \"$R\" < \"$L\" 2>/dev/null; "
            + "adgod_read_sum \"$R\"; echo \"旧文件 $adgod_n 个，共 $adgod_b 字节（只报告，点「处理」可勾选删除）\"; "
            + "echo \"STAT=$adgod_n|$adgod_b\"; rm -rf \"$T\"";
    }

    /** 数据库瘦身：integrity_check 通过才 VACUUM，失败跳过，绝不删库文件。 */
    private static String dbVacuum() {
        return head("数据库瘦身") + tmpInit()
            + "if ! command -v sqlite3 >/dev/null 2>&1; then echo 'sqlite3 不存在，跳过数据库瘦身'; echo 'STAT=0|0'; rm -rf \"$T\"; "
            + "elif [ \"$ADGOD_EST\" = 1 ]; then "
            + "c=0; for db in /data/data/*/databases/*.db; do [ -f \"$db\" ] || continue; "
            + "case \"$db\" in *com.adgod.app*) continue;; esac; c=$((c+1)); done; "
            + "echo \"可优化数据库 $c 个（预估）\"; echo \"STAT=$c|0\"; "
            + "rm -rf \"$T\"; else "
            // 多库并行瘦身（最多 4 个 worker，每个 worker 批量处理 32 个库）；xargs 不支持 -P 时退串行。
            + "adgod_db_par=''; printf 'x\\n' | xargs -P 1 true >/dev/null 2>&1 && adgod_db_par='-P 4'; "
            + "find /data/data -maxdepth 3 -type f -name '*.db' -print0 2>/dev/null > \"$T/dbs\"; "
            + ": > \"$T/dbv.out\"; : > \"$T/dbv_skip\"; "
            + "xargs -0 -n 32 $adgod_db_par sh -c " + q("sq=$1; skipf=$2; shift 2; adgod_n=0; adgod_b=0; for db in \"$@\"; do [ -f \"$db\" ] || continue; "
            +   "case \"$db\" in *com.adgod.app*) continue;; esac; "
            +   "ok=$($sq \"$db\" 'PRAGMA integrity_check;' 2>/dev/null); "
            +   "[ \"$ok\" = ok ] || { printf '  跳过(校验失败) %s\\n' \"$db\" >> \"$skipf\"; continue; }; "
            +   "meta=$(stat -c '%s %u:%g' \"$db\" 2>/dev/null); before=${meta%% *}; own=${meta#* }; [ \"$own\" = \"$meta\" ] && own=''; "
            +   "$sq \"$db\" 'PRAGMA wal_checkpoint(TRUNCATE); VACUUM;' >/dev/null 2>&1 || continue; "
            +   "case \"$own\" in *:*) chown \"$own\" \"$db\" 2>/dev/null;; esac; "
            +   "after=$(stat -c %s \"$db\" 2>/dev/null); "
            +   "case \"$before\" in \"\"|*[!0-9]*) before=0;; esac; "
            +   "case \"$after\" in \"\"|*[!0-9]*) after=0;; esac; "
            +   "freed=0; [ \"$before\" -gt \"$after\" ] && freed=$((before-after)); "
            +   "adgod_n=$((adgod_n+1)); adgod_b=$((adgod_b+freed)); done; "
            +   "if [ \"$adgod_n\" -gt 0 ]; then printf '%s %s\\n' \"$adgod_n\" \"$adgod_b\"; fi")
            + " sh sqlite3 \"$T/dbv_skip\" < \"$T/dbs\" >> \"$T/dbv.out\" 2>/dev/null; "
            + "adgod_read_sum \"$T/dbv.out\"; n=$adgod_n; b=$adgod_b; "
            + "[ ! -s \"$T/dbv_skip\" ] || cat \"$T/dbv_skip\"; "
            + "echo \"VACUUM $n 个数据库，释放 $b 字节\"; echo \"STAT=$n|$b\"; rm -rf \"$T\"; fi";
    }


    // ------------------------------------------------- 新增：内存整理 / 空文件夹 / 日志文件

    /** 一次性内存整理：drop_caches + am kill-all，报告前后可用内存，不常驻不压制。 */
    private static String memTrimScript() {
        return head("内存整理")
            + "if [ \"$ADGOD_EST\" = 1 ]; then echo '预估：内存整理不删文件'; echo 'STAT=0|0'; else "
            + "before=''; while read -r adgod_k adgod_v adgod_rest; do case \"$adgod_k\" in MemAvailable:) before=$adgod_v; break;; esac; done < /proc/meminfo 2>/dev/null; "
            + "case \"$before\" in ''|*[!0-9]*) before=0;; esac; "
            + "sync 2>/dev/null; echo 3 > /proc/sys/vm/drop_caches 2>/dev/null; "
            + "am kill-all >/dev/null 2>&1; sleep 1; "
            + "after=''; while read -r adgod_k adgod_v adgod_rest; do case \"$adgod_k\" in MemAvailable:) after=$adgod_v; break;; esac; done < /proc/meminfo 2>/dev/null; "
            + "case \"$after\" in ''|*[!0-9]*) after=0;; esac; "
            + "echo \"可用内存 $((before/1024))MB -> $((after/1024))MB\"; "
            + "echo 'STAT=0|0'; fi";
    }

    /** 全存储空文件夹深度清理：单次自底向上遍历 + rmdir（删除失败即非空），嵌套空目录一轮清完；保护相册类目录、Android 子树与回收站。 */
    private static String emptyDirScript() {
        String args = "'" + SD + "' -depth -mindepth 2 -type d "
            + "! -path '*/.adgod-trash*' ! -path " + q(SD + "/Android") + " ! -path " + q(SD + "/Android/*") + " "
            + "! -path '*/DCIM*' ! -path '*/Pictures*' "
            + "! -path '*/Movies*' ! -path '*/Music*'";
        return head("空文件夹深度清理") + tmpInit() + "d2=0; : > \"$L2\"; "
            // 预估只统计当前已为空的目录（口径与旧首轮一致）；执行列出全部目录，
            // find -depth 先子后父，rmdir 对非空目录直接失败，父目录轮到时可一次删掉。
            + "if [ \"$ADGOD_EST\" = 1 ]; then find " + args + " -empty -print0 2>/dev/null > \"$L2\"; "
            + "else find " + args + " -print0 2>/dev/null > \"$L2\"; fi; "
            + "c=$(adgod_rmdir_list \"$L2\"); d2=$((d2+c)); "
            + "rm -rf \"$T\"; echo \"删除空文件夹 $d2 个\"; echo \"STAT=$d2|0\"";
    }

    /** 7 天前的日志/临时/备份文件（Download + Android/data），通用入口只预估，删除必须走单项勾选。 */
    private static String logFilesScript() {
        return head("日志/临时文件清理") + tmpInit()
            + "adgod_find '" + SD + "/Download' '" + SD + "/Android/data' -maxdepth 6 -type f "
            + "\\( -iname '*.log' -o -iname '*.tmp' -o -iname '*.bak' -o -iname '*.old' \\) "
            + "-mtime +7 ! -path '*/.adgod-trash/*' >> \"$L\"; "
            + "adgod_rm_list \"$L\" \"$R\"; " + tailFiles();
    }

    // ------------------------------------------------- 新增分析：缓存排行 / 应用占用 / 失效链接

    private static String cacheTopScan() {
        return head("应用缓存排行")
            + "echo '缓存占用 TOP30（点「处理」可勾选清理）：'; "
            // 两个根目录一次 find、一个 xargs 批次、一次 du；缺失的根只报 stderr 并继续。
            + "find /data/data '" + SD + "/Android/data' -mindepth 2 -maxdepth 2 -type d "
            + "\\( -name cache -o -name code_cache \\) -print0 2>/dev/null "
            + "| xargs -0 -n 256 sh -c '[ $# -gt 0 ] && du -sk \"$@\" 2>/dev/null' sh "
            + "| sort -rn " + sizeFormatPipe("[ \"$adgod_kb\" -gt 1024 ] || continue; ", 30)
            + "; "
            + "echo 'STAT=0|0'";
    }

    /**
     * du -sk 输出的 KB 排行在 shell 内格式化为 MB：与 awk %.1f 保持同一舍入
     * （四舍六入、恰好 .5 取偶）与宽度；不启动 awk。minCondition 可附加过滤条件。
     * 计数到 limit 条后直接停止读取：省掉下游 head 进程，也不再为不会显示的行做格式化。
     */
    private static String sizeFormatPipe(String minCondition, int limit) {
        return "| { adgod_fmtn=0; while read -r adgod_kb adgod_rest; do case \"$adgod_kb\" in ''|*[!0-9]*) continue;; esac; "
            + minCondition
            + "adgod_q=$((adgod_kb*10/1024)); adgod_r=$((adgod_kb*10%1024)); "
            + "if [ \"$adgod_r\" -gt 512 ] || { [ \"$adgod_r\" -eq 512 ] && [ $((adgod_q%2)) -eq 1 ]; }; then adgod_q=$((adgod_q+1)); fi; "
            + "printf '%8s MB  %s\\n' \"$((adgod_q/10)).$((adgod_q%10))\" \"$adgod_rest\"; "
            + "adgod_fmtn=$((adgod_fmtn+1)); [ \"$adgod_fmtn\" -lt " + limit + " ] || break; done; }";
    }

    private static String appTopScan() {
        String format = sizeFormatPipe("", 20);
        return head("应用占用排行")
            + "echo '== 内部数据 /data/data TOP20 =='; "
            + "du -sk /data/data/* 2>/dev/null | sort -rn " + format + "; "
            + "echo '== 外部数据 " + SD + "/Android/data TOP20 =='; "
            + "du -sk '" + SD + "/Android/data'/* 2>/dev/null | sort -rn " + format + "; "
            + "echo 'STAT=0|0'";
    }

    private static String brokenLinkScan() {
        // xargs 可能分成多批：每批从上一次的计数文件继续累计，显示上限 50 为全局上限；
        // 直接用 read 读取计数文件，省掉 cat 子进程，计数口径与单批一致。
        return head("失效链接扫描") + tmpInit()
            + "find '" + SD + "' -type l -print0 2>/dev/null > \"$L\"; "
            + "xargs -0 sh -c 'out=$1; shift; n=0; [ -f \"$out\" ] && read -r n < \"$out\" 2>/dev/null; "
            + "[ -n \"$n\" ] || n=0; case \"$n\" in *[!0-9]*) n=0;; esac; "
            + "for f in \"$@\"; do [ -e \"$f\" ] && continue; "
            + "n=$((n+1)); [ \"$n\" -le 50 ] && printf \"失效链接: %s\\n\" \"$f\"; done; "
            + "echo \"$n\" > \"$out\" ' sh \"$T/n\" < \"$L\" 2>/dev/null; "
            + "n=0; [ -f \"$T/n\" ] && read -r n < \"$T/n\" 2>/dev/null; "
            + "case \"$n\" in ''|*[!0-9]*) n=0;; esac; "
            + "rm -rf \"$T\"; echo \"共 $n 个失效链接（点「处理」勾选删除）\"; echo \"STAT=$n|0\"";
    }

    // ------------------------------------------------- 勾选处理（扫描→勾选→删除）
    // 路径字段始终使用规范 Base64；大小、哈希排序等中间文件也不存裸路径。
    // 完成标记缺失、协议无效或 root 输出截断时，UI 必须拒绝整批候选。

    /** 可选删除任务 id 集合，避免 isSelectable 重复字符串比较。 */
    private static final java.util.Set<String> SELECTABLE_TASK_IDS =
            new java.util.HashSet<String>(java.util.Arrays.asList(
                    "apkclean", "oldfile", "corpse", "dupscan", "cachetop", "logfiles", "brokenlink"));

    public static boolean isSelectable(String id) {
        return id != null && SELECTABLE_TASK_IDS.contains(id);
    }

    /**
     * base64 编码函数：优先 `base64 -w 0`（GNU/toybox 都支持），不支持时退回 tr 去换行。
     * 探测结果缓存进 ADGOD_B64_OPT，每个脚本只探测一次；长路径换行不会破坏编码。
     */
    private static String base64Functions() {
        return "if [ -z \"${ADGOD_B64_OPT+x}\" ]; then ADGOD_B64_OPT=''; "
             + "base64 -w 0 </dev/null >/dev/null 2>&1 && ADGOD_B64_OPT='-w 0'; export ADGOD_B64_OPT; fi; "
             // 支持 -w 0 时直接把 base64 输出到调用方的命令替换，省掉一次内部子 shell；
             // 不支持时才捕获输出并调用 tr 去掉换行。
             + "adgod_b64() { if [ -n \"$ADGOD_B64_OPT\" ]; then "
             + "printf '%s' \"$1\" | base64 $ADGOD_B64_OPT 2>/dev/null; return; fi; "
             + "adgod_encoded=$(printf '%s' \"$1\" | base64 2>/dev/null) || return 1; "
             + "printf '%s' \"$adgod_encoded\" | tr -d '\\r\\n'; }; "
             // 纯 shell 校验规范 Base64：非空、字符集、长度为 4 的倍数、填充位置与长度余数正确。
             + "adgod_b64_valid() { adgod_b64in=$1; [ -n \"$adgod_b64in\" ] || return 1; "
             + "case \"$adgod_b64in\" in *[!ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=]*) return 1;; esac; "
             + "[ $(( ${#adgod_b64in} % 4 )) = 0 ] || return 1; "
             + "adgod_pad=0; adgod_chk=$adgod_b64in; "
             + "case \"$adgod_chk\" in *=) adgod_pad=1; adgod_chk=${adgod_chk%=};; esac; "
             + "case \"$adgod_chk\" in *=) adgod_pad=2; adgod_chk=${adgod_chk%=};; esac; "
             + "case \"$adgod_chk\" in *'='*) return 1;; esac; "
             + "case \"$adgod_pad\" in 0) [ $(( ${#adgod_chk} % 4 )) = 0 ] || return 1;; "
             + "1) [ $(( ${#adgod_chk} % 4 )) = 3 ] || return 1;; "
             + "2) [ $(( ${#adgod_chk} % 4 )) = 2 ] || return 1;; esac; }; ";
    }

    private static String selectionProtocolFunctions() {
        return base64Functions()
            + "adgod_emit_item() { adgod_encoded=$(adgod_b64 \"$2\") || return 1; [ -n \"$adgod_encoded\" ] || return 1; printf 'ADGOD_ITEM_B64\\t%s\\t%s\\n' \"$1\" \"$adgod_encoded\"; }; "
            + "adgod_decode_item() { adgod_b64_valid \"$1\" || return 1; ADGOD_DECODED=$(printf '%s' \"$1\" | base64 -d 2>/dev/null && printf '.') || return 1; ADGOD_DECODED=${ADGOD_DECODED%.}; [ -n \"$ADGOD_DECODED\" ]; }; ";
    }

    /** 制表符变量：prelude 定义一次，其它脚本只读变量不再 fork。 */
    private static String tabVar() {
        return "ADGOD_TAB=${ADGOD_TAB-}; [ -n \"$ADGOD_TAB\" ] || ADGOD_TAB='\t'; export ADGOD_TAB; ";
    }

    /**
     * 拆分一条候选记录，得到 `sz` 与 `f`。
     *
     * `find -printf 'S%s\t%p\0'` 支持时记录自带大小（S 前缀标明大小在前），
     * 不再逐文件 stat；不支持时记录就是裸路径，退回 stat。裸路径必然以 / 开头
     * （find 根都是绝对路径），不会被误认成 S 记录。
     */
    private static String selectionRecordSplit() {
        return "adgod_rec() { case \"$1\" in S*) adgod_rs=${1#S}; sz=${adgod_rs%%\"$ADGOD_TAB\"*}; "
             + "case \"$sz\" in ''|*[!0-9]*) sz=0;; esac; f=${adgod_rs#*\"$ADGOD_TAB\"};; "
             + "*) f=$1; sz=$(stat -c %s \"$f\" 2>/dev/null) || sz=0; case \"$sz\" in ''|*[!0-9]*) sz=0;; esac;; esac; }; ";
    }

    /** 探测函数在 prelude 里已有定义时直接复用，避免 deleteSelectedScript 重复定义。 */
    private static String ensureSizeProbe() {
        return "command -v adgod_pf >/dev/null 2>&1 || { " + sizeProbeFunction() + "}; ";
    }

    private static String selectionTmpInit() {
        return "command -v base64 >/dev/null 2>&1 && command -v readlink >/dev/null 2>&1 || exit 1; T=$(mktemp -d /data/local/tmp/.adgod-selection.XXXXXX 2>/dev/null) || T=$(mktemp -d /tmp/.adgod-selection.XXXXXX) || exit 1; trap 'rm -rf \"$T\"' EXIT; trap 'exit 1' HUP INT TERM; L=\"$T/lst\"; R=\"$T/res\"; : > \"$L\" || exit 1; : > \"$R\" || exit 1; ";
    }

    private static String selectionPathGuard() {
        // 勾选项目通常集中在少数目录：缓存上次父目录的 realpath，避免每文件一次 readlink；
        // 调用方已用 [ ! -L "$f" ] 排除最终项是链接，因此非链接文件只需校验父目录 realpath。
        return "ADGOD_SEL_ROOT_KEY=''; ADGOD_SEL_ROOT_REAL=''; ADGOD_SEL_PARENT_KEY=''; ADGOD_SEL_PARENT_REAL=''; "
            + "adgod_selection_realpath() { ADGOD_REAL=$(readlink -f \"$1\" 2>/dev/null && printf '.') || return 1; ADGOD_REAL=${ADGOD_REAL%.}; ADGOD_REAL=${ADGOD_REAL%?}; [ -n \"$ADGOD_REAL\" ]; }; "
            + "adgod_selection_root_real() { if [ \"$ADGOD_SEL_ROOT_KEY\" = \"$1\" ]; then ADGOD_REAL=$ADGOD_SEL_ROOT_REAL; return 0; fi; "
            + "adgod_selection_realpath \"$1\" || return 1; ADGOD_SEL_ROOT_KEY=$1; ADGOD_SEL_ROOT_REAL=$ADGOD_REAL; }; "
            + "adgod_selection_parent_real() { if [ \"$ADGOD_SEL_PARENT_KEY\" = \"$1\" ]; then ADGOD_REAL=$ADGOD_SEL_PARENT_REAL; return 0; fi; "
            + "adgod_selection_realpath \"$1\" || return 1; ADGOD_SEL_PARENT_KEY=$1; ADGOD_SEL_PARENT_REAL=$ADGOD_REAL; }; "
            + "adgod_selection_safe() { adgod_f=$1; adgod_root=$2; adgod_link=$3; case \"$adgod_f\" in \"$adgod_root\"/*) ;; *) return 1;; esac; adgod_selection_root_real \"$adgod_root\" || return 1; adgod_expected=\"$ADGOD_REAL/${adgod_f#\"$adgod_root\"/}\"; adgod_selection_parent_real \"${adgod_f%/*}\" || return 1; [ \"$ADGOD_REAL\" = \"${adgod_expected%/*}\" ]; }; ";
    }

    /** 规则根必须在扫描和删除两端相同；拒绝路径别名、目录根和回收站。 */
    private static String selectionRoot(String id, String path) {
        if (!isSelectable(id) || path == null || !path.startsWith("/")
                || path.indexOf('\0') >= 0 || path.contains("//") || path.endsWith("/")) return null;
        // 单遍扫描路径组件，避免 split 分配。
        int segStart = 0;
        for (int i = 0; i <= path.length(); i++) {
            if (i == path.length() || path.charAt(i) == '/') {
                int len = i - segStart;
                if (len == 1 && path.charAt(segStart) == '.') return null;
                if (len == 2 && path.charAt(segStart) == '.' && path.charAt(segStart + 1) == '.') return null;
                if (len == 12 && path.regionMatches(segStart, ".adgod-trash", 0, 12)) return null;
                segStart = i + 1;
            }
        }
        String[] roots;
        if ("apkclean".equals(id)) roots = new String[]{SD + "/Download"};
        else if ("oldfile".equals(id)) roots = new String[]{SD + "/Download", SD + "/DCIM/Screenshots", SD + "/Pictures/Screenshots"};
        else if ("logfiles".equals(id)) roots = new String[]{SD + "/Download", SD + "/Android/data"};
        else if ("corpse".equals(id)) roots = new String[]{SD + "/Android/data", SD + "/Android/obb", "/data/data"};
        else if ("cachetop".equals(id)) roots = new String[]{"/data/data", SD + "/Android/data"};
        else roots = new String[]{SD};
        for (String root : roots) {
            if (!path.startsWith(root + "/")) continue;
            String relative = path.substring(root.length() + 1);
            if ("corpse".equals(id) && !SELECTION_CORPSE_PATTERN.matcher(relative).matches()) continue;
            if ("cachetop".equals(id) && !SELECTION_CACHETOP_PATTERN.matcher(relative).matches()) continue;
            return root;
        }
        return null;
    }

    public static boolean isSelectionPathAllowed(String id, String path) {
        return selectionRoot(id, path) != null;
    }

    /**
     * 勾选扫描的候选清单：支持 -printf 时每条记录自带大小（`S大小<TAB>路径\0`），
     * 下游不必再为每个候选 fork 一次 stat；不支持时退回裸路径 -print0。
     * 两种记录都用 NUL 分隔，路径里的换行/TAB 不会拆记录。
     */
    private static String selectionFind(String root, String predicate, boolean append) {
        return selectionFind(root, predicate, append, true);
    }

    /** strict=true 用于勾选候选（失败必须中止）；只读报告允许部分结果。 */
    private static String selectionFind(String root, String predicate, boolean append, boolean strict) {
        String redirect = (append ? ">>" : ">") + " \"$L\"";
        String fail = strict ? " || exit 1" : "";
        return "if [ -d " + q(root) + " ]; then "
                + "if adgod_pf; then find " + q(root) + " " + predicate
                + " ! -path '*/.adgod-trash' ! -path '*/.adgod-trash/*' -printf 'S%s\\t%p\\0' 2>/dev/null " + redirect + fail + "; "
                + "else find " + q(root) + " " + predicate
                + " ! -path '*/.adgod-trash' ! -path '*/.adgod-trash/*' -print0 2>/dev/null " + redirect + fail + "; fi; fi; ";
    }

    /** 两个根目录共用同一判定条件时合并为一次 find（两个根都存在或其一存在时继续，缺失根静默）。 */
    private static String selectionFindPair(String root1, String root2, String predicate, boolean append, boolean strict) {
        String redirect = (append ? ">>" : ">") + " \"$L\"";
        String fail = strict ? " || exit 1" : "";
        return "if [ -d " + q(root1) + " ] || [ -d " + q(root2) + " ]; then "
                + "if adgod_pf; then find " + q(root1) + " " + q(root2) + " " + predicate
                + " ! -path '*/.adgod-trash' ! -path '*/.adgod-trash/*' -printf 'S%s\\t%p\\0' 2>/dev/null " + redirect + fail + "; "
                + "else find " + q(root1) + " " + q(root2) + " " + predicate
                + " ! -path '*/.adgod-trash' ! -path '*/.adgod-trash/*' -print0 2>/dev/null " + redirect + fail + "; fi; fi; ";
    }

    /** 逐记录处理候选；body 里可用 $f（路径）与 $sz（大小）。 */
    private static String selectionWorker(String body) {
        return "xargs -0 -n 256 sh -c " + q(selectionProtocolFunctions() + selectionRecordSplit() + "for r in \"$@\"; do adgod_rec \"$r\"; " + body + "done")
                + " sh < \"$L\" 2>/dev/null || exit 1; ";
    }

    /** 返回完整、无歧义的当前候选；不做任何文件处理。 */
    public static String scanListScript(Context c, String id) {
        if (!isSelectable(id)) return "echo '该任务不支持勾选处理' >&2; exit 1";
        String item = "adgod_emit_item \"$sz\" \"$f\" || exit 1; ";
        String regular = "[ -f \"$f\" ] && [ ! -L \"$f\" ] || continue; " + item;
        String body;
        if ("apkclean".equals(id)) {
            body = selectionFind(SD + "/Download", "-type f \\( -iname '*.apk' -o -iname '*.apks' -o -iname '*.xapk' \\)", false)
                    + selectionWorker(regular);
        } else if ("oldfile".equals(id)) {
            String config = cfg(c, "scan.md");
            int dlDays = valInt(config, "旧文件天数", 90), shotDays = valInt(config, "截图天数", 180);
            body = selectionFind(SD + "/Download", "-type f -size +10M -mtime +" + dlDays, false)
                    + selectionFindPair(SD + "/DCIM/Screenshots", SD + "/Pictures/Screenshots", "-type f -mtime +" + shotDays, true, true)
                    + selectionWorker(regular);
        } else if ("corpse".equals(id)) {
            body = "ADGOD_LF='\n'; ADGOD_CR='\r'; pm list packages --user 0 > \"$T/packages\" 2>/dev/null || exit 1; "
                    + installedPackagesInit()
                    + "[ \"$ADGOD_HAS_PKG\" = 1 ] || exit 1; "
                    + ": > \"$T/corpse_dirs\"; "
                    + "for base in '" + SD + "/Android/data' '" + SD + "/Android/obb' /data/data; do "
                    + "[ -d \"$base\" ] || continue; for f in \"$base\"/*; do [ -d \"$f\" ] && [ ! -L \"$f\" ] || continue; "
                    + "pkg=${f##*/}; case \"$pkg\" in *.*) ;; *) continue;; esac; "
                    + "case \"$pkg\" in *[!A-Za-z0-9_.]*|android|com.android.*|com.google.android.*) continue;; esac; "
                    + "case \"$pkg\" in .*|*.|*..*) continue;; esac; "
                    + "adgod_is_installed \"$pkg\" && continue; "
                    + "printf '%s\\n' \"$f\" >> \"$T/corpse_dirs\"; "
                    + "done; done; "
                    // 批量 du：包名合法字符无空白/换行，256 个目录一次 du -sk；
                    // 输出行数与候选数不一致时（不可读/删除竞态）逐项回退，统计口径不变。
                    + "if [ -s \"$T/corpse_dirs\" ]; then "
                    // 批量 du 只读不写，xargs 支持 -P 时 4 路并行分片；输出行自包含大小与路径，顺序无关，
                    // 后续只按行数与候选数比对，不足时仍逐项回退。
                    + "adgod_p=''; printf 'x\\n' | xargs -P 1 true >/dev/null 2>&1 && adgod_p='-P 4'; "
                    + "xargs -n 256 $adgod_p du -sk 2>/dev/null < \"$T/corpse_dirs\" > \"$T/corpse_sizes\"; "
                    + "adgod_want=$(wc -l < \"$T/corpse_dirs\"); adgod_got=$(wc -l < \"$T/corpse_sizes\"); "
                    + "if [ \"$adgod_got\" = \"$adgod_want\" ]; then "
                    + "while read -r adgod_sz adgod_f; do case \"$adgod_sz\" in ''|*[!0-9]*) adgod_sz=0;; esac; "
                    + "adgod_emit_item \"$((adgod_sz*1024))\" \"$adgod_f\" || exit 1; done < \"$T/corpse_sizes\"; "
                    + "else while IFS= read -r adgod_f; do "
                    + "adgod_du=$(du -sk \"$adgod_f\" 2>/dev/null) || adgod_du=''; adgod_sz=${adgod_du%%[!0-9]*}; "
                    + "case \"$adgod_sz\" in ''|*[!0-9]*) adgod_sz=0;; esac; "
                    + "adgod_emit_item \"$((adgod_sz*1024))\" \"$adgod_f\" || exit 1; done < \"$T/corpse_dirs\"; fi; fi; ";
        } else if ("dupscan".equals(id)) {
            int minMb = valInt(cfg(c, "scan.md"), "重复最小MB", 1);
            body = selectionFind(SD, "-type f -size +" + minMb + "M", false)
                    + "{ " + selectionWorker("[ -f \"$f\" ] && [ ! -L \"$f\" ] || continue; "
                        + "e=$(adgod_b64 \"$f\") || exit 1; [ -n \"$e\" ] || exit 1; "
                        + "printf '%s\\t%s\\n' \"$sz\" \"$e\" || exit 1; ")
                    + "} > \"$T/sized\" 2>/dev/null || exit 1; "
                    + "sort -n \"$T/sized\" > \"$T/sized.n\" || exit 1; "
                    + groupSizesScript()
                    + hashShards("$T/cand", "sz e",
                        "adgod_decode_item \"$e\" || exit 1; "
                        + "f=$ADGOD_DECODED; [ -f \"$f\" ] && [ ! -L \"$f\" ] || continue; "
                        + "h=$(sha256sum < \"$f\" 2>/dev/null) || exit 1; h=${h%% *}; [ \"${#h}\" -eq 64 ] || continue; "
                        + "case \"$h\" in *[!a-f0-9]*) continue;; esac; "
                        + "printf '%s\\t%s\\t%s\\n' \"$h\" \"$sz\" \"$e\" >> \"$T/hashed.$k\" || exit 1; ")
                    + "adgod_ph=''; while IFS=\"$ADGOD_TAB\" read -r adgod_h adgod_sz adgod_e || [ -n \"$adgod_h\" ]; do "
                    + "if [ \"$adgod_h\" = \"$adgod_ph\" ]; then "
                    + "printf 'ADGOD_ITEM_B64\\t%s\\t%s\\n' \"$adgod_sz\" \"$adgod_e\" || exit 1; "
                    + "else adgod_ph=$adgod_h; fi; done < \"$T/hsorted\"; ";
        } else if ("logfiles".equals(id)) {
            String predicate = "-maxdepth 6 -type f \\( -iname '*.log' -o -iname '*.tmp' -o -iname '*.bak' -o -iname '*.old' \\) -mtime +7";
            body = selectionFind(SD + "/Download", predicate, false)
                    + selectionFind(SD + "/Android/data", predicate, true) + selectionWorker(regular);
        } else if ("cachetop".equals(id)) {
            String worker = displayShFunction() + selectionProtocolFunctions()
                    // 批量 du：每 256 个目录一次 du -sk；含 TAB/换行/CR 的异常路径退回逐项测。
                    // 并行 worker 把输出写入各自 PID 文件，最终由 sort 多文件合并，避免同行交错。
                    + "tdir=$1; shift; adgod_safe=1; for f in \"$@\"; do case \"$f\" in *\"$ADGOD_TAB\"*|*\"$ADGOD_LF\"*|*\"$ADGOD_CR\"*) adgod_safe=0;; esac; done; "
                    + "if [ \"$adgod_safe\" = 1 ]; then du -sk \"$@\" 2>/dev/null | { while IFS=\"$ADGOD_TAB\" read -r adgod_sz f; do "
                    + "adgod_sz=${adgod_sz%%[!0-9]*}; case \"$adgod_sz\" in ''|*[!0-9]*) continue;; esac; "
                    + "[ \"$adgod_sz\" -gt 1024 ] || continue; adgod_emit_item \"$((adgod_sz*1024))\" \"$f\" >> \"$tdir/top.$$\" || exit 1; done; }; "
                    + "else for f in \"$@\"; do adgod_du=$(du -sk \"$f\" 2>/dev/null) || adgod_du=''; adgod_sz=${adgod_du%%[!0-9]*}; "
                    + "case \"$adgod_sz\" in ''|*[!0-9]*) continue;; esac; [ \"$adgod_sz\" -gt 1024 ] || continue; "
                    + "adgod_emit_item \"$((adgod_sz*1024))\" \"$f\" >> \"$tdir/top.$$\" || exit 1; done; fi";
            body = "adgod_p=''; printf 'x\\n' | xargs -P 1 true >/dev/null 2>&1 && adgod_p='-P 4'; "
                    + ": > \"$T/top.base\"; "
                    + "find /data/data '" + SD + "/Android/data' -mindepth 2 -maxdepth 2 -type d "
                    + "\\( -name cache -o -name code_cache \\) -print0 2>/dev/null "
                    + "| xargs -0 -n 256 $adgod_p sh -c " + q(worker) + " sh \"$T\"; "
                    // 排序流直接输出前 30 行后停止：不再经过 head 进程。
                    + "sort -k2,2nr \"$T\"/top.* | { adgod_rows=0; while IFS= read -r adgod_row; do "
                    + "printf '%s\\n' \"$adgod_row\"; adgod_rows=$((adgod_rows+1)); "
                    + "[ \"$adgod_rows\" -lt 30 ] || break; done; }; ";
        } else {
            body = "if [ -d '" + SD + "' ]; then find '" + SD + "' -type l ! -path '*/.adgod-trash' ! -path '*/.adgod-trash/*' -print0 > \"$L\" 2>/dev/null || exit 1; "
                    + "xargs -0 -n 256 sh -c " + q(selectionProtocolFunctions()
                        + "for f in \"$@\"; do [ -L \"$f\" ] && [ ! -e \"$f\" ] || continue; adgod_emit_item 0 \"$f\" || exit 1; done")
                    + " sh < \"$L\" 2>/dev/null || exit 1; fi; ";
        }
        return selectionTmpInit() + ensureSizeProbe() + tabVar() + selectionProtocolFunctions() + body + "printf 'ADGOD_SCAN_DONE\\n'; ";
    }

    /** 仅处理本任务当前候选中的勾选路径；不接受旧的 dirs 布尔授权。 */
    public static String deleteSelectedScript(Context c, String id, List<String> paths) {
        if (!isSelectable(id) || paths == null || paths.isEmpty()) return "echo '没有已授权的勾选项目' >&2; exit 1";
        boolean trash = "1".equals(val(cfg(c, "config.md"), "回收站"));
        boolean dirs = "corpse".equals(id) || "cachetop".equals(id);
        boolean link = "brokenlink".equals(id);
        StringBuilder sb = new StringBuilder(prelude(trash));
        sb.append(selectionPathGuard());
        sb.append("ADGOD_SELECTION_DIR=$(mktemp -d /data/local/tmp/.adgod-delete.XXXXXX 2>/dev/null) || ADGOD_SELECTION_DIR=$(mktemp -d /tmp/.adgod-delete.XXXXXX) || exit 1; ");
        sb.append("trap 'rm -rf \"$ADGOD_SELECTION_DIR\"' EXIT; trap 'exit 1' HUP INT TERM; ");
        sb.append("if ( ").append(scanListScript(c, id)).append(" ) > \"$ADGOD_SELECTION_DIR/current\"; then :; else echo '候选复验失败，未处理文件' >&2; exit 1; fi; ");
        // 用 shell 参数展开同时完成完成标记校验与候选清单解析：一次读文件同时收集
        // 允许项并识别 ADGOD_SCAN_DONE，省掉单独一次 grep 与一次文件重读；
        // 并复用扫描阶段已算出的大小（文件来自 find -printf，目录来自批量 du），
        // 删除时不再逐文件 stat / 逐目录 du。
        sb.append("ADGOD_ALLOWED=''; ADGOD_SCAN_COMPLETE=0; while IFS= read -r adgod_l; do ");
        sb.append("case \"$adgod_l\" in ADGOD_SCAN_DONE) ADGOD_SCAN_COMPLETE=1;; ADGOD_ITEM_B64\"$ADGOD_TAB\"*\"$ADGOD_TAB\"*) ");
        sb.append("adgod_r=${adgod_l#*\"$ADGOD_TAB\"}; adgod_sz=${adgod_r%%\"$ADGOD_TAB\"*}; ");
        sb.append("adgod_e=${adgod_r#*\"$ADGOD_TAB\"}; ");
        sb.append("case \"$adgod_sz\" in ''|*[!0-9]*) adgod_sz=0;; esac; ");
        sb.append("case \"$adgod_e\" in ''|*\"$ADGOD_TAB\"*) ;; *) ADGOD_ALLOWED=\"$ADGOD_ALLOWED$ADGOD_LF$adgod_e$ADGOD_TAB$adgod_sz\";; esac;; esac; ");
        sb.append("done < \"$ADGOD_SELECTION_DIR/current\"; ADGOD_ALLOWED=\"$ADGOD_ALLOWED$ADGOD_LF\"; ");
        sb.append("[ \"$ADGOD_SCAN_COMPLETE\" = 1 ] || { echo '候选复验不完整' >&2; exit 1; }; ");
        sb.append("adgod_allowed_size() { adgod_sz=''; [ -n \"$1\" ] || return 1; ");
        sb.append("case \"$ADGOD_ALLOWED\" in *\"$ADGOD_LF$1$ADGOD_TAB\"*) ");
        sb.append("adgod_r=${ADGOD_ALLOWED#*\"$ADGOD_LF$1$ADGOD_TAB\"}; adgod_sz=${adgod_r%%\"$ADGOD_LF\"*}; ");
        sb.append("case \"$adgod_sz\" in ''|*[!0-9]*) adgod_sz=0;; esac; return 0;; *) return 1;; esac; }; ");
        sb.append("n=0; b=0; i=0; adgod_selection_failed=0; ");
        if (trash) sb.append("adgod_stamp=$(date +%Y%m%d%H%M%S); adgod_lock_index || { echo '回收站索引加锁失败' >&2; exit 1; }; ");
        java.util.Set<String> seen = new java.util.HashSet<String>();
        for (String path : paths) {
            String root = selectionRoot(id, path);
            if (root == null || !seen.add(path)) continue;
            String encoded = android.util.Base64.encodeToString(path.getBytes(java.nio.charset.StandardCharsets.UTF_8), android.util.Base64.NO_WRAP);
            sb.append("f=").append(q(path)).append("; e=").append(q(encoded)).append("; ");
            sb.append("if adgod_allowed_size \"$e\" && adgod_selection_safe \"$f\" ")
                    .append(q(root)).append(link ? " 1" : " 0").append("; then ");
            sb.append(link ? "if [ -L \"$f\" ] && [ ! -e \"$f\" ]; then "
                    : dirs ? "if [ -d \"$f\" ] && [ ! -L \"$f\" ]; then "
                    : "if [ -f \"$f\" ] && [ ! -L \"$f\" ]; then ");
            if (trash) {
                sb.append("i=$((i+1)); dest=\"$ADGOD_TRASH_DIR/${adgod_stamp}_$$_${i}\"; ");
                sb.append("if adgod_trash_move_locked \"$f\" \"$dest\"; then n=$((n+1)); adgod_sanitize \"$f\"; printf '已移入回收站 %s\\n' \"$ADGOD_DISP\"; else adgod_selection_failed=1; adgod_sanitize \"$f\"; printf '移入回收站失败 %s\\n' \"$ADGOD_DISP\" >&2; fi; ");
            } else {
                sb.append(dirs ? "if rm -rf \"$f\" 2>/dev/null && [ ! -e \"$f\" ] && [ ! -L \"$f\" ]; then "
                        : "if rm -f \"$f\" 2>/dev/null && [ ! -e \"$f\" ] && [ ! -L \"$f\" ]; then ");
                sb.append("n=$((n+1)); b=$((b+adgod_sz)); adgod_sanitize \"$f\"; printf '已删除 %s\\n' \"$ADGOD_DISP\"; else adgod_selection_failed=1; adgod_sanitize \"$f\"; printf '删除失败 %s\\n' \"$ADGOD_DISP\" >&2; fi; ");
            }
            sb.append("fi; else adgod_sanitize \"$f\"; printf '跳过不再匹配或越界的候选 %s\\n' \"$ADGOD_DISP\" >&2; fi; ");
        }
        if (trash) sb.append("adgod_unlock_index; ");
        sb.append("echo \"处理 $n 项, $b 字节\"; echo \"STAT=$n|$b\"; [ \"$adgod_selection_failed\" = 0 ]");
        return sb.toString();
    }


    // ------------------------------------------------- 回收站恢复 / 清空

    public static String trashRestoreScript() {
        return trashShellFunctions() + "adgod_selected() { return 1; }; adgod_consume_index restore 1";
    }

    /** 清空也逐项消费索引，任何失败条目仍可查看及重试。 */
    public static String trashEmptyScript() {
        return trashShellFunctions() + "adgod_selected() { return 1; }; adgod_consume_index delete 1";
    }

    /** 字段使用 Base64；文件名中的 TAB/换行不再影响记录边界。 */
    public static String trashListScript() {
        return trashShellFunctions()
            + "adgod_lock_index || exit 1; "
            + "ADGOD_LIST_TMP=$(mktemp -d /data/local/tmp/.adgod-list.XXXXXX 2>/dev/null) || ADGOD_LIST_TMP=$(mktemp -d /tmp/.adgod-list.XXXXXX) || { adgod_unlock_index; echo '回收站临时目录创建失败' >&2; exit 1; }; "
            + "trap 'rm -rf \"$ADGOD_LIST_TMP\"' EXIT; trap 'exit 1' HUP INT TERM; "
            + "adgod_stage=\"$ADGOD_LIST_TMP/stage\"; adgod_safe_list=\"$ADGOD_LIST_TMP/safe\"; adgod_dusz=\"$ADGOD_LIST_TMP/sizes\"; "
            + ": > \"$adgod_stage\"; : > \"$adgod_safe_list\"; : > \"$adgod_dusz\"; adgod_safe_n=0; adgod_bad=0; "
            + "while IFS= read -r adgod_raw || [ -n \"$adgod_raw\" ]; do "
            + "adgod_parse_index_line \"$adgod_raw\" || { adgod_bad=$((adgod_bad+1)); continue; }; dest=$ADGOD_PARSED_DEST; orig=$ADGOD_PARSED_ORIG; "
            + "adgod_path_present \"$dest\" || continue; "
            + "adgod_db64=$ADGOD_PARSED_DEST_B64; adgod_ob64=$ADGOD_PARSED_ORIG_B64; "
            + "[ -n \"$adgod_db64\" ] || adgod_db64=$(adgod_b64 \"$dest\") || continue; "
            + "[ -n \"$adgod_ob64\" ] || adgod_ob64=$(adgod_b64 \"$orig\") || continue; "
            + "case \"$dest\" in *\"$ADGOD_TAB\"*|*\"$ADGOD_LF\"*|*\"$ADGOD_CR\"*) "
            + "adgod_du=$(du -sb \"$dest\" 2>/dev/null) || adgod_du=''; sz=${adgod_du%%[!0-9]*}; case \"$sz\" in ''|*[!0-9]*) sz=0;; esac; "
            + "printf '%s\\t%s\\t%s\\n' \"$sz\" \"$adgod_db64\" \"$adgod_ob64\" >> \"$adgod_stage\";; "
            + "*) printf '%s\\t%s\\t%s\\n' '-' \"$adgod_db64\" \"$adgod_ob64\" >> \"$adgod_stage\"; "
            + "printf '%s\\n' \"$dest\" >> \"$adgod_safe_list\"; adgod_safe_n=$((adgod_safe_n+1));; esac; "
            + "done < \"$ADGOD_INDEX_FILE\"; "
            + "if [ \"$adgod_bad\" -gt 0 ]; then echo \"回收站索引有 $adgod_bad 条无效记录已跳过\" >&2; fi; "
            + "if [ \"$adgod_safe_n\" -gt 0 ]; then "
            + "set --; exec 7< \"$adgod_safe_list\"; "
            + "while IFS= read -r adgod_sp; do set -- \"$@\" \"$adgod_sp\"; "
            + "if [ $# -ge 256 ]; then du -sb \"$@\" 2>/dev/null >> \"$adgod_dusz\"; set --; fi; done <&7; "
            + "if [ $# -gt 0 ]; then du -sb \"$@\" 2>/dev/null >> \"$adgod_dusz\"; fi; exec 7<&-; "
            + "adgod_cnt=$(wc -l < \"$adgod_dusz\" 2>/dev/null); case \"$adgod_cnt\" in ''|*[!0-9]*) adgod_cnt=-1;; esac; "
            + "if [ \"$adgod_cnt\" != \"$adgod_safe_n\" ]; then "
            + ": > \"$adgod_dusz\"; exec 7< \"$adgod_safe_list\"; "
            + "while IFS= read -r adgod_sp; do "
            + "adgod_du=$(du -sb \"$adgod_sp\" 2>/dev/null) || adgod_du=''; sz=${adgod_du%%[!0-9]*}; case \"$sz\" in ''|*[!0-9]*) sz=0;; esac; "
            + "printf '%s\\n' \"$sz\" >> \"$adgod_dusz\"; done <&7; exec 7<&-; fi; fi; "
            + "exec 8< \"$adgod_dusz\"; "
            + "while IFS=\"$ADGOD_TAB\" read -r sz adgod_db64 adgod_ob64; do "
            + "[ -n \"$adgod_db64\" ] || continue; "
            + "if [ \"$sz\" = '-' ]; then IFS= read -r adgod_duline <&8 || adgod_duline=''; "
            + "sz=${adgod_duline%%[!0-9]*}; case \"$sz\" in ''|*[!0-9]*) sz=0;; esac; fi; "
            + "printf 'ADGOD_ITEM_B64\\t%s\\t%s\\t%s\\n' \"$sz\" \"$adgod_db64\" \"$adgod_ob64\"; "
            + "done < \"$adgod_stage\"; exec 8<&-; "
            + "adgod_unlock_index; echo 'ADGOD_TRASH_DONE'; echo 'STAT=0|0'";
    }

    /** 只处理权威索引中与勾选路径对精确匹配的条目。 */
    public static String trashSelectedScript(java.util.List<String[]> items, boolean restore) {
        StringBuilder sb = new StringBuilder(trashShellFunctions());
        sb.append("adgod_selected() { case \"$1\" in ");
        boolean any = false;
        if (items != null) for (String[] item : items) {
            if (item == null || item.length != 2 || item[0] == null || item[1] == null) continue;
            if (any) sb.append('|');
            String key = java.util.Base64.getEncoder().encodeToString(item[0].getBytes(java.nio.charset.StandardCharsets.UTF_8))
                    + "\t" + java.util.Base64.getEncoder().encodeToString(item[1].getBytes(java.nio.charset.StandardCharsets.UTF_8));
            sb.append(RootShell.quote(key));
            any = true;
        }
        if (any) sb.append(") return 0;; ");
        sb.append("*) return 1;; esac; }; adgod_consume_index ")
                .append(restore ? "restore" : "delete").append(" 0");
        return sb.toString();
    }
}
