"""Extract visible Dokan battle reward rows from mailbox OCR results.

The caller must still handle scrolling and identify distinct rows across frames.
"""
import re
import time
from difflib import SequenceMatcher
from datetime import date, datetime, timedelta, timezone

import cv2
import numpy as np


REWARD_TITLE = '道馆场次战斗奖励'
DATE_PATTERN = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def visible_reward_rows(results):
    """Return (vertical position, date or None) for each visible reward title.

    Box coordinates are relative to the OCR crop. A title without an unambiguous
    nearby date remains unknown; it must not be counted as a current-day reward.
    """
    entries = []
    for result in results:
        box = result.box
        entries.append((result.ocr_text.strip(), float(box[:, 1].mean())))
    dates = [(text, y) for text, y in entries if DATE_PATTERN.fullmatch(text)]
    rows = []
    for title, y in entries:
        if title != REWARD_TITLE:
            continue
        nearby = [(value, date_y) for value, date_y in dates if 40 <= date_y - y <= 90]
        matched = None
        if len(nearby) == 1:
            try:
                matched = date.fromisoformat(nearby[0][0])
            except ValueError:
                pass
        rows.append((y, matched))
    return sorted(rows)


def validated_mail_dates(results):
    """Return complete-row dates, or None if a row's title/date is uncertain."""
    entries = [(item.ocr_text.strip(), float(item.box[:, 0].mean()),
                float(item.box[:, 1].mean())) for item in results]
    dates = []
    for text, x, y in entries:
        if not DATE_PATTERN.fullmatch(text):
            continue
        if y < 90:  # Top row can be clipped after scrolling.
            continue
        titles = [title for title, title_x, title_y in entries
                  if title_x < 250 and len(title) >= 3 and not DATE_PATTERN.fullmatch(title)
                  and 40 <= y - title_y <= 90]
        if len(titles) != 1:
            return None
        title = titles[0]
        if title != REWARD_TITLE and SequenceMatcher(None, title, REWARD_TITLE).ratio() >= 0.75:
            return None
        try:
            dates.append(date.fromisoformat(text))
        except ValueError:
            return None
    return dates


def scroll_displacement(previous, current):
    """Find upward list displacement; return None when the overlap is ambiguous."""
    if previous.shape != current.shape or previous.ndim != 3:
        return None
    a = cv2.cvtColor(previous, cv2.COLOR_RGB2GRAY).astype(np.float32)
    b = cv2.cvtColor(current, cv2.COLOR_RGB2GRAY).astype(np.float32)
    if np.mean(np.abs(a - b)) < 1.0:
        return 0
    # Compare the central list content; exclude scrollbar and card edges.
    a, b = a[:, 20:-25], b[:, 20:-25]
    scores = []
    for dy in range(20, min(300, len(a) - 100)):
        diff = np.abs(a[dy:] - b[:-dy])
        scores.append((float(np.mean(diff)), dy))
    if not scores:
        return None
    best_score, best_shift = min(scores)
    alternatives = [score for score, shift in scores if abs(shift - best_shift) > 5]
    if best_score > 12 or not alternatives or min(alternatives) - best_score < 2:
        return None
    return best_shift


def scrollbar_position(frame):
    """Locate the circular mailbox scrollbar handle, or return None."""
    gray = cv2.cvtColor(frame[94:575, 480:516], cv2.COLOR_RGB2GRAY)
    circles = cv2.HoughCircles(gray, cv2.HOUGH_GRADIENT, 1, 35,
                               param1=80, param2=14, minRadius=9, maxRadius=16)
    if circles is None or len(circles[0]) != 1:
        return None
    return float(circles[0][0][1]) + 94


def system_mail_selected(frame):
    border = frame[210:330, 1199:1202]
    return float(np.mean((border[:, :, 0] > 180) & (border[:, :, 1] > 160)
                         & (border[:, :, 2] > 120))) > 0.45


class RewardRows:
    """Track row positions across overlapping frames without merging same-name mail."""

    def __init__(self):
        self.offset = 0
        self.rows = []

    def add(self, rows, displacement=0):
        if displacement is None or displacement < 0:
            raise ValueError('邮箱滚动位移不明确')
        self.offset += displacement
        for local_y, day in rows:
            position = local_y + self.offset
            nearby = [index for index, (old_y, _) in enumerate(self.rows) if abs(old_y - position) <= 8]
            if len(nearby) > 1:
                raise ValueError('邮箱邮件位置不明确')
            if nearby:
                index = nearby[0]
                old_y, old_day = self.rows[index]
                if old_day is not None and day is not None and old_day != day:
                    raise ValueError('邮箱邮件日期不一致')
                self.rows[index] = (old_y, old_day or day)
            else:
                self.rows.append((position, day))

    def count(self, today):
        if any(day is None for _, day in self.rows):
            return None
        return sum(day == today for _, day in self.rows)


def read_mail_count(task):
    """Read today’s visible reward rows, failing closed if the scan is uncertain."""
    from module.atom.ocr import RuleOcr
    from module.exception import RequestHumanTakeover
    from tasks.GameUi.default_pages import page_main

    header = RuleOcr(roi=(580, 40, 120, 60), area=(580, 40, 120, 60),
                     mode='Single', method='Default', keyword='', name='welfare_mail_header')
    listing = RuleOcr(roi=(130, 100, 350, 475), area=(130, 100, 350, 475),
                      mode='Full', method='Default', keyword='', name='welfare_mail_list')
    system_tab = RuleOcr(roi=(1180, 200, 90, 140), area=(1180, 200, 90, 140),
                         mode='Single', method='Default', keyword='', name='welfare_system_mail')
    task.goto_page(page_main)
    opened = False
    for _ in range(8):
        task.screenshot()
        if header.ocr(task.device.image) == '邮箱':
            opened = True
            break
        task.device.click(x=1154, y=32, control_name='welfare_open_mail')
        time.sleep(1)
    if not opened:
        raise RequestHumanTakeover('无法确认邮箱界面')
    try:
        task.screenshot()
        if system_tab.ocr(task.device.image) != '系统邮件':
            raise RequestHumanTakeover('无法识别系统邮件标签')
        task.device.click(x=1222, y=270, control_name='welfare_system_mail')
        time.sleep(1)
        task.screenshot()
        if not system_mail_selected(task.device.image):
            raise RequestHumanTakeover('无法确认系统邮件标签已选中')
        # Scroll until the visible handle confirms the newest end of the list.
        for _ in range(20):
            task.screenshot()
            thumb = scrollbar_position(task.device.image)
            if thumb is not None and thumb <= 125:
                break
            task.device.stuck_record_clear()
            task.device.click_record_clear()
            task.device.swipe((340, 250), (340, 500), duration=(0.5, 0.6),
                              control_name='welfare_mail_to_top', distance_check=False)
            time.sleep(1)
        else:
            raise RequestHumanTakeover('无法确认邮箱列表已回到顶部')
        today = datetime.now(timezone(timedelta(hours=8))).date()
        tracker = RewardRows()
        displacement = 0
        previous = None
        for _ in range(20):
            task.device.stuck_record_clear()
            task.device.click_record_clear()
            task.screenshot()
            frame = task.device.image.copy()
            if header.ocr(frame) != '邮箱':
                raise RequestHumanTakeover('邮箱界面已改变')
            crop = frame[100:575, 130:480]
            if previous is not None:
                displacement = scroll_displacement(previous, crop)
                if displacement is None:
                    raise RequestHumanTakeover('无法可靠识别邮箱滚动，停止核验')
                if displacement == 0:
                    thumb = scrollbar_position(frame)
                    count = tracker.count(today)
                    if thumb is not None and thumb >= 540 and count is not None:
                        return count
                    raise RequestHumanTakeover('邮箱列表未能继续滚动，无法确认全部今日邮件')
            results = listing.detect_and_ocr(frame, logDisplay=False)
            tracker.add(visible_reward_rows(results), displacement)
            days = validated_mail_dates(results)
            if days is None:
                raise RequestHumanTakeover('邮箱标题或日期识别不明确')
            count = tracker.count(today)
            if count is not None and count >= 2:
                return 2
            # A prior date marks the end of today's chronologically ordered mail.
            if days and min(days) < today and count is not None:
                return count
            previous = crop.copy()
            task.device.swipe((340, 500), (340, 260), duration=(0.5, 0.6),
                              control_name='welfare_mail_scroll', distance_check=False)
            time.sleep(1)
        raise RequestHumanTakeover('邮箱今日邮件未能完整核验')
    finally:
        task.screenshot()
        if header.ocr(task.device.image) == '邮箱':
            task.device.click(x=1190, y=108, control_name='welfare_close_mail')
