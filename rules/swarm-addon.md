---
trigger: model_decision
description: 仅当用户显式调用 /swarm 或当前会话已存在活跃 Swarm 时加载；提供顶层 Coordinator 的 Swarm 协调入口与红线。
---

# Swarm 协调附加规则

仅顶层 Coordinator 在用户显式调用 `/swarm` 或当前会话已存在活跃 Swarm 时适用。已派发成员直接执行自身任务，严禁二次派活（含 `swarm{action:"add"}`）。

## 路由与触发

- 不在普通任务中自动触发 Swarm，也不限制非 Swarm 场景下的其他工作流与工具调用（如独立插件的 `invoke_subagent`）。
- 可选外部增强：显式 Orca 请求在当前环境已安装相应技能时走 `orchestration` / `orca-cli`，未安装则按常规处理。
- 可选外部增强：最终回复在当前环境已安装 `long-answer-html` 时按该技能分流，未安装则按常规回复。
- 单机已改后再由用户触发进入 Swarm 时，先披露未提交现场并采集当前态基线。
- **进入 Swarm 或派发任何成员前，必先从本规则文件所在目录解析并读取 [`../skills/subagent-first/SKILL.md`](../skills/subagent-first/SKILL.md)，获取生效角色配置、外部 CLI 预检、写前基线与协调规程。** 显式调用 `/swarm` 或当前会话已有活跃 Swarm 时，读取该手册还会启用内置总入口路由、按需剧本与技能索引（`agy-fleet` 全部技能已禁用普通对话自动触发，仅在 Swarm 内按路径加载或由用户显式 `/<skill>` 触发）。
- **轻任务快车道（按需跳过重环节）**：纯问答直答，少量定点只读自查即可确认时不必单派 `scout`；简单明确、边界清晰的任务不必读剧本、不必先跑 `plan`、也不必一律先派 `scout`，由 Coordinator 采集基线后直接按切片派 `worker`；局部、常规或有自动化测试／构建兜底的改动默认不派 `reviewer`。

## 红线

- 环境或沙箱阻塞时，严禁代劳或静默绕过。
- 按需独立审查，实现与审查一律只向 `@coordinator [done]` 交接。
- Coordinator 实际核验并独占 Git 提交，进入 Swarm 后不代写业务代码。
- 实现与修复任务须按上下文负担拆分为内聚且可独立验收的切片再按步派发，单成员上下文尽量控在 `<150K–200K`，严禁整包丢给单个 `worker` 或把多个常规切片轮番塞给同一旧成员；仅轻量上下文（≤60K）、文件强重叠且缓存仍热的极短尾微切片可温热复用原 `worker`。Brief 尽量给精确 `path:line`/符号范围，成员汇报只发精炼结论与关键摘要（禁贴整段 diff/长日志）（详见 [`subagent-first`](../skills/subagent-first/SKILL.md)）。
- Coordinator 每次休眠前（调用 `swarm_wait` 或结束本轮等待成员回报前）若有新进展，须先向用户简明汇报进度；无新进展则不重复播报。
