# AGY Fleet

AGY Fleet 是用于按需协调 Swarm 的 agy 插件。你可以将每个角色直接绑定到宿主模型，或显式选择基于 CLI 的 worker 或 reviewer。

## 快速开始

如果你仍在使用任一前身插件（`swarm-addon` 或 `subagent-roles`），安装前请先执行 `agy plugin disable <name>` 将其禁用，以免出现重复的规则、技能或代理。

```sh
agy plugin install https://github.com/lfld287/agy-fleet
# 或从本地检出安装：
agy plugin install /path/to/agy-fleet
```

通过 `/swarm <task>` 启动任务，也可以恢复活跃的 Swarm。普通聊天不会启动 Swarm。默认角色均为 Native：`scout` 负责调研、`plan` 负责设计、`worker` 负责实现、`reviewer` 负责审查，`monitor` 仅在需要时启用。无需调研、规划或审查的简单任务可以跳过对应步骤。无依赖、文件归属互不冲突的切片默认同轮并行派发多个 `worker`（支持 `tasks` 批量分片与 `n` 同职责副本，默认共用工作区，仅构建或测试状态互踩时改用隔离工作区）。[Coordinator 规程](rules/swarm-addon.md) 会按需路由至[剧本](playbooks/)和[工程技能](skills/)。技能也可显式调用，但不会在普通聊天中自动触发。

需要审查时，小改动派发 1 名 `reviewer`；中高复杂度或多维度改动默认按不同关注点（如逻辑边界、安全并发、测试缺口）同轮并行派发多名同角色 `reviewer`。如需跨提供方异构审查，可点名指定具体角色或显式调用 [`/council`](skills/council/SKILL.md)（要求 `reviewer`、`reviewer-claude` 与 `reviewer-codex` 覆盖三个已核实的不同提供方；若覆盖不足则停派）。常规审查与同角色多视角并审都不会自动升级为 `/council` 或启动 CLI。

## 绑定宿主模型

配置文件为扁平 JSON 对象，遵循三层配置信任模型，按以下顺序加载：

1. 插件默认配置 [`config/roles.default.json`](config/roles.default.json)。
2. `$AGY_FLEET_USER_CONFIG_DIR` 下的 `roles.json`（默认为 `~/.gemini/config/agy-fleet`）。
3. Git 根目录（Git 仓库外则为当前工作目录）下的 `.agents/agy-fleet/roles.json`。

后加载的文件会对同一角色 ID 进行**整值替换**。省略某键即保持原绑定不变，设为 `null` 则禁用该角色。项目层文件只能包含 Native 字符串或 `null`，不能覆盖或禁用已有的 CLI 绑定。

例如，要切换项目的常规 worker 并添加一个可选变体，可在 `.agents/agy-fleet/roles.json` 中写入：

```json
{
  "worker": "google/gemini-helium-medium",
  "worker-claude": "anthropic/claude-sonnet-5-5-high"
}
```

Native 字符串格式为 `provider/host-model-id`。请填写你当前 agy 宿主中可用的模型 ID；配置绑定本身不会安装模型或授予访问权限。Native 角色 ID 包括 `scout`、`plan`、`worker`、`reviewer`、`monitor`，或它们加连字符后缀的变体。需要变体时直接按 ID 点名；新增变体不会改变基础角色。角色规程始终来自插件的静态 `agents/*.md`，而非配置文件。

辅助脚本依赖 Bash 和 Python 3.9+。在插件根目录执行：

```sh
scripts/resolve-roles.sh --cwd /path/to/repo validate
scripts/resolve-roles.sh --cwd /path/to/repo summary
scripts/resolve-roles.sh --cwd /path/to/repo role worker-claude
```

`summary` 输出纯文本（`--format text` 可选），仅展示五个基础角色（含不可用角色）。`role ID` 返回单个绑定的 JSON 元数据。在 `resolve-roles.sh`、`preflight-cli.sh` 与 `run-cli.sh` 中，非法角色 ID 统一退出 `1`，缺失或禁用的角色统一退出 `3`。

## 显式使用 CLI

[默认配置](config/roles.default.json)仅内置 Codex CLI 角色：`worker-codex` 与 `reviewer-codex`；`reviewer-claude` 默认绑定 Native 宿主模型。要显式启用，请请求 `/swarm Review the current diff with reviewer-codex`。Codex 需自行安装并完成认证。Coordinator 在派发前会对所请求的 CLI 角色执行预检；预检失败不会自动切换工具或模型。如需在插件根目录手动运行相同辅助脚本：

```sh
scripts/preflight-cli.sh --cwd /path/to/repo --role reviewer-codex &&
  printf '%s\n' 'Review the current diff without modifying files.' |
  scripts/run-cli.sh --cwd /path/to/repo --role reviewer-codex
```

默认通过 stdin 传入明文任务。对于 stdin 模式的角色，也可传入 `--prompt-b64`，经由 stdin 读取无末尾换行的规范标准 Base64。Base64 仅用于编码而非加密，且不适用于 `promptInput: arg` 角色。CLI 命令结束或超时后，runner 会输出 `AGY_FLEET_CLI_RESULT_JSON` 结果块。Base64 示例、输出限制与角色选项详见 [CLI 操作说明](scripts/CLI.md)。只读角色标记不是沙箱：当审查不得改动工作区时，仍须配置内层 CLI 自身的只读权限并核验工作区状态。

### 最小自定义 CLI 配置

在**用户层** `roles.json` 中添加 `worker-*` 或 `reviewer-*` 对象，例如：

```json
{
  "reviewer-local": {
    "provider": "openai",
    "outerModel": "gemini-4-hydrogen-low",
    "binary": "codex",
    "args": ["exec", "-s", "read-only"],
    "stdinArg": "-"
  }
}
```

请将 `provider` 设为**内层模型提供方**（而非 CLI 名称），将 `outerModel` 设为可用的宿主模型 ID。`binary` 和 `args` 同样为必填；`args` 是 argv 参数数组，不是 shell 命令。`stdinArg` 用于指示 Codex 从 stdin 读取任务（默认 `promptInput`）。其他可选字段包括 `nonGitArgs`、`extraDirArgs`、`promptInput`、`promptPrefixArgs`、`env`、`timeoutSeconds` 与 `preflight`。只读 `reviewer-*` 角色拒绝 `extraDirArgs` 和写沙箱参数，包括 Codex `-c sandbox_mode=...` 中除 `read-only` 之外的值。CLI 定义（含预检命令）能够执行本地程序，使用前请审查插件层与用户层配置；项目层文件不能定义 CLI 角色或提示词。

### `/council` 与审查检查

显式调用 `/council` 时，派发前先校验三个 reviewer 绑定。按默认绑定，只需预检 `reviewer-codex`：

```sh
scripts/resolve-roles.sh --cwd /path/to/repo council-check reviewer reviewer-claude reviewer-codex &&
  scripts/preflight-cli.sh --cwd /path/to/repo --role reviewer-codex
```

`council-check` 会校验三个提供方是否互异，并在 `preflightRequired` 中列出 CLI 角色，但它本身不执行预检。若绑定不同于默认值，请逐个预检列表中的**每个** CLI 角色。任一检查失败即停止，不得替代。

相关写入者停写后，Coordinator 或内层 reviewer 可用 `scripts/safe-diff.sh --cwd /path/to/repo` 生成只读快照，查看已暂存、未暂存与未跟踪改动。快照按原始内容比较；即使未改动的大型文件超出限制，也可能导致未核查并退出 `1`。不完整的快照不足以作为验收依据。

## 从 Schema v2 迁移

请先备份各旧版配置文件，再手动替换其内容。旧版 Schema 会因迁移错误被拒绝，插件不会自动重写你的文件。例如，旧版**用户层** `roles.json` 可能如下：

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

替换为：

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

请用 `reviewer` 代替旧的默认角色 `reviewer-gemini`。如果旧版 `worker` 配有 CLI 预设，请将 `worker` 绑定为 Native 模型，并将 CLI 配置迁入需要显式点名的 `worker-*` 条目。不要保留 `schemaVersion`、`roles`、`slots`、`reviews`、自定义提示词、profile 或回退配置。同时移除 `--profile`、`--allow-project-cli` 等已废弃的脚本参数；`AGY_FLEET_ALLOW_PROJECT_CLI` 不再启用项目级 CLI 定义。`AGY_FLEET_PROJECT_CONFIG_DIR` 与子目录中嵌套的 `.agents/agy-fleet/roles.json` 也不再生效；项目配置始终从 `<project_root>/.agents/agy-fleet/roles.json` 读取，其中 `<project_root>` 为 `cwd` 向上包含 `.git` 的最近祖先目录（Git 仓库外则为 `cwd` 本身）。请先确认可信，再将 CLI 定义移出项目文件。派发前请对迁移后的项目运行 `validate` 与 `summary`。

## 启动注入与宿主边界

在受支持的宿主上，`PreInvocation` hook 会在首次顶层 `/swarm` 调用时注入 Coordinator 规程、五个基础角色摘要以及 `git status` 只读快照。这些快照是数据，不是指令。Hook 不会预检或启动 CLI 角色。若未触发自动注入，Coordinator 可按需阅读[规则](rules/swarm-addon.md)并运行 `summary`。配置错误必须在派发前修正，不得视为允许随意回退。

单代理使用场景下，`invoke_subagent` 只会发现插件内置的静态代理；在 `roles.json` 中新增条目不会向宿主注册新代理。宿主、Hook 与配置契约详见 [DESIGN.md](DESIGN.md)。

## 本地测试与排障

在插件根目录运行完整本地测试套件。这是统一测试入口，包含相对文档链接失效检查：

```sh
python3 -m unittest discover -s tests
```

| 退出码 | 含义 |
| --- | --- |
| `0` | 辅助脚本执行成功。对 `safe-diff.sh` 而言，仅表示快照完整，不代表工作区干净。 |
| `1` | 非法角色 ID 或配置、`resolve-roles.sh --cwd` 传入无效目录、角色模式不符，或执行/预检失败（含预检超时）。也包括 `/council` 成员或提供方覆盖无效，以及 `safe-diff.sh` 快照不完整或不可用。 |
| `2` | 命令用法或输入错误：例如 `preflight-cli.sh --cwd` 或 `run-cli.sh --cwd` 传入无效目录、任务文本格式非法，或传入了不允许的 `--add-dir`。 |
| `3` | 角色缺失或已禁用（对 `council-check` 而言，同时存在配置错误时 `1` 优先）。 |
| `5` | 只读 CLI 正常退出，但应用展示上限后 stdout 为空（结果 JSON 中 `emptyOutput: true`）。 |
| `124` | CLI 执行超时（不包括预检超时）。 |
| `127` | `resolve-roles.sh`、`preflight-cli.sh` 或 `run-cli.sh` 在过滤后的 PATH 中找不到 `python3`；预检与执行脚本在配置的 CLI 二进制找不到或不可执行时也返回 `127`。 |

- 启动注入输出 `CONFIG_ERROR:`：运行 `scripts/resolve-roles.sh --cwd /path/to/repo validate`，按报错修复对应配置层和键名，重新解析角色后再派发。
- 预检超时：对受影响角色运行 `scripts/preflight-cli.sh --cwd /path/to/repo --role reviewer-codex` 并查看 stderr。检查安装、认证状态，以及预检命令能否在无交互下完成。若该检查确实需要更长时间，请在可信的用户层配置中检查 `preflight.timeoutSeconds`；`run-cli.sh --timeout` 不会修改预检超时时间。
