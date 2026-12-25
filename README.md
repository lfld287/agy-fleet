# AGY Fleet

AGY Fleet is an agy plugin for on-demand Swarm coordination. Bind each role
straight to a host model, or explicitly select a CLI-backed worker or reviewer.

## Get started

If you still use either predecessor (`swarm-addon` or `subagent-roles`), disable
it with `agy plugin disable <name>` before installing to avoid duplicate rules,
skills, or agents.

```sh
agy plugin install https://github.com/lfld287/agy-fleet
# Or install a local checkout:
agy plugin install /path/to/agy-fleet
```

Start a task with `/swarm <task>`; an active Swarm can also be resumed. Ordinary
chat does not start a Swarm. The default roles are Native: `scout` investigates,
`plan` designs, `worker` implements, `reviewer` reviews, and `monitor` is used
only when needed. Simple tasks can skip investigation, planning, and review when
those steps are not warranted. The [Coordinator rules](rules/swarm-addon.md)
route to [playbooks](playbooks/) and [engineering skills](skills/) as needed.
Skills can also be invoked explicitly; they do not auto-trigger in ordinary chat.

When review is warranted, the default is one `reviewer`. Ask for specific
reviewers if you need separate perspectives. Explicit [`/council`](skills/council/SKILL.md)
requires `reviewer`, `reviewer-claude`, and `reviewer-codex` to cover three
verified providers; it stops if that coverage is unavailable. Ordinary review
does not invoke the council or start a CLI automatically.

## Bind a host model

The files are flat JSON objects, loaded in this order:

1. Plugin [`config/roles.default.json`](config/roles.default.json).
2. `roles.json` under `$AGY_FLEET_USER_CONFIG_DIR` (defaults to `~/.gemini/config/agy-fleet`).
3. `.agents/agy-fleet/roles.json` at the Git root (or the working directory outside Git).

A later file replaces the **whole value** for a role ID. Omit a key to leave its
binding unchanged; use `null` to disable it. Project files may only contain
Native strings or `null`, and may not override or disable an existing CLI binding.

For example, to switch the project's regular worker and add a selectable variant,
put this in `.agents/agy-fleet/roles.json`:

```json
{
  "worker": "google/gemini-helium-medium",
  "worker-claude": "anthropic/claude-sonnet-5-5-high"
}
```

A Native string is `provider/host-model-id`. Use an ID available in your agy host;
the binding does not install a model or grant access to it. Native IDs are
`scout`, `plan`, `worker`, `reviewer`, `monitor`, or a hyphen-suffixed variant of
one of them. Ask for a variant by ID; adding it does not change the base role.
Role prompts come from the plugin's static `agents/*.md`, not configuration files.

The helper scripts require Bash and Python 3.9+. From the plugin root:

```sh
scripts/resolve-roles.sh --cwd /path/to/repo validate
scripts/resolve-roles.sh --cwd /path/to/repo summary
scripts/resolve-roles.sh --cwd /path/to/repo role worker-claude
```

`summary` is text (`--format text` is optional) and shows only the five base
roles, including unavailable ones. `role ID` returns JSON for one binding.
Invalid role IDs exit `1`, and missing or disabled roles exit `3` across
`resolve-roles.sh`, `preflight-cli.sh`, and `run-cli.sh`.

## Use a CLI explicitly

`worker-codex` and `reviewer-codex` are built-in opt-in roles. For example, ask
`/swarm Review the current diff with reviewer-codex`. Install and authenticate
that CLI separately. The Coordinator preflights the requested CLI role before
dispatch; a failure does not switch tools or models. To run the same helpers
manually from the plugin root:

```sh
scripts/preflight-cli.sh --cwd /path/to/repo --role reviewer-codex
printf '%s\n' 'Review the current diff without modifying files.' |
  scripts/run-cli.sh --cwd /path/to/repo --role reviewer-codex
```

The runner reads the task from stdin and supports `--timeout` and `--add-dir`
for applicable roles (readonly `reviewer-*` roles reject `--add-dir`). It emits
an `AGY_FLEET_CLI_RESULT_JSON` result block when the CLI command finishes or
times out. See the [CLI guide](scripts/CLI.md) for dispatch and checks.
A read-only role is not a sandbox: configure the CLI's own permissions and verify
the worktree when a review must not change it.

To define a custom CLI role, put an object directly under a `worker-*` or
`reviewer-*` key in your **user** `roles.json` (example below). Set `provider`
to the **inner model provider**, not the CLI name, and set `outerModel` to the
host model ID that drives the CLI. The other required fields are `binary` and
`args`. Optional fields are `nonGitArgs`, `extraDirArgs`, `promptInput`,
`stdinArg`, `promptPrefixArgs`, `env`, `timeoutSeconds`, and `preflight`.
`args` is an argv array, not a shell command. Readonly `reviewer-*` CLI roles
may not configure `extraDirArgs` or write-permission / write-sandbox flags. CLI definitions can execute local
programs, including preflight commands. Trust the plugin and user definitions
before using them; never copy unknown binaries, arguments, or environment values
into your user file. There is no opt-in for project CLI or project prompts.

## Migrate from Schema v2

Back up each old file and replace its contents manually. Old schemas are
rejected with a migration error; the plugin does not rewrite your files.
For example, an old **user** `roles.json` could look like this:

```json
{
  "schemaVersion": 2,
  "roles": {
    "reviewer-gemini": {
      "prompt": "reviewer.md", "readonly": true, "mode": "native",
      "native": {"provider": "google", "model": "gemini-4-neon-xhigh"}
    },
    "reviewer-local": {
      "prompt": "reviewer.md", "readonly": true, "mode": "cli",
      "cli": {
        "provider": "openai", "binary": "codex", "args": ["exec", "-s", "read-only"],
        "outerModel": "gemini-4-hydrogen-low", "stdinArg": "-"
      }
    }
  },
  "slots": {"review": "reviewer-gemini"}
}
```

Replace it with:

```json
{
  "reviewer": "google/gemini-4-neon-xhigh",
  "reviewer-local": {
    "provider": "openai",
    "binary": "codex",
    "args": ["exec", "-s", "read-only"],
    "outerModel": "gemini-4-hydrogen-low",
    "promptInput": "stdin",
    "stdinArg": "-"
  }
}
```

Use `reviewer` in place of the old default `reviewer-gemini`. If an old `worker`
had a CLI preset, bind `worker` to its Native model and put the CLI settings in
an explicitly selected `worker-*` entry. Do not carry over `schemaVersion`,
`roles`, `slots`, `reviews`, custom prompts, profiles, or fallback settings.
Remove obsolete script flags such as `--profile` and `--allow-project-cli`;
`AGY_FLEET_ALLOW_PROJECT_CLI` no longer enables project CLI definitions.
`AGY_FLEET_PROJECT_CONFIG_DIR` and nested `.agents/agy-fleet/roles.json` files
in subdirectories no longer take effect; project config is always read from
`<project_root>/.agents/agy-fleet/roles.json`, where `<project_root>` is the
nearest ancestor of `cwd` containing `.git` (or `cwd` itself outside Git). Move
any CLI definitions out of project files after checking that you trust them.
Run `validate` and `summary` against the migrated project before dispatch.

## Bootstrap and host boundaries

On a supported host, the `PreInvocation` hook can inject the Coordinator rules,
a five-role summary, and a `git status` snapshot for the initial top-level
`/swarm` invocation. The snapshots are data, not instructions. The hook does
not preflight or launch CLI roles. Without the bootstrap, the Coordinator reads
[the rules](rules/swarm-addon.md) and runs `summary` as needed. A configuration
error must be fixed before dispatch, not treated as permission to pick a fallback.

In single-agent use, `invoke_subagent` discovers the plugin's static agents;
adding an entry to `roles.json` does not register a new agent with the host.
