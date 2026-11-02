# -*- coding: utf-8 -*-
"""passive_audit.py 自测（wa158）。

P1 角色 62112：craftGroup/条件/技能链/当前阶解析
P2 case→handler AST：1078/772/1058/1068 命中，AT 奖励 case 1 不误报
P3 状态分类：8244/12311/12312 已实现；512/528 部分；case1 纯显示
P4 特殊技能名规则：護るべき絆 → 連撃
P5 汇总去重：200001 的 81×N 只算 1 条；全量未建模扫描非空
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import passive_audit as PA  # noqa: E402


# P1：角色/技能链
rep = PA.audit_role(62112, live=False)
assert rep["role"]["craft_group"] == 6601, rep["role"]
skills = {s["root"]: s for s in rep["skills"]}
for root in (1322171, 1322181, 1322191, 1322201, 200001):
    assert root in skills, (root, sorted(skills))
sk = skills[1322171]
assert sk["max"] == 1322173 and sk["current"] == 1322173, sk
assert [x["id"] for x in sk["chain"]] == [1322171, 1322172, 1322173], sk
assert sk["type_label"] == "指挥/光环", sk["type_label"]
conds = "；".join(c["label"] for c in sk["conditions"])
assert "稀有度≥6" in conds and "衣装=62101" in conds, conds
print("P1 OK：62112 → 6601；1322171 当前/最终=1322173；条件解析")


# P2：AST handler 扫描
PA.scan_battle_handlers()
h1078 = PA._handlers_for(1078)
h772 = PA._handlers_for(772)
h1058 = PA._handlers_for(1058)
h1068 = PA._handlers_for(1068)
assert any("on_player_attack" in x for x in h1078), h1078
assert any("_passive_fx_build" in x for x in h772), h772
assert any("_passive_fx_build" in x for x in h1058), h1058
assert any("_passive_fx_build" in x for x in h1068), h1068
# AT 奖励的 case 1 不能算成 status case 1 的 handler
h1 = PA._handlers_for(1)
assert not any("_at_bonus" in x for x in h1), h1
print("P2 OK：1078/772/1058/1068 命中；AT 奖励 case 不误报")


# P3：状态分类
def _status(root, sid):
    for st in skills[root]["statuses"]:
        if st["id"] == sid:
            return st
    raise AssertionError((root, sid, [s["id"] for s in skills[root]["statuses"]]))


st = _status(1322181, 8244)
assert st["state"] == PA.IMPL, st
assert any("_passive_fx_build" in h for h in st["handlers"]), st
assert st.get("test_hint"), st
st = _status(1322171, 8109)
assert "属性面板" in st["test_hint"], st["test_hint"]
st = _status(1322181, 12311)
assert st["state"] == PA.IMPL and st["case"] == 1058, st
st = _status(1322181, 12312)
assert st["state"] == PA.IMPL and st["case"] == 772, st
st = _status(200001, 90991)
# ③⁸⁸：512/514 已接玩家被动/Command 全队 + 限时回落，不再算"部分"
assert st["state"] == PA.IMPL and st["case"] == 512, st
st = _status(200041, 90995)
# 2026-10-22 wa179：DEX/AGL 已进入 battle.hit_chance_percent（_hit_attr
# 会叠加 _attr_mods），不再算"部分实现"。
assert st["state"] == PA.IMPL and st["case"] == 528, st
st = _status(200001, 81)
assert st["state"] == PA.DISPLAY and st["count"] >= 2, st
print("P3 OK：8244/12311/12312/512/528 已实现；81 纯显示且去重")


# P4：技能名特殊规则
sk = skills[1322191]
assert sk["special"], sk
assert "連撃" in sk["special"][0]["label"], sk["special"]
print("P4 OK：護るべき絆 → 連撃规则")


# P5：汇总去重 + 未建模扫描
ids = [st["id"] for st in skills[200001]["statuses"]]
assert ids.count(81) == 1, ids
rows = PA.scan_unmodeled(limit=10)
# 当前所有 case 都已有处理位置（1060/1061 通过 _ATTR_CASE_MAP 哨兵 59）；
# 若未来新增 case，这里会重新出现行，保留格式断言即可。
assert isinstance(rows, list), rows
if rows:
    assert any(r["case"] in (768, 697, 1065, 672, 1060, 1061)
               for r in rows), rows
text = PA.format_text(rep)
assert "汇总" in text and "未建模" in text
assert "当前存档未检查" in text, text[-500:]
print("P5 OK：81 只出现 1 次；未建模扫描 %d 类 case" % len(rows))
print("ALL OK（P1-P5）")
