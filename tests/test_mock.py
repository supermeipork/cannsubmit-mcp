"""Mock 服务端全链路测试 —— 不碰真平台.

覆盖: submit 回执 / result 轮询 / 幂等 / 白名单 / 配额 / 429 / 5xx / 持久化 / 量化

跑法: PYTHONPATH=. python3 tests/test_mock.py
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from cannsubmit_mcp.client import CJClient
from cannsubmit_mcp.config import Account, Config, Lane
from cannsubmit_mcp.errors import BusyError, CooldownError, QuotaError, ServerError

SID = "6b1bff0585ad43bbe08ba4ef"
PID = "6ad9878b3ff2fef7e8fe31c1"
UID = "6a1ee55a05b7e333410f769f"

STATE: dict[str, Any] = {
    "mode": "ok", "cooldown_left": 0, "used": 10, "limit": 50,
    "polls": 0, "poll_needed": 3, "submits": 0, "last_payload": None,
    "final_status": "Pass", "final_msg": "",
}

R: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, note: str = "") -> None:
    R.append((name, cond, note))
    print(f"  {'\033[32m✓\033[0m' if cond else '\033[31m✗\033[0m'} {name}"
          + (f"  [{note}]" if note else ""))


def cases() -> list[dict[str, Any]]:
    out = []
    for i in range(50):
        if i < 5:
            st = STATE["final_status"]
            out.append({
                "testcase_id": f"tc{i}", "testcase_status": st,
                "time": 3.6 + i * 0.07,
                "best_time": 3.5833333333333335,
                "precision_ratio": 1, "score": 0, "type": "default",
                "msg": (STATE["final_msg"] if i == 0 and st != "Pass" else ""),
            })
        else:
            out.append({
                "testcase_id": f"tc{i}", "testcase_status": "Hidden",
                "time": None, "best_time": None, "precision_ratio": None,
                "score": None, "type": "hidden", "msg": "",
            })
    return out


def detail() -> dict[str, Any]:
    return {
        "_id": SID, "ID": 1898072, "user_id": UID, "problem_id": PID,
        "status": STATE["final_status"],
        "create_time": "2026-12-11T13:47:49.378Z",
        "judge_revision": 0, "public_only": False, "judge_missing_cases": False,
        "valid": True, "theory_score": 0, "total_testcase_count": 50, "__v": 0,
        "can_view_code": True,
        "result": cases(),
        "problem": {"_id": PID, "ID": 2323, "title": "ConfusionTransposeD",
                    "name": "confusiontransposed"},
        "contest": {"_id": "6a9e2d04bf41025d60f21804", "name": "ict",
                    "title": "第十一届华为ICT大赛"},
        "group": {"_id": "69c8ffcea2bcbfa3591f481e", "name": "public",
                  "title": "公共小组", "is_public": True},
        "user": {"_id": UID, "ID": 891, "nickname": "meipork"},
        "files": [{"path": "op_kernel/ct.cpp", "content": "x", "editable": True},
                  {"path": "op_host/ct_tiling.cpp", "content": "yy", "editable": True}],
        "tiling_h": "abc", "tiling_key_h": "", "tiling_key_cpp": "",
        "host_cpp": "host", "kernel_cpp": "kernel",
    }


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _s(self, code: int, body: Any):
        raw = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        p = self.path
        if p.startswith("/api/me/overview"):
            return self._s(200, {"profile": {"_id": UID, "ID": 891,
                                            "nickname": "meipork"}, "stats": {}})
        if "/submission-quota" in p:
            used = STATE["limit"] if STATE["mode"] == "quota" else STATE["used"]
            return self._s(200, {"ledger": "open", "unit": "user", "used": used,
                                 "limit": STATE["limit"],
                                 "reset_at": "2026-12-11T16:00:00.000Z"})
        if "/ranking" in p:
            rows = [{
                "rank": 12, "user_id": UID,
                "user": {"_id": UID, "nickname": "meipork", "ID": 891},
                "team": {"team_name": "深圳职业技术大学代表队"},
                "submission_id": SID, "status": STATE["final_status"],
                "create_time": "2026-12-11T13:47:49.378Z", "score": 74.32,
                "result": cases(),
            }]
            if "size=3" in p:
                rows = [{"rank": 1, "user": {"nickname": "phdexe"},
                         "score": 85.77, "result": cases()}] + rows
            return self._s(200, {"total": 750, "pages": 1, "current": 1,
                                 "size": 20, "rows": rows})
        if p.startswith("/api/submissions/"):
            STATE["polls"] += 1
            if STATE["polls"] < STATE["poll_needed"]:
                d = detail()
                d["status"] = "Running"
                d["result"] = []
                return self._s(200, d)
            return self._s(200, detail())
        if p.startswith("/api/announcements"):
            return self._s(200, [])
        return self._s(404, {"message": "not found"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path.startswith("/api/submissions/submit"):
            STATE["submits"] += 1
            STATE["last_payload"] = body
            if STATE["mode"] == "cooldown" and STATE["cooldown_left"] > 0:
                STATE["cooldown_left"] -= 1
                return self._s(429, {"code": 429, "message": "提交过于频繁",
                                     "data": {"retry_after_seconds": 1}})
            if STATE["mode"] == "cooldown_long":
                return self._s(429, {"code": 429, "message": "提交过于频繁",
                                     "data": {"retry_after_seconds": 180}})
            if STATE["mode"] == "quota":
                return self._s(429, {"code": 429, "message": "今日次数已达上限",
                                     "data": {"reason": "daily_limit",
                                              "used": 50, "limit": 50}})
            if STATE["mode"] == "500":
                return self._s(500, {"message": "internal error"})
            STATE["polls"] = 0
            return self._s(200, {"code": 0, "data": {"submissionId": SID}})
        if self.path.startswith("/api/users/login"):
            return self._s(200, {"_id": UID, "ID": 891, "nickname": "meipork"})
        return self._s(404, {"message": "not found"})


FILES = [
    {"path": "op_host/ct_tiling.cpp",
     "content": "static ge::graphStatus T(gert::TilingContext* c){return ge::GRAPH_SUCCESS;}\n"},
    {"path": "op_kernel/ct.cpp", "content": "__aicore__ void k(){}\n"},
    {"path": "op_kernel/ct.h", "content": "#pragma once\n"},
]

_MADE = {"n": 0, "first": ""}


def mk(port: int, *, shared: bool = False) -> CJClient:
    cfg = Config(base_url=f"http://127.0.0.1:{port}")
    if shared:
        cfg.state_dir = __import__("pathlib").Path(_MADE["first"])
    else:
        _MADE["n"] += 1
        st = __import__("pathlib").Path(f"/tmp/cs_mock_{_MADE['n']}")
        if not _MADE["first"]:
            _MADE["first"] = str(st)
        cfg.state_dir = st
    cfg.precheck_quota = True
    cfg.cooldown_seconds = 0.5
    cfg.cooldown_margin = 0.2
    cfg.poll_initial = 0.05
    cfg.poll_max = 0.1
    cfg.poll_deadline = 10
    cfg.max_retries = 2
    cfg.idempotency_window = 0.0
    cfg.lanes = {"agy": Lane(name="agy",
                             account=Account(cookie="fake.cookie", uid=UID,
                                             nickname="meipork"),
                             problem_id=PID)}
    cfg.default_lane = "agy"
    import shutil

    if not shared:
        shutil.rmtree(cfg.state_dir, ignore_errors=True)
    return CJClient(cfg)


def run() -> int:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"mock :{port}\n")

    try:
        print("[1] submit 回执")
        STATE.update(mode="ok", polls=0, submits=0, poll_needed=3)
        c = mk(port)
        rc = c.submit(FILES, problem_id=PID, wait_cooldown=False)
        check("ok", rc["ok"])
        check("有 sid", rc["sid"] == SID)
        check("ack_latency_ms", isinstance(rc["ack_latency_ms"], (int, float)),
              f"{rc['ack_latency_ms']}ms")
        check("payload 指纹", len(rc["payload"]["sha256"]) == 64)
        check("文件清单 3 项", len(rc["payload"]["files"]) == 3)
        check("清单含 bytes/lines/sha", all(
            {"bytes", "lines", "sha256"} <= set(f) for f in rc["payload"]["files"]))
        check("quota 前后", rc["quota"]["used_before"] == 10
              and rc["quota"]["used_after"] == 11)
        check("剩余配额", rc["quota"]["remaining_after"] == 39)
        check("cooldown 信息", rc["cooldown"]["next_allowed_in_s"] == 0.7)
        check("有 next 提示", "result(" in (rc["next"] or ""))
        check("未发轮询", STATE["polls"] == 0, f"polls={STATE['polls']}")
        check("requests 日志", len(rc["requests"]) >= 2, f"{len(rc['requests'])} 条")

        print("\n[2] result 轮询到终态")
        sub = c.result(SID, wait=True, with_ranking=False)
        check("status=Pass", sub.status == "Pass", sub.status)
        check("50 点", len(sub.cases) == 50)
        check("轮询 ≥2 轮", sub.poll_rounds >= 2, f"{sub.poll_rounds}")
        check("already terminal", sub.terminal)
        check("有 create_time", bool(sub.create_time))
        d = sub.to_dict(include_cases=True)
        check("顶层齐全", {"submission", "aggregate", "quantum", "client",
                          "bottlenecks", "cases"} <= set(d))
        check("submission 子键", {"sid", "status", "judge_revision", "valid",
                                 "public_only", "theory_score"} <= set(d["submission"]))
        check("problem.num=2323", d["problem"]["num"] == 2323)
        check("contest 有 title", bool(d["contest"]["title"]))
        check("group.is_public", d["group"]["is_public"] is True)
        check("account.nickname", d["account"]["nickname"] == "meipork")
        check("code_view 5 项", len(sub.code_view) == 5)
        check("files 回显 2", len(sub.files) == 2)

        print("\n[3] 量化与公式")
        qr = d["quantum"]
        check("ticks_per_us=6000", qr["ticks_per_us"] == 6000)
        check("quantum_ps≈166.667", abs(qr["quantum_ps"] - 166.667) < 0.001,
              str(qr["quantum_ps"]))
        check("全部对齐", qr["all_aligned"] is True, f"检查 {qr['checked']}")
        c0 = d["cases"][0]
        check("case_score 自洽", abs(c0["case_score"] - 100/(1+__import__("math").log(3.6/3.5833333333333335)/__import__("math").log(1.5))) < 1e-4,
              str(c0["case_score"]))
        check("headroom 自洽", abs(c0["headroom"] - (100 - c0["case_score"])/50) < 1e-5)
        check("sensitivity<0", c0["sensitivity_pt_per_us"] < 0,
              str(c0["sensitivity_pt_per_us"]))
        check("batch/pos 正确", c0["batch"] == 0 and c0["pos_in_batch"] == 0)
        check("case7 → batch1/pos2",
              d["cases"][7]["batch"] == 1 and d["cases"][7]["pos_in_batch"] == 2)

        print("\n[4] 隐藏反推")
        check("hidden.derivable", d["aggregate"]["hidden"]["derivable"] is True,
              "score 由榜单补分（与 with_ranking 无关）")
        sub2 = c.result(SID, wait=False, with_ranking=True)
        d2 = sub2.to_dict(include_cases=False)
        check("补到榜分", sub2.score == 74.32, str(sub2.score))
        check("score_source=ranking", sub2.score_source == "ranking")
        h = d2["aggregate"]["hidden"]
        check("可推导", h["derivable"] is True)
        vs = d2["aggregate"]["visible"]["case_score_sum"]
        tot = (vs + h["case_score_sum"]) / 50
        check("总分自洽", abs(tot - 74.32) < 1e-6, f"{tot:.6f}")
        check("implied_ratio>1", h["implied_ratio"] > 1, str(h["implied_ratio"]))
        check("估算耗时", h["estimated_time_mean_us"] is not None,
              str(h["estimated_time_mean_us"]))
        check("ranking.top1", d2.get("ranking", {}).get("top1") is not None)
        check("gap_to_top1", "gap_to_top1" in (d2.get("ranking") or {}),
              str((d2.get("ranking") or {}).get("gap_to_top1")))

        print("\n[5] 每批切片")
        bs = d["aggregate"]["batches"]
        check("10 批", len(bs) == 10)
        check("批0 全可见", bs[0]["n_visible"] == 5)
        check("批1 全隐藏", bs[1]["n_visible"] == 0)
        check("批0 有 case_score_sum", bs[0]["case_score_sum"] is not None)

        print("\n[6] 幂等")
        c.cfg.idempotency_window = 300
        try:
            c.submit(FILES, problem_id=PID, wait_cooldown=True)
            check("应拒绝", False)
        except BusyError:
            check("拒绝重复", True)
        STATE.update(polls=0)
        rc2 = c.submit(FILES, problem_id=PID, wait_cooldown=True, force=True)
        check("force 绕过", rc2["ok"])

        print("\n[7] 白名单（本地，不发请求）")
        before = STATE["submits"]
        for label, bad in [
            ("main()", [{"path": "op_kernel/x.cpp", "content": "int main(){return 0;}"}]),
            ("路径", [{"path": "src/x.cpp", "content": "void f(){}"}]),
            ("扩展名", [{"path": "op_kernel/x.py", "content": "print(1)"}]),
            ("超大小", [{"path": "op_kernel/b.cpp", "content": "x" * (512 * 1024 + 1)}]),
            ("超数量", [{"path": f"op_kernel/f{i}.cpp", "content": ""} for i in range(21)]),
        ]:
            try:
                c.submit(bad, problem_id=PID, wait_cooldown=False)
                check(f"拦 {label}", False)
            except Exception:  # noqa: BLE001
                check(f"拦 {label}", True)
        check("全程未发提交", STATE["submits"] == before, str(STATE["submits"]))

        print("\n[8] 配额耗尽")
        STATE.update(mode="quota", submits=0)
        c8 = mk(port)
        b8 = STATE["submits"]
        try:
            c8.submit(FILES, problem_id=PID, wait_cooldown=False)
            check("应拒绝", False)
        except QuotaError as e:
            check("QuotaError", True, f"{e.used}/{e.limit}")
        check("未发请求", STATE["submits"] == b8)

        print("\n[9] 429 短冷却自动重试")
        STATE.update(mode="cooldown", cooldown_left=1, polls=0, submits=0)
        c9 = mk(port)
        t0 = time.time()
        r9 = c9.submit(FILES, problem_id=PID, wait_cooldown=False)
        check("最终成功", r9["ok"])
        check("确实等待", time.time() - t0 >= 1.0, f"{time.time()-t0:.1f}s")
        check("≥2 次请求", STATE["submits"] >= 2, str(STATE["submits"]))

        print("\n[10] 429 长冷却立即抛出")
        STATE.update(mode="cooldown_long", submits=0)
        c10 = mk(port)
        t0 = time.time()
        try:
            c10.submit(FILES, problem_id=PID, wait_cooldown=False)
            check("应抛出", False)
        except CooldownError as e:
            dt = time.time() - t0
            check("抛出 CooldownError", True, f"retry_after={e.retry_after}")
            check("未阻塞", dt < 20, f"{dt:.1f}s")
            check("retry_after=180", abs(e.retry_after - 180) < 1)
        check("只打 1 次", STATE["submits"] == 1, str(STATE["submits"]))

        print("\n[11] 5xx 重试")
        STATE.update(mode="500", submits=0)
        c11 = mk(port)
        try:
            c11.submit(FILES, problem_id=PID, wait_cooldown=False)
            check("应失败", False)
        except ServerError:
            check("ServerError", True, f"重试 {STATE['submits']} 次")
        check("有重试", STATE["submits"] >= 2, str(STATE["submits"]))

        print("\n[12] 失败消息回传")
        STATE.update(mode="ok", polls=0, submits=0, poll_needed=1,
                     final_status="Compile Error",
                     final_msg="error: 'zzz' was not declared in this scope\n line 42")
        c12 = mk(port)
        sub12 = c12.result(c12.submit(FILES, problem_id=PID,
                                      wait_cooldown=False)["sid"],
                           wait=True, with_ranking=False)
        check("status=Compile Error", sub12.status == "Compile Error", sub12.status)
        check("msg_class=compile", sub12.cases[0].to_dict()["msg_class"] == "compile")
        ms = sub12.msg_summary()
        check("msg_summary 有内容", "was not declared" in ms)
        check("to_dict 带 msg", "msg" in sub12.to_dict())
        STATE.update(final_status="Pass", final_msg="")

        print("\n[13] 持久化")
        c13 = mk(port, shared=True)
        rec = c13.store.get_submission(SID)
        check("入库", rec is not None)
        check("记录状态", rec and rec["status"] in (
            "Pass", "Compile Error", "Submitted"), str(rec and rec["status"]))
        check("历史可查", len(c13.history("agy", None, 5)) >= 1)

    finally:
        srv.shutdown()

    ok = sum(1 for _, x, _ in R if x)
    print(f"\n{'='*62}\n通过 {ok}/{len(R)}")
    if ok != len(R):
        print("失败项:")
        for n, x, note in R:
            if not x:
                print(f"  - {n} [{note}]")
    return 0 if ok == len(R) else 1


if __name__ == "__main__":
    raise SystemExit(run())
