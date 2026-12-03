# 发布流程

> 状态：生效｜最后核对：2026-12-03｜适用版本：0.7.x

发布是**打标签**触发的，不是手动上传。整个链路上没有长期令牌：认证靠 PyPI 的
Trusted Publishing（OIDC），仓库里因此没有任何可以被泄漏的发布凭据。

## 1. 一次性配置（只做一次）

**第一次发布要用「pending publisher」，不是「trusted publisher」。** 项目还不存在时，PyPI 上没有
项目设置页可以配 publisher。0.7.0 就卡在这里：标签推上去、guard 与 build 都过了，
上传那一步才抛一个难读的 OIDC 错误。

配置时有两个独立的陷阱，各自都会导致 403：

| 陷阱 | 表现 | 原因 |
| --- | --- | --- |
| 没配 pending publisher | OIDC 换令牌阶段就失败 | 项目不存在，也没有认领它的声明 |
| **配了，但项目名与 `[project].name` 不一致** | 令牌换到了，上传被拒 | 令牌被限定在 publisher 所属的项目里，上传 `datainfra` 不能落到 `data-infrastructure` 名下 |

既然「publisher 挂在哪个项目名下，就只能往那个项目发」，填表前先看一眼
`pyproject.toml` 的 `[project] name`，用它（PyPI 规范化后的形式）原样填进去。
发布工作流的预检会把**实际上传的名字**打进日志，失败时先看那一行。

| 场景 | 去哪配 | 叫什么 |
| --- | --- | --- |
| 项目**尚不存在**（首发） | <https://pypi.org/manage/account/publishing/> | Pending publisher |
| 项目已存在 | 项目页 → Settings → Publishing | Trusted publisher |

两处填的字段完全一致：

| 字段 | PyPI | TestPyPI |
| --- | --- | --- |
| PyPI Project Name | `datainfra`（= `[project].name`，不是仓库名） | `datainfra` |
| Owner | `AbigailWilliams1692` | 同左 |
| Repository name | `data_infrastructure` | 同左 |
| Workflow name | `publish.yml` | 同左 |
| Environment name | `pypi` | `testpypi` |

`environment` 名字必须与 `.github/workflows/publish.yml` 里的完全一致，否则 OIDC 换不到令牌。
建议给 `pypi` 环境加 required reviewers——发布就会变成一次需要人工批准的作业。

## 2. 每次发布

```bash
# 1) 版本只改一处
#    src/datainfra/_version.py  →  __version__ = "0.8.0"

# 2) CHANGELOG 加小节，日期写当天
#    ## [0.8.0] - 2026-12-10

# 3) 本地把八道门跑一遍（见 docs/README.md）
pytest -q            # 覆盖率低于 85% 会失败

# 4) 提交并推送
git push origin main

# 5) 打标签推上去，发布开始
git tag v0.8.0
git push origin v0.8.0
```

标签推上去之后，`guard` 作业会先做三项一致性检查，任一不过直接停：

| 检查 | 不过时的报错 |
| --- | --- |
| 标签版本 == `_version.py` | `标签 v0.8.0 与 _version.py 的 0.8.0 不一致` |
| CHANGELOG 有该版本小节 | `CHANGELOG.md 缺少 0.8.0 的小节` |
| 该小节已标日期 | `仍标着「未发布」，改成发布日期再发` |

## 3. 先演练，再发正式

`Publish` 也支持手动触发：`Actions → Publish → Run workflow → target: testpypi`。

演练用 `skip-existing: true`，同一个版本可以反复试；正式索引不允许覆盖——
同版本重发说明版本号该往上走了。

```bash
pip install -i https://test.pypi.org/simple/ datainfra
```

## 4. 发布后自检

```bash
pip install datainfra==0.8.0
python -c "import datainfra; print(datainfra.__version__)"
datainfra --help            # 命令行入口来自 [project.scripts]
```

确认三件事：版本号对得上、`datainfra` 这个命令存在、`pip show datainfra` 的
Requires 是空的（核心零第三方依赖）。

## 4.5 标签已推、但发布失败

标签不用删，也不用重打——上传没成功时 PyPI 上什么都没发生。修好配置（九成是 publisher 没配或
environment 名字写错）之后：

- Actions → 选中那次 `Publish` 运行 → **Re-run failed jobs**；
- 注意重跑用的是**标签处的 workflow 文件**，不是 `main` 上最新的那份。

如果失败发生在 guard 或 build，说明是代码或元数据问题，那就得改代码、发新版本，别重跑。

## 5. 失败怎么回滚

PyPI **不能删除已发布的版本**（只能 yank）。因此：

- 元数据写错、装不上 → 修好后**发下一个补丁版本**，不要试图覆盖；
- 确实有严重问题 → `yank` 该版本（`pip install` 默认不会再选它），
  同时把修复发成新的补丁版本；
- 标签打错了（版本号拼错）→ 删标签重打：`git tag -d v0.8.0 && git push --delete origin v0.8.0`，
  但只在**尚未发布成功**时这么做。
