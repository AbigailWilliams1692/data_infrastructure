# 常见数据源类型 Brainstorm

在数据基础设施 / ETL / 数据集成场景中，常见数据源大致可按以下维度分类：

## 1. 数据库类
关系型数据库：MySQL、PostgreSQL、SQL Server、Oracle、SQLite、MariaDB
NoSQL：MongoDB（文档）、Redis（键值）、Cassandra / HBase（宽列）、Neo4j（图）
数据仓库 / OLAP：Snowflake、BigQuery、Redshift、ClickHouse、DuckDB
时序数据库：InfluxDB、TimescaleDB


## 2. API 类
REST API（API Key / OAuth2 / Bearer / Basic Auth / JWT）
GraphQL
SOAP / XML-RPC（老系统仍常见）
gRPC
Webhook（推送式）


## 3. 文件 / 存储类
本地或远程文件：CSV、JSON、XML、Parquet、Avro、ORC、Excel
对象存储：Amazon S3、Google Cloud Storage、Azure Blob
文件系统 / 协议：SFTP、FTP、NFS、HDFS、Google Drive、SharePoint


## 4. 流式 / 消息类
消息队列：Kafka、RabbitMQ、Amazon SQS、Google Pub/Sub
流处理：Kinesis、Azure Event Hubs
Change Data Capture (CDC)：Debezium、数据库 Binlog / WAL


## 5. SaaS / 应用类（通常通过 API 或专用连接器）
CRM / Marketing：Salesforce、HubSpot、Marketo
电商：Shopify、Stripe、PayPal
协作：Slack、Jira、Notion、Airtable、Google Sheets
广告：Google Ads、Facebook Ads、TikTok Ads


## 6. 其他常见类型
RSS / Atom Feed
邮件（IMAP / POP3）
日志文件（应用日志、访问日志）
IoT / 传感器数据
网页抓取（Scraping，通常作为最后手段）
EDI（电子数据交换，B2B 场景）

# 总结

这三类样本（SQLite + OAuth REST + RSS）覆盖了本地结构化数据库、需要认证的远程 API 和公开半结构化 Feed 三种典型接入模式，是做通用数据源适配层的好起点。如果你需要针对其中某一个写具体的适配器代码骨架，也可以继续说。