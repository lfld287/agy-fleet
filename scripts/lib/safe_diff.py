"""Bounded, read-only staged, unstaged, and untracked Git preview."""

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import time
from contextlib import contextmanager

from git_safe import GitError, GitTimeout, filter_overrides, run_git

MAX_FILES = 32
MAX_FILE = 256 * 1024
MAX_PREVIEW = 128 * 1024
# Unlike the preview, index enumeration includes clean entries.
MAX_INDEX = 2 * 1024 * 1024
TIME_LIMIT = 5
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_NONBLOCK
BLOB_MODES = {b"100644", b"100755", b"120000"}
ABSENT = (b"000000", b"")
GITLINK = b"160000"
OID_PATTERN = re.compile(rb"[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")


class Incomplete(Exception):
    pass


def check_time(deadline):
    if time.monotonic() >= deadline:
        raise Incomplete("snapshot timed out")


def label(path):
    return json.dumps(os.fsdecode(path), ensure_ascii=True)


def components(path):
    parts = path.split(b"/")
    if any(part.lower() in {b"", b".", b"..", b".git"} or b"\0" in part for part in parts):
        raise Incomplete("unsupported repository path")
    return parts


def identity(info):
    return info.st_dev, info.st_ino


def signature(info):
    return (*identity(info), info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@contextmanager
def parent_fd(root_fd, parts, deadline):
    """Pin each directory before looking up its child; never follow a link."""
    fd = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            check_time(deadline)
            before = os.stat(part, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISLNK(before.st_mode):
                raise Incomplete("symlink at a parent component")
            if not stat.S_ISDIR(before.st_mode):
                raise NotADirectoryError
            try:
                child = os.open(part, DIR_FLAGS, dir_fd=fd)
            except OSError:
                raise Incomplete("parent changed while being opened") from None
            try:
                if identity(os.fstat(child)) != identity(before):
                    raise Incomplete("parent changed while being opened")
            except BaseException:
                os.close(child)
                raise
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def read_worktree(root_fd, path, deadline, *, tracked):
    """Return (Git mode, raw bytes), or None for a missing tracked entry."""
    parts = components(path)
    name = parts[-1]
    check_time(deadline)
    found = False
    try:
        with parent_fd(root_fd, parts, deadline) as fd:
            before = os.stat(name, dir_fd=fd, follow_symlinks=False)
            found = True
            if stat.S_ISDIR(before.st_mode) and tracked:
                return None  # file-to-directory replacement, not a file to read
            if stat.S_ISLNK(before.st_mode) and tracked:
                # Git stores the link target string, not the linked file.
                mode, data = b"120000", os.readlink(name, dir_fd=fd)
            else:
                if not stat.S_ISREG(before.st_mode):
                    raise Incomplete("not a regular file")
                if before.st_size > MAX_FILE:
                    raise Incomplete("file exceeds 256 KiB")
                leaf = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                try:
                    opened = os.fstat(leaf)
                    if not stat.S_ISREG(opened.st_mode) or signature(opened) != signature(before):
                        raise Incomplete("file changed while being opened")
                    content = bytearray()
                    while len(content) <= MAX_FILE:
                        check_time(deadline)
                        chunk = os.read(leaf, min(65536, MAX_FILE + 1 - len(content)))
                        if not chunk:
                            break
                        content.extend(chunk)
                    if len(content) > MAX_FILE:
                        raise Incomplete("file exceeds 256 KiB")
                    if signature(os.fstat(leaf)) != signature(opened) or len(content) != opened.st_size:
                        raise Incomplete("file changed while being read")
                    mode = b"100755" if opened.st_mode & stat.S_IXUSR else b"100644"
                    data = bytes(content)
                finally:
                    os.close(leaf)
            # Re-walk from the root: the pinned parent may meanwhile have been renamed.
            try:
                with parent_fd(root_fd, parts, deadline) as current:
                    after = os.stat(name, dir_fd=current, follow_symlinks=False)
                    same_parent = identity(os.fstat(current)) == identity(os.fstat(fd))
            except OSError:
                raise Incomplete("path changed while being read") from None
            if not same_parent or signature(after) != signature(before):
                raise Incomplete("path changed while being read")
            if len(data) > MAX_FILE:
                raise Incomplete("file exceeds 256 KiB")
            check_time(deadline)
            return mode, data
    except (FileNotFoundError, NotADirectoryError):
        if found:
            raise Incomplete("path changed while being opened") from None
        if not tracked:
            raise Incomplete("untracked path disappeared") from None
        # A file at an ancestor hides the tracked descendant. If that ancestor
        # is a symlink, O_NOFOLLOW has already prevented traversal.
        return None
    except OSError:
        raise Incomplete("cannot safely read path") from None


def check_gitlink(root_fd, path, deadline):
    """Inspect only the parent worktree's entry, not the submodule checkout."""
    parts = components(path)
    check_time(deadline)
    try:
        with parent_fd(root_fd, parts, deadline) as fd:
            info = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
    except (FileNotFoundError, NotADirectoryError):
        raise Incomplete("gitlink worktree entry is missing") from None
    except OSError:
        raise Incomplete("cannot safely inspect gitlink worktree entry") from None
    if not stat.S_ISDIR(info.st_mode):
        raise Incomplete("gitlink worktree entry is not a directory")


def records(data):
    if not data:
        return []
    if not data.endswith(b"\0"):
        raise Incomplete("malformed Git records")
    return data[:-1].split(b"\0")


def index_entries(data):
    entries = {}
    for record in records(data):
        metadata, path = record.split(b"\t", 1)
        tag, mode, oid, stage = metadata.split(b" ")
        components(path)
        if mode not in BLOB_MODES | {GITLINK} or not OID_PATTERN.fullmatch(oid):
            raise Incomplete("unsupported Git index entry")
        # Collapse all merge stages into one visibly incomplete entry.
        if stage != b"0":
            entries[path] = None
        else:
            entries[path] = mode, oid, tag == b"S"
    return entries


def staged_entries(data):
    items = records(data)
    if len(items) % 2:
        raise Incomplete("malformed staged records")
    entries = {}
    for i in range(0, len(items), 2):
        old_mode, new_mode, old_oid, new_oid, status = items[i][1:].split(b" ")
        path = items[i + 1]
        components(path)
        if status == b"U":
            entries[path] = None
            continue
        if status not in {b"A", b"D", b"M", b"T"}:
            raise Incomplete("unsupported staged change")
        for mode, oid in ((old_mode, old_oid), (new_mode, new_oid)):
            if mode not in BLOB_MODES | {GITLINK, ABSENT[0]} or not OID_PATTERN.fullmatch(oid):
                raise Incomplete("unsupported staged entry")
        old = ABSENT if old_mode == ABSENT[0] else (old_mode, old_oid)
        new = ABSENT if new_mode == ABSENT[0] else (new_mode, new_oid)
        entries[path] = old, new
    return entries


def blob_oid(data, expected):
    # Git blob identity, with no clean filters or newline conversions.
    digest = hashlib.sha1(usedforsecurity=False) if len(expected) == 40 else hashlib.sha256()
    digest.update(b"blob %d\0" % len(data))
    digest.update(data)
    return digest.hexdigest().encode("ascii")


class Preview:
    def __init__(self, deadline):
        self.output = bytearray()
        self.deadline = deadline
        self.files = 0
        self.incomplete = False

    def add(self, text):
        check_time(self.deadline)
        chunk = text.encode("utf-8")
        # Reserve space for a final explanatory marker, even on overflow.
        if len(self.output) + len(chunk) > MAX_PREVIEW - 256:
            raise Incomplete("128 KiB preview limit reached")
        self.output.extend(chunk)

    def start(self, path):
        if self.files >= MAX_FILES:
            raise Incomplete("32-file preview limit reached")
        self.files += 1
        self.add(f"\n{label(path)}\n")

    def omit(self, reason):
        self.incomplete = True
        self.add(f"[incomplete: {reason}]\n")

    def finish_failure(self, reason):
        self.incomplete = True
        self.output.extend(f"[incomplete: {reason}]\n".encode("utf-8"))

    def line(self, prefix, text):
        line = text[:-1] if text.endswith("\n") else text
        # Do not let content inject terminal controls or forge output markers.
        line = "".join(c if c.isprintable() or c == "\t" else ascii(c)[1:-1] for c in line)
        self.add(prefix + line + "\n")
        if not text.endswith("\n"):
            self.add("\\ No newline at end of file\n")

    def patch(self, path, old, new, *, had_file, has_file):
        if old == new:
            return
        try:
            if b"\0" in old or b"\0" in new:
                raise ValueError
            # Split on LF only; other characters are file contents.
            def lines(data):
                items = data.decode("utf-8").split("\n")
                return [item + "\n" for item in items[:-1]] + ([items[-1]] if items[-1] else [])

            before, after = lines(old), lines(new)
        except (UnicodeError, ValueError):
            self.omit("binary file changed; contents omitted")
            return
        # A single unified hunk around the changed region keeps worst-case
        # processing linear, unlike a full edit-distance computation.
        first = last = 0
        length = min(len(before), len(after))
        while first < length and before[first] == after[first]:
            first += 1
        while last < length - first and before[-1 - last] == after[-1 - last]:
            last += 1
        start = max(0, first - 3)
        old_end, new_end = len(before) - last, len(after) - last
        context_end = min(last, 3)
        old_count = old_end + context_end - start
        new_count = new_end + context_end - start
        self.add(f"--- {label(b'a/' + path) if had_file else '/dev/null'}\n"
                 f"+++ {label(b'b/' + path) if has_file else '/dev/null'}\n"
                 f"@@ -{start + bool(old_count)},{old_count} +{start + bool(new_count)},{new_count} @@\n")
        for line in before[start:first]:
            self.line(" ", line)
        for line in before[first:old_end]:
            self.line("-", line)
        for line in after[first:new_end]:
            self.line("+", line)
        for line in after[new_end:new_end + context_end]:
            self.line(" ", line)


def snapshot(cwd, preview):
    deadline = preview.deadline
    cwd = os.path.realpath(cwd)
    top, _ = run_git(cwd, ["rev-parse", "--show-toplevel"], deadline=deadline, reject_stderr=True)
    if not top.endswith(b"\n"):
        raise Incomplete("Git did not return a worktree root")
    root = os.fsdecode(top[:-1])
    if (not os.path.isabs(root) or os.path.normpath(root) != root
            or os.path.commonpath([cwd, root]) != root):
        raise Incomplete("Git worktree root does not contain --cwd")
    slash_fd = os.open("/", DIR_FLAGS)
    try:
        parts = os.fsencode(root).split(b"/")[1:]
        with parent_fd(slash_fd, parts, deadline) as parent:
            root_fd = os.open(parts[-1] or b".", DIR_FLAGS, dir_fd=parent)
    finally:
        os.close(slash_fd)
    try:
        root_id = identity(os.fstat(root_fd))
        overrides = [*filter_overrides(root, deadline=deadline), "core.fsmonitor=false",
                     "core.untrackedCache=false", "submodule.recurse=false", "core.hooksPath=/dev/null"]

        def git(args, limit=MAX_PREVIEW):
            if identity(os.lstat(root)) != root_id:
                raise Incomplete("worktree root changed during snapshot")
            data, truncated = run_git(root, args, deadline=deadline, overrides=overrides,
                                      max_bytes=limit, allow_truncate=True, reject_stderr=True)
            if truncated:
                raise Incomplete("Git metadata limit reached")
            return data

        raw = ["diff", "--cached", "--raw", "--no-abbrev", "-z", "--no-renames", "--no-color",
               "--no-ext-diff", "--no-textconv", "--ignore-submodules=none", "-O/dev/null"]
        # --cached handles an unborn HEAD without requiring a magic empty-tree hash.
        staged = staged_entries(git([*raw, "--ita-invisible-in-index", "--"]))
        visible = staged_entries(git([*raw, "--ita-visible-in-index", "--"]))
        intent = visible.keys() - staged.keys()
        index = index_entries(git(["ls-files", "--stage", "-t", "-z", "--"], MAX_INDEX))
        untracked = set(records(git(["ls-files", "--others", "--exclude-standard", "-z", "--"])))
        gitlinks = {path for path, entry in index.items() if entry and entry[0] == GITLINK}
        if gitlinks:
            # Never preview contents below a gitlink, irrespective of how this
            # Git version enumerates untracked paths alongside it.
            for path in tuple(untracked):
                prefix = path.rstrip(b"/")
                while prefix:
                    if prefix in gitlinks:
                        untracked.remove(path)
                        break
                    prefix = prefix.rpartition(b"/")[0]

        def blob(entry):
            mode, oid = entry
            if mode == ABSENT[0]:
                return b""
            size = int(git(["cat-file", "-s", oid], 64))
            if size < 0 or size > MAX_FILE:
                raise Incomplete("Git blob exceeds 256 KiB")
            data = git(["cat-file", "blob", oid], MAX_FILE)
            if len(data) != size or blob_oid(data, oid) != oid:
                raise Incomplete("inconsistent Git blob")
            return data

        def change(kind, path, old, new, work_data=None):
            preview.add(kind + "\n")
            if old[0] != new[0]:
                preview.add(f"mode {old[0].decode()} -> {new[0].decode()}\n")
            if GITLINK in (old[0], new[0]):
                preview.add(f"Gitlink {old[1].decode() or '-'} -> {new[1].decode() or '-'} (not recursed)\n")
                if any(mode in BLOB_MODES for mode in (old[0], new[0])):
                    preview.omit("file-to-submodule type change; contents omitted")
                return
            # Same object with a mode-only change needs no content fetch.
            if old[1] == new[1] and work_data is None:
                return
            try:
                before, after = blob(old), blob(new) if work_data is None else work_data
            except Incomplete as exc:
                preview.omit(str(exc))
            else:
                preview.patch(path, before, after, had_file=old != ABSENT, has_file=new != ABSENT)

        unverified_count = 0
        unverified_examples = []
        for path in sorted(staged.keys() | index.keys() | untracked):
            check_time(deadline)
            entry = index.get(path)
            if (path in index and entry is None) or (path in staged and staged[path] is None):
                preview.start(path)
                preview.omit("unmerged index entry")
                continue
            recorded = entry[:2] if entry and path not in intent else ABSENT
            work = None
            issue, kind = None, None
            if recorded[0] == GITLINK:
                try:
                    check_gitlink(root_fd, path, deadline)
                except Incomplete as exc:
                    issue = str(exc)
            elif entry or path in untracked:
                try:
                    work = read_worktree(root_fd, path, deadline, tracked=bool(entry))
                except Incomplete as exc:
                    issue = str(exc)
                if work is not None:
                    mode, data = work
                    if recorded[0] != mode or blob_oid(data, recorded[1]) != recorded[1]:
                        kind = "Unstaged" if entry else "Untracked"
                elif issue is None:
                    if path in intent:
                        issue = "intent-to-add worktree entry is missing"
                    elif recorded != ABSENT and not entry[2]:
                        kind = "Unstaged"
            if issue and entry and path not in staged:
                # An unreadable tracked file may be unchanged. Report that
                # coverage gap separately, without using up a changed-file slot.
                unverified_count += 1
                if len(unverified_examples) < 4:
                    unverified_examples.append((path, issue))
                continue
            if path not in staged and not kind and not issue:
                continue
            preview.start(path)
            if path in staged:
                change("Staged", path, *staged[path])
            if issue:
                preview.omit(issue)
            elif kind:
                target = (work[0], b"") if work is not None else ABSENT
                change(kind, path, recorded, target, work[1] if work is not None else None)
        if unverified_count:
            preview.omit(f"{unverified_count} tracked path(s) could not be verified; showing up to 4 examples")
            for path, issue in unverified_examples:
                preview.add(f"\n{label(path)}\n")
                preview.omit(issue)
        if identity(os.lstat(root)) != root_id:
            raise Incomplete("worktree root changed during snapshot")
        check_time(deadline)
    finally:
        os.close(root_fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--cwd", required=True, help="directory inside the Git worktree")
    args = parser.parse_args(argv)
    preview = Preview(time.monotonic() + TIME_LIMIT)
    try:
        snapshot(args.cwd, preview)
    except GitTimeout:
        preview.finish_failure("snapshot timed out")
    except GitError:
        preview.finish_failure("Git could not read the worktree snapshot")
    except Incomplete as exc:
        preview.finish_failure(str(exc))
    except (OSError, ValueError):
        preview.finish_failure("invalid or inaccessible worktree metadata")
    sys.stdout.buffer.write(preview.output or b"No changes.\n")
    return 1 if preview.incomplete else 0


if __name__ == "__main__":
    sys.exit(main())
