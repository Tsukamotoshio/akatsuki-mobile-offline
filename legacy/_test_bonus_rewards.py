# -*- coding: utf-8 -*-
"""2026-10-30 用户指定追加奖励（结算列表一起显示）。

B1 无限之塔：每层**首次通关** 500BC（结算 items 出现展示道具 215，
   不实发）；同层重复通关不再给；
B2 战斗训练（非大乱斗）：每关**首次通关** 300BC（展示 220）；重复不再给；
B3 大乱斗：**每关每日首次** 300BC + ダイヤ/クロガネ/グレン 推荐状
   3/12/25（两项同逻辑）；同关同日重复两项都不给；换关同日再给；
   次日同关再给；
B4 同一场重复结算（reward_json 幂等）不重复发；
B5 能量上限/回复：EventAP 10 把/3h；EndlessTower 30；
B7 旧进度补记：quest 已完成的塔层/训练关不再算首通（新层/新关照发）。
"""
import os
import sys

# 这批追加奖励/钥匙上限由“在线规则”生效；本测试按开发版模式跑
# （AKATSUKI_RULES=online，但仍是本地离线数据/端口）。
os.environ["AKATSUKI_RULES"] = "online"

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import battle as B          # noqa: E402
import currency as C        # noqa: E402
import energy as E          # noqa: E402
import endless_tower as ET  # noqa: E402
import items as IT          # noqa: E402
import quests as Q          # noqa: E402
import rewards as RW        # noqa: E402
import rules_online as RO   # noqa: E402
import training as T        # noqa: E402

Q.persist = lambda conn: None
IT._persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state or {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _base_state(trigger_id=0):
    return {
        "items": {}, "item_slot_next": 1, "currencies": {},
        "deploy": [201], "bench": [],
        "battle_mobs": {"roles": [100204], "lv": 1, "group": 1, "cls": 0,
                        "trigger_id": trigger_id},
        "battle_rewarded": False,
    }


def _bc(c):
    return int(C.get(c, 1) or 0)


def _items(out):
    return {int(k): int(v) for k, v in (out.get("items") or {}).items()}


# ---- B1 无限之塔（每层首次通关）----
c1 = FakeConn(_base_state(200005))
c1.state["tower_battle"] = 5
out1 = RW.battle_reward(c1)
assert _bc(c1) == 500, _bc(c1)
it1 = _items(out1)
assert it1.get(215) == 1, it1
assert IT.count(c1, 215) == 0, "BC 展示道具不能真发"
print("B1 OK：塔首通 500BC（展示 215、不实发，货币 +500）")
# 同一层重复通关：不再给 BC / 展示道具
out1b = RW.battle_reward(c1)
assert _bc(c1) == 500, ("同层重复又发了 BC", _bc(c1))
assert 215 not in _items(out1b), _items(out1b)
print("B1b OK：同层重复通关不再给 BC")

# ---- B2 战斗训练（序章-终章，book0；每关首次通关）----
c2 = FakeConn(_base_state(70010))
c2.state["quickbattle"] = {"te": 1012, "quest": 41012, "trigger": 70010}
out2 = RW.battle_reward(c2)
assert _bc(c2) == 300, _bc(c2)
it2 = _items(out2)
assert it2.get(220) == 1, it2
assert IT.count(c2, 220) == 0
print("B2 OK：训练关首通 300BC（展示 220、不实发）")
# 同一关重复通关：不再给 BC
out2b2 = RW.battle_reward(c2)
assert _bc(c2) == 300, ("同关重复又发了 BC", _bc(c2))
assert 220 not in _items(out2b2)
print("B2b OK：同训练关重复通关不再给 BC")
# 回想/探索指南（book1）不属于「序章-终章」训练，不发 300BC
c2b = FakeConn(_base_state(38005))
c2b.state["quickbattle"] = {"te": 2001, "quest": 42001, "trigger": 38005}
out2b = RW.battle_reward(c2b)
assert _bc(c2b) == 0 and 220 not in _items(out2b), (_bc(c2b), out2b)
print("B2c OK：回想/探索指南（book1）不加 BC")

# ---- B3 大乱斗（book2；每关每日首次）----
_c3day = [1000]
_orig_day = RO._day_index
RO._day_index = lambda: _c3day[0]
try:
    c3 = FakeConn(_base_state(80111))
    c3.state["quickbattle"] = {"te": 3011, "quest": 43011, "trigger": 80111}
    out3 = RW.battle_reward(c3)
    assert _bc(c3) == 300, _bc(c3)
    it3 = _items(out3)
    assert it3.get(220) == 1, it3
    assert it3.get(1276) == 3 and it3.get(1124) == 12 and it3.get(1125) == 25, it3
    assert IT.count(c3, 1276) == 3
    assert IT.count(c3, 1124) == 12
    assert IT.count(c3, 1125) == 25
    print("B3 OK：大乱斗当日首通 300BC + 推荐状 3/12/25（实物+列表）")

    # 同一关同一天重复：BC 和推荐状都不再给
    out3b = RW.battle_reward(c3)
    assert _bc(c3) == 300, ("同关同日重复又发了 BC", _bc(c3))
    it3b = _items(out3b)
    assert not any(i in it3b for i in (1276, 1124, 1125)), it3b
    assert 220 not in it3b
    print("B3b OK：同关同日重复不再给 BC/推荐状")

    # 同一天换一关：再给 300BC + 推荐状
    c3.state["quickbattle"] = {"te": 3012, "quest": 43012, "trigger": 80112}
    c3.state["battle_mobs"]["trigger_id"] = 80112
    out3c = RW.battle_reward(c3)
    assert _bc(c3) == 600, ("换关没有给 BC", _bc(c3))
    it3c = _items(out3c)
    assert it3c.get(1276) == 3 and it3c.get(1124) == 12 \
        and it3c.get(1125) == 25, it3c
    print("B3c OK：同日不同关各给一次 BC + 推荐状")

    # 次日同关：再给 300BC
    _c3day[0] = 1001
    c3.state["quickbattle"] = {"te": 3011, "quest": 43011, "trigger": 80111}
    c3.state["battle_mobs"]["trigger_id"] = 80111
    RW.battle_reward(c3)
    assert _bc(c3) == 900, ("次日同关没有给 BC", _bc(c3))
    print("B3d OK：次日同关重置后再给 BC")
finally:
    RO._day_index = _orig_day

# ---- B4 幂等（battle.reward_json 同场只结算一次）----
c4 = FakeConn(_base_state(200003))
c4.state["tower_battle"] = 3
out4a = B.reward_json(c4, True)
bc_a = _bc(c4)
out4b = B.reward_json(c4, True)
assert _bc(c4) == bc_a, (_bc(c4), bc_a)
assert out4a == out4b, (out4a, out4b)
print("B4 OK：同场重复结算不重复发（BC 保持 %s）" % bc_a)

# ---- B7 旧进度补记：已完成 quest 的层/关不再算首通 ----
q_tower = int((ET.floor_row(5) or {}).get("quest") or 0)
_trow = T.stage(1012) or {}
q_train = int(_trow.get("_quest") or 0) or 41012
assert q_tower and q_train, (q_tower, q_train)
c7 = FakeConn(_base_state(200005))
c7.state["quests"] = {str(q_tower): {"status": 4},
                      str(q_train): {"status": 4}}
c7.state["tower_battle"] = 5
out7 = RW.battle_reward(c7)
assert _bc(c7) == 0 and 215 not in _items(out7), (_bc(c7), _items(out7))
c7.state["quickbattle"] = {"te": 1012, "quest": 41012, "trigger": 70010}
c7.state["battle_mobs"]["trigger_id"] = 70010
out7b = RW.battle_reward(c7)
assert _bc(c7) == 0 and 220 not in _items(out7b), (_bc(c7), _items(out7b))
print("B7 OK：已通关的塔层/训练关补记后不再发首通 BC")
# 但没通关过的新层仍发
c7.state["tower_battle"] = 6
c7.state["battle_mobs"]["trigger_id"] = 200006
RW.battle_reward(c7)
assert _bc(c7) == 500, ("新层应发首通 BC", _bc(c7))
print("B7b OK：新层仍发首通 BC")

# ---- B6 残留状态不误发 ----
# 塔战败 / 训练撤退时 tower_battle、quickbattle 不会被清；下一场普通战斗
# （trigger_id=0）必须不发任何追加奖励。
c4b = FakeConn(_base_state(0))
c4b.state["tower_battle"] = 3
c4b.state["quickbattle"] = {"te": 1012, "quest": 41012, "trigger": 70010}
out4b = RW.battle_reward(c4b)
it4b = _items(out4b)
assert _bc(c4b) == 0, _bc(c4b)
assert 215 not in it4b and 220 not in it4b, it4b
assert not any(i in it4b for i in (1276, 1124, 1125)), it4b
print("B6 OK：残留 tower_battle/quickbattle 不误发（trigger 不匹配）")

# ---- B5 能量上限/回复 ----
assert E.CAP_OF[E.EVENTAP] == 10, E.CAP_OF
assert E.CAP_OF[4096] == 30, E.CAP_OF
assert E.FILL_IVAL[E.EVENTAP] == 10800, E.FILL_IVAL
print("B5 OK：EventAP 上限 10 / 3h；EndlessTower 上限 30")

print("ALL OK")
