# -*- coding: utf-8 -*-
"""测试战斗敌人：完整 RoleData + 全被动 + 敌方 HP 224 同步（wa157）。

E1 战斗工具 spec → enemy_roles(HP 2,000,000 / STR 5000) + 被动展开进 pstatus
E2 敌方微笑Ⅱ(case1068) 与 月光の凶刃(case1068) 的伤害%叠加
E3 敌方「魔法攻撃無効」(case772) 逐次消费，归零后失效
E4 敌方 DEF 强化(case518 +10%) 参与 player_damage 的减伤
E5 実战链路：爆雷符即死被 8244「一撃での戦闘不能を無効化」挡住；
   普通伤害照常落地，且攻击包后补发 224(Hp) 供脚下血条刷新
"""
import io
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import battle as B  # noqa: E402
import battle_log as BL  # noqa: E402
import game_server as GS  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None


class C:
    def __init__(self, state):
        self.state = state
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# ---------------------------------------------------------------------------
# E1：战斗工具 spec → enemy_roles + 被动
# ---------------------------------------------------------------------------
SPEC = {
    "role": 62112, "hp": 2000000.0, "count": 1, "lv": 40,
    "spd": 144.0, "str": 5000.0, "ats": 1500.0, "def": 2000.0,
    "adf": 1500.0, "ep": 500.0, "max_ep": 500.0,
    "enemy_cp": 100, "scene": 1, "enemy_role_data": True,
    "enemy_passives": [200001, 200021, 200041,
                       1322173, 1322183, 1322203],
    "enemy_crafts": [8076, 132231],
    "enemy_scraft": 1322162,
}
m = GS._gm_test_mobs(dict(SPEC))
assert m["hps"] == [2000000.0], m["hps"]
assert m["strs"] == [5000.0], m["strs"]
assert m["client_mob_ids"] == [] and m["total_mob_ids"] == [62112], m
er = m["enemy_roles"][0]
attr = er["attribute"]
assert attr["1"] == 2000000 and attr["2"] == 2000000, attr
assert attr["6"] == 5000 and attr["7"] == 2000 and attr["9"] == 1500, attr
assert attr["10"] == 144 and attr["3"] == 500 and attr["4"] == 500, attr
assert er["level"] == 40 and er["defaultScraft"] == 1322162, er
assert er["crafts"] == [8076, 132231], er["crafts"]

c = C({"deploy": [62112], "team_sub": [], "roles_owned": [62112],
       "craft_swap": {"6601": {}}})
B.run_auto_battle(c, m)
eo = B.enemy_first_order(c)
assert eo == 1, eo
pst = (c.state.get("pstatus") or {}).get(str(eo)) or []
ids = {int(it.get("id") or 0) for it in pst}
cases = {int(it.get("case") or 0) for it in pst}
for sid in (90991, 90993, 90995, 8109, 8432, 12308, 8244,
            12311, 12312, 12332):
    assert sid in ids, (sid, sorted(ids))
for case in (1068, 772, 1058, 516, 518, 528):
    assert case in cases, (case, sorted(cases))
assert sum(1 for p in c.pushes if p[1] and p[1][0] == [513]) >= 10
# enemy_roles 直传时，状态池 uid 必须用 RoleData.uid（客户端单位 uid），
# 不能用 battle_mobs["uids"] 的 gmt-…（否则图标/计数全挂到不存在的单位）。
_enemy_uid = str(er["uid"])
_513 = []
for p in c.pushes:
    if p[1] and p[1][0] == [513]:
        body = json.loads(p[3][0][0])
        _513.append((body.get("uid"),
                     int((body.get("status") or {}).get("id") or 0)))
assert _513, "没有 513 推送"
_enemy_513 = [(u, sid) for u, sid in _513 if u == _enemy_uid]
assert len(_enemy_513) >= 10, _enemy_513
assert any(sid == 8109 for _, sid in _enemy_513), _enemy_513
assert not any(str(u).startswith("gmt-") for u, _ in _513), _513
print("E1 OK：enemy_roles HP=200万/STR=5000，被动展开 %d 条；"
      "敌方 513 uid=%s（%d 条）"
      % (len(pst), _enemy_uid, len(_enemy_513)))


# ---------------------------------------------------------------------------
# E2：敌方 case1068 伤害%叠加（微笑Ⅱ 500% + 月光の凶刃 100%）
# ---------------------------------------------------------------------------
class EC:
    def __init__(self, pst):
        self.state = {
            "pstatus": {"1": pst},
            "battle_mobs": {"roles": [62112], "strs": [1000.0]},
            "role_hp": [1000, 1000],
            "role_hp_max": [1000, 1000],
        }
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


_orig = {
    "_battle_meta": B._battle_meta,
    "_enemy_combat_attr": B._enemy_combat_attr,
    "_player_combat_attr": B._player_combat_attr,
    "_element_total_mult": B._element_total_mult,
    "_guild_enemy_out_mult": B._guild_enemy_out_mult,
    "_guild_mitigate": B._guild_mitigate,
}
try:
    B._battle_meta = lambda: {"9001": [100.0, 0, 0, 0, 0, 0, 0]}
    B._enemy_combat_attr = lambda conn, c, attr, magic=False: 1000.0
    B._player_combat_attr = lambda conn, o, attr: 0.0
    B._element_total_mult = lambda *a: (1.0, False, False)
    B._guild_enemy_out_mult = lambda conn, magic: 1.0
    B._guild_mitigate = lambda conn, dmg, magic: dmg
    random.uniform = lambda a, b: 1.0
    random.random = lambda: 0.999

    smile = {"id": 12332, "case": 1068,
             "params": [4, 0, 0, 500, 500, 0], "left": 4}
    rage = {"id": 12308, "case": 1068,
            "params": [0, 0, 0, 100, 100, 0], "left": 99}
    d1 = B._enemy_attack_damage(EC([smile]), 1, 9001, 0)[0]
    d2 = B._enemy_attack_damage(EC([smile, rage]), 1, 9001, 0)[0]
    assert d1 == 6000, d1          # 1000 × (1 + 500%)
    assert d2 == 7000, d2          # 再叠 +100%
finally:
    for k, v in _orig.items():
        setattr(B, k, v)
print("E2 OK：敌方微笑Ⅱ 500%% → 6000；再叠月光の凶刃 100%% → 7000")


# ---------------------------------------------------------------------------
# E3：敌方魔法攻撃無効（772）逐次消费
# ---------------------------------------------------------------------------
c = EC([{"id": 12312, "case": 772, "params": [7, 0, 0, 0, 0, 0],
         "left": 2}])
c.state["battle_mobs"]["uids"] = ["test-enemy-62112"]
assert B._enemy_magic_null_take(c, 1) is True
assert c.state["pstatus"]["1"][0]["left"] == 1
assert B._enemy_magic_null_take(c, 1) is True
assert c.state["pstatus"]["1"][0]["left"] == 0
assert B._enemy_magic_null_take(c, 1) is False
assert sum(1 for p in c.pushes if p[1] and p[1][0] == [516]) == 2
assert sum(1 for p in c.pushes if p[1] and p[1][0] == [514]) == 1
print("E3 OK：魔法攻撃無効 2 次 → 归零后失效（516×2 / 514×1）")


# ---------------------------------------------------------------------------
# E4：敌方 DEF 强化（case518 +10%）进入减伤
# ---------------------------------------------------------------------------
class DC:
    def __init__(self, pst):
        self.state = {
            "deploy": [62112], "team_sub": [],
            "battle_mobs": {"roles": [62112], "lv": 1,
                            "hps": [1000000.0]},
            "pstatus": {"1": pst},
            "role_hp": [1000, 1000000],
            "role_hp_max": [1000, 1000000],
        }
        self.pushes = []
        self.addr = "test"

    def push(self, *a, **k):
        self.pushes.append((a, k))


_orig2 = {
    "_battle_meta": B._battle_meta,
    "_fx_role": B._fx_role,
    "_fx_party": B._fx_party,
    "_guild_atk_mult": B._guild_atk_mult,
    "_guild_debuff": B._guild_debuff,
    "_element_total_mult": B._element_total_mult,
    "_smile_info": B._smile_info,
    "PD.base_uid_of": B.PD.base_uid_of,
    "RA.player_attrs": B.RA.player_attrs,
    "RA._mob_attrs": B.RA._mob_attrs,
}
try:
    B._battle_meta = lambda: {"9001": [100.0, 0, 0, 0, 0, 0, 0]}
    B._fx_role = lambda conn, o: {}
    B._fx_party = lambda conn: {}
    B._guild_atk_mult = lambda conn, magic: 1.0
    B._guild_debuff = lambda conn, key: 0.0
    B._element_total_mult = lambda *a: (1.0, False, False)
    B._smile_info = lambda conn, o: None
    B.PD.base_uid_of = lambda conn, rid: "role-local-%s" % rid
    B.RA.player_attrs = lambda conn, rid, uid: {6: 1000.0, 8: 1000.0}
    B.RA._mob_attrs = lambda role, lv: {7: 100.0, 9: 100.0}
    random.uniform = lambda a, b: 1.0
    random.random = lambda: 0.999
    d0 = B.player_damage(DC([]), 0, 9001, 1)[0]
    d1 = B.player_damage(
        DC([{"id": 90993, "case": 518,
             "params": [0, 2, 10, 0, 0, 0], "left": 99}]), 0, 9001, 1)[0]
    assert d0 == 900, d0            # 1000 - DEF100
    assert d1 == 890, d1            # 1000 - DEF110
finally:
    for k, v in _orig2.items():
        if k.startswith("PD."):
            setattr(B.PD, k.split(".", 1)[1], v)
        elif k.startswith("RA."):
            setattr(B.RA, k.split(".", 1)[1], v)
        else:
            setattr(B, k, v)
print("E4 OK：敌方 DEF+10% 生效（900 → 890）")


# ---------------------------------------------------------------------------
# E5：8244 挡即死 + 普通伤害落地 + 224 HP 同步
# ---------------------------------------------------------------------------
c = C({"deploy": [62112], "team_sub": [], "roles_owned": [62112],
       "craft_swap": {"6601": {}}})
B.run_auto_battle(c, GS._gm_test_mobs(dict(SPEC)))
c.state["role_hp"] = [1000, 1000000]
c.state["role_hp_max"] = [1000, 1000000]
c.state["mob_hp"] = [2000000.0]
B._quest_arts_only = lambda conn: False
B._status_resisted = lambda *a: False
B._instakill_chance = lambda *a: 1.0
random.random = lambda: 0.0
random.uniform = lambda a, b: 1.0
ok = B.on_player_attack(
    c, [json.dumps([1]), json.dumps([2]), json.dumps(132231),
        json.dumps({"x": 7, "y": 4})], False)
assert ok, "on_player_attack 返回 False"
hp = int(c.state["mob_hp"][0])
assert 0 < hp < 2000000, hp
pst = (c.state.get("pstatus") or {}).get("1") or []
assert any(int(it.get("id") or 0) == 8244 for it in pst), pst
lines = []
with io.open(BL.LOG_FILE, encoding="utf-8") as f:
    for ln in f:
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        lines.append(rec.get("text") or "")
text = "\n".join(lines)
assert "一撃での戦闘不能を無効化" in text, text[-2000:]
assert "即死被无效" in text, text[-2000:]
hp224 = [p[2][0] for p in c.pushes
         if p[1] and p[1][0] == [224] and p[2]]
assert [1, 1, hp] in hp224, (hp, hp224)
print("E5 OK：8244 挡下即死（HP %d），攻击包后补发 224 [1,1,%d]"
      % (hp, hp))
print("ALL OK（E1-E5）")
