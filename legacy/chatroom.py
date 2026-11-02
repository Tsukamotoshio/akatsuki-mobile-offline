# -*- coding: utf-8 -*-
"""聊天室 / 通信室（飞行船ブリッジ → panel_telegram）。

2026-10-27 用户第 4 条「飞行船的通信室功能修复」。

通信室 = 飞行船舰桥（panel_bridge）右上角的 telegram 按钮 → `panel_telegram`
（反编译 PanelBridge.telegram L279963）。客户端协议走 PlayerChatRoom
（ServerCmd 273-339 / ClientCmd 528-769，见 Assembly-CSharp L320085）。
此前服务器只实现了公屏 338/339，其余命令全部无回包 →
面板打开后搜索列表空、创建/加入/聊天全部无反应。

本模块是**离线单人**的聊天室服务：
  * 内置 3 个 NPC 公共房间（搜索页有内容）；
  * 创建 / 搜索 / 加入 / 退出 / 解散 / 编辑 / 成员列表 / 房间聊天；
  * 私聊（336/337）回声；
  * 公屏 338/339 仍由 handlers.h_chatroom 处理。
房间和消息存在 servers/chatroom_state.json（会话重启后仍在）。
"""
import json
import os
import threading
import time

import rpc_ids as R

_HERE = os.path.dirname(os.path.abspath(__file__))
try:
    import server_config as _SC
    _STORE = (os.path.join(_SC.WORLD_DIR, "chatroom_state.json")
              if _SC.ONLINE else os.path.join(_HERE, "chatroom_state.json"))
except Exception:
    _STORE = os.path.join(_HERE, "chatroom_state.json")

# 服务器 → 客户端
SYNC = 528
CREATE = 529
APPLY_PRIVATE = 530
JOIN_PUBLIC = 531
CHECK_TARGET = 536
KICK_TARGET = 537
DISBAND_TARGET = 544
SEARCH = 560
TAG_SEARCH = 561
MEMBERS = 562
EDIT = 563
APPLY_MSG = 576
JOIN_MSG = 577
KICK_MSG = 578
REFUSE_MSG = 579
CHAT_TARGET = 580
PRIVATE_MSG = 768
PUBLIC_LIST = 769
ERROR = 65535

# 房间类型（客户端 enum RoomType）：0=解散 / 1=Private（申请制） /
# 2=Protect（密码）/ 3=Public（公开）
ROOM_PRIVATE, ROOM_PROTECT, ROOM_PUBLIC = 1, 2, 3

# 创建费用（客户端 CostValue：100,000 米拉 + 設立許可書 item 5 + Lv17）
CREATE_MIRA = 100000
CREATE_ITEM = 5
CREATE_LV = 17

_ROOMS = {}
_MSGS = {}
_SEQ = [0]
_LOADED = [False]
_LOCK = threading.RLock()


def handle(conn, cmd, u32, s32, strs):
    """串行化房间表操作（多账号同时建房/发消息）。"""
    with _LOCK:
        return _handle(conn, cmd, u32, s32, strs)

# 2026-10-27 用户第 1 条：**删除 NPC 房间**——通信室只显示玩家自己建的房间。
# （旧版会自动播种 3 个机器人公共房；已在 _load 里做一次清理迁移。）
_NPC_NAMES = {"robot01": "カイト", "robot02": "ミオ", "robot03": "ユウキ",
              "robot04": "セラ"}


def _purge_npc_rooms():
    """删掉旧版播种/玩家残留的 NPC 房间（2026-10-27 用户第 1 条）。"""
    changed = False
    for rid, room in list(_ROOMS.items()):
        owner = str(room.get("owner_uid") or "")
        if str(rid).startswith("npc-room-") or owner in _NPC_NAMES:
            _ROOMS.pop(rid, None)
            _MSGS.pop(rid, None)
            changed = True
    return changed


def _load():
    if _LOADED[0]:
        return
    _LOADED[0] = True
    try:
        with open(_STORE, encoding="utf-8") as f:
            d = json.load(f)
        _ROOMS.update(d.get("rooms") or {})
        _MSGS.update(d.get("msgs") or {})
        _SEQ[0] = int(d.get("seq") or 0)
    except (OSError, ValueError):
        pass
    # NPC 房间一律删除；删过就落盘（只留玩家自己的房间）
    if _purge_npc_rooms():
        _save()


def _save():
    try:
        tmp = _STORE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"rooms": _ROOMS, "msgs": _MSGS, "seq": _SEQ[0]},
                      f, ensure_ascii=False, indent=1)
        os.replace(tmp, _STORE)
    except OSError:
        pass


def _npc_member(uid):
    return {"uid": uid, "playername": _NPC_NAMES.get(uid, uid),
            "teamname": "", "alv": 1, "context": "", "updatetime": 0,
            "rid": 302, "rlv": 1, "ptype": 0, "pid": ""}


def _player_member(conn):
    name = str(conn.state.get("player_name") or "Player")
    rid, lv = 201, 1
    try:
        dep = list(conn.state.get("deploy") or [])
        if dep:
            rid = int(dep[0])
            lv = int((conn.state.get("role_lv") or {}).get(
                "role-local-%s" % rid, {}).get("lv") or 1)
    except (TypeError, ValueError):
        pass
    return {"uid": _player_uid(conn), "playername": name, "teamname": "",
            "alv": 1, "context": "", "updatetime": int(time.time()),
            "rid": int(rid), "rlv": int(lv), "ptype": 0, "pid": ""}


def _player_uid(conn):
    """本地玩家的聊天 UID。没有账号 UID → 用名字生成稳定串。"""
    uid = conn.state.get("player_uid") or conn.state.get("chat_uid")
    if uid:
        return str(uid)
    name = str(conn.state.get("player_name") or "Player")
    uid = "uid-local-%08x" % (abs(hash(name)) & 0xFFFFFFFF)
    conn.state["chat_uid"] = uid
    return uid


def _player_name(conn):
    return str(conn.state.get("player_name") or "Player")


def _room_json(room):
    return {
        "rid": room["rid"], "uid": room["uid"], "name": room["name"],
        "owner_name": room["owner_name"], "type": int(room["type"]),
        "tag": int(room["tag"]), "ad_text": room.get("ad_text") or "",
        "comment": room.get("comment") or "",
        "member_count": len(room.get("members") or {}),
        "updatetime": int(room.get("updatetime") or 0),
        "ptype": int(room.get("ptype") or 0), "pid": room.get("pid") or "",
    }


def _member_json(m):
    return {"uid": m.get("uid") or "", "playername": m.get("playername") or "",
            "teamname": m.get("teamname") or "", "alv": int(m.get("alv") or 1),
            "context": m.get("context") or "",
            "updatetime": int(m.get("updatetime") or 0),
            "rid": int(m.get("rid") or 201), "rlv": int(m.get("rlv") or 1),
            "ptype": int(m.get("ptype") or 0), "pid": m.get("pid") or ""}


def _push(conn, cmd, ints=None, strs=None):
    conn.push(R.C_CHATROOM, uint32=[[int(cmd)], [int(x) for x in (ints or [])]],
              strings=[list(strs or [])])


def _err(conn, text_id):
    _push(conn, ERROR, [int(text_id)], [])


def _msg(conn, channel, name, uid, text, ptype=0, pid=""):
    """一条聊天消息：推 580（房间）或 768（私聊）。"""
    t = int(time.time())
    if channel.startswith("rid:"):
        rid = channel[4:]
        log = _MSGS.setdefault(rid, [])
        if log and t <= int(log[-1].get("time") or 0):
            t = int(log[-1]["time"]) + 1
        log.append({"uid": uid, "ptype": int(ptype), "pid": pid, "msg": text,
                    "name": name, "time": t, "bbcode": "[FFFFFF]"})
        del log[:-200]
        _push(conn, CHAT_TARGET, [int(ptype)], [rid, uid, name, text, pid])
        _save()
    else:
        _push(conn, PRIVATE_MSG, [int(ptype)], [name, uid, text, pid])


def _find_room(rid=None, uid=None):
    if rid and rid in _ROOMS:
        return _ROOMS[rid]
    if uid:
        for r in _ROOMS.values():
            if r.get("uid") == uid:
                return r
    return None


def _is_member(room, uid):
    return bool(room) and uid in (room.get("members") or {})


def _handle(conn, cmd, u32, s32, strs):
    """PlayerChatRoomServerCmd 入口（u32[0]=cmd / u32[1]=参数）。"""
    _load()
    args = list(u32[1]) if len(u32) > 1 else []
    ss = list(strs[0]) if strs and strs[0] else []
    uid = _player_uid(conn)
    name = _player_name(conn)
    if cmd == 273:                       # create
        rtype = int(args[0]) if args else ROOM_PUBLIC
        tag = int(args[1]) if len(args) > 1 else 0
        rname = ss[0] if ss else ""
        comment = ss[1] if len(ss) > 1 else ""
        ad = ss[2] if len(ss) > 2 else ""
        pwd = ss[3] if len(ss) > 3 else ""
        try:
            lv = int(conn.state.get("player_lv") or 1)
        except (TypeError, ValueError):
            lv = 1
        if not rname:
            return _err(conn, 7010)
        if lv < CREATE_LV:
            return _err(conn, 7018)
        import currency as C
        if int(C.get(conn, 16)) < CREATE_MIRA:
            return _err(conn, 7018)
        # 扣费：米拉必扣；設立許可書有就扣 1，没有不阻塞（离线档常见）。
        if not C.spend(conn, [(16, CREATE_MIRA)]):
            return _err(conn, 7018)
        try:
            import items as _IT
            if _IT.count(conn, CREATE_ITEM) > 0:
                _IT.take(conn, CREATE_ITEM, 1)
        except Exception:
            pass
        _SEQ[0] += 1
        rid = "rid-%06d" % _SEQ[0]
        room = {
            "rid": rid, "uid": "roomuid-%06d" % _SEQ[0], "name": rname,
            "owner_uid": uid, "owner_name": name, "type": rtype, "tag": tag,
            "comment": comment, "ad_text": ad, "updatetime": int(time.time()),
            "ptype": 0, "pid": "", "members": {uid: _player_member(conn)},
            "applys": {}, "password": pwd,
        }
        _ROOMS[rid] = room
        _save()
        _push(conn, CREATE, [], [json.dumps(_room_json(room), ensure_ascii=False)])
        return
    if cmd == 274:                       # apply follow（私密房间申请）
        apply = int(args[0]) if args else 0
        rid = ss[0] if ss else ""
        room = _find_room(rid=rid) or _find_room(uid=(ss[1] if len(ss) > 1 else ""))
        if not room:
            return _err(conn, 7108)
        if apply:
            room.setdefault("members", {})[uid] = _player_member(conn)
            room["updatetime"] = int(time.time())
            _save()
            _push(conn, APPLY_PRIVATE, [1],
                  [json.dumps(_room_json(room), ensure_ascii=False)])
        else:
            (room.get("members") or {}).pop(uid, None)
            _save()
            _push(conn, APPLY_PRIVATE, [0], [rid])
        return
    if cmd == 275:                       # join public
        rid = ss[0] if ss else ""
        room = _find_room(rid=rid) or _find_room(uid=(ss[1] if len(ss) > 1 else ""))
        if not room:
            return _err(conn, 7108)
        pwd = ss[2] if len(ss) > 2 else ""
        if int(room.get("type") or 0) == ROOM_PRIVATE:
            return _err(conn, 7018)      # 私密房要走申请
        if room.get("password") and pwd != room["password"]:
            return _err(conn, 7018)
        room.setdefault("members", {})[uid] = _player_member(conn)
        room["updatetime"] = int(time.time())
        _save()
        _push(conn, JOIN_PUBLIC, [],
              [json.dumps(_room_json(room), ensure_ascii=False)])
        return
    if cmd == 276:                       # apply check（房主审批）
        check = int(args[0]) if args else 0
        rid = ss[0] if ss else ""
        target = ss[1] if len(ss) > 1 else ""
        room = _find_room(rid=rid)
        if not room:
            return _err(conn, 7108)
        if check == 1:
            room.setdefault("members", {})[target] = _npc_member(target) \
                if target.startswith("robot") else _player_member(conn)
            room.get("applys", {}).pop(target, None)
            _save()
            _push(conn, APPLY_MSG, [1],
                  [rid, json.dumps(_member_json(room["members"][target]),
                                   ensure_ascii=False)])
        else:
            room.get("applys", {}).pop(target, None)
            _save()
            _push(conn, REFUSE_MSG, [], [rid, target])
        return
    if cmd == 277:                       # kick member
        rid = ss[0] if ss else ""
        target = ss[1] if len(ss) > 1 else ""
        room = _find_room(rid=rid)
        if not room:
            return _err(conn, 7108)
        (room.get("members") or {}).pop(target, None)
        _save()
        _push(conn, KICK_TARGET, [], [rid, target])
        return
    if cmd == 278:                       # quit room
        rid = ss[0] if ss else ""
        room = _find_room(rid=rid)
        if not room:
            return _err(conn, 7108)
        if room.get("owner_uid") == uid:
            _ROOMS.pop(rid, None)
            _MSGS.pop(rid, None)
            _save()
            return _push(conn, DISBAND_TARGET, [], [rid])
        (room.get("members") or {}).pop(uid, None)
        _save()
        _push(conn, 534, [], [rid])
        return
    if cmd == 279:                       # disband room
        rid = ss[0] if ss else ""
        _ROOMS.pop(rid, None)
        _MSGS.pop(rid, None)
        _save()
        _push(conn, DISBAND_TARGET, [], [rid])
        return
    if cmd == 304:                       # search by room id
        rid = ss[0] if ss else ""
        room = _find_room(rid=rid)
        if room:
            _push(conn, SEARCH, [], [json.dumps(_room_json(room),
                                                ensure_ascii=False)])
        else:
            _push(conn, SEARCH, [], [""])
        return
    if cmd == 305:                       # tag search（打开通信室时的列表）
        tag = int(args[0]) if args else 0
        page = int(args[1]) if len(args) > 1 else 0
        rooms = [r for r in _ROOMS.values()
                 if not tag or int(r.get("tag") or 0) == tag]
        rooms.sort(key=lambda r: int(r.get("updatetime") or 0), reverse=True)
        page_size = 4
        chunk = rooms[page * page_size:(page + 1) * page_size]
        _push(conn, TAG_SEARCH, [len(rooms)],
              [json.dumps(_room_json(r), ensure_ascii=False) for r in chunk])
        return
    if cmd == 306:                       # members
        rid = ss[0] if ss else ""
        room = _find_room(rid=rid) or _find_room(uid=rid)
        if not room:
            _push(conn, MEMBERS, [1], [rid])
            return
        _push(conn, MEMBERS, [1],
              [room["rid"]] + [json.dumps(_member_json(m), ensure_ascii=False)
                               for m in (room.get("members") or {}).values()])
        return
    if cmd == 307:                       # apply list
        rid = ss[0] if ss else ""
        room = _find_room(rid=rid) or _find_room(uid=rid)
        if not room:
            _push(conn, MEMBERS, [0], [rid])
            return
        _push(conn, MEMBERS, [0],
              [room["rid"]] + [json.dumps(_member_json(m), ensure_ascii=False)
                               for m in (room.get("applys") or {}).values()])
        return
    if cmd == 308:                       # edit room
        typ = int(args[0]) if args else 0
        rid = ss[0] if ss else ""
        text = ss[1] if len(ss) > 1 else ""
        room = _find_room(rid=rid)
        if not room:
            return _err(conn, 7108)
        if typ == 1:
            room["name"] = text
        elif typ == 2:
            room["ad_text"] = text
        elif typ == 3:
            room["comment"] = text
        room["updatetime"] = int(time.time())
        _save()
        _push(conn, EDIT, [typ], [rid, text])
        return
    if cmd == 324:                       # room chat
        rid = ss[0] if ss else ""
        text = ss[1] if len(ss) > 1 else ""
        room = _find_room(rid=rid)
        if not room:
            return _err(conn, 7108)
        if text:
            _msg(conn, "rid:" + rid, name, uid, text)
        return
    if cmd == 336:                       # private message by name
        text = ss[0] if ss else ""
        target = ss[1] if len(ss) > 1 else ""
        if text:
            _msg(conn, "private", target, "", text)
        return
    if cmd == 337:                       # private message by uid
        target_uid = ss[0] if ss else ""
        text = ss[1] if len(ss) > 1 else ""
        target_name = _NPC_NAMES.get(target_uid, target_uid)
        if text:
            _msg(conn, "private", target_name, target_uid, text)
        return
    # 338/339 公屏由 handlers.h_chatroom 处理
