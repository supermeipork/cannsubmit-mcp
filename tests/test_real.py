"""真实数据验证：用平台抓下来的真实响应检验返回参数是否"多、精、全"。

跑法: PYTHONPATH=. python3 tests/test_real.py
"""

from __future__ import annotations

import glob
import json
import os

from cannsubmit_mcp.client import CJClient
from cannsubmit_mcp.config import Config
from cannsubmit_mcp.models import Submission

RUNS = "/home/meipo/cann/runs"

R: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, note: str = "") -> None:
    R.append((name, cond, note))
    print(f"  {'\033[32m✓\033[0m' if cond else '\033[31m✗\033[0m'} {name}"
          + (f"  [{note}]" if note else ""))


def load(path: str) -> Submission | None:
    body = json.load(open(path, encoding="utf-8"))
    if isinstance(body.get("data"), dict) and "status" in body["data"]:
        body = body["data"]
    if not isinstance(body.get("result"), list) or not body["result"]:
        return None
    c = CJClient.__new__(CJClient)      # 不联网
    s = Submission(sid=str(body.get("_id") or path), lane="test")
    c._fill(s, body)                    # noqa: SLF001
    return s


def find_ict() -> list[tuple[str, Submission]]:
    out = []
    for f in sorted(glob.glob(f"{RUNS}/**/*.res.json", recursive=True)):
        try:
            s = load(f)
        except Exception:  # noqa: BLE001
            continue
        if s and s.problem_num == 2323 and len([c for c in s.visible if c.time]) >= 5:
            out.append((f, s))
    return out


def main() -> int:
    files = find_ict()
    if not files:
        print("找不到真实样本")
        return 1
    path, s = files[0]
    print(f"[1] 解析真实响应  源: {os.path.basename(path)}")
    check("problem_num=2323", s.problem_num == 2323, str(s.problem_num))
    check("total=50", s.total_testcase_count == 50)
    check("cases=50", len(s.cases) == 50, str(len(s.cases)))
    check("可见 5", len(s.visible) == 5)
    check("隐藏 45", len(s.hidden) == 45)
    check("status=Pass", s.status == "Pass", s.status)

    # ── 平台原始字段是否都留住了
    print("\n[2] 平台原始字段完整性")
    check("numeric_id", s.numeric_id is not None, str(s.numeric_id))
    check("judge_revision", s.judge_revision is not None, str(s.judge_revision))
    check("valid", s.valid is not None, str(s.valid))
    check("public_only", s.public_only is not None, str(s.public_only))
    check("judge_missing_cases", s.judge_missing_cases is not None)
    check("theory_score", s.theory_score is not None)
    check("schema_version(__v)", s.schema_version is not None, str(s.schema_version))
    check("can_view_code", s.can_view_code is not None)
    check("contest_name", bool(s.contest_name), s.contest_name or "")
    check("group_name", bool(s.group_name), s.group_name or "")
    check("user_nickname", bool(s.user_nickname), s.user_nickname or "")
    check("code_view 5 项", len(s.code_view) == 5, str(sorted(s.code_view)))
    check("files 回显", len(s.files) > 0, f"{len(s.files)} 个")

    # ── 量化
    print("\n[3] 量化校验（1/6000 µs）")
    q = s.quantum_report()
    print(f"      ticks_per_us={q['ticks_per_us']}  quantum={q['quantum_ps']}ps")
    check("全部对齐", q["all_aligned"] is True, f"检查 {q['checked']} 点")
    check("无错位", q["n_misaligned"] == 0)
    check("残差为 0", (q["max_residual_us"] or 0) < 1e-12, str(q["max_residual_us"]))
    c0 = s.cases[0]
    check("ticks 为整数", isinstance(c0.time_ticks, int), str(c0.time_ticks))
    check("ticks 回算正确", abs(c0.time_ticks / 6000 - c0.time) < 1e-12,
          f"{c0.time_ticks}/6000={c0.time_ticks/6000:.6f}")

    # ── 单测点字段
    print("\n[4] 单测点字段")
    d0 = c0.to_dict()
    need = {
        "index", "testcase_id", "type", "status", "verdict", "hidden", "visible",
        "batch", "pos_in_batch", "time_us", "best_time_us", "time_ticks",
        "best_ticks", "delta_ticks", "quantum_aligned", "precision_ratio",
        "precision_ok", "ratio", "ratio_pct", "case_score", "case_score_pct", "contribution",
        "headroom", "gap_pct", "us_to_max", "us_to_max_ticks",
        "sensitivity_pt_per_us", "at_tbest", "headroom_rank", "time_rank",
        "platform_score", "msg_len", "msg_class",
        "case_score", "case_score_pct",
    }
    missing = need - set(d0)
    check("字段齐全", not missing, f"缺 {sorted(missing)}" if missing else f"{len(need)} 项")
    check("batch 正确", d0["batch"] == 0 and d0["pos_in_batch"] == 0)
    check("case5 属 batch1", s.cases[5].to_dict()["batch"] == 1)
    import math as _m
    exp_cs = 100.0 if c0.time <= c0.best_time else 100.0/(1+_m.log(c0.time/c0.best_time)/_m.log(1.5))
    check("case_score 对数公式自洽", abs(c0.case_score - exp_cs) < 1e-9,
          f"{c0.case_score:.4f}")
    check("contribution = cs/50", abs(c0.contribution - c0.case_score/50) < 1e-9)
    check("headroom 自洽", abs(c0.headroom - (100-c0.case_score)/50) < 1e-9)
    check("delta_ticks 正确",
          c0.delta_ticks == c0.time_ticks - c0.best_ticks)
    check("headroom_rank 已填", c0.headroom_rank is not None, str(c0.headroom_rank))

    # ── 隐藏点必须诚实
    print("\n[5] 隐藏点诚实性")
    h = s.cases[5].to_dict()
    check("time 为 null", h["time_us"] is None)
    check("best 为 null", h["best_time_us"] is None)
    check("case_score 为 null", h["case_score"] is None)
    check("hidden=true", h["hidden"] is True)
    check("verdict 说明原因", "未下发" in h["verdict"], h["verdict"])

    # ── 聚合
    print("\n[6] 聚合统计")
    agg = s.visible_stats()
    for k in ("time_us", "best_time_us", "overhead_us", "ratio", "case_score", "headroom"):
        st = agg.get(k) or {}
        check(f"{k} 统计完整",
              all(x in st for x in ("n", "sum", "mean", "median", "min", "max",
                                    "std", "cv_pct")),
              f"mean={st.get('mean')}")
    check("case_score_sum", agg["case_score_sum"] is not None, str(agg["case_score_sum"]))
    check("overhead_sum_ticks", agg["overhead_sum_ticks"] is not None,
          str(agg["overhead_sum_ticks"]))
    check("worst_case 已定位", agg["worst_case"] is not None,
          str(agg["worst_case"]["index"]) if agg["worst_case"] else "")
    check("n_at_tbest", agg["n_at_tbest"] is not None, str(agg["n_at_tbest"]))

    print("\n[7] 每批切片（5 点一批）")
    bs = s.batches()
    check("10 批", len(bs) == 10, str(len(bs)))
    check("批 0 有 5 点", bs[0]["n"] == 5)
    check("批 0 全可见", bs[0]["n_visible"] == 5)
    check("批 1 全隐藏", bs[1]["n_visible"] == 0)
    check("批 0 有 case_score_sum", bs[0]["case_score_sum"] is not None)

    # ── 隐藏反推
    print("\n[8] 隐藏 45 点聚合反推")
    s.score = 85.77
    s.score_source = "ranking_test"
    hst = s.hidden_stats()
    check("可推导", hst["derivable"] is True)
    check("case_score_sum 有值", hst["case_score_sum"] is not None, str(hst["case_score_sum"]))
    check("case_score_mean ∈ (0,100)", 0 < (hst["case_score_mean"] or 0) <= 100,
          str(hst["case_score_mean"]))
    check("implied_ratio > 1", (hst["implied_ratio"] or 0) > 1, str(hst["implied_ratio"]))
    check("估算耗时", hst["estimated_time_mean_us"] is not None,
          str(hst["estimated_time_mean_us"]))
    vs = agg["case_score_sum"]
    tot = (vs + hst["case_score_sum"]) / 50
    check("总分自洽", abs(tot - 85.77) < 1e-6, f"{tot:.4f}")
    print(f"      Σvis={vs:.4f}  Σhid={hst['case_score_sum']:.4f}  "
          f"均值分={(vs+hst['case_score_sum'])/50:.4f}  "
          f"implied_ratio={hst['implied_ratio']:.4f}")

    print("\n[9] 投影")
    pj = s.projections()
    check("score_if_visible_at_tbest", pj.get("score_if_visible_at_tbest") is not None,
          str(pj.get("score_if_visible_at_tbest")))
    check("headroom_concentration",
          pj.get("headroom_concentration") is not None,
          str(pj["headroom_concentration"]["top1_pct"]) + "%"
          if pj.get("headroom_concentration") else "")

    # ── 完整 to_dict
    print("\n[10] 完整返回结构")
    full = s.to_dict(include_cases=True, include_msg=True, include_raw=True)
    top = {"ok", "submission", "problem", "contest", "group", "account", "score",
           "counts", "aggregate", "quantum", "client", "bottlenecks",
           "guard_warning", "warnings", "cases"}
    check("顶层键齐全", top <= set(full), f"缺 {sorted(top - set(full))}")
    check("cases 50", len(full["cases"]) == 50)
    txt = json.dumps(full, ensure_ascii=False)
    check("体积合理(<400KB)", len(txt) < 400_000, f"{len(txt)//1024} KB")
    out = f"/tmp/cannsubmit_sample.json"
    open(out, "w", encoding="utf-8").write(json.dumps(full, ensure_ascii=False, indent=1))
    print(f"      样本已存 {out} ({os.path.getsize(out)//1024} KB)")

    ok = sum(1 for _, c, _ in R if c)
    print(f"\n{'='*62}\n通过 {ok}/{len(R)}")
    if ok != len(R):
        print("失败项:")
        for n, c, note in R:
            if not c:
                print(f"  - {n} [{note}]")
    return 0 if ok == len(R) else 1


if __name__ == "__main__":
    raise SystemExit(main())
