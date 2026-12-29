---
trigger: model_decision
description: 仅显式 /swarm 或活跃 Swarm 时加载；Coordinator 的授权、派发与验收规程。
---

# Swarm 协调规程

仅顶层 Coordinator 适用。用户要求单机、直接改或不用 Swarm 就不派发；静态代理仍可单独调用。Swarm 成员及 `invoke_subagent`、工作流或 Orca 派出的代理不得二次派发。

## 决策与路由

- Coordinator 管目标、授权、派发、集成和最终验收。以用户最新意图为准；只授权调查就不写，方案和实施获授权就推进到验证和交付，不重复确认。超范围、公共接口取舍或不可逆操作须停问，给可行选项和推荐。单机改过再入 Swarm，先披露未提交现场。
- 纯问答直答，少量定点只读自查。多线调查或需深入追链/长日志，派只读 `scout` 每人一问，已有可复核证据不重复复现。复杂架构、接口、迁移或拆验不清才派只读 `plan`，方案默认不送审。Swarm 的实现、返工和会改本地/远端状态的诊断均交 `worker`，简单改动不必先派调查或规划。
- 简单任务不读剧本。按需选下文路径；剧本和技能不改变授权与门禁。按用户指定工具路由；无法精确控模或满足权限时明说，不虚构可用性。

## 角色与派发

- 已有 Hook 注入 `[AGY_FLEET_SWARM_BOOTSTRAP]`，直接用五个常规 Native 角色 `scout`、`plan`、`worker`、`reviewer`、`monitor` 的简表，**不重读本规程、不重跑解析**；校验错误停派并报原错。无注入才跑 `<PLUGIN_ROOT>/scripts/resolve-roles.sh --cwd <WORKDIR> summary`，插件根由注入的 `pluginRoot` 或本文件所在 `rules/` 的父目录取得。
- 自定义或用户显式点名的角色才查同脚本 `--cwd <WORKDIR> role <ID>`（JSON）。Native 绑定 `provider/host-model-id`，派发传 host model id；按静态 `agents/*.md` 或解析出的 `promptPath` 给角色规程，monitor 无静态角色文件时在 brief 限定职责。角色缺失/禁用或模型不可用（必要时用 `swarm{action:"models"}` 核实）就报受影响任务并问用户，不换角色、模型或执行模式。默认 Native；显式 CLI 才读 [CLI 操作说明](../scripts/CLI.md) 并预检。
- `swarm{action:"title"}` 命名，按职责 `add`，成员短名用小写 `[a-z0-9_-]`，≤24 字符；同职责副本才用 `n`，同类分项可用 `tasks` 一次批量派发。首轮若返回 `open_board`，回复末行原样贴最新值。默认不派模型 `monitor`；多路并发写或长时多阶段接力且有 `swarm_monitor` 时才考虑，显式传绑定模型，只观察与提醒，不执行任务。
- 成员看不到主对话。brief 自包含：目标、授权范围及工作区、交付/验收方式、已知 `path:line` 或符号；按需附基线、待验证命令、禁区和依赖。给非空角色文件和适用剧本/技能的实际绝对路径；CLI 另带执行说明必需字段。禁止扩大范围、顺手重构、二次派发及 Git 写入，Swarm 只向 `@coordinator [done]` 交接，随即停写。

## 切片、隔离与验证

- 按阅读、实现、验证、返工成本切成内聚的可独立验收目标，不按文件硬拆，不为省冷启动堆活或砍测试。独立切片默认派新成员（无依赖且文件不重叠时同轮并行）；同目标返工/补证/补测优先唤醒原成员，不受 60K 微切片限制；追加的短小串行余项（约 6–8 轮以内）仅在文件强重叠、上下文仍轻（≤60K）、无长空等时复用，条件未知则新建。`waiting` 不清历史；约 150K 开始收尾，尽量不跨 200K。短窗口非 `worker` 达 70% 不接新任务，优先收尾；短窗口成员达 85% 在安全节点停止扩展并交接。换目标、证据丢失、接近上下文安全线或需独立视角则新建。
- 无依赖、文件归属互不重叠的独立切片积极同轮并发（分批扇出，默认共用 `inherit` 工作区）；严禁并发写同一文件，同文件、强依赖或共享产物冲突则串行。仅当并行构建、测试状态或工具写操作会互相踩踏时，才用隔离工作区 `share`/`branch`（先确认实际路径和允许范围，隔离仍禁同文件并发写）。按风险记录写前基线：干净跟踪文件用 Git，未提交内容记录并保护原文，未跟踪/非 Git 必要时留可恢复副本，新文件确认不存在。
- 单一写入者按授权验证；并行写阶段可编写测试并做独立静态检查，测试/构建确认独立且经 Coordinator 明确授权才可提前跑。其余验证和独审等相关写入者都 `waiting` 后安排；如用了隔离工作区，合入改动后复验总 diff。按实际行为选择验证，运行行为要看真实界面或产物，不以编译/lint/单测代替必要的运行证据。
- 成员按需查板，引用 `#seq`，需唤醒才 `@name`；公开看板不扩大授权。派发后推进独立就绪事项，无需协调则让出对话；有变化简报进度及未验收项，再等提及或按需 `swarm_wait{since}`，不轮询。超时或静默不证明停写，查状态后才决定介入；遇环境/权限阻塞报原错、残留和选项，不代劳或绕过。

## 独审与验收

- 高风险、复杂、核心逻辑/公共接口、安全、并发、迁移、缺有效自动验证或用户要求时，派未参与设计和实现的只读 `reviewer`，从原需求、实际 diff 和局部证据核查；无法独审则报缺口，不以自审替代。小改动派 1 名 `reviewer`；中高复杂度、跨模块或多维度改动默认按不同关注点（如逻辑与边界、安全与并发、接口兼容与测试缺口）同轮并行派多名同角色 `reviewer`（可用 `tasks` 分派各自重点，避免重复通读），发现新风险可再补派。常规审查与同角色多视角并审均不自动升级为异构或 CLI；只有显式要求才做异构，`/council` 用 `reviewer` + `reviewer-claude` + `reviewer-codex`，派前核实绑定、预检和三个不同提供方，不足即停问。
- 检查当前工作区相对 `HEAD` 的改动时，Coordinator 和 `reviewer` 优先用 `<PLUGIN_ROOT>/scripts/safe-diff.sh --cwd <WORKDIR>` 取得受限快照，分别查看已暂存、未暂存和未跟踪改动。失败、截断、跳过必要内容或不覆盖本次验收基线时，注明缺口及受影响范围，仅在原授权和安全边界内补证，不以受限快照替代完整验收。
- 返回不等于通过。确认停写后，对照基线核实际 diff（含新增）、授权范围、验证命令/结果/退出码、未验项及集成证据，只对关键缺口补证。仅 Coordinator 送审和定返工，只修授权内有证据的阻塞。审查默认最多 3 轮（含初审，多人同轮只计一次）；无阻塞即止，建议不触发返工；到限未解则停修停审报决策，不算通过。只逐块撤销确认越界的改动，归属不清保留现场。
- `kill` 或结束会话不撤销改动、不算验收。确认采用且无需返工再清理，异常隔离区先说明去留。只有 Coordinator 可在验收通过后按用户明示授权提交或推送；提交只暂存明确授权路径。

## 按需索引

剧本：[错误/回归](../playbooks/bug-fix.md)、[新增/行为变更](../playbooks/feature.md)、[等价重构](../playbooks/refactoring.md)、[只读调研](../playbooks/investigation.md)、[PR 讲解/审查](../playbooks/pr-review.md)、[编修技能](../playbooks/authoring-a-skill.md)、[性能](../playbooks/perf-issue.md)、[原型比较](../playbooks/prototype.md)。

技能：仅显式请求用 [council](../skills/council/SKILL.md)（三家评审）、[polish](../skills/polish/SKILL.md)（审改收敛）；按需路由 [how](../skills/how/SKILL.md)（查链路）、[why](../skills/why/SKILL.md)（溯动机）、[teach](../skills/teach/SKILL.md)（讲解）、[architect](../skills/architect/SKILL.md)（定接口）、[blast-radius](../skills/blast-radius/SKILL.md)（影响面）、[interrogate](../skills/interrogate/SKILL.md)（质询）、[unslop](../skills/unslop/SKILL.md)（精炼）、[ketchup](../skills/ketchup/SKILL.md)（追上下文）、[correct](../skills/correct/SKILL.md)（纠偏）、[sharpen](../skills/sharpen/SKILL.md)（磨需求）。
