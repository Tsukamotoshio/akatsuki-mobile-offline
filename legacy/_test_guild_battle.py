# -*- coding: utf-8 -*-
"""公会设施属性 → 实战 自测（2026-10-17 wa64）。

用户："工会属性效果发动实战没效果"。
链路：guild_level 当前等级行 _skillID（56001-56066）→ skill_adds →
status 415xx（case 512-530）→
  * passive_inject：513 进状态池（图标/可视层）；
  * apply_guild_battle_bonus：开场 115 后 224 AttrUpdate 改 MaxHp/Hp/MaxEp/Ep；
  * 服务器战斗公式：STR%/ATS%（伤害）、DEF%/ADF%（减伤）、SPD%（ATB）。
覆盖：
  G1 当前存档（设施 2=HPの開発 Lv6 発動）→ skill 56051 / HP+24%；
  G2 passive_inject 把 41551 挂到每个先发；
  G3 apply_guild_battle_bonus：MaxHp/Hp 1240（1000×1.24）+ 224 载荷；
  G4 EP 设施（key3 Lv1 → 56006 = EP+25）：_max_ep 含 +25、224 更新；
  G5 伤害倍率 / 减伤 / ATB 速度。
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B      # noqa: E402
import rpc_ids as R     # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
real = json.load(open(os.path.join(HERE, "save_state.json"), encoding="utf-8"))


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def force_hp6(state):
    """测试固定设施 2 = HPの開発 Lv6 発動（不依赖当前存档设施状态）。"""
    g = state.setdefault("guild", {})
    g.setdefault("builds", {})["2"] = {"lv": 6, "xp": 0, "active": True}
    return state


def find_all(c, cmd, mod=None):
    out = []
    for x in c.pushes:
        if (mod is None or x[0] == mod) and x[1] and x[1][0] \
                and x[1][0][0] == cmd:
            out.append(x)
    return out


# ---- G1 当前存档：HP 設施 -------------------------------------------------
c = FakeConn(force_hp6(copy.deepcopy(real)))
skills = B._guild_battle_skill_ids(c)
assert 56051 in skills, skills              # 设施 2 Lv6 = HPが24%上昇
bonus = B._guild_battle_bonus(c)
assert abs(bonus["hp_pct"] - 24.0) < 1e-6, bonus
assert bonus["ep_flat"] == 0, bonus
# 2026-11-02 HP开发追加：当前设施 Lv6 → 开场 CP+15
assert bonus["start_cp"] == 15, bonus
print("G1 已発動 HP 设施 → 56051 / HP+24% / 开场CP+15 OK")

# ---- G2 passive_inject：41551 进状态池 ------------------------------------
c2 = FakeConn(force_hp6(copy.deepcopy(real)))
B.passive_inject(c2)
appends = find_all(c2, 513, R.C_STATUS)
ids = []
for _m, _u, _s, strs in appends:
    body = json.loads(strs[0][0])
    ids.append(int(body["status"]["id"]))
n_field = len(B.player_starter_roles(c2))
assert ids.count(41551) == n_field, (ids.count(41551), n_field, ids)
print("G2 passive_inject 挂 41551 ×%d OK" % n_field)

# ---- G3 apply_guild_battle_bonus：MaxHp/Hp → 1240 ------------------------
c3 = FakeConn(force_hp6(copy.deepcopy(real)))
n3 = B.enemy_first_order(c3)
c3.state["role_hp"] = [1000] * n3
c3.state["role_hp_max"] = [1000] * n3
B.apply_guild_battle_bonus(c3)
assert c3.state["role_hp"] == [1240] * n3, c3.state["role_hp"]
assert c3.state["role_hp_max"] == [1240] * n3, c3.state["role_hp_max"]
pushes = find_all(c3, B.C2_ATTR_UPDATE)
mx = [p[2][0] for p in pushes if p[2][0][1] == 2]
hp = [p[2][0] for p in pushes if p[2][0][1] == 1]
assert len(mx) == n3 and all(v[2] == 1240 for v in mx), mx
assert len(hp) == n3 and all(v[2] == 1240 for v in hp), hp
print("G3 开场 224 AttrUpdate：MaxHp/Hp=1240×%d OK" % n3)

# ---- G4 EP 设施：key3 Lv1 = 56006（EP+25） --------------------------------
c4 = FakeConn(copy.deepcopy(real))
g4 = c4.state.setdefault("guild", {})
g4.setdefault("builds", {})["3"] = {"lv": 1, "xp": 0, "active": True}
b4 = B._guild_battle_bonus(c4)
assert abs(b4["ep_flat"] - 25.0) < 1e-6, b4
assert 56006 in B._guild_battle_skill_ids(c4)
# _max_ep 含 +25
rid0 = B.player_starter_roles(c4)[0]
import player_data as PD                                   # noqa: E402
base_no = 0
c4.state["guild_bonus"] = {}
mx_none = B._max_ep(c4, 0)
# wa152：MaxEp 必须与客户端 RoleData.ConstructRole 一致（含衣装/潜在力/
# 装备的 EP 加成，见 role_attrs.player_attrs），不能只算设计 base + 回路槽。
import role_attrs as RA                                  # noqa: E402
pa = RA.player_attrs(c4, rid0, PD.base_uid_of(c4, rid0))
assert pa and mx_none == int(pa[4]), (mx_none, pa.get(4) if pa else None)
c4.state["guild_bonus"] = {"ep_flat": 25}
assert B._max_ep(c4, 0) == mx_none + 25, (mx_none, B._max_ep(c4, 0))
# apply → 224 MaxEp/Ep
n4 = B.enemy_first_order(c4)
c4.state["role_hp"] = [500] * n4
c4.state["role_hp_max"] = [500] * n4
B.apply_guild_battle_bonus(c4)
pushes = find_all(c4, B.C2_ATTR_UPDATE)
ep_max = [p[2][0] for p in pushes if p[2][0][1] == 4]
ep_cur = [p[2][0] for p in pushes if p[2][0][1] == 3]
# 每个 Order 的 EP 上限本来就不同（设计值 + 各自回路槽），不能拿 Order 0
# 的 mx_none 去比全部（wa64 写测试时队伍三人 EP 恰好同值，换队后暴露）。
assert len(ep_max) == n4, ep_max
for v in ep_max:
    assert v[2] == B._max_ep(c4, int(v[0])), (v, B._max_ep(c4, int(v[0])))
assert len(ep_cur) == n4, ep_cur
for v in ep_cur:
    assert v[2] == B._max_ep(c4, int(v[0])), (v, B._max_ep(c4, int(v[0])))
print("G4 EP+25：_max_ep / 224 MaxEp+Ep OK（base %d）" % mx_none)

# ---- G5 伤害倍率 / 减伤 / ATB --------------------------------------------
c5 = FakeConn({"guild_bonus": {"str_pct": 10, "ats_pct": 20,
                               "def_pct": 25, "adf_pct": 10,
                               "spd_pct": 5}})
assert abs(B._guild_atk_mult(c5, False) - 1.10) < 1e-9
assert abs(B._guild_atk_mult(c5, True) - 1.20) < 1e-9
assert B._guild_mitigate(c5, 100, magic=False) == 80
assert B._guild_mitigate(c5, 100, magic=True) == 91
# SPD：ATB 初始 delay 缩小
c5.state["battle_mobs"] = {"roles": [21], "spds": [10.0]}
atb = B._atb_units(c5)
assert atb[0][1] > B.ROLE_SPD.get(B.player_starter_roles(c5)[0],
                                  B.DEFAULT_ROLE_SPD), atb[0]
print("G5 STR/ATS 倍率、DEF/ADF 减伤、SPD ATB OK")

# ---- G6 HP开发追加开场 CP：LV1-7 = +10..+16 ------------------------------
for _lv in range(1, 8):
    _c6 = FakeConn(copy.deepcopy(real))
    _c6.state.setdefault("guild", {}).setdefault("builds", {})["2"] = {
        "lv": _lv, "xp": 0, "active": True}
    _b6 = B._guild_battle_bonus(_c6)
    assert _b6["start_cp"] == 9 + _lv, (_lv, _b6)
# 未发动 → 0
_c6i = FakeConn(copy.deepcopy(real))
_c6i.state.setdefault("guild", {}).setdefault("builds", {})["2"] = {
    "lv": 6, "xp": 0, "active": False}
assert B._guild_battle_bonus(_c6i)["start_cp"] == 0
print("G6 HP开发追加 CP：LV1-7 = +10..+16 / 未発動=0 OK")

# ---- G7 _apply_guild_start_cp：先发+替补全部 +10 -------------------------
_c7 = FakeConn(copy.deepcopy(real))
_n7 = B.enemy_first_order(_c7)
_c7.state["cp"] = {o: 25 for o in range(_n7)}
_n = B._apply_guild_start_cp(_c7, 10)
assert _n == _n7
assert all(_c7.state["cp"][o] == 35 for o in range(_n7)), _c7.state["cp"]
_cp_push = [p[2][0] for p in find_all(_c7, B.C2_ATTR_UPDATE)
            if p[2][0][1] == 5]
assert len(_cp_push) == _n7, _cp_push
assert all(v[2] == 35 for v in _cp_push), _cp_push
print("G7 开场 CP+10 → 25→35 ×%d（含替补）OK" % _n7)

print("ALL OK")
