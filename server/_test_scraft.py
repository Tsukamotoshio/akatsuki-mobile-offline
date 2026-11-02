# -*- coding: utf-8 -*-
"""深夜12：敌方抢S（割り込みS技）+ GM 测试战斗 spec 自测。

规则：玩家出手（101/103）时，存活敌方里 CP>=100 且有 S技 的，抢在玩家动作
之前演一发 S技——塞进同一条 225 载荷的最前面；敌方 CP 归 0；时间轴只按玩家
这一手推进一次（226 x1）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def polls(conn):
    """225 的技能载荷：返回 info 列表 JSON 字符串（跳过分片包 "1"）。"""
    out = []
    for _, u32, s32, strs in conn.pushes:
        if s32 and s32[0] and s32[0][0] == B.POLLING_END and strs and strs[0]:
            # strings[0] = [主槽, 副槽]；非法术主槽=strs[0][0]，法术主槽=strs[0][1]
            slots = strs[0]
            if slots[0] == "1" and len(slots) == 1:
                continue
            out.append(slots[1] if slots[0] == "[]" else slots[0])
    return out


def count_endturn(conn):
    n = 0
    for _, u32, s32, strs in conn.pushes:
        if u32 and u32[0] and u32[0][0] == B.C2_END_TURN:
            n += 1
    return n


print("================ 抢S（割り込みS技） ================")

# ③⁹² 防御：S技不能来自 craft_learning（客户端 OrderMobs 不预载）
_t15103 = B.role_battle_info().get("15103") or {}
assert not _t15103.get("scraft"), \
    "15103 的 124661 不在 _skill1..6，不能当抢S用（会卡演出）"
print("S0 OK：15103 无预载 S技 -> scraft=0")

# S1 测试战斗 spec（= game_server._gm_test_mobs 的产物形状）
# ③⁹²：S技必须来自 role._skill1.._skill6（客户端 OrderMobs 只预载这些）。
# 800672 = 敌方版リィン，skills=[2548,2549,2550,2551(S技)] —— 可安全抢S。
spec = {"role": 800672, "hp": 99999, "enemy_cp": 95, "count": 1,
        "lv": 1, "group": 1}
tab = B.role_battle_info().get("800672") or {}
print("   800672 atk=%s scraft=%s spd=%s" %
      (tab.get("atk"), tab.get("scraft"), tab.get("spd")))
assert tab.get("scraft") in (tab.get("skills") or []), \
    "S技必须在预载技能列表里（否则客户端演出卡死）"
mobs = {
    "roles": [800672], "uids": ["gmt-800672-1"], "group": 1, "lv": 1,
    "spds": [float(tab.get("spd") or 30.0)], "hps": [99999.0],
    "atk": int(tab.get("atk") or B.MOB_ATK_SKILL),
    "atk_list": [int(tab.get("atk") or B.MOB_ATK_SKILL)],
    "scrafts": [int(tab.get("scraft"))],
    "hp_override": True, "enemy_cp": 95,
}
c = FakeConn({})
B.run_auto_battle(c, mobs)
efo = B.enemy_first_order(c)
assert c.state["cp"][efo] == 95, c.state["cp"]
assert c.state["mob_hp"] == [99999.0], c.state["mob_hp"]
print("S1 OK：spec 进场 -> 敌 CP=95、血量账本 99999（hp_override）")

# 我方血量账本（4 人份够用；PLAYER_ORDERS 由默认队伍定义固定）
n_pl = max(4, (max(B.PLAYER_ORDERS) + 1) if B.PLAYER_ORDERS else 1)
c.state["role_hp"] = [5000] * n_pl
c.state["role_hp_max"] = [5000] * n_pl


def player_attack(conn, skill=8012):
    strs = [json.dumps([1]), json.dumps([efo + 1]),
            json.dumps(skill), json.dumps({"x": 7, "y": 4})]
    conn.pushes.clear()
    ok = B.on_player_attack(conn, strs)
    assert ok, "玩家攻击应被受理"
    return polls(conn)


# S2 CP=95：不抢（玩家正常打；怪挨打 +5 -> 100）
pl = player_attack(c)
assert len(pl) == 1 and len(json.loads(pl[-1])) == 1, pl
assert c.state["cp"][efo] == 100, ("怪挨打 +5：95->100", c.state["cp"][efo])
# ③⁶² 起玩家伤害是正常值（非固定 9999）——记下 S2 这一击后的血量现值，
# S3 的抢S 载荷里应该带的就是它（中断信息在玩家这一手的伤害结算之前构造）。
hp_after_s2 = c.state["mob_hp"][0]
assert 99999 - hp_after_s2 >= 1, ("玩家普攻至少 1 点伤害", hp_after_s2)
print("S2 OK：CP95 不抢；怪挨打 +5 -> 100（血量 %s -> %s）"
      % (99999, hp_after_s2))

# S3 CP=100：抢S —— 载荷 = [S技, 玩家动作]；敌 CP 归 0；226 只一次
pl = player_attack(c)
# 210 SBreak[1, 敌Order] 必须在动作包（203）之前推（客户端据此做 AT 卡片跳顶）
_sb = [p for p in c.pushes if p[1] and p[1][0] and p[1][0][0] == B.C2_SBREAK]
assert _sb and _sb[-1][2] == [[1, efo]], ("应推 210 [1, order]", _sb)
_idx_sb = c.pushes.index(_sb[-1])
_idx_atk = next(i for i, p in enumerate(c.pushes)
                if p[1] and p[1][0] and p[1][0][0] == B.C2_ATTACK)
assert _idx_sb < _idx_atk, "210 必须在 203 动作包之前"
infos = json.loads(pl[-1])
assert len(infos) == 2, ("应两条：S技 + 玩家动作", len(infos))
s_info, p_info = infos
assert s_info["caster"] == [efo], s_info
assert int(s_info["skill"]) == mobs["scrafts"][0], s_info
assert int(p_info["skill"]) == 8012, p_info
assert c.state["cp"][efo] == 5, \
    ("S技清零后又被玩家这一击 +5", c.state["cp"][efo])
# ③⁸⁸：抢S 也改属性公式（不再是固定 8%）；只验确实掉血且账本一致
assert c.state["role_hp"][B.PLAYER_ORDERS[0]] < 5000, c.state["role_hp"]
assert s_info["attackees_info"][str(B.PLAYER_ORDERS[0])]["is_hit"] is True, \
    s_info["attackees_info"]
_ru = s_info["roles_data_update"]["role_update"]
assert _ru[str(efo)]["hp"] == int(hp_after_s2) and _ru[str(efo)]["cp"] == 0, \
    ("S技包带敌人血量现值（= 挨过 S2 一击后的账本）+ CP 归 0", _ru)
assert count_endturn(c) == 1, ("只推一次 226（不耗怪的 AT 回合）", count_endturn(c))
print("S3 OK：CP100 -> 抢S（S技在前/玩家动作在后），CP 归 0，226 x1，"
      "按属性公式掉血")

# S4 无 S技 的敌人：CP 再满也不抢
mobs2 = {**mobs, "scrafts": [0], "enemy_cp": 200}
c2 = FakeConn({})
B.run_auto_battle(c2, mobs2)
efo2 = B.enemy_first_order(c2)
c2.state["role_hp"] = [5000] * n_pl
c2.state["role_hp_max"] = [5000] * n_pl
c2.state["cp"][efo2] = 200
strs = [json.dumps([1]), json.dumps([efo2 + 1]),
        json.dumps(8012), json.dumps({"x": 7, "y": 4})]
assert B.on_player_attack(c2, strs)
pl2 = polls(c2)
assert len(json.loads(pl2[-1])) == 1, "无 S技不抢"
print("S4 OK：无 S技的敌人即使 CP 拉满也不抢")

# S5 game_server._gm_test_mobs 解析
import game_server as GS
m = GS._gm_test_mobs(spec)
assert m["roles"] == [800672] and m["hps"] == [99999.0] and m["enemy_cp"] == 95 \
    and m["scrafts"][0] and m["hp_override"], m
m2 = GS._gm_test_mobs({**spec, "enemy_art_rate": 1.0})      # ③⁶³
assert m2.get("enemy_art_rate") == 1.0, m2
print("S5 OK：_gm_test_mobs -> roles/hp/cp/scraft/hp_override/enemy_art_rate 全对")

print()
print("ALL OK")
