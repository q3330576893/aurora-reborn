package com.aurora.reborn;

/**
 * 规则说明与填写模板（纯文本，离线内置，不联网）。
 *
 * 所有键名都与真正解析配置的代码对齐：
 *  - 配置文件.md → MainActivity.enabledIds() 读开关，Cleaner 各任务按 id 执行
 *  - 进程压制.md → Cleaner.processSuppress() 读 压制方式 / 白名单，MainActivity 读 开关
 *  - 内存压制.md → Cleaner.memSuppress() 读 极速唤醒，MainActivity 读 开关
 *  - Dex2oat.md  → Cleaner.dex2Script() 读 编译模式 / 编译应用 / 加速编译
 *  - 文件归类.md、MounterMover.md → Cleaner.sortScript() 逐行解析 源|目标
 *  - 白名单.md、黑名单.md → Cleaner.readList() 逐行解析路径
 */
public final class RuleDoc {

    private RuleDoc() {}

    private static final String[] INTERNAL = {
            "config.md", "process_suppress.md", "memory_suppress.md", "dex2oat.md",
            "file_sort.md", "mounter_mover.md", "whitelist.md", "blacklist.md"
    };

    private static final String[] DISPLAY = {
            "配置文件.md", "进程压制.md", "内存压制.md", "Dex2oat.md",
            "文件归类.md", "MounterMover.md", "白名单.md", "黑名单.md"
    };

    // ------------------------------------------------------------ 总览

    public static String intro() {
        return "Aurora Reborn 3.0 的清理行为全部由本地 8 份 .md 规则文件驱动。\n"
                + "文件存放在应用私有目录 files/admin/ 下，纯 UTF-8 文本、无 BOM；应用无网络权限，也没有常驻进程或 daemon。\n"
                + "\n"
                + "【8 份文件各自管什么】\n"
                + "配置文件.md      一键清理的总开关表：哪些任务参与、计划时间、阈值、通知\n"
                + "进程压制.md      主页「进程压制」的开关、压制方式与包名白名单\n"
                + "内存压制.md      主页「内存压制」的开关与极速唤醒\n"
                + "Dex2oat.md       「Dex2oat 编译」的编译模式、目标应用与多线程\n"
                + "文件归类.md      「文件归类」的 源|目标 移动规则\n"
                + "MounterMover.md  「MounterMover」的聊天接收文件、安装包归档规则\n"
                + "白名单.md        永不删除的路径（前缀匹配，优先级最高）\n"
                + "黑名单.md        额外要清理的垃圾路径\n"
                + "\n"
                + "【怎么生效】\n"
                + "1) 点任务或「一键清理」时才现读文件，所以保存后下一次执行立即生效，不需要重启应用，也不需要清后台。\n"
                + "2) 只有「进程压制」「内存压制」这两个开关控件的初始状态是在页面创建时读的：保存后返回上一页再进来最稳。\n"
                + "3) 格式统一为「键=值」，一行一个；# 开头是注释；白名单/黑名单/归类是列表文件，一行一条路径或一条规则。\n"
                + "4) 时间键与阈值键只作记录：本版本没有后台定时任务，不会被自动触发。\n"
                + "5) 某个键整行删掉不等于关闭：配置读取按「缺键=1」处理，要关闭必须显式写 0。\n"
                + "\n"
                + "【危险项（改之前先备份）】\n"
                + "· 黑名单.md：写错目录会真的删文件，只写确定是缓存的路径。\n"
                + "· 配置文件.md 里的 系统缓存清理、SQLite额外优化：影响面大或成倍占用空间。\n"
                + "· 进程压制 kill 模式：立即终止后台，微信/QQ 若不在白名单会漏消息。\n"
                + "· 内存压制 极速唤醒：后台留存变少，推送与冷启动可能变慢。\n"
                + "· Dex2oat 的 speed/everything（固定带 -f 强制重编）：可能跑 3~10 分钟并占用临时空间。\n"
                + "· 「恢复默认」会覆盖全部 8 份文件，先把手改的内容复制出来。\n"
                + "\n"
                + "【出问题怎么查】\n"
                + "日志页会打印每个任务的退出码、耗时与 STAT 统计；退出码 -1 表示没有可用的 su（含 su 无法启动），-99 表示超时，-100 表示非 su 的本地 shell 启动失败。";
    }

    // ------------------------------------------------------------ 分发

    /** 显示名（也接受内部名）→ 说明 + 模板；未知名字返回总览。 */
    public static String docFor(String displayName) {
        String key = toDisplay(displayName);
        if ("配置文件.md".equals(key)) return config();
        if ("进程压制.md".equals(key)) return process();
        if ("内存压制.md".equals(key)) return memory();
        if ("Dex2oat.md".equals(key)) return dex();
        if ("文件归类.md".equals(key)) return sort();
        if ("MounterMover.md".equals(key)) return mover();
        if ("白名单.md".equals(key)) return white();
        if ("黑名单.md".equals(key)) return black();
        return intro();
    }

    /** 只取「【可复制模板】」之后的内容，方便做「填入默认」按钮。 */
    public static String templateFor(String displayName) {
        String doc = docFor(displayName);
        String mark = "【可复制模板】";
        int i = doc.indexOf(mark);
        if (i < 0) return doc;
        return doc.substring(i + mark.length()).trim();
    }

    /** 内部名/显示名 → 显示名。 */
    private static String toDisplay(String name) {
        if (name == null) return "";
        String d = name.trim();
        int cut = Math.max(d.lastIndexOf('/'), d.lastIndexOf('\\'));
        if (cut >= 0) d = d.substring(cut + 1);
        for (int i = 0; i < INTERNAL.length; i++) {
            if (INTERNAL[i].equalsIgnoreCase(d)) return DISPLAY[i];
        }
        for (int i = 0; i < DISPLAY.length; i++) {
            if (DISPLAY[i].equals(d)) return DISPLAY[i];
        }
        if (!d.endsWith(".md")) {
            for (int i = 0; i < INTERNAL.length; i++) {
                if (INTERNAL[i].equalsIgnoreCase(d + ".md")) return DISPLAY[i];
            }
        }
        return d;
    }

    // ------------------------------------------------------------ 配置文件

    private static String config() {
        return "【配置文件.md】一键清理总开关表\n"
                + "\n"
                + "作用：决定「一键清理」执行哪些任务。单项按钮不受此表限制，随时能手动点。\n"
                + "读取：每次点「一键清理」时由界面解析开关；保存即生效，不需要重启。\n"
                + "缺键规则：整行删掉等于「1（开启）」；要关闭必须显式写 0。\n"
                + "\n"
                + "【字段说明】\n"
                + "清理垃圾=1        按黑名单 + 内置垃圾列表删除（trash1；白名单优先，见白名单.md）\n"
                + "扫描清理=1        清理缓存目录里的 *.tmp / *.temp / *.swp / *.swo / *.log / *~ /\n"
                + "                  .DS_Store / *.part / *.crdownload，以及 1 天前的极碎片（scan）\n"
                + "清理空文件=1      删除 0 字节文件与空目录，跳过 .nomedia（empty）\n"
                + "清理脏块=1        f2fs_io gc → f2fs_io fstrim → fstrim -v /data 逐级尝试（f2fs）\n"
                + "logcat清理=1      清空 main/system/radio/events/kernel/crash 缓冲区，并清 anr/tombstone/dropbox 日志（logcat）\n"
                + "应用缓存清理=0    遍历第三方应用的 cache 与 code_cache（app）\n"
                + "系统缓存清理=0    /cache、/data/cache、dropbox、tombstones、anr、/data/log（1天前）、/data/local/tmp 日志（system）\n"
                + "微信清理=0        微信 cache/code_cache 与 MicroMsg 下的 cache/emoji/temp；聊天库与聊天记录不动（wx）\n"
                + "QQ清理=0          只清 QQ/TIM 的 cache 与 code_cache（qq）\n"
                + "短视频清理=0      抖音/抖音极速版/快手/快手极速版/小红书 cache（dy）\n"
                + "数据库优化=0      对第三方 .db/.sqlite 执行 PRAGMA optimize，需要系统自带 sqlite3（sjk）\n"
                + "自动编译=0        按 Dex2oat.md 的规则编译第三方应用（dex2）\n"
                + "文件归类=0        按 文件归类.md 的规则移动文件（guilei）\n"
                + "扫描时间=02:30    计划时间，格式 H:mm（当前版本只记录，不执行）\n"
                + "脏块检查时间=1:25 同上；垃圾时间 / 空文件时间 / logcat时间 / 数据库时间 /\n"
                + "                  短视频时间 / 微信时间 / QQ时间 / 应用缓存时间 / 系统缓存时间 / 归类时间 同类\n"
                + "脏块完成阈值=1000 整数，记录用（预留给定时任务）\n"
                + "脏段完成阈值=100  整数，记录用（预留给定时任务）\n"
                + "通知=1            预留键：当前版本清理完不发通知\n"
                + "统计清零=0        预留键：当前版本不会自动归零统计\n"
                + "回收站=0          预留键：当前版本的删除是直接删除，不搬回收站\n"
                + "SQLite额外优化=0  1=数据库优化时额外执行 VACUUM（更彻底，也更慢、临时占空间）\n"
                + "\n"
                + "【危险项】\n"
                + "· 应用缓存清理 会遍历所有第三方应用（包括微信/QQ）的 cache：只想清某个应用时把这项设为 0。\n"
                + "· 系统缓存清理 会清 tombstones/anr/dropbox 与 /data/log，排障前先别跑。\n"
                + "· SQLite额外优化=1 时 VACUUM 会临时占双倍空间，剩余空间不足别开。\n"
                + "· 一键清理不可撤销。\n"
                + "\n"
                + "【可复制模板】\n"
                + "# 一键清理开关：1=执行，0=跳过；删掉一行等于 1\n"
                + "清理垃圾=1\n"
                + "扫描清理=1\n"
                + "清理空文件=1\n"
                + "清理脏块=1\n"
                + "logcat清理=1\n"
                + "应用缓存清理=0\n"
                + "系统缓存清理=0\n"
                + "微信清理=0\n"
                + "QQ清理=0\n"
                + "短视频清理=0\n"
                + "数据库优化=0\n"
                + "自动编译=0\n"
                + "文件归类=0\n"
                + "\n"
                + "# 计划时间（H:mm，当前版本只记录）\n"
                + "扫描时间=02:30\n"
                + "脏块检查时间=1:25\n"
                + "垃圾时间=1:21\n"
                + "空文件时间=1:20\n"
                + "logcat时间=2:35\n"
                + "数据库时间=2:35\n"
                + "短视频时间=2:35\n"
                + "微信时间=1:35\n"
                + "QQ时间=1:30\n"
                + "应用缓存时间=3:30\n"
                + "系统缓存时间=7:35\n"
                + "归类时间=02:36\n"
                + "\n"
                + "# 阈值（记录用）\n"
                + "脏块完成阈值=1000\n"
                + "脏段完成阈值=100\n"
                + "\n"
                + "# 其它\n"
                + "通知=1\n"
                + "统计清零=0\n"
                + "回收站=0\n"
                + "SQLite额外优化=0";
    }

    // ------------------------------------------------------------ 进程压制

    private static String process() {
        return "【进程压制.md】后台进程治理\n"
                + "\n"
                + "首行固定 开关=0|1：主页那个开关的初始状态只读这一行，所以请把 开关 放在第一行。\n"
                + "读取：点「进程压制」时由 Cleaner.processSuppress() 解析；保存即生效。\n"
                + "\n"
                + "【字段说明】\n"
                + "开关=1              1=允许执行，0=禁止（界面开关初值）\n"
                + "压制方式=freeze     freeze / kill / limit，也认中文 终止 / 限制（不填默认 freeze）\n"
                + "白名单=包名,包名     英文逗号或空格分隔，名单里的应用永远不动\n"
                + "\n"
                + "【实际动作】\n"
                + "freeze → pidof 取 pid，对每个 pid 执行 kill -STOP 冻结，可恢复；\n"
                + "         冻结前先跳过前台应用与应用自身\n"
                + "kill   → am force-stop <包名>，最彻底，会丢后台状态\n"
                + "limit  → cmd appops set <包名> RUN_ANY_IN_BACKGROUND ignore，长期有效\n"
                + "范围：只处理第三方应用（pm list packages -3），系统应用一律不动。\n"
                + "识别不到前台应用时整个任务会跳过，避免误杀。\n"
                + "\n"
                + "【危险项】\n"
                + "kill 会切断后台与推送；不要把输入法、桌面、闹钟、银行类应用放进压制范围。\n"
                + "微信/QQ 建议始终留在白名单。\n"
                + "日常用 freeze；内存特别紧张时再用 kill。\n"
                + "\n"
                + "【可复制模板】\n"
                + "开关=1\n"
                + "# freeze（冻结，最温和）/ kill（终止）/ limit（限制后台）\n"
                + "压制方式=freeze\n"
                + "# 英文逗号分隔，写包名\n"
                + "白名单=com.tencent.mm,com.tencent.mobileqq,com.android.systemui,com.tencent.tim";
    }

    // ------------------------------------------------------------ 内存压制

    private static String memory() {
        return "【内存压制.md】内存回收\n"
                + "\n"
                + "首行固定 开关=0|1：主页「内存压制」开关的初始状态。\n"
                + "读取：点「内存压制」时由 Cleaner.memSuppress() 解析；保存即生效。\n"
                + "\n"
                + "【字段说明】\n"
                + "开关=1        1=允许执行，0=禁止（界面开关初值）\n"
                + "极速唤醒=0    1=顺带执行 settings put global activity_manager_constants max_cached_processes=24\n"
                + "\n"
                + "【实际动作】\n"
                + "1) echo 3 > /proc/sys/vm/drop_caches：只释放 pagecache/dentries/inodes，不杀应用，不碰前台服务\n"
                + "2) am kill-all：回收可回收的缓存后台\n"
                + "3) 打印执行前后的 MemAvailable（kB）对比\n"
                + "极速唤醒=1 会减少后台留存：前台更顺，冷启动与推送会略慢。\n"
                + "\n"
                + "【建议与危险项】\n"
                + "drop_caches 频繁执行反而拖慢冷启动，每周 1~2 次足够。\n"
                + "低内存设备常开极速唤醒会让消息延迟，按需开启。\n"
                + "\n"
                + "【可复制模板】\n"
                + "开关=1\n"
                + "# 1=同时限制最大缓存进程数为 24\n"
                + "极速唤醒=0";
    }

    // ------------------------------------------------------------ Dex2oat

    private static String dex() {
        return "【Dex2oat.md】应用编译优化\n"
                + "\n"
                + "首行固定 开关=0|1：主页「Dex2oat 编译」开关的初始状态。\n"
                + "读取：点「Dex2oat 编译」时由 Cleaner.dex2Script() 解析；保存即生效。\n"
                + "\n"
                + "【字段说明】\n"
                + "开关=1                 界面开关初值\n"
                + "编译模式=speed-profile  speed-profile（热点编译，推荐）/ speed（全量）/ verify（只校验）/ quicken（轻度）/ everything（最激进）；\n"
                + "                       填了不认识的值按 speed-profile 处理\n"
                + "编译应用=app           app=全部第三方应用（默认）；all 与 app 目前等价；其它值按包名通配，例如 com.tencent.*\n"
                + "加速编译=1             1=优先加 -j 4 多线程，失败自动重试单线程\n"
                + "\n"
                + "【实际命令】\n"
                + "cmd package compile -m <编译模式> -f [-j 4] <包名>\n"
                + "说明：当前实现固定带 -f（强制重新编译），没有单独的“只补编译”开关。\n"
                + "范围：pm list packages -3，只编译第三方应用（跳过本应用）；设备没有 cmd 时自动跳过并记 STAT=0|0。\n"
                + "耗时：全量 speed/everything 可能 3~10 分钟，进度一直在转属正常。\n"
                + "\n"
                + "【危险项】\n"
                + "speed/everything 会长时间占用 CPU 与临时空间，低电量时不要跑。\n"
                + "MIUI/ColorOS 等定制系统可能限制 cmd package compile，失败会被跳过。\n"
                + "\n"
                + "【可复制模板】\n"
                + "开关=1\n"
                + "编译模式=speed-profile\n"
                + "编译应用=app\n"
                + "加速编译=1";
    }

    // ------------------------------------------------------------ 文件归类

    private static String sort() {
        return "【文件归类.md】下载目录自动归类\n"
                + "\n"
                + "格式：每行一条规则 源路径|目标目录（也支持全角｜、空格分隔）；# 开头是注释。\n"
                + "只接受 /storage/emulated/0/ 下的绝对路径；目标写在源目录里面会自动跳过。\n"
                + "读取：点「文件归类」时由 Cleaner.sortScript() 逐行解析；保存即生效。\n"
                + "\n"
                + "【执行规则】\n"
                + "· 源是目录 → 只移动它第一层的文件（-maxdepth 1 -type f），不递归、不删目录\n"
                + "· 源是文件 → 直接 mv 到目标目录\n"
                + "· 目标目录不存在会自动 mkdir -p\n"
                + "· 同名文件 mv -f 覆盖\n"
                + "· 只移动不删除，随时可以把规则改回来\n"
                + "\n"
                + "【危险项】\n"
                + "同名覆盖没有备份；重要目录先复制一份再归类。\n"
                + "不要把目标写到外置存储的可疑路径，也不要让两条规则互相搬来搬去。\n"
                + "\n"
                + "【可复制模板】\n"
                + "# 每行：源路径|目标目录\n"
                + "/storage/emulated/0/Pictures/Screenshots|/storage/emulated/0/Pictures/截图\n"
                + "/storage/emulated/0/DCIM/Screenshots|/storage/emulated/0/Pictures/截图\n"
                + "# 按需追加：\n"
                + "# /storage/emulated/0/Download|/storage/emulated/0/Download/待整理";
    }

    // ------------------------------------------------------------ MounterMover

    private static String mover() {
        return "【MounterMover.md】聊天接收文件与安装包归档\n"
                + "\n"
                + "格式与「文件归类」相同：每行 源路径|目标目录，# 开头是注释；只接受 /storage/emulated/0/ 下的路径。\n"
                + "读取：点「MounterMover」时由 Cleaner.sortScript() 解析；保存即生效。\n"
                + "\n"
                + "【执行规则】\n"
                + "· 把源目录第一层的所有文件移动到目标目录，文件不删除\n"
                + "· 当前实现不按扩展名过滤：zip / apk / apks / xapk 与普通文件都会被搬走\n"
                + "· 目标不存在会自动创建；同名文件覆盖\n"
                + "· 想让某条规则失效，在行首加 #\n"
                + "\n"
                + "【危险项】\n"
                + "搬走的是聊天软件正在用的接收目录，移动后聊天里「打开文件」可能需要重新索引。\n"
                + "微信/QQ 目录只搬文件，不动数据库；但不要在聊天软件正在下载时执行。\n"
                + "\n"
                + "【可复制模板】\n"
                + "# QQ / TIM\n"
                + "/storage/emulated/0/tencent/QQfile_recv|/storage/emulated/0/Download/QQ\n"
                + "/storage/emulated/0/tencent/Timfile_recv|/storage/emulated/0/Download/QQ\n"
                + "# 微信下载\n"
                + "/storage/emulated/0/tencent/MicroMsg/Download|/storage/emulated/0/Download/WeChat\n"
                + "# Telegram\n"
                + "/storage/emulated/0/Telegram|/storage/emulated/0/Download/Telegram\n"
                + "# 应用宝\n"
                + "/storage/emulated/0/tencent/yingyongbao|/storage/emulated/0/Download/应用宝";
    }

    // ------------------------------------------------------------ 白名单

    private static String white() {
        return "【白名单.md】永不删除的路径\n"
                + "\n"
                + "格式：一行一条路径，# 开头是注释，不要写「键=值」。\n"
                + "匹配方式：前缀匹配（忽略大小写）—— 写了目录，它下面的所有子路径都受保护；不支持通配符。\n"
                + "作用域：只对「规则垃圾清理」生效（黑名单与内置垃圾列表都会先过白名单）。\n"
                + "        应用缓存 / 系统缓存 / 空文件 / 短视频 / 微信 / QQ 这些任务不读白名单。\n"
                + "可选首行 开关=1（也认 开启=1）：写 开关=0 时整份白名单被忽略（解析器直接返回空列表）。\n"
                + "\n"
                + "【危险项】\n"
                + "只写真正重要的目录就够；白名单开得过大，垃圾清理会形同虚设。\n"
                + "\n"
                + "【可复制模板】\n"
                + "# 一行一条，前缀匹配\n"
                + "/storage/emulated/0/DCIM\n"
                + "/storage/emulated/0/Pictures\n"
                + "/storage/emulated/0/Documents\n"
                + "/storage/emulated/0/Music\n"
                + "/storage/emulated/0/Download\n"
                + "/storage/emulated/0/tencent/MicroMsg\n"
                + "/storage/emulated/0/tencent/QQfile_recv";
    }

    // ------------------------------------------------------------ 黑名单

    private static String black() {
        return "【黑名单.md】额外要清理的垃圾路径\n"
                + "\n"
                + "格式：一行一条路径，目录或文件都行；# 开头是注释。\n"
                + "读取：点「规则垃圾清理」时由 Cleaner.trashScript() 解析；保存即生效。\n"
                + "\n"
                + "【执行规则】\n"
                + "· 只接受 /storage/emulated/0/ 下的路径，以及 /data/local/tmp/ 下的路径\n"
                + "· 目录 → 删除其中所有文件（find -type f），再清空其空子目录，目录本身保留\n"
                + "· 文件 → 直接删除\n"
                + "· 通配符只有 /data/local/tmp/ 下的路径支持（例如 /data/local/tmp/aurora_*）\n"
                + "· 命中白名单前缀、或黑名单目录是白名单路径的祖先时，整条跳过\n"
                + "可选首行 开关=1（也认 开启=1）：写 开关=0 时整份黑名单被忽略。\n"
                + "\n"
                + "【危险项】\n"
                + "写错路径就是真删。不要写 /data/data、/storage/emulated/0/DCIM、微信 MicroMsg 主目录这类地方。\n"
                + "只写确定是缓存的目录，其余先放进白名单保护。推荐路径形如 .../cache、.../.tmp、.../logs。\n"
                + "\n"
                + "【可复制模板】\n"
                + "# 一行一条，目录会清空其中文件，文件直接删\n"
                + "/storage/emulated/0/Android/data/com.tencent.mm/cache\n"
                + "/storage/emulated/0/Android/data/com.tencent.mobileqq/cache\n"
                + "/storage/emulated/0/Android/data/com.xingin.xhs/cache\n"
                + "/storage/emulated/0/Android/data/com.ss.android.ugc.aweme/cache\n"
                + "/storage/emulated/0/Android/data/com.smile.gifmaker/cache\n"
                + "/storage/emulated/0/.thumbnails\n"
                + "/storage/emulated/0/.trash\n"
                + "/storage/emulated/0/LOST.DIR";
    }
}