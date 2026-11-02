# -*- coding: utf-8 -*-
"""一次性：EP 体系数据 → servers/role_ep.json + servers/skill_cost.json。

客户端 EP 模型（反编译实锤）：
    * RoleData.SetRoleFormula（L342895）：
        BaseMaxEp = row.Ep（设计 role 表 _ep，不随等级缩放）
        MaxEp += Σ_{i=1..6} OrbmentUtil.GetSlotEp(row.Orbment, i, orbment[i])
        Ep = MaxEp          ← 每次重建角色公式都回满
    * GetSlotEp(rank)（L336147）= rank≥1 时 unlockEp + Σ_{k=1..rank-1} upgradeEp[k]
      （数据在 orbment_defaults.json 的 unlock_eps / upgrade_eps）
    * アーツ EP 消耗（ComputeCost L88151）= floor(_cost × EpCostRate[element]/100)，
      EpCostRate 默认全属性 100（L338814 默认属性表）→ **消耗 = skill._cost**。
    * 客户端没有任何本地扣 EP 的代码（Ep 写点只有 SetRoleFormula 回满与
      RoleUpdate.SetToRoleData）——**原版 EP 账本的主人就是服务器**：
      施法后服务器在 role_update 里下发绝对值 ep。

产物：
    role_ep.json    {role_id: 设计 _ep}
    skill_cost.json {skill_id: {"cost": _cost_battle, "expend": _expend,
                                "element": _element, "dungeon": _cost_dungeon}}
      ⚠️ 战斗 cost 列名是 **_cost_battle**（设计表没有通用 cost 列；
         SkillInfo 初始化 `Cost = data.CostBattle` L88062 实锤）。
      EnExpend：0=None 1=CP 2=EP 3=HP。
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import peek_quest as P

HERE = os.path.dirname(os.path.abspath(__file__))

_, roles = P.table("role")
_, skills = P.table("skill")
assert roles and skills, "design 表读取失败"

role_ep = {}
for k, r in roles.items():
    try:
        role_ep[str(int(k))] = int(r.get("_ep") or 0)
    except (TypeError, ValueError):
        pass

skill_cost = {}
for k, r in skills.items():
    try:
        cb = int(r.get("_costBattle") or 0)
        cd = int(r.get("_costDungeon") or 0)
        if cb <= 0 and cd <= 0:
            continue
        skill_cost[str(int(k))] = {
            "cost": cb,
            "dungeon": cd,
            "expend": int(r.get("_expend") or 0),
            "element": int(r.get("_element") or 0),
            # EnCostType：0=Value（固定值）1=NowValuePercent（当前值%）
            # 2=MaxValuePercent（最大值%）。S技(1322162) 是 1/100 =
            # 消耗**当前全部 CP**（用户实机 154→0 的根因）。
            "cost_type": int(r.get("_costType") or 0),
            # EnSubType：1=SCraft（S技）/2=Craft（战技）。微笑/連撃的
            # 「通常攻撃・攻撃クラフト・アーツ」条件要排除 S技。
            "sub_type": int(r.get("_subType") or 0),
        }
    except (TypeError, ValueError):
        pass

json.dump(role_ep, open(os.path.join(HERE, "role_ep.json"), "w", encoding="utf-8"),
          ensure_ascii=False)
json.dump(skill_cost, open(os.path.join(HERE, "skill_cost.json"), "w", encoding="utf-8"),
          ensure_ascii=False)

print("role_ep.json:", len(role_ep), "行; 201 =", role_ep.get("201"), " 302 =", role_ep.get("302"))
print("skill_cost.json:", len(skill_cost), "行（cost>0 或 dungeon>0）")
import collections
c = collections.Counter(v["expend"] for v in skill_cost.values())
print("expend 分布(0=None 1=CP 2=EP 3=HP):", dict(c))
for sid in ("40001", "8012", "8013", "120011", "120031", "120111"):
    print("  skill %s = %s" % (sid, skill_cost.get(sid)))
ep_costs = sorted({v["cost"] for v in skill_cost.values()
                   if v["expend"] == 2 and v["cost"] > 0})
print("EP 系技能 cost 取值:", ep_costs[:30])
