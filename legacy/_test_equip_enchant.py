# -*- coding: utf-8 -*-
import io, sys, random
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
import equip as EQ
import equip_affix as EA


class C:
    def __init__(self):
        self.state = {"items": {}, "item_slot_next": 1,
                      "currencies": {"16": [1000000, 0]}}
        self.addr = ""
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    assert cond, name


def make(charges=2, lv=0):
    c = C()
    c.state["items"]["410000"] = {
        "a": 1, "slot": 10, "bp": 4,
        "attr": {
            "eq_extra_attr": {"attrs": {
                "0": {"id": 6, "value_type": 2, "value": 3},
                "1": {"id": 24, "value_type": 2, "value": 4},
                "2": {"id": 10, "value_type": 1, "value": 2},
            }},
            "eq_set_id": 2,
            "eq_set_text": "セット：蒼穹の賢者",
            "eq_set_name": "蒼穹の賢者",
            "eq_affix0": "STR+3%",
            "eq_affix1": "ダメージ+4%",
            "eq_affix2": "SPD+2",
            "enhancement": {"level": {"id": 1002, "lv": lv, "xp": 0},
                            "equipped_times": -1,
                            "max_equipped_times": -1},
        },
    }
    c.state["items"]["96"] = {"a": charges, "slot": 11, "bp": 5}
    return c


def attr_of(c):
    return c.state["items"]["410000"]["attr"]


def affix_ids(a):
    attrs = a["eq_extra_attr"]["attrs"]
    return [attrs[k]["id"] for k in sorted(attrs, key=int)]


# E1: slot1-3 只重滚对应词条，slot4 只重滚套装；费用统一 30000、扣 1 个 96
for slot in (1, 2, 3, 4):
    c = make()
    before = attr_of(c)
    before_ids = affix_ids(before)
    before_extra = dict(before["eq_extra_attr"]["attrs"])
    before_set = before["eq_set_id"]
    EQ._recreate(c, [[99], [0, 1, 20 + slot]], [[1]], [], [["", "item-10"]])
    a = attr_of(c)
    chk(a["enhancement"]["level"]["lv"] == 0, "E1.%s 强化等级保留" % slot)
    chk(a["eq_set_text"], "E1.%s 套装文本存在" % slot)
    chk(c.state["items"]["96"]["a"] == 1, "E1.%s 消耗 1 个安定剂" % slot)
    chk(c.state["currencies"]["16"][0] == 1000000 - 30000,
        "E1.%s 米拉固定扣除" % slot)
    if slot == 4:
        chk(affix_ids(a) == before_ids, "E1.4 套装重滚不动词条")
        chk(a["eq_set_name"] in [EA.set_name(i) for i in EA.SETS],
            "E1.4 套装名称有效")
    else:
        # 非目标槽位原样保留
        new_extra = a["eq_extra_attr"]["attrs"]
        for k, v in before_extra.items():
            if int(k) != slot - 1:
                chk(new_extra.get(k) == v, "E1.%s 槽%s 不变" % (slot, k))
        chk(a.get("eq_affix%d" % (slot - 1)),
            "E1.%s 刷新显示文本" % slot)

# E2: 所有稀有度随机 1-3 条
counts = {}
for rar in (1, 2, 3, 4, 5, 6):
    iids = [i for i, r in EA.__dict__.items() if False]
    # 直接按稀有度找一个装备 id
    import json
    T = json.load(io.open("equipment_tables.json", encoding="utf-8"))
    iid = next(int(r["ei"]) for r in T["items"].values()
               if int(r.get("rar") or 0) == rar and int(r.get("cls") or 0) == 12)
    rng = random.Random(11)
    got = set()
    for _ in range(300):
        out = EA.roll_affixes(iid, rng)
        got.add(len(out["attrs"]) + len(out["traits"]))
    counts[rar] = got
    chk(got and min(got) >= 1 and max(got) <= 3,
        "E2 稀有度%s 词条 1-3 条" % rar)

# E3: 缺 item96 → 拒绝且不扣米拉/不动装备
c = make(charges=0)
before = affix_ids(attr_of(c))
EQ._recreate(c, [[99], [0, 1, 21]], [[1]], [], [["", "item-10"]])
chk(affix_ids(attr_of(c)) == before, "E3 缺安定剂不重滚")
chk(c.state["currencies"]["16"][0] == 1000000, "E3 缺安定剂不扣米拉")

# E4: 数值档位（STR% id=6：rank1 基础 3 / rank4 基础 6）
vals = {}
for rank in (1, 4):
    got = set()
    rng = random.Random(7)
    for _ in range(3000):
        a = EA.roll_affixes(410000, rng, tier_override=rank)["attrs"]
        for v in a.values():
            if int(v["id"]) == 6:
                got.add(int(v["value"]))
    vals[rank] = got
chk(vals[1] and max(vals[1]) <= 3, "E4 rank1 STR% 数值上限")
chk(vals[4] and min(vals[4]) >= 5, "E4 rank4 STR% 数值下限")

# E5: 成功回包必须是 [0, 0, itemId]
c = make()
EQ._recreate(c, [[99], [0, 1, 22]], [[1]], [], [["", "item-10"]])
u32 = c.pushes[-1][1]
chk(u32 == [[100], [0, 0, 410000]], "E5 回包 intargs=[0,0,itemId]")

# E6: 空槽位（无词条）不能改造，且不扣任何费用
c = make()
a = attr_of(c)
a["eq_extra_attr"]["attrs"] = {"0": {"id": 6, "value_type": 2, "value": 3}}
EA.refresh_texts(a)
EQ._recreate(c, [[99], [0, 1, 22]], [[1]], [], [["", "item-10"]])
chk(len(attr_of(c)["eq_extra_attr"]["attrs"]) == 1, "E6 1 词条装备不能改造第2槽")
chk(c.state["items"]["96"]["a"] == 2, "E6 拒绝时不扣安定剂")
chk(c.state["currencies"]["16"][0] == 1000000, "E6 拒绝时不扣米拉")
chk(attr_of(c)["eq_affix1"] == "无词条", "E6 空槽文本保持无词条")

# E6b: 2 词条装备可以改造第2槽，但不能改造第3槽
c = make()
a = attr_of(c)
a["eq_extra_attr"]["attrs"] = {
    "0": {"id": 6, "value_type": 2, "value": 3},
    "1": {"id": 24, "value_type": 2, "value": 4},
}
EA.refresh_texts(a)
EQ._recreate(c, [[99], [0, 1, 23]], [[1]], [], [["", "item-10"]])
chk(len(attr_of(c)["eq_extra_attr"]["attrs"]) == 2, "E6b 2 词条装备不能改造第3槽")
chk(c.state["items"]["96"]["a"] == 2, "E6b 拒绝时不扣安定剂")

print("ALL OK — 装备改造（槽位重滚词条/套装）")
