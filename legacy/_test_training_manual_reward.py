# -*- coding: utf-8 -*-
"""2026-11-01 用户第 4 条：战斗训练左下角评价奖励必须手动领取。

M1 一键领取（cmd20）跳过章节训练评价奖励（110001/2/3 等）
M2 单条领取（cmd19）仍可正常领取
M3 普通成就仍可被一键领取
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import achv as A  # noqa: E402


class FakeConn:
    def __init__(self):
        self.state = {
            "achievements": {"3001": 1, "110001": 1, "110002": 1},
            "achv_rewarded": [],
            "achv_pending": [],
        }
        self.pushes = []

    def push(self, *a, **k):
        self.pushes.append((a, k))


granted = []
_orig_grant = A._grant_reward
_orig_persist = A._persist
_orig_remove = A._remove_reward_notification
A._grant_reward = lambda conn, aid: granted.append(int(aid))
A._persist = lambda conn: None
A._remove_reward_notification = lambda conn, aid: None
try:
    c = FakeConn()
    assert 110001 in A._manual_reward_ids(), sorted(A._manual_reward_ids())[:5]
    A.handle(c, [[20]], [[0]], [], [])
    assert 3001 in granted, granted
    assert 110001 not in granted, granted
    assert 110002 not in granted, granted
    assert c.state["achv_rewarded"] == [3001], c.state["achv_rewarded"]
    print("M1 OK：一键领取只领普通成就，训练评价奖励保留", granted)

    granted[:] = []
    A.handle(c, [[19], [110001]], [[0]], [], [])
    assert granted == [110001], granted
    assert 110001 in c.state["achv_rewarded"], c.state["achv_rewarded"]
    print("M2 OK：训练评价奖励可单条手动领取")
finally:
    A._grant_reward = _orig_grant
    A._persist = _orig_persist
    A._remove_reward_notification = _orig_remove

print("ALL OK")
