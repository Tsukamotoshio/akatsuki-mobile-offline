# -*- coding: utf-8 -*-
"""2026-11-01 用户第 1 条：支援列表的分隊等级/角色等级/戦力。

S1 alv = 存档 player_lv（分隊レベル），不是队首角色等级
S2 rlv = 队首角色等级
S3 rbp = 队伍总战力（非 0；公式与客户端 RoleUtil.GetTeamScore 一致）
S4 friend_json 使用上述字段
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers as H  # noqa: E402

state = {
    "player_name": "T",
    "player_lv": 7,
    "deploy": [201],
    "team_sub": [],
    "roles_owned": [201],
    "role_lv": {"role-local-201": {"lv": 3}},
}
e = H._entry_from_state("u-test", state, "test")
assert e["alv"] == 7, e
assert e["rlv"] == 3, e
assert e["rbp"] is None, e          # 延迟计算
j = json.loads(H.friend_json(e))
assert j["alv"] == 7 and j["rlv"] == 3 and j["rbp"] > 0, j
print("S1/S2/S3 OK：alv=7 rlv=3 rbp=%s" % j["rbp"])
print("S4 OK：friend_json", {k: j[k] for k in ("alv", "rlv", "rbp")})
print("ALL OK")
