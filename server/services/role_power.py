"""强化返还（ReturnRole 274 → 566）和强化继承（PowerUpInherit 273 → 530）：手游新增，原版文本 200011219 / 200011109。
计算在 role_return（返还礼物盒的算法、能不能返还）；这里是校验和改存档。校验全过才改（抛 Failed 时 s 没动）；s 应该是工作副本。

返还：角色回到 ★5 1 级（uid 不变），熟練度、战技等级（这个角色组共用的 craft_swap / craft_extra）、导力器槽的开启和强化、潜在力、装扮（avatar_lv /
  avatar_unlock 里这个角色组的）全部清掉；身上的装备和导力器上的石英放回倉庫（客户端 CheckBackpack：有装备 / 石英而背包满了不让继续）；
  扣 800 BC（cost 40000，BC 照扣）；用掉的素材退回，礼物盒（role_return.preview 算出的号，按 giftbox 表展开）和退回的角色一起发。
  不让返还：上锁、在编成 / 船舱 / 生产 / 遠征、非常规角色、已经是 ★5 基础形态、★5 以下、LE / ★8；羁绊成员 / 带羁绊成员由 kizuna 存档判。
  发的东西放得下才做：角色栏（退回的角色要占位）；背包满了的物品照 bag.grant 的规则（装不下的进不去会让整件事失败）。
继承：两个角色互换稀有度（角色组不变，形态序号对调：新 id = 自己的 id 去掉形态号再加对方的形态号）、等级、装备熟練度（按角色 id 记的，对应换）、
  潜在力；两个人的羁绊成员解除（别人名下引用这两人的也解除）。条件（InheritRule.CheckCanSet）：两个不同的实例、都不是非常规角色、
  _returnType 相同且不是负数（★8 / LE），对方对调后的形态在自己的角色组里要存在；两个都没上锁、不在遠征 / 船舱 / 生产。
  费用：基础角色 _returnType 0 → cost 40001（1000 BC），1 → cost 40002（3000 BC）。战技等级文本没列在互换项里，不动。
"""
from . import bag as B
from . import currency as CUR
from .bag import Rules
from .equipment import ARMOR, WEAPON, Proficiency
from .orbment import cost_parts
from .rewards import Rewards
from .role_data import RoleData, instances
from .role_instances import add_dupes, carry_over, grant, slots_left, transform
from .role_return import form_id, preview, returnable
from .role_training import Failed, release_gear

SKILL_AURA = 4
INHERIT_COST = {0: 40001, 1: 40002}


def _kizuna_blocked(s, uid):
    """羁绊（3d）：是别人的成员或自己带着成员。存档键 kizuna {主角色 uid: [成员 uid]}。"""
    book = s.get("kizuna") or {}
    return bool(book.get(uid)) or any(uid in members for members in book.values())


def _idle(s, uid, rid, behavior, locked, teamed):
    return uid not in locked and uid not in teamed and not behavior(uid, rid) and not _kizuna_blocked(s, uid)


def role_view(design, s, builder, uid, rid, crafts):
    """role_return.preview 要的角色视图。crafts：旧实现的 craft_data。"""
    row = design.row("role", rid)
    prof = Proficiency(design)
    weapon, weapon_lv = prof.current(s, rid, WEAPON)
    armor, armor_lv = prof.current(s, rid, ARMOR)
    ranks, _ = builder.orbment(row, (s.get("orbments") or {}).get(uid) or {})
    skills = [design.row("skill", sid) for sid in (crafts.get(str(row["_craftGroup"])) or {}).get("crafts") or []]
    return {"id": rid, "level": builder.level(s, row, rid, uid), "equipment": [weapon, armor], "equipment_lv": [weapon_lv, armor_lv],
            "orbment": ranks, "crafts": [(k["_skillLV"], k["_type"] == SKILL_AURA) for k in skills if k],
            "attr_bonus": {int(a): int(p) for a, p in ((s.get("role_attr_bonus") or {}).get(uid) or {}).items()}}


def give_back(design, s, result):
    """把一份奖励（Rewards.resolve 的结果）发进存档。返回 (背包变化, 货币更新, 新角色 uid)。角色栏放不下抛 Failed（调用方先检查）。"""
    rules, changes, updates, new_uids = Rules(design), [], [], []
    equipped = B.equipped_slots(s.get("orbments"))
    for t, n in sorted(result["currency"].items()):
        updates += CUR.grant(s, t, n)[1]
    for iid, n in sorted(result["items"].items()):
        changes += B.grant(s, rules, iid, n, False, None, equipped)
    for rid, n in sorted(result["roles"].items()):
        for _ in range(n):
            if grant(s, rid) == "new":
                new_uids.append("role-local-%d" % rid)
            else:
                new_uids += add_dupes(s, rid, 1)
    return changes, updates, new_uids


def role_return(design, s, uid, behavior, crafts, rewards=None):
    """强化返还 uid 这只。返回 {"uid", "old_id", "id", "giftboxes", "roles", "changes", "updates"}。"""
    by_uid = {u: rid for _, u, rid in instances(s)}
    rid = by_uid.get(uid)
    row = design.row("role", rid) if rid else None
    if not row or not returnable(row):
        raise Failed("这个角色不能返还")
    locked = set(s.get("role_locked") or [])
    teamed = set(s.get("deploy_uids") or []) | set(s.get("team_sub_uids") or [])
    if not _idle(s, uid, rid, behavior, locked, teamed):
        raise Failed("角色上锁 / 在编成、船上、遠征 / 有羁绊关系")
    builder = RoleData(design)
    view = role_view(design, s, builder, uid, rid, crafts)
    plan = preview(design, view)
    if plan is None or plan["id"] == rid:
        raise Failed("已经是基础形态，或者没有返还后的形态")
    rewards = rewards or Rewards(design.table("giftbox"), design.table("itemdrop"))
    got = {"currency": {}, "items": {}, "roles": {}}
    for gid, n in plan["giftboxes"].items():
        part = rewards.resolve(gid, force=1)
        for _ in range(n if part else 0):
            for kind in got:
                for k, v in part[kind].items():
                    got[kind][k] = got[kind].get(k, 0) + v
    for k, v in plan["roles"].items():
        got["roles"][k] = got["roles"].get(k, 0) + v
    if sum(got["roles"].values()) > slots_left(s):
        raise Failed("角色栏放不下退回的角色")
    cost_currencies, cost_items = cost_parts(design.row("cost", plan["cost"]))
    if not CUR.can_pay(s, cost_currencies) or cost_items:
        raise Failed("费用不够")

    paid, updates = CUR.spend(s, cost_currencies)
    if not paid:
        raise RuntimeError("费用校验过了却扣不掉")                               # 不该发生；调用方丢掉工作副本
    changes = release_gear(design, s, uid)
    group = row["_craftGroup"]
    for key in ("craft_swap", "craft_extra"):
        (s.get(key) or {}).pop(str(group), None)
    s.get("role_attr_bonus", {}).pop(uid, None)
    avatars = {r["_avatarId"] for r in design.table("role").values() if r["_roleGroup"] == row["_roleGroup"] and r["_avatarId"]}
    s["avatar_unlock"] = [a for a in s.get("avatar_unlock") or [] if int(a) not in avatars]
    for a in avatars:
        (s.get("avatar_lv") or {}).pop(str(a), None)
    transform(s, uid, rid, plan["id"])
    for key in ("equip_lv", "equip_ovr"):
        table = s.get(key)
        if isinstance(table, dict):
            for r in (rid, plan["id"]):
                if not any(x == r for _, u, x in instances(s) if u != uid):
                    table.pop(str(r), None)
    s.setdefault("role_lv", {})[uid] = {"lv": plan["level"], "xp": 0}
    more_changes, more_updates, new_uids = give_back(design, s, got)
    return {"uid": uid, "old_id": rid, "id": plan["id"], "giftboxes": plan["giftboxes"], "roles": got["roles"], "new_uids": new_uids,
            "changes": changes + more_changes, "updates": updates + more_updates}


def inherit(design, s, base_uid, other_uid, behavior):
    """强化继承：两只互换稀有度、等级、熟練度、潜在力。返回 {"uids", "old_ids", "ids", "updates"}。"""
    by_uid = {u: rid for _, u, rid in instances(s)}
    if base_uid == other_uid or base_uid not in by_uid or other_uid not in by_uid:
        raise Failed("要两个不同的角色")
    rows = {u: design.row("role", by_uid[u]) for u in (base_uid, other_uid)}
    base, other = rows[base_uid], rows[other_uid]
    if base["_nonRegular"] or other["_nonRegular"] or base["_returnType"] != other["_returnType"] or base["_returnType"] < 0:
        raise Failed("这两个角色不能互相继承")
    new_base = form_id(by_uid[base_uid], by_uid[other_uid] % 100)
    new_other = form_id(by_uid[other_uid], by_uid[base_uid] % 100)
    if not design.row("role", new_base) or not design.row("role", new_other) or new_base == by_uid[base_uid] and new_other == by_uid[other_uid]:
        raise Failed("对调后的形态不存在")
    locked = set(s.get("role_locked") or [])
    teamed = set(s.get("deploy_uids") or []) | set(s.get("team_sub_uids") or [])
    for uid in (base_uid, other_uid):
        if uid in locked or uid in teamed or behavior(uid, by_uid[uid]):
            raise Failed("角色 %s 上锁 / 在编成、船上、遠征" % uid)
    cost_currencies, _ = cost_parts(design.row("cost", INHERIT_COST[base["_returnType"]]))
    if not CUR.can_pay(s, cost_currencies):
        raise Failed("BC 不够")

    paid, updates = CUR.spend(s, cost_currencies)
    if not paid:
        raise RuntimeError("费用校验过了却扣不掉")
    old_b, old_o = by_uid[base_uid], by_uid[other_uid]
    builder = RoleData(design)
    mine = {u: (builder.level(s, rows[u], by_uid[u], u), int(((s.get("role_lv") or {}).get(u) or {}).get("xp") or 0)) for u in (base_uid, other_uid)}
    prof = {key: (dict(s.get(key) or {}).get(str(old_b)), dict(s.get(key) or {}).get(str(old_o))) for key in ("equip_lv", "equip_ovr")}
    bonus = s.setdefault("role_attr_bonus", {})
    bonus_b, bonus_o = bonus.pop(base_uid, None), bonus.pop(other_uid, None)
    transform(s, base_uid, old_b, new_base)
    transform(s, other_uid, old_o, new_other)
    carry_over(design, s, old_b, new_base)
    carry_over(design, s, old_o, new_other)
    for key, (pb, po) in prof.items():                                        # 熟练度按角色 id 记：对方的那份落到自己新的形态上
        table = s.get(key)
        if isinstance(table, dict):
            for r in (new_base, new_other):
                table.pop(str(r), None)
            if po is not None:
                table[str(new_base)] = po
            if pb is not None:
                table[str(new_other)] = pb
    if bonus_o:
        bonus[base_uid] = bonus_o
    if bonus_b:
        bonus[other_uid] = bonus_b
    levels = s.setdefault("role_lv", {})
    levels[base_uid] = {"lv": builder.level({"role_lv": {base_uid: {"lv": mine[other_uid][0]}}}, design.row("role", new_base), new_base, base_uid), "xp": mine[other_uid][1]}
    levels[other_uid] = {"lv": builder.level({"role_lv": {other_uid: {"lv": mine[base_uid][0]}}}, design.row("role", new_other), new_other, other_uid), "xp": mine[base_uid][1]}
    kizuna = s.get("kizuna")
    if isinstance(kizuna, dict):
        gone = {base_uid, other_uid}
        for key in list(kizuna):
            kizuna[key] = [m for m in kizuna[key] if m not in gone]
            if key in gone or not kizuna[key]:
                kizuna.pop(key)
    return {"uids": [base_uid, other_uid], "old_ids": [old_b, old_o], "ids": [new_base, new_other], "updates": updates}
