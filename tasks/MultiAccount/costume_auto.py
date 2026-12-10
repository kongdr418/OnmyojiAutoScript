# This Python file uses the following encoding: utf-8
"""多账号日常专用：切号后自动识别并热切换皮肤（仅作用于 MultiAccount）。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Iterable

import cv2
import numpy as np

from module.atom.image import RuleImage
from module.logger import logger
from tasks.Component.Costume.assets import CostumeAssets
from tasks.Component.Costume.config import (
    BattleType,
    CostumeConfig,
    CourtyardAffairType,
    MainType,
    ShikigamiType,
)
from tasks.Component.Costume.costume_base import (
    battle_theme_model,
    courtyard_affair_model,
    main_costume_model,
    shikigami_costume_model,
)
from tasks.Component.CostumeBattle.assets import CostumeBattleAssets
from tasks.Component.CostumeShikigami.assets import CostumeShikigamiAssets
from tasks.Component.CustomCourtyardAffair.assets import CustomCourtyardAffairAssets
from tasks.Component.GeneralBattle.assets import GeneralBattleAssets
from tasks.Component.SwitchSoul.assets import SwitchSoulAssets
from tasks.DailyTrifles.assets import DailyTriflesAssets
from tasks.GameUi.assets import GameUiAssets
from tasks.Pets.assets import PetsAssets
from tasks.Restart.assets import RestartAssets
from tasks.SoulsTidy.assets import SoulsTidyAssets
from tasks.WantedQuests.assets import WantedQuestsAssets


PROJECT_ROOT = Path(__file__).resolve().parents[2]

COSTUME_KINDS = ('main', 'battle', 'shikigami', 'courtyard_affair')

# 各类皮肤涉及的宿主资产类（原地修改这些类的 RuleImage 类属性，GameUi Page 及子任务均即时生效）
_ASSET_HOSTS: dict[str, tuple[type, ...]] = {
    'main': (GameUiAssets, PetsAssets, WantedQuestsAssets, RestartAssets),
    'battle': (GeneralBattleAssets,),
    'shikigami': (GameUiAssets, SwitchSoulAssets, SoulsTidyAssets),
    'courtyard_affair': (DailyTriflesAssets,),
}

_DEFAULT_ENUM: dict[str, object] = {
    'main': MainType.COSTUME_MAIN,
    'battle': BattleType.COSTUME_BATTLE_DEFAULT,
    'shikigami': ShikigamiType.COSTUME_SHIKIGAMI_DEFAULT,
    'courtyard_affair': CourtyardAffairType.CUSTOM_COURTYARD_AFFAIR_DEFAULT,
}

_CONFIG_FIELD: dict[str, str] = {
    'main': 'costume_main_type',
    'battle': 'costume_battle_type',
    'shikigami': 'costume_shikigami_type',
    'courtyard_affair': 'custom_courtyard_affair',
}

_ENUM_CLASS: dict[str, type] = {
    'main': MainType,
    'battle': BattleType,
    'shikigami': ShikigamiType,
    'courtyard_affair': CourtyardAffairType,
}

_COSTUME_LABELS: dict[str, str] = {
    'main': '庭院皮肤',
    'battle': '战斗主题',
    'shikigami': '幕间主题',
    'courtyard_affair': '庭院事务主题',
}

# 用于识别各类皮肤的探针资产键与最低命中数要求
_PROBES: dict[str, tuple[tuple[str, ...], int, float]] = {
    # (探针键列表, 常规最少命中数, 单探针高置信兜底阈值)
    'main': (
        ('I_CHECK_MAIN', 'I_MAIN_GOTO_EXPLORATION', 'I_MAIN_GOTO_TOWN', 'I_MAIN_GOTO_SUMMON'),
        2,
        0.82,
    ),
    'battle': (
        ('I_EXIT', 'I_FRIENDS', 'I_BATTLE_INFO'),
        2,
        0.88,
    ),
    'shikigami': (
        ('I_CHECK_RECORDS', 'I_RECORD_SOUL_BACK', 'I_SOUL_PRESET'),
        2,
        0.88,
    ),
    'courtyard_affair': (
        ('I_CHECK_COURTYARD_AFFAIRS', 'I_ONE_COMPLETE', 'I_ENTER_DAILY', 'I_CHECK_IN_DAILY'),
        2,
        0.86,
    ),
}

# 庭院皮肤识别的最低探针分数底线，避免个别皮肤资产阈值过低（如 0.25/0.3）导致非庭院页误判
_MIN_PROBE_SCORE = 0.65

# 不随庭院皮肤变化的庭院通用锚点（用于确认当前确实处于庭院界面）
_COURTYARD_ANCHOR_KEYS = (
    'I_MAIN_GOTO_SHIKIGAMI_RECORDS',
    'I_MAIN_GOTO_ONMYODO',
    'I_MAIN_GOTO_FRIENDS',
    'I_MAIN_GOTO_GUILD',
    'I_MAIN_GOTO_TEAM',
)


@dataclass(frozen=True)
class _RuleSnapshot:
    roi_front: tuple[int, int, int, int]
    roi_back: tuple[int, int, int, int]
    threshold: float
    file: str


# 进程级默认资产快照，首次实例化前采集，保证总能精确还原默认皮肤
_DEFAULT_SNAPSHOTS: dict[tuple[type, str], _RuleSnapshot] = {}
# 进程级模板图缓存（按绝对路径缓存 RGB 图像，不修改 RuleImage 实例）
_TEMPLATE_CACHE: dict[str, np.ndarray | None] = {}


def _snapshot_rule(rule: RuleImage) -> _RuleSnapshot:
    return _RuleSnapshot(
        roi_front=tuple(int(v) for v in rule.roi_front),
        roi_back=tuple(int(v) for v in rule.roi_back),
        threshold=float(rule.threshold),
        file=str(rule.file),
    )


def _all_managed_keys(kind: str) -> set[str]:
    model_map = {
        'main': main_costume_model,
        'battle': battle_theme_model,
        'shikigami': shikigami_costume_model,
        'courtyard_affair': courtyard_affair_model,
    }[kind]
    keys: set[str] = set()
    for mapping in model_map.values():
        keys.update(mapping.keys())
    return keys


def _is_costume_override_file(file_path: str) -> bool:
    normalized = str(file_path).replace('\\', '/')
    return (
        '/Component/Costume/' in normalized
        or '/Component/CostumeBattle/' in normalized
        or '/Component/CostumeShikigami/' in normalized
        or '/Component/CustomCourtyardAffair/' in normalized
    )


def _load_clean_host_class(host: type) -> type | None:
    """当宿主类属性在 MultiAccount 启动前已被全局皮肤覆写时，从源码重新构造一份干净的默认类。"""
    import inspect
    try:
        source_file = Path(inspect.getfile(host))
    except (TypeError, OSError):
        return None
    if not source_file.is_file():
        return None
    namespace: dict = {}
    try:
        code = source_file.read_text(encoding='utf-8')
        exec(compile(code, str(source_file), 'exec'), namespace)
    except Exception as exc:
        logger.warning(f'MultiAccount: 读取默认资产源码失败 {source_file}: {exc}')
        return None
    clean_cls = namespace.get(host.__name__)
    return clean_cls if isinstance(clean_cls, type) else None


def ensure_default_snapshots() -> None:
    """在任何皮肤覆盖之前，记录默认资产的原始快照（若已被先前任务改写则从源码还原默认定义）。"""
    if _DEFAULT_SNAPSHOTS:
        return
    clean_hosts: dict[type, type | None] = {}
    for kind in COSTUME_KINDS:
        keys = _all_managed_keys(kind)
        for host in _ASSET_HOSTS[kind]:
            for key in keys:
                rule = getattr(host, key, None)
                if not isinstance(rule, RuleImage):
                    continue
                if _is_costume_override_file(rule.file):
                    if host not in clean_hosts:
                        clean_hosts[host] = _load_clean_host_class(host)
                    clean_cls = clean_hosts[host]
                    clean_rule = getattr(clean_cls, key, None) if clean_cls is not None else None
                    if isinstance(clean_rule, RuleImage):
                        _DEFAULT_SNAPSHOTS[(host, key)] = _snapshot_rule(clean_rule)
                        continue
                _DEFAULT_SNAPSHOTS[(host, key)] = _snapshot_rule(rule)


def _apply_snapshot_to_rule(rule: RuleImage, snap: _RuleSnapshot, rp_roi_back: bool = True) -> None:
    rule.roi_front = list(snap.roi_front)
    if rp_roi_back:
        rule.roi_back = snap.roi_back
    rule.threshold = snap.threshold
    rule.file = snap.file
    # 清空本地与 cached_property 缓存，确保本地匹配和 RPC 匹配都立刻加载新图
    rule._image = None
    rule._kp = None
    rule._des = None
    rule.__dict__.pop('name', None)


def _resolve_file(file_path: str) -> Path:
    path = Path(file_path)
    if path.is_absolute():
        return path
    if path.is_file():
        return path.resolve()
    return (PROJECT_ROOT / path).resolve()


def _load_template(file_path: str) -> np.ndarray | None:
    resolved = str(_resolve_file(file_path))
    if resolved in _TEMPLATE_CACHE:
        return _TEMPLATE_CACHE[resolved]
    path = Path(resolved)
    if not path.is_file():
        _TEMPLATE_CACHE[resolved] = None
        return None
    raw = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), -1)
    if raw is None or raw.size == 0:
        _TEMPLATE_CACHE[resolved] = None
        return None
    if raw.ndim == 2:
        img = cv2.cvtColor(raw, cv2.COLOR_GRAY2RGB)
    elif raw.shape[2] == 4:
        img = cv2.cvtColor(raw, cv2.COLOR_BGRA2RGB)
    else:
        img = cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)
    _TEMPLATE_CACHE[resolved] = img
    return img


def _score_snapshot(image: np.ndarray, snap: _RuleSnapshot, min_threshold: float = _MIN_PROBE_SCORE) -> tuple[bool, float]:
    """在当前 RGB 截图上对单个模板快照做边界安全的模板匹配。"""
    if image is None or image.size == 0:
        return False, 0.0
    mat = _load_template(snap.file)
    if mat is None:
        return False, 0.0
    img_h, img_w = image.shape[:2]
    x, y, w, h = snap.roi_back
    x0 = max(0, int(x))
    y0 = max(0, int(y))
    x1 = min(img_w, int(x + w))
    y1 = min(img_h, int(y + h))
    if x1 <= x0 or y1 <= y0:
        return False, 0.0
    source = image[y0:y1, x0:x1]
    if source.shape[0] < mat.shape[0] or source.shape[1] < mat.shape[1]:
        return False, 0.0
    res = cv2.matchTemplate(source, mat, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, _ = cv2.minMaxLoc(res)
    score = float(max_val)
    effective_threshold = max(snap.threshold, min_threshold)
    return score >= effective_threshold, score


def _is_in_courtyard(image: np.ndarray) -> bool:
    """检查画面上是否存在不随庭院皮肤变化的通用庭院底部图标，避免在登录/过渡页误识别庭院皮肤。"""
    for key in _COURTYARD_ANCHOR_KEYS:
        rule = getattr(GameUiAssets, key, None)
        if not isinstance(rule, RuleImage):
            continue
        matched, _ = _score_snapshot(image, _snapshot_rule(rule), min_threshold=0.75)
        if matched:
            return True
    return False


def _get_default_probe_snapshot(kind: str, asset_key: str) -> _RuleSnapshot | None:
    ensure_default_snapshots()
    for host in _ASSET_HOSTS[kind]:
        snap = _DEFAULT_SNAPSHOTS.get((host, asset_key))
        if snap is not None:
            return snap
    return None


def _iter_candidates(kind: str) -> list[tuple[object, dict[str, _RuleSnapshot]]]:
    """返回某类皮肤的所有候选：(枚举值, {asset_key: _RuleSnapshot})。"""
    ensure_default_snapshots()
    probe_keys = _PROBES[kind][0]
    default_enum = _DEFAULT_ENUM[kind]

    default_probes: dict[str, _RuleSnapshot] = {}
    for key in probe_keys:
        snap = _get_default_probe_snapshot(kind, key)
        if snap is not None:
            default_probes[key] = snap
    candidates: list[tuple[object, dict[str, _RuleSnapshot]]] = [(default_enum, default_probes)]

    if kind == 'main':
        assets = CostumeAssets()
        model = main_costume_model
    elif kind == 'battle':
        assets = CostumeBattleAssets()
        model = battle_theme_model
    elif kind == 'shikigami':
        assets = CostumeShikigamiAssets()
        model = shikigami_costume_model
    elif kind == 'courtyard_affair':
        assets = CustomCourtyardAffairAssets()
        model = courtyard_affair_model
    else:
        return candidates

    for costume_enum, mapping in model.items():
        probes: dict[str, _RuleSnapshot] = {}
        for key in probe_keys:
            asset_attr = mapping.get(key)
            if not asset_attr:
                continue
            rule = getattr(assets, asset_attr, None)
            if isinstance(rule, RuleImage):
                probes[key] = _snapshot_rule(rule)
        if probes:
            candidates.append((costume_enum, probes))
    return candidates


def detect_costume_from_image(kind: str, image: np.ndarray):
    """根据单帧截图识别指定类型的皮肤，未处于对应界面或置信度不足时返回 None。"""
    if image is None or image.size == 0:
        return None
    if kind == 'main' and not _is_in_courtyard(image):
        return None
    probe_keys, min_hits, strong_single_threshold = _PROBES[kind]
    primary_key = probe_keys[0]

    best_enum = None
    best_rank: tuple[int, float, float] | None = None

    for costume_enum, probes in _iter_candidates(kind):
        hits = 0
        total_score = 0.0
        primary_score = 0.0
        primary_hit = False
        for key, snap in probes.items():
            matched, score = _score_snapshot(image, snap)
            if matched:
                hits += 1
                total_score += score
            if key == primary_key:
                primary_score = score
                primary_hit = matched

        qualified = False
        if kind == 'main':
            if primary_hit and (hits >= min_hits or primary_score >= strong_single_threshold):
                qualified = True
            elif hits >= 3:
                qualified = True
        else:
            if hits >= min_hits:
                qualified = True
            elif primary_hit and primary_score >= strong_single_threshold:
                qualified = True

        if not qualified:
            continue

        avg_score = total_score / max(hits, 1)
        rank = (hits, total_score, avg_score)
        if best_rank is None or rank > best_rank:
            best_rank = rank
            best_enum = costume_enum

    return best_enum


def apply_costume_assets(kind: str, costume_enum) -> None:
    """将指定类型的皮肤资产安全应用到宿主类（支持切回 DEFAULT 并清空缓存）。"""
    ensure_default_snapshots()
    default_enum = _DEFAULT_ENUM[kind]
    keys = _all_managed_keys(kind)

    # 第一步：全部先恢复到默认快照，避免切换不同皮肤时残留旧皮肤的部分特例资产（例如 I_WIN / I_HARVEST_*）
    for host in _ASSET_HOSTS[kind]:
        for key in keys:
            rule = getattr(host, key, None)
            snap = _DEFAULT_SNAPSHOTS.get((host, key))
            if isinstance(rule, RuleImage) and snap is not None:
                _apply_snapshot_to_rule(rule, snap, rp_roi_back=(key != 'I_LOCAL'))

    if costume_enum == default_enum:
        return

    if kind == 'main':
        assets = CostumeAssets()
        mapping = main_costume_model.get(costume_enum, {})
    elif kind == 'battle':
        assets = CostumeBattleAssets()
        mapping = battle_theme_model.get(costume_enum, {})
    elif kind == 'shikigami':
        assets = CostumeShikigamiAssets()
        mapping = shikigami_costume_model.get(costume_enum, {})
    elif kind == 'courtyard_affair':
        assets = CustomCourtyardAffairAssets()
        mapping = courtyard_affair_model.get(costume_enum, {})
    else:
        return

    for key, asset_attr in mapping.items():
        target = getattr(assets, asset_attr, None)
        if not isinstance(target, RuleImage):
            continue
        snap = _snapshot_rule(target)
        rp_roi_back = (key != 'I_LOCAL')
        for host in _ASSET_HOSTS[kind]:
            rule = getattr(host, key, None)
            if isinstance(rule, RuleImage):
                _apply_snapshot_to_rule(rule, snap, rp_roi_back=rp_roi_back)


class MultiAccountCostumeManager:
    """管理多账号日常运行期内的自动皮肤识别与结束恢复。"""

    def __init__(self, config, detect_interval: float = 0.8) -> None:
        ensure_default_snapshots()
        self.config = config
        self.detect_interval = detect_interval
        self.detected: dict[str, bool] = {kind: False for kind in COSTUME_KINDS}
        self._last_probe_ts: dict[str, float] = {kind: 0.0 for kind in COSTUME_KINDS}
        self._current: dict[str, object] = self._read_config_costumes()

    def _read_config_costumes(self) -> dict[str, object]:
        conf: CostumeConfig = self.config.model.global_game.costume_config
        return {
            kind: getattr(conf, field_name)
            for kind, field_name in _CONFIG_FIELD.items()
        }

    def backup_original_to_progress(self) -> None:
        """首次进入多账号日常时，把用户原本的全局皮肤配置备份到隐藏字段。"""
        progress = self.config.multi_account.multi_account_config
        if progress.original_costume_config:
            return
        conf: CostumeConfig = self.config.model.global_game.costume_config
        progress.original_costume_config = {
            field_name: getattr(conf, field_name).value
            for field_name in _CONFIG_FIELD.values()
        }
        self.config.save()

    def restore_original_from_progress(self) -> None:
        """恢复多账号运行前备份的全局皮肤配置并重新应用资产。"""
        progress = self.config.multi_account.multi_account_config
        original = progress.original_costume_config
        if not original:
            return
        conf: CostumeConfig = self.config.model.global_game.costume_config
        for kind, field_name in _CONFIG_FIELD.items():
            raw_val = original.get(field_name)
            if raw_val is None:
                continue
            try:
                enum_val = _ENUM_CLASS[kind](raw_val)
            except ValueError:
                continue
            setattr(conf, field_name, enum_val)
            self._current[kind] = enum_val
            apply_costume_assets(kind, enum_val)
        progress.original_costume_config = {}
        self.config.save()
        logger.info('MultiAccount: 已恢复原全局皮肤设置')

    def reset_for_new_account(self) -> None:
        """每次切换账号后重置全部 4 类皮肤的识别标记，确保重新识别。"""
        for kind in COSTUME_KINDS:
            self.detected[kind] = False
            self._last_probe_ts[kind] = 0.0

    def reapply_all(self) -> None:
        """将当前生效的皮肤重新应用并清缓存（兼容子任务 __init__ 中的 check_costume）。"""
        for kind, enum_val in self._current.items():
            apply_costume_assets(kind, enum_val)

    def apply(self, kind: str, costume_enum) -> None:
        conf: CostumeConfig = self.config.model.global_game.costume_config
        field_name = _CONFIG_FIELD[kind]
        prev = self._current.get(kind)
        setattr(conf, field_name, costume_enum)
        self._current[kind] = costume_enum
        apply_costume_assets(kind, costume_enum)
        self.detected[kind] = True
        if prev != costume_enum:
            logger.info(
                f'MultiAccount: 自动识别{_COSTUME_LABELS[kind]} '
                f'{getattr(prev, "value", prev)} -> {costume_enum.value}'
            )
        else:
            logger.info(
                f'MultiAccount: 自动确认{_COSTUME_LABELS[kind]} {costume_enum.value}'
            )

    def detect_and_apply(self, image: np.ndarray, kinds: Iterable[str], force: bool = False) -> bool:
        """对指定类别尝试识别皮肤；命中后立即切换并锁定该账号本次运行。"""
        if image is None or image.size == 0:
            return False
        now = monotonic()
        changed_or_found = False
        for kind in kinds:
            if not force and self.detected.get(kind, False):
                continue
            if not force and (now - self._last_probe_ts.get(kind, 0.0)) < self.detect_interval:
                continue
            self._last_probe_ts[kind] = now
            matched = detect_costume_from_image(kind, image)
            if matched is not None:
                self.apply(kind, matched)
                changed_or_found = True
        return changed_or_found

    def attach_to_task(self, task, kinds: tuple[str, ...]) -> None:
        """仅在多账号子任务实例的 screenshot() 上挂载按需懒识别钩子。"""
        if not kinds:
            return
        original_screenshot = task.screenshot

        def wrapped_screenshot(*args, **kwargs):
            image = original_screenshot(*args, **kwargs)
            pending = tuple(k for k in kinds if not self.detected.get(k, False))
            if pending:
                self.detect_and_apply(image, pending, force=False)
            return image

        task.screenshot = wrapped_screenshot
