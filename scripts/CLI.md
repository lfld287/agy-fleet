# Swarm CLI 角色：按需操作

仅在用户显式选择 CLI 角色（含显式 `/council` 的 CLI 成员）时使用。默认 Native 不读本页，CLI 不自动派发。`worker-codex`、`reviewer-codex` 是内置 CLI 角色；自定义 CLI 角色仅用 `worker-*` 或 `reviewer-*`。只信插件默认配置和用户配置的 CLI 执行字段，项目配置不能定义或覆盖 CLI。

## Coordinator：解析、预检、派发

```sh
"$PLUGIN_ROOT/scripts/resolve-roles.sh" --cwd "$WORKDIR" role "$ROLE_ID"
"$PLUGIN_ROOT/scripts/preflight-cli.sh" --cwd "$WORKDIR" --role "$ROLE_ID"
```

- 逐个确认解析结果的 `mode: cli`、`provider`、`readonly`、外层 `model` 与静态 `promptPath`（及适用技能路径）；预检通过再按外层 `model` 派发。不把内层 `provider` 当宿主模型；异构覆盖按实际内层提供方核验。只读角色标记不是沙箱，审查须使用内层工具的只读权限，无法满足则停派。
- brief 带 `执行模式: CLI`、`ROLE_ID`、绝对 `PLUGIN_ROOT` / `WORKDIR`、角色文件和本页的绝对路径、自包含任务与授权范围。需要时明确授权 `--timeout`、`--add-dir`。隔离写的 `--cwd` 以成员实际工作区为准。
- 角色缺失、配置或预检失败、模型不可用（非法角色 ID 退 `1`，缺失或禁用退 `3`）：停派该任务，报角色、原错、退出码与影响，请用户决定。禁止自行替换角色、提供方、模型或切到 Native。

显式 `/council` 派发前聚合检查三个 `reviewer` / `reviewer-*` 角色，再单独预检所有 CLI 成员。以下是默认绑定（只有 `reviewer-codex` 是 CLI）的命令：

```sh
"$PLUGIN_ROOT/scripts/resolve-roles.sh" --cwd "$WORKDIR" council-check \
  reviewer reviewer-claude reviewer-codex &&
  "$PLUGIN_ROOT/scripts/preflight-cli.sh" --cwd "$WORKDIR" --role reviewer-codex
```

成功时 stdout 为 JSON：`ok: true`、按入参顺序排列的 `roles`（原角色元数据）及 CLI 角色 ID 列表 `preflightRequired`。实际 `provider` 不区分大小写且必须互异；命令不执行 CLI 或预检。自定义绑定时按 `preflightRequired` 逐个执行 `preflight-cli.sh`。失败时 stdout 为空、stderr 汇总原因：用法错误退 `2`，缺失或禁用退 `3`，角色类型、重复提供方或配置错误退 `1`（与缺失并存时 `1` 优先）。三家未全部核实、CLI 未全部预检通过，就不启动。

## CLI 外层代理：只启动 runner、回报证据

- 核对 brief 的模式、角色、插件和工作区；缺失或冲突就停问。`share` / `branch` 下用 `pwd` 确认实际 `WORKDIR`，否则用 brief 的授权目录。除读取受信插件说明和确认工作目录外，外层不读仓库、不运行 Git、Docker、CLI `--help` 或验证，不写文件、不自行审查。不得直接运行内层二进制、用 Native 补做或自行重试。
- 仅通过 runner 的 stdin 传入自包含任务（目标、基线、允许/禁止路径、Git 限制与验收）。worker 的内层只在授权路径实现，并按验证门禁跑指定命令；reviewer 的内层严格只读，给实际 diff、失败路径与证据，不写文件或运行有状态测试/构建，不作无证据的阻塞判断。内层和外层均禁 Git 写入、二次派发；内层如获准另跑只读 Git，设 `GIT_OPTIONAL_LOCKS=0`，diff 加 `--no-ext-diff --no-textconv`。
- 将任务文本正确引用为 shell 字面值填入 `TASK_PROMPT`，不用临时 prompt 文件。默认明文 stdin。命令可选 `--timeout SEC`；仅在明确授权、角色非只读且配置支持 `extraDirArgs` 时加入 `--add-dir DIR`（可重复），不得扩大授权。`reviewer-*` 拒绝 `--add-dir` 与写沙箱参数，Codex `-c sandbox_mode=...` 仅接受 `read-only`。

```sh
printf '%s\n' "$TASK_PROMPT" |
  "$PLUGIN_ROOT/scripts/run-cli.sh" --cwd "$WORKDIR" --role "$ROLE_ID"
```

如需传已编码的任务，可用 `--prompt-b64`（不取参数值）从 stdin 读入。示例中的字面量解码为 `Review this diff.`；外层使用已编码的值，不在工作区运行编码程序。没有已编码的值时，用上面的明文方式。

```sh
printf '%s' 'UmV2aWV3IHRoaXMgZGlmZi4=' |
  "$PLUGIN_ROOT/scripts/run-cli.sh" --cwd "$WORKDIR" --role "$ROLE_ID" --prompt-b64
```

stdin 必须全为规范的标准 Base64（无空白，需要时保留 `=` 填充），解码结果必须是严格 UTF-8 且不全为空白。Base64 只是编码，不是加密。仅 `promptInput: stdin` 角色可用此开关，解码的任务不进内层 argv；`promptInput: arg` 角色仍按旧行为从 runner 的明文 stdin 读取，再把任务放入内层 argv。

- `--max-output-bytes` 限制内层 stdout 的展示，不截断结果 JSON。`emptyOutput` 按限制后的 stdout 判定；例如设为 `0` 会使 `emptyOutput: true`，若只读内层成功退出，runner 退 `5`。内层 stderr 和预检诊断各自上限为 65536 字节；预检 `outputContains` 仍匹配完整的合并流。
- 使用 `WaitMsBeforeAsync: 500`；如转后台，结束本轮等完成通知，不轮询 `manage_task` 或用 `swarm_wait` 等进程。确认进程退出后转达真实退出码、关键结果/错误及 `--- AGY_FLEET_CLI_RESULT_JSON ---` 后的 JSON（如有），包括 `provider`、`exitCode`、`timedOut`、`emptyOutput`。worker 并报改动、验证命令、结果与未验项；reviewer 失败、超时、空输出、范围未覆或违反只读均标 `未审完:`。
- 保留残留现场；外层不自行跑 `git status` / `git diff`、快照脚本或清理。环境或许可阻塞只汇报，不绕过。Swarm 用 `@coordinator [done]` 交接并停写，未通过不得算通过。

## Coordinator / 内层 reviewer：只读核查改动

确认相关写入者停写后，Coordinator 或内层 reviewer 可用快照核查已暂存、未暂存和未跟踪改动（不检查子模块内部）：

```sh
"$PLUGIN_ROOT/scripts/safe-diff.sh" --cwd "$WORKDIR"
```

快照按原始内容比较，不运行 Git hooks、外部 diff 或过滤器；总时限 5 秒，最多 32 个文件，单文件上限 256 KiB，总预览上限 128 KiB。退出 `0` 表示快照完整，不代表没有改动（干净时仅输出 `No changes.`）；退出 `1` 表示不完整或不可用（有 `[incomplete: …]`），退出 `2` 表示参数错误。即使大文件未改动，也可能因无法安全核查而退 `1`；失败、截断或未核查都不得算完整验收，须报告范围和原因。
