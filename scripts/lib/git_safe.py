"""Small, bounded subprocess wrapper for read-only Git queries on POSIX."""

from __future__ import annotations

import os
import re
import selectors
import signal
import subprocess
import time


class GitError(Exception):
    """A Git query could not return a usable result."""


class GitTimeout(GitError):
    """The shared monotonic deadline expired."""


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise GitTimeout("Git query timed out")
    return remaining


def run_git(cwd, args, *, deadline, overrides=(), max_bytes=131072,
            allow_truncate=False, reject_stderr=False):
    """Return (stdout bytes, truncated); cap each stream and share an absolute deadline.

    When stdout truncation is allowed, discard excess bytes but wait for a
    successful exit within the deadline. Stderr is never returned; exceeding
    its limit is an error, or with reject_stderr, any stderr is an error.
    Only pass trusted, read-only Git commands.
    """
    _remaining(deadline)
    if max_bytes < 0:
        raise GitError("invalid Git output limit")
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    path = os.pathsep.join(entry for entry in env.get("PATH", "").split(os.pathsep)
                           if os.path.isabs(entry))
    if not path:
        raise GitError("no absolute PATH entries for Git")
    env.update(PATH=path, LC_ALL="C", GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1")
    command = ["git"]
    for override in overrides:
        command.extend(("-c", override))
    command.extend(("-c", "core.fsmonitor=false"))
    command.extend(args)

    proc = None
    succeeded = False
    try:
        _remaining(deadline)
        proc = subprocess.Popen(
            command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
        )
        output = bytearray()
        truncated = False
        stderr_bytes = 0
        with selectors.DefaultSelector() as selector:
            selector.register(proc.stdout, selectors.EVENT_READ, True)
            selector.register(proc.stderr, selectors.EVENT_READ, False)
            while selector.get_map():
                for key, _ in selector.select(_remaining(deadline)):
                    _remaining(deadline)
                    if key.data:
                        capacity = max_bytes - len(output)
                        # Read one extra byte to distinguish an exact fit from overflow.
                        size = 65536 if truncated else min(65536, capacity + 1)
                    else:
                        size = min(65536, max_bytes - stderr_bytes + 1)
                    chunk = os.read(key.fd, size)
                    if not chunk:
                        selector.unregister(key.fileobj)
                    elif key.data:
                        if len(chunk) > capacity:
                            if not allow_truncate:
                                raise GitError("Git stdout exceeded output limit")
                            truncated = True
                        output.extend(chunk[:capacity])
                    else:
                        stderr_bytes += len(chunk)
                        if stderr_bytes > max_bytes:
                            raise GitError("Git stderr exceeded output limit")
                        if reject_stderr:
                            # Incomplete enumeration can emit warnings with exit 0.
                            raise GitError("Git emitted diagnostics on stderr")
        if proc.wait(timeout=_remaining(deadline)) != 0:
            raise GitError("Git exited unsuccessfully")
        _remaining(deadline)
        succeeded = True
        return bytes(output), truncated
    except subprocess.TimeoutExpired as error:
        raise GitTimeout("Git query timed out") from error
    except (OSError, TypeError, ValueError) as error:
        raise GitError("could not run Git query") from error
    finally:
        if proc is not None:
            if not succeeded:
                # Kill descendants too, including any that are holding a pipe open.
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
            proc.stdout.close()
            proc.stderr.close()
            if not succeeded:
                try:
                    proc.wait(timeout=0.05)
                except subprocess.TimeoutExpired:
                    pass


_FILTER_DRIVER = re.compile(rb"filter\.[A-Za-z0-9_.-]+", re.IGNORECASE)
_FILTER_VARIABLES = {b"clean", b"process", b"required"}


def filter_overrides(cwd, *, deadline):
    """Discover and disable clean/process filters or fail before querying the worktree."""
    keys, _ = run_git(
        cwd, ("config", "-z", "--name-only", "--list"), deadline=deadline, reject_stderr=True,
    )
    if not keys:
        return []
    if not keys.endswith(b"\0"):
        raise GitError("incomplete Git config key list")
    drivers = set()
    overrides = []
    for key in keys[:-1].split(b"\0"):
        _remaining(deadline)
        driver, _, variable = key.rpartition(b".")
        if not driver.lower().startswith(b"filter.") or variable.lower() not in _FILTER_VARIABLES:
            continue
        if not _FILTER_DRIVER.fullmatch(driver):
            raise GitError("unsupported Git filter name")
        if driver not in drivers:
            drivers.add(driver)
            name = driver.decode("ascii")
            overrides.extend((f"{name}.clean=", f"{name}.process=", f"{name}.required=false"))
    return overrides
