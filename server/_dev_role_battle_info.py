# -*- coding: utf-8 -*-
"""离线导出 servers/role_battle_info.json：
    {role_id: {"atk": 普攻id, "scraft": S技id(可0), "skills": 预载技能,
               "counter": 反击id, "spd": 速度, "hp": 基础hp, "group": craftGroup}}

⚠️ 2026-10-22（用户报"敌方抢S卡住"）：S技必须取自 role 的
`_skill1.._skill6`——客户端 `BattleResUtil.OrderMobs` 只预载
`CommonAtk / Counter / DeadAct / row.skills(= _skill1.._skill6)`，
craft_learning 组里的技能（如 15103 的 124661）**根本不会预载**，
演到抢S时 `GetSkillDirector` 返回 null → 卡死。旧版本按 craft_group
猜 S技，已废弃。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peek_quest as P

HERE = os.path.dirname(os.path.abspath(__file__))
txt = json.load(open(os.path.join(HERE, "text_full.json"), encoding="utf-8"))


def tn(v):
    return txt.get(str(v or ""), "")


_, RO = P.table("role")
_, SK = P.table("skill")
_, RM = P.table("role_model_info")
_, CL = P.table("craft_learning")

# craft_learning: _group -> [skill...]（仅作 group 输出/道具调查用，
# ⚠️ 不能拿它猜 S技：客户端 OrderMobs 不预载 craft_learning 技能）
group_skills = {}
for k, row in CL.items():
    g = int(row.get("_group") or 0)
    s = int(row.get("_skill") or 0)
    if g and s:
        group_skills.setdefault(g, []).append(s)

# 角色自身预载技能 = role._skill1.._skill6（客户端 row.skills 同源）
def role_skills(r):
    out = []
    for n in (1, 2, 3, 4, 5, 6):
        s = int(r.get("_skill%d" % n) or 0)
        if s and s not in out:
            out.append(s)
    return out


def pick_scraft(skills):
    for s in skills:
        if int((SK.get(s) or {}).get("_subType") or 0) == 1:
            return s
    return 0


info = {}
scraft_roles = []
for k, r in RO.items():
    g = int(r.get("_craftGroup") or 0)
    ss = role_skills(r)
    sc = pick_scraft(ss)
    info[str(k)] = {
        "atk": int(r.get("_commonAtk") or 0),
        "scraft": sc,
        "skills": ss,
        "counter": int(r.get("_counter") or 0),
        "spd": round(float(r.get("_spd") or 0), 2),
        "hp": round(float(r.get("_hp") or 0), 1),
        "group": g,
    }
    if sc:
        scraft_roles.append((int(k), tn((SK.get(sc) or {}).get("_name")), g))

out = os.path.join(HERE, "role_battle_info.json")
with open(out, "w", encoding="utf-8") as f:
    json.dump(info, f, ensure_ascii=False, separators=(",", ":"))
print("写出", out, "共", len(info), "行；有S技的角色", len(scraft_roles), "个")

# 分组打印：按 S技名聚合，多角色（等级变体）合并
from collections import defaultdict
by_sc = defaultdict(list)
for rid, scname, g in scraft_roles:
    by_sc[scname].append(rid)
for scname, rids in sorted(by_sc.items(), key=lambda x: x[1][0]):
    # 名字：取一个角色的 modelInfo 名字
    r0 = RO.get(rids[0]) or {}
    mi = RM.get(int(r0.get("_modelInfo") or 0)) or {}
    who = tn(mi.get("_name")) or "?"
    print("S技 «%s» | 角色%s… 共%d个 | modelInfo=%s" %
          (scname, rids[:6], len(rids), who))

# 也查一下 レン(2401) 的 craft_learning 组内容佐证
print()
print("craft_learning 组 2401 的技能:", sorted(group_skills.get(2401) or []))
