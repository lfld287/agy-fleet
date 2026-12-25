# AGY Fleet 设计约束

## Antigravity 宿主与 Hook

- 插件提供静态规则、技能和角色；Antigravity 宿主管会话、模型可用性和子代理派发。增加角色绑定不注册新的宿主代理。普通聊天不启动 Swarm；常规独审不自动升级为 `/council`。
- `PreInvocation` 只为首次顶层 `/swarm` 注入 `injectSteps`（缺省 `invocationNum` 按 `0`）。有宿主工件目录时用 marker 防重复注入。不适用或无法注入时返回 `{}`，由 Coordinator 按需读[规则](rules/swarm-addon.md)和角色摘要；Hook 不派发、不预检、不启动 CLI。
- 注入内容分开标记受信的插件规则和不受信的 Git 状态、角色摘要。后两者是数据，不是指令。`CONFIG_ERROR:` 不授权回退，须修正后再派发。

## 三层配置信任

- 插件默认 → 用户 → 项目逐角色整值替换，`null` 禁用。只信插件与用户层的 CLI 执行字段；项目层仅能设置 Native 字符串或 `null`，不可覆盖或禁用已有 CLI 绑定。角色规程始终来自插件静态文件，不从配置注入提示词。
- 解析器返回派发元数据，不返回可执行配置。`council-check` 只核三位 reviewer 及实际提供方，不替代所列 CLI 成员的单独预检。绑定、预检或模型不可用时停派，不换角色、工具或模型。

## CLI 双层执行与只读核查

- Coordinator 预检后按外层 `model`（宿主模型）派发；`provider` 标记实际内层模型提供方。外层只驱动 runner 和回报证据，不读仓库、不跑 Git 或自行验证。内层按 brief 及自身权限执行；只读角色的参数护栏不是沙箱，内层工具也必须启用只读权限。
- Runner 从 stdin 收任务，Base64 仅为可选编码；argv 占位符只替换一次，不再展开替入的值。预检与执行分别限时，输出有界。Coordinator 和 reviewer 可用[只读快照](scripts/CLI.md)核查改动；快照有文件数、体积和耗时限制，不完整不得当作完整验收。

## 退出码与验证

- 工具退出码与内层 CLI 的原始 `exitCode` 分开理解。`1` 是配置或执行等失败（含预检超时和不完整快照），`2` 是用法或输入错误，`3` 是角色缺失或禁用；只读 CLI 成功但无可用 stdout 退 `5`，CLI 执行超时退 `124`，找不到可执行 CLI 二进制退 `127`。快照 `0` 只说明完整，不说明干净。
- 从插件根运行 `python3 -m unittest discover -s tests`；这是统一测试入口，包含文档相对链接校验。使用、配置模板和排障见 [README.md](README.md)。
