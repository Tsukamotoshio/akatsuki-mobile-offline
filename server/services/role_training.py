"""训练（熟練度訓練，PlayerRole.TrainRole）：目标角色吃掉 1 – 5 个素材角色，涨经验、运气，可能涨潜在力、战技。

计算在 services/role_growth（经验、钱、运气、潜在力、战技效果）和 services/craft（战技），这里是整件事：先把客户端筛选素材的
条件（TrainingRule.GetBaseFilterStatus / GetConsumeFilterStatus）全查一遍，钱够不够查一遍，都过了才一次性改存档，
所以校验失败（抛 Failed）时 s 一个字都没动。s 应该是工作副本：校验之后的步骤再出错（不该发生）也是抛异常，由调用方整份丢掉。

素材不能是：目标自己、上了锁的、在编成（含複製体占着编成位的）/ 飞行船舱室 / 遠征里的（behavior 不是 0）、role_consume_context 里不允许训练的；
目标不能在遠征。羁绊成员（带着成员的、挂在别人身上的）也不行；讨伐的限制现在没有对应的存档，做到时补。
素材角色没了：身上穿的装备放回倉庫、导力器上的石英解下回倉庫（原版客户端筛选里没有「装备着东西不能当素材」，
也不会一起消失，所以放回去）。

s 是存档字典（键见 services/role_data；还要 items / item_slot_next / currencies / orbments / equip_items / craft_swap / craft_extra / role_luck）。
"""
from . import bag as B
from . import currency as CUR
from .kizuna_book import blocked as kizuna_blocked
from . import role_growth as G
from .bag import Rules
from .craft import Crafts
from .role_data import RoleData, base_uid, in_teams, instances
from .role_instances import consume, remember_groups

BEHAVIOR_EXPEDITION = 15                         # RoleBehavior.Expedition


class Failed(Exception):
    pass


def release_gear(design, s, uid):
    """这个角色没了：身上的装备放回倉庫，导力器上的石英解下。返回背包变化。"""
    rules, books, worn = Rules(design), s.setdefault("orbments", {}), s.setdefault("equip_items", {})
    book, mine = books.pop(uid, None) or {}, worn.pop(uid, None) or {}
    slots = {int(v) for v in [book.get("master_sid"), *(book.get("slots") or {}).values()] if v}
    equipped = B.equipped_slots(books)
    changes = B.slot_changes(s, sorted(slots), equipped)
    for rec in mine.values():
        if isinstance(rec, dict) and rec.get("iid"):
            changes += B.grant(s, rules, int(rec["iid"]), 1, False, rec.get("attr") or {}, equipped, back=True)
    return changes


def unit(design, builder, s, uid, rid):
    """一个角色实例的现状。等级钳到等级组的范围（和同步给客户端的一样）。"""
    table = s.get("role_lv") or {}
    rec = table.get(uid)
    if rec is None and uid == base_uid(s, rid):
        rec = table.get(str(rid))                 # 很老的存档：按角色 id 记
    return {"id": rid, "uid": uid, "level": builder.level(s, design.row("role", rid), rid, uid), "xp": int((rec or {}).get("xp") or 0),
            "luck": int((s.get("role_luck") or {}).get(uid) or 0),
            "bonus": {int(a): int(p) for a, p in ((s.get("role_attr_bonus") or {}).get(uid) or {}).items()}}


def gain_xp(design, builder, s, uid, rid, xp):
    """角色实例得经验（战斗、遠征）。返回（旧等级, 新等级）。"""
    me, levels = unit(design, builder, s, uid, rid), s.setdefault("role_lv", {})
    lv, rest, _ = G.add_xp(design, design.row("role", rid)["_levelGroup"], me["level"], me["xp"], xp)
    levels[uid] = {"lv": lv, "xp": rest}
    if uid == base_uid(s, rid):
        levels.pop(str(rid), None)                # 很老的存档按角色 id 记的那条，已经迁过来了
    return me["level"], lv


def train(design, s, target_uid, material_uids, behavior, crafts, rng):
    """做一次训练。behavior(uid, rid) → RoleBehavior 的 id（0 = 空闲）；crafts：craft_data（{组: {"crafts": [...]}}）。
    返回 {"uid", "id", "old_level", "level", "gained", "overflow", "cost", "consumed": [(uid, rid)], "crafts": [...],
    "bonus": {...}, "changes": [背包变化], "updates": [货币更新]}；不行就抛 Failed（带原因）。"""
    by_uid = {uid: rid for _, uid, rid in instances(s)}
    if target_uid not in by_uid:
        raise Failed("目标角色不存在")
    if not 1 <= len(material_uids) <= G.TRAINING_MATERIALS_MAX or len(set(material_uids)) != len(material_uids):
        raise Failed("素材个数不对")
    if behavior(target_uid, by_uid[target_uid]) == BEHAVIOR_EXPEDITION:
        raise Failed("目标角色在遠征")
    locked = set(s.get("role_locked") or [])
    teamed = in_teams(s)
    for uid in material_uids:
        rid = by_uid.get(uid)
        row = design.row("role", rid) if rid else None
        if not row or uid == target_uid:
            raise Failed("素材 %s 不存在或就是目标" % uid)
        if uid in locked:
            raise Failed("素材 %s 上了锁" % uid)
        if uid in teamed or behavior(uid, rid):
            raise Failed("素材 %s 在编成 / 船上 / 遠征" % uid)
        if kizuna_blocked(s, uid):
            raise Failed("素材 %s 有羁绊关系" % uid)
        if not G.consumable(design, row, G.CONSUME_TRAIN):
            raise Failed("素材 %s 不能用来训练" % uid)
    builder = RoleData(design)
    target = unit(design, builder, s, target_uid, by_uid[target_uid])
    materials = [unit(design, builder, s, uid, by_uid[uid]) for uid in material_uids]
    result = G.training(design, target, materials)
    if result is None:
        raise Failed("目标角色不能训练")
    cost = sorted(result["cost"].items())
    if not CUR.can_pay(s, cost):
        raise Failed("货币不够：%s" % (cost,))

    row = design.row("role", target["id"])
    bonus = G.bonus_after(design, target["bonus"], materials, rng)
    group, server = row["_craftGroup"], list((crafts.get(str(row["_craftGroup"])) or {}).get("crafts") or [])
    done = Crafts(design).train(s, group, server, row["_rarity"], row["_avatarId"], G.craft_effects(design, target, materials), rng) \
        if group and server else []
    _, updates = CUR.spend(s, cost) if cost else (True, [])
    remember_groups(design, s, [by_uid[u] for u in material_uids])
    changes = []
    for uid in material_uids:
        changes += release_gear(design, s, uid)
        if not consume(s, by_uid[uid], uid):
            raise RuntimeError("素材 %s 校验过了却消耗不掉" % uid)           # 不该发生；调用方丢掉工作副本
    levels = s.setdefault("role_lv", {})
    levels[target_uid] = {"lv": result["level"], "xp": result["xp"]}
    if target_uid == base_uid(s, target["id"]):
        levels.pop(str(target["id"]), None)       # 很老的存档按角色 id 记的那条已经迁过来了
    if result["luck"]:
        s.setdefault("role_luck", {})[target_uid] = result["luck"]
    if bonus != target["bonus"]:
        s.setdefault("role_attr_bonus", {})[target_uid] = {str(a): p for a, p in bonus.items()}
    return {"uid": target_uid, "id": target["id"], "old_level": target["level"], "level": result["level"],
            "gained": result["gained"], "overflow": result["overflow"], "cost": result["cost"],
            "consumed": [(uid, by_uid[uid]) for uid in material_uids], "crafts": done, "bonus": bonus,
            "changes": changes, "updates": updates}
