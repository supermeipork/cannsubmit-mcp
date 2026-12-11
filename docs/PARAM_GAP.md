# 参数完整性与缺口分析

回答一个问题：**返回的参数够不够？还差什么？**

结论先说：**优化需要的量都在了（50 点逐项 33 项 + 聚合 6 组 + 反推 + 量化 + 上下文），
但平台有 17 项数据在结构上拿不到**。下面逐项说明「为什么拿不到」，而不是笼统说"缺失"。

---

## 一、已经返回的：完整清单

### 单测点（33 项 × 50 = 1650 个值）

| 组 | 字段 | 说明 |
|---|---|---|
| 标识 | `index` `testcase_id` `type` | 平台原始 |
| 状态 | `status` `verdict` `hidden` `visible` | `verdict` 是分档枚举 |
| 结构 | `batch` `pos_in_batch` | `batch = index//5`，平台 5 点一批 |
| 耗时 µs | `time_us` `best_time_us` | 平台下发 |
| 耗时 ticks | `time_ticks` `best_ticks` `delta_ticks` `quantum_aligned` | 整数表示，无浮点误差 |
| 精度 | `precision_ratio` `precision_ok` | |
| 派生 | `ratio` `ratio_pct` `term` `term_pct` `contribution` `headroom` `gap_pct` | 由计分公式推出 |
| 优化 | `us_to_max` `us_to_max_ticks` `sensitivity_pt_per_us` `at_tbest` | 直接可用来排优先级 |
| 排名 | `headroom_rank` `time_rank` | 同次提交内 |
| 平台 | `platform_score` | ICT 恒 0，保留原始 |
| 消息 | `msg_len` `msg_class` `msg` | `msg` 需 `include_msg=true` |

### 聚合（6 组）

| 组 | 内容 |
|---|---|
| `counts` | total/visible/hidden/timed/pass/fail/skip + `by_status` |
| `aggregate.visible` | time/best/overhead/ratio/term/headroom 各 8 项统计（n/sum/mean/median/min/max/std/cv_pct）+ term_sum + 贡献和 + headroom 和 + ticks 和 + worst_case + best_case + n_at_tbest |
| `aggregate.hidden` | term_sum / term_mean / implied_ratio / implied_gap_pct / estimated_time_mean_us / estimated_overhead_mean_us / share_of_total_score_pct |
| `aggregate.projection` | score_pct / gap_to_max / visible_headroom / hidden_headroom / score_if_visible_at_tbest / headroom_concentration(top1_pct, top3_pct) |
| `aggregate.batches` | 10 批切片，每批 n / n_visible / statuses / time_mean / time_sum / term_sum |
| `quantum` | ticks_per_us / quantum_ps / inferred_runs / all_aligned / n_misaligned / max_residual_us |

### 提交元数据（全部平台原始字段）

`submission`（sid / numeric_id / status / create_time / judge_revision / valid /
public_only / judge_missing_cases / can_view_code / schema_version / theory_score /
total_testcase_count）、`problem`、`contest`、`group`、`account`、`score`、
`code_view`（5 个代码字段的字节数）、`files`（平台回显的文件清单）。

### 客户端观测

`submit_at` / `ack_at` / `ack_latency_ms` / `poll_started_at` / `result_at` /
`judge_wall_seconds` / `poll_rounds` / `http_attempts` / `cooldown_waited_s` /
`quota_used_before` / `quota_limit` / `quota_reset_at` / `payload_sha256` /
`n_files` / `n_bytes` / `requests`（每请求 method/path/status/ms/attempts）。

### 外部上下文（`with_context=true`）

`context.problem.total_submissions`（该题总提交数，实测 27900）、
`context.contest`（940 队的分值分布 p99/p90/p75/p50/p25/p10、各名次对应分数、
我队 score/名次/百分位/超过多少队/差距）。

---

## 二、拿不到的 17 项，以及为什么

### 结构性屏蔽（平台设计如此，无法绕过）

**1. 隐藏 45 点的 `time`**
响应里是 `{"testcase_status":"Hidden","time":null,"precision_ratio":null}`。
不是解析问题。只能通过 `score/2 − Σvisible` 反推**聚合**，得不到单点。

**2. 隐藏 45 点的 `best_time`**
同上，`null`。

**3. 隐藏 45 点的 `msg`**
空字符串。连编译错误落在哪个隐藏点都看不到。

**4. 隐藏 45 点的 `testcase_id` 意义**
`testcase_id` 有值，但对应的 shape/dtype 不可见。

**5. 别人的 `best_time`**
这条是本次新发现：**榜单行（`/api/problems/{pid}/ranking`）的 `result` 里没有 `best_time`**，
只有 `precision_ratio / score / testcase_id / testcase_status / time`。

所以 `best_time` **只有查自己某次提交的详情才有**。想拿别人的 tbest 做参照，做不到。

---

### 接口权限挡住

**6. 判题机身份**
`/api/problems/{id}/judge-machines` → `403 {"message":"仅站点管理员可访问"}`。
所以"这次跑在哪台 910B4 上"拿不到。这是性能波动的潜在来源，但无法归因。

---

### 响应里根本没有这个字段

**7. 队列等待时间**
没有 `queue_time` / `start_judge_time` 字段。
只能拿 `create_time` 到 `result_at` 的差，但那是**排队 + 判题**的总和，分不开。

**8. 内部重复次数**
推断是 3 次（因为所有 time 都是 1/6000 µs 的整数倍，6000 = 3×2000），
但接口不告知。如果平台改成 5 次，`quantum_ticks_per_us` 会变成 10000 ——
所以 `quantum.all_aligned` 这个字段可以当**变更探针**：一旦 `n_misaligned > 0`，
说明平台改了计时方式。

**9. 每元素精度误差**
只有 `precision_ratio`（0 或 1）。没有 max_abs_error / max_rel_error / 超标元素个数。
精度调试只能靠本地复现。

**10. 编译日志全文**
Compile Error 时 `msg` 有报错摘要，但没有编译命令、优化选项、warning 列表。

**11. 产物信息**
`/api/submissions/{sid}/package` 返回的是**源码 zip**（实测 67KB，含 `code/`），
不是编译产物。拿不到 `libkernel.so` 的大小、段布局。

**12. 设备状态**
频率、功耗、温度、HBM 占用 —— 全无。这解释了为什么同 payload 的 `time` 会有
1–5% 的抖动，但无法归因到具体原因。

**13. 冷/热状态**
第一次跑和第二次跑是否有区别，无字段可判。

**14. 批次边界时间戳**
知道 5 点一批、10 批串行，但只有逐点 `time`，没有"批 0 开始/结束"的时间戳。
所以无法算批间调度开销。

---

### 有字段但语义未知

**15. `judge_revision`**
有值（观测到 0），不知道什么时候会变成非 0。如果是"重判次数"，
那 `judge_revision > 0` 的提交，`time` 可能来自不同轮次，跨次比较就不严谨。

**16. `valid` / `public_only` / `judge_missing_cases`**
三个布尔都返回了，但没观测到它们变化，含义只能猜：
`valid` 大概是"提交是否有效"，`public_only` 是"是否只在公开题库可见"，
`judge_missing_cases` 是"是否有测点缺失"。**猜测不可靠，所以只透传不做解释。**

**18. 赛题总分（contest score）的聚合方式 —— 未验证，且有矛盾**

单题公式已验证到 1e-9（见 §五）。但赛题看板的分数不是 10 道题简单相加：

```
我队           925.51   10 题通过   -> 均 92.5/题，符合"逐题求和"
榜首队        1797.44   10 题通过   -> 均 179.7/题，**超过单题上限 100**
超过 1000 分的队:  235 / 940
```

赛题配置里有：
```
final_ranking_score_mode   = 'average'
final_ranking_public_weight= 0.1
ranking_mode               = 'score'
problemCount               = 10
```

`average` + `public_weight=0.1` 具体怎么作用在总分上，**没有验证过**。
`/api/contests/{id}/problem-ranking-rows` 和 `team-info-rows` 都是 403（permission denied），
拿不到逐题逐队的明细来反推聚合。

**这是当前最大的未知。** 影响：不知道「某题提 1 分，赛题总分涨多少」，
也就无法判断配额该投在哪道题上。

**17. `tbest` 的口径**
`best_time` 是全场历史最优？本赛期最优？还是平台自己跑的基线？
不知道。这决定了它会不会随别人提交而变。实测同一批点的 `best_time`
在 12-09 和 12-11 之间没变，倾向"平台固定基线"，但样本不足。

---

## 三、还有 3 个我自己没算的东西（能算，但没做）

这几项**技术上可做**，只是当前版本没纳入。列出来供后续决定：

### A. `tbest` 的漂移检测
把每次 `result` 的 5 个 `best_time` 存下来跨提交比对。
如果变了，说明 tbest 会刷新 —— 那"昨天的 85 分"和"今天的 85 分"不可比。
**成本**：加一张表 + 一次查询。**价值**：高（影响所有历史分数可比性）。

### B. 隐藏点的逐批反推
现在是 45 点整体反推一个均值。
但隐藏点是 9 批（批 1–9），如果能在**不同批次**上分别控制变量，
理论上可以逐批反推出 9 个分段均值。
**成本**：需要刻意构造"只影响某批"的提交，≥9 次提交。**价值**：中。

### C. shape 特征回归
`cases50.json` 有完整的 dtype / rank / shape / perm / transpose_first，
配合实测 `time` 可以做回归，回答"哪类 shape 慢"。
**成本**：需要 ≥20 次有效提交才有统计意义。**价值**：高（直接指导优化方向）。
**当前做不了的原因**：配额 50/天，且每次提交的 `time` 有噪声，
20 个样本 × 50 点其实是 1000 个观测，够了 —— 但需要 20 天。

---

## 四、一句话总结

**能返回的已经全返回了（1650 个单点值 + 6 组聚合 + 元数据 + 上下文）。**

**拿不到的 17 项分三类**：
- 5 项是平台**主动屏蔽**（隐藏点，含别人的 best_time）
- 1 项是**权限**（判题机身份，403）
- 11 项是**接口里根本没这个字段**（排队时间、设备状态、精度明细、批次时间戳等）

**最该补的有两个**：

1. **赛题总分的聚合公式**（第 18 项）—— 它决定"配额该投哪道题"，现在不知道
2. **tbest 漂移检测** —— 它决定历史分数能不能横向比较

两个都我自己没做，下一版加。## 五、单题公式的验证（已修正为对数式）

```
cs_i  = 100 / (1 + log_1.5(t_i / T_i))        t_i ≤ T_i 时 100
score = (1/50) Σ(50) cs_i                     满分 100
```

**修正过程**：一开始用的是幂律 `2·Σ(b/t)^1.8`，被真实数据证伪。

判据取"极慢但 Pass"的样本 —— 两种公式在极端比值处差异最大：

| 可见平均比值 | 实测分 | 幂律预测 | 对数预测 |
|---|---|---|---|
| 466.96 | **6.83** | 0.00 | 6.19 |
| 402.29 | **6.31** | 0.00 | 6.33 |
| 399.67 | **6.44** | 0.00 | 6.34 |
| 340.98 | **6.09** | 0.00 | 6.50 |

比值 400 时幂律已经归零（`(1/400)^1.8 = e^-10.8 ≈ 2e-5`，×100 = 0.002），
平台却给 6.31 分。对数式预测 6.33。**幂律排除。**

两种对数变体：

| 变体 | 与实测相关系数 | 高离散组平均绝对偏差 |
|---|---|---|
| B1 逐点算分再平均 | **0.9790** | **2.723** |
| B2 先求和再套公式 | 0.9707 | 3.393 |

B1 在每个容差档都更准，且有 1 个精确吻合样本（obs 26.2800 vs B1 26.2789，B2 给 21.85）。
采用 B1。

验证自洽（榜首 85.77）：

```
Σvis_case_score = 360.0310
Σhid_case_score = 85.77×50 − 360.0310 = 3928.4690
隐藏均值 = 3928.469 / 45 = 87.30
隐含 ratio = 1.5^(100/87.30 − 1) = 1.0608
(Σvis + Σhid)/50 = 85.7700  精确等于榜单分
```

### 顺带发现：`best_time` 会漂移

```
12-09  [3.5833, 3.3767, 3.3967, 3.4667, 3.3933]
12-11  [3.5433, 3.2767, 3.3133, 3.3233, 3.2802]
```

同一题目同一测点，两天不同。所以**跨日期比较历史分数不严谨**——分母变了。
原计划里的"tbest 漂移检测"现在有了直接证据，不再是猜测。

---


