# HotaruBot-Frontend — Agent Guidelines（插件仓库）

本文件只覆盖插件仓库 `astrbot_plugin_bdon`。云端（`ournotes-cloud`）的架构、缓存、队列、
存档与安全规则见 `D:/Users/桌面/mzkbot/HotaruBot/AGENTS.md`；两边冲突时以云端契约为准，
并在同一次改动里同步两边文档。

---

## 1. 定位与仓库关系

- 本仓库是 **AstrBot Star 插件**，负责：指令解析、MasterData 下载/缓存、Jinja2 页面、
  图片渲染、聊天投递、组卡结果展示。
- 云端在本仓库之外：`D:/Users/桌面/mzkbot/HotaruBot`（Go）。插件优先通过
  `cloud_base` + `cloud_api_key` 调 cloud 的 `/v1/*`，契约见
  `D:/Users/桌面/mzkbot/HotaruBot/docs/api.md`；未配置 cloud 时，资料/进度/查卡组可直连
  Open Platform（`moenotes_client_secret`），榜线/公告/组卡/存档自动导入仍需要 cloud。
- 插件是**独立 git 仓库**，版本在 `metadata.yaml`（当前 `v1.13.0`），
  变更记录在 `CHANGELOG.md`；不要把它当成云端仓库的子目录。
- 渲染依赖 AstrBot 自带的 `html_render`（转发到 AstrBot 主配置的 `t2i_endpoint`）；
  `astrbot-t2i` 不在本仓库。
- 运行环境：AstrBot `>=4.5.0`；Python 依赖见 `requirements.txt`（`aiohttp`、`Jinja2`、
  `Pillow`；Pillow 缺失时 webp 不转 PNG）。

---

## 2. 插件结构

```text
astrbot_plugin_bdon/
├── main.py                     # 插件入口、指令正则、路由、渲染上下文
├── metadata.yaml               # 插件名/版本/作者/astrbot_version
├── _conf_schema.json           # AstrBot WebUI 配置表单（37 个键）
├── requirements.txt
├── README.md                   # 人类文档：功能、指令表、配置、渲染、测试
├── CHANGELOG.md
├── res/
│   ├── character_aliases.json  # 角色别名（搜索用）
│   ├── noto-subset.b64.txt     # 内嵌字体子集（提交这个）
│   ├── noto-ai.b64.txt         # 剧情总结 AI 页的 GB2312 扩展字体（提交这个）
│   ├── noto-subset.woff2       # 中间产物，被 .gitignore 忽略
│   ├── noto-ai.woff2           # 中间产物，被 .gitignore 忽略
│   └── icons/                  # 稀有度/属性 PNG，运行时转 data URI
├── bdon/
│   ├── constants.py            # region、简繁、属性、别名表、表清单
│   ├── assets.py               # 素材 URL 构造 + 公网 URL 校验
│   ├── render.py               # Jinja2 + AstrBot html_render + 直连回退
│   ├── icons.py                # 图标 → data URI
│   ├── masterdata.py           # 下载、版本检查、增量同步
│   ├── models.py               # MasterData → 视图模型、卡池概率、图鉴统计
│   ├── search.py               # 关键词/别名/模糊匹配
│   ├── chart.py / chartsheet.py# 谱面解析与 2D 排版
│   ├── gacha.py                # 模拟抽卡与按用户保存的抽数
│   ├── profile.py              # Open Platform 资料/编队/绑定
│   ├── save.py                 # 存档解析（只在内存）
│   ├── progression.py          # 乐队等级/评分、段位
│   ├── skills.py               # 技能模板与 Lv.1–5 数值
│   ├── aliases.py              # 角色别名加载
│   ├── cloud.py                # ournotes-cloud 异步客户端
│   ├── deck.py                 # 组卡参数、视图、文本兜底
│   ├── qq_buttons.py           # QQ 官机 Markdown + Keyboard 发送与多级降级
│   ├── binding_ui.py           # 绑定引导、槽位面板、默认区服与报错交互按钮构建
│   ├── story_summary.py        # 剧情站抓取、分话 LLM 总结、缓存与 AstrBot Provider 适配
│   └── templates/              # base.html + 4 个共享片段 + 36 个页面模板
└── tests/                      # pytest 单测 + 渲染/字重脚本
```

运行期数据目录由 `_data_dir()` 决定（`main.py:207-218`）：优先
`<AstrBot data>/plugin_data/astrbot_plugin_bdon`，旧版回退到 `StarTools.get_data_dir()`，
测试/直调回退到插件目录下的 `data/`。启动时会创建 `images/`、`charts/`、`profile_cards/`；
配置了 `render_endpoint` 时直连回退还会创建 `renders/`。运行中会写入 `gacha_state.json`
（抽卡记录）与 `profile_bindings.json`（旧绑定）。云端模式绑定以 cloud 为准。
`deck_history.json` 只保存最近任务引用（云端地址 + 发送者身份的摘要、区服、任务 ID、时间），
每个作用域/区服一条，最多 10,000 条、保留 7 天；插件重启后可继续查询，不能作为权限凭据。
`data/` 已被 `.gitignore` 忽略，不要提交。

---

## 3. 指令路由与别名表

### 3.1 解析规则

- 入口是 `@filter.regex(COMMAND_RE.pattern)`（`main.py:515`）。正则（`main.py:182-204`）：

  ```text
  ^[/／!！]?\s*(?:(?P<region>...)\s*)?(?P<cmd>...)(?P<args>[\s\S]*)$
  ```

  即：可选斜杠/感叹号、可选区服前缀、指令词、剩余参数；大小写不敏感。
- 英文指令词加 `(?![A-Za-z0-9_])` 词边界，`helpful`/`cardboard`/`eventually` 不会误触发
  （`main.py:189-194`）。
- 区服前缀来自 `REGION_ALIASES`（`bdon/constants.py:140-148`）；空前缀默认 `cn`
  （繁中服数据 + 简体文本），未知前缀也回退 `cn`（`bdon/constants.py:151-160`）。
- `cn` 只是输入前缀，提示语里会省略；其他前缀显示为 `jp ` / `tw ` 等（`main.py:221-230`）。
- 命中后先 `event.stop_event()`（同步指令在 `main.py:526`，其余在 `:546`），阻止事件继续
  传给 LLM/其他插件。
- **裸 `图鉴`/`圖鑑` 必须带区服前缀**，否则直接返回，避免与其他插件冲突
  （`main.py:537-543`）。

### 3.2 别名表

`COMMAND_ALIASES` 有 399 个触发词、54 个 kind；`ART_COMMANDS` 4 个、`SYNC_COMMANDS` 2 个
（另有 `RANKING_SYNC_COMMANDS` 5 个），均由 `bdon/commands.py` 的 `COMMAND_SPECS` 派生。第一列是
UI/帮助里的规范名（`KIND_COMMANDS`；模拟抽卡/重置/绑定等没有独立条目时用别名表首项）。
新增 kind 必须同时补 `KIND_LABELS`、`KIND_COMMANDS` 与 `bdon/help.py` 的 `HELP_TEXT`
（`tests/test_help.py` 会断言所有 kind 全覆盖）。

| 规范名 | kind | 别名 |
|---|---|---|
| 查歌 | `song` | 查曲、查歌曲、歌曲、song、music、看歌、看歌曲、查bpm |
| 查卡 | `card` | 查牌、查卡牌、查卡面、看卡、看卡面、卡牌列表、cards、card-list |
| 查支援卡 | `support` | 查支援、查snap、看支援卡 |
| 查活动 | `event` | 查活動、活动、活動、event |
| 剧情总结 | `story_summary` | 劇情總結、AI剧情总结、活动剧情、活動劇情、活动故事、活動故事、活动总结、活動總結、主线剧情、主線劇情、主线总结、主線總結、主线故事、主線故事、story-summary、event-story、main-story、mainstory |
| 活动一览 | `event_list` | 活動一覽、活动列表、活動列表 |
| 查贴纸 | `stamp` | 查貼紙、查貼圖、查表情、查表情包 |
| 查漫画 | `comic` | 查漫畫、查四格、查四格漫画、查四格漫畫 |
| 查曲绘 | `jacket` | 查曲繪、曲绘、曲繪 |
| 查谱面 | `chart` | 查譜面、查谱、查譜、谱面、譜面、谱面预览、譜面預覽、谱面查询、譜面查詢、铺面、鋪面、查铺面、查鋪面、铺面查询、鋪面查詢、铺面预览、鋪面預覽 |
| 查图鉴 | `catalog` | 查圖鑑、图鉴、圖鑑 |
| 查卡池 | `gacha` | 查轉蛋、查转蛋、查扭蛋、卡池、招募、转蛋、轉蛋、gacha |
| 模拟抽卡 | `gacha_sim` | 模擬抽卡、模拟招募、模擬招募、模拟十连、模擬十連、模拟单抽、模擬單抽、单抽、單抽、十连、十連、10连、10連、抽卡、抽一次 |
| 重置抽卡 | `gacha_reset` | 重置抽数、重置抽數、重置招募、清空抽卡、清空抽数、清空抽數 |
| 查资料 | `profile` | 查資料、查档、查檔、查名片、个人资料、個人資料、查个人信息、查個人信息、查profile、profile、个人信息、個人信息、个人中心、個人中心 |
| 名片原图 | `profile_card_raw` | 名片原圖、资料卡图、資料卡圖、profilecard |
| 绑定存档 | `bind_save` | 綁定存檔、绑定、綁定、bind |
| 解绑存档 | `unbind_save` | 解綁存檔、解绑、解綁 |
| 查歌曲进度 | `song_progress` | 查歌曲進度、歌曲进度、歌曲進度、打歌进度、打歌進度、打歌信息、progress |
| 查排位 | `song_ranking` | 歌曲排位、查歌曲排位、music-ranking |
| 查激奏舞台排行 | `arena_ranking` | 激奏舞台排行、查激奏排行、arena-ranking |
| 查排行 | `personal_ranking` | 个人排行、查我的排行、my-ranking |
| 查榜 | `ranking` | 榜线、榜線、查线、查線、sk线、sk線、ranking |
| 榜线历史 | `ranking_history` | 榜線歷史、查线历史、查線歷史、ranking-history |
| 公告 | `announcements` | 通知、announcements |
| 查卡组 | `event_deck` | 查卡組、活动卡组、活動卡組、event-deck |
| 组卡 | `deck` | 組卡、组队、組隊、deck |
| 挑战组卡 | `deck_challenge` | 挑戰組卡、挑战组队、挑戰組隊、deck-challenge |
| 长草组卡 | `deck_power` | 長草組卡、长草组队、長草組隊、综合力组卡、綜合力組卡、deck-power |
| 组卡歌曲 | `deck_songs` | 組卡歌曲、deck-songs |
| 组卡活动 | `deck_events` | 組卡活動、deck-events |
| 组卡说明 | `deck_guide` | 組卡說明、组卡帮助、組卡幫助、deck-guide |
| 组卡结果 | `deck_result` | 組卡結果、组卡查询、組卡查詢、deck-result |
| 帮助 | `help` | 說明、说明、help |
| card / scard | `card` / `support`（原图） | 卡面、支援卡面（`ART_COMMANDS`） |
| 同步数据 | —（同步） | 同步masterdata（`SYNC_COMMANDS`，仅管理员） |

图鉴子类 `CATALOG_SUBKINDS`（`main.py:135-179`）把 `查图鉴 歌曲` / `查图鉴 卡池` 等
映射到 `song` / `gacha` 等 kind；裸 `图鉴` 仍要求前缀。

### 3.3 路由顺序

`main.py:525-722` 的顺序是有意安排的，新增 kind 时不要插错位置：

1. **同步**：`SYNC_COMMANDS` → `_handle_sync`；非管理员直接拒绝（`main.py:725-728`）。
2. **绑定/解绑**：只碰绑定存储/cloud，不依赖 MasterData（`main.py:550-555`）。
3. **名片原图**：`_handle_profile_card_raw`（`main.py:564-569`）。
4. **在线查询**：`ranking` / `song_ranking` / `arena_ranking` / `personal_ranking` / `announcements` 走 cloud；`event_deck` 走
   `_get_online_client()`（cloud 或 Open Platform）。排行与公告为纯文本输出，`查榜` 与
   `查排位` / `查激奏舞台排行` / `查排行` 优先图片、渲染失败回退文本
   （`main.py:571-576`、`main.py` 中的在线查询分派、`bdon/profile.py:452-458`）。
5. **组卡**：`deck` / `deck_challenge` / `deck_power` / `deck_songs` / `deck_events` / `deck_result` / `deck_guide`（`main.py` 的组卡分派）。
6. **帮助**：不需要 MasterData，首次同步前也能出图（`main.py:585-599`）。
7. **原图**：`card` / `scard` / `卡面` / `支援卡面`（`main.py:601-606`）。
8. **资料/进度**：需要 cloud 或 Open Platform Secret；两者都没配时直接提示
   （`main.py:608-612`）。
9. **依赖 MasterData 的查询**：其余 kind 先 `manager.get_dataset(region, script)`，
   再分派到 chart / jacket / gacha / event_list / catalog / 通用 `_render_query`
   （`main.py:614-722`）。

### 3.3.1 组卡与群聊作用域

`组卡` / `挑战组卡` / `长草组卡` / `组卡结果`、`查资料` / `查箱` / `歌曲奖励` / `查角色`
支持私聊与群聊：群聊事件由 `bdon/owner.py` 标记为 `Actor.group=True`，请求头发送
`X-BDON-Audience: group`；云端对 `save-access`、`progression` 与 `/v1/deck/*` 接受
`group`，且仍按发送者本人校验属主与快照。群聊 `progression` 仅用于上述页面只读展示，
插件传 `autoImport=0` 不触发下载/导入；存档自动导入、`查歌曲进度` 与 `更新存档`
仍要求 `private`，群聊调用会在插件侧直接拒绝。

### 3.4 输出形态

| 形态 | 指令 |
|---|---|
| 渲染图（JPEG/PNG） | 查歌、查卡、查支援卡、查贴纸、查漫画、查活动、剧情总结、活动一览、查图鉴、查卡池、模拟抽卡、查谱面、查资料、查歌曲进度、查榜、查排位、查激奏舞台排行、查排行、帮助、组卡结果（图片开启且渲染成功） |
| 原图直发 | `card` / `scard` / `卡面` / `支援卡面`；单条结果的贴纸/漫画/曲绘也会直发 |
| 纯文本 | 查榜、公告、查卡组、组卡歌曲、组卡活动、组卡提交/排队/失败、绑定/解绑、错误提示；排行渲染失败时回退文本 |

- 列表**不分页**：`LIST_PAGE_SIZE = 10_000` 仍是不分页的开关，但渲染前统一按
  `LIST_ITEM_LIMIT = 40` 截断（`search.cap_items`，`bdon/constants.py`），超出时
  `base.html` 打印“结果过多”提示；`resolved.total` 保留真实命中数。
- 组卡图片失败会降级为 `format_deck_text(view)`，文本里保留 Haneoka 署名
  （`main.py:2844-2846`、`bdon/deck.py:1296`）。

---

## 4. 渲染管线

### 4.1 HTML / Jinja2

- 模板目录 `bdon/templates/`，`build_environment` 开启 `select_autoescape(["html","xml"])`、
  `trim_blocks`、`lstrip_blocks`，并注册 `num` / `pct` 过滤器（`bdon/render.py:98-107`）。
- `PageRenderer.render` 在线程里渲染模板（Jinja 约 190 ms，不能阻塞事件循环），按页面
  实际用到的 `bdon-ic-*` class 注入图标规则，再注入字体，最后交给渲染服务
  （`bdon/render.py` 的 `PageRenderer.render` / `_inject_icons` / `_inject_font_face`）。

### 4.2 两个后端

| 后端 | 何时使用 | 行为 |
|---|---|---|
| `AstrBotRenderService`（主） | 默认 | 调用 `Star.html_render`，转发到 AstrBot 的 `t2i_endpoint`；`return_url=False`，传 `full_page`、`viewport_width`、`viewport_height=200`、`device_scale_factor_level`、`timeout`（`bdon/render.py:323-346`） |
| `RenderService`（回退） | 配置了 `render_endpoint`，且内置接口不可用/失败 | 直连 t2i：endpoint 以 `/text2img` 结尾时**只试** `{endpoint}/generate`；否则依次试 `{endpoint}/text2img/generate` → `{endpoint}/html`（`bdon/render.py:166-201`） |

- 主后端会先转义已渲染 HTML 里的 Jinja 分隔符，避免歌曲名里的 `{{...}}` 被远端再解析
  （`bdon/render.py:311-321`）。
- 清晰度按 `ultra → high → normal` 或 `high → normal` 逐级下降重试，**不会**从 `normal`
  往上试；**超时也会走一次回退**（原先直接报错），只有没有配置回退时才抛超时错误。
- 内置接口失败且配置了回退时，回退固定用 `normal`。
- 直连回退会把图片存到 `data/plugin_data/astrbot_plugin_bdon/renders/`，最多保留 200 个 /
  3 天（`bdon/render.py:257-286`）。
- 直连返回的 URL 只允许同源或公网 http(s)，且不跟随重定向，防止被引到内网
  （`bdon/render.py:228-248`）。

### 4.3 字体

- 每个页面内嵌 Noto Sans SC 可变字体子集（WOFF2 → base64），`@font-face` 的
  `font-weight:100 900`、`font-display:block`，插在 `</head>` 前；找不到时退到 `<body>`
  前或文档开头（`bdon/render.py:41-53`、`:56-77`）。
- t2i 渲染的是脱离文档，读不到插件目录里的字体文件，所以必须内嵌；`PageRenderer`
  延迟到第一次渲染才读取约 1.5 MB 的 base64（`bdon/render.py:440-468`）。
- 字体文件：`res/noto-subset.b64.txt`（**提交**）用于普通页面；`res/noto-ai.b64.txt`（**提交**）
  只用于 `story_summary.html`，在普通子集上追加完整 GB2312 常用字并固定为静态 400 字重（约 1.67 MB base64，
  保持 2 MiB 渲染请求预算内），避免模型生成的生僻字变成 tofu；`res/noto-subset.woff2` 与 `res/noto-ai.woff2` 是中间产物（`.gitignore` 忽略）。
- 重建：`python tests/build_font.py`（见 §5，会同时写入两份 `.b64.txt`；普通子集保持可变字重，`noto-ai` 固定静态 400 以留在 2 MiB 渲染请求预算内，生产无 fontTools 也可按 400 加载）。

### 4.4 图标

- `res/icons/` 里同时有 PNG 源文件与 `tests/build_icons.py` 生成的 WebP；运行时**优先读
  WebP**（约一半体积），读成 `data:image/webp;base64,...`，用 `lru_cache` 缓存
  （`bdon/icons.py` 的 `_icon_path` / `_read_icon`）。
- 模板不内联图标 data URI，而是用 `icon_class` 过滤器换成 class；`PageRenderer` 用
  `icons.icon_css_for()` 只注入页面实际用到的图标规则，每个 payload 整页只出现一次
  （20 卡页约 762 KiB → 128 KiB）。不是内置图标的 URI 会回退成普通 `<img>`。
- 稀有度：成员卡 `RarityIcon_R/SR/SSR`，生日 `RarityIcon_BD`；支援卡
  `SP_CardRarityIcon_*`；支援卡 `特殊`（rarity 10）故意不贴角标，因为已发布文件是普通 R
  （`bdon/icons.py:19-31`、`:48-58`）。
- 属性图标 `CardType-{Red,Blue,Green,Yellow,Purple}.png`（`bdon/icons.py:61-66`）。
- 找不到图标返回空串，模板应能接受空值（页面隐藏该图标）。

### 4.5 素材与降级

- 素材 URL 由 `AssetBuilder` 生成，规则见 §8；模板直接引用 `assets.bdon.moe`，
  **渲染机必须能访问该域名**。
- 繁中服同时生成 `alternate`（另一套中文脚本）作为浏览器端回退；缺失图片隐藏或切换副本，
  页面仍保留文字与占位背景（`bdon/assets.py:87-104`）。
- `card` / `scard` 原图下载失败时，先试 `art_fallback`，再退化为把 URL 交给适配器
  （`main.py:3111-3124`）。
- 图片缓存最多 300 个 / 7 天（`main.py:3217-3236`）；webp 可用 Pillow 转 PNG，
  未安装 Pillow 时直接发 webp。
- 渲染失败按命令捕获 `RenderError`，回一条纯文本错误，不让异常冒到 AstrBot
  （`main.py:587-599`、`:662-667`、`:714-721`）。

### 4.6 运行时资源边界

- **music-data 缓存**：`bdon/chart_stats.py` 保留最多 2 份已解析 payload（按 `mtime_ns` +
  `size` 校验），避免每条指令重复解析 64 MiB 内的 JSON；`_write_music_data_cache` 写后失效内存项；
  冷缓存按事件循环加锁 singleflight，只下载一次。
- **事件循环不读大表**：`MasterCharacterRank` 与资料卡战力表（MasterMemberCard*/SupportCard*）
  经 `asyncio.to_thread` 读取；`_profile_context` 接收异步预加载的 `read_table` reader，
  同步的 `build_band_rows` 不再在事件循环里解析磁盘 JSON（`main.py`、`tests/test_runtime_boundaries.py`）。
- **并发/像素/体积上限**：剧情总结与故事抓取的信号量/锁按运行中的事件循环隔离（跨
  `asyncio.run` 测试安全）；图片像素上限 `40_000_000`（`bdon/imaging.py`），渲染请求体
  ≤32 MiB（与 t2i 默认 `MAX_HTML_BYTES` 一致，`bdon/render.py`；普通列表/剧情页面仍保持 ≤2 MiB 目标），存档/组卡云请求超时下限 105 秒（`bdon/cloud.py`）。
- **剧情缓存语义**：来源指纹包含转写文本哈希；未完成/ADV 摘要使用独立 TTL，过期重取
  前先检查冷却，不先抓取剧情站点。

---

## 5. 测试与字体重建

### 5.1 单元测试

```bash
cd D:/Users/桌面/astrbot-work/plugins/astrbot_plugin_bdon
python -m pytest tests -q
```

不需要 AstrBot 运行环境：测试用 `types.ModuleType` 注入 `astrbot.api.*` 桩
（`tests/test_plugin.py:12-66` 等）。2026-12-19 本机最近一次结果：`857 passed`；测试数随
工作树变化，以实际输出为准。

| 文件 | 覆盖 |
|---|---|
| `tests/test_plugin.py` | 导入、路由、模型、渲染、同步的基线 |
| `tests/test_commands.py` | 指令正则、别名、图鉴子类、提示语、元数据与 `_conf_schema.json` |
| `tests/test_chart.py` | 谱面解析、音符分布、技能覆盖率、激奏时机 |
| `tests/test_skills.py` | 技能模板格式化 |
| `tests/test_profile.py` | 资料/存档解析与模板（无网络） |
| `tests/test_cloud_and_deck.py` | cloud 查询、进度同步、Haneoka 组卡 |
| `tests/test_ranking_history.py` | 榜线当前线/历史、旧端点降级矩阵与文本输出 |
| `tests/test_render_fixes.py` | 字体注入下标、WebP 扩展名、`/text2img` URL 候选 |
| `tests/test_params.py` | 榜线名次解析（`1-10` / `1k` / `1w` / `#1` / 上限） |
| `tests/test_ranking_command.py` | `查榜` 路由、默认档位、文本输出 |
| `tests/test_public_rankings.py` | 歌曲分数榜排序/并列、Arena 输出、当前赛季、参数解析与 cloud 契约 |
| `tests/test_deck_variants.py` | `挑战组卡` / `长草组卡` 默认 goal 与别名 |
| `tests/test_deck_ux.py` | 组卡参数/视图/说明指令的 MoeNotes UX 回归 |
| `tests/test_difficulty_and_script.py` | `ma` / `apd` 不支持提示、推断区服脚本 |
| `tests/test_help.py` | 单指令 help 覆盖与帮助图 Haruki 分组 |
| `tests/test_render_budget.py` | 渲染体积、图标去重、列表上限、超时回退、字体告警、事件循环阻塞、像素炸弹与图标无障碍 |
| `tests/test_music_data_cache.py` / `tests/test_runtime_boundaries.py` | music-data 内存缓存/冷加载 singleflight、MasterData 读取脱离事件循环 |
| `tests/test_story_summary.py` | 剧情总结抓取/缓存/刷新/渲染与转义 |
| `tests/test_round10_plugin.py` | 存档畸形摘要、剧情上限与 Store 回滚、WebP 炸弹、端点回退、错误映射与卡片字段 |
| `tests/test_http_and_pil_fixes.py` | HTTP/图片处理回归 |
| `tests/test_render_fixes.py` | `bdon/render.py` 渲染回归（字体注入、直连回退等） |
| `tests/test_lru_and_lifecycle.py` | LRU 与生命周期 |

### 5.2 渲染样例（需要网络）

```bash
python tests/render_samples.py tw
python tests/render_samples.py jp
```

会下载 MasterData 并把所有页面渲染到 `tests/output/`（已忽略，不提交）。用于人工看版式，
不是 CI 必跑项。

### 5.3 字体重建

```bash
python tests/build_font.py
```

- 需要 `fontTools` 和 Noto Sans SC 可变字体；源字体查找顺序：`$NOTO_SANS_SC` →
  `res/NotoSansSC-VF.ttf`（若存在）→ Windows/Linux 字体目录（`tests/build_font.py:40-48`）。
- 收集字符：模板字面量、快捷/完整帮助页的指令注册表文案、`res/character_aliases.json`、
  `tests/.data/masterdata` 与 `data/masterdata`（不存在则跳过）下所有 JSON、UI 自带符号，
  再补 CJK 标点/假名/全角段（`tests/build_font.py` 的 `collect_characters`）。
- 输出 `res/noto-subset.woff2`（忽略）和 `res/noto-subset.b64.txt`（**提交**）。
- 模板或 MasterData 出现新字符后必须重建；否则新字会回退到通用 sans，和页面字体不一致。

---

## 6. 配置 schema

`_conf_schema.json` 是 AstrBot WebUI 的唯一来源，当前 37 个键。`README.md` 的配置表
已覆盖全部 37 个键；改 schema 时两边同步，并以 `_conf_schema.json` 为准。

| 分组 | 键（默认值） |
|---|---|
| 同步 | `auto_sync`（true）、`sync_on_startup`（true）、`sync_check_interval_minutes`（30）、`sync_hour`（4）、`default_region`（cn） |
| 渲染 | `render_endpoint`（空）、`render_timeout`（120）、`render_metrics_enabled`（false）、`render_metrics_port`（9469）、`image_timeout`（120）、`sync_timeout`（60） |
| Open Platform | `moenotes_client_id`（空）、`moenotes_client_secret`（空）、`moenotes_api_base`（`https://passport.bdon.moe/api/open/v1`）、`moenotes_timeout`（25） |
| 缓存/冷却 | `profile_cache_minutes`（10）、`save_cache_minutes`（10）、`profile_cooldown_seconds`（10）、`profile_public_card_fallback`（true） |
| 素材/数据源 | `asset_base`（`https://assets.bdon.moe`）、`data_source_bases`（GitHub API → Raw → jsDelivr ×3） |
| cloud | `cloud_base`（空）、`cloud_api_key`（空）、`cloud_timeout`（20）、`ranking_show_names`（false） |
| 组卡 | `deck_vip_rank`（1）、`deck_image`（true）、`deck_wait_seconds`（20）、`deck_render_width`（1200）、`deck_render_scale`（high） |
| 邀请 | `invite_base`（`https://bdon.moe/account`） |

- `moenotes_client_secret` 和 `cloud_api_key` 是密钥：**只存在于部署实例的 AstrBot 配置里**，
  不要写进仓库、README、测试或聊天。
- AstrBot 会把默认值持久化到用户配置；`data_source_bases` 的旧默认列表由
  `LEGACY_DATA_SOURCES` 识别并替换（`bdon/constants.py:571-587`），改默认源时要考虑老安装。
- 新增配置项：`_conf_schema.json` 加字段 → `main.py` 读取（用 `_as_int` 等容错）→
  `README.md` 配置表 → 必要时 `CHANGELOG.md`。

---

## 7. 部署限制

**本插件只允许本地修改与本地测试，不部署、不重启生产、不 commit。**

- 不把插件目录复制进云端仓库；不修改 `D:/Users/桌面/mzkbot/HotaruBot` 的部署配置来“顺手”
  上线插件。
- 不执行任何部署命令（Docker compose、AstrBot 重启、远程同步、发布/打 tag）；这些由运行
  负责人决定。
- 不提交本仓库的工作树改动（以 `git status --short` 为准；本任务开始时包括 `CHANGELOG.md`、
  `main.py`、`_conf_schema.json`、`metadata.yaml`、`bdon/constants.py`、`bdon/render.py`、
  `bdon/save.py`、`bdon/templates/help.html`、`res/noto-subset.b64.txt`，以及新增的
  `bdon/cloud.py`、`bdon/deck.py`、`bdon/templates/deck_result.html`、
  `tests/test_cloud_and_deck.py`、`tests/test_render_fixes.py` 和本文件 `AGENTS.md`）；
  需要发布时由负责人统一处理版本号与 CHANGELOG。
- 不读写生产 `data/plugin_data/astrbot_plugin_bdon/`；测试产生的文件只放 `tests/output/`
  或临时目录。
- 云端契约变更需要同时改云端 `docs/api.md` 与本仓库的 `bdon/cloud.py`，但不要在本仓库
  提交云端改动。

---

## 8. 资源 URL 规则

`AssetBuilder`（`bdon/assets.py`）生成的是**已发布的素材 URL**，不是游戏原始路径：

```text
{base}/{region}/{language}/{key}/{label}.webp
```

- `base`：`asset_base`，默认 `https://assets.bdon.moe`（`bdon/constants.py:589`）。
- `region`：`jp` / `kr` / `en` 的 `asset_prefix`；**繁中服是默认 region，URL 里没有这一段**
  （`bdon/assets.py:1-8`、`bdon/constants.py:101-138`）。
- `language`：繁中服按指令脚本选 `zh-Hans`（`cn`）或 `zh-Hant`（`tw`/`hk`）；
  `jp` → `ja`，`kr` → `ko`，`en` → `en`（`bdon/assets.py:55-67`）。
- `key`：MasterData 路径；若以 `.png` 结尾去掉它，`_atlas` 后缀去掉；不能为空
  （`bdon/assets.py:69-77`）。
- `label`：默认 `{key 最后一段}.webp`；也可以显式传入。
- 每个路径段都 `quote(part, safe="")`（`bdon/assets.py:79-85`）。
- `derivative(key)` 是站点实际使用的“文件名重复成目录”形状：
  `{base}/{region}/{language}/{key}/{name}.webp`（`bdon/assets.py:111-133`）。
  新代码优先用它；`url()` 保留旧的扁平形状给老调用方。
- 繁中服的 `alternate()` 生成另一套中文脚本的 URL（`bdon/assets.py:87-104`），
  模板在图片加载失败时切换。
- `is_public_http_url()` 拒绝非 http(s)、`localhost`、`.local`、回环/私网/保留地址字面量；
  DNS 名允许（兼容 Clash/sing-box fake-IP），不做二次解析（`bdon/assets.py:30-52`）。

---

## 9. 常见坑

- **裸 `图鉴` 不触发**：必须带区服前缀（`main.py:537-543`）；这是为了避免和其他插件抢词。
- **默认 `cn`**：空前缀 = 繁中服数据 + 简体文本；`tw`/`hk` 是同一套数据 + 繁体文本；
  `jp` 只有日文，繁体回退会自然落到日文（`bdon/constants.py:66-84`、`:101-160`）。
- **英文词边界**：`helpful`、`cardboard`、`eventually`、`songs` 不应触发；改正则时保留
  `(?![A-Za-z0-9_])`。
- **`stop_event()`**：命中即停止事件传播；如果你新增一个“只是看看”的指令，确认这是想要的。
- **原图 vs 渲染图**：`card`/`scard` 发原图；`查卡`/`查支援卡` 发渲染页。不要把两者混用。
- **组卡降级**：`deck_image=false` 或渲染失败时走 `format_deck_text`；文本必须保留
  Haneoka 署名，不要只在图片模板里放。
- **字体子集**：新增模板文字或 MasterData 新字符后不重建 `res/noto-subset.b64.txt`，
  新字会变成系统 sans；重建后记得提交 b64，不要提交 woff2。
- **素材 URL 形状**：繁中服没有 region 段；语言段是 `zh-Hans`/`zh-Hant`，不是 `cn`/`tw`；
  路径段要 URL 编码；`_atlas` 要去掉。
- **数据目录**：`data/` 是运行期目录，已被忽略；测试不要往 `res/` 或仓库根写缓存。
- **AstrBot 版本**：`metadata.yaml` 要求 `>=4.5.0`；低于此版本可能没有 `html_render`，
  只能靠 `render_endpoint` 直连回退。
- **Pillow 可选**：没有 Pillow 时 webp 不转 PNG，部分适配器可能显示不佳；`requirements.txt`
  已列出，但 AstrBot 环境不一定装。
- **配置默认值会被持久化**：改 `data_source_bases` 默认值要兼容老配置（`LEGACY_DATA_SOURCES`）。
- **版本与变更记录**：改用户可见行为时更新 `metadata.yaml` 的 `version` 与 `CHANGELOG.md`；
  但按 §7，本任务不提交、不发布。

---

## 10. 提交前验证清单

在插件仓库根目录：

- [ ] `python -m pytest tests -q` 全绿（本机最近一次 `857 passed`；测试数随工作树变化）
- [ ] 改了 `res/icons/*.png`：`python tests/build_icons.py` 重新生成 WebP
- [ ] 改了模板/MasterData 字符集：`python tests/build_font.py`，并确认
      `res/noto-subset.b64.txt` 有预期变化
- [ ] 改了版式：`python tests/render_samples.py tw`（需要网络），人工看 `tests/output/`
- [ ] 改了指令/别名：`tests/test_commands.py` 通过，`README.md` 指令表与
      `bdon/templates/help.html` 同步
- [ ] 改了配置：`_conf_schema.json`、`README.md` 配置表、`main.py` 读取逻辑一致
- [ ] 改了 cloud 调用：云端 `docs/api.md` 已更新，`bdon/cloud.py` 与错误处理同步
- [ ] 没有密钥、真实存档、账号、`data/` 运行期文件进入 diff
- [ ] 没有执行部署/重启/发布；没有 commit（按 §7）
- [ ] 文档里引用的路径都存在；命令都实际跑过

---

## 11. 文档索引

| 文档 | 用途 |
|---|---|
| `README.md` | 功能、完整指令表、安装、配置、数据同步、渲染、测试 |
| `CHANGELOG.md` | 版本变更记录 |
| `metadata.yaml` | 插件名、版本、作者、AstrBot 版本要求 |
| `_conf_schema.json` | WebUI 配置 schema（37 键） |
| `D:/Users/桌面/mzkbot/HotaruBot/AGENTS.md` | 云端协作规则（缓存/队列/存档/安全） |
| `D:/Users/桌面/mzkbot/HotaruBot/docs/api.md` | cloud HTTP 契约 |
| `D:/Users/桌面/mzkbot/HotaruBot/docs/architecture.md` | 云端数据流与容量模型 |
| `D:/Users/桌面/mzkbot/HotaruBot/worker/README.md` | Haneoka worker 的 `goal.kind` 与返回结构 |
