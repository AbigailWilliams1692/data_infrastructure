# 契约测试套件

> 状态：可用（P1 阶段）｜最后核对：2026-12-01｜对应提交：未提交

本目录放「任何源实现都必须通过」的测试。它和 `tests/unit/` 的区别是：
单元测试验证某个函数的实现，契约测试验证**实现是否守约**——换了实现、换了源，测试不改。

## 现在有什么

| 文件 | 验证什么 | 状态 |
| --- | --- | --- |
| `test_invariants.py` | 六条不变量（构造无 IO、schema 全等、失败结构化、分页不可见、游标透传、源不覆写执行） | ✅ 20 例 |
| `test_composition.py` | 见证组合真实运行 + 登记表与构造器不得漂移 | ✅ 6 例 |
| `test_public_surface.py` | 公共面：单一错误根、阶段值机器可读、序列化字段稳定、不导出私有名 | ✅ 4 例 |
| `support.py` | 假源（`FakeSource` / `PagedSource`）与见证构造器 | ✅ 非测试模块 |
| `mechanisms.json` | 机制与见证组合的登记表，供 `scripts/check_composition.py` 校验 | ✅ 4 机制 4 见证 |

## 六条不变量的落点

| # | 不变量 | 用例 |
| --- | --- | --- |
| 1 | 构造不产生 IO | `test_construction_performs_no_io` |
| 2 | `RecordBatch.schema` 与声明全等 | `test_fetch_returns_declared_schema`、`test_schema_type_drift_is_rejected`、`test_missing_column_is_rejected` |
| 3 | 失败一律结构化 | `test_unknown_dataset_suggests_candidates`、`test_transport_failure_is_structured`、`test_decode_failure_is_structured` |
| 4 | 分页对下游不可见、早停不泄漏 | `test_stream_stops_fetching_after_break`、`test_stream_runs_every_step`、`test_cursor_is_forwarded_to_transport` |
| 5 | 逻辑请求与物理请求分离 | P2：重试落地后补「重试不改变计划步数」 |
| 6 | 加源不改内核 | `test_source_never_overrides_execution` + `check_imports.py` 门禁 |

不变量 5 的前半段（物理请求数 = 计划步数）已在 `test_stream_runs_every_step` 覆盖；
后半段依赖重试，属于 P3 的策略层。

## 怎么加一个源

1. 定义 `DatasetSpec` 与 `SourceSpec`，实现 `Source` 子类（通常只声明 `spec` 与 `datasets`）。
2. 在 `support.py` 加一个 builder，或直接在用例里注入传输与解码器。
3. 跑契约套件；六条不变量必须全过。
4. 若引入新机制（传输、解码器、鉴权方案），在 `mechanisms.json` 登记，并补到至少两个见证组合。
5. `python scripts/check_composition.py` 必须为 0，且 `test_composition.py` 会真的运行你的组合。
