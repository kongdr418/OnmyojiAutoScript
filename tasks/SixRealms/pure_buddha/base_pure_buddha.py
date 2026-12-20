from tasks.Component.GeneralBattle.config_general_battle import GeneralBattleConfig
from tasks.Component.GeneralBattle.general_battle import BattleContext, BattleAction
from tasks.SixRealms.moon_sea.base_moon_sea import BaseMoonSea


class BasePureBuddha(BaseMoonSea):
    """直接复用月之海战斗与奖励流程，仅把技能选择固定为第四个万相之赐。"""

    _pb_chaos_pre_marked: bool = False

    def _click_chaos_mark(self):
        """无额外延迟直接点击混沌精英战小怪红标。"""
        x, y = self.C_PB_CHAOS_MARK.coord()
        self.device.click(x=x, y=y, control_name=self.C_PB_CHAOS_MARK.name)

    def _handle_in_battle(self, context: BattleContext, config: GeneralBattleConfig) -> BattleAction:
        if (context.battle_key in ("elite", "normal")
                and not getattr(context, "_pb_chaos_mark_clicked", False)
                and self.config.model.six_realms.six_realms_gate.pb_mistery_imitate_enable):
            if self._pb_chaos_pre_marked:
                self._pb_chaos_pre_marked = False
            else:
                self._click_chaos_mark()
            context._pb_chaos_mark_clicked = True
        return super()._handle_in_battle(context, config)

    def _handle_result(self, context: BattleContext, config: GeneralBattleConfig) -> BattleAction:
        context.reward_no_battle_ts = None
        if self.appear(self.I_BOSS_BATTLE_GIVEUP):
            context.is_win = False
            self.click(self.I_BOSS_BATTLE_GIVEUP, interval=0.8)
            return BattleAction.CONTINUE
        if self.appear(self.I_UI_CONFIRM_SAMLL):
            self.click(self.I_UI_CONFIRM_SAMLL, interval=0.8)
            return BattleAction.CONTINUE
        # 净佛刹奖励四选一固定选第四个“万相之赐”
        if self.appear(self.I_SELECT_3, interval=1.5):
            context.is_win = True
            self.appear_then_click(self.I_SELECT_3, interval=1)
        return BattleAction.CONTINUE
