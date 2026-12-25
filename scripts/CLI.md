# Swarm CLI 角色：按需操作

仅在用户显式选择 CLI 角色（含显式 `/council` 的 CLI 成员）时使用。默认 Native 不读本页，CLI 不自动派发。`worker-codex`、`reviewer-codex` 是内置 CLI 角色；自定义 CLI 角色仅用 `worker-*` 或 `reviewer-*`。只信插件默认配置和用户配置的 CLI 执行字段，项目配置不能定义或覆盖 CLI。

## Coordinator：解析、预检、派发

```sh
"$PLUGIN_ROOT/scripts/resolve-roles.sh" --cwd "$WORKDIR" role "$ROLE_ID"
"$PLUGIN_ROOT/scripts/preflight-cli.sh" --cwd "$WORKDIR" --role "$ROLE_ID"
```

- 逐个确认解析结果的 `mode: cli`、`provider`、`readonly`、外层 `model` 与静态 `promptPath`（及适用技能路径）；预检通过再按外层 `model` 派发。不把内层 `provider` 当宿主模型；异构覆盖按实际内层提供方核验。只读角色标记不是沙箱，审查须使用内层工具的只读权限，无法满足则停派。
- brief 带 `执行模式: CLI`、`ROLE_ID`、绝对 `PLUGIN_ROOT` / `WORKDIR`、角色文件和本页的绝对路径、自包含任务与授权范围。需要时明确授权 `--timeout`、`--add-dir`。隔离写的 `--cwd` 以成员实际工作区为准。
- 角色缺失、配置或预检失败、模型不可用（非法角色 ID 退 `1`，缺失或禁用退 `3`）：停派该任务，报角色、原错、退出码与影响，请用户决定。禁止自行替换角色、提供方、模型或切到 Native。`/council` 三家没有同时核实就不启动。

## CLI 外层代理：只启动 runner、回报证据

- 核对 brief 的模式、角色、插件和工作区；缺失或冲突就停问。`share` / `branch` 下用 `pwd` 确认实际 `WORKDIR`，否则用 brief 的授权目录。除读取受信插件说明和确认工作目录外，外层不读仓库、不运行 Git、Docker、CLI `--help` 或验证，不写文件、不自行审查。不得直接运行内层二进制、用 Native 补做或自行重试。
- 仅通过 runner 的 stdin 传入自包含任务（目标、基线、允许/禁止路径、Git 限制与验收）。worker 的内层只在授权路径实现，并按验证门禁跑指定命令；reviewer 的内层严格只读，给实际 diff、失败路径与证据，不写文件或运行有状态测试/构建，不作无证据的阻塞判断。内层和外层均禁 Git 写入、二次派发；只读 Git 用 `GIT_OPTIONAL_LOCKS=0`，diff 加 `--no-ext-diff --no-textconv`。
- 将任务文本正确引用为 shell 字面值填入 `TASK_PROMPT`，不用临时 prompt 文件。命令可选 `--timeout SEC`；仅在明确授权、角色非只读（`reviewer-*` 拒绝 `--add-dir` 与写沙箱参数）且配置支持 `extraDirArgs` 时加入 `--add-dir DIR`（可重复），不得扩大授权。

```sh
printf '%s\n' "$TASK_PROMPT" |
  "$PLUGIN_ROOT/scripts/run-cli.sh" --cwd "$WORKDIR" --role "$ROLE_ID"
```

- 使用 `WaitMsBeforeAsync: 500`；如转后台，结束本轮等完成通知，不轮询 `manage_task` 或用 `swarm_wait` 等进程。确认进程退出后转达真实退出码、关键结果/错误及 `--- AGY_FLEET_CLI_RESULT_JSON ---` 后的 JSON（如有），包括 `provider`、`exitCode`、`timedOut`、`emptyOutput`。worker 并报改动、验证命令、结果与未验项；reviewer 失败、超时、空输出、范围未覆或违反只读均标 `未审完:`。
- 保留残留现场；外层不自行跑 `git status` / `git diff` 或清理。Coordinator 确认停写后只读核查改动、残留与审查证据；环境或许可阻塞只汇报，不绕过。Swarm 用 `@coordinator [done]` 交接并停写，未通过不得算通过。
