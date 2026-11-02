# -*- coding: utf-8 -*-
"""探索地第一层小怪 6 只（2026-10-18 用户最终口径）。

先在太阳之岩试，随后推广：
  "把ミストヴァルト第一层的小怪，不包括手配魔兽，全部变成进战斗后 6 只，
   刚才的太阳之岩也不能包括手配魔兽指定的那一只，把这个更改同步到全部的
   探索地里（包括活动探索地第一层）"。

覆盖：
  S1 太陽の砦 5070 第1层 → 6；S2 第2层 → 1；
  S3 普通探索地 5058 第1层 → 6；S3b ミストヴァルト 5085 → 6；
  S3c 活动探索地 2001 / 8001 第1层 → 6；S3d 宝物庫 3201 → 6；
  S4 动态任务魔獣分支 → 1；
  S5 手配魔獣指定 role → 1（不复制）；
  S6 Boss 级（cls>=2）→ 1；
  S7 非探索地（考试场 51）→ 1。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dungeon as DU      # noqa: E402


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


UID = "101000246"
INFO = {"role": 100246, "group": 61201, "lv": 20, "spd": 18.5,
        "hp": 12345.0, "atk": 9001, "cls": 0}
_orig_floors = DU.floors_of
_orig_mobs = DU.FLOOR_MOBS
_orig_targets = DU._quest_mob_targets
DU.floors_of = lambda conn: ["F1", "F2"]
DU.FLOOR_MOBS = {"F1": {UID: dict(INFO)}, "F2": {UID: dict(INFO)}}
DU._quest_mob_targets = lambda conn: set()


def spec(sec, idx=0, uid=UID):
    c = FakeConn({"dungeon_section": sec, "dungeon_floor_idx": idx})
    return DU.mob_spec_for(c, uid)


try:
    for sec, label in ((5070, "太陽の砦"),
                       (5058, "普通探索地"),
                       (5085, "ミストヴァルト"),
                       (2001, "活動・七曜セピス"),
                       (8001, "活動・計略の森"),
                       (3201, "宝物庫")):
        s = spec(sec)
        assert s and len(s["roles"]) == 6, (sec, s)
        assert s["roles"] == [100246] * 6, (sec, s["roles"])
        assert len(s["uids"]) == 6 and len(set(s["uids"])) == 6, (sec, s["uids"])
        assert s["uids"][0] == UID, s["uids"]
        assert s["hps"] == [12345.0] * 6 and s["spds"] == [18.5] * 6, (sec, s)
        print("S1/S3 %s section %s 第1层 -> 6 只 OK" % (label, sec))

    # S2 第二层保持 1 只
    s = spec(5070, 1)
    assert len(s["roles"]) == 1, s
    print("S2 OK：第2层 -> 1 只")

    # S4 动态任务魔獣分支不受影响
    c = FakeConn({"dungeon_section": 5070, "dungeon_floor_idx": 0})
    DU.FLOOR_MOBS = {"F1": {}, "F2": {}}
    import quests as Q
    Q.is_quest_mob = lambda uid: True
    Q.nm006_spec = lambda uid: {"roles": [100101], "uids": [str(uid)],
                                "group": 100101, "lv": 1,
                                "spds": [10.0], "hps": [100.0]}
    s = DU.mob_spec_for(c, "q-uid")
    assert len(s["roles"]) == 1, s
    print("S4 OK：动态任务魔獣 -> 1 只")
    DU.FLOOR_MOBS = {"F1": {UID: dict(INFO)}, "F2": {UID: dict(INFO)}}

    # S5 手配魔獣指定的 role 不复制；每日讨伐目标仍要复制（6 只都计数）
    DU._quest_mob_targets = lambda conn: {100246}
    s = spec(5070)
    assert len(s["roles"]) == 1, s
    DU._quest_mob_targets = _orig_targets
    print("S5 OK：手配魔獣指定 role 100246 -> 1 只（不复制）")

    # S5b 真实 _quest_mob_targets：手配 358 的目标 100268 排除；
    #     每日 20008 的目标 100246 不排除（继续 6 只）
    cq = FakeConn({"dungeon_section": 5070, "dungeon_floor_idx": 0,
                   "quests": {"20008": {"status": 3, "pending_step": 1},
                              "358": {"status": 3, "pending_step": 1}}})
    targets = DU._quest_mob_targets(cq)
    assert 100268 in targets and 100246 not in targets, targets
    s = DU.mob_spec_for(cq, UID)
    assert len(s["roles"]) == 6, s
    print("S5b OK：手配 100268 排除 / 每日 100246 仍 6 只")

    # S6 Boss 级（cls>=2）不复制
    DU.FLOOR_MOBS = {"F1": {UID: dict(INFO, cls=2)}, "F2": dict(INFO)}
    s = spec(5070)
    assert len(s["roles"]) == 1, s
    DU.FLOOR_MOBS = {"F1": {UID: dict(INFO)}, "F2": {UID: dict(INFO)}}
    print("S6 OK：Boss 级（cls=2）-> 1 只")

    # S7 非探索地（考试场 51）不复制
    s = spec(51)
    assert len(s["roles"]) == 1, s
    print("S7 OK：非探索地 section 51 -> 1 只")
finally:
    DU.floors_of = _orig_floors
    DU.FLOOR_MOBS = _orig_mobs
    DU._quest_mob_targets = _orig_targets

print("ALL OK")
