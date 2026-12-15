# AGY Fleet

AGY Fleet is a portable agy plugin. It combines single-file, on-demand Swarm
Coordinator rules (`rules/swarm-addon.md`), `PreInvocation` bootstrap
acceleration, four specialized agent prompts (`scout`, `plan`, `worker`,
`reviewer`), 8 on-demand playbooks, 12 standalone engineering skills, and Schema
v2 dynamic `native` / `cli` role execution. Swarm coordination starts when you
invoke `/swarm` or resume an active Swarm.

## Install and migrate

If either predecessor is installed, disable it with agy before installing
AGY Fleet to avoid duplicate rules, skills, and agents. You can also uninstall it
with `agy plugin uninstall <name>`.

```sh
agy plugin disable swarm-addon
agy plugin disable subagent-roles
```

Install the plugin from its GitHub repository (preferred).

```sh
agy plugin install https://github.com/lfld287/agy-fleet
```

You can also install the plugin from its local directory.

```sh
agy plugin install /path/to/agy-fleet
```

## Architecture (Schema v2)

AGY Fleet Schema v2 (`"schemaVersion": 2`, v1 is no longer supported) removes all
CLI-specific hardcoding. Every role runs in `"native"` or `"cli"` mode:

- **`mode: "native"`**: Runs directly on a native host model (`native.model`).
- **`mode: "cli"`**: Uses a thin Swarm outer driver (default
  `outerModel: "gemini-4-hydrogen-low"`, reusing Swarm native
  `concurrentWorkspace: "share"` for isolated concurrent writes) that invokes
  the unified deterministic runner `scripts/run-cli.sh`. Session-level readiness
  checks run through `scripts/preflight-cli.sh`.

### Role configuration and 3-layer merge

AGY Fleet merges three layers in order of increasing priority:

1. Plugin defaults in [`config/roles.default.json`](config/roles.default.json)
2. User overrides in `${AGY_FLEET_USER_CONFIG_DIR:-$HOME/.gemini/config/agy-fleet}/roles.json`
3. Project overrides in `<repo>/.agents/agy-fleet/roles.json`

Relative `prompt` names resolve under `agents/` in those same layer
directories (project -> user -> plugin root).

**Project-layer `cli` security boundary:** By default, project-level
`<repo>/.agents/agy-fleet/roles.json` is forbidden from defining or overriding any
non-`null` `roles.*.cli` block (preventing untrusted repositories from
injecting arbitrary shell commands or overriding controlled tool settings); only
the plugin default and user layers are trusted for `cli` definitions. Project
overrides may still change `mode` (switching between default/user-defined
`native` and `cli`), `native`, `prompt`, `reviews`, `slots`, or set
`"cli": null`. To explicitly allow project-level `roles.*.cli`, pass
`--allow-project-cli` to `resolve-roles.sh` / `preflight-cli.sh` / `run-cli.sh`
or set `AGY_FLEET_ALLOW_PROJECT_CLI=1`. This opt-in also applies to project-level
`rework` and `fallback` overrides.

**Built-in slots:**
- Role slots (`ROLE_SLOTS`): `recon`, `plan` (bidirectional, see below), `implement`, `monitor`
- Review slots (`REVIEW_SLOTS`): `review`, `interrogate`, `council` (all three bidirectional, see below)
- Bidirectional slots (`plan`, `review`, `interrogate`, `council`): each accepts either a single readonly role (`roles.*`) or a multi-member review/design group (`reviews.*`). Defining the same ID in both `roles` and `reviews` for a bidirectional slot fails validation as ambiguous. When consuming `resolve-roles.sh slot <name>`, inspect the returned `kind` (`"role"` or `"review"`) to read `role` vs `review` (and pass `--role <role.id>` vs `--review <review.id>` to `preflight-cli.sh` when `requiresCliPreflight` is true).

When a user explicitly requests review by a specific CLI tool (such as `codex`,
`pi`, `omp`, or `claude`), resolve it directly via `resolve-roles.sh role <id>`
or a custom `review <id>` entry rather than a dedicated built-in slot.

The default `roles.default.json` configures `worker` in Native mode
(`gemini-4-hydrogen-medium`) with an opt-in Codex CLI preset (`mode: "cli"`,
Codex inline args, `outerModel: "gemini-4-hydrogen-low"`, with Native
fallback), and enables `reviewer-codex` (Codex inline read-only args,
`outerModel: "gemini-4-hydrogen-low"`, used in `council`) as a built-in CLI
role. Both `cli` blocks ship with `"rework": null` and `"fallback": null`.

### Resolver commands

Role resolution requires Bash and Python 3.9+. From the plugin root, use
`--cwd` to select the project configuration:

```sh
scripts/resolve-roles.sh --cwd /path/to/repo validate
scripts/resolve-roles.sh --cwd /path/to/repo summary --format text
scripts/resolve-roles.sh --cwd /path/to/repo summary --format json
scripts/resolve-roles.sh --cwd /path/to/repo dump
scripts/resolve-roles.sh --cwd /path/to/repo role worker
scripts/resolve-roles.sh --cwd /path/to/repo slot implement
scripts/resolve-roles.sh --cwd /path/to/repo review council
scripts/resolve-roles.sh --cwd /path/to/repo cli-roles --format json
scripts/resolve-roles.sh --cwd /path/to/repo cli-roles --format lines
```

Use `summary [--format json|text]` for a compact overview of resolved roles,
slots, and reviews (defaults to `json`; use `--format text` as the recommended
fallback when the `PreInvocation` hook did not inject a bootstrap snapshot), and
`dump` when full resolved JSON is needed.

### Single-file rules and `PreInvocation` bootstrap

All Swarm Coordinator rules, hard guardrails, role/preflight procedures, and
routing tables live in a single file: [rules/swarm-addon.md](rules/swarm-addon.md)
(eliminating two-hop indirection). When the `PreInvocation` hook (`hooks.json`
and `scripts/swarm-bootstrap-hook.sh`) injects `[AGY_FLEET_SWARM_BOOTSTRAP]`
with the rules, effective role summary, and `git status` snapshot, the
Coordinator short-circuits and skips re-reading `rules/swarm-addon.md` or
re-running `resolve-roles.sh summary`/`dump`.

In single-agent mode, the host's `invoke_subagent` discovery is limited to the
plugin's static `agents/*.md` files. Custom roles in `roles.json` are available
to Swarm and other dispatch that uses `resolve-roles.sh`.

## Dynamic CLI configuration (`roles.*.cli`)

A role with `"mode": "cli"` defines its behavior under `roles.<id>.cli`:

| Field | Description |
|---|---|
| `provider` | Underlying model provider identifier (e.g., `"openai"`, `"anthropic"`, `"google"`) — must name the model provider rather than the CLI tool name, as it is used for heterogeneous review provider counting |
| `binary` | Primary executable name or path; supports `{pluginRoot}` placeholder |
| `fallbackBinaries` | Ordered fallback executable paths checked if `binary` is not on `PATH` |
| `args` | Base CLI arguments; supports `{workdir}`, `{binary}`, and `{pluginRoot}` placeholders |
| `nonGitArgs` | Extra arguments appended automatically when `--cwd` is outside a Git worktree |
| `extraDirArgs` | Argument template per `--add-dir`; supports `{dir}` placeholder |
| `promptInput` | `"stdin"` or `"arg"` |
| `stdinArg` | Optional flag/token appended when `promptInput` is `"stdin"` (e.g., `"-"`) |
| `promptPrefixArgs` | Arguments placed immediately before the prompt argument when `promptInput` is `"arg"` |
| `env` | Map of environment variables injected when executing the CLI |
| `timeoutSeconds` | Per-invocation wall-clock timeout in seconds |
| `preflight` | Object `{command, outputContains, env, timeoutSeconds}` for `preflight-cli.sh` |
| `outerModel` | **Required** when `mode: "cli"` (the resolver does not auto-fill a default; `config/roles.default.json` uses `"gemini-4-hydrogen-low"`) |
| `outerLowQuotaFallback` | Fallback outer driver model on quota exhaustion |
| `fallbackToNativeOnPreflightFail` | Whether Coordinator may fall back to `native` if preflight fails and no CLI fallback is usable |
| `fallbackToNativeOnTransientFailure` | Whether Coordinator may fall back to `native` on zero-diff transient failure if no CLI fallback is usable |
| `rework` | Optional object for `CLI_PROFILE: rework`. Inherits same-binary settings or isolates cross-binary settings. No nested `rework`/`fallback` or `fallbackToNativeOn*` keys. |
| `fallback` | Optional object for `CLI_PROFILE: fallback`. Inherits same-binary settings or isolates cross-binary settings. No nested `rework`/`fallback` or `fallbackToNativeOn*` keys. |

### Profile inheritance

`CLI_PROFILE: default` uses the base `cli`. A missing or `null` `cli.rework`
also uses the base CLI when rework is requested. A missing or `null`
`cli.fallback` means there is no CLI-level fallback.

`rework` and `fallback` accept only `provider`, `binary`, `fallbackBinaries`,
`args`, `nonGitArgs`, `extraDirArgs`, `promptInput`, `stdinArg`,
`promptPrefixArgs`, `env`, `timeoutSeconds`, `preflight`, `outerModel`, and
`outerLowQuotaFallback`.
`fallbackToNativeOnPreflightFail` and `fallbackToNativeOnTransientFailure`
belong on the base `cli` only.

- **Same binary** (omitted `binary` or the same value as the base): omitted
  fields inherit from the base. An explicit list replaces the entire list
  (`args`, `fallbackBinaries`, `nonGitArgs`, `extraDirArgs`,
  `promptPrefixArgs`); `null` clears it to `[]`. An `env`
  object merges into the base environment, with overrides winning; `env: null`
  clears the configured map to `{}`. A `preflight` object replaces the entire
  check; `preflight: null` clears it.
- **Different binary:** start with empty `fallbackBinaries`, `args`,
  `nonGitArgs`, `extraDirArgs`, `promptPrefixArgs`, and `env`, and no `stdinArg`
  or `preflight`. Only
  `provider`, `promptInput`, `timeoutSeconds`, `outerModel`, and
  `outerLowQuotaFallback` inherit. Set `provider` explicitly if the new command
  uses a different model provider.
- In either case, `stdinArg: null` and `outerLowQuotaFallback: null` clear
  those fields; `timeoutSeconds: null` inherits the base timeout. When
  `promptInput` changes to `arg`, an omitted `stdinArg` is cleared. When it
  changes to `stdin`, omitted `promptPrefixArgs` are cleared.

### Coordinator fallback and rework

The Coordinator owns every retry and profile change. The runner and outer
worker/reviewer do not retry or switch profiles on their own.

1. **Outer model low quota:** switch only the outer model in place with
   `swarm{action:"model"}`, using the active profile's `outerLowQuotaFallback`.
   The inner profile and provider stay the same.
2. **CLI preflight fails:** report the failure. If `cli.fallback` is configured,
   is not already active, and the user did not lock the primary CLI tool/model,
   preflight it with `--role <id> --profile fallback`. If it passes, use
   `CLI_PROFILE: fallback` and the fallback profile's `outerModel`. If no CLI
   fallback is usable, switch to Native only if `fallbackToNativeOnPreflightFail`
   allows it, a `native` configuration exists, and the user did not lock CLI
   execution mode. Otherwise, stop and report.
3. **Transient inner CLI failure:** verify that the cause is transient (such as
   quota, rate limiting, expired authentication, or temporary service
   unavailability) and not an environment blocker. Verify zero new workspace
   changes relative to pre-dispatch state via `git status` / `git diff` (or filesystem state in non-Git
   directories). If any change is present, preserve the workspace and report
   without falling back. If `cli.fallback` is configured, is not already active, and
   the user did not lock the primary CLI tool/model, preflight it first and
   switch to it and its `outerModel` if it passes. If no CLI fallback is usable,
   switch to Native only if `fallbackToNativeOnTransientFailure` allows it, a
   `native` configuration exists, and the user did not lock CLI execution mode.

The primary CLI tool/model lock blocks `cli.fallback`; the CLI execution mode
lock blocks Native fallback. Review fallback must also preserve the configured
provider coverage:
when `requireDistinctProviders: true`, `resolve_review` checks distinct
providers for `cli.rework.provider` and `cli.fallback.provider` as well as the
base providers. Use the effective `provider` in the result summary to verify
actual coverage and honor the review's fallback constraints.

For rework, the Coordinator sets `CLI_PROFILE: rework`, switches the outer
model in place if the effective `outerModel` differs, and preflights `rework`
if configured and `(ROLE_ID, rework)` has not already passed in the session.
With no configured rework profile, the effective profile is
`default`. If the task already switched to `fallback`, keep using it for
rework.

## Preflight and runner scripts

### `scripts/preflight-cli.sh`

Run session-level read-only preflight checks when resolved roles or reviews have
`requiresCliPreflight: true` (inspect active CLI roles via `cliRoles`):

```sh
scripts/preflight-cli.sh --cwd /path/to/repo --role reviewer-codex --profile rework
scripts/preflight-cli.sh --cwd /path/to/repo --review council
scripts/preflight-cli.sh --cwd /path/to/repo --all --profile all
```

`--profile {default,rework,fallback,all}` selects checks for the targeted CLI
roles. `default` (the default) checks the base CLI; `rework` checks the rework
profile or reuses the base if `cli.rework` is absent or `null`. With `fallback`,
explicit `--role <ROLE_ID>` targeting exits `2` with an error if a targeted CLI
role has no `cli.fallback` configured. Batch `--review <REVIEW_ID>` and `--all`
preflight only the targeted CLI roles that configure `cli.fallback`, skipping
unconfigured roles. If none configure it, the script prints a skip notice and
exits `0`. The `all` profile checks the base plus configured variants, skipping
absent or `null` variants. Cache successful checks per `(ROLE_ID, profile)`
for the session.

Exit codes: `0` passed or skipped, `1` preflight or config failure, `2` invalid
arguments or fallback not configured for an explicit `--role` target, `3`
missing or disabled role/review, `127` executable not found.

### `scripts/run-cli.sh`

Executed by the thin Swarm outer driver (`agents/worker.md` or
`agents/reviewer.md`) in `执行模式: CLI`, reading the self-contained prompt from
stdin:

```sh
scripts/run-cli.sh \
  --role '<ROLE_ID>' \
  --cwd '<WORKDIR>' \
  [--profile {default,rework,fallback}] \
  [--add-dir '<DIR>' ...] \
  [--timeout <SEC>]
```

`--profile {default,rework,fallback}` defaults to `default`. `rework` uses
base settings if `cli.rework` is absent or `null`; requesting `fallback`
without configured `cli.fallback` exits `2`. `run-cli.sh` never automatically
retries or falls back.

`run-cli.sh` resolves the binary, injects Git/non-Git and `--add-dir` flags,
enforces process-group timeouts, detects empty output on `readonly` roles,
trims oversized output, and emits a trailing machine-readable block
(read-only enforcement relies on the inner CLI's tool/sandbox constraints, and
Coordinator verifies actual workspace changes with `git status` / `git diff`):

```text
--- AGY_FLEET_CLI_RESULT_JSON ---
{"role":"worker","binary":"codex","profile":"rework","effectiveProfile":"default","provider":"openai","exitCode":0,"timedOut":false,"durationMs":1234,"emptyOutput":false,"workdir":"..."}
```

`profile` records what was requested; `effectiveProfile` records what ran
(`default` in this example, because `cli.rework` is `null`). `provider` is
from the effective profile. These are read-only verification fields.

Exit codes:
- `0`: Success
- `1`: CLI non-zero exit or configuration error
- `2`: Invalid arguments or requested fallback not configured
- `3`: Role missing or disabled
- `5`: `readonly` role produced empty output (`emptyOutput`; must mark `未审完:`)
- `124`: Timed out (process group terminated)
- `127`: Executable not found
- `128+N`: Terminated by an external signal (`SIGTERM`/`SIGINT`); process group is cleaned up and `run-cli.sh` exits immediately without necessarily printing `AGY_FLEET_CLI_RESULT_JSON`

## Copy-paste `roles.json` snippets

Add any of the following snippets to `${AGY_FLEET_USER_CONFIG_DIR:-$HOME/.gemini/config/agy-fleet}/roles.json`
or `<repo>/.agents/agy-fleet/roles.json` (`"schemaVersion": 2`; note that
project-level `roles.*.cli` definitions require `--allow-project-cli` or
`AGY_FLEET_ALLOW_PROJECT_CLI=1`).

> **Note on `cli.provider`:** Always set `cli.provider` to the underlying
> model provider (such as `"anthropic"` for Claude models or `"openai"` for GPT
> models), **not** the CLI tool name (`"pi"`, `"omp"`, etc.), because AGY Fleet
> uses `cli.provider` to count distinct providers in heterogeneous reviews.

### Codex (`codex exec`)

Rework raises Codex's reasoning effort; the CLI fallback uses Pi with an
Anthropic model. Codex-specific arguments, paths, and preflight do not carry
over to Pi.

```json
{
  "schemaVersion": 2,
  "roles": {
    "worker-codex": {
      "description": "Implementation worker via Codex CLI",
      "prompt": "worker.md",
      "readonly": false,
      "workspace": "inherit",
      "concurrentWorkspace": "share",
      "mode": "cli",
      "native": {
        "provider": "google",
        "model": "gemini-4-hydrogen-medium",
        "reworkModel": "gemini-4-neon-high",
        "lowQuotaFallback": "claude-sonnet-5-5-high"
      },
      "cli": {
        "provider": "openai",
        "binary": "codex",
        "fallbackBinaries": ["~/.local/bin/codex"],
        "args": [
          "exec",
          "--ephemeral",
          "--color", "never",
          "-s", "workspace-write",
          "-c", "approval_policy=\"never\"",
          "-c", "model=\"gpt-6.2-sol\"",
          "-c", "model_reasoning_effort=\"high\"",
          "-C", "{workdir}"
        ],
        "nonGitArgs": ["--skip-git-repo-check"],
        "extraDirArgs": ["--add-dir", "{dir}"],
        "promptInput": "stdin",
        "stdinArg": "-",
        "promptPrefixArgs": [],
        "env": {},
        "timeoutSeconds": 600,
        "preflight": {
          "command": ["{binary}", "login", "status"],
          "outputContains": "Logged in",
          "env": {},
          "timeoutSeconds": 10
        },
        "rework": {
          "args": [
            "exec",
            "--ephemeral",
            "--color", "never",
            "-s", "workspace-write",
            "-c", "approval_policy=\"never\"",
            "-c", "model=\"gpt-6.2-sol\"",
            "-c", "model_reasoning_effort=\"xhigh\"",
            "-C", "{workdir}"
          ]
        },
        "fallback": {
          "provider": "anthropic",
          "binary": "pi",
          "args": ["-p", "--no-session", "--model", "anthropic/claude-sonnet-4-5"],
          "promptInput": "arg",
          "promptPrefixArgs": ["--"],
          "preflight": {
            "command": ["{binary}", "--version"],
            "timeoutSeconds": 5
          }
        },
        "outerModel": "gemini-4-hydrogen-low",
        "outerLowQuotaFallback": "claude-sonnet-5-5-high",
        "fallbackToNativeOnPreflightFail": true,
        "fallbackToNativeOnTransientFailure": true
      }
    }
  }
}
```

### Pi (`pi -p`)

The worker uses a different model for rework and a same-binary fallback to
OpenAI. Both profiles replace the whole `args` list and inherit Pi's prompt
handling and preflight.

```json
{
  "schemaVersion": 2,
  "roles": {
    "worker-pi": {
      "description": "Implementation worker via Pi CLI",
      "prompt": "worker.md",
      "readonly": false,
      "workspace": "inherit",
      "concurrentWorkspace": "share",
      "mode": "cli",
      "native": {
        "provider": "google",
        "model": "gemini-4-hydrogen-medium",
        "reworkModel": "gemini-4-neon-high",
        "lowQuotaFallback": "claude-sonnet-5-5-high"
      },
      "cli": {
        "provider": "anthropic",
        "binary": "pi",
        "fallbackBinaries": [],
        "args": ["-p", "--no-session", "--model", "anthropic/claude-sonnet-4-5"],
        "nonGitArgs": [],
        "extraDirArgs": [],
        "promptInput": "arg",
        "stdinArg": null,
        "promptPrefixArgs": ["--"],
        "env": {},
        "timeoutSeconds": 600,
        "preflight": {
          "command": ["{binary}", "--version"],
          "env": {},
          "timeoutSeconds": 5
        },
        "outerModel": "gemini-4-hydrogen-low",
        "outerLowQuotaFallback": "claude-sonnet-5-5-high",
        "fallbackToNativeOnPreflightFail": true,
        "fallbackToNativeOnTransientFailure": true,
        "rework": {
          "args": ["-p", "--no-session", "--model", "anthropic/claude-opus-4-5"]
        },
        "fallback": {
          "provider": "openai",
          "args": ["-p", "--no-session", "--model", "openai/gpt-5.2"]
        }
      }
    },
    "reviewer-pi": {
      "description": "Read-only reviewer via Pi CLI",
      "prompt": "reviewer.md",
      "readonly": true,
      "workspace": "inherit",
      "mode": "cli",
      "cli": {
        "provider": "anthropic",
        "binary": "pi",
        "fallbackBinaries": [],
        "args": [
          "-p",
          "--no-session",
          "--tools", "read,grep,find,ls",
          "--model", "anthropic/claude-opus-4-5"
        ],
        "nonGitArgs": [],
        "extraDirArgs": [],
        "promptInput": "arg",
        "stdinArg": null,
        "promptPrefixArgs": ["--"],
        "env": {},
        "timeoutSeconds": 300,
        "preflight": {
          "command": ["{binary}", "--version"],
          "env": {},
          "timeoutSeconds": 5
        },
        "outerModel": "gemini-4-hydrogen-low",
        "outerLowQuotaFallback": "claude-sonnet-5-5-high",
        "fallbackToNativeOnPreflightFail": false,
        "fallbackToNativeOnTransientFailure": false
      }
    }
  }
}
```

### OMP (`omp -p`)

```json
{
  "schemaVersion": 2,
  "roles": {
    "worker-omp": {
      "description": "Implementation worker via OMP CLI",
      "prompt": "worker.md",
      "readonly": false,
      "workspace": "inherit",
      "concurrentWorkspace": "share",
      "mode": "cli",
      "native": {
        "provider": "google",
        "model": "gemini-4-hydrogen-medium",
        "reworkModel": "gemini-4-neon-high",
        "lowQuotaFallback": "claude-sonnet-5-5-high"
      },
      "cli": {
        "provider": "openai",
        "binary": "omp",
        "fallbackBinaries": ["~/.local/bin/omp"],
        "args": ["-p", "--no-session", "--cwd", "{workdir}", "--model", "openai/gpt-5.2"],
        "nonGitArgs": [],
        "extraDirArgs": ["--add-dir", "{dir}"],
        "promptInput": "arg",
        "stdinArg": null,
        "promptPrefixArgs": [],
        "env": {},
        "timeoutSeconds": 600,
        "preflight": {
          "command": ["{binary}", "--version"],
          "env": {},
          "timeoutSeconds": 5
        },
        "outerModel": "gemini-4-hydrogen-low",
        "outerLowQuotaFallback": "claude-sonnet-5-5-high",
        "fallbackToNativeOnPreflightFail": true,
        "fallbackToNativeOnTransientFailure": true
      }
    }
  }
}
```

### Claude Code (`claude -p`)

```json
{
  "schemaVersion": 2,
  "roles": {
    "worker-claude": {
      "description": "Implementation worker via Claude Code CLI",
      "prompt": "worker.md",
      "readonly": false,
      "workspace": "inherit",
      "concurrentWorkspace": "share",
      "mode": "cli",
      "native": {
        "provider": "google",
        "model": "gemini-4-hydrogen-medium",
        "reworkModel": "gemini-4-neon-high",
        "lowQuotaFallback": "claude-sonnet-5-5-high"
      },
      "cli": {
        "provider": "anthropic",
        "binary": "claude",
        "fallbackBinaries": ["~/.local/bin/claude"],
        "args": ["-p", "--output-format", "text"],
        "nonGitArgs": [],
        "extraDirArgs": ["--add-dir", "{dir}"],
        "promptInput": "stdin",
        "stdinArg": null,
        "promptPrefixArgs": [],
        "env": {},
        "timeoutSeconds": 600,
        "preflight": {
          "command": ["{binary}", "--version"],
          "env": {},
          "timeoutSeconds": 5
        },
        "outerModel": "gemini-4-hydrogen-low",
        "outerLowQuotaFallback": "claude-sonnet-5-5-high",
        "fallbackToNativeOnPreflightFail": true,
        "fallbackToNativeOnTransientFailure": true
      }
    }
  }
}
```

## Migrating from Schema v1 to Schema v2

Schema v1 configurations are no longer supported. Update your user and project
`roles.json` files as follows:

| Schema v1 (removed) | Schema v2 (current) |
|---|---|
| `"schemaVersion": 1` (or omitted) | `"schemaVersion": 2` (required in `config/roles.default.json`; optional in user/project overrides, must be `2` if set) |
| `"mode": "codex"` and `"codex": { "profile", "sandbox", ... }` | `"mode": "cli"` and `"cli": { "provider", "binary", "args", ... }` |
| `templates/codex/*.config.toml` + `setup-codex.sh` | Inline CLI arguments and flags in `roles.*.cli.args` (no template files) |
| `scripts/check-codex.sh` | `scripts/preflight-cli.sh` using `roles.*.cli.preflight` |
| `resolve-roles.sh codex-profiles` | `resolve-roles.sh cli-roles [--format json\|lines]` |
| `requiresCodexPreflight` / `codexProfiles` | `requiresCliPreflight` / `cliRoles` |
| `slots.codexReview` / `reviews.codex` | Resolve directly via `resolve-roles.sh role <id>` or custom `review <id>` |
| Brief marker `执行模式: Codex` + `PROFILE` / `SANDBOX` | Brief marker `执行模式: CLI` + `ROLE_ID` + `PLUGIN_ROOT` |

## Playbooks and engineering skills

The built-in router in [rules/swarm-addon.md](rules/swarm-addon.md) indexes
eight [on-demand playbooks](playbooks/) as optional
references rather than mandatory pre-reads. Read a matching playbook only for
complex, cross-boundary, or high-risk work that needs domain-specific gates;
simple, well-scoped tasks can skip playbooks (as well as unnecessary `scout`,
`plan`, or `reviewer` stages) and go straight to sliced `worker` dispatch under
the standard `swarm-addon` rules.

Twelve engineering skills (all configured with `disable-model-invocation: true`
so they do not auto-trigger in normal conversations; loaded via `rules/swarm-addon.md`
inside `/swarm` or invoked explicitly via `/<skill>`) cover review-fix-review
convergence loops (`polish`), code tracing (`how`), design history (`why`),
system explanation (`teach`), architecture (`architect`), change impact
(`blast-radius`), design critique (`interrogate`), editing (`unslop`), context
recovery (`ketchup`), course correction (`correct`), requirements refinement
(`sharpen`), and multi-provider iterative review (`council`).

## Verification

```sh
agy plugin validate --strict /path/to/agy-fleet
python3 -B -m unittest discover -s tests -v
```

## Directory structure

```text
agy-fleet/
├── .gitignore
├── hooks.json
├── plugin.json
├── README.md
├── agents/
│   ├── scout.md
│   ├── plan.md
│   ├── worker.md
│   └── reviewer.md
├── config/
│   └── roles.default.json
├── playbooks/
│   ├── authoring-a-skill.md
│   ├── bug-fix.md
│   ├── feature.md
│   ├── investigation.md
│   ├── perf-issue.md
│   ├── pr-review.md
│   ├── prototype.md
│   └── refactoring.md
├── rules/
│   └── swarm-addon.md
├── scripts/
│   ├── lib/
│   │   ├── resolve_roles.py
│   │   ├── run_cli.py
│   │   └── swarm_bootstrap_hook.py
│   ├── preflight-cli.sh
│   ├── resolve-roles.sh
│   ├── run-cli.sh
│   └── swarm-bootstrap-hook.sh
├── skills/
│   ├── architect/
│   │   └── SKILL.md
│   ├── blast-radius/
│   │   └── SKILL.md
│   ├── correct/
│   │   └── SKILL.md
│   ├── council/
│   │   └── SKILL.md
│   ├── how/
│   │   └── SKILL.md
│   ├── interrogate/
│   │   └── SKILL.md
│   ├── ketchup/
│   │   └── SKILL.md
│   ├── polish/
│   │   └── SKILL.md
│   ├── sharpen/
│   │   └── SKILL.md
│   ├── teach/
│   │   └── SKILL.md
│   ├── unslop/
│   │   └── SKILL.md
│   └── why/
│       └── SKILL.md
└── tests/
    ├── test_cli_runner.py
    ├── test_resolve_roles.py
    └── test_swarm_hook.py
```

## Optional external enhancements

For explicit Orca requests, AGY Fleet uses `orchestration` for dispatch and
`orca-cli` for worktrees, terminals, or one-way handoffs when the relevant
skill is installed. Otherwise it follows the usual workflow for the request.
It uses `long-answer-html` to format final reports when installed and replies
normally when that skill is unavailable.
