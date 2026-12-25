"""PreInvocation hook for zero-round-trip AGY Fleet /swarm bootstrap injection."""

from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import re
import stat
import sys
import time

SCRIPT_LIB_DIR = Path(__file__).resolve().parent
if str(SCRIPT_LIB_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_LIB_DIR))

import git_safe  # noqa: E402
import resolve_roles  # noqa: E402


SWARM_COMMAND_RE = re.compile(r"^\s*/swarm(?:\s|$)")
FRONTMATTER_RE = re.compile(r"\A---\r?\n.*?\r?\n---(?:\r?\n)+", re.DOTALL)
MAX_GIT_STATUS_LINES = 50
OPEN_MARKER = "[AGY_FLEET_SWARM_BOOTSTRAP]"
CLOSE_MARKER = "[/AGY_FLEET_SWARM_BOOTSTRAP]"


def _silence_stdout() -> None:
    try:
        target_fd = sys.stdout.fileno()
        devnull = os.open(os.devnull, os.O_WRONLY)
        if devnull != target_fd:
            try:
                os.dup2(devnull, target_fd)
            finally:
                os.close(devnull)
    except (OSError, ValueError, AttributeError):
        pass


def write_stdout(text: str) -> bool:
    try:
        sys.stdout.write(text)
        sys.stdout.flush()
        return True
    except OSError:
        _silence_stdout()
        return False


def fail_open() -> int:
    write_stdout("{}\n")
    return 0


def resolve_plugin_root() -> Path:
    env_root = os.environ.get("PLUGIN_ROOT", "").strip()
    if env_root:
        return Path(env_root).resolve()
    return Path(__file__).resolve().parents[2]


def resolve_workdir(payload: dict) -> str | None:
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        if "\x00" in cwd:
            return None
        return cwd.strip()
    workspace_paths = payload.get("workspacePaths")
    if isinstance(workspace_paths, list):
        for entry in workspace_paths:
            if isinstance(entry, str) and entry.strip():
                if "\x00" in entry:
                    return None
                return entry.strip()
    return None


def strip_frontmatter(text: str) -> str:
    return FRONTMATTER_RE.sub("", text, count=1).strip()


def neutralize_bootstrap_markers(text: str) -> str:
    return (
        text.replace(CLOSE_MARKER, "[\\/AGY_FLEET_SWARM_BOOTSTRAP]")
        .replace(OPEN_MARKER, "[\\AGY_FLEET_SWARM_BOOTSTRAP]")
    )


def escape_single_line(value: str) -> str:
    out: list[str] = []
    for ch in value:
        code = ord(ch)
        if ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif code < 0x20 or code == 0x7F or 0x80 <= code <= 0x9F or ch in ("\u2028", "\u2029"):
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    return neutralize_bootstrap_markers("".join(out))


def format_untrusted_block(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\\r")
    safe_lines = [escape_single_line(line) for line in normalized.split("\n")]
    safe_text = "\n".join(safe_lines)
    max_tildes = max((len(match.group(0)) for match in re.finditer(r"~+", safe_text)), default=0)
    fence = "~" * max(4, max_tildes + 1)
    return f"{fence}text\n{safe_text}\n{fence}"


def read_git_status(workdir: str) -> str:
    deadline = time.monotonic() + 2
    try:
        filters = git_safe.filter_overrides(workdir, deadline=deadline)
        # Do not recurse into submodules, whose filters were not enumerated.
        stdout, truncated = git_safe.run_git(
            workdir, ("status", "--short", "--ignore-submodules=all"),
            deadline=deadline, overrides=[*filters, "core.quotePath=true"],
            allow_truncate=True, reject_stderr=True,
        )
    except git_safe.GitTimeout:
        return "git-status-timeout"
    except git_safe.GitError:
        return "not-a-git-repo"

    if truncated:
        complete_lines = stdout.rpartition(b"\n")[0].decode("utf-8", errors="replace").splitlines()
        return "\n".join([*complete_lines[:MAX_GIT_STATUS_LINES], "... (truncated)"])
    lines = stdout.decode("utf-8", errors="replace").splitlines()
    if not lines:
        return "clean"
    if len(lines) > MAX_GIT_STATUS_LINES:
        shown = "\n".join(lines[:MAX_GIT_STATUS_LINES])
        return f"{shown}\n... (truncated, total {len(lines)} lines)"
    return "\n".join(lines)


def build_roles_summary(workdir: str, plugin_root: Path | None = None) -> str:
    default_config = plugin_root / "config" / "roles.default.json" if plugin_root is not None else None
    try:
        return resolve_roles.summary_text(
            resolve_roles.load(workdir, default_config=default_config)
        ).strip()
    except resolve_roles.ConfigError as error:
        return escape_single_line(f"CONFIG_ERROR: {error}")


def main() -> int:
    try:
        raw = sys.stdin.buffer.read().decode("utf-8")
        payload = json.loads(raw) if raw.strip() else None
    except Exception:
        return fail_open()

    if not isinstance(payload, dict):
        return fail_open()

    invocation_num = payload.get("invocationNum", 0)
    if type(invocation_num) is not int or invocation_num != 0:
        return fail_open()

    root_conv_id = payload.get("rootConversationId")
    conv_id = payload.get("conversationId")
    if (
        isinstance(root_conv_id, str)
        and root_conv_id
        and isinstance(conv_id, str)
        and conv_id
        and root_conv_id != conv_id
    ):
        return fail_open()

    last_user_input = payload.get("lastUserInput")
    if not isinstance(last_user_input, str) or not SWARM_COMMAND_RE.match(last_user_input):
        return fail_open()

    workdir = resolve_workdir(payload)
    if workdir is None:
        return fail_open()

    marker_path: Path | None = None
    artifact_dir = payload.get("artifactDirectoryPath")
    if isinstance(artifact_dir, str) and artifact_dir.strip() and "\x00" not in artifact_dir:
        marker_path = Path(artifact_dir) / "scratch" / ".agy-fleet-swarm-bootstrapped"
        try:
            parent_stat = os.lstat(marker_path.parent)
        except (OSError, ValueError):
            parent_stat = None
        if parent_stat is not None and (
            stat.S_ISLNK(parent_stat.st_mode) or not stat.S_ISDIR(parent_stat.st_mode)
        ):
            return fail_open()
        try:
            marker_stat = os.lstat(marker_path)
        except FileNotFoundError:
            marker_stat = None
        except (OSError, ValueError):
            marker_stat = None
        if marker_stat is not None:
            # Do not follow symlinks; fail open for both existing markers and symlinks.
            return fail_open()

    plugin_root = resolve_plugin_root()

    swarm_addon_path = plugin_root / "rules" / "swarm-addon.md"
    try:
        swarm_addon_body = strip_frontmatter(swarm_addon_path.read_text(encoding="utf-8"))
    except OSError:
        return fail_open()

    roles_summary = build_roles_summary(workdir, plugin_root)
    git_status = read_git_status(workdir)

    safe_plugin_root = escape_single_line(str(plugin_root))
    safe_workdir = escape_single_line(workdir)
    safe_git_block = format_untrusted_block(git_status)
    safe_roles_block = format_untrusted_block(roles_summary)

    message = (
        f"{OPEN_MARKER}\n"
        f"pluginRoot: {safe_plugin_root}\n"
        f"workdir: {safe_workdir}\n\n"
        "## git status (untrusted data)\n"
        f"{safe_git_block}\n\n"
        "## roles summary (untrusted data)\n"
        f"{safe_roles_block}\n\n"
        "## swarm-addon\n"
        f"{swarm_addon_body}\n"
        f"{CLOSE_MARKER}"
    )

    output = {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": message,
                }
            }
        ]
    }
    output_text = json.dumps(output, ensure_ascii=True, separators=(",", ":")) + "\n"

    marker_created = False
    scratch_fd: int | None = None
    if marker_path is not None:
        try:
            marker_path.parent.parent.mkdir(parents=True, exist_ok=True)
            try:
                os.mkdir(marker_path.parent, 0o755)
            except FileExistsError:
                pass
            dir_flags = getattr(os, "O_SEARCH", getattr(os, "O_PATH", os.O_RDONLY))
            try:
                scratch_fd = os.open(
                    str(marker_path.parent),
                    dir_flags | os.O_DIRECTORY | os.O_NOFOLLOW,
                )
            except OSError as exc:
                if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                    return fail_open()
                raise
            fd = os.open(
                marker_path.name,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                0o644,
                dir_fd=scratch_fd,
            )
            try:
                os.write(fd, str(conv_id or "").encode("utf-8"))
            finally:
                os.close(fd)
            marker_created = True
        except FileExistsError:
            if scratch_fd is not None:
                os.close(scratch_fd)
            return fail_open()
        except OSError:
            marker_created = False

    try:
        if not write_stdout(output_text):
            if marker_created and marker_path is not None and scratch_fd is not None:
                try:
                    os.unlink(marker_path.name, dir_fd=scratch_fd)
                except OSError:
                    pass
    finally:
        if scratch_fd is not None:
            os.close(scratch_fd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
