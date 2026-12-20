# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from datetime import timedelta, time

from enum import Enum

from pydantic import BaseModel, Field, field_validator

from tasks.Component.config_scheduler import Scheduler
from tasks.Component.config_base import ConfigBase, Time
from tasks.Component.SwitchSoul.switch_soul_config import SwitchSoulConfig


class SixRealmsType(str, Enum):
    MOON_SEA = 'MoonSea'
    PEACOCK_KINGDOM = 'PeacockKingdom'
    PURE_BUDDHA = 'PureBuddha'


class SixRealmsGate(BaseModel):
    # 限制时间
    limit_time: Time = Field(default=Time(minute=30), description='limit_time_help')
    # 限制次数
    limit_count: int = Field(default=1, description='limit_count_help')
    six_realms_type: SixRealmsType = Field(default=SixRealmsType.MOON_SEA, description='six_realms_type_help')
    # 净佛刹神秘之屿遇到仿造按钮时是否仿造大妖威势
    pb_mistery_imitate_enable: bool = Field(default=True, description='pb_mistery_imitate_enable_help')

    @property
    def limit_time_v(self) -> timedelta:
        if isinstance(self.limit_time, time):
            return timedelta(hours=self.limit_time.hour, minutes=self.limit_time.minute, seconds=self.limit_time.second)
        return self.limit_time


class SixRealms(ConfigBase):
    scheduler: Scheduler = Field(default_factory=Scheduler)
    six_realms_gate: SixRealmsGate = Field(default_factory=SixRealmsGate)
    switch_soul_config: SwitchSoulConfig = Field(default_factory=SwitchSoulConfig)
    pk_switch_soul_conf: SwitchSoulConfig = Field(default_factory=SwitchSoulConfig)
    pb_switch_soul_conf: SwitchSoulConfig = Field(default_factory=SwitchSoulConfig)

