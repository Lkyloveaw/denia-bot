# Changelog

版本号遵循 PEP 440；展示名 `V0.1.0-RC1` 对应 Python 包版本 `0.1.0rc1`。

## [未发布]

### 新增

- 管理面板 v2 基础（T1）：新增 Vue 3 + Vite + TypeScript SPA（`nonebot/web/`），FastAPI 直接托管构建产物；保留现有 12 套主题、背景上传与圆角，新增 7 组 12 入口、命令面板（⌘K/Ctrl+K）、自绘 Listbox/Combobox/Dialog/Drawer/Toast/Dropzone/ContextMenu、双区概览与 Bot 基本设置 6 页。旧 hash 在启动时归一化到 v2 路由。
- 管理面板新增只读概览接口 `GET /api/overview`：聚合 Bot 今日（连接、消息、回复、Token、告警）与服务器监控；分区独立降级，数据缺失显示 `—` 而不是伪造 0。
- 管理面板新增公开元数据接口 `GET /api/meta`：版本、构建 commit/时间与功能开关；不包含密钥。
- 管理面板 v2 运维可信（T2）：新增 `/status` 运行状态页（Bot/QQ/SnowLuma/RAG/解析缓存、主机资源、重启控制）与 `/logs` 日志页（运行日志 SSE + 轮询回退、只读沟通日志筛选）；新增 `/tools/plugins` 参数页，对 5 个 `.env` 型插件提供 schema、严格校验、版本冲突、0600 备份与原子写入。启用/停用开关仍保留旧版入口。
- 面板更新改为受控 supervisor：预检/停止/备份/fast-forward/依赖/迁移/启动/健康与版本校验，失败自动回滚并持久化 `nonebot/data/update_state.json`；新增 `/api/version` 版本握手，健康接口携带版本但不暴露 `start_token`。
- 面板新增只读沟通日志 `GET /api/conversations` 与运行日志 `GET /api/logs/stream`；沟通日志不复制消息正文，数据库缺失时局部降级。
- 面板 v2 构建产物 `nonebot/web/dist` 与 `contract.json` 提交入库；CI 校验构建后无 diff，生产环境不依赖 Node。
- 链接解析：管理面板支持导入浏览器扩展导出的 Netscape `cookies.txt`。B 站沿用现有导入接口，其他含 `cookies` 字段的平台使用通用 `POST /api/parser/cookies`；按目标平台域名过滤、保留 `#HttpOnly_`、丢弃过期项、拒绝超过 32 KiB 的文件，并原子写入 `data/media_parser/cookies/<platform>_cookies.txt`（POSIX 0600）以便运行中的解析器按 mtime 重载，无需重启机器人。B 站凭据模板与小红书等动态凭据区都增加了文件选择入口。
- 助手暖场：新增 bot 侧调度器，按面板配置的显式群号/超管私聊、静默时段、每日成功上限与概率发送；同一目标每天最多尝试一次，失败只记录不当天重试；助手页新增暖场配置卡。
- 助手工具权限：按 guest/admin/owner/superuser 分级校验工具权限，未授权任务不入队；破坏性工具不能直接入队，执行侧保留二次确认保护。
- 记忆：召回结果按 `confidence` 加权、对 `impression` 降权，渲染时标注 `[印象]`；新增原子 `POST /api/memory/update`，面板一次保存文本、类型、范围与置信度，失败时不产生部分写入。
- 记忆范围隔离：私聊只召回私聊记忆、群聊只召回本群记忆；私聊召回上限默认 30 条（群聊 5 条）并可在记忆设置中调整，旧版私聊记忆保持兼容。
- 助手队列与聊天入口：新增排队数、并发执行和每日任务上限（`ASSISTANT_MAX_QUEUED` / `ASSISTANT_MAX_RUNNING` / `ASSISTANT_DAILY_CAP`），超限返回 429；任务附件只展示 http(s) 或 `/api/` 安全链接；新增 `.助手 状态/公共状态/运行状态/帮助` 指令，并按群主、管理员、主人、超级管理员统一角色权限。
- 图片预算：新增每会话每日上限（默认 20 张）、图片缓存盘最低剩余空间（默认 200 MiB）与单次请求图片体积上限（默认 6 MiB）；任一限制触发时按顺序省略图片并给出可见说明，不绕过额度。
- 更新与日志：更新接口返回持久化阶段事件、更新包 manifest、受控文件哈希和版本一致性核对，manifest 缺失或版本不一致时阻止更新；沟通日志支持 `since`/`until` 时间筛选和 `account` 参数（表无账号列时明确返回不可用）；插件参数新增 `required`/`sensitive`，敏感值保存后不再回显。
- 管理面板 v2 订阅（T4-10）：新增 `/subscriptions` 页，统一展示天气推送、B 站动态、游戏活动、Epic 免费游戏与灾害配置的只读状态、作用域、下次投递和失败原因；新增 `GET /api/subscriptions` 与按需 AI 摘要 `GET/POST /api/subscriptions/summary`（摘要失败降级为原始条目，刷新受限流约束）。
- 管理面板 v2 文件与文档（T4-11）：新增 `/tools/files` 页与 `GET/POST /api/files`、`/api/documents` 接口，支持上传、预览、下载、删除、保留期清理，以及按 txt/md/html/csv/docx/pptx/xlsx 生成并下载文档；响应不包含文件系统路径，Office 生成能力按依赖安装情况显式降级。
- 管理面板 v2 解析与登录（T4-12）：新增 `/parsers` 页，支持平台 Cookie/扫码登录、`cookies.txt` 平台识别、通用代理与平台代理开关，并说明 OAuth 未配置；新增 `POST /api/parser/detect`、`GET/POST /api/parser/proxy`、`GET /api/parser/oauth`，未知字段、版本冲突和不可用配置显式报错。
- 管理面板 v2 搜索（T4-13）：新增 `/tools/search` 页与 `GET/POST /api/search`、来源详情接口，检索本地知识库并展示来源、抓取/更新时间、片段及图片或视频溯源可用性；索引不可用时明确降级，不伪造结果。
- 管理面板 v2 提醒（T5-20）：新增 `/tools/reminders` 页与 `GET/POST /api/reminders`，按主人/会话/状态筛选，创建、编辑、取消提醒并展示发送状态与失败原因；聊天侧新增 `.提醒 添加/列表/取消/帮助`，仅能操作当前会话自己的提醒。
- 管理面板 v2 课表（T5-25）：新增 `/tools/schedule` 页与 `GET/POST /api/schedule`，支持手动录入、本周视图、冲突检测与 ICS/Excel/PDF 导入；新增 `.课表 本周/冲突` 管理员指令与开课提醒。
- 管理面板 v2 简报（T5-14）：新增 `/tools/briefings` 页与 `GET/POST /api/briefings/settings`、`/api/briefings/preview`、`/api/briefings/send`，配置早/晚/周简报、静默时段与投递目标，预览为只读，发送需显式单次触发；聊天侧新增 `.简报` 只读预览。
- 管理面板 v2 告警解释（T5-22）：运行状态页新增告警解释，`GET/POST /api/status/explain` 默认读缓存、手动刷新受 CSRF 与限流保护；模型或日志不可用时降级为原始事件列表，不产生伪造结论。
- 管理面板导航：新增「提醒」「课表」「简报」二级页，并从「生成」页提供入口；`.help` 新增提醒、课表、简报、搜索分组。
- 管理面板 v2 收口（T4）：删除 `nonebot/dashboard.html` 与 FastAPI `/legacy` 路由；14 个旧 hash 全部在启动时归一化到对应 v2 页面（订阅五类进入 `/subscriptions` 或 `/subscriptions/game`），`contract.json` 不再包含 `status: legacy` 路由。
- 管理面板导航：订阅与解析入口从旧版切到 v2，新增「文件与文档」「搜索」二级页，并从「生成」页提供入口。
- 全量 pytest CI：新增 `.github/workflows/python-tests.yml`，在 PR 和 `main` 推送时安装 `requirements.lock`、`nonebot/media_parser/requirements.txt` 与 `requirements-dev.txt`，运行 `nonebot/tests` 全部 pytest 用例。
- 安全与依赖自动化：新增 `.github/workflows/codeql.yml` 扫描 Python 与 JavaScript/TypeScript，覆盖 PR、`main` 推送与每周计划；新增 `.github/dependabot.yml` 每周检查 pip、npm 与 GitHub Actions 更新。
- 依赖：`requirements.lock` 新增 `python-docx`、`python-pptx`、`openpyxl`、`XlsxWriter`、`lxml`、`et-xmlfile`，用于文档生成；新增 `pypdf`，用于文本型 PDF 课表导入（缺失时显式降级）。
- 课表导入：ICS 支持有界展开重复日程，覆盖 `RRULE`（DAILY/WEEKLY/MONTHLY/YEARLY，含 INTERVAL/COUNT/UNTIL 与每周 BYDAY）、`RDATE` 与 `EXDATE`（按开始时刻精确匹配，值类型需与 DTSTART 一致）；每个系列最多 500 次且不超过 DTSTART 后 366 天，触及上限时返回截断警告。实例 `source_id` 由 UID 与开始时刻确定，重新导入同一 ICS 会更新实例并清理该 UID 的过期实例；不支持的规则（如 BYSETPOS、MONTHLY+BYDAY）整条跳过并给出警告，不会误导入为单条日程。
- 课表导入：新增文本型 PDF 导入（可选依赖 `pypdf`）。PDF 每行须为 `YYYY-MM-DD HH:MM HH:MM 标题[ | 地点]`（日期也接受 `/`，地点可用 `|`、制表符或两个以上空格分隔），标题与地点各最多 120 字符；文件上限 5 MB、最多 20 页、提取文本不超过 1,000,000 字符，加密 PDF 与缺少 `%PDF-` 文件头的内容会被拒绝。无法识别的行计入警告并继续，零条有效日程时报错；扫描件/图片型 PDF 明确不支持，不会伪造日程。缺少 `pypdf` 时格式列表标记不可用，导入返回 503。

### 修复与加固

- 管理面板 v2 恢复侧栏「外部服务 → 游戏账号控制台」入口：按当前访问页面协议与主机名打开 `:8765/app` 的 gsuid_core WebConsole，新窗口并带 `noopener noreferrer`；该外链不进入一级导航契约。
- B站来源风控暂停：改为固定 6 小时冷却（`source_stop_until`），重复风控报告不延长截止时间；到期后下一次轮询自动清除暂停并探测，仍可通过 `BILI_RESUME_SOURCE=true` 重启立即恢复。
- 天气实况卡：和风 v1 的 `humidity` 是 0–1 的比例，改为按百分比显示（0.8 → 80%）；能见度按接口单位从米换算为千米并保留一位小数（30040 m → 30.0 km）；补上风向 compass 代码的中文映射，并保留风速的真实单位。
- 面板概览：补上「p95 延迟」与「消息速率」的真实数据源。LLM 调用按日记录延迟直方图，概览 API 返回 p95；收发计数保留最近两小时采样，按窗口计算每分钟速率；前端两个 KPI 不再显示空壳。
- 图片预算改为图片规范化成功后再扣额，处理失败的图片不再消耗额度；预算、记忆设置与助手存储读取损坏时写 warning 日志，但仍保持原有默认值/降级行为。
- 管理面板可访问性与导航：新增「跳到主要内容」、移动端导航焦点陷阱/滚动锁定/关闭后焦点返回、Listbox 首字母定位与 `aria-activedescendant`、ContextMenu 焦点返回、Toast 去重与数量上限；记忆页 QQ 号输入改为可搜索的 Combobox；概览失败分区可打开详情抽屉并重试，不再用 0 或缓存冒充数据。
- 发布流程：校验已提交的 `nonebot/web/dist`（含 `build.json`）与 `contract.json`；Web CI 在构建后恢复已提交的 `build.json` 再比对，避免构建时间戳造成假差异。

## [0.1.0rc1] - 2026-11-22

### 新增

- 管理面板「链接解析」：改为「通用设置 + 18 个平台」标签页，通用设置固定在最前；Cookie / 登录凭据移入平台面板，B 站支持粘贴 Cookie/JSON 与扫码，小红书新增独立回环容器扫码登录（令牌保护、单活跃会话、原子保存，浏览器不返回 Cookie 明文）。
- 卡片排版改版：天气实况/预报、群话题（新模板 `group_topics_image.py`）、Epic（内嵌 `keyImages` 封面，领取链接只放随附文字）统一为状态卡 D 的浅色配色（`card_theme.py`）；`weather_service.fetch_view()` 返回结构化视图，`query()` 文字输出不变。
- 渲染服务分页规则：`<footer>` 与 `data-keep-with-prev` 块不单独开页；末页不足单页 1/4 时从上一页回挪；根元素带 `data-page-label` 时续页顶部显示「标签 · 第 2/3 页」。需重建渲染容器生效。
- Linux 一键部署：新增 `deploy-linux/install.sh` / `start.sh` / `stop.sh` / `status.sh`，默认用 Docker 跑 SnowLuma、systemd 跑 NoneBot/面板/gsuid；安装脚本创建 `.venv`、按 `requirements.lock` 安装依赖、复制缺失配置、生成 OneBot token 与 SnowLuma VNC 密码、执行迁移和面板初始化，并安装主 `qqbot.service`、面板/gsuid 单元及启动顺序 drop-in。
- SnowLuma 的 `docker/snowluma/` compose 模板纳入版本控制；`.gitignore` 只忽略仓库根 `snowluma/`，并忽略部署本地的 `docker/snowluma/.env.local`。模板默认把数据放在根 `snowluma/`、端口绑 `127.0.0.1`，支持 `BIND_ADDR` / `SNOWLUMA_DATA_DIR` / `SNOWLUMA_HOOK_AUTOLOAD` / `SNOWLUMA_IMAGE`；镜像 pull 失败但本地已缓存时安装继续。
- 管理面板「运行日志」：新增机器人运行日志 tail 查看，支持来源、行数、关键词、错误/解析错误/警告筛选和自动滚动；接口只读、白名单限定并自动掩码 Bearer/Key/Cookie 等敏感值。
- 管理面板首次启动引导：设置管理员密码后自动进入「Bot 基本设置」，用「上一步 / 下一步」分五步完成 Bot 名称、人格模板、模型设置、主人识别和超级管理员；步骤进度与完成状态写入 `nonebot/data/dashboard-onboarding.json`，完成或跳过后不再显示。
- 管理面板「模型设置」改为维护默认提供商的 base URL 与只写 API Key，并从上游 `/v1/models` 获取模型列表选择首选/次选；模型保存下一条回复生效，提供商保存需重启机器人。界面不再显示 `relay`/`echo-test` 条目名，Key 不回显、不进日志。
- 管理面板采用 PR #46 原型外壳：浮动 sidebar、sticky page-head、hero / CPU·内存·磁盘·Token KPI、卡片 tray、holy 左侧 sidebar 与移动抽屉；新会话默认韩式极简，已有本地保存的主题保持不变。卡片 tray 使用 4px outline，保留新拟物等主题自身的阴影。
- 管理面板「外观」：浅色/深色/跟随系统、默认 + 十一个 StyleKit 主题（macOS 毛玻璃/新拟物/吉卜力/水彩/沉浸摄影/韩式极简/着色器渐变/圣杯布局/北欧极简/液态玻璃/暗黑学院）、舒适/紧凑/宽松样式，以及内置/URL/上传背景与仅顶部/全屏切换；设置按设备保存在 localStorage。圣杯布局在桌面增加 240px 左栏 / 弹性主栏、sticky header 与 footer（右上导航已移除）；液态玻璃使用 SVG 边缘折射和实色阅读卡；着色器渐变使用实时 WebGL 场并带静态回退；沉浸摄影的自定义照片背景带慢速 Ken Burns；固定明暗主题会锁定明暗选择。
- 管理面板「主题设置」：外观弹层升级为四分区（主题预设/外观/背景/杂项配置），新增服务端命名预设（4 个内置 + 最多 50 个用户预设）与一键应用，以及圆角/侧边栏布局/图标颜色杂项；现有 localStorage 外观配置和背景上传保持兼容。
- 链接解析 B 站凭据：管理面板可直接粘贴 Cookie / JSON 或扫码登录导入 B 站凭据，二维码 2 分钟内可刷新；登录成功后面板显示已配置，解析器自动重载新凭据，无需重启机器人。

### 变更

- 灾害 B 卡（地震/台风/海啸）：印章与标题同行，去掉与数据无关的示意图和开发占位文字，改为三个关键数字；台风按真实经纬度绘制当前→预报位置；最小字号 16px；改走 `/render-card`，高度随内容。气象预警卡不变。
- 链接解析预览卡：转发内容拼成连续引用框并以竖条表示层级；网格图按格子实际像素裁切，行列距统一 8px；长正文按段落/句号分块。
- 服务器状态卡与日报/周报：资源卡等宽，均温移出圆环；磁盘路径中间省略；网络图标注时间窗；日报每章一块面板，表格数字列右对齐，百分比折线固定 0–100% 纵轴；默认页脚改为「本机容器渲染」。
- 达妮娅人格模板补充陪伴语义：睡前被要求陪伴时明确答应，不再用「我没说陪你」推开；「陪我睡」按陪伴入睡理解；安慰、陪伴场景放宽到 120 字。
- 原「解析日志」页更名为「运行日志」；解析事件保留为独立视图，并支持按报错/超阈值/提示筛选。
- 管理面板「Bot 基本情况」更名为「Bot 基本设置」，二级导航顺序调整为基本信息、人格模板、模型设置、主人识别、超级管理员、Token 消耗（Token 消耗移至最后）。
- 插件首次引导主按钮改为「完成并重启bot」：保存插件开关后直接重启机器人；「稍后设置」只保存，之后可手动重启。
- 管理面板主内容改为「概览 + 每个侧栏一级栏目一页」：概览保留 hero/KPI，栏目页只显示对应卡片并在页头显示栏目与分组；Bot 基本设置继续用二级导航，不再把所有栏目放在一个长页面。
- 圣杯布局移除右侧页内导航（context rail），主内容使用全宽；布局契约同步禁止恢复右侧导航。
- 管理面板「主人识别」移除身份识别开关：主人识别属于核心插件，身份识别始终生效；该栏只维护主人 QQ 号与称呼。

### 修复与加固

- 聊天回复：识别并去掉未加标签的自述计划（如 `Initial response:`），纯计划首轮不再落空历史；聊天客户端读超时默认 60s，可用 `LLM_TIMEOUT` 调整。
- 卡片次要文字与等级色在浅底上的对比度统一提高到 ≥ 4.5:1；台风卡不再把西移路径画成东北向；长正文不再被固定 1200 高度静默裁切。
- Windows 一键启动不再把 SnowLuma 固定为仓库根 `snowluma\`：支持 `-SnowLumaPath`、`SNOWLUMA_HOME` / `QQBOT_SNOWLUMA`、上级目录 `SnowLuma\`，并会在仓库根、`downloads\`、`tools\`、上级目录或 `%USERPROFILE%\Downloads` 找到 `SnowLuma-v2.4.2-win-x64.zip` 时自动解压；已有 `config\` / `data\` 保留。解析结果缓存到 `logs\snowluma-home.txt`，启停脚本都按该路径识别进程，修复 #55。
- 插件首次引导设置提前到面板进入时加载；完成 Bot 基本设置后立即弹出插件引导，不再等待运行状态和更新检查。
- 模型首选/次选状态文件被管理面板等外部进程改写后，机器人下一条回复会自动重读；不再需要重启才能应用新的首选/次选。
- 解析器：面板「解析日志」改为读取机器人数据目录中的 `data/media_parser/events.jsonl`；解析或发送失败会释放同链接/资源防抖，允许立即重试；防抖跳过写入「提示」事件；超过 20 MB 的原图自动改用已缓存的预览图，避免 QQ highway 323 导致原图图片发不出。
- B 站解析凭据改为原子写入（POSIX 0600）并按 mtime 自动重载：面板导入或扫码成功后，正在运行的解析器下一次请求即使用新 Cookie，不再需要重启；面板只更新 B 站 `cookies` 字段，不覆盖其他解析器设置，失败时保留原凭据。
- 着色器渐变主题的概览主按钮「查看运行详情」改用主题紫色底/白字，修复通用 `.btn-primary` 用半透明 `--paper` 作文字色导致的白底不可见。
- Windows 一键启动：若 `nonebot\.venv\Scripts\python.exe` 缺失，使用有效的 `runtime\python312\python.exe` 创建虚拟环境；若缓存解释器也缺失，才下载并校验固定版本的 python-build-standalone 3.12.13。不复用系统或 uv 的 Python；preflight 的 `-CheckOnly` 和 `-SkipInstall` 都不会下载。
- 若 `runtime\python312` 已存在但缺少 `python.exe`，脚本会在下载解压后停止；若缓存解释器存在但无法运行或不是 Python 3.12，则直接停止，不下载。请删除 `runtime\python312` 后重试；若虚拟环境也损坏，请一并删除 `nonebot\.venv`。

## [0.1.0b2] - 2026-11-19

首个公开 Beta 版本，汇总仓库自 2026-10-30 初始化以来的主要能力。当前版本重点是管理面板可用性、人格维护、B 站动态卡片和运维安全。

### 新增

- 管理面板「运行状态 → Bot 更新」：检查远端提交，使用 `git pull --ff-only` 更新，成功后重启机器人；拒绝脏工作区和非快进场景，不执行 `git clean`。
- B 站视频动态订阅卡片：在标题下方绘制视频封面，下载失败时保留纯文字卡片。
- 服务器状态检测总开关：关闭后暂停自动采样、服务探测、告警、报表和手动检测，保留历史数据，可重新开启。
- 管理面板单栏目视图：侧栏一次只显示选中栏目，支持 `#persona` 等深链接、前进后退和未保存内容保留。
- 「Bot 基本情况」二级导航：整合基本信息、人格模板、Token 消耗、主人识别和超级管理员。
- 人格模板工作流：预设复制到持久化的 `current.jinja2`，提供原始正文编辑器、语法校验、原子保存和覆盖确认。
- 首次登录密码设置、面板登录会话持久化、面板密码修改和 RAG 索引重建入口。
- Windows 启动批处理入口、启动日志中的面板地址、模型/身份配置的启动握手信息。
- 天气、灾害预警、游戏活动、Epic、B 站订阅、表情包、链接解析、知识库、长期记忆和 gsuid_core 接入。
- 服务器状态卡、Proxmox VE 集群卡、日报/周报、告警和解析器缓存统计。

### 变更

- 侧栏按 Bot 设置优先排序：Bot 基本情况、表情包、用户记忆、群聊话题、服务器状态，然后是其他机器人功能和运维项。
- 配置与敏感数据改为模板/忽略文件；生产账号、令牌、内网地址、Cookie 和运行数据不进入提交树。
- 文档补充 Playwright 渲染服务的可选启动命令；首次部署不会自动安装或启动渲染服务。
- 版本显示统一从 `nonebot/app_version.py` 注入面板，README 同步标注 beta 版本。

### 修复与加固

- 修复面板登录态在刷新或重启后丢失、解析日志页重复 id、SnowLuma 回环探测和解析器面板仲裁开关等问题。
- 解析器补充阶段耗时、错误分类、B 站凭据快照、下载备用节点和视频封面下载边界。
- B 站订阅更新为只读面板视图、原子状态库和会话级投递控制。
- 更新接口要求管理员会话、同源和 CSRF 校验；更新完成后只重启机器人，面板进程需单独重启。
- 保留被 Git 忽略的 `current.jinja2`、私有 `models.yml`、模板变量和 `nonebot/data/`，升级时不会被覆盖。

### 当前限制

- Playwright 渲染服务需要 Docker 手动构建和启动；Windows 启动脚本不包含它。
- 面板更新不会自动执行 `pip install` 或数据库迁移，依赖锁或迁移脚本变化时会提示。
- 面板进程不会随 Bot 自动重启；面板代码的新版本需重启面板后生效。

## 历史建设节点

### 2026-10-30：仓库基础与首批能力

- 初始化 NoneBot2 + MuiceBot + SnowLuma 仓库、测试、面板依赖和运维脚本。
- 建立管理面板、解析器筛选/批量开关、Linux systemd 重启和登录会话恢复。
- 完成解析卡片渲染主题、独立发送、小红书无水印/HEIC/视频流支持、解析日志和 Token 统计。
- 将 `.help` 改为图片菜单，并修复宿主/容器路径和异常吞掉发送的问题。

### 2026-10-31：解析器扩展与研究

- 补充 Twitter 作者头像、纯文字推文和英文排版处理。
- 完成 Endfield 研究、客户端、卡片、订阅和面板接入；该内置集成后来在 2026-11-18 退役，保留研究文档。
- 增加解析器并发下载和阶段性能测试。

### 2026-11-03 至 2026-11-07：服务器同步与运维功能

- 同步并脱敏服务器工作区代码，部署配置改为模板，避免真实内网地址进入仓库。
- 合入游戏活动、灾害预警、媒体解析和状态监控更新。

### 2026-11-11：解析器性能与稳定性

- 增加解析阶段耗时、仲裁开关和面板仲裁配置修复。

### 2026-11-18：订阅、表情包与面板扩展

- 加入 B 站动态订阅插件、卡片渲染、订阅运行时、只读面板视图和接收目标配置。
- 加入表情包学习队列、图片理解、长期记忆和模型首选/故障切换。
- 加入 Proxmox VE 集群状态卡、报表横幅、面板配置项和 bot 名称设置。
- 接入 gsuid_core 部署脚手架；清理历史敏感示例、过时 NapCat/AxonHub 引用和本地产物。
- 退役内置 Endfield 集成，保留上游研究资料。

### 2026-11-19：首个 Beta 收尾

- 完成面板首次登录、RAG 重建、Windows 启动入口和人格模板选择/正文编辑。
- 将面板改为按栏目切换，整合 Bot 设置并加入服务器状态总开关。
- 为 B 站视频动态加入封面，加入受控 Bot 更新入口。
- 定义 `V0.1 BETA2` / `0.1.0b2` 发布版本。

---

完整的变更提交可通过 Git 历史查看；本文件按功能和运维阶段汇总，不逐条复制提交信息。
