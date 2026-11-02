# -*- coding: utf-8 -*-
"""战斗训练（book 0 第1-8章）/ 大乱闘（book 2）的敌人数量与数值调整。

2026-10-25 用户：
  1. 战斗训练除序章外，其余章节每一关的敌人数量都设为 6；
  2. 战斗训练和大乱斗的怪物数值太弱，统一加强。
新增（同日第二批）：
  3. 训练/大乱斗的敌方战技 AI 全部开启（enemy_craft_rate=1.0）；
  4. 大体型敌人（role._size=1，3x3）的训练关只放 1 只。

原版每关的完整敌人编成只有原服务器知道（见 build_trigger_mobs.py 考证），
本服此前用「图标皮肤的低级 role × 2」近似，HP 只有几百 → 一碰就死。
这里给训练/大乱斗单独一套难度表：

  * 训练（trigger 70001..，book=0 chapter>=1，含普通/困难/extra）：
    敌人数量固定 **6**；每只都按章节/难度套用 HP/STR/ATS/DEF/ADF/SPD。
  * 序章（trigger 70001..70210，book=0 chapter=0）：保留官方编成/人数，
    只把每只敌人的 HP 减半（2026-10-26 用户要求）。客户端血条在开场 115
    后用 224 同步，见 battle.apply_prologue_training_hp。
  * 大乱闘（trigger 801xx，book=2）：保留 quest._descOnPending 还原的
    BOSS/協力者阵容（2-5 人），只把数值按章节加强；BOSS 额外 ×1.5 HP。

实现方式：不改 trigger_mobs.json，而是在 `battle.trigger_mob_spec` 里对
这些 trigger 生成 `enemy_roles`（完整 RoleData + resume=true + attribute）。
这样客户端显示的血量/属性就是服务器实际用的数值（普通 mob_ids 模式下
客户端只会按 design role 的低等级算，无法显示强化后的数值）。
★ 等级保持 1：战斗结算 EXP = role._exp + (lv-1)*2，抬高 lv 会让训练关
  一次给几千经验；数值全部走 attribute 覆盖，不影响经验。
"""

import json
import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_EVENTS = None
_SIZES = None


def _role_size(rid):
    """role._size：0=1x1 / 1=3x3（role_sizes.json，与 battle 部署一致）。"""
    global _SIZES
    if _SIZES is None:
        try:
            with open(os.path.join(_HERE, "role_sizes.json"),
                      encoding="utf-8") as f:
                _SIZES = {int(k): int(v)
                          for k, v in (json.load(f) or {}).items()}
        except (OSError, ValueError):
            _SIZES = {}
    try:
        return int(_SIZES.get(int(rid), 0))
    except (TypeError, ValueError):
        return 0


def _events():
    global _EVENTS
    if _EVENTS is None:
        try:
            with open(os.path.join(_HERE, "training_events.json"),
                      encoding="utf-8") as f:
                _EVENTS = json.load(f)
        except (OSError, ValueError):
            _EVENTS = {}
    return _EVENTS


def _tune_table():
    """trigger_id -> {"kind": "training"/"royale", "chapter", "difficulty"}。"""
    out = {}
    for row in (_events() or {}).values():
        if int(row.get("_type") or 0) != 1:
            continue
        trig = int(row.get("_trigger") or 0)
        if not trig:
            continue
        book = int(row.get("_book") or 0)
        ch = int(row.get("_chapter") or 0)
        diff = int(row.get("_difficulty") or 0)
        if book == 0 and ch == 0:
            out[trig] = {"kind": "prologue", "chapter": 0,
                         "difficulty": diff}
        elif book == 0 and ch >= 1:
            out[trig] = {"kind": "training", "chapter": ch,
                         "difficulty": diff}
        elif book == 2:
            out[trig] = {"kind": "royale", "chapter": max(1, ch),
                         "difficulty": diff}
    return out


_TUNE = None


def tune_for(trigger_id):
    global _TUNE
    if _TUNE is None:
        _TUNE = _tune_table()
    return _TUNE.get(int(trigger_id or 0))


# 战斗训练：章节 → (HP, STR/ATS, DEF/ADF, SPD)
#   普通难度 ×1.0 / 困难 ×1.25 / extra ×1.5（HP/STR/ATS/DEF/ADF），
#   SPD 普通 +0 / 困难 +4 / extra +8。
TRAIN_TIER = {
    1: (35000, 1500, 800, 45),
    2: (45000, 1800, 950, 47),
    3: (55000, 2100, 1100, 50),
    4: (65000, 2400, 1250, 52),
    5: (80000, 2700, 1400, 55),
    6: (95000, 3000, 1550, 58),
    7: (110000, 3300, 1700, 61),
    8: (130000, 3600, 1850, 65),
}
DIFF_SCALE = {0: 1.0, 1: 1.25, 2: 1.5}
DIFF_SPD = {0: 0, 1: 4, 2: 8}

# 2026-10-26 用户：战斗训练第一章所有怪物 HP 缩减为当前 1/3。
# 只影响 book0 chapter1 的普通/困难/extra 三种编成；序章、第2-8章、
# 大乱闘不变。HP 在按章节/难度算完后乘这个系数（STR/ATS/DEF/ADF/SPD 不动）。
TRAIN_HP_SCALE = {1: 1.0 / 3.0}

# 2026-10-26 用户：战斗训练序章所有关卡的敌人 HP 减少一半。
# 与第1章的 1/3 不同，序章保留官方编成/人数/其它属性，只把 hps 减半；
# 客户端血条在开场 115 后用 224 Hp/MaxHp 同步（battle.apply_prologue_training_hp）。
PROLOGUE_HP_SCALE = 0.5

# 大乱闘：章节 → (HP, STR/ATS, DEF/ADF, SPD)
ROYALE_TIER = {
    1: (90000, 2800, 1500, 55),
    2: (100000, 3000, 1600, 58),
    3: (110000, 3200, 1700, 61),
    4: (120000, 3400, 1800, 64),
    5: (135000, 3700, 2000, 67),
    6: (150000, 4000, 2200, 70),
}


def _tier(kind, chapter, difficulty):
    if kind == "training":
        hp, atk, dfn, spd = TRAIN_TIER.get(
            int(chapter), TRAIN_TIER[8])
        sc = DIFF_SCALE.get(int(difficulty), 1.0)
        hp_sc = TRAIN_HP_SCALE.get(int(chapter), 1.0)
        return {
            "hp": int(round(hp * sc * hp_sc)),
            "atk": int(round(atk * sc)),
            "def": int(round(dfn * sc)),
            "spd": int(spd + DIFF_SPD.get(int(difficulty), 0)),
        }
    hp, atk, dfn, spd = ROYALE_TIER.get(int(chapter), ROYALE_TIER[6])
    return {"hp": int(hp), "atk": int(atk), "def": int(dfn),
            "spd": int(spd)}


def _full_attr(role, attrs, hp, atk, dfn, spd):
    """完整 RoleData.attribute 字典（含客户端必需的全键集）。

    challenge._enemy_role_data 只给 HP/CP/各种率；这里把 role 的 1-14
    基础属性也铺满，再覆盖 HP/STR/ATS/DEF/ADF/SPD，避免客户端 getter
    缺键（LuaTableConverter 会替换整个字典）。
    """
    import role_attrs as RA
    base = {}
    try:
        base = dict(RA._mob_attrs(int(role), 1) or {})
    except Exception:
        base = {}
    out = {
        "1": float(hp), "2": float(hp),
        "3": 100.0, "4": 100.0, "5": 0.0,
        "6": float(atk), "7": float(dfn), "8": float(atk), "9": float(dfn),
        "10": float(spd), "11": 4.0, "12": 15.0, "13": 8.0, "14": 1.0,
        "15": 0.0, "16": 0.0, "17": 0.0, "18": 0.0,
        "19": 0.0, "20": 0.0, "21": 0.0,
        "22": 0.0, "23": 0.0,
        "24": 100.0, "25": 0.0, "26": 0.0, "27": 0.0,
        "31": 0.0, "32": 0.0,
        "41": 100.0, "42": 100.0, "43": 100.0, "44": 100.0,
        "45": 100.0, "46": 100.0, "47": 100.0,
        "48": 100.0, "49": 0.0,
        "51": 0.0, "52": 0.0, "53": 0.0, "54": 0.0,
        "55": 0.0, "56": 0.0, "57": 0.0,
    }
    for k, v in base.items():
        try:
            out[str(int(k))] = float(v)
        except (TypeError, ValueError):
            continue
    # 覆盖项放最后（基础属性里也有 1/2/6-10）
    out["1"] = float(hp)
    out["2"] = float(hp)
    out["6"] = float(atk)
    out["8"] = float(atk)
    out["7"] = float(dfn)
    out["9"] = float(dfn)
    out["10"] = float(spd)
    for k, v in (attrs or {}).items():
        try:
            out[str(int(k))] = float(v)
        except (TypeError, ValueError):
            continue
    return out


def _role_data(role, uid, attrs, hp, atk, dfn, spd):
    return {
        "id": int(role),
        "level": 1,
        "uid": str(uid),
        "resume": True,
        "appear": True,
        "faction": 1,
        "attribute": _full_attr(role, attrs, hp, atk, dfn, spd),
        "crafts": [],
        "equipment": [0, 0, 0],
        "equipment_lv": [0, 0, 0],
        "equipment_item": {},
        "orbment": [0, 0, 0, 0, 0, 0, 0],
        "quartz": [0, 0, 0, 0, 0, 0, 0],
        "quartz_lv": [0, 0, 0, 0, 0, 0, 0],
    }


def apply(spec, trigger_id, mob_group):
    """在 trigger_mob_spec 的基础 spec 上套训练/大乱斗难度。"""
    tune = tune_for(trigger_id)
    if not tune:
        return spec
    kind = tune["kind"]
    chapter = tune["chapter"]
    # 序章：保留官方编成/人数/属性，只把敌人 HP 减半。
    # 客户端显示的血条上限在开场 115 后由 battle.apply_prologue_training_hp
    # 用这里的 hps 推 224 同步（否则界面还是设计值、服务器账本是减半值）。
    if kind == "prologue":
        hps = list(spec.get("hps") or [])
        spec["hps"] = [max(1.0, float(int(round(float(h) * PROLOGUE_HP_SCALE))))
                       for h in hps]
        spec["hp_override"] = True
        spec["train_prologue_hp"] = True
        spec["tuned"] = "prologue"
        return spec
    tier = _tier(kind, chapter, tune.get("difficulty") or 0)
    roles = list(spec.get("roles") or [])
    if not roles:
        return spec
    if kind == "training":
        # 2026-10-25 用户第 3 条：大体型敌人（3x3）的关卡只放 1 只，
        # 避免多只 3x3 在布阵格上重叠。其余关卡仍按 6 只铺。
        big = [int(r) for r in roles if _role_size(r) == 1]
        if big:
            n = 1
            roles = [big[0]]
        else:
            n = 6
            # 原 spec 只有一种怪（×2）；按循环铺到 6 只。
            roles = [int(roles[i % len(roles)]) for i in range(n)]
        uids = ["tmob-%s-%d" % (mob_group, i + 1) for i in range(n)]
        base_atks = list(spec.get("atk_list") or [])
        if not base_atks:
            base_atks = [int(spec.get("atk") or 0)] * len(spec["roles"])
        atk_list = [int(base_atks[i % len(base_atks)] or 0)
                    for i in range(n)]
        hps = [tier["hp"]] * n
        spds = [tier["spd"]] * n
        strs = [tier["atk"]] * n
        atss = [tier["atk"]] * n
        defs = [tier["def"]] * n
        adfs = [tier["def"]] * n
        er = [_role_data(roles[i], uids[i], {}, hps[i], tier["atk"],
                         tier["def"], spds[i]) for i in range(n)]
    else:
        # 大乱闘：保留 roster 阵容，只按章节加强；第 1 位= BOSS。
        n = len(roles)
        uids = list(spec.get("uids") or [])
        if len(uids) < n:
            uids += ["tmob-%s-%d" % (mob_group, i + 1)
                     for i in range(len(uids), n)]
        hps, spds, strs, atss, defs, adfs, atk_list = [], [], [], [], [], [], []
        er = []
        for i in range(n):
            boss = (i == 0)
            hp = int(round(tier["hp"] * (1.5 if boss else 1.0)))
            atk = int(round(tier["atk"] * (1.25 if boss else 1.0)))
            dfn = int(round(tier["def"] * (1.2 if boss else 1.0)))
            spd = tier["spd"]
            hps.append(hp)
            spds.append(spd)
            strs.append(atk)
            atss.append(atk)
            defs.append(dfn)
            adfs.append(dfn)
            atk_list.append(int(
                (spec.get("atk_list") or [spec.get("atk")])[
                    i % len(spec.get("atk_list") or [1])] or 0))
            er.append(_role_data(roles[i], uids[i], {}, hp, atk, dfn, spd))
    spec["roles"] = roles
    spec["uids"] = uids
    spec["hps"] = [float(x) for x in hps]
    spec["spds"] = [float(x) for x in spds]
    spec["strs"] = [float(x) for x in strs]
    spec["atss"] = [float(x) for x in atss]
    spec["defs"] = [float(x) for x in defs]
    spec["adfs"] = [float(x) for x in adfs]
    spec["atk_list"] = atk_list
    spec["lv"] = 1
    spec["hp_override"] = True
    spec["client_mob_ids"] = []
    spec["total_mob_ids"] = list(roles)
    spec["enemy_roles"] = er
    # 2026-10-25 用户第 2 条：训练/大乱斗的战技 AI 全部开启。
    # enemy_roles 走 resume=true → 客户端 SetMobRole 会把 role 的
    # `row.skills` 全部塞进 RoleData.arts，而 mob_skills 的 crafts 正是
    # row.skills 的子集 → BSC 一定预载，可以安全使用（wa168 只针对
    # craft_learning 全家桶里的未解锁 BSC）。1.0 = 有可用战技就必定使用。
    spec["enemy_craft_rate"] = 1.0
    spec["tuned"] = kind
    return spec
