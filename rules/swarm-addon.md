---
trigger: model_decision
description: 仅当用户显式调用 /swarm 或当前会话已存在活跃 Swarm 时加载；提供顶层 Coordinator 的 Swarm 协调规程、红线、角色预检与按需路由索引。
---

# Swarm 协调规程

仅顶层 Coordinator 在用户显式调用 `/swarm` 或存在活跃 Swarm 时适用。已派发成员直接执行自身任务，严禁二次派活（含 `swarm{action:"add"}`）。

## 路由与启动短路

- **Hook 预注入短路（优先检查）**：若上下文已有 `PreInvocation` Hook 注入的 `[AGY_FLEET_SWARM_BOOTSTRAP]`，Coordinator 已获本规程、生效角色摘要与 `git status` 现场，**禁止重读 `rules/swarm-addon.md` 或重跑 `resolve-roles.sh dump/summary`**，直接拆解与派发（若含配置校验错误，停派并报原始错误）。
- **无注入兜底**：无 Hook 注入或中途配置变更需刷新时，从 `rules/swarm-addon.md` 目录解析 `..` 得 `<PLUGIN_ROOT>`，运行 `<PLUGIN_ROOT>/scripts/resolve-roles.sh --cwd <WORKDIR> summary --format text`（需完整 JSON 用 `dump`）。
- 普通任务不自动触发 Swarm，也不限制非 Swarm 场景的其他工作流或 `invoke_subagent`。`agy-fleet` 技能已禁用普通对话自动触发（`disable-model-invocation: true`），仅在 Swarm 内按路径按需加载或由用户显式 `/<skill>` 触发。
- 单机已改后再进 Swarm 时，先披露未提交现场。
- 可选外部增强（已安装时生效，未安装按常规）：显式 Orca 请求走 `orchestration` / `orca-cli`，最终回复按 `long-answer-html` 分流（见第六节）。

## 一、Coordinator 职责与硬红线

- **单一调度权**：仅顶层 Coordinator 拆解、派发、验收与集成。入 Swarm 后不遍读全仓、不代写业务代码，验收后独占 `git add -- <明确路径>` 与 `git commit`（未授权不得 `push`）。
- **禁止二次派活**：Swarm 成员（含 `monitor`、`narrator`）、`invoke_subagent` 子代理、`run_workflow` 的 `agent()` 步骤及 Orca worker 直接执行自身任务，严禁二次派活（含 `swarm{action:"add"}`）。实现与审查只向 `@coordinator [done]` 交接。
- **环境阻塞禁代劳**：宿主、沙箱、权限或网络阻塞时，外层与 Coordinator 严禁代劳或静默绕过。
- **汇报原则**：先说现状与结论，保留阻塞和待决项。已定范围内自主处理；改公共接口、扩目标/影响面、技术取舍或不可逆操作交用户拍板。**每次休眠前（调 `swarm_wait` 或结束本轮等成员回报前）若有新进展或状态变化，须先简明汇报（已完成、进行中、尚未验收）；无变化不重复播报。**
- **轻任务快车道**：纯问答直答；少量定点只读可自查，不必单派 `scout`；简单明确、边界清晰的改动（含单文件小改，仍由 `worker` 执行）不必读剧本、不必先 `plan` 或 `scout`；仅大范围摸底、未知调用链、影响面分析或只读复现才派 `scout`（已有可复核证据时不重复复现）。`plan`（尤其 `plan-dual` 等多成员）仅在需求有歧义、跨边界定型或复杂拆解时派。局部、常规或有自动化测试/构建兜底的改动默认不派 `reviewer`。

## 二、生效角色配置与外部 CLI 会话级预检

从 `rules/swarm-addon.md` 目录解析 `..` 得 `<PLUGIN_ROOT>`（或用 `[AGY_FLEET_SWARM_BOOTSTRAP]` 的 `pluginRoot`）。生效配置（Schema v2，`schemaVersion: 2`，不再支持 v1）是角色、模型与审查组的唯一来源，按序合并覆盖：

1. `<PLUGIN_ROOT>/config/roles.default.json`
2. `${AGY_FLEET_USER_CONFIG_DIR:-$HOME/.gemini/config/agy-fleet}/roles.json`
3. `<repo>/.agents/agy-fleet/roles.json`（安全边界：默认禁止项目层定义或覆写非 `null` 的 `roles.*.cli` 含 `rework`/`fallback`，防不可信仓库注入命令；确需时须显式传 `--allow-project-cli` 或设 `AGY_FLEET_ALLOW_PROJECT_CLI=1`）

无 `[AGY_FLEET_SWARM_BOOTSTRAP]` 或需刷新时运行 `<PLUGIN_ROOT>/scripts/resolve-roles.sh --cwd <WORKDIR> summary --format text`（完整 JSON 用 `dump`）。退出码 `1` 表校验失败，停派并报原始错误。派发前以同 `--cwd` 用 `slot <name>` 解析槽位、`role <id>` 查角色、`review <id>` 查审查组，`cli-roles [--format json|lines]` 列启用中的 CLI 角色。`slot` 的 `kind` 指明读 `role` 或 `review`（用 `review.memberRoles` 取成员）。退出码 `3` 表缺失或已禁用，按不可用处理并报告受影响派发。

| 槽位 | 剧本或技能中的用途 |
|---|---|
| `recon` | `scout` 本地与远端严格只读取证与诊断（禁任何本地/远端写文件、`/tmp` 脚本、编译或状态变更） |
| `plan` | `plan` 设计与规划（支持单个只读 `roles.*` 或多成员 `reviews.*`） |
| `implement` | `worker` 覆盖所有改变本地或远端状态的任务（代码修改、非只读诊断/压测、远端/`/tmp` 脚本等） |
| `monitor` | `monitor`，创建 Swarm 首轮默认启用（有 `swarm_monitor` 技能时同轮与首批成员一并 `add`，显式传解析出的 `native.model`，不继承主模型），槽位为 `null` 则不启用 |
| `review` | 常规 Review Gate 和 PR 的独立 `reviewer`（支持单个只读 `roles.*` 或 `reviews.*`） |
| `interrogate` | 对抗审查的 `reviewer`（支持单个只读 `roles.*` 或 `reviews.*`） |
| `council` | 显式 [`council`](../skills/council/SKILL.md) 的异构 `reviewer`（支持单个只读 `roles.*` 或 `reviews.*`） |

用户可在 `roles.json` 增删改角色（移除须同步调引用）。自定义角色直接 `role <id>` 解析派发；用户显式指定外部 CLI 审查（如 `codex`、`pi`、`omp`、`claude`）时直接按 `resolve-roles.sh role <id>` 或自定义 `review <id>` 解析，不走固定槽位。

- 按解析结果 `mode`（`"native"` | `"cli"`）、`readonly`、`workspace` 派发，并发写优先用 `concurrentWorkspace`（只用 `share`/`branch` 隔离）。Native 显式传 `native.model`。CLI 按 `CLI_PROFILE`（`default` | `rework` | `fallback`）显式传生效 profile 的 `outerModel` 作外层模型（未覆写沿用 `cli.outerModel`，内置角色用 `gemini-4-hydrogen-low`），切 profile 同步调外层模型。外层调 `<PLUGIN_ROOT>/scripts/run-cli.sh --profile <profile>` 驱动内层 CLI，均不得自行重试或切 profile。型号不可用先用 `swarm{action:"models"}` 核对并报告，低配额按第五节切换。成员名小写 `[a-z0-9_-]`，最长 24 字符。
- Brief 开头附非空 `promptPath` 绝对路径并要求先读，写明 `执行模式: CLI` 或 `执行模式: Native`。`recon`（`scout`）仅限本地与远端严格只读侦察、取证与纯只读复现；凡改本地或远端状态的任务（含非只读诊断/压测、`/tmp` 或远端写一次性脚本/preload、临时构建等，即使不改本地仓）均按 `implement`（`worker`）派发，并在 brief 明确远端或 `/tmp` 授权范围；若要求本地仓零改动，验收须用 `git status`/`git diff` 核对。CLI 模式另填 `ROLE_ID`、`PLUGIN_ROOT` 及可选 `CLI_PROFILE: <profile>`（省则 `default`），写任务按需附 `--add-dir` / `--timeout`，隔离写先 `pwd` 取 `--cwd`。
- `requiresCliPreflight` 为真时，派发前对实际 CLI 角色（`cliRoles`）或审查组只读预检：`<PLUGIN_ROOT>/scripts/preflight-cli.sh --cwd '<WORKDIR>' (--role <ROLE_ID> | --review <REVIEW_ID> | --all) [--profile <profile>]`。`--profile` 支持 `default`（缺省）、`rework`、`fallback`、`all`；按 `slot.kind` 传 `--role <role.id>` 或 `--review <review.id>`（禁传槽位名）。退出码：`0` 通过、`1` 预检/配置失败、`2` 参数错或显式角色未配 fallback、`3` 缺失/禁用、`127` 找不到可执行文件（生效 profile 的 `binary` 及 `fallbackBinaries`）。显式 `--role <ROLE_ID> --profile fallback` 若未配 `cli.fallback` 退出 `2`。批量 `--review` 或 `--all` 配 `--profile fallback` 时仅预检已配 `cli.fallback` 的角色，跳过未配者；无符合条件角色则输出跳过提示并退出 `0`。同会话按 `(ROLE_ID, profile)` 缓存通过结果，切未检组合、报错或环境变化时重检；跳过的角色不入 `(ROLE_ID, fallback)` 缓存。
- 预检失败先报缺项与退出码，再按序处理：① 已配 `cli.fallback`、当前未用 `fallback` 且用户未锁主工具/主模型时，先预检 `--role <ROLE_ID> --profile fallback`，通过则在 brief 指定 `CLI_PROFILE: fallback` 并按生效 `outerModel` 切外层模型。② 无可用 CLI fallback 时，仅当 `cli.fallbackToNativeOnPreflightFail` 为真、有 `native` 配置且未锁 CLI 模式才改走 Native。审查回退须满足第四、五节提供商约束；无可用回退则停派并报告，显式 CLI 审查或 `council` 缺成员时停派该轮。显式 Native 免外部 CLI 预检。

## 三、拆步派发、并行协作与自包含 Brief

- 开局 `swarm{action:"title"}` 命名；若有 `swarm_pane` 则与 `narrator` 互斥；有 `swarm_monitor` 技能且 `slots.monitor` 非 `null` 时首轮默认一并 `add` `monitor`（显式传 `slots.monitor` 的 `native.model`）；`swarm{action:"add"}` 若返回 `open_board`，首轮回复末行原样贴最新 `open_board`。
- **按上下文负担拆分与单目标原则**：由 `plan` 或 Coordinator 评估**阅读范围、背景依赖、实现复杂度、验证与返工成本**，按语义边界拆分为**内聚且可独立验收的单目标**，**单成员上下文控在 `<150K–200K`**，不把多常规切片塞给同一 `worker` 堆到 300K–400K。不按行数机械切分；负担过重就重拆，不砍范围或测试；严禁整包单派或跨函数/符号硬切。本就内聚轻量或原子不可分的变更无需强拆。
- **独立生命周期与并发调度**：`waiting` 不清历史——**常规切片保持独立新 `worker`**。除同目标返工或补证外，仅当串行微切片同时满足「原上下文轻量（如 `≤60K`）+ 目标文件强重叠 + 极短尾收尾/补修/复验（预期 `≤6–8` 轮）+ 无长时间空等（缓存仍热）」时可温热复用；换目标、需独立视角、上下文趋重/混淆或压缩丢信息时新建成员。无依赖且无同文件重叠的同波次切片可并行 `add`（隔离写用 `share`/`branch`，合入后复验总 diff）；有依赖或同文件切片严格串行，同文件禁并发写。首轮 `add` 后等 `@coordinator` 唤醒，后续用 `swarm_wait{since}`，禁轮询。`#seq` 引用前文，需唤醒才 `@name`。
- 不强制维护 `update_steps`/待办清单。
- Brief 自包含最新需求、验收标准、允许/禁止路径、关键事实、绝对工作区路径与 `cwd`、交付物、精确验证命令或人工判据、默认 10 分钟软期限；已知位置时附 `path:line` 与符号范围，避免盲读整文件。
- Brief 写明审查判定、只向 `@coordinator [done]` 交接、禁二次派活、禁 Git 提交推送、禁顺手重构，要求回报精炼（结论 + `path:line` + 关键摘要，禁贴整段 diff 或大段日志）。额外改动须先报理由获批。

## 四、审查门禁、验收、逐块回退、独占提交与清理

- **Review Gate** 派发前判定，验收发现风险可补派。局部、常规或有自动化测试/构建兜底默认不审。高风险、复杂、核心逻辑/接口、安全、并发、迁移、缺自动验证或用户要求时，按 `slots.review` 并行派独立只读成员交叉核验（`slots.plan` 同理支持 `role` 单角色或 `review` 多成员）。显式 CLI 审查按 `resolve-roles.sh role <id>` 或 `review <id>` 派，显式 `council` 用 `slots.council`，对抗审查用 `slots.interrogate`。用户锁单路审查或槽位为 `kind == "role"` 时只派该单只读角色；需异构覆盖则标 `未审完:`（或按第五节阻断）。`reviewer` 须以 diff 及受影响局部上下文为主，免整文件通读膨胀。实现与审查均只向 `@coordinator [done]` 交接。
- `slot` 为 `kind == "review"` 时按 `reviews.*` 的 `members` 与 `memberRoles` 派发，按 `requireDistinctProviders` 和 `minDistinctProviders` 核对覆盖（CLI 以结果摘要生效 `provider` 为准），回退受 `allowSameProviderFallback` 约束；缺家或未审完分别按 `onMissingProvider` 和 `onIncomplete` 处理（见第五节），复审守 `maxRounds` 及下述返工限制。`kind == "role"` 无 `memberRoles` / `onIncomplete`，直接派单个只读 `role`。
- 区分「已返回／待验收」「未通过」「已完成」。核验实际 diff、指定命令真实退出码与输出或人工证据。并发写先合入主工作区再复验总 diff 并按需派审。汇总审查核验事实与证据，公共接口或边界分歧交用户拍板。只派 `worker` 修经确认的阻塞项，解决后复验。
- 越界先问理由，按 diff 逐块回退，禁整文件回退；归属不清则保留请用户决定；回退后复核并重跑验证。
- 非审查收口返工（如同因卡死/未推进）确认停写后，单任务最多重试 1 次，仍失败则停止上报。非 `council`/`polish` 审查已有实证推进、仅剩局部阻塞项时，单任务另给最多 1 次审查收口返工（不占前述重试额度）；收口后仍有阻塞、未推进或复验失败即停止上报。显式 `council`/`polish` 多轮闭环按各自技能（[`council`](../skills/council/SKILL.md)、[`polish`](../skills/polish/SKILL.md)）轮次上限执行，其间未推进或复验失败仍受非审查返工 1 次上限约束。两类额度均为单任务累计上限，互不挪用，错变、新阻塞或切模均不重置。
- 同目标返工默认复用原成员；若上下文已趋近或超 `150K–200K`、冗杂/混淆或压缩丢信息，按第三节新建成员接续。
- Native 返工复用原成员保留角色、成员名与工作区，必要时 `swarm{action:"model", name, model}` 原地切至 `native.reworkModel`（省则 `native.model`）。
- CLI 返工复用原成员须唤醒并沿用原 `ROLE_ID`。已切 `fallback` 的继续 `CLI_PROFILE: fallback`（不切回失败 profile）；否则用 `CLI_PROFILE: rework`。未配 `cli.rework` 时 runner 沿用基础 `cli`（`effectiveProfile: default`）。有 `cli.rework` 且 `(ROLE_ID, rework)` 未过预检时先 `--profile rework` 预检，失败按第二节处理。生效 `outerModel` 变化时 Coordinator 用 `swarm{action:"model", name, model}` 原地切换。
- 验收后 Coordinator 独占 `git add -- <明确路径>` 和 `git commit`（未授权不得 `push`）。
- 集成验收后主动 `kill` 无后续任务的完工业务成员（先确认 `waiting`，需提交等 `git commit` 成功）。只读交付消费后可 `kill`。异常/取消/驳回的隔离工作区先披露并确认去留再 `kill`。
- 最终汇报前向面板发无 `@` 的 `[done] <summary>`（有 `monitor` 时使其静默）。

## 五、环境阻塞与运行期故障恢复

- 宿主、沙箱、权限或网络阻塞时，外层和 Coordinator 禁代劳或静默切 Native 绕过。上报原始报错、卡点、停写状态、现场残留和选项等用户拍板，未授权不清理。
- 低配额时优先用 `swarm{action:"model", name, model}` 原地切至 `native.lowQuotaFallback` 或生效 CLI profile 的 `outerLowQuotaFallback`（未覆写沿用 `cli.outerLowQuotaFallback`，显式 `null` 则清除）并告知用户。外层切换不改 `ROLE_ID`、内层 profile、CLI 或提供商。Native 审查切模前按 `native.lowQuotaFallbackProvider` 核对覆盖；仅当 `allowSameProviderFallback` 为真才可用已有成员覆盖的提供商兜底，且须满足数量门槛，无法确认或满足时按缺家处理。
- 缺家执行 `onMissingProvider`，成员失败、证据不全或未覆指定范围执行 `onIncomplete`。`block` 停下交用户决定，`mark-incomplete` 保留已获授权结果并标 `未审完:` 且说明缺项和原因。均不得按完整通过放行或静默换成员。显式 `council` 另按其[收敛规则](../skills/council/SKILL.md)执行。
- CLI 内层故障先确认进程退出和停写，核对 `AGY_FLEET_CLI_RESULT_JSON`（`profile`、`effectiveProfile`、`provider`、`exitCode`、`timedOut`、`emptyOutput`）并由 Coordinator 只读 `git status` / `git diff` 核对残留，如实报退出码与报错。只读审查失败、超时、空输出或违只读必须标 `未审完:`，禁外层代审/代写。有新增残留改动时立即保留现场并报告，禁任何回退。环境阻塞按本节首条处理。
- 仅当 `git status` / `git diff`（或非 Git 核对）确认无新增改动，且确认为配额、限流、登录失效或服务暂不可用等瞬时故障而非环境阻塞时，按序回退：① 已配 `cli.fallback`、未在用 `fallback` 且未锁主工具/主模型时，按第二节预检 `--profile fallback`，通过后切换 brief 与 runner 的 profile 及外层 `outerModel`。② 无可用 CLI fallback 时，仅当 `cli.fallbackToNativeOnTransientFailure` 为真、有 `native` 配置且未锁 CLI 模式才用 `native.model`（返工优先 `native.reworkModel`）回退。审查回退须满足提供商覆盖和回退约束，否则按缺家或未审完处理。

## 六、外部接口与汇报规范

- 可选外部增强：显式 Orca 调度在已装 `orchestration` 时遵循该技能，工作树、终端或单向交接在已装 `orca-cli` 时遵循该技能，未装按常规。仅点名才用 `invoke_subagent` / `run_workflow`，仍守预检、审查及验收，无法精确指定模型时告知。
- 进度用状态清单，改动用两列表，方案用横向对比表。派发结束注明「尚未验收」。
- 单轮墙钟 >5 分钟且工具调用 >5 次时，开头各一句写 `当前需求` / `走过的路` / `现在的状态` / `待你决定`（无则写「无」）。后台等待不计。
- 可选外部增强：最终回复在已装 `long-answer-html` 时按该技能分流，未装按常规。

## 七、总入口路由与核心工程底线

### 核心工程底线

1. **需求与最小改动先行。** 重述用户目标与最小可行改动，优先删减，克制新增抽象与分层。
2. **领域与数据结构先行。** 写逻辑前定核心类型、状态机、表/注册表与并发边界，消散落布尔值与跨文件隐式假设。
3. **先减后加。** 先删死代码、单调用方包装与孤儿引用，再在更简结构上构建。
4. **降低读者认知负担。** 控调用层数与隐式状态，缩可变作用域，拆可验证小单元逐个推进。
5. **用实证验收。** 用真实运行界面或产物证明有效。编译、lint 或单测不足以独立验收运行行为。
6. **修复根因。** 沿症状回溯到首次出错点并修复。
7. **范围内可逆工作自主推进。** 改公共接口、扩影响面或不可逆操作前停下请用户拍板。
8. **诚实说 No。** 发现前提错误、需求矛盾或无证据声称时直接反驳并给真实判断。

### 按需剧本

**按需参考，简单任务不必读。** 仅在复杂、跨边界、高风险或需特定领域门禁指导时按需读取，初始不全量预读八篇。简单明确或未匹配剧本直接按前六节拆解派发。

剧本只补做法，不覆前六节授权与 Review Gate。Coordinator 按第二节将角色引用解析为槽位；创建 Swarm 时默认启用 `monitor`（显式传 `slots.monitor` 的 `native.model`）。验收后由 Coordinator 独占 `git add -- <明确路径>` 与 `git commit`。

| 剧本 | 触发场景 | 路径 |
|---|---|---|
| Bug 修复 | 已有行为出现错误或回归 | [`playbooks/bug-fix.md`](../playbooks/bug-fix.md) |
| 功能开发 | 新增能力或改变预期行为 | [`playbooks/feature.md`](../playbooks/feature.md) |
| 重构 | 保持行为并调整代码结构 | [`playbooks/refactoring.md`](../playbooks/refactoring.md) |
| 调研 | 只读查证结构、运行链路或设计动机 | [`playbooks/investigation.md`](../playbooks/investigation.md) |
| PR 讲解与审查 | 讲解 PR 做了什么（how/why）并审查 bug 与改进点 | [`playbooks/pr-review.md`](../playbooks/pr-review.md) |
| 技能编写 | 在任意仓库或插件中编写或修订 `SKILL.md` | [`playbooks/authoring-a-skill.md`](../playbooks/authoring-a-skill.md) |
| 性能问题 | 定位性能瓶颈或验证性能优化 | [`playbooks/perf-issue.md`](../playbooks/perf-issue.md) |
| 原型 | 用一次性实验比较候选设计 | [`playbooks/prototype.md`](../playbooks/prototype.md) |

### 高频技能速查

以下技能均已禁用普通对话自动触发（`disable-model-invocation: true`），在 Swarm 中按路径按需读取或在 brief 引用，也可由用户显式 `/<skill>` 触发。

| 技能 | 定位 | 路径 |
|---|---|---|
| `polish` | 审查 → 修复 → 复审闭环至无阻塞问题（最多 3 轮，超限询问用户） | [`polish`](../skills/polish/SKILL.md) |
| `how` | 代码结构与运行链路追踪 | [`how`](../skills/how/SKILL.md) |
| `why` | Git 历史与设计动机溯源 | [`why`](../skills/why/SKILL.md) |
| `teach` | 面向人的系统讲解与概念梳理 | [`teach`](../skills/teach/SKILL.md) |
| `architect` | 跨边界模块定型与接口设计 | [`architect`](../skills/architect/SKILL.md) |
| `blast-radius` | 变更影响面与依赖波及分析 | [`blast-radius`](../skills/blast-radius/SKILL.md) |
| `interrogate` | 有争议设计的对抗式拷问与收敛 | [`interrogate`](../skills/interrogate/SKILL.md) |
| `unslop` | 散文、报告与回复去水精炼 | [`unslop`](../skills/unslop/SKILL.md) |
| `ketchup` | 长会话或中断后快速上下文追赶 | [`ketchup`](../skills/ketchup/SKILL.md) |
| `correct` | 纠偏与错误前提反驳后的路径修正 | [`correct`](../skills/correct/SKILL.md) |
| `sharpen` | 需求、指令与验收标准的精准化打磨 | [`sharpen`](../skills/sharpen/SKILL.md) |
| `council` | 三家异构模型多轮评审与收敛 | [`council`](../skills/council/SKILL.md) |
