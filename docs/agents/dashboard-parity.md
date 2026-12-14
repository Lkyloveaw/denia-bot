# 面板 v2 迁移清单

状态：T4（2026-12-14）完成。14 个旧 hash 全部归一化到 v2；`nonebot/dashboard.html` 与 `/legacy` FastAPI 路由已删除，契约中不再有 `status: legacy` 入口。

| 入口 | 旧 hash | v2 路由 | 状态 | 验证宽度 |
| --- | --- | --- | --- | --- |
| 概览 | `#overview` | `/#/overview` | v2 | 1440/1024/390 |
| 助手 | 新 | `/#/assistant` | v2 | 1440/1024/390 |
| 对话与记忆 | `#memory`、`#group` | `/#/memory`、`/#/topics` | v2 | 1440/1024/390 |
| Bot 设置 | `#bot-info`、`#persona`、`#model-pref`、`#master`、`#superusers`、`#tokens` | `/#/bot/*` | v2 | 1440/1024/390 |
| 订阅 | `#weather`、`#game-events`、`#epic`、`#bilibili`、`#disaster` | `/#/subscriptions`、`/#/subscriptions/game`、`/#/subscriptions/manage` | v2 | 1440/1024/390 |
| 时间线 | 新 | `/#/timeline` | v2 | 1440/1024/390 |
| 表情包 | `#memes` | `/#/memes` | v2 | 1440/1024/390 |
| 工具与插件 | `#plugins` | `/#/tools/generate`、`/#/tools/plugins` | v2 | 1440/1024/390 |
| 解析与登录 | `#parser` | `/#/parsers`、`/#/parsers/settings` | v2 | 1440/1024/390 |
| 运行状态 | `#status`、`#monitor` | `/#/status` | v2 | 1440/1024/390 |
| 日志与更新 | `#events` | `/#/logs` | v2 | 1440/1024/390 |
| 知识与渲染 | `#renderer`、`#embedding` | `/#/tools/services` | v2 | 1440/1024/390 |
| 安全与外观 | `#account` | `/#/settings` | v2 | 1440/1024/390 |

归一化映射：

- `#bilibili`、`#weather`、`#epic`、`#disaster` → `/#/subscriptions`
- `#game-events` → `/#/subscriptions/game`
- `#memes`、`#memory`、`#parser`、`#plugins`、`#renderer`、`#embedding`、`#monitor` → 对应 v2 功能
- `#group` → `/#/topics`；`#account` → `/#/settings`
- 其他 `#/<path>` 原样进入 SPA；未知 hash 回退 `/#/overview`

## 迁移完成标准

- 契约中 `status: legacy` 为 0，`navigation.json` 全部为 `v2`。
- 每个入口的 v2 页面有 Playwright 1440/1024/390 用例。
- `nonebot/dashboard.html` 与 `/legacy` 路由已删除。
- `docs/agents/dashboard-layout.md` 只保留 v2 契约。
