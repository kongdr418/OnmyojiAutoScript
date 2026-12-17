"""Close the game and preserve the welfare-guild waiting checkpoint."""

import time
from datetime import datetime, timedelta, timezone

from module.exception import RequestHumanTakeover
from module.logger import logger
from tasks.Dokan.welfare_checkpoint import validate_welfare


def close_for_welfare(config, device, wait_seconds):
    progress = config.dokan.welfare_progress
    if wait_seconds not in (120, 480):
        raise ValueError('福利寮等待时间无效')
    progress.wait_seconds = wait_seconds
    progress.stage = 'closing'
    progress.closed_at = ''
    config.save()
    validate_welfare(config)
    device.app_stop()
    deadline = time.monotonic() + 15
    while device.app_is_alive(strict=True):
        if time.monotonic() >= deadline:
            raise RequestHumanTakeover('游戏进程未能确认关闭')
        time.sleep(0.5)
    progress.closed_at = datetime.now(timezone.utc).isoformat()
    progress.stage = 'waiting'
    config.save()
    logger.info(f'福利寮游戏进程已确认关闭，等待{wait_seconds}秒后重登')


def wait_for_welfare(config, device):
    validate_welfare(config)
    progress = config.dokan.welfare_progress
    if progress.stage == 'closing':
        # A crash may have occurred between stopping the process and saving time.
        # If already stopped, start a fresh full wait; never guess the stop time.
        if device.app_is_alive(strict=True):
            raise RequestHumanTakeover('中断后游戏仍在运行，请核对战斗现场')
        progress.closed_at = datetime.now(timezone.utc).isoformat()
        progress.stage = 'waiting'
        config.save()
    if progress.stage != 'waiting':
        raise RequestHumanTakeover('福利寮等待状态不正确')
    try:
        closed_at = datetime.fromisoformat(progress.closed_at)
        if closed_at.tzinfo is None:
            raise ValueError('missing timezone')
    except ValueError as exc:
        raise RequestHumanTakeover('福利寮关闭时间无效，请核对') from exc
    target = closed_at + timedelta(seconds=progress.wait_seconds)
    remaining = max(0, (target - datetime.now(timezone.utc)).total_seconds())
    monotonic_end = time.monotonic() + remaining
    config_version = config.get_mtime_ns()
    while True:
        if config.get_mtime_ns() != config_version:
            raise RequestHumanTakeover('福利寮等待期间配置已改变，请核对后恢复')
        left = max(monotonic_end - time.monotonic(),
                   (target - datetime.now(timezone.utc)).total_seconds())
        if left <= 0:
            break
        if device.app_is_alive(strict=True):
            raise RequestHumanTakeover('等待期间游戏已启动，请核对战斗现场')
        time.sleep(min(left, 1))
    progress.stage = 'login'
    config.save()
    logger.info('福利寮关游戏等待结束，准备核对现场或重登')
