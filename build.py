# -*- coding: utf-8 -*-
"""
Aurora 3.0 APK 构建脚本（加固版）

链路：
    aapt2 link（--manifest + -A assets） -> javac(argfile) -> d8
    -> 注入 classes.dex -> zipalign -> apksigner sign -> apksigner verify

用法（在任意目录）：
    python aurora_work/new_app/build.py           完整构建
    python aurora_work/new_app/build.py --check   只检查工具链，不写任何目录
    python aurora_work/new_app/build.py --help

关键约定：
  * apksigner 必须走 `java -jar <build-tools>/lib/apksigner.jar`；
    build-tools 自带的 apksigner.bat 依赖 JAVA_HOME，在本机会直接失败。
  * 清理只删本脚本自己的产物（build/ 与 out/ 下的已知文件名），
    绝不对 new_app 或 aurora_work 做 rmtree —— 那些目录与其他构建共享。
  * javac 用 argfile 传源码，路径统一正斜杠（反斜杠在 argfile 里是转义符）。
  * assets 中出现中文/非 ASCII 文件名时，APK 内改用 ASCII 别名，
    映射写入 build/asset_alias.json 并打印警告（Windows 解压与 aapt2 兼容性）。
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))

# 工具链路径：默认值可用环境变量覆盖，方便换机 / 换 SDK 版本
JDK_BIN = os.environ.get("AURORA_JDK_BIN", r"C:\BuildTools\jdk-17.0.13+11\bin")
SDK_ROOT = os.environ.get("AURORA_SDK_ROOT", r"C:\BuildTools\android-sdk")
BUILD_TOOLS = os.environ.get(
    "AURORA_BUILD_TOOLS", os.path.join(SDK_ROOT, "build-tools", "35.0.0"))
ANDROID_JAR = os.environ.get(
    "AURORA_ANDROID_JAR", os.path.join(SDK_ROOT, "platforms", "android-35", "android.jar"))

JAVA = os.path.join(JDK_BIN, "java.exe")
JAVAC = os.path.join(JDK_BIN, "javac.exe")
KEYTOOL = os.path.join(JDK_BIN, "keytool.exe")
AAPT2 = os.path.join(BUILD_TOOLS, "aapt2.exe")
ZIPALIGN = os.path.join(BUILD_TOOLS, "zipalign.exe")
APKSIGNER = os.path.join(BUILD_TOOLS, "lib", "apksigner.jar")
D8_JAR = os.path.join(BUILD_TOOLS, "lib", "d8.jar")

MANIFEST = os.path.join(HERE, "AndroidManifest.xml")
SRC = os.path.join(HERE, "src")
ASSETS = os.path.join(HERE, "assets")
BUILD = os.path.join(HERE, "build")
OUT = os.path.join(HERE, "out")
KEYSTORE = os.path.join(HERE, "reborn.keystore")

KS_PASS = "android"
KS_ALIAS = "reborn"

TOOL_HINT = ("请安装 Android SDK build-tools 35.0.0（含 aapt2/zipalign/lib/d8.jar/"
             "apksigner.jar）与 JDK 17，或用环境变量覆盖路径：AURORA_JDK_BIN、"
             "AURORA_SDK_ROOT、AURORA_BUILD_TOOLS、AURORA_ANDROID_JAR。")

# 本脚本自己的产物：只清这些，不动目录本身以外的东西
BUILD_ARTIFACTS = [os.path.join(BUILD, n) for n in (
    "base.apk", "classes", "dex", "assets_ascii", "sources.txt",
    "unsigned.apk", "aligned.apk", "asset_alias.json", "res.zip")]
OUT_ARTIFACTS = [os.path.join(OUT, "Aurora3.apk"),
                 os.path.join(OUT, "Aurora3.apk.idsig"),
                 os.path.join(OUT, "Aurora3.apk.sha256")]


def log(msg):
    print("  " + msg)


def fail(msg):
    print("\n[错误] " + msg, file=sys.stderr)
    print("构建失败，退出码 1。", file=sys.stderr)
    raise SystemExit(1)


def print_help():
    print(__doc__.strip())
    print("")
    print("当前工具链路径：")
    for label, path in tool_table():
        print("  %-14s %s" % (label, path))


def fmt(cmd):
    return " ".join('"%s"' % c if " " in c else c for c in cmd)


def run(cmd, cwd=None, quiet=False):
    """跑命令；任何非零退出都直接失败（中文报错 + exit 1）。"""
    if not quiet:
        log("$ " + fmt(cmd))
    try:
        p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError as e:
        fail("无法执行：%s（%s）" % (cmd[0], e))
    out = (p.stdout or b"").decode("utf-8", "replace")
    if out.strip() and (p.returncode != 0 or not quiet):
        for line in out.strip().splitlines():
            print("      " + line)
    if p.returncode != 0:
        fail("命令失败（exit=%d）：%s" % (p.returncode, fmt(cmd)))
    return out


def run_soft(cmd, quiet=False):
    """跑命令但不因非零退出终止，返回 (rc, output)，用于带降级路径的步骤。"""
    if not quiet:
        log("$ " + fmt(cmd))
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError as e:
        return -1, "无法执行：%s（%s）" % (cmd[0], e)
    return p.returncode, (p.stdout or b"").decode("utf-8", "replace")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def tool_table():
    return [
        ("java", JAVA),
        ("javac", JAVAC),
        ("keytool", KEYTOOL),
        ("aapt2", AAPT2),
        ("d8.jar", D8_JAR),
        ("zipalign", ZIPALIGN),
        ("apksigner.jar", APKSIGNER),
        ("android.jar", ANDROID_JAR),
    ]


def check_tools(need_keytool=True):
    """显式检查所有工具路径，缺失时打印中文错误并 exit 1。"""
    print("[工具链检查]")
    missing = []
    optional = []
    for label, path in tool_table():
        exists = os.path.isfile(path)
        if label == "keytool" and not need_keytool:
            # 已有 keystore 时 keytool 只是可选（签名用 apksigner + java）
            if not exists:
                print("  WARN %-14s %s" % (label, path))
                continue
        print("  %-4s %-14s %s" % ("OK" if exists else "MISS", label, path))
        if not exists:
            if label == "keytool" and not need_keytool:
                optional.append((label, path))
            else:
                missing.append((label, path))

    if optional:
        log("%d 个可选工具缺失（不影响本次构建）：%s" %
            (len(optional), ", ".join(l for l, _ in optional)))

    if missing:
        detail = "\n".join("  - %s -> %s" % (l, p) for l, p in missing)
        fail("工具链缺失 %d 项：\n%s\n%s" % (len(missing), detail, TOOL_HINT))
    log("工具链 OK")


def _norm(path):
    return os.path.normcase(os.path.abspath(path))


def safe_clean(paths):
    """只删除位于 new_app 之内、且不是 new_app / aurora_work 本身的产物路径。"""
    here = _norm(HERE)
    root = _norm(ROOT)
    for p in paths:
        ap = _norm(p)
        if ap in (here, root):
            fail("拒绝删除目录：%s（只允许删除本脚本自己的构建产物）" % p)
        if not (ap.startswith(here + os.sep)):
            fail("拒绝删除越界路径：%s（只允许删除 %s 下的产物）" % (p, HERE))
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p, ignore_errors=True)
        elif os.path.lexists(p):
            os.remove(p)


def java_files():
    out = []
    if not os.path.isdir(SRC):
        return out
    for base, _dirs, files in os.walk(SRC):
        for f in files:
            if f.endswith(".java"):
                out.append(os.path.join(base, f))
    return sorted(out)


def to_posix(path):
    """argfile 里反斜杠是转义符，必须统一正斜杠。"""
    return os.path.abspath(path).replace("\\", "/")


def stage_assets():
    """返回 (aapt2 -A 目录, 别名映射)。非 ASCII 文件名 -> ASCII 别名副本。"""
    if not os.path.isdir(ASSETS):
        return None, {}

    rels = []
    for base, _dirs, files in os.walk(ASSETS):
        for f in files:
            rels.append(os.path.relpath(os.path.join(base, f), ASSETS).replace("\\", "/"))
    rels.sort()
    if not rels:
        return ASSETS, {}

    bad = [r for r in rels if not r.isascii()]
    if not bad:
        log("assets 全为 ASCII 名（%d 个文件），直接打包" % len(rels))
        return ASSETS, {}

    stage = os.path.join(BUILD, "assets_ascii")
    if os.path.isdir(stage):
        shutil.rmtree(stage, ignore_errors=True)
    mapping = {}
    for rel in rels:
        alias_parts = []
        for part in rel.split("/"):
            if part.isascii():
                alias_parts.append(part)
            else:
                stem, ext = os.path.splitext(part)
                if not stem:
                    stem = "z"
                alias_parts.append("z_" + hashlib.sha1(part.encode("utf-8")).hexdigest()[:10] + ext)
        alias_rel = "/".join(alias_parts)
        mapping[alias_rel] = rel
        dst = os.path.join(stage, *alias_rel.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(os.path.join(ASSETS, *rel.split("/")), dst)

    with open(os.path.join(BUILD, "asset_alias.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(mapping, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")

    print("[警告] assets 中有 %d 个非 ASCII 文件名，APK 内已换成 ASCII 别名：" % len(bad))
    for alias_rel in sorted(mapping):
        if mapping[alias_rel].isascii():
            continue
        print("      %s  ->  %s" % (mapping[alias_rel], alias_rel))
    print("      映射表：%s" % os.path.join(BUILD, "asset_alias.json"))
    print("      若 App 代码按中文名读 assets，请改用别名；更省事的做法是把源文件改成 ASCII 名。")
    return stage, mapping


def make_keystore():
    if os.path.exists(KEYSTORE):
        return
    if not os.path.isfile(KEYTOOL):
        fail("缺少 keystore 且找不到 keytool：%s\n%s" % (KEYTOOL, TOOL_HINT))
    log("生成 keystore: reborn.keystore")
    run([KEYTOOL, "-genkeypair", "-keystore", KEYSTORE, "-alias", KS_ALIAS,
         "-storepass", KS_PASS, "-keypass", KS_PASS, "-keyalg", "RSA",
         "-keysize", "2048", "-validity", "10000",
         "-dname", "CN=Aurora Reborn,O=Aurora,C=CN"])


def parse_args(argv):
    check_only = False
    for a in argv:
        if a in ("-h", "--help"):
            print_help()
            raise SystemExit(0)
        if a in ("--check", "--check-tools", "--check-toolchain"):
            check_only = True
            continue
        print("未知参数：%s" % a, file=sys.stderr)
        print_help()
        raise SystemExit(2)
    return check_only


def main():
    print("=" * 66)
    print("Aurora 3.0 构建（加固版）")
    print("=" * 66)

    check_only = parse_args(sys.argv[1:])
    need_keytool = not os.path.exists(KEYSTORE)
    check_tools(need_keytool=need_keytool)
    if not os.path.isfile(MANIFEST):
        fail("AndroidManifest.xml 不存在：%s" % MANIFEST)
    if check_only:
        print("\n工具链检查通过；--check 模式不执行构建，未写任何目录。")
        return

    # 0) 只清理自己的产物
    safe_clean(BUILD_ARTIFACTS + OUT_ARTIFACTS)
    os.makedirs(BUILD, exist_ok=True)
    os.makedirs(OUT, exist_ok=True)
    log("清理完成（仅删除 build/ 与 out/ 下本脚本产物）")

    # 1) aapt2 link（manifest + assets + 可选 res 资源，如图标）
    print("\n[1/6] aapt2 link")
    base_apk = os.path.join(BUILD, "base.apk")
    assets_dir, alias_map = stage_assets()
    res_zip = None
    res_dir = os.path.join(HERE, "res")
    if os.path.isdir(res_dir) and os.listdir(res_dir):
        res_zip = os.path.join(BUILD, "res.zip")
        run([AAPT2, "compile", "--dir", res_dir, "-o", res_zip])
        log("res 资源 = %d B" % os.path.getsize(res_zip))
    cmd = [AAPT2, "link", "-o", base_apk, "--manifest", MANIFEST,
           "-I", ANDROID_JAR, "--auto-add-overlay"]
    if res_zip:
        cmd.append(res_zip)
    if assets_dir:
        cmd += ["-A", assets_dir]
    run(cmd)
    if not os.path.exists(base_apk):
        fail("aapt2 未产出 base.apk")
    log("base.apk = %d B" % os.path.getsize(base_apk))

    # 2) javac（argfile + 正斜杠）
    print("\n[2/6] javac")
    classes = os.path.join(BUILD, "classes")
    os.makedirs(classes, exist_ok=True)
    srcs = java_files()
    if not srcs:
        fail("src/ 下没有 .java 文件：%s" % SRC)
    log("%d 个 java 文件" % len(srcs))
    argfile = os.path.join(BUILD, "sources.txt")
    with open(argfile, "w", encoding="utf-8", newline="\n") as f:
        for s in srcs:
            posix = to_posix(s)
            if '"' in posix:
                fail("源码路径含双引号，无法写入 javac argfile：%s" % posix)
            f.write('"%s"\n' % posix)
    run([JAVAC, "-encoding", "UTF-8", "-source", "8", "-target", "8",
         "-Xlint:-options", "-bootclasspath", ANDROID_JAR,
         "-d", classes, "@" + to_posix(argfile)])

    # 3) d8 -> classes.dex
    print("\n[3/6] d8 -> classes.dex")
    dexout = os.path.join(BUILD, "dex")
    os.makedirs(dexout, exist_ok=True)
    cls = []
    for base, _dirs, files in os.walk(classes):
        for f in files:
            if f.endswith(".class"):
                cls.append(os.path.join(base, f))
    cls.sort()
    if not cls:
        fail("javac 未产出任何 .class 文件，请检查源码与 android.jar")
    log("%d 个 class" % len(cls))

    head = [JAVA, "-cp", D8_JAR, "com.android.tools.r8.D8", "--release",
            "--min-api", "24", "--output", dexout]
    rc, out = run_soft(head + cls)
    if rc != 0:
        log("D8 首次调用失败，补 --lib android.jar 重试（Java 8 脱糖需要库路径）")
        shutil.rmtree(dexout, ignore_errors=True)
        os.makedirs(dexout, exist_ok=True)
        rc, out = run_soft(head + ["--lib", ANDROID_JAR] + cls)
    if out.strip():
        for line in out.strip().splitlines():
            print("      " + line)
    if rc != 0:
        fail("d8 失败（exit=%d）：\n%s" % (rc, out.strip()))

    dex = os.path.join(dexout, "classes.dex")
    if not os.path.exists(dex):
        fail("d8 未产出 classes.dex（目录：%s）" % dexout)
    with open(dex, "rb") as f:
        magic = f.read(8)
    if not magic.startswith(b"dex\n"):
        fail("classes.dex 头部魔数异常：%r" % magic)
    log("classes.dex = %d B（版本 %s）" %
        (os.path.getsize(dex), magic[4:7].decode("ascii", "replace")))

    # 4) 注入 classes.dex
    print("\n[4/6] 注入 classes.dex")
    unsigned = os.path.join(BUILD, "unsigned.apk")
    with zipfile.ZipFile(base_apk, "r") as zin:
        with zipfile.ZipFile(unsigned, "w", zipfile.ZIP_DEFLATED,
                             compresslevel=9) as zout:
            for it in zin.infolist():
                if it.filename == "classes.dex":
                    continue
                zout.writestr(it, zin.read(it.filename))
            zout.write(dex, "classes.dex")
    with zipfile.ZipFile(unsigned) as zc:
        unames = zc.namelist()
        if "classes.dex" not in unames:
            fail("注入失败：unsigned.apk 内没有 classes.dex")
        if "AndroidManifest.xml" not in unames:
            fail("注入失败：unsigned.apk 内没有 AndroidManifest.xml")
    log("unsigned.apk = %d B，条目 %d" % (os.path.getsize(unsigned), len(unames)))

    # 5) zipalign（优先 16K 页对齐，旧版 zipalign 回退 -p 4）
    print("\n[5/6] zipalign")
    aligned = os.path.join(BUILD, "aligned.apk")
    rc, out = run_soft([ZIPALIGN, "-f", "-P", "16", unsigned, aligned])
    if rc != 0:
        log("zipalign -P 16 不可用，回退 -p 4")
        rc, out = run_soft([ZIPALIGN, "-f", "-p", "4", unsigned, aligned])
    if out.strip() and rc == 0:
        for line in out.strip().splitlines():
            print("      " + line)
    if rc != 0:
        fail("zipalign 失败（exit=%d）：\n%s" % (rc, out.strip()))
    log("aligned.apk = %d B" % os.path.getsize(aligned))

    # 6) 签名 + 校验
    print("\n[6/6] apksigner 签名")
    make_keystore()
    final_apk = os.path.join(OUT, "Aurora3.apk")
    if os.path.exists(final_apk):
        os.remove(final_apk)
    run([JAVA, "-jar", APKSIGNER, "sign",
         "--ks", KEYSTORE, "--ks-key-alias", KS_ALIAS,
         "--ks-pass", "pass:" + KS_PASS, "--key-pass", "pass:" + KS_PASS,
         "--v1-signing-enabled", "true", "--v2-signing-enabled", "true",
         "--v3-signing-enabled", "true",
         "--out", final_apk, aligned])
    if not os.path.exists(final_apk):
        fail("apksigner 未产出 APK：%s" % final_apk)

    print("\n[校验] apksigner verify --print-certs")
    out = run([JAVA, "-jar", APKSIGNER, "verify", "--print-certs", final_apk],
              quiet=True)
    cert_sha = ""
    schemes = {}
    for line in out.splitlines():
        line = line.strip()
        m = re.search(r"certificate SHA-256 digest:\s*([0-9a-fA-F]{64})", line)
        if m and not cert_sha:
            cert_sha = m.group(1).lower()
        for v in ("v1", "v2", "v3"):
            m2 = re.search(r"Verified using %s scheme.*?:\s*(true|false)" % v, line)
            if m2:
                schemes[v] = m2.group(1)
        if "SHA-256" in line or "Verified" in line or "Number of signers" in line:
            print("      " + line)
    if not cert_sha:
        fail("apksigner verify 未输出证书 SHA-256 摘要，签名校验结果不可信：\n%s" % out.strip())

    apk_sha = sha256_file(final_apk)
    size = os.path.getsize(final_apk)
    with open(final_apk + ".sha256", "w", encoding="utf-8", newline="\n") as f:
        f.write("%s  Aurora3.apk\n" % apk_sha)

    print("\n" + "=" * 66)
    log("APK: %s" % final_apk)
    log("大小: %d B（%.2f MB）" % (size, size / 1048576.0))
    log("APK SHA-256: %s" % apk_sha)
    log("证书 SHA-256: %s" % cert_sha)
    log("签名方案: v1=%s v2=%s v3=%s" %
        (schemes.get("v1", "?"), schemes.get("v2", "?"), schemes.get("v3", "?")))
    if alias_map:
        log("注意: assets 使用了 ASCII 别名（%d 条），映射见 build/asset_alias.json"
            % len(alias_map))
    print("=" * 66)
    print("BUILD OK")


if __name__ == "__main__":
    main()