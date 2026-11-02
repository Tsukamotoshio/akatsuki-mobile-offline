"""一次性功能测试（2026-10-13 晚）：①201 出航 120133 尾触发器送王都；
②251 步场景映射（消灭二次战斗循环）；③60251 战后推进（125134+125109）；
④between-4 / pending-4 补 125109；⑤125131 拦截（ACK 置 0 + 推 125135）。

全部用假 conn 跑，不碰真实 save_state.json（persist 被打桩）。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D
import quests as Q
import rpc_ids as R


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# 防止测试把真实存档写坏
Q.persist = lambda conn: None


def q251_state(completed=0, pending=0, status=3):
    return {"quests": {"251": {"id": 251, "status": status,
                               "completed_step": completed,
                               "pending_step": pending,
                               "pending_step_data": {}}}}


def has_push(conn, module, u32):
    return any(p[0] == module and p[1] == u32 for p in conn.pushes)


# ---- ① 201 出航：120133（AVG 10025 尾）→ 送玩家去王都（201,100） -------------
c = FakeConn({"quests": {"201": {"id": 201, "status": 3, "completed_step": 4,
                                 "pending_step": 0, "pending_step_data": {}}}})
D.exec_trigger(c, 120133, fired_by="client")
time.sleep(1.6)          # Timer(1.2) 送王都
assert c.state.get("last_city") == 201 and c.state.get("last_map") == 100, \
    "120133 应把 last_city/last_map 设为 201/100，实际 %s/%s" % (
        c.state.get("last_city"), c.state.get("last_map"))
assert has_push(c, R.C_EXPLORATION, [[5], [201, 100]]), \
    "120133 应收尾推 SwitchCity(201,100)，pushes=%s" % (c.pushes[-3:],)
assert 201 in (c.state.get("visited_cities") or []), "王都应进 visited_cities"
print("120133 -> grancel OK:", c.pushes[-1])

# ---- ② 251 步场景映射（旧映射把 125130 当 s4 场景 → 二次战斗循环）-----------
assert D.scene_trigger_for_step(251, 2) == 50035
assert D.scene_trigger_for_step(251, 3) == 125129
assert D.scene_trigger_for_step(251, 4) == 0, "s4 无场景（战后服务器补），不能是 125130"
assert D.scene_trigger_for_step(251, 5) == 50126
assert D.scene_trigger_for_step(251, 6) == 125132, "s6 必须钉 125132（报告对话）"
assert D.scene_trigger_for_step(251, 1) == 125126, "s1 走通用扫描（AVG 12121）"
print("251 step scene map OK")

# ---- ③ 60251 战后推进：completed=3 -> 125134(→4) + 125109(→5) ---------------
c2 = FakeConn(q251_state(completed=3))
out = Q.after_story_battle(c2, 60251)
assert (251, 125134) in out, "60251 胜利应补 125134，实际 %s" % (out,)
assert c2.state["quests"]["251"]["pending_step"] == 4, \
    "125134 应把 251 推到第 4 步（pending），实际 %s" % c2.state["quests"]["251"]
time.sleep(2.6)          # Timer(2.0) -> 125109
assert c2.state["quests"]["251"]["pending_step"] == 5, \
    "125109 应把 251 推到第 5 步（pending），实际 %s" % c2.state["quests"]["251"]
print("60251 aftermath OK:", c2.state["quests"]["251"])

# 幂等：已完成（4）再触发 60251 -> 不重复补
before = dict(c2.state["quests"]["251"])
out2 = Q.after_story_battle(c2, 60251)
assert out2 == [] and c2.state["quests"]["251"] == before, "非窄窗口不重复补"
print("60251 idempotent OK")

# ---- ④ between-4 / pending-4 点灯 -> 补 125109 ------------------------------
import handlers as H

c3 = FakeConn(q251_state(completed=4))          # 旧档：循环后停在 between-4
assert Q.on_district_marker(c3, 125103) is True
assert c3.state["quests"]["251"]["pending_step"] == 5, \
    "between-4 点灯应补 125109 推进到 5，实际 %s" % c3.state["quests"]["251"]
print("between-4 heal OK")

c4 = FakeConn(q251_state(pending=4))            # pending-4（理论新流程不出现）
assert Q.on_district_marker(c4, 125103) is True
assert c4.state["quests"]["251"]["pending_step"] == 5, "pending-4 点灯应补 125109"
print("pending-4 heal OK")

# ---- ⑤ 125131 兜底：ACK 保持 1（正常播 29024 回城）+ 推 251 s5→6 ----------
c5 = FakeConn(q251_state(completed=5))
H.h_trigger(c5, [[256], [125131]], [], [], [])
assert c5.pushes[-1] == (R.C_TRIGGER, [[512], [1, 125131]], None, None), \
    "125131 的 ACK 应为 flag=1（晚六修起不拦截，让客户端播 29024），实际 %s" % (
        c5.pushes[-1],)
assert c5.state["quests"]["251"]["pending_step"] == 6, \
    "125131 应收尾推 125135 到第 6 步，实际 %s" % c5.state["quests"]["251"]
print("125131 fallback OK:", c5.pushes[-1])

# ---- ⑤b between-5 再点灯 -> 推 125135（步 6）+ 播「街に戻る」125131 ---------
c5b = FakeConn(q251_state(completed=5))
assert Q.on_district_marker(c5b, 125103) is True
assert c5b.state["quests"]["251"]["pending_step"] == 6, \
    "between-5 点灯应推进到第 6 步，实际 %s" % c5b.state["quests"]["251"]
assert has_push(c5b, R.C_TRIGGER, [[512], [1, 125131]]), \
    "between-5 点灯应推 125131（AVG 29024 街に戻る），pushes=%s" % (c5b.pushes[-3:],)
print("between-5 return-scene OK")

# ---- ⑤c 59922（街道 DgnEnd）-> 送回王都（201,100）--------------------------
c5c = FakeConn({"last_city": 5001, "last_map": 100,
                "quests": {"251": {"id": 251, "status": 3, "completed_step": 6,
                                   "pending_step": 6, "pending_step_data": {}}}})
D.exec_trigger(c5c, 59922, fired_by="client")
time.sleep(1.2)
assert c5c.state.get("last_city") == 201 and \
    has_push(c5c, R.C_EXPLORATION, [[5], [201, 100]]), \
    "59922（街道退场）应送回王都，实际 last=%s pushes=%s" % (
        c5c.state.get("last_city"), c5c.pushes[-2:])
print("59922 street-return OK")

# ---- ⑥ 52107 确认弹窗链（晚五修）+ 防连点 + 窗口 + 送王都 --------------------
# 点击 = 先弹确认（5003/AVG 29015「リーベル王国…出発しますか？」）……
c6 = FakeConn({"quests": {"201": {"id": 201, "status": 3, "completed_step": 3,
                                  "pending_step": 4, "pending_step_data": {}}}})
assert Q.on_district_marker(c6, 52107) is True
assert c6.state["quests"]["201"]["completed_step"] == 4 and \
    c6.state["quests"]["201"]["pending_step"] == 0, \
    "52107 应先推 CompleteStep(4) 窄窗口（120133 自查 = 无 pending + completed==4），" \
    "实际 %s" % c6.state["quests"]["201"]
assert has_push(c6, R.C_TRIGGER, [[512], [1, 5003]]), \
    "52107 应先推确认弹窗 5003（AVG 29015），实际 pushes=%s" % (c6.pushes[-3:],)
assert 120132 not in (c6.state.get("fired_interact_triggers") or []), \
    "确认阶段还不该播到达剧情（120132）"
n1 = len(c6.pushes)
assert Q.on_district_marker(c6, 52107) is True, "连点应被吞掉（返回 True 不报错）"
assert len(c6.pushes) == n1, "连点不应再推，实际多了 %s" % (c6.pushes[n1:],)
# ……选「飛行船に搭乗」→ AVG 29016 播完 → 客户端上报 20012 → 此刻才播到达剧情
c6.state["scene_last_ts"] = 0          # 清场景闸门（真实流程里选完已隔 >8s）
H.h_trigger(c6, [[256], [20012]], [], [], [])
assert 120132 in (c6.state.get("fired_interact_triggers") or []), \
    "20012（乘船确认）应记账 120132"
assert has_push(c6, R.C_TRIGGER, [[512], [1, 120132]]), \
    "20012 后应推到达剧情 120132（AVG 10025），pushes=%s" % (c6.pushes[-3:],)
# 到达剧情尾 120133 → 步 5 + 送王都
D.exec_trigger(c6, 120133, fired_by="client")
time.sleep(1.6)
assert c6.state.get("last_city") == 201 and \
    has_push(c6, R.C_EXPLORATION, [[5], [201, 100]]), \
    "窗口补好后 120133 应收尾送王都"
print("52107 confirm->board->travel OK")

# ---- ⑦ 出航光点 → 直接世界地图（2026-10-14 用户）---------------------------
# "城镇地图点出航图标不应该先连接到飞行船，而是应该直接链接世界地图"：
# 10007（克洛斯贝尔）/12006（王都）/90xx（リーベル各停泊点）不再 fire 702
# （panel_bridge；客户端 ShowPanelInExploration 判 IsPanelInAirship → 先把
# 子场景切到飞行船），而是推 Exploration SwitchMap(6) [当前地图] →
# 客户端 HandleSwitchMap → 事件 80 → ChangeToWorld → 直接世界地图。
c7 = FakeConn({"last_map": 101, "last_city": 101,
               "quests": {"201": {"id": 201, "status": 4,
                                  "completed_step": 5, "pending_step": 5,
                                  "pending_step_data": {}}}})
assert Q.on_district_marker(c7, 10007) is True, "出航光点 10007 应被认领"
assert has_push(c7, R.C_EXPLORATION, [[6], [101]]), \
    "出航光点应直接推 SwitchMap(101)，pushes=%s" % (c7.pushes[-3:],)
assert not has_push(c7, R.C_TRIGGER, [[512], [1, 702]]), \
    "不应再开舰桥（702）——那会把子场景切到飞行船"
c7b = FakeConn({"last_map": 100, "last_city": 201,
                "quests": {"201": {"id": 201, "status": 4,
                                   "completed_step": 5, "pending_step": 5,
                                   "pending_step_data": {}}}})
assert Q.on_district_marker(c7b, 12006) is True
assert has_push(c7b, R.C_EXPLORATION, [[6], [100]]), c7b.pushes[-3:]
c7c = FakeConn({"last_map": 101})               # 201 未完成：没飞船，无反应
assert Q.on_district_marker(c7c, 10007) is False and c7c.pushes == []
print("出航光点->世界地图 OK：10007→[6][101] / 12006→[6][100] / 未完成无反应")

print("ALL OK")
