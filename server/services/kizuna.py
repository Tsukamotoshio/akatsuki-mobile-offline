"""羁绊（角色身上挂别的角色当成员，拿属性加成和羁绊技能）的规则。纯数据，不改存档。

规则来自 PC 源码（KizunaRule、PlayerRole 的 Kizuna 相关函数、RoleData.GetRoleScore；手游同名类的签名一致），
依据见本地 docs/mobile/07-进度与实施手册.md 附录 J.3：
  - 能挂几个成员：kizuna_unlock 表按主角色的稀有度给（_unlockCount）。
  - 谁能当成员（KizunaRule.CheckIsFiltered）：不在队伍里、不是主角色自己、和主角色不是同一个角色组、不是非常规角色、
    自己没有挂成员、没有挂在别的角色身上；成员之间也不能是同一个角色组。
  - 成员的战力分 = floor((最大 HP × 4 + STR × 10 + ATS × 10 + DEF × 5 + ADF × 5) × SPD ÷ 200)，用成员的最终能力值。
    服务器在应答里把每个成员的分数和角色组发给客户端，客户端按分数查 kizuna_base_addition 算加成；
    分数要和客户端自己算的预览一致，所以能力值得用和客户端一样的算法（services/battle/hero.py）。
  - 生效的羁绊：主角色的角色组在 kizuna_group 里列出的各个羁绊（kizuna 行），行里要求的角色组（_roleGroup 里非 0 的）
    都在「主角色 + 成员」里就生效，给 _skillId。加成怎么叠是客户端算的，服务器不用管。

角色用字典传：{"uid", "id", "in_team", "members": [成员 uid], "owner": 挂在谁身上的 uid 或 None}。
"""
OK, IN_TEAM, SELF, SAME_GROUP, NON_REGULAR, HAS_MEMBERS, TAKEN, DUPLICATE, FULL, UNKNOWN = range(10)


def slots(design, rarity):
    """这个稀有度的角色能挂几个成员。"""
    return next((r["_unlockCount"] for r in design.table("kizuna_unlock").values() if r["_roleRarity"] == rarity), 0)


def score(attrs):
    """战力分。attrs 是最终能力值 {"hp", "str", "ats", "def", "adf", "spd"}，都是取整之后的整数（客户端全程整数运算）。"""
    return (attrs["hp"] * 4 + attrs["str"] * 10 + attrs["ats"] * 10 + attrs["def"] * 5 + attrs["adf"] * 5) * attrs["spd"] // 200


def check_members(design, owner, members):
    """owner 的成员换成 members（角色字典的列表）行不行：返回 (OK, None) 或 (原因, 出问题的成员 uid)。"""
    orow = design.row("role", owner["id"])
    if not orow:
        return UNKNOWN, owner["uid"]
    if orow["_nonRegular"] or owner.get("owner"):                   # 非常规角色、已经挂在别人身上的角色不能有成员
        return (NON_REGULAR if orow["_nonRegular"] else TAKEN), owner["uid"]
    if len(members) > slots(design, orow["_rarity"]):
        return FULL, None
    groups = set()
    for m in members:
        row = design.row("role", m["id"])
        reason = (UNKNOWN if not row else SELF if m["uid"] == owner["uid"] else IN_TEAM if m.get("in_team")
                  else SAME_GROUP if row["_roleGroup"] == orow["_roleGroup"] else NON_REGULAR if row["_nonRegular"]
                  else HAS_MEMBERS if m.get("members") else TAKEN if m.get("owner") not in (None, "", owner["uid"])
                  else DUPLICATE if row["_roleGroup"] in groups else OK)
        if reason != OK:
            return reason, m["uid"]
        groups.add(row["_roleGroup"])
    return OK, None


def active(design, owner_id, member_ids):
    """生效的羁绊：[(kizuna 行号, 技能 id)]。"""
    return unlocked(design, design.row("role", owner_id)["_roleGroup"], [design.row("role", i)["_roleGroup"] for i in member_ids])


def unlocked(design, group, members):
    """同上，给的是角色组。"""
    have = {group, *members}
    listed = next((r["_kizunaIDs"] for r in design.table("kizuna_group").values() if r["_roleGroupID"] == group), [])
    out = []
    for kid in listed:
        row = design.row("kizuna", kid)
        if row and all(g in have for g in row["_roleGroup"] if g):
            out.append((kid, row["_skillId"]))
    return out


# ---- 存档和改存档（3d）----
# 存档键 kizuna = {主角色 uid: {"members": [成员 uid], "scores": [成员战力分]}}（分数是设成员那一刻算的，和客户端预览一致；
# 成员之后升级不重算，要重新设一次，和客户端行为一致：它只在收到应答时按服务器给的分数更新）。
# RoleData 里：主角色 kizuna_members / kizuna_members_score / kizuna_members_group_id；成员 kizuna_assist = 主角色 uid。
import json                                                          # noqa: E402

from . import airship as AS                                         # noqa: E402
from . import team as TM                                            # noqa: E402
from .kizuna_book import blocked, drop, fields, members_of, owner_of  # noqa: E402,F401
from .role_data import instances                                     # noqa: E402
from .role_training import Failed                                    # noqa: E402

MODIFY_REPLY, RELATION_REPLY = 524, 523


def set_members(design, s, owner_uid, member_uids, attrs_of):
    """268 换成员。attrs_of(uid, rid) → 最终能力值 {"hp","str","ats","def","adf","spd"}（没算出来给 None）。
    返回 {"uid", "old": […], "new": […], "scores": […], "groups": […]}；不行抛 Failed。"""
    by_uid = {u: rid for _, u, rid in instances(s)}
    if owner_uid not in by_uid or len(set(member_uids)) != len(member_uids) or any(m not in by_uid for m in member_uids):
        raise Failed("角色不存在或重复")
    if owner_uid in AS.away(s):
        raise Failed("主角色在遠征")
    teamed = TM.positions(s)

    def view(uid):
        return {"uid": uid, "id": by_uid[uid], "in_team": uid in teamed,
                "members": members_of(s, uid), "owner": owner_of(s, uid)}
    reason, bad = check_members(design, view(owner_uid), [view(m) for m in member_uids])
    if reason != OK:
        raise Failed("成员不合格：原因 %d，%s" % (reason, bad))
    scores = []
    for m in member_uids:
        attrs = attrs_of(m, by_uid[m])
        if attrs is None:
            raise Failed("算不出成员 %s 的能力值" % m)
        scores.append(score(attrs))
    old = members_of(s, owner_uid)
    book = s.setdefault("kizuna", {})
    if member_uids:
        book[owner_uid] = {"members": list(member_uids), "scores": scores}
    else:
        book.pop(owner_uid, None)
    groups = [design.row("role", by_uid[m])["_roleGroup"] for m in member_uids]
    return {"uid": owner_uid, "old": old, "new": list(member_uids), "scores": scores, "groups": groups}


def modify_json(result):
    return json.dumps({"role_uid": result["uid"], "old_members": result["old"], "new_members": result["new"],
                       "score_list": result["scores"], "group_id_list": result["groups"]}, separators=(",", ":"))
