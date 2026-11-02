# -*- coding: utf-8 -*-
"""③⁹⁴ 通用任务重置回归（只测纯逻辑，不碰存档/服务器）。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import quests as Q


class FakeConn(object):
    def __init__(self):
        self.state = {
            "quests": {
                "455": {"id": 455, "status": 4, "completed_step": 8},
                "101": {"id": 101, "status": 4},
                "20001": {"id": 20001, "status": 3},
            },
            "fired_interact_triggers": [
                145526, 145532, 50063, 50067, 110101, 999999,
                4001, 110101,
            ],
            "q455_story": {"fired": [3]},
            "q101": {"x": 1},
            "quest_scene_guard": {"455": {"step": 3}},
            "post_battle_guard": {"455": {"step": 4}},
        }
        self.sent = []

    def push(self, idx, **kw):
        self.sent.append((idx, kw))


Q.persist = lambda conn: None
Q._log = lambda msg: None

c = FakeConn()
info = Q.reset_quest(c, 455)
assert "455" not in c.state["quests"], "quest 455 未删除"
assert 145526 not in c.state["fired_interact_triggers"], "145526 未清"
assert 145532 not in c.state["fired_interact_triggers"], "145532 未清"
assert 50063 not in c.state["fired_interact_triggers"], "50063 未清"
assert 999999 in c.state["fired_interact_triggers"], "无关 fired 被误删"
assert 110101 in c.state["fired_interact_triggers"], "quest101 的触发器被误删"
assert "q455_story" not in c.state, "q455_story 未清"
assert "455" not in c.state["quest_scene_guard"], "scene guard 未清"
assert "455" not in c.state["post_battle_guard"], "battle guard 未清"
assert c.sent, "没有推 517 Reset"
# 2026-10-20：reset 之后还会 _push_resync（512 + 探索同步），所以 517
# 不一定在最后一个包——按内容查找。
_r517 = [s for s in c.sent
         if s[1].get("uint32") and s[1]["uint32"][0] == [517]]
assert _r517 and _r517[0][1]["uint32"][1] == [455], c.sent
print("R1 455 reset OK, fired", info["fired"])

# 主线 101：qust 条目/q101 清掉，其余任务不动
c2 = FakeConn()
Q.reset_quest(c2, 101)
assert "101" not in c2.state["quests"]
assert "q101" not in c2.state
assert "455" in c2.state["quests"] and "20001" in c2.state["quests"]
assert 4001 in c2.state["fired_interact_triggers"]
assert 110101 not in c2.state["fired_interact_triggers"], "101 的接取触发器未清"
print("R2 main quest 101 reset OK")

# 每日 20001：条目删除即可（daily_cycle 基线不动）
c3 = FakeConn()
Q.reset_quest(c3, 20001)
assert "20001" not in c3.state["quests"]
assert "455" in c3.state["quests"]
print("R3 daily 20001 reset OK")

# 未接取的任务也能安全再 reset（幂等，不抛异常）
c4 = FakeConn()
c4.state["quests"].pop("455")
Q.reset_quest(c4, 455)
assert "455" not in c4.state["quests"]
print("R4 idempotent OK")

print("ALL OK")
