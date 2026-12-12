# OpenCollab 框架问题：复现、根因与修复

本项目在 [OpenCollab](https://github.com/RISE-X-Lab/OpenCollab) `v0.9.6`（提交 `0d041fa`）的 `docker-session` 隔离模式下运行多智能体 Team 时，定位到一个由两处运行时实现叠加导致的确定性 Bug。本文记录现象、触发条件、零 API 复现方式、源码级根因、修复补丁以及同条件修复前后的定量对照。

> **Issue 提交状态**：已完成上游 `RISE-X-Lab/OpenCollab` 全部 open / closed issue 查重（#277 / PR #279 针对的是 Duo 候选的 Bash 沙箱隔离，未涉及 Team `docker-session` 的 `/workspace` 诱饵副本与 `adopt_agent` 静默空采纳），并已正式提交至上游仓库：[RISE-X-Lab/OpenCollab#289](https://github.com/RISE-X-Lab/OpenCollab/issues/289)。完整英文 Issue 模板参考见 [docs/issue-report.md](docs/issue-report.md)。

**目录**

- [1. 问题现象与触发条件](#1-问题现象与触发条件)
- [2. 源码级根因（两处叠加）](#2-源码级根因两处叠加)
- [3. 区分框架 Bug、模型限制与自身配置](#3-区分框架-bug模型限制与自身配置)
- [4. 零 API 最小复现](#4-零-api-最小复现)
- [5. 修复方案与质量门禁](#5-修复方案与质量门禁)
- [6. 同条件修复前后定量对比（18 vs 18 次留出运行）](#6-同条件修复前后定量对比18-vs-18-次留出运行)

---

## 1. 问题现象与触发条件

- **版本与环境**：`RISE-X-Lab/OpenCollab` v0.9.6（commit `0d041fa`），Python 3.10，Docker `oc-py311-pytest:1`（`--network none`）。
- **触发条件**：通过 Python SDK 运行 `isolation: docker-session` 的多智能体 Team（`docker_isolation_provider(opts, scope="session")`），Coder 拥有 `bash` 工具。
- **实际表现**：
  - 在 12 题 Pilot 中，原版默认团队 `team_gen0` 仅有 **2/12（16.7%）** 通过（同一模型下 `single` 为 9/12，75.0%）；**8/12** 次运行中 Coder 的 `bash` 命中了 `/workspace`，**12/16（75.0%）** 次 `adopt_agent` 静默采纳了 0 字节空 diff。
  - 在 6 题 × 3 次留出测试集（18 次运行）中，`team_gen0` 仅通过 **2/18（11.1% ± 19.2%）**，子测试均值仅 **27.1%**；**16/18（88.9%）** 命中 `/workspace` 诱饵，**23/30（76.7%）** 次 `adopt_agent` 静默空采纳。
  - 完整脱敏失败轨迹见 [examples/trajectories/failure_team_gen0_decoy_workspace_book_store.json](examples/trajectories/failure_team_gen0_decoy_workspace_book_store.json)。

---

## 2. 源码级根因（两处叠加）

### 根因一：`DockerIsolationPool` 在 `/workspace` 留下可写诱饵副本

- **位置**：`opencollab/adapters/docker_isolation.py:78-88`、`opencollab/adapters/_env_docker.py:256`、`opencollab/adapters/candidate_workspace.py:544`。
- **发生了什么**：
  1. `DockerIsolationPool._create_owner()` 构造底层容器时直接调用 `DockerEnvironment(options=self._options, init_process=True)`，其默认工作目录为 `/workspace`。
  2. `_import_snapshot()` 将完整的 git 仓库快照导入 `/workspace`。
  3. 随后 `owner.pool.acquire()` 在 `/tmp/opencollab-candidate-<uuid>` 为每个 Agent 创建真正被追踪的 git worktree。
  4. 容器里于是同时存在两份一模一样的仓库：`/workspace`（可写、带 `.git`、正是独立 Docker 模式的惯用路径）与 `/tmp/opencollab-candidate-<uuid>`（框架唯一读取 diff 的路径）。
  5. 当 Coder 在 `bash` 中习惯性执行 `cd /workspace && ...` 修改代码并跑通 `pytest` 时，`file_read` / `apply_patch` / `env.get_diff()` 仍在检查 `/tmp/opencollab-candidate-<uuid>`，捕获到的 diff 为 **0 字节**。

### 根因二：`adopt_agent` 对 0 字节 diff 静默报成功

- **位置**：`opencollab/application/_scheduler_team.py:573`、`:639-658`。
- **发生了什么**：
  1. 即使 Coder 结束时 `env.get_diff()` 为空字符串，`_append_worktree_diff()` 依然向 Analyst 追加：`[Completed coder aid=X; adopt_agent can apply these changes]`。
  2. Analyst 调用 `adopt_agent(X)` 时，`apply_completed_changes()` 遇到空 patch 直接跳过（`if patch.strip():`），函数却照旧返回：`"Adopted coder aid=X. Spawn a fresh tester to verify the delivery workspace."`。
  3. Analyst 随后派 Tester 检查**一字未改的初始模板**，Tester 必然报 `FAIL`，Analyst 再重派 Coder，循环往复直到耗尽全部 25 万 token 预算。

---

## 3. 区分框架 Bug、模型限制与自身配置

| 现象 | 归因 | 依据 |
|---|---|---|
| `/workspace` 存在可写仓库副本 + `adopt_agent` 0 字节静默成功 | **框架运行时 Bug** | 零 API 确定性离线脚本 [reproductions/repro_docker_decoy_workspace.py](reproductions/repro_docker_decoy_workspace.py) 不调用任何 LLM 即可 100% 稳定复现；修复后未改提示词的 `team_gen0` 通过率直接从 **11.1% → 50.0%** |
| `phone-number` / `scale-generator` 隐藏测试持续漏掉 `area_code`、`pretty()` 等未在公测显式提及的接口 | **模型能力 / 题目规格细节限制** | `single` 与全部 Team 组均在相同子测试上失败，属于模型未补全隐式规格，非框架问题 |
| 早期 Pilot 中 `dominoes` 出现 Analyst 输出截断（[failure_team_gen0_analyst_truncation_dominoes.json](examples/trajectories/failure_team_gen0_analyst_truncation_dominoes.json)） | **模型长上下文 / 预算配比边界** | 归类为长轨迹下的单步输出上限问题，非框架崩溃 |

---

## 4. 零 API 最小复现

无需配置任何模型 API Key，只要本机有 Docker 镜像 `oc-py311-pytest:1`（或任意含 `git` + `python3` 的镜像）即可复现：

```bash
# 仅复现 docker-session 诱饵 /workspace 现象（原版 OpenCollab 0d041fa）
.venv/bin/python reproductions/repro_docker_decoy_workspace.py

# 完整离线验证两处 Bug（修复前 vs 修复后结果保存在 results/verify_before_fix.json 与 verify_after_fix.json）
.venv/bin/python reproductions/verify_fix_offline.py
```

修复前后离线探针对比（实测输出）：

| 检查项 | 原版 OpenCollab（`0d041fa`） | 修复后（`8539c2b`） |
|---|---|---|
| 容器内 `/workspace/solution.py` 是否存在 | `PRESENT`（可写，exit 0） | **`ABSENT`（写入 exit 1）** |
| 底层快照路径 | `/workspace` | `/tmp/opencollab-backing-<uuid>` |
| 0 字节完成提示 | `[Completed coder aid=1; adopt_agent can apply these changes]` | `[Completed coder aid=1; WARNING: no worktree changes were captured (0-byte diff)...]` |
| `adopt_agent(1)` 返回值 | `"Adopted coder aid=1. Spawn a fresh tester..."` | `"Coder aid=1 produced no worktree changes (0-byte diff); nothing was applied..."` |

---

## 5. 修复方案与质量门禁

- **最小补丁**：[patches/opencollab-decoy-workspace-and-empty-adopt.patch](patches/opencollab-decoy-workspace-and-empty-adopt.patch)（本地 OpenCollab 分支 `fix/docker-session-decoy-workspace-and-empty-adopt` 提交 `8539c2b`，共改 4 个文件，+58 / -2 行）：
  1. `opencollab/adapters/docker_isolation.py`：`_create_owner()` 使用私有目录 `/tmp/opencollab-backing-<uuid>` 导入快照，彻底消除 `/workspace` 诱饵副本。
  2. `opencollab/application/_scheduler_team.py`：在 `_append_worktree_diff()` 与 `adopt_agent()` 中显式识别 0 字节 diff 并给出清晰告警，不再误导 Analyst 派空验 Tester。
  3. 补齐对应单元测试 `tests/runtime/test_docker_isolation.py` 与 `tests/workflows/test_team_adoption.py`。
- **权衡分析**：私有 backing 路径仅影响 `DockerIsolationPool` 内部实现，不影响独立 `DockerEnvironment` 默认 `/workspace` 语义；对确实有意“无需修改任何文件”的极少数场景，`adopt_agent` 仍返回非异常说明文本（如需强制硬拦截，可在 `team.yaml` 开启 `delivery_gate.mode: verified`，见 [IMPROVEMENTS.md](IMPROVEMENTS.md)）。
- **质量门禁**：`ruff check` 0 错误、`lint-imports` 4/4 Clean Architecture 契约全保留、含真实 Docker 隔离的全量回归套件全部通过。

---

## 6. 同条件修复前后定量对比（18 vs 18 次留出运行）

在**完全相同的 `configs/seed` 提示词**、相同模型（`deepseek-flash`，`temperature=0.2`）、相同预算（250k tokens）与相同 6 道留出题 × 3 次重复下，仅将 OpenCollab 从 `0d041fa` 切换为 `8539c2b`：

| 指标 | 修复前 `team_gen0`（`0d041fa`） | 修复后 `team_gen0`（`8539c2b`） | 变化 |
|---|---:|---:|---:|
| 留出集 Pass@1 | 2/18（11.1% ± 19.2%） | **9/18（50.0% ± 0.0%）** | **+38.9 pp（4.5×）** |
| 配对比较（胜 : 负，精确双侧符号检验） | — | **7 : 0（p = 0.0156）** | **统计显著** |
| 隐藏测试平均通过率 | 27.1% | **87.0%** | **+59.9 pp** |
| 静默空 `adopt_agent` 比例 | 23/30（76.7%） | **0/17（0.0%）** | **完全消除** |
| 重跑翻转率 | 22.2% | **0.0%** | 3 轮全稳定 3/6 |
| 平均耗时 | 112.2 s | **92.6 s** | **-17.5%** |

详细修复记录与更多轨迹剖析另见 [docs/framework-improvement.md](docs/framework-improvement.md) 与 [docs/failure-analysis.md](docs/failure-analysis.md)。
