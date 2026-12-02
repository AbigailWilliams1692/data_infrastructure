# ADR-0006 目录是一等产物，字符串标识只活在门面

> 状态：已采纳｜日期：2026-11-30｜决策者：项目所有者 + 架构评审｜关联：ADR-0002、ADR-0004、`docs/notes/design-v1.md` 第 8 节

## 背景

使用方明确：**库优先，未来再包装成 Agent/MCP 工具**。这两个目标对 API 形状的要求并不相同：

- 库优先要求调用手感好：`source.fetch(...)` 直接返回对象，参数是 Python 类型，错误是异常。
- MCP 要求可发现与可序列化：工具列表、JSON Schema 形式的参数、结构化返回值。

前身库两头都不占：既没有目录（能力写在 README 里），又用字符串 `data_point` 穿过了整条链路，
导致拼错名字只在运行时炸，且无法回答「这个源到底能提供什么」。

关键判断：**目录若靠事后挖掘，MCP 集成就是一次性专门工程，并且会随代码漂移**；目录若是一等产物，
MCP 导出退化为遍历。

## 决策

1. `Source.catalog()` 返回 `Catalog`，内含 N 个 `DatasetSpec`，是公共 API 的第一等产物。
2. 每个 `DatasetSpec` 自带：名称（点分命名，如 `equity.bars.minute`）、描述、参数 schema、输出 schema、`kind`。
3. **字符串标识只允许出现在门面边界**：`fetch("equity.bars.minute", ...)` 在入口处解析一次，
   转成带类型的 `Query` 与 `DatasetSpec` 后进入内核。内核内部不再出现字符串分发。
4. 命名空间用点分三级：`<领域>.<对象>.<粒度>`。领域用于分组，不做权限或路由语义。
5. MCP 导出是 `export/mcp.py` 里的一个函数：遍历 catalog，把每个 spec 映射成一个 tool 描述。
   它不引入任何 MCP 依赖，只产出 JSON 可序列化的字典。

```python
# 门面签名草案，不是实现
def fetch(self, dataset: str, /, **params: Any) -> RecordBatch: ...
def stream(self, dataset: str, /, **params: Any) -> Iterator[RecordBatch]: ...
def catalog(self) -> SourceCatalog: ...
```

## 备选方案

| 方案 | 优点 | 代价 | 结论 |
| --- | --- | --- | --- |
| Agent/MCP 优先：工具描述与可序列化结果是第一等产物 | MCP 集成最省事 | 早期写起来啰嗦；每个返回值都要考虑序列化；Python 调用手感是副产品 | 不采纳为当前目标，保留为 v2 的 `integrations/` |
| 服务优先：稳定契约、依赖注入、异步为一等 | 适合被其他服务调用 | 过早背上版本兼容包袱；原型迭代慢 | 不采纳 |
| 无目录，能力写在 README 与类型提示里 | 零成本 | 拼错名字只在运行时炸；MCP 导出需另做工程；README 必然过期 | 不采纳 |
| 库优先 + 目录一等 + 边界翻译 | 手感与可发现性兼得；MCP 后期几乎是免费的 | 每个源多写一份声明；声明可能与实现不符 | 采纳 |

## 后果

- 正面：调用错误在入口即失败，异常里附带可用数据集列表，不需要翻文档。
- 正面：MCP 导出约 20 行；同一份目录还能生成 README 的能力表与 CLI 的补全。
- 负面：**目录会说谎**。spec 写了 `volume: int` 而真实响应给的是字符串，下游就按错的类型干活。
  这是本决策最大的风险，缓解见下。
- 负面：每个源多一份声明成本；数据集多时维护负担明显（用 ADR-0004 的 `scaffold` 缓解）。
- 正面：因为目录里没有「凭据」，它可以安全地序列化给 Agent 或写进文档。

## 验证方式

1. **目录-实现一致性**：契约测试对每个 spec 用默认参数实际取一次（录制 fixture，不打网络），
   断言返回 `RecordBatch.schema` 与 spec 全等。这条是防止「目录说谎」的唯一硬约束。
2. **名称解析**：`fetch("equity.bars.minut")` 必须抛 `DatasetNotFoundError`，且消息里包含最接近的候选名。
3. **MCP 导出合法性**：导出的 tool 描述用 JSON Schema 元 schema 校验通过，且 `parameters` 与 spec 的参数 schema 同构。
4. **无字符串穿透**：`kernel/` 下不允许出现 `dataset: str` 之外的字符串分发（人工评审 + `check_imports.py` 规则 4）。
