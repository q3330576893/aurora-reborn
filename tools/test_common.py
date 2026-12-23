#!/usr/bin/env python3
"""Shared fixtures and helpers for the adgod regression suites.

Round 14 (theme E): before this module the six shell/Java suites each carried their
own copy of the Android/RootEnv stubs, the Cleaner/trash-shell javac setup, the
device-path sandbox and the Kotlin source-extraction helpers. Keeping one copy
means a stub or path-mapping fix lands everywhere at once.
"""

from __future__ import annotations

import base64
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest

REPO = Path(__file__).resolve().parents[1]
APP_SRC = REPO / "app/src/com/adgod/app"
CLEANER = APP_SRC / "Cleaner.java"
MAIN = APP_SRC / "MainActivity.kt"
SHELL = shlex.split(os.environ.get("ADGOD_TEST_SHELL", "/bin/sh"))


# ------------------------------------------------------------------ helpers


def b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def unb64(text: str) -> str:
    return base64.b64decode(text.encode("ascii")).decode("utf-8")


def esc(text: str | None) -> str:
    if text is None:
        return "<null>"
    return text.replace("\\", "\\\\").replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")


def record(dest: Path | str, orig: Path | str) -> str:
    def encoded(path: Path | str) -> str:
        return base64.b64encode(str(path).encode("utf-8")).decode("ascii")
    return f"ADGOD_TRASH_V2\t{encoded(dest)}\t{encoded(orig)}\n"


def extract_kotlin_block(source: str, signature_prefix: str) -> str:
    """Return the brace-balanced block that starts at signature_prefix."""
    start = source.find(signature_prefix)
    assert start != -1, f"signature not found: {signature_prefix}"
    brace = source.find("{", start)
    depth = 0
    for index in range(brace, len(source)):
        ch = source[index]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return source[start : index + 1]
    raise AssertionError(f"unbalanced braces in {signature_prefix}")


def extract_fun_body(source: str, name: str, marker: str = "fun ") -> str:
    return extract_kotlin_block(source, f"{marker}{name}(")


def kotlin_string_literal_to_python(literal: str) -> str:
    """Decode the simple Kotlin string escapes used by the source-level checks."""
    out = []
    i = 0
    while i < len(literal):
        ch = literal[i]
        if ch == "\\" and i + 1 < len(literal):
            nxt = literal[i + 1]
            mapping = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"'}
            if nxt in mapping:
                out.append(mapping[nxt])
                i += 2
                continue
        out.append(ch)
        i += 1
    return "".join(out)


# ------------------------------------------------- Cleaner.java compilation

# Minimal Android/RootEnv/RootShell stubs plus an Export harness that prints the
# generated Cleaner shell (script / estimate / scanlist / delete).
CLEANER_STUBS = {
    "android/content/Context.java": (
        "package android.content;\npublic class Context {}\n"
    ),
    "android/util/Base64.java": (
        "package android.util;\npublic class Base64 {\n"
        "  public static final int NO_WRAP = 2;\n"
        "  public static String encodeToString(byte[] input, int flags) {\n"
        "    return java.util.Base64.getEncoder().encodeToString(input);\n"
        "  }\n}\n"
    ),
    "com/adgod/app/RootEnv.java": (
        "package com.adgod.app;\n"
        "public final class RootEnv {\n"
        "  public static String read(android.content.Context c, String name) {\n"
        "    String dir = System.getProperty(\"adgod.cfg.dir\");\n"
        "    if (dir == null || name == null) return \"\";\n"
        "    java.io.File f = new java.io.File(dir, name);\n"
        "    if (!f.isFile()) return \"\";\n"
        "    try { return new String(java.nio.file.Files.readAllBytes(f.toPath()),"
        " java.nio.charset.StandardCharsets.UTF_8); } catch (Exception e) { return \"\"; }\n"
        "  }\n}\n"
    ),
    "com/adgod/app/RootShell.java": (
        "package com.adgod.app;\n"
        "public final class RootShell {\n"
        "  public static final class Result {\n"
        "    public Result(int exit, String out, String err) {}\n"
        "  }\n"
        "  public static Result run(String script, long timeoutMs) {\n"
        "    return new Result(0, \"\", \"\");\n"
        "  }\n"
        "  public static String quote(String s) {\n"
        "    if (s == null) return \"''\";\n"
        "    return \"'\" + s.replace(\"'\", \"'\\\\''\") + \"'\";\n"
        "  }\n}\n"
    ),
    "com/adgod/app/Export.java": (
        "package com.adgod.app;\n"
        "import java.util.ArrayList;\nimport java.util.List;\n"
        "public class Export {\n"
        "  public static void main(String[] args) {\n"
        "    String mode = args[0];\n"
        "    android.content.Context ctx = new android.content.Context();\n"
        "    if (\"script\".equals(mode)) {\n"
        "      System.out.print(Cleaner.scriptFor(ctx, args[1]));\n"
        "    } else if (\"batch\".equals(mode)) {\n"
        "      List<String> ids = new ArrayList<String>();\n"
        "      for (int i = 1; i < args.length; i++) ids.add(args[i]);\n"
        "      String s = Cleaner.batchScriptFor(ctx, ids.toArray(new String[0]),\n"
        "          new ArrayList<String>(), new ArrayList<String>());\n"
        "      System.out.print(s == null ? \"\" : s);\n"
        "    } else if (\"estimate\".equals(mode)) {\n"
        "      System.out.print(Cleaner.estimateScript(ctx, new String[]{args[1]}));\n"
        "    } else if (\"scanlist\".equals(mode)) {\n"
        "      System.out.print(Cleaner.scanListScript(ctx, args[1]));\n"
        "    } else if (\"delete\".equals(mode)) {\n"
        "      List<String> paths = new ArrayList<String>();\n"
        "      for (int i = 2; i < args.length; i++) paths.add(args[i]);\n"
        "      System.out.print(Cleaner.deleteSelectedScript(ctx, args[1], paths));\n"
        "    } else if (\"trashlist\".equals(mode)) {\n"
        "      System.out.print(Cleaner.trashListScript());\n"
        "    } else if (\"trashrestore\".equals(mode)) {\n"
        "      System.out.print(Cleaner.trashRestoreScript());\n"
        "    } else if (\"trashempty\".equals(mode)) {\n"
        "      System.out.print(Cleaner.trashEmptyScript());\n"
        "    }\n"
        "  }\n}\n"
    ),
}


def compile_cleaner(workdir: Path) -> Path:
    """Write the shared stubs and the real Cleaner.java into workdir; compile with javac 17."""
    stub_paths = []
    for rel, content in CLEANER_STUBS.items():
        p = workdir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        stub_paths.append(str(p))
    cleaner_copy = workdir / "com/adgod/app/Cleaner.java"
    shutil.copy(CLEANER, cleaner_copy)
    classes = workdir / "classes"
    classes.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["javac", "--release", "17", "-d", str(classes)] + stub_paths + [str(cleaner_copy)],
        check=True, capture_output=True, text=True,
    )
    return classes


def trash_shell_helper(include_move: bool = True) -> str:
    """Compile the production trash shell helper (trashShellFunctions + its Java helpers)."""
    source = CLEANER.read_text()
    method = re.search(
        r"    private static String trashShellFunctions\(\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    # trashShellFunctions() 复用 lineCountSh()、displayShFunction()（显示路径清洗）与 base64Probe()（编码能力探测）。
    line_count = re.search(
        r"    private static String lineCountSh\(\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    display = re.search(
        r"    private static String displayShFunction\(\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    probe = re.search(
        r"    private static String base64Probe\(\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    # 第 305 轮：批量 Base64 补位改为 NUL 字节，pad 改写函数表删除，只剩规范校验。
    canon = re.search(
        r"    private static String base64CanonOnlyFunction\(\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    decode = re.search(
        r"    private static String base64DecodeFunction\(\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    # 第 303 轮：purgeSizeWorker/corpseSizeWorker 共用 duSizeWorkerSh 模板。
    purge = re.search(
        r"    private static String purgeSizeWorker\(\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group() + "\n" + re.search(
        r"    private static String duSizeWorkerSh\(String duExpr, String var, boolean unknown\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    restore_worker = re.search(
        r"    private static String restoreWorkerSh\(\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    delete_worker = re.search(
        r"    private static String deleteWorkerSh\(\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    # 第 291 轮：batchDecode 与勾选预扫描合并为 consumeDecodeAwkScript；canon/补位改写抽成共用帮助方法。
    batch_awk = re.search(
        r"    private static String consumeDecodeAwkScript\(\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    # 第 307 轮：V2 行结构/规范字段判定、d/o 成对补位与解码流前缀也抽成共用 Java 帮助方法。
    awk_helpers = "\n".join(
        re.search(pat, source, re.M | re.S).group()
        for pat in (
            r"    private static String awkCanonFunction\(\) \{\n.*?^    \}",
            r"    private static String awkPadFix\(String v\) \{\n.*?^    \}",
            r"    private static String awkV2LineBadCond\(\) \{\n.*?^    \}",
            r"    private static String awkV2CanonBadCond\(\) \{\n.*?^    \}",
            r"    private static String awkPadFixPair\(\) \{\n.*?^    \}",
            r"    private static String awkV2EmitB64\(String target\) \{\n.*?^    \}",
        )
    )
    purge_out = re.search(
        r"    private static String purgeOutputAwkScript\(\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    restore_pass = re.search(
        r"    private static String restoreSecondPassAwkScript\(\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    delete_pass = re.search(
        r"    private static String deleteSecondPassAwkScript\(\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    # 第 290/414 轮：trashCoreFunctions(move, consumeRestore, consumeDelete, list) 按需拼 cleanup_work 文件名清单。
    # 第 293 轮：路径守卫函数（root/parent/pair_safe/path_present）抽成共用 Java 帮助方法。
    path_helpers = "\n".join(
        re.search(pat, source, re.M | re.S).group()
        for pat in (
            r"    private static String pathPresentSh\(String tail\) \{\n.*?^    \}",
            r"    private static String rootForPathSh\(String tail\) \{\n.*?^    \}",
            r"    private static String pairSafeSh\(String tail\) \{\n.*?^    \}",
            r"    private static String parentSafeSh\(\) \{\n.*?^    \}",
        )
    )
    core = path_helpers + "\n" + re.search(
        r"    private static String cleanupWorkFn\(boolean move, boolean consumeRestore, boolean consumeDelete, boolean list\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group() + "\n" + re.search(
        r"    private static String trashCoreFunctions\(boolean move, boolean consumeRestore, boolean consumeDelete, boolean list\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    # 第 285 轮：trashConsumeFunction 拆成两个包装 + trashConsumeCore(true,true) 生成器，
    # 三段都要带入测试用 TrashShell（帮助函数取双模式完整版）。
    consume = "\n".join(
        re.search(pat, source, re.M | re.S).group()
        for pat in (
            r"    private static String trashConsumeFunction\(\) \{\n.*?^    \}",
            r"    private static String trashConsumeFunction\(boolean restore\) \{\n.*?^    \}",
            r"    private static String trashConsumeCore\(boolean restore, boolean delete\) \{\n.*?^    \}",
        )
    )
    # 第 302 轮：adgod_trash_move_locked / _b64 共用 trashMoveLockedSh 模板。
    move = re.search(
        r"    private static String trashMoveFunctions\(\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group() + "\n" + re.search(
        r"    private static String trashMoveLockedSh\(boolean precomputed\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    escape_fn = re.search(
        r"    private static String escape\(String s\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    q_fn = re.search(
        r"    private static String q\(String s\) \{\n.*?^    \}",
        source, re.M | re.S,
    ).group()
    with tempfile.TemporaryDirectory(prefix="adgod-trash-java-") as tmp:
        java = Path(tmp) / "TrashShell.java"
        java.write_text(
            "public class TrashShell {\nprivate static final String SD = \"/storage/emulated/0\";\n" + line_count + "\n" + display + "\n" + probe + "\n" + canon + "\n" + decode + "\n" + purge + "\n" + restore_worker + "\n" + delete_worker + "\n" + batch_awk + "\n" + awk_helpers + "\n" + purge_out + "\n" + restore_pass + "\n" + delete_pass
            + "\n" + core + "\n" + move + "\n" + consume + "\n" + escape_fn + "\n" + q_fn + "\n" + method
            + "\npublic static void main(String[] args) {"
            + "System.out.print(trashShellFunctions()"
            + (" + trashMoveFunctions()" if include_move else "")
            + ");}\n}\n"
        )
        subprocess.run(["javac", "--release", "17", str(java)], check=True)
        return subprocess.run(
            ["java", "-cp", tmp, "TrashShell"],
            check=True, capture_output=True, text=True,
        ).stdout


class CleanerSandboxTest(unittest.TestCase):
    """Runs the real generated shell against an isolated mirror of the device tree."""

    CLEANER_TMP_PREFIX = "adgod-cleaner-java-"
    RUN_TMP_PREFIX = "adgod-cleaner-run-"
    MAP_ROOT_CACHE = False
    DATE_VALUE = None

    @classmethod
    def setUpClass(cls):
        cls.compiled = tempfile.TemporaryDirectory(prefix=cls.CLEANER_TMP_PREFIX)
        cls.classes = compile_cleaner(Path(cls.compiled.name))

    @classmethod
    def tearDownClass(cls):
        cls.compiled.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix=self.RUN_TMP_PREFIX)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sd = self.root / "sd"
        self.restricted = self.root / "restricted"
        self.index_dir = self.root / "private" / "recycle"
        self.cache = self.root / "cache"
        self.data = self.root / "data"
        self.user0 = self.data / "user" / "0"
        self.user_de = self.data / "user_de" / "0"
        self.cfg_dir = self.root / "cfg"
        for d in (self.sd, self.restricted, self.cache, self.data, self.user0,
                  self.user_de, self.cfg_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.write_cfg("config.md", "回收站=0\n")
        self.write_cfg("scan.md",
                       "重复最小MB=1\n大文件阈值MB=50\n旧文件天数=90\n截图天数=180\n")
        for name in ("whitelist.md", "blacklist.md", "file_sort.md", "mounter_mover.md"):
            self.write_cfg(name, "")

    def write_cfg(self, name, text):
        (self.cfg_dir / name).write_text(text)

    def export(self, *args):
        r = subprocess.run(
            ["java", "-Dadgod.cfg.dir=" + str(self.cfg_dir),
             "-cp", str(self.classes), "com.adgod.app.Export"] + list(args),
            check=True, capture_output=True, text=True,
        )
        return r.stdout

    def sandbox(self, script):
        mapping = {
            "/storage/emulated/0": str(self.sd),
            "/data/data/com.adgod.app/files/.adgod-recycle": str(self.index_dir),
            "/data/local/tmp": str(self.restricted),
            "/data/user_de/0": str(self.user_de),
            "/data/user/0": str(self.user0),
            "/data/system/dropbox": str(self.data / "system" / "dropbox"),
            "/data/tombstones": str(self.data / "tombstones"),
            "/data/anr": str(self.data / "anr"),
            "/data/cache": str(self.data / "cache"),
            "/data/log": str(self.data / "log"),
            "/data/data": str(self.data / "data"),
        }
        keys = sorted(mapping, key=len, reverse=True)
        pattern = re.compile("|".join(re.escape(k) for k in keys))
        script = pattern.sub(lambda m: mapping[m.group(0)], script)
        if self.MAP_ROOT_CACHE:
            # Map the root /cache path but leave find patterns such as '*/cache/*' intact.
            script = re.sub(
                r"(?<![A-Za-z0-9_.*])/cache(?![A-Za-z0-9_])", str(self.cache), script)
        return script

    def wrappers(self, *names, date_value=None):
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "calls.log"
        stamp = self.DATE_VALUE if date_value is None else date_value
        # 并行 worker（如 xargs -P 4）同时写调用日志时，长行 printf 会被 stdio 拆成多次
        # write() 导致多条记录交错成一行；参数多时用宿主机 flock 绝对路径串行化写入。
        real_flock = shutil.which("flock")
        for name in names:
            real = shutil.which(name)
            self.assertIsNotNone(real, name)
            p = bindir / name
            if name == "date" and stamp is not None:
                body = (
                    "#!/bin/sh\n"
                    f"printf '%s\\n' \"date $*\" >> '{log}'\n"
                    "case \"$1\" in\n"
                    f"  '+%Y%m%d%H%M%S') printf '%s\\n' '{stamp}';;\n"
                    f"  *) exec '{real}' \"$@\";;\n"
                    "esac\n"
                )
            else:
                plain = f"printf '%s\\n' \"{name} $*\" >> '{log}'"
                if real_flock:
                    logged = (
                        "if [ $# -gt 20 ] && [ -x '" + real_flock + "' ]; then "
                        f"exec 9>> '{log}.lock'; '{real_flock}' -x 9; " + plain + "; "
                        f"'{real_flock}' -u 9; exec 9>&-; else " + plain + "; fi"
                    )
                else:
                    logged = plain
                body = (
                    "#!/bin/sh\n"
                    + logged + "\n"
                    f"exec '{real}' \"$@\"\n"
                )
            p.write_text(body)
            p.chmod(0o755)
        return bindir, log

    def run_script(self, script, bindir=None):
        script = self.sandbox(script)
        syntax = subprocess.run(SHELL + ["-n"], input=script, text=True, capture_output=True)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)
        env = os.environ.copy()
        if bindir is not None:
            env["PATH"] = str(bindir) + ":" + env.get("PATH", "")
        return subprocess.run(SHELL, input=script, text=True, capture_output=True, env=env)

    def age_file(self, path, days=3):
        old = time.time() - days * 86400
        os.utime(path, (old, old))

    def parse_scan_items(self, text):
        items = set()
        for line in text.splitlines():
            if not line.startswith("ADGOD_ITEM_B64\t"):
                continue
            parts = line.split("\t", 2)
            if len(parts) != 3:
                continue
            items.add(base64.b64decode(parts[2]).decode("utf-8"))
        return items
