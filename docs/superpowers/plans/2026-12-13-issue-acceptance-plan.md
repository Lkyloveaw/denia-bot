# GitHub Issue 验收差距与补齐计划

2026-12-14 更新，代码基线为 [main @ 6e10187](https://github.com/Lkyloveaw/denia-bot/commit/6e101872ec9ce5009374392f71f7ce449e0c3ad1)，包含 [PR #131](https://github.com/Lkyloveaw/denia-bot/pull/131)。[上一版计划](https://github.com/Lkyloveaw/denia-bot/blob/cd02103ba97caae52d23df70347854ada2cbab1f/docs/superpowers/plans/2026-12-13-issue-acceptance-plan.md)记录了合并前的差距。

**当前有 2 条开放 Issue，另有 1 项已关闭工单的界面回归。** GitHub 共 68 条 Issue，65 条按完成关闭，1 条按不计划实施关闭。[#100](https://github.com/Lkyloveaw/denia-bot/issues/100) 已关闭，13 个核心子项中有 12 个按完成关闭，仅 #121 仍开放。#130 是后续主题建议。

| 建议顺序 | 项目 | GitHub 状态 | 下一步 |
| --- | --- | --- | --- |
| 1 | [#121 解析器认证](https://github.com/Lkyloveaw/denia-bot/issues/121) | 开放 | 确认官方 OAuth 提供方，打通授权与回调 |
| 2 | [#58 B 站凭据导入](https://github.com/Lkyloveaw/denia-bot/issues/58) | 已关闭，v2 回归待修复 | 恢复 Cookie 字符串和 JSON 的专用粘贴入口，可在等待 OAuth 接入期间完成 |
| 3 | [#130 WinUI 风格主题](https://github.com/Lkyloveaw/denia-bot/issues/130) | 开放，UI 建议 | 先做概览与下拉浮层的亮暗样例，再验证全局主题切换 |

## 一、剩余工作与验收条件

### #121 完成 OAuth 登录

- [x] [`4bf8319`](https://github.com/Lkyloveaw/denia-bot/commit/4bf8319bad8d71a1d663e5495ac28ef61d582de6) 已补齐平台独立代理。[面板与解析器共用的选择逻辑](../../../nonebot/media_parser/core/proxy.py#L126)在关闭开关时直连，开启后依次选择平台代理、通用代理、直连。扫码、文件拖拽和平台识别已可用。
- [ ] 确认首个支持的官方平台、应用权限、回调地址和测试账号。当前[状态接口](../../../nonebot/parser_auth_panel.py#L418)固定返回 `supported: false`，[登录按钮](../../../nonebot/web/src/pages/ParsersPage.vue#L1281)始终禁用。若暂时没有可用提供方，保留禁用原因并保持工单开放。
- [ ] 实现开始授权、回调校验、取消、过期和撤销。只有成功验证后才替换凭据。失败时保留旧凭据，禁止在响应、日志或页面显示密钥与令牌。
- [ ] 扩展[认证接口测试](../../../nonebot/tests/test_parser_auth_api.py#L430)和[解析页浏览器测试](../../../nonebot/web/e2e/content-services.spec.ts)，覆盖已配置和未配置、未登录、跨站请求、错误回调和撤销。回归扫码、代理与文件导入。

**验收**　用测试账号完成一次授权回调并成功解析，再验证撤销后的状态。附上实现提交、自动化结果及脱敏联调记录后关闭 #121。

### #58 恢复 v2 的 B 站粘贴导入

旧页面已移除。[后端校验](../../../nonebot/parser_credentials.py#L276)仍支持 Cookie 字符串和 JSON，[v2 导入区](../../../nonebot/web/src/pages/ParsersPage.vue#L940)只提供文件选择与拖拽。平台设置中的普通密钥字段没有对应的专用导入流程。此项沿用原工单编号跟踪，未重开 #58。

- [ ] 在 B 站登录区增加粘贴入口，复用[现有导入接口](../../../nonebot/dashboard.py#L1419)。支持 Cookie 字符串、JSON 对象及浏览器导出的数组，保留扫码和 `cookies.txt` 入口。
- [ ] 复验无效 JSON、缺必填字段和超限输入，给出可读错误且不覆盖旧值。成功后清空输入、刷新已配置状态，验证登录态热加载，避免凭据回显。
- [ ] 在[凭据接口用例](../../../nonebot/tests/test_parser_credentials_api.py)和浏览器用例中分别覆盖成功、失败及三种输入方式切换。

**验收**　在 v2 页面可直接粘贴两类内容，失败后旧登录态仍有效，成功后无需重启即可使用。文件导入仍显示条数和可用的最早到期时间。

### #130 增加可选 WinUI 风格主题

[主题注册表](../../../nonebot/web/src/design/skins/index.ts)目前有 12 套皮肤。保留现有默认值、已保存的选择和页面布局，先在现有 Web 面板验证样式。

- [ ] 制作概览页和下拉浮层的亮、暗两版样例。卡片、按钮和输入框使用小圆角，背景、卡片与浮层通过细边框分层，选中或聚焦时显示轻微辉光。
- [ ] 将低饱和彩色渐变限制在最底层背景，检查浅色卡片、深色日志区及禁用文本的可读性。确认样例后接入[主题选择器](../../../nonebot/web/src/components/shell/ThemePicker.vue)。
- [ ] 同步更新[主题契约](../../agents/dashboard-layout.md#v2-主题契约)、[布局测试](../../../nonebot/tests/test_dashboard_layout.py#L160)、[主题单测](../../../nonebot/web/tests/unit/theme.spec.ts#L28)及[浏览器用例](../../../nonebot/web/e2e/themes.spec.ts)，保留对原有 12 套主题的覆盖。

**验收**　在 1440、1024、390 像素宽度下检查亮暗模式、下拉选中态与键盘焦点。刷新后主题保持，切回原主题无残留样式，概览和日志无横向溢出。附亮暗样例与测试结果供维护者验收。

## 二、已交付功能与保留的限制

### 本次按完成关闭的两项

| Issue | 提交及验收证据 | 仍需注意 |
| --- | --- | --- |
| [#117 图片分批与重试](https://github.com/Lkyloveaw/denia-bot/issues/117#issuecomment-7686176545) | [`e272a99`](https://github.com/Lkyloveaw/denia-bot/commit/e272a99a2714f01480606dfaee14c31f7805014f) 将分批移至模型请求层。流式与非流式测试覆盖 5 张图按 2、2、1 分批、失败批限次重试、保序合并和不重复扣额 | 上游 413 时只重试前半批，后半批按序号提示未发送。单张仍超限则直接提示失败。[回归用例](../../../nonebot/tests/test_image_payload_guard.py#L144)使用模拟上游 |
| [#119 订阅与时间线](https://github.com/Lkyloveaw/denia-bot/issues/119#issuecomment-7686178176) | [`72c38e8`](https://github.com/Lkyloveaw/denia-bot/commit/72c38e88c25e10f4843f86f1a564e2d9222be87b)、[`1b71bf9`](https://github.com/Lkyloveaw/denia-bot/commit/1b71bf9b27cd5fca394727d203d39115a70c6221) 已接入游戏官方账号映射、内容去重、首次基线、摘要降级和[时间线](../../../nonebot/web/src/pages/TimelinePage.vue)。筛选、分页和单源失败重试已有测试 | 活动缺原始 URL 时，[聚合逻辑](../../../nonebot/content_service.py#L420)可能回退到唯一映射的账号主页。此时只能追溯到账号 |

以下为后续改进和联调，单独记录，避免把模拟测试写成生产验收。

- [ ] #117 在受控环境验证真实上游 413、缩批后的序号提示和额度。若后续要求尾图也尝试发送，需调整[非流式](../../../nonebot/image_payload_guard.py#L390)与[流式](../../../nonebot/image_payload_guard.py#L560)的拆批策略并同步测试。
- [ ] #119 将活动原文与账号主页分开标注。缺少原文时保留账号跳转并明确提示原文不可用。用真实订阅源和模型核对时间线、摘要与简报中的来源和首次基线，留存脱敏结果。

### 已关闭的父项与关联修复

- [x] [#100 面板迁移](https://github.com/Lkyloveaw/denia-bot/issues/100#issuecomment-7686184069) 已合入 [`e8141df`](https://github.com/Lkyloveaw/denia-bot/commit/e8141dfb6993327f7556040b042ecc3faf63277f)。[路由契约](../../../nonebot/web/contract.json)共 29 条 v2 路由，旧版路由为零。[14 个旧书签](../../../nonebot/web/src/router/legacy-hash.ts#L13)已改为 v2 映射，旧 HTML 和 `/legacy` 路由已删除。[迁移清单](../../agents/dashboard-parity.md)已同步。
- [x] [`e43cc0c`](https://github.com/Lkyloveaw/denia-bot/commit/e43cc0c75fe6c721911ae1a30218d0f78214568c) 接入待处理与运行中任务、到期订阅、24 小时告警、[#57 延迟与消息速率](https://github.com/Lkyloveaw/denia-bot/issues/57#issuecomment-7686181134)，并为沟通日志补齐账号和时间范围过滤。
- [x] [#74 文件导入回执](https://github.com/Lkyloveaw/denia-bot/issues/74#issuecomment-7686179629) 已补齐 B 站 Cookie 条数、最早到期时间和热加载提示。[#83 群号校验](https://github.com/Lkyloveaw/denia-bot/issues/83#issuecomment-7686182679) 已迁入 v2，空群号不会触发写请求。

## 三、已关闭子项复核

下表覆盖其余 10 个核心子项。状态以 GitHub 为准，后续动作区分明确差异、范围待确认和部署验证。

| 子项 | 主线证据与处理建议 |
| --- | --- |
| [#110 前端基础](https://github.com/Lkyloveaw/denia-bot/issues/110) | 自绘组件、主题契约和构建产物已入库。[已确认决策](https://github.com/Lkyloveaw/denia-bot/issues/100#issuecomment-7578538232)保留 12 套兼容皮肤和亮暗模式。原稿的 12→3 不列入本轮缺口 |
| [#111 页面外壳](https://github.com/Lkyloveaw/denia-bot/issues/111) | 命令面板、双区概览和 Bot 设置已实现。概览接入和旧页迁移完成。群话题与解析页之间的前进、后退已复验，其他页面纳入全页回归 |
| [#112 更新与回滚](https://github.com/Lkyloveaw/denia-bot/issues/112) | 状态机和回滚测试已存在，v2 已有应用更新按钮。发布前在隔离部署演练安装失败、迁移失败、启动超时和版本不符，核对旧版本、数据恢复及刷新后失败阶段 |
| [#113 日志](https://github.com/Lkyloveaw/denia-bot/issues/113) | 实时日志、轮询回退和只读查询已有实现。账号、起止时间和组合筛选已接入 v2 |
| [#114 插件参数](https://github.com/Lkyloveaw/denia-bot/issues/114) | 已有五个试点插件的参数校验与备份。启停已迁移至 v2，首次引导保留在发布回归清单中 |
| [#115 助手](https://github.com/Lkyloveaw/denia-bot/issues/115) | 队列、轨迹、暖场和权限已有实现。[工具注册表](../../../nonebot/assistant/tools.py#L99)只列出两种状态工具。对照“群友只读状态/天气/订阅查询”，先验证现有独立命令能否满足约定。若要求助手内调用，补只读入口及会话隔离测试 |
| [#116 记忆](https://github.com/Lkyloveaw/denia-bot/issues/116) | 迁移、事实与印象、分组隔离已有测试。回归群 5 条、私聊 30 条、编辑删除和跨群隔离 |
| [#118 表情包](https://github.com/Lkyloveaw/denia-bot/issues/118) | 已有套名、权重和批量标注。后续回归 20 MB 边界、旧分类保留和人工修正 |
| [#120 文件与文档](https://github.com/Lkyloveaw/denia-bot/issues/120) | 已有面板读写及[管理员发送命令](../../../nonebot/plugins/files.py)。在装齐 Office 依赖的环境复验六种格式、按编号发送和过期清理，避免将惰性清理误写为定时清理 |
| [#122 搜索与溯源](https://github.com/Lkyloveaw/denia-bot/issues/122) | 本地 Markdown 词法检索符合本轮范围。[来源详情](../../../nonebot/search_service.py#L562)说明抓取时间取自文件修改时间。建议分开展示，缺真实抓取时间时标未知。向量检索不列为阻塞 |

**可选扩展按 #100 内部任务号核查。** [PR #123](https://github.com/Lkyloveaw/denia-bot/pull/123) 已合入 14 简报、20 提醒、22 告警解释、25 课表。回归静默和重复投递、时区与取消、日志跳转、周视图与冲突提示。[后续合并记录](https://github.com/Lkyloveaw/denia-bot/issues/100#issuecomment-7617020585)确认有界 ICS 重复与文本 PDF 已交付，扫描 PDF、单次重复实例覆盖和 PDF 重导清除旧行仍有限制。29、30 本轮仅验[禁用入口](../../../nonebot/web/src/pages/tools/GeneratePage.vue#L44)。其余 15–19、21、23–24、26–28、31 依设计另行决策，不计为本轮欠项。

## 四、其他 53 条历史 Issue 的处理

| 主题与编号 | 核查结果 | 后续动作 |
| --- | --- | --- |
| 终末地 17 条 · #1–3、#5–6、#8、#10、#12、#14、#16–20、#34–35、#38 | [#1 结论](https://github.com/Lkyloveaw/denia-bot/issues/1)要求交付[移植方案](../../research/endfield-port.md)，明确将实现另行跟踪 | [交接记录](../../research/endfield-takeover.md#尚未完成)中的真人授权与绑定、扫码绑定和专用模板留作独立跟进，不把研究票关闭当作实装验收 |
| Epic 8 条 · #4、#7、#9、#11、#13、#15、#36–37 | [#15](https://github.com/Lkyloveaw/denia-bot/issues/15)和[实跑记录](../../research/epic-free-acceptance.md)覆盖模拟投递与失败回退，仍缺真实群内目检记录 | 先查已有脱敏证据。需要复验时在获准的测试群确认卡片或文字后仅跟一条链接汇总，并验证权限不足时静默 |
| 灾害预警 14 条 · #21–33、#39 | [#39 最后评论](https://github.com/Lkyloveaw/denia-bot/issues/39#issuecomment-6541480425)停在切换后观察中。#32 将执行交给 #39，现有记录未见 24 小时和 72 小时结论及签字 | 按[验收记录要求](../../research/disaster-acceptance.md#9-签字)补查并关联已有记录。无法追溯则标明证据缺失，由维护者决定是否重新观察，不推定功能失败 |
| 媒体发送性能 1 条 · #40 | [#40](https://github.com/Lkyloveaw/denia-bot/issues/40)按 `NOT_PLANNED` 关闭，涉及向聊天端发送大图和视频 | 与 #117 的模型请求超限分开处理，不把分片重试扩展到聊天发送 |
| 启动与 RAG 7 条 · #55、#59、#75、#80–82、#86 | 已有 [SnowLuma 路径](../../../nonebot/tests/test_snowluma_path.py)、[依赖预检](../../../nonebot/tests/test_startup_preflight.py)、[云端索引与面板启停](../../../nonebot/tests/test_rag_launchers.py)等回归用例 | 未发现需重复立项的直接证据。下次发布在干净环境复验一键启停、解析依赖及索引激活 |
| 面板、凭据与天气 6 条 · #56–58、#74、#83、#96 | 已有运行日志、扫码、群号校验及[天气单位回归](../../../nonebot/tests/test_card_layouts.py#L108)。#57、#74、#83 已补齐 | #58 的粘贴导入回归见第一节。保留文件导入和扫码回归测试 |

## 五、验证记录与后续提交

**2026-12-14 主线复核。** 已用 GitHub CLI 读回全仓 Issue 状态，确认 #117、#119 的关闭原因为 `COMPLETED`。针对同一版本代码的定向 Python 测试共 314 项通过、1 项因 POSIX 权限跳过。Playwright 共 142 项通过、2 项因仅适用移动端而跳过。另用模拟接口检查概览指标、空群号、Cookie 文件导入回执及群话题与解析页间的前进后退。以上结果不含生产联调和全页人工审图。

1. #121 与 #58 共用解析器页面，分别提交和验收，避免 OAuth 外部依赖阻塞粘贴导入。#130 可独立推进。
2. 后端改动在 `nonebot` 运行相应定向用例及 `python -m pytest -q`。保留登录、CSRF、来源校验、脱敏与[零旧路由断言](../../../nonebot/tests/test_dashboard_layout.py#L191)，该断言已默认执行。
3. 前端改动在 `nonebot/web` 运行 `npm ci`、`npm run typecheck`、`npm run test:unit`、`npm run build`、`npm run contract`、`npm run test:e2e`。核对三种宽度的深链接、前进后退、唯一可见 H1、键盘操作与控制台错误。提交构建产物后从仓库根检查 `git diff --exit-code -- nonebot/web/dist nonebot/web/contract.json` 和未跟踪文件。
4. 将已合入的提交、验证结果及未覆盖项附到对应工单。#121 与 #130 分别按第一节验收，历史工单的补证和改进独立跟进。
