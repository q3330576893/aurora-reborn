#!/usr/bin/env python3
"""Run the actual Cleaner trash shell helper in an isolated temporary filesystem."""
import sys
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_common import SHELL, record, trash_shell_helper  # noqa: E402


class LegacyWarningTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.helper = trash_shell_helper()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="adgod-trash-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sd = self.root / "sd"
        self.trash = self.sd / ".adgod-trash"
        self.index_dir = self.root / "private"
        self.restricted = self.root / "restricted"
        self.trash.mkdir(parents=True)
        self.restricted.mkdir()
        self.legacy = self.trash / "index.tsv"
        self.index = self.index_dir / "index.tsv"

    def run_shell(self, command="adgod_lock_index || exit 1; adgod_unlock_index"):
        # Map the production privileged root to a sandbox; all operations stay local.
        helper = self.helper.replace("/data/local/tmp", str(self.restricted))
        overrides = (
            f"\nADGOD_SD={shlex.quote(str(self.sd))}\n"
            f"ADGOD_TRASH_DIR={shlex.quote(str(self.trash))}\n"
            f"ADGOD_INDEX_DIR={shlex.quote(str(self.index_dir))}\n"
        )
        script = helper + overrides + command + "\n"
        syntax = subprocess.run(SHELL + ["-n"], input=script, text=True, capture_output=True)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)
        return subprocess.run(SHELL, input=script, text=True, capture_output=True)

    def assert_summary(self, result, invalid, restricted):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, (
            f"旧索引警告汇总：共 {invalid + restricted} 条（受限原路径 {restricted} 条，无效记录 {invalid} 条）；"
            f"已保留旧索引供手动检查：{self.legacy}\n"
        ))

    def test_large_invalid_index_emits_one_line(self):
        original = "invalid\n" * 2000
        self.legacy.write_text(original)
        self.assert_summary(self.run_shell(), invalid=2000, restricted=0)
        self.assertEqual(self.legacy.read_text(), original)
        self.assertEqual(self.index.read_text(), "")

    def test_restricted_paths_are_counted(self):
        original = "".join(record(self.trash / f"obj{i}", self.restricted / f"old{i}") for i in range(3))
        self.legacy.write_text(original)
        self.assert_summary(self.run_shell(), invalid=0, restricted=3)
        self.assertEqual(self.legacy.read_text(), original)
        self.assertEqual(self.index.read_text(), "")

    def test_mixed_records_preserve_import_and_objects(self):
        dest = self.trash / "valid"
        dest.write_text("keep")
        valid = record(dest, self.sd / "restorable")
        original = valid + "broken\n" + record(self.trash / "restricted", self.restricted / "old")
        self.legacy.write_text(original)
        self.assert_summary(self.run_shell(), invalid=1, restricted=1)
        self.assertEqual(self.index.read_text(), valid)
        self.assertEqual(self.legacy.read_text(), original)
        self.assertEqual(dest.read_text(), "keep")

    def test_valid_v1_and_v2_are_silent(self):
        orig = self.sd / "中文 空格\t换行\n%file"
        dest = self.trash / "v2"
        self.legacy.write_text(f"{self.trash / 'v1'}\t{self.sd / 'old'}\n" + record(dest, orig))
        result = self.run_shell()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertEqual(self.index.read_text(), record(self.trash / "v1", self.sd / "old") + record(dest, orig))

    def test_empty_index_is_silent(self):
        self.legacy.write_text("")
        result = self.run_shell()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_missing_legacy_index_is_silent(self):
        result = self.run_shell()
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_last_line_without_newline_is_counted(self):
        self.legacy.write_text("broken\nbroken")
        self.assert_summary(self.run_shell(), invalid=2, restricted=0)

    def test_existing_private_index_does_not_warn_again(self):
        self.legacy.write_text("broken\n")
        self.assert_summary(self.run_shell(), invalid=1, restricted=0)
        result = self.run_shell("adgod_lock_index || exit 1; adgod_unlock_index; adgod_lock_index || exit 1; adgod_unlock_index")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def test_counts_reset_for_next_migration_in_same_shell(self):
        self.legacy.write_text("broken\n" * 2)
        result = self.run_shell(
            'adgod_lock_index || exit 1; adgod_unlock_index; '
            'rm "$ADGOD_INDEX_FILE" || exit 1; '
            'adgod_lock_index || exit 1; adgod_unlock_index'
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stderr.splitlines()), 2)
        self.assertEqual(result.stderr.splitlines()[0], result.stderr.splitlines()[1])
        self.assertIn("共 2 条", result.stderr)

    def test_malformed_and_unsafe_records_remain_invalid(self):
        outside = self.root / "outside"
        original = (
            "\nADGOD_TRASH_V2\t%%%\t%%%\n"
            + record(outside, self.sd / "old")
            + record(self.trash / "obj", self.sd / ".." / "outside")
            + f"{self.trash / 'obj'}\t{self.sd / 'old'}\textra\n"
        )
        self.legacy.write_text(original)
        self.assert_summary(self.run_shell(), invalid=5, restricted=0)
        self.assertEqual(self.legacy.read_text(), original)
        self.assertEqual(self.index.read_text(), "")

    def test_selective_restore_and_delete_keep_unselected(self):
        destinations = [self.trash / name for name in ("restore", "delete", "keep")]
        originals = [self.sd / name for name in ("restored", "deleted", "unselected")]
        for dest in destinations:
            dest.write_text("payload")
        valid = "".join(record(d, o) for d, o in zip(destinations, originals))
        self.legacy.write_text(valid + "broken\n")
        command = (
            f'adgod_selected() {{ [ "$ADGOD_PARSED_DEST" = {shlex.quote(str(destinations[0]))} ]; }}; '
            'adgod_consume_index restore 0 || exit 1; '
            f'adgod_selected() {{ [ "$ADGOD_PARSED_DEST" = {shlex.quote(str(destinations[1]))} ]; }}; '
            'adgod_consume_index delete 0'
        )
        result = self.run_shell(command)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stderr.splitlines()), 1)
        self.assertIn("共 1 条", result.stderr)
        self.assertEqual(originals[0].read_text(), "payload")
        self.assertFalse(destinations[0].exists())
        self.assertFalse(destinations[1].exists())
        self.assertEqual(destinations[2].read_text(), "payload")
        self.assertEqual(self.index.read_text(), record(destinations[2], originals[2]))
        self.assertEqual(self.legacy.read_text(), valid + "broken\n")
        self.assertIn("STAT=1|0", result.stdout)
        self.assertIn("STAT=1|", result.stdout)

    def test_restore_conflict_preserves_index_and_object(self):
        dest, orig = self.trash / "conflict", self.sd / "original"
        dest.write_text("recycled")
        orig.write_text("existing")
        valid = record(dest, orig)
        self.legacy.write_text(valid + "broken\n")
        result = self.run_shell('adgod_selected() { return 1; }; adgod_consume_index restore 1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stderr.splitlines()), 1)
        self.assertIn("STAT=0|0", result.stdout)
        self.assertEqual(self.index.read_text(), valid)
        self.assertEqual(dest.read_text(), "recycled")
        self.assertEqual(orig.read_text(), "existing")


    def test_round155_pair_b64_single_encode_matrix(self):
        import base64
        cases = []
        for leaf in ("a", "ab", "abc", "x" * 40):
            dest = self.trash / leaf
            for orig in (self.sd / "plain.txt", self.sd / "中文 空格\t换行\n%file"):
                cases.append((dest, orig))
        # Non-ASCII/space dest must take the two-call fallback and still be canonical.
        cases.append((self.trash / "has space", self.sd / "fallback.txt"))
        commands = ["adgod_lock_index || exit 1"]
        expected = []
        for dest, orig in cases:
            commands.append(
                f"adgod_index_append_locked {shlex.quote(str(dest))} "
                f"{shlex.quote(str(orig))} || exit 1")
            d = base64.b64encode(str(dest).encode()).decode()
            o = base64.b64encode(str(orig).encode()).decode()
            expected.append(f"ADGOD_TRASH_V2\t{d}\t{o}")
        result = self.run_shell("; ".join(commands))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.index.read_text(encoding="utf-8"), "\n".join(expected) + "\n")
        self.assertEqual([p.name for p in self.index_dir.glob(".work.*")], [])



if __name__ == "__main__":
    unittest.main(verbosity=2)
