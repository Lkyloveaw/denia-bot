# 管理面板布局契约

状态：自 2026-11-21 / PR #50 起生效；2026-12-10 增加面板 v2（Vue SPA）契约；2026-12-14 T4 删除旧单文件入口，本文件只描述 v2。

## v2 一句话模型

- 认证后使用 `AppShell`：左侧可折叠侧栏 + 主工作区；主工作区固定为 `PageHeader` → `router-view`。
- 7 组、13 个一级入口：工作台（概览、助手）、对话（记忆、群话题、Bot 设置）、内容（订阅、时间线、表情包）、工具（工具与插件）、服务（解析与登录）、运维（运行状态、日志与更新）、系统（安全与外观）。
- 侧栏底部保留固定外部入口「外部服务 → 游戏账号控制台」，按当前访问页面的协议与主机名打开 `:8765/app` 的 gsuid_core WebConsole；它不属于 13 个一级入口，也不进入 `contract.json` 路由。
- 每个页面只有一个可见 `h1`（`PageHeader` 渲染）；卡片标题统一用 `h2`，不重复页面主标题。
- 旧 hash 在启动时全部归一化到 v2 路由；不存在 `status: legacy` 入口。
- 现有 13 套 skin 全部保留（含可选的 WinUI 云母）；亮/暗独立；布局型 skin 的规则必须限定在 `[data-skin="..."]`。

## v2 页面骨架

```text
App
└─ AppShell
   ├─ Sidebar（brand / bot-card / 7 组导航 / 外部服务入口 / footer）
   └─ main.workspace
      ├─ PageHeader（唯一 h1 / eyebrow / 描述 / 右侧 actions）
      └─ router-view（页面内容）
```

硬约束：

- `PageHeader` 在所有认证页面可见，不得移进页面内容。
- 页面组件不得再渲染第二个 `<h1>`；主标题由 `PageHeader` 的 `title` 提供。
- 概览页只包含 hero、KPI、Bot 今日、服务器监控与最近动作；不把其他栏目堆进概览。
- 7 组导航入口必须对应 `contract.json` 中的 `v2` 路由，且有实际页面文件；唯一的静态例外是「外部服务 → 游戏账号控制台」外链，不占用路由、不写 `contract.json`。
- 旧 hash 在启动时归一化：`#persona` → `#/bot/persona`、`#monitor` → `#/status`、`#bilibili` → `#/subscriptions`；未知 hash 回退 `#/overview`。
- 移动端 800px 断点：侧栏变抽屉，`#nav-toggle` 打开，遮罩/Esc/导航点击关闭；390px 不得横向溢出。

## v2 主题契约

- 13 套：`default/macos/neumorphism/ghibli/watercolor/photo/korean/shader/holy/scandi/liquid/academia/winui`。
- `winui`：小圆角、1px 分层边框、选中/聚焦轻辉光；彩色云母仅在最底层背景，卡片与日志保持实色。
- 每套一个 `nonebot/web/src/design/skins/<id>.css`；必须包含 `[data-skin="<id>"]` 与 `[data-skin="<id>"][data-theme="dark"]`，并定义 `theme-contract.json` 的全部 token。
- 主题切换只改 `data-skin` / `data-theme`；布局型 skin 可以保留作用域规则，但不得修改全局 shell 骨架。
- 旧 localStorage `qqbot.dashboard.appearance.v1` 的 `skin`/`mode` 继续有效；未知 skin 回退 `default`。

## v2 契约测试

- `nonebot/tests/test_dashboard_layout.py`：契约双射、页面文件存在、无原生 `confirm/prompt/alert`、无原生 `<select>`、13 套 skin token 完整、`PageHeader` 唯一 `h1`、移动端 hook、旧入口为 0、外部 gsuid_core 控制台入口存在且为新窗口安全链接。
- `npm run contract`：`navigation.json` + `pages.json` → `contract.json`；CI 校验提交产物与源码一致。
- Playwright：1440/1024/390 逐页唯一 `h1`、无横向溢出、命令面板、主题切换、旧 hash 深链接。

## v2 提交前验证

1. `cd nonebot/web && npm ci && npm run typecheck && npm run test:unit && npm run build && npm run contract`
2. `cd nonebot && python -m pytest tests/test_dashboard_layout.py tests/test_dashboard_web.py tests/test_overview_service.py -q`
3. `cd nonebot/web && npm run test:e2e`
4. `git diff --exit-code -- nonebot/web/dist nonebot/web/contract.json`
5. PR 写明：布局影响、实际运行的命令与结果、未验证项。

## 新增/调整页面

1. 在 `navigation.json` 的对应分组加入口，状态固定为 `v2`。
2. 在 `pages.json` 注册页面路径，并在 `src/pages/` 提供实际组件。
3. 页面只渲染内容卡片，主标题交给 `PageHeader`。
4. 运行 `npm run contract`，同步更新 `contract.json`。
5. 更新本文件、契约测试与 Playwright 用例；不得只改测试或只改页面。

## 不允许的改动

未先更新本契约、设计文档和测试的情况下，不允许：

- 把所有栏目重新堆叠到单页长滚动。
- 把栏目卡片放回概览页。
- 在 v2 恢复 12 栏概览 grid 或右侧 context rail。
- 移除/隐藏 `PageHeader`，或把页面主标题移回卡片 `h2`。
- 新增导航项但没有对应页面，或新增页面但没有导航入口。
- 恢复 `status: legacy` 入口、`/legacy` 路由或 `dashboard.html`。
- 改变一级导航顺序、分组边界或旧 hash 归一化，而不更新契约测试。
