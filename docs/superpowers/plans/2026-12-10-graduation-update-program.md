# 毕业项目重大更新实施方案（面板 v2 + 助手 v3）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 issue #100 的 13 个核心子 issue 拆成 5 个可独立验收的发布列车，先交付面板 v2 基础与外壳，再依次交付运维可信、助手 v3 核心、内容与服务；可选扩展按可行性门槛逐项放行。

**Architecture:** 保留 FastAPI 管理面板进程和 `nonebot/data` 文件存储；前端从 3448 行单文件 `nonebot/dashboard.html` 迁移到 Vue 3 + Vite + TypeScript 的 hash 路由 SPA，构建产物提交入库并由 FastAPI 直接托管。后端新增只读聚合层（概览、沟通日志）、受控任务层（助手队列/暖场/工具注册）和更新 supervisor；现有 NoneBot/MuiceBot 插件继续作为业务实现。

**Tech Stack:** Python 3.10+、FastAPI、NoneBot2、MuiceBot 1.1.5、APScheduler、SQLite；Vue 3 + Vite + TypeScript + Pinia + Vue Router（hash 模式）；Vitest + Playwright；pytest。

**Spec:** issue #100 <https://github.com/Lkyloveaw/denia-bot/issues/100>；issue 正文引用的 `docs/superpowers/specs/2026-12-10-graduation-update-design.md` 目前**不在仓库里**（见下方「Spec 状态」）。

## Spec 状态（实施前必须处理）

2026-12-10 核查结果：

- `git ls-tree -r origin/main --name-only docs/superpowers` 中没有该设计文档；
- `git log --all -- docs/superpowers/specs/2026-12-10-graduation-update-design.md` 为空；
- 远端只有 `main`、`origin/feat/panel-host-logs-memes-ui`、`pr/70`，均无该文件；
- fork `LancyCelestia/denia-bot` 的 `docs/superpowers/specs/` 也没有该文件；
- issue #100 没有评论补充设计内容。

因此本方案只能以 **issue #100 正文 + 当前代码基线** 为依据。实施前必须完成 Task 0：由维护者补交设计文档，或明确批准把本文第 2、3、5 节作为设计决议。**Task 0 未批准前不得写产品代码。**

## Global Constraints

- 面板所有一级页面逐页 Playwright：1440、1024、390 三种宽度；无横向溢出；深链接、前进/后退可用。
- 用户流程中不出现原生 `confirm/prompt/alert`；所有自绘控件键盘可操作，具备 ARIA 名称与焦点管理。
- 主题保留现有 12 套 skin（含布局型）+ 亮/暗；新组件与页面必须逐 skin 验证，不得让某套主题破坏外壳或造成横向溢出。
- 正文最小 12px，提示最小 13px；长帮助默认折叠。
- 一级导航 7 组、约 12 个入口；搜索/⌘K；最近/收藏；平台配置进二级。
- 概览双区同屏：上层 Bot 今日，下层服务器监控；异常抽屉展开，任一区失败不得拖垮另一区。
- 助手只做任务输入 → 队列 → 执行轨迹 → 结果/附件；不做代码执行。
- 任何外部服务失败降级为“信息 + 提醒 + 跳转”，不编造数据，不自动下单、抢票、锁座、转账、代购、转售。
- 不抓账号、不绕验证码、不做脆弱爬虫、不做医疗/法律/投资建议、不做破坏性文件操作。
- 不复制参考产品代码/资源；不删除或弱化布局契约测试；不降低安全门禁。
- 配置与数据写入必须原子、权限 0600、跨 `git pull` 保留；任何密钥不回显、不进日志。
- 生产环境只依赖 Python；Node 只用于开发和 CI。构建产物必须可复现并与源码一致。
- 版本握手：面板、机器人、更新包三方版本必须可核对；更新中断必须能回滚。

## Review Focus

1. **构建产物漂移**：有人改了 `nonebot/web/src` 却没重新构建 `dist`。期望：CI 的 `git diff --exit-code -- nonebot/web/dist` 直接失败，发布包不会带旧前端。
2. **旧主题/预设兼容**：用户 localStorage 里是现有 12 套 skin、服务器还有旧命名预设。期望：12 个 skin 名称继续有效，切换不白屏、不横向溢出，背景/上传图/圆角不丢。
3. **接口局部失败**：`/api/status/overview` 关闭、MuiceBot 数据库缺失、Token 账本损坏时，概览两区各自显示“暂不可用/—”，另一区仍可用，不伪造 0 或历史曲线。
4. **自绘控件键盘与读屏**：Listbox/Combobox/Dialog/Drawer/ContextMenu 用鼠标正常但 Tab、方向键、Esc、焦点回退失效。期望：组件测试 + Playwright 键盘路径覆盖，焦点不会跑到遮罩后面。
5. **更新/重启中途失败**：备份后依赖安装失败、迁移失败、进程起不来、版本不匹配。期望：supervisor 保留旧版本、恢复备份、面板显示明确失败与回滚结果，不把半更新状态当成功。

---

## 0. 当前基线（origin/main `8941d5c`，2026-12-10）

| 区域 | 现状 | 证据 |
| --- | --- | --- |
| 面板前端 | 单文件 HTML，3448 行；25 个导航链接、22 张 card、12 套 skin；39 个 `<select>`、2 个文件选择、3 个 `<dialog>`、22 处原生弹窗（19 `confirm` + 3 `prompt`） | `nonebot/dashboard.html:1`、`:817`、`:854`、`:940` |
| 面板后端 | `dashboard.py` 1451 行，72 条路由；各 panel 模块另有约 12 条路由；cookie 会话 + `X-CSRF-Token` + Origin 校验 | `nonebot/dashboard.py:214`、`:227`、`:356` |
| 布局测试 | 对 `dashboard.html` 做字符串/正则断言，未覆盖构建产物、组件行为或键盘 | `nonebot/tests/test_dashboard_layout.py:1` |
| 前端构建/CI | 无 package.json、无 Vite/TS、无前端单测；release 做 tag 校验 + `compileall` + 打包，不跑测试或前端构建 | `.github/workflows/release.yml:43` |
| 机器人 | MuiceBot 1.1.5；`before_pretreatment` / `before_completion` / `after_completion` / `finish_chat` 钩子；`muicebot_msg` 存 message/respond/profile/time；APScheduler；函数调用与 MCP | `requirements.lock:50`；`muicebot/plugin/hook/__init__.py`；`muicebot/migrations/8141d1806585_first_revision.py` |
| 运维 | 面板与机器人分进程；`bot_monitor` 只读检查 + 串行重启；`bot_updater` 只做 fast-forward；`START_TOKEN` 健康握手；日志白名单 | `nonebot/bot_monitor.py:66`、`nonebot/bot_updater.py:19`、`nonebot/bot.py:87`、`nonebot/log_viewer.py:1` |
| 缺失能力 | 规格文件、前端构建链、插件参数 schema、沟通日志、助手工作区、更新备份/回滚、统一内容时间线、文件/文档、搜索/溯源 | issue #100 正文 |

**结论：** 这不是“在旧面板上加页面”，而是“在保留 API 与数据的前提下替换前端外壳，并新增服务层”。任何一次性重写全部 22 页的方案都不可审、不可回滚，必须分列车。

## 1. 目标与非目标

### 目标

- 面板现代化：自绘控件、可折叠导航、搜索/⌘K、双区概览、保留 12 套主题、移动端可用。
- 概览同时显示 Bot 今日与服务器监控，二者都不丢。
- 助手工作区：任务输入 → 队列 → 执行轨迹 → 结果/附件。
- 沟通日志、统一内容时间线、记忆编辑、插件参数 schema。
- 文件读取/文档生成、媒体预算、表情包套权重/情绪、订阅 AI 总结、搜索/溯源。
- 外部生活服务按“官方 API/链接解析/低可行”分层，只做信息 + 提醒。
- 生图/TTS 先留入口，provider 未装配时明确禁用。

### 非目标

- 不做编程/代码执行 Agent。
- 不做自动购物、转账、抢票、代购、锁座、转售。
- 不抓账号、不绕验证码、不做脆弱爬虫。
- 不做医疗/法律/投资建议。
- 不做破坏性文件操作、监控/人肉搜索。

### 项目级完成标准

- 13 个核心子 issue 全部验收；可选扩展按第 4.3 节门槛逐项决定。
- 新面板所有页面无原生弹窗、无横向溢出、键盘可完成主要流程。
- 概览、日志、更新、助手任一后端依赖失败时，用户看到明确降级而不是假数据或空白。
- 更新/重启失败可回滚，版本不匹配会阻断而不是带病启动。
- `pytest`、`npm run typecheck`、`npm run test:unit`、`npm run build`、`npm run test:e2e`、契约测试全绿；发布包含最新 `dist`。

## 2. 架构决策

### D1 前端交付：Vue SPA + 提交构建产物

- **选择：** `nonebot/web/` 放 Vue 3 + Vite + TS 源码；`npm run build` 产出 `nonebot/web/dist/`；`dist` 提交入库；`dashboard.py` 托管。
- **理由：** 生产与升级路径是 `git pull` + Python 进程，安装脚本不装 Node；只在发布时构建会让 git 安装用户拿到空白页。
- **代价：** 仓库多一份生成物；用 CI 的 dist 新鲜度检查抵消。
- **不选：** 继续单文件（不可组件化、不可测试）；仅发布时构建（破坏 git 升级）。

### D2 路由：hash 模式 + 旧深链接兼容

- **选择：** Vue Router `createWebHashHistory()`；新路径用 `#/bot/persona` 一类；启动时把旧 `#persona`、`#bot-info` 等映射到新路径。
- **理由：** 不增加服务端 fallback；现有 `/#persona` 链接继续可用；静态托管简单。
- **代价：** 需要一张旧 hash → 新路由的兼容表，并由契约测试覆盖。

### D3 迁移：外壳先行，逐页替换

- **选择：** 先交付 shell + 概览 + Bot 基本设置；未迁移页面通过 `/legacy#<hash>` 保持可达；全部页面迁移完成后删除 legacy 入口。
- **理由：** 22 张 card、90 余条路由一次性重写无法在一轮内可靠评审；legacy 是回滚面。
- **代价：** 过渡期存在两套界面；发布门禁必须检查 `status: legacy` 为零。

### D4 概览：只读 BFF，而不是前端拼 6 个接口

- **选择：** 新增 `nonebot/overview_service.py`，聚合 bot 状态、gate 计数、MuiceBot 今日消息、Token、服务器状态、订阅到期、最近事件；输出带 `ok/error` 的分区结构；5 秒缓存。
- **理由：** 前端不需要理解 6 套存储格式；局部失败可独立降级；后续助手任务、提醒也可挂到同一结构。
- **代价：** 多一层聚合代码；必须严格只读、不能阻塞事件循环。

### D5 主题：保留现有 12 套 skin + 亮/暗

- **选择：** 沿用 `theme_panel.SKINS` 的 12 套 skin（`default/macos/neumorphism/ghibli/watercolor/photo/korean/shader/holy/scandi/liquid/academia`）；新面板继续用 `data-skin` 切换，亮/暗独立；背景上传、圆角、侧栏布局等外观能力保留。
- **理由：** 维护者明确要求“按照原来的主题实现”；现有主题是用户资产，收敛到 3 套会丢失外观选择。
- **代价：** 12 套都要在新 shell 上回归；新增页面必须逐 skin 验证。布局型 skin 允许保留自己的作用域规则，但不得修改全局 shell 骨架。
- **约束：** 布局规则必须限定在 `[data-skin="..."]` 作用域；新组件不得依赖某套 skin 的布局；每套 skin 必须定义核心 token。
- **已确认：** 2026-12-10 维护者选择保留 12 套；issue #100 的 P1-3 需同步改为“保留 12 套并现代化”。

### D6 助手：独立服务包，不塞进 MuiceBot

- **选择：** `nonebot/assistant/` 包：配置、SQLite 任务队列、执行器、安全工具注册、暖场调度、权限、事件日志；MuiceBot 钩子只做观测与工具归属。
- **理由：** 任务/轨迹/附件需要持久化与可观测；MuiceBot 的 `Msg` 表不适合存任务状态；独立包可单测。
- **边界：** 不做代码执行；工具声明参数 schema、权限、是否破坏性；群友只拿只读/低风险工具。

### D7 沟通日志：读现有消息库，不复制消息

- **选择：** `conversation_log.py` 只读打开 `nonebot/data/db.sqlite3` 的 `muicebot_msg`（及 `muicebot_user`），按人格/账号/群聊/私聊/时间筛选；助手工具调用另存 `assistant_events` 表用于“插件/动作”归属。
- **理由：** 避免双写与隐私扩散；消息原文已经在 MuiceBot 库里。
- **代价：** MuiceBot 升级可能改表；用只读适配层 + 版本探测，缺失时明确禁用该筛选。
- **归属限制：** `muicebot_msg` 不含 bot 账号或插件名；单账号部署可从配置补 bot id，插件归属只对助手工具调用（`assistant_events`）可靠。无法可靠归属时禁用账号/插件筛选并显示原因，不猜测。
- **待确认：** 默认保留期、是否默认开启群聊原文查看（见第 8 节）。

### D8 更新 supervisor：备份 → 依赖/迁移 → 启动 → 版本握手 → 失败回滚

- **选择：** 扩展现有 `bot_updater`/`bot_monitor`：更新前记录 commit、备份 `nonebot/data` 与关键配置、计算 `requirements.lock`/迁移脚本哈希；更新后启动并校验 `/dashboard-health` 的 `start_token` 与新版本；失败自动恢复旧 checkout 与备份。
- **理由：** 现有 fast-forward + 重启只覆盖“成功路径”；毕业项目要能解释失败。
- **代价：** 更新流程更长；需要磁盘空间与明确的回滚状态机。

### D9 外部服务：官方 API / 链接解析 / 低可行三层

- **选择：** 官方 API 或文件导入（快递、地图、航班、课表）优先；链接解析（车票、票务、抖音）只读公开页面并保留来源；低可行（网购、外卖）只做信息整理与提醒。
- **理由：** 与 issue 的边界一致，避免账号/风控/合规风险。
- **代价：** 部分功能能力有限；UI 必须明确“仅信息/提醒”，不假装能下单。

### D10 可选扩展：provider 未装配就禁用

- **选择：** 生图/TTS/OCR/语音等入口先做页面与 API 契约；provider 未配置时按钮禁用并显示原因，不返回假结果。
- **理由：** 满足“入口可见、能力可扩展”，又不把未验证的外部服务伪装成可用。

## 3. 发布列车

| 列车 | 范围 | 入口条件 | 退出条件 | 依赖 |
| --- | --- | --- | --- | --- |
| **T0 规格与契约** | 补交设计文档；锁定 IA、主题、API、布局契约、测试策略；创建 01–13 子 issue | issue #100 已评审 | 设计文档批准；契约表签字；子 issue 建好并挂到 #100 | — |
| **T1 面板 v2 基础** | 01 + 02：构建链、自绘组件、12 套主题兼容、7 组导航、概览双区、Bot 基本设置迁移、生成入口占位、legacy 桥 | T0 完成 | 组件 gallery 通过；概览双区可用；Bot 基本设置无原生弹窗；生成入口明确禁用；`dist` 新鲜度门禁通过 | T0 |
| **T2 运维可信** | 03 + 04 + 05：更新/重启 supervisor、日志/进程/沟通日志、插件参数 schema | T1 完成 | 更新失败可回滚；实时日志与沟通日志筛选；插件参数校验/备份/热更新提示 | T1 |
| **T3 助手 v3 核心** | 06 + 07 + 08 + 09：助手工作区、暖场/被动陪聊、上下文/记忆、媒体预算、表情包套 | T2 完成 | 任务队列/轨迹/结果可用；暖场不刷屏；群 5/私聊 30 可配；100 张预算生效 | T2 |
| **T4 内容与服务** | 10 + 11 + 12 + 13：订阅 AI 总结、文件/文档、解析认证/代理、搜索/溯源 | T3 完成 | 首次不推历史；文档生成沙箱清理；凭据拖拽/扫码；来源引用 | T3 |
| **T5 可选扩展** | 14–31，按第 4.3 节门槛分批 | T4 完成或并行有独立依赖 | 每项单独 go/no-go；未批准不排期 | T4 |

**发布节奏建议：**

- T1 是内部里程碑，不是公开版本；未迁移页面走 legacy。
- T2 可以作为 `V0.2.0`（面板 v2 + 运维可信）公开，前提是 T1 的所有 P0 页面已迁移且 legacy 入口只剩 T4 范围内的功能。
- T3 作为 `V0.3.0`（助手 v3）。
- T4 作为 `V0.4.0`（内容与服务），此时删除 legacy 入口。
- T5 不绑定版本号，按单项发布说明。

## 4. 子 issue 执行映射

### 4.1 核心子 issue（01–13）

| # | 交付物 | 关键文件 | 接口/数据 | 验证 | 依赖 |
| --- | --- | --- | --- | --- | --- |
| 01 | 前端基础：工具链、自绘组件、主题、组件 gallery | `nonebot/web/**`、`nonebot/dashboard.py`、`nonebot/tests/test_dashboard_layout.py` | `GET /`、`GET /legacy`、`GET /api/meta`、`GET /assets/*` | Vitest 组件测试；契约测试；`npm run build`；Playwright gallery | T0 |
| 02 | 外壳：7 组导航、路由、概览双区、页面骨架、legacy 桥 | `src/navigation.json`、`src/pages.json`、`src/router/**`、`src/layouts/**`、`src/pages/overview/**` | 路由 manifest；`GET /api/overview` | 契约测试；Playwright 1440/1024/390；深链接/前进后退 | 01 |
| 03 | 更新/重启 supervisor + 版本握手 | `nonebot/bot_updater.py`、`nonebot/bot_monitor.py`、新 `nonebot/update_supervisor.py`、`nonebot/tests/test_update_supervisor.py` | `GET/POST /api/update`、`GET /api/version`、`/dashboard-health` | 单元测试：成功、依赖失败、迁移失败、启动超时、版本不匹配、回滚 | 02 |
| 04 | 日志/进程状态/沟通日志 | `nonebot/log_viewer.py`、新 `nonebot/conversation_log.py`、`nonebot/dashboard.py`、`nonebot/tests/test_conversation_log.py` | `GET /api/logs/stream`（SSE + 轮询回退）、`GET /api/logs`、`GET /api/conversations`；进程状态复用 `bot_monitor.status()` | 只读打开 `muicebot_msg`；筛选；脱敏；无密钥；缺失库降级 | 02 |
| 05 | 插件管理 + 参数 schema | 新 `nonebot/plugin_schema.py`、`nonebot/plugin_control.py`、`nonebot/dashboard.py`、`nonebot/tests/test_plugin_schema.py` | `GET /api/plugins/schema`、`POST /api/plugins/batch`；schema 由每个白名单插件暴露 `SCHEMA`/`schema()` | schema 校验；备份；白名单；未知 id 拒绝；热更新/重启提示 | 02 |
| 06 | 助手 v3：暖场 + 被动陪聊 + 工作命令 + 权限 | 新 `nonebot/assistant/{config,store,tools,service,warmup,permissions}.py`、`nonebot/assistant_panel.py`、`plugins/assistant.py` | `GET/POST /api/assistant/tasks`、`GET /api/assistant/events`、`POST /api/assistant/warmup` | 任务状态机；权限矩阵；暖场静默时段/上限；群友只读工具；无破坏动作 | 03、04 |
| 07 | 上下文 + 记忆反思 + 印象 | `nonebot/memory_logic.py`（schema v2）、新 `nonebot/memory_settings.py`、`plugins/memory.py` | `GET/POST /api/memory`、`/api/memory/settings` | 群 5/私聊 30；事实/印象分离；用户可改；不跨群；迁移旧库 | 06 |
| 08 | 媒体摄取 + 图片预压缩/100 张预算 | `nonebot/image_logic.py`、`plugins/image_guard.py`、`nonebot/card_delivery.py`、新 `nonebot/media_budget.py` | 配置项 + `/api/media/budget` | 引用图作为图片；100 张；预压缩顺序；413 分批；超限提示 | 06 |
| 09 | 表情包套/权重/情绪标注 | `nonebot/meme_catalog.py`、`nonebot/meme_learning.py`、`nonebot/meme_logic.py`、`dashboard.py` | `GET/POST /api/memes/sets` | 套名可见；权重生效；20MB；批量回填；人工修正；迁移旧分类 | 06 |
| 10 | 订阅框架 + AI 总结 + 游戏官方号 | 新 `nonebot/subscription_service.py`、`nonebot/summary_service.py`；复用 `bilibili/`、`game_event_service.py`、`weather_service.py`、`epic_free_service.py` | `/api/subscriptions`、`/api/subscriptions/summary` | 首次不推历史；3–5 要点 + 一段话；来源；游戏号聚合；失败降级 | 06 |
| 11 | 文件读取 + 文档生成/发送 | 新 `nonebot/file_service.py`、`nonebot/document_service.py`、`plugins/files.py` | `/api/files`、`/api/documents` | MD/DOCX/PPTX/XLSX/CSV/HTML；沙箱；清理；不执行宏；大小/类型校验 | 06 |
| 12 | 解析器认证 + 代理 | `nonebot/parser_credentials.py`、`nonebot/parser_settings.py`、`nonebot/xhs_login.py`、`nonebot/bilibili_panel.py` | 现有 `/api/parser/*` + `/api/parser/proxy` | 扫码/OAuth/cookie 拖拽；平台识别；代理优先级；不泄漏 | 02 |
| 13 | 搜索/溯源/整合 | 新 `nonebot/search_service.py`、`plugins/search.py` | `/api/search`、`/api/search/source` | 来源引用；图片/视频溯源；不编造；失败降级 | 06、10 |

### 4.2 关键交付的验收细节

**03 更新 supervisor**

- 更新前：记录当前 `HEAD`、工作区必须干净、备份 `nonebot/data`、`configs/`、`requirements.lock` 哈希、迁移脚本哈希。
- 更新中：只允许 fast-forward；安装依赖失败/迁移失败/启动超时 → 恢复备份与旧 checkout，面板显示 `rolled_back: true` 与失败阶段。
- 更新后：`/dashboard-health` 返回新 `start_token`、`pid`、版本；面板 `/api/version` 与更新包 manifest 一致才算成功。
- 失败状态必须持久化，刷新页面仍能看到；不允许“代码已更新但服务没起来”显示成功。

**04 沟通日志**

- 只读 URI 打开 MuiceBot 数据库；数据库缺失或表结构不匹配 → `available: false`，不阻塞其他日志。
- 筛选：profile（人格）、bot 账号、群聊/私聊、时间范围、关键词；默认按时间倒序分页。
- `muicebot_msg` 不含 bot 账号/插件名：单账号从配置补 bot id；插件归属只对 `assistant_events` 里的工具调用可靠。无法归属的筛选返回 `available: false` 并显示原因，不猜测。
- SQLAlchemy 若配置了 `SQLALCHEMY_DATABASE_URL`，按配置解析数据库；否则默认 `nonebot/data/db.sqlite3`；不可读时禁用沟通日志，不影响运行日志。
- 脱敏：Cookie、Key、Token、密码、Authorization 一律打码；日志接口沿用现有白名单。
- 不新增消息正文副本；删除/保留策略由 MuiceBot 原库决定，面板只读。

**06 助手 v3**

- 任务状态：`queued → running → done|failed|cancelled`；每次状态变化写 `assistant_events`；结果支持文本/附件引用。
- 工具注册：`name、description、parameters(JSON Schema)、permission、destructive、timeout`；执行前校验权限与参数；破坏性工具必须二次确认。
- 暖场：默认关闭；按会话配置时间窗、每日上限、静默时段、概率；群聊默认不暖场；失败不重试刷屏。
- 被动陪聊：保持“群里只回 @/引用”的现有 gate；不因助手功能改变静默策略。
- 群友安全工具：只读状态/天气/订阅查询；写操作仅管理员/主人；文件路径、URL 抓取、系统命令不暴露给群友。

**07 记忆**

- 新 schema 只增列/增表：`memories.kind`（fact/impression）、`scope`、`confidence`、`source`；旧行迁移为 `fact`。
- 群聊默认 5 条、私聊默认 30 条，可配置；不跨群召回；用户可在面板修改/删除。
- 事实与印象分开渲染；印象不写成绝对事实；模型输出解析失败不落库。

**08 媒体**

- 每日消息图片预算默认 100 张；按“当前消息 → 引用 → 历史”顺序预压缩；超预算时返回明确提示，不静默丢图。
- 413 分批：按请求体上限拆分，保留顺序；失败分片重试一次，仍失败则报告。
- 不把历史图每轮重发；图片缓存清理与免费空间检查。

**11 文件/文档**

- 先做无新依赖的 MD/HTML/CSV 与纯文本读取；DOCX/PPTX/XLSX 需要 `python-docx`/`python-pptx`/`openpyxl`，必须先确认许可证、锁文件体积与离线安装可行性，再改 `requirements.lock`。
- 生成目录固定在 `nonebot/data/exports/`，文件名服务器生成；禁止用户传入任意路径；下载/发送后按保留期清理。
- 不执行宏、不跟随外部模板、不允许嵌入脚本；HTML 输出做转义。

**10 订阅/总结**

- `subscription_service.py` 只做统一视图：把天气推送、B站目标、游戏活动、Epic、灾害配置归一为 `{id, kind, scope, enabled, next_due, last_delivery, failure}`；不改变各插件自己的调度与存储。
- `summary_service.py` 用 `model_dispatch` 生成 3–5 要点 + 一段话，附来源链接与生成时间；首次接入记录基线，不把历史条目当新内容推送。
- 模型失败/超时：退回原文列表 + 来源，不编造摘要；每条摘要标明模型与时间。

### 4.3 可选扩展（14–31）门槛

| 层级 | 判定 | 子 issue | 建议 |
| --- | --- | --- | --- |
| A：现有原语即可 | 无新外部账号；复用调度/状态/Token/文档 | 14 简报/回顾/提醒、20 提醒与定时自动化、22 运维告警解释、25 课表/日程导入（ICS/Excel/手动） | 优先做；20 建议提前到 T3 作为助手工具基础 |
| B：需要官方 API Key | 有稳定官方接口与配额 | 23 快递、24 路线/导航、27 航班/车票 | 先做 provider 抽象与“未配置禁用”，再按 key 放行 |
| C：只做链接解析 | 公开链接 + 来源引用，不登录/不批量 | 26 票务、28 抖音、31 网购/外卖信息整理 | 只做信息卡 + 提醒 + 跳转；不承诺下单 |
| D：需要 provider/隐私评审 | 语音、OCR、生成、个人档案 | 15 学习教练、16 工作秘书、17 生活管家、18 娱乐与群聊、19 个人档案馆、21 语音/OCR、29 生图、30 TTS | 先做入口与禁用态；provider 装配与隐私评审后再开 |

**放行规则：** 每个可选项单独开子 issue，写清 provider、配额、成本、隐私、失败降级和验收；没有 provider 的只交付禁用入口。不得把 18 个可选项打包成一个“大而全”版本。

## 5. 横向契约

### 5.1 API 与鉴权

- 现有 cookie 会话（`admin_session`）不变；写请求必须带 `X-CSRF-Token` 且 `Origin` 与 `Host` 同源。
- 错误统一 FastAPI `{detail: string}`；前端只展示 `detail`，不展示堆栈/内部路径。
- 新增写接口使用 `revision` 或 `version` 做乐观并发；冲突返回 409。
- 长任务返回 202 + 任务 id；状态查询独立；不允许请求内同步做重活。
- 任何响应不得包含 API Key、Cookie、Token、密码；测试扫描响应体。

### 5.2 导航与路由契约（提案，待 T0 批准）

7 组、12 个一级入口：

| 组 | 入口 | 新路由 | 旧 hash 兼容 | 列车 |
| --- | --- | --- | --- | --- |
| 工作台 | 概览 | `/overview` | `#overview` | T1 |
| 工作台 | 助手 | `/assistant` | 新 | T3 |
| 对话 | 对话与记忆 | `/dialog/*` | `#memory`、`#group` | T2/T3 |
| 对话 | Bot 设置 | `/bot/*` | `#bot-info`、`#persona`、`#model-pref`、`#master`、`#superusers`、`#tokens` | T1 |
| 内容 | 订阅 | `/subscriptions/*` | `#weather`、`#game-events`、`#epic`、`#bilibili`、`#disaster` | T4 |
| 内容 | 时间线 | `/timeline` | 新 | T4 |
| 内容 | 表情包 | `/memes` | `#memes` | T3 |
| 工具 | 工具与插件 | `/tools/*` | `#plugins` | T1（生成占位）/T2/T4 |
| 服务 | 解析与登录 | `/parsers/*` | `#parser` | T4 |
| 运维 | 运行状态 | `/status/*` | `#status`、`#monitor` | T1/T2 |
| 运维 | 日志与更新 | `/logs/*` | `#events` | T2 |
| 系统 | 安全与外观 | `/settings/*` | `#account` | T1/T2 |

- 每个一级入口在契约里必须有 `page` 或 `legacy`，不能两者都无。
- 旧 hash 在应用启动时归一化；未知 hash 回退 `/overview`。
- 栏目标题唯一：页面级 `h1` 只能有一个；卡片内不再重复主标题。

### 5.3 主题契约（12 套保留）

- 12 套 skin 必须保留：`default`、`macos`、`neumorphism`、`ghibli`、`watercolor`、`photo`、`korean`、`shader`、`holy`、`scandi`、`liquid`、`academia`；亮/暗独立。
- 每套必须定义核心 token：`--bg`、`--paper`、`--sidebar`、`--ink`、`--muted`、`--line`、`--accent`、`--accent-dark`、`--accent-soft`、`--surface-2`、`--surface-3`、`--surface-hover`、`--line-soft`、`--line-strong`、`--focus`、`--danger`、`--success`、`--warn`、`--on-accent`、`--chart-cpu`、`--chart-mem`、`--radius`、`--control-h`、字号 token；缺失由契约测试失败。
- 布局型 skin（如 `holy`/`liquid`/`macos`）可以保留作用域内的布局/滤镜规则，但必须限定在 `[data-skin="..."]`，不得修改全局 shell 骨架；新页面在所有 skin 下都不能横向溢出。
- 旧 localStorage key `qqbot.dashboard.appearance.v1` 的 `skin` 原样继续有效；未知 skin 回退 `default`；背景上传、圆角、侧栏布局等字段保留。
- 测试：12 套都有 CSS 入口；每套核心 token 完整；Playwright 1440/1024/390 逐套无横向溢出、无 console error。

### 5.4 权限矩阵

| 动作 | 群友 | 群管理员 | 主人 | 超级管理员 |
| --- | --- | --- | --- | --- |
| 查询状态/天气/订阅 | 允许 | 允许 | 允许 | 允许 |
| 查看自己的记忆 | 允许 | 允许 | 允许 | 允许 |
| 修改/删除自己的记忆 | 允许 | 允许 | 允许 | 允许 |
| 创建提醒/任务 | 允许（限额） | 允许 | 允许 | 允许 |
| 查看群沟通日志 | 拒绝 | 允许 | 允许 | 允许 |
| 管理插件/参数 | 拒绝 | 拒绝 | 允许 | 允许 |
| 重启/更新/回滚 | 拒绝 | 拒绝 | 拒绝 | 允许 |
| 读取任意文件 | 拒绝 | 拒绝 | 拒绝 | 允许（沙箱内） |
| 生图/TTS | 按会话开关 | 按会话开关 | 允许 | 允许 |

- 破坏性动作（删除、回滚、清空统计、停止服务）必须二次确认，确认文案写清影响范围。
- 权限判定统一走 `command_policy` / `superusers`，新增助手工具不得自建第二套名单。

### 5.5 数据与存储

- 新增状态一律放 `nonebot/data/`，JSON 或 SQLite；文件名固定、无用户可控路径。
- 原子写：临时文件 + `os.replace`；POSIX 0600；失败保留旧文件。
- 每个存储带 `schema_version`；启动/首次访问时迁移；迁移失败禁用该功能并给出原因。
- 备份：更新前备份 `data/` 与关键配置；助手任务/沟通日志可单独导出。
- 保留期：沟通日志由 MuiceBot 原库决定；助手事件默认 30 天；可配置。

### 5.6 外部服务边界

- 官方 API：只存 key/base URL，不存账号密码；失败显示来源与重试建议。
- 链接解析：只读公开页面；保留原始链接与抓取时间；不绕登录/验证码。
- 低可行：只做信息整理 + 提醒；UI 明确“不代购/不抢票/不锁座”。
- 生图/TTS/OCR：provider 未配置 → 禁用；配置后显示成本/限流/审核提示。

### 5.7 可观测性

- 助手任务每次状态变化写 `assistant_events`（task_id、stage、tool、ok、error、duration）。
- 更新流程写 `update_events`（stage、ok、error、rollback）；面板可查看。
- 日志脱敏规则统一：Authorization、Cookie、Key、Token、密码、手机号/QQ 号按需打码。
- 前端错误上报只到本地 console/面板 toast，不引入第三方监控。

## 6. 验证策略

### 6.1 命令

```bash
# Python（在 nonebot 目录）
python -m pytest tests/test_dashboard_layout.py -q
python -m pytest tests -q

# 前端（在 nonebot/web 目录）
npm ci
npm run typecheck
npm run test:unit
npm run build
npm run contract
git diff --exit-code -- contract.json dist

# 端到端（需要本地 dashboard）
npm run test:e2e
```

### 6.2 自动化门禁

- **契约测试（pytest，纯文件读取，不 import 重模块）：** 一级导航 ↔ 一级路由双射；二级路由必须有父入口；每个入口有页面或 legacy；页面文件存在；无孤儿路由；`src` 中无原生 `confirm/prompt/alert`、无 `<select>`；12 套 skin 都有入口且核心 token 完整；布局规则限定在 `[data-skin]`；`contract.json` 与 manifest 一致。
- **组件测试（Vitest）：** 键盘、ARIA、焦点陷阱、Dropzone、ContextMenu、Toast、Confirm。
- **API 测试（pytest + TestClient）：** 鉴权/CSRF、概览分区失败、更新状态机、沟通日志只读、插件 schema、助手权限。
- **Playwright：** 每个一级页面 1440/1024/390；无横向溢出；深链接、前进/后退；主题切换；命令面板；移动抽屉；无 console error。
- **新鲜度：** CI 重新构建后 `git diff --exit-code -- nonebot/web/dist contract.json`；失败即阻断。
- **发布：** release workflow 校验 `dist/index.html` 存在、构建 JSON 与 tag 一致。

### 6.3 人工验收

- 逐页对照第 5.2 节，确认没有原生弹窗、没有重复主标题、没有横向滚动。
- 断开 `/api/status/overview`、删除测试用 MuiceBot 库、损坏 Token 账本，确认概览降级。
- 模拟更新：依赖失败、迁移失败、启动超时、版本不匹配，确认回滚与提示。
- 用键盘走完登录、命令面板、Bot 设置、任务创建、确认删除。

## 7. 风险与缓解

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| 设计文档缺失，IA/主题/助手边界靠猜 | 返工、验收争议 | Task 0 强制批准；本文第 8 节列出待决策；未批准不写产品代码 |
| 22 页一次性重写 | 无法评审、回滚困难 | shell 先行 + legacy 桥 + 逐页迁移；发布门禁检查 legacy 为零 |
| `dist` 与源码漂移 | 用户拿到旧前端 | CI 构建后 `git diff --exit-code`；PR 模板要求贴构建结果 |
| 12 套 skin 回归成本 | 某套主题下页面破版/溢出 | 每套 skin 一个 CSS 入口 + 核心 token 契约；Playwright 逐套检查；布局规则限定作用域 |
| 自绘控件可访问性差 | 键盘/读屏不可用 | 组件级键盘测试 + Playwright；焦点回退与 `aria-modal` 断言 |
| 更新中断变砖 | 机器人不可用 | 备份、manifest、健康/版本握手、自动回滚；失败状态持久化 |
| 沟通日志隐私扩散 | 群消息原文被过度暴露 | 只读现有库、访问控制、默认保留策略、脱敏；不新增副本 |
| MuiceBot 表结构变化 | 沟通日志/历史失效 | 只读适配层 + schema 探测；缺失时禁用并提示，不阻塞聊天 |
| 助手任务失控/刷屏 | 费用与体验 | 队列上限、并发上限、每日预算、静默时段、暖场默认关闭 |
| 外部服务不可用/无 key | 功能假成功 | provider 抽象 + 禁用态 + 失败降级；不伪造数据 |
| 范围膨胀（18 个可选项） | 核心延期 | 核心 01–13 优先；可选按 A/B/C/D 门槛逐项放行 |
| 面板轮询拖慢服务器 | CPU/网络开销 | 概览 5 秒缓存、前端可见性暂停、请求去重/取消、状态页独立轮询 |

## 8. 已确认决策与默认项

以下 1–7、9 为 2026-12-10 问答确认；8、10 为默认执行项，可随时改。

1. **IA（已确认）：** 采用第 5.2 节的 7 组 12 入口。
2. **主题（已确认）：** 保留现有 12 套 skin + 亮/暗；不再收敛到 3 套。
3. **外观（已确认）：** 保留背景上传、圆角、侧栏布局等外观能力；布局型 skin 保留作用域规则。
4. **沟通日志（已确认）：** 仅登录管理员可见；只读现有 MuiceBot 消息库；不自动删除；不新增正文副本。
5. **`dist`（已确认）：** 构建产物提交入库，CI 做新鲜度检查。
6. **助手暖场（已确认）：** 默认关闭；群聊必须显式开启；私聊可配置；静默时段默认 23:00–08:00。
7. **可选扩展（已确认）：** 核心 01–13 + A 层（14/20/22/25）+ 29/30 禁用入口；B/C 层按 key/合规逐个放行；D 层暂不排期。
8. **版本节奏（默认）：** T2=`V0.2.0`、T3=`V0.3.0`、T4=`V0.4.0`；T1 不单独发版。
9. **100 张预算（已确认）：** 每部署每日 100 张；超限明确提示。
10. **账号/插件筛选（默认）：** 元数据不可靠时禁用对应筛选并显示原因，不猜测。

## 9. 执行交接

- **Task 0** 由维护者/主代理完成：补交或批准设计文档，确认第 8 节，创建 01–13 子 issue 并挂到 #100。
- **T1–T4** 推荐 subagent-driven：每个任务一个实现子代理 + 一个新鲜上下文审查；页面迁移任务可按第 5.2 节分组并行，但共享契约（导航、主题、API client）必须先合并。
- **T5** 每项单独开子 issue，禁止打包。
- 每个列车结束跑一次全量验收；PR 只包含本列车范围，legacy 删除单独 PR。

**下一步：** 批准本方案后，先确认 T1 逐任务计划 `docs/superpowers/plans/2026-12-10-panel-v2-foundation.md`，再创建 01–13 子 issue。
