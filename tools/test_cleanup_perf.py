#!/usr/bin/env python3
"""Regression tests for cleanup-engine scan/hash/whitelist performance changes.

The tests compile the real Cleaner.java against tiny Android/RootEnv stubs, export
the actual generated shell, rewrite the fixed device paths into an isolated temp
tree, syntax-check with `sh -n`, and run it with instrumented host tools.
"""
import base64
import os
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
        self.assertTrue(any(l.startswith("xargs -r -0 -n 256 -P 4 ") for l in lines), lines[:5])

    def test_trash_lowercase_paths_skip_tr_and_uppercase_fallback_matches(self):
        self.write_cfg("whitelist.md",
                       "/storage/emulated/0/.thumbnails/keep\n"
                       "/storage/emulated/0/.thumbnails/upper\n")
        keep = self.sd / ".thumbnails" / "keep"
        keep.mkdir(parents=True)
        (keep / "a.tmp").write_bytes(b"a")
        upper = self.sd / ".thumbnails" / "Upper"
        upper.mkdir(parents=True)
        (upper / "b.tmp").write_bytes(b"b")
        bindir, log = self.wrappers("tr")
        result = self.run_script(self.export("estimate", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertTrue((keep / "a.tmp").exists())
        self.assertTrue((upper / "b.tmp").exists())
        calls = log.read_text().splitlines() if log.exists() else []
        tr_calls = [l for l in calls if l.startswith("tr ")]
        # Only the uppercase candidate path needs tr; lowercase path/whitelist skip it entirely.
        self.assertEqual(len(tr_calls), 1, tr_calls)

    def test_trash_whitelist_caches_parent_realpath_per_directory(self):
        self.write_cfg("whitelist.md", "/storage/emulated/0/.thumbnails/keep\n")
        keep = self.sd / ".thumbnails" / "keep"
        keep.mkdir(parents=True)
        (keep / "a.tmp").write_bytes(b"a")
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        for i in range(40):
            (bulk / f"f{i}.tmp").write_bytes(b"x")
        bindir, log = self.wrappers("readlink")
        result = self.run_script(self.export("estimate", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=40|40", result.stdout)
        calls = log.read_text().splitlines() if log.exists() else []
        readlinks = [l for l in calls if l.startswith("readlink ")]
        # One whitelist entry realpath + one per distinct candidate parent directory.
        self.assertLessEqual(len(readlinks), 5, readlinks)

    def test_trash_mode_batches_timestamp_and_skips_unused_stat(self):
        self.write_cfg("config.md", "回收站=1\n")
        (self.sd / ".thumbnails" / "bulk").mkdir(parents=True)
        for i in range(70):
            (self.sd / ".thumbnails" / "bulk" / f"f{i}.tmp").write_bytes(b"z")
        bindir, log = self.wrappers("date", "stat", "flock", "mktemp")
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
        flocks = [l for l in lines if l.startswith("flock ")]
        # 预算起始 + worker 预算检查 + 70 文件同批只计算一次回收站时间戳。
        self.assertEqual(len(dates), 3, dates)
        self.assertEqual(len(stats), 0, stats)
        # One outer index init lock + one lock per xargs batch (70 files = 1 batch of 256).
        self.assertEqual(len(flocks), 2, flocks)
        # Only index initialization allocates a temp file; per-file append is O(1).
        self.assertEqual(len([l for l in lines if l.startswith("mktemp ")]), 1, lines)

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
        calls = log.read_text().splitlines()
        dates = [l for l in calls if l.startswith("date ")]
        self.assertEqual(len(dates), 1, dates)
        flocks = [l for l in calls if l.startswith("flock ")]
        self.assertEqual(len(flocks), 2, flocks)  # prelude init + one lock for selected batch
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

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
        lines = log.read_text().splitlines()
        self.assertFalse(any(l.startswith("stat ") for l in lines), lines)
        finds = [l for l in lines if l.startswith("find ")]
        self.assertEqual(len(finds), 2, finds)  # capability probe + one selection find
        self.assertTrue(any(l.startswith("find / -maxdepth 0 -printf ") for l in finds), finds)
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
        real_find = shutil.which("find")
        wrapper = bindir / "find"
        wrapper.write_text("#!/bin/sh\nfor a do [ \"$a\" != \"-printf\" ] || exit 1; done\nexec "
                           + shlex.quote(real_find) + ' "$@"\n')
        wrapper.chmod(0o755)
        script = self.export("scanlist", "apkclean")
        self.assertIn("adgod_pf", script)
        self.assertIn("-printf 'S%s\\t%p\\0'", script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), set(map(str, paths)))
        stats = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        # 裸路径记录整批一次 `stat -c %s -- <args>`，不再每文件一个 stat。
        self.assertEqual(len(stats), 1, stats)
        self.assertTrue(stats[0].startswith("stat -c %s -- "), stats)

        # round 160: 70 个裸路径候选按 xargs 64 分两批，各一次批量 stat。
        many = self.sd / "Download"
        expected = set()
        sizes = {}
        for i in range(70):
            p = many / f"old{i:02d}.apk"
            payload = b"x" * (i + 1)
            p.write_bytes(payload)
            expected.add(str(p))
            sizes[str(p)] = len(payload)
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        got = self.parse_scan_items(result.stdout)
        self.assertTrue(expected.issubset(got), got)
        parsed = {base64.b64decode(line.split("\t")[2]).decode(): int(line.split("\t")[1])
                  for line in result.stdout.splitlines() if line.startswith("ADGOD_ITEM_B64\t")}
        for path in expected:
            self.assertEqual(parsed[path], sizes[path])
        stats = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        self.assertEqual(len(stats), 1, stats)

    def test_round160_selection_falls_back_when_batch_stat_misaligns(self):
        import shlex
        import shutil
        download = self.sd / "Download"
        download.mkdir()
        paths = []
        for i in range(3):
            p = download / f"a{i}.apk"
            p.write_bytes(b"apk" * (i + 1))
            paths.append(p)
        bindir, log = self.wrappers("stat")
        real_find = shutil.which("find")
        find_wrapper = bindir / "find"
        find_wrapper.write_text("#!/bin/sh\nfor a do [ \"$a\" != \"-printf\" ] || exit 1; done\nexec "
                                + shlex.quote(real_find) + ' "$@"\n')
        find_wrapper.chmod(0o755)
        real_stat = shutil.which("stat")
        stat_wrapper = bindir / "stat"
        stat_wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'stat %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "if [ $# -gt 4 ]; then exit 1; fi\n"
            f"exec {shlex.quote(real_stat)} \"$@\"\n")
        stat_wrapper.chmod(0o755)
        result = self.run_script(self.export("scanlist", "apkclean"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), set(map(str, paths)))
        stats = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        # One failed batch stat plus one per-record fallback stat per file.
        self.assertEqual(len(stats), 4, stats)

    def test_selection_probe_is_cached_across_multiple_roots(self):
        self.write_cfg("scan.md", "旧文件天数=90\n截图天数=180\n")
        download = self.sd / "Download"
        download.mkdir()
        big = download / "old.bin"
        with big.open("wb") as f:
            f.truncate(11 * 1024 * 1024)
        self.age_file(big, 120)
        shots = []
        for base in (self.sd / "DCIM" / "Screenshots", self.sd / "Pictures" / "Screenshots"):
            base.mkdir(parents=True)
            p = base / "old.png"
            p.write_bytes(b"png")
            self.age_file(p, 200)
            shots.append(p)
        bindir, log = self.wrappers("find", "stat")
        result = self.run_script(self.export("scanlist", "oldfile"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(big), *map(str, shots)})
        lines = log.read_text().splitlines()
        self.assertFalse(any(l.startswith("stat ") for l in lines), lines)
        finds = [l for l in lines if l.startswith("find ")]
        self.assertEqual(sum(1 for l in finds if l.startswith("find / -maxdepth 0 -printf ")), 1, finds)
        # 第 322 轮合并截图根；第 329 轮再合并 Download 与截图根：1 次 probe + 1 次合并 find = 2。
        self.assertEqual(len(finds), 2, finds)
        merged = [l for l in finds if str(self.sd / "DCIM" / "Screenshots") in l]
        self.assertEqual(len(merged), 1, finds)
        self.assertIn(str(self.sd / "Pictures" / "Screenshots"), merged[0])
        self.assertIn(str(download), merged[0])

    def test_dupscan_inline_metadata_sharded_hash_agrees_with_fallback(self):
        expected = self.make_duplicate_tree(include_newline=True)
        bindir, log = self.wrappers("stat", "cut", "sha256sum")
        script = self.export("scanlist", "dupscan")
        self.assertIn("for k in 0 1 2 3", script)
        self.assertNotIn("IFS=$(printf", script)
        fast = self.run_script(script, bindir)
        self.assertEqual(fast.returncode, 0, fast.stderr)
        self.assertIn("ADGOD_SCAN_DONE", fast.stdout)
        items = self.parse_scan_items(fast.stdout)
        self.assertEqual(len(items), 5, items)
        self.assertTrue(items.issubset(expected), items - expected)
        lines = log.read_text().splitlines()
        self.assertFalse(any(l.startswith(("stat ", "cut ")) for l in lines), lines)
        # 第 308 轮：4 个分片各一次整批 `sha256sum --`，不再每个候选一次。
        sha_calls = [l for l in lines if l.startswith("sha256sum")]
        self.assertEqual(len(sha_calls), 4, lines)
        self.assertTrue(all(" -- " in l for l in sha_calls), sha_calls)
        fallback = self.run_script("ADGOD_PF=0; " + script, bindir)
        self.assertEqual(fallback.returncode, 0, fallback.stderr)
        self.assertEqual(fast.stdout, fallback.stdout)

    def test_dupscan_hash_failure_never_reports_complete_scan(self):
        self.make_duplicate_tree()
        bindir, log = self.wrappers("sha256sum")
        wrapper = bindir / "sha256sum"
        wrapper.write_text("#!/bin/sh\nprintf '%s\\n' 'sha256sum' >> '" + str(log) + "'\nexit 7\n")
        wrapper.chmod(0o755)
        script = self.export("scanlist", "dupscan")
        result = self.run_script(script, bindir)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("ADGOD_SCAN_DONE", result.stdout)
        self.assertEqual(self.parse_scan_items(result.stdout), set())
        report = self.run_script(self.export("script", "dupscan"), bindir)
        self.assertNotEqual(report.returncode, 0)
        self.assertNotIn("STAT=", report.stdout)

    def test_dupscan_shard_write_failure_never_reports_complete_scan(self):
        self.make_duplicate_tree()
        script = self.export("scanlist", "dupscan")
        self.assertIn('>> "$T/hashed.$k"', script)
        script = script.replace('>> "$T/hashed.$k"', '>> "$T/missing/hashed.$k"')
        result = self.run_script(script)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("ADGOD_SCAN_DONE", result.stdout)

    def test_round308_dupscan_hash_batched_per_shard_with_fallback(self):
        # 第 308 轮：dupscan 分片哈希由「每候选一次 sha256sum」改为「每分片一次 xargs 整批 sha256sum --」，
        # 输出行数/哈希格式任一不合就退回逐文件 sha256sum < 口径；两条路径结果一致。
        import shlex
        import shutil
        files = []
        for i in range(10):
            f = self.sd / f"h{i}.bin"
            f.write_bytes(b"same-bytes" * 150000)
            files.append(str(f))
        script = self.export("scanlist", "dupscan")
        self.assertIn("xargs -0 -n 256 sha256sum --", script)
        bindir, log = self.wrappers("sha256sum")
        fast = self.run_script(script, bindir)
        self.assertEqual(fast.returncode, 0, fast.stderr)
        items = self.parse_scan_items(fast.stdout)
        self.assertEqual(len(items), 9, items)  # 同内容 10 份，首份保留，其余 9 份为候选
        self.assertTrue(items.issubset(set(files)), items - set(files))
        calls = [l for l in log.read_text().splitlines() if l.startswith("sha256sum")]
        self.assertEqual(len(calls), 4, calls)  # 4 个分片各一次整批
        self.assertTrue(all(" -- " in l for l in calls), calls)
        # 回退：包装器拒绝 `--`（模拟老版 sha256sum）→ 整批失败并退回逐文件 sha256sum <。
        log.unlink()
        real = shutil.which("sha256sum")
        wrapper = bindir / "sha256sum"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'sha256sum %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "for a do [ \"$a\" != \"--\" ] || exit 1; done\n"
            f"exec {shlex.quote(real)} \"$@\"\n")
        wrapper.chmod(0o755)
        fb = self.run_script(script, bindir)
        self.assertEqual(fb.returncode, 0, fb.stderr)
        self.assertEqual(fb.stdout, fast.stdout)
        calls = [l for l in log.read_text().splitlines() if l.startswith("sha256sum")]
        self.assertGreaterEqual(len(calls), 14, calls)  # 4 次整批尝试 + 10 个逐文件回退
        self.assertTrue(any(l.strip() == "sha256sum" for l in calls), calls)

    def test_bigfiles_inline_metadata_matches_fallback(self):
        self.write_cfg("scan.md", "大文件阈值MB=1\n")
        first = self.sd / "large.bin"
        first.write_bytes(b"b" * 1200000)
        second = self.sd / "large2.bin"
        second.write_bytes(b"c" * 1300000)
        bindir, log = self.wrappers("find", "stat")
        script = self.export("script", "bigfiles")
        fast = self.run_script(script, bindir)
        self.assertEqual(fast.returncode, 0, fast.stderr)
        self.assertIn(str(first), fast.stdout)
        self.assertIn(str(second), fast.stdout)
        self.assertIn("STAT=2|2500000", fast.stdout)
        lines = log.read_text().splitlines()
        self.assertFalse(any(l.startswith("stat ") for l in lines), lines)
        finds = [l for l in lines if l.startswith("find ")]
        self.assertEqual(len(finds), 2, finds)
        fallback = self.run_script("ADGOD_PF=0; " + script, bindir)
        self.assertEqual(fallback.returncode, 0, fallback.stderr)
        self.assertEqual(fast.stdout, fallback.stdout)

    def test_bigfiles_fallback_batches_stat_across_files(self):
        self.write_cfg("scan.md", "大文件阈值MB=1\n")
        for name in ("a.bin", "b.bin", "c.bin"):
            (self.sd / name).write_bytes(b"x" * 1100000)
        bindir, log = self.wrappers("stat", "find")
        result = self.run_script("ADGOD_PF=0; " + self.export("script", "bigfiles"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=3|3300000", result.stdout)
        for name in ("a.bin", "b.bin", "c.bin"):
            self.assertIn(str(self.sd / name), result.stdout)
        stat_calls = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        self.assertEqual(len(stat_calls), 1, stat_calls)

    def test_bigfiles_fallback_stat_misaligned_falls_back_per_file(self):
        import shlex
        import shutil
        self.write_cfg("scan.md", "大文件阈值MB=1\n")
        for name in ("a.bin", "b.bin", "c.bin"):
            (self.sd / name).write_bytes(b"x" * 1100000)
        real_stat = shutil.which("stat")
        bindir, log = self.wrappers("stat")
        wrapper = bindir / "stat"
        wrapper.write_text("#!/bin/sh\n"
                           f"printf 'stat %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                           "for a in \"$@\"; do [ \"$a\" = \"--\" ] && exit 1; done\n"
                           f"exec {shlex.quote(real_stat)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script("ADGOD_PF=0; " + self.export("script", "bigfiles"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=3|3300000", result.stdout)
        for name in ("a.bin", "b.bin", "c.bin"):
            self.assertIn(str(self.sd / name), result.stdout)
        stat_calls = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        self.assertGreaterEqual(len(stat_calls), 4, stat_calls)

    # ------------------------------------------------ round 87 batched stat for cleanup lists

    def test_rm_list_estimate_batches_stat_per_chunk(self):
        thumb = self.sd / ".thumbnails"
        thumb.mkdir()
        total = 0
        for i in range(130):
            size = i + 1
            (thumb / f"f{i}.tmp").write_bytes(b"x" * size)
            total += size
        bindir, log = self.wrappers("stat")
        result = self.run_script(self.export("estimate", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=130|{total}", result.stdout)
        stats = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        self.assertEqual(len(stats), 1, stats[:5])

    def test_rm_list_delete_batches_stat_and_matches_estimate(self):
        self.write_cfg("config.md", "回收站=0\n")
        thumb = self.sd / ".thumbnails"
        thumb.mkdir()
        total = 0
        for i in range(130):
            size = i + 1
            (thumb / f"f{i}.tmp").write_bytes(b"x" * size)
            total += size
        estimate = self.run_script(self.export("estimate", "trash1"))
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        self.assertIn(f"STAT=130|{total}", estimate.stdout)
        bindir, log = self.wrappers("stat")
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=130|{total}", result.stdout)
        self.assertEqual(list(thumb.iterdir()), [])
        stats = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        self.assertEqual(len(stats), 1, stats[:5])

    def test_rm_list_batch_stat_failure_falls_back_to_per_file(self):
        import shlex
        import shutil
        thumb = self.sd / ".thumbnails"
        thumb.mkdir()
        total = 0
        for i in range(3):
            size = i + 1
            (thumb / f"f{i}.tmp").write_bytes(b"x" * size)
            total += size
        real_stat = shutil.which("stat")
        bindir, log = self.wrappers("stat")
        wrapper = bindir / "stat"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'stat %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "for a do [ \"$a\" != \"--\" ] || exit 1; done\n"
            f"exec {shlex.quote(real_stat)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        result = self.run_script(self.export("estimate", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=3|{total}", result.stdout)
        stats = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        self.assertEqual(len(stats), 4, stats)
        self.assertIn(" -- ", stats[0])

    # ------------------------------------------------ round 88 trash candidate dedupe

    def test_trash1_deduplicates_cache_overlap_estimate_and_delete(self):
        self.write_cfg("blacklist.md",
                       "/storage/emulated/0/Android/data/com.tencent.mm/cache\n"
                       "/storage/emulated/0/Android/data/com.foo/files/cache/sub\n")
        mm = self.sd / "Android" / "data" / "com.tencent.mm" / "cache"
        (mm / "sub").mkdir(parents=True)
        (mm / "f1").write_bytes(b"1" * 5)
        (mm / "sub" / ".nomedia").write_bytes(b"")
        (mm / "sub" / "f2").write_bytes(b"2" * 7)
        other = self.sd / "Android" / "data" / "com.other" / "cache"
        other.mkdir(parents=True)
        (other / "f3").write_bytes(b"3" * 9)
        foo = self.sd / "Android" / "data" / "com.foo" / "files" / "cache" / "sub"
        foo.mkdir(parents=True)
        (foo / ".nomedia").write_bytes(b"")
        (foo / "f4").write_bytes(b"4" * 11)
        script = self.export("script", "trash1")
        self.assertIn("sort -z -u", script)
        estimate = self.run_script(self.export("estimate", "trash1"))
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        self.assertIn("STAT=4|32", estimate.stdout)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|32", result.stdout)
        self.assertFalse((mm / "f1").exists())
        self.assertFalse((mm / "sub" / "f2").exists())
        self.assertFalse((other / "f3").exists())
        self.assertFalse((foo / "f4").exists())
        self.assertTrue((mm / "sub" / ".nomedia").exists())
        self.assertTrue((foo / ".nomedia").exists())

    def test_trash1_deduplicates_nested_blacklist_roots(self):
        self.write_cfg("blacklist.md",
                       "/storage/emulated/0/custom\n"
                       "/storage/emulated/0/custom/sub\n")
        custom = self.sd / "custom"
        (custom / "sub").mkdir(parents=True)
        (custom / ".nomedia").write_bytes(b"")
        (custom / "a").write_bytes(b"a" * 3)
        (custom / "sub" / ".nomedia").write_bytes(b"")
        (custom / "sub" / "b").write_bytes(b"b" * 4)
        script = self.export("script", "trash1")
        self.assertIn("sort -z -u", script)
        estimate = self.run_script(self.export("estimate", "trash1"))
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        self.assertIn("STAT=2|7", estimate.stdout)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|7", result.stdout)
        self.assertFalse((custom / "a").exists())
        self.assertFalse((custom / "sub" / "b").exists())
        self.assertTrue((custom / ".nomedia").exists())
        self.assertTrue((custom / "sub" / ".nomedia").exists())

    def test_trash1_no_overlap_skips_sort_pass(self):
        script = self.export("script", "trash1")
        self.assertNotIn("sort -z -u", script)

    def test_trash1_dedupes_nested_empty_dir_estimate_and_delete(self):
        self.write_cfg("blacklist.md",
                       "/storage/emulated/0/custom\n"
                       "/storage/emulated/0/custom/sub\n")
        empty = self.sd / "custom" / "sub" / "empty"
        empty.mkdir(parents=True)
        script = self.export("script", "trash1")
        self.assertEqual(script.count("LC_ALL=C sort -z -u"), 2, script.count("LC_ALL=C sort -z -u"))
        estimate = self.run_script(self.export("estimate", "trash1"))
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        self.assertIn("STAT=1|0", estimate.stdout)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertFalse(empty.exists())
        self.assertTrue((self.sd / "custom" / "sub").exists())

    def test_trash1_empty_chain_climbs_within_root_but_not_past_root(self):
        self.write_cfg("blacklist.md", "/storage/emulated/0/custom\n")
        (self.sd / "custom" / "a" / "b" / "c").mkdir(parents=True)
        estimate = self.run_script(self.export("estimate", "trash1"))
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        self.assertIn("STAT=1|0", estimate.stdout)
        result = self.run_script(self.export("script", "trash1"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=3|0", result.stdout)
        self.assertFalse((self.sd / "custom" / "a").exists())
        self.assertTrue((self.sd / "custom").exists())

    def test_trash1_empty_climb_respects_whitelist_and_nested_roots(self):
        self.write_cfg("blacklist.md",
                       "/storage/emulated/0/custom\n"
                       "/storage/emulated/0/custom/sub\n")
        self.write_cfg("whitelist.md", "/storage/emulated/0/custom/keep\n")
        (self.sd / "custom" / "a" / "b" / "c").mkdir(parents=True)
        (self.sd / "custom" / "sub" / "leaf").mkdir(parents=True)
        (self.sd / "custom" / "keep" / "inner").mkdir(parents=True)
        estimate = self.run_script(self.export("estimate", "trash1"))
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        self.assertIn("STAT=2|0", estimate.stdout)
        result = self.run_script(self.export("script", "trash1"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|0", result.stdout)
        self.assertFalse((self.sd / "custom" / "a").exists())
        self.assertFalse((self.sd / "custom" / "sub" / "leaf").exists())
        self.assertTrue((self.sd / "custom" / "keep" / "inner").exists())
        self.assertTrue((self.sd / "custom" / "sub").exists())
        self.assertTrue((self.sd / "custom" / "keep").exists())

    def test_trash1_cache_root_still_cleans_empty_subdirs(self):
        self.write_cfg("blacklist.md", "/storage/emulated/0/Android/data/com.foo/cache\n")
        cache = self.sd / "Android" / "data" / "com.foo" / "cache"
        (cache / "empty").mkdir(parents=True)
        estimate = self.run_script(self.export("estimate", "trash1"))
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        self.assertIn("STAT=1|0", estimate.stdout)
        result = self.run_script(self.export("script", "trash1"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertFalse((cache / "empty").exists())
        self.assertTrue(cache.exists())

    # ------------------------------------------------ round 89 report scan accuracy

    def test_oldfile_report_uses_inline_sizes_and_fallback(self):
        self.write_cfg("scan.md", "旧文件天数=90\n截图天数=180\n")
        download = self.sd / "Download"
        download.mkdir()
        big = download / "old.bin"
        with big.open("wb") as f:
            f.truncate(11 * 1024 * 1024)
        self.age_file(big, 120)
        small = download / "new.bin"
        small.write_bytes(b"n" * 1024 * 1024)
        self.age_file(small, 120)
        shot1 = self.sd / "DCIM" / "Screenshots" / "s.png"
        shot2 = self.sd / "Pictures" / "Screenshots" / "p.png"
        shot1.parent.mkdir(parents=True)
        shot2.parent.mkdir(parents=True)
        shot1.write_bytes(b"s" * 20)
        shot2.write_bytes(b"p" * 30)
        self.age_file(shot1, 200)
        self.age_file(shot2, 200)
        bindir, log = self.wrappers("find", "stat")
        script = self.export("script", "oldfile")
        fast = self.run_script(script, bindir)
        self.assertEqual(fast.returncode, 0, fast.stderr)
        total = 11 * 1024 * 1024 + 20 + 30
        self.assertIn(f"STAT=3|{total}", fast.stdout)
        self.assertIn(str(big), fast.stdout)
        self.assertIn(str(shot1), fast.stdout)
        self.assertNotIn(str(small), fast.stdout)
        lines = log.read_text().splitlines()
        self.assertFalse(any(l.startswith("stat ") for l in lines), lines)
        finds = [l for l in lines if l.startswith("find ")]
        # 第 328 轮：缓存探测 + 合并 Download/截图根一次 find = 2。
        self.assertEqual(len(finds), 2, finds)
        merged = [l for l in finds if str(download) in l]
        self.assertEqual(len(merged), 1, finds)
        self.assertIn(str(shot1.parent), merged[0])
        self.assertIn(str(shot2.parent), merged[0])
        fallback = self.run_script("ADGOD_PF=0; " + script, bindir)
        self.assertEqual(fallback.returncode, 0, fallback.stderr)
        self.assertEqual(fast.stdout, fallback.stdout)

    def test_round306_oldfile_report_sums_inside_awk(self):
        # 第 306 轮：oldfile 报告的个数/字节在单次 awk 内累计并直接输出，不再每文件写 $R 再 Shell 求和；
        # adgod_sumv 定义随引用裁剪一起消失，报告文案与 STAT 口径不变（含 0 项）。
        self.write_cfg("scan.md", "旧文件天数=90\n截图天数=180\n")
        script = self.export("script", "oldfile")
        self.assertNotIn("adgod_sumv", script)
        self.assertNotIn(">> out", script)
        self.assertIn("n++; b+=$1", script)
        bindir, log = self.wrappers("awk")
        empty = self.run_script(script, bindir)
        self.assertEqual(empty.returncode, 0, empty.stderr)
        self.assertIn("旧文件 0 个，共 0 字节（只报告，点「处理」可勾选删除）", empty.stdout)
        self.assertIn("STAT=0|0", empty.stdout)
        download = self.sd / "Download"
        download.mkdir(exist_ok=True)
        big = download / "old306.bin"
        with big.open("wb") as f:
            f.truncate(11 * 1024 * 1024)
        self.age_file(big, 120)
        shot = self.sd / "DCIM" / "Screenshots" / "s306.png"
        shot.parent.mkdir(parents=True, exist_ok=True)
        shot.write_bytes(b"s" * 17)
        self.age_file(shot, 200)
        log.unlink(missing_ok=True)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        total = 11 * 1024 * 1024 + 17
        self.assertIn(f"旧文件 2 个，共 {total} 字节（只报告，点「处理」可勾选删除）", result.stdout)
        self.assertIn(f"STAT=2|{total}", result.stdout)
        self.assertIn(f"{11 * 1024 * 1024} 字节  {big}", result.stdout)
        calls = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls if l.startswith("awk ")]), 1, calls)

    def test_brokenlink_report_sums_across_forced_batches(self):
        import shlex
        import shutil
        links = self.sd / "links"
        links.mkdir()
        for i in range(7):
            (links / f"link{i}").symlink_to(self.sd / f"missing{i}")
        real_xargs = shutil.which("xargs")
        bindir, log = self.wrappers("xargs")
        wrapper = bindir / "xargs"
        wrapper.write_text("#!/bin/sh\n"
                           f"printf 'xargs %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                           f"exec {shlex.quote(real_xargs)} -n 3 \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.export("script", "brokenlink"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=7|0", result.stdout)
        self.assertIn("共 7 个失效链接", result.stdout)
        shown = [l for l in result.stdout.splitlines() if l.startswith("失效链接: ")]
        self.assertEqual(len(shown), 7, shown)

    def test_brokenlink_batches_sum_without_cat_awk_or_display_subshell(self):
        import shlex
        import shutil
        links = self.sd / "links"
        links.mkdir()
        for i in range(7):
            (links / f"link{i}").symlink_to(self.sd / f"missing{i}")
        real_xargs = shutil.which("xargs")
        bindir, log = self.wrappers("xargs", "cat", "awk")
        wrapper = bindir / "xargs"
        wrapper.write_text("#!/bin/sh\n"
                           f"printf 'xargs %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                           f"exec {shlex.quote(real_xargs)} -n 3 \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.export("script", "brokenlink"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=7|0", result.stdout)
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse([l for l in calls if l.startswith("cat ")], calls)
        self.assertFalse([l for l in calls if l.startswith("awk ")], calls)
        script = self.export("script", "brokenlink")
        self.assertNotIn("adgod_disp \"$f\"", script)
        self.assertNotIn("$(adgod_disp", script)

    def test_brokenlink_report_caps_display_and_sanitizes_newlines(self):
        for i in range(59):
            (self.sd / f"broken{i}").symlink_to(self.sd / f"target{i}")
        evil = self.sd / "evil\nSTAT=99|99"
        evil.symlink_to(self.sd / "target_evil")
        result = self.run_script(self.export("script", "brokenlink"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("\nSTAT=99|99", result.stdout)
        self.assertIn("\nSTAT=60|0", result.stdout)
        self.assertEqual(result.stdout.count("STAT="), 1, result.stdout[-300:])
        shown = [l for l in result.stdout.splitlines() if l.startswith("失效链接: ")]
        self.assertEqual(len(shown), 50, len(shown))

    # ------------------------------------------------ round 90 corpse scan shell lookups

    def _corpse_fixture(self):
        import shlex
        data = self.sd / "Android" / "data"
        for name in ("com.keep.app", "com.other", "com.stale.one", "com.stale.two",
                     "com..bad", "nodot", ".leading", "trailing.", "a.b", "android",
                     "com.android.settings", "com.google.android.gms"):
            d = data / name
            d.mkdir(parents=True)
            (d / "payload").write_bytes(b"x" * 8)
        bindir, log = self.wrappers("grep")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\n"
                      "printf 'package:com.keep.app\\npackage:com.other\\npackage:com.other\\n'\n")
        pm.chmod(0o755)
        return bindir, log

    def test_corpse_report_uses_shell_package_lookup_without_per_dir_grep(self):
        bindir, log = self._corpse_fixture()
        script = self.export("script", "corpse")
        self.assertNotIn("grep -Fxq", script)
        self.assertNotIn("grep -Eq", script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("疑似残留 3 处", result.stdout)
        self.assertIn("已匹配安装包 2 处；跳过系统目录 2 处、非标准包名目录 4 处。", result.stdout)
        self.assertIn("com.stale.one", result.stdout)
        self.assertIn("a.b", result.stdout)
        self.assertNotIn("com.keep.app", result.stdout)
        self.assertNotIn("com..bad", result.stdout)
        calls = log.read_text().splitlines() if log.exists() else []
        greps = [l for l in calls if l.startswith("grep ")]
        self.assertEqual(len(greps), 0, greps)

    def test_batch_line_counts_use_shell_read_not_awk(self):
        bindir, log = self._corpse_fixture()
        self.wrappers("awk")
        result = self.run_script(self.export("script", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("疑似残留 3 处", result.stdout)
        result = self.run_script(self.export("scanlist", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        internal = self.data / "data"
        cache_dir = internal / "com.cache.app" / "cache"
        cache_dir.mkdir(parents=True)
        (cache_dir / "blob").write_bytes(b"c" * (1100 * 1024))
        result = self.run_script(self.export("scanlist", "cachetop"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(cache_dir)})
        awks = [l for l in log.read_text().splitlines() if l.startswith("awk ")]
        self.assertEqual(len(awks), 1, awks)
        self.assertIn("ADGOD_ITEM_B64", awks[0])
        self.assertFalse([l for l in awks if "END{print NR}" in l], awks)
        self.assertNotIn("END{print NR}", self.export("scanlist", "cachetop"))
        self.assertNotIn("END{print NR}", self.export("scanlist", "corpse"))
        self.assertNotIn("END{print NR}", self.export("script", "corpse"))

    def test_corpse_selection_uses_shell_lookup_and_rejects_bad_names(self):
        bindir, log = self._corpse_fixture()
        script = self.export("scanlist", "corpse")
        self.assertNotIn("grep -Fxq", script)
        self.assertNotIn("grep -Eq", script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        expected = {str(self.sd / "Android" / "data" / n)
                    for n in ("com.stale.one", "com.stale.two", "a.b")}
        self.assertEqual(self.parse_scan_items(result.stdout), expected)
        calls = log.read_text().splitlines() if log.exists() else []
        greps = [l for l in calls if l.startswith("grep ")]
        self.assertEqual(len(greps), 0, greps)

    # ------------------------------------------------ round 102 corpse report batched stat

    def test_corpse_report_batches_stat_for_leftover_dirs(self):
        bindir, log = self._corpse_fixture()
        self.wrappers("stat")
        result = self.run_script(self.export("script", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("疑似残留 3 处", result.stdout)
        self.assertEqual(result.stdout.count("最后修改"), 3, result.stdout)
        self.assertNotIn("最后修改 未知", result.stdout)
        stat_calls = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        self.assertEqual(len(stat_calls), 1, stat_calls)

    def test_corpse_report_stat_misalignment_falls_back_per_dir(self):
        import shlex
        import shutil
        bindir, log = self._corpse_fixture()
        self.wrappers("stat")
        real_stat = shutil.which("stat")
        wrapper = bindir / "stat"
        wrapper.write_text("#!/bin/sh\n"
                           f"printf '%s\\n' \"stat $*\" >> '{log}'\n"
                           "if [ $# -gt 3 ]; then exit 1; fi\n"
                           f"exec {shlex.quote(real_stat)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.export("script", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("疑似残留 3 处", result.stdout)
        self.assertEqual(result.stdout.count("最后修改"), 3, result.stdout)
        self.assertNotIn("最后修改 未知", result.stdout)
        stat_calls = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        self.assertGreaterEqual(len(stat_calls), 4, stat_calls)

    # ------------------------------------------------ round 100 corpse selection batched du

    def test_corpse_selection_batches_du_across_leftover_dirs(self):
        bindir, log = self._corpse_fixture()
        self.wrappers("du")
        result = self.run_script(self.export("scanlist", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        expected = {str(self.sd / "Android" / "data" / n)
                    for n in ("com.stale.one", "com.stale.two", "a.b")}
        self.assertEqual(self.parse_scan_items(result.stdout), expected)
        du_calls = [l for l in log.read_text().splitlines() if l.startswith("du ")]
        self.assertEqual(len(du_calls), 1, du_calls)

    def test_corpse_selection_du_failure_falls_back_per_dir(self):
        import shlex
        import shutil
        bindir, log = self._corpse_fixture()
        self.wrappers("du")
        real_du = shutil.which("du")
        wrapper = bindir / "du"
        wrapper.write_text("#!/bin/sh\n"
                           f"printf '%s\\n' \"du $*\" >> '{log}'\n"
                           "if [ $# -gt 2 ]; then exit 1; fi\n"
                           f"exec {shlex.quote(real_du)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.export("scanlist", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = {str(self.sd / "Android" / "data" / n)
                    for n in ("com.stale.one", "com.stale.two", "a.b")}
        self.assertEqual(self.parse_scan_items(result.stdout), expected)
        sizes = [l.split("\t")[1] for l in result.stdout.splitlines()
                 if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(sizes), 3, sizes)
        self.assertTrue(all(int(s) > 0 for s in sizes), sizes)
        du_calls = [l for l in log.read_text().splitlines() if l.startswith("du ")]
        self.assertGreaterEqual(len(du_calls), 4, du_calls)

    # ------------------------------------------------ round 91 drop cut from du sizes

    def test_cachetop_selection_and_delete_parse_du_without_cut(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        self.assertNotIn("| cut -f1", source)
        internal = self.data / "data" / "com.big.app" / "cache"
        internal.mkdir(parents=True)
        (internal / "blob").write_bytes(b"B" * (1100 * 1024))
        bindir, log = self.wrappers("cut")
        script = self.export("scanlist", "cachetop")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(internal)})
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse(any(l.startswith("cut ") for l in calls), calls)
        self.write_cfg("config.md", "回收站=0\n")
        device = "/data/data/com.big.app/cache"
        delete_script = self.export("delete", "cachetop", device)
        delete_script = delete_script.replace(
            base64.b64encode(device.encode()).decode(),
            base64.b64encode(str(internal).encode()).decode())
        delete = self.run_script(delete_script, bindir)
        self.assertEqual(delete.returncode, 0, delete.stderr)
        self.assertRegex(delete.stdout, r"STAT=1\|[1-9][0-9]*")
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse(any(l.startswith("cut ") for l in calls), calls)
        self.assertFalse(internal.exists())

    # ------------------------------------------------ round 92 base64 -w 0 fast path

    def test_selection_base64_nowrap_skips_tr_and_handles_long_names(self):
        download = self.sd / "Download"
        download.mkdir()
        p = download / (("长" * 80) + "\t换行\n.apk")
        p.write_bytes(b"apk" * 9)
        bindir, log = self.wrappers("find", "base64", "tr")
        script = self.export("scanlist", "apkclean")
        self.assertIn("base64 -w 0", script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(p)})
        calls = log.read_text().splitlines()
        self.assertFalse(any(l.startswith("tr ") for l in calls), calls)
        self.assertTrue(any(l.startswith("base64 -w 0") for l in calls), calls)

    def test_selection_base64_wrap_fallback_still_works(self):
        import shlex
        import shutil
        download = self.sd / "Download"
        download.mkdir()
        p = download / (("长" * 80) + ".apk")
        p.write_bytes(b"apk")
        real_base64 = shutil.which("base64")
        bindir, log = self.wrappers("tr")
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "for a do [ \"$a\" != \"-w\" ] || exit 1; done\n"
            f"exec {shlex.quote(real_base64)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.export("scanlist", "apkclean"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(p)})
        calls = log.read_text().splitlines()
        self.assertFalse(any(l.startswith("tr ") for l in calls), calls)
        self.assertEqual(calls.count("base64 -w 0"), 1, calls)  # probe rejects -w
        self.assertIn("base64 ", calls, calls)  # file-backed wrap fallback
        self.assertEqual(len([l for l in calls if l.startswith("base64 ")]), 2, calls)

    def test_selection_base64_file_backed_uses_private_tmp_and_cleans_up(self):
        download = self.sd / "Download"
        download.mkdir()
        p = download / (("长" * 40) + "\t换行\n.apk")
        p.write_bytes(b"apk" * 4)
        script = self.export("scanlist", "apkclean")
        self.assertIn('ADGOD_SEL_TMP="$T"; export ADGOD_SEL_TMP;', script)
        self.assertIn("adgod_encoded=$(printf", script)
        self.assertIn("| base64 -w 0 2>/dev/null) || return 1;", script)
        self.assertNotIn("adgod_sbin", script)
        self.assertNotIn("adgod_sbout", script)
        self.assertIn("adgod_b64_dec", script)
        self.assertNotIn('base64 -d < "$adgod_sdin"', script)
        self.assertIn("adgod_b64_enc_fill", script)
        self.assertNotIn("$(adgod_b64_enc", script)
        self.assertIn('ADGOD_SEL_WORK=$k; export ADGOD_SEL_WORK;',
                      self.export("scanlist", "dupscan"))
        bindir, log = self.wrappers("base64", "tr")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(p)})
        calls = log.read_text().splitlines()
        self.assertFalse(any(l.startswith("tr ") for l in calls), calls)
        self.assertEqual(calls.count("base64 -w 0"), 2, calls)  # probe + one encode
        self.assertEqual([p.name for p in self.restricted.glob(".adgod-selection.*")], [])

    def test_trash_mode_base64_nowrap_keeps_long_path_index(self):
        self.write_cfg("config.md", "回收站=1\n")
        thumb = self.sd / ".thumbnails"
        thumb.mkdir()
        long_name = "p" * 120
        src = thumb / long_name
        src.write_bytes(b"12345")
        bindir, log = self.wrappers("tr")
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertFalse(src.exists())
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 1, records)
        fields = records[0].split("\t")
        self.assertEqual(base64.b64decode(fields[2]).decode(), str(src))
        self.assertEqual(base64.b64decode(fields[1]).decode().rsplit("/", 1)[0], str(self.sd / ".adgod-trash"))
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse(any(l.startswith("tr ") for l in calls), calls)

    def test_storage_scan_base64_nowrap_skips_tr_and_handles_long_paths(self):
        long_dir = self.sd / ("d" * 100)
        long_dir.mkdir()
        (long_dir / "f.bin").write_bytes(b"x" * 10)
        bindir, log = self.wrappers("base64", "tr")
        result = self.run_script(self.export("script", "storage"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(long_dir), result.stdout)
        self.assertIn("STAT=0|0", result.stdout)
        calls = log.read_text().splitlines()
        self.assertFalse(any(l.startswith("tr ") for l in calls), calls)
        self.assertTrue(any(l.startswith("base64 -w 0") for l in calls), calls)

    def test_storage_scan_single_awk_per_ranked_item(self):
        dirs = []
        for name, size in (("Alpha", 10), ("Beta", 30), ("Gamma", 20)):
            d = self.sd / name
            d.mkdir()
            (d / "f.bin").write_bytes(b"x" * size)
            dirs.append(d)
        bindir, log = self.wrappers("awk")
        result = self.run_script(self.export("script", "storage"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        ranked = [l for l in result.stdout.splitlines() if " MB " in l]
        self.assertEqual(len(ranked), 3, result.stdout)
        for d in dirs:
            self.assertTrue(any(str(d) in l for l in ranked), (str(d), ranked))
        self.assertRegex(ranked[0], r"^[0-9]+\.[0-9] MB ")
        awk_calls = [l for l in log.read_text().splitlines() if l.startswith("awk ")]
        # 第 301 轮：条形/转义/标签输出合并为一次 awk，不再每条一个；
        # 第 317 轮 TOP30 选择也为一次 awk（无 -v dir），排名展示仍只一次。
        self.assertEqual(len([l for l in awk_calls if "-v dir=" in l]), 1, awk_calls)
        self.assertEqual(len(awk_calls), 2, awk_calls)

    def test_storage_scan_escapes_special_paths_in_single_awk(self):
        normal = self.sd / "Normal"
        normal.mkdir()
        (normal / "f.bin").write_bytes(b"x" * 10)
        weird = self.sd / "A\nB\tC"
        weird.mkdir()
        (weird / "f.bin").write_bytes(b"y" * 20)
        bindir, log = self.wrappers("awk")
        result = self.run_script(self.export("script", "storage"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        ranked = [l for l in result.stdout.splitlines() if " MB " in l]
        self.assertEqual(len(ranked), 2, result.stdout)
        self.assertTrue(any("A\\nB\\tC" in l for l in ranked), ranked)
        awk_calls = [l for l in log.read_text().splitlines() if l.startswith("awk ")]
        self.assertEqual(len([l for l in awk_calls if "-v dir=" in l]), 1, awk_calls)
        self.assertEqual(len(awk_calls), 2, awk_calls)

    def test_storage_scan_base64_wrap_fallback_still_works(self):
        import shlex
        import shutil
        long_dir = self.sd / ("d" * 100)
        long_dir.mkdir()
        (long_dir / "f.bin").write_bytes(b"x")
        real_base64 = shutil.which("base64")
        bindir, log = self.wrappers("base64", "tr")
        wrapper = bindir / "base64"
        wrapper.write_text("#!/bin/sh\nfor a do [ \"$a\" != \"-w\" ] || exit 1; done\n"
                           f"exec {shlex.quote(real_base64)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.export("script", "storage"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(long_dir), result.stdout)
        calls = log.read_text().splitlines()
        self.assertTrue(any(l.startswith("tr ") for l in calls), calls)

    def test_storage_scan_failure_paths_escape_without_command_substitution(self):
        import shlex
        import shutil
        ok_dir = self.sd / "Ok"
        ok_dir.mkdir()
        (ok_dir / "f.bin").write_bytes(b"x" * 10)
        bad = self.sd / "Fail\nName\tX"
        bad.mkdir()
        real_du = shutil.which("du")
        bindir, log = self.wrappers("du", "awk")
        wrapper = bindir / "du"
        wrapper.write_text("#!/bin/sh\n"
                           f"printf 'du %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                           "for a in \"$@\"; do case \"$a\" in *Fail*) exit 1;; esac; done\n"
                           f"exec {shlex.quote(real_du)} \"$@\"\n")
        wrapper.chmod(0o755)
        script = self.export("script", "storage")
        self.assertNotIn("adgod_storage_show", script)
        self.assertIn('printf \'%s\' "$d" > "$T/failp.$adgod_failed"', script)
        self.assertIn('f=dir "/failp." FNR', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("部分结果", result.stdout)
        self.assertIn("未完成路径及原因", result.stdout)
        self.assertIn("Fail\\nName\\tX", result.stdout)
        self.assertIn("不可读或测量失败（du退出码 1）", result.stdout)

    def test_storage_scan_encodes_paths_from_file_without_subshell(self):
        first = self.sd / "One"
        first.mkdir()
        (first / "f.bin").write_bytes(b"x" * 10)
        weird = self.sd / "A\nB\tC"
        weird.mkdir()
        (weird / "f.bin").write_bytes(b"y" * 20)
        bindir, log = self.wrappers("base64", "tr")
        script = self.export("script", "storage")
        self.assertNotIn("adgod_storage_b64", script)
        self.assertIn('adgod_storage_enc "$T/dpath" "$T/enc"', script)
        self.assertNotIn("| base64 -d", script)
        self.assertNotIn("| awk -v size", script)
        self.assertIn('adgod_b64_dec "$adgod_encoded" "$T/p.$adgod_i" 1', script)
        self.assertNotIn('base64 -d < "$T/b64"', script)
        self.assertNotIn('> "$T/fmt"', script)
        self.assertIn('-v dir="$T"', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        ranked = [l for l in result.stdout.splitlines() if " MB " in l]
        self.assertEqual(len(ranked), 2, result.stdout)
        self.assertTrue(any("A\\nB\\tC" in l for l in ranked), ranked)
        calls = log.read_text().splitlines()
        # 第 304 轮：探测一次 `base64 -w 0`，所有已测量项合并为一次 `base64 -w 4` 整批编码。
        enc = [l for l in calls if l == "base64 -w 0"]
        self.assertEqual(len(enc), 1, calls)
        batch = [l for l in calls if l == "base64 -w 4"]
        self.assertEqual(len(batch), 1, calls)
        dec = [l for l in calls if l == "base64 -d"]
        self.assertEqual(len(dec), 0, calls)  # round 172: pure-shell path decode, zero forks
        self.assertFalse([l for l in calls if l.startswith("tr ")], calls)

    def test_round304_storage_paths_encoded_in_single_batch_base64(self):
        # 第 304 轮：storageScan 的路径 Base64 由每条一次 base64 改为整批一次 `base64 -w 4`
        #（路径按 3 字节补位写 $T/enc.in，纯 Shell 按组数还原 + 共用规范补位），
        # 编码调用数与项目数无关；空行/制表符/长路径仍能无损还原到 TOP30。
        dirs = []
        for name, size in (("Alpha", 10), ("Beta", 30), ("Gamma", 20), ("Del\nTa\tb", 40)):
            d = self.sd / name
            d.mkdir()
            (d / "f.bin").write_bytes(b"x" * size)
            dirs.append(d)
        long_dir = self.sd / ("L" * 130)
        long_dir.mkdir()
        (long_dir / "f.bin").write_bytes(b"y" * 15)
        dirs.append(long_dir)
        bindir, log = self.wrappers("base64", "tr")
        script = self.export("script", "storage")
        self.assertIn("adgod_enc_batch=1", script)
        self.assertIn('base64 -w 4 < "$T/enc.in" > "$T/enc.raw"', script)
        # NUL 补位写入 + 末组按余数改回规范 `==` / `=`（等价逐条编码结果）。
        self.assertIn("adgod_tnul='\\000\\000'", script)
        self.assertIn('case "$adgod_rrem" in 1) adgod_rb="${adgod_rb%??}==";; 2) adgod_rb="${adgod_rb%?}=";; esac', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        ranked = [l for l in result.stdout.splitlines() if " MB " in l]
        self.assertEqual(len(ranked), 5, result.stdout)
        self.assertTrue(any("Del\\nTa\\tb" in l for l in ranked), ranked)
        self.assertTrue(any("L" * 130 in l for l in ranked), ranked)
        with_names = "\n".join(ranked)
        for d in dirs:
            shown = str(d).replace("\n", "\\n").replace("\t", "\\t")
            self.assertIn(shown, with_names)
        calls = log.read_text().splitlines()
        batch = [l for l in calls if l == "base64 -w 4"]
        self.assertEqual(len(batch), 1, calls)  # 五项仍是单次整批编码
        probe = [l for l in calls if l == "base64 -w 0"]
        self.assertEqual(len(probe), 1, calls)
        self.assertFalse([l for l in calls if l.startswith("tr ")], calls)

    def test_round309_trash_move_batch_covers_all_pad_remainders(self):
        # 第 309 轮：回收站批量移动的 NUL 补位/还原对源路径长度 mod 3 = 0/1/2 全覆盖。
        import base64 as _b64
        self.write_cfg("config.md", "回收站=1\n")
        base = self.sd / ".thumbnails"
        base.mkdir(parents=True, exist_ok=True)
        sources = set()
        for rem in (0, 1, 2):
            stem = "t"
            while (len(str(base)) + 1 + len(stem) + 4) % 3 != rem:
                stem += "x"
            f = base / (stem + ".tmp")
            f.write_bytes(b"q" * (rem + 1))
            sources.add(str(f))
        script = self.export("script", "trash1")
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=", result.stdout)
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 3, records)
        origs = {_b64.b64decode(l.split("\t")[2]).decode() for l in records}
        self.assertEqual(origs, sources)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round309_dupscan_hash_batch_single_record_and_bad_output_fallback(self):
        # 第 309 轮：分片内仅 1 条合格记录时不启批（直接逐文件 sha256sum <）；
        # 整批输出行数对但哈希格式非法时也必须退回逐文件口径，结果与快路径一致。
        import os
        import shlex
        import shutil
        files = []
        for i in range(10):
            f = self.sd / f"r309_{i}.bin"
            f.write_bytes(b"round309-bytes" * 120000)
            files.append(str(f))
        script = self.export("scanlist", "dupscan")
        bindir, log = self.wrappers("sha256sum")
        fast = self.run_script(script, bindir)
        self.assertEqual(fast.returncode, 0, fast.stderr)
        self.assertIn("ADGOD_SCAN_DONE", fast.stdout)
        items = self.parse_scan_items(fast.stdout)
        self.assertEqual(len(items), 9, items)
        # 非法哈希格式（行数对齐但非十六进制）→ 必须回退逐文件并产出同样结果。
        log.unlink()
        real = shutil.which("sha256sum")
        bogus = "z" * 64
        wrapper = bindir / "sha256sum"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'sha256sum %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "for a do\n"
            "  if [ \"$a\" = \"--\" ]; then\n"
            "    for b do [ \"$b\" = \"--\" ] || printf '%s  %s\\n' '" + bogus + "' \"$b\"; done\n"
            "    exit 0\n"
            "  fi\n"
            "done\n"
            f"exec {shlex.quote(real)} \"$@\"\n")
        wrapper.chmod(0o755)
        fb = self.run_script(script, bindir)
        self.assertEqual(fb.returncode, 0, fb.stderr)
        self.assertEqual(self.parse_scan_items(fb.stdout), items)
        calls = [l for l in log.read_text().splitlines() if l.startswith("sha256sum")]
        self.assertGreaterEqual(len(calls), 13, calls)
        self.assertTrue(any(l.strip() == "sha256sum" for l in calls), calls)
        # 单记录分片：只留 2 份同内容文件 → 2 个候选分在两个分片（各 1 条）→ 逐文件 sha256sum（无 --）。
        for i in range(2, 10):
            os.unlink(self.sd / f"r309_{i}.bin")
        log.unlink()
        bindir2, log2 = self.wrappers("sha256sum")
        one = self.run_script(script, bindir2)
        self.assertEqual(one.returncode, 0, one.stderr)
        self.assertEqual(len(self.parse_scan_items(one.stdout)), 1, one.stdout)
        calls = [l for l in log2.read_text().splitlines() if l.startswith("sha256sum")]
        self.assertEqual(len(calls), 2, calls)
        self.assertFalse(any(" -- " in l for l in calls), calls)

    def test_round309_storage_batch_encode_all_remainders(self):
        # 第 309 轮：storageScan 批量 NUL 补位编码对路径长度 mod 3 = 0/1/2 全部无损还原。
        base = self.sd
        dirs = []
        for rem in (0, 1, 2):
            name = "d"
            while len(str(base / name)) % 3 != rem:
                name += "y"
            d = base / name
            d.mkdir()
            (d / "f.bin").write_bytes(b"x" * (10 + rem))
            dirs.append(d)
        bindir, log = self.wrappers("base64")
        result = self.run_script(self.export("script", "storage"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        ranked = [l for l in result.stdout.splitlines() if " MB " in l]
        self.assertEqual(len(ranked), 3, result.stdout)
        for d in dirs:
            self.assertTrue(any(str(d) in l for l in ranked), (str(d), ranked))
        calls = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls if l == "base64 -w 4"]), 1, calls)
        self.assertEqual(len([l for l in calls if l == "base64 -w 0"]), 1, calls)

    # ------------------------------------------------ round 96 cachetop batched du selection

    # ------------------------------------------------ round 132 package list shell parsing

    def test_corpse_package_list_parsing_uses_shell_without_sed_tr(self):
        bindir, log = self._corpse_fixture()
        self.wrappers("sed", "tr")
        result = self.run_script(self.export("script", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已匹配安装包 2 处", result.stdout)
        result = self.run_script(self.export("scanlist", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        expected = {str(self.sd / "Android" / "data" / n)
                    for n in ("com.stale.one", "com.stale.two", "a.b")}
        self.assertEqual(self.parse_scan_items(result.stdout), expected)
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse([l for l in calls if l.startswith(("sed ", "tr "))], calls)

    def test_app_package_list_parsing_uses_shell_without_sed_tr(self):
        good = self.user0 / "com.good.app"
        (good / "cache").mkdir(parents=True)
        (good / "cache" / "f1").write_bytes(b"1" * 5)
        bindir, log = self.wrappers("sed", "tr")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\n"
                      "printf 'package:com.good.app\\r\\npackage:com.other\\r\\n'\n")
        pm.chmod(0o755)
        result = self.run_script(self.export("script", "app"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|5", result.stdout)
        self.assertFalse((good / "cache" / "f1").exists())
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse([l for l in calls if l.startswith(("sed ", "tr "))], calls)

    def test_cachetop_selection_batches_du_across_dirs(self):
        internal = self.data / "data"
        big = []
        for i in range(3):
            d = internal / f"com.big{i}.app" / "cache"
            d.mkdir(parents=True)
            (d / "blob").write_bytes(b"B" * (1100 * 1024))
            big.append(str(d))
        small = internal / "com.small.app" / "cache"
        small.mkdir(parents=True)
        (small / "s").write_bytes(b"s" * 1024)
        ext = self.sd / "Android" / "data" / "com.bigext.app" / "cache"
        ext.mkdir(parents=True)
        (ext / "blob").write_bytes(b"E" * (1200 * 1024))
        big.append(str(ext))
        ext_small = self.sd / "Android" / "data" / "com.small.ext" / "code_cache"
        ext_small.mkdir(parents=True)
        (ext_small / "s").write_bytes(b"s")
        bindir, log = self.wrappers("du")
        result = self.run_script(self.export("scanlist", "cachetop"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        self.assertEqual(self.parse_scan_items(result.stdout), set(big))
        du_calls = [l for l in log.read_text().splitlines() if l.startswith("du ")]
        self.assertEqual(len(du_calls), 1, du_calls)

    def test_cachetop_selection_du_misaligned_output_falls_back_per_dir(self):
        internal = self.data / "data"
        normal = internal / "com.normal.app" / "cache"
        normal.mkdir(parents=True)
        (normal / "blob").write_bytes(b"N" * (1100 * 1024))
        weird = self.sd / "Android" / "data" / "com.bad\nname" / "cache"
        weird.mkdir(parents=True)
        (weird / "blob").write_bytes(b"W" * (1150 * 1024))
        bindir, log = self.wrappers("du")
        result = self.run_script(self.export("scanlist", "cachetop"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(normal), str(weird)})
        du_calls = [l for l in log.read_text().splitlines() if l.startswith("du ")]
        self.assertGreaterEqual(len(du_calls), 3, du_calls)

    # ------------------------------------------------ round 99 batched db optimize shell

    def test_db_script_batches_shell_and_optimizes_each_db(self):
        dbdir = self.user0 / "com.example.app" / "files" / "databases"
        dbdir.mkdir(parents=True)
        for i in range(18):
            (dbdir / f"db{i}.db").write_bytes(b"SQLite format 3\x00" + b"x" * 10)
        bindir, log = self.wrappers("sh", "stat", "tr", "wc")
        sqlite = bindir / "sqlite3"
        sqlite.write_text(
            "#!/bin/sh\n"
            f"printf 'sqlite3 %s\\n' \"$*\" >> '{log}'\n"
            "exit 0\n")
        sqlite.chmod(0o755)
        script = self.export("script", "sjk")
        self.assertIn("xargs -0 -n 256", script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("扫描 18 个库, 优化成功 18 个", result.stdout)
        self.assertIn("STAT=18|0", result.stdout)
        calls = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls if l.startswith("sqlite3 ")]), 18, calls)
        self.assertLessEqual(len([l for l in calls if l.startswith("sh ")]), 2, calls)
        self.assertFalse(any(l.startswith("tr -d") for l in calls), calls)
        self.assertFalse(any(l.startswith("wc -l") for l in calls), calls)

    # ------------------------------------------------ round 137 aggregate batch counts

    def test_batch_workers_aggregate_counts_and_skip_wc(self):
        thumb = self.sd / ".thumbnails"
        thumb.mkdir()
        for i in range(3):
            (thumb / f"f{i}.tmp").write_bytes(b"x" * (i + 1))
        src = self.sd / "Download" / "src"
        dst = self.sd / "Download" / "dst"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        (src / "a.txt").write_text("a")
        (src / "b.txt").write_text("b")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src|/storage/emulated/0/Download/dst\n")
        bindir, log = self.wrappers("wc")
        estimate = self.run_script(self.export("estimate", "trash1"), bindir)
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        self.assertIn("STAT=3|6", estimate.stdout)
        moved = self.run_script(self.export("script", "guilei"), bindir)
        self.assertEqual(moved.returncode, 0, moved.stderr)
        self.assertIn("STAT=2|0", moved.stdout)
        self.assertTrue((dst / "a.txt").exists())
        self.assertTrue((dst / "b.txt").exists())
        self.assertFalse((src / "a.txt").exists())
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse(any(l.startswith("wc -l") for l in calls), calls)

    def test_prelude_sum_and_count_helpers_avoid_command_substitution(self):
        trash = self.export("script", "trash1")
        self.assertIn('adgod_sumv "$R"; n=$ADGOD_SUM_N; b=$ADGOD_SUM_B', trash)
        self.assertNotIn("$(adgod_sum", trash)
        # 第 306 轮：oldfile 报告在 awk 内累计数量/字节，不再写 $R 后 Shell 求和（adgod_sumv 定义也随之裁剪）。
        old = self.export("script", "oldfile")
        self.assertIn('END{printf "旧文件 %s 个，共 %s 字节（只报告，点「处理」可勾选删除）\\nSTAT=%s|%s\\n", n, b, n, b}', old)
        self.assertNotIn("adgod_sumv", old)
        self.assertNotIn(">> out", old)
        self.assertNotIn("$(adgod_sum", old)
        sjk = self.export("script", "sjk")
        self.assertIn('| ADGOD_RM_TMP="$T" xargs -0 -n 256 sh -c ', sjk)
        self.assertIn("adgod_nt=$#", sjk)
        self.assertNotIn("cnt.$$", sjk)
        self.assertNotIn("$T/db", sjk)
        self.assertNotIn("adgod_countv", sjk)
        self.assertNotIn("$(adgod_count", sjk)

    def test_rmdir_and_mv_list_set_global_count_without_subshell(self):
        # 第 283 轮：未引用的定义会被裁剪，这里用会调用列表函数的任务/规则配置验证。
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src|/storage/emulated/0/Download/dst\n")
        self.write_cfg("mounter_mover.md",
                       "/storage/emulated/0/Download/jsrc|/storage/emulated/0/Download/jdst\n")
        for task in ("empty", "guilei"):
            script = self.export("script", task)
            self.assertIn("ADGOD_LIST_COUNT", script)
        for args in (("script", "empty"), ("script", "guilei"), ("estimate", "trash1")):
            script = self.export(*args)
            self.assertNotIn("$(adgod_rmdir_list", script)
            self.assertNotIn("$(adgod_mv_list", script)

    # ------------------------------------------------ round 101 wc trim and empty dir pass merge

    def test_empty_script_merges_dir_lists_and_trims_counts_without_tr(self):
        cache = self.sd / "Android" / "data" / "com.example.app" / "cache"
        (cache / "sub").mkdir(parents=True)
        common = self.sd / ".cache"
        (common / "empty_sub").mkdir(parents=True)
        bindir, log = self.wrappers("tr", "xargs", "wc")
        estimate = self.run_script(self.export("estimate", "empty"), bindir)
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        self.assertIn("STAT=2|0", estimate.stdout)
        result = self.run_script(self.export("script", "empty"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|0", result.stdout)
        self.assertFalse((cache / "sub").exists())
        self.assertFalse((common / "empty_sub").exists())
        calls = log.read_text().splitlines()
        self.assertFalse(any(l.startswith("tr ") for l in calls), calls)
        self.assertFalse(any(l.startswith("wc -l") for l in calls), calls)
        xargs_calls = [l for l in calls if l.startswith("xargs ")]
        # 第 425 轮：empty 文件阶段直通 stdin rm_list 后，预估/执行各多一次 rm_list 的
        # probe 与 worker 调用；保留 rmdir worker 与末级 xargs rmdir 各一次。
        self.assertEqual(len(xargs_calls), 7, calls)
        self.assertEqual(len([l for l in xargs_calls if l.startswith("xargs -r -0 -n 256 rmdir --")]), 1, calls)
        self.assertEqual(len([l for l in xargs_calls if l.startswith("xargs -P 1 true")]), 2, calls)

    # ------------------------------------------------ round 93 empty dir single find pass

    def test_emptydir_single_find_clears_chain_and_keeps_protected(self):
        download = self.sd / "Download"
        (download / "a" / "b" / "c" / "d" / "e").mkdir(parents=True)
        (download / "keep.txt").write_text("keep")
        (download / "s1").mkdir()
        (download / "s2").mkdir()
        protected = [
            self.sd / "Movies" / "empty",
            self.sd / "DCIM" / "Camera",
            self.sd / "Android" / "data" / "com.x" / "empty",
            self.sd / "Documents" / ".stfolder",
            self.sd / "TopEmpty",
        ]
        for p in protected:
            p.mkdir(parents=True)
        estimate = self.run_script(self.export("estimate", "emptydir"))
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        self.assertIn("STAT=3|0", estimate.stdout)
        bindir, log = self.wrappers("find")
        result = self.run_script(self.export("script", "emptydir"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=7|0", result.stdout)
        self.assertFalse((download / "a").exists())
        self.assertTrue((download / "keep.txt").exists())
        self.assertFalse((download / "s1").exists())
        self.assertFalse((download / "s2").exists())
        for p in protected:
            self.assertTrue(p.exists(), str(p))
        finds = [l for l in log.read_text().splitlines() if l.startswith("find ")]
        self.assertEqual(len(finds), 1, finds)

    def test_emptydir_climb_removes_parent_after_siblings_gone(self):
        parent = self.sd / "Download" / "parent"
        (parent / "one").mkdir(parents=True)
        (parent / "two").mkdir()
        result = self.run_script(self.export("script", "emptydir"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=3|0", result.stdout)
        self.assertFalse(parent.exists())
        self.assertTrue((self.sd / "Download").exists())

    # ------------------------------------------------ round 10 merged find passes

    def find_calls(self, log):
        return [l for l in log.read_text().splitlines() if l.startswith("find ")]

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
        bindir, log = self.wrappers("find", "xargs")
        result = self.run_script(self.export("script", "app"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|34", result.stdout)
        self.assertFalse((good / "cache" / "f1").exists())
        self.assertFalse((good / "code_cache" / "f2").exists())
        self.assertFalse((other / "cache" / "f3").exists())
        self.assertFalse((self.user_de / "com.good.app" / "cache" / "f4").exists())
        self.assertTrue((self_pkg / "cache" / "self").exists())
        self.assertTrue((bad / "cache" / "x").exists())
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertEqual(len([l for l in calls if l.startswith("xargs -P 1 true")]), 1, calls)
        self.assertTrue((fileapp / "code_cache").exists())
        # One batched find per base (user0 + user_de), no per-package finds.
        self.assertEqual(len(self.find_calls(log)), 2, self.find_calls(log))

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
        # 每个存在的缓存根单独有界 find（分根增量，避免单次全树 find 超时）。
        self.assertEqual(len(self.find_calls(log)), 4, self.find_calls(log))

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
        # 第 372 轮：5-dir+/data/log + /data/local/tmp 合并为单次 find = 1 invocation。
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))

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
        # 第 372 轮：3-crash-dir+/data/log + /data/local/tmp 合并为单次 find = 1 invocation。
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))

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
        # 第 339 轮：common dirs 与 Android/data 缓存根合并为一次 find。
        calls = self.find_calls(log)
        self.assertEqual(len(calls), 1, calls)
        self.assertIn(f"{self.sd}/.cache", calls[0])
        self.assertIn(f"{self.sd}/Android/data/com.app/cache", calls[0])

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
        bindir, log = self.wrappers("du", "find")
        result = self.run_script(self.export("script", "cachetop"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=0|0", result.stdout)
        out = result.stdout
        self.assertIn("com.big.app", out)
        self.assertIn("com.big.ext", out)
        self.assertNotIn("com.small.app", out)
        du_calls = [l for l in log.read_text().splitlines() if l.startswith("du ")]
        # One merged find across both bases and one batched du, not per base/dir.
        self.assertEqual(len(du_calls), 1, du_calls)
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))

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
        # static find + one flat batched find across the known cache dirs (round 312).
        self.assertEqual(len(self.find_calls(log)), 2, self.find_calls(log))

    # ------------------------------------------------ round 126 dbvacuum combined stat

    def test_dbvacuum_reads_metadata_once_and_runs_three_sqlite_steps(self):
        import shlex
        base = self.data / "data"
        dbs = []
        for i in range(2):
            d = base / f"com.app{i}.test" / "databases"
            d.mkdir(parents=True)
            db = d / "main.db"
            db.write_bytes(b"sqlite" * (i + 1))
            dbs.append(db)
        bindir, log = self.wrappers("stat")
        sqlite = bindir / "sqlite3"
        sqlite.write_text(
            "#!/bin/sh\n"
            f"printf 'sqlite3 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \"$*\" in *integrity_check*) printf 'ok\\n';; esac\n"
            "exit 0\n")
        sqlite.chmod(0o755)
        result = self.run_script(self.export("script", "dbvacuum"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|0", result.stdout)
        calls = log.read_text().splitlines()
        stats = [l for l in calls if l.startswith("stat ")]
        self.assertEqual(len(stats), 2 * len(dbs), stats)  # before/own combined + after
        sq = [l for l in calls if l.startswith("sqlite3 ")]
        self.assertEqual(sum("integrity_check" in l for l in sq), len(dbs), sq)
        self.assertEqual(sum("wal_checkpoint" in l for l in sq), len(dbs), sq)
        self.assertEqual(sum("VACUUM" in l for l in sq), len(dbs), sq)

    def test_round159_dbvacuum_skips_chown_when_owner_unchanged(self):
        import shlex
        import shutil
        base = self.data / "data"
        changed_db = base / "com.changed.app" / "databases" / "main.db"
        kept_db = base / "com.kept.app" / "databases" / "main.db"
        for db in (changed_db, kept_db):
            db.parent.mkdir(parents=True)
            db.write_bytes(b"sqlite-data")
        bindir, log = self.wrappers("chown", "stat")
        real_chown = shutil.which("chown")
        sqlite = bindir / "sqlite3"
        sqlite.write_text(
            "#!/bin/sh\n"
            f"printf 'sqlite3 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \"$2\" in *integrity_check*) printf 'ok\\n';; esac\n"
            f"case \"$2\" in *VACUUM*) case \"$1\" in *com.changed.app*) {shlex.quote(real_chown)} 4321:4321 \"$1\";; esac;; esac\n"
            "exit 0\n")
        sqlite.chmod(0o755)
        result = self.run_script(self.export("script", "dbvacuum"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|0", result.stdout)
        calls = log.read_text().splitlines()
        chowns = [l for l in calls if l.startswith("chown ")]
        self.assertEqual(len(chowns), 1, chowns)
        self.assertIn("com.changed.app", chowns[0])
        self.assertTrue(chowns[0].startswith("chown 0:0 "))
        stats = [l for l in calls if l.startswith("stat ")]
        self.assertEqual(len(stats), 4, stats)

    # ------------------------------------------------ round 144 parent realpath cache / mv stamp reuse

    def test_round144_delete_selected_caches_parent_realpath_per_directory(self):
        download = self.sd / "Download"
        download.mkdir()
        device_paths = []
        for i in range(40):
            p = download / f"pkg{i}.apk"
            p.write_bytes(b"apk" * (i + 1))
            device_paths.append(f"/storage/emulated/0/Download/pkg{i}.apk")
        bindir, log = self.wrappers("readlink")
        script = self.export("delete", "apkclean", *device_paths)
        script = self.sandbox(script)
        for i, dev in enumerate(device_paths):
            old = base64.b64encode(dev.encode()).decode()
            new = base64.b64encode(str(download / f"pkg{i}.apk").encode()).decode()
            script = script.replace(old, new)
        self.assertIn("ADGOD_SDIR_REAL/${adgod_f##*/}", script)
        self.assertNotIn('adgod_selection_realpath "$adgod_f" || return 1; [ "$ADGOD_REAL" = "$adgod_expected" ]; fi', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=40|", result.stdout)
        self.assertFalse(any(download.glob("pkg*.apk")))
        calls = log.read_text().splitlines()
        readlinks = [l for l in calls if l.startswith("readlink ")]
        # One root realpath + one parent-directory realpath for all 40 files.
        self.assertEqual(len(readlinks), 2, readlinks)
        self.assertEqual(len(set(readlinks)), 1, readlinks)

    def test_round144_unique_dest_reuses_date_stamp_within_shell(self):
        src = self.sd / "Download" / "src"
        dst = self.sd / "Download" / "dst"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        for name in ("a.txt", "b.txt", "c.txt"):
            (src / name).write_text("new-" + name)
            (dst / name).write_text("old-" + name)
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src|/storage/emulated/0/Download/dst\n")
        script = self.export("script", "guilei")
        self.assertIn("adgod_mv_stamp=${ADGOD_MV_STAMP:-}", script)
        bindir, log = self.wrappers("date", date_value="20260102030405")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=3|0", result.stdout)
        for name in ("a.txt", "b.txt", "c.txt"):
            self.assertFalse((src / name).exists())
            self.assertEqual((dst / name).read_text(), "old-" + name)
        stamps = [p.name for p in dst.iterdir() if p.name.startswith("20260102030405_")]
        self.assertEqual(len(stamps), 3, sorted(p.name for p in dst.iterdir()))
        calls = log.read_text().splitlines()
        dates = [l for l in calls if l.startswith("date ")]
        # 时间预算起始 + 批前守卫 + 回退前守卫 + 一批只取一次回收站时间戳（不随冲突文件数增长）。
        self.assertEqual(len(dates), 4, dates)
        self.assertEqual(len([l for l in dates if l == "date +%Y%m%d%H%M%S"]), 1, dates)

    # ------------------------------------------------ round 145 batched du for trash list / corpse report

    def _trash_list_fixture(self, count=70):
        from test_common import record
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True, exist_ok=True)
        records = []
        expected = []
        for i in range(count):
            dest = trash / f"obj{i}"
            dest.write_bytes(b"x" * (i + 1))
            orig = self.sd / f"orig 中文 {i}\t名.txt"
            records.append(record(dest, orig))
            expected.append((str(dest), i + 1))
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        return expected

    def test_round145_trash_list_batches_du_per_batch_and_keeps_order(self):
        import base64
        expected = self._trash_list_fixture(70)
        bindir, log = self.wrappers("du")
        script = self.export("trashlist")
        self.assertIn("adgod_tl=\"$ADGOD_INDEX_DIR/.work.$$.tl\"", script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(items), 70, result.stdout[-400:])
        decoded = []
        for line in items:
            fields = line.split("\t")
            self.assertEqual(len(fields), 4, fields)
            decoded.append((base64.b64decode(fields[2]).decode("utf-8"), int(fields[1])))
        self.assertEqual(decoded, expected)
        du_calls = [l for l in log.read_text().splitlines() if l.startswith("du ")]
        # 70 objects fit one 256-item batch: one batched du -sb call, not one per object.
        self.assertEqual(len(du_calls), 1, du_calls[:5])
        self.assertTrue(all(len(l.split()) > 3 for l in du_calls), du_calls)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round145_trash_list_du_misalignment_falls_back_per_item(self):
        import base64
        import shlex
        import shutil
        expected = self._trash_list_fixture(5)
        bindir, log = self.wrappers("du")
        real_du = shutil.which("du")
        wrapper = bindir / "du"
        wrapper.write_text("#!/bin/sh\n"
                           f"printf 'du %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                           "if [ $# -gt 2 ]; then exit 1; fi\n"
                           f"exec {shlex.quote(real_du)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.export("trashlist"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(items), 5, result.stdout[-400:])
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in items]
        self.assertEqual(decoded, expected)
        du_calls = [l for l in log.read_text().splitlines() if l.startswith("du ")]
        # One failed batch attempt plus one du -sb per object.
        self.assertEqual(len(du_calls), 6, du_calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round145_corpse_report_batches_du_across_leftover_dirs(self):
        bindir, log = self._corpse_fixture()
        self.wrappers("du")
        result = self.run_script(self.export("script", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("疑似残留 3 处", result.stdout)
        self.assertNotIn("大小未知（", result.stdout)
        self.assertIn("大小未知 0 处", result.stdout)
        du_calls = [l for l in log.read_text().splitlines() if l.startswith("du ")]
        self.assertEqual(len(du_calls), 1, du_calls)
        self.assertGreater(len(du_calls[0].split()), 3, du_calls)

    def test_round145_corpse_report_du_falls_back_per_dir_on_misalignment(self):
        import shlex
        import shutil
        bindir, log = self._corpse_fixture()
        self.wrappers("du")
        real_du = shutil.which("du")
        wrapper = bindir / "du"
        wrapper.write_text("#!/bin/sh\n"
                           f"printf 'du %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
                           "if [ $# -gt 2 ]; then " + shlex.quote(real_du) + " \"$@\" | grep -v 'com.stale.two'; exit 0; fi\n"
                           f"exec {shlex.quote(real_du)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.export("script", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("疑似残留 3 处", result.stdout)
        self.assertNotIn("大小未知（", result.stdout)
        self.assertEqual(result.stdout.count("最后修改"), 3, result.stdout)
        du_calls = [l for l in log.read_text().splitlines() if l.startswith("du ")]
        # One misaligned batch attempt plus one per-dir retry for each of the three dirs.
        self.assertEqual(len(du_calls), 4, du_calls)


    # ------------------------------------------------ round 147 parent realpath cache per directory

    def test_round147_trash_move_caches_parent_realpath_per_directory(self):
        self.write_cfg("config.md", "回收站=1\n")
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        for i in range(40):
            (bulk / f"f{i}.tmp").write_bytes(b"z")
        bindir, log = self.wrappers("readlink", "flock", "mktemp")
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=41|0", result.stdout)
        moved = [p for p in (self.sd / ".adgod-trash").iterdir() if p.is_file()]
        self.assertEqual(len(moved), 40)
        calls = log.read_text().splitlines()
        readlinks = [l for l in calls if l.startswith("readlink ")]
        # One root realpath + one shared parent directory realpath for all 40 moves.
        self.assertEqual(len(readlinks), 2, readlinks)
        self.assertEqual(len(set(readlinks)), 2, readlinks)

    def test_round147_restore_caches_parent_realpath_per_directory(self):
        from test_common import record
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        target_dir = self.sd / "restore-cache"
        target_dir.mkdir()
        records = []
        for i in range(8):
            dest = trash / f"obj{i}"
            dest.write_text(f"p{i}", encoding="utf-8")
            records.append(record(dest, target_dir / f"f{i}.txt"))
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        bindir, log = self.wrappers("readlink")
        result = self.run_script(self.export("trashrestore"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=8|0", result.stdout)
        for i in range(8):
            self.assertEqual((target_dir / f"f{i}.txt").read_text(), f"p{i}")
        calls = log.read_text().splitlines()
        readlinks = [l for l in calls if l.startswith("readlink ")]
        # Root realpath + the shared parent directory realpath only, not 2 per item.
        self.assertEqual(len(readlinks), 2, readlinks)


    # ------------------------------------------------ round 148 batched rm in rm_list worker

    def test_round148_rm_list_batches_rm_per_worker_batch(self):
        cache = self.sd / ".cache"
        cache.mkdir(parents=True)
        total = 0
        for i in range(70):
            payload = b"x" * (i + 1)
            total += len(payload)
            (cache / f"junk{i}.tmp").write_bytes(payload)
        bindir, log = self.wrappers("rm", "stat")
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=70|{total}", result.stdout)
        self.assertEqual(list(cache.iterdir()), [])
        calls = log.read_text().splitlines()
        rm_calls = [l for l in calls if l.startswith("rm -f -- ")]
        # 70 files fit one 256-item worker batch: one batched rm invocation.
        self.assertEqual(len(rm_calls), 1, rm_calls)
        self.assertTrue(all(len(l.split()) > 3 for l in rm_calls), rm_calls)
        stats = [l for l in calls if l.startswith("stat ")]
        self.assertEqual(len(stats), 1, stats)

    def test_round148_rm_list_batch_failure_falls_back_per_file(self):
        import shlex
        import shutil
        cache = self.sd / ".cache"
        cache.mkdir(parents=True)
        total = 0
        for i in range(20):
            payload = b"y" * (i + 1)
            total += len(payload)
            (cache / f"f{i}.tmp").write_bytes(payload)
        bad = cache / "bad.tmp"
        bad.write_bytes(b"z" * 99)
        bindir, log = self.wrappers("rm")
        real_rm = shutil.which("rm")
        wrapper = bindir / "rm"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'rm %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "for a in \"$@\"; do case \"$a\" in *bad.tmp) exit 1;; esac; done\n"
            f"exec {shlex.quote(real_rm)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        # bad.tmp stays and is not counted; the other 20 files are removed and summed.
        self.assertEqual(result.stdout.count(f"STAT=20|{total}\n"), 1, result.stdout)
        self.assertTrue(bad.exists())
        self.assertEqual(len(list(cache.glob("f*.tmp"))), 0)
        rm_calls = [l for l in log.read_text().splitlines() if l.startswith("rm -f -- ")]
        # One batch invocation plus per-file retries for the failed batch
        # (already-removed files are counted by stat state).
        self.assertGreaterEqual(len(rm_calls), 7, rm_calls)
        self.assertTrue(any(len(l.split()) > 3 for l in rm_calls), rm_calls)

    def test_round148_rm_list_batch_skips_protected_and_special_names(self):
        cache = self.sd / ".cache"
        cache.mkdir(parents=True)
        protected = cache / "prefs.db"
        protected.write_bytes(b"db")
        nomedia = cache / ".nomedia"
        nomedia.write_bytes(b"nm")
        weird = cache / "空格 中文\t换行\n.tmp"
        weird.write_bytes(b"w" * 7)
        normal = cache / "normal.tmp"
        normal.write_bytes(b"n" * 3)
        bindir, log = self.wrappers("rm")
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|10", result.stdout)
        self.assertTrue(protected.exists())
        self.assertTrue(nomedia.exists())
        self.assertFalse(weird.exists())
        self.assertFalse(normal.exists())
        rm_calls = [l for l in log.read_text().splitlines() if l.startswith("rm -f -- ")]
        self.assertEqual(len(rm_calls), 1, rm_calls)


    # ------------------------------------------------ round 152 batched rmdir in rmdir_list worker

    def test_round152_rmdir_list_batches_rmdir_per_worker_batch(self):
        import shlex
        import shutil
        parent = self.sd / ".cache"
        dirs = []
        for i in range(40):
            d = parent / f"sub{i}"
            d.mkdir(parents=True)
            dirs.append(d)
        bindir, log = self.wrappers("rmdir")
        real_rmdir = shutil.which("rmdir")
        wrapper = bindir / "rmdir"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'rmdir %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            f"exec {shlex.quote(real_rmdir)} \"$@\"\n")
        wrapper.chmod(0o755)
        self.wrappers("rmdir")
        result = self.run_script(self.export("script", "empty"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=40|0", result.stdout)
        for d in dirs:
            self.assertFalse(d.exists())
        rmdir_calls = [l for l in log.read_text().splitlines() if l.startswith("rmdir ")]
        # 40 empty dirs: one batched rmdir invocation (all 40 args) instead of one per dir.
        self.assertEqual(len(rmdir_calls), 1, rmdir_calls)
        self.assertTrue(all(len(l.split()) > 4 for l in rmdir_calls), rmdir_calls)

    def test_round152_rmdir_list_batch_skips_protected_and_counts_removed(self):
        cache = self.sd / ".cache"
        removable = cache / "gone"
        removable.mkdir(parents=True)
        removable2 = cache / "gone2"
        removable2.mkdir(parents=True)
        protected = cache / ".trash-storage"
        protected.mkdir(parents=True)
        protected_inside = cache / ".stfolder" / "inner"
        protected_inside.mkdir(parents=True)
        result = self.run_script(self.export("script", "empty"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|0", result.stdout)
        self.assertFalse(removable.exists())
        self.assertFalse(removable2.exists())
        self.assertTrue(protected.exists())
        self.assertTrue(protected_inside.exists())


    def test_round154_rm_list_delete_falls_back_when_batch_stat_misaligns(self):
        import shlex
        import shutil
        cache = self.sd / ".cache"
        cache.mkdir(parents=True)
        total = 0
        for i in range(3):
            payload = b"s" * (i + 3)
            total += len(payload)
            (cache / f"data{i}.tmp").write_bytes(payload)
        bindir, log = self.wrappers("stat")
        real_stat = shutil.which("stat")
        wrapper = bindir / "stat"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'stat %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "if [ $# -gt 4 ]; then exit 1; fi\n"
            f"exec {shlex.quote(real_stat)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=3|{total}", result.stdout)
        self.assertEqual(list(cache.iterdir()), [])
        stat_calls = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        # One failed batch stat plus one per-file stat fallback for each of the three files.
        self.assertEqual(len(stat_calls), 4, stat_calls)


    def test_round155_trash_index_append_uses_one_base64_per_record(self):
        self.write_cfg("config.md", "回收站=1\n")
        thumb = self.sd / ".thumbnails"
        thumb.mkdir()
        sources = []
        for i in range(6):
            f = thumb / f"f{i:02d}"
            f.write_bytes(b"123")
            sources.append(str(f))
        bindir, log = self.wrappers("base64", "tr")
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=6|0", result.stdout)
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 6, records)
        decoded_orig = [base64.b64decode(r.split("\t")[2]).decode() for r in records]
        self.assertEqual(sorted(decoded_orig), sorted(sources))
        for record in records:
            dest = base64.b64decode(record.split("\t")[1]).decode()
            self.assertTrue(dest.startswith(str(self.sd / ".adgod-trash") + "/"), dest)
        calls = log.read_text().splitlines()
        enc = [l for l in calls if l == "base64 -w 0"]
        # Round 180: probe only; all six records encode in one -w 4 batch (was one per record).
        self.assertEqual(len(enc), 1, calls)
        self.assertEqual(len([l for l in calls if l == "base64 -w 4"]), 1, calls)


    def test_round157_rmdir_list_counts_duplicate_entries_once(self):
        import shlex
        import shutil
        cache = self.sd / ".cache"
        first = cache / "dup"
        second = cache / "dup2"
        first.mkdir(parents=True)
        second.mkdir(parents=True)
        bindir, log = self.wrappers("find")
        real_find = shutil.which("find")
        wrapper = bindir / "find"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'find %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "dup=0\n"
            "case \" $* \" in *\" -type d -empty \"*) dup=1;; esac\n"
            f"{shlex.quote(real_find)} \"$@\" || exit $?\n"
            f"if [ \"$dup\" = 1 ]; then {shlex.quote(real_find)} \"$@\"; fi\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.export("script", "empty"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|0", result.stdout)
        self.assertFalse(first.exists())
        self.assertFalse(second.exists())

    def test_round157_rmdir_list_does_not_count_path_replaced_by_file(self):
        import shlex
        import shutil
        cache = self.sd / ".cache"
        swapped = cache / "swap"
        removed = cache / "gone"
        swapped.mkdir(parents=True)
        removed.mkdir(parents=True)
        bindir, log = self.wrappers("xargs")
        real_xargs = shutil.which("xargs")
        wrapper = bindir / "xargs"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'xargs %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            # 第 425 轮：文件阶段 rm_list probe 也会调用 xargs；仅在 rmdir worker 调用时
            # 模拟目录被替换成文件，保持对 rmdir_list 计数的原始验证意图。
            f"case \"$*\" in *rmdir*) rm -rf {shlex.quote(str(swapped))}; : > {shlex.quote(str(swapped))};; esac\n"
            f"exec {shlex.quote(real_xargs)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.export("script", "empty"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertTrue(swapped.is_file())
        self.assertFalse(removed.exists())


    # ------------------------------------------------ round 165 batched selection base64

    def test_round165_selection_batches_base64_per_xargs_batch(self):
        download = self.sd / "Download"
        download.mkdir()
        names = []
        for i in range(70):
            suffix = ("", "a", "ab")[i % 3]
            name = f"p{i:02d}{suffix}"
            if i % 7 == 0:
                name += " 中文\t名\n"
            name += ".apk"
            p = download / name
            p.write_bytes(b"x" * (i + 1))
            names.append(str(p))
        bindir, log = self.wrappers("base64")
        result = self.run_script(self.export("scanlist", "apkclean"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), set(names))
        calls = log.read_text().splitlines()
        b64 = [l for l in calls if l.startswith("base64 ")]
        wide = [l for l in b64 if l.startswith("base64 -w 4")]
        # 70 records fit one 256-item xargs batch -> one batch encode, plus one probe.
        self.assertEqual(len(wide), 1, b64[:8])
        self.assertEqual(len(b64), 2, b64[:8])
        self.assertEqual([p.name for p in self.restricted.glob(".adgod-selection.*")], [])

    def test_round165_selection_batch_base64_failure_falls_back_per_record(self):
        import shlex
        import shutil
        download = self.sd / "Download"
        download.mkdir()
        paths = []
        for i in range(5):
            p = download / f"f{i}.apk"
            p.write_bytes(b"apk" * (i + 1))
            paths.append(str(p))
        bindir, log = self.wrappers("base64")
        real_base64 = shutil.which("base64")
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \" $* \" in *\" -w 4 \"*) exit 1;; esac\n"
            f"exec {shlex.quote(real_base64)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.export("scanlist", "apkclean"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), set(paths))
        calls = log.read_text().splitlines()
        b64 = [l for l in calls if l.startswith("base64 ")]
        self.assertEqual(sum(1 for l in b64 if l.startswith("base64 -w 4")), 1, b64)
        self.assertEqual(len(b64), 7, b64)  # probe + failed batch + 5 per-record fallbacks
        self.assertEqual([p.name for p in self.restricted.glob(".adgod-selection.*")], [])


    # ------------------------------------------------ round 166 batched cachetop/corpse base64

    def test_round166_corpse_selection_batches_base64(self):
        bindir, log = self._corpse_fixture()
        self.wrappers("base64")
        result = self.run_script(self.export("scanlist", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        expected = {str(self.sd / "Android" / "data" / n)
                    for n in ("com.stale.one", "com.stale.two", "a.b")}
        self.assertEqual(self.parse_scan_items(result.stdout), expected)
        calls = log.read_text().splitlines()
        b64 = [l for l in calls if l.startswith("base64 ")]
        self.assertEqual(sum(1 for l in b64 if l.startswith("base64 -w 4")), 1, b64)
        self.assertEqual(len(b64), 2, b64)  # probe + one batch encode
        self.assertEqual([p.name for p in self.restricted.glob(".adgod-selection.*")], [])

    def test_round166_cachetop_selection_batches_base64_per_batch(self):
        import shlex
        internal = self.data / "data"
        paths = []
        for i in range(70):
            d = internal / f"com.app{i:02d}" / "cache"
            d.mkdir(parents=True)
            paths.append(d)
        bindir, log = self.wrappers("base64", "du")
        du = bindir / "du"
        du.write_text(
            "#!/bin/sh\n"
            f"printf 'du %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "for a do case \"$a\" in -*) continue;; esac; "
            "case \"$a\" in */com.app[0-3][0-9]/*) sz=1000;; *) sz=5000;; esac; "
            "printf '%s\\t%s\\n' \"$sz\" \"$a\"; done\n")
        du.chmod(0o755)
        result = self.run_script(self.export("scanlist", "cachetop"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        # cachetop 只输出 TOP30：最低的 40 项被截掉，第二批 6 项也参与解码。
        self.assertEqual(self.parse_scan_items(result.stdout), set(map(str, paths[40:])))
        sizes = [int(l.split("\t")[1]) for l in result.stdout.splitlines()
                 if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(sizes), 30)
        self.assertEqual(sizes.count(5000 * 1024), 30)
        calls = log.read_text().splitlines()
        b64 = [l for l in calls if l.startswith("base64 ")]
        self.assertEqual(sum(1 for l in b64 if l.startswith("base64 -w 4")), 1, b64[:5])
        self.assertEqual(len(b64), 2, b64[:5])  # probe + one 256-item batch encode
        self.assertEqual([p.name for p in self.restricted.glob(".adgod-selection.*")], [])

    def test_round166_cachetop_batch_base64_failure_falls_back_per_dir(self):
        import shlex
        import shutil
        internal = self.data / "data"
        paths = []
        for i in range(5):
            d = internal / f"com.small{i}" / "cache"
            d.mkdir(parents=True)
            paths.append(d)
        bindir, log = self.wrappers("base64", "du")
        du = bindir / "du"
        du.write_text(
            "#!/bin/sh\n"
            f"printf 'du %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "for a do case \"$a\" in -*) continue;; *) printf '2048\\t%s\\n' \"$a\";; esac; done\n")
        du.chmod(0o755)
        real_base64 = shutil.which("base64")
        b64wrap = bindir / "base64"
        b64wrap.write_text(
            "#!/bin/sh\n"
            f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \" $* \" in *\" -w 4 \"*) exit 1;; esac\n"
            f"exec {shlex.quote(real_base64)} \"$@\"\n")
        b64wrap.chmod(0o755)
        result = self.run_script(self.export("scanlist", "cachetop"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), set(map(str, paths)))
        calls = log.read_text().splitlines()
        b64 = [l for l in calls if l.startswith("base64 ")]
        self.assertEqual(sum(1 for l in b64 if l.startswith("base64 -w 4")), 1, b64)
        self.assertEqual(len(b64), 7, b64)  # probe + failed batch + 5 per-dir fallbacks
        self.assertEqual([p.name for p in self.restricted.glob(".adgod-selection.*")], [])


    # ------------------------------------------------ round 167 batched mv for non-colliding archive files

    def test_round167_mv_list_batches_non_colliding_moves(self):
        src = self.sd / "Download" / "src"
        dst = self.sd / "Download" / "dst"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        for i in range(70):
            name = f"f{i:02d}.txt" if i % 7 else f"空格 中文\t{i}.txt"
            (src / name).write_text(f"v{i}")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src|/storage/emulated/0/Download/dst\n")
        bindir, log = self.wrappers("mv", "date")
        result = self.run_script(self.export("script", "guilei"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=70|0", result.stdout)
        self.assertEqual(list(src.iterdir()), [])
        self.assertEqual(len(list(dst.iterdir())), 70)
        calls = log.read_text().splitlines()
        mv_calls = [l for l in calls if l.startswith("mv ")]
        # 70 文件在 256 批量下属同一批；一次批量 mv，不再逐文件 fork。
        self.assertEqual(len(mv_calls), 1, mv_calls[:5])
        self.assertTrue(all(len(l.split()) > 4 for l in mv_calls), mv_calls)
        # 预算起始与批前/回退前守卫各一次 date +%s；无重名时不取归档时间戳。
        dates = [l for l in calls if l.startswith("date ")]
        self.assertEqual(dates, ["date +%s"] * 3, dates)

    def test_round167_mv_list_batch_preserves_collisions_and_newline_names(self):
        src = self.sd / "Download" / "src"
        dst = self.sd / "Download" / "dst"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        for i in range(8):
            (src / f"plain{i}.txt").write_text(f"new{i}")
        (src / "line\nbreak.txt").write_text("newline")
        for name in ("dup1.txt", "dup2.txt"):
            (src / name).write_text("new-" + name)
            (dst / name).write_text("old-" + name)
        (dst / "link.txt").symlink_to(dst / "missing")
        (src / "link.txt").write_text("new-link")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src|/storage/emulated/0/Download/dst\n")
        bindir, log = self.wrappers("date", date_value="20260102030405")
        result = self.run_script(self.export("script", "guilei"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=12|0", result.stdout)
        self.assertEqual(list(src.iterdir()), [])
        self.assertEqual((dst / "plain0.txt").read_text(), "new0")
        self.assertEqual((dst / "line\nbreak.txt").read_text(), "newline")
        self.assertEqual((dst / "dup1.txt").read_text(), "old-dup1.txt")
        self.assertEqual((dst / "dup2.txt").read_text(), "old-dup2.txt")
        self.assertEqual((dst / "20260102030405_dup1.txt").read_text(), "new-dup1.txt")
        self.assertEqual((dst / "20260102030405_dup2.txt").read_text(), "new-dup2.txt")
        self.assertTrue((dst / "link.txt").is_symlink())
        self.assertEqual((dst / "20260102030405_link.txt").read_text(), "new-link")
        dates = [l for l in log.read_text().splitlines() if l.startswith("date ")]
        # 预算起始 + 批前守卫 + 回退前守卫 + 一批只取一次归档时间戳。
        self.assertEqual(len(dates), 4, dates)
        self.assertEqual(len([l for l in dates if l == "date +%Y%m%d%H%M%S"]), 1, dates)

    def test_round167_mv_list_batch_failure_falls_back_per_file(self):
        import shlex
        import shutil
        src = self.sd / "Download" / "src"
        dst = self.sd / "Download" / "dst"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        for i in range(10):
            (src / f"f{i}.txt").write_text(f"v{i}")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src|/storage/emulated/0/Download/dst\n")
        bindir, log = self.wrappers("mv")
        real_mv = shutil.which("mv")
        wrapper = bindir / "mv"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'mv %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "if [ $# -gt 5 ]; then exit 1; fi\n"
            f"exec {shlex.quote(real_mv)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(self.export("script", "guilei"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=10|0", result.stdout)
        self.assertEqual(list(src.iterdir()), [])
        self.assertEqual(len(list(dst.iterdir())), 10)
        mv_calls = [l for l in log.read_text().splitlines() if l.startswith("mv ")]
        # 1 failed batch + 10 per-file fallback moves.
        self.assertEqual(len(mv_calls), 11, mv_calls)


    # ------------------------------------------------ round 168 tightened 64-item cleanup batches

    def test_round168_rm_list_uses_one_rm_per_256_item_batch(self):
        cache = self.sd / ".cache"
        cache.mkdir(parents=True)
        total = 0
        for i in range(130):
            payload = b"q" * (i % 7 + 1)
            total += len(payload)
            (cache / f"f{i:03d}.tmp").write_bytes(payload)
        bindir, log = self.wrappers("rm", "stat")
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=130|{total}", result.stdout)
        self.assertEqual(list(cache.iterdir()), [])
        calls = log.read_text().splitlines()
        rm_calls = [l for l in calls if l.startswith("rm -f -- ")]
        # 130 files fit one 256-item worker batch: one batched rm (was 9 with -n 16).
        self.assertEqual(len(rm_calls), 1, rm_calls[:6])
        self.assertTrue(all(len(l.split()) > 3 for l in rm_calls), rm_calls)
        stats = [l for l in calls if l.startswith("stat ")]
        self.assertEqual(len(stats), 1, stats)


    # ------------------------------------------------ round 169 tightened scan batches

    def test_round169_corpse_scan_batches_stat_and_du_at_256(self):
        import shlex
        data = self.sd / "Android" / "data"
        for i in range(70):
            d = data / f"com.stale{i:02d}" / "cache"
            d.mkdir(parents=True)
            (d / "payload").write_bytes(b"x" * 16)
        bindir, log = self.wrappers("stat", "du")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.keep.app\\n'\n")
        pm.chmod(0o755)
        result = self.run_script(self.export("script", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("疑似残留 70 处", result.stdout)
        calls = log.read_text().splitlines()
        stat_calls = [l for l in calls if l.startswith("stat ")]
        du_calls = [l for l in calls if l.startswith("du ")]
        # 70 leftover dirs fit one 256-item stat batch and one du batch.
        self.assertEqual(len(stat_calls), 1, stat_calls[:4])
        self.assertEqual(len(du_calls), 1, du_calls[:4])


    # ------------------------------------------------ round 170 skip unnecessary db owner stat/chown without VACUUM

    def test_round170_db_optimize_without_vacuum_skips_stat_and_chown(self):
        import shlex
        self.write_cfg("config.md", "回收站=0\nSQLite额外优化=0\n")
        dbdir = self.user0 / "com.example.app" / "files" / "databases"
        dbdir.mkdir(parents=True)
        for i in range(18):
            (dbdir / f"db{i}.db").write_bytes(b"SQLite format 3\x00" + b"x" * 10)
        bindir, log = self.wrappers("stat", "chown", "sh")
        sqlite = bindir / "sqlite3"
        sqlite.write_text("#!/bin/sh\n" f"printf 'sqlite3 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n" "exit 0\n")
        sqlite.chmod(0o755)
        result = self.run_script(self.export("script", "sjk"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("扫描 18 个库, 优化成功 18 个", result.stdout)
        calls = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls if l.startswith("sqlite3 ")]), 18, calls)
        self.assertEqual([l for l in calls if l.startswith("stat ")], [], calls)
        self.assertEqual([l for l in calls if l.startswith("chown ")], [], calls)

    def test_round170_db_optimize_with_vacuum_keeps_owner_restore(self):
        import os
        import shlex
        import shutil
        self.write_cfg("config.md", "回收站=0\nSQLite额外优化=1\n")
        dbdir = self.user0 / "com.example.app" / "files" / "databases"
        dbdir.mkdir(parents=True)
        dbs = []
        for i in range(2):
            db = dbdir / f"db{i}.db"
            db.write_bytes(b"SQLite format 3\x00" + b"x" * 10)
            dbs.append(db)
        bindir, log = self.wrappers("stat", "chown", "sh")
        real_chown = shutil.which("chown")
        sqlite = bindir / "sqlite3"
        sqlite.write_text(
            "#!/bin/sh\n"
            f"printf 'sqlite3 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \"$2\" in *VACUUM*) " + shlex.quote(real_chown) + " 4321:4321 \"$1\" 2>/dev/null;; esac\n"
            "exit 0\n")
        sqlite.chmod(0o755)
        result = self.run_script(self.export("script", "sjk"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("扫描 2 个库, 优化成功 2 个", result.stdout)
        calls = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls if l.startswith("stat ")]), 2, calls)
        chowns = [l for l in calls if l.startswith("chown ")]
        self.assertEqual(len(chowns), 2, calls)
        self.assertTrue(all(l.startswith("chown 0:0 ") for l in chowns), chowns)
        for db in dbs:
            st = os.stat(db)
            self.assertEqual((st.st_uid, st.st_gid), (0, 0), db)


    # ------------------------------------------------ round 172 pure-shell storage path decode

    def test_round172_storage_scan_decodes_ranked_paths_without_base64_d(self):
        import shlex
        import shutil
        special = self.sd / "A\nB\tC"
        special.mkdir()
        (special / "f.bin").write_bytes(b"x" * 20)
        trailing = self.sd / "End\n"
        trailing.mkdir()
        (trailing / "f.bin").write_bytes(b"y" * 10)
        bindir, log = self.wrappers("base64")
        real_base64 = shutil.which("base64")
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh" + chr(10) +
            f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(log))}" + chr(10) +
            "for a do [ \"$a\" != \"-d\" ] || exit 1; done" + chr(10) +
            f"exec {shlex.quote(real_base64)} \"$@\"" + chr(10))
        wrapper.chmod(0o755)
        result = self.run_script(self.export("script", "storage"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        ranked = [l for l in result.stdout.splitlines() if " MB " in l]
        self.assertEqual(len(ranked), 2, result.stdout)
        self.assertTrue(any("A\\nB\\tC" in l for l in ranked), ranked)
        self.assertTrue(any("End\\n" in l for l in ranked), ranked)
        calls = log.read_text().splitlines()
        self.assertFalse(any(l.startswith("base64 -d") for l in calls), calls)

    # ------------------------------------------------ round 180 batched trash index base64

    def test_round180_trash_move_batches_index_base64_and_preserves_special_names(self):
        import base64 as _b64
        import shlex
        import shutil
        self.write_cfg("config.md", "回收站=1\n")
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        names = [f"f{i}.tmp" for i in range(68)] + ["A\nB\tC.tmp", "中文 名.tmp"]
        sources = set()
        for name in names:
            (bulk / name).write_bytes(b"z")
            sources.add(str(bulk / name))
        bindir, log = self.wrappers("base64", "flock", "mktemp", "date")
        real_base64 = shutil.which("base64")
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh" + chr(10) +
            f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(log))}" + chr(10) +
            f"exec {shlex.quote(real_base64)} \"$@\"" + chr(10))
        wrapper.chmod(0o755)
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=71|0", result.stdout)
        trash = self.sd / ".adgod-trash"
        self.assertEqual(len([p for p in trash.iterdir() if p.is_file()]), 70)
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 70, records)
        decoded_orig = set()
        for line in records:
            fields = line.split("\t")
            self.assertEqual(len(fields), 3, line)
            for field in (fields[1], fields[2]):
                self.assertEqual(_b64.b64encode(_b64.b64decode(field)).decode(), field)
            dest = _b64.b64decode(fields[1]).decode()
            orig = _b64.b64decode(fields[2]).decode()
            self.assertEqual(Path(dest).parent, trash)
            self.assertTrue(Path(dest).is_file(), dest)
            decoded_orig.add(orig)
        self.assertEqual(decoded_orig, sources)
        calls = log.read_text().splitlines()
        w4 = [l for l in calls if l == "base64 -w 4"]
        self.assertEqual(len(w4), 1, calls)  # 70 files in one 256-item xargs batch
        self.assertEqual(len([l for l in calls if l.startswith("base64 ")]), 2, calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round180_trash_move_batch_base64_failure_falls_back_per_file(self):
        import base64 as _b64
        import shlex
        import shutil
        self.write_cfg("config.md", "回收站=1\n")
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        for i in range(10):
            (bulk / f"f{i}.tmp").write_bytes(b"y")
        bindir, log = self.wrappers("base64", "flock", "mktemp", "date")
        real_base64 = shutil.which("base64")
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh" + chr(10) +
            f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(log))}" + chr(10) +
            "for a do [ \"$a\" = 4 ] && exit 1; done" + chr(10) +
            f"exec {shlex.quote(real_base64)} \"$@\"" + chr(10))
        wrapper.chmod(0o755)
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=11|0", result.stdout)
        trash = self.sd / ".adgod-trash"
        self.assertEqual(len([p for p in trash.iterdir() if p.is_file()]), 10)
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 10, records)
        decoded = {_b64.b64decode(l.split("\t")[2]).decode() for l in records}
        self.assertEqual(decoded, {str(bulk / f"f{i}.tmp") for i in range(10)})
        calls = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls if l == "base64 -w 4"]), 1, calls)
        self.assertEqual(len([l for l in calls if l == "base64 -w 0"]), 11, calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round180_trash_move_batch_markers_align_with_skipped_files(self):
        import base64 as _b64
        self.write_cfg("config.md", "回收站=1\n")
        (self.sd / ".thumbnails" / "keep").mkdir(parents=True)
        keep = self.sd / ".thumbnails" / "keep" / "stay.tmp"
        keep.write_bytes(b"k")
        self.write_cfg("whitelist.md", "/storage/emulated/0/.thumbnails/keep\n")
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        moved = set()
        for name in ("a.tmp", "b\nc.tmp", "d\te.tmp"):
            (bulk / name).write_bytes(b"m")
            moved.add(str(bulk / name))
        result = self.run_script(self.export("script", "trash1"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|0", result.stdout)
        self.assertTrue(keep.exists())
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        decoded = {_b64.b64decode(l.split("\t")[2]).decode() for l in records}
        self.assertEqual(decoded, moved)

    def test_round186_config_lines_and_path_validation_avoid_regex_split(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        self.assertIn("private static java.util.List<String> configLines(String text)", source)
        val_body = source.split("private static String val(String text, String key)", 1)[1].split("\n    }", 1)[0]
        self.assertIn("for (String raw : configLines(text))", val_body)
        self.assertNotIn("split(", val_body)
        self.assertIn("private static boolean hasUnsafePathComponents(String s)", source)
        self.assertNotIn('s.split("/")', source)
        glob_body = source.split("private static boolean safeGlobPath(String p)", 1)[1].split("\n    }", 1)[0]
        self.assertNotIn(".matches(", glob_body)
        self.assertIn("char c = p.charAt(i);", glob_body)
        self.write_cfg("scan.md", "重复最小MB=3\r\n大文件阈值MB=7\r\n旧文件天数＝9\n")
        script = self.export("script", "bigfiles")
        self.assertIn("-size +7M", script)
        self.write_cfg("blacklist.md",
                       "/storage/emulated/0/good/*\n"
                       "/storage/emulated/0/../bad\n"
                       "/data/local/tmp/.adgod_bad*\n"
                       "/data/local/tmp/a;b*\n")
        trash = self.export("script", "trash1")
        self.assertIn("/data/local/tmp/.adgod_bad*", trash)
        self.assertNotIn("/storage/emulated/0/../bad", trash)
        self.assertNotIn("/data/local/tmp/a;b*", trash)

    def test_round190_cleaner_removes_remaining_regex_split_paths(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        for token in (".split(", ".matches("):
            self.assertNotIn(token, source)
        self.assertIn("private static boolean hasUnsafeSelectionSegment(String path)", source)
        self.assertIn("private static boolean isPackageLike(String s, int end)", source)
        self.assertIn("private static boolean isCacheTopRelative(String rel)", source)
        self.assertIn("private static boolean isDexPattern(String s)", source)
        sort_body = source.split("private static String sortScript(", 1)[1].split("\n    }", 1)[0]
        self.assertIn("for (String raw : configLines(rules))", sort_body)
        self.assertNotIn("split(", sort_body)
        root_body = source.split("private static String selectionRoot(", 1)[1].split("\n    }", 1)[0]
        self.assertIn("hasUnsafeSelectionSegment(path)", root_body)
        self.assertIn("isPackageLike(relative, relative.length())", root_body)
        self.assertIn("isCacheTopRelative(relative)", root_body)
        self.assertNotIn("matches(", root_body)

        # Whitespace-separated CRLF rule still parses and archives files.
        src = self.sd / "Download" / "src"
        dst = self.sd / "Download" / "dst"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        (src / "a.txt").write_text("a")
        self.write_cfg("file_sort.md",
                       "# rule\r\n/storage/emulated/0/Download/src\t \t/storage/emulated/0/Download/dst\r\n")
        result = self.run_script(self.export("script", "guilei"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertEqual((dst / "a.txt").read_text(), "a")

        # Dex allow-list validation keeps valid wildcards and fails closed on bad chars.
        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=com.example.*\n强制重新编译=1\n加速编译=1\n")
        self.assertIn("com.example.*", self.export("script", "dex2"))
        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=com.example;rm\n强制重新编译=1\n加速编译=1\n")
        self.assertIn("已跳过", self.export("script", "dex2"))

    def test_round194_delete_selected_trash_batches_dest_base64(self):
        import shlex
        import shutil
        self.write_cfg("config.md", "回收站=1\n")
        download = self.sd / "Download"
        download.mkdir()
        names = ["pkg0.apk", "中文 名.apk", "a\tb.apk", "n3.apk", "n4.apk"]
        device_paths = []
        for name in names:
            (download / name).write_bytes(b"apk")
            device_paths.append("/storage/emulated/0/Download/" + name)
        bindir, log = self.wrappers("base64", "date", "flock")
        real_base64 = shutil.which("base64")
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh" + chr(10) +
            f"printf 'base64 %s\n' \"$*\" >> {shlex.quote(str(log))}" + chr(10) +
            f"exec {shlex.quote(real_base64)} \"$@\"" + chr(10))
        wrapper.chmod(0o755)
        script = self.export("delete", "apkclean", *device_paths)
        script = self.sandbox(script)
        for name, dev in zip(names, device_paths):
            old = base64.b64encode(dev.encode()).decode()
            new = base64.b64encode(str(download / name).encode()).decode()
            script = script.replace(old, new)
        self.assertIn("adgod_trash_move_locked_b64", script)
        self.assertIn("adgod_dbatch=1", script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=5|0", result.stdout)
        trash = self.sd / ".adgod-trash"
        self.assertEqual(len([p for p in trash.iterdir() if p.is_file()]), 5)
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 5)
        decoded = {base64.b64decode(l.split("\t")[2]).decode() for l in records}
        self.assertEqual(decoded, {str(download / n) for n in names})
        calls = log.read_text().splitlines()
        w4 = [l for l in calls if l == "base64 -w 4"]
        # One batch for scanList path encoding + one batch for the five dest paths.
        self.assertEqual(len(w4), 2, calls)
        self.assertLessEqual(len([l for l in calls if l.startswith("base64 ")]), 4, calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round197_app_cache_merges_bases_into_single_rm_list(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        body = source.split("private static String appCacheScript()", 1)[1].split("\n    }", 1)[0]
        self.assertEqual(body.count("adgod_rm_list "), 1)
        self.assertIn("done; ", body)
        self.assertIn('sb.append(tailFiles());', body)

        self.write_cfg("config.md", "回收站=1\n")
        p1 = self.user0 / "com.a.app" / "cache" / "f1"
        p2 = self.user_de / "com.b.app" / "cache" / "f2"
        p1.parent.mkdir(parents=True)
        p2.parent.mkdir(parents=True)
        p1.write_bytes(b"1" * 4)
        p2.write_bytes(b"2" * 8)
        bindir, log = self.wrappers("flock", "mktemp", "date", date_value="20260101000000")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.a.app\\r\\npackage:com.b.app\\r\\n'\n")
        pm.chmod(0o755)
        result = self.run_script(self.export("script", "app"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|0", result.stdout)
        self.assertFalse(p1.exists())
        self.assertFalse(p2.exists())
        self.assertEqual(len([p for p in (self.sd / ".adgod-trash").iterdir() if p.is_file()]), 2)
        calls = log.read_text().splitlines()
        dates = [l for l in calls if l.startswith("date ")]
        flocks = [l for l in calls if l.startswith("flock ")]
        # One merged rm_list across both bases: single timestamp and one batch index lock.
        # 预算起始 + worker 批前守卫各一次 date +%s + 回收站时间戳一次。
        self.assertEqual(len(dates), 3, dates)
        self.assertEqual(len([l for l in dates if l == "date +%Y%m%d%H%M%S"]), 1, dates)
        self.assertEqual(len(flocks), 2, flocks)


    def test_round198_delete_selected_regular_batches_stat_and_falls_back(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        self.assertIn("boolean batchStat = !trash && !dirs && !link;", source)
        self.assertIn(r'xargs -0 -n 256 stat -c %s -- < \"$adgod_sfile\"', source)
        self.assertIn(r'if [ \"$adgod_sfd\" = 1 ]; then exec 7<&-; fi;', source)

        download = self.sd / "Download"
        download.mkdir()
        names = ["p0.apk", "空格 名.apk", "p2.apk", "p3.apk", "p4.apk"]
        device_paths = []
        total = 0
        for i, name in enumerate(names):
            size = i + 1
            (download / name).write_bytes(b"a" * size)
            total += size
            device_paths.append("/storage/emulated/0/Download/" + name)
        bindir, log = self.wrappers("stat", "find")
        script = self.export("delete", "apkclean", *device_paths)
        script = self.sandbox(script)
        for name, dev in zip(names, device_paths):
            script = script.replace(base64.b64encode(dev.encode()).decode(),
                                    base64.b64encode(str(download / name).encode()).decode())
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=5|{total}", result.stdout)
        for name in names:
            self.assertFalse((download / name).exists())
        calls = log.read_text().splitlines()
        stat_calls = [l for l in calls if l.startswith("stat ")]
        self.assertEqual(len(stat_calls), 1, stat_calls)
        self.assertTrue(stat_calls[0].startswith("stat -c %s -- "), stat_calls)

        # One missing selected path makes the batch stat line count misalign:
        # every existing item falls back to per-file stat and still deletes correctly.
        for i, name in enumerate(names):
            (download / name).write_bytes(b"b" * (i + 1))
        missing = "/storage/emulated/0/Download/missing.apk"
        log.unlink()
        script = self.export("delete", "apkclean", *(device_paths + [missing]))
        script = self.sandbox(script)
        for name, dev in zip(names, device_paths):
            script = script.replace(base64.b64encode(dev.encode()).decode(),
                                    base64.b64encode(str(download / name).encode()).decode())
        script = script.replace(base64.b64encode(missing.encode()).decode(),
                                base64.b64encode(str(download / "missing.apk").encode()).decode())
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=5|{total}", result.stdout)
        calls = log.read_text().splitlines()
        stat_calls = [l for l in calls if l.startswith("stat ")]
        self.assertGreaterEqual(len(stat_calls), 6, stat_calls)


    def test_round199_delete_selected_dirs_batch_du(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        self.assertIn("boolean batchDu = !trash && dirs;", source)
        self.assertIn("boolean batchSize = batchStat || batchDu;", source)
        self.assertIn(r'xargs -0 -n 256 du -sk -- < \"$adgod_sfile\"', source)

        stale_names = ["com.stale.one", "com.stale.two"]
        device_paths = []
        for name in stale_names:
            d = self.sd / "Android" / "data" / name
            d.mkdir(parents=True)
            (d / "payload").write_bytes(b"z" * 16)
            device_paths.append("/storage/emulated/0/Android/data/" + name)
        bindir, log = self.wrappers("du")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.keep.app\\n'\n")
        pm.chmod(0o755)
        script = self.export("delete", "corpse", *device_paths)
        script = self.sandbox(script)
        for name, dev in zip(stale_names, device_paths):
            actual = str(self.sd / "Android" / "data" / name)
            script = script.replace(base64.b64encode(dev.encode()).decode(),
                                    base64.b64encode(actual.encode()).decode())
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        import re as _re
        match = _re.search(r"STAT=(\d+)\|(\d+)", result.stdout)
        self.assertIsNotNone(match, result.stdout)
        self.assertEqual(match.group(1), "2")
        self.assertGreater(int(match.group(2)), 0)
        for name in stale_names:
            self.assertFalse((self.sd / "Android" / "data" / name).exists())
        du_calls = [l for l in log.read_text().splitlines() if l.startswith("du ")]
        # One batched du in scanList corpse candidates + one in deleteSelectedScript.
        self.assertEqual(len(du_calls), 2, du_calls)
        self.assertTrue(any(l.startswith("du -sk -- ") for l in du_calls), du_calls)


    def test_round200_corpse_and_cachetop_invoke_tools_without_sh_wrapper(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        corpse = source.split("private static String corpseScan()", 1)[1].split("\n    }", 1)[0]
        self.assertNotIn("sh -c 'stat -c %y", corpse)
        self.assertIn('xargs -n 256 stat -c %y -- < \\"$T/found\\"', corpse)
        cachetop = source.split("private static String cacheTopScan()", 1)[1].split("\n    }", 1)[0]
        self.assertNotIn("xargs -0 -n 256 sh -c", cachetop)
        self.assertIn("xargs -0 -n 256 timeout 20 du -sk 2>/dev/null", cachetop)


    def test_round201_whitelist_prepared_java_and_single_canonical_case_check(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        self.assertIn("private static boolean isWhitePrepared(String[] lower, String[] prefix, String path)", source)
        self.assertIn("String[] whiteLower = new String[white.size()];", source)
        self.assertIn("String[] whitePrefix = new String[white.size()];", source)
        self.assertIn("isWhitePrepared(whiteLower, whitePrefix, d)", source)
        self.assertIn("isWhitePrepared(whiteLower, whitePrefix, e)", source)
        white_case = source.split("private static final String WHITE_SKIP_CASE =", 1)[1].split(";\n", 1)[0]
        self.assertIn(r'if [ \"$adgod_ws\" = 0 ] && [ \"$adgod_fc\" != \"$adgod_fp\" ]; then ', white_case)
        self.assertNotIn(r'*) for adgod_check in', white_case)


    def test_round202_whitelist_loaded_once_per_worker_and_restores_shell_options(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        white_case = source.split("private static final String WHITE_SKIP_CASE =", 1)[1].split(";\n", 1)[0]
        self.assertIn("adgod_wmode", white_case)
        self.assertIn(r'cat \"$ADGOD_WHITE_NORM\"', white_case)
        self.assertIn("for adgod_protected in $adgod_wvar; do", white_case)
        self.assertNotIn(r'done < \"$ADGOD_WHITE_NORM\"', white_case)
        self.assertIn(r'IFS=$adgod_ws_ifs; case \"$adgod_ws_f\" in *f*) ;; *) set +f;; esac;', white_case)


    def test_round203_delete_selected_regular_batches_rm_with_verify_pass(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        self.assertIn(r'adgod_meta=\"$ADGOD_SELECTION_DIR/meta\"', source)
        self.assertIn("adgod_del_item", source)
        self.assertIn(r'xargs -0 -n 256 rm -f -- < \"$adgod_rmfile\"', source)
        self.assertIn(r'adgod_b64_dec \"$adgod_b64\" \"$ADGOD_SELECTION_DIR/dec\" 1', source)
        self.assertNotIn("adgod_rmrec", source)

        download = self.sd / "Download"
        download.mkdir()
        names = ["a.apk", "空格 名.apk", "c.apk", "d.apk"]
        device_paths = []
        total = 0
        for i, name in enumerate(names):
            size = i + 1
            (download / name).write_bytes(b"q" * size)
            total += size
            device_paths.append("/storage/emulated/0/Download/" + name)
        bindir, log = self.wrappers("rm")
        script = self.export("delete", "apkclean", *device_paths)
        script = self.sandbox(script)
        for name, dev in zip(names, device_paths):
            script = script.replace(base64.b64encode(dev.encode()).decode(),
                                    base64.b64encode(str(download / name).encode()).decode())
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=4|{total}", result.stdout)
        self.assertEqual(result.stdout.count("已删除 "), 4, result.stdout)
        for name in names:
            self.assertFalse((download / name).exists())
        rm_calls = [l for l in log.read_text().splitlines() if l.startswith("rm -f -- ")]
        self.assertEqual(len(rm_calls), 1, rm_calls)
        self.assertGreater(len(rm_calls[0].split()), 3, rm_calls)


    def test_round204_delete_selected_dirs_batches_rm_rf_with_verify_pass(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        self.assertIn('String batchRmCmd = dirs ? "rm -rf" : "rm -f";', source)
        self.assertIn(r'xargs -0 -n 256 rm -rf -- < \"$adgod_rmfile\"', source)
        self.assertIn(r'xargs -0 -n 256 rm -f -- < \"$adgod_rmfile\"', source)

        stale_names = ["com.stale.a", "com.stale.b", "com.stale.c", "com.stale.d"]
        device_paths = []
        total = 0
        for i, name in enumerate(stale_names):
            d = self.sd / "Android" / "data" / name
            d.mkdir(parents=True)
            payload = b"z" * (16 * (i + 1))
            (d / "payload").write_bytes(payload)
            total += len(payload)
            device_paths.append("/storage/emulated/0/Android/data/" + name)
        bindir, log = self.wrappers("rm", "du")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.keep.app\\n'\n")
        pm.chmod(0o755)
        script = self.export("delete", "corpse", *device_paths)
        script = self.sandbox(script)
        for name, dev in zip(stale_names, device_paths):
            actual = str(self.sd / "Android" / "data" / name)
            script = script.replace(base64.b64encode(dev.encode()).decode(),
                                    base64.b64encode(actual.encode()).decode())
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        import re as _re
        match = _re.search(r"STAT=(\d+)\|(\d+)", result.stdout)
        self.assertIsNotNone(match, result.stdout)
        self.assertEqual(match.group(1), "4")
        self.assertGreater(int(match.group(2)), 0)
        self.assertEqual(result.stdout.count("已删除 "), 4, result.stdout)
        for name in stale_names:
            self.assertFalse((self.sd / "Android" / "data" / name).exists())
        rm_calls = [l for l in log.read_text().splitlines() if l.startswith("rm -rf -- ")]
        self.assertEqual(len(rm_calls), 1, rm_calls)
        self.assertGreater(len(rm_calls[0].split()), 3, rm_calls)


    def test_round205_trash_list_invokes_du_directly_without_sh_wrapper(self):
        expected = self._trash_list_fixture(70)
        import base64
        bindir, log = self.wrappers("du", "sh")
        script = self.export("trashlist")
        self.assertIn('xargs -0 -n 256 du -sb < "$adgod_tl.d" 2>/dev/null | adgod_tl_fmt "$adgod_tn" 3<<EOF', script)
        self.assertIn('adgod_tl_fmt "$adgod_tn" 3<<EOF', script)
        self.assertIn('if [ "$adgod_frc" = 3 ]; then xargs -0 -n 256 sh -c ', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in items]
        self.assertEqual(decoded, expected)
        lines = log.read_text().splitlines()
        du_calls = [l for l in lines if l.startswith("du ")]
        self.assertEqual(len(du_calls), 1, du_calls)
        self.assertFalse([l for l in lines if l.startswith("sh ")], lines)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round207_corpse_report_invokes_timeout_du_directly_without_sh_wrapper(self):
        bindir, log = self._corpse_fixture()
        self.wrappers("du", "sh", "timeout")
        script = self.export("script", "corpse")
        self.assertIn('xargs -n 256 timeout 30 du -sk < "$T/found" > "$T/szs"', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("疑似残留 3 处", result.stdout)
        self.assertNotIn("大小未知（", result.stdout)
        lines = log.read_text().splitlines()
        du_calls = [l for l in lines if l.startswith("du ")]
        self.assertEqual(len(du_calls), 1, du_calls)
        self.assertFalse([l for l in lines if l.startswith("sh ")], lines)
        self.assertTrue([l for l in lines if l.startswith("timeout 30 du -sk ")], lines)


    def test_round209_dbvacuum_combines_wal_checkpoint_and_vacuum_sqlite_call(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        self.assertIn("'PRAGMA wal_checkpoint(TRUNCATE); VACUUM;'", source)
        self.assertNotIn("'PRAGMA wal_checkpoint(TRUNCATE);' >/dev/null 2>&1; ", source)
        import shlex
        base = self.data / "data"
        dbs = []
        for i in range(2):
            d = base / f"com.combined{i}.test" / "databases"
            d.mkdir(parents=True)
            db = d / "main.db"
            db.write_bytes(b"sqlite" * (i + 1))
            dbs.append(db)
        bindir, log = self.wrappers("stat")
        sqlite = bindir / "sqlite3"
        sqlite.write_text(
            "#!/bin/sh\n"
            f"printf 'sqlite3 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \"$*\" in *integrity_check*) printf 'ok\\n';; esac\n"
            "exit 0\n")
        sqlite.chmod(0o755)
        result = self.run_script(self.export("script", "dbvacuum"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|0", result.stdout)
        sq = [l for l in log.read_text().splitlines() if l.startswith("sqlite3 ")]
        self.assertEqual(len(sq), 2 * len(dbs), sq)
        combined = [l for l in sq if "wal_checkpoint" in l]
        self.assertEqual(len(combined), len(dbs), combined)
        self.assertTrue(all("VACUUM;" in l for l in combined), combined)


    def test_round210_bigfiles_and_apptop_limit_inside_awk_without_head(self):
        big = self.export("script", "bigfiles")
        self.assertNotIn("head -n 100", big)
        self.assertNotIn("$T/top", big)
        # 第 318 轮：TOP100 改单次 awk 100 槽插入排序，去掉 sort -rn 与 NR>100 截断。
        self.assertNotIn("sort -rn", big)
        self.assertNotIn("NR>100{exit}", big)
        self.assertIn("adgod_put($1+0, $0)", big)
        top = self.export("script", "apptop")
        self.assertNotIn("head -20", top)
        # 第 317 轮：apptop TOP20 改单次 awk 插入排序，去掉 sort -rn 与 NR>20 截断。
        self.assertNotIn("sort -rn", top)
        self.assertNotIn("NR>20{exit}", top)
        self.assertIn("adgod_put2(sec,kb,line)", top)

        bindir, log = self.wrappers("sort")
        du = bindir / "du"
        # 第 332 轮：apptop 合并为单次 du，夹具输出内部/外部各 25 行，各自只留 TOP20。
        lines = "".join(f"printf '{i}\\t/tmp/d{i}\\n'\n" for i in range(1, 26))
        lines += "".join(
            f"printf '{i}\\t{self.sd}/Android/data/e{i}\\n'\n" for i in range(1, 26))
        du.write_text("#!/bin/sh\n" + lines)
        du.chmod(0o755)
        result = self.run_script(top, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertEqual(result.stdout.count(" MB  /tmp/d"), 20, result.stdout)
        self.assertEqual(result.stdout.count(" MB  " + str(self.sd) + "/Android/data/e"), 20,
                         result.stdout)
        self.assertIn("/tmp/d25", result.stdout)
        self.assertNotIn("/tmp/d1\n", result.stdout)


    def test_round211_thumbclean_batches_image_cache_find_via_exec_plus(self):
        script = self.export("script", "thumbclean")
        self.assertNotIn("xargs -0 -n 256 sh -c '[ $# -gt 0 ] && find", script)
        # 第 312 轮：批量 find 不再经外层 find -maxdepth 0 -exec sh 中转，直接一次 find "$@"。
        self.assertNotIn("-exec sh -c", script)
        self.assertIn('adgod_timeout 15 find "$@" -mindepth 1 -type f -print0 2>/dev/null;', script)
        self.assertIn('} | adgod_rm_list - "$R"; ', script)
        self.assertNotIn('>> "$L"', script)
        names = []
        for i in range(70):
            d = self.sd / "Android" / "data" / f"com.cache{i}" / "image_manager_disk_cache"
            d.mkdir(parents=True)
            f = d / f"g{i}"
            f.write_bytes(b"x")
            names.append(f)
        bindir, log = self.wrappers("find", "sh")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=70|70", result.stdout)
        for f in names:
            self.assertFalse(f.exists())
        calls = log.read_text().splitlines()
        finds = [l for l in calls if l.startswith("find ")]
        # 第 368 轮：本 fixture 无静态缩略图目录，静态 find 跳过只剩缓存 find 1 次。
        self.assertEqual(len(finds), 1, finds)
        # 70 个缓存目录全部由同一次 find 处理，不再每批额外起 sh/timeout。
        self.assertIn(str(names[0].parent), finds[0])
        self.assertIn(str(names[-1].parent), finds[0])
        sh_find = [l for l in calls if l.startswith("sh ") and 'find "$@"' in l]
        self.assertEqual(len(sh_find), 0, calls)
        # 仅剩批处理删除 worker 的 1 次 sh，不再有 find 批处理的 sh 中转。
        sh_calls = [l for l in calls if l.startswith("sh ")]
        self.assertEqual(len(sh_calls), 1, calls)
        self.assertIn("adgod_skipf()", sh_calls[0])


    def test_round212_selection_worker_creates_bare_stat_file_lazily(self):
        script = self.export("scanlist", "apkclean")
        self.assertIn("adgod_rec_bok=1", script)
        self.assertIn('if [ "$adgod_rec_n" = 0 ]; then if : > "$adgod_rec_bare" 2>/dev/null && exec 7>> "$adgod_rec_bare"; then adgod_rec_fd=1; else adgod_rec_bok=0; fi; fi;', script)
        self.assertNotIn(': > "$adgod_rec_bare" 2>/dev/null && {', script)
        download = self.sd / "Download"
        download.mkdir()
        p = download / "a.apk"
        p.write_bytes(b"x" * 5)
        bindir, log = self.wrappers("stat")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(p)})
        stat_calls = [l for l in log.read_text().splitlines() if l.startswith("stat ")] if log.exists() else []
        self.assertEqual(stat_calls, [])


    def test_round213_brokenlink_scan_uses_find_exec_plus_without_xargs(self):
        script = self.export("script", "brokenlink")
        broken = script.split("失效链接扫描 ==", 1)[1]
        self.assertIn("-type l -exec sh -c ", broken)
        self.assertIn(' sh "$T/state" {} + 2>/dev/null;', broken)
        self.assertNotIn('$T/n', broken)
        self.assertNotIn('$T/shown', broken)
        self.assertNotIn("xargs ", broken)
        links = self.sd / "links"
        links.mkdir()
        for i in range(7):
            (links / f"link{i}").symlink_to(self.sd / f"missing{i}")
        bindir, log = self.wrappers("xargs")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("共 7 个失效链接", result.stdout)
        self.assertIn("STAT=7|0", result.stdout)
        self.assertFalse([l for l in log.read_text().splitlines() if l.startswith("xargs ")] if log.exists() else [])


    def test_round215_trash_list_keeps_open_append_fds_for_index_scan(self):
        script = self.export("trashlist")
        # 第 416 轮：回退路径只保留 FD3 写 .tl.d，元数据改存 shell 变量。
        self.assertIn('exec 3>> "$adgod_tl.d"', script)
        self.assertNotIn('exec 4>> "$adgod_tl.m"', script)
        self.assertIn("printf '%s\\000' \"$dest\" >&3", script)
        self.assertIn('adgod_tl_meta="$adgod_tl_meta$ADGOD_LF$adgod_d64$ADGOD_TAB$adgod_o64"', script)
        self.assertIn('done < "$ADGOD_INDEX_FILE"; exec 3>&-; adgod_tn=$adgod_tl_n;', script)
        expected = self._trash_list_fixture(70)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(items), 70, result.stdout[-300:])
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round217_selection_worker_reuses_append_fd_for_preencode_input(self):
        script = self.export("scanlist", "apkclean")
        self.assertIn('exec 6>> "$adgod_enc_in"; adgod_enc_wfd=1; adgod_enc_on=1; fi;', script)
        # 第 305 轮：补位由空格改为 NUL 字节，printf 格式串联补位串。
        self.assertNotIn("%s%*s", script)
        self.assertIn('case $((adgod_l % 3)) in 1) adgod_rnul=', script)
        self.assertIn('printf "%s$adgod_rnul" "$adgod_rp" >&6 2>/dev/null || adgod_enc_on=0;', script)
        self.assertIn('if [ "$adgod_enc_wfd" = 1 ]; then exec 6>&-; adgod_enc_wfd=0; fi;', script)
        self.assertNotIn('>> "$adgod_enc_in" 2>/dev/null', script)
        self.assertNotIn("adgod_pad=", script)
        download = self.sd / "Download"
        download.mkdir()
        names = set()
        for i in range(70):
            p = download / f"空格 apk {i}.apk"
            p.write_bytes(b"a" * (i + 1))
            names.add(str(p))
        bindir, log = self.wrappers("base64")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        self.assertEqual(self.parse_scan_items(result.stdout), names)
        calls = log.read_text().splitlines() if log.exists() else []
        b64_calls = [l for l in calls if l.startswith("base64 -w 4")]
        self.assertEqual(len(b64_calls), 1, b64_calls)
        self.assertEqual(list(Path(self.restricted).glob(".adgod-selection.*")), [])


    def test_round218_batch_base64_open_reuses_append_fd_for_input(self):
        import shlex
        script = self.export("scanlist", "cachetop")
        self.assertIn('exec 7>> "$adgod_b64_batch_in"', script)
        self.assertNotIn("%s%*s", script)
        self.assertIn('case $((adgod_bl % 3)) in 1) adgod_bnul=', script)
        self.assertIn('printf "%s$adgod_bnul" "$adgod_bp" >&7 2>/dev/null', script)
        self.assertIn("exec 7>&-;", script)
        self.assertNotIn('>> "$adgod_b64_batch_in" 2>/dev/null', script)
        self.assertNotIn("adgod_bpad=", script)
        internal = self.data / "data"
        paths = []
        for i in range(5):
            d = internal / f"com.batch{i}" / "cache"
            d.mkdir(parents=True)
            paths.append(d)
        bindir, log = self.wrappers("base64", "du")
        du = bindir / "du"
        du.write_text(
            "#!/bin/sh\n"
            f"printf 'du %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "for a do case \"$a\" in -*) continue;; esac; printf '2048\\t%s\\n' \"$a\"; done\n")
        du.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), set(map(str, paths)))
        calls = log.read_text().splitlines()
        b64 = [l for l in calls if l.startswith("base64 -w 4")]
        self.assertEqual(len(b64), 1, b64)
        self.assertEqual(list(Path(self.restricted).glob(".adgod-selection.*")), [])


    def test_round219_trash_move_batch_reuses_append_fds_and_single_writes(self):
        import base64 as _b64
        self.write_cfg("config.md", "回收站=1\n")
        script = self.export("script", "trash1")
        self.assertIn('exec 7>> "$adgod_tb.in"; exec 8>> "$adgod_tb.mk"; adgod_batch_on=1;', script)
        self.assertNotIn("%s%*s", script)
        self.assertIn('printf "%s$adgod_tbnu" "$adgod_tbd" >&7 2>/dev/null', script)
        self.assertIn('printf "%s$adgod_tbnu" "$f" >&7 2>/dev/null', script)
        self.assertIn(">&7 2>/dev/null || { adgod_batch_on=0; break; };", script)
        self.assertIn(">&8 2>/dev/null || adgod_batch_on=0;", script)
        self.assertIn(">&8 2>/dev/null || { adgod_batch_on=0; break; };", script)
        self.assertIn("done; exec 7>&- 8>&-; if [ \"$adgod_batch_on\" = 1 ];", script)
        self.assertNotIn('>> "$adgod_tb.in" 2>/dev/null', script)
        self.assertNotIn('>> "$adgod_tb.mk" 2>/dev/null', script)
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        sources = set()
        for i in range(20):
            p = bulk / f"f{i}.tmp"
            p.write_bytes(b"q")
            sources.add(str(p))
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=21|0", result.stdout)
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 20, records)
        self.assertEqual({_b64.b64decode(l.split("\t")[2]).decode() for l in records}, sources)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round220_rm_list_delete_reuses_append_fds_for_batch_lists(self):
        # 第 391/429 轮：路径清单与数字元数据都不落临时文件，分别走 NUL 管道和 stdout 捕获。
        self.write_cfg("config.md", "回收站=0\n")
        script = self.export("script", "trash1")
        view = script.replace("'\\''", "'")
        self.assertIn('if adgod_meta=$(exec 6>&1; { trap', script)
        self.assertIn('if printf \'%s %s\\n\' "$adgod_idx" "$adgod_sz" >&6 2>/dev/null; then adgod_pc=$((adgod_pc+1));', view)
        self.assertIn('} | xargs -r -0 -n 256 rm -f -- >/dev/null 2>&1); then adgod_rrc=0;', script)
        self.assertIn("printf 'S %s %s\\n' \"$adgod_pc\" \"$adgod_pb\" >&6", view)
        self.assertIn('adgod_on=$((adgod_on+adgod_scount)); adgod_ob=$((adgod_ob+adgod_sbytes))', view)
        self.assertNotIn('adgod_pf=', script)
        self.assertNotIn('>> "$adgod_pf" 2>/dev/null', script)
        self.assertNotIn('meta.$$', script)
        self.assertNotIn('adgod_mf=', script)
        thumb = self.sd / ".thumbnails"
        thumb.mkdir()
        total = 0
        for i in range(70):
            size = i + 1
            (thumb / f"f{i}.tmp").write_bytes(b"x" * size)
            total += size
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=70|{total}", result.stdout)
        self.assertEqual(list(thumb.iterdir()), [])
        self.assertEqual([p.name for p in self.restricted.glob("meta.*")], [])


    def test_round221_rmdir_list_worker_reuses_append_fds_for_lists(self):
        # 第 390 轮：路径清单 rd.$$ 已流式管道化，保留 rdm.$$ 索引清单的单次追加 FD 与第二趟计数。
        script = self.export("script", "empty")
        self.assertIn('if : > "$adgod_rm" 2>/dev/null; then exec 7>> "$adgod_rm"; ', script)
        self.assertIn('"$adgod_idx" >&7 2>/dev/null; then printf', script)
        self.assertIn('} | xargs -r -0 -n 256 rmdir -- >/dev/null 2>&1; exec 7>&-; ', script)
        self.assertIn('rm -f "$adgod_rm" 2>/dev/null; ', script)
        self.assertNotIn("adgod_rd=", script)
        self.assertNotIn('>> "$adgod_rd" 2>/dev/null', script)
        self.assertNotIn('>> "$adgod_rm" 2>/dev/null', script)
        parent = self.sd / ".cache"
        dirs = []
        for i in range(20):
            d = parent / f"sub{i}"
            d.mkdir(parents=True)
            dirs.append(d)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=20|0", result.stdout)
        for d in dirs:
            self.assertFalse(d.exists())


    def test_round223_mv_list_worker_reuses_append_fd_for_fast_list(self):
        # 第 392 轮：快速移动候选改为流式管道入 xargs，不再写 mvfast.$$ 临时清单或计数文件。
        src = self.sd / "Download" / "src"
        dst = self.sd / "Download" / "dst"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        for i in range(20):
            (src / f"f{i:02d}.txt").write_text(f"v{i}")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src|/storage/emulated/0/Download/dst\n")
        script = self.export("script", "guilei")
        self.assertIn("adgod_fc_out=$( { trap '' PIPE; for f in \"$@\"; do ",
                      script.replace("'\\''", "'"))
        self.assertIn('} | xargs -r -0 -n 256 sh -c ', script)
        self.assertIn('for adgod_fx in $adgod_fc_out; do ', script)
        self.assertNotIn('mvfast.$$', script)
        self.assertNotIn('adgod_fast.c', script)
        bindir, log = self.wrappers("mv")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=20|0", result.stdout)
        self.assertEqual(list(src.iterdir()), [])
        self.assertEqual(len(list(dst.iterdir())), 20)
        mv_calls = [l for l in log.read_text().splitlines() if l.startswith("mv ")]
        self.assertEqual(len(mv_calls), 1, mv_calls)


    def test_round224_delete_selected_writes_stat_list_in_one_printf(self):
        download = self.sd / "Download"
        download.mkdir()
        names = ["a.apk", "空格 名.apk", "c.apk"]
        device_paths = []
        total = 0
        for i, name in enumerate(names):
            (download / name).write_bytes(b"a" * (i + 1))
            total += i + 1
            device_paths.append("/storage/emulated/0/Download/" + name)
        script = self.export("delete", "apkclean", *device_paths)
        self.assertNotIn('>> "$adgod_sfile"', script)
        self.assertIn("printf '%s\\000' '/storage/emulated/0/Download/a.apk' "
                      "'/storage/emulated/0/Download/空格 名.apk' '/storage/emulated/0/Download/c.apk' "
                      "> \"$adgod_sfile\" 2>/dev/null || adgod_sn=0;", script)
        script = self.sandbox(script)
        for name, dev in zip(names, device_paths):
            script = script.replace(base64.b64encode(dev.encode()).decode(),
                                    base64.b64encode(str(download / name).encode()).decode())
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=3|{total}", result.stdout)
        for name in names:
            self.assertFalse((download / name).exists())


    def test_round226_delete_selected_trash_reuses_append_fd_for_dest_preencode(self):
        import shlex
        import shutil
        self.write_cfg("config.md", "回收站=1\n")
        download = self.sd / "Download"
        download.mkdir()
        names = ["pkg0.apk", "中文 名.apk", "n2.apk", "n3.apk"]
        device_paths = []
        for name in names:
            (download / name).write_bytes(b"apk")
            device_paths.append("/storage/emulated/0/Download/" + name)
        bindir, log = self.wrappers("base64", "date", "flock")
        real_base64 = shutil.which("base64")
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh" + chr(10) +
            f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(log))}" + chr(10) +
            f"exec {shlex.quote(real_base64)} \"$@\"" + chr(10))
        wrapper.chmod(0o755)
        script = self.export("delete", "apkclean", *device_paths)
        self.assertIn('if : > "$adgod_din" 2>/dev/null; then exec 6>> "$adgod_din";', script)
        self.assertNotIn("%s%*s", script)
        self.assertIn('printf "%s$adgod_tbnu" "$adgod_tbd" >&6 2>/dev/null', script)
        self.assertIn(">&6 2>/dev/null || { adgod_dprep=0; break; }; done; exec 6>&-;", script)
        self.assertNotIn('>> "$adgod_din" 2>/dev/null', script)
        self.assertNotIn('if [ "$adgod_tbpad" -gt 0 ]; then printf', script)
        script = self.sandbox(script)
        for name, dev in zip(names, device_paths):
            old = base64.b64encode(dev.encode()).decode()
            new = base64.b64encode(str(download / name).encode()).decode()
            script = script.replace(old, new)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|0", result.stdout)
        trash = self.sd / ".adgod-trash"
        self.assertEqual(len([p for p in trash.iterdir() if p.is_file()]), 4)
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        decoded = {base64.b64decode(l.split("\t")[2]).decode() for l in records}
        self.assertEqual(decoded, {str(download / n) for n in names})
        w4 = [l for l in log.read_text().splitlines() if l == "base64 -w 4"]
        self.assertEqual(len(w4), 2, w4)


    def test_round227_delete_selected_uses_per_entry_record_vars(self):
        download = self.sd / "Download"
        download.mkdir()
        names = ["a.apk", "空格 名.apk", "c.apk", "d.apk", "e.apk", "f.apk"]
        device_paths = []
        total = 0
        for i, name in enumerate(names):
            (download / name).write_bytes(b"a" * (i + 2))
            total += i + 2
            device_paths.append("/storage/emulated/0/Download/" + name)
        script = self.export("delete", "apkclean", *device_paths)
        self.assertIn("adgod_del_item() {", script)
        self.assertIn("adgod_ereal=$adgod_root_real_0", script)
        self.assertIn("printf '%s\\t%s\\t%s\\n' \"$e\" \"$sz\" \"$adgod_name\" >&3", script)
        self.assertNotIn("adgod_rmrec", script)
        script = self.sandbox(script)
        for name, dev in zip(names, device_paths):
            script = script.replace(base64.b64encode(dev.encode()).decode(),
                                    base64.b64encode(str(download / name).encode()).decode())
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=6|{total}", result.stdout)
        for name in names:
            self.assertFalse((download / name).exists())


    def test_round228_pair_b64_merges_padding_and_second_path_write(self):
        self.write_cfg("config.md", "回收站=1\n")
        # 第 281 轮起回收站核心函数写入单引号库串（' 转义为 '\''），静态断言前还原。
        script = self.export("script", "trash1")
        view = script.replace("'\\''", "'")
        self.assertIn("adgod_pfmt='%s%s'", view)
        self.assertIn("adgod_pfmt='%s\\000%s'", view)
        self.assertIn("adgod_pfmt='%s\\000\\000%s'", view)
        self.assertIn('printf "$adgod_pfmt" "$adgod_pa" "$adgod_pb" | base64 -w 0 2>/dev/null', view)
        self.assertNotIn("adgod_pin", view)
        self.assertNotIn("adgod_pout", view)
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        names = ["a.tmp", "ab.tmp", "abc.tmp"]
        for name in names:
            (bulk / name).write_bytes(b"pair")
        bindir, log = self.wrappers("flock", "base64", "mktemp", "date")
        import shlex
        import shutil
        real_base64 = shutil.which("base64")
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh" + chr(10) +
            f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(log))}" + chr(10) +
            "for a do [ \"$a\" = 4 ] && exit 1; done" + chr(10) +
            f"exec {shlex.quote(real_base64)} \"$@\"" + chr(10))
        wrapper.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|0", result.stdout)
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 3, records)
        decoded = {base64.b64decode(l.split("\t")[2]).decode() for l in records}
        self.assertEqual(decoded, {str(bulk / n) for n in names})
        w0 = [l for l in log.read_text().splitlines() if l.startswith("base64 -w 0")]
        self.assertGreaterEqual(len(w0), 3, w0)
        restore = self.run_script(self.export("trashrestore"), bindir)
        self.assertEqual(restore.returncode, 0, restore.stderr)
        for name in names:
            self.assertEqual((bulk / name).read_bytes(), b"pair")


    def test_round229_corpse_scans_reuse_append_fd_for_found_lists(self):
        bindir, log = self._corpse_fixture()
        script = self.export("script", "corpse")
        scanlist = self.export("scanlist", "corpse")
        self.assertIn('exec 6>> "$T/found";', script)
        self.assertIn('printf \'%s\\n\' "$d" >&6 || exit 1; adgod_nf=$((adgod_nf+1)); done; done; exec 6>&-;', script)
        self.assertNotIn('>> "$T/found" ||', script)
        self.assertNotIn('$T/dirs', scanlist)
        self.assertIn('printf \'%s\\n\' "$f" || { : > "$T/ff"; exit 1; }; done; done; } | ', scanlist)
        self.assertIn('[ ! -e "$T/ff" ]||exit 1; ', scanlist)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("疑似残留 3 处", result.stdout)
        result = self.run_script(scanlist, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        expected = {str(self.sd / "Android" / "data" / n)
                    for n in ("com.stale.one", "com.stale.two", "a.b")}
        self.assertEqual(self.parse_scan_items(result.stdout), expected)


    def test_round230_whitelist_lowercases_directories_once_per_directory(self):
        self.write_cfg("config.md", "回收站=0\n")
        self.write_cfg("whitelist.md",
                       "/storage/emulated/0/Keep\n"
                       "/storage/emulated/0/.thumbnails/Bulk/Keep.TMP\n")
        bulk = self.sd / ".thumbnails" / "Bulk"
        bulk.mkdir(parents=True)
        total = 0
        for i in range(60):
            size = (i % 7) + 1
            (bulk / f"f{i}.tmp").write_bytes(b"x" * size)
            total += size
        keep = bulk / "keep.tmp"
        keep.write_bytes(b"k")
        script = self.export("script", "trash1")
        self.assertIn("adgod_fpd", script)
        self.assertIn("ADGOD_WDIRL_LC", script)
        self.assertIn('adgod_fp="$adgod_fpd/$adgod_fbn"', script)
        bindir, log = self.wrappers("tr")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=60|{total}", result.stdout)
        self.assertTrue(keep.exists())
        tr_calls = [l for l in log.read_text().splitlines() if l.startswith("tr ")]
        self.assertGreaterEqual(len(tr_calls), 1, tr_calls)
        self.assertLessEqual(len(tr_calls), 8, tr_calls)


    def test_round231_whitelist_caches_lowercase_real_directory(self):
        script = self.export("script", "trash1")
        # 第 287 轮：白名单守卫改为 $T/wl.lib 里的 adgod_skipf 函数（return 0 = 跳过文件）。
        start = 'adgod_skipf() { '
        end = '[ "$adgod_ws" = 1 ] && return 0; fi; '
        i = script.index(start)
        j = script.index(end, i) + len(end)
        snippet = script[i:j].replace("'\\''", "'")
        self.assertIn("ADGOD_WDIR_REAL_LC", snippet)
        self.assertIn("adgod_fcl", snippet)
        self.assertIn('elif [ -n "$adgod_fcl" ]; then adgod_fc=$adgod_fcl;', snippet)
        real = self.sd / "RealDir"
        real.mkdir()
        link = self.sd / "linkdir"
        link.symlink_to(real)
        names = ["file1.tmp", "file2.tmp", "file3.tmp"]
        for name in names:
            (real / name).write_bytes(b"w")
        wl = self.root / "wl.txt"
        wl_text = "".join(str(real / n).lower() + "\n" for n in names)
        wl.write_text(wl_text)
        wn = self.root / "wl.norm.txt"
        wn.write_text(wl_text)
        paths = [str(link / n) for n in names]
        harness = (
            "ADGOD_LF='" + chr(10) + "'\n"
            f"ADGOD_WHITE_LIST={wl}\n"
            f"ADGOD_WHITE_NORM={wn}\n"
            "adgod_wmode=''; adgod_wvar=''\n"
            # 第 287 轮：snippet 是 adgod_skipf 函数体，补上结尾并像 worker 一样调用。
            + snippet + "return 1; };\n"
            "for f in " + " ".join("'" + p + "'" for p in paths) + "; do\n"
            "adgod_skipf && continue\n"
            "echo \"ALLOW:$f\"\n"
            "done\n"
        )
        bindir, log = self.wrappers("tr")
        result = self.run_script(harness, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "", result.stdout)
        tr_calls = [l for l in log.read_text().splitlines() if l.startswith("tr ")]
        self.assertEqual(len(tr_calls), 1, tr_calls)


    def test_round233_delete_selected_reuses_append_fd_for_rm_list(self):
        download = self.sd / "Download"
        download.mkdir()
        names = ["a.apk", "空格 名.apk", "c.apk", "d.apk", "e.apk", "f.apk"]
        device_paths = []
        total = 0
        for i, name in enumerate(names):
            (download / name).write_bytes(b"a" * (i + 2))
            total += i + 2
            device_paths.append("/storage/emulated/0/Download/" + name)
        script = self.export("delete", "apkclean", *device_paths)
        self.assertIn('if : > "$adgod_rmfile" 2>/dev/null; then exec 6>> "$adgod_rmfile"; adgod_rmb=1; fi;', script)
        # 第 277 轮把未使用的 adgod_mv_list 从勾选删除脚本剪掉后，这里改断言真正
        # 的勾选删除 FD 6 写入语句（旧断言误命中 mv_list worker 的同名片段）。
        self.assertIn('printf \'%s\\000\' "$f" >&6 2>/dev/null && printf', script)
        self.assertIn('if [ "$adgod_rmb" = 1 ]; then exec 3>&-; exec 6>&-; fi;', script)
        self.assertNotIn('>> "$adgod_rmfile" 2>/dev/null', script)
        script = self.sandbox(script)
        for name, dev in zip(names, device_paths):
            script = script.replace(base64.b64encode(dev.encode()).decode(),
                                    base64.b64encode(str(download / name).encode()).decode())
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=6|{total}", result.stdout)
        for name in names:
            self.assertFalse((download / name).exists())


    def test_round234_hash_shards_reuse_append_fd_for_hashed_outputs(self):
        report = self.export("script", "dupscan")
        scan = self.export("scanlist", "dupscan")
        for script in (report, scan):
            self.assertIn('exec 6>> "$T/hashed.$k" || exit 1;', script)
            self.assertIn("done < \"$T/cand.$k\"; exec 6>&-; exit 0 )", script)
            self.assertIn(">&6 || exit 1;", script)
            self.assertEqual(script.count('>> "$T/hashed.$k"'), 1, script)
        expected = self.make_duplicate_tree(include_newline=False)
        result = self.run_script(scan)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        items = self.parse_scan_items(result.stdout)
        self.assertEqual(len(items), 4, items)
        self.assertTrue(items.issubset(expected), items - expected)


    def test_round235_storage_scan_reuses_append_fds_for_sizes_and_fail(self):
        script = self.export("script", "storage")
        self.assertIn('exec 6>> "$T/sizes"; exec 7>> "$T/fail"', script)
        self.assertIn('printf \'%s\\t%s\\t%s\\n\' "$sz" "$ADGOD_STORAGE_ENC" "$adgod_tag" >&6; then', script)
        self.assertIn('printf \'%s\\n\' "$adgod_reason" >&7', script)
        self.assertIn('printf \'%s\' "$d" > "$T/failp.$adgod_failed"', script)
        self.assertIn('f=dir "/failp." FNR', script)
        self.assertIn("done\nexec 6>&- 7>&-", script)
        self.assertEqual(script.count('>> "$T/sizes"'), 1, script)
        self.assertEqual(script.count('>> "$T/fail"'), 1, script)
        for name, size in (("Alpha", 10), ("Beta", 30)):
            d = self.sd / name
            d.mkdir()
            (d / "f.bin").write_bytes(b"x" * size)
        locked = self.sd / "Locked"
        locked.mkdir()
        import shlex
        import shutil
        bindir, log = self.wrappers("du")
        real_du = shutil.which("du")
        wrapper = bindir / "du"
        wrapper.write_text(
            "#!/bin/sh" + chr(10) +
            f"printf 'du %s\\n' \"$*\" >> {shlex.quote(str(log))}" + chr(10) +
            "for a do case \"$a\" in */Locked) exit 1;; esac; done" + chr(10) +
            f"exec {shlex.quote(real_du)} \"$@\"" + chr(10))
        wrapper.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("部分结果", result.stdout)
        self.assertIn("未完成路径及原因", result.stdout)
        self.assertIn("Locked", result.stdout)
        self.assertIn("STAT=0|0", result.stdout)


    def test_round236_whitelist_prepare_writes_files_with_one_printf_and_fd(self):
        self.write_cfg("config.md", "回收站=0\n")
        self.write_cfg("whitelist.md",
                       "/storage/emulated/0/Keep\n"
                       "/storage/emulated/0/.thumbnails/Bulk/Keep.TMP\n")
        script = self.export("script", "trash1")
        self.assertIn("printf '%s\\n' '/storage/emulated/0/Keep' "
                      "'/storage/emulated/0/.thumbnails/Bulk/Keep.TMP' > \"$T/white\";", script)
        self.assertNotIn('>> "$T/white";', script)
        self.assertIn('exec 6>> "$T/white.lc"; while IFS= read -r adgod_w;', script)
        self.assertIn('printf "%s\\n" "$adgod_wl" >&6;', script)
        self.assertIn('printf "%s\\n" "$adgod_wc" >&6; done < "$T/white"; exec 6>&-;', script)
        self.assertEqual(script.count('>> "$T/white.lc"'), 1, script)
        bulk = self.sd / ".thumbnails" / "Bulk"
        bulk.mkdir(parents=True)
        keep = bulk / "keep.tmp"
        keep.write_bytes(b"k")
        gone = bulk / "gone.tmp"
        gone.write_bytes(b"g")
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|1", result.stdout)
        self.assertTrue(keep.exists())
        self.assertFalse(gone.exists())


    def test_round237_trash_index_append_reuses_fd_and_reopens_after_rollback(self):
        import shlex
        import shutil
        self.write_cfg("config.md", "回收站=1\n")
        script = self.export("script", "trash1")
        self.assertIn('adgod_index_append_open() { if [ "${ADGOD_IDX_WFD:-0}" = 1 ]; then return 0; fi; exec 3>> "$ADGOD_INDEX_FILE" || return 1; ADGOD_IDX_WFD=1; }', script)
        self.assertIn('adgod_index_append_close() { if [ "${ADGOD_IDX_WFD:-0}" = 1 ]; then exec 3>&-; ADGOD_IDX_WFD=0; fi; }', script)
        self.assertIn("adgod_index_drop_and_reopen_locked", script)
        self.assertIn("adgod_index_append_open || { adgod_unlock_index; exit 1; }; adgod_on=0", script)
        self.assertIn("adgod_index_append_close; adgod_unlock_index", script)
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        for name in ("bad.tmp", "a.tmp", "c.tmp"):
            (bulk / name).write_bytes(b"x")
        bindir, log = self.wrappers("base64", "flock", "mktemp", "date", "mv")
        real_mv = shutil.which("mv")
        wrapper = bindir / "mv"
        wrapper.write_text(
            "#!/bin/sh" + chr(10) +
            f"printf 'mv %s\\n' \"$*\" >> {shlex.quote(str(log))}" + chr(10) +
            "for a do case \"$a\" in */bad.tmp) exit 1;; esac; done" + chr(10) +
            f"exec {shlex.quote(real_mv)} \"$@\"" + chr(10))
        wrapper.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((bulk / "bad.tmp").exists())
        self.assertFalse((bulk / "a.tmp").exists())
        self.assertFalse((bulk / "c.tmp").exists())
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        decoded = {base64.b64decode(l.split("\t")[2]).decode() for l in records}
        self.assertEqual(decoded, {str(bulk / "a.tmp"), str(bulk / "c.tmp")})
        self.assertEqual(len(records), 2, records)


    def test_round238_index_drop_record_rewrite_reuses_append_fd(self):
        import shlex
        import shutil
        from test_common import record
        self.write_cfg("config.md", "回收站=1\n")
        script = self.export("script", "trash1")
        view = script.replace("'\\''", "'")
        self.assertIn('exec 4>> "$adgod_drop_tmp" || { rm -f "$adgod_drop_tmp"; return 1; }', view)
        self.assertIn('printf \'%s\\n\' "$adgod_raw" >&4 || { exec 4>&-; rm -f "$adgod_drop_tmp"; return 1; }; fi', view)
        self.assertIn("done < \"$ADGOD_INDEX_FILE\"\n    exec 4>&-\n", view)
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        existing = []
        for i in range(3):
            dest = trash / f"old-{i}"
            dest.write_bytes(b"o")
            existing.append(record(dest, self.sd / f"old-orig-{i}.txt"))
        index = self.index_dir / "index.tsv"
        index.write_text("".join(existing), encoding="utf-8")
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        (bulk / "bad.tmp").write_bytes(b"x")
        bindir, log = self.wrappers("base64", "flock", "mktemp", "date", "mv")
        real_mv = shutil.which("mv")
        wrapper = bindir / "mv"
        wrapper.write_text(
            "#!/bin/sh" + chr(10) +
            f"printf 'mv %s\\n' \"$*\" >> {shlex.quote(str(log))}" + chr(10) +
            "for a do case \"$a\" in */bad.tmp) exit 1;; esac; done" + chr(10) +
            f"exec {shlex.quote(real_mv)} \"$@\"" + chr(10))
        wrapper.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((bulk / "bad.tmp").exists())
        lines = [l for l in index.read_text(encoding="utf-8").splitlines()
                 if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(lines, [r.rstrip("\n") for r in existing])


    def test_round239_selection_worker_reuses_append_fd_for_bare_records(self):
        import shlex
        import shutil
        download = self.sd / "Download"
        download.mkdir()
        names = set()
        for i in range(70):
            p = download / f"bare{i:02d}.apk"
            p.write_bytes(b"b" * (i + 1))
            names.add(str(p))
        script = self.export("scanlist", "apkclean")
        self.assertIn("adgod_rec_fd=0;", script)
        self.assertIn('if : > "$adgod_rec_bare" 2>/dev/null && exec 7>> "$adgod_rec_bare"; then adgod_rec_fd=1; else adgod_rec_bok=0; fi;', script)
        self.assertIn('"$adgod_record" >&7 2>/dev/null; then adgod_rec_n=$((adgod_rec_n+1));', script)
        self.assertIn('if [ "$adgod_rec_fd" = 1 ]; then exec 7>&-; adgod_rec_fd=0; fi;', script)
        bindir, log = self.wrappers("stat", "find")
        real_find = shutil.which("find")
        wrapper = bindir / "find"
        wrapper.write_text(
            "#!/bin/sh" + chr(10) +
            f"printf 'find %s\\n' \"$*\" >> {shlex.quote(str(log))}" + chr(10) +
            "for a do [ \"$a\" != \"-printf\" ] || exit 1; done" + chr(10) +
            f"exec {shlex.quote(real_find)} \"$@\"" + chr(10))
        wrapper.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        self.assertEqual(self.parse_scan_items(result.stdout), names)
        stat_calls = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        self.assertEqual(len(stat_calls), 1, stat_calls)


    def test_round240_b64_output_single_read_when_nowrap(self):
        self.write_cfg("config.md", "回收站=1\n")
        trash_script = self.export("script", "trash1")
        tview = trash_script.replace("'\\''", "'")
        self.assertIn('adgod_encoded=$(printf', tview)
        self.assertIn('while IFS= read -r adgod_ln || [ -n "$adgod_ln" ]; do adgod_ln=${adgod_ln%"$ADGOD_CR"}; adgod_encoded="$adgod_encoded$adgod_ln"; done <<EOF', tview)
        self.assertIn('adgod_ps=$(printf "$adgod_pfmt" "$adgod_pa" "$adgod_pb" | base64 -w 0 2>/dev/null)', tview)
        self.assertIn('while IFS= read -r adgod_pln || [ -n "$adgod_pln" ]; do adgod_pln=${adgod_pln%"$ADGOD_CR"}; adgod_ps="$adgod_ps$adgod_pln"; done <<EOF', tview)
        scan_script = self.export("scanlist", "apkclean")
        # 第 282 轮起勾选协议函数写入单引号库串，静态断言前还原。
        sview = scan_script.replace("'\\''", "'")
        self.assertIn('while IFS= read -r adgod_sln || [ -n "$adgod_sln" ]; do adgod_sln=${adgod_sln%"$ADGOD_CR"}; adgod_encoded="$adgod_encoded$adgod_sln"; done <<EOF', sview)
        download = self.sd / "Download"
        download.mkdir()
        names = set()
        for i in range(3):
            p = download / f"r{i}.apk"
            p.write_bytes(b"x" * (i + 1))
            names.add(str(p))
        result = self.run_script(scan_script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        self.assertEqual(self.parse_scan_items(result.stdout), names)


    def test_round241_large_line_counts_use_single_wc(self):
        from test_common import record
        helper = ('adgod_line_count() { adgod_lc_n=$(wc -l < "$1" 2>/dev/null); '
                  'adgod_lc_n=${adgod_lc_n##*[!0-9]}; case "$adgod_lc_n" in \'\'|*[!0-9]*) adgod_lc_n=0;; esac; '
                  'ADGOD_LINE_COUNT=$adgod_lc_n; };')
        # 静态断言：辅助函数与各调用点，旧逐行计数循环已移除
        corpse_script = self.export("script", "corpse")
        self.assertIn(helper, corpse_script)
        # 第 360 轮：found 计数改为写入时自增，mt/szs 仍用单次 wc。
        self.assertIn('adgod_nf=$((adgod_nf+1))', corpse_script)
        self.assertNotIn('adgod_line_count "$T/found"', corpse_script)
        for needle in (
            'adgod_line_count "$T/mt"; adgod_nm=$ADGOD_LINE_COUNT;',
            'adgod_line_count "$T/szs"; adgod_ns=$ADGOD_LINE_COUNT;',
        ):
            self.assertIn(needle, corpse_script)
        for old in ('adgod_nm=$((adgod_nm+1))', 'adgod_ns=$((adgod_ns+1))'):
            self.assertNotIn(old, corpse_script)
        self.write_cfg("config.md", "回收站=1\n")
        trash_script = self.export("script", "trash1")
        tview = trash_script.replace("'\\''", "'")
        # 第 400 轮：移动批编码 raw 行数改为 here-doc shell 计数，不再调用 adgod_line_count "$adgod_tb.raw"。
        self.assertIn(helper, tview)
        self.assertNotIn('adgod_line_count "$adgod_tb.raw"', tview)
        self.assertIn('adgod_tb_raw=$(base64 -w 4 < "$adgod_tb.in" 2>/dev/null)', tview)
        self.assertIn('while IFS= read -r adgod_tbrl || [ -n "$adgod_tbrl" ]; do adgod_tbln=$((adgod_tbln+1)); done <<EOF', tview)
        # 移动路径只带核心函数：$adgod_pw 计数属于 consume（恢复/清空脚本）。
        self.assertNotIn('adgod_line_count "$adgod_pw.m"', trash_script)
        trash_empty = self.export("trashempty")
        # 第 409 轮：purge.m 行数不再用 wc -l，改为写入时自增 adgod_pn（快路径 awk 计数/回退分支）。
        self.assertNotIn('adgod_line_count "$adgod_pw.m"', trash_empty)
        self.assertIn('adgod_keep=0; adgod_pn=$((adgod_pn+1))', trash_empty)
        self.assertIn('END { if (nr != need) exit 3; print fi "|" nr "|" mc }', trash_empty)
        # 第 404 轮：去掉 .purge.s 临时文件，du 输出变量化并用 here-doc 计数。
        self.assertNotIn('adgod_pw.s', trash_empty)
        self.assertNotIn('.work.$$.purge.s', trash_empty)
        self.assertIn('adgod_ps_raw=$(xargs -0 -n 256 du -sb < "$adgod_pw.d" 2>/dev/null)', trash_empty)
        # 第 443 轮：du 行数改由 purge 汇总 awk 读 sfile 时校验（ns != need exit 3），
        # 壳不再用逐行计数循环统计 adgod_psn。
        self.assertIn('if (ns != need + 0) exit 3', trash_empty)
        self.assertNotIn('adgod_psn=$((adgod_psn+1))', trash_empty)
        for old in ('adgod_pn=$((adgod_pn+1))', 'adgod_psn=$((adgod_psn+1))'):
            self.assertNotIn(old, trash_script)
        trash_list = self.export("trashlist")
        # 第 341 轮：行数比对并入最终格式 awk，打印/回退都不再调用 adgod_line_count / wc -l。
        self.assertNotIn(helper, trash_list)
        # 第 416 轮：状态 awk 直接 stdout 输出元数据行 + 计数，格式 awk 经 FD3 heredoc 读 meta。
        self.assertNotIn('.work.$$.tl.m', trash_list)
        self.assertIn('print (f[2] "\\t" f[3]); c++', trash_list)
        self.assertIn('print c+0 }', trash_list)
        self.assertNotIn('$adgod_tl.n', trash_list)
        self.assertIn('adgod_tl_fmt() { awk -F"$ADGOD_TAB" -v nrec="$1" -v mf="/proc/self/fd/3"', trash_list)
        self.assertIn('if (nrec > 0 && ns != nrec) exit 3', trash_list)
        self.assertIn('adgod_tl_fmt "$adgod_tn" 3<<EOF', trash_list)
        self.assertIn('if [ "$adgod_frc" = 3 ]; then xargs -0 -n 256 sh -c ', trash_list)
        self.assertIn('adgod_tl_fmt 0 3<<EOF', trash_list)
        self.assertNotIn('adgod_line_count', trash_list)
        for old in ('adgod_tn=$((adgod_tn+1))', 'adgod_tsn=$((adgod_tsn+1))'):
            self.assertNotIn(old, trash_list)

        # 回收站列表 70 项：wc -l 只调用于两个列表，输出与体积不变
        self.write_cfg("config.md", "回收站=1\n")
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        records = []
        expected = []
        for i in range(70):
            dest = trash / f"obj{i}"
            dest.write_bytes(b"x" * (i + 1))
            orig = self.sd / f"orig-{i}.txt"
            records.append(record(dest, orig))
            expected.append((str(dest), i + 1))
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        bindir, log = self.wrappers("wc")
        log.write_text("")
        result = self.run_script(trash_list, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in items]
        self.assertEqual(decoded, expected)
        wc_l = [l for l in log.read_text().splitlines() if l.startswith("wc -l")]
        # 第 335 轮：.tl.m 行数由 awk/回退循环写入 .tl.n；第 341 轮 .tl.s 行数也并入格式 awk，wc -l 归零。
        self.assertEqual(len(wc_l), 0, wc_l)

        # 非回收站勾选删除：stat 行数用 wc -l，字节统计与删除结果不变
        self.write_cfg("config.md", "回收站=0\n")
        download = self.sd / "Download"
        download.mkdir()
        device_paths = []
        total = 0
        for i in range(5):
            p = download / f"d{i}.apk"
            p.write_bytes(b"z" * (i + 1))
            total += i + 1
            device_paths.append(f"/storage/emulated/0/Download/d{i}.apk")
        bindir, log = self.wrappers("wc")
        log.write_text("")
        script = self.export("delete", "apkclean", *device_paths)
        script = self.sandbox(script)
        for i, dev in enumerate(device_paths):
            old = base64.b64encode(dev.encode()).decode()
            new = base64.b64encode(str(download / f"d{i}.apk").encode()).decode()
            script = script.replace(old, new)
        # 第 411 轮：非回收站勾选删除统计输出变量化 + here-doc 计数/FD7，rmres/meta 行数也改跟踪。
        self.assertNotIn('adgod_sout', script)
        self.assertNotIn('stats.out', script)
        self.assertIn('adgod_sraw=$(xargs -0 -n 256 stat -c %s -- < "$adgod_sfile" 2>/dev/null)', script)
        self.assertIn('while IFS= read -r adgod_srl || [ -n "$adgod_srl" ]; do adgod_sl=$((adgod_sl+1)); done <<EOF', script)
        self.assertIn('then exec 7<<EOF', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=5|{total}", result.stdout)
        self.assertFalse(any(download.glob("d*.apk")))
        wc_l = [l for l in log.read_text().splitlines() if l.startswith("wc -l")]
        self.assertEqual(len(wc_l), 0, wc_l)

        # 回收站勾选删除：第 410 轮起 dest 编码输出变量化 + here-doc 计数，不再写 dest.raw/wc。
        self.write_cfg("config.md", "回收站=1\n")
        (self.index_dir / "index.tsv").write_text("", encoding="utf-8")
        download2 = self.sd / "Download" / "trashsel"
        download2.mkdir(parents=True)
        records2 = []
        trash_dev_paths = []
        for i in range(4):
            p = download2 / f"t{i}.apk"
            p.write_bytes(b"t" * (i + 2))
            records2.append(str(p))
            trash_dev_paths.append(f"/storage/emulated/0/Download/trashsel/t{i}.apk")
        bindir, log = self.wrappers("base64", "flock", "date", "mv", "wc")
        log.write_text("")
        script = self.export("delete", "apkclean", *trash_dev_paths)
        script = self.sandbox(script)
        for i, dev in enumerate(trash_dev_paths):
            old = base64.b64encode(dev.encode()).decode()
            new = base64.b64encode(str(download2 / f"t{i}.apk").encode()).decode()
            script = script.replace(old, new)
        self.assertNotIn('dest.raw', script)
        self.assertNotIn('adgod_line_count "$adgod_draw"', script)
        self.assertIn('adgod_draw=$(base64 -w 4 < "$adgod_din" 2>/dev/null)', script)
        self.assertIn('while IFS= read -r adgod_drl || [ -n "$adgod_drl" ]; do adgod_ln=$((adgod_ln+1)); done <<EOF', script)
        self.assertIn('then exec 5<<EOF', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|0", result.stdout)
        lines = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                 if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(lines), 4, lines)
        wc_l = [l for l in log.read_text().splitlines() if l.startswith("wc -l")]
        self.assertEqual(len(wc_l), 0, wc_l)

        # 残留报告：第 360 轮起 found 写入时自增，只有 mt/szs 行数用 wc -l（2 次），统计与体积输出不变
        bindir, log = self._corpse_fixture()
        self.wrappers("wc")
        log.write_text("")
        result = self.run_script(self.export("script", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("疑似残留 3 处", result.stdout)
        self.assertIn("大小未知 0 处", result.stdout)
        wc_l = [l for l in log.read_text().splitlines() if l.startswith("wc -l")]
        self.assertEqual(len(wc_l), 2, wc_l)


    def test_round242_selection_allowed_lookup_uses_single_awk_pass(self):
        download = self.sd / "Download"
        download.mkdir()
        device_paths = []
        total = 0
        for i in range(150):
            p = download / f"sel{i}.apk"
            p.write_bytes(b"q" * (i % 7 + 1))
            total += i % 7 + 1
            device_paths.append(f"/storage/emulated/0/Download/sel{i}.apk")
        missing = [f"/storage/emulated/0/Download/miss{i}.apk" for i in range(5)]
        bindir, log = self.wrappers("grep", "awk")
        log.write_text("")
        script = self.export("delete", "apkclean", *(device_paths + missing))
        script = self.sandbox(script)
        for i, dev in enumerate(device_paths):
            old = base64.b64encode(dev.encode()).decode()
            new = base64.b64encode(str(download / f"sel{i}.apk").encode()).decode()
            script = script.replace(old, new)
        self.assertNotIn("adgod_allowed", script)
        self.assertNotIn('grep -Fxq "$e"', script)
        self.assertIn('adgod_hit=0; IFS= read -r adgod_hit <&4 || adgod_hit=0;', script)
        self.assertIn("FILENAME==ARGV[1]{a[$0]=1;next}{print (($0 in a)?1:0)}", script)
        self.assertIn('exec 4< "$ADGOD_SELECTION_DIR/hits" || exit 1;', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=150|{total}", result.stdout)
        self.assertEqual(result.stdout.count("已删除 "), 150, result.stdout[-400:])
        self.assertFalse(any(download.glob("sel*.apk")))
        calls = log.read_text().splitlines()
        greps = [l for l in calls if l.startswith("grep ")]
        self.assertEqual(len(greps), 1, greps)
        awks = [l for l in calls if l.startswith("awk ")]
        self.assertEqual(len(awks), 2, awks)

        # 小批量同样走单次 awk：2 个候选删除，1 个非候选跳过
        small = self.sd / "Download" / "small"
        small.mkdir()
        a = small / "a.apk"
        b = small / "b.apk"
        c = small / "c.txt"
        for p in (a, b, c):
            p.write_bytes(b"s")
        devs = ["/storage/emulated/0/Download/small/a.apk",
                "/storage/emulated/0/Download/small/b.apk",
                "/storage/emulated/0/Download/small/c.txt"]
        bindir2, log2 = self.wrappers("grep", "awk")
        log2.write_text("")
        script2 = self.export("delete", "apkclean", *devs)
        script2 = self.sandbox(script2)
        for dev, actual in ((devs[0], a), (devs[1], b), (devs[2], c)):
            script2 = script2.replace(base64.b64encode(dev.encode()).decode(),
                                      base64.b64encode(str(actual).encode()).decode())
        result2 = self.run_script(script2, bindir2)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertIn("STAT=2|2", result2.stdout)
        self.assertFalse(a.exists())
        self.assertFalse(b.exists())
        self.assertTrue(c.exists())
        calls2 = log2.read_text().splitlines()
        self.assertEqual(len([l for l in calls2 if l.startswith("grep ")]), 1, calls2)
        self.assertEqual(len([l for l in calls2 if l.startswith("awk ")]), 2, calls2)


    def test_round243_delete_selected_function_driven_script_and_batch_verify(self):
        import shlex
        import shutil
        # 静态：逐项逻辑只生成一份函数体，脚本体积不随条目线性膨胀
        many = [f"/storage/emulated/0/Download/m{i}.apk" for i in range(200)]
        big_script = self.export("delete", "apkclean", *many)
        self.assertIn("adgod_del_item() {", big_script)
        self.assertIn("adgod_sname() {", big_script)
        self.assertNotIn("adgod_rmrec", big_script)
        self.assertLess(len(big_script), 170000, len(big_script))

        # 批量 rm 失败时，验证批次逐条补删并正确统计
        download = self.sd / "Download"
        download.mkdir()
        names = [f"r{i}.apk" for i in range(6)]
        device_paths = []
        total = 0
        for i, name in enumerate(names):
            (download / name).write_bytes(b"a" * (i + 2))
            total += i + 2
            device_paths.append("/storage/emulated/0/Download/" + name)
        bindir, log = self.wrappers("rm")
        real_rm = shutil.which("rm")
        wrapper = bindir / "rm"
        wrapper.write_text(
            "#!/bin/sh" + chr(10) +
            f"printf 'rm %s\\n' \"$*\" >> {shlex.quote(str(log))}" + chr(10) +
            "if [ \"$2\" = \"--\" ] && [ $# -gt 3 ]; then exit 1; fi" + chr(10) +
            f"exec {shlex.quote(real_rm)} \"$@\"" + chr(10))
        wrapper.chmod(0o755)
        log.write_text("")
        script = self.export("delete", "apkclean", *device_paths)
        script = self.sandbox(script)
        for name, dev in zip(names, device_paths):
            script = script.replace(base64.b64encode(dev.encode()).decode(),
                                    base64.b64encode(str(download / name).encode()).decode())
        self.assertNotIn("rmres", script)
        self.assertIn('adgod_rraw=$(xargs -0 -n 256 sh -c ', script)
        self.assertIn('then exec 7<<EOF', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=6|{total}", result.stdout)
        self.assertEqual(result.stdout.count("已删除 "), 6, result.stdout[-400:])
        self.assertFalse(any(download.glob("r*.apk")))

        # 校验批次 xargs 不可用时，逐条解码复核路径仍正确
        download2 = self.sd / "Download" / "fb"
        download2.mkdir(parents=True)
        names2 = [f"f{i}.apk" for i in range(4)]
        devs2 = []
        total2 = 0
        for i, name in enumerate(names2):
            (download2 / name).write_bytes(b"b" * (i + 3))
            total2 += i + 3
            devs2.append("/storage/emulated/0/Download/fb/" + name)
        bindir2, log2 = self.wrappers("xargs")
        real_xargs = shutil.which("xargs")
        xw = bindir2 / "xargs"
        xw.write_text(
            "#!/bin/sh" + chr(10) +
            f"printf 'xargs %s\\n' \"$*\" >> {shlex.quote(str(log2))}" + chr(10) +
            "for a do case \"$a\" in *adgod_rf*) exit 1;; esac; done" + chr(10) +
            f"exec {shlex.quote(real_xargs)} \"$@\"" + chr(10))
        xw.chmod(0o755)
        log2.write_text("")
        script2 = self.export("delete", "apkclean", *devs2)
        script2 = self.sandbox(script2)
        for name, dev in zip(names2, devs2):
            script2 = script2.replace(base64.b64encode(dev.encode()).decode(),
                                      base64.b64encode(str(download2 / name).encode()).decode())
        result2 = self.run_script(script2, bindir2)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertIn(f"STAT=4|{total2}", result2.stdout)
        self.assertEqual(result2.stdout.count("已删除 "), 4, result2.stdout[-400:])
        self.assertFalse(any(download2.glob("f*.apk")))


    def test_round244_xargs_batch_256_splits_large_lists(self):
        import shlex
        import shutil
        # 静态：主要列表处理 worker 使用 256 批量
        corpse = self.export("script", "corpse")
        self.assertIn("xargs -n 256 stat -c %y -- < \"$T/found\"", corpse)
        self.assertIn("xargs -n 256 timeout 30 du -sk < \"$T/found\"", corpse)
        scan = self.export("scanlist", "apkclean")
        self.assertIn("xargs -0 -n 256 sh -c", scan)
        self.assertNotIn("-n 64 ", scan)

        # 300 文件：estimate 分 256+44 两批 stat，实际删除同样两批
        cache = self.sd / ".thumbnails" / "cache"
        cache.mkdir(parents=True)
        total = 0
        for i in range(300):
            size = i % 37 + 1
            (cache / f"j{i}.tmp").write_bytes(b"x" * size)
            total += size
        bindir, log = self.wrappers("stat")
        log.write_text("")
        result = self.run_script(self.export("estimate", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=300|{total}", result.stdout)
        stats = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        self.assertEqual(len(stats), 2, [len(l.split()) for l in stats])

        bindir2, log2 = self.wrappers("rm")
        log2.write_text("")
        result2 = self.run_script(self.export("script", "trash1"), bindir2)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertIn(f"STAT=301|{total}", result2.stdout)
        self.assertFalse(cache.exists())
        rm_calls = [l for l in log2.read_text().splitlines() if l.startswith("rm -f -- ")]
        self.assertEqual(len(rm_calls), 2, [len(l.split()) for l in rm_calls])

        # 300 个 apk 勾选扫描：预编码也按 256 分两批
        download = self.sd / "Download"
        download.mkdir()
        for i in range(300):
            (download / f"s{i}.apk").write_bytes(b"a" * (i % 11 + 1))
        bindir3, log3 = self.wrappers("base64")
        log3.write_text("")
        scan_result = self.run_script(self.export("scanlist", "apkclean"), bindir3)
        self.assertEqual(scan_result.returncode, 0, scan_result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", scan_result.stdout)
        self.assertEqual(len(self.parse_scan_items(scan_result.stdout)), 300)
        w4 = [l for l in log3.read_text().splitlines() if l.startswith("base64 -w 4")]
        self.assertEqual(len(w4), 2, w4)


    def test_round245_trash_list_batches_index_decode_and_validation(self):
        import base64 as _b64
        from test_common import record as _record
        script = self.export("trashlist")
        for needle in (
            'if [ "$adgod_tl_small" != 1 ] && [ -x "$adgod_self" ] && [ -r "$ADGOD_INDEX_FILE" ]; then ',
            ': > "$adgod_tl.d" && : > "$adgod_tl.brc" && exec 5>> "$adgod_tl.brc"',
            '{ awk -F"$ADGOD_TAB" ',
            '{ base64 -d; printf \'%s\\n\' "$?" >&5; } 2>/dev/null | tr -s \'\\000\' \'\\000\' | xargs -0 -n 256 "$adgod_self" -c',
            'exec 5>&-; adgod_bcnt=0; adgod_brc=\'\'; while IFS= read -r adgod_brc || [ -n "$adgod_brc" ]; do adgod_bcnt=$((adgod_bcnt+1)); [ "$adgod_brc" = 0 ] || adgod_fast_ok=0; done < "$adgod_tl.brc"; [ "$adgod_bcnt" = 2 ] || adgod_fast_ok=0;',
            'adgod_pair_safe \"$adgod_pd\" \"$adgod_po\" && adgod_path_present \"$adgod_pd\"',
            '.work.$$.tl.brc',
        ):
            self.assertIn(needle, script)
        self.assertNotIn('.work.$$.tl.cnt', script)
        self.assertNotIn('.work.$$.tl.b64', script)
        self.assertNotIn('.work.$$.tl.st', script)

        # 300 条 V2 索引：5 条对象缺失，其余 295 条含特殊字符，一次批量解码+校验
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        records = []
        expected = []
        for i in range(300):
            dest = trash / f"obj{i}"
            orig = self.sd / f"orig 中文 {i}\t名\n尾.txt"
            records.append(_record(dest, orig))
            if i % 60 != 0:
                dest.write_bytes(b"x" * (i + 1))
                expected.append((str(dest), i + 1))
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        bindir, log = self.wrappers("base64", "du")
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(items), 295, len(items))
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(decoded, expected)
        calls = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -d")), 1, calls[:4])
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -w 0")), 1, calls[:4])
        du_calls = [l for l in calls if l.startswith("du ")]
        self.assertEqual(len(du_calls), 2, du_calls[:4])
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 非 V2 或非规范 Base64 记录触发整索引回退旧逐条循环，非法行跳过、其余正常列出
        mixed = []
        mixed_expected = []
        for i in range(65):
            dest = trash / f"m{i}"
            orig = self.sd / f"mo{i}.txt"
            dest.write_bytes(b"y" * (i + 1))
            mixed.append(_record(dest, orig))
            mixed_expected.append((str(dest), i + 1))
        mixed.append("legacy-not-v2-record\n")
        (self.index_dir / "index.tsv").write_text("".join(mixed), encoding="utf-8")
        bindir2, log2 = self.wrappers("base64")
        log2.write_text("")
        result2 = self.run_script(script, bindir2)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        decoded2 = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                    for l in result2.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(decoded2, mixed_expected)
        calls2 = log2.read_text().splitlines()
        # 第 403 轮流式管道：预扫描 awk 与 base64 -d 并发启动（最多 1 次解码），
        # awk 校验失败经 FD 9 状态使快路径作废并回退逐条路径。
        self.assertEqual(sum(1 for l in calls2 if l.startswith("base64 -d")), 1, calls2[:4])
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round246_shell_base64_decoder_inline_bytes_and_read_var_fast_path(self):
        from test_common import record as _record
        restore = self.export("trashrestore")
        self.assertIn("adgod_b=$((adgod_v1*4 + adgod_v2/16)); ", restore)
        self.assertIn("adgod_e=\"\\\\$((adgod_b/64))$(((adgod_b/8)%8))$((adgod_b%8))\"; ", restore)
        self.assertIn("adgod_b=$(((adgod_v2%16)*16 + adgod_v3/4)); ", restore)
        self.assertIn("adgod_b=$(((adgod_v3%4)*64 + adgod_v4)); ", restore)
        self.assertNotIn("adgod_d1=", restore)
        self.assertNotIn("adgod_d2=", restore)
        self.assertIn("adgod_read_var() { adgod_rv=''; { if IFS= read -r adgod_rl", restore)
        self.assertNotIn("adgod_rs=0", restore)

        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        records = []
        targets = []
        for i, orig in enumerate((
            self.sd / "恢复 空格.txt",
            self.sd / "换行\n制表\t中文.bin",
            self.sd / "-lead.dot.",
        )):
            dest = trash / f"obj{i}"
            dest.write_bytes(b"payload-%d" % i)
            records.append(_record(dest, orig))
            targets.append((dest, orig, b"payload-%d" % i))
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        result = self.run_script(restore)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=3|0", result.stdout)
        for dest, orig, payload in targets:
            self.assertFalse(dest.exists())
            self.assertEqual(orig.read_bytes(), payload)
        self.assertEqual((self.index_dir / "index.tsv").read_text(), "")


    def test_round247_parent_safe_realpath_cache_handles_multiple_dirs(self):
        from test_common import record as _record
        restore = self.export("trashrestore")
        for needle in (
            "ADGOD_RR_K1", "ADGOD_RR_K4", "ADGOD_RP_K1", "ADGOD_RP_K4",
            'ADGOD_RP_K1=$adgod_parent; ADGOD_RP_V1=$adgod_real_parent',
        ):
            self.assertIn(needle, restore)
        self.assertNotIn("ADGOD_REAL_PARENT_KEY", restore)
        self.assertNotIn("ADGOD_REAL_ROOT_KEY", restore)

        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        sd_dirs = [self.sd / "Download" / f"d{j}" for j in range(2)]
        tmp_dirs = [self.restricted / f"t{j}" for j in range(2)]
        for d in sd_dirs + tmp_dirs:
            d.mkdir(parents=True)
        targets = []
        records = []
        for i in range(40):
            if i % 2 == 0:
                orig = sd_dirs[(i // 2) % 2] / f"sd-{i}.txt"
            else:
                orig = tmp_dirs[(i // 2) % 2] / f"tmp-{i}.txt"
            dest = trash / f"obj-{i}"
            payload = b"p-%d" % i
            dest.write_bytes(payload)
            records.append(_record(dest, orig))
            targets.append((dest, orig, payload))
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        bindir, log = self.wrappers("readlink")
        log.write_text("")
        result = self.run_script(restore, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=40|0", result.stdout)
        readlinks = [l for l in log.read_text().splitlines() if l.startswith("readlink ")]
        self.assertLessEqual(len(readlinks), 6, readlinks)
        for dest, orig, payload in targets:
            self.assertFalse(dest.exists())
            self.assertEqual(orig.read_bytes(), payload)
        self.assertEqual((self.index_dir / "index.tsv").read_text(), "")


    def test_round249_whitelist_prep_caches_lowercase_and_real_directory(self):
        self.write_cfg("config.md", "回收站=0\n")
        keep = self.sd / ".thumbnails" / "Keep"
        keep.mkdir(parents=True)
        cache = self.sd / ".thumbnails" / "cache"
        cache.mkdir(parents=True)
        total = 0
        for i in range(50):
            (keep / f"keep{i}.tmp").write_bytes(b"k")
        self.write_cfg("whitelist.md", "\n".join("/storage/emulated/0/.thumbnails/Keep/keep%d.tmp" % i for i in range(50)) + "\n")
        for i in range(200):
            size = (i % 5) + 1
            (cache / f"f{i}.tmp").write_bytes(b"x" * size)
            total += size
        script = self.export("script", "trash1")
        self.assertIn("ADGOD_WL_DIR", script)
        self.assertIn("ADGOD_WL_DIRLC", script)
        self.assertIn("ADGOD_WR_DIR", script)
        self.assertIn("ADGOD_WR_DIRLC", script)
        self.assertIn("else adgod_wdr=''; fi; case", script)
        bindir, log = self.wrappers("tr", "readlink")
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=201|{total}", result.stdout)
        for i in range(50):
            self.assertTrue((keep / f"keep{i}.tmp").exists())
        calls = log.read_text().splitlines()
        tr_calls = [l for l in calls if l.startswith("tr ")]
        rl_calls = [l for l in calls if l.startswith("readlink ")]
        self.assertLessEqual(len(tr_calls), 8, tr_calls)
        self.assertLessEqual(len(rl_calls), 6, rl_calls)


    def test_round250_trash_list_filters_metadata_with_one_awk(self):
        import base64 as _b64
        import shlex
        import shutil
        script = self.export("trashlist")
        self.assertNotIn('.work.$$.tl.all', script)
        self.assertNotIn('printf "%s\\t%s\\n", d, o > all', script)
        self.assertIn('| awk -F"$ADGOD_TAB" -v idx="$ADGOD_INDEX_FILE" ', script)
        self.assertIn('"$ADGOD_INDEX_FILE"; printf', script)
        self.assertIn('print (f[2] "\\t" f[3]); c++', script)
        self.assertIn('if($0=="1"){ if(split(line,f,FS)!=3 || f[1]!="ADGOD_TRASH_V2")bad=1; else { print (f[2] "\\t" f[3]); c++ } }', script)
        self.assertNotIn('s[na]=="1"', script)
        self.assertNotIn('adgod_fast_seen', script)

        expected = self._trash_list_fixture(70)
        bindir, log = self.wrappers("awk")
        real_awk = shutil.which("awk")
        wrapper = bindir / "awk"
        wrapper.write_text(
            "#!/bin/sh" + chr(10) +
            f"printf 'awk %s\\n' \"$*\" >> {shlex.quote(str(log))}" + chr(10) +
            "exit 1" + chr(10))
        wrapper.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(items), 70, result.stdout[-300:])
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in items]
        self.assertEqual(decoded, expected)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round251_restore_batches_index_decode_and_restores_in_worker(self):
        import base64 as _b64
        import shlex
        import shutil
        from test_common import record as _record
        restore = self.export("trashrestore")
        for needle in (
            'adgod_fp_ok=1',
            'base64 -d < "$adgod_fb64.$adgod_ci"',
            'xargs -0 -n 512 "$adgod_self" -c',
            '-v need="$adgod_fast_n"',
            'if (nr != need) exit 3',
            '.work.$$.fb64',
            '.work.$$.fres',
            'adgod_st=0;',
        ):
            self.assertIn(needle, restore)
        # 第 412 轮：恢复脚本不再调用 adgod_line_count（wc），行数校验并入第二遍 awk。
        self.assertNotIn(r'adgod_line_count "$adgod_fres"', restore)
        self.assertNotIn('adgod_line_count() {', restore)

        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        records = []
        restored = []
        for i in range(80):
            orig_dir = self.sd / "下载" / f"目录 {i % 4}"
            orig_dir.mkdir(parents=True, exist_ok=True)
            if i % 20 == 0:
                orig = orig_dir / f"空格 中文 {i}\t名\n尾.txt"
            elif i % 20 == 1:
                orig = orig_dir / (("长" * (40 + i % 7)) + ".bin")
            else:
                orig = orig_dir / f"file {i}.txt"
            dest = trash / f"obj{i}"
            payload = b"p-%d" % i
            dest.write_bytes(payload)
            records.append(_record(dest, orig))
            restored.append((dest, orig, payload))
        missing_dest = trash / "missing"
        missing_orig = self.sd / "missing-target.txt"
        missing_rec = _record(missing_dest, missing_orig)
        records.append(missing_rec)
        conflict_dest = trash / "conflict"
        conflict_orig = self.sd / "conflict.txt"
        conflict_dest.write_bytes(b"recycled")
        conflict_orig.write_bytes(b"existing")
        conflict_rec = _record(conflict_dest, conflict_orig)
        records.append(conflict_rec)
        escape_dest = trash / "escape"
        escape_dest.write_bytes(b"escape")
        escape_orig = str(self.sd) + "/a/../escape.txt"
        escape_rec = _record(escape_dest, escape_orig)
        records.append(escape_rec)
        index.write_text("".join(records), encoding="utf-8")
        bindir, log = self.wrappers("base64")
        log.write_text("")
        result = self.run_script(restore, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=80|0", result.stdout)
        self.assertEqual(result.stdout.count("已恢复 "), 80)
        self.assertIn(f"跳过（回收站对象不存在）{missing_orig}", result.stderr)
        self.assertIn(f"跳过（原位置已有文件）{conflict_orig}", result.stdout)
        for dest, orig, payload in restored:
            self.assertFalse(dest.exists())
            self.assertEqual(orig.read_bytes(), payload)
        self.assertEqual(conflict_dest.read_bytes(), b"recycled")
        self.assertEqual(conflict_orig.read_bytes(), b"existing")
        self.assertTrue(escape_dest.exists())
        self.assertEqual(index.read_text(encoding="utf-8"), missing_rec + conflict_rec + escape_rec)
        calls = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -d")), 1, calls)
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -w 0")), 1, calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 混入旧格式行时整索引回退旧逐条循环，不启用批量解码。
        mixed = []
        mixed_targets = []
        for i in range(40):
            dest = trash / f"mix{i}"
            orig = self.sd / f"mix-target-{i}.txt"
            dest.write_bytes(b"m-%d" % i)
            mixed.append(_record(dest, orig))
            mixed_targets.append((dest, orig, b"m-%d" % i))
        legacy = "legacy-row\n"
        index.write_text("".join(mixed) + legacy, encoding="utf-8")
        log.write_text("")
        result2 = self.run_script(restore, bindir)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertIn("STAT=40|0", result2.stdout)
        for dest, orig, payload in mixed_targets:
            self.assertFalse(dest.exists())
            self.assertEqual(orig.read_bytes(), payload)
        self.assertEqual(index.read_text(encoding="utf-8"), legacy)
        calls2 = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls2 if l.startswith("base64 -d")), 0, calls2)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round254_batch_decode_awk_prevalidates_canonical_fields(self):
        import base64 as _b64
        from test_common import record as _record
        restore = self.export("trashrestore")
        for needle in (
            'function canon(s,',
            'sel=(($2 FS $3) in m)?1:0',
            'printf "%sAAAA%sAAAA", d, o > out',
            'END { if (sumf != "") print "S" n "|" bad >> sumf; else print n "|" bad; if (marksf == "" && bad) exit 1 }',
        ):
            self.assertIn(needle, restore)

        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        records = []
        restored = []
        # 覆盖 Base64 三种 padding 长度的 dest/orig 组合。
        for i in range(42):
            dest = trash / (("d" * ((i % 3) + 1)) + f"o{i}")
            dest.write_bytes(b"p-%d" % i)
            orig = self.sd / "pad" / (("n" * ((i % 3) + 1)) + f"f{i}.txt")
            orig.parent.mkdir(parents=True, exist_ok=True)
            records.append(_record(dest, orig))
            restored.append((dest, orig, b"p-%d" % i))
        index.write_text("".join(records), encoding="utf-8")
        bindir, log = self.wrappers("base64")
        log.write_text("")
        result = self.run_script(restore, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=42|0", result.stdout)
        for dest, orig, payload in restored:
            self.assertFalse(dest.exists())
            self.assertEqual(orig.read_bytes(), payload)
        calls = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -d")), 1, calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 非规范 Base64 字段被 awk 拒绝后回退旧循环；旧循环同样拒绝并保留该记录。
        mixed = []
        mixed_targets = []
        for i in range(40):
            dest = trash / f"mix{i}"
            dest.write_bytes(b"m")
            orig = self.sd / f"mix-{i}.txt"
            mixed.append(_record(dest, orig))
            mixed_targets.append((dest, orig))
        bad_dest = trash / "badcanon"
        bad_dest.write_bytes(b"b")
        good_orig = self.sd / "badcanon.txt"
        o64 = _b64.b64encode(str(good_orig).encode()).decode()
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        body = o64.rstrip("=")
        pad = len(o64) - len(body)
        self.assertIn(pad, (1, 2))
        idx = alphabet.index(body[-1])
        # 原尾部字符低位必须为 0；换成下一个字符后必然是非规范 Base64。
        bad_o64 = body[:-1] + alphabet[idx + 1] + "=" * pad
        bad_rec = f"ADGOD_TRASH_V2\t{_b64.b64encode(str(bad_dest).encode()).decode()}\t{bad_o64}\n"
        index.write_text("".join(mixed) + bad_rec, encoding="utf-8")
        log.write_text("")
        result2 = self.run_script(restore, bindir)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertIn("STAT=40|0", result2.stdout)
        for dest, orig in mixed_targets:
            self.assertFalse(dest.exists())
            self.assertTrue(orig.exists())
        self.assertTrue(bad_dest.exists())
        self.assertEqual(index.read_text(encoding="utf-8"), bad_rec)
        calls2 = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls2 if l.startswith("base64 -d")), 0, calls2)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round255_trash_list_awk_prescan_rejects_noncanonical_and_falls_back(self):
        import base64 as _b64
        from test_common import record as _record
        script = self.export("trashlist")
        for needle in (
            '{ awk -F"$ADGOD_TAB" ',
            'printf "%sAAAA%sAAAA", d, o',
            '{ base64 -d; printf \'%s\\n\' "$?" >&5; }',
        ):
            self.assertIn(needle, script)

        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        records = []
        expected = []
        for i in range(70):
            dest = trash / (("d" * ((i % 3) + 1)) + f"o{i}")
            dest.write_bytes(b"x" * (i + 1))
            orig = self.sd / f"list-{i}.txt"
            records.append(_record(dest, orig))
            expected.append((str(dest), i + 1))
        bad_dest = trash / "badcanon"
        bad_dest.write_bytes(b"bad")
        bad_orig = self.sd / "badcanon.txt"
        o64 = _b64.b64encode(str(bad_orig).encode()).decode()
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        body = o64.rstrip("=")
        pad = len(o64) - len(body)
        idx = alphabet.index(body[-1])
        bad_o64 = body[:-1] + alphabet[idx + 1] + "=" * pad
        bad_rec = f"ADGOD_TRASH_V2\t{_b64.b64encode(str(bad_dest).encode()).decode()}\t{bad_o64}\n"
        index.write_text("".join(records) + bad_rec, encoding="utf-8")
        bindir, log = self.wrappers("base64")
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in items]
        self.assertEqual(decoded, expected)
        calls = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -d")), 1, calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round256_whitelist_match_splits_lexical_and_real_paths(self):
        from test_common import CLEANER
        source = CLEANER.read_text()
        white_case = source.split("private static final String WHITE_SKIP_CASE =", 1)[1].split(";\n", 1)[0]
        self.assertIn(r'case \"$adgod_wvar\" in /|\"/$ADGOD_LF\"*', white_case)
        self.assertIn(r'if [ \"$adgod_ws\" = 0 ]; then for adgod_protected in $adgod_wvar; do', white_case)
        self.assertIn(r'if [ \"$adgod_ws\" = 0 ] && [ \"$adgod_fc\" != \"$adgod_fp\" ]; then ', white_case)
        self.assertEqual(white_case.count("for adgod_protected in $adgod_wvar; do"), 2, white_case)

        # 大 whitelist 下仍保护精确条目与大小写/符号链接真实路径，其余候选正常统计/删除。
        keep = self.sd / ".thumbnails" / "Keep"
        keep.mkdir(parents=True)
        cache = self.sd / ".thumbnails" / "cache"
        cache.mkdir(parents=True)
        entries = []
        for i in range(70):
            p = keep / f"k{i}.tmp"
            p.write_bytes(b"k")
            entries.append("/storage/emulated/0/.thumbnails/Keep/k%d.tmp" % i)
        (keep / "Upper.tmp").write_bytes(b"u")
        entries.append("/storage/emulated/0/.thumbnails/keep/upper.tmp")
        alias_target = self.sd / ".thumbnails" / "Aliased"
        alias_target.mkdir(parents=True)
        (alias_target / "via.tmp").write_bytes(b"v")
        entries.append("/storage/emulated/0/.thumbnails/aliased/via.tmp")
        link = self.sd / ".thumbnails" / "link-to-alias"
        link.symlink_to(alias_target)
        entries.append("/storage/emulated/0/.thumbnails/link-to-alias/via.tmp")
        self.write_cfg("whitelist.md", "\n".join(entries) + "\n")
        total = 0
        for i in range(120):
            size = (i % 5) + 1
            (cache / f"f{i}.tmp").write_bytes(b"x" * size)
            total += size
        bindir, log = self.wrappers("readlink", "tr")
        result = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=121|{total}", result.stdout)
        for i in range(70):
            self.assertTrue((keep / f"k{i}.tmp").exists())
        self.assertTrue((keep / "Upper.tmp").exists())
        self.assertTrue((alias_target / "via.tmp").exists())
        self.assertFalse(cache.exists())
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round257_trash_list_awk_merges_sizes_and_metadata(self):
        import base64 as _b64
        from test_common import record as _record
        import shutil as _shutil
        script = self.export("trashlist")
        self.assertIn('adgod_tl_fmt() { awk -F"$ADGOD_TAB" -v nrec="$1" -v mf="/proc/self/fd/3"', script)
        self.assertIn('BEGIN { while ((getline line < mf) > 0) { if (line != "") meta[++nm]=line }; close(mf) } { sz[++ns]=$0 } END { if (nrec > 0 && ns != nrec) exit 3; ', script)
        self.assertIn("}' 2>/dev/null; }; ", script)
        self.assertIn('if [ "$adgod_frc" != 0 ]; then ', script)
        self.assertNotIn('$ADGOD_INDEX_DIR/.work.$$.tl.out', script)

        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        records = []
        expected = []
        for i in range(72):
            dest = trash / (("d" * ((i % 3) + 1)) + f"m{i}")
            dest.write_bytes(b"y" * (i + 5))
            orig = self.sd / f"merge-{i}.txt"
            records.append(_record(dest, orig))
            expected.append((str(dest), i + 5, str(orig)))
        missing = trash / "missingobj"
        records.append(_record(missing, self.sd / "missing.txt"))
        index.write_text("".join(records), encoding="utf-8")

        bindir, log = self.wrappers("awk")
        real_du = _shutil.which("du")
        real_awk = _shutil.which("awk")
        wrapper = bindir / "du"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"du $*\" >> '{log}'\n"
            f"'{real_du}' \"$@\" | '{real_awk}' 'NR==1{{print \"12x34\"}} NR==2{{print \"oops\"}} NR>2{{print}}'\n"
        )
        wrapper.chmod(0o755)
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l.split("\t") for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        decoded = [(_b64.b64decode(p[2]).decode("utf-8"), int(p[1]), _b64.b64decode(p[3]).decode("utf-8"))
                   for p in items]
        exp = list(expected)
        exp[0] = (exp[0][0], 12, exp[0][2])
        exp[1] = (exp[1][0], 0, exp[1][2])
        self.assertEqual(decoded, exp)
        awk_calls = [l for l in log.read_text().splitlines() if l.startswith("awk ")]
        self.assertTrue(any(" -v nrec=" in l and "sz[++ns]" in l for l in awk_calls), awk_calls)
        self.assertLessEqual(len(awk_calls), 3, awk_calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def _awk_wrapper_conditional(self, fail_on=None):
        import shlex
        import shutil
        bindir, log = self.wrappers("awk")
        if fail_on is None:
            return bindir, log
        real = shutil.which("awk")
        wrapper = bindir / "awk"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'awk %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            f"case \"$*\" in *\"{fail_on}\"*) exit 1;; esac\n"
            f"exec {shlex.quote(real)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        return bindir, log

    def test_round258_restore_second_pass_merges_with_awk_and_falls_back(self):
        from test_common import record as _record
        import shutil as _shutil
        script = self.export("trashrestore")
        for needle in (
            '-v fres="$adgod_fres" -v mf="$adgod_mf2"',
            '-v nextf="/proc/$$/fd/8"',
            '-v need="$adgod_fast_n"',
            'if (st == "1") { n++; keep=0; print "已恢复 " name }',
            'else if (st == "2") { print "跳过（回收站对象不存在）" name > errf }',
            'else if (st == "4") { failure=1; print "恢复失败，索引已保留 " name > errf }',
            'END { if (nr != need) exit 3; print n "|" failure }',
            'adgod_arc=$?; adgod_awk_ok=0; if [ "$adgod_arc" = 3 ]; then adgod_ftry=0; fi',
        ):
            self.assertIn(needle, script)

        def build():
            _shutil.rmtree(self.sd, ignore_errors=True)
            self.sd.mkdir(parents=True)
            _shutil.rmtree(self.index_dir, ignore_errors=True)
            self.index_dir.mkdir(parents=True)
            trash = self.sd / ".adgod-trash"
            trash.mkdir(parents=True)
            records = []
            kept = []
            expected_out = []
            expected_err = []
            normal = []
            conflicts = []
            missing = []
            for i in range(80):
                dest = trash / f"obj{i}"
                orig = self.sd / f"r2-{i}.txt"
                rec = _record(dest, orig)
                records.append(rec)
                if i % 10 == 0:
                    missing.append((dest, orig))
                    kept.append(rec)
                    expected_err.append(f"跳过（回收站对象不存在）{orig}")
                    continue
                dest.write_bytes(b"x" * (i + 1))
                if i % 10 == 1:
                    orig.write_text("conflict")
                    conflicts.append((dest, orig))
                    kept.append(rec)
                    expected_out.append(f"跳过（原位置已有文件）{orig}")
                else:
                    normal.append((dest, orig, b"x" * (i + 1)))
                    expected_out.append(f"已恢复 {orig}")
            (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
            expected_out += [f"处理 {len(normal)} 项", f"STAT={len(normal)}|0"]
            return kept, expected_out, expected_err, normal, conflicts, missing

        def check(kept, expected_out, expected_err, normal, conflicts, missing):
            self.assertEqual((self.index_dir / "index.tsv").read_text(encoding="utf-8"), "".join(kept))
            for dest, orig, content in normal:
                self.assertTrue(orig.exists(), orig)
                self.assertEqual(orig.read_bytes(), content)
                self.assertFalse(dest.exists(), dest)
            for dest, orig in conflicts:
                self.assertEqual(orig.read_text(), "conflict")
                self.assertTrue(dest.exists(), dest)
            for dest, orig in missing:
                self.assertFalse(dest.exists(), dest)
                self.assertFalse(orig.exists(), orig)
            self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        kept, expected_out, expected_err, normal, conflicts, missing = build()
        bindir, log = self._awk_wrapper_conditional()
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), expected_out)
        self.assertEqual(result.stderr.splitlines(), expected_err)
        self.assertTrue(any(" -v fres=" in l for l in log.read_text().splitlines()))
        check(kept, expected_out, expected_err, normal, conflicts, missing)

        kept, expected_out, expected_err, normal, conflicts, missing = build()
        bindir, log = self._awk_wrapper_conditional("-v fres=")
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), expected_out)
        self.assertEqual(result.stderr.splitlines(), expected_err)
        self.assertTrue(any(" -v fres=" in l for l in log.read_text().splitlines()))
        check(kept, expected_out, expected_err, normal, conflicts, missing)

    def test_round258_delete_second_pass_merges_with_awk_and_falls_back(self):
        from test_common import record as _record
        import shutil as _shutil
        script = self.export("trashempty")
        for needle in (
            '-v fres="$adgod_fres" -v mf="$adgod_mf2" -v nextf="/proc/$$/fd/8" -v radd="/proc/$$/fd/7" -v madd="/proc/$$/fd/4"',
            '-v need="$adgod_fp_n"',
            'adgod_arc=$?; adgod_awk_ok=0; if [ "$adgod_arc" = 3 ]; then adgod_dtry=0; adgod_del_fast=0; fi',
            'print d64 "\\t" name > madd',
            'END { if (nr != need) exit 3; print fi "|" nr "|" mc }',
        ):
            self.assertIn(needle, script)

        def build():
            _shutil.rmtree(self.sd, ignore_errors=True)
            self.sd.mkdir(parents=True)
            _shutil.rmtree(self.index_dir, ignore_errors=True)
            self.index_dir.mkdir(parents=True)
            trash = self.sd / ".adgod-trash"
            trash.mkdir(parents=True)
            records = []
            kept = []
            expected_out = []
            expected_err = []
            existing = []
            missing = []
            total = 0
            for i in range(80):
                dest = trash / f"del{i}"
                orig = self.sd / f"d2-{i}.txt"
                rec = _record(dest, orig)
                records.append(rec)
                if i % 10 == 0:
                    missing.append((dest, orig))
                    kept.append(rec)
                    expected_err.append(f"跳过（回收站对象不存在）{orig}")
                    continue
                dest.write_bytes(b"x" * (i + 1))
                existing.append((dest, orig))
                expected_out.append(f"已永久删除 {orig}")
                total += i + 1
            (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
            expected_out += [f"处理 {len(existing)} 项", f"STAT={len(existing)}|{total}"]
            return kept, expected_out, expected_err, existing, missing

        def check(kept, expected_out, expected_err, existing, missing):
            self.assertEqual((self.index_dir / "index.tsv").read_text(encoding="utf-8"), "".join(kept))
            for dest, orig in existing:
                self.assertFalse(dest.exists(), dest)
                self.assertFalse(orig.exists(), orig)
            for dest, orig in missing:
                self.assertFalse(dest.exists(), dest)
            self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        kept, expected_out, expected_err, existing, missing = build()
        bindir, log = self._awk_wrapper_conditional()
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), expected_out)
        self.assertEqual(result.stderr.splitlines(), expected_err)
        self.assertTrue(any(" -v fres=" in l for l in log.read_text().splitlines()))
        check(kept, expected_out, expected_err, existing, missing)

        kept, expected_out, expected_err, existing, missing = build()
        bindir, log = self._awk_wrapper_conditional("-v fres=")
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), expected_out)
        self.assertEqual(result.stderr.splitlines(), expected_err)
        self.assertTrue(any(" -v fres=" in l for l in log.read_text().splitlines()))
        check(kept, expected_out, expected_err, existing, missing)

    def test_round259_empty_purge_output_merges_with_awk_and_falls_back(self):
        from test_common import record as _record
        import shutil as _shutil
        script = self.export("trashempty")
        for needle in (
            '-v sfile="/proc/self/fd/3" -v need="$adgod_pn"',
            'print "已永久删除 " name',
            'END { print n "|" b }',
            'if adgod_pout_all=$(adgod_purge_fmt 3<<EOF',
            'adgod_pcn=${adgod_psum%%|*}',
        ):
            self.assertIn(needle, script)

        def build():
            _shutil.rmtree(self.sd, ignore_errors=True)
            self.sd.mkdir(parents=True)
            _shutil.rmtree(self.index_dir, ignore_errors=True)
            self.index_dir.mkdir(parents=True)
            trash = self.sd / ".adgod-trash"
            trash.mkdir(parents=True)
            records = []
            kept = []
            expected_out = []
            expected_err = []
            existing = []
            missing = []
            total = 0
            for i in range(80):
                dest = trash / f"po{i}"
                orig = self.sd / f"p2-{i}.txt"
                rec = _record(dest, orig)
                records.append(rec)
                if i % 10 == 0:
                    missing.append((dest, orig))
                    kept.append(rec)
                    expected_err.append(f"跳过（回收站对象不存在）{orig}")
                    continue
                dest.write_bytes(b"x" * (i + 1))
                existing.append((dest, orig))
                expected_out.append(f"已永久删除 {orig}")
                total += i + 1
            (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
            expected_out += [f"处理 {len(existing)} 项", f"STAT={len(existing)}|{total}"]
            return kept, expected_out, expected_err, existing, missing

        def check(kept, existing, missing):
            self.assertEqual((self.index_dir / "index.tsv").read_text(encoding="utf-8"), "".join(kept))
            for dest, orig in existing:
                self.assertFalse(dest.exists(), dest)
                self.assertFalse(orig.exists(), orig)
            for dest, orig in missing:
                self.assertFalse(dest.exists(), dest)
            self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        kept, expected_out, expected_err, existing, missing = build()
        bindir, log = self._awk_wrapper_conditional()
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), expected_out)
        self.assertEqual(result.stderr.splitlines(), expected_err)
        self.assertTrue(any(" -v sfile=" in l for l in log.read_text().splitlines()))
        check(kept, existing, missing)

        kept, expected_out, expected_err, existing, missing = build()
        bindir, log = self._awk_wrapper_conditional("-v sfile=")
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), expected_out)
        self.assertEqual(result.stderr.splitlines(), expected_err)
        self.assertTrue(any(" -v sfile=" in l for l in log.read_text().splitlines()))
        check(kept, existing, missing)

    def test_round260_restore_splits_chunks_concurrently_in_order(self):
        from test_common import record as _record
        restore = self.export("trashrestore")
        for needle in (
            '-v chunkv=128',
            'adgod_chunks=$(( (adgod_fast_n + 127) / 128 ))',
            '( base64 -d < "$adgod_fb64.$adgod_ci" 2>/dev/null | tr -s \'\\000\' \'\\000\' | xargs -0 -n 512',
            'adgod_cj=$((adgod_cj+1))',
            'while [ "$adgod_ci" -lt "$adgod_chunks" ]; do cat "$adgod_fres.$adgod_ci" >> "$adgod_fres" 2>/dev/null; adgod_ci=$((adgod_ci+1)); done',
            'adgod_chunks=0',
        ):
            self.assertIn(needle, restore)

        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        records = []
        kept = []
        expected_out = []
        expected_err = []
        normal = []
        conflicts = []
        missing = []
        for i in range(300):
            dest = trash / f"c{i}"
            orig = self.sd / (("中" * 40) if i % 17 == 0 else "dir") / f"chunk-{i}.txt"
            rec = _record(dest, orig)
            records.append(rec)
            if i % 50 == 0:
                missing.append((dest, orig))
                kept.append(rec)
                expected_err.append(f"跳过（回收站对象不存在）{orig}")
                continue
            dest.write_bytes(b"c%d" % i)
            if i % 50 == 1:
                orig.parent.mkdir(parents=True, exist_ok=True)
                orig.write_bytes(b"keep")
                conflicts.append((dest, orig))
                kept.append(rec)
                expected_out.append(f"跳过（原位置已有文件）{orig}")
            else:
                normal.append((dest, orig, b"c%d" % i))
                expected_out.append(f"已恢复 {orig}")
        index.write_text("".join(records), encoding="utf-8")
        expected_out += [f"处理 {len(normal)} 项", f"STAT={len(normal)}|0"]
        bindir, log = self.wrappers("base64")
        log.write_text("")
        result = self.run_script(restore, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), expected_out)
        self.assertEqual(result.stderr.splitlines(), expected_err)
        self.assertEqual(index.read_text(encoding="utf-8"), "".join(kept))
        for dest, orig, payload in normal:
            self.assertFalse(dest.exists(), dest)
            self.assertEqual(orig.read_bytes(), payload)
        for dest, orig in conflicts:
            self.assertEqual(orig.read_bytes(), b"keep")
            self.assertTrue(dest.exists(), dest)
        for dest, orig in missing:
            self.assertFalse(dest.exists(), dest)
            self.assertFalse(orig.exists(), orig)
        calls = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -d")), 3, calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def _incrementing_date_wrapper(self, start=1000, step=25):
        import shutil
        bindir, log = self.wrappers("date")
        real = shutil.which("date")
        counter = self.root / "clock"
        counter.write_text(str(start - step))
        wrapper = bindir / "date"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'date %s\\n' \"$*\" >> '{log}'\n"
            "case \"$1\" in\n"
            "  +%s)\n"
            f"    n=$(cat '{counter}'); n=$((n+{step})); printf '%s' \"$n\" > '{counter}'; printf '%s\\n' \"$n\";;\n"
            f"  *) exec '{real}' \"$@\";;\n"
            "esac\n"
        )
        wrapper.chmod(0o755)
        return bindir, log

    def test_round261_scan_avoids_whole_android_data_tree(self):
        script = self.export("script", "scan")
        self.assertNotIn("-path '*/cache/*'", script)
        self.assertIn('for adgod_ad in ', script)
        self.assertIn('for adgod_ac in "$adgod_ad/cache" "$adgod_ad/code_cache" "$adgod_ad/files/cache"', script)
        self.assertIn('adgod_timeout 10 find', script)
        self.assertNotIn('adgod_scan_flush', script)
        self.assertIn('2>/dev/null | adgod_rm_list - "$R"; adgod_progress_flush; ', script)
        self.assertNotIn('>> "$L"', script)
        self.assertIn('adgod_deadline', script.lower())

        (self.sd / ".cache").mkdir()
        (self.sd / ".cache" / "common.tmp").write_bytes(b"c" * 40)
        cache = self.sd / "Android" / "data" / "com.app" / "cache"
        cache.mkdir(parents=True)
        (cache / "hit.tmp").write_bytes(b"h" * 60)
        files = self.sd / "Android" / "data" / "com.app" / "files"
        files.mkdir(parents=True)
        (files / "keep.tmp").write_bytes(b"k" * 80)
        self._incrementing_date_wrapper(start=1000000000, step=1)
        bindir, log = self.wrappers("find")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|100", result.stdout)
        self.assertFalse((self.sd / ".cache" / "common.tmp").exists())
        self.assertFalse((cache / "hit.tmp").exists())
        self.assertTrue((files / "keep.tmp").exists())
        calls = self.find_calls(log)
        self.assertEqual(len(calls), 1, calls)
        self.assertIn("Android/data/com.app/cache", calls[0], calls)
        self.assertIn(f"{self.sd}/.cache", calls[0], calls)
        self.assertFalse(any(c.startswith(f"find {self.sd}/Android/data ") for c in calls), calls)

    def test_round261_scan_deadline_returns_partial_progress(self):
        script = self.export("script", "scan")
        (self.sd / ".cache").mkdir()
        (self.sd / ".cache" / "a.tmp").write_bytes(b"a" * 100)
        cache = self.sd / "Android" / "data" / "com.app" / "cache"
        cache.mkdir(parents=True)
        (cache / "b.tmp").write_bytes(b"b" * 100)
        # 第 339/437 轮：公共根与缓存根合并为单次 find，用 63 个空 app cache 把首批凑满 64 根，
        # 首批删掉 a.tmp，第二批前预算到期跳过 b.tmp，仍覆盖增量 PARTIAL 行为。
        for i in range(63):
            (self.sd / "Android" / "data" / f"com.a{i:02d}" / "cache").mkdir(parents=True)
        # 第 333 轮：首轮检查复用起始时间后少一次 date，步长调整为 35 保持第三段检查恰好到期。
        bindir, log = self._incrementing_date_wrapper(start=1000, step=35)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PARTIAL=1|100", result.stdout)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", result.stdout)
        self.assertIn("STAT=1|100", result.stdout)
        self.assertFalse((self.sd / ".cache" / "a.tmp").exists())
        self.assertTrue((cache / "b.tmp").exists())
        self.assertLess(result.stdout.index("PARTIAL="), result.stdout.index("STAT="))

    def test_round261_video_deadline_returns_partial_progress(self):
        script = self.export("script", "dy")
        pkg = "com.ss.android.ugc.aweme"
        ext = self.sd / "Android" / "data" / pkg / "cache"
        ext.mkdir(parents=True)
        (ext / "v1").write_bytes(b"1" * 100)
        internal = self.user0 / pkg / "cache"
        internal.mkdir(parents=True)
        (internal / "v3").write_bytes(b"3" * 300)
        self.assertIn("-maxdepth 8", script)
        self.assertIn("adgod_timeout 10 find", script)
        # 第 319 轮：首根复用起始时间后，日期序列为 起始→删除守卫→第二根检查；
        # step=40 使起始+70 预算在第二个存在缓存根检查时恰好耗尽。
        bindir, log = self._incrementing_date_wrapper(start=1000, step=40)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PARTIAL=1|100", result.stdout)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", result.stdout)
        self.assertIn("STAT=1|100", result.stdout)
        self.assertFalse((ext / "v1").exists())
        self.assertTrue((internal / "v3").exists())

    def test_round261_incremental_progress_and_partial_lines(self):
        script = self.export("script", "dy")
        pkg = "com.ss.android.ugc.aweme"
        base = self.sd / "Android" / "data" / pkg
        (base / "cache").mkdir(parents=True)
        (base / "files" / "cache").mkdir(parents=True)
        (base / "cache" / "v1").write_bytes(b"1" * 100)
        (base / "files" / "cache" / "v2").write_bytes(b"2" * 200)
        (self.user0 / pkg / "cache").mkdir(parents=True)
        (self.user0 / pkg / "cache" / "v3").write_bytes(b"3" * 300)
        (self.user_de / pkg / "cache").mkdir(parents=True)
        (self.user_de / pkg / "cache" / "v4").write_bytes(b"4" * 400)
        bindir, log = self.wrappers("find")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|1000", result.stdout)
        partials = [l for l in result.stdout.splitlines() if l.startswith("PARTIAL=")]
        self.assertGreaterEqual(len(partials), 4, partials)
        self.assertEqual(sum(int(l.split("=", 1)[1].split("|")[0]) for l in partials), 4)
        self.assertLess(result.stdout.rindex("PARTIAL="), result.stdout.index("STAT=4|1000"))
        self.assertEqual(result.stdout.count("已达单次时间预算"), 0)


    def test_round262_empty_avoids_whole_android_data_and_bounds_finds(self):
        script = self.export("script", "empty")
        self.assertNotIn("-path '*/cache/*'", script)
        self.assertIn('for adgod_ac in "$adgod_ad/cache" "$adgod_ad/code_cache" "$adgod_ad/files/cache"', script)
        self.assertIn("adgod_timeout 10 find", script)
        self.assertIn("-mindepth 1 -maxdepth 4 -type f -empty", script)
        self.assertIn("-mindepth 1 -maxdepth 6 -depth -type d -empty", script)

        common = self.sd / ".cache"
        (common / "sub").mkdir(parents=True)
        (common / "empty.tmp").write_bytes(b"")
        cache = self.sd / "Android" / "data" / "com.app" / "cache"
        (cache / "csub").mkdir(parents=True)
        (cache / "ce.tmp").write_bytes(b"")
        files = self.sd / "Android" / "data" / "com.app" / "files"
        files.mkdir(parents=True)
        (files / "keep.tmp").write_bytes(b"")
        bindir, log = self.wrappers("find")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|0", result.stdout)
        self.assertFalse((common / "empty.tmp").exists())
        self.assertFalse((common / "sub").exists())
        self.assertFalse((cache / "ce.tmp").exists())
        self.assertFalse((cache / "csub").exists())
        self.assertTrue((files / "keep.tmp").exists())
        calls = self.find_calls(log)
        self.assertTrue(any("Android/data/com.app/cache" in c for c in calls), calls)
        self.assertFalse(any(c.startswith(f"find {self.sd}/Android/data ") for c in calls), calls)
        self.assertTrue(all("-maxdepth" in c for c in calls), calls)


    def test_round263_logfiles_avoids_full_android_data_and_bounds(self):
        script = self.export("script", "logfiles")
        self.assertNotIn("find '/storage/emulated/0/Download' '/storage/emulated/0/Android/data'", script)
        self.assertIn("-mindepth 1 -maxdepth 6 -type f", script)
        self.assertIn('for adgod_ac in "$adgod_ad/cache" "$adgod_ad/code_cache" "$adgod_ad/files/cache"', script)
        self.assertIn("ADGOD_DEADLINE", script)
        self.assertNotIn("adgod_scan_flush", script)
        self.assertIn('2>/dev/null | adgod_rm_list - "$R"; adgod_progress_flush; ', script)
        self.assertNotIn('>> "$L"', script)

        download = self.sd / "Download"
        download.mkdir(parents=True)
        old_dl = download / "old.log"
        old_dl.write_bytes(b"d" * 10)
        self.age_file(old_dl, 9)
        new_dl = download / "new.log"
        new_dl.write_bytes(b"n" * 5)
        cache = self.sd / "Android" / "data" / "com.app" / "cache"
        cache.mkdir(parents=True)
        old_cache = cache / "old.tmp"
        old_cache.write_bytes(b"c" * 20)
        self.age_file(old_cache, 9)
        files = self.sd / "Android" / "data" / "com.app" / "files"
        files.mkdir(parents=True)
        outside = files / "outside.log"
        outside.write_bytes(b"o" * 30)
        self.age_file(outside, 9)
        bindir, log = self.wrappers("find")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|30", result.stdout)
        # logfiles 通用入口为只预估（勾选后才删），命中 Download 与 cache 旧文件，不扫非 cache 子树。
        self.assertTrue(old_dl.exists())
        self.assertTrue(new_dl.exists())
        self.assertTrue(old_cache.exists())
        self.assertTrue(outside.exists())
        calls = self.find_calls(log)
        # 第 336 轮：Download 与 cache 目录合并为同一次 find（2→1）。
        self.assertEqual(len(calls), 1, calls)
        self.assertTrue(all("-maxdepth" in c for c in calls), calls)
        self.assertTrue(any("Android/data/com.app/cache" in c for c in calls), calls)
        self.assertIn(str(download), calls[0])
        self.assertFalse(any(c.startswith(f"find {self.sd}/Download {self.sd}/Android/data ") for c in calls), calls)

    def test_round263_thumbclean_targets_known_cache_dirs_only(self):
        script = self.export("script", "thumbclean")
        self.assertNotIn("-maxdepth 4 -type d -name 'image_manager_disk_cache'", script)
        self.assertIn("for adgod_ic in \"$adgod_ad/image_manager_disk_cache\"", script)
        self.assertNotIn("-maxdepth 0 -exec sh -c", script)
        self.assertIn("ADGOD_DEADLINE", script)
        self.assertIn('adgod_timeout 15 find "$@" -mindepth 1 -type f -print0', script)

        thumbs = self.sd / ".thumbnails"
        thumbs.mkdir(parents=True)
        (thumbs / "t1").write_bytes(b"a" * 30)
        direct = self.sd / "Android" / "data" / "com.direct" / "image_manager_disk_cache"
        direct.mkdir(parents=True)
        (direct / "d1").write_bytes(b"b" * 10)
        std = self.sd / "Android" / "data" / "com.std" / "cache" / "image_manager_disk_cache"
        std.mkdir(parents=True)
        (std / "s1").write_bytes(b"c" * 20)
        other = self.sd / "Android" / "data" / "com.other" / "cache"
        other.mkdir(parents=True)
        (other / "keep.tmp").write_bytes(b"k" * 40)
        bindir, log = self.wrappers("find")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=3|60", result.stdout)
        self.assertFalse((thumbs / "t1").exists())
        self.assertFalse((direct / "d1").exists())
        self.assertFalse((std / "s1").exists())
        self.assertTrue((other / "keep.tmp").exists())
        calls = self.find_calls(log)
        self.assertEqual(len(calls), 2, calls)
        self.assertFalse(any(c.startswith(f"find {self.sd}/Android/data ") for c in calls), calls)


    def test_round268_logfiles_selection_scan_avoids_whole_android_data(self):
        script = self.export("scanlist", "logfiles")
        self.assertNotIn("find '/storage/emulated/0/Android/data'", script)
        self.assertIn('for adgod_ac in "$adgod_ad/cache" "$adgod_ad/code_cache" "$adgod_ad/files/cache"', script)
        self.assertIn("adgod_sel_timeout 10 find", script)
        self.assertIn("ADGOD_SCAN_DONE", script)
        self.assertNotIn("selectionFind", script)
        self.assertIn("adgod_sel_timeout 20 find /data/data", self.export("scanlist", "cachetop"))

        download = self.sd / "Download"
        download.mkdir(parents=True)
        old_dl = download / "old.log"
        old_dl.write_bytes(b"d" * 10)
        self.age_file(old_dl, 9)
        new_dl = download / "new.log"
        new_dl.write_bytes(b"n" * 5)
        cache = self.sd / "Android" / "data" / "com.app" / "cache"
        cache.mkdir(parents=True)
        old_cache = cache / "old.tmp"
        old_cache.write_bytes(b"c" * 20)
        self.age_file(old_cache, 9)
        files = self.sd / "Android" / "data" / "com.app" / "files"
        files.mkdir(parents=True)
        outside = files / "outside.log"
        outside.write_bytes(b"o" * 30)
        self.age_file(outside, 9)
        bindir, log = self.wrappers("find")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        items = self.parse_scan_items(result.stdout)
        self.assertEqual(items, {str(old_dl), str(old_cache)})
        calls = [c for c in self.find_calls(log) if "-maxdepth 0 -printf" not in c]
        # 第 336 轮：Download 与 cache 目录合并为同一次 find（2→1）。
        self.assertEqual(len(calls), 1, calls)
        self.assertTrue(all("-maxdepth" in c for c in calls), calls)
        self.assertTrue(any("Android/data/com.app/cache" in c for c in calls), calls)
        self.assertIn(str(download), calls[0])
        self.assertFalse(any(c.startswith(f"find {self.sd}/Android/data ") for c in calls), calls)


    def test_round264_trash1_bounds_finds_and_deadline_returns_partial(self):
        script = self.export("script", "trash1")
        self.assertIn("ADGOD_DEADLINE", script)
        self.assertIn("adgod_timeout 20 find", script)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", script)
        cache = self.sd / "Android" / "data" / "com.app" / "cache"
        cache.mkdir(parents=True)
        (cache / "f.tmp").write_bytes(b"x" * 100)
        thumbs = self.sd / ".thumbnails"
        thumbs.mkdir(parents=True)
        (thumbs / "t.tmp").write_bytes(b"y" * 50)
        bindir, log = self.wrappers("find")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|150", result.stdout)
        self.assertFalse((cache / "f.tmp").exists())
        self.assertFalse((thumbs / "t.tmp").exists())
        # deadline 到期：worker 快速跳过删除并给出预算提示，不会撞外部超时。
        (cache / "f.tmp").write_bytes(b"x" * 100)
        bindir2, _log2 = self._incrementing_date_wrapper(start=1000, step=100)
        result2 = self.run_script(script, bindir2)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", result2.stdout)
        self.assertIn("STAT=0|0", result2.stdout)
        self.assertTrue((cache / "f.tmp").exists())


    def test_round265_emptydir_bounds_find_and_deadline_skips_workers(self):
        script = self.export("script", "emptydir")
        self.assertIn("ADGOD_DEADLINE", script)
        self.assertIn("adgod_timeout 60 find", script)
        self.assertIn("ADGOD_RM_TMP=\"$T\" xargs -0 -n 256 sh -c", script)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", script)

        parent = self.sd / "Download" / "parent"
        (parent / "one").mkdir(parents=True)
        (parent / "two").mkdir()
        bindir, _log = self._incrementing_date_wrapper(start=1000, step=200)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", result.stdout)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertTrue((parent / "one").exists())
        self.assertTrue((parent / "two").exists())
        result2 = self.run_script(script)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertIn("STAT=3|0", result2.stdout)
        self.assertFalse(parent.exists())


    def test_round266_empty_rmdir_guard_and_partial_progress(self):
        script = self.export("script", "empty")
        self.assertIn("ADGOD_DEADLINE", script)
        # 第 428 轮：rmdir_list 去掉 $T/cnt.$$ 计数文件，计数走 stdout 捕获、PARTIAL 走 FD8。
        self.assertIn('exec 8>&1; adgod_rdc_out=$(ADGOD_RM_TMP="$T" xargs -0 -n 256 sh -c', script)
        self.assertNotIn("cnt.$$", script)
        self.assertIn("adgod_dl_now=$(date +%s)", script)
        self.assertIn("PARTIAL=%s|0", script)
        self.assertIn("printf 'PARTIAL=%s|0\\n' \"$adgod_rdn\" >&8;", script.replace("'\\''", "'"))
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", script)
        sub = self.sd / ".cache" / "sub"
        sub.mkdir(parents=True)
        bindir, _log = self._incrementing_date_wrapper(start=1000, step=100)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", result.stdout)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertTrue(sub.exists())
        result2 = self.run_script(script)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertIn("STAT=1|0", result2.stdout)
        self.assertIn("PARTIAL=1|0", result2.stdout)
        self.assertFalse(sub.exists())


    def test_round267_mv_list_guard_and_partial_progress(self):
        src = self.sd / "Download" / "src"
        dst = self.sd / "Download" / "dst"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        for i in range(3):
            (src / f"a{i}.txt").write_text(f"v{i}")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src|/storage/emulated/0/Download/dst\n")
        script = self.export("script", "guilei")
        self.assertIn("ADGOD_DEADLINE", script)
        self.assertIn("adgod_timeout 15 find", script)
        # 第 428 轮：mv_list 去掉 $T/cnt.$$ 计数文件，计数走 stdout 捕获、PARTIAL 走 FD8。
        self.assertIn('exec 8>&1; adgod_mvc_out=$(ADGOD_RM_TMP="$T" xargs -0 -n 256 sh -c', script)
        self.assertNotIn("cnt.$$", script)
        self.assertNotIn("adgod_sum_count", script)
        self.assertIn('if [ ! -e "$T/stop" ]; then ', script)
        self.assertIn("PARTIAL=%s|0", script)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", script)
        self.assertNotIn('sh "$adgod_d" < "$adgod_l" > "$T/cnt.$$"', script)

        # 预算在批前已过期：不移动文件，返回部分结果与预算提示。
        bindir, _log = self._incrementing_date_wrapper(start=1000, step=200)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", result.stdout)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertTrue((src / "a0.txt").exists())

        # 正常时钟：归档完成并输出 PARTIAL 进度行。
        result2 = self.run_script(script)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertIn("PARTIAL=3|0", result2.stdout)
        self.assertIn("STAT=3|0", result2.stdout)
        self.assertFalse(src.exists() and list(src.iterdir()))
        self.assertEqual(len(list(dst.iterdir())), 3)

    def test_round267_mv_list_deadline_stops_before_collision_fallback(self):
        src = self.sd / "Download" / "src"
        dst = self.sd / "Download" / "dst"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        for i in range(5):
            (src / f"free{i}.txt").write_text(f"new{i}")
        for i in range(3):
            (src / f"dup{i}.txt").write_text(f"new-dup{i}")
            (dst / f"dup{i}.txt").write_text(f"old-dup{i}")
        src2 = self.sd / "Download" / "src2"
        dst2 = self.sd / "Download" / "dst2"
        src2.mkdir()
        dst2.mkdir()
        (src2 / "later.txt").write_text("later")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src|/storage/emulated/0/Download/dst\n"
                       "/storage/emulated/0/Download/src2|/storage/emulated/0/Download/dst2\n")
        script = self.export("script", "guilei")
        # init date=1000 -> deadline=1150; guard1=1100 通过；guard2=1200 过期。
        bindir, _log = self._incrementing_date_wrapper(start=1000, step=100)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PARTIAL=5|0", result.stdout)
        self.assertIn("STAT=5|0", result.stdout)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", result.stdout)
        for i in range(5):
            self.assertTrue((dst / f"free{i}.txt").exists())
            self.assertFalse((src / f"free{i}.txt").exists())
        for i in range(3):
            self.assertEqual((dst / f"dup{i}.txt").read_text(), f"old-dup{i}")
            self.assertEqual((src / f"dup{i}.txt").read_text(), f"new-dup{i}")
        # 预算到期后不再处理后续规则。
        self.assertTrue((src / "dup0.txt").exists())
        self.assertTrue((src2 / "later.txt").exists())
        self.assertFalse((dst2 / "later.txt").exists())


    def test_round269_cache_tasks_deadline_and_bounded_finds(self):
        for task in ("app", "system", "wx", "qq", "logcat"):
            script = self.export("script", task)
            self.assertIn("ADGOD_DEADLINE", script, task)
            self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", script, task)
            self.assertIn("adgod_timeout ", script, task)
        app = self.export("script", "app")
        self.assertIn("adgod_timeout 10 pm list packages -3", app)
        self.assertIn("adgod_timeout 45 find $adgod_dirs", app)
        self.assertIn('[ -e "$T/stop" ] && break;', app)
        self.assertIn("adgod_timeout 20 find", self.export("script", "system"))
        self.assertIn("adgod_timeout 20 find $adgod_dirs", self.export("script", "wx"))
        self.assertIn("adgod_timeout 15 find", self.export("script", "wx"))
        logcat = self.export("script", "logcat")
        self.assertIn("adgod_timeout 15 find", logcat)
        self.assertIn("adgod_timeout 10 logcat -c", logcat)

    def test_round269_cache_tasks_deadline_skips_workers_and_returns_partial(self):
        # app: 预算过期后 rm_list worker 直接跳过，文件保留。
        f1 = self.user0 / "com.test.app" / "cache" / "f1"
        f1.parent.mkdir(parents=True)
        f1.write_bytes(b"a" * 10)
        bindir, _log = self._incrementing_date_wrapper(start=1000, step=200)
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.test.app\r\n'\n")
        pm.chmod(0o755)
        app = self.export("script", "app")
        result = self.run_script(app, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", result.stdout)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertTrue(f1.exists())
        # 正常时钟：删除并输出 PARTIAL 进度。
        bindir3 = self.root / "bin3"
        bindir3.mkdir()
        pm3 = bindir3 / "pm"
        pm3.write_text("#!/bin/sh\nprintf 'package:com.test.app\r\n'\n")
        pm3.chmod(0o755)
        result2 = self.run_script(app, bindir3)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertIn("PARTIAL=1|10", result2.stdout)
        self.assertIn("STAT=1|10", result2.stdout)
        self.assertFalse(f1.exists())

        # system: 预算过期不删 dropbox 文件。
        drop = self.data / "system" / "dropbox" / "d.bin"
        drop.parent.mkdir(parents=True)
        drop.write_bytes(b"d" * 20)
        bindir4, _log4 = self._incrementing_date_wrapper(start=1000, step=300)
        system = self.export("script", "system")
        r3 = self.run_script(system, bindir4)
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", r3.stdout)
        self.assertIn("STAT=0|0", r3.stdout)
        self.assertTrue(drop.exists())
        r4 = self.run_script(system)
        self.assertEqual(r4.returncode, 0, r4.stderr)
        self.assertIn("PARTIAL=1|20", r4.stdout)
        self.assertIn("STAT=1|20", r4.stdout)
        self.assertFalse(drop.exists())

        # wx: 预算过期保留微信外部缓存文件。
        w = self.sd / "Android" / "data" / "com.tencent.mm" / "cache" / "w1"
        w.parent.mkdir(parents=True)
        w.write_bytes(b"w" * 5)
        bindir5, _log5 = self._incrementing_date_wrapper(start=1000, step=200)
        wx = self.export("script", "wx")
        r5 = self.run_script(wx, bindir5)
        self.assertEqual(r5.returncode, 0, r5.stderr)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", r5.stdout)
        self.assertIn("STAT=0|0", r5.stdout)
        self.assertTrue(w.exists())
        r6 = self.run_script(wx)
        self.assertEqual(r6.returncode, 0, r6.stderr)
        self.assertIn("STAT=1|5", r6.stdout)
        self.assertFalse(w.exists())


    def test_round270_report_and_scan_tasks_bounded_and_deadline(self):
        note = "已达单次时间预算，已返回部分结果，剩余项目下次继续"
        for task in ("bigfiles", "oldfile", "dupscan"):
            script = self.export("script", task)
            self.assertIn("ADGOD_DEADLINE", script, task)
            self.assertIn("adgod_timeout 120 find", script, task)
            self.assertIn(note, script, task)
        apk = self.export("script", "apkclean")
        self.assertIn("ADGOD_DEADLINE", apk)
        self.assertIn("adgod_timeout 20 find", apk)
        self.assertIn(note, apk)
        sjk = self.export("script", "sjk")
        self.assertIn("ADGOD_DEADLINE", sjk)
        self.assertIn("adgod_timeout 30 find", sjk)
        self.assertIn('ADGOD_RM_TMP="$T" xargs -0 -n 256 sh -c', sjk)
        self.assertIn("PARTIAL=%s|0", sjk)
        self.assertIn(note, sjk)
        broken = self.export("script", "brokenlink")
        self.assertIn("adgod_timeout 60 find", broken)
        self.assertIn(note, broken)
        self.assertIn("timeout 30 du -sk /data/data/*", self.export("script", "apptop"))

    def test_round270_sjk_and_apkclean_deadline_skip_workers(self):
        self.write_cfg("config.md", "回收站=0\nSQLite额外优化=0\n")
        dbdir = self.user0 / "com.example.app" / "files" / "databases"
        dbdir.mkdir(parents=True)
        db = dbdir / "db0.db"
        db.write_bytes(b"SQLite format 3\x00" + b"x" * 10)
        bindir, log = self._incrementing_date_wrapper(start=1000, step=200)
        sqlite = bindir / "sqlite3"
        sqlite.write_text("#!/bin/sh\nprintf 'sqlite3 %s\\n' \"$*\" >> " + str(log) + "\nexit 0\n")
        sqlite.chmod(0o755)
        sjk = self.export("script", "sjk")
        r1 = self.run_script(sjk, bindir)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", r1.stdout)
        self.assertIn("STAT=0|0", r1.stdout)
        self.assertEqual([l for l in log.read_text().splitlines() if l.startswith("sqlite3 ")], [])
        bindir2 = self.root / "bin_sjk_ok"
        bindir2.mkdir()
        sqlite2 = bindir2 / "sqlite3"
        sqlite2.write_text("#!/bin/sh\nexit 0\n")
        sqlite2.chmod(0o755)
        r2 = self.run_script(sjk, bindir2)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("PARTIAL=1|0", r2.stdout)
        self.assertIn("STAT=1|0", r2.stdout)

        download = self.sd / "Download"
        download.mkdir(parents=True)
        apk = download / "p.apk"
        apk.write_bytes(b"apk!")
        bindir3, _log3 = self._incrementing_date_wrapper(start=1000, step=200)
        apk_script = self.export("script", "apkclean")
        r3 = self.run_script(apk_script, bindir3)
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", r3.stdout)
        self.assertIn("STAT=0|0", r3.stdout)
        self.assertTrue(apk.exists())
        r4 = self.run_script(apk_script)
        self.assertEqual(r4.returncode, 0, r4.stderr)
        self.assertIn("PARTIAL=1|4", r4.stdout)
        self.assertIn("STAT=1|4", r4.stdout)
        # apkclean 为可勾选任务，通用入口只统计不删除。
        self.assertTrue(apk.exists())

    def test_round270_brokenlink_timeout_emits_budget_note(self):
        (self.sd / "broken").symlink_to(self.sd / "missing")
        bindir = self.root / "bin_bl"
        bindir.mkdir()
        timeout = bindir / "timeout"
        timeout.write_text("#!/bin/sh\nprintf 'timeout %s\\n' \"$*\" >> '" + str(self.root) + "/bl.log'\nexit 124\n")
        timeout.chmod(0o755)
        script = self.export("script", "brokenlink")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", result.stdout)
        self.assertIn("STAT=0|0", result.stdout)
        calls = (self.root / "bl.log").read_text().splitlines()
        self.assertTrue(any(l.startswith("timeout 60 find ") for l in calls), calls)


    def test_round271_dex2_dbvacuum_corpse_deadline_guards(self):
        note = "已达单次时间预算，已返回部分结果，剩余项目下次继续"
        dex = self.export("script", "dex2")
        self.assertIn("ADGOD_DEADLINE", dex)
        self.assertIn("adgod_timeout 10 pm list packages -3", dex)
        self.assertIn("if adgod_deadline_hit; then break; fi;", dex)
        self.assertIn(note, dex)
        vac = self.export("script", "dbvacuum")
        self.assertIn("ADGOD_DEADLINE", vac)
        self.assertIn("if adgod_deadline_hit; then break; fi;", vac)
        self.assertIn("adgod_timeout 30 sqlite3", vac)
        self.assertIn("adgod_timeout 120 sqlite3", vac)
        self.assertIn(note, vac)
        corpse = self.export("script", "corpse")
        self.assertIn("ADGOD_DEADLINE", corpse)
        self.assertIn("if adgod_deadline_hit; then break; fi;", corpse)
        self.assertIn(note, corpse)

        # dex2：预算在首包编译前过期 -> cmd 不被调用，输出预算提示。
        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=com.test.*\n强制重新编译=1\n加速编译=0\n")
        bindir, log = self._incrementing_date_wrapper(start=1000, step=250)
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.test.app\\r\\n'\n")
        pm.chmod(0o755)
        cmd = bindir / "cmd"
        cmd.write_text("#!/bin/sh\nprintf 'cmd %s\\n' \"$*\" >> '" + str(log) + "'\nexit 0\n")
        cmd.chmod(0o755)
        r1 = self.run_script(dex, bindir)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertIn(note, r1.stdout)
        self.assertIn("STAT=0|0", r1.stdout)
        self.assertEqual([l for l in log.read_text().splitlines() if l.startswith("cmd ")], [])
        bindir2 = self.root / "bin_dex_ok"
        bindir2.mkdir()
        (bindir2 / "pm").write_text("#!/bin/sh\nprintf 'package:com.test.app\\r\\n'\n")
        (bindir2 / "pm").chmod(0o755)
        cmd2 = bindir2 / "cmd"
        cmd2.write_text("#!/bin/sh\nexit 0\n")
        cmd2.chmod(0o755)
        r2 = self.run_script(dex, bindir2)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("编译 com.test.app", r2.stdout)
        self.assertIn("STAT=1|0", r2.stdout)

        # dbvacuum：预算过期不调用 sqlite3。
        dbdir = self.data / "data" / "com.example.app" / "databases"
        dbdir.mkdir(parents=True)
        (dbdir / "main.db").write_bytes(b"sqlite-data")
        bindir3, log3 = self._incrementing_date_wrapper(start=1000, step=250)
        sq = bindir3 / "sqlite3"
        sq.write_text("#!/bin/sh\nprintf 'sqlite3 %s\\n' \"$*\" >> '" + str(log3) + "'\nexit 0\n")
        sq.chmod(0o755)
        r3 = self.run_script(vac, bindir3)
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertIn(note, r3.stdout)
        self.assertIn("STAT=0|0", r3.stdout)
        self.assertEqual([l for l in log3.read_text().splitlines() if l.startswith("sqlite3 ")], [])


    def test_round273_trash_core_split_omits_consume_on_move_paths(self):
        # 规则垃圾移动/回收站列表只需核心函数：不再携带 adgod_consume_index（每条
        # xargs worker 的 sh -c 脚本少约 20KB），恢复/清空/勾选仍走完整版。
        import base64 as _b64
        self.write_cfg("config.md", "回收站=1\n")
        move = self.export("script", "trash1")
        tl = self.export("trashlist")
        restore = self.export("trashrestore")
        empty = self.export("trashempty")
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        dl = self.sd / "Download"
        dl.mkdir()
        target = dl / "pkg0.apk"
        target.write_bytes(b"z")
        selected_del = self.export("delete", "apkclean", "/storage/emulated/0/Download/pkg0.apk")
        consume_mark = 'adgod_consume_index() {'
        consume_body = 'adgod_pre_sum=$(awk -F"$ADGOD_TAB" -v marksf='

        for name, script in (("move", move), ("delete", selected_del)):
            self.assertIn("adgod_trash_move_locked", script, name)
            self.assertNotIn(consume_mark, script, name)
            self.assertNotIn(consume_body, script, name)
            self.assertNotIn("adgod_selected()", script, name)
        # 第 284 轮：回收站列表也是纯读取路径，不再携带移动函数库，只保留核心锁/解析。
        self.assertIn("adgod_lock_index() {", tl)
        self.assertIn("adgod_lock_index || exit 1;", tl)
        self.assertNotIn("adgod_trash_move_locked", tl)
        self.assertNotIn("adgod_index_append_open() {", tl)
        self.assertNotIn(consume_mark, tl)
        self.assertNotIn(consume_body, tl)
        self.assertNotIn("adgod_selected()", tl)
        for name, script in (("trashrestore", restore), ("trashempty", empty)):
            self.assertIn(consume_mark, script, name)
        # 第 285 轮：消费函数按模式生成——restore 只带恢复快路径，delete/empty 只带删除与清理路径。
        # 第 291 轮：恢复/清空共用的单次索引扫描 awk 通过 chunkv 区分分片(128)/单文件('')。
        restore_body = '-v chunkv=128'
        delete_body = "-v chunkv=''"
        self.assertIn(restore_body, restore)
        self.assertNotIn(delete_body, restore)
        self.assertNotIn('adgod_del_fast', restore)
        self.assertNotIn('adgod_purge=1', restore)
        self.assertIn(delete_body, empty)
        self.assertNotIn(restore_body, empty)
        self.assertNotIn('adgod_rp_marks', empty)
        # 只含核心函数的回收站列表脚本比恢复/清空脚本短 8KB 以上。
        self.assertLess(len(tl) + 8000, len(restore))
        self.assertLess(len(tl) + 8000, len(empty))

        # 移动仍批量入索引：40 个文件全部进回收站并写出 V2 记录。
        sources = set()
        for i in range(40):
            p = bulk / f"m{i}.tmp"
            p.write_bytes(b"m")
            sources.add(str(p))
        result = self.run_script(move)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=41|0", result.stdout)
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 40, records)
        moved_orig = {_b64.b64decode(l.split("\t")[2]).decode() for l in records}
        self.assertTrue(sources.issubset(moved_orig))

        # 恢复脚本仍携带 consume：全部恢复回原路径。
        restored = self.run_script(restore)
        self.assertEqual(restored.returncode, 0, restored.stderr)
        for p in sources:
            self.assertTrue(Path(p).exists(), p)
        self.assertTrue(target.exists())


    def _batch_fixture(self):
        (self.sd / "Download" / ".tmp").mkdir(parents=True, exist_ok=True)
        for i in range(6):
            (self.sd / "Download" / ".tmp" / f"p{i}.tmp").write_bytes(b"p" * (10 + i))
        (self.sd / "tmp").mkdir(parents=True, exist_ok=True)
        for i in range(4):
            (self.sd / "tmp" / f"s{i}.swp").write_bytes(b"s" * (5 + i))
        (self.sd / "Download" / "empty.log").write_bytes(b"")
        (self.sd / ".thumbnails").mkdir(parents=True, exist_ok=True)
        for i in range(5):
            (self.sd / ".thumbnails" / f"t{i}.png").write_bytes(b"t" * (20 + i))

    def _wipe_batch_fixture(self, keep_index=False):
        import shutil
        for name in ("Download", "tmp", ".thumbnails", ".adgod-trash"):
            p = self.sd / name
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            elif p.exists() or p.is_symlink():
                p.unlink()
        if not keep_index and self.index_dir.is_dir():
            for p in self.index_dir.glob("*"):
                if p.is_file() and not p.is_symlink():
                    p.unlink()

    def _sum_stats(self, text):
        import re as _re
        n = b = 0
        for m in _re.finditer(r"(?m)^\s*STAT=(\d+)\|(\d+)\s*$", text):
            n += int(m.group(1))
            b += int(m.group(2))
        return n, b

    def test_round274_batch_script_shares_single_prelude(self):
        # 一键批量清理：公共函数前奏只注入一次，任务体在子 shell 中继承函数定义。
        # 旧实现每个任务都带完整前奏（约 50~96KB），13 项任务脚本约 1.2MB。
        ids = ["trash1", "scan", "empty", "logcat", "app", "system", "wx", "qq",
               "dy", "emptydir", "thumbclean", "logfiles", "dupscan", "apkclean", "scan"]
        self.write_cfg("config.md", "回收站=1\n")
        batch = self.export("batch", *ids)
        # logfiles 属于需逐项勾选任务，通用批量入口只跳过（不执行）。
        unique_ids = ["trash1", "scan", "empty", "logcat", "app", "system", "wx", "qq",
                      "dy", "emptydir", "thumbclean"]
        per_task = sum(len(self.export("script", i)) for i in unique_ids)
        self.assertEqual(batch.count("adgod_sumv() {"), 1)
        self.assertEqual(batch.count("adgod_rm_list() {"), 1)
        self.assertEqual(batch.count("adgod_rmdir_list() {"), 1)
        self.assertIn("adgod_batch_lock=1; adgod_lock_index || adgod_batch_lock=0;", batch)
        prefix = ("[ \"${adgod_batch_lock:-1}\" != 0 ] || "
                  "{ echo '回收站索引锁不可用，任务未执行' >&2; exit 1; }; "
                  "ADGOD_EST=0; ADGOD_TAG=''; ")
        self.assertEqual(batch.count(prefix), len(unique_ids), batch.count(prefix))
        self.assertIn("已跳过只读分析及需逐项勾选的任务: logfiles、dupscan、apkclean", batch)
        # 回收站单选脚本各带一份库文本后差距缩小，批量仍保持 4 倍以上共享优势。
        self.assertLess(len(batch) * 4, per_task, (len(batch), per_task))
        # 单项脚本仍保留原有完整前奏（脚本逐字节不变）。
        single = self.export("script", "scan")
        self.assertEqual(single.count("adgod_sumv() {"), 1)
        self.assertIn("adgod_lock_index || exit 1; adgod_unlock_index; ", single)
        self.assertIn("ADGOD_EST=0; ADGOD_TAG=''; ", single)
        # 非回收站模式同样只共享一份前奏。
        self.write_cfg("config.md", "回收站=0\n")
        batch0 = self.export("batch", "scan", "empty", "thumbclean")
        self.assertEqual(batch0.count("adgod_rm_list() {"), 1)
        self.assertNotIn("adgod_batch_lock=1;", batch0)

        # 共享前奏的批量脚本与逐项脚本在回收站模式下结果一致。
        self.write_cfg("config.md", "回收站=1\n")
        mini = self.export("batch", "scan", "empty", "thumbclean", "dupscan")
        self._batch_fixture()
        single_n = single_b = 0
        for task in ("scan", "empty", "thumbclean"):
            r = self.run_script(self.export("script", task))
            self.assertEqual(r.returncode, 0, r.stderr)
            n, b = self._sum_stats(r.stdout)
            single_n += n
            single_b += b
        self.assertGreater(single_n, 0)
        index = self.index_dir / "index.tsv"
        single_orig = {l.split("\t")[2] for l in index.read_text().splitlines()
                       if l.startswith("ADGOD_TRASH_V2\t")}
        self.assertEqual(len(single_orig), single_n)
        self._wipe_batch_fixture()
        self._batch_fixture()
        rb = self.run_script(mini)
        self.assertEqual(rb.returncode, 0, rb.stderr)
        self.assertEqual(self._sum_stats(rb.stdout), (single_n, single_b))
        self.assertIn("已跳过只读分析及需逐项勾选的任务: dupscan", rb.stdout)
        batch_orig = {l.split("\t")[2] for l in index.read_text().splitlines()
                      if l.startswith("ADGOD_TRASH_V2\t")}
        self.assertEqual(batch_orig, single_orig)
        # 锁探测失败：不中止整批，逐项以退出码 1 报失败且不移任何文件。
        self._wipe_batch_fixture()
        self._batch_fixture()
        bindir = self.root / "bin_noflock"
        bindir.mkdir()
        flock = bindir / "flock"
        flock.write_text("#!/bin/sh\nexit 1\n")
        flock.chmod(0o755)
        rl = self.run_script(mini, bindir)
        self.assertEqual(rl.returncode, 1, rl.stdout + rl.stderr)
        self.assertIn("任务失败：scan（退出码 1）", rl.stderr)
        self.assertIn("任务失败：thumbclean（退出码 1）", rl.stderr)
        self.assertIn("回收站索引锁不可用，任务未执行", rl.stderr)
        self.assertIn("批量清理结束，但有任务失败", rl.stdout)
        self.assertTrue((self.sd / "Download" / ".tmp" / "p0.tmp").exists())
        self.assertTrue((self.sd / ".thumbnails" / "t0.png").exists())


    def test_round275_rm_list_specialized_per_trash_variant(self):
        # prelude(false) 恒设 ADGOD_TRASH=0、prelude(true) 恒设 ADGOD_TRASH=1，
        # adgod_rm_list 不再同时携带两种模式的 worker（回收站移动 worker 约 12KB）。
        import base64 as _b64
        marker_trash = "adgod_trash_move_locked_b64"
        marker_rm = 'adgod_meta=$(exec 6>&1;'
        check = 'if [ "$ADGOD_TRASH"'
        self.write_cfg("config.md", "回收站=0\n")
        plain = self.export("script", "scan")
        self.assertNotIn(check, plain)
        self.assertNotIn(marker_trash, plain)
        self.assertIn(marker_rm, plain)
        self.assertIn("adgod_p='-P 4'", plain)
        self.assertLess(len(plain), 46000)
        self.write_cfg("config.md", "回收站=1\n")
        trash = self.export("script", "scan")
        self.assertNotIn(check, trash)
        self.assertIn(marker_trash, trash)
        self.assertNotIn(marker_rm, trash)
        self.assertNotIn("adgod_p='-P 4'", trash)
        self.assertLess(len(trash), 86000)
        # 预估与勾选删除随配置分派到对应变体；第 280 轮起预估脚本只带预估 worker。
        self.write_cfg("config.md", "回收站=0\n")
        est = self.export("estimate", "scan")
        self.assertNotIn(marker_trash, est)
        self.assertNotIn(marker_rm, est)
        self.assertIn("if adgod_szall=$(stat -c %s -- \"$@\" 2>/dev/null); then ", est)
        self.assertIn("adgod_p='-P 4'", est)
        del_plain = self.export("delete", "apkclean", "/storage/emulated/0/Download/x.apk")
        self.assertNotIn(marker_trash, del_plain)
        # 第 283 轮：勾选删除脚本自带删除路径，不再携带未引用的 adgod_rm_list 执行 worker。
        self.assertNotIn(marker_rm, del_plain)
        self.write_cfg("config.md", "回收站=1\n")
        del_trash = self.export("delete", "apkclean", "/storage/emulated/0/Download/x.apk")
        self.assertIn(marker_trash, del_trash)
        self.assertNotIn(marker_rm, del_trash)

        # 行为不变：非回收站直接删除、回收站入索引、预估不删除。
        (self.sd / "tmp").mkdir(parents=True, exist_ok=True)
        f1 = self.sd / "tmp" / "a.tmp"
        f1.write_bytes(b"a" * 10)
        self.write_cfg("config.md", "回收站=0\n")
        r1 = self.run_script(self.export("script", "scan"))
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertFalse(f1.exists())
        self.assertIn("STAT=1|10", r1.stdout)
        self.assertFalse((self.sd / ".adgod-trash").exists())

        f2 = self.sd / "tmp" / "b.tmp"
        f2.write_bytes(b"b" * 20)
        self.write_cfg("config.md", "回收站=1\n")
        r2 = self.run_script(self.export("script", "scan"))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertFalse(f2.exists())
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 1, records)
        self.assertEqual(_b64.b64decode(records[0].split("\t")[2]).decode(), str(f2))

        f3 = self.sd / "tmp" / "c.tmp"
        f3.write_bytes(b"c" * 30)
        self.write_cfg("config.md", "回收站=0\n")
        r3 = self.run_script(self.export("estimate", "scan"))
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertTrue(f3.exists())
        self.assertIn("STAT=1|30", r3.stdout)


    def test_round276_whitelist_block_only_for_trash1(self):
        # 只有 trash1 运行时会把 ADGOD_WHITE_LIST 指向白名单文件；其他任务脚本
        # 不再嵌入 WHITE_SKIP_CASE（~4.5KB × 多个 worker），每脚本再省约 27.5KB。
        marker = "adgod_wmode"
        for trash in ("0", "1"):
            self.write_cfg("config.md", f"回收站={trash}\n")
            # trash1 保留白名单保护。
            t1 = self.export("script", "trash1")
            self.assertIn(marker, t1)
            self.assertIn("adgod_fc_dir=", t1)
            self.assertIn('if [ -n "$ADGOD_WHITE_LIST" ]', t1)
            self.assertIn(marker, self.export("estimate", "trash1"))
            # 其他任务无白名单代码。
            for task in ("scan", "empty", "emptydir", "thumbclean", "logcat", "app"):
                script = self.export("script", task)
                self.assertNotIn(marker, script, f"{task}:{trash}")
                self.assertNotIn("adgod_fc_dir=", script, f"{task}:{trash}")
                self.assertEqual(script.count("ADGOD_WHITE_LIST"), 2, f"{task}:{trash}")
            for mode_args in (("estimate", "scan"), ("scanlist", "apkclean"),
                              ("scanlist", "dupscan"),
                              ("delete", "apkclean", "/storage/emulated/0/Download/x.apk")):
                other = self.export(*mode_args)
                self.assertNotIn(marker, other, mode_args)
            # 批量清理：只要包含 trash1 才注入白名单块。
            with_t1 = self.export("batch", "trash1", "scan")
            self.assertIn(marker, with_t1)
            no_t1 = self.export("batch", "scan", "empty")
            self.assertNotIn(marker, no_t1)
        self.write_cfg("config.md", "回收站=0\n")
        self.assertLess(len(self.export("script", "scan")), 18000)
        self.write_cfg("config.md", "回收站=1\n")
        self.assertLess(len(self.export("script", "scan")), 59000)
        self.assertLess(len(self.export("batch", "scan", "empty")), 62000)

        # 白名单行为仍然生效：trash1 保留白名单目录内文件，移动其余。
        keep_dir = self.sd / ".thumbnails" / "keep"
        keep_dir.mkdir(parents=True)
        keep = keep_dir / "stay.tmp"
        keep.write_bytes(b"k")
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        moved = bulk / "move.tmp"
        moved.write_bytes(b"m")
        self.write_cfg("whitelist.md", "/storage/emulated/0/.thumbnails/keep\n")
        r = self.run_script(self.export("script", "trash1"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(keep.exists())
        self.assertFalse(moved.exists())
        # 1 个文件入回收站 + 变空的 bulk 目录被清掉。
        self.assertIn("STAT=2|0", r.stdout)
        self.assertTrue(bulk.exists() is False)
        # 非 trash1 任务不使用白名单（与移除前 ADGOD_WHITE_LIST 恒为空一致）：
        # 白名单列出的目录内空文件仍被 empty 任务清理。
        (self.sd / "tmp").mkdir(parents=True, exist_ok=True)
        empty_in_listed = self.sd / "tmp" / "zero.bin"
        empty_in_listed.write_bytes(b"")
        self.write_cfg("whitelist.md", "/storage/emulated/0/tmp\n")
        self.write_cfg("config.md", "回收站=0\n")
        re = self.run_script(self.export("script", "empty"))
        self.assertEqual(re.returncode, 0, re.stderr)
        self.assertFalse(empty_in_listed.exists())
        self.assertTrue(keep.exists())


    def test_round277_prune_rmdir_and_mv_list_per_task(self):
        # adgod_rmdir_list 只被 empty/emptydir（以及预估 trash1 对应分支）调用，adgod_mv_list 只被
        # guilei/mover 规则体调用；其余任务与勾选脚本不再携带这两个定义（共约 6.2KB）。
        rmdir_def = "adgod_rmdir_list() {"
        mv_def = "adgod_mv_list() {"
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/q_src|/storage/emulated/0/Download/q_dst\n")
        self.write_cfg("mounter_mover.md",
                       "/storage/emulated/0/Download/j_src|/storage/emulated/0/Download/j_dst\n")
        for trash in ("0", "1"):
            self.write_cfg("config.md", f"回收站={trash}\n")
            for task in ("scan", "logcat", "app", "system", "wx", "qq", "dy",
                         "dex2", "sjk", "thumbclean", "logfiles", "memtrim"):
                script = self.export("script", task)
                self.assertNotIn(rmdir_def, script, f"{task}:{trash}")
                self.assertNotIn(mv_def, script, f"{task}:{trash}")
            # empty 执行/预估都调用 adgod_rmdir_list；emptydir/trash1 执行脚本第 279 轮起
            # 改走各自的爬升 worker，仅预估脚本调用 adgod_rmdir_list（第 283 轮按引用裁剪）。
            empty_script = self.export("script", "empty")
            self.assertIn(rmdir_def, empty_script, f"empty:{trash}")
            self.assertNotIn(mv_def, empty_script, f"empty:{trash}")
            for task in ("empty", "emptydir", "trash1"):
                est = self.export("estimate", task)
                self.assertIn(rmdir_def, est, f"{task}:{trash}")
                self.assertNotIn(mv_def, est, f"{task}:{trash}")
            for task in ("emptydir", "trash1"):
                script = self.export("script", task)
                self.assertNotIn(rmdir_def, script, f"{task}:{trash}")
                self.assertNotIn(mv_def, script, f"{task}:{trash}")
            for task in ("guilei", "mover"):
                script = self.export("script", task)
                self.assertIn(mv_def, script, f"{task}:{trash}")
                self.assertNotIn(rmdir_def, script, f"{task}:{trash}")
            scanlist = self.export("scanlist", "apkclean")
            self.assertNotIn(rmdir_def, scanlist)
            self.assertNotIn(mv_def, scanlist)
            delete = self.export("delete", "apkclean", "/storage/emulated/0/Download/x.apk")
            self.assertNotIn(rmdir_def, delete)
            self.assertNotIn(mv_def, delete)
            plain_batch = self.export("batch", "scan", "memtrim", "logcat")
            self.assertNotIn(rmdir_def, plain_batch)
            self.assertNotIn(mv_def, plain_batch)
            full_batch = self.export("batch", "scan", "empty", "guilei")
            self.assertIn(rmdir_def, full_batch)
            self.assertIn(mv_def, full_batch)
        # 体积：常用单任务脚本进一步缩小。
        self.write_cfg("config.md", "回收站=0\n")
        self.assertLess(len(self.export("script", "memtrim")), 10500)
        self.assertLess(len(self.export("script", "scan")), 12500)
        self.write_cfg("config.md", "回收站=1\n")
        self.assertLess(len(self.export("script", "scan")), 53000)

        # 行为：剪掉定义不影响使用者。
        # guilei 仍按 file_sort.md 归档。
        src = self.sd / "Download" / "src"
        dst = self.sd / "Download" / "dst"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        for i in range(5):
            (src / f"f{i}.txt").write_text(f"v{i}")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src|/storage/emulated/0/Download/dst\n")
        mv = self.run_script(self.export("script", "guilei"))
        self.assertEqual(mv.returncode, 0, mv.stderr)
        self.assertEqual(list(src.iterdir()), [])
        self.assertEqual(len(list(dst.iterdir())), 5)
        # empty 仍通过 adgod_rmdir_list 删除扫描时空的目录（嵌套空目录需 emptydir）。
        lonely = self.sd / "tmp" / "lonely"
        lonely.mkdir(parents=True, exist_ok=True)
        nested = self.sd / "tmp" / "emptydir" / "sub"
        nested.mkdir(parents=True, exist_ok=True)
        self.write_cfg("config.md", "回收站=0\n")
        empty = self.run_script(self.export("script", "empty"))
        self.assertEqual(empty.returncode, 0, empty.stderr)
        self.assertFalse(lonely.exists())
        self.assertFalse(nested.exists())
        # emptydir 仍可清理深层空目录。
        deep = self.sd / "deep" / "a" / "b" / "c"
        deep.mkdir(parents=True)
        ed = self.run_script(self.export("script", "emptydir"))
        self.assertEqual(ed.returncode, 0, ed.stderr)
        self.assertFalse((self.sd / "deep" / "a").exists())


    def test_round278_estimate_branch_only_in_estimate_scripts(self):
        # 预估分支只在可能以 ADGOD_EST=1 运行的脚本（分析/预估）里注入；
        # 执行脚本固定 ADGOD_EST=0，adgod_rm_list/adgod_rmdir_list/adgod_mv_list
        # 的预估 worker 不再注入。
        est_rm = "if adgod_szall=$(stat -c %s -- \"$@\" 2>/dev/null); then "
        est_rmdir = "adgod_rcn="
        est_mv = 'adgod_countv "$adgod_l"'
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/g_src|/storage/emulated/0/Download/g_dst\n")
        self.write_cfg("mounter_mover.md",
                       "/storage/emulated/0/Download/j_src|/storage/emulated/0/Download/j_dst\n")
        exec_tasks = ("scan", "memtrim", "logcat", "app", "system", "wx", "qq",
                      "dy", "dex2", "sjk", "f2fs", "thumbclean", "dbvacuum")
        rmdir_tasks = ("empty", "emptydir", "trash1")
        mv_tasks = ("guilei", "mover")
        for trash in ("0", "1"):
            self.write_cfg("config.md", f"回收站={trash}\n")
            for task in exec_tasks + rmdir_tasks + mv_tasks:
                script = self.export("script", task)
                self.assertNotIn(est_rm, script, f"{task}:{trash}")
                self.assertNotIn(est_rmdir, script, f"{task}:{trash}")
                self.assertNotIn(est_mv, script, f"{task}:{trash}")
                self.assertIn("ADGOD_EST=0; ADGOD_TAG=''; ", script, f"{task}:{trash}")
            # 分析/勾选任务在 scriptFor 里强制 est=true；第 283 轮起只保留实际调用的定义：
            # apkclean 会调 adgod_rm_list，dupscan/oldfile/bigfiles 不调（其预估 worker 不再注入）。
            self.assertIn(est_rm, self.export("script", "apkclean"), f"apkclean:{trash}")
            for task in ("dupscan", "oldfile", "bigfiles"):
                self.assertNotIn(est_rm, self.export("script", task), f"{task}:{trash}")
            # 预估脚本按需保留各自用到的预估分支。
            est_scan = self.export("estimate", "scan")
            self.assertIn(est_rm, est_scan)
            self.assertNotIn(est_rmdir, est_scan)
            self.assertNotIn(est_mv, est_scan)
            for task in rmdir_tasks:
                est = self.export("estimate", task)
                self.assertIn(est_rmdir, est, f"{task}:{trash}")
                self.assertNotIn(est_mv, est, f"{task}:{trash}")
                if task in ("empty", "trash1"):
                    self.assertIn(est_rm, est, f"{task}:{trash}")
                else:
                    self.assertNotIn(est_rm, est, f"{task}:{trash}")
            for task in mv_tasks:
                est = self.export("estimate", task)
                self.assertNotIn(est_rm, est, f"{task}:{trash}")
                self.assertNotIn(est_rmdir, est, f"{task}:{trash}")
                # 第 365 轮：预估版直接 find 管道 NUL 计数，不再调用 adgod_mv_list/est_mv。
                self.assertNotIn(est_mv, est, f"{task}:{trash}")
                self.assertNotIn("adgod_mv_list() {", est, f"{task}:{trash}")
                self.assertIn("adgod_fcnt() {", est, f"{task}:{trash}")
            # 批处理与勾选删除固定 ADGOD_EST=0，不带预估分支。
            batch_all = self.export("batch", "scan", "empty", "guilei", "trash1")
            self.assertNotIn(est_rm, batch_all)
            self.assertNotIn(est_rmdir, batch_all)
            self.assertNotIn(est_mv, batch_all)
            delete = self.export("delete", "apkclean", "/storage/emulated/0/Download/x.apk")
            self.assertNotIn(est_rm, delete)
            self.assertNotIn(est_rmdir, delete)
            self.assertNotIn(est_mv, delete)

        # 体积：执行脚本每份再省约 2.4KB（trash1 更多，含白名单预估 worker 约 15KB）。
        self.write_cfg("config.md", "回收站=0\n")
        self.assertLess(len(self.export("script", "scan")), 9500)
        self.assertLess(len(self.export("script", "memtrim")), 7800)
        self.assertLess(len(self.export("script", "trash1")), 33000)
        self.assertLess(len(self.export("batch", "scan", "memtrim", "logcat")), 12000)
        self.write_cfg("config.md", "回收站=1\n")
        self.assertLess(len(self.export("script", "scan")), 50500)
        self.assertLess(len(self.export("script", "trash1")), 73500)

        # 行为：预估分支仍在预估脚本里生效（guilei 只统计不移动）。
        self.write_cfg("config.md", "回收站=0\n")
        gsrc = self.sd / "Download" / "g_src"
        gdst = self.sd / "Download" / "g_dst"
        gsrc.mkdir(parents=True)
        for i in range(3):
            (gsrc / f"g{i}.txt").write_text(f"g{i}")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/g_src|/storage/emulated/0/Download/g_dst\n")
        rg = self.run_script(self.export("estimate", "guilei"))
        self.assertEqual(rg.returncode, 0, rg.stderr)
        self.assertEqual(len(list(gsrc.iterdir())), 3)
        self.assertFalse(gdst.exists())
        self.assertIn("STAT=3|0", rg.stdout)
        # 执行脚本（无预估分支）仍按规则移动文件。
        rm = self.run_script(self.export("script", "guilei"))
        self.assertEqual(rm.returncode, 0, rm.stderr)
        self.assertEqual(list(gsrc.iterdir()), [])
        self.assertEqual(len(list(gdst.iterdir())), 3)
        self.assertIn("STAT=3|0", rm.stdout)


    def test_round279_task_body_est_branch_pruned_per_mode(self):
        # 任务体也按 est 只生成可达分支：执行脚本固定 ADGOD_EST=0，预估/分析固定 1。
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/g_src|/storage/emulated/0/Download/g_dst\n")
        self.write_cfg("mounter_mover.md",
                       "/storage/emulated/0/Download/j_src|/storage/emulated/0/Download/j_dst\n")
        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=app\n加速编译=1\n强制重新编译=1\n")
        for trash in ("0", "1"):
            self.write_cfg("config.md", f"回收站={trash}\n")
            # 每个任务：执行脚本只留执行分支，预估脚本只留预估分支。
            exec_only = {
                "trash1": "adgod_tdn=",
                "logcat": "logcat -c -b",
                "f2fs": "f2fs_io gc",
                "dex2": "cmd package compile",
                "sjk": "adgod_dok=",
                "dbvacuum": "PRAGMA wal_checkpoint(TRUNCATE)",
                "memtrim": "drop_caches",
                "emptydir": "adgod_edn=",
            }
            est_only = {
                "trash1": 'adgod_rmdir_list "$L2"',
                "logcat": "预估",
                "f2fs": "预估：TRIM/GC 不产生可统计文件",
                "dex2": "预估可编译应用",
                "sjk": "预估可优化数据库",
                "dbvacuum": "可优化数据库 $c 个（预估）",
                "memtrim": "预估：内存整理不删文件",
                "emptydir": 'adgod_rmdir_list "$L2"',
            }
            for task, marker in exec_only.items():
                script = self.export("script", task)
                self.assertIn(marker, script, f"{task}:{trash}")
                if task == "logcat":
                    self.assertNotIn("预估", script, f"{task}:{trash}")
                else:
                    self.assertNotIn(est_only[task], script, f"{task}:{trash}")
                est = self.export("estimate", task)
                self.assertNotIn(marker, est, f"{task}:{trash}")
                if task == "logcat":
                    self.assertNotIn("logcat -c", est, f"{task}:{trash}")
                else:
                    self.assertIn(est_only[task], est, f"{task}:{trash}")
            # guilei/mover：执行才 mkdir/mv，预估只统计。
            for task, src, dst in (("guilei", "g_src", "g_dst"),
                                    ("mover", "j_src", "j_dst")):
                script = self.export("script", task)
                self.assertIn(f"mkdir -p '/storage/emulated/0/Download/{dst}'", script)
                self.assertIn(f"then adgod_unique_dest '/storage/emulated/0/Download/{dst}'", script)
                self.assertNotIn("else [ -f ", script, task)
                est = self.export("estimate", task)
                self.assertIn(f"else [ -f '/storage/emulated/0/Download/{src}' ]", est)
                self.assertNotIn(f"mkdir -p '/storage/emulated/0/Download/{dst}'", est, task)
                self.assertNotIn(f"then adgod_unique_dest '/storage/emulated/0/Download/{dst}'", est, task)
            # 批处理恒为执行脚本，只带执行分支。
            batch = self.export("batch", "trash1", "logcat", "f2fs", "dex2", "sjk",
                                "dbvacuum", "memtrim", "emptydir", "guilei", "mover")
            for task, marker in exec_only.items():
                self.assertIn(marker, batch, task)
            self.assertNotIn("预估：TRIM/GC 不产生可统计文件", batch)
            self.assertNotIn("预估可编译应用", batch)
            self.assertNotIn("预估：内存整理不删文件", batch)
            self.assertNotIn("else [ -f ", batch)
        # 体积：预估脚本不带执行 worker（trash1 省约 5KB，emptydir/sjk/f2fs/dbvacuum 各约 1KB）。
        self.write_cfg("config.md", "回收站=0\n")
        self.assertLess(len(self.export("estimate", "trash1")), 42000)
        self.assertLess(len(self.export("estimate", "emptydir")), 13500)
        self.assertLess(len(self.export("estimate", "sjk")), 10500)
        self.assertLess(len(self.export("estimate", "f2fs")), 9800)
        self.assertLess(len(self.export("estimate", "dbvacuum")), 10200)
        self.assertLess(len(self.export("estimate", "memtrim")), 9700)
        self.assertLess(len(self.export("script", "dex2")), 8500)

        # 行为：预估仍只统计不删除，执行仍删除。
        anr = self.data / "anr"
        anr.mkdir(parents=True, exist_ok=True)
        crash = anr / "crash.log"
        crash.write_bytes(b"c" * 12)
        el = self.run_script(self.export("estimate", "logcat"))
        self.assertEqual(el.returncode, 0, el.stderr)
        self.assertIn("STAT=1|12", el.stdout)
        self.assertTrue(crash.exists())
        sl = self.run_script(self.export("script", "logcat"))
        self.assertEqual(sl.returncode, 0, sl.stderr)
        self.assertIn("STAT=1|12", sl.stdout)
        self.assertFalse(crash.exists())
        em = self.run_script(self.export("estimate", "memtrim"))
        self.assertEqual(em.returncode, 0, em.stderr)
        self.assertIn("STAT=0|0", em.stdout)
        ins = self.sd / "tmp" / "inner"
        ins.mkdir(parents=True, exist_ok=True)
        ee = self.run_script(self.export("estimate", "emptydir"))
        self.assertEqual(ee.returncode, 0, ee.stderr)
        self.assertTrue(ins.exists())
        self.assertIn("STAT=1|0", ee.stdout)


    def test_round280_estimate_scripts_drop_execute_workers(self):
        # 预估/分析脚本恒 ADGOD_EST=1：只保留三张列表函数的预估 worker，
        # 删除/移动执行 worker 与 uniqueMvFunction 定义不再注入。
        exec_workers = (
            'adgod_meta=$(exec 6>&1;',          # adgod_rm_list 数字 metadata 捕获
            "adgod_rdn=",                      # adgod_rmdir_list 执行 worker
            "adgod_mc=0",                      # adgod_mv_list 执行 worker
            "adgod_unique_dest() {",           # 只为执行 worker 服务
        )
        for trash in ("0", "1"):
            self.write_cfg("config.md", f"回收站={trash}\n")
            # 预估脚本不带任何执行 worker。
            for task in ("trash1", "scan", "empty", "emptydir", "guilei", "mover", "logcat", "sjk"):
                est = self.export("estimate", task)
                for mark in exec_workers:
                    self.assertNotIn(mark, est, f"{task}:{trash}:{mark}")
                self.assertIn("ADGOD_EST=1; ADGOD_TAG='[分析] '; ", est, f"{task}:{trash}")
            # 分析/勾选任务脚本也是 est，同样清理。
            for task in ("dupscan", "apkclean", "oldfile", "cachetop", "brokenlink"):
                script = self.export("script", task)
                for mark in exec_workers:
                    self.assertNotIn(mark, script, f"{task}:{trash}:{mark}")
        self.write_cfg("config.md", "回收站=0\n")
        for trash in ("0",):
            # 执行脚本仍保留各自需要的执行 worker；第 283 轮起未引用的定义会被裁剪。
            self.write_cfg("file_sort.md",
                           "/storage/emulated/0/Download/g_src|/storage/emulated/0/Download/g_dst\n")
            scan = self.export("script", "scan")
            self.assertIn(exec_workers[0], scan)
            empty = self.export("script", "empty")
            self.assertIn(exec_workers[1], empty)
            self.assertNotIn(exec_workers[3], empty)
            guilei = self.export("script", "guilei")
            self.assertIn(exec_workers[2], guilei)
            self.assertIn(exec_workers[3], guilei)
            # 批量恒为执行脚本。
            batch = self.export("batch", "scan", "empty", "guilei")
            for mark in exec_workers:
                self.assertIn(mark, batch, mark)
            # 勾选删除脚本自带删除路径，不再携带 adgod_rm_list 执行 worker。
            delete = self.export("delete", "apkclean", "/storage/emulated/0/Download/x.apk")
            self.assertNotIn(exec_workers[0], delete)
        # 体积：预估脚本去掉执行 worker 后大幅缩小。
        self.write_cfg("config.md", "回收站=0\n")
        self.assertLess(len(self.export("estimate", "scan")), 7200)
        self.assertLess(len(self.export("estimate", "trash1")), 20000)
        self.assertLess(len(self.export("estimate", "emptydir")), 6600)
        self.assertLess(len(self.export("estimate", "guilei")), 6000)
        self.assertLess(len(self.export("script", "dupscan")), 8300)

        # 行为：预估只统计不删除，执行删除。
        (self.sd / "tmp").mkdir(parents=True, exist_ok=True)
        f = self.sd / "tmp" / "est280.tmp"
        f.write_bytes(b"z" * 25)
        e = self.run_script(self.export("estimate", "scan"))
        self.assertEqual(e.returncode, 0, e.stderr)
        self.assertTrue(f.exists())
        self.assertIn("STAT=1|25", e.stdout)
        s = self.run_script(self.export("script", "scan"))
        self.assertEqual(s.returncode, 0, s.stderr)
        self.assertFalse(f.exists())
        self.assertIn("STAT=1|25", s.stdout)


    def test_round281_trash_core_functions_shared_via_lib_file(self):
        import base64 as _b64
        # 第 281 轮：回收站前奏只内嵌一份 trashCoreFunctions，写入临时文件后由
        # 当前 shell 与 xargs 移动 worker source，不再内嵌第二份(约 19KB)。
        self.write_cfg("config.md", "回收站=0\n")
        plain = self.export("script", "scan")
        self.assertNotIn("ADGOD_TRASH_LIB", plain)
        self.write_cfg("config.md", "回收站=1\n")
        for task in ("scan", "trash1", "empty"):
            script = self.export("script", task)
            self.assertEqual(script.count("adgod_lock_index() {"), 1, task)
            self.assertIn("ADGOD_TRASH_LIB", script, task)
            self.assertIn("ADGOD_TRASH_WORKER=1", script, task)
            self.assertIn('. "$ADGOD_TRASH_LIB" 2>/dev/null || exit 1;', script, task)
        batch = self.export("batch", "scan", "empty", "guilei")
        self.assertEqual(batch.count("adgod_lock_index() {"), 1)
        self.assertIn("ADGOD_TRASH_WORKER=1", batch)
        self.assertLess(len(self.export("script", "scan")), 31000)
        self.assertLess(len(self.export("script", "trash1")), 53500)
        self.assertLess(len(batch), 40000)

        # 动态：回收站移动仍写入索引，且函数库临时文件在退出时清理。
        (self.sd / "tmp").mkdir(parents=True, exist_ok=True)
        f1 = self.sd / "tmp" / "t281a.tmp"
        f1.write_bytes(b"a" * 11)
        r1 = self.run_script(self.export("script", "scan"))
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertFalse(f1.exists())
        self.assertIn("STAT=1|0", r1.stdout)
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 1, records)
        self.assertEqual(_b64.b64decode(records[0].split("\t")[2]).decode(), str(f1))
        self.assertEqual(list(self.restricted.glob(".adgod-tl.*")), [])

        # 批量两个回收站任务：函数库在子 shell 间共享，两任务都能移动文件。
        f2 = self.sd / "tmp" / "t281b.tmp"
        f2.write_bytes(b"b" * 7)
        f3 = self.sd / ".cache" / "t281c.tmp"
        f3.parent.mkdir(parents=True, exist_ok=True)
        f3.write_bytes(b"")
        rb = self.run_script(batch)
        self.assertEqual(rb.returncode, 0, rb.stderr)
        self.assertFalse(f2.exists())
        self.assertFalse(f3.exists())
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertGreaterEqual(len(records), 3, records)
        self.assertEqual(list(self.restricted.glob(".adgod-tl.*")), [])


    def test_round282_selection_protocol_shared_via_lib_file(self):
        # 第 282 轮：勾选协议函数只内嵌一份，写入 $T/.selib 后由顶层与 xargs worker source。
        self.write_cfg("config.md", "回收站=0\n")
        src_marker = '. "$ADGOD_SEL_LIB" 2>/dev/null || exit 1;'
        for task in ("apkclean", "dupscan", "oldfile", "cachetop", "brokenlink", "logfiles", "corpse"):
            sl = self.export("scanlist", task)
            self.assertEqual(sl.count("adgod_b64_canon() {"), 1, task)
            self.assertEqual(sl.count("adgod_emit_item() {"), 1, task)
            # cachetop/corpse 不使用 selectionRecordSplit，adgod_rec 至多一份。
            self.assertLessEqual(sl.count("adgod_rec() {"), 1, task)
            self.assertIn("ADGOD_SEL_LIB", sl, task)
            self.assertIn(src_marker, sl, task)
        for trash in ("0", "1"):
            self.write_cfg("config.md", f"回收站={trash}\n")
            for task in ("apkclean", "dupscan", "cachetop"):
                d = self.export("delete", task, "/storage/emulated/0/Download/x.apk")
                # 回收站模式下 trashCoreFunctions 自带一份 canon，加上勾选库共 2 份。
                self.assertEqual(d.count("adgod_b64_canon() {"), 2 if trash == "1" else 1, f"{task}:{trash}")
                self.assertEqual(d.count("adgod_emit_item() {"), 1, f"{task}:{trash}")
                self.assertIn("ADGOD_SEL_LIB", d, f"{task}:{trash}")
        self.write_cfg("config.md", "回收站=0\n")
        self.assertLess(len(self.export("scanlist", "apkclean")), 12500)
        # 第 308 轮：哈希 worker 加整批 sha256sum + 逐文件回退约多 0.9KB。
        self.assertLess(len(self.export("scanlist", "dupscan")), 15200)
        self.assertLess(len(self.export("scanlist", "cachetop")), 10000)
        self.assertLess(len(self.export("delete", "apkclean", "/storage/emulated/0/Download/x.apk")), 27500)
        self.assertLess(len(self.export("delete", "dupscan", "/storage/emulated/0/Download/x.apk")), 29000)

        # 动态：带空格与换行的文件名仍正确列出并删除（worker source 库文件路径）。
        download = self.sd / "Download"
        download.mkdir(parents=True, exist_ok=True)
        odd = download / "sp ace\n名.apk"
        odd.write_bytes(b"x" * 9)
        normal = download / "n.apk"
        normal.write_bytes(b"y" * 4)
        sl = self.run_script(self.export("scanlist", "apkclean"))
        self.assertEqual(sl.returncode, 0, sl.stderr)
        self.assertIn("ADGOD_SCAN_DONE", sl.stdout)
        self.assertEqual(self.parse_scan_items(sl.stdout), {str(odd), str(normal)})
        device_paths = [f"/storage/emulated/0/Download/{normal.name}"]
        script = self.export("delete", "apkclean", *device_paths)
        script = self.sandbox(script)
        for dev in device_paths:
            script = script.replace(base64.b64encode(dev.encode()).decode(),
                                    base64.b64encode(str(download / normal.name).encode()).decode())
        r = self.run_script(script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(normal.exists())
        self.assertTrue(odd.exists())
        self.assertIn("STAT=1|4", r.stdout)


    def test_round283_prune_unused_helper_definitions_per_script(self):
        # 第 283 轮：前奏通用辅助定义按实际引用裁剪（任务体与保留的函数都不引用的不再注入）。
        rm_def = "adgod_rm_list() {"
        sumv_def = "adgod_sumv() {"
        timeout_def = "adgod_timeout() {"
        unique_def = "adgod_unique_dest() {"
        rmdir_def = "adgod_rmdir_list() {"
        countv_def = "adgod_countv() {"
        pf_def = "adgod_pf() {"
        tab_set = "ADGOD_TAB=${ADGOD_TAB-}"
        line_def = "adgod_line_count() {"
        for trash in ("0", "1"):
            self.write_cfg("config.md", f"回收站={trash}\n")
            # 不调用列表函数的任务不再携带 4.1KB 的 adgod_rm_list 与其他未用辅助。
            for task in ("memtrim", "f2fs", "guilei", "mover"):
                s = self.export("script", task)
                self.assertNotIn(rm_def, s, f"{task}:{trash}")
                self.assertNotIn(sumv_def, s, f"{task}:{trash}")
                self.assertNotIn(unique_def, s, f"{task}:{trash}")
                self.assertNotIn(rmdir_def, s, f"{task}:{trash}")
            dex2 = self.export("script", "dex2")
            self.assertNotIn(rm_def, dex2, f"dex2:{trash}")
            self.assertIn(timeout_def, dex2, f"dex2:{trash}")
            sjk = self.export("script", "sjk")
            self.assertNotIn(rm_def, sjk, f"sjk:{trash}")
            # 第 419 轮：sjk 执行版不再使用 adgod_countv / adgod_sum_count，两者随裁剪移除。
            self.assertNotIn(countv_def, sjk, f"sjk:{trash}")
            self.assertNotIn("adgod_sum_count() {", sjk, f"sjk:{trash}")
            empty = self.export("script", "empty")
            self.assertIn(rmdir_def, empty, f"empty:{trash}")
            self.assertNotIn(unique_def, empty, f"empty:{trash}")
            scan = self.export("script", "scan")
            self.assertIn(rm_def, scan, f"scan:{trash}")
            self.assertIn(sumv_def, scan, f"scan:{trash}")
            # 第 411 轮：非回收站勾选删除已不再调用 line_count（回收站库源仍自带该定义）。
            delete = self.export("delete", "apkclean", "/storage/emulated/0/Download/x.apk")
            if trash == "1":
                self.assertIn(line_def, delete, f"delete:{trash}")
            else:
                self.assertNotIn(line_def, delete, f"delete:{trash}")
            self.assertIn(pf_def, delete, f"delete:{trash}")
            self.assertIn(tab_set, delete, f"delete:{trash}")
            for miss in (rm_def, sumv_def, timeout_def, unique_def, rmdir_def, countv_def):
                self.assertNotIn(miss, delete, f"delete:{trash}:{miss}")
            # 分析脚本只保留实际引用的。
            corpse = self.export("script", "corpse")
            self.assertIn(line_def, corpse, f"corpse:{trash}")
            self.assertNotIn(rm_def, corpse, f"corpse:{trash}")
            dupscan = self.export("script", "dupscan")
            self.assertIn(pf_def, dupscan, f"dupscan:{trash}")
            self.assertIn(tab_set, dupscan, f"dupscan:{trash}")
            self.assertNotIn(rm_def, dupscan, f"dupscan:{trash}")
            # 批量：并集引用，含 empty 则带 rmdir_list。
            batch = self.export("batch", "scan", "memtrim", "logcat")
            self.assertIn(rm_def, batch, f"batch:{trash}")
        # 体积：回收站=0 下不调用列表函数的脚本降到 <1KB~2.6KB。
        self.write_cfg("config.md", "回收站=0\n")
        self.assertLess(len(self.export("script", "memtrim")), 800)
        self.assertLess(len(self.export("script", "f2fs")), 1400)
        # 第 309 轮：emptydir 执行版改成按轮批处理 rmdir（+约 0.6KB，换掉每目录一个 rmdir 进程）。
        self.assertLess(len(self.export("script", "emptydir")), 3300)
        self.assertLess(len(self.export("script", "guilei")), 900)
        self.assertLess(len(self.export("script", "scan")), 7600)
        self.assertLess(len(self.export("delete", "apkclean", "/storage/emulated/0/Download/x.apk")), 24000)
        self.write_cfg("config.md", "回收站=1\n")
        self.assertLess(len(self.export("script", "scan")), 30000)
        self.assertLess(len(self.export("script", "trash1")), 42000)

        # 行为：裁剪后估计算与执行均正常。
        em = self.run_script(self.export("estimate", "memtrim"))
        self.assertEqual(em.returncode, 0, em.stderr)
        self.assertIn("STAT=0|0", em.stdout)
        (self.sd / "tmp").mkdir(parents=True, exist_ok=True)
        zero = self.sd / "tmp" / "z283.bin"
        zero.write_bytes(b"")
        lonely = self.sd / "tmp" / "lonely283"
        lonely.mkdir(parents=True, exist_ok=True)
        self.write_cfg("config.md", "回收站=0\n")
        r = self.run_script(self.export("script", "empty"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(zero.exists())
        self.assertFalse(lonely.exists())

    def test_round289_trim_pad_and_pkg_helpers_and_duplicate_pf(self):
        # 第 289 轮：回收站核心库不再携带批量 Base64 补位函数（下放到 move 库），
        # 包名解析按需只带 pkg_lines 或 pkg_index，勾选删除内嵌扫描不再重复 adgod_pf。
        for trash in ("0", "1"):
            self.write_cfg("config.md", f"回收站={trash}\n")
            # app/dex2 只需要 adgod_pkg_lines，corpse 只需要 adgod_pkg_index。
            for task in ("app", "dex2"):
                s = self.export("script", task)
                self.assertIn("adgod_pkg_lines() {", s, f"{task}:{trash}")
                self.assertNotIn("adgod_pkg_index() {", s, f"{task}:{trash}")
            corpse = self.export("script", "corpse")
            self.assertIn("adgod_pkg_index() {", corpse, trash)
            self.assertNotIn("adgod_pkg_lines() {", corpse, trash)
            # 勾选删除脚本只保留前奏的一份 adgod_pf。
            delete = self.export("delete", "apkclean", "/storage/emulated/0/Download/x.apk")
            self.assertEqual(delete.replace("'\\''", "'").count("adgod_pf() {"), 1, trash)
            self.assertIn("adgod_pf() {", delete, trash)
        # 回收站核心库不再带补位函数：只读/恢复/清空/列表不再付费，移动库仍保留。
        for m in ("trashlist", "trashrestore", "trashempty"):
            s = self.export(m).replace("'\\''", "'")
            self.assertEqual(s.count("adgod_b64_pad1() {"), 0, m)
            self.assertNotIn("adgod_b64_pad2() {", s, m)
            self.assertIn("adgod_b64_canon() {", s, m)
        self.write_cfg("config.md", "回收站=1\n")
        # 第 305 轮：补位改 NUL 字节后不再有 pad 改写函数表，脚本也更短。
        t1 = self.export("script", "trash1").replace("'\\''", "'")
        self.assertEqual(t1.count("adgod_b64_pad1() {"), 0)
        self.assertNotIn("adgod_b64_pad2() {", t1)
        self.assertIn("adgod_b64_canon() {", t1)
        mem = self.export("script", "memtrim").replace("'\\''", "'")
        self.assertEqual(mem.count("adgod_b64_pad1() {"), 0)
        self.assertNotIn("adgod_b64_pad2() {", mem)
        # 体积上限。
        self.assertLess(len(self.export("trashlist")), 22100)
        # 第 291 轮：合并预扫描多带 ~0.65KB（少一次全量索引 awk 扫描）。
        self.assertLess(len(self.export("trashrestore")), 31400)
        self.assertLess(len(self.export("trashempty")), 32500)
        self.assertLess(len(self.export("script", "memtrim")), 16700)
        self.write_cfg("config.md", "回收站=0\n")
        self.assertLess(len(self.export("script", "dex2")), 1800)
        self.assertLess(len(self.export("delete", "apkclean", "/storage/emulated/0/Download/x.apk")), 20300)
        # 行为：回收站恢复/清空仍正常（move 库补位函数不影响恢复路径）。
        from test_common import record as _record
        import shutil as _shutil
        trash_dir = self.sd / ".adgod-trash"
        _shutil.rmtree(self.sd, ignore_errors=True)
        self.sd.mkdir(parents=True)
        _shutil.rmtree(self.index_dir, ignore_errors=True)
        self.index_dir.mkdir(parents=True)
        trash_dir.mkdir(parents=True)
        dest = trash_dir / "r289"
        orig = self.sd / "r289.bin"
        dest.write_bytes(b"v")
        (self.index_dir / "index.tsv").write_text(_record(dest, orig))
        r = self.run_script(self.export("trashrestore"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=1|0", r.stdout)
        self.assertTrue(orig.exists())

    def test_round288_batch_white_skip_lib_shared(self):
        # 第 288 轮：含 trash1 的批量脚本在前奏写一次白名单跳过库（/data/local/tmp/.adgod-wl.$$），
        # 批次内每个任务的 worker 与目录爬升共用；不含 trash1 的批次不写。
        for trash in ("0", "1"):
            self.write_cfg("config.md", f"回收站={trash}\n")
            batch = self.export("batch", "trash1", "empty", "scan")
            self.assertEqual(batch.count("ADGOD_WL_LIB=/data/local/tmp/.adgod-wl.$$;"), 1, trash)
            self.assertEqual(batch.count("adgod_skipf() { "), 1, trash)
            self.assertGreaterEqual(batch.count('. "$ADGOD_WL_LIB" 2>/dev/null || exit 1; '), 2, trash)
            # 第 311 轮：目录爬升 worker 的保护判定改为 adgod_tok 内调用 skipdir/skipf，
            # 白名单与核心规则仍取并集。
            self.assertIn("adgod_skipdir || adgod_skipf || return 0;", batch)
            self.assertIn('| xargs -r -0 -n 256 rmdir -- 2>/dev/null; ', batch)
            self.assertNotIn('$adgod_eb', batch)
            plain = self.export("batch", "scan", "empty")
            self.assertNotIn("ADGOD_WL_LIB=/data/local/tmp", plain, trash)
        # 体积：批量含 trash1 时白名单守卫只一份库（回收站=0：21.5KB，回收站=1：42.0KB）。
        self.write_cfg("config.md", "回收站=0\n")
        # 第 311 轮：trash1 目录爬升改成按轮批处理 rmdir（+约 0.8KB，换掉每目录一个 rmdir 进程）。
        self.assertLess(len(self.export("batch", "trash1", "empty")), 22800)
        self.assertLess(len(self.export("batch", "trash1", "scan", "empty")), 25500)
        self.write_cfg("config.md", "回收站=1\n")
        self.assertLess(len(self.export("batch", "trash1", "empty")), 42000)
        # 动态：两种回收站配置下批量(trash1, empty) 的白名单保护生效且无临时库残留。
        import shutil as _shutil
        for trash in ("0", "1"):
            self._wipe_batch_fixture()
            self._batch_fixture()
            keep_dir = self.sd / ".thumbnails" / "keep"
            keep_dir.mkdir(parents=True)
            keep = keep_dir / "stay.tmp"
            keep.write_bytes(b"k")
            bulk = self.sd / ".thumbnails" / "bulk"
            bulk.mkdir(parents=True)
            gone = bulk / "move.tmp"
            gone.write_bytes(b"m")
            self.write_cfg("whitelist.md", "/storage/emulated/0/.thumbnails/keep\n")
            self.write_cfg("config.md", f"回收站={trash}\n")
            r = self.run_script(self.export("batch", "trash1", "empty"))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(keep.exists(), trash)
            self.assertFalse(gone.exists(), trash)
            self.assertFalse((self.sd / "Download" / ".tmp" / "p0.tmp").exists(), trash)
            self.assertIn("全部完成", r.stdout, trash)
            # 白名单库与回收站库（含 $T）均随脚本退出清理。
            self.assertEqual(list(self.restricted.glob(".adgod-wl.*")), [], trash)
            self.assertEqual(list(self.restricted.glob(".adgod-tl.*")), [], trash)
            self.assertEqual(list(self.restricted.glob(".adgod.*")), [], trash)
            if trash == "1":
                records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                           if l.startswith("ADGOD_TRASH_V2\t")]
                self.assertGreater(len(records), 0, records)

    def test_round287_white_skip_lib_shared_via_temp_file(self):
        # 第 287/288 轮：白名单脚本（单项/批量 trash1）在前奏把跳过守卫写入私有临时文件
        # /data/local/tmp/.adgod-wl.$$（导出 ADGOD_WL_LIB），rm_list / 目录爬升 / rmdir 预估
        # worker 只 source 一次，不再各自内嵌守卫。
        for trash in ("0", "1"):
            self.write_cfg("config.md", f"回收站={trash}\n")
            t1 = self.export("script", "trash1")
            self.assertIn("ADGOD_WL_LIB=/data/local/tmp/.adgod-wl.$$;", t1)
            self.assertIn("export ADGOD_WL_LIB;", t1)
            self.assertEqual(t1.count("adgod_skipf() { "), 1, trash)
            self.assertIn('. "$ADGOD_WL_LIB" 2>/dev/null || exit 1; ', t1)
            # rm_list worker 一次 source + 目录爬升 worker 一次 source。
            self.assertGreaterEqual(t1.count('. "$ADGOD_WL_LIB" 2>/dev/null || exit 1; '), 2, trash)
            # 第 311 轮：目录爬升 worker 的保护判定改为 adgod_tok 内调用 skipdir/skipf，
            # 白名单保护与批处理 rmdir 均在脚本中。
            self.assertIn("adgod_skipdir || adgod_skipf || return 0;", t1)
            self.assertIn('| xargs -r -0 -n 256 rmdir -- 2>/dev/null; ', t1)
            self.assertNotIn('$adgod_eb', t1)
            # 预估：rm_list + rmdir 预估 worker 都从库文件 source。
            est = self.export("estimate", "trash1")
            self.assertIn("ADGOD_WL_LIB=/data/local/tmp/.adgod-wl.$$;", est)
            self.assertEqual(est.count("adgod_skipf() { "), 1, trash)
            self.assertGreaterEqual(est.count('. "$ADGOD_WL_LIB" 2>/dev/null || exit 1; '), 2, trash)
            # 非白名单任务不写/不引用白名单库文件（仍内嵌单份函数）。
            for task in ("scan", "empty", "memtrim"):
                s = self.export("script", task)
                self.assertNotIn("ADGOD_WL_LIB=/data/local/tmp", s, f"{task}:{trash}")
            # 第 288 轮：含 trash1 的批量共享前奏同样写一次库文件，批次内 worker 共用。
            batch = self.export("batch", "trash1", "empty")
            self.assertIn("ADGOD_WL_LIB=/data/local/tmp/.adgod-wl.$$;", batch, trash)
            self.assertEqual(batch.count("adgod_skipf() { "), 1, trash)
            wl_batch = self.export("batch", "scan", "memtrim", "logcat")
            self.assertNotIn("ADGOD_WL_LIB=/data/local/tmp", wl_batch, trash)
        # 体积上限：白名单守卫不再重复内嵌（trash1 每份再省约 3.7KB）。
        self.write_cfg("config.md", "回收站=0\n")
        self.assertLess(len(self.export("script", "trash1")), 13300)
        self.assertLess(len(self.export("estimate", "trash1")), 10600)
        self.assertLess(len(self.export("batch", "trash1", "empty")), 22800)
        self.write_cfg("config.md", "回收站=1\n")
        self.assertLess(len(self.export("script", "trash1")), 32900)
        # 动态：白名单保护生效、受保护文件不动、其余清理，且 $T 随任务结束删除。
        self.write_cfg("config.md", "回收站=0\n")
        keep_dir = self.sd / ".thumbnails" / "keep"
        keep_dir.mkdir(parents=True)
        keep = keep_dir / "stay.tmp"
        keep.write_bytes(b"k")
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        gone = bulk / "move.tmp"
        gone.write_bytes(b"m")
        self.write_cfg("whitelist.md", "/storage/emulated/0/.thumbnails/keep\n")
        r = self.run_script(self.export("script", "trash1"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(keep.exists())
        self.assertFalse(gone.exists())
        self.assertIn("STAT=", r.stdout)
        self.assertEqual(list(self.restricted.glob(".adgod.*")), [])

    def test_round286_skip_guard_defined_once_per_worker(self):
        # 第 286 轮：worker 内的跳过/白名单守卫（skipCase/whiteSkip）原本在批处理分支与回退分支
        # 各内嵌一份（白名单开启时约 4.5KB×2），改为 worker 顶部定义一次 adgod_skipf()/
        # adgod_skipdir()（return 0 = 跳过该文件），两处循环只调用，每脚本省约 4.3KB。
        for trash in ("0", "1"):
            self.write_cfg("config.md", f"回收站={trash}\n")
            t1 = self.export("script", "trash1")
            self.assertEqual(t1.count("adgod_skipf() {"), 1, trash)
            self.assertEqual(t1.count("adgod_skipf && continue"), 2, trash)
            est = self.export("estimate", "trash1")
            self.assertEqual(est.count("adgod_skipf() {"), 1, trash)
            # 预估：rm_list worker 两处 + rmdir 预估 worker 一处（第 287 轮起 rmdir 预估也用库函数）。
            self.assertEqual(est.count("adgod_skipf && continue"), 3, trash)
            scan = self.export("script", "scan")
            self.assertEqual(scan.count("adgod_skipf() {"), 1, trash)
            self.assertEqual(scan.count("adgod_skipf && continue"), 2, trash)
            # 白名单内层 while read 的 continue 保持原义（不能改成跳过文件）。
            i = t1.find("adgod_skipf() { ")
            j = t1.find("return 1; };", i)
            body = t1[i:j]
            self.assertIn('[ -n "$adgod_w" ] || continue;', body)
            self.assertNotIn('[ -n "$adgod_w" ] || return 0;', body)
            self.assertEqual(body.count("continue"), 1, trash)
            # 第 310 轮：trash1 目录爬升 worker 改用 adgod_skipdir（RMDIR_SKIP_CASE 保护）
            # 与 adgod_skipf 取并集，因此这里恰好一份定义（之前是空 case 导致标记目录被误删）。
            self.assertEqual(t1.count("adgod_skipdir() {"), 1, trash)
            # rmdir worker 同样只定义一次 adgod_skipdir()。
            empty = self.export("script", "empty")
            self.assertEqual(empty.count("adgod_skipdir() {"), 1, trash)
            self.assertEqual(empty.count("adgod_skipdir && continue"), 2, trash)
        # 体积上限：白名单守卫由两份降为一份定义。
        self.write_cfg("config.md", "回收站=0\n")
        self.assertLess(len(self.export("script", "trash1")), 16000)
        self.assertLess(len(self.export("estimate", "trash1")), 14000)
        self.assertLess(len(self.export("script", "scan")), 7100)
        self.assertLess(len(self.export("script", "empty")), 9700)
        self.write_cfg("config.md", "回收站=1\n")
        self.assertLess(len(self.export("script", "trash1")), 36500)
        self.assertLess(len(self.export("script", "scan")), 27600)
        self.assertLess(len(self.export("script", "empty")), 30300)
        # 行为：白名单保护仍生效（adgod_skipf 返回 0 跳过白名单内文件，1 处理其余）。
        self.write_cfg("config.md", "回收站=0\n")
        keep_dir = self.sd / ".thumbnails" / "keep"
        keep_dir.mkdir(parents=True)
        keep = keep_dir / "stay.tmp"
        keep.write_bytes(b"k")
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        moved = bulk / "move.tmp"
        moved.write_bytes(b"m")
        self.write_cfg("whitelist.md", "/storage/emulated/0/.thumbnails/keep\n")
        r = self.run_script(self.export("script", "trash1"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(keep.exists())
        self.assertFalse(moved.exists())
        self.assertIn("STAT=", r.stdout)

    def test_round285_consume_function_split_by_mode(self):
        # 第 285 轮：adgod_consume_index 按模式生成——恢复脚本不再内嵌删除 worker、
        # 删除清理（purge）与删除分支；清空/删除脚本不再内嵌恢复 worker 与恢复分支。
        from test_common import record as _record
        restore = self.export("trashrestore")
        empty = self.export("trashempty")
        for name, script in (("trashrestore", restore), ("trashempty", empty)):
            self.assertIn("adgod_consume_index() {", script, name)
            self.assertIn("adgod_index_key() {", script, name)
            self.assertIn("adgod_lock_index() {", script, name)
        # 恢复专用：保留恢复 worker 与二段 awk，不带删除 worker/purge/删除文案。
        self.assertIn('xargs -0 -n 512 "$adgod_self" -c', restore)
        self.assertIn('adgod_pre_sum=$(awk -F"$ADGOD_TAB" -v marksf="$adgod_marks_file"', restore)
        self.assertIn("adgod_rp_marks", restore)
        self.assertIn("已恢复 $adgod_name", restore)
        self.assertNotIn("已永久删除", restore)
        self.assertNotIn("adgod_del_fast", restore)
        self.assertNotIn("adgod_purge", restore)
        self.assertNotIn("xargs -0 -n 256 du -sb", restore)
        self.assertNotIn("adgod_dfile=$1", restore)
        # 清空/删除专用：保留删除 worker 与 purge 清理，不带恢复快路径/恢复分支。
        self.assertIn("adgod_dfile=$1", empty)
        self.assertIn('-v out="/proc/self/fd/1"', empty)
        self.assertIn('-v sumf="/proc/self/fd/5"', empty)
        self.assertIn('| { base64 -d 2>/dev/null;', empty)
        self.assertIn('} | tr -s \'\\000\' \'\\000\' | xargs -0 -n 512', empty)
        self.assertIn("adgod_purge", empty)
        self.assertIn("xargs -0 -n 256 du -sb", empty)
        self.assertIn("已永久删除 $adgod_name", empty)
        self.assertNotIn("adgod_rp_marks", empty)
        self.assertNotIn("已恢复", empty)
        self.assertNotIn('adgod_fast_n=$(awk -F"$ADGOD_TAB" -v mf=', empty)
        self.assertNotIn('chunkv=128', empty)
        # 体积：恢复/清空脚本从约 44.7KB 降到 31.5/32.6KB。
        self.assertLess(len(restore), 32000)
        self.assertLess(len(empty), 33000)
        # 动态：恢复脚本恢复两条记录并保留索引外的文件；清空脚本删除两条记录并清索引。
        import shutil as _shutil
        trash = self.sd / ".adgod-trash"

        def seed():
            _shutil.rmtree(self.sd, ignore_errors=True)
            self.sd.mkdir(parents=True)
            _shutil.rmtree(self.index_dir, ignore_errors=True)
            self.index_dir.mkdir(parents=True)
            trash.mkdir(parents=True)
            recs = []
            for i in range(2):
                dest = trash / f"c285-{i}"
                orig = self.sd / f"c285-{i}.bin"
                dest.write_bytes(b"v")
                recs.append(_record(dest, orig))
            (self.index_dir / "index.tsv").write_text("".join(recs))
            return [self.sd / f"c285-{i}.bin" for i in range(2)]

        or1 = seed()
        r = self.run_script(self.export("trashrestore"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=2|0", r.stdout)
        for p in or1:
            self.assertTrue(p.exists(), p)
        self.assertEqual([l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                          if l.startswith("ADGOD_TRASH_V2\t")], [])
        seed()
        r2 = self.run_script(self.export("trashempty"))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("处理 2 项", r2.stdout)
        self.assertFalse((trash / "c285-0").exists())
        self.assertFalse((trash / "c285-1").exists())
        self.assertEqual([l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                          if l.startswith("ADGOD_TRASH_V2\t")], [])

    def test_round284_trash_lib_omits_move_functions_and_dead_helpers(self):
        # 第 284 轮：回收站函数库按实际需要裁剪——不移动文件的回收站脚本不再内嵌
        # 索引追加/回滚与移动函数（约 3.4KB/脚本）；同时删除零引用的
        # adgod_disp() 与 adgod_trash_move()，adgod_index_key() 移入消费库。
        self.write_cfg("config.md", "回收站=0\n")
        for task in ("scan", "trash1", "empty", "memtrim"):
            s = self.export("script", task)
            self.assertNotIn("adgod_disp", s, task)
            self.assertIn("ADGOD_LF=", s, task)
        self.write_cfg("config.md", "回收站=1\n")
        # 调用 adgod_rm_list/adgod_scan_flush 的脚本仍携带完整函数库。
        for task in ("scan", "trash1", "empty"):
            s = self.export("script", task)
            self.assertIn("adgod_trash_move_locked_b64() {", s, task)
            self.assertIn("adgod_trash_move_locked() {", s, task)
            self.assertIn("adgod_index_append_open() {", s, task)
            self.assertNotIn("adgod_trash_move() {", s, task)
            self.assertNotIn("adgod_disp", s, task)
            self.assertEqual(s.count("adgod_trash_move_locked_b64() {"), 1, task)
        # 不移动文件的回收站脚本只保留锁/路径/索引解析基础库，不再携带移动函数与 index_key。
        for task in ("memtrim", "f2fs", "dex2", "sjk", "emptydir", "guilei", "mover"):
            s = self.export("script", task)
            self.assertNotIn("adgod_trash_move_locked() {", s, task)
            self.assertNotIn("adgod_trash_move_locked_b64() {", s, task)
            self.assertNotIn("adgod_index_append_open() {", s, task)
            self.assertNotIn("adgod_index_drop_record_locked() {", s, task)
            self.assertNotIn("adgod_index_key() {", s, task)
            self.assertIn("adgod_lock_index() {", s, task)
        # 勾选删除脚本（回收站=1）直接调用移动/追加函数，仍须携带完整库且无死函数。
        delete = self.export("delete", "apkclean", "/storage/emulated/0/Download/x.apk")
        self.assertIn("adgod_trash_move_locked_b64() {", delete)
        self.assertIn("adgod_index_append_open() {", delete)
        self.assertIn("adgod_trash_move_locked() {", delete)
        self.assertNotIn("adgod_trash_move() {", delete)
        self.assertNotIn("adgod_disp", delete)
        # 恢复/清空/列表库不再携带移动函数，只保留消费库中的 index_key。
        import test_common
        helper = test_common.trash_shell_helper(include_move=False)
        full_helper = test_common.trash_shell_helper()
        self.assertIn("adgod_lock_index() {", helper)
        self.assertIn("adgod_index_key() {", helper)
        self.assertIn("adgod_consume_index() {", helper)
        for miss in ("adgod_trash_move_locked() {", "adgod_trash_move_locked_b64() {",
                     "adgod_index_append_open() {", "adgod_index_drop_record_locked() {",
                     "adgod_trash_move() {", "adgod_disp"):
            self.assertNotIn(miss, helper, miss)
        # 体积上限：移动任务与纯删除任务都缩小约 4KB。
        self.assertLess(len(self.export("script", "scan")), 28500)
        self.assertLess(len(self.export("script", "trash1")), 41000)
        self.assertLess(len(self.export("script", "f2fs")), 18200)
        self.assertLess(len(self.export("script", "memtrim")), 17600)
        self.assertLess(len(delete), 38000)
        batch = self.export("batch", "scan", "memtrim", "logcat")
        self.assertIn("adgod_trash_move_locked_b64() {", batch)
        self.assertLess(len(batch), 31000)
        # 行为：携带移动库的回收站任务仍能写入索引，不含移动库的任务也可直接运行。
        (self.sd / "tmp").mkdir(parents=True, exist_ok=True)
        f = self.sd / "tmp" / "t284a.tmp"
        f.write_bytes(b"x" * 9)
        r = self.run_script(self.export("script", "scan"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(f.exists())
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 1, records)
        r2 = self.run_script(self.export("script", "emptydir"))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        r3 = self.run_script(self.export("script", "memtrim"))
        self.assertEqual(r3.returncode, 0, r3.stderr)


    def test_round290_trash_work_names_and_line_count_trimmed_per_entry(self):
        # 第 290 轮：adgod_cleanup_work 的 .work.$$.* 清单与 adgod_line_count 按入口裁剪。
        # base 组（b64 编解码 in/out/dec）所有回收站脚本保留；tb 组只给移动任务，
        # purge/fres/fb64 组只给恢复/清空/删除，tl 组只给回收站列表。
        self.write_cfg("config.md", "回收站=1\n")
        move_script = self.export("script", "scan")
        self.assertIn(".work.$$.tb.in", move_script)
        self.assertNotIn(".work.$$.tb.raw", move_script)
        self.assertIn("adgod_line_count() {", move_script)
        for miss in (".work.$$.tl.d", ".work.$$.purge.d", ".work.$$.fb64", ".work.$$.fres"):
            self.assertNotIn(miss, move_script, miss)
        for task in ("memtrim", "f2fs", "dex2", "sjk", "guilei", "mover", "emptydir"):
            s = self.export("script", task)
            self.assertNotIn(".work.$$.in", s, task)
            self.assertNotIn(".work.$$.out", s, task)
            self.assertNotIn(".work.$$.dec", s, task)
            self.assertNotIn("adgod_line_count() {", s, task)
            for miss in (".work.$$.tb.in", ".work.$$.tl.d", ".work.$$.purge.d", ".work.$$.fres"):
                self.assertNotIn(miss, s, f"{task}:{miss}")
        self.assertLess(len(self.export("script", "memtrim")), 16000)
        self.assertLess(len(self.export("script", "dex2")), 17000)
        self.assertLess(len(self.export("script", "emptydir")), 18300)
        restore = self.export("trashrestore")
        empty = self.export("trashempty")
        # 第 412/413 轮：恢复与清空/删除的行数校验都并入第二遍 awk，消费脚本都不再携带 adgod_line_count。
        self.assertNotIn("adgod_line_count() {", restore, "trashrestore")
        self.assertNotIn("adgod_line_count() {", empty, "trashempty")
        # 第 414/415 轮：cleanup 清单按恢复/清空模式拆分，第二遍 awk 直写 FD，
        # fnext/fradd/fmadd 临时文件已去掉；第 446 轮恢复不再写 fout，保留按需创建的 ferr。
        self.assertNotIn(".work.$$.fout", restore, "trashrestore")
        self.assertIn(".work.$$.ferr", restore, "trashrestore")
        self.assertIn(".work.$$.fb64.\"*", restore, "trashrestore")
        for miss in (".work.$$.purge.d", ".work.$$.purge.r", ".work.$$.purge.m",
                     ".work.$$.pout", ".work.$$.fradd", ".work.$$.fmadd", ".work.$$.fnext"):
            self.assertNotIn(miss, restore, f"trashrestore:{miss}")
        self.assertIn(".work.$$.purge.d", empty, "trashempty")
        # 第 444 轮：purge 输出改走 shell 变量，不再生成 .work.$$.pout 临时文件。
        self.assertNotIn(".work.$$.pout", empty, "trashempty")
        for miss in (".work.$$.fout", ".work.$$.fb64.\"*", ".work.$$.fres.\"*",
                     ".work.$$.fradd", ".work.$$.fmadd", ".work.$$.fnext"):
            self.assertNotIn(miss, empty, f"trashempty:{miss}")
        self.assertIn(".work.$$.fb64", restore, "trashrestore")
        self.assertNotIn(".work.$$.fb64", empty, "trashempty")
        self.assertIn(".work.$$.fbrc", empty, "trashempty")
        for s, name in ((restore, "trashrestore"), (empty, "trashempty")):
            self.assertIn(".work.$$.fres", s, name)
            for miss in (".work.$$.tb.in", ".work.$$.tl.d"):
                self.assertNotIn(miss, s, f"{name}:{miss}")
        self.assertLess(len(restore), 31400)
        self.assertLess(len(empty), 32500)
        tl = self.export("trashlist")
        # 第 341 轮：列表行数比对并入格式 awk，不再携带 adgod_line_count 辅助函数。
        self.assertNotIn("adgod_line_count() {", tl)
        self.assertIn(".work.$$.tl.d", tl)
        for miss in (".work.$$.tb.in", ".work.$$.purge.d", ".work.$$.fres"):
            self.assertNotIn(miss, tl, miss)
        self.assertLess(len(tl), 21700)
        batch = self.export("batch", "scan", "empty", "guilei")
        self.assertIn(".work.$$.tb.in", batch)
        self.assertNotIn(".work.$$.tl.d", batch)

        # 动态：恢复与清空后索引目录不残留 .work 临时文件；列表脚本仍正常输出。
        (self.sd / "tmp").mkdir(parents=True, exist_ok=True)
        f1 = self.sd / "tmp" / "t290a.tmp"
        f1.write_bytes(b"b" * 13)
        scan = self.run_script(move_script)
        self.assertEqual(scan.returncode, 0, scan.stderr)
        self.assertFalse(f1.exists())
        self.assertIn("STAT=1|0", scan.stdout)
        listed = self.run_script(tl)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        import base64 as _b64
        origs = [_b64.b64decode(l.split("\t")[3]).decode("utf-8", "replace")
                 for l in listed.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertTrue(any(o.endswith("/tmp/t290a.tmp") for o in origs), origs)
        empt = self.run_script(empty)
        self.assertEqual(empt.returncode, 0, empt.stderr)
        self.assertEqual([q.name for q in self.index_dir.glob(".work.*")], [])
        if self.restricted.exists():
            self.assertEqual([q.name for q in self.restricted.glob(".adgod-tl.*")], [])

    def test_round298_corpse_report_throttles_deadline_checks(self):
        # 第 298 轮：批量 stat/du 可用时报告循环每 32 条才取一次时间，不再每条 date 外进程。
        data = self.sd / "Android" / "data"
        for i in range(40):
            d = data / f"com.stale.n{i}"
            d.mkdir(parents=True)
            (d / "p").write_bytes(b"x")
        bindir, log = self.wrappers("date")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.keep.app\\n'\n")
        pm.chmod(0o755)
        script = self.export("script", "corpse")
        self.assertIn('adgod_dh_n=$((adgod_dh_n+1)); if [ "$adgod_sz_ok$adgod_mt_ok" = 11 ] && [ $((adgod_dh_n % 32)) -ne 1 ]', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("疑似残留 40 处", result.stdout)
        dates = [l for l in log.read_text().splitlines() if l.startswith("date +%s")]
        # 预算起始 1 次 + 循环第 1/33 条各 1 次（共 2 次），40 条远少于逐条一次。
        self.assertLessEqual(len(dates), 4, dates)
        self.assertGreaterEqual(len(dates), 3, dates)

    def test_round309_emptydir_rmdir_batched_per_round(self):
        # 第 309 轮：emptydir 执行版每轮把候选整批交给一次 xargs rmdir，父目录写入下一轮候选表，
        # 不再为每个空目录各起一个 rmdir 进程；保护边界、嵌套上爬与计数口径不变。
        script = self.export("script", "emptydir")
        self.assertIn('| xargs -r -0 -n 256 rmdir -- 2>/dev/null; ', script)
        self.assertNotIn('$adgod_eb', script)
        self.assertIn("ADGOD_EB_NEXT", script)
        self.assertIn('sort -zu "$T/e.next"', script)
        self.assertNotIn('rmdir "$adgod_cur"', script)
        for i in range(60):
            (self.sd / f"w{i}" / "leaf").mkdir(parents=True)
        for i in range(40):
            (self.sd / f"c{i}" / "x" / "y").mkdir(parents=True)
        (self.sd / "Download" / "a" / "b" / "c" / "d" / "e").mkdir(parents=True)
        odd = self.sd / "odd name 换行\n目录" / "空 子"
        odd.mkdir(parents=True)
        (self.sd / "mix" / "sub").mkdir(parents=True)
        (self.sd / "mix" / "f.txt").write_text("x")
        protected = [
            self.sd / "Movies" / "empty",
            self.sd / "DCIM" / "Camera",
            self.sd / "Pictures" / "x",
            self.sd / "Android" / "data" / "com.x" / "empty",
            self.sd / "Documents" / ".stfolder",
            self.sd / "Sync" / ".trash-storage" / "inner",
            self.sd / ".adgod-trash" / "old",
            self.sd / "TopEmpty",
        ]
        for p in protected:
            p.mkdir(parents=True)
        bindir, log = self.wrappers("rmdir")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        # 60 个叶子 + 40*(y,x) + e..a 5 个 + 特殊名 1 个 + mix/sub 1 个 = 147。
        self.assertIn("STAT=147|0", result.stdout)
        self.assertFalse((self.sd / "w0" / "leaf").exists())
        self.assertFalse((self.sd / "c0" / "x").exists())
        self.assertFalse((self.sd / "Download" / "a").exists())
        self.assertTrue((self.sd / "Download").exists())
        self.assertFalse(odd.exists())
        self.assertTrue((self.sd / "mix" / "f.txt").exists())
        self.assertTrue((self.sd / "mix").exists())
        for p in protected:
            self.assertTrue(p.exists(), str(p))
        # 旧实现每删一个目录就 fork 一次 rmdir（147 次）；批处理后每轮至多一批：
        # 首轮 103 个候选一次 rmdir，后几轮只剩链式父目录。路径含换行会拆行，
        # 所以按调用标记 "rmdir --" 计数而不是按 log 行。
        text = log.read_text()
        invocations = text.count("rmdir --")
        self.assertLessEqual(invocations, 8, invocations)
        self.assertGreaterEqual(invocations, 2, invocations)
        self.assertLessEqual(text.count(str(self.sd)), 160)

    def test_round310_trash1_climb_protects_marker_dirs(self):
        # 第 310 轮：wlLib 模式下目录爬升 worker 把 RMDIR_SKIP_CASE 的 continue 去掉过，
        # 等于空 case（配置根下的 .stfolder/.trash-storage 空目录会被误删）；
        # 现改为与 adgod_skipf 取并集的 adgod_skipdir 函数。
        self.write_cfg("blacklist.md", "/storage/emulated/0/custom\n")
        root = self.sd / "custom"
        protected = [
            root / "keep" / ".stfolder",
            root / "keep" / ".trash-storage",
            root / "keep" / ".adgod-trash",
            self.sd / "DCIM" / "Camera",
            self.sd / "Pictures" / "empty",
        ]
        for p in protected:
            p.mkdir(parents=True)
        (root / "keep" / "x.tmp").write_text("x")
        (root / "plain" / "empty").mkdir(parents=True)
        script = self.export("script", "trash1")
        self.assertIn("adgod_skipdir || adgod_skipf || return 0;", script)
        self.assertIn("adgod_skipdir() { case \"$d\" in */.adgod-trash|*/.adgod-trash/*", script)
        self.assertNotIn("continue;; esac; adgod_skipf", script)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        # 仅 x.tmp 与 plain/empty、plain 被清（保留项不计）。
        self.assertIn("STAT=3|1", result.stdout)
        self.assertFalse((root / "keep" / "x.tmp").exists())
        self.assertFalse((root / "plain").exists())
        for p in protected:
            self.assertTrue(p.exists(), str(p))
        # 批量共享前奏同样带保护（同一 climb worker）。
        self._wipe_batch_fixture()
        self._batch_fixture()
        for p in protected:
            p.mkdir(parents=True, exist_ok=True)
        batch = self.export("batch", "trash1", "empty")
        self.assertIn("adgod_skipdir || adgod_skipf || return 0;", batch)
        rb = self.run_script(batch)
        self.assertEqual(rb.returncode, 0, rb.stderr)
        for p in protected:
            self.assertTrue(p.exists(), str(p))

    def test_round311_trash1_climb_rmdir_batched_per_round(self):
        # 第 311 轮：trash1 空目录爬升改成按轮一次 xargs rmdir，父目录写下一轮候选表，
        # 不再每目录 fork 一次 rmdir；嵌套根/根自身/白名单/标记目录保护与计数口径不变。
        self.write_cfg("blacklist.md",
                       "/storage/emulated/0/custom\n"
                       "/storage/emulated/0/custom/sub\n"
                       "/storage/emulated/0/custom2\n")
        self.write_cfg("whitelist.md", "/storage/emulated/0/custom2/keep\n")
        root = self.sd / "custom"
        for i in range(60):
            (root / f"w{i}" / "leaf").mkdir(parents=True)
        (root / "sub" / "leaf").mkdir(parents=True)
        (root / "keep" / ".stfolder").mkdir(parents=True)
        (root / "a" / "b" / "c").mkdir(parents=True)
        root2 = self.sd / "custom2"
        (root2 / "keep" / "inner").mkdir(parents=True)
        (root2 / "x" / "y").mkdir(parents=True)
        (root2 / "mix" / "s").mkdir(parents=True)
        (root2 / "mix" / "f.txt").write_text("x")
        script = self.export("script", "trash1")
        self.assertIn('| xargs -r -0 -n 256 rmdir -- 2>/dev/null; ', script)
        self.assertNotIn('$adgod_eb', script)
        self.assertIn('ADGOD_EB_NEXT="$T/e.next"', script)
        self.assertIn('sort -zu "$T/e.next"', script)
        # 嵌套根 custom/sub 进精确拒绝分支（脚本里单引号被 sh -c 包装转义，按上下文断言）。
        tok_i = script.find('return 1;; esac; case "$1/" in')
        self.assertGreater(tok_i, 0)
        self.assertIn("/storage/emulated/0/custom/sub", script[tok_i - 120:tok_i])
        self.assertNotIn('rmdir "$adgod_cur"', script)
        bindir, log = self.wrappers("rmdir")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        # 60*2 + sub/leaf 1 + a/b/c 3 + x/y 2 + mix/s 与变空的 mix 2 = 128 个目录 + f.txt 1 个文件。
        self.assertIn("STAT=129|1", result.stdout)
        self.assertFalse((root / "w0" / "leaf").exists())
        self.assertFalse((root / "w0").exists())
        self.assertFalse((root / "a").exists())
        self.assertFalse((root2 / "x").exists())
        self.assertFalse((root2 / "mix" / "s").exists())
        self.assertFalse((root2 / "mix" / "f.txt").exists())
        self.assertFalse((root2 / "mix").exists())
        for keep in (root, root / "sub", root / "keep" / ".stfolder",
                     root2, root2 / "keep" / "inner"):
            self.assertTrue(keep.exists(), str(keep))
        text = log.read_text()
        invocations = text.count("rmdir --")
        self.assertLessEqual(invocations, 8, invocations)
        self.assertGreaterEqual(invocations, 2, invocations)
        self.assertLessEqual(text.count(str(self.sd)), 170)

    def test_round312_thumbclean_flat_batched_find_without_exec_sh_wrapper(self):
        # 第 312 轮：thumbClean 的已知图片缓存目录已收进位置参数，直接一次
        # `adgod_timeout 15 find "$@" -mindepth 1 -type f -print0`，去掉旧的外层
        # find -maxdepth 0 -exec sh -c + 内层 timeout 8 中转（每次多 1 外 find + 1 sh + 1 timeout）。
        script = self.export("script", "thumbclean")
        self.assertNotIn("-maxdepth 0 -exec sh -c", script)
        self.assertNotIn('timeout 8 find "$@"', script)
        self.assertIn('adgod_timeout 15 find "$@" -mindepth 1 -type f -print0 2>/dev/null;', script)
        self.assertIn('} | adgod_rm_list - "$R"; ', script)
        self.assertNotIn('>> "$L"', script)
        self.assertIn("ADGOD_DEADLINE", script)
        # 根位置普通文件不被误删（-mindepth 1）；五个已知缓存位置全部命中。
        (self.sd / ".thumbnails").mkdir()
        (self.sd / ".thumbnails" / "s1").write_bytes(b"s" * 5)
        files = [self.sd / ".thumbnails" / "s1"]
        subs = ("image_manager_disk_cache", "cache/image_manager_disk_cache",
                "code_cache/image_manager_disk_cache", "files/cache/image_manager_disk_cache",
                "files/image_manager_disk_cache")
        for i in range(75):
            pkg = "com.direct%02d" % i if i >= 5 else "com.variant%d" % i
            sub = "image_manager_disk_cache" if i >= 5 else subs[i]
            d = self.sd / "Android" / "data" / pkg / sub
            d.mkdir(parents=True)
            f = d / f"c{i}"
            f.write_bytes(b"x" * (i + 1))
            files.append(f)
        # 普通文件占位不是目录，不扫描也不删除。
        notdir = self.sd / "Android" / "data" / "com.plain" / "image_manager_disk_cache"
        notdir.parent.mkdir(parents=True)
        notdir.write_bytes(b"keep")
        bindir, log = self.wrappers("find", "sh", "timeout")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        # 75 个缓存目录各 1 文件（大小 1..75 求和 2850）+ 静态缩略图 5 = 2855。
        self.assertIn("STAT=76|2855", result.stdout)
        for f in files:
            self.assertFalse(f.exists(), str(f))
        self.assertEqual(notdir.read_bytes(), b"keep")
        calls = log.read_text().splitlines()
        finds = [l for l in calls if l.startswith("find ")]
        self.assertEqual(len(finds), 2, finds)
        sh_find = [l for l in calls if l.startswith("sh ") and 'find "$@"' in l]
        self.assertEqual(len(sh_find), 0, calls)
        sh_calls = [l for l in calls if l.startswith("sh ")]
        self.assertEqual(len(sh_calls), 1, calls)
        self.assertIn("adgod_skipf()", sh_calls[0])
        # 仅静态根 find 与图片缓存 find 各一次 timeout 边界，旧实现多一次 inner timeout。
        timeouts = [l for l in calls if l.startswith("timeout ")]
        self.assertEqual(len(timeouts), 2, timeouts)
        self.assertIn(str(files[1].parent), finds[1])
        self.assertIn(str(files[-1].parent), finds[1])


    def test_round313_storage_failures_single_awk_batch(self):
        # 第 313 轮：storageScan 失败项不再每条调用一次 awk 转义（原 adgod_storage_show），
        # 改为循环内只写原因行与原始路径文件，扫描结束后单次 awk 统一转义输出。
        ok = self.sd / "Ok"
        ok.mkdir()
        (ok / "f.bin").write_bytes(b"x" * 10)
        names = [
            "Fail 空格",
            "Fail\n换行",
            "Fail\t制表",
            "Fail\\反斜杠",
            "Fail\r回车",
            "Fail\x01ctrl",
        ]
        for name in names:
            (self.sd / name).mkdir()
        real_du = __import__("shutil").which("du")
        bindir, log = self.wrappers("du", "awk")
        wrapper = bindir / "du"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'du %s\\n' \"$*\" >> {__import__('shlex').quote(str(log))}\n"
            "for a in \"$@\"; do case \"$a\" in */Fail*) exit 1;; esac; done\n"
            f"exec {__import__('shlex').quote(real_du)} \"$@\"\n")
        wrapper.chmod(0o755)
        script = self.export("script", "storage")
        self.assertNotIn("adgod_storage_show", script)
        self.assertIn('printf \'%s\' "$d" > "$T/failp.$adgod_failed"', script)
        self.assertIn('LC_ALL=C awk -v dir="$T"', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("部分结果：一级项目 1/7；未完成 6 项", result.stdout)
        self.assertIn("未完成路径及原因", result.stdout)
        for escaped in ("Fail 空格", "Fail\\n换行", "Fail\\t制表",
                        "Fail\\\\反斜杠", "Fail\\r回车", "Fail?ctrl"):
            self.assertIn(escaped, result.stdout)
        awk_calls = [l for l in log.read_text().splitlines() if l.startswith("awk ")]
        # 旧实现 6 个失败各一次 + 排名一次 = 7；第 313 轮失败批一次 + 排名一次 = 2；
        # 第 317 轮 TOP30 选择并入一次 awk（不再用 sort/head），共 3 次；失败批仍只有 1 次。
        self.assertEqual(len(awk_calls), 3, awk_calls)
        self.assertEqual(len([l for l in awk_calls if "-v dir=" in l]), 2, awk_calls)


    def test_round314_dbvacuum_trims_integrity_output_without_head_pipeline(self):
        # 第 314 轮：dbVacuum 每库 `sqlite3 ... | head -n 1` 改为命令替换 + Shell 内截断首个换行，
        # 去掉每库一次 head 外进程；首行非 ok 仍跳过，首行 ok 后带多行输出仍视为校验通过。
        import shlex
        base = self.data / "data"
        specs = [("com.okmulti", "ok\nnoise\n", True),
                 ("com.badfirst", "bad\nerror detail\n", False),
                 ("com.okplain", "ok\n", True)]
        for pkg, _, _ in specs:
            d = base / pkg / "databases"
            d.mkdir(parents=True)
            (d / "main.db").write_bytes(b"sqlite-data")
        script = self.export("script", "dbvacuum")
        self.assertNotIn("head -n 1", script)
        self.assertNotIn("| head -n 1", script)
        self.assertIn("case \"$ok\" in *'\n'*) ok=${ok%%'\n'*}; esac; ", script)
        bindir, log = self.wrappers("stat", "head")
        sqlite = bindir / "sqlite3"
        sqlite.write_text(
            "#!/bin/sh\n"
            f"printf 'sqlite3 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \"$2\" in\n"
            "  *integrity_check*)\n"
            "    case \"$1\" in\n"
            "      */com.okmulti/*) printf 'ok\\nnoise\\n';;\n"
            "      */com.badfirst/*) printf 'bad\\nerror detail\\n';;\n"
            "      *) printf 'ok\\n';;\n"
            "    esac;;\n"
            "esac\n"
            "exit 0\n")
        sqlite.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|0", result.stdout)
        self.assertIn("跳过(校验失败)", result.stdout)
        self.assertIn("com.badfirst", result.stdout)
        calls = log.read_text().splitlines()
        self.assertEqual([l for l in calls if l.startswith("head ")], [], calls)
        sq = [l for l in calls if l.startswith("sqlite3 ")]
        self.assertEqual(sum("integrity_check" in l for l in sq), 3, sq)
        self.assertEqual(sum("wal_checkpoint" in l for l in sq), 2, sq)


    def test_round315_sjk_merges_existing_bases_into_single_find(self):
        # 第 315 轮：dbScript (sjk) 扫描两个数据 base 时，存在的 base 收集后一次 find+timeout，
        # 不再每个 base 各起一次 find/timeout。
        import shlex
        for base, names in ((self.user0, ("a.db", "b.sqlite")),
                            (self.user_de, ("c.db",))):
            d = base / "com.example.dbapp" / "files" / "databases"
            d.mkdir(parents=True)
            for name in names:
                (d / name).write_bytes(b"SQLite format 3\x00")
        script = self.export("script", "sjk")
        self.assertIn("adgod_bases=''; for base in $bases; do", script)
        self.assertIn("adgod_timeout 30 find $adgod_bases -maxdepth 4 -type f", script)
        self.assertNotIn('adgod_timeout 30 find "$base" -maxdepth 4', script)
        self.assertIn("adgod_timeout 30 find $adgod_bases", self.export("estimate", "sjk"))
        bindir, log = self.wrappers("find", "timeout")
        sqlite = bindir / "sqlite3"
        sqlite.write_text(
            "#!/bin/sh\n"
            f"printf 'sqlite3 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "exit 0\n")
        sqlite.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("扫描 3 个库, 优化成功 3 个", result.stdout)
        self.assertIn("STAT=3|0", result.stdout)
        calls = log.read_text().splitlines()
        finds = [l for l in calls if l.startswith("find ")]
        self.assertEqual(len(finds), 1, finds)
        self.assertIn("/user/0", finds[0])
        self.assertIn("/user_de/0", finds[0])
        timeouts = [l for l in calls if l.startswith("timeout ")]
        self.assertEqual(len(timeouts), 1, timeouts)
        self.assertEqual(len([l for l in calls if l.startswith("sqlite3 ")]), 3, calls)


    def test_round316_cachetop_top30_single_awk_no_sort_head(self):
        # 第 316 轮：cachetop 报告与勾选扫描的 TOP30 改在单次 awk 内做 30 槽插入排序，
        # 去掉 sort -rn（+ head -30）外进程与全量排序。
        import shlex
        data = self.data / "data"
        dirs = {}
        for i in range(1, 41):
            d = data / f"com.app{i}" / "cache"
            d.mkdir(parents=True)
            dirs[i] = d
        bindir, log = self.wrappers("du", "sort", "head", "awk")
        du = bindir / "du"
        du.write_text(
            "#!/bin/sh\n"
            f"printf 'du %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "for a do case \"$a\" in -*) continue;; esac; "
            "case \"$a\" in */com.app*) idx=${a#*/com.app}; idx=${idx%%/*}; sz=$((2000 + idx*10));; *) sz=500;; esac; "
            "printf '%s\\t%s\\n' \"$sz\" \"$a\"; done\n")
        du.chmod(0o755)
        report = self.export("script", "cachetop")
        self.assertIn("function adgod_put(sz, line", report)
        self.assertNotIn("sort -rn", report)
        self.assertNotIn("head -30", report)
        r = self.run_script(report, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=0|0", r.stdout)
        out_dirs = [l for l in r.stdout.splitlines() if " MB  " in l]
        self.assertEqual(len(out_dirs), 30, out_dirs)
        self.assertIn("com.app40", out_dirs[0])
        self.assertIn("com.app11", out_dirs[-1])
        self.assertNotIn("com.app10", r.stdout)
        calls = log.read_text().splitlines()
        self.assertEqual([l for l in calls if l.startswith("sort ")], [], calls)
        self.assertEqual([l for l in calls if l.startswith("head ")], [], calls)
        self.assertEqual(len([l for l in calls if l.startswith("awk ")]), 1, calls)

        log.write_text("")
        scan = self.export("scanlist", "cachetop")
        self.assertIn("adgod_put($1+0, $0)", scan)
        self.assertNotIn("sort -rn", scan)
        self.assertNotIn("head -30", scan)
        r2 = self.run_script(scan, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("ADGOD_SCAN_DONE", r2.stdout)
        items = self.parse_scan_items(r2.stdout)
        self.assertEqual(items, {str(dirs[i]) for i in range(11, 41)})
        sizes = [int(l.split("\t")[1]) for l in r2.stdout.splitlines()
                 if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(sizes), 30)
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        self.assertEqual(sizes[0], 2400 * 1024)
        self.assertEqual(sizes[-1], 2110 * 1024)
        calls = log.read_text().splitlines()
        self.assertEqual([l for l in calls if l.startswith("sort ")], [], calls)
        self.assertEqual([l for l in calls if l.startswith("head ")], [], calls)
        self.assertEqual(len([l for l in calls if l.startswith("awk ")]), 1, calls)


    def test_round317_apptop_and_storage_top_selection_single_awk(self):
        # 第 317 轮：appTopScan 两段 TOP20 与 storageScan TOP30 都改为单次 awk 插入排序：
        # 去掉 apptop 的 2 次 sort -rn，去掉 storage 的 sort -rn + head + $T/sorted 中转文件。
        import shlex
        top = self.export("script", "apptop")
        self.assertNotIn("sort -rn", top)
        self.assertNotIn("NR>20{exit}", top)
        self.assertIn("adgod_put2(sec,kb,line)", top)
        storage = self.export("script", "storage")
        self.assertNotIn('sort -rn "$T/sizes"', storage)
        self.assertNotIn("head -n 30", storage)
        self.assertNotIn("$T/sorted", storage)
        self.assertIn('for adgod_tool in timeout du base64 awk; do', storage)
        self.assertIn("adgod_put($1+0, $0)", storage)

        # storage TOP30：35 个一级项，假 du 返回递增字节数，按降序取最大 30 项。
        for i in range(1, 36):
            (self.sd / f"item{i}").mkdir()
        bindir, log = self.wrappers("du", "sort", "head", "awk")
        du = bindir / "du"
        du.write_text(
            "#!/bin/sh\n"
            f"printf 'du %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "p=''; for a do case \"$a\" in -*) ;; *) p=$a;; esac; done; "
            "i=${p##*/item}; case \"$i\" in ''|*[!0-9]*) i=1;; esac; "
            "printf '%s\\t%s\\n' \"$((1000 + i*100))\" \"$p\"\n")
        du.chmod(0o755)
        r = self.run_script(storage, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=0|0", r.stdout)
        top_lines = [l for l in r.stdout.splitlines() if " MB " in l]
        self.assertEqual(len(top_lines), 30, top_lines)
        self.assertIn("/item35", top_lines[0])
        self.assertIn("/item6", top_lines[-1])
        self.assertNotIn("/item5", "\n".join(top_lines))
        calls = log.read_text().splitlines()
        self.assertEqual([l for l in calls if l.startswith("sort ")], [], calls)
        self.assertEqual([l for l in calls if l.startswith("head ")], [], calls)
        self.assertEqual(len([l for l in calls if l.startswith("awk ")]), 2, calls)


    def test_round318_bigfiles_top100_single_awk_no_sort(self):
        # 第 318 轮：bigFiles TOP100 从 `sort -rn | awk` 改为单次 awk 100 槽插入排序，
        # 105 个大文件只保留最大 100 个，排序降序且去掉 sort 外进程。
        import shlex
        script = self.export("script", "bigfiles")
        self.assertNotIn("sort -rn", script)
        self.assertNotIn("NR>100{exit}", script)
        self.assertIn("BEGIN{nmax=100; n=0}", script)
        bindir, log = self.wrappers("find", "sort", "awk")
        finder = bindir / "find"
        finder.write_text(
            "#!/bin/sh\n"
            f"printf 'find %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \"$*\" in *-printf*) i=1; while [ $i -le 105 ]; do printf '%s\\t/tmp/big%s\\n' \"$((i*1000000))\" \"$i\"; i=$((i+1)); done;; esac\n"
            "exit 0\n")
        finder.chmod(0o755)
        result = self.run_script("ADGOD_PF=1; " + script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = [l for l in result.stdout.splitlines() if "MB [" in l]
        self.assertEqual(len(lines), 100, lines[:3] + lines[-3:])
        self.assertIn("/tmp/big105", lines[0])
        self.assertIn("/tmp/big6", lines[-1])
        self.assertFalse([l for l in lines if l.endswith("/tmp/big5")], lines[-3:])
        self.assertIn("STAT=100|5550000000", result.stdout)
        calls = log.read_text().splitlines()
        self.assertEqual([l for l in calls if l.startswith("sort ")], [], calls)
        self.assertEqual(len([l for l in calls if l.startswith("awk ")]), 1, calls)


    def test_round319_video_reuses_initial_clock_for_first_budget_check(self):
        # 第 319 轮：dy 首个存在缓存根复用起始时间，后续根才取 date；N 个存在根时
        # date 调用从 N+1 降为 N（夹具 4 个空缓存根，无文件删除 worker，date 5→4）。
        pkg = "com.ss.android.ugc.aweme"
        dirs = []
        for root in (self.sd / "Android" / "data" / pkg / "cache",
                     self.sd / "Android" / "data" / pkg / "files" / "cache",
                     self.user0 / pkg / "cache",
                     self.user_de / pkg / "cache"):
            root.mkdir(parents=True)
            dirs.append(root)
        script = self.export("script", "dy")
        self.assertIn("adgod_deadline_now=$(date +%s); ADGOD_DEADLINE=${ADGOD_DEADLINE:-$((adgod_deadline_now+70))}", script)
        self.assertIn("adgod_vfirst=1", script)
        self.assertIn('if [ "$adgod_vfirst" = 1 ]; then adgod_vfirst=0; else adgod_deadline_now=$(date +%s); fi;', script)
        self.assertNotIn('for adgod_vd in $adgod_dirs; do [ -d "$adgod_vd" ] || continue; if [ "$(date +%s)"', script)
        bindir, log = self.wrappers("date")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=0|0", result.stdout)
        dates = [l for l in log.read_text().splitlines() if l.startswith("date +%s")]
        self.assertEqual(len(dates), 4, dates)


    def test_round320_dupscan_grouping_unsorted_without_size_sort(self):
        # 第 320 轮：dupscan 候选分组 awk 自己两遍读文件统计同大小，去掉上游 sort -n 与
        # $T/sized.n / $T/sized(raw→) 中转；非相邻的同大小文件也必须成组。
        import shlex
        content_a = b"A" * 1100000
        content_b = b"B" * 1200000
        paths = {}
        for name, data in (("a1.bin", content_a), ("b1.bin", content_b),
                           ("a2.bin", content_a), ("b2.bin", content_b),
                           ("u.bin", b"U" * 1300000)):
            p = self.sd / name
            p.write_bytes(data)
            paths[name] = str(p)
        report = self.export("script", "dupscan")
        scan = self.export("scanlist", "dupscan")
        for script in (report, scan):
            self.assertIn("cnt[a[1]]++", script)
            self.assertIn("if(cnt[a[1]]>1){cn++; print lines[i] > (d \"/cand.\" (cn%4))}", script)
            self.assertNotIn("$T/sized", script)
            self.assertNotIn("while((getline line < f) > 0)", script)
            self.assertNotIn("sort -n", script)
            self.assertNotIn("sized.n", script)
            self.assertNotIn("$T/hsorted", script)
        bindir, log = self.wrappers("find", "sort", "awk")
        finder = bindir / "find"
        order = (("1100000", "a1.bin"), ("1200000", "b1.bin"),
                 ("1100000", "a2.bin"), ("1200000", "b2.bin"),
                 ("1300000", "u.bin"))
        body = ["#!/bin/sh", "printf 'find %s\\n' \"$*\" >> " + shlex.quote(str(log)),
                'case "$*" in', "  *'/ -maxdepth 0 '*) exit 0;;",
                '  *"S%s"*)']
        for size, name in order:
            body.append("    printf 'S%s\\t%s\\000' " + shlex.quote(size) + " " + shlex.quote(paths[name]))
        body.append("    ;;") ; body.append("  *)")
        for size, name in order:
            body.append("    printf '%s\\t%s\\n' " + shlex.quote(size) + " " + shlex.quote(paths[name]))
        body.append("    ;;") ; body.append("esac")
        body.append("exit 0")
        finder.write_text("\n".join(body) + "\n")
        finder.chmod(0o755)

        r = self.run_script(report, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=2|2300000", r.stdout)
        self.assertIn(paths["a1.bin"], r.stdout)
        self.assertIn(paths["b2.bin"], r.stdout)
        self.assertNotIn(paths["u.bin"], r.stdout)
        calls = log.read_text().splitlines()
        # 第 334 轮：最终分组改为 awk 直读 4 分片，sort 调用 1→0。
        self.assertEqual([l for l in calls if l.startswith("sort ")], [], calls)
        self.assertFalse(any("sized" in l for l in calls if l.startswith("sort ")), calls)

        log.write_text("")
        s = self.run_script(scan, bindir)
        self.assertEqual(s.returncode, 0, s.stderr)
        self.assertIn("ADGOD_SCAN_DONE", s.stdout)
        items = self.parse_scan_items(s.stdout)
        self.assertEqual(len(items), 2, items)
        self.assertTrue(items.issubset({paths["a1.bin"], paths["a2.bin"],
                                        paths["b1.bin"], paths["b2.bin"]}), items)
        calls = log.read_text().splitlines()
        self.assertEqual([l for l in calls if l.startswith("sort ")], [], calls)


    def test_round321_memtrim_and_f2fs_fixed_reads_use_shell_builtins(self):
        # 第 321 轮：memTrim 的 /proc/meminfo 两次 awk 改为 shell 内建 read 函数（awk 2→0）；
        # f2fs 读 dirty_segments 的 $(cat "$f") 改为 IFS= read -r 重定向（cat 外进程去掉）。
        mem = self.export("script", "memtrim")
        self.assertNotIn("awk '/MemAvailable", mem)
        self.assertIn("adgod_memkb() { adgod_mk=0; while read -r adgod_k adgod_v adgod_r", mem)
        self.assertIn("done < /proc/meminfo 2>/dev/null", mem)
        self.assertIn("adgod_memkb; before=$adgod_mk;", mem)
        self.assertIn("adgod_memkb; after=$adgod_mk;", mem)
        f2 = self.export("script", "f2fs")
        self.assertNotIn('dirty=$(cat "$f"', f2)
        self.assertNotIn("$(cat \"$f\" 2>/dev/null)", f2)
        self.assertIn('IFS= read -r dirty < "$f" 2>/dev/null || :; break;', f2)
        bindir, log = self.wrappers("awk", "cat")
        result = self.run_script(mem, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"可用内存 \d+MB -> \d+MB")
        self.assertIn("STAT=0|0", result.stdout)
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertEqual([l for l in calls if l.startswith("awk ")], [], calls)
        self.assertEqual([l for l in calls if l.startswith("cat ")], [], calls)


    def test_round322_oldfile_merges_screenshot_roots_and_skips_missing(self):
        # 第 322 轮：oldfile 勾选扫描把同谓词的两个截图根合并为一次 find；缺失其中一根
        # 只传存在的目录、不报错，仍能扫到另一根。
        self.write_cfg("scan.md", "旧文件天数=90\n截图天数=180\n")
        dcim = self.sd / "DCIM" / "Screenshots"
        dcim.mkdir(parents=True)
        hit = dcim / "old.png"
        hit.write_bytes(b"png")
        self.age_file(hit, 200)
        script = self.export("scanlist", "oldfile")
        self.assertIn("adgod_sfr", script)
        bindir, log = self.wrappers("find")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.parse_scan_items(r.stdout), {str(hit)})
        finds = [l for l in log.read_text().splitlines()
                 if l.startswith("find ") and str(dcim) in l]
        self.assertEqual(len(finds), 1, finds)
        self.assertIn("Screenshots", finds[0])
        # 两个截图根都不存在时也不执行截图 find（只留 Download 可能的一次 + probe）。
        hit.unlink()
        dcim.rmdir()
        log.write_text("")
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(self.parse_scan_items(r2.stdout), set())
        finds2 = [l for l in log.read_text().splitlines()
                  if l.startswith("find ") and "Screenshots" in l]
        self.assertEqual(finds2, [])


    def test_round323_logcat_batches_buffer_clears_with_fallback(self):
        # 第 323 轮：logcat 清空 7 个缓冲区合并为单次多 -b 命令，成功时 logcat/timeout 各 8→2；
        # 组合命令失败（如某 buffer 不支持）时回退旧逐 buffer 循环并保留部分成功计数。
        import shlex
        script = self.export("script", "logcat")
        self.assertIn("logcat -b main -b system -b radio -b events -b kernel -b crash -b default -c", script)
        self.assertIn("for lb in main system radio events kernel crash default; do adgod_timeout 10 logcat -c -b", script)
        bindir, log = self.wrappers("timeout")
        lc = bindir / "logcat"
        lc.write_text(
            "#!/bin/sh\n"
            f"printf 'logcat %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "exit 0\n")
        lc.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("清空缓冲区 8 个", r.stdout)
        self.assertIn("STAT=8|0", r.stdout)
        calls = log.read_text().splitlines()
        lc_calls = [l for l in calls if l.startswith("logcat ")]
        tm_calls = [l for l in calls if l.startswith("timeout ")]
        tm_lc = [l for l in tm_calls if l.startswith("timeout 10 logcat ")]
        self.assertEqual(len(lc_calls), 2, lc_calls)
        self.assertEqual(len(tm_lc), 2, tm_calls)
        self.assertEqual(len(tm_calls), 3, tm_calls)  # 2 次 logcat + 1 次合并 find 超时包装
        self.assertIn("-b main -b system -b radio -b events -b kernel -b crash -b default -c", lc_calls[0])

        # 回退：拒绝多 -b 组合命令，逐 buffer 7 次 + 单独 logcat -c 1 次均成功。
        log.write_text("")
        lc.write_text(
            "#!/bin/sh\n"
            f"printf 'logcat %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \"$*\" in *'-b main -b system'*) exit 1;; esac\n"
            "exit 0\n")
        lc.chmod(0o755)
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("清空缓冲区 8 个", r2.stdout)
        self.assertIn("STAT=8|0", r2.stdout)
        calls = log.read_text().splitlines()
        lc_calls = [l for l in calls if l.startswith("logcat ")]
        self.assertEqual(len(lc_calls), 9, lc_calls)
        tm_lc = [l for l in calls if l.startswith("timeout 10 logcat ")]
        self.assertEqual(len(tm_lc), 9, calls)


    def test_round324_corpse_package_list_guard_without_grep(self):
        # 第 324 轮：corpse 报告/勾选包名索引在 shell 内统计 package: 行数替代外部 grep -q 守卫，
        # 无 package: 行时仍按旧口径失败并拒绝生成结论/候选。
        import shlex
        os_dir = self.sd / "Android" / "data"
        (os_dir / "com.keep.app").mkdir(parents=True)
        stale = os_dir / "com.stale.one"
        stale.mkdir()
        (self.sd / "Android" / "obb").mkdir(parents=True)
        (self.data / "data").mkdir(parents=True)
        report = self.export("script", "corpse")
        scan = self.export("scanlist", "corpse")
        for script in (report, scan):
            self.assertIn("adgod_pgn=0", script)
            self.assertIn("case \"$adgod_pl\" in package:*)", script)
            self.assertNotIn("grep -q '^package:'", script)
        bindir, log = self.wrappers("grep")
        pm = bindir / "pm"
        pm.write_text(
            "#!/bin/sh\n"
            "printf 'WARNING: noise\\r\\npackage:com.keep.app\\r\\npackage:com.other\\r\\n'\n")
        pm.chmod(0o755)
        r = self.run_script(report, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("疑似残留 1 处", r.stdout)
        self.assertIn("com.stale.one", r.stdout)
        s = self.run_script(scan, bindir)
        self.assertEqual(s.returncode, 0, s.stderr)
        self.assertIn("ADGOD_SCAN_DONE", s.stdout)
        self.assertEqual(self.parse_scan_items(s.stdout), {str(stale)})
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertEqual([l for l in calls if l.startswith("grep ")], [], calls)

        # 无任何 package: 行：旧 grep 守卫失败 → 新 package 计数为 0，同样失败且不出结论/候选。
        log.write_text("")
        pm.write_text("#!/bin/sh\nprintf 'notapackage line\\n'\n")
        pm.chmod(0o755)
        r2 = self.run_script(report, bindir)
        self.assertNotEqual(r2.returncode, 0)
        self.assertNotIn("疑似残留 0 处", r2.stdout)
        self.assertIn("未生成残留结论", r2.stdout)
        self.assertIn("STAT=0|0", r2.stdout)
        self.assertIn("包名查询失败或结果为空", r2.stdout)
        s2 = self.run_script(scan, bindir)
        self.assertNotEqual(s2.returncode, 0)
        self.assertNotIn("ADGOD_SCAN_DONE", s2.stdout)


    def test_round325_trashlist_uses_proc_self_exe_without_readlink(self):
        # 第 325 轮：回收站列表批处理 worker 路径直接用 /proc/$$/exe，
        # 去掉启动时一次 readlink 外进程，大索引快路径仍完整输出 64 条。
        from test_common import record as _record
        script = self.export("trashlist")
        self.assertIn("adgod_self=/proc/$$/exe;", script)
        self.assertNotIn('readlink -f "/proc/$$/exe"', script)
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        records = []
        for i in range(64):
            dest = trash / f"obj{i}"
            orig = self.sd / f"orig{i}.txt"
            dest.write_bytes(b"x")
            records.append(_record(dest, orig))
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        bindir, log = self.wrappers("readlink", "xargs", "tr")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertEqual(result.stdout.count("ADGOD_ITEM_B64"), 64, result.stdout[:300])
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertEqual([l for l in calls if l.startswith("readlink ")], [], calls)



    def test_round326_storage_df_merges_partitions_with_fallback(self):
        # 第 326 轮：storageScan 两个分区 df 合并为一次外进程（输出一次表头两行）；
        # 合并失败时回退逐分区重跑，保留逐分区失败计数与原失败提示。
        import shlex
        (self.sd / "One").mkdir()
        (self.sd / "One" / "f.bin").write_bytes(b"x" * 10)
        script = self.export("script", "storage")
        self.assertIn('adgod_storage_df() { adgod_df_out=$(timeout 5 df -h "$@" 2>/dev/null); adgod_rc=$?;', script)
        self.assertIn('if adgod_storage_df "$adgod_storage_root" /data; then :; else', script)
        self.assertIn('for adgod_partition in "$adgod_storage_root" /data; do', script)
        bindir, log = self.wrappers("df")
        wrapper = bindir / "df"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'df %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "if [ \"$#\" -ge 3 ]; then exit 1; fi\n"
            "printf 'Filesystem Size Used Avail Use%% Mounted on\\n'\n"
            "printf 'fake %s\\n' \"$2\"\n")
        wrapper.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=0|0", r.stdout)
        self.assertNotIn("分区容量读取失败", r.stdout)
        calls = log.read_text().splitlines()
        df_calls = [l for l in calls if l.startswith("df ")]
        # 合并调用失败 1 次 + 逐分区回退各 1 次。
        self.assertEqual(len(df_calls), 3, df_calls)
        self.assertEqual(df_calls[0], f"df -h {self.sd} /data")
        self.assertIn(f"df -h {self.sd}", df_calls[1:])
        self.assertIn("df -h /data", df_calls[1:])

        # 合并成功路径只调用一次 df，输出包含两行结果且无回退。
        log.write_text("")
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'df %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "printf 'Filesystem Size Used Avail Use%% Mounted on\\n'\n"
            "printf 'fake %s\\n' \"$2\"\n"
            "printf 'fake %s\\n' \"$3\"\n")
        wrapper.chmod(0o755)
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("STAT=0|0", r2.stdout)
        self.assertNotIn("分区容量读取失败", r2.stdout)
        calls2 = log.read_text().splitlines()
        df_calls2 = [l for l in calls2 if l.startswith("df ")]
        self.assertEqual(df_calls2, [f"df -h {self.sd} /data"])
        self.assertIn(f"fake {self.sd}", r2.stdout)
        self.assertIn("fake /data", r2.stdout)

        # 回退时单个分区失败仍逐项计数并输出原失败提示。
        log.write_text("")
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'df %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "if [ \"$#\" -ge 3 ]; then exit 1; fi\n"
            "if [ \"$2\" = /data ]; then exit 1; fi\n"
            "printf 'Filesystem Size Used Avail Use%% Mounted on\\n'\n"
            "printf 'fake %s\\n' \"$2\"\n")
        wrapper.chmod(0o755)
        r3 = self.run_script(script, bindir)
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertIn("分区容量读取失败（退出码 1）：/data", r3.stdout)
        self.assertIn("部分结果", r3.stdout)
        self.assertIn("分区容量失败 1 处", r3.stdout)
        self.assertIn("STAT=0|0", r3.stdout)
        calls3 = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls3 if l.startswith("df ")]), 3, calls3)


    def test_round328_oldfile_report_merges_download_and_screenshot_find(self):
        # 第 328 轮：oldfile 报告把不同谓词的 Download 与两个截图根合并进一次 find；
        # 缺失根仍继续其余根，输出/统计与旧两次 find 一致。
        self.write_cfg("scan.md", "旧文件天数=90\n截图天数=180\n")
        download = self.sd / "Download"
        download.mkdir()
        big = download / "old328.bin"
        with big.open("wb") as f:
            f.truncate(11 * 1024 * 1024)
        self.age_file(big, 120)
        shot = self.sd / "Pictures" / "Screenshots" / "only.png"
        shot.parent.mkdir(parents=True)
        shot.write_bytes(b"s" * 23)
        self.age_file(shot, 200)
        bindir, log = self.wrappers("find")
        script = self.export("script", "oldfile")
        self.assertIn('\\( \\(', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        total = 11 * 1024 * 1024 + 23
        self.assertIn(f"STAT=2|{total}", result.stdout)
        finds = [l for l in log.read_text().splitlines() if l.startswith("find ")]
        self.assertEqual(len(finds), 2, finds)  # probe + merged
        merged = [l for l in finds if str(download) in l]
        self.assertEqual(len(merged), 1, finds)
        self.assertIn("-size +10M -mtime +90", merged[0])
        self.assertIn(str(shot.parent), merged[0])
        self.assertIn("-mtime +180", merged[0])
        self.assertIn("-o", merged[0])


    def test_round329_oldfile_selection_merges_download_and_screenshot_find(self):
        # 第 329 轮：oldfile 勾选扫描把不同谓词的 Download 与两个截图根合并为一次 find；
        # 缺失根过滤后仍只传存在的目录，命中文件与旧口径一致。
        self.write_cfg("scan.md", "旧文件天数=90\n截图天数=180\n")
        download = self.sd / "Download"
        download.mkdir()
        big = download / "old329.bin"
        with big.open("wb") as f:
            f.truncate(11 * 1024 * 1024)
        self.age_file(big, 120)
        shot = self.sd / "DCIM" / "Screenshots" / "s329.png"
        shot.parent.mkdir(parents=True)
        shot.write_bytes(b"png")
        self.age_file(shot, 200)
        bindir, log = self.wrappers("find")
        result = self.run_script(self.export("scanlist", "oldfile"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(big), str(shot)})
        finds = [l for l in log.read_text().splitlines() if l.startswith("find ")]
        self.assertEqual(len(finds), 2, finds)  # probe + merged
        merged = [l for l in finds if str(download) in l]
        self.assertEqual(len(merged), 1, finds)
        self.assertIn(str(download), merged[0])
        self.assertIn(str(shot.parent), merged[0])
        self.assertIn(str(self.sd / "Pictures" / "Screenshots"), merged[0])  # 缺失根在谓词中，未作起始路径
        self.assertIn("-o", merged[0])
        self.assertIn("-size +10M -mtime +90", merged[0])
        self.assertIn("-mtime +180", merged[0])
        # 只存在截图根（Download 缺失）仍命中，且不把缺失的 Download 传作起始路径。
        big.unlink()
        download.rmdir()
        log.write_text("")
        r2 = self.run_script(self.export("scanlist", "oldfile"), bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(self.parse_scan_items(r2.stdout), {str(shot)})
        finds2 = [l for l in log.read_text().splitlines()
                  if l.startswith("find ") and str(shot.parent) in l]
        self.assertEqual(len(finds2), 1, finds2)
        roots_part = finds2[0].split(" (")[0]
        self.assertNotIn(str(download), roots_part)


    def test_round330_system_and_logcat_merge_datalog_find(self):
        # 第 330 轮：system 与 logcat 把 /data/log 合并进主 find（-path 过滤只保留 mtime+0），
        # find 调用各 3→2；/data/log 的新文件仍不进入清理清单，其它根文件全部保留。
        old = __import__("time").time() - 2 * 86400
        for task in ("system", "logcat"):
            for rel in ("system/dropbox/drop.bin", "tombstones/tomb.bin", "anr/anr.bin",
                        "cache/sys.bin"):
                p = self.data / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"x")
            datalog = self.data / "log"
            datalog.mkdir(exist_ok=True)
            oldlog = datalog / "old.log"
            oldlog.write_bytes(b"o")
            os.utime(oldlog, (old, old))
            newlog = datalog / "new.log"
            newlog.write_bytes(b"n")
            script = self.export("script", task)
            self.assertIn("/data/log", script)
            self.assertIn("! -path '/data/log/*' -o -mtime +0", script)
            bindir, log = self.wrappers("find")
            log.write_text("")
            r = self.run_script(script, bindir)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))
            expected = "STAT=5|5" if task == "system" else "STAT=4|4"
            self.assertIn(expected, r.stdout, (task, r.stdout))
            self.assertFalse(oldlog.exists())
            self.assertTrue(newlog.exists())
            newlog.unlink()


    def test_round331_dupscan_spawns_workers_only_for_nonempty_shards(self):
        # 第 331 轮：hashShards 只为非空候选分片启动后台 worker，空分片直接留空 hashed 文件；
        # 2 个同内容候选时只 2 个分片非空，worker 数 4→2，结果不变。
        import shlex
        for name in ("a.bin", "b.bin"):
            (self.sd / name).write_bytes(b"D" * 1200000)
        script = self.export("scanlist", "dupscan")
        self.assertIn('if [ -s "$T/cand.$k" ]; then', script)
        marker = 'ADGOD_SEL_WORK=$k;'
        self.assertIn(marker, script)
        bindir, log = self.wrappers("sha256sum")
        log.write_text("")
        probe = script.replace(marker, f"printf 'worker %s\\n' \"$k\" >> {shlex.quote(str(log))}; " + marker, 1)
        result = self.run_script(probe, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        items = self.parse_scan_items(result.stdout)
        self.assertEqual(len(items), 1, items)
        workers = [l for l in log.read_text().splitlines() if l.startswith("worker ")]
        self.assertEqual(len(workers), 2, workers)
        self.assertEqual(sorted(workers), ["worker 1", "worker 2"])


    def test_round332_apptop_merges_two_du_and_awk_into_one(self):
        # 第 332 轮：apptop 内部/外部数据排行合并为 1 次 du + 1 次 awk（原 2+2），
        # 各自 TOP20 独立排序、节标题与统计行保持原样。
        import shlex
        script = self.export("script", "apptop")
        self.assertIn("timeout 30 du -sk /data/data/* '/storage/emulated/0/Android/data'/*", script)
        self.assertEqual(script.count("| awk "), 1, script)
        self.assertEqual(script.count("du -sk"), 1, script)
        self.assertIn("adgod_put2(sec,kb,line)", script)
        bindir, log = self.wrappers("du", "awk")
        du = bindir / "du"
        lines = ["#!/bin/sh", f"printf 'du %s\\n' \"$*\" >> {shlex.quote(str(log))}"]
        for i in range(1, 26):
            val = str(self.data / "data" / f"com.inner{i}")
            lines.append(f"printf '%d\\t%s\\n' {i * 1000} {shlex.quote(val)}")
        for i in range(1, 26):
            val = str(self.sd / "Android" / "data" / f"com.outer{i}")
            lines.append(f"printf '%d\\t%s\\n' {i * 500} {shlex.quote(val)}")
        du.write_text("\n".join(lines) + "\n")
        du.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout.splitlines()
        inner_head = "== 内部数据 " + str(self.data / "data") + " TOP20 =="
        outer_head = "== 外部数据 " + str(self.sd) + "/Android/data TOP20 =="
        self.assertIn(inner_head, out)
        self.assertIn(outer_head, out)
        self.assertEqual(out.count(inner_head), 1)
        self.assertEqual(out.count(outer_head), 1)
        self.assertEqual(sum(1 for l in out if " MB  " in l), 40, out)
        self.assertTrue(any("24.4 MB" in l and "com.inner25" in l for l in out), out)
        self.assertTrue(any("12.2 MB" in l and "com.outer25" in l for l in out), out)
        self.assertFalse(any("com.inner5" in l for l in out), out)
        self.assertFalse(any("com.outer5" in l for l in out), out)
        self.assertIn("STAT=0|0", r.stdout)
        calls = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls if l.startswith("du ")]), 1, calls)
        self.assertEqual(len([l for l in calls if l.startswith("awk ")]), 1, calls)


    def test_round333_scan_reuses_initial_clock_for_first_budget_check(self):
        # 第 333 轮：scan 首轮预算检查复用 deadlineInitWithClock 留下的起始时间；
        # 第 339 轮合并公共/缓存根为一次 find 后，两批删除变一批，date 调用 4→2。
        (self.sd / ".cache").mkdir()
        (self.sd / ".cache" / "a.tmp").write_bytes(b"a" * 10)
        cache = self.sd / "Android" / "data" / "com.app" / "cache"
        cache.mkdir(parents=True)
        (cache / "b.tmp").write_bytes(b"b" * 20)
        script = self.export("script", "scan")
        self.assertIn("adgod_deadline_now=$(date +%s); ADGOD_DEADLINE=${ADGOD_DEADLINE:-$((adgod_deadline_now+70))}", script)
        self.assertIn("adgod_an=$adgod_deadline_now;", script)
        self.assertNotIn('if [ "$adgod_deadline_now" -ge "$ADGOD_DEADLINE" ]', script)
        bindir, log = self.wrappers("date")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|30", result.stdout)
        dates = [l for l in log.read_text().splitlines() if l.startswith("date +%s")]
        self.assertEqual(len(dates), 2, dates)

    def test_round339_scan_merges_common_roots_into_cache_batch_and_reuses_clock(self):
        # 第 339 轮：scan 公共目录与 Android/data 缓存目录合并进同一次 find（2→1），
        # 首轮预算检查复用起始时钟，批后刷新时间，保留公共+缓存根与 64 根有界分批。
        (self.sd / ".cache").mkdir()
        (self.sd / ".cache" / "a.tmp").write_bytes(b"a" * 11)
        cache = self.sd / "Android" / "data" / "com.app" / "cache"
        cache.mkdir(parents=True)
        (cache / "b.tmp").write_bytes(b"b" * 22)
        script = self.export("script", "scan")
        self.assertIn("for adgod_pr in '/data/local/tmp' '/cache' '/data/cache' '/storage/emulated/0/.cache'", script)
        self.assertIn("adgod_an=$adgod_deadline_now;", script)
        self.assertIn("adgod_an=$(date +%s); set --; fi;", script)
        bindir, log = self.wrappers("find", "date")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|33", result.stdout)
        calls = self.find_calls(log)
        self.assertEqual(len(calls), 1, calls)
        self.assertIn(f"{self.sd}/.cache", calls[0])
        self.assertIn(f"{self.sd}/Android/data/com.app/cache", calls[0])
        dates = [l for l in log.read_text().splitlines() if l.startswith("date +%s")]
        self.assertEqual(len(dates), 2, dates)


    def test_round334_dupscan_final_grouping_reads_shards_without_sort(self):
        # 第 334 轮：dupscan 报告与勾选扫描最终分组去掉外部 sort 与 hsorted 中转，
        # awk 两遍直读 4 个 hashed 分片；重复组跨分片仍正确成组，sort 调用 0。
        content_a = b"A" * 1100000
        content_b = b"B" * 1200000
        for name in ("a1.bin", "a2.bin", "a3.bin"):
            (self.sd / name).write_bytes(content_a)
        for name in ("b1.bin", "b2.bin", "b3.bin", "b4.bin"):
            (self.sd / name).write_bytes(content_b)
        report = self.export("script", "dupscan")
        scan = self.export("scanlist", "dupscan")
        for script in (report, scan):
            self.assertNotIn("$T/hsorted", script)
            self.assertNotIn('sort "$T/hashed', script)
            self.assertIn('dir "/hashed." k', script)
        expected_total = 2 * 1100000 + 3 * 1200000
        bindir, log = self.wrappers("sort")
        log.write_text("")
        r = self.run_script(report, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=5|" + str(expected_total), r.stdout)
        self.assertEqual(r.stdout.count("组 "), 2, r.stdout)
        self.assertEqual(r.stdout.count("  重复: "), 5, r.stdout)
        self.assertEqual([l for l in log.read_text().splitlines() if l.startswith("sort ")], [])
        log.write_text("")
        s = self.run_script(scan, bindir)
        self.assertEqual(s.returncode, 0, s.stderr)
        self.assertIn("ADGOD_SCAN_DONE", s.stdout)
        items = self.parse_scan_items(s.stdout)
        self.assertEqual(len(items), 5, items)
        self.assertEqual([l for l in log.read_text().splitlines() if l.startswith("sort ")], [])


    def test_round335_trashlist_counts_existing_items_without_wc_on_m(self):
        # 第 335/381 轮：回收站列表把“存在项数”与 .tl.m 生成合并计数，计数直接存入 shell 变量，
        # 不再对 .tl.m 执行 wc -l，也不写/回读 .tl.n 临时文件；快路径与回退路径都只剩 .tl.s 的 1 次 wc。
        import base64
        from test_common import record
        script = self.export("trashlist")
        self.assertNotIn('.work.$$.tl.n', script)
        self.assertNotIn('.work.$$.tl.m', script)
        self.assertIn('adgod_fast_n=${adgod_fast_c##*"$ADGOD_LF"}', script)
        self.assertIn('print (f[2] "\\t" f[3]); c++', script)
        self.assertIn('print c+0 }', script)
        self.assertIn('adgod_tn=$adgod_fast_n', script)
        self.assertIn('adgod_tn=$adgod_tl_n', script)
        for label, extra in (("fast", ""), ("fallback", "legacy-335-row\n")):
            import shutil
            trash_dir = self.sd / ".adgod-trash"
            if trash_dir.exists():
                shutil.rmtree(trash_dir)
            if self.index_dir.exists():
                shutil.rmtree(self.index_dir)
            expected = self._trash_list_fixture(70)
            idx = self.index_dir / "index.tsv"
            if extra:
                idx.write_text(idx.read_text(encoding="utf-8") + extra, encoding="utf-8")
            bindir, log = self.wrappers("wc")
            log.write_text("")
            result = self.run_script(script, bindir)
            self.assertEqual(result.returncode, 0, result.stderr)
            items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
            decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                       for l in items]
            self.assertEqual(decoded, expected, label)
            wc_l = [l for l in log.read_text().splitlines() if l.startswith("wc -l")]
            self.assertEqual(len(wc_l), 0, (label, wc_l))
            self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [], label)


    def test_round336_logfiles_merges_download_with_cache_batches(self):
        # 第 336 轮：logfiles 报告与勾选扫描把 Download 静态根加入 Android/data 缓存批次，
        # 缓存根不超过批次上限时合并为一次 find；只有 Download 存在时也照常检出。
        import shutil
        download = self.sd / "Download"
        download.mkdir()
        dl_old = download / "old336.log"
        dl_old.write_bytes(b"a" * 11)
        self.age_file(dl_old, 9)
        caches = []
        for i in range(3):
            d = self.sd / "Android" / "data" / f"com.r336{i}" / "cache"
            d.mkdir(parents=True)
            f = d / f"old{i}.tmp"
            f.write_bytes(b"b" * (12 + i))
            self.age_file(f, 9)
            caches.append(str(f))
        report = self.export("script", "logfiles")
        scan = self.export("scanlist", "logfiles")
        bindir, log = self.wrappers("find")
        log.write_text("")
        r = self.run_script(report, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=4|50", r.stdout)
        finds = self.find_calls(log)
        self.assertEqual(len(finds), 1, finds)
        self.assertIn(str(download), finds[0])
        for c in caches:
            self.assertIn(c.rsplit("/", 1)[0], finds[0])
        log.write_text("")
        s = self.run_script(scan, bindir)
        self.assertEqual(s.returncode, 0, s.stderr)
        self.assertIn("ADGOD_SCAN_DONE", s.stdout)
        items = self.parse_scan_items(s.stdout)
        self.assertEqual(items, {str(dl_old), *caches})
        finds2 = [c for c in self.find_calls(log) if "-maxdepth 0 -printf" not in c]
        self.assertEqual(len(finds2), 1, finds2)
        self.assertIn(str(download), finds2[0])
        # 删除全部缓存目录后只剩 Download，仍一次 find 命中并正确输出。
        for i in range(3):
            shutil.rmtree(self.sd / "Android" / "data" / f"com.r336{i}")
        dl_old.write_bytes(b"a" * 11)
        self.age_file(dl_old, 9)
        log.write_text("")
        r2 = self.run_script(report, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("STAT=1|11", r2.stdout)
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))


    def test_round337_trashlist_reads_validated_index_without_tl_all(self):
        # 第 337 轮：列表快路径不再写 .tl.all 元数据中转文件；状态过滤 awk 直接读已校验索引，
        # 仍按状态 1 输出原规范 d/o 字段，70 条列表与特殊字符顺序/大小一致。
        import base64
        script = self.export("trashlist")
        self.assertNotIn(".work.$$.tl.all", script)
        self.assertNotIn("> all", script)
        self.assertIn('| awk -F"$ADGOD_TAB" -v idx="$ADGOD_INDEX_FILE" ', script)
        self.assertIn('"$ADGOD_INDEX_FILE"; printf', script)
        self.assertIn('print (f[2] "\\t" f[3]); c++', script)
        expected = self._trash_list_fixture(70)
        bindir, log = self.wrappers("awk")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in items]
        self.assertEqual(decoded, expected)
        self.assertEqual(result.stdout.count("ADGOD_ITEM_B64"), 70)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])
        calls = log.read_text().splitlines()
        self.assertFalse(any(".tl.all" in l for l in calls), calls)
        self.assertTrue(any(str(self.index_dir / "index.tsv") in l for l in calls), calls)


    def test_round338_empty_merges_common_dirs_into_file_batch_find(self):
        # 第 338 轮：empty 文件阶段把 7 个公共目录作为初始根加入 Android/data 缓存批次，
        # 同谓词同深度合并为一次 find（文件阶段 2→1）；空目录阶段仍分公共/缓存两次。
        script = self.export("script", "empty")
        self.assertIn("for adgod_pr in '/data/local/tmp' '/cache' '/data/cache' '/storage/emulated/0/.cache'", script)
        self.assertEqual(script.count("-mindepth 1 -maxdepth 4 -type f -empty"), 2)
        common = self.sd / ".cache"
        (common / "sub").mkdir(parents=True)
        empty_common = common / "e.tmp"
        empty_common.write_bytes(b"")
        cache = self.sd / "Android" / "data" / "com.r338" / "cache"
        (cache / "csub").mkdir(parents=True)
        empty_cache = cache / "c.tmp"
        empty_cache.write_bytes(b"")
        bindir, log = self.wrappers("find")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|0", result.stdout)
        self.assertFalse(empty_common.exists())
        self.assertFalse(empty_cache.exists())
        self.assertFalse((common / "sub").exists())
        self.assertFalse((cache / "csub").exists())
        finds = self.find_calls(log)
        file_finds = [c for c in finds if "-maxdepth 4 -type f" in c]
        self.assertEqual(len(file_finds), 1, finds)
        self.assertIn(str(common), file_finds[0])
        self.assertIn(str(cache), file_finds[0])
        self.assertEqual(len(finds), 3, finds)

    def test_round340_trashlist_streams_base64_without_tl_bin_and_falls_back_on_failure(self):
        # 第 340 轮：trashlist 快路径去掉 .tl.bin 全量中转文件，base64 -d 经管道直供
        # tr/xargs，退出码走 FD5 的 .tl.brc（FD9 保持索引锁）；失败时仍回退旧逐条路径并清理工作文件。
        import shlex
        import shutil
        from test_common import record as _record
        script = self.export("trashlist")
        self.assertNotIn("$adgod_tl.bin", script)
        self.assertNotIn(".work.$$.tl.bin", script)
        self.assertIn("exec 5>> \"$adgod_tl.brc\"", script)
        self.assertIn("exec 5>&-; adgod_bcnt=0; adgod_brc=''; while IFS= read -r adgod_brc || [ -n \"$adgod_brc\" ]; do adgod_bcnt=$((adgod_bcnt+1)); [ \"$adgod_brc\" = 0 ] || adgod_fast_ok=0; done < \"$adgod_tl.brc\"; [ \"$adgod_bcnt\" = 2 ] || adgod_fast_ok=0;", script)
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        records = []
        expected = []
        for i in range(65):
            dest = trash / f"obj{i}"
            orig = self.sd / f"orig-{i}.txt"
            dest.write_bytes(b"x" * (i + 1))
            records.append(_record(dest, orig))
            expected.append((str(dest), i + 1))
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        bindir, log = self.wrappers("base64")
        real = shutil.which("base64")
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \" $* \" in *\" -d \"*) exit 1;; esac\n"
            f"exec {shlex.quote(real)} \"$@\"\n")
        wrapper.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(decoded, expected)
        self.assertEqual(sum(1 for l in log.read_text().splitlines() if l.startswith("base64 -d")), 1)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round341_trashlist_checks_du_line_count_inside_format_awk_without_wc(self):
        # 第 341 轮：trashlist 快/慢路径不再对 .tl.s 执行 wc -l / adgod_line_count；
        # 最终格式 awk 读大小文件时按 nrec 校验行数，匹配直接输出，不匹配退出 3 回退 worker。
        import base64
        script = self.export("trashlist")
        self.assertNotIn("adgod_line_count", script)
        self.assertIn("if (nrec > 0 && ns != nrec) exit 3", script)
        self.assertIn('adgod_tl_fmt "$adgod_tn" 3<<EOF', script)
        self.assertIn("if [ \"$adgod_frc\" = 3 ]; then xargs -0 -n 256 sh -c ", script)
        self.assertIn("adgod_tl_fmt 0 3<<EOF", script)
        self.assertIn('if [ "$adgod_frc" != 0 ]; then ', script)
        expected = self._trash_list_fixture(70)
        bindir, log = self.wrappers("wc", "awk")
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in items]
        self.assertEqual(decoded, expected)
        calls = log.read_text().splitlines()
        self.assertEqual([l for l in calls if l.startswith("wc -l")], [])
        self.assertTrue(any("-v nrec=" in l for l in calls if l.startswith("awk ")), calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round342_trashlist_format_awk_streams_stdout_without_tl_out_or_cat(self):
        # 第 342 轮：trashlist 最终格式 awk 直接写 stdout，去掉 .tl.out 全量中转与 cat；
        # awk 失败（如 sfile 参数失败）时回退 shell 拼装仍只输出一份正确结果。
        import base64
        script = self.export("trashlist")
        self.assertNotIn("$adgod_tl.out", script)
        self.assertNotIn(".work.$$.tl.out", script)
        self.assertNotIn('cat "$adgod_tl.out"', script)
        self.assertIn("}' 2>/dev/null; }; ", script)
        expected = self._trash_list_fixture(70)
        bindir, log = self._awk_wrapper_conditional("sz[++ns]")
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(items), 70, result.stdout[-400:])
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in items]
        self.assertEqual(decoded, expected)
        self.assertTrue(any("sz[++ns]" in l for l in log.read_text().splitlines() if l.startswith("awk ")))
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round343_package_list_streams_pm_output_without_raw_temp_files(self):
        # 第 343 轮：app/dex2 的 pm list packages 输出直接管道给 adgod_pkg_lines
        # 流式写入 PK，不再先落 pkgs.raw/pmraw 临时文件再二次读取。
        app = self.export("script", "app")
        self.assertIn('adgod_timeout 10 pm list packages -3 2>/dev/null | adgod_pkg_lines > "$PK"', app)
        self.assertNotIn('pkgs.raw', app)
        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=com.test.*\n强制重新编译=1\n加速编译=0\n")
        dex = self.export("script", "dex2")
        dex_est = self.export("estimate", "dex2")
        self.assertIn('adgod_timeout 10 pm list packages -3 2>/dev/null | adgod_pkg_lines > "$T/pkgs"', dex)
        self.assertNotIn('pmraw', dex)
        self.assertIn('adgod_timeout 10 pm list packages -3 2>/dev/null | adgod_pkg_lines | { c=0; ', dex_est)
        self.assertNotIn('pmraw', dex_est)
        # 动态：app 仍按 pm 输出的包名清理缓存；dex2 预估仍识别包名。
        f = self.user0 / "com.test.app" / "cache" / "f343"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"x" * 17)
        bindir = self.root / "bin343"
        bindir.mkdir()
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.test.app\\r\\n'\n")
        pm.chmod(0o755)
        cmd = bindir / "cmd"
        cmd.write_text("#!/bin/sh\nexit 0\n")
        cmd.chmod(0o755)
        import shutil
        ls_log = bindir / "ls.log"
        ls = bindir / "ls"
        ls.write_text("#!/bin/sh\nprintf 'ls %s\\n' \"$*\" >> '" + str(ls_log) + "'\nexec '" + shutil.which("ls") + "' \"$@\"\n")
        ls.chmod(0o755)
        r = self.run_script(app, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=1|17", r.stdout)
        self.assertFalse(f.exists())
        # 管道解析必须直接产出 PK，不能靠空 PK 触发 ls 回退兜底。
        self.assertFalse(ls_log.exists())
        r2 = self.run_script(dex_est, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("预估可编译应用 1 个", r2.stdout)
        self.assertIn("STAT=1|0", r2.stdout)

    def test_round344_logfiles_reuses_initial_clock_and_refreshes_after_batch(self):
        # 第 344 轮：logfiles 起始时钟存入 adgod_deadline_now，androidDataCacheBatches
        # 首轮/末轮预算检查复用 $adgod_an，跑过一批 find 后才刷新时间；
        # 预算内单批/末批不再 fork date（旧实现固定多一次末轮 date）。
        download = self.sd / "Download"
        download.mkdir()
        old_dl = download / "old344.log"
        old_dl.write_bytes(b"d" * 10)
        self.age_file(old_dl, 9)
        caches = []
        for i in range(3):
            d = self.sd / "Android" / "data" / f"com.r344{i}" / "cache"
            d.mkdir(parents=True)
            f = d / f"old{i}.tmp"
            f.write_bytes(b"c" * (11 + i))
            self.age_file(f, 9)
            caches.append(str(f))
        script = self.export("script", "logfiles")
        self.assertIn("adgod_deadline_now=$(date +%s); ADGOD_DEADLINE=${ADGOD_DEADLINE:-$((adgod_deadline_now+180))}", script)
        self.assertIn("adgod_an=$adgod_deadline_now;", script)
        self.assertIn("adgod_an=$(date +%s); set --; fi;", script)
        self.assertNotIn('if [ "$(date +%s)" -ge "$ADGOD_DEADLINE" ]; then adgod_expired=1; else', script)
        bindir, log = self.wrappers("date", "find")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|46", result.stdout)
        dates = [l for l in log.read_text().splitlines() if l.startswith("date +%s")]
        # 1 次起始时间 + 1 次 xargs worker 预算守卫；清单层末轮预算检查复用起始时钟（旧实现 3 次）。
        self.assertEqual(len(dates), 2, dates)
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))
        # 第 437 轮：超过 64 根后仍分两批，批后刷新一次时间，末批复用刷新后的时间；共 2 次 date。
        for i in range(61):
            extra = self.sd / "Android" / "data" / f"com.batch344{i}" / "cache"
            extra.mkdir(parents=True)
            f = extra / "b.tmp"
            f.write_bytes(b"e")
            self.age_file(f, 9)
        log.write_text("")
        result2 = self.run_script(script, bindir)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertIn("STAT=65|107", result2.stdout)
        dates2 = [l for l in log.read_text().splitlines() if l.startswith("date +%s")]
        # 1 次起始 + 1 次首批后刷新 + 2 批 xargs worker 守卫；旧实现多一次末轮检查（5 次）。
        self.assertEqual(len(dates2), 4, dates2)
        self.assertEqual(len(self.find_calls(log)), 2, self.find_calls(log))

    def test_round437_scan_uses_64_cache_roots_per_find_batch(self):
        # 第 437 轮：192 个缓存根按 64 根一批执行，减少 find/rm_list worker 启动，统计不变。
        self.assertIn('if [ "$#" -ge 64 ]; then', self.export("script", "scan"))
        for app in range(64):
            for rel in ("cache", "code_cache", "files/cache"):
                cache = self.sd / "Android" / "data" / f"com.r432.{app:03d}" / rel
                cache.mkdir(parents=True, exist_ok=True)
                (cache / "clean.tmp").write_bytes(b"x")
        bindir, log = self.wrappers("find", "xargs")
        result = self.run_script(self.export("script", "scan"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=192|192", result.stdout)
        finds = self.find_calls(log)
        self.assertEqual(len(finds), 4, finds)  # 3 满批 + 末批
        xargs_calls = [line for line in log.read_text().splitlines() if line.startswith("xargs ")]
        self.assertEqual(len(xargs_calls), 9, xargs_calls)

    def test_round436_logfiles_selection_batches_64_cache_roots_per_find(self):
        # 第 436 轮：logfiles 勾选扫描 192 个缓存根按 64 根一批遍历，完整保留 192 个候选。
        script = self.export("scanlist", "logfiles")
        self.assertIn('if [ "$#" -ge 64 ]; then if [ "$adgod_pf_ok" = 1 ]; then adgod_sel_timeout 10', script)
        expected = set()
        for app in range(64):
            for rel in ("cache", "code_cache", "files/cache"):
                cache = self.sd / "Android" / "data" / f"com.r433.{app:03d}" / rel
                cache.mkdir(parents=True, exist_ok=True)
                path = cache / "old.tmp"
                path.write_bytes(b"x")
                self.age_file(path, 9)
                expected.add(str(path))
        bindir, log = self.wrappers("find", "xargs")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), expected)
        finds = self.find_calls(log)
        self.assertEqual(sum("-maxdepth 0 -printf" in call for call in finds), 1, finds)
        self.assertEqual(len(finds), 4, finds)  # 1 probe + 3 find batches
        xargs_calls = [line for line in log.read_text().splitlines() if line.startswith("xargs ")]
        self.assertEqual(len(xargs_calls), 1, xargs_calls)  # one downstream bounded record worker

    def test_round434_rm_list_probes_xargs_parallel_support_once_per_script(self):
        # 第 434 轮：Android/data find 批次共用父 shell 的一次 xargs -P 能力探测。
        script = self.export("script", "scan")
        self.assertIn("export ADGOD_XARGS_P; ", script)
        self.assertIn('[ "${ADGOD_XARGS_P:-0}" = 1 ] && adgod_p=\'-P 4\'; ', script)

        roots = []
        for app in range(64):
            for rel in ("cache", "code_cache", "files/cache"):
                cache = self.sd / "Android" / "data" / f"com.r434.{app:03d}" / rel
                cache.mkdir(parents=True, exist_ok=True)
                (cache / "clean.tmp").write_bytes(b"x")
                roots.append(cache)
        bindir, log = self.wrappers("find", "xargs")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=192|192", result.stdout)
        calls = log.read_text().splitlines()
        probes = [line for line in calls if line.startswith("xargs -P 1 true")]
        self.assertEqual(len(probes), 1, probes)
        self.assertEqual(len(self.find_calls(log)), 4, self.find_calls(log))

        # A caller-supplied capability result still bypasses the probe and controls batching.
        for cache in roots:
            (cache / "clean.tmp").write_bytes(b"x")
        log.write_text("")
        result = self.run_script("ADGOD_XARGS_P=0; export ADGOD_XARGS_P; " + script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=192|192", result.stdout)
        calls = log.read_text().splitlines()
        self.assertFalse(any(line.startswith("xargs -P 1 true") for line in calls), calls)
        self.assertFalse(any(" -P 4 " in line for line in calls if line.startswith("xargs ")), calls)

    def test_round435_batch_scan_and_logcat_share_xargs_probe(self):
        # 第 435 轮：共享前奏把缓存结果传给两个任务子 shell，整批只探测一次。
        batch = self.export("batch", "scan", "logcat")
        self.assertGreaterEqual(batch.count('adgod_rm_list - "$R"'), 2)

        cache = self.sd / "Android" / "data" / "com.r435" / "cache"
        cache.mkdir(parents=True)
        (cache / "scan.tmp").write_bytes(b"scan")
        log_root = self.data / "log"
        log_root.mkdir(parents=True)
        log_file = log_root / "old.tmp"
        log_file.write_bytes(b"log")
        self.age_file(log_file, 2)
        bindir, log = self.wrappers("find", "xargs")
        logcat = bindir / "logcat"
        logcat.write_text("#!/bin/sh\nexit 0\n")
        logcat.chmod(0o755)

        result = self.run_script(batch, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((cache / "scan.tmp").exists())
        self.assertFalse(log_file.exists())
        calls = log.read_text().splitlines()
        probes = [line for line in calls if line.startswith("xargs -P 1 true")]
        self.assertEqual(len(probes), 1, probes)

    def test_round345_cachetop_scan_streams_worker_output_into_top_awk_without_top_temp(self):
        # 第 345 轮：cachetop 勾选扫描的 du/base64 worker 输出直接管道给 TOP30 awk，
        # 不再写入 $T/top 再二次读取；xargs 任一 worker 失败时经 $T/tfail 标记仍 exit 1。
        import shlex
        import shutil
        data = self.data / "data"
        dirs = {}
        for i in range(1, 36):
            d = data / f"com.r345app{i}" / "cache"
            d.mkdir(parents=True)
            dirs[i] = d
        script = self.export("scanlist", "cachetop")
        self.assertNotIn("$T/top", script)
        self.assertNotIn("> \"$T/top\"", script)
        self.assertNotIn("$T/dirs", script)
        self.assertIn("{ adgod_sel_timeout 20 find /data/data", script)
        self.assertIn("{ xargs -0 -n 256 sh -c ", script)
        self.assertIn("sh \"$T\" || : > \"$T/tfail\"; } | awk -F'\\t' ", script)
        self.assertIn('|| exit 1; [ ! -e "$T/tfail" ] || exit 1; ', script)
        bindir, log = self.wrappers("du", "awk")
        du = bindir / "du"
        du.write_text(
            "#!/bin/sh\n"
            f"printf 'du %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "for a do case \"$a\" in -*) continue;; esac; "
            "case \"$a\" in */com.r345app*) idx=${a#*/com.r345app}; idx=${idx%%/*}; sz=$((2000 + idx*10));; *) sz=500;; esac; "
            "printf '%s\\t%s\\n' \"$sz\" \"$a\"; done\n")
        du.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ADGOD_SCAN_DONE", r.stdout)
        items = self.parse_scan_items(r.stdout)
        self.assertEqual(items, {str(dirs[i]) for i in range(6, 36)})
        sizes = [int(l.split("\t")[1]) for l in r.stdout.splitlines()
                 if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        self.assertEqual(sizes[0], 2350 * 1024)
        self.assertEqual(sizes[-1], 2060 * 1024)
        awks = [l for l in log.read_text().splitlines() if l.startswith("awk ")]
        self.assertEqual(len(awks), 1, awks)
        self.assertNotIn("$T/top", awks[0])
        # worker 失败（base64 -w 4 不可用）：xargs 失败标记让扫描以非 0 退出且不输出完成标记。
        failbin = self.root / "bin345fail"
        failbin.mkdir()
        b64 = failbin / "base64"
        mark = failbin / "probe.done"
        b64.write_text("#!/bin/sh\nif [ -e '" + str(mark) + "' ]; then exit 1; fi\n: > '" + str(mark) + "'\nexec '" + shlex.quote(shutil.which("base64")) + "' \"$@\"\n")
        b64.chmod(0o755)
        du2 = failbin / "du"
        du2.write_text("#!/bin/sh\nfor a do case \"$a\" in -*) continue;; esac; printf '2048\\t%s\\n' \"$a\"; done\n")
        du2.chmod(0o755)
        r2 = self.run_script(script, failbin)
        self.assertNotEqual(r2.returncode, 0, (r2.returncode, r2.stdout[-500:], r2.stderr[-500:]))
        self.assertNotIn("ADGOD_SCAN_DONE", r2.stdout)
        self.assertEqual(list(Path(self.restricted).glob(".adgod-selection.*")), [])

    def test_round346_brokenlink_report_merges_counters_into_single_state_file(self):
        # 第 346 轮：失效链接扫描把 total/shown 合并进单个 $T/state，少一个临时文件；
        # 跨 find -exec 批次仍累计计数并只显示前 50 条，畸形状态按 0 兜底。
        import shlex
        script = self.export("script", "brokenlink")
        self.assertNotIn("$T/n", script)
        self.assertNotIn("$T/shown", script)
        self.assertNotIn(': > "$T/state"', script)
        self.assertIn('T=/data/local/tmp/.adgod.$$; mkdir -p "$T" 2>/dev/null || T=/tmp/.adgod.$$; ', script)
        self.assertIn('read -r total shown < "$state"', script)
        unfolded = script.replace("'\\''", "'")
        self.assertIn('printf \'%s %s\\n\' "$total" "$shown" > "$state"', unfolded)
        self.assertIn('sh "$T/state" {} + 2>/dev/null;', script)
        self.assertIn('read -r n adgod_bl_shown < "$T/state"', script)
        links = self.sd / "links"
        links.mkdir()
        batch1, batch2 = [], []
        for i in range(60):
            p = links / f"broken{i}"
            p.symlink_to(self.sd / f"missing{i}")
            (batch1 if i < 30 else batch2).append(str(p))
        (links / "real.txt").write_text("ok")
        (links / "alive_ok").symlink_to(links / "real.txt")
        batch1.append(str(links / "alive_ok"))
        bindir = self.root / "bin346"
        bindir.mkdir()
        log = self.root / "calls346.log"
        # 假 find 将 -exec 命令分两批调用，模拟 {} + 跨批次执行并验证状态文件衔接。
        find = bindir / "find"
        find.write_text(
            "#!/bin/sh\n"
            f"printf 'find %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "script=''; state=''\n"
            "while [ $# -gt 0 ]; do [ \"$1\" = -c ] && { script=$2; state=$4; break; }; shift; done\n"
            f"sh -c \"$script\" sh \"$state\" {' '.join(shlex.quote(x) for x in batch1)}\n"
            f"sh -c \"$script\" sh \"$state\" {' '.join(shlex.quote(x) for x in batch2)}\n"
            "exit 0\n")
        find.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        shown = [l for l in r.stdout.splitlines() if l.startswith("失效链接: ")]
        self.assertEqual(len(shown), 50, len(shown))
        self.assertIn("共 60 个失效链接", r.stdout)
        self.assertIn("STAT=60|0", r.stdout)

    def test_round347_thumbclean_reuses_initial_clock_for_first_budget_check(self):
        # 第 347 轮：thumbclean 起始时间存入 adgod_deadline_now，首个 64 目录/末轮预算检查
        # 直接复用，不再 fork date；后续检查再取时。1 目录与 64 目录场景各少 1 次 date。
        script = self.export("script", "thumbclean")
        self.assertIn("adgod_deadline_now=$(date +%s); ADGOD_DEADLINE=${ADGOD_DEADLINE:-$((adgod_deadline_now+70))}", script)
        self.assertIn("adgod_img_now=${adgod_deadline_now:-$(date +%s)}; ", script)
        self.assertIn("if [ \"$adgod_img_first\" = 1 ]; then adgod_img_first=0; else adgod_img_now=$(date +%s); fi;", script)
        app = self.sd / "Android" / "data" / "com.t347a" / "image_manager_disk_cache"
        app.mkdir(parents=True)
        (app / "a").write_bytes(b"a" * 5)
        bindir, log = self.wrappers("date", "find")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=1|5", r.stdout)
        dates = [l for l in log.read_text().splitlines() if l.startswith("date +%s")]
        # 1 次起始 + 1 次 xargs worker 预算守卫；末轮预算检查复用 adgod_img_now（旧实现共 3 次）。
        self.assertEqual(len(dates), 2, dates)
        # 再补 63 个应用目录（无新增文件，rm_list 为空不启动 worker）：第 64 个触发循环检查复用起始，
        # 末轮取时一次，共 2 次 date（旧实现起始+循环+末轮共 3 次）。
        for i in range(63):
            d = self.sd / "Android" / "data" / f"com.t347b{i:02d}" / "cache"
            d.mkdir(parents=True)
        log.write_text("")
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        dates2 = [l for l in log.read_text().splitlines() if l.startswith("date +%s")]
        self.assertEqual(len(dates2), 2, dates2)

    def test_round348_storage_df_streams_via_command_substitution_without_temp_or_cat(self):
        # 第 348 轮：storageScan 的 df 输出经函数命令替换直接 shell printf，
        # 去掉 $T/df、$T/dferr 临时文件与 cat 外进程；合并/回退/失败口径不变。
        import shlex
        (self.sd / "One").mkdir()
        (self.sd / "One" / "f.bin").write_bytes(b"x" * 10)
        script = self.export("script", "storage")
        self.assertNotIn("$T/df", script)
        self.assertNotIn("$T/dferr", script)
        self.assertNotIn('cat "$T/df"', script)
        self.assertIn('adgod_storage_df() { adgod_df_out=$(timeout 5 df -h "$@" 2>/dev/null); adgod_rc=$?;', script)
        self.assertIn('if adgod_storage_df "$adgod_storage_root" /data; then :; else', script)
        bindir, log = self.wrappers("df", "cat")
        wrapper = bindir / "df"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'df %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "printf 'Filesystem Size Used Avail Use%% Mounted on\\n'\n"
            "printf 'fake %s\\n' \"$2\"\n"
            "printf 'fake %s\\n' \"$3\"\n")
        wrapper.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"fake {self.sd}", r.stdout)
        self.assertIn("fake /data", r.stdout)
        calls = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls if l.startswith("df ")]), 1, calls)
        self.assertEqual([l for l in calls if l.startswith("cat ")], [], calls)
        # 合并调用失败回退逐分区：成功项仍直接输出，cat 调用仍为 0。
        log.write_text("")
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'df %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "if [ \"$#\" -ge 3 ]; then exit 1; fi\n"
            "printf 'Filesystem Size Used Avail Use%% Mounted on\\n'\n"
            "printf 'fake %s\\n' \"$2\"\n")
        wrapper.chmod(0o755)
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertNotIn("分区容量读取失败", r2.stdout)
        calls2 = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls2 if l.startswith("df ")]), 3, calls2)
        self.assertEqual([l for l in calls2 if l.startswith("cat ")], [], calls2)

    def test_round349_empty_file_phase_reuses_initial_clock(self):
        # 第 349 轮：empty 文件阶段起始时钟存入 adgod_deadline_now，首轮/末轮预算检查复用
        # adgod_an，跑过批后刷新；有/无空文件场景分别少 1 次 date 外进程。
        script = self.export("script", "empty")
        self.assertIn("adgod_deadline_now=$(date +%s); ADGOD_DEADLINE=${ADGOD_DEADLINE:-$((adgod_deadline_now+70))}", script)
        common = self.sd / ".cache"
        common.mkdir(parents=True)
        e = common / "e349.tmp"
        e.write_bytes(b"")
        bindir, log = self.wrappers("date", "find")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(e.exists())
        self.assertIn("STAT=1|0", r.stdout)
        dates = [l for l in log.read_text().splitlines() if l.startswith("date +%s")]
        # 1 起始 + 1 xargs worker 预算守卫；文件阶段末轮复用起始（旧实现共 3 次）。
        self.assertEqual(len(dates), 2, dates)
        log.write_text("")
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        dates2 = [l for l in log.read_text().splitlines() if l.startswith("date +%s")]
        # 无空文件：1 起始 + 0 worker；文件阶段末轮复用起始（旧实现 2 次）。
        self.assertEqual(len(dates2), 1, dates2)

    def test_round350_storage_streams_decoded_sizes_into_top_awk_without_joined_temp(self):
        # 第 350 轮：storageScan 批量编码结果还原直接管道进 TOP30 awk，
        # 不再写 $T/sizes.joined 再 mv 覆盖 sizes；路径余数/异常路径/输出与失败口径不变。
        import shlex
        import shutil
        script = self.export("script", "storage")
        self.assertNotIn("$T/sizes.joined", script)
        self.assertNotIn('mv -f "$T/sizes.joined"', script)
        self.assertIn("adgod_storage_top() { LC_ALL=C awk -F'\\t' '", script)
        self.assertIn('} | adgod_storage_top > "$T/top" ||', script)
        self.assertIn('else adgod_storage_top < "$T/sizes" > "$T/top" ||', script)
        dirs = []
        for i, name in enumerate(("A350", "B 350", "C\n350", "D350")):
            d = self.sd / name
            d.mkdir()
            (d / "f.bin").write_bytes(b"x" * (100 + i * 50))
            dirs.append(d)
        bindir, log = self.wrappers("mv", "awk")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=0|0", r.stdout)
        ranked = [l for l in r.stdout.splitlines() if " MB " in l]
        self.assertEqual(len(ranked), 4, ranked)
        self.assertIn("C\\n350", "\n".join(ranked))
        self.assertIn("B 350", "\n".join(ranked))
        calls = log.read_text().splitlines()
        self.assertEqual([l for l in calls if l.startswith("mv ")], [], calls)
        self.assertEqual(len([l for l in calls if l.startswith("awk ")]), 2, calls)
        # base64 -w 4 输出行数远少于分组数时仍按原口径报错并清理临时目录。
        failbin = self.root / "bin350"
        failbin.mkdir()
        b64 = failbin / "base64"
        real = shlex.quote(shutil.which("base64"))
        b64.write_text("#!/bin/sh\ncase \"$*\" in *'-w 4'*) printf 'AAAA\\n'; exit 0;; esac\nexec " + real + " \"$@\"\n")
        b64.chmod(0o755)
        r2 = self.run_script(script, failbin)
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("路径编码失败：扫描未完成", r2.stdout)
        self.assertIn("STAT=0|0", r2.stdout)

    def test_round351_trashlist_fast_path_drops_tl_cnt_and_detects_incomplete_worker(self):
        # 第 351 轮：回收站列表快路径删除 .tl.cnt 计数文件与 shell 求和；
        # worker 被截断/未处理时，.tl.st 行数与 fast_n 严格比对失败并回退旧路径。
        import base64
        import shlex
        import shutil
        script = self.export("trashlist")
        self.assertNotIn(".tl.cnt", script)
        self.assertNotIn("adgod_fast_sum", script)
        self.assertIn(': > "$adgod_tl.d" && : > "$adgod_tl.brc" && exec 5>> "$adgod_tl.brc"', script)
        self.assertIn('adgod "$adgod_tl.d" 2>/dev/null', script)
        self.assertIn('if(bad||na!=ni||na<64) exit 1;', script)
        expected = self._trash_list_fixture(70)
        bindir, log = self.wrappers("xargs")
        real = shutil.which("xargs")
        wrapper = bindir / "xargs"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'xargs %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \" $* \" in *\" -c \"*) exit 0;; esac\n"
            f"exec {shlex.quote(real)} \"$@\"\n")
        wrapper.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        items = [l for l in r.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in items]
        self.assertEqual(decoded, expected)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])
        calls = log.read_text().splitlines()
        self.assertTrue(any("-c" in l for l in calls), calls)
        # 正常路径（worker 完整处理）同样输出全量且无 .tl.cnt 残留。
        log.write_text("")
        r2 = self.run_script(script)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        items2 = [l for l in r2.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(items2), 70, r2.stdout[-300:])
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round352_storage_du_uses_command_substitution_without_du_temp_files(self):
        # 第 352 轮：storageScan 每项 du -sb 输出经命令替换保存并按首空白取大小，
        # 去掉 $T/du、$T/duerr 临时文件；成功/失败/超时口径与 TOP30 输出不变。
        import shlex
        script = self.export("script", "storage")
        self.assertNotIn("$T/du", script)
        self.assertNotIn("$T/duerr", script)
        self.assertIn('adgod_du_out=$(timeout "$adgod_limit" du -sb "$d" 2>/dev/null)', script)
        self.assertIn("sz=${adgod_du_out%%[[:space:]]*}", script)
        ok = self.sd / "Ok352"
        ok.mkdir()
        (ok / "f.bin").write_bytes(b"x")
        bad = self.sd / "Bad352"
        bad.mkdir()
        bindir, log = self.wrappers("du")
        du = bindir / "du"
        du.write_text(
            "#!/bin/sh\n"
            f"printf 'du %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \"$*\" in *Bad352*) printf 'denied\\n' >&2; exit 1;; esac\n"
            "for a do case \"$a\" in -*) continue;; esac; printf '1048576 %s\\n' \"$a\"; done\n")
        du.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Ok352", r.stdout)
        self.assertIn("未完成 1 项", r.stdout)
        self.assertIn("不可读或测量失败", r.stdout)
        self.assertIn("Bad352", r.stdout)
        self.assertIn("STAT=0|0", r.stdout)
        calls = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls if l.startswith("du ")]), 2, calls)

    def test_round353_brokenlink_lazy_state_and_minimal_temp_init(self):
        # 第 353 轮：brokenlink 不再用 tmpInit 预建未使用的 L/R 文件，$T/state 也由
        # 首个 find -exec worker 懒创建；无失效链接时仅建目录、不产生状态文件。
        import shlex
        script = self.export("script", "brokenlink")
        self.assertNotIn(': > "$T/state"', script)
        self.assertNotIn(': > "$L"', script)
        self.assertNotIn(': > "$R"', script)
        self.assertIn('T=/data/local/tmp/.adgod.$$; mkdir -p "$T" 2>/dev/null || T=/tmp/.adgod.$$; ', script)
        (self.sd / "empty").mkdir()
        bindir = self.root / "bin353"
        bindir.mkdir()
        log = self.root / "find353.log"
        finder = bindir / "find"
        finder.write_text(
            "#!/bin/sh\n"
            f"printf 'find %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "for a do case \"$a\" in */state) d=${a%/state}; "
            f"[ -d \"$d\" ] || printf 'missing_tmp\\\\n' >> {shlex.quote(str(log))}; "
            f"[ -e \"$d/state\" ] && printf 'state_precreated\\\\n' >> {shlex.quote(str(log))}; "
            f"[ -e \"$d/lst\" ] && printf 'lst_precreated\\\\n' >> {shlex.quote(str(log))}; "
            f"[ -e \"$d/res\" ] && printf 'res_precreated\\\\n' >> {shlex.quote(str(log))};; esac; done\n"
            "exit 0\n")
        finder.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("共 0 个失效链接", r.stdout)
        self.assertIn("STAT=0|0", r.stdout)
        lines = log.read_text().splitlines()
        self.assertTrue(any(l.startswith("find ") for l in lines), lines)
        for bad in ("missing_tmp", "state_precreated", "lst_precreated", "res_precreated"):
            self.assertNotIn(bad, lines)
        # 有失效链接时 worker 首次写入 state，跨批计数仍正确。
        links = self.sd / "links"
        links.mkdir()
        for i in range(3):
            (links / f"b{i}").symlink_to(self.sd / f"missing{i}")
        r2 = self.run_script(script)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("共 3 个失效链接", r2.stdout)
        self.assertIn("STAT=3|0", r2.stdout)

    def test_round354_corpse_streams_package_list_without_packages_temp(self):
        # 第 354 轮：corpse 报告/勾选扫描把 pm list packages 输出用命令替换接管，
        # 管道喂给只读 stdin 的 adgod_pkg_index 并回填变量，不再写 $T/packages 临时文件。
        import shlex
        os_dir = self.sd / "Android" / "data"
        (os_dir / "com.keep.app").mkdir(parents=True)
        stale = os_dir / "com.stale.354"
        stale.mkdir()
        (self.sd / "Android" / "obb").mkdir(parents=True)
        (self.data / "data").mkdir(parents=True)
        report = self.export("script", "corpse")
        scan = self.export("scanlist", "corpse")
        for script in (report, scan):
            self.assertNotIn("$T/packages", script)
            self.assertNotIn('pm list packages --user 0 >', script)
            self.assertIn("adgod_pkg_out=$(printf '%s\\n' \"$adgod_praw\" | adgod_pkg_index)", script)
            self.assertIn("adgod_pkg_set() { case \"$adgod_pkg_out\" in", script)
            self.assertIn('printf \'%s\\n%s\\n\' "$adgod_pgn" "$adgod_pi"', script)
        bindir = self.root / "bin354"
        bindir.mkdir()
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'WARN noise\\r\\npackage:com.keep.app\\r\\npackage:com.other\\r\\n'\n")
        pm.chmod(0o755)
        r = self.run_script(report, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("疑似残留 1 处", r.stdout)
        self.assertIn("com.stale.354", r.stdout)
        s = self.run_script(scan, bindir)
        self.assertEqual(s.returncode, 0, s.stderr)
        self.assertIn("ADGOD_SCAN_DONE", s.stdout)
        self.assertEqual(self.parse_scan_items(s.stdout), {str(stale)})
        # pm 退出非 0（即使输出了 package 行）仍按旧口径判为查询失败。
        pm.write_text("#!/bin/sh\nprintf 'package:com.keep.app\\n'\nexit 1\n")
        pm.chmod(0o755)
        r2 = self.run_script(report, bindir)
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("包名查询失败或结果为空", r2.stdout)
        self.assertIn("STAT=0|0", r2.stdout)
        s2 = self.run_script(scan, bindir)
        self.assertNotEqual(s2.returncode, 0)
        self.assertNotIn("ADGOD_SCAN_DONE", s2.stdout)

    def test_round355_bigfiles_oldfile_stream_sizes_into_awk_without_sized_temp(self):
        # 第 355 轮：bigfiles/oldfile 报告直接管道把 find -printf 或回退 stat 批处理输出送入
        # 最终 awk，不再写 $T/sized/$T/psz；find 超时经 $T/fexp 标记仍输出预算提示。
        self.write_cfg("scan.md", "大文件阈值MB=1\n旧文件天数=1\n截图天数=1\n")
        big = self.sd / "big355.bin"
        big.write_bytes(b"x" * 1100000)
        shot = self.sd / "DCIM" / "Screenshots" / "s355.png"
        shot.parent.mkdir(parents=True)
        shot.write_bytes(b"s" * 15)
        self.age_file(shot, 10)
        for task in ("bigfiles", "oldfile"):
            script = self.export("script", task)
            self.assertNotIn("$T/sized", script)
            self.assertNotIn("$T/psz", script)
            self.assertIn("adgod_sz_awk() { awk -F'\\t' '", script)
            self.assertIn("} | adgod_sz_awk || exit 1;", script)
            self.assertIn("| adgod_sz_awk || exit 1; fi; ", script)
            self.assertIn('if [ -e "$T/fexp" ]', script)
        bindir, log = self.wrappers("find")
        b = self.export("script", "bigfiles")
        fast = self.run_script(b, bindir)
        self.assertEqual(fast.returncode, 0, fast.stderr)
        self.assertIn("STAT=1|1100000", fast.stdout)
        fb = self.run_script("ADGOD_PF=0; " + b, bindir)
        self.assertEqual(fb.returncode, 0, fb.stderr)
        self.assertEqual(fast.stdout, fb.stdout)
        o = self.export("script", "oldfile")
        of = self.run_script(o, bindir)
        self.assertEqual(of.returncode, 0, of.stderr)
        self.assertIn("STAT=1|15", of.stdout)
        # 假 timeout 返回 124：find 输出为空，仍输出预算提示与 STAT=0|0，无临时残留。
        failbin = self.root / "bin355"
        failbin.mkdir()
        timeout = failbin / "timeout"
        timeout.write_text("#!/bin/sh\nexit 124\n")
        timeout.chmod(0o755)
        rt = self.run_script(b, failbin)
        self.assertEqual(rt.returncode, 0, rt.stderr)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", rt.stdout)
        self.assertIn("STAT=0|0", rt.stdout)
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])

    def test_round356_brokenlink_selection_skips_size_probe_and_stat(self):
        # 第 356 轮：brokenlink 勾选扫描不需要大小字段：直接用 -print0 裸路径 find，
        # 去掉 adgod_pf 探测 find 与裸路径 stat；有效链接仍被过滤，只输出失效链接。
        script = self.export("scanlist", "brokenlink")
        self.assertNotIn("find / -maxdepth 0 -printf", script)
        self.assertNotIn("adgod_pf() {", script)
        self.assertIn("ADGOD_REC_NOSZ=1; export ADGOD_REC_NOSZ; ", script)
        self.assertIn('if [ "${ADGOD_REC_NOSZ:-}" = 1 ]; then sz=0; else sz=$(stat -c %s', script)
        self.assertIn('if [ "${ADGOD_REC_NOSZ:-}" = 1 ]; then adgod_rec_bok=0; fi;', script)
        links = self.sd / "links"
        links.mkdir()
        broken = []
        for i in range(3):
            p = links / f"broken{i}"
            p.symlink_to(self.sd / f"missing{i}")
            broken.append(str(p))
        real = links / "real.txt"
        real.write_text("ok")
        (links / "good").symlink_to(real)
        bindir, log = self.wrappers("find", "stat")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ADGOD_SCAN_DONE", r.stdout)
        self.assertEqual(self.parse_scan_items(r.stdout), set(broken))
        calls = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls if l.startswith("find ")]), 1, calls)
        self.assertEqual(len([l for l in calls if l.startswith("stat ")]), 0, calls)

    def test_round357_storage_drops_wc_linecount_and_detects_extra_base64_lines(self):
        # 第 357 轮：storage 批量编码不再用 wc -l 预读 enc.raw；组数不足/多出均由
        # shell 内建 read 检测并走原“路径编码失败”报错，正常路径无 wc 外进程。
        import shlex
        import shutil
        script = self.export("script", "storage")
        self.assertNotIn("wc -l", script)
        self.assertIn('if base64 -w 4 < "$T/enc.in" > "$T/enc.raw" 2>/dev/null; then adgod_jok=1; fi', script)
        self.assertIn('if [ ! -e "$T/tfail" ] && IFS= read -r adgod_rextra <&5; then : > "$T/tfail"; fi;', script)
        (self.sd / "A357").mkdir()
        (self.sd / "A357" / "f.bin").write_bytes(b"x" * 10)
        bindir, log = self.wrappers("base64", "wc")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("A357", r.stdout)
        self.assertIn("STAT=0|0", r.stdout)
        calls = log.read_text().splitlines()
        self.assertEqual([l for l in calls if l.startswith("wc ")], [], calls)
        # 假 base64 追加一行多余编码组：必须判失败且不输出排名。
        failbin = self.root / "bin357"
        failbin.mkdir()
        b64 = failbin / "base64"
        real = shlex.quote(shutil.which("base64"))
        b64.write_text("#!/bin/sh\ncase \"$*\" in *'-w 4'*) " + real + " \"$@\"; printf 'AAAA\\n';; *) exec " + real + " \"$@\";; esac\n")
        b64.chmod(0o755)
        r2 = self.run_script(script, failbin)
        self.assertNotEqual(r2.returncode, 0)
        self.assertIn("路径编码失败：扫描未完成", r2.stdout)
        self.assertIn("STAT=0|0", r2.stdout)
        self.assertNotIn(" MB ", r2.stdout)

    def test_round358_dupscan_groups_candidates_into_shards_without_cand_copy(self):
        # 第 358 轮：候选分组 awk 不再另写整份 $T/cand，只写 4 个 cand.0..3 分片；
        # 空候选判断改查四分片全空，诊断/勾选结果保持一致。
        report = self.export("script", "dupscan")
        scan = self.export("scanlist", "dupscan")
        for script in (report, scan):
            self.assertNotIn('print; cn++;', script)
            self.assertIn('if [ ! -s "$T/cand.0" ] && [ ! -s "$T/cand.1" ] && [ ! -s "$T/cand.2" ] && [ ! -s "$T/cand.3" ]; then for k in 0 1 2 3; do : > "$T/hashed.$k"', script)
            self.assertNotIn('> "$T/cand"', script)
            self.assertIn('END{for(i=1;i<=n;i++){split(lines[i],a,"\\t"); if(cnt[a[1]]>1){cn++; print lines[i] > (d "/cand." (cn%4))}}}', script)
        (self.sd / "dup1.bin").write_bytes(b"Z" * 1200000)
        (self.sd / "dup2.bin").write_bytes(b"Z" * 1200000)
        (self.sd / "uniq.bin").write_bytes(b"U" * 1200000)
        r = self.run_script(scan)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ADGOD_SCAN_DONE", r.stdout)
        items = self.parse_scan_items(r.stdout)
        self.assertEqual(len(items), 1, items)
        self.assertIn("dup1.bin", items.pop())

    def test_round359_emptydir_and_trash1_accumulate_worker_counts_without_cnt_file(self):
        # 第 359 轮：emptydir / trash1 的空目录爬升 worker 每批只输出计数，
        # 父脚本用命令替换直接累加，不再创建/重定向/读取 $T/cnt.$$ 计数文件。
        for task, var in (("emptydir", "adgod_rout"), ("trash1", "adgod_tout")):
            script = self.export("script", task)
            self.assertIn(var + '=$(ADGOD_RM_TMP="$T" xargs -0 -n 256 sh -c ', script)
            self.assertIn('for adgod_' + ("rx" if task == "emptydir" else "tx") + ' in $' + var +
                          '; do case "$adgod_' + ("rx" if task == "emptydir" else "tx") +
                          '" in \'\'|*[!0-9]*) continue;; esac; ', script)
            self.assertNotIn('sh < "$L2" >> "$T/cnt.$$"', script)
            self.assertNotIn(': > "$T/cnt.$$"; adgod_', script)
        (self.sd / "a" / "b" / "c").mkdir(parents=True)
        (self.sd / "w0" / "leaf").mkdir(parents=True)
        (self.sd / "w1" / "leaf").mkdir(parents=True)
        (self.sd / "DCIM" / "Camera").mkdir(parents=True)
        r = self.run_script(self.export("script", "emptydir"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=4|0", r.stdout)
        self.assertTrue((self.sd / "DCIM" / "Camera").exists())
        self.assertTrue((self.sd / "a").exists())
        self.assertTrue((self.sd / "w0").exists())
        self.write_cfg("blacklist.md", "/storage/emulated/0/custom\n")
        root = self.sd / "custom"
        for i in range(2):
            (root / f"w{i}" / "leaf").mkdir(parents=True)
        (root / "sub" / "leaf").mkdir(parents=True)
        r2 = self.run_script(self.export("script", "trash1"))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("STAT=6|0", r2.stdout)
        self.assertTrue(root.exists())
        self.assertFalse((root / "w0").exists())
        self.assertFalse((root / "sub").exists())

    def test_round360_corpse_report_counts_found_dirs_while_writing(self):
        # 第 360 轮：corpse 报告写 $T/found 时同步自增 adgod_nf，不再事后用
        # adgod_line_count 把整个 found 清单再读一遍；后续 stat/du 行数仍按外部输出校验。
        script = self.export("script", "corpse")
        self.assertIn('adgod_nf=0; : > "$T/found"', script)
        self.assertIn('printf \'%s\\n\' "$d" >&6 || exit 1; adgod_nf=$((adgod_nf+1)); done; done; exec 6>&-;', script)
        self.assertNotIn('adgod_line_count "$T/found"', script)
        bindir, log = self._corpse_fixture()
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("疑似残留 3 处", result.stdout)
        self.assertEqual(result.stdout.count("最后修改"), 3, result.stdout)
        self.assertNotIn("最后修改 未知", result.stdout)

    def test_round361_empty_dir_phase_reuses_existing_clock_without_date(self):
        # 第 361 轮：empty 空目录阶段的 Android/data 批次复用 adgod_an，末批预算检查不再 fork date。
        script = self.export("script", "empty")
        self.assertGreaterEqual(script.count('if [ "$adgod_an" -ge "$ADGOD_DEADLINE" ]'), 2)
        self.assertNotIn('if [ "$(date +%s)" -ge "$ADGOD_DEADLINE" ]', script)
        common = self.sd / ".cache" / "common_empty"
        common.mkdir(parents=True)
        cache_empty = self.sd / "Android" / "data" / "com.r361" / "cache" / "sub_empty"
        cache_empty.mkdir(parents=True)
        bindir, log = self.wrappers("date")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=2|0", r.stdout)
        self.assertFalse(common.exists())
        self.assertFalse(cache_empty.exists())
        dates = [l for l in log.read_text().splitlines() if l.startswith("date +%s")]
        # 1 起始 + 1 rmdir worker 预算检查；空目录阶段末批检查复用时钟（旧实现多 1 次 date）。
        self.assertEqual(len(dates), 2, dates)

    def test_round362_dbvacuum_removes_unused_tmp_and_estimate_deadline(self):
        # 第 362 轮：dbVacuum 不读写 $T，去掉 tmpInit 与收尾 rm -rf；预估版不再初始化未使用的 deadline。
        est = self.export("estimate", "dbvacuum")
        self.assertNotIn("T=/data/local/tmp/.adgod.$$", est)
        self.assertNotIn("mkdir -p", est)
        self.assertNotIn("date +%s", est)
        self.assertNotIn("rm -rf", est)
        self.assertIn("可优化数据库 $c 个（预估）", est)
        script = self.export("script", "dbvacuum")
        self.assertIn('T=/data/local/tmp/.adgod.$$; mkdir -p "$T" 2>/dev/null || T=/tmp/.adgod.$$; ', script)
        self.assertNotIn('L="$T/lst"', script)
        self.assertNotIn(': > "$L"', script)
        self.assertIn('rm -rf "$T"', script)
        self.assertIn("ADGOD_DEADLINE", script)
        dbdir = self.data / "data" / "com.example.app" / "databases"
        dbdir.mkdir(parents=True)
        (dbdir / "test.db").write_bytes(b"db")
        bindir, log = self.wrappers("date", "mkdir", "rm")
        r = self.run_script(est, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=1|0", r.stdout)
        calls = log.read_text().splitlines() if log.exists() else []
        for tool in ("date ", "mkdir ", "rm "):
            self.assertEqual([l for l in calls if l.startswith(tool)], [], calls)

    def test_round363_dex2_estimate_streams_package_count_without_temp_or_clock(self):
        # 第 363 轮：dex2 预估版删掉 tmpInit/pkgs 临时文件/deadline/rm，pm 输出直接管道给计数子壳。
        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=com.test.*\n强制重新编译=1\n加速编译=0\n")
        est = self.export("estimate", "dex2")
        self.assertNotIn("T=/data/local/tmp/.adgod.$$", est)
        self.assertNotIn('$T/pkgs', est)
        self.assertNotIn("date +%s", est)
        self.assertNotIn("mkdir -p", est)
        self.assertNotIn("rm -rf", est)
        self.assertIn('adgod_timeout 10 pm list packages -3 2>/dev/null | adgod_pkg_lines | { c=0; '
                      'while IFS= read -r p; do ', est)
        bindir, log = self.wrappers("date", "mkdir", "rm")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.test.app\\r\\npackage:com.other\\n'\n")
        pm.chmod(0o755)
        cmd = bindir / "cmd"
        cmd.write_text("#!/bin/sh\nexit 0\n")
        cmd.chmod(0o755)
        r = self.run_script(est, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("预估可编译应用 1 个", r.stdout)
        self.assertIn("STAT=1|0", r.stdout)
        calls = log.read_text().splitlines() if log.exists() else []
        for tool in ("date ", "mkdir ", "rm "):
            self.assertEqual([l for l in calls if l.startswith(tool)], [], calls)

    def test_round364_sjk_estimate_counts_nul_pipeline_without_tmp_or_deadline(self):
        # 第 364 轮：sjk 预估版不建 $T/db 临时文件、不初始化 deadline，find -print0 直接管道 NUL 计数。
        est = self.export("estimate", "sjk")
        self.assertNotIn("T=/data/local/tmp/.adgod.$$", est)
        self.assertNotIn('$T/db', est)
        self.assertNotIn("date +%s", est)
        self.assertNotIn("rm -rf", est)
        self.assertNotIn("adgod_countv", est)
        self.assertIn("adgod_timeout 30 find $adgod_bases -maxdepth 4 -type f \\( -name '*.db' -o -name '*.sqlite' \\) -print0 2>/dev/null | tr -cd '\\000' | wc -c", est)
        self.assertIn('total=${total##* }; case "$total" in \'\'|*[!0-9]*) total=0;; esac;', est)
        base = self.user0
        for name in ("com.a.app", "com.b.app"):
            d = base / name / "databases"
            d.mkdir(parents=True)
            (d / "main.db").write_bytes(b"db")
        bindir, log = self.wrappers("date", "mkdir", "rm")
        sqlite = bindir / "sqlite3"
        sqlite.write_text("#!/bin/sh\nexit 0\n")
        sqlite.chmod(0o755)
        r = self.run_script(est, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("预估可优化数据库 2 个", r.stdout)
        self.assertIn("STAT=2|0", r.stdout)
        calls = log.read_text().splitlines() if log.exists() else []
        for tool in ("date ", "mkdir ", "rm "):
            self.assertEqual([l for l in calls if l.startswith(tool)], [], calls)

    def test_round365_guilei_mover_estimate_streams_find_count_without_tmp_or_clock(self):
        # 第 365 轮：guilei/mover 预估版去掉 tmpInit/deadline/rm 与 adgod_mv_list，
        # 目录规则用 find -print0 管道 NUL 计数；date/mkdir/rm 包装调用为 0。
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/g_src|/storage/emulated/0/Download/g_dst\n")
        self.write_cfg("mounter_mover.md",
                       "/storage/emulated/0/Download/j_src|/storage/emulated/0/Download/j_dst\n")
        for task in ("guilei", "mover"):
            est = self.export("estimate", task)
            self.assertNotIn("T=/data/local/tmp/.adgod.$$", est)
            self.assertNotIn('$T/stop', est)
            self.assertNotIn("date +%s", est)
            self.assertNotIn("mkdir -p", est)
            self.assertNotIn("rm -rf", est)
            self.assertNotIn("adgod_mv_list", est)
            self.assertNotIn("adgod_countv", est)
            self.assertIn('adgod_fcnt() { adgod_fc=$(adgod_timeout 15 find "$@" -maxdepth 1 -type f -print0 2>/dev/null | tr -cd \'\\000\' | wc -c); adgod_fc=${adgod_fc##* }; case "$adgod_fc" in \'\'|*[!0-9]*) adgod_fc=0;; esac; }; ', est)
            self.assertIn("then adgod_fcnt '", est)
        src = self.sd / "Download" / "g_src"
        src.mkdir(parents=True)
        for i in range(3):
            (src / f"g{i}.txt").write_text(f"g{i}")
        bindir, log = self.wrappers("date", "mkdir", "rm")
        r = self.run_script(self.export("estimate", "guilei"), bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=3|0", r.stdout)
        self.assertEqual(len(list(src.iterdir())), 3)
        self.assertFalse((self.sd / "Download" / "g_dst").exists())
        calls = log.read_text().splitlines() if log.exists() else []
        for tool in ("date ", "mkdir ", "rm "):
            self.assertEqual([l for l in calls if l.startswith(tool)], [], calls)

    def test_round366_emptydir_skips_unused_l_r_temp_files(self):
        # 第 366 轮：emptyDir 只用 L2 与 $T/stop、$T/e.next，不再预建未使用的 $L/$R 空文件。
        for mode in ("script", "estimate"):
            script = self.export(mode, "emptydir")
            self.assertIn('T=/data/local/tmp/.adgod.$$; mkdir -p "$T" 2>/dev/null || T=/tmp/.adgod.$$; L2="$T/lst2"; ', script)
            self.assertNotIn('L="$T/lst"', script)
            self.assertNotIn('R="$T/res"', script)
            self.assertNotIn(': > "$L"', script)
            self.assertNotIn(': > "$R"', script)
        deep = self.sd / "a" / "b" / "c"
        deep.mkdir(parents=True)
        (self.sd / "DCIM" / "Camera").mkdir(parents=True)
        r = self.run_script(self.export("script", "emptydir"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=2|0", r.stdout)
        self.assertTrue((self.sd / "a").exists())
        self.assertFalse((self.sd / "a" / "b").exists())
        self.assertTrue((self.sd / "DCIM" / "Camera").exists())
        r2 = self.run_script(self.export("estimate", "emptydir"))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("STAT=0|0", r2.stdout)

    def test_round367_reports_skip_unused_l_r_temp_files_via_tmpdir_helper(self):
        # 第 367 轮：dupscan/bigfiles/oldfile 只用 $T 下的中间文件或直通流，不读写 L/R；
        # 统一走最小 tmpDirInit，不再为三个报告任务各预建两个未使用空文件。
        for task in ("dupscan", "bigfiles", "oldfile"):
            script = self.export("script", task)
            self.assertIn('T=/data/local/tmp/.adgod.$$; mkdir -p "$T" 2>/dev/null || T=/tmp/.adgod.$$; ', script)
            self.assertNotIn('L="$T/lst"', script)
            self.assertNotIn('R="$T/res"', script)
            self.assertNotIn(': > "$L"', script)
            self.assertNotIn(': > "$R"', script)
        big = self.sd / "big367.bin"
        big.write_bytes(b"B" * (2 * 1024 * 1024))
        self.write_cfg("scan.md",
                       "重复最小MB=1\n大文件阈值MB=1\n旧文件天数=90\n截图天数=180\n")
        r = self.run_script(self.export("script", "bigfiles"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("big367.bin", r.stdout)
        self.assertIn("STAT=1|2097152", r.stdout)

    def test_round368_thumbclean_skips_static_find_when_roots_absent(self):
        # 第 368 轮：三个静态缩略图目录都不存在时，跳过该 find（find 2→1）；
        # 存在静态目录时仍一次 find 合并扫描，缓存清理与计数不变。
        script = self.export("script", "thumbclean")
        self.assertIn('adgod_th=0; for adgod_tr in ', script)
        self.assertIn('if [ "$adgod_th" = 1 ]; then adgod_timeout 10 find ', script)
        cache = self.sd / "Android" / "data" / "com.r368" / "image_manager_disk_cache"
        cache.mkdir(parents=True)
        f = cache / "c1"
        f.write_bytes(b"x" * 7)
        bindir, log = self.wrappers("find")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=1|7", r.stdout)
        self.assertFalse(f.exists())
        finds = self.find_calls(log)
        self.assertEqual(len(finds), 1, finds)
        self.assertIn(str(cache), finds[0])
        # 静态目录存在时恢复两次 find（静态根 + 缓存根）。
        (self.sd / ".thumbnails").mkdir()
        (self.sd / ".thumbnails" / "s1").write_bytes(b"s" * 3)
        log.write_text("")
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(len(self.find_calls(log)), 2, self.find_calls(log))


    def test_round369_emptydir_prunes_protected_subtrees_instead_of_postfilter(self):
        # 第 369 轮：emptydir 的 find 从 -depth + 事后 ! -path 改为 -prune，直接跳过
        # Android/.adgod-trash/相册等排除子树，不再深入遍历后再过滤；深度约束改为等价的
        # -path 'SD/*/*'（仅深度 >=2），输出集合与计数不变。
        script = self.export("script", "emptydir")
        est = self.export("estimate", "emptydir")
        for s in (script, est):
            self.assertIn("\\( -path '*/.adgod-trash*' -o -path ", s)
            self.assertIn(" -prune -o -path ", s)
            self.assertIn(" -type d -empty -print0", s)
            self.assertNotIn(" -depth -mindepth 2", s)
            self.assertNotIn("! -path '*/.adgod-trash*'", s)
        # 受保护子树内的深层空目录不进入候选，普通嵌套空目录仍完整清理。
        deep = self.sd / "Android" / "data" / "com.x" / "files" / "emptydeep"
        deep.mkdir(parents=True)
        dcim = self.sd / "DCIM" / "Camera" / "emptyshot"
        dcim.mkdir(parents=True)
        trash = self.sd / ".adgod-trash" / "old" / "emptysub"
        trash.mkdir(parents=True)
        (self.sd / "TopEmpty").mkdir()
        work = self.sd / "Download" / "p" / "q"
        work.mkdir(parents=True)
        bindir, log = self.wrappers("find")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=2|0", r.stdout)
        self.assertFalse((self.sd / "Download" / "p").exists())
        for p in (deep, dcim, trash, self.sd / "TopEmpty"):
            self.assertTrue(p.exists(), str(p))
        finds = self.find_calls(log)
        self.assertEqual(len(finds), 1, finds)
        self.assertIn("-prune", finds[0])
        self.assertNotIn("-depth", finds[0])
        r2 = self.run_script(est)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("STAT=0|0", r2.stdout)


    def test_round370_whole_tree_scans_prune_trash_subtree(self):
        # 第 370 轮：整盘 find（dupscan/bigfiles/brokenlink/勾选扫描）直接用 -prune 跳过
        # .adgod-trash，回收站里的大文件/重复文件/失效链接不再被遍历或产出。
        self.write_cfg("scan.md", "重复最小MB=1\n大文件阈值MB=1\n旧文件天数=1\n截图天数=1\n")
        for mode, task in (("script", "dupscan"), ("script", "bigfiles"),
                           ("scanlist", "dupscan"), ("scanlist", "brokenlink"),
                           ("scanlist", "oldfile")):
            s = self.export(mode, task)
            self.assertIn("\\( -path '*/.adgod-trash' -type d -prune \\) -o ", s, (mode, task))
            self.assertNotIn("! -path '*/.adgod-trash'", s, (mode, task))
        trash = self.sd / ".adgod-trash"
        trash.mkdir()
        payload = b"t" * 1200000
        (trash / "t1.bin").write_bytes(payload)
        (trash / "t2.bin").write_bytes(payload)
        (trash / "dead").symlink_to(trash / "missing")
        outside = self.sd / "big370.bin"
        outside.write_bytes(b"o" * 1200000)
        live = self.sd / "dead370"
        live.symlink_to(self.sd / "missing370")
        bindir, log = self.wrappers("find")
        r = self.run_script(self.export("script", "dupscan"), bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=0|0", r.stdout)
        self.assertNotIn(".adgod-trash/t", r.stdout)
        b = self.run_script(self.export("script", "bigfiles"), bindir)
        self.assertEqual(b.returncode, 0, b.stderr)
        self.assertIn("STAT=1|1200000", b.stdout)
        self.assertIn(str(outside), b.stdout)
        self.assertNotIn(".adgod-trash/t", b.stdout)
        br = self.run_script(self.export("scanlist", "brokenlink"), bindir)
        self.assertEqual(br.returncode, 0, br.stderr)
        items = self.parse_scan_items(br.stdout)
        self.assertIn(str(live), items)
        self.assertFalse(any(".adgod-trash" in x for x in items), items)
        finds = self.find_calls(log)
        self.assertTrue(any("-prune" in l for l in finds), finds)
        self.assertFalse(any("! -path '*/.adgod-trash'" in l for l in finds), finds)


    def test_round371_brokenlink_report_prunes_trash_subtree(self):
        # 第 371 轮：brokenlink 报告 find 也直接用 -prune 跳过 .adgod-trash 子树，
        # 回收站里的失效链接不再被遍历/计数；普通失效链接仍完整统计。
        script = self.export("script", "brokenlink")
        self.assertIn("\\( -path '*/.adgod-trash' -type d -prune \\) -o -type l -exec sh -c ", script)
        self.assertNotIn("! -path '*/.adgod-trash", script)
        trash = self.sd / ".adgod-trash" / "old"
        trash.mkdir(parents=True)
        dead_trash = trash / "dead"
        dead_trash.symlink_to(self.sd / "missing-trash")
        live = self.sd / "dead371"
        live.symlink_to(self.sd / "missing371")
        bindir, log = self.wrappers("find")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=1|0", r.stdout)
        self.assertIn("共 1 个失效链接", r.stdout)
        self.assertNotIn("dead-trash", r.stdout)
        finds = self.find_calls(log)
        self.assertEqual(len(finds), 1, finds)
        self.assertIn("-prune", finds[0])
        self.assertIn("-o -type l -exec sh -c ", finds[0])


    def test_round372_logcat_system_merge_tmp_log_find_into_main_find(self):
        # 第 372 轮：logcat/system 把 /data/local/tmp 日志 find 合并进主崩溃/缓存 find，
        # find 2→1；用路径谓词保持 maxdepth 2、后缀与 .adgod 过滤语义。
        for task in ("logcat", "system"):
            script = self.export("script", task)
            self.assertIn("'/data/log' '/data/local/tmp' -mindepth 1 -type f", script)
            self.assertIn("\\( -path '/data/local/tmp/*' ! -path '/data/local/tmp/*/*/*'", script)
            self.assertNotIn("[ -d /data/local/tmp ] && adgod_timeout 15 find", script)
        tmp = self.restricted
        tomb = self.data / "tombstones"
        (tmp / "sub" / "deep").mkdir(parents=True, exist_ok=True)
        tomb.mkdir(parents=True, exist_ok=True)
        bindir, log = self.wrappers("find")
        for task in ("logcat", "system"):
            (tmp / "one.log").write_bytes(b"a")
            (tmp / "sub" / "two.tmp").write_bytes(b"bb")
            (tmp / "sub" / "logcat123").write_bytes(b"ccc")
            (tmp / "keep.txt").write_bytes(b"k")
            (tmp / ".adgod.tmp").write_bytes(b"x")
            (tmp / "sub" / "deep" / "three.log").write_bytes(b"dddd")
            (tomb / "tomb.bin").write_bytes(b"t")
            log.write_text("")
            r = self.run_script(self.export("script", task), bindir)
            self.assertEqual(r.returncode, 0, r.stderr)
            # 4 个有效项（1+2+3+1 字节）：one.log + two.tmp + logcat123 + tomb.bin；
            # 深层/非后缀/.adgod 不计。
            self.assertIn("STAT=4|7", r.stdout)
            finds = self.find_calls(log)
            self.assertEqual(len(finds), 1, finds)
            self.assertIn("-mindepth 1 -type f", finds[0])
            self.assertIn("! -path " + str(tmp) + "/*/*/*", finds[0])


    def test_round373_im_wx_qq_filters_missing_cache_dirs_and_skips_empty_find(self):
        # 第 373 轮：wx/qq 构建的候选缓存路径先用 shell 内建 [ -d ] 过滤，
        # 没有不存在路径传给 find；全部缺失时不启动 find。
        for task in ("wx", "qq"):
            script = self.export("script", task)
            self.assertIn("adgod_existing=''; for adgod_d in $adgod_dirs; do [ -d \"$adgod_d\" ] || continue; adgod_existing=\"$adgod_existing $adgod_d\"; done; adgod_dirs=$adgod_existing; ", script)
            self.assertIn('{ [ -n "$adgod_dirs" ] && adgod_timeout 20 find $adgod_dirs -mindepth 1 -type f -print0 2>/dev/null; ', script)
            self.assertIn('} | adgod_rm_list - "$R"; ', script)
            self.assertNotIn('>> "$L"', script)
        bindir, log = self.wrappers("find")
        for task in ("wx", "qq"):
            r = self.run_script(self.export("script", task), bindir)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("STAT=0|0", r.stdout)
        self.assertFalse(log.exists() and self.find_calls(log))
        cache = self.sd / "Android" / "data" / "com.tencent.mm" / "cache"
        cache.mkdir(parents=True)
        (cache / "w1").write_bytes(b"abc")
        log.write_text("")
        r = self.run_script(self.export("script", "wx"), bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=1|3", r.stdout)
        finds = self.find_calls(log)
        self.assertEqual(len(finds), 1, finds)
        self.assertIn(str(cache), finds[0])
        self.assertNotIn(str(self.sd / "Android" / "data" / "com.tencent.mm" / "files" / "cache"), finds[0])


    def test_round374_app_cache_filters_missing_dirs_and_skips_empty_find(self):
        # 第 374 轮：app 缓存清理先把每 base 的候选 cache/code_cache 过滤为真实存在的目录，
        # 缺失包不再进入 find 参数；该 base 一个都不存在时不启动 find。
        script = self.export("script", "app")
        self.assertIn("adgod_existing=''; for adgod_d in $adgod_dirs; do [ -d \"$adgod_d\" ] || continue; adgod_existing=\"$adgod_existing $adgod_d\"; done; adgod_dirs=$adgod_existing; ", script)
        self.assertIn('{ for base in $bases; do [ -e "$T/stop" ] && break; [ -d "$base" ] || continue; ', script)
        self.assertIn('[ -n "$adgod_dirs" ] && adgod_timeout 45 find $adgod_dirs -mindepth 1 -type f -print0 2>/dev/null; ', script)
        self.assertIn('done; } | adgod_rm_list - "$R"; ', script)
        self.assertNotIn('>> "$L"', script)
        self.assertNotIn(': > "$L"', script)
        bindir, log = self.wrappers("find")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.a.app\\r\\npackage:com.b.app\\r\\n'\n")
        pm.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=0|0", r.stdout)
        self.assertFalse(log.exists() and self.find_calls(log))
        cache = self.user0 / "com.a.app" / "cache"
        cache.mkdir(parents=True)
        (cache / "f1").write_bytes(b"abcde")
        log.write_text("")
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("STAT=1|5", r2.stdout)
        finds = self.find_calls(log)
        self.assertEqual(len(finds), 1, finds)
        self.assertIn(str(cache), finds[0])
        self.assertNotIn(str(self.user0 / "com.b.app" / "cache"), finds[0])
        self.assertNotIn(str(self.user0 / "com.a.app" / "code_cache"), finds[0])
        self.assertNotIn(str(self.user_de), finds[0])


    def test_round375_dex2_and_guilei_mover_skip_unused_l_r_temp_files(self):
        # 第 375 轮：dex2 只用 $T/pkgs、guilei/mover 只用 $L2，不读写 L/R；
        # 三者执行版改为最小 tmpDirInit，不再预建两个未使用空文件。
        for task in ("dex2", "guilei", "mover"):
            script = self.export("script", task)
            self.assertNotIn('L="$T/lst"', script, task)
            self.assertNotIn('R="$T/res"', script, task)
            self.assertNotIn(': > "$L"', script, task)
            self.assertNotIn(': > "$R"', script, task)
            self.assertIn('T=/data/local/tmp/.adgod.$$; mkdir -p "$T" 2>/dev/null || T=/tmp/.adgod.$$; ', script, task)
        self.assertIn('T=/data/local/tmp/.adgod.$$; mkdir -p "$T" 2>/dev/null || T=/tmp/.adgod.$$; L2="$T/lst2"; ', self.export("script", "guilei"))
        self.assertNotIn('L2=', self.export("script", "dex2"))
        src = self.sd / "Download" / "src375"
        dst = self.sd / "Download" / "dst375"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        (src / "a.txt").write_text("a")
        (src / "b.txt").write_text("b")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src375|/storage/emulated/0/Download/dst375\n")
        r = self.run_script(self.export("script", "guilei"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=2|0", r.stdout)
        self.assertEqual(sorted(p.name for p in dst.iterdir()), ["a.txt", "b.txt"])


    def test_round376_empty_trash_index_short_circuits_list_restore_empty(self):
        # 第 376 轮：索引为空（已存在空文件或刚由 lock_index 迁移/创建）时，
        # trashlist/trashrestore/trashempty 直接解锁输出 0 项，不建临时文件、不跑 awk/xargs/du。
        bindir, log = self.wrappers("awk", "xargs", "du", "mktemp")
        scripts = {name: self.export(name) for name in ("trashlist", "trashrestore", "trashempty")}
        for name, script in scripts.items():
            self.assertIn("if [ ! -s \"$ADGOD_INDEX_FILE\" ]; then adgod_unlock_index;", script, name)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        index.write_text("")
        for name, script in scripts.items():
            if log.exists():
                log.write_text("")
            r = self.run_script(script, bindir)
            self.assertEqual(r.returncode, 0, (name, r.stderr))
            self.assertIn("STAT=0|0", r.stdout, name)
            calls = log.read_text().splitlines() if log.exists() else []
            self.assertFalse([l for l in calls if l.split()[0] in ("awk", "xargs", "du", "mktemp")], (name, calls))
            self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])
        # 索引文件缺失时 lock_index 迁移/建空索引后同样短接；不跑 awk/xargs/du。
        index.unlink()
        if log.exists():
            log.write_text("")
        r = self.run_script(scripts["trashlist"], bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=0|0", r.stdout)
        self.assertTrue(index.exists())
        self.assertEqual(index.stat().st_size, 0)
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse([l for l in calls if l.split()[0] in ("awk", "xargs", "du")], calls)


    def test_round377_emptydir_prunes_syncthing_stfolder_and_trash_storage(self):
        # 第 377 轮：emptyDir find 额外 prune .stfolder 与 .trash-storage 子树（worker/预估本就跳过），
        # 不深入遍历 Syncthing 标记/回收站目录，清理计数与保护行为不变。
        for mode in ("script", "estimate"):
            s = self.export(mode, "emptydir")
            self.assertIn("-o -path '*/.stfolder' -o -path '*/.trash-storage' \\) -prune ", s)
        st = self.sd / "Documents" / ".stfolder" / "deep" / "empty"
        st.mkdir(parents=True)
        tr = self.sd / "Download" / ".trash-storage" / "deep" / "empty"
        tr.mkdir(parents=True)
        work = self.sd / "Download" / "norm377" / "sub"
        work.mkdir(parents=True)
        bindir, log = self.wrappers("find")
        r = self.run_script(self.export("script", "emptydir"), bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=2|0", r.stdout)
        self.assertFalse((self.sd / "Download" / "norm377").exists())
        self.assertTrue(st.exists())
        self.assertTrue(tr.exists())
        finds = self.find_calls(log)
        self.assertEqual(len(finds), 1, finds)
        self.assertIn("*/.stfolder", finds[0])
        self.assertIn("*/.trash-storage", finds[0])
        r2 = self.run_script(self.export("estimate", "emptydir"))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("STAT=0|0", r2.stdout)


    def test_round378_dupscan_report_streams_sizes_without_sized_temp(self):
        # 第 378 轮：dupscan 报告版把 find/stat 大小流直接管道入候选分组 awk（内存缓存原行后 END
        # 写分片），去掉 $T/sized 临时文件写入与两遍读取；快路径与 stat 回退输出一致。
        script = self.export("script", "dupscan")
        self.assertNotIn("$T/sized", script)
        self.assertNotIn("$T/psz", script)
        self.assertIn("rm -f \"$T/fexp\"; adgod_cand_awk() { awk -v d=\"$T\" '", script)
        self.assertIn("lines[++n]=$0;split($0,a,\"\\t\");cnt[a[1]]++", script)
        self.assertIn("if(cnt[a[1]]>1){cn++; print lines[i] > (d \"/cand.\" (cn%4))}", script)
        self.assertIn("| adgod_cand_awk || { rm -rf \"$T\"; exit 1; }; fi; ", script)
        self.assertIn('if [ -e "$T/fexp" ]', script)
        payload = b"D" * 1200000
        paths = []
        for name in ("a1.bin", "a2.bin", "a3.bin"):
            p = self.sd / name
            p.write_bytes(payload)
            paths.append(str(p))
        (self.sd / "u.bin").write_bytes(b"U" * 1300000)
        bindir, log = self.wrappers("find", "stat")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=2|2400000", r.stdout)
        self.assertEqual(r.stdout.count("  重复: "), 2, r.stdout)
        for p in paths:
            self.assertIn(p, r.stdout)
        self.assertNotIn("u.bin", r.stdout)
        self.assertFalse(any(l.startswith("stat ") for l in log.read_text().splitlines()))
        log.write_text("")
        fb = self.run_script("ADGOD_PF=0; " + script, bindir)
        self.assertEqual(fb.returncode, 0, fb.stderr)
        self.assertIn("STAT=2|2400000", fb.stdout)
        self.assertTrue(any(l.startswith("stat ") for l in log.read_text().splitlines()))


    def test_round379_dupscan_selection_streams_grouping_and_fails_on_worker_error(self):
        # 第 379 轮：dupscan 勾选扫描也把 selectionWorker 输出直接管道入流式分组 awk，
        # 去掉 $T/sized 临时文件；worker 失败经管道子壳写 $T/cf，管道后校验退出，
        # 不把不完整候选当完整扫描完成。
        script = self.export("scanlist", "dupscan")
        self.assertNotIn("$T/sized", script)
        self.assertIn("} | awk -v d=\"$T\" '", script)
        self.assertIn("lines[++n]=$0;split($0,a,\"\\t\");cnt[a[1]]++", script)
        self.assertIn("sh 2>/dev/null || { : > \"$T/cf\"; exit 1; };", script)
        self.assertIn("} | awk -v d=\"$T\" '", script)
        self.assertIn("' || exit 1; [ ! -e \"$T/ff\" ]&&[ ! -e \"$T/cf\" ]||exit 1; ", script)
        payload = b"S" * 1200000
        paths = []
        for name in ("s1.bin", "s2.bin", "s3.bin"):
            p = self.sd / name
            p.write_bytes(payload)
            paths.append(str(p))
        r = self.run_script(script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ADGOD_SCAN_DONE", r.stdout)
        items = self.parse_scan_items(r.stdout)
        self.assertEqual(len(items), 2, items)
        self.assertTrue(items.issubset(set(paths)), items)
        # worker（xargs）失败时：管道 awk 虽读到空/部分流并返回 0，cf 仍让脚本失败退出。
        bindir, _log = self.wrappers("find")
        x = bindir / "xargs"
        x.write_text("#!/bin/sh\nexit 1\n")
        x.chmod(0o755)
        fail = self.run_script(script, bindir)
        self.assertNotEqual(fail.returncode, 0, fail.stdout)
        self.assertNotIn("ADGOD_SCAN_DONE", fail.stdout)


    def test_round380_scanlist_skips_unused_r_and_trashlist_skips_initial_tl_m(self):
        # 第 380 轮：scanlist 各入口只用 $L，不再预建未使用的 $R 空文件；
        # trashlist 不再在起始多预建一次 .tl.m（快路径 awk 与回退分支都会重新创建/截断）。
        for task in ("apkclean", "oldfile", "corpse", "dupscan", "cachetop", "logfiles", "brokenlink"):
            scan = self.export("scanlist", task)
            self.assertNotIn('R="$T/res"', scan, task)
            self.assertNotIn(': > "$R"', scan, task)
            self.assertNotIn('L="$T/lst"', scan, task)
            self.assertNotIn(': > "$L"', scan, task)
            self.assertNotIn('sh < "$L"', scan, task)
        tl = self.export("trashlist")
        # 第 416 轮：.tl.m 临时文件整体移除，元数据走 shell 变量 + FD3 heredoc。
        self.assertEqual(tl.count(': > "$adgod_tl.m"'), 0, tl)
        self.assertNotIn('.work.$$.tl.m', tl)
        # 第 388 轮：起始不再预建 .tl.d（快路径分支内按需截断，回退分支保留唯一一处兜底创建）。
        self.assertEqual(tl.count(': > "$adgod_tl.d" || { adgod_unlock_index; exit 1; }; '), 1, tl)
        self.assertIn(': > "$adgod_tl.d" && : > "$adgod_tl.brc" && exec 5>> "$adgod_tl.brc" || adgod_fast_ok=0; ', tl)
        self.assertIn("adgod_tl=\"$ADGOD_INDEX_DIR/.work.$$.tl\"; adgod_fast_ok=1; adgod_tn=0; adgod_tl_meta=''; adgod_tl_small=0;", tl)
        # 小索引回退路径仍正常构建 .tl.m 并输出列表。
        import base64
        expected = self._trash_list_fixture(2)
        r = self.run_script(tl)
        self.assertEqual(r.returncode, 0, r.stderr)
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in r.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(decoded, expected)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round381_trashlist_fast_count_avoids_tl_n_temp_file(self):
        # 第 381 轮：回收站列表快路径状态 awk 自己写 .tl.m 并把有效行数打印到 stdout，
        # 由命令替换直接存入 adgod_tn；回退路径也直接复用循环计数，彻底去掉 .tl.n 临时文件。
        import base64
        script = self.export("trashlist")
        self.assertNotIn(".work.$$.tl.n", script)
        self.assertNotIn("$adgod_tl.n", script)
        self.assertIn('adgod_fast_ok=1; adgod_tn=0; adgod_tl_meta=\'\'; adgod_tl_small=0; ', script)
        self.assertIn('adgod_fast_c=$({ awk -F"$ADGOD_TAB" ', script)
        self.assertIn('| awk -F"$ADGOD_TAB" -v idx="$ADGOD_INDEX_FILE" ', script)
        self.assertIn('print (f[2] "\\t" f[3]); c++', script)
        self.assertIn('if(bad||na!=ni||na<64) exit 1; print c+0', script)
        self.assertIn('adgod_fast_n=${adgod_fast_c##*"$ADGOD_LF"}; case "$adgod_fast_n" in', script)
        self.assertIn('adgod_tn=$adgod_fast_n', script)
        self.assertIn('done < "$ADGOD_INDEX_FILE"; exec 3>&-; adgod_tn=$adgod_tl_n; ', script)
        expected = self._trash_list_fixture(70)
        r = self.run_script(script)
        self.assertEqual(r.returncode, 0, r.stderr)
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in r.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(decoded, expected)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_382_stream_selection_find_directly_into_worker(self):
        # 第 382 轮：单次 find 的勾选扫描（apkclean/oldfile/dupscan/brokenlink）直接流式管道入 worker，
        # 不再预建/写入 $L 中转；find 失败写 $T/ff 标记，管道后非零退出且不输出完成标记。
        for task in ("apkclean", "oldfile", "dupscan", "brokenlink"):
            scan = self.export("scanlist", task)
            self.assertNotIn('L="$T/lst"', scan, task)
            self.assertNotIn('sh < "$L"', scan, task)
            self.assertIn("} | ", scan, task)
            self.assertIn("sh 2>/dev/null ", scan, task)
            self.assertIn('[ ! -e "$T/ff" ]', scan, task)
        # 正常路径：apkclean 流式扫描仍产出全部候选与完成标记。
        dl = self.sd / "Download"
        dl.mkdir()
        apk = dl / "stream.apk"
        apk.write_bytes(b"apk")
        r = self.run_script(self.export("scanlist", "apkclean"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ADGOD_SCAN_DONE", r.stdout)
        self.assertEqual(self.parse_scan_items(r.stdout), {str(apk)})
        # find 失败（真实扫描失败，非 -printf 探测）：ff 标记让脚本失败且不输出 ADGOD_SCAN_DONE。
        import shlex
        import shutil
        bindir, _log = self.wrappers("find")
        real = shlex.quote(shutil.which("find"))
        wrapper = bindir / "find"
        wrapper.write_text("#!/bin/sh\n"
                           "case \"$*\" in *-iname*) exit 1;; esac\n"
                           f"exec {real} \"$@\"\n")
        wrapper.chmod(0o755)
        fail = self.run_script(self.export("scanlist", "apkclean"), bindir)
        self.assertNotEqual(fail.returncode, 0, fail.stdout)
        self.assertNotIn("ADGOD_SCAN_DONE", fail.stdout)


    def test_383_logfiles_selection_streams_cache_batches_into_worker(self):
        # 第 383 轮：logfiles 勾选扫描的多批 Android/data 缓存 find 也直接流式管道入 worker，
        # 不再经 $L 落盘或预建空文件；find 失败写 $T/ff 标记，失败不输出完成标记。
        script = self.export("scanlist", "logfiles")
        self.assertNotIn('L="$T/lst"', script)
        self.assertNotIn('$L', script)
        self.assertIn("} | ", script)
        self.assertIn("sh 2>/dev/null ", script)
        self.assertIn("|| { : > \"$T/ff\"; exit 1; }; ", script)
        self.assertIn('[ ! -e "$T/ff" ]||exit 1; ', script)
        dl = self.sd / "Download"
        dl.mkdir()
        old = dl / "old383.log"
        old.write_bytes(b"o")
        self.age_file(old, 9)
        r = self.run_script(script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ADGOD_SCAN_DONE", r.stdout)
        self.assertEqual(self.parse_scan_items(r.stdout), {str(old)})
        import shlex
        import shutil
        bindir, _log = self.wrappers("find")
        real = shlex.quote(shutil.which("find"))
        wrapper = bindir / "find"
        wrapper.write_text("#!/bin/sh\n"
                           "case \"$*\" in *-iname*) exit 1;; esac\n"
                           f"exec {real} \"$@\"\n")
        wrapper.chmod(0o755)
        fail = self.run_script(script, bindir)
        self.assertNotEqual(fail.returncode, 0, fail.stdout)
        self.assertNotIn("ADGOD_SCAN_DONE", fail.stdout)


    def test_384_cachetop_selection_streams_find_dirs_into_worker(self):
        # 第 384 轮：cachetop 勾选扫描的 find 目录枚举直接流式管道入 xargs worker，
        # 不再写 $T/dirs 清单再二次读取；worker 失败仍由 $T/tfail 标记让扫描非零退出。
        script = self.export("scanlist", "cachetop")
        self.assertNotIn("$T/dirs", script)
        self.assertIn("{ adgod_sel_timeout 20 find /data/data '", script)
        self.assertIn("-type d \\( -name cache -o -name code_cache \\) -print0 2>/dev/null; } | { xargs -0 -n 256 sh -c ", script)
        self.assertIn('sh "$T" || : > "$T/tfail"; } | awk -F', script)
        self.assertLess(len(script), 10000)
        cache = self.data / "data" / "com.r384.app" / "cache"
        cache.mkdir(parents=True)
        (cache / "blob.bin").write_bytes(b"x" * (1500 * 1024))
        r = self.run_script(script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ADGOD_SCAN_DONE", r.stdout)
        self.assertEqual(self.parse_scan_items(r.stdout), {str(cache)})


    def test_385_corpse_selection_streams_enumerated_dirs_into_xargs(self):
        # 第 385 轮：corpse 勾选扫描把枚举出的残留目录直接流式管道入 xargs worker，
        # 不再写 $T/dirs 清单；pm/枚举失败写 $T/ff 标记，管道后非零退出。
        bindir, log = self._corpse_fixture()
        script = self.export("scanlist", "corpse")
        self.assertNotIn("$T/dirs", script)
        self.assertIn('} | xargs -n 256 sh -c ', script)
        self.assertIn("|| { : > \"$T/ff\"; exit 1; }; ", script)
        self.assertIn('[ ! -e "$T/ff" ]||exit 1; ', script)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ADGOD_SCAN_DONE", r.stdout)
        expected = {str(self.sd / "Android" / "data" / n)
                    for n in ("com.stale.one", "com.stale.two", "a.b")}
        self.assertEqual(self.parse_scan_items(r.stdout), expected)
        # pm 失败：上游组写 ff 标记退出，main 管道后校验非零且不输出 ADGOD_SCAN_DONE。
        bad = self.root / "bin385"
        bad.mkdir()
        pm = bad / "pm"
        pm.write_text("#!/bin/sh\nexit 1\n")
        pm.chmod(0o755)
        fail = self.run_script(script, bad)
        self.assertNotEqual(fail.returncode, 0, fail.stdout)
        self.assertNotIn("ADGOD_SCAN_DONE", fail.stdout)


    def test_386_emptydir_worker_streams_filtered_candidates_without_eb_temp(self):
        # 第 386 轮：emptydir 执行 worker 第一趟把通过保护判定且存在的目录直接管道给
        # xargs -r rmdir，不再创建/写入/回读 .eb.$$ NUL 临时清单；嵌套空目录仍逐轮上爬删除。
        script = self.export("script", "emptydir")
        self.assertNotIn("$adgod_eb", script)
        self.assertNotIn(".eb.$$", script)
        self.assertIn("{ trap '' PIPE; for adgod_ed in \"$@\"; do adgod_ep \"$adgod_ed\" || continue; [ -d \"$adgod_ed\" ] || continue; ", script.replace("'\\''", "'"))
        self.assertIn('} | xargs -r -0 -n 256 rmdir -- 2>/dev/null; ', script)
        root = self.sd / "a386" / "b" / "c"
        root.mkdir(parents=True)
        protected = self.sd / "DCIM" / "empty386"
        protected.mkdir(parents=True)
        r = self.run_script(script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=2|0", r.stdout)
        self.assertFalse((self.sd / "a386" / "b").exists())
        self.assertTrue((self.sd / "a386").exists())
        self.assertTrue(protected.exists())
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])


    def test_387_trash1_climb_worker_streams_candidates_without_eb_temp(self):
        # 第 387 轮：规则垃圾目录上爬 worker 也改为过滤后直接管道 xargs -r rmdir，
        # 不再创建/写入/回读 .eb.$$ 临时清单；嵌套空目录仍逐轮上爬删除。
        script = self.export("script", "trash1")
        self.assertNotIn("$adgod_eb", script)
        self.assertNotIn(".eb.$$", script)
        self.assertIn("{ trap '' PIPE; for adgod_td in \"$@\"; do adgod_tok \"$adgod_td\" || continue; [ -d \"$adgod_td\" ] || continue; ", script.replace("'\\''", "'"))
        self.assertIn('} | xargs -r -0 -n 256 rmdir -- 2>/dev/null; ', script)
        nested = self.sd / ".thumbnails" / "a387" / "b"
        nested.mkdir(parents=True)
        r = self.run_script(script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.sd / ".thumbnails" / "a387").exists())
        self.assertTrue((self.sd / ".thumbnails").exists())
        self.assertIn("STAT=2|0", r.stdout)
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])


    def test_round388_trashlist_small_index_skips_prescan_and_tl_b64(self):
        # 第 388 轮：回收站列表先纯 shell 读至多 64 行判定大小索引；<64 条小索引
        # 不创建 .tl.b64、不跑预扫描 awk，直接逐条回退；>=64 条仍走批量快路径。
        import base64
        script = self.export("trashlist")
        self.assertIn("adgod_fast_ok=1; adgod_tn=0; adgod_tl_meta=''; adgod_tl_small=0; ", script)
        self.assertIn('while [ "$adgod_tl_ln" -lt 64 ]; do ', script)
        self.assertIn('if [ "$adgod_tl_small" != 1 ] && [ -x "$adgod_self" ]', script)
        self.assertIn(': > "$adgod_tl.d" && : > "$adgod_tl.brc" && exec 5>> "$adgod_tl.brc" || adgod_fast_ok=0; ', script)
        # 63 条小索引：只剩最终格式 awk 一次，无 .tl.b64 预扫描/解码，输出与清理正确。
        expected = self._trash_list_fixture(63)
        bindir, log = self.wrappers("awk", "base64")
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in r.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(decoded, expected)
        calls = log.read_text().splitlines()
        awk_calls = [l for l in calls if l.startswith("awk ")]
        self.assertEqual(len(awk_calls), 1, awk_calls)
        self.assertFalse(any(".tl.b64" in l for l in calls), calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])
        # 64 条边界：走批量快路径，预扫描/状态过滤/格式 awk 共三次并 base64 解码。
        import shutil
        shutil.rmtree(self.sd / ".adgod-trash", ignore_errors=True)
        expected64 = self._trash_list_fixture(64)
        log.write_text("")
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        decoded2 = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                    for l in r2.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(decoded2, expected64)
        calls2 = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls2 if l.startswith("awk ")]), 3, calls2)
        self.assertTrue(any(l.startswith("base64 -d") for l in calls2), calls2)
        self.assertFalse(any(".tl.b64" in l for l in calls2), calls2)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round389_trash_consume_small_index_skips_prescan_and_fb64(self):
        # 第 389 轮：回收站恢复/清空先判断小索引；<32 条跳过
        # 预扫描 awk、.fb64 与勾选 .marks 临时文件直接逐条回退；>=32 条仍走批量快路径。
        # 第 405 轮：阈值判断改为 shell 读至多 32 行，不再调用 wc -l 外进程。
        import base64
        import shutil
        from test_common import record as _record
        for name in ("trashrestore", "trashempty"):
            script = self.export(name)
            self.assertIn("adgod_cs=1; if [ -r \"$ADGOD_INDEX_FILE\" ]; then if exec 3< \"$ADGOD_INDEX_FILE\"; then adgod_cs_ln=0; while [ \"$adgod_cs_ln\" -lt 32 ]; do adgod_cs_x=''; IFS= read -r adgod_cs_x <&3 || [ -n \"$adgod_cs_x\" ] || break; adgod_cs_ln=$((adgod_cs_ln+1)); done; exec 3<&-; [ \"$adgod_cs_ln\" -lt 32 ] || adgod_cs=0; fi; fi; ", script)
            self.assertNotIn('wc -l < "$ADGOD_INDEX_FILE"', script)
            self.assertIn('if [ "$adgod_cs" = 1 ]; then :', script)

        def seed(count):
            shutil.rmtree(self.sd, ignore_errors=True)
            self.sd.mkdir(parents=True)
            shutil.rmtree(self.index_dir, ignore_errors=True)
            self.index_dir.mkdir(parents=True)
            trash = self.sd / ".adgod-trash"
            trash.mkdir(parents=True)
            recs, pairs = [], []
            for i in range(count):
                dest = trash / f"c389-{i}"
                orig = self.sd / f"c389-{i}.txt"
                dest.write_bytes(b"v" * (i + 1))
                recs.append(_record(dest, orig))
                pairs.append((dest, orig))
            (self.index_dir / "index.tsv").write_text("".join(recs), encoding="utf-8")
            return pairs

        # 3 条小索引恢复：无预扫描/第二遍 awk，无 .fb64 调用，全部恢复。
        pairs = seed(3)
        bindir, log = self.wrappers("awk", "base64")
        log.write_text("")
        r = self.run_script(self.export("trashrestore"), bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=3|0", r.stdout)
        for dest, orig in pairs:
            self.assertFalse(dest.exists())
            self.assertEqual(orig.read_bytes(), b"v" * (int(dest.name.split("-")[1]) + 1))
        calls = log.read_text().splitlines()
        self.assertEqual([l for l in calls if l.startswith("awk ")], [], calls)
        self.assertFalse(any(".fb64" in l for l in calls), calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 3 条小索引清空：同样跳过预扫描/第二遍 awk 与 .fb64，对象删除并清空索引。
        pairs = seed(3)
        total = sum(i + 1 for i in range(3))
        log.write_text("")
        r2 = self.run_script(self.export("trashempty"), bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn(f"STAT=3|{total}", r2.stdout)
        for dest, _orig in pairs:
            self.assertFalse(dest.exists())
        calls2 = log.read_text().splitlines()
        awk2 = [l for l in calls2 if l.startswith("awk ")]
        # 小索引清空只剩清理阶段的 purge 汇总 awk，无预扫描（marksf/outok）或第二遍（fres）。
        self.assertEqual(len(awk2), 1, awk2)
        self.assertIn("sfile=", awk2[0])
        self.assertFalse(any(("marksf=" in l or "outok=1" in l or "fres=" in l) for l in calls2), calls2)
        self.assertFalse(any(".fb64" in l for l in calls2), calls2)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 32 条边界：进入批量快路径，预扫描与第二遍合并 awk 各一次并 base64 解码。
        pairs = seed(32)
        log.write_text("")
        r3 = self.run_script(self.export("trashrestore"), bindir)
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertIn("STAT=32|0", r3.stdout)
        for dest, orig in pairs:
            self.assertFalse(dest.exists())
            self.assertTrue(orig.exists())
        calls3 = log.read_text().splitlines()
        awk3 = [l for l in calls3 if l.startswith("awk ")]
        self.assertEqual(len(awk3), 2, awk3)
        self.assertTrue(any("marksf=" in l for l in awk3), awk3)
        self.assertTrue(any("fres=" in l for l in awk3), awk3)
        self.assertTrue(any(l.startswith("base64 -d") for l in calls3), calls3)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_390_rmdir_list_worker_streams_candidates_without_rd_temp(self):
        # 第 390 轮：rmdir_list 执行 worker 去掉 rd.$$ 路径清单，过滤后候选直接输出 NUL
        # 管道入 xargs -r rmdir；rmd.$$ 索引清单继续用于去重计数与替换成文件的判定。
        import shlex
        import shutil
        script = self.export("script", "empty")
        self.assertNotIn("adgod_rd=", script)
        self.assertNotIn("rd.$$", script)
        self.assertIn("if : > \"$adgod_rm\" 2>/dev/null; then exec 7>> \"$adgod_rm\"; { trap '' PIPE; for d in \"$@\"; do ",
                      script.replace("'\\''", "'"))
        self.assertIn('} | xargs -r -0 -n 256 rmdir -- >/dev/null 2>&1; exec 7>&-; ', script)
        self.assertIn('rm -f "$adgod_rm" 2>/dev/null; ', script)
        cache = self.sd / ".cache"
        dirs = []
        for i in range(40):
            d = cache / f"s390-{i}"
            d.mkdir(parents=True)
            dirs.append(d)
        protected = cache / ".trash-storage"
        protected.mkdir(parents=True)
        bindir, log = self.wrappers("rmdir")
        real_rmdir = shutil.which("rmdir")
        wrapper = bindir / "rmdir"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'rmdir %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            f"exec {shlex.quote(real_rmdir)} \"$@\"\n")
        wrapper.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=40|0", r.stdout)
        for d in dirs:
            self.assertFalse(d.exists())
        self.assertTrue(protected.exists())
        rmdir_calls = [l for l in log.read_text().splitlines() if l.startswith("rmdir ")]
        self.assertEqual(len(rmdir_calls), 1, rmdir_calls)
        self.assertEqual([p.name for p in self.restricted.glob("rd*")], [])

    def test_391_rm_list_delete_streams_candidates_without_rm_temp(self):
        # 第 391 轮：rm_list 删除 worker 去掉 rm.$$ 路径清单，过滤后候选直接输出 NUL
        # 管道入 xargs -r rm -f；第 429 轮数字元数据改由 shell 变量承载。
        import shlex
        import shutil
        self.write_cfg("config.md", "回收站=0\n")
        script = self.export("script", "trash1")
        self.assertNotIn("adgod_pf=", script)
        self.assertNotIn("rm.$$", script)
        self.assertIn("{ trap '' PIPE; adgod_pc=0; adgod_pb=0; for f in \"$@\"; do ",
                      script.replace("'\\''", "'"))
        self.assertIn('} | xargs -r -0 -n 256 rm -f -- >/dev/null 2>&1); then adgod_rrc=0;', script)
        self.assertIn('adgod_meta=$(exec 6>&1;', script)
        self.assertIn('exec 4<<EOF\n$adgod_meta\nEOF', script)
        self.assertNotIn('meta.$$', script)
        self.assertNotIn('adgod_mf=', script)
        self.assertNotIn("sz.$$", script)
        self.assertNotIn("$adgod_sf", script)
        thumb = self.sd / ".thumbnails"
        thumb.mkdir()
        total = 0
        for i in range(70):
            (thumb / f"s391-{i}.tmp").write_bytes(b"x" * (i + 1))
            total += i + 1
        r = self.run_script(script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"STAT=70|{total}", r.stdout)
        self.assertEqual(list(thumb.iterdir()), [])
        self.assertEqual([p.name for p in self.restricted.glob("*rm.*")], [])
        special = thumb / "line\nbreak\tname.tmp"
        special.write_bytes(b"xyz")
        rs = self.run_script(script)
        self.assertEqual(rs.returncode, 0, rs.stderr)
        self.assertIn("STAT=1|3", rs.stdout)
        self.assertFalse(special.exists())
        # 内层 xargs rm 失败时按内存中的数字索引回退逐项 rm -f，计数与字节仍一致。
        bulk = self.sd / ".thumbnails" / "fail391"
        bulk.mkdir(parents=True)
        payload = 0
        for i in range(5):
            (bulk / f"g{i}.tmp").write_bytes(b"y" * (i + 2))
            payload += i + 2
        bindir, log = self.wrappers("xargs")
        real_xargs = shutil.which("xargs")
        wrapper = bindir / "xargs"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'xargs %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            # 第 426 轮：trash1 stdin 模式的 rm_list 外层 xargs 也带 -r；仅让内层 rm 批处理失败，
            # 保持对 worker 按 meta.$$ 逐项回退的原始验证意图。
            "case \"$*\" in \"-r -0 -n 256 rm -f --\"*) exit 1;; esac\n"
            f"exec {shlex.quote(real_xargs)} \"$@\"\n")
        wrapper.chmod(0o755)
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        # 第 426 轮：内层 rm 回退删除 5 个文件（PARTIAL=5|20），空目录阶段再删空 bulk 目录
        # 计 1 项，总计 STAT=6|20。
        self.assertIn(f"PARTIAL=5|{payload}", r2.stdout)
        self.assertIn(f"STAT=6|{payload}", r2.stdout)
        self.assertFalse(bulk.exists())
        self.assertTrue(any(l.startswith("xargs -r -0 -n 256 rm -f --") for l in log.read_text().splitlines()))
        self.assertEqual([p.name for p in self.restricted.glob("meta.*")], [])

    def test_392_mv_list_fast_path_streams_candidates_without_mvfast_temp(self):
        # 第 392 轮：mv_list 快速移动去掉 mvfast.$$ 路径清单与输出计数文件，候选直接流式
        # 管道入 xargs -r sh -c 批量 mv 并用命令替换回读成功数；小批量也走批量 mv。
        import shlex
        import shutil
        src = self.sd / "Download" / "src"
        dst = self.sd / "Download" / "dst"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        for i in range(2):
            (src / f"s392-{i}.txt").write_text(f"v{i}")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src|/storage/emulated/0/Download/dst\n")
        script = self.export("script", "guilei")
        self.assertNotIn("mvfast.$$", script)
        self.assertNotIn("adgod_fast.c", script)
        self.assertIn("adgod_fc_out=$( { trap '' PIPE; for f in \"$@\"; do ",
                      script.replace("'\\''", "'"))
        self.assertIn('} | xargs -r -0 -n 256 sh -c ', script)
        self.assertIn('for adgod_fx in $adgod_fc_out; do ', script)
        bindir, log = self.wrappers("mv")
        real_mv = shutil.which("mv")
        wrapper = bindir / "mv"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'mv %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            f"exec {shlex.quote(real_mv)} \"$@\"\n")
        wrapper.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=2|0", r.stdout)
        self.assertFalse(list(src.iterdir()))
        self.assertEqual(len(list(dst.iterdir())), 2)
        mv_calls = [l for l in log.read_text().splitlines() if l.startswith("mv ")]
        self.assertEqual(len(mv_calls), 1, mv_calls)
        self.assertEqual(list(self.restricted.glob("mvfast*")), [])

    def test_393_rm_list_estimate_streams_stat_sizes_without_sf_temp(self):
        # 第 393 轮：rm_list 预估批不再写 sz.$$ 统计行数再回读，改为命令替换取得 stat 输出、
        # 子壳管道按序配对参数过滤累计；stat 失败或行数不符仍回退逐文件 stat/wc。
        import shlex
        import shutil
        self.write_cfg("config.md", "回收站=0\n")
        est = self.export("estimate", "trash1")
        self.assertNotIn("sz.$$", est)
        self.assertNotIn("adgod_sf", est)
        self.assertIn('if adgod_szall=$(stat -c %s -- "$@" 2>/dev/null); then ', est)
        self.assertIn("adgod_sum=$(printf", est)
        self.assertIn('"$adgod_szall" | { adgod_sn=0;', est)
        thumb = self.sd / ".thumbnails"
        thumb.mkdir()
        total = 0
        for i in range(70):
            (thumb / f"s393-{i}.tmp").write_bytes(b"x" * (i + 1))
            total += i + 1
        bindir, log = self.wrappers("stat")
        r = self.run_script(est, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"STAT=70|{total}", r.stdout)
        stats = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        self.assertEqual(len(stats), 1, stats)
        self.assertEqual(len(list(thumb.iterdir())), 70)
        self.assertEqual(list(self.restricted.glob("sz.*")), [])
        # stat -- 失败时回退逐文件 stat（1 次失败批量 + 70 次逐文件）且统计一致。
        real_stat = shutil.which("stat")
        wrapper = bindir / "stat"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'stat %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "for a do [ \"$a\" != \"--\" ] || exit 1; done\n"
            f"exec {shlex.quote(real_stat)} \"$@\"\n")
        wrapper.chmod(0o755)
        log.write_text("")
        r2 = self.run_script(est, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn(f"STAT=70|{total}", r2.stdout)
        stats2 = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        self.assertEqual(len(stats2), 71, stats2[:4])

    def test_394_cachetop_corpse_du_batch_uses_var_heredoc_without_du_temp(self):
        # 第 394 轮：cachetop/corpse 的 du 批处理骨架不再写 du.$$ 临时文件，
        # du 输出经命令替换保存并用 here-doc 在当前 shell 两遍读取（数行对齐+按位消费）。
        for task in ("cachetop", "corpse"):
            script = self.export("scanlist", task)
            self.assertNotIn("du.$$", script)
            self.assertIn('adgod_dup=$(du -sk "$@" 2>/dev/null); ', script)
            self.assertIn('while IFS= read -r adgod_ln || [ -n "$adgod_ln" ]; do adgod_lines=$((adgod_lines+1)); done <<EOF', script)
            self.assertIn('while IFS= read -r adgod_line || [ -n "$adgod_line" ]; do f=$1; shift; adgod_b64_batch_next "$f"; ', script)
        cache = self.data / "data" / "com.r394.app" / "cache"
        cache.mkdir(parents=True)
        (cache / "blob.bin").write_bytes(b"x" * (1600 * 1024))
        r = self.run_script(self.export("scanlist", "cachetop"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ADGOD_SCAN_DONE", r.stdout)
        self.assertEqual(self.parse_scan_items(r.stdout), {str(cache)})

    def test_395_selection_worker_var_heredoc_for_stat_and_base64_without_temp(self):
        # 第 395 轮：勾选 worker 的批量 stat 大小输出与 base64 -w 4 输出不再写 .rsz.$$/.b64raw 临时文件，
        # 改为命令替换存变量后用 here-doc 注入 FD3/FD4 在当前 shell 消费，保留无 fork 逐条处理。
        import shlex
        import shutil
        for task in ("apkclean", "oldfile", "dupscan", "brokenlink", "logfiles"):
            script = self.export("scanlist", task)
            self.assertNotIn(".rsz.$$", script)
            self.assertNotIn("adgod_rec_szf", script)
            self.assertNotIn("adgod_enc_raw", script)
            self.assertIn('adgod_rec_sz=$(xargs -0 -n 256 stat -c %s -- < "$adgod_rec_bare" 2>/dev/null); ', script)
            self.assertIn('exec 3<<EOF', script)
            self.assertIn('if adgod_enc_out=$(base64 -w 4 < "$adgod_enc_in" 2>/dev/null); then exec 4<<EOF', script)
            self.assertIn('rm -f "$adgod_rec_base.bare" "$adgod_enc_in" 2>/dev/null; ', script)
        download = self.sd / "Download"
        download.mkdir()
        names = set()
        for i in range(70):
            p = download / f"b395-{i:02d}.apk"
            p.write_bytes(b"c" * (i + 1))
            names.add(str(p))
        bindir, log = self.wrappers("stat", "find", "base64")
        real_find = shutil.which("find")
        wrapper = bindir / "find"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'find %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "for a do [ \"$a\" != \"-printf\" ] || exit 1; done\n"
            f"exec {shlex.quote(real_find)} \"$@\"\n")
        wrapper.chmod(0o755)
        script = self.export("scanlist", "apkclean")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ADGOD_SCAN_DONE", r.stdout)
        self.assertEqual(self.parse_scan_items(r.stdout), names)
        calls = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls if l.startswith("stat ")]), 1, calls[:5])
        self.assertEqual(len([l for l in calls if l.startswith("base64 -w 4")]), 1, calls[:5])
        self.assertEqual(list(Path(self.restricted).glob(".adgod-selection.*")), [])

    def test_396_b64_batch_open_var_heredoc_without_b64raw_file(self):
        # 第 396 轮：cachetop/corpse 共用批编码预计算不再写 .b64raw.$$ 临时文件，
        # base64 -w 4 输出经命令替换存变量后用 here-doc 注入 FD5（函数库源码内）。
        for task in ("cachetop", "corpse"):
            script = self.export("scanlist", task)
            self.assertNotIn(".b64raw", script)
            self.assertIn('if adgod_b64_batch_raw=$(base64 -w 4 < "$adgod_b64_batch_in" 2>/dev/null); then exec 5<<EOF', script)
            self.assertIn('adgod_b64_batch_fd=1; else adgod_b64_batch_ok=0; fi;', script)
            self.assertIn('rm -f "$adgod_b64_batch_in" 2>/dev/null; }; ', script)
        cache = self.data / "data" / "com.r396.app" / "cache"
        cache.mkdir(parents=True)
        (cache / "blob.bin").write_bytes(b"x" * (1600 * 1024))
        r = self.run_script(self.export("scanlist", "cachetop"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ADGOD_SCAN_DONE", r.stdout)
        self.assertEqual(self.parse_scan_items(r.stdout), {str(cache)})
        self.assertEqual(list(Path(self.restricted).glob(".adgod-selection.*")), [])

    def test_397_selection_base64_enc_fill_pipes_without_private_tmp_files(self):
        # 第 397 轮：selectionProtocolFunctions 的 adgod_b64_enc_fill 去掉 .b64.$sw.in/.out
        # 私有临时文件，改为 printf 管道入 base64 + 命令替换，非 -w 输出用 here-doc 聚合去换行。
        import shlex
        import shutil
        for task in ("apkclean", "cachetop", "corpse"):
            script = self.export("scanlist", task)
            self.assertNotIn(".b64.$adgod_sw", script)
            self.assertNotIn("adgod_sbin", script)
            self.assertNotIn("adgod_sbout", script)
            self.assertIn("adgod_encoded=$(printf", script)
            self.assertIn("| base64 -w 0 2>/dev/null) || return 1;", script)
            self.assertIn('while IFS= read -r adgod_sln || [ -n "$adgod_sln" ]; do adgod_sln=${adgod_sln%"$ADGOD_CR"}; adgod_encoded="$adgod_encoded$adgod_sln"; done <<EOF', script)
        # 单文件触发逐项编码路径（批预编码 $# -gt 1 不启用）：含 TAB/换行路径仍正确输出。
        download = self.sd / "Download"
        download.mkdir()
        p = download / "长路径\t换行\n397.apk"
        p.write_bytes(b"apk" * 3)
        bindir, log = self.wrappers("base64", "tr")
        r = self.run_script(self.export("scanlist", "apkclean"), bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ADGOD_SCAN_DONE", r.stdout)
        self.assertEqual(self.parse_scan_items(r.stdout), {str(p)})
        calls = log.read_text().splitlines()
        self.assertFalse(any(l.startswith("tr ") for l in calls), calls)
        self.assertEqual(list(Path(self.restricted).glob(".adgod-selection.*")), [])
    def test_398_decode_item_returns_var_without_dec_tmp_or_base64_process(self):
        # 第 398 轮：adgod_decode_item 用模式 1 将路径+'.'哨兵写到自身 /proc/self/fd/1，
        # 命令替换直接取回变量，去掉 .dec.$sw.out 临时文件与外部 base64 -d 回退。
        for task in ("apkclean", "dupscan", "cachetop", "corpse", "oldfile", "brokenlink", "logfiles"):
            script = self.export("scanlist", task)
            self.assertNotIn("adgod_sdout", script, task)
            self.assertNotIn(".dec.$adgod_sw.out", script, task)
            self.assertIn('ADGOD_DECODED=$(adgod_b64_dec "$1" /proc/self/fd/1 1) || return 1;', script, task)
            self.assertNotIn(".dec.", script, task)
        # 重复勾选扫描走 encoded hash worker -> adgod_decode_item，路径含 TAB/换行仍还原；
        # 纯 shell 解码不启动外部 base64 -d。
        import base64 as b64mod
        d = self.sd / "dups"
        d.mkdir()
        p1 = d / "a\t换行\n.bin"
        p2 = d / "b\t换行2\n.bin"
        payload = b"Z" * 1300000
        p1.write_bytes(payload)
        p2.write_bytes(payload)
        bindir, log = self.wrappers("base64")
        r = self.run_script(self.export("scanlist", "dupscan"), bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = []
        for line in r.stdout.splitlines():
            if line.startswith("ADGOD_ITEM_B64\t"):
                fields = line.split("\t")
                got.append(b64mod.b64decode(fields[-1]).decode("utf-8"))
        self.assertEqual(len(got), 1, got)  # dupscan 每组跳过首个，只报重复项
        self.assertIn(got[0], {str(p1), str(p2)})
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse(any(" -d" in c for c in calls), calls)
        self.assertFalse(any(c.startswith("base64 -d") for c in calls), calls)
        self.assertEqual(list(Path(self.restricted).glob(".adgod-selection.*")), [])

    def test_399_trash_b64_pipe_without_work_temp_files(self):
        # 第 399 轮：trashCoreFunctions 的 adgod_b64_fill / adgod_pair_b64 / adgod_decode_path
        # 全部改为管道 + 命令替换/here-doc 或 /proc/self/fd/1，去掉 .work.$$.in/.out/.dec.out。
        self.write_cfg("config.md", "回收站=1\n")
        for task in ("trash1", "trashrestore", "trashempty", "trashlist"):
            if task in ("trashrestore", "trashempty", "trashlist"):
                script = self.export(task)
            else:
                script = self.export("script", task)
            view = script.replace("'\\''", "'")
            for miss in (".work.$$.in", ".work.$$.out", ".work.$$.dec.out"):
                self.assertNotIn(miss, view, f"{task}:{miss}")
            self.assertNotIn("adgod_pin", view, task)
            self.assertNotIn('adgod_pout="$ADGOD_INDEX_DIR/.work.$$.out"', view, task)
            self.assertIn('adgod_pfmt=\'%s%s\'', view, task)
            self.assertIn('printf "$adgod_pfmt" "$adgod_pa" "$adgod_pb" | base64 -w 0 2>/dev/null', view, task)
            self.assertIn('ADGOD_DECODED=$(adgod_b64_dec "$1" /proc/self/fd/1 1)', view, task)
        # 动态：写入再恢复含特殊字符路径，配对编码/解码走新管线且无 .work 残留。
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        names = ["a.tmp", "ab.tmp", "abc.tmp"]
        for name in names:
            (bulk / name).write_bytes(b"pair")
        script = self.export("script", "trash1")
        r = self.run_script(script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=4|0", r.stdout)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 3, records)
        r2 = self.run_script(self.export("trashrestore"))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        for name in names:
            self.assertEqual((bulk / name).read_bytes(), b"pair")
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_400_trash_move_batch_drops_tb_raw_with_var_heredoc(self):
        # 第 400 轮：trashMoveBatchBody 的 base64 -w 4 输出改为变量捕获 + here-doc FD5，
        # raw 行数用 shell here-doc 计数，不再写 .work.$$.tb.raw，也不再为它启动 wc。
        self.write_cfg("config.md", "回收站=1\n")
        script = self.export("script", "trash1")
        view = script.replace("'\\''", "'")
        self.assertNotIn(".work.$$.tb.raw", view)
        self.assertNotIn("adgod_tb.raw", view)
        self.assertIn('adgod_tb_raw=$(base64 -w 4 < "$adgod_tb.in" 2>/dev/null)', view)
        self.assertIn('while IFS= read -r adgod_tbrl || [ -n "$adgod_tbrl" ]; do adgod_tbln=$((adgod_tbln+1)); done <<EOF', view)
        self.assertIn('exec 5<<EOF\n$adgod_tb_raw\nEOF', view)
        self.assertIn('rm -f "$adgod_tb.in" "$adgod_tb.mk" 2>/dev/null;', view)
        self.assertNotIn('adgod_line_count "$adgod_tb.raw"', view)
        # 动态：21 个批量移动候选走新 FD5，索引完整且无 .work 残留，再恢复回原路径。
        import base64 as _b64
        bulk = self.sd / ".thumbnails" / "bulk"
        bulk.mkdir(parents=True)
        sources = set()
        for i in range(20):
            p = bulk / f"f{i}.tmp"
            p.write_bytes(b"q")
            sources.add(str(p))
        r = self.run_script(script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=21|0", r.stdout)
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 20, records)
        self.assertEqual({_b64.b64decode(l.split("\t")[2]).decode() for l in records}, sources)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])
        rr = self.run_script(self.export("trashrestore"))
        self.assertEqual(rr.returncode, 0, rr.stderr)
        for name in sources:
            self.assertEqual(Path(name).read_bytes(), b"q")
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_401_worker_candidate_streams_do_not_exit_on_xargs_pipe_close(self):
        # 第 401 轮：rm/rmdir/mv 上游候选循环在 printf 遇 xargs 早退 SIGPIPE 时不再 exit 0，
        # 改为 || : 继续写候选/数字元数据流，避免 xargs 早退导致失败回退漏项。
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src|/storage/emulated/0/Download/dst\n")
        for task in ("trash1", "empty", "guilei"):
            view = self.export("script", task).replace("'\\''", "'")
            self.assertNotIn('printf \'%s\\0\' "$f" 2>/dev/null || exit 0', view, task)
            self.assertNotIn('printf \'%s\\0\' "$d" 2>/dev/null || exit 0', view, task)
        self.assertIn('{ trap \'\' PIPE; adgod_pc=0; adgod_pb=0; for f in "$@"; do ',
                      self.export("script", "trash1").replace("'\\''", "'"))
        self.assertIn('printf \'%s\\0\' "$f" 2>/dev/null || :; ',
                      self.export("script", "trash1").replace("'\\''", "'"))
        self.assertIn('printf \'%s\\0\' "$d" 2>/dev/null || :; ',
                      self.export("script", "empty").replace("'\\''", "'"))
        self.assertIn('printf \'%s\\0\' "$f" 2>/dev/null || :; fi; done; } | ',
                      self.export("script", "guilei").replace("'\\''", "'"))
        # 动态：xargs -r rm 失败关闭管道，上游仍写完数字元数据，逐项回退删除并计数全部 5 项。
        import shlex
        import shutil
        self.write_cfg("config.md", "回收站=0\n")
        bulk = self.sd / ".thumbnails" / "fail401"
        bulk.mkdir(parents=True)
        payload = 0
        for i in range(5):
            (bulk / f"g{i}.tmp").write_bytes(b"y" * (i + 2))
            payload += i + 2
        bindir, log = self.wrappers("xargs")
        real_xargs = shutil.which("xargs")
        wrapper = bindir / "xargs"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'xargs %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            # trash1 stdin 模式的 rm_list 外层 xargs 也带 -r；仅让内层 rm 批处理失败，
            # 保持对 worker 按数字索引逐项回退的验证意图。
            "case \"$*\" in \"-r -0 -n 256 rm -f --\"*) exit 1;; esac\n"
            f"exec {shlex.quote(real_xargs)} \"$@\"\n")
        wrapper.chmod(0o755)
        r = self.run_script(self.export("script", "trash1"), bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"PARTIAL=5|{payload}", r.stdout)
        self.assertIn(f"STAT=6|{payload}", r.stdout)
        self.assertFalse(bulk.exists())
        self.assertTrue(any(l.startswith("xargs -r -0 -n 256 rm -f --")
                            for l in log.read_text().splitlines()))



    def test_402_trash_list_streams_du_sizes_into_format_awk_without_tl_s(self):
        # 第 402 轮：回收站列表去掉 .tl.s 临时大小文件；du/worker 输出直接流式管道进格式 awk，
        # awk 读 meta 文件并在 END 校验行数/输出；fallback 也经管道 + FD4 读大小流。
        import base64
        import shlex
        import shutil
        script = self.export("trashlist")
        self.assertNotIn('.work.$$.tl.s"', script)
        self.assertNotIn('.work.$$.tl.s ', script)
        self.assertNotIn('> "$adgod_tl.s"', script)
        self.assertNotIn('$adgod_tl.s"', script)
        self.assertNotIn('$adgod_tl.s ', script)
        self.assertIn('xargs -0 -n 256 du -sb < "$adgod_tl.d" 2>/dev/null | adgod_tl_fmt "$adgod_tn" 3<<EOF', script)
        self.assertIn('BEGIN { while ((getline line < mf) > 0) { if (line != "") meta[++nm]=line }; close(mf) } { sz[++ns]=$0 } END { if (nrec > 0 && ns != nrec) exit 3; ', script)
        self.assertIn('xargs -0 -n 256 sh -c ', script)
        self.assertIn('| adgod_tl_fmt 0 3<<EOF', script)
        self.assertIn('| { exec 4<&0; while IFS= read -r adgod_meta <&3', script)
        self.assertIn('done; exec 4<&-; } 3<<EOF', script)
        expected = self._trash_list_fixture(70)
        bindir, log = self.wrappers("du")
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in r.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(decoded, expected)
        self.assertEqual(len([l for l in log.read_text().splitlines() if l.startswith("du ")]), 1)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 动态回退：批量 du 输出行数与项目数不符 -> awk exit 3 -> worker 逐项 du 管道重跑成功。
        import os
        real_du = shutil.which("du")
        du = bindir / "du"
        du.write_text(
            "#!/bin/sh\n"
            f"printf 'du %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "if [ \"$1\" = \"-sb\" ] && [ \"$#\" -gt 2 ]; then printf '1 /wrong\\n'; exit 0; fi\n"
            f"exec {shlex.quote(real_du)} \"$@\"\n")
        du.chmod(0o755)
        log.write_text("")
        import shutil as _sh
        _sh.rmtree(self.sd / ".adgod-trash", ignore_errors=True)
        _sh.rmtree(self.index_dir, ignore_errors=True)
        expected2 = self._trash_list_fixture(70)
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        decoded2 = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                    for l in r2.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(decoded2, expected2)
        calls = log.read_text().splitlines()
        self.assertTrue(any(c.startswith("du -sb ") for c in calls), calls)
        self.assertGreaterEqual(len(calls), 2, calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # awk 完全失败：重新经 worker 管道到 shell 回退分支，仍输出完整可解码结果。
        bindir2, log2 = self._awk_wrapper_conditional("sz[++ns]")
        log2.write_text("")
        _sh.rmtree(self.sd / ".adgod-trash", ignore_errors=True)
        _sh.rmtree(self.index_dir, ignore_errors=True)
        expected3 = self._trash_list_fixture(70)
        r3 = self.run_script(script, bindir2)
        self.assertEqual(r3.returncode, 0, r3.stderr)
        decoded3 = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                    for l in r3.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(decoded3, expected3)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_403_trash_list_pipes_prescan_directly_without_tl_b64(self):
        # 第 403 轮：回收站列表快路径去掉 .tl.b64 中转；预扫描 awk 直接 stdout 流入 base64 -d，
        # awk 与 base64 各写一行退出码到 .tl.brc（两行都为 0 才继续），状态 awk 第 447 轮改锁步读索引比 na==ni。
        import base64
        script = self.export("trashlist")
        self.assertNotIn(".work.$$.tl.b64", script)
        self.assertNotIn("$adgod_tl.b64", script)
        self.assertNotIn("-v b64=", script)
        self.assertIn("{ awk -F\"$ADGOD_TAB\" ", script)
        self.assertIn("printf \'%s\\n\' \"$?\" >&5; } 2>/dev/null | { base64 -d; printf \'%s\\n\' \"$?\" >&5; }", script)
        self.assertIn("printf \"%sAAAA%sAAAA\", d, o\n", script)
        self.assertIn("if(bad||na!=ni||na<64) exit 1; print c+0", script)
        self.assertIn("adgod_bcnt=0; adgod_brc=\'\'; while IFS= read -r adgod_brc || [ -n \"$adgod_brc\" ]; do adgod_bcnt=$((adgod_bcnt+1)); [ \"$adgod_brc\" = 0 ] || adgod_fast_ok=0; done < \"$adgod_tl.brc\"; [ \"$adgod_bcnt\" = 2 ] || adgod_fast_ok=0;", script)
        expected = self._trash_list_fixture(70)
        bindir, log = self.wrappers("base64", "awk")
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in r.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(decoded, expected)
        calls = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -d")), 1, calls[:5])
        self.assertEqual(len([l for l in calls if l.startswith("awk ")]), 3, calls[:5])
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_404_trash_empty_purge_streams_sizes_without_purge_s(self):
        # 第 404 轮：回收站清空/删除 purge 去掉 .purge.s；du 输出存变量并用 here-doc 计数，
        # purge awk 与两个 shell 回退分支都从 FD3 here-doc 读取大小流。
        import base64
        from test_common import record
        script = self.export("trashempty")
        self.assertNotIn(".work.$$.purge.s", script)
        self.assertNotIn("$adgod_pw.s", script)
        self.assertIn('adgod_ps_raw=$(xargs -0 -n 256 du -sb < "$adgod_pw.d" 2>/dev/null)', script)
        self.assertIn('-v sfile="/proc/self/fd/3" -v need="$adgod_pn"', script)
        self.assertIn('done 3<<EOF < "$adgod_pw.m"', script)
        self.assertIn('done 3<<EOF\n', script)
        expected_total = 0
        for i in range(40):
            dest = self.sd / ".adgod-trash" / f"p404_{i}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"z" * (i + 2))
            expected_total += i + 2
            self.index_dir.mkdir(parents=True, exist_ok=True)
            with open(self.index_dir / "index.tsv", "a", encoding="utf-8") as f:
                f.write(record(dest, self.sd / f"orig404_{i}.txt"))
        r = self.run_script(script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"STAT=40|{expected_total}", r.stdout)
        self.assertEqual(r.stdout.count("已永久删除 "), 40)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])
        # awk 失败时：purge 输出回退分支仍用 FD3 here-doc 逐项输出。
        self.index_dir.mkdir(parents=True, exist_ok=True)
        (self.index_dir / "index.tsv").write_text("", encoding="utf-8")
        expected_total = 0
        for i in range(40):
            dest = self.sd / ".adgod-trash" / f"p404b_{i}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"w" * (i + 3))
            expected_total += i + 3
            with open(self.index_dir / "index.tsv", "a", encoding="utf-8") as f:
                f.write(record(dest, self.sd / f"orig404b_{i}.txt"))
        bindir, _log = self._awk_wrapper_conditional("-v outf=")
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn(f"STAT=40|{expected_total}", r2.stdout)
        self.assertEqual(r2.stdout.count("已永久删除 "), 40)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_405_trash_consume_small_index_check_without_wc_process(self):
        # 第 405 轮：回收站恢复/清空小索引阈值判断改为 shell 读至多 32 行，
        # 不再为阈值调用 wc -l 外部进程；小索引恢复全程零 wc 调用且正常恢复。
        import base64
        from test_common import record
        for name in ("trashrestore", "trashempty"):
            script = self.export(name)
            self.assertIn("adgod_cs_ln=0; while [ \"$adgod_cs_ln\" -lt 32 ]; do adgod_cs_x=''; IFS= read -r adgod_cs_x <&3 || [ -n \"$adgod_cs_x\" ] || break; adgod_cs_ln=$((adgod_cs_ln+1)); done; exec 3<&-; [ \"$adgod_cs_ln\" -lt 32 ] || adgod_cs=0;", script)
            self.assertNotIn('wc -l < "$ADGOD_INDEX_FILE"', script)
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        pairs = []
        for i in range(3):
            dest = trash / f"c405-{i}"
            orig = self.sd / f"c405-{i}.txt"
            dest.write_bytes(b"w" * (i + 4))
            pairs.append((dest, orig))
            with open(self.index_dir / "index.tsv", "a", encoding="utf-8") as f:
                f.write(record(dest, orig))
        bindir, log = self.wrappers("wc")
        log.write_text("")
        r = self.run_script(self.export("trashrestore"), bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=3|0", r.stdout)
        for dest, orig in pairs:
            self.assertFalse(dest.exists())
            self.assertTrue(orig.exists())
        wc_calls = [l for l in log.read_text().splitlines() if l.startswith("wc ")]
        self.assertEqual(wc_calls, [])
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_406_cleanup_work_drops_dead_purge_b_entry(self):
        # 第 406 轮：cleanup 清单里的 .work.$$.purge.b 从未被任何路径创建，删除该死项；
        # 其余 purge.d/r/m 与列表/移动组清理名保持不变。
        # 第 414 轮：purge.* 只出现在清空/删除脚本，恢复脚本的 cleanup 不再带 purge 名。
        for name in ("trashrestore", "trashempty"):
            script = self.export(name)
            self.assertNotIn(".work.$$.purge.b", script)
        for keep in (".work.$$.purge.d", ".work.$$.purge.r", ".work.$$.purge.m"):
            self.assertIn(keep, self.export("trashempty"))
            self.assertNotIn(keep, self.export("trashrestore"))
        script = self.export("trashempty")
        self.assertIn('rm -f "$ADGOD_INDEX_DIR/.work.$$.purge.d"', script)


    def test_407_trash_list_streams_worker_status_without_tl_st(self):
        # 第 407 轮：回收站列表快路径不再写 .tl.st 状态文件；worker 状态直接 stdout
        # 管道进状态 awk，awk END 读索引并校验 ns==na 后写 .tl.m；失败仍回退逐条路径。
        import base64
        script = self.export("trashlist")
        self.assertNotIn(".work.$$.tl.st", script)
        self.assertNotIn("$adgod_tl.st", script)
        self.assertIn('adgod "$adgod_tl.d" 2>/dev/null | awk -F"$ADGOD_TAB" -v idx="$ADGOD_INDEX_FILE" ', script)
        self.assertIn("BEGIN{c=0;bad=0;na=0;ni=0} { na++; if($0!=\"0\" && $0!=\"1\")bad=1; if(!bad){ if((getline line < idx)>0){ ni++;", script)
        self.assertIn('if(bad||na!=ni||na<64) exit 1; print c+0', script)
        self.assertNotIn('s[++ns]', script)
        self.assertIn('adgod_dl=$1; shift; exec 7>> "$adgod_dl" || exit 1;', script)
        self.assertNotIn("> &6", script)
        expected = self._trash_list_fixture(70)
        bindir, log = self.wrappers("awk", "base64")
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in r.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(decoded, expected)
        calls = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls if l.startswith("awk ")]), 3, calls)
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -d")), 1, calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_408_emptydir_and_trash1_streams_ignore_sigpipe_on_xargs_early_exit(self):
        # 第 408 轮：emptydir/trash1 目录上爬 worker 的候选循环加 trap '' PIPE 且 printf 失败
        # 用 || : 继续，xargs 早退时不因 SIGPIPE 提前终止第一趟过滤。
        for task, var in (("emptydir", "adgod_ed"), ("trash1", "adgod_td")):
            script = self.export("script", task).replace("'\\''", "'")
            self.assertIn("{ trap '' PIPE; for %s in \"$@\"; do " % var, script)
            self.assertIn("printf '%%s\\000' \"$%s\" || :; done; } | xargs -r -0 -n 256 rmdir -- 2>/dev/null; " % var, script)
            self.assertNotIn("printf '%%s\\000' \"$%s\"; done; } |" % var, script)
        root = self.sd / "a408" / "b" / "c"
        root.mkdir(parents=True)
        r = self.run_script(self.export("script", "emptydir"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=2|0", r.stdout)
        self.assertFalse((self.sd / "a408" / "b").exists())
        self.assertTrue((self.sd / "a408").exists())


    def test_409_purge_counts_metadata_while_writing_without_wc(self):
        # 第 409 轮：容器清空/删除 purge 不再用 wc -l 统计 .purge.m 行数；小索引路径
        # 主循环写入时自增 adgod_pn，大索引快路径由 deleteSecondPass awk 返回 mc。
        import base64
        from test_common import record
        script = self.export("trashempty")
        self.assertNotIn('adgod_line_count "$adgod_pw.m"', script)
        self.assertIn('adgod_keep=0; adgod_pn=$((adgod_pn+1))', script)
        self.assertIn('END { if (nr != need) exit 3; print fi "|" nr "|" mc }', script)
        # 小索引（3 项）：清空全程零 wc 调用，仍正确统计体积与删除并清索引。
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        total = 0
        for i in range(3):
            dest = trash / f"p409_{i}"
            dest.write_bytes(b"q" * (i + 5))
            total += i + 5
            with open(self.index_dir / "index.tsv", "a", encoding="utf-8") as f:
                f.write(record(dest, self.sd / f"orig409_{i}.txt"))
        bindir, log = self.wrappers("wc")
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"STAT=3|{total}", r.stdout)
        self.assertEqual([l for l in log.read_text().splitlines() if l.startswith("wc ")], [])
        self.assertEqual((self.index_dir / "index.tsv").read_text(encoding="utf-8"), "")
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])
        # 大索引（40 项）快路径：awk 返回 mc 用于 du 对齐，统计正确。
        total2 = 0
        for i in range(40):
            dest = trash / f"p409b_{i}"
            dest.write_bytes(b"r" * (i + 2))
            total2 += i + 2
            with open(self.index_dir / "index.tsv", "a", encoding="utf-8") as f:
                f.write(record(dest, self.sd / f"orig409b_{i}.txt"))
        r2 = self.run_script(script)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn(f"STAT=40|{total2}", r2.stdout)
        self.assertEqual(r2.stdout.count("已永久删除 "), 40)
        self.assertEqual((self.index_dir / "index.tsv").read_text(encoding="utf-8"), "")
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_410_trash_selected_dest_batch_drops_dest_raw_temp(self):
        # 第 410 轮：回收站勾选删除去掉 dest.raw 临时文件；base64 -w 4 输出存变量，
        # here-doc 数行后注入 FD5 供逐项拼 dest base64，不再调用 wc -l。
        import base64
        import shlex
        import shutil
        self.write_cfg("config.md", "回收站=1\n")
        self.index_dir.mkdir(parents=True, exist_ok=True)
        (self.index_dir / "index.tsv").write_text("", encoding="utf-8")
        dl = self.sd / "Download" / "sel410"
        dl.mkdir(parents=True)
        dev_paths = []
        for i in range(5):
            (dl / f"f{i}.apk").write_bytes(b"x" * (i + 3))
            dev_paths.append(f"/storage/emulated/0/Download/sel410/f{i}.apk")
        script = self.export("delete", "apkclean", *dev_paths)
        self.assertNotIn("dest.raw", script)
        self.assertIn('adgod_draw=$(base64 -w 4 < "$adgod_din" 2>/dev/null)', script)
        self.assertIn('then exec 5<<EOF', script)
        self.assertNotIn('adgod_line_count "$adgod_draw"', script)
        script = self.sandbox(script)
        for i in range(5):
            old = base64.b64encode(dev_paths[i].encode()).decode()
            new = base64.b64encode(str(dl / f"f{i}.apk").encode()).decode()
            script = script.replace(old, new)
        bindir, log = self.wrappers("wc", "base64", "flock", "date", "mv")
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=5|0", r.stdout)
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 5, records)
        decoded = [tuple(base64.b64decode(x).decode() for x in l.split("\t")[1:3])
                   for l in records]
        self.assertEqual(sorted(orig for _d, orig in decoded),
                         sorted(str(dl / f"f{i}.apk") for i in range(5)))
        self.assertEqual([l for l in log.read_text().splitlines() if l.startswith("wc ")], [])


    def test_411_selected_delete_stats_and_verify_stream_without_temp_or_wc(self):
        # 第 411 轮：非回收站勾选删除去掉 stats.out/rmres 临时文件；xargs 输出存变量，
        # here-doc 数行后注入 FD7；meta 行数写入时自增 adgod_meta_n，全程零 wc 调用。
        import base64
        self.write_cfg("config.md", "回收站=0\n")
        dl = self.sd / "Download" / "sel411"
        dl.mkdir(parents=True)
        dev_paths = []
        total = 0
        for i in range(5):
            size = i + 3
            (dl / f"f{i}.apk").write_bytes(b"m" * size)
            total += size
            dev_paths.append(f"/storage/emulated/0/Download/sel411/f{i}.apk")
        script = self.export("delete", "apkclean", *dev_paths)
        self.assertNotIn("stats.out", script)
        self.assertNotIn("adgod_sout", script)
        self.assertNotIn("rmres", script)
        self.assertIn('adgod_sraw=$(xargs -0 -n 256 stat -c %s -- < "$adgod_sfile" 2>/dev/null)', script)
        self.assertIn('then adgod_meta_n=$((adgod_meta_n+1));', script)
        self.assertIn('adgod_rraw=$(xargs -0 -n 256 sh -c ', script)
        script = self.sandbox(script)
        for i in range(5):
            old = base64.b64encode(dev_paths[i].encode()).decode()
            new = base64.b64encode(str(dl / f"f{i}.apk").encode()).decode()
            script = script.replace(old, new)
        bindir, log = self.wrappers("wc")
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"STAT=5|{total}", r.stdout)
        self.assertEqual(r.stdout.count("已删除 "), 5)
        self.assertEqual(list(dl.iterdir()), [])
        self.assertEqual([l for l in log.read_text().splitlines() if l.startswith("wc ")], [])


    def test_412_restore_validates_fres_count_in_awk_without_wc_and_falls_back(self):
        # 第 412 轮：恢复第二遍 awk 同步校验 fres 行数（need），去掉 adgod_line_count wc；
        # 行数不一致时 awk exit 3，脚本跳过快速提交走慢速逐项回退。
        import shlex
        import shutil
        from test_common import record as _record
        script = self.export("trashrestore")
        for needle in (
            '-v need="$adgod_fast_n"',
            'if (nr != need) exit 3',
            'END { if (nr != need) exit 3; print n "|" failure }',
            'adgod_arc=$?; adgod_awk_ok=0; if [ "$adgod_arc" = 3 ]; then adgod_ftry=0; fi',
            'if [ "$adgod_ftry" = 1 ]; then',
        ):
            self.assertIn(needle, script)
        self.assertNotIn('adgod_line_count() {', script)
        self.assertNotIn('adgod_line_count "$adgod_fres"', script)

        def build(n):
            shutil.rmtree(self.sd, ignore_errors=True)
            self.sd.mkdir(parents=True)
            shutil.rmtree(self.index_dir, ignore_errors=True)
            self.index_dir.mkdir(parents=True)
            trash = self.sd / ".adgod-trash"
            trash.mkdir(parents=True)
            recs = []
            for i in range(n):
                dest = trash / f"w{i}"
                orig = self.sd / f"r412-{i}.txt"
                dest.write_bytes(b"z" * (i + 1))
                recs.append(_record(dest, orig))
            (self.index_dir / "index.tsv").write_text("".join(recs), encoding="utf-8")
            return trash, n

        trash, n = build(40)
        bindir, log = self.wrappers("wc")
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"STAT={n}|0", r.stdout)
        self.assertEqual(r.stdout.count("已恢复 "), n)
        self.assertEqual((self.index_dir / "index.tsv").read_text(), "")
        self.assertEqual(list(trash.iterdir()), [])
        self.assertEqual([l for l in log.read_text().splitlines() if l.startswith("wc ")], [])
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 行数不一致（worker 被跳过未产出状态行）时 exit 3 触发慢速逐项回退，仍能全部恢复。
        trash, n = build(36)
        bindir2, log2 = self.wrappers("xargs")
        xw = bindir2 / "xargs"
        xw.write_text(
            "#!/bin/sh\n"
            f"printf 'xargs %s\\n' \"$*\" >> {shlex.quote(str(log2))}\n"
            "case \"$*\" in *adgod*) exit 0;; esac\n"
            f"exec {shlex.quote(shutil.which('xargs'))} \"$@\"\n"
        )
        xw.chmod(0o755)
        log2.write_text("")
        r = self.run_script(script, bindir2)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"STAT={n}|0", r.stdout)
        self.assertEqual(r.stdout.count("已恢复 "), n)
        self.assertTrue(any("adgod" in l for l in log2.read_text().splitlines()))
        self.assertEqual((self.index_dir / "index.tsv").read_text(), "")
        self.assertEqual(list(trash.iterdir()), [])
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_413_empty_validates_fres_count_in_awk_without_wc_and_falls_back(self):
        # 第 413 轮：删除/清空第二遍 awk 同步校验 fres 行数（need），去掉 adgod_line_count wc；
        # 行数不一致时 exit 3，清空 pw.d 后跳过快速提交走慢速逐项回退，消费脚本不含 line_count 定义。
        import shlex
        import shutil
        from test_common import record as _record
        script = self.export("trashempty")
        for needle in (
            '-v need="$adgod_fp_n"',
            'if (nr != need) exit 3',
            'END { if (nr != need) exit 3; print fi "|" nr "|" mc }',
            'adgod_arc=$?; adgod_awk_ok=0; if [ "$adgod_arc" = 3 ]; then adgod_dtry=0; adgod_del_fast=0; fi',
            ': > "$adgod_pw.d" 2>/dev/null',
        ):
            self.assertIn(needle, script)
        self.assertNotIn('adgod_line_count() {', script)
        self.assertNotIn('adgod_line_count "$adgod_fres"', script)

        def build(n):
            shutil.rmtree(self.sd, ignore_errors=True)
            self.sd.mkdir(parents=True)
            shutil.rmtree(self.index_dir, ignore_errors=True)
            self.index_dir.mkdir(parents=True)
            trash = self.sd / ".adgod-trash"
            trash.mkdir(parents=True)
            recs = []
            total = 0
            for i in range(n):
                dest = trash / f"e{i}"
                orig = self.sd / f"d413-{i}.txt"
                dest.write_bytes(b"q" * (i + 4))
                total += i + 4
                recs.append(_record(dest, orig))
            (self.index_dir / "index.tsv").write_text("".join(recs), encoding="utf-8")
            return trash, n, total

        trash, n, total = build(40)
        bindir, log = self.wrappers("wc")
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"STAT={n}|{total}", r.stdout)
        self.assertEqual(r.stdout.count("已永久删除 "), n)
        self.assertEqual((self.index_dir / "index.tsv").read_text(), "")
        self.assertEqual(list(trash.iterdir()), [])
        self.assertEqual([l for l in log.read_text().splitlines() if l.startswith("wc ")], [])
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 行数不一致（worker 被跳过未产出状态行）时 exit 3 走慢速回退，仍全部删除且体积正确。
        trash, n, total = build(36)
        bindir2, log2 = self.wrappers("xargs")
        xw = bindir2 / "xargs"
        xw.write_text(
            "#!/bin/sh\n"
            f"printf 'xargs %s\\n' \"$*\" >> {shlex.quote(str(log2))}\n"
            "case \"$*\" in *adgod_dfile*) exit 0;; esac\n"
            f"exec {shlex.quote(shutil.which('xargs'))} \"$@\"\n"
        )
        xw.chmod(0o755)
        log2.write_text("")
        r = self.run_script(script, bindir2)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"STAT={n}|{total}", r.stdout)
        self.assertEqual(r.stdout.count("已永久删除 "), n)
        self.assertTrue(any("adgod_dfile" in l for l in log2.read_text().splitlines()))
        self.assertEqual((self.index_dir / "index.tsv").read_text(), "")
        self.assertEqual(list(trash.iterdir()), [])
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_414_cleanup_work_lists_split_between_restore_and_empty(self):
        # 第 414 轮：cleanup_work 的 .work.$$.* 清理名按恢复/清空模式拆分，恢复不带 purge/pout/fradd/fmadd，
        # 清空不带 fout 与分块 glob；同时保留各自实际需要的名字与动态清理能力。
        restore = self.export("trashrestore")
        empty = self.export("trashempty")
        self.assertIn("adgod_cleanup_work() { rm -f", restore)
        self.assertIn("adgod_cleanup_work() { rm -f", empty)
        for name in (".work.$$.chosen", ".work.$$.marks", ".work.$$.ferr",
                     ".work.$$.fres"):
            self.assertIn(name, restore, name)
            self.assertIn(name, empty, name)
        self.assertIn(".work.$$.fb64", restore)
        self.assertIn(".work.$$.fbrc", empty)
        for miss in (".work.$$.fout", ".work.$$.purge.d", ".work.$$.purge.r", ".work.$$.purge.m",
                     ".work.$$.pout", ".work.$$.fradd", ".work.$$.fmadd",
                     ".work.$$.fnext"):
            self.assertNotIn(miss, restore, miss)
        for miss in (".work.$$.fout", ".work.$$.fb64", ".work.$$.fb64.\"*", ".work.$$.fres.\"*",
                     ".work.$$.pout", ".work.$$.fradd", ".work.$$.fmadd", ".work.$$.fnext"):
            self.assertNotIn(miss, empty, miss)
        self.assertNotIn(".work.$$.fout", restore)
        self.assertNotIn(".work.$$.pout", empty)
        # 动态：恢复/清空后索引目录无 .work 残留（含分块文件）。
        (self.sd / ".adgod-trash").mkdir(parents=True, exist_ok=True)
        self.index_dir.mkdir(parents=True, exist_ok=True)
        from test_common import record
        dest = self.sd / ".adgod-trash" / "r414"
        orig = self.sd / "r414.txt"
        dest.write_bytes(b"abc")
        (self.index_dir / "index.tsv").write_text(record(dest, orig), encoding="utf-8")
        r = self.run_script(restore)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(orig.exists())
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])
        dest2 = self.sd / ".adgod-trash" / "e414"
        dest2.write_bytes(b"defg")
        (self.index_dir / "index.tsv").write_text(record(dest2, self.sd / "e414.txt"), encoding="utf-8")
        r2 = self.run_script(empty)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertFalse(dest2.exists())
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_415_second_pass_writes_direct_to_open_fds_without_next_purge_temp(self):
        # 第 415 轮：恢复/清空第二遍 awk 直接写已打开的 next/purge FD，
        # 去掉 .fnext/.fradd/.fmadd 临时文件；awk 中途失败时先截断目标文件再走回退。
        restore = self.export("trashrestore")
        empty = self.export("trashempty")
        for script in (restore, empty):
            self.assertIn('-v nextf="/proc/$$/fd/8"', script)
            for miss in (".work.$$.fnext", ".work.$$.fradd", ".work.$$.fmadd"):
                self.assertNotIn(miss, script, miss)
        self.assertIn('-v radd="/proc/$$/fd/7"', empty)
        self.assertIn('-v madd="/proc/$$/fd/4"', empty)
        self.assertIn(': > "$adgod_next" 2>/dev/null', restore)
        self.assertIn(': > "$adgod_pw.r" 2>/dev/null', empty)

        from test_common import record as _record
        import os, shlex, shutil, stat

        def build():
            shutil.rmtree(self.sd, ignore_errors=True)
            self.sd.mkdir(parents=True)
            shutil.rmtree(self.index_dir, ignore_errors=True)
            self.index_dir.mkdir(parents=True)
            trash = self.sd / ".adgod-trash"
            trash.mkdir(parents=True)
            records = []
            for i in range(40):
                dest = trash / f"obj{i}"
                dest.write_bytes(b"x" * (i + 1))
                records.append(_record(dest, self.sd / f"f{i}.txt"))
            (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
            return records

        # 先跑正常 40 项：恢复全部成功且无 .work 残留；再清空全部删除且无残留。
        build()
        r = self.run_script(restore)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[-2:], ["处理 40 项", "STAT=40|0"])
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])
        build()
        r2 = self.run_script(empty)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(r2.stdout.splitlines()[-2:], ["处理 40 项", "STAT=40|820"])
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 模拟第二遍 awk 完整写完后返回失败：必须截断 next/purge 再回退，结果不重复、不丢项。
        bindir, log = self._awk_wrapper_conditional()
        real_awk = shutil.which("awk")
        wrapper = bindir / "awk"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"case \"$*\" in *\"-v fres=\"*) {shlex.quote(real_awk)} \"$@\"; exit 1;; esac\n"
            f"exec {shlex.quote(real_awk)} \"$@\"\n"
        )
        wrapper.chmod(0o755)

        records = build()
        r3 = self.run_script(restore, bindir)
        self.assertEqual(r3.returncode, 0, r3.stderr)
        out3 = r3.stdout.splitlines()
        self.assertEqual(out3.count("处理 40 项"), 1, out3)
        self.assertEqual(out3[-2:], ["处理 40 项", "STAT=40|0"], out3)
        self.assertEqual(len([l for l in out3 if l.startswith("已恢复 ")]), 40, out3)
        self.assertEqual((self.index_dir / "index.tsv").read_text(encoding="utf-8"), "")
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        records = build()
        r4 = self.run_script(empty, bindir)
        self.assertEqual(r4.returncode, 0, r4.stderr)
        out4 = r4.stdout.splitlines()
        self.assertEqual(len([l for l in out4 if l.startswith("已永久删除 ")]), 40, out4)
        self.assertEqual([l for l in out4 if l.startswith("STAT=")], ["STAT=40|820"], out4)
        self.assertEqual((self.index_dir / "index.tsv").read_text(encoding="utf-8"), "")
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_416_trash_list_meta_via_shell_var_and_fd3_without_tl_m(self):
        # 第 416 轮：回收站列表元数据改存 shell 变量，格式 awk/壳回退经 FD3 heredoc 读取，
        # 彻底去掉 .tl.m 临时文件（快路径/小索引回退/awk 失败回退）。
        import base64
        import shlex
        import shutil
        script = self.export("trashlist")
        self.assertNotIn(".work.$$.tl.m", script)
        self.assertNotIn('$adgod_tl.m', script)
        self.assertIn("adgod_tl_meta=''", script)
        self.assertIn('adgod_tl_fmt() { awk -F"$ADGOD_TAB" -v nrec="$1" -v mf="/proc/self/fd/3"', script)
        self.assertIn('adgod_tl_fmt "$adgod_tn" 3<<EOF', script)
        self.assertIn('done; exec 4<&-; } 3<<EOF', script)

        # 70 项快路径 + 2 项小索引回退：都输出正确且无 .work 残留。
        for count in (70, 2):
            import shutil as _sh
            _sh.rmtree(self.sd, ignore_errors=True)
            self.sd.mkdir(parents=True)
            _sh.rmtree(self.index_dir, ignore_errors=True)
            expected = self._trash_list_fixture(count)
            r = self.run_script(script)
            self.assertEqual(r.returncode, 0, r.stderr)
            decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                       for l in r.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
            self.assertEqual(decoded, expected, count)
            self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [], count)

        # 仅让格式 awk 失败：壳回退路径经 FD3 读 meta + FD4 读大小流，仍正确输出全部项。
        import shutil as _sh
        _sh.rmtree(self.sd, ignore_errors=True)
        self.sd.mkdir(parents=True)
        _sh.rmtree(self.index_dir, ignore_errors=True)
        expected = self._trash_list_fixture(70)
        bindir, log = self.wrappers("awk")
        real_awk = shutil.which("awk")
        wrapper = bindir / "awk"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"case \"$*\" in *\"-v nrec=\"*) exit 1;; esac\n"
            f"exec {shlex.quote(real_awk)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        decoded2 = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                    for l in r2.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(decoded2, expected)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_417_dupscan_hash_worker_uses_var_heredoc_without_hout_temp(self):
        # 第 417 轮：dupscan 哈希 worker 去掉 .hout 临时文件，xargs sha256sum 输出存变量，
        # 校验与回填都经 FD4 here-doc；xargs 失败时仍回退逐文件 sha256sum 口径。
        import shlex
        import shutil
        report = self.export("script", "dupscan")
        scan = self.export("scanlist", "dupscan")
        for script in (report, scan):
            self.assertNotIn(".hout.", script)
            self.assertNotIn("adgod_hout", script)
            self.assertNotIn(".hlst.", script)
            self.assertNotIn(".hmk.", script)
            self.assertNotIn('set -- "$@" "$f"', script)
            self.assertIn('} | xargs -0 -n 256 sha256sum -- 2>/dev/null', script)
            self.assertIn('done <<EOF\n$adgod_hraw\nEOF\n', script)
            self.assertIn('} 4<<EOF\n$adgod_hraw\nEOF\n', script)

        data = b"R" * 1_200_000
        dups = []
        for i in range(5):
            p = self.sd / f"dup417{i}.bin"
            p.write_bytes(data)
            dups.append(p)
        (self.sd / "uniq417.bin").write_bytes(b"S" * 1_300_000)
        r = self.run_script(report)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=4|4800000", r.stdout)
        self.assertIn(str(dups[0]), r.stdout)

        # 批量 sha256sum 失败（带参数调用）时逐文件 sha256sum 回退仍检出重复。
        bindir, log = self.wrappers("sha256sum")
        real = shutil.which("sha256sum")
        wrapper = bindir / "sha256sum"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'sha256sum %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "if [ \"$#\" -gt 0 ]; then exit 1; fi\n"
            f"exec {shlex.quote(real)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        r2 = self.run_script(report, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("STAT=4|4800000", r2.stdout)
        calls = [l for l in log.read_text().splitlines() if l.startswith("sha256sum ")]
        self.assertTrue(any(l != "sha256sum " for l in calls), calls)
        sres = self.run_script(scan)
        self.assertEqual(sres.returncode, 0, sres.stderr)
        self.assertIn("ADGOD_SCAN_DONE", sres.stdout)

    def test_430_dupscan_streams_selected_paths_without_list_temp_or_shell_arg_growth(self):
        import shlex
        script = self.export("script", "dupscan")
        self.assertNotIn(".hlst.", script)
        self.assertNotIn(".hmk.", script)
        self.assertNotIn('set -- "$@" "$f"', script)
        self.assertIn('} | xargs -0 -n 256 sha256sum -- 2>/dev/null', script)

        # Force each shard past one xargs batch without allocating file contents;
        # the hash wrapper keeps this focused on path batching and alignment.
        count = 1032
        for i in range(count):
            with (self.sd / f"round430-{i:04d}.bin").open("wb") as fh:
                fh.truncate(1_100_000)
        bindir, log = self.wrappers("sha256sum")
        wrapper = bindir / "sha256sum"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$#\" >> {shlex.quote(str(log))}\n"
            "shift\n"
            "for f do printf '0000000000000000000000000000000000000000000000000000000000000000  %s\\n' \"$f\"; done\n"
        )
        wrapper.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1031|1134100000", result.stdout)
        calls = [int(value) for value in log.read_text().splitlines()]
        self.assertEqual(len(calls), 8, calls)
        self.assertTrue(all(value <= 257 for value in calls), calls)
        self.assertEqual(sum(value - 1 for value in calls), count, calls)


    def test_418_rm_list_delete_stats_via_var_heredoc_without_sz_temp(self):
        # 第 418 轮：rm_list 删除路径批量 stat 输出存 shell 变量，计数与 FD3 消费都经
        # here-doc 注入，去掉 sz.$$ 临时文件；批量 stat 失败仍回退逐文件 stat 口径。
        import shlex
        import shutil
        self.write_cfg("config.md", "回收站=0\n")
        script = self.export("script", "trash1")
        self.assertNotIn("sz.$$", script)
        self.assertNotIn("$adgod_sf", script)
        self.assertNotIn("adgod_sf=", script)
        self.assertIn('adgod_sraw=$(stat -c %s -- "$@" 2>/dev/null)', script)
        self.assertIn("exec 3<<EOF\n$adgod_sraw\nEOF\n", script)
        self.assertIn('adgod_meta=$(exec 6>&1;', script)
        self.assertNotIn('meta.$$', script)
        thumb = self.sd / ".thumbnails"
        thumb.mkdir()
        payload = 0
        for i in range(6):
            (thumb / f"r418-{i}.tmp").write_bytes(b"z" * (i + 3))
            payload += i + 3
        r = self.run_script(script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"STAT=6|{payload}", r.stdout)
        self.assertEqual(list(thumb.iterdir()), [])
        shutil.rmtree(thumb)
        thumb.mkdir()
        payload2 = 0
        for i in range(4):
            (thumb / f"q{i}.tmp").write_bytes(b"w" * (i + 2))
            payload2 += i + 2
        bindir, log = self.wrappers("stat")
        real_stat = shutil.which("stat")
        wrapper = bindir / "stat"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'stat %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \" $* \" in *\" -- \"*) exit 1;; esac\n"
            f"exec {shlex.quote(real_stat)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn(f"STAT=4|{payload2}", r2.stdout)
        self.assertEqual(list(thumb.iterdir()), [])
        calls = [l for l in log.read_text().splitlines() if l.startswith("stat ")]
        self.assertTrue(any(" -- " in l for l in calls), calls)
        self.assertGreaterEqual(len(calls), 5, calls)


    def test_419_sjk_streams_find_into_worker_without_db_temp_or_tr_wc(self):
        # 第 419 轮：sjk 执行版不再写 $T/db 临时清单，也不调用 adgod_countv 的 tr/wc；
        # find -print0 直通 xargs shell worker，worker 在结果文件第二字段记录扫描总数，
        # 收尾 shell read 一次累计成功数与扫描数（失败项仍计入扫描总数）。
        import shlex
        for base, names in ((self.user0, ("a.db", "b.sqlite")),
                            (self.user_de, ("c.db",))):
            d = base / "com.example.r419" / "files" / "databases"
            d.mkdir(parents=True)
            for name in names:
                (d / name).write_bytes(b"SQLite format 3\x00" + b"x" * 8)
        script = self.export("script", "sjk")
        self.assertNotIn("$T/db", script)
        self.assertNotIn("adgod_countv", script)
        self.assertNotIn("adgod_sum_count", script)
        self.assertIn('| ADGOD_RM_TMP="$T" xargs -0 -n 256 sh -c ', script)
        self.assertIn("adgod_nt=$#", script)
        view = script.replace("'\\''", "'")
        self.assertIn('printf \'%s %s\\n\' "$adgod_dok" "$adgod_nt";', view)
        self.assertIn('printf \'PARTIAL=%s|0\\n\' "$adgod_dok" >&3;', view)
        self.assertIn("exec 3>&1; adgod_dout=$(if [ -n \"$adgod_bases\" ]; then ", script)
        self.assertNotIn("cnt.$$", script)
        bindir, log = self.wrappers("find", "timeout", "tr", "wc")
        sqlite = bindir / "sqlite3"
        sqlite.write_text(
            "#!/bin/sh\n"
            f"printf 'sqlite3 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \"$1\" in *b.sqlite) exit 1;; esac\n"
            "exit 0\n"
        )
        sqlite.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("扫描 3 个库, 优化成功 2 个", r.stdout)
        self.assertIn("STAT=2|0", r.stdout)
        calls = log.read_text().splitlines()
        self.assertEqual(len([l for l in calls if l.startswith("find ")]), 1, calls)
        self.assertEqual(len([l for l in calls if l.startswith("timeout ")]), 1, calls)
        self.assertEqual(len([l for l in calls if l.startswith("sqlite3 ")]), 3, calls)
        self.assertEqual([l for l in calls if l.startswith("tr ")], [], calls)
        self.assertEqual([l for l in calls if l.startswith("wc ")], [], calls)
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])


    def test_420_apkclean_and_thumbclean_stream_find_into_rm_list_stdin_without_l_temp(self):
        # 第 420 轮：adgod_rm_list 支持 "-" 从 stdin 流式读取候选并带 xargs -r（空流不启动 worker）；
        # apkclean/thumbclean 的 find 直接管道入 adgod_rm_list -，去掉 L 清单临时文件。
        apk = self.export("script", "apkclean")
        thumb = self.export("script", "thumbclean")
        for name, script in (("apkclean", apk), ("thumbclean", thumb)):
            self.assertNotIn('L="$T/lst"', script, name)
            self.assertNotIn(': > "$L"', script, name)
            self.assertNotIn('> "$L"', script, name)
            self.assertIn('| adgod_rm_list - "$R"; ', script, name)
            self.assertIn("if [ \"$adgod_l\" = - ]; then adgod_xr='-r'; exec 3<&0 || return 0;", script, name)
            self.assertIn("xargs $adgod_xr -0 -n 256", script, name)
            self.assertIn('R="$T/res"; : > "$R"; ', script, name)

        # 空候选：xargs -r 不启动 sh worker，无临时残留。
        bindir, log = self.wrappers("sh", "find")
        r0 = self.run_script(apk, bindir)
        self.assertEqual(r0.returncode, 0, r0.stderr)
        self.assertIn("STAT=0|0", r0.stdout)
        self.assertFalse(log.exists() and any(l.startswith("sh ") for l in log.read_text().splitlines()))

        download = self.sd / "Download"
        download.mkdir(parents=True)
        total = 0
        files = []
        for i in range(3):
            p = download / f"a420-{i}.apk"
            p.write_bytes(b"a" * (i + 4))
            total += i + 4
            files.append(p)
        r = self.run_script(apk)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"STAT=3|{total}", r.stdout)
        # apkclean 通用入口为可勾选任务的统计模式，只计数不删除（原有口径）。
        for p in files:
            self.assertTrue(p.exists(), p)
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])

        # thumbclean 执行版：静态缩略图 + 缓存目录两路 find 都流式进入 rm_list 并实际删除。
        thumbs = self.sd / ".thumbnails"
        thumbs.mkdir(parents=True)
        tfile = thumbs / "t420"
        tfile.write_bytes(b"t" * 7)
        cache = self.sd / "Android" / "data" / "com.r420" / "image_manager_disk_cache"
        cache.mkdir(parents=True)
        cfile = cache / "c420"
        cfile.write_bytes(b"c" * 5)
        rt = self.run_script(thumb)
        self.assertEqual(rt.returncode, 0, rt.stderr)
        self.assertIn("STAT=2|12", rt.stdout)
        self.assertFalse(tfile.exists())
        self.assertFalse(cfile.exists())
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])


    def test_421_logcat_and_system_stream_find_into_rm_list_stdin_without_l_temp(self):
        # 第 421 轮：logcat/system 的单次 find 直通 adgod_rm_list -（stdin 模式），
        # 去掉 L 临时清单；空候选 xargs -r 不启动 worker，计数/删除口径不变。
        for name in ("logcat", "system"):
            script = self.export("script", name)
            self.assertNotIn('L="$T/lst"', script, name)
            self.assertNotIn(': > "$L"', script, name)
            self.assertNotIn('>> "$L"', script, name)
            self.assertNotIn('> "$L"', script, name)
            self.assertIn('| adgod_rm_list - "$R"; ', script, name)
            self.assertIn("if [ \"$adgod_l\" = - ]; then adgod_xr='-r'; exec 3<&0 || return 0;", script, name)
            self.assertIn('R="$T/res"; : > "$R"; ', script, name)

        import os
        import time
        old = time.time() - 2 * 86400
        tomb = self.data / "tombstones"
        tomb.mkdir(parents=True, exist_ok=True)
        f1 = tomb / "old421.log"
        f1.write_bytes(b"a" * 7)
        os.utime(f1, (old, old))
        anr = self.data / "anr"
        anr.mkdir(parents=True, exist_ok=True)
        f2 = anr / "old421.tmp"
        f2.write_bytes(b"b" * 5)
        os.utime(f2, (old, old))
        bindir, log = self.wrappers("sh")
        r = self.run_script(self.export("script", "system"), bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=2|12", r.stdout)
        self.assertFalse(f1.exists())
        self.assertFalse(f2.exists())
        self.assertTrue(any(l.startswith("sh ") for l in log.read_text().splitlines()))
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])
        # 空候选：stdin 模式 xargs -r 不启动 sh worker。
        log.write_text("")
        r2 = self.run_script(self.export("script", "system"), bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("STAT=0|0", r2.stdout)
        self.assertEqual([l for l in log.read_text().splitlines() if l.startswith("sh ")], [])
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])


    def test_422_app_wx_qq_stream_find_into_rm_list_stdin_without_l_temp(self):
        # 第 422 轮：app/wx/qq 的 find 输出合组直通 adgod_rm_list -（stdin 模式），去掉 L 临时清单。
        for name in ("app", "wx", "qq"):
            script = self.export("script", name)
            self.assertNotIn('L="$T/lst"', script, name)
            self.assertNotIn(': > "$L"', script, name)
            self.assertNotIn('>> "$L"', script, name)
            self.assertIn('| adgod_rm_list - "$R"; ', script, name)
            self.assertIn("if [ \"$adgod_l\" = - ]; then adgod_xr='-r'; exec 3<&0 || return 0;", script, name)
            self.assertIn('R="$T/res"; : > "$R"; ', script, name)

        bindir, log = self.wrappers("find", "sh")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.a.app\r\n'\n")
        pm.chmod(0o755)
        # app 空候选：xargs -r 不启动 sh worker，STAT=0。
        r0 = self.run_script(self.export("script", "app"), bindir)
        self.assertEqual(r0.returncode, 0, r0.stderr)
        self.assertIn("STAT=0|0", r0.stdout)
        self.assertFalse(log.exists() and any(l.startswith("sh ") for l in log.read_text().splitlines()))
        # app 有缓存文件：跨 base 合组管道统计并删除。
        cache = self.user0 / "com.a.app" / "cache"
        cache.mkdir(parents=True)
        (cache / "f1").write_bytes(b"a" * 6)
        log.write_text("")
        r1 = self.run_script(self.export("script", "app"), bindir)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertIn("STAT=1|6", r1.stdout)
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])

        # wx：普通包缓存 + MicroMsg 特殊子树两路 find 合组流式删除。
        wx_cache = self.sd / "Android" / "data" / "com.tencent.mm" / "cache"
        wx_cache.mkdir(parents=True)
        (wx_cache / "w1").write_bytes(b"w" * 3)
        mm = self.sd / "tencent" / "MicroMsg" / "u" / "cache"
        mm.mkdir(parents=True)
        (mm / "img").write_bytes(b"i" * 4)
        r2 = self.run_script(self.export("script", "wx"), bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("STAT=2|7", r2.stdout)
        self.assertFalse((wx_cache / "w1").exists())
        self.assertFalse((mm / "img").exists())
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])


    def test_423_video_streams_each_root_find_into_rm_list_stdin_without_l_temp(self):
        # 第 423 轮：短视频缓存每个根的 find 直通 adgod_rm_list -（stdin 模式），
        # 去掉 L 临时清单；progress_flush 在 stdin 模式不再重置/创建 L。
        script = self.export("script", "dy")
        self.assertNotIn('L="$T/lst"', script)
        self.assertNotIn(': > "$L"', script)
        self.assertNotIn('>> "$L"', script)
        self.assertIn('-type f -print0 2>/dev/null | adgod_rm_list - "$R"; adgod_progress_flush; ', script)
        self.assertIn("if [ \"$adgod_l\" = - ]; then adgod_xr='-r'; exec 3<&0 || return 0;", script)
        self.assertIn('R="$T/res"; : > "$R"; ', script)
        self.assertNotIn('adgod_scan_flush', script)
        self.assertNotIn('adgod_lst', script)

        pkg = "com.ss.android.ugc.aweme"
        ext = self.sd / "Android" / "data" / pkg / "cache"
        ext.mkdir(parents=True)
        (ext / "v1").write_bytes(b"1" * 10)
        (self.user0 / pkg / "cache").mkdir(parents=True)
        (self.user0 / pkg / "cache" / "v2").write_bytes(b"2" * 20)
        bindir, log = self.wrappers("find", "sh")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=2|30", r.stdout)
        partials = sum(int(l.split("=", 1)[1].split("|")[0])
                       for l in r.stdout.splitlines() if l.startswith("PARTIAL="))
        self.assertEqual(partials, 2)
        self.assertFalse((ext / "v1").exists())
        self.assertFalse((self.user0 / pkg / "cache" / "v2").exists())
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])


    def test_424_scan_and_logfiles_stream_batches_into_rm_list_stdin_without_l_temp(self):
        # 第 424 轮：scan/logfiles 每批 find 直通 adgod_rm_list -（stdin 模式），
        # 去掉 L 清单与 scan_flush 中转；progress_flush 只结算 R 不创建 L。
        for name in ("scan", "logfiles"):
            script = self.export("script", name)
            self.assertNotIn('L="$T/lst"', script, name)
            self.assertNotIn(': > "$L"', script, name)
            self.assertNotIn('>> "$L"', script, name)
            self.assertIn('2>/dev/null | adgod_rm_list - "$R"; adgod_progress_flush; ', script, name)
            self.assertIn("if [ \"$adgod_l\" = - ]; then adgod_xr='-r'; exec 3<&0 || return 0;", script, name)
            self.assertIn('R="$T/res"; : > "$R"; ', script, name)
            self.assertNotIn('adgod_scan_flush', script, name)

        import os
        import time
        old = time.time() - 9 * 86400
        # scan：公共 .cache 与 Android/data cache 各 1 个 .tmp，流式删除 STAT=2|100。
        (self.sd / ".cache").mkdir(parents=True, exist_ok=True)
        (self.sd / ".cache" / "a.tmp").write_bytes(b"a" * 30)
        cache = self.sd / "Android" / "data" / "com.a" / "cache"
        cache.mkdir(parents=True, exist_ok=True)
        (cache / "b.tmp").write_bytes(b"b" * 70)
        bindir, log = self.wrappers("find", "sh")
        r = self.run_script(self.export("script", "scan"), bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=2|100", r.stdout)
        self.assertFalse((self.sd / ".cache" / "a.tmp").exists())
        self.assertFalse((cache / "b.tmp").exists())
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])

        # logfiles 通用入口只预估（勾选后才删）：Download 7 天前 .log 与 cache 7 天前 .tmp
        # 流式进入 rm_list 统计 STAT=2|50，文件保留，无临时残留。
        dl = self.sd / "Download"
        dl.mkdir(parents=True, exist_ok=True)
        f1 = dl / "old.log"
        f1.write_bytes(b"x" * 20)
        os.utime(f1, (old, old))
        f2 = cache / "old.tmp"
        f2.write_bytes(b"y" * 30)
        os.utime(f2, (old, old))
        r2 = self.run_script(self.export("script", "logfiles"), bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("STAT=2|50", r2.stdout)
        self.assertTrue(f1.exists())
        self.assertTrue(f2.exists())
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])


    def test_425_empty_streams_file_batches_into_rm_list_stdin_without_l_temp(self):
        # 第 425 轮：empty 文件阶段每批 find 直通 adgod_rm_list -（stdin 模式），
        # 去掉 L 清单；空目录阶段继续使用 L2 与 rmdir_list。
        script = self.export("script", "empty")
        self.assertNotIn('L="$T/lst"', script)
        self.assertNotIn(': > "$L"', script)
        self.assertNotIn('>> "$L"', script)
        self.assertIn('L2="$T/lst2"; ', script)
        self.assertIn('2>/dev/null | adgod_rm_list - "$R"; ', script)
        self.assertIn("if [ \"$adgod_l\" = - ]; then adgod_xr='-r'; exec 3<&0 || return 0;", script)
        self.assertNotIn('adgod_rm_list "$L" "$R";', script)

        common = self.sd / ".cache"
        (common / "sub").mkdir(parents=True)
        e1 = common / "e.tmp"
        e1.write_bytes(b"")
        cache = self.sd / "Android" / "data" / "com.t425" / "cache"
        (cache / "csub").mkdir(parents=True)
        e2 = cache / "c.tmp"
        e2.write_bytes(b"")
        keep = cache / "keep.bin"
        keep.write_bytes(b"k")
        bindir, log = self.wrappers("find", "sh")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=4|0", r.stdout)
        self.assertFalse(e1.exists())
        self.assertFalse(e2.exists())
        self.assertFalse((common / "sub").exists())
        self.assertFalse((cache / "csub").exists())
        self.assertTrue(keep.exists())
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])
        # 空文件阶段只调用一次 rm_list stdin 管道；无 .adgod.* 残留。
        self.assertEqual(script.count('| adgod_rm_list - "$R"'), 2)


    def test_426_trash1_streams_junk_finds_into_rm_list_stdin_without_l_temp(self):
        # 第 426 轮：规则垃圾清理文件阶段两次 find 合组直通 adgod_rm_list -（stdin 模式），
        # 需要去重时管道经 LC_ALL=C sort -z -u 流式去重；不再创建 L，空目录阶段仍用 L2。
        script = self.export("script", "trash1")
        self.assertNotIn('L="$T/lst"', script)
        self.assertNotIn(': > "$L"', script)
        self.assertNotIn('>> "$L"', script)
        self.assertNotIn('adgod_rm_list "$L" "$R";', script)
        self.assertIn('{ adgod_timeout 20 find ', script)
        self.assertIn('} | adgod_rm_list - "$R"; ', script)
        self.assertIn("if [ \"$adgod_l\" = - ]; then adgod_xr='-r'; exec 3<&0 || return 0;", script)
        self.assertIn('R="$T/res"; L2="$T/lst2"; : > "$R"; ', script)
        # 无重叠配置仍不启用 sort 去重；有嵌套黑名单则流式 sort 去重（文件 + 空目录两处）。
        self.assertNotIn("sort -z -u", script)
        self.write_cfg("blacklist.md",
                       "/storage/emulated/0/custom\n"
                       "/storage/emulated/0/custom/sub\n")
        dedupe = self.export("script", "trash1")
        self.assertEqual(dedupe.count("LC_ALL=C sort -z -u"), 2)
        self.assertIn("2>/dev/null; } | LC_ALL=C sort -z -u | adgod_rm_list - \"$R\"; ", dedupe)
        custom = self.sd / "custom"
        (custom / "sub").mkdir(parents=True)
        (custom / ".nomedia").write_bytes(b"")
        (custom / "a").write_bytes(b"a" * 3)
        (custom / "sub" / ".nomedia").write_bytes(b"")
        (custom / "sub" / "b").write_bytes(b"b" * 4)
        bindir, log = self.wrappers("sort", "sh")
        r = self.run_script(dedupe, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=2|7", r.stdout)
        self.assertFalse((custom / "a").exists())
        self.assertFalse((custom / "sub" / "b").exists())
        self.assertTrue((custom / ".nomedia").exists())
        self.assertTrue((custom / "sub" / ".nomedia").exists())
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])
        self.assertTrue(any(l.startswith("sort ") and "-z" in l for l in log.read_text().splitlines()))


    def test_427_sjk_streams_worker_counts_without_cnt_temp(self):
        # 第 427 轮：sjk 去掉 $T/cnt.$$ 计数文件；worker 计数行走 stdout 被命令替换捕获，
        # PARTIAL 走继承 FD3 实时输出；收尾 here-doc 读计数行累计成功数与扫描数。
        script = self.export("script", "sjk")
        self.assertNotIn("cnt.$$", script)
        self.assertNotIn("ADGOD_RM_RES", script)
        self.assertIn("exec 3>&1; adgod_dout=$(if [ -n \"$adgod_bases\" ]; then ", script)
        self.assertIn("exec 3>&-; ok=0; total=0; while read -r adgod_x adgod_y; do ", script)
        view = script.replace("'\\''", "'")
        self.assertIn("printf '%s %s\\n' \"$adgod_dok\" \"$adgod_nt\"; fi; ", view)
        self.assertIn("printf 'PARTIAL=%s|0\\n' \"$adgod_dok\" >&3; fi", view)

        for base, names in ((self.user0, ("a.db", "b.sqlite")), (self.user_de, ("c.db",))):
            d = base / "com.example.r427" / "files" / "databases"
            d.mkdir(parents=True)
            for name in names:
                (d / name).write_bytes(b"SQLite format 3\x00" + b"x" * 8)
        bindir, log = self.wrappers("xargs")
        sq = bindir / "sqlite3"
        sq.write_text("#!/bin/sh\ncase \"$1\" in *b.sqlite) exit 1;; esac\nexit 0\n")
        sq.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("扫描 3 个库, 优化成功 2 个", r.stdout)
        self.assertIn("STAT=2|0", r.stdout)
        self.assertIn("PARTIAL=2|0", r.stdout)
        self.assertEqual([p.name for p in self.restricted.glob("cnt*")], [])
        self.assertEqual([p.name for p in self.restricted.glob(".adgod.*")], [])
        # 预算过期：worker 不调用 sqlite3，空计数命令替换仍输出 STAT=0|0。
        self.write_cfg("config.md", "回收站=0\n")
        bindir2, _ = self._incrementing_date_wrapper(start=1000, step=250)
        sq2 = bindir2 / "sqlite3"
        sq2.write_text("#!/bin/sh\nexit 0\n")
        sq2.chmod(0o755)
        r2 = self.run_script(script, bindir2)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("STAT=0|0", r2.stdout)


    def test_428_rmdir_and_mv_lists_stream_worker_counts_without_cnt_temp(self):
        # 第 428 轮：rmdir_list / mv_list 去掉 $T/cnt.$$ 计数文件与 adgod_sum_count；
        # worker 计数行走 stdout 由命令替换捕获，PARTIAL 走继承 FD8 实时输出；
        # rmdir 执行 worker 的管道早退回退计数经 FD6 回到 stdout 捕获流。
        empty = self.export("script", "empty")
        for script in (empty, self.export("estimate", "empty"), self.export("estimate", "trash1")):
            self.assertNotIn("cnt.$$", script)
            self.assertNotIn("adgod_sum_count", script)
            self.assertIn("exec 8>&1; adgod_rdc_out=$(ADGOD_RM_TMP=\"$T\" xargs -0 -n 256 sh -c", script)
            self.assertIn("adgod_rdc_sum=$((adgod_rdc_sum+adgod_rdc_x))", script)
        view = empty.replace("'\\''", "'")
        self.assertIn('printf \'PARTIAL=%s|0\\n\' "$adgod_rdn" >&8;', view)
        self.assertIn("exec 6>&1; adgod_rdn=0;", view)
        self.assertIn("rmdir \"$d\" 2>/dev/null && printf '1\\n' >&6 2>/dev/null;", view)
        # 只有文件删除 worker（rm_list）仍写 $R 统计文件；rmdir/mv 的计数不再落盘。
        rmdir_part = view.split("adgod_rmdir_list() {", 1)[1].split("adgod_mv_list() {", 1)[0]
        self.assertNotIn('$ADGOD_RM_RES', rmdir_part)

        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src|/storage/emulated/0/Download/dst\n")
        guilei = self.export("script", "guilei")
        self.assertNotIn("cnt.$$", guilei)
        self.assertNotIn("adgod_sum_count", guilei)
        self.assertNotIn("ADGOD_RM_RES", guilei)
        self.assertIn("exec 8>&1; adgod_mvc_out=$(ADGOD_RM_TMP=\"$T\" xargs -0 -n 256 sh -c", guilei)
        self.assertIn("adgod_mvc_sum=$((adgod_mvc_sum+adgod_mvc_x))", guilei)
        self.assertIn('printf \'PARTIAL=%s|0\\n\' "$adgod_mc" >&8;', guilei.replace("'\\''", "'"))

        # 动态：empty 260 个空目录跨两个 256 批次，计数行合并为 STAT=260|0。
        scan_root = self.restricted
        cache = scan_root / ".cache"
        cache.mkdir(parents=True)
        for i in range(260):
            (cache / f"d{i:03d}").mkdir()
        bindir, _log = self.wrappers("xargs")
        r = self.run_script(empty, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("STAT=260|0", r.stdout)
        partial = [int(x.split("=")[1].split("|")[0]) for x in r.stdout.splitlines()
                   if x.startswith("PARTIAL=")]
        self.assertEqual(len(partial), 2, partial)
        self.assertEqual(sum(partial), 260)
        self.assertEqual([p.name for p in scan_root.glob(".adgod.*")], [])
        self.assertEqual([p.name for p in scan_root.glob("cnt*")], [])

        # 动态：guilei 260 个文件跨两个 256 批次，计数行合并为 STAT=260|0。
        src = self.sd / "Download" / "src"
        dst = self.sd / "Download" / "dst"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        for i in range(260):
            (src / f"f{i:03d}.txt").write_text("x")
        r2 = self.run_script(guilei, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("STAT=260|0", r2.stdout)
        partial2 = [int(x.split("=")[1].split("|")[0]) for x in r2.stdout.splitlines()
                    if x.startswith("PARTIAL=")]
        self.assertEqual(len(partial2), 2, partial2)
        self.assertEqual(sum(partial2), 260)
        self.assertEqual(list(src.iterdir()), [])
        self.assertEqual(len(list(dst.iterdir())), 260)
        self.assertEqual([p.name for p in scan_root.glob(".adgod.*")], [])
        self.assertEqual([p.name for p in scan_root.glob("cnt*")], [])


    def test_429_rm_list_captures_numeric_metadata_without_meta_temp(self):
        import shlex
        import shutil
        self.write_cfg("config.md", "回收站=0\n")
        script = self.export("script", "trash1")
        view = script.replace("'\\''", "'")
        self.assertIn('adgod_meta=$(exec 6>&1;', script)
        self.assertIn('printf \'%s %s\\n\' "$adgod_idx" "$adgod_sz" >&6', view)
        self.assertIn('printf \'%s\\0\' "$f" 2>/dev/null || :;', view)
        self.assertIn("printf 'S %s %s\\n' \"$adgod_pc\" \"$adgod_pb\" >&6", view)
        self.assertIn('if [ "$adgod_sumok" = 1 ]; then adgod_on=$((adgod_on+adgod_scount)); adgod_ob=$((adgod_ob+adgod_sbytes));', view)
        self.assertIn('exec 4<<EOF\n$adgod_meta\nEOF', script)
        self.assertNotIn('meta.$$', script)
        self.assertNotIn('adgod_mf=', script)

        thumb = self.sd / ".thumbnails"
        thumb.mkdir()
        for i in range(260):
            (thumb / f"r429-{i:03}.tmp").write_bytes(b"x")
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=260|260", result.stdout)
        partial = [int(line.split("=")[1].split("|")[0]) for line in result.stdout.splitlines()
                   if line.startswith("PARTIAL=")]
        self.assertEqual(len(partial), 2, partial)
        self.assertEqual(sum(partial), 260)
        self.assertEqual(list(thumb.iterdir()), [])
        self.assertEqual([p.name for p in self.restricted.glob("meta.*")], [])

        marker = thumb / ".nomedia"
        marker.write_bytes(b"keep")
        protected = self.run_script(script)
        self.assertEqual(protected.returncode, 0, protected.stderr)
        self.assertIn("STAT=0|0", protected.stdout)
        self.assertTrue(marker.exists())
        marker.unlink()

        # 两批内层 rm xargs 立即失败；数字 metadata 保持完整，逐项回退仍删除并计数全部文件。
        for i in range(260):
            (thumb / f"fallback-{i:03}.tmp").write_bytes(b"y")
        bindir, log = self.wrappers("xargs")
        real_xargs = shutil.which("xargs")
        wrapper = bindir / "xargs"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'xargs %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \"$*\" in \"-r -0 -n 256 rm -f --\"*) exit 1;; esac\n"
            f"exec {shlex.quote(real_xargs)} \"$@\"\n")
        wrapper.chmod(0o755)
        failed = self.run_script(script, bindir)
        self.assertEqual(failed.returncode, 0, failed.stderr)
        self.assertIn("STAT=260|260", failed.stdout)
        fallback_partial = [int(line.split("=")[1].split("|")[0])
                            for line in failed.stdout.splitlines() if line.startswith("PARTIAL=")]
        self.assertEqual(len(fallback_partial), 2, fallback_partial)
        self.assertEqual(sum(fallback_partial), 260)
        self.assertEqual(list(thumb.iterdir()), [])
        rm_batches = [line for line in log.read_text().splitlines()
                      if line.startswith("xargs -r -0 -n 256 rm -f --")]
        self.assertEqual(len(rm_batches), 2, rm_batches)
        self.assertEqual([p.name for p in self.restricted.glob("meta.*")], [])

    def test_round440_rm_list_uses_worker_summary_at_256_item_boundary(self):
        # 第 440 轮：成功路径直接消费管道 worker 末尾的计数/字节汇总，
        # 不再由父 shell 对逐项元数据做第二次 read 循环；逐项记录仍供失败回退。
        self.write_cfg("config.md", "回收站=0\n")
        script = self.export("script", "trash1")
        view = script.replace("'\\''", "'")
        self.assertIn('adgod_pc=0; adgod_pb=0; for f in "$@"; do', view)
        self.assertIn("printf 'S %s %s\\n' \"$adgod_pc\" \"$adgod_pb\" >&6", view)
        self.assertIn('adgod_ss=${adgod_meta##*S }; adgod_scount=${adgod_ss%% *};', view)
        self.assertIn('else adgod_rrc=1; fi; fi; if [ "$adgod_rrc" != 0 ]; then', view)
        self.assertIn('exec 4<<EOF\n$adgod_meta\nEOF', script)

        thumb = self.sd / ".thumbnails"
        thumb.mkdir()
        total = 0
        for i in range(257):
            name = f"r440-{i:03}.tmp"
            if i == 128:
                name = "r440-special \tline\\\n.tmp"
            payload = b"x" * (i % 11 + 1)
            (thumb / name).write_bytes(payload)
            total += len(payload)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=257|{total}", result.stdout)
        partial = [int(line.split("=")[1].split("|")[0]) for line in result.stdout.splitlines()
                   if line.startswith("PARTIAL=")]
        self.assertEqual(sorted(partial), [1, 256], partial)
        self.assertEqual(list(thumb.iterdir()), [])


    def test_round441_restore_chunk_window_eight_runs_nine_chunks_in_order(self):
        # 第 441 轮：恢复分片并发窗口由 4 提到 8（1024 项以内单轮），1025 项 = 9 个分片
        # 跨两个窗口，仍按分片序号保序合并、逐项文案与索引保留口径不变。
        from test_common import record as _record
        restore = self.export("trashrestore")
        self.assertIn('while [ "$adgod_cj" -lt 8 ] && [ "$adgod_ci" -lt "$adgod_chunks" ]', restore)
        self.assertIn('adgod_chunks=$(( (adgod_fast_n + 127) / 128 ))', restore)
        self.assertNotIn('while [ "$adgod_cj" -lt 4 ]', restore)
        self.assertNotIn("adgod_cj", self.export("trashempty"))

        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        index = self.index_dir / "index.tsv"
        records = []
        kept = []
        expected_out = []
        expected_err = []
        normal = []
        missing = []
        for i in range(1025):
            dest = trash / f"w{i}"
            orig = self.sd / ("win" if i % 3 else "win/deep") / f"chunk-{i:04d}.txt"
            rec = _record(dest, orig)
            records.append(rec)
            if i % 128 == 97:
                missing.append((dest, orig))
                kept.append(rec)
                expected_err.append(f"跳过（回收站对象不存在）{orig}")
                continue
            payload = b"w%d" % (i % 251)
            dest.write_bytes(payload)
            normal.append((dest, orig, payload))
            expected_out.append(f"已恢复 {orig}")
        index.write_text("".join(records), encoding="utf-8")
        expected_out += [f"处理 {len(normal)} 项", f"STAT={len(normal)}|0"]
        bindir, log = self.wrappers("base64")
        log.write_text("")
        result = self.run_script(restore, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), expected_out)
        self.assertEqual(result.stderr.splitlines(), expected_err)
        self.assertEqual(index.read_text(encoding="utf-8"), "".join(kept))
        for dest, orig, payload in normal:
            self.assertFalse(dest.exists(), dest)
            self.assertEqual(orig.read_bytes(), payload)
        for dest, orig in missing:
            self.assertFalse(dest.exists(), dest)
            self.assertFalse(orig.exists(), orig)
        calls = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -d")), 9, calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round442_restore_second_pass_reads_chunks_directly_without_concat(self):
        # 第 442 轮：恢复成功路径第二遍 awk 直接按 fres.0..N-1 读取，不再逐片 cat 合并 fres；
        # 失败回退分支仍先按序合并 fres 再逐条处理，且分片文件在合并后才删。
        from test_common import record as _record
        import shlex
        import shutil as _shutil
        restore = self.export("trashrestore")
        self.assertIn('-v need="$adgod_fast_n" -v chunks="$adgod_chunks"', restore)
        self.assertIn('if (chunks + 0 > 0) { for (c = 0; c < chunks + 0; c++) { cf = fres "." c;', restore)
        concat = ('while [ "$adgod_ci" -lt "$adgod_chunks" ]; do cat "$adgod_fres.$adgod_ci" '
                  '>> "$adgod_fres" 2>/dev/null; adgod_ci=$((adgod_ci+1)); done')
        self.assertEqual(restore.count(concat), 1, restore)
        self.assertLess(restore.index('if [ "$adgod_awk_ok" != 1 ]; then'), restore.index(concat))

        def build():
            _shutil.rmtree(self.sd, ignore_errors=True)
            self.sd.mkdir(parents=True)
            _shutil.rmtree(self.index_dir, ignore_errors=True)
            self.index_dir.mkdir(parents=True)
            trash = self.sd / ".adgod-trash"
            trash.mkdir(parents=True)
            records = []
            expected_out = []
            for i in range(300):
                dest = trash / f"d{i}"
                orig = self.sd / "dir" / f"r442-{i}.txt"
                dest.write_bytes(b"p%d" % i)
                records.append(_record(dest, orig))
                expected_out.append(f"已恢复 {orig}")
            (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
            expected_out += ["处理 300 项", "STAT=300|0"]
            return expected_out

        expected = build()
        bindir, log = self.wrappers("cat")
        log.write_text("")
        result = self.run_script(restore, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), expected)
        cats = [l for l in log.read_text().splitlines() if l.startswith("cat ")]
        self.assertEqual([c for c in cats if ".fres." in c], [], cats)
        # 第 446 轮：恢复成功文案走变量，fout/ferr 都不再 cat。
        self.assertEqual(len(cats), 0, cats)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 第二遍 awk 完整写完再返回失败：分片文件仍在，回退按序合并且结果不重复。
        expected = build()
        bindir, log = self.wrappers("cat")
        real_awk = _shutil.which("awk")
        wrapper = bindir / "awk"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"case \"$*\" in *\"-v chunks=\"*) {shlex.quote(real_awk)} \"$@\"; exit 1;; esac\n"
            f"exec {shlex.quote(real_awk)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        result = self.run_script(restore, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = result.stdout.splitlines()
        self.assertEqual(len([l for l in out if l.startswith("已恢复 ")]), 300, out[:3])
        self.assertEqual(out.count("处理 300 项"), 1, out)
        self.assertEqual(out[-2:], ["处理 300 项", "STAT=300|0"], out)
        cats = [l for l in log.read_text().splitlines() if l.startswith("cat ")]
        self.assertEqual(len([c for c in cats if ".fres." in c]), 3, cats)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


    def test_round443_purge_validates_du_count_in_awk_and_retries_before_rm(self):
        # 第 443 轮：去掉 purge 阶段两遍 shell 逐行计数循环；du 行数改由汇总 awk 读 sfile 时校验
        # （ns != need exit 3），不齐先重跑 purgeSizeWorker 再重试；汇总 awk 提前到批量 rm 之前。
        from test_common import record as _record
        import shlex
        import shutil as _shutil
        script = self.export("trashempty")
        self.assertNotIn("adgod_psn", script)
        self.assertNotIn('done <<EOF\n$adgod_ps_raw\nEOF', script)
        self.assertIn('adgod_purge_fmt() { awk -v sfile="/proc/self/fd/3" -v need="$adgod_pn"', script)
        self.assertIn("if (ns != need + 0) exit 3", script)
        self.assertIn('if [ "$adgod_frc" = 3 ]; then adgod_ps_raw=$(xargs -0 -n 256 sh -c ', script)
        self.assertLess(script.index("adgod_purge_fmt 3<<EOF"),
                        script.index('xargs -0 -n 256 rm -rf -- < "$adgod_pw.d"'))

        def seed(tag):
            _shutil.rmtree(self.index_dir, ignore_errors=True)
            self.index_dir.mkdir(parents=True)
            records = []
            total = 0
            for i in range(40):
                dest = self.sd / ".adgod-trash" / f"p443{tag}_{i}"
                dest.parent.mkdir(parents=True, exist_ok=True)
                payload = b"q" * (i + 2)
                dest.write_bytes(payload)
                total += len(payload)
                records.append(_record(dest, self.sd / f"orig443{tag}_{i}.txt"))
            (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
            return total

        total = seed("a")
        bindir, log = self.wrappers("awk")
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"STAT=40|{total}", r.stdout)
        self.assertEqual(r.stdout.count("已永久删除 "), 40)
        merges = [l for l in log.read_text().splitlines()
                  if l.startswith("awk ") and " -v sfile=" in l]
        self.assertEqual(len(merges), 1, merges)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 批量 du -sb 丢输出（只丢多参数调用）：汇总 awk exit 3 -> purgeSizeWorker 逐项 du
        # 重试后仍正确计数与删除；汇总 awk 失败造成的输出不重复。
        total = seed("b")
        bindir, log = self.wrappers("du", "awk")
        real_du = _shutil.which("du")
        du = bindir / "du"
        du.write_text(
            "#!/bin/sh\n"
            f"printf 'du %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "if [ $# -gt 5 ]; then exit 0; fi\n"
            f"exec {shlex.quote(real_du)} \"$@\"\n"
        )
        du.chmod(0o755)
        log.write_text("")
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn(f"STAT=40|{total}", r2.stdout)
        self.assertEqual(r2.stdout.count("已永久删除 "), 40)
        lines = log.read_text().splitlines()
        merges2 = [l for l in lines if l.startswith("awk ") and " -v sfile=" in l]
        self.assertEqual(len(merges2), 2, merges2)
        self.assertGreater(len([l for l in lines if l.startswith("du ")]), 40, lines[:5])
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round444_purge_output_via_var_without_pout_temp_or_cat(self):
        # 第 444 轮：purge 汇总 awk 的逐项文案与末尾 n|b 汇总同走 stdout，由命令替换捕获到
        # shell 变量；去掉 .work.$$.pout 临时文件与 cat/rm；失败时变量整体丢弃并由壳回退。
        from test_common import record as _record
        import shlex
        import shutil as _shutil
        script = self.export("trashempty")
        self.assertNotIn("adgod_pout=", script)
        self.assertNotIn(".work.$$.pout", script)
        self.assertIn('adgod_purge_fmt() { awk -v sfile="/proc/self/fd/3" -v need="$adgod_pn"', script)
        self.assertIn('print "已永久删除 " name\n', script)
        self.assertNotIn('print "已永久删除 " name > outf', script)
        self.assertIn('if adgod_pout_all=$(adgod_purge_fmt 3<<EOF', script)
        self.assertIn('adgod_psum=${adgod_pout_all##*"$ADGOD_LF"}', script)
        self.assertIn('adgod_pout_body=${adgod_pout_all%"$ADGOD_LF"*}', script)
        self.assertIn("[ -z \"$adgod_pout_body\" ] || printf '%s\\n' \"$adgod_pout_body\"", script)

        def seed(tag):
            _shutil.rmtree(self.sd, ignore_errors=True)
            self.sd.mkdir(parents=True)
            _shutil.rmtree(self.index_dir, ignore_errors=True)
            self.index_dir.mkdir(parents=True)
            trash = self.sd / ".adgod-trash"
            trash.mkdir(parents=True)
            records = []
            expected = []
            total = 0
            for i in range(40):
                dest = trash / f"o444{tag}_{i}"
                orig = self.sd / f"orig444{tag}_{i}.txt"
                payload = b"v" * (i + 3)
                dest.write_bytes(payload)
                total += len(payload)
                records.append(_record(dest, orig))
                expected.append(f"已永久删除 {orig}")
            (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
            return expected, total

        expected, total = seed("a")
        bindir, log = self.wrappers("cat", "rm")
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), expected + ["处理 40 项", f"STAT=40|{total}"])
        calls = log.read_text().splitlines()
        self.assertEqual([c for c in calls if ".pout" in c], [], calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 汇总 awk 写出部分文案后失败：变量整体丢弃，批量 rm 成功后壳回退重打完整文案且不重复。
        expected, total = seed("b")
        bindir, log = self.wrappers("awk")
        real_awk = _shutil.which("awk")
        wrapper = bindir / "awk"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"case \"$*\" in *\"-v sfile=\"*) printf '已永久删除 伪造\\n'; exit 1;; esac\n"
            f"exec {shlex.quote(real_awk)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(r2.stdout.splitlines(), expected + ["处理 40 项", f"STAT=40|{total}"])
        self.assertNotIn("伪造", r2.stdout)
        self.assertEqual((self.index_dir / "index.tsv").read_text(encoding="utf-8"), "")
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 汇总 awk 写完完整输出后返回失败：汇总仍有效，只输出一次、不回退重复。
        expected, total = seed("c")
        bindir, log = self.wrappers("awk")
        wrapper = bindir / "awk"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"case \"$*\" in *\"-v sfile=\"*) {shlex.quote(real_awk)} \"$@\"; exit 1;; esac\n"
            f"exec {shlex.quote(real_awk)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        r3 = self.run_script(script, bindir)
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertEqual(r3.stdout.splitlines(), expected + ["处理 40 项", f"STAT=40|{total}"])
        self.assertEqual((self.index_dir / "index.tsv").read_text(encoding="utf-8"), "")
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round445_streaming_delete_prescan_without_fb64(self):
        # 第 445 轮：trashempty 删除快路径的索引预扫描 awk 直接流入 base64/tr/deleteWorker，
        # 去掉 .work.$$.fb64 整份临时文件的写盘与回读；awk 汇总和 A/B 退出码写入 FD5 状态文件，
        # 结束后校验 fbrc 再决定是否走快路径；FD9 留给索引 flock 锁，不能被覆盖。
        from test_common import record as _record
        import shlex
        import shutil as _shutil
        script = self.export("trashempty")
        self.assertNotIn(".work.$$.fb64", script)
        self.assertNotIn("adgod_fb64", script)
        self.assertIn('.work.$$.fbrc', script)
        self.assertIn('if { exec 5>> "$adgod_fbrc"; } 2>/dev/null; then', script)
        self.assertNotIn('exec 9>> "$adgod_fbrc"', script)
        self.assertIn('-v out="/proc/self/fd/1"', script)
        self.assertIn('-v sumf="/proc/self/fd/5"', script)
        self.assertIn("printf 'A%s\\n' \"$?\" >&5", script)
        self.assertIn("printf 'B%s\\n' \"$?\" >&5", script)
        self.assertIn('| tr -s \'\\000\' \'\\000\' | xargs -0 -n 512', script)

        def seed(tag):
            _shutil.rmtree(self.sd, ignore_errors=True)
            self.sd.mkdir(parents=True)
            _shutil.rmtree(self.index_dir, ignore_errors=True)
            self.index_dir.mkdir(parents=True)
            trash = self.sd / ".adgod-trash"
            trash.mkdir(parents=True)
            records = []
            expected = []
            total = 0
            for i in range(40):
                dest = trash / f"o445{tag}_{i}"
                orig = self.sd / f"orig445{tag}_{i}.txt"
                payload = b"w" * (i + 4)
                dest.write_bytes(payload)
                total += len(payload)
                records.append(_record(dest, orig))
                expected.append(f"已永久删除 {orig}")
            (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
            return expected, total

        # 正常快路径：一次流式 base64 -d，无 .fb64；base64 阶段 flock 仍由父 shell FD9 持有。
        expected, total = seed("a")
        bindir, log = self.wrappers("base64")
        real_base64 = _shutil.which("base64")
        real_flock = _shutil.which("flock")
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \"$*\" in *-d*)\n"
            f"  if '{real_flock}' -n {shlex.quote(str(self.index_dir / 'lock'))} true 2>/dev/null; then "
            f"printf 'lock unlocked\\n' >> {shlex.quote(str(log))}; "
            f"else printf 'lock locked\\n' >> {shlex.quote(str(log))}; fi;;\n"
            "esac\n"
            f"exec {shlex.quote(real_base64)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), expected + ["处理 40 项", f"STAT=40|{total}"])
        calls = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -d")), 1, calls)
        self.assertIn("lock locked", calls)
        self.assertNotIn("lock unlocked", calls)
        self.assertEqual((self.index_dir / "index.tsv").read_text(encoding="utf-8"), "")
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # base64 -d 写完数据后返回失败：B 非 0，丢弃流式结果回退慢速循环，只删除并输出一次。
        expected, total = seed("b")
        bindir, log = self.wrappers("base64")
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \"$*\" in *-d*) " + shlex.quote(real_base64) + " \"$@\"; exit 1;; esac\n"
            f"exec {shlex.quote(real_base64)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), expected + ["处理 40 项", f"STAT=40|{total}"])
        calls = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -d")), 1, calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 预扫描 awk 写出部分数据后返回 1（A 非 0）：回退慢速循环，输出不重复。
        expected, total = seed("c")
        bindir, log = self.wrappers("awk")
        real_awk = _shutil.which("awk")
        wrapper = bindir / "awk"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'awk %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \"$*\" in *out=/proc/self/fd/1*) " + shlex.quote(real_awk) + " \"$@\"; exit 1;; esac\n"
            f"exec {shlex.quote(real_awk)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), expected + ["处理 40 项", f"STAT=40|{total}"])
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 预扫描 awk 未能启动（没有 S 汇总行）且 fbrc 出现重复 A 记录：校验失败回退慢速循环。
        expected, total = seed("d")
        bindir, log = self.wrappers("awk")
        wrapper = bindir / "awk"
        wrapper.write_text(
            "#!/bin/sh\n"
            "case \"$*\" in *out=/proc/self/fd/1*) printf 'A7\\n' >&5; exit 127;; esac\n"
            f"exec {shlex.quote(real_awk)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), expected + ["处理 40 项", f"STAT=40|{total}"])
        self.assertEqual((self.index_dir / "index.tsv").read_text(encoding="utf-8"), "")
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        # 预扫描 awk 输出后立即失败，但额外写一条重复 A 记录：即使数据有效也判 fbrc 异常回退。
        expected, total = seed("e")
        bindir, log = self.wrappers("awk")
        wrapper = bindir / "awk"
        wrapper.write_text(
            "#!/bin/sh\n"
            "case \"$*\" in *out=/proc/self/fd/1*) printf 'A7\\n' >&5; "
            + shlex.quote(real_awk) + " \"$@\"; exit 0;; esac\n"
            f"exec {shlex.quote(real_awk)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), expected + ["处理 40 项", f"STAT=40|{total}"])
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round446_restore_second_pass_output_via_var_without_fout_temp_or_cat(self):
        # 第 446 轮：恢复第二遍 awk 的成功/跳过文案直接写 stdout，shell 用一次命令替换捕获到
        # 变量后拆出末行汇总再 printf；去掉 .fout 临时文件与 cat，ferr 仅在错误时由 awk 按需创建，
        # 正常成功路径不再 cat；awk 失败/输出损坏时整段变量丢弃并由慢速循环重放。
        from test_common import record as _record
        import shlex
        import shutil as _shutil
        script = self.export("trashrestore")
        for miss in ('.work.$$.fout', '-v outf=', 'cat "$adgod_fout"',
                     'print "已恢复 " name > outf', 'adgod_fout', 'adgod_smark'):
            self.assertNotIn(miss, script, miss)
        self.assertIn('.work.$$.ferr', script)
        self.assertIn('-v errf="$adgod_ferr"', script)
        self.assertIn('adgod_slast=${adgod_sum##*"$ADGOD_LF"}; adgod_sbody=\'\'', script)
        self.assertIn('printf \'%s\\n\' "$adgod_sbody"', script)
        self.assertIn('[ -s "$adgod_ferr" ] && cat "$adgod_ferr" >&2 2>/dev/null || :', script)

        def seed(mixed=False):
            _shutil.rmtree(self.sd, ignore_errors=True)
            self.sd.mkdir(parents=True)
            _shutil.rmtree(self.index_dir, ignore_errors=True)
            self.index_dir.mkdir(parents=True)
            trash = self.sd / ".adgod-trash"
            trash.mkdir(parents=True)
            records = []
            kept = []
            expected_out = []
            expected_err = []
            restored = 0
            for i in range(40):
                dest = trash / f"o446_{i}"
                orig = self.sd / f"orig446_{i}.txt"
                rec = _record(dest, orig)
                records.append(rec)
                if mixed and i % 10 == 0:
                    kept.append(rec)
                    expected_err.append(f"跳过（回收站对象不存在）{orig}")
                    continue
                dest.write_bytes(b"r" * (i + 2))
                if mixed and i % 10 == 1:
                    orig.write_text("existing")
                    kept.append(rec)
                    expected_out.append(f"跳过（原位置已有文件）{orig}")
                else:
                    restored += 1
                    expected_out.append(f"已恢复 {orig}")
            expected_out += [f"处理 {restored} 项", f"STAT={restored}|0"]
            (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
            return kept, expected_out, expected_err

        def check(kept, expected_out, expected_err):
            self.assertEqual((self.index_dir / "index.tsv").read_text(encoding="utf-8"), "".join(kept))
            self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

        kept, expected_out, expected_err = seed(False)
        bindir, log = self.wrappers("cat", "rm")
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), expected_out)
        self.assertEqual(r.stderr.splitlines(), expected_err)
        calls = log.read_text().splitlines()
        self.assertEqual([l for l in calls if l.startswith("cat ")], [], calls)
        self.assertEqual([l for l in calls if ".fout" in l], [], calls)
        self.assertFalse((self.index_dir / ".work.446.ferr").exists())
        check(kept, expected_out, expected_err)

        # 带缺失/冲突错误项：ferr 仅此时按需创建并只 cat 一次，stdout/stderr 文案仍完整。
        kept, expected_out, expected_err = seed(True)
        bindir, log = self.wrappers("cat", "rm")
        log.write_text("")
        r_err = self.run_script(script, bindir)
        self.assertEqual(r_err.returncode, 0, r_err.stderr)
        self.assertEqual(r_err.stdout.splitlines(), expected_out)
        self.assertEqual(r_err.stderr.splitlines(), expected_err)
        calls = log.read_text().splitlines()
        cats = [l for l in calls if l.startswith("cat ")]
        self.assertEqual(len(cats), 1, calls)
        self.assertIn(".work.", cats[0])
        self.assertIn(".ferr", cats[0])
        self.assertEqual([l for l in calls if ".fout" in l], [], calls)
        check(kept, expected_out, expected_err)

        real_awk = _shutil.which("awk")

        # 第二遍 awk 完整写完 stdout 后返回失败：整段变量丢弃，回退重放且不重复。
        kept, expected_out, expected_err = seed(False)
        bindir, _log = self.wrappers("awk")
        wrapper = bindir / "awk"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"case \"$*\" in *\"-v fres=\"*) {shlex.quote(real_awk)} \"$@\"; exit 1;; esac\n"
            f"exec {shlex.quote(real_awk)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        r2 = self.run_script(script, bindir)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(r2.stdout.splitlines(), expected_out)
        self.assertEqual(r2.stderr.splitlines(), expected_err)
        check(kept, expected_out, expected_err)

        # awk 成功返回但末尾汇总损坏（多打一行 bad）：校验失败丢弃已捕获文案并回退重放。
        kept, expected_out, expected_err = seed(False)
        bindir, _log = self.wrappers("awk")
        wrapper = bindir / "awk"
        wrapper.write_text(
            "#!/bin/sh\n"
            "case \"$*\" in *\"-v fres=\"*) "
            + shlex.quote(real_awk) + " \"$@\"; printf 'bad\\n'; exit 0;; esac\n"
            f"exec {shlex.quote(real_awk)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        r3 = self.run_script(script, bindir)
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertEqual(r3.stdout.splitlines(), expected_out)
        self.assertEqual(r3.stderr.splitlines(), expected_err)
        check(kept, expected_out, expected_err)

        # awk 正常返回但没有任何输出：汇总校验失败，不打印任何文案，回退重放一次。
        kept, expected_out, expected_err = seed(False)
        bindir, _log = self.wrappers("awk")
        wrapper = bindir / "awk"
        wrapper.write_text(
            "#!/bin/sh\n"
            "case \"$*\" in *\"-v fres=\"*) exit 0;; esac\n"
            f"exec {shlex.quote(real_awk)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        r4 = self.run_script(script, bindir)
        self.assertEqual(r4.returncode, 0, r4.stderr)
        self.assertEqual(r4.stdout.splitlines(), expected_out)
        self.assertEqual(r4.stderr.splitlines(), expected_err)
        check(kept, expected_out, expected_err)

    def test_round447_trashlist_status_fd_keeps_lock_and_lockstep_status_awk(self):
        # 第 447 轮：trashList 快路径 .tl.brc 退出码从 FD9 改到 FD5，避免覆盖索引 flock；
        # 状态 awk 锁步 getline 读索引并核验状态行数/多余索引行，去掉状态数组缓存与二次扫描。
        import base64
        import shlex
        import shutil as _shutil
        script = self.export("trashlist")
        self.assertIn(': > "$adgod_tl.d" && : > "$adgod_tl.brc" && exec 5>> "$adgod_tl.brc"', script)
        self.assertNotIn('exec 9>> "$adgod_tl.brc"', script)
        self.assertIn('>&5; } 2>/dev/null | { base64 -d;', script)
        self.assertIn('>&5; } 2>/dev/null | tr -s', script)
        self.assertIn('exec 5>&-; adgod_bcnt=0;', script)
        self.assertIn("BEGIN{c=0;bad=0;na=0;ni=0} { na++; if($0!=\"0\" && $0!=\"1\")bad=1;", script)
        self.assertNotIn('s[++ns]', script)
        self.assertIn("if((getline line < idx)>0)bad=1; close(idx)", script)
        self.assertIn("if(bad||na!=ni||na<64) exit 1; print c+0", script)

        expected = self._trash_list_fixture(70)
        bindir, log = self.wrappers("base64")
        real_base64 = _shutil.which("base64")
        real_flock = _shutil.which("flock")
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \"$*\" in *-d*)\n"
            f"  if '{real_flock}' -n {shlex.quote(str(self.index_dir / 'lock'))} true 2>/dev/null; then "
            f"printf 'lock unlocked\\n' >> {shlex.quote(str(log))}; "
            f"else printf 'lock locked\\n' >> {shlex.quote(str(log))}; fi;;\n"
            "esac\n"
            f"exec {shlex.quote(real_base64)} \"$@\"\n"
        )
        wrapper.chmod(0o755)
        log.write_text("")
        r = self.run_script(script, bindir)
        self.assertEqual(r.returncode, 0, r.stderr)
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in r.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(decoded, expected)
        calls = log.read_text().splitlines()
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -d")), 1, calls)
        self.assertIn("lock locked", calls)
        self.assertNotIn("lock unlocked", calls)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
