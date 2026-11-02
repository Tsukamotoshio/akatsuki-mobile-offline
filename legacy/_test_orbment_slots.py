# -*- coding: utf-8 -*-
"""自测：回路开封/强化（288/289）——实际扣费 + 角色 EP 数组 + 重推。

2026-10-11 用户报两个问题：
  1) "孔开封及强化额外增加的 EP 没有加到人物身上"
     —— 根因：role sync 的 orbment[] 全是 0；客户端 RoleData.SetRoleFormula
        用它算 MaxEp（num += OrbmentUtil.GetSlotEp(row.Orbment, i, orbment[i])）。
  2) "开封强化的消耗没有实际扣除"
     —— 288/289 原来宽松放行；现按 design cost 表（1500xx 耀晶片）扣。

同时覆盖：orbment_defaults.json 0 基→1 基错位修复；越界 rank 读时钳制。
用 FakeConn 直调 handler，不碰网络、不落盘（quests.persist 被替换）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import currency as C
import handlers as H
import player_data as PD
import rpc_ids as R

import quests as Q
Q.persist = lambda conn: None

import game_server as GS
GS.log = lambda *a, **k: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state or {}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def pushed(conn, module, cmd):
    """(module, cmd) 的所有 push 的 (u32[1], strings)。"""
    out = []
    for m, u32, s32, s in conn.pushes:
        if m != module:
            continue
        cmd0 = None
        if u32 and u32[0]:
            cmd0 = u32[0][0]
        elif s32 and s32[0]:
            cmd0 = s32[0][0]
        if cmd0 == cmd:
            out.append((u32[1] if u32 and len(u32) > 1 else None, s))
    return out


def with_money(extra=None, n=1000):
    st = {"roles_owned": [201, 302],
          "currencies": {str(t): [n, 0] for t in range(32, 39)}}
    if extra:
        st.update(extra)
    return FakeConn(st)


def role_array_from_sync(conn, rid):
    """从角色同步推送里抠出该 role 的 orbment 数组。

    ⚠️ 2026-10-12 起 orbment 改动走 SyncRole **561**（单包
    {"roles_data":…}，为了让导力器面板实时刷新——513=SyncData 只派发
    事件 1，面板挂的是事件 2，见 handlers.push_role_update 头注释）；
    513（DataSegment 分片）是老通道。两边都解析，取**最后一条**。
    """
    for m, u32, s32, s in reversed(conn.pushes):
        if m != R.C_ROLE or not (u32 and u32[0]):
            continue
        if u32[0][0] not in (513, 561):
            continue
        if not (s and s[0]):
            continue
        for frag in s[0]:               # 561 单元素 / 513 分片
            if not frag:
                continue
            try:
                payload = json.loads(frag)
            except (ValueError, TypeError):
                continue
            rd = (payload or {}).get("roles_data") or {}
            if str(rid) in rd and "orbment" in rd[str(rid)]:
                return rd[str(rid)]["orbment"]
    raise AssertionError("no role sync payload pushed")


# ---- 1) 默认槽位数组（错位修复：102 官方解锁槽 1/5/6） --------------------
c = FakeConn({"roles_owned": [201, 302]})
assert PD.orbment_array(201, c) == [0, 1, 0, 0, 0, 1, 1], PD.orbment_array(201, c)
assert PD.orbment_array(302, c) == [0, 1, 1, 0, 0, 0, 1]
print("1) role_def orbment[] 默认槽位 OK：201 =", PD.orbment_array(201, c),
      "302 =", PD.orbment_array(302, c))

# 用户态（302 槽 2 rank 2）叠加
c = with_money()
c.state["orbments"] = {"role-local-302": {"ranks": {"2": 2}}}
assert PD.orbment_array(302, c) == [0, 1, 2, 0, 0, 0, 1]
assert PD.orbment_array(302) == [0, 1, 1, 0, 0, 0, 1]   # 无 conn = 纯默认
print("2) state 覆盖 OK：302 =", PD.orbment_array(302, c))

# ---- 3) 288 开封：扣费 + 544 + 记账 + 重推角色数据 ------------------------
c = with_money()
H.h_orbment(c, [[288], [3]], [], [], [["role-local-302"]])
# 103 槽 3 开封 cost = 150002 = 每种 30
assert C.get(c, 32) == 970 and C.get(c, 38) == 970, (C.get(c, 32), C.get(c, 38))
assert c.state["orbments"]["role-local-302"]["ranks"] == {"3": 1}
assert ([3], [["role-local-302"]]) in [(a, s) for a, s in pushed(c, R.C_ORBMENT, 544)]
assert PD.orbment_array(302, c) == [0, 1, 1, 1, 0, 0, 1]
assert role_array_from_sync(c, 302) == [0, 1, 1, 1, 0, 0, 1]
print("3) 288 开封槽3 OK：扣 30×7 耀晶片 (1000→970)，rank=1，角色数组已重推")

# ---- 4) 289 强化：扣费 + 545 + rank+1 ------------------------------------
H.h_orbment(c, [[289], [3]], [], [], [["role-local-302"]])
# 升级 cost = 150012 = 每种 200
assert C.get(c, 32) == 770, C.get(c, 32)
assert c.state["orbments"]["role-local-302"]["ranks"] == {"3": 2}
assert ([3], [["role-local-302"]]) in [(a, s) for a, s in pushed(c, R.C_ORBMENT, 545)]
assert role_array_from_sync(c, 302) == [0, 1, 1, 2, 0, 0, 1]
print("4) 289 强化槽3 OK：扣 200×7 (970→770)，rank=2，角色数组已重推")

# ---- 5) 满级再强化 / 已开封再开封 → Error，不动账 --------------------------
before = C.get(c, 32)
H.h_orbment(c, [[289], [3]], [], [], [["role-local-302"]])   # 满级(2)
H.h_orbment(c, [[288], [3]], [], [], [["role-local-302"]])   # 已开封
assert C.get(c, 32) == before, "失败不应扣钱"
errs = [(a, s) for a, s in pushed(c, R.C_ORBMENT, 65535)]
assert [4] in [a for a, _ in errs] and [5] in [a for a, _ in errs], errs
print("5) 满级/已开封 → Error(4/5)，不扣钱 OK")

# ---- 6) 钱不够 → Error，不动账、不写 state --------------------------------
c = with_money(n=10)      # 每样只有 10，开封 cost 30
H.h_orbment(c, [[288], [4]], [], [], [["role-local-302"]])
errs = [(a, s) for a, s in pushed(c, R.C_ORBMENT, 65535)]
assert [4] in [a for a, _ in errs], errs
assert (c.state.get("orbments") or {}).get("role-local-302") is None
assert C.get(c, 32) == 10
print("6) 耀晶片不够 → Error(4)，不扣钱不记账 OK")

# ---- 7) 越界 rank 读时钳制（防客户端 GetSlotEp 越界崩） --------------------
c = with_money()
c.state["orbments"] = {"role-local-302": {"ranks": {"1": 9, "6": 0}}}
r = PD.orbment_slot_ranks(302, c)
assert r[1] == 2 and r[2] == 1 and r[6] == 0, r     # 9 → 钳到 maxRank 2；0 保持锁定
print("7) 越界 rank 钳制 OK：", r)

# ---- 8) _orbment_payload：1 基键 + 全部拥有角色 ---------------------------------
c = with_money()
c.state["roles_owned"] = [201, 302]
raw = json.loads(H._orbment_payload(c))
assert sorted(raw["orbments"].keys()) == ["role-local-201", "role-local-302"]
assert raw["orbments"]["role-local-201"]["slot_ranks"] == {"1": 1, "5": 1, "6": 1}
print("8) _orbment_payload 槽位键 1 基 OK：", raw["orbments"]["role-local-201"]["slot_ranks"])

# ---- 9) 用户真实存档快照回归（按存档自身账本，不钉死具体等级）-----------
# ⚠️ save_state.json 是**实时存档**：302/62105 的槽位分布随玩家游玩演进；
# 2026-10-22 wa156 重置了新获得角色 62105 的旧进度，旧断言"全槽 rank2"
# 已不再成立。统一只核对"给定 ranks 落在正确下标"（1 基键 → array[slot]）。
save = os.path.join(os.path.dirname(os.path.abspath(__file__)), "save_state.json")
if os.path.exists(save):
    with open(save, encoding="utf-8") as f:
        state = json.load(f)
    c = FakeConn(state)
    a = PD.orbment_array(62105, c)
    assert len(a) == 7 and a[0] == 0, a
    ranks62105 = (((state.get("orbments") or {}).get("role-local-62105") or {})
                  .get("ranks") or {})
    for slot, rk in ranks62105.items():
        assert a[int(slot)] == int(rk), ("槽位下标错位", slot, rk, a)
    a302 = PD.orbment_array(302, c)
    assert len(a302) == 7 and a302[0] == 0, a302
    ranks302 = (((state.get("orbments") or {}).get("role-local-302") or {})
                .get("ranks") or {})
    for slot, rk in ranks302.items():
        assert a302[int(slot)] == int(rk), ("槽位下标错位", slot, rk, a302)
    assert a302[1] >= 1 and a302[2] >= 1, a302
    print("9) 真实存档回归 OK：62105 =", a, " 302 =", a302)

print("\n全部 PASS")
