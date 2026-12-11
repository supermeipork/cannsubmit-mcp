"""MCP 服务 —— 只暴露两个工具：submit / result.

    submit(files, ...)  -> 回执（sid、配额、冷却、payload 指纹）
    result(sid, ...)    -> 全部参数（50 点逐项 + 聚合 + 反推 + 量化 + 榜单）

没有第三个工具。要查配额、看榜、验账号，都通过 result 的返回字段拿
（`quota` / `ranking` / `account`），或者直接读 submit 的回执。
这是刻意的：接口少一个，长期稳定性就多一分。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import __version__
from .client import CJClient
from .config import Config, load_config, template_config
from .errors import CJError

INSTRUCTIONS = """\
CANNJudge 提交/接返。只有两个工具。

  submit  上传算子代码，返回回执（sid + 配额 + 冷却 + payload 指纹）
  result  按 sid 取结果，返回 50 个测点的全部参数

标准流程：
  r = submit(files=[{path,content}, ...])      -> sid
  d = result(sid=r["sid"])                      -> 全部参数
  改代码，再 submit，再 result，比对两次的 cases[i].time_us

返回里最重要的几个量（都带单位，都从平台实测反推）：
  time_us / best_time_us   平台下发的 device 耗时 与 平台侧 tbest
  time_ticks / best_ticks  同一时间的整数表示（1/6000 µs 一个 tick，无浮点误差）
  ratio                    time/best_time，1.0 表示已达 tbest
  term                     min(1,best/time)^1.8，该点得分系数
  headroom                 2-term*2，该点还能拿多少分
  sensitivity_pt_per_us    d(score)/d(time)，每慢 1µs 丢多少分
  aggregate.hidden         score/2 减去可见部分，反推出的隐藏 45 点聚合表现

平台行为（实测）：
  冷却 180s 全局；配额 50/天/账号，UTC 16:00 重置
  ranking_submission_mode=latest —— 失败的提交会把榜分清零
  隐藏测点只回 {status:"Hidden"}，time/best_time/msg 全为 null
  time 恒为 1/6000 µs 的整数倍（180/180 样本），推断为 3 次运行均值
"""


class Server:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.client = CJClient(cfg)
        self.mcp = MCPServer(
            name="cannsubmit",
            title="CANNJudge 提交/接返",
            description="两个接口：submit 上传、result 返回完整参数",
            instructions=INSTRUCTIONS,
            version=__version__,
        )
        self._register()

    def _register(self) -> None:
        mcp = self.mcp

        # ══════════════════════════════════════ ① 上传

        @mcp.tool(description=(
            "上传算子代码。files=[{path,content}]，path 必须在 op_host/ op_kernel/ op_api/ "
            "下且为 .h/.cpp，≤20 个文件，单文件 ≤512KB，禁止 main()。"
            "返回回执：sid、配额、冷却、payload 指纹、文件清单。不等待判题。"
        ))
        def submit(
            files: list[dict[str, Any]],
            problem_id: str = "",
            lane: str = "",
            force: bool = False,
            wait_cooldown: bool = True,
            guard_score: bool = True,
        ) -> dict[str, Any]:
            try:
                return self.client.submit(
                    files,
                    problem_id=problem_id,
                    lane_name=lane or None,
                    force=force,
                    wait_cooldown=wait_cooldown,
                    guard_score=guard_score,
                )
            except CJError as e:
                return e.to_dict()

        # ══════════════════════════════════════ ② 返回

        @mcp.tool(description=(
            "按 sid 取结果，返回全部参数：50 个测点逐项（time_us/best_time_us/ticks/"
            "ratio/term/contribution/headroom/gap_pct/us_to_max/sensitivity/verdict）+ "
            "聚合统计（均值/中位/标准差/极值/CV）+ 隐藏 45 点反推 + 每批切片 + "
            "量化校验 + 榜单上下文 + 客户端计时。wait=true 会轮询到终态。"
        ))
        def result(
            sid: str = "",
            lane: str = "",
            wait: bool = True,
            deadline: float = 0.0,
            include_cases: bool = True,
            include_msg: bool = False,
            include_raw: bool = False,
            include_requests: bool = False,
            include_files: bool = False,
            with_ranking: bool = True,
            with_context: bool = False,
        ) -> dict[str, Any]:
            try:
                sub = self.client.result(
                    sid,
                    lane_name=lane or None,
                    wait=wait,
                    deadline=deadline or None,
                    include_cases=include_cases,
                    include_msg=include_msg,
                    include_raw=include_raw,
                    include_requests=include_requests,
                    include_files=include_files,
                    with_ranking=with_ranking,
                    with_context=with_context,
                )
                return sub.to_dict(
                    include_cases=include_cases,
                    include_msg=include_msg,
                    include_raw=include_raw,
                    include_requests=include_requests,
                    include_files=include_files,
                )
            except CJError as e:
                return e.to_dict()


# ═══════════════════════════════════════════ 入口


def build(cfg_path: str | None = None) -> Server:
    return Server(load_config(cfg_path))


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(prog="cannsubmit-mcp")
    ap.add_argument("--config", default=os.environ.get("CJ_CONFIG", ""))
    ap.add_argument("--transport", default="stdio",
                    choices=["stdio", "streamable-http", "sse"])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--init-config", action="store_true")
    a = ap.parse_args()

    if a.init_config:
        p = Path.home() / ".cannsubmit" / "config.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            print(f"已存在，未覆盖: {p}")
        else:
            p.write_text(json.dumps(template_config(), ensure_ascii=False, indent=2),
                         encoding="utf-8")
            print(f"已生成: {p}\n填入 lanes.<lane>.account.cookie 与 problem_id")
        return

    srv = build(a.config or None)
    if a.transport == "stdio":
        srv.mcp.run("stdio")
    else:
        srv.mcp.run(a.transport, host=a.host, port=a.port)


if __name__ == "__main__":
    main()
