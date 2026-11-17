"""羁绊存档（kizuna = {主角色 uid: {"members": [成员 uid], "scores": [战力分]}}）的读和清理，不依赖别的服务（角色实例消失时要调）。"""


def members_of(s, uid):
    return list(((s.get("kizuna") or {}).get(uid) or {}).get("members") or [])


def owner_of(s, uid):
    return next((o for o, rec in (s.get("kizuna") or {}).items() if uid in (rec.get("members") or [])), None)


def blocked(s, uid):
    """是别人的成员或自己带着成员（训练 / 觉醒 / 解雇 / 返还 / 继承的素材和对象不能是这样的角色）。"""
    return bool(members_of(s, uid)) or owner_of(s, uid) is not None


def drop(s, uids):
    """这些实例没了 / 关系解除：它们名下的成员清掉，别人名下引用它们的拿掉。"""
    book, gone = s.get("kizuna"), set(uids)
    if not isinstance(book, dict):
        return
    for owner in list(book):
        rec = book[owner]
        kept = [(m, sc) for m, sc in zip(rec.get("members") or [], rec.get("scores") or []) if m not in gone]
        if owner in gone or not kept:
            book.pop(owner)
        else:
            book[owner] = {"members": [m for m, _ in kept], "scores": [sc for _, sc in kept]}


def fields(design, s, uid, by_uid):
    """RoleData 要加的字段（没有羁绊给空字典）。by_uid {uid: 角色 id}。"""
    out = {}
    rec = (s.get("kizuna") or {}).get(uid)
    if rec and rec.get("members"):
        groups = [(design.row("role", by_uid[m]) or {}).get("_roleGroup", 0) for m in rec["members"] if m in by_uid]
        out.update(kizuna_members=list(rec["members"]), kizuna_members_score=list(rec.get("scores") or []), kizuna_members_group_id=groups)
    owner = owner_of(s, uid)
    if owner:
        out["kizuna_assist"] = owner
    return out
