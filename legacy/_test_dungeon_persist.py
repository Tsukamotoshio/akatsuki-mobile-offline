# -*- coding: utf-8 -*-
"""P1-P4：探索地 dead_mobs / used_interacts 跨重登保留 + 新局清理。

2026-11-01 用户第 8 条：第二层遇到 bug，重新登录后 BOSS 出现，但通关评价
只算当前层（上一层的击破数丢了）。根因是这两本账不在 SAVE_KEYS，重登后
只剩 dungeon_floor_idx 续层。现在：
  P1 SAVE_KEYS 含 dead_mobs / used_interacts
  P2 同一次访问（floor_key 一致）重进保留已击破/已用节点
  P3 新一局（floor_key 不同）清账，避免同名楼层少怪
  P4 离本 push_exit 也清 dead_mobs（旧版只清 used_interacts）
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dungeon as DU  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


FAIL = []


def chk(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAIL.append(msg)


# P1
chk("dead_mobs" in Q.SAVE_KEYS and "used_interacts" in Q.SAVE_KEYS,
    "P1 SAVE_KEYS 含 dead_mobs/used_interacts")

# P2 同一局续玩保留
c = FakeConn({"dungeon_section": 5001, "dungeon_instance": 25,
              "dgn_cleared": [5001], "deploy": [201], "roles_owned": [201],
              "currencies": {}, "items": {}, "quests": {}})
DU.handler(c, [[0], [25, 5001]], [[]])
key = c.state.get("dungeon_floor_key")
fl = DU.floors_of(c)[0]
c.state["dead_mobs"] = {fl: ["111"]}
c.state["used_interacts"] = {fl: ["222"]}
c.state["dungeon_floor_idx"] = 0
DU.handler(c, [[0], [25, 5001]], [[]])
chk(c.state.get("dungeon_floor_key") == key, "P2 floor_key 保持")
chk((c.state.get("dead_mobs") or {}).get(fl) == ["111"]
    and (c.state.get("used_interacts") or {}).get(fl) == ["222"],
    "P2 续玩保留 dead_mobs/used_interacts：%s %s"
    % (c.state.get("dead_mobs"), c.state.get("used_interacts")))

# P3 新一局清账
c.state["dungeon_floor_key"] = "999:9999"
c.state["dead_mobs"] = {fl: ["111"]}
c.state["used_interacts"] = {fl: ["222"]}
c.state["dungeon_floor_idx"] = 0
DU.handler(c, [[0], [25, 5001]], [[]])
chk(not c.state.get("dead_mobs") and not c.state.get("used_interacts"),
    "P3 新局清账：dead=%s used=%s"
    % (c.state.get("dead_mobs"), c.state.get("used_interacts")))

# P4 push_exit 清 dead_mobs
c.state["dead_mobs"] = {fl: ["111"]}
DU.push_exit(c)
chk("dead_mobs" not in c.state and "used_interacts" not in c.state,
    "P4 离本清 dead_mobs/used_interacts")

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
