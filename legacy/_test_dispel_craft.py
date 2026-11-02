# -*- coding: utf-8 -*-
"""「アーツ駆動解除」战技实现回归（2026-11-02 玩家反馈）。

玩家："解除驱动技能完全没有用啊，打了三十多次一次都没有成功解除"。
数据：所有带解除驱动描述的战技只加 status 550（case 1059
InterruptSpellingSkill）；旧服务器只实现了妨害石英，战技完全没有处理。

D1 dispel_skills.json：文本含「確率」=30% / 无「確率」=100% / 写 25% 用 25%
D2 必发战技（121251 雷光撃）：打断敌方咏唱 + cancel_spell + cum_dispel
D3 普通战技不打断
D4 概率战技掷骰失败 → 不打断
D5 敌方战技同样能打断玩家咏唱
"""
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B  # noqa: E402

FAIL = []


def chk(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAIL.append(msg)


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def polls(conn):
    out = []
    for _, u32, s32, strs in conn.pushes:
        if s32 and s32[0] and s32[0][0] == B.POLLING_END and strs and strs[0]:
            slots = strs[0]
            if slots[0] == "1" and len(slots) == 1:
                continue
            out.append(tuple(slots))
    return out


def last_infos(conn):
    ps = [p for p in polls(conn) if len(p) >= 2]
    if not ps:
        return []
    main, tick = ps[-1]
    raw = tick if (main == "[]" and tick != "[]") else main
    try:
        return json.loads(raw)
    except ValueError:
        return []


def make_conn(mob_role=100128, hp=50000.0, spd=16.0, atk=9301):
    c = FakeConn({})
    spec = {"roles": [mob_role], "uids": ["t-%s" % mob_role], "group": 1,
            "lv": 1, "spds": [spd], "hps": [hp], "atk": atk, "atk_list": [atk]}
    B.run_auto_battle(c, spec)
    _efo = B.enemy_first_order(c)
    for _k in list(c.state.get("pstatus") or {}):
        if int(_k) >= _efo:
            c.state["pstatus"].pop(_k)
    n_pl = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
    c.state["role_hp"] = [5000] * n_pl
    c.state["role_hp_max"] = [5000] * n_pl
    c.pushes.clear()
    return c


def cast_enemy(c, efo):
    B._spelling_set(c, efo, 1142, 0, (3, 3))


def attack(c, caster, target, skill):
    strs = [json.dumps([int(caster) + 1]), json.dumps([int(target) + 1]),
            json.dumps(int(skill)), json.dumps({"x": 7, "y": 5})]
    return B.on_player_attack(c, strs)


# ---- D1 数据表 ----------------------------------------------------------
chk(abs(B._dispel_skill_rate(121251) - 1.0) < 1e-6,
    "D1 无「確率」战技 121251 = 100%")
chk(abs(B._dispel_skill_rate(120241) - 0.30) < 1e-6,
    "D1 「確率」战技 120241 = 30%")
chk(abs(B._dispel_skill_rate(12369) - 0.25) < 1e-6,
    "D1 文本 25% 战技 12369 = 25%")
chk(B._dispel_skill_rate(8012) == 0.0, "D1 普通战技不是解除技")
# 升级链路：LV2+ 的 _note3 写「駆動解除の確率+15%」「追加効果の発生確率+15%」
chk(abs(B._dispel_skill_rate(120242) - 0.45) < 1e-6,
    "D1 桜花斬 Ⅱ(LV2) = 30% + 15%")
chk(abs(B._dispel_skill_rate(120243) - 0.60) < 1e-6,
    "D1 桜花斬 Ⅲ(LV3) = 30% + 15%×2")
chk(abs(B._dispel_skill_rate(123432) - 0.35) < 1e-6,
    "D1 炎傷系 LV2 = 30% + 5%")
chk(abs(B._dispel_skill_rate(121702) - 0.55) < 1e-6,
    "D1 アークフェンサー・改 Ⅱ = 30%+10%(改)+15%(LV2)")
# 档位：改 +10% / EX +20% / 極 +30%
chk(abs(B._dispel_skill_rate(120331) - 0.40) < 1e-6,
    "D1 桜花斬・改 = 30% + 10%")
chk(abs(B._dispel_skill_rate(121191) - 0.50) < 1e-6,
    "D1 百烈撃・EX = 30% + 20%")
chk(abs(B._dispel_skill_rate(1210131) - 0.60) < 1e-6,
    "D1 百烈撃・極 = 30% + 30%")

# ---- D2 必发战技打断敌方咏唱 -------------------------------------------
c = make_conn()
efo = B.enemy_first_order(c)
cast_enemy(c, efo)
c.pushes.clear()
ok = attack(c, 0, efo, 121251)
chk(ok, "D2 战技发动成功")
chk(B._spelling_get(c, efo) is None, "D2 敌方咏唱账本已清")
infos = last_infos(c)
ai = (infos[0].get("attackees_info") or {}).get(str(efo)) if infos else {}
chk(bool(ai and ai.get("cancel_spell") is True), "D2 伤害包带 cancel_spell")
chk(int((c.state.get("achv_cum") or {}).get("cum_dispel") or 0) >= 1,
    "D2 cum_dispel 计数 +1")

# ---- D3 普通战技不打断 ---------------------------------------------------
c3 = make_conn()
efo3 = B.enemy_first_order(c3)
cast_enemy(c3, efo3)
c3.pushes.clear()
attack(c3, 0, efo3, 8012)
chk(B._spelling_get(c3, efo3) is not None, "D3 普通战技保留敌方咏唱")

# ---- D4 概率战技掷骰失败不打断 ------------------------------------------
c4 = make_conn()
efo4 = B.enemy_first_order(c4)
cast_enemy(c4, efo4)
c4.pushes.clear()
_orig_random = random.random
random.random = lambda: 0.99
try:
    attack(c4, 0, efo4, 120241)
finally:
    random.random = _orig_random
chk(B._spelling_get(c4, efo4) is not None, "D4 30% 战技掷骰失败 → 不打断")

# ---- D5 敌方战技打断玩家咏唱 --------------------------------------------
c5 = make_conn()
efo5 = B.enemy_first_order(c5)
B._spelling_set(c5, 0, 180, efo5, (3, 3))      # 玩家 0 正在咏唱
cancel = []
n = B._try_disrupt_spelling(c5, efo5, 121251, [0], None, cancel)
chk(n == 1 and cancel == [0], "D5 敌方战技解除玩家咏唱（cancel_orders）")
chk(B._spelling_get(c5, 0) is None, "D5 玩家咏唱账本已清")

# ---- D6 妨害石英：按物品说明的真实概率（10%-40%），不是 15+5×lv ----------
c6 = make_conn()
_rid6 = int(B.player_starter_roles(c6)[0])
c6.state["orbments"] = {
    "role-local-%s" % _rid6: {"iids": {"1": 308010}}}
chk(abs(B._kansho_rate(c6, 0) - 0.20) < 1e-6,
    "D6 妨害+9(308010) = 20%（物品说明）")
c6.state["orbments"]["role-local-%s" % _rid6] = {
    "master_iid": 329004}
chk(abs(B._kansho_rate(c6, 0) - 0.25) < 1e-6,
    "D6 329004 = 25%（M 槽/其他妨害系列）")
c6.state["orbments"] = {}
chk(B._kansho_rate(c6, 0) == 0.0, "D6 没装妨害石英 = 0")

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
