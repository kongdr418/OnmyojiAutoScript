"""15级起号序章引导：弹窗关闭、手动教学战斗、三连召唤与主流程接入回归校验。"""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from tasks.BorrowShikigami.assets import BorrowShikigamiAssets
from tasks.BorrowShikigami.child_tasks import (
    LevelingBattleMixin, handle_leveling_popup, is_beginner_courtyard_main, register_beginner_battle,
    register_beginner_main,
)
from tasks.BorrowShikigami.script_task import FirstChapterTask, ScriptTask
from tasks.Component.GeneralBattle.general_battle import BattleAction, GeneralBattle
from tasks.Component.Summon.assets import SummonAssets
from tasks.Exploration.config import ExplorationLevel
from tasks.ExplorationFight.script_task import ScriptTask as ExplorationFightTask
from tasks.GameUi.assets import GameUiAssets
from tasks.GameUi.page import Page, page_battle, page_main


def _make_task(*, appear_rules=()):
    active = set(appear_rules)
    task = object.__new__(ScriptTask)
    task.device = SimpleNamespace(image=None, click_record_clear=Mock())
    task.appear = Mock(side_effect=lambda rule: rule in active)
    task.click = Mock()
    task.swipe = Mock()

    def _appear_then_click(rule, action=None, interval=0):
        if rule not in active:
            return False
        task.click(action if action is not None else rule, interval=interval)
        return True

    task.appear_then_click = Mock(side_effect=_appear_then_click)
    task._handle_story_video = Mock(return_value=False)
    task._click_story_entry = Mock(return_value=False)
    task._handle_story_idle = Mock()
    task._reset_story_entry = Mock()
    task._reset_story_idle = Mock()
    task._on_courtyard_main = Mock(return_value=False)
    task._prologue_summon_done = False
    task._prologue_summon_stage = 0
    return task


class BorrowShikigamiPrologueChecks(unittest.TestCase):
    def test_audio_pack_popup_is_cancelled_by_leveling_popup_handler(self):
        task = _make_task(appear_rules=(BorrowShikigamiAssets.I_AUDIO_PACK_POPUP,))
        self.assertTrue(handle_leveling_popup(task))
        task.click.assert_called_once_with(BorrowShikigamiAssets.C_AUDIO_PACK_CANCEL, interval=1)

    def test_opening_dialogue_without_skip_advances_via_dialogue_click(self):
        task = _make_task(appear_rules=(BorrowShikigamiAssets.I_PROLOGUE_DIALOGUE_KOHAKU,))
        task._handle_prologue_frame()
        task.click.assert_called_once_with(BorrowShikigamiAssets.C_PROLOGUE_DIALOGUE_NEXT, interval=0.3)

    def test_dialogue_with_skip_prioritizes_skip_button(self):
        task = _make_task(appear_rules=(
            BorrowShikigamiAssets.I_PROLOGUE_DIALOGUE_KOHAKU,
            ScriptTask.I_STORY_CHAT_SKIP,
        ))
        task._handle_prologue_frame()
        task.click.assert_called_once_with(ScriptTask.I_STORY_CHAT_SKIP, interval=0.4)

    def test_prologue_battle_handles_tips_guided_skills_and_enemy_target(self):
        # 基础术式提示 -> 点一技能
        task = _make_task(appear_rules=(
            BorrowShikigamiAssets.I_PROLOGUE_BATTLE_MANUAL,
            BorrowShikigamiAssets.I_PROLOGUE_TIP_BASIC_SKILL,
        ))
        task._handle_prologue_frame()
        task.click.assert_called_once_with(BorrowShikigamiAssets.C_PROLOGUE_BATTLE_SKILL_1, interval=1.2)

        # 鬼火提示 -> 点空白关闭
        task = _make_task(appear_rules=(
            BorrowShikigamiAssets.I_PROLOGUE_BATTLE_MANUAL,
            BorrowShikigamiAssets.I_PROLOGUE_TIP_ORB_1,
        ))
        task._handle_prologue_frame()
        task.click.assert_called_once_with(BorrowShikigamiAssets.C_PROLOGUE_BATTLE_DISMISS, interval=1)

        # 言灵·守指向晴明 -> 点蓝色护盾目标
        task = _make_task(appear_rules=(
            BorrowShikigamiAssets.I_PROLOGUE_BATTLE_MANUAL,
            BorrowShikigamiAssets.I_PROLOGUE_SEIMEI_SHIELD_TARGET,
        ))
        task._handle_prologue_frame()
        task.click.assert_called_once_with(BorrowShikigamiAssets.I_PROLOGUE_SEIMEI_SHIELD_TARGET, interval=1.5)

        # 雪女暴风雪引导 -> 点二技能
        task = _make_task(appear_rules=(
            BorrowShikigamiAssets.I_PROLOGUE_BATTLE_MANUAL,
            BorrowShikigamiAssets.I_PROLOGUE_SKILL_BLIZZARD,
        ))
        task._handle_prologue_frame()
        task.click.assert_called_once_with(BorrowShikigamiAssets.C_PROLOGUE_BATTLE_SKILL_2, interval=1.8)

        # 常规手动回合 -> 根据敌方1级菱形标识点击角色身体
        task = _make_task(appear_rules=(
            BorrowShikigamiAssets.I_PROLOGUE_BATTLE_MANUAL,
            BorrowShikigamiAssets.I_PROLOGUE_ENEMY_TARGET,
        ))
        task._handle_prologue_frame()
        clicked_rule = task.click.call_args.args[0]
        self.assertEqual(clicked_rule.name, 'prologue_enemy_body')

    def test_prologue_summon_follows_mystery_jade_normal_and_back(self):
        # 画符界面 -> 滑动
        task = _make_task(appear_rules=(BorrowShikigamiAssets.I_PROLOGUE_SUMMON_DRAW,))
        task._handle_prologue_frame()
        task.swipe.assert_called_once_with(BorrowShikigamiAssets.S_PROLOGUE_SUMMON_DRAW, interval=3)

        # 召唤结果页 -> 确定
        task = _make_task(appear_rules=(SummonAssets.I_SM_CONFIRM,))
        task._handle_prologue_frame()
        task.click.assert_called_once_with(SummonAssets.I_SM_CONFIRM, interval=1.5)

        # 召唤屋按顶部剩余次数依次执行：神秘 -> 勾玉 -> 普通 -> 返回庭院
        steps = [
            ((1, 1, 100), BorrowShikigamiAssets.C_PROLOGUE_SUMMON_MYSTERY_ICON, False),
            ((1, 0, 100), BorrowShikigamiAssets.C_PROLOGUE_SUMMON_JADE_ICON, False),
            ((1, 0, 0), BorrowShikigamiAssets.C_PROLOGUE_SUMMON_NORMAL_ICON, False),
            ((0, 0, 0), BorrowShikigamiAssets.C_PROLOGUE_SUMMON_BACK, True),
        ]
        for counts, expected_target, expected_done in steps:
            with self.subTest(counts=counts):
                task = _make_task(appear_rules=(
                    BorrowShikigamiAssets.I_PROLOGUE_SUMMON_ROOM,
                ))
                task._read_summon_counts = Mock(return_value=counts)
                task._handle_prologue_frame()
                self.assertEqual(task.click.call_args.args[0], expected_target)
                self.assertEqual(task._prologue_summon_done, expected_done)

    def test_run_leveling_invokes_prologue_before_story_when_courtyard_unlocked_later(self):
        task = _make_task()
        task.screenshot = Mock()
        task._on_courtyard_main = Mock(side_effect=[False, True])
        task.is_in_prologue = Mock(return_value=True)
        task.run_prologue = Mock(return_value=True)
        task.read_account_level = Mock(return_value=3)
        task.ensure_level_seven = Mock(return_value=True)
        task.borrow_ubume = Mock(return_value=True)
        task.finish_leveling = Mock(return_value=True)

        self.assertTrue(task.run_leveling())
        task.run_prologue.assert_called_once()
        task.ensure_level_seven.assert_called_once()
        task.borrow_ubume.assert_called_once()
        task.finish_leveling.assert_called_once()

    def test_non_default_courtyard_skin_at_level_1_still_enters_prologue(self):
        # 狐栖归处等皮肤在 1 级序章庭院也会命中 I_CHECK_MAIN，不能误判为序章已完成
        task = _make_task()
        task._on_courtyard_main = Mock(return_value=True)
        task._read_single_account_level = Mock(return_value=1)
        self.assertFalse(task._is_prologue_completed())
        self.assertTrue(task.is_in_prologue())

        # 序章完成后探索灯笼解锁且账号 3 级 -> 判定序章已完成
        task_done = _make_task(appear_rules=(ScriptTask.I_MAIN_GOTO_EXPLORATION,))
        task_done._on_courtyard_main = Mock(return_value=True)
        task_done._read_single_account_level = Mock(return_value=3)
        self.assertTrue(task_done._is_prologue_completed())
        self.assertFalse(task_done.is_in_prologue())

    def test_beginner_battle_recognizes_manual_marker_and_switches_to_auto(self):
        # page_battle 识别器需先用 I_EXIT 快速过滤非战斗页（不触发 OCR），战斗页内单次 OCR 兼容“自动/手动”
        page_copy = Page(ScriptTask.I_BATTLE_INFO)
        non_battle_task = _make_task(appear_rules=())
        non_battle_task.navigator = SimpleNamespace(resolve_page=Mock(return_value=page_copy))
        register_beginner_battle(non_battle_task)
        non_battle_task.navigator.resolve_page.assert_called_once_with(page_battle)

        original_auto_ocr = ScriptTask.O_BATTLE_AUTO.ocr
        auto_ocr_mock = Mock(return_value='手动')
        ScriptTask.O_BATTLE_AUTO.ocr = auto_ocr_mock
        try:
            self.assertFalse(page_copy.recognizer.evaluate(non_battle_task))
            auto_ocr_mock.assert_not_called()

            task = _make_task(appear_rules=(ScriptTask.I_EXIT,))
            self.assertTrue(page_copy.recognizer.evaluate(task))
            auto_ocr_mock.assert_called_once()
        finally:
            ScriptTask.O_BATTLE_AUTO.ocr = original_auto_ocr

        # 剧情战斗进入 page_battle 后检测到“手动”应立即点击切换为自动，确认“自动”和“2倍速”后不再重复 OCR
        original_hand_ocr = ScriptTask.O_BATTLE_HAND.ocr
        original_speed_ocr = BorrowShikigamiAssets.O_BATTLE_SPEED_1.ocr
        hand_mock = Mock(side_effect=['手动', '自动'])
        speed_mock = Mock(side_effect=[1, 2])
        ScriptTask.O_BATTLE_HAND.ocr = hand_mock
        BorrowShikigamiAssets.O_BATTLE_SPEED_1.ocr = speed_mock
        try:
            task.click = Mock(return_value=True)
            self.assertEqual(task._handle_in_battle(None, None), BattleAction.CONTINUE)
            task.click.assert_called_once_with(ScriptTask.O_BATTLE_HAND, interval=0.8)

            # 第二帧：确认“自动”并检测到“1倍速”-> 点击切 2 倍速
            task.click.reset_mock()
            self.assertEqual(task._handle_in_battle(None, None), BattleAction.CONTINUE)
            self.assertTrue(task._beginner_auto_confirmed)
            task.click.assert_called_once_with(BorrowShikigamiAssets.O_BATTLE_SPEED_1, interval=1)

            # 第三帧：不再 OCR 手动/自动，确认“2倍速”后置位
            task.click.reset_mock()
            original_super = GeneralBattle._handle_in_battle
            GeneralBattle._handle_in_battle = Mock(return_value=BattleAction.CONTINUE)
            try:
                self.assertEqual(task._handle_in_battle(None, None), BattleAction.CONTINUE)
                self.assertTrue(task._beginner_speed_confirmed)
                self.assertEqual(hand_mock.call_count, 2)
                self.assertEqual(speed_mock.call_count, 2)

                # 第四帧：两者均已确认，完全不再触发 OCR
                self.assertEqual(task._handle_in_battle(None, None), BattleAction.CONTINUE)
                self.assertEqual(hand_mock.call_count, 2)
                self.assertEqual(speed_mock.call_count, 2)
            finally:
                GeneralBattle._handle_in_battle = original_super

            # LevelingBattleMixin 同样支持手动切自动
            class _DummyBattle(LevelingBattleMixin, GeneralBattle):
                pass

            mixin_task = object.__new__(_DummyBattle)
            mixin_task.device = SimpleNamespace(image=None)
            mixin_task.click = Mock(return_value=True)
            ScriptTask.O_BATTLE_HAND.ocr = Mock(return_value='手动')
            self.assertEqual(mixin_task._handle_in_battle(None, None), BattleAction.CONTINUE)
            mixin_task.click.assert_called_once_with(_DummyBattle.O_BATTLE_HAND, interval=0.8)
        finally:
            ScriptTask.O_BATTLE_HAND.ocr = original_hand_ocr
            BorrowShikigamiAssets.O_BATTLE_SPEED_1.ocr = original_speed_ocr

    def test_beginner_main_fallback_recognizes_occluded_courtyard_at_level_15_plus(self):
        # 15级后庭院灯笼被“新”角标或横幅遮挡导致 I_CHECK_MAIN 失效时，可通过活动入口+等级识别庭院
        page_copy = Page(GameUiAssets.I_CHECK_MAIN)
        task = _make_task(appear_rules=(GameUiAssets.I_ACT_LIST_EXPAND,))
        task.navigator = SimpleNamespace(resolve_page=Mock(return_value=page_copy))
        register_beginner_main(task)
        task.navigator.resolve_page.assert_called_once_with(page_main)

        original_ocr = BorrowShikigamiAssets.O_ACCOUNT_LEVEL.ocr
        BorrowShikigamiAssets.O_ACCOUNT_LEVEL.ocr = Mock(return_value='17')
        try:
            self.assertTrue(is_beginner_courtyard_main(task))
            self.assertTrue(page_copy.recognizer.evaluate(task))
        finally:
            BorrowShikigamiAssets.O_ACCOUNT_LEVEL.ocr = original_ocr

    def test_exploration_chapter_prefers_fourth_and_falls_back_to_third(self):
        def _make_exp_task(ocr_texts):
            exp_task = object.__new__(FirstChapterTask)
            exp_task.fallback_chapters = (ExplorationLevel.EXPLORATION_4, ExplorationLevel.EXPLORATION_3)
            exp_task.device = SimpleNamespace(image=None)
            exp_task.screenshot = Mock()
            exp_task.appear = Mock(return_value=False)
            exp_task.click_ui_confirm = Mock(return_value=False)
            exp_task.appear_then_click = Mock(return_value=False)
            exp_task.swipe = Mock()
            exp_task._config = SimpleNamespace(
                exploration_config=SimpleNamespace(exploration_level=ExplorationLevel.EXPLORATION_4),
            )
            exp_task.O_E_EXPLORATION_LEVEL_NUMBER = SimpleNamespace(
                detect_and_ocr=Mock(return_value=[SimpleNamespace(ocr_text=t) for t in ocr_texts]),
            )
            return exp_task

        original_open = ExplorationFightTask.open_expect_level
        ExplorationFightTask.open_expect_level = Mock(return_value=True)
        try:
            # OCR 识别到第四章 -> 保持刷第四章
            task_4 = _make_exp_task(['第一章', '第二章', '第三章', '第四章'])
            self.assertTrue(task_4.open_expect_level())
            self.assertEqual(task_4._config.exploration_config.exploration_level, ExplorationLevel.EXPLORATION_4)

            # OCR 未识别到第四章 -> 回退刷第三章
            task_3 = _make_exp_task(['第一章', '第二章', '第三章'])
            self.assertTrue(task_3.open_expect_level())
            self.assertEqual(task_3._config.exploration_config.exploration_level, ExplorationLevel.EXPLORATION_3)
        finally:
            ExplorationFightTask.open_expect_level = original_open

    def test_deploy_ubume_unlocks_swipes_prepares_and_relocks(self):
        exp_task = object.__new__(FirstChapterTask)
        exp_task._deploy_ubume_pending = True
        exp_task._relock_after_deploy = False
        exp_task._deploy_missing_timer = None
        exp_task.click = Mock()
        exp_task.swipe = Mock()

        def _set_active(*rules):
            active = set(rules)
            exp_task.appear = Mock(side_effect=lambda rule: rule in active)
            exp_task.appear_then_click = Mock(side_effect=lambda rule, interval=0: rule in active)

        # 1. 探索页先取消锁定固定阵容
        _set_active(FirstChapterTask.I_EXP_LOCK)
        self.assertTrue(exp_task.ensure_exploration_team_locked())
        exp_task.appear_then_click.assert_called_once_with(FirstChapterTask.I_EXP_LOCK, interval=1)

        # 2. 准备页点击我方蓝色区域打开换人界面
        _set_active()
        self.assertEqual(exp_task._handle_prepare(None, None), BattleAction.CONTINUE)
        exp_task.click.assert_called_once_with(BorrowShikigamiAssets.C_PREPARE_TEAM_AREA, interval=1.5)

        # 3. 换人界面识别到“援”角标后拖动待宵姑获鸟到中位
        _set_active(BorrowShikigamiAssets.I_DEPLOY_TRAY_OPEN, BorrowShikigamiAssets.I_DEPLOY_UBUME_ASSIST)
        self.assertEqual(exp_task._handle_prepare(None, None), BattleAction.CONTINUE)
        self.assertEqual(exp_task.swipe.call_count, 1)
        self.assertEqual(exp_task.swipe.call_args.args[0].name, 'deploy_ubume_swipe')

        # 4. 确认姑获鸟已上阵后点击准备，并标记战后重新锁定
        _set_active(BorrowShikigamiAssets.I_DEPLOY_UBUME_DEPLOYED, FirstChapterTask.I_PREPARE_HIGHLIGHT)
        self.assertEqual(exp_task._handle_prepare(None, None), BattleAction.CONTINUE)
        self.assertFalse(exp_task._deploy_ubume_pending)
        self.assertTrue(exp_task._relock_after_deploy)
        exp_task.appear_then_click.assert_called_once_with(FirstChapterTask.I_PREPARE_HIGHLIGHT, interval=0.8)

        # 5. 战后回到探索页重新锁定固定阵容
        _set_active(FirstChapterTask.I_EXP_UNLOCK)
        self.assertTrue(exp_task.ensure_exploration_team_locked())
        exp_task.appear_then_click.assert_called_once_with(FirstChapterTask.I_EXP_UNLOCK, interval=1)
        _set_active(FirstChapterTask.I_EXP_LOCK)
        self.assertFalse(exp_task.ensure_exploration_team_locked())
        self.assertFalse(exp_task._relock_after_deploy)


if __name__ == '__main__':
    unittest.main()
