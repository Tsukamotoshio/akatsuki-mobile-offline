"""奖励组解析：确定内容全给、每个池都抽 amount 次、嵌套池、空壳 giftbox 让给 itemdrop。"""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.rewards import Rewards                        # noqa: E402


def pad(n, *cols):
    return [list(c) + [0] * (n - len(c)) for c in cols]


def gift(*slots):
    t, p, a = pad(25, *zip(*slots)) if slots else pad(25, (), (), ())
    return {"_typeData": t, "_pidData": p, "_amountData": a}


def drop(*slots):
    t, i, a = pad(30, *zip(*slots)) if slots else pad(30, (), (), ())
    return {"_type": t, "_item": i, "_amount": a}


GIFT = {
    10: gift((1, 16, 500), (2, 300, 2), (4, 20, 3), (4, 21, 1)),       # 米拉 + 物品 + 两个池
    11: gift((4, 23, 2)),                                             # 只有一个空池
    70001: gift(),                                                    # 空壳
}
DROP = {
    20: drop((1, 32, 100)),                                           # 单格池：抽 3 次 = 300
    21: drop((4, 22, 1)),                                             # 嵌套
    22: drop((2, 400, 1), (2, 401, 1)),
    23: drop(),
    11: drop((2, 600, 1)),
    70001: drop((2, 500, 4)),
}


def rewards(seed):
    return Rewards(GIFT, DROP, random.Random(seed))


def test_giftbox_gives_fixed_items_and_rolls_every_pool():
    out = rewards(1).resolve(10)
    assert out["currency"] == {16: 500, 32: 300} and out["items"].get(300) == 2
    assert sum(n for i, n in out["items"].items() if i in (400, 401)) == 1


def test_empty_giftbox_falls_back_to_itemdrop_and_unknown_is_none():
    r = rewards(1)
    assert r.resolve(70001) == {"currency": {}, "items": {500: 4}, "roles": {}}
    assert r.resolve(70001, force=1) == {"currency": {}, "items": {}, "roles": {}}
    assert r.resolve(99999) is None


def test_roll_is_uniform_over_slots():
    r, seen = rewards(0), {400: 0, 401: 0}
    for _ in range(2000):
        out = {"currency": {}, "items": {}, "roles": {}}
        r.roll(22, out)
        for i in out["items"]:
            seen[i] += 1
    assert all(800 < n < 1200 for n in seen.values()), seen


def test_force_and_all_pools_empty():
    r = rewards(1)
    assert r.resolve(10, force=0) is None                         # 只查 itemdrop：没有 10 这一行
    assert r.resolve(11) == {"currency": {}, "items": {600: 1}, "roles": {}}     # 礼盒的池都是空的 → 用 itemdrop


def test_legacy_hollow_rows():
    """旧实现的表里有只带 _id 的空壳行、缺一两列的行，不能抛异常。"""
    r = Rewards({5007: {"_id": 5007}, 5008: {"_typeData": [2], "_id": 5008}},
                {100: {"_id": 100}, 101: {"_amount": [1], "_id": 101}, 5007: {"_type": [2], "_item": [9], "_amount": [1]}})
    assert r.roll(100, {"currency": {}, "items": {}, "roles": {}}) is None and r.resolve(101) is None
    assert r.resolve(5007) == {"currency": {}, "items": {9: 1}, "roles": {}}           # 空壳 giftbox → itemdrop
    assert r.resolve(5008) == {"currency": {}, "items": {}, "roles": {}}


def test_identify_container():
    r = rewards(1)
    assert r.identify({"_param1": 22, "_param2": 0})["items"] in ({400: 1}, {401: 1})     # itemdrop 型：抽一次
    out = r.identify({"_param1": 10, "_param2": 1})                                    # giftbox 型：照 open_giftbox
    assert out["currency"] == {16: 500, 32: 300}
    assert r.identify({"_param1": 99999, "_param2": 0}) is None                        # 池不存在：保留容器
