#!/usr/bin/env python3
"""Regression tests for cleanup-engine scan/hash/whitelist performance changes.

The tests compile the real Cleaner.java against tiny Android/RootEnv stubs, export
the actual generated shell, rewrite the fixed device paths into an isolated temp
tree, syntax-check with `sh -n`, and run it with instrumented host tools.
"""
import base64
import os
import shlex
import shutil
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_common import CleanerSandboxTest  # noqa: E402


class CleanupPerfTest(CleanerSandboxTest):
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

    def test_dupscan_selection_single_awk_pass_and_special_names(self):
        expected = self.make_duplicate_tree(include_newline=True)
        bindir, log = self.wrappers("awk", "cat")
        result = self.run_script(self.export("scanlist", "dupscan"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        items = self.parse_scan_items(result.stdout)
        # One duplicate per hash group is kept; the rest are emitted as candidates.
        self.assertEqual(len(items), 5, items)
        self.assertTrue(items.issubset(expected), items - expected)
        self.assertNotIn(str(self.sd / "same_size_diff.bin"), items)
        self.assertNotIn(str(self.sd / "unique.bin"), items)
        calls = log.read_text().splitlines() if log.exists() else []
        awk_calls = [l for l in calls if l.startswith("awk ")]
        # Size grouping and duplicate emission both run in shell without awk.
        self.assertEqual(awk_calls, [], awk_calls)
        # Four hash shards go directly to one multi-file sort; no cat merge.
        cat_calls = [l for l in calls if l.startswith("cat ")]
        self.assertEqual(cat_calls, [], cat_calls)

    def test_dupscan_report_single_awk_pass(self):
        expected = self.make_duplicate_tree(include_newline=False)
        bindir, log = self.wrappers("awk")
        result = self.run_script(self.export("script", "dupscan"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|5000000", result.stdout)
        for path in expected:
            self.assertIn(path, result.stdout)
        self.assertNotIn("same_size_diff.bin", result.stdout)
        awk_calls = [l for l in (log.read_text().splitlines() if log.exists() else []) if l.startswith("awk ")]
        self.assertEqual(awk_calls, [], awk_calls)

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
        self.assertTrue(any(l.startswith("xargs -0 -n 256 -P 4 ") for l in lines), lines[:5])

    def test_trash_mode_estimate_parallel_while_delete_stays_serial(self):
        self.write_cfg("config.md", "回收站=1\n")
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        for i in range(300):
            (bulk / f"f{i}.tmp").write_bytes(b"x")
        bindir, log = self.wrappers("xargs")
        est = self.run_script(self.export("estimate", "trash1"), bindir)
        self.assertEqual(est.returncode, 0, est.stderr)
        self.assertIn("STAT=300|300", est.stdout)
        est_calls = log.read_text().splitlines()
        self.assertTrue(any(l.startswith("xargs -0 -n 256 -P 4 ") for l in est_calls), est_calls)
        log.unlink()
        run = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("STAT=301|0", run.stdout)
        del_calls = log.read_text().splitlines()
        self.assertFalse(any(" -P 4 " in l for l in del_calls), del_calls)
        self.assertEqual(len([p for p in (self.sd / ".adgod-trash").iterdir() if p.is_file()]), 300)

    def test_result_sum_reads_without_command_substitution(self):
        for task in ("empty", "logcat", "wx", "trash1"):
            script = self.export("script", task)
            self.assertNotIn('$(adgod_sum "$R")', script)
            self.assertIn('adgod_read_sum "$R"', script)
        self.assertNotIn('$(adgod_sum "$T/dbv.out")', self.export("script", "dbvacuum"))
        (self.sd / "tmp" / "sub").mkdir(parents=True)
        (self.sd / "tmp" / "e.txt").write_bytes(b"")
        result = self.run_script(self.export("script", "empty"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|0", result.stdout)

    def test_trash_whitelist_prelude_uses_single_printf(self):
        (self.sd / ".thumbnails" / "keep").mkdir(parents=True)
        (self.sd / ".thumbnails" / "drop").mkdir(parents=True)
        for i in range(10):
            (self.sd / ".thumbnails" / "keep" / f"k{i}.tmp").write_bytes(b"k")
            (self.sd / ".thumbnails" / "drop" / f"d{i}.tmp").write_bytes(b"d")
        entries = ["/storage/emulated/0/.thumbnails/keep"] + [
            f"/storage/emulated/0/.keep_entry_{i}" for i in range(40)]
        self.write_cfg("whitelist.md", "\n".join(entries) + "\n")
        script = self.export("estimate", "trash1")
        self.assertEqual(script.count('>> "$T/white"'), 1)
        self.assertIn("printf '%s\\n' '/storage/emulated/0/.thumbnails/keep'", script)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=10|10", result.stdout)

    def test_trash_whitelist_precomputed_exported_as_shell_var(self):
        (self.sd / ".thumbnails" / "keep").mkdir(parents=True)
        (self.sd / ".thumbnails" / "drop").mkdir(parents=True)
        for i in range(10):
            (self.sd / ".thumbnails" / "keep" / f"k{i}.tmp").write_bytes(b"k")
            (self.sd / ".thumbnails" / "drop" / f"d{i}.tmp").write_bytes(b"d")
        self.write_cfg("whitelist.md", "/storage/emulated/0/.thumbnails/Keep\n")
        script = self.export("estimate", "trash1")
        self.assertIn("if [ -n \"$ADGOD_WHITE_NORM_VAR\" ] && [ -n \"$ADGOD_LF\" ]; then", script)
        self.assertIn('ADGOD_WHITE_NORM_VAR="$adgod_wlv"', script)
        self.assertIn("export ADGOD_WHITE_LIST ADGOD_WHITE_NORM ADGOD_WHITE_NORM_VAR", script)
        self.assertIn("-le 8192", script)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=10|10", result.stdout)
        # Oversized whitelist falls back to the file loop and still protects entries.
        entries = ["/storage/emulated/0/.whitelist_long_entry" + "x" * 60 + f"_{i}" for i in range(160)]
        self.write_cfg("whitelist.md", "\n".join(["/storage/emulated/0/.thumbnails/keep"] + entries) + "\n")
        result = self.run_script(self.export("estimate", "trash1"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=10|10", result.stdout)

    def test_trash_whitelist_skips_tr_for_lowercase_paths(self):
        (self.sd / ".thumbnails").mkdir()
        for i in range(30):
            (self.sd / ".thumbnails" / f"f{i}.tmp").write_bytes(b"x")
        self.write_cfg("whitelist.md", "/storage/emulated/0/Download\n")
        bindir, log = self.wrappers("tr")
        result = self.run_script(self.export("estimate", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=30|30", result.stdout)
        trs = [l for l in log.read_text().splitlines() if l.startswith("tr ")]
        # Whitelist precompute may call tr; lowercase candidate paths need no tr fork.
        self.assertLessEqual(len(trs), 4, trs)

    def test_whitelist_caches_parent_realpath_for_same_directory(self):
        (self.sd / ".thumbnails" / "bulk").mkdir(parents=True)
        for i in range(30):
            (self.sd / ".thumbnails" / "bulk" / f"f{i}.tmp").write_bytes(b"x")
        self.write_cfg("whitelist.md", "/storage/emulated/0/Download\n")
        bindir, log = self.wrappers("readlink")
        result = self.run_script(self.export("estimate", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=30|30", result.stdout)
        readlinks = [l for l in log.read_text().splitlines() if l.startswith("readlink ")]
        # Same-directory candidates share one parent realpath lookup (plus whitelist setup).
        self.assertLessEqual(len(readlinks), 6, readlinks)

    def test_shell_tab_and_newline_constants_avoid_printf_subshell(self):
        for key in ("trash1", "oldfile"):
            script = self.export("estimate", key)
            self.assertNotIn("$(printf '\\t')", script)
        for key in ("oldfile", "apkclean"):
            script = self.export("script", key)
            self.assertNotIn("$(printf '\\t')", script)
        listed = self.export("trashlist")
        self.assertNotIn("$(printf '\\n.')", listed)
        self.assertNotIn("$(printf '\\r.')", listed)
        self.assertIn("ADGOD_TAB='\t'", listed)

    def test_selection_decode_item_avoids_reencode_fork(self):
        script = self.export("scanlist", "dupscan")
        self.assertNotIn('$(adgod_b64 "$ADGOD_DECODED")', script)
        self.assertIn("adgod_b64_valid", script)

    def test_empty_whitelist_skips_candidate_realpath_checks(self):
        (self.sd / ".thumbnails").mkdir()
        for i in range(20):
            (self.sd / ".thumbnails" / f"f{i}.tmp").write_bytes(b"x")
        bindir, log = self.wrappers("readlink")
        result = self.run_script(self.export("estimate", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=20|20", result.stdout)
        self.assertFalse(log.exists(), "empty whitelist needs no readlink")

    def test_whitelist_precompute_skips_tr_for_lowercase_entries(self):
        (self.sd / ".thumbnails").mkdir()
        for i in range(10):
            (self.sd / ".thumbnails" / f"f{i}.tmp").write_bytes(b"x")
        self.write_cfg("whitelist.md", "/storage/emulated/0/keep\n")
        bindir, log = self.wrappers("tr")
        result = self.run_script(self.export("estimate", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=10|10", result.stdout)
        self.assertFalse(log.exists(), "lowercase whitelist entries need no tr")

    def test_mover_reuses_timestamp_for_multiple_collisions(self):
        download = self.sd / "Download"
        out = self.sd / "Out"
        download.mkdir()
        out.mkdir()
        for name in ("f1.apk", "f2.apk"):
            (download / name).write_bytes(b"new")
            (out / name).write_bytes(b"old")
        self.write_cfg("mounter_mover.md", "/storage/emulated/0/Download|/storage/emulated/0/Out\n")
        bindir, log = self.wrappers("date")
        result = self.run_script(self.export("script", "mover"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        dates = [l for l in log.read_text().splitlines() if l.startswith("date ")]
        self.assertEqual(len(dates), 1, dates)
        self.assertEqual((out / "f1.apk").read_bytes(), b"old")
        self.assertEqual((out / "f2.apk").read_bytes(), b"old")
        self.assertFalse((download / "f1.apk").exists())
        self.assertFalse((download / "f2.apk").exists())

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
        # 70 files fit one 256-record xargs worker; it computes one stamp.
        self.assertEqual(len(dates), 1, dates)
        self.assertEqual(len(stats), 0, stats)
        script = self.export("script", "trash1")
        self.assertNotIn('printf "1 0', script)
        self.assertIn('printf "%s 0\\n" "$adgod_n"', script)

    def test_trash_mode_aggregates_counts_across_workers(self):
        self.write_cfg("config.md", "回收站=1\n")
        (self.sd / ".thumbnails" / "bulk").mkdir(parents=True)
        for i in range(300):
            (self.sd / ".thumbnails" / "bulk" / f"f{i}.tmp").write_bytes(b"z")
        result = self.run_script(self.export("script", "trash1"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=301|0", result.stdout)
        trash = self.sd / ".adgod-trash"
        self.assertEqual(len([p for p in trash.iterdir() if p.is_file()]), 300)
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 300)

    def test_trash_parent_safety_caches_realpaths_and_skips_mkdir(self):
        self.write_cfg("config.md", "回收站=1\n")
        (self.sd / ".thumbnails" / "bulk").mkdir(parents=True)
        for i in range(70):
            (self.sd / ".thumbnails" / "bulk" / f"f{i}.tmp").write_bytes(b"z")
        bindir, log = self.wrappers("readlink", "mkdir")
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=71|0", result.stdout)
        lines = log.read_text().splitlines()
        readlinks = [l for l in lines if l.startswith("readlink ")]
        mkdirs = [l for l in lines if l.startswith("mkdir ")]
        # Per file: 1 whitelist realpath check + cached root/parent (old: 3).
        self.assertLessEqual(len(readlinks), 70 + 8, len(readlinks))
        # Trash/index/tmp dirs created once; per-move lock no longer forks mkdir.
        self.assertLessEqual(len(mkdirs), 3, mkdirs)

    def test_delete_selected_trash_reuses_one_timestamp(self):
        self.write_cfg("config.md", "回收站=1\n")
        download = self.sd / "Download"
        download.mkdir()
        device_paths = []
        for i in range(3):
            p = download / f"pkg{i}.apk"
            p.write_bytes(b"apk" * (i + 1))
            device_paths.append(f"/storage/emulated/0/Download/pkg{i}.apk")
        bindir, log = self.wrappers("date", "flock")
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
        lines = log.read_text().splitlines()
        dates = [l for l in lines if l.startswith("date ")]
        self.assertEqual(len(dates), 1, dates)
        # One lock/unlock around the whole selection batch (plus prelude lock/unlock),
        # not one lock/unlock per selected file.
        flocks = [l for l in lines if l.startswith("flock ")]
        self.assertLessEqual(len(flocks), 4, flocks)

    # ------------------------------------------------ round 86 inline metadata / bounded hashing

    def test_selection_inline_sizes_skip_stat_and_probe_once(self):
        download = self.sd / "Download"
        download.mkdir()
        expected = set()
        for i in range(70):
            p = download / f"空格\t反\\斜\n{i}.apk"
            p.write_bytes(b"apk" * (i + 1))
            expected.add(str(p))
        bindir, log = self.wrappers("find", "stat")
        result = self.run_script(self.export("scanlist", "apkclean"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), expected)
        self.assertEqual(len(self.find_calls(log)), 1)
        probes = [l for l in log.read_text().splitlines()
                  if l.startswith("find / -maxdepth 0 -printf ")]
        self.assertEqual(len(probes), 1)
        self.assertFalse(any(l.startswith("stat ") for l in log.read_text().splitlines()))
        sizes = {base64.b64decode(line.split("\t")[2]).decode(): int(line.split("\t")[1])
                 for line in result.stdout.splitlines() if line.startswith("ADGOD_ITEM_B64\t")}
        self.assertEqual(sizes, {str(p): p.stat().st_size for p in download.iterdir()})

    def test_selection_without_find_printf_falls_back_to_stat(self):
        import shlex
        import shutil
        download = self.sd / "Download"
        download.mkdir()
        paths = [download / "换行\n.apk", download / "tab\t.apk"]
        for p in paths:
            p.write_bytes(b"apk")
        bindir, log = self.wrappers("stat")
        wrapper = bindir / "find"
        wrapper.write_text("#!/bin/sh\nfor a do [ \"$a\" != -printf ] || exit 1; done\nexec "
                           + shlex.quote(shutil.which("find")) + ' "$@"\n')
        wrapper.chmod(0o755)
        result = self.run_script(self.export("scanlist", "apkclean"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), set(map(str, paths)))
        self.assertEqual(sum(l.startswith("stat ") for l in log.read_text().splitlines()), 2)

    def test_dupscan_inline_metadata_and_fallback_agree(self):
        self.make_duplicate_tree(include_newline=True)
        bindir, log = self.wrappers("stat", "cut", "sha256sum")
        script = self.export("scanlist", "dupscan")
        fast = self.run_script(script, bindir)
        self.assertEqual(fast.returncode, 0, fast.stderr)
        calls = log.read_text().splitlines()
        self.assertFalse(any(l.startswith(("stat ", "cut ")) for l in calls), calls)
        self.assertEqual(sum(l.startswith("sha256sum ") for l in calls), 11)
        fallback = self.run_script("ADGOD_PF=0; " + script)
        self.assertEqual(fallback.returncode, 0, fallback.stderr)
        self.assertEqual(fast.stdout, fallback.stdout)

    def test_dupscan_hash_failure_never_reports_complete_scan(self):
        self.make_duplicate_tree()
        bindir, _ = self.wrappers("sha256sum")
        (bindir / "sha256sum").write_text("#!/bin/sh\nexit 7\n")
        result = self.run_script(self.export("scanlist", "dupscan"), bindir)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("ADGOD_SCAN_DONE", result.stdout)
        self.assertEqual(self.parse_scan_items(result.stdout), set())

    def test_dupscan_shard_write_failure_never_reports_complete_scan(self):
        self.make_duplicate_tree()
        script = self.export("scanlist", "dupscan")
        self.assertIn('>> "$T/hashed.$k"', script)
        script = script.replace('>> "$T/hashed.$k"', '>> "$T/missing/hashed.$k"')
        result = self.run_script(script)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("ADGOD_SCAN_DONE", result.stdout)

    def test_bigfiles_inline_metadata_matches_fallback(self):
        self.write_cfg("scan.md", "大文件阈值MB=1\n")
        p = self.sd / "large.bin"
        p.write_bytes(b"b" * 1200000)
        bindir, log = self.wrappers("stat", "awk")
        script = self.export("script", "bigfiles")
        fast = self.run_script(script, bindir)
        self.assertEqual(fast.returncode, 0, fast.stderr)
        self.assertIn(str(p), fast.stdout)
        self.assertIn("1.1MB [其他]", fast.stdout)
        self.assertFalse(log.exists(), "inline find metadata formatting must not spawn stat or awk")
        fallback = self.run_script("ADGOD_PF=0; " + script)
        self.assertEqual(fast.stdout, fallback.stdout)

    def test_bigfiles_caps_rows_in_shell_without_head(self):
        self.write_cfg("scan.md", "大文件阈值MB=1\n")
        bulk = self.sd / "bulk"
        bulk.mkdir()
        for i in range(105):
            p = bulk / f"big{i:03}.bin"
            with p.open("wb") as fh:
                fh.truncate(1200000)
        bindir, log = self.wrappers("head")
        script = self.export("script", "bigfiles")
        self.assertNotIn('head -n 100', script)
        self.assertIn('[ "$adgod_bn" -lt 100 ] || break', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [l for l in result.stdout.splitlines() if l.endswith(".bin")]
        self.assertEqual(len(rows), 100, len(rows))
        self.assertIn("STAT=100|120000000", result.stdout)
        head_calls = [l for l in (log.read_text().splitlines() if log.exists() else [])
                      if l.startswith("head ")]
        self.assertEqual(head_calls, [], head_calls)

    # ------------------------------------------------ round 87 oldfile inline metadata

    def test_oldfile_report_inline_sizes_skip_stat_and_match_fallback(self):
        self.write_cfg("scan.md", "重复最小MB=1\n大文件阈值MB=50\n旧文件天数=1\n截图天数=1\n")
        download = self.sd / "Download"
        download.mkdir()
        big = download / "big.bin"
        with big.open("wb") as fh:
            fh.truncate(11_000_000)
        self.age_file(big, days=5)
        shots = self.sd / "DCIM" / "Screenshots"
        shots.mkdir(parents=True)
        special = shots / "旧 截图\t换行\n.png"
        special.write_bytes(b"p" * 1234)
        self.age_file(special, days=5)
        bindir, log = self.wrappers("stat")
        script = self.export("script", "oldfile")
        fast = self.run_script(script, bindir)
        self.assertEqual(fast.returncode, 0, fast.stderr)
        self.assertIn("STAT=2|11001234", fast.stdout)
        self.assertIn(str(big), fast.stdout)
        self.assertIn(str(special), fast.stdout)
        self.assertFalse(log.exists(), "inline find metadata must not spawn stat")
        self.assertIn("adgod_n=$((adgod_n+1)); adgod_b=$((adgod_b+sz))", script)
        fallback = self.run_script("ADGOD_PF=0; " + script)
        self.assertEqual(fallback.returncode, 0, fallback.stderr)
        self.assertEqual(fast.stdout, fallback.stdout)

    def test_oldfile_merges_screenshot_find_roots(self):
        self.write_cfg("scan.md", "重复最小MB=1\n大文件阈值MB=50\n旧文件天数=1\n截图天数=1\n")
        shots = []
        for base in ("DCIM", "Pictures"):
            d = self.sd / base / "Screenshots"
            d.mkdir(parents=True)
            p = d / f"{base}.png"
            p.write_bytes(b"s" * 10)
            self.age_file(p, days=5)
            shots.append(p)
        bindir, log = self.wrappers("find")
        result = self.run_script(self.export("scanlist", "oldfile"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(p) for p in shots})
        find_lines = [l for l in log.read_text().splitlines() if l.startswith("find ")]
        merged = [l for l in find_lines if "/DCIM/Screenshots" in l or "/Pictures/Screenshots" in l]
        self.assertEqual(len(merged), 1, merged)
        self.assertIn("/DCIM/Screenshots", merged[0])
        self.assertIn("/Pictures/Screenshots", merged[0])

    def test_rm_list_estimate_aggregates_per_worker(self):
        download = self.sd / "Download"
        download.mkdir()
        for i in range(1, 6):
            (download / f"p{i}.apk").write_bytes(b"x" * i)
        script = self.export("estimate", "apkclean")
        self.assertIn('echo "$adgod_n $adgod_b"', script)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=5|15", result.stdout)

    # ------------------------------------------------ round 89 rm_list inline sizes

    def test_rm_list_inline_sizes_skip_stat_and_fallback_agrees(self):
        # apkclean is selectable: scriptFor only reports (estimate) but still
        # goes through adgod_rm_list with inline sizes.
        download = self.sd / "Download"
        download.mkdir()
        names = ["a.apk", "空格 中文.apks", "换行\n.xapk"]
        uploads = [download / n for n in names]
        for i, p in enumerate(uploads):
            p.write_bytes(b"k" * (101 + i * 17))
        total = sum(p.stat().st_size for p in uploads)
        bindir, log = self.wrappers("stat")
        script = self.export("script", "apkclean")
        est = self.run_script(script, bindir)
        self.assertEqual(est.returncode, 0, est.stderr)
        self.assertIn(f"STAT=3|{total}", est.stdout)
        self.assertFalse(log.exists(), "inline sizes must not spawn stat")
        fallback = self.run_script("ADGOD_PF=0; " + script)
        self.assertEqual(fallback.stdout, est.stdout)
        # thumbclean deletes from known-safe roots; inline sizes feed STAT on rm.
        thumbs = self.sd / ".thumbnails"
        thumbs.mkdir()
        (thumbs / "t1").write_bytes(b"t" * 33)
        (thumbs / "t 2.tmp").write_bytes(b"t" * 44)
        glide = self.sd / "Android" / "data" / "com.glide.app" / "image_manager_disk_cache"
        glide.mkdir(parents=True)
        (glide / "g1").write_bytes(b"g" * 55)
        bindir, log = self.wrappers("stat")
        run = self.run_script(self.export("script", "thumbclean"), bindir)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("STAT=3|132", run.stdout)
        self.assertEqual(list(thumbs.iterdir()), [])
        self.assertEqual(list(glide.iterdir()), [])
        self.assertFalse(log.exists(), "thumbclean inline sizes must not spawn stat")

    def test_logfiles_report_inline_sizes_skip_stat(self):
        log_dir = self.sd / "Download"
        log_dir.mkdir()
        older = __import__("time").time() - 10 * 86400
        lp = log_dir / "old.log"
        lp.write_bytes(b"l" * 77)
        os.utime(lp, (older, older))
        bindir, log = self.wrappers("stat")
        script = self.export("script", "logfiles")
        res = self.run_script(script, bindir)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("STAT=1|77", res.stdout)
        self.assertFalse(log.exists(), "logfiles inline sizes must not spawn stat")
        self.assertEqual(self.run_script("ADGOD_PF=0; " + script).stdout, res.stdout)

    # ------------------------------------------------ round 90 du parsing without cut/awk

    def test_cachetop_scanlist_no_cut_tr_and_du_parsed_in_shell(self):
        cache = self.data / "data" / "com.foo.bar" / "cache"
        cache.mkdir(parents=True)
        (cache / "big.bin").write_bytes(b"x" * 1_200_000)
        bindir, log = self.wrappers("cut", "tr")
        result = self.run_script(self.export("scanlist", "cachetop"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(cache)})
        lines = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        import subprocess
        expected_kb = int(subprocess.check_output(["du", "-sk", str(cache)]).split()[0])
        self.assertEqual(int(lines[0].split("\t")[1]), expected_kb * 1024)
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse(any(l.startswith(("cut ", "tr ")) for l in calls), calls)

    def test_cachetop_scanlist_batches_du_per_chunk(self):
        expected = {}
        for i in range(8):
            cache = self.data / "data" / f"com.app{i}" / "cache"
            cache.mkdir(parents=True)
            (cache / "blob").write_bytes(b"x" * (1100 * 1024))
            expected[str(cache)] = int(
                __import__("subprocess").check_output(["du", "-sk", str(cache)]).split()[0]) * 1024
        ext = self.sd / "Android" / "data" / "com.ext.app" / "cache"
        ext.mkdir(parents=True)
        (ext / "blob").write_bytes(b"y" * (1200 * 1024))
        expected[str(ext)] = int(
            __import__("subprocess").check_output(["du", "-sk", str(ext)]).split()[0]) * 1024
        small = self.data / "data" / "com.small.app" / "cache"
        small.mkdir(parents=True)
        (small / "tiny").write_bytes(b"z" * 100)
        bindir, log = self.wrappers("du", "cut", "tr", "find")
        result = self.run_script(self.export("scanlist", "cachetop"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        items = {}
        for line in result.stdout.splitlines():
            if line.startswith("ADGOD_ITEM_B64\t"):
                _, sz, enc = line.split("\t")
                items[base64.b64decode(enc).decode()] = int(sz)
        self.assertEqual(items, expected)
        calls = log.read_text().splitlines() if log.exists() else []
        du_calls = [l for l in calls if l.startswith("du ")]
        # Both bases stream into one xargs batch (10 dirs < 256): one du, not per dir.
        self.assertEqual(len(du_calls), 1, du_calls)
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))
        self.assertFalse(any(l.startswith(("cut ", "tr ")) for l in calls), calls)

    def test_cachetop_scanlist_caps_rows_in_shell_without_head(self):
        for i in range(35):
            cache = self.data / "data" / f"com.cap{i:02}" / "cache"
            cache.mkdir(parents=True)
            (cache / "blob").write_bytes(b"x" * (1100 * 1024))
        bindir, log = self.wrappers("head")
        script = self.export("scanlist", "cachetop")
        self.assertNotIn("head -30", script)
        self.assertIn('sort -k2,2nr "$T"/top.* | { adgod_rows=0;', script)
        self.assertIn('[ "$adgod_rows" -lt 30 ] || break', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(items), 30, len(items))
        head_calls = [l for l in (log.read_text().splitlines() if log.exists() else [])
                      if l.startswith("head ")]
        self.assertEqual(head_calls, [], head_calls)

    def test_cachetop_scanlist_parallelizes_du_batches(self):
        expected = {}
        for i in range(4):
            cache = self.data / "data" / f"com.par{i}" / "cache"
            cache.mkdir(parents=True)
            (cache / "blob").write_bytes(b"x" * (1100 * 1024))
            expected[str(cache)] = int(
                __import__("subprocess").check_output(["du", "-sk", str(cache)]).split()[0]) * 1024
        bindir, log = self.wrappers("xargs")
        script = self.export("scanlist", "cachetop")
        self.assertIn('sh "$T";', script)
        self.assertIn('>> "$tdir/top.$$"', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        self.assertEqual(self.parse_scan_items(result.stdout), set(expected))
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertTrue(any(l.startswith("xargs -0 -n 256 -P 4 sh -c") for l in calls), calls)

    def test_corpse_scanlist_batches_du_per_chunk(self):
        import subprocess
        expected = {}
        for i in range(8):
            leftover = self.data / "data" / f"com.old{i}.app"
            leftover.mkdir(parents=True)
            (leftover / "blob").write_bytes(b"o" * (1100 * 1024))
            expected[str(leftover)] = int(
                subprocess.check_output(["du", "-sk", str(leftover)]).split()[0]) * 1024
        ext = self.sd / "Android" / "data" / "com.ext.old"
        ext.mkdir(parents=True)
        (ext / "blob").write_bytes(b"e" * (1200 * 1024))
        expected[str(ext)] = int(
            subprocess.check_output(["du", "-sk", str(ext)]).split()[0]) * 1024
        matched = self.data / "data" / "com.new.app"
        matched.mkdir(parents=True)
        (matched / "f").write_bytes(b"n")
        system = self.data / "data" / "com.android.foo"
        system.mkdir(parents=True)
        bindir, log = self.wrappers("du", "sed", "tr", "sort")
        bindir.mkdir(exist_ok=True)
        pm = bindir / "pm"
        esc = chr(92)
        pm.write_text("#!/bin/sh\nprintf 'package:com.new.app" + esc + "r" + esc + "n'\n")
        pm.chmod(0o755)
        result = self.run_script(self.export("scanlist", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        items = {}
        for line in result.stdout.splitlines():
            if line.startswith("ADGOD_ITEM_B64\t"):
                _, sz, enc = line.split("\t")
                items[base64.b64decode(enc).decode()] = int(sz)
        self.assertEqual(items, expected)
        calls = log.read_text().splitlines() if log.exists() else []
        du_calls = [l for l in calls if l.startswith("du ")]
        # All candidate dirs go through one xargs batch (9 dirs < 256): one du, not per dir.
        self.assertEqual(len(du_calls), 1, du_calls)
        self.assertFalse(any(l.startswith(("sed ", "tr ", "sort ")) for l in calls), calls)

    def test_corpse_scanlist_parallelizes_du_batches(self):
        dirs = []
        for i in range(300):
            d = self.data / "data" / f"com.old.p{i:03}"
            d.mkdir(parents=True)
            (d / "f").write_bytes(b"x" * 2048)
            dirs.append(str(d))
        bindir, log = self.wrappers("xargs")
        bindir.mkdir(exist_ok=True)
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\necho package:com.new.app\n")
        pm.chmod(0o755)
        result = self.run_script(self.export("scanlist", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        self.assertEqual(self.parse_scan_items(result.stdout), set(dirs))
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertTrue(any(l.startswith("xargs -n 256 -P 4 du -sk") for l in calls), calls)

    def test_corpse_scanlist_falls_back_when_du_lines_short(self):
        leftover = self.data / "data" / "com.only.app"
        leftover.mkdir(parents=True)
        (leftover / "f").write_bytes(b"a" * 4096)
        bindir, log = self.wrappers("du")
        bindir.mkdir(exist_ok=True)
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\necho package:com.new.app\n")
        pm.chmod(0o755)
        real_du = __import__("shutil").which("du")
        # First du call (the batch) emits no lines, forcing the per-item fallback.
        counter = bindir / "batch.count"
        du = bindir / "du"
        du.write_text("#!/bin/sh\n"
                      "if [ ! -f '" + str(counter) + "' ]; then : > '" + str(counter) + "'; exit 0; fi\n"
                      "exec " + real_du + ' "$@"\n')
        du.chmod(0o755)
        result = self.run_script(self.export("scanlist", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = {}
        for line in result.stdout.splitlines():
            if line.startswith("ADGOD_ITEM_B64\t"):
                _, sz, enc = line.split("\t")
                items[base64.b64decode(enc).decode()] = int(sz)
        self.assertEqual(set(items), {str(leftover)})
        self.assertGreater(items[str(leftover)], 0)

    def test_corpse_report_du_and_date_parsed_in_shell(self):
        leftover = self.data / "data" / "com.old.app"
        leftover.mkdir(parents=True)
        (leftover / "data.bin").write_bytes(b"o" * 4096)
        bindir, log = self.wrappers("cut", "awk", "sed", "tr", "sort")
        bindir.mkdir(exist_ok=True)
        pm = bindir / "pm"
        esc = chr(92)
        pm.write_text("#!/bin/sh\nprintf 'package:com.new.app" + esc + "r" + esc + "n'\n")
        pm.chmod(0o755)
        result = self.run_script(self.export("script", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("com.old.app", result.stdout)
        self.assertIn("STAT=1|", result.stdout)
        self.assertNotIn("STAT=1|0", result.stdout)
        self.assertNotIn("大小未知", result.stdout.split("com.old.app")[1].splitlines()[0])
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse(any(l.startswith(("cut ", "awk ", "sed ", "tr ", "sort ")) for l in calls), calls)

    def test_corpse_report_batches_du_across_candidates(self):
        names = ["com.old.one", "com.old.two", "com.old.three"]
        total = 0
        for i, name in enumerate(names):
            d = self.data / "data" / name
            d.mkdir(parents=True)
            (d / "blob").write_bytes(b"o" * ((1100 + i * 100) * 1024))
            total += int(__import__("subprocess").check_output(["du", "-sk", str(d)]).split()[0]) * 1024
        bindir, log = self.wrappers("du", "stat")
        bindir.mkdir(exist_ok=True)
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\necho package:com.new.app\n")
        pm.chmod(0o755)
        result = self.run_script(self.export("script", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=3|{total}", result.stdout)
        for name in names:
            self.assertIn("疑似残留 " + name, result.stdout)
        calls = log.read_text().splitlines()
        du_calls = [l for l in calls if l.startswith("du ")]
        # Three candidates go through one xargs batch (<=256 dirs): one du call.
        self.assertEqual(len(du_calls), 1, du_calls)
        stat_calls = [l for l in calls if l.startswith("stat ")]
        # Modification times are also collected in one stat batch, not per dir.
        self.assertEqual(len(stat_calls), 1, stat_calls)

    def test_corpse_report_falls_back_when_du_lines_short(self):
        dirs = []
        for name in ("com.fallback.a", "com.fallback.b"):
            d = self.data / "data" / name
            d.mkdir(parents=True)
            (d / "f").write_bytes(b"f" * 4096)
            dirs.append(d)
        bindir, log = self.wrappers("du")
        bindir.mkdir(exist_ok=True)
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\necho package:com.new.app\n")
        pm.chmod(0o755)
        real_du = __import__("shutil").which("du")
        counter = bindir / "batch.count"
        du = bindir / "du"
        du.write_text("#!/bin/sh\n"
                      "if [ ! -f '" + str(counter) + "' ]; then : > '" + str(counter) + "'; exit 0; fi\n"
                      "exec " + real_du + ' "$@"\n')
        du.chmod(0o755)
        result = self.run_script(self.export("script", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|", result.stdout)
        self.assertNotIn("STAT=2|0", result.stdout)
        for d in dirs:
            self.assertIn("疑似残留 " + d.name, result.stdout)

    # ------------------------------------------------ round 88 base64 -w 0 and no cut

    def test_selection_long_path_uses_base64_w0_without_tr(self):
        download = self.sd / "Download"
        download.mkdir()
        p = download / ("长" * 40 + ".apk")
        p.write_bytes(b"apk")
        bindir, log = self.wrappers("tr")
        result = self.run_script(self.export("scanlist", "apkclean"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(p)})
        self.assertFalse(log.exists(), "base64 -w 0 must avoid tr")

    def test_selection_base64_without_w_falls_back_to_tr(self):
        import shlex
        import shutil
        download = self.sd / "Download"
        download.mkdir()
        p = download / ("长" * 40 + ".apk")
        p.write_bytes(b"apk")
        bindir, log = self.wrappers("tr")
        wrapper = bindir / "base64"
        wrapper.write_text("#!/bin/sh\nfor a do [ \"$a\" != -w ] || exit 1; done\nexec "
                           + shlex.quote(shutil.which("base64")) + ' "$@"\n')
        wrapper.chmod(0o755)
        result = self.run_script(self.export("scanlist", "apkclean"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(p)})
        self.assertTrue(any(l.startswith("tr ") for l in log.read_text().splitlines()))

    def test_selection_worker_batches_256_records_per_shell(self):
        import shlex
        import shutil
        download = self.sd / "Download"
        download.mkdir()
        for i in range(100):
            (download / f"f{i}.apk").write_bytes(b"apk")
        bindir, log = self.wrappers("sh")
        real_sh = shutil.which("sh")
        wrappers_path = bindir / "sh"
        wrappers_path.write_text(
            "#!/bin/sh\nprintf '%s\\n' \"sh $*\" >> '" + str(log)
            + "'\nexec " + shlex.quote(real_sh) + ' "$@"\n')
        wrappers_path.chmod(0o755)
        result = self.run_script(self.export("scanlist", "apkclean"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.parse_scan_items(result.stdout)), 100)
        sh_calls = [l for l in log.read_text().splitlines() if l.startswith("sh ")]
        # 100 records fit one 256-record worker instead of two 64-record workers.
        self.assertEqual(len(sh_calls), 1, sh_calls)

    def test_selection_base64_fast_path_propagates_failure(self):
        import shlex
        import shutil
        download = self.sd / "Download"
        download.mkdir()
        (download / "a.apk").write_bytes(b"apk")
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        counter = bindir / "base64.count"
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh\nn=0\n[ -f " + shlex.quote(str(counter))
            + " ] && read -r n < " + shlex.quote(str(counter))
            + "\nn=$((n+1))\nprintf '%s\\n' \"$n\" > " + shlex.quote(str(counter))
            + "\n[ \"$n\" -lt 2 ] || exit 1\nexec "
            + shlex.quote(shutil.which("base64")) + ' "$@"\n')
        wrapper.chmod(0o755)
        result = self.run_script(self.export("scanlist", "apkclean"), bindir)
        # Probe succeeds, then the encode fails; the scan must fail closed.
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("ADGOD_SCAN_DONE", result.stdout)
        self.assertNotIn("ADGOD_ITEM_B64\t", result.stdout)

    def test_trash_list_avoids_cut_and_tr(self):
        from test_common import record
        trash = self.sd / ".adgod-trash"
        trash.mkdir()
        self.index_dir.mkdir(parents=True)
        dest = trash / "obj1"
        dest.write_bytes(b"x" * 12345)
        orig = self.sd / "Download" / ("长" * 40 + ".bin")
        (self.index_dir / "index.tsv").write_text(record(dest, orig))
        bindir, log = self.wrappers("cut", "tr")
        result = self.run_script(self.export("trashlist", "trashlist"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(lines), 1, result.stdout)
        fields = lines[0].split("\t")
        self.assertEqual(fields[1], "12345")
        self.assertEqual(base64.b64decode(fields[2]).decode(), str(dest))
        self.assertEqual(base64.b64decode(fields[3]).decode(), str(orig))
        self.assertFalse(log.exists(), "trash list must avoid cut and tr")

    def test_trash_list_reuses_validated_base64_fields(self):
        from test_common import record
        trash = self.sd / ".adgod-trash"
        trash.mkdir()
        self.index_dir.mkdir(parents=True)
        pairs = []
        lines = []
        for i in range(2):
            dest = trash / f"obj{i}"
            dest.write_bytes(b"x" * (100 + i))
            orig = self.sd / f"orig{i}.bin"
            pairs.append((dest, orig))
            lines.append(record(dest, orig))
        legacy = (trash / "legacy", self.sd / "legacy.bin")
        legacy[0].write_bytes(b"l" * 7)
        pairs.append(legacy)
        lines.append(f"{legacy[0]}\t{legacy[1]}\n")
        (self.index_dir / "index.tsv").write_text("".join(lines))
        bindir, log = self.wrappers("base64")
        result = self.run_script(self.export("trashlist", "trashlist"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(out), 3, result.stdout)
        for line, (dest, orig) in zip(out, pairs):
            fields = line.split("\t")
            self.assertEqual(base64.b64decode(fields[2]).decode(), str(dest))
            self.assertEqual(base64.b64decode(fields[3]).decode(), str(orig))
        calls = log.read_text().splitlines()
        # 1 probe + 2 decode per V2 record (shell validates canonical padding
        # without re-encoding) + 2 for the legacy record's output edges.
        self.assertLessEqual(len(calls), 1 + 2 * 2 + 2, calls)

    def test_trash_write_record_failure_leaves_no_partial_index_line(self):
        import shlex
        import shutil
        self.write_cfg("config.md", "回收站=1\n")
        junk = self.sd / ".thumbnails"
        junk.mkdir()
        p = junk / "a.tmp"
        p.write_bytes(b"abc")
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        counter = bindir / "base64.count"
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh\nn=0\n[ -f " + shlex.quote(str(counter))
            + " ] && read -r n < " + shlex.quote(str(counter))
            + "\nn=$((n+1))\nprintf '%s\\n' \"$n\" > " + shlex.quote(str(counter))
            + "\n[ \"$n\" -lt 2 ] || exit 1\nexec "
            + shlex.quote(shutil.which("base64")) + ' "$@"\n')
        wrapper.chmod(0o755)
        script = self.export("script", "trash1")
        result = self.run_script(script, bindir)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertTrue(p.exists(), "failed index write must not move the file")
        index = self.index_dir / "index.tsv"
        self.assertFalse(index.exists() and index.read_text().strip(), "no partial index line")

    def test_trash_list_rejects_bad_base64_without_reencode(self):
        from test_common import record
        trash = self.sd / ".adgod-trash"
        trash.mkdir()
        self.index_dir.mkdir(parents=True)
        dest = trash / "ok"
        dest.write_bytes(b"x" * 5)
        orig = self.sd / "o.bin"
        (self.index_dir / "index.tsv").write_text(
            record(dest, orig)
            + "ADGOD_TRASH_V2\tYQ=\tYQ==\n"
            + "ADGOD_TRASH_V2\t%%%\tYQ==\n")
        bindir, log = self.wrappers("base64")
        result = self.run_script(self.export("trashlist", "trashlist"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(out), 1, result.stdout)
        self.assertIn("无效记录", result.stderr)
        calls = log.read_text().splitlines()
        # Probe + two path decodes for the one valid V2 record; no re-encode.
        self.assertLessEqual(len(calls), 3, calls)

    def test_trash_list_batches_du_and_cleans_temp_dir(self):
        import shlex
        from test_common import record
        trash = self.sd / ".adgod-trash"
        trash.mkdir()
        self.index_dir.mkdir(parents=True)
        lines = []
        expected = []
        for i in range(4):
            dest = trash / f"obj{i}"
            size = 1000 + i * 111
            dest.write_bytes(b"x" * size)
            orig = self.sd / f"orig{i}.bin"
            lines.append(record(dest, orig))
            expected.append((str(dest), str(orig), size))
        # Dest containing a newline must fall back to a single-item du without breaking order.
        odd = trash / "odd\nname"
        odd.write_bytes(b"y" * 777)
        odd_orig = self.sd / "odd_orig.bin"
        lines.insert(2, record(odd, odd_orig))
        expected.insert(2, (str(odd), str(odd_orig), 777))
        (self.index_dir / "index.tsv").write_text("".join(lines))
        bindir, log = self.wrappers("du")
        result = self.run_script(self.export("trashlist", "trashlist"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(out), len(expected), result.stdout)
        for line, (dest, orig, size) in zip(out, expected):
            fields = line.split("\t")
            self.assertEqual(int(fields[1]), size, line)
            self.assertEqual(base64.b64decode(fields[2]).decode(), dest)
            self.assertEqual(base64.b64decode(fields[3]).decode(), orig)
        du_calls = [shlex.split(l) for l in log.read_text().splitlines() if l.startswith("du ")]
        # One single-item call for the newline path + one batch call for the 4 safe paths.
        self.assertEqual(len(du_calls), 2, du_calls)
        batch = [c for c in du_calls if len(c) > 3]
        self.assertEqual(len(batch), 1, du_calls)
        self.assertEqual(len(batch[0]) - 2, 4, batch[0])
        leftovers = [p.name for p in self.restricted.iterdir() if p.name.startswith(".adgod-list")]
        self.assertEqual(leftovers, [], leftovers)

    def test_trash_list_batch_mismatch_falls_back_per_item(self):
        import shutil
        from test_common import record
        trash = self.sd / ".adgod-trash"
        trash.mkdir()
        self.index_dir.mkdir(parents=True)
        lines = []
        expected = []
        for i in range(3):
            dest = trash / f"obj{i}"
            size = 500 + i * 37
            dest.write_bytes(b"x" * size)
            orig = self.sd / f"orig{i}.bin"
            lines.append(record(dest, orig))
            expected.append((str(dest), size))
        (self.index_dir / "index.tsv").write_text("".join(lines))
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        (bindir / "du").write_text(
            "#!/bin/sh\nif [ $# -gt 3 ]; then shift; shift; exec \""
            + shutil.which("du") + "\" -sb \"$@\"; fi\nexec \""
            + shutil.which("du") + "\" \"$@\"\n")
        (bindir / "du").chmod(0o755)
        result = self.run_script(self.export("trashlist", "trashlist"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(out), len(expected), result.stdout)
        for line, (dest, size) in zip(out, expected):
            fields = line.split("\t")
            self.assertEqual(int(fields[1]), size, line)
            self.assertEqual(base64.b64decode(fields[2]).decode(), dest)

    def test_trash_empty_skips_selection_key_encoding(self):
        from test_common import record
        trash = self.sd / ".adgod-trash"
        trash.mkdir()
        self.index_dir.mkdir(parents=True)
        lines = []
        total = 0
        for i in range(5):
            dest = trash / f"obj{i}"
            dest.write_bytes(b"x" * (10 + i))
            total += 10 + i
            lines.append(record(dest, self.sd / f"orig{i}.bin"))
        (self.index_dir / "index.tsv").write_text("".join(lines))
        bindir, log = self.wrappers("base64")
        result = self.run_script(self.export("trashempty", "trashempty"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=5|{total}", result.stdout)
        self.assertEqual(list(trash.iterdir()), [])
        self.assertEqual((self.index_dir / "index.tsv").read_text(), "")
        calls = log.read_text().splitlines()
        # 1 probe + 4 per record (2 decode + 2 canonical re-encode); no key encode.
        self.assertLessEqual(len(calls), 1 + 4 * 5, calls)

    def test_empty_script_dir_pass_merged_and_keeps_android_data_guard(self):
        common = self.sd / "tmp" / "e1" / "e2"
        common.mkdir(parents=True)
        cache_empty = self.sd / "Android" / "data" / "com.app" / "cache" / "c1"
        cache_empty.mkdir(parents=True)
        protected = self.sd / "Android" / "data" / "com.app" / "files"
        protected.mkdir(parents=True)
        bindir, log = self.wrappers("find")
        est = self.run_script(self.export("estimate", "empty"), bindir)
        self.assertEqual(est.returncode, 0, est.stderr)
        # common e1/e2 + cache/c1; protected files dir stays out.
        self.assertIn("STAT=2|", est.stdout)
        # file phase (common + Android/data) + one merged empty-dir find.
        self.assertEqual(len(self.find_calls(log)), 3, self.find_calls(log))
        bindir, log = self.wrappers("find")
        res = self.run_script(self.export("script", "empty"), bindir)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertFalse(common.exists())
        self.assertFalse(cache_empty.exists())
        self.assertTrue(protected.exists())

    def test_emptydir_single_bottom_up_find_pass(self):
        chain = self.sd / "Download" / "a" / "b" / "c" / "d" / "e"
        chain.mkdir(parents=True)
        protected = self.sd / "Android" / "data" / "com.app" / "cache" / "deep"
        protected.mkdir(parents=True)
        marker = self.sd / "Documents" / ".stfolder" / "nested"
        marker.mkdir(parents=True)
        bindir, log = self.wrappers("find")
        est = self.run_script(self.export("estimate", "emptydir"), bindir)
        self.assertEqual(est.returncode, 0, est.stderr)
        # Estimate keeps the old single-pass empty count (leaf only).
        self.assertIn("STAT=1|0", est.stdout)
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))
        bindir, log = self.wrappers("find")
        log.write_text("")
        res = self.run_script(self.export("script", "emptydir"), bindir)
        self.assertEqual(res.returncode, 0, res.stderr)
        # Nested chain collapses in one traversal: children removed before parents.
        self.assertIn("STAT=5|0", res.stdout)
        self.assertFalse((self.sd / "Download" / "a").exists())
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))
        self.assertTrue(protected.exists())
        self.assertTrue(marker.exists())

    def test_empty_script_batches_rmdir_per_xargs_chunk(self):
        tmp = self.sd / "tmp"
        dirs = [tmp / f"e{i}" for i in range(6)]
        for d in dirs:
            d.mkdir(parents=True)
        bindir, log = self.wrappers("rmdir")
        res = self.run_script(self.export("script", "empty"), bindir)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("删除空文件 0 个, 空目录 6 个", res.stdout)
        self.assertIn("STAT=6|0", res.stdout)
        for d in dirs:
            self.assertFalse(d.exists())
        calls = log.read_text().splitlines() if log.exists() else []
        rmdirs = [l for l in calls if l.startswith("rmdir ")]
        # All six empty dirs share one xargs chunk, so one rmdir invocation.
        self.assertEqual(len(rmdirs), 1, rmdirs)
        self.assertEqual(len(rmdirs[0].split()), 7, rmdirs[0])

    def test_empty_estimate_counts_in_worker_without_wc(self):
        tmp = self.sd / "tmp"
        for i in range(6):
            (tmp / f"e{i}").mkdir(parents=True)
        bindir, log = self.wrappers("wc")
        script = self.export("estimate", "empty")
        self.assertIn("xargs -0 -n 256 $adgod_p sh -c 'adgod_n=0; for d", script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=6|0", result.stdout)
        self.assertFalse(log.exists(), "estimate count must not spawn wc")

    def test_corpse_package_validation_uses_shell_without_grep_regex(self):
        base = self.data / "data"
        for name in ("com.new.app", "com.foo.bar", "com..bad", ".hidden", "nodot",
                     "com.good-app", "com.android.foo", "com.google.android.gms"):
            (base / name).mkdir(parents=True)
        (base / "com.foo.bar" / "f.bin").write_bytes(b"f" * 4096)
        bindir, log = self.wrappers("grep")
        bindir.mkdir(exist_ok=True)
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\necho package:com.new.app\n")
        pm.chmod(0o755)
        report = self.run_script(self.export("script", "corpse"), bindir)
        self.assertEqual(report.returncode, 0, report.stderr)
        self.assertIn("疑似残留 com.foo.bar", report.stdout)
        self.assertIn("已匹配安装包 1 处；跳过系统目录 2 处、非标准包名目录 3 处。", report.stdout)
        self.assertIn("STAT=1|", report.stdout)
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertEqual(calls, [], calls)
        if log.exists():
            log.unlink()
        bindir, log = self.wrappers("grep")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\necho package:com.new.app\n")
        pm.chmod(0o755)
        scanned = self.run_script(self.export("scanlist", "corpse"), bindir)
        self.assertEqual(scanned.returncode, 0, scanned.stderr)
        self.assertEqual(self.parse_scan_items(scanned.stdout), {str(base / "com.foo.bar")})
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertEqual(calls, [], calls)
        # Empty package output still aborts instead of treating every directory as leftover.
        pm.write_text("#!/bin/sh\nexit 0\n")
        pm.chmod(0o755)
        empty_report = self.run_script(self.export("script", "corpse"), bindir)
        self.assertNotEqual(empty_report.returncode, 0)
        self.assertIn("包名查询失败或结果为空", empty_report.stdout)
        empty_scan = self.run_script(self.export("scanlist", "corpse"), bindir)
        self.assertNotEqual(empty_scan.returncode, 0)

    def test_trash_estimate_dedupes_android_cache_and_ancestor_roots(self):
        cache = self.sd / "Android" / "data" / "com.app" / "cache"
        cache.mkdir(parents=True)
        (cache / "c.bin").write_bytes(b"c" * 10)
        custom = self.sd / "custom"
        (custom / "sub").mkdir(parents=True)
        (custom / "sub" / "f.bin").write_bytes(b"f" * 20)
        (custom / "g.bin").write_bytes(b"g" * 30)
        (cache / "emptydir").mkdir()
        self.write_cfg("blacklist.md",
                       "/storage/emulated/0/Android/data/com.app/cache\n"
                       "/storage/emulated/0/custom\n"
                       "/storage/emulated/0/custom/sub\n")
        result = self.run_script(self.export("estimate", "trash1"))
        self.assertEqual(result.returncode, 0, result.stderr)
        # Wide cache scan + Android/data cache root must count c.bin once;
        # custom + custom/sub ancestor pair must count both files once each.
        # The empty-dir pass still covers the explicit Android cache root.
        self.assertIn("STAT=4|60", result.stdout)

    # ------------------------------------------------ round 10 merged find passes

    def find_calls(self, log):
        # Exclude the one-time `find -printf` capability probe (find / -maxdepth 0 ...).
        return [l for l in log.read_text().splitlines()
                if l.startswith("find ") and not l.startswith("find / -maxdepth 0 -printf ")]


    def test_trash1_merged_find_roots_glob_and_file_root(self):
        # Glob root matches a directory (traversed) and a plain file (matched by
        # -type f like the old -maxdepth 0 fallback); a blacklist plain-file root
        # is deleted too; all roots go through ONE find invocation.
        (self.restricted / "adgod_dir").mkdir()
        (self.restricted / "adgod_dir" / "in.tmp").write_bytes(b"a" * 5)
        (self.restricted / "adgod_file").write_bytes(b"b" * 7)
        custom_file = self.sd / "custom_file.bin"
        custom_file.write_bytes(b"c" * 11)
        self.write_cfg("blacklist.md", "/storage/emulated/0/custom_file.bin\n")
        bindir, log = self.wrappers("find")
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        # 3 files: glob dir file + glob plain file + blacklist file root.
        self.assertIn("STAT=3|23", result.stdout)
        self.assertFalse((self.restricted / "adgod_dir" / "in.tmp").exists())
        # The glob dir itself stays (only files are deleted; glob roots are not
        # part of the empty-dir pass) but must be empty afterwards.
        self.assertTrue((self.restricted / "adgod_dir").is_dir())
        self.assertEqual(list((self.restricted / "adgod_dir").iterdir()), [])
        self.assertFalse((self.restricted / "adgod_file").exists())
        self.assertFalse(custom_file.exists())
        # One find for junk roots (incl. glob), one for Android/data caches,
        # one for the empty-dir pass.
        self.assertEqual(len(self.find_calls(log)), 3, self.find_calls(log))

    def test_trash1_whitelisted_roots_skip_empty_dir_pass(self):
        # Whitelist every builtin root: the empty-dir pass must be skipped
        # entirely (no second/third find), glob root still handled.
        (self.restricted / "adgod_solo").write_bytes(b"d" * 3)
        builtins = ["/storage/emulated/0/.thumbnails", "/storage/emulated/0/.trash",
                    "/storage/emulated/0/LOST.DIR", "/storage/emulated/0/.nomedia_tmp",
                    "/storage/emulated/0/tmp", "/storage/emulated/0/.cache",
                    "/storage/emulated/0/cache", "/storage/emulated/0/Download/.tmp",
                    "/storage/emulated/0/tencent/QQfile_recv/.tmp",
                    "/storage/emulated/0/tencent/Timfile_recv/.tmp",
                    "/storage/emulated/0/Tencent/MicroMsg/Download/.tmp"]
        self.write_cfg("whitelist.md", "\n".join(builtins) + "\n")
        bindir, log = self.wrappers("find")
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|3", result.stdout)
        self.assertFalse((self.restricted / "adgod_solo").exists())
        # Only the roots find + the Android/data caches find remain.
        self.assertEqual(len(self.find_calls(log)), 2, self.find_calls(log))

    def test_app_cache_single_find_per_base_and_guards(self):
        # pm missing -> `ls -1` fallback; charset guard skips non-pkg names;
        # self package skipped; a plain file named code_cache is NOT collected
        # (-mindepth 1 mirrors the old [ -d ] guard); both bases scanned.
        good = self.user0 / "com.good.app"
        (good / "cache").mkdir(parents=True)
        (good / "cache" / "f1").write_bytes(b"1" * 4)
        (good / "code_cache").mkdir()
        (good / "code_cache" / "f2").write_bytes(b"2" * 6)
        other = self.user0 / "com.other.app"
        (other / "cache").mkdir(parents=True)
        (other / "cache" / "f3").write_bytes(b"3" * 8)
        self_pkg = self.user0 / "com.adgod.app"
        (self_pkg / "cache").mkdir(parents=True)
        (self_pkg / "cache" / "self").write_bytes(b"s" * 10)
        bad = self.user0 / "com bad pkg"
        (bad / "cache").mkdir(parents=True)
        (bad / "cache" / "x").write_bytes(b"x" * 2)
        fileapp = self.user0 / "com.fileapp"
        fileapp.mkdir()
        (fileapp / "code_cache").write_bytes(b"not a dir" )
        (self.user_de / "com.good.app" / "cache").mkdir(parents=True)
        (self.user_de / "com.good.app" / "cache" / "f4").write_bytes(b"4" * 16)
        bindir, log = self.wrappers("find")
        result = self.run_script(self.export("script", "app"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|34", result.stdout)
        self.assertFalse((good / "cache" / "f1").exists())
        self.assertFalse((good / "code_cache" / "f2").exists())
        self.assertFalse((other / "cache" / "f3").exists())
        self.assertFalse((self.user_de / "com.good.app" / "cache" / "f4").exists())
        self.assertTrue((self_pkg / "cache" / "self").exists())
        self.assertTrue((bad / "cache" / "x").exists())
        self.assertTrue((fileapp / "code_cache").exists())
        # One batched find across both bases (user0 + user_de), no per-package finds.
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))

    def test_app_cache_parses_pm_output_without_sed_or_tr(self):
        # pm list output is filtered inside the read loop instead of piping
        # through sed + tr: package: prefix and trailing CR are stripped,
        # unsafe package names are still rejected.
        good = self.user0 / "com.good.app"
        (good / "cache").mkdir(parents=True)
        (good / "cache" / "f1").write_bytes(b"1" * 3)
        other = self.user0 / "com.other.app"
        (other / "cache").mkdir(parents=True)
        (other / "cache" / "f2").write_bytes(b"2" * 5)
        bad = self.user0 / "com.bad pkg"
        (bad / "cache").mkdir(parents=True)
        (bad / "cache" / "keep").write_bytes(b"k" * 7)
        bindir, log = self.wrappers("find", "sed", "tr")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.good.app\\r\\n"
                      "package:com.other.app\\r\\npackage:com.bad pkg\\r\\n'\n")
        pm.chmod(0o755)
        result = self.run_script(self.export("script", "app"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|8", result.stdout)
        self.assertFalse((good / "cache" / "f1").exists())
        self.assertFalse((other / "cache" / "f2").exists())
        self.assertTrue((bad / "cache" / "keep").exists())
        lines = log.read_text().splitlines()
        self.assertFalse([l for l in lines if l.startswith(("sed ", "tr "))], lines)

    def test_display_sanitize_avoids_subshell_in_consume_and_delete(self):
        scripts = [
            self.export("trashrestore"),
            self.export("trashempty"),
            self.export("script", "trash1"),
            self.export("delete", "apkclean", "/storage/emulated/0/Download/a.apk"),
        ]
        for name, script in zip(("trashrestore", "trashempty", "trash1", "delete"), scripts):
            self.assertNotIn("$(adgod_disp", script, name)
            self.assertIn("adgod_sanitize()", script, name)
            self.assertIn("adgod_sanitize \"$", script, name)

    def test_dex2_pm_list_parses_without_sed_or_tr(self):
        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=app\n"
                       "强制重新编译=0\n加速编译=0\n")
        for mode in ("script", "estimate"):
            bindir, log = self.wrappers("sed", "tr")
            esc = chr(92)
            pm = bindir / "pm"
            pm.write_text("#!/bin/sh\nprintf 'package:com.good.a" + esc + "r" + esc + "n"
                          "package:com.good.b" + esc + "r" + esc + "n"
                          "package:com.adgod.app" + esc + "r" + esc + "n'\n")
            pm.chmod(0o755)
            cmd = bindir / "cmd"
            cmd.write_text("#!/bin/sh\nexit 0\n")
            cmd.chmod(0o755)
            result = self.run_script(self.export(mode, "dex2"), bindir)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("STAT=2|0", result.stdout)
            calls = log.read_text().splitlines() if log.exists() else []
            self.assertFalse(any(l.startswith(("sed ", "tr ")) for l in calls), calls)

    def test_video_cache_one_find_across_all_bases(self):
        pkg = "com.ss.android.ugc.aweme"
        ext = self.sd / "Android" / "data" / pkg
        (ext / "cache").mkdir(parents=True)
        (ext / "cache" / "v1").write_bytes(b"1" * 100)
        (ext / "files" / "cache").mkdir(parents=True)
        (ext / "files" / "cache" / "v2").write_bytes(b"2" * 200)
        (self.user0 / pkg / "cache").mkdir(parents=True)
        (self.user0 / pkg / "cache" / "v3").write_bytes(b"3" * 300)
        (self.user_de / pkg / "cache").mkdir(parents=True)
        (self.user_de / pkg / "cache" / "v4").write_bytes(b"4" * 400)
        bindir, log = self.wrappers("find")
        result = self.run_script(self.export("script", "dy"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|1000", result.stdout)
        for p in (ext / "cache" / "v1", ext / "files" / "cache" / "v2",
                  self.user0 / pkg / "cache" / "v3",
                  self.user_de / pkg / "cache" / "v4"):
            self.assertFalse(p.exists())
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))

    def test_im_wx_qq_merged_find_and_micromsg_special(self):
        # qq: two packages, all four candidate roots per package, single find.
        for pkg in ("com.tencent.mobileqq", "com.tencent.tim"):
            base = self.sd / "Android" / "data" / pkg
            (base / "cache").mkdir(parents=True)
            (base / "cache" / "q1").write_bytes(b"q")
            (base / "files" / "cache").mkdir(parents=True)
            (base / "files" / "cache" / "q2").write_bytes(b"q")
        bindir, log = self.wrappers("find")
        result = self.run_script(self.export("script", "qq"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|4", result.stdout)
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))
        # wx: merged find for pkg caches plus the dedicated MicroMsg subtree find.
        mm = self.sd / "tencent" / "MicroMsg"
        (mm / "cache").mkdir(parents=True)
        (mm / "cache" / "m1").write_bytes(b"m")
        (mm / "emoji").mkdir()
        (mm / "emoji" / "m2").write_bytes(b"m")
        (mm / "keep").mkdir()
        (mm / "keep" / "chat.db").write_bytes(b"keep")
        wx_ext = self.sd / "Android" / "data" / "com.tencent.mm" / "cache"
        wx_ext.mkdir(parents=True)
        (wx_ext / "w1").write_bytes(b"w")
        bindir2, log2 = self.wrappers("find")
        log.unlink()  # wrappers share one calls.log; drop the qq run's entries.
        result = self.run_script(self.export("script", "wx"), bindir2)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=3|3", result.stdout)
        self.assertTrue((mm / "keep" / "chat.db").exists(), "chat library was deleted")
        self.assertEqual(len(self.find_calls(log2)), 2, self.find_calls(log2))

    def test_system_merged_finds(self):
        old = __import__("time").time() - 2 * 86400
        dropbox = self.data / "system" / "dropbox"
        dropbox.mkdir(parents=True)
        (dropbox / "drop.bin").write_bytes(b"d" * 20)
        tombs = self.data / "tombstones"
        tombs.mkdir()
        (tombs / "tomb.bin").write_bytes(b"t" * 30)
        anr = self.data / "anr"
        anr.mkdir()
        (anr / "anr.bin").write_bytes(b"a" * 40)
        dcache = self.data / "cache"
        dcache.mkdir(parents=True, exist_ok=True)
        (dcache / "sys.bin").write_bytes(b"c" * 50)
        datalog = self.data / "log"
        datalog.mkdir()
        (datalog / "old.log").write_bytes(b"l" * 60)
        os.utime(datalog / "old.log", (old, old))
        bindir, log = self.wrappers("find")
        result = self.run_script(self.export("script", "system"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=5|200", result.stdout)
        # merged 5-dir find + LOG_FIND + TMP_LOG_FIND = 3 invocations.
        self.assertEqual(len(self.find_calls(log)), 3, self.find_calls(log))

    def test_logcat_merged_finds(self):
        old = __import__("time").time() - 2 * 86400
        dropbox = self.data / "system" / "dropbox"
        dropbox.mkdir(parents=True)
        (dropbox / "drop.bin").write_bytes(b"d" * 20)
        tombs = self.data / "tombstones"
        tombs.mkdir()
        (tombs / "tomb.bin").write_bytes(b"t" * 30)
        anr = self.data / "anr"
        anr.mkdir()
        (anr / "anr.bin").write_bytes(b"a" * 40)
        datalog = self.data / "log"
        datalog.mkdir()
        (datalog / "old.log").write_bytes(b"l" * 60)
        os.utime(datalog / "old.log", (old, old))
        bindir, log = self.wrappers("find")
        result = self.run_script(self.export("script", "logcat"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|150", result.stdout)
        # merged 3-crash-dir find + LOG_FIND + TMP_LOG_FIND = 3 invocations.
        self.assertEqual(len(self.find_calls(log)), 3, self.find_calls(log))

    def test_scan_merged_find_and_file_root_untouched(self):
        (self.sd / ".cache").mkdir()
        (self.sd / ".cache" / "a.tmp").write_bytes(b"x" * 100)
        (self.sd / "tmp").mkdir()
        (self.sd / "tmp" / "b.part").write_bytes(b"y" * 100)
        # A plain FILE at a scan-root position must not be matched (-mindepth 1).
        (self.sd / "cache").write_bytes(b"root file")
        (self.sd / "Android" / "data" / "com.app" / "cache").mkdir(parents=True)
        (self.sd / "Android" / "data" / "com.app" / "cache" / "c.tmp").write_bytes(b"z" * 100)
        bindir, log = self.wrappers("find")
        result = self.run_script(self.export("script", "scan"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=3|300", result.stdout)
        self.assertEqual((self.sd / "cache").read_bytes(), b"root file")
        # merged common-dirs find + Android/data find.
        self.assertEqual(len(self.find_calls(log)), 2, self.find_calls(log))

    def test_cachetop_batched_du_and_size_filter(self):
        internal = self.data / "data"
        big = internal / "com.big.app"
        (big / "cache").mkdir(parents=True)
        (big / "cache" / "blob").write_bytes(b"B" * (1100 * 1024))
        small = internal / "com.small.app"
        (small / "cache").mkdir(parents=True)
        (small / "cache" / "tiny").write_bytes(b"s" * (500 * 1024))
        ext = self.sd / "Android" / "data" / "com.big.ext" / "cache"
        ext.mkdir(parents=True)
        (ext / "blob").write_bytes(b"E" * (2000 * 1024))
        bindir, log = self.wrappers("du", "find", "awk")
        result = self.run_script(self.export("script", "cachetop"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=0|0", result.stdout)
        out = result.stdout
        self.assertIn("com.big.app", out)
        self.assertIn("com.big.ext", out)
        self.assertNotIn("com.small.app", out)
        calls = log.read_text().splitlines()
        du_calls = [l for l in calls if l.startswith("du ")]
        # One find across both bases, one batched du, one filter/format awk.
        self.assertEqual(len(du_calls), 1, du_calls)
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))
        awk_calls = [l for l in calls if l.startswith("awk ")]
        self.assertEqual(awk_calls, [], calls)

    def test_cachetop_report_formats_and_filters_in_shell_without_awk(self):
        (self.data / "data" / "com.alpha.app" / "cache").mkdir(parents=True)
        bindir, log = self.wrappers("awk")
        du = bindir / "du"
        du.write_text("#!/bin/sh\nprintf '2048\\t/data/data/com.alpha.app/cache\\n1024\\t/data/data/com.beta.app/cache\\n'\n")
        du.chmod(0o755)
        result = self.run_script(self.export("script", "cachetop"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("     2.0 MB  /data/data/com.alpha.app/cache", result.stdout)
        self.assertNotIn("com.beta.app", result.stdout)
        self.assertFalse(log.exists() and "awk " in log.read_text(), result.stdout)

    def test_cachetop_and_apptop_cap_rows_in_shell_without_head(self):
        (self.data / "data" / "com.alpha.app" / "cache").mkdir(parents=True)
        bindir, log = self.wrappers("head")
        du = bindir / "du"
        lines = "".join(
            f"printf '{2048 + i}\\t/data/data/com.app{i:02d}/cache\\n'\n" for i in range(35))
        du.write_text("#!/bin/sh\n" + lines)
        du.chmod(0o755)
        result = self.run_script(self.export("script", "cachetop"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [l for l in result.stdout.splitlines() if " MB  " in l]
        self.assertEqual(len(rows), 30, result.stdout)
        self.assertFalse(any(l.startswith("head ") for l in
                                (log.read_text().splitlines() if log.exists() else [])))
        script = self.export("script", "cachetop")
        self.assertNotIn("head -30", script)
        self.assertIn('-lt 30 ] || break', script)
        script = self.export("script", "apptop")
        self.assertNotIn("head -20", script)
        self.assertIn('-lt 20 ] || break', script)

    def test_thumbclean_batched_image_cache_and_mindepth(self):
        (self.sd / ".thumbnails").mkdir()
        (self.sd / ".thumbnails" / "t1").write_bytes(b"1" * 10)
        (self.sd / "DCIM" / ".thumbnails").mkdir(parents=True)
        (self.sd / "DCIM" / ".thumbnails" / "t2").write_bytes(b"2" * 20)
        glide = self.sd / "Android" / "data" / "com.glide.app" / "image_manager_disk_cache"
        glide.mkdir(parents=True)
        (glide / "g1").write_bytes(b"3" * 30)
        # A plain file named image_manager_disk_cache is not a dir: skipped.
        (self.sd / "Android" / "data" / "com.notdir" ).mkdir(parents=True)
        (self.sd / "Android" / "data" / "com.notdir" / "image_manager_disk_cache").write_bytes(b"x")
        # A plain file at a static-root position: skipped (-mindepth 1).
        (self.sd / "Pictures").mkdir()
        (self.sd / "Pictures" / ".thumbnails").write_bytes(b"root file")
        bindir, log = self.wrappers("find")
        result = self.run_script(self.export("script", "thumbclean"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=3|60", result.stdout)
        self.assertEqual((self.sd / "Pictures" / ".thumbnails").read_bytes(), b"root file")
        self.assertEqual(
            (self.sd / "Android" / "data" / "com.notdir" / "image_manager_disk_cache").read_bytes(),
            b"x")
        # static find + outer discovery find + one batched inner find.
        self.assertEqual(len(self.find_calls(log)), 3, self.find_calls(log))

    def test_storage_scan_parses_du_encodes_without_tr_and_builds_bar_in_shell(self):
        big = self.sd / "big"
        big.mkdir()
        (big / "f.bin").write_bytes(b"x" * (3 * 1024 * 1024))
        mid = self.sd / "mid"
        mid.mkdir()
        (mid / "f.bin").write_bytes(b"y" * (1024 * 1024))
        tiny = self.sd / "tiny"
        tiny.mkdir()
        (tiny / "f.bin").write_bytes(b"z" * 10)
        bindir, log = self.wrappers("tr", "awk")
        result = self.run_script(self.export("script", "storage"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("一级项目 3/3", result.stdout)
        self.assertIn("已测量总量 4194314 字节", result.stdout)
        self.assertIn("3.0 MB " + "\u2588" * 20 + " [\u5f52\u5c5e\u672a\u77e5] " + str(big), result.stdout)
        self.assertIn("1.0 MB " + "\u2588" * 6 + " [\u5f52\u5c5e\u672a\u77e5] " + str(mid), result.stdout)
        self.assertIn("0.0 MB  [\u5f52\u5c5e\u672a\u77e5] " + str(tiny), result.stdout)
        self.assertIn("STAT=0|0", result.stdout)
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse(any(l.startswith("tr ") for l in calls), calls)
        # Plain printable paths bypass display escaping without spawning awk.
        awks = [l for l in calls if l.startswith("awk ")]
        self.assertEqual(awks, [], awks)
        script = self.export("script", "storage")
        self.assertNotIn("$(printf '\\t')", script)
        self.assertNotIn("$(adgod_storage_show", script)

    def test_storage_scan_escapes_special_paths_via_slow_path(self):
        names = {"odd\\name": "odd\\\\name", "tab\tname": "tab\\tname",
                 "line\nname": "line\\nname", "dbl\\\\name": "dbl\\\\\\\\name",
                 "ctrl\x01name": "ctrl?name"}
        for name in names:
            d = self.sd / name
            d.mkdir()
            (d / "f.bin").write_bytes(b"x" * 100)
        bindir, log = self.wrappers("awk")
        script = self.export("script", "storage")
        self.assertNotIn("awk ", script)
        self.assertIn("for adgod_tool in timeout du base64 sort;", script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("一级项目 5/5", result.stdout)
        for display in names.values():
            self.assertIn(display, result.stdout)
        awks = [l for l in (log.read_text().splitlines() if log.exists() else [])
                if l.startswith("awk ")]
        self.assertEqual(awks, [], awks)

    def test_storage_scan_caps_top_rows_in_shell_without_head(self):
        for i in range(35):
            d = self.sd / f"dir{i:02}"
            d.mkdir()
            (d / "f.bin").write_bytes(b"x" * (i + 1) * 1024)
        bindir, log = self.wrappers("head")
        script = self.export("script", "storage")
        self.assertNotIn("head -n 30", script)
        self.assertIn('for adgod_tool in timeout du base64 sort;', script)
        self.assertIn('[ "$adgod_rows" -le 30 ] || break', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("一级项目 35/35", result.stdout)
        rows = [l for l in result.stdout.splitlines() if " MB " in l and " [" in l]
        self.assertEqual(len(rows), 30, len(rows))
        # Smallest five entries (dir00..dir04) fall outside TOP30.
        for i in range(5):
            self.assertNotIn(str(self.sd / f"dir{i:02}"), result.stdout)
        head_calls = [l for l in (log.read_text().splitlines() if log.exists() else [])
                      if l.startswith("head ")]
        self.assertEqual(head_calls, [], head_calls)

    def test_dbvacuum_combines_checkpoint_and_vacuum_in_one_sqlite_call(self):
        dbs = self.data / "data"
        for i in range(2):
            d = dbs / f"com.app{i}" / "databases"
            d.mkdir(parents=True)
            (d / "main.db").write_bytes(b"db" * 10)
        bindir, log = self.wrappers("sqlite3", "stat", "head", "xargs")
        sqlite3 = bindir / "sqlite3"
        sqlite3.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"sqlite3 $2\" >> '{log}'\n"
            "case \"$2\" in *integrity_check*) echo ok;; esac\n"
            "exit 0\n"
        )
        sqlite3.chmod(0o755)
        log.write_text("")
        result = self.run_script(self.export("script", "dbvacuum"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("VACUUM 2 个数据库", result.stdout)
        calls = [l for l in log.read_text().splitlines() if l.startswith("sqlite3 ")]
        # Per DB: integrity_check + one combined checkpoint/VACUUM call (old 3).
        self.assertEqual(len(calls), 4, calls)
        combined = [l for l in calls if "wal_checkpoint(TRUNCATE); VACUUM;" in l]
        self.assertEqual(len(combined), 2, calls)
        all_calls = log.read_text().splitlines()
        stat_calls = [l for l in all_calls if l.startswith("stat ")]
        # Per DB: one combined size+owner stat before VACUUM + one size stat after (old 3).
        # Workers run in parallel, so only count the two combined pre-VACUUM stats.
        self.assertEqual(len(stat_calls), 4, stat_calls)
        combined_stats = [l for l in stat_calls if "%s %u:%g" in l]
        self.assertEqual(len(combined_stats), 2, stat_calls)
        # Parallel workers are requested (or xargs falls back to serial automatically).
        self.assertTrue(any(l.startswith("xargs -0 -n 32 -P 4 sh -c ") for l in all_calls), all_calls)
        # integrity_check output is compared as a whole; no extra head subprocess per DB.
        head_calls = [l for l in all_calls if l.startswith("head ")]
        self.assertEqual(head_calls, [])

    def test_dbvacuum_worker_aggregates_released_bytes_and_skips_bad_db(self):
        dbs = self.data / "data"
        for pkg in ("com.shrink", "com.same", "com.bad"):
            d = dbs / pkg / "databases"
            d.mkdir(parents=True)
            (d / "main.db").write_bytes(b"db")
        bindir, log = self.wrappers("sqlite3", "stat", "xargs", "wc")
        sqlite3 = bindir / "sqlite3"
        sqlite3.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"sqlite3 $2 $1\" >> '{log}'\n"
            "case \"$2\" in\n"
            "  *integrity_check*) case \"$1\" in *com.bad*) echo corrupt;; *) echo ok;; esac;;\n"
            "esac\n"
            "exit 0\n"
        )
        sqlite3.chmod(0o755)
        stat = bindir / "stat"
        stat.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"stat $*\" >> '{log}'\n"
            "fmt=$2; p=$3\n"
            "case \"$fmt\" in *%u*) case \"$p\" in *com.shrink*) echo '1000 0:0';; *) echo '500 0:0';; esac;;\n"
            "*) case \"$p\" in *com.shrink*) echo 400;; *) echo 500;; esac;; esac\n"
        )
        stat.chmod(0o755)
        log.write_text("")
        script = self.export("script", "dbvacuum")
        self.assertIn("adgod_n=$((adgod_n+1)); adgod_b=$((adgod_b+freed))", script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("VACUUM 2 个数据库，释放 600 字节", result.stdout)
        self.assertIn("STAT=2|600", result.stdout)
        self.assertIn("跳过(校验失败)", result.stdout)
        self.assertIn("com.bad", result.stdout)
        calls = log.read_text().splitlines()
        self.assertFalse(any(l.startswith("wc ") for l in calls), calls)
        vacuumed = [l for l in calls if l.startswith("sqlite3 ") and "wal_checkpoint(TRUNCATE); VACUUM;" in l]
        self.assertEqual(len(vacuumed), 2, calls)
        self.assertFalse(any("com.bad" in l for l in vacuumed), vacuumed)

    def test_sjk_batches_sqlite_workers_and_avoids_tr_trim(self):
        for i in range(3):
            d = self.user0 / f"com.app{i}" / "databases"
            d.mkdir(parents=True)
            (d / "main.db").write_bytes(b"db")
        de = self.user_de / "com.de.app" / "databases"
        de.mkdir(parents=True)
        (de / "main.db").write_bytes(b"db")
        bindir, log = self.wrappers("sh", "tr", "xargs", "find", "wc")
        sqlite3 = bindir / "sqlite3"
        sqlite3.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"sqlite3 $*\" >> '{log}'\n"
            "exit 0\n"
        )
        sqlite3.chmod(0o755)
        result = self.run_script(self.export("script", "sjk"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("扫描 4 个库, 优化成功 4 个", result.stdout)
        self.assertIn("STAT=4|0", result.stdout)
        calls = log.read_text().splitlines() if log.exists() else []
        sh_calls = [l for l in calls if l.startswith("sh ")]
        # One xargs worker shell for all 4 DBs instead of one shell per DB.
        self.assertEqual(len(sh_calls), 1, sh_calls)
        # user0 and user_de databases are collected by one merged find.
        find_calls = [l for l in calls if l.startswith("find ")]
        self.assertEqual(len(find_calls), 1, find_calls)
        self.assertIn(str(self.user0), find_calls[0])
        self.assertIn(str(self.user_de), find_calls[0])
        # Bounded parallel workers are requested when xargs supports -P.
        self.assertTrue(any(l.startswith("xargs -0 -n 32 -P 4 sh -c ") for l in calls), calls)
        tr_calls = [l for l in calls if l.startswith("tr ")]
        self.assertFalse(any(l.startswith("tr -d") for l in tr_calls), tr_calls)
        self.assertFalse(any(l.startswith("wc -l") for l in calls), calls)

    def test_mover_batches_count_without_wc(self):
        download = self.sd / "Download"
        out = self.sd / "Out"
        download.mkdir()
        out.mkdir()
        for i in range(300):
            (download / f"f{i}.apk").write_bytes(b"x")
        self.write_cfg("mounter_mover.md", "/storage/emulated/0/Download|/storage/emulated/0/Out\n")
        bindir, log = self.wrappers("wc", "xargs")
        result = self.run_script(self.export("script", "mover"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=300|0", result.stdout)
        self.assertEqual(len(list(out.iterdir())), 300)
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse(any(l.startswith("wc ") for l in calls), calls)

    def test_delete_selected_checks_allowed_in_shell_without_per_path_grep(self):
        download = self.sd / "Download"
        download.mkdir()
        selected = []
        for name in ("a.apk", "b.apk", "c.apk"):
            p = download / name
            p.write_bytes(b"apk")
            selected.append(p)
        note = download / "note.txt"
        note.write_bytes(b"not an apk")
        device_paths = [f"/storage/emulated/0/Download/{p.name}" for p in selected + [note]]
        bindir, log = self.wrappers("grep", "awk", "cat")
        script = self.export("delete", "apkclean", *device_paths)
        script = self.sandbox(script)
        for dev in device_paths:
            old = base64.b64encode(dev.encode()).decode()
            new = base64.b64encode(str(download / Path(dev).name).encode()).decode()
            script = script.replace(old, new)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=3|", result.stdout)
        for p in selected:
            self.assertFalse(p.exists())
        self.assertTrue(note.exists())
        self.assertIn("跳过不再匹配或越界的候选", result.stderr)
        self.assertNotIn("grep -Fxq", script)
        self.assertIn("ADGOD_SCAN_COMPLETE=0", script)
        calls = log.read_text().splitlines() if log.exists() else []
        # Scan-complete marker check is merged into the shell allowed-list loop;
        # no grep/awk/cat is spawned at all.
        self.assertEqual(calls, [], calls)

    def test_delete_selected_requires_complete_marker_in_merged_loop(self):
        download = self.sd / "Download"
        download.mkdir()
        p = download / "a.apk"
        p.write_bytes(b"apk")
        dev = "/storage/emulated/0/Download/a.apk"
        script = self.export("delete", "apkclean", dev)
        script = self.sandbox(script)
        old = base64.b64encode(dev.encode()).decode()
        new = base64.b64encode(str(p).encode()).decode()
        script = script.replace(old, new)
        self.assertIn("printf 'ADGOD_SCAN_DONE\\n'", script)
        broken = script.replace("printf 'ADGOD_SCAN_DONE\\n'", ":")
        result = self.run_script(broken)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("候选复验不完整", result.stderr)
        self.assertTrue(p.exists())

    def test_delete_selected_caches_root_realpath(self):
        download = self.sd / "Download"
        download.mkdir()
        selected = []
        for i in range(20):
            p = download / f"p{i}.apk"
            p.write_bytes(b"apk")
            selected.append(p)
        device_paths = [f"/storage/emulated/0/Download/{p.name}" for p in selected]
        bindir, log = self.wrappers("readlink")
        script = self.export("delete", "apkclean", *device_paths)
        script = self.sandbox(script)
        for dev in device_paths:
            old = base64.b64encode(dev.encode()).decode()
            new = base64.b64encode(str(download / Path(dev).name).encode()).decode()
            script = script.replace(old, new)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=20|", result.stdout)
        for p in selected:
            self.assertFalse(p.exists())
        readlinks = [l for l in log.read_text().splitlines() if l.startswith("readlink ")]
        # Root and shared parent directory realpaths are cached: not one per file.
        self.assertLessEqual(len(readlinks), 5, readlinks)

    def test_delete_selected_reuses_scan_sizes_without_stat_or_du(self):
        download = self.sd / "Download"
        download.mkdir()
        sizes = [5, 17, 33]
        device_paths = []
        for i, size in enumerate(sizes):
            p = download / f"f{i}.apk"
            p.write_bytes(b"x" * size)
            device_paths.append(f"/storage/emulated/0/Download/{p.name}")
        bindir, log = self.wrappers("stat", "du")
        script = self.sandbox(self.export("delete", "apkclean", *device_paths))
        for dev in device_paths:
            actual = str(download / Path(dev).name)
            script = script.replace(base64.b64encode(dev.encode()).decode(),
                                    base64.b64encode(actual.encode()).decode())
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=3|{sum(sizes)}", result.stdout)
        for p in download.iterdir():
            self.fail(f"not deleted: {p}")
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse(any(l.startswith("stat ") for l in calls), calls)

        cache = self.data / "data" / "com.foo.bar" / "cache"
        cache.mkdir(parents=True)
        (cache / "big.bin").write_bytes(b"x" * 1_200_000)
        dev = "/data/data/com.foo.bar/cache"
        bindir, log = self.wrappers("stat", "du")
        script = self.export("delete", "cachetop", dev)
        script = script.replace(base64.b64encode(dev.encode()).decode(),
                                base64.b64encode(str(cache).encode()).decode())
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"STAT=1\|[1-9][0-9]*")
        self.assertFalse(cache.exists())
        calls = log.read_text().splitlines() if log.exists() else []
        du_calls = [l for l in calls if l.startswith("du ")]
        # One batched du during candidate re-scan; delete reuses its size.
        self.assertEqual(len(du_calls), 1, du_calls)
        self.assertFalse(any(l.startswith("stat ") for l in calls), calls)

    def test_apptop_reports_both_data_roots(self):
        inner = self.data / "data" / "com.alpha.app"
        inner.mkdir(parents=True)
        (inner / "f.bin").write_bytes(b"a" * 2048)
        outer = self.sd / "Android" / "data" / "com.beta.app"
        outer.mkdir(parents=True)
        (outer / "f.bin").write_bytes(b"b" * 2048)
        bindir, log = self.wrappers("du")
        result = self.run_script(self.export("script", "apptop"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("com.alpha.app", result.stdout)
        self.assertIn("com.beta.app", result.stdout)
        self.assertIn("STAT=0|0", result.stdout)
        du_calls = [l for l in log.read_text().splitlines() if l.startswith("du ")]
        self.assertEqual(len(du_calls), 2, du_calls)

    def test_apptop_formats_in_shell_without_awk(self):
        bindir, log = self.wrappers("du", "awk")
        du = bindir / "du"
        du.write_text("#!/bin/sh\nprintf '2048\\t/data/data/com.alpha.app\\n'\n")
        du.chmod(0o755)
        result = self.run_script(self.export("script", "apptop"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("   2.0 MB  /data/data/com.alpha.app", result.stdout)
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse(any(l.startswith("awk ") for l in calls), calls)

    def test_brokenlink_accumulates_across_xargs_batches_and_caps_display(self):
        for i in range(55):
            (self.sd / f"broken_{i:02d}").symlink_to(self.sd / f"missing_{i:02d}")
        ok = self.sd / "real_file"
        ok.write_bytes(b"x")
        (self.sd / "good_link").symlink_to(ok)
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        real = shutil.which("xargs")
        (bindir / "xargs").write_text(
            "#!/bin/sh\nexec " + shlex.quote(real) + ' -n 2 "$@"\n')
        (bindir / "xargs").chmod(0o755)
        result = self.run_script(self.export("script", "brokenlink"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("共 55 个失效链接", result.stdout)
        self.assertIn("STAT=55|0", result.stdout)
        shown = [l for l in result.stdout.splitlines() if l.startswith("失效链接: ")]
        self.assertEqual(len(shown), 50, shown)
        self.assertNotIn("good_link", result.stdout)

    def test_brokenlink_counts_only_missing_targets(self):
        broken = self.sd / "broken_link"
        broken.symlink_to(self.sd / "missing_target")
        valid = self.sd / "valid_link"
        (self.sd / "real.txt").write_bytes(b"ok")
        valid.symlink_to(self.sd / "real.txt")
        result = self.run_script(self.export("script", "brokenlink"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("共 1 个失效链接", result.stdout)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertIn(str(broken), result.stdout)
        self.assertNotIn(str(valid), result.stdout)

    def test_memtrim_script_reads_meminfo_without_awk(self):
        script = self.export("script", "memtrim")
        self.assertNotIn("awk", script)
        self.assertIn("MemAvailable:", script)

    def test_trash_moves_batch_index_lock_per_worker(self):
        self.write_cfg("config.md", "回收站=1\n")
        (self.sd / ".thumbnails" / "bulk").mkdir(parents=True)
        for i in range(70):
            (self.sd / ".thumbnails" / "bulk" / f"f{i}.tmp").write_bytes(b"z")
        bindir, log = self.wrappers("flock")
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=71|0", result.stdout)
        index = self.index_dir / "index.tsv"
        records = [l for l in index.read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 70, records)
        flocks = [l for l in log.read_text().splitlines() if l.startswith("flock ")]
        # Prelude lock/unlock + one lock/unlock per xargs worker (2 workers for 70 files).
        self.assertLessEqual(len(flocks), 6, flocks)

    def test_trash_moves_append_index_without_full_rewrite(self):
        self.write_cfg("config.md", "回收站=1\n")
        self.index_dir.mkdir(parents=True)
        (self.index_dir / "index.tsv").write_text("")
        (self.sd / ".thumbnails" / "bulk").mkdir(parents=True)
        for i in range(5):
            (self.sd / ".thumbnails" / "bulk" / f"f{i}.tmp").write_bytes(b"z")
        bindir, log = self.wrappers("mktemp", "cat")
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=6|0", result.stdout)
        index = self.index_dir / "index.tsv"
        records = [l for l in index.read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 5, records)
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertEqual([l for l in calls if l.startswith("mktemp ")], [], calls)
        self.assertEqual([l for l in calls if l.startswith("cat ")], [], calls)

    def test_rm_list_batches_non_trash_rm_per_worker(self):
        thumbs = self.sd / ".thumbnails"
        thumbs.mkdir()
        sizes = [11, 22, 33]
        for i, sz in enumerate(sizes):
            (thumbs / f"f{i}.tmp").write_bytes(b"x" * sz)
        bindir, log = self.wrappers("rm")
        script = self.export("script", "thumbclean")
        self.assertNotIn("eval \"adgod_s", script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=3|{sum(sizes)}", result.stdout)
        self.assertEqual(list(thumbs.iterdir()), [])
        lines = log.read_text().splitlines()
        rm_calls = [l for l in lines if l.startswith("rm -f ")]
        # Three records fit one xargs worker: one batched rm instead of three.
        self.assertEqual(len(rm_calls), 1, rm_calls)
        for i in range(3):
            self.assertIn(f"f{i}.tmp", rm_calls[0])

    def test_rm_list_batch_failure_falls_back_per_item(self):
        thumbs = self.sd / ".thumbnails"
        thumbs.mkdir()
        good1 = thumbs / "good1.tmp"
        bad = thumbs / "failme.tmp"
        good2 = thumbs / "good2.tmp"
        good1.write_bytes(b"a" * 13)
        bad.write_bytes(b"b" * 17)
        good2.write_bytes(b"c" * 19)
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        log = self.root / "calls.log"
        real_rm = shutil.which("rm")
        rm = bindir / "rm"
        rm.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"rm $*\" >> '{log}'\n"
            "for a in \"$@\"; do case \"$a\" in *failme*) exit 1;; esac; done\n"
            f"exec '{real_rm}' \"$@\"\n"
        )
        rm.chmod(0o755)
        result = self.run_script(self.export("script", "thumbclean"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|32", result.stdout)
        self.assertFalse(good1.exists())
        self.assertFalse(good2.exists())
        self.assertTrue(bad.exists())
        rm_calls = [l for l in log.read_text().splitlines()
                    if l.startswith("rm -f ")]
        # One failed batch call, then one fallback call per eligible file.
        self.assertEqual(len(rm_calls), 4, rm_calls)


if __name__ == "__main__":
    unittest.main(verbosity=2)
