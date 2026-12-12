# oc-rsi-team：在 OpenCollab 上设计的递归自我改进多智能体编码团队

本项目在 [OpenCollab](https://github.com/RISE-X-Lab/OpenCollab)（`v0.9.6`）上将默认三角色编码团队（Analyst / Coder / Tester）拆解为可独立演化的模块化配置，并引入基于 [GEPA](https://github.com/gepa-ai/gepa)（`gepa==0.1.4`）的递归自我改进（RSI）外环 `Improver`；在 [Aider-AI/polyglot-benchmark](https://github.com/Aider-AI/polyglot-benchmark) 的 Python 练习集上与单智能体基线（`single`）及默认团队（`team_gen0`）做了受控对比，并做了 `target_only` vs `self_ref` 的自指消融。实验过程中定位、零 API 复现并修复了 OpenCollab `docker-session` 模式下的双重运行时 Bug，进一步在框架内核原生实现了 **Verified Delivery Gate（交付验真门控协议）**。

- 核心实现：模块化配置编译与校验在 [src/oc_rsi/config_compiler.py](src/oc_rsi/config_compiler.py)，GEPA 反思演化适配器在 [src/oc_rsi/gepa_rsi.py](src/oc_rsi/gepa_rsi.py)，初始与演化后的团队配置在 [configs/seed/](configs/seed/)、[configs/evolved_target_only/](configs/evolved_target_only/) 与 [configs/evolved_self_ref/](configs/evolved_self_ref/)
- 框架问题（零 API 复现、源码根因、补丁与修复前后对比）：[ISSUES.md](ISSUES.md)（上游英文 Issue 模板草稿见 [docs/issue-report.md](docs/issue-report.md)）
- 框架扩展（Verified Delivery Gate 运行时门控协议、对抗验证与实测）：[IMPROVEMENTS.md](IMPROVEMENTS.md)（英文技术说明见 [docs/verified-delivery-gate.md](docs/verified-delivery-gate.md)）

**目录**

- [实验流程总览](#实验流程总览)
- [1. 结论先说](#1-结论先说)
- [2. 方法设计：模块化 Team + GEPA RSI 外环](#2-方法设计模块化-team--gepa-rsi-外环)
  - [2.1 设计思路：为什么这样设计](#21-设计思路为什么这样设计)
  - [2.2 角色、权限与配置拆解](#22-角色权限与配置拆解)
  - [2.3 整体架构图](#23-整体架构图)
  - [2.4 GEPA 反思演化与防过拟合门控](#24-gepa-反思演化与防过拟合门控)
  - [2.5 每部分在代码里的位置](#25-每部分在代码里的位置)
  - [2.6 两个真实的轨迹案例：`book-store` 与 `connect`](#26-两个真实的轨迹案例book-store-与-connect)
  - [2.7 每个设计为什么这样做](#27-每个设计为什么这样做)
- [3. 实验设置](#3-实验设置)
  - [3.1 公平性与控制变量](#31-公平性与控制变量)
  - [3.2 数据集：训练集与留出测试集](#32-数据集训练集与留出测试集)
  - [3.3 指标与配对检验](#33-指标与配对检验)
- [4. 结果](#4-结果)
  - [4.1 预检与 12 题 Pilot 筛选](#41-预检与-12-题-pilot-筛选)
  - [4.2 训练集 3 轮 GEPA RSI 演化消融（`target_only` vs `self_ref`）](#42-训练集-3-轮-gepa-rsi-演化消融target_only-vs-self_ref)
  - [4.3 留出测试集主结果（6 题 × 3 次 × 5 组 = 90 次干净运行）](#43-留出测试集主结果6-题--3-次--5-组--90-次干净运行)
  - [4.4 逐题通过数、逐遍稳定性与配对比较](#44-逐题通过数逐遍稳定性与配对比较)
  - [4.5 结论分析与重跑翻转率](#45-结论分析与重跑翻转率)
- [5. 框架问题与改进（详见两个单独的文件）](#5-框架问题与改进详见两个单独的文件)
- [6. 如何运行](#6-如何运行)
  - [6.1 准备](#61-准备)
  - [6.2 运行一次实验](#62-运行一次实验)
  - [6.3 批量运行、演化和分析](#63-批量运行演化和分析)
  - [6.4 复现框架问题与对抗验证（不需要模型 API）](#64-复现框架问题与对抗验证不需要模型-api)
  - [6.5 离线测试](#65-离线测试)
- [7. 目录结构](#7-目录结构)
- [8. 局限和说明](#8-局限和说明)

---

## 实验流程总览

整个实验分五步：

1. **模块化拆解与设计**：把 OpenCollab 默认三角色 Team 拆解成 5 个可独立编辑与校验的文件（`analyst.md`、`coder.md`、`tester.md`、`team_meta.yaml`、`improver.md`），并接入 `gepa.optimize()` 构建外环反思演化器（第 2 节）。
2. **Pilot 摸底与定位框架 Bug**：先在 12 道 Polyglot Python 题上跑 1 遍 `single` 与 `team_gen0`（24 次运行），发现 `team_gen0` 通过率骤降至 16.7%，经轨迹取证定位到 OpenCollab `docker-session` 的两处叠加运行时 Bug（第 4.1 节与 [ISSUES.md](ISSUES.md)）。
3. **双路 RSI 演化消融**：只在 6 道**训练集**题目上跑 3 轮 GEPA 演化，对比锁定 `improver.md` 的 `target_only` 与允许自修改 `improver.md` 的 `self_ref`（第 4.2 节）。
4. **留出测试集受控评测**：在从未参与任何设计的 6 道**留出测试题**上，每组独立重复 3 次，同条件比较 `single`、`team_gen0`（修复前）、`team_gen0`（修复后）、`rsi_target_only` 与 `rsi_self_ref`（共 90 次干净运行，0 条未处理报错，第 4.3–4.5 节）。
5. **框架修复与原生协议扩展**：提交最小作用域补丁修复两处 Bug（让未改提示词的 `team_gen0` 从 11.1% 升至 50.0%），并进一步实现 **Verified Delivery Gate** 运行时门控协议，完成零 API 四场景对抗测试、6 题真实 LLM 实测与 36 次单变量 A/B 对照（第 5 节与 [IMPROVEMENTS.md](IMPROVEMENTS.md)）。

---

## 1. 结论先说

> [!NOTE]
> 核心结论以未参与任何演化或调优的 **6 道留出测试题 × 3 次独立重复（共 90 次主实验运行 + 42 次门控验证运行）** 为准。由于题数有限（18 对/组），文中同时报告 95% Wilson 置信区间与精确双侧符号检验 p 值，区分“统计显著的改善”与“样本量尚不足以显著的趋势”。

1. **框架 Bug 是默认 Team 崩盘的主因（显著，p = 0.0156）**：
   - 原版 OpenCollab（`0d041fa`）在 `docker-session` 模式下保留了可写的 `/workspace` 诱饵仓库，且 `adopt_agent` 对 0 字节 diff 静默报成功，导致未修改的 `team_gen0` 留出集通过率只有 **2/18（11.1%）**，静默空采纳高达 **23/30（76.7%）**。
   - 应用最小修复补丁（`8539c2b`）后，**提示词一字未改**的 `team_gen0` 留出集 Pass@1 立刻恢复到 **9/18（50.0% ± 0.0%）**，配对 **7 胜 0 负（p = 0.0156）**，隐藏测试均值从 27.0% 升至 **87.0%**，静默空采纳降为 **0/17（0.0%）**，重跑翻转率降为 **0.0%**。
2. **GEPA 轨迹驱动 RSI 的效果与自指消融**：
   - 在**未修框架**的 `0d041fa` 上，`Improver` 仅通过阅读失败轨迹就自动发现了工作区路径错位与工具缺失（为 Coder 增加 `file_write` 与 `git_diff`，在提示词中强化 `pwd` 校验与交接规范），使 `rsi_target_only` 在留出集上达到 **11/18（61.1%）**（对修复前 `team_gen0` **9 胜 0 负，p = 0.0039**），`rsi_self_ref` 达到 **10/18（55.6%，8 胜 0 负，p = 0.0078）**，二者均彻底消除了静默空采纳（0/16 与 0/17）。
   - 在留出集最难的图搜索题 `connect` 上，`single` 和 `team_gen0`（含修复后）均为 **0/3**，而 `rsi_target_only` 通过 **2/3**、`rsi_self_ref` 通过 **1/3**。
   - **必须如实说明**：`rsi_target_only`（11/18）对 `single`（10/18）的配对结果是 **2 胜 1 负（p = 1.000）**，对修复后 `team_gen0`（9/18）是 **2 胜 0 负（p = 0.500）**，`rsi_target_only` 对 `rsi_self_ref`（10/18）是 **2 胜 1 负（p = 1.000）**，在 6 题 × 3 次规模下均**未达到统计显著**。此外，`self_ref` 在第 3 轮修改自身 `improver.md` 后出现明显退化（训练集跌至 1/6），被 GEPA 门控自动拒绝，最终未超过 `target_only`。
3. **成本权衡**：
   - `single` 平均仅消耗 **7.2 万 token / 15.9 s**（中位数 2.7 万 token）；`rsi_target_only` 平均消耗 **17.2 万 token / 77.2 s**（约为 `single` 的 2.4 倍 token、4.9 倍耗时）。在简单单文件题上多智能体并不划算，增益集中在需要多轮排错与独立边界检查的难题上。
4. **原生运行时协议扩展：Verified Delivery Gate（[IMPROVEMENTS.md](IMPROVEMENTS.md)）**：
   - 针对多智能体“信任自述”和“先采纳后验尸”问题，在 OpenCollab 内核实现 `delivery_gate`（SHA-256 存证 + 隔离候选快照预验真 + 凭证绑定原子交付），通过 OpenCollab 全部 4 项 `lint-imports` 架构契约与 65/65 回归测试。
   - 零 API 四场景对抗测试中，将主交付区被污染次数从原版的 **3/4 降至 0/4（100% 硬拦截）**。
   - 6 题真实 LLM 实测中，交付精度达到 **100.0%（2/2，0 次坏代码落盘）**，并在 `book-store` 实战中当场拦下 Analyst 对已判 `FAIL` 候选的强行合入；同提示词 36 次 A/B 对照中，`mode: verified` 较 `mode: off` 为 **5/18 vs 3/18（配对 3:1，p = 0.625）**，但也在 25 万紧预算下暴露了 Fail-Closed 牺牲召回率的明确权衡。

---

## 2. 方法设计：模块化 Team + GEPA RSI 外环

### 2.1 设计思路：为什么这样设计

多智能体编码团队的协作配置（角色提示词、工具权限、交接约束）通常靠人工拍脑袋写死，一旦换任务或遇上运行时边界情况，就会出现系统性协作失效（例如 Coder 改错路径、Tester 敷衍验收、Analyst 过早合入未验证代码）。

本项目围绕两条思路设计：

1. **内环（执行层）角色隔离**：保持 OpenCollab 的 `Analyst`（规划与采纳）、`Coder`（独立 Docker worktree 实现）、`Tester`（独立 Docker worktree 验证）三角色分工，让实现与验收彼此隔离，避免单智能体自我橡皮图章。
2. **外环（演化层）轨迹驱动的受控 RSI**：
   - 将整套 Team 配置拆成纯文本模块化组件，由外环 `Improver` 读取脱敏协作轨迹（每个角色的 diff 字节数、工具调用频次、bash 样本、交接返回值、Tester 裁决）与隐藏测试的**错误类型摘要**（仅失败用例名和异常类，绝不泄露隐藏测试源码），提出有针对性的修改提案。
   - 复用开源反思进化库 `gepa==0.1.4` 的 `gepa.optimize()`（Pareto 候选选择 + `MaxCandidateProposalsStopper`），并在评估前叠加三道硬校验：**schema 校验、工具白名单边界、防硬编码/防泄露检查**，只在训练集综合得分提升时保留新候选。
   - 通过开关 `allow_self_edit` 严格区分 `target_only`（只改执行团队）和 `self_ref`（允许 `Improver` 根据历史接受/回滚元反馈改写自己的 `improver.md`），检验“自指改进”是否真的优于固定元策略。

### 2.2 角色、权限与配置拆解

**模块化组件（均在 `configs/seed/` 下，由 `config_compiler.py` 编译为 OpenCollab `team.yaml`）：**

| 组件文件 | 对应角色 / 作用 | `target_only` 可改？ | `self_ref` 可改？ |
|---|---|---|---|
| `prompts/analyst.md` | 入口调度与交接规范 | 是 | 是 |
| `prompts/coder.md` | 隔离实现与公测自检规范 | 是 | 是 |
| `prompts/tester.md` | 独立验真与严格 `PASS`/`FAIL` 格式 | 是 | 是 |
| `team_meta.yaml` | 拓扑、隔离模式、允许的工具白名单 | 是（受安全边界约束） | 是（受安全边界约束） |
| `prompts/improver.md` | 外环元反思提示词（诊断失败模式并产出 JSON 提案） | **锁定只读** | **允许自修改** |

**内环三角色初始权限与隔离（`configs/seed/team_meta.yaml`）：**

| 角色 | 隔离方式 | 初始工具集 | 演化后新增工具 | 职责 |
|---|---|---|---|---|
| `analyst` | `shared`（交付工作区） | `adopt_agent`, `file_read`, `grep`, `spawn_agent` | `target_only` 增加 `ask_user`（headless 下无影响） | 拆解任务、派发 Coder/Tester、采纳 diff |
| `coder` | `docker-session`（独立 worktree） | `apply_patch`, `bash`, `file_read`, `grep` | 两路演化均自动增加 `file_write`, `git_diff` | 在隔离副本中编码并跑通公测 |
| `tester` | `docker-session`（独立 worktree） | `bash`, `file_read`, `git_diff`, `grep` | 不变 | 独立复测公测与边界用例，首行返回 `PASS`/`FAIL` |

### 2.3 整体架构图

```
                        Polyglot Python 题目（TASK.md + 起始代码 + 公开冒烟测试）
                                               │
  ┌────────────────────────────────────────────▼────────────────────────────────────────────┐
  │ 外环：GEPA 递归自我改进（src/oc_rsi/gepa_rsi.py + evolution.py，仅在 6 道训练题上运行）      │
  │                                                                                         │
  │   ① 评估当前候选（Pareto 选父代）──► ② 脱敏轨迹摘要（trace_analyzer.py）                    │
  │            ▲                                   │  worktree diff / bash 样本 / handoffs  │
  │            │ 仅得分提升才保留                   ▼                                        │
  │   ④ 硬校验门控（config_compiler.py）◄── ③ Improver 角色（prompts/improver.md）           │
  │      • team.yaml schema 校验                • target_only：只改 team 组件                │
  │      • 工具白名单与角色隔离边界              • self_ref：额外允许改写 improver.md          │
  │      • 禁止出现训练题名/隐藏测试关键词                                                     │
  └────────────────────────────────────────────┬────────────────────────────────────────────┘
                                               │ 编译生成 team.yaml
  ┌────────────────────────────────────────────▼────────────────────────────────────────────┐
  │ 内环：OpenCollab 三角色 Team（单题预算 250k tokens，Docker 无网容器 oc-py311-pytest:1）    │
  │                                                                                         │
  │   ┌──────────────────────┐                                                              │
  │   │ Analyst (shared)     │ 读 TASK.md 与初始代码，只负责调度与采纳，不直接改源码            │
  │   └───┬──────────────┬───┘                                                              │
  │       │ spawn        │ spawn                                                            │
  │       ▼              ▼                                                                  │
  │   ┌────────────┐  ┌────────────┐                                                        │
  │   │ Coder      │  │ Tester     │  各自在隔离 worktree 中运行；开启 Verified Delivery      │
  │   │ (worktree) │  │ (worktree) │  Gate 时，Tester 直接在 Coder 的隔离候选快照上预验真       │
  │   └─────┬──────┘  └─────┬──────┘                                                        │
  │         │ git diff       │ 首行 PASS / FAIL                                              │
  │         └──────► Analyst 调用 adopt_agent 写回交付工作区 ◄────────────────────────────────┘
  └────────────────────────────────────────────┬────────────────────────────────────────────┘
                                               │
                                               ▼
                         外部独立评测（benchmark.py）：挂载隐藏测试运行 pytest，产出分数
```

### 2.4 GEPA 反思演化与防过拟合门控

- **复用的上游机制**：直接使用 `gepa.optimize()`（`GEPAAdapter`、`candidate_selection_strategy="pareto"`、`MaxCandidateProposalsStopper`、`InstructionProposalSignature.output_extractor`），将本项目的 `Improver` 封装为自定义 `ProposalFn`。
- **复合打分函数（`src/oc_rsi/gepa_rsi.py:compute_composite_score`）**：在训练集上综合隐藏测试子测试通过率、整题通过奖励、防篡改公测罚分与 token 效率惩罚，避免把所有 0/1 未通过的题都压成同一个 0 分梯度。
- **反过拟合与安全门控（`src/oc_rsi/config_compiler.py:validate_candidate`）**：
  - 禁止修改 `entry`、`isolation` 和拓扑安全边界，禁止给 `analyst` 赋写文件/bash 工具、禁止给 `tester` 赋写文件工具；
  - 禁止提案正文中出现任何训练集题名或题目专有标识符（例如 `target_only` 第 3 轮提案中提到了训练题名，被门控当场拦截并回滚）；
  - 每次候选改动只有经过编译、校验且训练集分数高于父代才进入 Pareto 池。

### 2.5 每部分在代码里的位置

| 模块 | 代码路径 | 做什么 |
|---|---|---|
| 基准与隐藏测试判分 | [src/oc_rsi/benchmark.py](src/oc_rsi/benchmark.py) | 加载 Polyglot 题目、拆分公测/隐藏测试、在无网 Docker 中运行隐藏测试并检测公测篡改 |
| 模块化配置编译与校验 | [src/oc_rsi/config_compiler.py](src/oc_rsi/config_compiler.py) | 读取 5 文件候选、校验 schema/工具边界/防硬编码、编译输出 `team.yaml` |
| 单次运行封装 | [src/oc_rsi/runner.py](src/oc_rsi/runner.py) | 调用 OpenCollab Python SDK 运行 `single` 或 `team`，记录原始轨迹并导出统一 JSONL 行 |
| 轨迹取证摘要器 | [src/oc_rsi/trace_analyzer.py](src/oc_rsi/trace_analyzer.py) | 从 OpenCollab 事件流提取 `worktree_changes`、`coder_bash_samples`、`handoffs`、`tester_verdicts` |
| GEPA 适配器与 Improver | [src/oc_rsi/gepa_rsi.py](src/oc_rsi/gepa_rsi.py) | 实现 `GEPAAdapter`、`ProposalFn`、复合打分、元反馈拼装与 JSON 提案抽取 |
| 演化主入口 | [src/oc_rsi/evolution.py](src/oc_rsi/evolution.py) | 驱动 `target_only` 与 `self_ref` 双路 3 轮演化并保存 `best_candidate` 与提案日志 |
| 实验 CLI 与离线分析 | [scripts/run_experiment.py](scripts/run_experiment.py)、[scripts/analyze_results.py](scripts/analyze_results.py) | 命令行调度（默认 dry-run，`--execute` 实跑，支持断点续跑）与零 API 汇总统计 |

### 2.6 两个真实的轨迹案例：`book-store` 与 `connect`

**案例一：`book-store` —— 同题对照，看懂框架 Bug 与演化/修复的效果**

| 组别 | 轨迹文件 | 发生了什么 | 结果 |
|---|---|---|---|
| `team_gen0`（修复前） | [failure_team_gen0_decoy_workspace_book_store.json](examples/trajectories/failure_team_gen0_decoy_workspace_book_store.json) | Coder 跑 `cd /workspace` 改了诱饵副本，被追踪 worktree diff 为 0 字节；`adopt_agent(aid=3)` 仍返回“已采纳”；Tester 测初始空壳连报 2 次 FAIL，24.6 万 token 耗尽 | 0/20（失败） |
| `rsi_target_only`（未修框架） | [success_rsi_target_only_book_store.json](examples/trajectories/success_rsi_target_only_book_store.json) | 演化后的 Coder 使用 `file_write` + `pwd` 校验，避开 `/workspace` 诱饵，成功捕获 diff 并通过独立 Tester 验证 | **20/20（通过，69.3 s）** |
| `team_gen0`（修复后） | [success_after_fix_team_gen0_book_store.json](examples/trajectories/success_after_fix_team_gen0_book_store.json) | 提示词与原版逐字相同；由于框架移除了 `/workspace` 诱饵，Coder 直接在隔离 worktree 内完成实现并被正常采纳 | **20/20（通过）** |
| `verified_gate_team`（门控实战） | [verified_gate_live_blocked_book_store.json](examples/trajectories/verified_gate_live_blocked_book_store.json) | 隔离 Tester 判初版 `FAIL`；Analyst 试图强行 `adopt_agent(aid=1)`，运行时抛出 `delivery_gate_blocked` 硬拦截，主工作区 0 污染 | 拦截坏提交（0 污染） |

**案例二：`connect` —— 多智能体超越单智能体的难题**

`connect` 要求在六边形棋盘（Hex）上判断 `O`（上下连通）与 `X`（左右连通）胜者，极易在六邻居偏移方向和空格剥离坐标上出错。留出集 3 次重复中，`single` 全部 0/3 失败；而在 [success_rsi_self_ref_connect_r2.json](examples/trajectories/success_rsi_self_ref_connect_r2.json) 中，独立 Tester 构造了斜向连通与非对称棋盘边界用例抓出了 Coder 初版的邻接错误，反馈后重派 Coder 修正，最终 **10/10 全部通过**。

### 2.7 每个设计为什么这样做

| 设计 | 解决的问题 | 好处 | 代价 |
|---|---|---|---|
| 将 Team 拆成 5 个纯文本组件再编译校验 | 直接让模型整份重写 `team.yaml` 容易破坏字段或越权加工具 | 演化粒度清晰，可精确锁定 `improver.md` 做自指消融 | 需要维护编译器与白名单校验规则 |
| 复用 `gepa==0.1.4` 作为外环调度 | 避免手写脆弱的贪心循环，保留 Pareto 候选择优与退化回滚 | 机制透明可复现，第 3 轮退化候选自动被拒绝 | 需编写自定义 `GEPAAdapter` 与 `ProposalFn` |
| Improver 只看隐藏测试的失败名与错误类，不看源码 | 直接喂隐藏测试源码会导致提示词过拟合或背题 | 防止测试泄露，泛化到 6 道留出题 | 当题目存在隐式接口未写入 `TASK.md` 时，Improver 无法得知缺失接口 |
| 发现框架 Bug 后同时保留“原版上 RSI”与“修复后同条件重跑”两条证据线 | 仅修提示词掩盖了框架 Bug，仅修框架看不到演化能力 | 清晰剥离“框架修复贡献（+38.9 pp）”与“演化本身贡献（+11.1 pp）” | 额外增加 18 次留出重跑与 42 次门控实测 |

---

## 3. 实验设置

### 3.1 公平性与控制变量

所有主实验与补测均严格锁定以下变量：

- **同一模型与采样参数**：全部使用 `deepseek-flash`，`temperature=0.2`；
- **同一预算上限**：单题总预算 `250,000` tokens（含所有角色合计）；
- **同一隔离与评测环境**：Docker 镜像 `oc-py311-pytest:1`，`--network none`、1 vCPU、768 MiB RAM，串行并发 `1`；
- **严防隐藏测试泄露**：容器工作区内仅提供 `TASK.md`、起始代码与 2 条公开冒烟测试（`test_<name>_public.py`）；完整隐藏测试由宿主机在运行结束后另起干净容器判分，并校验公测文件 SHA-256 未被篡改；
- **框架版本标注清晰**：`single`、`team_gen0`（修复前）、`rsi_target_only`、`rsi_self_ref` 均跑在原版 OpenCollab `0d041fa` 上；修复前后对照的 `team_gen0`（修复后）跑在 `8539c2b` 上；门控实验跑在 `2fde11a` 上。

### 3.2 数据集：训练集与留出测试集

题目全部取自公开仓库 [Aider-AI/polyglot-benchmark](https://github.com/Aider-AI/polyglot-benchmark) 的 Python `exercises/practice` 目录，先经 12 题预检（[results/preflight.json](results/preflight.json)）确认参考环境与公测/隐藏测试拆分无误，再在演化前固定对半划分：

| 划分 | 题数 | 题目列表 | 用途 |
|---|---:|---|---|
| **训练集（Train）** | 6 | `sgf-parsing`, `wordy`, `variable-length-quantity`, `dominoes`, `rest-api`, `go-counting` | 仅用于 3 轮 GEPA RSI 演化与诊断 |
| **留出测试集（Held-out）** | 6 | `phone-number`, `affine-cipher`, `book-store`, `scale-generator`, `grep`, `connect` | **完全未参与任何演化或调优**，每题每组独立跑 3 次 |

### 3.3 指标与配对检验

- **Pass@1（整题通过率）**：代码通过该题全部隐藏测试且未篡改公开测试文件的运行比例；同时报告 3 轮独立重复的均值 ± 标准差与 95% Wilson 置信区间。
- **隐藏测试平均通过率（Subtest Mean）**：每次运行通过隐藏子测试的比例再取平均，用来观察“未全过时差了多少条”。
- **静默空 `adopt_agent`**：Coder worktree diff 为 0 字节却被 `adopt_agent` 报告采纳成功的比例。
- **配对比较（精确双侧符号检验）**：把同一道题、同一次重复（`rep=1,2,3`）上两个方法的结果配成一对（共 18 对），只看“一方过、另一方没过”的对数 `a : b`，按二项分布计算精确双侧 p 值（通常以 `p < 0.05` 为显著）。
- **重跑翻转率**：任取同一组内两轮重复（1-2、1-3、2-3），计算同题结果翻转的比例并取平均，用于衡量单次实验的随机波动幅度。

---

## 4. 结果

### 4.1 预检与 12 题 Pilot 筛选

全部 12 题通过预检（[results/preflight.json](results/preflight.json)）。在原版 OpenCollab `0d041fa` 上运行 1 遍 12 题 Pilot（台账：[results/pilot.jsonl](results/pilot.jsonl)，共 24 次运行）：

| 组别 | 运行数 | 通过数（Pass@1） | 隐藏测试均值 | 平均 token | 平均耗时 | 命中 `/workspace` 诱饵 | 静默空 `adopt_agent` |
|---|---:|---:|---:|---:|---:|---:|---:|
| `single` | 12 | 9/12（75.0%） | 92.3% | 3.6 万 | 11.8 s | 0 | 0/0 |
| `team_gen0` | 12 | 2/12（16.7%） | 25.5% | 16.0 万 | 84.0 s | **8/12** | **12/16（75.0%）** |

Pilot 直接暴露了 `team_gen0` 的异常崩盘：8/12 次运行中 Coder 的 `bash` 命中了 `/workspace`，促使我们追查源码并确认了 [ISSUES.md](ISSUES.md) 中的框架 Bug。

### 4.2 训练集 3 轮 GEPA RSI 演化消融（`target_only` vs `self_ref`）

两路演化均从同一份 `configs/seed` 出发（初始训练集复合得分 `0.3564`，通过 2/6 题），各运行 3 轮（完整提案与日志在 [results/evolution/](results/evolution/)）：

| 演化模式 | `improver.md` 状态 | 接受候选的训练集得分序列（复合分 / 通过题数） | 最优候选索引 | 关键观察 |
|---|---|---|---|---|
| `target_only` | **锁定只读** | `0.3564 (2/6)` → `0.4601 (2/6)` → **`0.7121 (4/6)`** | `best_idx = 2` | 自动为 Coder 增加 `file_write`/`git_diff` 并规避 `/workspace`；Round 3 提案含训练题名，被防硬编码门控拦截回滚 |
| `self_ref` | **允许自修改** | `0.3564 (2/6)` → **`0.6667 (4/6)`** → `0.5000 (3/6)` | `best_idx = 1` | 3 轮均真实改写 `improver.md`，攻克了 `single` 失败的 `go-counting`（11/11）与 `sgf-parsing`（23/23）；Round 3 产出退化候选（`0.1897`, 1/6），被 GEPA 门控自动拒绝 |

### 4.3 留出测试集主结果（6 题 × 3 次 × 5 组 = 90 次干净运行）

台账：[results/heldout.jsonl](results/heldout.jsonl)（72 次）与 [results/after_fix_team_gen0.jsonl](results/after_fix_team_gen0.jsonl)（18 次），全部 90 次运行 **0 条未处理报错**。

| 实验组 | OpenCollab 版本 | 解决（Pass@1） | 3 轮均值 ± SD | 95% CI | 隐藏测试均值 | 平均 token | token 中位数 | 平均耗时 | 静默空 `adopt_agent` |
|---|---|---:|---:|---|---:|---:|---:|---:|---:|
| `single`（单智能体基线） | `0d041fa` | 10/18（55.6%） | 55.6% ± 9.6% | 34%–75% | **91.1%** | **7.2 万** | **2.7 万** | **15.9 s** | 0/0 |
| `team_gen0`（默认团队，**修复前**） | `0d041fa` | 2/18（11.1%） | 11.1% ± 19.2% | 3%–33% | 27.0% | 20.5 万 | 23.6 万 | 112.2 s | **23/30（76.7%）** |
| `team_gen0`（默认团队，**修复后**） | `8539c2b` | **9/18（50.0%）** | **50.0% ± 0.0%** | 29%–71% | 87.0% | 19.5 万 | 19.4 万 | 92.6 s | **0/17（0.0%）** |
| **`rsi_target_only`**（GEPA 3 轮） | `0d041fa` | **11/18（61.1%）** | **61.1% ± 9.6%** | 39%–80% | 84.6% | 17.2 万 | 15.9 万 | 77.2 s | **0/16（0.0%）** |
| `rsi_self_ref`（GEPA 3 轮自指） | `0d041fa` | 10/18（55.6%） | 55.6% ± 9.6% | 34%–75% | 85.3% | 17.6 万 | 18.6 万 | 90.8 s | **0/17（0.0%）** |

### 4.4 逐题通过数、逐遍稳定性与配对比较

**逐题通过数（每题 3 次独立重复）：**

| 题目 | `single` | `team_gen0`（修复前） | `team_gen0`（修复后） | `rsi_target_only` | `rsi_self_ref` |
|---|---:|---:|---:|---:|---:|
| `affine-cipher` | 3/3 | 1/3 | **3/3** | **3/3** | **3/3** |
| `book-store` | 3/3 | 0/3 | **3/3** | **3/3** | **3/3** |
| `grep` | 3/3 | 1/3 | **3/3** | **3/3** | **3/3** |
| `connect` | 0/3 | 0/3 | 0/3 *(子测 6/10, 9/10, 9/10)* | **2/3** | **1/3** |
| `scale-generator` | **1/3** | 0/3 | 0/3 *(子测 16/17, 12/17, 0/17)* | 0/3 | 0/3 |
| `phone-number` | 0/3 | 0/3 | 0/3 *(子测 18/21, 19/21, 18/21)* | 0/3 | 0/3 |
| **合计** | **10/18 (55.6%)** | **2/18 (11.1%)** | **9/18 (50.0%)** | **11/18 (61.1%)** | **10/18 (55.6%)** |

**三遍独立重复分开看（每格为 6 题中做对的题数）：**

| 实验组 | 第 1 遍 | 第 2 遍 | 第 3 遍 | 重跑翻转率 |
|---|---:|---:|---:|---:|
| `single` | 4 | 3 | 3 | 11.1% |
| `team_gen0`（修复前） | 2 | 0 | 0 | 22.2% |
| `team_gen0`（修复后） | 3 | 3 | 3 | **0.0%** |
| `rsi_target_only` | 4 | 3 | 4 | 11.1% |
| `rsi_self_ref` | 3 | 4 | 3 | 11.1% |

**关键配对比较（18 对，精确双侧符号检验）：**

| 对比组合 | Pass@1 胜 : 负 | 符号检验 p 值 | 隐藏测试通过率 升 : 降 | 解读 |
|---|---:|---:|---:|---|
| `team_gen0`（修复后） vs `team_gen0`（修复前） | **7 : 0** | **0.0156** | **13 : 1**（p = 0.0018） | 框架修复带来统计显著的恢复 |
| `rsi_target_only` vs `team_gen0`（修复前） | **9 : 0** | **0.0039** | **12 : 1**（p = 0.0034） | RSI 显著超越原版默认 Team |
| `rsi_self_ref` vs `team_gen0`（修复前） | **8 : 0** | **0.0078** | **13 : 1**（p = 0.0018） | 自指 RSI 同样显著超越原版默认 Team |
| `rsi_target_only` vs `team_gen0`（修复后） | 2 : 0 | 0.5000 | 4 : 3（p = 1.000） | 正向领先（集中在 `connect`），样本小未显著 |
| `rsi_target_only` vs `single` | 2 : 1 | 1.0000 | 3 : 5（p = 0.727） | 总体打平略高，`connect` 赢 2:0，`scale-generator` 输 0:1 |
| `rsi_target_only` vs `rsi_self_ref` | 2 : 1 | 1.0000 | 3 : 3（p = 1.000） | 两路演化在留出集上接近，自指未显示额外显著优势 |

### 4.5 结论分析与重跑翻转率

- **框架修复与提示词演化各有分工**：修复 `docker-session` Bug 直接贡献了 **+38.9 pp**（11.1% → 50.0%），让 `affine-cipher`、`book-store`、`grep` 全部稳定 3/3；而 GEPA 演化在避开 Bug 之外，还进一步优化了角色分工、工具集与独立测试自检流程，使得平均 token 较修复后 `team_gen0` 下降 **12.0%**（19.5 万 → 17.2 万），并在 `connect` 上实现从 0/3 到 2/3 的突破。
- **为什么 `phone-number` 和 `scale-generator` 几乎全军覆没**：查看隐藏测试失败摘要（见 [docs/failure-analysis.md](docs/failure-analysis.md)）可以发现，`phone-number` 每次都通过 18–19/21 条，稳定挂在 `area_code` 属性和 `pretty()` 方法上——这两个接口未写入题目 `TASK.md` 或公开冒烟测试，属于 Exercism 的隐式惯例，所有方法（包括 `single`）都受限于同一信息缺口。
- **重跑翻转率**：正常组的翻转率在 **0%–11.1%** 之间（6 题里平均翻转约 0–0.7 题），与 OpenCollab 论文报告的约 13.9% 接近。因此对仅差 1–2 次的对比（如 `rsi_target_only` 11/18 vs `single` 10/18），我们明确将其视为随机波动范围内的略优，而不是显著胜出。

---

## 5. 框架问题与改进（详见两个单独的文件）

- **[ISSUES.md](ISSUES.md)：框架问题（Bug 定位、复现与修复）。**
  - 定位了 OpenCollab v0.9.6 `docker-session` 模式下的两处叠加运行时 Bug：`DockerIsolationPool._create_owner()` 在 `/workspace` 遗留可写诱饵副本 + `adopt_agent()` 对 0 字节 diff 静默报成功。
  - 附零 API 最小复现脚本 [reproductions/repro_docker_decoy_workspace.py](reproductions/repro_docker_decoy_workspace.py) 与最小补丁 [patches/opencollab-decoy-workspace-and-empty-adopt.patch](patches/opencollab-decoy-workspace-and-empty-adopt.patch)，修复后未改提示词的 `team_gen0` 通过率从 **11.1% 升至 50.0%（p = 0.0156）**。
  - 上游英文 Issue 草稿位于 [docs/issue-report.md](docs/issue-report.md)。
- **[IMPROVEMENTS.md](IMPROVEMENTS.md)：框架扩展（Verified Delivery Gate）。**
  - 在 OpenCollab 内核新增原生 `delivery_gate` 交付验真门控协议（`mode: off | receipt | verified`，默认 `off` 100% 向后兼容），包含纯标准库领域模块 `opencollab/domain/delivery_gate.py`、`spawn_agent(..., verify_aid=...)` 隔离候选快照预验真与 SHA-256 凭证绑定原子合入。
  - 补丁位于 [patches/opencollab-verified-delivery-gate.patch](patches/opencollab-verified-delivery-gate.patch)，通过 `lint-imports` 4/4 架构契约与 65/65 回归测试；零 API 四场景对抗测试将主交付区污染从 **3/4 降至 0/4**，真实 LLM 实测实现 **100% 交付精度（0 次坏代码落盘）**，并在 [IMPROVEMENTS.md](IMPROVEMENTS.md) 第 5.2 节补充了 36 次同提示词单变量 A/B 对比与权衡分析。

---

## 6. 如何运行

### 6.1 准备

需要 Linux/macOS（或 WSL2）+ Python 3.10+ + Docker。

```bash
# 1. 克隆本项目与 OpenCollab 框架
git clone https://github.com/guguolibai/oc-rsi-team.git
cd oc-rsi-team
git clone https://github.com/RISE-X-Lab/OpenCollab.git ../OpenCollab
# 如需测试修复补丁或 Verified Delivery Gate，在 ../OpenCollab 应用 patches/ 下的补丁，
# 或直接切到带改动的分支 fix/docker-session-decoy-workspace-and-empty-adopt

# 2. 准备虚拟环境（安装 OpenCollab、gepa==0.1.4 与 pytest）
python3 -m venv .venv
.venv/bin/pip install -e ../OpenCollab gepa==0.1.4 pytest pytest-asyncio pyyaml

# 3. 拉取评测数据集 Aider-AI/polyglot-benchmark 到 vendor/
mkdir -p vendor
git clone --depth 1 https://github.com/Aider-AI/polyglot-benchmark.git vendor/polyglot-benchmark

# 4. 构建或准备无网评测镜像 oc-py311-pytest:1（Python 3.11 + git + pytest）
docker run --name oc-img-tmp python:3.11-slim sh -c "apt-get update && apt-get install -y --no-install-recommends git && pip install --no-cache-dir pytest && rm -rf /var/lib/apt/lists/*"
docker commit oc-img-tmp oc-py311-pytest:1 && docker rm oc-img-tmp

# 5. 配置模型环境变量（切勿提交到 git）
# 在项目根目录或 ../OpenCollab/configs/.env 中配置 OpenAI 兼容端点与 API Key：
#   OPENAI_API_KEY=...
#   OPENAI_BASE_URL=...
#   OPENCOLLAB_MODEL=deepseek-flash
```

> 所有会调用模型 API 的命令默认都是 **dry-run（只打印计划，不花钱）**，加上 `--execute` 才会真正发起 LLM 调用；结果以追加模式写入 `results/*.jsonl`，中断后重跑会自动跳过已完成的 `(arm, task_id, rep)`。

### 6.2 运行一次实验

```bash
# 先 dry-run 检查计划（不调用 API）
PYTHONPATH=src .venv/bin/python scripts/run_experiment.py eval \
  --arms rsi_target_only --tasks connect --reps 1

# 加上 --execute 实际运行一次实验（单题 + 单方法 + 1 次重复）
PYTHONPATH=src .venv/bin/python scripts/run_experiment.py eval \
  --arms rsi_target_only --tasks connect --reps 1 \
  --ledger results/smoke_one.jsonl --run-subdir smoke_one --execute

# 运行单智能体基线或修复前/后的默认团队（单题一次）
PYTHONPATH=src .venv/bin/python scripts/run_experiment.py eval \
  --arms single team_gen0 --tasks book-store --reps 1 \
  --ledger results/smoke_one.jsonl --run-subdir smoke_one --execute

# 运行开启 Verified Delivery Gate 的团队（需先应用 patches/opencollab-verified-delivery-gate.patch）
PYTHONPATH=src .venv/bin/python scripts/run_experiment.py eval \
  --arms verified_gate_team --tasks affine-cipher --reps 1 \
  --ledger results/smoke_gate.jsonl --run-subdir smoke_gate --execute
```

`--arms` 支持的方法名：

| 方法名（`--arms`） | 配置文件 | 含义 |
|---|---|---|
| `single` | 无（OpenCollab Single2） | 单智能体基线 |
| `team_gen0` | `configs/seed/` | 初始未演化的默认三角色团队（Gen-0） |
| `rsi_target_only` | `configs/evolved_target_only/team.yaml` | GEPA 3 轮演化最优团队（锁定 `improver.md`） |
| `rsi_self_ref` | `configs/evolved_self_ref/team.yaml` | GEPA 3 轮自指演化最优团队（允许改写 `improver.md`） |
| `verified_gate_team` | `configs/verified_gate_team/team.yaml` | 开启 `delivery_gate.mode: verified` 的实测团队 |
| `gate_off` / `gate_verified` | `configs/gate_ab/{off,verified}/team.yaml` | 逐字同提示词的门控开关单变量 A/B 对照组 |

### 6.3 批量运行、演化和分析

```bash
# 1. 12 题 Pilot 筛选（dry-run；实跑加 --execute）
PYTHONPATH=src .venv/bin/python scripts/run_experiment.py pilot

# 2. 双路 3 轮 GEPA RSI 演化（仅用 6 道训练题；实跑加 --execute）
PYTHONPATH=src .venv/bin/python scripts/run_experiment.py evolve --mode target_only --rounds 3
PYTHONPATH=src .venv/bin/python scripts/run_experiment.py evolve --mode self_ref --rounds 3

# 3. 留出测试集批量评测（6 题 × 3 次 × 4 组 = 72 次；实跑加 --execute）
PYTHONPATH=src .venv/bin/python scripts/run_experiment.py eval \
  --arms single team_gen0 rsi_target_only rsi_self_ref --reps 3

# 4. 零 API 复现全部结果表与统计摘要（只读 results/*.jsonl）
.venv/bin/python scripts/analyze_results.py
```

### 6.4 复现框架问题与对抗验证（不需要模型 API）

```bash
# 复现原版 OpenCollab docker-session 的 /workspace 诱饵副本问题
.venv/bin/python reproductions/repro_docker_decoy_workspace.py

# 确定性验证两处 Bug 的修复效果（输出 JSON 到 stdout；需要镜像 oc-py311-pytest:1）
.venv/bin/python reproductions/verify_fix_offline.py

# 零 API 复现 Verified Delivery Gate 四场景对抗拦截（需要已打上 delivery gate 补丁的 OpenCollab）
.venv/bin/python reproductions/verify_delivery_gate_adversarial.py
```

### 6.5 离线测试

```bash
# 运行本项目 5 条离线单元测试与 Mock GEPA 双路消融测试（零 API、秒级完成）
PYTHONPATH=src .venv/bin/pytest -q tests/test_oc_rsi.py
```

---

## 7. 目录结构

| 路径 | 内容 |
|---|---|
| `README.md` | 项目总览、方法设计、完整实验结果与运行指南（本文） |
| `ISSUES.md` | OpenCollab `docker-session` 双重 Bug 的复现、根因、补丁与前后对比 |
| `IMPROVEMENTS.md` | 原创运行时机制 `Verified Delivery Gate` 的协议设计、对抗测试与 A/B 对比 |
| `src/oc_rsi/` | 核心代码：`benchmark.py`、`config_compiler.py`、`runner.py`、`trace_analyzer.py`、`gepa_rsi.py`、`evolution.py` |
| `configs/seed/` | 初始 Gen-0 模块化三角色团队与 `improver.md` |
| `configs/evolved_target_only/`、`configs/evolved_self_ref/` | 两路 GEPA 3 轮演化得到的最优团队配置与编译后的 `team.yaml` |
| `configs/verified_gate_team/`、`configs/gate_ab/` | Verified Delivery Gate 实测配置与同提示词 A/B 对照配置 |
| `scripts/` | `preflight.py`（环境与数据集预检）、`run_experiment.py`（实验 CLI）、`analyze_results.py`（零 API 统计脚本） |
| `reproductions/` | 3 个零 API 确定性复现与对抗验证脚本 |
| `patches/` | OpenCollab 最小 Bug 修复补丁与 Verified Delivery Gate 完整协议补丁 |
| `results/` | 原始追加式 JSONL 实验台账（Pilot、Held-out、After-fix、Verified Gate Live、Gate A/B）、演化日志与离线验证 JSON |
| `examples/trajectories/` | 7 条脱敏代表性协作轨迹（涵盖失败取证、RSI 突破、Bug 修复恢复与门控成功/硬拦截现场） |
| `docs/` | 详细配套文档：`experimental-protocol.md`、`failure-analysis.md`、`framework-improvement.md`、`verified-delivery-gate.md`、`issue-report.md` |
| `tests/test_oc_rsi.py` | 5 条离线单测与端到端 Mock GEPA 演化消融测试 |

---

## 8. 局限和说明

1. **留出测试集规模有限**：留出集共 6 题 × 3 次重复（18 对/组）。这一规模足以显著检验大幅度变化（如框架修复 `7:0, p=0.0156`、RSI 相对修复前默认 Team `9:0, p=0.0039`），但尚不足以对 1–2 题的细微差距（如 `rsi_target_only` 11/18 vs `single` 10/18，或 `target_only` vs `self_ref`）给出统计显著结论。
2. **单一模型与紧预算**：全部实验固定在 `deepseek-flash` 与 25 万 token 预算下完成；在更强推理模型或更宽预算（例如 50 万–80 万 token）下，多智能体与 `Verified Delivery Gate` 的召回率表现可能会进一步改善，但这尚未实测。
3. **数据集隐式接口问题**：Polyglot Python 练习（如 `phone-number`、`scale-generator`）存在部分未在 `TASK.md` 中完整列举的 Exercism 惯例接口，导致所有方法在相同隐藏子测试上触顶；这属于基准题目规格本身的不完备，而非框架或演化算法失效。
4. **未把训练过程与框架修复叠加重演**：两路 GEPA 演化是在原版 OpenCollab `0d041fa` 上完成的；若在修复后的 `8539c2b` + `delivery_gate` 上重新从零跑 3 轮 GEPA，进化信号将不再消耗在规避 `/workspace` 诱饵上，值得作为下一步工作。
