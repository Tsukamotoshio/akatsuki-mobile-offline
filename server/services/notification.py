"""通知列表的增删（存档键 notifications {id: {"read": 0/1, "time": 秒}}）和更新消息。协议说明在 modules/notification。纯函数，返回变更列表。"""
import json

KEY, SYNCED = "notifications", "_notif_synced"        # SYNCED：本次连接客户端已发过通知同步（不落盘），之前的变更只记录不推
SYNC_REPLY, UPDATE = 17, 18
T_ADD, T_REMOVE, T_READ = 1, 2, 3


def sync_json(st):
    return json.dumps([{"id": int(k), "read": v.get("read", 0), "time": v.get("time", 0)} for k, v in st.items()],
                      separators=(",", ":"))


def add(st, nid, now):
    """已经在列表里就不算新增。"""
    if str(nid) in st:
        return []
    st[str(nid)] = {"read": 0, "time": now}
    return [{"type": T_ADD, "id": nid, "value": now}]


def remove(st, nid):
    if st.pop(str(nid), None) is None:
        return []
    return [{"type": T_REMOVE, "id": nid, "value": 0}]


def read(st, nids, now):
    changes = []
    for nid in nids:
        rec = st.get(str(nid))
        if rec and not rec.get("read"):
            rec["read"] = 1
            changes.append({"type": T_READ, "id": nid, "value": now})
    return changes


def update_json(changes):
    return json.dumps(changes, separators=(",", ":"))
