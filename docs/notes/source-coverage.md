# 数据源覆盖清点

> 状态：可用｜最后核对：2026-11-30｜对应提交：未提交

本文件是 ADR-0007 的证据：把 `docs/sample_sources/additional_sources.md` 的约 40 个类别，
逐个折算成**需要新增几个机制**，而不是"需要接入几个源"。

## 1. 清点方法

一个源 = 六根轴的组合（传输 / 鉴权 / 分页 / 解码 / 语义 / 配额）。所以清点时问的是
「这个源能不能用现有的轴拼出来」，而不是「这个源我有没有做过」。
只要有一根轴缺实现，就记一次增量。

## 2. 逐类账

| 类别 | 举例 | 需新增 | 增量 |
| --- | --- | --- | --- |
| 关系型数据库 | MySQL / PostgreSQL / SQL Server / Oracle / SQLite / MariaDB | 无（`sql` 传输 + `table` 解码 + 密码鉴权已覆盖） | 0 |
| SaaS 平台 | Salesforce / HubSpot / Shopify / Stripe / Slack / Jira / Notion / Airtable / Sheets / 广告平台 | 无（HTTP + Key/OAuth2 + offset/游标 + JSON，四种分页范式已覆盖其全部形态） | 0 |
| REST API | Key / Bearer / Basic / OAuth2 / JWT | 无（P2 已含三种 scheme） | 0 |
| RSS / Atom | BBC、Hacker News | 无 | 0 |
| 时序数据库 | InfluxDB（HTTP + token）、TimescaleDB（PG 协议） | 无 | 0 |
| 日志文件 | 应用日志、访问日志 | 无（文件传输 + 行解码） | 0 |
| 云盘 / 协作存储 | Google Drive、SharePoint | 无（REST + OAuth2） | 0 |
| SOAP / XML-RPC | 老系统 | XML 信封处理，可复用 `xml` 解码 | +1 |
| GraphQL | GitHub v4、Shopify Admin | 查询构造辅助（可先手写查询串） | +1 |
| 数仓 / OLAP | Snowflake、BigQuery、Redshift、ClickHouse、DuckDB | 传输复用 `sql`；缺 JWT keypair 与 service account 两种鉴权 | +2 |
| 对象存储 | S3、GCS、Azure Blob | 缺签名鉴权（SigV4 类）；分页复用 list 游标 | +1 |
| NoSQL | MongoDB、Redis、Cassandra、Neo4j | 缺「进程内 SDK」传输（四者共用一份） | +1 |
| 半结构化文件 | Parquet / Avro / ORC（`pyarrow` 一份）、Excel（`openpyxl`） | 解码器，走 extras | +2 |
| 远程文件协议 | SFTP / FTP / HDFS | 传输 | +1 |
| gRPC | 内部服务 | 传输（HTTP/2 + protobuf 帧） | +1 |
| 邮件 | IMAP / POP3 | 传输（会话 + UID 序列） | +1 |

## 3. 汇总

| 项 | 数量 |
| --- | --- |
| 清单中的源类别 | ≈ 40 |
| v1（P2）覆盖 | 3 类源，但压满全部六根轴 |
| 剩下的类别需要的机制实现 | **约 10 个**（4 传输 + 4 解码 + 2 鉴权，部分可合并） |
| 平均折算 | 一个机制实现 ≈ 覆盖 4 个源类别 |

此前口头估算为「+6~8 个实现」，逐类清点后是**约 10 个**。差异来自 NoSQL、gRPC、SFTP、IMAP
四个传输各自需要一份实现——它们不能共用 HTTP 或 DB-API。这不影响结论：增长是 O(机制)，不是 O(源)。

## 4. 明确不做的三类

| 类别 | 为什么不做 | 若真需要 |
| --- | --- | --- |
| 推送类（Webhook、MQTT、Kafka / PubSub 订阅） | 不是拉取，是接收端 + 背压 + 位点管理；`fetch` 语义装不下 | 独立包或独立服务，不进 `core` |
| CDC（Debezium、binlog / WAL） | 不是查询，是日志订阅 + 位点 | 消费专业组件的结果，本库只读其结果表 |
| 浏览器渲染（Playwright） | 传输、分页（点"下一页"）、解码（DOM）三轴同时退化，正交假设破产 | 独立包；简单静态页仍可用 HTTP + HTML 解码 |

## 5. 这张表怎么用

新增一个源之前，先在本表找到它所属的类别：

1. 标 0 的 → 直接写 `Source` 子类 + `DatasetSpec`，不该碰任何机制。
2. 标 +1 的 → 先确认真的需要（现有组合拼不出来），再新增那一个机制文件。
3. 属于第 4 节三类的 → 停手，先确认是不是应该换一种做法。

判断"能不能拼出来"的标准只有一条：**换掉任一轴，其余五轴代码不动**（ADR-0007）。
若某个源必须同时改两根轴才能接入，说明它落在两类的边界上，需要重新分类，而不是加分支。
