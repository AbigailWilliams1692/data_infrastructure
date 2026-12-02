# 三个推荐样本


## 1. SQLite —— Chinook 数据库

这是最经典的 SQLite 样本之一，模拟一个数字音乐商店，包含多张表和完整的关系：

主要表：Artist、Album、Track、Customer、Invoice、InvoiceLine、Employee、Genre、MediaType、Playlist 等（共 11 张表）
优点：有真实业务含义、存在外键关系、数据量适中（约 1MB），非常适合测试 SQL 查询、Join、分页、增量抽取等逻辑
获取方式：
直接下载 .sqlite 文件：[github.com/lerocha/chinook-database/releases](https://github.com/lerocha/chinook-database/releases)（找 Chinook_Sqlite.sqlite）
或下载 Chinook_Sqlite.sql 脚本自己创建


## 2. OAuth 认证的 REST API —— GitHub API

GitHub 是最适合作为 OAuth 样本的公共 API 之一：

认证方式：OAuth 2.0（Authorization Code Flow）或 Personal Access Token（Bearer Token）
典型端点示例：
GET https://api.github.com/user（当前用户信息）
GET https://api.github.com/user/repos（用户仓库列表）
GET https://api.github.com/repos/{owner}/{repo}/issues
GET https://api.github.com/repos/{owner}/{repo}/commits
优点：文档极其完善、稳定、支持分页（Link header）、有 Rate Limit、既有公开数据也有需要授权的私有数据，非常适合练习 Token 管理、刷新、错误重试等逻辑
官方文档：[docs.github.com/en/rest](https://docs.github.com/en/rest)


## 3. RSS —— BBC News Top Stories

Feed 地址：https://feeds.bbci.co.uk/news/rss.xml
其他可靠备选：
Hacker News：https://news.ycombinator.com/rss
The Verge：https://www.theverge.com/rss/index.xml
TechCrunch：https://techcrunch.com/feed/
优点：完全公开、无需认证、标准 XML（RSS 2.0 / Atom）、结构稳定，适合测试 XML 解析、增量拉取（按 pubDate / guid 去重）等场景
