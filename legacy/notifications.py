"""通知（お知らせ / panel_notifier）服务器侧。

wire（PlayerNotification + NotificationRpcReq 反编译考证）：
    客户端 -> 服务器：Sync=1 / Poll=2 / Add=3 / Remove=4 / Read=5
    服务器 -> 客户端：Sync=17 / Result=18 / Empty=19
    Sync 应答 strings[0] = [{"id":N,"read":0|1,"time":T}…]（全量列表）
        （客户端 read==0 进未读列表 → 快速栏未读角标）
    Poll 应答：有变更 -> Result(18) strings[0] = [{"type":1,"id":N,"value":T}…]
        type：1=Add / 2=Remove / 3=Read。Add 时客户端还会进"动作队列" →
        快速栏弹横幅（PanelQuickBar.ShowAction 读 design 的 notification 行）
        无变更 -> Empty(19)，客户端 5 秒后再 poll。
    状态：conn.state["notifications"] = {str(id): {"read":int,"time":int}}
          conn.state["notif_pending"] = [{"type","id","value"}]（临时，不持久化）

用途：成就发奖（achv）在授予时往列表塞 design 行 _achvNotification 的消息
（如 3001→5203001「【実績】「レベル達成 - Ⅰ」報酬が受取可能です。」）——
用户报"成就没同步到通知面板"就是缺这一段（原来 h_notification 回空表）。
"""
import json
import time as _t


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def _store(conn):
    return conn.state.setdefault("notifications", {})


def _persist(conn):
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass


def has(conn, nid):
    return str(int(nid)) in _store(conn)


def add(conn, nid, push=True):
    """加入通知列表。push=True 时排一条 Add 变更（下次 poll 弹横幅+角标）。

    重复 add 幂等（已存在只刷新时间，不重排变更）。返回是否新增。"""
    try:
        nid = int(nid or 0)
    except (TypeError, ValueError):
        return False
    if not nid:
        return False
    st = _store(conn)
    now = int(_t.time())
    fresh = str(nid) not in st
    st[str(nid)] = {"read": 0, "time": now}
    if fresh and push:
        pend = conn.state.setdefault("notif_pending", [])
        pend.append({"type": 1, "id": nid, "value": now})
    if fresh:
        _persist(conn)
        _log("> [通知] 新增 %s%s" % (nid, "（待 poll 弹出）" if push else ""))
    return fresh


def remove(conn, nid, push=True):
    """移出通知列表（客户端领取后发 Remove=4）。返回是否移除。"""
    try:
        nid = int(nid or 0)
    except (TypeError, ValueError):
        return False
    st = _store(conn)
    if str(nid) not in st:
        return False
    del st[str(nid)]
    if push:
        pend = conn.state.setdefault("notif_pending", [])
        pend.append({"type": 2, "id": nid, "value": 0})
    _persist(conn)
    _log("> [通知] 移除 %s" % nid)
    return True


def mark_read(conn, nids):
    """标记已读（客户端 Read=5）。返回标记数量。"""
    st = _store(conn)
    n = 0
    for raw in nids or []:
        try:
            i = str(int(raw))
        except (TypeError, ValueError):
            continue
        rec = st.get(i)
        if rec and int(rec.get("read") or 0) == 0:
            rec["read"] = 1
            n += 1
    if n:
        _persist(conn)
    return n


def sync_json(conn):
    """Sync(17) 的全量列表 json。"""
    st = _store(conn)
    return json.dumps([{"id": int(k), "read": int(v.get("read") or 0),
                        "time": int(v.get("time") or 0)}
                       for k, v in st.items()],
                      ensure_ascii=False, separators=(",", ":"))


def poll_json(conn):
    """Poll(2) 的变更 json；无变更返回 None（调用方回 Empty=19）。"""
    pend = conn.state.get("notif_pending") or []
    if not pend:
        return None
    conn.state["notif_pending"] = []
    return json.dumps(pend, ensure_ascii=False, separators=(",", ":"))
