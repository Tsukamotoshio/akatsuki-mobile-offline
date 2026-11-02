# -*- coding: utf-8 -*-
"""wa249：回复目标 / ラ・クレスト范围 / アダマスガード / 持续回复 / 死亡交代。

2026-10-25 用户六条：
  1. 水属性回复魔法选谁都给队首回复；
  3. クレスト/ラ・クレスト 没叠层、アースグロウ 没有全队/没有效果、
     アダマスガード 没有效果；
  4. 两个 BUFF 加到不明对象（替补 Order）；
  5. 死亡交代后 AT 排到很后面；
  6. 游戏卡住（死亡单位带石化 → 强制交代被取消）。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B          # noqa: E402
import quests as Q          # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "wa249"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn(mob=100113, hp=5000):
    c = FakeConn({})
    c.state["deploy"] = [401, 402, 403, 404]
    c.state["team_sub"] = [405, 406]
    c.state["battle_order_roles"] = [401, 402, 403, 404, 405, 406]
    c.state["battle_order_swap"] = {}
    c.state["battle_mobs"] = {
        "roles": [mob], "uids": ["e0"], "group": 1, "lv": 1,
        "spds": [10.0], "hps": [hp], "atk": 9001, "atk_list": [9001],
    }
    c.state["role_hp"] = [1000] * 6
    c.state["role_hp_initial"] = [1000] * 6
    c.state["role_hp_max"] = [1000] * 6
    c.state["mob_hp"] = [hp]
    c.state["passive_fx"] = {}
    c.state["passive_status_params"] = {}
    c.state["pstatus"] = {}
    c.state["at_bonus_queue"] = []
    c.state["atb"] = [[o, 10.0, (o + 1) * 10, o] for o in range(4)] + \
        [[4, 10.0, 40, 4], [5, 10.0, 50, 5], [6, 10.0, 60, 6]]
    c.state["player_pos_by_order"] = {str(o): (8, 8 + o) for o in range(4)}
    c.state["player_pos"] = (8, 8)
    c.state["role_ep"] = {o: 500 for o in range(6)}
    c.pushes.clear()
    return c


def cast(c, caster, skill_id, targets, point=None, is_spell=True):
    pt = point or {"x": 8, "y": 9}
    if is_spell:
        assert B.on_player_spell(c, [caster + 1, skill_id], [json.dumps(pt)])
    return B.on_player_attack(
        c, [json.dumps([caster + 1]),
            json.dumps([t + 1 for t in targets]),
            json.dumps(skill_id), json.dumps(pt)])


# ---- H1 单体回复：客户端给的 [2] 必须治 Order1，而不是队首 ----
c = make_conn()
c.state["role_hp"] = [500, 500, 500, 500, 1000, 1000]
c.state["role_hp_max"] = [1000] * 6
assert cast(c, 0, 160, [1], point={"x": 8, "y": 9})
assert c.state["role_hp"][1] > 500, c.state["role_hp"]
assert c.state["role_hp"][0] == 500, c.state["role_hp"]
print("H1 OK：ティア 选择 Order1 → 只回复 Order1（队首不变）")

# ---- H2 ラ・クレスト：客户端给的 0..3 → 只给场上 4 人，替补 4/5 不中 ----
c = make_conn()
assert cast(c, 0, 122, [0, 1, 2, 3])
for o in range(4):
    assert any(int(x["id"]) == 516 for x in c.state["pstatus"].get(str(o)) or []), o
for o in (4, 5):
    assert not (c.state["pstatus"].get(str(o)) or []), c.state["pstatus"]
print("H2 OK：ラ・クレスト 命中场上 0-3，替补 4/5 无状态")

# ---- H3 クレスト → ラ・クレスト：同一个人叠到 50 ----
c = make_conn()
assert cast(c, 0, 121, [1])
assert cast(c, 0, 122, [0, 1, 2, 3])
st = [x for x in c.state["pstatus"]["1"] if int(x["id"]) == 516]
assert len(st) == 1 and int(st[0]["params"][2]) == 50, st
assert int(st[0]["left"]) == 5, st
print("H3 OK：Order1 クレスト+ラ・クレスト → 516 = 50% / 5 回合")

# ---- H4 アダマスガード：命中列表 4 人、状态 502 次数 = 1，物理挡一次 ----
c = make_conn()
assert cast(c, 0, 123, [0, 1, 2, 3])
for o in range(4):
    sh = [x for x in c.state["pstatus"].get(str(o)) or []
          if int(x["id"]) == 502]
    assert sh and int(sh[0]["left"]) == 1, (o, sh)
d, _ = B._apply_player_damage(c, 1, 300, magic=False)
assert d == 0, d
assert not any(int(x["id"]) == 502
               for x in c.state["pstatus"].get("1") or [])
print("H4 OK：アダマスガード 502 挡一次物理（300→0）并解除")

# ---- H5 アースグロウ：每回合 HP+10%，5 回合到期 ----
c = make_conn()
c.state["role_hp"] = [500] * 6
assert cast(c, 0, 120, [0, 1, 2, 3])
st = [x for x in c.state["pstatus"].get("0") or []
      if int(x["id"]) == 10302]
assert st, c.state["pstatus"]
for i in range(5):
    if int(st[0].get("left") or 0) <= 0:
        break
    B._status_tick(c, 0)
    st = [x for x in c.state["pstatus"].get("0") or []
          if int(x["id"]) == 10302]
assert c.state["role_hp"][0] > 500, c.state["role_hp"]
assert not st, c.state["pstatus"]
print("H5 OK：アースグロウ 每回合 +10%% HP，5 回合到期（HP=%s）"
      % c.state["role_hp"][0])

# ---- H6 メルティライズ：每回合 CP+10 ----
c = make_conn()
c.state["cp"] = {0: 50}
assert cast(c, 0, 202, [0, 1])
B._status_tick(c, 0)
assert int(c.state["cp"][0]) >= 60, c.state["cp"]
print("H6 OK：メルティライズ 每回合 CP+10（%s）" % c.state["cp"][0])

# ---- H7 死亡单位带石化也能强制交代（不再 222 mode=0 卡死）----
c = make_conn()
c.state["role_hp"][2] = 0
c.state["pstatus"]["2"] = [{"id": 110, "case": 1041, "left": 3,
                            "params": [3, 0, 0, 0, 0, 0], "fresh": True}]
c.pushes.clear()
B.on_change(c, [2, 4])
u32 = [p for p in c.pushes if p[1] == [[B.C2_CHANGE], []]]
assert u32 and u32[-1][2] == [[1, 2, 4]], c.pushes
print("H7 OK：死亡+石化 Order2 强制交代 → 222 mode=1")

# ---- H8 死亡交代后 AT 接到最前（不再排到很后面）----
c = make_conn()
c.state["role_hp"][2] = 0
c.state["atb"] = [[0, 10.0, 0, 0], [1, 10.0, 5, 1],
                  [2, 10.0, B.ATB_PARK_MIN, 2], [6, 10.0, 60, 6]]
c.state["battle_order_roles"] = [401, 402, 403, 404, 405, 406]
B.on_change(c, [2, 4])
u = next(x for x in c.state["atb"] if int(x[0]) == 2)
assert int(u[2]) == 0, c.state["atb"]
print("H8 OK：死亡交代 → AT delay 0（%s）" % c.state["atb"])

print("ALL OK（wa249）")
