# -*- coding: utf-8 -*-
"""好友共斗：私设活动副本房间 + 邮件邀请（2026-10-31）。

客户端原生链路（反编译实锤）：
    PanelCampaign ホスト页 -> CreatePrivateEventReq(23)
    邮件 format 31（mail 表 _type=2，活動邀請信）未读时显示「参加」
    -> JoinPrivateEventReq(33) -> PrivateEventListReq(19)
    -> 进入 instance 110（計略の森）的 section。

本模块只负责服务端房间账本 / 邮件 / 成员校验；战斗仍走现有 dungeon。
⚠️ 客户端没有“同场双人各控一队”的协议：这是同一活动房间、各自打各自的
副本（异步共斗），不是同屏实时战斗。
"""
import json
import os
import threading
import time
import uuid

import event_dungeon as ED
import helpers as HP
import items as IT
import rpc_ids as R
import save_store as SS
import server_config as SC
import sessions as S


MAX_MEMBERS = 4              # 房主 + 3 名好友
MAX_INVITES = 3
ROOM_TTL_SECONDS = int(os.environ.get(
    "AKATSUKI_PRIVATE_EVENT_TTL", str(7 * 86400)))
MAILBOX_CAP = 100
# class 10 的挑戦状 -> 设计表 event_dungeon id
PRIVATE_TICKETS = {135: 10, 136: 11}

_DB_LOCK = threading.RLock()
_DB = None
_DB_PATH = None


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        try:
            print(msg, flush=True)
        except Exception:
            pass


def _now():
    return int(time.time())


def _path():
    if _DB_PATH:
        return _DB_PATH
    return os.path.join(SC.WORLD_DIR, "private_events.json")


def _load():
    global _DB
    if _DB is not None:
        return _DB
    d = None
    try:
        with open(_path(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = None
    if not isinstance(d, dict):
        d = {}
    events = d.get("events")
    if not isinstance(events, dict):
        events = {}
    _DB = {
        "serial": int(d.get("serial") or 1),
        "events": events,
    }
    return _DB


def _save(d):
    p = _path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, p)
    except OSError as e:
        _log("! [私人活动] 账本写入失败：%s %s"
             % (type(e).__name__, e))


def reset_for_test(path=None):
    """测试用：重置内存/路径（正式流程不要调用）。"""
    global _DB, _DB_PATH
    with _DB_LOCK:
        _DB = None
        _DB_PATH = path


def _uid(conn):
    return str(getattr(conn, "account_uid", None)
               or conn.state.get("account_uid") or "")


def _name(conn):
    return str(conn.state.get("player_name")
               or getattr(conn, "username", "") or _uid(conn))


def _leader_rid(conn):
    try:
        import player_data as PD
        ids = PD.deploy_ids(conn)
        if ids:
            return int(ids[0])
    except Exception:
        pass
    return 201


def _row(eid):
    return (ED._load() or {}).get(str(int(eid))) or {}


def _instance(eid):
    try:
        return int(_row(eid).get("instance") or 0)
    except (TypeError, ValueError):
        return 0


def _sections(eid):
    try:
        return list(ED.sections_of(_instance(eid)) or [])
    except Exception:
        return []


def _cleanup_locked(now=None):
    """删除过期超过 1 小时的房间（保留活跃期内的重连/结算窗口）。"""
    now = int(now or _now())
    d = _load()
    changed = False
    for key, room in list(d["events"].items()):
        try:
            exp = int(room.get("expires") or 0)
        except (TypeError, ValueError):
            exp = 0
        if not exp or exp < now - 3600:
            d["events"].pop(key, None)
            changed = True
    if changed:
        _save(d)
    return d


def _player_info(uid):
    info = HP.find_player(str(uid))
    if not info:
        return None
    return {
        "uid": str(uid),
        "name": str(info.get("name") or uid),
        "role": int(info.get("rid") or 201),
    }


def _members_json(room):
    out = {}
    for uid, m in (room.get("members") or {}).items():
        if HP.is_test_account(uid, m.get("name")):
            continue
        out[str(uid)] = {
            "6": str(m.get("identity") or "member"),
            "7": str(m.get("name") or uid),
            "8": int(m.get("role") or 201),
        }
    # pending 也显示在房间里（客户端 Member.PENDING 是原生语义）
    for uid, p in (room.get("pending") or {}).items():
        if HP.is_test_account(uid, p.get("name")):
            continue
        out[str(uid)] = {
            "6": "pending",
            "7": str(p.get("name") or uid),
            "8": int(p.get("role") or 201),
        }
    return json.dumps(out, ensure_ascii=False)


def _room_json(room, now):
    eid = int(room.get("event_id") or 0)
    row = _row(eid)
    secs = _sections(eid)
    costs = list(row.get("unlock_cost") or [])
    limits = list(row.get("pass_limit") or [])
    n = max(4, len(secs), len(costs), len(limits))
    unlocks = room.get("unlocks") or {}
    ust = []
    for i in range(n):
        try:
            cost = int(costs[i] or 0) if i < len(costs) else 0
        except (TypeError, ValueError):
            cost = 0
        if cost <= 0:
            ust.append(-1)
            continue
        try:
            until = int(unlocks.get(str(i)) or 0)
        except (TypeError, ValueError):
            until = 0
        ust.append(max(0, until - now) if until > now else 0)
    pl = []
    for i in range(n):
        try:
            pl.append(int(limits[i]) if i < len(limits) else
                      (int(limits[-1]) if limits else -1))
        except (TypeError, ValueError):
            pl.append(-1)
    return {
        "1": int(room.get("created") or now),
        "2": max(0, int(room.get("expires") or 0) - now),
        "3": ust,
        "4": int(room.get("water") or 0),
        "5": _members_json(room),
        "9": pl,
        "10": 0,
    }


def list_for(conn):
    """PrivateEventListReq(19) 的 JSON：自己参加中的房间。"""
    uid = _uid(conn)
    now = _now()
    with _DB_LOCK:
        d = _cleanup_locked(now)
        out = {}
        for key, room in d["events"].items():
            if uid not in (room.get("members") or {}):
                continue
            if int(room.get("expires") or 0) <= now:
                continue
            out[str(key)] = _room_json(room, now)
        return json.dumps(out, ensure_ascii=False)


def current_room(conn):
    key = str(conn.state.get("event_dungeon_key") or "")
    if not key:
        return None
    with _DB_LOCK:
        d = _cleanup_locked()
        room = d["events"].get(key)
        if not room or int(room.get("expires") or 0) <= _now():
            return None
        return room


def _mail_for(room, info):
    return {
        "uid": "coop-" + uuid.uuid4().hex[:16],
        "format": 31,           # 設計 mail 31 = 活動邀請信（Type=2，有「参加」按钮）
        "read": False,
        "ts": _now(),
        "subject": str(room.get("event_key") or ""),
        "sender": str(room.get("master_name") or "フレンド"),
        # 空 content = 客户端用设计 mail 31 的本地化正文（700146）。
        # 不把日文写死，CN/EN 客户端各自显示自己的翻译。
        "content": "",
    }


def _deliver_mail(uid, mail):
    """在线：写 conn.state + 推未读；离线：写该账号存档。"""
    c = S.find(uid)
    if c is not None:
        mails = c.state.setdefault("mails", [])
        if len(mails) >= MAILBOX_CAP:
            return False
        if any(m.get("uid") == mail["uid"] for m in mails):
            return True
        mails.append(dict(mail))
        try:
            unread = sum(1 for m in mails if not m.get("read"))
            c.push(R.C_MAIL, uint32=[[4], [0, unread]], strings=[[]])
        except Exception:
            pass
        try:
            import quests as Q
            Q.persist(c)
        except Exception:
            pass
        return True
    data = SS.load_for_uid(uid)
    if not isinstance(data, dict) or not data:
        return False
    mails = data.setdefault("mails", [])
    if len(mails) >= MAILBOX_CAP:
        return False
    if any(m.get("uid") == mail["uid"] for m in mails):
        return True
    mails.append(dict(mail))
    return SS.save_for_uid(uid, data)


def create(conn, item_id, uids):
    """CreatePrivateEventReq(23)。返回 (errno, event_key)。"""
    if not SC.ONLINE_RULES:
        return 7, ""
    uid = _uid(conn)
    if not uid:
        return 7, ""
    try:
        item_id = int(item_id or 0)
    except (TypeError, ValueError):
        item_id = 0
    eid = PRIVATE_TICKETS.get(item_id)
    if not eid:
        return 3, ""             # WrongItemId
    row = _row(eid)
    inst = _instance(eid)
    if not row or not inst or not _sections(eid):
        return 3, ""
    wanted = []
    seen = set()
    for raw in (uids or []):
        g = str(raw or "").strip()
        if not g or g == uid or g in seen:
            continue
        if HP.is_test_account(g):
            continue
        seen.add(g)
        wanted.append(g)
    if len(wanted) > MAX_INVITES:
        return 17, ""            # InviteNumError
    infos = []
    for g in wanted:
        info = _player_info(g)
        if info is None:
            return 16, ""        # InviteNotExist
        infos.append(info)
    now = _now()
    event_key = "%s_%d" % (uid, eid)
    with _DB_LOCK:
        d = _cleanup_locked(now)
        # 客户端 CreateEvent 只按 uid_<eventId> 去重；允许房主同时开
        # 10（エステル）和 11（ヨシュア）两个房间，各自占用一张挑戦状。
        if event_key in d["events"] \
                and int(d["events"][event_key].get("expires") or 0) > now:
            return 5, ""         # EventAlreadyCreate
        if IT.count(conn, item_id) < 1:
            return 4, ""         # ItemNotEnough
        if not IT.take(conn, item_id, 1):
            return 4, ""
        room = {
            "event_key": event_key,
            "event_id": int(eid),
            "instance": int(inst),
            "master": uid,
            "master_name": _name(conn),
            "created": now,
            "expires": now + ROOM_TTL_SECONDS,
            "members": {
                uid: {"identity": "master", "name": _name(conn),
                      "role": _leader_rid(conn), "joined": now},
            },
            "pending": {},
            "unlocks": {},
            "water": 0,
            "clears": {},
        }
        d["events"][event_key] = room
        _save(d)
    delivered = 0
    for info in infos:
        mail = _mail_for(room, info)
        if _deliver_mail(info["uid"], mail):
            with _DB_LOCK:
                d = _load()
                r = d["events"].get(event_key)
                if r is None:
                    break
                r.setdefault("pending", {})[info["uid"]] = {
                    "mail_uid": mail["uid"],
                    "name": info["name"],
                    "role": info["role"],
                    "invited": now,
                }
                _save(d)
            delivered += 1
        else:
            _log("! [私人活动] 邀请邮件发送失败 uid=%s room=%s"
                 % (info["uid"], event_key))
    _log("> [私人活动] 开房 %s（item %s -> event %s，邀请 %d/%d）"
         % (event_key, item_id, eid, delivered, len(infos)))
    return 0, event_key


def invite(conn, event_key, uids):
    """InviteFriendsReq(25)。返回 (errno, members_json)。"""
    uid = _uid(conn)
    event_key = str(event_key or "")
    with _DB_LOCK:
        d = _cleanup_locked()
        room = d["events"].get(event_key)
        if not room or int(room.get("expires") or 0) <= _now():
            return 7, ""
        if room.get("master") != uid:
            return 19, ""        # NotMaster
        if len(room.get("members") or {}) + len(room.get("pending") or {}) \
                >= MAX_MEMBERS:
            return 8, ""         # EventMemberFull
        new = []
        seen = set()
        for raw in (uids or []):
            g = str(raw or "").strip()
            if not g or g == uid or g in seen:
                continue
            if HP.is_test_account(g):
                continue
            seen.add(g)
            if g in (room.get("members") or {}) \
                    or g in (room.get("pending") or {}):
                continue
            new.append(g)
        if not new:
            return 0, _members_json(room)
        if len(room.get("members") or {}) + len(room.get("pending") or {}) \
                + len(new) > MAX_MEMBERS:
            return 8, ""
        infos = []
        for g in new:
            info = _player_info(g)
            if info is None:
                return 16, ""
            infos.append(info)
    delivered = 0
    for info in infos:
        mail = _mail_for(room, info)
        if not _deliver_mail(info["uid"], mail):
            continue
        with _DB_LOCK:
            d = _load()
            r = d["events"].get(event_key)
            if r is None:
                break
            r.setdefault("pending", {})[info["uid"]] = {
                "mail_uid": mail["uid"],
                "name": info["name"],
                "role": info["role"],
                "invited": _now(),
            }
            _save(d)
        delivered += 1
    with _DB_LOCK:
        d = _load()
        room = d["events"].get(event_key)
        if room is None:
            return 7, ""
        _log("> [私人活动] 邀请 %s：新增 %d 人（pending %d）"
             % (event_key, delivered, len(room.get("pending") or {})))
        return 0, _members_json(room)


def join(conn, event_key, mail_uid):
    """JoinPrivateEventReq(33)。返回 (errno, event_key, mail_uid)。"""
    uid = _uid(conn)
    event_key = str(event_key or "")
    mail_uid = str(mail_uid or "")
    with _DB_LOCK:
        d = _cleanup_locked()
        room = d["events"].get(event_key)
        if not room or int(room.get("expires") or 0) <= _now():
            return 7, event_key, mail_uid
        if uid in (room.get("members") or {}):
            return 9, event_key, mail_uid       # AlreadyJoin
        pending = room.get("pending") or {}
        p = pending.get(uid)
        if not p or str(p.get("mail_uid") or "") != mail_uid:
            return 16, event_key, mail_uid      # InviteNotExist
        if len(room.get("members") or {}) >= MAX_MEMBERS:
            return 8, event_key, mail_uid
        members = room.setdefault("members", {})
        members[uid] = {
            "identity": "member",
            "name": str(p.get("name") or uid),
            "role": int(p.get("role") or 201),
            "joined": _now(),
        }
        pending.pop(uid, None)
        _save(d)
    # 邮件标已读（客户端 JoinEvent 也会本地 SetMailRead）
    try:
        for m in (conn.state.get("mails") or []):
            if str(m.get("uid") or "") == mail_uid:
                m["read"] = True
                break
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    _log("> [私人活动] 参加 %s：%s（%s）"
         % (event_key, uid, _name(conn)))
    return 0, event_key, mail_uid


def start(conn, event_key):
    """StartEventDungeonReq(37)：校验成员并记下当前私人房间。"""
    uid = _uid(conn)
    event_key = str(event_key or "")
    with _DB_LOCK:
        d = _cleanup_locked()
        room = d["events"].get(event_key)
        if not room or int(room.get("expires") or 0) <= _now():
            return 7, None
        if uid not in (room.get("members") or {}):
            return 16, None
        conn.state["event_dungeon_key"] = event_key
        conn.state["event_dungeon_instance"] = int(room.get("instance") or 0)
        try:
            unlocks = conn.state.setdefault("evt_unlock", {})
            target = unlocks.setdefault(str(room.get("event_id") or ""), {})
            for k, v in (room.get("unlocks") or {}).items():
                target[str(k)] = int(v)
        except Exception:
            pass
        snapshot = dict(room)
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    _log("> [私人活动] 进入 %s：%s" % (event_key, uid))
    return 0, snapshot


def entry_allowed(conn, inst, section):
    """S_ENTER 复核：私人活动只允许成员进入对应 instance。"""
    key = str(conn.state.get("event_dungeon_key") or "")
    if not key:
        return True, ""
    with _DB_LOCK:
        d = _cleanup_locked()
        room = d["events"].get(key)
    if not room:
        conn.state.pop("event_dungeon_key", None)
        conn.state.pop("event_dungeon_instance", None)
        return True, ""
    uid = _uid(conn)
    if uid not in (room.get("members") or {}):
        return False, "私人活动成员校验失败"
    if int(room.get("instance") or 0) != int(inst or 0):
        # 玩家已经离开私人活动去普通副本：清掉旧 key，按普通进本处理。
        conn.state.pop("event_dungeon_key", None)
        conn.state.pop("event_dungeon_instance", None)
        return True, ""
    if int(room.get("expires") or 0) <= _now():
        return False, "私人活动已结束"
    return True, ""


def on_section_clear(conn, instance, section):
    """副本通关一次 → 记回房间（水位/通关计数）。"""
    key = str(conn.state.get("event_dungeon_key") or "")
    if not key:
        return
    uid = _uid(conn)
    with _DB_LOCK:
        d = _cleanup_locked()
        room = d["events"].get(key)
        if not room or int(room.get("expires") or 0) <= _now():
            return
        if uid not in (room.get("members") or {}):
            return
        if int(room.get("instance") or 0) != int(instance or 0):
            return
        clears = room.setdefault("clears", {})
        sid = str(int(section or 0))
        clears[sid] = int(clears.get(sid) or 0) + 1
        row = _row(room.get("event_id") or 0)
        try:
            target = int(row.get("_bonusWaterLevel") or -1)
        except (TypeError, ValueError):
            target = -1
        water = int(room.get("water") or 0) + 1
        if target > 0:
            water = min(target, water)
        room["water"] = water
        _save(d)
        _log("> [私人活动] %s 通关 section %s（水位 %s）"
             % (key, sid, water))


def finish_for_master(conn):
    """房主通关 → 结束房间（2026-10-31）。

    用户实机："通关出来以后不能重新选择挑战状，还是选择完挑战状后的
    备战状态" —— 房间一直留在账本里（TTL 7 天），客户端 PrivateEventList
    仍然回这一间，ホスト页就停在"已组好队伍/出击"的备战态。
    通关（摸球结算成功）时把房主的房间删掉，列表变空即可重新挑挑战状。
    非房主（客人）通关只是自己的一次攻略，不动房间。
    """
    key = str(conn.state.get("event_dungeon_key") or "")
    if not key:
        return False
    uid = _uid(conn)
    with _DB_LOCK:
        d = _cleanup_locked()
        room = (d.get("events") or {}).get(key)
        if not room:
            conn.state.pop("event_dungeon_key", None)
            conn.state.pop("event_dungeon_instance", None)
            return False
        if room.get("master") != uid:
            return False
        del d["events"][key]
        _save(d)
    conn.state.pop("event_dungeon_key", None)
    conn.state.pop("event_dungeon_instance", None)
    _log("> [私人活动] 房主通关，房间结束 %s：%s" % (key, uid))
    return True


def start_bonus(conn, event_key):
    """StartBonusReq(35)。返回 (errno, end_time)。"""
    uid = _uid(conn)
    event_key = str(event_key or "")
    with _DB_LOCK:
        d = _cleanup_locked()
        room = d["events"].get(event_key)
        if not room or int(room.get("expires") or 0) <= _now():
            return 7, 0
        if room.get("master") != uid:
            return 19, 0
        row = _row(room.get("event_id") or 0)
        try:
            target = int(row.get("_bonusWaterLevel") or -1)
        except (TypeError, ValueError):
            target = -1
        if target <= 0 or int(room.get("water") or 0) < target:
            return 18, 0
        secs = 3600
        end = _now() + secs
        secs_list = _sections(room.get("event_id") or 0)
        idx = max(0, len(secs_list) - 1)
        room.setdefault("unlocks", {})[str(idx)] = end
        _save(d)
        return 0, end
