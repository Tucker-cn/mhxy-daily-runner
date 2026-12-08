#!/usr/bin/env python3
"""
梦幻西游手游（macOS）每周考古/工坊任务（20 环）极速监控自动完成脚本
说明：本任务为「每周一次」，与每日四项日常任务（mhxy_daily.py）完全独立，日志单独存放在 logs/weekly/。
遇到古籍双选或吴举人答题等需要理解题目的界面时，自动保存截图并以退出码 2 交由人工/Agent 精准作答。
"""

import datetime
import re
import shutil
import signal
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

BASE_DIR = Path(__file__).resolve().parent
REPO_DIR = BASE_DIR.parent
sys.path.insert(0, str(BASE_DIR))

from mhxy_daily import (  # noqa: E402
    GameController,
    OCRBox,
    dismiss_blocking_popups,
    ensure_auto_combat,
    ensure_ocr_binary,
    find_all,
    find_first,
    is_in_combat,
)

WEEKLY_LOG_DIR = REPO_DIR / "logs" / "weekly"
NEED_HELP_SHOT = REPO_DIR / "kaogu_need_help.png"

# NPC 对话菜单里，优先点击的考古/工坊任务相关选项关键词（按优先级排序）
PRIORITY_DIALOG_KEYWORDS = (
    "进入战斗",
    "请赐教",
    "开始切磋",
    "切磋",
    "开战",
    "准备好了",
    "回答问题",
    "工坊任务",
    "考古任务",
    "探险",
    "探寻",
    "书画",
    "鉴宝",
    "古迹",
    "开始",
    "继续",
    "我来",
    "好的",
    "同意",
    "接受",
    "交谈",
)

# 绝不误点的非任务对话菜单项
FORBIDDEN_DIALOG_KEYWORDS = (
    "我的考古",
    "专精转换",
    "冻结考古",
    "学习考古",
    "文物长廊",
    "浏览",
    "招募",
    "退出",
    "离开",
)

# 绝不误点的非任务物品
FORBIDDEN_USE_ITEMS = ("忘川石", "金柳露", "净瓶玉露", "藏宝图", "回梦丹", "九转金丹", "修炼果")


class WeeklyKaoguLogger:
    """每周考古任务专属日志记录器（与每日日常日志完全分离）。"""

    def __init__(self):
        WEEKLY_LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.start_time = datetime.datetime.now()
        iso_year, iso_week, _ = self.start_time.isocalendar()
        ts = self.start_time.strftime("%Y-%m-%d_%H%M%S")
        self.week_label = f"{iso_year}-W{iso_week:02d}"
        self.log_path = WEEKLY_LOG_DIR / f"kaogu_{self.week_label}_{ts}.md"
        self.status = "进行中"
        self.current_ring: Optional[int] = None
        self.events: List[Tuple[str, str]] = []
        self.flush()

    def log(self, msg: str):
        now = datetime.datetime.now().strftime("%H:%M:%S")
        print(f"[{now}] {msg}", flush=True)
        self.events.append((now, msg))
        self.flush()

    def set_progress(self, ring: Optional[int] = None, status: Optional[str] = None):
        if ring is not None:
            self.current_ring = ring
        if status is not None:
            self.status = status
        self.flush()

    def flush(self):
        sec = int((datetime.datetime.now() - self.start_time).total_seconds())
        m, s = divmod(sec, 60)
        ring_str = f"{self.current_ring}/20" if self.current_ring is not None else "未知/20"
        lines = [
            f"# 梦幻西游每周考古任务记录（{self.week_label} · {self.start_time.strftime('%Y-%m-%d %H:%M:%S')}）",
            "",
            "- **周期类型**：每周一次（20 环考古/工坊任务）",
            f"- **当前状态**：{self.status}",
            f"- **观测进度**：{ring_str}",
            f"- **本次运行耗时**：{m}分{s:02d}秒",
            "",
            "## 详细操作日志",
            "",
        ]
        for ts, msg in self.events:
            lines.append(f"- **{ts}** {msg}")
        lines.append("")
        self.log_path.write_text("\n".join(lines), encoding="utf-8")


def parse_kaogu_tracker(items: List[OCRBox]):
    """在右侧任务栏查找「考古」或「工坊」条目（以及任何 /20 环任务）及其环数 (cur, total)。"""
    tracker = find_first(items, "考古", region=(0.76, 0.16, 1.0, 0.62)) or find_first(
        items, "工坊", region=(0.76, 0.16, 1.0, 0.62)
    )
    if not tracker:
        for b in items:
            if 0.76 <= b.cx <= 1.0 and 0.16 <= b.cy <= 0.55 and re.search(r"\d+\s*/\s*20", b.text):
                tracker = b
                break
    if not tracker:
        return None, None, None
    region = (0.76, max(0.14, tracker.y - 0.02), 1.0, min(0.70, tracker.y + 0.12))
    nearby = [b.text.strip() for b in items if region[0] <= b.cx <= region[2] and region[1] <= b.cy <= region[3]]
    joined = " ".join(nearby)
    m = re.search(r"(\d+)\s*/\s*(\d+)", joined)
    cur = int(m.group(1)) if m else None
    tot = int(m.group(2)) if m else None
    return tracker, (cur, tot), joined


def has_bottom_npc_dialog(items: List[OCRBox]) -> bool:
    for b in items:
        if 0.32 <= b.cx <= 0.88 and 0.82 <= b.cy <= 0.96:
            t = b.text.strip()
            if len(t) >= 6 and not any(k in t for k in ("帮派", "世界", "系统", "当前", "队伍", "门派", "活跃")):
                return True
    return False


def main():
    ensure_ocr_binary()
    logger = WeeklyKaoguLogger()
    ctrl = GameController(logger, dry_run=False)

    def handle_sig(signum, frame):
        logger.set_progress(status="手动中断")
        logger.log("收到中断信号，正在安全退出...")
        ctrl.stop_ocr_server()
        ctrl.stop_caffeinate()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    ctrl.start_caffeinate()
    logger.log("🚀 开始监控梦幻西游页面并自动推进每周「考古/工坊」任务（20 环）")

    last_ring: Optional[int] = None
    last_tracker_text = ""
    last_click_tracker_ts = 0.0
    no_tracker_count = 0
    same_state_stuck_count = 0
    dialog_click_streak = 0

    try:
        max_deadline = time.time() + 25 * 60
        while time.time() < max_deadline:
            bounds, items = ctrl.capture_and_ocr()

            # 1. 关闭干扰弹窗
            if dismiss_blocking_popups(ctrl, bounds, items):
                continue

            # 2. 战斗中 -> 确保开启自动战斗
            if is_in_combat(items):
                ensure_auto_combat(ctrl, bounds, items)
                no_tracker_count = 0
                same_state_stuck_count = 0
                dialog_click_streak = 0
                time.sleep(2.0)
                continue

            # 2.5 古籍双选或吴举人答题 -> 立即截图交由人工/Agent 精准作答
            choice_btns = find_all(items, "选择", exact=True, region=(0.15, 0.45, 0.90, 0.78))
            if len(choice_btns) >= 2 or find_first(items, "请选择正确答案", region=(0.65, 0.35, 0.98, 0.72)):
                logger.set_progress(status="暂停等待答题")
                logger.log("⚠️ 检测到答题界面，保存截图交由 Agent/人工选择正确答案！")
                shutil.copy(BASE_DIR / "tmp_game.png", NEED_HELP_SHOT)
                sys.exit(2)

            # 3. 结算/确认按钮
            if find_first(items, "任务完成", region=(0.25, 0.20, 0.75, 0.55)) or find_first(
                items, "考古完成", region=(0.25, 0.20, 0.75, 0.55)
            ):
                ok_btn = find_first(items, "确定", region=(0.35, 0.55, 0.68, 0.85))
                if ok_btn:
                    ctrl.click_norm(ok_btn.cx, ok_btn.cy, "考古完成-确定", bounds)
                    time.sleep(1.0)
                    continue

            # 4. 右下角道具「使用」弹窗（例如「考古铲」，排除非任务物品）
            use_btn = find_first(items, "使用", exact=True, region=(0.76, 0.75, 0.95, 0.95))
            if use_btn:
                nearby_txt = " ".join(
                    b.text.strip()
                    for b in items
                    if 0.74 <= b.cx <= 0.96 and 0.62 <= b.cy <= 0.92
                )
                if any(f in nearby_txt for f in FORBIDDEN_USE_ITEMS):
                    ctrl.click_norm(0.905, 0.665, f"关闭非考古道具框({nearby_txt})", bounds)
                    time.sleep(0.6)
                    continue
                else:
                    ctrl.click_norm(use_btn.cx, use_btn.cy, f"使用考古道具({nearby_txt})", bounds)
                    same_state_stuck_count = 0
                    dialog_click_streak = 0
                    time.sleep(1.8)
                    continue

            # 5. 任务物品上交框
            submit_btn = find_first(items, "上交", exact=True, region=(0.62, 0.62, 0.96, 0.90)) or find_first(
                items, "给予", exact=True, region=(0.62, 0.62, 0.96, 0.90)
            )
            if submit_btn and (
                find_first(items, "任务物品选择", region=(0.55, 0.14, 0.98, 0.38))
                or find_first(items, "上交", region=(0.55, 0.14, 0.98, 0.88))
                or find_first(items, "给予", region=(0.55, 0.14, 0.98, 0.88))
            ):
                ctrl.click_norm(submit_btn.cx, submit_btn.cy, f"考古-{submit_btn.text}物品", bounds)
                same_state_stuck_count = 0
                dialog_click_streak = 0
                time.sleep(1.2)
                continue

            # 6. 商店/摆摊购买
            buy_btn = find_first(items, "购买", exact=True, region=(0.52, 0.62, 0.96, 0.92))
            if buy_btn and (
                find_first(items, "需求", region=(0.15, 0.15, 0.95, 0.85))
                or find_first(items, "商会", region=(0.15, 0.08, 0.78, 0.32))
                or find_first(items, "药店", region=(0.15, 0.08, 0.78, 0.32))
                or find_first(items, "摆摊", region=(0.15, 0.08, 0.78, 0.32))
                or find_first(items, "工坊", region=(0.15, 0.08, 0.78, 0.32))
            ):
                ctrl.click_norm(buy_btn.cx, buy_btn.cy, "考古-购买任务物品", bounds)
                same_state_stuck_count = 0
                dialog_click_streak = 0
                time.sleep(1.2)
                continue

            # 7. NPC 右侧选项菜单
            if find_first(items, "请选择要做的事", region=(0.68, 0.35, 0.98, 0.75)):
                clicked_opt = False
                for kw in PRIORITY_DIALOG_KEYWORDS:
                    opts = find_all(items, kw, region=(0.70, 0.45, 0.98, 0.88))
                    opts = [o for o in opts if not any(f in o.text for f in FORBIDDEN_DIALOG_KEYWORDS)]
                    if opts:
                        opt = opts[0]
                        ctrl.click_norm(opt.cx, opt.cy, f"对话选项-{opt.text}", bounds)
                        clicked_opt = True
                        same_state_stuck_count = 0
                        dialog_click_streak = 0
                        time.sleep(1.2)
                        break
                if clicked_opt:
                    continue
                logger.set_progress(status="暂停等待人工/Agent处理")
                logger.log("⚠️ 遇到未预设的对话选项/答题菜单，保存截图交由 Agent 处理！")
                shutil.copy(BASE_DIR / "tmp_game.png", NEED_HELP_SHOT)
                sys.exit(2)

            # 8. 检测右侧任务栏进度
            tracker, ring_info, tracker_txt = parse_kaogu_tracker(items)
            if tracker:
                no_tracker_count = 0
                cur, _ = ring_info
                if cur is not None and cur != last_ring:
                    last_ring = cur
                    logger.set_progress(ring=cur)
                    logger.log(f"📍 考古任务进度更新：{tracker_txt}")
                    same_state_stuck_count = 0
                    dialog_click_streak = 0
                elif tracker_txt != last_tracker_text:
                    last_tracker_text = tracker_txt
                    same_state_stuck_count = 0
                    dialog_click_streak = 0

                if has_bottom_npc_dialog(items):
                    dialog_click_streak += 1
                    if dialog_click_streak >= 5:
                        logger.set_progress(status="暂停等待人工/Agent处理")
                        logger.log("⚠️ 连续 5 次点击剧情对话栏未推进，保存截图交由 Agent 处理！")
                        shutil.copy(BASE_DIR / "tmp_game.png", NEED_HELP_SHOT)
                        sys.exit(2)
                    ctrl.click_norm(0.55, 0.90, "跳过NPC剧情对话", bounds)
                    time.sleep(0.7)
                    ctrl.click_norm(tracker.cx, tracker.cy + 0.015, f"推进考古({tracker_txt})", bounds)
                    last_click_tracker_ts = time.time()
                    time.sleep(1.5)
                    continue

                if find_first(items, "自动寻路", region=(0.30, 0.15, 0.75, 0.50)):
                    time.sleep(1.5)
                    continue

                if time.time() - last_click_tracker_ts > 3.5:
                    ctrl.click_norm(tracker.cx, tracker.cy + 0.015, f"点击任务栏({tracker_txt})", bounds)
                    last_click_tracker_ts = time.time()
                    same_state_stuck_count += 1
                    if same_state_stuck_count >= 5:
                        logger.set_progress(status="暂停等待人工/Agent处理")
                        logger.log("⚠️ 连续 5 次点击任务栏进度无变化，保存截图交由 Agent 处理！")
                        shutil.copy(BASE_DIR / "tmp_game.png", NEED_HELP_SHOT)
                        sys.exit(2)
                    time.sleep(2.0)
                    continue
            else:
                if has_bottom_npc_dialog(items):
                    dialog_click_streak += 1
                    if dialog_click_streak >= 5:
                        logger.set_progress(status="暂停等待人工/Agent处理")
                        logger.log("⚠️ 无任务栏状态下连续 5 次点击底部对话未消失，保存截图交由 Agent 处理！")
                        shutil.copy(BASE_DIR / "tmp_game.png", NEED_HELP_SHOT)
                        sys.exit(2)
                    ctrl.click_norm(0.55, 0.90, "关闭收尾剧情对话", bounds)
                    time.sleep(1.0)
                    continue

                has_main_hud = bool(
                    find_first(items, "任务", region=(0.76, 0.12, 0.94, 0.28))
                    or find_first(items, "三界之中", region=(0.75, 0.16, 1.0, 0.45))
                )
                if not has_main_hud:
                    same_state_stuck_count += 1
                    if same_state_stuck_count >= 3:
                        logger.set_progress(status="暂停等待人工/Agent处理")
                        logger.log("⚠️ 检测到非主界面（可能是小游戏/答题/结算弹窗），保存截图交由 Agent 处理！")
                        shutil.copy(BASE_DIR / "tmp_game.png", NEED_HELP_SHOT)
                        sys.exit(2)
                else:
                    empty_tracker = bool(find_first(items, "三界之中", region=(0.75, 0.16, 1.0, 0.45)))
                    if empty_tracker or last_ring == 20:
                        no_tracker_count += 1
                        if no_tracker_count >= 3:
                            logger.set_progress(ring=20, status="已完成")
                            logger.log(f"🎉 右侧任务栏已无考古/工坊任务，本周 20 环考古任务全部完成！日志：{logger.log_path}")
                            sys.exit(0)
                    else:
                        same_state_stuck_count += 1
                        if same_state_stuck_count >= 5:
                            logger.set_progress(status="暂停等待人工/Agent处理")
                            logger.log("⚠️ 未在任务栏发现考古/工坊条目且非空栏，保存截图交由 Agent 核查！")
                            shutil.copy(BASE_DIR / "tmp_game.png", NEED_HELP_SHOT)
                            sys.exit(2)

            time.sleep(1.2)

        logger.set_progress(status="超时退出")
        logger.log("⚠️ 每周考古监控超时（25分钟），退出。")
        sys.exit(1)
    finally:
        ctrl.stop_ocr_server()
        ctrl.stop_caffeinate()
        try:
            (BASE_DIR / "tmp_game.png").unlink(missing_ok=True)
        except Exception:
            pass


if __name__ == "__main__":
    main()
