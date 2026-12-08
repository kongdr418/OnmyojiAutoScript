from module.base.timer import Timer
from module.logger import logger
from tasks.AutoStory.assets import AutoStoryAssets
from tasks.AutoStory.script_task import handle_startup_popup
from tasks.BorrowShikigami.assets import BorrowShikigamiAssets
from tasks.Component.GeneralBattle.general_battle import BattleAction
from tasks.ExperienceYoukai.script_task import ScriptTask as ExperienceYoukaiTask
from tasks.GameUi.assets import GameUiAssets
from tasks.GameUi.page import any_of, page_battle, page_main, page_team
from tasks.Restart.assets import RestartAssets


class LevelingBattleFailed(Exception):
    pass


def is_beginner_battle_page(task) -> bool:
    """无 I_BATTLE_INFO 的新手战斗页：先用退出/准备图标快速过滤，再单次 OCR 判“自动/手动”。"""
    if (not task.appear(task.I_EXIT)
            or task.appear(task.I_PREPARE_HIGHLIGHT)
            or task.appear(task.I_PREPARE_DARK)):
        return False
    text = task.O_BATTLE_AUTO.ocr(task.device.image).strip()
    return text in (task.O_BATTLE_AUTO.keyword, task.O_BATTLE_HAND.keyword)


def register_beginner_battle(task):
    """为起号任务的页面副本补充左下角“自动/手动”识别。"""
    page = task.navigator.resolve_page(page_battle)
    page.recognizer = any_of(page.recognizer, is_beginner_battle_page)


def is_beginner_courtyard_main(task) -> bool:
    """新号庭院可能因“新”角标或横幅遮挡皮肤锚点，结合活动入口与等级兜底识别庭院。"""
    if task.appear(AutoStoryAssets.I_CHECK_MAIN_SET) or not task.appear(GameUiAssets.I_ACT_LIST_EXPAND):
        return False
    text = BorrowShikigamiAssets.O_ACCOUNT_LEVEL.ocr(task.device.image).strip()
    return text.isascii() and text.isdigit() and len(text) <= 2 and 1 <= int(text) <= 60


def register_beginner_main(task):
    """为起号任务的页面副本补充庭院识别兜底。"""
    page = task.navigator.resolve_page(page_main)
    page.recognizer = any_of(page.recognizer, is_beginner_courtyard_main)


def handle_beginner_battle_controls(task) -> bool:
    """新手战斗中检测到手动或一倍速时切为自动与二倍速；确认后不再重复 OCR。"""
    if not getattr(task, '_beginner_auto_confirmed', False):
        text = task.O_BATTLE_HAND.ocr(task.device.image).strip()
        if text == task.O_BATTLE_HAND.keyword:
            if task.click(task.O_BATTLE_HAND, interval=0.8):
                logger.info('15级起号：战斗中检测到手动模式，切换为自动')
            return True
        if text == task.O_BATTLE_AUTO.keyword:
            task._beginner_auto_confirmed = True
    if not getattr(task, '_beginner_speed_confirmed', False):
        speed = BorrowShikigamiAssets.O_BATTLE_SPEED_1.ocr(task.device.image)
        if speed == 1:
            if task.click(BorrowShikigamiAssets.O_BATTLE_SPEED_1, interval=1):
                logger.info('15级起号：战斗中检测到一倍速，切换为二倍速')
            return True
        if speed == 2:
            task._beginner_speed_confirmed = True
    return False


def handle_leveling_popup(task) -> bool:
    """处理起号途中的手机提示、音频扩展包、小白引导和功能解锁弹窗。"""
    if task.appear(BorrowShikigamiAssets.I_AUDIO_PACK_POPUP):
        task.appear_then_click(
            BorrowShikigamiAssets.I_AUDIO_PACK_POPUP,
            action=BorrowShikigamiAssets.C_AUDIO_PACK_CANCEL, interval=1,
        )
        return True
    if task.appear(BorrowShikigamiAssets.I_BEGINNER_WELCOME):
        task.appear_then_click(
            BorrowShikigamiAssets.I_BEGINNER_WELCOME,
            action=BorrowShikigamiAssets.C_BEGINNER_WELCOME_CLOSE, interval=1,
        )
        return True
    for target in (
        RestartAssets.I_LOGIN_LOGIN_CANCEL_BIND_PHONE,
        RestartAssets.I_LOGIN_LOGIN_GOTO_BIND_PHONE,
    ):
        if task.appear(target):
            task.appear_then_click(target, interval=1)
            return True
    if (task.appear(BorrowShikigamiAssets.I_BEGINNER_GUIDE_CHARACTER)
            and task.appear(BorrowShikigamiAssets.I_BEGINNER_GUIDE_CONTINUE)):
        task.appear_then_click(BorrowShikigamiAssets.I_BEGINNER_GUIDE_CONTINUE, interval=1)
        return True
    return handle_startup_popup(task)


class LevelingBattleMixin:
    def __init__(self, config, device):
        super().__init__(config, device)
        register_beginner_battle(self)
        register_beginner_main(self)
        self.successful_battles = 0

    def screenshot(self):
        while True:
            image = super().screenshot()
            if not handle_leveling_popup(self):
                return image

    def _handle_in_battle(self, context, config):
        if handle_beginner_battle_controls(self):
            return BattleAction.CONTINUE
        return super()._handle_in_battle(context, config)

    def run_general_battle(self, *args, **kwargs):
        won = super().run_general_battle(*args, **kwargs)
        if not won:
            raise LevelingBattleFailed('战斗未获胜，本轮暂停等待重试')
        self.successful_battles += 1
        return won


class LevelingExperienceTask(LevelingBattleMixin, ExperienceYoukaiTask):
    def _infer_task_category(self) -> str:
        return 'experience_youkai'

    def before_run(self):
        super().before_run()
        team_page = self.navigator.resolve_page(page_team)
        team_page.recognizer = any_of(team_page.recognizer, self._team_entry_battle)

    def _team_entry_battle(self) -> bool:
        return getattr(self, '_entering_team', False) and self.is_in_battle(False)

    def goto_page(self, destination, *args, **kwargs):
        if destination != page_team:
            return super().goto_page(destination, *args, **kwargs)
        self._entering_team = True
        try:
            return super().goto_page(destination, *args, **kwargs)
        finally:
            self._entering_team = False

    def create_room(self, create_room_rule=None) -> bool:
        create_room_rule = self.I_CREATE_ROOM if create_room_rule is None else create_room_rule
        clicks = 0
        timeout = Timer(15).start()
        while not timeout.reached():
            self.screenshot()
            if (self.is_in_battle(False)
                    or self.appear(self.I_CREATE_ENSURE)
                    or self.appear(self.I_CREATE_ENSURE_2)):
                self._first_team_create_pending = False
                return True
            if clicks >= 4:
                break
            if self.appear_then_click(create_room_rule, interval=2):
                clicks += 1
        logger.warning('15级起号：经验妖怪建房后未确认建房弹窗或战斗页面')
        return False

    def enter_experience_battle(self) -> bool:
        self.screenshot()
        if self.is_in_battle(False):
            return True
        self.goto_page(page_team)
        if self.is_in_battle(False):
            return True
        if not self.check_zones('经验妖怪') or not self.create_room():
            return False
        if not self.is_in_battle(False):
            self.ensure_public()
            if not self.is_in_battle(False):
                self.create_ensure()
        wait_timer = Timer(50).start()
        while True:
            self.screenshot()
            if self.is_in_battle(False):
                return True
            if self.is_in_room(False):
                if wait_timer.reached() or not self.appear(self.I_ADD_5_1):
                    return self.click_fire() is not False
            elif wait_timer.reached():
                logger.warning('15级起号：等待经验妖怪队伍或战斗页面超时')
                return False

    def run(self):
        self.before_run()
        for _ in range(2):
            if not self.enter_experience_battle():
                break
            logger.info('15级起号：接管经验妖怪准备和战斗流程')
            self.run_general_battle()
        self.experience_exit(self.config.experience_youkai.experience_youkai)
