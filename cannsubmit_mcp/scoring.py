"""计分模型.

## 公式

    单点得分  cs_i = 100 / (1 + log_1.5(t_i / T_i))        t_i <= T_i 时取 100
    提交总分  score = (1/50) Σ(50) cs_i                    满分 100

其中 `t_i` 是该点实测 device 耗时，`T_i` 是该点的 `best_time`。
题目字段 `score_mode = 1` 对应这一套。

## 怎么确认的

一开始我用的是幂律 `2·Σ(b/t)^1.8`。**这个被真实数据证伪了。**

判据在"极慢但 Pass"的样本上 —— 这两种公式在极端比值处差异最大：

| 可见平均比值 | 实测分 | 幂律预测 | 对数预测 |
|---|---|---|---|
| 466.96 | **6.83** | 0.00 | 6.19 |
| 402.29 | **6.31** | 0.00 | 6.33 |
| 399.67 | **6.44** | 0.00 | 6.34 |
| 340.98 | **6.09** | 0.00 | 6.50 |

幂律在比值 400 时已经归零（e^-10.8 ≈ 0），平台却给 6.3 分。
对数式预测 6.33，实测 6.31。

再往细看两种对数变体：

- `B1`：逐点算分再平均 —— 与实测的相关系数 r=0.9790，高离散组平均偏差 2.72
- `B2`：先求和再套公式 —— r=0.9707，高离散组平均偏差 3.39

B1 在每个容差档都更准，且有 1 个精确吻合样本（obs 26.2800 vs B1 26.2789）。
所以采用 **B1：逐点算分，再对 50 点取平均**。

## 重要提醒：T_i 会漂移

同一题目同一测点的 `best_time`，在 12-09 与 12-11 两天的实测值不同：

```
12-09:  [3.5833, 3.3767, 3.3967, 3.4667, 3.3933]
12-11:  [3.5433, 3.2767, 3.3133, 3.3233, 3.2802]
```

`best_time` 不是固定基线，会随时间变化（大概是滚动最优）。
所以 **跨日期比较历史分数不严谨** —— 分母变了。
每次提交都该用当次返回的 `best_time` 重算，不能拿旧值。
"""

from __future__ import annotations

import math

# 单点满分 / 提交总分满分
CASE_MAX = 100.0
SCORE_MAX = 100.0

# 对数底数。score_mode=1 实测对应 1.5。
LOG_BASE = 1.5
_LN_BASE = math.log(LOG_BASE)

# 单次提交的测点总数（ICT 2323 实测 50）
DEFAULT_CASES = 50


def case_score(t: float | None, T: float | None) -> float | None:
    """单点得分 = 100/(1+log_1.5(t/T))，t<=T 时 100."""
    if t is None or T is None or T <= 0:
        return None
    if t <= 0:
        return CASE_MAX
    r = t / T
    if r <= 1.0:
        return CASE_MAX
    return CASE_MAX / (1.0 + math.log(r) / _LN_BASE)


def ratio(t: float | None, T: float | None) -> float | None:
    if t is None or T is None or T <= 0:
        return None
    return t / T


def sensitivity(t: float | None, T: float | None,
                n_cases: int = DEFAULT_CASES) -> float | None:
    """d(total)/d(t)，单位 分/µs.

    cs = 100/(1+ln(r)/ln1.5)
    dcs/dr = -100 / (1+ln(r)/ln1.5)^2 / (r·ln1.5)
    dcs/dt = dcs/dr / T
    dtotal/dt = dcs/dt / n_cases

    t<=T 时为 0（已被钳位到满分）。
    """
    if t is None or T is None or T <= 0 or t <= 0 or n_cases <= 0:
        return None
    if t <= T:
        return 0.0
    r = t / T
    denom = 1.0 + math.log(r) / _LN_BASE
    return -(CASE_MAX / (denom * denom)) / (r * _LN_BASE) / T / n_cases


def ratio_for_total_score(score: float | None) -> float | None:
    """反解：若所有点同分，达到 score 所需的 t/T 比值.

    score = 100/(1+log_1.5 r)  =>  log_1.5 r = 100/score - 1  =>  r = 1.5^(100/score-1)
    """
    if score is None or score <= 0 or score >= SCORE_MAX:
        return None
    try:
        return LOG_BASE ** (SCORE_MAX / score - 1.0)
    except (OverflowError, ValueError):
        return None


def describe() -> dict:
    return {
        "formula": "score = (1/N) * Σ cs_i,  cs_i = 100/(1+log_1.5(t_i/T_i))",
        "log_base": LOG_BASE,
        "case_max": CASE_MAX,
        "score_max": SCORE_MAX,
        "clamp": "t_i <= T_i  ->  cs_i = 100",
        "field": "problem.score_mode == 1",
        "aggregation": "per-case then mean（B1），非 sum-ratio（B2）",
        "evidence": (
            "极慢样本证伪幂律：可见比值 400 时实测 6.31 分，幂律预测 0.00，对数预测 6.33。"
            "B1 与实测 r=0.9790（B2 为 0.9707），且存在精确吻合样本。"
        ),
        "warning_tbest_drift": (
            "best_time 会漂移：同题同点 12-09 为 3.5833/3.3767/…，"
            "12-11 为 3.5433/3.2767/…。跨日期比较分数不严谨。"
        ),
    }
