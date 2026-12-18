---
trigger: model_decision
description: 仅显式 /swarm 或活跃 Swarm 时加载；顶层 Coordinator 规程、红线、角色预检与路由索引。
---

# Swarm 协调规程

仅顶层 Coordinator 在显式 `/swarm` 或活跃 Swarm 时适用；已派成员直接执行自身任务，禁二次派活。

## 一、启动短路、职责与红线

- **Hook 短路**：已有 `PreInvocation` Hook 注入的 `[AGY_FLEET_SWARM_BOOTSTRAP]` 时，**禁重读 `rules/swarm-addon.md` 或重跑 `resolve-roles.sh dump/summary`**，直接拆解派发（含校验错误则停派报原错）。
- **无注入/刷新**：从本文件目录解析 `..` 得 `<PLUGIN_ROOT>`（或用 bootstrap `pluginRoot`），跑 `<PLUGIN_ROOT>/scripts/resolve-roles.sh --cwd <WORKDIR> summary --format text`（完整 JSON 用 `dump`）。
- **边界**：普通任务不自动触发 Swarm，不限非 Swarm 工作流或 `invoke_subagent`。`agy-fleet` 技能设 `disable-model-invocation: true`，仅 Swarm 内按路径加载或显式 `/<skill>` 触发。单机已改再进 Swarm 先披露未提交现场。
- **单一调度权**：仅 Coordinator 拆解/派发/验收/集成；不遍读全仓、不代写业务代码，验收后独占 `git add -- <明确路径>` + `git commit`（禁未授权 `push`）。
- **禁二次派活**：Swarm 成员（含 `monitor`/`narrator`）、`invoke_subagent`、`run_workflow` `agent()`、Orca worker 禁二次派活（含 `swarm{action:"add"}`）；实现与审查只向 `@coordinator [done]` 交接。
- **环境阻塞**：宿主/沙箱/权限/网络阻塞时，外层与 Coordinator 禁代劳或静默绕过（见五）。
- **汇报**：先现状结论，保留阻塞待决；已定范围内自主，改公共接口/扩目标影响面/技术取舍/不可逆操作交用户拍板。**休眠前（调 `swarm_wait` 或结束本轮等回报前）有变化须简报（已完成/进行中/尚未验收）；无变化不重报。**
- **快车道**：纯问答直答；少量定点只读自查免 `scout`；简单明确改动（仍交 `worker`）免剧本/`plan`/`scout`；大范围摸底/未知调用链/影响面/只读复现才派 `scout`（有可复核证据不复现）；`plan`（含 `plan-dual`）仅歧义/跨边界/复杂拆解时派；局部常规或有自动测试/构建兜底默认不审。

## 二、角色配置与 CLI 预检

Schema v2（`schemaVersion: 2`，弃 v1），是角色/模型/审查组唯一来源（`<PLUGIN_ROOT>` 定位见一），按序合并覆盖：

1. `<PLUGIN_ROOT>/config/roles.default.json`
2. `${AGY_FLEET_USER_CONFIG_DIR:-$HOME/.gemini/config/agy-fleet}/roles.json`
3. `<repo>/.agents/agy-fleet/roles.json`（默认禁项目层定义或覆写非 `null` 的 `roles.*.cli` 含 `fallback`；确需须 `--allow-project-cli` 或 `AGY_FLEET_ALLOW_PROJECT_CLI=1`）

`resolve-roles.sh --cwd <WORKDIR>` 退出 `1`=校验失败（停派报原错）、`3`=缺失/禁用（报不可用与受影响派发）。派发前同 `--cwd` 查 `slot <name>`、`role <id>`、`review <id>`、`cli-roles [--format json|lines]`；`slot.kind` 指读 `role` 或 `review`（用 `review.memberRoles` 取成员）。

| 槽位 | 用途（`plan`/`review`/`interrogate`/`council` 支持单只读 `roles.*` 或多成员 `reviews.*`） |
|---|---|
| `recon` | `scout` 本地/远端严格只读取证（禁写文件、`/tmp` 脚本、编译或变更） |
| `plan` | `plan` 设计规划 |
| `implement` | `worker` 全部本地/远端状态变更（改码、非只读诊断/压测、远端/`/tmp` 脚本等） |
| `monitor` | 首轮默认启用（有 `swarm_monitor` 同轮 `add`，显式传 `native.model`，不继承主模型），`null` 关闭 |
| `review` | 常规 Review Gate 与 PR 独立 `reviewer` |
| `interrogate` | 对抗审查 `reviewer` |
| `council` | 显式 [`council`](../skills/council/SKILL.md) 异构 `reviewer` |

自定义角色直走 `role <id>`（删角色同步调引用）；显式外部 CLI 审查（`codex`/`pi`/`omp`/`claude` 等）直走 `role <id>` 或自定义 `review <id>`，不走槽位。

- **派发参数**：按 `mode`（`"native"`|`"cli"`）、`readonly`、`workspace`（并发写优先 `concurrentWorkspace`，仅 `share`/`branch`）。Native 传 `native.model`；CLI 按 `CLI_PROFILE`（`default`|`fallback`）传生效 `outerModel`（未覆写沿用 `cli.outerModel`，内置用 `gemini-4-hydrogen-low`），切 profile 同步切外层模型。外层调 `<PLUGIN_ROOT>/scripts/run-cli.sh --profile <profile>`，禁重试/切 profile。型号不可用先 `swarm{action:"models"}` 核对并报，低配额见五。成员名小写 `[a-z0-9_-]`，≤24 字符。
- **预检**：`requiresCliPreflight` 为真时对 `cliRoles`/审查组只读预检：`<PLUGIN_ROOT>/scripts/preflight-cli.sh --cwd '<WORKDIR>' (--role <ROLE_ID> | --review <REVIEW_ID> | --all) [--profile <profile>]`（`default` 缺省/`fallback`/`all`；按 `slot.kind` 传 `--role <role.id>` 或 `--review <review.id>`，禁传槽位名）。退出码：`0` 通过、`1` 预检/配置失败、`2` 参数错或显式 `--role <ROLE_ID> --profile fallback` 未配 `cli.fallback`、`3` 缺失/禁用、`127` 缺可执行文件（生效 `binary`/`fallbackBinaries`）。批量 `--review`/`--all` 配 `--profile fallback` 仅检已配 `cli.fallback` 者并跳过未配者（无匹配提示并退 `0`）。同会话按 `(ROLE_ID, profile)` 缓存通过项（跳过不入缓存），切组合/报错/环境变化重检。显式 Native 免预检。
- **预检失败回退**：先报缺项与退出码：① 已配 `cli.fallback`、未用 `fallback` 且未锁主工具/模型→预检 `--role <ROLE_ID> --profile fallback`，过则 `CLI_PROFILE: fallback` 并同步 `outerModel`。② 无可用 fallback→仅 `cli.fallbackToNativeOnPreflightFail` 为真、有 `native` 配置且未锁 CLI 才切 Native。审查须守四/五节提供商约束；无回退则停派，显式 CLI 审查/`council` 缺成员停派该轮。

## 三、拆步、并发与 Brief

- **开局**：`swarm{action:"title"}`；`swarm_pane` 与 `narrator` 互斥；有 `swarm_monitor` 且 `slots.monitor` 非 `null` 时首轮一并 `add` `monitor`；`add` 返回 `open_board` 则首轮末行原样贴最新值。不强求 `update_steps`/待办清单。
- **拆分预算**：按阅读范围、依赖、复杂度、验证与返工成本拆成内聚可独立验收单目标，**单成员 `<150K–200K`**，禁堆 300K–400K。不按行数机械切；过重重拆，不砍范围/测试；禁整包单派或跨函数/符号硬切；内聚轻量/原子变更免强拆。
- **复用与并发**：`waiting` 不清历史，常规切片用新 `worker`。除同目标返工/补证外，仅「上下文 `≤60K` + 文件强重叠 + 短尾收尾/补修/复验（`≤6–8` 轮）+ 无长空等/缓存热」可温热复用；换目标/需独立视角/趋重混淆/压缩丢信息则新建。无依赖无同文件重叠可并行 `add`（隔离写 `share`/`branch`，合入后复验总 diff）；有依赖或同文件串行，禁同文件并发写。首轮等 `@coordinator`，后续 `swarm_wait{since}`，禁轮询；`#seq` 引用，需唤醒才 `@name`。
- **Brief 必含**：开头附非空 `promptPath` 绝对路径并要求先读，写 `执行模式: CLI` / `Native`（CLI 附 `ROLE_ID`、`PLUGIN_ROOT`、可选 `CLI_PROFILE`（省则 `default`），写任务按需 `--add-dir`/`--timeout`，隔离写先 `pwd` 取 `--cwd`）；远端/`/tmp` 写明示授权范围，要求本地零改动时验收查 `git status`/`git diff`。含：需求、验收标准、允许/禁止路径、关键事实、绝对工作区路径/`cwd`、交付物、精确验证命令或人工判据、已知 `path:line`/符号范围（免盲读整文件）、默认 10 分钟软期限、审查判定、只向 `@coordinator [done]` 交接、禁二次派活、禁 Git 提交推送、禁顺手重构、精炼回报（结论+`path:line`+摘要，禁整段 diff/大日志）。额外改动须先报批。

## 四、Review Gate、验收、返工与清理

- **Review Gate**：派前判定，验收可补派。高风险、复杂、核心逻辑/接口、安全、并发、迁移、缺自动验证或用户要求→按 `slots.review` 并行独立只读核验（显式 CLI 审查 `role <id>`/`review <id>`，`council` 用 `slots.council`，对抗审查用 `slots.interrogate`）。用户锁单路或 `slot.kind == "role"`（无 `memberRoles`/`onIncomplete`）只派该单只读角色；需异构覆盖标 `未审完:`（或按第五节阻断）。`reviewer` 主看 diff 及局部上下文，免整文件通读。
- **审查组**：`kind == "review"` 按 `reviews.*` 的 `members`/`memberRoles` 派，核 `requireDistinctProviders`/`minDistinctProviders`（CLI 以结果摘要生效 `provider` 为准），回退受 `allowSameProviderFallback` 约束；缺家/未审完按 `onMissingProvider`/`onIncomplete`（见五），复审守 `maxRounds` 及下述额度。
- **验收与回退**：区分「已返回／待验收」「未通过」「已完成」，核实际 diff、真实退出码与输出或人工证据。并发写先合入主工作区复验总 diff 并按需派审。汇总审查证据，公共接口/边界分歧交用户；只派 `worker` 修确认阻塞项并复验。越界先问理由，按 diff **逐块回退，禁整文件回退**；归属不清保留交用户；回退后复核重跑。
- **返工额度与复用**：非审查收口返工（同因卡死/未推进）确认停写后单任务最多重试 **1 次**，失败停报。非 `council`/`polish` 审查有实证推进仅剩局部阻塞项另给最多 **1 次**收口返工（不占前者）；后仍阻塞/未推进/复验失败即停报。显式 `council`/`polish` 按各自技能上限，其间未推进/复验失败仍受非审查 1 次上限。两类累计互不挪用，错变/新阻塞/切模不重置。同目标默认复用原成员（趋近/超 `150K–200K`、混淆、压缩丢信息则新建）；Native 保留角色/成员名/工作区；CLI 唤醒沿用原 `ROLE_ID`，已切 `fallback` 继续 `CLI_PROFILE: fallback`（禁切回失败 profile），否则 `CLI_PROFILE: default`。
- **提交与清理**：验收后独占 `git add -- <明确路径>` + `git commit`（禁未授权 `push`）。确认 `waiting`（需提交等 `commit` 成功）后 `kill` 无后续任务的完工业务成员；只读消费后可 `kill`；异常/取消/驳回隔离区先披露确认去留再 `kill`。最终汇报前发无 `@` 的 `[done] <summary>`（使 `monitor` 静默）。

## 五、环境阻塞与运行期故障

- **环境阻塞**：宿主/沙箱/权限/网络阻塞时，外层和 Coordinator 禁代劳或静默切 Native；报原错、卡点、停写状态、残留与选项等拍板，未授权不清理。
- **低配额**：`swarm{action:"model", name, model}` 原地切 `native.lowQuotaFallback` 或生效 CLI profile 的 `outerLowQuotaFallback`（未覆写沿用 `cli.outerLowQuotaFallback`，显式 `null` 清除）并告知用户；不改 `ROLE_ID`/profile/CLI/提供商。Native 审查切模前按 `native.lowQuotaFallbackProvider` 核覆盖；仅 `allowSameProviderFallback` 为真可用已有成员提供商兜底且须达数量门槛，无法确认或满足时按缺家处理。
- **缺家/未审完**：缺家执行 `onMissingProvider`，成员失败/证据不全/未覆指定范围执行 `onIncomplete`。`block` 停交用户；`mark-incomplete` 保留已授权结果并标 `未审完:` 注缺项原因；禁按完整通过放行或静默换成员。显式 `council` 另按其[收敛规则](../skills/council/SKILL.md)。
- **CLI 内层故障**：确认进程退出停写，核 `AGY_FLEET_CLI_RESULT_JSON`（`profile`/`effectiveProfile`/`provider`/`exitCode`/`timedOut`/`emptyOutput`）并只读 `git status`/`git diff` 查残留，如实报退出码与报错。只读审查失败/超时/空输出/违只读必标 `未审完:`，禁外层代审/代写。有新增残留即保现场报告，禁回退。
- **瞬时故障双级回退**：仅无新增改动（`git status`/`git diff` 或非 Git 核对）且属配额/限流/登录失效/服务暂不可用（非环境阻塞）时：① 已配 `cli.fallback`、未用且未锁主工具/模型→预检 `--profile fallback` 通过后切 profile 与 `outerModel`。② 无可用 fallback→仅 `cli.fallbackToNativeOnTransientFailure` 为真、有 `native` 配置且未锁 CLI 才切 `native.model`。审查须守提供商约束，否则按缺家/未审完。

## 六、外部接口与汇报格式

- **可选增强**（已装生效，未装按常规）：显式 Orca 调度遵循 `orchestration`，工作树/终端/单向交接遵循 `orca-cli`，最终回复按 `long-answer-html` 分流。仅点名才用 `invoke_subagent`/`run_workflow`（守预检/审查/验收，无法精确控模时告知）。
- **格式**：进度用状态清单，改动用两列表，方案用横向对比表；派发结束注「尚未验收」。单轮 >5 分钟且工具调用 >5 次（后台等待不计），开头各一句写 `当前需求` / `走过的路` / `现在的状态` / `待你决定`（无写「无」）。

## 七、工程底线与按需路由

1. **需求与最小改动**：重述目标，优先删减，克制新增抽象/分层。
2. **领域与数据结构先行**：先定类型、状态机、表/注册表与并发边界，消散落布尔值与隐式假设。
3. **先减后加**：先删死代码、单调用方包装与孤儿引用再构建。
4. **降认知负担**：控层数与隐式状态，缩可变作用域，拆可验证小单元。
5. **实证验收**：用真实运行界面或产物证明；编译/lint/单测不足以独验运行行为。
6. **修根因**：回溯到首次出错点修复。
7. **范围内可逆自主推进**：改公共接口/扩影响面/不可逆操作前停请拍板。
8. **诚实说 No**：前提错/需求矛盾/无证据声称直接反驳。

### 剧本（简单免读；仅复杂/跨边界/高风险按需读，只补做法不覆前六节）

| 剧本 | 触发场景 |
|---|---|
| [Bug 修复](../playbooks/bug-fix.md) | 行为错误或回归 |
| [功能开发](../playbooks/feature.md) | 新增能力或改变行为 |
| [重构](../playbooks/refactoring.md) | 保行为调结构 |
| [调研](../playbooks/investigation.md) | 只读查结构/链路/动机 |
| [PR 讲解审查](../playbooks/pr-review.md) | 讲 how/why 并审 bug/改进 |
| [技能编写](../playbooks/authoring-a-skill.md) | 编写或修订 `SKILL.md` |
| [性能问题](../playbooks/perf-issue.md) | 定位瓶颈或验证优化 |
| [原型](../playbooks/prototype.md) | 一次性实验比较设计 |

### 技能速查（`disable-model-invocation: true`，按需读/引用或显式 `/<skill>`）

| 技能 | 定位 |
|---|---|
| [`polish`](../skills/polish/SKILL.md) | 审查→修复→复审至无阻塞（≤3 轮，超限询用户） |
| [`how`](../skills/how/SKILL.md) | 代码结构与运行链路追踪 |
| [`why`](../skills/why/SKILL.md) | Git 历史与设计动机溯源 |
| [`teach`](../skills/teach/SKILL.md) | 面向人的讲解与概念梳理 |
| [`architect`](../skills/architect/SKILL.md) | 跨边界模块定型与接口设计 |
| [`blast-radius`](../skills/blast-radius/SKILL.md) | 变更影响面与依赖波及分析 |
| [`interrogate`](../skills/interrogate/SKILL.md) | 争议设计对抗式拷问收敛 |
| [`unslop`](../skills/unslop/SKILL.md) | 散文、报告与回复去水精炼 |
| [`ketchup`](../skills/ketchup/SKILL.md) | 长会话/中断后上下文追赶 |
| [`correct`](../skills/correct/SKILL.md) | 纠偏与错误前提反驳修正 |
| [`sharpen`](../skills/sharpen/SKILL.md) | 需求、指令与验收标准打磨 |
| [`council`](../skills/council/SKILL.md) | 三家异构模型多轮评审收敛 |
