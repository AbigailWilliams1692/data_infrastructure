# AGENTS.md · data_infrastructure

> 本文件只回答两件事：**什么时候该翻哪本手册**，以及**翻到哪一份**。
> 规范正文、代码模板、门禁命令一律不在本文件复述——副本必然漂移，漂移后两份都不可信。
> 唯一真源：`.workbuddy/skills/`。

**扩充本文件的规则**：新增技能 = 注册表加一行；单节超过 40 行、或出现第二张完整路由表时拆分；
任何「具体怎么做」的内容不进本文件，进技能。

---

## 1. 技能注册表

| 技能 | 触发 | 入口 | 覆盖关系 |
| --- | --- | --- | --- |
| `python-dev-standard` | 写 / 改 / 评审 `.py`；建工程；定分层；打包发布；写 `docs/` | `.workbuddy/skills/python-dev-standard/SKILL.md` | — |

新技能接入 = 写它的 `SKILL.md`（description 里写清触发条件）+ 本表加一行 + 标注「替代 / 补充 / 无关」。
不在本文件展开它的规则。

## 2. 什么时候翻、翻哪份

**分岔**：如果你是在**用这个库搭新项目**（不是改这个库本身），本文件与技能都不覆盖那个场景。
读 [`docs/notes/for-agents.md`](docs/notes/for-agents.md)：全量签名、接源决策表、可复制骨架、
14 条陷阱与领域建议都在那一份里。

**第一站，每次开工都读**：`SKILL.md`——红线、形态判据、工作流、门禁命令、合法偏离。

**第二站，按触发信号只读 1–2 份**：

| 触发信号 | 读 |
| --- | --- |
| 写 / 改 `.py`：命名、banner、分区、docstring、类结构 | `references/01-code-style.md` |
| 定结构、拆模块、分层、写接口契约、做选型 | `references/02-engineering-design.md` |
| 异常、日志、鉴权、DB 访问、测试、CI、Git | `references/03-quality-and-process.md` |
| 写 / 更新 `docs/` 交接文档 | `references/04-documentation.md` |
| 拿不准该建哪种工程 | `references/05-project-archetypes.md` |

**第三站，要动手时**：`assets/` 直接复制——`module_template.py` 单文件、`project-skeleton/` 服务型、
`package-skeleton/` 库型；`scripts/` 直接执行，不要照着重写。

**不必翻**：非 Python 代码（TS / Shell / SQL）、只读不改、与代码无关的写作。

**边界情况**：一次性临时脚本（不提交、不交付）可用最简写法；一旦被提交、复用或被 `import`，
立即按规范重写。工作区 `scripts/` 下的脚本属正式资产，完整适用。

用 Grep 定位到小节再读。一份 reference 动辄数百行，读全文会挤掉你手里的代码。

## 3. 开工前必须回答：这是哪种工程

有请求从外面进来 → 服务型；会被别的代码 `import` → 库型。**判据见 `SKILL.md`「第 0 步」**，
不要凭印象分。拿不准就问用户——选错要重建整个目录。

## 4. 交付前

门禁命令原文、退出码含义、合法偏离的判定条件，全在 `SKILL.md`「工作流 → 交付前」。
退出码非 0 不得交付，不得以「改动很小」为由跳过。

## 5. 边界

- **本仓库特有的约定**写在这个仓库自己的 `AGENTS.md` 或 `docs/`，不写进技能。
- **本仓库只消费技能，不改技能**：技能以 submodule 挂载，版本随父仓库锁定。要改规范就回上游仓库
  （`AI助理` 那份）改并 push，再在这里执行
  `git submodule update --remote .workbuddy/skills/python-dev-standard`。
  不要在 `.workbuddy/skills/python-dev-standard` 里面直接 commit——那是游离 HEAD，改动会丢。
- **`assets/*/AGENTS.md` 不是本文件的源**：那是「某个形态的新项目该怎么写」的模板，
  复制到新项目根后归那个项目所有，与本文件无同步关系。

## 6. 通用行为

先读再写（沿用既有范式，不引入第二套）· 模板优先（不手抄旧模块）· 不猜（缺信息就问）·
不静默降级（跑不过的检查如实报告）· 不留死代码。

## 7. 本仓库形态

**库型**（被判据 1 排除：没有请求从外面进来；命中判据 2：会被别的代码 `import`）。
因此：`src/datainfra/` 布局、`py.typed` 必须存在、公共面只从 `__init__.py.__all__` 出去、
不跑 `check_architecture.py`（库没有四层，跑了只会制造假规则）。

库型红线与交付清单见技能内 `assets/package-skeleton/AGENTS.md`，此处不复述。

本仓库比骨架多两道自制门禁，已进 CI 与 pre-commit：

```bash
python scripts/check_imports.py      # core 零第三方 + 单向依赖 + diff 三档归类
python scripts/check_composition.py   # 机制见证组合登记（ADR-0007）
```

架构与阶段状态从 `docs/README.md` 读起，代码落层依据见 `docs/architecture.md`。
