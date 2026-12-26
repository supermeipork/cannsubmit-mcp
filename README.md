# CANNSubmit MCP

**Submit once, keep the receipt.** An agent can come back later with the same submission ID and check the verdict, even from a new process.

<p align="center">
  <a href="tests/test_mock.py#L205-L231" title="Read the local mock test"><picture><source media="(prefers-reduced-motion: reduce)" srcset="https://cdn.jsdelivr.net/gh/supermeipork/cannsubmit-mcp@49fac809dae5dde789044ab3d1a003f713324935/docs/still/receipt.svg"><img width="100%" src="https://cdn.jsdelivr.net/gh/supermeipork/cannsubmit-mcp@49fac809dae5dde789044ab3d1a003f713324935/docs/receipt.svg" alt="Submit the files once, save the returned sid and check the result with the same sid. Mock example. 点击查看本地模拟测试。"></picture></a>
</p>

**判题超时了，智能体应该重试哪一步？** 如果已经拿到提交编号 `sid`，就用它查进度。重新上传相同代码可能再次消耗配额。

这个 Python 服务把 CANNJudge 的异步任务拆成两个 MCP 工具。提交和判题可以跨进程完成，客户端只需保留回执。

| 工具 | 调用时机 | 关键返回值 |
| --- | --- | --- |
| [`submit(files, ...)`](cannsubmit_mcp/client.py#L333-L464) | 有新代码需要评测时 | `sid`、文件指纹、配额估计、冷却时间 |
| [`result(sid, ...)`](cannsubmit_mcp/client.py#L466-L559) | 查询进度或获取终态时 | 状态、测点耗时、失败信息、可选榜单上下文 |

[工具定义](cannsubmit_mcp/server.py) · [本地测试](tests/test_mock.py) · [真实提交复盘](docs/LIVE_VALIDATION.md) · [字段与限制](docs/PARAM_GAP.md)

## 本地跑一遍

The illustration follows a local mock test. Run it from the repository root on Linux with Python 3.12. It uses a local HTTP server and never submits to the real judge.

从仓库根目录执行。这个测试只用标准库和本机 HTTP 服务，无需安装 MCP SDK、登录账户或消耗比赛配额。

```bash
python3 -m tests.test_mock
```

**13 组场景，共 72 项检查。** 其中一组先提交文件，再轮询 3 次取得终态。其他场景覆盖重复提交、非法文件、配额耗尽、HTTP 429、服务错误、编译失败和状态持久化。测试会重建 `/tmp/cs_mock_*` 下对应的测试目录，请单独运行。

## 让调用方知道下一步该做什么

| 情况 | 处理方式 |
| --- | --- |
| 提交已被接收 | 保存 `sid`。客户端将最小回执写入 [SQLite](cannsubmit_mcp/store.py)，后续再补齐结果 |
| 已拿到回执，等待中断 | 对同一 `sid` 再调 `result`。可用 `wait=false` 只查一次 |
| 短时间重复上传 | 同一通道默认在 120 秒内检查相同问题与文件指纹，返回 `BUSY` 和已有记录 |
| HTTP 429 | [请求层](cannsubmit_mcp/http.py)区分短等待和长冷却。长冷却交给调用方安排 |
| 编译或运行失败 | 检查 `failure` 和可见测点。前序失败导致的 `Skipped` 单独处理 |

去重依赖本地已有的回执。如果服务端已经接收、客户端却没收到编号，先核对平台记录。网络重试和并发提交仍可能产生重复任务。

## 接入 MCP 客户端

建议用 Python 3.12 创建独立环境。安装会读取 [pyproject.toml](pyproject.toml) 声明的 MCP 依赖。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m cannsubmit_mcp.server --init-config
```

编辑本机 `~/.cannsubmit/config.json` 中使用的通道，填写题目 ID 和本人的授权信息。已有配置不会被初始化命令覆盖。自定义路径可用 `CJ_CONFIG` 或 `--config` 指定。配置文件、运行记录和原始响应均应留在本机。

```bash
# stdio
python -m cannsubmit_mcp.server

# 或在本机启动 Streamable HTTP，路径为 /mcp
python -m cannsubmit_mcp.server --transport streamable-http --host 127.0.0.1 --port 8770
```

<details>
<summary>客户端配置与调用参数</summary>

将示例中的 Python 路径替换为虚拟环境中的绝对路径。服务默认从用户目录读取配置。

```json
{
  "mcpServers": {
    "cannsubmit": {
      "command": "/path/to/cannsubmit-mcp/.venv/bin/python",
      "args": ["-m", "cannsubmit_mcp.server"]
    }
  }
}
```

### submit

- `files` 为对象数组，每项含 `path` 和 `content`。[校验器](cannsubmit_mcp/client.py#L35-L100)限制路径前缀为 `op_host/`、`op_kernel/` 和 `op_api/`，扩展名为 `.h` 或 `.cpp`。最多 20 个文件，单个文件不超过 512 KiB。
- `lane` 和 `problem_id` 省略时使用配置值。`wait_cooldown` 控制本地冷却等待。`force` 默认关闭，开启后会跳过本地指纹去重。
- `guard_score` 默认开启，检测到已有榜分时会在回执中附带提示，**它不会阻止上传**。真实提交可能改变榜单记录，应由使用者决定何时执行。

### result

- 推荐显式传入 `sid`，并使用提交时的 `lane`。省略编号时会读取该通道最近的本地记录。
- `wait` 默认开启，`deadline` 采用秒数，默认轮询期限为 600 秒。单次请求和重试也会占用时间。
- `include_cases` 默认开启。`include_msg`、`include_raw`、`include_requests` 和 `include_files` 用于展开诊断信息，默认关闭。
- `with_ranking` 控制榜单上下文，`with_context` 控制赛题统计。详情缺分时仍可能读取榜单补分，查看 `score_source` 确认来源。

</details>

## 哪些数字可以比较

- **平台返回**的 `time_us` 和 `best_time_us` 应成对保存。参考耗时会变，跨日期直接比较分数容易误判。隐藏测点的单点耗时保留为空。
- **本地计算**使用[计分模型](cannsubmit_mcp/scoring.py)和[整数刻度](cannsubmit_mcp/quantum.py)。仓库记录的样本可用每微秒 6,000 个刻度表示。平台内部如何计时仍属于推断。
- **聚合估算**依赖计分假设与对应提交的总分。它只能表示隐藏部分整体的表现，无法恢复每个隐藏测点的原始耗时。

要看真实错误如何推动接口修改，可以从[一次 Wrong Answer 和随后一次提交](docs/LIVE_VALIDATION.md)读起。上述本地测试不会重复这两次提交。
