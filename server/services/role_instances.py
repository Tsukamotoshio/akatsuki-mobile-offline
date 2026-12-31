"""角色实例的增减：发角色、加複製体、消耗一只。只改传进来的存档字典 s（键见 services/role_data），不推送；
推送和旧实现的连带动作（成就、等级同步、自带的石英）由调用方做。

原版规则：
  - 角色栏：本体和複製体每只占一格，上限 = 50 + 已扩充数（role_max_extra）+ 飞行船的乗船人数（ship_bonus）。满了不发，提示文本 83
    （General 530 ShowMsg：u32 [530, 文本 id]，客户端 ShowConfirmMsg；PC 版没有这条，旧实现用的触发器 59990 是 PC 补丁，手游没有）。
    剧情固定加入的角色（story）不查栏位，免得卡主线（2026-11-01 用户定）。
  - 新获得的本体从干净状态开始：清掉同 uid 残留的等级、潜在力、运气、导力器、穿着的装备、锁定，和按角色记的装备强化。
    战技的换装按角色组共享（客户端 GetCraft(CraftGroup)），不清。
  - 已有的角色再获得 → 加複製体（uid role-local-<id>#<序号>，序号 role_dupe_serial 单调递增、不重用）。
  - 消耗只删指定的那只；本体没了但複製体还在 → 记 role_base_gone，不把複製体升成本体；最后一只没了 → 角色整个移除。
  - 实例有增减就记 _orbment_dirty：下一次 513 后补发导力器同步（新实例没有导力器条目时客户端面板不切换）。
"""
from ..ids import C_GENERAL
from .bag import ROLE_PREFIX, STORE, gained
from .kizuna_book import drop as drop_kizuna
from .star_book import unlink as unlink_stars
from .role_data import STARTER_ROLES, base_uid, instances, owned_roles
from .team import members

BASE_MAX, EXTRA_MAX = 50, 950
TEAM_SIZE = 4
NEW, OWNED, FULL = "new", "owned", "full"
# 发角色（grant / add_dupes）和连带的背包、货币会动的存档键：模块做工作副本时用
GRANT_KEYS = (*STORE, "currencies", "backpack_buys", "ship_bonus", "orbments", "roles_owned", "role_dupes", "role_base_gone", "role_uid_override",
              "role_dupe_serial", "role_lv", "role_attr_bonus", "role_luck", "role_locked", "equip_items", "role_max_extra", "role_book", "equip_lv",
              "equip_ovr", "star_plates", "kizuna", "deploy", "team_sub", "role_avatars", "_orbment_dirty")


def capacity(s):
    return BASE_MAX + int(s.get("role_max_extra") or 0) + int((s.get("ship_bonus") or {}).get("crew", 0))


def slots_left(s):
    return max(0, capacity(s) - len(instances(s)))


def _dirty(s):
    s["_orbment_dirty"] = True


def _drop(s, keys, *ids):
    for key in keys:
        d = s.get(key)
        if isinstance(d, dict):
            for i in ids:
                d.pop(i, None)


def _remove_all(lst, value):
    while isinstance(lst, list) and value in lst:
        lst.remove(value)


def grant(s, rid, story=False, join=None):
    """发一个新角色的本体。已经有了给 OWNED（调用方改加複製体），栏位满给 FULL（什么都不改）。
    story：剧情给的，不查栏位。join：编进出战队伍（还有空位的话），不写就和 story 一样。"""
    if s.get("roles_owned") is None:                     # 新存档：初始角色也从只有自己那套衣装开始
        s["roles_owned"] = list(STARTER_ROLES)
        s["role_avatars"] = {base_uid(s, r): {} for r in STARTER_ROLES}
    owned = s["roles_owned"]
    if rid in owned:
        return OWNED
    if not story and slots_left(s) <= 0:
        return FULL
    mine, overrides = "role-local-%d" % rid, s.setdefault("role_uid_override", {})
    stale = overrides.pop(str(rid), None)                # 这个角色以前留下的本体 uid 记录（人已经不在了）
    taken = {str(v) for v in overrides.values()} | {str(u) for d in (s.get("role_dupes") or {}).values() for u in d}
    if mine in taken:                                    # 默认 uid 被觉醒过来的别的实例占着：新本体换一个，不碰那只的数据
        s["role_dupe_serial"] = int(s.get("role_dupe_serial") or 0) + 1
        mine = overrides[str(rid)] = "role-local-%d#%d" % (rid, s["role_dupe_serial"])
    _drop(s, ("role_lv", "role_attr_bonus", "role_luck", "orbments", "equip_items"), mine, *([stale] if stale and stale not in taken else []))
    _drop(s, ("equip_lv", "equip_ovr", "role_dupes"), str(rid))
    _remove_all(s.get("role_base_gone"), str(rid))
    _remove_all(s.get("role_locked"), mine)
    s.setdefault("role_avatars", {})[mine] = {}
    for key in ("deploy", "team_sub"):                   # 旧队伍里残留的这个角色先拿掉
        _remove_all(s.get(key), rid)
    owned.append(rid)
    gained(s, ROLE_PREFIX + str(rid))
    if story if join is None else join:
        team = s.get("deploy")
        if team is None:
            team = s["deploy"] = [r for r in STARTER_ROLES if r in owned]
        if len(team) < TEAM_SIZE and rid not in team:
            team.append(rid)
    _dirty(s)
    return NEW


def add_dupes(s, rid, count=1, uid=None):
    """给已有的角色加 count 个複製体，栏位不够的部分不加。返回新 uid。
    uid 给了就都用它（觉醒时旧形态并进已有的新形态，沿用旧形态的 uid）。"""
    count = min(max(0, int(count)), slots_left(s))
    added = []
    for _ in range(count):
        if uid:
            new = str(uid)
        else:
            s["role_dupe_serial"] = int(s.get("role_dupe_serial") or 0) + 1
            new = "role-local-%d#%d" % (rid, s["role_dupe_serial"])
        s.setdefault("role_dupes", {}).setdefault(str(rid), []).append(new)
        if not uid:
            s.setdefault("role_avatars", {})[new] = {}
        added.append(new)
    if added:
        _dirty(s)
        if not uid:
            gained(s, ROLE_PREFIX + str(rid), len(added))
    return added


def _forget_instance(s, uid):
    """实例没了：等级、潜在力、锁定、编成里的 uid。导力器记录留给调用方（解雇要先把石英还回背包）。"""
    _drop(s, ("role_lv", "role_attr_bonus", "role_luck", "role_avatars"), uid)
    drop_kizuna(s, [uid])
    unlink_stars(s, [uid])
    for key in ("role_locked", "deploy_uids", "team_sub_uids"):
        _remove_all(s.get(key), uid)


def _remove_role(s, rid):
    gone = {base_uid(s, rid)} | set((s.get("role_dupes") or {}).get(str(rid)) or [])
    for key in ("roles_owned", "deploy", "team_sub"):
        _remove_all(s.get(key), rid)
    for key in ("deploy_uids", "team_sub_uids"):
        if isinstance(s.get(key), list):
            s[key] = [u for u in s[key] if u not in gone]
    _drop(s, ("role_dupes", "role_uid_override"), str(rid))
    _remove_all(s.get("role_base_gone"), str(rid))


def consume(s, rid, uid):
    """消耗一只（训练 / 觉醒素材、解雇），只删 uid 那只。成功给 True。"""
    dupes = (s.get("role_dupes") or {}).get(str(rid)) or []
    gone = str(rid) in [str(x) for x in s.get("role_base_gone") or []]
    if uid and uid in dupes:
        dupes.remove(uid)
        _forget_instance(s, uid)
        if not dupes and gone:
            _remove_role(s, rid)
        _dirty(s)
        return True
    if not uid or uid != base_uid(s, rid) or gone or rid not in {int(x) for x in owned_roles(s)}:
        return False
    _forget_instance(s, uid)
    if dupes:
        s.setdefault("role_base_gone", []).append(str(rid))
    else:
        s.setdefault("roles_owned", list(STARTER_ROLES))
        _remove_role(s, rid)
    _dirty(s)
    return True


def transform(s, uid, old_rid, new_rid):
    """这一只换成另一个形态（觉醒）：uid 不变（客户端成功后按旧 uid 回查新形态；身份是 uid，id 是形态），角色 id 换了。
    本体觉醒 → 新形态的本体（新形态已经有了就作为它的複製体并进去）；複製体觉醒同理。旧形态一只都不剩就整个移除，
    还剩别的实例，本体走了记 role_base_gone。出战 / 替补名单（deploy / team_sub 是角色 id，和 deploy_uids / team_sub_uids 按位置对应）里这只站的那一格换成新 id。
    形态不变（再誕生）什么都不改。等级、装备熟练度等由调用方处理。"""
    if old_rid == new_rid:
        return
    lineup = members(s)                                      # 剧情加入的、老存档没有记 uid：换之前先认好每一格是谁
    old_key, new_key = str(old_rid), str(new_rid)
    owned = s.setdefault("roles_owned", list(STARTER_ROLES))
    dupes, gone, overrides = s.setdefault("role_dupes", {}), s.setdefault("role_base_gone", []), s.setdefault("role_uid_override", {})
    mine = dupes.setdefault(old_key, [])
    was_base = uid not in mine
    if not was_base:
        mine.remove(uid)
    base_stays = not was_base and old_key not in [str(x) for x in gone]
    if base_stays or mine:
        if was_base and old_key not in [str(x) for x in gone]:
            gone.append(old_key)
        if not mine:
            dupes.pop(old_key, None)
    else:                                                    # 旧形态一只都不剩（编成名单、uid 记录都跟着这只走，不动）
        _remove_all(owned, old_rid)
        dupes.pop(old_key, None)
        _remove_all(gone, old_key)
    if was_base:
        overrides.pop(old_key, None)
    for row, ids_key, uids_key in zip(lineup, ("deploy", "team_sub"), ("deploy_uids", "team_sub_uids")):
        s[ids_key], s[uids_key] = [new_rid if u == uid else rid for rid, u in row], [u for _, u in row]
    if new_rid in {int(r) for r in owned}:
        dupes.setdefault(new_key, []).append(uid)
    else:
        owned.append(new_rid)
        _remove_all(gone, new_key)
        if uid == "role-local-%d" % new_rid:
            overrides.pop(new_key, None)
        else:
            overrides[new_key] = uid
    _dirty(s)


def carry_over(design, s, uid, old_rid, new_rid):
    """形态换了（觉醒、着替）之后跟着角色走的按角色 id 记的东西：装备熟练度（equip_lv / equip_ovr）并到新形态、同槽取大
    （旧形态还有别的实例就留着旧的一份）；走掉的和新来的装扮 id 记在这一只名下，没有记录的老角色记进 avatar_unlock（见 role_data）。"""
    if old_rid == new_rid:
        return
    still = any(rid == old_rid for _, _, rid in instances(s))
    for key in ("equip_lv", "equip_ovr"):
        table = s.get(key)
        if not isinstance(table, dict):
            continue
        old = table.get(str(old_rid)) if still else table.pop(str(old_rid), None)
        if not old:
            continue
        cur = table.get(str(new_rid)) or []
        n = max(len(cur), len(old))
        table[str(new_rid)] = [max(int(cur[i] or 0) if i < len(cur) else 0, int(old[i] or 0) if i < len(old) else 0) for i in range(n)]
    mine = (s.get("role_avatars") or {}).get(uid)
    unlocked = s.setdefault("avatar_unlock", []) if mine is None else ()
    for rid in (old_rid, new_rid):
        avatar = (design.row("role", rid) or {}).get("_avatarId")
        if avatar and mine is not None:
            mine.setdefault(str(avatar), 0)
        elif avatar and avatar not in [int(x) for x in unlocked]:
            unlocked.append(avatar)


def remember_groups(design, s, rids):
    """图鉴（role_book）：这些角色的角色组记下来（敌方阵营不算）。角色要离开（被吃掉、被解雇）之前调，这样没开过图鉴也不丢。"""
    book = {int(g) for g in s.get("role_book") or []}
    for rid in rids:
        row = design.row("role", rid)
        if row and row["_faction"] == 0:
            book.add(int(row["_roleGroup"]))
    s["role_book"] = sorted(book)


def full_message(text=83):
    """弹一条提示（General 530 ShowMsg，默认文本 83「所持隊員數量達到上限了」）：(模块哈希, u32, strs)。"""
    return C_GENERAL, [[530], [text]], [[]]
