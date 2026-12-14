# 管理面板 v2（SPA）

面板 v2 的源码在 `nonebot/web/`，构建产物在 `nonebot/web/dist/` 并提交入库。生产环境只需要 Python；Node 只用于开发和 CI。

## 开发

```bash
cd nonebot/web
npm ci
npm run dev
```

Vite dev server 会把 `/api` 代理到 `http://127.0.0.1:8092`。先启动面板：

```bash
cd nonebot
uvicorn dashboard:app --host 127.0.0.1 --port 8092 --no-access-log
```

## 构建与验证

```bash
cd nonebot/web
npm run typecheck
npm run test:unit
npm run build
npm run contract
npm run test:e2e
```

`npm run build` 同时写 `dist/build.json`；`npm run contract` 生成并校验 `contract.json`（导航/路由/页面双射）。两者都必须与源码一起提交，CI 会跑：

```bash
git diff --exit-code -- nonebot/web/dist nonebot/web/contract.json
```

## 路由与旧页面

- 新页面使用 hash 路由：`/#/overview`、`/#/bot/persona` 等。
- 旧链接 `/#persona`、`/#bot-info` 在启动时归一化到新路由。
- 尚未迁移的页面继续走 `/legacy#<hash>`；`dashboard.py` 的 `/legacy` 会注入“旧版页面”横幅。
- 全部迁移完成后，设置 `DASHBOARD_V2_CUTOVER=1` 跑契约测试；此时不允许还有 `status: legacy` 的路由。

## 主题

- 现有 13 套 skin：`default/macos/neumorphism/ghibli/watercolor/photo/korean/shader/holy/scandi/liquid/academia/winui`。
- 每套一个 `src/design/skins/<id>.css`；必须定义核心 token（见 `src/design/theme-contract.json`）。
- 旧 localStorage key `qqbot.dashboard.appearance.v1` 的 `skin` 与 `mode` 继续有效；未知 skin 回退 `default`。
- 布局型 skin 的规则必须限定在 `[data-skin="..."]`，不得修改全局 shell 骨架。

## 测试约定

- 组件测试：Vitest + jsdom，覆盖键盘、ARIA、焦点回退。
- 结构契约：`nonebot/tests/test_dashboard_layout.py` 只读文件，不 import NoneBot/FastAPI。
- 后端：`nonebot/tests/test_dashboard_web.py`、`test_overview_service.py`。
- Playwright：1440 / 1024 / 390 三个视口，逐页检查唯一 `h1`、无横向溢出、命令面板、主题切换。
