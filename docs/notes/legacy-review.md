# 前身库评审：`data_retrieval` v1.0.3

> 状态：可用｜最后核对：2026-11-30｜对应提交：`e037b49`（`D:\workspace\data_retrieval`）

本文件是 ADR-0001 ~ 0006 的证据来源。**目的不是批判，而是避免新库重复同一组选择。**
凡本文件列出的失效，`docs/notes/design-v1.md` 第 7 节都有对应不变量。

## 1. 结构性问题（设计层面）

| # | 现象 | 位置 | 根因 | 新库对策 |
| --- | --- | --- | --- | --- |
| 1 | 同一操作有三种表达：`@abstractmethod`、字符串注册表、wrapper 转发 | `model/data_provider.py:289`、`foreign_exchange/forex_data_provider_base.py:71`、`forex_data_provider_wrapper.py:108` | 按「名词」分类而非按「职责」分层 | 目录 + 类型化 `Query`，字符串只在门面出现（ADR-0006） |
| 2 | wrapper 继承 `DataModule` 而非 `DataProvider`，复制一份 config/connect，却不能当 provider 传 | `model/data_provider_wrapper.py:48` | 用继承做代码复用 | 组合代替继承；`Source` 唯一门面（ADR-0001） |
| 3 | 领域包与驱动包同层全量导出，装 SQLite 必装 `forex-python` | `data_retrieval/__init__.py:28-40`、`pyproject.toml:36` | 领域与机制混在一个命名空间 | 五层 + extras，`core` 零第三方（ADR-0001） |
| 4 | 每个源在构造函数里连库 / 建 HTTP Session | `sqlite3_data_provider.py:84`、`rest_api_data_provider.py:97`、`forex_python_data_provider.py:74` | 把「建立资源」当成初始化的一部分 | 不变量 1：构造无 IO |

## 2. 抽象失真（抽象没解释世界，只是被绕过）

| # | 现象 | 位置 | 新库对策 |
| --- | --- | --- | --- |
| 5 | 没有连接概念的源，把三个对象塞进 dict 冒充 `connection` | `forex_python_data_provider.py:83-89` | 传输与鉴权分离，无会话的源不需要 `connect`（ADR-0001） |
| 6 | 所有源都强制走「一条流式分页」的想象，实际无分页概念 | `model/data_provider.py:289` | 按 `kind` 给默认分页策略（ADR-0004） |
| 7 | 重试只存在于 REST 源的构造函数，SQL 源没有 | `rest_api_data_provider.py:100-108` | 策略由内核调度，源只声明（ADR-0005） |
| 8 | 双异常根：`DataProviderError` 与 `DataProviderWrapperError` 互不继承，wrapper 的异常无法被 `except DataProviderError` 捕获 | `model/exceptions.py:13`、`:49` | 单一错误树，按 `stage` 分类 |

## 3. 静默失效（模板没有被「必须被填」的机制约束）

| # | 现象 | 位置 | 后果 |
| --- | --- | --- | --- |
| 9 | `fetch_one` 传 `fetch="one"`，而形参名是 `fetch_mode`，关键字落进 `**kwargs` | `sqlite3_data_provider.py:299` vs `:186` | 单行查询返回全部结果，无报错 |
| 10 | `execute_many` 默认 `fetch_mode="all"`，在写操作上 `fetchall()`；且 `fetch_size` 引用不存在的 `kwargs` | `sqlite3_data_provider.py:244`、`:275` | 写操作抛 `ProgrammingError`，或 `NameError` |
| 11 | `register_data_provider` 往 list 下标赋值 | `data_provider_wrapper.py:260`（`__valid_data_sources` 定义为 list，见 `:47`） | `TypeError`，注册功能实际不可用 |
| 12 | `_make_request` 吞掉 `RequestException` 返回 `{}` | `rest_api_data_provider.py:178-180` | 失败变成空数据，类型校验永不触发 |
| 13 | `__name` 双下划线触发名称改写，`get_name()` 恒返回 `"BaseDataModule"` | `model/data_module.py:32`、`:71` | 多态被字符串悄悄破坏 |
| 14 | `__enter__` 文档写「自动连接」，实现只 `return self` | `model/data_provider.py:274-278` | 上下文管理器语义与文档相反 |
| 15 | README 宣称 async、`QueryResult`、hook 方法，实现中不存在 | `README.md:5-14` vs `__init__.py:46-70` | 文档与实现不一致，新人按文档写必失败 |

## 4. 结论

1. **根因只有一个**：抽象按名词切（Module / Provider / Wrapper），没有一条贯穿的管道，
   于是每种新功能都只能新开一个类，而类与类之间没有约定好的接缝。
2. **模板失效不是纪律问题，是结构问题**：`@abstractmethod` 只约束签名，不约束行为。
   旧库有 14 个模板方法，却有 7 个静默失效——因为没有任何机制要求「填空处必须被填」。
3. **可迁移的正面资产**：`utils/date_utils.py` 的区间切分思路、`forex` 领域的字段口径
   （`{base}/{target}` 键、日频对齐）在 `catalogs/` 里仍然可用，但不再以继承形式出现。

## 5. 对本库的直接约束

| 旧库教训 | 落到本库 |
| --- | --- |
| 抽象方法只约束签名 | 契约测试套件先于实现存在（P0 交付骨架） |
| 字符串穿透全链路 | 字符串只在门面，入口即解析（ADR-0006） |
| 领域与机制同包 | `catalogs/` 单列一层，`core` 零依赖（ADR-0001） |
| 静默兜底 | 不变量 3：禁止返回空值冒充成功 |
| 文档描述未实现的能力 | `docs/README.md` 的能力表按 `✅ / 🚧 / ⛔` 标记，未实现即写未实现 |
