"""羁绊的规则（services/kizuna.py）：成员位数、谁能当成员、战力分、生效的羁绊。手写的小表。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services import kizuna as K                             # noqa: E402


class Design:
    tables = {
        "role": {i: {"_id": i, "_roleGroup": g, "_rarity": r, "_nonRegular": n} for i, g, r, n in (
            (105, 101, 5, False), (106, 101, 6, False), (205, 201, 5, False), (206, 201, 6, False), (305, 301, 5, False),
            (405, 401, 5, True), (502, 501, 2, False))},
        "kizuna_unlock": {1: {"_roleRarity": 5, "_unlockCount": 2}, 2: {"_roleRarity": 2, "_unlockCount": 1}},
        "kizuna_group": {7: {"_roleGroupID": 101, "_kizunaIDs": [11, 12, 99, 0]}},
        "kizuna": {11: {"_roleGroup": [101, 201, 0], "_skillId": 9011}, 12: {"_roleGroup": [101, 201, 301], "_skillId": 9012}},
    }

    def table(self, name):
        return self.tables[name]

    def row(self, name, rid):
        return self.tables[name].get(rid)


D = Design()


def unit(uid, rid, **more):
    return dict({"uid": uid, "id": rid}, **more)


def test_slots_come_from_the_owner_rarity():
    assert K.slots(D, 5) == 2 and K.slots(D, 2) == 1 and K.slots(D, 9) == 0 and K.slots(D, 3) == 0


def test_score_formula():
    assert K.score({"hp": 1000, "str": 100, "ats": 50, "def": 80, "adf": 60, "spd": 33}) == (4000 + 1000 + 500 + 400 + 300) * 33 // 200
    assert K.score({"hp": 1, "str": 0, "ats": 0, "def": 0, "adf": 1, "spd": 40}) == 1          # 9 × 40 ÷ 200 = 1.8 → 1


def test_who_may_be_a_member():
    owner = unit("a", 105)
    ok = lambda *ms: K.check_members(D, owner, list(ms))
    assert ok() == (K.OK, None) and ok(unit("b", 205), unit("c", 305)) == (K.OK, None)
    assert ok(unit("b", 205, owner="a")) == (K.OK, None)                                        # 本来就挂在自己身上
    assert ok(unit("b", 205, owner="")) == (K.OK, None)
    assert K.check_members(D, unit("x", 999), []) == (K.UNKNOWN, "x")
    assert K.check_members(D, unit("n", 405), []) == (K.NON_REGULAR, "n")                       # 主角色自己的资格
    assert K.check_members(D, unit("a", 105, owner="z"), [unit("b", 205)]) == (K.TAKEN, "a")
    assert ok(unit("a", 105)) == (K.SELF, "a") and ok(unit("b", 106)) == (K.SAME_GROUP, "b")
    assert ok(unit("b", 205, in_team=True)) == (K.IN_TEAM, "b") and ok(unit("b", 405)) == (K.NON_REGULAR, "b")
    assert ok(unit("b", 205, members=["z"])) == (K.HAS_MEMBERS, "b") and ok(unit("b", 205, owner="z")) == (K.TAKEN, "b")
    assert ok(unit("b", 205), unit("c", 206)) == (K.DUPLICATE, "c") and ok(unit("b", 999)) == (K.UNKNOWN, "b")
    assert ok(unit("b", 205), unit("c", 305), unit("d", 502)) == (K.FULL, None)
    assert K.check_members(D, unit("s", 502), [unit("b", 205)]) == (K.OK, None)
    assert K.check_members(D, unit("s", 502), [unit("b", 205), unit("c", 305)]) == (K.FULL, None)


def test_active_kizuna_needs_every_listed_group():
    assert K.active(D, 105, []) == [] and K.active(D, 105, [205]) == [(11, 9011)]
    assert K.active(D, 106, [305, 206]) == [(11, 9011), (12, 9012)]
    assert K.active(D, 205, [105]) == []                                                       # 角色组 201 没有列羁绊
