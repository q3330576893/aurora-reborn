#!/usr/bin/env python3
"""Round 3 (theme C) safety/correctness regressions.

Compiles the real Cleaner.java against tiny stubs, exports generated shell, rewrites
device paths into an isolated temp tree, syntax-checks with `sh -n`, and runs with
instrumented host tools. Also exercises the real trash shell helper directly.
"""
import base64
import sys
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_common import CleanerSandboxTest, REPO, SHELL, record, trash_shell_helper  # noqa: E402


class SecuritySafetyTest(CleanerSandboxTest):
    RUN_TMP_PREFIX = "adgod-sec-run-"
    MAP_ROOT_CACHE = True
    DATE_VALUE = "20260102030405"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.trash_helper = trash_shell_helper()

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
            # 第 284 轮：无调用方的 adgod_trash_move 包装已删除，直接组合锁 + 移动 + 解锁。
            + "adgod_lock_index || exit 1\n"
            + f"adgod_trash_move_locked {shlex.quote(str(src))} {shlex.quote(str(dest))}\n"
            + "adgod_mv_rc=$?; adgod_unlock_index\n"
            + "echo RC=$adgod_mv_rc\n"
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
            + "\nadgod_lock_index || exit 1\n"
            + f"adgod_trash_move_locked {shlex.quote(str(src))} {shlex.quote(str(dest))}\n"
            + "adgod_mv_rc=$?; adgod_unlock_index\n"
            + "echo RC=$adgod_mv_rc\n"
        )
        result = subprocess.run(SHELL, input=ok_cmd, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RC=0", result.stdout)
        self.assertTrue(dest.exists())
        self.assertFalse(src.exists())
        lines = (self.index_dir / "index.tsv").read_text().splitlines()
        self.assertEqual(len(lines), 2)

    def test_trash_unlock_releases_flock_and_exit_trap_cleans_work_files(self):
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        helper = self.trash_helper
        overrides = (
            f"\nADGOD_SD={shlex.quote(str(self.sd))}\n"
            f"ADGOD_TRASH_DIR={shlex.quote(str(trash))}\n"
            f"ADGOD_INDEX_DIR={shlex.quote(str(self.index_dir))}\n"
        )
        cmd = (
            helper + overrides
            + "\nadgod_lock_index || exit 1\n"
            + "adgod_b64_fill 'payload' || exit 1\n"
            + "adgod_unlock_index\n"
            + "if flock -n \"$ADGOD_INDEX_DIR/lock\" true; then echo RELOCKED; else echo STILL_HELD; fi\n"
        )
        result = subprocess.run(SHELL, input=cmd, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RELOCKED", result.stdout)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round162_pair_b64_property_matrix_and_failed_append_returns_nonzero(self):
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        helper = self.trash_helper
        overrides = (
            f"\nADGOD_SD={shlex.quote(str(self.sd))}\n"
            f"ADGOD_TRASH_DIR={shlex.quote(str(trash))}\n"
            f"ADGOD_INDEX_DIR={shlex.quote(str(self.index_dir))}\n"
        )
        orig_variants = [
            "", "a", "中文 路径", "line\nbreak\ttab", "x" * 120,
            "back\\slash", "$(id)", "*?[a]", "/tmp/" + "z" * 37,
        ]
        cases = []
        for length in list(range(0, 25)) + [30, 31, 32]:
            dest = str(trash) + "/" + "y" * length
            orig = orig_variants[length % len(orig_variants)]
            cases.append((dest, orig))
        # Non-ASCII / glob dest must take the two-call fallback and stay canonical.
        cases.append((str(trash) + "/空 格", str(self.sd / "fallback.txt")))
        cases.append((str(trash) + "/st*r", str(self.sd / "glob.txt")))
        commands = ["adgod_lock_index || exit 1"]
        expected = []
        for dest, orig in cases:
            commands.append(
                f"adgod_index_append_locked {shlex.quote(dest)} {shlex.quote(orig)} || exit 1")
            d64 = base64.b64encode(dest.encode()).decode()
            o64 = base64.b64encode(orig.encode()).decode()
            expected.append(f"ADGOD_TRASH_V2\t{d64}\t{o64}")
        result = subprocess.run(SHELL, input=helper + overrides + "\n" + "; ".join(commands) + "\n",
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        index = self.index_dir / "index.tsv"
        self.assertEqual(index.read_text(encoding="utf-8"), "\n".join(expected) + "\n")
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # Appending to a directory path must fail cleanly (nonzero, no partial work files).
        bad = self.root / "bad-index"
        bad.mkdir()
        fail_cmd = (
            helper + overrides
            + f"\nADGOD_INDEX_FILE={shlex.quote(str(bad))}\n"
            + "adgod_index_append_locked /tmp/a /tmp/b\n"
            + "echo RC=$?\n"
        )
        failed = subprocess.run(SHELL, input=fail_cmd, text=True, capture_output=True)
        self.assertEqual(failed.returncode, 0, failed.stderr)
        self.assertIn("RC=1", failed.stdout)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round164_pair_b64_wrapped_base64_fallback_long_fields(self):
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        real_base64 = shutil.which("base64")
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh\n"
            "for a do [ \"$a\" != \"-w\" ] || exit 1; done\n"
            f"exec {shlex.quote(real_base64)} \"$@\"\n")
        wrapper.chmod(0o755)
        cases = [
            (str(trash) + "/" + "d" * 90, "/storage/emulated/0/" + "子目录/" * 12 + "长文件名.txt"),
            (str(trash) + "/short", "/tmp/" + "o" * 130),
            (str(trash) + "/" + "y" * 41, "line\nbreak\t" + "q" * 80),
        ]
        commands = ["adgod_lock_index || exit 1"]
        expected = []
        for dest, orig in cases:
            commands.append(
                f"adgod_index_append_locked {shlex.quote(dest)} {shlex.quote(orig)} || exit 1")
            expected.append(
                "ADGOD_TRASH_V2\t"
                + base64.b64encode(dest.encode()).decode() + "\t"
                + base64.b64encode(orig.encode()).decode())
        helper = self.trash_helper
        overrides = (
            f"\nADGOD_SD={shlex.quote(str(self.sd))}\n"
            f"ADGOD_TRASH_DIR={shlex.quote(str(trash))}\n"
            f"ADGOD_INDEX_DIR={shlex.quote(str(self.index_dir))}\n"
        )
        script = helper + overrides + "\n" + "; ".join(commands) + "\necho B64W=$ADGOD_B64W\n"
        env = dict(**__import__("os").environ)
        env["PATH"] = str(bindir) + ":" + env.get("PATH", "")
        result = subprocess.run(SHELL, input=script, text=True, capture_output=True, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("B64W=0", result.stdout)
        index = self.index_dir / "index.tsv"
        self.assertEqual(index.read_text(encoding="utf-8"), "\n".join(expected) + "\n")
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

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
