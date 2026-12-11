"""耗时量化：平台 time 的精确粒度.

实测结论（180/180 个样本，来源：ICT 2323 的 time 与 best_time 全量）：
**每一个耗时值都是 1/6000 µs 的整数倍。**

    N = round(time * 6000)          N 为整数
    time = N / 6000 µs
    量子 = 1/6000 µs = 166.666… ps

最小公共分母是 6000（300/600/1200/3000 都有例外值，只有 6000 全覆盖）。
6000 = 3 × 2000，最自然的解释是：**内部跑 3 次，每次以 1/2000 µs = 0.5 ns 计时，
对外报 3 次的均值**。因此：

    time = (n1 + n2 + n3) / 6000 µs     n_i 为整数（0.5 ns 计数）

这条对优化有三个实际含义：

1. **可表示的最小差异是 166.67 ps** —— 任何小于它的改进在返回值里看不出来
2. **报的是 3 次均值** —— 单次噪声被 √3 压掉，所以短期抖动比直觉小
3. **可以精确做算术** —— 用整数 ticks 比较，避免浮点误差（如 3.5833333… 这种无限小数）
"""

from __future__ import annotations

# 平台耗时的分母。N = time * TICKS_PER_US 必为整数。
TICKS_PER_US = 6000

# 推断的内部重复次数与本底计时单位
INFERRED_RUNS = 3
INFERRED_RAW_TICK_NS = 0.5


def to_ticks(us: float | None) -> int | None:
    """µs -> 平台内部整数 ticks（1/6000 µs）."""
    if us is None:
        return None
    return round(us * TICKS_PER_US)


def from_ticks(n: int | None) -> float | None:
    """ticks -> µs."""
    if n is None:
        return None
    return n / TICKS_PER_US


def is_aligned(us: float | None, tol: float = 1e-9) -> bool | None:
    """该值是否是合法量子倍数。不合法说明解析或平台有变化."""
    if us is None:
        return None
    x = us * TICKS_PER_US
    return abs(x - round(x)) <= tol


def residual(us: float | None) -> float | None:
    """到最近量子的偏差（µs）。应为 0；非 0 时报告出来便于发现平台变更."""
    if us is None:
        return None
    x = us * TICKS_PER_US
    return (x - round(x)) / TICKS_PER_US


def describe() -> dict:
    return {
        "ticks_per_us": TICKS_PER_US,
        "quantum_ps": round(1e6 / TICKS_PER_US, 3),
        "inferred_runs": INFERRED_RUNS,
        "inferred_raw_tick_ns": INFERRED_RAW_TICK_NS,
        "note": (
            "实测 180/180 个 time/best_time 均为 1/6000 µs 的整数倍。"
            "6000 = 3×2000，推断为 3 次运行均值、单次 0.5 ns 计时。"
            "该重复次数是推导值，平台接口未明示。"
        ),
    }
