"""Resolve flat AGY Fleet role bindings without running configured commands."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import stat
import sys


PLUGIN_ROOT = Path(__file__).resolve().parents[2]
BASE_ROLES = ("scout", "plan", "worker", "reviewer", "monitor")
ROLE_ID = re.compile(r"(scout|plan|worker|reviewer|monitor)(?:-[a-z0-9][a-z0-9_-]*)?")
PROVIDER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*")
CLI_REQUIRED = {"provider", "binary", "args", "outerModel"}
CLI_EXTRA_LISTS = ("nonGitArgs", "extraDirArgs", "promptPrefixArgs")
CLI_OPTIONAL = set(CLI_EXTRA_LISTS) | {"promptInput", "stdinArg", "env", "timeoutSeconds", "preflight"}
PREFLIGHT_OPTIONAL = {"outputContains", "env", "timeoutSeconds"}
LEGACY_KEYS = ("schemaVersion", "roles", "reviews", "slots")
MIGRATE = "migrate to flat role bindings (provider/model, a trusted CLI object, or null)"
EXIT_CONFIG_ERROR = 1
EXIT_UNAVAILABLE_ROLE = 3
WRITE_SANDBOX_MODES = frozenset({"workspace-write", "danger-full-access"})
WRITE_PERMISSION_FLAGS = frozenset({
    "--dangerously-bypass-approvals-and-sandbox",
    "--full-auto",
    "--dangerously-skip-permissions",
})


class ConfigError(Exception):
    """An invalid configuration or unavailable role."""


class UnavailableRole(ConfigError):
    """A valid role ID that is missing or disabled."""


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        # Keys can contain secrets too, so don't print the duplicate's spelling.
        raise ConfigError("duplicate JSON object key")
    return result


def _invalid_constant(_value):
    raise ConfigError("invalid JSON constant")


def _absolute_path(value, layer):
    try:
        if not value:
            raise ValueError()
        return Path(value).expanduser().absolute()
    except (OSError, ValueError, RuntimeError, TypeError):
        raise ConfigError(f"{layer}: invalid or empty path") from None


def _project_root(cwd):
    path = _absolute_path(cwd, "project --cwd")
    try:
        workdir = path.resolve(strict=True)
        if workdir.is_dir():
            for directory in (workdir, *workdir.parents):
                git = directory / ".git"
                if git.is_dir() or git.is_file():  # worktrees and submodules use a file
                    return directory
            return workdir
    except (OSError, ValueError, RuntimeError):
        pass
    raise ConfigError(f"project: {path}: --cwd must be an existing accessible directory")


def _open_config(target):
    # Walk the canonical path one component at a time. O_NOFOLLOW on only the
    # final open would still allow swapping a resolved parent for a symlink.
    search = getattr(os, "O_SEARCH", getattr(os, "O_PATH", os.O_RDONLY))
    directory_flags = search | os.O_DIRECTORY | os.O_NOFOLLOW
    parent_fd = os.open(target.anchor, directory_flags)
    try:
        for part in target.parts[1:-1]:
            child_fd = os.open(part, directory_flags, dir_fd=parent_fd)
            os.close(parent_fd)
            parent_fd = child_fd
        # Opening a FIFO swapped in during resolution must not hang before fstat.
        try:
            return os.open(target.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
        except PermissionError:
            raise ConfigError("expected a readable regular file") from None
    finally:
        os.close(parent_fd)


def _read_layer(path, source, project_root):
    try:
        path.lstat()
    except FileNotFoundError:
        if source == "default":
            raise ConfigError(f"{source}: {path}: $: required config file is missing") from None
        return {}
    except (OSError, ValueError):
        raise ConfigError(f"{source}: {path}: $: cannot access config file") from None

    try:
        target = path.resolve(strict=True)
        if project_root is not None and not target.is_relative_to(project_root):
            raise ConfigError("project config must stay within the repository")
        if target == target.parent:
            raise ConfigError("expected a readable regular file")
        fd = _open_config(target)
        try:
            mode = os.fstat(fd).st_mode
            if not stat.S_ISREG(mode) or not mode & 0o444:
                raise ConfigError("expected a readable regular file")
            with os.fdopen(fd, encoding="utf-8", closefd=False) as stream:
                document = json.load(stream, object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
        finally:
            os.close(fd)
        if not isinstance(document, dict):
            raise ConfigError("expected a JSON object")
        for key in LEGACY_KEYS:
            if key in document:
                raise ConfigError(f"legacy config field {key}; {MIGRATE}")
        return document
    except ConfigError as error:
        raise ConfigError(f"{source}: {path}: $: {error}") from None
    except json.JSONDecodeError as error:
        raise ConfigError(f"{source}: {path}: $: invalid JSON at line {error.lineno}, column {error.colno}") from None
    except (OSError, ValueError, RuntimeError):
        raise ConfigError(f"{source}: {path}: $: cannot read config as UTF-8 JSON") from None


def _text(value):
    return (isinstance(value, str) and "\0" not in value
            and not re.search(r"[\ud800-\udfff]", value))


def _argv(value):
    return isinstance(value, list) and all(_text(item) for item in value)


def _tagged_args(field, items):
    return [(field, item) for item in items]


def _config_atom(value):
    # Normalize TOML spelling for the simple ASCII key and sandbox values we
    # recognize, without trying to interpret general Codex config overrides.
    value = value.strip()
    if value.startswith('"'):
        value = re.sub(r"\\\s*\r?\n\s*", "", value)
        value = re.sub(r"\\(?:u00|U000000)[0-7][0-9a-fA-F]",
                       lambda match: chr(int(match[0][2:], 16)), value)
    return value.strip("\"'").strip()


def _validate_readonly_args(tagged_argv, fail):
    for index, (field, arg) in enumerate(tagged_argv):
        if arg == "--":
            break
        if arg in WRITE_PERMISSION_FLAGS:
            fail(field, "readonly reviewer roles may not configure write-permission arguments")
        if arg in ("-s", "--sandbox"):
            if index + 1 < len(tagged_argv) and tagged_argv[index + 1][1].lower() in WRITE_SANDBOX_MODES:
                fail(field, "readonly reviewer roles may not configure write sandbox modes")
            continue
        for prefix in ("--sandbox=", "-s=", "-s"):
            if arg.startswith(prefix) and arg[len(prefix):].lower() in WRITE_SANDBOX_MODES:
                fail(field, "readonly reviewer roles may not configure write sandbox modes")
        if arg in ("-c", "--config"):
            override = tagged_argv[index + 1][1] if index + 1 < len(tagged_argv) else ""
        else:
            override = next((arg[len(prefix):] for prefix in ("--config=", "-c=", "-c")
                             if arg.startswith(prefix)), "")
        key, _, value = override.partition("=")
        if (_config_atom(key) == "sandbox_mode"
                and _config_atom(value.split("#", 1)[0]) != "read-only"):
            fail(field, "readonly reviewer roles may not configure write sandbox modes")


def _validate_cli(config, location, *, readonly=False):
    def fail(field, message):
        raise ConfigError(f"{location}{'.' + field if field else ''}: {message}")

    def fields(value, required, optional, prefix=""):
        if value.keys() - required - optional:
            fail(prefix.rstrip("."), f"unsupported CLI field; {MIGRATE}")
        for key in sorted(required - value.keys()):
            fail(prefix + key, "required CLI field is missing")

    def options(value, prefix=""):
        if "env" in value:
            env = value["env"]
            if not isinstance(env, dict) or not all(
                _text(key) and key and "=" not in key and _text(item) for key, item in env.items()
            ):
                fail(prefix + "env", "expected environment names mapped to string values")
        if "timeoutSeconds" in value:
            timeout = value["timeoutSeconds"]
            if type(timeout) is not int or timeout < 1:
                fail(prefix + "timeoutSeconds", "expected a positive integer")

    fields(config, CLI_REQUIRED, CLI_OPTIONAL)
    for key, pattern in (("provider", PROVIDER), ("outerModel", MODEL)):
        if not isinstance(config[key], str) or not pattern.fullmatch(config[key]):
            fail(key, "expected an identifier")
    if not _text(config["binary"]) or not config["binary"].strip():
        fail("binary", "expected a nonempty executable name or path")
    for key in ("args", *CLI_EXTRA_LISTS):
        if key in config and not _argv(config[key]):
            fail(key, "expected an array of argument strings")
    prompt_input = config.get("promptInput", "stdin")
    if prompt_input not in ("stdin", "arg"):
        fail("promptInput", "expected 'stdin' or 'arg'")
    if "stdinArg" in config and (not _text(config["stdinArg"]) or not config["stdinArg"]):
        fail("stdinArg", "expected a nonempty argument string")
    if "stdinArg" in config and prompt_input != "stdin":
        fail("stdinArg", "requires promptInput 'stdin'")
    if config.get("promptPrefixArgs") and prompt_input != "arg":
        fail("promptPrefixArgs", "requires promptInput 'arg'")
    if readonly:
        if "extraDirArgs" in config:
            fail("extraDirArgs", "readonly reviewer roles may not configure extraDirArgs")
        base_args = _tagged_args("args", config["args"])
        non_git_args = _tagged_args("nonGitArgs", config.get("nonGitArgs", []))
        if prompt_input == "stdin":
            tail_args = _tagged_args("stdinArg", [config["stdinArg"]]) if "stdinArg" in config else []
        else:
            tail_args = _tagged_args("promptPrefixArgs", config.get("promptPrefixArgs", []))
        _validate_readonly_args(base_args + tail_args, fail)
        if non_git_args:
            _validate_readonly_args(base_args + non_git_args + tail_args, fail)
    options(config)

    if "preflight" in config:
        value = config["preflight"]
        if not isinstance(value, dict):
            fail("preflight", "expected an object")
        fields(value, {"command"}, PREFLIGHT_OPTIONAL, "preflight.")
        command = value["command"]
        if not _argv(command) or not command or not command[0].strip():
            fail("preflight.command", "expected a nonempty argv with an executable first")
        if readonly:
            _validate_readonly_args(_tagged_args("preflight.command", command[1:]), fail)
        if "outputContains" in value and (not _text(value["outputContains"]) or not value["outputContains"]):
            fail("preflight.outputContains", "expected a nonempty string")
        options(value, "preflight.")


def load(cwd: str | Path, *, default_config: str | Path | None = None) -> dict[str, str | dict]:
    """Load defaults, user, then project, replacing (not merging) each binding."""
    root = _project_root(cwd)
    if "AGY_FLEET_DEFAULT_CONFIG" in os.environ:
        default_path = os.environ["AGY_FLEET_DEFAULT_CONFIG"]
    elif default_config is not None:
        default_path = default_config
    else:
        default_path = PLUGIN_ROOT / "config" / "roles.default.json"
    user_dir = os.environ.get("AGY_FLEET_USER_CONFIG_DIR", "~/.gemini/config/agy-fleet")
    paths = {
        "default": _absolute_path(default_path, "default"),
        "user": _absolute_path(user_dir, "user") / "roles.json",
        "project": root / ".agents" / "agy-fleet" / "roles.json",
    }
    bindings = {}
    for layer, path in paths.items():
        project = layer == "project"
        for role_id, value in _read_layer(path, layer, root if project else None).items():
            location = f"{layer}: {path}: $"
            if not ROLE_ID.fullmatch(role_id):
                raise ConfigError(f"{location}: invalid role ID; {MIGRATE}")
            location += f".{role_id}"
            if project and isinstance(bindings.get(role_id), dict):
                raise ConfigError(f"{location}: project cannot override a trusted CLI binding")
            if value is None:
                bindings.pop(role_id, None)
                continue
            if isinstance(value, str):
                provider, _, model = value.partition("/")
                if not PROVIDER.fullmatch(provider) or not MODEL.fullmatch(model):
                    raise ConfigError(f"{location}: expected 'provider/host-model-id'")
            elif project:
                raise ConfigError(f"{location}: project permits only Native strings or null; {MIGRATE}")
            elif not isinstance(value, dict):
                raise ConfigError(f"{location}: {MIGRATE}")
            elif not role_id.startswith(("worker-", "reviewer-")):
                raise ConfigError(f"{location}: CLI objects require a worker-* or reviewer-* role; {MIGRATE}")
            else:
                _validate_cli(value, location, readonly=role_id.startswith("reviewer-"))
            bindings[role_id] = value
    return bindings


def resolve(bindings: dict[str, str | dict], role_id: str) -> dict:
    """Return dispatch metadata only, never CLI execution parameters."""
    match = ROLE_ID.fullmatch(role_id)
    if not match:
        raise ConfigError("invalid role ID")
    if role_id not in bindings:
        raise UnavailableRole(f"role {role_id} is missing or disabled")
    base = match[1]
    value = bindings[role_id]
    result = {"id": role_id, "readonly": base != "worker"}
    if isinstance(value, str):
        provider, model = value.split("/", 1)
        result.update(mode="native", model=model, provider=provider)
    else:
        result.update(mode="cli", model=value["outerModel"], provider=value["provider"])
    if base == "monitor":
        result["skill"] = "swarm_monitor"
    else:
        prompt = PLUGIN_ROOT / "agents" / f"{base}.md"
        try:
            exists = prompt.is_file()
        except OSError:
            exists = False
        if not exists:
            raise ConfigError(f"plugin: {prompt}: static agent prompt is missing or inaccessible")
        result["promptPath"] = str(prompt)
    return result


def council_check(bindings: dict[str, str | dict], role_ids: list[str]) -> dict:
    """Check council membership offline; CLI members still need preflight."""
    if len(role_ids) != 3:
        raise ConfigError("council-check requires exactly three reviewer roles")
    roles = []
    seen = {}
    errors = []
    unavailable = []
    for index, role_id in enumerate(role_ids, start=1):
        match = ROLE_ID.fullmatch(role_id)
        if not match or match[1] != "reviewer":
            errors.append(f"member {index}: expected a reviewer or reviewer-* role ID")
            continue
        try:
            role = resolve(bindings, role_id)
        except UnavailableRole as error:
            unavailable.append(str(error))
            continue
        except ConfigError as error:
            errors.append(str(error))
            continue
        roles.append(role)
        provider = role["provider"]
        first_member = seen.setdefault(provider.casefold(), index)
        if first_member != index:
            errors.append(f"member {index} ({role_id}): provider {provider} duplicates member {first_member}")
    if errors:
        raise ConfigError("\n".join(errors + unavailable))
    if unavailable:
        raise UnavailableRole("\n".join(unavailable))
    return {"ok": True, "roles": roles,
            "preflightRequired": [role["id"] for role in roles if role["mode"] == "cli"]}


def summary_text(bindings: dict[str, str | dict]) -> str:
    lines = []
    for role in BASE_ROLES:
        binding = bindings.get(role)
        value = binding if isinstance(binding, str) else "missing or disabled"
        lines.append(f"- {role}: {value}\n")
    return "".join(lines)


def main() -> int:
    cli = argparse.ArgumentParser(prog="resolve-roles.sh", allow_abbrev=False)
    cli.add_argument("--cwd", default=".", metavar="DIR")
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("validate", allow_abbrev=False)
    summary = commands.add_parser("summary", allow_abbrev=False)
    summary.add_argument("--format", choices=("text",), default="text")
    commands.add_parser("role", allow_abbrev=False).add_argument("role_id", metavar="ID")
    council = commands.add_parser("council-check", allow_abbrev=False)
    council.add_argument("role_ids", metavar="REVIEWER", nargs=3)
    args = cli.parse_args()

    try:
        bindings = load(args.cwd)
        if args.command == "summary":
            sys.stdout.write(summary_text(bindings))
        else:
            if args.command == "role":
                result = resolve(bindings, args.role_id)
            elif args.command == "council-check":
                result = council_check(bindings, args.role_ids)
            else:
                result = {"ok": True}
            print(json.dumps(result, separators=(",", ":")))
    except UnavailableRole as error:
        print(error, file=sys.stderr)
        return EXIT_UNAVAILABLE_ROLE
    except ConfigError as error:
        print(error, file=sys.stderr)
        return EXIT_CONFIG_ERROR
    return 0


if __name__ == "__main__":
    sys.exit(main())
