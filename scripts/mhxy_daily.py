#!/usr/bin/env python3
"""
梦幻西游手游（macOS）日常任务自动化引擎（纯启动 + 纯交接模式）
按严格顺序自动完成：师门任务 -> 宝图任务 -> 秘境降妖 -> 运镖(3次) -> 领取达标活跃宝箱

核心设计原则（纯交接模式）：
1. 充分信任游戏内置的自动寻路、自动战斗与自动完成机制，绝不在任务进行中乱点或打断；
2. 仅在必须人工介入的节点精准点击：启动任务、BOSS「进入战斗」、运镖趟间衔接、完成确认与跨任务切换；
3. 等待期间全程后台按窗口 ID 截屏（screencapture -l），不置顶不抢焦点；仅点击按键瞬间短暂置顶确保命中；
4. 严格按顺序执行：前一项任务未在活动页面明确确认完成前，绝不跳入下一项；
5. 自动 caffeinate 防息屏锁屏，结束后自动生成 logs/daily/ 工作记录。
"""

import argparse
import datetime
import json
import os
import re
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import Quartz

BASE_DIR = Path(__file__).resolve().parent
REPO_DIR = BASE_DIR.parent
OCR_SRC = BASE_DIR / "vision_ocr.swift"
OCR_BIN = BASE_DIR / "vision_ocr"
TMP_SHOT = BASE_DIR / "tmp_game.png"
LOG_DIR = REPO_DIR / "logs" / "daily"


def ensure_ocr_binary():
    """若尚未编译 vision_ocr（例如新克隆到另一台 Mac），首次运行时自动用 swiftc 编译。"""
    if OCR_BIN.exists():
        return
    if not OCR_SRC.exists():
        raise FileNotFoundError(f"未找到 OCR 源码：{OCR_SRC}")
    print(f"首次运行：正在编译原生 macOS Vision OCR ({OCR_SRC.name})...", flush=True)
    subprocess.run(["swiftc", "-O", str(OCR_SRC), "-o", str(OCR_BIN)], check=True)

PROCESS_NAME = "Game"
WINDOW_OWNER_NAMES = ("梦幻西游", "Game")
FORBIDDEN_USE_ITEMS = ("忘川石", "家具材料箱", "蜃境之匙", "金柳露", "净瓶玉露", "藏宝图", "回梦丹", "九转金丹", "修炼果")


@dataclass
class OCRBox:
    text: str
    x: float
    y: float
    w: float
    h: float
    cx: float
    cy: float
    conf: float


class WorkLogger:
    def __init__(self, dry_run: bool = False):
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        self.start_time = datetime.datetime.now()
        self.dry_run = dry_run
        ts = self.start_time.strftime("%Y-%m-%d_%H%M%S")
        self.log_path = LOG_DIR / f"daily_{ts}.md"
        self.events: List[Tuple[str, str]] = []
        self.task_stats = {
            "shimen": {"name": "师门任务", "status": "待开始", "start": None, "end": None, "note": "—"},
            "baotu": {"name": "宝图任务", "status": "待开始", "start": None, "end": None, "note": "—"},
            "mijing": {"name": "秘境降妖", "status": "待开始", "start": None, "end": None, "note": "—"},
            "yunbiao": {"name": "运镖", "status": "待开始", "start": None, "end": None, "note": "—"},
        }
        self.initial_activity: Optional[int] = None
        self.final_activity: Optional[int] = None
        if not dry_run:
            self.flush()

    def log(self, msg: str):
        now = datetime.datetime.now().strftime("%H:%M:%S")
        print(f"[{now}] {msg}", flush=True)
        self.events.append((now, msg))
        if not self.dry_run:
            self.flush()

    def set_task(self, key: str, status: str, note: Optional[str] = None):
        st = self.task_stats[key]
        now = datetime.datetime.now()
        if status == "进行中" and st["start"] is None:
            st["start"] = now
        if status in ("已完成", "已跳过（此前已完成）", "失败/中断"):
            if st["start"] is None:
                st["start"] = now
            st["end"] = now
        st["status"] = status
        if note is not None:
            st["note"] = note
        if not self.dry_run:
            self.flush()

    def _fmt_dur(self, start, end) -> str:
        if not start:
            return "—"
        e = end or datetime.datetime.now()
        sec = int((e - start).total_seconds())
        m, s = divmod(sec, 60)
        return f"{m}分{s:02d}秒"

    def flush(self):
        total_dur = self._fmt_dur(self.start_time, datetime.datetime.now())
        lines = [
            f"# 梦幻西游日常任务工作记录（{self.start_time.strftime('%Y-%m-%d %H:%M:%S')}）",
            "",
            f"- **总耗时**：{total_dur}",
            f"- **初始活跃度**：{self.initial_activity if self.initial_activity is not None else '未知'}",
            f"- **最终活跃度**：{self.final_activity if self.final_activity is not None else '待核验'}",
            "",
            "## 任务进度总览",
            "",
            "| 序号 | 任务名称 | 状态 | 耗时 | 备注 |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ]
        for idx, key in enumerate(["shimen", "baotu", "mijing", "yunbiao"], 1):
            st = self.task_stats[key]
            dur = self._fmt_dur(st["start"], st["end"])
            lines.append(f"| {idx} | {st['name']} | {st['status']} | {dur} | {st['note']} |")
        lines.extend(["", "## 详细操作日志", ""])
        for ts, msg in self.events:
            lines.append(f"- **{ts}** {msg}")
        lines.append("")
        self.log_path.write_text("\n".join(lines), encoding="utf-8")


class GameController:
    def __init__(self, logger: WorkLogger, dry_run: bool = False):
        self.logger = logger
        self.dry_run = dry_run
        self._caffeinate_proc: Optional[subprocess.Popen] = None
        self._ocr_proc: Optional[subprocess.Popen] = None

    def _ensure_ocr_server(self):
        ensure_ocr_binary()
        if self._ocr_proc is None or self._ocr_proc.poll() is not None:
            self._ocr_proc = subprocess.Popen(
                [str(OCR_BIN), "--server"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )

    def stop_ocr_server(self):
        if self._ocr_proc is not None:
            try:
                if self._ocr_proc.stdin:
                    self._ocr_proc.stdin.write("QUIT\n")
                    self._ocr_proc.stdin.flush()
                self._ocr_proc.wait(timeout=2)
            except Exception:
                try:
                    self._ocr_proc.terminate()
                except Exception:
                    pass
            self._ocr_proc = None

    def start_caffeinate(self):
        if self._caffeinate_proc is None:
            try:
                self._caffeinate_proc = subprocess.Popen(
                    ["caffeinate", "-d", "-i", "-w", str(os.getpid())],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception as e:
                self.logger.log(f"警告：无法启动 caffeinate 防息屏：{e}")

    def stop_caffeinate(self):
        if self._caffeinate_proc is not None:
            try:
                self._caffeinate_proc.terminate()
            except Exception:
                pass
            self._caffeinate_proc = None

    def is_screen_locked(self) -> bool:
        try:
            d = Quartz.CGSessionCopyCurrentDictionary()
            return bool(d and d.get("CGSSessionScreenIsLocked"))
        except Exception:
            return False

    def wait_if_locked(self):
        warned = False
        while self.is_screen_locked():
            if not warned:
                self.logger.log("⚠️ 检测到 macOS 锁屏，暂停点击并等待解锁...")
                warned = True
            time.sleep(3.0)
        if warned:
            self.logger.log("✅ 屏幕已解锁，继续执行任务。")
            time.sleep(1.0)

    def activate_game(self):
        subprocess.run(
            ["osascript", "-e", f'tell application "System Events" to set frontmost of process "{PROCESS_NAME}" to true'],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )

    def get_window_info(self) -> Tuple[Optional[int], Optional[int], int, int, int, int]:
        """
        优先通过 Quartz CGWindowList 精准匹配所属进程为「梦幻西游」/「Game」的主窗口 (pid, wid, x, y, w, h)，
        绝不误匹配标题含「梦幻西游」的编辑器/浏览器窗口；耗时 <10ms 且不置顶窗口。
        """
        try:
            wins = Quartz.CGWindowListCopyWindowInfo(
                Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID
            )
            for w in wins or []:
                owner = str(w.get("kCGWindowOwnerName", ""))
                layer = int(w.get("kCGWindowLayer", 0))
                b = w.get("kCGWindowBounds", {})
                bw, bh = int(b.get("Width", 0)), int(b.get("Height", 0))
                if layer == 0 and bw > 400 and bh > 300 and owner in WINDOW_OWNER_NAMES:
                    return (
                        int(w["kCGWindowOwnerPID"]),
                        int(w["kCGWindowNumber"]),
                        int(b.get("X", 0)),
                        int(b.get("Y", 0)),
                        bw,
                        bh,
                    )
        except Exception:
            pass
        # 降级：通过 AppleScript 获取坐标
        script = f'''
        tell application "System Events"
            tell process "{PROCESS_NAME}"
                set p to position of window 1
                set s to size of window 1
                return (item 1 of p as string) & "," & (item 2 of p as string) & "," & (item 1 of s as string) & "," & (item 2 of s as string)
            end tell
        end tell
        '''
        out = subprocess.check_output(["osascript", "-e", script], text=True, stderr=subprocess.PIPE).strip()
        x, y, w, h = map(int, out.split(","))
        return None, None, x, y, w, h

    def get_bounds(self) -> Tuple[int, int, int, int]:
        _, _, x, y, w, h = self.get_window_info()
        return x, y, w, h

    def capture_and_ocr(self, bring_front: bool = False) -> Tuple[Tuple[int, int, int, int], List[OCRBox]]:
        """
        默认后台按窗口 ID 截屏（screencapture -x -o -l<wid>），完全不抢前台焦点；
        即使梦幻西游窗口被浏览器/微信等遮挡，也能清晰识别完整画面。
        """
        self.wait_if_locked()
        if bring_front:
            self.activate_game()
            time.sleep(0.05)
        pid, wid, wx, wy, ww, wh = self.get_window_info()
        self._last_pid = pid
        bounds = (wx, wy, ww, wh)
        if wid is not None:
            res = subprocess.run(
                ["screencapture", "-x", "-o", f"-l{wid}", str(TMP_SHOT)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if res.returncode != 0 or not TMP_SHOT.exists():
                subprocess.run(
                    ["screencapture", "-x", f"-R{wx},{wy},{ww},{wh}", str(TMP_SHOT)],
                    check=True,
                )
        else:
            subprocess.run(
                ["screencapture", "-x", f"-R{wx},{wy},{ww},{wh}", str(TMP_SHOT)],
                check=True,
            )
        self._ensure_ocr_server()
        assert self._ocr_proc is not None and self._ocr_proc.stdin is not None and self._ocr_proc.stdout is not None
        self._ocr_proc.stdin.write(f"{TMP_SHOT}\n")
        self._ocr_proc.stdin.flush()
        raw = self._ocr_proc.stdout.readline().strip() or "[]"
        items = [OCRBox(**d) for d in json.loads(raw)]
        return bounds, items

    def click_norm(self, nx: float, ny: float, label: str = "", bounds: Optional[Tuple[int, int, int, int]] = None):
        self.wait_if_locked()
        pid = getattr(self, "_last_pid", None)
        if bounds is None or pid is None:
            pid2, _, wx, wy, ww, wh = self.get_window_info()
            pid = pid2 or pid
            if bounds is None:
                bounds = (wx, wy, ww, wh)
        wx, wy, ww, wh = bounds
        sx = wx + nx * ww
        sy = wy + ny * wh
        if self.dry_run:
            self.logger.log(f"[DRY-RUN] 计划点击 {label or '坐标'} norm=({nx:.3f},{ny:.3f}) screen=({int(sx)},{int(sy)})")
            return
        pos = (float(sx), float(sy))
        # 截屏监控全程后台不置顶；仅在真正需要点击按键的瞬间短暂置顶游戏窗口，确保 100% 命中
        self.activate_game()
        time.sleep(0.05)
        Quartz.CGEventPost(
            Quartz.kCGHIDEventTap,
            Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, pos, Quartz.kCGMouseButtonLeft),
        )
        time.sleep(0.04)
        Quartz.CGEventPost(
            Quartz.kCGHIDEventTap,
            Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDown, pos, Quartz.kCGMouseButtonLeft),
        )
        time.sleep(0.07)
        Quartz.CGEventPost(
            Quartz.kCGHIDEventTap,
            Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseUp, pos, Quartz.kCGMouseButtonLeft),
        )
        if label:
            self.logger.log(f"点击「{label}」({int(sx)}, {int(sy)})")


# ---------- OCR 匹配辅助函数 ----------

def find_all(
    items: List[OCRBox],
    keyword: str,
    exact: bool = False,
    region: Optional[Tuple[float, float, float, float]] = None,
) -> List[OCRBox]:
    """region = (min_x, min_y, max_x, max_y)"""
    res = []
    for b in items:
        t = b.text.strip()
        ok = (t == keyword) if exact else (keyword in t)
        if not ok:
            continue
        if region is not None:
            x0, y0, x1, y1 = region
            if not (x0 <= b.cx <= x1 and y0 <= b.cy <= y1):
                continue
        res.append(b)
    return res


def find_first(
    items: List[OCRBox],
    keyword: str,
    exact: bool = False,
    region: Optional[Tuple[float, float, float, float]] = None,
) -> Optional[OCRBox]:
    matches = find_all(items, keyword, exact=exact, region=region)
    return matches[0] if matches else None


def is_in_combat(items: List[OCRBox]) -> bool:
    # 战斗中右下角会有「取消」（自动战斗中）或「自动」/「法术」/「逃跑」
    if find_first(items, "取消", region=(0.86, 0.85, 1.0, 1.0)):
        return True
    if find_first(items, "自动", region=(0.86, 0.85, 1.0, 1.0)):
        return True
    if find_first(items, "法术", region=(0.80, 0.40, 1.0, 0.90)):
        return True
    return False


def ensure_auto_combat(ctrl: GameController, bounds, items: List[OCRBox]) -> bool:
    """如果处于手动战斗（右下角显示「自动」而非「取消」），点击开启自动战斗。"""
    auto_btn = find_first(items, "自动", exact=True, region=(0.86, 0.84, 1.0, 1.0))
    if auto_btn and not find_first(items, "取消", region=(0.86, 0.84, 1.0, 1.0)):
        ctrl.click_norm(auto_btn.cx, auto_btn.cy, "开启自动战斗", bounds)
        return True
    return False


def dismiss_blocking_popups(ctrl: GameController, bounds, items: List[OCRBox]) -> bool:
    """自动关闭常见的干扰弹窗（例如「福利」弹窗、活动说明浮层），绝不误点物品「使用」。"""
    if find_first(items, "每日福利", region=(0.10, 0.25, 0.38, 0.55)) or find_first(
        items, "梦幻刮刮乐", region=(0.60, 0.55, 0.95, 0.85)
    ):
        ctrl.click_norm(0.802, 0.222, "关闭福利弹窗", bounds)
        time.sleep(0.6)
        return True
    if find_first(items, "活动时间", region=(0.18, 0.30, 0.45, 0.52)) and find_first(
        items, "任务形式", region=(0.18, 0.35, 0.45, 0.58)
    ):
        ctrl.click_norm(0.50, 0.195, "关闭活动详情浮层", bounds)
        time.sleep(0.5)
        return True
    return False


def is_activity_panel_open(items: List[OCRBox]) -> bool:
    return bool(
        find_first(items, "日常活动", region=(0.06, 0.20, 0.28, 0.40))
        and find_first(items, "挑战活动", region=(0.06, 0.26, 0.28, 0.48))
    )


def parse_activity_points(items: List[OCRBox]) -> Optional[int]:
    # 活跃度绿球数字位于底部进度条上方 y ∈ [0.73, 0.82]（满 100 活跃时绿球可右移至 cx≈0.89–0.92）
    for b in items:
        if 0.22 <= b.cx <= 0.94 and 0.73 <= b.cy <= 0.82:
            t = b.text.strip()
            if re.fullmatch(r"\d{1,3}", t):
                val = int(t)
                if 0 <= val <= 300:
                    return val
    return None


def open_activity_panel(ctrl: GameController, max_retries: int = 5) -> Tuple[Tuple[int, int, int, int], List[OCRBox]]:
    for _ in range(max_retries):
        bounds, items = ctrl.capture_and_ocr()
        if is_activity_panel_open(items):
            # 确保处于「日常活动」标签页
            return bounds, items
        if dismiss_blocking_popups(ctrl, bounds, items):
            continue
        # 如果师门界面还开着，先关掉
        if find_first(items, "自动完成任务", region=(0.55, 0.65, 0.85, 0.80)):
            ctrl.click_norm(0.872, 0.298, "关闭师门界面", bounds)
            time.sleep(0.6)
            continue
        # 如果秘境地图界面开着，先关掉
        if find_first(items, "剩余挑战次数", region=(0.40, 0.20, 0.70, 0.35)):
            ctrl.click_norm(0.868, 0.220, "关闭秘境界面", bounds)
            time.sleep(0.6)
            continue
        # 如果在普通对话框中，点击左上角「活动」按钮即可直接打开或先点空白处
        act_btn = find_first(items, "活动", region=(0.20, 0.03, 0.34, 0.14))
        if act_btn:
            ctrl.click_norm(act_btn.cx, act_btn.cy - 0.015, "打开活动页面", bounds)
        else:
            ctrl.click_norm(0.275, 0.065, "打开活动页面(默认位)", bounds)
        time.sleep(1.0)
    return ctrl.capture_and_ocr()


def find_activity_card_join(
    items: List[OCRBox], task_name: str
) -> Tuple[Optional[OCRBox], Optional[OCRBox], str]:
    """
    在活动页面中找到指定任务的卡片及对应的「参加」按钮。
    返回 (title_box, join_btn, card_summary_text)
    """
    title = find_first(items, task_name, region=(0.25, 0.22, 0.90, 0.72))
    if not title:
        return None, None, ""
    # 卡片区域：标题左侧一点到右侧 +0.30，垂直 ±0.08
    card_region = (title.x - 0.03, title.y - 0.03, title.x + 0.30, title.y + 0.11)
    card_texts = [
        b.text.strip()
        for b in items
        if card_region[0] <= b.cx <= card_region[2] and card_region[1] <= b.cy <= card_region[3]
    ]
    summary = " ".join(card_texts)
    joins = find_all(items, "参加", exact=True, region=card_region)
    join_btn = None
    if joins:
        # 取距离标题最近且在右侧的「参加」
        joins.sort(key=lambda b: abs(b.cy - title.cy) * 3 + abs(b.cx - (title.cx + 0.16)))
        join_btn = joins[0]
    return title, join_btn, summary


# ---------- 任务 1：师门任务（纯启动 + 静默等待 + 结算交接） ----------

def _parse_shimen_tracker(items: List[OCRBox]):
    tracker = find_first(items, "师门", region=(0.76, 0.16, 1.0, 0.55))
    if not tracker:
        return None, None, ""
    region = (0.76, max(0.14, tracker.y - 0.02), 1.0, min(0.62, tracker.y + 0.12))
    nearby = [b.text.strip() for b in items if region[0] <= b.cx <= region[2] and region[1] <= b.cy <= region[3]]
    joined = " ".join(nearby)
    m = re.search(r"(\d+)\s*/\s*10", joined)
    cur = int(m.group(1)) if m else None
    return tracker, cur, joined


def run_shimen(ctrl: GameController, logger: WorkLogger) -> bool:
    """
    纯交接模式执行师门任务：
    - 仅负责：活动页点击「参加」-> 师门页点击「去完成/继续任务」-> 静默等待游戏自动跑完 10 环 -> 结算框点击「确定」并关闭师门页。
    - 过程中不干预游戏内置自动完成，仅在偶发「福利」弹窗或连续 45 秒完全无进展时才做一次温和兜底。
    """
    logger.set_task("shimen", "进行中", "检查活动页面")
    bounds, items = open_activity_panel(ctrl)
    if not is_activity_panel_open(items):
        bounds, items = open_activity_panel(ctrl, max_retries=5)
    if not is_activity_panel_open(items):
        logger.log("⚠️ 未能打开活动页面，拒绝盲目跳过师门任务。")
        logger.set_task("shimen", "失败/中断", "未能打开活动页面")
        return False

    pts = parse_activity_points(items)
    if logger.initial_activity is None and pts is not None:
        logger.initial_activity = pts

    title, join_btn, summary = find_activity_card_join(items, "师门任务")
    if not title or "已完成" in summary or "10/10" in summary:
        logger.log("师门任务已完成或不在待办列表，跳过。")
        logger.set_task("shimen", "已跳过（此前已完成）", summary or "今日已完成")
        return True
    if not join_btn:
        logger.log(f"未找到师门任务「参加」按钮（卡片文本：{summary}）")
        logger.set_task("shimen", "失败/中断", "未找到参加按钮")
        return False

    ctrl.click_norm(join_btn.cx, join_btn.cy, "师门任务-参加", bounds)
    time.sleep(1.5)

    started = False
    last_ring: Optional[int] = None
    last_tracker_txt = ""
    last_change_ts = time.time()
    empty_tracker_streak = 0
    max_deadline = time.time() + 18 * 60

    while time.time() < max_deadline:
        bounds, items = ctrl.capture_and_ocr()

        # 仅关闭遮挡界面的「福利」广告弹窗
        if dismiss_blocking_popups(ctrl, bounds, items):
            continue

        # 1. 最终结算完成框 -> 点击「确定」并关闭师门窗口（唯一收尾交接点）
        if find_first(items, "师门任务完成", region=(0.25, 0.25, 0.75, 0.50)):
            ok_btn = find_first(items, "确定", region=(0.35, 0.62, 0.65, 0.80))
            if ok_btn:
                ctrl.click_norm(ok_btn.cx, ok_btn.cy, "师门任务完成-确定", bounds)
            else:
                ctrl.click_norm(0.498, 0.713, "师门任务完成-确定(默认位)", bounds)
            time.sleep(1.0)
            bounds2, items2 = ctrl.capture_and_ocr()
            if find_first(items2, "自动完成任务", region=(0.55, 0.65, 0.85, 0.80)) or find_first(
                items2, "门派关系", region=(0.75, 0.65, 0.95, 0.82)
            ):
                ctrl.click_norm(0.872, 0.298, "关闭师门界面", bounds2)
                time.sleep(0.6)
            logger.log("✅ 师门任务全部完成（10/10）。")
            logger.set_task("shimen", "已完成", "10/10 已完成并确认领奖")
            return True

        # 2. 启动交接点：师门面板的「去完成 / 继续任务」按钮
        start_btn = None
        for kw in ("去完成", "继续任务", "接取任务", "领取任务", "确认选择", "开始任务"):
            start_btn = find_first(items, kw, exact=True, region=(0.25, 0.40, 0.88, 0.82))
            if start_btn:
                break
        if start_btn:
            ctrl.click_norm(start_btn.cx, start_btn.cy, f"师门-{start_btn.text}", bounds)
            started = True
            last_change_ts = time.time()
            empty_tracker_streak = 0
            time.sleep(2.0)
            continue

        # 3. 战斗中静默等待（仅在未开自动战斗时点一下「自动」）
        if is_in_combat(items):
            started = True
            ensure_auto_combat(ctrl, bounds, items)
            last_change_ts = time.time()
            empty_tracker_streak = 0
            time.sleep(3.0)
            continue

        # 4. 仅静默记录右侧任务栏环数，不干扰游戏内置自动完成
        shimen_tracker, cur_ring, tracker_txt = _parse_shimen_tracker(items)
        if shimen_tracker:
            started = True
            empty_tracker_streak = 0
            if cur_ring is not None and cur_ring != last_ring:
                last_ring = cur_ring
                last_tracker_txt = tracker_txt
                last_change_ts = time.time()
                logger.log(f"📍 师门进度：{tracker_txt}")
                logger.set_task("shimen", f"进行中（{cur_ring}/10）", tracker_txt)
            elif tracker_txt != last_tracker_txt:
                last_tracker_txt = tracker_txt
                last_change_ts = time.time()

            # 极端卡死兜底：只有连续 45 秒环数与任务文本毫无变化、既不寻路也无自动倒计时，才轻点一次任务栏恢复
            if (
                time.time() - last_change_ts > 45.0
                and not find_first(items, "自动寻路", region=(0.30, 0.15, 0.75, 0.50))
                and not find_first(items, "秒后继续", region=(0.72, 0.86, 1.0, 1.0))
            ):
                ctrl.click_norm(shimen_tracker.cx, shimen_tracker.cy, "师门超时兜底-轻点任务栏", bounds)
                last_change_ts = time.time()
                time.sleep(2.0)
                continue
        else:
            # 只有已启动且右侧明确变为空任务栏（「三界之中」）连续 3 次（~9 秒），才打开活动页面最终确认
            if started and find_first(items, "三界之中", region=(0.75, 0.16, 1.0, 0.45)):
                empty_tracker_streak += 1
                if empty_tracker_streak >= 3:
                    b_chk, i_chk = open_activity_panel(ctrl)
                    if is_activity_panel_open(i_chk):
                        t_chk, j_chk, s_chk = find_activity_card_join(i_chk, "师门任务")
                        if not t_chk or "已完成" in s_chk or "10/10" in s_chk:
                            logger.log("✅ 活动页面确认：师门任务已完成。")
                            logger.set_task("shimen", "已完成", "活动页面确认完成")
                            return True
                        elif j_chk:
                            ctrl.click_norm(j_chk.cx, j_chk.cy, "师门任务-继续", b_chk)
                            empty_tracker_streak = 0
                            last_change_ts = time.time()
                    else:
                        empty_tracker_streak = 0
            else:
                empty_tracker_streak = 0

        time.sleep(2.5)

    logger.set_task("shimen", "失败/中断", "超时退出")
    return False


# ---------- 任务 2：宝图任务（纯启动 + 静默等待完成） ----------

def run_baotu(ctrl: GameController, logger: WorkLogger) -> bool:
    """
    纯交接模式执行宝图任务：
    - 仅负责：活动页点击「参加」-> 店小二点击「听听无妨」-> 静默等待游戏打完 10 轮强盗。
    """
    logger.set_task("baotu", "进行中", "打开活动页面接取")
    bounds, items = open_activity_panel(ctrl)
    if not is_activity_panel_open(items):
        bounds, items = open_activity_panel(ctrl, max_retries=5)
    if not is_activity_panel_open(items):
        logger.log("⚠️ 未能打开活动页面，拒绝盲目跳过宝图任务。")
        logger.set_task("baotu", "失败/中断", "未能打开活动页面")
        return False

    title, join_btn, summary = find_activity_card_join(items, "宝图任务")
    if not title or "已完成" in summary or "10/10" in summary:
        logger.log("宝图任务已完成或不在待办列表，跳过。")
        logger.set_task("baotu", "已跳过（此前已完成）", summary or "今日已完成")
        return True
    if not join_btn:
        logger.log(f"未找到宝图任务「参加」按钮（卡片文本：{summary}）")
        logger.set_task("baotu", "失败/中断", "未找到参加按钮")
        return False

    ctrl.click_norm(join_btn.cx, join_btn.cy, "宝图任务-参加", bounds)
    time.sleep(1.5)

    accepted = False
    idle_empty = 0
    stuck_since = time.time()
    max_deadline = time.time() + 18 * 60

    while time.time() < max_deadline:
        bounds, items = ctrl.capture_and_ocr()
        if dismiss_blocking_popups(ctrl, bounds, items):
            continue

        # 0. 若仍停留在活动页面（例如点偏触发了活动说明浮层刚关掉），重新定位并点击「宝图任务-参加」
        if not accepted and is_activity_panel_open(items):
            t_b, j_b, s_b = find_activity_card_join(items, "宝图任务")
            if not t_b or "已完成" in s_b or "10/10" in s_b:
                logger.log("✅ 活动页面确认：宝图任务已完成。")
                logger.set_task("baotu", "已完成", "活动页面确认完成")
                return True
            if j_b:
                ctrl.click_norm(j_b.cx, j_b.cy, "宝图任务-重新参加", bounds)
                time.sleep(1.5)
                continue

        # 唯一任务启动点击：店小二「听听无妨」
        listen_btn = find_first(items, "听听无妨", region=(0.70, 0.50, 0.98, 0.85))
        if listen_btn:
            ctrl.click_norm(listen_btn.cx, listen_btn.cy, "宝图-听听无妨", bounds)
            accepted = True
            stuck_since = time.time()
            time.sleep(2.0)
            continue

        # 战斗中完全静默等待（仅确保自动战斗开启）
        if is_in_combat(items):
            accepted = True
            ensure_auto_combat(ctrl, bounds, items)
            idle_empty = 0
            stuck_since = time.time()
            time.sleep(3.0)
            continue

        # 有宝图追踪 -> 完全不干预，仅在连续 45 秒不寻路不战斗的极端卡死下兜底轻点一次
        bt_tracker = find_first(items, "宝图任务", region=(0.76, 0.18, 1.0, 0.52))
        if bt_tracker:
            accepted = True
            idle_empty = 0
            if find_first(items, "自动寻路", region=(0.30, 0.15, 0.75, 0.50)):
                stuck_since = time.time()
            elif time.time() - stuck_since > 45.0:
                ctrl.click_norm(bt_tracker.cx, bt_tracker.cy, "宝图超时兜底-轻点任务栏", bounds)
                stuck_since = time.time()
            time.sleep(3.0)
            continue

        # 任务栏清空（「三界之中」）连续 2 次 -> 宝图全部打完，直接进入下一任务
        if accepted and find_first(items, "三界之中", region=(0.75, 0.18, 1.0, 0.45)):
            idle_empty += 1
            if idle_empty >= 2:
                logger.log("✅ 宝图任务全部完成（10/10）。")
                logger.set_task("baotu", "已完成", "10/10 强盗讨伐全部完成")
                return True
        elif not accepted and time.time() - stuck_since > 20.0:
            b_chk, i_chk = open_activity_panel(ctrl)
            if is_activity_panel_open(i_chk):
                t_chk, j_chk, s_chk = find_activity_card_join(i_chk, "宝图任务")
                if not t_chk or "已完成" in s_chk or "10/10" in s_chk:
                    logger.log("✅ 活动页面确认：宝图任务已完成。")
                    logger.set_task("baotu", "已完成", "活动页面确认完成")
                    return True
                if j_chk:
                    ctrl.click_norm(j_chk.cx, j_chk.cy, "宝图任务-重新参加", b_chk)
                    stuck_since = time.time()

        time.sleep(2.5)

    logger.set_task("baotu", "失败/中断", "超时退出")
    return False


# ---------- 任务 3：秘境降妖（纯启动 + BOSS交接 + 通关离开） ----------

def run_mijing(ctrl: GameController, logger: WorkLogger) -> bool:
    """
    纯交接模式执行秘境降妖：
    - 仅负责：活动页「参加」-> 云乐游「秘境降妖」-> 地图页「继续挑战」-> 进副本点一次「第X关」启动连战
      -> 24/25 关 BOSS 对话框点「进入战斗」-> 通关后拾取金币并点「离开」。
    - 1–23 关连战期间完全静默观望，绝不频繁点击任务栏干扰自动寻路。
    """
    logger.set_task("mijing", "进行中", "检查秘境状态")
    b0, i0 = ctrl.capture_and_ocr()
    already_in_mijing = (
        is_in_combat(i0)
        or bool(find_first(i0, "海底秘境", region=(0.04, 0.03, 0.25, 0.14)))
        or bool(find_first(i0, "离开", exact=True, region=(0.86, 0.44, 0.99, 0.58)))
    )
    entered_dungeon = already_in_mijing
    if already_in_mijing:
        logger.log("检测到角色已在秘境降妖中（或正在战斗），直接接管监控直至通关离开。")
    else:
        bounds, items = open_activity_panel(ctrl)
        if not is_activity_panel_open(items):
            bounds, items = open_activity_panel(ctrl, max_retries=5)
        if not is_activity_panel_open(items):
            logger.log("⚠️ 未能打开活动页面，拒绝盲目跳过秘境降妖。")
            logger.set_task("mijing", "失败/中断", "未能打开活动页面")
            return False
        title, join_btn, summary = find_activity_card_join(items, "秘境降妖")
        if not title or "已完成" in summary or "25/25" in summary:
            logger.log("秘境降妖已完成或不在待办列表，跳过。")
            logger.set_task("mijing", "已跳过（此前已完成）", summary or "今日已完成")
            return True
        if not join_btn:
            logger.log(f"未找到秘境降妖「参加」按钮（卡片文本：{summary}）")
            logger.set_task("mijing", "失败/中断", "未找到参加按钮")
            return False
        ctrl.click_norm(join_btn.cx, join_btn.cy, "秘境降妖-参加", bounds)
        time.sleep(1.5)

    initial_stage_clicked = False
    idle_since = time.time()
    max_deadline = time.time() + 30 * 60

    while time.time() < max_deadline:
        bounds, items = ctrl.capture_and_ocr()
        if dismiss_blocking_popups(ctrl, bounds, items):
            continue

        # 0. 若仍停留在活动页面（例如点偏触发了活动说明浮层刚关掉），重新定位并点击「秘境降妖-参加」
        if not entered_dungeon and is_activity_panel_open(items):
            t_m, j_m, s_m = find_activity_card_join(items, "秘境降妖")
            if not t_m or "已完成" in s_m or "25/25" in s_m:
                logger.log("✅ 活动页面确认：秘境降妖已完成。")
                logger.set_task("mijing", "已完成", "活动页面确认完成")
                return True
            if j_m:
                ctrl.click_norm(j_m.cx, j_m.cy, "秘境降妖-重新参加", bounds)
                time.sleep(1.5)
                continue

        # 1. 云乐游对话 -> 点击「秘境降妖」
        if find_first(items, "云乐游", region=(0.02, 0.85, 0.30, 1.0)) or find_first(
            items, "东海湾蜃境", region=(0.70, 0.50, 0.98, 0.88)
        ):
            opt = find_first(items, "秘境降妖", exact=True, region=(0.70, 0.45, 0.98, 0.80))
            if opt:
                ctrl.click_norm(opt.cx, opt.cy, "云乐游-秘境降妖", bounds)
                idle_since = time.time()
                time.sleep(1.5)
                continue

        # 2. 秘境选关地图面板（「继续挑战」/「进入秘境」）
        if find_first(items, "剩余挑战次数", region=(0.40, 0.18, 0.72, 0.35)):
            zero_left = find_first(items, "0次", region=(0.45, 0.18, 0.72, 0.35))
            go_btn = find_first(items, "继续挑战", region=(0.68, 0.65, 0.92, 0.90)) or find_first(
                items, "进入秘境", region=(0.68, 0.65, 0.92, 0.90)
            )
            if zero_left and not go_btn:
                ctrl.click_norm(0.868, 0.220, "关闭秘境面板(次数已用尽)", bounds)
                logger.log("秘境降妖剩余挑战次数为 0，结束秘境阶段。")
                logger.set_task("mijing", "已完成", "挑战次数已用尽")
                return True
            if go_btn:
                ctrl.click_norm(go_btn.cx, go_btn.cy, "秘境-继续挑战", bounds)
                entered_dungeon = True
                initial_stage_clicked = False
                idle_since = time.time()
                time.sleep(1.8)
                continue
            go_top = find_first(items, "继续", region=(0.74, 0.70, 0.88, 0.86))
            if go_top:
                ctrl.click_norm(go_top.cx, go_top.cy + 0.015, "秘境-继续挑战(分行)", bounds)
                entered_dungeon = True
                initial_stage_clicked = False
                idle_since = time.time()
                time.sleep(1.8)
                continue

        # 3. 战斗中完全静默等待（仅确保自动战斗开启）
        if is_in_combat(items):
            entered_dungeon = True
            initial_stage_clicked = True
            ensure_auto_combat(ctrl, bounds, items)
            idle_since = time.time()
            time.sleep(3.0)
            continue

        # 4. BOSS 对话交接点（第 24、25 关等停在「进入战斗」-> 立即点击）
        fight_btn = find_first(items, "进入战斗", exact=True, region=(0.70, 0.55, 0.98, 0.86))
        if fight_btn:
            entered_dungeon = True
            ctrl.click_norm(fight_btn.cx, fight_btn.cy, "秘境BOSS-进入战斗", bounds)
            idle_since = time.time()
            time.sleep(2.0)
            continue

        # 5. 通关收尾交接点：右侧出现「通关」+「离开」
        leave_btn = find_first(items, "离开", exact=True, region=(0.86, 0.44, 0.99, 0.58))
        if leave_btn and find_first(items, "通关", region=(0.76, 0.36, 0.98, 0.52)):
            gold = find_first(items, "金币", exact=True, region=(0.20, 0.20, 0.78, 0.78))
            if gold:
                ctrl.click_norm(gold.cx, gold.cy - 0.03, "秘境通关-拾取金币", bounds)
                time.sleep(1.2)
            ctrl.click_norm(leave_btn.cx, leave_btn.cy, "秘境通关-离开", bounds)
            time.sleep(1.5)
            logger.log("✅ 秘境降妖全关卡通关并已离开秘境。")
            logger.set_task("mijing", "已完成", "全关卡通关")
            return True

        # 6. 刚进秘境时启动首关点击 1 次；之后连战途中完全不乱点（仅连续 25 秒非战斗无动作才兜底点 1 次）
        if leave_btn:
            entered_dungeon = True
            stage_box = None
            for b in items:
                if 0.76 <= b.cx <= 1.0 and 0.35 <= b.cy <= 0.50 and ("第" in b.text and "关" in b.text):
                    stage_box = b
                    break
            if stage_box and (not initial_stage_clicked or time.time() - idle_since > 25.0):
                ctrl.click_norm(stage_box.cx, stage_box.cy, f"秘境启动-{stage_box.text}", bounds)
                initial_stage_clicked = True
                idle_since = time.time()
                time.sleep(2.0)
                continue

        # 7. 若中途被传出回到东海湾 -> 活动页核验是否已完成或需重进
        if entered_dungeon and (
            find_first(items, "东海湾", region=(0.05, 0.03, 0.22, 0.12))
            or find_first(items, "三界之中", region=(0.75, 0.18, 1.0, 0.45))
        ):
            b_chk, i_chk = open_activity_panel(ctrl)
            if is_activity_panel_open(i_chk):
                t_chk, j_chk, s_chk = find_activity_card_join(i_chk, "秘境降妖")
                if not t_chk or "已完成" in s_chk or "25/25" in s_chk:
                    logger.log("✅ 活动页面确认：秘境降妖活跃已满（25/25）。")
                    logger.set_task("mijing", "已完成", "活动页面确认完成")
                    return True
                if j_chk:
                    logger.log(f"检测到退出秘境但尚未完成（{s_chk}），重新进入检查剩余次数...")
                    ctrl.click_norm(j_chk.cx, j_chk.cy, "秘境降妖-重新参加", b_chk)
                    entered_dungeon = False
                    initial_stage_clicked = False
                    idle_since = time.time()
                    time.sleep(1.5)
                    continue

        time.sleep(2.0)

    logger.set_task("mijing", "失败/中断", "超时退出")
    return False


# ---------- 任务 4：运镖（3 次普通镖银 · 纯启动与趟间交接） ----------

def accept_normal_escort_and_confirm(ctrl: GameController, bounds, items: List[OCRBox]) -> bool:
    """在郑镖头对话页点击「押送普通镖银」并迅速点击「确定」，绝不触发 20s 超时。"""
    opt = find_first(items, "押送普通镖银", region=(0.70, 0.58, 0.98, 0.82))
    if not opt:
        return False
    ctrl.click_norm(opt.cx, opt.cy, "运镖-押送普通镖银", bounds)
    deadline = time.time() + 5.0
    while time.time() < deadline:
        time.sleep(0.4)
        b2, i2 = ctrl.capture_and_ocr(bring_front=False)
        ok_btn = find_first(i2, "确定", exact=True, region=(0.48, 0.50, 0.72, 0.72))
        if ok_btn:
            ctrl.click_norm(ok_btn.cx, ok_btn.cy, "运镖-确定押金", b2)
            time.sleep(1.5)
            return True
        if find_first(i2, "距离运镖完成", region=(0.05, 0.08, 0.50, 0.25)):
            return True
    return False


def run_yunbiao(ctrl: GameController, logger: WorkLogger) -> bool:
    logger.set_task("yunbiao", "进行中", "检查活动页面运镖次数")

    bounds, items = open_activity_panel(ctrl)
    if not is_activity_panel_open(items):
        bounds, items = open_activity_panel(ctrl, max_retries=5)
    if not is_activity_panel_open(items):
        logger.log("⚠️ 未能打开活动页面，拒绝盲目跳过运镖任务。")
        logger.set_task("yunbiao", "失败/中断", "未能打开活动页面")
        return False

    title, join_btn, summary = find_activity_card_join(items, "运镖")
    if not title or "已完成" in summary or "3/3" in summary:
        logger.log("运镖任务已完成（3/3）或不在待办列表，跳过。")
        logger.set_task("yunbiao", "已跳过（此前已完成）", summary or "今日已完成")
        return True
    if not join_btn:
        logger.log(f"未找到运镖「参加」按钮（卡片文本：{summary}）")
        logger.set_task("yunbiao", "失败/中断", "未找到参加按钮")
        return False

    ctrl.click_norm(join_btn.cx, join_btn.cy, "运镖-参加", bounds)
    time.sleep(1.5)

    seen_run = 0
    in_escort_map = False
    last_dialog_check = time.time()
    max_deadline = time.time() + 15 * 60

    while time.time() < max_deadline:
        bounds, items = ctrl.capture_and_ocr()
        if dismiss_blocking_popups(ctrl, bounds, items):
            continue

        # 0. 若仍停留在活动页面（例如点偏触发了活动说明浮层刚关掉），重新定位并点击「运镖-参加」
        if not in_escort_map and is_activity_panel_open(items):
            t_y, j_y, s_y = find_activity_card_join(items, "运镖")
            if not t_y or "已完成" in s_y or "3/3" in s_y:
                logger.log("✅ 活动页面确认：运镖任务已完成。")
                logger.set_task("yunbiao", "已完成", "活动页面确认完成")
                return True
            if j_y:
                ctrl.click_norm(j_y.cx, j_y.cy, "运镖-重新参加", bounds)
                time.sleep(1.5)
                continue

        # 1. 押金确认框 -> 立刻点确定
        if find_first(items, "交付押金", region=(0.25, 0.38, 0.75, 0.56)):
            ok_btn = find_first(items, "确定", exact=True, region=(0.48, 0.50, 0.72, 0.72))
            if ok_btn:
                ctrl.click_norm(ok_btn.cx, ok_btn.cy, "运镖-确定押金", bounds)
                time.sleep(1.5)
                continue

        # 2. 运镖路线图界面 -> 静默倒计时等待（不打扰）
        map_banner = find_first(items, "距离运镖完成", region=(0.05, 0.08, 0.55, 0.25))
        count_banner = find_first(items, "本日运镖次数", region=(0.40, 0.78, 0.95, 0.94))
        if (map_banner or count_banner) and not find_first(items, "押送普通镖银", region=(0.70, 0.55, 0.98, 0.85)):
            in_escort_map = True
            full_line = " ".join(b.text for b in items if b.cy < 0.25 or b.cy > 0.78)
            m_run = re.search(r"普通镖[:：]?\s*(\d+)\s*/\s*3", full_line)
            if m_run:
                run_no = int(m_run.group(1))
                if run_no > seen_run:
                    seen_run = run_no
                    logger.log(f"🚚 第 {seen_run}/3 次普通镖银正在运送中...")
                    logger.set_task("yunbiao", f"进行中（{seen_run}/3）", f"正在运送第 {seen_run}/3 次普通镖银")

            m_sec = re.search(r"(\d+)\s*秒", full_line)
            if m_sec:
                rem = int(m_sec.group(1))
                sleep_s = min(rem - 3, 15) if rem > 6 else 1.5
                time.sleep(max(sleep_s, 1.5))
            else:
                time.sleep(2.5)
            continue

        # 3. 战斗中（遇劫匪）-> 静默等待打完
        if is_in_combat(items):
            ensure_auto_combat(ctrl, bounds, items)
            time.sleep(3.0)
            continue

        # 4. 运镖到达终点（回到长安城/郑镖头）
        if in_escort_map:
            if find_first(items, "郑镖头", region=(0.0, 0.50, 0.65, 1.0)) or find_first(
                items, "押送普通镖银", region=(0.70, 0.55, 0.98, 0.85)
            ) or find_first(items, "长安城", region=(0.05, 0.03, 0.25, 0.14)):
                in_escort_map = False
                logger.log(f"第 {seen_run}/3 次运镖到达终点。")
                if seen_run >= 3:
                    logger.log("✅ 全部 3/3 次运镖已完成！")
                    logger.set_task("yunbiao", "已完成", "3/3 普通镖银全部完成")
                    return True
            else:
                time.sleep(1.5)
                continue

        # 5. 郑镖头对话已打开 -> 立刻接下一次普通镖银
        if find_first(items, "押送普通镖银", region=(0.70, 0.58, 0.98, 0.82)):
            if accept_normal_escort_and_confirm(ctrl, bounds, items):
                last_dialog_check = time.time()
                continue

        # 6. 超过 8 秒未弹出郑镖头对话，经活动页核验并前往郑镖头
        if time.time() - last_dialog_check > 8.0:
            b_chk, i_chk = open_activity_panel(ctrl)
            if is_activity_panel_open(i_chk):
                t_chk, j_chk, s_chk = find_activity_card_join(i_chk, "运镖")
                if not t_chk or "已完成" in s_chk or "3/3" in s_chk:
                    logger.log("✅ 活动页面确认：运镖任务（3/3）已全部完成。")
                    logger.set_task("yunbiao", "已完成", "3/3 普通镖银全部完成")
                    return True
                if j_chk:
                    ctrl.click_norm(j_chk.cx, j_chk.cy, "运镖-参加(前往郑镖头)", b_chk)
                    last_dialog_check = time.time()
                    time.sleep(2.0)
                    continue

        time.sleep(1.5)

    logger.set_task("yunbiao", "失败/中断", "超时退出")
    return False


CHEST_FALLBACK_X = {20: 0.360, 40: 0.472, 60: 0.596, 80: 0.715, 100: 0.834}


def claim_activity_chests(
    ctrl: GameController,
    logger: WorkLogger,
    bounds: Tuple[int, int, int, int],
    items: List[OCRBox],
    pts: Optional[int],
):
    """在活动页面自动领取所有已达标的活跃度宝箱（20/40/60/80/100）。"""
    if pts is None or pts < 20:
        logger.log(f"当前活跃度（{pts}）未达 20 活跃宝箱门槛，无需领取。")
        return
    claimed = []
    for th in (20, 40, 60, 80, 100):
        if pts < th:
            break
        label = find_first(items, f"{th}活跃", region=(0.25, 0.76, 0.92, 0.88))
        if label:
            cx, cy = label.cx, label.cy - 0.095
        else:
            cx, cy = CHEST_FALLBACK_X[th], 0.725
        ctrl.click_norm(cx, cy, f"领取{th}活跃宝箱", bounds)
        claimed.append(f"{th}活跃")
        time.sleep(0.55)
    if claimed:
        # 轻点活动标题栏空白处，收起可能残留的已领宝箱预览提示
        ctrl.click_norm(0.50, 0.195, "收起宝箱预览提示", bounds)
        logger.log(f"🎁 已尝试顺手领取达标活跃宝箱：{', '.join(claimed)}（当前活跃度：{pts}）。")


def final_verify(ctrl: GameController, logger: WorkLogger, claim_chests: bool = True):
    bounds, items = open_activity_panel(ctrl)
    if not is_activity_panel_open(items):
        logger.log("⚠️ 最终核验未能打开活动页面，请检查游戏窗口状态。")
        return
    pts = parse_activity_points(items)
    logger.final_activity = pts
    remaining = []
    for name in ("师门任务", "宝图任务", "秘境降妖", "运镖"):
        t, j, s = find_activity_card_join(items, name)
        if t and j and "已完成" not in s:
            remaining.append(f"{name}({s})")
    if not remaining:
        logger.log(f"🎉 最终核验通过：四项日常任务全部完成！当前活跃度：{pts}")
    else:
        logger.log(f"⚠️ 最终核验发现未完成项：{', '.join(remaining)}；当前活跃度：{pts}")
    if claim_chests and is_activity_panel_open(items):
        claim_activity_chests(ctrl, logger, bounds, items, pts)


def dry_run_inspect(ctrl: GameController, logger: WorkLogger):
    pid, wid, wx, wy, ww, wh = ctrl.get_window_info()
    bounds, items = ctrl.capture_and_ocr(bring_front=False)
    logger.log(f"后台窗口检测 pid={pid}, wid={wid}, bounds={bounds}（完全后台、不置顶），共识别到 {len(items)} 处文字。")
    in_act = is_activity_panel_open(items)
    logger.log(f"当前是否在活动页面：{in_act}")
    if in_act:
        pts = parse_activity_points(items)
        logger.log(f"识别到活跃度：{pts}")
        for name in ("师门任务", "宝图任务", "秘境降妖", "运镖"):
            t, j, s = find_activity_card_join(items, name)
            if t:
                j_info = f"参加@({j.cx:.3f},{j.cy:.3f})" if j else "无参加按钮"
                logger.log(f"  - {name}: {j_info} | 文本: {s}")
            else:
                logger.log(f"  - {name}: 不在当前待办视图（已完成或需翻页）")
        if pts is not None:
            eligible = [th for th in (20, 40, 60, 80, 100) if pts >= th]
            logger.log(f"  - 可领取的活跃度宝箱：{eligible}")
    else:
        act_btn = find_first(items, "活动", region=(0.20, 0.03, 0.34, 0.14))
        logger.log(f"顶部「活动」按钮识别：{act_btn}")
        sample = [b.text for b in items[:15]]
        logger.log(f"画面文本样本：{sample}")


def main():
    parser = argparse.ArgumentParser(description="梦幻西游手游极速日常自动化（师门→宝图→秘境→运镖）")
    parser.add_argument(
        "--tasks",
        default="shimen,baotu,mijing,yunbiao",
        help="逗号分隔的任务顺序，默认 shimen,baotu,mijing,yunbiao",
    )
    parser.add_argument("--dry-run", action="store_true", help="仅后台检测窗口与 OCR 识别结果，不抢焦点、不点击鼠标")
    parser.add_argument("--no-claim-chests", action="store_true", help="完成后不自动点击领取活跃度宝箱")
    args = parser.parse_args()

    try:
        ensure_ocr_binary()
    except Exception as e:
        print(f"错误：无法准备 OCR 程序 {OCR_BIN}（请确认已安装 Xcode Command Line Tools / swiftc）：{e}", file=sys.stderr)
        sys.exit(1)

    logger = WorkLogger(dry_run=args.dry_run)
    ctrl = GameController(logger, dry_run=args.dry_run)

    def handle_sig(signum, frame):
        logger.log("收到中断信号，正在安全退出并释放防息屏...")
        ctrl.stop_ocr_server()
        ctrl.stop_caffeinate()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    try:
        if args.dry_run:
            dry_run_inspect(ctrl, logger)
            return

        ctrl.start_caffeinate()
        logger.log("🚀 开始执行梦幻西游每日四项日常任务（纯启动/纯交接模式 + 后台静默监控 + 防息屏）")
        task_map = {
            "shimen": run_shimen,
            "baotu": run_baotu,
            "mijing": run_mijing,
            "yunbiao": run_yunbiao,
        }
        order = [t.strip().lower() for t in args.tasks.split(",") if t.strip()]
        for key in order:
            if key not in task_map:
                logger.log(f"跳过未知任务：{key}")
                continue
            ok = task_map[key](ctrl, logger)
            if not ok:
                logger.log(f"⛔ 任务「{key}」未确认完成，严格遵守顺序原则，立即停止后续任务（绝不乱序跳过）。")
                sys.exit(1)

        final_verify(ctrl, logger, claim_chests=not args.no_claim_chests)
        logger.log(f"📝 工作记录已保存至：{logger.log_path}")
    finally:
        ctrl.stop_ocr_server()
        ctrl.stop_caffeinate()
        try:
            TMP_SHOT.unlink(missing_ok=True)
        except Exception:
            pass


if __name__ == "__main__":
    main()
