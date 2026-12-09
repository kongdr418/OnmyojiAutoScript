"""First preparation screen of a multi-account awakening run (1280 x 720)."""

import re
from time import sleep

from module.atom.ocr import RuleOcr
from module.exception import RequestHumanTakeover
from module.logger import logger


class AssistRecognitionFailed(Exception):
    pass


COUNTERS = RuleOcr(roi=(250, 625, 830, 40), area=(250, 625, 830, 40),
                   mode='Full', method='Default', keyword='', name='daily_evo_assist_counts')
FIRST_SLOT_NAME = RuleOcr(roi=(195, 130, 195, 85), area=(195, 130, 195, 85),
                          mode='Full', method='Default', keyword='', name='daily_evo_first_slot_name')
PREPARE_NAME = RuleOcr(roi=(650, 245, 240, 110), area=(650, 245, 240, 110),
                       mode='Full', method='Default', keyword='', name='daily_evo_prepare_name')
PREPARE_HINT = RuleOcr(roi=(480, 675, 410, 45), area=(480, 675, 410, 45),
                       mode='Full', method='Default', keyword='', name='daily_evo_prepare_hint')
CARD_NAME = RuleOcr(roi=(260, 500, 35, 80), area=(260, 500, 35, 80),
                    mode='Full', method='Default', keyword='', name='daily_evo_card_name')
CARD_COUNTER = RuleOcr(roi=(250, 625, 130, 40), area=(250, 625, 130, 40),
                       mode='Full', method='Default', keyword='', name='daily_evo_card_counter')
SELECTION_SCREEN_OCR = RuleOcr(roi=(20, 630, 100, 80), area=(20, 630, 100, 80),
                               mode='Full', method='Default', keyword='全部',
                               name='daily_evo_selection_screen')


def read_assist_counter(image, assist_name: str):
    if not any(assist_name in r.ocr_text for r in CARD_NAME.detect_and_ocr(image)):
        return None
    values = []
    for r in CARD_COUNTER.detect_and_ocr(image):
        match = re.fullmatch(r'(\d{1,2})\s*[/／]\s*(\d{1,2})', r.ocr_text.strip())
        if match:
            used, total = map(int, match.groups())
            if 0 <= used <= total and total > 0:
                values.append((used, total))
    return values[0] if len(values) == 1 else None


def first_assist(results):
    candidates = []
    for result in results:
        match = re.fullmatch(r'(\d{1,2})\s*[/／]\s*(\d{1,2})', result.ocr_text.strip())
        if not match:
            continue
        current, total = map(int, match.groups())
        if not 0 <= current <= total or total == 0:
            continue
        x, y = result.box.mean(axis=0)
        candidates.append((int(250 + x - 15), int(625 + y - 70)))
    return min(candidates, default=None)


def _has_assist(image, assist_name: str):
    return any(assist_name in result.ocr_text for result in FIRST_SLOT_NAME.detect_and_ocr(image))


def _save_debug_screenshot(device, genre: str) -> None:
    saver = getattr(device, 'save_screenshot', None)
    if callable(saver):
        saver(genre=genre, interval=0)


def _stop_assist(task, message):
    _save_debug_screenshot(task.device, 'daily_evo_assist')
    logger.error('协战识别失败现场已保存到 log/screenshots；姓名区域(195,130,195,85)，次数区域(250,625,830,40)')
    raise RequestHumanTakeover(message)


def verify_prepare_assist(task, assist_name: str) -> bool:
    for _ in range(5):
        task.screenshot()
        if not task.appear(task.I_PREPARE_HIGHLIGHT):
            # 准备点击后画面可能已经切换，交回战斗状态机，不能继续校验备战姓名。
            return False
        if any(assist_name in r.ocr_text for r in PREPARE_NAME.detect_and_ocr(task.device.image)):
            return True
        sleep(0.5)
    _stop_assist(task, f'备战界面未确认{assist_name}，暂停准备')


def select_first_assist(task, assist_name: str):
    # First open the roster even if the assist shikigami is already deployed, to read quota.
    sleep(2)
    task.screenshot()
    task.device.click(x=400, y=523, control_name='daily_evo_open_shikigami')
    previous = None
    consecutive_failures = 0
    for attempt in range(8):
        sleep(0.5)
        task.screenshot()
        if not task.ocr_appear(SELECTION_SCREEN_OCR):
            if attempt == 3 and task.appear(task.I_PREPARE_HIGHLIGHT):
                hint = ''.join(r.ocr_text for r in PREPARE_HINT.detect_and_ocr(task.device.image))
                if '式神区域' in hint and '配置' in hint:
                    logger.info('尚未进入选式神界面，重新尝试打开换人')
                    task.device.click(x=400, y=523, control_name='daily_evo_open_shikigami_retry')
            previous = None
            continue
        counter = read_assist_counter(task.device.image, assist_name=assist_name)
        if counter is None:
            consecutive_failures += 1
            if consecutive_failures >= 3:
                logger.warning(f'{assist_name}协战连续3次识别失败，按协战完成处理')
                raise AssistRecognitionFailed
        else:
            consecutive_failures = 0
        if counter is not None and counter == previous:
            break
        previous = counter
    else:
        _stop_assist(task, f'无法稳定识别{assist_name}协战卡及次数，请检查换人界面')
    used, total = counter
    if used < total and not _has_assist(task.device.image, assist_name=assist_name):
        logger.info(f'尝试拖动{assist_name}协战至左侧第一位')
        task.device.drag((328, 584), (274, 308), swipe_duration=0.8,
                         name='daily_evo_first_assist', point_random=(0, 0, 0, 0), hold_duration=0.8)
        for _ in range(8):
            sleep(0.5)
            task.screenshot()
            if _has_assist(task.device.image, assist_name=assist_name):
                break
        else:
            _stop_assist(task, f'协战拖动后未确认{assist_name}上场')
    task.device.click(x=45, y=31, control_name='daily_evo_close_shikigami')
    exhausted_prepare_frames = 0
    for _ in range(8):
        sleep(0.5)
        task.screenshot()
        if used == total:
            if task.appear(task.I_PREPARE_HIGHLIGHT) and not any(
                    assist_name in r.ocr_text for r in CARD_NAME.detect_and_ocr(task.device.image)):
                exhausted_prepare_frames += 1
                if exhausted_prepare_frames >= 2:
                    return used, total
            else:
                exhausted_prepare_frames = 0
            continue
        if any(assist_name in r.ocr_text for r in PREPARE_NAME.detect_and_ocr(task.device.image)):
            logger.info(f'备战确认{assist_name}，协战次数已用 {used}/{total}')
            return used, total
    _stop_assist(task, f'返回后未确认备战界面{assist_name}，暂停准备')
