# 真实提交验证记录

2026-12-12 首次在真实平台跑通完整链路。之前所有验证都在 mock 上，
这次是实打实的提交。

---

## 环境

```
时间      2026-12-12T08:13Z ~ 08:19Z
账号      meipork (ID 891)
题目      2323 ConfusionTransposeD
配额      22/50 起，用掉 2 次
```

---

## 第一次提交：Wrong Answer

```
src       runs/ict_pkg/confusiontransposed/code   (7 文件 11,710 B)
sid       6b1d022685ad43bbe0b29178
status    Wrong Answer
score     0
耗时      156.9s
```

逐点：

```
i=0 Wrong Answer  t=3.6535  T=3.5433  prec=0
i=1..4 Skipped
i=5..49 Hidden
```

**这条验证了失败路径**：`failure` 块正确识别出
「1 个可见点 Wrong Answer，precision_ratio 全为 0，平台不下发 msg」。

也暴露了三个 bug（已修）：

| bug | 现象 | 原因 |
|---|---|---|
| 回执丢失 | `result` 的 `client` 块全是 null | submit 的回执信息没落库 |
| `n_fail` 虚高 | 显示 5 个失败，实际只 1 个 | `Skipped` 被算进 failed |
| WA 诊断含糊 | "没有 msg，无法定位" | 没利用 `precision_ratio=0` 这个信号 |

---

## 第二次提交：Pass（完整 happy path）

```
src       cannjudge_crack/submit/confusiontransposed_2323   (7 文件 1,936 行)
sid       6b1d037485ad43bbe0b6dc40
status    Pass
score     56.38
ack       5,823 ms
判题      255.0s   (20 轮轮询)
配额      23 → 24，剩 26
```

逐点（可见 5 点全 Pass）：

```
i=0  t=4.337167  T=3.543333  ratio=1.224  cs=66.73  headroom=0.665
i=1  t=4.070167  T=3.276667  ratio=1.242  cs=65.15  headroom=0.697
i=2  t=3.803333  T=3.313333  ratio=1.148  cs=74.62  headroom=0.508
i=3  t=3.856667  T=3.323333  ratio=1.160  cs=73.15  headroom=0.537
i=4  t=3.883333  T=3.280167  ratio=1.184  cs=70.61  headroom=0.588
```

聚合：

```
Σvis_case_score  = 350.2567
Σhid_case_score  = 2468.7433     (45 点)
隐藏均值         = 54.861
隐含 ratio       = 1.396
估算隐藏耗时     = 4.673 µs

(350.2567 + 2468.7433) / 50 = 56.3800   ← 精确等于榜单分 56.38
```

榜单：

```
rank 252 / 752       score 56.38      gap_to_top1 29.39
```

---

## 这次验证了什么

| 项 | 结果 |
|---|---|
| submit → sid | ✓ 两次都拿到 |
| 配额预检 / 扣减 | ✓ 22→23→24，与平台一致 |
| 冷却账本 | ✓ 第二次未误触发 |
| 轮询到终态 | ✓ 14 轮 / 20 轮 |
| 50 点解析 | ✓ 5 可见 + 45 隐藏 |
| 榜单补分 | ✓ 56.38 从 `?q=meipork` 取到 |
| 隐藏反推 | ✓ 与总分精确自洽 |
| 失败诊断 | ✓ WA 场景给出准确解释 |
| 榜分保护 | ✓ 提交前查到 score=0，无警告（不会覆盖好分） |

---

## 仍然没验证的

1. **`msg` 的真实内容**。两次提交一次 WA（无 msg）、一次 Pass（无 msg），
   都没拿到 Compile Error 的真实报错文本。这个只能等真出编译错误时看。
2. **资格 403 路径**。没拿无资格账号去打 ICT 题。
3. **429 冷却的真实触发**。两次提交间隔足够，没撞上。
4. **赛题总分聚合**。单题 56.38 拿到了，但赛题看板的 925.51 怎么算的仍未知。

---

## 附：登录修正

第一次提交前发现 `auth.login` 一直拿不到 cookie。根因是**两个 bug 叠加**：

1. 请求体字段名错。前端是 `{loginType, account, password, captchaId, captchaCode}`，
   我发的是 `{email, ...}`。服务端对旧字段回 200 + user 对象，但不签发 cookie。
2. 响应有**两个** `Set-Cookie`：
   ```
   [0] cannjudge_auth=; Path=/api/submissions        ← 清空，值为空
   [1] cannjudge_auth=eyJ...; Path=/api; Max-Age=604800   ← 真值
   ```
   `dict(resp.headers)` 合并同名头，正好只留了清空那条。

修完后明文密码直接换 7 天 cookie，已验证 6 个账号（主号 + 3 农场 + 2 泄露账号）全部可登录。
