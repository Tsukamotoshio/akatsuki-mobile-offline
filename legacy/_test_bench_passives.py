# -*- coding: utf-8 -*-
"""wa216 后备队员上场后的被动/Command 加载（用户第 1 条）。

B1 开战时建立 battle_order_roles（先发 + 替补）
B2 换人后 Order→role 身份对调（order_role(0) = 上场角色）
B3 passive_fx 重建：上场角色的被动数值挂到 order 0
B4 passive_inject 重挂：上场角色的被动图标（513）推给它的 uid
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import battle as B  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None

STARTERS = [2505, 302, 62006, 2306]
SUB = 62112                      # 莉夏：護るべき絆/御伽語り 等被动齐全


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn():
    c = FakeConn({"deploy": list(STARTERS), "team_sub": [SUB]})
    spec = {"roles": [100128], "uids": ["t-100128"], "group": 1, "lv": 1,
            "spds": [16.0], "hps": [50000.0], "atk": [9301],
            "atk_list": [9301]}
    B.run_auto_battle(c, spec)
    c.state["role_hp"] = [5000] * 6
    c.state["role_hp_max"] = [5000] * 6
    c.state["role_hp_base_max"] = [5000] * 6
    return c


def status_ids_for(c, uid):
    out = []
    for _m, u32, _s32, strs in c.pushes:
        if not u32 or int(u32[0][0]) != 513 or not strs:
            continue
        try:
            body = json.loads(strs[0][0])
        except (ValueError, IndexError):
            continue
        if str(body.get("uid")) == str(uid):
            out.append(int((body.get("status") or {}).get("id") or 0))
    return out


c = make_conn()
# ---- B1 ----
m = c.state.get("battle_order_roles")
assert m == STARTERS + [SUB], m
assert B.order_role(c, 4) == SUB
assert B.order_role(c, 0) == STARTERS[0]
print("B1 OK：battle_order_roles = 先发 + 替补 %s" % m)

# ---- B2 换人 ----
c.pushes[:] = []
c.state["atb"] = None
B.on_change(c, [0, 4])
assert c.state["battle_order_roles"] == [SUB] + STARTERS[1:] + [STARTERS[0]], \
    c.state["battle_order_roles"]
assert B.order_role(c, 0) == SUB, B.order_role(c, 0)
assert B.order_role(c, 4) == STARTERS[0]
print("B2 OK：换人后 Order0 = %s（后备上场），Order4 = %s（下场）"
      % (SUB, STARTERS[0]))

# ---- B3 passive_fx ----
fx = c.state.get("passive_fx") or {}
p0 = (fx.get("roles") or {}).get("0") or {}
assert p0, "order0 没有 passive_fx"
# 62112 的護るべき絆 → rengeki；御伽語り → smile_id
assert p0.get("rengeki") is True, p0
assert int(p0.get("smile_id") or 0) > 0, p0
print("B3 OK：上场角色 passive_fx 生效（rengeki/smile_id=%s）"
      % p0.get("smile_id"))

# ---- B4 图标 ----
uid = B._unit_uid(c, 0)
assert uid, "order0 uid 缺失"
ids = status_ids_for(c, uid)
assert ids, ("换人后没有给上场角色推 513：%s" % uid)
print("B4 OK：上场角色收到 %d 个被动图标（uid=%s，前 8 个=%s）"
      % (len(ids), uid, ids[:8]))

print("ALL OK（bench passives）")
