package com.adgod.app;

/**
 * 规则说明与填写模板（纯文本，离线内置）。
 * 每个键都与真正解析它的代码对齐，没有预留假键：
 *  - 配置文件.md → MainActivity.enabledIds / AdgodScheduler / Notifier / Cleaner 回收站
 *  - Dex2oat.md  → Cleaner.dex2Script（编译模式/编译应用/强制重新编译/加速编译）
 *  - 文件归类.md、MounterMover.md → Cleaner.sortScript 逐行解析 源|目标
 *  - 白名单.md、黑名单.md → Cleaner.readList 逐行解析路径
 *  - 扫描规则.md → Cleaner 分析阈值（重复最小MB/大文件阈值MB/旧文件天数/截图天数）
 */
public final class RuleDoc {

    private RuleDoc() {}

    private static final String[] INTERNAL = {
            "config.md", "dex2oat.md", "file_sort.md", "mounter_mover.md",
            "whitelist.md", "blacklist.md", "scan.md"
    };

    private static final String[] DISPLAY = {
            "配置文件.md", "Dex2oat.md", "文件归类.md", "MounterMover.md",
            "白名单.md", "黑名单.md", "扫描规则.md"
    };

    public static String intro() {
        return "adgod 的清理行为全部由本地 7 份 .md 规则文件驱动。\n"
                + "文件在应用私有目录 files/admin/，纯 UTF-8 文本；应用无网络权限。\n"
                + "\n【7 份文件各自管什么】\n"
                + "配置文件.md      一键清理开关、定时任务、通知、回收站、统计清零\n"
                + "Dex2oat.md       编译模式、目标应用、强制重新编译、加速编译\n"
                + "文件归类.md      「文件归类」的 源|目标 移动规则\n"
                + "MounterMover.md  聊天接收文件归档规则\n"
                + "白名单.md        永不删除的路径（前缀匹配，优先级最高）\n"
                + "黑名单.md        额外要清理的垃圾路径\n"
                + "扫描规则.md      分析页阈值（重复/大文件/旧文件/截图）\n"
                + "\n【怎么生效】\n"
                + "1) 点任务时现读文件，保存后下一次执行立即生效，不用重启。\n"
                + "2) 保存 配置文件.md 会自动重新排程定时任务。\n"
                + "3) 格式「键=值」一行一个，# 开头是注释；列表文件一行一条。\n"
                + "4) 一键清理任务开关缺行等于 1（开启），要关闭显式写 0；\n"
                + "   定时任务/通知/回收站等开关必须显式写 1，删行或写 0 都关闭。\n"
                + "\n【危险项】\n"
                + "· 黑名单写错目录会真删，只写确定是缓存的路径。\n"
                + "· 系统缓存清理会清 tombstones/anr/dropbox，排障前先别跑。\n"
                + "· 定时任务默认关闭；开启后到点自动删，先确认开关表无误。\n"
                + "· 回收站=0 时删除不可撤销；怕误删就开回收站。\n"
                + "· 「恢复默认」覆盖全部 7 份文件，先复制出自己的修改。";
    }

    public static String docFor(String displayName) {
        if (displayName == null || displayName.length() == 0) return intro();
        String key = toDisplay(displayName);
        if ("配置文件.md".equals(key)) return config();
        if ("Dex2oat.md".equals(key)) return dex();
        if ("文件归类.md".equals(key)) return sort();
        if ("MounterMover.md".equals(key)) return mover();
        if ("白名单.md".equals(key)) return white();
        if ("黑名单.md".equals(key)) return black();
        if ("扫描规则.md".equals(key)) return scan();
        return intro();
    }

    private static String toDisplay(String name) {
        if (name == null || name.length() == 0) return "";
        String d = name.trim();
        int cut = Math.max(d.lastIndexOf('/'), d.lastIndexOf('\\'));
        if (cut >= 0) d = d.substring(cut + 1);
        for (int i = 0; i < INTERNAL.length; i++) {
            if (INTERNAL[i].equalsIgnoreCase(d)) return DISPLAY[i];
        }
        for (int i = 0; i < DISPLAY.length; i++) {
            if (DISPLAY[i].equals(d)) return DISPLAY[i];
        }
        if (!(d.length() >= 3 && d.charAt(d.length() - 1) == 'd'
                && d.charAt(d.length() - 2) == 'm' && d.charAt(d.length() - 3) == '.')) {
            for (int i = 0; i < INTERNAL.length; i++) {
                if (INTERNAL[i].equalsIgnoreCase(d + ".md")) return DISPLAY[i];
            }
        }
        return d;
    }

    private static String config() {
        return "【配置文件.md】一键清理总开关表\n\n"
                + "作用：决定「一键清理」执行哪些任务；单项按钮不受此表限制。\n"
                + "缺键规则：任务开关整行删掉等于 1，关闭写 0；\n"
                + "定时任务/通知/回收站等必须显式写 1，删行或写 0 都关闭。\n\n"
                + "【任务开关】清理垃圾/扫描清理/清理空文件/清理脏块/logcat清理/\n"
                + "应用缓存清理/系统缓存清理/微信清理/QQ清理/短视频清理/\n"
                + "数据库优化/自动编译/文件归类/文件归档/安装包清理/缩略图清理/数据库瘦身/内存整理/空文件夹清理/日志文件清理\n"
                + "（安装包清理与日志文件清理需先扫描逐项勾选，一键清理会自动跳过）\n\n"
                + "【定时任务】定时任务=1 才生效；每项还要自己的开关=1。\n"
                + "时间键：垃圾时间/扫描时间/空文件时间/脏块检查时间/logcat时间/\n"
                + "应用缓存时间/系统缓存时间/微信时间/QQ时间/短视频时间/\n"
                + "数据库时间/归类时间，格式 H:mm，每天到点执行，重启自动恢复。\n"
                + "系统省电/Doze 下可能延后数分钟至一小时以上；时区/时间变更、应用更新后自动重排。\n\n"
                + "【其它】\n"
                + "脏段完成阈值=100  脏段低于此数跳过 GC（读不到则照常执行）\n"
                + "通知=1            清理完成后发系统通知（需通知权限）\n"
                + "统计清零=0        设 1 后下次打开清零累计统计并自动改回 0\n"
                + "回收站=0          1=删除先移入 .adgod-trash，可恢复/清空\n"
                + "SQLite额外优化=0  1=数据库优化时额外 VACUUM（更慢）\n\n"
                + "【可复制模板】\n"
                + "清理垃圾=1\n扫描清理=1\n清理空文件=1\n清理脏块=1\nlogcat清理=1\n"
                + "应用缓存清理=0\n系统缓存清理=0\n微信清理=0\nQQ清理=0\n短视频清理=0\n"
                + "数据库优化=0\n自动编译=0\n文件归类=0\n文件归档=0\n"
                + "安装包清理=0\n缩略图清理=0\n数据库瘦身=0\n内存整理=0\n空文件夹清理=0\n日志文件清理=0\n"
                + "定时任务=0\n垃圾时间=1:21\n扫描时间=02:30\n脏块检查时间=1:25\n空文件时间=1:20\n"
                + "logcat时间=2:35\n数据库时间=2:35\n短视频时间=2:35\n微信时间=1:35\nQQ时间=1:30\n"
                + "应用缓存时间=3:30\n系统缓存时间=7:35\n归类时间=02:36\n"
                + "脏段完成阈值=100\n通知=1\n统计清零=0\n回收站=0\nSQLite额外优化=0";
    }

    private static String dex() {
        return "【Dex2oat.md】应用编译优化\n\n"
                + "是否参与一键清理由 配置文件.md「自动编译」决定；单项按钮随时可点。\n\n"
                + "【字段说明】\n"
                + "编译模式=speed-profile  speed-profile/speed/verify/quicken/everything，填错按 speed-profile\n"
                + "编译应用=app           app/all=全部第三方应用；其它值按包名通配，如 com.tencent.*\n"
                + "强制重新编译=1         1=带 -f 强制重编；0=只补编译未编译的\n"
                + "加速编译=1             1=优先 -j 4 多线程，失败自动单线程重试\n\n"
                + "实际命令：cmd package compile -m <模式> [-f] [-j 4] <包名>，跳过 adgod 自身。\n"
                + "speed/everything 可能跑 3~10 分钟并占临时空间，低电量不要跑。\n\n"
                + "【可复制模板】\n编译模式=speed-profile\n编译应用=app\n强制重新编译=1\n加速编译=1";
    }

    private static String sort() {
        return "【文件归类.md】下载目录自动归类\n\n"
                + "格式：每行 源路径|目标目录（支持全角｜、空格分隔）；# 注释。\n"
                + "只接受 /storage/emulated/0/ 下绝对路径；目标在源里面自动跳过。\n"
                + "源是目录→只移动第一层文件；源是文件→直接移动；目标自动创建。\n"
                + "同名文件不覆盖：自动改名加时间戳前缀。只移动不删除。\n\n"
                + "【可复制模板】\n"
                + "/storage/emulated/0/Pictures/Screenshots|/storage/emulated/0/Pictures/截图\n"
                + "/storage/emulated/0/DCIM/Screenshots|/storage/emulated/0/Pictures/截图";
    }

    private static String mover() {
        return "【MounterMover.md】聊天接收文件归档\n\n"
                + "格式与文件归类相同：源路径|目标目录。只移动不删除，同名不覆盖。\n"
                + "不按扩展名过滤，源目录第一层文件全部搬走；下载中不要执行。\n\n"
                + "【可复制模板】\n"
                + "/storage/emulated/0/tencent/QQfile_recv|/storage/emulated/0/Download/QQ\n"
                + "/storage/emulated/0/tencent/Timfile_recv|/storage/emulated/0/Download/QQ\n"
                + "/storage/emulated/0/tencent/MicroMsg/Download|/storage/emulated/0/Download/WeChat\n"
                + "/storage/emulated/0/Telegram|/storage/emulated/0/Download/Telegram\n"
                + "/storage/emulated/0/tencent/yingyongbao|/storage/emulated/0/Download/应用宝";
    }

    private static String white() {
        return "【白名单.md】永不删除的路径\n\n"
                + "一行一条路径，前缀匹配（忽略大小写），不支持通配符。\n"
                + "作用域：只对「规则垃圾清理」生效，优先级最高。\n"
                + "可选首行 开关=0：整份白名单被忽略。\n\n"
                + "【可复制模板】\n"
                + "/storage/emulated/0/DCIM\n/storage/emulated/0/Pictures\n"
                + "/storage/emulated/0/Documents\n/storage/emulated/0/Music\n"
                + "/storage/emulated/0/Download\n/storage/emulated/0/tencent/MicroMsg";
    }

    private static String black() {
        return "【黑名单.md】额外要清理的垃圾路径\n\n"
                + "一行一条，目录或文件都行；# 注释。\n"
                + "只接受 /storage/emulated/0/ 与 /data/local/tmp/ 下路径；\n"
                + "相册/视频/音乐/Download 整目录会被安全边界拒绝。\n"
                + "通配符只有 /data/local/tmp/ 下支持，如 /data/local/tmp/adgod_*。\n"
                + "命中白名单的条目跳过；目录内的白名单子路径在删除时仍受保护。首行 开关=0 整份忽略。\n\n"
                + "【可复制模板】\n"
                + "/storage/emulated/0/Android/data/com.tencent.mm/cache\n"
                + "/storage/emulated/0/.thumbnails\n/storage/emulated/0/.trash\n"
                + "/storage/emulated/0/LOST.DIR";
    }

    private static String scan() {
        return "【扫描规则.md】分析页阈值\n\n"
                + "重复最小MB=1     重复扫描只比对大于此 MB 的文件（SHA256 验真）\n"
                + "大文件阈值MB=50  大文件分析只列大于此 MB 的文件（TOP100）\n"
                + "旧文件天数=90    Download 大于 10MB 且超过此天数未动\n"
                + "截图天数=180     截图目录超过此天数未动\n\n"
                + "分析八项只报告；重复/残留/旧文件/缓存排行/失效链接点「处理」勾选后才删。\n"
                + "回收站目录 .adgod-trash 永不参与扫描。\n\n"
                + "【可复制模板】\n重复最小MB=1\n大文件阈值MB=50\n旧文件天数=90\n截图天数=180";
    }
}
