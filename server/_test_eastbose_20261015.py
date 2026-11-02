# -*- coding: utf-8 -*-
"""自测（2026-10-15）：東ボース街道普通探索地（5001-5006）交互修复。

根因（用户实报"采集点交互不了/交互门开不了"）：
  build_floor_interacts.py 的 _all_floors() 未并入 explore_runs.json →
  池图 50001_00002 ~ 50006_00005（35 张）全缺 floor_interacts → 服务端不认识
  图上的采集点/破坏箱/门（日志实锤："[破坏箱] uid=112000196 没有 BreakBoxId；
  floor_interacts 缺数据"），交互一律无效、剧情门也不推送。
修复：并入 explore_runs 的全部 pool+boss 楼层后重新生成。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dungeon as D
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = dict(state or {})
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


HERE = os.path.dirname(os.path.abspath(__file__))

# ---------- ① 覆盖：explore_runs 的全部池/BOSS 楼层都在 floor_interacts ----------
runs = json.load(open(os.path.join(HERE, "explore_runs.json"), encoding="utf-8"))
missing = []
for sec, e in runs.items():
    fls = [fl for pl in (e.get("pools") or []) for fl in pl]
    fls += list(e.get("pool") or [])          # 旧格式兼容
    if e.get("boss"):
        fls.append(e["boss"])
    for fl in fls:
        if fl and fl not in D.FLOOR_INTERACTS:
            missing.append(fl)
assert not missing, ("explore_runs 楼层应全部覆盖", missing[:10])
east = [k for k in D.FLOOR_INTERACTS
        if k.startswith(("50001_", "50002_", "50003_", "50004_",
                         "50005_", "50006_", "50051_", "50052_",
                         "50053_", "50054_", "50055_", "50056_"))]
assert len(east) >= 36, east
print("① 覆盖 OK：explore_runs 全楼层在表；東ボース街道 %d 层" % len(east))

# ---------- ② 采掘点：50001_00002 的 kind=3（salvage 60001）→ 515 有产出 ----------
fl2 = "50001_00002"
u_sv = next(int(u) for u, e in D.FLOOR_INTERACTS[fl2].items()
            if e.get("kind") == D.KIND_SALVAGE)
c1 = FakeConn({"dungeon_section": 5001, "dungeon_instance": 25,
               "dungeon_floor_idx": 0, "dungeon_floor_key": "25:5001",
               "dungeon_floor_names": [fl2]})
D._on_salvage(c1, u_sv)
p1 = [q for q in c1.pushes if q[3] and q[3][0] == [D.C_SALVAGE]]
assert p1, ("采掘应回 515", c1.pushes[-2:])
s1 = json.loads(p1[-1][4][0][2])
prod = s1.get("item") or s1.get("items") or {}
assert prod, ("60001 采掘应有产出", s1)
print("② 采掘 OK：uid=%s → %s" % (u_sv, prod))

# ---------- ③ 破坏箱：50001_00004 的 uid=112000196（box=5001）→ 278 success=1 ----------
fl4 = "50001_00004"
assert D.FLOOR_INTERACTS[fl4]["112000196"]["kind"] == D.KIND_BREAKBOX
c2 = FakeConn({"dungeon_section": 5001, "dungeon_instance": 25,
               "dungeon_floor_idx": 0, "dungeon_floor_key": "25:5001",
               "dungeon_floor_names": [fl4]})
D._on_break_box(c2, 112000196)
p2 = [q for q in c2.pushes if q[3] and q[3][0] == [D.C_BREAK_BOX]]
assert p2 and p2[-1][4][0][0] == "1" and int(p2[-1][4][0][2]) == 5001, p2[-2:]
print("③ 破坏箱 OK：uid=112000196 → success=1 sid=5001")

# ---------- ④ 剧情门：50001_00002 的 kind=5（非 99999）→ open_story_gates 逐一 enable=1 ----------
gates = [int(u) for u, e in D.FLOOR_INTERACTS[fl2].items()
         if e.get("kind") == D.KIND_GATE and int(e.get("launch") or 0) != 99999]
assert gates, "表里应有普通门"
c3 = FakeConn({"dungeon_section": 5001, "dungeon_instance": 25,
               "dungeon_floor_idx": 0, "dungeon_floor_key": "25:5001",
               "dungeon_floor_names": [fl2]})
D.open_story_gates(c3)
opened = {q[3][1][0] for q in c3.pushes
          if q[3] and len(q[3]) > 1 and q[3][0] == [D.C_INTERACT]
          and q[3][1][3] == 1}
assert all(g in opened for g in gates), (gates, opened)
print("④ 剧情门 OK：%d 扇全部 enable=1 %s" % (len(gates), gates))

# ---------- ⑤ 采掘点 70001（空壳 giftbox 挡 itemdrop —— 2026-10-15 实机修复）----------
# 用户实报"采集显示没有东西入背包"：salvage 70001 走 resolve_group 时命中
# giftbox 70001 空壳行（有 _id 无槽位）提前成交，同名 itemdrop 70001
# （75551-75555/75851-75855 十选一）被挡住。修复=空壳不再直接成交。
assert int(D.FLOOR_INTERACTS[fl2]["103000411"]["salvage"]) == 70001
c4 = FakeConn({"dungeon_section": 5001, "dungeon_instance": 25,
               "dungeon_floor_idx": 0, "dungeon_floor_key": "25:5001",
               "dungeon_floor_names": [fl2]})
D._on_salvage(c4, 103000411)
p4 = [q for q in c4.pushes if q[3] and q[3][0] == [D.C_SALVAGE]]
assert p4, ("70001 采掘应回 515", c4.pushes[-2:])
s4 = json.loads(p4[-1][4][0][2])
prod4 = s4.get("item") or s4.get("items") or {}
assert prod4, ("70001 采掘应有产出（空壳 giftbox 修复）", s4)
_ALLOW = set(range(75551, 75556)) | set(range(75851, 75856))
assert all(int(k) in _ALLOW for k in prod4), prod4
# 页签回路（2026-10-15 扩展 _RUCK_PAGES）：探索中拾取 → リュック(2)；
# 通关搬回 → 未鉴定(6)（原来 6/7/16 类物品绕过リュック直接落各自页签）。
import items as IT5
iid5 = int(next(iter(prod4)))          # itemdrop 70001 是随机十选一
rec5 = c4.state.get("items", {}).get(str(iid5)) or {}
assert int(IT5._bp_of(rec5)) == 2, ("探索中拾取应进リュック", rec5)
IT5.move_rucksack_to_storage(c4, push=False)
rec5b = c4.state.get("items", {}).get(str(iid5)) or {}
assert int(IT5._bp_of(rec5b)) == 6, ("通关搬回后未鉴定应回 6 号页", rec5b)
print("⑤ 采掘70001 OK：uid=103000411 → %s（リュック→通关回6号页）" % prod4)

# ---------- ⑥ 回归：全 floor_interacts 的采掘 salvage id 解析非空 ----------
import rewards as RW2
seen = set()
bad = []
for fk, recs in D.FLOOR_INTERACTS.items():
    for uid_s, e in recs.items():
        if e.get("kind") == D.KIND_SALVAGE and e.get("salvage"):
            sid = int(e["salvage"])
            if sid in seen or sid in D.SEPITH_OF_SALVAGE:
                continue
            seen.add(sid)
            gid2 = D.SALVAGE_FALLBACK.get(sid, sid)
            r2 = RW2.resolve_group(gid2)
            if r2 is None or not (r2["currency"] or r2["items"] or r2["roles"]):
                bad.append((sid, gid2))
assert not bad, ("采掘 salvage id 应全部有产出（空壳 giftbox 回归）", bad)
print("⑥ 全采掘 salvage 回归 OK：%d 种 id 全部有产出（耀晶片特判除外）" % len(seen))

print("ALL OK")
