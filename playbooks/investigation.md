# 调研

**定位**　Coordinator 只读调研剧本。

**硬门禁**　纯调研只读，禁止写入，未派发 CLI 角色时免外部 CLI 预检，跳过 `worker`。按 Review Gate 判定是否派发 `reviewer`，用户要求独立审查但按指定路由无法完成时，报告缺口，不以自查替代。

1. **按需取证。** 少量定点查证可由 Coordinator 自查；若自查开始连续追查或需要扩大调查范围，停下并交接已有线索。需要宽范围摸底、多线并行排查、读大量日志或追长调用链时，按独立问题派 `scout`（无依赖的同轮并行）。结构或流程用 [`how`](../skills/how/SKILL.md)，历史或动机用 [`why`](../skills/why/SKILL.md)，系统讲解用 [`teach`](../skills/teach/SKILL.md)。长会话或中断后接续时，先用 [`ketchup`](../skills/ketchup/SKILL.md) 恢复上下文。
2. **收口。** 围绕用户问题直接给出结论、`path:line` 等可复核证据，并列明 `未确认:` 事项。
3. **精炼。** 用 [`unslop`](../skills/unslop/SKILL.md) 去水，保留证据、权衡与待查事项。
4. **纠偏与转场。** 前提错误时指出问题和依据，必要时调整调查方向。若纠偏或落实结论需要修改仓库规则或代码，先报告结论并停下等待用户批准，获准后再转入 [Bug 修复](bug-fix.md)、[功能开发](feature.md) 等适用剧本。
