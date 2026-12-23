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
    private static final Pattern STAT_PATTERN =
            Pattern.compile("(?m)^[ \\t]*(?:STAT|EST)=([0-9]+)\\|([0-9]+)[ \\t\\r]*$");

    private static final Pattern PARTIAL_PATTERN =
            Pattern.compile("(?m)^[ \\t]*PARTIAL=([0-9]+)\\|([0-9]+)[ \\t\\r]*$");

    private static final String APP_DATA_BASES =
            "if [ -d /data/user/0 ]; then bases='/data/user/0 /data/user_de/0'; else bases='/data/data'; fi; ";

    private static final String[] COMMON_SCAN_DIRS = {
            "/data/local/tmp", "/cache", "/data/cache",
            SD + "/.cache", SD + "/cache", SD + "/tmp", SD + "/Download/.tmp"
    };

    // 第 330 轮：/data/log 只收 mtime+0，与其它崩溃/缓存根合并为一次 find（少一次 find+timeout）。
    private static final String LOG_ROOT_FILTER =
            "\\( ! -path '/data/log/*' -o -mtime +0 \\) ";

    /** 第 372 轮：/data/local/tmp 的日志/临时文件谓词（原独立 find，合并进主 find，用路径深度模拟 maxdepth 2）。 */
    private static final String LOG_FIND_TMP_PREDICATE =
            "\\( -path '/data/local/tmp/*' ! -path '/data/local/tmp/*/*/*' "
          + "\\( -name '*.log' -o -name '*.tmp' -o -name 'logcat*' \\) ! -path '*/.adgod.*' \\)";

    private static final String LOG_FIND_TAIL =
            "-mindepth 1 -type f \\( " + LOG_FIND_TMP_PREDICATE + " -o \\( ! -path '/data/local/tmp/*' " + LOG_ROOT_FILTER + "\\) \\) -print0";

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
        String script = batchScriptFor(c, ids, safeIds, skippedIds);
        if (script == null) {
            return new RootShell.Result(0, "没有可直接执行的任务；只读分析及需逐项勾选的任务已跳过。", "");
        }
        return RootShell.run(script, 900000L);
    }

    /**
     * 一键批处理脚本：公共函数前奏只注入一次，任务体各自在子 shell 中执行。
     * 此前每个任务都自带完整前奏，N 项任务重复 N 份（约 50~96KB/项）；子 shell 继承父
     * shell 的函数定义，任务之间的变量/退出仍互相隔离。
     */
    static String batchScriptFor(Context c, String[] ids, List<String> safeIds, List<String> skippedIds) {
        if (ids == null || ids.length == 0) return null;
        java.util.Map<String, String> cfgCache = new java.util.HashMap<String, String>();
        boolean trash = "1".equals(val(cfg(c, "config.md", cfgCache), "回收站"));
        List<String> bodies = new ArrayList<String>();
        for (String id : ids) {
            if (isSelectable(id) || isAnalysisTask(id)) {
                if (!skippedIds.contains(id)) skippedIds.add(id);
                continue;
            }
            if (safeIds.contains(id)) continue;
            String body = scriptBody(c, id, cfgCache, false, "trash1".equals(id));
            if (body != null) {
                safeIds.add(id);
                bodies.add(body);
            }
        }
        if (safeIds.isEmpty()) return null;
        // 白名单保护只对 trash1 生效；批次里有 trash1 时才注入白名单块。
        return runAllScript(safeIds, skippedIds, bodies,
                preludeForBatch(trash, safeIds.contains("trash1"),
                        needsRmdirList(safeIds), needsMvList(safeIds),
                        String.join("\n", bodies)));
    }

    /** 只有 empty / emptydir / trash1 的任务体会调用 adgod_rmdir_list。 */
    private static boolean needsRmdirList(List<String> ids) {
        return ids.contains("empty") || ids.contains("emptydir") || ids.contains("trash1");
    }

    /** 只有 guilei / mover（sortScript）的任务体会调用 adgod_mv_list。 */
    private static boolean needsMvList(List<String> ids) {
        return ids.contains("guilei") || ids.contains("mover");
    }

    /**
     * 批量共享前奏：回收站锁探测失败时不再 `exit 1` 中断整个批次，而是交给各任务子 shell
     * 的出口守卫逐项报失败，保持逐任务隔离与退出码展示（`exit 1` 在子 shell 中只结束该任务）。
     */
    private static String preludeForBatch(boolean trash, boolean white, boolean rmdir, boolean mv,
                                          String consumer) {
        // 批量任务体统一 ADGOD_EST=0，不注入预估分支。
        String p = prelude(trash, white, rmdir, mv, false, consumer, white);
        if (!trash) return p;
        String probe = "adgod_lock_index || exit 1; adgod_unlock_index; ";
        return p.replace(probe,
                "adgod_batch_lock=1; adgod_lock_index || adgod_batch_lock=0; "
                + "[ \"$adgod_batch_lock\" = 1 ] && adgod_unlock_index; ");
    }

    /** 共享前奏模式下每个任务子 shell 的开头：锁可用性守卫 + 单项脚本原有的 EST/TAG 复位。 */
    private static final String BATCH_TASK_PREFIX =
            "[ \"${adgod_batch_lock:-1}\" != 0 ] || { echo '回收站索引锁不可用，任务未执行' >&2; exit 1; }; "
            + "ADGOD_EST=0; ADGOD_TAG=''; ";

    /** 保留逐任务隔离与继续执行，同时把子脚本明确的非零退出状态传回 UI。 */
    private static String runAllScript(List<String> safeIds, List<String> skippedIds, List<String> scripts) {
        return runAllScript(safeIds, skippedIds, scripts, null);
    }

    /** sharedPrelude 非空时在批次开头注入一次，并给每个任务体加锁守卫与 EST/TAG 复位。 */
    private static String runAllScript(List<String> safeIds, List<String> skippedIds, List<String> scripts,
                                       String sharedPrelude) {
        StringBuilder sb = new StringBuilder();
        sb.append("echo '===== adgod 批量清理 (").append(safeIds.size()).append(" 项) ====='\n");
        if (!skippedIds.isEmpty()) {
            sb.append("echo '已跳过只读分析及需逐项勾选的任务: ")
              .append(String.join("、", skippedIds)).append("'\n");
        }
        sb.append("adgod_batch_failed=0\n");
        if (sharedPrelude != null) sb.append(sharedPrelude).append('\n');
        for (int i = 0; i < scripts.size(); i++) {
            sb.append("(\n");
            if (sharedPrelude != null) sb.append(BATCH_TASK_PREFIX);
            sb.append(scripts.get(i)).append("\n)\n");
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
        java.util.Map<String, String> cfgCache = new java.util.HashMap<String, String>();
        for (String id : ids) {
            String s = scriptFor(c, id, true, cfgCache);
            if (s != null) sb.append("(\n").append(s).append("\n)\n");
        }
        sb.append("echo '===== 预估完成 ====='\n");
        return sb.toString();
    }

    /** 从合并输出中解析 STAT=n|bytes（同时兼容 EST=n|bytes）；只认整行统计标记，累加饱和不溢出。 */
    public static long[] parseStats(String text) {
        long n = 0, b = 0;
        if (text == null) return new long[]{0, 0};
        Matcher m = STAT_PATTERN.matcher(text);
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

    /** 汇总超时前已完成的 PARTIAL=n|b 进度行，用于超时场景展示部分结果。 */
    public static long[] parsePartialStats(String text) {
        long n = 0, b = 0;
        if (text == null) return new long[]{0, 0};
        Matcher m = PARTIAL_PATTERN.matcher(text);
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
        return scriptFor(c, id, false, new java.util.HashMap<String, String>());
    }

    private static String scriptFor(Context c, String id, boolean estimate, java.util.Map<String, String> cfgCache) {
        // 逐项授权的任务从通用入口只能分析；真正删除必须走带任务 id 的勾选接口。
        boolean reportOnly = isAnalysisTask(id) || isSelectable(id);
        boolean est = estimate || reportOnly;
        // 任务体按 est 只生成实际可达的分支（执行固定 ADGOD_EST=0，预估/分析固定 ADGOD_EST=1）。
        boolean white = "trash1".equals(id);
        // 第 287 轮：单项 trash1 脚本（执行/预估）把白名单跳过函数写入 $T/wl.lib，
        // 各 worker 只 source 一次，不再各自内嵌白名单守卫。
        String body = scriptBody(c, id, cfgCache, est, white);
        if (body == null) return null;
        boolean trash = !estimate && !reportOnly
                && "1".equals(val(cfg(c, "config.md", cfgCache), "回收站"));
        boolean rmdir = "empty".equals(id) || "emptydir".equals(id) || "trash1".equals(id);
        boolean mv = "guilei".equals(id) || "mover".equals(id);
        if (est)
            return prelude(false, white, rmdir, mv, true, body, white) + "ADGOD_EST=1; ADGOD_TAG='[分析] '; " + body;
        return prelude(trash, white, rmdir, mv, false, body, white) + "ADGOD_EST=0; ADGOD_TAG=''; " + body;
    }

    /** 单项任务体（不含公共函数前奏）；未知 id 返回 null。 */
    private static String scriptBody(Context c, String id, java.util.Map<String, String> cfgCache, boolean est, boolean wlLib) {
        String body;
        if ("trash1".equals(id)) body = trashScript(c, cfgCache, est, wlLib);
        else if ("scan".equals(id)) body = scanScript();
        else if ("empty".equals(id)) body = emptyScript();
        else if ("logcat".equals(id)) body = logcatScript(est);
        else if ("f2fs".equals(id)) body = fstrimScript(c, cfgCache, est);
        else if ("app".equals(id)) body = appCacheScript();
        else if ("system".equals(id)) body = systemCacheScript();
        else if ("wx".equals(id)) body = imScript("微信", new String[]{"com.tencent.mm"}, true);
        else if ("qq".equals(id)) body = imScript("QQ/TIM", new String[]{"com.tencent.mobileqq", "com.tencent.tim"}, false);
        else if ("dy".equals(id)) body = videoScript();
        else if ("dex2".equals(id)) body = dex2Script(c, cfgCache, est);
        else if ("sjk".equals(id)) body = dbScript(c, cfgCache, est);
        else if ("guilei".equals(id)) body = sortScript(c, "file_sort.md", "文件归类", cfgCache, est);
        else if ("mover".equals(id)) body = sortScript(c, "mounter_mover.md", "MounterMover 归档", cfgCache, est);
        else if ("apkclean".equals(id)) body = apkClean();
        else if ("thumbclean".equals(id)) body = thumbClean();
        else if ("oldfile".equals(id)) body = oldFile(c, cfgCache);
        else if ("dbvacuum".equals(id)) body = dbVacuum(est);
        else if ("dupscan".equals(id)) body = dupScan(c, cfgCache);
        else if ("bigfiles".equals(id)) body = bigFiles(c, cfgCache);
        else if ("corpse".equals(id)) body = corpseScan();
        else if ("storage".equals(id)) body = storageScan();
        else if ("memtrim".equals(id)) body = memTrimScript(est);
        else if ("emptydir".equals(id)) body = emptyDirScript(est);
        else if ("logfiles".equals(id)) body = logFilesScript();
        else if ("cachetop".equals(id)) body = cacheTopScan();
        else if ("apptop".equals(id)) body = appTopScan();
        else if ("brokenlink".equals(id)) body = brokenLinkScan();
        else return null;
        return body;
    }

    public static boolean isAnalysisTask(String id) {
        if (id == null) return false;
        for (String[] task : TASKS) {
            if (id.equals(task[0])) return "analysis".equals(task[2]);
        }
        return false;
    }

    private static long timeoutFor(String id) {
        if ("dex2".equals(id) || "f2fs".equals(id) || "sjk".equals(id)) return 240000L;
        if ("app".equals(id) || "system".equals(id) || "guilei".equals(id) || "mover".equals(id)) return 180000L;
        if ("dupscan".equals(id) || "bigfiles".equals(id) || "corpse".equals(id) || "storage".equals(id) || "oldfile".equals(id) || "dbvacuum".equals(id) || "cachetop".equals(id) || "apptop".equals(id) || "emptydir".equals(id) || "logfiles".equals(id)) return 240000L;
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
            + "adgod_mv_stamp=${ADGOD_MV_STAMP:-}; [ -n \"$adgod_mv_stamp\" ] || { adgod_mv_stamp=$(date +%Y%m%d%H%M%S); ADGOD_MV_STAMP=$adgod_mv_stamp; }; adgod_mv_seq=0; "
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
        // 只导出换行/回车分隔符变量（白名单匹配与显示清洗直接内联使用）；旧 adgod_disp() 已无调用，删除。
        return "ADGOD_LF='\n'; ADGOD_CR='\r'; export ADGOD_LF ADGOD_CR; ";
    }

    /**
     * find / stat 能力探测：结果缓存进 ADGOD_PF，每个脚本最多探测一次。
     * 不能用 find 的退出码判断能力（不可读子目录也会非零），所以只探测一条根目录记录，
     * 并要求同时接受 %s/%p 与 \0 记录分隔。不支持 -printf 时退回 -print0 + 逐文件 stat。
     */
    private static String findPrintfProbeFunction() {
        return "adgod_pf() { if [ -z \"${ADGOD_PF:-}\" ]; then ADGOD_PF=0; "
            + "find / -maxdepth 0 -printf '%s\\t%p\\0' >/dev/null 2>&1 && ADGOD_PF=1; "
            + "fi; [ \"$ADGOD_PF\" = 1 ]; }; ";
    }

    /** 制表符变量只求值一次，避免 while read 每行都执行 IFS=$(printf '\t') 子进程。 */
    /** toybox/GNU base64 支持 -w 0 时缓存能力位（导出给子壳），避免每条路径再管道 tr 去换行。 */
    private static String base64Probe() {
        return "if [ -z \"${ADGOD_B64W:-}\" ]; then adgod_b64p=$(printf '%080d' 0 | base64 -w 0 2>/dev/null); "
             + "if [ \"${#adgod_b64p}\" -eq 108 ]; then ADGOD_B64W=1; else ADGOD_B64W=0; fi; export ADGOD_B64W; fi; ";
    }

    private static String base64CanonOnlyFunction() {
        return "adgod_b64_canon() { adgod_bc=$1; [ -n \"$adgod_bc\" ] || return 1; "
            + "case \"$adgod_bc\" in *[!A-Za-z0-9+/=]*) return 1;; esac; "
            + "adgod_bcn=${#adgod_bc}; [ $((adgod_bcn % 4)) -eq 0 ] || return 1; "
            + "adgod_bcp=0; adgod_bcb=$adgod_bc; "
            + "case \"$adgod_bc\" in *==) adgod_bcp=2; adgod_bcb=${adgod_bc%==};; *=) adgod_bcp=1; adgod_bcb=${adgod_bc%=};; esac; "
            + "case \"$adgod_bcb\" in *=*) return 1;; esac; [ -n \"$adgod_bcb\" ] || return 1; "
            + "if [ \"$adgod_bcp\" = 1 ] || [ \"$adgod_bcp\" = 2 ]; then "
            + "adgod_bcl=${adgod_bcb#\"${adgod_bcb%?}\"}; "
            + "adgod_bca='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'; "
            + "adgod_bcpf=${adgod_bca%%\"$adgod_bcl\"*}; adgod_bci=${#adgod_bcpf}; "
            + "if [ \"$adgod_bcp\" = 2 ]; then [ $((adgod_bci % 16)) -eq 0 ] || return 1; else [ $((adgod_bci % 4)) -eq 0 ] || return 1; fi; "
            + "fi; return 0; };";
    }

    /** Pure-shell canonical Base64 decode to a file: 4-char groups, printf %b octal bytes, zero forks. */
    private static String base64DecodeFunction() {
        return "adgod_b64_dec() { adgod_bin=$1; adgod_bo=$2; "
            + "adgod_bca='ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'; "
            + "adgod_out=''; adgod_brem=$adgod_bin; "
            + "while [ -n \"$adgod_brem\" ]; do "
            + "adgod_bg=${adgod_brem%\"${adgod_brem#????}\"}; adgod_brem=${adgod_brem#????}; "
            + "adgod_c1=${adgod_bg%\"${adgod_bg#?}\"}; adgod_bg=${adgod_bg#?}; "
            + "adgod_c2=${adgod_bg%\"${adgod_bg#?}\"}; adgod_bg=${adgod_bg#?}; "
            + "adgod_c3=${adgod_bg%\"${adgod_bg#?}\"}; adgod_bg=${adgod_bg#?}; adgod_c4=$adgod_bg; "
            + "adgod_p1=${adgod_bca%%\"$adgod_c1\"*}; adgod_v1=${#adgod_p1}; "
            + "adgod_p2=${adgod_bca%%\"$adgod_c2\"*}; adgod_v2=${#adgod_p2}; adgod_v3=0; adgod_v4=0; "
            + "[ \"$adgod_c3\" = = ] || { adgod_p3=${adgod_bca%%\"$adgod_c3\"*}; adgod_v3=${#adgod_p3}; }; "
            + "[ \"$adgod_c4\" = = ] || { adgod_p4=${adgod_bca%%\"$adgod_c4\"*}; adgod_v4=${#adgod_p4}; }; "
            + "adgod_e=''; adgod_b=$((adgod_v1*4 + adgod_v2/16)); "
            + "adgod_e=\"\\\\$((adgod_b/64))$(((adgod_b/8)%8))$((adgod_b%8))\"; "
            + "if [ \"$adgod_c3\" != = ]; then "
            + "adgod_b=$(((adgod_v2%16)*16 + adgod_v3/4)); "
            + "adgod_e=\"$adgod_e\\\\$((adgod_b/64))$(((adgod_b/8)%8))$((adgod_b%8))\"; "
            + "if [ \"$adgod_c4\" != = ]; then "
            + "adgod_b=$(((adgod_v3%4)*64 + adgod_v4)); "
            + "adgod_e=\"$adgod_e\\\\$((adgod_b/64))$(((adgod_b/8)%8))$((adgod_b%8))\"; fi; fi; "
            + "adgod_out=\"$adgod_out$adgod_e\"; done; "
            + "if [ \"$3\" = 1 ]; then printf '%b.' \"$adgod_out\" > \"$adgod_bo\" || return 1; else printf '%b' \"$adgod_out\" > \"$adgod_bo\" || return 1; fi; return 0; }; ";
    }

    private static String tabVar() {
        return "ADGOD_TAB=${ADGOD_TAB-}; [ -n \"$ADGOD_TAB\" ] || ADGOD_TAB=$(printf '\\t'); export ADGOD_TAB; ";
    }

    /** 解析 `pm list packages` 输出：shell 内建按行去 package: 前缀与行尾 CR，避免 sed/tr 管道。 */
    /** 第 289 轮：包名列表输出（app/dex2 用）与包名索引（corpse 用）拆开，不需要的不再携带。 */
    private static String packageLinesSh() {
        // 第 343 轮：pm 输出由管道直接喂入，函数从 stdin 读，无需临时文件参数。
        return "adgod_pcr=$(printf '\\r'); "
            + "adgod_pkg_lines() { while IFS= read -r adgod_pl || [ -n \"$adgod_pl\" ]; do "
            + "adgod_pl=${adgod_pl#package:}; adgod_pl=${adgod_pl%\"$adgod_pcr\"}; printf '%s\\n' \"$adgod_pl\"; done; }; ";
    }

    private static String packageIndexSh() {
        // 第 324 轮：索引解析顺带统计以 package: 开头的有效行数，替代外部 grep -q '^package:' 守卫。
        // 第 354 轮：解析器改为读 stdin 并输出 "count\n|pkg|..."，由 adgod_pkg_set 回填变量；
        // pm 输出用命令替换接管，不再先写 $T/packages 临时文件再读回。
        return "adgod_pcr=$(printf '\\r'); adgod_pkgnl=$(printf '\\nx'); adgod_pkgnl=${adgod_pkgnl%x}; "
            + "adgod_pkg_index() { adgod_pi='|'; adgod_pgn=0; while IFS= read -r adgod_pl || [ -n \"$adgod_pl\" ]; do "
            + "case \"$adgod_pl\" in package:*) adgod_pgn=$((adgod_pgn+1));; esac; "
            + "adgod_pl=${adgod_pl#package:}; adgod_pl=${adgod_pl%\"$adgod_pcr\"}; adgod_pi=\"$adgod_pi$adgod_pl|\"; done; "
            + "printf '%s\\n%s\\n' \"$adgod_pgn\" \"$adgod_pi\"; }; "
            + "adgod_pkg_set() { case \"$adgod_pkg_out\" in *\"$adgod_pkgnl\"*) adgod_pgn=${adgod_pkg_out%%\"$adgod_pkgnl\"*}; adgod_pi=${adgod_pkg_out#*\"$adgod_pkgnl\"}; ;; *) adgod_pgn=0; adgod_pi='|';; esac; "
            + "case \"$adgod_pgn\" in ''|*[!0-9]*) adgod_pgn=0;; esac; ADGOD_PKG_COUNT=$adgod_pgn; ADGOD_PKGS=$adgod_pi; }; ";
    }

    /**
     * 第 355 轮：把 `大小<TAB>路径` 流直接管道给报告 awk（bigfiles/oldfile 专用），
     * 不再落盘 $T/sized / $T/psz 中间文件；find 超时 124 只写入 $T/fexp 标记供收尾提示。
     */
    private static String collectSizesAnalyze(String findArgs, String awkCmd) {
        String rcMark = "adgod_fcr=$?; [ \"$adgod_fcr\" = 124 ] && : > \"$T/fexp\"; ";
        return "rm -f \"$T/fexp\"; adgod_sz_awk() { " + awkCmd + "; }\n"
            + "if adgod_pf; then { adgod_timeout 120 find " + findArgs + " -printf '%s\\t%p\\n' 2>/dev/null; " + rcMark + "} | adgod_sz_awk || exit 1; "
            + "else { adgod_timeout 120 find " + findArgs + " -print0 2>/dev/null; " + rcMark + "} | xargs -0 -n 256 sh -c " + q(collectSizesBatchBody()) + " sh \"$T\" 2>/dev/null | adgod_sz_awk || exit 1; fi; "
            + budgetNoticeSh("[ -e \"$T/fexp\" ]")
            + "rm -rf \"$T\"";
    }

    /** find -printf 不可用时的回退：每批一次 `stat -c %s --` 批量取大小，行数对齐失败则逐文件 stat。 */
    private static String collectSizesBatchBody() {
        return "adgod_tmp=$1; shift; adgod_n=$#; [ \"$adgod_n\" -gt 0 ] || exit 0; "
            + "adgod_szf=\"$adgod_tmp/sz.$$\"; adgod_ok=0; "
            + "stat -c %s -- \"$@\" > \"$adgod_szf\" 2>/dev/null; "
            + "adgod_lines=0; while IFS= read -r adgod_line; do adgod_lines=$((adgod_lines+1)); done < \"$adgod_szf\"; "
            + "[ \"$adgod_lines\" = \"$adgod_n\" ] && adgod_ok=1; "
            + "if [ \"$adgod_ok\" = 1 ]; then while IFS= read -r s; do f=$1; shift; "
            + "case \"$s\" in ''|*[!0-9]*) continue;; esac; printf '%s\\t%s\\n' \"$s\" \"$f\"; done < \"$adgod_szf\"; "
            + "else for f in \"$@\"; do s=$(stat -c %s \"$f\" 2>/dev/null); "
            + "case \"$s\" in ''|*[!0-9]*) continue;; esac; printf '%s\\t%s\\n' \"$s\" \"$f\"; done; fi; "
            + "rm -f \"$adgod_szf\" 2>/dev/null; ";
    }

    /**
     * 第 295/320/358 轮：候选分组只写 4 个分片（不另写 $T/cand），空候选由四分片全空判断；
     * 第 378 轮报告版、第 379 轮勾选版均改为直接从管道流式读大小输出，
     * 内存缓存原行后 END 按原顺序写出 count>1 的行到分片，免除 $T/sized 临时文件。
     */
    private static String dupCandidateStreamAwk() {
        return "BEGIN{for(k=0;k<4;k++) printf \"\" > (d \"/cand.\" k); n=0}"
            + "{lines[++n]=$0;split($0,a,\"\\t\");cnt[a[1]]++}"
            + "END{for(i=1;i<=n;i++){split(lines[i],a,\"\\t\"); if(cnt[a[1]]>1){cn++; print lines[i] > (d \"/cand.\" (cn%4))}}}";
    }

    /**
     * 第 299 轮：dupscan 两条入口共用的哈希与输出段 —— 哈希读文件失败但文件仍存在且可读时
     * exit 1（让扫描整体失败而不是误报完整），长度或字符集不合法则跳过该文件；
     * 第三列输出调用方指定的变量（报告版 $f、勾选版 $e 编码）。
     */
    private static String dupHashEmitSh(String thirdVar) {
        return "h=$(sha256sum < \"$f\" 2>/dev/null) || { [ -f \"$f\" ] && [ -r \"$f\" ] && exit 1; continue; }; "
            + "h=${h%% *}; [ \"${#h}\" -eq 64 ] || continue; "
            + "case \"$h\" in *[!a-f0-9]*) continue;; esac; "
            + "printf \"%s\\t%s\\t%s\\n\" \"$h\" \"$sz\" \"" + thirdVar + "\" >&6 || exit 1; ";
    }

    /**
     * 第 308/430 轮：dupscan 哈希 worker 单源模板（报告版裸路径 / 勾选版 Base64 路径共用）——
     * 先数分片候选，再按原顺序重放候选并执行原有校验，合格路径直接进入 NUL 管道，交给
     * `xargs -0 -n 256 sha256sum --` 分批哈希。输出行数与哈希格式全部合法才按序回填
     * $T/hashed.$k（GNU 对含换行文件名的 `\` 前缀先剥掉）；任一不合即退回原逐文件
     * sha256sum 口径（含「哈希失败但文件仍存在且可读则 exit 1」的错误语义），不产生部分或
     * 错位输出。单条候选不启批，直接走逐文件口径；路径不放入 shell 变量或参数。
     */
    private static String dupHashWorkerSh(String candFile, boolean encoded) {
        String rvars = encoded ? "sz e" : "sz f";
        String pre = encoded
                ? "adgod_decode_item \"$e\" || exit 1; f=$ADGOD_DECODED; [ -f \"$f\" ] && [ ! -L \"$f\" ] || continue; "
                : "[ -f \"$f\" ] || continue; ";
        String third = encoded ? "$e" : "$f";
        // 第 417 轮：去掉 .hout 临时文件，xargs sha256sum 输出存变量，校验与回填都经 FD4 here-doc。
        // 第 430 轮：不落 .hmk/.hlst，也不把路径累积进 shell 参数；候选按序重读，NUL 管道仍由 xargs 分批。
        return "adgod_hlines=0; adgod_hbatch=0; adgod_hraw=''; "
            + "while IFS=\"$ADGOD_TAB\" read -r " + rvars + "; do adgod_hlines=$((adgod_hlines+1)); done < \"" + candFile + ".$k\"; "
            + "if [ \"$adgod_hlines\" -gt 1 ] && "
            +   "adgod_hraw=$({ while IFS=\"$ADGOD_TAB\" read -r " + rvars + "; do adgod_hit=0; "
            +     "for adgod_once in 1; do " + pre + "adgod_hit=1; done; "
            +     "[ \"$adgod_hit\" = 1 ] || continue; printf '%s\\0' \"$f\" || exit 1; "
            +   "done < \"" + candFile + ".$k\"; } | xargs -0 -n 256 sha256sum -- 2>/dev/null); then "
            +   "adgod_hl=0; adgod_hlv=1; "
            +   "while IFS= read -r adgod_he || [ -n \"$adgod_he\" ]; do adgod_hl=$((adgod_hl+1)); "
            +     "case \"$adgod_he\" in \\\\*) adgod_he=${adgod_he#?};; esac; adgod_hh=${adgod_he%% *}; "
            +     "[ \"${#adgod_hh}\" -eq 64 ] || { adgod_hlv=0; break; }; "
            +     "case \"$adgod_hh\" in *[!a-f0-9]*) adgod_hlv=0; break;; esac; "
            +   "done <<EOF\n$adgod_hraw\nEOF\n"
            +   "if [ \"$adgod_hlv\" = 1 ] && [ \"$adgod_hl\" = \"$adgod_hlines\" ]; then adgod_hbatch=1; fi; "
            + "fi; "
            + "if [ \"$adgod_hbatch\" = 1 ]; then adgod_hmi=0; "
            +   "{ while IFS=\"$ADGOD_TAB\" read -r " + rvars + "; do adgod_hmi=$((adgod_hmi+1)); "
            +     "IFS= read -r adgod_he <&4 || exit 1; "
            +     "case \"$adgod_he\" in \\\\*) adgod_he=${adgod_he#?};; esac; "
            +     "printf '%s\\t%s\\t%s\\n' \"${adgod_he%% *}\" \"$sz\" \"" + third + "\" >&6 || exit 1; "
            +   "done < \"" + candFile + ".$k\"; [ \"$adgod_hmi\" = \"$adgod_hlines\" ] || exit 1; } 4<<EOF\n$adgod_hraw\nEOF\n"
            +   "exec 6>&-; exit 0; "
            + "fi; "
            + "while IFS=\"$ADGOD_TAB\" read -r " + rvars + "; do " + pre + dupHashEmitSh(third)
            + "done < \"" + candFile + ".$k\"; ";
    }

    /**
     * 同大小候选的至多 4 路并行 SHA-256。
     * 4 个后台 worker 各读自己的分片（candFile + ".$k"，由 dupCandidateStreamAwk 一次切好）；
     * wait 逐个回收并检查退出码；随后第 296 轮起直接把 4 份 hashed 分片交给
     * 一次 sort（不再经 cat 拼接到 $T/hashed 中转），输出与串行版一致。最多 4 个哈希同时运行，
     * 进程数不随候选数增长；候选表为空时直接生成空结果，不启动 worker。
     */
    private static String hashShards(String candFile, boolean encoded, String onFail) {
        return tabVar()
            + "if [ ! -s \"" + candFile + ".0\" ] && [ ! -s \"" + candFile + ".1\" ] && [ ! -s \"" + candFile + ".2\" ] && [ ! -s \"" + candFile + ".3\" ]; then for k in 0 1 2 3; do : > \"$T/hashed.$k\" || { " + onFail + "; }; done; "
            + "else for k in 0 1 2 3; do : > \"$T/hashed.$k\" || { " + onFail + "; }; done; "
            + "adgod_pids=''; "
            + "trap 'kill $adgod_pids 2>/dev/null; wait; " + onFail + ";' HUP INT TERM; "
            // 第 331 轮：只为非空候选分片启动 worker（空分片已建空 hashed 文件），
            // 少候选时不再固定起 4 个后台子 shell。
            + "for k in 0 1 2 3; do if [ -s \"" + candFile + ".$k\" ]; then ( trap 'exit 1' HUP INT TERM; exec 6>> \"$T/hashed.$k\" || exit 1; ADGOD_SEL_WORK=$k; export ADGOD_SEL_WORK; "
            + dupHashWorkerSh(candFile, encoded)
            + "exec 6>&-; exit 0 ) & adgod_pids=\"$adgod_pids $!\"; fi; done; "
            + "adgod_hash_failed=0; for adgod_pid in $adgod_pids; do wait \"$adgod_pid\" || adgod_hash_failed=1; done; "
            + "trap 'exit 1' HUP INT TERM; [ \"$adgod_hash_failed\" = 0 ] || { " + onFail + "; }; fi; ";
    }

    /**
     * adgod_rm_list 的按批大小统计脚本：每批 256 个文件先一次 `stat -c %s -- "$@"`
     * 读取全部大小；输出行数等于参数个数时与位置参数对齐消费；有文件消失或 stat
     * 不支持批量/选项时回退旧逐文件口径，保证字节统计与删除结果不变。
     */
    private static String rmDeadlineGuardSh() {
        return "[ -z \"${ADGOD_DEADLINE:-}\" ] || { if [ -e \"$ADGOD_RM_TMP/stop\" ]; then exit 0; fi; "
            + "adgod_dl_now=$(date +%s); if [ \"$adgod_dl_now\" -ge \"$ADGOD_DEADLINE\" ]; then : > \"$ADGOD_RM_TMP/stop\" 2>/dev/null; exit 0; fi; }; ";
    }

    /**
     * 第 302/418 轮：adgod_rm_list 删除 body 的批量 stat 前奏 —— 一次 `stat -c %s -- "$@"`
     * 输出经命令替换存 adgod_sraw，Shell 内建 read/here-doc 数行；成功且行数与参数个数一致
     * 才置 adgod_bok=1，否则调用方走逐文件回退（不再写 sz.$$ 临时文件）。
     */
    private static String rmBatchStatHeadSh(String extraVars, String extraAfterBok) {
        return "adgod_on=0; adgod_ob=0; adgod_sraw=''; " + extraVars
            + "adgod_n=$#; adgod_bok=0;" + extraAfterBok + " "
            + "if adgod_sraw=$(stat -c %s -- \"$@\" 2>/dev/null); then "
            + "adgod_sn=0; if [ -n \"$adgod_sraw\" ]; then while IFS= read -r adgod_ln || [ -n \"$adgod_ln\" ]; do adgod_sn=$((adgod_sn+1)); done <<EOF\n$adgod_sraw\nEOF\nfi; "
            + "case \"$adgod_sn\" in ''|*[!0-9]*) adgod_sn=0;; esac; "
            + "if [ \"$adgod_n\" -gt 0 ] && [ \"$adgod_sn\" = \"$adgod_n\" ]; then adgod_bok=1; fi; fi; ";
    }

    private static String rmListBatchBody(boolean estimate, boolean white, boolean wlLib) {
        if (estimate) {
            // 第 393 轮：预估批不再写 sz.$$ 再数行/回读，改为命令替换一次性取得 stat 大小流，
            // 管道内子壳按序 shift 原始参数逐项过滤累计，再把 行数/项数/字节 回传校验；
            // stat 失败或行数不齐仍走原逐文件 stat/wc 回退。
            return rmDeadlineGuardSh()
                + skipWorkerPrelude(white, wlLib)
                + "adgod_on=0; adgod_ob=0; adgod_n=$#; adgod_bad=0; "
                + "if adgod_szall=$(stat -c %s -- \"$@\" 2>/dev/null); then "
                +   "adgod_sum=$(printf '%s\\n' \"$adgod_szall\" | { adgod_sn=0; adgod_son=0; adgod_sob=0; "
                +   "while IFS= read -r adgod_sz; do adgod_sn=$((adgod_sn+1)); f=$1; shift; [ -f \"$f\" ] || continue; " + skipCall()
                +   "case \"$adgod_sz\" in ''|*[!0-9]*) adgod_sz=0;; esac; adgod_son=$((adgod_son+1)); adgod_sob=$((adgod_sob+adgod_sz)); done; "
                +   "printf '%s %s %s\\n' \"$adgod_sn\" \"$adgod_son\" \"$adgod_sob\"; }); "
                +   "adgod_sn=${adgod_sum%% *}; adgod_rest=${adgod_sum#* }; adgod_on=${adgod_rest%% *}; adgod_ob=${adgod_rest#* }; "
                +   "case \"$adgod_sn:$adgod_on:$adgod_ob\" in *[!0-9:]*|:*|*:|*::*) adgod_bad=1;; esac; "
                +   "[ \"$adgod_sn\" = \"$adgod_n\" ] || adgod_bad=1; "
                + "else adgod_bad=1; fi; "
                + "if [ \"$adgod_bad\" = 1 ]; then adgod_on=0; adgod_ob=0; "
                +   "for f in \"$@\"; do [ -f \"$f\" ] || continue; " + skipCall()
                +   "adgod_sz=$(stat -c %s \"$f\" 2>/dev/null) || adgod_sz=$(wc -c < \"$f\" 2>/dev/null) || adgod_sz=0; "
                +   "case \"$adgod_sz\" in ''|*[!0-9]*) adgod_sz=0;; esac; adgod_on=$((adgod_on+1)); adgod_ob=$((adgod_ob+adgod_sz)); done; fi; "
                + "if [ \"$adgod_on\" -gt 0 ]; then printf '%s %s\\n' \"$adgod_on\" \"$adgod_ob\" >> \"$ADGOD_RM_RES\"; printf 'PARTIAL=%s|%s\\n' \"$adgod_on\" \"$adgod_ob\"; fi; ";
        }
        return rmListDeleteBody(white, wlLib);
    }

    /**
     * 删除路径的按批执行：先一次批量 stat 对齐大小，再按 SKIP_CASE 过滤；第 391 轮起
     * 去掉 rm 临时路径清单，过滤后的合格路径直接输出 NUL 管道入 xargs -r rm -f；
     * 数字索引/大小元数据经命令替换捕获，用于批量计数与 xargs 失败时的逐项 rm -f 回退，
     * 路径本身不进入 shell 变量，字节与计数口径不变。
     */
    private static String rmListDeleteBody(boolean white, boolean wlLib) {
        return rmDeadlineGuardSh()
            + skipWorkerPrelude(white, wlLib)
            + rmBatchStatHeadSh("", " adgod_idx=0;")
            + "if [ \"$adgod_bok\" = 1 ]; then "
            +   "exec 3<<EOF\n$adgod_sraw\nEOF\n"
            +   "if adgod_meta=$(exec 6>&1; { trap '' PIPE; adgod_pc=0; adgod_pb=0; for f in \"$@\"; do "
            +     "IFS= read -r adgod_sz <&3 || adgod_sz=0; adgod_idx=$((adgod_idx+1)); "
            +     "[ -f \"$f\" ] || continue; " + skipCall()
            +     "case \"$adgod_sz\" in ''|*[!0-9]*) adgod_sz=0;; esac; "
            +     "if printf '%s %s\\n' \"$adgod_idx\" \"$adgod_sz\" >&6 2>/dev/null; then adgod_pc=$((adgod_pc+1)); adgod_pb=$((adgod_pb+adgod_sz)); printf '%s\\0' \"$f\" 2>/dev/null || :; "
            +     "elif rm -f -- \"$f\" 2>/dev/null; then printf '1 %s\\n' \"$adgod_sz\" >> \"$ADGOD_RM_RES\" 2>/dev/null; fi; "
            +   "done; printf 'S %s %s\\n' \"$adgod_pc\" \"$adgod_pb\" >&6 2>/dev/null || :; } | xargs -r -0 -n 256 rm -f -- >/dev/null 2>&1); then adgod_rrc=0; else adgod_rrc=$?; fi; "
            +   "exec 3<&-; "
            +   "if [ \"$adgod_rrc\" = 0 ]; then "
            +     "adgod_ss=${adgod_meta##*S }; adgod_scount=${adgod_ss%% *}; adgod_sbytes=${adgod_ss#* }; adgod_sumok=1; "
            +     "case \"$adgod_ss\" in *' '*) ;; *) adgod_sumok=0;; esac; "
            +     "case \"$adgod_scount\" in ''|*[!0-9]*) adgod_sumok=0;; esac; case \"$adgod_sbytes\" in ''|*[!0-9]*) adgod_sumok=0;; esac; "
            +     "if [ \"$adgod_sumok\" = 1 ]; then adgod_on=$((adgod_on+adgod_scount)); adgod_ob=$((adgod_ob+adgod_sbytes)); else adgod_rrc=1; fi; fi; "
            +   "if [ \"$adgod_rrc\" != 0 ]; then "
            +     "exec 3<<EOF\n$adgod_sraw\nEOF\n"
            +     "exec 4<<EOF\n$adgod_meta\nEOF\nadgod_idx=0; adgod_mline=''; IFS= read -r adgod_mline <&4 || adgod_mline=''; "
            +     "for f in \"$@\"; do "
            +       "IFS= read -r adgod_sz <&3 || adgod_sz=0; adgod_idx=$((adgod_idx+1)); "
            +       "[ -n \"$adgod_mline\" ] || continue; "
            +       "[ \"${adgod_mline%% *}\" = \"$adgod_idx\" ] || continue; "
            +       "adgod_msz=${adgod_mline#* }; case \"$adgod_msz\" in ''|*[!0-9]*) adgod_msz=0;; esac; "
            +       "if { [ ! -e \"$f\" ] && [ ! -L \"$f\" ]; } || rm -f -- \"$f\" 2>/dev/null; then adgod_on=$((adgod_on+1)); adgod_ob=$((adgod_ob+adgod_msz)); fi; "
            +       "IFS= read -r adgod_mline <&4 || adgod_mline=''; "
            +     "done; "
            +     "exec 3<&-; exec 4<&-; "
            +   "fi; "
            + "else for f in \"$@\"; do [ -f \"$f\" ] || continue; " + skipCall()
            +   "adgod_sz=$(stat -c %s \"$f\" 2>/dev/null) || adgod_sz=0; "
            +   "case \"$adgod_sz\" in ''|*[!0-9]*) adgod_sz=0;; esac; "
            +   "if rm -f -- \"$f\" 2>/dev/null; then adgod_on=$((adgod_on+1)); adgod_ob=$((adgod_ob+adgod_sz)); fi; done; fi; "
            + "if [ \"$adgod_on\" -gt 0 ]; then printf '%s %s\\n' \"$adgod_on\" \"$adgod_ob\" >> \"$ADGOD_RM_RES\"; printf 'PARTIAL=%s|%s\\n' \"$adgod_on\" \"$adgod_ob\"; fi; "
            ;
    }

    /**
     * 公共 shell 前奏。trash=true 时删除改为移入 /storage/emulated/0/.adgod-trash，
     * 并在应用私有目录记录 Base64 路径索引，设置页可恢复/清空。
     * 回收站模式串行执行，避免并行写索引互相覆盖。
     */
    private static String trashMoveBatchBody(boolean white, boolean wlLib) {
        return rmDeadlineGuardSh()
            + skipWorkerPrelude(white, wlLib)
            + "adgod_lock_index || exit 1; adgod_index_append_open || { adgod_unlock_index; exit 1; }; adgod_on=0; adgod_batch_on=0; adgod_tb=\"$ADGOD_INDEX_DIR/.work.$$.tb\"; adgod_bl='中'; if [ \"${#adgod_bl}\" = 3 ]; then ADGOD_BYTELEN=1; else ADGOD_BYTELEN=0; fi; export ADGOD_BYTELEN; if [ \"$#\" -gt 1 ] && [ \"${ADGOD_B64W:-0}\" = 1 ] && [ \"${ADGOD_BYTELEN:-0}\" = 1 ] && : > \"$adgod_tb.in\" 2>/dev/null && : > \"$adgod_tb.mk\" 2>/dev/null; then exec 7>> \"$adgod_tb.in\"; exec 8>> \"$adgod_tb.mk\"; adgod_batch_on=1; i=0; adgod_stamp=''; adgod_groups=0; for f in \"$@\"; do adgod_ok=0; for adgod_once in 1; do [ -f \"$f\" ] || continue; "
            + skipCall()
            + "adgod_ok=1; done; if [ \"$adgod_ok\" != 1 ]; then printf '0\\n' >&8 2>/dev/null || adgod_batch_on=0; [ \"$adgod_batch_on\" = 1 ] || break; continue; fi; [ -n \"$adgod_stamp\" ] || adgod_stamp=$(date +%Y%m%d%H%M%S); i=$((i+1)); adgod_tbd=\"$ADGOD_TRASH_DIR/${adgod_stamp}_$$_${i}\"; adgod_tbl=${#adgod_tbd}; adgod_tbpad=$(( (3 - adgod_tbl % 3) % 3 )); adgod_groups=$((adgod_groups + (adgod_tbl + adgod_tbpad) / 3)); adgod_tbnu=''; [ \"$adgod_tbpad\" = 0 ] || { adgod_tbnu='\\000'; [ \"$adgod_tbpad\" = 1 ] || adgod_tbnu='\\000\\000'; }; printf \"%s$adgod_tbnu\" \"$adgod_tbd\" >&7 2>/dev/null || { adgod_batch_on=0; break; }; adgod_tbl=${#f}; adgod_tbpad=$(( (3 - adgod_tbl % 3) % 3 )); adgod_groups=$((adgod_groups + (adgod_tbl + adgod_tbpad) / 3)); adgod_tbnu=''; [ \"$adgod_tbpad\" = 0 ] || { adgod_tbnu='\\000'; [ \"$adgod_tbpad\" = 1 ] || adgod_tbnu='\\000\\000'; }; printf \"%s$adgod_tbnu\" \"$f\" >&7 2>/dev/null || { adgod_batch_on=0; break; }; printf '1\\n' >&8 2>/dev/null || { adgod_batch_on=0; break; }; done; exec 7>&- 8>&-; if [ \"$adgod_batch_on\" = 1 ]; then if adgod_tb_raw=$(base64 -w 4 < \"$adgod_tb.in\" 2>/dev/null); then adgod_tbln=0; if [ -n \"$adgod_tb_raw\" ]; then while IFS= read -r adgod_tbrl || [ -n \"$adgod_tbrl\" ]; do adgod_tbln=$((adgod_tbln+1)); done <<EOF\n$adgod_tb_raw\nEOF\nfi; [ \"$adgod_tbln\" = \"$adgod_groups\" ] || adgod_batch_on=0; else adgod_batch_on=0; fi; fi; fi; if [ \"$adgod_batch_on\" = 1 ]; then exec 5<<EOF\n$adgod_tb_raw\nEOF\nexec 6< \"$adgod_tb.mk\"; adgod_tb_dec() { adgod_tbl=${#1}; adgod_tbg=$(( (adgod_tbl + 2) / 3 )); adgod_tbe=''; adgod_tbok=1; while [ \"$adgod_tbg\" -gt 0 ]; do IFS= read -r adgod_bg <&5 || { adgod_tbok=0; break; }; [ \"${#adgod_bg}\" = 4 ] || { adgod_tbok=0; break; }; adgod_tbe=\"$adgod_tbe$adgod_bg\"; adgod_tbg=$((adgod_tbg-1)); done; if [ \"$adgod_tbok\" = 1 ] && [ \"$adgod_tbl\" -gt 0 ]; then adgod_brem=$((adgod_tbl % 3)); if [ \"$adgod_brem\" = 1 ]; then adgod_tbout=\"${adgod_tbe%??}==\"; elif [ \"$adgod_brem\" = 2 ]; then adgod_tbout=\"${adgod_tbe%?}=\"; else adgod_tbout=$adgod_tbe; fi; else adgod_tbok=0; fi; }; i=0; for f in \"$@\"; do adgod_elig=''; IFS= read -r adgod_elig <&6 || adgod_elig=''; [ \"$adgod_elig\" = 1 ] || continue; i=$((i+1)); adgod_tbd=\"$ADGOD_TRASH_DIR/${adgod_stamp}_$$_${i}\"; adgod_tb_dec \"$adgod_tbd\"; if [ \"$adgod_tbok\" = 1 ]; then adgod_db64=$adgod_tbout; fi; adgod_tb_dec \"$f\"; if [ \"$adgod_tbok\" = 1 ]; then adgod_sb64=$adgod_tbout; else adgod_tbok=0; fi; if [ \"$adgod_tbok\" = 1 ] && adgod_trash_move_locked_b64 \"$f\" \"$adgod_tbd\" \"$adgod_db64\" \"$adgod_sb64\"; then adgod_on=$((adgod_on+1)); fi; done; exec 5<&-; exec 6<&-; else adgod_stamp=''; i=0; for f in \"$@\"; do [ -f \"$f\" ] || continue; "
            + skipCall()
            + "[ -n \"$adgod_stamp\" ] || adgod_stamp=$(date +%Y%m%d%H%M%S); i=$((i+1)); dest=\"$ADGOD_TRASH_DIR/${adgod_stamp}_$$_${i}\"; if adgod_trash_move_locked \"$f\" \"$dest\"; then adgod_on=$((adgod_on+1)); fi; done; fi; rm -f \"$adgod_tb.in\" \"$adgod_tb.mk\" 2>/dev/null; if [ \"$adgod_on\" -gt 0 ]; then printf '%s 0\\n' \"$adgod_on\" >> \"$ADGOD_RM_RES\"; printf 'PARTIAL=%s|0\\n' \"$adgod_on\"; fi; adgod_index_append_close; adgod_unlock_index";
    }

    /**
     * 按任务裁剪公共前奏：adgod_rmdir_list() 仅 empty/emptydir/trash1 使用、
     * adgod_mv_list() 仅 guilei/mover 使用，其余脚本不注入这两个定义（约 6.2KB）。
     * 两者在 prelude 末尾按固定顺序紧邻输出，按定义头标记裁剪。
     */
    private static String prelude(boolean trash, boolean white, boolean rmdir, boolean mv, boolean est,
                                  String consumer, boolean wlLib) {
        // 只有会调用 adgod_rm_list（回收站移动 worker）或直接调用移动/追加函数的脚本才需要移动函数库。
        boolean moveLib = trash && (containsIdent(consumer, "adgod_rm_list")
                || containsIdent(consumer, "adgod_scan_flush")
                || containsIdent(consumer, "adgod_trash_move_locked")
                || containsIdent(consumer, "adgod_trash_move_locked_b64")
                || containsIdent(consumer, "adgod_index_append_open")
                || containsIdent(consumer, "adgod_index_append_close"));
        boolean rmStdin = consumer != null && consumer.contains("adgod_rm_list - ");
        // 第 434 轮：find 管道中的按批 rm_list 在子 shell 执行；前奏只探测一次并导出结果。
        String parallelInit = !trash && containsIdent(consumer, "adgod_rm_list")
                ? "if [ -z \"${ADGOD_XARGS_P:-}\" ]; then if printf 'x\\n' | xargs -P 1 true >/dev/null 2>&1; then ADGOD_XARGS_P=1; else ADGOD_XARGS_P=0; fi; fi; export ADGOD_XARGS_P; "
                : "";
        String p = preludeCore(trash, white, est, moveLib, wlLib, rmStdin);
        if (!rmdir) p = dropDefinition(p, "adgod_rmdir_list() {", "adgod_mv_list() {");
        if (!mv) p = dropDefinition(p, "adgod_mv_list() {", null);
        return parallelInit + pruneHelpers(p, consumer, trash);
    }

    /** shell 标识符字符判定（用于函数名/变量名引用边界检查）。 */
    private static boolean isIdentChar(char c) {
        return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z')
                || (c >= '0' && c <= '9') || c == '_';
    }

    /** 按标识符边界检查 text 是否引用了 ident。 */
    private static boolean containsIdent(String text, String ident) {
        if (text == null || text.length() == 0) return false;
        int from = 0;
        while (true) {
            int idx = text.indexOf(ident, from);
            if (idx < 0) return false;
            int before = idx - 1;
            int after = idx + ident.length();
            boolean leftOk = before < 0 || !isIdentChar(text.charAt(before));
            boolean rightOk = after >= text.length() || !isIdentChar(text.charAt(after));
            if (leftOk && rightOk) return true;
            from = idx + 1;
        }
    }

    /**
     * 按实际引用裁剪通用辅助定义：任务体（及保留的前奏函数）都不引用的定义不再注入。
     * 例如 f2fs/dex2/memtrim 不调 adgod_rm_list（约 4.1KB）、delete 脚本不调大部分辅助函数。
     */
    private static String pruneHelpers(String p, String consumer, boolean trash) {
        // 定义按输出顺序排列：{键名, 定义起点标记, 可选定义终点哨兵, shell 标识符}。
        // 终点哨兵为 null 时取下一个现存定义的起点。
        String[][] defs = {
            {"line_count", "adgod_line_count() {", "ADGOD_LF=", "adgod_line_count"},
            {"unique_dest", "adgod_unique_dest() {", null, "adgod_unique_dest"},
            {"pf", "adgod_pf() {", null, "adgod_pf"},
            {"tab", "ADGOD_TAB=${ADGOD_TAB-}", null, "ADGOD_TAB"},
            {"sumv", "adgod_sumv() {", null, "adgod_sumv"},
            {"timeout", "adgod_timeout() {", null, "adgod_timeout"},
            {"deadline_hit", "adgod_deadline_hit() {", null, "adgod_deadline_hit"},
            {"progress_flush", "adgod_progress_flush() {", null, "adgod_progress_flush"},
            {"scan_flush", "adgod_scan_flush() {", null, "adgod_scan_flush"},
            {"countv", "adgod_countv() {", null, "adgod_countv"},
            {"rm_list", "adgod_rm_list() {", null, "adgod_rm_list"},
            {"rmdir_list", "adgod_rmdir_list() {", null, "adgod_rmdir_list"},
            {"mv_list", "adgod_mv_list() {", null, "adgod_mv_list"},
        };
        int n = defs.length;
        int[] start = new int[n];
        java.util.List<Integer> present = new java.util.ArrayList<Integer>();
        int last = -1;
        for (int i = 0; i < n; i++) {
            // 回收站模式的 line_count 在函数库串里（已被单引号包裹），不做顶层裁剪。
            if (trash && i == 0) { start[i] = -1; continue; }
            start[i] = p.indexOf(defs[i][1]);
            if (start[i] < 0) continue;
            if (start[i] <= last) return p; // 顺序异常时保持原样，保守不裁剪
            last = start[i];
            present.add(i);
        }
        if (present.isEmpty()) return p;
        java.util.LinkedHashMap<Integer, String> span = new java.util.LinkedHashMap<Integer, String>();
        for (int k = 0; k < present.size(); k++) {
            int i = present.get(k);
            int end = -1;
            if (defs[i][2] != null) {
                end = p.indexOf(defs[i][2], start[i] + defs[i][1].length());
            }
            if (end < 0) end = k + 1 < present.size() ? start[present.get(k + 1)] : p.length();
            span.put(i, p.substring(start[i], end));
        }
        java.util.Set<Integer> kept = new java.util.LinkedHashSet<Integer>(present);
        boolean changed = true;
        while (changed) {
            changed = false;
            for (int i : new java.util.ArrayList<Integer>(kept)) {
                String ident = defs[i][3];
                boolean used = containsIdent(consumer, ident);
                if (!used) {
                    for (int j : kept) {
                        if (j == i) continue;
                        if (containsIdent(span.get(j), ident)) { used = true; break; }
                    }
                }
                if (!used) { kept.remove(i); changed = true; }
            }
        }
        StringBuilder out = new StringBuilder(p.length());
        int cursor = 0;
        for (int i : present) {
            out.append(p, cursor, start[i]);
            if (kept.contains(i)) out.append(span.get(i));
            cursor = start[i] + span.get(i).length();
        }
        out.append(p, cursor, p.length());
        return out.toString();
    }

    private static String dropDefinition(String script, String from, String to) {
        int i = script.indexOf(from);
        if (i < 0) return script;
        int j = to == null ? script.length() : script.indexOf(to, i + from.length());
        if (j < 0) return script;
        return script.substring(0, i) + script.substring(j);
    }

    private static String preludeCore(boolean trash, boolean white, boolean est, boolean moveLib, boolean wlLib, boolean rmStdin) {
        String trashInit = trash
            ? "ADGOD_TRASH=1; ADGOD_TRASH_DIR='" + SD + "/.adgod-trash'; "
              + "mkdir -p \"$ADGOD_TRASH_DIR\" 2>/dev/null; export ADGOD_TRASH ADGOD_TRASH_DIR; "
            : "ADGOD_TRASH=0; ADGOD_TRASH_DIR=''; export ADGOD_TRASH ADGOD_TRASH_DIR; ";
        return (trash ? "" : lineCountSh() + displayShFunction())
            + "ADGOD_EST=${ADGOD_EST:-0}; ADGOD_TAG=${ADGOD_TAG:-}; " + trashInit
            + "ADGOD_WHITE_LIST=''; ADGOD_WHITE_NORM=''; export ADGOD_WHITE_LIST ADGOD_WHITE_NORM; "
            + (trash
                ? trashLibPrelude(moveLib) + (wlLib ? whiteLibPrelude() : "")
                  + "adgod_lock_index || exit 1; adgod_unlock_index; "
                : (wlLib ? whiteLibPrelude() + WL_LIB_TRAP_SH : ""))
            // adgod_unique_dest 只被删除/移动 worker 的非预估分支调用，预估脚本不需要定义。
            + (est ? "" : uniqueMvFunction())
            + findPrintfProbeFunction()
            + tabVar()
            + "adgod_sumv() { adgod_n=0; adgod_b=0; while read -r adgod_x adgod_y; do case \"$adgod_x\" in ''|*[!0-9]*) continue;; esac; case \"$adgod_y\" in ''|*[!0-9]*) adgod_y=0;; esac; adgod_n=$((adgod_n+adgod_x)); adgod_b=$((adgod_b+adgod_y)); done < \"$1\" 2>/dev/null; ADGOD_SUM_N=$adgod_n; ADGOD_SUM_B=$adgod_b; }; "
            + "adgod_timeout() { adgod_ts=$1; shift; if command -v timeout >/dev/null 2>&1; then timeout \"$adgod_ts\" \"$@\"; else \"$@\"; fi; }; "
            + "adgod_deadline_hit() { [ -n \"${ADGOD_DEADLINE:-}\" ] || return 1; if [ -e \"$T/stop\" ]; then return 0; fi; adgod_dh_now=$(date +%s); if [ \"$adgod_dh_now\" -ge \"$ADGOD_DEADLINE\" ]; then : > \"$T/stop\" 2>/dev/null; return 0; fi; return 1; }; "
            + "adgod_progress_flush() { if [ -s \"$R\" ]; then adgod_sumv \"$R\"; n=$((n+ADGOD_SUM_N)); b=$((b+ADGOD_SUM_B)); : > \"$R\"; fi;" + (rmStdin ? " " : " : > \"$L\"; ") + "}; "
            + "adgod_scan_flush() { if [ -s \"$L\" ]; then adgod_rm_list \"$L\" \"$R\"; fi; adgod_progress_flush; }; "
            + "adgod_countv() { if [ -s \"$1\" ]; then adgod_cc=$(tr -cd '\\000' < \"$1\" 2>/dev/null | wc -c); ADGOD_COUNT=${adgod_cc##* }; else ADGOD_COUNT=0; fi; }; "
            // adgod_rm_list 按前奏变体只生成实际可达的删除分支：
            // prelude(false) 恒设 ADGOD_TRASH=0，prelude(true) 恒设 ADGOD_TRASH=1，
            // 另一个分支永不可达（回收站移动 worker 约 28KB），不再注入。
            // 第 420 轮：仅当脚本调用 `adgod_rm_list -` 时生成 stdin 模式（xargs -r、FD3 读 stdin），
            // 其余脚本保持原文件路径定义逐字节不变，避免体积回归。
            + "adgod_rm_list() { adgod_l=$1; adgod_r=$2; "
            +   (rmStdin
            ?   "adgod_xr=''; if [ \"$adgod_l\" = - ]; then adgod_xr='-r'; exec 3<&0 || return 0; "
              + "else [ -s \"$adgod_l\" ] || return 0; exec 3< \"$adgod_l\" || return 0; fi; "
            :   "[ -s \"$adgod_l\" ] || return 0; ")
            +   (trash ? ""
            :   "adgod_p=''; [ \"${ADGOD_XARGS_P:-0}\" = 1 ] && adgod_p='-P 4'; ")
            // 预估/分析脚本恒 ADGOD_EST=1，只注入预估 worker（删除/回收站 worker 不可达）；
            // 执行脚本固定 ADGOD_EST=0，只注入执行 worker。
            +   (est
            ?   "ADGOD_RM_TMP=\"$T\" ADGOD_RM_RES=\"$adgod_r\" xargs " + (rmStdin ? "$adgod_xr " : "")
            +     "-0 -n 256 " + (trash ? "" : "$adgod_p ") + "sh -c " + q(rmListBatchBody(true, white, wlLib))
            +     (rmStdin ? " sh <&3 2>/dev/null; exec 3<&-; return 0; " : " sh < \"$adgod_l\" 2>/dev/null; return 0; ")
            :   (trash
            ?     "ADGOD_RM_TMP=\"$T\" ADGOD_RM_RES=\"$adgod_r\" ADGOD_TRASH_WORKER=1 xargs " + (rmStdin ? "$adgod_xr " : "")
            +     "-0 -n 256 sh -c " + q(". \"$ADGOD_TRASH_LIB\" 2>/dev/null || exit 1; " + trashMoveBatchBody(white, wlLib))
            +     (rmStdin ? " sh <&3 2>/dev/null; exec 3<&-; " : " sh < \"$adgod_l\" 2>/dev/null; ")
            :     "ADGOD_RM_TMP=\"$T\" ADGOD_RM_RES=\"$adgod_r\" xargs " + (rmStdin ? "$adgod_xr " : "")
            +     "-0 -n 256 $adgod_p sh -c " + q(rmListBatchBody(false, white, wlLib))
            +     (rmStdin ? " sh <&3 2>/dev/null; exec 3<&-; " : " sh < \"$adgod_l\" 2>/dev/null; ")))
            + "}; "
            + "adgod_rmdir_list() { ADGOD_LIST_COUNT=0; adgod_l=$1; [ -s \"$adgod_l\" ] || return 0; "
            +   (est
            ?   "exec 8>&1; adgod_rdc_out=$(ADGOD_RM_TMP=\"$T\" xargs -0 -n 256 sh -c " + q(rmDeadlineGuardSh() + skipWorkerPrelude(white, wlLib) + "adgod_rcn=0; for d in \"$@\"; do f=$d; " + RMDIR_SKIP_CASE + (wlLib ? "adgod_skipf && continue; " : whiteSkip(white))
            +     "adgod_rcn=$((adgod_rcn+1)); done; if [ \"$adgod_rcn\" -gt 0 ]; then printf '%s\\n' \"$adgod_rcn\"; printf 'PARTIAL=%s|0\\n' \"$adgod_rcn\" >&8; fi") + " sh < \"$adgod_l\" 2>/dev/null); exec 8>&-; "
            +     "adgod_rdc_sum=0; for adgod_rdc_x in $adgod_rdc_out; do case \"$adgod_rdc_x\" in ''|*[!0-9]*) continue;; esac; adgod_rdc_sum=$((adgod_rdc_sum+adgod_rdc_x)); done; ADGOD_LIST_COUNT=$adgod_rdc_sum; return 0; "
            :   "exec 8>&1; adgod_rdc_out=$(ADGOD_RM_TMP=\"$T\" xargs -0 -n 256 sh -c " + q(rmDeadlineGuardSh() + rmdirSkipFn(white) + "exec 6>&1; adgod_rdn=0; adgod_tmp=$1; shift; adgod_rm=\"$adgod_tmp/rdm.$$\"; adgod_idx=0; "
            // 第 390 轮：去掉 rd.$$ 临时路径清单，过滤后的候选直接作为上游组输出 NUL 管道入 xargs -r rmdir；
            // 原 rdm.$$ 索引清单保留用于第二趟计数（重复路径只计一次、被换成文件不计）。
            +     "if : > \"$adgod_rm\" 2>/dev/null; then exec 7>> \"$adgod_rm\"; "
            +       "{ trap '' PIPE; for d in \"$@\"; do adgod_idx=$((adgod_idx+1)); [ -d \"$d\" ] || continue; f=$d; " + rmdirSkipCall()
            +         "if printf '%s\\n' \"$adgod_idx\" >&7 2>/dev/null; then printf '%s\\0' \"$d\" 2>/dev/null || :; "
            +         "else rmdir \"$d\" 2>/dev/null && printf '1\\n' >&6 2>/dev/null; fi; done; } | xargs -r -0 -n 256 rmdir -- >/dev/null 2>&1; "
            +       "exec 7>&-; "
            +       "if [ -s \"$adgod_rm\" ]; then exec 3< \"$adgod_rm\"; adgod_next=''; IFS= read -r adgod_next <&3 || adgod_next=''; "
            +       "adgod_nl=$(printf '\\nx'); adgod_nl=${adgod_nl%x}; adgod_seen=\"$adgod_nl\"; adgod_idx=0; "
            +       "for d in \"$@\"; do adgod_idx=$((adgod_idx+1)); [ -n \"$adgod_next\" ] || break; "
            +       "if [ \"$adgod_next\" = \"$adgod_idx\" ]; then "
            +       "if [ ! -e \"$d\" ] && [ ! -L \"$d\" ]; then "
            +       "case \"$adgod_seen\" in *\"$adgod_nl$d$adgod_nl\"*) ;; *) adgod_seen=\"$adgod_seen$d$adgod_nl\"; adgod_rdn=$((adgod_rdn+1));; esac; "
            +       "fi; IFS= read -r adgod_next <&3 || adgod_next=''; fi; done; exec 3<&-; fi; "
            +       "rm -f \"$adgod_rm\" 2>/dev/null; "
            +     "else for d in \"$@\"; do f=$d; " + rmdirSkipCall() + "rmdir \"$d\" 2>/dev/null && adgod_rdn=$((adgod_rdn+1)); done; fi; "
            +     "if [ \"$adgod_rdn\" -gt 0 ]; then printf '%s\\n' \"$adgod_rdn\"; printf 'PARTIAL=%s|0\\n' \"$adgod_rdn\" >&8; fi")
            +     " sh \"$T\" < \"$adgod_l\" 2>/dev/null); exec 8>&-; "
            +     "adgod_rdc_sum=0; for adgod_rdc_x in $adgod_rdc_out; do case \"$adgod_rdc_x\" in ''|*[!0-9]*) continue;; esac; adgod_rdc_sum=$((adgod_rdc_sum+adgod_rdc_x)); done; ADGOD_LIST_COUNT=$adgod_rdc_sum; ")
            + "}; "
            + "adgod_mv_list() { ADGOD_LIST_COUNT=0; adgod_l=$1; adgod_d=$2; [ -s \"$adgod_l\" ] || return 0; "
            +   (est
            ?   "adgod_countv \"$adgod_l\"; ADGOD_LIST_COUNT=$ADGOD_COUNT; return 0; "
            :   "exec 8>&1; adgod_mvc_out=$(ADGOD_RM_TMP=\"$T\" xargs -0 -n 256 sh -c " + q(rmDeadlineGuardSh() + uniqueMvFunction()
            +     "dst=$1; shift; adgod_mc=0; adgod_fc_out=$( { trap '' PIPE; for f in \"$@\"; do [ -f \"$f\" ] || continue; "
            +       "d=\"$dst/${f##*/}\"; if [ ! -e \"$d\" ] && [ ! -L \"$d\" ]; then printf '%s\\0' \"$f\" 2>/dev/null || :; fi; done; } | "
            +       "xargs -r -0 -n 256 sh -c 'dst=$1; shift; [ $# -gt 0 ] || exit 0; mv -n \"$@\" \"$dst\" 2>/dev/null; n=0; "
            +         "for f in \"$@\"; do [ ! -e \"$f\" ] && [ ! -L \"$f\" ] && { [ -e \"$dst/${f##*/}\" ] || [ -L \"$dst/${f##*/}\" ]; } && n=$((n+1)); done; "
            +         "if [ \"$n\" -gt 0 ]; then printf \"%s\\n\" \"$n\"; fi' sh \"$dst\" 2>/dev/null ); "
            +     "for adgod_fx in $adgod_fc_out; do case \"$adgod_fx\" in ''|*[!0-9]*) continue;; esac; adgod_mc=$((adgod_mc+adgod_fx)); done; "
            +     "if [ -n \"${ADGOD_DEADLINE:-}\" ]; then adgod_dl2=$(date +%s); if [ -e \"$ADGOD_RM_TMP/stop\" ] || [ \"$adgod_dl2\" -ge \"$ADGOD_DEADLINE\" ]; then : > \"$ADGOD_RM_TMP/stop\" 2>/dev/null; "
            +       "if [ \"$adgod_mc\" -gt 0 ]; then printf '%s\\n' \"$adgod_mc\"; printf 'PARTIAL=%s|0\\n' \"$adgod_mc\" >&8; fi; "
            +       "exit 0; fi; fi; "
            +     "for f in \"$@\"; do [ -f \"$f\" ] || continue; "
            +     "adgod_unique_dest \"$dst\" \"$f\"; [ -n \"$ADGOD_MV_DEST\" ] || continue; "
            +     "if mv -n \"$f\" \"$ADGOD_MV_DEST\" 2>/dev/null && [ ! -e \"$f\" ] && [ ! -L \"$f\" ] "
            +     "&& { [ -e \"$ADGOD_MV_DEST\" ] || [ -L \"$ADGOD_MV_DEST\" ]; }; then adgod_mc=$((adgod_mc+1)); fi; done; "
            +     "if [ \"$adgod_mc\" -gt 0 ]; then printf '%s\\n' \"$adgod_mc\"; printf 'PARTIAL=%s|0\\n' \"$adgod_mc\" >&8; fi")
            +     " sh \"$adgod_d\" < \"$adgod_l\" 2>/dev/null); exec 8>&-; "
            +     "adgod_mvc_sum=0; for adgod_mvc_x in $adgod_mvc_out; do case \"$adgod_mvc_x\" in ''|*[!0-9]*) continue;; esac; adgod_mvc_sum=$((adgod_mvc_sum+adgod_mvc_x)); done; ADGOD_LIST_COUNT=$adgod_mvc_sum; ")
            + "}; ";
    }

    /**
     * 私有编码索引；所有操作通过 flock 串行，进程退出自动释放锁。
     * mksh 可能在执行外部命令时关闭 FD 9。shell 保留它持锁，仅为 flock 复制到 FD 1。
     */
    /** 大列表行数统计：单个 wc -l 取代逐行 shell read 循环（生成文件均为换行结尾）。 */
    private static String lineCountSh() {
        return "adgod_line_count() { adgod_lc_n=$(wc -l < \"$1\" 2>/dev/null); adgod_lc_n=${adgod_lc_n##*[!0-9]}; case \"$adgod_lc_n\" in ''|*[!0-9]*) adgod_lc_n=0;; esac; ADGOD_LINE_COUNT=$adgod_lc_n; }; ";
    }

    private static String trashShellFunctions() {
        // 测试帮助函数：带全部 work 文件名（move/consume/list 全开）。
        return trashCoreFunctions(true, true, true, true) + trashConsumeFunction();
    }

    /** 单模式消费函数：恢复脚本只带恢复路径，清空/删除脚本只带删除与清理路径。 */
    private static String trashShellFunctions(boolean restore) {
        return trashCoreFunctions(false, restore, !restore, false) + trashConsumeFunction(restore);
    }

    /**
     * 回收站核心函数库入口：脚本只内嵌一份 trashCoreFunctions 文本，先写入私有临时文件，
     * 当前 shell 与 xargs 移动 worker 都 source 该文件，避免前奏再内嵌第二份（约 20KB）。
     */
    private static String trashLibPrelude(boolean includeMove) {
        String lib = includeMove ? trashCoreFunctions(true, false, false, false) + trashMoveFunctions()
                                 : trashCoreFunctions(false, false, false, false);
        return "adgod_tl_src=" + q(lib) + "; "
            + "ADGOD_TRASH_LIB=/data/local/tmp/.adgod-tl.$$; "
            + "rm -f \"$ADGOD_TRASH_LIB\" 2>/dev/null; "
            + "if ! { printf '%s\\n' \"$adgod_tl_src\" > \"$ADGOD_TRASH_LIB\"; } 2>/dev/null; then "
            + "ADGOD_TRASH_LIB=/tmp/.adgod-tl.$$; rm -f \"$ADGOD_TRASH_LIB\" 2>/dev/null; "
            + "printf '%s\\n' \"$adgod_tl_src\" > \"$ADGOD_TRASH_LIB\" 2>/dev/null; fi; "
            + "unset adgod_tl_src; export ADGOD_TRASH_LIB; "
            + "[ -r \"$ADGOD_TRASH_LIB\" ] || { echo '回收站函数库写入失败' >&2; exit 1; }; "
            + ". \"$ADGOD_TRASH_LIB\" 2>/dev/null; ";
    }

    /**
     * 回收站 .work.$$.* 清理清单（第 290 轮）：按脚本入口只列出可能创建的文件名。
     * base（b64 编解码 in/out/dec）所有回收站脚本都需要；move=tb 批移动、恢复、清空/删除、
     * list=回收站列表各自一组，不再无条件全列（约 1KB）。
     */
    private static String cleanupWorkFn(boolean move, boolean consumeRestore, boolean consumeDelete, boolean list) {
        StringBuilder names = new StringBuilder();
        if (move) {
            names.append("\"$ADGOD_INDEX_DIR/.work.$$.tb.in\" \"$ADGOD_INDEX_DIR/.work.$$.tb.mk\" ");
        }
        // 第 414 轮：恢复与清空/删除各自只清理本路径实际创建的临时文件，去掉交叉多余名与多余 rm 参数。
        // 第 415 轮：恢复/清空第二遍 awk 直接写已打开的 next/purge FD，去掉 fnext/fradd/fmadd 临时文件。
        if (consumeRestore) {
            // 第 446 轮：恢复第二遍 awk 的成功/跳过文案改走 stdout 变量，不再写 fout 临时文件；
            // 错误文案仍只在有错误时由 awk 按需创建 ferr。
            names.append("\"$ADGOD_INDEX_DIR/.work.$$.chosen\" \"$ADGOD_INDEX_DIR/.work.$$.marks\" ")
                 .append("\"$ADGOD_INDEX_DIR/.work.$$.ferr\" ")
                 .append("\"$ADGOD_INDEX_DIR/.work.$$.fb64\" \"$ADGOD_INDEX_DIR/.work.$$.fres\" ")
                 .append("\"$ADGOD_INDEX_DIR/.work.$$.fb64.\"* \"$ADGOD_INDEX_DIR/.work.$$.fres.\"* ");
        }
        if (consumeDelete) {
            names.append("\"$ADGOD_INDEX_DIR/.work.$$.purge.d\" \"$ADGOD_INDEX_DIR/.work.$$.purge.r\" \"$ADGOD_INDEX_DIR/.work.$$.purge.m\" ")
                 .append("\"$ADGOD_INDEX_DIR/.work.$$.chosen\" \"$ADGOD_INDEX_DIR/.work.$$.marks\" ")
                 .append("\"$ADGOD_INDEX_DIR/.work.$$.ferr\" \"$ADGOD_INDEX_DIR/.work.$$.fbrc\" ")
                 .append("\"$ADGOD_INDEX_DIR/.work.$$.fres\" ");
        }
        if (list) {
            // 第 416 轮：列表元数据改用 shell 变量 + FD3 heredoc，去掉 .tl.m 临时文件。
            names.append("\"$ADGOD_INDEX_DIR/.work.$$.tl.d\" ")
                 .append("\"$ADGOD_INDEX_DIR/.work.$$.tl.brc\" ");
        }
        return "adgod_cleanup_work() { "
             + (names.length() > 0 ? "rm -f " + names + "2>/dev/null; " : "")
             + "[ -n \"${ADGOD_TRASH_WORKER:-}\" ] || { rm -f \"$ADGOD_TRASH_LIB\" 2>/dev/null; "
             + "if [ -n \"${ADGOD_WL_LIB:-}\" ]; then rm -f \"$ADGOD_WL_LIB\" 2>/dev/null; fi; }; }\n";
    }

    /** 路径存在判定（含失效软链接）；核心库与三个 xargs worker 共用同一份 Java 源。 */
    private static String pathPresentSh(String tail) {
        return "adgod_path_present() { [ -e \"$1\" ] || [ -L \"$1\" ]; }" + tail;
    }

    /** 路径白名单根判定（核心库与三个 xargs worker 共用一份 Java 源，避免安全守卫分叉）。 */
    private static String rootForPathSh(String tail) {
        return "adgod_root_for_path() {\n"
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
            + tail;
    }

    /** 回收站对象与原路径的边界校验（核心库与三个 xargs worker 共用）。 */
    private static String pairSafeSh(String tail) {
        return "adgod_pair_safe() {\n"
            + "    adgod_dest=$1; adgod_orig=$2\n"
            + "    case \"$adgod_dest\" in \"$ADGOD_TRASH_DIR\"/*) ;; *) return 1;; esac\n"
            + "    adgod_leaf=${adgod_dest#\"$ADGOD_TRASH_DIR\"/}\n"
            + "    case \"$adgod_leaf\" in ''|.|..|*/*|index.tsv|.index*|.record*|.decode*) return 1;; esac\n"
            + "    case \"$adgod_orig\" in /*) ;; *) return 1;; esac\n"
            + "    case \"$adgod_orig\" in */) return 1;; esac\n"
            + "    case \"$adgod_orig\" in *'/../'*|*'/./'*|*/..|*/.|*//*|/|\"$ADGOD_SD\"|/data|\"$ADGOD_TRASH_DIR\"|\"$ADGOD_TRASH_DIR\"/*) return 1;; esac\n"
            + "    adgod_root_for_path \"$adgod_orig\"\n"
            + tail;
    }

    /** 恢复父目录安全校验（含 root/parent realpath 4 槽缓存；核心库与恢复 worker 共用）。 */
    private static String parentSafeSh() {
        return "adgod_parent_safe() {\n"
            + "    adgod_root_for_path \"$1\" || return 1\n"
            + "    adgod_parent=${1%/*}\n"
            + "    while ! adgod_path_present \"$adgod_parent\"; do\n"
            + "        [ \"$adgod_parent\" != \"$ADGOD_PATH_ROOT\" ] && [ -n \"$adgod_parent\" ] || return 1\n"
            + "        adgod_parent=${adgod_parent%/*}\n"
            + "    done\n"
            + "    [ -d \"$adgod_parent\" ] || return 1\n"
            + "    if [ \"${ADGOD_RR_K1:-}\" = \"$ADGOD_PATH_ROOT\" ] && [ -n \"${ADGOD_RR_V1:-}\" ]; then adgod_real_root=$ADGOD_RR_V1\n"
            + "    elif [ \"${ADGOD_RR_K2:-}\" = \"$ADGOD_PATH_ROOT\" ] && [ -n \"${ADGOD_RR_V2:-}\" ]; then adgod_real_root=$ADGOD_RR_V2\n"
            + "    elif [ \"${ADGOD_RR_K3:-}\" = \"$ADGOD_PATH_ROOT\" ] && [ -n \"${ADGOD_RR_V3:-}\" ]; then adgod_real_root=$ADGOD_RR_V3\n"
            + "    elif [ \"${ADGOD_RR_K4:-}\" = \"$ADGOD_PATH_ROOT\" ] && [ -n \"${ADGOD_RR_V4:-}\" ]; then adgod_real_root=$ADGOD_RR_V4\n"
            + "    else\n"
            + "        adgod_real_root=$(readlink -f \"$ADGOD_PATH_ROOT\" && printf '.') || return 1\n"
            + "        adgod_real_root=${adgod_real_root%.}; adgod_real_root=${adgod_real_root%?}\n"
            + "        [ -n \"$adgod_real_root\" ] || return 1\n"
            + "        ADGOD_RR_K4=${ADGOD_RR_K3:-}; ADGOD_RR_V4=${ADGOD_RR_V3:-}; ADGOD_RR_K3=${ADGOD_RR_K2:-}; ADGOD_RR_V3=${ADGOD_RR_V2:-}; ADGOD_RR_K2=${ADGOD_RR_K1:-}; ADGOD_RR_V2=${ADGOD_RR_V1:-}; ADGOD_RR_K1=$ADGOD_PATH_ROOT; ADGOD_RR_V1=$adgod_real_root\n"
            + "    fi\n"
            + "    if [ \"${ADGOD_RP_K1:-}\" = \"$adgod_parent\" ] && [ -n \"${ADGOD_RP_V1:-}\" ]; then adgod_real_parent=$ADGOD_RP_V1\n"
            + "    elif [ \"${ADGOD_RP_K2:-}\" = \"$adgod_parent\" ] && [ -n \"${ADGOD_RP_V2:-}\" ]; then adgod_real_parent=$ADGOD_RP_V2\n"
            + "    elif [ \"${ADGOD_RP_K3:-}\" = \"$adgod_parent\" ] && [ -n \"${ADGOD_RP_V3:-}\" ]; then adgod_real_parent=$ADGOD_RP_V3\n"
            + "    elif [ \"${ADGOD_RP_K4:-}\" = \"$adgod_parent\" ] && [ -n \"${ADGOD_RP_V4:-}\" ]; then adgod_real_parent=$ADGOD_RP_V4\n"
            + "    else\n"
            + "        adgod_real_parent=$(readlink -f \"$adgod_parent\" && printf '.') || return 1\n"
            + "        adgod_real_parent=${adgod_real_parent%.}; adgod_real_parent=${adgod_real_parent%?}\n"
            + "        ADGOD_RP_K4=${ADGOD_RP_K3:-}; ADGOD_RP_V4=${ADGOD_RP_V3:-}; ADGOD_RP_K3=${ADGOD_RP_K2:-}; ADGOD_RP_V3=${ADGOD_RP_V2:-}; ADGOD_RP_K2=${ADGOD_RP_K1:-}; ADGOD_RP_V2=${ADGOD_RP_V1:-}; ADGOD_RP_K1=$adgod_parent; ADGOD_RP_V1=$adgod_real_parent\n"
            + "    fi\n"
            + "    [ -n \"$adgod_real_root\" ] && [ -n \"$adgod_real_parent\" ] || return 1\n"
            + "    case \"$adgod_real_parent\" in \"$adgod_real_root\"|\"$adgod_real_root\"/*) return 0;; *) return 1;; esac\n"
            + "}\n";
    }

    /** 回收站核心：路径校验、Base64 编码、索引锁/追加与移动；回收站各入口与移动 worker 共用。 */
    private static String trashCoreFunctions(boolean move, boolean consumeRestore, boolean consumeDelete, boolean list) {
        // 第 290/414 轮：adgod_line_count 与 cleanup_work 的文件名清单按入口裁剪（move/恢复/删除/list）。
        return displayShFunction()
            + "ADGOD_TRASH_DIR='/storage/emulated/0/.adgod-trash'\n"
            + "ADGOD_INDEX_DIR='/data/data/com.adgod.app/files/.adgod-recycle'\n"
            + "ADGOD_SD='/storage/emulated/0'\n"
            + "ADGOD_TAB=$(printf '\\t')\n"
            + base64Probe() + "\n"
            + base64CanonOnlyFunction() + "\n"
            + base64DecodeFunction() + "\n"
            + cleanupWorkFn(move, consumeRestore, consumeDelete, list)
            + "trap 'adgod_cleanup_work' EXIT\n"
            + "adgod_b64_fill() { ADGOD_B64_RESULT=''; "
            + "if [ \"$ADGOD_B64W\" = 1 ]; then adgod_encoded=$(printf '%s' \"$1\" | base64 -w 0 2>/dev/null) || return 1; "
            + "else adgod_raw=$(printf '%s' \"$1\" | base64 2>/dev/null) || return 1; adgod_encoded=''; while IFS= read -r adgod_ln || [ -n \"$adgod_ln\" ]; do adgod_ln=${adgod_ln%\"$ADGOD_CR\"}; adgod_encoded=\"$adgod_encoded$adgod_ln\"; done <<EOF\n$adgod_raw\nEOF\nfi; "
            + "ADGOD_B64_RESULT=$adgod_encoded; }\n"
            + pathPresentSh("\n")
            + "adgod_read_var() { adgod_rv=''; { if IFS= read -r adgod_rl || [ -n \"$adgod_rl\" ]; then adgod_rv=$adgod_rl; "
            + "while IFS= read -r adgod_rl || [ -n \"$adgod_rl\" ]; do adgod_rv=\"$adgod_rv\n$adgod_rl\"; done; fi; } < \"$1\"; ADGOD_READ_RESULT=$adgod_rv; }\n"
            + "adgod_decode_path() {\n"
            + "    adgod_b64_canon \"$1\" || return 1\n"
            + "    ADGOD_DECODED=$(adgod_b64_dec \"$1\" /proc/self/fd/1 1) || return 1\n"
            + "    ADGOD_DECODED=${ADGOD_DECODED%.}\n"
            + "    [ -n \"$ADGOD_DECODED\" ]\n"
            + "}\n"
            + rootForPathSh("}\n")
            + parentSafeSh()
            + pairSafeSh("}\n")
            + "adgod_parse_index_line() {\n"
            + "    adgod_line=$1; ADGOD_PARSED_DEST=''; ADGOD_PARSED_ORIG=''; ADGOD_PARSED_DEST_B64=''; ADGOD_PARSED_ORIG_B64=''\n"
            + "    case \"$adgod_line\" in\n"
            + "        ADGOD_TRASH_V2\"$ADGOD_TAB\"*)\n"
            + "            adgod_rest=${adgod_line#*\"$ADGOD_TAB\"}; adgod_d64=${adgod_rest%%\"$ADGOD_TAB\"*}\n"
            + "            [ \"$adgod_d64\" != \"$adgod_rest\" ] || return 1\n"
            + "            adgod_o64=${adgod_rest#*\"$ADGOD_TAB\"}\n"
            + "            case \"$adgod_o64\" in *\"$ADGOD_TAB\"*) return 1;; esac\n"
            + "            adgod_decode_path \"$adgod_d64\" || return 1; ADGOD_PARSED_DEST=$ADGOD_DECODED; ADGOD_PARSED_DEST_B64=$adgod_d64\n"
            + "            adgod_decode_path \"$adgod_o64\" || return 1; ADGOD_PARSED_ORIG=$ADGOD_DECODED; ADGOD_PARSED_ORIG_B64=$adgod_o64;;\n"
            + "        *)\n"
            + "            case \"$adgod_line\" in\n"
            + "                *\"$ADGOD_TAB\"*) ADGOD_PARSED_DEST=${adgod_line%%\"$ADGOD_TAB\"*}; ADGOD_PARSED_ORIG=${adgod_line#*\"$ADGOD_TAB\"};;\n"
            + "                *) return 1;;\n"
            + "            esac\n"
            + "            case \"$ADGOD_PARSED_ORIG\" in *\"$ADGOD_TAB\"*) return 1;; esac;;\n"
            + "    esac\n"
            + "    adgod_pair_safe \"$ADGOD_PARSED_DEST\" \"$ADGOD_PARSED_ORIG\"\n"
            + "}\n"
            + "adgod_pair_b64() {\n"
            + "    case \"$1\" in\n"
            + "        *[!A-Za-z0-9_./-]*) ;;\n"
            + "        *)\n"
            + "            adgod_pa=$1; adgod_pb=$2; adgod_pn=${#adgod_pa}; adgod_prem=$((adgod_pn % 3))\n"
            + "            if [ \"$adgod_prem\" = 0 ]; then adgod_ppad=0; elif [ \"$adgod_prem\" = 1 ]; then adgod_ppad=2; else adgod_ppad=1; fi\n"
            + "            adgod_pw=1; adgod_pfmt='%s%s'\n"
            + "            if [ \"$adgod_ppad\" = 1 ]; then adgod_pfmt='%s\\000%s'; elif [ \"$adgod_ppad\" = 2 ]; then adgod_pfmt='%s\\000\\000%s'; fi\n"
            + "            if [ \"$ADGOD_B64W\" = 1 ]; then adgod_ps=$(printf \"$adgod_pfmt\" \"$adgod_pa\" \"$adgod_pb\" | base64 -w 0 2>/dev/null) || adgod_pw=0\n"
            + "            else adgod_praw=$(printf \"$adgod_pfmt\" \"$adgod_pa\" \"$adgod_pb\" | base64 2>/dev/null) || adgod_pw=0; "
            + "if [ \"$adgod_pw\" = 1 ]; then adgod_ps=''; while IFS= read -r adgod_pln || [ -n \"$adgod_pln\" ]; do adgod_pln=${adgod_pln%\"$ADGOD_CR\"}; adgod_ps=\"$adgod_ps$adgod_pln\"; done <<EOF\n$adgod_praw\nEOF\nfi; fi\n"
            + "            if [ \"$adgod_pw\" = 1 ]; then\n"
            + "                    adgod_pg4=$(( (adgod_pn + adgod_ppad) / 3 * 4 )); adgod_pq=''; adgod_pu='????'; adgod_pk=$((adgod_pg4 / 4))\n"
            + "                    while [ \"$adgod_pk\" -gt 0 ]; do\n"
            + "                        if [ $((adgod_pk % 2)) -eq 1 ]; then adgod_pq=\"$adgod_pq$adgod_pu\"; fi\n"
            + "                        adgod_pu=\"$adgod_pu$adgod_pu\"; adgod_pk=$((adgod_pk / 2))\n"
            + "                    done\n"
            + "                    adgod_ptail=${adgod_ps#$adgod_pq}; adgod_pchunk=${adgod_ps%\"$adgod_ptail\"}\n"
            + "                    if [ \"$adgod_prem\" = 0 ]; then adgod_pair_d=$adgod_pchunk\n"
            + "                    elif [ \"$adgod_prem\" = 1 ]; then adgod_pbase=${adgod_pchunk%????}; adgod_plg=${adgod_pchunk#\"$adgod_pbase\"}; adgod_pair_d=\"$adgod_pbase${adgod_plg%\"${adgod_plg#??}\"}==\"\n"
            + "                    else adgod_pbase=${adgod_pchunk%????}; adgod_plg=${adgod_pchunk#\"$adgod_pbase\"}; adgod_pair_d=\"$adgod_pbase${adgod_plg%\"${adgod_plg#???}\"}=\"; fi\n"
            + "                    adgod_pair_o=$adgod_ptail\n"
            + "                    return 0\n"
            + "                fi\n"
            + "            ;;\n"
            + "    esac\n"
            + "    adgod_b64_fill \"$1\" || return 1; adgod_pair_d=$ADGOD_B64_RESULT\n"
            + "    adgod_b64_fill \"$2\" || return 1; adgod_pair_o=$ADGOD_B64_RESULT\n"
            + "}\n"
            + "adgod_write_record() { adgod_pair_b64 \"$1\" \"$2\" || return 1; printf 'ADGOD_TRASH_V2\\t%s\\t%s\\n' \"$adgod_pair_d\" \"$adgod_pair_o\"; }\n"
            + "adgod_lock_index() {\n"
            + "    [ ! -L \"$ADGOD_INDEX_DIR\" ] && [ ! -L \"$ADGOD_TRASH_DIR\" ] || return 1\n"
            + "    umask 077\n"
            + "    mkdir -p \"$ADGOD_INDEX_DIR\" \"$ADGOD_TRASH_DIR\" 2>/dev/null || return 1\n"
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
            + "adgod_unlock_index() { exec 9>&-; }\n";
    }

    /**
     * 回收站移动专用函数（索引追加/回滚与移动）：只有会调用 adgod_rm_list 的回收站脚本、
     * 勾选删除脚本与移动 worker 需要；恢复/清空/不含移动任务不再携带（约 3.4KB）。
     */
    /**
     * 第 302 轮：回收站移动函数单一模板 —— `adgod_trash_move_locked`（运行时配对索引写入）
     * 与 `adgod_trash_move_locked_b64`（预编码索引写入）的路径安全守卫与 mv/回退逻辑完全一致，
     * 仅签名与索引写入行不同。
     */
    private static String trashMoveLockedSh(boolean precomputed) {
        return "adgod_trash_move_locked" + (precomputed ? "_b64" : "") + "() {\n"
            + (precomputed ? "    adgod_src=$1; adgod_target=$2; adgod_td=$3; adgod_to=$4\n"
                           : "    adgod_src=$1; adgod_target=$2\n")
            + "    adgod_pair_safe \"$adgod_target\" \"$adgod_src\" || return 1\n"
            + "    if ! adgod_path_present \"$adgod_src\" || adgod_path_present \"$adgod_target\"; then return 1; fi\n"
            + "    adgod_parent_safe \"$adgod_src\" || return 1\n"
            + "    if ! adgod_path_present \"$adgod_src\" || adgod_path_present \"$adgod_target\"; then return 1; fi\n"
            + (precomputed
                ? "    [ -n \"$adgod_td\" ] && [ -n \"$adgod_to\" ] || return 1\n"
                  + "    if [ \"${ADGOD_IDX_WFD:-0}\" = 1 ]; then printf 'ADGOD_TRASH_V2\\t%s\\t%s\\n' \"$adgod_td\" \"$adgod_to\" >&3 || return 1; else printf 'ADGOD_TRASH_V2\\t%s\\t%s\\n' \"$adgod_td\" \"$adgod_to\" >> \"$ADGOD_INDEX_FILE\" || return 1; fi\n"
                : "    # Write-ahead: an interrupted move never leaves an unindexed recycle object.\n"
                  + "    adgod_index_append_locked \"$adgod_target\" \"$adgod_src\" || return 1\n")
            + "    if mv -n \"$adgod_src\" \"$adgod_target\" 2>/dev/null && ! adgod_path_present \"$adgod_src\" && adgod_path_present \"$adgod_target\"; then return 0; fi\n"
            + "    if adgod_path_present \"$adgod_src\" && ! adgod_path_present \"$adgod_target\"; then adgod_index_drop_and_reopen_locked \"$adgod_target\" \"$adgod_src\" || true; fi\n"
            + "    return 1\n"
            + "}\n";
    }

    private static String trashMoveFunctions() {
        return lineCountSh()
            + "adgod_index_append_open() { if [ \"${ADGOD_IDX_WFD:-0}\" = 1 ]; then return 0; fi; exec 3>> \"$ADGOD_INDEX_FILE\" || return 1; ADGOD_IDX_WFD=1; }\n"
            + "adgod_index_append_close() { if [ \"${ADGOD_IDX_WFD:-0}\" = 1 ]; then exec 3>&-; ADGOD_IDX_WFD=0; fi; }\n"
            + "adgod_index_append_locked() {\n"
            + "    adgod_pair_b64 \"$1\" \"$2\" || return 1\n"
            + "    if [ \"${ADGOD_IDX_WFD:-0}\" = 1 ]; then printf 'ADGOD_TRASH_V2\\t%s\\t%s\\n' \"$adgod_pair_d\" \"$adgod_pair_o\" >&3 || return 1; else printf 'ADGOD_TRASH_V2\\t%s\\t%s\\n' \"$adgod_pair_d\" \"$adgod_pair_o\" >> \"$ADGOD_INDEX_FILE\" || return 1; fi\n"
            + "}\n"
            + "adgod_index_drop_record_locked() {\n"
            + "    adgod_drop_dest=$1; adgod_drop_orig=$2\n"
            + "    adgod_drop_tmp=$(mktemp \"$ADGOD_INDEX_DIR/.index.XXXXXX\") || return 1\n"
            + "    exec 4>> \"$adgod_drop_tmp\" || { rm -f \"$adgod_drop_tmp\"; return 1; }\n"
            + "    while IFS= read -r adgod_raw || [ -n \"$adgod_raw\" ]; do\n"
            + "        adgod_drop=0\n"
            + "        if adgod_parse_index_line \"$adgod_raw\"; then\n"
            + "            if [ \"$ADGOD_PARSED_DEST\" = \"$adgod_drop_dest\" ] && [ \"$ADGOD_PARSED_ORIG\" = \"$adgod_drop_orig\" ]; then adgod_drop=1; fi\n"
            + "        fi\n"
            + "        if [ \"$adgod_drop\" = 0 ]; then printf '%s\\n' \"$adgod_raw\" >&4 || { exec 4>&-; rm -f \"$adgod_drop_tmp\"; return 1; }; fi\n"
            + "    done < \"$ADGOD_INDEX_FILE\"\n"
            + "    exec 4>&-\n"
            + "    mv -f \"$adgod_drop_tmp\" \"$ADGOD_INDEX_FILE\" || { rm -f \"$adgod_drop_tmp\"; return 1; }\n"
            + "}\n"
            + "adgod_index_drop_and_reopen_locked() {\n"
            + "    adgod_drw=${ADGOD_IDX_WFD:-0}\n"
            + "    adgod_index_append_close\n"
            + "    adgod_index_drop_record_locked \"$1\" \"$2\" || true\n"
            + "    if [ \"$adgod_drw\" = 1 ]; then adgod_index_append_open || true; fi\n"
            + "}\n"
            + trashMoveLockedSh(false)
            + trashMoveLockedSh(true);
    }

    /** 回收站消费（列表恢复/删除/清空）：只被回收站弹窗脚本使用，规则垃圾移动 worker 不需要。 */
    private static String trashConsumeFunction() {
        return trashConsumeCore(true, true);
    }

    /** 按模式裁剪的消费函数：恢复脚本只带恢复路径，清空/删除脚本只带删除与清理路径。 */
    private static String trashConsumeFunction(boolean restore) {
        return trashConsumeCore(restore, !restore);
    }

    private static String trashConsumeCore(boolean restore, boolean delete) {
        boolean streamDelete = delete && !restore;
        return "adgod_index_key() {\n"
            + "    adgod_kd=$ADGOD_PARSED_DEST_B64; adgod_ko=$ADGOD_PARSED_ORIG_B64\n"
            + "    if [ -z \"$adgod_kd\" ]; then adgod_b64_fill \"$ADGOD_PARSED_DEST\" || return 1; adgod_kd=$ADGOD_B64_RESULT; fi\n"
            + "    if [ -z \"$adgod_ko\" ]; then adgod_b64_fill \"$ADGOD_PARSED_ORIG\" || return 1; adgod_ko=$ADGOD_B64_RESULT; fi\n"
            + "    ADGOD_RECORD_KEY=\"$adgod_kd$ADGOD_TAB$adgod_ko\"\n"
            + "}\n"
            + "adgod_consume_index() {\n"
            + "    adgod_mode=$1; adgod_all=$2; n=0; b=0; adgod_failure=0\n"
            + "    adgod_use_fast=${adgod_fast_select:-0}; adgod_fast_select=0\n"
            + "    adgod_lock_index || { echo '回收站索引加锁失败' >&2; return 1; }\n"
            // 第 376 轮：索引不存在/为空时恢复/清空/勾选都无事可做，直接解锁返回 0 项，
            // 不再创建 next/purge 临时文件或跑预扫描 awk。lock_index 已负责旧索引迁移/建空索引。
            + "    if [ ! -s \"$ADGOD_INDEX_FILE\" ]; then adgod_unlock_index; echo '处理 0 项'; echo 'STAT=0|0'; return 0; fi\n"
            // 第 389 轮：先判定小索引（<32 条永远不会进入快路径），
            // 小索引跳过预扫描 awk、.fb64 与勾选 .marks 临时文件，直接走逐条回退循环。
            // 第 405 轮：用 shell 读至多 32 行取代 wc -l 外进程，去掉命令替换子 shell。
            + "adgod_cs=1; if [ -r \"$ADGOD_INDEX_FILE\" ]; then if exec 3< \"$ADGOD_INDEX_FILE\"; then adgod_cs_ln=0; while [ \"$adgod_cs_ln\" -lt 32 ]; do adgod_cs_x=''; IFS= read -r adgod_cs_x <&3 || [ -n \"$adgod_cs_x\" ] || break; adgod_cs_ln=$((adgod_cs_ln+1)); done; exec 3<&-; [ \"$adgod_cs_ln\" -lt 32 ] || adgod_cs=0; fi; fi; "
            + "    adgod_next=$(mktemp \"$ADGOD_INDEX_DIR/.index.XXXXXX\") || { adgod_unlock_index; return 1; }\n"
            + "    exec 8>> \"$adgod_next\" || { rm -f \"$adgod_next\"; adgod_unlock_index; return 1; }\n"
            + (delete ? "    adgod_pw=\"$ADGOD_INDEX_DIR/.work.$$.purge\"; adgod_purge=0; adgod_pn=0\n"
            + "    if [ \"$adgod_mode\" = delete ] && : > \"$adgod_pw.d\" 2>/dev/null && : > \"$adgod_pw.r\" 2>/dev/null && : > \"$adgod_pw.m\" 2>/dev/null; then adgod_purge=1; exec 6>> \"$adgod_pw.d\"; exec 7>> \"$adgod_pw.r\"; exec 4>> \"$adgod_pw.m\"; fi\n" : "")
            + "    adgod_marks=0; adgod_pre_ok=0; adgod_pre_n=0; adgod_pre_bad=0; adgod_marks_file=''\n"
            + "    adgod_self=sh;\n"
            + (streamDelete
                ? "    adgod_fres=\"$ADGOD_INDEX_DIR/.work.$$.fres\"\n"
                : "    adgod_fb64=\"$ADGOD_INDEX_DIR/.work.$$.fb64\"; adgod_fres=\"$ADGOD_INDEX_DIR/.work.$$.fres\"\n")
            // 第 291 轮：勾选路径的 marks 与解码流合并为一次索引扫描（consumeDecodeAwkScript），
            // 少一次全量 awk 读取；bad=1 时仍保留完整 marks 供慢速逐条回退。
            + (restore && delete ? "    adgod_cv=''; if [ \"$adgod_mode\" = restore ]; then adgod_cv=128; fi\n" : "")
            + "    adgod_jok=0; adgod_j1=/dev/null\n"
            + "if [ \"$adgod_cs\" = 1 ]; then :\n"
            + "elif [ \"$adgod_all\" = 1 ]; then adgod_jok=1\n"
            + "    elif [ \"$adgod_use_fast\" = 1 ] && [ -n \"${ADGOD_SEL_CHOSEN:-}\" ] && [ -r \"$ADGOD_SEL_CHOSEN\" ] && : > \"$ADGOD_INDEX_DIR/.work.$$.marks\" 2>/dev/null; then adgod_marks_file=\"$ADGOD_INDEX_DIR/.work.$$.marks\"; adgod_j1=\"$ADGOD_SEL_CHOSEN\"; adgod_jok=1; fi\n"
            // 第 445 轮：清空/删除快路径把索引预扫描 awk 的 base64 stdout 直接流入
            // base64 -d/tr/xargs deleteWorker，去掉整份 .fb64 临时文件的写盘与回读；
            // awk 汇总写 FD9 状态文件，两个退出码也用 A/B 标签写入，结束后校验再决定快路径。
            + (streamDelete
                ? "    adgod_dstream=0\n"
                + "    if [ \"$adgod_jok\" = 1 ] && [ -r \"$ADGOD_INDEX_FILE\" ] && [ \"$adgod_purge\" = 1 ] && : > \"$ADGOD_INDEX_DIR/.work.$$.fbrc\" 2>/dev/null && : > \"$adgod_fres\" 2>/dev/null; then\n"
                + "        adgod_fbrc=\"$ADGOD_INDEX_DIR/.work.$$.fbrc\"\n"
                + "        adgod_prc=1\n"
                + "        if { exec 5>> \"$adgod_fbrc\"; } 2>/dev/null; then\n"
                + "            if { awk -F\"$ADGOD_TAB\" -v marksf=\"$adgod_marks_file\" -v out=\"/proc/self/fd/1\" -v chunkv='' -v outok=1 -v sumf=\"/proc/self/fd/5\" " + q(consumeDecodeAwkScript()) + " \"$adgod_j1\" \"$ADGOD_INDEX_FILE\" 2>/dev/null; printf 'A%s\\n' \"$?\" >&5; } | { base64 -d 2>/dev/null; printf 'B%s\\n' \"$?\" >&5; } | tr -s '\\000' '\\000' | xargs -0 -n 512 \"$adgod_self\" -c " + q(deleteWorkerSh()) + " adgod \"$adgod_pw.d\" > \"$adgod_fres\" 2>/dev/null; then adgod_prc=0; else adgod_prc=$?; fi\n"
                + "            exec 5>&-\n"
                + "            adgod_fbrc_ok=1; adgod_fsaw=0; adgod_fark=-1; adgod_fbrk=-1; adgod_pre_sum=''\n"
                + "            while IFS= read -r adgod_bl || [ -n \"$adgod_bl\" ]; do\n"
                + "                case \"$adgod_bl\" in\n"
                + "                    S*) [ \"$adgod_fsaw\" = 0 ] || adgod_fbrc_ok=0; adgod_fsaw=1; adgod_pre_sum=${adgod_bl#S};;\n"
                + "                    A*) [ \"$adgod_fark\" = -1 ] || adgod_fbrc_ok=0; adgod_fark=${adgod_bl#A};;\n"
                + "                    B*) [ \"$adgod_fbrk\" = -1 ] || adgod_fbrc_ok=0; adgod_fbrk=${adgod_bl#B};;\n"
                + "                    *) adgod_fbrc_ok=0;;\n"
                + "                esac\n"
                + "            done < \"$adgod_fbrc\"\n"
                + "            if [ \"$adgod_fbrc_ok\" = 1 ] && [ \"$adgod_fsaw\" = 1 ] && [ \"$adgod_fark\" = 0 ]; then\n"
                + "                adgod_pn=${adgod_pre_sum%%|*}; adgod_pb=${adgod_pre_sum#*|}\n"
                + "                case \"$adgod_pn\" in ''|*[!0-9]*) adgod_pn=-1;; esac\n"
                + "                case \"$adgod_pb\" in 0|1) ;; *) adgod_pb=-1;; esac\n"
                + "                if [ \"$adgod_pn\" -ge 0 ] && [ \"$adgod_pb\" -ge 0 ]; then\n"
                + "                    adgod_pre_n=$adgod_pn; adgod_pre_bad=$adgod_pb\n"
                + "                    if [ -n \"$adgod_marks_file\" ]; then if exec 3< \"$adgod_marks_file\"; then adgod_marks=1; if [ \"$adgod_pre_bad\" = 0 ]; then adgod_pre_ok=1; fi; fi\n"
                + "                    elif [ \"$adgod_pre_bad\" = 0 ]; then adgod_pre_ok=1; fi\n"
                + "                    if [ \"$adgod_pre_bad\" = 0 ] && [ \"$adgod_fbrk\" = 0 ] && [ \"$adgod_prc\" = 0 ]; then adgod_dstream=1; fi\n"
                + "                fi\n"
                + "            fi\n"
                + "        fi\n"
                + "    fi\n"
                + "    if [ \"$adgod_pre_ok\" != 1 ]; then : > \"$adgod_pw.d\" 2>/dev/null; : > \"$adgod_fres\" 2>/dev/null; fi\n"
                : "    if [ \"$adgod_jok\" = 1 ] && [ -r \"$ADGOD_INDEX_FILE\" ] && " + (restore && delete ? "{ [ \"$adgod_mode\" = restore ] || [ \"$adgod_purge\" = 1 ]; }" : restore ? "[ \"$adgod_mode\" = restore ]" : "[ \"$adgod_purge\" = 1 ]") + " && : > \"$adgod_fb64\" 2>/dev/null; then\n"
                + "        if adgod_pre_sum=$(awk -F\"$ADGOD_TAB\" -v marksf=\"$adgod_marks_file\" -v out=\"$adgod_fb64\" " + (restore && delete ? "-v chunkv=\"$adgod_cv\"" : restore ? "-v chunkv=128" : "-v chunkv=''") + " -v outok=1 " + q(consumeDecodeAwkScript()) + " \"$adgod_j1\" \"$ADGOD_INDEX_FILE\" 2>/dev/null); then\n"
                + "            adgod_pn=${adgod_pre_sum%%|*}; adgod_pb=${adgod_pre_sum#*|}\n"
                + "            case \"$adgod_pn\" in ''|*[!0-9]*) adgod_pn=-1;; esac\n"
                + "            case \"$adgod_pb\" in 0|1) ;; *) adgod_pb=-1;; esac\n"
                + "            if [ \"$adgod_pn\" -ge 0 ] && [ \"$adgod_pb\" -ge 0 ]; then\n"
                + "                adgod_pre_n=$adgod_pn; adgod_pre_bad=$adgod_pb\n"
                + "                if [ -n \"$adgod_marks_file\" ]; then if exec 3< \"$adgod_marks_file\"; then adgod_marks=1; if [ \"$adgod_pre_bad\" = 0 ]; then adgod_pre_ok=1; fi; fi\n"
                + "                elif [ \"$adgod_pre_bad\" = 0 ]; then adgod_pre_ok=1; fi\n"
                + "            fi\n"
                + "        fi\n"
                + "    fi\n")
            + (restore ? "    adgod_fast=0; adgod_fast_n=0; adgod_chunks=0;\n" : "")
            + (restore ? "    adgod_rp_marks=0\n"
            + "    if [ \"$adgod_mode\" = restore ] && [ \"$adgod_pre_ok\" = 1 ] && : > \"$adgod_fres\" 2>/dev/null; then\n"
            + "        adgod_fp_ok=1; adgod_mf=''; adgod_fast_n=$adgod_pre_n\n"
            + "        if [ \"$adgod_all\" != 1 ]; then adgod_rp_marks=1; adgod_mf=\"$adgod_marks_file\"; fi\n"
            + "        if [ \"$adgod_fast_n\" -ge 32 ]; then\n"
            + "            adgod_chunks=$(( (adgod_fast_n + 127) / 128 )); adgod_cok=1\n"
            + "            : > \"$adgod_fres\" 2>/dev/null || adgod_cok=0\n"
            + "            adgod_ci=0\n"
            + "            while [ \"$adgod_ci\" -lt \"$adgod_chunks\" ] && [ \"$adgod_cok\" = 1 ]; do\n"
            + "                adgod_cj=0\n"
            // 第 441 轮：128 项分片的并发窗口由 4 提到 8（覆盖 1024 项以内单轮完成），仍按分片序号保序合并。
            + "                while [ \"$adgod_cj\" -lt 8 ] && [ \"$adgod_ci\" -lt \"$adgod_chunks\" ]; do\n"
            + "                    : > \"$adgod_fres.$adgod_ci\" 2>/dev/null || { adgod_cok=0; break; }\n"
            + "                    ( base64 -d < \"$adgod_fb64.$adgod_ci\" 2>/dev/null | tr -s '\\000' '\\000' | xargs -0 -n 512 \"$adgod_self\" -c " + q(restoreWorkerSh()) + " adgod > \"$adgod_fres.$adgod_ci\" 2>/dev/null ) &\n"
            + "                    adgod_ci=$((adgod_ci+1)); adgod_cj=$((adgod_cj+1))\n"
            + "                done\n"
            + "                wait\n"
            + "            done\n"
            // 第 442 轮：成功路径不再逐片 cat 合并 fres，第二遍 awk 直接按 fres.0..N-1 读取；
            // 分片文件在第二遍 awk/回退分支真正做到单点删除，失败回退仍在读取前按序合并。
            + "            if [ \"$adgod_cok\" = 1 ]; then adgod_fast=1; fi\n"
            + "        fi\n"
            + "    fi\n"
            + "    if [ \"$adgod_fast\" = 1 ]; then\n"
            // 第 412 轮：恢复第二遍 awk 读 fres 时同步校验行数（need），不一致退出 3 并走慢速回退，
            // 去掉 adgod_line_count wc 调用；恢复脚本不再需要 lineCountSh。
            + "        adgod_ftry=1; adgod_awk_ok=1; adgod_mf2=''; if [ \"$adgod_rp_marks\" = 1 ]; then adgod_mf2=\"$adgod_marks_file\"; fi\n"
            + "        adgod_ferr=\"$ADGOD_INDEX_DIR/.work.$$.ferr\"\n"
            + "        if adgod_sum=$(awk -v fres=\"$adgod_fres\" -v mf=\"$adgod_mf2\" -v nextf=\"/proc/$$/fd/8\" -v errf=\"$adgod_ferr\" -v need=\"$adgod_fast_n\" -v chunks=\"$adgod_chunks\" " + q(restoreSecondPassAwkScript()) + " \"$ADGOD_INDEX_FILE\" 2>/dev/null); then\n"
            + "            adgod_slast=${adgod_sum##*\"$ADGOD_LF\"}; adgod_sbody=''\n"
            + "            if [ \"$adgod_sum\" != \"$adgod_slast\" ]; then adgod_sbody=${adgod_sum%\"$ADGOD_LF\"*}; fi\n"
            + "            adgod_sn=${adgod_slast%%|*}; adgod_sf=${adgod_slast#*|}\n"
            + "            case \"$adgod_sn\" in ''|*[!0-9]*) adgod_awk_ok=0;; esac\n"
            + "            case \"$adgod_sf\" in 0|1) ;; *) adgod_awk_ok=0;; esac\n"
            + "        else adgod_arc=$?; adgod_awk_ok=0; if [ \"$adgod_arc\" = 3 ]; then adgod_ftry=0; fi; fi\n"
            + "        if [ \"$adgod_awk_ok\" = 1 ]; then\n"
            + "            n=$adgod_sn; [ \"$adgod_sf\" = 1 ] && adgod_failure=1; [ -z \"$adgod_sbody\" ] || printf '%s\\n' \"$adgod_sbody\"; [ -s \"$adgod_ferr\" ] && cat \"$adgod_ferr\" >&2 2>/dev/null || :\n"
            + "        fi\n"
            + "        if [ \"$adgod_ftry\" = 1 ]; then\n"
            + "        if [ \"$adgod_awk_ok\" != 1 ]; then\n"
            + "            n=0; adgod_failure=0; : > \"$adgod_next\" 2>/dev/null\n"
            + "            adgod_ci=0\n"
            + "            while [ \"$adgod_ci\" -lt \"$adgod_chunks\" ]; do cat \"$adgod_fres.$adgod_ci\" >> \"$adgod_fres\" 2>/dev/null; adgod_ci=$((adgod_ci+1)); done\n"
            + "            exec 4< \"$adgod_fres\"\n"
            + "            while IFS= read -r adgod_raw || [ -n \"$adgod_raw\" ]; do\n"
            + "                if [ \"$adgod_rp_marks\" = 1 ]; then\n"
            + "                    adgod_mark=''; IFS= read -r adgod_mark <&3 || adgod_mark=''\n"
            + "                    if [ \"$adgod_mark\" = 0 ]; then printf '%s\\n' \"$adgod_raw\" >&8 || { rm -f \"$adgod_next\"; adgod_unlock_index; return 1; }; continue; fi\n"
            + "                fi\n"
            + "                adgod_res=''; IFS= read -r adgod_res <&4 || adgod_res=''\n"
            + "                if [ -z \"$adgod_res\" ]; then adgod_st=4; adgod_name=''; else adgod_st=${adgod_res%%\"$ADGOD_TAB\"*}; adgod_name=${adgod_res#*\"$ADGOD_TAB\"}; fi\n"
            + "                adgod_keep=1\n"
            + "                case \"$adgod_st\" in\n"
            + "                    1) n=$((n+1)); adgod_keep=0; echo \"已恢复 $adgod_name\";;\n"
            + "                    2) echo \"跳过（回收站对象不存在）$adgod_name\" >&2;;\n"
            + "                    3) echo \"跳过（原位置已有文件）$adgod_name\";;\n"
            + "                    4) adgod_failure=1; echo \"恢复失败，索引已保留 $adgod_name\" >&2;;\n"
            + "                esac\n"
            + "                if [ \"$adgod_keep\" = 1 ]; then printf '%s\\n' \"$adgod_raw\" >&8 || { rm -f \"$adgod_next\"; adgod_unlock_index; return 1; }; fi\n"
            + "            done < \"$ADGOD_INDEX_FILE\"\n"
            + "            exec 4<&-\n"
            + "        fi\n"
            + "        adgod_ci=0\n"
            + "        while [ \"$adgod_ci\" -lt \"$adgod_chunks\" ]; do rm -f \"$adgod_fb64.$adgod_ci\" \"$adgod_fres.$adgod_ci\" 2>/dev/null; adgod_ci=$((adgod_ci+1)); done\n"
            + "        if [ \"$adgod_rp_marks\" = 1 ]; then exec 3<&-; adgod_marks=0; fi\n"
            + "        exec 8>&-; rm -f \"$adgod_fb64\" \"$adgod_fres\" 2>/dev/null\n"
            + "        if ! mv -f \"$adgod_next\" \"$ADGOD_INDEX_FILE\"; then rm -f \"$adgod_next\"; adgod_unlock_index; echo '索引提交失败，旧索引已保留' >&2; return 1; fi\n"
            + "        adgod_unlock_index\n"
            + "        echo \"处理 $n 项\"; echo \"STAT=$n|$b\"; [ \"$adgod_failure\" = 0 ]; return $?\n"
            + "        else\n"
            + "            rm -f \"$adgod_fb64\" \"$adgod_fres\" 2>/dev/null\n"
            + "        fi\n"
            + "    fi\n" : "")
            + (delete ? "    adgod_del_fast=0; adgod_fp_n=0\n"
            + (streamDelete
                ? "    if [ \"$adgod_mode\" = delete ] && [ \"$adgod_purge\" = 1 ] && [ \"$adgod_pre_ok\" = 1 ]; then\n"
                + "        adgod_fp_ok=1; adgod_fp_marks=0; adgod_mf=''; adgod_fp_n=$adgod_pre_n\n"
                + "        if [ \"$adgod_all\" != 1 ]; then adgod_fp_marks=1; adgod_mf=\"$adgod_marks_file\"; fi\n"
                + "        if [ \"$adgod_fp_n\" -ge 32 ] && [ \"$adgod_dstream\" = 1 ] && [ -s \"$adgod_fres\" ]; then adgod_del_fast=1; fi\n"
                + "        if [ \"$adgod_del_fast\" != 1 ]; then : > \"$adgod_pw.d\" 2>/dev/null; : > \"$adgod_fres\" 2>/dev/null; fi\n"
                + "    fi\n"
                : "    if [ \"$adgod_mode\" = delete ] && [ \"$adgod_purge\" = 1 ] && [ \"$adgod_pre_ok\" = 1 ] && : > \"$adgod_fres\" 2>/dev/null; then\n"
                + "        adgod_fp_ok=1; adgod_fp_marks=0; adgod_mf=''; adgod_fp_n=$adgod_pre_n\n"
                + "        if [ \"$adgod_all\" != 1 ]; then adgod_fp_marks=1; adgod_mf=\"$adgod_marks_file\"; fi\n"
                + "        if [ \"$adgod_fp_n\" -ge 32 ]; then\n"
                + "            if base64 -d < \"$adgod_fb64\" 2>/dev/null | tr -s '\\000' '\\000' | xargs -0 -n 512 \"$adgod_self\" -c " + q(deleteWorkerSh()) + " adgod \"$adgod_pw.d\" > \"$adgod_fres\" 2>/dev/null; then\n"
                + "                adgod_del_fast=1\n"
                + "            fi\n"
                + "        fi\n"
                + "        if [ \"$adgod_del_fast\" != 1 ]; then : > \"$adgod_pw.d\" 2>/dev/null; fi\n"
                + "    fi\n")
            + "    if [ \"$adgod_del_fast\" = 1 ]; then\n"
            // 第 413 轮：删除/清空第二遍 awk 读 fres 时同步校验行数（need），不一致 exit 3 并回退慢速循环，
            // 去掉 adgod_line_count wc；consume 脚本不再需要 lineCountSh。
            + "        adgod_dtry=1; adgod_awk_ok=1; adgod_mf2=''; if [ \"$adgod_fp_marks\" = 1 ]; then adgod_mf2=\"$adgod_marks_file\"; fi\n"
            + "        adgod_ferr=\"$ADGOD_INDEX_DIR/.work.$$.ferr\"\n"
            + "        if : > \"$adgod_ferr\" 2>/dev/null; then\n"
            + "            if adgod_sum=$(awk -v fres=\"$adgod_fres\" -v mf=\"$adgod_mf2\" -v nextf=\"/proc/$$/fd/8\" -v radd=\"/proc/$$/fd/7\" -v madd=\"/proc/$$/fd/4\" -v errf=\"$adgod_ferr\" -v purge=\"$adgod_purge\" -v need=\"$adgod_fp_n\" " + q(deleteSecondPassAwkScript()) + " \"$ADGOD_INDEX_FILE\" 2>/dev/null); then\n"
            + "                adgod_sn=${adgod_sum%%|*}; adgod_srest=${adgod_sum#*|}; adgod_sf=${adgod_srest%%|*}; adgod_pn=${adgod_srest#*|}\n"
            + "                case \"$adgod_sn\" in ''|*[!0-9]*) adgod_awk_ok=0;; esac\n"
            + "                case \"$adgod_sf\" in ''|*[!0-9]*) adgod_awk_ok=0;; esac\n"
            + "                case \"$adgod_pn\" in ''|*[!0-9]*) adgod_awk_ok=0;; esac\n"
            + "            else adgod_arc=$?; adgod_awk_ok=0; if [ \"$adgod_arc\" = 3 ]; then adgod_dtry=0; adgod_del_fast=0; fi; fi\n"
            + "        else adgod_awk_ok=0; fi\n"
            + "        if [ \"$adgod_awk_ok\" = 1 ]; then\n"
            + "            cat \"$adgod_ferr\" >&2 2>/dev/null || :\n"
            + "        fi\n"
            + "        rm -f \"$adgod_ferr\" 2>/dev/null\n"
            + "        if [ \"$adgod_dtry\" = 1 ]; then\n"
            + "        if [ \"$adgod_awk_ok\" != 1 ]; then\n"
            + "            adgod_pn=0; : > \"$adgod_next\" 2>/dev/null; : > \"$adgod_pw.r\" 2>/dev/null; : > \"$adgod_pw.m\" 2>/dev/null\n"
            + "            exec 5< \"$adgod_fres\"\n"
            + "            while IFS= read -r adgod_raw || [ -n \"$adgod_raw\" ]; do\n"
            + "                if [ \"$adgod_fp_marks\" = 1 ]; then\n"
            + "                    adgod_mark=''; IFS= read -r adgod_mark <&3 || adgod_mark=''\n"
            + "                    if [ \"$adgod_mark\" = 0 ]; then printf '%s\\n' \"$adgod_raw\" >&8 || { rm -f \"$adgod_next\"; adgod_unlock_index; return 1; }; continue; fi\n"
            + "                fi\n"
            + "                adgod_res=''; IFS= read -r adgod_res <&5 || adgod_res=''\n"
            + "                if [ -z \"$adgod_res\" ]; then adgod_st=0; adgod_name=''; else adgod_st=${adgod_res%%\"$ADGOD_TAB\"*}; adgod_name=${adgod_res#*\"$ADGOD_TAB\"}; fi\n"
            + "                adgod_keep=1\n"
            + "                case \"$adgod_st\" in\n"
            + "                    1) adgod_drest=${adgod_raw#*\"$ADGOD_TAB\"}; adgod_d64=${adgod_drest%%\"$ADGOD_TAB\"*};\n"
            + "                       if [ \"$adgod_purge\" = 1 ] && [ -n \"$adgod_d64\" ] && printf '%s\\n' \"$adgod_raw\" >&7 2>/dev/null && printf '%s\\t%s\\n' \"$adgod_d64\" \"$adgod_name\" >&4 2>/dev/null; then adgod_keep=0; adgod_pn=$((adgod_pn+1)); else adgod_keep=1; fi;;\n"
            + "                    2) echo \"跳过（回收站对象不存在）$adgod_name\" >&2;;\n"
            + "                esac\n"
            + "                if [ \"$adgod_keep\" = 1 ]; then printf '%s\\n' \"$adgod_raw\" >&8 || { rm -f \"$adgod_next\"; adgod_unlock_index; return 1; }; fi\n"
            + "            done < \"$ADGOD_INDEX_FILE\"\n"
            + "            exec 5<&-\n"
            + "        fi\n"
            + "        if [ \"$adgod_fp_marks\" = 1 ]; then exec 3<&-; adgod_marks=0; fi\n"
            + (streamDelete ? "        rm -f \"$adgod_fres\" 2>/dev/null\n" : "        rm -f \"$adgod_fb64\" \"$adgod_fres\" 2>/dev/null\n")
            + "        else\n"
            + "            : > \"$adgod_pw.d\" 2>/dev/null\n"
            + (streamDelete ? "            rm -f \"$adgod_fres\" 2>/dev/null\n" : "            rm -f \"$adgod_fb64\" \"$adgod_fres\" 2>/dev/null\n")
            + "        fi\n"
            + "    fi\n" : "")
            + (delete ? "    if [ \"$adgod_del_fast\" != 1 ]; then\n" : "")
            + "    while IFS= read -r adgod_raw || [ -n \"$adgod_raw\" ]; do\n"
            + "        adgod_keep=1\n"
            + "        adgod_mark=''\n"
            + "        if [ \"$adgod_marks\" = 1 ]; then\n"
            + "            IFS= read -r adgod_mark <&3 || adgod_mark=''\n"
            + "            if [ \"$adgod_mark\" = 0 ]; then\n"
            + "                printf '%s\\n' \"$adgod_raw\" >&8 || { rm -f \"$adgod_next\"; adgod_unlock_index; return 1; }\n"
            + "                continue\n"
            + "            fi\n"
            + "        fi\n"
            + "        if [ \"$adgod_all\" != 1 ] && [ \"$adgod_use_fast\" = 1 ] && [ \"$adgod_marks\" != 1 ]; then\n"
            + "            case \"$adgod_raw\" in\n"
            + "                ADGOD_TRASH_V2\"$ADGOD_TAB\"*)\n"
            + "                    adgod_fastrest=${adgod_raw#*\"$ADGOD_TAB\"}\n"
            + "                    adgod_fastd=${adgod_fastrest%%\"$ADGOD_TAB\"*}\n"
            + "                    if [ \"$adgod_fastd\" != \"$adgod_fastrest\" ]; then\n"
            + "                        adgod_fasto=${adgod_fastrest#*\"$ADGOD_TAB\"}\n"
            + "                        case \"$adgod_fasto\" in *\"$ADGOD_TAB\"*) ;; *)\n"
            + "                            if ! adgod_selected \"$adgod_fastd$ADGOD_TAB$adgod_fasto\"; then\n"
            + "                                printf '%s\\n' \"$adgod_raw\" >&8 || { rm -f \"$adgod_next\"; adgod_unlock_index; return 1; }\n"
            + "                                continue\n"
            + "                            fi;;\n"
            + "                        esac\n"
            + "                    fi;;\n"
            + "            esac\n"
            + "        fi\n"
            + "        if adgod_parse_index_line \"$adgod_raw\"; then\n"
            + "            dest=$ADGOD_PARSED_DEST; orig=$ADGOD_PARSED_ORIG\n"
            + "            adgod_pick=0\n"
            + "            if [ \"$adgod_all\" = 1 ] || [ \"$adgod_mark\" = 1 ]; then adgod_pick=1; else adgod_index_key || ADGOD_RECORD_KEY=''; adgod_selected \"$ADGOD_RECORD_KEY\" && adgod_pick=1; fi\n"
            + "            if [ \"$adgod_pick\" = 1 ]; then\n"
            + "                adgod_name=$orig; adgod_name=${adgod_name%%\"$ADGOD_LF\"*}; adgod_name=${adgod_name%%\"$ADGOD_CR\"*}\n"
            + "                if ! adgod_path_present \"$dest\"; then echo \"跳过（回收站对象不存在）$adgod_name\" >&2\n"
            + (restore && delete ? "                elif [ \"$adgod_mode\" = restore ]; then\n" : "                else\n")
            + (restore ? "                    if adgod_path_present \"$orig\"; then echo \"跳过（原位置已有文件）$adgod_name\"\n"
            + "                    elif adgod_parent_safe \"$orig\" && { [ -d \"${orig%/*}\" ] || { mkdir -p \"${orig%/*}\" 2>/dev/null && adgod_parent_safe \"$orig\"; }; } && mv -n \"$dest\" \"$orig\" 2>/dev/null && ! adgod_path_present \"$dest\" && adgod_path_present \"$orig\"; then\n"
            + "                        n=$((n+1)); adgod_keep=0; echo \"已恢复 $adgod_name\"\n"
            + "                    else adgod_failure=1; echo \"恢复失败，索引已保留 $adgod_name\" >&2; fi\n" : "")
            + (restore && delete ? "                else\n" : "")
            + (delete ? "                    adgod_d64=$ADGOD_PARSED_DEST_B64\n"
            + "                    if [ -z \"$adgod_d64\" ]; then if adgod_b64_fill \"$dest\"; then adgod_d64=$ADGOD_B64_RESULT; fi; fi\n"
            + "                    if [ \"$adgod_purge\" = 1 ] && [ -n \"$adgod_d64\" ] && printf '%s\\0' \"$dest\" >&6 2>/dev/null && printf '%s\\n' \"$adgod_raw\" >&7 2>/dev/null && printf '%s\\t%s\\n' \"$adgod_d64\" \"$adgod_name\" >&4 2>/dev/null; then\n"
            + "                        adgod_keep=0; adgod_pn=$((adgod_pn+1))\n"
            + "                    else\n"
            + "                        adgod_sz=$(du -sb \"$dest\" 2>/dev/null); adgod_sz=${adgod_sz%%[!0-9]*}; case \"$adgod_sz\" in ''|*[!0-9]*) adgod_sz=0;; esac\n"
            + "                        if rm -rf \"$dest\" 2>/dev/null && ! adgod_path_present \"$dest\"; then\n"
            + "                            n=$((n+1)); b=$((b+adgod_sz)); adgod_keep=0; echo \"已永久删除 $adgod_name\"\n"
            + "                        else adgod_failure=1; echo \"删除失败，索引已保留 $adgod_name\" >&2; fi\n"
            + "                    fi\n" : "")
            + "                fi\n"
            + "            fi\n"
            + "        fi\n"
            + "        if [ \"$adgod_keep\" = 1 ]; then\n"
            + "            printf '%s\\n' \"$adgod_raw\" >&8 || { rm -f \"$adgod_next\"; adgod_unlock_index; return 1; }\n"
            + "        fi\n"
            + "    done < \"$ADGOD_INDEX_FILE\"\n"
            + (delete ? "    fi\n" : "")
            + "    if [ \"$adgod_marks\" = 1 ]; then exec 3<&-; adgod_marks=0; fi\n"
            + (delete ? "    if [ \"$adgod_purge\" = 1 ]; then exec 6>&- 7>&- 4>&-; fi\n"
            + "    if [ \"$adgod_purge\" = 1 ] && [ -s \"$adgod_pw.m\" ]; then\n"
            // 第 404 轮：去掉 .purge.s 临时大小文件；du 输出存入变量并 here-doc 计数，
            // 通过 FD3 here-doc 分别供 purge awk 与 shell 回退读取。
            // 第 443 轮：去掉两遍 shell 逐行计数循环（dash 下 600 行约 32ms），du 行数由 purge
            // 汇总 awk 读 sfile 时校验（ns != need 时 exit 3），不齐先重跑 purgeSizeWorker 再重试；
            // 汇总 awk 提前到批量 rm 之前，失败时已写输出丢弃并由壳回退重打文案。
            // 第 444 轮：成功路径输出改由命令替换捕获到变量（末行是 n|b 汇总，前面是逐项文案），
            // 去掉 .work.$$.pout 临时文件及 cat/rm；awk 失败/退出码异常时变量整体丢弃，仍走回退。
            + "        adgod_ps_raw=$(xargs -0 -n 256 du -sb < \"$adgod_pw.d\" 2>/dev/null)\n"
            + "        adgod_sz_ok=0; adgod_pvalid=0; adgod_psum=''; adgod_pout_body=''\n"
            + "        adgod_purge_fmt() { awk -v sfile=\"/proc/self/fd/3\" -v need=\"$adgod_pn\" " + q(purgeOutputAwkScript()) + " \"$adgod_pw.m\" 2>/dev/null; }\n"
            + "        if adgod_pout_all=$(adgod_purge_fmt 3<<EOF\n$adgod_ps_raw\nEOF\n); then adgod_frc=0; else adgod_frc=$?; fi\n"
            + "        if [ \"$adgod_frc\" = 3 ]; then adgod_ps_raw=$(xargs -0 -n 256 sh -c " + q(purgeSizeWorker()) + " sh < \"$adgod_pw.d\" 2>/dev/null); if adgod_pout_all=$(adgod_purge_fmt 3<<EOF\n$adgod_ps_raw\nEOF\n); then adgod_frc=0; else adgod_frc=$?; fi; fi\n"
            + "        if [ \"$adgod_frc\" != 3 ]; then adgod_sz_ok=1; fi\n"
            + "        if [ \"$adgod_sz_ok\" = 1 ]; then adgod_psum=${adgod_pout_all##*\"$ADGOD_LF\"}; adgod_pout_body=''\n"
            + "            case \"$adgod_pout_all\" in *\"$ADGOD_LF\"*) adgod_pout_body=${adgod_pout_all%\"$ADGOD_LF\"*};; esac\n"
            + "            adgod_pcn=${adgod_psum%%|*}; adgod_pcb=${adgod_psum#*|}; adgod_pvalid=1\n"
            + "            case \"$adgod_pcn\" in ''|*[!0-9]*) adgod_pvalid=0;; esac\n"
            + "            case \"$adgod_pcb\" in ''|*[!0-9]*) adgod_pvalid=0;; esac\n"
            + "        fi\n"
            + "        adgod_prc=0\n"
            + "        xargs -0 -n 256 rm -rf -- < \"$adgod_pw.d\" 2>/dev/null || adgod_prc=1\n"
            + "        adgod_pok=0\n"
            + "        if [ \"$adgod_prc\" = 0 ] && [ \"$adgod_sz_ok\" = 1 ]; then\n"
            + "            if [ \"$adgod_pvalid\" = 1 ]; then n=$((n+adgod_pcn)); b=$((b+adgod_pcb)); [ -z \"$adgod_pout_body\" ] || printf '%s\\n' \"$adgod_pout_body\"; adgod_pok=1; fi\n"
            + "            if [ \"$adgod_pok\" != 1 ]; then\n"
            + "                while IFS= read -r adgod_pl || [ -n \"$adgod_pl\" ]; do\n"
            + "                    adgod_sz=''; IFS= read -r adgod_sz <&3 || adgod_sz=0; adgod_sz=${adgod_sz%%[!0-9]*}\n"
            + "                    case \"$adgod_sz\" in ''|*[!0-9]*) adgod_sz=0;; esac\n"
            + "                    adgod_name=${adgod_pl#*\"$ADGOD_TAB\"}\n"
            + "                    n=$((n+1)); b=$((b+adgod_sz)); echo \"已永久删除 $adgod_name\"\n"
            + "                done 3<<EOF < \"$adgod_pw.m\"\n$adgod_ps_raw\nEOF\n"
            + "            fi\n"
            + "        else\n"
            + "            exec 4< \"$adgod_pw.m\"; exec 5< \"$adgod_pw.r\"\n"
            + "            adgod_mline=''; IFS= read -r adgod_mline <&4 || adgod_mline=''\n"
            + "            adgod_rline=''; IFS= read -r adgod_rline <&5 || adgod_rline=''\n"
            + "            while [ -n \"$adgod_mline\" ]; do\n"
            + "                adgod_sz=''; IFS= read -r adgod_sz <&3 || adgod_sz=0; adgod_sz=${adgod_sz%%[!0-9]*}\n"
            + "                case \"$adgod_sz\" in ''|*[!0-9]*) adgod_sz=0;; esac\n"
            + "                adgod_d64=${adgod_mline%%\"$ADGOD_TAB\"*}; adgod_name=${adgod_mline#*\"$ADGOD_TAB\"}\n"
            + "                adgod_ok=0\n"
            + "                if adgod_decode_path \"$adgod_d64\"; then\n"
            + "                    adgod_dest=$ADGOD_DECODED\n"
            + "                    if ! adgod_path_present \"$adgod_dest\"; then adgod_ok=1\n"
            + "                    elif rm -rf \"$adgod_dest\" 2>/dev/null && ! adgod_path_present \"$adgod_dest\"; then adgod_ok=1; fi\n"
            + "                fi\n"
            + "                if [ \"$adgod_ok\" = 1 ]; then\n"
            + "                    n=$((n+1)); b=$((b+adgod_sz)); echo \"已永久删除 $adgod_name\"\n"
            + "                else\n"
            + "                    adgod_failure=1; echo \"删除失败，索引已保留 $adgod_name\" >&2\n"
            + "                    printf '%s\\n' \"$adgod_rline\" >&8 || { rm -f \"$adgod_next\"; adgod_unlock_index; return 1; }\n"
            + "                fi\n"
            + "                IFS= read -r adgod_mline <&4 || adgod_mline=''\n"
            + "                IFS= read -r adgod_rline <&5 || adgod_rline=''\n"
            + "            done 3<<EOF\n$adgod_ps_raw\nEOF\n"
            + "            exec 4<&-; exec 5<&-\n"
            + "        fi\n"
            + "    fi\n" : "")
            + "    exec 8>&-\n"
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
          + "adgod_fdir=${f%/*}; "
          + "case \"$f\" in */*) "
          + "if [ \"$adgod_fdir\" = \"${ADGOD_WDIRL:-}\" ]; then adgod_fpd=${ADGOD_WDIRL_LC:-}; else "
          + "case \"$adgod_fdir\" in *[[:upper:]]*) adgod_fpd=$(printf \"%s.\" \"$adgod_fdir\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_fpd=${adgod_fpd%.};; *) adgod_fpd=$adgod_fdir;; esac; "
          + "ADGOD_WDIRL=$adgod_fdir; ADGOD_WDIRL_LC=$adgod_fpd; fi; "
          + "adgod_fbn=${f##*/}; "
          + "case \"$adgod_fbn\" in *[[:upper:]]*) adgod_fbn=$(printf \"%s.\" \"$adgod_fbn\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_fbn=${adgod_fbn%.};; esac; "
          + "adgod_fp=\"$adgod_fpd/$adgod_fbn\";; "
          + "*) case \"$f\" in *[[:upper:]]*) adgod_fp=$(printf \"%s.\" \"$f\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_fp=${adgod_fp%.};; *) adgod_fp=$f;; esac;; esac; "
          + "adgod_fcl=''; "
          + "if [ -n \"$adgod_fdir\" ] && [ ! -L \"$f\" ]; then "
          + "if [ \"$adgod_fdir\" = \"${ADGOD_WDIR:-}\" ]; then adgod_fc_dir=${ADGOD_WDIR_REAL:-}; adgod_fc_dl=${ADGOD_WDIR_REAL_LC:-}; else "
          + "adgod_fc_dir=$(readlink -f \"$adgod_fdir\" 2>/dev/null && printf \".\"); "
          + "if [ -n \"$adgod_fc_dir\" ]; then adgod_fc_dir=${adgod_fc_dir%.}; adgod_fc_dir=${adgod_fc_dir%?}; fi; "
          + "if [ \"$adgod_fc_dir\" = \"$adgod_fdir\" ] && [ -n \"${adgod_fpd:-}\" ]; then adgod_fc_dl=$adgod_fpd; else case \"$adgod_fc_dir\" in *[[:upper:]]*) adgod_fc_dl=$(printf \"%s.\" \"$adgod_fc_dir\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_fc_dl=${adgod_fc_dl%.};; *) adgod_fc_dl=$adgod_fc_dir;; esac; fi; "
          + "ADGOD_WDIR=$adgod_fdir; ADGOD_WDIR_REAL=$adgod_fc_dir; ADGOD_WDIR_REAL_LC=$adgod_fc_dl; fi; "
          + "if [ -n \"$adgod_fc_dir\" ]; then adgod_fc=\"$adgod_fc_dir/${f##*/}\"; if [ -n \"$adgod_fc_dl\" ] && [ -n \"${adgod_fbn:-}\" ]; then adgod_fcl=\"$adgod_fc_dl/$adgod_fbn\"; fi; else "
          + "adgod_fc=$(readlink -f \"$f\" 2>/dev/null && printf \".\"); "
          + "if [ -n \"$adgod_fc\" ]; then adgod_fc=${adgod_fc%.}; adgod_fc=${adgod_fc%?}; else adgod_fc=$f; fi; fi; "
          + "else adgod_fc=$(readlink -f \"$f\" 2>/dev/null && printf \".\"); "
          + "if [ -n \"$adgod_fc\" ]; then adgod_fc=${adgod_fc%.}; adgod_fc=${adgod_fc%?}; else adgod_fc=$f; fi; fi; "
          + "if [ \"$adgod_fc\" = \"$f\" ]; then adgod_fc=$adgod_fp; elif [ -n \"$adgod_fcl\" ]; then adgod_fc=$adgod_fcl; else case \"$adgod_fc\" in *[[:upper:]]*) adgod_fc=$(printf \"%s.\" \"$adgod_fc\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_fc=${adgod_fc%.};; esac; fi; "
          + "adgod_ws=0; "
          + "if [ -z \"${adgod_wmode:-}\" ]; then adgod_wvar=''; "
          + "if [ -n \"$ADGOD_WHITE_NORM\" ] && [ -r \"$ADGOD_WHITE_NORM\" ]; then adgod_wmode=norm; adgod_wvar=$(cat \"$ADGOD_WHITE_NORM\" 2>/dev/null); else adgod_wmode=legacy; fi; fi; "
          + "if [ \"$adgod_wmode\" = norm ]; then "
          + "adgod_ws_f=$-; adgod_ws_ifs=$IFS; IFS=$ADGOD_LF; set -f; "
          + "case \"$adgod_wvar\" in /|\"/$ADGOD_LF\"*|*\"$ADGOD_LF/$ADGOD_LF\"*|*\"$ADGOD_LF/\") adgod_ws=1;; esac; "
          + "if [ \"$adgod_ws\" = 0 ]; then for adgod_protected in $adgod_wvar; do "
          + "case \"$adgod_fp\" in \"$adgod_protected\"|\"$adgod_protected\"/*) adgod_ws=1; break;; esac; "
          + "done; fi; "
          + "if [ \"$adgod_ws\" = 0 ] && [ \"$adgod_fc\" != \"$adgod_fp\" ]; then "
          + "for adgod_protected in $adgod_wvar; do "
          + "case \"$adgod_fc\" in \"$adgod_protected\"|\"$adgod_protected\"/*) adgod_ws=1; break;; esac; "
          + "done; fi; "
          + "IFS=$adgod_ws_ifs; case \"$adgod_ws_f\" in *f*) ;; *) set +f;; esac; "
          + "else "
          + "while IFS= read -r adgod_w; do [ -n \"$adgod_w\" ] || continue; "
          + "adgod_wc=$(readlink -f \"$adgod_w\" 2>/dev/null && printf \".\"); "
          + "if [ -n \"$adgod_wc\" ]; then adgod_wc=${adgod_wc%.}; adgod_wc=${adgod_wc%?}; else adgod_wc=$adgod_w; fi; "
          + "case \"$adgod_w\" in *[[:upper:]]*) adgod_w=$(printf \"%s.\" \"$adgod_w\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_w=${adgod_w%.};; esac; "
          + "case \"$adgod_wc\" in *[[:upper:]]*) adgod_wc=$(printf \"%s.\" \"$adgod_wc\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_wc=${adgod_wc%.};; esac; "
          + "for adgod_check in \"$adgod_fp\" \"$adgod_fc\"; do for adgod_protected in \"$adgod_w\" \"$adgod_wc\"; do "
          + "case \"$adgod_protected\" in /) adgod_ws=1;; *) case \"$adgod_check\" in \"$adgod_protected\"|\"$adgod_protected\"/*) adgod_ws=1;; esac;; esac; "
          + "done; done; [ \"$adgod_ws\" = 1 ] && break; done < \"$ADGOD_WHITE_LIST\"; fi; "
          + "[ \"$adgod_ws\" = 1 ] && continue; fi; ";

    /** 空目录清理统一保护：回收站、Syncthing 标记目录、Android 17 媒体回收站（含子树）。 */
    private static final String RMDIR_SKIP_CASE =
            "case \"$d\" in */.adgod-trash|*/.adgod-trash/*|*/.stfolder|*/.stfolder/*"
          + "|*/.trash-storage|*/.trash-storage/*) continue;; esac; ";

    /** 统一跳过：数据库/偏好设置/相册媒体（.thumbnails 例外放行）。 */
    private static final String SKIP_CASE_CORE =
            "case \"$f\" in */.nomedia|.nomedia) continue;; esac; "
          + "case \"$f\" in *.db|*.db-wal|*.db-shm|*.db-journal|*.sqlite|*.sqlite3|*.sqlite-wal|*.sqlite-shm) continue;; esac; "
          + "case \"$f\" in */databases/*|*/shared_prefs/*) continue;; esac; "
          + "case \"$f\" in */DCIM/.thumbnails/*|*/Pictures/.thumbnails/*) ;; "
          + "/storage/emulated/0/DCIM/*|/storage/emulated/0/Pictures/*|/storage/emulated/0/Movies/*|/storage/emulated/0/Music/*) continue;; esac; "
          + "case \"$f\" in */.adgod-trash|*/.adgod-trash/*) continue;; esac; ";

    private static final String SKIP_CASE = SKIP_CASE_CORE + WHITE_SKIP_CASE;

    /**
     * 白名单保护只对 trash1（规则垃圾清理）生效：只有它会在运行时把 ADGOD_WHITE_LIST
     * 指向配置好的白名单文件；其他任务的 prelude 恒设 ADGOD_WHITE_LIST=''，
     * 带入 WHITE_SKIP_CASE（约 4.5KB，每个 worker 一段）只会被解析而不执行。
     */
    private static String skipCase(boolean white) { return white ? SKIP_CASE : SKIP_CASE_CORE; }

    private static String whiteSkip(boolean white) { return white ? WHITE_SKIP_CASE : ""; }

    /**
     * skipCase 的函数形式（第 286 轮）：同一 worker 的批处理分支与回退分支原本各内嵌一份
     * 完整的跳过/白名单逻辑（白名单开启时约 4.5KB×2），改为在 worker 顶部定义一次函数，
     * 两处循环只调用（return 0 表示跳过，对应原 continue 语义）。
     */
    private static String skipCaseFn(boolean white) {
        return "adgod_skipf() { " + skipCaseAsFn(skipCase(white)) + "return 1; }; ";
    }

    /** 把内联跳过逻辑改成函数体：外层文件循环的 continue 改为 return 0；
     *  WHITE_SKIP_CASE 内部 while read 白名单行的 continue 保持原样（不属于跳过文件）。 */
    private static String skipCaseAsFn(String skip) {
        return skip.replace("continue", "return 0")
            .replace("[ -n \"$adgod_w\" ] || return 0;", "[ -n \"$adgod_w\" ] || continue;");
    }

    private static String skipCall() { return "adgod_skipf && continue; "; }

    /**
     * 第 287 轮：单项 trash1 脚本把白名单跳过函数写入 $T/wl.lib，所有 worker 只 source 一次
     * （wlLib=true）；批量共享前奏与其余白名单为空的任务仍内嵌单份 skipCaseFn。
     */
    private static String skipWorkerPrelude(boolean white, boolean wlLib) {
        return wlLib ? ". \"$ADGOD_WL_LIB\" 2>/dev/null || exit 1; " : skipCaseFn(white);
    }

    /** 非回收站白名单脚本的 EXIT 清理：删除白名单函数库临时文件（回收站脚本由 adgod_cleanup_work 清理）。 */
    private static final String WL_LIB_TRAP_SH =
            "trap 'if [ -n \"${ADGOD_WL_LIB:-}\" ]; then rm -f \"$ADGOD_WL_LIB\" 2>/dev/null; fi' EXIT; ";

    /**
     * 第 287/288 轮：白名单脚本（单项/批量 trash1）在前奏把跳过守卫写入私有临时文件并导出
     * ADGOD_WL_LIB，各 worker 只 source 一次；回收站脚本由 adgod_cleanup_work 清理，
     * 其余脚本用 EXIT trap 清理。
     */
    private static String whiteLibPrelude() {
        return "adgod_wl_src=" + q(skipCaseFn(true)) + "; "
            + "ADGOD_WL_LIB=/data/local/tmp/.adgod-wl.$$; "
            + "rm -f \"$ADGOD_WL_LIB\" 2>/dev/null; "
            + "if ! { printf '%s\\n' \"$adgod_wl_src\" > \"$ADGOD_WL_LIB\"; } 2>/dev/null; then "
            + "ADGOD_WL_LIB=/tmp/.adgod-wl.$$; rm -f \"$ADGOD_WL_LIB\" 2>/dev/null; "
            + "printf '%s\\n' \"$adgod_wl_src\" > \"$ADGOD_WL_LIB\" 2>/dev/null; fi; "
            + "unset adgod_wl_src; export ADGOD_WL_LIB; "
            + "[ -r \"$ADGOD_WL_LIB\" ] || { echo '白名单函数库写入失败' >&2; exit 1; }; ";
    }

    /** rmdir_list worker 的跳过/白名单函数（与 skipCaseFn 同理，避免 execute 两分支各一份）。 */
    private static String rmdirSkipFn(boolean white) {
        return "adgod_skipdir() { " + skipCaseAsFn(RMDIR_SKIP_CASE + whiteSkip(white)) + "return 1; }; ";
    }

    private static String rmdirSkipCall() { return "adgod_skipdir && continue; "; }

    /**
     * 第 311 轮：规则垃圾空目录删除 worker —— 与第 309 轮 emptydir 同构，一轮只做一次
     * `xargs -0 -n 256 rmdir --` 批处理；第 387 轮同 emptydir 改为第一趟过滤后直接管道
     * `xargs -r -0 -n 256 rmdir --`，不再创建/写入/回读 `.eb.$$` 临时清单；第二趟按「已不存在」
     * 累计本轮删除数并把父目录写入下一轮候选表 $ADGOD_EB_NEXT；逐级上爬改由外层轮次完成。
     * 保护判定 adgod_tok：必须严格位于某个清理根之下（用 "$1/" 配合 ROOT/?* 一次排除根自身与根外路径），
     * 且不命中 RMDIR_SKIP_CASE（adgod_skipdir）/白名单与核心跳过规则（adgod_skipf）。
     */
    private static String trashDirClimbWorker(List<String> roots, boolean wlLib) {
        StringBuilder rootUnder = new StringBuilder();
        for (int i = 0; i < roots.size(); i++) {
            if (i > 0) rootUnder.append('|');
            rootUnder.append(q(roots.get(i))).append("/?*");
        }
        // 嵌套根（自身落在另一个根之下）本身不得被删除：只列这几项做精确匹配，
        // 默认配置无嵌套根时该段为空，不增加脚本体积。
        StringBuilder nested = new StringBuilder();
        for (int i = 0; i < roots.size(); i++) {
            String r = roots.get(i);
            for (int j = 0; j < roots.size(); j++) {
                String o = roots.get(j);
                if (!r.equals(o) && r.startsWith(o + "/")) {
                    if (nested.length() > 0) nested.append('|');
                    nested.append(q(r));
                    break;
                }
            }
        }
        String nestedCase = nested.length() == 0 ? ""
            : "case \"$1\" in " + nested + ") return 1;; esac; ";
        // 第 310 轮：wlLib 模式下 RMDIR_SKIP_CASE 转成 adgod_skipdir 函数，与白名单库的
        // adgod_skipf 取并集；非 wlLib（当前不可达，保留兼容）内嵌 WHITE_SKIP_CASE。
        String skipDefs = wlLib
            ? ". \"$ADGOD_WL_LIB\" 2>/dev/null || exit 1; adgod_skipdir() { " + skipCaseAsFn(RMDIR_SKIP_CASE) + "return 1; }; "
            : "adgod_skipdir() { " + skipCaseAsFn(RMDIR_SKIP_CASE + WHITE_SKIP_CASE) + "return 1; }; ";
        String skipCall = wlLib ? "adgod_skipdir || adgod_skipf" : "adgod_skipdir";
        return skipDefs
            + "adgod_tok() { " + nestedCase + "case \"$1/\" in " + rootUnder + ") ;; *) return 1;; esac; "
            + "d=$1; f=$1; " + skipCall + " || return 0; return 1; }; "
            + "adgod_tdn=0; "
            // 第 408 轮：候选管道上游忽略 SIGPIPE，xargs 早退时继续完成第一趟过滤与后续统计。
            + "{ trap '' PIPE; for adgod_td in \"$@\"; do adgod_tok \"$adgod_td\" || continue; [ -d \"$adgod_td\" ] || continue; "
            + "printf '%s\\000' \"$adgod_td\" || :; done; } | xargs -r -0 -n 256 rmdir -- 2>/dev/null; "
            + "for adgod_td in \"$@\"; do adgod_tok \"$adgod_td\" || continue; [ ! -e \"$adgod_td\" ] || continue; "
            + "adgod_tdn=$((adgod_tdn+1)); adgod_tp=${adgod_td%/*}; adgod_tok \"$adgod_tp\" || continue; "
            + "printf '%s\\000' \"$adgod_tp\" >> \"${ADGOD_EB_NEXT:-/dev/null}\" 2>/dev/null; done; "
            + "if [ \"$adgod_tdn\" -gt 0 ]; then printf \"%s\\n\" \"$adgod_tdn\"; fi";
    }

    private static String head(String label) {
        return "echo \"== ${ADGOD_TAG}" + label + " ==\"; n=0; b=0; ";
    }

    /** 第 367 轮：只需要临时目录与 $T/stop 的任务共用的最小初始化（不预建未使用 L/R 空文件）。 */
    private static String tmpDirInit() {
        return "T=/data/local/tmp/.adgod.$$; mkdir -p \"$T\" 2>/dev/null || T=/tmp/.adgod.$$; ";
    }

    private static String tmpInit() {
        return tmpDirInit() + "L=\"$T/lst\"; R=\"$T/res\"; L2=\"$T/lst2\"; : > \"$L\"; : > \"$R\"; ";
    }

    private static String tailFiles() {
        return "adgod_sumv \"$R\"; n=$ADGOD_SUM_N; b=$ADGOD_SUM_B; rm -rf \"$T\"; "
             + "echo \"清理 $n 个文件, $b 字节\"; echo \"STAT=$n|$b\"";
    }

    /** 扫描/清理的时间预算：环境变量可覆盖（便于超时场景回归）。 */
    private static String deadlineInit(int budgetSec) {
        return "ADGOD_DEADLINE=${ADGOD_DEADLINE:-$(( $(date +%s) + " + budgetSec + " ))}; export ADGOD_DEADLINE; adgod_expired=0; ";
    }

    /** 第 319 轮：把起始时间存下，供首轮预算检查复用，省一次 date 外进程。 */
    private static String deadlineInitWithClock(int budgetSec) {
        return "adgod_deadline_now=$(date +%s); ADGOD_DEADLINE=${ADGOD_DEADLINE:-$((adgod_deadline_now+" + budgetSec + "))}; export ADGOD_DEADLINE; adgod_expired=0; ";
    }

    /**
     * 第 302 轮：时间预算耗尽提示单一源。条件由调用方给（`$T/stop` 存在 / `adgod_expired` = 1 /
     * 批退出码 124），文案只维护这一处，避免 20 多处拷贝漂移。
     */
    private static String budgetNoticeSh(String cond) {
        return "if " + cond + "; then echo '已达单次时间预算，已返回部分结果，剩余项目下次继续'; fi; ";
    }

    /** 已按进度分次累加 n/b 的收尾，不再重复求和整个 R。 */
    private static String tailFilesAccum() {
        return "adgod_progress_flush; rm -rf \"$T\"; echo \"清理 $n 个文件, $b 字节\"; echo \"STAT=$n|$b\"";
    }

    /** 路径是否落在 Android/data 的专用 cache / files/cache 子树内。 */
    private static boolean isAndroidDataCacheRoot(String p) {
        String prefix = SD + "/Android/data/";
        if (!p.startsWith(prefix)) return false;
        String rel = p.substring(prefix.length());
        int slash = rel.indexOf('/');
        if (slash <= 0) return false;
        String rest = rel.substring(slash + 1);
        return "cache".equals(rest) || rest.startsWith("cache/")
                || "files/cache".equals(rest) || rest.startsWith("files/cache/");
    }

    private static int firstWildcard(String s) {
        int star = s.indexOf('*'), question = s.indexOf('?');
        if (star < 0) return question;
        if (question < 0) return star;
        return Math.min(star, question);
    }

    /** 仅当黑名单/内置根可能重叠时插入去重步骤，无重叠配置不增加排序开销。 */
    private static boolean trashNeedsDedupe(List<String> junk) {
        for (int i = 0; i < junk.size(); i++) {
            String a = junk.get(i);
            boolean ag = a.indexOf('*') >= 0 || a.indexOf('?') >= 0;
            if (!ag && isAndroidDataCacheRoot(a)) return true;
            String aprefix = ag ? a.substring(0, firstWildcard(a)) : "";
            for (int j = i + 1; j < junk.size(); j++) {
                String b = junk.get(j);
                boolean bg = b.indexOf('*') >= 0 || b.indexOf('?') >= 0;
                if (ag && bg) return true;
                if (ag && b.startsWith(aprefix)) return true;
                if (bg && a.startsWith(b.substring(0, firstWildcard(b)))) return true;
                if (!ag && (a.startsWith(b + "/") || b.startsWith(a + "/"))) return true;
            }
        }
        return false;
    }

    // ------------------------------------------------------------- 1) trash1

    private static String trashScript(Context c, java.util.Map<String, String> cfgCache, boolean est, boolean wlLib) {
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
        for (String entry : readList(cfg(c, "whitelist.md", cfgCache))) {
            String normalized = normalizeWhitePath(entry);
            if (normalized != null && !white.contains(normalized)) white.add(normalized);
        }
        // 白名单优先：内置项与黑名单项一视同仁（宁可少删，不越界）。
        // 脚本生成阶段把白名单统一转小写/前缀一次，避免每个候选重复 lowercase 与拼接。
        String[] whiteLower = new String[white.size()];
        String[] whitePrefix = new String[white.size()];
        for (int i = 0; i < white.size(); i++) {
            String wl = white.get(i).toLowerCase(java.util.Locale.US);
            whiteLower[i] = wl;
            whitePrefix[i] = wl.endsWith("/") ? wl : wl + "/";
        }
        for (int i = junk.size() - 1; i >= 0; i--) {
            String d = junk.get(i);
            if (isWhitePrepared(whiteLower, whitePrefix, d) && !d.startsWith("/data/local/tmp/")) junk.remove(i);
        }
        List<String> extra = readList(cfg(c, "blacklist.md", cfgCache));
        for (String e : extra) {
            if (!safeJunkPath(e)) continue;
            if (e.indexOf('*') >= 0 || e.indexOf('?') >= 0) {
                if (!safeGlobPath(e)) continue;
            }
            if (isWhitePrepared(whiteLower, whitePrefix, e)) continue;
            if (!junk.contains(e)) junk.add(e);
        }
        boolean needsDedupe = trashNeedsDedupe(junk);

        StringBuilder sb = new StringBuilder();
        // 第 426 轮：文件阶段两次 find 合组直通 rm_list -（stdin 模式），需要去重时管道经
        // LC_ALL=C sort -z -u 流式去重，不再落盘 L；空目录阶段仍用 L2。
        sb.append(head("规则垃圾清理")).append(tmpDirInit()).append("R=\"$T/res\"; L2=\"$T/lst2\"; : > \"$R\"; ").append(deadlineInit(70)).append("d2=0; ");
        if (white.isEmpty()) {
            sb.append("ADGOD_WHITE_LIST=''; ADGOD_WHITE_NORM=''; export ADGOD_WHITE_LIST ADGOD_WHITE_NORM; ");
        } else {
            StringBuilder whiteLines = new StringBuilder();
            for (String w : white) {
                if (w.startsWith("/") && w.indexOf('\0') < 0) {
                    whiteLines.append(' ').append(q(w));
                }
            }
            if (whiteLines.length() > 0) {
                sb.append("printf '%s\\n'").append(whiteLines).append(" > \"$T/white\"; ");
            } else {
                sb.append(": > \"$T/white\"; ");
            }
            sb.append(": > \"$T/white.lc\"; exec 6>> \"$T/white.lc\"; while IFS= read -r adgod_w; do [ -n \"$adgod_w\" ] || continue; ");
            sb.append("if [ \"$adgod_w\" = / ]; then adgod_wl=/; adgod_wc=/; else ");
            sb.append("case \"$adgod_w\" in /*/*) adgod_wdir=${adgod_w%/*}; adgod_wbn=${adgod_w##*/};; *) adgod_wdir=/; adgod_wbn=${adgod_w#/};; esac; ");
            sb.append("if [ \"$adgod_wdir\" = \"${ADGOD_WL_DIR:-}\" ]; then adgod_wdl=${ADGOD_WL_DIRLC:-}; else case \"$adgod_wdir\" in *[[:upper:]]*) adgod_wdl=$(printf \"%s.\" \"$adgod_wdir\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_wdl=${adgod_wdl%.};; *) adgod_wdl=$adgod_wdir;; esac; ADGOD_WL_DIR=$adgod_wdir; ADGOD_WL_DIRLC=$adgod_wdl; fi; ");
            sb.append("case \"$adgod_wbn\" in *[[:upper:]]*) adgod_wbl=$(printf \"%s.\" \"$adgod_wbn\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_wbl=${adgod_wbl%.};; *) adgod_wbl=$adgod_wbn;; esac; ");
            sb.append("if [ \"$adgod_wdir\" = / ]; then adgod_wl=\"/$adgod_wbl\"; else adgod_wl=\"$adgod_wdl/$adgod_wbl\"; fi; ");
            sb.append("if [ -L \"$adgod_w\" ]; then adgod_wc=$(readlink -f \"$adgod_w\" 2>/dev/null && printf \".\"); if [ -n \"$adgod_wc\" ]; then adgod_wc=${adgod_wc%.}; adgod_wc=${adgod_wc%?}; else adgod_wc=$adgod_w; fi; case \"$adgod_wc\" in *[[:upper:]]*) adgod_wc=$(printf \"%s.\" \"$adgod_wc\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_wc=${adgod_wc%.};; esac; ");
            sb.append("else if [ \"$adgod_wdir\" = \"${ADGOD_WR_DIR:-}\" ]; then adgod_wrl=${ADGOD_WR_DIRLC:-}; else adgod_wdr=$(readlink -f \"$adgod_wdir\" 2>/dev/null && printf \".\"); if [ -n \"$adgod_wdr\" ]; then adgod_wdr=${adgod_wdr%.}; adgod_wdr=${adgod_wdr%?}; else adgod_wdr=''; fi; case \"$adgod_wdr\" in *[[:upper:]]*) adgod_wrl=$(printf \"%s.\" \"$adgod_wdr\" | tr \"[:upper:]\" \"[:lower:]\"); adgod_wrl=${adgod_wrl%.};; *) adgod_wrl=$adgod_wdr;; esac; ADGOD_WR_DIR=$adgod_wdir; ADGOD_WR_DIRLC=$adgod_wrl; fi; if [ -n \"$adgod_wrl\" ]; then if [ \"$adgod_wrl\" = / ]; then adgod_wc=\"/$adgod_wbl\"; else adgod_wc=\"$adgod_wrl/$adgod_wbl\"; fi; else adgod_wc=$adgod_wl; fi; fi; fi; ");
            sb.append("printf \"%s\\n\" \"$adgod_wl\" >&6; ");
            sb.append("[ \"$adgod_wc\" = \"$adgod_wl\" ] || printf \"%s\\n\" \"$adgod_wc\" >&6; done < \"$T/white\"; exec 6>&-; ");
            sb.append("ADGOD_WHITE_LIST=\"$T/white\"; ADGOD_WHITE_NORM=\"$T/white.lc\"; export ADGOD_WHITE_LIST ADGOD_WHITE_NORM; ");
        }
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
        sb.append("{ adgod_timeout 20 find ").append(findArgs).append("-type f -print0 2>/dev/null; ");
        // Android/data 下所有外部 cache（规则垃圾的核心项之一）：两次循环 find 合并为
        // 一次 find 的两个 glob 路径。-mindepth 1 排除名为 cache 的普通文件根，
        // 等价于旧 [ -d ] 过滤（目录根子项深度 ≥1 不受影响）。
        sb.append("adgod_timeout 20 find ").append(q(SD + "/Android/data")).append("/*/cache ")
          .append(q(SD + "/Android/data")).append("/*/files/cache ")
          .append("-mindepth 1 -type f -print0 2>/dev/null; } | ");
        if (needsDedupe) {
            sb.append("LC_ALL=C sort -z -u | ");
        }
        sb.append("adgod_rm_list - \"$R\"; ");

        // 清理垃圾目录里的空子目录（保留根目录本身）：全部根一次 find + 一次 rmdir_list。
        // 文件根起点深度 0 被 -mindepth 1 排除，等价于旧 [ -d ] 过滤；glob 根不参与
        //（与旧行为一致）。重叠根产生的重复条目在实际删除时被 rmdir 失败天然去重，
        // 预估口径与旧逐根遍历相同（同样逐条计数）。
        if (!roots.isEmpty()) {
            sb.append("adgod_timeout 20 find ");
            for (String d : roots) sb.append(q(d)).append(" ");
            sb.append("-depth -mindepth 1 -type d -empty -print0 > \"$L2\" 2>/dev/null; ");
            if (needsDedupe) {
                sb.append("if [ -s \"$L2\" ]; then LC_ALL=C sort -z -u \"$L2\" > \"$T/lst2.u\" 2>/dev/null ")
                  .append("&& mv -f \"$T/lst2.u\" \"$L2\" || rm -f \"$T/lst2.u\"; fi; ");
            }
            sb.append("c=0; if [ -s \"$L2\" ]; then ");
            if (est) {
                sb.append("adgod_rmdir_list \"$L2\"; c=$ADGOD_LIST_COUNT; ");
            } else {
                // 第 311 轮：每轮一次批处理 rmdir，父目录作为下一轮候选（sort -zu 去重保持 NUL 记录）。
                // 第 359 轮：xargs 输出的批次计数用命令替换直接累加，去掉 $T/cnt.$$ 中转文件。
                sb.append("adgod_tr=0; adgod_tc=0; ADGOD_EB_NEXT=\"$T/e.next\"; export ADGOD_EB_NEXT; ")
                  .append("while [ -s \"$L2\" ] && [ \"$adgod_tr\" -lt 64 ]; do adgod_tr=$((adgod_tr+1)); : > \"$T/e.next\"; ")
                  .append("adgod_tout=$(ADGOD_RM_TMP=\"$T\" xargs -0 -n 256 sh -c ").append(q(trashDirClimbWorker(roots, wlLib)))
                  .append(" sh < \"$L2\" 2>/dev/null); ")
                  .append("for adgod_tx in $adgod_tout; do case \"$adgod_tx\" in ''|*[!0-9]*) continue;; esac; adgod_tc=$((adgod_tc+adgod_tx)); done; ")
                  .append("if [ -s \"$T/e.next\" ]; then LC_ALL=C sort -zu \"$T/e.next\" > \"$L2.n\" 2>/dev/null && mv -f \"$L2.n\" \"$L2\" || break; else break; fi; done; ")
                  .append("c=$adgod_tc; ");
            }
            sb.append("fi; ");
            sb.append("d2=$((d2+c)); ");
        }
        sb.append("adgod_sumv \"$R\"; n=$ADGOD_SUM_N; b=$ADGOD_SUM_B; n=$((n+d2)); ")
          .append(budgetNoticeSh("[ -e \"$T/stop\" ]") + "rm -rf \"$T\"; ");
        sb.append("echo \"清理 $n 项, $b 字节\"; echo \"STAT=$n|$b\"");
        return sb.toString();
    }

    // ------------------------------------------------------------- 2) scan

    private static final String SCAN_EXPR =
            "\\( -name '*.tmp' -o -name '*.temp' -o -name '*.swp' -o -name '*.swo' "
          + "-o -name '*.log' -o -name '*~' -o -name '.DS_Store' -o -name '*.part' "
          + "-o -name '*.crdownload' -o \\( -size -4096c -mtime +1 \\) \\) ! -path '*/.adgod.*' ";

    /**
     * 只枚举 Android/data 一级应用目录下的 cache / code_cache / files/cache，每 64 个根一批有界 find，
     * 避免全盘遍历 Android/data；可注入 afterFind 做增量处理，设置了 ADGOD_DEADLINE 时在线检查预算。
     */
    /**
     * Android/data 一级应用目录下的 cache/code_cache/files/cache 按 64 个一批 find。
     * 第 297 轮：预算检查从“每个缓存目录一次 `date +%s`”改为“每批 find 前一次”
     * （两次 find 之间只有 shell 内建操作，耗时在微秒级），外部 date 进程从每目录降到每批
     * （至多 1/32）；两批之间若超时，剩余目录只会停在未扫描状态，输出与旧实现一致。
     */
    private static String androidDataCacheBatches(String findTail, String redirect, String afterFind) {
        return androidDataCacheBatches(findTail, redirect, afterFind, (String) null);
    }

    /** 第 336 轮：可先把一个同谓词静态根（如 logfiles 的 Download）加入同一批位置参数，合并为一次 find。 */
    private static String androidDataCacheBatches(String findTail, String redirect, String afterFind, String preRoot) {
        return androidDataCacheBatches(findTail, redirect, afterFind,
                preRoot == null ? null : new String[]{preRoot});
    }

    /** 第 338 轮：可先加入多个同谓词静态根（如 empty 的公共目录）到同一批位置参数，合并为一次 find。 */
    private static String androidDataCacheBatches(String findTail, String redirect, String afterFind, String[] preRoots) {
        return androidDataCacheBatches(findTail, redirect, afterFind, preRoots, false);
    }

    /**
     * 第 339 轮：可复用 deadlineInitWithClock 留下的 adgod_deadline_now 作为首轮预算时间，
     * 首轮 check 不再 fork date；一旦真正跑过一批 find 再刷新为 date +%s，后续检查语义不变。
     */
    private static String androidDataCacheBatches(String findTail, String redirect, String afterFind, String[] preRoots, boolean reuseInitialClock) {
        return androidDataCacheBatches(findTail, redirect, afterFind, preRoots, reuseInitialClock, false);
    }

    /** 第 361 轮：同一脚本内第二次批量 find 可复用已存的 adgod_an（上次刷新后的时钟），不再重置为起始时间或 fork date。 */
    private static String androidDataCacheBatches(String findTail, String redirect, String afterFind, String[] preRoots, boolean reuseInitialClock, boolean reuseExistingClock) {
        StringBuilder pre = new StringBuilder();
        if (preRoots != null && preRoots.length == 1) {
            pre.append("[ -d ").append(q(preRoots[0])).append(" ] && set -- \"$@\" ").append(q(preRoots[0])).append("; ");
        } else if (preRoots != null && preRoots.length > 1) {
            pre.append("for adgod_pr in ");
            for (String r : preRoots) pre.append(q(r)).append(' ');
            pre.append("; do [ -d \"$adgod_pr\" ] && set -- \"$@\" \"$adgod_pr\"; done; ");
        }
        String clockInit = !reuseInitialClock || reuseExistingClock ? "" : "adgod_an=$adgod_deadline_now; ";
        String nowExpr = reuseInitialClock ? "\"$adgod_an\"" : "\"$(date +%s)\"";
        String afterRun = reuseInitialClock ? "adgod_an=$(date +%s); " : "";
        String expiredSh = "if [ " + nowExpr + " -ge \"$ADGOD_DEADLINE\" ]; then adgod_expired=1; adgod_as=1; break; fi; ";
        return "set --; " + pre + clockInit + "adgod_as=0; for adgod_ad in " + q(SD + "/Android/data") + "/*; do "
            + "[ -d \"$adgod_ad\" ] && [ ! -L \"$adgod_ad\" ] || continue; "
            + "for adgod_ac in \"$adgod_ad/cache\" \"$adgod_ad/code_cache\" \"$adgod_ad/files/cache\"; do "
            + "[ -d \"$adgod_ac\" ] && [ ! -L \"$adgod_ac\" ] || continue; "
            + "set -- \"$@\" \"$adgod_ac\"; "
            + "if [ \"$#\" -ge 64 ]; then " + expiredSh + "adgod_timeout 10 find \"$@\" " + findTail + " " + redirect + "; " + afterFind + afterRun + "set --; fi; "
            + "done; [ \"$adgod_as\" = 1 ] && break; done; "
            + "if [ \"$adgod_as\" != 1 ] && [ \"$#\" -gt 0 ]; then "
            + "if [ " + nowExpr + " -ge \"$ADGOD_DEADLINE\" ]; then adgod_expired=1; else adgod_timeout 10 find \"$@\" " + findTail + " " + redirect + "; " + afterFind + "fi; fi; ";
    }

    private static String scanScript() {
        StringBuilder sb = new StringBuilder();
        // 第 333 轮：起始时间存入 adgod_deadline_now，首轮预算检查直接复用，省一次 date 外进程。
        // 第 339 轮：公共目录与 Android/data 缓存目录同谓词/同深度，合并进同一批位置参数一次 find
        // （2→1），首轮预算检查复用 adgod_deadline_now，跑过批后再刷新时间，仍保留 64 根有界分批。
        // 第 424 轮：每批 find 输出直通 rm_list -（stdin 模式），去掉 L 清单与 scan_flush 中转。
        sb.append(head("碎片文件清理")).append(tmpDirInit()).append("R=\"$T/res\"; : > \"$R\"; ").append(deadlineInitWithClock(70));
        // Android/data 不再全树遍历：只枚举一级应用目录下的 cache/code_cache/files/cache，
        // 每 64 个 cache 根一批 find 并立即处理/输出进度，避免全盘 find 卡死。
        sb.append(androidDataCacheBatches("-mindepth 1 -maxdepth 4 -type f " + SCAN_EXPR + "-print0",
                "2>/dev/null | adgod_rm_list - \"$R\"", "adgod_progress_flush; ", COMMON_SCAN_DIRS, true));
        sb.append(budgetNoticeSh("[ \"$adgod_expired\" = 1 ]"));
        sb.append(tailFilesAccum());
        return sb.toString();
    }

    // ------------------------------------------------------------- 3) empty

    private static String emptyScript() {
        StringBuilder sb = new StringBuilder();
        // 第 349 轮：文件阶段起始时钟存入 adgod_deadline_now，首轮/末轮预算检查复用
        // adgod_an，跑过一批 find 后再刷新；空目录阶段仍按原实时检查。
        // 第 425 轮：文件阶段每批 find 直通 rm_list -（stdin 模式），去掉 L 清单；
        // 空目录阶段仍用 L2，R 保存 rm_list 累加结果。
        sb.append(head("空文件清理")).append(tmpDirInit()).append("R=\"$T/res\"; L2=\"$T/lst2\"; : > \"$R\"; ").append(deadlineInitWithClock(70)).append("d2=0; ");
        // 文件阶段：公共目录合并为一次 find（缺失目录报 stderr 后继续其余路径），
        // -mindepth 1 排除同名普通文件根，等价于旧 [ -d ] 过滤。
        // 第 338 轮：公共目录与 Android/data 缓存目录同谓词/同深度，合并进同一批一次 find（2→1）。
        sb.append(androidDataCacheBatches("-mindepth 1 -maxdepth 4 -type f -empty ! -name '.nomedia' ! -path '*/.adgod.*' -print0",
                "2>/dev/null | adgod_rm_list - \"$R\"", "", COMMON_SCAN_DIRS, true));

        // 空目录阶段：公共目录合并为一次 find + 一次 rmdir_list（原为每目录各一次）。
        sb.append(": > \"$L2\"; adgod_timeout 10 find ");
        for (String d : COMMON_SCAN_DIRS) sb.append(q(d)).append(" ");
        sb.append("-depth -mindepth 1 -maxdepth 4 -type d -empty -print0 >> \"$L2\" 2>/dev/null; ");
        // 第 361 轮：空目录阶段的 Android/data 批次复用文件阶段存下/刷新后的 adgod_an，
        // 末批预算检查不再 fork date；批间刷新与 64 根有界分批保持原语义。
        sb.append(androidDataCacheBatches("-mindepth 1 -maxdepth 6 -depth -type d -empty -print0",
                ">> \"$L2\" 2>/dev/null", "", (String[]) null, true, true));
        sb.append("adgod_rmdir_list \"$L2\"; d2=$((d2+ADGOD_LIST_COUNT)); ");
        sb.append("adgod_sumv \"$R\"; n=$ADGOD_SUM_N; b=$ADGOD_SUM_B; ")
          .append(budgetNoticeSh("[ -e \"$T/stop\" ]") + "rm -rf \"$T\"; ");
        sb.append("echo \"删除空文件 $((n)) 个, 空目录 $d2 个\"; echo \"STAT=$((n+d2))|$b\"");
        return sb.toString();
    }

    // ------------------------------------------------------------- 4) logcat

    private static String logcatScript(boolean est) {
        StringBuilder sb = new StringBuilder();
        // 第 421 轮：单次 find 直通 rm_list -（stdin 模式），去掉 L 临时清单。
        sb.append(head("日志缓存清理")).append(tmpDirInit()).append("R=\"$T/res\"; : > \"$R\"; ").append(deadlineInit(70));
        String[] crash = {"/data/tombstones", "/data/anr", "/data/system/dropbox"};
        // 第 330 轮：/data/log 合并进崩溃根同一次 find（-path 过滤只保留 mtime+0）。
        // 第 372 轮：/data/local/tmp 并入同一次 find（路径谓词模拟 maxdepth 2），find 2→1。
        sb.append("adgod_timeout 15 find ");
        for (String d : crash) sb.append(q(d)).append(" ");
        sb.append(q("/data/log")).append(" ").append(q("/data/local/tmp"));
        sb.append(" ").append(LOG_FIND_TAIL).append(" 2>/dev/null | adgod_rm_list - \"$R\"; ");
        sb.append("bn=0; ");
        if (!est) {
            // 第 323 轮：正常设备用单次多 -b logcat 清空 7 个缓冲区（logcat/timeout 各 7→1），
            // 任一 buffer 不支持或失败时回退旧逐 buffer 循环，保持部分成功计数口径。
            sb.append("if adgod_timeout 10 logcat -b main -b system -b radio -b events -b kernel -b crash -b default -c >/dev/null 2>&1; then bn=7; else bn=0; for lb in main system radio events kernel crash default; do adgod_timeout 10 logcat -c -b \"$lb\" >/dev/null 2>&1 && bn=$((bn+1)); done; fi; ");
            sb.append("adgod_timeout 10 logcat -c >/dev/null 2>&1 && bn=$((bn+1)); ");
        }
        sb.append("adgod_sumv \"$R\"; n=$ADGOD_SUM_N; b=$ADGOD_SUM_B; n=$((n+bn)); ")
          .append(budgetNoticeSh("[ -e \"$T/stop\" ]") + "rm -rf \"$T\"; ");
        sb.append("echo \"清理日志文件 $((n-bn)) 个, 清空缓冲区 $bn 个, $b 字节\"; echo \"STAT=$n|$b\"");
        return sb.toString();
    }

    // ------------------------------------------------------------- 5) f2fs

    private static String fstrimScript(Context c, java.util.Map<String, String> cfgCache, boolean est) {
        if (est) return head("脏块整理") + "echo '预估：TRIM/GC 不产生可统计文件'; echo 'STAT=0|0'";
        String cfg = cfg(c, "config.md", cfgCache);
        int dirtyLimit = valInt(cfg, "脏段完成阈值", 100);
        StringBuilder sb = new StringBuilder();
        sb.append(head("脏块整理"));
        // 脏段低于阈值时跳过 GC，避免无意义的写放大；读不到 sysfs 则照常执行
        // 第 321 轮：固定文件读取改 shell 内建 read，去掉每次 cat 外进程。
        sb.append("dirty=''; for f in /sys/fs/f2fs/*/dirty_segments; do [ -r \"$f\" ] || continue; IFS= read -r dirty < \"$f\" 2>/dev/null || :; break; done; ");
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
        sb.append("echo 'STAT=0|0'; fi");
        return sb.toString();
    }

    // ------------------------------------------------------------- 6) app

    private static String appCacheScript() {
        StringBuilder sb = new StringBuilder();
        // 第 422 轮：两个 base 的 find 输出合组直通 rm_list -（stdin 模式），去掉 L 临时清单。
        sb.append(head("应用缓存清理")).append(tmpDirInit()).append("R=\"$T/res\"; : > \"$R\"; ").append(deadlineInit(150)).append(packageLinesSh());
        // 第 343 轮：pm 输出直接管道给 shell 行解析器流式写 PK，去掉 pkgs.raw 临时文件中转与二次读取。
        sb.append("PK=\"$T/pkgs\"; adgod_timeout 10 pm list packages -3 2>/dev/null | adgod_pkg_lines > \"$PK\"; ");
        sb.append(APP_DATA_BASES);
        sb.append("{ for base in $bases; do [ -e \"$T/stop\" ] && break; [ -d \"$base\" ] || continue; ");
        sb.append("if [ ! -s \"$PK\" ]; then ls -1 \"$base\" 2>/dev/null > \"$PK\"; fi; ");
        sb.append("adgod_dirs=''; ");
        sb.append("while IFS= read -r p; do [ -n \"$p\" ] || continue; ");
        sb.append("case \"$p\" in com.adgod.app) continue;; esac; ");
        // 包名只含 [A-Za-z0-9_.]，不含 IFS 字符；非此字符集的行跳过，保证下面
        // find $adgod_dirs 无引号展开按词切分安全（有意为之：数百包各 2 次 find
        // 合并为每 base 一次 find；缺失路径只报 stderr 并继续其余路径）。
        sb.append("case \"$p\" in *[!A-Za-z0-9_.]*) continue;; esac; ");
        sb.append("adgod_dirs=\"$adgod_dirs $base/$p/cache $base/$p/code_cache\"; ");
        sb.append("done < \"$PK\"; ");
        // 第 374 轮：先过滤为实际存在的 cache/code_cache 目录；一个都没有时不再启动 find。
        sb.append("adgod_existing=''; for adgod_d in $adgod_dirs; do [ -d \"$adgod_d\" ] || continue; adgod_existing=\"$adgod_existing $adgod_d\"; done; adgod_dirs=$adgod_existing; ");
        sb.append("[ -n \"$adgod_dirs\" ] && adgod_timeout 45 find $adgod_dirs -mindepth 1 -type f -print0 2>/dev/null; ");
        // 两个 base 的候选合组直通 rm_list：回收站模式只需一次索引锁/时间戳与较少 xargs worker，
        // 删除计数口径不变，且不再落盘 L 清单。
        sb.append("done; } | adgod_rm_list - \"$R\"; ");
        sb.append(budgetNoticeSh("[ -e \"$T/stop\" ]"));
        sb.append(tailFiles());
        return sb.toString();
    }

    // ------------------------------------------------------------- 7) system

    private static String systemCacheScript() {
        StringBuilder sb = new StringBuilder();
        // 第 421 轮：单次 find 直通 rm_list -（stdin 模式），去掉 L 临时清单。
        sb.append(head("系统缓存清理")).append(tmpDirInit()).append("R=\"$T/res\"; : > \"$R\"; ").append(deadlineInit(150));
        String[] dirs = {"/cache", "/data/cache", "/data/system/dropbox", "/data/tombstones", "/data/anr"};
        // 第 330 轮：/data/log 合并进基础目录同一次 find（-path 过滤只保留 mtime+0）。
        // 第 372 轮：/data/local/tmp 并入同一次 find（路径谓词模拟 maxdepth 2），find 2→1。
        sb.append("adgod_timeout 20 find ");
        for (String d : dirs) sb.append(q(d)).append(" ");
        sb.append(q("/data/log")).append(" ").append(q("/data/local/tmp"));
        sb.append(" ").append(LOG_FIND_TAIL).append(" 2>/dev/null | adgod_rm_list - \"$R\"; ");
        sb.append(budgetNoticeSh("[ -e \"$T/stop\" ]"));
        sb.append(tailFiles());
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
        // 第 422 轮：包缓存 find 与微信 MicroMsg 特殊 find 合组直通 rm_list -（stdin 模式），去掉 L 清单。
        sb.append(head(label + "缓存清理")).append(tmpDirInit()).append("R=\"$T/res\"; : > \"$R\"; ").append(deadlineInit(70));
        sb.append(APP_DATA_BASES);
        appendPackageCacheDirs(sb, pkgs, true);
        // 第 373 轮：先过滤为实际存在的缓存目录；一个都没有时不再启动 find。
        sb.append("adgod_existing=''; for adgod_d in $adgod_dirs; do [ -d \"$adgod_d\" ] || continue; adgod_existing=\"$adgod_existing $adgod_d\"; done; adgod_dirs=$adgod_existing; ");
        sb.append("{ [ -n \"$adgod_dirs\" ] && adgod_timeout 20 find $adgod_dirs -mindepth 1 -type f -print0 2>/dev/null; ");
        if (wxSpecial) {
            sb.append("[ -d ").append(q(SD + "/tencent/MicroMsg")).append(" ] && adgod_timeout 15 find ")
              .append(q(SD + "/tencent/MicroMsg"))
              .append(" -maxdepth 5 -type f \\( -path '*/cache/*' -o -path '*/emoji/*' -o -path '*/emojis/*' -o -path '*/temp/*' \\) -print0 2>/dev/null; ");
        }
        sb.append("} | adgod_rm_list - \"$R\"; ");
        sb.append("adgod_sumv \"$R\"; n=$ADGOD_SUM_N; b=$ADGOD_SUM_B; ")
          .append(budgetNoticeSh("[ -e \"$T/stop\" ]") + "rm -rf \"$T\"; ");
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
        // 第 423 轮：每根 find 输出直通 rm_list -（stdin 模式），去掉 L 临时清单与 scan_flush 中转。
        sb.append(head("短视频缓存清理")).append(tmpDirInit()).append("R=\"$T/res\"; : > \"$R\"; ").append(deadlineInitWithClock(70));
        sb.append(APP_DATA_BASES);
        appendPackageCacheDirs(sb, pkgs, false);
        // 分根增量扫描：每个缓存根单独 find（限深度+超时）并立即处理，边扫边删边出进度。
        // 第 319 轮：首个存在缓存根复用起始时间，后续根才重新取 date（每次运行少 1 个 date 外进程）。
        sb.append("adgod_vstop=0; adgod_vfirst=1; for adgod_vd in $adgod_dirs; do [ -d \"$adgod_vd\" ] || continue; ");
        sb.append("if [ \"$adgod_vfirst\" = 1 ]; then adgod_vfirst=0; else adgod_deadline_now=$(date +%s); fi; ");
        sb.append("if [ \"$adgod_deadline_now\" -ge \"$ADGOD_DEADLINE\" ]; then adgod_expired=1; adgod_vstop=1; break; fi; ");
        sb.append("adgod_timeout 10 find \"$adgod_vd\" -mindepth 1 -maxdepth 8 -type f -print0 2>/dev/null | adgod_rm_list - \"$R\"; ");
        sb.append("adgod_progress_flush; done; ");
        sb.append(budgetNoticeSh("[ \"$adgod_expired\" = 1 ]"));
        sb.append(tailFilesAccum());
        return sb.toString();
    }

    // ------------------------------------------------------------- 11) dex2

    private static String dex2Script(Context c, java.util.Map<String, String> cfgCache, boolean est) {
        String cfg = cfg(c, "dex2oat.md", cfgCache);
        String mode = val(cfg, "编译模式");
        if (!"speed".equals(mode) && !"speed-profile".equals(mode) && !"verify".equals(mode)
                && !"everything".equals(mode) && !"quicken".equals(mode)) mode = "speed-profile";
        String apps = val(cfg, "编译应用");
        if (apps.length() == 0) apps = "app";
        String pattern = null;
        boolean appsInvalid = false;
        if (!"app".equalsIgnoreCase(apps) && !"all".equalsIgnoreCase(apps)) {
            if (isDexPattern(apps)) pattern = apps;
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
        String pmListLoop = "while IFS= read -r p; do ";
        String selfSkip = "case \"$p\" in com.adgod.app) continue;; esac; ";
        if (est) {
            // 第 363 轮：预估版不建 $T/不写 pkgs 文件，pm 输出经 adgod_pkg_lines 直接管道给
            // 计数子壳；无 deadline 检查也不需要 tmpInit/deadlineInit/rm，date/mkdir/rm 全为 0。
            return head("Dex2oat 编译 (" + mode + ")") + packageLinesSh()
                + "if ! command -v cmd >/dev/null 2>&1; then echo 'cmd 不存在，跳过'; echo 'STAT=0|0'; else "
                + "c=$(adgod_timeout 10 pm list packages -3 2>/dev/null | adgod_pkg_lines | { c=0; "
                + "while IFS= read -r p; do " + selfSkip + patternCase + "c=$((c+1)); done; printf '%s\\n' \"$c\"; }); "
                + "echo \"预估可编译应用 $c 个\"; echo \"STAT=$c|0\"; fi";
        }
        StringBuilder sb = new StringBuilder();
        // 第 375 轮：dex2 只用 $T 与 $T/pkgs，不读写 L/R；改为最小临时初始化，不再预建两个空文件。
        sb.append(head("Dex2oat 编译 (" + mode + ")")).append(tmpDirInit()).append(deadlineInit(200)).append(packageLinesSh());
        sb.append("if ! command -v cmd >/dev/null 2>&1; then echo 'cmd 不存在，跳过'; echo 'STAT=0|0'; rm -rf \"$T\"; else ");
        sb.append("adgod_timeout 10 pm list packages -3 2>/dev/null | adgod_pkg_lines > \"$T/pkgs\"; n=0; ");
        sb.append(pmListLoop).append(selfSkip).append(patternCase);
        sb.append("if adgod_deadline_hit; then break; fi; ");
        sb.append("ok=0; ");
        if (accel) {
            sb.append("cmd package compile -m ").append(mode).append(force).append(" -j 4 \"$p\" >/dev/null 2>&1 && ok=1; ");
        }
        sb.append("[ \"$ok\" = 0 ] && cmd package compile -m ").append(mode).append(force).append(" \"$p\" >/dev/null 2>&1 && ok=1; ");
        sb.append("if [ \"$ok\" = 1 ]; then n=$((n+1)); echo \"  编译 $p\"; fi; ");
        sb.append("done < \"$T/pkgs\"; " + budgetNoticeSh("[ -e \"$T/stop\" ]") + "echo \"已编译应用 $n 个\"; echo \"STAT=$n|0\"; rm -rf \"$T\"; fi");
        return sb.toString();
    }

    // ------------------------------------------------------------- 12) sjk

    private static String dbScript(Context c, java.util.Map<String, String> cfgCache, boolean est) {
        boolean vacuum = "1".equals(val(cfg(c, "config.md", cfgCache), "SQLite额外优化"));
        String sql = vacuum
                ? "PRAGMA busy_timeout=2000; PRAGMA optimize; VACUUM;"
                : "PRAGMA busy_timeout=2000; PRAGMA optimize;";
        StringBuilder sb = new StringBuilder();
        sb.append(head("数据库优化"));
        // 第 364 轮：预估版不需要预算守卫/临时文件，find -print0 直接管道 NUL 计数。
        if (!est) sb.append(deadlineInit(200));
        sb.append("SQLITE=''; if command -v sqlite3 >/dev/null 2>&1; then SQLITE=sqlite3; else ");
        sb.append("for s in /system/xbin/sqlite3 /system/bin/sqlite3 /vendor/bin/sqlite3; do [ -x \"$s\" ] && { SQLITE=\"$s\"; break; }; done; fi; ");
        sb.append("if [ -z \"$SQLITE\" ]; then echo 'sqlite3 不存在，跳过'; echo 'STAT=0|0'; else ");
        sb.append(APP_DATA_BASES);
        // 第 315 轮：存在的 base 合并为一次 find + 一次 timeout（原每个 base 各一次 find/timeout）。
        sb.append("adgod_bases=''; for base in $bases; do [ -d \"$base\" ] && adgod_bases=\"$adgod_bases $base\"; done; ");
        if (est) {
            sb.append("total=0; if [ -n \"$adgod_bases\" ]; then total=$(adgod_timeout 30 find $adgod_bases -maxdepth 4 -type f \\( -name '*.db' -o -name '*.sqlite' \\) -print0 2>/dev/null | tr -cd '\\000' | wc -c); total=${total##* }; case \"$total\" in ''|*[!0-9]*) total=0;; esac; fi; ");
            sb.append("echo \"预估可优化数据库 $total 个\"; echo \"STAT=$total|0\"; fi");
            return sb.toString();
        }
        // 第 427 轮：去掉 $T/cnt.$$ 计数文件——worker 计数行走 stdout 由命令替换捕获，
        // PARTIAL 行进继承的 FD3 直接实时输出；收尾 here-doc 读取计数行累计，T 仅剩 stop 标记职责。
        sb.append("T=/data/local/tmp/.adgod.$$; mkdir -p \"$T\" 2>/dev/null || T=/tmp/.adgod.$$; ");
        String ownStat = vacuum ? "own=$(stat -c %u:%g \"$db\" 2>/dev/null); " : "";
        String chownSafe = vacuum ? "case \"$own\" in *:*) chown \"$own\" \"$db\" 2>/dev/null;; esac; " : "";
        String dbWorker = rmDeadlineGuardSh()
            + "adgod_dok=0; sq=$1; shift; adgod_nt=$#; for db in \"$@\"; do [ -f \"$db\" ] || continue; " + ownStat
            + "if \"$sq\" \"$db\" \"" + sql + "\" >/dev/null 2>&1; then " + chownSafe + "adgod_dok=$((adgod_dok+1)); fi; done; "
            + "if [ \"$adgod_nt\" -gt 0 ]; then printf '%s %s\\n' \"$adgod_dok\" \"$adgod_nt\"; fi; "
            + "if [ \"$adgod_dok\" -gt 0 ]; then printf 'PARTIAL=%s|0\\n' \"$adgod_dok\" >&3; fi";
        sb.append("exec 3>&1; adgod_dout=$(if [ -n \"$adgod_bases\" ]; then adgod_timeout 30 find $adgod_bases -maxdepth 4 -type f \\( -name '*.db' -o -name '*.sqlite' \\) -print0 2>/dev/null | ADGOD_RM_TMP=\"$T\" xargs -0 -n 256 sh -c ").append(q(dbWorker)).append(" sh \"$SQLITE\" 2>/dev/null; fi); exec 3>&-; ");
        sb.append("ok=0; total=0; while read -r adgod_x adgod_y; do case \"$adgod_x\" in ''|*[!0-9]*) continue;; esac; ok=$((ok+adgod_x)); case \"$adgod_y\" in ''|*[!0-9]*) adgod_y=0;; esac; total=$((total+adgod_y)); done <<EOF\n$adgod_dout\nEOF\n");
        sb.append(budgetNoticeSh("[ -e \"$T/stop\" ]") + "rm -rf \"$T\"; echo \"扫描 $total 个库, 优化成功 $ok 个\"; echo \"STAT=$ok|0\"; fi");
        return sb.toString();
    }

    // ------------------------------------------------------------- 13/14) guilei / mover

    private static String sortScript(Context c, String confName, String label, java.util.Map<String, String> cfgCache, boolean est) {
        String rules = cfg(c, confName, cfgCache);
        StringBuilder sb = new StringBuilder();
        // 第 365 轮：预估版只统计规则源文件数，不需要 $T/deadline/rm，也不注入 adgod_mv_list；
        // 目录规则直接用 find -print0 | tr | wc 计数（同 NUL 口径），单文件规则仍按 -f 计 1。
        if (est) {
            sb.append(head(label));
            sb.append("adgod_fcnt() { adgod_fc=$(adgod_timeout 15 find \"$@\" -maxdepth 1 -type f -print0 2>/dev/null | tr -cd '\\000' | wc -c); adgod_fc=${adgod_fc##* }; case \"$adgod_fc\" in ''|*[!0-9]*) adgod_fc=0;; esac; }; moved=0; ");
        } else {
            // 第 375 轮：执行版只用 $T 与 $L2（find 输出/移动清单），不读写 L/R；改为最小临时初始化。
            sb.append(head(label)).append(tmpDirInit()).append("L2=\"$T/lst2\"; ").append(deadlineInit(150)).append("moved=0; ");
        }
        for (String raw : configLines(rules)) {
            String line = raw.trim();
            if (line.length() == 0 || line.startsWith("#")) continue;
            String src, dst;
            int bar = line.indexOf('|');
            if (bar < 0) bar = line.indexOf('｜');
            if (bar > 0) {
                src = line.substring(0, bar).trim();
                dst = line.substring(bar + 1).trim();
            } else {
                int cut = 0;
                int len = line.length();
                while (cut < len && !isConfigSpace(line.charAt(cut))) cut++;
                if (cut == 0 || cut == len) continue;
                int next = cut;
                while (next < len && isConfigSpace(line.charAt(next))) next++;
                if (next == len) continue;
                src = line.substring(0, cut);
                dst = line.substring(next);
            }
            if (!safeRulePath(src) || !safeRulePath(dst)) continue;
            String ns = norm(src), nd = norm(dst);
            if (nd.equals(ns) || nd.startsWith(ns + "/")) continue;

            if (est) {
                sb.append("if [ -e ").append(q(ns)).append(" ]; then ");
                sb.append("if [ -d ").append(q(ns)).append(" ]; then adgod_fcnt ").append(q(ns)).append("; moved=$((moved+adgod_fc)); ");
                sb.append("else [ -f ").append(q(ns)).append(" ] && moved=$((moved+1)); fi; fi; ");
                continue;
            }
            sb.append("if [ ! -e \"$T/stop\" ]; then ");
            sb.append("if [ -e ").append(q(ns)).append(" ]; then ");
            sb.append("mkdir -p ").append(q(nd)).append(" 2>/dev/null; ");
            sb.append("if [ -d ").append(q(ns)).append(" ]; then ");
            sb.append("adgod_timeout 15 find ").append(q(ns)).append(" -maxdepth 1 -type f -print0 > \"$L2\" 2>/dev/null; ");
            sb.append("adgod_mv_list \"$L2\" ").append(q(nd)).append("; moved=$((moved+ADGOD_LIST_COUNT)); ");
            sb.append("else ");
            sb.append("if [ -f ").append(q(ns)).append(" ]; then adgod_unique_dest ").append(q(nd)).append(" ").append(q(ns)).append("; ");
            sb.append("[ -n \"$ADGOD_MV_DEST\" ] && mv -n ").append(q(ns)).append(" \"$ADGOD_MV_DEST\" 2>/dev/null ");
            sb.append("&& [ ! -e ").append(q(ns)).append(" ] && [ ! -L ").append(q(ns)).append(" ] ");
            sb.append("&& { [ -e \"$ADGOD_MV_DEST\" ] || [ -L \"$ADGOD_MV_DEST\" ]; } && moved=$((moved+1)); fi; ");
            sb.append("fi; fi; fi; ");
        }
        if (est) {
            sb.append("echo \"归档 $moved 个文件\"; echo \"STAT=$moved|0\"");
            return sb.toString();
        }
        sb.append(budgetNoticeSh("[ -e \"$T/stop\" ]"));
        sb.append("rm -rf \"$T\"; echo \"归档 $moved 个文件\"; echo \"STAT=$moved|0\"");
        return sb.toString();
    }

    // ------------------------------------------------------------- 配置/路径工具

    private static boolean isConfigSpace(char c) {
        return c == ' ' || c == '\t' || c == '\r' || c == '\f' || c == '\u000B';
    }

    private static boolean isDexPattern(String s) {
        if (s == null || s.length() == 0) return false;
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            boolean ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z')
                    || (c >= '0' && c <= '9') || c == '.' || c == '_' || c == '*'
                    || c == '?' || c == ',' || c == '-';
            if (!ok) return false;
        }
        return true;
    }

    private static String cfg(Context c, String name) {
        if (c == null) return "";
        try {
            return RootEnv.read(c, name);
        } catch (Throwable t) {
            return "";
        }
    }

    /** 同一批脚本生成内复用配置读取结果：一键清理/预估只读盘一次。 */
    private static String cfg(Context c, String name, java.util.Map<String, String> cfgCache) {
        if (cfgCache == null) return cfg(c, name);
        if (cfgCache.containsKey(name)) return cfgCache.get(name);
        String value = cfg(c, name);
        cfgCache.put(name, value);
        return value;
    }

    /** 配置逐行扫描：一次遍历去掉行内 CR，避免 replace+split 的正则与整份行数组分配。 */
    private static java.util.List<String> configLines(String text) {
        java.util.ArrayList<String> lines = new java.util.ArrayList<String>();
        if (text == null) return lines;
        int len = text.length();
        int start = 0;
        while (start <= len) {
            int end = text.indexOf('\n', start);
            if (end < 0) end = len;
            String line = text.substring(start, end);
            if (line.indexOf('\r') >= 0) line = line.replace("\r", "");
            lines.add(line);
            if (end == len) break;
            start = end + 1;
        }
        return lines;
    }

    private static String val(String text, String key) {
        if (text == null) return "";
        for (String raw : configLines(text)) {
            String line = raw.trim();
            if (line.startsWith("#")) continue;
            int eq = line.indexOf('=');
            if (eq < 0) eq = line.indexOf('＝');
            if (eq < 0) continue;
            if (line.substring(0, eq).trim().equals(key)) return line.substring(eq + 1).trim();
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
        for (String raw : configLines(text)) {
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
        for (String w : white) {
            if (w.length() == 0) continue;
            String x = w.toLowerCase(java.util.Locale.US);
            if (p.equals(x) || p.startsWith(x.endsWith("/") ? x : x + "/")) return true;
        }
        return false;
    }

    /** 已预计算小写白名单与带 "/" 前缀的版本，候选只需 lowercase 一次。 */
    private static boolean isWhitePrepared(String[] lower, String[] prefix, String path) {
        String p = path.toLowerCase(java.util.Locale.US);
        for (int i = 0; i < lower.length; i++) {
            String x = lower[i];
            if (x.length() == 0) continue;
            if (p.equals(x) || p.startsWith(prefix[i])) return true;
        }
        return false;
    }

    private static boolean hasUnsafePathComponents(String s) {
        if (s.indexOf("//") >= 0) return true;
        int len = s.length();
        int start = 0;
        while (start <= len) {
            int end = s.indexOf('/', start);
            if (end < 0) end = len;
            String part = s.substring(start, end);
            if (".".equals(part) || "..".equals(part)) return true;
            if (end == len) break;
            start = end + 1;
        }
        return false;
    }

    private static boolean safeGlobPath(String p) {
        if (p == null || !p.startsWith("/data/local/tmp/")) return false;
        if (p.endsWith("/") || hasUnsafePathComponents(p)) return false;
        int len = p.length();
        for (int i = 0; i < len; i++) {
            char c = p.charAt(i);
            boolean ok = (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z')
                    || (c >= '0' && c <= '9') || c == '/' || c == '.' || c == '_'
                    || c == '-' || c == '*' || c == '?';
            if (!ok) return false;
        }
        return true;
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
        while (s.endsWith("/") && s.length() > 1) s = s.substring(0, s.length() - 1);
        return s;
    }

    private static String escape(String s) {
        return s.replace("'", "'\\''");
    }

    private static String q(String s) {
        return "'" + escape(s) + "'";
    }

    /** 第 370 轮：整盘扫描时直接 prune 回收站目录，避免遍历后再按路径过滤。 */
    private static String trashPrune() {
        return "\\( -path '*/.adgod-trash' -type d -prune \\) -o ";
    }

    // ------------------------------------------------- 分析扫描（只报告）
    // 全部 ADGOD_EST=1 强制（见 scriptFor reportOnly），只清本次扫描的临时目录，不删候选数据。

    /** 真重复：>1MB 先按大小分组，同大小再 SHA256，哈希同才报组；可释放=组内除排序首份外之和。 */
    private static String dupScan(Context c, java.util.Map<String, String> cfgCache) {
        int minMb = valInt(cfg(c, "scan.md", cfgCache), "重复最小MB", 1);
        String findArgs = "'" + SD + "' " + trashPrune() + "-type f -size +" + minMb + "M";
        String onFail = "rm -rf \"$T\"; exit 1";
        String rcMark = "adgod_fcr=$?; [ \"$adgod_fcr\" = 124 ] && : > \"$T/fexp\"; ";
        return head("重复文件扫描（SHA256，只报告）") + tmpDirInit() + deadlineInit(200)
            // 第 378 轮：find/stat 的大小流直接管道入候选分组 awk，去掉 $T/sized 临时文件写入与两遍读取。
            + "rm -f \"$T/fexp\"; adgod_cand_awk() { awk -v d=\"$T\" '" + dupCandidateStreamAwk() + "'; }\n"
            + "if adgod_pf; then { adgod_timeout 120 find " + findArgs + " -printf '%s\\t%p\\n' 2>/dev/null; " + rcMark + "} | adgod_cand_awk || { " + onFail + "; } "
            + "else { adgod_timeout 120 find " + findArgs + " -print0 2>/dev/null; " + rcMark + "} | xargs -0 -n 256 sh -c " + q(collectSizesBatchBody()) + " sh \"$T\" 2>/dev/null | adgod_cand_awk || { " + onFail + "; }; fi; "
            + budgetNoticeSh("[ -e \"$T/fexp\" ]")
            + hashShards("$T/cand", false, onFail)
            // 第 334 轮：去掉外部 sort 与 hsorted 中转，awk 两遍直读 4 个 hashed 分片：
            // 第一遍统计每个哈希出现次数，第二遍只为重复哈希收集路径，END 按首次出现顺序成组输出。
            + "awk -v dir=\"$T\" 'BEGIN{ for(p=1;p<=2;p++){ for(k=0;k<4;k++){ f=dir \"/hashed.\" k; while((getline line < f)>0){ split(line,a,\"\\t\"); h=a[1]; "
            + "if(p==1){ cnt[h]++ } else if(cnt[h]>1){ c=++dn[h]; dsz[h,c]=a[2]; dpath[h,c]=a[3]; if(c==1) dorder[++nd]=h } } close(f) } } } "
            + "END{ n=0; b=0; for(i=1;i<=nd;i++){ h=dorder[i]; printf \"组 %s… 首份保留: %s\\n\", substr(h,1,12), dpath[h,1]; "
            + "for(j=2;j<=dn[h];j++){ n++; b+=dsz[h,j]; printf \"  重复: %s (%s 字节)\\n\", dpath[h,j], dsz[h,j] } } "
            + "printf \"STAT=%d|%d\\n\", n, b }' "
            + "; echo '只报告未删除；保留每组首份，点「处理」可勾选删除其余'; rm -rf \"$T\"";
    }

    /** 大文件 TOP100：全盘 find 不截断，带内联大小排序，分类标注，>100MB 高亮标记。 */
    private static String bigFiles(Context c, java.util.Map<String, String> cfgCache) {
        int minMb = valInt(cfg(c, "scan.md", cfgCache), "大文件阈值MB", 50);
        String findArgs = "'" + SD + "' " + trashPrune() + "-type f -size +" + minMb + "M";
        // 第 318 轮：TOP100 改单次 awk 100 槽插入排序，去掉 sort -rn 全量排序。
        // 第 355 轮：find -printf / 回退管道直接流入 awk，去掉 $T/sized/$T/psz 中转。
        String awkCmd = "awk -F'\\t' '" + topInsertAwkFn(100)
            + "$1 ~ /^[0-9]+$/ { adgod_put($1+0, $0) } "
            + "END { for(i=1;i<=n;i++){ split(l[i], a, \"\\t\"); sz=v[i]; p=a[2]; mb=sz/1048576; tag=\"其他\"; "
            + "if(p ~ /\\.(mp4|mkv|mov|avi|webm)$/) tag=\"视频\"; "
            + "else if(p ~ /\\.(apk|apks|xapk)$/) tag=\"安装包\"; "
            + "else if(p ~ /\\.(zip|rar|7z|tar|gz)$/) tag=\"压缩包\"; "
            + "printf \"%s%.1fMB [%s] %s\\n\", (mb>100?\"★\":\" \"), mb, tag, p; k++; b+=sz } "
            + "printf \"STAT=%d|%d\\n\", k, b }'";
        return head("大文件分析 TOP100（只报告）") + tmpDirInit() + deadlineInit(200)
            + collectSizesAnalyze(findArgs, awkCmd);
    }

    /**
     * 第 303 轮：逐项 du 回退 worker 单一模板 —— 回收站永久删除（du -sb，无效归 0）与
     * 残留报告（timeout 10 du -sk，无效/失败输出 '?'）只差 du 命令、变量名与失败口径。
     */
    private static String duSizeWorkerSh(String duExpr, String var, boolean unknown) {
        String parse = var + "=${adgod_u%%[!0-9]*}; ";
        if (unknown) {
            return "for adgod_dd in \"$@\"; do adgod_u=$(" + duExpr + " \"$adgod_dd\" 2>/dev/null) || { printf '%s\\n' '?'; continue; }; "
                + parse + "case \"$" + var + "\" in ''|*[!0-9]*) printf '%s\\n' '?';; *) printf '%s\\n' \"$" + var + "\";; esac; done; ";
        }
        return "for adgod_dd in \"$@\"; do adgod_u=$(" + duExpr + " \"$adgod_dd\" 2>/dev/null); "
            + parse + "case \"$" + var + "\" in ''|*[!0-9]*) " + var + "=0;; esac; printf '%s\\n' \"$" + var + "\"; done; ";
    }

    /** 回收站永久删除大小回退：总量行数不对齐时逐项 du -sb，每项固定输出一行数字（失败为 0）。 */
    private static String purgeSizeWorker() {
        return duSizeWorkerSh("du -sb", "adgod_sz", false);
    }

    /** 残留报告大小回退：总量行数不对齐时逐项 timeout 10 du -sk，每项输出一行，'?' 表未知。 */
    private static String corpseSizeWorker() {
        return duSizeWorkerSh("timeout 10 du -sk", "adgod_kb", true);
    }

    /** 包名缺席只能作为疑似残留证据；包管理器查询失败时停止推断。 */
    private static String corpseScan() {
        return head("疑似残留扫描（归属未确认，只报告）") + deadlineInit(200)
            + packageIndexSh()
            + lineCountSh()
            + "T=$(mktemp -d /data/local/tmp/.adgod-corpse.XXXXXX 2>/dev/null) || T=$(mktemp -d /tmp/.adgod-corpse.XXXXXX) || exit 1; "
            + "trap 'rm -rf \"$T\"' EXIT; trap 'exit 1' HUP INT TERM; "
            + "adgod_praw=$(pm list packages --user 0 2>/dev/null); adgod_pmrc=$?; "
            + "if [ \"$adgod_pmrc\" = 0 ]; then adgod_pkg_out=$(printf '%s\\n' \"$adgod_praw\" | adgod_pkg_index); adgod_pkg_set; else ADGOD_PKG_COUNT=0; ADGOD_PKGS=''; fi; "
            + "if [ \"${ADGOD_PKG_COUNT:-0}\" -lt 1 ]; then "
            + "echo '包名查询失败或结果为空，无法判断归属；未生成残留结论，未删除文件。'; echo 'STAT=0|0'; exit 1; fi; "
            + "installed=$ADGOD_PKGS; "
            + "echo '范围：主用户（user 0）的 Android/data、Android/obb 和 /data/data 一级包名目录；不跟随符号链接。'; "
            + "echo '依据：目录名与 user 0 已安装包名精确比对；未匹配不代表可安全删除，可能是保留数据、其他用户数据或自定义目录。'; "
            + "echo '体积口径：du -sk 已分配空间估算；测量失败显示未知，不计入已知体积。'; "
            + "n=0; b=0; unknown=0; matched=0; system=0; skipped=0; bases=0; adgod_nf=0; : > \"$T/found\" || exit 1; exec 6>> \"$T/found\"; "
            + "for base in '" + SD + "/Android/data' '" + SD + "/Android/obb' /data/data; do "
            + "if [ ! -d \"$base\" ] || [ ! -r \"$base\" ] || [ ! -x \"$base\" ]; then "
            + "printf '范围未完成：%s（不存在或不可读）\\n' \"$base\"; bases=$((bases+1)); continue; fi; "
            + "for d in \"$base\"/*; do [ -d \"$d\" ] && [ ! -L \"$d\" ] || continue; "
            + "pkg=${d##*/}; case \"$pkg\" in *[!A-Za-z0-9_.]*|.*|*.|*..*) skipped=$((skipped+1)); continue;; esac; "
            + "case \"$pkg\" in *.*) ;; *) skipped=$((skipped+1)); continue;; esac; "
            + "case \"$installed\" in *\"|$pkg|\"*) matched=$((matched+1)); continue;; esac; "
            + "case \"$pkg\" in android|com.android.*|com.google.android.*) system=$((system+1)); continue;; esac; "
            + "printf '%s\\n' \"$d\" >&6 || exit 1; adgod_nf=$((adgod_nf+1)); done; done; exec 6>&-; "
            + "adgod_mt_ok=0; : > \"$T/mt\"; "
            + "if [ \"$adgod_nf\" -gt 0 ]; then xargs -n 256 stat -c %y -- < \"$T/found\" > \"$T/mt\" 2>/dev/null; "
            + "adgod_line_count \"$T/mt\"; adgod_nm=$ADGOD_LINE_COUNT; "
            + "[ \"$adgod_nm\" = \"$adgod_nf\" ] && adgod_mt_ok=1; fi; "
            + "if [ \"$adgod_mt_ok\" = 1 ]; then exec 4< \"$T/mt\"; else exec 4< /dev/null; fi; "
            + "adgod_sz_ok=0; : > \"$T/szs\"; "
            + "if [ \"$adgod_nf\" -gt 0 ]; then xargs -n 256 timeout 30 du -sk < \"$T/found\" > \"$T/szs\" 2>/dev/null; "
            + "adgod_line_count \"$T/szs\"; adgod_ns=$ADGOD_LINE_COUNT; "
            + "if [ \"$adgod_ns\" != \"$adgod_nf\" ]; then xargs -n 256 sh -c " + q(corpseSizeWorker())
            + " sh < \"$T/found\" > \"$T/szs\" 2>/dev/null; "
            + "adgod_line_count \"$T/szs\"; adgod_ns=$ADGOD_LINE_COUNT; fi; "
            + "[ \"$adgod_ns\" = \"$adgod_nf\" ] && adgod_sz_ok=1; fi; "
            + "if [ \"$adgod_sz_ok\" = 1 ]; then exec 5< \"$T/szs\"; else exec 5< /dev/null; fi; "
            // 第 298 轮：批量 stat/du 可用时循环体无外进程，预算检查改为每 32 条一次（首条即查）；
            // 任一快路径失败回退逐目录命令时仍每条都查，不拉长可能单条 10 秒的耗时。
            + "adgod_dh_n=0; while IFS= read -r d; do [ -n \"$d\" ] || continue; adgod_dh_n=$((adgod_dh_n+1)); "
            + "if [ \"$adgod_sz_ok$adgod_mt_ok\" = 11 ] && [ $((adgod_dh_n % 32)) -ne 1 ]; then :; elif adgod_deadline_hit; then break; fi; pkg=${d##*/}; "
            + "size_label='大小未知（不可读、命令失败或超时）'; "
            + "adgod_kb=''; if [ \"$adgod_sz_ok\" = 1 ]; then IFS= read -r adgod_kb <&5 || adgod_kb='?'; adgod_kb=${adgod_kb%%[!0-9]*}; "
            + "else adgod_u=$(timeout 10 du -sk \"$d\" 2>/dev/null); adgod_kb=${adgod_u%%[!0-9]*}; fi; "
            + "case \"$adgod_kb\" in ''|*[!0-9]*) ;; *) sz=$((adgod_kb*1024)); size_label=\"$sz 字节\"; b=$((b+sz));; esac; "
            + "case \"$size_label\" in 大小未知*) unknown=$((unknown+1));; esac; n=$((n+1)); "
            + "if [ \"$adgod_mt_ok\" = 1 ]; then adgod_ml=''; IFS= read -r adgod_ml <&4 || :; else adgod_ml=$(stat -c %y \"$d\" 2>/dev/null); fi; "
            + "mt=${adgod_ml%% *}; "
            + "printf '疑似残留 %s  %s  最后修改 %s  %s\\n  归属未确认；依据：该目录名未出现在 user 0 已安装包名列表。\\n' \"$pkg\" \"$size_label\" \"${mt:-未知}\" \"$d\"; "
            + "done < \"$T/found\"; exec 4<&-; exec 5<&-; "
            + budgetNoticeSh("[ -e \"$T/stop\" ]")
            + "printf '疑似残留 %s 处，已知体积 %s 字节；大小未知 %s 处；未完成范围 %s 处。\\n' \"$n\" \"$b\" \"$unknown\" \"$bases\"; "
            + "printf '已匹配安装包 %s 处；跳过系统目录 %s 处、非标准包名目录 %s 处。\\n' \"$matched\" \"$system\" \"$skipped\"; "
            + "echo '只报告未删除；需核实归属后再通过「处理」逐项勾选。'; echo \"STAT=$n|$b\"";
    }

    /**
     * 第 301 轮：storage 报告共用的 awk 转义体 —— 反斜杠、TAB、CR、LF 写成两字符转义，
     * 其余控制字符写成 `?`，其它字节原样输出；失败原因列表与 TOP30 排名同口径。
     */
    private static String storageAwkEscapeFn() {
        return "function adgod_esc(s,  i,c,e){ e=\"\"; for(i=1;i<=length(s);i++){ c=substr(s,i,1); "
            + "if(c==\"\\\\\") e=e \"\\\\\\\\\"; "
            + "else if(c==\"\\t\") e=e \"\\\\t\"; "
            + "else if(c==\"\\r\") e=e \"\\\\r\"; "
            + "else if(c==\"\\n\") e=e \"\\\\n\"; "
            + "else if(c ~ /[[:cntrl:]]/) e=e \"?\"; "
            + "else e=e c } return e } ";
    }

    /**
     * 第 301 轮：TOP30 排名单次 awk。读 $T/top（大小\t路径编码\t标签），逐行读取 Shell 解好的
     * $T/p.<行号>（adgod_b64_dec 写出的路径 + '.' 标记，含换行路径可无损还原），与旧逐项 awk 同输出。
     */
    private static String storageRankAwkScript() {
        return storageAwkEscapeFn()
            + "{ f=dir \"/p.\" FNR; path=\"\"; nl=0; "
            + "while((getline line < f) > 0){ path=(nl?path \"\\n\" line:line); nl=1 } close(f); "
            + "if(nl==0) next; "
            + "if(substr(path,length(path),1)==\".\") path=substr(path,1,length(path)-1); "
            + "if(max==0) max=$1; "
            + "k=(max>0?int($1/max*20):0); bar=\"\"; for(i=0;i<k;i++) bar=bar \"█\"; "
            + "printf \"%.1f MB %s [%s] %s\\n\", $1/1048576, bar, $3, adgod_esc(path) } ";
    }

    /** 只读存储分析：可枚举一级项目覆盖率、失败原因和总时间预算，路径编码后排名。 */
    private static String storageScan() {
        return head("存储空间分析（只报告）")
            + "adgod_storage_root='" + SD
            + "'\n"
            + "umask 077\n"
            + "ADGOD_TAB=$(printf '\\t')\n"
            + "T=$(mktemp -d /data/local/tmp/.adgod-storage.XXXXXX 2>/dev/null) || T=$(mktemp -d /tmp/.adgod-storage.XXXXXX) || { echo '分析临时目录创建失败'; exit 1; }\n"
            + "trap 'rm -rf \"$T\"' EXIT\n"
            + "trap 'exit 1' HUP INT TERM\n"
            + "adgod_storage_now() {\n"
            + "    IFS=' ' read -r adgod_up adgod_rest < /proc/uptime || return 1\n"
            + "    ADGOD_STORAGE_NOW=${adgod_up%%.*}\n"
            + "    case \"$ADGOD_STORAGE_NOW\" in ''|*[!0-9]*) return 1;; esac\n"
            + "}\n"
            + "for adgod_tool in timeout du base64 awk; do\n"
            + "    command -v \"$adgod_tool\" >/dev/null 2>&1 || { printf '分析工具不可用：%s；未完成扫描\\n' \"$adgod_tool\"; echo 'STAT=0|0'; exit 1; }\n"
            + "done\n"
            + base64Probe() + "\n"
            + base64DecodeFunction() + "\n"
            + "adgod_storage_enc() { if [ \"$ADGOD_B64W\" = 1 ]; then base64 -w 0 < \"$1\" > \"$2\" 2>/dev/null || return 1; else base64 < \"$1\" 2>/dev/null | tr -d '\\r\\n' > \"$2\" || return 1; fi; adgod_enc_v=''; IFS= read -r adgod_enc_v < \"$2\"; [ -n \"$adgod_enc_v\" ] || return 1; ADGOD_STORAGE_ENC=$adgod_enc_v; }\n"
            + "printf '范围：%s 的一级项目（含隐藏项，排除 .adgod-trash）；不跟随链接。\\n' \"$adgod_storage_root\"\n"
            + "echo '只报告占用，不判断是否可删除。单项最多10秒，扫描总预算210秒。'\n"
            + "[ -d \"$adgod_storage_root\" ] && [ -r \"$adgod_storage_root\" ] && [ -x \"$adgod_storage_root\" ] || { echo '共享存储根不可读取：未完成扫描'; echo 'STAT=0|0'; exit 1; }\n"
            + "adgod_storage_now || { echo '单调计时不可用：未完成扫描'; echo 'STAT=0|0'; exit 1; }\n"
            + "adgod_deadline=$((ADGOD_STORAGE_NOW+210))\n"
            // 第 326 轮：正常路径把两个分区合并为一次 df 外进程（输出一次表头两行）；
            // 任一参数失败时丢弃合并输出并回退逐分区重跑，保留逐分区失败计数与原提示。
            // 第 348 轮：df 输出经命令替换保存，成功直接 shell printf，去掉 $T/df/$T/dferr 中转与 cat 外进程。
            + "echo '== 分区容量（df，可能与目录逻辑大小不同）=='\n"
            + "adgod_df_failed=0\n"
            + "adgod_storage_df() { adgod_df_out=$(timeout 5 df -h \"$@\" 2>/dev/null); adgod_rc=$?; "
            + "[ \"$adgod_rc\" = 0 ] || return \"$adgod_rc\"; [ -z \"$adgod_df_out\" ] || printf '%s\\n' \"$adgod_df_out\"; return 0; }\n"
            + "if adgod_storage_df \"$adgod_storage_root\" /data; then :; else\n"
            + "    for adgod_partition in \"$adgod_storage_root\" /data; do\n"
            + "        if adgod_storage_df \"$adgod_partition\"; then :; else\n"
            + "            adgod_df_failed=$((adgod_df_failed+1))\n"
            + "            printf '分区容量读取失败（退出码 %s）：%s\\n' \"$adgod_rc\" \"$adgod_partition\"\n"
            + "        fi\n"
            + "    done\n"
            + "fi\n"
            + ": > \"$T/sizes\" && : > \"$T/fail\" || { echo '分析临时记录创建失败'; exit 1; }\n"
            + "exec 6>> \"$T/sizes\"; exec 7>> \"$T/fail\"\n"
            // 第 304 轮：已测量项目的路径编码由每条一次 base64 改为整批一次 `base64 -w 4`。
            // 路径按 3 字节对齐补 NUL（零位保证末组高 6 位已是规范值），整批编码后按每行记下的
            // 组数/余数还原：余 1 去掉末 2 字符补 `==`，余 2 去掉末 1 字符补 `=`（等价逐条编码）。
            // 不支持 -w 或多字节长度非字节口径时仍走 adgod_storage_enc 逐条回退。
            + "adgod_enc_batch=0; adgod_enc_groups=0; adgod_bl='中'\n"
            + "if [ \"${#adgod_bl}\" = 3 ] && [ \"${ADGOD_B64W:-0}\" = 1 ] && : > \"$T/enc.in\" 2>/dev/null && exec 8>> \"$T/enc.in\"; then adgod_enc_batch=1; fi\n"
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
            // 第 352 轮：du -sb 输出改用命令替换保存并按首个空白前取大小数字，
            // 去掉每项 $T/du/$T/duerr 临时文件创建、写入与回读。
            + "        adgod_du_out=$(timeout \"$adgod_limit\" du -sb \"$d\" 2>/dev/null)\n"
            + "        adgod_rc=$?\n"
            + "        if [ \"$adgod_rc\" = 124 ] || [ \"$adgod_rc\" = 137 ] || [ \"$adgod_rc\" = 143 ]; then adgod_reason='超时：本项未完成';\n"
            + "        elif [ \"$adgod_rc\" != 0 ]; then adgod_reason=\"不可读或测量失败（du退出码 $adgod_rc）\";\n"
            + "        else\n"
            + "            sz=${adgod_du_out%%[[:space:]]*}\n"
            + "            case \"$sz\" in ''|*[!0-9]*) adgod_reason='无效大小：未取得有效字节数';;\n"
            + "            *)\n"
            // 第 301 轮：条目标签/符号链接标注在主循环就地算好写入 sizes 第三列，
            // 供排名 awk 一次输出，不再为每条重建路径解码/分类。
            + "                adgod_tag='归属未知'\n"
            + "                case \"$d\" in\n"
            + "                    \"$adgod_storage_root\"/Android) adgod_tag='应用共享数据（按目录位置，未逐包核验）';;\n"
            + "                    \"$adgod_storage_root\"/DCIM|\"$adgod_storage_root\"/Pictures|\"$adgod_storage_root\"/Movies|\"$adgod_storage_root\"/Music) adgod_tag='媒体（按标准目录位置）';;\n"
            + "                    \"$adgod_storage_root\"/Download|\"$adgod_storage_root\"/Documents) adgod_tag='下载/文档（按标准目录位置）';;\n"
            + "                esac\n"
            + "                [ ! -L \"$d\" ] || adgod_tag='符号链接自身（未跟随目标）'\n"
            + "                if [ \"$adgod_enc_batch\" = 1 ]; then\n"
            + "                    adgod_tbl=${#d}; adgod_trem=$((adgod_tbl % 3)); adgod_tpad=$(( (3 - adgod_trem) % 3 )); adgod_tg=$(((adgod_tbl + adgod_tpad) / 3))\n"
            + "                    case \"$adgod_tpad\" in 1) adgod_tnul='\\000';; 2) adgod_tnul='\\000\\000';; *) adgod_tnul='';; esac\n"
            + "                    if ! printf \"%s$adgod_tnul\" \"$d\" >&8 2>/dev/null; then adgod_reason='分析临时记录写入失败';\n"
            + "                    elif ! printf '%s\\t%s\\t%s\\t%s\\n' \"$sz\" \"$adgod_trem\" \"$adgod_tg\" \"$adgod_tag\" >&6; then echo '未完成路径记录写入失败：扫描未完成'; echo 'STAT=0|0'; exit 1;\n"
            + "                    else adgod_done=$((adgod_done+1)); adgod_sum_bytes=$((adgod_sum_bytes+sz)); adgod_enc_groups=$((adgod_enc_groups+adgod_tg)); fi\n"
            + "                elif printf '%s' \"$d\" > \"$T/dpath\" && adgod_storage_enc \"$T/dpath\" \"$T/enc\"; then\n"
            + "                    if printf '%s\\t%s\\t%s\\n' \"$sz\" \"$ADGOD_STORAGE_ENC\" \"$adgod_tag\" >&6; then\n"
            + "                        adgod_done=$((adgod_done+1))\n"
            + "                        adgod_sum_bytes=$((adgod_sum_bytes+sz))\n"
            + "                    else adgod_reason='分析临时记录写入失败'; fi\n"
            + "                else adgod_reason='路径编码失败'; fi;;\n"
            + "            esac\n"
            + "        fi\n"
            + "    fi\n"
            // 第 313 轮：失败项只写原因行与原始路径文件（纯 Shell 重定向，无外进程），
            // 扫描结束后用一次 awk 统一转义输出，不再每失败一个 awk 进程。
            + "    if [ -n \"$adgod_reason\" ]; then\n"
            + "        adgod_failed=$((adgod_failed+1))\n"
            + "        printf '%s\\n' \"$adgod_reason\" >&7 || { echo '未完成路径记录写入失败：扫描未完成'; exit 1; }\n"
            + "        printf '%s' \"$d\" > \"$T/failp.$adgod_failed\" || { echo '未完成路径记录写入失败：扫描未完成'; exit 1; }\n"
            + "    fi\n"
            + "done\n"
            + "exec 6>&- 7>&-\n"
            // 第 304 轮：整批编码后按每行记下的组数/余数还原规范 Base64（纯 Shell，无 fork），
            // 组数不全对齐即按扫描未完成报错（不输出可能错位的排名）。
            // 第 350 轮：批量编码结果的还原不再落盘 $T/sizes.joined 再 mv 覆盖 sizes，
            // 直接流式管道给 TOP30 awk；编码失败/中途解码失败仍按原口径报错退出。
            + "adgod_storage_top() { LC_ALL=C awk -F'\\t' '"
            + topInsertAwkFn(30)
            + "$1 ~ /^[0-9]+$/ { adgod_put($1+0, $0) } END { for(i=1;i<=n;i++) print l[i] }'; }\n"
            + "if [ \"$adgod_enc_batch\" = 1 ]; then\n"
            + "    exec 8>&-; adgod_jok=0\n"
            // 第 357 轮：去掉 wc -l 预读 enc.raw；组数不足由循环内 read 失败触发 tfail，
            // 组数多出则由循环后多读一行的 shell 内建检测触发 tfail，同样报路径编码失败。
            + "    if base64 -w 4 < \"$T/enc.in\" > \"$T/enc.raw\" 2>/dev/null; then adgod_jok=1; fi\n"
            + "    if [ \"$adgod_jok\" != 1 ]; then echo '路径编码失败：扫描未完成'; echo 'STAT=0|0'; exit 1; fi\n"
            + "    exec 5< \"$T/enc.raw\"; rm -f \"$T/tfail\"\n"
            + "    { while IFS=\"$ADGOD_TAB\" read -r adgod_rsz adgod_rrem adgod_rg adgod_rtag || [ -n \"$adgod_rsz\" ]; do\n"
            + "        adgod_rb=''; adgod_rk=$adgod_rg\n"
            + "        while [ \"$adgod_rk\" -gt 0 ]; do IFS= read -r adgod_rg4 <&5 || { : > \"$T/tfail\"; break 2; }; adgod_rb=\"$adgod_rb$adgod_rg4\"; adgod_rk=$((adgod_rk-1)); done\n"
            + "        case \"$adgod_rrem\" in 1) adgod_rb=\"${adgod_rb%??}==\";; 2) adgod_rb=\"${adgod_rb%?}=\";; esac\n"
            + "        printf '%s\\t%s\\t%s\\n' \"$adgod_rsz\" \"$adgod_rb\" \"$adgod_rtag\"\n"
            + "    done < \"$T/sizes\"; if [ ! -e \"$T/tfail\" ] && IFS= read -r adgod_rextra <&5; then : > \"$T/tfail\"; fi; } | adgod_storage_top > \"$T/top\" || { echo '排名生成失败：扫描未完成'; exit 1; }\n"
            + "    exec 5<&-\n"
            + "    [ ! -e \"$T/tfail\" ] || { echo '路径编码失败：扫描未完成'; echo 'STAT=0|0'; exit 1; }\n"
            + "else adgod_storage_top < \"$T/sizes\" > \"$T/top\" || { echo '排名生成失败：扫描未完成'; exit 1; }; fi\n"
            + "printf '== 已测量项目 TOP30（相对最大项条形，非全盘占比）==\\n'\n"
            // 第 317 轮：TOP30 选择改单次 awk 内插入排序，去掉 sort -rn、head 与 $T/sorted 中转文件。
            + "adgod_i=0\n"
            + "while IFS=\"$ADGOD_TAB\" read -r sz adgod_encoded adgod_tag; do\n"
            + "    adgod_i=$((adgod_i+1))\n"
            + "    [ -n \"$sz\" ] || continue\n"
            + "    adgod_b64_dec \"$adgod_encoded\" \"$T/p.$adgod_i\" 1 || { echo '排名路径解码失败：结果不完整'; adgod_failed=$((adgod_failed+1)); rm -f \"$T/p.$adgod_i\" 2>/dev/null; continue; }\n"
            + "done < \"$T/top\"\n"
            + "if [ \"$adgod_i\" -gt 0 ]; then\n"
            + "    if ! LC_ALL=C awk -v dir=\"$T\" '" + storageRankAwkScript() + "' \"$T/top\"; then echo '排名生成失败：结果不完整'; adgod_failed=$((adgod_failed+1)); fi\n"
            + "fi\n"
            + "if [ \"$adgod_failed\" = 0 ] && [ \"$adgod_df_failed\" = 0 ]; then\n"
            + "    printf '扫描完成：一级项目 %s/%s；已测量总量 %s 字节。\\n' \"$adgod_done\" \"$adgod_total\" \"$adgod_sum_bytes\"\n"
            + "else\n"
            + "    printf '部分结果：一级项目 %s/%s；未完成 %s 项，分区容量失败 %s 处；已测量总量 %s 字节。\\n' \"$adgod_done\" \"$adgod_total\" \"$adgod_failed\" \"$adgod_df_failed\" \"$adgod_sum_bytes\"\n"
            + "fi\n"
            + "if [ -s \"$T/fail\" ]; then\n"
            + "    echo '== 未完成路径及原因 =='\n"
            + "    if ! LC_ALL=C awk -v dir=\"$T\" '" + storageAwkEscapeFn() + "{ f=dir \"/failp.\" FNR; path=\"\"; nl=0; while((getline line < f) > 0){ path=(nl?path \"\\n\" line:line); nl=1 } close(f); printf \"%s：%s\\n\", $0, adgod_esc(path) }' \"$T/fail\"; then echo '未完成路径记录输出失败：扫描未完成'; exit 1; fi\n"
            + "fi\n"
            + "echo '覆盖率仅针对本次可枚举的一级项目；子目录变化、已删除项目与不可枚举内容可能影响结果。'\n"
            + "echo '体积为 du -sb 逻辑大小按项相加，跨项目硬链接可能重复计数；不能据此直接推算 df 可用空间。'\n"
            + "echo 'STAT=0|0'\n";
    }

    // ------------------------------------------------- 新增四项（先报告勾选再删）

    /** 安装包：Download 等处 apk/apks/xapk 报告大小；ADGOD_EST 只统计，执行才删。 */
    private static String apkClean() {
        // 第 420 轮：单次 find 直接管道入 rm_list -（stdin 模式），去掉 L 临时清单。
        return head("安装包清理") + tmpDirInit() + "R=\"$T/res\"; : > \"$R\"; " + deadlineInit(70)
            + "adgod_timeout 20 find '" + SD + "/Download' -type f ! -path '*/.adgod-trash/*' "
            + "\\( -iname '*.apk' -o -iname '*.apks' -o -iname '*.xapk' \\) -print0 2>/dev/null | adgod_rm_list - \"$R\"; "
            + budgetNoticeSh("[ -e \"$T/stop\" ]") + tailFiles();
    }

    /** 缩略图/图片磁盘缓存：已知安全目录内文件，ADGOD_EST 只统计。 */
    private static String thumbClean() {
        // 第 347 轮：起始时钟存入 adgod_deadline_now，首个预算检查直接复用，之后每轮检查再取时；
        // 首次检查（64 个应用目录或末轮）不再 fork date，常见 <64 目录场景省 1 次末轮 date。
        // 第 368 轮：三个静态缩略图目录都不存在时跳过该 find（省一次 find/timeout 外进程）；
        // 存在任一时仍一次 find 合并扫描，参数/深度语义不变。
        // 第 420 轮：两个 find 合并输出直接管道入 rm_list -（stdin 模式），去掉 L 临时清单。
        return head("缩略图清理") + tmpDirInit() + "R=\"$T/res\"; : > \"$R\"; " + deadlineInitWithClock(70)
            + "adgod_th=0; for adgod_tr in '" + SD + "/.thumbnails' '" + SD + "/DCIM/.thumbnails' '"
            + SD + "/Pictures/.thumbnails'; do [ -d \"$adgod_tr\" ] && adgod_th=1; done; "
            + "{ if [ \"$adgod_th\" = 1 ]; then adgod_timeout 10 find '" + SD + "/.thumbnails' '" + SD + "/DCIM/.thumbnails' "
            + "'" + SD + "/Pictures/.thumbnails' -mindepth 1 -maxdepth 8 -type f -print0 2>/dev/null; fi; "
            // 不再遍历整棵 Android/data：逐个一级应用目录检查已知 image_manager_disk_cache 位置。
            // 第 297 轮：枚举循环每 64 个应用目录才取一次时间（原每目录一次 date 外进程），
            // 循环内只有内建测试；实际耗时在随后的 find（已由 adgod_timeout 15 限时）。
            + "set --; adgod_img_stop=0; adgod_img_n=0; adgod_img_first=1; adgod_img_now=${adgod_deadline_now:-$(date +%s)}; "
            + "for adgod_ad in " + q(SD + "/Android/data") + "/*; do "
            + "[ -d \"$adgod_ad\" ] && [ ! -L \"$adgod_ad\" ] || continue; "
            + "adgod_img_n=$((adgod_img_n+1)); if [ $((adgod_img_n % 64)) -eq 0 ]; then "
            + "if [ \"$adgod_img_first\" = 1 ]; then adgod_img_first=0; else adgod_img_now=$(date +%s); fi; "
            + "if [ \"$adgod_img_now\" -ge \"$ADGOD_DEADLINE\" ]; then adgod_expired=1; adgod_img_stop=1; break; fi; fi; "
            + "for adgod_ic in \"$adgod_ad/image_manager_disk_cache\" \"$adgod_ad/cache/image_manager_disk_cache\" \"$adgod_ad/code_cache/image_manager_disk_cache\" \"$adgod_ad/files/cache/image_manager_disk_cache\" \"$adgod_ad/files/image_manager_disk_cache\"; do "
            + "[ -d \"$adgod_ic\" ] && [ ! -L \"$adgod_ic\" ] || continue; set -- \"$@\" \"$adgod_ic\"; done; done; "
            // 第 312 轮：已知缓存目录已在位置参数里，直接一次 find "$@"（-mindepth 1 防止根位置普通文件被命中），
            // 不再经 find -maxdepth 0 -exec sh -c 中转（旧实现每批多 1 外 find + 1 sh + 1 timeout）。
            + "if [ \"$adgod_img_stop\" != 1 ] && [ \"$#\" -gt 0 ]; then "
            + "if [ \"$adgod_img_first\" = 1 ]; then adgod_img_first=0; else adgod_img_now=$(date +%s); fi; "
            + "if [ \"$adgod_img_now\" -ge \"$ADGOD_DEADLINE\" ]; then adgod_expired=1; else adgod_timeout 15 find \"$@\" -mindepth 1 -type f -print0 2>/dev/null; fi; fi; } | adgod_rm_list - \"$R\"; " + tailFiles();
    }

    /** 旧文件报告：与勾选候选使用同一份扫描规则，截图也计入报告。 */
    private static String oldFile(Context c, java.util.Map<String, String> cfgCache) {
        String scan = cfg(c, "scan.md", cfgCache);
        int dlDays = valInt(scan, "旧文件天数", 90);
        int shotDays = valInt(scan, "截图天数", 180);
        // 第 328 轮：Download 与截图根谓词不同仍合并进一次 find：全部根先作为起始点，
        // 再用 -path 区分各自谓词（分组 OR），少一次全量 find 外进程；缺失根由 find
        // 报 stderr 后继续其余根，与旧两次独立调用等价。
        String mergedArgs = "'" + SD + "/Download' '" + SD + "/DCIM/Screenshots' '"
                + SD + "/Pictures/Screenshots' "
                + "\\( \\( -path '" + SD + "/Download/*' -type f -size +10M -mtime +" + dlDays
                + " ! -path '*/.adgod-trash/*' \\) "
                + "-o \\( \\( -path '" + SD + "/DCIM/Screenshots/*' -o -path '"
                + SD + "/Pictures/Screenshots/*' \\) -type f -mtime +" + shotDays + " \\) \\)";
        // 第 306 轮：数量/字节在 awk 内一次累计，不再为每个文件再写一行到 $R 并在 Shell 里循环求和。
        // 第 355 轮：扫描输出直接管道入该 awk，去掉 $T/sized/$T/psz 中转。
        String awkCmd = "awk -F'\\t' 'BEGIN{n=0; b=0} {printf \"%s 字节  %s\\n\", $1, $2; n++; b+=$1} END{printf \"旧文件 %s 个，共 %s 字节（只报告，点「处理」可勾选删除）\\nSTAT=%s|%s\\n\", n, b, n, b}'";
        return head("旧文件报告（只报告）") + tmpDirInit() + deadlineInit(200)
            + collectSizesAnalyze(mergedArgs, awkCmd);
    }

    /** 数据库瘦身：integrity_check 通过才 VACUUM，失败跳过，绝不删库文件。 */
    private static String dbVacuum(boolean est) {
        // 第 362 轮：预估版只用 /data/data 通配，不建 $T 也不初始化未使用 deadline；
        // 执行版预算守卫仍需要 $T/stop，改成只建目录的最小初始化（省 L/R 两个空文件）。
        if (est) {
            return head("数据库瘦身")
                + "if ! command -v sqlite3 >/dev/null 2>&1; then echo 'sqlite3 不存在，跳过数据库瘦身'; echo 'STAT=0|0'; else "
                + "c=0; for db in /data/data/*/databases/*.db; do [ -f \"$db\" ] || continue; "
                + "case \"$db\" in *com.adgod.app*) continue;; esac; c=$((c+1)); done; "
                + "echo \"可优化数据库 $c 个（预估）\"; echo \"STAT=$c|0\"; fi";
        }
        return head("数据库瘦身")
            + tmpDirInit() + deadlineInit(200)
            + "if ! command -v sqlite3 >/dev/null 2>&1; then echo 'sqlite3 不存在，跳过数据库瘦身'; echo 'STAT=0|0'; rm -rf \"$T\"; else "
            + "n=0; b=0; for db in /data/data/*/databases/*.db; do [ -f \"$db\" ] || continue; "
            + "case \"$db\" in *com.adgod.app*) continue;; esac; "
            + "if adgod_deadline_hit; then break; fi; "
            // 第 314 轮：去掉每库一次 `head -n 1` 管道，改在 Shell 内按首个换行截断。
            + "ok=$(adgod_timeout 30 sqlite3 \"$db\" 'PRAGMA integrity_check;' 2>/dev/null); "
            + "case \"$ok\" in *'\n'*) ok=${ok%%'\n'*}; esac; "
            + "[ \"$ok\" = ok ] || { echo \"  跳过(校验失败) $db\"; continue; }; "
            + "adgod_meta=$(stat -c '%s %u:%g' \"$db\" 2>/dev/null); before=${adgod_meta%% *}; own=${adgod_meta#* }; "
            + "adgod_timeout 120 sqlite3 \"$db\" 'PRAGMA wal_checkpoint(TRUNCATE); VACUUM;' >/dev/null 2>&1 || continue; "
            + "adgod_post=$(stat -c '%s %u:%g' \"$db\" 2>/dev/null); after=${adgod_post%% *}; now_own=${adgod_post#* }; "
            + "if [ \"$own\" != \"$now_own\" ]; then case \"$own\" in *:*) chown \"$own\" \"$db\" 2>/dev/null;; esac; fi; "
            + "case \"$before\" in \"\"|*[!0-9]*) before=0;; esac; "
            + "case \"$after\" in \"\"|*[!0-9]*) after=0;; esac; "
            + "n=$((n+1)); [ \"$before\" -gt \"$after\" ] && b=$((b+before-after)); done; "
            + budgetNoticeSh("[ -e \"$T/stop\" ]")
            + "echo \"VACUUM $n 个数据库，释放 $b 字节\"; echo \"STAT=$n|$b\"; rm -rf \"$T\"; fi";
    }


    // ------------------------------------------------- 新增：内存整理 / 空文件夹 / 日志文件

    /** 一次性内存整理：drop_caches + am kill-all，报告前后可用内存，不常驻不压制。 */
    private static String memTrimScript(boolean est) {
        if (est) return head("内存整理") + "echo '预估：内存整理不删文件'; echo 'STAT=0|0'";
        // 第 321 轮：/proc/meminfo 两次 awk 改为 shell 内建 read 函数，去掉 2 个 awk 外进程。
        return head("内存整理")
            + "adgod_memkb() { adgod_mk=0; while read -r adgod_k adgod_v adgod_r; do [ \"$adgod_k\" = MemAvailable: ] && { adgod_mk=$adgod_v; break; }; done < /proc/meminfo 2>/dev/null; case \"$adgod_mk\" in ''|*[!0-9]*) adgod_mk=0;; esac; }; "
            + "adgod_memkb; before=$adgod_mk; "
            + "sync 2>/dev/null; echo 3 > /proc/sys/vm/drop_caches 2>/dev/null; "
            + "am kill-all >/dev/null 2>&1; sleep 1; "
            + "adgod_memkb; after=$adgod_mk; "
            + "echo \"可用内存 $((before/1024))MB -> $((after/1024))MB\"; "
            + "echo 'STAT=0|0'";
    }

    /**
     * 第 309 轮：空文件夹深度清理 worker —— 一轮只做一次 `xargs -0 -n 256 rmdir --` 批处理。
     * 第 386 轮：第一趟保护判定通过后直接管道输出 NUL 候选给 `xargs -r`（空输入不启动 rmdir），
     * 不再为每批 256 项创建/写入/回读/删除 `.eb.$$` 临时清单；第二趟仍按已不存在统计本轮
     * 删除数并把父目录写入下一轮候选表（$ADGOD_EB_NEXT，NUL 分隔，外层按轮次喂回）。
     * 保护边界（回收站/Android/相册/同步标记/根深度）不变。
     */
    private static String emptyDirWorkerSh() {
        return rmDeadlineGuardSh()
            + "adgod_edn=0; adgod_ep() { case \"$1\" in \"$ADGOD_EMPTY_ROOT\"/*/*) ;; *) return 1;; esac; "
            + "case \"$1\" in */.adgod-trash*|*/.stfolder|*/.stfolder/*|*/.trash-storage|*/.trash-storage/*"
            + "|\"$ADGOD_EMPTY_ROOT\"/Android|\"$ADGOD_EMPTY_ROOT\"/Android/*|*/DCIM*|*/Pictures*|*/Movies*|*/Music*) return 1;; esac; return 0; }; "
            + "{ trap '' PIPE; for adgod_ed in \"$@\"; do adgod_ep \"$adgod_ed\" || continue; [ -d \"$adgod_ed\" ] || continue; "
            + "printf '%s\\000' \"$adgod_ed\" || :; done; } | xargs -r -0 -n 256 rmdir -- 2>/dev/null; "
            + "for adgod_ed in \"$@\"; do adgod_ep \"$adgod_ed\" || continue; [ ! -e \"$adgod_ed\" ] || continue; "
            + "adgod_edn=$((adgod_edn+1)); adgod_ec=${adgod_ed%/*}; adgod_ep \"$adgod_ec\" || continue; "
            + "printf '%s\\000' \"$adgod_ec\" >> \"${ADGOD_EB_NEXT:-/dev/null}\" 2>/dev/null; done; "
            + "if [ \"$adgod_edn\" -gt 0 ]; then printf \"%s\\n\" \"$adgod_edn\"; fi";
    }

    /** 全存储空文件夹深度清理：多轮 rmdir 处理嵌套空目录，保护相册类目录、Android 子树与回收站。 */
    private static String emptyDirScript(boolean est) {
        // 一次 find 收集初始空目录；执行版每轮把候选整批交给 xargs rmdir（见 emptyDirWorkerSh），
        // 父目录作为下一轮候选（sort -zu 去重保持 NUL 记录），轮数受树高与 64 轮上限约束。
        String worker = est ? "" : emptyDirWorkerSh();
        // 第 366 轮：emptyDir 只用 $L2（find 输出）与 $T/stop、$T/e.next，不用 $L/$R；
        // 改用最小临时初始化，不再预建两个未使用空文件。
        return head("空文件夹深度清理")
            + tmpDirInit() + "L2=\"$T/lst2\"; " + deadlineInit(180) + "d2=0; "
            + "ADGOD_EMPTY_ROOT=" + q(SD) + "; export ADGOD_EMPTY_ROOT; "
            // 第 377 轮：worker/rmdir_list 本就保护 .stfolder 与 .trash-storage（Syncthing 标记/回收站），
            // find 也直接 prune 这两个子树，不再深入遍历后再丢弃。
            + "adgod_timeout 60 find '" + SD + "' \\( -path '*/.adgod-trash*' -o -path " + q(SD + "/Android")
            + " -o -path '*/DCIM*' -o -path '*/Pictures*' -o -path '*/Movies*' -o -path '*/Music*' "
            + "-o -path '*/.stfolder' -o -path '*/.trash-storage' \\) -prune "
            + "-o -path " + q(SD + "/*/*") + " -type d -empty -print0 2>/dev/null > \"$L2\"; "
            + (est
                ? "adgod_rmdir_list \"$L2\"; c=$ADGOD_LIST_COUNT; "
                // 第 359 轮：同 trash1，批次计数用命令替换直接累加，去掉 $T/cnt.$$ 中转文件。
                : "adgod_er=0; adgod_ecnt=0; ADGOD_EB_NEXT=\"$T/e.next\"; export ADGOD_EB_NEXT; "
                  + "while [ -s \"$L2\" ] && [ \"$adgod_er\" -lt 64 ] && [ ! -e \"$T/stop\" ]; do adgod_er=$((adgod_er+1)); : > \"$T/e.next\"; "
                  + "adgod_rout=$(ADGOD_RM_TMP=\"$T\" xargs -0 -n 256 sh -c " + q(worker) + " sh < \"$L2\" 2>/dev/null); "
                  + "for adgod_rx in $adgod_rout; do case \"$adgod_rx\" in ''|*[!0-9]*) continue;; esac; adgod_ecnt=$((adgod_ecnt+adgod_rx)); done; "
                  + "if [ -s \"$T/e.next\" ]; then LC_ALL=C sort -zu \"$T/e.next\" > \"$L2.n\" 2>/dev/null && mv -f \"$L2.n\" \"$L2\" || break; else break; fi; done; "
                  + "c=$adgod_ecnt; ")
            + "d2=$((d2+c)); "
            + budgetNoticeSh("[ -e \"$T/stop\" ]")
            + "rm -rf \"$T\"; echo \"删除空文件夹 $d2 个\"; echo \"STAT=$d2|0\"";
    }

    /** 7 天前的日志/临时/备份文件（Download + Android/data 缓存子树），通用入口只预估，删除必须走单项勾选。 */
    private static String logFilesScript() {
        String expr = "\\( -iname '*.log' -o -iname '*.tmp' -o -iname '*.bak' -o -iname '*.old' \\) -mtime +7 ! -path '*/.adgod-trash/*' -print0";
        // 第 344 轮：起始时钟存入 adgod_deadline_now，首轮/末轮预算检查复用 $adgod_an，
        // 跑过批后刷新时间；单 helper 场景省一次最终 date 外进程。
        // 第 424 轮：每批 find 输出直通 rm_list -（stdin 模式），去掉 L 清单与 scan_flush 中转。
        return head("日志/临时文件清理") + tmpDirInit() + "R=\"$T/res\"; : > \"$R\"; " + deadlineInitWithClock(180)
            + androidDataCacheBatches("-mindepth 1 -maxdepth 6 -type f " + expr,
                    "2>/dev/null | adgod_rm_list - \"$R\"", "adgod_progress_flush; ", new String[]{SD + "/Download"}, true)
            + budgetNoticeSh("[ \"$adgod_expired\" = 1 ]")
            + tailFilesAccum();
    }

    // ------------------------------------------------- 新增分析：缓存排行 / 应用占用 / 失效链接

    /**
     * 第 316/317 轮：TOP-N 选择在单次 awk 内做 N 槽插入排序（同尺寸先到先得），
     * 去掉外部 sort/head，也不再对全部条目做完整排序。
     */
    private static String topInsertAwkFn(int max) {
        return "BEGIN{nmax=" + max + "; n=0} "
            + "function adgod_put(sz, line,  j){ if(n<nmax){ n++; j=n } else { if(sz<=v[nmax]) return; j=nmax } "
            + "while(j>1 && v[j-1]<sz){ v[j]=v[j-1]; l[j]=l[j-1]; j-- } v[j]=sz; l[j]=line } ";
    }

    private static String cacheTopScan() {
        return head("应用缓存排行")
            + "echo '缓存占用 TOP30（点「处理」可勾选清理）：'; "
            + "adgod_timeout 20 find /data/data '" + SD + "/Android/data' -mindepth 2 -maxdepth 2 -type d \\( -name cache -o -name code_cache \\) -print0 2>/dev/null "
            + "| xargs -0 -n 256 timeout 20 du -sk 2>/dev/null "
            + "| awk -F'\\t' '" + topInsertAwkFn(30)
            + "$1 ~ /^[0-9]+$/ && $1+0 > 1024 { adgod_put($1+0, $0) } "
            + "END { for(i=1;i<=n;i++){ split(l[i], a, \"\\t\"); printf \"%8.1f MB  %s\\n\", v[i]/1024, a[2] } }'; "
            + "echo 'STAT=0|0'";
    }

    private static String appTopScan() {
        // 第 332 轮：两段 du 合并为一次命令，单次 awk 用 SUBSEP 二维槽位分别维护内部/外部 TOP20，
        // 输出与原两段标题+格式一致；du 2→1、awk 2→1、timeout 2→1。
        String extPrefix = SD + "/Android/data/";
        String awk = "BEGIN{nmax=20; n0=0; n1=0} "
            + "function adgod_put2(sec,kb,line,  j,n){ n=(sec==0?n0:n1); "
            +   "if(n<nmax){ n++; j=n; if(sec==0) n0=n; else n1=n } "
            +   "else { if(kb<=v[sec,nmax]) return; j=nmax } "
            +   "while(j>1 && v[sec,j-1]<kb){ v[sec,j]=v[sec,j-1]; l[sec,j]=l[sec,j-1]; j-- } "
            +   "v[sec,j]=kb; l[sec,j]=line } "
            + "$1 ~ /^[0-9]+$/ { kb=$1+0; line=$0; sub(/^[[:space:]]*[0-9]+[[:space:]]+/, \"\", line); "
            +   "sec=(index(line, \"" + extPrefix + "\")==1)?1:0; adgod_put2(sec,kb,line) } "
            + "END { printf \"== 内部数据 /data/data TOP20 ==\\n\"; "
            +   "for(i=1;i<=n0;i++) printf \"%8.1f MB  %s\\n\", v[0,i]/1024, l[0,i]; "
            +   "printf \"== 外部数据 " + SD + "/Android/data TOP20 ==\\n\"; "
            +   "for(i=1;i<=n1;i++) printf \"%8.1f MB  %s\\n\", v[1,i]/1024, l[1,i]; "
            +   "printf \"STAT=0|0\\n\" }";
        return head("应用占用排行")
            + "timeout 30 du -sk /data/data/* '" + SD + "/Android/data'/* 2>/dev/null "
            + "| awk '" + awk + "'";
    }

    private static String brokenLinkScan() {
        // 第 346 轮：计数与已显示数合并进单个 $T/state（"total shown" 一行），
        // 每个 find -exec 批次少一次文件创建/读取/写入，跨批次仍保持前 50 条显示上限。
        // 第 353 轮：不用 tmpInit 预建未使用的 L/R；$T/state 也改为首次命中时由 worker 懒创建。
        return head("失效链接扫描")
            + tmpDirInit() + deadlineInit(70)
            + "adgod_timeout 60 find '" + SD + "' " + trashPrune() + "-type l -exec sh -c " + q("ADGOD_LF='\n'; ADGOD_CR='\r'; "
                + "state=$1; shift; total=0; shown=0; "
                + "if [ -r \"$state\" ]; then read -r total shown < \"$state\" || { total=0; shown=0; }; fi; "
                + "case \"$total\" in ''|*[!0-9]*) total=0;; esac; "
                + "case \"$shown\" in ''|*[!0-9]*) shown=0;; esac; "
                + "for f in \"$@\"; do [ -e \"$f\" ] && continue; total=$((total+1)); "
                + "if [ \"$shown\" -lt 50 ]; then adgod_disp_v=$f; "
                + "adgod_disp_v=${adgod_disp_v%%\"$ADGOD_LF\"*}; adgod_disp_v=${adgod_disp_v%%\"$ADGOD_CR\"*}; "
                + "printf \"失效链接: %s\\n\" \"$adgod_disp_v\"; shown=$((shown+1)); fi; done; "
                + "printf '%s %s\\n' \"$total\" \"$shown\" > \"$state\"")
            + " sh \"$T/state\" {} + 2>/dev/null; adgod_bl_rc=$?; "
            + "n=0; if [ -r \"$T/state\" ]; then read -r n adgod_bl_shown < \"$T/state\" || n=0; fi; "
            + "case \"$n\" in ''|*[!0-9]*) n=0;; esac; "
            + budgetNoticeSh("[ \"${adgod_bl_rc:-0}\" = 124 ]")
            + "rm -rf \"$T\"; echo \"共 $n 个失效链接（点「处理」勾选删除）\"; echo \"STAT=$n|0\"";
    }

    // ------------------------------------------------- 勾选处理（扫描→勾选→删除）
    // 路径字段始终使用规范 Base64；大小、哈希排序等中间文件也不存裸路径。
    // 完成标记缺失、协议无效或 root 输出截断时，UI 必须拒绝整批候选。

    public static boolean isSelectable(String id) {
        return "apkclean".equals(id) || "oldfile".equals(id)
                || "corpse".equals(id) || "dupscan".equals(id)
                || "cachetop".equals(id) || "logfiles".equals(id)
                || "brokenlink".equals(id);
    }

    private static String selectionProtocolFunctions() {
        return "ADGOD_CR='\r'; " + base64CanonOnlyFunction() + base64DecodeFunction() + "adgod_read_var() { adgod_rv=''; { if IFS= read -r adgod_rl || [ -n \"$adgod_rl\" ]; then adgod_rv=$adgod_rl; "
            + "while IFS= read -r adgod_rl || [ -n \"$adgod_rl\" ]; do adgod_rv=\"$adgod_rv\n$adgod_rl\"; done; fi; } < \"$1\"; ADGOD_READ_RESULT=$adgod_rv; }; "
            + "adgod_b64_enc_fill() { ADGOD_B64_RESULT=''; "
            + "if [ \"${ADGOD_B64W:-0}\" = 1 ]; then adgod_encoded=$(printf '%s' \"$1\" | base64 -w 0 2>/dev/null) || return 1; "
            + "else adgod_raw=$(printf '%s' \"$1\" | base64 2>/dev/null) || return 1; adgod_encoded=''; while IFS= read -r adgod_sln || [ -n \"$adgod_sln\" ]; do adgod_sln=${adgod_sln%\"$ADGOD_CR\"}; adgod_encoded=\"$adgod_encoded$adgod_sln\"; done <<EOF\n$adgod_raw\nEOF\nfi; "
            + "ADGOD_B64_RESULT=$adgod_encoded; }; "
            + "adgod_b64_enc() { adgod_b64_enc_fill \"$1\" || return 1; printf '%s' \"$ADGOD_B64_RESULT\"; }; "
            + "adgod_path_b64() { if [ -n \"${adgod_pre_enc:-}\" ]; then ADGOD_B64_RESULT=$adgod_pre_enc; return 0; fi; adgod_b64_enc_fill \"$1\"; }; "
            + "adgod_b64_batch_open() { adgod_b64_batch_tmp=$1; shift; adgod_b64_batch_ok=0; adgod_b64_batch_fd=0; "
            + "adgod_b64_batch_in=\"$adgod_b64_batch_tmp/.b64in.$$\"; "
            + "if [ \"$#\" -gt 1 ] && [ \"${ADGOD_B64W:-0}\" = 1 ] && [ \"${ADGOD_BYTELEN:-0}\" = 1 ] && [ -n \"${ADGOD_SEL_TMP:-}\" ] && : > \"$adgod_b64_batch_in\" 2>/dev/null; then "
            +   "adgod_b64_batch_ok=1; exec 7>> \"$adgod_b64_batch_in\"; for adgod_bp in \"$@\"; do adgod_bl=${#adgod_bp}; adgod_bnul=''; "
            // 第 305 轮：补位改 NUL 字节（零位使末组高 6 位天然规范），还原只需按余数去掉末 1/2 字符补 =。
            +   "case $((adgod_bl % 3)) in 1) adgod_bnul='\\000\\000';; 2) adgod_bnul='\\000';; esac; "
            +   "printf \"%s$adgod_bnul\" \"$adgod_bp\" >&7 2>/dev/null || { adgod_b64_batch_ok=0; break; }; done; "
            +   "exec 7>&-; "
            +   "if [ \"$adgod_b64_batch_ok\" = 1 ]; then if adgod_b64_batch_raw=$(base64 -w 4 < \"$adgod_b64_batch_in\" 2>/dev/null); then exec 5<<EOF\n$adgod_b64_batch_raw\nEOF\nadgod_b64_batch_fd=1; else adgod_b64_batch_ok=0; fi; fi; "
            + "fi; }; "
            + "adgod_b64_batch_next() { adgod_pre_enc=''; "
            + "if [ \"$adgod_b64_batch_ok\" = 1 ]; then adgod_bl=${#1}; adgod_beg=$(( (adgod_bl + 2) / 3 )); adgod_beb=''; adgod_beok=1; "
            +   "while [ \"$adgod_beg\" -gt 0 ]; do IFS= read -r adgod_bg <&5 || { adgod_beok=0; break; }; [ \"${#adgod_bg}\" = 4 ] || { adgod_beok=0; break; }; adgod_beb=\"$adgod_beb$adgod_bg\"; adgod_beg=$((adgod_beg-1)); done; "
            +   "if [ \"$adgod_beok\" = 1 ] && [ \"$adgod_bl\" -gt 0 ]; then adgod_brem=$((adgod_bl % 3)); "
            +     "if [ \"$adgod_brem\" = 1 ]; then adgod_pre_enc=\"${adgod_beb%??}==\"; "
            +     "elif [ \"$adgod_brem\" = 2 ]; then adgod_pre_enc=\"${adgod_beb%?}=\"; "
            +     "else adgod_pre_enc=$adgod_beb; fi; "
            +   "else adgod_b64_batch_ok=0; fi; fi; }; "
            + "adgod_b64_batch_close() { if [ \"$adgod_b64_batch_fd\" = 1 ]; then exec 5<&-; adgod_b64_batch_fd=0; fi; rm -f \"$adgod_b64_batch_in\" 2>/dev/null; }; "
            + "adgod_emit_item() { adgod_path_b64 \"$2\" || return 1; adgod_encoded=$ADGOD_B64_RESULT; [ -n \"$adgod_encoded\" ] || return 1; printf 'ADGOD_ITEM_B64\\t%s\\t%s\\n' \"$1\" \"$adgod_encoded\"; }; "
            + "adgod_decode_item() { adgod_b64_canon \"$1\" || return 1; "
            + "ADGOD_DECODED=$(adgod_b64_dec \"$1\" /proc/self/fd/1 1) || return 1; "
            + "ADGOD_DECODED=${ADGOD_DECODED%.}; [ -n \"$ADGOD_DECODED\" ]; }; ";
    }

    private static String selectionTmpInit() {
        return "command -v base64 >/dev/null 2>&1 && command -v readlink >/dev/null 2>&1 || exit 1; "
            + base64Probe()
            + "T=$(mktemp -d /data/local/tmp/.adgod-selection.XXXXXX 2>/dev/null) || T=$(mktemp -d /tmp/.adgod-selection.XXXXXX) || exit 1; "
            + "ADGOD_SEL_TMP=\"$T\"; export ADGOD_SEL_TMP; "
            + "adgod_bl='中'; if [ \"${#adgod_bl}\" = 3 ]; then ADGOD_BYTELEN=1; else ADGOD_BYTELEN=0; fi; export ADGOD_BYTELEN; "
            + "adgod_sel_timeout() { adgod_st=$1; shift; if command -v timeout >/dev/null 2>&1; then timeout \"$adgod_st\" \"$@\"; else \"$@\"; fi; }; "
            // 第 380/382/383 轮：scanlist 既不定义/预建 $R，也不再预建 $L；所有任务 find 直接流式管道入 worker。
            + "trap 'rm -rf \"$T\"' EXIT; trap 'exit 1' HUP INT TERM; ";
    }

    /** 拆分一条候选记录：`S大小<TAB>路径`（find -printf）或裸路径（回退）：得到 $sz 与 $f。 */
    private static String selectionRecordSplit() {
        // 第 356 轮：ADGOD_REC_NOSZ=1（brokenlink 等不使用大小字段的任务）时裸路径直接 sz=0，
        // 不调用 stat；其他任务保持原逐条 stat 回退口径。
        return "adgod_rec() { case \"$1\" in S*) adgod_rs=${1#S}; sz=${adgod_rs%%\"$ADGOD_TAB\"*}; "
            + "case \"$sz\" in ''|*[!0-9]*) sz=0;; esac; f=${adgod_rs#*\"$ADGOD_TAB\"};; "
            + "*) f=$1; if [ \"${ADGOD_REC_NOSZ:-}\" = 1 ]; then sz=0; else sz=$(stat -c %s \"$f\" 2>/dev/null) || sz=0; fi; case \"$sz\" in ''|*[!0-9]*) sz=0;; esac;; esac; }; ";
    }

    /** prelude 已定义 adgod_pf 时直接复用，避免 deleteSelectedScript 重复定义。 */
    private static String ensureSizeProbe() {
        return "command -v adgod_pf >/dev/null 2>&1 || { " + findPrintfProbeFunction() + "}; ";
    }

    private static String selectionPathGuard() {
        return "adgod_selection_realpath() { ADGOD_REAL=$(readlink -f \"$1\" 2>/dev/null && printf '.') || return 1; ADGOD_REAL=${ADGOD_REAL%.}; ADGOD_REAL=${ADGOD_REAL%?}; [ -n \"$ADGOD_REAL\" ]; }; adgod_selection_safe() { adgod_f=$1; adgod_root=$2; adgod_root_real=$3; adgod_link=$4; case \"$adgod_f\" in \"$adgod_root\"/*) ;; *) return 1;; esac; [ -n \"$adgod_root_real\" ] || return 1; adgod_expected=\"$adgod_root_real/${adgod_f#\"$adgod_root\"/}\"; if [ \"$adgod_link\" = 1 ]; then adgod_selection_realpath \"${adgod_f%/*}\" || return 1; [ \"$ADGOD_REAL\" = \"${adgod_expected%/*}\" ]; return; fi; if [ -L \"$adgod_f\" ]; then adgod_selection_realpath \"$adgod_f\" || return 1; [ \"$ADGOD_REAL\" = \"$adgod_expected\" ]; return; fi; adgod_sdir=${adgod_f%/*}; if [ \"${ADGOD_SDIR-__adgod_none__}\" != \"$adgod_sdir\" ]; then ADGOD_SDIR=$adgod_sdir; ADGOD_SDIR_OK=0; if adgod_selection_realpath \"$adgod_sdir\"; then ADGOD_SDIR_REAL=$ADGOD_REAL; ADGOD_SDIR_OK=1; fi; fi; [ \"$ADGOD_SDIR_OK\" = 1 ] || return 1; [ \"$ADGOD_SDIR_REAL/${adgod_f##*/}\" = \"$adgod_expected\" ]; }; ";
    }

    /** 拒绝空段、. / .. 与回收站路径段，不切分整条路径。 */
    private static boolean hasUnsafeSelectionSegment(String path) {
        int len = path.length();
        int start = 1;
        while (start <= len) {
            int end = path.indexOf('/', start);
            if (end < 0) end = len;
            int segLen = end - start;
            if (segLen == 0) return true;
            if (segLen == 1 && path.charAt(start) == '.') return true;
            if (segLen == 2 && path.charAt(start) == '.' && path.charAt(start + 1) == '.') return true;
            if (segLen == 12 && path.startsWith(".adgod-trash", start)) return true;
            if (end == len) break;
            start = end + 1;
        }
        return false;
    }

    /** 包名形态：[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+。 */
    private static boolean isPackageLike(String s, int end) {
        if (end <= 0) return false;
        boolean dot = false, seg = false;
        for (int i = 0; i < end; i++) {
            char c = s.charAt(i);
            if (c == '.') {
                if (!seg) return false;
                dot = true;
                seg = false;
            } else if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z')
                    || (c >= '0' && c <= '9') || c == '_') {
                seg = true;
            } else {
                return false;
            }
        }
        return dot && seg;
    }

    private static boolean isCacheTopRelative(String rel) {
        int slash = rel.indexOf('/');
        if (slash <= 0 || !isPackageLike(rel, slash)) return false;
        int tailStart = slash + 1;
        int tailLen = rel.length() - tailStart;
        return (tailLen == 5 && rel.regionMatches(tailStart, "cache", 0, 5))
                || (tailLen == 10 && rel.regionMatches(tailStart, "code_cache", 0, 10));
    }

    /** path 必须严格位于 root 之下（分隔符为 '/'）；避免每候选拼接 root + "/"。 */
    private static boolean pathUnderRoot(String path, String root) {
        return path.length() > root.length() && path.startsWith(root)
                && path.charAt(root.length()) == '/';
    }

    /** 规则根必须在扫描和删除两端相同；拒绝路径别名、目录根和回收站。 */
    private static String selectionRoot(String id, String path) {
        if (!isSelectable(id) || path == null || !path.startsWith("/")
                || path.indexOf('\0') >= 0 || path.contains("//") || path.endsWith("/")
                || hasUnsafeSelectionSegment(path)) return null;
        if ("apkclean".equals(id)) {
            return pathUnderRoot(path, SD + "/Download") ? SD + "/Download" : null;
        }
        if ("oldfile".equals(id)) {
            if (pathUnderRoot(path, SD + "/Download")) return SD + "/Download";
            if (pathUnderRoot(path, SD + "/DCIM/Screenshots")) return SD + "/DCIM/Screenshots";
            if (pathUnderRoot(path, SD + "/Pictures/Screenshots")) return SD + "/Pictures/Screenshots";
            return null;
        }
        if ("logfiles".equals(id)) {
            if (pathUnderRoot(path, SD + "/Download")) return SD + "/Download";
            if (pathUnderRoot(path, SD + "/Android/data")) return SD + "/Android/data";
            return null;
        }
        if ("corpse".equals(id)) {
            String root;
            if (pathUnderRoot(path, SD + "/Android/data")) root = SD + "/Android/data";
            else if (pathUnderRoot(path, SD + "/Android/obb")) root = SD + "/Android/obb";
            else if (pathUnderRoot(path, "/data/data")) root = "/data/data";
            else return null;
            String relative = path.substring(root.length() + 1);
            return isPackageLike(relative, relative.length()) ? root : null;
        }
        if ("cachetop".equals(id)) {
            String root;
            if (pathUnderRoot(path, "/data/data")) root = "/data/data";
            else if (pathUnderRoot(path, SD + "/Android/data")) root = SD + "/Android/data";
            else return null;
            String relative = path.substring(root.length() + 1);
            return isCacheTopRelative(relative) ? root : null;
        }
        return pathUnderRoot(path, SD) ? SD : null;
    }

    public static boolean isSelectionPathAllowed(String id, String path) {
        return selectionRoot(id, path) != null;
    }

    /**
     * 第 382 轮：勾选扫描候选 find 直接写 stdout（由调用方管道入 worker），不再落盘 $L 中转；
     * find 失败写 $T/ff 标记后退出上游子壳，管道结束后由调用方统一校验并 exit 1。
     */
    private static String selectionFind(String root, String predicate) {
        return "if [ -d " + q(root) + " ]; then "
                + "if adgod_pf; then find " + q(root) + " " + trashPrune() + "\\( " + predicate + " \\) -printf 'S%s\\t%p\\0' 2>/dev/null || { : > \"$T/ff\"; exit 1; }; "
                + "else find " + q(root) + " " + trashPrune() + "\\( " + predicate + " \\) -print0 2>/dev/null || { : > \"$T/ff\"; exit 1; }; fi; fi; ";
    }

    /** 第 356 轮：不需要大小字段的勾选扫描直接 -print0，跳过 adgod_pf 探测与 S 前缀记录。 */
    private static String selectionFindBare(String root, String predicate) {
        return "if [ -d " + q(root) + " ]; then find " + q(root) + " " + trashPrune() + "\\( " + predicate + " \\) -print0 2>/dev/null || { : > \"$T/ff\"; exit 1; }; fi; ";
    }

    /**
     * 第 322 轮：同谓词的多个勾选根合并为一次 find（只传入存在的目录），
     * 去掉逐根 find 外进程；缺失根按旧选择跳过而不报错。
     */
    private static String selectionFindAny(String[] roots, String predicate) {
        StringBuilder sb = new StringBuilder("set --; for adgod_sfr in ");
        for (String r : roots) sb.append(q(r)).append(' ');
        sb.append("; do [ -d \"$adgod_sfr\" ] && set -- \"$@\" \"$adgod_sfr\"; done; ")
          .append("if [ \"$#\" -gt 0 ]; then ")
          .append("if adgod_pf; then find \"$@\" ").append(trashPrune()).append("\\( ").append(predicate).append(" \\)")
          .append(" -printf 'S%s\\t%p\\0' 2>/dev/null || { : > \"$T/ff\"; exit 1; }; ")
          .append("else find \"$@\" ").append(trashPrune()).append("\\( ").append(predicate).append(" \\)")
          .append(" -print0 2>/dev/null || { : > \"$T/ff\"; exit 1; }; fi; fi; ");
        return sb.toString();
    }

    /**
     * 勾选扫描版 Android/data 缓存子树：只枚举一级应用目录下的 cache/code_cache/files/cache，
     * 每 64 根一批带超时 find，输出格式与 selectionFind 一致（支持 -printf 时自带大小）。
     * 避免整棵 Android/data 的 -path 全树遍历在大存储/FUSE 上卡死。
     */
    private static String selectionAndroidDataCacheScan(String predicate) {
        return selectionAndroidDataCacheScan(predicate, null);
    }

    /** 第 336 轮：可先把同谓词静态根（logfiles 的 Download）放入同一批根，与缓存目录合并为一次 find。 */
    private static String selectionAndroidDataCacheScan(String predicate, String preRoot) {
        // 第 383 轮：批次 find 直接写 stdout 流式喂给管道 worker，不再经 $L 落盘；失败写 $T/ff 标记。
        String pfTail = " ! -path '*/.adgod-trash' ! -path '*/.adgod-trash/*' -printf 'S%s\\t%p\\0' 2>/dev/null || { : > \"$T/ff\"; exit 1; }; ";
        String bareTail = " ! -path '*/.adgod-trash' ! -path '*/.adgod-trash/*' -print0 2>/dev/null || { : > \"$T/ff\"; exit 1; }; ";
        String tail = " find \"$@\" " + predicate;
        String pre = preRoot == null ? "" : "[ -d " + q(preRoot) + " ] && set -- \"$@\" " + q(preRoot) + "; ";
        return "adgod_pf_ok=0; if adgod_pf; then adgod_pf_ok=1; fi; set --; " + pre
            + "for adgod_ad in " + q(SD + "/Android/data") + "/*; do "
            + "[ -d \"$adgod_ad\" ] && [ ! -L \"$adgod_ad\" ] || continue; "
            + "for adgod_ac in \"$adgod_ad/cache\" \"$adgod_ad/code_cache\" \"$adgod_ad/files/cache\"; do "
            + "[ -d \"$adgod_ac\" ] && [ ! -L \"$adgod_ac\" ] || continue; "
            + "set -- \"$@\" \"$adgod_ac\"; "
            + "if [ \"$#\" -ge 64 ]; then if [ \"$adgod_pf_ok\" = 1 ]; then adgod_sel_timeout 10" + tail + pfTail
            + "else adgod_sel_timeout 10" + tail + bareTail + "fi; set --; fi; "
            + "done; done; "
            + "if [ \"$#\" -gt 0 ]; then if [ \"$adgod_pf_ok\" = 1 ]; then adgod_sel_timeout 10" + tail + pfTail
            + "else adgod_sel_timeout 10" + tail + bareTail + "fi; fi; ";
    }

    /**
     * 勾选协议函数库入口：协议函数体只内嵌一份，写入本次临时目录的 .selib 文件，
     * 顶层 shell 与各个 xargs worker 都 source 该文件，不再为每个 worker 重复内嵌（约 7KB）。
     */
    private static String selectionLibPrelude() {
        return "adgod_sel_src=" + q(selectionProtocolFunctions()) + "; "
            + "ADGOD_SEL_LIB=\"$T/.selib\"; "
            + "printf '%s\\n' \"$adgod_sel_src\" > \"$ADGOD_SEL_LIB\" 2>/dev/null || { echo '勾选函数库写入失败' >&2; exit 1; }; "
            + "unset adgod_sel_src; export ADGOD_SEL_LIB; "
            + ". \"$ADGOD_SEL_LIB\" 2>/dev/null || { echo '勾选函数库加载失败' >&2; exit 1; }; ";
    }

    /** 逐记录处理候选（NUL 分隔，路径中的 TAB/换行不拆记录）；body 里可用 $f 与 $sz。 */
    private static String selectionWorker(String body) {
        return selectionWorker(body, null, false);
    }

    /** failCmd 非空时 worker 失败改为执行该分支（用于管道中写失败标记，避免丢退出码）。 */
    private static String selectionWorker(String body, String failCmd) {
        return selectionWorker(body, failCmd, false);
    }

    /** 第 382 轮：管道版本不重定向 `< "$L"`，直接消费上游 find 的标准输出。 */
    private static String selectionWorkerPiped(String body) {
        return selectionWorker(body, null, true);
    }

    /** 第 382 轮：管道版本 worker，failCmd 标记失败供多级管道末段校验。 */
    private static String selectionWorkerPiped(String body, String failCmd) {
        return selectionWorker(body, failCmd, true);
    }

    private static String selectionWorker(String body, String failCmd, boolean piped) {
        // 不支持 find -printf 的设备走裸路径兜底：先对整批裸记录做一次 xargs stat -c %s --，
        // 行数与裸记录数对齐时按顺序消费，否则回退逐记录 stat（与原口径一致）。
        return "xargs -0 -n 256 sh -c " + q(". \"$ADGOD_SEL_LIB\" 2>/dev/null || exit 1; " + selectionRecordSplit()
                + "adgod_rec_open=0; adgod_rec_n=0; adgod_rec_base=\"${ADGOD_SEL_TMP:-}/.sel.$$\"; adgod_pre_enc=''; adgod_enc_on=0; adgod_enc_fd=0; adgod_enc_wfd=0; "
                + "adgod_enc_in=\"$adgod_rec_base.b64in\"; "
                + "if [ -n \"${ADGOD_SEL_TMP:-}\" ] && [ \"$#\" -gt 1 ] && [ \"${ADGOD_B64W:-0}\" = 1 ] && [ \"${ADGOD_BYTELEN:-0}\" = 1 ] "
                +   "&& : > \"$adgod_enc_in\" 2>/dev/null; then exec 6>> \"$adgod_enc_in\"; adgod_enc_wfd=1; adgod_enc_on=1; fi; "
                + "if [ -n \"${ADGOD_SEL_TMP:-}\" ]; then adgod_rec_bare=\"$adgod_rec_base.bare\"; adgod_rec_bok=1; if [ \"${ADGOD_REC_NOSZ:-}\" = 1 ]; then adgod_rec_bok=0; fi; adgod_rec_fd=0; "
                +   "for adgod_record in \"$@\"; do "
                +     "case \"$adgod_record\" in S*) adgod_rp=${adgod_record#S}; adgod_rp=${adgod_rp#*\"$ADGOD_TAB\"};; "
                +     "*) adgod_rp=$adgod_record; if [ \"$adgod_rec_bok\" = 1 ]; then "
                +       "if [ \"$adgod_rec_n\" = 0 ]; then if : > \"$adgod_rec_bare\" 2>/dev/null && exec 7>> \"$adgod_rec_bare\"; then adgod_rec_fd=1; else adgod_rec_bok=0; fi; fi; "
                +       "if [ \"$adgod_rec_bok\" = 1 ] && printf '%s\\0' \"$adgod_record\" >&7 2>/dev/null; then adgod_rec_n=$((adgod_rec_n+1)); else adgod_rec_bok=0; fi; fi;; esac; "
                +     "if [ \"$adgod_enc_on\" = 1 ]; then adgod_l=${#adgod_rp}; adgod_rnul=''; "
                +       "case $((adgod_l % 3)) in 1) adgod_rnul='\\000\\000';; 2) adgod_rnul='\\000';; esac; "
                +       "printf \"%s$adgod_rnul\" \"$adgod_rp\" >&6 2>/dev/null || adgod_enc_on=0; "
                +     "fi; done; "
                +   "if [ \"$adgod_enc_wfd\" = 1 ]; then exec 6>&-; adgod_enc_wfd=0; fi; "
                +   "if [ \"$adgod_rec_fd\" = 1 ]; then exec 7>&-; adgod_rec_fd=0; fi; "
                +   "if [ \"$adgod_rec_n\" -gt 0 ] && [ \"$adgod_rec_bok\" = 1 ]; then adgod_rec_sz=$(xargs -0 -n 256 stat -c %s -- < \"$adgod_rec_bare\" 2>/dev/null); "
                +     "adgod_rec_ln=0; if [ -n \"$adgod_rec_sz\" ]; then while IFS= read -r adgod_szline || [ -n \"$adgod_szline\" ]; do adgod_rec_ln=$((adgod_rec_ln+1)); done <<EOF\n$adgod_rec_sz\nEOF\nfi; "
                +     "if [ \"$adgod_rec_ln\" = \"$adgod_rec_n\" ]; then exec 3<<EOF\n$adgod_rec_sz\nEOF\nadgod_rec_open=1; fi; fi; fi; "
                + "if [ \"$adgod_enc_on\" = 1 ]; then "
                +   "if adgod_enc_out=$(base64 -w 4 < \"$adgod_enc_in\" 2>/dev/null); then exec 4<<EOF\n$adgod_enc_out\nEOF\nadgod_enc_fd=1; else adgod_enc_on=0; fi; "
                + "fi; "
                + "for adgod_record in \"$@\"; do "
                +   "case \"$adgod_record\" in S*) adgod_rec \"$adgod_record\";; "
                +   "*) if [ \"$adgod_rec_open\" = 1 ]; then f=$adgod_record; IFS= read -r sz <&3 || sz=''; "
                +      "case \"$sz\" in ''|*[!0-9]*) sz=0;; esac; "
                +      "else adgod_rec \"$adgod_record\"; fi;; esac; "
                +   "if [ \"$adgod_enc_on\" = 1 ]; then "
                +     "adgod_l=${#f}; adgod_eg=$(( (adgod_l + 2) / 3 )); adgod_eb=''; adgod_eok=1; "
                +     "while [ \"$adgod_eg\" -gt 0 ]; do IFS= read -r adgod_g <&4 || { adgod_eok=0; break; }; "
                +       "[ \"${#adgod_g}\" = 4 ] || { adgod_eok=0; break; }; adgod_eb=\"$adgod_eb$adgod_g\"; adgod_eg=$((adgod_eg-1)); done; "
                +     "if [ \"$adgod_eok\" = 1 ] && [ \"$adgod_l\" -gt 0 ]; then "
                +       "adgod_rem=$((adgod_l % 3)); "
                +       "if [ \"$adgod_rem\" = 1 ]; then adgod_pre_enc=\"${adgod_eb%??}==\"; "
                +       "elif [ \"$adgod_rem\" = 2 ]; then adgod_pre_enc=\"${adgod_eb%?}=\"; "
                +       "else adgod_pre_enc=$adgod_eb; fi; "
                +     "else adgod_enc_on=0; adgod_pre_enc=''; fi; "
                +   "fi; " + body + "done; "
                + "if [ \"$adgod_rec_open\" = 1 ]; then exec 3<&-; fi; "
                + "if [ \"$adgod_enc_fd\" = 1 ]; then exec 4<&-; fi; "
                + "rm -f \"$adgod_rec_base.bare\" \"$adgod_enc_in\" 2>/dev/null; ")
                + (piped ? " sh 2>/dev/null " : " sh < \"$L\" 2>/dev/null ")
                + (failCmd == null ? "|| exit 1; " : "|| { " + failCmd + "; }; ");
    }

    /** cachetop 勾选候选：每批 32 个 cache 目录一次 du -sk，行数与参数数一致才按位置消费，否则逐目录回退。 */
    /**
     * 第 300 轮：勾选候选 du 批处理 worker 骨架（cachetop / corpse 共用）—— 一批目录一次
     * du -sk，输出行数与参数个数对齐才按位消费，否则逐目录回退；每行交给 perLine（含快/回退
     * 两种变体）处理。没有目录时跳过 du，收尾关闭批编码（第 394 轮起不再写 du.$$）。
     */
    private static String duBatchBodySh(String batchLine, String fallbackLine) {
        // 第 394 轮：去掉 du.$$ 临时输出文件，du -sk 输出经命令替换存入变量，
        // 用 here-doc 在当前 shell 两遍读取（先数行对齐，再按位消费以保留批编码状态）。
        return "adgod_tmp=$1; shift; adgod_n=$#; adgod_ok=0; "
            + "adgod_b64_batch_open \"$adgod_tmp\" \"$@\"; "
            + "if [ \"$adgod_n\" -gt 0 ]; then adgod_dup=$(du -sk \"$@\" 2>/dev/null); "
            + "adgod_lines=0; if [ -n \"$adgod_dup\" ]; then while IFS= read -r adgod_ln || [ -n \"$adgod_ln\" ]; do adgod_lines=$((adgod_lines+1)); done <<EOF\n$adgod_dup\nEOF\nfi; "
            + "case \"$adgod_lines\" in ''|*[!0-9]*) adgod_lines=0;; esac; "
            + "[ \"$adgod_lines\" = \"$adgod_n\" ] && adgod_ok=1; fi; "
            + "if [ \"$adgod_ok\" = 1 ]; then "
            + "while IFS= read -r adgod_line || [ -n \"$adgod_line\" ]; do f=$1; shift; adgod_b64_batch_next \"$f\"; "
            + batchLine
            + "done <<EOF\n$adgod_dup\nEOF\n"
            + "else for f in \"$@\"; do adgod_b64_batch_next \"$f\"; usage=$(du -sk \"$f\" 2>/dev/null); sz=${usage%%[!0-9]*}; "
            + fallbackLine
            + "done; fi; "
            + "adgod_b64_batch_close; ";
    }

    private static String cacheTopBatchBody() {
        return duBatchBodySh(
            "sz=${adgod_line%%[!0-9]*}; case \"$sz\" in ''|*[!0-9]*) sz=0;; esac; "
                + "[ \"$sz\" -gt 1024 ] || continue; adgod_path_b64 \"$f\" || exit 1; e=$ADGOD_B64_RESULT; [ -n \"$e\" ] || exit 1; "
                + "printf '%s\\t%s\\n' \"$((sz*1024))\" \"$e\"; ",
            "case \"$sz\" in ''|*[!0-9]*) continue;; esac; [ \"$sz\" -gt 1024 ] || continue; "
                + "adgod_path_b64 \"$f\" || exit 1; e=$ADGOD_B64_RESULT; [ -n \"$e\" ] || exit 1; "
                + "printf '%s\\t%s\\n' \"$((sz*1024))\" \"$e\"; ");
    }

    /** corpse 勾选候选：每批 32 个残留目录一次 du -sk，行数逐项对齐失败则逐目录回退（失败目录仍报 0）。 */
    private static String corpseBatchBody() {
        return duBatchBodySh(
            "sz=${adgod_line%%[!0-9]*}; case \"$sz\" in ''|*[!0-9]*) sz=0;; esac; sz=$((sz*1024)); "
                + "adgod_emit_item \"$sz\" \"$f\" || exit 1; ",
            "case \"$sz\" in ''|*[!0-9]*) sz=0;; *) sz=$((sz*1024));; esac; "
                + "adgod_emit_item \"$sz\" \"$f\" || exit 1; ");
    }

    /** 返回完整、无歧义的当前候选；不做任何文件处理。 */
    public static String scanListScript(Context c, String id) {
        return scanListScript(c, id, new java.util.HashMap<String, String>(), true);
    }

    /**
     * ensureProbe：独立扫描脚本需要自己的 adgod_pf 定义；勾选删除脚本的前奏已提供 adgod_pf
     *（子 shell 继承函数定义），不再重复内嵌（第 289 轮）。
     */
    private static String scanListScript(Context c, String id, java.util.Map<String, String> cfgCache,
                                        boolean ensureProbe) {
        if (!isSelectable(id)) return "echo '该任务不支持勾选处理' >&2; exit 1";
        String item = "adgod_emit_item \"$sz\" \"$f\" || exit 1; ";
        String regular = "[ -f \"$f\" ] && [ ! -L \"$f\" ] || continue; " + item;
        String body;
        if ("apkclean".equals(id)) {
            body = "{ " + selectionFind(SD + "/Download", "-type f \\( -iname '*.apk' -o -iname '*.apks' -o -iname '*.xapk' \\)")
                    + " } | " + selectionWorkerPiped(regular) + "[ ! -e \"$T/ff\" ]||exit 1; ";
        } else if ("oldfile".equals(id)) {
            String config = cfg(c, "scan.md", cfgCache);
            int dlDays = valInt(config, "旧文件天数", 90), shotDays = valInt(config, "截图天数", 180);
            // 第 329 轮：Download 与两个截图根谓词不同也合并为一次 find（-path 分组 OR），
            // 缺失根仍由 selectionFindAny 过滤，只剩存在的根参与；find 总数再少 1 次。
            String oldPred = "\\( \\( -path '" + SD + "/Download/*' -type f -size +10M -mtime +" + dlDays
                    + " \\) -o \\( \\( -path '" + SD + "/DCIM/Screenshots/*' -o -path '"
                    + SD + "/Pictures/Screenshots/*' \\) -type f -mtime +" + shotDays + " \\) \\)";
            body = "{ " + selectionFindAny(new String[]{SD + "/Download", SD + "/DCIM/Screenshots",
                            SD + "/Pictures/Screenshots"}, oldPred)
                    + " } | " + selectionWorkerPiped(regular) + "[ ! -e \"$T/ff\" ]||exit 1; ";
        } else if ("corpse".equals(id)) {
            // 第 385 轮：残留目录枚举直接流式管道入 xargs worker，不再写 $T/dirs 清单；
            // pm/枚举失败写 $T/ff 标记，管道后校验退出。
            body = packageIndexSh()
                    + "{ adgod_praw=$(pm list packages --user 0 2>/dev/null); adgod_pmrc=$?; [ \"$adgod_pmrc\" = 0 ] || { : > \"$T/ff\"; exit 1; }; "
                    + "adgod_pkg_out=$(printf '%s\\n' \"$adgod_praw\" | adgod_pkg_index); adgod_pkg_set; [ \"${ADGOD_PKG_COUNT:-0}\" -ge 1 ] || { : > \"$T/ff\"; exit 1; }; installed=$ADGOD_PKGS; "
                    + "for base in '" + SD + "/Android/data' '" + SD + "/Android/obb' /data/data; do "
                    + "[ -d \"$base\" ] || continue; for f in \"$base\"/*; do [ -d \"$f\" ] && [ ! -L \"$f\" ] || continue; "
                    + "pkg=${f##*/}; case \"$pkg\" in *[!A-Za-z0-9_.]*|.*|*.|*..*) continue;; esac; "
                    + "case \"$pkg\" in *.*) ;; *) continue;; esac; "
                    + "case \"$pkg\" in android|com.android.*|com.google.android.*) continue;; esac; "
                    + "case \"$installed\" in *\"|$pkg|\"*) continue;; esac; "
                    + "printf '%s\\n' \"$f\" || { : > \"$T/ff\"; exit 1; }; done; done; } | "
                    + "xargs -n 256 sh -c "
                    + q(". \"$ADGOD_SEL_LIB\" 2>/dev/null || exit 1; " + corpseBatchBody()) + " sh \"$T\" || exit 1; "
                    + "[ ! -e \"$T/ff\" ]||exit 1; ";
        } else if ("dupscan".equals(id)) {
            int minMb = valInt(cfg(c, "scan.md", cfgCache), "重复最小MB", 1);
            // 第 379 轮：勾选版也把 worker 输出直接管道入流式分组 awk，去掉 $T/sized 临时文件；
            // worker 失败在管道子壳写 $T/candfail 标记，管道后再校验避免丢失失败状态。
            body = "{ " + selectionFind(SD, "-type f -size +" + minMb + "M")
                    + " } | { " + selectionWorkerPiped("[ -f \"$f\" ] && [ ! -L \"$f\" ] || continue; "
                        + "adgod_path_b64 \"$f\" || exit 1; e=$ADGOD_B64_RESULT; [ -n \"$e\" ] || exit 1; "
                        + "printf '%s\\t%s\\n' \"$sz\" \"$e\" || exit 1; ", ": > \"$T/cf\"; exit 1")
                    + " } | awk -v d=\"$T\" '" + dupCandidateStreamAwk() + "' || exit 1; "
                    + "[ ! -e \"$T/ff\" ]&&[ ! -e \"$T/cf\" ]||exit 1; "
                    + hashShards("$T/cand", true, "exit 1")
                    // 第 334 轮：直读 4 个 hashed 分片两遍分组（第一遍计数、第二遍跳过每组首个），去掉外部 sort。
                    + "awk -v dir=\"$T\" 'BEGIN{ for(p=1;p<=2;p++){ for(k=0;k<4;k++){ f=dir \"/hashed.\" k; while((getline line < f)>0){ split(line,a,\"\\t\"); h=a[1]; "
                    + "if(p==1){ cnt[h]++ } else if(cnt[h]>1){ if(h in seen){ printf \"ADGOD_ITEM_B64\\t%s\\t%s\\n\", a[2], a[3] } else { seen[h]=1 } } } close(f) } } }'; ";
        } else if ("logfiles".equals(id)) {
            String predicate = "-maxdepth 6 -type f \\( -iname '*.log' -o -iname '*.tmp' -o -iname '*.bak' -o -iname '*.old' \\) -mtime +7";
            body = "{ " + selectionAndroidDataCacheScan(predicate, SD + "/Download")
                    + " } | " + selectionWorkerPiped(regular) + "[ ! -e \"$T/ff\" ]||exit 1; ";
        } else if ("cachetop".equals(id)) {
            // 第 345 轮：候选 worker 输出直接管道给 TOP30 awk，去掉 $T/top 全量中转文件；
            // 第 384 轮：find 目录枚举直接流式管道入 xargs worker，去掉 $T/dirs 临时清单与二次读取；
            // xargs 任一 worker 失败时在 $T/tfail 落空标记，管道结束后仍以 exit 1 终止扫描。
            body = "{ adgod_sel_timeout 20 find /data/data '" + SD + "/Android/data' -mindepth 2 -maxdepth 2 -type d "
                    + "\\( -name cache -o -name code_cache \\) -print0 2>/dev/null; } | "
                    + "{ xargs -0 -n 256 sh -c " + q(". \"$ADGOD_SEL_LIB\" 2>/dev/null || exit 1; " + cacheTopBatchBody()) + " sh \"$T\" || : > \"$T/tfail\"; } | "
                    + "awk -F'\\t' '" + topInsertAwkFn(30)
                    + "NF >= 2 { adgod_put($1+0, $0) } "
                    + "END { for(i=1;i<=n;i++){ split(l[i], a, \"\\t\"); printf \"ADGOD_ITEM_B64\\t%s\\t%s\\n\", v[i], a[2] } }' "
                    + "|| exit 1; [ ! -e \"$T/tfail\" ] || exit 1; ";
        } else {
            // 第 356 轮：失效链接勾选扫描固定输出大小 0，直接用裸路径 find，免 adgod_pf 探测 find。
            body = "ADGOD_REC_NOSZ=1; export ADGOD_REC_NOSZ; "
                    + "{ " + selectionFindBare(SD, "-type l") + " } | "
                    + selectionWorkerPiped("[ -L \"$f\" ] && [ ! -e \"$f\" ] || continue; adgod_emit_item 0 \"$f\" || exit 1; ")
                    + "[ ! -e \"$T/ff\" ]||exit 1; ";
        }
        return selectionTmpInit() + (ensureProbe && !"brokenlink".equals(id) ? ensureSizeProbe() : "") + tabVar()
            + selectionLibPrelude() + body + "printf 'ADGOD_SCAN_DONE\\n'; ";
    }

    /** 仅处理本任务当前候选中的勾选路径；不接受旧的 dirs 布尔授权。 */
    public static String deleteSelectedScript(Context c, String id, List<String> paths) {
        return deleteSelectedScript(c, id, paths, new java.util.HashMap<String, String>());
    }

    private static String deleteSelectedScript(Context c, String id, List<String> paths, java.util.Map<String, String> cfgCache) {
        if (!isSelectable(id) || paths == null || paths.isEmpty()) return "echo '没有已授权的勾选项目' >&2; exit 1";
        boolean trash = "1".equals(val(cfg(c, "config.md", cfgCache), "回收站"));
        boolean dirs = "corpse".equals(id) || "cachetop".equals(id);
        boolean link = "brokenlink".equals(id);
        StringBuilder sb = new StringBuilder();
        sb.append(selectionPathGuard());
        sb.append("ADGOD_SELECTION_DIR=$(mktemp -d /data/local/tmp/.adgod-delete.XXXXXX 2>/dev/null) || ADGOD_SELECTION_DIR=$(mktemp -d /tmp/.adgod-delete.XXXXXX) || exit 1; ");
        sb.append("trap 'rm -rf \"$ADGOD_SELECTION_DIR\"")
                .append(trash ? "; adgod_cleanup_work" : "")
                .append("' EXIT; trap 'exit 1' HUP INT TERM; ");
        sb.append("if ( ").append(scanListScript(c, id, cfgCache, false)).append(" ) > \"$ADGOD_SELECTION_DIR/current\"; then :; else echo '候选复验失败，未处理文件' >&2; exit 1; fi; ");
        sb.append("grep -Fxq 'ADGOD_SCAN_DONE' \"$ADGOD_SELECTION_DIR/current\" || { echo '候选复验不完整' >&2; exit 1; }; ");
        sb.append("awk -F'\\t' '$1==\"ADGOD_ITEM_B64\" && NF==3 {print $3}' \"$ADGOD_SELECTION_DIR/current\" > \"$ADGOD_SELECTION_DIR/allowed\" || exit 1; n=0; b=0; i=0; adgod_selection_failed=0; ");
        if (trash) sb.append("adgod_stamp=$(date +%Y%m%d%H%M%S); ");
        java.util.Set<String> seen = new java.util.HashSet<String>();
        java.util.LinkedHashMap<String, String> rootVars = new java.util.LinkedHashMap<String, String>();
        java.util.List<String[]> entries = new java.util.ArrayList<String[]>();
        for (String path : paths) {
            String root = selectionRoot(id, path);
            if (root == null || !seen.add(path)) continue;
            entries.add(new String[]{path, root});
            if (!rootVars.containsKey(root)) {
                rootVars.put(root, "adgod_root_real_" + rootVars.size());
            }
        }
        // 同一任务根的 realpath 全批只需解析一次，避免每个勾选项重复 readlink root。
        for (java.util.Map.Entry<String, String> e : rootVars.entrySet()) {
            sb.append("adgod_selection_realpath ").append(q(e.getKey())).append(" && ")
                    .append(e.getValue()).append("=$ADGOD_REAL || ")
                    .append(e.getValue()).append("=''; ");
        }
        // 勾选编码与 allowed 编入一次 awk 生成逐项命中标记，避免每项一次 grep 或长串 case 扫描。
        if (!entries.isEmpty()) {
            sb.append("printf '%s\\n'");
            for (String[] entry : entries) {
                String encodedChosen = android.util.Base64.encodeToString(
                        entry[0].getBytes(java.nio.charset.StandardCharsets.UTF_8), android.util.Base64.NO_WRAP);
                sb.append(' ').append(q(encodedChosen));
            }
            sb.append(" > \"$ADGOD_SELECTION_DIR/chosen\" || exit 1; ");
            sb.append("awk 'FILENAME==ARGV[1]{a[$0]=1;next}{print (($0 in a)?1:0)}' \"$ADGOD_SELECTION_DIR/allowed\" \"$ADGOD_SELECTION_DIR/chosen\" > \"$ADGOD_SELECTION_DIR/hits\" || exit 1; ");
            sb.append("exec 4< \"$ADGOD_SELECTION_DIR/hits\" || exit 1; ");
        }
        boolean batchStat = !trash && !dirs && !link;
        boolean batchDu = !trash && dirs;
        boolean batchSize = batchStat || batchDu;
        String batchRmCmd = dirs ? "rm -rf" : "rm -f";
        if (batchSize && !entries.isEmpty()) {
            // 非回收站勾选删除：先用 xargs 批量取大小（普通文件 stat -c %s、目录 du -sk），
            // 行数对齐才逐项消费，否则回退逐项命令，保持字节统计与错误口径不变。
            // 合格路径同时写入 NUL 清单，循环结束后整批一次 xargs rm，再按记录复核回退。
            sb.append("adgod_rmb=0; adgod_rmfile=\"$ADGOD_SELECTION_DIR/rmlist\"; if : > \"$adgod_rmfile\" 2>/dev/null; then exec 6>> \"$adgod_rmfile\"; adgod_rmb=1; fi; ");
            sb.append("adgod_sfile=\"$ADGOD_SELECTION_DIR/stats\"; adgod_sraw=''; adgod_sok=0; adgod_sfd=0; adgod_sn=1; ");
            sb.append("if : > \"$adgod_sfile\" 2>/dev/null; then ");
            sb.append("printf '%s\\000'");
            for (String[] entry : entries) {
                sb.append(' ').append(q(entry[0]));
            }
            sb.append(" > \"$adgod_sfile\" 2>/dev/null || adgod_sn=0; ");
            sb.append("if [ \"$adgod_sn\" = 1 ]; then ");
            // 第 411 轮：去掉 stats.out 临时文件；xargs stat/du 输出存变量，here-doc 数行后注入 FD7。
            if (batchDu) sb.append("adgod_sraw=$(xargs -0 -n 256 du -sk -- < \"$adgod_sfile\" 2>/dev/null); ");
            else sb.append("adgod_sraw=$(xargs -0 -n 256 stat -c %s -- < \"$adgod_sfile\" 2>/dev/null); ");
            sb.append("adgod_sl=0; if [ -n \"$adgod_sraw\" ]; then while IFS= read -r adgod_srl || [ -n \"$adgod_srl\" ]; do adgod_sl=$((adgod_sl+1)); done <<EOF\n$adgod_sraw\nEOF\nfi; ");
            sb.append("if [ \"$adgod_sl\" = ").append(entries.size()).append(" ]; then exec 7<<EOF\n$adgod_sraw\nEOF\nadgod_sok=1; adgod_sfd=1; fi; fi; fi; ");
        }
        if (trash && !entries.isEmpty()) {
            sb.append("adgod_lock_index || exit 1; adgod_index_append_open || { adgod_unlock_index; exit 1; }; ");
            // 勾选回收站批量编码目标路径：一次 base64 -w 4 生成整批 dest 的 Base64，
            // 逐项只做纯 shell 分组/补位，避免每个文件再起一次 base64 子进程。
            sb.append("adgod_dbatch=0; adgod_dfd=0; ");
            sb.append("if [ \"${ADGOD_B64W:-0}\" = 1 ]; then ");
            sb.append("adgod_din=\"$ADGOD_SELECTION_DIR/dest.in\"; ");
            sb.append("adgod_di=0; adgod_dgroups=0; adgod_dprep=1; ");
            sb.append("if : > \"$adgod_din\" 2>/dev/null; then exec 6>> \"$adgod_din\"; ");
            sb.append("while [ \"$adgod_di\" -lt ").append(entries.size()).append(" ]; do ");
            sb.append("adgod_di=$((adgod_di+1)); adgod_tbd=\"$ADGOD_TRASH_DIR/${adgod_stamp}_$$_${adgod_di}\"; ");
            sb.append("adgod_tbl=${#adgod_tbd}; adgod_tbpad=$(( (3 - adgod_tbl % 3) % 3 )); adgod_tbnu=''; [ \"$adgod_tbpad\" = 0 ] || { adgod_tbnu='\\000'; [ \"$adgod_tbpad\" = 1 ] || adgod_tbnu='\\000\\000'; }; ");
            sb.append("adgod_dgroups=$((adgod_dgroups + (adgod_tbl + adgod_tbpad) / 3)); ");
            sb.append("printf \"%s$adgod_tbnu\" \"$adgod_tbd\" >&6 2>/dev/null || { adgod_dprep=0; break; }; ");
            sb.append("done; exec 6>&-; ");
            // 第 410 轮：去掉 dest.raw 临时文件；base64 -w 4 输出存变量，here-doc 数行后注入 FD5。
            sb.append("if [ \"$adgod_dprep\" = 1 ] && adgod_draw=$(base64 -w 4 < \"$adgod_din\" 2>/dev/null); then ");
            sb.append("adgod_ln=0; if [ -n \"$adgod_draw\" ]; then while IFS= read -r adgod_drl || [ -n \"$adgod_drl\" ]; do adgod_ln=$((adgod_ln+1)); done <<EOF\n$adgod_draw\nEOF\nfi; ");
            sb.append("if [ \"$adgod_ln\" = \"$adgod_dgroups\" ]; then exec 5<<EOF\n$adgod_draw\nEOF\nadgod_dfd=1; adgod_dbatch=1; fi; ");
            sb.append("fi; fi; fi; ");
        }
        if (batchSize && !entries.isEmpty()) {
            sb.append("adgod_meta=\"$ADGOD_SELECTION_DIR/meta\"; adgod_meta_n=0; if [ \"$adgod_rmb\" = 1 ]; then if : > \"$adgod_meta\" 2>/dev/null && exec 3>> \"$adgod_meta\"; then :; else adgod_rmb=0; exec 6>&-; fi; fi; ");
            sb.append(base64DecodeFunction());
            sb.append("adgod_read_var() { adgod_rv=''; { if IFS= read -r adgod_rl || [ -n \"$adgod_rl\" ]; then adgod_rv=$adgod_rl; while IFS= read -r adgod_rl || [ -n \"$adgod_rl\" ]; do adgod_rv=\"$adgod_rv\\n$adgod_rl\"; done; fi; } < \"$1\"; ADGOD_READ_RESULT=$adgod_rv; }; ");
        }
        // 逐项逻辑只生成一份函数体，勾选项只做数据赋值 + 函数调用，脚本体积不随条目线性膨胀。
        sb.append("adgod_sname() { adgod_name=$1; adgod_name=${adgod_name%%\"$ADGOD_LF\"*}; adgod_name=${adgod_name%%\"$ADGOD_CR\"*}; }; ");
        sb.append("adgod_del_item() { adgod_sname \"$f\"; ");
        if (batchSize) sb.append("adgod_bsz=''; if [ \"$adgod_sok\" = 1 ]; then IFS= read -r adgod_bsz <&7 || { adgod_bsz=''; adgod_sok=0; }; fi; ");
        sb.append("adgod_hit=0; IFS= read -r adgod_hit <&4 || adgod_hit=0; ");
        sb.append("if [ \"$adgod_hit\" = 1 ] && adgod_selection_safe \"$f\" \"$adgod_eroot\" \"$adgod_ereal\" ")
                .append(link ? "1" : "0").append("; then ");
        sb.append(link ? "if [ -L \"$f\" ] && [ ! -e \"$f\" ]; then "
                : dirs ? "if [ -d \"$f\" ] && [ ! -L \"$f\" ]; then "
                : "if [ -f \"$f\" ] && [ ! -L \"$f\" ]; then ");
        if (trash) {
            // 回收站模式 STAT 字节数不计入（只计项数），省掉逐项 stat/du。
            sb.append("i=$((i+1)); dest=\"$ADGOD_TRASH_DIR/${adgod_stamp}_$$_${i}\"; adgod_db64=''; ");
            sb.append("if [ \"$adgod_dbatch\" = 1 ]; then adgod_dl=${#dest}; adgod_dg=$(( (adgod_dl + 2) / 3 )); adgod_de=''; adgod_dok=1; ");
            sb.append("while [ \"$adgod_dg\" -gt 0 ]; do IFS= read -r adgod_bg <&5 || { adgod_dok=0; break; }; [ \"${#adgod_bg}\" = 4 ] || { adgod_dok=0; break; }; adgod_de=\"$adgod_de$adgod_bg\"; adgod_dg=$((adgod_dg-1)); done; ");
            sb.append("if [ \"$adgod_dok\" = 1 ] && [ \"$adgod_dl\" -gt 0 ]; then adgod_drem=$((adgod_dl % 3)); ");
            sb.append("if [ \"$adgod_drem\" = 1 ]; then adgod_db64=\"${adgod_de%??}==\"; ");
            sb.append("elif [ \"$adgod_drem\" = 2 ]; then adgod_db64=\"${adgod_de%?}=\"; ");
            sb.append("else adgod_db64=$adgod_de; fi; else adgod_dbatch=0; fi; fi; ");
            sb.append("adgod_moved=0; if [ -n \"$adgod_db64\" ]; then if adgod_trash_move_locked_b64 \"$f\" \"$dest\" \"$adgod_db64\" \"$e\"; then adgod_moved=1; fi; ");
            sb.append("else if adgod_trash_move_locked \"$f\" \"$dest\"; then adgod_moved=1; fi; fi; ");
            sb.append("if [ \"$adgod_moved\" = 1 ]; then n=$((n+1)); printf '已移入回收站 %s\\n' \"$adgod_name\"; else adgod_selection_failed=1; printf '移入回收站失败 %s\\n' \"$adgod_name\" >&2; fi; ");
        } else if (batchSize) {
            if (batchDu) {
                sb.append("if [ \"$adgod_sok\" = 1 ]; then usage=$adgod_bsz; sz=${usage%%[!0-9]*}; case \"$sz\" in ''|*[!0-9]*) sz=0;; esac; sz=$((sz*1024)); ")
                        .append("else usage=$(du -sk \"$f\" 2>/dev/null); sz=${usage%%[!0-9]*}; case \"$sz\" in ''|*[!0-9]*) sz=0;; esac; sz=$((sz*1024)); fi; ");
            } else {
                sb.append("if [ \"$adgod_sok\" = 1 ]; then sz=$adgod_bsz; case \"$sz\" in ''|*[!0-9]*) sz=0;; esac; ")
                        .append("else sz=$(stat -c %s \"$f\" 2>/dev/null); case \"$sz\" in ''|*[!0-9]*) sz=0;; esac; fi; ");
            }
            // 合格路径写入 NUL 清单并记入元数据（编码路径/大小/显示名），整批 xargs rm 后再按元数据验证输出。
            sb.append("if [ \"$adgod_rmb\" = 1 ] && printf '%s\\000' \"$f\" >&6 2>/dev/null && printf '%s\\t%s\\t%s\\n' \"$e\" \"$sz\" \"$adgod_name\" >&3 2>/dev/null; then adgod_meta_n=$((adgod_meta_n+1)); ")
                    .append("else if ").append(batchRmCmd).append(" \"$f\" 2>/dev/null && [ ! -e \"$f\" ] && [ ! -L \"$f\" ]; then ")
                    .append("n=$((n+1)); b=$((b+sz)); printf '已删除 %s\\n' \"$adgod_name\"; ")
                    .append("else adgod_selection_failed=1; printf '删除失败 %s\\n' \"$adgod_name\" >&2; fi; fi; ");
        } else {
            sb.append("sz=$(stat -c %s \"$f\" 2>/dev/null); case \"$sz\" in ''|*[!0-9]*) sz=0;; esac; ");
            sb.append("if rm -f \"$f\" 2>/dev/null && [ ! -e \"$f\" ] && [ ! -L \"$f\" ]; then ");
            sb.append("n=$((n+1)); b=$((b+sz)); printf '已删除 %s\\n' \"$adgod_name\"; else adgod_selection_failed=1; printf '删除失败 %s\\n' \"$adgod_name\" >&2; fi; ");
        }
        sb.append("fi; else printf '跳过不再匹配或越界的候选 %s\\n' \"$adgod_name\" >&2; fi; }; ");
        if (!entries.isEmpty()) {
            for (String[] entry : entries) {
                String path = entry[0], root = entry[1];
                String encoded = android.util.Base64.encodeToString(path.getBytes(java.nio.charset.StandardCharsets.UTF_8), android.util.Base64.NO_WRAP);
                sb.append("f=").append(q(path)).append("; e=").append(q(encoded))
                        .append("; adgod_eroot=").append(q(root))
                        .append("; adgod_ereal=$").append(rootVars.get(root))
                        .append("; adgod_del_item; ");
            }
            sb.append("exec 4<&-; ");
        }
        if (batchSize && !entries.isEmpty()) {
            sb.append("if [ \"$adgod_rmb\" = 1 ]; then exec 3>&-; exec 6>&-; fi; ");
            if (dirs) sb.append("if [ \"$adgod_rmb\" = 1 ] && [ -s \"$adgod_rmfile\" ]; then xargs -0 -n 256 rm -rf -- < \"$adgod_rmfile\" 2>/dev/null; fi; ");
            else sb.append("if [ \"$adgod_rmb\" = 1 ] && [ -s \"$adgod_rmfile\" ]; then xargs -0 -n 256 rm -f -- < \"$adgod_rmfile\" 2>/dev/null; fi; ");
            // 验证阶段：批量检查/补删 rmlist 中的路径得到逐行 0/1 结果，再与元数据按序配对；
            // 结果行数不对齐时（罕见）才逐条解码复核。
            sb.append("if [ -s \"$adgod_rmfile\" ] && [ -s \"$adgod_meta\" ]; then ");
            sb.append("adgod_rraw=$(xargs -0 -n 256 sh -c ").append(q("for adgod_rf do if [ ! -e \"$adgod_rf\" ] && [ ! -L \"$adgod_rf\" ]; then printf \"1\\n\"; elif " + batchRmCmd + " -- \"$adgod_rf\" 2>/dev/null && [ ! -e \"$adgod_rf\" ] && [ ! -L \"$adgod_rf\" ]; then printf \"1\\n\"; else printf \"0\\n\"; fi; done")).append(" sh < \"$adgod_rmfile\" 2>/dev/null); ");
            sb.append("adgod_rn=0; if [ -n \"$adgod_rraw\" ]; then while IFS= read -r adgod_rrl || [ -n \"$adgod_rrl\" ]; do adgod_rn=$((adgod_rn+1)); done <<EOF\n$adgod_rraw\nEOF\nfi; ");
            sb.append("if [ \"$adgod_rn\" = \"$adgod_meta_n\" ]; then exec 7<<EOF\n$adgod_rraw\nEOF\n");
            sb.append("while IFS= read -r adgod_line || [ -n \"$adgod_line\" ]; do IFS= read -r adgod_rf <&7 || adgod_rf=0; ");
            sb.append("adgod_rest=${adgod_line#*\"$ADGOD_TAB\"}; adgod_msz=${adgod_rest%%\"$ADGOD_TAB\"*}; adgod_name=${adgod_rest#*\"$ADGOD_TAB\"}; ");
            sb.append("case \"$adgod_msz\" in ''|*[!0-9]*) adgod_msz=0;; esac; ");
            sb.append("if [ \"$adgod_rf\" = 1 ]; then n=$((n+1)); b=$((b+adgod_msz)); printf '已删除 %s\\n' \"$adgod_name\"; else adgod_selection_failed=1; printf '删除失败 %s\\n' \"$adgod_name\" >&2; fi; ");
            sb.append("done < \"$adgod_meta\"; exec 7<&-; ");
            sb.append("else ");
            sb.append("while IFS= read -r adgod_line || [ -n \"$adgod_line\" ]; do ");
            sb.append("adgod_b64=${adgod_line%%\"$ADGOD_TAB\"*}; adgod_rest=${adgod_line#*\"$ADGOD_TAB\"}; adgod_msz=${adgod_rest%%\"$ADGOD_TAB\"*}; adgod_name=${adgod_rest#*\"$ADGOD_TAB\"}; ");
            sb.append("case \"$adgod_msz\" in ''|*[!0-9]*) adgod_msz=0;; esac; ");
            sb.append("adgod_fpath=''; if adgod_b64_dec \"$adgod_b64\" \"$ADGOD_SELECTION_DIR/dec\" 1; then adgod_read_var \"$ADGOD_SELECTION_DIR/dec\"; adgod_fpath=${ADGOD_READ_RESULT%.}; fi; ");
            sb.append("if [ -n \"$adgod_fpath\" ] && [ ! -e \"$adgod_fpath\" ] && [ ! -L \"$adgod_fpath\" ]; then n=$((n+1)); b=$((b+adgod_msz)); printf '已删除 %s\\n' \"$adgod_name\"; ")
                    .append("elif [ -n \"$adgod_fpath\" ] && ").append(batchRmCmd).append(" -- \"$adgod_fpath\" 2>/dev/null && [ ! -e \"$adgod_fpath\" ] && [ ! -L \"$adgod_fpath\" ]; then n=$((n+1)); b=$((b+adgod_msz)); printf '已删除 %s\\n' \"$adgod_name\"; ")
                    .append("else adgod_selection_failed=1; printf '删除失败 %s\\n' \"$adgod_name\" >&2; fi; ");
            sb.append("done < \"$adgod_meta\"; ");
            sb.append("fi; ");
            sb.append("fi; ");
        }
        if (trash && !entries.isEmpty()) {
            sb.append("if [ \"$adgod_dfd\" = 1 ]; then exec 5<&-; fi; ");
            sb.append("adgod_index_append_close; ");
            sb.append("adgod_unlock_index; ");
        }
        if (batchSize && !entries.isEmpty()) sb.append("if [ \"$adgod_sfd\" = 1 ]; then exec 7<&-; fi; ");
        sb.append("echo \"处理 $n 项, $b 字节\"; echo \"STAT=$n|$b\"; [ \"$adgod_selection_failed\" = 0 ]");
        String delBody = sb.toString();
        return prelude(trash, false, false, false, false, delBody, false) + delBody;
    }


    // ------------------------------------------------- 回收站恢复 / 清空

    public static String trashRestoreScript() {
        return trashShellFunctions(true) + "adgod_selected() { return 1; }; adgod_consume_index restore 1";
    }

    /** 清空也逐项消费索引，任何失败条目仍可查看及重试。 */
    public static String trashEmptyScript() {
        return trashShellFunctions(false) + "adgod_selected() { return 1; }; adgod_consume_index delete 1";
    }

    /** 规范 Base64 校验函数（batchDecode / trashListPre / selectedPrep 三个 awk 共用一份 Java 源）。 */
    private static String awkCanonFunction() {
        return "function canon(s,   n,p,body,last,idx) {\n"
            + "  if (s == \"\") return 0\n"
            + "  if (s !~ /^[A-Za-z0-9+\\/=]+$/) return 0\n"
            + "  n=length(s); if (n % 4 != 0) return 0\n"
            + "  p=0\n"
            + "  if (substr(s,n-1,2) == \"==\") { p=2; body=substr(s,1,n-2) }\n"
            + "  else if (substr(s,n,1) == \"=\") { p=1; body=substr(s,1,n-1) }\n"
            + "  else body=s\n"
            + "  if (index(body,\"=\") > 0) return 0\n"
            + "  if (p > 0) {\n"
            + "    last=substr(body,length(body),1)\n"
            + "    idx=index(\"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/\",last)-1\n"
            + "    if (idx < 0) return 0\n"
            + "    if (p == 2) { if (idx % 16 != 0) return 0 }\n"
            + "    else { if (idx % 4 != 0) return 0 }\n"
            + "  }\n"
            + "  return 1\n"
            + "}\n";
    }

    /** 规范 Base64 补位改写（'==' → 'AA'，'=' → 'A'），三个 awk 共用。 */
    private static String awkPadFix(String v) {
        return "  if (substr(" + v + ",length(" + v + ")-1,2) == \"==\") " + v + "=substr(" + v + ",1,length(" + v + ")-2) \"AA\"\n"
            + "  else if (substr(" + v + ",length(" + v + "),1) == \"=\") " + v + "=substr(" + v + ",1,length(" + v + ")-1) \"A\"\n";
    }

    /**
     * 第 307 轮：回收站 V2 索引行在列表预扫描与消费预扫描 awk 里共用的判定/改写片段 ——
     * 行结构判定、规范字段判定、d/o 成对补位与写解码流前缀，全部单一 Java 源。
     */
    private static String awkV2LineBadCond() {
        return "NF != 3 || $1 != \"ADGOD_TRASH_V2\"";
    }

    private static String awkV2CanonBadCond() {
        return "!canon(d) || !canon(o)";
    }

    private static String awkPadFixPair() {
        return awkPadFix("d") + awkPadFix("o");
    }

    private static String awkV2EmitB64(String target) {
        return "printf \"%sAAAA%sAAAA\", d, o > " + target;
    }

    /**
     * 第 291 轮：恢复/清空/勾选消费共用的单次索引扫描解码 awk。
     * 原流程（勾选路径）先用 marks awk 扫描索引生成每行 marks，再用 batchDecode awk 二次扫描
     * 同一索引写出解码流（两次全量读取）。现统一为一次扫描：ARGV[1] 为空模式占位 /dev/null
     * （marksf 为空时走严格校验并只输出计数），或勾选键文件（marksf 非空时逐行输出 marks 并在
     * 同一遍写出规范化解码流，末尾输出 "n|bad"）；bad=1 时仍保留完整 marks 供慢速逐条回退。
     */
    private static String consumeDecodeAwkScript() {
        return "BEGIN { lastc=-1; n=0; bad=0 }\n"
            + awkCanonFunction()
            + "FILENAME==ARGV[1]{m[$0]=1;next}\n"
            + "{\n"
            + "  d=$2; o=$3\n"
            + "  if (marksf != \"\") {\n"
            + "    if (" + awkV2LineBadCond() + ") { print 2 > marksf; bad=1; next }\n"
            + "    sel=(($2 FS $3) in m)?1:0\n"
            + "    print sel > marksf\n"
            + "    if (!sel) next\n"
            + "    if (" + awkV2CanonBadCond() + ") { bad=1; next }\n"
            + "  } else {\n"
            + "    if (" + awkV2LineBadCond() + ") { bad=1; exit 1 }\n"
            + "    if (" + awkV2CanonBadCond() + ") { bad=1; exit 1 }\n"
            + "  }\n"
            + awkPadFixPair()
            + "  if (outok == \"1\") {\n"
            + "    if (chunkv != \"\") { c=int(n/chunkv); if (c != lastc) { if (lastc >= 0) close(out \".\" lastc); lastc=c } ofile=out \".\" c; " + awkV2EmitB64("ofile") + " }\n"
            + "    else " + awkV2EmitB64("out") + "\n"
            + "  }\n"
            + "  n++\n"
            + "}\n"
            + "END { if (sumf != \"\") print \"S\" n \"|\" bad >> sumf; else print n \"|\" bad; if (marksf == \"\" && bad) exit 1 }\n";
    }

    /** 回收站删除批处理 worker：一次外部 base64 解码后校验路径并把存在的对象写入批处理 NUL 清单。 */
    private static String deleteWorkerSh() {
        return "ADGOD_SD=" + q(SD) + "; ADGOD_TRASH_DIR=" + q(SD + "/.adgod-trash") + "; "
            + "ADGOD_LF='\n'; ADGOD_CR='\r'; "
            + pathPresentSh("; ")
            + rootForPathSh("}\n")
            + pairSafeSh("}\n")
            + "adgod_dfile=$1; shift; exec 6>> \"$adgod_dfile\" || exit 1; "
            + "while [ \"$#\" -ge 2 ]; do adgod_dest=$1; adgod_orig=$2; shift 2; "
            + "adgod_name=$adgod_orig; adgod_name=${adgod_name%%\"$ADGOD_LF\"*}; adgod_name=${adgod_name%%\"$ADGOD_CR\"*}; "
            + "adgod_st=0; "
            + "if adgod_pair_safe \"$adgod_dest\" \"$adgod_orig\"; then "
            + "if adgod_path_present \"$adgod_dest\"; then adgod_st=1; printf '%s\\000' \"$adgod_dest\" >&6 || exit 1; else adgod_st=2; fi; "
            + "fi; "
            + "printf '%s\\t%s\\n' \"$adgod_st\" \"$adgod_name\" || exit 1; done; exit 0";
    }

    /** 回收站恢复批处理 worker：一次外部 base64 解码后按 256 对消费，校验路径并恢复，输出逐项状态。 */
    private static String restoreWorkerSh() {
        return "ADGOD_SD=" + q(SD) + "; ADGOD_TRASH_DIR=" + q(SD + "/.adgod-trash") + "; "
            + "ADGOD_LF='\n'; ADGOD_CR='\r'; "
            + pathPresentSh("; ")
            + rootForPathSh("}\n")
            + pairSafeSh("}\n")
            + parentSafeSh()
            + "while [ \"$#\" -ge 2 ]; do adgod_dest=$1; adgod_orig=$2; shift 2; "
            + "adgod_name=$adgod_orig; adgod_name=${adgod_name%%\"$ADGOD_LF\"*}; adgod_name=${adgod_name%%\"$ADGOD_CR\"*}; "
            + "adgod_st=0; "
            + "if adgod_pair_safe \"$adgod_dest\" \"$adgod_orig\"; then "
            + "if ! adgod_path_present \"$adgod_dest\"; then adgod_st=2; "
            + "elif adgod_path_present \"$adgod_orig\"; then adgod_st=3; "
            + "elif adgod_parent_safe \"$adgod_orig\" && { [ -d \"${adgod_orig%/*}\" ] || { mkdir -p \"${adgod_orig%/*}\" 2>/dev/null && adgod_parent_safe \"$adgod_orig\"; }; } && mv -n \"$adgod_dest\" \"$adgod_orig\" 2>/dev/null && ! adgod_path_present \"$adgod_dest\" && adgod_path_present \"$adgod_orig\"; then adgod_st=1; "
            + "else adgod_st=4; fi; fi; "
            + "printf '%s\\t%s\\n' \"$adgod_st\" \"$adgod_name\" || exit 1; done; exit 0";
    }

    /** 回收站 purge 输出：合并 du 大小与待删清单，逐项文案与末尾 n|b 统计都写 stdout。 */
    private static String purgeOutputAwkScript() {
        return "BEGIN {\n"
            + "  while ((getline line < sfile) > 0) sz[++ns]=line; close(sfile)\n"
            // 第 443 轮：大小流行数在此校验，不再由壳预先把整份 du 输出逐行计数。
            + "  if (ns != need + 0) exit 3\n"
            + "  n=0; b=0\n"
            + "}\n"
            + "{\n"
            + "  s=sz[FNR]; if (s == \"\") s=\"0\"; else { sub(/[^0-9].*/, \"\", s); if (s == \"\") s=\"0\" }\n"
            + "  p=index($0, \"\\t\"); name=(p > 0) ? substr($0,p+1) : $0\n"
            + "  n++; b=b+s\n"
            // 第 444 轮：逐项文案与末尾 n|b 汇总同走 stdout，由命令替换一次捕获，不再写 pout 临时文件。
            + "  print \"已永久删除 \" name\n"
            + "}\n"
            + "END { print n \"|\" b }\n";
    }

    /** 回收站恢复第二遍：合并索引、marks 与 worker 状态，生成新索引与逐项文案。 */
    private static String restoreSecondPassAwkScript() {
        return "BEGIN {\n"
            + "  if (mf != \"\") { while ((getline line < mf) > 0) mk[++nm]=line; close(mf) }\n"
            // 第 442 轮：快路径直接按分片序号读 fres.0..N-1，避免先逐片 cat 合并成 fres 的额外拷贝。
            + "  if (chunks + 0 > 0) { for (c = 0; c < chunks + 0; c++) { cf = fres \".\" c; while ((getline line < cf) > 0) rs[++nr]=line; close(cf) } }\n"
            + "  else while ((getline line < fres) > 0) rs[++nr]=line; close(fres)\n"
            + "  if (nr != need) exit 3\n"
            + "  n=0; failure=0; mi=0; fi=0\n"
            + "}\n"
            + "{\n"
            + "  raw=$0\n"
            + "  if (mf != \"\") {\n"
            + "    mi++\n"
            + "    if (mi <= nm && mk[mi] == \"0\") { print raw > nextf; next }\n"
            + "  }\n"
            + "  fi++\n"
            + "  if (fi <= nr) {\n"
            + "    res=rs[fi]; p=index(res, \"\\t\")\n"
            + "    if (p > 0) { st=substr(res,1,p-1); name=substr(res,p+1) } else { st=res; name=res }\n"
            + "  } else { st=\"4\"; name=\"\" }\n"
            + "  keep=1\n"
            + "  if (st == \"1\") { n++; keep=0; print \"已恢复 \" name }\n"
            + "  else if (st == \"2\") { print \"跳过（回收站对象不存在）\" name > errf }\n"
            + "  else if (st == \"3\") { print \"跳过（原位置已有文件）\" name }\n"
            + "  else if (st == \"4\") { failure=1; print \"恢复失败，索引已保留 \" name > errf }\n"
            + "  if (keep == 1) print raw > nextf\n"
            + "}\n"
            + "END { if (nr != need) exit 3; print n \"|\" failure }\n";
    }

    /** 回收站删除第二遍：合并索引、marks 与 worker 状态，生成 purge 清单与新索引。 */
    private static String deleteSecondPassAwkScript() {
        return "BEGIN {\n"
            + "  if (mf != \"\") { while ((getline line < mf) > 0) mk[++nm]=line; close(mf) }\n"
            + "  while ((getline line < fres) > 0) rs[++nr]=line; close(fres)\n"
            + "  if (nr != need) exit 3\n"
            + "  mi=0; fi=0; mc=0\n"
            + "}\n"
            + "{\n"
            + "  raw=$0\n"
            + "  if (mf != \"\") {\n"
            + "    mi++\n"
            + "    if (mi <= nm && mk[mi] == \"0\") { print raw > nextf; next }\n"
            + "  }\n"
            + "  fi++\n"
            + "  if (fi <= nr) {\n"
            + "    res=rs[fi]; p=index(res, \"\\t\")\n"
            + "    if (p > 0) { st=substr(res,1,p-1); name=substr(res,p+1) } else { st=res; name=res }\n"
            + "  } else { st=\"0\"; name=\"\" }\n"
            + "  keep=1\n"
            + "  if (st == \"1\") {\n"
            + "    p=index(raw, \"\\t\"); rest=(p > 0) ? substr(raw,p+1) : raw\n"
            + "    q=index(rest, \"\\t\"); d64=(q > 0) ? substr(rest,1,q-1) : rest\n"
            + "    if (purge == 1 && d64 != \"\") { print raw > radd; print d64 \"\\t\" name > madd; keep=0; mc++ }\n"
            + "  } else if (st == \"2\") { print \"跳过（回收站对象不存在）\" name > errf }\n"
            + "  if (keep == 1) print raw > nextf\n"
            + "}\n"
            + "END { if (nr != need) exit 3; print fi \"|\" nr \"|\" mc }\n";
    }

    /** 回收站列表预扫描：单次 awk 校验全部规范 V2 行并直接向 stdout 写出解码流（第 403 轮去掉 .tl.b64 中转）。 */
    private static String trashListPreAwkScript() {
        return awkCanonFunction()
            + "{\n"
            + "  if (" + awkV2LineBadCond() + ") { bad=1; exit 1 }\n"
            + "  d=$2; o=$3\n"
            + "  if (" + awkV2CanonBadCond() + ") { bad=1; exit 1 }\n"
            + awkPadFixPair()
            + "  printf \"%sAAAA%sAAAA\", d, o\n"
            + "}\n";
    }

    /** 回收站列表批量解码 worker：接收 NUL 分隔的解码路径对，校验后标准输出状态并写仍存在的对象路径。 */
    private static String trashListWorkerSh() {
        // 第 351 轮：去掉逐批写入的 .tl.cnt 计数文件；状态行数与索引行数的严格比对
        // 已能发现任一 worker 少处理/中断，失败仍走旧回退。
        // 第 407 轮：状态直接写 stdout 管道进入状态 awk，去掉 .tl.st 临时文件。
        return "ADGOD_SD=" + q(SD) + "; ADGOD_TRASH_DIR=" + q(SD + "/.adgod-trash") + "; "
            + pathPresentSh("; ")
            + rootForPathSh("}; ")
            + pairSafeSh("}; ")
            + "adgod_dl=$1; shift; "
            + "exec 7>> \"$adgod_dl\" || exit 1; "
            + "while [ \"$#\" -ge 2 ]; do adgod_pd=$1; adgod_po=$2; shift 2; "
            + "if adgod_pair_safe \"$adgod_pd\" \"$adgod_po\" && adgod_path_present \"$adgod_pd\"; then "
            + "printf '1\\n' || exit 1; printf '%s\\000' \"$adgod_pd\" >&7 || exit 1; "
            + "else printf '0\\n' || exit 1; fi; done; "
            + "exec 7>&-; exit 0";
    }

    /** 字段使用 Base64；文件名中的 TAB/换行不再影响记录边界。 */
    public static String trashListScript() {
        // 回收站列表批量化：先做一次索引扫描收集仍存在的回收对象（路径 NUL 分隔、
        // 编码字段逐行对齐），再按 256 项一批直接 xargs du -sb（去掉 sh 外壳与每批临时文件），
        // 总行数与记录数对齐才按序消费，否则回退逐项 du 补齐；输出顺序与逐项口径不变。
        // 大索引（>=64 条）走批处理快路径：一次 base64 -d 解码全部 V2 字段，按 256 项
        // 一批交给 shell worker 校验 pair_safe 与存在性；非 V2/非法行或任一校验失败回退旧逐条循环。
        // 第 303 轮：与回收站永久删除回退共用同一 du 回退 worker 模板。
        String worker = purgeSizeWorker();
        return trashCoreFunctions(false, false, false, true)
            + "adgod_lock_index || exit 1; "
            // 第 376 轮：空索引（含刚迁移/创建的空索引）直接解锁返回 STAT=0|0，
            // 不再创建 .work.$$.tl.* 临时文件或跑预扫描/du 管线。
            + "if [ ! -s \"$ADGOD_INDEX_FILE\" ]; then adgod_unlock_index; echo 'STAT=0|0'; exit 0; fi; "
            + "adgod_tl=\"$ADGOD_INDEX_DIR/.work.$$.tl\"; "
            // 第 388 轮：先纯 shell 读至多 64 行判定大小索引；小索引（<64 条）跳过预扫描 awk 与
            // 预扫描流式管道，直接走逐条回退；.tl.d 只在快路径分支内按需截断（失败仍回退）。
            + "adgod_fast_ok=1; adgod_tn=0; adgod_tl_meta=''; adgod_tl_small=0; "
            + "if [ -r \"$ADGOD_INDEX_FILE\" ]; then if exec 3< \"$ADGOD_INDEX_FILE\"; then "
            + "adgod_tl_ln=0; while [ \"$adgod_tl_ln\" -lt 64 ]; do adgod_tl_x=''; IFS= read -r adgod_tl_x <&3 || [ -n \"$adgod_tl_x\" ] || break; adgod_tl_ln=$((adgod_tl_ln+1)); done; exec 3<&-; "
            + "[ \"$adgod_tl_ln\" -lt 64 ] && adgod_tl_small=1; "
            + "else adgod_tl_small=1; fi; else adgod_tl_small=1; fi; "
            // 第 325 轮：直接用 /proc/$$/exe 作为 xargs 批处理的 shell 路径，去掉一次 readlink 外进程。
            + "adgod_self=/proc/$$/exe; "
            + "if [ \"$adgod_tl_small\" != 1 ] && [ -x \"$adgod_self\" ] && [ -r \"$ADGOD_INDEX_FILE\" ]; then "
            // 第 403 轮：去掉 .tl.b64 中转；预扫描 awk 直接 stdout 流出解码串，经 base64 -d/tr/xargs
            // 管道消费。第 447 轮：退出码状态文件改走 FD5，避免覆盖索引锁 FD9；状态 awk 锁步
            // getline 读索引，不再缓存全部状态数组并二次扫描。
            + ": > \"$adgod_tl.d\" && : > \"$adgod_tl.brc\" && exec 5>> \"$adgod_tl.brc\" || adgod_fast_ok=0; "
            + "if [ \"$adgod_fast_ok\" = 1 ]; then adgod_fast_c=$({ awk -F\"$ADGOD_TAB\" " + q(trashListPreAwkScript()) + " \"$ADGOD_INDEX_FILE\"; printf '%s\\n' \"$?\" >&5; } 2>/dev/null | { base64 -d; printf '%s\\n' \"$?\" >&5; } 2>/dev/null | tr -s '\\000' '\\000' | xargs -0 -n 256 \"$adgod_self\" -c " + q(trashListWorkerSh()) + " adgod \"$adgod_tl.d\" 2>/dev/null | awk -F\"$ADGOD_TAB\" -v idx=\"$ADGOD_INDEX_FILE\" '"
            + "BEGIN{c=0;bad=0;na=0;ni=0} { na++; if($0!=\"0\" && $0!=\"1\")bad=1; if(!bad){ if((getline line < idx)>0){ ni++; if($0==\"1\"){ if(split(line,f,FS)!=3 || f[1]!=\"ADGOD_TRASH_V2\")bad=1; else { print (f[2] \"\\t\" f[3]); c++ } } } else bad=1 } } END{ if(!bad){ if((getline line < idx)>0)bad=1; close(idx) } if(bad||na!=ni||na<64) exit 1; print c+0 }'"
            + " ) || adgod_fast_ok=0; exec 5>&-; adgod_bcnt=0; adgod_brc=''; while IFS= read -r adgod_brc || [ -n \"$adgod_brc\" ]; do adgod_bcnt=$((adgod_bcnt+1)); [ \"$adgod_brc\" = 0 ] || adgod_fast_ok=0; done < \"$adgod_tl.brc\"; [ \"$adgod_bcnt\" = 2 ] || adgod_fast_ok=0; fi; "
            + "if [ \"$adgod_fast_ok\" = 1 ]; then adgod_fast_n=${adgod_fast_c##*\"$ADGOD_LF\"}; case \"$adgod_fast_n\" in ''|*[!0-9]*) adgod_fast_ok=0;; *) if [ \"$adgod_fast_c\" = \"$adgod_fast_n\" ]; then adgod_tl_meta=''; else adgod_tl_meta=${adgod_fast_c%\"$ADGOD_LF\"*}; fi; adgod_tn=$adgod_fast_n;; esac; fi; "
            + "else adgod_fast_ok=0; fi; "
            + "if [ \"$adgod_fast_ok\" = 1 ]; then :; else "
            + ": > \"$adgod_tl.d\" || { adgod_unlock_index; exit 1; }; "
            + "exec 3>> \"$adgod_tl.d\" || { adgod_unlock_index; exit 1; }; "
            + "adgod_tl_n=0; while IFS= read -r adgod_raw || [ -n \"$adgod_raw\" ]; do "
            + "adgod_parse_index_line \"$adgod_raw\" || continue; dest=$ADGOD_PARSED_DEST; orig=$ADGOD_PARSED_ORIG; "
            + "adgod_path_present \"$dest\" || continue; "
            + "adgod_d64=$ADGOD_PARSED_DEST_B64; if [ -z \"$adgod_d64\" ]; then if adgod_b64_fill \"$dest\"; then adgod_d64=$ADGOD_B64_RESULT; fi; fi; "
            + "adgod_o64=$ADGOD_PARSED_ORIG_B64; if [ -z \"$adgod_o64\" ]; then if adgod_b64_fill \"$orig\"; then adgod_o64=$ADGOD_B64_RESULT; fi; fi; "
            + "printf '%s\\000' \"$dest\" >&3 || { adgod_unlock_index; exit 1; }; "
            + "if [ -n \"$adgod_tl_meta\" ]; then adgod_tl_meta=\"$adgod_tl_meta$ADGOD_LF$adgod_d64$ADGOD_TAB$adgod_o64\"; else adgod_tl_meta=\"$adgod_d64$ADGOD_TAB$adgod_o64\"; fi; "
            + "adgod_tl_n=$((adgod_tl_n+1)); "
            + "done < \"$ADGOD_INDEX_FILE\"; exec 3>&-; adgod_tn=$adgod_tl_n; "
            + "fi; "
            + "if [ \"$adgod_tn\" -gt 0 ]; then "
            // 第 402/416 轮：去掉 .tl.s/.tl.m 临时文件；du/worker 输出直接流式管道入格式 awk，
            // meta 通过 FD3 heredoc 读入，BEGIN 忽略空行；END 先比对行数再输出。
            // 第 342 轮：格式 awk 直接写 stdout，去掉 .tl.out 全量中转文件与 cat。
            +   "adgod_tl_fmt() { awk -F\"$ADGOD_TAB\" -v nrec=\"$1\" -v mf=\"/proc/self/fd/3\" '"
            +     "BEGIN { while ((getline line < mf) > 0) { if (line != \"\") meta[++nm]=line }; close(mf) } "
            +     "{ sz[++ns]=$0 } "
            +     "END { if (nrec > 0 && ns != nrec) exit 3; "
            +     "for (k=1; k<=nm; k++) { s=sz[k]; if (s == \"\") s=0; else { sub(/[^0-9].*/, \"\", s); if (s == \"\") s=0 } "
            +     "d=meta[k]; i=index(d, FS); "
            +     "if (i == 0) printf \"ADGOD_ITEM_B64\\t%s\\t%s\\t%s\\n\", s, d, d; "
            +     "else printf \"ADGOD_ITEM_B64\\t%s\\t%s\\t%s\\n\", s, substr(d,1,i-1), substr(d,i+1) } }' 2>/dev/null; }; "
            +   "xargs -0 -n 256 du -sb < \"$adgod_tl.d\" 2>/dev/null | adgod_tl_fmt \"$adgod_tn\" 3<<EOF\n$adgod_tl_meta\nEOF\nadgod_frc=$?; "
            +   "if [ \"$adgod_frc\" = 3 ]; then xargs -0 -n 256 sh -c " + q(worker) + " sh < \"$adgod_tl.d\" 2>/dev/null | adgod_tl_fmt 0 3<<EOF\n$adgod_tl_meta\nEOF\nadgod_frc=$?; fi; "
            +   "if [ \"$adgod_frc\" != 0 ]; then "
            +   "xargs -0 -n 256 sh -c " + q(worker) + " sh < \"$adgod_tl.d\" 2>/dev/null | { exec 4<&0; "
            +   "while IFS= read -r adgod_meta <&3 || [ -n \"$adgod_meta\" ]; do "
            +     "adgod_sz=''; IFS= read -r adgod_sz <&4 || adgod_sz=0; adgod_sz=${adgod_sz%%[!0-9]*}; case \"$adgod_sz\" in ''|*[!0-9]*) adgod_sz=0;; esac; "
            +     "adgod_d64=${adgod_meta%%\"$ADGOD_TAB\"*}; adgod_o64=${adgod_meta#*\"$ADGOD_TAB\"}; "
            +     "printf 'ADGOD_ITEM_B64\\t%s\\t%s\\t%s\\n' \"$adgod_sz\" \"$adgod_d64\" \"$adgod_o64\"; "
            +   "done; exec 4<&-; } 3<<EOF\n$adgod_tl_meta\nEOF\nfi; "
            + "fi; "
            + "adgod_unlock_index; echo 'STAT=0|0'";
    }

    /** 只处理权威索引中与勾选路径对精确匹配的条目。 */
    public static String trashSelectedScript(java.util.List<String[]> items, boolean restore) {
        StringBuilder sb = new StringBuilder(trashShellFunctions(restore));
        sb.append("adgod_fast_select=1; ");
        StringBuilder keys = new StringBuilder();
        if (items != null) for (String[] item : items) {
            if (item == null || item.length != 2 || item[0] == null || item[1] == null) continue;
            String key = java.util.Base64.getEncoder().encodeToString(item[0].getBytes(java.nio.charset.StandardCharsets.UTF_8))
                    + "\t" + java.util.Base64.getEncoder().encodeToString(item[1].getBytes(java.nio.charset.StandardCharsets.UTF_8));
            keys.append(' ').append(RootShell.quote(key));
        }
        if (keys.length() > 0) {
            sb.append("ADGOD_SEL_CHOSEN=\"$ADGOD_INDEX_DIR/.work.$$.chosen\"; ");
            sb.append("printf '%s\\n'").append(keys).append(" > \"$ADGOD_SEL_CHOSEN\" 2>/dev/null || { rm -f \"$ADGOD_SEL_CHOSEN\"; ADGOD_SEL_CHOSEN=''; }; ");
            // 第 327 轮：勾选键一次读入 Shell 变量，adgod_selected 用换行界定精确匹配，去掉逐条 grep 外进程。
            sb.append("ADGOD_SEL_KEYS=''; if [ -n \"${ADGOD_SEL_CHOSEN:-}\" ] && [ -r \"$ADGOD_SEL_CHOSEN\" ]; then while IFS= read -r adgod_ks || [ -n \"$adgod_ks\" ]; do ADGOD_SEL_KEYS=\"$ADGOD_SEL_KEYS$ADGOD_LF$adgod_ks\"; done < \"$ADGOD_SEL_CHOSEN\"; fi; ");
            sb.append("adgod_selected() { case \"$ADGOD_SEL_KEYS$ADGOD_LF\" in *\"$ADGOD_LF$1$ADGOD_LF\"*) return 0;; esac; return 1; }; ");
        } else {
            sb.append("ADGOD_SEL_CHOSEN=''; adgod_selected() { return 1; }; ");
        }
        sb.append("adgod_consume_index ")
                .append(restore ? "restore" : "delete").append(" 0");
        return sb.toString();
    }
}
