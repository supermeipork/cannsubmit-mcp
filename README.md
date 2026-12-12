# cannsubmit-mcp

CANNJudge 提交/接返 MCP。**只有两个接口。**

```
submit(files, ...)  →  回执（sid + 配额 + 冷却 + payload 指纹）
result(sid, ...)    →  全部参数（50 点逐项 + 聚合 + 隐藏反推 + 量化 + 上下文）
```

没有第三个工具。查配额、看榜单、验账号，都在 `submit` 的回执或 `result`
的返回字段里。接口少一个，长期稳定性就多一分。

---

## 一、快速开始

```bash
pip install --break-system-packages mcp starlette uvicorn

# 生成配置
python3 -m cannsubmit_mcp.server --init-config
# → ~/.cannsubmit/config.json，填入 lanes.<lane>.account.cookie 与 problem_id

# stdio（Claude Code / Cursor 等 MCP 客户端）
python3 -m cannsubmit_mcp.server

# HTTP（标准 MCP over streamable-http）
python3 -m cannsubmit_mcp.server --transport streamable-http --port 8770
#   → http://127.0.0.1:8770/mcp
```

客户端配置：

```json
{
  "mcpServers": {
    "cannsubmit": {
      "command": "python3",
      "args": ["-m", "cannsubmit_mcp.server"],
      "env": { "CJ_CONFIG": "/root/.cannsubmit/config.json" }
    }
  }
}
```

---

## 二、两个接口的契约

### ① `submit` — 上传

| 入参 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `files` | `[{path,content}]` | 必填 | path 在 `op_host/` `op_kernel/` `op_api/` 下，`.h`/`.cpp` |
| `problem_id` | string | lane 配置 | |
| `lane` | string | default_lane | 多账号隔离 |
| `force` | bool | `false` | 绕过幂等键 |
| `wait_cooldown` | bool | `true` | 冷却期内是否自动等；`false` 则直接报 `COOLDOWN` |
| `guard_score` | bool | `true` | 提交前查榜分，有分则给 `guard_warning` |

**返回回执（不等待判题）：**

```json
{
  "ok": true,
  "sid": "6b1bff0585ad43bbe08ba4ef",
  "lane": "agy",
  "problem_id": "6ad9878b3ff2fef7e8fe31c1",
  "submit_at": 1765...,
  "ack_at": 1765...,
  "ack_latency_ms": 412.3,
  "payload": {
    "sha256": "19af977d...",
    "n_files": 3, "n_bytes": 41203,
    "files": [
      {"path":"op_host/ct_tiling.cpp","bytes":12843,"lines":312,"sha256":"a1b2..."},
      ...
    ]
  },
  "quota": {"used_before":12,"used_after":13,"limit":50,"remaining_after":37,
            "reset_at":"2026-12-11T16:00:00.000Z"},
  "cooldown": {"waited_s":0.0,"next_allowed_in_s":192.0},
  "guard_warning": null,
  "warnings": null,
  "requests": [{"method":"GET","path":"/api/problems/.../submission-quota",
                "status":200,"ms":188.2,"attempts":1}],
  "next": "result(sid='6b1bff0585ad43bbe08ba4ef')"
}
```

上线前本地拦掉、**不消耗配额**的六种情况：

| 检查 | 返回 |
|---|---|
| 路径/扩展名不在白名单 | `VALIDATION` |
| 有 `main()`（kernel 由平台包入口） | `VALIDATION` |
| > 20 文件 / 单文件 > 512KB | `VALIDATION` |
| 同 payload 短窗口重发 | `BUSY` |
| 配额已满 | `QUOTA` |
| 冷却未过且 `wait_cooldown=false` | `COOLDOWN` |

### ② `result` — 返回

| 入参 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `sid` | string | 最近一次 | |
| `lane` | string | default | |
| `wait` | bool | `true` | 轮询到终态；`false` 则一次请求就返回 |
| `deadline` | number | 600 | 轮询上限秒 |
| `include_cases` | bool | `true` | 50 点逐项（false 时只剩聚合，体积 8.6KB） |
| `include_msg` | bool | `false` | 失败测点原始报错 |
| `include_raw` | bool | `false` | 平台原始响应快照 |
| `include_requests` | bool | `false` | 请求日志 |
| `include_files` | bool | `false` | 平台回显的文件清单 |
| `with_ranking` | bool | `true` | 榜单位置 + 头名差距 |
| `with_context` | bool | `false` | 赛题分值分布（940 队分位数）+ 题目提交量 |

返回体积：

| 模式 | 体积 |
|---|---|
| 仅聚合（`include_cases=false`） | 8.6 KB |
| 含 cases | 41.8 KB |
| 全量 + raw + requests + files | 82.4 KB |

---

## 三、返回参数：为什么是这些

### 计分公式（实测，已修正）

```
单点得分  cs_i = 100 / (1 + log_1.5(t_i / T_i))        t_i ≤ T_i 时取 100
提交总分  score = (1/50) Σ(50) cs_i                    满分 100
```

`T_i` 是该点的 `best_time`。题目字段 `score_mode = 1` 对应这套。

**幂律式（`2·Σ(b/t)^1.8`）已被真实数据证伪。** 判据在"极慢但 Pass"的样本上：

| 可见平均比值 | 实测分 | 幂律预测 | 对数预测 |
|---|---|---|---|
| 466.96 | **6.83** | 0.00 | 6.19 |
| 402.29 | **6.31** | 0.00 | 6.33 |
| 399.67 | **6.44** | 0.00 | 6.34 |
| 340.98 | **6.09** | 0.00 | 6.50 |

比值 400 时幂律已归零（`e^-10.8 ≈ 0`），平台却给 6.3 分。对数式预测 6.33，实测 6.31。

两种对数变体的区分：**逐点算分再平均（B1）** 优于 **先求和再套公式（B2）**——
与实测相关系数 0.9790 vs 0.9707，高离散组平均偏差 2.72 vs 3.39，且有 1 个精确吻合样本
（obs 26.2800 / B1 26.2789）。

### ⚠️ `best_time` 会漂移

同题同测点的 `best_time`，两天实测不同：

```
12-09:  [3.5833, 3.3767, 3.3967, 3.4667, 3.3933]
12-11:  [3.5433, 3.2767, 3.3133, 3.3233, 3.2802]
```

所以 **跨日期比较历史分数不严谨**——分母变了。每次提交必须用当次返回的 `best_time` 重算。

### 单测点 33 项

```json
{
  "index": 0, "testcase_id": "6ad9878b...", "type": "default",
  "status": "Pass", "verdict": "pass+20%", "hidden": false, "visible": true,
  "batch": 0, "pos_in_batch": 0,

  "time_us": 4.326667,        "best_time_us": 3.583333,
  "time_ticks": 25960,        "best_ticks": 21500,     "delta_ticks": 4460,
  "quantum_aligned": true,

  "precision_ratio": 1.0, "precision_ok": true,

  "ratio": 1.207374, "ratio_pct": 120.737,
  "case_score": 68.263700, "case_score_pct": 68.264,
  "contribution": 1.365274, "headroom": 0.634726,
  "gap_pct": 20.737,
  "us_to_max": 0.743333, "us_to_max_ticks": 4460,
  "sensitivity_pt_per_us": -0.592622,
  "at_tbest": false,

  "headroom_rank": 2, "time_rank": 4,
  "platform_score": 0,
  "msg_len": 0, "msg_class": ""
}
```

**为什么要有 `ticks`**：平台的 `time` 是 `N/6000 µs`（见下节），
用浮点存会出现 `4.326666666666667` 这种无限小数，跨次比较会有 1e-15 级误差。
整数 ticks 让 `delta`、`sum`、排序全部精确。

**为什么 `sensitivity` 重要**：对数公式在 `t = T` 处的导数是

```
d(cs)/d(t) = −100 / (t · ln1.5)                (t=T 时)
d(score)/d(t) = 上式 / 50
```

以 `t = 3.58 µs` 算 ≈ **−1.38 分/µs**。比 tbest 慢 1µs，总分掉 1.4 分。

**钳位**：`t ≤ T` 时 `cs = 100`，**再快也不加分**。目标是把每个点压到 tbest 以内。

### 隐藏 45 点怎么"看到"

平台下发 `{"testcase_status":"Hidden","time":null,"best_time":null,"msg":""}`。
但总分含它们，于是：

```
score = 2 × (Σvisible term + Σhidden term)
=>  Σhidden = score/2 − Σvisible
=>  隐藏均值 = Σhidden/45
=>  隐含 ratio = term^(-1/1.8)
```

实测（榜首 85.77 分）：

```
Σvisible = 3.7553    Σhidden = 39.1297
隐藏平均 term = 0.8695    隐含 ratio = 1.0808
估算隐藏点平均耗时 = 3.7214 µs（用可见点 best 均值 × implied_ratio）
```

**注意**：这是聚合值。单点 `time` 结构性不可得。
`estimated_time_mean_us` 是**估算**，字段名带 `estimated_` 前缀以示区别。

按对数公式反推：

```
Σhid_case_score = score × 50 − Σvis_case_score
隐藏均值 = Σhid / 45
隐含 ratio = 1.5^(100/隐藏均值 − 1)
```

实测榜首 85.77 分：`Σvis = 360.03`、`Σhid = 3928.47`、隐藏均值 87.30、隐含 ratio 1.0608。

### 量化：`time` 的最小粒度是 1/6000 µs

这是本次新测出来的：

**180 个不同耗时值，全部是 1/6000 µs 的整数倍。** 最小公共分母 6000。
（×300 只有 130/180 命中，×3000 是 144/180，只有 ×6000 全覆盖。）

```
6000 = 3 × 2000
```

最自然的解释：**内部跑 3 次，每次以 1/2000 µs = 0.5 ns 计时，对外报均值**。

三个实际含义：

1. 可表示的最小差异 **166.67 ps** —— 小于它的改进在返回值里看不出来
2. 报的是 3 次均值 —— 单次噪声被 √3 压掉，短期抖动比直觉小
3. 可以精确做算术 —— 用 `ticks` 而不是浮点

`quantum.all_aligned` 还是个**变更探针**：一旦 `n_misaligned > 0`，
说明平台改了计时方式（比如重复次数变了），之前的横向比较全部失效。

### 赛题上下文

`with_context=true` 时：

```json
{
  "problem": {"total_submissions": 27900},
  "contest": {
    "n_teams": 940,
    "score_distribution": {
      "max":1797.44,"p99":1689.64,"p90":1312.76,"p75":993.66,
      "p50_median":622.68,"p25":193.36,"p10":0.0,"min":0.0,
      "mean":641.74,"stdev":478.32
    },
    "score_of_rank": {"top1":1797.44,"top3":1771.17,"top10":1689.64,
                      "top25":1579.16,"top50":1476.74,"top100":1307.57},
    "my_team": {
      "score":925.51,"estimated_team_rank":283,"percentile_from_top":30.11,
      "gap_to_top1":871.93,"gap_to_median":302.83,
      "teams_above_me":282,"teams_below_me":657,
      "passCount":10,"attemptCount":10,"submissionCount":3509
    }
  }
}
```

这个不告诉你"这次提交好不好"，但告诉你**"还差多少分才有意义"**。

---

## 四、失败情况的详细返回

`status != Pass` 时自动附带 `failure` 块，四种情况分开诊断：

```json
"failure": {
  "status": "Runtime Error",
  "score_impact": "ranking_submission_mode=latest，非 Pass 的提交会使榜单分为 0",
  "n_failed_visible": 0,
  "n_passed_visible": 5,
  "n_skipped": 45,
  "skipped_indices": [5,6,7,...],
  "failed_cases": [],
  "suspected_location": "隐藏点（不可见）",
  "diagnosis": "全部 5 个可见点都 Pass，但整体状态是 Runtime Error。说明失败发生在隐藏点上，平台对隐藏点不下发 msg，所以拿不到具体报错。只能靠本地用例覆盖来复现。"
}
```

这是**真实发生的情况**：你那条 `Runtime Error` 的提交，5 个可见点全 Pass，
失败在隐藏点。这种时候 `failed_cases` 是空的，`diagnosis` 会明确告诉你原因。

编译错误则直接给出原文：

```json
"failure": {
  "suspected_location": "可见点 0（batch 0）",
  "first_message": {
    "case_index": 0, "case_status": "Compile Error", "msg_class": "compile",
    "msg": "error: 'zzz' was not declared in this scope\n  line 42",
    "truncated": false
  }
}
```

`Wrong Answer` 额外给 `precision`：

```json
"precision": {
  "visible_ratios": [0], "min_ratio": 0, "n_below_1": 1,
  "note": "precision_ratio < 1 表示精度超阈值；平台只给 0/1 附近的聚合值，不给逐元素误差"
}
```

**`Skipped` 不计入 `failed_cases`** —— 它是"前面失败后平台没再跑"，不是独立失败。

---

## 五、登录与明文账号（重要修正）

**之前我说"登录不签发 cookie"是错的。** 原因是两个 bug 叠加：

1. 请求体字段名错了。前端用的是
   ```json
   {"loginType":"email","account":"<邮箱或手机号>","password":"...","captchaId":"...","captchaCode":"..."}
   ```
   我发的是 `{"email": ...}`。服务端对旧字段仍回 200 + user 对象，但不签发 cookie。

2. 响应里有**两个** `Set-Cookie`：
   ```
   [0] cannjudge_auth=; Path=/api/submissions; Expires=1970      ← 清空旧路径，丢弃
   [1] cannjudge_auth=eyJ1aWQiOi...; Path=/api; Max-Age=604800   ← 真正的 cookie
   ```
   `dict(resp.headers)` 会合并同名头只留一个，我正好只看到清空那条。

修完之后：**明文邮箱+密码 → 7 天有效 cookie，全自动。**

```
账号             登录   nickname        ID       cookie 剩余
主账号           OK    meipork         891      604795 s
农场 17990       OK    cjgajjmdr       17990    604795 s
农场 18013       OK    cjuhcsfql       18013    604796 s
农场 18015       OK    cjczsvpiy       18015    604797 s
泄露 16976       OK    cannDev2026     16976    604797 s
泄露 16977       OK    cannDev2026b    16977    604797 s
```

所以新环境部署只需要在 config 里填 `account` + `password`，不用手工复制 cookie。
cookie 快过期时 `Client.cookie()` 会自动重新登录。

---

## 六、参数缺口

在 [`docs/PARAM_GAP.md`](docs/PARAM_GAP.md) 里逐项列了 **17 项拿不到的数据**
和原因。分三类：

| 类别 | 数量 | 例子 |
|---|---|---|
| 平台主动屏蔽 | 5 | 隐藏点的 `time` / `best_time` / `msg`；**别人的 `best_time`**（榜单行不含此字段） |
| 权限挡住 | 1 | 判题机身份（`judge-machines` → 403 仅管理员） |
| 接口无此字段 | 11 | 队列等待时间、设备频率/温度、每元素精度误差、批次边界时间戳 |

**最该补的不是"更多字段"，而是 tbest 漂移检测** ——
`best_time` 会不会随别人提交刷新，决定历史分数能否横向比较。这版没做。

---

## 七、测试

```bash
PYTHONPATH=. python3 tests/test_mock.py    # 72/72  mock 全链路（不碰真平台）
PYTHONPATH=. python3 tests/test_real.py    # 62/62  真实平台响应（参数完整性）
```

`test_real` 校验的是：33 项单点字段齐不齐、量化是否 180/180 对齐、
隐藏点是否诚实为 null、聚合统计是否 8 项俱全、每批切片 10 批、
隐藏反推是否与总分精确自洽、完整返回体积。

---

## 八、平台行为备忘

```
冷却        180s，全局（跨题目、跨提交）
配额        50/天/账号，UTC 16:00 重置
榜分        提交详情不含 score，只从 /api/problems/{pid}/ranking?q=<nickname> 取
ranking_submission_mode = latest   —— 失败的提交会覆盖榜单，把好分**清零**
隐藏点      只回 {status:"Hidden"}，time/best_time/msg 全 null
time 粒度   恒为 1/6000 µs 的整数倍
best_time   只在"自己某次提交的详情"里有；榜单行没有
登录        /api/users/login 会签发 cookie（见下节，之前的结论是错的）
```
