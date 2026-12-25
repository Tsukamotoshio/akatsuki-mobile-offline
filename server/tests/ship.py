"""测试共用：角色在飞行船上的存档。"""


def aboard(*uids, away=False):
    """uids 都在 1 号舱；away：在遠征。"""
    cabin = {"cabin_id": 1, "origin_id": 1, "slot_id": 1, "level": 1, "crew": list(uids), "tech": [], "produce_line": {}}
    return {"rank": 0, "cabins": {"1": cabin}, "storage": {}, "unlocked": [], "expeditions": {"1": {"members": list(uids)}} if away else {}}
