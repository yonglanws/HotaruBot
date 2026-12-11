# 更新日志

## 未发布

- 绑定流程优化与 QQ 官机按钮适配（参考 `moebot-sekai` 设计）：
  - 无参数 `绑定` / `绑定存档` 按状态分流：未绑定展示分步引导（含 ID 规则与存档授权说明）及「用 ID 绑定」「授权存档页」按钮；已绑定直接展示槽位列表与快捷按钮。
  - 绑定成功提示槽位、主号状态与个人默认区服覆盖关系，附带「查资料」「设为主号」「默认切区服」「导入存档」等下一步按钮；ID 格式错误 / 404 / 绑定上限与 `proof_required` 报错提供对应重试或授权按钮。
  - `绑定列表`、`切换账号`（支持无参数列槽位快捷切换）、`默认区服`（四服与清除一键按钮）及 `查资料` / `查歌曲进度` / `导入存档` / `组卡` 的未绑定或需导入提示均支持官机 Markdown + 内联按钮。
  - 新增 `bdon/qq_buttons.py` 与配置项 `qq_official_buttons`：优先通过 `astrbot_plugin_qqoffice_expand` 发送，不可用时回退 `botpy` 原生接口（兼容 `mzkbot_openid`），并在外链/Markdown/Keyboard 被平台拒绝时按级降级为纯文本。
- O-03：卡牌、支援卡、歌曲、活动按唯一命中打开详情；明确编号不做模糊回退，截图失败时返回可继续查询的公开文本。
- O-04：普通列表随可见列数调整画布；短列表与活动单卡更紧凑，长标题和标签可以换行。固定资料卡、组卡版式与宽谱面不变。

- O-02：按适配器、Bot、发送者和区服管理公开绑定；无可核验的存档属主时默认拒绝私有操作。私聊中核验版本后才能使用私有缓存、读取组卡任务及发出结果；旧绑定仅迁移公开元数据。

## v1.12.0

### 榜线图（X-04，2026-12-09）

**指令**
- `查榜` 图优先，显示档位、点数、1h 增量、时速、相邻档差与采样时间；缺档显示“暂无采样”，不借相邻数据。图片最多 40 档并提示缩小范围，图片失败或为空时改发最多 100 档文本。
- 实时快照图默认不显示玩家名；`ranking_show_names` 只允许图里显示姓名，不显示玩家 ID。文本兜底始终不显示玩家身份。

**测试**
- `tests/test_ranking_image.py` 回归模板、缺失档位、相邻档差、隐藏玩家身份、图文降级、40/100 档上限与序列化体积。

### 活动日历同步（X-05，2026-12-09）

**指令**
- 新增管理员指令 `同步榜线活动`（`同步榜線活動` / `榜线同步` / `榜線同步` / `ranking-sync`）：把 MasterEvent 的活动 ID、名称、类型、起止时间、展示结束时间与 `rankingEnabled` 导入榜线服务；带区服前缀只同步该区服，不带前缀同步全部区服。
- 无起止时间的活动跳过并计数；时间按区服时区转成 Unix 秒；`_isRankingDisabled` 取反映射为 `rankingEnabled=false`，服务不会为无榜活动采样。
- 新增 `bdon/calendar.py`（活动窗口换算与导入载荷）与 `CloudClient.sync_ranking_events()`。

**测试**
- `tests/test_ranking_sync.py` 回归字段映射、无效窗口、指令路由、cloud 路径、管理员校验、单区服/全服同步、帮助无副作用与错误回报。

### 事件选择器（X-06，2026-12-09）

**指令**
- `查榜` / `榜线历史` / `查卡组` / `查活动` / `组卡` 接受 `当期` / `上期` / `下期`（繁体同义）与 `-1` / `+1` 相对偏移；`当期` 优先取进行中的活动，没有进行中时取最近的未开始活动，再退到最近结束的活动。
- 越界或活动日历缺失时给出明确提示（`没有找到「上期」对应的活动…` / `活动数据不可用…`），不会把选择器当成活动 ID 或歌曲 ID。
- `组卡` 的 `DECK_USAGE`、每指令 help、帮助图与 README 同步新增写法。

**测试**
- `tests/test_event_selector.py` 用固定时钟回归日历选择、各指令解析、无进行中/全部结束时的回退、显式 ID 与越界报错。

### 渲染中期优化（X-07，2026-12-09）

**渲染**
- 渲染结果 LRU 按模板、规范化上下文、MasterData 代次与实际字体/图标版本失效；帮助/图鉴 30 分钟、榜线 30 秒、资料卡 10 分钟、详情/列表 10 分钟，组卡结果与模拟抽卡不缓存。静态页二次请求不打 t2i。
- 名片底图 data URI 按内容摘要缓存（8 份、4 MiB、10 分钟），重复查资料不再重复 PIL 重编码。
- 详情页与组卡结果本地转 WebP q90，缺编码支持时保留 PNG；两套后端共用截图选项，回退保留请求的 scale。
- `tests/build_font.py` 新增 `--region` / `--static-weight` / `--out-dir`：可按部署区服生成更小子集（jp 可变 881 KB base64；静态 400 约 464 KB），运行时优先读取 `res/noto-subset.<region>.b64.txt`（M3）；默认仍使用全区服可变字体，保留 600–800 真实字重。

**测试**
- `tests/test_render_cache.py` 回归静态页缓存命中、版本与资源变化失效、TTL、文件变化、LRU 预算、两后端选项、可解码的 WebP/PNG、回退 scale、名片 data URI 缓存和按区服字体。

### 本地验收与渲染指标（X-08/X-09，2026-12-09）

- 可开启仅回环的 Prometheus 抓取，暴露渲染成功/失败、耗时与结果缓存命中；默认不开监听，不含用户和活动标识。
- 40/100/500/2000 条命中的渲染体积与图标去重测试使用独立合成数据，可以在干净检出中执行。Cloud 仓库提供可选的本地跨仓库契约测试，覆盖存档导入/刷新、榜线日历、当前线/历史与旧端点回退。
- 最终插件全套 283 项通过；干净检出 282 项通过、1 项依赖本地样例 MasterData 的历史用例跳过。

## v1.11.0

### 榜线历史与当前线（2026-12-09）

**指令**
- `查榜` / `查线` 优先调用 cloud 的 `/v1/ranking/events/{region}/{eventID}/line`：显示点数、1h 增量、时速、采样时间与过期提示；缺失档位明确显示“暂无采样”，不借用相邻档位。
- 新增 `榜线历史`（`榜線歷史` / `查线历史` / `查線歷史` / `ranking-history`）：显示覆盖率、采样断档、首末点数与变化，粒度 `5m` / `1h` / `1d`。
- 降级：当前线在 502/503/504（以及插件自身超时）时回退旧的 `/v1/event/.../ranking` 实时快照；400/404 不回退，避免掩盖参数错误或活动不存在。历史没有旧端点，服务不可用时提示改用 `查榜`。
- 触发词 195 → 200（`COMMAND_ALIASES` 194 + `ART_COMMANDS` 4 + `SYNC_COMMANDS` 2），kind 29 → 30；`help` 与帮助图同步。

**测试**
- 新增 `tests/test_ranking_history.py`（16 项）：cloud 路径、降级矩阵、line/history 文本、指令路由与 handler 级回退；全套 160 项通过。

## v1.10.1

### Haruki 兼容第二批、榜线参数与渲染快赢（2026-12-09）

**指令与参数**
- 新增 `sk线` / `sk線` → 活动榜线；`挑战组卡` / `长草组卡`（含繁体与 `deck-challenge` / `deck-power`）→ 组卡变体。触发词 181 → 195（`COMMAND_ALIASES` 189 + `ART_COMMANDS` 4 + `SYNC_COMMANDS` 2），kind 27 → 29。
- 新增 `bdon/params.py` 的 `parse_rank_spec()`：支持 `1,10,100` / `1-10` / `1k` / `1w` / `#1` 混用与空格分隔，排序去重，上限 100（与云端校验一致），非法输入明确报错；`查榜` 不填名次时改用 Haruki 的 34 档常用名次，文本输出不再截断到 20 条。
- 新增 `bdon/deck.py` 的 `DECK_VARIANTS`：`挑战组卡` 默认 `goal.kind=challenge`（不写歌曲时本期唯一挑战曲自动选中，多首才提示），`长草组卡` 默认 `goal.kind=power`（不需要歌曲，不再误报“请提供歌曲”）；显式类型词与多曲对比仍覆盖默认值。
- `ma` / `master` / `apd` / `append` 显式标记为不支持并返回“邦多利只有 EZ / NM / HD / EX”，不再落回 EX；`查谱面` 与组卡参数都生效。
- 修复跨区服查询时脚本被强制为简体的问题：`查资料` / `查歌曲进度` 推断到其他区服时改用该区服自己的脚本。
- 新增 `bdon/help.py`：`<指令> help`（或 `-h` / `--help` / `?`）返回该指令的文字说明，不出图、不需要先同步数据；29 个 kind 全部覆盖。`help.html` 增加“Haruki 兼容写法”分组与“不适用玩法”说明。

**渲染**
- 图标改为 CSS class + 一次性规则：整页每个图标只内联一次（`bdon/icons.py` 的 `icon_class` / `icon_css_for`，`PageRenderer` 按页面实际用到的 class 注入），并改用 WebP（`tests/build_icons.py` 生成，`res/icons/*.webp` 优先）。实测 20 卡列表页 HTML 约 762 KiB → 128 KiB。
- 列表硬上限 40 条（`LIST_ITEM_LIMIT`），超出时页面底部提示“结果过多：共匹配 N 条，仅展示前 40 条”，不再把整张表画进一张图（原先 2000 项可达 70 MiB，超过渲染服务 32 MiB 上限）。
- `PageRenderer.render()` 的 Jinja 渲染与 `build_sheet()` 改为 `asyncio.to_thread`，不再阻塞事件循环。
- 字体文件缺失时打一条 WARN（原先静默降级成豆腐块）。
- 内置 `html_render` 超时也会尝试一次回退渲染服务（原先直接报错）。

**测试**
- 新增 `tests/test_params.py`、`test_ranking_command.py`、`test_deck_variants.py`、`test_difficulty_and_script.py`、`test_help.py`、`test_render_budget.py`，并扩充 `test_commands.py`；全套 144 项通过。

## v1.10.0

### 合并 HotaruBot（ournotes-cloud + Haneoka 组卡）
- 新增 `bdon/cloud.py`（`CloudClient`）：在配置 `cloud_base` 后，玩家资料/绑定/存档统一通过 `ournotes-cloud` 走网关代理、SQLite 缓存与 AES-256-GCM 加密存档（`GET /v1/saves/progression/{bindingID}`）；留空时仍保持直连 MoeNotes Open Platform 兼容。
- 新增云端查询指令：`查榜`、`公告`、`查卡组`、`导入存档`、`名片原图`（与 1160×688 综合资料卡 `查名片` 区分，避免冲突）。
- 新增 `bdon/deck.py` 与 `bdon/templates/deck_result.html`：集成 Haneoka 智能组卡（`组卡`、`组卡歌曲`、`组卡活动`、`组卡结果`），移除原先会与 `查歌`/`活动一览` 冲突的 `歌曲`/`活动列表` 别名；支持 Material 3 1200px 结果图渲染与纯文本自动降级。
- 更新 `help.html`、`_conf_schema.json` 与 Noto Sans SC 内嵌字体子集。

### Haruki 兼容别名与渲染修复（2026-12-09）
- 新增 Haruki 风格别名：`查bpm` → 歌曲详情；`卡牌列表`/`cards`/`card-list` → 卡牌列表；`个人信息`/`个人中心` → 玩家资料；`打歌进度`/`打歌信息`/`progress` → 歌曲进度。只复用现有 handler，不新增数据链路。
- 修复 `_inject_font_face` 在小写化改变字符串长度时（如 U+0130）切坏 `</head>`；修复 WebP 响应被保存为 `.png`；修复以 `/text2img` 结尾的 endpoint 拼出重复路径。
- 新增 `tests/test_render_fixes.py` 与 `test_haruki_compat_aliases`，全套 90 项通过。

## v1.9.0

### 玩家资料卡与存档进度
- 新增 `查资料` / `查名片`：读取 MoeNotes Open Platform 公开资料，渲染 1160×688 单页卡，玩家自制资料卡第 1 页作整张底图；左侧身份、放大 **RANK**、EXP、最爱卡与带 **LEADER** 标记的编队，右侧 MD3 浅色玻璃面板展示 **综合最高分评级 / 舞台pt / 综合能力** 总览、5 乐队 × 3 列的 **等级+评分 / 最高分评级+段位 / AP+段位** 表、**按乐队分组的 5 乐队 × 5 人角色 Rank 紧凑网格**（色条分组，头像 + RANK 数字）、EZ/NM/HD/EX × 通关/FC/AP 紧凑矩阵。Rank 数字不带 R 前缀，去掉左上品牌行、顶部 6 个统计框、角色 Rank 的队名/角色名/每队均值与最高、歌曲达成头部统计与等级段、当前活动条、最近更新、右上角 meta 与页脚小字；编队总战力只在顶部总览出现一次，最爱卡不再重复显示综合力。
- 全局字体由 MiSans Medium 切换为 Noto Sans SC 可变字体子集（WOFF2，wght 100–900），恢复原稿的字面宽度与 600–800 真实字重；资料卡左栏按原稿恢复品牌行与间距，收藏卡小标改回 `FAVORITE CARD`。
- 新增 `绑定存档` / `解绑存档`：按资料 ID 绑定，区服自动映射 `intl` / `jp`；绑定只保存区服、资料 ID、存档服务器与时间，原始 `_player` 只在内存中解析，不落盘、不打日志。
- 新增 `查歌曲进度`：四难度通关 / FC / AP 统计与按谱面等级的明细页。
- 新增 `bdon/profile.py`（Open Platform 客户端、资料/编队模型、限流、绑定存储）、`bdon/save.py`（gzip 解压、角色 Rank 阈值反查、歌曲达成/最高分/持有卡/高分评级/竞技场 AP 解析）与 `bdon/progression.py`（乐队等级 / 评分、最高分评级段位、激奏舞台段位），移植站点 `extractSaveSongProgress` 的兼容字段；新增 `MasterCharacterRank` / `MasterBandRank` / `MasterLiveBandHighScoreRating` / `MasterLiveTotalHighScoreRating` / `MasterArenaRank` / `MasterMissionLiveStage` 可选表（总计 75 张）。
- 资料卡图片经 Pillow 转 JPEG 后以 data URI 内嵌；角色头像、最爱卡与编队缩略图改用 `assets.bdon.moe` 的 `{key}/{name}/{name}.webp` 派生路径，并修正角色头像 URL。
- 新增配置项 `moenotes_client_id` / `moenotes_client_secret` / `moenotes_api_base` / `moenotes_timeout` / `profile_cache_minutes` / `save_cache_minutes` / `profile_cooldown_seconds` / `profile_public_card_fallback`。
- 乐队等级由存档持有卡（成员 + 支援）当前总战力映射 `MasterBandRank`（24 阶 → D1–D4 / C1–C4 / B1–B4 / A1–A4 / S1–S4 / SS1–SS4）；最高分评级按乐队汇总存档歌曲评级（每种乐曲类型取最高值）并映射 `MasterLiveBandHighScoreRating`，综合值映射 `MasterLiveTotalHighScoreRating`（青铜 / 白银 / 黄金 + I–V）；激奏舞台读取存档 AP / 段位并映射 `MasterArenaRank`，AP 为 0 时显示最低段位，服务端排名不在存档中则留空，不伪造。
- 提升详情页主体信息密度：卡牌详情养成材料改为 2×2 排列；支援详情把卡面手帐移入左栏，填补立绘下方空白并减少整页高度。
- `help.html` 增加玩家资料分组，并重建 Noto Sans SC 字体子集。

## v1.8.1

### 自动变更检测与增量同步
- 新增 `_conf_schema.json` 配置项 `sync_on_startup`（默认 `true`，控制启动时变更检测）与 `sync_check_interval_minutes`（默认 `30`，滑块 `0..1440` 步长 `5`，`0` 关闭轮询），保留 `auto_sync` 与 `sync_hour` 每日全量校验。
- 新增 `MasterDataManager.check_and_sync_changes()` 两级检测：GitHub API 支持 `If-None-Match` `304` 零配额探测与树 diff 增量下载变更表；Raw/镜像回退路径支持短 TTL、绕过缓存与不缓存失败响应；使用 `.staging/` 暂存校验后原子替换，更新区服后自动刷新已缓存数据集并在 `resource_version` 变更或手动 `同步数据` 时清理 `data/charts/*.json`。

### 稳定性与指令修复
- 修复英文指令词缺少词边界的问题（`helpful` / `cardboard` / `eventually` / `songs` 不再误匹配并拦截事件）。
- 修复 `查谱面 #15 4` 解析：区分显式 `#ID` 与裸数字难度（`1..4`），支持 `#15 4` 与 `4 #15`。
- 为原图与谱面下载增加按摘要的 `asyncio.Lock` 单飞防并发竞争，`_prefer_png` 改为 `.png.part` 原子替换并异步化阻塞磁盘 I/O，`_cleanup_images` 跳过 `*.part` 临时文件。
- 修复 `_handle_gacha` 缺少卡池表时连续同步两次 69 张表的问题；为 `_handle_chart` / `_handle_jacket` 补充 `ChartError` / `RenderError` 异常兜底；修复贴纸/漫画单图回退对 `image_fallback` 的判断；修复内网 `render_endpoint` JSON URL 被公网校验拦截及渲染只向下回退、超时不倍增。
- 修正时区感知的活动/卡池状态与倒计时、去除 `_RIVAL_WORDS` 全局可变状态、完善异常谱面 JSON 校验与 SVG 标签转义。

### 界面可读性与排版优化
- 支援卡详情页修复技能等级上限过滤条件（匹配 `Live 支援技能 1/2` 与 `激奏支援技能 1/2`）并加宽素材缩略图；`查支援卡` 无关键词默认浏览最近 20 张（`BROWSE_KINDS` 纳入 `support`）。
- 贴纸列表改用 `object-fit: contain` 避免宽幅文字贴纸被左右裁切并隐藏空副标题；活动详情页修复点数奖励 `×N` 截断与加成角色卡片挤压，并补充排名奖励剩余档位提示。
- 优化谱面预览页宽图页眉/图例布局与 SVG 标签字号，提升全局对比度（深化 `--faint` / `--muted`）、模拟抽卡稀有度文字对比度、卡池概率折行、歌曲详情页 `得分评级`/`连击奖励` 留白、图鉴与帮助页排版，并重建 MiSans 字体子集。
- 修复谱面预览右侧被截断：截图服务把 CSS 视口限制在 4096px（`MAX_VIEWPORT_WIDTH`）但仍按文档宽度全页截图，而 `.page` 的 `max-width:100%` 会让宽谱面缩到视口宽、再由 `.chart-panel` 的 `overflow:hidden` 裁掉右侧栏目；现改为页面保持固有宽度、面板不再裁剪，5000–6500px 的谱面可完整输出。

## v1.8.0

对标 [bdon.moe](https://bdon.moe/)（StarMoe/moenotes）进行全面视觉、信息密度、术语与指令体验升级：

### 视觉与排版（UI / CSS / 模板）
- 迁移至 `bdon.moe` Material Design 3 浅色冷灰调性舞台（`#f4f5f6` 背景、`#ffffff` 卡片、`#dddfe2` 细边框、`#4C9DF0` 品牌蓝），移除冗余渐变与未使用样式。
- 优化中文字体排版：CJK 文本使用 `letter-spacing: 0` 与等宽对齐数字（`tabular-nums`），修复多奖励项的省略截断。
- 新增复用组件：详情页角色主题色左竖条（`--mn-strap-main` / `--mn-strap-sub`）、统一难度语义徽章（EZ 青 / NM 绿 / HD 琥珀 / EX 玫红）、状态与倒计时徽章（`进行中 / 未开始 / 已结束 / 常驻`）、`限定` 徽章与角色头像堆叠。
- 贴纸列表由 6 列调整为 5 列（900px 画布），提升标题可读性；漫画列表去除标题与副标题的重复角色名；更新 `help.html` 为完整对齐最新指令集的 MD3 指南页。

### 资料完整度与新字段（MasterData / 模型）
- `ALL_TABLES` 扩展至 **69 张表**（10 张必需表 + 59 张可选表），新增可选表缺失时安全降级：
  - **成员卡**：补充抽卡台词（`gacha_voice`）、适用曲目标签、特训/觉醒/技能养成材料汇总（含乐队星光石替代），移除重复属性展示与内部 `asset_id` 标签。
  - **支援卡**：基于 `MasterSupportCardLevel` 计算满级三围，补充上限解锁同名卡消耗、同属性联动加成、最多 4 个技能（含 `skill02`）与 `卡面手帐`，完善 `特殊`（`rarity == 10`）展示。
  - **歌曲与谱面**：新增各难度连击奖励、MV 标记、技能覆盖率、音符构成统计（Tap / Flick / Hold / Slide / Trace / Critical）与激奏任务三段详情（任务类型、段内音符数、最大 Just 与开段延后/段尾提前提示）。
  - **活动**：补充剧情概要与剧情章节、排名开设标识（分数 / 乐曲 / 乐曲总排名）、`活动页面开放至`、拆分能力值与活动道具加成、相关招募、活动任务、BOX 抽选、排名奖励与挑战演出倍率。
  - **卡池与模拟抽卡**：补充 `Pick Up` 占该档概率说明、视图标签、招募类型、货币图标、保底新卡与限次重置周期、阶梯招募、抽卡演出（天气概率）、非道具额外奖励；模拟结果补充 `#ID`、稀有度角标、属性图标、十连保底角标与 `other_count`。
  - **图鉴**：补充活动与卡池统计及最新收录、乐队表贴纸/漫画列与属性分布，全站图片改用带降级的 `img()` 宏。

### 指令、术语与配置
- 统一输出术语与区服标签为 `繁中服 / 日服 / 韩服 / 国际服`，同时保留 `港台服` 等输入别名并补充 `繁中服` / `港台服` 前缀、`10连` / `10連`、`查四格漫画` 等别名。
- 扩充 `CATALOG_SUBKINDS`（支持 `表情包`、`四格`、`卡池`、`招募`、`转蛋`、`支援卡` 等更多子类），并打通 `查图鉴 卡池` 路由。
- 优化 `查谱面`、`查曲绘`、`card` / `scard`、`模拟抽卡`、`重置抽卡` 的空参数提示、歧义候选列表与无结果反馈文案。
- 更新 `metadata.yaml`、`_conf_schema.json`、`README.md` 与新增 `tests/test_commands.py`。

## v1.7.0

- 新增卡池查询（`查卡池`）与真实权重模拟抽卡（`模拟抽卡` / `重置抽卡`）。
- 新增 2D 谱面预览（`查谱面`）与 `查曲绘` 原图直发。
- 新增 `帮助` 指令指南页与 GitHub API 优先的数据源配置。
