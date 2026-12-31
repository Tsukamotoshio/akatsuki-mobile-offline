"""角色同步（513）里每个角色实例的 RoleData：从手游表 + 存档拼出来。纯读，不改存档。

存档格式沿用旧实现：
  roles_owned [角色 id]（没有这个键 = 只有初始角色 201）
  role_dupes {角色: [複製体 uid]}、role_base_gone [本体已解雇、只剩複製体的角色]、role_uid_override {角色: 本体 uid}
  role_lv {实例 uid: {"lv", "xp"}}（很老的存档按角色 id 记，只对本体回退读）
  role_locked [实例 uid]、role_attr_bonus {实例 uid: {属性: 点数}}、role_luck {实例 uid: 运气}
  equip_lv / equip_ovr {角色: [武器, 防具]}（按角色 id，不按实例）、equip_items {实例 uid: {装备类型: 物品}}
  orbments {实例 uid: {"ranks": {槽: 等级}, "master_iid", "iids": {槽: 石英}}}
  role_avatars {实例 uid: {换装 id: 衣装强化值}}：这一只解锁的衣装（自己身上那套不写也算有，强化值 0）
  avatar_lv {换装 id: 衣装等级}、avatar_unlock [换装 id]：没有 role_avatars 记录的老角色用，整个角色组共用
实例：本体 uid = role_uid_override 里的，没有就是 role-local-<id>；複製体各有自己的 uid（role-local-<id>#<序号>）。
同步字典的键：本体 = 角色 id，複製体 = 1e9 + 全体複製体里的序号（按 roles_owned、再按各自加入的顺序数）。

RoleData 的字段（客户端 RoleData；缺的字段客户端用默认值）：
  level：role_lv，钳到 level 表这个角色 _levelGroup 的 [lvMin, lvMax]（没记录就是 lvMin）。
  equipment：[武器, 防具, 0]，role 表 _weapon / _armor，升过阶的按 equip_ovr（不在升阶链上的当脏数据）；equipment_lv 同理。
  equipment_item：身上穿的物品（客户端「脱下」按钮靠它），每件 {iid, uid "item-<槽>", quantity 1, capacity 1, attrs}；
    attrs 补 enhancement 块（装備回数、等级组，见 services/equipment.Wear.attrs；缺了客户端会把饰品当成 0 次、
    把等级当成满级）。旧实现在这里注入随机词条的套装效果，那是原作者的自创体系，不再带。
  orbment：[0, 槽 1 … 6 的等级]，orbment 表 _slotDefaultRanks，开过 / 强化过的按存档，钳到槽的最高等级
    （= 升级费用和 EP 两列里较短那列的项数 + 1；越界客户端算 EP 时会越界崩）。
  quartz：[主石英, 槽 1 … 6]，默认 _defaultMasterQuartz + _slotDefaultQuartzs，装过的按存档（0 = 拔掉了，不回默认）。
    [0] 不是 0 客户端就当成装了核心回路。
  avatar：角色有换装（_avatarId）时，这一只能换的衣装 {换装 id: 强化值}。原版按个体记：刚获得只有自己那套（客户端 InitAvatar），
    别的靠究極覺醒吃同名角色解锁（services/role_advancing）。没有记录的老角色 = 拥有的同组角色的换装 ∪ avatar_unlock。
  attr_bonus（潜在力）、luck（运气，训练加）、locked：按实例 uid。faction 恒 0。
behavior（在编成、船上做什么）：调用方给 doing（services/airship.behaviors）。
"""
import json

from ..ids import C_ROLE
from .equipment import ARMOR, WEAPON, Proficiency, Wear
from .kizuna_book import fields as kizuna_fields

STARTER_ROLES = (201,)
DUPE_PID_BASE = 1_000_000_000
SYNC_ROLE = 561
NORMAL, GIFT_BOX, ITEM_DROP = 1, 2, 3                  # RoleCreateType
SLOTS = 6


def owned_roles(state):
    """拥有的角色 id。没有这个键（新存档）= 只有初始角色；键在但是空列表就是一个都没有。"""
    owned = state.get("roles_owned")
    return STARTER_ROLES if owned is None else owned


def base_uid(state, rid):
    return (state.get("role_uid_override") or {}).get(str(rid)) or "role-local-%d" % rid


def instances(state):
    """[(同步键, 实例 uid, 角色 id)]，本体在前、複製体按加入顺序。本体解雇了就只有複製体。"""
    gone = {str(r) for r in state.get("role_base_gone") or []}
    dupes = state.get("role_dupes") or {}
    out, n = [], 0
    for rid in owned_roles(state):
        rid = int(rid)
        if str(rid) not in gone:
            out.append((rid, base_uid(state, rid), rid))
        for uid in dupes.get(str(rid)) or []:
            out.append((DUPE_PID_BASE + n, str(uid), rid))
            n += 1
    return out


def behavior(doing):
    """BehaviorInfo：0 是空闲。"""
    return {"id": doing, "is_real": bool(doing)}


def _upgrade_steps(column):
    return len([x for x in str(column).split(",") if x.strip()])


def slot_max_rank(orb, slot):
    """导力器槽的最高等级：升级费用（_slotCostsOnUpgrade，逗号分隔一级一项）和每级 EP 两列里较短那列的项数 + 1。"""
    costs, eps = orb["_slotCostsOnUpgrade"][slot - 1], orb["_slotEpsOnUpgrade"][slot - 1]
    return min(_upgrade_steps(costs), _upgrade_steps(eps)) + 1


class RoleData:
    def __init__(self, design):
        self._design = design
        self._role, self._level, self._orb = (design.table(n) for n in ("role", "level", "orbment"))
        self._prof, self._wear = Proficiency(design), Wear(design)
        self._avatar_group = {}
        for rid in sorted(self._role):
            row = self._role[rid]
            if row["_avatarId"]:
                self._avatar_group.setdefault(row["_avatarId"], row["_roleGroup"])

    def level(self, state, row, rid, uid):
        return self.level_xp(state, row, rid, uid)[0]

    def level_xp(self, state, row, rid, uid):
        lv_table = state.get("role_lv") or {}
        rec = lv_table.get(uid)
        if rec is None and uid == base_uid(state, rid):
            rec = lv_table.get(str(rid))                 # 很老的存档：按角色 id 记
        lv = int((rec or {}).get("lv") or 1)
        group = self._level.get(row["_levelGroup"])
        return min(max(lv, group["_lvMin"]), group["_lvMax"]) if group else lv, int((rec or {}).get("xp") or 0)

    def orbment(self, row, mine):
        orb = self._orb.get(row["_orbment"])
        if not orb:
            return [0] * (SLOTS + 1), [0] * (SLOTS + 1)
        saved = {int(k): int(v) for k, v in (mine.get("ranks") or {}).items()}
        ranks = [0] + [min(saved.get(s, orb["_slotDefaultRanks"][s - 1]), slot_max_rank(orb, s))
                       for s in range(1, SLOTS + 1)]
        quartz = [orb["_defaultMasterQuartz"]] + list(orb["_slotDefaultQuartzs"][:SLOTS])
        if "master_iid" in mine:
            quartz[0] = int(mine["master_iid"] or 0)
        for k, v in (mine.get("iids") or {}).items():
            if str(k).isdigit() and 1 <= int(k) <= SLOTS:
                quartz[int(k)] = int(v or 0)
        return ranks, quartz

    def equipment_items(self, worn):
        out = {}
        for kind, rec in (worn or {}).items():
            if isinstance(rec, dict) and int(rec.get("iid") or 0):
                iid = int(rec["iid"])
                out[str(kind)] = {"iid": iid, "uid": "item-%d" % int(rec.get("slot") or 0), "quantity": 1, "capacity": 1,
                                  "attrs": self._wear.attrs(iid, rec.get("attr"))}
        return out

    def avatars(self, state, row, uid):
        """uid 这只能换的衣装 {换装 id: 强化值}。"""
        mine = (state.get("role_avatars") or {}).get(uid)
        if mine is not None:
            return {str(row["_avatarId"]): 0, **{str(a): int(n) for a, n in mine.items()}}
        group, owned = row["_roleGroup"], set()
        for a in state.get("avatar_unlock") or []:
            if str(a).lstrip("-").isdigit() and self._avatar_group.get(int(a)) == group:
                owned.add(int(a))
        for rid in owned_roles(state):
            other = self._role.get(int(rid))
            if other and other["_roleGroup"] == group and other["_avatarId"]:
                owned.add(other["_avatarId"])
        levels = state.get("avatar_lv") or {}
        return {str(a): int(levels.get(str(a)) or 0) for a in sorted(owned)}

    def build(self, state, rid, uid, by_uid=None):
        """一个实例的 RoleData；表里没有这个角色给 None。by_uid {实例 uid: 角色 id}（羁绊字段要用；不给就不带）。"""
        row = self._role.get(rid)
        if not row:
            return None
        ranks, quartz = self.orbment(row, (state.get("orbments") or {}).get(uid) or {})
        weapon, weapon_lv = self._prof.current(state, rid, WEAPON)
        armor, armor_lv = self._prof.current(state, rid, ARMOR)
        out = {"id": rid, "uid": uid, "level": self.level(state, row, rid, uid),
               "equipment": [weapon, armor, 0], "equipment_lv": [int(weapon_lv or 0), int(armor_lv or 0), 0],
               "orbment": ranks, "quartz": quartz, "locked": uid in (state.get("role_locked") or []), "faction": 0}
        worn = self.equipment_items((state.get("equip_items") or {}).get(uid))
        if worn:
            out["equipment_item"] = worn
        if row["_avatarId"]:
            out["avatar"] = self.avatars(state, row, uid)
        luck = int((state.get("role_luck") or {}).get(uid) or 0)
        if luck:
            out["luck"] = luck
        if by_uid is not None and state.get("kizuna"):
            out.update(kizuna_fields(self._design, state, uid, by_uid))
        bonus = (state.get("role_attr_bonus") or {}).get(uid)
        if bonus:
            out["attr_bonus"] = {str(k): int(v) for k, v in bonus.items()}
        return out

    def payload(self, state, doing=()):
        """roles_data：{同步键: RoleData}。doing {uid: RoleBehavior}（services/airship.behaviors）：在编成、船上的。"""
        out, by_uid = {}, {u: r for _, u, r in instances(state)}
        for pid, uid, rid in instances(state):
            data = self.build(state, rid, uid, by_uid)
            if data:
                if uid in doing:
                    data["behavior"] = behavior(doing[uid])
                out[str(pid)] = data
        return out


def sync_role_message(design, state, uids, doing, source=NORMAL):
    """561 SyncRole：只带 uids 这些实例（键和 513 一样：本体 = 角色 id、複製体 = 1e9 + 序号）。都不在了给 None。
    u32 [561, 来源]（RoleCreateType：不是 1 的客户端会弹「获得角色」），strs [RoleSyncData JSON]；
    客户端合并进角色表并刷新面板（513 只发「同步完成」事件，面板不刷新）。返回 (模块哈希, u32, strs)。"""
    want, builder, roles = set(uids), RoleData(design), {}
    by_uid = {u: r for _, u, r in instances(state)}
    for pid, uid, rid in instances(state):
        if uid in want:
            data = builder.build(state, rid, uid, by_uid)
            if data:
                if uid in doing:
                    data["behavior"] = behavior(doing[uid])
                roles[str(pid)] = data
    if not roles:
        return None
    return C_ROLE, [[SYNC_ROLE], [source]], [[json.dumps({"roles_data": roles}, ensure_ascii=False, separators=(",", ":"))]]
