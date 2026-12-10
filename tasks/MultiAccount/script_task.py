# This Python file uses the following encoding: utf-8

import copy
from datetime import date, datetime, timedelta
from pathlib import Path
from time import sleep

import inflection
from pydantic import BaseModel

from module.atom.ocr import RuleOcr
from module.base.utils import load_module
from module.exception import TaskEnd, RequestHumanTakeover
from module.logger import logger
from tasks.Component.Login.service import LoginService
from tasks.Component.SwitchAccount.switch_account import SwitchAccount
from tasks.GameUi.game_ui import GameUi
from tasks.EvoZone.script_task import ScriptTask as EvoZoneTask
from tasks.EvoZone.config import UserStatus
from tasks.MultiAccount.awakening_assist import (
    AssistRecognitionFailed,
    select_first_assist,
    verify_prepare_assist,
)
from tasks.MultiAccount.costume_auto import MultiAccountCostumeManager
from tasks.Component.GeneralBattle.general_battle import BattleAction
from tasks.GameUi.default_pages import page_battle, page_battle_result, page_login, page_main, page_reward


EXIT_CONFIRM_OCR = RuleOcr(roi=(680, 390, 160, 80), area=(680, 390, 160, 80),
                           mode='Full', method='Default', keyword='确定',
                           name='daily_evo_exit_confirm')

TASK_LABELS = {
    'DailyTrifles': '每日琐事',
    'ExperienceYoukai': '经验妖怪',
    'EvoZone': '觉醒副本',
    'Hunt': '狩猎战',
    'CollectiveMissions': '集体任务',
}

TASK_COSTUME_PROBES: dict[str, tuple[str, ...]] = {
    'DailyTrifles': ('main', 'courtyard_affair'),
    'ExperienceYoukai': ('main', 'shikigami', 'battle'),
    'EvoZone': ('main', 'shikigami', 'battle'),
    'Hunt': ('main', 'shikigami', 'battle'),
    'CollectiveMissions': ('main',),
}

DAILY_TRIFLES_MODES = (
    'courtyard_affairs',
    'pickup_email',
    'summon',
    'guild_donate',
    'luck_msg',
    'store_sign',
    'sushi',
    'friend_like',
)


def _attempts_done(progress, account_key):
    # 旧记录只有确认胜场；只沿用已知完成数，不推算历史战败。
    return progress.awakening_attempts.get(account_key, progress.awakening_counts.get(account_key, 0))


def _save_debug_screenshot(device, genre: str) -> None:
    saver = getattr(device, 'save_screenshot', None)
    if callable(saver):
        saver(genre=genre, interval=0)


class DailyAccountSwitch(SwitchAccount):
    def __init__(self, config, device, to, frm=None, costume_manager: MultiAccountCostumeManager | None = None):
        super().__init__(config, device, to, frm)
        self.costume_manager = costume_manager

    def switchAccount(self):
        logger.info("start switchAccount %s-%s", self.to_account_info.character, self.to_account_info.svr)
        cur_page = self.get_current_page()

        if cur_page != page_login and cur_page != page_main and self.costume_manager is not None:
            if self.costume_manager.detect_and_apply(self.device.image, ('main',), force=True):
                cur_page = self.get_current_page()

        if cur_page != page_login and cur_page != page_main:
            self.goto_page(page_main)
            cur_page = self.get_current_page()
        if cur_page == page_main:
            self.exitGame()

        if not self.login(self.to_account_info):
            return False
        logger.info("%s login suc", self.to_account_info.character)

        if self.costume_manager is not None:
            self.costume_manager.reset_for_new_account()

        login_handler = LoginService(config=self.config, device=self.device)
        login_handler.set_specific_usr(self.to_account_info.svr)
        if self.costume_manager is not None:
            self.costume_manager.reapply_all()
        login_handler.app_handle_login()

        if self.costume_manager is not None:
            image = self.screenshot()
            self.costume_manager.detect_and_apply(image, ('main',), force=True)

        return True

    def run_general_battle(self, *args, **kwargs):
        # 切号前无法证明遗留战斗属于哪个账号，不允许通用恢复自动准备或补记胜场。
        _save_debug_screenshot(self.device, 'daily_evo_recovery')
        raise RequestHumanTakeover('多账号切号时发现遗留战斗或备战，角色未确认；已保存现场，请人工处理后重启')


class DailyEvoZoneTask(EvoZoneTask):
    """Persist completed challenges and confirmed wins separately."""

    def __init__(self, config, device, account_key):
        super().__init__(config, device)
        self.account_key = account_key
        self.assist_selected = False

    @property
    def _config(self):
        return self.config.evo_zone.model_copy(update={'invite_config': self._account().awakening_invite()})

    def _assist_options(self) -> tuple[bool, str]:
        conf = self.config.multi_account.multi_account_config
        name = (conf.evo_assist_name or '').strip()
        return bool(conf.evo_assist_enable and name), name

    def _handle_prepare(self, context, config):
        assist_enabled, assist_name = self._assist_options()
        if not assist_enabled:
            return super()._handle_prepare(context, config)
        if context.last_page in (page_battle, page_battle_result, page_reward):
            return super()._handle_prepare(context, config)
        if not getattr(self, 'assist_selected', False):
            self._run_battle_behavior_once(
                behavior_name='preset',
                action=lambda: self.switch_preset_team(config.preset_enable, config.preset_group, config.preset_team),
            )
            try:
                used, total = select_first_assist(self, assist_name=assist_name)
            except AssistRecognitionFailed:
                self._finish_evo_without_assist(f'{assist_name}协战连续3次识别失败，按协战完成处理')
            self.assist_remaining = total - used
            if self.assist_remaining == 0:
                self._finish_evo_without_assist(f'{assist_name}协战次数已用完')
            self.assist_completed = 0
            self.limit_count = min(self.limit_count, self.current_count - 1 + self.assist_remaining)
            self.assist_selected = True
        elif verify_prepare_assist(self, assist_name=assist_name) is False:
            return BattleAction.CONTINUE
        return super()._handle_prepare(context, config)

    def _finish_evo_without_assist(self, reason):
        self.device.click(x=45, y=31, control_name='daily_evo_exit_exhausted')
        for _ in range(20):
            sleep(0.5)
            self.screenshot()
            if self.ocr_appear(EXIT_CONFIRM_OCR):
                self.click(EXIT_CONFIRM_OCR, interval=0.5)
                continue
            if self.appear(self.I_FALSE):
                self.device.click(x=640, y=360, control_name='daily_evo_exit_result')
                continue
            if self.ui_reward_appear_click():
                continue
            if self.appear(self.I_EVOZONE_FIRE):
                if self.config.evo_zone.evo_zone_config.soul_buff_enable:
                    self.goto_page(page_main)
                    self.open_buff()
                    self.awake(is_open=False)
                    self.close_buff()
                progress = self.config.multi_account.multi_account_config
                progress.awakening_quota_exhausted[self.account_key] = True
                self.config.save()
                logger.info(f'{reason}，已退出备战并完成本日觉醒')
                raise TaskEnd('EvoZone')
        _save_debug_screenshot(self.device, 'daily_evo_exhausted_exit')
        raise RequestHumanTakeover(f'{reason}，但未确认退出备战，请人工处理')

    def _account(self):
        return next(account for account in self.config.multi_account.account_list
                    if '|'.join((account.account.strip(), account.character.strip(), account.svr.strip())) == self.account_key)

    def check_then_accept(self):
        return super().check_then_accept(default_accept=True)

    def run_general_battle(self, *args, **kwargs):
        self._defeat_saved = False
        result = super().run_general_battle(*args, **kwargs)
        progress = self.config.multi_account.multi_account_config
        progress.awakening_attempts[self.account_key] = _attempts_done(progress, self.account_key) + 1
        if getattr(self, 'assist_selected', False):
            self.assist_completed += 1
            if self.assist_completed >= self.assist_remaining:
                progress.awakening_quota_exhausted[self.account_key] = True
        if result:
            progress.awakening_counts[self.account_key] = progress.awakening_counts.get(self.account_key, 0) + 1
        self.config.save()
        logger.info(f'多账号觉醒已挑战{progress.awakening_attempts[self.account_key]}次，'
                    f'确认胜利{progress.awakening_counts.get(self.account_key, 0)}次；战败占用挑战次数')
        return result

    def _handle_result(self, context, config):
        if not getattr(self, '_defeat_saved', False) and self.appear(self.I_FALSE, threshold=0.8):
            _save_debug_screenshot(self.device, 'daily_evo_defeat')
            self._defeat_saved = True
            logger.warning('觉醒战败画面已保存到 log/screenshots，按剩余挑战次数继续')
        return super()._handle_result(context, config)


class ScriptTask(GameUi):
    """Run the fixed daily queue for each configured account in order."""

    DAILY_TASKS = ('DailyTrifles', 'ExperienceYoukai', 'EvoZone', 'Hunt', 'CollectiveMissions')

    def run(self):
        self.retry_at = None
        self._costume_manager = MultiAccountCostumeManager(self.config)
        self._costume_manager.restore_original_from_progress()
        self._costume_manager.backup_original_to_progress()
        try:
            self._run_multi_account()
        finally:
            self._costume_manager.restore_original_from_progress()

    def _run_multi_account(self):
        self._restore_evo_settings()
        progress = self.config.multi_account.multi_account_config
        if progress.progress_date != date.today().isoformat():
            progress.progress_date = date.today().isoformat()
            progress.completed_tasks = {}
            progress.awakening_counts = {}
            progress.awakening_attempts = {}
            progress.awakening_quota_exhausted = {}
            progress.daily_trifles_done = {}
            progress.active_task_key = ''
            self.config.save()
        config = self.config.multi_account
        selection = config.multi_account_config
        daily_tasks = tuple(
            name for name in self.DAILY_TASKS
            if getattr(selection, inflection.underscore(name))
        )
        if not daily_tasks:
            logger.warning('多账号日常未选择任务，按失败间隔重试')
            self._finish(success=False)
        accounts = [
            (index, account.model_copy())
            for index, account in enumerate(config.account_list)
            if account.enable and account.is_valid()
        ]
        if not accounts:
            logger.warning('MultiAccount: no valid account configured')
            self._finish(success=False)

        hunt_open, hunt_retry_at = (True, None)
        if 'Hunt' in daily_tasks:
            hunt_open, hunt_retry_at = self._check_hunt_window()
            if not hunt_open:
                self.retry_at = hunt_retry_at
                logger.info(f'狩猎战暂未开放（预计 {hunt_retry_at}），本轮不因狩猎战切号')
        runnable_tasks = daily_tasks if hunt_open else tuple(t for t in daily_tasks if t != 'Hunt')

        failed_accounts = []
        switched_any = False
        current_account_key = None
        for account_index, account in accounts:
            account_key = '|'.join((account.account.strip(), account.character.strip(), account.svr.strip()))
            completed = self.config.multi_account.multi_account_config.completed_tasks.get(account_key, [])
            progress = self.config.multi_account.multi_account_config
            if ('EvoZone' in completed and not progress.awakening_quota_exhausted.get(account_key, False) and
                    (account_key in progress.awakening_attempts or account_key in progress.awakening_counts) and
                    _attempts_done(progress, account_key) < account.evo_count):
                completed.remove('EvoZone')
                self.config.save()
            if all(name in completed for name in daily_tasks):
                logger.info(
                    f'MultiAccount: skip completed account '
                    f'{account.character}-{account.svr}'
                )
                continue
            if not runnable_tasks or all(name in completed for name in runnable_tasks):
                logger.info(
                    f'MultiAccount: 跳过账号 {account.character}-{account.svr}（仅剩未到开放时间的狩猎战）'
                )
                continue

            logger.hr(
                f'MultiAccount login {account.character}-{account.svr}',
                level=2,
            )
            if not DailyAccountSwitch(
                self.config,
                self.device,
                account,
                costume_manager=self._costume_manager,
            ).switchAccount():
                logger.warning(
                    f'MultiAccount: switch failed for '
                    f'{account.character}-{account.svr}'
                )
                failed_accounts.append(account.character)
                break
            switched_any = True
            current_account_key = account_key

            for task_name in runnable_tasks:
                completed = self.config.multi_account.multi_account_config.completed_tasks.get(account_key, [])
                if task_name in completed:
                    continue
                if not self._run_task(task_name, account_key):
                    logger.warning(
                        f'MultiAccount: {account.character}-{account.svr} '
                        f'{TASK_LABELS.get(task_name, task_name)} 保留待办，继续后续任务'
                    )
                    if self.goto_page(page_main) is False:
                        failed_accounts.append(account.character)
                        break
                    continue
                progress = self.config.multi_account.multi_account_config
                progress.completed_tasks.setdefault(account_key, []).append(task_name)
                progress.active_task_key = ''
                self.config.save()
            if failed_accounts:
                break

            completed = self.config.multi_account.multi_account_config.completed_tasks.get(account_key, [])
            account_pending = [name for name in daily_tasks if name not in completed]
            if account_pending:
                logger.warning(
                    f'MultiAccount: account {account.character}-{account.svr} '
                    f'has pending tasks: {", ".join(account_pending)}'
                )
                continue

            current_account = self.config.multi_account.account_list[account_index]
            current_account.last_complete_time = datetime.now()
            self.config.save()
            logger.info(
                f'MultiAccount: completed account '
                f'{account.character}-{account.svr}'
            )

        restore_main = self.config.multi_account.multi_account_config.restore_main_account
        main_account = next(
            (
                account
                for _, account in accounts
                if account.is_main
            ),
            accounts[0][1],
        )
        main_key = (
            '|'.join((main_account.account.strip(), main_account.character.strip(), main_account.svr.strip()))
            if main_account is not None else ''
        )
        if restore_main and main_account is not None and switched_any and current_account_key != main_key:
            logger.info(
                f'MultiAccount: restore main account '
                f'{main_account.character}-{main_account.svr}'
            )
            if not DailyAccountSwitch(
                self.config,
                self.device,
                main_account,
                costume_manager=self._costume_manager,
            ).switchAccount():
                logger.warning('MultiAccount: failed to restore main account')
                failed_accounts.append(main_account.character)
        elif restore_main and main_account is not None:
            logger.info(
                f'MultiAccount: 当前已在主账号或本轮未切号，跳过切回主账号 '
                f'{main_account.character}-{main_account.svr}'
            )

        pending_tasks = self._collect_pending_tasks(accounts, daily_tasks)
        if pending_tasks:
            self._notify_pending_tasks(pending_tasks)
        non_hunt_pending = any(
            any(task != 'Hunt' for task in tasks)
            for tasks in pending_tasks.values()
        )
        if failed_accounts or non_hunt_pending:
            now = datetime.now()
            candidates = [now + timedelta(minutes=10)]
            if self.retry_at is not None and self.retry_at > now:
                candidates.append(self.retry_at)
            self.retry_at = min(candidates)
        elif hunt_retry_at is not None:
            self.retry_at = hunt_retry_at
        success = not failed_accounts and not pending_tasks
        self._finish(success=success)

    def _collect_pending_tasks(self, accounts, daily_tasks) -> dict[str, list[str]]:
        progress = self.config.multi_account.multi_account_config
        pending = {}
        for _, account in accounts:
            account_key = '|'.join((account.account.strip(), account.character.strip(), account.svr.strip()))
            completed = progress.completed_tasks.get(account_key, [])
            tasks = [name for name in daily_tasks if name not in completed]
            if tasks:
                pending[f'{account.character}-{account.svr}'] = tasks
        return pending

    def _notify_pending_tasks(self, pending_tasks: dict[str, list[str]]) -> None:
        lines = [
            f'{account}: {"、".join(TASK_LABELS.get(task, task) for task in tasks)}'
            for account, tasks in pending_tasks.items()
        ]
        content = '以下任务未完成，已保留待办：\n' + '\n'.join(lines)
        if self.config.notifier.push(title='日常待办', content=content):
            logger.info('MultiAccount: pending task notification sent')
        else:
            logger.warning('MultiAccount: pending task notification failed or disabled')

    def _run_task(self, task_name: str, account_key: str) -> bool:
        module_path = Path.cwd() / 'tasks' / task_name / 'script_task.py'
        logger.hr(f'MultiAccount run task {task_name}', level=3)
        progress = self.config.multi_account.multi_account_config
        task_key = f'{progress.progress_date}|{account_key}|{task_name}'
        if progress.active_task_key != task_key:
            self._reset_task_progress(task_name)
            progress.active_task_key = task_key
            self.config.save()
        if task_name == 'DailyTrifles':
            self._restore_daily_trifles_progress(account_key)
        task_module = load_module(
            f'multi_account_{task_name.lower()}',
            str(module_path),
        )
        child = (DailyEvoZoneTask(self.config, self.device, account_key) if task_name == 'EvoZone'
                 else task_module.ScriptTask(config=self.config, device=self.device))
        self._costume_manager.reapply_all()
        self._costume_manager.attach_to_task(child, TASK_COSTUME_PROBES.get(task_name, ('main',)))
        if task_name == 'Hunt':
            child.con_time = self.config.hunt.hunt_time
            try:
                ready = child.check_datetime()
            except TaskEnd:
                ready = False
            if not ready:
                self.retry_at = self.config.hunt.scheduler.next_run
                logger.info('狩猎战暂不可执行，保留当前账号进度，等待下次开放')
                return False

        overriding_evo = task_name == 'EvoZone'
        if task_name == 'EvoZone':
            progress = self.config.multi_account.multi_account_config
            done = _attempts_done(progress, account_key)
            account = next(a for a in self.config.multi_account.account_list
                           if '|'.join((a.account.strip(), a.character.strip(), a.svr.strip())) == account_key)
            target = account.evo_count
            if done >= target:
                return True
            role = UserStatus(account.evo_role.value)
            if role == UserStatus.LEADER and not account.awakening_invite().friend_list_v:
                logger.warning('多账号觉醒队长未配置邀请好友，保留进度')
                return False
            settings = self.config.evo_zone.evo_zone_config
            dumped = settings.model_dump(mode='json')
            original = {
                name: dumped[name]
                for name in ('limit_count', 'stop_when_meta_demon_ticket_full', 'user_status', 'layer', 'soul_buff_enable')
                if name in dumped
            }
            original['continuous_battle'] = self.config.evo_zone.general_battle_config.continuous_battle
            original['lock_team_enable'] = self.config.evo_zone.general_battle_config.lock_team_enable
            self.config.multi_account.multi_account_config.evo_original_settings = original
            self.config.save()
            settings.limit_count = target - done
            if hasattr(settings, 'stop_when_meta_demon_ticket_full'):
                settings.stop_when_meta_demon_ticket_full = False
            settings.user_status = role
            settings.layer = account.evo_layer
            settings.soul_buff_enable = account.evo_soul_buff_enable
            self.config.evo_zone.general_battle_config.continuous_battle = False
            if progress.evo_assist_enable:
                self.config.evo_zone.general_battle_config.lock_team_enable = False
            self.config.save()

        failed = False
        original_schedule = child.set_next_run

        def record_schedule(*args, **kwargs):
            nonlocal failed
            failed = failed or kwargs.get('success') is False
            return original_schedule(*args, **kwargs)

        child.set_next_run = record_schedule
        try:
            child.run()
        except TaskEnd:
            pass
        finally:
            if task_name == 'DailyTrifles':
                self._save_daily_trifles_progress(account_key)
            if overriding_evo:
                self._restore_evo_settings()
            self._ensure_task_scheduled(task_name)
        if task_name == 'EvoZone':
            progress = self.config.multi_account.multi_account_config
            return (_attempts_done(progress, account_key) >= account.evo_count or
                    progress.awakening_quota_exhausted.get(account_key, False))
        return not failed

    def _restore_evo_settings(self):
        progress = self.config.multi_account.multi_account_config
        original = progress.evo_original_settings
        if not original:
            return
        evo_conf = self.config.evo_zone.evo_zone_config
        for name in ('limit_count', 'stop_when_meta_demon_ticket_full', 'user_status'):
            if name not in original or not hasattr(evo_conf, name):
                continue
            value = UserStatus(original[name]) if name == 'user_status' else original[name]
            setattr(evo_conf, name, value)
        if 'continuous_battle' in original:
            self.config.evo_zone.general_battle_config.continuous_battle = original['continuous_battle']
        # Older interruption snapshots do not contain these settings.
        if 'layer' in original:
            from tasks.EvoZone.config import Layer
            evo_conf.layer = Layer(original['layer'])
        if 'soul_buff_enable' in original:
            evo_conf.soul_buff_enable = original['soul_buff_enable']
        if 'lock_team_enable' in original:
            self.config.evo_zone.general_battle_config.lock_team_enable = original['lock_team_enable']
        progress.evo_original_settings = {}
        self.config.save()

    def _check_hunt_window(self) -> tuple[bool, datetime | None]:
        hunt = getattr(self.config, 'hunt', None)
        if hunt is None:
            return True, None
        module_path = Path.cwd() / 'tasks' / 'Hunt' / 'script_task.py'
        task_module = load_module('multi_account_hunt_check', str(module_path))
        child = task_module.ScriptTask(config=self.config, device=self.device)
        child.con_time = hunt.hunt_time
        try:
            ready = bool(child.check_datetime())
        except TaskEnd:
            ready = False
        return (True, None) if ready else (False, hunt.scheduler.next_run)

    def _restore_daily_trifles_progress(self, account_key: str) -> None:
        daily_trifles = getattr(self.config, 'daily_trifles', None)
        if daily_trifles is None:
            return
        done_modes = self.config.multi_account.multi_account_config.daily_trifles_done.get(account_key, [])
        if not done_modes:
            return
        now = datetime.now()
        for mode in done_modes:
            dt_attr = f'{mode}_dt'
            if hasattr(daily_trifles.done_record, dt_attr):
                setattr(daily_trifles.done_record, dt_attr, now)
            if mode == 'guild_donate':
                daily_trifles.done_record.guild_donate_finish = True
        self.config.save()

    def _save_daily_trifles_progress(self, account_key: str) -> None:
        daily_trifles = getattr(self.config, 'daily_trifles', None)
        if daily_trifles is None:
            return
        done_modes = [
            mode for mode in DAILY_TRIFLES_MODES
            if daily_trifles.today_is_done(mode)
        ]
        progress = self.config.multi_account.multi_account_config
        progress.daily_trifles_done[account_key] = done_modes
        self.config.save()

    def _reset_task_progress(self, task_name: str) -> None:
        """Reset hidden runtime progress while preserving user settings."""
        key = inflection.underscore(task_name)
        task_object = getattr(self.config.model, key, None)
        if isinstance(task_object, BaseModel):
            self._reset_hidden_progress(task_object)

    def _reset_hidden_progress(self, model: BaseModel) -> None:
        hidden = model.model_dump(context={'hide': True})
        default_model = model.__class__()
        for field_name in model.model_fields:
            if field_name not in hidden:
                continue
            if hidden[field_name] == 0xABCDEF:
                setattr(
                    model,
                    field_name,
                    copy.deepcopy(getattr(default_model, field_name)),
                )
                continue
            field_value = getattr(model, field_name, None)
            if isinstance(field_value, BaseModel):
                self._reset_hidden_progress(field_value)

    def _ensure_task_scheduled(self, task_name: str) -> None:
        """Prevent a finished child task from running again in the scheduler."""
        key = inflection.underscore(task_name)
        task_object = getattr(self.config.model, key, None)
        scheduler = getattr(task_object, 'scheduler', None)
        if scheduler is not None and scheduler.next_run <= datetime.now():
            self.set_next_run(
                task=task_name,
                success=True,
                finish=True,
            )

    def _finish(self, success: bool):
        if not success:
            self.set_next_run(task='MultiAccount', server=False,
                              target=self.retry_at or datetime.now() + timedelta(minutes=10))
            raise TaskEnd('MultiAccount')
        self.set_next_run(
            task='MultiAccount',
            success=success,
            finish=True,
        )
        raise TaskEnd('MultiAccount')
