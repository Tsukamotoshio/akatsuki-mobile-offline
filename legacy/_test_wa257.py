# -*- coding: utf-8 -*-
"""wa257：开场新手战 HP=30 / 活动探索地战斗背景（2026-10-27 固定元素表）。

T1 序章第一战 trigger 60004（mob_group 119）→ hps 全 30
T2 quest 101 已完成 → 不再套 30（保留原 hp）
T3 セピス副本（101 / section 2001）→ battle_scene = 18（b08，地）
T3b 日版本 124 / 2001 同样为 18；104 → 21（b11，風）；130 → 24（b14，幻）
T3c 其他活动副本（110 / 8001）→ 不套固定表，保持原背景
T4 普通探索地 section 5001 → 仍走原覆盖表（不受セピス规则影响）
T5 event_dungeon.is_sepith_* / is_limited_event_* 边界
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import battle as B
import challenge as CH
import dungeon as D
import event_dungeon as ED


class FakeConn:
    def __init__(self, state=None):
        self.state = dict(state or {})
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


# T1：新手第一战 60004，101 未完成 → 30 HP
c1 = FakeConn({})
s1 = B.trigger_mob_spec(c1, 119, 301, 60004)
assert s1 is not None, "mob_group 119 不在 trigger_mobs.json"
assert s1["hps"] == [30.0], s1["hps"]
assert s1.get("first_battle_hp") == 30.0, s1.get("first_battle_hp")
assert s1["roles"] == [100099], s1["roles"]
print("T1 OK：序章第一战 60004 → HP 30（role 100099）")

# T1b：开场 115 后把客户端 Hp/MaxHp 也压到 30
c1b = FakeConn({
    "deploy": [201], "team_sub": [], "battle_mobs": dict(s1),
    "role_hp": [221, 221], "role_hp_max": [221, 221],
    "role_hp_initial": [221, 221],
})
assert B.apply_first_battle_hp(c1b) is True
assert c1b.state["mob_hp"] == [30.0], c1b.state["mob_hp"]
assert c1b.state["role_hp"][1] == 30 and c1b.state["role_hp_max"][1] == 30
_hp224 = [x for x in c1b.pushes
          if x[1] and x[1][0] and x[1][0][0] == 224]
assert [x[3][0] for x in _hp224] == [[1, 2, 30], [1, 1, 30]], _hp224
print("T1b OK：115 后 224 MaxHp/Hp=30，服务器账本同步")

# T2：101 已完成 → 保持设计 HP=100
c2 = FakeConn({"quests": {"101": {"status": 4, "completed_step": 1}}})
s2 = B.trigger_mob_spec(c2, 119, 301, 60004)
assert s2 is not None and s2["hps"] == [100.0], s2["hps"] if s2 else None
assert not s2.get("first_battle_hp"), s2.get("first_battle_hp")
print("T2 OK：101 已完成 → 不再套 30（HP 100）")

# T3：七曜セピス 101 / 2001 → 固定 b08（地）
c3 = FakeConn({"dungeon_instance": 101, "dungeon_section": 2001})
got3 = D.battle_scene_for(2001, c3)
assert got3 == 18, (got3, 18)
print("T3 OK：セピス 101/2001（地）→ battle_scene 18（b08）")
# T3b：日版本 124 同元素同场景；風 104 → 21(b11)；幻 130 → 24(b14)
c3b = FakeConn({"dungeon_instance": 124, "dungeon_section": 2001})
assert D.battle_scene_for(2001, c3b) == 18
for _inst, _want in ((102, 19), (103, 20), (104, 21), (105, 22),
                     (106, 23), (107, 24), (127, 21), (130, 24)):
    _sec = int(ED.sections_of(_inst)[0])
    cc = FakeConn({"dungeon_instance": _inst, "dungeon_section": _sec})
    assert D.battle_scene_for(_sec, cc) == _want, (_inst, _sec, _want)
assert ED.sepith_battle_scene(101) == 18
assert ED.sepith_battle_scene(104) == 21
assert ED.sepith_battle_scene(130) == 24
assert ED.sepith_battle_scene(108) is None
print("T3b OK：日版本/七元素固定映射 地18 水19 火20 風21 時22 空23 幻24")
# T3c：其他活动副本 110/8001 不套曜日（保持原背景）
c3c = FakeConn({"dungeon_instance": 110, "dungeon_section": 8001})
old3c = D.battle_scene_for(8001)
assert D.battle_scene_for(8001, c3c) == old3c
print("T3c OK：其他活动 110/8001 仍为 %s（未套曜日）" % old3c)

# T4：普通探索地 5001 不受活动规则影响（与旧调用结果一致）
c4 = FakeConn({"dungeon_instance": 25, "dungeon_section": 5001})
got4 = D.battle_scene_for(5001, c4)
old4 = D.battle_scene_for(5001)
assert got4 == old4, (got4, old4)
print("T4 OK：普通 5001 仍为 %s（未套活动背景）" % got4)

# T5：事件 / 期间限定 / セピス section 边界
assert ED.is_event_instance(108) is True
assert ED.is_event_instance(25) is False
assert ED.is_event_section(108, 3201) is True
assert ED.is_event_section(108, 5001) is False
assert ED.is_event_section(9999, 3201) is False
assert ED.is_limited_event_instance(110) is True
assert ED.is_limited_event_instance(108) is False
assert ED.is_limited_event_section(110, 8001) is True
assert ED.is_limited_event_section(108, 3201) is False
assert ED.is_sepith_instance(101) is True and ED.is_sepith_instance(107) is True
assert ED.is_sepith_instance(124) is True and ED.is_sepith_instance(130) is True
assert ED.is_sepith_instance(108) is False and ED.is_sepith_instance(110) is False
assert ED.is_sepith_section(101, 2001) is True
assert ED.is_sepith_section(124, 2001) is True
assert ED.is_sepith_section(101, 5001) is False
assert ED.is_sepith_section(110, 8001) is False
print("T5 OK：is_event_* / is_limited_event_* / is_sepith_* 边界")

# T6：宝物庫 108/3201 仍用原场景 29（常设特殊副本不受活动规则影响）
c6 = FakeConn({"dungeon_instance": 108, "dungeon_section": 3201})
assert D.battle_scene_for(3201, c6) == 29, D.battle_scene_for(3201, c6)
print("T6 OK：宝物庫 108/3201 仍为 29")

print("ALL OK — wa257 新手战 HP + 活动探索地固定战斗背景")
