# HotaruBot-Frontend（`astrbot_plugin_bdon`）

《BanG Dream! Our Notes》全功能 AstrBot 插件（当前版本 `v1.13.0`，兼容 AstrBot `>= 4.5.0`）。提供歌曲、2D 谱面、谱面实效与效率榜、成员卡、支援卡、贴纸、四格漫画、活动与 AI 剧情总结、卡池与 1–200 连模拟抽卡、角色/生日/日程/乐队道具/兑换所/称号、社区投稿别名、玩家资料卡、个人卡箱与挖矿统计、`@群友` 与隐私开关、歌曲/挑战/激奏舞台/活动榜线与时速日速曲线、社团、激奏配队趋势，以及 `ournotes-deck` 智能组卡（含全卡满练「顶配」模拟）。

> **前后端分工**：本插件是 HotaruBot 架构中的**前端薄客户端**——负责聊天指令解析、本地 MasterData 同步与检索、HTML 排版与生图（通过直连 `t2i` 或 AstrBot 内置 `html_render`）、WebP/JPEG 自适应出图；实时查询、账号绑定、AES-GCM 加密存档与组卡队列调度通过 HTTP 契约调用后端 `ournotes-cloud`（`HotaruBot-Backend` 仓库）。

> **HotaruBot** Designed by yonglanws。感谢 [StarMoe](https://github.com/StarMoe-org)、[luoxiadesu/moenotes-chart-renderer](https://github.com/luoxiadesu/moenotes-chart-renderer)、[ournotes-deck](https://github.com/StarMoe-org/ournotes-deck)、[Haneoka](https://haneoka.org) 与 [AstrBot](https://github.com/AstrBotDevs/AstrBot) 等社区项目的支持，详见文末[致谢与关联项目](#7-致谢与关联项目)。

---

## 1. 功能分层与运行依赖

| 能力分类 | 核心指令 | 数据与运行依赖 |
|---|---|---|
| **本地静态图鉴** | `查歌`、`实效`、`歌曲排行`、`查曲绘`、`查谱面`、`查卡`、`查支援卡`、`card`/`scard`、`查贴纸`、`查漫画`、`查活动`、`活动一览`、`查卡池`、`模拟抽卡`、`重置抽卡`、`查角色`、`生日`、`近期日程`、`乐队道具`、`兑换所`、`查称号`、`歌曲别名`、`查图鉴`、`帮助` | 本地 MasterData（**85 张表**：10 必需 + 75 可选）+ `assets.bdon.moe` 素材与谱面 JSON，**无需后端** |
| **AI 剧情总结** | `剧情总结` / `主线剧情`（`活动剧情` / `活动故事` / `活动总结` / `主线总结`，支持活动、主线章节与 `#ADV` 单话） | AstrBot 已配置的对话模型 Provider（`story_summary_provider_id` 留空用默认模型）+ `storage.bdon.moe/moenotes` 公开剧情站；总结缓存于插件数据目录，不保存原文 |
| **公开在线查询** | `查资料`（`查名片`）、`名片原图`、`绑定存档`、`绑定列表`、`切换账号`、`解绑存档`、`默认区服`、`隐私设置`、`查卡组` | 优先走后端 `ournotes-cloud`；未配置 `cloud_base` 时，`查资料`/`名片原图`/`查卡组` 可退化直连 Open Platform（`moenotes_client_secret`） |
| **云端公开榜线与趋势** | `查榜`、`时速`、`日速`、`查排位`、`挑战榜`、`查激奏舞台排行`、`查排行`、`激奏配队`、`查社团`、`公告`、`同步榜线活动` | **必须配置 `cloud_base`**；`查榜`/`时速`/`日速` 整合 `moenotes-ranking` `5m`/`1h`/`1d` 历史曲线与实时兜底；`查排行` 经云端 Haneoka 接口查询个人激奏排名与附近名次；图片优先、渲染失败回退纯文本 |
| **私有存档与组卡** | `更新存档`、`查歌曲进度`、`查箱`、`歌曲奖励`、`组卡`、`挑战组卡`、`长草组卡`、`组卡歌曲`、`组卡活动`、`组卡结果`、`组卡说明` | **必须配置 `cloud_base`** + 后端独立属主核验通过；私聊绑定后自动导入并跟踪 `saveVersion` 变更；`查歌曲进度` 与 `更新存档` 仅私聊，`查箱`/`歌曲奖励`/`组卡*` 私聊或群聊均可用（群聊组卡结果公开可见） |

---

## 2. 安装与接入

1. 将整个 `astrbot_plugin_bdon` 目录放入 AstrBot 插件目录（通常为 `data/plugins/`）。
2. 确认 Python 依赖（见 [requirements.txt](requirements.txt)）：`aiohttp>=3.9.0`、`Jinja2>=3.1.0`、`Pillow>=10.0.0`（未安装 Pillow 时原图缓存与自适应压缩将退回默认路径）。
3. 确认渲染通道可用，且**渲染服务所在主机能够访问 `assets.bdon.moe`**：
   - 推荐填写 `render_endpoint`（如 `http://192.168.31.54:8999`）并保持 `prefer_direct_render: true`，直接复用长连接发图，失败时自动回退 AstrBot `html_render`；
   - 或仅配置 AstrBot 主设置中的 `t2i_endpoint`。
4. 在 AstrBot WebUI 中按需配置 `cloud_base`、`cloud_api_key`（或直连的 `moenotes_client_secret`），重载插件。
5. 发送 `查歌 迷星叫` 与 `帮助` 验证基本功能。首次启动会自动并行同步 4 个区服的 MasterData。

---

## 3. 指令速查

**通用格式**：`[/|!] [区服前缀] <指令> [u1..uN | @群友] [关键词 / #ID / 条件] [p页码]`（无需加斜杠，英文指令带词边界检查，命中后自动截断事件不传给 LLM）。

### 3.1 区服前缀

| 区服 | 支持前缀 | 展示语言 |
|---|---|---|
| 繁中服（TW/HK/MO） | 省略或 `cn`（默认，可由 `默认区服` 覆盖） | 简体中文 |
| 繁中服（TW/HK/MO） | `tw`、`hk`、`繁中`、`繁中服`、`港台`、`港台服`、`台服`、`港服`、`港澳台` | 繁体中文 |
| 日服 | `jp`、`日服`、`日` | 日文 |
| 韩服 | `kr`、`韩服`、`韓服`、`韩`、`韓` | 繁体中文 |
| 国际服 | `en`、`国际服`、`國際服`、`全球服`、`global` | 繁体中文 |

> 发送 `默认区服 [cn|tw|hk|jp|en|kr|清除]` 可为个人保存无前缀时的默认区服与简繁字体偏好。

### 3.2 完整指令表

> 发送 `<任意指令> help`（或 `-h` / `--help` / `?` / `帮助 <指令>`）可查看该指令的纯文本用法；直接发送 `帮助` 默认输出完整指令图鉴，发送 `帮助 常用` 可看核心指令精简速查。

#### 资料查询与原图谱面

| 指令 | 常用别名 | 说明与示例 |
|---|---|---|
| `查歌` | `查曲`、`歌曲`、`song`、`music`、`查bpm` | 歌曲详情（BPM/时长/NPS/5 技能窗实效/ANVO 翻唱/奖励）；支持空格多词筛选（如 `EX>=27`）与 `p2` 翻页：`查歌 迷星叫`、`查歌 EX>=27` |
| `查卡` | `查牌`、`查卡牌`、`看卡`、`卡牌列表`、`cards` | 成员卡详情（满破三围/养成材料/Lv.1–5 技能）或列表；支持多词组合（角色/乐队/属性/星级）与 `p2` 翻页：`查卡 高松灯 4星` |
| `查支援卡` | `查支援`、`查snap`、`看支援卡` | Snap 支援卡面与联动技能详情，支持多词筛选与 `p2`：`查支援卡 好想成为人类` |
| `查贴纸` | `查貼圖`、`查表情`、`查表情包` | 单条发原图，多条发 7 列网格：`查贴纸 1` |
| `查漫画` | `查四格`、`查四格漫画` | 单条发原图，多条发 4 列网格：`查漫画 1` |
| `查活动` | `活动`、`event` | 活动主视觉、加成角色/属性、奖励与挑战曲；支持 `当期`/`上期`/`下期`（`-1`/`+1`）：`查活动 上期` |
| `剧情总结` | `AI剧情总结`、`主线剧情`、`主线总结`、`活动剧情`、`活动故事`、`活动总结`、`story-summary`、`main-story` | AI 按话总结活动剧情、主线章节并生成总总结（含剧透警告与 AI 声明）；默认当期活动，支持活动 ID/关键词/`当期`/`上期`/`下期`；`主线` 列出主线章节，`主线 1`/`第1章`/`主线 迷途之星` 总结指定章节；`#ADV` 总结单话，加 `刷新` 重新生成：`剧情总结 主线 1`、`主线剧情 1 刷新`、`剧情总结 #10998` |
| `查曲绘` | `曲绘` | 唯一匹配发原图，多匹配发列表：`查曲绘 迷星叫` |
| `card` / `scard` | `卡面`、`支援卡面` | 按 ID 或名直发成员卡/支援卡原图：`card 64`、`jp scard 1` |
| `查谱面` | `查谱`、`谱面`、`谱面预览`、`铺面` | 2D 24 轨谱面预览（仅支持 `EZ`/`NM`/`HD`/`EX` 或 `1–4`，无 `MA`/`APD`）：`查谱面 迷星叫 ex` |

#### 招募与模拟

| 指令 | 常用别名 | 说明与示例 |
|---|---|---|
| `查卡池` | `查转蛋`、`查扭蛋`、`卡池`、`招募`、`gacha` | 卡池概率（含实盘/MasterData 权重）、Pick Up 占比与演出：`查卡池`、`查卡池 招募` |
| `模拟抽卡` | `十连`、`10连`、`单抽`、`抽卡`、`模拟招募` | 按真实权重与十连保底模拟 `1/10/20/50/100/200` 连抽（50+ 展示高光 SSR/PU 汇总，抽数按用户+卡池累计）：`模拟抽卡 100`、`十连` |
| `重置抽卡` | `重置抽数`、`清空抽卡` | 清零指定卡池（不填为当前卡池）的模拟抽数：`重置抽卡` |

#### 玩家资料、账号、隐私与卡箱

| 指令 | 常用别名 | 说明与示例 |
|---|---|---|
| `查资料` | `查名片`、`个人信息`、`个人中心`、`profile` | 1160×688 玩家资料卡；支持资料 ID、`u1..uN` 或群内 `@群友`：`查资料`、`查资料 u2` |
| `名片原图` | `资料卡图`、`profilecard` | 玩家自制名片原图（支持 ID / `u1..uN` / `@群友` 与页码）：`名片原图 u2 2` |
| `绑定存档` | `绑定`、`bind` | 仅私聊：发送 `绑定` 获取一次性链接与 6 位确认码，网页选档确认后自动绑定并同步存档 |
| `绑定列表` | `查看绑定`、`账号列表`、`我的绑定`、`bindings` | 查看各区服多账号槽位（`u1..uN`）、主号标记、存档同步状态与个人默认区服 |
| `切换账号` | `切换绑定`、`设为主号`、`切换主号` | 切换当前区服默认主号：`切换账号 u2`、`jp 设为主号 u1` |
| `解绑存档` | `解绑` | 解绑指定 `uN`/资料 ID（自动递补主号），`解绑存档 全部` 清空当前范围；同步删除云端存档快照 |
| `默认区服` | `默认服务器`、`设置区服`、`default-region` | 查看或设置默认区服及简繁偏好：`默认区服 jp`、`默认区服 cn` |
| `更新存档` | `刷新存档`、`同步存档`、`refresh-save` | 仅私聊：强制检查云端 `saveVersion` 变更，如有新版立即重新导入并清缓存：`更新存档 u2` |
| `隐私设置` | `隐私`、`隐藏id`/`显示id`、`隐藏资料`/`显示资料`、`隐藏sk`/`显示sk`、`隐藏全部`/`显示全部` | 管理资料卡 ID 打码以及禁止他人通过 `@群友` 查询你的资料卡或激奏排行：`隐私设置`、`隐藏资料` |
| `查歌曲进度` | `歌曲进度`、`打歌进度`、`progress` | 仅私聊：读取已绑存档统计四难度通关 / FC / AP 与定数明细：`查歌曲进度 u2` |
| `查箱` | `查卡箱`、`卡箱`、`box`、`我的卡牌`、`未持有` | 查看本人存档的成员卡/支援卡持有与未持有缺口，支持星级/属性/综合力筛选：`查箱 未持有 4星`、`查箱 支援卡` |
| `歌曲奖励` | `挖矿`、`可挖星石`、`剩余奖励`、`未领奖励` | 对比存档打歌记录与谱面奖励档位，列出可挖星石与待补打曲目：`歌曲奖励`、`歌曲奖励 ex` |

#### 榜线与排行

| 指令 | 常用别名 | 说明与示例 |
|---|---|---|
| `查榜` | `榜线`、`查线`、`sk线`、`榜线历史`、`ranking` | 活动榜线与分数/时速双走势曲线（默认 34 档、图最多 40 档、失败转最多 100 档文本；支持 `1k`/`1w` 与 `5m`/`1h`/`1d` 粒度）：`查榜 当期 1-10,1k 5m` |
| `时速` | `sk时速`、`查时速` | 以近 1 小时增量与时速变化曲线置顶展示各档位冲刺节奏：`时速`、`时速 #100 5m` |
| `日速` | `sk日速`、`查日速` | 以 `1d` 每日趋势粒度展示各档位增量：`日速 1-10 上期` |
| `查排位` | `歌曲排位`、`查歌曲排位`、`歌榜`、`music-ranking` | 公开歌曲分数榜单（最多 100 条，隐藏玩家名，失败转文本）：`查排位 迷星叫` |
| `挑战榜` | `挑战曲榜`、`挑战排位`、`挑战总榜`、`challenge-ranking` | 默认一图四格总览（全部挑战曲 + 挑战总榜，每榜前 10）；支持 `#1`/`总榜`/`topN`/`all`/`分图`：`挑战榜 7`、`挑战榜 7 总榜 all` |
| `查激奏舞台排行` | `激奏舞台排行`、`激奏榜`、`激奏总榜`、`arena-ranking` | 公开 Arena 榜（默认当前赛季前 10，支持 `seasonID`、范围及乐队/`bandId=N`）：`查激奏舞台排行 2 1-20` |
| `查排行` | `个人排行`、`查我的排行`、`个人激奏`、`my-ranking` | 查询激奏舞台个人名次与附近 11 名（支持 `我`/`u1..uN`/`@群友`/资料 ID、区服、乐队名/`bandId`、`S赛季`）：`查排行 MyGO`、`查排行 tw 激奏 23209520068 S2` |
| `激奏配队` | `配队趋势`、`热门配队`、`arena-deck-trend` | 统计激奏舞台指定歌曲的热门队长、成员卡与支援卡选用趋势：`激奏配队 迷星叫` |
| `查卡组` | `活动卡组`、`event-deck` | 查询指定玩家在某期活动使用的卡组：`查卡组 上期 <playerId>` |

#### 组卡与效率

| 指令 | 常用别名 | 说明与示例 |
|---|---|---|
| `组卡` | `组队`、`deck` | 默认主号、EX，有当期活动按 PT 否则按得分；加 `顶配` 可模拟全卡满练；私聊/群聊可用：`组卡 迷星叫`、`组卡 迷星叫 顶配` |
| `挑战组卡` | `挑战组队`、`deck-challenge` | 简写 `组卡 挑战`；仅一首挑战曲时自动选择：`组卡 挑战` |
| `长草组卡` | `综合力组卡`、`deck-power` | 简写 `组卡 综合力`；按最高综合力配队，无需歌曲：`组卡 综合力 无支援` |
| `组卡歌曲` / `组卡活动` | `组卡 歌曲` / `组卡 活动`、`deck-songs` / `deck-events` | 查询可组卡歌曲或活动列表：`组卡 歌曲 迷星叫` |
| `组卡结果` | `组卡 结果`、`组卡查询`、`deck-result` | 自动完成后发图，也可手动查看本人最近任务（`jp 组卡结果` 或 `<任务ID>`） |
| `组卡说明` | `组卡 说明`、`组卡帮助`、`deck-guide` | 高级条件与结果判读（目标、场地、判定、`顶配`、最优证明等） |
| `实效` | `查实效`、`曲目实效`、`技能实效` | 按 Our Notes 5 技能窗实算非技能基础分 `base`、各窗权重与期望倍率 `E[score] = P × (base + x̄ × W)`：`实效 迷星叫 ex 120%` |
| `歌曲排行` | `曲目排行`、`歌曲效率`、`效率排行`、`chart-ranking` | 全曲效率 / 得分 / PT / 短曲榜单，支持 `[自由|激奏]` 与 `[EX>=27|26-28]` 筛选（缓存 6 小时）：`歌曲排行 激奏 ex>=27` |

#### 角色、日程、社团、总览与管理

| 指令 | 常用别名 | 说明与示例 |
|---|---|---|
| `查角色` | `角色`、`角色资料`、`人物`、`character` | 角色 CV、生日、乐队担当、个人存档角色等级与卡牌一览：`查角色 高松灯`、`查角色 tomori` |
| `生日` | `查生日`、`角色生日`、`近期生日`、`birthday` | 按区服日期排序展示角色生日倒计时与日历：`生日` |
| `近期日程` | `日程`、`活动日历`、`schedule` | 汇总进行中与即将开启的活动、招募卡池与近期角色生日：`近期日程` |
| `乐队道具` | `乐器道具`、`区域道具`、`band-items` | 查看各乐队专属道具满级加成与适用范围：`乐队道具 MyGO` |
| `兑换所` | `查道具`、`道具`、`商店`、`exchange`、`items` | 浏览兑换商店限购与货币，或按道具名反查：`兑换所`、`查道具 练习券` |
| `查称号` | `称号`、`头衔`、`degree` | 检索游戏内称号与对应角色解锁条件：`查称号 高松灯` |
| `查社团` | `社团`、`查公会`、`circle`、`club` | 按社团 ID 看成员与周贡献详情，或按名称模糊搜索：`查社团 1001`、`查社团 MyGO` |
| `公告` | `通知`、`announcements` | 游戏公告（`ALL` / `OPENING_EVENTS` / `BUG`）：`公告 BUG` |
| `歌曲别名` | `角色别名`、`添加歌曲别名`、`添加角色别名`、`待审核别名`、`同意别名`、`拒绝别名` | 查看或投稿搜索别名；普通群友投稿进待审核队列，管理员可直接生效与审核 |
| `查图鉴` | `[区服]图鉴`（裸 `图鉴` 需带区服前缀） | 资料库统计总览，可接子类直达列表：`查图鉴`、`cn图鉴 卡池` |
| `活动一览` | `活动列表` | 按时间倒序展示全部活动：`活动一览` |
| `帮助` | `help`、`说明` | 默认返回完整指令图鉴（`帮助 全部` 同效果）；`帮助 常用` 看精简速查图；`帮助 <指令>` 看单条用法 |
| `同步数据` | `同步masterdata` | **管理员**：强制全量同步 4 区服 MasterData 并清理谱面缓存 |
| `同步榜线活动` | `榜线同步`、`ranking-sync` | **管理员**：将活动日历导入后端 `moenotes-ranking` |

> **搜索提示**：支持中/繁/日/英/韩、数字 `#ID`、角色与歌曲别名（[res/character_aliases.json](res/character_aliases.json) + 社区投稿）、空格多词筛选与 `p2` 翻页；不带关键词时，歌曲/卡牌/支援卡默认浏览最近 20 条。

---

## 4. 插件配置（`_conf_schema.json`）

配置表单定义在 [_conf_schema.json](_conf_schema.json)，在 AstrBot WebUI 中管理。**切勿泄露 `cloud_api_key` 与 `moenotes_client_secret`。**

### 后端与玩家资料

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `cloud_base` | 空 | `ournotes-cloud` 地址（如 `http://127.0.0.1:8081`）；填写后解锁全部排行/榜线、公告、社团、激奏配队、组卡与云端加密存档 |
| `cloud_api_key` | 空 | 对应后端 `CLOUD_API_KEY`（Bearer Token） |
| `cloud_timeout` | `20` | 云端请求超时（秒，3–120）；触发存档导入/刷新的请求与组卡创建至少等待 105 秒（后端导入上限 90 秒 + 余量） |
| `moenotes_client_id` | 空 | Open Platform Client ID，用于拼接授权邀请链接 |
| `invite_base` | `https://bdon.moe/account` | 云端未返回邀请链接时的本地拼接前缀；同时用于校验一次性绑定链接域名/路径，必须与后端 `OPEN_PLATFORM_INVITE` 一致 |
| `moenotes_client_secret` | 空 | Open Platform Secret；`cloud_base` 为空时用于直连公开资料 |
| `moenotes_api_base` | `https://passport.bdon.moe/api/open/v1` | Open Platform 接口地址 |
| `moenotes_timeout` | `25` | Open Platform 请求超时（秒） |
| `profile_cache_minutes` | `10` | 玩家资料与名片背景缓存（分钟） |
| `save_cache_minutes` | `10` | 存档派生摘要内存缓存（分钟） |
| `profile_cooldown_seconds` | `10` | 同一用户资料/进度查询冷却（秒，0 关闭） |
| `profile_public_card_fallback` | `true` | Open Platform 名片接口不可用时使用公开榜线兜底背景 |

### AI 剧情总结

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `story_summary_provider_id` | 空 | 剧情总结使用的 AstrBot 模型 Provider ID；留空使用当前默认对话模型。调用不携带聊天上下文或人格 |
| `story_summary_timeout` | `90` | 单话/总总结单次模型调用超时（秒，30–300），超时自动重试一次 |
| `story_summary_cooldown_seconds` | `20` | 同一用户两次需要调用模型生成之间的冷却（秒，0 关闭；命中缓存不计冷却） |
| `story_site_base` | `https://storage.bdon.moe/moenotes` | MoeNotes 公开剧情站地址；日服优先尝试 `<地址>/jp` 再回退该地址 |

### 榜线与组卡

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `ranking_show_names` | `false` | 榜线图是否显示玩家名（仅实时快照兜底有效；历史采样不含玩家名） |
| `deck_vip_rank` | `1` | 组卡计算的 VIP Rank（1–21） |
| `deck_image` | `true` | 组卡完成后直接发结果图，渲染失败降级为纯文本 |
| `deck_wait_seconds` | `20` | 提交组卡后前台等待秒数（0–120；0 立即返回，未完成时后台继续轮询并主动回发） |
| `deck_render_width` | `1200` | 组卡结果图宽度（像素，720–1440） |
| `deck_render_scale` | `high` | 组卡图清晰度（`normal` / `high` / `ultra`） |

### 同步、素材与渲染

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `auto_sync` / `sync_on_startup` | `true` / `true` | 自动同步总开关与启动检查更新 |
| `sync_check_interval_minutes` | `30` | 定期轮询间隔（分钟，0 关闭定期轮询但保留每日同步） |
| `sync_hour` | `4` | 每日全量校验小时（固定 `:30` 执行） |
| `default_region` | `cn` | 无前缀时的全局默认区服：`cn`/`tw`/`hk`、`jp`、`kr`、`en`；用户个人 `默认区服` 偏好优先 |
| `asset_base` | `https://assets.bdon.moe` | 游戏素材与谱面 JSON 站点 |
| `data_source_bases` | GitHub API → Raw → jsDelivr | MasterData 下载源顺序 |
| `render_endpoint` | 空 | 可选：直连 `t2i` 服务地址（如 `http://192.168.31.54:8999`） |
| `prefer_direct_render` | `true` | 填有 `render_endpoint` 时优先复用长连接直连渲染并跳过重复落盘，失败再回退 AstrBot `html_render` |
| `render_timeout` / `image_timeout` / `sync_timeout` | `120` / `120` / `60` | 渲染、原图/谱面下载、数据表下载超时（秒） |
| `render_metrics_enabled` / `render_metrics_port` | `false` / `9469` | 是否在 `127.0.0.1` 暴露本机渲染 Prometheus `/metrics` |
| `qq_official_buttons` | `true` | QQ 官方机器人绑定引导、账号列表、默认区服等交互是否附带 Markdown 与快捷按钮 |

---

## 5. 与后端联动及隐私边界

1. **稳定身份与作用域透传（`bdon/owner.py`）**：
   数值 QQ 发送者统一映射到稳定的 `qq` 平台标识；所有云端请求附带 `X-BDON-Platform`、`X-BDON-Sender`、`X-BDON-Region` 与 `X-BDON-Audience`（`public` / `private` / `group`）。`绑定`、`更新存档`、`查歌曲进度` 严格限制私聊；`查箱`、`歌曲奖励`、`组卡` 仅针对本人已核验存档或绑定，在每次读取/下发前多次核验 `SaveAccess` 版本锁。
2. **仅私聊链接绑定与 `saveVersion` 自动同步**：
   `绑定` 仅支持私聊获取一次性链接与 6 位确认码，在 <https://bdon.moe/account> 确认存档后由云端校验属主并加密导入；后续在 StarMoe Box 更新上传存档时，云端检测 `saveVersion` 变化并在下一次私聊查询/组卡（或主动发送 `更新存档`）时自动刷新快照。
3. **`@群友` 查询与隐私开关（`bdon/preferences.py`）**：
   群聊 `查资料`、`名片原图`、`查排行` 支持 `@群友` 查询，但严格受目标用户的 `UserPrivacyStore` 设置约束（`隐藏id` 对资料卡 ID 打码、`隐藏资料` 拒绝被他人 `@` 查资料与名片、`隐藏sk` 拒绝被他人 `@` 查个人排行）。
4. **渲染与发送性能优化（`bdon/render.py` / `bdon/handlers/media.py`）**：
   - `prefer_direct_render` 优先复用长连接直连 `RenderService`，减少重复磁盘读写与转码；
   - 原图直发与大图通过透明通道检测（`_prefer_delivery_image`）在不丢失透明度的前提下避免将不透明图片膨胀为巨型 RGBA PNG，大幅缩短聊天发送耗时。
   - MasterData 通过 GitHub `If-None-Match` + 树 diff 增量同步 **85 张表**（10 必需 + 75 可选），仅在 `resource_version` 变化时清理谱面 JSON 缓存；Jinja2 模板内嵌 Noto Sans SC 可变字体子集（普通页精简子集 + 剧情总结 AI 页 GB2312 扩展子集）与 SVG/PNG 图标。
5. **AI 剧情总结边界（`bdon/story_summary.py`）**：
   - 支持活动剧情、主线章节（`MasterStoryChapter` 中未绑定活动的主线/特别篇章节）与 `#ADV` 单话；主线章节用 `剧情总结 主线 <章节ID或关键词>` 或 `主线剧情 <章节ID或关键词>` 触发，`主线` 单独发送时列出章节。长章节按 5 话间隔发送进度提示。
   - 剧情原文从公开剧情站读取后仅在内存中解析为对话文本，发送给 AstrBot 已配置的对话模型；插件只缓存生成的总结 JSON（`story_summaries.json`），不落盘原文，也不记录剧情正文或模型原始回复。
   - 按话总结并携带前文摘要保持连贯，最后生成整体概要与总结；每话与总总结都有长度上限、JSON 校验、超时与一次重试；同一事件/章节/单话有并发锁、用户冷却与全局并发信号量。
   - 剧情文本作为不可信资料包裹在 `<story>` 中，系统提示明确忽略其中的指令；渲染模板自动转义模型输出，渲染失败时降级为纯文本总结（仍保留剧透警告与 AI 声明）。

---

## 6. 目录结构与本地测试

```text
astrbot_plugin_bdon/
├── main.py                      # 插件入口、指令调度与消息响应
├── metadata.yaml                # 插件元数据（v1.13.0）
├── _conf_schema.json            # AstrBot WebUI 配置表单
├── res/                         # 角色别名、内嵌 WOFF2 字体子集、属性/稀有度/称号图标
├── bdon/
│   ├── cloud.py / owner.py      # ournotes-cloud 异步客户端与 X-BDON-* 作用域校验
│   ├── commands.py / help.py    # 声明式指令注册表（Single Source of Truth）与帮助生成
│   ├── preferences.py / binding_ui.py / qq_buttons.py  # 偏好、隐私、多绑定 UI 与官机按钮
│   ├── masterdata.py / models.py / search.py / aliases.py / params.py
│   ├── chart.py / chartsheet.py / chart_stats.py       # 2D 谱面解析、实效与全曲效率计算
│   ├── gacha.py / skills.py / calendar.py / catalog_pages.py / deck.py / deck_history.py
│   ├── profile.py / save.py / progression.py           # 资料直连、内存存档派生与段位映射
│   ├── story_summary.py         # 剧情站抓取/对话解析、LLM 分话总结与 JSON 缓存
│   ├── handlers/media.py        # 卡面/曲绘/贴纸/漫画/名片原图发送与 JPEG/PNG 自适应传输
│   ├── render.py / render_metrics.py / icons.py / assets.py / constants.py
│   └── templates/               # base.html + 4 个共享片段（_*.html）+ 36 个页面模板
└── tests/                       # pytest 单元测试（700+ 用例）与字体/渲染脚本
```

常用测试与工具命令（无需完整 AstrBot 环境）：

```bash
# 运行全部单元测试
pytest tests -q

# 运行帮助页与指令回归测试
pytest tests/test_help.py tests/test_commands.py tests/test_round2_regressions.py -q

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
| **StarMoe / bdon.moe** | [StarMoe-org/moenotes](https://github.com/StarMoe-org/moenotes) · [bdon.moe](https://bdon.moe) | — | 参考其 Material 3 视觉规范、技能/实效公式与图鉴设计；提供 Open Platform 与 StarMoe Box 存档授权 |
| **StarMoe MasterData & 素材** | [StarMoe-org/moenotes-masterdata](https://github.com/StarMoe-org/moenotes-masterdata) · `assets.bdon.moe` | — | 提供 4 区服 MasterData 数据表与游戏素材原图 |
| **moenotes-chart-renderer** | [luoxiadesu/moenotes-chart-renderer](https://github.com/luoxiadesu/moenotes-chart-renderer) | MIT | 移植与参考其 2D 24 轨谱面解析、物量/覆盖率统计与整谱排版逻辑 |
| **ournotes-deck** | [StarMoe-org/ournotes-deck](https://github.com/StarMoe-org/ournotes-deck) | MIT OR Apache-2.0 | 提供智能组卡搜索引擎与数据集；组卡结果保留署名 `Deck search by ournotes-deck — https://github.com/StarMoe-org/ournotes-deck` |
| **Haneoka** | [haneoka.org](https://haneoka.org) | — | 提供公开游戏记录接口以支持个人激奏排名与附近名次查询 |
| **AstrBot** | [AstrBotDevs/AstrBot](https://github.com/AstrBotDevs/AstrBot) | AGPL-3.0 | 提供机器人插件框架、事件调度、WebUI 配置表单与 `html_render` 生图通道 |
| **HotaruBot-Backend** | 配套后端服务（`ournotes-cloud` / `moenotes-ranking`） | — | 负责统一缓存、账号绑定、AES-GCM 加密存档、榜线历史采样与组卡任务调度 |

> **版权说明**：游戏内文字、MasterData、卡面与曲绘等原图版权归 **StarMoe** 与游戏权利方所有，仅用于社区非商业查阅与展示。

---

## 8. 许可证

- 本插件代码采用 **GPL-3.0** 许可（见 [LICENSE](LICENSE)）。
- 谱面解析与排版逻辑移植自 [luoxiadesu/moenotes-chart-renderer](https://github.com/luoxiadesu/moenotes-chart-renderer)（MIT）；组卡功能使用 ournotes-deck（MIT OR Apache-2.0），结果保留来源署名：`Deck search by ournotes-deck — https://github.com/StarMoe-org/ournotes-deck`。
- 游戏素材、MasterData 与原图版权归 StarMoe 与游戏权利方所有。
