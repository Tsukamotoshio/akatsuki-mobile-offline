# -*- coding: utf-8 -*-
"""2026-10-19 用户实报：451 / 453 / 关底球 / 巨石の砦画面。

1) 451 機密医療データの配達 步2：点世界故事点没反应、任务直接跳到步3。
   → 设计数据里步2 没有任何 AVG（145128 有 _aAvgId 但 _aAvgEnabled=0；
     AVG 10318 是 402 的シズク病房场景，不是配送）——属于无剧情步。
   实机"没反应"的根因是客户端世界地图在服务器推进步骤**之前**刷新，
   旧光点残留 → 重复点击被窗口校验拒绝。修：cmd128 步骤机处理完后补
   一发 exploration sync，客户端 InitWorldMapCity 立刻重算光点。
2) 453 アルモリカ村の魔獣退治 步2：到村落直接完成、魔獣登场+战斗整段
   被跳过。→ 步2 是进行中场景 50107（AVG 12342，尾 60451 开战）。
   修：453 进 PENDING_SCENE_ON_CLICK（只在点光点时播）+ 60451 →
   STORY_BATTLE_CHECK（战后补 check 145307：AVG 12343 + 步3）。
3) 探索地最终层关底球不变大 → _entrance_reply_enable 恒 1。
4) 巨石の砦 南区画/西区画战斗背景 → battle_scene 18（bb_scene_b08）。

覆盖：
  A1 453 步2 进行中场景只在 on_click 时返回 50107
  A2 453 步2 点村落光点 → 播 50107，不预完成步2
  A3 战斗 60451 胜利 → 补推 check 145307（AVG 12343 + 步3）
  A4 fire_trigger 顺序：AVG+quest 触发器先推后执行（145307）；145128 无 AVG
  B1 451 步2 点故事点 → complete_step(2) + exec 145128（进 step3，由 sync 刷新）
  B2 h_exploration cmd128 成功 → 额外补发 exploration sync
  C1 关底球 258 enable 恒 1（最终层也放大）
  C2 bscene_override：5013-5021 / 5136-5153 = 18；5118-5135 仍 = 20
"""
import io
import json
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D      # noqa: E402
import quests as Q      # noqa: E402

Q.persist = lambda conn: None

fake_gs = types.ModuleType("game_server")
fake_gs.log = lambda *a, **k: None
sys.modules.setdefault("game_server", fake_gs)


class FakeConn:
    def __init__(self, quests=None, qstate=None):
        self.state = {"quests": quests or {}}
        if qstate:
            self.state.update(qstate)
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _q(qid, pending, status=3):
    return {str(qid): {"id": qid, "status": status,
                       "completed_step": max(0, pending - 1),
                       "pending_step": pending, "pending_step_data": {}}}


# ---- A1: 453 步2 进行中场景只在 on_click ----
assert 453 in Q.PENDING_SCENE_ON_CLICK
assert Q.pending_scene_trigger(453, 2, on_click=True) == 50107
assert Q.pending_scene_trigger(453, 2, on_click=False) == 0
assert Q.pending_scene_trigger(453, 1, on_click=True) == 0
print("A1 OK: 453 步2 只在点光点时播 50107（AVG 12342）")

# ---- A2: 453 步2 点村落光点 → 播 50107，pending 保持 2 ----
fired = []
_of = D.fire_trigger
D.fire_trigger = lambda conn, tid: fired.append(int(tid))
try:
    c = FakeConn(_q(453, 2))
    assert Q.on_district_marker(c, 145303) is True
    assert fired == [50107], fired
    assert Q.pending_of(c, 453) == 2, "步2 不能预完成（战后靠 check 145307）"
    print("A2 OK: 453 步2 -> 推进行中场景 50107，pending 保持 2")
finally:
    D.fire_trigger = _of

# ---- A3: 战斗 60451 胜利 → check 145307 ----
assert Q.STORY_BATTLE_CHECK.get(60451) == 453
fired2 = []
D.fire_trigger = lambda conn, tid: fired2.append(int(tid))
try:
    c3 = FakeConn(_q(453, 2))
    ret = Q.after_story_battle(c3, 60451)
    assert fired2 == [145307], fired2
    assert ret == [(453, 145307)], ret
    q3 = c3.state["quests"]["453"]
    assert q3.get("check_fired") == 2
    print("A3 OK: 60451 胜利 -> check 145307（AVG 12343 + 步3）")
finally:
    D.fire_trigger = _of

# ---- A4: fire_trigger 顺序（AVG+quest 先推后执行） ----
seq = []
_o_exec = D.exec_trigger
_o_push = Q.push_trigger
D.exec_trigger = lambda conn, tid: seq.append(("exec", int(tid)))
Q.push_trigger = lambda conn, tid: seq.append(("push", int(tid)))
try:
    t307 = D.trigger(145307) or {}
    assert t307.get("_aAvgEnabled") and t307.get("_aQuestEnabled")
    D.fire_trigger(FakeConn(), 145307)
    assert seq == [("push", 145307), ("exec", 145307)], seq
    seq[:] = []
    t128 = D.trigger(145128) or {}
    assert int(t128.get("_aAvgId") or 0) == 10318
    assert not t128.get("_aAvgEnabled"), "145128 的 AVG 开关是关的（无剧情）"
    D.fire_trigger(FakeConn(), 145128)
    assert seq == [("exec", 145128), ("push", 145128)], seq
    print("A4 OK: 145307 先 push 后 exec；145128 无 AVG（沿用旧顺序）")
finally:
    D.exec_trigger = _o_exec
    Q.push_trigger = _o_push

# ---- B1: 451 步2 点故事点 → complete(2) + exec 145128 ----
completed = []
execd = []
_o_complete = Q.complete_step
_o_exec2 = D.exec_trigger
Q.complete_step = lambda conn, qid, n: completed.append((qid, n))
D.exec_trigger = lambda conn, tid: execd.append(int(tid))
try:
    cb = FakeConn(_q(451, 2))
    assert Q.on_district_marker(cb, 145103) is True
    assert completed == [(451, 2)], completed
    assert execd == [145128], execd
    print("B1 OK: 451 步2 -> complete(2) + exec 145128（无 AVG 步）")
finally:
    Q.complete_step = _o_complete
    D.exec_trigger = _o_exec2

# ---- B2: cmd128 成功后补发 exploration sync ----
import handlers as H  # noqa: E402

synced = []
_on_marker = Q.on_district_marker
_o_sync = H.send_exploration_sync
Q.on_district_marker = lambda conn, ev: True
H.send_exploration_sync = lambda conn: synced.append(1)
try:
    ch = FakeConn({})
    H.h_exploration(ch, [[128], [145103]], [], [], [])
    assert synced == [1], synced
    assert ch.pushes and ch.pushes[0][1] == [[7], [1]], ch.pushes
    print("B2 OK: cmd128 -> [7,1] + exploration sync（世界光点即时刷新）")
finally:
    Q.on_district_marker = _on_marker
    H.send_exploration_sync = _o_sync

# ---- C1: 关底球 enable 恒 1 ----
import dungeon as DG  # noqa: E402

for _idx in (0, 1, 99):
    cc = FakeConn({}, {"dungeon_floor_idx": _idx})
    assert DG._entrance_reply_enable(cc) == 1, _idx
print("C1 OK: 关底球 258 enable 恒 1（最终层也播放放大动画）")

# ---- C2: 巨石の砦 b08（id 18），熔岩遺跡仍 b10（id 20） ----
p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                 "bscene_override.json")
with io.open(p, encoding="utf-8") as f:
    ov = json.load(f)
for sec in list(range(5013, 5022)) + list(range(5136, 5154)):
    assert int(ov.get(str(sec)) or 0) == 18, (sec, ov.get(str(sec)))
for sec in range(5118, 5136):
    assert int(ov.get(str(sec)) or 0) == 20, (sec, ov.get(str(sec)))
print("C2 OK: 巨石の砦 5013-5021/5136-5153 = 18 (b08)；熔岩遺跡 = 20 (b10)")

print("ALL OK")
