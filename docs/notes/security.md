# 安全基线

> 状态：生效｜最后核对：2026-12-17｜适用版本：0.9.x
> 本文记录**当前生效的控制**与**已接受的风险**。改动其中任何一条，都要同时改这里和对应的测试。

`datainfra` 是库，不是服务：它不监听端口、不做认证、不存数据。威胁模型因此集中在三处——
**远端**（服务器返回什么）、**本地文件系统**（读哪个文件、写到哪里）、**日志**（凭据会不会漏出去）。

---

## 1. 信任边界与控制

| 边界 | 攻击者能控制什么 | 控制在哪 | 测试在哪 |
| --- | --- | --- | --- |
| 分页地址 | 响应里的 `Link` 头（`next_url`） | `http.py::_check_next_url`：只允许 http/https；拒绝 URL 内 userinfo；复用 `_same_host()` 拒绝跨主机与跨端口；拒绝 https→http 降级 | `test_http_guards.py`（6 例） |
| 路径模板参数 | 业务参数含 `/`、`?`、`#`、`..` | `http.py::_render_locator`：占位符值统一 `quote(str(val), safe="")` 百分号编码，防止路径穿越与查询串注入 | `test_transports.py`（1 例） |
| 重定向 | 302/303/307 的目标地址 | `_SameHostRedirectHandler`（`http.py`）与 `_send_with_redirects` / `_check_redirect`（`httpx.py`，强制 `follow_redirects=False`）：跨主机/跨端口拒绝；https→http 降级拒绝；非 http(s) 拒绝；上限 10 跳 | `test_http_guards.py`、`test_v090_features.py` |
| 凭据传输 | 调用方把源指向 http | `_check_cleartext`（`http.py` 与 `httpx.py` 共用）：带凭据的请求禁止走非回环 http；头部与合并后的最终查询串两条通道都查 | `test_http_guards.py`、`test_v090_features.py` |
| 日志与错误消息 | 参数里带 token 的 URL | `_printable_url` 抹掉查询串；`Secret` 的 `repr`/`str` 都是掩码，明文只有 `reveal()` | `test_policy_engine.py`、`test_records.py` |
| SQL | 表名**与过滤参数名** | 两者都过标识符白名单（正则以 `\Z` 收尾）+ 值全部参数绑定；失败回滚 | `test_transports.py`（2 例）、`test_sqlite_pipeline.py` |
| 本地文件 | 数据集 `locator` | `resolve()` 后必须仍在根目录内；`..` 与绝对路径都拒 | `test_csv_transport.py`、`test_file_pipeline.py` |
| 令牌端点 | 方案配置的 `token_url` 与 302 重定向 | `token_client.py`：先强制协议仅允许 `http/https`（拦 `file://localhost`），再要求非回环必须 https；`_SameOriginRedirectHandler` 拒跨主机/跨端口/降级重定向 | `test_policy_engine.py`（4 例） |
| XML 载荷 | 远端返回的 XML 文本 | 含 `DOCTYPE` 即拒：实体扩展是 billion laughs 的入口，feed 从不需要它 | `test_reader_guards.py`（2 例） |
| 代码执行 | — | 全库无 `eval` / `exec` / `pickle` / `subprocess` / shell | 全量 grep（CI 无自动化，见 §4） |

**设计取向**：越界一律**抛错**而不是降级。重定向、下一页、明文凭据这三条路径都选择"拒绝并说明原因"，
因为静默降级（例如自动把 http 改 https）会让调用方以为自己用的是安全链路。

## 2. 已接受的风险

这些是**知情接受**，不是遗漏。每条都写了触发条件与届时怎么改。

| # | 风险 | 为什么不修 | 什么时候必须重新评估 |
| --- | --- | --- | --- |
| R1 | `CsvTransport` 的 `replace` 模式用 `mkstemp` 建临时文件（POSIX 权限 `0600`），`os.replace` 后文件比 `append` 模式（`0644`）更严 | 更严不是漏洞；改成 0644 反而要在多用户目录里放开权限 | 出现"另一个用户/进程读不到落地文件"的报告 → 显式传 `mode` 或在文档里说明 |
| R2 | `CsvTransport(formula_guard=)` 默认关闭：`= + - @` 开头的字符串写进 CSV 后，用表格软件打开会被当公式执行 | 打开就改变磁盘字节，机器往返会读到多出来的前缀；库的主要读者是程序 | 库被用于"生成给人看的报表" → 默认值应改，或提供 `to_excel` 之类专用出口 |
| R3 | `Provenance.params` 会记录查询参数；若某个源把 token 声明成数据集参数（而非走 `policies`），它会进日志 | 当前四个源都没有这种声明；在契约层过滤参数名属于猜测 | 新增源把密钥写成 `ParamSpec` 时 → 在 `Provenance` 里按名脱敏，或禁止凭据类参数名 |
| R4 | 头部注入（凭据值含 CRLF）由 `http.client` 抛 `ValueError` 兜底，最终收敛成 `TransportError` | 不可利用，只是错误信息偏技术化 | 出现"错误信息看不懂导致排查困难"的反馈 → 在 `prepare` 里显式校验头部值 |

## 3. 明确不做的事

- **不做凭据轮换与多密钥池**：轮换是运维策略，库只保证"同一时刻一个有效凭据"（`tech-debt` 取舍表）。
- **不校验 TLS 证书之外的东西**：证书校验交给标准库默认配置，没有开关可以关掉它。
- **不限制目标主机范围**：库可以指向任意 http(s) 主机——这是它的用途。SSRF 防护属于调用方部署层
  （出口白名单 / 网络策略），库只保证"不会去碰 URL 里写不出的协议"。
- **不做请求体大小限制**：读侧由远端决定，写侧由 `max_batch_rows` 控制行数；字节级上限交给传输层配置。

## 4. 未自动化的部分（如实说明）

- **危险调用扫描靠 grep**：没有静态分析规则持续拦住 `eval` 之类的新增用法。若要自动化，
  应进 CI 而不是靠人工复查。
- **依赖供应链只覆盖运行时**：运行时零第三方依赖；`dev` 组（pytest / ruff / mypy / twine）未做
  哈希锁定或 SBOM。
- **没有模糊测试**：解码器（JSON / XML / CSV）对畸形输入只保证"抛 `DecodeError`"，没有做系统性模糊。

## 5. 复审记录

- 0.7 发布前复审：`docs/notes/review-0.7.md`（发现 3 个问题已修，其中 CSV 公式注入即本文件 R2 的由来）。
- 0.7.1 全量复审：`docs/notes/review-0.7.1.md`（发现并修复 `token_client.py` 协议绕过与重定向缺口、`http.py` 路径参数编码与 `next_url` 端口/降级守卫，详见 0.7.2 变更）。
- 本次复审的**范围**：`src/` 全量、`scripts/` 两道门禁、`examples/`、仓库与 CI 配置。
  **不是**合规意义上的渗透测试：没有构造恶意服务端做端到端验证，没有审计第三方工具链。
