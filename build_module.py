# -*- coding: utf-8 -*-
"""
把 adgod.apk 打成 Magisk / KernelSU / APatch 模块 ZIP（可复现构建）。

可复现约定（改这些地方前先想清楚）：
  * 条目顺序固定：adgod.apk -> module.prop -> customize.sh -> README.md
    -> uninstall.sh -> META-INF/com/google/android/update-binary
    -> META-INF/com/google/android/updater-script
  * ZIP 内时间戳固定 2026-01-01 00:00:00（与构建时间无关）
  * 压缩级别固定 9，全部 DEFLATE；条目权限位固定（0644 / 脚本 0755）
  * 条目名强制 ASCII，UTF-8 标志位（0x0800）恒为 0
    —— 历史坑：中文文件名会带上 0x0800，Windows 自带解压直接打不开
  * 不在 new_app/build 落任何文件（共享构建目录，容易与其它构建抢锁），
    整个 ZIP 在内存里拼好一次写出

用法：
    python build_module.py
    python build_module.py --check       只做静态校验，不写 ZIP
"""
import hashlib
import os
import re
import sys
import zipfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
APK = os.path.join(HERE, "adgod.apk")
OUT = os.path.join(HERE, "adgod_v3.4.9.zip")

ZIP_DATE = (2026, 1, 1, 0, 0, 0)
ZIP_LEVEL = 9

ORDER = [
    "adgod.apk",
    "module.prop",
    "customize.sh",
    "README.md",
    "uninstall.sh",
    "META-INF/com/google/android/update-binary",
    "META-INF/com/google/android/updater-script",
]

MODULE_PROP = """id=adgod
name=adgod
version=3.4.9
versionCode=51
author=YG
description=极致 root 清理：17 项清理/优化 + 5 项分析，定时/回收站/勾选删除，纯本地无联网。刷入后自动安装 adgod。
"""

# customize.sh 模板。__ALIAS_RESTORE__ 由 build_module 按实际别名映射替换；
# 没有任何中文文件名时替换成一行注释，脚本行为不变。
CUSTOMIZE = r"""#!/sbin/sh
# adgod 3.4.9 模块安装脚本（Magisk / KernelSU / APatch 通用）
# 由 build_module.py 生成：只用 POSIX sh + busybox 工具，不用 set -e。
SKIPUNZIP=0

MODPATH="${MODPATH:-/data/adb/modules/adgod}"
# 每次安装用独立临时目录（$$ 区分并发安装），装完即删；绝不复用 /data/local/tmp
# 里的旧残留 APK（旧版脚本的固定路径 adgod.apk 有装到陈旧文件的风险）。
INSTALL_ROOT="/data/local/tmp"
TMP_DIR="$INSTALL_ROOT/.adgod-install.$$"
TMP_APK="$TMP_DIR/adgod.apk"
DL_APK="/sdcard/Download/adgod.apk"
MODULE_APK="$MODPATH/adgod.apk"

# ui_print：框架提供了就沿用（Magisk App 内安装会显示到界面），否则退化成 echo
if command -v ui_print >/dev/null 2>&1; then
  :
else
  ui_print() { echo "$1"; }
fi

say() { ui_print "- $1"; }

# 打包时非 ASCII 文件名被换成了 ASCII 别名，安装时还原回原名
restore_ascii_aliases() {
__ALIAS_RESTORE__
  :
}

# recovery 里没有 package manager，不能 pm install
in_recovery() {
  if [ "${BOOTMODE:-}" = "true" ]; then
    return 1
  fi
  if [ -x "/system/bin/pm" ] && [ -d "/data/adb" ]; then
    return 1
  fi
  return 0
}

set_perm_recursive() {
  target="$1"
  [ -d "$target" ] || return 0
  find "$target" -type d -exec chmod 0755 {} \; 2>/dev/null
  find "$target" -type f -exec chmod 0644 {} \; 2>/dev/null
  chmod 0755 "$target/customize.sh" 2>/dev/null
  chmod 0755 "$target/uninstall.sh" 2>/dev/null
  chown -R 0:0 "$target" 2>/dev/null
  if [ "${KSU:-}" != "true" ]; then
    chcon -R u:object_r:magisk_file:s0 "$target" 2>/dev/null
  fi
}

copy_to_download() {
  src="$1"
  mkdir -p "/sdcard/Download" 2>/dev/null
  if cp -f "$src" "$DL_APK" 2>/dev/null; then
    chmod 0644 "$DL_APK" 2>/dev/null
    say "已把 APK 复制到 $DL_APK"
    say "请在文件管理器里手动点一下安装（需允许未知来源）"
    return 0
  fi
  ui_print "  ! 无法写入 $DL_APK，请从 $src 手动复制安装"
  return 1
}

ui_print "********************************************"
ui_print "           adgod 3.4.9"
ui_print "     纯本地清理引擎 · 无服务器 · 无激活码"
ui_print "********************************************"

if [ "${KSU:-}" = "true" ]; then
  say "平台: KernelSU ${KSU_VER:-unknown}"
elif [ -n "${APATCH:-}" ]; then
  say "平台: APatch ${APATCH_VER:-unknown}"
else
  say "平台: Magisk ${MAGISK_VER:-unknown}"
fi

restore_ascii_aliases

if [ ! -f "$MODULE_APK" ]; then
  ui_print "  ! 模块内缺少 adgod.apk，跳过自动安装"
else
  chmod 0644 "$MODULE_APK" 2>/dev/null
  if in_recovery; then
    say "recovery 环境：不调用 pm，直接复制 APK"
    copy_to_download "$MODULE_APK"
  else
    # 旧版本残留的一次性清理（旧脚本固定路径 /data/local/tmp/adgod.apk 不被
    # adgod_* 通配命中，需单独清理）；本次安装一律使用独立临时目录。
    rm -f "$INSTALL_ROOT/adgod.apk" "$INSTALL_ROOT"/adgod_* 2>/dev/null
    rm -rf "$TMP_DIR" 2>/dev/null
    if mkdir -p "$TMP_DIR" 2>/dev/null \
       && cp -f "$MODULE_APK" "$TMP_APK" 2>/dev/null \
       && [ -f "$TMP_APK" ] && cmp -s "$MODULE_APK" "$TMP_APK" 2>/dev/null; then
      chmod 0644 "$TMP_APK" 2>/dev/null
      say "安装控制面板（pm install -r -d --user 0）..."
      if pm install -r -d --user 0 "$TMP_APK" >/dev/null 2>&1; then
        say "安装成功，用户数据已保留"
      else
        # 安装失败绝不卸载旧版应用：失败只中止本次更新，旧版本与用户数据
        # （规则/统计/日志）保持不动，APK 复制到 Download 供手动安装。
        ui_print "  ! 自动安装失败，旧版本与用户数据保持不动"
        copy_to_download "$MODULE_APK"
      fi
    else
      ui_print "  ! 无法复制并校验 APK 到临时目录"
      copy_to_download "$MODULE_APK"
    fi
    rm -rf "$TMP_DIR" 2>/dev/null
  fi
fi

say "修正模块权限（目录 0755 / 文件 0644，APK 0644）"
set_perm_recursive "$MODPATH"
chmod 0755 "$MODPATH/customize.sh" 2>/dev/null
chmod 0755 "$MODPATH/uninstall.sh" 2>/dev/null

ui_print "********************************************"
ui_print "         安装完成：重启后生效"
ui_print "********************************************"
"""

# 卸载脚本：Magisk 在删除模块前执行该文件
UNINSTALL = r"""#!/sbin/sh
# adgod 3.4.9 卸载清理
PKG="com.adgod.app"

rm -f /data/local/tmp/adgod_* 2>/dev/null
rm -f /data/local/tmp/adgod.apk 2>/dev/null

if command -v pm >/dev/null 2>&1; then
  pm uninstall "$PKG" >/dev/null 2>&1
fi
exit 0
"""

README = """adgod 3.4.9
=================

一个完全本地的 Android root 清理工具。22 项能力（17 清理/优化 + 5 分析），
全部通过 root shell 执行，不联网、不登录、没有激活码、没有服务器。

刷入方式
--------
Magisk / KernelSU / APatch 里直接刷这个 ZIP，脚本会自动 pm install 安装控制面板。
如果自动安装失败，不会卸载旧版本，用户数据不受影响；APK 会复制到
/sdcard/Download/adgod.apk，手动点一下即可。
recovery 下刷入不会调用 pm，同样会把 APK 放到 /sdcard/Download/adgod.apk。

首次使用
--------
1. 打开 adgod，顶部应显示「ROOT 已授权」；没有就点一下重试。
2. 首页点「开始一键清理」，或在下方逐项清理。
3. 「设置 → 编辑配置文件」可以改所有规则，改完立即生效。

22 项能力
---------
基础：规则垃圾、碎片文件、空文件、日志缓存、脏块整理
缓存：应用缓存、系统缓存、微信、QQ/TIM、短视频
优化：Dex2oat 编译、数据库优化、文件归类、MounterMover、
      安装包勾选清理、缩略图清理、数据库瘦身
分析：重复文件(SHA256)、大文件、残留扫描、存储分析、旧文件报告
      （重复/残留/旧文件可点「处理」勾选删除）

说明
----
配置文件.md 可开定时任务、完成通知、回收站（删除先移入
/storage/emulated/0/.adgod-trash，可恢复/清空）。默认直接删除不可撤销。
7 份规则全部明文可改，位置在 设置 → 编辑配置文件。
"""

UPDATE_BINARY = ('OUTFD=$2\nZIPFILE=$3\numask 022\n\n'
                 '. /data/adb/magisk/util_functions.sh\n'
                 'if [ ! -f /data/adb/magisk/util_functions.sh ] || [ $MAGISK_VER_CODE -le 20400 ]; then\n'
                 '    echo - Please install Magisk v20.4+!\n    exit 1\nfi\ninstall_module\n')

UPDATER_SCRIPT = "#MAGISK\n"

REQUIRED_PROP = ("id", "name", "version", "versionCode", "author", "description")
# customize.sh 出门前的自检：这些字符串少了就是功能退化
REQUIRED_CUST = (
    "SKIPUNZIP=0",
    'MODPATH="',
    "pm install -r -d --user 0",
    '"/sdcard/Download/adgod.apk"',
    "BOOTMODE",
    "in_recovery",
    "cmp -s",
    "0644",
    "0755",
    "ui_print",
)
# customize.sh 禁止出现的片段：安装失败路径不得卸载旧应用（会把用户的
# 规则/统计/日志连数据一起删掉）；pm uninstall 只允许出现在 uninstall.sh。
REQUIRED_CUST_ABSENT = ("pm uninstall",)


def fail(msg):
    print("\n[错误] " + msg, file=sys.stderr)
    print("打包失败，退出码 1。", file=sys.stderr)
    raise SystemExit(1)


def log(msg):
    print("  " + msg)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def ascii_alias(name):
    """把带非 ASCII 分量的条目名换成确定性 ASCII 别名。"""
    parts = []
    for part in name.split("/"):
        if part.isascii():
            parts.append(part)
            continue
        stem, ext = os.path.splitext(part)
        if not stem:
            stem = "z"
        parts.append("z_" + hashlib.sha1(part.encode("utf-8")).hexdigest()[:10] + ext)
    return "/".join(parts)


def validate_module_prop(text):
    pairs = {}
    for raw in text.split("\n"):
        line = raw.rstrip("\r")
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            fail("module.prop 行格式非法（缺少 '='）：%r" % line)
        key, value = line.split("=", 1)
        pairs[key.strip()] = value.strip()

    missing = [k for k in REQUIRED_PROP if not pairs.get(k)]
    if missing:
        fail("module.prop 缺少必填字段：%s（现有：%s）" %
             (", ".join(missing), ", ".join(sorted(pairs))))
    vc = pairs["versionCode"]
    if not re.fullmatch(r"\d+", vc):
        fail("module.prop 的 versionCode 必须是整数，当前为 %r" % vc)
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9._-]{1,63}", pairs["id"]):
        fail("module.prop 的 id 非法（需字母开头，只含字母/数字/._-）：%r" % pairs["id"])
    if "\r" in text:
        fail("module.prop 含 CRLF，Magisk 解析会带上 \\r，必须用 LF")
    return pairs


def check_apk(path):
    if not os.path.exists(path):
        fail("APK 不存在：%s\n请先运行 new_app/build.py（本脚本不负责编译 APK）" % path)
    if not zipfile.is_zipfile(path):
        fail("APK 不是合法 ZIP（可能被截断）：%s" % path)
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        if "AndroidManifest.xml" not in names:
            fail("APK 内缺少 AndroidManifest.xml：%s" % path)
        if "classes.dex" not in names:
            fail("APK 内缺少 classes.dex：%s" % path)
    with open(path, "rb") as fh:
        data = fh.read()
    if not data:
        fail("APK 是空文件：%s" % path)
    return data


def build_entries(apk_bytes, prop_text, cust_text, readme_text, uninst_text):
    """按固定顺序产出 (name, data, mode)。"""
    items = [
        ("adgod.apk", apk_bytes, 0o644),
        ("module.prop", prop_text.encode("utf-8"), 0o644),
        ("customize.sh", cust_text.encode("utf-8"), 0o755),
        ("README.md", readme_text.encode("utf-8"), 0o644),
        ("uninstall.sh", uninst_text.encode("utf-8"), 0o755),
        ("META-INF/com/google/android/update-binary", UPDATE_BINARY.encode("utf-8"), 0o755),
        ("META-INF/com/google/android/updater-script", UPDATER_SCRIPT.encode("utf-8"), 0o644),
    ]

    entries = []
    aliases = []
    for name, data, mode in items:
        target = ascii_alias(name)
        if target != name:
            aliases.append((target, name))
        entries.append((target, data, mode))

    # 固定顺序在前，额外文件按名字排序追加（本仓库目前没有额外文件）
    rank = {n: i for i, n in enumerate(ORDER)}
    for name, _data, _mode in entries:
        if name not in rank:
            fail("条目 %s 不在固定顺序表 ORDER 中，请同步更新 ORDER" % name)
    entries.sort(key=lambda e: rank[e[0]])
    return entries, aliases


def render_customize(aliases):
    if aliases:
        lines = ["  # 还原打包时被 ASCII 化的文件名"]
        for alias, original in aliases:
            lines.append('  if [ -f "$MODPATH/%s" ]; then' % alias)
            lines.append('    mv -f "$MODPATH/%s" "$MODPATH/%s" 2>/dev/null' % (alias, original))
            lines.append("  fi")
        block = "\n".join(lines)
    else:
        block = "  # 打包时未发现非 ASCII 文件名，无需还原"
    return CUSTOMIZE.replace("__ALIAS_RESTORE__", block)


def write_zip(path, entries):
    if os.path.exists(path):
        os.remove(path)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=ZIP_LEVEL) as z:
        for name, data, mode in entries:
            zi = zipfile.ZipInfo(name, date_time=ZIP_DATE)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.create_system = 0          # MS-DOS，跨平台最稳
            zi.external_attr = (0o100000 | mode) << 16
            zi.internal_attr = 0
            zi.flag_bits = 0             # 显式清零，杜绝 0x0800
            z.writestr(zi, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=ZIP_LEVEL)


def audit_zip(path, expected):
    problems = []
    with zipfile.ZipFile(path) as z:
        bad = z.testzip()
        if bad is not None:
            problems.append("CRC 损坏条目：%s" % bad)
        infos = z.infolist()
        names = [i.filename for i in infos]
        if names != expected:
            problems.append("条目顺序不符：%s" % names)
        if len(set(names)) != len(names):
            problems.append("存在重复条目")
        for i in infos:
            if not i.filename.isascii():
                problems.append("非 ASCII 条目名：%s" % i.filename)
            if i.flag_bits & 0x0800:
                problems.append("条目带 UTF-8 标志位：%s (0x%04x)" % (i.filename, i.flag_bits))
            if i.flag_bits != 0:
                problems.append("条目 flag_bits 非 0：%s (0x%04x)" % (i.filename, i.flag_bits))
            if i.date_time != ZIP_DATE:
                problems.append("时间戳未固定：%s -> %s" % (i.filename, i.date_time))
            if i.compress_type != zipfile.ZIP_DEFLATED:
                problems.append("未用 DEFLATE：%s" % i.filename)
            if i.filename.endswith("/"):
                problems.append("出现目录条目：%s" % i.filename)
    if problems:
        fail("ZIP 自检失败：\n" + "\n".join("  - " + p for p in problems))


def parse_args(argv):
    global APK, OUT
    check_only = False
    it = iter(range(len(argv)))
    for i in it:
        a = argv[i]
        if a == "--apk": APK = argv[next(it)]; continue
        if a == "--out": OUT = argv[next(it)]; continue
        if a in ("-h", "--help"):
            print(__doc__.strip())
            raise SystemExit(0)
        if a in ("--check", "--dry-run"):
            check_only = True
            continue
        print("未知参数：%s" % a, file=sys.stderr)
        raise SystemExit(2)
    return check_only


def main():
    check_only = parse_args(sys.argv[1:])

    print("=" * 64)
    print("adgod 3.4.9 模块打包（可复现）")
    print("=" * 64)

    apk_bytes = check_apk(APK)
    apk_sha = sha256_bytes(apk_bytes)
    log("APK: %s" % APK)
    log("APK 大小 %d B  SHA256 %s" % (len(apk_bytes), apk_sha))

    pairs = validate_module_prop(MODULE_PROP)
    log("module.prop 字段齐全：%s（versionCode=%s）" %
        (", ".join(REQUIRED_PROP), pairs["versionCode"]))

    cust_text = render_customize(alias_pairs())
    lost = [s for s in REQUIRED_CUST if s not in cust_text]
    if lost:
        fail("customize.sh 缺少关键片段：%s" % ", ".join(lost))
    banned = [s for s in REQUIRED_CUST_ABSENT if s in cust_text]
    if banned:
        fail("customize.sh 出现禁止片段（安装失败不得卸载旧应用）：%s" % ", ".join(banned))
    log("customize.sh 自检通过（%d 字）" % len(cust_text))

    entries, aliases = build_entries(apk_bytes, MODULE_PROP, cust_text, README, UNINSTALL)
    expected = [e[0] for e in entries]

    if aliases:
        log("非 ASCII 条目已改 ASCII 别名（customize.sh 会 mv 还原）：")
        for alias, original in aliases:
            print("      %s  ->  %s" % (original, alias))
    else:
        log("条目名全 ASCII，无需别名还原")

    log("固定条目顺序：")
    for i, name in enumerate(expected):
        print("      %2d. %s" % (i + 1, name))

    if check_only:
        print("\n--check 模式：校验全部通过，未写 ZIP、未写任何目录。")
        return

    write_zip(OUT, entries)
    audit_zip(OUT, expected)

    with open(OUT, "rb") as fh:
        data = fh.read()
    print("\n" + "=" * 64)
    log("模块 ZIP: %s" % OUT)
    log("大小: %d B（%.1f KB）" % (len(data), len(data) / 1024.0))
    log("SHA-256: %s" % sha256_bytes(data))
    log("条目数: %d" % len(entries))
    log("ZIP 内 APK SHA-256: %s" % apk_sha)
    print("  " + "-" * 60)
    with zipfile.ZipFile(OUT) as z:
        for info in z.infolist():
            print("  %-52s %8d  flag=0x%04x  dt=%04d-%02d-%02d %02d:%02d:%02d" % (
                info.filename, info.file_size, info.flag_bits,
                info.date_time[0], info.date_time[1], info.date_time[2],
                info.date_time[3], info.date_time[4], info.date_time[5]))
    print("=" * 64)
    print("BUILD OK（时间戳/顺序/压缩级别固定，重复打包 SHA-256 一致）")


def alias_pairs():
    """固定条目名里出现的非 ASCII 名字 -> (ASCII 别名, 原名)。"""
    pairs = []
    for name in ORDER:
        target = ascii_alias(name)
        if target != name:
            pairs.append((target, name))
    return pairs


if __name__ == "__main__":
    main()
