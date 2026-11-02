"""一次性功能测试：①重复剧情链播去重（103 的 110327/110329/110333）；②quest 104
第 6 步伏击链（50079 → 60102 战斗 → 110411 收尾）；③SwitchCity(48)/Sync(16) 城市记忆。

全部用假 conn 跑，不碰真实 save_state.json（persist 被打桩）。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D
import quests as Q


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# 防止测试把真实存档写坏
Q.persist = lambda conn: None


def last_push(conn):
    return conn.pushes[-1]


def has_push(conn, module, u32):
    return any(p[0] == module and p[1] == u32 for p in conn.pushes)


# ---- ① 链播去重（Ctype3 场景 == ADV 的 AVG） --------------------------------
assert D.chain_replays_next_scene(110327) is True, "103 step2 对（10007）应抑制"
assert D.chain_replays_next_scene(110329) is True, "103 step3 对（10008）应抑制"
assert D.chain_replays_next_scene(110333) is True, "103 step5 对（10142）应抑制"
assert D.chain_replays_next_scene(110429) is False, "104 的 10010 是独有场景，不抑制"
assert D.chain_replays_next_scene(60102) is False, "纯战斗触发器不抑制"

import handlers as H
import rpc_ids as R

# 客户端发 110327（AVG 10006 结尾）→ 服务器 exec（推进 103→step2）+ ACK flag=0
c = FakeConn({"quests": {"103": {"id": 103, "status": 3, "completed_step": 1,
                                 "pending_step": 2}}})
H.h_trigger(c, [[256], [110327]], [], [], [])
assert last_push(c) == (R.C_TRIGGER, [[512], [0, 110327]], None, None), \
    "抑制的 ACK 应该是 [512][0, tid]，实际 %s" % (last_push(c),)
print("dup suppress OK:", last_push(c))

# 客户端发 110429（AVG 20014 结尾，104 的航班场景）→ 正常 flag=1
c2 = FakeConn({"quests": {"104": {"id": 104, "status": 3, "completed_step": 2,
                                  "pending_step": 3}}})
H.h_trigger(c2, [[256], [110429]], [], [], [])
assert last_push(c2) == (R.C_TRIGGER, [[512], [1, 110429]], None, None)
print("normal ack OK:", last_push(c2))


# ---- ② quest 104 第 6 步伏击链 ---------------------------------------------
# (a) 进入第 6 步（set_step）→ 自动推 50079（AVG 10011）
c3 = FakeConn({"quests": {"104": {"id": 104, "status": 3, "completed_step": 5,
                                  "pending_step": 5}}})
assert Q.pending_scene_trigger(104, 6) == 50079
assert Q.pending_scene_trigger(103, 2) == 0, "未开白的任务不推"
Q.set_step(c3, 104, 6)
assert has_push(c3, R.C_TRIGGER, [[512], [1, 50079]]), "set_step(6) 应推 50079"
assert c3.state["quests"]["104"].get("pending_scene_fired") == 6
n_before = len([p for p in c3.pushes if p[1] == [[512], [1, 50079]]])
Q.set_step(c3, 104, 6)   # 重复进入不重推
n_after = len([p for p in c3.pushes if p[1] == [[512], [1, 50079]]])
assert n_before == n_after == 1, "场景只推一次"
print("set_step fire 50079 OK")

# (b) AVG 10011 播完 → 客户端上报 60102 → 服务器开剧情战 1501/221
import battle as B

calls = {}
B.start_trigger_battle = (lambda conn, mg, scene, trigger_id=0, count=None:
                          calls.update(mg=mg, scene=scene, tid=trigger_id))
H.h_trigger(c3, [[256], [60102]], [], [], [])
assert last_push(c3) == (R.C_TRIGGER, [[512], [1, 60102]], None, None)
time.sleep(0.5)   # 战斗是 0.2s Timer 异步开（先落 ACK 再读战斗，同 tick 排队）
assert calls == {"mg": 1501, "scene": 221, "tid": 60102}, calls
print("battle 60102 OK:", calls)

# (c) 战斗结算后 → after_story_battle 推 110411（complete_step 7 + AVG 10012）
fired = Q.after_story_battle(c3, 60102)
assert fired == [(104, 110411)], fired
assert c3.state["quests"]["104"]["completed_step"] == 7
assert c3.state["quests"]["104"]["pending_step"] == 0
assert has_push(c3, R.C_TRIGGER, [[512], [1, 110411]])
assert Q.after_story_battle(c3, 60102) == [], "已推过不重推"
print("after_story_battle OK")

# (d) 读档重进（pending=6、场景没推过）→ 点 51406 光点补推 50079，且不推进步骤
c4 = FakeConn({"quests": {"104": {"id": 104, "status": 3, "completed_step": 5,
                                  "pending_step": 6}}})
assert Q.on_district_marker(c4, 51406) is True
assert has_push(c4, R.C_TRIGGER, [[512], [1, 50079]]), "读档后点光点应补推 50079"
assert c4.state["quests"]["104"]["pending_step"] == 6, "伏击步不靠点击完成"
assert c4.state["quests"]["104"]["completed_step"] == 5

def count50079(c):
    return len([p for p in c.pushes if p[1] == [[512], [1, 50079]]])

assert count50079(c4) == 1
# 刚推过（冷却内）再点 → 不重推（防连点）
Q.on_district_marker(c4, 51406)
assert count50079(c4) == 1, "冷却内（刚推过）不重推"
# 模拟"很久以前推过"（读档/重开客户端后重打）→ 允许整段重来
import time as _t
c4.state["quests"]["104"]["pending_scene_at"] = _t.time() - 999
Q.on_district_marker(c4, 51406)
assert count50079(c4) == 2, "没打完时重按可以重来"
# 战斗进行中再点 → 不重推
c4.state["quests"]["104"]["pending_scene_at"] = _t.time() - 999
c4.state["battle_mobs"] = {"trigger_id": 60102}
Q.on_district_marker(c4, 51406)
assert count50079(c4) == 2, "战斗进行中不重推"
# 该步走完（check 已推）→ 光点也随之关闭（stc=7，num=7 不再满足）
c4.state.pop("battle_mobs")
c4.state["quests"]["104"]["completed_step"] = 7
c4.state["quests"]["104"]["pending_step"] = 0
c4.state["quests"]["104"]["check_fired"] = 6
assert Q.on_district_marker(c4, 51406) is False
print("resume-click OK")

# (e) 战斗链以外的任务不受影响：普通步骤点光点仍然走 CompleteStep + 场景
c5 = FakeConn({"quests": {"103": {"id": 103, "status": 3, "completed_step": 2,
                                  "pending_step": 3}}})
Q.on_district_marker(c5, 51304)     # 103 第 3 步的光点
assert has_push(c5, R.C_QUEST, [[530], [103, 3]]), "普通步仍推 CompleteStep"
assert c5.state["quests"]["103"]["pending_step"] == 0
print("normal step OK")


# ---- ③ SwitchCity(48) / Sync(16) 城市记忆 ----------------------------------
c6 = FakeConn({"quests": {}})
H.h_exploration(c6, [[48], [301]], [], [], [])
assert c6.state["last_city"] == 301 and c6.state["last_map"] == 100, c6.state
assert last_push(c6) == (R.C_EXPLORATION, [[5], [301, 100]], None, [[]])
H.h_exploration(c6, [[16]], [], [], [])
u32 = last_push(c6)[1]
assert u32[0] == [3] and u32[1] == [100, 301, 0], u32
print("switchcity/sync OK:", u32)

print("ALL OK")
