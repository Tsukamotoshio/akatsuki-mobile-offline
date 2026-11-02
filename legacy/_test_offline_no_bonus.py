# -*- coding: utf-8 -*-
"""离线版权限/奖励保持不变（2026-10-30 用户澄清：只改线上版）。

O1 无限之塔：离线不发 500BC / 不展示 215；
O2 战斗训练（book0）：离线不发 300BC / 不展示 220；
O3 大乱斗（book2）：离线不发 300BC / 不发三色推荐状；
O4 体力：EventAP 上限 3 / 回复 6h；EndlessTower 上限 10。
"""
import os
import sys

# 不设置 AKATSUKI_ONLINE：按离线模式导入。
os.environ.pop("AKATSUKI_ONLINE", None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import currency as C        # noqa: E402
import design as D          # noqa: E402
import energy as E          # noqa: E402
import items as IT          # noqa: E402
import quests as Q          # noqa: E402
import rewards as RW        # noqa: E402

Q.persist = lambda conn: None
IT._persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state or {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _state(tid=0):
    return {
        "items": {}, "item_slot_next": 1, "currencies": {},
        "deploy": [201], "bench": [],
        "battle_mobs": {"roles": [100204], "lv": 1, "group": 1, "cls": 0,
                        "trigger_id": tid},
        "battle_rewarded": False,
    }


def _bc(c):
    return int(C.get(c, 1) or 0)


def _items(out):
    return {int(k): int(v) for k, v in (out.get("items") or {}).items()}


# O1 塔
c1 = FakeConn(_state(200005))
c1.state["tower_battle"] = 5
o1 = RW.battle_reward(c1)
assert _bc(c1) == 0, _bc(c1)
assert 215 not in _items(o1), o1
print("O1 OK：离线塔战不发 500BC / 无 215 展示")

# O2 训练 book0
c2 = FakeConn(_state(70010))
c2.state["quickbattle"] = {"te": 1012, "quest": 41012, "trigger": 70010}
o2 = RW.battle_reward(c2)
assert _bc(c2) == 0, _bc(c2)
assert 220 not in _items(o2), o2
print("O2 OK：离线训练不发 300BC / 无 220 展示")

# O3 大乱斗 book2
c3 = FakeConn(_state(80111))
c3.state["quickbattle"] = {"te": 3011, "quest": 43011, "trigger": 80111}
o3 = RW.battle_reward(c3)
it3 = _items(o3)
assert _bc(c3) == 0, _bc(c3)
assert not any(i in it3 for i in (1276, 1124, 1125)), it3
assert IT.count(c3, 1276) == 0 and IT.count(c3, 1124) == 0 \
    and IT.count(c3, 1125) == 0
print("O3 OK：离线大乱斗不发 BC / 三色推荐状")

# O4 体力上限/回复
assert E.CAP_OF[E.EVENTAP] == 3, E.CAP_OF
assert E.CAP_OF[4096] == 10, E.CAP_OF
assert E.FILL_IVAL[E.EVENTAP] == 21600, E.FILL_IVAL
print("O4 OK：离线 EventAP 3 / 6h；EndlessTower 10")

# O5 安全审计离线不生效：只带奖励的触发器客户端发送也放行
assert D.client_trigger_allowed(FakeConn(), 1000101) is True
print("O5 OK：离线不做客户端触发器安全校验")

print("ALL OK")
