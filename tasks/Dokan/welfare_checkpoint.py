"""Safety checks for an interrupted welfare-guild session."""

from datetime import datetime

from module.exception import RequestHumanTakeover
from module.config.utils import device_activity_key


ACTIVE_STAGES = frozenset({'map', 'dokan', 'abandon', 'selecting', 'gather',
                           'closing', 'waiting', 'login', 'battle', 'mail'})


def pending_welfare(config, serial=None):
    dokan = getattr(config, 'dokan', None)
    progress = getattr(dokan, 'welfare_progress', None)
    if not progress or not progress.stage:
        return False
    return serial is None or progress.serial == serial


def welfare_blocks_sampling(config, serial=None):
    if not pending_welfare(config, serial):
        return False
    # An unfinished close/offline wait must not be interrupted by automatic wakeup.
    if config.dokan.welfare_progress.stage in ('closing', 'waiting'):
        return True
    scheduler = config.dokan.scheduler
    return scheduler.enable and scheduler.next_run <= datetime.now()


def validate_welfare(config):
    progress = config.dokan.welfare_progress
    if progress.stage not in ACTIVE_STAGES:
        raise RequestHumanTakeover('福利寮进度状态异常，请核对后处理')
    if not config.dokan.dokan_config.welfare_guild or not config.dokan.scheduler.enable:
        raise RequestHumanTakeover('福利寮任务被关闭，未恢复中断的道馆')
    if progress.serial != device_activity_key(config) or not progress.character:
        raise RequestHumanTakeover('福利寮设备或角色信息不一致，请核对')
    if progress.login_character != config.restart.login_character_config.character:
        raise RequestHumanTakeover('福利寮登录角色已更改，请核对')
    if progress.wait_seconds not in (120, 480):
        raise RequestHumanTakeover('福利寮等待记录异常，请核对')


def protect_other_sessions(config_name, serial):
    """Do not let another OAS instance take over a paused welfare device."""
    from module.config.config import Config
    from module.server.config_manager import ConfigManager

    for name in ConfigManager.all_script_files():
        if name == config_name:
            continue
        if pending_welfare(Config(name), serial):
            raise RequestHumanTakeover('该设备有其他实例尚未完成的福利寮道馆')
