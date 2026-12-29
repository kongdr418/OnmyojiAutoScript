"""本局头像在手牌及上阵头像内的缩放匹配，不依赖设备。"""
import cv2
import numpy as np

# 35x31 内部卡面模板在顶部头像内搜索；保留完整顶部槽位以识别队友标志。
FIGHT_PORTRAIT_SCALE = 0.986
# 两组截图在各框 ±2 像素范围校准后，主路径先试 1.60 倍；
# 不同式神大厅大头照与手牌半身立绘比例差异较大（如追月神实测 1.25 倍），兜底覆盖 0.85~2.00。
HAND_PORTRAIT_SCALE = 1.60
HAND_PORTRAIT_SCALES = (HAND_PORTRAIT_SCALE,)
HAND_PORTRAIT_FALLBACK_SCALES = tuple(round(0.85 + 0.05 * i, 2) for i in range(24))
# 高阈值未命中时每次降低 0.05；手牌定位最低到 0.50。
HAND_PORTRAIT_THRESHOLDS = (0.75, 0.70, 0.65, 0.60, 0.55, 0.50)


def locate_portrait(template, image, area, *, scale=HAND_PORTRAIT_SCALE, threshold=0.65, scales=None):
    """在整个 back 内定位目标头像，返回截图坐标 (x,y,w,h) 和得分。"""
    x, y, w, h = (int(round(v)) for v in area)
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > image.shape[1] or y + h > image.shape[0]:
        return None
    if template is None or not template.size:
        return None
    best = None
    for factor in ((scale,) if scales is None else scales):
        resized = cv2.resize(template, None, fx=factor, fy=factor, interpolation=cv2.INTER_LINEAR)
        th, tw = resized.shape[:2]
        if th > h or tw > w:
            continue
        scores = cv2.matchTemplate(image[y:y+h, x:x+w], resized, cv2.TM_CCOEFF_NORMED)
        _, score, _, location = cv2.minMaxLoc(scores)
        if score >= threshold and (best is None or score > best[1]):
            best = (x + location[0], y + location[1], tw, th), float(score)
    return best


def locate_portrait_multiscale(
    template,
    image,
    area,
    *,
    scales=HAND_PORTRAIT_FALLBACK_SCALES,
    threshold=0.50,
    use_gray=True,
):
    """多尺度 + 灰度兜底定位，返回 (located_or_None, best_score, best_scale, best_mode)。"""
    x, y, w, h = (int(round(v)) for v in area)
    if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > image.shape[1] or y + h > image.shape[0]:
        return None, 0.0, 0.0, 'invalid_area'
    if template is None or not template.size:
        return None, 0.0, 0.0, 'empty_template'

    roi = image[y:y+h, x:x+w]
    variants = [('rgb', roi, template)]
    if use_gray and roi.ndim == 3 and template.ndim == 3:
        variants.append((
            'gray',
            cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY),
            cv2.cvtColor(template, cv2.COLOR_RGB2GRAY),
        ))

    best_box = None
    best_score = -1.0
    best_scale = 0.0
    best_mode = 'none'
    for mode, target_img, tpl_img in variants:
        for factor in scales:
            resized = cv2.resize(tpl_img, None, fx=float(factor), fy=float(factor),
                                 interpolation=cv2.INTER_LINEAR)
            th, tw = resized.shape[:2]
            if th > h or tw > w:
                continue
            scores = cv2.matchTemplate(target_img, resized, cv2.TM_CCOEFF_NORMED)
            _, score, _, location = cv2.minMaxLoc(scores)
            score = float(score)
            if score > best_score:
                best_score = score
                best_scale = float(factor)
                best_mode = mode
                best_box = (x + location[0], y + location[1], tw, th)

    if best_box is not None and best_score >= threshold:
        return (best_box, best_score), best_score, best_scale, best_mode
    return None, max(0.0, best_score), best_scale, best_mode


def portrait_score(template, region, scale=None):
    best = -1.0
    if template is None or region is None or not template.size or not region.size:
        return best
    for factor in ((scale,) if scale is not None else np.arange(0.6, 2.51, 0.01)):
        resized = cv2.resize(template, None, fx=float(factor), fy=float(factor),
                             interpolation=cv2.INTER_LINEAR)
        if resized.shape[0] > region.shape[0] or resized.shape[1] > region.shape[1]:
            continue
        score = cv2.minMaxLoc(cv2.matchTemplate(region, resized, cv2.TM_CCOEFF_NORMED))[1]
        best = max(best, score)
    return best


def identify_portrait(region, named_heads, threshold=0.8, margin=0.05, *, scale=None):
    ranked = sorted(((portrait_score(head, region, scale=scale), name) for name, head in named_heads),
                    reverse=True)
    if not ranked or ranked[0][0] < threshold:
        return None
    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < margin:
        return None
    return ranked[0][1]
