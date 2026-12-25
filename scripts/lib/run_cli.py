"""Preflight and run one explicitly selected CLI role."""

import argparse
import base64
import codecs
from collections import deque
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import subprocess
import sys
import time

# Isolated/safe-path Python may omit the script directory from sys.path.
SCRIPT_LIB_DIR = str(Path(__file__).resolve().parent)
if not sys.path or sys.path[0] != SCRIPT_LIB_DIR:
    sys.path.insert(0, SCRIPT_LIB_DIR)

import git_safe  # noqa: E402
import resolve_roles  # noqa: E402


PLUGIN_ROOT = resolve_roles.PLUGIN_ROOT
RESULT_MARKER = "--- AGY_FLEET_CLI_RESULT_JSON ---"
DEFAULT_MAX_OUTPUT_BYTES = 65536
PIPE_CHUNK_BYTES = 65536
PLACEHOLDERS = re.compile(r"\{(?:binary|workdir|pluginRoot|dir)\}")


class SignalReceived(BaseException):
    def __init__(self, signum):
        super().__init__(f"received signal {signum}")
        self.signum = signum


def parse_args(subcommand, argv):
    parser = argparse.ArgumentParser(prog=f"{subcommand}-cli.sh", allow_abbrev=False)
    parser.add_argument("--cwd", required=True, metavar="DIR")
    parser.add_argument("--role", required=True, action="append", metavar="ROLE_ID")
    if subcommand == "run":
        parser.add_argument("--add-dir", action="append", default=[], metavar="DIR")
        parser.add_argument("--prompt-b64", action="store_true", help="read a standard Base64 UTF-8 prompt from stdin")
        parser.add_argument("--timeout", type=int, metavar="SEC")
        parser.add_argument("--max-output-bytes", type=int, default=DEFAULT_MAX_OUTPUT_BYTES, metavar="N")
    args = parser.parse_args(argv)
    if not args.cwd:
        parser.error("--cwd must not be empty")
    if len(args.role) != 1:
        parser.error("--role must be supplied exactly once")
    args.role = args.role[0]
    if subcommand == "run":
        if args.timeout is not None and args.timeout < 1:
            parser.error("--timeout must be >= 1")
        if args.max_output_bytes < 0:
            parser.error("--max-output-bytes must be >= 0")
    return args


def resolve_workdir(cwd_value):
    try:
        workdir = Path(cwd_value).expanduser().resolve(strict=True)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Error: invalid --cwd {cwd_value!r}: {error}", file=sys.stderr)
        return None
    if not workdir.is_dir():
        print(f"Error: --cwd is not a directory: {workdir}", file=sys.stderr)
        return None
    return workdir


def command_env(env, overrides):
    child_env = {**env, **overrides}
    # Empty and relative PATH entries would be interpreted against the workspace.
    # If no entries remain, use a non-directory instead of an empty PATH.
    entries = child_env.get("PATH", os.defpath).split(os.pathsep)
    child_env["PATH"] = os.pathsep.join(entry for entry in entries if os.path.isabs(entry)) or os.devnull
    return child_env


def executable_path(command, env):
    if "/" not in command and not command.startswith("~"):
        found = shutil.which(command, path=env["PATH"])
        return found if found and os.path.isfile(found) else None
    try:
        path = Path(command).expanduser()
        if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
            return str(path)
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def substitute_placeholders(text, *, binary, workdir, extra_dir=None):
    values = {"{binary}": binary, "{workdir}": workdir, "{pluginRoot}": str(PLUGIN_ROOT)}
    if extra_dir is not None:
        values["{dir}"] = extra_dir
    return PLACEHOLDERS.sub(lambda match: values.get(match[0], match[0]), text)


def _pgid_alive(pgid):
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _terminate_process_group(proc):
    pgid = proc.pid
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        proc.poll()
        return
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        proc.poll()
        if proc.returncode is not None and not _pgid_alive(pgid):
            return
        time.sleep(0.05)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        pass


class _OutputCapture:
    """Retain bounded UTF-8 head/tail data while consuming the full stream."""

    def __init__(self, limit, expected=None):
        self.limit = limit
        self.total = 0
        self.head = bytearray()
        self.tail = deque()
        self.tail_size = 0
        self.tail_limit = (limit + 1) // 2
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.expected = expected
        self.found = expected is None
        self.match_suffix = ""

    def feed(self, chunk, *, final=False):
        text = self.decoder.decode(chunk, final=final)
        if not self.found:
            scan = self.match_suffix + text
            self.found = self.expected in scan
            overlap = len(self.expected) - 1
            self.match_suffix = scan[-overlap:] if overlap and not self.found else ""

        raw = text.encode("utf-8")
        self.total += len(raw)
        self.head.extend(raw[:self.limit - len(self.head)])
        if self.tail_limit and raw:
            self.tail.append(raw[-self.tail_limit:])
            self.tail_size += len(self.tail[-1])
            while self.tail_size > self.tail_limit:
                first = self.tail.popleft()
                excess = self.tail_size - self.tail_limit
                kept = first[excess:]
                self.tail_size -= len(first) - len(kept)
                if kept:
                    self.tail.appendleft(kept)

    def render(self):
        self.feed(b"", final=True)
        if self.total <= self.limit:
            return self.head.decode("utf-8")
        if not self.limit:
            return ""
        omitted = self.total - self.limit
        marker = f"\n... [truncated {omitted} bytes] ...\n"
        budget = self.limit - len(marker)
        if budget <= 0:
            head = self.head.decode("utf-8", errors="ignore")
            return head if head.strip() else ""
        head_budget = budget // 2
        tail_budget = budget - head_budget
        head = self.head[:head_budget].decode("utf-8", errors="ignore")
        tail = b"".join(self.tail)[-tail_budget:].decode("utf-8", errors="ignore")
        return head + marker + tail if head.strip() or tail.strip() else ""


def _close_pipe(selector, pipe):
    selector.unregister(pipe)
    pipe.close()


def _pump_pipes(selector, deadline, pending):
    # Nonblocking reads and writes share the same deadline and readiness loop;
    # draining an over-budget pipe is necessary for the child to keep running.
    while selector.get_map():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        for key, event in selector.select(remaining):
            pipe = key.fileobj
            try:
                if event & selectors.EVENT_WRITE:
                    sent = os.write(key.fd, pending[:PIPE_CHUNK_BYTES])
                    pending = pending[sent:]
                    if not pending:
                        _close_pipe(selector, pipe)
                else:
                    chunk = os.read(key.fd, PIPE_CHUNK_BYTES)
                    if chunk:
                        key.data.feed(chunk)
                    else:
                        _close_pipe(selector, pipe)
            except BlockingIOError:
                continue
            except BrokenPipeError:
                if not (event & selectors.EVENT_WRITE):
                    raise
                _close_pipe(selector, pipe)
    return True


def _run_process_group(cmd, *, cwd, env, stdin_mode, stdin_bytes, timeout,
                       merge_stderr=False, max_stdout_bytes=DEFAULT_MAX_OUTPUT_BYTES, expected=None):
    def _signal_handler(signum, _frame):
        raise SignalReceived(signum)

    prev_sigterm = signal.getsignal(signal.SIGTERM)
    prev_sigint = signal.getsignal(signal.SIGINT)
    started = time.monotonic()
    timed_out = False
    proc = None
    stdout = _OutputCapture(max_stdout_bytes, expected)
    stderr = _OutputCapture(DEFAULT_MAX_OUTPUT_BYTES)
    exit_code = None
    signal_exit = None
    os_error = None

    try:
        signal.signal(signal.SIGTERM, _signal_handler)
        signal.signal(signal.SIGINT, _signal_handler)
        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            env=env,
            stdin=stdin_mode,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT if merge_stderr else subprocess.PIPE,
            start_new_session=True,
        )
        deadline = time.monotonic() + timeout
        with selectors.DefaultSelector() as selector:
            for pipe, capture in ((proc.stdout, stdout), (proc.stderr, stderr)):
                if pipe is not None:
                    os.set_blocking(pipe.fileno(), False)
                    selector.register(pipe, selectors.EVENT_READ, capture)
            if proc.stdin is not None:
                if stdin_bytes:
                    os.set_blocking(proc.stdin.fileno(), False)
                    selector.register(proc.stdin, selectors.EVENT_WRITE)
                else:
                    proc.stdin.close()
            if _pump_pipes(selector, deadline, memoryview(stdin_bytes or b"")):
                try:
                    exit_code = proc.wait(timeout=max(0, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    pass
            if exit_code is None:
                timed_out = True
                if proc.stdin is not None and not proc.stdin.closed:
                    _close_pipe(selector, proc.stdin)
                _terminate_process_group(proc)
                try:
                    _pump_pipes(selector, time.monotonic() + 2, memoryview(b""))
                except OSError:
                    pass  # Keep the output already captured before the drain stopped.
                exit_code = 124
    except SignalReceived as sig:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        if proc is not None:
            _terminate_process_group(proc)
        signal_exit = 128 + sig.signum
    except OSError as error:
        os_error = error
        if proc is not None:
            _terminate_process_group(proc)
    finally:
        if proc is not None:
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                if pipe is not None:
                    pipe.close()
        signal.signal(signal.SIGTERM, prev_sigterm)
        signal.signal(signal.SIGINT, prev_sigint)

    duration_ms = int((time.monotonic() - started) * 1000)
    stdout_text = stdout.render()
    return {
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration_ms": duration_ms,
        "stdout": stdout_text,
        "stderr": stderr.render(),
        "output_matches": stdout.found,
        "signal_exit": signal_exit,
        "os_error": os_error,
    }


def run_preflight(preflight, role_id, workdir, binary_path, env):
    if preflight is None:
        print(f"Preflight OK: {role_id} ({binary_path}, no preflight command)")
        return 0
    cmd = [
        substitute_placeholders(part, binary=binary_path, workdir=str(workdir))
        for part in preflight["command"]
    ]
    env = command_env(env, preflight.get("env", {}))
    command = executable_path(cmd[0], env)
    if command is None:
        print(
            f"Error: preflight command failed to start for role {role_id!r}: {cmd[0]!r} is not executable",
            file=sys.stderr,
        )
        return 1
    cmd[0] = command
    timeout = preflight.get("timeoutSeconds", 30)
    expected = preflight.get("outputContains")
    outcome = _run_process_group(
        cmd,
        cwd=workdir,
        env=env,
        stdin_mode=subprocess.DEVNULL,
        stdin_bytes=None,
        timeout=timeout,
        merge_stderr=True,
        expected=expected,
    )
    if outcome["signal_exit"] is not None:
        return outcome["signal_exit"]
    if outcome["os_error"] is not None:
        print(
            f"Error: preflight command failed to start for role {role_id!r}: {outcome['os_error']}",
            file=sys.stderr,
        )
        return 1

    output = outcome["stdout"]
    if outcome["timed_out"]:
        print(
            f"Error: preflight command timed out after {timeout}s for role {role_id!r}\n{output}".rstrip(),
            file=sys.stderr,
        )
        return 1
    if outcome["exit_code"] != 0:
        print(
            f"Error: preflight command exited {outcome['exit_code']} for role {role_id!r}:\n{output}".rstrip(),
            file=sys.stderr,
        )
        return 1
    if not outcome["output_matches"]:
        print(
            f"Error: preflight output for role {role_id!r} did not contain {expected!r}:\n{output}".rstrip(),
            file=sys.stderr,
        )
        return 1
    print(f"Preflight OK: {role_id} ({binary_path})")
    return 0


def detect_git_worktree(workdir):
    try:
        stdout, truncated = git_safe.run_git(
            workdir, ["rev-parse", "--is-inside-work-tree"], deadline=time.monotonic() + 2,
        )
    except git_safe.GitError:
        return False
    return not truncated and stdout.strip() == b"true"


def _read_base64_prompt():
    encoded = sys.stdin.buffer.read()
    raw = base64.b64decode(encoded, validate=True)
    if base64.b64encode(raw) != encoded:
        raise ValueError("noncanonical Base64")
    return raw.decode("utf-8")


def run_cli_command(args, role, cli_cfg, workdir, binary_path, env):
    prompt_input = cli_cfg.get("promptInput", "stdin")
    if args.prompt_b64:
        if prompt_input != "stdin":
            print("Error: --prompt-b64 requires a role with promptInput: stdin", file=sys.stderr)
            return 2
        try:
            prompt = _read_base64_prompt()
        except ValueError:
            print("Error: --prompt-b64 requires standard Base64 encoding of UTF-8 on stdin", file=sys.stderr)
            return 2
    else:
        prompt = sys.stdin.read()
    if not prompt.strip():
        print("Error: prompt on stdin must not be empty", file=sys.stderr)
        return 2

    extra_dir_args = cli_cfg.get("extraDirArgs", [])
    if args.add_dir and not extra_dir_args:
        print(f"Error: role {role['id']!r} does not configure extraDirArgs for --add-dir", file=sys.stderr)
        return 2

    cmd = [binary_path]
    cmd.extend(
        substitute_placeholders(part, binary=binary_path, workdir=str(workdir))
        for part in cli_cfg["args"]
    )
    non_git_args = cli_cfg.get("nonGitArgs", [])
    if non_git_args and not detect_git_worktree(workdir):
        cmd.extend(
            substitute_placeholders(part, binary=binary_path, workdir=str(workdir))
            for part in non_git_args
        )
    for extra_dir in args.add_dir:
        try:
            extra_dir_val = str(Path(extra_dir).expanduser()) if extra_dir.startswith("~") else extra_dir
        except RuntimeError as error:
            print(f"Error: invalid --add-dir {extra_dir!r}: {error}", file=sys.stderr)
            return 2
        cmd.extend(
            substitute_placeholders(part, binary=binary_path, workdir=str(workdir), extra_dir=extra_dir_val)
            for part in extra_dir_args
        )

    if prompt_input == "stdin":
        if cli_cfg.get("stdinArg") is not None:
            cmd.append(cli_cfg["stdinArg"])
        stdin_mode = subprocess.PIPE
        stdin_bytes = prompt.encode("utf-8")
    else:
        cmd.extend(cli_cfg.get("promptPrefixArgs", []))
        cmd.append(prompt)
        stdin_mode = subprocess.DEVNULL
        stdin_bytes = None

    timeout = args.timeout if args.timeout is not None else cli_cfg.get("timeoutSeconds", 600)

    outcome = _run_process_group(
        cmd,
        cwd=workdir,
        env=env,
        stdin_mode=stdin_mode,
        stdin_bytes=stdin_bytes,
        timeout=timeout,
        max_stdout_bytes=args.max_output_bytes,
    )
    if outcome["signal_exit"] is not None:
        return outcome["signal_exit"]
    if outcome["os_error"] is not None:
        print(f"Error: failed to execute CLI binary {binary_path!r}: {outcome['os_error']}", file=sys.stderr)
        return 1

    exit_code = outcome["exit_code"]
    timed_out = outcome["timed_out"]
    duration_ms = outcome["duration_ms"]
    rendered_stdout = outcome["stdout"]
    stderr_text = outcome["stderr"]
    if stderr_text:
        sys.stderr.write(stderr_text)
        if not stderr_text.endswith("\n"):
            sys.stderr.write("\n")

    empty_output = rendered_stdout.strip() == ""
    if not empty_output:
        sys.stdout.write(rendered_stdout)
        if not rendered_stdout.endswith("\n"):
            sys.stdout.write("\n")

    result_payload = {
        "role": role["id"],
        "binary": binary_path,
        "exitCode": exit_code,
        "timedOut": timed_out,
        "durationMs": duration_ms,
        "emptyOutput": empty_output,
        "workdir": str(workdir),
        "provider": role["provider"],
    }
    sys.stdout.write(f"{RESULT_MARKER}\n{json.dumps(result_payload, separators=(',', ':'))}\n")

    if timed_out:
        return 124
    if role["readonly"] and exit_code == 0 and empty_output:
        return 5
    if exit_code != 0:
        return 1
    return 0


def main(argv=None):
    args_list = sys.argv[1:] if argv is None else list(argv)
    if not args_list or args_list[0] not in ("preflight", "run"):
        print("Usage: run_cli.py {preflight|run} ...", file=sys.stderr)
        return 2
    subcommand = args_list[0]
    args = parse_args(subcommand, args_list[1:])
    workdir = resolve_workdir(args.cwd)
    if workdir is None:
        return 2
    try:
        bindings = resolve_roles.load(workdir)
        role = resolve_roles.resolve(bindings, args.role)
    except resolve_roles.UnavailableRole as error:
        print(f"Error: {error}", file=sys.stderr)
        return resolve_roles.EXIT_UNAVAILABLE_ROLE
    except resolve_roles.ConfigError as error:
        print(error, file=sys.stderr)
        return resolve_roles.EXIT_CONFIG_ERROR
    if role["mode"] != "cli":
        print(f"Error: role {args.role!r} is in {role['mode']!r} mode, not 'cli'", file=sys.stderr)
        return 1
    if subcommand == "run" and args.add_dir and role["readonly"]:
        print(f"Error: readonly role {role['id']!r} does not permit --add-dir", file=sys.stderr)
        return 2

    cli_cfg = bindings[args.role]
    env = command_env(os.environ, cli_cfg.get("env", {}))
    binary = cli_cfg["binary"].replace("{pluginRoot}", str(PLUGIN_ROOT))
    binary_path = executable_path(binary, env)
    if binary_path is None:
        print(f"Error: no executable binary found for role {args.role!r}: {binary!r}", file=sys.stderr)
        return 127
    if subcommand == "preflight":
        return run_preflight(cli_cfg.get("preflight"), role["id"], workdir, binary_path, env)
    return run_cli_command(args, role, cli_cfg, workdir, binary_path, env)


if __name__ == "__main__":
    sys.exit(main())
