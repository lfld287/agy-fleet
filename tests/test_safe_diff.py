import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS / "lib"))
import safe_diff


class SafeDiffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.root = self.directory / "worktree"
        self.root.mkdir()
        self.env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        self.env.update(HOME=tmp.name, XDG_CONFIG_HOME=tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "safe-diff@example.invalid")
        self.git("config", "user.name", "Safe Diff Test")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, env=self.env, check=True,
                              capture_output=True, timeout=15).stdout

    def file(self, path, data):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def commit(self):
        self.git("add", "--", ".")
        self.git("commit", "-qm", "base")

    def preview(self, cwd=None, expected=0, env=None):
        result = subprocess.run([str(SCRIPTS / "safe-diff.sh"), "--cwd", str(cwd or self.root)],
                                cwd=self.directory, env=self.env if env is None else env,
                                capture_output=True, timeout=10)
        self.assertEqual(result.returncode, expected, (result.stdout[:2048], result.stderr))
        self.assertLessEqual(len(result.stdout), safe_diff.MAX_PREVIEW)
        if expected == 1:
            self.assertIn(b"[incomplete:", result.stdout)
            self.assertNotIn(b"No changes.", result.stdout)
        return result.stdout.decode("utf-8")

    def test_clean_unborn_and_staged_unborn_with_intent_to_add(self):
        self.assertEqual(self.preview(), "No changes.\n")
        self.file("staged", b"staged before first commit\n")
        self.git("add", "staged")
        self.file("intent", b"intent only\n")
        self.file("empty-intent", b"")
        self.git("add", "-N", "intent", "empty-intent")
        output = self.preview()
        self.assertIn('"staged"\nStaged\n', output)
        self.assertIn('"intent"\nUnstaged\n', output)
        self.assertIn('"empty-intent"\nUnstaged\n', output)
        self.assertIn("+intent only\n", output)
        self.assertNotIn('"intent"\nStaged\n', output)

    def test_missing_intent_to_add_is_not_clean(self):
        self.file("base", b"base\n")
        self.commit()
        new = self.file("intent", b"new\n")
        self.git("add", "-N", "intent")
        new.unlink()
        output = self.preview(expected=1)
        self.assertIn('"intent"\n[incomplete: intent-to-add worktree entry is missing]', output)

    def test_subdir_staged_unstaged_cancellation_untracked_and_index_stability(self):
        self.file("one", b"original\n")
        self.file("subdir/keep", b"same\n")
        self.file(".gitignore", b"*.private\n")
        self.commit()
        self.assertEqual(self.preview(), "No changes.\n")
        self.file("one", b"staged\n")
        self.git("add", "one")
        self.file("one", b"original\n")
        self.file("new", b"at root, no LF")
        self.file("hidden.private", b"ignored confidential text\n")
        index = self.root / ".git" / "index"
        before = (index.read_bytes(), index.stat().st_mtime_ns)
        output = self.preview(cwd=self.root / "subdir")
        self.assertIn('"one"\nStaged\n', output)
        self.assertIn("-original\n+staged\nUnstaged\n", output)
        self.assertIn("-staged\n+original\n", output)
        self.assertIn('"new"\nUntracked\n', output)
        self.assertIn("+at root, no LF\n\\ No newline at end of file\n", output)
        self.assertNotIn("confidential", output)
        self.assertEqual((index.read_bytes(), index.stat().st_mtime_ns), before)

    def test_rename_delete_mode_and_literal_filename(self):
        self.file("old", b"renamed\n")
        self.file("deleted", b"deleted\n")
        self.file(":(glob)*", b"literal\n")
        self.commit()
        self.git("mv", "old", "sub-new")
        (self.root / "deleted").unlink()
        (self.root / ":(glob)*").chmod(0o755)
        output = self.preview()
        for label in ('"old"\nStaged\n', '"sub-new"\nStaged\n', '"deleted"\nUnstaged\n',
                      '":(glob)*"\nUnstaged\nmode 100644 -> 100755\n'):
            self.assertIn(label, output)
        self.assertIn("-deleted\n", output)
        self.assertIn('--- "a/old"\n+++ /dev/null\n', output)
        self.assertIn('--- /dev/null\n+++ "b/sub-new"\n', output)

    def test_gitlink_is_reported_without_recursing(self):
        self.file("base", b"base\n")
        self.commit()
        oid = self.git("rev-parse", "HEAD").strip().decode("ascii")
        self.git("update-index", "--add", "--cacheinfo", f"160000,{oid},submodule")
        self.file("submodule/private", b"DO NOT PREVIEW")
        output = self.preview()
        self.assertIn(f"Gitlink - -> {oid} (not recursed)", output)
        self.assertNotIn("DO NOT PREVIEW", output)
        self.git("commit", "-qm", "record gitlink")
        self.assertEqual(self.preview(), "No changes.\n")

        (self.root / "submodule/private").unlink()
        (self.root / "submodule").rmdir()
        missing = self.preview(expected=1)
        self.assertIn('"submodule"\n[incomplete: gitlink worktree entry is missing]', missing)

        self.file("submodule", b"DO NOT PREVIEW replacement bytes")
        replaced = self.preview(expected=1)
        self.assertIn('"submodule"\n[incomplete: gitlink worktree entry is not a directory]', replaced)
        self.assertNotIn("DO NOT PREVIEW", replaced)

    def test_control_characters_in_path_and_content_are_escaped(self):
        self.file("odd\n\x1b", b"hello\x1b[31m\n")
        output = self.preview()
        self.assertIn(r'"odd\n\u001b"', output)
        self.assertIn(r"+hello\x1b[31m", output)
        self.assertNotIn("\x1b", output)

    def test_non_utf8_path_metadata_preserves_bytes(self):
        # Some filesystems (including APFS) reject the name on disk.
        path = b"odd\n\xff\x1b"
        oid = b"a" * 40
        self.assertEqual(safe_diff.index_entries(b"H 100644 " + oid + b" 0\t" + path + b"\0"),
                         {path: (b"100644", oid, False)})
        self.assertEqual(safe_diff.label(path), r'"odd\n\udcff\u001b"')

    def test_no_external_program_or_inherited_repo_override(self):
        self.file(".gitattributes", b"*.txt filter=probe diff=probe\n")
        self.file("file.txt", b"tracked baseline\n")
        self.commit()
        marker = self.directory / "executed"
        helper = self.directory / "probe"
        helper.write_text(f'#!/bin/sh\nprintf ran > "{marker}"\nexit 1\n')
        helper.chmod(0o755)
        for key in ("filter.probe.clean", "filter.probe.process", "core.fsmonitor",
                    "diff.external", "diff.probe.command", "diff.probe.textconv"):
            self.git("config", key, str(helper))
        self.git("config", "filter.probe.required", "true")
        self.file("file.txt", b"raw worktree\n")
        polluted = dict(self.env, GIT_DIR=str(self.directory / "absent"),
                        GIT_WORK_TREE=str(self.directory), GIT_INDEX_FILE=str(self.directory / "bad-index"),
                        GIT_EXTERNAL_DIFF=str(helper), GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.fsmonitor",
                        GIT_CONFIG_VALUE_0=str(helper))
        self.assertIn("+raw worktree\n", self.preview(env=polluted))
        self.assertFalse(marker.exists())

    def test_git_ignore_warning_fails_closed_without_leaking_files(self):
        loop = self.directory / "private-ignore-rules"
        loop.symlink_to(loop.name)
        self.git("config", "core.excludesFile", str(loop))
        self.file("private", b"DO NOT PREVIEW\n")
        result = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "-z", "--"],
                                cwd=self.root, env=self.env, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0)
        self.assertIn(b"private-ignore-rules", result.stderr)
        self.assertIn(b"private\0", result.stdout)
        output = self.preview(expected=1)
        self.assertNotIn("DO NOT PREVIEW", output)
        self.assertNotIn("private-ignore-rules", output)
        self.assertNotIn('"private"', output)

    def test_fifo_tracked_and_untracked_symlink_do_not_read_targets(self):
        existing = self.file("tracked", b"tracked baseline\n")
        self.commit()
        existing.unlink()
        os.mkfifo(existing)
        secret = self.directory / "secret"
        secret.write_text("DO NOT PREVIEW")
        (self.root / "link").symlink_to(secret)
        output = self.preview(expected=1)
        self.assertIn('"tracked"\n[incomplete: not a regular file]', output)
        self.assertIn('"link"\n[incomplete: not a regular file]', output)
        self.assertNotIn("DO NOT PREVIEW", output)

    def test_tracked_parent_symlink_is_not_followed(self):
        tracked = self.file("dir/file", b"tracked baseline\n")
        self.commit()
        outside = self.directory / "outside"
        outside.mkdir()
        (outside / "file").write_text("DO NOT PREVIEW")
        tracked.unlink()
        tracked.parent.rmdir()
        tracked.parent.symlink_to(outside, target_is_directory=True)
        output = self.preview(expected=1)
        self.assertIn("symlink at a parent component", output)
        self.assertNotIn("DO NOT PREVIEW", output)

    def test_leaf_swap_rejected_before_read(self):
        target = self.file("target", b"old\n")
        replacement = self.file("replacement", b"new\n")
        root_fd = os.open(self.root, safe_diff.DIR_FLAGS)
        self.addCleanup(os.close, root_fd)
        original_open = os.open

        def swap(path, flags, **kwargs):
            if path == b"target":
                self.assertTrue(flags & os.O_NOFOLLOW)
                self.assertTrue(flags & os.O_NONBLOCK)
                replacement.replace(target)
            return original_open(path, flags, **kwargs)

        with patch.object(safe_diff.os, "open", side_effect=swap), patch.object(safe_diff.os, "read") as read:
            with self.assertRaisesRegex(safe_diff.Incomplete, "file changed while being opened"):
                safe_diff.read_worktree(root_fd, b"target", time.monotonic() + 2, tracked=False)
            read.assert_not_called()

    def test_unsafe_components_and_expired_deadline(self):
        root_fd = os.open(self.root, safe_diff.DIR_FLAGS)
        self.addCleanup(os.close, root_fd)
        for path in (b"../secret", b"/etc/passwd", b"safe/.git/config", b"x//y"):
            with self.subTest(path=path), self.assertRaisesRegex(safe_diff.Incomplete, "unsupported"):
                safe_diff.read_worktree(root_fd, path, time.monotonic() + 2, tracked=False)
        with self.assertRaisesRegex(safe_diff.Incomplete, "timed out"):
            safe_diff.read_worktree(root_fd, b"file", time.monotonic() - 1, tracked=False)

    def test_binary_and_large_files_are_not_silent(self):
        self.file("binary", b"secret-bytes\0here")
        self.file("large", b"x" * (safe_diff.MAX_FILE + 1))
        output = self.preview(expected=1)
        self.assertIn("binary file changed; contents omitted", output)
        self.assertIn("file exceeds 256 KiB", output)
        self.assertNotIn("secret-bytes", output)

    def test_more_than_32_clean_files_do_not_count_against_preview(self):
        for i in range(40):
            self.file(f"clean-{i:02d}", b"clean\n")
        self.commit()
        self.file("zz-changed", b"only change\n")
        output = self.preview()
        self.assertIn('"zz-changed"\nUntracked\n', output)
        self.assertNotIn("clean-", output)
        self.assertNotIn("[incomplete:", output)

    def test_clean_oversize_files_are_unverified_without_using_change_slots(self):
        for i in range(33):
            self.file(f"oversize-{i:02d}", b"a" * (safe_diff.MAX_FILE + 1))
        self.commit()
        self.file("zz-changed", b"only change\n")
        output = self.preview(expected=1)
        self.assertIn('"zz-changed"\nUntracked\n', output)
        self.assertIn("33 tracked path(s) could not be verified", output)
        self.assertIn("file exceeds 256 KiB", output)
        self.assertNotIn("32-file preview limit", output)
        self.assertNotIn("\nUnstaged\n", output)

        root_fd = os.open(self.root, safe_diff.DIR_FLAGS)
        self.addCleanup(os.close, root_fd)
        with patch.object(safe_diff.os, "open") as open_file, patch.object(safe_diff.os, "read") as read:
            with self.assertRaisesRegex(safe_diff.Incomplete, "file exceeds 256 KiB"):
                safe_diff.read_worktree(root_fd, b"oversize-00", time.monotonic() + 2, tracked=True)
            open_file.assert_not_called()
            read.assert_not_called()

    def test_preview_and_count_limits(self):
        target = self.file("too-much-output", b"123456789\n" * 15000)
        self.assertIn("128 KiB preview limit reached", self.preview(expected=1))
        target.unlink()
        for i in range(33):
            self.file(f"{i:02d}", b"hi\n")
        output = self.preview(expected=1)
        self.assertIn("32-file preview limit reached", output)
        self.assertEqual(output.count("\nUntracked\n"), 32)

    def test_git_failure_is_not_clean(self):
        self.assertIn("Git could not read", self.preview(cwd=self.directory, expected=1))


if __name__ == "__main__":
    unittest.main()
