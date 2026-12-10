# 面板 v2 基础与外壳实施计划（子 issue 01/02）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在保留现有 FastAPI API、鉴权和数据的前提下，交付可构建、可测试的 Vue 3 SPA 外壳：自绘控件、现有 12 套主题、7 组导航、概览双区、Bot 基本设置 6 页迁移，未迁移页面通过 `/legacy` 保持可达。

**Architecture:** 前端源码在 `nonebot/web/`，构建产物 `nonebot/web/dist/` 提交入库；`dashboard.py` 托管 `/`、`/assets/*` 与 `/legacy`。hash 路由 + 旧 hash 归一化保留深链接；导航/页面关系由 `navigation.json`、`pages.json` 生成 `contract.json`，pytest 只读契约文件做布局门禁，不 import 重后端模块。

**Tech Stack:** Vue 3、Vue Router（hash）、Pinia、Vite、TypeScript、Vitest、@vue/test-utils、Playwright；FastAPI、pytest、NoneBot/MuiceBot（仅既有 API）。

**Spec:** issue #100 <https://github.com/Lkyloveaw/denia-bot/issues/100>；总体方案 `docs/superpowers/plans/2026-12-10-graduation-update-program.md`。issue 引用的设计文档目前缺失，T0 未批准前不得开工。

## Preconditions（T0 退出检查）

- [ ] 设计文档已补交，或维护者书面批准总体方案第 2、3、5 节作为设计决议。
- [ ] 维护者问答已确认：IA、12 套主题保留、`dist` 入库、沟通日志管理员只读、图片预算口径、暖场默认、可选扩展范围。
- [ ] 子 issue 01/02 已创建并挂到 #100；本计划链接写进两个 issue。
- [ ] 当前 `origin/main` 基线为 `8941d5c` 或更新；分支从最新 `origin/main` 创建。

## Global Constraints

- 不修改现有 API 的请求/响应语义；新增字段只能追加，不能改名/删除。
- 新面板用户流程不出现原生 `confirm/prompt/alert`；不使用原生 `<select>` 外观；所有控件键盘可操作。
- 保留现有 12 套 skin + 亮/暗；每套逐页验证；布局型 skin 允许作用域规则，但新页面在所有 skin 下不得横向溢出。
- 正文最小 12px，提示最小 13px；长帮助默认折叠。
- 1440/1024/390 逐页无横向溢出；深链接、前进/后退可用；未知 hash 回退概览。
- `nonebot/web/dist` 与 `contract.json` 提交入库；CI 必须验证构建后无 diff。
- 生产环境不依赖 Node；Node 只用于开发/CI。
- 现有 `nonebot/dashboard.html` 在 T1 不删除；未迁移页面走 `/legacy#<hash>`。
- 不复制参考产品代码/资源；不删除或弱化 `test_dashboard_layout.py` 的门禁语义，只把它迁移到新契约。

## Review Focus

1. **构建物一致性**：改源码未重建 `dist`、`contract.json` 未更新、hash 文件名不匹配。期望：CI `git diff --exit-code` 失败；`/assets/*` 返回 404 而不是旧缓存。
2. **旧链接与 12 套主题**：`/#persona` 直达、localStorage 里旧 skin、服务器旧预设。期望：12 个 skin 名称继续有效，切换不白屏、不横向溢出，背景上传/圆角不丢。
3. **接口失败**：`/api/overview` 的 bot/today/server 任一区失败。期望：该区显示“暂不可用”，其他区仍渲染；不出现伪造的 0/曲线。
4. **自绘控件键盘/焦点**：Tab 进入、方向键选择、Esc 关闭、焦点回退、遮罩后不可聚焦。期望：组件测试 + Playwright 键盘路径全绿。
5. **legacy 泄漏**：T1 结束后仍有入口把用户送到旧页面且没有提示。期望：契约标记 `legacy`；侧栏显示“旧版”标记；发布门禁检查 legacy 数量。

## File Map（T1 结束后）

```text
nonebot/web/
  package.json / package-lock.json / vite.config.ts / tsconfig*.json / index.html
  contract.json                      # 生成的导航/路由契约，提交
  dist/                             # 构建产物，提交
  scripts/
    emit-contract.mjs               # navigation.json + pages.json -> contract.json
    write-build.mjs                 # dist/build.json
  src/
    main.ts / App.vue
    navigation.json / pages.json / navigation.ts
    router/index.ts / router/legacy-hash.ts
    api/client.ts / api/types.ts / api/session.ts
    stores/session.ts / stores/theme.ts
    design/tokens.css / design/typography.css / design/skins/{default,macos,neumorphism,ghibli,watercolor,photo,korean,shader,holy,scandi,liquid,academia}.css / design/skins/index.ts
    components/ui/{AppButton,AppField,AppSwitch,Listbox,Combobox,Dialog,Drawer,ToastHost,Dropzone,ContextMenu,AppTable,EmptyState,StatusDot}.vue
    components/shell/{Sidebar,NavGroup,PageHeader,CommandPalette,ThemePicker,Footer}.vue
    components/onboarding/BasicsGuide.vue
    composables/{useToast,useConfirm,useFocusTrap,useOverview,usePolling}.ts
    layouts/AppShell.vue
    pages/auth/{LoginPage,SetupPasswordPage}.vue
    pages/overview/{OverviewPage,BotTodayPanel,ServerMonitorPanel}.vue
    pages/bot/{BotInfoPage,PersonaPage,ModelPrefPage,MasterPage,SuperusersPage,TokensPage}.vue
    pages/tools/GeneratePage.vue
    pages/dev/ComponentGallery.vue
  tests/unit/*.spec.ts
  e2e/*.spec.ts
  playwright.config.ts
nonebot/
  overview_service.py               # 新增
  dashboard.py                      # 托管 SPA、/api/meta、/api/overview
  tests/test_dashboard_web.py       # 新增
  tests/test_dashboard_layout.py    # 改为契约测试
  tests/test_overview_service.py    # 新增
docs/
  agents/dashboard-layout.md        # 更新为 v2 契约
  agents/dashboard-parity.md        # 新增迁移清单
.github/workflows/web.yml           # 新增前端/契约 CI
```

## Interfaces（跨任务）

- `navigation.json`：`{version:1, groups:[{id,label,collapsed?,items:[{id,label,icon,route,status:'v2'|'legacy'|'new',legacyHash?,keywords:[]}]}]}`。
- `pages.json`：`{routeId: {page, path, title, nav:'primary'|'secondary'}}`；只列 v2 页面；一级入口引用这里的 primary route。
- `contract.json`：`{version:1, groups, routes:[{id,path,title,page?,status,legacyHash?,nav:'primary'|'secondary'}]}`；一级导航与 `nav:'primary'` 路由双射；二级路由必须有父入口；路径唯一。
- `GET /`：返回 `dist/index.html`，`Cache-Control: no-store`；构建缺失返回 503。
- `GET /legacy`：返回旧 `dashboard.html`，`no-store`；Task 11 注入“旧版页面”提示。
- `GET /api/meta`：`{version, package_version, build:{commit,built_at}, features:{assistant:false,files:false,image_gen:false,tts:false}}`；公开、无密钥。
- `GET /api/overview?days=1`：鉴权后返回 `{generated_at, bot, today, recent, server, errors}`；每个分区带 `ok/error`。
- `api<T>(path, init?, fetchImpl = fetch)`：同源 cookie；写请求自动带 `X-CSRF-Token`；401 跳登录；`{detail}` 转 `ApiError`。
- `PageHeader`：页面唯一 `<h1>`；props `{title, eyebrow?, description?}`。
- `ListboxOption`：`{value:string,label:string,description?:string,disabled?:boolean}`。

---

### Task 1: 构建链、静态托管、`/api/meta`

**Files:**
- Create: `nonebot/web/package.json`、`nonebot/web/package-lock.json`、`nonebot/web/vite.config.ts`、`nonebot/web/tsconfig.json`、`nonebot/web/tsconfig.node.json`、`nonebot/web/index.html`、`nonebot/web/src/main.ts`、`nonebot/web/src/App.vue`、`nonebot/web/src/env.d.ts`、`nonebot/web/scripts/write-build.mjs`
- Modify: `nonebot/dashboard.py`、`.gitignore`、`nonebot/tests/test_dashboard.py`（如断言旧 `/` 内容）
- Create: `nonebot/tests/test_dashboard_web.py`、`.github/workflows/web.yml`

**Interfaces:**
- Produces: `WEB_DIR`、`LEGACY_HTML`、`/`、`/legacy`、`/api/meta`、`/assets/*`。
- Consumes: `app_version.VERSION`、`app_version.PACKAGE_VERSION`。

- [ ] **Step 1: 写失败测试**

`nonebot/tests/test_dashboard_web.py`：

```python
import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import dashboard as d


def test_index_serves_built_spa_or_503(tmp_path):
    with patch.object(d, 'WEB_DIR', tmp_path):
        with TestClient(d.app) as client:
            missing = client.get('/')
            assert missing.status_code == 503
            (tmp_path / 'index.html').write_text('<!doctype html><div id="app"></div>', encoding='utf-8')
            ok = client.get('/')
            assert ok.status_code == 200
            assert ok.headers['cache-control'] == 'no-store'
            assert '<div id="app">' in ok.text


def test_meta_is_public_and_has_no_secret(tmp_path):
    (tmp_path / 'build.json').write_text('{"commit":"abc123","built_at":"2026-12-10T00:00:00Z"}', encoding='utf-8')
    with patch.object(d, 'WEB_DIR', tmp_path):
        with TestClient(d.app) as client:
            body = client.get('/api/meta').json()
    assert body['version']
    assert body['build']['commit'] == 'abc123'
    text = json.dumps(body).lower()
    assert 'api_key' not in text and 'password' not in text and 'cookie' not in text


def test_legacy_serves_old_dashboard(tmp_path):
    html = tmp_path / 'dashboard.html'
    html.write_text('<!doctype html><html><body><main>old</main></body></html>', encoding='utf-8')
    with patch.object(d, 'LEGACY_HTML', html):
        with TestClient(d.app) as client:
            response = client.get('/legacy')
    assert response.status_code == 200
    assert '<main>old</main>' in response.text
```

- [ ] **Step 2: 运行确认失败**

Run: `cd nonebot && python -m pytest tests/test_dashboard_web.py -q`
Expected: FAIL/ERROR，`dashboard` 没有 `WEB_DIR` 或 `/legacy` 返回 404。

- [ ] **Step 3: 实现构建链**

`package.json` 脚本固定为：

```json
{
  "scripts": {
    "dev": "vite",
    "build": "vue-tsc -b && vite build && node scripts/write-build.mjs",
    "typecheck": "vue-tsc --noEmit",
    "test:unit": "vitest run",
    "test:e2e": "playwright test",
    "contract": "node scripts/emit-contract.mjs"
  }
}
```

依赖：`vue`、`vue-router`、`pinia`；开发依赖：`vite`、`@vitejs/plugin-vue`、`typescript`、`vue-tsc`、`vitest`、`@vue/test-utils`、`jsdom`、`@playwright/test`、`@types/node`。版本用当前稳定版并由 `package-lock.json` 锁定。

`vite.config.ts`：Vue 插件；`base:'/'`；`build.outDir:'dist'`；`assetsDir:'assets'`；`build.manifest:true`；`server.proxy` 把 `/api` 转发到 `http://127.0.0.1:8092`。

`dashboard.py` 增加：

```python
WEB_DIR = ROOT / 'web' / 'dist'
LEGACY_HTML = ROOT / 'dashboard.html'

@app.get('/', response_class=HTMLResponse)
def index():
    target = WEB_DIR / 'index.html'
    try:
        return HTMLResponse(target.read_text(encoding='utf-8'), headers={'Cache-Control': 'no-store'})
    except OSError:
        raise HTTPException(503, '前端尚未构建，请先运行 npm run build')

@app.get('/legacy', response_class=HTMLResponse)
def legacy_index():
    try:
        html = LEGACY_HTML.read_text(encoding='utf-8').replace('{{APP_VERSION}}', app_version.VERSION)
    except OSError:
        raise HTTPException(503, '旧版页面文件不存在')
    return HTMLResponse(html, headers={'Cache-Control': 'no-store'})

@app.get('/api/meta')
def meta():
    build = {}
    try:
        build = json.loads((WEB_DIR / 'build.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        pass
    return {'version': app_version.VERSION, 'package_version': app_version.PACKAGE_VERSION,
            'build': build, 'features': {'assistant': False, 'files': False, 'image_gen': False, 'tts': False}}
```

静态资源用 `from fastapi.staticfiles import StaticFiles`，`StaticFiles(directory=WEB_DIR / 'assets', check_dir=False)` 挂到 `/assets`；加中间件对 `/assets/` 的 200 响应设置 `Cache-Control: public, max-age=31536000, immutable`。缺目录时 `/assets/x` 返回 404，不抛异常。

`write-build.mjs` 读取 `GITHUB_SHA` 或 `git rev-parse --short HEAD`，写 `dist/build.json`。

`.gitignore` 增加：

```gitignore
# 面板 v2 构建产物必须入库，供 git pull 部署直接使用
!/nonebot/web/dist/
!/nonebot/web/contract.json
```

- [ ] **Step 4: 加 CI**

`.github/workflows/web.yml`：

- `web` job：Node 22；`npm ci`；`npm run typecheck`；`npm run test:unit`；`npm run build`；`git diff --exit-code -- nonebot/web/dist`。契约脚本与 `contract.json` 的新鲜度检查在 Task 5 加入。
- `e2e` job：Node 22；`npx playwright install --with-deps chromium`；`npm run test:e2e`（mock API，见 Task 12）。
- 契约测试的独立 Python job 在 Task 5 改造 `test_dashboard_layout.py` 后再加，避免中间提交因旧测试依赖 `dashboard.html` 而失败。

- [ ] **Step 5: 运行通过**

Run:
```bash
cd nonebot/web && npm install && npm run build
cd .. && python -m pytest tests/test_dashboard_web.py -q
```
Expected: 构建产出 `dist/index.html`、`dist/assets/*`；3 个测试 PASS。

- [ ] **Step 6: 提交**

```bash
git add nonebot/web nonebot/dashboard.py nonebot/tests/test_dashboard_web.py .github/workflows/web.yml .gitignore
git commit -m "feat(panel): serve built Vue SPA with meta and legacy routes"
```

---

### Task 2: 设计 token、12 套 skin 兼容、主题存储

**Files:**
- Create: `nonebot/web/src/design/tokens.css`、`typography.css`、`design/skins/{default,macos,neumorphism,ghibli,watercolor,photo,korean,shader,holy,scandi,liquid,academia}.css`、`design/skins/index.ts`、`src/design/theme-contract.json`、`src/stores/theme.ts`、`src/components/shell/ThemePicker.vue`
- Test: `nonebot/web/tests/unit/theme.spec.ts`

**Interfaces:**
- Produces: `ThemeId = 'default' | 'macos' | 'neumorphism' | 'ghibli' | 'watercolor' | 'photo' | 'korean' | 'shader' | 'holy' | 'scandi' | 'liquid' | 'academia'`；`Mode = 'light' | 'dark' | 'system'`；`SKINS` 列表；`applyTheme({theme, mode})`；`migrateLegacyTheme(raw): {theme, mode}`。
- Token 契约：`theme-contract.json` 列出必填变量；每套 skin 文件必须包含 `[data-skin="<id>"]` 和 `[data-skin="<id>"][data-theme="dark"]` 两块，并定义全部变量。
- 兼容：旧 key `qqbot.dashboard.appearance.v1` 的 `skin` 名称原样保留；未知 skin 回退 `default`；`mode` 保留；背景/圆角/上传字段原样保留。
- 布局型 skin 允许作用域内的布局/滤镜规则，但选择器必须包含 `[data-skin="<id>"]`，不得修改全局 shell 骨架。

- [ ] **Step 1: 写失败测试**

```ts
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { SKINS, migrateLegacyTheme } from '../../src/stores/theme'

const skins = ['default','macos','neumorphism','ghibli','watercolor','photo','korean','shader','holy','scandi','liquid','academia'] as const

describe('theme contract', () => {
  it('has all 12 skins with required tokens in light and dark', () => {
    const required = JSON.parse(readFileSync('src/design/theme-contract.json', 'utf8')) as string[]
    expect(SKINS.map((skin) => skin.id)).toEqual([...skins])
    for (const skin of skins) {
      const css = readFileSync(`src/design/skins/${skin}.css`, 'utf8')
      expect(css, `${skin} missing data-skin selector`).toContain(`[data-skin="${skin}"]`)
      expect(css, `${skin} missing dark selector`).toContain(`[data-skin="${skin}"][data-theme="dark"]`)
      for (const token of required) {
        expect(css, `${skin} missing ${token}`).toContain(`${token}:`)
      }
    }
  })

  it('keeps legacy skin identity and mode', () => {
    expect(migrateLegacyTheme({skin: 'holy', mode: 'dark'})).toEqual({theme: 'holy', mode: 'dark'})
    expect(migrateLegacyTheme({skin: 'liquid', mode: 'light'})).toEqual({theme: 'liquid', mode: 'light'})
    expect(migrateLegacyTheme({skin: 'unknown-theme'}).theme).toBe('default')
    expect(migrateLegacyTheme({skin: 'unknown-theme', mode: 'dark'})).toEqual({theme: 'default', mode: 'dark'})
    expect(migrateLegacyTheme(null)).toEqual({theme: 'default', mode: 'system'})
  })

  it('keeps body and hint text at or above the minimum sizes', () => {
    const css = readFileSync('src/design/typography.css', 'utf8')
    expect(css).toContain('font-size: 15px')
    expect(css).toContain('.text-hint')
    expect(css).toContain('font-size: 13px')
    expect(css).not.toMatch(/font-size:\s*(?:[0-9]|1[01])px/)
  })
})
```

- [ ] **Step 2: 运行确认失败**

Run: `cd nonebot/web && npm run test:unit -- theme.spec`
Expected: FAIL，模块/文件不存在。

- [ ] **Step 3: 实现**

- `tokens.css` 定义基础颜色和字号、间距、圆角、控件高度、动效时长；`skins/*.css` 定义各 skin 的颜色/阴影/背景/滤镜，以及作用域内的布局规则。
- `typography.css`：`body` 15px；`.text-small` 12px；`.text-hint` 13px；`.prose` 最大行宽 72ch。
- `skins/index.ts` 导出 `SKINS`（12 个 `{id,label}`）和 `SKIN_IDS`；`theme.ts`：
  ```ts
  export type ThemeId = (typeof SKIN_IDS)[number]
  export type Mode = 'light' | 'dark' | 'system'
  export const SKINS: ReadonlyArray<{id: ThemeId; label: string}>
  export function migrateLegacyTheme(raw: unknown): { theme: ThemeId; mode: Mode }
  export function applyTheme(state: { theme: ThemeId; mode: Mode }): void
  ```
  `applyTheme` 设置 `document.documentElement.dataset.theme`（解析 system 后为 light/dark）与 `dataset.skin`，并写 `localStorage['dashboard.theme.v2']`。
- 从 `nonebot/dashboard.html` 的现有 skin 规则迁移样式：保留 `[data-skin]` 选择器，改写旧 `.card`/`.sidebar` 选择器到新 shell 类名；布局型 skin 的规则必须带 `[data-skin="<id>"]` 前缀。不要删除原文件，T4 删 legacy 时再清理。
- 读取旧 key `qqbot.dashboard.appearance.v1` 只在没有新 key 时执行；迁移后写新 key，不删除旧 key（回滚用）。旧值里 `skin`/`mode` 交给 `migrateLegacyTheme`，背景/上传/圆角字段原样保留到新状态。
- `ThemePicker.vue`：12 个主题卡片（可搜索/分组）+ 亮/暗/系统三态；键盘可选；使用 `Listbox` 或原生 radio 外观自绘（Task 3 后替换）。

- [ ] **Step 4: 运行通过**

Run: `cd nonebot/web && npm run test:unit -- theme.spec`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add nonebot/web/src/design nonebot/web/src/stores/theme.ts nonebot/web/src/components/shell/ThemePicker.vue nonebot/web/tests/unit/theme.spec.ts
git commit -m "feat(panel): add token base and all twelve skin styles"
```

---

### Task 3: 自绘控件 A（Listbox、Combobox、Dialog、Drawer、Toast）

**Files:**
- Create: `src/components/ui/Listbox.vue`、`Combobox.vue`、`Dialog.vue`、`Drawer.vue`、`ToastHost.vue`
- Create: `src/composables/useToast.ts`、`useConfirm.ts`、`useFocusTrap.ts`
- Test: `tests/unit/listbox.spec.ts`、`combobox.spec.ts`、`dialog.spec.ts`、`drawer.spec.ts`、`toast.spec.ts`

**Interfaces:**
- `Listbox` props `{modelValue: string, options: ListboxOption[], label: string, disabled?: boolean}`；emit `update:modelValue`；根 `role="listbox"`，选项 `role="option"`，`aria-activedescendant` 指向当前项。
- `Combobox` props `{modelValue: string, options: ListboxOption[], label: string, placeholder?: string, allowCustom?: boolean}`；emit `update:modelValue`、`search`；输入框 `role="combobox"`、`aria-expanded`、`aria-controls`。
- `Dialog` props `{open: boolean, title: string, description?: string}`；emit `close`；`role="dialog"`、`aria-modal="true"`；打开时焦点进入第一个可聚焦元素，Esc/遮罩关闭，关闭后焦点回到触发元素。
- `Drawer` props `{open: boolean, side: 'left' | 'right'}`；行为同 Dialog；打开时 `body` 滚动锁定。
- `useToast()` → `{toasts, push(message, tone?)}`；`ToastHost` 用 `role="status"`，错误用 `role="alert"`。
- `useConfirm()` → `{confirm(options: {title, message, confirmText?, danger?}): Promise<boolean>}`；内部使用 `Dialog`。

- [ ] **Step 1: 写失败测试**

```ts
it('Listbox moves the active option with ArrowDown and selects with Enter', async () => {
  const wrapper = mount(Listbox, {
    props: { modelValue: 'a', label: '模型', options: [
      {value: 'a', label: 'A'}, {value: 'b', label: 'B'}, {value: 'c', label: 'C'},
    ]},
  })
  await wrapper.trigger('keydown', {key: 'ArrowDown'})
  expect(wrapper.attributes('aria-activedescendant')).toContain('b')
  await wrapper.trigger('keydown', {key: 'Enter'})
  expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['b'])
})

it('Dialog traps focus and restores it on close', async () => {
  const opener = document.createElement('button')
  document.body.append(opener)
  opener.focus()
  const wrapper = mount(Dialog, {attachTo: document.body, props: {open: true, title: '确认'}})
  expect(document.activeElement).not.toBe(opener)
  await wrapper.trigger('keydown', {key: 'Escape'})
  expect(wrapper.emitted('close')).toHaveLength(1)
  wrapper.unmount()
  expect(document.activeElement).toBe(opener)
})
```

- [ ] **Step 2: 运行确认失败**

Run: `cd nonebot/web && npm run test:unit -- listbox dialog`
Expected: FAIL，组件不存在。

- [ ] **Step 3: 实现**

- 所有组件 `defineOptions({inheritAttrs:false})`，根元素绑定 `$attrs`；ID 用 `useId()` 生成，避免重复。
- `useFocusTrap(containerRef, active)`：记录触发元素；`Tab/Shift+Tab` 循环；Esc 回调；卸载时恢复。
- `Listbox` 支持 Home/End、首字母 typeahead、`disabled` 跳过；点击选项更新。
- `Combobox` 输入过滤；`ArrowDown` 打开并高亮；`Enter` 选中；`Escape` 关闭；`allowCustom` 时失焦保留输入。
- `ToastHost` 自动 4 秒消失；同一消息去重；最多 3 条。
- `useConfirm` 必须返回 Promise，调用方 `if (!(await confirm({...}))) return`；禁止直接调用 `window.confirm`。

- [ ] **Step 4: 运行通过**

Run: `cd nonebot/web && npm run test:unit -- listbox combobox dialog drawer toast`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add nonebot/web/src/components/ui nonebot/web/src/composables nonebot/web/tests/unit
git commit -m "feat(panel): add accessible listbox, combobox, dialog, drawer, toast"
```

---

### Task 4: 自绘控件 B（Dropzone、ContextMenu、Button、Field、Switch、Table）

**Files:**
- Create: `src/components/ui/Dropzone.vue`、`ContextMenu.vue`、`AppButton.vue`、`AppField.vue`、`AppSwitch.vue`、`AppTable.vue`、`EmptyState.vue`、`StatusDot.vue`、`SectionCard.vue`、`src/pages/dev/ComponentGallery.vue`
- Test: `tests/unit/dropzone.spec.ts`、`context-menu.spec.ts`、`form-controls.spec.ts`

**Interfaces:**
- `Dropzone` props `{accept: string, maxSize: number, multiple?: boolean}`；emit `files: File[]`；原生 `<input type="file">` 视觉隐藏但仍可被键盘触发（`label` + `sr-only`），拖拽区域 `role="button"`、`tabindex="0"`。
- `ContextMenu` props `{items: Array<{id,label,disabled?,danger?}>}`；暴露 `openAt(x:number,y:number)`；`Shift+F10`/ContextMenu 键打开；方向键移动；Esc 关闭并回焦。
- `AppButton` props `{variant?: 'primary'|'secondary'|'danger'|'ghost', size?: 'sm'|'md'}`；原生 `button`。
- `AppField` props `{label: string, hint?: string, error?: string, id: string}`；自动 `aria-describedby`。
- `AppSwitch` props `{modelValue: boolean, label: string}`；`role="switch"`、`aria-checked`。
- `AppTable` props `{columns: Array<{key,label,align?}>, rows: Array<Record<string, unknown>>}`；空状态插槽。
- `SectionCard` props `{title: string, description?: string, icon?: string}`；统一 card-head（图标、标题、说明、右侧 actions 插槽）；正文 slot；标题固定 `h2`。

- [ ] **Step 1: 写失败测试**

```ts
it('Dropzone emits selected files and rejects oversize', async () => {
  const wrapper = mount(Dropzone, {props: {accept: 'image/*', maxSize: 10}})
  const input = wrapper.get('input[type=file]')
  const ok = new File(['x'], 'ok.png', {type: 'image/png'})
  Object.defineProperty(input.element, 'files', {value: [ok]})
  await input.trigger('change')
  expect(wrapper.emitted('files')?.[0]?.[0]).toEqual([ok])
})

it('ContextMenu opens with keyboard and closes on Escape', async () => {
  const wrapper = mount(ContextMenu, {attachTo: document.body, props: {items: [{id: 'edit', label: '编辑'}]}})
  await wrapper.trigger('keydown', {key: 'F10', shiftKey: true})
  expect(document.querySelector('[role=menu]')).not.toBeNull()
  await wrapper.trigger('keydown', {key: 'Escape'})
  expect(document.querySelector('[role=menu]')).toBeNull()
})
```

- [ ] **Step 2: 运行确认失败**

Run: `cd nonebot/web && npm run test:unit -- dropzone context-menu form-controls`
Expected: FAIL。

- [ ] **Step 3: 实现**

- Dropzone 校验 `accept` 与 `maxSize`，失败通过 `useToast` 显示具体原因；不把文件内容转 base64（由调用方上传）。
- ContextMenu 定位在视口内翻转；点击外部关闭；菜单项 `role="menuitem"`。
- 所有控件使用 token；`prefers-reduced-motion` 时关闭过渡。
- `ComponentGallery.vue` 在 dev 路由 `/dev/components` 展示全部控件状态（默认/禁用/错误/深色/窄屏），不进入主导航；用于 issue 01 的组件 gallery 验收。

- [ ] **Step 4: 运行通过**

Run: `cd nonebot/web && npm run test:unit -- dropzone context-menu form-controls`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add nonebot/web/src/components/ui nonebot/web/tests/unit
git commit -m "feat(panel): add dropzone, context menu, and form primitives"
```

---

### Task 5: 导航 manifest、路由、契约测试

**Files:**
- Create: `nonebot/web/src/navigation.json`、`pages.json`、`navigation.ts`、`router/index.ts`、`router/legacy-hash.ts`、`scripts/emit-contract.mjs`、`contract.json`
- Modify: `nonebot/tests/test_dashboard_layout.py`、`docs/agents/dashboard-layout.md`
- Test: `nonebot/tests/test_dashboard_layout.py`

**Interfaces:**
- `navigation.json` 使用总体方案第 5.2 节的 7 组 12 入口；T1 中 `overview`、`bot.info`、`tools.generate` 是 `v2`，其余标 `legacy` 并带 `legacyHash`。Bot 入口的 `route` 指向 `bot.info`；`bot.persona` 等作为 `nav:'secondary'` 子路由。
- `pages.json` T1 只列：`overview`、`bot.info`、`bot.persona`、`bot.model`、`bot.master`、`bot.superusers`、`bot.tokens`、`tools.generate`；每项含 `page/path/title/nav`，`bot.info` 为 primary，其余 Bot 子页为 secondary，`tools.generate` 为 primary。
- `navigation.json` 的“工具”入口 `route` 指向 `tools.generate`；`tools.plugins` 作为 legacy 子入口。
- `emit-contract.mjs`：校验每个 nav item 的 `route` 在 `pages.json` 或 `legacyHash`；每个 page 文件存在；路径唯一；合并 `pages.json` 的 primary/secondary 与 legacy 项，写出排序稳定的 `contract.json`。
- `legacy-hash.ts`：`normalizeLegacyHash(hash: string): string`，把 `#persona` → `#/bot/persona` 等；未知值返回 `#/overview`。

- [ ] **Step 1: 写失败测试**

`nonebot/tests/test_dashboard_layout.py` 改为纯文件测试：

```python
import json
import os
import re
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[1] / 'web'
SRC = WEB / 'src'
CONTRACT = WEB / 'contract.json'


def test_contract_exists_and_is_consistent():
    data = json.loads(CONTRACT.read_text(encoding='utf-8'))
    routes = {route['id']: route for route in data['routes']}
    nav_ids = [item['route'] for group in data['groups'] for item in group['items']]
    primary = [route['id'] for route in data['routes'] if route['nav'] == 'primary']
    assert len(nav_ids) == len(set(nav_ids))
    assert sorted(nav_ids) == sorted(primary)
    for route in routes.values():
        assert route['path'].startswith('/')
        if route.get('page'):
            assert (SRC / route['page']).is_file(), route
        else:
            assert route.get('legacyHash', '').startswith('#'), route


def test_no_native_dialogs_or_selects_in_v2_sources():
    allowed = {SRC / 'composables' / 'useConfirm.ts'}
    offenders = []
    for path in SRC.rglob('*'):
        if path.suffix not in {'.vue', '.ts'} or path in allowed:
            continue
        text = path.read_text(encoding='utf-8')
        if re.search(r'(?<![.\w])(?:window\.)?(?:confirm|prompt|alert)\s*\(', text):
            offenders.append((path, 'native dialog'))
        if '<select' in text:
            offenders.append((path, 'native select'))
    assert offenders == []


def test_all_twelve_skins_have_token_entries():
    required = json.loads((SRC / 'design' / 'theme-contract.json').read_text(encoding='utf-8'))
    skins = ['default','macos','neumorphism','ghibli','watercolor','photo','korean','shader','holy','scandi','liquid','academia']
    for skin in skins:
        css = (SRC / 'design' / 'skins' / f'{skin}.css').read_text(encoding='utf-8')
        assert f'[data-skin="{skin}"]' in css
        assert f'[data-skin="{skin}"][data-theme="dark"]' in css
        for token in required:
            assert token in css, (skin, token)


def test_cutover_has_no_legacy_when_release_flag_is_set():
    if not os.environ.get('DASHBOARD_V2_CUTOVER'):
        pytest.skip('cutover is checked on the release branch')
    data = json.loads(CONTRACT.read_text(encoding='utf-8'))
    assert [r for r in data['routes'] if r['status'] == 'legacy'] == []
```

- [ ] **Step 2: 运行确认失败**

Run: `cd nonebot && python -m pytest tests/test_dashboard_layout.py -q`
Expected: FAIL，`contract.json` 不存在。

- [ ] **Step 3: 实现 manifest 与生成器**

`navigation.json` 结构示例：

```json
{
  "version": 1,
  "groups": [
    {"id": "workspace", "label": "工作台", "items": [
      {"id": "overview", "label": "概览", "icon": "grid", "route": "overview", "status": "v2", "keywords": ["首页", "概览"]},
      {"id": "assistant", "label": "助手", "icon": "spark", "route": "assistant", "status": "legacy", "legacyHash": "#assistant", "keywords": ["任务", "队列"]}
    ]}
  ]
}
```

T1 的 12 个入口按总体方案第 5.2 节；未迁移的写 `legacy` + `legacyHash`。

`router/index.ts` 从 `pages.json` 生成路由：

```ts
const pages = import.meta.glob('../pages/**/*.vue')
export const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    {path: '/', redirect: '/overview'},
    ...routeDefs.map((route) => ({path: route.path, name: route.id, component: pages[route.page]})),
    {path: '/:pathMatch(.*)*', redirect: '/overview'},
  ],
})
```

`emit-contract.mjs` 不 import TS，只读两个 JSON；生成前跑存在性校验；`JSON.stringify(data, null, 2) + '\n'`。

- [ ] **Step 4: 更新布局契约文档**

`docs/agents/dashboard-layout.md` 增加 v2 章节：`AppShell` 骨架（`sidebar` → `workspace` → `PageHeader` → `router-view` → `footer`）、7 组/12 入口、唯一 `h1`、移动端 800px 抽屉、命令面板、旧 hash 归一化、legacy 规则；保留旧章节直到 T4 删除。

同时在 `.github/workflows/web.yml` 增加 `contract` job：Python 3.12；`pip install pytest`；`cd nonebot && python -m pytest tests/test_dashboard_layout.py -q`。该 job 不安装 NoneBot/MuiceBot，因为契约测试只读 JSON/源码。

- [ ] **Step 5: 运行通过**

Run:
```bash
cd nonebot/web && npm run contract
cd .. && python -m pytest tests/test_dashboard_layout.py -q
```
Expected: `contract.json` 生成；4 个测试 PASS（cutover 用例 skip）。

- [ ] **Step 6: 提交**

```bash
git add nonebot/web/src/navigation.json nonebot/web/src/pages.json nonebot/web/src/router nonebot/web/scripts/emit-contract.mjs nonebot/web/contract.json nonebot/tests/test_dashboard_layout.py docs/agents/dashboard-layout.md
git commit -m "feat(panel): add navigation contract and hash route compatibility"
```

---

### Task 6: 外壳、侧栏、命令面板、移动端

**Files:**
- Create: `src/layouts/AppShell.vue`、`src/components/shell/Sidebar.vue`、`NavGroup.vue`、`PageHeader.vue`、`CommandPalette.vue`、`Footer.vue`
- Create: `src/composables/useRecent.ts`
- Modify: `src/App.vue`、`src/main.ts`
- Test: `tests/unit/shell.spec.ts`、`tests/unit/command-palette.spec.ts`

**Interfaces:**
- `AppShell`：`<a class="skip-link" href="#main">跳到主要内容</a>`；`Sidebar` 读取 `contract.json`；`router-view` 外包 `<main id="main">`。
- 侧栏折叠状态持久化 `localStorage['dashboard.nav.collapsed']`；分组按钮 `aria-expanded`。
- `CommandPalette`：`Ctrl/Cmd+K` 打开；输入过滤 `label + keywords`；`ArrowUp/Down` 选择；`Enter` 跳转；`Escape` 关闭；最近 5 条 + 收藏项优先，分别持久化 `localStorage['dashboard.nav.recent']` / `['dashboard.nav.favorites']`。
- 侧栏每个入口可星标收藏；收藏项在命令面板置顶，不改变分组顺序。
- 移动端 `<800px`：侧栏变 `Drawer`；`#navToggle` 打开；遮罩/Esc/导航点击关闭；焦点回到按钮。
- `PageHeader`：唯一 `h1`；eyebrow 随页面；描述可选。

- [ ] **Step 1: 写失败测试**

```ts
it('command palette filters and navigates with keyboard', async () => {
  const push = vi.spyOn(router, 'push').mockResolvedValue(undefined)
  const wrapper = mount(CommandPalette, {props: {open: true}, global: {plugins: [router]}})
  await wrapper.get('input').setValue('模型')
  await wrapper.get('input').trigger('keydown', {key: 'ArrowDown'})
  await wrapper.get('input').trigger('keydown', {key: 'Enter'})
  expect(push).toHaveBeenCalledWith('/bot/model')
})

it('sidebar groups expose aria-expanded and persist collapse', async () => {
  const wrapper = mount(Sidebar, {props: {groups: contract.groups}})
  const button = wrapper.get('[data-group=content] button')
  expect(button.attributes('aria-expanded')).toBe('true')
  await button.trigger('click')
  expect(button.attributes('aria-expanded')).toBe('false')
  expect(localStorage.getItem('dashboard.nav.collapsed')).toContain('content')
})

it('starring an entry persists a favorite', async () => {
  const wrapper = mount(Sidebar, {props: {groups: contract.groups}})
  await wrapper.get('[data-route=overview] [data-test=favorite]').trigger('click')
  expect(localStorage.getItem('dashboard.nav.favorites')).toContain('overview')
})
```

- [ ] **Step 2: 运行确认失败**

Run: `cd nonebot/web && npm run test:unit -- shell command-palette`
Expected: FAIL。

- [ ] **Step 3: 实现**

- `AppShell` 使用 CSS grid：`sidebar 264px + workspace minmax(0, 1fr)`；工作区 `max-width: 1440px`；移动端单列。
- 侧栏底部：版本（`/api/meta`）、主题按钮、退出登录。
- `CommandPalette` 使用 `Teleport` 到 body；打开时锁定滚动；无结果空状态。
- 未迁移项渲染为 `<a href="/legacy#hash">`，带“旧版”徽标；v2 项用 `router-link`。
- 所有图标用内联 SVG 或文本符号，不引入图标库。

- [ ] **Step 4: 运行通过**

Run: `cd nonebot/web && npm run test:unit -- shell command-palette`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add nonebot/web/src/layouts nonebot/web/src/components/shell nonebot/web/src/composables/useRecent.ts nonebot/web/src/App.vue nonebot/web/src/main.ts nonebot/web/tests/unit
git commit -m "feat(panel): add app shell, collapsible nav, and command palette"
```

---

### Task 7: API client、登录、首次设置、Bot 引导

**Files:**
- Create: `src/api/client.ts`、`src/api/types.ts`、`src/api/session.ts`、`src/stores/session.ts`、`src/pages/auth/LoginPage.vue`、`SetupPasswordPage.vue`、`src/components/onboarding/BasicsGuide.vue`
- Modify: `src/router/index.ts`（守卫）
- Test: `tests/unit/api-client.spec.ts`、`tests/unit/auth.spec.ts`

**Interfaces:**
- `api<T>(path, init?, fetchImpl = fetch)`：`GET` 不带 CSRF；非 `GET` 从 session 取 `csrf` 并带 `X-CSRF-Token`；`credentials:'same-origin'`；非 2xx 解析 `{detail}` 抛 `ApiError`；401 调用 `onUnauthorized`。
- `useApi()` → `{get, post}`，内部调用 `api`；页面通过 `provide/inject` 使用，测试可注入 fetch mock。
- `session.load()` → `GET /api/session`；`login(password)` → `POST /api/login`；`setupPassword(password, confirm)` → `POST /api/setup-password`；`logout()`。
- 守卫：未登录 → `/login`；`must_change` → `/setup`；`onboarding.basics_done === false` → 引导条（不阻塞页面）。
- 引导：5 步（基本信息/人格模板/模型设置/主人识别/超级管理员），调 `POST /api/onboarding` 保存 `basics_step`/`basics_done`。

- [ ] **Step 1: 写失败测试**

```ts
it('adds CSRF header on POST and surfaces detail', async () => {
  session.csrf = 'csrf-token'
  const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({detail: '群号无效'}), {status: 400}))
  await expect(api('/api/topic', {method: 'POST', body: {group: 'x'}}, fetchMock)).rejects.toMatchObject({
    status: 400, message: '群号无效',
  })
  expect(fetchMock).toHaveBeenCalledWith('/api/topic', expect.objectContaining({
    method: 'POST',
    credentials: 'same-origin',
    headers: expect.objectContaining({'X-CSRF-Token': 'csrf-token'}),
  }))
})

it('redirects to login on 401', async () => {
  const onUnauthorized = vi.fn()
  setUnauthorizedHandler(onUnauthorized)
  const fetchMock = vi.fn().mockResolvedValue(new Response('', {status: 401}))
  await expect(api('/api/state', {}, fetchMock)).rejects.toMatchObject({status: 401})
  expect(onUnauthorized).toHaveBeenCalled()
})
```

- [ ] **Step 2: 运行确认失败**

Run: `cd nonebot/web && npm run test:unit -- api-client auth`
Expected: FAIL。

- [ ] **Step 3: 实现**

- `client.ts` 不直接 import router（避免循环）；`setUnauthorizedHandler(fn)` 由 `main.ts` 注入。
- 请求体 JSON 序列化；`Content-Type: application/json`；GET 不设置。
- `LoginPage`：密码框、错误内联、提交中禁用；不读取/存储密码。
- `SetupPasswordPage`：12–256 位、两次一致、不能与原密码相同；错误映射 400。
- `BasicsGuide`：只在 `basics_done === false` 显示；步骤完成/跳过后调 `/api/onboarding`；不阻塞侧栏导航；移动端底部固定。
- 所有提示用 `ToastHost`，确认用 `useConfirm`。

- [ ] **Step 4: 运行通过**

Run: `cd nonebot/web && npm run test:unit -- api-client auth`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add nonebot/web/src/api nonebot/web/src/stores/session.ts nonebot/web/src/pages/auth nonebot/web/src/components/onboarding nonebot/web/src/router nonebot/web/tests/unit
git commit -m "feat(panel): add CSRF-aware API client and auth flow"
```

---

### Task 8: 概览聚合 API

**Files:**
- Create: `nonebot/overview_service.py`、`nonebot/tests/test_overview_service.py`
- Modify: `nonebot/dashboard.py`（`GET /api/overview`）
- Test: `nonebot/tests/test_overview_service.py`、`nonebot/tests/test_dashboard.py`（鉴权）

**Interfaces:**
- `snapshot(*, root: Path = ROOT, now: float | None = None, bot: dict | None = None, server: dict | None = None) -> dict`：同步、只读、无网络。
- 返回：

```json
{
  "generated_at": 1760000000,
  "cache_ttl": 5,
  "bot": {"ok": true, "connected": true, "pid": 123, "uptime": 3600, "version": "V0.1.0-RC1", "started_at": 0},
  "today": {"ok": true, "error": null, "messages": 12, "replies": 10, "tokens": 3456, "tasks_pending": null, "tasks_running": null, "subscriptions_due": null, "alerts": 1},
  "recent": [{"at": 0, "kind": "status", "title": "CPU 告警", "detail": "90%", "href": "#/status"}],
  "server": {"ok": true, "enabled": true, "cpu": 12.3, "memory": 55.0, "disk": 61.0, "load": "0.4 / 8 核", "uptime": 3600, "temp": null},
  "errors": []
}
```

- 数据源：`bot_monitor.status()`（由路由传入）、`gate_logic.load_state(root/'data'/'gate.json')`、`root/'data'/'db.sqlite3'` 的 `muicebot_msg`（时间格式 `%Y.%m.%d %H:%M:%S`）、`token_logic.TokenLedger(root/'data'/'token-usage.json').summary(1)`、`status_live.panel_snapshot()`（由路由传入）、`log_viewer`/parser events 的最近事件。
- 失败：分区 `ok:false` + 稳定 `error` 码（`db_unavailable`、`token_unavailable`、`status_disabled`、`monitor_unavailable`）；`errors` 汇总；不回传异常文本。
- 缓存：模块级 5 秒 TTL；测试可用 `now` 控制。

- [ ] **Step 1: 写失败测试**

```python
import json
import sqlite3
import time
from pathlib import Path

import overview_service


def _seed(root: Path, today: str):
    data = root / 'data'
    data.mkdir(parents=True)
    con = sqlite3.connect(data / 'db.sqlite3')
    con.execute('CREATE TABLE muicebot_msg (id INTEGER PRIMARY KEY, time TEXT, userid TEXT, groupid TEXT, message TEXT, respond TEXT, history INTEGER, resources TEXT, usage INTEGER, profile TEXT)')
    con.execute('INSERT INTO muicebot_msg (time,userid,groupid,message,respond,history,resources,usage,profile) VALUES (?,?,?,?,?,?,?,?,?)',
                (today, '1', '-1', 'hi', 'hello', 1, '[]', 10, '_default'))
    con.commit(); con.close()
    (data / 'gate.json').write_text('{"day":"%s","counts":{"g|1":2}}' % time.strftime('%Y-%m-%d'), encoding='utf-8')


def test_snapshot_reads_today_and_degrades_without_db(tmp_path):
    today = time.strftime('%Y.%m.%d %H:%M:%S')
    _seed(tmp_path, today)
    snap = overview_service.snapshot(root=tmp_path, now=time.time(), bot={'connected': True, 'pid': 1}, server={'enabled': True})
    assert snap['today']['messages'] == 1
    assert snap['today']['replies'] == 1
    assert snap['today']['tokens'] is None  # 账本缺失 -> null，不伪造 0
    assert 'token_unavailable' in snap['errors']

    empty = tmp_path / 'empty'
    snap2 = overview_service.snapshot(root=empty, now=time.time())
    assert snap2['today']['ok'] is False
    assert snap2['today']['error'] == 'db_unavailable'
    assert snap2['server']['ok'] is False


def test_snapshot_never_returns_secrets(tmp_path):
    snap = overview_service.snapshot(root=tmp_path, now=time.time())
    text = json.dumps(snap).lower()
    assert 'api_key' not in text and 'cookie' not in text and 'password' not in text
```

- [ ] **Step 2: 运行确认失败**

Run: `cd nonebot && python -m pytest tests/test_overview_service.py -q`
Expected: FAIL，模块不存在。

- [ ] **Step 3: 实现**

- `snapshot` 不调用 `bot_monitor`/`panel_snapshot`；由路由传入，便于测试。
- 打开 SQLite 用 `file:...?mode=ro` + `uri=True`；只读查询当天；缺表/缺库捕获 `sqlite3.Error/OSError`。
- `tokens`：账本文件不存在时返回 `null` + `token_unavailable`，不要用 0 冒充。
- 路由把 `status['bot']` 映射为 `connected/pid/uptime/started_at/version`，必须剔除 `start_token`；任何响应不得出现密钥。
- 时间解析：`datetime.strptime(value, '%Y.%m.%d %H:%M:%S')`；与本地日期比较。
- 最近事件最多 8 条：状态异常、解析错误、更新失败；`href` 指向新路由；不含消息正文。
- `dashboard.py` 路由：

```python
@app.get('/api/overview')
async def overview(req: Request):
    authorized(req)
    bot = await monitor.status()
    server = await asyncio.to_thread(status_live.panel_snapshot)
    return overview_service.snapshot(root=ROOT, bot=bot, server=server)
```

- 5 秒缓存键包含 `bot`/`server` 的可用性？缓存只缓存文件部分；路由每次实时取 bot/server。`snapshot` 内部缓存文件聚合，测试用 `now`。

- [ ] **Step 4: 运行通过**

Run: `cd nonebot && python -m pytest tests/test_overview_service.py tests/test_dashboard_web.py -q`
Expected: PASS；`test_dashboard.py` 中新增鉴权用例也 PASS。

- [ ] **Step 5: 提交**

```bash
git add nonebot/overview_service.py nonebot/tests/test_overview_service.py nonebot/dashboard.py nonebot/tests/test_dashboard.py
git commit -m "feat(dashboard): add read-only overview aggregation API"
```

---

### Task 9: 概览双区 UI

**Files:**
- Create: `src/pages/overview/OverviewPage.vue`、`BotTodayPanel.vue`、`ServerMonitorPanel.vue`、`src/composables/useOverview.ts`、`src/composables/usePolling.ts`
- Test: `tests/unit/overview.spec.ts`

**Interfaces:**
- `useOverview()` → `{data, loading, error, refresh, stop}`；调用 `/api/overview?days=1`；页面可见时才轮询（10 秒）；请求未完成不叠加；卸载/隐藏时取消。
- `BotTodayPanel`：连接状态、运行时长、今日消息/回复/Token、任务（T3 前 `—`）、订阅到期（T4 前 `—`）、告警、最近动作；每个值缺失显示 `—`，不显示 0。
- `ServerMonitorPanel`：CPU/内存/磁盘/负载/运行时长/温度；分区 `ok:false` 显示“暂不可用”与重试；状态总开关关闭显示“已关闭”与入口。
- 两区独立渲染；顶部不合并错误。

- [ ] **Step 1: 写失败测试**

```ts
it('renders placeholders instead of fake zeros when a section fails', async () => {
  const wrapper = mount(OverviewPage, {global: {plugins: [testPinia, router]}})
  await flushPromises()
  expect(wrapper.get('[data-test=bot-today]').text()).toContain('—')
  expect(wrapper.get('[data-test=server-monitor]').text()).toContain('暂不可用')
})

it('stops polling when hidden and resumes when visible', async () => {
  vi.useFakeTimers()
  const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('{}', {status: 200}))
  const {start, stop} = usePolling(fetchMock, 10000)
  start()
  Object.defineProperty(document, 'visibilityState', {configurable: true, value: 'hidden'})
  document.dispatchEvent(new Event('visibilitychange'))
  vi.advanceTimersByTime(30000)
  expect(fetchMock).not.toHaveBeenCalled()
  Object.defineProperty(document, 'visibilityState', {configurable: true, value: 'visible'})
  document.dispatchEvent(new Event('visibilitychange'))
  vi.advanceTimersByTime(10000)
  expect(fetchMock).toHaveBeenCalled()
  stop()
})
```

- [ ] **Step 2: 运行确认失败**

Run: `cd nonebot/web && npm run test:unit -- overview`
Expected: FAIL。

- [ ] **Step 3: 实现**

- 页面结构：`PageHeader` + `section[data-test=bot-today]` + `section[data-test=server-monitor]`；异常抽屉用 `Drawer`。
- KPI 卡使用 token；窄屏 2 列，390 单列；不得横向溢出。
- 图表用内联 SVG（无图表库）；无历史数据时显示空状态，不画伪曲线。
- 轮询失败保留上次数据并标记“最后更新/已过期”，不闪空。

- [ ] **Step 4: 运行通过**

Run: `cd nonebot/web && npm run test:unit -- overview`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add nonebot/web/src/pages/overview nonebot/web/src/composables/useOverview.ts nonebot/web/src/composables/usePolling.ts nonebot/web/tests/unit/overview.spec.ts
git commit -m "feat(panel): add dual-zone overview with degradation"
```

---

### Task 9B: 生成入口占位（P0-3 入口）

**Files:**
- Create: `src/pages/tools/GeneratePage.vue`
- Modify: `src/navigation.json`（“工具”入口指向 `tools.generate`）、`src/pages.json`（注册 `tools.generate`）
- Test: `tests/unit/generate.spec.ts`、`e2e/generate.spec.ts`

**Interfaces:**
- `GeneratePage` 两个 tab：图片、语音；每个 tab 显示 provider 状态、成本/限流提示、提交按钮。
- `/api/meta.features.image_gen === false` 或 `tts === false` 时显示“后端模型未装配”，按钮 `disabled`，不返回假结果。
- T1 不实现真实生成 API；只保留入口与禁用态；T4 接 `/api/generate/image`、`/api/generate/tts`。

- [ ] **Step 1: 写失败测试**

```ts
it('disables generation when provider is not configured', async () => {
  const wrapper = mount(GeneratePage, {global: {provide: {meta: {features: {image_gen: false, tts: false}}}}})
  expect(wrapper.get('button[data-test=generate-image]').attributes('disabled')).toBeDefined()
  expect(wrapper.text()).toContain('后端模型未装配')
})
```

- [ ] **Step 2: 运行确认失败**

Run: `cd nonebot/web && npm run test:unit -- generate`
Expected: FAIL。

- [ ] **Step 3: 实现**

- 页面使用 `PageHeader`；两个 tab 用自绘 tablist（方向键切换）；禁用原因可读。
- `features` 从 `/api/meta` 读取；未知/缺字段按 `false` 处理（宁可不显示可用）。
- 移动端单列；不出现“即将上线”以外的假进度。

- [ ] **Step 4: 运行通过**

Run: `cd nonebot/web && npm run test:unit -- generate`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add nonebot/web/src/pages/tools/GeneratePage.vue nonebot/web/src/navigation.json nonebot/web/src/pages.json nonebot/web/tests/unit/generate.spec.ts
git commit -m "feat(panel): add disabled generation entry placeholder"
```

---

### Task 10: Bot 基本设置 6 页迁移

**Files:**
- Create: `src/pages/bot/{BotInfoPage,PersonaPage,ModelPrefPage,MasterPage,SuperusersPage,TokensPage}.vue`
- Create: `src/components/forms/{FormActions,InlineError,SecretInput}.vue`
- Test: `tests/unit/bot-pages.spec.ts`

**Interfaces:**
- 复用现有 API：`/api/bot-name`、`/api/persona`、`/api/persona/current`、`/api/model-pref`、`/api/model-pref/provider`、`/api/model-pref/upstream`、`/api/model/chat`、`/api/master-aware`、`/api/superusers`、`/api/token`。
- 每个页面：`PageHeader` + 表单；保存中禁用；成功 `toast`；失败内联 + `toast`；危险动作走 `useConfirm`。
- 密钥输入只写不读；GET 只显示“已配置/未配置”；不把 Key 放进响应式调试输出。

- [ ] **Step 1: 写失败测试**

```ts
it('BotInfoPage saves trimmed name and shows source', async () => {
  const api = {
    get: vi.fn().mockResolvedValue({name: '达妮娅', source: 'default'}),
    post: vi.fn().mockResolvedValue({name: '泡泡机', source: 'file'}),
  }
  const wrapper = mount(BotInfoPage, {global: {provide: {api}}})
  await flushPromises()
  await wrapper.get('input[name=botName]').setValue('  泡泡机  ')
  await wrapper.get('form').trigger('submit')
  expect(api.post).toHaveBeenLastCalledWith('/api/bot-name', {name: '泡泡机'})
  expect(wrapper.text()).toContain('面板设置')
})
```

- [ ] **Step 2: 运行确认失败**

Run: `cd nonebot/web && npm run test:unit -- bot-pages`
Expected: FAIL。

- [ ] **Step 3: 实现**

- 人格页：加载预设、显示当前生效/默认条目、正文编辑（128 KiB、UTF-8、Jinja2 语法错误由后端返回）、未保存离开确认。
- 模型页：提供商 base URL/Key、获取上游模型、首选/次选、重启提示；Key 留空保持。
- 主人/超管：QQ 号校验；移除到空名单需二次确认；回退 `.env` 需二次确认。
- Token 页：区间选择、模型排名、清空统计需二次确认。
- 默认简单模式：常用设置直出；高级/危险项折叠（`details` 或自绘 accordion）；常用任务 ≤3 个字段、≤2 次点击完成。
- 引导条与页面步骤同步；不阻塞导航。

- [ ] **Step 4: 运行通过**

Run: `cd nonebot/web && npm run test:unit -- bot-pages`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add nonebot/web/src/pages/bot nonebot/web/src/components/forms nonebot/web/tests/unit/bot-pages.spec.ts
git commit -m "feat(panel): migrate bot settings pages to Vue"
```

---

### Task 11: Legacy 桥、迁移清单、发布门禁

**Files:**
- Modify: `nonebot/dashboard.py`（`/legacy` banner）、`src/components/shell/Sidebar.vue`（legacy 标记）
- Create: `docs/agents/dashboard-parity.md`
- Test: `nonebot/tests/test_dashboard_web.py`、`nonebot/tests/test_dashboard_layout.py`

**Interfaces:**
- 侧栏对 `status: 'legacy'` 的入口渲染 `<a href="/legacy#hash">`，带“旧版”徽标；v2 入口用 `router-link`。
- `/legacy` 注入横幅；横幅含“返回新版”。
- `dashboard-parity.md` 表：入口、旧 hash、v2 路由、状态、负责列车、验证宽度；每次迁移更新。

- [ ] **Step 1: 写失败测试**

```python
def test_legacy_banner_links_back(tmp_path):
    html = tmp_path / 'dashboard.html'
    html.write_text('<html><body>old</body></html>', encoding='utf-8')
    with patch.object(d, 'LEGACY_HTML', html):
        with TestClient(d.app) as client:
            text = client.get('/legacy').text
    assert '旧版页面' in text and '返回新版' in text and 'href="/"' in text
```

- [ ] **Step 2: 运行确认失败**

Run: `cd nonebot && python -m pytest tests/test_dashboard_web.py -q`
Expected: FAIL，banner 文案/链接不存在。

- [ ] **Step 3: 实现**

- 横幅样式内联，固定顶部，不遮挡旧页面导航；窄屏不横向溢出。
- 迁移清单从 `contract.json` 生成初稿；人工补充验证宽度/负责人。
- 发布门禁：`DASHBOARD_V2_CUTOVER=1` 时契约测试禁止 legacy；CI 在 T4 的 release 分支设置该变量。

- [ ] **Step 4: 运行通过**

Run: `cd nonebot && python -m pytest tests/test_dashboard_web.py tests/test_dashboard_layout.py -q`
Expected: PASS。

- [ ] **Step 5: 提交**

```bash
git add nonebot/dashboard.py nonebot/web/src/components/shell/Sidebar.vue docs/agents/dashboard-parity.md nonebot/tests
git commit -m "feat(panel): add legacy bridge and migration gate"
```

---

### Task 12: Playwright 矩阵、文档、PR 验收

**Files:**
- Create: `nonebot/web/playwright.config.ts`、`nonebot/web/e2e/support/mock-api.ts`、`e2e/{shell,overview,bot,legacy}.spec.ts`
- Modify: `docs/OPERATIONS.md`、`CHANGELOG.md`
- Test: 全部命令

**Interfaces:**
- `mock-api.ts` 提供 `/api/session`、`/api/meta`、`/api/overview`、Bot 设置接口的稳定 fixture；支持按用例覆盖错误。
- Playwright 项目：`desktop-1440`、`tablet-1024`、`mobile-390`；`baseURL` 指向本地静态服务器（`npm run build` 后 `vite preview`）。
- 每个一级页面：可见 `h1` 唯一；`document.documentElement.scrollWidth <= window.innerWidth`；无 console error。

- [ ] **Step 1: 写失败测试**

```ts
for (const path of ['/overview', '/bot/info', '/bot/persona', '/bot/model', '/bot/master', '/bot/superusers', '/bot/tokens']) {
  test(`${path} has one h1 and no horizontal overflow`, async ({page}) => {
    await page.goto(`/#${path}`)
    await expect(page.locator('h1')).toHaveCount(1)
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    expect(overflow).toBeLessThanOrEqual(0)
  })
}

test('legacy link keeps old hash and shows banner', async ({page}) => {
  await page.goto('/#/overview')
  await page.getByRole('link', {name: /天气助手/}).click()
  await expect(page).toHaveURL(/\/legacy#weather/)
  await expect(page.getByText('旧版页面')).toBeVisible()
})
```

- [ ] **Step 2: 运行确认失败**

Run: `cd nonebot/web && npm run test:e2e`
Expected: FAIL，配置/页面不存在。

- [ ] **Step 3: 实现测试与文档**

- `playwright.config.ts`：3 个项目、`webServer` 用 `npm run preview -- --port 4173`；`use.baseURL='http://127.0.0.1:4173'`。
- 键盘用例：Tab 到侧栏、Enter 打开页面、Ctrl/Cmd+K 打开命令面板、Esc 关闭、焦点回退。
- 主题用例：12 套 × 亮/暗切换后无 console error、无横向溢出；布局型 skin 下概览和 Bot 设置仍可用。
- `docs/OPERATIONS.md` 增加“面板 v2 开发/构建/测试”小节；`CHANGELOG.md` 的 `[未发布] / 新增` 写用户可见变化。
- PR 描述包含：变更、验证命令与结果、未验证项、legacy 清单。

- [ ] **Step 4: 运行全部通过**

Run:
```bash
cd nonebot/web && npm ci && npm run typecheck && npm run test:unit && npm run build && npm run contract
cd .. && python -m pytest tests/test_dashboard_web.py tests/test_dashboard_layout.py tests/test_overview_service.py -q
cd web && npm run test:e2e
```
Expected: 全绿；`git diff --exit-code -- nonebot/web/dist nonebot/web/contract.json` 无输出。

- [ ] **Step 5: 提交**

```bash
git add nonebot/web/playwright.config.ts nonebot/web/e2e nonebot/web/package.json nonebot/web/package-lock.json docs/OPERATIONS.md CHANGELOG.md
git commit -m "test(panel): add Playwright matrix and v2 documentation"
```

---

## Self-Review

- **Spec coverage：** 01 覆盖构建链/组件/主题/gallery；02 覆盖 7 组导航、概览双区、页面骨架、legacy、Playwright。T1 不交付 03–13 的能力，页面入口保留并标 legacy。
- **Step scan：** 每个任务先写失败测试、再实现、再跑通过、再提交；没有“TBD/适当处理”式步骤。UI 任务同时有组件测试与 Playwright。
- **Type consistency：** `ThemeId`/`Mode`、`ListboxOption`、`api<T>`、`snapshot` 返回结构在任务间一致；`overview` 的 `today` 字段在 T3/T4 扩展时只追加。
- **Review Focus：** 构建漂移、旧主题、局部失败、键盘焦点、legacy 泄漏五项都有对应测试/门禁。
- **Proportion：** 本计划只覆盖 T1（01/02），其余子 issue 在总体方案中按列车拆开，不写成 31 份代码誊本。

## 验收清单（T1 退出）

- [ ] `/` 返回构建后的 SPA，`/legacy` 返回旧页面并带返回链接。
- [ ] 现有 12 套 skin × 亮/暗可切换；旧 skin/预设继续有效；背景上传/圆角不丢。
- [ ] 7 组 12 入口可导航；命令面板 Ctrl/Cmd+K 可用；移动端抽屉可用。
- [ ] 概览双区渲染；任一接口失败时该区降级，另一区正常。
- [ ] 组件 gallery `/dev/components` 可访问；生成入口占位显示“后端模型未装配”且按钮禁用。
- [ ] Bot 基本设置 6 页无原生弹窗；保存/错误/二次确认可用。
- [ ] `npm run build` 后 `dist`/`contract.json` 无 diff；契约测试、组件测试、Playwright 全绿。
- [ ] `docs/agents/dashboard-layout.md`、`docs/agents/dashboard-parity.md`、`docs/OPERATIONS.md`、`CHANGELOG.md` 已更新。
- [ ] PR 附验证命令与结果、未验证项、legacy 清单；未合并前不删除旧页面。
