# 待办优化清单

本清单记录全仓体检筛出的 4 项后续优化。明确不包含以下事项：GitHub Actions CI、CLI 脱敏元数据 JSONL、`council-check` 自动预检。

| 编号 | 优先级 | 主题 | 主要涉及路径 |
| --- | --- | --- | --- |
| 1 | P1 | 对齐 `--sandbox` 与 `-c sandbox_mode=` 的只读白名单校验 | `scripts/lib/resolve_roles.py`、`tests/test_resolve_roles.py` |
| 2 | P2 | 修复 `skills/teach` 与 `skills/unslop` 的写作规范冲突 | `skills/teach/SKILL.md` |
| 3 | P2 | 统一残余英文术语 `Review Gate` 为中文 | `playbooks/*.md`、`skills/council/SKILL.md` |
| 4 | P2 | 补齐规则体积防膨胀断言、边界单测与轻微清理 | `tests/test_doc_links.py`、`tests/test_resolve_roles.py`、`tests/test_swarm_hook.py`、`scripts/lib/swarm_bootstrap_hook.py` |

## 1. [P1] 对齐 `--sandbox` 与 `-c sandbox_mode=` 的只读白名单校验

### 位置

- [scripts/lib/resolve_roles.py](scripts/lib/resolve_roles.py#L27)（`WRITE_SANDBOX_MODES`）
- [scripts/lib/resolve_roles.py](scripts/lib/resolve_roles.py#L162-L183)（`_validate_readonly_args`）
- [tests/test_resolve_roles.py](tests/test_resolve_roles.py#L387-L434)（`test_readonly_reviewer_rejects_extra_dir_and_write_flags`）

### 问题

`_validate_readonly_args` 中，`-c` / `--config` 的 `sandbox_mode` 校验已收紧为仅允许 `read-only` 的白名单（第 175–183 行）。

但长参数 `--sandbox` / `--sandbox=` 仍使用黑名单 `WRITE_SANDBOX_MODES`（第 168–174 行）。若上游新增写权限模式或传入非 `read-only` 值，黑名单会放行。

### 建议做法

- 将长参数 `--sandbox` 与 `--sandbox=` 同步改为白名单校验（值缺失或值 `!= "read-only"` 时调用 `fail`）。
- 短参数 `-s` / `-s=` / `-s<val>` 保留黑名单 `WRITE_SANDBOX_MODES`，避免误伤非 Codex 工具的 `-s` 参数。
- 在 [tests/test_resolve_roles.py](tests/test_resolve_roles.py#L387-L434) 补齐单测，覆盖 `--sandbox custom`、`--sandbox=Read-Only`、末尾孤立 `--sandbox` 被拒绝，以及 `--sandbox read-only`、`--sandbox=read-only` 和非 Codex 工具 `-s` 正常放行。

### 验收标准

- 只读 `reviewer-*` 配置中，任何非精确 `read-only` 的 `--sandbox` 或 `--sandbox=`（含缺失参数值）均被拒绝，且报错不回显原值。
- 短参数 `-s` 既有行为不变。
- `python3 -m unittest tests/test_resolve_roles.py -v` 通过。

## 2. [P2] 修复 `skills/teach` 与 `skills/unslop` 的写作规范冲突

### 位置

- [skills/teach/SKILL.md](skills/teach/SKILL.md#L16)
- 对照：[skills/unslop/SKILL.md](skills/unslop/SKILL.md#L20)（规则 `#13`）
- 对照：[skills/blast-radius/SKILL.md](skills/blast-radius/SKILL.md#L30)

### 问题

[skills/teach/SKILL.md:16](skills/teach/SKILL.md#L16) 要求“多用句号，少用逗号，用括号处理插语”。

而 [skills/unslop/SKILL.md:20](skills/unslop/SKILL.md#L20) 明确“不得只把破折号机械换成括号。用句号或逗号拆句处理插述”，[skills/blast-radius/SKILL.md:30](skills/blast-radius/SKILL.md#L30) 也要求“用句号或逗号拆开插述，不用破折号或括号替代”。同一套写作规范内部自相矛盾。

### 建议做法

将 [skills/teach/SKILL.md:16](skills/teach/SKILL.md#L16) 中“用括号处理插语”改为与 `unslop` / `blast-radius` 一致的措辞，即“用句号或逗号拆开插述，不用破折号或括号替代”。

### 验收标准

- `skills/teach/SKILL.md` 不再要求用括号处理插语，与 `skills/unslop/SKILL.md`、`skills/blast-radius/SKILL.md` 表述一致。
- `python3 -m unittest tests/test_doc_links.py -v` 通过。

## 3. [P2] 统一残余英文术语 `Review Gate` 为中文

### 位置

主规程 [rules/swarm-addon.md:30](rules/swarm-addon.md#L30) 已统一使用“独审与验收”。以下 7 个文件、共 9 处仍残余 `Review Gate`：

- [playbooks/authoring-a-skill.md:10](playbooks/authoring-a-skill.md#L10)
- [playbooks/bug-fix.md:9](playbooks/bug-fix.md#L9)
- [playbooks/feature.md:3](playbooks/feature.md#L3)
- [playbooks/feature.md:10](playbooks/feature.md#L10)
- [playbooks/investigation.md:5](playbooks/investigation.md#L5)
- [playbooks/prototype.md:3](playbooks/prototype.md#L3)
- [playbooks/refactoring.md:11](playbooks/refactoring.md#L11)
- [skills/council/SKILL.md:4](skills/council/SKILL.md#L4)
- [skills/council/SKILL.md:10](skills/council/SKILL.md#L10)

### 问题

主规程已中文化，剧本与技能仍混用 `Review Gate`，术语不统一。

### 建议做法

逐处将上述 9 处 `Review Gate` 替换为“独审与验收”，并顺读语境确保句式通顺。涉及 [skills/council/SKILL.md:4](skills/council/SKILL.md#L4) 的 frontmatter description 一并更新。

### 验收标准

- 在 `playbooks/`、`skills/`、`agents/`、`rules/`、`README.md`、`DESIGN.md` 中执行 `grep -rni "review gate"` 无命中。
- `python3 -m unittest tests/test_doc_links.py -v` 通过。

## 4. [P2] 补齐规则体积防膨胀断言、边界单测与轻微清理

### 位置

- [tests/test_doc_links.py](tests/test_doc_links.py#L49-L84)（`DocLinksTests`）
- [tests/test_resolve_roles.py](tests/test_resolve_roles.py#L387-L462)
- [tests/test_swarm_hook.py](tests/test_swarm_hook.py#L469-L478)（`test_marker_parent_symlink_is_not_followed`）
- [scripts/lib/swarm_bootstrap_hook.py](scripts/lib/swarm_bootstrap_hook.py#L199-L204)（预检异常分支）
- [scripts/lib/swarm_bootstrap_hook.py](scripts/lib/swarm_bootstrap_hook.py#L258-L267)（创建阶段目录打开竞态分支）

### 问题

- [rules/swarm-addon.md](rules/swarm-addon.md) 当前为 7660 字节，但缺少回归断言防止后续膨胀突破宿主 24KB（24576 字节）规则上限。
- [tests/test_resolve_roles.py](tests/test_resolve_roles.py#L387-L462) 尚未覆盖 `--sandbox=Workspace-Write`、`-sWorkspace-Write`、`-c sandbox_mode=Read-Only` 与无 `=` 的 `-c sandbox_mode` 边界用例。
- [tests/test_swarm_hook.py:469-478](tests/test_swarm_hook.py#L469-L478) 仅测了 `scratch` 为符号链接，未覆盖 `scratch` 为普通文件及创建阶段 `O_DIRECTORY | O_NOFOLLOW` 的 `ELOOP` / `ENOTDIR` 竞态分支。
- [scripts/lib/swarm_bootstrap_hook.py:201-204](scripts/lib/swarm_bootstrap_hook.py#L201-L204) 中 `except FileNotFoundError` 与 `except (OSError, ValueError)` 处理完全相同（均设 `marker_stat = None`），存在冗余分支。

### 建议做法

- 在 [tests/test_doc_links.py](tests/test_doc_links.py#L49-L84) 新增断言，校验 `rules/swarm-addon.md` 字节数 `<= 24576`。
- 在 [tests/test_resolve_roles.py](tests/test_resolve_roles.py#L387-L462) 补齐 `--sandbox=Workspace-Write`、`-sWorkspace-Write`、`-c sandbox_mode=Read-Only` 与无 `=` 的 `-c sandbox_mode` 边界单测。
- 在 [tests/test_swarm_hook.py](tests/test_swarm_hook.py#L469-L478) 附近补齐 `scratch` 为普通文件及创建阶段 `O_DIRECTORY | O_NOFOLLOW` 竞态（`ELOOP` / `ENOTDIR`）分支单测。
- 将 [scripts/lib/swarm_bootstrap_hook.py:201-204](scripts/lib/swarm_bootstrap_hook.py#L201-L204) 的两个异常分支合并为单个 `except (OSError, ValueError):`（`FileNotFoundError` 是 `OSError` 子类）。

### 验收标准

- `python3 -m unittest tests/test_doc_links.py tests/test_resolve_roles.py tests/test_swarm_hook.py -v` 全部通过。
- `rules/swarm-addon.md` 体积断言生效，且 [scripts/lib/swarm_bootstrap_hook.py](scripts/lib/swarm_bootstrap_hook.py#L199-L204) 不再存在重复异常处理分支。
