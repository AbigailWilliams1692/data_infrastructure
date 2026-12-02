# 新增一家 REST 供应商：目录怎么排

这个目录是一个**可运行的最小范例**，回答「新源放哪、拆几个文件」。

```bash
python examples/07_vendor_source/run.py
```

不联网、不需要密钥：`run.py` 用录好的两页响应替换了最内层传输，其余全是生产代码。

## 文件职责

```
07_vendor_source/
├── acme/
│   ├── __init__.py     # 出口：只 re-export，不含逻辑
│   ├── datasets.py     # 声明：Schema / DatasetSpec / 字段映射   ← 唯一必写
│   ├── transport.py    # 协议怪癖：正文游标 → 端口游标            ← 按需
│   └── source.py       # 装配：声明 + 传输 + 凭据 → 一个可用的源
└── run.py              # 用法：换掉最内层传输即可离线验证
```

**两个文件就能开工**：`datasets.py`（声明）加一个装配函数。
第三个文件 `transport.py` 只在供应商的协议不合标准时才需要——Acme 把下一页
token 放在响应正文里，而端口期待它在响应游标上，这件事只能由传输层吸收。

## 为什么没有 `AcmeSource` 类

Acme 是 JSON over HTTP，行在 `$.data`，字段用短名，用 token 翻页。
这四件事分别由 `RestJsonSource`、`records_path`、`field_map`、`AcmeTransport` 覆盖了。
再包一层子类只是多一个需要维护的名字，没有任何新行为。

真正需要写 `class XxxSource(Source)` 的情况只有三种：

1. 响应不是 JSON / XML / CSV 这类通用形状（定长文本、protobuf、Excel）；
2. 一次取数要多个**不同端点**拼起来（先查合约再取行情）；
3. 分页既不是 Link、也不是 offset、也不是单一 token（按日期窗口推进，
   用 `Plan` + `Step.params` 表达，见 `examples/05_custom_source.py`）。

## 换成你自己的供应商

1. 改 `datasets.py`：schema、`locator`、`params`、`field_map`、`records_path`；
2. 改 `source.py`：`BASE_URL`、密钥头部名、数据集元组；
3. 如果翻页方式特殊，改 `transport.py`；
4. 跑 `run.py`，把假响应换成真实响应。

详细判定标准见 [`docs/notes/adding-a-source.md`](../../docs/notes/adding-a-source.md)。
