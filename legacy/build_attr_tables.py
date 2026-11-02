# -*- coding: utf-8 -*-
"""导出角色属性重建 + AT 奖励所需的设计表 → role_attrs.json。

为什么需要：客户端战斗单位的属性（尤其是 **Spd**）不是服务器随便给的——
PlayerBattle 用 `RoleData.SetBaseRole/SetRoleGrow/SetRoleFormula` 自己算
（装备/石英/衣装/潜在力全算进去），AT 时间轴的 delay = floor(tarry*100/Spd)。
服务器要和客户端算得一模一样，否则 226 的 SyncTimeline 永远对不上 →
客户端每回合 Restart 时间轴，预览和实际出手顺序打架（2026-10-17 用户报）。

role_attrs.json 字段（尽量紧凑，全部用 int/数组）：
  roles     {rid: [levelGroup, rarity, avatarBonus, avatarId, weapon, armor,
                   masterWeapon, masterArmor,
                   hp, hpr, ep, str, strr, def, defr, ats, atsr, adf, adfr,
                   spd, spdr, dex, dexr, agl, aglr, mov, rng]}
  eq_ids    所有 equipment 行 id（HasRow 判定用）
  equipment {eqid: [mainType, subType, attrs, valueTypes, initValue, growValue]}
  items     {itemid: [class, param1, enhancedItem, delay]}
  quartz    {quartzid: [attrIds, valueTypes, attrValues, attrGrowValues]}
  attr_up   {rowid: [attrs, valueTypes, initValue, growValue]}
  bonus     {attr_id: indicate_value}       （role_attribute_bonus_rule）
  enhanced  {enhanced_item_id: levelGroup}
  skills    {skillid: [delay, spell_delay]}
  at_bonus  {id: [case, icon, num]}
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from peek_quest import table

HERE = os.path.dirname(os.path.abspath(__file__))

ROLE_FIELDS = (
    "_levelGroup", "_rarity", "_avatarBonus", "_avatarId", "_weapon", "_armor",
    "_masterWeapon", "_masterArmor",
    "_hp", "_hpr", "_ep", "_str", "_strr", "_def", "_defr",
    "_ats", "_atsr", "_adf", "_adfr", "_spd", "_spdr",
    "_dex", "_dexr", "_agl", "_aglr", "_mov", "_rng",
)


def _ints(v):
    return [int(x or 0) for x in (v or [])]


def _floats(v):
    return [float(x or 0) for x in (v or [])]


def _row_to_list(row, fields):
    out = []
    for f in fields:
        v = row.get(f)
        if f in ("_hp", "_hpr", "_str", "_strr", "_def", "_defr",
                 "_ats", "_atsr", "_adf", "_adfr", "_spd", "_spdr",
                 "_dex", "_dexr", "_agl", "_aglr"):
            out.append(round(float(v or 0), 6))
        else:
            out.append(int(v or 0))
    return out


def main():
    _, RO = table("role")
    roles = {}
    for rid in RO:
        roles[str(int(rid))] = _row_to_list(RO[rid], ROLE_FIELDS)

    _, LV = table("level")
    levels = {str(int(x)): int(LV[x].get("_lvMin") or 1) for x in LV}

    _, EQ = table("equipment")
    equipment = {}
    eq_ids = []
    for eid in EQ:
        r = EQ[eid]
        eq_ids.append(int(eid))
        attrs = _ints(r.get("_attrs"))
        if not any(attrs):
            continue
        equipment[str(int(eid))] = [int(r.get("_mainType") or 0),
                                    int(r.get("_subType") or 0),
                                    attrs, _ints(r.get("_valueTypes")),
                                    _ints(r.get("_initValue")),
                                    _floats(r.get("_growValue"))]

    _, IT = table("item")
    items = {}
    for iid in IT:
        r = IT[iid]
        items[str(int(iid))] = [int(r.get("_class") or 0),
                                int(r.get("_param1") or 0),
                                int(r.get("_enhancedItem") or 0),
                                int(r.get("_delay") or 0)]

    _, QZ = table("quartz")
    quartz = {}
    for qid in QZ:
        r = QZ[qid]
        quartz[str(int(qid))] = [_ints(r.get("_attrIds")),
                                 _ints(r.get("_attrValueTypes")),
                                 _ints(r.get("_attrValues")),
                                 _floats(r.get("_attrGrowValues"))]

    _, AU = table("attribute_up")
    attr_up = {}
    for aid in AU:
        r = AU[aid]
        attr_up[str(int(aid))] = [_ints(r.get("_attrs")),
                                  _ints(r.get("_valueTypes")),
                                  _ints(r.get("_initValue")),
                                  _floats(r.get("_growValue"))]

    _, BR = table("role_attribute_bonus_rule")
    bonus = {str(int(BR[x].get("_attr_id") or 0)):
             int(BR[x].get("_indicate_value") or 0) for x in BR
             if int(BR[x].get("_attr_id") or 0) > 0}

    _, EN = table("enhanced_item")
    enhanced = {str(int(x)): int(EN[x].get("_levelGroup") or 0) for x in EN}

    _, SK = table("skill")
    skills = {}
    for sid in SK:
        r = SK[sid]
        skills[str(int(sid))] = [round(float(r.get("_delay") or 0), 4),
                                 round(float(r.get("_spellDelay") or 0), 4)]

    _, AB = table("at_bonus")
    at_bonus = {str(int(x)): [int(AB[x].get("_case") or 0),
                              int(AB[x].get("_icon") or 0),
                              int(AB[x].get("_num") or 0)] for x in AB}

    out = {
        "roles": roles,
        "levels": levels,
        "eq_ids": eq_ids,
        "equipment": equipment,
        "items": items,
        "quartz": quartz,
        "attr_up": attr_up,
        "bonus": bonus,
        "enhanced": enhanced,
        "skills": skills,
        "at_bonus": at_bonus,
    }
    p = os.path.join(HERE, "role_attrs.json")
    with io.open(p, "w", encoding="utf-8") as f:
        f.write(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    print(p)
    print("size", os.path.getsize(p))
    for k, v in out.items():
        print(" ", k, len(v))


if __name__ == "__main__":
    main()
