"""角色实例的增减：发角色、加複製体、消耗一只。只改传进来的存档字典 s（键见 services/role_data），不推送；
推送和旧实现的连带动作（成就、等级同步、默认石英）由调用方做。modules/role 重新导出这些名字。

原版规则：
  - 角色栏：本体和複製体每只占一格，上限 = 50 + 已扩充数（role_max_extra）。满了不发，提示文本 83
    （General 530 ShowMsg：u32 [530, 文本 id]，客户端 ShowConfirmMsg；PC 版没有这条，旧实现用的触发器 59990 是 PC 补丁，手游没有）。
    剧情固定加入的角色（story）不查栏位，免得卡主线（2026-11-01 用户定）。
  - 新获得的本体从干净状态开始：清掉同 uid 残留的等级、潜在力、运气、导力器、穿着的装备、锁定，和按角色记的装备强化。
    战技的换装按角色组共享（客户端 GetCraft(CraftGroup)），不清。
  - 已有的角色再获得 → 加複製体（uid role-local-<id>#<序号>，序号 role_dupe_serial 单调递增、不重用）。
  - 消耗只删指定的那只；本体没了但複製体还在 → 记 role_base_gone，不把複製体升成本体；最后一只没了 → 角色整个移除。
  - 实例有增减就记 _orbment_dirty：下一次 513 后补发导力器同步（新实例没有导力器条目时客户端面板不切换）。
"""
from .role_data import STARTER_ROLES, base_uid, instances, owned_roles

BASE_MAX, EXTRA_MAX = 50, 950
TEAM_SIZE = 4
NEW, OWNED, FULL = "new", "owned", "full"


def capacity(s):
    return BASE_MAX + int(s.get("role_max_extra") or 0)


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


def grant(s, rid, story=False):
    """发一个新角色的本体。已经有了给 OWNED（调用方改加複製体），栏位满给 FULL（什么都不改）。
    story：剧情固定加入，不查栏位，并编进出战队伍（还有空位的话）。"""
    owned = s.setdefault("roles_owned", list(STARTER_ROLES))
    if rid in owned:
        return OWNED
    if not story and slots_left(s) <= 0:
        return FULL
    mine, overrides = "role-local-%d" % rid, s.setdefault("role_uid_override", {})
    previous = base_uid(s, rid)
    for other in [k for k, v in overrides.items() if v == mine]:
        overrides.pop(other)                             # 觉醒后的旧形态还占着这个 uid：还给它自己的默认 uid
    overrides.pop(str(rid), None)
    _drop(s, ("role_lv", "role_attr_bonus", "role_luck", "orbments", "equip_items"), mine, previous)
    _drop(s, ("equip_lv", "equip_ovr", "role_dupes"), str(rid))
    _remove_all(s.get("role_base_gone"), str(rid))
    _remove_all(s.get("role_locked"), mine)
    for key in ("deploy", "team_sub"):                   # 旧队伍里残留的这个角色先拿掉
        _remove_all(s.get(key), rid)
    owned.append(rid)
    if story:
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
        added.append(new)
    if added:
        _dirty(s)
    return added


def _forget_instance(s, uid):
    """实例没了：等级、潜在力、锁定、编成里的 uid。导力器记录留给调用方（解雇要先把石英还回背包）。"""
    _drop(s, ("role_lv", "role_attr_bonus", "role_luck"), uid)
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
