#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成三账号的 cookie 与 MCP 配置文件.

用法:
  PYTHONPATH=. python3 tools/gen_accounts.py [--out DIR]

产出:
  DIR/cookies.json     三个账号的 cannjudge_auth 明文 + 元数据
  DIR/config.json      可直接喂给 cannsubmit-mcp 的配置
  DIR/README.md        使用说明
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from cannsubmit_mcp.auth import parse_cookie
from cannsubmit_mcp.client import CJClient
from cannsubmit_mcp.config import load_config

# 三个有 ICT 资格的账号
ACCOUNTS = [
    {
        "lane": "agy",
        "nickname": "meipork",
        "uid": "6a1ee55a05b7e333410f769f",
        "ID": 891,
        "email": "3347380073@qq.COM",
        "password": "Zmd070709",
        "note": "主账号",
    },
    {
        "lane": "pi",
        "nickname": "nanmelessmemory",
        "uid": "6ad1d3f6193e507d8efd770e",
        "ID": 10395,
        "email": "19806878747@163.com",
        "password": "@JH19806878747lrr",
        "note": "第二账号，配额独立",
    },
    {
        "lane": "lsssj",
        "nickname": "lsssj",
        "uid": "6ae546be1dac5d235b3a6c76",
        "ID": 12132,
        "email": "1537290488@qq.com",
        "password": "Lsj051128@2358",
        "note": "第三账号",
    },
]

PROBLEM = "6ad9878b3ff2fef7e8fe31c1"      # 2323 ConfusionTransposeD
CONTEST = "6a9e2d04bf41025d60f21804"      # 第十一届华为ICT大赛决赛


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="accounts_out")
    ap.add_argument("--sleep", type=float, default=2.0)
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    cfg = load_config()
    c = CJClient(cfg)

    cookies: dict[str, dict] = {}
    print(f"{'lane':<8} {'nickname':<18} {'ID':<8} {'状态':<10} exp")
    print("-" * 78)
    for acc in ACCOUNTS:
        row = dict(acc)
        row["cookie"] = ""
        row["ok"] = False
        try:
            ck = c.auth.login(acc["email"], acc["password"])
            info = parse_cookie(ck)
            prof = c.auth.verify(ck)
            row.update({
                "ok": True,
                "cookie": ck,
                "uid": info.uid or acc["uid"],
                "nickname": prof.get("nickname") or acc["nickname"],
                "ID": prof.get("ID") or acc["ID"],
                "exp_ms": info.exp_ms,
                "exp_iso": info.to_dict()["exp_iso"],
                "seconds_left": int(info.seconds_left()),
                "obtained_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            })
            # 顺手查配额
            try:
                q = c.quota(PROBLEM, None) if False else None
                r = c.http.get(f"/api/problems/{PROBLEM}/submission-quota",
                               cookie=ck, retries=1)
                b = r.body if isinstance(r.body, dict) else {}
                row["quota"] = {"ledger": b.get("ledger"), "used": b.get("used"),
                                "limit": b.get("limit"), "reset_at": b.get("reset_at")}
            except Exception:  # noqa: BLE001
                row["quota"] = None
            print(f"{acc['lane']:<8} {row['nickname']:<18} {str(row['ID']):<8} "
                  f"{'OK':<10} {row['exp_iso']}")
        except Exception as e:  # noqa: BLE001
            row["error"] = str(e)[:200]
            print(f"{acc['lane']:<8} {acc['nickname']:<18} {str(acc['ID']):<8} "
                  f"{'FAIL':<10} {str(e)[:40]}")
        cookies[acc["lane"]] = row
        time.sleep(a.sleep)

    (out / "cookies.json").write_text(
        json.dumps(cookies, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- 配置 ----
    conf = {
        "base_url": "https://cannjudge.cn",
        "state_dir": str(Path.home() / ".cannsubmit"),
        "default_lane": "agy",
        "cooldown_seconds": 180,
        "cooldown_margin": 12,
        "precheck_quota": True,
        "idempotency_window": 120,
        "poll_deadline": 600,
        "lanes": {},
    }
    for lane, row in cookies.items():
        conf["lanes"][lane] = {
            "note": f"{row['nickname']} (ID {row['ID']})",
            "problem_id": PROBLEM,
            "account": {
                "cookie": row.get("cookie") or "",
                "uid": row.get("uid") or "",
                "nickname": row.get("nickname") or "",
                "email": row["email"],
                "password": row["password"],
            },
        }
    (out / "config.json").write_text(
        json.dumps(conf, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- 说明 ----
    lines = ["# CANNJudge 三账号凭据", ""]
    lines.append(f"生成时间：{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}")
    lines.append(f"题目：{PROBLEM}（2323 ConfusionTransposeD）")
    lines.append(f"赛题：{CONTEST}")
    lines.append("")
    lines.append("## 账号")
    lines.append("")
    lines.append("| lane | 昵称 | ID | 邮箱 | 密码 | cookie 有效期 | 状态 |")
    lines.append("|---|---|---|---|---|---|---|")
    for lane, r in cookies.items():
        lines.append(
            f"| `{lane}` | {r['nickname']} | {r['ID']} | `{r['email']}` | "
            f"`{r['password']}` | {r.get('exp_iso','-')} | "
            f"{'✓' if r.get('ok') else '✗ ' + r.get('error','')[:30]} |")
    lines.append("")
    lines.append("## cookie 明文")
    lines.append("")
    for lane, r in cookies.items():
        if not r.get("ok"):
            continue
        lines.append(f"### {lane} — {r['nickname']}")
        lines.append("")
        lines.append("```")
        lines.append(r["cookie"])
        lines.append("```")
        lines.append("")
    lines.append("## 用法")
    lines.append("")
    lines.append("把 `config.json` 放到 `~/.cannsubmit/config.json`，即可直接跑：")
    lines.append("")
    lines.append("```bash")
    lines.append("python3 -m cannsubmit_mcp.server")
    lines.append("```")
    lines.append("")
    lines.append("cookie 留空也能用——第一次调用会自动用 email+password 登录拿 cookie。")
    (out / "README.md").write_text("\n".join(lines), encoding="utf-8")

    ok = sum(1 for r in cookies.values() if r.get("ok"))
    print(f"\n成功 {ok}/{len(ACCOUNTS)}  ->  {out}/")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
