"""星盘存档（star_plates）的清理，不依赖别的服务（角色实例消失时要调）。"""


def unlink(s, uids):
    """这些角色实例没了：它们的星盘去掉，镶在上面的星石解除镶嵌（星石回到没镶嵌的状态，可以再镶、可以当强化素材）。"""
    gone = set(uids)
    for uid in gone:
        (s.get("star_plates") or {}).pop(uid, None)
    for rec in (s.get("items") or {}).values():
        ss = (rec.get("attr") or {}).get("star_stone")
        if isinstance(ss, dict) and ss.get("insert_plate_role_uid") in gone:
            ss["insert_plate_role_uid"] = ""
