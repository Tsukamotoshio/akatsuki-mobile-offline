# -*- coding: utf-8 -*-
"""好友系统（A 方案：真好友，2026-11-02）。

背景：原来 273（好友列表）把全服玩家直接当好友下发（好友共斗的临时方案），
客户端上限 50，列表永远是 50/50；而 338/339/340/341/342/353/354/355
这些加删好友指令服务器全都没处理，删了下次同步又回来。

本模块只处理在线/开发多账号（SC.ONLINE or SC.DEV_MULTI）；离线/单人开发
由 handlers.h_friend 走旧逻辑（空列表 + 机器人支援），行为不变。

协议（客户端 FriendRpcServerCmd / FriendRpcClientCmd）：
  上行 273 friends           -> 529（好友 JSON + tag 桶：friend/apply/waiting）
  上行 274 block_list        -> 530（黑名单 JSON）
  上行 338 invite(uid)        -> 对方 546（邀请通知）；双方 529 刷新
  上行 339 accept(uid)        -> 547 ["1"]
  上行 340 reject(uid)        -> 548
  上行 341 remove(uid)        -> 544
  上行 342 queryfriend(name)  -> 593（Friend JSON 或 "NIL"）
  上行 353 set_block(uid)     -> 530
  上行 354 remove_block(uid)  -> 530
  上行 355 cancel(uid)        -> 双方 529 刷新

存档键（quests.SAVE_KEYS）：
  friends          已互为好友的 uid
  friend_apply_in  收到的申请（tag "apply"）
  friend_apply_out 发出的申请（tag "waiting"）
  friend_block     黑名单

注意：338 在客户端既用于"加好友申请"，也用于副本结算后的"邀请好友"
（UIDungeonCompleteFriend.onClick_Invite），本模块统一按好友申请处理。
"""
import helpers as HP
import rpc_ids as R
import server_config as SC
import sessions as S

HANDLED = frozenset((273, 274, 338, 339, 340, 341, 342, 353, 354, 355))

FRIEND_LIMIT = 50
ERR_FRIEND_FULL = 135      # 客户端文本：好友已满
ERR_NOT_FOUND = 139        # 客户端文本：找不到玩家


def enabled():
    """真好友系统只在线上/开发多账号启用；离线保持旧行为。"""
    return bool(SC.ONLINE or SC.DEV_MULTI)


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def _uid(conn):
    uid = getattr(conn, "account_uid", None)
    if not uid:
        try:
            uid = conn.state.get("account_uid")
        except Exception:
            uid = None
    return str(uid) if uid else ""


def _list(value):
    if isinstance(value, (list, tuple)):
        return [str(x) for x in value if str(x or "").strip()]
    return []


def _add(state, key, uid):
    items = _list(state.get(key))
    if uid not in items:
        items.append(uid)
    state[key] = items


def _drop(state, key, uid):
    state[key] = [x for x in _list(state.get(key)) if x != uid]


def _read(uid):
    """读某玩家的好友账本：在线连接直接读内存，离线读存档。"""
    conn = S.find(uid)
    if conn is not None:
        return getattr(conn, "state", {}) or {}
    return HP.load_state(uid) or {}


def _mutate(uid, fn):
    """改某玩家的好友账本：在线改内存并落盘，离线加锁读改写存档。"""
    conn = S.find(uid)
    if conn is not None:
        fn(conn.state)
        try:
            conn.flush_save()
        except Exception:
            pass
        return conn
    HP.update_state_for_uid(uid, fn)
    return None


def _persist(conn):
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass


def _push(conn, cmd, strings):
    """S_FRIEND 下行：uint32[0]=cmd + 两个 string 桶（客户端无条件 pop）。"""
    if conn is None:
        return
    try:
        conn.push(R.C_FRIEND, uint32=[[int(cmd)], []],
                  strings=[list(strings[0]), list(strings[1])])
    except Exception:
        pass


def _error(conn, text_id):
    _push(conn, 65535, [[str(int(text_id))], []])


def _payload(conn):
    """好友/申请/待处理三段合成 529 的两个桶。"""
    jsons = []
    tags = []
    st = getattr(conn, "state", {}) or {}
    for key, tag in (("friends", "friend"),
                     ("friend_apply_in", "apply"),
                     ("friend_apply_out", "waiting")):
        for uid in _list(st.get(key)):
            entry = HP.find_player(uid)
            if not entry:
                continue
            jsons.append(HP.friend_json(entry))
            tags.append(tag)
    return jsons, tags


def _block_jsons(conn):
    out = []
    st = getattr(conn, "state", {}) or {}
    for uid in _list(st.get("friend_block")):
        entry = HP.find_player(uid)
        if entry:
            out.append(HP.friend_json(entry))
    return out


def _push_friends(conn):
    jsons, tags = _payload(conn)
    _push(conn, 529, [jsons, tags])


def _sync_full(conn):
    """273 的完整应答（保持旧行为：顺带补 530/528 两个空应答）。"""
    _push_friends(conn)
    _push(conn, 530, [_block_jsons(conn), []])
    _push(conn, 528, [[], ["[]"]])


def _make_friends(conn, target):
    """互加好友；任一方满 50 返回 False。"""
    me = _uid(conn)
    if not me or not target or target == me:
        return False
    if len(_list(conn.state.get("friends"))) >= FRIEND_LIMIT:
        return False
    if len(_list(_read(target).get("friends"))) >= FRIEND_LIMIT:
        return False
    _add(conn.state, "friends", target)
    _drop(conn.state, "friend_apply_in", target)
    _drop(conn.state, "friend_apply_out", target)

    def _other(st):
        _add(st, "friends", me)
        _drop(st, "friend_apply_in", me)
        _drop(st, "friend_apply_out", me)

    tc = _mutate(target, _other)
    _persist(conn)
    _push_friends(conn)
    if tc is not None:
        _push_friends(tc)
    _log("> [好友] %s <-> %s 成为好友（%d 人）"
         % (me, target, len(_list(conn.state.get("friends")))))
    return True


def apply_friend(conn, target):
    me = _uid(conn)
    target = str(target or "").strip()
    if not me or not target or target == me:
        return
    if target in _list(conn.state.get("friends")):
        return
    entry = HP.find_player(target)
    if entry is None:
        _error(conn, ERR_NOT_FOUND)
        return
    if len(_list(conn.state.get("friends"))) >= FRIEND_LIMIT:
        _error(conn, ERR_FRIEND_FULL)
        return
    # 对方已经申请过我 -> 直接互加
    if me in _list(_read(target).get("friend_apply_out")):
        if not _make_friends(conn, target):
            _error(conn, ERR_FRIEND_FULL)
        return
    if target in _list(conn.state.get("friend_apply_out")):
        _push_friends(conn)
        return

    _add(conn.state, "friend_apply_out", target)
    _mutate(target, lambda st: _add(st, "friend_apply_in", me))
    _persist(conn)
    tc = S.find(target)
    if tc is not None:
        _push(tc, 546, [[], []])       # invite 事件：弹新申请提示
        _push_friends(tc)
    _push_friends(conn)
    _log("> [好友] %s 申请加 %s" % (me, target))


def accept_friend(conn, target):
    target = str(target or "").strip()
    if target not in _list(conn.state.get("friend_apply_in")):
        return
    if not _make_friends(conn, target):
        _error(conn, ERR_FRIEND_FULL)
        return
    _push(conn, 547, [["1"], []])


def reject_friend(conn, target):
    me = _uid(conn)
    target = str(target or "").strip()
    if not target:
        return
    if target not in _list(conn.state.get("friend_apply_in")):
        return
    _drop(conn.state, "friend_apply_in", target)
    _mutate(target, lambda st: _drop(st, "friend_apply_out", me))
    _persist(conn)
    _push(conn, 548, [[], []])
    _push_friends(conn)
    tc = S.find(target)
    if tc is not None:
        _push_friends(tc)


def remove_friend(conn, target):
    me = _uid(conn)
    target = str(target or "").strip()
    if not target or target not in _list(conn.state.get("friends")):
        return
    _drop(conn.state, "friends", target)
    _mutate(target, lambda st: _drop(st, "friends", me))
    _persist(conn)
    _push(conn, 544, [[], []])
    _push_friends(conn)
    tc = S.find(target)
    if tc is not None:
        _push_friends(tc)
    _log("> [好友] %s 删除好友 %s" % (me, target))


def cancel_friend(conn, target):
    me = _uid(conn)
    target = str(target or "").strip()
    if not target or target not in _list(conn.state.get("friend_apply_out")):
        return
    _drop(conn.state, "friend_apply_out", target)
    _mutate(target, lambda st: _drop(st, "friend_apply_in", me))
    _persist(conn)
    _push_friends(conn)
    tc = S.find(target)
    if tc is not None:
        _push_friends(tc)


def query_friend(conn, name):
    entry = HP.find_player_by_name(name, exclude_uid=_uid(conn))
    if entry is None:
        _push(conn, 593, [["NIL"], []])
    else:
        _push(conn, 593, [[HP.friend_json(entry)], []])


def set_block(conn, target, blocked):
    me = _uid(conn)
    target = str(target or "").strip()
    if not me or not target or target == me:
        return
    if blocked:
        _add(conn.state, "friend_block", target)
        _drop(conn.state, "friends", target)
        _drop(conn.state, "friend_apply_in", target)
        _drop(conn.state, "friend_apply_out", target)

        def _other(st):
            _drop(st, "friends", me)
            _drop(st, "friend_apply_in", me)
            _drop(st, "friend_apply_out", me)

        tc = _mutate(target, _other)
        _persist(conn)
        if tc is not None:
            _push_friends(tc)
    else:
        _drop(conn.state, "friend_block", target)
        _persist(conn)
    _push(conn, 530, [_block_jsons(conn), []])


def handle(conn, cmd, strs):
    """handlers.h_friend 的在线/开发多账号分支。cmd 已在 HANDLED 内。"""
    cmd = int(cmd)
    arg = strs[0][0] if (strs and strs[0]) else ""
    if cmd == 273:
        _sync_full(conn)
    elif cmd == 274:
        _push(conn, 530, [_block_jsons(conn), []])
    elif cmd == 338:
        apply_friend(conn, arg)
    elif cmd == 339:
        accept_friend(conn, arg)
    elif cmd == 340:
        reject_friend(conn, arg)
    elif cmd == 341:
        remove_friend(conn, arg)
    elif cmd == 342:
        query_friend(conn, arg)
    elif cmd == 353:
        set_block(conn, arg, True)
    elif cmd == 354:
        set_block(conn, arg, False)
    elif cmd == 355:
        cancel_friend(conn, arg)
    else:
        _log("! [好友] 未知 cmd %s %r" % (cmd, arg))
