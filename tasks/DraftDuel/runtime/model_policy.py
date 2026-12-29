"""Local ONNX inference for DraftDuel using the Set Transformer coop_ml models.

Runs completely inside OAS's Python with onnxruntime + numpy (no PyTorch required).
Consumes full card features (hero + soul + 8-dim panel) when recognized by
panel_reader, and cleanly falls back to each hero's default template if a panel
or soul is unavailable. Any error returns None so OAS strategy remains the fallback.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

import numpy as np
import onnxruntime as ort

from module.logger import logger
from tasks.DraftDuel import strategy as dd_strategy

COOP_ML_DIR = Path(__file__).resolve().parents[1] / 'models' / 'coop_ml'
VALUE_ONNX_PATH = COOP_ML_DIR / 'battle_value_net.onnx'
DRAFT_ONNX_PATH = COOP_ML_DIR / 'draft_value_net.onnx'
CATALOG_PATH = COOP_ML_DIR / 'card_catalog.json'
ANCHORS_PATH = COOP_ML_DIR / 'anchors.npz'
PRIOR_PATH = COOP_ML_DIR / 'hierarchical_prior.json'

# Shikigami that occupy the single ally / enemy summon slot (mutually exclusive on the same side).
ALLY_SUMMON_HERO_IDS = frozenset({
    356,  # 千姬
    394,  # 月读
    569,  # 猫川
    552,  # 慧明灯
    591,  # 雪御前
    268,  # 惠比寿
    282,  # 金鱼姬
    226,  # 跳跳妹妹
})
ENEMY_SUMMON_HERO_IDS = frozenset({
    228,  # 丑时之女
    302,  # 小袖之手
    352,  # 缚骨清姬
    367,  # 绘世花鸟卷
})
PURE_FIRE_HERO_IDS = frozenset({
    205,  # 座敷童子
    268,  # 惠比寿
    280,  # 辉夜姬
    295,  # 追月神
    298,  # 薰
    323,  # 天井下
    356,  # 千姬
    372,  # 因幡辉夜姬
    395,  # 流光追月神
    562,  # 鲸汐千姬
    563,  # 初音未来
    565,  # 福悦座敷童子
    566,  # 晨晖惠比寿
    586,  # 云间不见岳
    596,  # 神无月
    601,  # 思金神
})
# New 2026-12-02 DPS heroes not yet in strategy.CATALOG
EXTRA_DAMAGE_HERO_NAMES = frozenset({
    '百羽凤凰火', '大天狗·高天铁羽', '大天狗高天铁羽', '石长姬', '咲耶', '笼梦祸津神',
})
# Support / utility / slow-ramp heroes that carry a 'damage' tag in legacy CATALOG
# but cannot serve as a team's primary DPS (should not bypass no_dps_pen / single_dps_pen).
NON_MAIN_DPS_HERO_NAMES = frozenset({
    '浮世青行灯',
    '鲸汐千姬',
    '鸦天狗',
    '海坊主',
    '食发鬼',
    '鬼金羊',
    '云间不见岳',
    '千姬',
    '辉夜姬',
    '因幡辉夜姬',
    '追月神',
    '流光追月神',
    '座敷童子',
    '福悦座敷童子',
    '晨晖惠比寿',
    '晨辉惠比寿',
    '神无月',
    '思金神',
})
SHIRANUI_HERO_ID = 330  # 不知火
# Gen 2.1 Deep-overrated trap heroes (Deep top-80 vs v5/real ~35% WR)
DEEP_OVERRATED_TRAP_IDS = frozenset({
    367,  # 绘世花鸟卷
    316,  # 白藏主
})
KAORU_HERO_ID = 298  # 薰
# Lock-HP / undying-mechanic heroes that conflict with 薰's 鸮之守护
KAORU_LOCK_HP_CONFLICT_IDS = frozenset({
    376,  # 铃彦姬 (SSR)
    392,  # 季
    607,  # 百羽凤凰火 (SP凤凰火)
})
# Legacy OAS normalize_name() spelling variants -> official card_catalog hero_id
HERO_NAME_ALIASES = {
    '晨辉惠比寿': 566,  # 晨晖惠比寿
    '奕': 303,          # 弈
    '蜜桃芥子': 310,    # 蜜桃&芥子
    '神乐定春': 500,    # 神乐&定春
    '夏目猫老师': 576,  # 夏目&猫老师
}
# Normal-attack / co-op partners that actually benefit from 不知火's double normal attack
SHIRANUI_NA_PARTNER_IDS = frozenset({
    218,  # 鸦天狗
    219,  # 酒吞童子
    253,  # 吸血姬
    262,  # 姑获鸟
    312,  # 鬼切
    324,  # 化鲸
    332,  # 久次良
    345,  # 鬼童丸
    354,  # 待宵姑获鸟
    369,  # 食灵
    388,  # 心狩鬼女红叶
    569,  # 猫川
})

_BUNDLE = None


def _is_damage_hero(name: str) -> bool:
    if not name:
        return False
    if name in NON_MAIN_DPS_HERO_NAMES or name.replace('·', '') in NON_MAIN_DPS_HERO_NAMES:
        return False
    if name in EXTRA_DAMAGE_HERO_NAMES:
        return True
    entry = dd_strategy.CATALOG.get(name) or dd_strategy.CATALOG.get(name.replace('·', ''))
    if entry is not None:
        return 'damage' in dd_strategy.role_tags(entry)
    return False


def _summon_conflict_penalty(
    hero_ids: list[int | None],
    ally_pen: float = 0.25,
    enemy_pen: float = 0.18,
    max_pure_fire: int = 2,
    extra_fire_pen: float = 0.08,
    zero_fire_pen: float = 0.0,
    one_fire_pen: float = 0.0,
    shiranui_no_na_pen: float = 0.0,
    trap_pen: float = 0.0,
    kaoru_lock_hp_pen: float = 0.0,
    hero_names: list[str] | None = None,
    no_dps_pen: float = 0.25,
    single_dps_pen: float = 0.06,
) -> float:
    uniq = {int(h) for h in hero_ids if h is not None}
    n_ally = len(uniq & ALLY_SUMMON_HERO_IDS)
    n_enemy = len(uniq & ENEMY_SUMMON_HERO_IDS)
    n_fire = len(uniq & PURE_FIRE_HERO_IDS)
    pen = 0.0
    if n_ally >= 2:
        pen += ally_pen * (n_ally - 1)
    if n_enemy >= 2:
        pen += enemy_pen * (n_enemy - 1)
    if extra_fire_pen > 0.0 and n_fire > max_pure_fire:
        pen += extra_fire_pen * (n_fire - max_pure_fire)
    if zero_fire_pen > 0.0 and n_fire == 0:
        pen += zero_fire_pen
    elif one_fire_pen > 0.0 and n_fire == 1:
        pen += one_fire_pen
    if shiranui_no_na_pen > 0.0 and SHIRANUI_HERO_ID in uniq and not (uniq & SHIRANUI_NA_PARTNER_IDS):
        pen += shiranui_no_na_pen
    if trap_pen > 0.0:
        n_trap = len(uniq & DEEP_OVERRATED_TRAP_IDS)
        if n_trap > 0:
            pen += trap_pen * n_trap
    if kaoru_lock_hp_pen > 0.0 and KAORU_HERO_ID in uniq:
        n_kaoru_conf = len(uniq & KAORU_LOCK_HP_CONFLICT_IDS)
        if n_kaoru_conf > 0:
            pen += kaoru_lock_hp_pen * n_kaoru_conf
    if hero_names is not None and (no_dps_pen > 0.0 or single_dps_pen > 0.0):
        n_dps = sum(1 for n in set(hero_names) if _is_damage_hero(n))
        if n_dps == 0:
            pen += no_dps_pen
        elif n_dps == 1:
            pen += single_dps_pen
    return pen


def _load():
    global _BUNDLE
    if _BUNDLE is not None:
        return _BUNDLE
    if not (VALUE_ONNX_PATH.is_file() and DRAFT_ONNX_PATH.is_file()
            and CATALOG_PATH.is_file() and ANCHORS_PATH.is_file()):
        raise FileNotFoundError(f'coop_ml ONNX bundle incomplete under {COOP_ML_DIR}')
    catalog = json.loads(CATALOG_PATH.read_text(encoding='utf-8'))
    anchors = np.load(str(ANCHORS_PATH))
    prior = json.loads(PRIOR_PATH.read_text(encoding='utf-8')) if PRIOR_PATH.is_file() else None
    prior_weight = float(catalog.get('prior_weight', 0.20)) if prior is not None else 0.0
    sess_opts = ort.SessionOptions()
    sess_opts.intra_op_num_threads = 4
    sess_opts.inter_op_num_threads = 1
    value_sess = ort.InferenceSession(
        str(VALUE_ONNX_PATH), sess_options=sess_opts, providers=['CPUExecutionProvider']
    )
    draft_sess = ort.InferenceSession(
        str(DRAFT_ONNX_PATH), sess_options=sess_opts, providers=['CPUExecutionProvider']
    )
    name_to_id_norm = {
        _strip_hero_name(k): int(v) for k, v in catalog['name_to_id'].items()
    }
    _BUNDLE = {
        'catalog': catalog,
        'name_to_id': catalog['name_to_id'],
        'name_to_id_norm': name_to_id_norm,
        'suit_id_to_idx': {int(k): int(v) for k, v in catalog['suit_id_to_idx'].items()},
        'suit_name_to_id': {k: int(v) for k, v in catalog['suit_name_to_id'].items()},
        'heroes': catalog['heroes'],
        'num_feat_dim': int(catalog['num_feat_dim']),
        'h_opp': anchors['h_opp'].astype(np.int64),
        's_opp': anchors['s_opp'].astype(np.int64),
        'f_opp': anchors['f_opp'].astype(np.float32),
        'prior': prior,
        'prior_weight': prior_weight,
        'value_sess': value_sess,
        'draft_sess': draft_sess,
    }
    logger.info(
        f'DraftDuel: coop_ml ONNX models loaded '
        f'(gen={catalog.get("model_gen", "gen1")}, heroes={catalog["num_heroes"]}, '
        f'anchors={len(_BUNDLE["h_opp"])}, prior_weight={prior_weight:.2f})'
    )
    return _BUNDLE


def _strip_hero_name(name: str) -> str:
    return (
        name.replace('·', '')
        .replace('・', '')
        .replace('&', '')
        .replace(' ', '')
    )


def _resolve_hero_id(bundle: dict, name: str) -> int | None:
    if not name:
        return None
    n2i = bundle['name_to_id']
    hid = n2i.get(name)
    if hid is not None:
        return hid
    hid = HERO_NAME_ALIASES.get(name)
    if hid is not None:
        return hid
    return bundle['name_to_id_norm'].get(_strip_hero_name(name))


def _encode_card(bundle: dict, name: str, detail: dict | None = None) -> tuple[int, int, np.ndarray] | None:
    hid = _resolve_hero_id(bundle, name)
    if hid is None:
        return None
    meta = bundle['heroes'][str(hid)]
    h_idx = int(meta['idx'])
    templates = meta['templates']
    default_tpl = templates[0]

    # Resolve soul_idx
    suit_id = None
    if isinstance(detail, dict):
        sid = detail.get('soul_id')
        if sid is not None and int(sid) in bundle['suit_id_to_idx']:
            suit_id = int(sid)
        elif detail.get('soul') in bundle['suit_name_to_id']:
            suit_id = bundle['suit_name_to_id'][detail['soul']]
    if suit_id is None:
        suit_id = int(meta['default_suit_id'])
    s_idx = bundle['suit_id_to_idx'].get(suit_id, 0)

    # Resolve 8-dim real panel (panel_reader order: attack, hp, defense, speed, crit, crit_dmg, hit, resist)
    panel = detail.get('panel') if isinstance(detail, dict) else None
    def_p = default_tpl['panel']
    if isinstance(panel, dict) and any(panel.get(k) is not None for k in ('attack', 'hp', 'speed')):
        atk = float(panel['attack']) if panel.get('attack') is not None else def_p[0]
        hp = float(panel['hp']) if panel.get('hp') is not None else def_p[1]
        dfn = float(panel['defense']) if panel.get('defense') is not None else def_p[2]
        spd = float(panel['speed']) if panel.get('speed') is not None else def_p[3]
        crit = float(panel['crit_percent']) if panel.get('crit_percent') is not None else def_p[4]
        cdmg = float(panel['crit_damage_percent']) if panel.get('crit_damage_percent') is not None else def_p[5]
        hit = float(panel['hit_percent']) if panel.get('hit_percent') is not None else def_p[6]
        res = float(panel['resist_percent']) if panel.get('resist_percent') is not None else def_p[7]
        obs = np.array([atk / 10000.0, hp / 30000.0, dfn / 1000.0, spd / 200.0,
                        crit / 100.0, cdmg / 100.0, hit / 100.0, res / 100.0], dtype=np.float32)
        # Match nearest known template of this hero for the 8 normalized point features
        best_pts = default_tpl['points']
        best_dist = 1e9
        for tpl in templates:
            tp = tpl['panel']
            ref = np.array([tp[0] / 10000.0, tp[1] / 30000.0, tp[2] / 1000.0, tp[3] / 200.0,
                            tp[4] / 100.0, tp[5] / 100.0, tp[6] / 100.0, tp[7] / 100.0], dtype=np.float32)
            dist = float(np.sum((obs - ref) ** 2))
            if dist < best_dist:
                best_dist = dist
                best_pts = tpl['points']
        pts = best_pts
    else:
        atk, hp, dfn, spd, crit, cdmg, hit, res = def_p
        pts = default_tpl['points']

    # Model feature order (matches coop_ml/features.py):
    # [attack/10000, defense/1000, hp/30000, speed/200, crit/100, cdmg/100, hit/100, resist/100]
    panel_vec = np.array([
        atk / 10000.0,
        dfn / 1000.0,
        hp / 30000.0,
        spd / 200.0,
        crit / 100.0,
        cdmg / 100.0,
        hit / 100.0,
        res / 100.0,
    ], dtype=np.float32)
    pts_vec = np.array([p / 20.0 for p in pts], dtype=np.float32)
    static_vec = np.array(meta['static'], dtype=np.float32)
    return h_idx, s_idx, np.concatenate([panel_vec, pts_vec, static_vec])


def _detail_map(details) -> dict[str, dict]:
    out = {}
    for item in details or []:
        if isinstance(item, dict) and item.get('name'):
            out[item['name']] = item
    return out


def _score_partial_hands(bundle: dict, hands: list[tuple[list, list]]) -> np.ndarray:
    B = len(hands)
    D = bundle['num_feat_dim']
    h_arr = np.zeros((B, 10), dtype=np.int64)
    s_arr = np.zeros((B, 10), dtype=np.int64)
    f_arr = np.zeros((B, 10, D), dtype=np.float32)
    m_arr = np.zeros((B, 10), dtype=bool)
    for bi, (p1, p2) in enumerate(hands):
        for i, enc in enumerate(p1[:5]):
            h_arr[bi, i], s_arr[bi, i], f_arr[bi, i] = enc
            m_arr[bi, i] = True
        for j, enc in enumerate(p2[:5]):
            h_arr[bi, 5 + j], s_arr[bi, 5 + j], f_arr[bi, 5 + j] = enc
            m_arr[bi, 5 + j] = True
    out = bundle['draft_sess'].run(
        ['score'],
        {'hero_idx': h_arr, 'soul_idx': s_arr, 'num_feat': f_arr, 'valid_mask': m_arr},
    )[0]
    return np.asarray(out, dtype=np.float32).reshape(-1)


def _score_team_hierarchical(bundle: dict, hero_ids: list[int]) -> float:
    """Compute Wide 3-layer hierarchical prior score (single + pair synergy + team structure)."""
    prior = bundle['prior']
    heroes = bundle['heroes']
    uniq = sorted(set(int(x) for x in hero_ids))

    s_deltas = [prior['single'].get(str(hid), {}).get('delta', 0.0) for hid in uniq]
    single_term = sum(s_deltas) / max(1, len(s_deltas))

    p_map = prior['pair_deltas']
    pair_sum = 0.0
    for a, b in itertools.combinations(uniq, 2):
        pair_sum += p_map.get(f'{a},{b}', 0.0)
    pair_term = pair_sum / max(1, len(uniq))

    n_fire = n_dmg = n_sustain = n_ctrl = 0
    for hid in uniq:
        st = heroes[str(hid)]['static']
        if st[9] > 0.5:
            n_fire += 1
        if st[4] > 0.5:
            n_dmg += 1
        if st[7] > 0.5 or st[8] > 0.5:
            n_sustain += 1
        if st[6] > 0.5:
            n_ctrl += 1
    tags = [
        f'fire={min(n_fire, 3)}',
        f'dmg={min(n_dmg, 5)}',
        f'sustain={min(n_sustain, 3)}',
        f'ctrl={min(n_ctrl, 3)}',
    ]
    st_map = prior['structure']
    st_deltas = [st_map.get(tag, {}).get('delta', 0.0) for tag in tags]
    struct_term = sum(st_deltas) / max(1, len(st_deltas))
    return 0.5 + 1.0 * single_term + 0.8 * pair_term + 0.6 * struct_term


def _score_lineups_floor(
    bundle: dict,
    teams_enc: list[list],
    teams_hids: list[list[int]] | None = None,
    teams_names: list[list[str]] | None = None,
    chunk_size: int = 640,
) -> np.ndarray:
    """Evaluate m 6-card teams against 64 anchor opponents -> Wide & Deep 2+ floor score."""
    m = len(teams_enc)
    k = len(bundle['h_opp'])
    D = bundle['num_feat_dim']
    h_my = np.empty((m, 6), dtype=np.int64)
    s_my = np.empty((m, 6), dtype=np.int64)
    f_my = np.empty((m, 6, D), dtype=np.float32)
    for i, team in enumerate(teams_enc):
        for j, enc in enumerate(team):
            h_my[i, j], s_my[i, j], f_my[i, j] = enc

    h0 = np.repeat(h_my, k, axis=0)
    s0 = np.repeat(s_my, k, axis=0)
    f0 = np.repeat(f_my, k, axis=0)
    h1 = np.tile(bundle['h_opp'], (m, 1))
    s1 = np.tile(bundle['s_opp'], (m, 1))
    f1 = np.tile(bundle['f_opp'], (m, 1, 1))

    logits = []
    sess = bundle['value_sess']
    total = h0.shape[0]
    for start in range(0, total, chunk_size):
        end = min(total, start + chunk_size)
        out = sess.run(
            ['win_logit'],
            {
                'h0': h0[start:end], 's0': s0[start:end], 'f0': f0[start:end],
                'h1': h1[start:end], 's1': s1[start:end], 'f1': f1[start:end],
            },
        )[0]
        logits.append(out.reshape(-1))
    win_mat = 1.0 / (1.0 + np.exp(-np.concatenate(logits))).reshape(m, k)
    mean_wr = win_mat.mean(axis=1)
    p2plus = (mean_wr ** 2) * (3.0 - 2.0 * mean_wr)
    q_count = max(1, int(round(k * 0.20)))
    cvar = np.sort(win_mat, axis=1)[:, :q_count].mean(axis=1)
    deep_score = 0.75 * p2plus + 0.25 * cvar

    pw = bundle.get('prior_weight', 0.0)
    if bundle.get('prior') is not None and pw > 0.0 and teams_hids is not None:
        wide_scores = np.array(
            [_score_team_hierarchical(bundle, hids) for hids in teams_hids],
            dtype=np.float32,
        )
        score = (1.0 - pw) * deep_score + pw * wide_scores
    else:
        score = deep_score

    if teams_hids is not None:
        penalties = np.array(
            [
                _summon_conflict_penalty(
                    hids,
                    ally_pen=0.25,
                    enemy_pen=0.18,
                    zero_fire_pen=0.15,
                    one_fire_pen=0.04,
                    shiranui_no_na_pen=0.08,
                    trap_pen=0.08,
                    kaoru_lock_hp_pen=0.08,
                    hero_names=(teams_names[i] if teams_names is not None else None),
                    no_dps_pen=0.25,
                    single_dps_pen=0.06,
                )
                for i, hids in enumerate(teams_hids)
            ],
            dtype=np.float32,
        )
        score = score - penalties
    return score


def recommend_pick(
    role,
    offers,
    own,
    mate,
    offer_details=None,
    own_details=None,
    mate_details=None,
    mate_offers=None,
    mate_offer_details=None,
):
    """Recommend which offered shikigami to pick using DraftValueNet (ONNX)."""
    try:
        bundle = _load()
        if role not in ('captain', 'member'):
            return None
        offer_map = _detail_map(offer_details)
        own_map = _detail_map(own_details)
        mate_map = _detail_map(mate_details)
        mate_offer_map = _detail_map(mate_offer_details)

        enc_own = [e for name in (own or []) if (e := _encode_card(bundle, name, own_map.get(name))) is not None]
        enc_mate = [e for name in (mate or []) if (e := _encode_card(bundle, name, mate_map.get(name))) is not None]

        valid_offers = []
        for idx, name in enumerate(offers or []):
            det = offer_details[idx] if (offer_details and idx < len(offer_details) and isinstance(offer_details[idx], dict)) else offer_map.get(name)
            enc = _encode_card(bundle, name, det)
            if enc is not None:
                valid_offers.append((name, enc))
        if not valid_offers:
            return None

        # If mate's same-round offers are also available, score all joint pairs!
        valid_mate_offers = []
        if mate_offers and len(enc_mate) == len(enc_own):
            for idx, name in enumerate(mate_offers):
                det = mate_offer_details[idx] if (mate_offer_details and idx < len(mate_offer_details) and isinstance(mate_offer_details[idx], dict)) else mate_offer_map.get(name)
                enc = _encode_card(bundle, name, det)
                if enc is not None:
                    valid_mate_offers.append((name, enc))

        if valid_mate_offers:
            hands = []
            pair_names = []
            pair_hids = []
            pair_team_names = []
            own_names = list(own or [])
            mate_names = list(mate or [])
            own_hids = [_resolve_hero_id(bundle, n) for n in own_names]
            mate_hids = [_resolve_hero_id(bundle, n) for n in mate_names]
            late_round = (len(own_names) >= 3)
            for o_name, o_enc in valid_offers:
                o_hid = _resolve_hero_id(bundle, o_name)
                for m_name, m_enc in valid_mate_offers:
                    m_hid = _resolve_hero_id(bundle, m_name)
                    p1 = enc_own + [o_enc]
                    p2 = enc_mate + [m_enc]
                    hands.append((p1, p2) if role == 'captain' else (p2, p1))
                    pair_names.append((o_name, m_name))
                    pair_hids.append(own_hids + mate_hids + [o_hid, m_hid])
                    pair_team_names.append(own_names + mate_names + [o_name, m_name])
            scores = _score_partial_hands(bundle, hands)
            penalties = np.array(
                [
                    _summon_conflict_penalty(
                        hids,
                        ally_pen=0.12,
                        enemy_pen=0.08,
                        max_pure_fire=2,
                        extra_fire_pen=0.05,
                        zero_fire_pen=(0.10 if late_round else 0.0),
                        one_fire_pen=(0.03 if late_round else 0.0),
                        shiranui_no_na_pen=(0.05 if late_round else 0.0),
                        hero_names=(pair_team_names[i] if late_round else None),
                        no_dps_pen=(0.12 if late_round else 0.0),
                        single_dps_pen=0.0,
                    )
                    for i, hids in enumerate(pair_hids)
                ],
                dtype=np.float32,
            )
            scores = scores - penalties
            best_i = int(np.argmax(scores))
            chosen, mate_expected = pair_names[best_i]
            logger.info(
                f'DraftDuel: coop_ml joint pick role={role} choice={chosen} '
                f'(mate_expected={mate_expected}, score={scores[best_i]:.4f})'
            )
            return chosen

        # Single-side fallback (when mate offers not yet synced)
        hands = []
        cand_hids = []
        cand_team_names = []
        own_names = list(own or [])
        mate_names = list(mate or [])
        own_hids = [_resolve_hero_id(bundle, n) for n in own_names]
        mate_hids = [_resolve_hero_id(bundle, n) for n in mate_names]
        late_round = (len(own_names) >= 3)
        for o_name, o_enc in valid_offers:
            p1 = enc_own + [o_enc]
            p2 = enc_mate if enc_mate else [o_enc]  # avoid empty pad mask if mate unknown on round 1
            hands.append((p1, p2) if role == 'captain' else (p2, p1))
            cand_hids.append(own_hids + mate_hids + [_resolve_hero_id(bundle, o_name)])
            cand_team_names.append(own_names + mate_names + [o_name])
        scores = _score_partial_hands(bundle, hands)
        draft_pw = min(0.25, float(bundle.get('prior_weight', 0.0)))
        if bundle.get('prior') is not None and draft_pw > 0.0:
            wide_scores = np.array(
                [_score_team_hierarchical(bundle, [h for h in hids if h is not None]) for hids in cand_hids],
                dtype=np.float32,
            )
            scores = (1.0 - draft_pw) * scores + draft_pw * wide_scores
        penalties = np.array(
            [
                _summon_conflict_penalty(
                    hids,
                    ally_pen=0.12,
                    enemy_pen=0.08,
                    max_pure_fire=2,
                    extra_fire_pen=0.05,
                    zero_fire_pen=(0.10 if late_round else 0.0),
                    one_fire_pen=(0.03 if late_round else 0.0),
                    shiranui_no_na_pen=(0.05 if late_round else 0.0),
                    trap_pen=0.0,
                    kaoru_lock_hp_pen=0.0,
                    hero_names=(cand_team_names[i] if late_round else None),
                    no_dps_pen=(0.12 if late_round else 0.0),
                    single_dps_pen=0.0,
                )
                for i, hids in enumerate(cand_hids)
            ],
            dtype=np.float32,
        )
        scores = scores - penalties
        best_i = int(np.argmax(scores))
        chosen = valid_offers[best_i][0]
        score_str = ', '.join(f'{valid_offers[i][0]}={scores[i]:.4f}' for i in range(len(valid_offers)))
        logger.info(f'DraftDuel: coop_ml pick role={role} choice={chosen} ({score_str})')
        return chosen
    except Exception as exc:
        logger.warning(f'DraftDuel: coop_ml pick failed: {exc}')
        return None


def recommend_lineup(own, mate, own_details=None, mate_details=None):
    """Recommend 3+3 deployment maximizing 2+ floor score using BattleValueNet (ONNX).

    Note: ``own`` is captain's 5 heroes and ``mate`` is member's 5 heroes (matching
    the existing OAS contract in deployment.py).
    """
    try:
        bundle = _load()
        cap_map = _detail_map(own_details)
        mem_map = _detail_map(mate_details)

        cap_cards = [(n, e) for n in (own or []) if (e := _encode_card(bundle, n, cap_map.get(n))) is not None]
        mem_cards = [(n, e) for n in (mate or []) if (e := _encode_card(bundle, n, mem_map.get(n))) is not None]
        if len(cap_cards) < 3 or len(mem_cards) < 3:
            return None

        # Deterministic sort by hero name so both captain and member evaluate identically
        cap_cards.sort(key=lambda x: x[0])
        mem_cards.sort(key=lambda x: x[0])

        combos = []
        teams_enc = []
        teams_hids = []
        teams_names = []
        for c_sub in itertools.combinations(cap_cards, 3):
            for m_sub in itertools.combinations(mem_cards, 3):
                c_names = [x[0] for x in c_sub]
                m_names = [x[0] for x in m_sub]
                combos.append((c_names, m_names))
                teams_enc.append([x[1] for x in c_sub] + [x[1] for x in m_sub])
                teams_hids.append([_resolve_hero_id(bundle, n) for n in (c_names + m_names)])
                teams_names.append(c_names + m_names)

        scores = _score_lineups_floor(bundle, teams_enc, teams_hids=teams_hids, teams_names=teams_names)
        best_i = int(np.argmax(scores))
        best_cap, best_mem = combos[best_i]
        result = {'captain': best_cap, 'member': best_mem}
        logger.info(f'DraftDuel: coop_ml lineup {result} (floor_score={scores[best_i]:.4f})')
        return result
    except Exception as exc:
        logger.warning(f'DraftDuel: coop_ml lineup failed: {exc}')
        return None
