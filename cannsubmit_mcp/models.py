"""结果模型 —— 返回参数的全部定义.

设计原则：**平台给什么就全留，能推出来的就全算，算不出来的明确标 null 并说明原因。**

计分公式（实测）：
    score = 2 × Σ(50) min(1, tbest_i / time_i) ^ 1.8        满分 100

派生量全部由上式推出：
    ratio        = time / best_time
    term         = min(1, best/time)^1.8
    contribution = 2 × term                 （该点已得分）
    headroom     = 2 − contribution          （该点可回收分）
    sensitivity  = d(score)/dt = −3.6·b^1.8 / t^2.8
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Any

from . import quantum, scoring

PER_CASE_MAX = scoring.CASE_MAX      # 单点满分 100
TOTAL_MAX = scoring.SCORE_MAX        # 提交满分 100
DEFAULT_CASES = scoring.DEFAULT_CASES
CASES_PER_BATCH = 5
N_BATCH_EXPECTED = 10

TERMINAL = {
    "Pass", "Wrong Answer", "Compile Error", "Runtime Error",
    "Time Limit Exceeded", "Fail", "SHUTDOWN", "Skipped",
}
PENDING = {"Pending", "Queued", "Waiting", "Compiling", "Judging", "Running"}
HIDDEN = "Hidden"

# 原始响应里的 msg 分类前缀（平台文案）
MSG_CLASS_PAT = (
    ("[Execution failed]", "runtime"),
    ("error:", "compile"),
    ("[ERROR]", "compile"),
    ("terminate called", "crash"),
    ("Aborted", "crash"),
)


# ═══════════════════════════════════════════════════════ 单测点


@dataclass
class Case:
    """一个测点的全部可观测与可推导信息."""

    index: int = 0

    # ---- 平台原始 ----
    testcase_id: str = ""
    testcase_status: str = ""
    time: float | None = None
    best_time: float | None = None
    precision_ratio: float | None = None
    platform_score: float | None = None
    type: str = ""
    msg: str = ""

    # ---- 整数计数（避免浮点误差）----
    time_ticks: int | None = None
    best_ticks: int | None = None

    # ---- 派生 ----
    ratio: float | None = None
    case_score: float | None = None        # 单点得分（满分 100）
    contribution: float | None = None      # 对提交总分的贡献 = case_score/N
    headroom: float | None = None          # 该点还能回收多少总分
    gap_pct: float | None = None           # (t-T)/T*100
    n_cases: int = DEFAULT_CASES           # 用于把单点分折算成总分贡献

    # ---- 结构 ----
    hidden: bool = False
    visible: bool = False
    batch: int = 0
    pos_in_batch: int = 0

    # ---- 评测内部 ----
    headroom_rank: int | None = None
    time_rank: int | None = None

    def compute(self) -> None:
        self.hidden = self.testcase_status == HIDDEN
        self.visible = not self.hidden
        self.batch = self.index // CASES_PER_BATCH
        self.pos_in_batch = self.index % CASES_PER_BATCH
        self.time_ticks = quantum.to_ticks(self.time)
        self.best_ticks = quantum.to_ticks(self.best_time)

        if self.time is None or self.best_time is None:
            return
        if self.time <= 0 or self.best_time <= 0:
            return

        self.ratio = scoring.ratio(self.time, self.best_time)
        # 单点得分（满分 100）
        self.case_score = scoring.case_score(self.time, self.best_time)
        # 该点对提交总分的贡献 = 单点分 / 50
        n = self.n_cases or DEFAULT_CASES
        if self.case_score is not None:
            self.contribution = self.case_score / n
            self.headroom = (PER_CASE_MAX - self.case_score) / n
        self.gap_pct = (self.time - self.best_time) / self.best_time * 100.0

    # ---- 便捷属性 ----

    @property
    def delta_ticks(self) -> int | None:
        if self.time_ticks is None or self.best_ticks is None:
            return None
        return self.time_ticks - self.best_ticks

    @property
    def at_tbest(self) -> bool | None:
        if self.time is None or self.best_time is None:
            return None
        return self.time <= self.best_time

    @property
    def precision_ok(self) -> bool | None:
        if self.precision_ratio is None:
            return None
        return self.precision_ratio >= 1

    @property
    def sensitivity(self) -> float | None:
        """d(提交总分)/d(该点耗时)，分/µs."""
        return scoring.sensitivity(self.time, self.best_time,
                                   self.n_cases or DEFAULT_CASES)

    @property
    def msg_class(self) -> str:
        if not self.msg:
            return ""
        for pat, kind in MSG_CLASS_PAT:
            if pat in self.msg:
                return kind
        if self.testcase_status == "Compile Error":
            return "compile"
        if self.testcase_status == "Runtime Error":
            return "runtime"
        if self.testcase_status == "Time Limit Exceeded":
            return "tle"
        return "other"

    @property
    def verdict(self) -> str:
        if self.hidden:
            return "hidden(平台未下发)"
        st = self.testcase_status
        if st != "Pass":
            return st.lower().replace(" ", "_")
        if self.ratio is None:
            return "pass(无tbest)"
        if self.ratio <= 1.0:
            return "pass@tbest"
        if self.ratio <= 1.05:
            return "pass+5%"
        if self.ratio <= 1.10:
            return "pass+10%"
        if self.ratio <= 1.20:
            return "pass+20%"
        if self.ratio <= 1.50:
            return "pass+50%"
        return "pass+slow(>50%)"

    def to_dict(self, *, include_msg: bool = False, include_raw: bool = False) -> dict[str, Any]:
        d: dict[str, Any] = {
            # 标识
            "index": self.index,
            "testcase_id": self.testcase_id,
            "type": self.type,

            # 状态
            "status": self.testcase_status,
            "verdict": self.verdict,
            "hidden": self.hidden,
            "visible": self.visible,
            "batch": self.batch,
            "pos_in_batch": self.pos_in_batch,

            # 耗时（µs，浮点）
            "time_us": _r(self.time, 6),
            "best_time_us": _r(self.best_time, 6),

            # 耗时（ticks，整数，1/6000 µs）
            "time_ticks": self.time_ticks,
            "best_ticks": self.best_ticks,
            "delta_ticks": self.delta_ticks,
            "quantum_aligned": quantum.is_aligned(self.time),

            # 精度
            "precision_ratio": _r(self.precision_ratio, 6),
            "precision_ok": self.precision_ok,

            # 派生指标
            "ratio": _r(self.ratio, 6),
            "ratio_pct": _r((self.ratio * 100) if self.ratio else None, 3),
            "case_score": _r(self.case_score, 6),
            "case_score_pct": _r(self.case_score, 3),
            "contribution": _r(self.contribution, 6),
            "headroom": _r(self.headroom, 6),
            "gap_pct": _r(self.gap_pct, 3),
            "us_to_max": (_r(max(0.0, self.time - self.best_time), 6)
                          if (self.time is not None and self.best_time is not None) else None),
            "us_to_max_ticks": (max(0, self.delta_ticks)
                                if self.delta_ticks is not None else None),
            "sensitivity_pt_per_us": _r(self.sensitivity, 6),
            "at_tbest": self.at_tbest,

            # 排名（在同次提交内）
            "headroom_rank": self.headroom_rank,
            "time_rank": self.time_rank,

            # 平台测点分（ICT 恒 0，保留原始值）
            "platform_score": _r(self.platform_score, 6),

            # 消息
            "msg_len": len(self.msg),
            "msg_class": self.msg_class,
        }
        if include_msg and self.msg:
            d["msg"] = self.msg
        if include_raw:
            d["_raw"] = {
                "testcase_status": self.testcase_status,
                "time": self.time,
                "best_time": self.best_time,
                "precision_ratio": self.precision_ratio,
                "score": self.platform_score,
                "type": self.type,
                "testcase_id": self.testcase_id,
            }
        return d


# ═══════════════════════════════════════════════════════ 提交


@dataclass
class Submission:
    """一次提交的全部信息."""

    # ---- 平台标识 ----
    sid: str = ""
    numeric_id: int | None = None
    user_id: str = ""
    problem_id: str = ""
    problem_num: int | None = None
    problem_name: str = ""
    problem_title: str = ""
    contest_id: str = ""
    contest_name: str = ""
    contest_title: str = ""
    group_id: str = ""
    group_name: str = ""
    group_is_public: bool | None = None
    user_nickname: str = ""
    user_numeric_id: int | None = None

    # ---- 平台状态 ----
    status: str = "Unknown"
    terminal: bool = False
    create_time: str = ""
    judge_revision: int | None = None
    public_only: bool | None = None
    judge_missing_cases: bool | None = None
    valid: bool | None = None
    theory_score: float | None = None
    total_testcase_count: int | None = None
    schema_version: int | None = None
    can_view_code: bool | None = None

    # ---- 平台附带代码视图 ----
    code_view: dict[str, int] = field(default_factory=dict)

    # ---- 分数 ----
    score: float | None = None
    score_source: str = ""

    # ---- 测点 ----
    cases: list[Case] = field(default_factory=list)

    # ---- 客户端计时 ----
    submit_at: float | None = None
    recorded_submit_at: float | None = None   # 库里的原始提交时间（轮询时补上）
    ack_at: float | None = None
    poll_started_at: float | None = None
    result_at: float | None = None
    poll_rounds: int = 0
    http_attempts: int = 0
    cooldown_waited: float = 0.0
    judge_wall_seconds: float | None = None

    # ---- 配额 ----
    quota_used_before: int | None = None
    quota_limit: int | None = None
    quota_reset_at: str = ""

    # ---- 提交内容 ----
    lane: str = ""
    payload_sha256: str = ""
    files: list[dict[str, Any]] = field(default_factory=list)
    n_files: int = 0
    n_bytes: int = 0

    # ---- 提示 ----
    guard_warning: str = ""
    warnings: list[str] = field(default_factory=list)

    # ---- 请求日志 ----
    requests: list[dict[str, Any]] = field(default_factory=list)

    # ---- 榜单上下文（可选） ----
    ranking: dict[str, Any] | None = None
    # ---- 赛题/题目外部上下文（可选） ----
    context: dict[str, Any] | None = None
    # ---- 团队名（用于在赛题统计里定位自己） ----
    team_name: str = ""

    # ---- 原始响应 ----
    raw: dict[str, Any] = field(default_factory=dict)

    # ═════════════════════════════════════ 计算

    def compute(self) -> None:
        n = self.total_testcase_count or len(self.cases) or DEFAULT_CASES
        for c in self.cases:
            c.n_cases = n
            c.compute()
        self.terminal = self.status in TERMINAL

        vis = [c for c in self.cases if c.visible and c.time is not None]
        # 同次提交内排名
        by_head = sorted([c for c in vis if c.headroom is not None],
                         key=lambda c: c.headroom or 0.0, reverse=True)
        for rk, c in enumerate(by_head, 1):
            c.headroom_rank = rk
        by_time = sorted(vis, key=lambda c: c.time or 0.0)
        for rk, c in enumerate(by_time, 1):
            c.time_rank = rk

        if self.submit_at and self.result_at:
            self.judge_wall_seconds = self.result_at - self.submit_at

    # ═════════════════════════════════════ 切片

    @property
    def visible(self) -> list[Case]:
        return [c for c in self.cases if c.visible]

    @property
    def hidden(self) -> list[Case]:
        return [c for c in self.cases if c.hidden]

    @property
    def with_timing(self) -> list[Case]:
        return [c for c in self.visible if c.time is not None]

    @property
    def passed(self) -> list[Case]:
        return [c for c in self.cases if c.testcase_status == "Pass"]

    @property
    def failed(self) -> list[Case]:
        """真正失败的可见点（不含 Skipped —— 那是前面失败后没再跑）."""
        return [c for c in self.visible
                if c.testcase_status not in ("Pass", "Skipped")]

    # ═════════════════════════════════════ 聚合

    def counts(self) -> dict[str, Any]:
        sc: dict[str, int] = {}
        for c in self.cases:
            sc[c.testcase_status or "?"] = sc.get(c.testcase_status or "?", 0) + 1
        return {
            "n_total": len(self.cases),
            "n_visible": len(self.visible),
            "n_hidden": len(self.hidden),
            "n_timed": len(self.with_timing),
            "n_pass": len(self.passed),
            "n_fail": len(self.failed),
            "n_skip": sum(1 for c in self.cases if c.testcase_status == "Skipped"),
            "by_status": sc,
            "total_testcase_count": self.total_testcase_count,
        }

    def visible_stats(self) -> dict[str, Any]:
        vis = self.with_timing
        if not vis:
            return {"n": 0}
        times = [c.time for c in vis if c.time]           # type: ignore[misc]
        bests = [c.best_time for c in vis if c.best_time]  # type: ignore[misc]
        ratios = [c.ratio for c in vis if c.ratio is not None]  # type: ignore[misc]
        css = [c.case_score for c in vis if c.case_score is not None]  # type: ignore[misc]
        heads = [c.headroom for c in vis if c.headroom is not None]  # type: ignore[misc]

        overhead = [c.time - c.best_time for c in vis
                    if c.time is not None and c.best_time is not None]

        def _stat(xs: list[float]) -> dict[str, Any]:
            if not xs:
                return {"n": 0}
            return {
                "n": len(xs),
                "sum": _r(sum(xs), 6),
                "mean": _r(statistics.fmean(xs), 6),
                "median": _r(statistics.median(xs), 6),
                "min": _r(min(xs), 6),
                "max": _r(max(xs), 6),
                "std": _r(statistics.pstdev(xs), 6) if len(xs) > 1 else 0.0,
                "cv_pct": (_r(statistics.pstdev(xs) / statistics.fmean(xs) * 100, 3)
                           if len(xs) > 1 and statistics.fmean(xs) else None),
            }

        worst = max(vis, key=lambda c: c.ratio or 0.0) if ratios else None
        bestc = min(vis, key=lambda c: c.ratio or 9e9) if ratios else None

        return {
            "n": len(vis),
            "time_us": _stat(times),
            "best_time_us": _stat(bests),
            "overhead_us": _stat(overhead),
            "ratio": _stat(ratios),
            "case_score": _stat(css),
            "headroom": _stat(heads),
            "case_score_sum": _r(sum(css), 6),
            "case_score_mean": _r(statistics.fmean(css), 6) if css else None,
            "contribution_sum": _r(sum((c.contribution or 0.0) for c in vis), 6),
            "headroom_sum": _r(sum(heads), 6),
            "visible_score_share": _r(sum(css), 6),
            "time_sum_ticks": sum(c.time_ticks or 0 for c in vis),
            "best_sum_ticks": sum(c.best_ticks or 0 for c in vis),
            "overhead_sum_ticks": sum(
                (c.delta_ticks or 0) for c in vis if c.delta_ticks is not None),
            "worst_case": ({"index": worst.index, "ratio": _r(worst.ratio, 6),
                            "time_us": _r(worst.time, 6),
                            "best_time_us": _r(worst.best_time, 6)}
                           if worst else None),
            "best_case": ({"index": bestc.index, "ratio": _r(bestc.ratio, 6),
                           "time_us": _r(bestc.time, 6),
                           "best_time_us": _r(bestc.best_time, 6)}
                          if bestc else None),
            "n_at_tbest": sum(1 for c in vis if c.at_tbest),
        }

    def hidden_stats(self) -> dict[str, Any]:
        """隐藏 45 点的聚合反推.

        score = 2(Σvis term + Σhid term)  =>  Σhid = score/2 − Σvis
        """
        n_hid = len(self.hidden)
        base = {
            "n": n_hid,
            "per_point_time_available": False,
            "reason": "平台对隐藏点下发 {status:'Hidden', time:null, best_time:null, msg:''}",
        }
        if self.score is None or n_hid == 0:
            base["derivable"] = False
            base["reason_unavailable"] = (
                "缺 score（榜单接口不可用或提交未入榜）" if self.score is None
                else "无隐藏点"
            )
            return base
        tot = self.total_testcase_count or len(self.cases)
        if len(self.cases) < tot:
            base["derivable"] = False
            base["reason_unavailable"] = "cases 数量少于 total_testcase_count（判题未完成）"
            return base
        vs = self.visible_stats().get("case_score_sum")
        if vs is None:
            base["derivable"] = False
            base["reason_unavailable"] = "可见点无 tbest，无法扣除"
            return base

        # score<=0 时公式不成立：0 分是"未入榜/提交失败"，不是"所有点都 0 分"
        if self.score <= 0:
            base["derivable"] = False
            base["reason_unavailable"] = (
                f"score={self.score}（提交未入榜或失败），"
                "score/2 − Σvis 不适用；只有真正得分的提交才能反推"
            )
            return base

        # score 是 50 点均值 => Σ(50) 单点分 = score × N
        hs = self.score * (self.total_testcase_count or DEFAULT_CASES) - vs
        # 合法性校验：Σhid 必须落在 (0, 45×100] 区间
        # 超出说明可见点 term 之和与总分不自洽（可能 tbest 变了、或 score 不是同一次提交）
        if hs <= 0 or hs > n_hid * PER_CASE_MAX:
            base["derivable"] = False
            base["reason_unavailable"] = (
                f"反推结果越界（Σhid={hs:.4f}，合理区间 (0,{n_hid * PER_CASE_MAX:.0f}]）。"
                "可能原因：score 与本次提交不匹配、或 tbest 已刷新导致可见项不自洽。"
            )
            base["raw_case_score_sum"] = _r(hs, 6)
            return base

        mean_cs = hs / n_hid
        # cs = 100/(1+log1.5 r)  =>  r = 1.5^(100/cs - 1)
        implied_ratio = scoring.ratio_for_total_score(mean_cs)

        # 用可见点 best 的均值估算隐藏点耗时
        vis = self.with_timing
        best_mean = (statistics.fmean([c.best_time for c in vis if c.best_time])
                     if vis else None)
        est_time = (best_mean * implied_ratio
                    if (best_mean and implied_ratio) else None)

        base.update({
            "derivable": True,
            "case_score_sum": _r(hs, 6),
            "case_score_mean": _r(mean_cs, 6),
            "contribution_sum": _r(hs / (self.total_testcase_count or DEFAULT_CASES), 6),
            "headroom_sum": _r((n_hid * PER_CASE_MAX - hs)
                               / (self.total_testcase_count or DEFAULT_CASES), 6),
            "implied_ratio": _r(implied_ratio, 6),
            "implied_gap_pct": _r((implied_ratio - 1) * 100 if implied_ratio else None, 3),
            "estimated_time_mean_us": _r(est_time, 6),
            "estimated_best_mean_us": _r(best_mean, 6),
            "estimated_overhead_mean_us": (_r(est_time - best_mean, 6)
                                           if (est_time and best_mean) else None),
            "share_of_total_score_pct": _r(hs / (self.score * (self.total_testcase_count or DEFAULT_CASES)) * 100
                                           if self.score else None, 3),
            "method": ("Σhid = score×N − Σvis_case_score；隐藏均值 = Σhid/45；"
                       "隐含 ratio = 1.5^(100/cs−1)"),
        })
        return base

    def batches(self) -> list[dict[str, Any]]:
        """按 5 点一批切片（平台判题就是 5 点一批串行）."""
        out = []
        n_b = (len(self.cases) + CASES_PER_BATCH - 1) // CASES_PER_BATCH
        for b in range(n_b):
            chunk = [c for c in self.cases if c.batch == b]
            if not chunk:
                continue
            vis = [c for c in chunk if c.visible and c.time is not None]
            times = [c.time for c in vis if c.time]
            terms = [c.case_score for c in vis if c.case_score is not None]
            out.append({
                "batch": b,
                "n": len(chunk),
                "n_visible": len(chunk) - sum(1 for c in chunk if c.hidden),
                "statuses": _count([c.testcase_status for c in chunk]),
                "time_mean_us": _r(statistics.fmean(times), 6) if times else None,
                "time_sum_us": _r(sum(times), 6) if times else None,
                "case_score_sum": _r(sum(terms), 6) if terms else None,
                "case_score_mean": _r(statistics.fmean(terms), 6) if terms else None,
            })
        return out

    def projections(self) -> dict[str, Any]:
        vs = self.visible_stats()
        hs = self.hidden_stats()
        vis_head = vs.get("headroom_sum") if vs.get("n") else None
        hid_head = hs.get("headroom_sum") if hs.get("derivable") else None
        out: dict[str, Any] = {
            "score_max": TOTAL_MAX,
            "score": _r(self.score, 4),
            "score_pct_of_max": (_r(self.score / TOTAL_MAX * 100, 3)
                                 if self.score is not None else None),
            "score_gap_to_max": (_r(TOTAL_MAX - self.score, 4)
                                 if self.score is not None else None),
            "visible_headroom": _r(vis_head, 6),
            "hidden_headroom_derived": _r(hid_head, 6),
            "total_headroom": (_r((vis_head or 0) + (hid_head or 0), 6)
                               if (vis_head is not None or hid_head is not None) else None),
        }
        if self.score is not None and vis_head is not None:
            out["score_if_visible_at_tbest"] = _r(self.score + vis_head, 4)
        # 集中度：可见 headroom 有多少集中在最差的 1 / 3 个点
        heads = sorted([c.headroom for c in self.with_timing if c.headroom is not None],
                       reverse=True)
        tot = sum(heads) if heads else 0.0
        if tot > 0:
            out["headroom_concentration"] = {
                "top1_pct": _r(heads[0] / tot * 100, 2),
                "top3_pct": _r(sum(heads[:3]) / tot * 100, 2),
                "top1_us": _r(self.with_timing[
                    max(range(len(self.with_timing)),
                        key=lambda i: self.with_timing[i].headroom or 0)
                ].headroom, 6),
            }
        return out

    def quantum_report(self) -> dict[str, Any]:
        vis = self.with_timing
        ok = [quantum.is_aligned(c.time) for c in vis if c.time is not None]
        bad = [c for c in vis if not quantum.is_aligned(c.time)]
        res = [quantum.residual(c.time) for c in vis if c.time is not None]
        return {
            **quantum.describe(),
            "checked": len(ok),
            "all_aligned": all(ok) if ok else None,
            "n_misaligned": len(bad),
            "max_residual_us": _r(max((abs(x) for x in res if x is not None), default=0.0), 12),
            "misaligned_indices": [c.index for c in bad],
        }

    def msg_summary(self, limit: int = 2000) -> str:
        parts = []
        for c in self.cases:
            if c.hidden or not c.msg or c.testcase_status == "Pass":
                continue
            parts.append(f"[case {c.index} {c.testcase_status} {c.msg_class}] {c.msg.strip()}")
        if not parts:
            return ""
        txt = "\n".join(parts)
        return txt[:limit] + ("…(truncated)" if len(txt) > limit else "")

    def failure(self, msg_limit: int = 1500) -> dict[str, Any] | None:
        """非 Pass 时的详细失败信息.

        四种情况要分清：
          1. 可见点有结论、隐藏点失败 -> 本次 status 非 Pass，但可见点全 Pass
          2. 可见点直接失败（编译/运行）-> 第一条 msg 就是原因
          3. Wrong Answer -> precision_ratio < 1，msg 里是比对差异
          4. Skipped -> 前面某点失败后平台不再跑
        """
        if self.status == "Pass":
            return None

        # 真正"失败"的：非 Pass 且不是 Skipped（Skipped 是前面失败后平台没再跑）
        fail = [c for c in self.visible
                if c.testcase_status not in ("Pass", "Skipped") or
                (c.precision_ratio is not None and c.precision_ratio < 1
                 and c.testcase_status != "Skipped")]
        skipped = [c for c in self.cases if c.testcase_status == "Skipped"]
        passed_vis = [c for c in self.visible if c.testcase_status == "Pass"]

        msgs = [c for c in self.cases if c.msg]
        first = msgs[0] if msgs else None

        out: dict[str, Any] = {
            "status": self.status,
            "score_impact": "ranking_submission_mode=latest，非 Pass 的提交会使榜单分为 0",
            "n_failed_visible": len(fail),
            "n_passed_visible": len(passed_vis),
            "n_skipped": len(skipped),
            "skipped_indices": [c.index for c in skipped][:10],
            "failed_cases": [
                {"index": c.index, "status": c.testcase_status,
                 "msg_class": c.msg_class, "msg_len": len(c.msg),
                 "precision_ratio": c.precision_ratio,
                 "time_us": _r(c.time, 6), "best_time_us": _r(c.best_time, 6)}
                for c in fail
            ],
            "suspected_location": None,
        }

        if first is not None:
            out["first_message"] = {
                "case_index": first.index,
                "case_status": first.testcase_status,
                "msg_class": first.msg_class,
                "msg": first.msg[:msg_limit],
                "truncated": len(first.msg) > msg_limit,
            }
            out["suspected_location"] = (
                f"可见点 {first.index}（batch {first.index // CASES_PER_BATCH}）"
                if first.index < len(self.visible) else "隐藏点（平台未下发 msg）"
            )
        elif not fail and passed_vis:
            out["diagnosis"] = (
                f"全部 {len(passed_vis)} 个可见点都 Pass，但整体状态是 {self.status}。"
                "说明失败发生在**隐藏点**上，平台对隐藏点不下发 msg，"
                "所以拿不到具体报错。只能靠本地用例覆盖来复现。"
            )
            out["suspected_location"] = "隐藏点（不可见）"
        elif fail and all(c.precision_ratio == 0 for c in fail):
            out["diagnosis"] = (
                f"{len(fail)} 个可见点判定为 {self.status}，precision_ratio 全为 0，"
                "且平台**不下发 msg**。说明输出值与参考值不符（不是崩溃、不是超时）。"
                "平台只给 0/1 的聚合精度比，不给逐元素误差，"
                "必须用本地 50 个用例复现才能定位到具体元素。"
            )
        else:
            out["diagnosis"] = (
                f"{len(fail)} 个可见点判定为 {self.status}，平台未下发 msg。"
                "只能靠本地复现。"
            )

        if self.status == "Wrong Answer":
            pr = [c.precision_ratio for c in self.visible if c.precision_ratio is not None]
            out["precision"] = {
                "visible_ratios": pr,
                "min_ratio": min(pr) if pr else None,
                "n_below_1": sum(1 for x in pr if x < 1),
                "note": "precision_ratio < 1 表示精度超阈值；平台只给 0/1 附近的聚合值，"
                        "不给逐元素误差",
            }
        return out

    def bottlenecks(self, top: int = 10) -> list[dict[str, Any]]:
        rows = [c for c in self.with_timing if c.headroom is not None]
        rows.sort(key=lambda c: c.headroom or 0.0, reverse=True)
        return [c.to_dict() for c in rows[:top]]

    # ═════════════════════════════════════ 输出

    def to_dict(
        self,
        *,
        include_cases: bool = True,
        include_msg: bool = False,
        include_raw: bool = False,
        include_requests: bool = False,
        include_files: bool = False,
    ) -> dict[str, Any]:
        d: dict[str, Any] = {
            "ok": True,

            # ── 提交标识 ──
            "submission": {
                "sid": self.sid,
                "numeric_id": self.numeric_id,
                "status": self.status,
                "terminal": self.terminal,
                "create_time": self.create_time,
                "judge_revision": self.judge_revision,
                "valid": self.valid,
                "public_only": self.public_only,
                "judge_missing_cases": self.judge_missing_cases,
                "can_view_code": self.can_view_code,
                "schema_version": self.schema_version,
                "theory_score": self.theory_score,
                "total_testcase_count": self.total_testcase_count,
            },

            # ── 题目 / 赛题 / 小组 / 账号 ──
            "problem": {
                "id": self.problem_id,
                "num": self.problem_num,
                "name": self.problem_name,
                "title": self.problem_title,
            },
            "contest": {
                "id": self.contest_id,
                "name": self.contest_name,
                "title": self.contest_title,
            },
            "group": {
                "id": self.group_id,
                "name": self.group_name,
                "is_public": self.group_is_public,
            },
            "account": {
                "uid": self.user_id,
                "numeric_id": self.user_numeric_id,
                "nickname": self.user_nickname,
                "lane": self.lane,
            },

            # ── 分数 ──
            "score": {
                "value": _r(self.score, 4),
                "max": TOTAL_MAX,
                "source": self.score_source or None,
                "available": self.score is not None,
                "reason_unavailable": None if self.score is not None else (
                    "提交详情不含 score；榜单接口也没查到本账号记录。"
                    "常见原因：该账号在 team 制赛题里没有队伍，"
                    "提交会被判题并返回逐点耗时，但不进入排行榜，"
                    "因此拿不到榜分、也无法反推隐藏点聚合。"
                ),
            },

            # ── 计数 ──
            "counts": self.counts(),

            # ── 聚合 ──
            "aggregate": {
                "visible": self.visible_stats(),
                "hidden": self.hidden_stats(),
                "projection": self.projections(),
                "batches": self.batches(),
            },

            # ── 计分模型 ──
            "scoring": {
                **scoring.describe(),
                "derived": {
                    "case_scores_visible": self.visible_stats().get("case_score"),
                    "implied_ratio_for_score": _r(
                        scoring.ratio_for_total_score(self.score), 4),
                },
            },

            # ── 量化 ──
            "quantum": self.quantum_report(),

            # ── 客户端计时 ──
            "client": {
                "lane": self.lane,
                "submit_at": self.submit_at,
                "ack_at": self.ack_at,
                "poll_started_at": self.poll_started_at,
                "result_at": self.result_at,
                "ack_latency_ms": (_r((self.ack_at - self.submit_at) * 1000, 1)
                                   if (self.ack_at and self.submit_at) else None),
                "judge_wall_seconds": _r(self.judge_wall_seconds, 3),
                "poll_rounds": self.poll_rounds,
                "http_attempts": self.http_attempts,
                "cooldown_waited_s": _r(self.cooldown_waited, 1),
                "quota_used_before": self.quota_used_before,
                "quota_limit": self.quota_limit,
                "quota_reset_at": self.quota_reset_at,
                "payload_sha256": self.payload_sha256,
                "n_files": self.n_files,
                "n_bytes": self.n_bytes,
            },

            # ── 瓶颈 ──
            "bottlenecks": self.bottlenecks(10),

            # ── 提示 ──
            "guard_warning": self.guard_warning or None,
            "warnings": self.warnings or None,
        }

        ms = self.msg_summary()
        if ms:
            d["msg"] = ms

        fail = self.failure()
        if fail:
            d["failure"] = fail

        if self.ranking is not None:
            d["ranking"] = self.ranking
        if self.context is not None:
            d["context"] = self.context
        if include_cases:
            d["cases"] = [
                c.to_dict(include_msg=include_msg, include_raw=include_raw)
                for c in self.cases
            ]
        if include_files:
            d["files"] = self.files
        if include_requests:
            d["requests"] = self.requests
        if include_raw:
            d["_raw_response"] = _slim_raw(self.raw)
        return d


# ═══════════════════════════════════════════════════════ 配额


@dataclass
class Quota:
    ledger: str = ""
    unit: str = ""
    used: int = 0
    limit: int = 0
    reset_at: str = ""

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)

    @property
    def can_submit(self) -> bool:
        if self.ledger in ("", "null", "None"):
            return False   # ledger=null 是"不可提交"，不是"无限"
        return self.remaining > 0

    def to_dict(self) -> dict[str, Any]:
        import time as _t

        secs = None
        if self.reset_at:
            try:
                from datetime import datetime

                dt = datetime.fromisoformat(self.reset_at.replace("Z", "+00:00"))
                secs = max(0.0, dt.timestamp() - _t.time())
            except Exception:  # noqa: BLE001
                secs = None
        return {
            "ledger": self.ledger,
            "unit": self.unit,
            "used": self.used,
            "limit": self.limit,
            "remaining": self.remaining,
            "can_submit": self.can_submit,
            "reset_at": self.reset_at,
            "seconds_to_reset": round(secs, 1) if secs is not None else None,
        }


# ═══════════════════════════════════════════════════════ 工具


def _r(x: float | None, nd: int = 6) -> float | None:
    if x is None:
        return None
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        return None
    return round(float(x), nd)


def _count(xs: list[str]) -> dict[str, int]:
    o: dict[str, int] = {}
    for x in xs:
        o[x or "?"] = o.get(x or "?", 0) + 1
    return o


def _slim_raw(raw: dict[str, Any]) -> dict[str, Any]:
    """保留原始响应但剥掉大字段（files content / result 明细已有专门结构）."""
    out = {}
    for k, v in (raw or {}).items():
        if k in ("files", "result", "problem", "contest", "group", "user"):
            if k == "files" and isinstance(v, list):
                out["files"] = [
                    {"path": f.get("path"), "key": f.get("key"),
                     "label": f.get("label"), "editable": f.get("editable"),
                     "content_len": len(f.get("content") or "")}
                    for f in v if isinstance(f, dict)
                ]
            else:
                out[k] = v
            continue
        out[k] = v
    return out
