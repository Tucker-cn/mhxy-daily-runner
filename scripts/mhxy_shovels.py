#!/usr/bin/env python3
"""
梦幻西游手游（macOS）考古铲子挖掘 & 高仿/赝品古董自动售卖脚本
归属 Skill：mhxy-daily-runner（与每日四项日常、每周20环考古任务独立）

支持模式（--mode）：
  dig   仅使用包裹内的「洛阳铲」和「分金铲」直至次数用尽或活力不足
  sell  仅将包裹内的「高仿」和「赝品」古董通过「使用」寻路至洛阳杂货商人并一键售卖（绝不触碰真品）
  all   先挖完洛阳铲/分金铲，再自动把挖出的高仿与赝品古董全部卖给洛阳杂货商人（默认）
"""

import argparse
import datetime
import re
import signal
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

import Quartz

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

SHOVEL_LOG_DIR = REPO_DIR / "logs" / "shovels"

# 包裹右侧 5x5 物品格子中心归一化坐标（相对窗口）
BAG_COL_X = (0.534, 0.607, 0.679, 0.752, 0.824)
BAG_ROW_Y = (0.348, 0.443, 0.538, 0.633, 0.728)


class ShovelLogger:
    def __init__(self, dry_run: bool = False):
        SHOVEL_LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.start_time = datetime.datetime.now()
        self.dry_run = dry_run
        ts = self.start_time.strftime("%Y-%m-%d_%H%M%S")
        self.log_path = SHOVEL_LOG_DIR / f"shovels_{ts}.md"
        self.events: List[Tuple[str, str]] = []
        if not dry_run:
            self.flush()

    def log(self, msg: str):
        now = datetime.datetime.now().strftime("%H:%M:%S")
        print(f"[{now}] {msg}", flush=True)
        self.events.append((now, msg))
        if not self.dry_run:
            self.flush()

    def flush(self):
        sec = int((datetime.datetime.now() - self.start_time).total_seconds())
        m, s = divmod(sec, 60)
        lines = [
            f"# 梦幻西游挖铲子与古董售卖记录（{self.start_time.strftime('%Y-%m-%d %H:%M:%S')}）",
            "",
            f"- **耗时**：{m}分{s:02d}秒",
            "",
            "## 详细操作日志",
            "",
        ]
        for ts, msg in self.events:
            lines.append(f"- **{ts}** {msg}")
        lines.append("")
        self.log_path.write_text("\n".join(lines), encoding="utf-8")


def drag_norm(ctrl: GameController, x1: float, y1: float, x2: float, y2: float, steps: int = 12, duration: float = 0.35):
    ctrl.wait_if_locked()
    _, _, wx, wy, ww, wh = ctrl.get_window_info()
    sx1, sy1 = wx + x1 * ww, wy + y1 * wh
    sx2, sy2 = wx + x2 * ww, wy + y2 * wh
    ctrl.activate_game()
    time.sleep(0.05)
    Quartz.CGEventPost(
        Quartz.kCGHIDEventTap,
        Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (sx1, sy1), Quartz.kCGMouseButtonLeft),
    )
    time.sleep(0.04)
    Quartz.CGEventPost(
        Quartz.kCGHIDEventTap,
        Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDown, (sx1, sy1), Quartz.kCGMouseButtonLeft),
    )
    for i in range(1, steps + 1):
        t = i / steps
        nx = sx1 + (sx2 - sx1) * t
        ny = sy1 + (sy2 - sy1) * t
        Quartz.CGEventPost(
            Quartz.kCGHIDEventTap,
            Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDragged, (nx, ny), Quartz.kCGMouseButtonLeft),
        )
        time.sleep(duration / steps)
    Quartz.CGEventPost(
        Quartz.kCGHIDEventTap,
        Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseUp, (sx2, sy2), Quartz.kCGMouseButtonLeft),
    )


def is_bag_open(items: List[OCRBox]) -> bool:
    return bool(
        find_first(items, "物品", region=(0.48, 0.22, 0.72, 0.34))
        and find_first(items, "整理", region=(0.68, 0.74, 0.90, 0.88))
    )


def ensure_bag_open(ctrl: GameController, max_retries: int = 4) -> Tuple[Tuple[int, int, int, int], List[OCRBox]]:
    for _ in range(max_retries):
        bounds, items = ctrl.capture_and_ocr()
        if is_bag_open(items):
            return bounds, items
        if dismiss_blocking_popups(ctrl, bounds, items):
            continue
        # 若停在工坊·考古界面，先关闭
        if find_first(items, "消耗活力", region=(0.40, 0.65, 0.78, 0.80)):
            ctrl.click_norm(0.896, 0.228, "关闭工坊界面", bounds)
            time.sleep(0.6)
            continue
        # 若停在古董售卖界面，先关闭
        if find_first(items, "古董售卖", region=(0.35, 0.14, 0.65, 0.26)):
            ctrl.click_norm(0.903, 0.308, "关闭古董售卖界面", bounds)
            time.sleep(0.6)
            continue
        bag_btn = find_first(items, "包裹", region=(0.88, 0.78, 1.0, 0.96))
        if bag_btn:
            ctrl.click_norm(bag_btn.cx, bag_btn.cy - 0.02, "打开包裹", bounds)
        else:
            ctrl.click_norm(0.966, 0.864, "打开包裹(默认位)", bounds)
        time.sleep(1.0)
    return ctrl.capture_and_ocr()


def handle_post_dig_events(ctrl: GameController, logger: ShovelLogger, wait_sec: float = 3.0):
    """处理挖掘后可能出现的战斗或奖励确认框。"""
    end_t = time.time() + wait_sec
    while time.time() < end_t:
        bounds, items = ctrl.capture_and_ocr()
        if is_in_combat(items):
            logger.log("⚔️ 挖掘触发战斗，等待自动战斗结束...")
            while True:
                b2, i2 = ctrl.capture_and_ocr()
                if is_in_combat(i2):
                    ensure_auto_combat(ctrl, b2, i2)
                    time.sleep(2.5)
                else:
                    time.sleep(1.2)
                    break
            return
        for kw in ("确定", "领取", "收下", "确认"):
            btn = find_first(items, kw, exact=True, region=(0.30, 0.55, 0.75, 0.88))
            if btn:
                ctrl.click_norm(btn.cx, btn.cy, f"挖掘事件-{kw}", bounds)
                time.sleep(0.8)
                return
        time.sleep(0.7)


def scan_bag_for_item(
    ctrl: GameController, logger: ShovelLogger, target_names: Tuple[str, ...], max_scrolls: int = 3
) -> Optional[Tuple[str, float, float]]:
    """
    在打开的包裹中逐页扫描并点击格子，通过浮窗 OCR 精准定位目标道具（如 洛阳铲 / 分金铲）。
    """
    ensure_bag_open(ctrl)
    # 先上滑回顶
    drag_norm(ctrl, 0.68, 0.38, 0.68, 0.72)
    time.sleep(0.5)

    for page in range(max_scrolls + 1):
        bounds, items = ctrl.capture_and_ocr()
        if not is_bag_open(items):
            bounds, items = ensure_bag_open(ctrl)
        for ry in BAG_ROW_Y:
            for cx in BAG_COL_X:
                ctrl.click_norm(cx, ry, "", bounds)
                time.sleep(0.35)
                b_tip, i_tip = ctrl.capture_and_ocr()
                for tname in target_names:
                    if find_first(i_tip, tname, region=(0.15, 0.30, 0.54, 0.56)):
                        logger.log(f"🔎 在包裹定位到「{tname}」({cx:.3f}, {ry:.3f})")
                        return tname, cx, ry
        if page < max_scrolls:
            drag_norm(ctrl, 0.68, 0.70, 0.68, 0.36)
            time.sleep(0.6)
    return None


def dig_shovels(ctrl: GameController, logger: ShovelLogger, shovel_names: Tuple[str, ...] = ("洛阳铲", "分金铲")) -> dict:
    """自动用完包裹中所有洛阳铲和分金铲。"""
    summary = {n: 0 for n in shovel_names}
    for name in shovel_names:
        logger.log(f"⛏️ 正在包裹中查找「{name}」...")
        found = scan_bag_for_item(ctrl, logger, (name,))
        if not found:
            logger.log(f"包裹中未找到「{name}」，跳过。")
            continue
        _, slot_x, slot_y = found
        dig_count = 0

        for _ in range(15):
            bounds, items = ctrl.capture_and_ocr()
            if dismiss_blocking_popups(ctrl, bounds, items):
                continue

            # 0. 若右下角已有「挖掘」按钮，直接点挖掘
            dig_btn = find_first(items, "挖掘", exact=True, region=(0.76, 0.76, 0.96, 0.96))
            if dig_btn:
                ctrl.click_norm(dig_btn.cx, dig_btn.cy, f"{name}-挖掘", bounds)
                dig_count += 1
                handle_post_dig_events(ctrl, logger, wait_sec=3.0)
                continue

            # 1. 若停在「工坊·考古」界面，检查是否已 0/1 或活力不足
            if find_first(items, "消耗活力", region=(0.40, 0.65, 0.78, 0.80)):
                if find_first(items, "0/1", region=(0.46, 0.42, 0.68, 0.62)):
                    logger.log(f"✅ 「{name}」工坊栏已显示 0/1，全部用完（本次完成 {dig_count} 次）。")
                    ctrl.click_norm(0.896, 0.228, "关闭工坊界面", bounds)
                    time.sleep(0.6)
                    break
                line = " ".join(b.text for b in items if 0.40 <= b.cx <= 0.78 and 0.66 <= b.cy <= 0.78)
                m = re.search(r"(\d+)\s*/\s*(\d+)", line)
                if m and int(m.group(1)) < int(m.group(2)):
                    logger.log(f"⚠️ 活力不足（{m.group(1)}/{m.group(2)}），停止使用「{name}」。")
                    ctrl.click_norm(0.896, 0.228, "关闭工坊界面", bounds)
                    time.sleep(0.6)
                    break
                # 否则关掉工坊，回到包裹重新确认格子状态
                ctrl.click_norm(0.896, 0.228, "关闭工坊界面", bounds)
                time.sleep(0.6)
                continue

            # 2. 确保包裹打开，选中铲子格子确认仍存在
            bounds, items = ensure_bag_open(ctrl)
            ctrl.click_norm(slot_x, slot_y, f"选中{name}格子", bounds)
            time.sleep(0.7)
            b_tip, i_tip = ctrl.capture_and_ocr()
            if not find_first(i_tip, name, region=(0.15, 0.30, 0.54, 0.56)):
                logger.log(f"✅ 「{name}」已全部用完（本次完成 {dig_count} 次挖掘）。")
                break

            use_btn = find_first(i_tip, "使用", exact=True, region=(0.30, 0.52, 0.54, 0.74))
            if not use_btn:
                time.sleep(0.8)
                continue
            ctrl.click_norm(use_btn.cx, use_btn.cy, f"{name}-使用", b_tip)
            time.sleep(1.1)

            b_kg, i_kg = ctrl.capture_and_ocr()
            if find_first(i_kg, "0/1", region=(0.46, 0.42, 0.68, 0.62)):
                ctrl.click_norm(0.896, 0.228, "关闭工坊界面", b_kg)
                break
            line = " ".join(b.text for b in i_kg if 0.40 <= b.cx <= 0.78 and 0.66 <= b.cy <= 0.78)
            m = re.search(r"(\d+)\s*/\s*(\d+)", line)
            if m:
                have_v, need_v = int(m.group(1)), int(m.group(2))
                logger.log(f"⚡ 活力状态：{have_v}/{need_v}")
                if have_v < need_v:
                    logger.log(f"⚠️ 活力不足（{have_v} < {need_v}），停止挖掘「{name}」。")
                    ctrl.click_norm(0.896, 0.228, "关闭工坊界面", b_kg)
                    break

            kg_btn = find_first(i_kg, "考古", exact=True, region=(0.48, 0.72, 0.68, 0.86))
            if not kg_btn:
                continue
            ctrl.click_norm(kg_btn.cx, kg_btn.cy, f"{name}-考古", b_kg)

            dl = time.time() + 35.0
            while time.time() < dl:
                time.sleep(0.9)
                b_dig, i_dig = ctrl.capture_and_ocr()
                if find_first(i_dig, "活力不足", region=(0.20, 0.25, 0.80, 0.70)):
                    logger.log(f"⚠️ 提示活力不足，停止挖掘「{name}」。")
                    summary[name] = dig_count
                    return summary
                db = find_first(i_dig, "挖掘", exact=True, region=(0.76, 0.76, 0.96, 0.96))
                if db:
                    ctrl.click_norm(db.cx, db.cy, f"{name}-挖掘(第{dig_count+1}次)", b_dig)
                    dig_count += 1
                    handle_post_dig_events(ctrl, logger, wait_sec=3.0)
                    break

        summary[name] = dig_count
    return summary


def find_fake_antique_in_bag(ctrl: GameController, logger: ShovelLogger, max_scrolls: int = 3) -> bool:
    """在包裹中寻找任意一件带「高仿」或「赝品」标签的考古产品并点击「使用」（寻路至洛阳杂货商人）。"""
    ensure_bag_open(ctrl)
    for page in range(max_scrolls + 1):
        bounds, items = ctrl.capture_and_ocr()
        # 直接用 OCR 查找包裹格子左上角的「高仿」或「赝品」斜角标
        badges = find_all(items, "高仿", region=(0.48, 0.28, 0.88, 0.78)) + find_all(
            items, "赝品", region=(0.48, 0.28, 0.88, 0.78)
        )
        if badges:
            b = badges[0]
            # 斜角标位于图标左上角，向右下偏移点击图标中心
            ctrl.click_norm(b.cx + 0.018, b.cy + 0.022, f"选中{b.text}古董", bounds)
            time.sleep(0.7)
            b_tip, i_tip = ctrl.capture_and_ocr()
            if find_first(i_tip, "考古产品", region=(0.18, 0.35, 0.54, 0.55)):
                use_btn = find_first(i_tip, "使用", exact=True, region=(0.30, 0.52, 0.54, 0.74))
                if use_btn:
                    ctrl.click_norm(use_btn.cx, use_btn.cy, "古董-使用(前往洛阳杂货商人)", b_tip)
                    return True
        if page < max_scrolls:
            drag_norm(ctrl, 0.68, 0.70, 0.68, 0.36)
            time.sleep(0.6)
    return False


def sell_fake_antiques(ctrl: GameController, logger: ShovelLogger) -> int:
    """
    将包裹中所有「高仿」和「赝品」古董通过「使用」打开洛阳杂货商人「古董售卖」界面并连续点击「售卖」清仓。
    注意：游戏「古董售卖」面板仅列出高仿与赝品，不会出现真品/稀世古董。
    """
    logger.log("🏺 开始清理包裹内的「高仿」与「赝品」古董...")
    bounds, items = ctrl.capture_and_ocr()

    # 若尚未打开「古董售卖」界面，则从包裹找一件高仿/赝品点击「使用」自动寻路至洛阳杂货商人
    if not find_first(items, "古董售卖", region=(0.35, 0.14, 0.65, 0.26)):
        if not find_fake_antique_in_bag(ctrl, logger):
            logger.log("✅ 包裹中未发现「高仿」或「赝品」古董，无需售卖。")
            return 0
        # 等待自动寻路到达洛阳杂货商人并弹出「古董售卖」面板
        dl = time.time() + 35.0
        opened = False
        while time.time() < dl:
            time.sleep(1.0)
            bounds, items = ctrl.capture_and_ocr()
            if find_first(items, "古董售卖", region=(0.35, 0.14, 0.65, 0.26)):
                opened = True
                break
        if not opened:
            logger.log("⚠️ 等待弹出「古董售卖」界面超时，停止售卖。")
            return 0

    sold = 0
    for _ in range(60):  # 最多连续售卖 60 件防死循环
        bounds, items = ctrl.capture_and_ocr()
        if not find_first(items, "古董售卖", region=(0.35, 0.14, 0.65, 0.26)):
            break
        # 检查左侧列表里是否仍有「高仿」或「赝品」标签，且右侧「总价」非空
        badges = find_all(items, "高仿", region=(0.08, 0.22, 0.62, 0.84)) + find_all(
            items, "赝品", region=(0.08, 0.22, 0.62, 0.84)
        )
        sell_btn = find_first(items, "售卖", region=(0.65, 0.70, 0.86, 0.86)) or find_first(
            items, "售 卖", region=(0.65, 0.70, 0.86, 0.86)
        )
        # 检查右侧总价数字（空栏时无正整数）
        price_val = 0
        for b in items:
            if 0.65 <= b.cx <= 0.88 and 0.60 <= b.cy <= 0.68:
                t = b.text.strip()
                if re.fullmatch(r"\d+", t):
                    price_val = int(t)
                    break

        if not badges or price_val <= 0:
            logger.log(f"✅ 「古董售卖」已无高仿/赝品古董，共售出 {sold} 件！")
            ctrl.click_norm(0.903, 0.308, "关闭古董售卖界面", bounds)
            return sold

        if sell_btn:
            ctrl.click_norm(sell_btn.cx, sell_btn.cy, f"售卖古董(第{sold+1}件, {price_val}银币)", bounds)
        else:
            ctrl.click_norm(0.736, 0.774, f"售卖古董(第{sold+1}件, {price_val}银币)", bounds)
        sold += 1
        time.sleep(0.5)

    logger.log(f"✅ 古董售卖完成，共售出 {sold} 件。")
    return sold


def main():
    parser = argparse.ArgumentParser(description="梦幻西游挖洛阳铲/分金铲 & 售卖高仿/赝品古董")
    parser.add_argument(
        "--mode",
        choices=("all", "dig", "sell"),
        default="all",
        help="all=先挖铲子再卖高仿/赝品（默认）；dig=只挖铲子；sell=只卖高仿/赝品",
    )
    args = parser.parse_args()

    ensure_ocr_binary()
    logger = ShovelLogger(dry_run=False)
    ctrl = GameController(logger, dry_run=False)

    def handle_sig(signum, frame):
        logger.log("收到中断信号，正在安全退出...")
        ctrl.stop_ocr_server()
        ctrl.stop_caffeinate()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    ctrl.start_caffeinate()
    try:
        if args.mode in ("all", "dig"):
            dig_res = dig_shovels(ctrl, logger)
            logger.log(f"⛏️ 挖掘统计：{dig_res}")
        if args.mode in ("all", "sell"):
            sold_cnt = sell_fake_antiques(ctrl, logger)
            logger.log(f"💰 古董售卖统计：共售出 {sold_cnt} 件高仿/赝品古董")
        logger.log(f"📝 记录已保存至：{logger.log_path}")
    finally:
        ctrl.stop_ocr_server()
        ctrl.stop_caffeinate()


if __name__ == "__main__":
    main()
