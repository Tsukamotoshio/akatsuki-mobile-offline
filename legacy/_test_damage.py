# -*- coding: utf-8 -*-
"""③⁶² 正常伤害（2026-10-16 凌晨）：玩家伤害从固定 9999 改为设计表实算。

公式（battle.player_damage）：
    DMG = max(1, round(ATK × power/100 × 乱数(±5%) − DEF))
    普攻/クラフト/S技 = STR vs DEF；アーツ = ATS vs ADF（skill._atkType==1）。

覆盖：
  D0 battle_meta.json 数据核（8012/120211/180/124071 的 power+atkType）；
  D1 实战编队（2505/302/62112/62006）普攻：每人伤害落在各自 str 的公式区间；
  D2 アーツ：魔法口径（ATS vs ADF，105%）——若错用 STR 会立刻越界；
  D3 クラフト（power 120）：区间应高于同角色的普攻（power 100）区间；
  D4 quest102 第 2 步：普攻伤害 0（血不动）、アーツ照常；
  D5 击杀：残血怪被正常伤害击倒（202 EndBattle + 血量账本 0）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import achv as A
import battle as B
import quests as Q
import role_attrs as RA

Q.persist = lambda conn: None

ROSTER = [2505, 302, 62112, 62006]      # 生产档的实战编队


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def polls(conn):
    """225 的技能载荷槽（跳过分片第一包 "1"）。返回 [(主槽, 副槽), ...]。"""
    out = []
    for _, u32, s32, strs in conn.pushes:
        if s32 and s32[0] and s32[0][0] == B.POLLING_END and strs and strs[0]:
            slots = strs[0]
            if slots[0] == "1" and len(slots) == 1:
                continue
            out.append(tuple(slots))
    return out


def last_infos(conn):
    """最后一条 225 载荷里的 BattleAttackInfo 列表。"""
    ps = polls(conn)
    if not ps:
        return []
    main, tick = ps[-1]
    raw = tick if (main == "[]" and tick != "[]") else main
    try:
        return json.loads(raw)
    except ValueError:
        return []


def has(conn, cmd):
    return any(p[1] and p[1][0] and p[1][0][0] == cmd for p in conn.pushes)


def make_conn(mob_role=100128, hp=50000.0, spd=16.0, atk=9301):
    """一场最小战斗（1 只怪）+ 实战编队 + 我方血量账本。"""
    c = FakeConn({})
    c.state["deploy"] = list(ROSTER)
    spec = {"roles": [mob_role], "uids": ["t-%s" % mob_role], "group": 1,
            "lv": 1, "spds": [spd], "hps": [hp], "atk": atk, "atk_list": [atk]}
    B.run_auto_battle(c, spec)
    n_pl = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * n_pl
    c.state["role_hp_max"] = [5000] * n_pl
    # ③⁷⁹g：本测只验**基础伤害公式**；被动/Command/微笑的数值另见
    # _test_lixia_passives.py（不清掉的话 62112 的 STR+15%/ダメージ+350%
    # 会把公式区间全部顶穿）。
    c.state["passive_fx"] = {}
    c.state["passive_status_params"] = {}
    c.state["pstatus"] = {}
    # ③⁸⁸：AT 奖励 Critical 会让公式区间随机 ×1.5；本测只验基础公式。
    c.state["at_bonus_queue"] = []
    for _k in ("at_crit_actor", "at_guard", "at_death_actor"):
        c.state[_k] = {}
    c.pushes.clear()
    return c


def attack(c, caster, skill, tgt, is_spell=False):
    c.pushes.clear()
    strs = [json.dumps([caster + 1]), json.dumps([tgt + 1]),
            json.dumps(skill), json.dumps({"x": 7, "y": 4})]
    assert B.on_player_attack(c, strs, is_spell=is_spell), "on_player_attack 应成功"
    return last_infos(c)[0]


def stat_of(role, key, lv=1, conn=None):
    """③⁸⁷：玩家最终属性（role_attrs = 装备/回路/衣装/潜在力/星盘全算）。

    敌方仍用客户端怪物公式 _mob_attrs（key 用属性 id 6/7/8/9 调用）。
    """
    if key.isdigit():
        return float((RA._mob_attrs(role, lv) or {}).get(int(key)) or 0)
    a = RA.player_attrs(conn, role) or {}
    aid = {"str": 6, "def": 7, "ats": 8, "adf": 9, "spd": 10}[key]
    return float(a.get(aid) or 0)


def dmg_range(atk, power, dfn):
    lo = atk * power / 100.0 * (1 - B.PLAYER_DMG_RANDOM) - dfn
    hi = atk * power / 100.0 * (1 + B.PLAYER_DMG_RANDOM) - dfn
    return (max(1, int(lo) - 1), max(1, int(hi) + 1))


print("================ ③⁶² 正常伤害 ================")

# ---- D0 battle_meta.json 数据核 ----
meta = B._battle_meta()
assert meta.get("8012")[:2] == [100.0, 0], meta.get("8012")
assert meta.get("120211")[:2] == [120.0, 0], meta.get("120211")
assert meta.get("180")[:2] == [105.0, 1], meta.get("180")
assert meta.get("124071")[:2] == [300.0, 0], meta.get("124071")
print("D0 OK：battle_meta（8012=100 物 / 120211=120 物 / 180=105 魔 / S技=300）")

# ---- D1 实战编队普攻：每人 = 自己的 str 公式区间 ----
c1 = make_conn(hp=50000.0)
efo1 = B.enemy_first_order(c1)
assert efo1 == 4, ("编队 4 人，敌人应从 Order 4 起", efo1)
mdef1 = stat_of(100128, "7", 1)
assert mdef1 > 0, mdef1
for o in range(4):
    info = attack(c1, o, 8012, efo1)
    d = -int(info["attackees_info"][str(efo1)]["diff_hp"])
    lv = A._role_lv(c1, ROSTER[o])
    atk = stat_of(ROSTER[o], "str", 1, c1)
    lo, hi = dmg_range(atk, 100.0, mdef1)
    assert lo <= d <= hi, ("普攻伤害应在公式区间", ROSTER[o], d, (lo, hi))
    print("  role %s lv%s str=%s → 普攻 %d（区间 %s）"
          % (ROSTER[o], lv, round(atk, 1), d, (lo, hi)))
print("D1 OK：4 人普攻全部落在各自 str 的公式区间")

# ---- D2 アーツ：魔法口径（ATS vs ADF）----
c2 = make_conn(hp=50000.0)
efo2 = B.enemy_first_order(c2)
m_adf2 = stat_of(100128, "9", 1)
c2.state["role_ep"] = {}
assert B.on_player_spell(c2, [1, 180], [json.dumps({"x": 7, "y": 4})])
info2 = attack(c2, 0, 180, efo2, is_spell=True)
d2 = -int(info2["attackees_info"][str(efo2)]["diff_hp"])
atk2 = stat_of(ROSTER[0], "ats", 1, c2)
lo2, hi2 = dmg_range(atk2, 105.0, m_adf2)
assert lo2 <= d2 <= hi2, ("アーツ伤害应在 ATS vs ADF 区间", d2, (lo2, hi2))
# 反向对照：STR vs DEF 的物理区间明显更高（2505 str>>ats），伤害不应落进去
s_lo, s_hi = dmg_range(stat_of(ROSTER[0], "str", 1, c2), 105.0, mdef1)
assert not (s_lo <= d2 <= s_hi) or (lo2, hi2) == (s_lo, s_hi), \
    ("アーツ走的是 ATS，不是 STR", d2, (lo2, hi2), (s_lo, s_hi))
print("D2 OK：アーツ 180 走魔法口径（ATS %s vs ADF %s → %d，区间 %s）"
      % (round(atk2, 1), m_adf2, d2, (lo2, hi2)))

# ---- D3 クラフト power 120：区间高于同角色普攻 ----
c3 = make_conn(hp=50000.0)
efo3 = B.enemy_first_order(c3)
info3 = attack(c3, 1, 120211, efo3)        # 302 的「我流・居合斬り」power=120
d3 = -int(info3["attackees_info"][str(efo3)]["diff_hp"])
atk3 = stat_of(302, "str", 1, c3)
lo3, hi3 = dmg_range(atk3, 120.0, mdef1)
n_lo, n_hi = dmg_range(atk3, 100.0, mdef1)
assert lo3 <= d3 <= hi3, ("クラフト伤害应在 power 120 区间", d3, (lo3, hi3))
assert lo3 > n_hi, ("power 120 的伤害区间应高于普攻", (lo3, hi3), (n_lo, n_hi))
print("D3 OK：クラフト 120211（power120）→ %d，区间 %s > 普攻区间 %s"
      % (d3, (lo3, hi3), (n_lo, n_hi)))

# ---- D4 quest102 第 2 步：普攻 0、アーツ照常（只对 100102）----
c4 = make_conn(mob_role=100102, hp=50000.0)
c4.state["dungeon_mob_uid"] = "t-100102"
_wo = Q.window_of
Q.window_of = lambda conn, qid: Q.WIN_ARTS
try:
    efo4 = B.enemy_first_order(c4)
    info4 = attack(c4, 0, 8012, efo4)
    assert -int(info4["attackees_info"][str(efo4)]["diff_hp"]) == 0, \
        "普攻应被弹开（伤害 0）"
    assert float(c4.state["mob_hp"][0]) == 50000.0, c4.state["mob_hp"]
    assert B.on_player_spell(c4, [1, 180], [json.dumps({"x": 7, "y": 4})])
    info4b = attack(c4, 0, 180, efo4, is_spell=True)
    d4 = -int(info4b["attackees_info"][str(efo4)]["diff_hp"])
    assert d4 >= 1, ("アーツ不受限", d4)
    assert float(c4.state["mob_hp"][0]) == 50000.0 - d4, c4.state["mob_hp"]
finally:
    Q.window_of = _wo
print("D4 OK：quest102 第2步（普攻 0 血不动 / アーツ %d）" % d4)

# ---- D4b 客户端アーツ命中结算走 101（is_spell=False）也不能被弹开 ----
c4b = make_conn(mob_role=100102, hp=50000.0)
c4b.state["dungeon_mob_uid"] = "t-100102"
_wo2 = Q.window_of
Q.window_of = lambda conn, qid: Q.WIN_ARTS
try:
    efo4b = B.enemy_first_order(c4b)
    assert B.on_player_spell(c4b, [1, 180],
                             [json.dumps({"x": 7, "y": 4})])
    info4c = attack(c4b, 0, 180, efo4b, is_spell=False)
    d4b = -int(info4c["attackees_info"][str(efo4b)]["diff_hp"])
    assert d4b >= 1, ("アーツ命中走 101 应按 sub_type 放行", d4b)
    assert float(c4b.state["mob_hp"][0]) == 50000.0 - d4b, c4b.state["mob_hp"]
finally:
    Q.window_of = _wo2
print("D4b OK：quest102 第2步，アーツ命中 101（is_spell=False）→ %d" % d4b)

# ---- D4c quest102 第2步：第 1 战那只（first_uid）不被弹开 ----
# 2026-10-26 实机：第 1 战打赢后窗口进 2；服务器重启/离开副本让同一只静态怪
# 重新长出来，玩家以为这是"第 1 战"，结果普攻/战技全被弹开。窗口 2 的
# アーツ限定只应针对下一只不同的怪；第 1 战那只仍是普通杂鱼。
c4c = make_conn(mob_role=100102, hp=50000.0)
c4c.state["dungeon_mob_uid"] = "t-100102"
c4c.state["q102"] = {"first_uid": "t-100102"}
_wo3 = Q.window_of
Q.window_of = lambda conn, qid: Q.WIN_ARTS
try:
    efo4c = B.enemy_first_order(c4c)
    info4d = attack(c4c, 0, 8012, efo4c)
    d4c = -int(info4d["attackees_info"][str(efo4c)]["diff_hp"])
    assert d4c >= 1, ("第 1 战怪在窗口 2 应可被普攻击伤", d4c)
    assert float(c4c.state["mob_hp"][0]) == 50000.0 - d4c, c4c.state["mob_hp"]
finally:
    Q.window_of = _wo3
print("D4c OK：quest102 第2步，第1战怪 first_uid 不被弹开 → %d" % d4c)

# ---- D4d quest102 第2步：非 100102 的考试怪正常受伤 ----
# 原版只有 100102 是「普通攻撃が効かない魔獣」；100101/100103 不该被整层限制。
c4d = make_conn(mob_role=100103, hp=50000.0)
c4d.state["dungeon_mob_uid"] = "t-100103"
c4d.state["q102"] = {"first_uid": "t-999999"}
_wo4 = Q.window_of
Q.window_of = lambda conn, qid: Q.WIN_ARTS
try:
    efo4d = B.enemy_first_order(c4d)
    info4e = attack(c4d, 0, 8012, efo4d)
    d4d = -int(info4e["attackees_info"][str(efo4d)]["diff_hp"])
    assert d4d >= 1, ("100103 不应被アーツ限定", d4d)
    assert float(c4d.state["mob_hp"][0]) == 50000.0 - d4d, c4d.state["mob_hp"]
finally:
    Q.window_of = _wo4
print("D4d OK：quest102 第2步，100103 普攻正常 → %d" % d4d)

# ---- D5 击杀：残血怪被正常伤害击倒 ----
c5 = make_conn(hp=50000.0)
c5.state["mob_hp"] = [1.0]
efo5 = B.enemy_first_order(c5)
attack(c5, 0, 8012, efo5)
assert float(c5.state["mob_hp"][0]) == 0.0, c5.state["mob_hp"]
assert has(c5, B.C2_END_BATTLE), "团灭应推 202 EndBattle"
print("D5 OK：残血怪一击致死（202 + 账本 0）")

print()
print("ALL OK")
