"""选卡页面三卡 8 维面板与御魂图标识别。

在协同对弈 3 选 1 界面，点击任意一张卡右上角的放大镜图标（C_PANEL_TOGGLE_1~3），
三张候选式神会同时展开完整的 8 项属性面板（攻击、生命、防御、速度、
暴击、暴击伤害、效果命中、效果抵抗），左下角同步显示御魂图标。

所有 OCR 区域均从 OAS 规范资产（draft_duel/ocr.json -> DraftDuelAssets.O_OFFER_*）读取；
御魂图标匹配按 OAS 截图默认的 RGB 通道执行。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from module.logger import logger
from tasks.DraftDuel.assets import DraftDuelAssets

BASE_W, BASE_H = 1280, 720

# 展开后 8 行属性键名及对应 OAS RuleOcr 后缀、合理上限（防背景光效导致多一位数字）
PANEL_SPECS = (
    ('attack', 'ATTACK', 12000),
    ('hp', 'HP', 60000),
    ('defense', 'DEFENSE', 4000),
    ('speed', 'SPEED', 350),
    ('crit_percent', 'CRIT', 200),
    ('crit_damage_percent', 'CRIT_DMG', 500),
    ('hit_percent', 'HIT', 300),
    ('resist_percent', 'RESIST', 300),
)
PANEL_KEYS = tuple(spec[0] for spec in PANEL_SPECS)

# 1280x720 下三张卡左下角御魂图标外接框 (x, y, w, h)
SOUL_BOXES = (
    (151, 642, 56, 56),
    (527, 641, 56, 56),
    (900, 644, 56, 56),
)

SOUL_ICON_DIR = Path(__file__).resolve().parents[1] / 'data' / 'soul_icons'
_SOUL_MATCHER: 'SoulIconMatcher | None' = None


def _ensure_1280x720(image: np.ndarray) -> np.ndarray:
    h, w = image.shape[:2]
    if w == BASE_W and h == BASE_H:
        return image
    return cv2.resize(image, (BASE_W, BASE_H), interpolation=cv2.INTER_LINEAR)


def _crop_rule(image: np.ndarray, rule) -> np.ndarray:
    x, y, w, h = rule.roi
    return image[y:y + h, x:x + w]


def parse_stat_number(text: str, max_value: int | None = None) -> int | None:
    """从 OCR 文本解析整数属性值（兼容百分号、空格、常见误识别字符，并做上限保护）。"""
    if not text:
        return None
    cleaned = (
        text.strip()
        .replace('O', '0')
        .replace('o', '0')
        .replace('l', '1')
        .replace('I', '1')
        .replace(',', '')
        .replace(' ', '')
    )
    match = re.search(r'\d+', cleaned)
    if not match:
        return None
    val = int(match.group(0))
    if max_value is not None and val > max_value:
        return None
    return val


def is_panel_expanded(image: np.ndarray, ocr_crop_fn: Callable[[np.ndarray], tuple[str, float]]) -> bool:
    """判断选卡界面三卡属性面板是否已展开（读取 O_OFFER_PANEL_LABEL_1/2 检查是否为「攻击」）。"""
    if image is None or image.size == 0:
        return False
    img = _ensure_1280x720(image)
    for rule in (DraftDuelAssets.O_OFFER_PANEL_LABEL_1, DraftDuelAssets.O_OFFER_PANEL_LABEL_2):
        crop = _crop_rule(img, rule)
        try:
            text, score = ocr_crop_fn(crop)
        except Exception:
            continue
        if score >= 0.6 and '攻' in (text or ''):
            return True
    return False


class SoulIconMatcher:
    """基于圆形掩码 NCC + HSV 直方图的本地御魂图标匹配器（统一使用 RGB 通道以对齐 OAS 截图）。"""

    SIZE = 48

    def __init__(self, icon_dir: Path = SOUL_ICON_DIR):
        self.icon_dir = Path(icon_dir)
        yy, xx = np.ogrid[:self.SIZE, :self.SIZE]
        cy = (self.SIZE - 1) / 2.0
        cx = (self.SIZE - 1) / 2.0
        self._mask = ((xx - cx) ** 2 + (yy - cy) ** 2) <= (self.SIZE * 0.42) ** 2
        self._mask_u8 = self._mask.astype(np.uint8)
        self._templates: list[tuple[int | None, str, np.ndarray, np.ndarray]] = []
        self._load_templates()

    def _load_templates(self):
        manifest_path = self.icon_dir / 'manifest.json'
        if not manifest_path.is_file():
            logger.warning(f'DraftDuel: soul icon manifest not found: {manifest_path}')
            return
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        for item in manifest.get('images', []):
            path = self.icon_dir / item['file']
            if not path.is_file():
                continue
            im = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_UNCHANGED)
            if im is None:
                continue
            if im.ndim == 3 and im.shape[2] == 4:
                alpha = im[:, :, 3:4].astype(np.float32) / 255.0
                bgr = (im[:, :, :3].astype(np.float32) * alpha + 20.0 * (1.0 - alpha)).astype(np.uint8)
            else:
                bgr = im[:, :, :3] if im.ndim == 3 else cv2.cvtColor(im, cv2.COLOR_GRAY2BGR)
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            vec, hist = self._extract_rgb(rgb)
            sid = int(item['id']) if item.get('id') is not None else None
            self._templates.append((sid, str(item['name']), vec, hist))

    def _extract_rgb(self, rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        rs = cv2.resize(rgb, (self.SIZE, self.SIZE), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(rs, cv2.COLOR_RGB2HSV)
        hist = cv2.calcHist([hsv], [0, 1], self._mask_u8, [24, 16], [0, 180, 0, 256])
        cv2.normalize(hist, hist)
        vec = rs[self._mask].astype(np.float32)
        vec = (vec - vec.mean()) / (vec.std() + 1e-6)
        return vec.ravel(), hist

    def match(
        self,
        crop: np.ndarray,
        min_score: float = 0.55,
        image_is_rgb: bool = True,
    ) -> tuple[str, int | None, float]:
        if not self._templates or crop is None or crop.size == 0:
            return '', None, 0.0
        rgb = crop if image_is_rgb else cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
        vec, hist = self._extract_rgb(rgb)
        n = float(len(vec))
        best_score = -1.0
        best_id = None
        best_name = ''
        for sid, sname, tvec, thist in self._templates:
            ncc = float(np.dot(vec, tvec) / n)
            hcorr = float(cv2.compareHist(hist, thist, cv2.HISTCMP_CORREL))
            score = 0.65 * ncc + 0.35 * hcorr
            if score > best_score:
                best_score = score
                best_id = sid
                best_name = sname
        if best_score < min_score:
            return '', None, round(max(0.0, best_score), 4)
        return best_name, best_id, round(best_score, 4)


def get_soul_matcher() -> SoulIconMatcher:
    global _SOUL_MATCHER
    if _SOUL_MATCHER is None:
        _SOUL_MATCHER = SoulIconMatcher()
    return _SOUL_MATCHER


def _offer_stat_rule(slot: int, suffix: str):
    return getattr(DraftDuelAssets, f'O_OFFER_{slot + 1}_{suffix}')


def read_offer_panels(
    image: np.ndarray,
    ocr_crop_fn: Callable[[np.ndarray], tuple[str, float]],
    names: list[str] | tuple[str, ...] | None = None,
    min_ocr_score: float = 0.55,
    image_is_rgb: bool = True,
) -> list[dict]:
    """从已展开面板的选卡截图中读取 3 张候选卡的 8 维面板与御魂。

    OAS 运行时 ``self.device.image`` 为 RGB，因此 ``image_is_rgb`` 默认 True。
    """
    img = _ensure_1280x720(image)
    matcher = get_soul_matcher()
    cards = []
    for slot in range(3):
        panel: dict[str, int | None] = {}
        ocr_scores: list[float] = []
        for key, suffix, max_val in PANEL_SPECS:
            rule = _offer_stat_rule(slot, suffix)
            crop = _crop_rule(img, rule)
            try:
                text, score = ocr_crop_fn(crop)
            except Exception:
                text, score = '', 0.0
            val = parse_stat_number(text, max_value=max_val) if score >= min_ocr_score else None
            panel[key] = val
            ocr_scores.append(round(float(score), 4))

        sx, sy, sw, sh = SOUL_BOXES[slot]
        soul_name, soul_id, soul_score = matcher.match(
            img[sy:sy + sh, sx:sx + sw], image_is_rgb=image_is_rgb
        )
        hero_name = names[slot] if names and slot < len(names) else ''
        complete = all(panel[k] is not None for k in PANEL_KEYS)
        cards.append({
            'slot': slot,
            'name': hero_name,
            'soul': soul_name,
            'soul_id': soul_id,
            'soul_score': soul_score,
            'panel': panel,
            'complete': complete,
            'min_ocr_score': min(ocr_scores) if ocr_scores else 0.0,
        })
    return cards


def format_card_panel(card: dict) -> str:
    """格式化单张卡的面板摘要，便于日志输出。"""
    p = card.get('panel') or {}
    soul = card.get('soul') or '未知御魂'
    return (
        f"{card.get('name') or '?'} [{soul}({card.get('soul_score', 0):.2f})] "
        f"攻{p.get('attack')} 生{p.get('hp')} 防{p.get('defense')} 速{p.get('speed')} "
        f"暴{p.get('crit_percent')}% 爆伤{p.get('crit_damage_percent')}% "
        f"命中{p.get('hit_percent')}% 抵抗{p.get('resist_percent')}%"
    )
