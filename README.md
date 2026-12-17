# HotaruBot-Frontend（`astrbot_plugin_bdon`）

《BanG Dream! Our Notes》全功能 AstrBot 插件（当前版本 `v1.12.0`，兼容 AstrBot `>= 4.5.0`）。提供歌曲、2D 谱面、卡牌、支援卡、贴纸、四格漫画、活动、卡池、图鉴、模拟抽卡、玩家资料卡、歌曲分数排行、激奏舞台排行、实时/历史活动榜线、游戏公告与 ournotes-deck 智能组卡查询。

> **前后端分工**：本插件是 HotaruBot 架构中的**前端薄客户端**——负责聊天指令解析、本地 MasterData 同步与检索、HTML 排版与生图（通过 AstrBot `html_render` / `t2i`）；实时查询、绑定、加密存档与组卡计算通过 HTTP 契约调用后端 `ournotes-cloud`（`HotaruBot-Backend` 仓库）。

> **HotaruBot** Designed by yonglanws。感谢 [StarMoe](https://github.com/StarMoe-org)、[luoxiadesu/moenotes-chart-renderer](https://github.com/luoxiadesu/moenotes-chart-renderer)、[ournotes-deck](https://github.com/StarMoe-org/ournotes-deck) 与 [AstrBot](https://github.com/AstrBotDevs/AstrBot) 等社区项目的支持，详见文末[致谢与关联项目](#7-致谢与关联项目)。

---

## 1. 功能概览与数据来源

| 能力分类 | 核心指令 | 数据与运行依赖 |
|---|---|---|
| **本地静态图鉴** | `查歌`、`查曲绘`、`查谱面`、`查卡`、`查支援卡`、`card`/`scard`、`查贴纸`、`查漫画`、`查活动`、`活动一览`、`查卡池`、`模拟抽卡`、`重置抽卡`、`查图鉴`、`帮助` | 本地 MasterData（77 张表）+ `assets.bdon.moe` 素材，**无需后端** |
| **公开在线查询** | `查资料`（`查名片`）、`名片原图`、`绑定存档`、`解绑存档`、`查卡组` | 优先走后端 `ournotes-cloud`；未配置 `cloud_base` 时，`查资料`/`名片原图`/`查卡组` 可退化直连 Open Platform（`moenotes_client_secret`） |
| **云端专属查询** | `查排位`、`查激奏舞台排行`、`查排行`、`查榜`、`公告`、`同步榜线活动` | **必须配置 `cloud_base`**；歌曲榜与激奏舞台榜优先渲染图片（失败回退纯文本），激奏舞台榜默认选择当前赛季并可筛名次/乐队；`查排行` 查询激奏舞台个人排名与附近 11 名（支持 `我`/`uN`/资料 ID、区服、乐队与赛季）；`查榜` 整合实时榜线与 `5m`/`1h`/`1d` 历史走势曲线，不可用或缺档时自动以实时快照补齐 |
| **私有存档与组卡** | `查歌曲进度`、`组卡`、`挑战组卡`、`长草组卡`、`组卡歌曲`、`组卡活动`、`组卡结果` | **必须配置 `cloud_base`** + 后端独立属主核验通过；授权后绑定或首次查询自动导入存档，StarMoe Box 重新上传且云端检测到版本变化时下一次查询/组卡自动更新快照，`查歌曲进度` 仅私聊，`组卡`/`挑战组卡`/`长草组卡`/`组卡结果` 支持私聊或群聊（群聊结果公开可见），`组卡歌曲`/`组卡活动` 为公开查询 |

---

## 2. 安装与接入

1. 将整个 `astrbot_plugin_bdon` 目录放入 AstrBot 插件目录（通常为 `data/plugins/`）。
2. 确认 Python 依赖（见 [requirements.txt](requirements.txt)）：`aiohttp`、`Jinja2`、`Pillow`（未安装 Pillow 时原图缓存与转码退回 WebP）。
3. 确认 AstrBot 主配置中的 `t2i_endpoint` 指向可用的生图服务，且**渲染服务所在主机能够访问 `assets.bdon.moe`**。
4. 在 AstrBot WebUI 中按需配置 `cloud_base`、`cloud_api_key`（或直连的 `moenotes_client_secret`），重载插件。
5. 发送 `查歌 迷星叫` 与 `帮助` 验证基本功能。首次启动会自动并行同步 4 个区服的 MasterData。

---

## 3. 指令速查

**通用格式**：`[/|!] [区服前缀] <指令> [关键词 / ID]`（默认不要求斜杠前缀，英文指令带词边界检查，命中后自动截断事件不传给 LLM）。

### 3.1 区服前缀

| 区服 | 支持前缀 | 展示语言 |
|---|---|---|
| 繁中服（TW/HK/MO） | 省略或 `cn`（默认） | 简体中文 |
| 繁中服（TW/HK/MO） | `tw`、`hk`、`繁中`、`繁中服`、`港台`、`港台服`、`台服`、`港服`、`港澳台` | 繁体中文 |
| 日服 | `jp`、`日服`、`日` | 日文 |
| 韩服 | `kr`、`韩服`、`韓服`、`韩`、`韓` | 繁体中文 |
| 国际服 | `en`、`国际服`、`國際服`、`全球服`、`global` | 繁体中文 |

### 3.2 完整指令表

> 发送 `<任意指令> help`（或 `-h` / `--help` / `?`）可查看该指令的文字用法说明，无需预先同步数据。

| 指令 | 常用别名 | 说明与示例 |
|---|---|---|
| `查歌` | `查曲`、`歌曲`、`song`、`music`、`查bpm` | 歌曲详情（BPM/时长/NPS/技能覆盖率/激奏分段/得分与连击奖励）或列表：`查歌 迷星叫`、`jp查歌 1` |
| `查曲绘` | `曲绘` | 唯一匹配发原图，多匹配发列表：`查曲绘 迷星叫` |
| `查谱面` | `查谱`、`谱面`、`谱面预览`、`铺面` | 2D 24 轨谱面预览（难度 `EZ`/`NM`/`HD`/`EX` 或 `1–4`，不支持 `ma`/`apd`）：`查谱面 迷星叫 ex`、`查谱面 迷星叫 1` |
| `查卡` | `查牌`、`查卡牌`、`看卡`、`卡牌列表`、`cards` | 卡面详情（满破三围/养成材料/Lv.1–5 技能）或列表：`查卡 高松灯`、`查卡 SSR` |
| `查支援卡` | `查支援`、`查snap`、`看支援卡` | Snap 卡面与联动技能详情：`查支援卡 好想成为人类` |
| `card` / `scard` | `卡面`、`支援卡面` | 按 ID 直发成员卡或支援卡原图：`card 64`、`jp scard 12` |
| `查贴纸` | `查貼圖`、`查表情`、`查表情包` | 单条发 PNG 原图，多条发 5 列网格：`查贴纸 灯` |
| `查漫画` | `查四格`、`查四格漫画` | 单条发原图，多条发 4 列网格：`查漫画 高松灯` |
| `查活动` | `活动`、`event` | 活动主视觉、加成、奖励与挑战曲；支持 `当期`/`上期`/`下期`：`查活动`、`查活动 上期` |
| `活动一览` | `活动列表` | 按时间倒序展示全部活动：`活动一览` |
| `查卡池` | `查转蛋`、`卡池`、`招募`、`gacha` | 卡池概率、Pick Up 占比与阶梯/天气演出：`查卡池`、`查卡池 15` |
| `模拟抽卡` | `十连`、`10连`、`单抽`、`抽卡`、`模拟招募` | 按真实权重模拟单抽/十连（结果按用户+卡池持久化）：`十连`、`模拟抽卡 #15 10` |
| `重置抽卡` | `重置抽数`、`清空抽卡` | 清零指定卡池（不填为当前卡池）的模拟抽数：`重置抽卡`、`重置抽卡 招募` |
| `查图鉴` | `[区服]图鉴`（裸 `图鉴` 需带区服前缀） | 资料库统计总览，可接子类直达列表：`查图鉴`、`查图鉴 歌曲`、`cn图鉴 卡池` |
| `查资料` | `查名片`、`个人信息`、`个人中心`、`profile` | 1160×688 单页玩家资料卡（带 ID 或用已绑定书签）：`查资料 21119987976`、`查名片` |
| `名片原图` | `资料卡图`、`profilecard` | 玩家自制名片原图（可指定页码）：`名片原图 21119987976 2` |
| `绑定存档` | `绑定`、`bind` | 私聊发送 `绑定` 直接获取 MoeNotes 配对链接与验证码（网页选择存档并确认，自动绑定并导入）；`绑定列表` 查看槽位；`绑定 资料ID` 只保存公开资料书签。回复保持精简，类似 Haruki |
| `解绑存档` | `解绑` | 解绑指定槽位/资料 ID（多槽位时不填参数会列出槽位供选择，`解绑存档 全部` 清空当前范围；同步删除云端快照，但不撤销平台授权） |
| `查歌曲进度` | `歌曲进度`、`打歌进度`、`progress` | 私聊查看已配对存档的四难度通关 / FC / AP 统计；尚未导入或云端存档版本已更新时自动导入 |
| `查排位` | `歌曲排位`、`查歌曲排位`、`music-ranking` | 查询指定歌曲公开分数榜，按分数降序显示并列名次；支持歌曲名或 musicID，图片最多展示 100 条且隐藏玩家身份，渲染失败回退纯文本：`查排位 迷星叫`、`jp 查排位 100001` |
| `查激奏舞台排行` | `激奏舞台排行`、`查激奏排行`、`arena-ranking` | 查询公开 Arena 榜，默认当前赛季前 10 名；可指定 `seasonID`、连续名次范围（最多 100 名）及乐队名/`bandId=N`。未选乐队不传 `bandId`，`bandId=0` 则是显式筛选；图片优先、失败回退纯文本，玩家名隐藏：`查激奏舞台排行`、`jp 查激奏舞台排行 2 1-20 bandId=0` |
| `查排行` | `个人排行`、`查我的排行`、`my-ranking` | 查询激奏舞台个人排名与附近名次窗口：`查排行 tw 激奏 我`、`查排行 激奏 u2 MyGO S2`、`查排行 tw 激奏 21119987976 bandId=1`。省略目标时默认本人主号；省略乐队时按资料收藏成员所在乐队（无则 `bandId=1`）；图片展示头像、玩家 Rank、积分与距前一名分差，失败回退文本。云端默认使用 Haneoka 公开查询（`ARENA_LOOKUP_BASE`，默认 `https://haneoka.org`，置空可关闭） |
| `查榜` | `榜线`、`查线`、`sk线`、`榜线历史`、`查线历史`、`ranking` | 活动榜线与时间轴平滑曲线（默认 34 档，图最多 40 档，末尾可接 `5m`/`1h`/`1d` 切换粒度，失败转最多 100 档文本）：`sk线 当期 1-10,1k`、`查榜 当期 100 5m` |
| `公告` | `通知`、`announcements` | 游戏公告（`ALL` / `OPENING_EVENTS` / `BUG`）：`公告 BUG` |
| `查卡组` | `活动卡组`、`event-deck` | 查询玩家在指定活动使用的卡组：`查卡组 上期 <playerId>` |
| `组卡` | `组队`、`deck` | `组卡 迷星叫`：默认主号、EX，有当期活动按 PT，否则按得分；私聊/群聊可用（群聊结果公开可见）。裸 `组卡` 显示简短用法 |
| `挑战组卡` | `挑战组队`、`deck-challenge` | 简写 `组卡 挑战`；当期只有一首挑战曲时自动选择，也可自行指定歌曲 |
| `长草组卡` | `综合力组卡`、`deck-power` | 简写 `组卡 综合力`；按最高综合力组队，无需歌曲 |
| `组卡说明` | `组卡 说明`、`组卡帮助`、`deck-guide` | 高级条件与结果判读：目标、场地、判定、计算时间、卡牌限制、多曲对比等 |
| `组卡歌曲` / `组卡活动` | `组卡 歌曲` / `组卡 活动`、`deck-songs` / `deck-events` | 查询可组卡歌曲或活动；`组卡 歌曲 迷星叫` 可筛选 |
| `组卡结果` | `组卡 结果`、`组卡查询`、`deck-result` | 组卡完成后自动发送结果；仍可手动查看本人最近提交，`jp 组卡结果` 限日服，保留 `组卡结果 <任务ID>` 查询旧任务 |
| `帮助` | `help`、`说明` | 默认常用指令图；`帮助 全部` 查看完整列表；`帮助 组卡` 或 `组卡 help` 查看简明用法 |
| `同步数据` | `同步masterdata` | **管理员**强制全量同步 4 区服 MasterData 并清谱面缓存 |
| `同步榜线活动` | `榜线同步`、`ranking-sync` | **管理员**将活动日历导入后端 `moenotes-ranking` |

> **搜索提示**：支持中/繁/日/英/韩、数字 ID、`#短编号`、角色别名（[res/character_aliases.json](res/character_aliases.json)）以及多关键词空格组合；列表不带关键词时，歌曲/卡牌/支援卡默认显示最近 20 条。

---

## 4. 插件配置（`_conf_schema.json`）

配置表单定义在 [_conf_schema.json](_conf_schema.json)，在 AstrBot WebUI 中管理。**切勿泄露 `cloud_api_key` 与 `moenotes_client_secret`。**

### 后端与玩家资料

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `cloud_base` | 空 | `ournotes-cloud` 地址（如 `http://127.0.0.1:8081`）；填写后解锁歌曲/激奏排行、榜线、公告、组卡与云端资料 |
| `cloud_api_key` | 空 | 对应后端 `CLOUD_API_KEY`（Bearer Token） |
| `cloud_timeout` | `20` | 云端请求超时（秒，3–120） |
| `moenotes_client_id` | 空 | Open Platform Client ID，用于拼接授权邀请链接 |
| `invite_base` | `https://bdon.moe/account` | 云端未返回邀请链接时的本地拼接前缀；同时用于校验一次性绑定链接的账号页域名/路径（需与云端 `OPEN_PLATFORM_INVITE` 一致） |
| `moenotes_client_secret` | 空 | Open Platform Secret；`cloud_base` 为空时用于直连查询公开资料 |
| `moenotes_api_base` | `https://passport.bdon.moe/api/open/v1` | Open Platform 接口地址 |
| `moenotes_timeout` | `25` | Open Platform 请求超时（秒） |
| `profile_cache_minutes` | `10` | 玩家资料与名片背景缓存（分钟） |
| `save_cache_minutes` | `10` | 存档派生摘要内存缓存（分钟） |
| `profile_cooldown_seconds` | `10` | 同一用户资料查询最小间隔（秒，0 关闭） |
| `profile_public_card_fallback` | `true` | Open Platform 名片接口不可用时使用公开榜线兜底背景 |

### 榜线与组卡

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `ranking_show_names` | `false` | 榜线图是否显示玩家名（仅实时快照兜底有效；历史采样不含玩家名） |
| `deck_vip_rank` | `1` | 组卡计算的 VIP Rank（1–21） |
| `deck_image` | `true` | 组卡完成后直接发结果图，渲染失败降级为纯文本 |
| `deck_wait_seconds` | `20` | 提交组卡后前台等待秒数（0–120；0 表示立即返回，未完成时后台继续等待并自动发送结果） |
| `deck_render_width` | `1200` | 组卡结果图宽度（像素，720–1440） |
| `deck_render_scale` | `high` | 组卡图清晰度（`normal` / `high` / `ultra`） |

### 同步、素材与渲染

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `auto_sync` / `sync_on_startup` | `true` / `true` | 自动同步总开关与启动检查更新 |
| `sync_check_interval_minutes` / `sync_hour` | `30` / `4` | 定期轮询间隔（分钟）与每日全量校验小时（固定 `:30` 执行） |
| `default_region` | `cn` | 未指定区服前缀时的全局默认区服：`cn`/`tw`/`hk`（繁中服，`cn` 用简体数据、`tw`/`hk` 用繁体）、`jp`、`kr`、`en`；用户「默认区服」个人偏好优先 |
| `asset_base` / `data_source_bases` | `assets.bdon.moe` / GitHub→Raw→jsDelivr | 游戏素材站点与 MasterData 下载源 |
| `render_endpoint` | 空 | 可选：AstrBot 内置 `html_render` 失败时的直连 `t2i` 回退地址 |
| `render_timeout` / `image_timeout` / `sync_timeout` | `120` / `120` / `60` | 渲染、原图/谱面下载、数据表下载超时（秒） |
| `render_metrics_enabled` / `render_metrics_port` | `false` / `9469` | 是否在 `127.0.0.1` 暴露本机渲染 Prometheus `/metrics` |
| `qq_official_buttons` | `true` | QQ 官方机器人群聊/单聊的绑定引导、账号列表、默认区服与快捷操作是否附带 Markdown 与按钮（未开通权限时自动降级为纯文本） |

---

## 5. 与后端的联动与安全边界

1. **认证与作用域透传（`bdon/owner.py`）**：
   前端从 AstrBot 事件提取适配器、Bot 与发送者信息，通过 `X-BDON-Platform`（`bot:<28位hex>`）、`X-BDON-Sender`、`X-BDON-Region` 与 `X-BDON-Audience`（`public` / `private` / `group`）传给 `ournotes-cloud`。存档自动导入、`查歌曲进度` 等私有操作严格限制在私聊；组卡接口允许 `group` 作用域，但仅针对同一发送者的已核验存档，且仍会在获取及发送结果前多次校验 `SaveAccess` 版本锁。
2. **公开绑定 vs 存档核验**：
   `绑定 资料ID` 仅保存公开资料书签；使用 `查歌曲进度` 与 `组卡` 需先用 StarMoe Box 上传存档，并私聊发送「绑定」获取一次性链接，在 <https://bdon.moe/account> 选择存档、输入六位验证码确认。这是唯一的存档配对入口，旧的“账号页手动授权”不会建立聊天身份与存档的 proof，不要再使用。云端核验属主后会自动绑定并尝试导入存档，无需单独发送导入指令；首次绑定公开资料且只绑定了一个区服时，会自动将该区服设为默认区服。同一持有人之后在 StarMoe Box 重新上传存档时，云端 `verify-owner` 会返回新的 `saveVersion`，下一次私聊 `查资料`/`查歌曲进度`/`组卡` 会自动识别 stale 并重新导入快照，无需重新绑定或手动刷新。后端配置 `OWNER_VERIFIER_MODE=starmoe` 时启用私聊一次性配对与核验，未启用核验源时私有功能会统一提示无法配对，不影响所有公开功能与本地图鉴。链接和验证码只应保留在原私聊，不要转发或截图分享。
   私聊发送 `绑定列表` 时，插件会探测每个槽位的存档状态并在配对后自动导入，显示标签（`存档已导入` / `已配对·待导入` / `存档未配对` / `存档核验不可用`），并按状态给出「绑定」「查歌曲进度」「组卡」等下一步按钮；展示标签有 60 秒短期缓存，绑定/解绑/切换主号/配对完成时会立即失效，真实查询与组卡仍每次实时核验。`查资料` 在群聊也会按发送者本人已绑定账号加载存档派生字段（角色 Rank / 乐队评级 / 歌曲达成），但群聊只读取已导入快照，不会触发下载或自动导入；导入与库存仍仅私聊。数值 QQ 发送者统一使用稳定 `qq` 身份，不因适配器或消息场景变化丢失绑定。`默认区服 tw`/`cn` 选择的简繁脚本会保存在插件数据目录，重启后仍保留。重复发送「绑定」/「绑定 MoeNotes」会复用当前私聊会话中的有效链接与验证码；`解绑存档 <资料ID>` 在多个区服同时存在该 ID 时会先要求加区服前缀或选择槽位。
3. **实时/历史榜线无缝兜底**：
   `查榜` 优先请求后端 `GET /v1/ranking/events/{region}/{eventID}/line`；遇 502/503/504 或存在 `missing: true` 档位时，前端会在 2 秒预算内自动向 `/v1/event/{region}/{eventID}/ranking` 拉取一次实时快照补齐当前显示。
4. **渲染与资源缓存**：
   - MasterData 通过 GitHub `If-None-Match` + 树 diff 增量同步 77 张表（10 必需 + 67 可选），仅在 `resource_version` 变化时清理谱面 JSON 缓存。
   - Jinja2 模板内嵌 Noto Sans SC 可变字体子集（`res/noto-subset.b64.txt`）与图标 data URI，通过 `AstrBotRenderService` 截图，并按模板与 MasterData 版本缓存结果（组卡与模拟抽卡不缓存）。

---

## 6. 目录结构与本地测试

```text
astrbot_plugin_bdon/
├── main.py                  # 插件入口、指令正则路由、调度与业务流程
├── metadata.yaml            # 插件元数据（v1.12.0）
├── _conf_schema.json        # AstrBot WebUI 配置表单
├── res/                     # 角色别名、内嵌 WOFF2 字体子集、属性/稀有度图标
├── bdon/
│   ├── cloud.py / owner.py  # ournotes-cloud 异步客户端与 X-BDON-* 作用域校验
│   ├── profile.py / save.py / progression.py  # 资料直连客户端、内存存档解析与段位映射
│   ├── masterdata.py / models.py / search.py / aliases.py / params.py
│   ├── chart.py / chartsheet.py / gacha.py / skills.py / calendar.py / deck.py
│   ├── render.py / render_metrics.py / icons.py / assets.py / constants.py / help.py
│   └── templates/           # 5 个共享模板（base/_macros/_gacha_styles/_thumb_styles/_public_ranking_styles）+ 22 个页面模板
└── tests/                   # pytest 单元测试与字体/图标/样本生成脚本
```

常用测试命令（无需完整 AstrBot 环境）：

```bash
# 运行全部单元测试
pytest tests -v

# 仅运行指令与别名校验
pytest tests/test_commands.py -v

# 渲染示例页面到 tests/output/
python tests/render_samples.py tw

# 重建内嵌字体子集（需 fonttools 与 brotli）
python tests/build_font.py
```

---

## 7. 致谢与关联项目

本插件的完成离不开以下开源项目、社区服务与作者的贡献，谨此一并致谢：

| 项目 / 服务 | 地址 | 许可协议 | 关联与致谢说明 |
|---|---|---|---|
| **StarMoe / bdon.moe** | [StarMoe-org/moenotes](https://github.com/StarMoe-org/moenotes) · [bdon.moe](https://bdon.moe) | — | 参考其 Material 3 视觉规范、技能数值与词条文案；提供 StarMoe Open Platform 与 StarMoe Box 公开资料查询及存档授权能力 |
| **StarMoe MasterData & 素材** | [StarMoe-org/moenotes-masterdata](https://github.com/StarMoe-org/moenotes-masterdata) · `assets.bdon.moe` | — | 提供 4 区服 MasterData 数据表及卡面、曲绘、贴纸、四格漫画等游戏素材原图 |
| **moenotes-chart-renderer** | [luoxiadesu/moenotes-chart-renderer](https://github.com/luoxiadesu/moenotes-chart-renderer) | MIT | 移植与参考其 2D 24 轨谱面解析、物量/覆盖率统计与整谱分列竖向排版逻辑 |
| **ournotes-deck** | [StarMoe-org/ournotes-deck](https://github.com/StarMoe-org/ournotes-deck) | MIT OR Apache-2.0 | 提供智能组卡核心算法与搜索；所有组卡结果保留来源署名 `Deck search by ournotes-deck — https://github.com/StarMoe-org/ournotes-deck` |
| **AstrBot** | [AstrBotDevs/AstrBot](https://github.com/AstrBotDevs/AstrBot) | AGPL-3.0 | 提供机器人插件运行框架、事件调度、WebUI 配置表单与 `html_render` 生图通道 |
| **HotaruBot-Backend（`ournotes-cloud` / `moenotes-ranking`）** | 配套后端服务 | — | 负责统一缓存、账号绑定、AES-GCM 存档加密管理、榜线历史采样与 ournotes-deck 组卡任务队列调度 |

> **版权说明**：游戏内文字、MasterData、卡面与曲绘等原图版权归 **StarMoe** 与游戏权利方所有，仅用于社区非商业查阅与展示。

---

## 8. 许可证

- 本插件代码采用 **GPL-3.0** 许可（见 [LICENSE](LICENSE)）。
- 谱面解析与排版逻辑移植自 [luoxiadesu/moenotes-chart-renderer](https://github.com/luoxiadesu/moenotes-chart-renderer)（MIT）；组卡功能使用 ournotes-deck（MIT OR Apache-2.0），结果保留来源署名：`Deck search by ournotes-deck — https://github.com/StarMoe-org/ournotes-deck`。
- 游戏素材、MasterData 与原图版权归 StarMoe 与游戏权利方所有。
