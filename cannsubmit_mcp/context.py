"""外部上下文：赛题分值分布、题目提交量、榜单位置.

这些不是"这次提交的结果"，但决定"这次提交值不值得优化"，所以一起返回。

实测来源：
  /api/problems/{pid}/submission-count          -> {count}
  /api/submissions/contest/{cid}/stats          -> 每队 {score, passCount, attemptCount, submissionCount}
  /api/problems/{pid}/ranking                   -> 榜单行（**注意：行内 result 不含 best_time**）

缓存 300s：contest/stats 是 267KB 的大响应，重复拉没有意义。
"""

from __future__ import annotations

import statistics
import time
from typing import Any

from .errors import CJError
from .http import HttpClient

_CACHE: dict[str, tuple[float, Any]] = {}
TTL = 300.0


def _cached(key: str, fn):
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < TTL:
        return hit[1]
    try:
        val = fn()
    except CJError:
        return None
    _CACHE[key] = (time.time(), val)
    return val


def _pct(sorted_desc: list[float], p: float) -> float | None:
    """第 p 百分位（p=90 表示"90% 的队伍低于此分"）.

    注意：入参是**降序**，所以索引要反着算 —— 用 (1-p) 而不是 p。
    （初版写成 p 直接取索引，导致 p75 < p50，分位数整个反了。）
    """
    if not sorted_desc:
        return None
    n = len(sorted_desc)
    idx = max(0, min(n - 1, int(round((1.0 - p / 100.0) * (n - 1)))))
    return round(sorted_desc[idx], 2)


def _top_n(sorted_desc: list[float], n: int) -> float | None:
    """第 n 高的分数（top1 = 最高分）."""
    if not sorted_desc or n < 1:
        return None
    idx = min(n - 1, len(sorted_desc) - 1)
    return round(sorted_desc[idx], 2)


def contest_context(http: HttpClient, cookie: str, contest_id: str,
                    team_name: str = "") -> dict[str, Any] | None:
    """赛题分值分布 —— 判断"还差多少分才有意义"."""
    if not contest_id:
        return None

    def fetch():
        r = http.get(f"/api/submissions/contest/{contest_id}/stats",
                     cookie=cookie, retries=1, timeout=60)
        b = r.body
        return b if isinstance(b, list) else None

    raw = _cached(f"cstats:{contest_id}", fetch)
    if not raw:
        return None

    scores = sorted([float(x.get("score") or 0.0) for x in raw], reverse=True)
    teams = len(scores)
    out: dict[str, Any] = {
        "n_teams": teams,
        "score_distribution": {
            "max": round(scores[0], 2) if scores else None,
            "p99": _pct(scores, 99),
            "p90": _pct(scores, 90),
            "p75": _pct(scores, 75),
            "p50_median": _pct(scores, 50),
            "p25": _pct(scores, 25),
            "p10": _pct(scores, 10),
            "min": round(scores[-1], 2) if scores else None,
            "mean": round(statistics.fmean(scores), 2) if scores else None,
            "stdev": round(statistics.pstdev(scores), 2) if len(scores) > 1 else None,
        },
        "score_of_rank": {
            f"top{n}": _top_n(scores, n)
            for n in (1, 3, 10, 25, 50, 100) if n <= teams
        },
        "source": f"/api/submissions/contest/{contest_id}/stats",
        "cached_ttl_s": TTL,
    }
    if team_name:
        for x in raw:
            t = x.get("team") or {}
            if t.get("team_name") == team_name:
                my = float(x.get("score") or 0.0)
                # 估算名次：严格大于我的队数 + 1
                rank = 1 + sum(1 for s in scores if s > my)
                out["my_team"] = {
                    "team_name": team_name,
                    "score": round(my, 2),
                    "estimated_team_rank": rank,
                    "percentile_from_top": round(rank / teams * 100, 2) if teams else None,
                    "passCount": x.get("passCount"),
                    "attemptCount": x.get("attemptCount"),
                    "submissionCount": x.get("submissionCount"),
                    "gap_to_top1": round(scores[0] - my, 2) if scores else None,
                    # 正数 = 我比中位数高
                    "gap_to_median": (round(my - _pct(scores, 50), 2)
                                      if _pct(scores, 50) is not None else None),
                    "teams_above_me": rank - 1,
                    "teams_below_me": teams - rank,
                }
                break
    return out


def problem_context(http: HttpClient, cookie: str, problem_id: str) -> dict[str, Any] | None:
    if not problem_id:
        return None

    def fetch():
        r = http.get(f"/api/problems/{problem_id}/submission-count",
                     cookie=cookie, retries=1)
        b = r.body
        if isinstance(b, dict):
            return (b.get("data") or {}).get("count") or b.get("count")
        return None

    n = _cached(f"subcount:{problem_id}", fetch)
    if n is None:
        return None
    return {"total_submissions": n, "source": f"/api/problems/{problem_id}/submission-count"}


def build(http: HttpClient, cookie: str, *, problem_id: str, contest_id: str,
          team_name: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    p = problem_context(http, cookie, problem_id)
    if p:
        out["problem"] = p
    c = contest_context(http, cookie, contest_id, team_name)
    if c:
        out["contest"] = c
    return out
