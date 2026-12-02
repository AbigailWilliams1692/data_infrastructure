# 新增一个数据源：放哪、拆几个文件

> 状态：生效｜最后核对：2026-12-02｜适用版本：0.7.x

这份说明回答三个反复出现的问题：新源该进 `datainfra` 仓库还是自己的项目？要写几个文件？每个文件放什么？

结论先给：**默认放你自己的项目里。库里只保留「机制」和「参照实现」。**

---

## 1. 先判断：进库还是留在项目

`datainfra` 的模块清单里，`sources/` 只有四个实现（SQLite、REST JSON、RSS、CSV 文件）。它们不是「我们支持的供应商」，而是**四种接入形态的参照实现**：本地关系库、带分页的 REST、单请求的 XML、本地文件。你可以照抄，但不必等库里支持你的供应商。

用三个问题判断：

| 问题 | 是 → 留项目 | 否 → 可以考虑进库 |
| --- | --- | --- |
| 这是**某一家**供应商的约定（字段名、端点、鉴权头、翻页参数）吗？ | ✔ | |
| 别人拿到这个源，几乎一定要改端点或字段名才能用吗？ | ✔ | |
| 它用的是**新的协议形态**（不是 JSON/XML/CSV 之一，或分页不是 Link/offset/token 之一）吗？ | | ✔ |

这跟「有没有价值」无关，跟**复用半径**有关。`ExampleCorp` 的行情端点只对 ExampleCorp 有意义，它的价值在业务里，不在库里。反过来，「定长文本解码器」「protobuf 解码器」「按日期窗口推进的计划」这类东西，第十家供应商还是同一个形状，那才是机制。

一个直接后果：库的 `sources/` 不会随你接入的供应商数量增长。现在 4 个，接了 20 家之后还是 4 个。

## 2. 文件结构

最小可用是**两个文件**；协议有怪癖时**三个**。

```
myproject/
├── vendors/
│   └── acme/
│       ├── __init__.py     # 出口：只 re-export
│       ├── datasets.py     # 声明：Schema / DatasetSpec / 字段映射
│       ├── transport.py    # 协议怪癖（按需）
│       └── source.py       # 装配：拼出可用的 Source
└── tests/
    └── test_acme.py        # 用假传输跑，不需要网络
```

可运行范例：[`examples/07_vendor_source/`](../examples/07_vendor_source)。

### `datasets.py` —— 唯一必写的文件

只放声明，不放逻辑：

```python
BARS = DatasetSpec(
    name="acme.bars",
    kind=Kind.SERIES,
    output=BARS_SCHEMA,          # 列名与类型，是契约
    locator="/v1/bars/{symbol}", # 路径模板，占位符名 = 参数名
    params=(ParamSpec(name="symbol", ..., required=True), ...),
    write=None,                  # 只读；要给写能力就是 WriteSpec(...)
)
FIELD_MAP = {"ts": "t", "close": "c"}   # 声明名 → 供应商字段名
RECORDS_PATH = "$.data"                  # 行在 JSON 里的位置
```

判断标准：这个文件应该能直接交给同事当数据字典用。如果里面出现了 `if`、`try`、`requests`，说明放错了。

### `source.py` —— 装配，通常不需要类

```python
def build_acme(base_url=BASE_URL, *, api_key=None, inner=None, policies=None):
    transport = AcmeTransport(inner or HttpTransport(base_url))
    return RestJsonSource(
        base_url,
        datasets=(BARS,),
        records_path=RECORDS_PATH,
        field_map=FIELD_MAP,
        transport=transport,
        policies=with_auth(policies, api_key),
    )
```

**大多数供应商不需要 `class AcmeSource(Source)`。** `RestJsonSource` 已经覆盖「JSON over HTTP + 翻页」，差的只是声明。写子类的三种情形（只有三种）：

1. 响应不是 JSON / XML / CSV 这类通用形状；
2. 一次取数要多个不同端点拼起来；
3. 分页既不是 Link、也不是 offset、也不是单一 token。

第 3 种通常用 `Plan` + `Step.params` 表达（按日期窗口推进），见 `examples/05_custom_source.py`。

### `transport.py` —— 只在协议不合标准时需要

传输层是**唯一能读响应的地方**，所以「下一页在哪」这类信息必须在这里取出：

| 供应商的翻页方式 | 处理位置 |
| --- | --- |
| `Link: <...>; rel="next"` 头 | `HttpTransport` 已内置，声明 `follow_cursor=True` 即可 |
| `?offset=&limit=` | `SqlTransport` 已内置；REST 用 `Step.params` 逐页给 offset |
| 正文里的 `next_cursor` / `nextPageToken` | **包一层传输**，把它提升成 `Cursor(token=...)` |
| 按时间窗口推进 | 不用传输，`plan()` 里给每个 `Step` 不同的 `params` |

包传输的写法是装饰，不是继承：

```python
class AcmeTransport:
    capabilities = TransportCapabilities()

    def send(self, request):
        actual = request
        if request.cursor and request.cursor.token:
            actual = replace(request, params={**request.params, "cursor": request.cursor.token})
        response = self._inner.send(actual)
        return replace(response, cursor=self._next_cursor(response.payload))
```

好处是它与内层协议无关：同一份代码可以套在 `HttpTransport`、`SdkTransport` 或测试用的 `CallableTransport` 上。

### `__init__.py` —— 只做出口

```python
from acme.datasets import BARS
from acme.source import build_acme
__all__ = ["BARS", "build_acme"]
```

这一条与库本身的原则一致：内部实现不进入公共面（ADR-0006）。

## 3. 三条硬边界

写源时最容易破的三件事，破一条就白用了这套管道：

1. **不要在源里写重试、限流、鉴权循环。** 它们是 `Policies`，由内核在每次尝试时施加。自己写 `while` 重试会绕过限流计数，`provenance.retries` 也会失真。
2. **不要继承具体源。** `class AcmeSource(RestJsonSource)` 会把你的代码钉在别人的实现细节上；要用的是它的声明与装配，不是它的类。
3. **不要在源里打印或记日志。** 出处（`Provenance`）已经是可观测入口，混进 `print` 之后 CI 与 Agent 输出都会被污染。

## 4. 怎么验证一个新源

不需要网络，也不需要真密钥：

```python
def test_acme_reads_bars():
    transport = CallableTransport(lambda request: TransportResponse(payload=RECORDED))
    source = build_acme(inner=transport)

    batch = source.fetch("acme.bars", symbol="AAPL")

    assert batch.row_count == 2
    assert batch.schema.signatures == BARS.output.signatures
    assert batch.provenance.physical_requests == 1
```

要覆盖的清单（与库内契约测试同一套）：

| 关注点 | 断言什么 |
| --- | --- |
| 目录 | `source.catalog()` 能列出数据集、列名、参数 |
| 类型 | 取回的值是声明类型，不是字符串 |
| 翻页 | 两页数据 → 两次请求，第二次带上了游标参数 |
| 参数 | 未声明的参数被拒（`ParamError`），日期传字符串被拒 |
| 失败 | 401 → `AuthError`；429 → `RateLimitError` 并按 `Retry-After` 等待 |
| 写（若声明） | 只读数据集被拒（`CapabilityError`）；`APPEND` 不自动重试 |
| 超限 | 页数超过 `max_steps` → `PageLimitError`，而不是静默截断 |

## 5. 注册与命令行

要让 `python -m datainfra catalog` 看到你的源，写一个模块级函数即可：

```python
# myproject/registry.py
from datainfra.catalogs import SourceRegistry
from vendors.acme import build_acme

def registry() -> SourceRegistry:
    reg = SourceRegistry()
    reg.register("acme", build_acme)
    return reg
```

```bash
python -m datainfra --module myproject.registry catalog
python -m datainfra --module myproject.registry fetch acme.bars --params '{"symbol": "AAPL"}'
```

## 6. 反模式

| 写法 | 问题 |
| --- | --- |
| 在 `datasets.py` 里放 `requests` 调用 | 声明与实现混在一起，别人无法只读声明做校验 |
| 把供应商的 30 个端点一次性全声明 | 没测过的声明等于没有；按用到的端点逐个加 |
| 用 `field_map` 掩盖语义不一致 | 字段名不同可以映射；**含义**不同（复权价 vs 原始价）必须新建列名 |
| 在源里缓存响应 | 缓存策略与失效条件属调用方；库只保证「这次取到的是什么」 |
| 自己拼 SQL / URL | 用 `SqlTransport` / `HttpTransport`，标识符与参数已做校验 |
| 给 `APPEND` 数据集加自动重试 | 重放会写两遍；要重试请提供幂等键 |

---

相关：`docs/architecture.md`（分层边界）· `docs/adr/0005-kernel-owns-the-loop.md`（为什么源不写循环）· `docs/adr/0013-cursor-driven-plan.md`（分页归属）
