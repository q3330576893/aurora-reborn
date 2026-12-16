#!/usr/bin/env python3
"""Regression tests for cleanup-engine scan/hash/whitelist performance changes.

The tests compile the real Cleaner.java against tiny Android/RootEnv stubs, export
the actual generated shell, rewrite the fixed device paths into an isolated temp
tree, syntax-check with `sh -n`, and run it with instrumented host tools.
"""
import base64
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
SHELL = shlex.split(os.environ.get("ADGOD_TEST_SHELL", "/bin/sh"))


class CleanupPerfTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compiled = tempfile.TemporaryDirectory(prefix="adgod-cleaner-java-")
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
                "import java.util.ArrayList;\nimport java.util.List;\n"
                "public class Export {\n"
                "  public static void main(String[] args) {\n"
                "    String mode = args[0];\n"
                "    android.content.Context ctx = new android.content.Context();\n"
                "    if (\"script\".equals(mode)) {\n"
                "      System.out.print(Cleaner.scriptFor(ctx, args[1]));\n"
                "    } else if (\"estimate\".equals(mode)) {\n"
                "      System.out.print(Cleaner.estimateScript(ctx, new String[]{args[1]}));\n"
                "    } else if (\"scanlist\".equals(mode)) {\n"
                "      System.out.print(Cleaner.scanListScript(ctx, args[1]));\n"
                "    } else if (\"delete\".equals(mode)) {\n"
                "      List<String> paths = new ArrayList<String>();\n"
                "      for (int i = 2; i < args.length; i++) paths.add(args[i]);\n"
                "      System.out.print(Cleaner.deleteSelectedScript(ctx, args[1], paths));\n"
                "    }\n"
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

    @classmethod
    def tearDownClass(cls):
        cls.compiled.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="adgod-cleaner-run-")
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
        return pattern.sub(lambda m: mapping[m.group(0)], script)

    def wrappers(self, *names):
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "calls.log"
        for name in names:
            real = shutil.which(name)
            self.assertIsNotNone(real, name)
            p = bindir / name
            p.write_text(
                "#!/bin/sh\n"
                f"printf '%s\\n' \"{name} $*\" >> '{log}'\n"
                f"exec '{real}' \"$@\"\n"
            )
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

    def make_duplicate_tree(self, include_newline=False):
        base = self.sd
        groups = [
            ("dupA.bin", "sub/dupB.bin", b"A" * 1100000),
            ("dupC.bin", "dupD.bin", b"C" * 1200000),
            ("g3a.bin", "g3b.bin", b"3" * 1300000),
            ("g4a.bin", "g4b.bin", b"4" * 1400000),
        ]
        expected = set()
        for a, b, content in groups:
            pa, pb = base / a, base / b
            pa.parent.mkdir(parents=True, exist_ok=True)
            pb.parent.mkdir(parents=True, exist_ok=True)
            pa.write_bytes(content)
            pb.write_bytes(content)
            expected.update({str(pa), str(pb)})
        # Same size, different content: must never be emitted as duplicate.
        (base / "same_size_diff.bin").write_bytes(b"X" * 1100000)
        (base / "unique.bin").write_bytes(b"U" * 1500000)
        if include_newline:
            content = b"N" * 1150000
            p1 = base / "空格 中文\t换行\n.bin"
            p2 = base / "newline_pair.bin"
            p1.write_bytes(content)
            p2.write_bytes(content)
            expected.update({str(p1), str(p2)})
        return expected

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

    def test_dupscan_selection_single_awk_pass_and_special_names(self):
        expected = self.make_duplicate_tree(include_newline=True)
        bindir, log = self.wrappers("awk")
        result = self.run_script(self.export("scanlist", "dupscan"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        items = self.parse_scan_items(result.stdout)
        # One duplicate per hash group is kept; the rest are emitted as candidates.
        self.assertEqual(len(items), 5, items)
        self.assertTrue(items.issubset(expected), items - expected)
        self.assertNotIn(str(self.sd / "same_size_diff.bin"), items)
        self.assertNotIn(str(self.sd / "unique.bin"), items)
        awk_calls = [l for l in log.read_text().splitlines() if l.startswith("awk ")]
        # One pass to filter duplicate sizes, one pass to emit duplicate groups.
        self.assertLessEqual(len(awk_calls), 2, awk_calls)

    def test_dupscan_report_single_awk_pass(self):
        expected = self.make_duplicate_tree(include_newline=False)
        bindir, log = self.wrappers("awk")
        result = self.run_script(self.export("script", "dupscan"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|5000000", result.stdout)
        for path in expected:
            self.assertIn(path, result.stdout)
        self.assertNotIn("same_size_diff.bin", result.stdout)
        awk_calls = [l for l in log.read_text().splitlines() if l.startswith("awk ")]
        self.assertLessEqual(len(awk_calls), 2, awk_calls)

    def test_trash_estimate_whitelist_precomputed_and_parallel(self):
        # 6 whitelist entries, two of which protect files under .thumbnails.
        (self.sd / ".thumbnails" / "keep").mkdir(parents=True)
        (self.sd / ".thumbnails" / "casekeep").mkdir(parents=True)
        (self.sd / ".thumbnails" / "delete").mkdir(parents=True)
        (self.sd / "wl_link").symlink_to(self.sd / ".thumbnails" / "keep")
        entries = [
            "/storage/emulated/0/wl_link",
            "/storage/emulated/0/.thumbnails/CaseKeep",
            "/storage/emulated/0/wl_extra_1",
            "/storage/emulated/0/wl_extra_2",
            "/storage/emulated/0/wl_extra_3",
            "/storage/emulated/0/wl_extra_4",
        ]
        self.write_cfg("whitelist.md", "\n".join(entries) + "\n")
        for i in range(25):
            (self.sd / ".thumbnails" / "keep" / f"p{i}.tmp").write_bytes(b"k")
            (self.sd / ".thumbnails" / "casekeep" / f"c{i}.tmp").write_bytes(b"c")
        for i in range(40):
            (self.sd / ".thumbnails" / "delete" / f"d{i}.tmp").write_bytes(b"x" * (i + 1))
        bindir, log = self.wrappers("readlink", "tr", "xargs")
        result = self.run_script(self.export("estimate", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=40|820", result.stdout)
        lines = log.read_text().splitlines()
        readlinks = [l for l in lines if l.startswith("readlink ")]
        trs = [l for l in lines if l.startswith("tr ")]
        # 90 files total. Old code called readlink once per file plus once per
        # whitelist entry per file (90 * 7 = 630); precomputed list is ~96.
        self.assertLessEqual(len(readlinks), 6 + 90 + 10, len(readlinks))
        self.assertLessEqual(len(trs), 6 * 3 + 90 * 2 + 10, len(trs))
        self.assertTrue(any(l.startswith("xargs -0 -n 64 -P 4 ") for l in lines), lines[:5])

    def test_trash_mode_batches_timestamp_and_skips_unused_stat(self):
        self.write_cfg("config.md", "回收站=1\n")
        (self.sd / ".thumbnails" / "bulk").mkdir(parents=True)
        for i in range(70):
            (self.sd / ".thumbnails" / "bulk" / f"f{i}.tmp").write_bytes(b"z")
        bindir, log = self.wrappers("date", "stat")
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=71|0", result.stdout)
        trash = self.sd / ".adgod-trash"
        moved = [p for p in trash.iterdir() if p.is_file()]
        self.assertEqual(len(moved), 70)
        self.assertFalse((self.sd / ".thumbnails" / "bulk").exists())
        index = self.index_dir / "index.tsv"
        records = [l for l in index.read_text().splitlines() if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 70)
        lines = log.read_text().splitlines()
        dates = [l for l in lines if l.startswith("date ")]
        stats = [l for l in lines if l.startswith("stat ")]
        # Two xargs workers of 64 files each; each worker computes one stamp.
        self.assertEqual(len(dates), 2, dates)
        self.assertEqual(len(stats), 0, stats)

    def test_delete_selected_trash_reuses_one_timestamp(self):
        self.write_cfg("config.md", "回收站=1\n")
        download = self.sd / "Download"
        download.mkdir()
        device_paths = []
        for i in range(3):
            p = download / f"pkg{i}.apk"
            p.write_bytes(b"apk" * (i + 1))
            device_paths.append(f"/storage/emulated/0/Download/pkg{i}.apk")
        bindir, log = self.wrappers("date")
        script = self.export("delete", "apkclean", *device_paths)
        script = self.sandbox(script)
        # The Java-generated selection key is base64 of the device path; mirror
        # the sandbox path rewrite in that encoded field too.
        for i, dev in enumerate(device_paths):
            old = base64.b64encode(dev.encode()).decode()
            new = base64.b64encode(str(download / f"pkg{i}.apk").encode()).decode()
            script = script.replace(old, new)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=3|0", result.stdout)
        trash = self.sd / ".adgod-trash"
        self.assertEqual(len([p for p in trash.iterdir() if p.is_file()]), 3)
        for dev in device_paths:
            self.assertFalse((self.sd / "Download" / Path(dev).name).exists())
        dates = [l for l in log.read_text().splitlines() if l.startswith("date ")]
        self.assertEqual(len(dates), 1, dates)


if __name__ == "__main__":
    unittest.main(verbosity=2)
