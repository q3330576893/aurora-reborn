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
        self.assertTrue(any(l.startswith("xargs -0 -n 256 -P 4 ") for l in lines), lines[:5])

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
        self.assertEqual(len(finds), 2, finds)  # 第 480 轮：one cached probe + one merged roots find

    def test_round480_oldfile_selection_merges_three_roots_find(self):
        # 第 480 轮：旧文件勾选扫描的三个根合并为一次 find，路径谓词保留各自条件，
        # 缺根静默跳过，-printf 元数据与候选输出不变。
        self.write_cfg("scan.md", "旧文件天数=90\n截图天数=180\n")
        script = self.export("scanlist", "oldfile")
        self.assertEqual(script.count("-printf 'S%s\\t%p\\0'"), 1, script)  # one merged find fast branch
        self.assertIn("-path '/storage/emulated/0/Download/*' -size +10M -mtime +90", script)
        download = self.sd / "Download"
        download.mkdir()
        big = download / "old480.bin"
        with big.open("wb") as f:
            f.truncate(11 * 1024 * 1024)
        self.age_file(big, 120)
        small = download / "small480.bin"
        small.write_bytes(b"x" * 16)
        self.age_file(small, 120)
        shot = self.sd / "Pictures" / "Screenshots" / "old480.png"
        shot.parent.mkdir(parents=True)
        shot.write_bytes(b"p" * 21)
        self.age_file(shot, 200)
        recent = self.sd / "DCIM" / "Screenshots" / "new480.png"
        recent.parent.mkdir(parents=True)
        recent.write_bytes(b"n" * 22)
        bindir, log = self.wrappers("find", "stat")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(big), str(shot)})
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        calls = log.read_text().splitlines()
        finds = [l for l in calls if l.startswith("find ")]
        self.assertEqual(len(finds), 2, finds)  # cached probe + one merged find
        self.assertFalse(any(l.startswith("stat ") for l in calls), calls)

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
        self.assertEqual(len(finds), 2, finds)  # 第 479 轮：cached probe + merged roots find
        fallback = self.run_script("ADGOD_PF=0; " + script, bindir)
        self.assertEqual(fallback.returncode, 0, fallback.stderr)
        self.assertEqual(fast.stdout, fallback.stdout)

    def test_round488_scan_merges_common_roots_into_cache_batches(self):
        # 第 488 轮：scan 的公共目录作为初始根并入 Android/data 缓存批次 find。
        script = self.export("script", "scan")
        self.assertIn("set -- '/data/local/tmp' '/cache' '/data/cache' '/storage/emulated/0/.cache'", script)
        common = self.sd / ".cache"
        common.mkdir()
        (common / "s488.tmp").write_bytes(b"a" * 20)
        cache = self.sd / "Android" / "data" / "com.app488" / "cache"
        cache.mkdir(parents=True)
        (cache / "c488.tmp").write_bytes(b"b" * 30)
        bindir, log = self.wrappers("find")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|50", result.stdout)
        self.assertFalse((common / "s488.tmp").exists())
        self.assertFalse((cache / "c488.tmp").exists())
        calls = self.find_calls(log)
        self.assertEqual(len(calls), 1, calls)
        self.assertIn("Android/data/com.app488/cache", calls[0])

    def test_round487_logfiles_and_empty_merge_initial_roots_into_cache_batches(self):
        # 第 487 轮：logfiles 的 Download 与 empty 的公共目录作为初始根并入缓存批次 find。
        log_script = self.export("script", "logfiles")
        self.assertIn("set -- '/storage/emulated/0/Download'; adgod_ad_stop=0;", log_script)
        empty_script = self.export("script", "empty")
        self.assertIn("set -- '/data/local/tmp' '/cache' '/data/cache' '/storage/emulated/0/.cache'", empty_script)
        download = self.sd / "Download"
        download.mkdir()
        old_dl = download / "old487.log"
        old_dl.write_bytes(b"d" * 11)
        self.age_file(old_dl, 9)
        cache = self.sd / "Android" / "data" / "com.app487" / "cache"
        cache.mkdir(parents=True)
        old_cache = cache / "old487.tmp"
        old_cache.write_bytes(b"c" * 9)
        self.age_file(old_cache, 9)
        bindir, log = self.wrappers("find")
        log_result = self.run_script(log_script, bindir)
        self.assertEqual(log_result.returncode, 0, log_result.stderr)
        self.assertIn("STAT=2|20", log_result.stdout)
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))
        # empty：公共目录空文件/空目录 + Android/data 空文件/空目录共 3 次 find（文件侧合并一次）。
        common = self.sd / ".cache"
        common.mkdir()
        (common / "e487.tmp").write_bytes(b"")
        (cache / "ce487.tmp").write_bytes(b"")
        log.write_text("")
        empty_result = self.run_script(empty_script, bindir)
        self.assertEqual(empty_result.returncode, 0, empty_result.stderr)
        self.assertIn("STAT=2|0", empty_result.stdout)
        self.assertEqual(len(self.find_calls(log)), 3, self.find_calls(log))

    def test_round486_dupscan_cand_marker_not_full_candidate_copy(self):
        # 第 486 轮：$T/cand 只作非空标记，不再重复写全部候选；内容只在分片里。
        script = self.export("scanlist", "dupscan")
        self.assertIn("END{if(cn) print cn}", script)
        self.assertNotIn("print b; cn++;", script)
        self.assertIn('print b > (d "/cand." (cn%4))', script)
        self.assertIn('print > (d "/cand." (cn%4))', script)
        pair_a = self.sd / "pair486a.bin"
        pair_b = self.sd / "pair486b.bin"
        payload = b"r" * 1200000
        pair_a.write_bytes(payload)
        pair_b.write_bytes(payload)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        items = self.parse_scan_items(result.stdout)
        self.assertEqual(len(items), 1, items)
        self.assertTrue(items.issubset({str(pair_a), str(pair_b)}), items)

    def test_round485_storage_rank_reads_sorted_without_head(self):
        # 第 485 轮：存储分析直接读排序后的 $T/sorted，TOP30 由解码循环与排名 awk 截断，
        # 去掉中间 $T/top 与 head 进程。
        script = self.export("script", "storage")
        self.assertNotIn("$T/top", script)
        self.assertNotIn("head -n 30", script)
        self.assertIn("NR>30{exit}", script)
        self.assertIn('done < "$T/sorted"', script)
        self.assertIn("' \"$T/sorted\"", script)
        self.assertNotIn("sort head awk", script)
        for name, size in (("Alpha", 10), ("Beta", 30), ("Gamma", 20)):
            d = self.sd / name
            d.mkdir()
            (d / "f.bin").write_bytes(b"x" * size)
        bindir, log = self.wrappers("head", "awk")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        ranked = [l for l in result.stdout.splitlines() if " MB " in l]
        self.assertEqual(len(ranked), 3, result.stdout)
        self.assertIn(str(self.sd / "Beta"), ranked[0])
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse(any(l.startswith("head ") for l in calls), calls)
        self.assertEqual(len([l for l in calls if l.startswith("awk ")]), 1, calls)

    def test_round484_dupscan_skips_empty_hash_shards(self):
        # 第 484 轮：空哈希分片不启动 worker，只对非空分片建子 shell 与临时文件。
        script = self.export("scanlist", "dupscan")
        self.assertIn('[ -s "$T/cand.$k" ] || continue;', script)
        self.assertIn('for k in 0 1 2 3; do [ -s "$T/cand.$k" ] || continue; ( trap', script)
        self.assertEqual(script.count(': > "$T/hashed.$k"'), 1, script)
        pair_a = self.sd / "pair484a.bin"
        pair_b = self.sd / "pair484b.bin"
        payload = b"q" * 1200000
        pair_a.write_bytes(payload)
        pair_b.write_bytes(payload)
        bindir, log = self.wrappers("sha256sum")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        items = self.parse_scan_items(result.stdout)
        self.assertEqual(len(items), 1, items)
        self.assertTrue(items.issubset({str(pair_a), str(pair_b)}), items)
        calls = [l for l in log.read_text().splitlines() if l.startswith("sha256sum")]
        self.assertEqual(len(calls), 2, calls)  # both files of the pair are hashed

    def test_round483_cachetop_selection_uses_one_fd_and_no_head(self):
        # 第 483 轮：cachetop 勾选扫描的根清单共用一次打开的 fd；TOP30 由 awk NR>30 截断，
        # 不再启动 head 进程。
        script = self.export("scanlist", "cachetop")
        self.assertIn("exec 6>> \"$T/dirs\"", script)
        self.assertIn("printf '%s\\0' \"$adgod_cd\" >&6", script)
        self.assertNotIn("printf '%s\\0' \"$adgod_cd\" >> \"$T/dirs\"", script)
        self.assertNotIn("| head -30 |", script)
        self.assertIn("NR>30{exit}", script)
        internal = self.data / "data"
        good = internal / "com.one" / "cache"
        good.mkdir(parents=True)
        (good / "blob").write_bytes(b"A" * (1200 * 1024))
        bindir, log = self.wrappers("head", "du")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(good)})
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse(any(l.startswith("head ") for l in calls), calls)

    def test_round482_fstrim_reads_dirty_segments_without_cat(self):
        # 第 482 轮：脏块整理读 dirty_segments 改用 shell 内建 read，不再启动 cat。
        script = self.export("script", "f2fs")
        self.assertNotIn("$(cat ", script)
        self.assertIn("IFS= read -r dirty 2>/dev/null < \"$f\" && break", script)
        sysfs = self.root / "sysfs482" / "f2fs"
        (sysfs / "sda12").mkdir(parents=True)
        (sysfs / "sda12" / "dirty_segments").write_text("50\n")
        tuned = script.replace("/sys/fs/f2fs", str(sysfs))
        bindir, log = self.wrappers("cat")
        fake_io = bindir / "f2fs_io"
        fake_io.write_text("#!/bin/sh\nprintf 'f2fs_io %s\\n' \"$*\" >> '" + str(log) + "'\nexit 0\n")
        fake_io.chmod(0o755)
        skipped = self.run_script(tuned, bindir)
        self.assertEqual(skipped.returncode, 0, skipped.stderr)
        self.assertIn("脏段 50 低于阈值 100，跳过 GC", skipped.stdout)
        self.assertIn("STAT=0|0", skipped.stdout)
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertFalse(any(l.startswith("cat ") for l in calls), calls)
        self.assertFalse(any(l.startswith("f2fs_io ") for l in calls), calls)
        (sysfs / "sda12" / "dirty_segments").write_text("200\n")
        log.unlink(missing_ok=True)
        ran = self.run_script(tuned, bindir)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertIn("已触发 F2FS GC/TRIM", ran.stdout)
        calls = log.read_text().splitlines()
        self.assertFalse(any(l.startswith("cat ") for l in calls), calls)
        self.assertTrue(any(l.startswith("f2fs_io gc ") for l in calls), calls)

    def test_round479_oldfile_merges_download_and_screenshot_finds(self):
        # 第 479 轮：旧文件报告的 Download 与两个截图目录合并为一次 find，
        # 按路径谓词保留 Download 的大小+天数条件与截图目录的天数条件。
        self.write_cfg("scan.md", "旧文件天数=90\n截图天数=180\n")
        script = self.export("script", "oldfile")
        self.assertEqual(script.count("-printf '%s\\t%p\\n'"), 1, script)
        self.assertEqual(script.count("adgod_timeout 120 find '/storage/emulated/0/Download' '/storage/emulated/0/DCIM/Screenshots'"), 2, script)  # fast + fallback of same merged find
        self.assertIn("-path '/storage/emulated/0/Download/*' -size +10M -mtime +90", script)
        self.assertIn("! -path '/storage/emulated/0/Download/*' -mtime +180", script)
        download = self.sd / "Download"
        download.mkdir()
        old_big = download / "old479.bin"
        with old_big.open("wb") as f:
            f.truncate(11 * 1024 * 1024)
        self.age_file(old_big, 120)
        old_small = download / "small479.bin"
        old_small.write_bytes(b"s" * 64)
        self.age_file(old_small, 120)
        recent_big = download / "recent479.bin"
        with recent_big.open("wb") as f:
            f.truncate(11 * 1024 * 1024)
        shot_old = self.sd / "Pictures" / "Screenshots" / "shot479.png"
        shot_old.parent.mkdir(parents=True)
        shot_old.write_bytes(b"p" * 23)
        self.age_file(shot_old, 200)
        shot_recent = self.sd / "DCIM" / "Screenshots" / "new479.png"
        shot_recent.parent.mkdir(parents=True)
        shot_recent.write_bytes(b"n" * 19)
        bindir, log = self.wrappers("find", "stat")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        total = 11 * 1024 * 1024 + 23
        self.assertIn(f"STAT=2|{total}", result.stdout)
        self.assertIn(str(old_big), result.stdout)
        self.assertIn(str(shot_old), result.stdout)
        for excluded in (old_small, recent_big, shot_recent):
            self.assertNotIn(str(excluded), result.stdout)
        calls = log.read_text().splitlines()
        finds = [l for l in calls if l.startswith("find ")]
        self.assertEqual(len(finds), 2, finds)
        self.assertFalse(any(l.startswith("stat ") for l in calls), calls)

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
        # 第 496 轮：`-w 0` 直入变量，不再写 .b64.in/.out；老 base64 回退仍用临时文件。
        self.assertIn("adgod_encoded=$(printf '%s' \"$1\" | base64 -w 0 2>/dev/null) || return 1;", script.replace("'\\''", "'"))
        self.assertIn('base64 < "$adgod_sbin" > "$adgod_sbout"', script)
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
        # 第 301 轮：条形/转义/标签输出合并为一次 awk，不再每条一个。
        self.assertEqual(len(awk_calls), 1, awk_calls)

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
        self.assertEqual(len(awk_calls), 1, awk_calls)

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
        self.assertNotIn("$(adgod_storage_show", script)
        self.assertIn('adgod_storage_show "$d" >&7', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("部分结果", result.stdout)
        self.assertIn("未完成路径及原因", result.stdout)
        self.assertIn("Fail\\nName\\tX", result.stdout)
        self.assertIn("不可读或测量失败（du退出码 1）", result.stdout)

    def test_round524_corpse_pm_validation_folds_into_single_package_index_pass(self):
        # 第 524 轮：pm 输出校验与索引构建合并为一次 here-doc 输入读取，
        # 不再起 grep 校验进程、也不再二次管道 printf 构建索引；无 package: 行仍失败。
        bindir, log = self._corpse_fixture()
        script = self.export("script", "corpse")
        self.assertNotIn("grep -q '^package:'", script)
        self.assertIn("installed=$(adgod_pkg_index <<ADGOD_PM_EOF", script)
        self.assertIn("adgod_pmv=1", script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("疑似残留 3 处", result.stdout)
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertEqual([l for l in calls if l.startswith("grep ")], [])
        sel = self.run_script(self.export("scanlist", "corpse"), bindir)
        self.assertEqual(sel.returncode, 0, sel.stderr)
        self.assertIn("ADGOD_SCAN_DONE", sel.stdout)
        bad_pm = bindir / "pm"
        bad_pm.write_text("#!/bin/sh\nprintf 'no-package-prefix\\n'\n")
        bad_pm.chmod(0o755)
        report_bad = self.run_script(script, bindir)
        self.assertNotEqual(report_bad.returncode, 0)
        self.assertIn("包名查询失败或结果为空", report_bad.stdout)
        self.assertNotIn("最后修改", report_bad.stdout)
        sel_bad = self.run_script(self.export("scanlist", "corpse"), bindir)
        self.assertNotEqual(sel_bad.returncode, 0)
        self.assertNotIn("ADGOD_SCAN_DONE", sel_bad.stdout)

    def test_round499_corpse_pm_output_piped_into_package_index_without_temp_file(self):
        # 第 499 轮：corpse 报告/勾选把 `pm list packages --user 0` 输出直接送入
        # adgod_pkg_index（stdin 模式），不再落 $T/packages 或 grep 临时文件。
        for task in ("corpse",):
            script = self.export("script", task)
            self.assertIn('adgod_pm_out=$(pm list packages --user 0 2>/dev/null)', script)
            self.assertIn("installed=$(adgod_pkg_index <<ADGOD_PM_EOF", script)
            self.assertNotIn("grep -q '^package:'", script)
            self.assertNotIn('pm list packages --user 0 > \"$T/packages\"', script)
            self.assertNotIn('$T/packages', script)
        import shlex
        data = self.sd / "Android" / "data"
        for i in range(3):
            d = data / f"com.stale{i:02d}"
            d.mkdir(parents=True)
            (d / "payload").write_bytes(b"x" * 16)
        bindir, log = self.wrappers("stat", "du")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.keep.app\\n'\n")
        pm.chmod(0o755)
        result = self.run_script(self.export("script", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("疑似残留 3 处", result.stdout)

    def test_round509_storage_batch_decode_checks_alignment_without_wc(self):
        # 第 509 轮：storage 整批编码对齐不再调 wc -l；循环 EOF/多余组均判定未对齐。
        import shlex
        import shutil
        d = self.sd / "Dir509"
        d.mkdir()
        (d / "f.bin").write_bytes(b"x" * 12)
        script = self.export("script", "storage")
        self.assertNotIn("wc -l", script)
        self.assertIn("adgod_jok=1; fi", script)
        self.assertIn('IFS= read -r adgod_rextra <&5 && printf \'1\' > "$T/dec.fail";', script)
        self.assertIn('} | sort -rn > "$T/sorted"', script)
        real_base64 = shutil.which("base64")
        bindir, log = self.wrappers("wc")
        bw = bindir / "base64"
        bw.write_text("#!/bin/sh\ncase \"$*\" in *'-w 4'*) "
                      f"{shlex.quote(real_base64)} \"$@\"; printf 'AAAA\\n'; exit 0;; "
                      f"*) exec {shlex.quote(real_base64)} \"$@\";; esac\n")
        bw.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("路径编码失败：扫描未完成", result.stdout)
        self.assertNotIn(" MB ", result.stdout)
        if log.exists():
            self.assertFalse([l for l in log.read_text().splitlines() if l.startswith("wc ")])

    def test_round518_selection_worker_bare_stat_count_uses_single_wc(self):
        # 第 518 轮：勾选 worker 裸路径回退统计 stat 输出行数改用一次 wc，
        # 不再在 Shell 里逐行循环；.selib 协议库带上该辅助函数。
        self.write_cfg("config.md", "回收站=0\n")
        dl = self.sd / "Download"
        dl.mkdir()
        names = set()
        for name in ("a b.apk", "x.apk"):
            p = dl / name
            p.write_text("k")
            names.add(str(p))
        script = self.export("scanlist", "apkclean")
        self.assertNotIn("adgod_szline", script)
        self.assertIn('adgod_line_count "$adgod_rec_szf"; adgod_rec_ln=$ADGOD_LINE_COUNT;', script)
        self.assertIn("adgod_line_count() {", script)
        self.assertIn("ADGOD_LINE_COUNT", script)
        fallback = self.run_script("ADGOD_PF=0; " + script)
        self.assertEqual(fallback.returncode, 0, fallback.stderr)
        self.assertIn("ADGOD_SCAN_DONE", fallback.stdout)
        self.assertEqual(self.parse_scan_items(fallback.stdout), names)

    def test_round519_batch_output_line_counts_use_single_wc(self):
        # 第 519 轮：批 stat/du 输出行数校验改用单次 wc/adgod_line_count，
        # 不再在 Shell 里逐行 read 计数；行数对齐与回退行为不变。
        self.write_cfg("scan.md", "大文件阈值MB=1\n")
        for name in ("a.bin", "b.bin"):
            (self.sd / name).write_bytes(b"x" * 1100000)
        big = self.export("script", "bigfiles")
        self.assertNotIn("while IFS= read -r adgod_line; do adgod_lines=$((adgod_lines+1))", big)
        self.assertIn('adgod_lines=$(wc -l < "$adgod_szf" 2>/dev/null);', big)
        bindir, _ = self.wrappers("stat", "find")
        result = self.run_script("ADGOD_PF=0; " + big, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|2200000", result.stdout)

        for task in ("cachetop", "corpse"):
            sel = self.export("scanlist", task)
            self.assertNotIn("while IFS= read -r adgod_ln || [ -n \"$adgod_ln\" ]; do adgod_lines=$((adgod_lines+1))", sel)
            self.assertIn('adgod_line_count "$adgod_dup"; adgod_lines=$ADGOD_LINE_COUNT;', sel)

    def test_round523_delete_selected_combines_chosen_and_current_in_single_awk(self):
        # 第 523 轮：勾选命中计算在同一次 awk 内读取 chosen 与 current，不再生成
        # allowed 中间文件、也不再启动第二个 awk；重复路径与非候选路径仍按旧口径。
        download = self.sd / "Download"
        download.mkdir()
        names = ["x.apk", "y.apk"]
        device = []
        for n in names:
            (download / n).write_bytes(b"k" * 4)
            device.append("/storage/emulated/0/Download/" + n)
        script = self.export("delete", "apkclean", *(device + [device[0], device[1] + ".miss"]))
        self.assertNotIn('"$ADGOD_SELECTION_DIR/allowed"', script)
        self.assertIn("FILENAME==ARGV[1]{a[++kn]=$0; next}", script)
        self.assertIn("for(i=1;i<=kn;i++) print ((a[i] in allow)?1:0)", script)
        script = self.sandbox(script)
        for dev, n in zip(device, names):
            script = script.replace(base64.b64encode(dev.encode()).decode(),
                                    base64.b64encode(str(download / n).encode()).decode())
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|8", result.stdout)
        self.assertFalse((download / "x.apk").exists())
        self.assertFalse((download / "y.apk").exists())

    def test_round522_delete_selected_merges_done_marker_check_into_allowed_awk(self):
        # 第 522 轮：勾选复验的 ADGOD_SCAN_DONE 检查与 allowed 路径提取合并为一次 awk，
        # 不再先 grep 读一遍再由 awk 读一遍；缺完成标记仍报「候选复验不完整」且不删文件。
        download = self.sd / "Download"
        download.mkdir()
        p = download / "r522.apk"
        p.write_bytes(b"z" * 9)
        dev = "/storage/emulated/0/Download/r522.apk"
        script = self.export("delete", "apkclean", dev)
        self.assertNotIn("grep -Fxq 'ADGOD_SCAN_DONE'", script)
        self.assertIn('if(!adgod_done) exit 1', script)
        self.assertIn('$0=="ADGOD_SCAN_DONE"{adgod_done=1}', script)
        script = self.sandbox(script)
        script = script.replace(base64.b64encode(dev.encode()).decode(),
                                base64.b64encode(str(p).encode()).decode())
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|9", result.stdout)
        self.assertFalse(p.exists())
        p.write_bytes(b"z" * 9)
        broken = script.replace("printf 'ADGOD_SCAN_DONE\\n'; ", "")
        self.assertNotEqual(broken, script)
        bad = self.run_script(broken)
        self.assertEqual(bad.returncode, 1)
        self.assertIn("候选复验不完整", bad.stderr)
        self.assertTrue(p.exists())

    def test_round521_trash1_exact_cache_roots_skip_all_dedupe_sort(self):
        # 第 521 轮：显式一级 Android/data cache 根在文件阶段已剔除、空目录阶段互不嵌套，
        # 单/多个显式一级缓存根不再触发任何 sort -z -u；嵌套缓存子路径仍触发去重。
        self.write_cfg("blacklist.md",
                       "/storage/emulated/0/Android/data/com.a/cache\n"
                       "/storage/emulated/0/Android/data/com.b/files/cache\n"
                       "/storage/emulated/0/custom\n")
        a = self.sd / "Android" / "data" / "com.a" / "cache"
        b = self.sd / "Android" / "data" / "com.b" / "files" / "cache"
        (a / "empty").mkdir(parents=True)
        b.mkdir(parents=True)
        (a / "f1").write_bytes(b"1" * 5)
        (b / "f2").write_bytes(b"2" * 7)
        script = self.export("script", "trash1")
        self.assertNotIn("sort -z -u", script)
        estimate = self.run_script(self.export("estimate", "trash1"))
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        self.assertIn("STAT=3|12", estimate.stdout)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=3|12", result.stdout)
        self.assertFalse((a / "f1").exists())
        self.assertFalse((a / "empty").exists())
        self.assertFalse((b / "f2").exists())
        self.write_cfg("blacklist.md",
                       "/storage/emulated/0/Android/data/com.a/cache/sub\n")
        nested = self.export("script", "trash1")
        self.assertIn("sort -z -u", nested)

    def test_round520_trash1_skips_explicit_android_cache_duplicate_root(self):
        # 第 520 轮：显式 Android/data 一级 cache 根由宽扫循环覆盖，文件阶段不再
        # 重复传入，默认黑名单不再产生重复遍历与整份候选 sort；空目录阶段保留原根。
        self.write_cfg("blacklist.md", "/storage/emulated/0/Android/data/com.tencent.mm/cache\n")
        cache = self.sd / "Android" / "data" / "com.tencent.mm" / "cache"
        (cache / "empty").mkdir(parents=True)
        (cache / "f1").write_bytes(b"1" * 5)
        script = self.export("script", "trash1")
        self.assertIn("for adgod_fr in '/storage/emulated/0/Android/data/com.tencent.mm/cache'", script)
        self.assertEqual(script.count("LC_ALL=C sort -z -u"), 0, script)
        estimate = self.run_script(self.export("estimate", "trash1"))
        self.assertEqual(estimate.returncode, 0, estimate.stderr)
        self.assertIn("STAT=2|5", estimate.stdout)
        bindir, log = self.wrappers("find")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|5", result.stdout)
        self.assertFalse((cache / "f1").exists())
        self.assertFalse((cache / "empty").exists())
        calls = self.find_calls(log)
        self.assertEqual(len(calls), 2, calls)
        self.assertEqual(calls[0].count(str(cache)), 1, calls[0])

    def test_round520_trash1_explicit_cache_non_dir_root_still_deleted(self):
        # 非目录的同名显式 cache 根仍在运行时补回文件 find，保持旧文件根语义。
        self.write_cfg("blacklist.md", "/storage/emulated/0/Android/data/com.tencent.mm/cache\n")
        path = self.sd / "Android" / "data" / "com.tencent.mm" / "cache"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"x" * 7)
        result = self.run_script(self.export("script", "trash1"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|7", result.stdout)
        self.assertFalse(path.exists())

    def test_round517_dupscan_report_streams_hash_shards_into_awk(self):
        # 第 517 轮：报告版 dupscan 的哈希输出直接管道进输出 awk，不再整份存入变量；
        # 哈希失败写 hashfail 标记并整次失败，不输出 STAT。
        import shutil
        self.write_cfg("scan.md", "重复最小MB=1\n")
        base = self.sd / "dup517"
        base.mkdir()
        payload = b"q" * 1200000
        for name in ("a.bin", "b.bin", "c.bin"):
            (base / name).write_bytes(payload)
        script = self.export("script", "dupscan")
        self.assertNotIn("adgod_hashed", script)
        self.assertIn("$T/hashfail", script)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|2400000", result.stdout)
        bindir, log = self.wrappers("sha256sum")
        sw = bindir / "sha256sum"
        sw.write_text("#!/bin/sh\nexit 1\n")
        sw.chmod(0o755)
        bad = self.run_script(script, bindir)
        self.assertNotEqual(bad.returncode, 0)
        self.assertNotIn("STAT=", bad.stdout)

    def test_round516_dupscan_selection_streams_hash_shards_into_awk(self):
        # 第 516 轮：勾选 dupscan 的哈希输出直接管道进输出 awk，不再整份存入 Shell 变量；
        # 任一分片失败时写 hashfail 标记并整次失败，不输出半截候选。
        import shlex
        import shutil
        self.write_cfg("scan.md", "重复最小MB=1\n")
        base = self.sd / "dup516"
        base.mkdir()
        payload = b"z" * 1200000
        for name in ("a.bin", "b.bin", "c.bin", "d.bin"):
            (base / name).write_bytes(payload)
        script = self.export("scanlist", "dupscan")
        self.assertNotIn("adgod_hashed", script)
        self.assertIn("} | awk -F", script)
        self.assertIn("$T/hashfail", script)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        items = self.parse_scan_items(result.stdout)
        self.assertEqual(len(items), 3, items)
        # 注入 sha256sum 失败：整次扫描失败不报完成。
        real_sha = shutil.which("sha256sum")
        bindir, log = self.wrappers("sha256sum")
        sw = bindir / "sha256sum"
        sw.write_text("#!/bin/sh\nexit 1\n")
        sw.chmod(0o755)
        bad = self.run_script(script, bindir)
        self.assertNotEqual(bad.returncode, 0)
        self.assertNotIn("ADGOD_SCAN_DONE", bad.stdout)
        self.assertEqual(self.parse_scan_items(bad.stdout), set())

    def test_round515_restore_output_captured_without_fout_temp_cat(self):
        # 第 515 轮：恢复第二遍 awk 正常/跳过文案直接命令替换入变量、汇总只写单行 fsum；
        # 不再写/读 fout 文件，错误文案仍经 ferr 写 stderr；失败仍走慢速回退。
        from test_common import record as _record
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        records = []
        normal = []
        conflict = None
        missing = None
        for i in range(60):
            dest = trash / f"r{i}"
            orig = self.sd / f"r{i}.txt"
            rec = _record(dest, orig)
            records.append(rec)
            if i == 10:
                missing = (dest, orig)
                continue
            if i == 11:
                dest.write_bytes(b"c")
                orig.write_text("exists")
                conflict = (dest, orig)
                continue
            dest.write_bytes(b"v" * (i + 1))
            normal.append((dest, orig, b"v" * (i + 1)))
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        script = self.export("trashrestore")
        self.assertNotIn(".work.$$.fout", script)
        self.assertNotIn('cat "$adgod_fout"', script)
        self.assertIn("adgod_fout=$(awk -v fres=\"$adgod_fres\" -v mf=\"$adgod_mf2\" -v nextf=\"$adgod_fnext\" -v sumf=\"$adgod_fsum\"", script)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=58|0", result.stdout)
        out_lines = result.stdout.splitlines()
        self.assertEqual(len([l for l in out_lines if l.startswith("已恢复 ")]), 58)
        self.assertIn("跳过（原位置已有文件）", result.stdout)
        self.assertIn("跳过（回收站对象不存在）", result.stderr)
        for dest, orig, content in normal:
            self.assertTrue(orig.exists(), orig)
            self.assertEqual(orig.read_bytes(), content)
            self.assertFalse(dest.exists(), dest)
        self.assertTrue(conflict[0].exists())
        self.assertFalse(missing[0].exists())
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round514_purge_output_captured_without_pout_temp_cat(self):
        # 第 514 轮：回收站清空/删除输出 awk 文案直入变量、汇总只落一行 psum 文件；
        # 不再写/读整份 pout 文件，也不调 cat；awk 失败仍走逐项回退。
        from test_common import record as _record
        import shutil as _shutil
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        records = []
        existing = []
        for i in range(66):
            dest = trash / f"q{i}"
            dest.write_bytes(b"z" * (i + 2))
            records.append(_record(dest, self.sd / f"q{i}.txt"))
            existing.append(dest)
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        script = self.export("trashempty")
        self.assertNotIn(".work.$$.pout", script)
        self.assertNotIn('cat "$adgod_pout"', script)
        self.assertIn("adgod_pout=$(awk -v sfile=\"$adgod_pw.s\" -v sumf=\"$adgod_psumf\"", script)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=66|", result.stdout)
        deleted = [l for l in result.stdout.splitlines() if l.startswith("已永久删除 ")]
        self.assertEqual(len(deleted), 66)
        for d in existing:
            self.assertFalse(d.exists(), d)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])
        # 输出 awk 失败时回退循环仍输出完整结果。
        for i in range(5):
            d = trash / f"qfb{i}"
            d.write_bytes(b"w")
            records.append(_record(d, self.sd / f"qfb{i}.txt"))
            existing.append(d)
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        bindir, log = self._awk_wrapper_conditional("-v sumf=\"$adgod_psumf\"")
        fb = self.run_script(script, bindir)
        self.assertEqual(fb.returncode, 0, fb.stderr)
        self.assertIn("STAT=5|", fb.stdout)
        self.assertEqual(len([l for l in fb.stdout.splitlines() if l.startswith("已永久删除 ")]), 5)

    def test_round513_trash_list_output_captured_without_tl_out_temp(self):
        # 第 513 轮：trashlist 输出 awk 直接命令替换取值，去掉 tl.out 临时文件与 cat；
        # awk 失败时丢弃半截输出并由回退循环输出完整结果。
        import base64 as _b64
        from test_common import record as _record
        import shlex
        import shutil as _shutil
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        records = []
        expected = []
        for i in range(70):
            dest = trash / f"o{i}"
            dest.write_bytes(b"y" * (i + 3))
            orig = self.sd / f"o{i}.txt"
            records.append(_record(dest, orig))
            expected.append((str(dest), i + 3, str(orig)))
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        script = self.export("trashlist")
        self.assertNotIn("tl.out", script)
        self.assertIn("adgod_tl_out=$(awk -F\"$ADGOD_TAB\" -v sfile=\"$adgod_tl.s\"", script)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l.split("\t") for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        decoded = [(_b64.b64decode(p[2]).decode(), int(p[1]), _b64.b64decode(p[3]).decode())
                   for p in items]
        self.assertEqual(decoded, expected)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])
        # 输出 awk 失败：回退循环仍输出同样完整结果。
        bindir, log = self._awk_wrapper_conditional("-v sfile=\"$adgod_tl.s\"")
        fb = self.run_script(script, bindir)
        self.assertEqual(fb.returncode, 0, fb.stderr)
        fb_items = [l.split("\t") for l in fb.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        self.assertEqual(len(fb_items), 70)

    def test_round512_rm_list_delete_counts_inline_without_meta_reread(self):
        # 第 512 轮：adgod_rm_list 禁回站删除批处理写入 rmlist/meta 时同步累加计数与字节，
        # xargs rm 成功路径不再回读 meta 文件；meta 仍供失败回退使用。
        self.write_cfg("config.md", "回收站=0\n")
        script = self.export("script", "trash1")
        self.assertIn("then :; adgod_pc=$((adgod_pc+1)); adgod_pb=$((adgod_pb+adgod_sz));", script)
        self.assertIn("if [ \"$adgod_rrc\" = 0 ]; then adgod_on=$((adgod_on+adgod_pc)); adgod_ob=$((adgod_ob+adgod_pb));", script)
        self.assertNotIn("while IFS=' ' read -r adgod_mi adgod_msz", script)
        # 仍保留失败回退分支读取 meta。
        self.assertIn('exec 4< "$adgod_mf"', script)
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

    def test_round511_mv_list_fast_count_captured_without_fast_c_temp(self):
        # 第 511 轮：guilei/mover 批量移动快速路径的计数输出直接命令替换取值，
        # 不再写/读 $adgod_fast.c；大量文件仍整批一次 mv 并统计正确。
        src = self.sd / "Download" / "src511"
        dst = self.sd / "Download" / "dst511"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        for i in range(12):
            (src / f"f{i:02d}.txt").write_text(f"v{i}")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src511|/storage/emulated/0/Download/dst511\n")
        script = self.export("script", "guilei")
        self.assertNotIn("$adgod_fast.c", script)
        self.assertIn('adgod_fco=$(xargs -0 -n 256 sh -c', script)
        self.assertIn('done <<ADGOD_FCS_EOF', script)
        bindir, log = self.wrappers("mv")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=12|0", result.stdout)
        self.assertEqual(list(src.iterdir()), [])
        self.assertEqual(len(list(dst.iterdir())), 12)
        mv_calls = [l for l in log.read_text().splitlines() if l.startswith("mv ")]
        self.assertEqual(len(mv_calls), 1, mv_calls)

    def test_round510_storage_decode_pipes_into_sort_without_joined_temp(self):
        # 第 510 轮：storage 整批解码输出直接管道进 sort 写 $T/sorted，去掉 sizes.joined 与 mv；
        # 解码失败与排序失败错误文案（与退出码）各自保留。
        d = self.sd / "Dir510"
        d.mkdir()
        (d / "f.bin").write_bytes(b"x" * 16)
        script = self.export("script", "storage")
        self.assertNotIn("sizes.joined", script)
        self.assertIn('} | sort -rn > "$T/sorted"', script)
        self.assertIn("[ -s \"$T/dec.fail\" ]", script)
        self.assertIn('sort -rn "$T/sizes" > "$T/sorted" || { echo \'排名生成失败：扫描未完成\'; exit 1; }', script)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(d), result.stdout)
        self.assertIn(" MB ", result.stdout)
        bindir, _log = self.wrappers("sort")
        sw = bindir / "sort"
        sw.write_text("#!/bin/sh\nexit 1\n")
        sw.chmod(0o755)
        bad = self.run_script(script, bindir)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("排名生成失败：扫描未完成", bad.stdout)
        self.assertNotIn(" MB ", bad.stdout)

    def test_round508_storage_path_encoding_and_fail_show_without_temp_files(self):
        # 第 508 轮：storage 回退逐条编码与未完成路径转义都直接经 printf 管道，
        # 不再写/读 $T/dpath 与 $T/failpath 临时文件；-w 回退与失败路径输出不变。
        import shlex
        import shutil
        ok_dir = self.sd / "Ok508"
        ok_dir.mkdir()
        (ok_dir / "f.bin").write_bytes(b"x" * 12)
        bad = self.sd / "Bad\nName\tX508"
        bad.mkdir()
        script = self.export("script", "storage")
        self.assertNotIn('"$T/dpath"', script)
        self.assertNotIn('"$T/failpath"', script)
        self.assertIn('adgod_storage_enc "$d"', script)
        self.assertIn('adgod_storage_show "$d" >&7', script)
        self.assertNotIn("$(adgod_storage_show", script)
        real_base64 = shutil.which("base64")
        real_du = shutil.which("du")
        bindir, log = self.wrappers("base64", "du")
        bw = bindir / "base64"
        bw.write_text("#!/bin/sh\nfor a do [ \"$a\" != \"-w\" ] || exit 1; done\n"
                      f"exec {shlex.quote(real_base64)} \"$@\"\n")
        bw.chmod(0o755)
        dw = bindir / "du"
        dw.write_text("#!/bin/sh\nfor a in \"$@\"; do case \"$a\" in *Bad*) exit 1;; esac; done\n"
                      f"exec {shlex.quote(real_du)} \"$@\"\n")
        dw.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("部分结果", result.stdout)
        self.assertIn("Bad\\nName\\tX508", result.stdout)
        self.assertIn("不可读或测量失败（du退出码 1）", result.stdout)
        self.assertIn(str(ok_dir), result.stdout)
        self.assertNotIn("路径编码失败", result.stdout)

    def test_round498_storage_du_output_captured_without_temp_file(self):
        # 第 498 轮：storageScan 单项 du 输出直接命令替换取值，stderr 丢弃，
        # 不再写/读 $T/du / $T/duerr 临时文件；失败仍按 du 退出码报告。
        script = self.export("script", "storage")
        self.assertIn('adgod_du_out=$(timeout "$adgod_limit" du -sb "$d" 2>/dev/null)', script)
        self.assertIn("sz=''; [ -n \"$adgod_du_out\" ] && sz=${adgod_du_out%%[!0-9]*}", script)
        self.assertNotIn('"$T/du"', script)
        self.assertNotIn('"$T/duerr"', script)
        d = self.sd / "DuTemp"
        d.mkdir()
        (d / "f.bin").write_bytes(b"x" * 12)
        bindir, log = self.wrappers("du")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        ranked = [l for l in result.stdout.splitlines() if " MB " in l]
        self.assertTrue(any(str(d) in l for l in ranked), ranked)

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
        self.assertIn('adgod_storage_enc "$d"', script)
        self.assertNotIn('adgod_storage_enc "$T/dpath" "$T/enc"', script)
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
        self.assertIn('adgod_countv "$L"; total=$ADGOD_COUNT', sjk)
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
        # rm worker + rmdir worker + nested batched rmdir (round 152/168).
        self.assertEqual(len(xargs_calls), 3, calls)
        self.assertEqual(len([l for l in xargs_calls if l.startswith("xargs -0 -n 256 rmdir --")]), 1, calls)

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
        # 第 481 轮：one merged find for junk roots + Android/data caches, one for the empty-dir pass.
        self.assertEqual(len(self.find_calls(log)), 2, self.find_calls(log))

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
        # 第 481 轮：only the merged roots + Android/data caches find remains.
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))

    def test_round481_trash1_merges_junk_and_android_data_cache_finds(self):
        # 第 481 轮：规则垃圾根与 Android/data 外部 cache 合并为一次 find；
        # 同名普通文件 cache 仍不作为目录根被删除。
        script = self.export("script", "trash1")
        self.assertIn("if [ \"$#\" -gt 0 ]; then adgod_timeout 20 find \"$@\" -type f -print0 >> \"$L\"", script)
        self.assertNotIn("adgod_timeout 20 find '" + "/storage/emulated/0/Android/data" + "'/*/cache ", script)
        cache = self.sd / "Android" / "data" / "com.example" / "cache"
        cache.mkdir(parents=True)
        victim = cache / "victim.bin"
        victim.write_bytes(b"v" * 9)
        plain_cache = self.sd / "Android" / "data" / "com.plain" / "cache"
        plain_cache.parent.mkdir(parents=True)
        plain_cache.write_bytes(b"p" * 6)
        tmp = self.sd / "tmp"
        tmp.mkdir()
        junk = tmp / "junk.bin"
        junk.write_bytes(b"j" * 5)
        bindir, log = self.wrappers("find")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|14", result.stdout)
        self.assertFalse(victim.exists())
        self.assertFalse(junk.exists())
        self.assertTrue(plain_cache.exists())
        calls = self.find_calls(log)
        self.assertEqual(len(calls), 2, calls)  # merged roots find + empty-dir find
        merged = [c for c in calls if str(cache) in c]
        self.assertEqual(len(merged), 1, calls)
        self.assertIn("-type f -print0", merged[0])
        self.assertNotIn("-depth", merged[0])

    def test_app_cache_single_find_per_base_and_guards(self):
        # pm missing -> `ls -1` fallback; charset guard skips non-pkg names;
        # self package skipped; a plain file named code_cache is NOT collected
        # (-mindepth 1 mirrors the old [ -d ] guard); both bases scanned.
        # 第 474 轮：两个数据基目录合并为一次 find。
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
        # 第 474 轮：两个 base 的缓存根合并为一次 batched find，仍无逐包 find。
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))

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
        # 第 476 轮：/data/log 并入主 find，主 find + TMP_LOG_FIND = 2 invocations。
        finds = self.find_calls(log)
        self.assertEqual(len(finds), 2, finds)
        main = [c for c in finds if "/data/log" in c]
        self.assertEqual(len(main), 1, finds)
        self.assertIn("-mtime +0", main[0])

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
        # 第 476 轮：/data/log 并入崩溃目录主 find，主 find + TMP_LOG_FIND = 2 invocations。
        finds = self.find_calls(log)
        self.assertEqual(len(finds), 2, finds)
        main = [c for c in finds if "/data/log" in c]
        self.assertEqual(len(main), 1, finds)
        self.assertIn("-mtime +0", main[0])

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
        # 第 488 轮：merged common-dirs + Android/data find.
        self.assertEqual(len(self.find_calls(log)), 1, self.find_calls(log))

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
        # 第 465 轮：直接用 glob 枚举已知缓存根，不再跑 find；仍只有一次批量 du。
        self.assertEqual(len(du_calls), 1, du_calls)
        self.assertEqual(len(self.find_calls(log)), 0, self.find_calls(log))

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
        # 第 475 轮：static find + 一次直接 sh 启动的限时内层 find（无外层 maxdepth 0 find）。
        self.assertEqual(len(self.find_calls(log)), 2, self.find_calls(log))

    def test_round469_thumbclean_enumerates_image_cache_roots_by_glob(self):
        # 第 469 轮：image_manager_disk_cache 根用 5 条 glob 直接枚举，
        # 不再对每个应用目录做 5 次 [ -d ] 探测；结果集合与旧枚举一致。
        script = self.export("script", "thumbclean")
        self.assertIn("/*/image_manager_disk_cache", script)
        self.assertIn("/*/cache/image_manager_disk_cache", script)
        self.assertIn("/*/code_cache/image_manager_disk_cache", script)
        self.assertIn("/*/files/cache/image_manager_disk_cache", script)
        self.assertIn("/*/files/image_manager_disk_cache", script)
        self.assertNotIn("for adgod_ad in", script)
        self.assertNotIn("adgod_img_n", script)
        self.assertIn(
            '[ -d "$adgod_ic" ] && [ ! -L "$adgod_ic" ] || continue; set -- "$@" "$adgod_ic"; done',
            script)

        data = self.sd / "Android" / "data"
        total = 0
        for i in range(300):
            cache = data / f"com.glide.n{i}" / "cache" / "image_manager_disk_cache"
            cache.mkdir(parents=True)
            (cache / "img").write_bytes(b"x" * 3)
            total += 3
        other = data / "com.plain.app" / "image_manager_disk_cache"
        other.mkdir(parents=True)
        (other / "img").write_bytes(b"y" * 4)
        total += 4
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=301|{total}", result.stdout)
        self.assertEqual(list(data.glob("*/**/img")), [])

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
            f"rm -rf {shlex.quote(str(swapped))}\n"
            f": > {shlex.quote(str(swapped))}\n"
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
        self.assertNotIn("sh -c", cachetop)
        self.assertIn('String duOneBatch = "adgod_timeout 20 du -sk \\"$@\\" 2>/dev/null; set --; "', cachetop)
        self.assertNotIn("find /data/data", cachetop)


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
        self.assertIn('xargs -0 -n 256 du -sb < "$adgod_tl.d" > "$adgod_tl.s"', script)
        self.assertIn('adgod_tsn" != "$adgod_tn', script)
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


    def test_round472_apptop_reports_timeout_instead_of_silent_partial_rank(self):
        # 第 472 轮：apptop 改用 adgod_timeout 并把 du 输出写盘，gemit 124 时给出预算提示。
        top = self.export("script", "apptop")
        self.assertIn("adgod_in=$(adgod_timeout 30 du -sk /data/data/* 2>/dev/null); adgod_rc=$?; "
                      "[ \"$adgod_rc\" != 124 ] || adgod_expired=1", top)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", top)
        self.assertNotIn("2>/dev/null | sort -rn", top)

        bindir = self.root / "bin_apptop472"
        bindir.mkdir(exist_ok=True)
        du = bindir / "du"
        du.write_text("#!/bin/sh\nprintf '1024\\t/tmp/part\\n'\nexit 124\n")
        du.chmod(0o755)
        result = self.run_script(top, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("已达单次时间预算", result.stdout)
        self.assertIn("/tmp/part", result.stdout)
        self.assertIn("STAT=0|0", result.stdout)

        # 正常退出（0）不提示预算。
        du.write_text("#!/bin/sh\nprintf '2048\\t/tmp/ok\\n'\nexit 0\n")
        du.chmod(0o755)
        result = self.run_script(top, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("已达单次时间预算", result.stdout)
        self.assertIn("/tmp/ok", result.stdout)

    def test_round473_dbvacuum_and_sjk_drop_per_item_processes(self):
        # 第 473 轮：dbvacuum 去揉每库一次 `| head -n 1`（改 Shell 内建取首行）；
        # sjk 的两个数据基目录合并为一次 find 的多个根。
        vac = self.export("script", "dbvacuum")
        self.assertNotIn("| head -n 1", vac)
        self.assertIn('ok=${ok%%"$ADGOD_LF"*}; ', vac)
        sjk = self.export("script", "sjk")
        self.assertIn('set --; for base in $bases; do [ -d "$base" ] || continue; set -- "$@" "$base"; done; ', sjk)
        self.assertIn('if [ "$#" -gt 0 ]; then adgod_timeout 30 find "$@" -maxdepth 4 -type f', sjk)
        self.assertNotIn('adgod_timeout 30 find "$base"', sjk)

        # dbvacuum：首行 ok 的库才 VACUUM，首行不是 ok 的库跳过。
        import shlex
        base = self.data / "data"
        good = base / "com.good.app" / "databases"
        bad = base / "com.bad.app" / "databases"
        good.mkdir(parents=True)
        bad.mkdir(parents=True)
        (good / "main.db").write_bytes(b"SQLite format 3\x00" + b"g" * 20)
        (bad / "main.db").write_bytes(b"SQLite format 3\x00" + b"b" * 20)
        bindir, log = self.wrappers("stat", "chown", "sh")
        sqlite = bindir / "sqlite3"
        sqlite.write_text(
            "#!/bin/sh\n"
            f"printf 'sqlite3 %s\\n' \"$*\" >> {shlex.quote(str(log))}\n"
            "case \"$2\" in\n"
            "  *integrity_check*) case \"$1\" in\n"
            "    *com.bad.app*) printf 'row 1 missing from index i\\n';;\n"
            "    *) printf 'ok\\n*** in database main ***\\n';;\n"
            "  esac;;\n"
            "  *) :;;\n"
            "esac\n"
            "exit 0\n")
        sqlite.chmod(0o755)
        result = self.run_script(vac, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("VACUUM 1 个数据库", result.stdout)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertIn("跳过(校验失败)", result.stdout)
        calls = log.read_text().splitlines()
        self.assertEqual(sum("integrity_check" in c for c in calls), 2, calls)
        self.assertEqual(sum("VACUUM" in c for c in calls), 1, calls)
        self.assertFalse(any(c.startswith("head ") for c in calls), calls)

        # sjk：两个基目录下的库都被同一次 find 找到。
        for dirpath in (self.user0, self.user_de):
            d = dirpath / "com.two.app" / "databases"
            d.mkdir(parents=True, exist_ok=True)
            (d / "t.db").write_bytes(b"db")
        bindir2, log2 = self.wrappers("find", "sqlite3", "sh")
        result2 = self.run_script(sjk, bindir2)
        self.assertEqual(result2.returncode, 0, result2.stderr)
        self.assertIn("扫描 2 个库", result2.stdout)
        self.assertEqual(len(self.find_calls(log2)), 1, self.find_calls(log2))

    def test_round210_bigfiles_and_apptop_limit_inside_awk_without_head(self):
        big = self.export("script", "bigfiles")
        self.assertNotIn("head -n 100", big)
        self.assertNotIn("$T/top", big)
        self.assertIn("n>=100{exit}", big)
        top = self.export("script", "apptop")
        self.assertNotIn("head -20", top)
        self.assertIn("NR>20{exit}", top)

        bindir, log = self.wrappers("sort")
        du = bindir / "du"
        lines = "".join(f"printf '{i}\\t/tmp/d{i}\\n'\n" for i in range(1, 26))
        du.write_text("#!/bin/sh\n" + lines)
        du.chmod(0o755)
        result = self.run_script(top, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertEqual(result.stdout.count(" MB  /tmp/d"), 40, result.stdout)
        self.assertIn("/tmp/d25", result.stdout)
        self.assertNotIn("/tmp/d1\n", result.stdout)


    def test_round211_thumbclean_batches_image_cache_find_via_exec_plus(self):
        script = self.export("script", "thumbclean")
        self.assertNotIn("xargs -0 -n 256 sh -c '[ $# -gt 0 ] && find", script)
        # 第 477 轮起直接在当前 shell 用 adgod_timeout 8 一次性传入全部缓存根（无 sh -c / 外层 timeout）。
        self.assertIn("adgod_timeout 8 find \"$@\" -type f -print0", script)
        self.assertNotIn("adgod_timeout 15 sh -c", script)
        self.assertNotIn("-maxdepth 0 -exec sh -c", script)
        import shlex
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
        # 第 475/477 轮：静态缩略图 find + 一次直接 adgod_timeout find（无外层 find 与 sh 壳）。
        self.assertEqual(len(finds), 2, finds)
        find_sh = [l for l in calls if l.startswith("sh ") and 'find "$@" -type f -print0' in l]
        self.assertEqual(len(find_sh), 0, calls)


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
        self.assertIn(' sh "$T/n" "$T/shown" {} + 2>/dev/null;', broken)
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
        self.assertIn('exec 3>> "$adgod_tl.d" && exec 4>> "$adgod_tl.m"', script)
        self.assertIn("printf '%s\\000' \"$dest\" >&3", script)
        self.assertIn("printf '%s\\t%s\\n' \"$adgod_d64\" \"$adgod_o64\" >&4", script)
        self.assertIn('done < "$ADGOD_INDEX_FILE"; exec 3>&- 4>&-;', script)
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
        self.write_cfg("config.md", "回收站=0\n")
        script = self.export("script", "trash1")
        self.assertIn('else exec 6>> "$adgod_pf"; exec 7>> "$adgod_mf"; fi;', script)
        self.assertIn('"$f" >&6 2>/dev/null && printf', script)
        self.assertIn('"$adgod_idx" "$adgod_sz" >&7 2>/dev/null; then :;', script)
        self.assertIn("exec 3<&- 6>&- 7>&-; adgod_rrc=0;", script)
        self.assertNotIn('>> "$adgod_pf" 2>/dev/null', script)
        self.assertNotIn('>> "$adgod_mf" 2>/dev/null', script)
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


    def test_round221_rmdir_list_worker_reuses_append_fds_for_lists(self):
        script = self.export("script", "empty")
        self.assertIn('then exec 6>> "$adgod_rd"; exec 7>> "$adgod_rm"; ', script)
        self.assertIn('"$d" >&6 2>/dev/null && printf', script)
        self.assertIn('"$adgod_idx" >&7 2>/dev/null; then c=$((c+1));', script)
        self.assertIn("fi; done; exec 6>&- 7>&-; if [ -s \"$adgod_rd\" ];", script)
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
        src = self.sd / "Download" / "src"
        dst = self.sd / "Download" / "dst"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        for i in range(20):
            (src / f"f{i:02d}.txt").write_text(f"v{i}")
        self.write_cfg("file_sort.md",
                       "/storage/emulated/0/Download/src|/storage/emulated/0/Download/dst\n")
        script = self.export("script", "guilei")
        self.assertIn('then exec 6>> "$adgod_fast"; for f in "$@";', script)
        self.assertIn('if printf', script)
        self.assertIn('"$f" >&6 2>/dev/null; then adgod_fcnt=$((adgod_fcnt+1));', script)
        self.assertIn("fi; done; exec 6>&-; fi; if [ \"$adgod_fopen\" = 1 ] &&", script)
        self.assertNotIn('>> "$adgod_fast" 2>/dev/null', script)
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
        self.assertIn("printf '\\000%s' \"$adgod_pb\" >> \"$adgod_pin\" 2>/dev/null || adgod_pw=0", view)
        self.assertIn("printf '\\000\\000%s' \"$adgod_pb\" >> \"$adgod_pin\" 2>/dev/null || adgod_pw=0", view)
        self.assertIn("else printf '%s' \"$adgod_pb\" >> \"$adgod_pin\" 2>/dev/null || adgod_pw=0; fi", view)
        self.assertNotIn("if [ \"$adgod_pw\" = 1 ]; then printf '%s' \"$adgod_pb\" >> \"$adgod_pin\"", view)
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
        self.assertIn('printf \'%s\\n\' "$d" >&6 || exit 1; done; done; exec 6>&-;', script)
        self.assertNotIn('>> "$T/found" ||', script)
        self.assertIn('exec 6>> "$T/dirs";', scanlist)
        self.assertIn('printf \'%s\\n\' "$f" >&6 || exit 1; done; done; exec 6>&-;', scanlist)
        self.assertNotIn('>> "$T/dirs" ||', scanlist)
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
        self.assertIn("adgod_storage_show \"$d\" >&7", script)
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
        self.assertIn("if [ \"$ADGOD_B64W\" = 1 ]; then adgod_encoded=$(printf '%s' \"$1\" | base64 -w 0 2>/dev/null) || return 1;", tview)
        self.assertIn('if [ "$ADGOD_B64W" = 1 ]; then adgod_ps=$(base64 -w 0 < "$adgod_pin" 2>/dev/null) || adgod_pw=0', tview)
        scan_script = self.export("scanlist", "apkclean")
        # 第 282 轮起勾选协议函数写入单引号库串，静态断言前还原。
        sview = scan_script.replace("'\\''", "'")
        # 第 496 轮：`-w 0` 直入变量，老 base64 回退逐行去 CR 拼接。
        self.assertIn("if [ \"${ADGOD_B64W:-0}\" = 1 ]; then adgod_encoded=$(printf '%s' \"$1\" | base64 -w 0 2>/dev/null) || return 1;", sview)
        self.assertIn('while IFS= read -r adgod_sln || [ -n "$adgod_sln" ]; do adgod_sln=${adgod_sln%"$ADGOD_CR"};', sview)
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
        for needle in (
            'adgod_line_count "$T/found"; adgod_nf=$ADGOD_LINE_COUNT;',
            'adgod_line_count "$T/mt"; adgod_nm=$ADGOD_LINE_COUNT;',
            'adgod_line_count "$T/szs"; adgod_ns=$ADGOD_LINE_COUNT;',
        ):
            self.assertIn(needle, corpse_script)
        for old in ('adgod_nf=$((adgod_nf+1))', 'adgod_nm=$((adgod_nm+1))', 'adgod_ns=$((adgod_ns+1))'):
            self.assertNotIn(old, corpse_script)
        self.write_cfg("config.md", "回收站=1\n")
        trash_script = self.export("script", "trash1")
        tview = trash_script.replace("'\\''", "'")
        self.assertIn(helper, tview)
        # 移动路径只带核心函数：$adgod_pw 计数属于 consume（恢复/清空脚本）。
        self.assertNotIn('adgod_line_count "$adgod_pw.m"', trash_script)
        self.assertIn('adgod_line_count "$adgod_tb.raw"; adgod_ln=$ADGOD_LINE_COUNT;', tview)
        trash_empty = self.export("trashempty")
        self.assertIn('adgod_line_count "$adgod_pw.m"; adgod_pn=$ADGOD_LINE_COUNT', trash_empty)
        self.assertIn('adgod_line_count "$adgod_pw.s"; adgod_psn=$ADGOD_LINE_COUNT', trash_empty)
        for old in ('adgod_pn=$((adgod_pn+1))', 'adgod_psn=$((adgod_psn+1))'):
            self.assertNotIn(old, trash_script)
        trash_list = self.export("trashlist")
        self.assertIn(helper, trash_list)
        self.assertIn('adgod_line_count "$adgod_tl.m"; adgod_tn=$ADGOD_LINE_COUNT;', trash_list)
        self.assertIn('adgod_line_count "$adgod_tl.s"; adgod_tsn=$ADGOD_LINE_COUNT;', trash_list)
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
        result = self.run_script(trash_list, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in items]
        self.assertEqual(decoded, expected)
        wc_l = [l for l in log.read_text().splitlines() if l.startswith("wc -l")]
        self.assertEqual(len(wc_l), 2, wc_l)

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
        self.assertIn('adgod_line_count "$adgod_sout"; adgod_sl=$ADGOD_LINE_COUNT;', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=5|{total}", result.stdout)
        self.assertFalse(any(download.glob("d*.apk")))
        wc_l = [l for l in log.read_text().splitlines() if l.startswith("wc -l")]
        self.assertGreaterEqual(len(wc_l), 1, wc_l)

        # 回收站勾选删除：dest.raw 行数用 wc -l，批量解码与索引写入不变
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
        self.assertIn('adgod_line_count "$adgod_draw"; adgod_ln=$ADGOD_LINE_COUNT;', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|0", result.stdout)
        lines = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                 if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(lines), 4, lines)
        wc_l = [l for l in log.read_text().splitlines() if l.startswith("wc -l")]
        self.assertGreaterEqual(len(wc_l), 1, wc_l)

        # 残留报告：found/mt/szs 行数用 wc -l，统计与体积输出不变
        bindir, log = self._corpse_fixture()
        self.wrappers("wc")
        log.write_text("")
        result = self.run_script(self.export("script", "corpse"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("疑似残留 3 处", result.stdout)
        self.assertIn("大小未知 0 处", result.stdout)
        wc_l = [l for l in log.read_text().splitlines() if l.startswith("wc -l")]
        self.assertEqual(len(wc_l), 3, wc_l)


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
        self.assertIn("FILENAME==ARGV[1]{a[++kn]=$0; next}", script)
        self.assertNotIn('"$ADGOD_SELECTION_DIR/allowed"', script)
        self.assertIn('exec 4< "$ADGOD_SELECTION_DIR/hits" || exit 1;', script)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"STAT=150|{total}", result.stdout)
        self.assertEqual(result.stdout.count("已删除 "), 150, result.stdout[-400:])
        self.assertFalse(any(download.glob("sel*.apk")))
        calls = log.read_text().splitlines()
        greps = [l for l in calls if l.startswith("grep ")]
        self.assertEqual(len(greps), 0, greps)
        awks = [l for l in calls if l.startswith("awk ")]
        self.assertEqual(len(awks), 1, awks)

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
        self.assertEqual(len([l for l in calls2 if l.startswith("grep ")]), 0, calls2)
        self.assertEqual(len([l for l in calls2 if l.startswith("awk ")]), 1, calls2)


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
        self.assertIn("adgod_rmres=\"$ADGOD_SELECTION_DIR/rmres\"", script)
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
            'if adgod_fast_n=$(awk -F"$ADGOD_TAB" -v b64="$adgod_tl.b64"',
            '[ "$adgod_fast_n" -ge 64 ]',
            '{ base64 -d < "$adgod_tl.b64" 2>/dev/null || : > "$adgod_tl.b64fail"; }',
            "tr -s '\\000' '\\000' | xargs -0 -n 256 \"$adgod_self\" -c",
            '[ ! -e "$adgod_tl.b64fail" ] || adgod_fast_ok=0;',
            'adgod_pair_safe \"$adgod_pd\" \"$adgod_po\" && adgod_path_present \"$adgod_pd\"',
            '.work.$$.tl.b64',
            '.work.$$.tl.b64fail',
            '.work.$$.tl.st',
        ):
            self.assertIn(needle, script)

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
        self.assertEqual(sum(1 for l in calls2 if l.startswith("base64 -d")), 0, calls2[:4])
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
        self.assertNotIn('tl.all', script)
        self.assertIn('awk -F"$ADGOD_TAB" -v nrec="$adgod_fast_n"', script)
        self.assertIn('print $2 "\\t" $3', script)
        self.assertIn('s[na]=="1"', script)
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
            'adgod_line_count "$adgod_fres"',
            '.work.$$.fb64',
            '.work.$$.fres',
            'adgod_st=0;',
        ):
            self.assertIn(needle, restore)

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
            'END { print n "|" bad; if (marksf == "" && bad) exit 1 }',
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
            'if adgod_fast_n=$(awk -F"$ADGOD_TAB" -v b64="$adgod_tl.b64"',
            'printf "%sAAAA%sAAAA", d, o > b64',
            'END { if (bad) exit 1; print n }',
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
        self.assertEqual(sum(1 for l in calls if l.startswith("base64 -d")), 0, calls)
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
        self.assertIn('awk -F"$ADGOD_TAB" -v sfile="$adgod_tl.s"', script)
        self.assertIn('BEGIN { while ((getline line < sfile) > 0) sz[++ns]=line; close(sfile) }', script)
        self.assertIn('adgod_tl_out=$(awk -F"$ADGOD_TAB" -v sfile="$adgod_tl.s"', script)
        self.assertIn("then if [ -n \"$adgod_tl_out\" ]; then printf '%s\\n' \"$adgod_tl_out\"; fi; else ", script)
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
        self.assertTrue(any(" -v sfile=" in l for l in awk_calls), awk_calls)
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
            'if cat "$adgod_fnext" >&8 2>/dev/null; then',
            'print "已恢复 " name',
            'print "跳过（回收站对象不存在）" name > errf',
            'END { print n "|" failure > sumf }',
            '-v sumf="$adgod_fsum"',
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
            '-v fres="$adgod_fres" -v mf="$adgod_mf2" -v nextf="$adgod_fnext" -v radd=',
            'if ! cat "$adgod_fnext" >&8 2>/dev/null; then',
            'print d64 "\\t" name > madd',
            'END { print fi "|" nr }',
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
            '-v sfile="$adgod_pw.s" -v sumf="$adgod_psumf"',
            'print "已永久删除 " name',
            'END { print n "|" b > sumf }',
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
        self.assertTrue(any(" -v sumf=" in l for l in log.read_text().splitlines()))
        check(kept, existing, missing)

        kept, expected_out, expected_err, existing, missing = build()
        bindir, log = self._awk_wrapper_conditional("-v sumf=")
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), expected_out)
        self.assertEqual(result.stderr.splitlines(), expected_err)
        self.assertTrue(any(" -v sumf=" in l for l in log.read_text().splitlines()))
        check(kept, existing, missing)

    def test_round260_restore_splits_chunks_concurrently_in_order(self):
        from test_common import record as _record
        restore = self.export("trashrestore")
        for needle in (
            '-v chunkv=128',
            'adgod_chunks=$(( (adgod_fast_n + 127) / 128 ))',
            '( base64 -d < "$adgod_fb64.$adgod_ci" 2>/dev/null | tr -s \'\\000\' \'\\000\' | xargs -0 -n 512',
            'adgod_cj=$((adgod_cj+1))',
            'while [ "$adgod_ci" -lt "$adgod_chunks" ]; do set -- "$@" "$adgod_fres.$adgod_ci"; adgod_ci=$((adgod_ci+1)); done',
            'cat "$@" >> "$adgod_fres" 2>/dev/null',
            'rm -f "$adgod_fb64".* "$adgod_fres".* 2>/dev/null',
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
        # 第 471 轮起改为 3 条 glob 直接枚举缓存根，无逐应用目录循环。
        self.assertNotIn('for adgod_ad in ', script)
        self.assertIn('for adgod_ac in \'/storage/emulated/0/Android/data\'/*/cache ', script)
        self.assertIn("'/storage/emulated/0/Android/data'/*/files/cache; do", script)
        self.assertIn('adgod_timeout 10 find', script)
        self.assertIn('adgod_scan_flush', script)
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
        self.assertTrue(any("Android/data/com.app/cache" in c for c in calls), calls)
        self.assertFalse(any(c.startswith(f"find {self.sd}/Android/data ") for c in calls), calls)

    def test_round261_scan_deadline_returns_partial_progress(self):
        script = self.export("script", "scan")
        (self.sd / ".cache").mkdir()
        (self.sd / ".cache" / "a.tmp").write_bytes(b"a" * 100)
        # 第 488 轮：公共目录并入首批 find，补足 9 个排在 com.app 前的缓存根，
        # 让 com.app 落到下一批（预算到期后跳过）。
        for i in range(9):
            (self.sd / "Android" / "data" / f"com.a{i}" / "cache").mkdir(parents=True)
        cache = self.sd / "Android" / "data" / "com.app" / "cache"
        cache.mkdir(parents=True)
        (cache / "b.tmp").write_bytes(b"b" * 100)
        bindir, log = self._incrementing_date_wrapper(start=1000, step=25)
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
        bindir, log = self._incrementing_date_wrapper(start=1000, step=25)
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
        self.assertIn('for adgod_ac in \'/storage/emulated/0/Android/data\'/*/cache ', script)
        self.assertIn('adgod_timeout 10 find', script)
        # 第 474 轮：空文件/空目录扫描在文件侧 prune 本应用临时目录并排除其目录候选。
        self.assertIn("-mindepth 1 -maxdepth 4 \\( -path '*/.adgod.*' -prune \\) -o -type f -empty", script)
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
        self.assertIn('for adgod_ac in \'/storage/emulated/0/Android/data\'/*/cache ', script)
        self.assertIn("ADGOD_DEADLINE", script)
        self.assertIn("adgod_scan_flush", script)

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
        self.assertEqual(len(calls), 1, calls)  # 第 487 轮：Download 并入缓存批次 find
        self.assertTrue(all("-maxdepth" in c for c in calls), calls)
        self.assertTrue(any("Android/data/com.app/cache" in c for c in calls), calls)
        self.assertFalse(any(c.startswith(f"find {self.sd}/Download {self.sd}/Android/data ") for c in calls), calls)

    def test_round263_thumbclean_targets_known_cache_dirs_only(self):
        script = self.export("script", "thumbclean")
        self.assertNotIn("-maxdepth 4 -type d -name 'image_manager_disk_cache'", script)
        # 第 469 轮起改为 5 条 glob 直接枚举，等价于旧“逐个应用目录探测 5 个已知位置”。
        self.assertIn("for adgod_ic in '/storage/emulated/0/Android/data'/*/image_manager_disk_cache", script)
        self.assertIn("'/storage/emulated/0/Android/data'/*/cache/image_manager_disk_cache", script)
        self.assertNotIn("-maxdepth 0 -exec sh -c", script)
        self.assertNotIn("adgod_timeout 15 sh -c", script)
        self.assertIn("adgod_timeout 8 find \"$@\" -type f -print0", script)
        self.assertIn("ADGOD_DEADLINE", script)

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
        # 第 470 轮起改用 3 条 glob 直接枚举 cache/code_cache/files/cache 根。
        self.assertIn("for adgod_ac in '/storage/emulated/0/Android/data'/*/cache", script)
        self.assertIn("'/storage/emulated/0/Android/data'/*/code_cache", script)
        self.assertIn("'/storage/emulated/0/Android/data'/*/files/cache; do", script)
        self.assertIn("adgod_sel_timeout 10 find", script)
        self.assertIn("ADGOD_SCAN_DONE", script)
        self.assertNotIn("selectionFind", script)
        cache_scan = self.export("scanlist", "cachetop")
        self.assertNotIn("find /data/data", cache_scan)
        self.assertIn("for adgod_cd in /data/data/*/cache /data/data/*/code_cache", cache_scan)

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
        self.assertEqual(len(calls), 1, calls)  # 第 490 轮：Download 并入缓存批次 find
        self.assertTrue(all("-maxdepth" in c for c in calls), calls)
        self.assertTrue(any("Android/data/com.app/cache" in c for c in calls), calls)
        self.assertIn(str(self.sd / "Download"), calls[0])
        self.assertFalse(any(c.startswith(f"find {self.sd}/Android/data ") for c in calls), calls)


    def test_round471_shared_batches_enumerate_cache_roots_by_glob(self):
        # 第 471 轮：androidDataCacheBatches 改用 3 条 glob 枚举缓存根，
        # 不再逐应用目录探测；多应用时仍每 16 根一批 find，全部缓存文件都被清零。
        for task in ("scan", "empty", "logfiles"):
            script = self.export("script", task)
            self.assertNotIn("for adgod_ad in", script, task)
            self.assertIn("for adgod_ac in '/storage/emulated/0/Android/data'/*/cache", script, task)
            self.assertIn("'/storage/emulated/0/Android/data'/*/code_cache", script, task)
            self.assertIn("'/storage/emulated/0/Android/data'/*/files/cache; do", script, task)
            self.assertIn('if [ "$#" -ge 16 ]; then if [ "$(date +%s)" -ge "$ADGOD_DEADLINE" ]', script, task)
            self.assertIn('for adgod_ac in', script, task)

        data = self.sd / "Android" / "data"
        expected = []
        for i in range(20):
            for sub in ("cache", "code_cache"):
                d = data / f"com.g{i:02d}" / sub
                d.mkdir(parents=True)
                f = d / "x.tmp"
                f.write_bytes(b"x" * 2)
                expected.append(f)
        # 同名普通文件（非目录）不得成为扫描根。
        (data / "com.plain").mkdir(parents=True)
        (data / "com.plain" / "cache").write_bytes(b"plain")
        bindir, log = self.wrappers("find")
        result = self.run_script(self.export("script", "scan"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=40|80", result.stdout)
        for f in expected:
            self.assertFalse(f.exists(), str(f))
        self.assertEqual((data / "com.plain" / "cache").read_bytes(), b"plain")
        cache_finds = [c for c in self.find_calls(log) if "com.g" in c]
        self.assertEqual(len(cache_finds), 3, cache_finds)

    def test_round470_logfiles_selection_enumerates_cache_roots_by_glob(self):
        # 第 470 轮：logfiles 勾选扫描的 Android/data 缓存根用 3 条 glob 枚举，
        # 不再逐应用目录探测；同名普通文件仍被跳过，候选集合与旧实现一致。
        script = self.export("scanlist", "logfiles")
        self.assertIn("for adgod_ac in '/storage/emulated/0/Android/data'/*/cache", script)
        self.assertNotIn("for adgod_ad in", script)

        expected = set()
        data = self.sd / "Android" / "data"
        for i in range(40):
            app = data / f"com.t{i:02d}"
            for sub in ("cache", "code_cache", "files/cache"):
                d = app / sub
                d.mkdir(parents=True, exist_ok=True)
                f = d / "old.log"
                f.write_bytes(b"x" * (i + 1))
                self.age_file(f, 9)
                expected.add(str(f))
            fresh = app / "cache" / "new.log"
            fresh.write_bytes(b"n")
        # 同名普通文件（不是目录）不得成为扫描根。
        (data / "com.plain" / "cache").parent.mkdir(parents=True, exist_ok=True)
        (data / "com.plain" / "cache").write_bytes(b"not a dir")

        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        self.assertEqual(self.parse_scan_items(result.stdout), expected)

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
        self.assertIn('ADGOD_RM_TMP="$T" ADGOD_RM_RES="$T/cnt.$$" xargs -0 -n 256 sh -c', script)
        self.assertIn("adgod_dl_now=$(date +%s)", script)
        self.assertIn("PARTIAL=%s|0", script)
        self.assertIn("ADGOD_RM_RES", script)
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
        self.assertIn('ADGOD_RM_TMP="$T" ADGOD_RM_RES="$T/cnt.$$" xargs -0 -n 256 sh -c', script)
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
        self.assertIn('ADGOD_RM_TMP="$T" ADGOD_RM_RES="$T/cnt.$$" xargs -0 -n 256 sh -c', sjk)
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
        marker_rm = 'adgod_mf="$ADGOD_RM_TMP/meta.$$"'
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
        self.assertIn("= 1 ]; then while IFS= read -r adgod_sz; do f=$1; shift;", est)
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
        est_rm = "= 1 ]; then while IFS= read -r adgod_sz; do f=$1; shift;"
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
                self.assertIn(est_mv, est, f"{task}:{trash}")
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
            'adgod_pf="$ADGOD_RM_TMP/rm.$$"',  # adgod_rm_list 删除 worker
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
            self.assertIn(countv_def, sjk, f"sjk:{trash}")
            empty = self.export("script", "empty")
            self.assertIn(rmdir_def, empty, f"empty:{trash}")
            self.assertNotIn(unique_def, empty, f"empty:{trash}")
            scan = self.export("script", "scan")
            self.assertIn(rm_def, scan, f"scan:{trash}")
            self.assertIn(sumv_def, scan, f"scan:{trash}")
            # 勾选删除脚本只用 line_count/pf/tab 与勾选协议库，不再携带其余前奏。
            delete = self.export("delete", "apkclean", "/storage/emulated/0/Download/x.apk")
            self.assertIn(line_def, delete, f"delete:{trash}")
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
        self.assertLess(len(self.export("script", "emptydir")), 2700)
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
            self.assertIn("adgod_skipf || adgod_protected=0;", batch)
            plain = self.export("batch", "scan", "empty")
            self.assertNotIn("ADGOD_WL_LIB=/data/local/tmp", plain, trash)
        # 体积：批量含 trash1 时白名单守卫只一份库（回收站=0：21.5KB，回收站=1：42.0KB）。
        self.write_cfg("config.md", "回收站=0\n")
        self.assertLess(len(self.export("batch", "trash1", "empty")), 21800)
        self.assertLess(len(self.export("batch", "trash1", "scan", "empty")), 24800)
        self.write_cfg("config.md", "回收站=1\n")
        self.assertLess(len(self.export("batch", "trash1", "empty")), 41500)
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
            self.assertIn("adgod_skipf || adgod_protected=0;", t1)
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
        self.assertLess(len(self.export("script", "trash1")), 12500)
        self.assertLess(len(self.export("estimate", "trash1")), 10650)
        self.assertLess(len(self.export("batch", "trash1", "empty")), 21800)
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
            self.assertNotIn("adgod_skipdir() {", t1)
            # rmdir worker 同样只定义一次 adgod_skipdir()。
            empty = self.export("script", "empty")
            self.assertEqual(empty.count("adgod_skipdir() {"), 1, trash)
            self.assertEqual(empty.count("adgod_skipdir && continue"), 2, trash)
        # 体积上限：白名单守卫由两份降为一份定义。
        self.write_cfg("config.md", "回收站=0\n")
        self.assertLess(len(self.export("script", "trash1")), 16000)
        self.assertLess(len(self.export("estimate", "trash1")), 14000)
        self.assertLess(len(self.export("script", "scan")), 7100)
        self.assertLess(len(self.export("script", "empty")), 9750)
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
        self.assertIn('adgod_pre_sum=$(awk -F"$ADGOD_TAB" -v marksf="$adgod_marks_file"', empty)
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
        self.assertIn("adgod_line_count() {", move_script)
        for miss in (".work.$$.tl.d", ".work.$$.purge.d", ".work.$$.fb64", ".work.$$.fres"):
            self.assertNotIn(miss, move_script, miss)
        for task in ("memtrim", "f2fs", "dex2", "sjk", "guilei", "mover", "emptydir"):
            s = self.export("script", task)
            self.assertIn(".work.$$.in", s, task)
            self.assertNotIn("adgod_line_count() {", s, task)
            for miss in (".work.$$.tb.in", ".work.$$.tl.d", ".work.$$.purge.d", ".work.$$.fres"):
                self.assertNotIn(miss, s, f"{task}:{miss}")
        self.assertLess(len(self.export("script", "memtrim")), 16000)
        self.assertLess(len(self.export("script", "dex2")), 17000)
        self.assertLess(len(self.export("script", "emptydir")), 17700)
        restore = self.export("trashrestore")
        empty = self.export("trashempty")
        for s, name in ((restore, "trashrestore"), (empty, "trashempty")):
            self.assertIn("adgod_line_count() {", s, name)
            self.assertIn(".work.$$.purge.d", s, name)
            self.assertIn(".work.$$.fb64.", s, name)
            for miss in (".work.$$.tb.in", ".work.$$.tl.d"):
                self.assertNotIn(miss, s, f"{name}:{miss}")
        self.assertLess(len(restore), 31400)
        self.assertLess(len(empty), 32500)
        tl = self.export("trashlist")
        self.assertIn("adgod_line_count() {", tl)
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

    def test_round458_selection_find_prunes_trash_subtree(self):
        # 第 458 轮：勾选扫描的 find 在候选条件前 prune 回收站目录，
        # 不再进入已排除的回收站子树遍历（预估/删选中被墙掉的大文件不再被 find 读取）。
        script = self.export("scanlist", "apkclean")
        self.assertIn("\\( -path '*/.adgod-trash' -prune \\) -o -type f", script)
        self.assertNotIn("! -path '*/.adgod-trash*'", script)
        old = self.export("scanlist", "oldfile")
        self.assertIn("\\( -path '*/.adgod-trash' -prune \\)", old)
        logfiles = self.export("scanlist", "logfiles")
        self.assertIn("-maxdepth 6 \\( -path '*/.adgod-trash' -prune \\) -o -type f", logfiles)
        self.assertIn("\\( -path '*/.adgod-trash' -prune \\) -o -type l",
                      self.export("scanlist", "brokenlink"))

        import shlex
        import shutil
        download = self.sd / "Download"
        download.mkdir(parents=True)
        keep = download / "keep.apk"
        keep.write_bytes(b"k")
        trash = download / ".adgod-trash"
        deep = trash / "obj" / "deep.apk"
        deep.parent.mkdir(parents=True)
        deep.write_bytes(b"x")
        bindir = self.root / "bin"
        bindir.mkdir(exist_ok=True)
        searchlog = self.root / "search.log"
        real_find = shutil.which("find")
        wrapper = bindir / "find"
        wrapper.write_text("#!/bin/sh\nexec " + shlex.quote(real_find)
                           + " -D search \"$@\" 2>>" + shlex.quote(str(searchlog)) + "\n")
        wrapper.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(keep)})
        visited = searchlog.read_text(encoding="utf-8", errors="replace")
        self.assertIn(str(trash), visited)
        self.assertNotIn(str(deep), visited)
        self.assertNotIn(str(trash / "obj"), visited)

    def test_round460_report_line_filters_newline_filenames(self):
        # 第 460 轮：报告任务直接读 `大小\t路径\n` 中间文件；文件名内的换行会把一条记录
        # 拆成两行，续行曾被当作额外文件计入 STAT。只保留“数字大小 + 绝对路径”的完整行。
        self.write_cfg("scan.md", "大文件阈值MB=1\n旧文件天数=90\n截图天数=180\n")
        big_dir = self.sd / "bigs"
        big_dir.mkdir(parents=True)
        for name, size in (("a.bin", 1200000), ("b.bin", 1300000), ("w\n9\tevil.bin", 1200000)):
            (big_dir / name).write_bytes(b"x" * size)
        big_script = self.export("script", "bigfiles")
        self.assertIn("$1 !~ /^[0-9]+$/ || $2 !~ /^\\//", big_script)
        self.assertNotIn("$1 ~ /^[0-9]+$/ && $2 ~ /^\\//", big_script)
        result = self.run_script(big_script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=3|3700000", result.stdout)
        self.assertNotIn("evil.bin", result.stdout)
        fallback = self.run_script("ADGOD_PF=0; " + big_script)
        self.assertEqual(fallback.returncode, 0, fallback.stderr)
        self.assertEqual(result.stdout, fallback.stdout)

        download = self.sd / "Download"
        download.mkdir()
        old_ok = download / "old-ok.bin"
        old_weird = download / "old\n5\tevil.bin"
        for p in (old_ok, old_weird):
            with p.open("wb") as f:
                f.truncate(11 * 1024 * 1024)
            self.age_file(p, 120)
        old_script = self.export("script", "oldfile")
        self.assertIn("$1 !~ /^[0-9]+$/ || $2 !~ /^\\//", old_script)
        old = self.run_script(old_script)
        self.assertEqual(old.returncode, 0, old.stderr)
        total = 2 * 11 * 1024 * 1024
        self.assertIn(f"旧文件 2 个，共 {total} 字节", old.stdout)
        self.assertIn(f"STAT=2|{total}", old.stdout)
        self.assertNotIn("evil.bin", old.stdout)

        dup_script = self.export("script", "dupscan")
        self.assertIn("$1 !~ /^[a-f0-9]+$/ || $2 !~ /^[0-9]+$/ || $3 !~ /^\\//", dup_script)

    def test_round462_whole_storage_scans_prune_trash_subtree(self):
        # 第 462 轮：全盘/大目录报告与删除任务在 find 条件前 prune 回收站目录，
        # 不只为输出加 ! -path 过滤（旧做法仍会遍历并 stat 回收站里的大量已删文件）。
        self.write_cfg("scan.md", "重复最小MB=1\n大文件阈值MB=1\n旧文件天数=90\n截图天数=180\n")
        scripts = {
            "bigfiles": self.export("script", "bigfiles"),
            "dupscan": self.export("script", "dupscan"),
            "oldfile": self.export("script", "oldfile"),
            "apkclean": self.export("script", "apkclean"),
        }
        for name, script in scripts.items():
            self.assertIn("\\( -path '*/.adgod-trash' -prune \\) -o -type f", script, name)
            self.assertNotIn("! -path '*/.adgod-trash/*'", script, name)
        # logfiles 保留 -mindepth 1 -maxdepth 6 -type f 的命令行约定（回归断言）。
        log_script = self.export("script", "logfiles")
        self.assertIn("-mindepth 1 -maxdepth 6 -type f", log_script)

        big_a = self.sd / "dup-a.bin"
        big_b = self.sd / "dup-b.bin"
        payload = b"z" * 1200000
        for p in (big_a, big_b):
            p.write_bytes(payload)
        trash = self.sd / ".adgod-trash"
        deep_big = trash / "obj" / "deep-big.bin"
        deep_big.parent.mkdir(parents=True)
        deep_big.write_bytes(payload)
        download = self.sd / "Download"
        download.mkdir()
        keep_apk = download / "keep.apk"
        keep_apk.write_bytes(b"k")
        deep_apk = download / ".adgod-trash" / "deep" / "hidden.apk"
        deep_apk.parent.mkdir(parents=True)
        deep_apk.write_bytes(b"x")
        old_log = download / "old.log"
        old_log.write_bytes(b"l" * 7)
        self.age_file(old_log, 9)
        import shlex
        import shutil
        bindir = self.root / "bin_prune462"
        bindir.mkdir(exist_ok=True)
        searchlog = self.root / "search462.log"
        real_find = shutil.which("find")
        wrapper = bindir / "find"
        wrapper.write_text("#!/bin/sh\nexec " + shlex.quote(real_find)
                           + " -D search \"$@\" 2>>" + shlex.quote(str(searchlog)) + "\n")
        wrapper.chmod(0o755)

        for name in ("bigfiles", "dupscan", "oldfile", "apkclean"):
            searchlog.write_text("")
            result = self.run_script(scripts[name], bindir)
            self.assertEqual(result.returncode, 0, (name, result.stderr))
            visited = searchlog.read_text(encoding="utf-8", errors="replace")
            self.assertNotIn("deep-big.bin", visited, name)
            self.assertNotIn("hidden.apk", visited, name)
        self.assertNotIn("deep-big.bin", self.run_script(scripts["bigfiles"]).stdout)

    def test_round466_cachetop_selection_enumerates_known_roots_without_find(self):
        # 第 466 轮：勾选扫描 cachetop 也用 glob 枚举已知缓存根，不再对应用树 find；
        # 跳过非目录与符号链接，仍然只收入 TOP30 且输出 ADGOD_SCAN_DONE。
        script = self.export("scanlist", "cachetop")
        self.assertNotIn("find /data/data", script)
        self.assertIn("for adgod_cd in /data/data/*/cache /data/data/*/code_cache", script)
        self.assertIn("printf '%s\\0' \"$adgod_cd\" >&6", script)
        internal = self.data / "data"
        good = internal / "com.good" / "cache"
        good.mkdir(parents=True)
        (good / "blob").write_bytes(b"G" * (1200 * 1024))
        code = internal / "com.good" / "code_cache"
        code.mkdir(parents=True)
        (code / "blob").write_bytes(b"C" * (1100 * 1024))
        skip = internal / "com.good" / "files" / "cache"
        skip.mkdir(parents=True)
        (skip / "blob").write_bytes(b"S" * (2000 * 1024))
        link_target = self.sd / "outside_target_cache"
        link_target.mkdir(parents=True)
        (link_target / "blob").write_bytes(b"L" * (3000 * 1024))
        link = internal / "com.link" / "cache"
        link.parent.mkdir(parents=True)
        link.symlink_to(link_target)
        bindir, log = self.wrappers("du", "find")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(good), str(code)})
        self.assertEqual(self.find_calls(log), [])

    def test_round465_cachetop_enumerates_known_roots_without_find(self):
        # 第 465 轮：恢复并强化缓存排行：glob 枚举已知 cache/code_cache 根，不再对
        # /data/data 与 Android/data 跑整树 find；32 个根一批 du，批前检查 70 秒预算。
        script = self.export("script", "cachetop")
        self.assertNotIn("find /data/data", script)
        self.assertNotIn("find '" + str(self.sd) + "/Android/data'", script)
        self.assertIn("for adgod_cd in /data/data/*/cache /data/data/*/code_cache", script)
        self.assertIn("if [ \"$#\" -ge 32 ]", script)
        self.assertIn("ADGOD_DEADLINE", script)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", script)

        internal = self.data / "data"
        roots = []
        for i in range(36):
            d = internal / f"com.batch{i:02d}" / ("cache" if i % 2 == 0 else "code_cache")
            d.mkdir(parents=True)
            (d / "blob").write_bytes(b"B" * (1100 * 1024))
            roots.append(d)
        # files/cache 与非缓存目录不在枚举范围。
        skip = internal / "com.skip" / "files" / "cache"
        skip.mkdir(parents=True)
        (skip / "blob").write_bytes(b"S" * (2000 * 1024))
        bindir, log = self.wrappers("du", "find")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertNotIn("com.skip", result.stdout)
        du_calls = [l for l in log.read_text().splitlines() if l.startswith("du ")]
        self.assertEqual(len(du_calls), 2, du_calls)
        self.assertTrue(all("du -sk " in l for l in du_calls), du_calls)
        self.assertEqual(self.find_calls(log), [])

        bindir_dead, _log_dead = self._incrementing_date_wrapper(start=1000, step=200)
        du_dead = bindir_dead / "du"
        du_dead.write_text("#!/bin/sh\nexit 0\n")
        du_dead.chmod(0o755)
        r_dead = self.run_script(script, bindir_dead)
        self.assertEqual(r_dead.returncode, 0, r_dead.stderr)
        self.assertIn("已达单次时间预算，已返回部分结果，剩余项目下次继续", r_dead.stdout)
        self.assertIn("STAT=0|0", r_dead.stdout)

    def test_round464_brokenlink_scan_prunes_trash(self):
        # 第 464 轮：失效链接报告扫描与勾选扫描一致，在 .adgod-trash 处 prune，
        # 回收站内的符号链接既不计入也不被展示。
        script = self.export("script", "brokenlink")
        self.assertIn("\\( -path '*/.adgod-trash*' -prune \\) -o -type l -exec sh -c ", script)
        links = self.sd / "links"
        links.mkdir()
        (links / "live").symlink_to(self.sd / "links")
        (links / "broken").symlink_to(self.sd / "missing")
        trash = self.sd / ".adgod-trash" / "obj"
        trash.mkdir(parents=True)
        (trash / "broken").symlink_to(self.sd / "missing_trash")

        import shlex
        import shutil
        bindir = self.root / "bin_prune464"
        bindir.mkdir(exist_ok=True)
        searchlog = self.root / "search464.log"
        real_find = shutil.which("find")
        wrapper = bindir / "find"
        wrapper.write_text("#!/bin/sh\nexec " + shlex.quote(real_find)
                           + " -D search \"$@\" 2>>" + shlex.quote(str(searchlog)) + "\n")
        wrapper.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertIn("共 1 个失效链接", result.stdout)
        self.assertNotIn("missing_trash", result.stdout)
        visited = searchlog.read_text(encoding="utf-8", errors="replace")
        self.assertNotIn(".adgod-trash/obj", visited)
        self.assertIn(str(links / "broken"), visited)

    def test_round463_emptydir_prunes_protected_subtrees(self):
        # 第 463 轮：emptydir 的全存储 find 在受保护目录（回收站/Android/DCIM/Pictures/
        # Movies/Music）处 prune，不再遍历相册/视频/应用数据子树，同时保留深度 >=2 语义。
        script = self.export("script", "emptydir")
        self.assertIn("\\( -path '*/.adgod-trash*'", script)
        self.assertIn("\\) -prune -o -type d -empty -path", script)
        self.assertIn("-path '/storage/emulated/0/*/*'", script)
        self.assertNotIn("-depth -mindepth 2", script)

        cases = [
            self.sd / "DCIM" / "Camera" / "empty",
            self.sd / "Pictures" / "Screenshots" / "empty",
            self.sd / "Movies" / "trip" / "empty",
            self.sd / "Music" / "album" / "empty",
            self.sd / "Android" / "data" / "com.x" / "empty",
            self.sd / ".adgod-trash" / "obj" / "empty",
        ]
        for p in cases:
            p.mkdir(parents=True)
        normal = self.sd / "Download" / "deep" / "empty"
        normal.mkdir(parents=True)
        top = self.sd / "TopEmpty"
        top.mkdir()

        import shlex
        import shutil
        bindir = self.root / "bin_prune463"
        bindir.mkdir(exist_ok=True)
        searchlog = self.root / "search463.log"
        real_find = shutil.which("find")
        wrapper = bindir / "find"
        wrapper.write_text("#!/bin/sh\nexec " + shlex.quote(real_find)
                           + " -D search \"$@\" 2>>" + shlex.quote(str(searchlog)) + "\n")
        wrapper.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|0", result.stdout)
        self.assertFalse(normal.exists())
        self.assertFalse((self.sd / "Download" / "deep").exists())
        for p in cases:
            self.assertTrue(p.exists(), str(p))
        self.assertTrue(top.exists())
        visited = searchlog.read_text(encoding="utf-8", errors="replace")
        for name in ("DCIM/Camera", "Pictures/Screenshots", "Movies/trip", "Music/album",
                     "Android/data", ".adgod-trash/obj"):
            self.assertNotIn(name, visited, name)
        self.assertIn(str(normal), visited)

    def test_round468_shared_scans_prune_own_work_dirs(self):
        # 第 468 轮：本应用 `.adgod*` 临时目录在共享扫描里 prune，不再深入遍历、也不进入候选；
        # 同级普通文件仍按原规则处理。
        script = self.export("script", "scan")
        self.assertIn("\\( -path '*/.adgod.*' -prune \\) -o -type f ", script)
        self.assertNotIn("! -path '*/.adgod.*'", script)
        system = self.export("script", "system")
        self.assertIn("\\( -path '*/.adgod.*' -prune \\) -o -type f ", system)
        self.assertNotIn("! -path '*/.adgod.*'", system)

        work = self.restricted / ".adgod.468"
        work.mkdir(parents=True)
        (work / "left.tmp").write_bytes(b"x")
        plain = self.restricted / "keep.log"
        plain.write_bytes(b"y")
        nested = self.sd / "Download" / ".tmp" / ".adgod.7"
        nested.mkdir(parents=True)
        (nested / "inner.log").write_bytes(b"z")
        sibling = self.sd / "Download" / ".tmp" / "sibling.log"
        sibling.write_bytes(b"w")

        import shlex
        import shutil
        bindir = self.root / "bin_prune468"
        bindir.mkdir(exist_ok=True)
        searchlog = self.root / "search468.log"
        real_find = shutil.which("find")
        wrapper = bindir / "find"
        wrapper.write_text("#!/bin/sh\nexec " + shlex.quote(real_find)
                           + " -D search \"$@\" 2>>" + shlex.quote(str(searchlog)) + "\n")
        wrapper.chmod(0o755)
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|2", result.stdout)
        self.assertTrue((work / "left.tmp").exists())
        self.assertTrue((nested / "inner.log").exists())
        self.assertFalse(plain.exists())
        self.assertFalse(sibling.exists())
        visited = searchlog.read_text(encoding="utf-8", errors="replace")
        self.assertNotIn(str(work / "left.tmp"), visited)
        self.assertNotIn(str(nested / "inner.log"), visited)
        self.assertIn(str(plain), visited)

    def test_round474_app_cache_merges_bases_and_empty_prunes_work_dirs(self):
        # 第 474 轮：应用缓存两个数据基目录合并为一次 find；空文件清理在文件扫描 prune
        # 本应用 .adgod* 临时目录，并在空目录候选里排除它们（不再清理自己的临时空目录）。
        good = self.user0 / "com.good.app" / "cache"
        good.mkdir(parents=True)
        (good / "a").write_bytes(b"a" * 7)
        other = self.user_de / "com.good.app" / "cache"
        other.mkdir(parents=True)
        (other / "b").write_bytes(b"b" * 9)
        bindir, log = self.wrappers("find")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.good.app\\n'\n")
        pm.chmod(0o755)
        result = self.run_script(self.export("script", "app"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|16", result.stdout)
        self.assertFalse((good / "a").exists())
        self.assertFalse((other / "b").exists())
        finds = [c for c in self.find_calls(log) if "com.good.app" in c]
        self.assertEqual(len(finds), 1, finds)
        self.assertIn(str(self.user0), finds[0])
        self.assertIn(str(self.user_de), finds[0])

        est = self.export("estimate", "empty")
        self.assertGreaterEqual(est.count("\\( -path '*/.adgod.*' -prune \\) -o -type f -empty ! -name '.nomedia'"), 2, est)
        self.assertNotIn("-type f -empty ! -name '.nomedia' ! -path '*/.adgod.*'", est)
        self.assertIn("-type d -empty ! -path '*/.adgod.*'", est)
        self.assertLess(len(self.export("script", "empty")), 9750)

        work = self.sd / ".cache" / ".adgod.474"
        work.mkdir(parents=True)
        keep_file = work / "keep.tmp"
        keep_file.write_bytes(b"")
        keep_dir = work / "sub"
        keep_dir.mkdir()
        normal = self.sd / ".cache" / "empty.tmp"
        normal.write_bytes(b"")
        result = self.run_script(est)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        self.assertTrue(keep_file.exists())
        self.assertTrue(keep_dir.exists())
        self.assertTrue(normal.exists())

    def test_round475_thumbclean_drops_launcher_find(self):
        # 第 475 轮：去掉外层 `find -maxdepth 0 -exec sh -c ... {} +` 启动器；
        # 第 477 轮：再去掉 sh -c 与多余的外层 timeout 15，所有缓存根仍在同一次 find 中处理。
        script = self.export("script", "thumbclean")
        self.assertNotIn("-maxdepth 0 -exec", script)
        self.assertNotIn("adgod_timeout 15 sh -c", script)
        self.assertIn("adgod_timeout 8 find \"$@\" -type f -print0", script)
        for app in ("com.a", "com.b"):
            d = self.sd / "Android" / "data" / app / "cache" / "image_manager_disk_cache"
            d.mkdir(parents=True)
            (d / "img").write_bytes(b"i" * 3)
        bindir, log = self.wrappers("find", "timeout")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|6", result.stdout)
        finds = self.find_calls(log)
        self.assertEqual(len(finds), 2, finds)
        inner = [c for c in finds if "image_manager" in c]
        self.assertEqual(len(inner), 1, inner)
        self.assertIn("com.a/cache/image_manager_disk_cache", inner[0])
        self.assertIn("com.b/cache/image_manager_disk_cache", inner[0])
        # 第 477 轮：内层 find 只由一次 timeout 8 启动，不再有 sh 外壳与 timeout 15。
        calls = log.read_text().splitlines()
        self.assertEqual(len([c for c in calls if c.startswith("timeout 15 ")]), 0, calls)
        timeouts = [c for c in calls if c.startswith("timeout 8 find ")]
        self.assertEqual(len(timeouts), 1, timeouts)

    def test_round477_thumbclean_inner_find_without_sh_shell(self):
        # 第 477 轮：当前 shell 直接 adgod_timeout 8 find（能力判断在 helper 内），
        # 不再起 sh -c 壳，也不再叠加外层 timeout 15。
        script = self.export("script", "thumbclean")
        self.assertNotIn("adgod_timeout 15", script)
        self.assertIn("elif [ \"$#\" -gt 0 ]; then adgod_timeout 8 find \"$@\" -type f -print0", script)
        for app in ("com.a", "com.b"):
            d = self.sd / "Android" / "data" / app / "image_manager_disk_cache"
            d.mkdir(parents=True)
            (d / "img").write_bytes(b"i" * 3)
        bindir, log = self.wrappers("find", "timeout", "sh")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=2|6", result.stdout)
        calls = log.read_text().splitlines()
        self.assertFalse(any(c.startswith("sh ") and 'find "$@" -type f -print0' in c for c in calls), calls)
        self.assertEqual(len([c for c in calls if c.startswith("timeout 15 ")]), 0, calls)
        self.assertEqual(len([c for c in calls if c.startswith("timeout 8 find ")]), 1, calls)

    def test_round476_log_dir_merged_into_main_finds(self):
        # 第 476 轮：/data/log 只收 1 天前日志的条件作为谓词并入主 find，
        # 不再单独启动 find；近期日志与其它根文件口径不变。
        now = __import__("time").time()
        old = now - 2 * 86400
        datalog = self.data / "log"
        datalog.mkdir(parents=True)
        (datalog / "old.log").write_bytes(b"o" * 11)
        (datalog / "new.log").write_bytes(b"n" * 13)
        os.utime(datalog / "old.log", (old, old))
        os.utime(datalog / "new.log", (now, now))
        dropbox = self.data / "system" / "dropbox"
        dropbox.mkdir(parents=True)
        (dropbox / "fresh.bin").write_bytes(b"d" * 17)
        os.utime(dropbox / "fresh.bin", (now, now))
        for task in ("logcat", "system"):
            script = self.export("script", task)
            self.assertIn("! -path '/data/log/*' -o -mtime +0", script)
            bindir, log = self.wrappers("find")
            if log.exists():
                log.unlink()
            result = self.run_script(script, bindir)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("STAT=2|28", result.stdout)
            self.assertFalse((datalog / "old.log").exists())
            self.assertTrue((datalog / "new.log").exists())
            self.assertFalse((dropbox / "fresh.bin").exists())
            finds = self.find_calls(log)
            self.assertEqual(len(finds), 2, finds)
            main = [c for c in finds if "/data/log" in c]
            self.assertEqual(len(main), 1, finds)
            # 恢复 fixture，供 system 用量复测。
            (datalog / "old.log").write_bytes(b"o" * 11)
            os.utime(datalog / "old.log", (old, old))
            (dropbox / "fresh.bin").write_bytes(b"d" * 17)
            os.utime(dropbox / "fresh.bin", (now, now))

    def test_round478_memtrim_reads_meminfo_without_awk(self):
        # 第 478 轮：MemAvailable 用 shell 内建 read 读取，去掉前后两次 awk 子进程。
        script = self.export("script", "memtrim")
        self.assertNotIn("awk '/MemAvailable/", script)
        self.assertIn("adgod_mem() { adgod_ma=''; while read -r adgod_mk adgod_mv adgod_mr; do", script)
        self.assertEqual(script.count("adgod_mem; "), 2, script)
        self.assertIn("done < /proc/meminfo 2>/dev/null", script)
        bindir, log = self.wrappers("awk")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("可用内存 ", result.stdout)
        self.assertIn("MB -> ", result.stdout)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertFalse(log.exists(), log.read_text() if log.exists() else "")

    def test_round528_rmdir_list_skips_verify_loop_when_batch_succeeds(self):
        # 第 528 轮：rmdir_list 执行 worker 在 xargs rmdir 全部成功时直接累加候选计数，
        # 不再逐项检查存在性；任一 rmdir 失败（如竞态/权限）才回退原存在性校验。
        import shutil
        script = self.export("script", "empty")
        self.assertIn("exec 7>> \"$adgod_rm\"; c=0; ", script)
        self.assertIn('[ "$q" = 1 ] || adgod_rdn=$((adgod_rdn+c)); fi;', script)
        self.assertIn('if [ "$q" = 1 ] && [ -s "$adgod_rm" ]; then', script)
        parent = self.sd / ".cache"
        ok_dirs = []
        for i in range(5):
            d = parent / f"ok{i}"
            d.mkdir(parents=True)
            ok_dirs.append(d)
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=5|0", result.stdout)
        for d in ok_dirs:
            self.assertFalse(d.exists(), d)
        # rmdir 失败：回退存在性校验，失败的目录保留且不计入成功数。
        for name in ("a_ok", "keepme", "b_ok"):
            d = parent / name
            d.mkdir(parents=True)
        bindir, _log = self.wrappers("rmdir")
        real = shutil.which("rmdir")
        wrapper = bindir / "rmdir"
        wrapper.write_text("#!/bin/sh\nrc=0\nfor a in \"$@\"; do\n"
                           "  case \"$a\" in --) ;; *keepme*) rc=1;; *) '" + real + "' -- \"$a\" || rc=1;; esac\n"
                           "done\nexit $rc\n")
        wrapper.chmod(0o755)
        failed = self.run_script(script, bindir)
        self.assertEqual(failed.returncode, 0, failed.stderr)
        self.assertIn("STAT=2|0", failed.stdout)
        self.assertTrue((parent / "keepme").exists())
        self.assertFalse((parent / "a_ok").exists())
        self.assertFalse((parent / "b_ok").exists())

    def test_round527_restore_concats_chunks_with_single_cat(self):
        # 第 527 轮：回收站恢复快路径把各 chunk 结果用一次 cat 合并，临时分片一次 rm 清理；
        # 合并顺序与恢复结果不变。
        from test_common import record as _record
        restore = self.export("trashrestore")
        self.assertNotIn('cat "$adgod_fres.$adgod_ci"', restore)
        self.assertIn('cat "$@" >> "$adgod_fres" 2>/dev/null', restore)
        self.assertIn('rm -f "$adgod_fb64".* "$adgod_fres".* 2>/dev/null', restore)
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        records, pairs = [], []
        for i in range(200):
            dest = trash / f"k{i}"
            orig = self.sd / "restored" / f"f{i}.txt"
            dest.write_bytes(b"k%d" % i)
            records.append(_record(dest, orig))
            pairs.append((dest, orig, b"k%d" % i))
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        bindir, log = self.wrappers("base64", "cat")
        log.write_text("")
        result = self.run_script(restore, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=200|0", result.stdout)
        for dest, orig, payload in pairs:
            self.assertFalse(dest.exists(), dest)
            self.assertEqual(orig.read_bytes(), payload)
        cats = [l for l in log.read_text().splitlines() if l.startswith("cat ")]
        self.assertEqual(len(cats), 3, cats)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round526_trash_list_drops_worker_count_file_and_sum_loop(self):
        # 第 526 轮：回收站列表快路径不再让每个 worker 写 tl.cnt、父 shell 再求和；
        # 残留检测由 st 行数与预扫描记录数一致 + worker 退出码保证，列表结果与清理不变。
        import base64 as _b64
        from test_common import record as _record
        script = self.export("trashlist")
        self.assertNotIn("tl.cnt", script)
        self.assertNotIn("adgod_cf", script)
        self.assertNotIn("adgod_fast_sum", script)
        self.assertIn('.work.$$.tl.st', script)
        worker = script.split("adgod_st=$1; adgod_dl=$2; shift 2;", 1)
        self.assertEqual(len(worker), 2)
        self.assertNotIn("printf '%s\\n' \"$#\"", worker[1])
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        records, expected = [], []
        for i in range(70):
            dest = trash / f"w{i}"
            orig = self.sd / f"orig {i}\t名.txt"
            records.append(_record(dest, orig))
            if i != 3:
                dest.write_bytes(b"x" * (i + 2))
                expected.append((str(dest), i + 2))
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        decoded = [(_b64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in items]
        self.assertEqual(decoded, expected)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round525_pm_list_feeds_pkg_lines_via_heredoc_without_pipeline(self):
        # 第 525 轮：app/dex2 先捕获 pm 输出再经 here-doc 喂给 adgod_pkg_lines，
        # 去掉 `pm | adgod_pkg_lines` 管道，保留去 package: 前缀与行尾 CR 清理。
        for task in ("app", "dex2"):
            script = self.export("script", task)
            self.assertNotIn("| adgod_pkg_lines", script)
            self.assertIn("adgod_pm() { adgod_pkg_lines <<ADGOD_E", script)
            self.assertIn("$(adgod_timeout 10 pm list packages -3 2>/dev/null)", script)
            self.assertIn("adgod_pkgs=$(adgod_pm);", script)
        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=com.test.*\n强制重新编译=1\n加速编译=0\n")
        bindir, log = self.wrappers("date")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.test.app\\r\\npackage:com.skip.app\\r\\npackage:com.adgod.app\\r\\n'\n")
        pm.chmod(0o755)
        cmd = bindir / "cmd"
        cmd.write_text("#!/bin/sh\nprintf 'cmd %s\\n' \"$*\" >> '" + str(log) + "'\nexit 0\n")
        cmd.chmod(0o755)
        result = self.run_script(self.export("script", "dex2"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        cmds = [l for l in log.read_text().splitlines() if l.startswith("cmd ")]
        self.assertEqual(len(cmds), 1, cmds)
        for c in cmds:
            self.assertIn("com.test.app", c)
            self.assertNotIn("com.skip.app", c)
            self.assertNotIn("com.adgod.app", c)
            self.assertNotIn("package:", c)

    def test_round497_pm_list_pipes_directly_into_pkg_lines(self):
        # 第 497 轮：app/dex2 把 `pm list packages -3` 输出直接管道给 adgod_pkg_lines，
        # 不再落 pkgs.raw / pmraw 中间文件；包名前缀与行尾 CR 清理行为不变。
        for task in ("app", "dex2"):
            script = self.export("script", task)
            self.assertIn("adgod_pm() { adgod_pkg_lines <<ADGOD_E", script)
            self.assertIn("adgod_pkgs=$(adgod_pm);", script)
            self.assertNotIn("| adgod_pkg_lines", script)
            self.assertNotIn("pkgs.raw", script)
            self.assertNotIn("pmraw", script)
            self.assertIn("adgod_pkg_lines() { while IFS= read -r adgod_pl || [ -n \"$adgod_pl\" ]; do", script)
        self.write_cfg("dex2oat.md",
                       "编译模式=speed-profile\n编译应用=com.test.*\n强制重新编译=1\n加速编译=0\n")
        bindir, log = self.wrappers("date")
        pm = bindir / "pm"
        pm.write_text("#!/bin/sh\nprintf 'package:com.test.app\\r\\npackage:com.skip.app\\r\\npackage:com.adgod.app\\r\\n'\n")
        pm.chmod(0o755)
        cmd = bindir / "cmd"
        cmd.write_text("#!/bin/sh\nprintf 'cmd %s\\n' \"$*\" >> '" + str(log) + "'\nexit 0\n")
        cmd.chmod(0o755)
        result = self.run_script(self.export("script", "dex2"), bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=1|0", result.stdout)
        calls = log.read_text().splitlines()
        cmds = [l for l in calls if l.startswith("cmd ")]
        self.assertEqual(len(cmds), 1, cmds)
        self.assertIn("com.test.app", cmds[0])
        self.assertNotIn("com.skip.app", cmds[0])
        self.assertNotIn("com.adgod.app", cmds[0])

    def test_round496_selection_b64_nowrap_direct_without_in_out_temp(self):
        # 第 496 轮：勾选扫描单路径 Base64 编码在支持 -w 0 时直接命令替换取值，
        # 不再写/读 .b64.$sw.in/.out；特殊字符路径仍正确编码，老 base64 回退保持临时文件。
        download = self.sd / "Download"
        download.mkdir()
        p = download / ("中文 空格\t换行\n" + "长" * 30 + ".apk")
        p.write_bytes(b"apk")
        script = self.export("scanlist", "apkclean")
        view = script.replace("'\\''", "'")
        self.assertIn("if [ \"${ADGOD_B64W:-0}\" = 1 ]; then adgod_encoded=$(printf '%s' \"$1\" | base64 -w 0 2>/dev/null) || return 1;", view)
        self.assertIn('.b64.$adgod_sw.in', view)
        bindir, log = self.wrappers("base64", "tr")
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(p)})
        calls = log.read_text().splitlines()
        self.assertFalse(any(l.startswith("tr ") for l in calls), calls)
        self.assertEqual(calls.count("base64 -w 0"), 2, calls)  # probe + direct encode
        self.assertEqual([q.name for q in self.restricted.glob(".adgod-selection.*")], [])
        # 老 base64（不支持 -w）仍走私有临时文件回退并清理。
        import shutil
        import shlex
        real_base64 = shutil.which("base64")
        wrapper = bindir / "base64"
        wrapper.write_text(
            "#!/bin/sh\n"
            f"printf 'base64 %s\\n' \"$*\" >> {shlex.quote(str(self.root / 'b64wrap.log'))}\n"
            "for a do [ \"$a\" != \"-w\" ] || exit 1; done\n"
            f"exec {shlex.quote(real_base64)} \"$@\"\n")
        wrapper.chmod(0o755)
        fallback = self.run_script(script, bindir)
        self.assertEqual(fallback.returncode, 0, fallback.stderr)
        self.assertEqual(self.parse_scan_items(fallback.stdout), {str(p)})
        self.assertEqual([q.name for q in self.restricted.glob(".adgod-selection.*")], [])

    def test_round495_trash_b64_nowrap_direct_without_output_temp(self):
        self.write_cfg("config.md", "回收站=1\n")
        script = self.export("script", "trash1")
        view = script.replace("'\\''", "'")
        self.assertIn("if [ \"$ADGOD_B64W\" = 1 ]; then adgod_encoded=$(printf '%s' \"$1\" | base64 -w 0 2>/dev/null) || return 1;", view)
        self.assertIn('if [ "$ADGOD_B64W" = 1 ]; then adgod_ps=$(base64 -w 0 < "$adgod_pin" 2>/dev/null) || adgod_pw=0', view)
        # 老 base64 回退仍保留临时文件分支。
        self.assertIn('base64 < "$adgod_pin" > "$adgod_pout"', view)
        bulk = self.sd / ".thumbnails" / "direct"
        bulk.mkdir(parents=True)
        names = ["纯路径.tmp", "中文 空格.tmp", "ab.tmp"]
        for name in names:
            (bulk / name).write_bytes(b"pair")
        bindir, log = self.wrappers("flock", "base64", "mktemp", "date")
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|0", result.stdout)
        records = [l for l in (self.index_dir / "index.tsv").read_text().splitlines()
                   if l.startswith("ADGOD_TRASH_V2\t")]
        self.assertEqual(len(records), 3, records)
        decoded = []
        for rec in records:
            parts = rec.split("\t")
            decoded.append((base64.b64decode(parts[1]).decode("utf-8"),
                            base64.b64decode(parts[2]).decode("utf-8")))
        self.assertEqual({o for _, o in decoded},
                         {str(bulk / name) for name in names})
        self.assertTrue(all(d.startswith(str(self.sd / ".adgod-trash") + "/") for d, _ in decoded), decoded)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])
        w0 = [l for l in log.read_text().splitlines() if l.startswith("base64 -w 0")]
        self.assertGreaterEqual(len(w0), 1, w0)

    def test_round494_trash_list_reads_index_directly_without_all_temp(self):
        import base64 as _b64
        from test_common import record as _record
        script = self.export("trashlist")
        self.assertNotIn('tl.all', script)
        self.assertIn('print $2 "\\t" $3', script)
        self.assertIn('"$adgod_tl.st" "$ADGOD_INDEX_FILE"', script)
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        records, expected = [], []
        for i in range(70):
            dest = trash / f"all-{i}"
            orig = self.sd / f"all-orig-{i}\t名.txt"
            records.append(_record(dest, orig))
            if i != 5:
                dest.write_bytes(b"z" * (i + 2))
                expected.append((str(dest), i + 2))
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        bindir, log = self.wrappers("base64", "awk")
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in items]
        self.assertEqual(decoded, expected)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round493_trash_list_pipes_base64_decode_without_bin_temp(self):
        # 第 493 轮：trashlist 大索引快路径 base64 -d 直接管道进 tr/xargs，去掉 tl.bin 临时文件；
        # base64 失败用 b64fail 标记回退，列表结果与工作目录清理不变。
        import base64 as _b64
        from test_common import record as _record
        script = self.export("trashlist")
        self.assertNotIn("$adgod_tl.bin", script)
        self.assertIn('{ base64 -d < "$adgod_tl.b64" 2>/dev/null || : > "$adgod_tl.b64fail"; }', script)
        self.assertIn('.work.$$.tl.b64fail', script)
        trash = self.sd / ".adgod-trash"
        trash.mkdir(parents=True)
        self.index_dir.mkdir(parents=True)
        records, expected = [], []
        for i in range(70):
            dest = trash / f"o{i}"
            orig = self.sd / f"orig {i}.txt"
            records.append(_record(dest, orig))
            if i != 0:
                dest.write_bytes(b"x" * (i + 1))
                expected.append((str(dest), i + 1))
        (self.index_dir / "index.tsv").write_text("".join(records), encoding="utf-8")
        bindir, log = self.wrappers("base64", "tr")
        log.write_text("")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        items = [l for l in result.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        decoded = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                   for l in items]
        self.assertEqual(decoded, expected)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])
        # base64 -d 失败：回退逐条路径仍能列出全部条目。
        real_b64 = __import__("shutil").which("base64")
        wrapper = bindir / "base64"
        wrapper.write_text("#!/bin/sh\ncase \"$1\" in -d) exit 1;; esac\nexec '" + real_b64 + "' \"$@\"\n")
        wrapper.chmod(0o755)
        failed = self.run_script(script, bindir)
        self.assertEqual(failed.returncode, 0, failed.stderr)
        items2 = [l for l in failed.stdout.splitlines() if l.startswith("ADGOD_ITEM_B64\t")]
        decoded2 = [(base64.b64decode(l.split("\t")[2]).decode("utf-8"), int(l.split("\t")[1]))
                    for l in items2]
        self.assertEqual(decoded2, expected)
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])

    def test_round492_dupscan_sorts_into_group_awk_without_temp(self):
        # 第 492 轮：dupscan 报告/勾选都把 sort 直接管道进分组 awk，不落中间排序文件；
        # sort 失败仍让整次扫描失败，不误报完成。
        self.write_cfg("scan.md", "重复最小MB=1\n")
        a = self.sd / "d492a.bin"
        b = self.sd / "d492b.bin"
        payload = b"z" * 1200000
        a.write_bytes(payload)
        b.write_bytes(payload)
        report = self.export("script", "dupscan")
        scan = self.export("scanlist", "dupscan")
        for script, src in ((report, "$T/sized"), (scan, "$T/sized.raw")):
            self.assertIn('{ sort -n "' + src + '" || : > "$T/sortfail"; } | awk', script)
            self.assertIn('[ ! -e "$T/sortfail" ] ||', script)
        self.assertNotIn("$T/sized.n", report)
        self.assertNotIn('sort -n "$T/sized.raw" > "$T/sized"', scan)
        result = self.run_script(scan)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        self.assertEqual(len(self.parse_scan_items(result.stdout)), 1)
        rep = self.run_script(report)
        self.assertEqual(rep.returncode, 0, rep.stderr)
        self.assertIn("STAT=1|1200000", rep.stdout)
        # sort 失败：两侧扫描都必须非零退出且不输出完成/成功标记。
        bindir, _log = self.wrappers("sort")
        wrapper = bindir / "sort"
        wrapper.write_text("#!/bin/sh\nexit 1\n")
        wrapper.chmod(0o755)
        bad_scan = self.run_script(scan, bindir)
        self.assertNotEqual(bad_scan.returncode, 0)
        self.assertNotIn("ADGOD_SCAN_DONE", bad_scan.stdout)
        bad_report = self.run_script(report, bindir)
        self.assertNotEqual(bad_report.returncode, 0)
        self.assertNotIn("STAT=", bad_report.stdout)

    def test_round491_bigfiles_filters_in_single_post_sort_awk(self):
        # 第 491 轮：bigfiles 的报告 awk 由排序前过滤 + 排序后输出两个合并为一个，
        # 非法续行在唯一 awk 里 next，不占 TOP100 名额；排序与 STAT 口径不变。
        self.write_cfg("scan.md", "大文件阈值MB=1\n")
        big_dir = self.sd / "bigs491"
        big_dir.mkdir()
        for i in range(3):
            (big_dir / f"ok{i}.bin").write_bytes(b"x" * (1200000 + i * 100000))
        (big_dir / "w\n9\tevil.bin").write_bytes(b"x" * 1200000)
        script = self.export("script", "bigfiles")
        self.assertIn("sort -rn \"$T/sized\" | awk -F'\\t'", script)
        self.assertIn("n>=100{exit}", script)
        bindir, log = self.wrappers("awk")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("STAT=4|5100000", result.stdout)
        self.assertNotIn("evil.bin", result.stdout)
        awk_calls = [l for l in log.read_text().splitlines() if l.startswith("awk ")]
        self.assertEqual(len(awk_calls), 1, awk_calls)
        fallback = self.run_script("ADGOD_PF=0; " + script)
        self.assertEqual(fallback.returncode, 0, fallback.stderr)
        self.assertEqual(result.stdout, fallback.stdout)

    def test_round490_logfiles_selection_merges_download_into_cache_batch(self):
        # 第 490 轮：logfiles 勾选扫描的 Download 作为初始根并入 Android/data 缓存批次 find，
        # 两个根共用一次带 prune 的有界 find；缺 Download 或 Android/data 时仍返回其余根候选。
        script = self.export("scanlist", "logfiles")
        self.assertIn('if [ -d \'/storage/emulated/0/Download\' ]; then set -- "$@"', script)
        self.assertNotIn("find '/storage/emulated/0/Download'", script)
        self.assertIn("-maxdepth 6 \\( -path '*/.adgod-trash' -prune \\) -o -type f", script)
        download = self.sd / "Download"
        download.mkdir()
        old_dl = download / "old490.log"
        old_dl.write_bytes(b"d" * 10)
        self.age_file(old_dl, 9)
        fresh_dl = download / "fresh490.log"
        fresh_dl.write_bytes(b"f" * 5)
        trashed = download / ".adgod-trash" / "deep" / "old490.tmp"
        trashed.parent.mkdir(parents=True)
        trashed.write_bytes(b"t" * 7)
        self.age_file(trashed, 9)
        cache = self.sd / "Android" / "data" / "com.app490" / "cache"
        cache.mkdir(parents=True)
        old_cache = cache / "old490.tmp"
        old_cache.write_bytes(b"c" * 20)
        self.age_file(old_cache, 9)
        bindir, log = self.wrappers("find")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ADGOD_SCAN_DONE", result.stdout)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(old_dl), str(old_cache)})
        calls = [c for c in self.find_calls(log) if "-maxdepth 0 -printf" not in c]
        self.assertEqual(len(calls), 1, calls)
        self.assertIn(str(download), calls[0])
        self.assertIn("com.app490/cache", calls[0])
        # Android/data 不存在时仍单独扫描 Download。
        (self.sd / "Android").rename(self.sd / "Android_off")
        result = self.run_script(script)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.parse_scan_items(result.stdout), {str(old_dl)})

    def test_round489_storage_df_writes_directly_without_temp_or_cat(self):
        # 第 489 轮：storage 的 df 直接写 stdout，不再落 $T/df / $T/dferr 或调用 cat；
        # 正常路径输出 df 表头，失败路径仍按退出码统计并打印失败提示。
        (self.sd / "Dir").mkdir()
        (self.sd / "Dir" / "f.bin").write_bytes(b"x" * 10)
        script = self.export("script", "storage")
        self.assertNotIn('> "$T/df"', script)
        self.assertNotIn('$T/dferr', script)
        self.assertNotIn('cat "$T/df"', script)
        self.assertIn('timeout 5 df -h "$adgod_partition" 2>/dev/null', script)
        bindir, log = self.wrappers("df", "cat")
        result = self.run_script(script, bindir)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("分区容量", result.stdout)
        self.assertIn("Filesystem", result.stdout)
        self.assertIn("部分结果：一级项目 1/1", result.stdout)
        self.assertIn("分区容量读取失败", result.stdout)
        self.assertIn("分区容量失败 1 处", result.stdout)
        calls = log.read_text().splitlines()
        self.assertEqual(len([c for c in calls if c.startswith("df ")]), 2, calls)
        self.assertFalse([c for c in calls if c.startswith("cat ")], calls)
        # 失败路径：df 非零不输出半截表，统计失败并继续剩余项目。
        df_wrapper = bindir / "df"
        df_wrapper.write_text("#!/bin/sh\nexit 1\n")
        df_wrapper.chmod(0o755)
        failed = self.run_script(script, bindir)
        self.assertEqual(failed.returncode, 0, failed.stderr)
        self.assertIn("分区容量读取失败（退出码 1）", failed.stdout)
        self.assertNotIn("Filesystem", failed.stdout)
        self.assertIn("分区容量失败 2 处", failed.stdout)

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

if __name__ == "__main__":
    unittest.main(verbosity=2)
