"""Preflight and run one explicitly selected CLI role."""

import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

# Isolated/safe-path Python may omit the script directory from sys.path.
SCRIPT_LIB_DIR = str(Path(__file__).resolve().parent)
if not sys.path or sys.path[0] != SCRIPT_LIB_DIR:
    sys.path.insert(0, SCRIPT_LIB_DIR)

import resolve_roles  # noqa: E402


PLUGIN_ROOT = resolve_roles.PLUGIN_ROOT
RESULT_MARKER = "--- AGY_FLEET_CLI_RESULT_JSON ---"
DEFAULT_MAX_OUTPUT_BYTES = 65536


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
    result = (
        text.replace("{binary}", binary)
        .replace("{workdir}", workdir)
        .replace("{pluginRoot}", str(PLUGIN_ROOT))
    )
    if extra_dir is not None:
        result = result.replace("{dir}", extra_dir)
    return result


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


def _run_process_group(cmd, *, cwd, env, stdin_mode, stdin_bytes, timeout, merge_stderr=False):
    def _signal_handler(signum, _frame):
        raise SignalReceived(signum)

    prev_sigterm = signal.getsignal(signal.SIGTERM)
    prev_sigint = signal.getsignal(signal.SIGINT)
    started = time.monotonic()
    timed_out = False
    proc = None
    stdout_bytes = b""
    stderr_bytes = b""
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
        try:
            stdout_bytes, stderr_bytes = proc.communicate(input=stdin_bytes, timeout=timeout)
            exit_code = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            _terminate_process_group(proc)
            try:
                stdout_bytes, stderr_bytes = proc.communicate(timeout=2.0)
            except (subprocess.TimeoutExpired, OSError):
                stdout_bytes, stderr_bytes = b"", b""
            exit_code = 124
    except SignalReceived as sig:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        if proc is not None:
            _terminate_process_group(proc)
        signal_exit = 128 + sig.signum
    except OSError as error:
        os_error = error
    finally:
        signal.signal(signal.SIGTERM, prev_sigterm)
        signal.signal(signal.SIGINT, prev_sigint)

    duration_ms = int((time.monotonic() - started) * 1000)
    return {
        "exit_code": exit_code,
        "timed_out": timed_out,
        "duration_ms": duration_ms,
        "stdout_bytes": stdout_bytes,
        "stderr_bytes": stderr_bytes or b"",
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
    outcome = _run_process_group(
        cmd,
        cwd=workdir,
        env=env,
        stdin_mode=subprocess.DEVNULL,
        stdin_bytes=None,
        timeout=timeout,
        merge_stderr=True,
    )
    if outcome["signal_exit"] is not None:
        return outcome["signal_exit"]
    if outcome["os_error"] is not None:
        print(
            f"Error: preflight command failed to start for role {role_id!r}: {outcome['os_error']}",
            file=sys.stderr,
        )
        return 1

    output = outcome["stdout_bytes"].decode("utf-8", errors="replace")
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
    expected = preflight.get("outputContains")
    if expected is not None and expected not in output:
        print(
            f"Error: preflight output for role {role_id!r} did not contain {expected!r}:\n{output}".rstrip(),
            file=sys.stderr,
        )
        return 1
    print(f"Preflight OK: {role_id} ({binary_path})")
    return 0


def detect_git_worktree(workdir):
    env = command_env(os.environ, {"GIT_OPTIONAL_LOCKS": "0"})
    try:
        result = subprocess.run(
            ["git", "-C", str(workdir), "rev-parse", "--is-inside-work-tree"],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
        )
    except OSError:
        return False
    return result.returncode == 0 and result.stdout.strip() == b"true"


def truncate_output(text, max_bytes):
    if max_bytes <= 0 or not text.strip():
        return ""
    raw = text.encode("utf-8", errors="replace")
    if len(raw) <= max_bytes:
        return text
    omitted = len(raw) - max_bytes
    marker = f"\n... [truncated {omitted} bytes] ...\n".encode("utf-8")
    if max_bytes <= len(marker):
        head = raw[:max_bytes].decode("utf-8", errors="ignore")
        return head if head.strip() else ""
    budget = max_bytes - len(marker)
    head_budget = budget // 2
    tail_budget = budget - head_budget
    head = raw[:head_budget].decode("utf-8", errors="ignore")
    tail = raw[len(raw) - tail_budget:].decode("utf-8", errors="ignore") if tail_budget else ""
    if not head.strip() and not tail.strip():
        return ""
    return head + marker.decode("utf-8") + tail


def run_cli_command(args, role, cli_cfg, workdir, binary_path, env):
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

    if cli_cfg.get("promptInput", "stdin") == "stdin":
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
        merge_stderr=False,
    )
    if outcome["signal_exit"] is not None:
        return outcome["signal_exit"]
    if outcome["os_error"] is not None:
        print(f"Error: failed to execute CLI binary {binary_path!r}: {outcome['os_error']}", file=sys.stderr)
        return 1

    exit_code = outcome["exit_code"]
    timed_out = outcome["timed_out"]
    duration_ms = outcome["duration_ms"]
    stdout_bytes = outcome["stdout_bytes"]
    stderr_bytes = outcome["stderr_bytes"]

    stdout_text = stdout_bytes.decode("utf-8", errors="replace")
    stderr_text = stderr_bytes.decode("utf-8", errors="replace")
    if stderr_text:
        sys.stderr.write(stderr_text)
        if not stderr_text.endswith("\n"):
            sys.stderr.write("\n")

    rendered_stdout = truncate_output(stdout_text, args.max_output_bytes)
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
