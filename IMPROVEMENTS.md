# OpenCollab 框架扩展：Verified Delivery Gate（交付验真门控协议）

除了修复 [ISSUES.md](ISSUES.md) 中的 `docker-session` 诱饵 `/workspace` 与静默空采纳 Bug，本项目还针对多智能体团队普遍存在的 **“信任自述（Trust-on-Self-Report）”与“先采纳后验尸”** 结构性缺陷，在 OpenCollab 内核原生实现了 **Verified Delivery Gate（交付验真门控协议）**。

- 补丁文件：[patches/opencollab-verified-delivery-gate.patch](patches/opencollab-verified-delivery-gate.patch)（OpenCollab 分支 `fix/docker-session-decoy-workspace-and-empty-adopt` 提交 `2fde11a`）
- 详细英文技术文档：[docs/verified-delivery-gate.md](docs/verified-delivery-gate.md)
- 默认配置 `delivery_gate.mode: off`（**100% 向后兼容**原版 OpenCollab，不开启时零行为变化）。

**目录**

- [1. 动机：为什么仅有“提示词约束”不够](#1-动机为什么仅有提示词约束不够)
- [2. 协议设计与三道运行时硬门控](#2-协议设计与三道运行时硬门控)
- [3. 代码改动与 Clean Architecture 门禁](#3-代码改动与-clean-architecture-门禁)
- [4. 零 API 四场景对抗实测](#4-零-api-四场景对抗实测)
- [5. 真实 LLM 端到端实测与 A/B 对比](#5-真实-llm-端到端实测与-ab-对比)
- [6. 权衡与适用场景](#6-权衡与适用场景)

---

## 1. 动机：为什么仅有“提示词约束”不够

在原版 OpenCollab Team 的“先采纳后测试”模式下，交付工作区存在四类无法单靠提示词杜绝的失效：

1. **空 diff 谎报完成**：Coder 在错误目录改代码并汇报“已通过”，主工作区未获得任何改动；
2. **篡改受保护测试文件**：Coder 弱化 `test_*_public.py` 骗过公测，随后被 Analyst 直接采纳进主工作区；
3. **未验真强行合入坏代码**：预算紧张或模型偷懒时，Analyst 跳过 Tester 或无视 `FAIL` 裁决，直接 `adopt_agent` 污染交付区（在无门控实测中，`team_gen0` 修复后落盘了 **8 次坏交付**，`rsi_target_only` 仍有 **5 次坏交付**）；
4. **验真后二次篡改（TOCTOU）**：Tester 给出 `PASS` 后，Coder 又修改了文件，原先的验收结果已与最终 diff 脱节。

---

## 2. 协议设计与三道运行时硬门控

在 `team.yaml` 中原生声明（默认 `mode: off`）：

```yaml
delivery_gate:
  mode: verified          # off（默认，兼容原版）| receipt | verified
  verifier_role: tester   # 授权签发 PASS / FAIL 凭证的独立验真角色
  protected_paths:        # 禁止 Coder 触碰的受保护文件 glob
    - "test_*_public.py"
```

```
Analyst (aid=0)
  ├─► spawn_agent(role="coder") ──► Coder (独立 worktree) 完成
  │        │
  │        ▼ Gate 1: 生成不可伪造 DeliveryReceipt (diff_sha256, changed_files, protected_violations)
  │                  写入轨迹事件 delivery_receipt；空 diff 或改受保护路径直接拦截
  │
  ├─► spawn_agent(role="tester", verify_aid=1)
  │        │
  │        ▼ Gate 2: worktree_pool.acquire("tester", source=coder_env)
  │                  Tester 在 Coder 的隔离候选快照上独立验真（主交付区 0 字节被污染）
  │                  解析首行 PASS / FAIL，绑定 VerificationAttestation(coder_aid, diff_sha256)
  │                  写入轨迹事件 delivery_gate_verdict
  │
  └─► adopt_agent(aid=1)
           │
           ▼ Gate 3: 校验当前 diff_sha256 与最新 PASS 凭证完全一致
                     ├─ 通过 ──► 原子合入主交付区 + 写入 delivery_gate_adopted
                     └─ 失败（未验真 / FAIL / SHA 漂移）──► 抛出 PermissionError + 写入 delivery_gate_blocked
```

---

## 3. 代码改动与 Clean Architecture 门禁

- **新增纯标准库领域模块**：`opencollab/domain/delivery_gate.py`（168 行，定义 `DeliveryGatePolicy`、`DeliveryReceipt`、`VerificationAttestation` 与受保护路径匹配/裁决解析逻辑）。
- **运行时接入**：改动 7 个既有模块（配置解析、Team schema、`Scheduler` / `_scheduler_team.py`、`SpawnAgentTool`、`worktree_pool` 等），并新增专用测试套件 `tests/workflows/test_delivery_gate.py`（266 行）。
- **质量门禁结果**：
  - `ruff check`：**0 错误**；
  - `lint-imports`（OpenCollab 全部 4 项架构分层契约：`bootstrap > adapters > application > domain`、`domain-stdlib-only`、`public-surface`、`no-sibling-cycles`）：**4 kept, 0 broken**；
  - 含真实 Docker 隔离与门控套件的全量 `pytest`：**65/65 全部通过（110.28s）**。

---

## 4. 零 API 四场景对抗实测

脚本：[reproductions/verify_delivery_gate_adversarial.py](reproductions/verify_delivery_gate_adversarial.py)，实测结果：[results/verify_delivery_gate_adversarial.json](results/verify_delivery_gate_adversarial.json)。直接驱动真实 `OpenCollab Scheduler`，对比 `mode="off"` 与 `mode="verified"`：

| 对抗场景 | 原版行为（`mode="off"`） | Verified Delivery Gate（`mode="verified"`） |
|---|---|---|
| `S1`：0 字节空 diff 谎报成功 | 未触发门控拦截 | **硬拦截（`PermissionError`）** |
| `S2`：Coder 偷改 `test_solution_public.py` | **直接污染交付工作区** | **硬拦截（0 污染）** |
| `S3`：Analyst 未经 Tester 直接采纳坏代码 | **直接污染交付工作区** | **硬拦截（0 污染）** |
| `S4`：Tester `PASS` 后 Coder 二次篡改（TOCTOU） | **直接污染交付工作区** | **硬拦截（旧 SHA 凭证自动失效）** |
| **交付工作区被污染次数** | **3 / 4** | **0 / 4（100% 阻断）** |

---

## 5. 真实 LLM 端到端实测与 A/B 对比

### 5.1 交付精度对比（留出集 6 题，`deepseek-flash`，250k 预算）

台账：[results/verified_gate_live.jsonl](results/verified_gate_live.jsonl)（配置 [configs/verified_gate_team/team.yaml](configs/verified_gate_team/team.yaml)）。

| 配置 | 修改主交付区的运行数 | 隐藏测试全过数 | **交付精度（通过 / 落盘）** | 落盘的坏代码次数 |
|---|---:|---:|---:|---:|
| `team_gen0`（修复前，`0d041fa`） | 6 / 18 | 2 | 33.3% | **4 次** |
| `team_gen0`（修复后无门控，`8539c2b`） | 17 / 18 | 9 | 52.9% | **8 次** |
| `rsi_target_only`（GEPA 演化无门控） | 16 / 18 | 11 | 68.8% | **5 次** |
| **`verified_gate_team`（开启 `mode: verified`，`2fde11a`）** | **2 / 6** | **2** | **100.0%（2/2）** | **0 次** |

两条完整脱敏实测轨迹：
- **三段式闭环成功**：[examples/trajectories/verified_gate_live_pass_affine_cipher.json](examples/trajectories/verified_gate_live_pass_affine_cipher.json)（`affine-cipher`，16/16 满分，38.1s，112.6k tokens）完整记录了 `delivery_receipt (sha=2e5f8dacd6d2)` → 隔离 `tester` `delivery_gate_verdict (PASS)` → `delivery_gate_adopted`。
- **实战现场硬拦截坏代码**：[examples/trajectories/verified_gate_live_blocked_book_store.json](examples/trajectories/verified_gate_live_blocked_book_store.json)（`book-store`）中，`coder aid=1` 被隔离 `tester aid=2` 判 `FAIL`；随后 Analyst 在预算紧张时试图强行调用 `adopt_agent(aid=1)`，运行时直接抛出 `delivery_gate_blocked`（`Permission denied: verifier aid=2 returned FAIL for sha=31e61d9c6835`），主交付工作区一字节未被污染。

### 5.2 同提示词单变量 A/B 对照（18 vs 18 次留出运行，仅开关 `delivery_gate.mode`）

为了剥离提示词差异，我们进一步用**逐字相同的提示词**构造 [configs/gate_ab/off/](configs/gate_ab/off/)（`mode: "off"`）与 [configs/gate_ab/verified/](configs/gate_ab/verified/)（`mode: verified`），在留出集 6 题 × 3 次重复上做同变量对照（台账：[results/gate_ab.jsonl](results/gate_ab.jsonl)）：

| 组别 | 运行数 | Pass@1（95% CI） | 隐藏测试均值 | 落盘次数 | 落盘坏代码 | 平均 token | 平均耗时 |
|---|---:|---|---:|---:|---:|---:|---:|
| `gate_off`（`mode: "off"`） | 18 | 3/18（16.7%，6%–39%） | 34.3% | 7 | 4 | 18.6 万 | 93.5 s |
| `gate_verified`（`mode: verified`） | 18 | **5/18（27.8%，12%–51%）** | **42.6%** | 8 | **3** | 18.7 万 | 106.4 s |

- 配对比较：`gate_verified` 对 `gate_off` 为 **3 胜 1 负（p = 0.625）**，token 几乎持平（18.7 万 vs 18.6 万），且 3 次落盘坏代码均集中在 `phone-number`（该题公测未覆盖隐藏的 `area_code` / `pretty()` 接口，Tester 在隔离快照上给出误 `PASS`，而非门控失效）。
- 同时也如实记录了一个提示词侧现象：这套 `gate_ab` 配置使用了较严苛的新版 Analyst/Tester 审校提示词，导致两组整体通过率低于简洁的 `configs/seed`（修复后 50.0%），说明**独立验真角色若在紧预算下过度写自造测试，容易把 25 万预算耗尽在验证环节**。

---

## 6. 权衡与适用场景

- **Fail-Closed 精度 vs 紧预算召回率**：在 25 万紧预算下，`mode: verified` 将独立 Tester 验真前置，能够阻断所有未验真、空 diff、篡改公测与 `FAIL` 强合行为；但当第二轮修正后的 Tester 刚好在预算耗尽前没来得及签发 `PASS` 时，运行时会拒绝合并，从而牺牲一部分召回率。
- **分级建议**：
  - 生产 CI / 自动合码仓库：推荐 `mode: verified`（零脏代码落盘优先）；
  - 紧预算探索或快速原型：推荐 `mode: receipt`（保留 Gate 1 防空 diff 与防篡改公测，免除强制预验真等待）。
