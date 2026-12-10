---
name: mhxy-daily-runner
description: >-
  Run and monitor local macOS Fantasy Westward Journey (梦幻西游手游) automation scripts.
  Use this skill whenever the user says "执行日常任务", "跑今天的日常", "梦幻西游日常",
  "测试日常脚本", "执行每周考古" / "跑考古任务", or "挖铲子" / "使用洛阳铲和分金铲" / "卖高仿和赝品古董".
---

# 梦幻西游手游自动化执行技能（mhxy-daily-runner）

本技能通过本机 macOS 原生 Apple Vision OCR 与 Quartz 窗口事件，以「纯启动 / 纯交接模式」自动完成梦幻西游每日四项日常或每周一次考古任务。

## 目录结构与职责划分（严格区分每日与每周）

所有脚本均位于本 Skill 目录下的 `scripts/` 子目录（首次运行会自动编译 `vision_ocr.swift`）：

- **每日四项日常（每天一次）**：[mhxy_daily.py](./scripts/mhxy_daily.py)
  - 严格顺序：**师门任务（10/10）→ 宝图任务（10/10）→ 秘境降妖（25 关）→ 运镖（普通镖银 3/3）→ 活动页核验与自动领取达标活跃宝箱**
  - 独立日志：`logs/daily/daily_YYYY-MM-DD_HHMMSS.md`
- **每周考古任务（一周一次，20 环）**：[mhxy_weekly_kaogu.py](./scripts/mhxy_weekly_kaogu.py)
  - 需先在游戏内接取本周考古任务（任务栏出现 `考古-...` 或 `工坊-...`）
  - 独立日志：`logs/weekly/kaogu_YYYY-Www_YYYY-MM-DD_HHMMSS.md`
- **挖铲子与清理古董（按需独立执行）**：[mhxy_shovels.py](./scripts/mhxy_shovels.py)
  - 自动用完包裹内的「洛阳铲」和「分金铲」（各 10 次，自动检测活力余额），并将挖出的「高仿」与「赝品」古董自动寻路售卖给洛阳杂货商人（绝不触碰真品）
  - 独立日志：`logs/shovels/shovels_YYYY-MM-DD_HHMMSS.md`
- **本地常驻 OCR 服务**：[vision_ocr.swift](./scripts/vision_ocr.swift)

## 口令映射与执行命令

执行时先切换到本 `SKILL.md` 所在目录（记为 `<SKILL_DIR>`）：

1. **执行每日全部四项日常**（用户说「执行日常任务」「跑今天的日常」「完成日常任务」）：
   ```bash
   python3 <SKILL_DIR>/scripts/mhxy_daily.py
   ```
2. **仅补跑部分日常**（如用户说「只跑秘境和运镖」）：
   ```bash
   python3 <SKILL_DIR>/scripts/mhxy_daily.py --tasks mijing,yunbiao
   ```
   可用任务键：`shimen`, `baotu`, `mijing`, `yunbiao`；如需不自动领活跃宝箱，追加 `--no-claim-chests`。
3. **安全测试（仅后台识别窗口与 OCR，不点击鼠标）**（用户说「测试日常脚本」）：
   ```bash
   python3 <SKILL_DIR>/scripts/mhxy_daily.py --dry-run
   ```
4. **执行每周一次考古（20 环）**（用户说「执行每周考古」「跑考古任务」）：
   ```bash
   python3 <SKILL_DIR>/scripts/mhxy_weekly_kaogu.py
   ```
   - 若以退出码 `2` 退出，表示遇到银瓶师姐古籍双选或吴举人答题等需判断的界面：立即读取 `<SKILL_DIR>/kaogu_need_help.png`，选出正确答案点击后再次运行 `python3 <SKILL_DIR>/scripts/mhxy_weekly_kaogu.py` 续跑直至全部 20 环完成。
5. **挖洛阳铲/分金铲并售卖高仿与赝品古董**（用户说「挖铲子」「使用洛阳铲和分金铲」「卖高仿和赝品古董」）：
   ```bash
   # 一键先挖完洛阳铲/分金铲，再把高仿与赝品古董全卖给洛阳杂货商人
   python3 <SKILL_DIR>/scripts/mhxy_shovels.py --mode all

   # 仅挖铲子 / 仅卖高仿与赝品古董
   python3 <SKILL_DIR>/scripts/mhxy_shovels.py --mode dig
   python3 <SKILL_DIR>/scripts/mhxy_shovels.py --mode sell
   ```

## 运行与监控规范

- 启动命令时使用后台运行并设置较长通知超时（例如 `WaitMsBeforeAsync: 8000`、`NotificationTimeoutSeconds: 420`），观察前几秒日志确认已正常识别窗口并启动后被动等待完成通知，不要频繁轮询。
- **纯启动 / 纯交接原则**：不要在任务进行中干预游戏内置自动寻路与自动完成；前一项任务若未在活动页明确确认完成，绝不乱序跳过执行下一项。
- **窗口匹配与点击约束**：仅按所属进程名（`梦幻西游` / `Game`）匹配窗口 ID，绝不按窗口标题模糊匹配；等待期通过 `screencapture -x -o -l<wid>` 后台截屏，仅在点击按键瞬间短暂置顶游戏窗口（`com.netease.my` 会忽略非前台进程点击）。
- **验证与汇报**：脚本正常退出（exit code 0）后，从日志读取各任务耗时、最终活跃度、已领取的活跃宝箱列表及日志文件路径，简洁汇报给用户。
