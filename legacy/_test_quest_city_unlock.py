# -*- coding: utf-8 -*-
"""可接主线 → 目的地城市解锁（CityList）自测（2026-10-20）。

用户实报"任务面板只剩每日任务"：主线 607（ルーアン）可接，但 city 701
从未去过 → 不在 PlayerExploration.CityList → 客户端面板不显示 607，
世界地图上ルーアン的城市按钮也不出现。

修：send_exploration_sync(conn, quests=visible_quests 结果) 把
status==2（Startable）的主/支线所在城市加入 CityList。

覆盖：
  U1 district_event 映射 607→701；
  U2 quests 里 607 Startable → city_list["701"]=true，map_list["100"]=true；
  U3 607 非 Startable（status4）→ 不解锁 701；
  U4 无 quests 参数（老调用）→ 行为不变。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D
import handlers as H
import rpc_ids as R


class FakeConn:
    def __init__(self):
        self.state = {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


def sync_payload(c):
    for m, u32, u64, s32, strs in c.pushes:
        if m == R.C_EXPLORATION and u32 and u32[0] == [3]:
            return json.loads(strs[0][0])
    return None


# U1
rows = D.table("district_event")
cities = sorted({int(t["_city_id"]) for t in rows.values()
                 if int(t.get("_quest_id") or 0) == 607})
assert cities == [701], cities
assert H._quest_city_map().get("607") == [701]
print("U1 OK：district_event 607 -> city 701")

# U2 Startable -> 解锁城市与其地图
c = FakeConn()
c.state["visited_cities"] = [101]
c.state["visited_maps"] = [101]
H.send_exploration_sync(c, quests={"607": {"id": 607, "status": 2}})
p = sync_payload(c)
assert p and p["city_list"].get("701") is True, p
assert p["map_list"].get("100") is True, p
print("U2 OK：607 Startable -> CityList 加入 701（map 100）")

# U3 非 Startable -> 不解锁
c = FakeConn()
c.state["visited_cities"] = [101]
c.state["visited_maps"] = [101]
H.send_exploration_sync(c, quests={"607": {"id": 607, "status": 4}})
p = sync_payload(c)
assert p and "701" not in p["city_list"], p
print("U3 OK：607 Completed -> 不解锁 701")

# U4 老调用（不传 quests）行为不变
c = FakeConn()
c.state["visited_cities"] = [101]
c.state["visited_maps"] = [101]
H.send_exploration_sync(c)
p = sync_payload(c)
assert p and "701" not in p["city_list"], p
print("U4 OK：不传 quests 时保持原行为")

# U5 h_quest 256 登录同步 → 512 里含 607，且探索同步带 701
import quests as Q
_orig_vis = Q.visible_quests
_orig_roll = Q.daily_quests_rollover
_orig_dates = Q.push_after_future_dates
try:
    Q.daily_quests_rollover = lambda conn: None
    Q.push_after_future_dates = lambda conn: None
    Q.visible_quests = lambda conn: {"607": {"id": 607, "status": 2}}
    c = FakeConn()
    c.state["visited_cities"] = [101]
    c.state["visited_maps"] = [101]
    H.h_quest(c, [[256]], [], [], [])
    payload = sync_payload(c)
    assert payload and payload["city_list"].get("701") is True, payload
    has512 = any(m == R.C_QUEST and u32 and u32[0] == [512]
                 for m, u32, u64, s32, strs in c.pushes)
    assert has512, [p[1] for p in c.pushes if p[0] == R.C_QUEST]
    print("U5 OK：h_quest 256 → 512 + 探索同步含 701")
finally:
    Q.visible_quests = _orig_vis
    Q.daily_quests_rollover = _orig_roll
    Q.push_after_future_dates = _orig_dates

print("ALL OK")
