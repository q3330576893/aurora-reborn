#!/usr/bin/env python3
"""Round 3 (theme C) safety/correctness regressions.

Compiles the real Cleaner.java against tiny stubs, exports generated shell, rewrites
device paths into an isolated temp tree, syntax-checks with `sh -n`, and runs with
instrumented host tools. Also exercises the real trash shell helper directly.
"""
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
SHELL = shlex.split(os.environ.get("ADGOD_TEST_SHELL", "/bin/sh"))


class SecuritySafetyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compiled = tempfile.TemporaryDirectory(prefix="adgod-sec-java-")
        root = Path(cls.compiled.name)
        files = {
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
                "public class Export {\n"
                "  public static void main(String[] args) {\n"
                "    android.content.Context ctx = new android.content.Context();\n"
                "    if (\"script\".equals(args[0])) System.out.print(Cleaner.scriptFor(ctx, args[1]));\n"
                "  }\n}\n"
            ),
        }
        for rel, content in files.items():
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)
        shutil.copy(REPO / "app/src/com/adgod/app/Cleaner.java", root / "com/adgod/app/Cleaner.java")
        cls.classes = root / "classes"
        cls.classes.mkdir()
        sources = [str(root / rel) for rel in files] + [str(root / "com/adgod/app/Cleaner.java")]
        subprocess.run(
            ["javac", "--release", "17", "-d", str(cls.classes)] + sources,
            check=True, capture_output=True, text=True,
        )

        # Compile the real trash shell helper for the index-rollback test.
        source = (REPO / "app/src/com/adgod/app/Cleaner.java").read_text()
        method = re.search(
            r"    private static String trashShellFunctions\(\) \{\n.*?^    \}",
            source, re.M | re.S,
        ).group()
        # trashShellFunctions() 复用 displayShFunction()（显示路径清洗），提取时一并编译。
        display = re.search(
            r"    private static String displayShFunction\(\) \{\n.*?^    \}",
            source, re.M | re.S,
        ).group()
        java = root / "TrashShell.java"
        java.write_text(
            "public class TrashShell {\n" + display + "\n" + method
            + "\npublic static void main(String[] args) {"
            + "System.out.print(trashShellFunctions());}\n}\n"
        )
        subprocess.run(["javac", "--release", "17", "-d", str(root), str(java)], check=True)
        cls.trash_helper = subprocess.run(
            ["java", "-cp", str(root), "TrashShell"],
            check=True, capture_output=True, text=True,
        ).stdout

    @classmethod
    def tearDownClass(cls):
        cls.compiled.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="adgod-sec-run-")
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
        self.write_cfg("whitelist.md", "")
        self.write_cfg("blacklist.md", "")
        self.write_cfg("file_sort.md", "")
        self.write_cfg("mounter_mover.md", "")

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
        # Map the root /cache path but leave find patterns such as '*/cache/*' intact.
        return re.sub(r"(?<![A-Za-z0-9_.*])/cache(?![A-Za-z0-9_])", str(self.cache), script)

    def wrappers(self, *names, date_value="20260102030405"):
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "calls.log"
        for name in names:
            real = shutil.which(name)
            self.assertIsNotNone(real, name)
            p = bindir / name
            if name == "date":
                body = (
                    "#!/bin/sh\n"
                    f"printf '%s\\n' \"date $*\" >> '{log}'\n"
                    "case \"$1\" in\n"
                    f"  '+%Y%m%d%H%M%S') printf '%s\\n' '{date_value}';;\n"
                    f"  *) exec '{real}' \"$@\";;\n"
                    "esac\n"
                )
            else:
                body = (
                    "#!/bin/sh\n"
                    f"printf '%s\\n' \"{name} $*\" >> '{log}'\n"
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

    # ---------------------------------------------------------------- tests

    def test_blacklist_glob_cannot_inject_shell_commands(self):
        marker = self.root / "injected"
        malicious = f"/data/local/tmp/$(id>{marker})*"
        self.write_cfg("blacklist.md", malicious + "\n")
        result = self.run_script(self.export("script", "trash1"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(marker.exists(), "blacklist glob executed shell command")
        self.assertNotIn("syntax error", result.stderr)

    def test_blacklist_dot_component_cannot_bypass_download_guard(self):
        download = self.sd / "Download"
        download.mkdir(parents=True)
        target = download / "keep.txt"
        target.write_text("keep")
        # /storage/emulated/0/./Download is the same directory lexically normalized.
        self.write_cfg("blacklist.md", "/storage/emulated/0/./Download\n")
        result = self.run_script(self.export("script", "trash1"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(target.exists(), "dot-component bypassed Download protection")

    def test_safe_blacklist_glob_still_works(self):
        good = self.restricted / "custom_1.tmp"
        keep = self.restricted / "keep.txt"
        good.write_text("x")
        keep.write_text("y")
        self.write_cfg("blacklist.md", "/data/local/tmp/custom_*.tmp\n")
        result = self.run_script(self.export("script", "trash1"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(good.exists())
        self.assertTrue(keep.exists())

    def test_scan_does_not_touch_android_obb(self):
        obb = self.sd / "Android" / "obb" / "com.game"
        obb.mkdir(parents=True)
        asset = obb / "asset.dat"
        asset.write_bytes(b"small")
        obb_tmp = obb / "old.tmp"
        obb_tmp.write_bytes(b"tmp")
        self.age_file(asset)
        self.age_file(obb_tmp)
        cache = self.sd / "Android" / "data" / "com.app" / "cache"
        cache.mkdir(parents=True)
        stale = cache / "old.tmp"
        stale.write_bytes(b"stale")
        self.age_file(stale)
        result = self.run_script(self.export("script", "scan"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(asset.exists(), "OBB asset was deleted by scan task")
        self.assertTrue(obb_tmp.exists(), "OBB temp file was scanned")
        self.assertFalse(stale.exists(), "cache temp file should still be cleaned")

    def test_archive_never_overwrites_existing_or_fallback(self):
        download = self.sd / "Download"
        src = download / "src"
        dst = download / "dst"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        (src / "a.txt").write_text("new")
        (dst / "a.txt").write_text("original")
        (dst / "20260102030405_a.txt").write_text("fallback0")
        (dst / "20260102030405_1_a.txt").write_text("fallback1")
        (dst / "link.txt").symlink_to(dst / "missing-target")
        (src / "link.txt").write_text("new-link-name")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src|/storage/emulated/0/Download/dst\n")
        bindir, _ = self.wrappers("date")
        result = self.run_script(self.export("script", "guilei"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((src / "a.txt").exists())
        self.assertEqual((dst / "a.txt").read_text(), "original")
        self.assertEqual((dst / "20260102030405_a.txt").read_text(), "fallback0")
        self.assertEqual((dst / "20260102030405_1_a.txt").read_text(), "fallback1")
        self.assertEqual((dst / "20260102030405_2_a.txt").read_text(), "new")
        # Existing dangling symlink is also a collision and must be preserved.
        self.assertTrue((dst / "link.txt").is_symlink())
        self.assertEqual((dst / "20260102030405_link.txt").read_text(), "new-link-name")

    def test_single_file_archive_never_overwrites_fallback(self):
        download = self.sd / "Download"
        dst = download / "dst2"
        dst.mkdir(parents=True)
        src = download / "single.txt"
        src.write_text("single-new")
        (dst / "single.txt").write_text("single-orig")
        (dst / "20260102030405_single.txt").write_text("single-fallback")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/single.txt|/storage/emulated/0/Download/dst2\n")
        bindir, _ = self.wrappers("date")
        result = self.run_script(self.export("script", "guilei"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(src.exists())
        self.assertEqual((dst / "single.txt").read_text(), "single-orig")
        self.assertEqual((dst / "20260102030405_single.txt").read_text(), "single-fallback")
        self.assertEqual((dst / "20260102030405_1_single.txt").read_text(), "single-new")

    def test_sort_rule_dot_root_is_rejected(self):
        top = self.sd / "top.txt"
        top.write_text("top")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/.|/storage/emulated/0/Download/sorted\n")
        result = self.run_script(self.export("script", "guilei"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(top.exists(), "dot root rule was accepted")
        self.assertFalse((self.sd / "Download" / "sorted").exists())

    def test_trash_move_failure_rolls_back_write_ahead_record(self):
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        keep_dest = trash / "old-object"
        keep_dest.write_text("old")
        keep_orig = self.sd / "old-place"
        def record(dest, orig):
            enc = lambda p: base64.b64encode(str(p).encode()).decode()
            return f"ADGOD_TRASH_V2\t{enc(dest)}\t{enc(orig)}\n"
        existing = record(keep_dest, keep_orig)
        (self.index_dir / "index.tsv").write_text(existing)

        src = self.sd / "keep.txt"
        src.write_text("keep")
        dest = trash / "new-object"
        helper = self.trash_helper
        overrides = (
            f"\nADGOD_SD={shlex.quote(str(self.sd))}\n"
            f"ADGOD_TRASH_DIR={shlex.quote(str(trash))}\n"
            f"ADGOD_INDEX_DIR={shlex.quote(str(self.index_dir))}\n"
        )
        real_mv = shutil.which("mv")
        self.assertIsNotNone(real_mv)
        fail_cmd = (
            helper + overrides
            + "\nmv() {\n"
            + "  for a in \"$@\"; do\n"
            + f"    [ \"$a\" = {shlex.quote(str(dest))} ] && return 1\n"
            + "  done\n"
            + f"  {shlex.quote(real_mv)} \"$@\"\n"
            + "}\n"
            + f"adgod_trash_move {shlex.quote(str(src))} {shlex.quote(str(dest))}\n"
            + "echo RC=$?\n"
        )
        result = subprocess.run(SHELL, input=fail_cmd, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RC=1", result.stdout)
        self.assertTrue(src.exists())
        self.assertFalse(dest.exists())
        self.assertEqual((self.index_dir / "index.tsv").read_text(), existing)

        # Successful move still writes the index record.
        ok_cmd = (
            helper + overrides
            + f"\nadgod_trash_move {shlex.quote(str(src))} {shlex.quote(str(dest))}\n"
            + "echo RC=$?\n"
        )
        result = subprocess.run(SHELL, input=ok_cmd, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RC=0", result.stdout)
        self.assertTrue(dest.exists())
        self.assertFalse(src.exists())
        lines = (self.index_dir / "index.tsv").read_text().splitlines()
        self.assertEqual(len(lines), 2)

    def test_trash_permanent_delete_requires_confirmation(self):
        source = (REPO / "app/src/com/adgod/app/MainActivity.kt").read_text()
        body = re.search(r"    fun trashSelected\(restore: Boolean\) \{\n(.*?)\n    \}\n",
                         source, re.S).group(1)
        self.assertIn("confirm(", body)
        self.assertIn("确认永久删除", body)
        self.assertIn("不可恢复", body)
        # The dialog must not close or execute before the confirmation callback.
        first_confirm = body.index("confirm(")
        self.assertNotIn("showTrash = false", body[:first_confirm])
        self.assertIn("startTrashSelected", body[first_confirm:])


if __name__ == "__main__":
    unittest.main(verbosity=2)
