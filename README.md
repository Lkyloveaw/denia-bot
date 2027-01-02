# denia-bot

**可自托管的 QQ 机器人：人格聊天、群聊工具和订阅推送。**

[核心能力](#核心能力) · [Linux 快速开始](#快速开始linux-服务器) · [Windows 本机开发](#windows-本机开发) · [运维手册](docs/OPERATIONS.md) · [版本发布](https://github.com/Lkyloveaw/denia-bot/releases)

## 项目简介

Denia Bot 面向希望自行管理机器人的 QQ 群管理员和个人部署者。接入 OneBot v11 协议端与自己的模型服务后，可以在群聊和私聊使用人格聊天，在 Web 管理面板调整人格与功能配置，并为不同会话设置活动提醒、B 站动态和服务器告警的接收目标。

机器人基于 NoneBot2 和 MuiceBot，QQ 协议端与模型服务需独立配置；知识库检索、游戏账号查询和 Playwright 图片渲染可按需部署。

> 当前版本标识为 **V0.1.0-RC1**（`0.1.0rc1`）。本页描述当前源码，功能不一定都包含在已发布的源码包中；部署前请核对目标版本和 [更新记录](CHANGELOG.md)。账号、密钥及本地数据的保存与备份见 [数据与安全](#数据与安全)。

## 核心能力

| 功能 | 说明 |
| --- | --- |
| 人格聊天 | MuiceBot 对接模型；支持模型首选和故障切换、图片理解、按会话隔离及群聊限流。 |
| 群聊工具 | 默认只回应 @ 机器人的群消息，每人每群按日限制回话次数，超限完全静默；主人可私聊「限流」调整。群话题统计按群开关，只记关键词和发言次数，不记录消息原文。 |
| 表情包 | 管理面板上传、分类、一键导入 `nonebot/data/stickers`、自动打标签/权重及设置会话范围，由聊天模型按场景选择发送。 |
| 知识库与记忆 | 可选 RAG 检索注入和长期记忆；RAG 只走 SiliconFlow `BAAI/bge-m3`，需要单独配置 API Key 和云端索引。 |
| 链接解析 | 解析受支持平台的链接，发送预览卡片和原始媒体；平台和网络状态会影响结果。 |
| 天气和灾害预警 | 天气查询及定时推送；灾害 V1 覆盖 Jian 气象、海啸和 Wolfx 地震，EQSC／台风不在当前验收范围。 |
| 游戏活动 | 管理不同游戏和区服的活动订阅、查询与到期提醒；初始无订阅，支持按会话限制。 |
| 游戏账号查询 | 可选：接入 gsuid_core 服务（127.0.0.1:8765），提供鸣潮、终末地的账号查询与签到，需按 `gsuid/README.md` 单独安装并启动。 |
| Epic 喜加一 | 查询免费游戏及配置换期推送；主动查询限主人、群主或群管理员，未授权时静默。 |
| 服务器状态 | 状态卡、Proxmox VE 集群状态卡、资源及服务告警、日报和周报；面板同时显示 CPU 核心、主机、系统与依赖版本。 |
| 运行日志 | 按来源、级别和关键词筛选运行日志/解析事件，支持暂停、复制、下载和 WebUI 模型对话测试。 |
| B站动态订阅 | 主人按会话订阅 UP 主动态，机器人以卡片推送（视频动态带封面）；管理面板展示各会话订阅与投递状态，并可增删接收目标。 |
| bot基本信息 | 在管理面板设置状态卡、日报、集群卡、灾害卡和指令菜单的显示名，保存后立即生效。 |
| 插件管理 | 首次登录管理面板会先引导完成 Bot 基本设置，再通过引导选择可选插件；插件引导的「完成并重启bot」会保存开关并重启机器人，「稍后设置」只保存，之后可手动重启。之后也可在面板中调整。核心插件（含 QQ 超级管理员和主人识别）不可关闭；禁用的插件在机器人下次启动时不再加载。切换 gsuid 时，面板会尝试启停已识别的 gsuid_core 服务，不会联动共享的 RAG 或 Playwright 服务。 |
| 管理面板 | 管理超级管理员、功能配置、推送目标、图片渲染服务和运行状态。 |

默认命令前缀为 `.`，发送 `.help` 查看当前加载插件的命令。群聊查询通常需要 @ 机器人；各功能的权限、会话范围和配置以帮助菜单及对应文档为准。未知命令和无权限命令按静默策略处理。

## 解析器登录方式

链接解析默认使用 Cookie 登录态；扫码只用于已接入的面板/机器人流程。认证优先级为 **扫码 > Cookie > OAuth（仅限已接入官方 API 数据路径的平台）**。OAuth token 不能替代 Cookie：当前解析器消费的是 Cookie 文件或请求头；B 站官方 OAuth 面向企业开放平台，需要企业资质、备案 ICP 与审核，返回开放 API token 而非网页 `SESSDATA`，因此 B 站不接 OAuth。

| 平台 | 扫码 | Cookie | OAuth |
| --- | --- | --- | --- |
| B 站 | 面板二维码；私聊 `.blogin`（仅超级管理员） | 面板粘贴 Cookie / 导入 `cookies.txt` | 不适用；继续扫码/Cookie |
| 小红书 | 面板二维码（无头浏览器） | 面板粘贴 Cookie / 导入 `cookies.txt` | 未接入 |
| 抖音 | — | 导入 `cookies.txt` | 未接入 |
| 快手 | — | 导入 `cookies.txt` | 未接入 |
| QQ 空间 | — | 导入 `cookies.txt`；也可使用 SnowLuma 登录态 | 未接入 |
| 微信视频号 | — | 导入 `cookies.txt` | 未接入 |
| 微博 | — | 导入 `cookies.txt` | 未接入 |
| 小黑盒 | — | 导入 `cookies.txt` | 未接入 |
| 知乎 | — | 导入 `cookies.txt` | 未接入 |
| TikTok | — | 导入 `cookies.txt` | 未接入 |
| YouTube | — | 导入 `cookies.txt` | 未接入；未来仅可作为独立官方 API 能力 |
| Instagram | — | 导入 `cookies.txt` | 未接入 |
| Twitter / X | — | 导入 `cookies.txt` | 未接入 |
| A 站 | — | 导入 `cookies.txt` | 未接入 |
| 网易云 | — | 导入 `cookies.txt` | 未接入 |
| NGA | — | 导入 `cookies.txt` | 未接入 |
| CPP 无差别同人站 | — | 导入 `cookies.txt` | 未接入 |
| Metube | — | — | 无需登录；使用上游服务配置 |

`cookies.txt` 必须是浏览器导出的 Netscape 格式，最大 32 KiB；面板按域名识别平台，识别不明确时需手动选择。扫码或 Cookie 写入后解析器会按文件 mtime 热加载，无需重启机器人。未配置登录态时，平台仍可能解析公开内容，但会员/高画质/受限内容可能不可用。

## 架构

```text
QQ 协议端 ── OneBot v11 反向 WebSocket ──> NoneBot2 + MuiceBot
                                                  ├── 模型服务 / 网关
                                                  ├── 可选 RAG 检索服务
                                                  ├── gsuid_core（可选，8765）
                                                  ├── 游戏与公共数据接口
                                                  └── 图片渲染服务

管理面板 ──> 本地配置和状态文件 ──> 机器人进程
```

机器人、协议端、面板、RAG 和渲染器各自运行。生产环境应限制监听地址，并保护配置、数据库、账号数据和日志。

## 自研插件

每个插件都是 **纯逻辑层 + 接线层** 两层：`xxx_logic.py` 不 import nonebot/muicebot，
所以 `tests/test_xxx_logic.py` 可以秒级跑完；`plugins/xxx.py` 只做 hook/rule 接线。

| 插件 | 解决什么 |
|---|---|
| `gate` | 群聊闸门：只回 @ 的、每人每群每天有回话上限，超了**完全静默**；主人私聊可用「限流 …」改上限 |
| `kb` | 知识库检索注入：只在判定相关时注入设定片段；检索服务挂了就当没命中，不影响聊天 |
| `memory` | 长期记忆：按用户维度的语义召回与持久化抽取（详见 `docs/research/mnemosyne-memory.md`） |
| `meme` | 自定义表情包：在面板管理分类和图片，聊天模型可按场景选择分类并发送。 |
| `model_pref` | 回话用哪个模型：首选 + 次选，首选这一回合没吐字则降级次选；也支持按上游真实模型名点名 |
| `reply_guard` | 去掉模型未加标签的自述计划，避免思考链进入聊天与历史 |
| `prompt_guard` | 群名片被当成话题、历史重复/串群 —— 在调模型之前把提示词洗干净 |
| `quote_fix` | QQ「回复」引用会崩在 `muicebot/onebot.py`（UniMessage 收到框架原生 MessageSegment），槽住整条消息不回 |
| `name_guard` | 「问这个人叫什么」时协议端 API 没有超时 → 整条消息永远挂着；这里加超时兜底 |
| `master_aware` | 根据 QQ 身份区分主人与其他人，说话口径不同 |
| `group_topics` | 按群开关的近期话题与发言人数统计，**不记录消息原文** |
| `time_context` | 提供北京时间和历史对话时间戳，并为可明确识别的相对时间问题提供计算结果 |
| `weather` | 天气查询 + 显式配置的定时推送 |
| `media_parser` | 多平台链接解析（在 AstrBot 原插件基础上适配到 NoneBot2） |
| `bilibili` | B站动态订阅：按会话订阅 UP 主动态并推送卡片（仅主人增删）、关键词搜索；逻辑在 `nonebot/bilibili/`，面板展示订阅与投递状态并可增删接收目标。详见 `docs/OPERATIONS.md` §8.10 |
| `ybbubble_ops` | `Ybbubble-Ops`：仅部署机配置的指定群可用的测试人员名单、账号封禁/解封/封禁列表与昵称搜索选择，以及 CrowdSec IP/CIDR 封禁/解封/列表查询（群成员可用，二次确认，展示 YBB 昵称并回退用户 ID，本地审计记录操作人 QQ id 与昵称） |
| `grafana_alert` | Grafana 告警轮询：后台轮询 Grafana Alertmanager 当前告警，推送到配置的 QQ 群，支持 4 小时重复提醒与恢复通知（详见 `docs/OPERATIONS.md` §8.13） |
| `crowdsec_report` | CrowdSec 每日新增封禁日报：后台拉取待发日报、分页推送到配置的 QQ 群，发送成功后幂等 ack，支持断点续发与去重（详见 `docs/OPERATIONS.md` §8.15） |

管理面板：`nonebot/dashboard.py`（FastAPI + 单页 HTML），提供群话题、天气推送、主人设置、B站动态接收目标等管理接口。
侧栏优先显示 Bot 基本设置、表情包、用户记忆、群聊话题和服务器状态。在「Bot 基本设置」内切换基本信息、人格模板、模型设置、主人识别、超级管理员和 Token 消耗；`/#persona` 等原有链接仍可直达，前进、后退不重新加载页面。首次启动完成管理员密码设置后，面板会自动进入「Bot 基本设置」并显示分步引导（第 1/5 步至第 5/5 步），用「上一步 / 下一步」依次完成 Bot 名称、人格模板、模型设置、主人识别和超级管理员。
「服务器状态」的检测总开关默认开启。关闭会暂停服务器资源采样、服务探测、告警、报表和手动检测，包括 QQ 状态查询；不会清除历史数据或子项设置。可在同一栏目重新开启，聊天和独立的「运行状态」检查不受影响。打开后上方显示主机、系统、CPU 核心、内存/SWAP、本机可执行文件与依赖版本，下面保留历史趋势、磁盘、进程、异常和状态卡配置。
另有 `bot_monitor.py` 做只读状态检查与串行重启。

表情包在管理面板的「表情包」中添加分类、填写使用场景并上传图片。支持 PNG、JPEG、GIF、WebP，单张不超过 5 MB；空图库不会影响聊天。也可以一键扫描 `nonebot/data/stickers`：按文件夹建立分类，自动生成角色、场景、风格和情绪标签，并按分组写入统一权重；重复图片会跳过，单张超过 5 MB 或格式不支持会列在错误摘要中。标签和权重可逐张修改，`Library.choose()` 会按权重和标签偏好选图。模型只在认为合适时选择分类；已有语义向量的图片可按对话匹配，其他情况按元数据权重随机选取。可关闭全部表情或按 `group:群号`、`private:QQ号` 禁用会话；设置与图片保存在 `nonebot/data/memes/library.sqlite3`，需随机器人数据一同备份。首次部署代码后需重启机器人及面板，之后图片与规则改动无需重启。

主人可私聊发送「开启表情包学习」，之后发来的图片会加入后台队列，使用视觉模型识别内容和使用场景，再通过向量服务建立索引并分类入库；发送「关闭表情包学习」停止接收新图，已接收任务继续处理。发送「表情包学习状态」查看进度，失败后可用「表情包学习重试」；确认不再需要失败图片时可发送「表情包学习清理失败 确认」。学习模式仅接受配置中的主人私聊，开启状态跨重启保留。QQ 商城表情依赖协议端提供可获取的图片；无法读取、超过 5 MB 或队列满时会提示。动态图的识别使用第一帧，保存和发送保留原图。视觉模型默认 `deepseek-v4.1-flash`，可通过 `.env` 的 `MEME_VISION_MODEL` 修改；使用当前聊天模型的网关，调用视觉和向量服务可能产生费用。发送表情时优先按当前对话与已学习图片的描述匹配，向量服务不可用时回退原有随机选图。

## 可选远程构建 `.build <branch> [protect]`

- `.build feature/demo`：默认无保护，沿用原执行器参数和文件名。
- `.build feature/demo protect`：显式请求基础保护联调版（自研前端混淆、Rust 去符号和路径重映射，不含商业加壳）。只有这个小写关键字有效，不输入方括号。拼写错误或多余参数会提示用法，不会退回普通构建。

在 `local/bot.env` 设置 `QQBOT_BUILD_RUNNER` 为本机受信任 Python 执行器的绝对路径，确保面板的「远程构建」插件已启用，重启机器人。在执行器写死的唯一群聊内发送 `.build feature/demo`。该群全员可用，私聊、其他群一律静默，超级管理员也不能绕过。**提交信息和仅含单个 EXE 的 ZIP 会发到该群**，仅在受控测试群启用，确保仓库所有可构建分支都来自可信提交者。

启动时机器人运行 `python -I <执行器.py> --allowed-group`，只接受成功返回的单个数字群号，未配置或读取失败时拒绝所有请求。构建时以参数数组执行 `python -I <执行器.py> <事件群号> <分支> <空临时目录>`，不经 shell。仅在请求保护时于临时目录参数后追加固定参数 `protect`。此时报告必须为 `target=windows-protected`、文件名必须为 `Ybbubble-MMDD-NNN-protect.exe`，否则不回传。两种模式共用每日编号。执行器须再次验证群号，限定仓库和目标，仅使用 `origin` 的 `refs/heads/<分支>` 最新提交，核对实际构建 SHA 并验证本次产物。执行器、工作目录及其配置不得由提交者控制。执行器需在临时目录写入 UTF-8 `result.json`（各字段均为字符串）：

- 成功：退出码 0，写入 `artifact.exe` 和报告，报告含 `filename`（`Ybbubble-MMDD-NNN.exe`，按北京时间每日从 001 递增）、`commit`（完整 Git SHA）、`subject`、`target`、`start time`、`end time`、`total time`。
- 失败：非零退出，报告写入可公开的 `error`，原始日志留在构建端。不要写入令牌、内部地址或本机路径。

受理后只给原消息贴表情，不发送开始通知。贴表情失败不影响构建。同一机器人进程一次只处理一项任务。Bot 校验 EXE 后将它单独压缩为同名 ZIP（如 `Ybbubble-1222-001-protect.zip`），包内保留原 EXE 文件名和字节，不包含报告或日志。打包失败不回退直传 EXE。上传使用 OneBot 的群文件接口，协议端运行在容器内时沿用链接解析的共享缓存映射。机器人用回执 `file_id`、ZIP 文件名和字节数回查 `get_group_root_files`，匹配后才显示「已回传」。仅构建包上传等待回执最多 10 分钟，不影响普通媒体。连接中断、缺少回执或未查到时提示「群文件未确认」，仅重试查询，不重复上传。渲染或图片发送失败时回退文字；临时文件在投递结束后清理。需要留档时由执行器另存。

### 可选：受信构建模式

仅在执行器支持登记协议时设置 `QQBOT_BUILD_DEV_BRANCH=feature/demo` 并重启。未配置保留上述兼容模式。配置后仅接受三段数字 Tag（正式版）和指定分支（测试版），两者均默认保护，末尾可显式写 `protect`；测试版分支还可写 `none` 取消保护（仅用于测试），Tag 不允许 `none`。

- `.build 1.0.0` 只从同名远端 Tag 构建 stable，不可另传版本。
- `.build feature/demo` 使用该分支最新提交中的版本；`.build feature/demo 1.0.1` 仍从相同分支构建 dev，只覆盖本次产物版本。版本为最多 64 个 ASCII 字符的 X.Y.Z，无前导零、前缀或后缀。
- `.build feature/demo none` / `.build feature/demo 1.0.1 none`：取消 protect 保护，仅用于测试。执行器末尾参数传 `none`（不是 `protect`）；不要求 `registration`，但仍校验 `target=windows-real`、`source=branch/feature/demo`、`channel`（若提供须为 `dev`）、合法 `version`、无 `-protect` 后缀的 `Ybbubble-MMDD-NNN.exe` 文件名以及非 symlink 的 MZ 产物。`.build 1.0.0 none` 会提示用法并被拒绝。
- `.build feature/demo protect` / `.build feature/demo 1.0.1 protect`：保持原保护构建行为，执行器末尾参数传 `protect`。

受信构建模式执行器参数为 `<群号> <来源> <临时目录> [仅 dev 的指定版本] protect`（`.build ... none` 时为 `none`）。保护模式执行器必须复核允许的远端引用和提交、完成保护和可信登记，失败时不得降级；成功报告还需以字符串返回 `source`（`tag/版本` 或 `branch/分支`）、`channel`（stable/dev）、`version`、`registration=verified`、`artifact_sha256` 及 `target`（windows-protected-prod / windows-protected-real）。Bot 核对上述字段、文件摘要和保护包文件名后才回传。`none` 模式不要求 `registration`/`artifact_sha256`，但仍须返回 `source=branch/<dev>`、`target=windows-real`、合法 `version` 与无 `-protect` 的 `Ybbubble-MMDD-NNN.exe`；Bot 核对 MZ 产物后才回传。

受信构建的每日编号仅用于执行器内部校验。群文件、包内 EXE 和结果卡片统一使用 `Ybbubble-<Stable|Dev>-<X.Y.Z>-x64` 命名（`none` 未保护测试包追加 `-unprotected`，卡片目标显示 `windows-real · 未保护（测试）`）。版本取自已核验的构建结果，重命名不改变 EXE 内容或登记摘要。

- 正式版：`Ybbubble-Stable-1.0.3-x64.zip`，内含 `Ybbubble-Stable-1.0.3-x64.exe`。
- 测试版（保护）：`Ybbubble-Dev-1.0.3-x64.zip`，内含 `Ybbubble-Dev-1.0.3-x64.exe`。
- 测试版（未保护，`.build ... none`）：`Ybbubble-Dev-1.0.3-x64-unprotected.zip`，内含 `Ybbubble-Dev-1.0.3-x64-unprotected.exe`。

## Ybbubble-Ops 运维插件（测试人员名单与账号封禁）

插件仅允许在 `QQBOT_OPS_ALLOWED_GROUP` 配置的单一 QQ 群中使用；私聊与其他群一律静默。`.ops dev`、`.ops ban` / `.ops unban` / `.ops ban list` 与 `.ops ipban` / `.ops ipunban` / `.ops ipban list` 命令该群所有普通成员（非匿名、非占位账号 `80000000`）均可使用，无超级管理员限制。

名单管理（群内可用）：

- `.ops dev list`（别名 `show` / `查看`）：只读查询当前名单与修订号。runner 返回 `dev_tester_profiles` 时每人一行显示 `YBB 昵称（用户 ID=xxx）`（`voice_name` 优先，空则 `character_name`，再空显示 `（无昵称）`；缺资料回退用户 ID）；旧 runner 无昵称资料时保持 `123、456` 兼容格式。
- `.ops dev add <用户 ID> <原因>`（别名 `grant` / `添加`）：先通过只读 runner `lookup` 查询昵称，预览显示 `用户 ID=xxx（昵称：...）`，不立即写入；lookup 失败、超时或旧 runner 不支持时仍以用户 ID 预览。
- `.ops dev add <昵称> <原因>`：按 YBBubble 昵称（`voice_name` / 角色名）搜索候选并回复编号列表；含空格昵称可用引号，如 `.ops dev add "昵称 带空格" 联调`。
- `.ops dev select <序号>`（别名 `pick` / `选择`）：由同一操作人在 60 秒内选择搜索结果中的候选，预览沿用候选昵称（无 `voice_name` 时回退角色名），随后进入 `.ops dev confirm` 确认流程。
- `.ops dev remove <用户 ID> <原因>`（别名 `revoke` / `移除`）：同新增，先只读 lookup 查询昵称再预览，不立即写入。
- `.ops dev confirm` / `.ops confirm`（别名 `确认`）：由同一操作人在 60 秒内确认后，调用受信任本地 runner 提交。超时或换人确认均不提交。成功、已被后续变更替代等结果会优先使用 runner 返回的 `target_profile`/`dev_tester_profiles` 展示 `昵称（用户 ID）`，缺昵称时回退用户 ID。

账号封禁（群成员可用，同样仅限该群）：

- `.ops ban <用户 ID> <原因> --days <1-3650>`：临时封禁；`--days` 与 `--permanent` 必须显式二选一，原因必填（去首尾空白后 1–500 字符，拒绝控制字符）。预览通过只读 `lookup` 显示目标昵称/ID（失败回退 ID）、原因与到期时间（同时标注 UTC 与本地时间）；60 秒内由同一操作人发送 `.ops confirm` 确认后才调用 runner，确认时复用预览时确定的 `expires_at` 与同一幂等键。
- `.ops ban <用户 ID> <原因> --permanent`：永久封禁，预览显示 `到期时间：永久`。
- `.ops ban <昵称> <原因> --days <1-3650>` / `--permanent`：按昵称模糊搜索（含空格昵称可用引号，如 `.ops ban "昵称 带空格" 刷屏 --days 7`）；纯数字目标按用户 ID 解析，非法纯数字直接拒绝而不会当作昵称搜索。搜索返回编号候选（昵称/角色名/用户 ID），同一操作人在 60 秒内发送 `.ops ban select <序号>`（兼容 `.ops select <序号>`）选择目标，随后预览昵称/ID、原因与到期时间（选择时按当前时间+天数计算 `expires_at`）或永久，再 `.ops confirm` 提交；搜索的时长与原因完整保留到选择与确认。
- `.ops unban <用户 ID> <原因>`：预览目标昵称/ID 与原因，经 `.ops confirm` 确认后解封；不会恢复已吊销的旧会话与票据。
- `.ops unban <昵称> <原因>`：按昵称模糊搜索候选（含空格昵称可用引号，纯数字目标按用户 ID 解析、非法纯数字直接拒绝），同一操作人 60 秒内发送 `.ops unban select <序号>`（兼容 `.ops select <序号>`）选择目标后预览昵称/ID、原因与解封说明，再 `.ops confirm` 提交；候选按操作人与群隔离，过期需重新搜索。
- `.ops ban list [用户 ID]`：只读直接执行（仅限允许群），可按用户 ID 过滤；显示生效中/永久/到期/已解封状态、原因、操作者与时间（操作者兼容平台嵌套 `lifted_by` 对象与扁平 `lifted_by_type`/`lifted_by_id` 字段），最多显示前 10 条并提示可用用户 ID 过滤。
- 幂等重放：同一幂等键重试封禁成功时若 `idempotent_replay=true` 且原封禁已被解封/归档（`ban.lifted_at` 非空），仍按成功处理并提示“幂等重放：该封禁已生效（当前已解封）”；非重放的封禁成功必须 `lifted_at` 为空，解封成功必须 `lifted_at` 非空。
- 封禁类操作若结果未知（runner 返回 `outcome=unknown` / `uncertain`、超时或异常输出），待确认状态保留 600 秒，同一操作人再次发送 `.ops confirm` 会复用**原幂等键与原到期时间**重试；明确拒绝（`outcome=rejected`，如目标不存在/已封禁/无有效封禁）给出中文提示、不自动重试并清除待确认状态；成功后清除。

IP 封禁（CrowdSec；群成员可用，同样仅限该群，不走昵称 lookup）：

- `.ops ipban <IP|CIDR> <原因> --hours <1-8760>`：临时封禁 N 小时；`--hours` / `--days` / `--permanent` 必须显式三选一，原因必填（去首尾空白后 1–500 字符，拒绝控制字符）。目标须为合法 IPv4/IPv6 或规范 CIDR（拒绝 host bits、zone、空白/控制字符（含 C1 `\x80-\x9f`）、本机/私网/`CGNAT`/`ULA`/基准/保留/组播/链路本地/特殊用途段如 `64:ff9b::/96`、`::/96`、`192.88.99.0/24`、`2001::/32`、`2002::/16` 等；显式允许 TEST-NET/文档测试段 `192.0.2.0/24`、`198.51.100.0/24`、`203.0.113.0/24`、`2001:db8::/64` 等；IPv4 CIDR 最宽 `/24`，IPv6 CIDR 最宽 `/64`）。预览显示规范化目标与 family/scope/prefix、原因、临时封禁时长与到期时间（UTC + 本地时间）；60 秒内由同一操作人发送 `.ops confirm` 确认后才调用 runner，确认复用预览确定的 `expires_at` 与幂等键。
- `.ops ipban <IP|CIDR> <原因> --days <1-3650>`：临时封禁 N 天；`.ops ipban <IP|CIDR> <原因> --permanent`：永久封禁（显式 `--permanent`，预览明显提示）。
- `.ops ipunban <IP|CIDR> <原因>`：预览目标、原因与“仅解封 qqbot 创建的条目、不影响主机/安全既有封禁”的说明，经 `.ops confirm` 确认后解封；不能解封 host/security 等非 qqbot 条目。解封响应中的 `entry` 允许被请求 CIDR 包含（如解封 `/24` 返回其中的 `/32` 条目），按 IP 网络包含/重叠关系校验。
- `.ops ipban list [IP|CIDR]`：只读直接执行（仅限允许群），可按目标过滤（过滤与返回条目按 IP 网络包含/重叠关系匹配，如单 IP 查询返回覆盖它的 `/24`、`/24` 查询返回其中的 `/32`）；兼容旧 host-manual 条目空原因、旧 `/32`、`/128` + `scope=cidr` 等价规范表示以及旧条目中的私网/保留/IPv4-mapped 目标（如 `10/8`、`192.168/16`、`100.64/10`、`fc00::/7`、`::ffff:x`，仅对 host-manual 做语法校验/规范化，不套用写请求保留段与 `/24`、`/64` 上限；qqbot 条目与写请求仍严格拒绝）；展示生效中/永久/临时到期/已解封状态、原因、模式、操作者、创建/解封时间及 `managed_by`/`source`/`requested_by` 等来源信息，最多显示前 10 条并提示用目标过滤。
- 结果未知（`outcome=unknown` / `uncertain`、超时或异常输出）保留待确认 600 秒，同一操作人再次 `.ops confirm` 复用原幂等键与原 `expires_at` 重试；`rejected`（如 `IP_ALREADY_BANNED`、`IP_OVERLAPS_EXISTING`、`IP_COVERED_BY_BROADER`、`IP_NOT_QQBOT_MANAGED`、`IP_BAN_NOT_FOUND` 等）优先按 `error_code` 映射中文提示、不自动重试并清除 pending；`unknown` 同样优先按 `error_code` 映射中文文案并保留 `uncertain` 供重试（helper 原文放 `error_detail` 仅脱敏写入本地日志）；成功后清除。

在部署机 `local/bot.env`（或被 Git 忽略的 `nonebot/.env`）配置后重启机器人，并确保面板的「Ybbubble-Ops」插件已启用：

- `QQBOT_OPS_ALLOWED_GROUP`：必填，唯一允许使用插件的群号；
- `QQBOT_OPS_RUNNER`：必填，受信任本地 Python runner 的绝对路径；
- `QQBOT_OPS_PYTHON`：可选，运行 runner 的解释器路径，默认使用机器人当前解释器。

插件以参数数组调用 runner（`python -I <runner> list`、`python -I <runner> search <昵称>`、`python -I <runner> lookup <用户 ID>`、`python -I <runner> grant|revoke <用户 ID> <原因> <幂等键>`、`python -I <runner> ban <用户 ID> <到期时间 UTC ISO|-> <原因> <幂等键>`、`python -I <runner> unban <用户 ID> <原因> <幂等键>`、`python -I <runner> ban-list [用户 ID]`、`python -I <runner> ipban <IP|CIDR> <到期时间 UTC ISO|-> <原因> <幂等键>`、`python -I <runner> ipunban <IP|CIDR> <原因> <幂等键>` 或 `python -I <runner> ipban-list [IP|CIDR]`），不经过 shell；runner 与允许群号只来自部署机配置。新增封禁动作要求部署机的本地 runner 与本地策略 CLI（`client-version-policy.py` / `ip-ban-policy.py`）同步更新（见 `docs/OPERATIONS.md` §8.14）；旧 runner 不支持封禁动作时不会误用 dev 校验，封禁类动作按失败/结果未知处理。IP 动作由 runner 读取部署机本地 `OPS_IPBAN_SCRIPT`（`ip-ban-policy.py` 绝对路径）、`OPS_IPBAN_SSH_HOST`（受限 SSH 别名）与可选 `OPS_IPBAN_IDENTITY`（私钥路径），通过固定命令 `ybb-ip-ban-v1` 调用主机 helper；IP 封禁/解封确认时 runner 会经环境变量向策略 CLI 透传 `--requested-by=qq-<操作人 QQ>`（仅审计标签，不参与授权）；仓库与文档不含真实群号、密钥、主机地址或测试 IP。runner 契约（入参与输出 JSON 字段）见 `nonebot/ybbubble_ops_logic.py` 顶部说明：dev 的 `dev_tester_profiles`、`target_profile` 与 `lookup` 均为可选扩展，旧 runner 仅返回既有字段仍兼容。`lookup` 只用于预览前展示昵称（超时 15 秒），失败/超时不会阻塞或阻断预览与确认。匿名消息和占位账号 `80000000` 会被拒绝，无法确认真实操作人。若提交结果未知（runner 报告 `uncertain` / `outcome=unknown`、非法输出或超时），待确认状态会保留 600 秒：同一操作人在期限内再次发送 `.ops confirm`（或 `.ops dev confirm`）会复用**原操作键和原参数**重试；先用 `.ops dev list`、`.ops ban list` 或 `.ops ipban list` 核对当前状态。明确拒绝或成功后待确认状态清除。

每次实际查询、搜索、添加、移除、封禁、解封、IP 封禁/解封都会追加写入 `nonebot/data/ybbubble_ops_audit.jsonl`（权限强制 `0600`，随数据目录一并备份），包含时间、阶段（`intent` / `result`）、群号、操作人 QQ id、昵称、群名片、操作、目标用户 ID（账号）或目标 IP/CIDR（`target` / `scope` / `prefix`）、目标 YBB 昵称（`nickname`，已知时记录）、原因、模式/时长（`mode` / `duration`）、到期时间（`expires_at` / `permanent`）、封禁 ID（`ban_id`）、操作 ID（`operation_id`）、结果/错误码（`outcome` / `error_code`）、搜索关键字（`query`）、幂等键、结果与错误；变更操作在调用 runner **之前**先写入 `intent` 记录，写入失败则不执行变更，随后追加 `result` 记录。同时写入机器人日志（`[ybbubble_ops]` 前缀）；runner 原始 stderr 经脱敏与截断后只进本地日志。错误映射：`.ops dev` 动作会保留策略 CLI stderr 中 `操作未完成：<原因>` 的业务提示（返回前脱敏 token/SSH/URL/IP/路径并截断）；封禁类动作只展示平台结构化 `rejected` 业务错误或按 `error_code` 映射的中文错误（helper 原始错误文案仅脱敏记录本地日志）。配置异常统一为“运维配置异常，请联系管理员。”，超时使用各动作的中文超时提示，其余 SSH/传输/解析错误统一为“运维命令执行失败，请稍后重试或联系管理员。”（封禁/解封结果未知时提示先用 `.ops ban list` 核对并用原操作键重试）；日志与群回复不包含 token 或 SSH 细节。JSONL 会对 Unicode 行分隔符转义，保证一条记录一行。

## Grafana 告警 QQ 通知

自研插件 `grafana_alert` 在机器人进程内后台轮询 Grafana Alertmanager v2 接口，把当前 firing 的告警与恢复通知通过 OneBot `send_group_msg` 以纯文本（消息开头按配置生成 OneBot `at` 段）发送到指定 QQ 群。默认请求 `GET {GRAFANA_ALERT_URL}/api/alertmanager/grafana/api/v2/alerts?active=true&silenced=false&inhibited=false`，不要求 Grafana 反向访问机器人。

- 启用前必须在部署机配置实际 Grafana 地址、只读 Token 和目标群号：`GRAFANA_ALERT_URL`、`GRAFANA_ALERT_TOKEN`、`GRAFANA_ALERT_GROUP_ID`；代码默认值留空，缺失时插件安全 no-op。仓库内示例只使用占位/合成值（如 `https://grafana.example:3000`、`10000001`），真实值只写入部署机 `local/bot.env`（优先）或 `nonebot/.env`。
- 同一条告警（按 `fingerprint` 识别，缺失时用 alertname + 排序后的 labels 计算）首次 firing 通知一次；默认 4 小时后仍未恢复再次提醒，可用 `GRAFANA_ALERT_REPEAT_SECONDS` 调整；没有夜间静默，不 @全体。`GRAFANA_ALERT_AT_QQS` 默认空（不 @），需要时填写逗号分隔的 QQ 号，例如 `10000001,10000002`。
- 只有连续 2 次**成功**轮询都看不到该告警才判定恢复并发送一次 `[resolved]`；网络错误、HTTP 非 2xx、响应不是合法 JSON 时不会推进恢复计数。恢复后再次 firing 会重新通知。已恢复状态条目保留 7 天后清理，状态最多保留 500 条告警。
- 发送失败的通知保留在状态文件中，下一轮继续重试；状态文件默认 `nonebot/data/grafana_alert_state.json`（权限 0600、原子写），重启时读取以避免重复轰炸。OneBot 回执超时等“已送出但未确认”的极端情况可能让同一通知在下轮重发一次，属于可接受的至少一次投递取舍。
- 轮询间隔默认 30 秒、重复间隔默认 14400 秒，均最小 1 秒；非数值、NaN、inf 或 ≤0 会回退默认值。非回环地址的 Grafana 必须使用 `https://`（`http://` 仅允许本机回环地址）；`GRAFANA_ALERT_CA_FILE` 仅用于自签/私有 CA，证书校验始终开启，不要关闭。
- Grafana 侧建议创建只读 **Service Account**（Viewer 角色）的 Token 填入 `GRAFANA_ALERT_TOKEN`；用 `curl -H "Authorization: Bearer $GRAFANA_ALERT_TOKEN" ...` 先确认只读 Token 能访问告警接口。完整变量表见 `nonebot/.env.example` 与 `docs/OPERATIONS.md` §8.13。
- 本地/CI 验证：`cd nonebot && python -m pytest tests/test_grafana_alert_logic.py tests/test_grafana_alert_plugin.py -q`。端到端验证时用一个临时状态文件与测试群/测试 Grafana 地址，在管理面板启用「Grafana 告警通知」插件后重启机器人，观察 `[grafana_alert]` 日志与群消息；不要在生产群反复触发测试告警。仓库不包含任何真实 token、IP、群号或 QQ 号。

## CrowdSec 每日封禁日报

自研插件 `crowdsec_report` 在机器人进程内后台拉取 CrowdSec 每日新增封禁日报，按固定格式分页（每页 ≤1200 字）通过 OneBot `send_group_msg` 以纯文本发送到指定 QQ 群（仅首页按配置生成 OneBot `at` 段），全部页发送成功后调用本地 runner 的 `report-ack` 幂等确认。方案为拉模式：机器人只读取本地 runner 提供的待发日报，不需要公网回调。

- 启用需在部署机 `local/bot.env`（优先）或 `nonebot/.env` 配置 `CROWDSEC_REPORT_ENABLED=true`、目标群 `CROWDSEC_REPORT_GROUP_ID`（纯数字；留空时回退 `QQBOT_OPS_ALLOWED_GROUP`；两者都非法时不启动并 warning）。可选 `CROWDSEC_REPORT_AT_QQS`、`CROWDSEC_REPORT_POLL_SECONDS`（默认 300，最小 30）、`CROWDSEC_REPORT_STATE_FILE`（默认 `nonebot/data/crowdsec_report_state.json`）。runner 复用 `QQBOT_OPS_RUNNER` 与 `QQBOT_OPS_PYTHON`（默认当前解释器）。
- 日报按「本机检测（origin=crowdsec）」「手动封禁（origin=cscli）」两段逐条展示，不展示 CAPI 汇总（报告 JSON 的 `capi` 字段仍保留并按 schema 严格校验，服务端固定输出 `{"count":0,"by_scenario":[]}`）；时间统一转 `CST`（UTC+8）；`Range` 目标标注为 `网段 x.x.x.x/nn`；分页仅多页时带 `（第 i/n 页）` 页脚，单页无页脚且不截断内容。
- 发送采用逐页确认与本地断点：只有拿到非零有符号整数 `message_id`（JSON int，十进制 `^-?[0-9]{1,64}$`，支持负数）才记录并立即原子落盘（状态文件 0600），全部页完成后置 `sent_unacked` 再 ack；发送失败不记 ID、不 ack，下轮只续发未完成页。ack 临时失败（超时/结果未知）只重试 ack，不重发已有页；`REPORT_NOT_FOUND`/`REPORT_NOT_PENDING` 标记已结束并继续下一份，`ACK_CONFLICT` 标记冲突并跳过，`VALIDATION_ERROR`/`FORBIDDEN` 停止本轮退避。单份日报超过 200 页（或本地已有 >200 个 message_id）会在发送前记录 error 并跳过，不污染状态、不阻塞后续日期，需人工处理服务端报告。`acked` 记录保留 30 天后清理，`conflict` 记录保留供人工核对；状态文件损坏（含非法 UTF-8）降级为空状态。
- 连续失败退避 60→120→…→1800 秒，pending 拉取成功后重置；轮询失败/发送失败/异常均隔离并只记录 `[crowdsec_report]` 前缀日志（report_id、页数、message_ids、状态与错误类别，不打印配置值、原始 stdout/stderr 或异常明文）。仓库不包含真实群号、QQ 号、主机或密钥。
- 完整变量表、runner 协议、部署同步与回滚步骤见 `docs/OPERATIONS.md` §8.15。本地/CI 验证：`cd nonebot && python -m pytest tests/test_crowdsec_report_logic.py tests/test_crowdsec_report_plugin.py tests/test_ybbubble_ops_runner.py -q`。

## 外部插件：gsuid_core

`gsuid_core` 是可选的游戏账号查询服务：独立进程监听 `127.0.0.1:8765`，NoneBot 通过适配器 `nonebot-plugin-genshinuid==6.1.1`（模块 `GenshinUID`）连接。不启动它时其余功能不受影响；启用后按 `gsuid/README.md` 安装核心与插件，再在 `nonebot/.env` 设置 `GSUID_CORE_*` 连接参数。

| 组件 | 作用 | 上游仓库 | 固定版本 | 许可证 |
|---|---|---|---|---|
| `gsuid_core` | 核心服务：账号绑定、数据存储与插件调度，监听 8765 | <https://github.com/Genshin-bots/gsuid_core> | 提交 `aaa8bd6a6a1061d624e72ffaa547a3f1baa33931` | GPL-3.0 |
| `XutheringWavesUID` | 鸣潮账号绑定与查询：面板、评分与伤害计算 | <https://github.com/Loping151/XutheringWavesUID> | 提交 `a17e3154a89f63cb8ce2ef176b07880613d33582` | GPL-3.0 |
| `EndUID` | 明日方舟：终末地账号绑定与查询 | <https://github.com/Loping151/EndUID> | 提交 `a6fff57a527400bd008a85fbf72e49ddac849a14` | GPL-3.0 |
| `RoverSign` | 鸣潮、战双、库街区签到（依赖 `XutheringWavesUID`） | <https://github.com/Loping151/RoverSign> | 提交 `98be9d36144b46471c5094dd751f8f3b63d623bf` | GPL-3.0 |
| `nonebot-plugin-genshinuid` | NoneBot2 与核心的 WebSocket 适配器（模块 `GenshinUID`） | <https://github.com/KimigaiiWuyi/GenshinUID/tree/v4-nonebot2> | PyPI `6.1.1`（分支 `v4-nonebot2`） | GPL-3.0 |

安装与启动：

1. 运行 `gsuid/install.sh`（Linux）或 `gsuid/install.ps1`（Windows），把核心与三个插件按上表提交克隆到 `gsuid/core`，插件位于 `gsuid/core/gsuid_core/plugins`。
2. 启动核心（`cd gsuid/core && uv run core`，或用 compose 服务），首次启动后在控制台完成插件配置。
3. 适配器已固定在 `requirements.lock`（`nonebot-plugin-genshinuid==6.1.1`），按快速开始安装依赖即可。在 `nonebot/.env` 设置 `GSUID_CORE_HOST`、`GSUID_CORE_PORT=8765` 和 `GSUID_CORE_WS_TOKEN`（与控制台里的一致），再重启机器人；核心未启动时适配器只报连接失败。

上述来源均为 GPL-3.0，代码不随本仓库分发，安装脚本只在部署时拉取。配置与账号数据在 `gsuid/core/data`，需随机器人数据一起备份。生产环境应部署在 Linux bot 服务器（`/opt/qqbot`，systemd）；仓库里的 `tools\启动所有.bat` / `tools\gsuid-局域网访问.ps1` 只用于 Windows 本机开发，具体见 [gsuid 安装说明](gsuid/README.md) 与 [第三方来源与许可](docs/third-party/gsuid-NOTICE.md)。

---

## 目录

```
denia-bot/
├─ nonebot/               NoneBot2 + MuiceBot 主体
│   ├─ bot.py             入口
│   ├─ *_logic.py         各插件的纯逻辑（可单测）
│   ├─ plugins/           插件接线层
│   ├─ tests/             pytest 用例（纯逻辑 + 接线）
│   ├─ configs/           models.yml.example / templates.yml
│   ├─ templates/         Jinja2 人格模板
│   ├─ dashboard.py|html  管理面板
│   └─ media_parser/      链路解析插件（适配版）
├─ rag/                   云端检索服务（serve_cloud.py / rebuild_index.py / core.py；legacy-local 不支持的旧 ONNX）
├─ deploy-linux/          Linux 一键部署：venv/依赖、配置、systemd、SnowLuma Docker
├─ tools/                 启停脚本、账号隔离、自检脚本
├─ docker/snowluma/       QQ 协议端 compose 模板
├─ gsuid/                 可选游戏账号查询：gsuid_core 核心与插件的安装脚本
├─ docs/                  设计文档与研究笔记
└─ requirements.lock      生产环境实测依赖锁
```

---

## 快速开始（Linux 服务器）

### 一键部署（推荐）

Linux 默认使用 Docker 跑 SnowLuma、systemd 跑 NoneBot/面板/gsuid。脚本会创建 `.venv`、安装 `requirements.lock`、复制缺失配置、生成 OneBot token 和 SnowLuma VNC 密码、执行迁移和面板初始化，并安装 systemd 单元：

```bash
git clone https://github.com/Lkyloveaw/denia-bot.git
cd denia-bot
sudo bash deploy-linux/install.sh
sudo bash deploy-linux/start.sh
```

首次安装后按 [deploy-linux/README.md](deploy-linux/README.md) 完成 SnowLuma 扫码和面板首次登录。`stop.sh` / `status.sh` 分别用于停止和查看状态；`install.sh --check` / `--dry-run` 可在不改系统的前提下检查。

### 手动步骤

以下步骤适用于已有 OneBot v11 协议端、或不想使用 systemd 的环境；需要 Python 3.12 和可用的模型服务。部署到其他环境时请按实际路径和网络修改。

```bash
git clone https://github.com/Lkyloveaw/denia-bot.git
cd denia-bot

python3.12 -m venv .venv
. .venv/bin/activate
pip install -r requirements.lock

cd nonebot
cp .env.example .env
cp configs/models.yml.example configs/models.yml
# 编辑 .env 和 configs/models.yml 后执行
python migrate_db.py upgrade
python dashboard.py --init    # 首次部署：生成面板密码，只写认证文件
python bot.py
```

`python bot.py` 启动后，日志里会打印一行 `[dashboard] 管理面板: http://127.0.0.1:8092（独立进程，需单独启动）`。地址按 `DASHBOARD_HOST` / `DASHBOARD_PORT` 生成，未设置时就是默认回环地址；Linux 或直接运行 `bot.py` 时面板仍需按下面「管理面板启动」的命令另行启动，Windows 一键启动脚本会自动拉起它。Linux 上可用 `journalctl -u qqbot -n 50 | grep dashboard` 查看。

在 `.env` 中配置 `ONEBOT_ACCESS_TOKEN`、初始 `SUPERUSERS` 和监听地址；在 `configs/models.yml` 中配置模型地址、模型名和密钥。协议端的反向 WebSocket 地址指向 `ws://<机器人地址>:8080/onebot/v11/ws`，并使用相同的 OneBot token。初次运行后，超级管理员可在面板维护。

`dashboard.py --init` 只创建 `nonebot/data/dashboard-auth.json`（0600，只存 scrypt 盐和哈希）并在同目录写一份 0600 的 `dashboard-initial-password`，明文密码只在终端显示这一次；加 `--password` 可指定初始密码（12–256 位），已有认证文件时拒绝覆盖。**没有初始化就启动面板，登录不会成功**：`POST /api/login` 返回 401「密码错误或后台尚未配置」，其他管理接口返回 401「请登录」。首次登录后必须修改密码，改完一次性密码文件和所有会话一起失效。改密成功后会在同目录写入 `dashboard-onboarding.json`；下次登录时面板自动进入「Bot 基本设置」并显示分步引导，完成或跳过后不再出现。

`configs/models.yml.example` 使用 `Denia` 模板；请根据实际可用的模板调整模型配置。人格内容、语料和账号凭据应自行准备，不要提交私有数据。

需要图片卡片时，按 [渲染服务说明](docker/playwright-renderer/README.md) 构建并启动可选的 Playwright 渲染服务，默认地址为 `http://127.0.0.1:3100`：

```bash
cd docker/playwright-renderer
docker compose build
docker compose up -d
curl --fail http://127.0.0.1:3100/health
```

首次部署的 Python 依赖安装不会自动安装 Playwright 浏览器；Windows 的 `启动所有` 脚本也不会自动启动这个服务。没有渲染服务时，具体功能按各自实现回退文本或原始媒体。

管理面板启动（Linux 或直接运行 `bot.py` 时手动启动；Windows 一键启动已包含），例如在已激活虚拟环境的 `nonebot` 目录运行：

```bash
uvicorn dashboard:app --host 127.0.0.1 --port 8092
```

默认地址是 `http://127.0.0.1:8092`。需要绑内网 IP 或换端口时用进程环境变量 `DASHBOARD_HOST` / `DASHBOARD_PORT` 覆盖（写在 `.env` 里不生效；Linux systemd 通过 drop-in 注入，见运维手册 §10）；机器人启动日志读同一组变量，所以两个进程都配置时日志显示的地址与实际监听一致。

管理面板「运行状态 → Bot 更新」可以检查当前 Git 远端并执行 `git pull --ff-only`。更新只允许在干净的工作区、无本地领先提交时进行，成功后自动重启机器人，不执行 `git clean`，也不会改写被忽略的人格、模型和数据文件。它不会自动执行 `pip install` 或数据库迁移；如果依赖锁或迁移脚本有变化，面板会提示。面板进程本身不会被自动重启，面板代码的新版本需要单独重启面板后生效。

### 发布与打包

推送 `v*` 标签会触发 `.github/workflows/release.yml`：先校验标签版本与 `nonebot/app_version.py` 的 `PACKAGE_VERSION` 一致并编译应用，再用 `git archive` 生成只包含 Git 跟踪文件的 `tar.gz`、`zip` 和 `SHA256SUMS`，最后附加到对应 GitHub Release。也可在 Actions 页面手动运行并填写已有标签，例如 `v0.1.0rc1`。工作流不代替完整测试；发布前应在目标检出上单独运行 `python -m pytest tests -q`。

```bash
git tag -a v0.1.0rc1 -m 'V0.1.0-RC1'
git push origin v0.1.0rc1
```

发布包是应用源码部署包，不是 Python wheel：本项目依赖 `.env`、本地数据目录、可选 RAG 服务和独立 Playwright 渲染服务，不能仅靠 `pip install` 完成部署。

面板配置、协议端连接、RAG、systemd 和故障排查见 [运维手册](docs/OPERATIONS.md) 与 [常见问题](docs/PITFALLS.md)。远程访问建议使用 SSH 隧道或受保护的 HTTPS 反向代理。

### 可选：知识库检索（RAG）

RAG 唯一支持的路径是 **SiliconFlow `BAAI/bge-m3`**（1024 维，`siliconflow-bge-m3-v1`）。
`knowledge/*.md` 是仓库跟踪的语料；`rag/index-siliconflow/` 是
`rag/rebuild_index.py` 生成的可重建产物，已被 `.gitignore` 忽略，新检出没有索引是正常的。
本地 ONNX 方案（`serve.py` / `build_index.py` / 模型权重）已移到
`rag/legacy-local/`，仅作历史参考，不受支持，也不要把它的索引或向量接回服务。

需要准备：一个 SiliconFlow API Key（管理面板「知识库 Embedding」保存到
`nonebot/data/embedding_secrets.json`，权限 600）和云端索引。RAG 运行依赖不在
`requirements.lock` 里，单独建环境：

```bash
cd rag
python3.12 -m venv .venv
. .venv/bin/activate
pip install jieba numpy fastapi uvicorn
python rebuild_index.py --knowledge ../knowledge --output index-siliconflow
python serve_cloud.py --port 8091
```

`/health` 会返回 `embed_backend=siliconflow`、`model=BAAI/bge-m3` 和**实际加载的索引目录**
`index`；管理面板按它显示当前生效索引，不再猜最新目录。`serve_cloud.py` 支持
`KB_CLOUD_INDEX`、`KB_RAG_PORT`；`rag/siliconflow.py` 的超时由 `KB_EMBED_TIMEOUT`
控制（默认 20 秒），网络错误、429 和 5xx 有有限重试并记录 provider 错误。

长期记忆和表情学习在写入向量前会检查 `/health`：服务未就绪、后端不是 `siliconflow`
或模型不是 `BAAI/bge-m3` 时直接报错，不写混合向量。旧版本可能已经写入过按云端标签
保存的本地向量，升级后按 §7 的一次性迁移说明清理并重算。未启动检索服务时知识库插件
按「未命中」处理，不影响聊天。详见 [运维手册 §7](docs/OPERATIONS.md#7-知识库rag)。

## Windows 本机（开发）

Windows 上使用 `tools\启动所有.bat` / `tools\停止所有.bat` 启停；根目录的 `启动机器人.bat` / `停止机器人.bat` 只是调用它们的薄入口。脚本按自身位置解析检出目录，启动前先运行 `tools\startup-preflight.ps1`：检查 `nonebot\.venv` 和 SnowLuma 运行时，必要时用 Python 3.12 创建虚拟环境，并按 `requirements.lock` 安装/校验依赖；依赖检查失败时不会启动任何服务。依赖安装可能耗时，完成后才继续后续启动。启动前还会检查 8080 是否已有实例，并清理 `NO_PROXY` 中无法识别的 IPv6 回环条目（`::1` / `[::1]`），避免本机回环请求被系统代理或代理例外规则拦住。启动横幅和结尾的 connection info 都会打印管理面板地址（默认 `http://127.0.0.1:8092`，设置了 `DASHBOARD_HOST` / `DASHBOARD_PORT` 就照实显示）；启动器会拉起管理面板，停止器会一并停止它；直接运行 `bot.py` 或 Linux systemd 时面板仍是独立进程，需按上面的命令单独启动。直接运行启动脚本失败时控制台会暂停；根目录入口始终保留控制台。它们是本机开发/调试入口；生产部署仍走 Linux + systemd。

RAG 由启动器按云端路径拉起：只有 `rag\index-siliconflow`（或 `KB_CLOUD_INDEX`）和 `nonebot\data\embedding_secrets.json` 里的 `api_key` 都存在时才运行 `rag\serve_cloud.py`；缺任何一项都会明确打印「RAG 未启用（需要 SiliconFlow Key/索引）」，不会假装启动，也不会回退到本地 ONNX。停止脚本同时清理 `serve_cloud.py` 和残留的旧 `serve.py` 进程。

若 `nonebot\.venv\Scripts\python.exe` 缺失，脚本优先用 `runtime\python312\python.exe` 创建虚拟环境，不复用系统或 uv 的 Python。若缓存解释器也缺失，正常启动会从 GitHub 下载固定版本的 python-build-standalone 3.12.13（约 21 MB），校验 SHA256 后解压到临时目录，再安装到 `runtime\python312`。

若 `runtime\python312` 已存在却缺少 `python.exe`，脚本会在下载解压后停止，不会覆盖该目录；若缓存解释器存在但无法运行或不是 Python 3.12，则直接停止，不下载。遇到这两种情况，请删除 `runtime\python312` 后重试；若虚拟环境也损坏，或要强制重新下载，请同时删除 `runtime\python312` 和 `nonebot\.venv` 后正常启动。

SnowLuma 运行时不再要求放在仓库根目录的 `snowluma\`。preflight 按以下顺序查找：`-SnowLumaPath`（`启动所有.ps1` 支持）、`SNOWLUMA_HOME`、`QQBOT_SNOWLUMA`、仓库根 `snowluma\`、上级目录的 `SnowLuma\`；都没有时，自动解压 `SnowLuma-v2.4.2-win-x64.zip`（依次查找仓库根、`downloads\`、`tools\`、上级目录和 `%USERPROFILE%\Downloads`）。解压目标固定为仓库根 `snowluma\`，已有 `config\` / `data\` 不覆盖。解析结果写入 `logs\snowluma-home.txt`（UTF-8）和 `logs\snowluma-home.ansi.txt`（供批处理读取），启动和停止脚本都从这些文件读取实际路径；删除它们即可让下次启动重新探测。示例：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\启动所有.ps1 -SnowLumaPath "<SnowLuma 安装目录>"
```

或设置用户环境变量 `SNOWLUMA_HOME` 后直接运行 `启动所有.bat`（批处理不转发 `-SnowLumaPath`）。

`-CheckOnly` 和 `-SkipInstall` 都不会下载 Python，也不会解压 SnowLuma zip；需要 zip 回退时请正常启动。这两个开关仅供 `tools\startup-preflight.ps1` 使用，`tools\启动所有.bat` 不会转发。请在仓库根目录的 PowerShell 中按需运行其一：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\startup-preflight.ps1 -Root (Get-Location).Path -CheckOnly
powershell -NoProfile -ExecutionPolicy Bypass -File tools\startup-preflight.ps1 -Root (Get-Location).Path -SkipInstall
```

## 功能说明

### 模型降级

`MODEL_FAILOVER=1`（`.env.example` 的默认值）只表示允许降级，真正救场还需要先配置次选：私聊机器人发 `.模型 次选 <条目名|上游真模型名>`，再用 `.模型 查看` 确认显示的是具体条目，而不是「次选 未设置 —— 首选报错时不会降级」。没有次选时，首选返回 503 或一直不吐字可能表现为整条消息没有回复。次选必须与首选不同；超时由 `MODEL_FAILOVER_TIMEOUT` 控制，诊断日志按 `[model]` 过滤。详见 [运维手册 §6.1](docs/OPERATIONS.md#61-模型降级model_failover)。

### 游戏活动

常用命令包括 `.活动游戏`、`.活动订阅 鸣潮`、`.活动查询` 和 `.活动退订 全部`。群主、管理员和主人可管理本群订阅，私聊用户管理自己的订阅；会话白名单、黑名单和群聊／私聊开关在面板配置。详见 [游戏活动运维](docs/OPERATIONS.md#87-游戏活动日历)。

### Epic 喜加一

`.喜加一` 查询当前和即将免费的游戏；`.Epic 测试` 仅限主人。面板可配置地区、轮询间隔与群聊／私聊推送目标。首装建立基线，之后根据免费游戏集合变化推送；通常先发送卡片或文本，再发送一条链接汇总。详见 [Epic 运维](docs/OPERATIONS.md#89-epic-喜加一)。

### 灾害预警

V1 的验收范围为 Jian 气象／海啸和 Wolfx 地震。验收、观察和回滚步骤见 [灾害验收 runbook](docs/research/disaster-acceptance.md)；实际进度以 GitHub Issue #39 的最新记录和用户签字为准，不应将合成样例视为真实灾害事件验证。

## 开发与测试

```bash
# 在仓库根目录，虚拟环境已激活
pip install -r requirements.lock -r requirements-dev.txt
cd nonebot
python -m pytest tests -q
```

PR 与 `main` 推送由 `.github/workflows/python-tests.yml` 安装 `requirements.lock`、`nonebot/media_parser/requirements.txt`、`requirements-dev.txt` 后运行全量 pytest。CodeQL 由 `.github/workflows/codeql.yml` 扫描 Python 与 JavaScript/TypeScript，Dependabot 通过 `.github/dependabot.yml` 每周检查 pip、npm 与 GitHub Actions 更新。真实 QQ、模型服务、外部数据源及渲染器的验收仍需分别执行；离线测试通过不能替代真实服务验证。

主要目录：

| 路径 | 内容 |
| --- | --- |
| `nonebot/bot.py`、`nonebot/plugins/` | 机器人入口和插件接线 |
| `nonebot/*_logic.py` | 功能逻辑 |
| `nonebot/dashboard.py`、`nonebot/dashboard.html` | 管理面板 |
| `nonebot/media_parser/` | 链接解析 |
| `nonebot/tests/` | 自动化测试 |
| `rag/` | 可选知识库检索服务 |
| `docker/playwright-renderer/` | 图片渲染服务 |
| `docs/`、`tools/` | 运维、研究文档和工具 |

## 数据与安全

### 敏感数据状态

当前提交树已清理仓库中的生产敏感数据：机器人 QQ／群号、私聊账号、内网与部署 IP、服务器地址、令牌、Cookie、API Key、面板密码、账号绑定、数据库、日志和本机备份均不进入版本控制。示例与测试使用合成值或占位符（如 `<bot-qq>`、`<部署机IP>`、`<内网网段>`、`10000001`）；不要把它们替换成真实值后提交。

本轮的清理对象是当前提交树，**不是 Git 历史**：旧提交可能仍包含已删除的本地备份、旧部署地址或测试中的真实账号。不要把当前工作树干净误认为远程历史也已干净；公开或推送前按下方「历史与轮换」处理。

`.gitignore` 已覆盖以下本地文件：

- `.env`、模型配置、人格模板和 `local/` 私有环境；
- `nonebot/data/` 下的面板配置、状态库、密钥、图片和头像缓存；
- `gsuid/core/`、`gsuid/data/` 下的上游源码、账号绑定和插件数据；
- SnowLuma 密码、协议端配置、二维码、Cookie、日志与备份。

### 推荐配置方式

从示例复制配置，实际文件只保存在部署机：

```bash
cd nonebot
cp .env.example .env
cp configs/models.yml.example configs/models.yml
cp configs/templates.yml.example configs/templates.yml
```

| 配置内容 | 模板 | 实际文件（Git 忽略） |
|---|---|---|
| 协议端连接、OneBot token、`SUPERUSERS`、机器人自身 QQ、显示名、gsuid 连接 | `nonebot/.env.example` | `nonebot/.env` |
| 模型地址、模型名、API Key、首选／备用模型 | `nonebot/configs/models.yml.example` | `nonebot/configs/models.yml` |
| 人格模板、称呼、主人别名 | `nonebot/configs/templates.yml.example` | `nonebot/configs/templates.yml` |
| 面板加载的当前人格正文 | — | `nonebot/templates/current.jinja2`（Git 忽略，`git pull` 保留；需随数据备份） |
| 本机私有覆盖值（优先级高于 `.env`） | — | `local/bot.env` |
| 管理面板保存的功能配置、密钥、状态库和上传图片 | — | `nonebot/data/` |
| 插件启用状态与首次引导完成标记 | — | `nonebot/data/plugins.json`（Git 忽略，普通 `git pull` 保留） |
| gsuid_core 的 `WS_TOKEN`、账号绑定和插件配置 | `gsuid/core/.env.example`（安装后生成） | `gsuid/core/data/` |
| SnowLuma WebUI 密码 | — | `tools/snowluma-webui-pass.txt` |

机器人名称（`bot-name`）优先使用管理面板「bot基本信息」写入的 `nonebot/data/bot-name.json`；未设置时才读取 `BOT_NAME`／`QQBOT_NAME`，默认「达妮娅」。它只影响卡片显示，不改变唤醒词或人格。

管理面板「人格模板」中还有一个 `current.jinja2` 原始正文编辑器：加载预设后可直接修改正文并点「保存当前人格」。保存前会校验内容非空、UTF-8、不含 NUL、不超过 128 KiB，且 Jinja2 语法有效；失败时返回错误行并保留原文件。保存只写 `nonebot/templates/current.jinja2`，不会修改 `configs/models.yml` 或切换当前模型／模板；正文在下一条回复生效，无需重启。若当前生效模板不是 `current`，面板会提示此时编辑不会影响正在使用的人格。`current.jinja2` 被 Git 忽略，升级、迁移或清理前必须单独备份。

### 更新已有部署

更新必须发生在 Git 检出里：在部署目录 `git pull --ff-only`，或 `git worktree add` 检出到新目录后再切换。**不要把下载的 zip/tar 解压覆盖到旧检出**——旧检出里已从仓库删除的文件不会消失，`git status`/`git diff` 也会失去可比对的基线，示例配置还可能盖掉真实配置。

```bash
cd <检出目录>
git pull --ff-only
# 被 Git 忽略的本地配置与数据必须原样保留，不要复制任何 .example 覆盖：
# nonebot/.env、configs/models.yml、configs/templates.yml、local/、nonebot/data/、rag/index-siliconflow*/
cd nonebot
python migrate_db.py upgrade
python dashboard.py --init     # 已有认证文件时提示并退出，不会重置密码
python -m pytest tests -q
```

重启机器人及面板使代码生效；配置文件的修改方式见上一节。升级前先备份 `nonebot/data/`、`nonebot/.env`、`nonebot/templates/current.jinja2`、`gsuid/core/data/`（如果启用游戏查询）；不要把备份复制回仓库。需要全新目录时用 `git clone` 或 `git worktree add`，再从旧目录只复制上表列出的被忽略文件与数据。

### 历史与轮换

清理工作区只能防止新提交继续泄露。如果真实凭据曾进入 Git 历史，必须先在对应平台轮换该凭据，再使用 `git filter-repo` 等工具清理历史后推送；只删除当前文件不能消除历史记录。详细步骤见 [运维手册 §10](docs/OPERATIONS.md#10-部署本地文件与同步排除)。

其他安全边界：

- 默认将服务限制在本机或可信网络；不要直接将无保护的面板、OneBot 和渲染接口暴露到公网。
- 使用非官方 QQ 协议端存在账号风险；协议端的安装和账号管理由部署者自行负责。
- 机器人 QQ、群号等私有标识放在被 Git 忽略的 `nonebot/.env` 或 `local/bot.env`，代码通过 `private_env.py` 读取；完整交接文档和旧备份放在 `local/private/`，不进入仓库。

## 许可与来源

仓库原创代码以 [MIT](LICENSE) 许可发布。第三方依赖保留各自许可；人格模板和语料的权利不因本仓库代码许可而改变。

- `nonebot/status_*.py`、`nonebot/plugins/statuscard.py` 及其测试移植自 `SX0YYYY/astrbot_plugin_statuscard`，按 AGPL-3.0 分发，见 [许可](docs/third-party/statuscard-LICENSE) 和 [来源说明](docs/third-party/statuscard-NOTICE.md)。
- `nonebot/disaster_*.py`、`nonebot/plugins/disaster_warning.py` 及相关测试移植或重写自 `Pancakes-Labs/astrbot_plugin_disaster_warning`，按 AGPL-3.0 分发，见 [许可](docs/third-party/disaster-warning-LICENSE) 和 [来源说明](docs/third-party/disaster-warning-NOTICE.md)。
- Epic 相关文件参考 `CJSen/astrbot_plugin_epic_free_games_notice` 的行为和接口事实独立重写；上游 README 声明 AGPL-3.0，但未附 LICENSE 文件。本项目按 AGPL-3.0 保守分发，见 [许可](docs/third-party/epicfree-LICENSE)、[来源说明](docs/third-party/epicfree-NOTICE.md) 和 [署名](docs/third-party/epicfree-ATTRIBUTION.md)。
- 可选的 `gsuid_core` 生态（核心服务、XutheringWavesUID、EndUID、RoverSign 与 NoneBot 适配器 `nonebot-plugin-genshinuid`）在部署时按固定提交／版本下载到 `gsuid/core`，不随本仓库分发，均按 GPL-3.0 授权。上游见 <https://github.com/Genshin-bots/gsuid_core>、<https://github.com/Loping151/XutheringWavesUID>、<https://github.com/Loping151/EndUID>、<https://github.com/Loping151/RoverSign>、<https://github.com/KimigaiiWuyi/GenshinUID/tree/v4-nonebot2>，详见 [来源与许可说明](docs/third-party/gsuid-NOTICE.md)。

分发包含上述文件的组合时，请同时考虑其相应许可要求。
