# mhxy-daily-runner

适用于 **macOS + 梦幻西游手游桌面/客户端（`com.netease.my`）** 的 Antigravity Agent Skill 与本地极速自动化脚本，采用**纯启动 / 纯交接模式**与原生 Apple Vision OCR，只能自动完成师门-宝图-秘境-运镖四个日常任务和自动完成工坊任务。

## 功能概览

| 周期 | 脚本 | 任务内容 | 预计耗时 | 日志目录 |
| :--- | :--- | :--- | :--- | :--- |
| **每日一次** | `scripts/mhxy_daily.py` | 师门任务（10/10）→ 宝图任务（10/10）→ 秘境降妖（25 关）→ 运镖（3/3）→ 自动领取达标活跃宝箱 | 约 30–35 分钟 | `logs/daily/` |
| **每周一次** | `scripts/mhxy_weekly_kaogu.py` | 任务栏考古/工坊任务（20 环，遇古籍双选/举人答题自动截图暂停交由人工/Agent 精准作答） | 约 8–12 分钟 | `logs/weekly/` |
| **按需独立** | `scripts/mhxy_shovels.py` | 自动用完包裹内「洛阳铲 / 分金铲」（各 10 次）并将「高仿 / 赝品」古董卖给洛阳杂货商人（不碰真品） | 约 3–4 分钟 | `logs/shovels/` |

## 核心特性

- **原生 macOS 桌面软件（`梦幻助手.app`）**：基于 SwiftUI 构建（`app/`），支持勾选日常任务、一键启动/停止、实时日志流、权限直达入口，**纯本地离线 0 代理流量**。
- **纯启动 / 纯交接 + 打不过自动跳过**：充分信任游戏自带的自动寻路、自动战斗与自动完成机制；针对新号战败或秘境 BOSS 打不过等情况，自动识别战败/重复挑战失败，安全离开当前任务并顺延执行下一项。
- **智能弹窗清理与可靠点击**：原生 `AppKit` 激活窗口并等待焦点就绪，内置多类干扰弹窗识别与多策略关闭（按钮 / 候选叉号 / `ESC` / 空白处）。
- **本地原生 Vision OCR**：基于 `scripts/vision_ocr.swift` 的常驻服务（首次运行自动编译），热帧识别约 `0.3s`，零云端依赖。
- **无打扰后台监控**：等待期通过 `CGWindowID` 后台截屏不抢焦点，仅在点击按键的瞬间短暂置顶游戏窗口；自动挂载 `caffeinate` 防息屏锁屏。
- **动态窗口归一化坐标**：窗口任意移动或缩放均可精准点击，不依赖固定屏幕分辨率。

## 一键构建 macOS 桌面软件（梦幻助手.app）

```bash
bash app/build_app.sh
```

默认会在桌面生成自签名的 `~/Desktop/梦幻助手.app`（也可传入自定义输出目录，如 `bash app/build_app.sh /Applications`）。首次运行时请在「系统设置 → 隐私与安全性」中为「梦幻助手」开启**屏幕录制**与**辅助功能**权限。

## 环境要求（macOS）

1. macOS + Python 3（需安装 `pyobjc-framework-Quartz`，系统通常可 `pip3 install pyobjc-framework-Quartz`）
2. Xcode Command Line Tools（提供 `swiftc`，首次运行自动编译 `scripts/vision_ocr.swift`；如未安装可运行 `xcode-select --install`）
3. 在「系统设置 → 隐私与安全性」中为终端 / Antigravity 开启**屏幕录制**与**辅助功能**权限。

## 作为 Antigravity 全局 Skill 安装

将本仓库克隆到 `~/.gemini/config/skills/mhxy-daily-runner`：

```bash
git clone <你的私有仓库地址> ~/.gemini/config/skills/mhxy-daily-runner
```

安装完成后，在任意 Antigravity 对话中直接输入口令即可：
- `执行日常任务` / `跑今天的日常`
- `只跑秘境和运镖`
- `测试日常脚本`（安全干跑，只截屏识别不点击）
- `执行每周考古` / `跑考古任务`
- `挖铲子` / `卖高仿和赝品古董`

## 手动命令行运行

```bash
# 每日四项日常（含自动领活跃宝箱）
python3 scripts/mhxy_daily.py

# 安全测试（仅后台识别，不点击鼠标）
python3 scripts/mhxy_daily.py --dry-run

# 仅跑部分日常 / 不领活跃宝箱
python3 scripts/mhxy_daily.py --tasks mijing,yunbiao --no-claim-chests

# 每周一次考古（20 环）
python3 scripts/mhxy_weekly_kaogu.py

# 挖洛阳铲/分金铲 + 售卖高仿/赝品古董（可选 --mode dig 或 --mode sell）
python3 scripts/mhxy_shovels.py --mode all
```

## 说明

本仓库仅供个人在 macOS 上学习 UI 自动化与跨设备备份使用，请遵守相关软件与游戏服务条款。
