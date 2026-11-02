# -*- coding: utf-8 -*-
"""PR #23 复审：testlineup 改核心回路后，testlineupoff 恢复原值。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import game_server as GS      # noqa: E402
import player_data as PD      # noqa: E402


class C:
    def __init__(self, state):
        self.state = state
        self.addr = "lineup-mq"


# 原有核心回路 91002/槽50
c = C({"orbments": {"role-local-201": {"master_iid": 91002,
                                       "master_sid": 50}}})
GS._test_lineup_mq_snapshot(c, [201], PD)
assert c.state["_test_lineup_mq_snapshot"]["201"]["iid"] == 91002
c.state["orbments"]["role-local-201"]["master_iid"] = 92016
c.state["orbments"]["role-local-201"]["master_sid"] = 999
assert GS._test_lineup_mq_restore(c, PD) is True
assert c.state["orbments"]["role-local-201"] == {
    "master_iid": 91002, "master_sid": 50}, c.state["orbments"]
print("OK1：原核心回路 91002/50 恢复")

# 原本没有核心回路：关闭后不留下 92016 的 master 键
c2 = C({})
GS._test_lineup_mq_snapshot(c2, [302], PD)
c2.state.setdefault("orbments", {}).setdefault(
    "role-local-302", {})["master_iid"] = 92016
c2.state["orbments"]["role-local-302"]["master_sid"] = 777
assert GS._test_lineup_mq_restore(c2, PD) is True
assert c2.state.get("orbments", {}).get("role-local-302") in (
    None, {}), c2.state["orbments"]
print("OK2：原本无核心回路 → 关闭后清空 master 键")

print("ALL OK")
