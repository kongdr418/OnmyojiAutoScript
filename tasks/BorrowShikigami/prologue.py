"""15级起号序章新手引导流程。

复用 AutoStory 的剧情对话/过场/交互能力，补齐序章中会卡住通用脚本的环节：
1. 开场无跳过按钮的庭院对话；
2. 强制手动且带遮罩引导的三场序章战斗（基础术式、言灵·守、行动条、鬼火、暴风雪、九命猫）；
3. 庭院召唤入口与召唤屋三连新手召唤（神秘召唤 -> 勾玉召唤 -> 普通召唤 -> 返回庭院）；
4. 序章结束后的「剧情音频」扩展包弹窗、新功能开启弹窗与小白指引；
5. 直到庭院右下角卷轴解锁（_on_courtyard_main 连续两帧确认）后交回 15 级起号主流程。
"""
import time

from module.atom.click import RuleClick
from module.base.timer import Timer
from module.logger import logger
from tasks.Component.Summon.assets import SummonAssets


class PrologueMixin:
    """序章新手引导混入类，供 BorrowShikigami.ScriptTask 组合使用。"""

    def _is_prologue_completed(self, level: int | None = None) -> bool:
        """判断序章是否已完成。

        部分庭院皮肤（如狐栖归处 costume_main_17）的 I_CHECK_MAIN 锚点在 1 级开场
        就会命中，因此不能仅凭 _on_courtyard_main() 判定序章结束，必须同时确认
        探索灯笼已解锁或账号已达到 3 级及以上。
        """
        if not self._on_courtyard_main():
            return False
        if self.appear(self.I_MAIN_GOTO_EXPLORATION):
            return True
        if level is None:
            level = self._read_single_account_level()
        return level is not None and level >= 3

    def is_in_prologue(self) -> bool:
        """判断当前画面是否处于序章流程中。"""
        if self.appear(self.I_BEGINNER_EVENT_PAGE) or self.appear(self.I_BORROW_PAGE):
            return False
        level = self._read_single_account_level()
        if self._is_prologue_completed(level=level):
            return False
        if level is not None and level < 3:
            return True
        prologue_markers = (
            self.I_PROLOGUE_DIALOGUE_KOHAKU,
            self.I_PROLOGUE_DIALOGUE_SEIMEI,
            self.I_PROLOGUE_BATTLE_MANUAL,
            self.I_PROLOGUE_BATTLE_CONTINUE,
            self.I_PROLOGUE_SUMMON_ROOM,
            self.I_PROLOGUE_SUMMON_DRAW,
            self.I_PROLOGUE_SUMMON_LANTERN,
            SummonAssets.I_SM_CONFIRM,
            self.I_STORY_BACK,
            self.I_STORY_CHAT_1,
            self.I_STORY_CHAT_SKIP,
            self.I_STORY_VIDEO_SKIP,
            self.I_STORY_VIDEO_SKIP_CONFIRM,
        )
        return any(self.appear(marker) for marker in prologue_markers)

    def _read_single_account_level(self) -> int | None:
        text = self.O_ACCOUNT_LEVEL.ocr(self.device.image).strip()
        if text.isascii() and text.isdigit() and len(text) <= 2:
            level = int(text)
            if 1 <= level <= 60:
                return level
        return None

    def run_prologue(self, timeout_seconds: int = 900) -> bool:
        """执行序章引导，直到庭院右下角卷轴解锁并连续两帧确认主界面。"""
        logger.hr('Prologue', 2)
        self._prologue_summon_done = False
        self._prologue_summon_stage = 0
        self._prologue_courtyard_frames = 0
        self._reset_story_entry()
        self._reset_story_idle()
        self._story_unknown_click_at = 0

        timeout = Timer(timeout_seconds).start()
        while not timeout.reached():
            self.screenshot()
            if self._is_prologue_completed():
                self._prologue_courtyard_frames += 1
                if self._prologue_courtyard_frames >= 2:
                    logger.info('15级起号：庭院探索已解锁，序章引导完成')
                    return True
                time.sleep(0.4)
                continue
            self._prologue_courtyard_frames = 0
            self._handle_prologue_frame()
            time.sleep(0.25)

        logger.warning('15级起号：序章引导超时，本轮暂停等待重试')
        return False

    def _handle_prologue_frame(self) -> None:
        self.device.click_record_clear()

        # 1. 战斗胜利/奖励结算页
        if (self.appear(self.I_PROLOGUE_BATTLE_CONTINUE)
                or self.appear(self.I_WIN)
                or self.appear(self.I_REWARD)):
            self.click(self.C_PROLOGUE_BATTLE_DISMISS, interval=1)
            self._reset_story_idle()
            return

        # 2. 剧情动画跳过与确认
        if self._handle_story_video():
            self._reset_story_entry()
            self._reset_story_idle()
            return

        # 3. 带跳过按钮的对话优先点跳过
        if self.appear_then_click(self.I_STORY_CHAT_SKIP, interval=0.4):
            self._reset_story_entry()
            self._reset_story_idle()
            return

        # 4. 开场无跳过按钮的小白/晴明对话
        if (self.appear(self.I_PROLOGUE_DIALOGUE_KOHAKU)
                or self.appear(self.I_PROLOGUE_DIALOGUE_SEIMEI)):
            self.click(self.C_PROLOGUE_DIALOGUE_NEXT, interval=0.3)
            self._reset_story_idle()
            return

        # 5. 召唤流程（画符 -> 结果确认 -> 召唤屋按钮选择与退出）
        if self._handle_prologue_summon():
            self._reset_story_idle()
            return

        # 6. 强制手动的序章教学战斗
        if self._handle_prologue_battle():
            self._reset_story_idle()
            return

        # 7. 剧情场景内（有左上角剧情返回按钮）
        if self.appear(self.I_STORY_BACK):
            if self._click_story_entry(self.I_STORY_FIGHT):
                self._reset_story_idle()
                return
            for target in (self.I_STORY_CHAT_1, self.I_STORY_CHAT_RIGHT_EDGE, self.I_STORY_CHAT_2):
                if self._click_story_entry(target):
                    self._reset_story_idle()
                    return
            if self.appear_then_click(self.I_STORY_ONMYOJI_EYE, interval=2):
                self._reset_story_idle()
                return
            self._handle_story_idle()
            return

        # 8. 序章庭院（卷轴尚未解锁）：召唤引导优先于庭院对话气泡
        if not self._prologue_summon_done:
            if self.appear_then_click(self.I_MAIN_GOTO_SUMMON, interval=2):
                self._reset_story_entry()
                self._reset_story_idle()
                return
            if self.appear_then_click(self.I_PROLOGUE_SUMMON_LANTERN, interval=2):
                self._reset_story_entry()
                self._reset_story_idle()
                return

        if (self._click_story_entry(self.I_STORY_CHAT_1)
                or self._click_story_entry(self.I_STORY_CHAT_RIGHT_EDGE)):
            self._reset_story_idle()
            return

        self._handle_story_idle()

    def _handle_prologue_summon(self) -> bool:
        """处理序章召唤屋：神秘召唤 -> 勾玉召唤 -> 普通召唤 -> 返回庭院。"""
        if self.appear(self.I_PROLOGUE_SUMMON_DRAW):
            self.swipe(self.S_PROLOGUE_SUMMON_DRAW, interval=3)
            return True

        if self.appear_then_click(SummonAssets.I_SM_CONFIRM, interval=1.5):
            return True

        if not self.appear(self.I_PROLOGUE_SUMMON_ROOM):
            return False

        counts = self._read_summon_counts()
        if counts is not None:
            broken, mystery, jade = counts
            if mystery >= 1:
                self._prologue_summon_stage = 1
                self.click(self.C_PROLOGUE_SUMMON_MYSTERY_ICON, interval=2)
                return True
            if jade >= 100:
                self._prologue_summon_stage = 2
                self.click(self.C_PROLOGUE_SUMMON_JADE_ICON, interval=2)
                return True
            if broken >= 1:
                self._prologue_summon_stage = 3
                self.click(self.C_PROLOGUE_SUMMON_NORMAL_ICON, interval=2)
                return True
            self._prologue_summon_done = True
            self.click(self.C_PROLOGUE_SUMMON_BACK, interval=2)
            return True

        # OCR 异常时按固定顺序兜底
        stage_targets = (
            self.C_PROLOGUE_SUMMON_MYSTERY_ICON,
            self.C_PROLOGUE_SUMMON_JADE_ICON,
            self.C_PROLOGUE_SUMMON_NORMAL_ICON,
        )
        if self._prologue_summon_stage < len(stage_targets):
            target = stage_targets[self._prologue_summon_stage]
            self.click(target, interval=2.5)
            self._prologue_summon_stage += 1
            return True
        self._prologue_summon_done = True
        self.click(self.C_PROLOGUE_SUMMON_BACK, interval=2)
        return True

    def _read_summon_counts(self) -> tuple[int, int, int] | None:
        """读取召唤屋顶部破符、蓝票、勾玉数量。"""
        values = []
        for rule in (
            self.O_SUMMON_BROKEN_COUNT,
            self.O_SUMMON_MYSTERY_COUNT,
            self.O_SUMMON_JADE_COUNT,
        ):
            raw = rule.ocr(self.device.image)
            digits = ''.join(ch for ch in str(raw) if ch.isdigit())
            if not digits:
                return None
            values.append(int(digits))
        return values[0], values[1], values[2]

    def _handle_prologue_battle(self) -> bool:
        """处理序章强制手动战斗与教学引导遮罩。"""
        if not self.appear(self.I_PROLOGUE_BATTLE_MANUAL):
            return False

        # 1. 基础术式 / 冷却提示：点一技能同时关闭提示并选中一技能
        if (self.appear(self.I_PROLOGUE_TIP_BASIC_SKILL)
                or self.appear(self.I_PROLOGUE_TIP_COOLDOWN)):
            self.click(self.C_PROLOGUE_BATTLE_SKILL_1, interval=1.2)
            return True

        # 2. 释放目标提示：直接点击敌方目标
        if self.appear(self.I_PROLOGUE_TIP_SELECT_TARGET):
            self._click_prologue_enemy(interval=1.2)
            return True

        # 3. 行动条与鬼火教学遮罩：点击空白处关闭
        for tip in (
            self.I_PROLOGUE_TIP_ACTION_BAR,
            self.I_PROLOGUE_TIP_ORB_1,
            self.I_PROLOGUE_TIP_ORB_2,
            self.I_PROLOGUE_TIP_ORB_3,
        ):
            if self.appear(tip):
                self.click(self.C_PROLOGUE_BATTLE_DISMISS, interval=1)
                return True

        # 4. 言灵·守选择晴明目标
        if self.appear_then_click(self.I_PROLOGUE_SEIMEI_SHIELD_TARGET, interval=1.5):
            return True

        # 5. 引导释放晴明「言灵·守」或雪女「暴风雪」（均在二技能位）
        if self.appear(self.I_PROLOGUE_SKILL_SHIELD) or self.appear(self.I_PROLOGUE_SKILL_BLIZZARD):
            self.click(self.C_PROLOGUE_BATTLE_SKILL_2, interval=1.8)
            return True

        # 6. 常规手动回合：点击场上存活的 1 级敌方目标
        self._click_prologue_enemy(interval=1.8)
        return True

    def _click_prologue_enemy(self, interval: float = 1.5) -> bool:
        """定位敌方 1 级菱形标识并点击其下方角色身体。"""
        if self.appear(self.I_PROLOGUE_ENEMY_TARGET):
            x, y, _, _ = self.I_PROLOGUE_ENEMY_TARGET.roi_front
            body_x = min(max(x + 75, 420), 1080)
            body_y = min(max(y + 115, 160), 420)
            target = RuleClick(
                roi_front=(body_x - 16, body_y - 16, 32, 32),
                roi_back=(body_x - 16, body_y - 16, 32, 32),
                name='prologue_enemy_body',
                profile='High',
            )
            self.click(target, interval=interval)
            return True
        return False
