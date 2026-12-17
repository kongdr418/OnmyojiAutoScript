"""Bounded selection and confirmation of the configured welfare preset."""

import time

from module.atom.ocr import RuleOcr
from module.exception import RequestHumanTakeover
from module.logger import logger
from tasks.Dokan import page as pages

WELFARE_GROUP_NAME = '寮中|活动'
WELFARE_TEAM_NAME = '福利寮'


def _find_name(task, rule, target, swipe, attempts):
    for attempt in range(attempts):
        task.device.stuck_record_clear()
        task.device.click_record_clear()
        task.screenshot()
        matches = [item for item in rule.detect_and_ocr(task.device.image, logDisplay=False)
                   if item.ocr_text.strip() == target]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise RequestHumanTakeover('预设名称重复，无法确定目标')
        if attempt + 1 < attempts:
            task.swipe(swipe)
            time.sleep(0.8)
    raise RequestHumanTakeover('未找到福利寮预设分组或队伍')


def _select_group(task, target):
    """在右侧分组列表中找到并点击目标分组。"""
    for attempt in range(8):
        task.device.stuck_record_clear()
        task.device.click_record_clear()
        task.screenshot()
        task.O_SS_GROUP_NAME.keyword = target
        if task.ocr_appear_click(task.O_SS_GROUP_NAME, interval=0.8):
            return
        if attempt + 1 < 8:
            task.swipe(task.S_SS_GROUP_SWIPE_UP)
            time.sleep(0.8)
    raise RequestHumanTakeover(f'未找到右侧预设分组 {target}')


def _is_preset_toast(text: str) -> bool:
    """Return whether OCR text matches a preset-equip confirmation toast.

    现场 OCR 会把“全队”读成“全民/金队”、“使用”漏成“使”、“阴阳术”读成
    “阴阳木”，所以只要“预设御魂”与“正在/成功”同时出现就算确认提示。
    """
    normalized = ''.join(str(text).split())
    if '预设御魂' in normalized and ('正在' in normalized or '成功' in normalized):
        return True
    return '装备御魂成功' in normalized or '装备街魂成功' in normalized


def validate_welfare_preset(setting):
    if setting.enable_switch_by_name:
        if not setting.group_name.strip() or not setting.team_name.strip():
            raise RequestHumanTakeover('已开启按名称切换御魂，请在道馆馆员御魂配置中填写分组名与队伍名')
        return
    if setting.enable:
        target = str(setting.switch_group_team or '').strip()
        if not target or target == '-1,-1' or ',' not in target:
            raise RequestHumanTakeover('已开启切换御魂，请在道馆馆员御魂配置中填写有效的分组与队伍序号')


def select_welfare_preset(task):
    setting = task.config.dokan.dokan_member_switch_soul
    validate_welfare_preset(setting)
    if not setting.enable_switch_by_name:
        if setting.enable:
            logger.info(f'福利寮按序号切换馆员御魂: {setting.switch_group_team}')
            task.goto_page(pages.page_shikigami_records)
            task.run_switch_soul(setting.switch_group_team)
            task.goto_page(pages.page_dokan)
        else:
            logger.info('福利寮未启用馆员御魂切换，跳过切御魂')
        return
    group_name = setting.group_name.strip()
    team_name = setting.team_name.strip()
    task.goto_page(pages.page_shikigami_records)
    for _ in range(15):
        task.screenshot()
        if task.appear(task.I_SOU_TEAM_PRESENT):
            break
        task.appear_then_click(task.I_SOUL_PRESET, interval=2)
        time.sleep(0.3)
    else:
        raise RequestHumanTakeover('无法打开队伍预设')
    _select_group(task, group_name)
    logger.info(f'右侧已选择预设分组 {group_name}')
    time.sleep(0.8)
    team = _find_name(task, task.O_SS_TEAM_NAME, team_name, task.S_SS_TEAM_SWIPE_UP, 6)
    toast = RuleOcr(roi=(370, 210, 540, 60), area=(370, 210, 540, 60),
                    mode='Single', method='Default', keyword='', name='welfare_preset_result')
    # Ensure an old generic confirmation cannot be mistaken for this click.
    for _ in range(12):
        task.screenshot()
        if not _is_preset_toast(toast.ocr(task.device.image)):
            break
        time.sleep(0.3)
    else:
        raise RequestHumanTakeover('预设提示未消失，无法确认本次切换')
    task.device.click(x=990, y=int(140 + team.box[:, 1].mean()), control_name='welfare_preset_team')
    for _ in range(30):
        task.screenshot()
        if _is_preset_toast(toast.ocr(task.device.image)):
            task.goto_page(pages.page_dokan)
            return
        task.appear_then_click(task.I_SOU_SWITCH_SURE, interval=1)
        time.sleep(0.2)
    raise RequestHumanTakeover('无法确认福利寮预设已生效')
