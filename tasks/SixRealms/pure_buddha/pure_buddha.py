import time
from typing import Callable

from module.base.timer import Timer
from module.exception import TaskEnd
from module.logger import logger
from tasks.SixRealms.pure_buddha.base_pure_buddha import BasePureBuddha
import tasks.SixRealms.pure_buddha.page as pages


class PureBuddha(BasePureBuddha):
    """净佛刹：非战斗岛屿直接离开，尽快进入 BOSS。"""

    def _default_detect_categories(self) -> set[str]:
        categories = super()._default_detect_categories()
        categories.add("six_realms")
        categories.add("pure_buddha")
        return categories

    @property
    def pb_page_handle_dict(self) -> dict[pages.Page, Callable]:
        return {
            pages.page_pure_buddha_realm: self.run_on_pb,
            pages.page_pb_prepare: lambda: self.goto_page(pages.page_pb_main),
            pages.page_pb_main: self.run_on_pb_main,
            pages.page_pb_shop_land: self.run_on_pb_shop_land,
            pages.page_pb_mistery_land: self.run_on_pb_mistery_land,
            pages.page_pb_temper_land: self.run_on_pb_temper_land,
            pages.page_pb_chaos_land: self.run_on_pb_chaos,
            pages.page_pb_battle_land: self.run_on_pb_battle,
            pages.page_pb_challenge: self.run_on_pb_challenge,
            pages.page_pb_boss: self.run_on_pb_boss,
            pages.page_battle_prepare: self.run_on_pb_challenge,
            pages.page_battle: self.run_on_pb_challenge,
            pages.page_battle_result: self.run_on_pb_challenge,
            pages.page_reward: lambda: self.click(pages.reward_random_click(), interval=1.2),
            pages.page_sr_open_store: lambda: self.goto_page(pages.page_pb_main),
        }

    def _detect_pb_page(self, in_realm: bool):
        """局内仅检测净佛刹及战斗结算页，避免切图动画误认庭院或探索。"""
        if not in_realm:
            return self.get_current_page()
        return self.detect_page_in(
            "pure_buddha",
            pages.page_battle_prepare,
            pages.page_battle,
            pages.page_battle_result,
            pages.page_reward,
            pages.page_sr_open_store,
            include_global=False,
        )

    def run(self):
        self.before_run()
        logger.hr('Pure Buddha', 1)
        in_realm = False
        while True:
            self.screenshot()
            current_page = self._detect_pb_page(in_realm)
            if current_page is None:
                time.sleep(0.5)
                continue
            handle = self.pb_page_handle_dict.get(current_page, None)
            if handle is None:
                self.goto_page(pages.page_pure_buddha_realm)
                continue
            if current_page != pages.page_pure_buddha_realm:
                in_realm = True
            try:
                handle()
            except TaskEnd:
                break
        logger.info('Pure Buddha task ended')

    def run_on_pb(self):
        """净佛刹入口"""
        if self.appear_then_click(self.I_PB_CONTINUE, interval=1):
            return
        self.appear_then_click(self.I_PB_START, interval=1)

    def run_on_pb_main(self):
        """主地图：淬炼 > 宁息 > 神秘 > 混沌 > 鏖战"""
        islands = [self.I_PB_LAND_TEMPER, self.I_PB_LAND_SHOP, self.I_PB_LAND_MYSTERY,
                   self.I_PB_LAND_CHAOS, self.I_PB_LAND_FIRE]
        self.choose_and_enter_island(islands)

    def run_on_pb_shop_land(self):
        """宁息之屿：点右下角离开（回合结束会直接跳 BOSS 页）"""
        self.goto_page(pages.page_pb_main, accepted_pages=(pages.page_pb_boss,))

    def run_on_pb_temper_land(self):
        """淬炼之屿：点右下角离开"""
        self.goto_page(pages.page_pb_main, accepted_pages=(pages.page_pb_boss,))

    def run_on_pb_mistery_land(self):
        """神秘之屿：开启仿造且有仿造按钮则仿造大妖威势，否则直接离开（回合结束可能跳 BOSS 页）。"""
        logger.hr('mistery land')
        if not self.config.model.six_realms.six_realms_gate.pb_mistery_imitate_enable:
            logger.info('Pure buddha mistery imitate disabled, leave mistery land')
            self.goto_page(pages.page_pb_main, accepted_pages=(pages.page_pb_boss,))
            return
        if not self.appear(self.I_PB_MISTERY_IMITATE):
            logger.info('No imitate button, leave mistery land')
            self.goto_page(pages.page_pb_main, accepted_pages=(pages.page_pb_boss,))
            return
        if not self.appear_then_click(self.I_PB_MISTERY_SKILL_POWER, interval=1):
            logger.info('Skill power not found, leave mistery land')
            self.goto_page(pages.page_pb_main, accepted_pages=(pages.page_pb_boss,))
            return
        max_imitate = 3
        timeout = Timer(15).start()
        while not timeout.reached():
            self.screenshot()
            if self.get_current_page() in (pages.page_pb_main, pages.page_pb_boss):
                return
            if max_imitate <= 0:
                logger.warning('Imitate retry limit reached, leave mistery land')
                break
            if self.appear(self.I_MISTERY_IMITATE_SUCCESS):
                self.click(pages.reward_random_click(), interval=1.5)
                continue
            if self.appear_then_click(self.I_UI_CONFIRM, interval=1.5):
                continue
            if self.appear_then_click(self.I_PB_MISTERY_IMITATE, interval=2.5):
                max_imitate -= 1
        self.goto_page(pages.page_pb_main, accepted_pages=(pages.page_pb_boss,))

    def _enter_and_run_battle(self, battle_key: str, exit_matcher, *, boss_unlock=None, boss_lock=None) -> bool:
        """进入战斗并在精英/普通战进战瞬间提前点击小怪红标。"""
        self._pb_chaos_pre_marked = False
        if not self.enter_battle(self.I_PB_BATTLE_FIRE, boss_unlock=boss_unlock, boss_lock=boss_lock):
            return False
        if (battle_key in ("elite", "normal")
                and self.config.model.six_realms.six_realms_gate.pb_mistery_imitate_enable
                and self.get_current_page() == pages.page_battle):
            self._click_chaos_mark()
            self._pb_chaos_pre_marked = True
        self.run_general_battle(battle_key=battle_key, exit_matcher=exit_matcher)
        return True

    def run_on_pb_chaos(self):
        """混沌：没有精英标志就是宝箱，点右下角离开"""
        logger.hr('chaos land')
        if not self.appear(self.I_PB_ELITE_FLAG):
            self.goto_page(pages.page_pb_main, accepted_pages=(pages.page_pb_boss,))
            return
        self.ui_click(self.C_NPC_FIRE_CENTER, self.I_PB_BATTLE_FIRE, interval=0.8)
        self._enter_and_run_battle("elite", pages.pb_battle_exit)

    def run_on_pb_battle(self):
        """鏖战普通怪"""
        logger.hr('fire land')
        self.ui_click(self.C_NPC_FIRE_RIGHT, self.I_PB_BATTLE_FIRE, interval=0.8)
        self._enter_and_run_battle("normal", pages.pb_battle_exit)

    def run_on_pb_challenge(self):
        self._enter_and_run_battle("normal", pages.pb_battle_exit)

    def run_on_pb_boss(self):
        logger.hr('boss')
        if self._enter_and_run_battle("boss", pages.page_pure_buddha_realm,
                                      boss_unlock=self.I_BOSS_TEAM_UNLOCK,
                                      boss_lock=self.I_BOSS_TEAM_LOCK):
            raise TaskEnd
