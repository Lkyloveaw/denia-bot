# 面板 v2 迁移清单

状态：T1（2026-12-10）建立。`status: legacy` 的入口仍走 `/legacy#<hash>`；全部迁移后设置 `DASHBOARD_V2_CUTOVER=1`，契约测试会禁止残留 legacy。

| 入口 | 旧 hash | v2 路由 | 状态 | 负责列车 | 验证宽度 |
| --- | --- | --- | --- | --- | --- |
| 概览 | `#overview` | `/#/overview` | v2 | T1 | 1440/1024/390 |
| 助手 | 新 | `/#/assistant` | 占位（T3） | T3 | 1440/1024/390 |
| 对话与记忆 | `#memory`、`#group` | `/#/memory`、`/#/topics` | v2 | T2/T3 | 1440/1024/390 |
| Bot 设置 | `#bot-info`、`#persona`、`#model-pref`、`#master`、`#superusers`、`#tokens` | `/#/bot/*` | v2 | T1 | 1440/1024/390 |
| 订阅 | `#weather`、`#game-events`、`#epic`、`#bilibili`、`#disaster` | `/legacy#weather` | legacy | T4 | 1440/1024/390（旧页） |
| 时间线 | 新 | `/#/timeline` | 占位（T4） | T4 | 1440/1024/390 |
| 表情包 | `#memes` | `/legacy#memes` | legacy | T3 | 1440/1024/390（旧页） |
| 工具与插件 | `#plugins` | `/#/tools/generate` + `/#/tools/plugins` + `/legacy#plugins` | 生成占位（T1）；插件参数 v2（T2）；启用/停用 switches legacy | T2/T4 | 1440/1024/390 |
| 解析与登录 | `#parser` | `/legacy#parser` | legacy | T4 | 1440/1024/390（旧页） |
| 运行状态 | `#status`、`#monitor` | `/#/status` | v2（T2）；`#monitor` 更新 UI 仍 legacy | T2 | 1440/1024/390 |
| 日志与更新 | `#events` | `/#/logs` | v2（T2） | T2 | 1440/1024/390 |
| 安全与外观 | `#account` | `/#/settings` | v2 | T1/T2 | 1440/1024/390 |

`#group` → `/#/topics`、`#account` → `/#/settings` 已切到 v2。其余 12 个旧 hash（`#bilibili`、`#disaster`、`#embedding`、`#epic`、`#game-events`、`#memes`、`#memory`、`#monitor`、`#parser`、`#plugins`、`#renderer`、`#weather`）仍由 `/legacy` 提供；`nonebot/dashboard.html` 保留到这些入口全部迁移完成。

## 迁移完成标准

- 契约中 `status: legacy` 为 0。
- 每个入口的 v2 页面有 Playwright 1440/1024/390 用例。
- 旧页面 `nonebot/dashboard.html` 与 `/legacy` 路由删除。
- `docs/agents/dashboard-layout.md` 删除旧单文件章节。
