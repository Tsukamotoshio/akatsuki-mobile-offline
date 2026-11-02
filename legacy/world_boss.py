# -*- coding: utf-8 -*-
"""七曜日世界BOSS 行为数据（2026-10-26 用户 docx）。

只放**数据**和纯函数；战斗引擎（battle.py）负责执行。
每个 profile 对应客户端 role 990300-990306 的 `_skill1..3/_commonAtk`，
因此列出的技能都在客户端预载列表里（不要填 _skill1..3 以外的 id，
否则会 "Skill ... doesn't preload" 卡演出）。

docx 里的部分玩家技能（クレスト/アダマスガード/フォルテ/コバルトスフィア/
ローレライ/カラミティクロウ/A-リフレックス/ルナクレイズ）不在世界BOSS
role 的预载表里，用同一 BOSS 的 246xx 技能做**动作代用**，机制按 docx
执行并在战斗日志里写原名/代用说明。
"""

# 曜日顺序：0=月 … 6=日（与 challenge.WEEKDAY_BOSSES 对齐）
WEEKDAY_NAMES = ("月曜日", "火曜日", "水曜日", "木曜日", "金曜日", "土曜日", "日曜日")

# 玩家状态 id（status_meta.json 的常见战斗版）
ST_POISON = 101          # case 1046
ST_PETRIFY = 110         # case 1041
ST_BURN = 102            # case 1047
ST_FREEZE = 103          # case 1048
ST_SILENCE = 104         # case 1024 封技
ST_SEAL_ART = 105        # case 1025 封魔
ST_SLEEP = 106           # case 1043
ST_DARK = 107            # case 1045
ST_CONFUSE = 108         # case 1040
ST_STUN = 109            # case 1042
ST_PROVOKE = 224         # case 1088
ST_INSTAKILL = 141       # case 1056
# 属性低下：117 STR / 119 DEF / 121 ATS / 123 ADF / 125 SPD /
# 127 MOV / 129 DEX（case 517/519/521/523/525/527/529）
ST_STR_DOWN = 117
ST_DEF_DOWN = 119
ST_ATS_DOWN = 121
ST_ADF_DOWN = 123
ST_SPD_DOWN = 125
ST_MOV_DOWN = 127
ST_DEX_DOWN = 129
# 被击伤害 +N%（case 707 = DecreaseTotalDamageRate）
ST_TAKE_MORE = 207
# 属性被击有效率（case 712 IncreaseElementBeingDamaged；params=[回合, 元素, 值]）
ST_ELEM_TAKE_MORE = 216
# 回复量 -50%（case 715 DecreaseGainHp）
ST_HEAL_DOWN = 219

# 属性元素索引：1地 2水 3火 4风 5时 6空 7幻
ELEM_NAMES = ("地", "水", "火", "风", "时", "空", "幻")

# 抵抗表：(抵抗率%, 强制回合数 or None)
_R_MON = {
    "poison": (100, None), "petrify": (100, None),
    "burn": (85, 1), "freeze": (85, 1), "silence": (60, None),
    "dark": (85, 1), "sleep": (85, 1), "seal_art": (85, 1),
    "confuse": (85, 1), "stun": (85, 1), "provoke": (70, 1),
    "delay": (90, None), "stat_down": (50, 2),
    "instant_death": (95, None),
}
_R_TUE = dict(_R_MON)
_R_TUE.update({"poison": (85, 1), "petrify": (85, 1), "burn": (100, None),
               "freeze": (85, 1), "silence": (60, None),
               "dark": (85, 1), "sleep": (85, 1), "seal_art": (85, 1),
               "confuse": (85, 1), "stun": (85, 1),
               "provoke": (60, None), "delay": (90, None),
               "stat_down": (50, 2), "instant_death": (100, None)})
_R_WED = dict(_R_MON)
_R_WED.update({"poison": (70, 2), "petrify": (85, 1), "burn": (70, 2),
               "freeze": (100, None), "silence": (60, None),
               "dark": (85, 1), "sleep": (85, 1), "seal_art": (100, None),
               "confuse": (85, 1), "stun": (85, 1),
               "provoke": (90, 1), "delay": (90, None),
               "stat_down": (50, 2), "instant_death": (100, None)})
_R_THU = dict(_R_WED)
_R_THU.update({"poison": (85, 1), "burn": (70, 2), "silence": (85, None),
               "provoke": (90, 1)})
_R_FRI = dict(_R_WED)
_R_FRI.update({"poison": (70, 2), "petrify": (85, 1), "burn": (70, 2),
               "freeze": (100, None), "silence": (60, None),
               "seal_art": (100, None)})
# 土曜 docx：「所有异常状态有效率都是 100%」= 不抵抗（抵抗率 0）。
# 但即死另行豁免（2026-10-26 用户裁定：土曜改回即死免疫）。
_R_SAT = {k: (0, None) for k in _R_MON}
_R_SAT["instant_death"] = (100, None)
_R_SUN = {k: (0, None) for k in _R_MON}
_R_SUN["stat_down"] = (50, None)
_R_SUN["instant_death"] = (0, None)

PROFILES = {
    990300: {
        "weekday": 0, "name": "月曜日世界BOSS", "role_name": "ダークレジェンド・アルファ",
        "crafts": [24602, 24603], "arts": [24604],
        "weights": (10.0, 40.0, 40.0, 5.0, 5.0),
        "on_hit": [{"chance": 25, "statuses": [ST_PETRIFY, ST_POISON],
                    "turns": 3, "label": "石化/毒"}],
        "phase": "monday_double",
        "phase_queue": [{"kind": "art", "skill": 24604, "label": "ユグドラシエル"},
                        {"kind": "guard", "skill": 24603, "hits": 5,
                         "label": "アダマスガード"}],
        "resist": _R_MON,
        "elements": [100, 50, 100, 150, 120, 120, 120],
        "instant_cap_pct": 20,
    },
    990302: {
        "weekday": 1, "name": "火曜日世界BOSS", "role_name": "レッドヴィラージ",
        # 2026-10-27 用户第 1 条：24611「魔塊烈風」是**攻击型战技**
        # （power 140 + 炎伤），不是自我强化フォルテ。旧实现把它放进
        # self_arts 当 buff 用了。现改为 crafts，arts 只剩 24612。
        "crafts": [24610, 24611], "arts": [24612],
        "weights": (10.0, 40.0, 40.0, 5.0, 5.0),
        "on_hit": [{"chance": 25, "statuses": [ST_BURN, ST_SILENCE],
                    "turns": 3, "label": "炎伤/封技"}],
        "phase": "aoe_burn",
        "phase_queue": [{"kind": "art", "skill": 24612, "label": "クリムゾンレイ"}],
        "phase_party_status": {"id": ST_TAKE_MORE, "turns": 99,
                               "params": [99, 1, 30],
                               "label": "被击伤害+30%"},
        "resist": _R_TUE,
        "elements": [100, 150, 100, 50, 120, 120, 120],
        "defensive": {"target_pct": 50, "half_damage": True,
                      "self_debuff": True, "forte_stack": True},
        # docx：能力低下除 STR/ATS 降低 100% 吃（正常回合数）以外 50% 免疫
        "str_ats_down_full": True,
    },
    990301: {
        "weekday": 2, "name": "水曜日世界BOSS", "role_name": "デスムーン・アルファ",
        "crafts": [24606], "arts": [24607, 24608],
        "weights": (10.0, 40.0, 40.0, 5.0, 5.0),
        "on_hit": [{"chance": 25, "statuses": [ST_FREEZE, ST_SEAL_ART],
                    "turns": 3, "label": "冻结/封魔"}],
        "phase": "heal_block",
        "phase_queue": [{"kind": "art", "skill": 24608, "label": "アラウンドノア"}],
        "phase_party_status": {"id": ST_HEAL_DOWN, "turns": 99,
                               "params": [99, 0, 50],
                               "label": "HP回复-50%"},
        "resist": _R_WED,
        "elements": [150, 100, 50, 100, 120, 120, 120],
        "heal_per_turn": 2, "revive_once": 15, "heal_steal": 50,
    },
    990303: {
        "weekday": 3, "name": "木曜日世界BOSS", "role_name": "ルジョウ",
        "crafts": [24614], "arts": [24616, 24615],
        "weights": (10.0, 40.0, 40.0, 5.0, 5.0),
        "on_hit": [{"chance": 25, "statuses": [ST_SILENCE],
                    "turns": 3, "label": "封技"}],
        "phase": "thunder",
        "phase_queue": [{"kind": "art", "skill": 24616, "label": "サンダーシクリオン"}],
        "resist": _R_THU,
        "elements": [50, 100, 150, 100, 120, 120, 120],
        "evade_physical": 80, "layer_cycle": True,
    },
    990304: {
        "weekday": 4, "name": "金曜日世界BOSS", "role_name": "アークデーモン",
        "crafts": [24618], "arts": [24620, 24619],
        "weights": (10.0, 40.0, 40.0, 5.0, 5.0),
        "on_hit": [{"chance": 25, "statuses": [ST_INSTAKILL],
                    "turns": 0, "label": "即死"}],
        "phase": "doom",
        "phase_queue": [{"kind": "art", "skill": 24620, "label": "シャドーアポクリフ"}],
        "resist": _R_FRI,
        "elements": [100, 100, 100, 100, 100, 50, 150],
        "lifesteal": 50, "doom": True,
    },
    990305: {
        "weekday": 5, "name": "土曜日世界BOSS", "role_name": "ゴールデンスターク",
        "crafts": [24623], "arts": [24622, 24624],
        "weights": (10.0, 40.0, 40.0, 5.0, 5.0),
        "on_hit": [],
        "phase": "photon",
        "phase_queue": [{"kind": "art", "skill": 24624, "label": "フォトンシュート"},
                        {"kind": "art", "skill": 24624, "label": "フォトンシュート"}],
        "resist": _R_SAT,
        "elements": [100, 100, 100, 100, 150, 100, 50],
        "fixed_pct": 15, "phase_fixed_pct": 85,
        "magic_immune": True, "clear_debuffs_end": True,
        # 异常状态≥2 种或能力低下≥2 种时，无视 AT/异常立即 ダークマター
        "darkmatter_skill": 24622, "darkmatter_pct": 50,
    },
    990306: {
        "weekday": 6, "name": "日曜日世界BOSS", "role_name": "ブランバット",
        "crafts": [24626], "arts": [24628, 24627],
        "weights": (10.0, 40.0, 40.0, 5.0, 5.0),
        "on_hit": [{"chance": 25, "statuses": [ST_CONFUSE],
                    "turns": 3, "label": "混乱"}],
        "phase": "avalon",
        "phase_queue": [{"kind": "art", "skill": 24628, "label": "アヴァロンゲート"}],
        "phase_party_status": {"id": ST_ELEM_TAKE_MORE, "turns": 99,
                               "params": [99, 7, 100],
                               "label": "幻属性被击+100%"},
        "resist": _R_SUN,
        "elements": None,       # 进场随机
        "mode_cycle": True, "physical_immune": True,
    },
}

ROLE_ORDER = (990300, 990302, 990301, 990303, 990304, 990305, 990306)


def profile_for_role(role):
    try:
        return PROFILES.get(int(role))
    except (TypeError, ValueError):
        return None


def is_boss_role(role):
    return profile_for_role(role) is not None


def weekday_of(role):
    p = profile_for_role(role)
    return int(p["weekday"]) if p else -1


def skill_label(profile, skill_id):
    """给战斗日志用的 docx 原名（找不到就回退技能名）。"""
    if not profile:
        return ""
    for act in profile.get("phase_queue") or []:
        if int(act.get("skill") or 0) == int(skill_id):
            return act.get("label") or ""
    return ""


def formula_elements(profile):
    """静态元素有效率；周日返回 None（进场随机）。"""
    if not profile:
        return None
    return profile.get("elements")


def roll_sunday_elements(rng):
    """周日：随机 3 个属性 200%（30% 300 / 20% 400 / 50% 200），其余 0。"""
    import random as _r
    idx = list(range(1, 8))
    rng.shuffle(idx)
    chosen = idx[:3]
    out = [0, 0, 0, 0, 0, 0, 0]
    for e in chosen:
        roll = rng.random()
        out[e - 1] = 400 if roll < 0.20 else (300 if roll < 0.50 else 200)
    return out


def resist_for(profile, category):
    """返回 (抵抗率, 强制回合数) 或 (None, None)。"""
    if not profile:
        return None, None
    row = (profile.get("resist") or {}).get(category)
    if not row:
        return None, None
    return int(row[0]), row[1]


def status_category(add_id, case):
    try:
        add_id = int(add_id or 0)
        case = int(case or 0)
    except (TypeError, ValueError):
        return None
    # 特殊映射（与 battle._status_resist_chance 的 want_ids 一致）
    if add_id == ST_INSTAKILL or case == 1056:
        return "instant_death"
    if add_id == ST_PROVOKE or case in (1088, 1089):
        return "provoke"
    if case in (262, 263):
        return "delay"
    if add_id == ST_POISON or case == 1046:
        return "poison"
    if add_id == ST_PETRIFY or case == 1041:
        return "petrify"
    if add_id == ST_BURN or case == 1047:
        return "burn"
    if add_id == ST_FREEZE or case == 1048:
        return "freeze"
    if add_id == ST_SILENCE or case == 1024:
        return "silence"
    if add_id == ST_SEAL_ART or case == 1025:
        return "seal_art"
    if add_id == ST_SLEEP or case == 1043:
        return "sleep"
    if add_id == ST_DARK or case == 1045:
        return "dark"
    if add_id == ST_CONFUSE or case == 1040:
        return "confuse"
    if add_id == ST_STUN or case == 1042:
        return "stun"
    if case in (517, 519, 521, 523, 525, 527, 529, 531, 533, 535, 537,
                539, 541, 673, 675, 677, 679, 681, 683, 685, 687, 689,
                691, 693):
        return "stat_down"
    return None


def is_stat_down_category(category):
    return category == "stat_down"


def is_str_or_ats_down(add_id, case):
    return (int(add_id or 0) in (ST_STR_DOWN, ST_ATS_DOWN)
            or int(case or 0) in (517, 521))


def phase_party_status(profile):
    return profile.get("phase_party_status") if profile else None


def phase_queue(profile):
    return list(profile.get("phase_queue") or []) if profile else []


def on_hit_effects(profile):
    return list(profile.get("on_hit") or []) if profile else []


def weights(profile):
    w = profile.get("weights") if profile else None
    return tuple(w) if w else (10.0, 40.0, 40.0, 5.0, 5.0)


def element_value(profile, element, state=None):
    """返回该 BOSS 对元素的被击有效率（100=普通）。"""
    if not profile:
        return 100
    try:
        e = int(element)
        if e < 1 or e > 7:
            return 100
        if profile.get("elements") is None:
            vals = (state or {}).get("elements") or []
            if len(vals) >= 7:
                return int(vals[e - 1])
            return 100
        return int((profile.get("elements") or [100] * 7)[e - 1])
    except (TypeError, ValueError, IndexError):
        return 100


def all_element_text(elements):
    return " / ".join("%s%d%%" % (ELEM_NAMES[i], int(elements[i]))
                      for i in range(7))
