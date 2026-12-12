"""客户端：submit（上传）与 result（返回）.

`submit` 只负责把代码送上去并拿回回执；
`result` 负责把结果拉全、算尽、补齐。
两者职责严格分开 —— 这样"上传"永远快且幂等，"返回"可以反复调、越调越全。
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Callable

from .auth import Authenticator, parse_cookie
from .config import Config, Lane
from .errors import (
    AuthError,
    BusyError,
    CJError,
    ConfigError,
    CooldownError,
    QuotaError,
    ValidationError,
)
from .http import HttpClient
from .models import Case, Quota, Submission

MAIN_PATTERNS = ("int main(", "int main (", "int main(int", "void main(")


# ═══════════════════════════════════════════ 白名单校验（本地，不发请求）


def validate(files: list[dict[str, Any]], cfg: Config) -> dict[str, Any]:
    errs: list[str] = []
    warns: list[str] = []

    if not files:
        raise ValidationError("files 为空")
    if len(files) > cfg.max_files:
        errs.append(f"文件数 {len(files)} > 上限 {cfg.max_files}")

    total = 0
    seen: set[str] = set()
    manifest: list[dict[str, Any]] = []

    for f in files:
        if not isinstance(f, dict):
            errs.append("files 元素必须是 {path, content}")
            continue
        path = str(f.get("path") or "").strip().lstrip("/")
        content = f.get("content")
        if not path:
            errs.append("存在空 path")
            continue
        if path in seen:
            errs.append(f"重复路径 {path}")
        seen.add(path)
        if not path.startswith(cfg.allowed_prefixes):
            errs.append(f"路径不在白名单 {cfg.allowed_prefixes}: {path}")
        if not path.endswith(cfg.allowed_exts):
            errs.append(f"扩展名不在白名单 {cfg.allowed_exts}: {path}")
        if not isinstance(content, str):
            errs.append(f"{path} content 非字符串")
            continue
        n = len(content.encode("utf-8"))
        total += n
        if n > cfg.max_file_bytes:
            errs.append(f"{path} 大小 {n} > {cfg.max_file_bytes}")
        for p in MAIN_PATTERNS:
            if p in content:
                errs.append(
                    f"{path} 含入口函数 '{p.strip()}' —— kernel 由平台包入口 "
                    "cannjudge_entry_run_kernel，禁止自带 main"
                )
        manifest.append({
            "path": path,
            "bytes": n,
            "lines": content.count("\n") + 1,
            "sha256": hashlib.sha256(content.encode()).hexdigest()[:16],
        })

    if not any(p.startswith("op_kernel/") for p in seen):
        warns.append("缺 op_kernel/ 实现")
    if not any("tiling" in p.lower() for p in seen):
        warns.append("缺 *tiling*.cpp")

    if errs:
        raise ValidationError("; ".join(errs[:8]),
                              detail={"errors": errs, "warnings": warns})
    return {"n_files": len(files), "n_bytes": total,
            "warnings": warns, "manifest": sorted(manifest, key=lambda m: m["path"])}


def payload_sha(problem_id: str, files: list[dict[str, Any]]) -> str:
    h = hashlib.sha256()
    h.update(problem_id.encode())
    for f in sorted(files, key=lambda x: str(x.get("path"))):
        h.update(str(f.get("path")).encode())
        h.update(b"\0")
        h.update(str(f.get("content")).encode())
        h.update(b"\0")
    return h.hexdigest()


# ═══════════════════════════════════════════ 客户端


class CJClient:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.http = HttpClient(
            cfg.base_url,
            timeout=cfg.timeout,
            connect_timeout=cfg.connect_timeout,
            max_retries=cfg.max_retries,
            verify_tls=cfg.verify_tls,
            user_agent=cfg.user_agent,
        )
        self.auth = Authenticator(self.http, cfg.base_url)
        from .store import Store

        self.store = Store(cfg.db_path())
        self._cookie_cache: dict[str, str] = {}
        self._log: list[dict[str, Any]] = []

    # ───────────────────────────── 请求日志

    def _log_req(self, method: str, path: str, status: int, ms: float, attempts: int):
        self._log.append({
            "method": method, "path": path, "status": status,
            "ms": round(ms, 1), "attempts": attempts,
            "at": round(time.time(), 3),
        })

    def take_log(self) -> list[dict[str, Any]]:
        out, self._log = self._log, []
        return out

    def _get(self, path: str, cookie: str, **kw):
        t0 = time.time()
        r = self.http.get(path, cookie=cookie, **kw)
        self._log_req("GET", path, r.status, (time.time() - t0) * 1000, r.attempts)
        return r

    def _post(self, path: str, cookie: str, body: Any, **kw):
        t0 = time.time()
        r = self.http.post(path, cookie=cookie, json_body=body, **kw)
        self._log_req("POST", path, r.status, (time.time() - t0) * 1000, r.attempts)
        return r

    # ───────────────────────────── 账号

    def cookie(self, lane: Lane) -> str:
        ck = self._cookie_cache.get(lane.name) or lane.account.cookie
        if not ck:
            if lane.account.email and lane.account.password and lane.auto_login:
                ck = self._login(lane)
            else:
                raise ConfigError(
                    f"lane '{lane.name}' 无 cookie；用 set_cookie 注入，或配 email+password"
                )
        info = parse_cookie(ck)
        if info.is_expired(margin=120) and lane.account.password and lane.auto_login:
            ck = self._login(lane)
        self._cookie_cache[lane.name] = ck
        lane.account.cookie = ck
        if info.uid and not lane.account.uid:
            lane.account.uid = info.uid
        return ck

    def _login(self, lane: Lane) -> str:
        ck = self.auth.login(lane.account.email or lane.account.uid,
                            lane.account.password)
        self._cookie_cache[lane.name] = ck
        lane.account.cookie = ck
        uid = parse_cookie(ck).uid
        if uid:
            lane.account.uid = uid
        self.store.event(lane.name, "login", {"uid": uid})
        return ck

    def set_cookie(self, lane_name: str | None, cookie: str, *, verify: bool = True,
                   remember: bool = True) -> dict[str, Any]:
        lane = self.cfg.lane(lane_name)
        ck = (cookie or "").strip()
        if ck.lower().startswith("cannjudge_auth="):
            ck = ck.split("=", 1)[1]
        info = parse_cookie(ck)
        if not info.valid_structure:
            raise AuthError("cookie 结构不合法（应为 base64url(payload).base64url(sig)）")

        old = lane.account.cookie
        lane.account.cookie = ck
        self._cookie_cache[lane.name] = ck
        if info.uid:
            lane.account.uid = info.uid

        out: dict[str, Any] = {"ok": True, "lane": lane.name, "cookie": info.to_dict()}
        if verify:
            try:
                prof = self.auth.verify(ck)
                out["verified"] = True
                out["nickname"] = prof.get("nickname")
                out["numeric_id"] = prof.get("ID")
                if prof.get("nickname"):
                    lane.account.nickname = str(prof["nickname"])
            except CJError as e:
                lane.account.cookie = old
                if old:
                    self._cookie_cache[lane.name] = old
                return {"ok": False, "lane": lane.name, "rolled_back": True,
                        "error": e.to_dict()["error"]}
        if remember:
            self._remember_cookie(lane.name, ck)
        self.store.event(lane.name, "set_cookie", {"uid": info.uid})
        return out

    def _remember_cookie(self, lane: str, ck: str) -> None:
        """把 cookie 写回配置文件，重启后不用重填."""
        p = self.cfg.config_path
        if not p or not p.exists():
            return
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            raw.setdefault("lanes", {}).setdefault(lane, {}).setdefault("account", {})
            raw["lanes"][lane]["account"]["cookie"] = ck
            p.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    def whoami(self, lane_name: str | None = None) -> dict[str, Any]:
        lane = self.cfg.lane(lane_name)
        ck = self.cookie(lane)
        prof = self.auth.verify(ck)
        return {"ok": True, "lane": lane.name, **prof,
                "cookie": parse_cookie(ck).to_dict()}

    # ───────────────────────────── 配额 / 冷却

    def quota(self, problem_id: str, lane_name: str | None = None) -> Quota:
        lane = self.cfg.lane(lane_name)
        ck = self.cookie(lane)
        pid = problem_id or lane.problem_id
        if not pid:
            raise ConfigError("需要 problem_id")
        r = self._get(f"/api/problems/{pid}/submission-quota", ck, retries=1)
        b = r.body if isinstance(r.body, dict) else {}
        q = Quota(ledger=str(b.get("ledger")), unit=str(b.get("unit") or ""),
                  used=int(b.get("used") or 0), limit=int(b.get("limit") or 0),
                  reset_at=str(b.get("reset_at") or ""))
        self.store.quota_set(lane.name, ledger=q.ledger, used=q.used,
                             limit=q.limit, reset_at=q.reset_at)
        return q

    def cooldown_left(self, lane_name: str) -> float:
        last, _ = self.store.last_submit(lane_name)
        if not last:
            return 0.0
        need = self.cfg.cooldown_seconds + self.cfg.cooldown_margin
        return max(0.0, need - (time.time() - last))

    # ───────────────────────────── 榜单

    def my_row(self, problem_id: str, lane: Lane) -> dict[str, Any] | None:
        ck = self.cookie(lane)
        nick = lane.account.nickname
        if not nick:
            try:
                nick = str(self.whoami(lane.name).get("nickname") or "")
                lane.account.nickname = nick
            except CJError:
                return None
        if not nick:
            return None
        from urllib.parse import quote

        try:
            r = self._get(
                f"/api/problems/{problem_id}/ranking?q={quote(nick, safe='')}",
                ck, retries=1,
            )
        except CJError:
            return None
        rows = (r.body.get("rows") if isinstance(r.body, dict) else None) or []
        for row in rows:
            u = row.get("user") or row.get("submitter") or {}
            if u.get("nickname") == nick:
                return row
        return rows[0] if len(rows) == 1 else None

    def ranking_context(self, problem_id: str, lane: Lane) -> dict[str, Any] | None:
        """榜单位置与头名差距 —— 用来判断还有多少追赶空间."""
        ck = self.cookie(lane)
        row = self.my_row(problem_id, lane)
        if not row:
            return None
        out: dict[str, Any] = {
            "rank": row.get("rank"),
            "team": (row.get("team") or {}).get("team_name"),
            "submitter": (row.get("submitter") or {}).get("nickname"),
            "score": row.get("score"),
            "status": row.get("status"),
            "submission_id": row.get("submission_id"),
            "create_time": row.get("create_time"),
        }
        try:
            r = self._get(f"/api/problems/{problem_id}/ranking?size=3&page=1",
                          ck, retries=1)
            b = r.body if isinstance(r.body, dict) else {}
            rows = b.get("rows") or []
            out["total_participants"] = b.get("total")
            if rows:
                top = rows[0]
                out["top1"] = {"nickname": (top.get("user") or {}).get("nickname"),
                               "score": top.get("score"),
                               "visible_times": [x.get("time")
                                                 for x in (top.get("result") or [])[:5]
                                                 if x.get("time")]}
                if isinstance(out.get("score"), (int, float)) and \
                        isinstance(top.get("score"), (int, float)):
                    out["gap_to_top1"] = round(top["score"] - out["score"], 2)
                    if b.get("total"):
                        out["percentile_from_top_pct"] = round(
                            (out["rank"] - 1) / b["total"] * 100, 3)
        except CJError:
            pass
        return out

    # ═══════════════════════════════════════════ ① 上传

    def submit(
        self,
        files: list[dict[str, Any]],
        *,
        problem_id: str = "",
        lane_name: str | None = None,
        force: bool = False,
        wait_cooldown: bool = True,
        guard_score: bool = True,
    ) -> dict[str, Any]:
        lane = self.cfg.lane(lane_name)
        pid = problem_id or lane.problem_id
        if not pid:
            raise ConfigError("需要 problem_id")

        meta = validate(files, self.cfg)
        sha = payload_sha(pid, files)

        if not force:
            dup = self.store.find_recent_by_hash(sha, self.cfg.idempotency_window, lane.name)
            if dup:
                raise BusyError(
                    f"相同 payload 在 {self.cfg.idempotency_window:.0f}s 内已提交过"
                    f"（sid={dup['sid']} status={dup['status']}）；要重发传 force=true",
                    detail=dup,
                )

        ck = self.cookie(lane)
        uid = lane.account.uid or parse_cookie(ck).uid
        if not uid:
            uid = str(self.whoami(lane.name).get("uid") or "")

        q = self.quota(pid, lane.name)
        if not q.can_submit:
            raise QuotaError(
                f"配额不可用 ledger={q.ledger} {q.used}/{q.limit} reset={q.reset_at}",
                used=q.used, limit=q.limit, reset_at=q.reset_at,
            )

        cool = self.cooldown_left(lane.name)
        waited = 0.0
        if cool > 0:
            if not wait_cooldown:
                raise CooldownError(f"本地冷却剩余 {cool:.1f}s", retry_after=cool)
            t0 = time.time()
            time.sleep(cool)
            waited = time.time() - t0

        guard = ""
        if guard_score:
            row = self.my_row(pid, lane)
            if row and isinstance(row.get("score"), (int, float)) and row["score"] > 0:
                guard = (
                    f"当前榜分 {row['score']}（status={row.get('status')}）。"
                    "本平台 ranking_submission_mode=latest，新提交会覆盖榜单记录；"
                    "若新提交失败，分数将归零。"
                )

        payload = {
            "problemId": pid,
            "userId": uid,
            "files": [{"path": str(f["path"]), "content": str(f["content"])}
                      for f in files],
        }
        self.store.event(lane.name, "submit", {
            "problem_id": pid, "sha": sha, "n_files": meta["n_files"],
            "quota_used": q.used, "cooldown_waited": round(waited, 1),
        })

        t_submit = time.time()
        r = self._post("/api/submissions/submit", ck, payload)
        t_ack = time.time()
        body = r.body if isinstance(r.body, dict) else {}
        data = body.get("data") or {}
        sid = str(data.get("submissionId") or data.get("_id") or "")
        if not sid:
            raise CJError(f"提交未返回 submissionId: {str(body)[:300]}", detail=body)

        self.store.touch_cooldown(lane.name, sid)
        self.store.quota_set(lane.name, ledger=q.ledger, used=q.used + 1,
                             limit=q.limit, reset_at=q.reset_at)
        # 立刻落一条最小记录：这样"只 submit 不 result"时幂等键也有效，
        # 且后续 result() 会 upsert 覆盖成完整记录
        self.store.upsert_submission({
            "sid": sid, "lane": lane.name, "account_uid": uid,
            "problem_id": pid, "payload_sha": sha, "status": "Submitted",
            "score": None, "submit_at": t_submit, "result_at": None,
            "n_cases": 0, "n_pass": 0, "result_json": None,
        })
        # 回执侧信息单独存，result() 时补回（否则 client 块会全是 null）
        self.store.event(lane.name, "submit_receipt", {
            "sid": sid, "ack_at": t_ack, "ack_latency_ms": round((t_ack - t_submit) * 1000, 1),
            "n_files": meta["n_files"], "n_bytes": meta["n_bytes"],
            "quota_used_before": q.used, "quota_limit": q.limit, "quota_reset_at": q.reset_at,
            "http_attempts": r.attempts,
        })

        return {
            "ok": True,
            "sid": sid,
            "lane": lane.name,
            "problem_id": pid,
            "account_uid": uid,
            "submit_at": t_submit,
            "ack_at": t_ack,
            "ack_latency_ms": round((t_ack - t_submit) * 1000, 1),
            "http_attempts": r.attempts,
            "payload": {
                "sha256": sha,
                "n_files": meta["n_files"],
                "n_bytes": meta["n_bytes"],
                "files": meta["manifest"],
            },
            "quota": {
                "used_before": q.used,
                "used_after": q.used + 1,
                "limit": q.limit,
                "remaining_after": max(0, q.limit - q.used - 1),
                "reset_at": q.reset_at,
            },
            "cooldown": {
                "waited_s": round(waited, 1),
                "next_allowed_in_s": round(self.cfg.cooldown_seconds
                                           + self.cfg.cooldown_margin, 1),
            },
            "guard_warning": guard or None,
            "warnings": meta.get("warnings") or None,
            "requests": self.take_log(),
            "next": f"result(sid='{sid}')",
        }

    # ═══════════════════════════════════════════ ② 返回

    def result(
        self,
        sid: str = "",
        *,
        lane_name: str | None = None,
        wait: bool = True,
        deadline: float | None = None,
        include_cases: bool = True,
        include_msg: bool = False,
        include_raw: bool = False,
        include_requests: bool = False,
        include_files: bool = False,
        with_ranking: bool = True,
        with_context: bool = False,
        on_progress: Callable[[str, dict], None] | None = None,
    ) -> Submission:
        lane = self.cfg.lane(lane_name)
        ck = self.cookie(lane)

        if not sid:
            rows = self.store.recent(lane.name, None, 1)
            if not rows:
                raise ConfigError("未指定 sid 且本地无历史提交")
            sid = rows[0]["sid"]

        sub = Submission(sid=sid, lane=lane.name,
                         user_id=lane.account.uid or "",
                         user_nickname=lane.account.nickname or "")
        t0 = time.time()
        sub.poll_started_at = t0

        if wait:
            limit = deadline or self.cfg.poll_deadline
            interval = self.cfg.poll_initial
            last = ""
            while True:
                r = self._get(f"/api/submissions/{sid}", ck, retries=2, timeout=45)
                sub.http_attempts += r.attempts
                sub.poll_rounds += 1
                self._fill(sub, r.body or {})
                if sub.status != last:
                    last = sub.status
                    if on_progress:
                        on_progress("status", {"status": sub.status,
                                               "rounds": sub.poll_rounds})
                if sub.terminal or not sub.status or sub.status in (
                        "TIMEOUT",):
                    break
                if time.time() - t0 > limit:
                    if not sub.status or sub.status in (
                            "Running", "Pending", "Queued", "Waiting",
                            "Compiling", "Judging"):
                        sub.status = "TIMEOUT"
                    break
                time.sleep(interval)
                interval = min(self.cfg.poll_max, interval * 1.4)
        else:
            r = self._get(f"/api/submissions/{sid}", ck, retries=2, timeout=45)
            sub.http_attempts += r.attempts
            sub.poll_rounds += 1
            self._fill(sub, r.body or {})

        sub.result_at = time.time()
        self._restore_receipt(sub, lane.name)
        if sub.submit_at is None:
            rec = self.store.get_submission(sub.sid)
            sub.recorded_submit_at = (rec or {}).get("submit_at")
            sub.submit_at = sub.recorded_submit_at
        sub.compute()

        # 补分（提交详情不含 score，只有榜单有）
        self._fill_score(sub, lane, pid_hint=sub.problem_id)

        if with_ranking and sub.problem_id:
            sub.ranking = self.ranking_context(sub.problem_id, lane)
            if sub.ranking:
                team = (sub.ranking.get("team") or "")
                sub.team_name = str(team or "")

        if with_context and sub.problem_id:
            try:
                from . import context as ctx_mod

                sub.context = ctx_mod.build(
                    self.http, ck,
                    problem_id=sub.problem_id,
                    contest_id=sub.contest_id,
                    team_name=sub.team_name,
                )
            except CJError:
                sub.context = None

        self._persist(sub, include_cases, include_msg)
        sub.requests = self.take_log() if include_requests else []
        return sub

    # ───────────────────────────── 内部

    def _restore_receipt(self, sub: Submission, lane: str) -> None:
        """从 events 表把 submit 阶段的回执信息补回来."""
        try:
            evs = self.store.events(200)
        except Exception:  # noqa: BLE001
            return
        for e in evs:
            if e.get("kind") != "submit_receipt" or not e.get("detail"):
                continue
            try:
                d = json.loads(e["detail"])
            except Exception:  # noqa: BLE001
                continue
            if d.get("sid") != sub.sid:
                continue
            sub.ack_at = d.get("ack_at")
            sub.n_files = d.get("n_files") or 0
            sub.n_bytes = d.get("n_bytes") or 0
            sub.quota_used_before = d.get("quota_used_before")
            sub.quota_limit = d.get("quota_limit")
            sub.quota_reset_at = d.get("quota_reset_at") or ""
            rec = self.store.get_submission(sub.sid) or {}
            sub.payload_sha256 = sub.payload_sha256 or (rec.get("payload_sha") or "")
            sub.n_files = sub.n_files or 0
            return

    def _fill(self, sub: Submission, body: dict[str, Any]) -> None:
        b = body
        if isinstance(b.get("data"), dict) and "status" in b["data"]:
            b = b["data"]
        sub.raw = b

        sub.sid = str(b.get("_id") or sub.sid)
        sub.numeric_id = b.get("ID") or sub.numeric_id
        sub.user_id = str(b.get("user_id") or sub.user_id)
        sub.problem_id = str(b.get("problem_id") or sub.problem_id)
        sub.status = str(b.get("status") or sub.status)
        sub.create_time = str(b.get("create_time") or sub.create_time)
        sub.judge_revision = b.get("judge_revision", sub.judge_revision)
        sub.public_only = b.get("public_only", sub.public_only)
        sub.judge_missing_cases = b.get("judge_missing_cases", sub.judge_missing_cases)
        sub.valid = b.get("valid", sub.valid)
        sub.theory_score = b.get("theory_score", sub.theory_score)
        sub.total_testcase_count = b.get("total_testcase_count", sub.total_testcase_count)
        sub.schema_version = b.get("__v", sub.schema_version)
        sub.can_view_code = b.get("can_view_code", sub.can_view_code)
        if b.get("score") is not None:
            sub.score = b.get("score")
            sub.score_source = "detail"

        prob = b.get("problem") or {}
        if isinstance(prob, dict) and prob:
            sub.problem_num = prob.get("ID") or sub.problem_num
            sub.problem_name = prob.get("name") or sub.problem_name
            sub.problem_title = prob.get("title") or sub.problem_title
        cont = b.get("contest") or {}
        if isinstance(cont, dict) and cont:
            sub.contest_id = str(cont.get("_id") or sub.contest_id)
            sub.contest_name = str(cont.get("name") or sub.contest_name)
            sub.contest_title = str(cont.get("title") or sub.contest_title)
        grp = b.get("group") or {}
        if isinstance(grp, dict) and grp:
            sub.group_id = str(grp.get("_id") or sub.group_id)
            sub.group_name = str(grp.get("name") or sub.group_name)
            sub.group_is_public = grp.get("is_public", sub.group_is_public)
        usr = b.get("user") or {}
        if isinstance(usr, dict) and usr:
            sub.user_nickname = str(usr.get("nickname") or sub.user_nickname)
            sub.user_numeric_id = usr.get("ID") or sub.user_numeric_id

        # 代码视图长度（不保留正文）
        for k in ("tiling_h", "tiling_key_h", "tiling_key_cpp",
                  "host_cpp", "kernel_cpp"):
            v = b.get(k)
            if isinstance(v, str):
                sub.code_view[k] = len(v)

        # 提交文件清单（平台回显）
        fl = b.get("files")
        if isinstance(fl, list):
            sub.files = [
                {"path": f.get("path"), "bytes": len(f.get("content") or ""),
                 "editable": f.get("editable")}
                for f in fl if isinstance(f, dict)
            ]

        res = b.get("result")
        if isinstance(res, list):
            sub.cases = []
            for i, x in enumerate(res):
                if not isinstance(x, dict):
                    continue
                msg = x.get("msg") or ""
                sub.cases.append(Case(
                    index=i,
                    testcase_id=str(x.get("testcase_id") or ""),
                    testcase_status=str(x.get("testcase_status") or ""),
                    time=_num(x.get("time")),
                    best_time=_num(x.get("best_time")),
                    precision_ratio=_num(x.get("precision_ratio")),
                    platform_score=_num(x.get("score")),
                    type=str(x.get("type") or ""),
                    msg=msg if isinstance(msg, str) else str(msg),
                ))
        sub.compute()

    def _fill_score(self, sub: Submission, lane: Lane, *, pid_hint: str) -> None:
        if sub.score is not None and sub.score > 0:
            return
        if not pid_hint:
            return
        try:
            row = self.my_row(pid_hint, lane)
        except CJError:
            return
        if not row:
            return
        # 只在"这条榜单记录就是本次提交"时才认
        if str(row.get("submission_id") or "") != sub.sid:
            return
        sc = row.get("score")
        if isinstance(sc, (int, float)):
            sub.score = float(sc)
            sub.score_source = "ranking"

    def _persist(self, sub: Submission, include_cases: bool, include_msg: bool) -> None:
        try:
            # 保留 submit() 阶段写入的 payload_sha / submit_at
            # （result() 拿不到这两项，直接用 None 覆盖会让幂等键失效）
            prev = self.store.get_submission(sub.sid) or {}
            self.store.upsert_submission({
                "sid": sub.sid, "lane": sub.lane,
                "account_uid": sub.user_id or prev.get("account_uid") or "",
                "problem_id": sub.problem_id or prev.get("problem_id") or "",
                "payload_sha": sub.payload_sha256 or prev.get("payload_sha"),
                "status": sub.status,
                "score": sub.score,
                "submit_at": sub.submit_at or prev.get("submit_at"),
                "result_at": sub.result_at,
                "n_cases": len(sub.cases), "n_pass": len(sub.passed),
                "result_json": json.dumps(
                    sub.to_dict(include_cases=include_cases, include_msg=include_msg),
                    ensure_ascii=False, default=str,
                )[:900_000],
            })
        except Exception as e:  # noqa: BLE001
            self.store.event(sub.lane, "persist_err", str(e)[:300])

    def history(self, lane: str | None = None, problem_id: str | None = None,
                limit: int = 20) -> list[dict[str, Any]]:
        return self.store.recent(lane, problem_id, limit)


# ═══════════════════════════════════════════ helper


def _num(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(v)
    except (TypeError, ValueError):
        return None
