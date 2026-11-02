# -*- coding: utf-8 -*-
"""探索地评价（⑮⁸ 2026-10-15）自测。

用户："查查探索地各个评价的条件，我记得不是只要通关就是S评价"。
实证（雛鳥ブログ 2019-01-17 + 反编译 DungeonRank）：
  条件 = ①达成率（敌/宝箱/素材，8割前后是 S/A 阈值）②无战斗不能（一人
  KO 即失 S）③Boss 速杀（数回合）。等级 S>A>B>C，撤退=D。
本测覆盖：compute_rank 各档 / KO 与 Boss 封顶 / rank_of grandfather /
record_rank 只升不降 + 初回 S BC / S_ENTER 新一轮清账。
"""
import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dungeon as DU
import currency as CUR
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _node_counts(conn):
    """独立数一遍（同 compute_rank 的口径）——夹具构造用。"""
    idx = int(conn.state.get("dungeon_floor_idx") or 0)
    floors = DU.floors_of(conn)
    M = N = 0
    for fl in floors[:idx + 1]:
        for _u, it in (DU.FLOOR_INTERACTS.get(fl) or {}).items():
            k = int(it.get("kind") or 0)
            if k == DU.KIND_MOB:
                M += 1
            elif k == DU.KIND_SALVAGE:
                # 2026-11-01 用户第 10 条：可破坏物（KIND_BREAKBOX）不计入
                # 评价——只数采掘/宝箱。
                N += 1
    return M, N, floors


def _fixture(kill_mob=1.0, open_node=1.0, ko=False, boss_turns=3):
    """全 5001 二层链夹具：按比例清怪/开箱，可注入 KO/Boss 回合。"""
    c = FakeConn({"dungeon_section": 5001, "dungeon_instance": 25,
                  "quests": {}, "items": {}, "currencies": {}})
    c.state["dungeon_floor_idx"] = len(DU.floors_of(c)) - 1
    M, N, floors = _node_counts(c)
    dm = {}
    used = {}
    km = int(round(M * kill_mob))
    kn = int(round(N * open_node))
    for fl in floors:
        mobs = [u for u, it in (DU.FLOOR_INTERACTS.get(fl) or {}).items()
                if int(it.get("kind") or 0) == DU.KIND_MOB]
        nodes = [u for u, it in (DU.FLOOR_INTERACTS.get(fl) or {}).items()
                 if int(it.get("kind") or 0) == DU.KIND_SALVAGE]
        if km > 0:
            take = min(km, len(mobs))
            dm[fl] = mobs[:take]
            km -= take
        if kn > 0:
            take = min(kn, len(nodes))
            used[fl] = nodes[:take]
            kn -= take
    c.state["dead_mobs"] = dm
    c.state["used_interacts"] = used
    if ko:
        c.state["dungeon_ko"] = 1
    if boss_turns is not None:
        c.state["dungeon_boss_turns"] = boss_turns
    return c, M, N


def expect(rate, ko, boss_ok):
    if rate >= 0.8:
        r = "S"
    elif rate >= 0.6:
        r = "A"
    elif rate >= 0.4:
        r = "B"
    else:
        r = "C"
    if r == "S" and (ko or not boss_ok):
        r = "A"
    return r


# ---- 1) S：全清 + 无伤 + Boss 速杀 -----------------------------------------
c, M, N = _fixture(1.0, 1.0, ko=False, boss_turns=3)
r, info = DU.compute_rank(c)
assert r == "S", (r, info)
assert info["rate"] == 1.0 and info["mob"] == [M, M] and info["node"] == [N, N]
print("§1 OK：全清 -> S（怪 %s/%s 箱材 %s/%s boss=%s）"
      % (M, M, N, N, info["boss_turns"]))

# ---- 2) 档位：按达成率降档（独立公式对照） ----------------------------------
for km, kn, want in ((0.0, 0.0, None), (1.0, 0.0, None),
                     (0.5, 0.5, None), (0.2, 0.2, None)):
    c2, M2, N2 = _fixture(km, kn, ko=False, boss_turns=3)
    r2, info2 = DU.compute_rank(c2)
    want = expect(info2["rate"], info2["ko"], info2["boss_ok"])
    assert r2 == want, (km, kn, r2, want, info2)
    print("§2 OK：清怪%.0f%%/开箱%.0f%% -> %s（rate=%.2f）"
          % (km * 100, kn * 100, r2, info2["rate"]))

# ---- 3) 战斗不能 → 封顶 A（哪怕全清） --------------------------------------
c3, _, _ = _fixture(1.0, 1.0, ko=True, boss_turns=3)
r3, info3 = DU.compute_rank(c3)
assert r3 == "A" and info3["ko"] is True, (r3, info3)
print("§3 OK：全清但有战斗不能 -> A")

# ---- 4) Boss 拖太久 / 没打 Boss → 封顶 A -----------------------------------
c4, _, _ = _fixture(1.0, 1.0, ko=False, boss_turns=99)
r4, info4 = DU.compute_rank(c4)
assert r4 == "A" and info4["boss_ok"] is False, (r4, info4)
c5, _, _ = _fixture(1.0, 1.0, ko=False, boss_turns=0)
r5, info5 = DU.compute_rank(c5)
assert r5 == "A" and info5["boss_ok"] is False, (r5, info5)
print("§4 OK：Boss 99 回合 / 未打 Boss -> A")

# ---- 5) rank_of：grandfather + 存量优先 ------------------------------------
c6 = FakeConn({"dgn_cleared": [5001]})
assert DU.rank_of(c6, 5001) == "S", "旧档已通关无记录 -> S（grandfather）"
assert DU.rank_of(c6, 5002) == ""
c6.state["dgn_ranks"] = {"5001": "B"}
assert DU.rank_of(c6, 5001) == "B", "有记录时以记录为准"
print("§5 OK：grandfather / 记录优先")

# ---- 6) record_rank：只升不降 + 初回 S BC ----------------------------------
c7 = FakeConn({"currencies": {}, "dgn_cleared": []})
cur0 = CUR.get(c7, 1)
DU.record_rank(c7, 5001, "B")
assert c7.state["dgn_ranks"]["5001"] == "B", c7.state["dgn_ranks"]
DU.record_rank(c7, 5001, "A")           # 升
assert c7.state["dgn_ranks"]["5001"] == "A"
DU.record_rank(c7, 5001, "S")           # 升到 S -> 初回 S BC（中級=30）
assert c7.state["dgn_ranks"]["5001"] == "S"
assert CUR.get(c7, 1) == cur0 + 30, (cur0, CUR.get(c7, 1))
cur1 = CUR.get(c7, 1)
DU.record_rank(c7, 5001, "B")           # 降：不落档、不重复发
assert c7.state["dgn_ranks"]["5001"] == "S" and CUR.get(c7, 1) == cur1
print("§6 OK：B->A->S（BC+30），再报 B 不变不重发")

# grandfather 场景不补发 BC
c8 = FakeConn({"currencies": {}, "dgn_cleared": [5001]})
cur2 = CUR.get(c8, 1)
DU.record_rank(c8, 5001, "A")           # cur=S（grandfather）→ 直接忽略
assert "dgn_ranks" not in c8.state or "5001" not in (
    c8.state.get("dgn_ranks") or {}), c8.state.get("dgn_ranks")
assert CUR.get(c8, 1) == cur2
print("§7 OK：grandfather 的 S 不补发 BC")

# ---- 8) S_ENTER 新一轮清账 -------------------------------------------------
c9, _, _ = _fixture(1.0, 1.0, ko=True, boss_turns=3)
assert c9.state.get("dungeon_ko")
# 2026-10-30 安全审计：S_ENTER 校验探索地解锁；用已通关标记让测试聚焦清账
c9.state.setdefault("dgn_cleared", []).append(5001)
DU.handler(c9, [[0], [25, 5001]], [[]])
assert "dungeon_ko" not in c9.state and "dungeon_boss_turns" not in c9.state, \
    (c9.state.get("dungeon_ko"), c9.state.get("dungeon_boss_turns"))
print("§8 OK：S_ENTER 清 dungeon_ko / dungeon_boss_turns")

# ---- 9) 115 KO 判定：只看我方上场角色（③⁷⁹f）-----------------------------
# 2 人队时 Order2 = 敌人；敌人被打死 HP=0 不能被当成"战斗不能"
# （实机日志 hp=[29801,306,0] → 误记 KO → 评价永远 A）。
import handlers as H
c10 = FakeConn({"deploy": [2505, 302], "dungeon_instance": 25})
H.h_battle(c10, [[115]], [], [], [['[[29801,306,0]]']])
assert not c10.state.get("dungeon_ko"), c10.state
c11 = FakeConn({"deploy": [2505, 302], "dungeon_instance": 25})
H.h_battle(c11, [[115]], [], [], [['[[29801,0,356]]']])
assert c11.state.get("dungeon_ko") == 1, c11.state
print("§9 OK：115 KO 只看我方上场（2 人队敌人 0 血不算 / 我方 0 血算）")

# ---- 10) 可破坏物不计入评价（2026-11-01 用户第 10 条）---------------------
c12, M12, N12 = _fixture(1.0, 1.0, ko=False, boss_turns=3)
_floors12 = DU.floors_of(c12)
_bb = []
for _fl in _floors12:
    for _u, _it in (DU.FLOOR_INTERACTS.get(_fl) or {}).items():
        if int(_it.get("kind") or 0) == DU.KIND_BREAKBOX:
            _bb.append((_fl, _u))
r12, info12 = DU.compute_rank(c12)
assert r12 == "S" and info12["rate"] == 1.0, (r12, info12)
assert info12["node"] == [N12, N12], info12
# 即使把所有破坏箱都"用掉"，计入的节点总数也不变
_used12 = c12.state.setdefault("used_interacts", {})
for _fl, _u in _bb:
    _used12.setdefault(_fl, []).append(str(_u))
r12b, info12b = DU.compute_rank(c12)
assert r12b == "S" and info12b["node"] == [N12, N12], info12b
print("§10 OK：破坏箱 %d 个不计入评价（node 仅采掘 %s/%s）"
      % (len(_bb), N12, N12))

print()
print("ALL OK")
