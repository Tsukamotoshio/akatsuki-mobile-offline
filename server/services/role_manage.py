"""角色管理：解雇、扩充角色栏、换装（着替）、角色图鉴记录。校验全过才改存档（抛 Failed 时 s 没动）；s 应该是工作副本。

解雇（PlayerRole.Disband 265 / AllDisband 272，客户端 DisbandRule）：
  - 一次最多 50 个（Disband；AllDisband 是客户端选中的全部，不限）。每个都要过：没上锁、不在编成 / 船舱 / 生产 / 遠征（behavior 不是 0，
    複製体占着编成位也不行）、role_consume_context 允许解雇；固定角色（201 / 302 / 1001 所在的角色组，旧实现的保护；按组算，换装、觉醒后 id 变了也一样）的最后一只不能解雇。
    有一个不过就整批不做（客户端在选择时已经过滤，过不了的是请求不对）。羁绊成员（带着成员的、挂在别人身上的）也不行；讨伐、无尽之塔队伍的限制还没有对应存档，做到时补。
  - 退米拉：role._disband × 每个。素材一样，身上的装备、导力器上的石英放回倉庫。
扩充（Expand 264）：每次 +5 个位置，花 70 BC（客户端 RoleDefine.EXPAND_NUMBER / EXPAND_COST_CASH，BC 照扣）；
  总上限沿用旧实现的 1000（50 + 950）。上行 [次数]，客户端点一次发 1。
换装（ChangeRoleAvatar 270）：换成同角色组、同档位（_avatarSwitchGroup）、装扮 id 是 avatar_id 的那个角色行（客户端 DesignRoleForm.AvatarLookUp
  [角色组][档位][装扮 id]，只看 _faction 为 0 的行）；装扮要在 RoleData.avatars 里（拥有的角色的装扮 ∪ avatar_unlock）。
  同一只换件衣服：uid、等级、装备、导力器都不变（等级钳到新形态的等级组），装备熟练度并到新形态。
图鉴（GetRecords 271 → 529）：客户端要一个整数数组，是出现过的角色组（DesignRoleForm.GroupIds，_faction 为 0 的行的 _roleGroup）。
  记 role_book（拿到过的角色组）：打开图鉴时补上现有的，角色被解雇 / 被当素材吃掉之前也先记下；以前拿到过又没了的没有记录。
"""
from . import currency as CUR
from .kizuna_book import blocked as kizuna_blocked
from . import role_growth as G
from .role_data import RoleData, instances
from .role_instances import BASE_MAX, EXTRA_MAX, capacity, carry_over, consume, remember_groups, transform
from .role_training import Failed, release_gear

PROTECTED = (201, 302, 1001)                       # 固定角色：按角色组算（换装、觉醒之后角色 id 变了，组不变）
DISBAND_MAX = 50
EXPAND_STEP, EXPAND_COST_BC = 5, 70
_lookup_cache = {}


def disband(design, s, uids, behavior, limit=DISBAND_MAX):
    """解雇一批。返回 {"count", "mira", "consumed", "changes", "updates"}。limit 给 None 不限个数。"""
    by_uid = {uid: rid for _, uid, rid in instances(s)}
    if not uids or (limit is not None and len(uids) > limit) or len(set(uids)) != len(uids):
        raise Failed("个数不对")
    locked = set(s.get("role_locked") or [])
    teamed = set(s.get("deploy_uids") or []) | set(s.get("team_sub_uids") or [])
    protected = {design.row("role", r)["_roleGroup"] for r in PROTECTED if design.row("role", r)}
    counts = {}
    for rid in by_uid.values():
        group = (design.row("role", rid) or {}).get("_roleGroup")
        counts[group] = counts.get(group, 0) + 1
    leaving, mira = {}, 0
    for uid in uids:
        rid = by_uid.get(uid)
        row = design.row("role", rid) if rid else None
        if not row:
            raise Failed("角色 %s 不存在" % uid)
        if uid in locked:
            raise Failed("角色 %s 上了锁" % uid)
        if uid in teamed or behavior(uid, rid):
            raise Failed("角色 %s 在编成 / 船上 / 遠征" % uid)
        if kizuna_blocked(s, uid):
            raise Failed("角色 %s 有羁绊关系" % uid)
        if not G.consumable(design, row, G.CONSUME_DISBAND):
            raise Failed("角色 %s 不能解雇" % uid)
        group = row["_roleGroup"]
        leaving[group] = leaving.get(group, 0) + 1
        if group in protected and leaving[group] >= counts[group]:
            raise Failed("固定角色（角色组 %d）的最后一只不能解雇" % group)
        mira += int(row["_disband"] or 0)
    remember_groups(design, s, [by_uid[u] for u in uids])
    changes = []
    for uid in uids:
        changes += release_gear(design, s, uid)
        if not consume(s, by_uid[uid], uid):
            raise RuntimeError("角色 %s 校验过了却解雇不掉" % uid)              # 不该发生；调用方丢掉工作副本
    updates = CUR.grant(s, CUR.MIRA, mira)[1] if mira else []
    return {"count": len(uids), "mira": mira, "consumed": [(u, by_uid[u]) for u in uids], "changes": changes, "updates": updates}


def expand(s, times=1):
    """扩充角色栏 times 次。返回 {"capacity": 新上限, "updates"}。"""
    times = int(times)
    if times < 1:
        raise Failed("次数不对")
    if capacity(s) + EXPAND_STEP * times > BASE_MAX + EXTRA_MAX:
        raise Failed("已经到上限 %d" % (BASE_MAX + EXTRA_MAX))
    paid, updates = CUR.spend(s, [(CUR.BC, EXPAND_COST_BC * times)])
    if not paid:
        raise Failed("BC 不够（要 %d）" % (EXPAND_COST_BC * times))
    s["role_max_extra"] = int(s.get("role_max_extra") or 0) + EXPAND_STEP * times
    return {"capacity": capacity(s), "updates": updates}


def avatar_target(design, rid, avatar_id):
    """换装查表：同角色组、同档位、装扮 id = avatar_id 的角色 id；没有给 0。"""
    table = design.table("role")
    if _lookup_cache.get("table") is not table:
        index = {}
        for row in sorted(table.values(), key=lambda r: r["_id"]):
            if row["_faction"] == 0 and row["_avatarId"] and row["_avatarSwitchGroup"]:
                index.setdefault((row["_roleGroup"], row["_avatarSwitchGroup"], row["_avatarId"]), row["_id"])
        _lookup_cache.update(table=table, index=index)
    row = table.get(rid)
    return _lookup_cache["index"].get((row["_roleGroup"], row["_avatarSwitchGroup"], avatar_id), 0) if row else 0


def change_avatar(design, s, uid, avatar_id):
    """给 uid 这只换成装扮 avatar_id。返回 {"uid", "old_id", "id"}。"""
    by_uid = {u: rid for _, u, rid in instances(s)}
    rid = by_uid.get(uid)
    row = design.row("role", rid) if rid else None
    if not row:
        raise Failed("角色不存在")
    target = avatar_target(design, rid, avatar_id)
    if not target or target == rid:
        raise Failed("没有这个装扮的形态，或已经是它")
    builder = RoleData(design)
    if str(avatar_id) not in builder.avatars(s, row):
        raise Failed("没有拿到装扮 %d" % avatar_id)
    level = builder.level(s, row, rid, uid)
    transform(s, uid, rid, target)
    carry_over(design, s, rid, target)
    new_row = design.row("role", target)
    levels = s.setdefault("role_lv", {})
    levels[uid] = {"lv": builder.level({"role_lv": {uid: {"lv": level}}}, new_row, target, uid), "xp": int((levels.get(uid) or {}).get("xp") or 0)}
    return {"uid": uid, "old_id": rid, "id": target}


def book(design, s):
    """图鉴：拿到过的角色组（整数数组，从小到大）。返回并更新 role_book。"""
    remember_groups(design, s, [rid for _, _, rid in instances(s)])
    return s["role_book"]
