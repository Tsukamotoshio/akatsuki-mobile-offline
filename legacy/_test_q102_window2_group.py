# -*- coding: utf-8 -*-
"""2026-10-31 quest 102 窗口 2：只认 group 102（100102）的アーツ击破。

原版只有 100102 是「普通攻撃が効かない魔獣」；100101/100103 正常。
如果第 1 战先打了 100102（first_group=102），它已经不在了，窗口 2
允许任意アーツ击破推进，避免旧档/乱序打法卡死。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import quests as Q  # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, first_group):
        self.state = {
            "quests": {"102": {"id": 102, "status": 3,
                               "completed_step": Q.WIN_ARTS,
                               "pending_step": 0,
                               "pending_step_data": {}}},
            "dungeon_floor_idx": 0,
            "q102": {"first_group": first_group},
            "deploy": [201],
        }
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


_fired = []
_orig_fire = Q.D.fire_trigger
Q.D.fire_trigger = lambda conn, tid, *a, **kw: _fired.append(int(tid))
try:
    # group 103 + アーツ → 不计（不是 100102）
    c = FakeConn(101)
    Q.on_kill(c, 103, 0, is_arts=True, uid="u103")
    assert _fired == [], _fired
    assert int((c.state.get("q102") or {}).get("arts") or 0) == 0

    # group 102 + 普攻 → 不计
    Q.on_kill(c, 102, 0, is_arts=False, uid="u102")
    assert _fired == [], _fired
    assert int((c.state.get("q102") or {}).get("arts") or 0) == 0

    # group 102 + アーツ → 110228
    Q.on_kill(c, 102, 0, is_arts=True, uid="u102")
    assert _fired == [110228], _fired
    assert int((c.state.get("q102") or {}).get("arts") or 0) == 1

    # 第 1 战先打了 100102（first_group=102）→ 任意アーツ击破都算
    _fired.clear()
    c2 = FakeConn(102)
    Q.on_kill(c2, 103, 0, is_arts=True, uid="u103")
    assert _fired == [110228], _fired
    assert int((c2.state.get("q102") or {}).get("arts") or 0) == 1
finally:
    Q.D.fire_trigger = _orig_fire

print("OK：窗口 2 只认 group 102；first_group=102 时允许任意アーツ击破")
print("ALL OK")
