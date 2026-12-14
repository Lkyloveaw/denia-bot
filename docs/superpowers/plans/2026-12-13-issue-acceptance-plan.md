# GitHub Issue 验收差距与补齐计划

核对日期为 2026-12-13，基线为 [main @ ff8ff12](https://github.com/Lkyloveaw/denia-bot/commit/ff8ff121de7119fbe84fe4865b2845a9f43e367c)。本计划只记录核对结果和后续工作，不改变 Issue 状态。

**建议暂缓关闭 [#100](https://github.com/Lkyloveaw/denia-bot/issues/100)。** 全仓 67 条 Issue 中，4 条开放、62 条按完成关闭、1 条按不计划实施关闭。4 条开放项是同一个父项和它的 3 个子项。13 个核心子项已有 10 个关闭。即使剩下 3 项交付，仍需完成概览数据接入和旧面板迁移，才能按设计验收。

| 开放项 | 已有能力 | 还差什么 | 完成依据 |
| --- | --- | --- | --- |
| [#117 图片预算](https://github.com/Lkyloveaw/denia-bot/issues/117) | 图片规范化、每日 100 张、会话限额、超限提示 | 请求过大时裁掉尾图，未分批处理和单独重试 | 多批保序、失败只重试该批一次、额度不重复扣 |
| [#119 订阅和摘要](https://github.com/Lkyloveaw/denia-bot/issues/119) | 五类订阅只读快照、首次基线、摘要与原文降级 | 游戏官方号聚合、活动来源链接、统一时间线 | 新内容能追溯来源，首次不补推，时间线能筛选 |
| [#121 解析认证](https://github.com/Lkyloveaw/denia-bot/issues/121) | 扫码、Cookie 拖拽与识别、通用代理和平台开关 | OAuth 未配置且没有可用流程，平台独立代理被拒绝 | 授权可用，代理选择与实际请求一致，敏感值不回显 |
| [#100 面板与助手](https://github.com/Lkyloveaw/denia-bot/issues/100#issuecomment-7618368746) | v2 外壳、双区概览、助手和内容工具已合入 | 以上三项、概览固定空值、旧页面依赖、全页验收 | 下文完成清单全部有证据，未采纳项有明确范围结论 |

用 `gh issue list --state all --limit 500` 配合 `--json number,title,state,stateReason,body,labels,comments,updatedAt,url` 读取正文、评论、状态及关闭原因，排除 PR。对 #100 和 13 个子项逐项比对代码、测试与[设计第 10、11 节](../specs/2026-12-10-graduation-update-design.md#10-验收矩阵)。其余 53 项按主题核查交付记录并抽查主线实现。下文的优先级是建议顺序，本次没有重开工单。

## 一、先补三个开放子项

三项可以独立开发。建议先确认 OAuth 接入条件，同时验证图片请求能否在调用层分批。时间线与概览共用订阅数据，先确定数据口径，再接页面。

### 1. #117 让每张获准发送的图片都有处理结果

[图片处理](../../../nonebot/plugins/image_guard.py#L326)在模型请求前调用 `_cap_payload`，现有[回归用例](../../../nonebot/tests/test_image_budget_wiring.py#L206)明确断言丢弃尾图。仅提高 6 MiB 上限仍可能收到上游 413。

- [ ] 在实际发起模型请求的层级验证流式和非流式调用，区分本地估算超限与上游返回 413。保留现有 hook 的规范化、可用空间检查与历史图清理。
- [ ] 按当前消息、引用图的原顺序编号，按序列化请求大小拆批。只对规范化成功且获准的图片扣一次额度。重试不重扣，不重新发送已处理的批次或历史图。
- [ ] 只重试失败批次一次。遇到 413 时缩小该批，单图仍过大或再次失败时标明受影响的图片序号。合并结果后只回复一次，成功结果可保留。
- [ ] 用 5 张图分成 2、2、1 三批。模拟第二批先失败再成功、连续失败、单图超限和预算不足。断言顺序、调用次数、失败提示、账本、缓存清理及无重复回复。保留原有预算和坏图测试。

### 2. #119 先补内容来源，再交付时间线

[订阅聚合](../../../nonebot/subscription_service.py#L373)按订阅读取游戏配置，`source_url` 固定为空。[活动源](../../../nonebot/game_event_sources.py#L260)已有部分链接，需区分活动原文、第三方日历和官方账号。[时间线页面](../../../nonebot/web/src/pages/TimelinePage.vue#L6)仍显示占位文案。

- [ ] 给游戏和经核实的官方账号建立映射。按来源和原始内容 ID 去重，保留发布时间、标题、原文 URL 与会话范围。多游戏订阅按内容展示来源，缺链接时标明不可用，不用站点首页冒充原文。
- [ ] 在现有只读快照之外提供内容列表，按时间倒序分页。页面按来源、账号、会话及时间过滤，提供原文跳转、空态、单源失败提示和重试。不修改各插件的调度、订阅配置和投递记录。
- [ ] 让[摘要](../../../nonebot/summary_service.py)和简报沿用同一来源信息。用固定数据验证首次仅建基线、重复刷新无新增、同一账号发第二条内容只新增一次、跨会话不串数据。成功时展示 3–5 个要点、一段总结、来源和生成时间，模型失败时仍显示原文。
- [ ] 为 `test_subscription_service.py`、`test_summary_service.py` 和 `web/e2e/content-services.spec.ts` 增加用例。用真实可用来源和模型做一次受控联调，留存脱敏结果。

### 3. #121 分开交付平台代理和 OAuth

[接口](../../../nonebot/parser_auth_panel.py#L257)虽列出平台代理优先级，仍声明不支持并拒绝写入。[实际解析器](../../../nonebot/media_parser/core/parsers/base.py#L85)只读取通用代理。[OAuth 接口](../../../nonebot/parser_auth_panel.py#L411)只报告不可用。

- [ ] 平台代理沿用现有开关。关闭时直连，开启时依次选择平台地址、通用地址、直连。面板和运行时共用选择逻辑。验证覆盖、清空、旧配置兼容、错误地址、版本冲突和各平台实际出站选择。
- [ ] 先确认可用的官方 OAuth 提供方、权限和回调配置，再接授权、回调、取消、过期及撤销。未配置时继续明确禁用，保留扫码和文件导入。若没有可用提供方，记录依赖并保持该验收项待办，交维护者决定是否调整范围。
- [ ] 更新[现有负向测试](../../../nonebot/tests/test_parser_auth_api.py#L223)，同时覆盖已配置与未配置两条路径。验证未登录、跨站请求、授权失败保留旧凭据，以及日志、响应和页面均不含明文。使用测试账号完成一次授权回调后再标记可用。
- [ ] 同批处理 [#74](https://github.com/Lkyloveaw/denia-bot/issues/74) 的导入回执。[B 站专用保存逻辑](../../../nonebot/parser_credentials.py#L357)缺少[通用接口](../../../nonebot/parser_credentials.py#L485)的条数和最早到期时间。[页面提示](../../../nonebot/web/src/pages/ParsersPage.vue#L871)笼统要求重启。按平台和导入方式展示实际生效条件，区分文件热加载和需重启的设置，验证过期、部分写入失败及导入后读取。

## 二、完成 #100 的面板验收

### 4. 让概览和沟通日志展示已有数据

- [ ] [概览聚合](../../../nonebot/overview_service.py#L145)仍把 `tasks_pending`、`tasks_running`、`subscriptions_due`、`alerts` 固定为 `None`。[概览页](../../../nonebot/web/src/pages/overview/OverviewPage.vue#L175)已展示其中三项。接入队列、订阅和状态事件，约定待处理与运行中分开计数、到期窗口和时区、最近 24 小时告警的去重口径。分别测试有数据、确实为零、数据源不可用，单源失败只影响对应指标。
- [ ] #100 要求显示延迟和速率。[旧页](../../../nonebot/dashboard.html#L1606)已使用 #57 的 `llm.p95_ms` 和 `rate.total_per_min`，v2 服务器区尚未展示。沿用相同来源，保留样本不足提示。验证无样本、正常采样和计数器重置。
- [ ] [沟通日志 API](../../../nonebot/dashboard.py#L1557)支持 `account/since/until`，[页面请求](../../../nonebot/web/src/pages/ops/LogsPage.vue#L620)只提交人格、范围、关键词及分页参数。补账号和起止时间，验证组合筛选、翻页及清空。账号列或插件归属缺失时显示不可用原因，禁止推断归属或复制聊天正文。

### 5. 按功能迁移旧面板，最后切换

[路由契约](../../../nonebot/web/contract.json)有 7 组、25 条路由、13 个一级入口，其中 12 个是设计入口，群话题是契约明确保留的例外。一级入口中有 2 个仍指向旧版。[旧书签映射](../../../nonebot/web/src/router/legacy-hash.ts#L15)还把 14 个 hash 送到 `/legacy`，其中包含上述两个，不能相加。已有 v2 同名页面也要核对操作是否齐全。

| 批次 | 旧 hash | 切换前必须验证 |
| --- | --- | --- |
| 一级入口 | `group`、`account` | 群话题查询与管理、空群号中文提示、密码设置、外观和背景保存。保留群话题可达性，导航变更须按布局契约确认 |
| 运维与插件 | `monitor`、`plugins`、`renderer`、`embedding` | 更新和重启已接入 v2，清理旧版回退链接前验证失败状态。迁移插件启停、首次引导、渲染与嵌入配置 |
| 订阅管理 | `weather`、`bilibili`、`game-events`、`epic`、`disaster` | 只读快照之外，各平台原有配置、目标管理和测试操作均有对应入口。保持管理员权限和写入校验 |
| 已有 v2 页面 | `memes`、`memory`、`parser` | 对照原页核对编辑、导入、删除、登录与高级参数。旧书签进到对应功能，不能只回概览 |

- [ ] 先更新[迁移清单](../../agents/dashboard-parity.md)。其中助手仍标为占位，订阅与解析仍标为旧版，已落后于主线。每批记录旧入口、新路径、功能差异、回退路径和三种宽度的结果。
- [ ] 逐批替换旧链接，包括[插件管理](../../../nonebot/web/src/pages/tools/PluginsPage.vue#L332)和[更新操作](../../../nonebot/web/src/pages/ops/LogsPage.vue#L1226)。迁移完成前保持旧页可用。最后移除旧 HTML 和 [FastAPI 旧路由](../../../nonebot/dashboard.py#L689)，保留旧 hash 到 v2 的映射。
- [ ] 同批更新[布局契约](../../agents/dashboard-layout.md)、[布局测试](../../../nonebot/tests/test_dashboard_layout.py#L88)和[侧栏测试](../../../nonebot/tests/test_bilibili_panel.py#L147)。现有断言要求两个旧入口存在，侧栏测试还读取旧 HTML。切换时用等价的 v2 可达性、顺序和分组断言取代历史依赖，保留并通过零旧路由检查。

## 三、已关闭子项复核

下表覆盖其余 10 个核心子项。状态以 GitHub 为准，后续动作区分明确差异、范围待确认和部署验证。

| 子项 | 主线证据与处理建议 |
| --- | --- |
| [#110 前端基础](https://github.com/Lkyloveaw/denia-bot/issues/110) | 自绘组件、主题契约和构建产物已入库。[已确认决策](https://github.com/Lkyloveaw/denia-bot/issues/100#issuecomment-7578538232)保留 12 套兼容皮肤和亮暗模式。原稿的 12→3 不列入本轮缺口 |
| [#111 页面外壳](https://github.com/Lkyloveaw/denia-bot/issues/111) | 命令面板、双区概览和 Bot 设置已实现。按步骤 4、5 补数据和旧页迁移，另补全页前进、后退验证 |
| [#112 更新与回滚](https://github.com/Lkyloveaw/denia-bot/issues/112) | 状态机和回滚测试已存在，v2 已有应用更新按钮。发布前在隔离部署演练安装失败、迁移失败、启动超时和版本不符，核对旧版本、数据恢复及刷新后失败阶段 |
| [#113 日志](https://github.com/Lkyloveaw/denia-bot/issues/113) | 实时日志、轮询回退和只读查询已有实现。步骤 4 补齐前端筛选 |
| [#114 插件参数](https://github.com/Lkyloveaw/denia-bot/issues/114) | 已有五个试点插件的参数校验与备份。步骤 5 迁移启停和引导，不要求所有插件改成统一表单 |
| [#115 助手](https://github.com/Lkyloveaw/denia-bot/issues/115) | 队列、轨迹、暖场和权限已有实现。[工具注册表](../../../nonebot/assistant/tools.py#L99)只列出两种状态工具。对照“群友只读状态/天气/订阅查询”，先验证现有独立命令能否满足约定。若要求助手内调用，补只读入口及会话隔离测试 |
| [#116 记忆](https://github.com/Lkyloveaw/denia-bot/issues/116) | 迁移、事实与印象、分组隔离已有测试。回归群 5 条、私聊 30 条、编辑删除和跨群隔离 |
| [#118 表情包](https://github.com/Lkyloveaw/denia-bot/issues/118) | 已有套名、权重和批量标注。旧入口退出前回归 20 MB 边界、旧分类保留和人工修正 |
| [#120 文件与文档](https://github.com/Lkyloveaw/denia-bot/issues/120) | 已有面板读写及[管理员发送命令](../../../nonebot/plugins/files.py)。在装齐 Office 依赖的环境复验六种格式、按编号发送和过期清理，避免将惰性清理误写为定时清理 |
| [#122 搜索与溯源](https://github.com/Lkyloveaw/denia-bot/issues/122) | 本地 Markdown 词法检索符合本轮范围。[来源详情](../../../nonebot/search_service.py#L562)说明抓取时间取自文件修改时间。建议分开展示，缺真实抓取时间时标未知。向量检索不列为阻塞 |

**可选扩展按 #100 内部任务号核查。** [PR #123](https://github.com/Lkyloveaw/denia-bot/pull/123) 已合入 14 简报、20 提醒、22 告警解释、25 课表。回归静默和重复投递、时区与取消、日志跳转、周视图与冲突提示。[后续合并记录](https://github.com/Lkyloveaw/denia-bot/issues/100#issuecomment-7617020585)确认有界 ICS 重复与文本 PDF 已交付，扫描 PDF、单次重复实例覆盖和 PDF 重导清除旧行仍有限制。29、30 本轮仅验[禁用入口](../../../nonebot/web/src/pages/tools/GeneratePage.vue#L44)。其余 15–19、21、23–24、26–28、31 依设计另行决策，不计为本轮欠项。

## 四、其他 53 条历史 Issue 的处理

| 主题与编号 | 核查结果 | 后续动作 |
| --- | --- | --- |
| 终末地 17 条 · #1–3、#5–6、#8、#10、#12、#14、#16–20、#34–35、#38 | [#1 结论](https://github.com/Lkyloveaw/denia-bot/issues/1)要求交付[移植方案](../../research/endfield-port.md)，明确将实现另行跟踪 | [交接记录](../../research/endfield-takeover.md#尚未完成)中的真人授权与绑定、扫码绑定和专用模板留作独立跟进，不把研究票关闭当作实装验收 |
| Epic 8 条 · #4、#7、#9、#11、#13、#15、#36–37 | [#15](https://github.com/Lkyloveaw/denia-bot/issues/15)和[实跑记录](../../research/epic-free-acceptance.md)覆盖模拟投递与失败回退，仍缺真实群内目检记录 | 先查已有脱敏证据。需要复验时在获准的测试群确认卡片或文字后仅跟一条链接汇总，并验证权限不足时静默 |
| 灾害预警 14 条 · #21–33、#39 | [#39 最后评论](https://github.com/Lkyloveaw/denia-bot/issues/39#issuecomment-6541480425)停在切换后观察中。#32 将执行交给 #39，公开记录未见 24 小时和 72 小时结论及签字 | 按[验收记录要求](../../research/disaster-acceptance.md#9-签字)补查并关联已有记录。无法追溯则标明证据缺失，由维护者决定是否重新观察，不推定功能失败 |
| 媒体发送性能 1 条 · #40 | [#40](https://github.com/Lkyloveaw/denia-bot/issues/40)按 `NOT_PLANNED` 关闭，涉及向聊天端发送大图和视频 | 与 #117 的模型请求超限分开处理，不把分片重试扩展到聊天发送 |
| 启动与 RAG 7 条 · #55、#59、#75、#80–82、#86 | 已有 [SnowLuma 路径](../../../nonebot/tests/test_snowluma_path.py)、[依赖预检](../../../nonebot/tests/test_startup_preflight.py)、[云端索引与面板启停](../../../nonebot/tests/test_rag_launchers.py)等回归用例 | 未发现需重复立项的直接证据。下次发布在干净环境复验一键启停、解析依赖及索引激活 |
| 面板、凭据与天气 6 条 · #56–58、#74、#83、#96 | 已有运行日志、扫码、群号校验及[天气单位回归](../../../nonebot/tests/test_card_layouts.py#L108)。#57、#74 的差异见上文 | #58 的 [Cookie / JSON 粘贴框](../../../nonebot/dashboard.html#L1093)仍在旧面板，v2 导入流程从文件读取。删除旧页前恢复粘贴校验，并验证失败不覆盖原凭据 |

## 五、验收与关闭顺序

**本次核查记录。** 在上述基线运行 32 个 Python 测试文件，488 项通过、4 项跳过、1 条警告，另有 32 个子测试通过。覆盖布局、概览、图片预算、订阅摘要、解析认证、助手、日志、记忆、搜索和部分历史回归。跳过项为未启用的旧版退出检查、POSIX 权限和两个 Windows 符号链接用例。现有测试明确要求超限时裁剪尾图、未配置时禁用 OAuth，因此测试通过不能单独证明需求达成。未重跑全量套件、浏览器矩阵或真实部署联调。

- [ ] 每项实现单独提交 PR，记录基线、对应验收条款、自动化结果、必要的脱敏联调证据和未覆盖项。#117、#119、#121 分别满足第一节条件后再交维护者关闭。
- [ ] 面板每批在 `nonebot/web` 运行 `npm ci`、`npm run typecheck`、`npm run test:unit`、`npm run build`、`npm run contract`、`npm run test:e2e`。在仓库根核对 `git diff --exit-code -- nonebot/web/dist nonebot/web/contract.json`，确认没有遗漏新增产物。
- [ ] 按契约路由逐页验证 1440、1024、390 像素宽度下的深链接、前进后退、唯一可见 H1、无横向溢出、无控制台错误。键盘可完成主要流程，无原生弹窗。抽查常用设置是否默认折叠高级选项、至多 3 个字段和 2 次点击，正文至少 12 px，提示至少 13 px。
- [ ] 在 `nonebot` 运行 `python -m pytest -q`。旧版迁移完成后另设 `DASHBOARD_V2_CUTOVER=1`，运行 `python -m pytest -q tests/test_dashboard_layout.py tests/test_bilibili_panel.py`。确认契约中旧路由为零、14 个旧书签均有去处、无旧版操作依赖，且登录、权限、CSRF、来源校验与脱敏未退化。
- [ ] 更新 #100 的验收对照表，列明三项子任务、概览与日志、旧版退出、可选项范围和验证结果。由维护者确认遗留限制与关闭决定。历史验收补证单独跟踪。
