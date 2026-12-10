# 毕业项目重大更新设计（面板 v2 + 助手 v3）

日期：2026-12-10
状态：T0 规格，补交并生效。issue #100 引用的本路径此前不存在；本文件即该引用的正式内容。

## 1. 来源、批准与架构决策

- **产品源：** [issue #100](https://github.com/Lkyloveaw/denia-bot/issues/100)。目标、非目标、子 issue 与验收总则以该 issue 为准。
- **方案源：** [PR #101](https://github.com/Lkyloveaw/denia-bot/pull/101) 已合并；逐任务方案见 [总体方案](../plans/2026-12-10-graduation-update-program.md) 与 [T1 计划](../plans/2026-12-10-panel-v2-foundation.md)。
- **实现源：** [PR #102](https://github.com/Lkyloveaw/denia-bot/pull/102) 是 T1 实现；其 `web`、`contract`、`e2e` CI 已通过，合并批准仍归维护者。本文件不替代该批准。
- 本文件关闭 issue #100 的「设计文档缺失」项。此后架构或验收口径变化必须修改本文件，并同批更新契约测试与迁移清单。
- **D1–D10 是规范性架构决策。** 与本文件冲突的实现细节、计划措辞或 UI 文案，以本文件为准。

| ID | 决策 | 规范要点 |
| --- | --- | --- |
| D1 | 前端交付 | Vue 3 + Vite + TypeScript SPA；`nonebot/web/dist` 提交入库；FastAPI 托管；Node 只用于开发和 CI。 |
| D2 | 路由 | hash 路由；旧 `#hash` 归一化到新路由；未知 hash 回退概览。 |
| D3 | 迁移 | 外壳先行、逐页替换；未迁移页面走 `/legacy#<hash>`，全部迁移后删除 legacy。 |
| D4 | 概览 | 新增只读聚合层，前端不拼多个存储；Bot 今日与服务器监控双区独立降级，5 秒缓存。 |
| D5 | 主题 | 目标架构为 3 套主题家族 × 亮/暗、只改 token；T1 为兼容保留 12 个旧 skin 标识符，**12→3 收敛尚未实施**，见 4.1 的显式偏差记录。 |
| D6 | 助手 | `nonebot/assistant/` 独立服务包；任务、轨迹、附件持久化；不做代码执行。 |
| D7 | 沟通日志 | 只读打开 MuiceBot 消息库；不复制消息正文；助手工具调用另存 `assistant_events`。 |
| D8 | 更新 | supervisor：备份 → 依赖/迁移 → 启动 → 健康/版本握手 → 失败回滚。 |
| D9 | 外部服务 | 官方 API/文件导入优先，其次链接解析，最后低可行信息整理；只做信息 + 提醒 + 跳转。 |
| D10 | 可选能力 | 生图/TTS/OCR/语音等 provider 未装配时明确禁用，不返回假结果。 |

T1 已遵循 D1–D4、D10：SPA 与 `dist` 入库、hash + legacy 桥、自绘控件、双区概览、生成入口禁用占位均已落地。D5 在 T1 采用**显式兼容偏差**：为不丢用户现有外观，12 个旧 skin 标识符原样保留，未执行 12→3 映射，且部分旧 skin（如 `academia`、`holy`）仍带历史布局规则。该偏差不改变目标架构；新页面不得依赖预设布局，收敛需单独变更并由维护者批准。

## 2. 目标与非目标

### 2.1 目标

- 面板现代化：自绘控件、可折叠 7 组导航、搜索/⌘K、双区概览、3 套主题家族、移动端可用。
- 概览同屏显示 **Bot 今日** 与 **服务器监控**，任一区失败不拖垮另一区。
- 助手工作区：任务输入 → 队列 → 执行轨迹 → 结果/附件。
- 沟通日志、统一内容时间线、记忆编辑、插件参数 schema。
- 文件读取/文档生成、媒体预算、表情包套权重/情绪、订阅 AI 总结、搜索/溯源。
- 外部生活服务只做信息与提醒；生图/TTS 先留入口，provider 未装配时明确禁用。

### 2.2 非目标

- 不做编程/代码执行 Agent。
- 不做自动购物、转账、抢票、代购、锁座、转售。
- 不抓账号、不绕验证码、不做脆弱爬虫。
- 不做医疗/法律/投资建议，不做破坏性文件操作、监控/人肉搜索。

### 2.3 硬边界

- 任何外部服务失败都必须降级为「信息 + 提醒 + 跳转」，不得编造数据、价格、库存或票务状态。
- 任何写操作都不得静默假成功；失败必须可见，并保留可重试或回滚路径。
- 任何密钥、Cookie、Token、密码不得回显、进日志或进响应体。
- 群友只获得只读/低风险工具；文件路径、URL 抓取、系统命令、更新/回滚不暴露给群友。
- 不复制参考产品代码或资源；不删除或弱化布局契约测试；不降低鉴权、CSRF 与安全门禁。

## 3. 信息架构（IA）

### 3.1 7 组、12 个一级入口

| 组 | 入口 | T1 路由 | T1 状态 | 列车 |
| --- | --- | --- | --- | --- |
| 工作台 | 概览 | `/overview` | v2 | T1 |
| 工作台 | 助手 | `/assistant` | v2 占位 | T3 |
| 对话 | 对话与记忆 | `/legacy#memory` | legacy | T2/T3 |
| 对话 | Bot 设置 | `/bot/info` + `/bot/*` | v2 | T1 |
| 内容 | 订阅 | `/legacy#weather` | legacy | T4 |
| 内容 | 时间线 | `/timeline` | v2 占位 | T4 |
| 内容 | 表情包 | `/legacy#memes` | legacy | T3 |
| 工具 | 工具与插件 | `/tools/generate` + `/legacy#plugins` | v2 生成占位 / 插件 legacy | T1/T2/T4 |
| 服务 | 解析与登录 | `/legacy#parser` | legacy | T4 |
| 运维 | 运行状态 | `/legacy#status` | legacy | T1/T2 |
| 运维 | 日志与更新 | `/legacy#events` | legacy | T2 |
| 系统 | 安全与外观 | `/legacy#account` | legacy | T1/T2 |

`navigation.json` 与 `pages.json` 生成 `contract.json`。一级入口必须与 `nav:'primary'` 路由双射；每个入口必须有 `page` 或 `legacyHash`；二级路由必须有父入口；不得有孤儿路由或空导航。T1 仍有 7 个一级入口和工具下的插件子入口走 `/legacy`；迁移清单见 T1 计划的 legacy 桥任务与 `docs/agents/dashboard-parity.md`（由 T1 引入）。

### 3.2 v2 与 legacy 状态

- `status: 'v2'` 的入口渲染 Vue 页面；`status: 'legacy'` 的入口渲染 `<a href="/legacy#<hash>">`，侧栏标「旧版」。
- `/legacy` 继续返回 `nonebot/dashboard.html`，顶部注入「旧版页面，功能迁移中」横幅与「返回新版」链接；不得遮挡旧页导航。
- T4 删除 legacy 入口与 `/legacy` 路由；发布门禁设置 `DASHBOARD_V2_CUTOVER=1` 时，契约测试必须断言 `status: 'legacy'` 为零。
- 助手页与时间线页在 T1 只是占位，不得伪装已交付队列、轨迹、订阅或时间线能力。

### 3.3 路由兼容与深链接

- 使用 `createWebHashHistory()`；新路径形如 `#/bot/persona`。旧 `#persona`、`#bot-info`、`#model-pref`、`#master`、`#superusers`、`#tokens` 等由 `src/router/legacy-hash.ts` 归一化到新路由。
- 无 hash 与未知 hash 回退 `#/overview`；浏览器前进/后退必须可用；深链接直接打开必须落到对应页面。
- 旧订阅、表情包、解析、状态、日志、安全页的 hash 继续通过 `/legacy#<hash>` 可达，直到对应列车迁移完成。

### 3.4 导航交互

- 侧栏 7 组可折叠，分组按钮带 `aria-expanded`；折叠状态持久化 `localStorage['dashboard.nav.collapsed']`。
- ⌘K/Ctrl+K 打开命令面板；按 `label + keywords` 过滤；`ArrowUp/Down` 选择、`Enter` 跳转、`Escape` 关闭。
- 最近 5 条与收藏项优先；分别持久化 `localStorage['dashboard.nav.recent']` 与 `['dashboard.nav.favorites']`。收藏不改变分组顺序。
- 提供「跳到主要内容」skip link；`<main id="main">` 是唯一主内容区。
- 移动端 `<800px` 侧栏变 `Drawer`，`#nav-toggle` 打开；遮罩、Esc、导航点击关闭；关闭后焦点回到触发按钮；390px 不出现横向溢出。

## 4. 设计系统

### 4.1 主题：3 家族目标与 12 个 T1 兼容预设

**目标映射（尚未实施）：**

| 目标家族 | 旧 skin 兼容预设 |
| --- | --- |
| `paper` | `default`、`macos`、`neumorphism`、`ghibli`、`watercolor`、`photo`、`korean`、`holy`、`scandi` |
| `shader` | `shader`、`liquid` |
| `academia` | `academia` |

**T1 当前事实：** `src/design/skins/index.ts` 仍是 12 个平铺 skin，没有 family 字段；`tests/unit/theme.spec.ts` 明确断言保留 12 个标识符与原值，未知值回退 `default`。`default` 不是 `paper` 的别名，`paper` 目前也不是可选的 skin id。`academia`、`holy` 等旧 skin 文件仍包含历史布局规则，`src/design/compat.css` 仅修正 v2 外壳下的已知冲突。

- 因此，issue #100 的「12 套收敛到 3 套」在 T1 **未完成**；12 个旧值是为避免用户外观丢失而保留的兼容预设，不冒充已完成的 3 家族架构。收敛必须单独变更、迁移 localStorage、更新 token/主题测试并经维护者批准，不在 T2 默认范围内。
- 新页面、新组件和新 skin 只允许使用 token：不得新增布局型 skin，不得按 preset 写页面分支；旧 skin 的布局规则视为迁移债，新的布局修正只能进入 `src/design/compat.css`。
- `src/design/theme-contract.json` 是 token 清单的唯一权威。T1 的 12 个兼容预设都必须覆盖全部必填 token 的亮/暗值；缺失即构建或契约测试失败。未来 3 家族落地时，同一契约继续适用。
- 必填 token 至少覆盖：颜色/表面 `--bg`、`--paper`、`--sidebar`、`--ink`、`--muted`、`--line`、`--line-soft`、`--line-strong`、`--accent`、`--accent-dark`、`--accent-soft`、`--surface-2`、`--surface-3`、`--surface-hover`、`--focus`、`--danger`、`--success`、`--warn`、`--on-accent`、`--chart-cpu`、`--chart-mem`；控件/布局 `--radius`、`--control-h`；字体 `--font-body`、`--font-display`、`--font-mono`、`--fs-*`。
- 背景上传与圆角保留为外观状态/token，迁移时不得丢失；侧栏骨架固定，不由主题改变。未知主题值回退 `default`。
- 字号：正文 15px；任何正文不得小于 12px；提示不得小于 13px；`.prose` 最大行宽 72ch；长帮助默认折叠。

### 4.2 布局契约

- 认证后使用 `AppShell`：`Sidebar` + `main.workspace`；工作区顺序固定为 `PageHeader` → `router-view`。
- 侧栏 264px，工作区 `minmax(0, 1fr)`，最大内容宽度 1440px；移动端单列。
- 每个页面只有一个可见 `<h1>`，由 `PageHeader` 渲染；卡片标题用 `<h2>`，不重复页面主标题。
- 概览只放 hero、KPI、Bot 今日、服务器监控与最近动作；不把其他栏目堆进概览。
- 800px 断点启用移动抽屉；1440/1024/390 均不得出现横向溢出。
- 完整约束、允许/禁止改动与新增页面流程见 [dashboard-layout.md](../../agents/dashboard-layout.md)，该文件是布局门禁的一部分。

### 4.3 自绘控件的键盘与 ARIA

| 组件 | 键盘 | ARIA/焦点 |
| --- | --- | --- |
| `Listbox` | `ArrowUp/Down`、`Home/End`、`Enter/Space` 选择、`Escape` 关闭、首字母 typeahead；跳过 `disabled` 项 | 触发器 `aria-haspopup="listbox"`、`aria-expanded`、`aria-controls`；弹层 `role="listbox"`；选项 `role="option"`、`aria-selected`、`aria-disabled`；`aria-activedescendant` 指向当前项 |
| `Combobox` | 输入过滤；`ArrowDown` 打开并高亮；`Enter` 选中；`Escape` 关闭；`allowCustom` 时失焦保留输入 | 输入框 `role="combobox"`、`aria-expanded`、`aria-controls`、`aria-activedescendant`；不得使用原生 `<datalist>` 或 `<select>` 外观 |
| `Dialog` | `Tab/Shift+Tab` 焦点循环；`Escape` 或遮罩关闭；关闭后焦点回到触发元素 | `role="dialog"`、`aria-modal="true"`、可访问名称；焦点进入第一个可聚焦元素；遮罩后内容不可聚焦 |
| `Drawer` | 同 `Dialog`；移动侧栏用左/右抽屉；`Escape` 关闭 | `role="dialog"`、`aria-modal="true"`；打开时锁定 `body` 滚动；关闭后回焦 |
| `Toast` | 可关闭；不抢焦点 | 普通消息 `role="status"`/`aria-live="polite"`；错误 `role="alert"`；最多 3 条、同文去重、约 4 秒消失 |
| `Dropzone` | `Enter/Space` 打开文件选择；拖放或选择后触发上传 | 原生 `<input type="file">` 视觉隐藏但可被键盘/标签触发；拖放区 `role="button"`、`tabindex="0"`；校验 `accept`/`maxSize`，失败用具体原因提示；不把文件内容转 base64 |
| `ContextMenu` | `Shift+F10` 或 ContextMenu 键打开；方向键移动；`Escape` 关闭并回焦 | `role="menu"`、菜单项 `role="menuitem"`；视口内翻转；点击外部关闭 |

- 所有组件使用 token、`useId` 生成唯一 ID；根元素绑定 `$attrs`；`prefers-reduced-motion` 时关闭过渡。
- `useConfirm()` 返回 `Promise<boolean>`，内部使用 `Dialog`；删除、回滚、清空统计、停止服务等破坏性动作必须二次确认并写清影响范围。用户流程中不得出现原生 `confirm/prompt/alert`，V2 源码不得出现原生 `<select>`。
- 组件 gallery 位于 `/dev/components`，不进入主导航，用于展示默认、禁用、错误、深色与窄屏状态。

## 5. 概览契约

`GET /api/overview?days=1` 需登录，返回只读聚合：

```json
{
  "generated_at": 1760000000,
  "cache_ttl": 5,
  "bot": {"ok": true, "connected": true, "pid": 123, "uptime": 3600, "version": "V0.1.0", "started_at": 0},
  "today": {"ok": true, "error": null, "messages": 12, "replies": 10, "tokens": 3456, "tasks_pending": null, "tasks_running": null, "subscriptions_due": null, "alerts": null},
  "recent": [{"at": 0, "kind": "status", "title": "CPU 告警", "detail": "90%", "href": "#/status"}],
  "server": {"ok": true, "enabled": true, "cpu": 12.3, "memory": 55.0, "disk": 61.0, "load": "0.4 / 8 核", "uptime": 3600, "temp": null},
  "errors": []
}
```

- 双区同屏：上层 Bot 今日（连接、运行时长、今日消息/回复/Token、任务、订阅到期、告警、最近动作），下层服务器监控（CPU/内存/磁盘/负载/运行时长/温度）。异常时用 `Drawer` 展开明细。
- 每个分区独立 `ok/error`。失败分区至少返回 `{"ok": false, "error": "<code>"}`；稳定错误码包括 `db_unavailable`、`token_unavailable`、`status_disabled`、`monitor_unavailable`。不得回传异常文本。
- 缺失数据必须是 `null` 或 UI `—`，不得用 0、空曲线或历史缓存冒充；`null` 只表示未知，不得把已知值写成 `null`。Token 账本缺失返回 `null` + `token_unavailable`；数据库缺失返回 `null` + `db_unavailable`。
- 文件聚合使用模块级 5 秒缓存；Bot/服务器状态由路由实时获取。前端每 10 秒轮询，仅页面可见时请求；请求未完成不叠加，隐藏/卸载时取消。
- 轮询失败保留上次数据并标「最后更新/已过期」，不闪空；任一区失败不得清空另一区。
- `recent` 最多 8 条，字段 `at`、`kind`、`title`、`detail`、`href`；只来自状态、解析、更新等事件，不含消息正文。T1 的 `recent` 为空数组，T2 接入事件源后填充。
- `start_token`、Cookie、Key 等不得出现在响应中；T1 的 `tasks_pending`、`tasks_running`、`subscriptions_due`、`alerts` 在对应能力交付前为 `null`，不伪造数字。

## 6. T2 运维可信（03/04/05）

### 6.1 更新 supervisor 与回滚

状态机固定为：

```text
idle → preflight → stop → backup → fetch → install → migrate → start → verify → succeeded
任一阶段失败 → rollback → rolled_back
```

- 更新前：工作区必须干净；记录当前 `HEAD`；进入停服/维护态；备份 `nonebot/data`、`configs/`；计算 `requirements.lock` 与迁移脚本哈希。
- 更新中：只允许 fast-forward；安装依赖、迁移、启动任一失败或启动超时，恢复备份与旧 checkout，状态写 `rolled_back: true` 并记录失败阶段。
- 更新后：`/dashboard-health` 返回新的 `start_token`、`pid`、版本；`GET /api/version` 与更新包 manifest 一致才算成功。版本不匹配阻断成功，不允许「代码已更新但服务没起来」显示成功。
- `GET/POST /api/update` 驱动状态机；`GET /api/version` 提供面板、机器人、更新包三方版本核对。失败状态持久化，刷新页面仍可见；每次阶段变化写入 `update_events`（stage、ok、error、rollback）。

### 6.2 日志、进程与沟通日志

- `GET /api/logs/stream` 提供 SSE 实时 tail；SSE 不可用或断线时回退 `GET /api/logs` 轮询。日志继续沿用现有白名单，不新增任意文件读取。
- 进程状态复用 `bot_monitor.status()`，不新增第二套进程探测。日志与状态不得阻塞概览或聊天。
- `GET /api/conversations` 只读打开 `nonebot/data/db.sqlite3` 的 `muicebot_msg` 与 `muicebot_user`，按人格、Bot 账号、群聊/私聊、时间范围、关键词筛选，默认时间倒序分页。
- SQLite 使用 `file:...?mode=ro` + `uri=True`；若配置了 `SQLALCHEMY_DATABASE_URL`，按配置解析数据库，否则默认 `nonebot/data/db.sqlite3`。数据库缺失、不可读或表结构不匹配时返回 `available: false`，不禁用其他日志。
- `muicebot_msg` 不含 Bot 账号/插件名：单账号从配置补 Bot id；插件归属只对 `assistant_events` 可靠。无法可靠归属的筛选返回 `available: false` 并显示原因，不猜测。
- 不新增消息正文副本；删除/保留策略由 MuiceBot 原库决定。Cookie、Key、Token、密码、Authorization 一律打码；手机号/QQ 号按需打码。

### 6.3 插件参数 schema

- `GET /api/plugins/schema` 返回白名单插件的参数 schema；每个白名单插件通过 `SCHEMA` 或 `schema()` 暴露。`POST /api/plugins/batch` 支持单个/批量更新。
- schema 必须能表达参数类型、默认值、必填、可选值/范围、敏感性与生效方式（热更新或需重启）。校验失败不写入，返回明确 `detail`。
- 未知插件 id、非白名单插件、越权参数一律拒绝。写入前备份；使用原子写入与 0600 权限；失败保留旧文件。
- 可热更新的插件立即生效；需要重启的插件显示重启提示，不得静默假定已生效。

## 7. T3 助手 v3（06/07/08/09）

### 7.1 任务、事件与权限

- 助手包为 `nonebot/assistant/{config,store,tools,service,warmup,permissions}.py`，面板入口 `nonebot/assistant_panel.py`，聊天工具 `plugins/assistant.py`；不塞进 MuiceBot 内部，不做代码执行。
- 任务状态：`queued → running → done | failed | cancelled`。每次状态变化写入 `assistant_events`（至少包含 task_id、stage、tool、ok、error、duration、时间）；结果支持文本与附件引用；取消必须可追踪。
- 队列、并发与每日预算有上限且可配；超限显示明确原因，不静默丢弃。工具注册至少包含 `name`、`description`、`parameters`（JSON Schema）、`permission`、`destructive`、`timeout`；执行前校验权限与参数。
- 权限矩阵：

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

- 权限判定统一走 `command_policy` / `superusers`，新增助手工具不得自建第二套名单。破坏性工具必须二次确认；群友只拿只读状态/天气/订阅查询，不暴露文件路径、URL 抓取或系统命令。

### 7.2 暖场与被动陪聊

- 暖场默认关闭；群聊必须显式开启，私聊可配置。按会话配置时间窗、每日上限、静默时段（默认 23:00–08:00）与概率；失败不重试刷屏。
- 被动陪聊保持现有 gate：群里只回 @/引用；助手功能不得改变静默策略，也不得因暖场提高群消息频率。

### 7.3 记忆、媒体与表情包

- 记忆 schema v2 只增列/增表：`memories.kind`（fact/impression）、`scope`、`confidence`、`source`；旧行迁移为 `fact`。群聊默认 5 条、私聊默认 30 条，可配置；不跨群召回。
- 事实与印象分开渲染；印象不得写成绝对事实；模型输出解析失败不落库。用户可在面板查看、修改、删除自己的记忆。
- 每日消息图片预算默认 100 张，按「每部署每日」计；每会话另有上限。预压缩顺序为「当前消息 → 引用 → 历史」；超预算返回明确提示，不静默丢图。
- 413 时按请求体上限分批，保留顺序；失败分片重试一次，仍失败则报告。不得每轮重发历史图；缓存清理与免费空间检查必须存在。
- 表情包套名可见；权重参与抽取并可在面板调整；单文件上限 20MB；支持批量回填与人工修正；旧分类迁移不得丢失套名/权重/情绪标注。

## 8. T4 内容与服务（10/11/12/13）与 T5 可选扩展

### 8.1 订阅、总结、文件、解析、搜索

- **订阅（10）：** `nonebot/subscription_service.py` 只做统一视图，把天气、B站、游戏活动、Epic、灾害归一为 `{id, kind, scope, enabled, next_due, last_delivery, failure}`；不改变各插件自己的调度与存储。`nonebot/summary_service.py` 生成 3–5 要点 + 一段话，附来源链接与生成时间；首次接入记录基线，不把历史条目当新内容推送。模型失败/超时退回原文列表 + 来源，不编造摘要。接口：`/api/subscriptions`、`/api/subscriptions/summary`。
- **文件/文档（11）：** `nonebot/file_service.py`、`nonebot/document_service.py`、`plugins/files.py`；接口 `/api/files`、`/api/documents`。支持 MD/DOCX/PPTX/XLSX/CSV/HTML 与纯文本读取；生成目录固定 `nonebot/data/exports/`，文件名由服务器生成，禁止用户任意路径；下载/发送后按保留期清理。不执行宏、不跟随外部模板、不允许嵌入脚本；HTML 输出转义；大小/类型校验。DOCX/PPTX/XLSX 依赖须先确认许可证、锁文件体积与离线安装可行性。
- **解析认证/代理（12）：** `nonebot/parser_credentials.py`、`nonebot/parser_settings.py`、`nonebot/xhs_login.py`、`nonebot/bilibili_panel.py`；沿用 `/api/parser/*` 与 `/api/parser/proxy`。支持扫码、OAuth、cookie 文件拖拽；平台自动识别；代理按明确优先级选择；凭据不回显、不泄漏。
- **搜索/溯源（13）：** `nonebot/search_service.py`、`plugins/search.py`；接口 `/api/search`、`/api/search/source`。结果必须带来源引用；图片/视频溯源保留原始链接与抓取时间；失败降级为「未找到/来源不可用」，不编造。

### 8.2 T5 可选扩展分层

| 层级 | 判定 | 子 issue | 规则 |
| --- | --- | --- | --- |
| A | 现有原语即可 | 14、20、22、25 | 优先做；20 可作为助手工具基础 |
| B | 需要官方 API Key | 23、24、27 | 先做 provider 抽象与「未配置禁用」，按 key 放行 |
| C | 只做链接解析 | 26、28、31 | 只做信息卡 + 提醒 + 跳转，不承诺下单/抢票 |
| D | 需要 provider/隐私评审 | 15、16、17、18、19、21、29、30 | 先做入口与禁用态，评审后再开 |

- 本轮范围为 01–13 + A 层（14/20/22/25）+ 29/30 禁用入口；B/C/D 每个子 issue 单独 go/no-go，写清 provider、配额、成本、隐私、失败降级与验收，不得打包成「大而全」版本。
- 外部服务只做信息 + 提醒 + 跳转：官方 API/文件导入（快递、地图、航班、课表）优先；链接解析（车票、票务、抖音）只读公开页面并保留来源；网购/外卖只做信息整理，不抓账号、不自动下单。
- provider 未装配时，入口可见但按钮禁用并显示「后端模型未装配」；不得返回假结果、假进度或假费用。生成接口预留 `/api/generate/image`、`/api/generate/tts`；TTS 不做声音克隆。

## 9. 数据、API 与安全

### 9.1 接口面

| 域 | 接口 |
| --- | --- |
| 面板 | `GET /`、`GET /legacy`、`GET /api/meta`、`GET /api/overview?days=1` |
| 更新 | `GET/POST /api/update`、`GET /api/version`、`GET /dashboard-health` |
| 日志 | `GET /api/logs`、`GET /api/logs/stream`、`GET /api/conversations` |
| 插件 | `GET /api/plugins/schema`、`POST /api/plugins/batch` |
| 助手 | `GET/POST /api/assistant/tasks`、`GET /api/assistant/events`、`POST /api/assistant/warmup` |
| 记忆/媒体/表情 | `GET/POST /api/memory`、`GET/POST /api/memory/settings`、`GET /api/media/budget`、`GET/POST /api/memes/sets` |
| 内容/服务 | `/api/subscriptions`、`/api/subscriptions/summary`、`/api/files`、`/api/documents`、`/api/parser/*`、`/api/search`、`/api/search/source` |
| 生成 | `/api/generate/image`、`/api/generate/tts` |

- 继续使用 cookie 会话 `admin_session`；写请求必须带 `X-CSRF-Token`，且 `Origin` 与 `Host` 同源。前端使用 `credentials: 'same-origin'`。
- 错误统一 FastAPI `{detail: string}`；前端只展示 `detail`，不展示堆栈或内部路径。401 跳登录；乐观并发冲突返回 409；长任务返回 202 + 任务 id，状态查询独立。
- 任何响应不得包含 API Key、Cookie、Token、密码；测试扫描响应体。

### 9.2 存储与隐私

- 新状态一律放 `nonebot/data/`（JSON 或 SQLite）；文件名固定、无用户可控路径。原子写：临时文件 + `os.replace`；POSIX 0600；失败保留旧文件；跨 `git pull` 保留。
- 每个存储带 `schema_version`；启动/首次访问时迁移；迁移失败禁用该功能并给出原因，不阻塞聊天与面板其他区域。
- SQLite 只读打开 MuiceBot 库（`mode=ro`）；沟通日志不新增正文副本；助手事件默认保留 30 天，可配置；导出文件按保留期清理。
- 密钥输入只写不读；GET 只显示「已配置/未配置」；日志与响应对 Cookie、Key、Token、密码、Authorization 打码；不引入第三方前端监控。
- `dist` 与 `contract.json` 提交入库；`/` 与 `/legacy` 使用 `no-store`，`/assets/*` 使用 `immutable` 长缓存；生产只依赖 Python，Node 只用于开发/CI。

## 10. 验收矩阵

### 10.1 核心子 issue 01–13

| # | 验收标准 |
| --- | --- |
| 01 | 构建链可复现；组件 gallery 可访问；无原生控件外观/原生弹窗；键盘与 ARIA 通过；T1 的 12 个兼容预设覆盖全部 token，新代码不新增布局型预设；12→3 收敛不作为 T1 已交付项。 |
| 02 | 7 组 12 入口可导航；概览双区；生成入口占位明确禁用；现有功能可达；契约测试与 Playwright 同批；旧 hash/深链接可用。 |
| 03 | 停服→备份→依赖/迁移→启动→健康/版本握手；依赖失败、迁移失败、启动超时、版本不匹配均回滚；失败状态刷新可见。 |
| 04 | 日志实时 tail + 轮询回退；进程状态只读；沟通日志按人格/账号/会话筛选；数据库缺失降级；无密钥泄漏。 |
| 05 | 单个/批量更新；写入前备份；schema 校验；未知 id 拒绝；白名单；热更新/重启提示；失败保留旧文件。 |
| 06 | 任务队列/轨迹/结果可用；暖场可配且群聊默认关闭；被动陪聊不刷屏；群友只读工具；无破坏动作。 |
| 07 | 群 5/私聊 30 可配；事实/印象分离；用户可改；不跨群；旧库迁移；解析失败不落库。 |
| 08 | 引用图作为图片；100 张预算；预压缩顺序；413 分批保序；超限明确提示；不重发历史图。 |
| 09 | 套名可见；权重生效；20MB 上限；批量回填/人工修正；旧分类迁移不丢数据。 |
| 10 | 首次不推历史；3–5 要点 + 一段话；来源与生成时间；游戏官方号聚合；模型失败降级原文。 |
| 11 | MD/DOCX/PPTX/XLSX/CSV/HTML；沙箱与清理；不执行宏/脚本；大小/类型校验；无任意路径。 |
| 12 | 扫码/OAuth/cookie 拖拽；平台识别；代理优先级；凭据不回显、不泄漏。 |
| 13 | 来源引用；图片/视频溯源；不编造；失败降级明确。 |

### 10.2 全局门禁

- 每个一级页面逐页 Playwright：1440、1024、390；无横向溢出；唯一可见 `h1`；深链接/前进后退可用；无 console error。
- 用户流程 0 个原生 `confirm/prompt/alert`；V2 源码 0 个原生 `<select>`；主要流程键盘可完成；焦点不跑到遮罩后。
- 长操作有进度/回执；失败可见；不静默假成功；不伪造 0、曲线、价格、库存或票务状态。
- 外部服务失败降级为信息/提醒/跳转；provider 未装配显示禁用原因，不返回假结果。
- CI 重新构建后 `git diff --exit-code -- nonebot/web/dist nonebot/web/contract.json` 无输出；release 校验 `dist/index.html` 与构建 JSON 和 tag 一致。
- `nonebot/tests/test_dashboard_layout.py` 的契约语义不得删除或弱化；有意的布局契约变更必须同批更新文档、测试与 PR 说明。
- 不复制参考产品代码/资源；不降低鉴权、CSRF、Origin、脱敏或只读门禁。
- Python `pytest`、`npm run typecheck`、`npm run test:unit`、`npm run build`、`npm run contract`、`npm run test:e2e` 全绿；响应体扫描无密钥。

## 11. 风险、发布与版本

| 风险 | 缓解 |
| --- | --- |
| 设计文档再次漂移 | 本文件为规范源；架构变化必须修改本文件并同步契约测试。 |
| 22 页一次性重写不可评审 | 外壳先行 + `/legacy` 回滚面；T4 前用 `DASHBOARD_V2_CUTOVER=1` 检查 legacy 清零。 |
| `dist` 与源码漂移 | CI 构建后 `git diff --exit-code`；发布包校验 `dist/index.html`。 |
| 旧主题/12 预设迁移破坏外观 | T1 保留 12 个兼容预设与原值；背景/圆角保留；未知值回退 `default`；token 完整性测试；12→3 收敛单独变更并迁移 localStorage。 |
| 自绘控件可访问性差 | 组件级键盘/ARIA 测试 + Playwright 键盘路径 + 焦点回退断言。 |
| 更新中断变砖 | 备份、manifest、健康/版本握手、自动回滚；失败状态持久化。 |
| 沟通日志隐私扩散 | 仅登录管理员、只读、不新增副本、脱敏、沿用原库保留期。 |
| MuiceBot 表结构变化 | 只读适配层 + schema 探测；缺失时禁用筛选并提示，不阻塞聊天。 |
| 助手任务失控/刷屏 | 队列/并发/每日预算上限；暖场默认关闭；静默时段；失败不重试。 |
| 外部服务假成功/范围膨胀 | provider 禁用态 + 失败降级；核心优先，可选按 A/B/C/D 逐项放行。 |
| 轮询拖慢服务器 | 概览 5 秒缓存；前端可见时才 10 秒轮询；请求去重/取消。 |

### 11.1 发布列车

| 列车 | 版本 | 范围 | 退出条件 |
| --- | --- | --- | --- |
| T1 | 内部里程碑，不发版 | 01/02：构建链、自绘控件、7 组导航、概览双区、Bot 设置、legacy 桥 | 组件 gallery、概览双区、Bot 设置无原生弹窗、生成禁用占位、dist 新鲜度通过 |
| T2 | `V0.2.0`（满足前提后公开） | 03/04/05：更新 supervisor、日志/沟通日志、插件 schema | 更新失败可回滚；实时日志与筛选；插件校验/备份/热更新提示 |
| T3 | `V0.3.0` | 06/07/08/09：助手、暖场/被动、记忆、媒体预算、表情包 | 队列/轨迹/结果；暖场不刷屏；群 5/私聊 30；100 张预算 |
| T4 | `V0.4.0` | 10/11/12/13：订阅总结、文件/文档、解析认证、搜索/溯源 | 首次不推历史；沙箱清理；凭据拖拽/扫码；来源引用；删除 legacy |
| T5 | 不绑定版本 | 14–31，按 A/B/C/D 逐项 | 每项单独 go/no-go；未批准不排期 |

- T1 是内部里程碑；T2 公开的前提是 T1 的 P0 页面已迁移，且剩余 legacy 只属于 T4 范围；否则 T2 仅内部。T4 结束时删除 `nonebot/dashboard.html` 与 `/legacy` 路由。
- 版本三方核对：面板 `app_version.VERSION`/`PACKAGE_VERSION`、机器人 `/dashboard-health` 的版本与 `start_token`、更新包 manifest。任一方不一致按失败处理，不带病启动。
- 发布 workflow 校验 `dist/index.html` 存在、构建 JSON 与 tag 一致；`docs/OPERATIONS.md` 与 `CHANGELOG.md` 在对应列车更新。

## 12. 已知限制

- issue #100 引用的设计文档此前从未存在；本文件是补交件，之前的决策只存在于 issue、已合并方案与 T1 实现中，没有更早的设计稿可引用。
- T1 仍有 7 个一级入口与工具下的插件子入口走 `/legacy`；助手页、时间线页是占位，`recent` 为空，`tasks_pending`/`tasks_running`/`subscriptions_due`/`alerts` 为 `null`；这些是未知，不是 0，也不是已交付能力。
- T1 兼容期保留 12 个旧 skin 预设，且 `academia`、`holy` 等仍含历史布局规则；它们尚未映射到 `paper`/`shader`/`academia` 三家族。旧预设只用于保持现有用户外观，不是新页面的布局契约；新代码不得按 preset 写布局分支。
- 维护者本机的 Chromium 下载锁是环境问题，不是产品缺陷；本地可用系统 Edge 验证，CI 使用 Playwright Chromium 并已通过 `e2e`。
