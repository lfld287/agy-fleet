---
name: council
description: >-
  仅在用户显式触发 `/council` 或点名 `council` 时使用。常规 Review Gate 与普通代码或 PR 审查不自动升级。由三家不同提供商的成员独立只读评审代码、PR、方案或设计，明确授权的本地最小修复可经复审收敛。
disable-model-invocation: true
---

# 多模型评议

仅在用户显式触发 `/council` 或点名 `council` 时使用。常规 Review Gate 与普通代码或 PR 审查不自动升级。常规单轮只读复跑验真（非 `council`）委托 [`interrogate`](../interrogate/SKILL.md)。

## 1. 准备快照

- 用一句话界定目标与边界。代码审查未指定范围时，以基准分支与 `HEAD` 的 merge-base 对照当前工作树，纳入暂存、未暂存及相关未跟踪文件。
- 仅在用户明确授权本地修复、且不属于只读评审时，才先处理已定本地范围内的已知问题并跑通检查（Swarm 下派 `worker` 执行），再交付一致快照。

## 2. 派发只读成员

- 按 [`swarm-addon`](../../rules/swarm-addon.md) `角色与派发` 定位 `<PLUGIN_ROOT>`，用 `<PLUGIN_ROOT>/scripts/resolve-roles.sh --cwd <WORKDIR> council-check reviewer reviewer-claude reviewer-codex` 一次核验三家绑定。成功 JSON 中 `roles` 是三个阻塞角色的元数据；三者必须严格只读且实际 `provider` 各不相同（CLI 按内层提供商计）。额外的 `non-blocking` 成员不计入三家覆盖。
- `council-check` 不会运行 CLI 或预检。对 `preflightRequired` 中的每个拟派 CLI 角色，单独运行 `<PLUGIN_ROOT>/scripts/preflight-cli.sh --cwd <WORKDIR> --role <id>`；Native 不运行该预检。按解析的 `mode`、`model` 派发，brief 附 `promptPath`（及适用技能路径）并要求先读；CLI 写明 `执行模式: CLI`、`ROLE_ID`、绝对 `PLUGIN_ROOT`、`WORKDIR`、`promptPath` 与 `scripts/CLI.md` 绝对路径（详见 [CLI 操作说明](../../scripts/CLI.md)），Native 写明 `执行模式: Native`。禁止二次派活。
- 必需角色解析失败、禁用、不可用、预检失败、低配额或提供商重复导致不足三家时，标 `未审完:` 并报告缺项，停止本次评议，不得降级。

- **Swarm**　仅顶层 Coordinator 调度。完成所需预检后，并行用 `swarm{action:"add"}` 派发解析后的成员。
- **非 Swarm**　已派发子代理不得二次派活；用户要求单机或直接执行时不派发。仅当用户指定的路由与授权允许、且宿主支持按指定配置派发独立只读代理时，顶层才可并行派发。外部 `orchestration` 技能是可选途径，已安装且符合路由时才使用。无法达到三家覆盖时标 `未审完:`，如实报告并请用户决定是否切换路由。严禁用单模型角色扮演模拟异构评审。

## 3. 裁决、修复与复审

1. 每轮让成员并行独立只读审查同一固定快照。成员返回即核对代码与事实，整理有效发现与分歧。所有阻塞成员本轮全部返回前，禁止修改同一工作区文件。修复前若仍有 `non-blocking` 成员在同一工作区运行，须先终止这些成员，或确认已无成员继续读取该工作区。其迟到结果仅作参考。
2. 主控逐条判断是否值得改，优先核查运行时证据，反驳超出目标或缺乏依据的建议。改变公共接口、扩大范围或执行不可逆操作前，停下请用户拍板。
3. 任一阻塞成员本轮失败、返回 `未审完:`，或结果未证实三家实际提供商覆盖时，停止收敛循环，保留 `未审完:` 及相关证据并交用户拍板。仅当全部阻塞成员完整完成本轮且覆盖三家，才可在全员满意或无值得修的阻塞项时按收敛结束。默认上限 **3 轮**，用户明确指定时从其要求。达上限仍未收敛时停止循环，汇总剩余分歧交用户拍板。
4. 显式触发 `/council` 不授予写入权限。未明确授权本地修复，或用户要求只读评审、讲解 PR，或命中只读 [`pr-review`](../../playbooks/pr-review.md) 场景时，从准备快照起保持只读并汇报结论；获明确授权后方可转入本地修复。仍有轮次且确认需改时，等全部阻塞成员停审后在授权范围内修复并复跑验证；Swarm 由 Coordinator 按 [`swarm-addon`](../../rules/swarm-addon.md) `切片、隔离与验证` 按上下文负担拆分与独立生命周期原则拆分修复并派 `worker` 分步或并行修改，Coordinator 不代写业务代码。全部修复验证通过后，将统一快照交全部阻塞成员进行下一轮（Round N+1）。

## 输出

- 初审和每次完整复审各计 1 个 Round。代码审查要求成员每轮给 `X/10`，缺分填 `no score`，严禁编造。`non-blocking` 成员不记分、不入表。纯方案或设计评议可省略评分表。
- 仅在最终回复中给出 `## Council review`；不改远端 PR 描述，也不发表 PR 评论。
- 按实际轮数调整表列，同步列出各轮关键采纳、驳回的理由和未决分歧。

```markdown
## Council review

Rounds: <N>

| Delegate | Round 1 | Round 2 |
| --- | --- | --- |
| <阻塞成员> | <X/10 或 no score> | <X/10 或 no score> |

- Round 1 <关键采纳及理由>、<关键驳回及理由>
- Round 2 <关键采纳及理由>、<关键驳回及理由>
- 未决分歧 <分歧与待决事项，或无>
```
