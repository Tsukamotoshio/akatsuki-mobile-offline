# -*- coding: utf-8 -*-
import io, random, sys
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
import equip_affix as EA
import items as IT

class FakeConn:
    def __init__(self):
        self.state = {"items": {}, "item_slot_next": 1}
        self.addr = ""
        self.pushes = []
    def push(self, *a, **k):
        self.pushes.append((a, k))

def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    assert cond, name

# 1) 词条数量/去重/套装范围
rng = random.Random(1)
for _ in range(30):
    rolled = EA.roll_affixes(705001, rng)
    a = rolled["attrs"]
    n = len(a) + len(rolled["traits"])
    chk(1 <= n <= 3, "T1 所有品质随机 1-3 词条")
    ids = [int(v["id"]) for v in a.values()]
    chk(len(ids) == len(set(ids)), "T1 同件不重复属性")
    chk(all(1 <= int(v["value_type"]) <= 2 for v in a.values()), "T1 value_type")
    sid = EA._new_set_id(rng)
    chk(1 <= sid <= 4, "T1 套装 id 1..4")

# 2) 新装备自动滚词条 + 套装
c = FakeConn()
IT.grant(c, 410000, 1, push=False)
rec = next(iter(c.state["items"].values()))
chk("eq_extra_attr" in rec["attr"], "T2 新装备带词条")
chk(int(rec["attr"]["eq_set_id"]) in (1, 2, 3, 4), "T2 新装备带套装标签")
chk(rec["attr"].get("eq_set_text", "").startswith("セット："), "T2 套装名文本")
chk(rec["attr"].get("eq_affix0") not in (None, ""), "T2 改造页词条文本")
chk(rec["attr"].get("eq_set_name"), "T2 改造页套装名")

# 3) 已带词条的旧装备不重滚
attr = {"eq_extra_attr": {"attrs": {"0": {"id": 6, "value_type": 2, "value": 9}}},
        "eq_set_id": 2}
c2 = FakeConn()
IT.grant(c2, 410000, 1, attr=attr, push=False)
r2 = next(iter(c2.state["items"].values()))
chk(r2["attr"]["eq_extra_attr"]["attrs"]["0"]["value"] == 9, "T3 旧词条原样保留")

# 4) 2/3 件套注入
def item(sid):
    return {"iid": 410000, "attrs": {"eq_set_id": sid,
            "eq_extra_attr": {"attrs": {}}}}
eij = {"1": item(1), "2": item(1), "3": item(2)}
EA.inject_set_bonus(eij)
attrs = eij["1"]["attrs"]
chk("100" in attrs["eq_extra_attr"]["attrs"], "T4 2件套属性注入")
chk("2/3" in attrs["eq_set_text"], "T4 2件套文本")

eij2 = {"1": item(1), "2": item(1), "3": item(1)}
EA.inject_set_bonus(eij2)
attrs2 = eij2["1"]["attrs"]
chk("3/3" in attrs2["eq_set_text"], "T5 3件套文本")
chk(len(attrs2["eq_extra_attr"]["attrs"]) >= 3, "T5 3件套属性条数")

# 6) 旧档补标签
c3 = FakeConn()
c3.state["items"]["410000"] = {"a": 1, "slot": 1, "bp": 4, "iid": 410000, "attr": {}}
chk(EA.heal_set_tags(c3) == 1, "T6 旧装备补标签计数")
chk("eq_set_id" in c3.state["items"]["410000"]["attr"], "T6 旧装备有套装标签")

# 7) 词条文本用 2026-10-29 用户定案的新名字
a7 = {"eq_extra_attr": {"attrs": {
    "0": {"id": 19, "value_type": 1, "value": 4},
    "1": {"id": 21, "value_type": 1, "value": 6},
    "2": {"id": 24, "value_type": 2, "value": 5},
}}}
EA.refresh_texts(a7)
chk(a7["eq_affix0"] == "クリティカル率+4%", "T7 会心→クリティカル率")
chk(a7["eq_affix1"] == "クリティカルダメージ+6%",
    "T7 会心ダメ→クリティカルダメージ")
chk(a7["eq_affix2"] == "ダメージ+5%", "T7 与ダメ→ダメージ")

# 8) 特殊词条：显示/槽位/重滚/战斗加成
a8 = {"eq_extra_attr": {"attrs": {"0": {"id": 6, "value_type": 2, "value": 3}}},
      "eq_traits": {"1": "burn_blade"}}
EA.refresh_texts(a8)
chk(a8["eq_affix0"] == "STR+3%", "T8 属性词条文本")
chk(a8["eq_affix1"].startswith("【灼熱の刃】"), "T8 特殊词条文本")
chk(a8["eq_affix2"] == "无词条", "T8 空槽文本")
chk(EA.has_slot(a8, 0) and EA.has_slot(a8, 1)
    and not EA.has_slot(a8, 2), "T8 槽位存在判定")
rng8 = random.Random(5)
EA.reroll_slot(410000, a8, 0, rng8)
chk(EA.has_slot(a8, 0), "T8 重滚后槽0仍存在")
chk(EA.has_slot(a8, 1), "T8 重滚槽0不影响槽1特殊词条")

b8 = EA.trait_bonus(["crit_blade", "crit_boost", "burn_blade",
                     "burn_spread", "burn_detonate", "burn_ember",
                     "crit_chain", "crit_exec"])
chk(b8["crit_rate"] == 8 and b8["crit_dmg"] == 20, "T8 会心加成")
chk(b8["burn_chance"] == 25 and b8["burn_spread"]
    and b8["burn_detonate"] and b8["burn_ember"], "T8 灼熱加成")
chk(b8["crit_chain"] and b8["crit_exec"], "T8 会心触发")

# 9) 角色穿着装备的特殊词条汇总
c9 = FakeConn()
c9.state["equip_items"] = {"role-local-62112": {
    "1": {"iid": 410000, "attr": {"eq_traits": {"0": "burn_blade"}}},
    "2": {"iid": 420000, "attr": {"eq_traits": {"1": "crit_chain"}}},
}}
keys9 = EA.role_traits(c9, 62112)
chk("burn_blade" in keys9 and "crit_chain" in keys9, "T9 role_traits 汇总")
print("ALL OK — 词条/套装")
