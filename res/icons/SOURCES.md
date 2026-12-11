# 静态 UI 素材来源清单

本目录仅收纳轻量级静态 UI 图标与卡框 PNG/WebP，严禁存放角色立绘、卡面插画或头像等大图资源（大图统一经 `bdon/assets.py` 走远端 CDN + 回退）。

## 素材来源
- 上游路径：`d:\Users\桌面\StarMoe\moenotes\public\assets`
- 同步方式：按前缀白名单复制静态 UI 资源（不读取业务源码）

## 资源分类（共 42 类基础标识）
1. **属性图标（5）**：`CardType-{Red,Blue,Green,Yellow,Purple}`
2. **稀有度角标（8）**：`RarityIcon_{R,SR,SSR,BD}`、`SP_CardRarityIcon_{R,SR,SSR,EX}`
3. **成员卡框（8）**：
   - 3:4 竖卡：`FrameMemberThum_{R,SR,SSR,BD}.png`（216×288）
   - 1:1 方卡：`FrameSquare_{R,SR,SSR,BD}.png`（288×288）
4. **支援卡框（8）**：
   - 16:9 宽卡：`FrameSupportThum_{R,SR,SSR,EX}.png`（512×288）
   - 1:1 方卡：`FrameSupportThum_1x1_{R,SR,SSR,EX}.png`（288×288）
5. **突破 / 觉醒等级标（12）**：
   - 成员卡：`CardRank{0..5}.png`
   - 支援卡：`SupportCardRank{0..5}.png`

## 一键同步命令（PowerShell）

```powershell
$src = "d:\Users\桌面\StarMoe\moenotes\public\assets"
$dst = "d:\Users\桌面\astrbot-work\plugins\astrbot_plugin_bdon\res\icons"
Get-ChildItem -Path $src -File |
  Where-Object { $_.Name -match "^(CardType-|RarityIcon_|SP_CardRarityIcon_|FrameMemberThum_|FrameSquare_|FrameSupportThum_|CardRank|SupportCardRank)" } |
  ForEach-Object { Copy-Item $_.FullName (Join-Path $dst $_.Name) -Force }
```
