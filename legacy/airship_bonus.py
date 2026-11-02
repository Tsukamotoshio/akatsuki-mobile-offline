# -*- coding: utf-8 -*-
"""飞行船加成计算：照抄客户端 Game.AirshipSimulation.Bonus（CabinFinalBonusCalculator /
CabinTechBonusCalculator / CabinCrewBonusCalculator）和 Formula 各类。

每个舱室有最多 5 组加成（type、modifier、v1–v3、limit），每组三个值：
    值[j] = 表值[j] + 设备加成(j) + 船员加成(j)
再按"最终类型"套公式、超过 limit 截断，最后全船汇总。公式细节：
  设备（techs 里 add_type == 该组 type 的、按解锁顺序累计）：
      meth 1：累计 + mod；2：累计 × mod；3：取 mod；其它：归 0（客户端 EmptyFormula）
  船员（modifier 指向 crewmods；enable[j] 为 0 的值不算；逐个船员累加）：
      公式 1：(int)(a0 / a1)；2：(int)(a0 / a1 + a2 / a3)；3：(int)(a0 / 100 × a1)
      a0 = 属性[para1[j]]、a1 = alt1[j]、a2 = 属性[para2[j]]、a3 = alt2[j]（para 为 0 时属性取 0）
  最终类型：14 戦闘EXP / 15 セピス 取值[1]，8 探索技能恒 0，其余取值[0]

船员属性（客户端 RoleData 的 16 项，para 是 1 起的下标）：
    1 等级 2 0 3 稀有度 4 HP 5 EP 6 STR 7 DEF 8 ATS 9 ADF 10 SPD 11 DEX 12 AGL 13 MOV
    14 RNG 15 运 16 战斗评价
⚠️ 近似：属性用 role_stats.json 的基础值 + 成长 ×（等级 − 1），不含装备 / 回路 / 觉醒的加成
（同 achv._team_power 的下界做法）；EP、DEX、AGL、MOV、RNG、运没有数据，按 0。
战斗评价 = floor((HP×4 + STR×10 + ATS×10 + DEF×5 + ADF×5) × SPD / 200)。
"""
import json
import os

import airship as A

# BonusType（客户端 enum，从 1 起）
ADD_CREW_MAX, ADD_ITEM_STORAGE, REMAINS_STORAGE, DUNGEON_BACKPACK, MORALE = 1, 2, 3, 4, 5
CAMP, PRODUCTION, EXPLORATION, EXP_LUCK, EXP_LEVEL, EXP_SUCCESS = 6, 7, 8, 9, 10, 11
RECIPE, PRODUCTION_TIME_DOWN, BATTLE_EXP, SEPIT, COLLECTION = 12, 13, 14, 15, 16

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROLE_STATS = None
_ROLE_RARITY = None


def _stats_table():
    global _ROLE_STATS
    if _ROLE_STATS is None:
        try:
            with open(os.path.join(_HERE, "role_stats.json"), encoding="utf-8") as f:
                _ROLE_STATS = json.load(f)
        except (OSError, ValueError):
            _ROLE_STATS = {}
    return _ROLE_STATS


def _rarity(rid):
    global _ROLE_RARITY
    if _ROLE_RARITY is None:
        try:
            import design as D
            _ROLE_RARITY = {int(k): int(v.get("_rarity") or 0) for k, v in D.table("role").items()}
        except Exception:
            _ROLE_RARITY = {}
    return _ROLE_RARITY.get(int(rid), 0)


def role_params(conn, uid):
    """船员属性表（16 项，para 下标 = 位置 + 1）。找不到角色返回全 0。"""
    zero = [0.0] * 16
    try:
        import player_data as PD
        import rewards as RW
        ent = PD.uid_index(conn).get(uid)
        if not ent:
            return zero
        rid = int(ent[0])
        s = _stats_table().get(str(rid))
        lv = max(1, int(RW.role_level(conn, rid, uid)[0]))
    except Exception:
        return zero
    if not s:
        return [float(lv), 0, float(_rarity(rid))] + [0.0] * 13
    n = lv - 1

    def g(k):
        return float(s.get(k) or 0) + float(s.get(k + "r") or 0) * n
    hp, st, de, ats, adf, spd = g("hp"), g("str"), g("def"), g("ats"), g("adf"), g("spd")
    score = int((hp * 4 + st * 10 + ats * 10 + de * 5 + adf * 5) * spd / 200.0) if spd > 0 else 0
    return [float(lv), 0.0, float(_rarity(rid)), hp, 0.0, st, de, ats, adf, spd,
            0.0, 0.0, 0.0, 0.0, 0.0, float(score)]


def _div(a, b):
    return a / b if b else 0.0


def crew_formula(kind, r):
    if kind == 1:
        return int(_div(r[0], r[1]))
    if kind == 2:
        return int(_div(r[0], r[1]) + _div(r[2], r[3]))
    if kind == 3:
        return int(r[0] / 100.0 * r[1])
    return 0


def tech_value(cab, add_type, j):
    """设备加成（第 j 个值）：按解锁顺序累计，meth 为 0 / 未知的会把累计清零。"""
    num = 0
    for tid in cab.get("tech") or []:
        t = A.data()["techs"].get(str(int(tid)))
        if not t or int(t["add_type"]) != int(add_type):
            continue
        meth, mod = int(t["meth"][j]), int(t["mod"][j])
        num = num + mod if meth == 1 else num * mod if meth == 2 else mod if meth == 3 else 0
    return num


def crew_value(conn, cab, mod_id, j):
    m = A.data()["crewmods"].get(str(int(mod_id))) if int(mod_id or 0) else None
    if not m or not m["enable"][j]:
        return 0
    total = 0
    for uid in cab.get("crew") or []:
        p = role_params(conn, uid)
        a0 = p[int(m["para1"][j]) - 1] if m["para1"][j] else 0.0
        a2 = p[int(m["para2"][j]) - 1] if m["para2"][j] else 0.0
        total += crew_formula(int(m["formula"][j]), [a0, float(m["alt1"][j]), a2, float(m["alt2"][j])])
    return total


def final_value(add_type, vals):
    if add_type in (BATTLE_EXP, SEPIT):
        return vals[1]
    if add_type == EXPLORATION or add_type not in range(1, 17):
        return 0
    return vals[0]


def cabin_bonus(conn, cab):
    """舱室的各组加成：[{"type", "values": [v1, v2, v3], "final"}]，final 已按 limit 截断。"""
    row = A.cabin_row(cab["cabin_id"])
    out = []
    for add in row["additions"]:
        t = int(add["type"])
        if not t:
            continue
        vals = [int(add["v"][j]) + tech_value(cab, t, j) + crew_value(conn, cab, add["mod"], j)
                for j in range(3)]
        out.append({"type": t, "values": vals, "final": min(int(final_value(t, vals)), int(add["limit"]))})
    return out


def produce_line_count(conn, cab):
    """生产线数 = 1 + 生产类加成（客户端 ProduceLineCount）。"""
    return 1 + sum(b["final"] for b in cabin_bonus(conn, cab) if b["type"] == PRODUCTION)


def ship_totals(conn, cabins=None):
    """全船汇总：{BonusType: 总值}（探索技能除外）。"""
    tot = {}
    for cab in (cabins if cabins is not None else A.state(conn)["cabins"]).values():
        for b in cabin_bonus(conn, cab):
            if b["type"] != EXPLORATION:
                tot[b["type"]] = tot.get(b["type"], 0) + b["final"]
    return tot


def ship_stats(conn, cabins=None):
    """客户端 PlayerAirship 的几个派生值：乗船人数 / 倉庫 / 遺物保管 / 探索バッグ / 士気。"""
    row = A.rank_row(A.state(conn)["rank"])
    t = ship_totals(conn, cabins=cabins)
    return {"passengers": row["crew"] + t.get(ADD_CREW_MAX, 0),
            "storage": row["storage"] + t.get(ADD_ITEM_STORAGE, 0),
            "conserve": row["conserve"] + t.get(REMAINS_STORAGE, 0),
            "backpack": row["backpack"] + t.get(DUNGEON_BACKPACK, 0),
            "morale": row["morale"] + t.get(MORALE, 0)}


def battle_bonus_pct(conn):
    """战斗结算加成（百分点）：(战斗经验, セピス)。船員室 / 七耀教会等舱室的加成类型 14 / 15。
    没碰过飞行船的存档直接 (0, 0)，不建档。"""
    if not conn.state.get("airship"):
        return 0, 0
    t = ship_totals(conn)
    return t.get(BATTLE_EXP, 0), t.get(SEPIT, 0)


def apply_battle_bonus(conn, total_exp, sepiths):
    """把飞行船加成乘进一场战斗的经验和耀晶片，返回 (经验, 耀晶片 dict)。"""
    exp_pct, sep_pct = battle_bonus_pct(conn)
    if exp_pct:
        total_exp = int(total_exp) * (100 + exp_pct) // 100
    if sep_pct:
        sepiths = {t: int(n) * (100 + sep_pct) // 100 for t, n in sepiths.items()}
    return total_exp, sepiths
