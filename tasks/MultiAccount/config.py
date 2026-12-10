# This Python file uses the following encoding: utf-8

import sys
from typing import Any, Dict
from enum import Enum

from pydantic import Field, SerializationInfo, ValidationError, model_serializer, model_validator

from tasks.Component.SwitchAccount.switch_account_config import AccountInfo
from tasks.Component.GeneralInvite.config_invite import InviteConfig, FindMode
from tasks.EvoZone.config import Layer
from tasks.Component.config_base import Time, MultiLine
from tasks.Component.config_base import ConfigBase, DateTime, dynamic_hide
from tasks.Component.config_scheduler import Scheduler


class AwakeningRole(str, Enum):
    ALONE = 'alone'
    LEADER = 'leader'
    MEMBER = 'member'


class MultiAccountInfo(AccountInfo):
    character: str = Field(default='', title='角色名', description='character_help')
    svr: str = Field(default='', title='服务器', description='svr_help')
    account: str = Field(default='', title='登录账号', description='account_help')
    account_alias: str = Field(default='', title='账号别名', description='account_alias_help')
    apple_or_android: bool = Field(default=True, title='安卓平台', description='apple_or_android_help')
    last_complete_time: DateTime = Field(default=DateTime.fromisoformat('2023-01-01 00:00:00'), title='上次完成时间')
    enable: bool = Field(default=True, title='启用账号')
    is_main: bool = Field(default=False, title='主账号')
    evo_count: int = Field(default=15, ge=1, title='觉醒挑战次数')
    evo_layer: Layer = Field(default=Layer.TEN, title='觉醒层数')
    evo_soul_buff_enable: bool = Field(default=False, title='开启觉醒加成')
    evo_role: AwakeningRole = Field(default=AwakeningRole.ALONE, title='觉醒身份')
    friend_list: MultiLine = Field(default='', title='觉醒邀请好友', description='invite_friend_list_help')
    find_mode: FindMode = Field(default=FindMode.AUTO_FIND, description='find_mode_help')
    wait_time: Time = Field(default=Time(minute=2), description='wait_time_help')
    default_invite: bool = Field(default=True, description='default_invite_help')

    def awakening_invite(self):
        return InviteConfig(friend_list=self.friend_list, find_mode=self.find_mode,
                            wait_time=self.wait_time, default_invite=self.default_invite)


class MultiAccountTaskConfig(ConfigBase):
    account_count: int = Field(default=1, ge=1, title='账号数量')
    restore_main_account: bool = Field(default=True, title='完成后切回主账号', description='restore_main_account_help')
    daily_trifles: bool = Field(default=True, title='每日琐事')
    experience_youkai: bool = Field(default=False, title='经验妖怪')
    evo_zone: bool = Field(default=True, title='觉醒副本')
    evo_assist_enable: bool = Field(default=False, title='启用觉醒协战识别', description='evo_assist_enable_help')
    evo_assist_name: str = Field(default='', title='觉醒协战式神名', description='evo_assist_name_help')
    hunt: bool = Field(default=True, title='狩猎战')
    collective_missions: bool = Field(default=True, title='集体任务')
    progress_date: str = Field(default='')
    completed_tasks: dict[str, list[str]] = Field(default_factory=dict, json_schema_extra={'default': {}})
    awakening_counts: dict[str, int] = Field(default_factory=dict, json_schema_extra={'default': {}})
    awakening_attempts: dict[str, int] = Field(default_factory=dict, json_schema_extra={'default': {}})
    awakening_quota_exhausted: dict[str, bool] = Field(default_factory=dict, json_schema_extra={'default': {}})
    daily_trifles_done: dict[str, list[str]] = Field(default_factory=dict, json_schema_extra={'default': {}})
    active_task_key: str = Field(default='')
    evo_original_settings: dict[str, Any] = Field(default_factory=dict, json_schema_extra={'default': {}})
    original_costume_config: dict[str, str] = Field(default_factory=dict, json_schema_extra={'default': {}})

    hide_fields = dynamic_hide('progress_date', 'completed_tasks', 'awakening_counts', 'awakening_attempts', 'awakening_quota_exhausted',
                               'daily_trifles_done', 'active_task_key', 'evo_original_settings', 'original_costume_config')


class MultiAccount(ConfigBase):
    scheduler: Scheduler = Field(default_factory=lambda: Scheduler(priority=1))
    multi_account_config: MultiAccountTaskConfig = Field(default_factory=MultiAccountTaskConfig)
    account_list: list[MultiAccountInfo] = Field(default_factory=list)

    @model_validator(mode='before')
    @classmethod
    def validator_all(cls, value: dict) -> Any:
        account_count = value.get('multi_account_config', {}).get('account_count', 1)
        accounts = value.get('account_list')
        if not isinstance(accounts, list):
            accounts = []

        legacy = value.get('multi_account_config', {})
        legacy_invite = value.get('invite_config', {})

        def migrate(item):
            if not isinstance(item, dict):
                return item
            item = item.copy()
            for name in ('evo_count', 'evo_role'):
                if name in legacy:
                    item.setdefault(name, legacy[name])
            for name in ('friend_list', 'find_mode', 'wait_time', 'default_invite'):
                if name in legacy_invite:
                    item.setdefault(name, legacy_invite[name])
            return item

        accounts = [migrate(item) for item in accounts]
        converted = []
        for key, item in list(value.items()):
            if key == 'account_list' or not key.startswith('account_list_'):
                continue
            try:
                converted.append(MultiAccountInfo(**migrate(item)))
            except (TypeError, ValidationError):
                continue
            value.pop(key)
        accounts.extend(converted)

        while len(accounts) < account_count:
            accounts.append(MultiAccountInfo(**migrate({})))
        if 'android_oas' in sys.modules and isinstance(value.get('multi_account_config'), dict):
            value['multi_account_config'] = dict(value['multi_account_config'])
            value['multi_account_config']['account_count'] = max(1, len(accounts))
        value['account_list'] = accounts
        return value

    @model_serializer(mode='plain')
    def serializer_model(self, info: SerializationInfo) -> Dict[str, Any]:
        context = info.context
        is_android = 'android_oas' in sys.modules
        data = {}
        for key, item in self.__dict__.items():
            if key == 'account_list':
                if is_android:
                    data['account_list'] = [
                        account.model_dump(mode=info.mode, context=context)
                        for account in item
                    ]
                else:
                    for index, account in enumerate(item, start=1):
                        data[f'account_list_{index}'] = account.model_dump(mode=info.mode, context=context)
            else:
                try:
                    data[key] = item.model_dump(mode=info.mode, context=context)
                except AttributeError:
                    data[key] = item
        return data
