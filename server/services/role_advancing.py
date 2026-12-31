"""觉醒（PlayerRole.AdvanceRole）：满级的角色吃掉一批素材，按成功率换成下一个形态。普通觉醒 / 究極覺醒（特殊）两种。

计算在 services/role_growth（下一形态、成功率、费用行、要几个素材）；筛选素材照客户端 AdvancingRule（PC 源码，手游同名）：
  - 目标：满级、有下一形态、不在遠征。upgrade 行的条件 1（= 等级不低于 _param1）也要过（特殊觉醒行 30101 等的 _param1 是 30）。
  - 素材：个数正好是要求的数（满级时客户端按稀有度 / _specialCatalystNum 给）；不是目标自己、没上锁、不在编成 / 船上 / 遠征、
    role_consume_context 允许觉醒；普通觉醒：稀有度和目标一样、而且不是「究極覺醒素材」；特殊觉醒：是究極覺醒素材
    （在目标 _specialUpgradeRoles 里，或同角色组且双方 _specialUpgradeMaterialRank 都不是 0、目标的不小于素材的）。
  手游的 AdvanceRole 没有衣装強化那一档（PC 版的第 3 种），上行 u32 是 [是否用成功率道具, 普通 / 特殊]；成功率道具（upgrade._chance_item）
  表里全是 0，不做。
结算（成功失败都：素材消耗、扣费；校验没过就什么都不动；校验之后再出错是抛异常，调用方整份丢掉工作副本）：
  - 成功率 = min(100, upgrade 行 _chance + 加成)，加成 = 每个同角色组或 _catalyst 带标志 1 的素材的 _upgradeBonusChance 之和（彩虹咪西、同名角色
    加成 100，所以文本里说「成功率 100%」）。掷 1 – 100，不大于成功率就成功。
  - 成功：uid 不变、角色 id 换成下一形态（role_instances.transform），等级回新形态等级组的最低级（特殊觉醒且形态不变 = 回最高级），
    装备熟练度（按角色 id 记）并到新形态、同槽取大；运气加同角色组素材的；素材的潜在力转给它（同训练）；每个同名（同角色组）素材让战技 +1
    （2026-11-01 用户定，依据文本 4092 / 4048，同训练里的同名效果）。导力器、装备、锁定按 uid 记，跟着走；导力器 id 可能随形态变，记 _orbment_dirty。
  - 失败：什么都不变（素材、费用没了）。
上面「同名角色素材的战技 +1」按训练同一套（services/craft）。
衣装（文本 4092 / 4104，算法照客户端觉醒前的预览 CheckIsLevelLimitOrAvatarLimit）：究極覺醒吃掉同名角色，它有的每套衣装，目标没有的解锁，
  （没有记录的老角色当素材，只算它身上那套，不算同组共用的），有的强化值加上素材的强化值再加 1，不超过这套衣装的上限（_avatarLvMax）。每点强化值加多少能力是 attribute_up 表（services/battle/hero）。
"""
import random as _random

from . import airship as AS
from . import bag as B
from . import currency as CUR
from .kizuna_book import blocked as kizuna_blocked
from . import role_growth as G
from .craft import Crafts
from .orbment import cost_parts
from .role_data import RoleData, instances
from .role_instances import carry_over, consume, remember_groups, transform
from .role_manage import avatar_target
from .role_training import Failed, release_gear, unit
from .team import in_teams

COND_LEVEL = 1


def _special_material(design, target_row, row):
    if row["_id"] in {int(x) for x in str(target_row["_specialUpgradeRoles"]).split(",") if x.strip().isdigit()}:
        return True
    mine, theirs = target_row["_specialUpgradeMaterialRank"], row["_specialUpgradeMaterialRank"]
    return target_row["_roleGroup"] == row["_roleGroup"] and mine != 0 and theirs != 0 and mine >= theirs


def _costumes(design, row, mine, eaten):
    """吃掉几个同名角色之后的衣装 {换装 id: 强化值}。mine：目标现在的；eaten：每个素材的。"""
    out = dict(mine)
    for costumes in eaten:
        for a, n in costumes.items():
            top = design.row("role", avatar_target(design, row["_id"], int(a)))
            out[a] = max(out.get(a, 0), min(out.get(a, -1) + n + 1, top["_avatarLvMax"] if top else 0))
    return out


def advance(design, s, target_uid, material_uids, special, crafts, rng=_random, roll=None):
    """做一次觉醒。crafts：craft_data。校验不过抛 Failed。
    返回 {"ok", "special", "uid", "old_id", "id", "chance", "roll", "cost", "consumed", "crafts", "changes", "updates"}。"""
    by_uid = {uid: rid for _, uid, rid in instances(s)}
    if target_uid not in by_uid:
        raise Failed("目标角色不存在")
    if target_uid in AS.away(s):
        raise Failed("目标角色在遠征")
    if len(set(material_uids)) != len(material_uids) or target_uid in material_uids:
        raise Failed("素材重复或包含目标")
    builder = RoleData(design)
    old_rid = by_uid[target_uid]
    target = unit(design, builder, s, target_uid, old_rid)
    row = design.row("role", old_rid)
    materials = [unit(design, builder, s, u, by_uid[u]) for u in material_uids if u in by_uid]
    if len(materials) != len(material_uids):
        raise Failed("素材不存在")
    plan = G.advancing(design, target, materials, special)
    if plan is None:
        raise Failed("这个角色不能这样觉醒")
    if not plan["ready"]:
        raise Failed("目标没有满级")
    upgrade = design.row("upgrade", row["_specialUpgradeRequest" if special else "_upgradeRequest"])
    if upgrade["_condition1"] == COND_LEVEL and target["level"] < upgrade["_param1"]:
        raise Failed("等级不足 %d" % upgrade["_param1"])
    if len(materials) != plan["required"]:
        raise Failed("素材个数不对（要 %d 个）" % plan["required"])
    locked = set(s.get("role_locked") or [])
    teamed = in_teams(s) | AS.behaviors(s).keys()
    for m in materials:
        mrow = design.row("role", m["id"])
        if m["uid"] in locked:
            raise Failed("素材 %s 上了锁" % m["uid"])
        if m["uid"] in teamed:
            raise Failed("素材 %s 在编成 / 船上 / 遠征" % m["uid"])
        if kizuna_blocked(s, m["uid"]):
            raise Failed("素材 %s 有羁绊关系" % m["uid"])
        if not G.consumable(design, mrow, G.CONSUME_ADVANCE):
            raise Failed("素材 %s 不能用来觉醒" % m["uid"])
        is_special = _special_material(design, row, mrow)
        if special != is_special or (not special and mrow["_rarity"] != row["_rarity"]):
            raise Failed("素材 %s 不符合要求" % m["uid"])
    if not design.row("cost", plan["cost"]):
        raise Failed("费用行 %s 不存在" % plan["cost"])
    currencies, items = cost_parts(design.row("cost", plan["cost"]))
    equipped = B.equipped_slots(s.get("orbments"))
    if not CUR.can_pay(s, currencies) or any(B.count(s, i, equipped) < a for i, a in items):
        raise Failed("费用不够")

    new_row = design.row("role", plan["id"])
    server = list((crafts.get(str(new_row["_craftGroup"])) or {}).get("crafts") or [])
    roll = rng.randint(1, 100) if roll is None else roll
    ok = roll <= plan["chance"]
    bonus = G.bonus_after(design, target["bonus"], materials, rng) if ok else target["bonus"]
    same = ["upgrade" for m in materials if design.row("role", m["id"])["_roleGroup"] == row["_roleGroup"]] if ok else []
    costumes = None
    if ok and special and row["_avatarId"]:
        kin = [(design.row("role", m["id"]), m["uid"]) for m in materials]
        eaten = [builder.avatars(s, r, u) if u in (s.get("role_avatars") or {}) else {str(r["_avatarId"]): 0} for r, u in kin if r["_roleGroup"] == row["_roleGroup"] and r["_avatarId"]]
        costumes = _costumes(design, row, builder.avatars(s, row, target_uid), eaten) if eaten else None
    changes = []
    paid, updates = CUR.spend(s, currencies) if currencies else (True, [])
    if not paid:
        raise RuntimeError("费用校验过了却扣不掉")                      # 不该发生；调用方丢掉工作副本
    for i, a in items:
        taken, more = B.take(s, i, a, equipped)
        if not taken:
            raise RuntimeError("物品 %d 校验过了却扣不掉" % i)
        changes += more
    remember_groups(design, s, [m["id"] for m in materials])
    for m in materials:
        changes += release_gear(design, s, m["uid"])
        if not consume(s, m["id"], m["uid"]):
            raise RuntimeError("素材 %s 校验过了却消耗不掉" % m["uid"])       # 不该发生；调用方丢掉工作副本
    done = []
    if ok:
        group = new_row["_craftGroup"]
        if same and group and server:
            done = Crafts(design).train(s, group, server, new_row["_rarity"], new_row["_avatarId"], same, rng)
        if costumes is not None:
            s.setdefault("role_avatars", {})[target_uid] = costumes
        transform(s, target_uid, old_rid, plan["id"])
        if plan["id"] != old_rid:
            carry_over(design, s, target_uid, old_rid, plan["id"])
        s.setdefault("role_lv", {})[target_uid] = {"lv": plan["level"], "xp": 0}
        if plan["luck"]:
            s.setdefault("role_luck", {})[target_uid] = plan["luck"]
        if bonus != target["bonus"]:
            s.setdefault("role_attr_bonus", {})[target_uid] = {str(a): p for a, p in bonus.items()}
    return {"ok": ok, "special": special, "uid": target_uid, "old_id": old_rid, "id": plan["id"], "chance": plan["chance"], "roll": roll,
            "cost": plan["cost"], "consumed": [(m["uid"], m["id"]) for m in materials], "crafts": done,
            "changes": changes, "updates": updates}
