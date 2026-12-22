#!/usr/bin/env python3
"""Benchmark real generated read-only cleanup scripts on a shared synthetic tree.

Use --baseline-ref HEAD to compare committed Cleaner.java with the working tree.
Fixtures and compiler output live on disk under the workspace, never /tmp.
Tool wrapper counts measure external invocations, not every shell fork/syscall.
Host wall times include wrapper overhead and do not predict phone performance.
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import re
import shlex
import shutil
import statistics
import subprocess
import tempfile
import time

import test_common

TRACKED = ("find", "stat", "sha256sum", "cut", "rmdir", "awk", "sort", "xargs", "sh", "base64")


class Bench:
    def __init__(self, root: Path, files: int, dup_bytes: int):
        self.root = root
        self.sd = root / "sd"
        self.cfg = root / "cfg"
        self.sd.mkdir()
        self.cfg.mkdir()
        (root / "tmp").mkdir()
        (self.cfg / "config.md").write_text("回收站=0\n")
        (self.cfg / "scan.md").write_text("重复最小MB=1\n大文件阈值MB=1\n旧文件天数=1\n截图天数=1\n")
        for name in ("whitelist.md", "blacklist.md", "file_sort.md", "mounter_mover.md"):
            (self.cfg / name).write_text("")
        for g in range(4):
            for copy in range(2):
                (self.sd / f"dup{g}-{copy}.bin").write_bytes(bytes([g]) * (dup_bytes - g))
        for i in range(files):
            directory = self.sd / f"noise{i % 20}"
            directory.mkdir(exist_ok=True)
            (directory / f"u{i}.bin").write_bytes(bytes([i % 251]) * dup_bytes)
        (self.sd / "Download" / "chain" / "deep").mkdir(parents=True)
        # 第 474 轮：给 scan/empty 估算用例准备缓存根小文件（均 < 1MB，不影响 dupscan/bigfiles
        # 的 1MB 阈值外的统计）。
        for sub in ("cache", "code_cache", "files/cache"):
            cache = self.sd / "Android" / "data" / "com.bench.app" / sub
            cache.mkdir(parents=True, exist_ok=True)
            (cache / "junk.tmp").write_bytes(b"j" * 64)
            (cache / "empty.tmp").write_bytes(b"")
        common = self.sd / ".cache"
        common.mkdir(exist_ok=True)
        (common / "c.tmp").write_bytes(b"c" * 32)
        (root / "tmp" / "t.tmp").write_bytes(b"t" * 16)
        self.index = root / "private" / "recycle"
        self.index.mkdir(parents=True)
        trash = self.sd / ".adgod-trash"
        trash.mkdir()
        import base64 as _b64
        records = []
        for i in range(120):
            dest = trash / f"obj{i}"
            dest.write_bytes(b"t" * (10 + i))
            orig = self.sd / "Download" / f"old{i}.bin"
            records.append("ADGOD_TRASH_V2\t" + _b64.b64encode(str(dest).encode()).decode()
                           + "\t" + _b64.b64encode(str(orig).encode()).decode() + "\n")
        (self.index / "index.tsv").write_text("".join(records))
        old = time.time() - 10 * 86400
        for i in range(24):
            p = self.sd / "Download" / f"old{i}.bin"
            with p.open("wb") as fh:
                fh.truncate(11_000_000 + i * 1000)
            os.utime(p, (old, old))
        shots = self.sd / "DCIM" / "Screenshots"
        shots.mkdir(parents=True)
        for i in range(8):
            p = shots / f"shot{i}.png"
            p.write_bytes(b"s" * (100 + i))
            os.utime(p, (old, old))
        for i in range(20):
            (self.sd / f"link{i}").symlink_to(self.sd / f"missing{i}")
        self.log = root / "calls.log"
        self.bindir = root / "bin"
        self.bindir.mkdir()
        for name in TRACKED:
            real = shutil.which(name)
            if real is None:
                raise RuntimeError(f"required tool missing: {name}")
            wrapper = self.bindir / name
            body = f"#!/bin/sh\nprintf '%s\\n' {shlex.quote(name)} >> {shlex.quote(str(self.log))}\n"
            if name == "find":
                body += (f'[ "$1" != {shlex.quote(str(self.sd))} ] || '
                         f"printf '%s\\n' full_tree >> {shlex.quote(str(self.log))}\n")
            wrapper.write_text(body + f"exec {shlex.quote(real)} \"$@\"\n")
            wrapper.chmod(0o755)

    def compile(self, label: str, source: Path):
        original = test_common.CLEANER
        try:
            test_common.CLEANER = source
            return test_common.compile_cleaner(self.root / label)
        finally:
            test_common.CLEANER = original

    def export(self, classes: Path, mode: str, task: str):
        script = subprocess.run(
            ["java", "-Dadgod.cfg.dir=" + str(self.cfg), "-cp", str(classes),
             "com.adgod.app.Export", mode, task],
            check=True, capture_output=True, text=True, timeout=30).stdout
        mapping = {"/storage/emulated/0": str(self.sd),
                   "/data/local/tmp": str(self.root / "tmp"),
                   "/data/data/com.adgod.app/files/.adgod-recycle": str(self.index)}
        pattern = re.compile("|".join(re.escape(k) for k in mapping))
        return pattern.sub(lambda m: mapping[m.group()], script)

    def run(self, script: str, repeat: int):
        subprocess.run(test_common.SHELL + ["-n"], input=script, text=True,
                       capture_output=True, check=True, timeout=30)
        env = os.environ.copy()
        env.pop("ADGOD_PF", None)
        env["PATH"] = str(self.bindir) + os.pathsep + env.get("PATH", "")
        samples = []
        expected = None
        counts = None
        for _ in range(repeat):
            self.log.write_text("")
            start = time.monotonic()
            result = subprocess.run(test_common.SHELL, input=script, text=True,
                                    capture_output=True, env=env, timeout=120, check=True)
            samples.append(time.monotonic() - start)
            current = {}
            for tool in self.log.read_text().splitlines():
                current[tool] = current.get(tool, 0) + 1
            if expected is not None and (result.stdout != expected or current != counts):
                raise RuntimeError("benchmark output/tool counts changed between repetitions")
            expected, counts = result.stdout, current
        return statistics.median(samples), min(samples), expected, counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--files", type=int, default=24)
    parser.add_argument("--dup-bytes", type=int, default=1_200_000)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--baseline-ref")
    args = parser.parse_args()
    if args.files < 0 or args.dup_bytes <= 1_048_580 or args.repeat < 1:
        parser.error("files >= 0, dup-bytes > 1048580 and repeat >= 1 required")
    with tempfile.TemporaryDirectory(prefix="adgod-bench-", dir=test_common.REPO.parent) as tmp:
        root = Path(tmp)
        bench = Bench(root, args.files, args.dup_bytes)
        versions = []
        if args.baseline_ref:
            baseline = root / "baseline.java"
            baseline.write_bytes(subprocess.run(
                ["git", "-C", str(test_common.REPO), "show",
                 args.baseline_ref + ":app/src/com/adgod/app/Cleaner.java"],
                check=True, capture_output=True, timeout=30).stdout)
            versions.append(("baseline", bench.compile("baseline-classes", baseline)))
        versions.append(("current", bench.compile("current-classes", test_common.CLEANER)))
        print(f"# files={args.files + 8} bytes_per_noise={args.dup_bytes} repeats={args.repeat}")
        for task, mode in (("dupscan", "script"), ("dupscan", "scanlist"),
                           ("bigfiles", "script"), ("oldfile", "script"),
                           ("trashlist", "trashlist"),
                           ("emptydir", "estimate"), ("brokenlink", "scanlist"),
                           ("scan", "estimate"), ("empty", "estimate")):
            baseline_output = None
            for label, classes in versions:
                median, best, output, calls = bench.run(bench.export(classes, mode, task), args.repeat)
                if baseline_output is not None and output != baseline_output:
                    raise RuntimeError(f"baseline/current output differs: {task}:{mode}")
                baseline_output = output
                digest = hashlib.sha256(output.encode()).hexdigest()[:12]
                counters = " ".join(f"{k}={calls.get(k, 0)}" for k in TRACKED)
                print(f"{label}:{task}:{mode} median={median*1000:.1f}ms best={best*1000:.1f}ms "
                      f"{counters} full_tree_passes={calls.get('full_tree', 0)} output={digest}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
