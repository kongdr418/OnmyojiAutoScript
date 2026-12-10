"""走格子地图及其事件。"""

from time import monotonic, sleep

from module.exception import GameStuckError
from module.logger import logger
from tasks.Component.GeneralBattle.general_battle import BattleAction
from tasks.GameUi.activity_handlers import dismiss_reward_window
from tasks.ActivityShikigami.assets import ActivityShikigamiAssets as GameUiAssets
import tasks.ActivityShikigami.page as pages


GRIDWALK_CONFIRM_TIMEOUT_SECONDS = 20.0
GRIDWALK_CONFIRM_REWARD_WAIT_SECONDS = 6.0


class GridWalkAct:
    def run_gridwalk(self):
        self.goto_page(pages.page_gridwalk)
        self.current_action_type = 'gridwalk'
        battle_config = self.battle_config('gridwalk')
        battle_exit = pages.any_of(
            GameUiAssets.I_PAGE_CHECK_GRIDWALK,
            self.I_GW_BATTLE_FIRE,
            self.I_GW_CONFIRM,
            self.I_UI_CONFIRM,
            self.I_UI_CONFIRM_SAMLL,
        )
        main_lock_synced = False
        while True:
            self.screenshot()
            if self._gridwalk_confirm_appear():
                self._handle_gridwalk_confirm()
                continue
            if self.appear(self.I_UI_REWARD):
                self._dismiss_gridwalk_reward()
                continue
            if self.time_limit_reached() or self.action_count['gridwalk'] >= self.action_limit('gridwalk'):
                return
            page, tickets = self._read_gridwalk_tickets()
            if tickets == 0:
                return
            if page is self.I_GW_BATTLE_FIRE:
                self.switch_soul_for(
                    'gridwalk', self.I_GW_BATTLE_TO_RECORDS, exit_records=True,
                )
                if not self._enter_gridwalk_battle():
                    return
                self._gridwalk_battle_settled = False
                self.run_general_battle(
                    battle_config, battle_key='activity_gridwalk', exit_matcher=battle_exit,
                )
                if self._gridwalk_battle_settled:
                    self.record_action('gridwalk')
                continue
            if page is GameUiAssets.I_PAGE_CHECK_GRIDWALK:
                if not main_lock_synced:
                    self._sync_activity_team_lock('gridwalk', self.I_GW_UNLOCK, GameUiAssets.I_PAGE_CHECK_GRIDWALK)
                    main_lock_synced = True
                if (not self._gridwalk_confirm_appear()
                        and not self.appear(self.I_UI_REWARD)
                        and not self.appear(self.I_GW_BATTLE_FIRE)):
                    self.click(self.C_CLICK_EXPLORATION_GRID, interval=1)
            sleep(0.2)

    def _gridwalk_confirm_appear(self) -> bool:
        return (
            self.appear(self.I_GW_CONFIRM)
            or self.appear(self.I_UI_CONFIRM)
            or self.appear(self.I_UI_CONFIRM_SAMLL)
        )

    def _click_gridwalk_confirm(self) -> bool:
        return (
            self.appear_then_click(self.I_GW_CONFIRM, interval=1)
            or self.appear_then_click(self.I_UI_CONFIRM, interval=1)
            or self.appear_then_click(self.I_UI_CONFIRM_SAMLL, interval=1)
        )

    def _dismiss_gridwalk_reward(self):
        if not dismiss_reward_window(self):
            raise GameStuckError('走格子：奖励弹窗未关闭')

    def _handle_gridwalk_confirm(self):
        """处理走格子确认弹窗，并在确认后衔接处理可能出现的附属奖励页面。"""
        deadline = monotonic() + GRIDWALK_CONFIRM_TIMEOUT_SECONDS
        reward_deadline = None
        confirmed = False
        first_frame = True
        while monotonic() < deadline:
            if not first_frame:
                self.screenshot()
            first_frame = False

            if self.appear(self.I_UI_REWARD):
                self._dismiss_gridwalk_reward()
                self.device.click_record_clear()
                return
            if self._gridwalk_confirm_appear():
                if self._click_gridwalk_confirm():
                    confirmed = True
                    reward_deadline = None
                sleep(0.2)
                continue
            if not confirmed:
                return
            if self.appear(self.I_GW_BATTLE_FIRE) or self.is_in_battle(False):
                self.device.click_record_clear()
                return
            if reward_deadline is None:
                reward_deadline = monotonic() + GRIDWALK_CONFIRM_REWARD_WAIT_SECONDS
            elif monotonic() >= reward_deadline:
                logger.info('走格子：确认弹窗已处理，未检测到附属奖励页，继续循环')
                self.device.click_record_clear()
                return
            sleep(0.2)
        raise GameStuckError('走格子：确认弹窗未关闭')

    def _resolve_action(self, action, context):
        if (self.current_action_type == 'gridwalk'
                and action in (BattleAction.EXIT_WIN, BattleAction.EXIT_LOSE)
                and context.last_page in (pages.page_battle_result, pages.page_reward)):
            self._gridwalk_battle_settled = True
        return super()._resolve_action(action, context)

    def _read_gridwalk_tickets(self):
        """首帧失败后在有效页面补读两帧，页面变化时交回主循环等待。"""
        for frame in range(3):
            if frame:
                self.screenshot()
            if self._gridwalk_confirm_appear() or self.appear(self.I_UI_REWARD):
                return None, None
            if self.appear(self.I_GW_BATTLE_FIRE):
                page = self.I_GW_BATTLE_FIRE
            elif self.appear(GameUiAssets.I_PAGE_CHECK_GRIDWALK):
                page = GameUiAssets.I_PAGE_CHECK_GRIDWALK
            else:
                return None, None
            tickets = self.O_PASS_TICKET.ocr_digit(self.device.image)
            if tickets > 0:
                return page, tickets
        logger.warning('走格子：首帧及追加两帧均未读到正数门票，门票检测失败，停止下一次行动')
        return page, 0

    def _enter_gridwalk_battle(self) -> bool:
        self._sync_activity_team_lock('gridwalk', self.I_UNLOCK_BATTLE, self.I_GW_BATTLE_FIRE)
        deadline = monotonic() + 20
        while monotonic() < deadline:
            self.screenshot()
            if self.is_in_battle(False):
                return True
            # 战斗事件浮窗自身带红叉，不能用通用红叉判断门票不足。
            if self._click_gridwalk_confirm():
                continue
            if self.appear(self.I_GW_BATTLE_FIRE):
                page, tickets = self._read_gridwalk_tickets()
                if page is not self.I_GW_BATTLE_FIRE:
                    continue
                if tickets == 0:
                    return False
                self.appear_then_click(self.I_GW_BATTLE_FIRE, interval=1)
            sleep(0.2)
        raise GameStuckError('走格子：未能确认进入战斗')
