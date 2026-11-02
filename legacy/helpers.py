# -*- coding: utf-8 -*-
"""副本准备面板的「支援角色」：从服务器真实账号/存档生成。

旧实现是 10 个写死的机器人；在线版应显示本服玩家。
- 支援/好友读取只读账号存档；只有好友系统在「对方离线」时会回写
  好友账本（friends.py → update_state_for_uid）；
- 只在 ONLINE / DEV_MULTI 模式启用；离线/单人开发由 handlers 回退；
- 支援角色 = 对方出战队伍第一人（没有 deploy 时用初始主角）。
"""
import glob
import io
import json
import os
import threading

import accounts as A
import save_store as SS
import server_config as SC
import sessions as S

_STATE_LOCK = threading.RLock()   # 开发多账号：按 uid 读改写存档用


class _SaveConn:
    """把一份存档包装成 player_data.role_def 需要的 conn。"""

    def __init__(self, uid, state, username=""):
        self.account_uid = str(uid)
        self.username = str(username or "")
        self.state = state
        self.addr = ("helper", 0)
        self.real_port = 0

    def push(self, *args, **kwargs):
        pass

    def flush_save(self):
        pass

    def client_ip(self):
        return ""


# 支援/好友/邀请列表统一剔除测试账号（2026-11-02 用户要求）。
# UID 优先（玩家可改名）；名字兜底覆盖开发服/账号库中的测试号。
TEST_ACCOUNT_UIDS = {
    "u825df6536f5d3063",   # AkatsukiTest
    "u9d49fb643ec9bfec",   # AkatsukiAdmin
    "u149209b1b32f721f",   # ywx530103141
}
TEST_ACCOUNT_NAMES = {
    "akatsukitest",
    "akatsukiadmin",
    "ywx530103141",
    "localtest",
}


def is_test_account(uid, username=""):
    """是否是测试/GM账号；支援、好友、雇佣和邀请列表都必须排除。"""
    uid_s = str(uid or "").strip()
    name_s = str(username or "").strip().casefold()
    if uid_s in TEST_ACCOUNT_UIDS:
        return True
    if name_s and (name_s in TEST_ACCOUNT_NAMES
                   or name_s.startswith("localtest")):
        return True
    return False


def _dev_username(uid):
    uid = str(uid or "")
    return uid[4:] if uid.startswith("dev-") else uid


def _dev_path_for_uid(uid):
    name = _dev_username(uid)
    if name == "localtest":
        return SC.LEGACY_SAVE_PATH
    return os.path.join(SC.SAVE_DIR, "dev-%s.json" % name)


def _dev_states():
    """开发版多账号：localtest 全局档 + saves/dev-*.json。"""
    out = []
    try:
        if os.path.isfile(SC.LEGACY_SAVE_PATH):
            with io.open(SC.LEGACY_SAVE_PATH, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                out.append(("dev-localtest", data, "localtest"))
    except Exception:
        pass
    for path in sorted(glob.glob(os.path.join(SC.SAVE_DIR, "dev-*.json"))):
        name = os.path.basename(path)[4:-5]
        if not name or name == "localtest":
            continue
        try:
            with io.open(path, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                out.append(("dev-" + name, data, name))
        except Exception:
            continue
    return out


def load_state(uid):
    if not (SC.ONLINE or SC.DEV_MULTI):
        return None
    try:
        path = (SS.save_path_for_uid(uid) if SC.ONLINE
                else _dev_path_for_uid(uid))
        if not os.path.isfile(path):
            return None
        with io.open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def save_state_for_uid(uid, data):
    """按 uid 回写一份离线玩家存档（好友账本用）。

    在线 = save_store.save_for_uid（账号锁 + 原子写 + 备份）；
    开发多账号 = dev-<name>.json（localtest 用原全局档）。
    离线/单人开发不写，返回 False。
    """
    if not isinstance(data, dict):
        return False
    if SC.ONLINE:
        try:
            return bool(SS.save_for_uid(uid, data))
        except Exception:
            return False
    if not SC.DEV_MULTI:
        return False
    path = _dev_path_for_uid(uid)
    try:
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = path + ".tmp"
        with io.open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def update_state_for_uid(uid, fn):
    """对离线玩家的存档做一次加锁的读-改-写（在线/开发多账号）。

    fn(data) 直接修改传入的 dict；返回是否成功写入。
    在线用 save_store 的每账号 RLock（与 save_for_uid 同一把，可重入），
    开发多账号用模块级锁。
    """
    if not (SC.ONLINE or SC.DEV_MULTI):
        return False
    lock = getattr(SS, "_lock_for", None) if SC.ONLINE else None
    cm = lock(uid) if lock is not None else _STATE_LOCK
    with cm:
        data = load_state(uid)
        if not data:
            return False
        fn(data)
        return save_state_for_uid(uid, data)


def _leader_rid(state):
    try:
        dep = state.get("deploy") or []
        for rid in dep:
            try:
                rid = int(rid)
            except (TypeError, ValueError):
                continue
            if rid > 0:
                return rid
    except Exception:
        pass
    try:
        import player_data as PD
        if PD.STARTER_ROLE_IDS:
            return int(PD.STARTER_ROLE_IDS[0])
    except Exception:
        pass
    return 201


def _level(shim, rid):
    try:
        import rewards as RW
        return int(RW.role_level(shim, rid)[0])
    except Exception:
        return 1


def _player_level(state):
    """分隊レベル（存档 player_lv；缺省按 1）。"""
    try:
        return max(1, int(state.get("player_lv") or 1))
    except (TypeError, ValueError):
        return 1


def _team_score(shim, state):
    """Friend.rbp（戦闘力）= 客户端 RoleUtil.GetTeamScore。

    公式（反编译 343314 / RoleData.GetRoleScore 342255）：
        单体分 = floor((MaxHp*4 + STR*10 + ATS*10 + DEF*5 + ADF*5) * SPD / 200)
        队伍   = max(单体分) + floor((其余之和) * 0.1)
    角色列表 = 先发 + 替补（客户端 GetTeamRolesList）。属性用
    role_attrs.player_attrs（服务器战斗同一份最终属性，含装备/回路/衣装）。
    旧实现固定 rbp=0 → 支援列表"戦力 0"。
    """
    try:
        import player_data as PD
        import role_attrs as RA
        rids = []
        seen = set()
        for key in ("deploy", "team_sub"):
            for raw in (state.get(key) or []):
                try:
                    rid = int(raw)
                except (TypeError, ValueError):
                    continue
                if rid > 0 and rid not in seen:
                    seen.add(rid)
                    rids.append(rid)
        scores = []
        for rid in rids:
            uid = PD.base_uid_of(shim, rid)
            rd = PD.role_def(rid, shim, uid)
            attrs = RA.player_attrs(shim, rid, uid, rd=rd, apply_test=False)
            if not attrs:
                continue
            hp = float(attrs.get(2) or attrs.get(1) or 0)
            st = float(attrs.get(6) or 0)
            ats = float(attrs.get(8) or 0)
            dfn = float(attrs.get(7) or 0)
            adf = float(attrs.get(9) or 0)
            spd = float(attrs.get(10) or 0)
            if spd <= 0:
                continue
            scores.append(int((hp * 4 + st * 10 + ats * 10
                               + dfn * 5 + adf * 5) * spd / 200))
        if not scores:
            return 0
        best = max(scores)
        return best + int((sum(scores) - best) * 0.1)
    except Exception:
        return 0


def _entry_from_state(uid, state, username):
    shim = _SaveConn(uid, state, username)
    rid = _leader_rid(state)
    lv = _level(shim, rid)
    return {
        "uid": str(uid),
        "name": str(state.get("player_name") or username or uid),
        "rid": int(rid),
        # rlv = 队首角色等级（客户端 helper.level / 卡片"レベル"）
        "rlv": int(lv),
        # alv = 分隊レベル（客户端 mShipRank / 卡片"分隊レベル"）
        "alv": _player_level(state),
        # rbp 延迟到真正下发卡片时算（在线账号列表可能上百个；全部算
        # 队伍战力会拖慢支援/好友面板）。
        "rbp": None,
        "_state": state,
        "online": bool(S.find(uid) or S.find(username)),
        "last_login": 0,
    }


def list_players(conn=None, limit=50):
    """返回本服可选的支援玩家/好友（不含自己、封禁号和测试账号）。"""
    if not (SC.ONLINE or SC.DEV_MULTI):
        return []
    me = str(getattr(conn, "account_uid", "") or "") if conn else ""
    if SC.DEV_MULTI and not SC.ONLINE:
        out = []
        for uid, state, username in _dev_states():
            if me and uid == me:
                continue
            if (is_test_account(uid, username)
                    or is_test_account(uid, state.get("player_name"))):
                continue
            out.append(_entry_from_state(uid, state, username))
        out.sort(key=lambda x: (0 if x["online"] else 1,
                                x["name"].lower()))
        return out[:max(1, int(limit))]
    try:
        accounts = A.list_accounts(limit=10000)
    except Exception:
        return []
    out = []
    for acct in accounts:
        uid = str(acct.uid)
        if me and uid == me:
            continue
        if str(getattr(acct, "status", "active")) != "active":
            continue
        state = load_state(uid)
        if not state:
            continue
        if (is_test_account(uid, acct.username)
                or is_test_account(uid, state.get("player_name"))):
            continue
        entry = _entry_from_state(uid, state, acct.username)
        entry["last_login"] = int(getattr(acct, "last_login_at", 0) or 0)
        entry["online"] = bool(S.find(uid))
        out.append(entry)
    out.sort(key=lambda x: (0 if x["online"] else 1,
                            -x["last_login"], x["name"].lower()))
    return out[:max(1, int(limit))]


def friend_json(entry):
    """Friend JSON（字段名照客户端 Friend 类：ptype=otype、pid=oid）。"""
    rlv = int(entry.get("rlv") or 1)
    if entry.get("rbp") is None:
        st = entry.get("_state")
        if st is not None:
            entry["rbp"] = _team_score(
                _SaveConn(entry["uid"], st, entry.get("name") or ""), st)
        else:
            entry["rbp"] = 0
    return json.dumps({
        "uid": entry["uid"],
        "playername": entry["name"],
        "rid": int(entry["rid"]),
        "rlv": rlv,
        "ptype": 0,
        "pid": "",
        # alv = 分隊レベル；旧版误填成队首角色等级（两栏永远相同）。
        "alv": int(entry.get("alv") or 1),
        "blv": int(entry.get("blv") or rlv),
        "friendnum": 0,
        # rbp = 队伍总战力；旧版固定 0。
        "rbp": int(entry.get("rbp") or 0),
        "updatetime": int(entry["last_login"]),
        "teamname": "",
        "context": "",
        "attrbonus": 0,
    }, ensure_ascii=False)


def find_player(uid):
    """按 uid 找支援玩家/好友（用于 337 use_helper 与私人活动邀请）。"""
    if not uid or not (SC.ONLINE or SC.DEV_MULTI):
        return None
    state = load_state(uid)
    if not state:
        return None
    if (is_test_account(uid)
            or is_test_account(uid, state.get("player_name"))):
        return None
    if SC.DEV_MULTI and not SC.ONLINE:
        username = _dev_username(uid)
        if is_test_account(uid, username):
            return None
        entry = _entry_from_state(uid, state, username)
        entry["online"] = bool(S.find(uid) or S.find(username))
        return entry
    try:
        acct = A.get(uid)
    except Exception:
        acct = None
    if acct is not None and str(getattr(acct, "status", "active")) != "active":
        return None
    if acct is not None and is_test_account(uid, acct.username):
        return None
    shim = _SaveConn(uid, state, getattr(acct, "username", "") if acct else "")
    rid = _leader_rid(state)
    return {
        "uid": str(uid),
        "name": str(state.get("player_name")
                    or (getattr(acct, "username", "") if acct else uid)),
        "rid": int(rid),
        "rlv": int(_level(shim, rid)),
        "alv": _player_level(state),
        "rbp": _team_score(shim, state),
        "online": bool(S.find(uid)),
        "last_login": int(getattr(acct, "last_login_at", 0) if acct else 0),
    }


def find_player_by_name(name, exclude_uid=""):
    """按游戏内名字（player_name）找玩家（好友面板 342 查询用）。

    先精确匹配；没有精确命中时再做一次不区分大小写的唯一匹配
    （重名不唯一就返回 None，交给客户端提示"找不到"）。
    测试账号、封禁号、自己都不返回。
    """
    if not (SC.ONLINE or SC.DEV_MULTI):
        return None
    want = str(name or "").strip()
    if not want:
        return None
    me = str(exclude_uid or "")

    def _ok(uid, username, state):
        if me and str(uid) == me:
            return False
        pname = str(state.get("player_name") or "")
        return not (is_test_account(uid, username)
                    or is_test_account(uid, pname))

    def _entry(uid, username, state, last_login=0):
        e = _entry_from_state(uid, state, username)
        e["last_login"] = int(last_login or 0)
        e["online"] = bool(S.find(uid))
        return e

    if SC.DEV_MULTI and not SC.ONLINE:
        loose = []
        for uid, state, username in _dev_states():
            if not _ok(uid, username, state):
                continue
            pname = str(state.get("player_name") or username or uid)
            if pname == want:
                return _entry(uid, username, state)
            if pname.casefold() == want.casefold():
                loose.append((uid, state, username))
        if len(loose) == 1:
            uid, state, username = loose[0]
            return _entry(uid, username, state)
        return None

    try:
        accounts = A.list_accounts(limit=10000)
    except Exception:
        return None
    loose = []
    for acct in accounts:
        uid = str(acct.uid)
        if str(getattr(acct, "status", "active")) != "active":
            continue
        state = load_state(uid)
        if not state:
            continue
        username = getattr(acct, "username", "")
        if not _ok(uid, username, state):
            continue
        pname = str(state.get("player_name") or "")
        last = int(getattr(acct, "last_login_at", 0) or 0)
        if pname == want:
            return _entry(uid, username, state, last)
        if pname.casefold() == want.casefold():
            loose.append((uid, username, state, last))
    if len(loose) == 1:
        uid, username, state, last = loose[0]
        return _entry(uid, username, state, last)
    return None


def build_role_payload(uid, rid=None):
    """用对方存档构造 RoleData（含实际等级/装备/回路/战技）。"""
    if is_test_account(uid):
        return None
    state = load_state(uid)
    if not state:
        return None
    if is_test_account(uid, state.get("player_name")):
        return None
    try:
        import player_data as PD
        shim = _SaveConn(uid, state, "")
        rid = int(rid or _leader_rid(state))
        base_uid = PD.base_uid_of(shim, rid)
        d = PD.battle_role_def(shim, rid, uid=base_uid)
        if d is None:
            d = PD.role_def(rid, shim, base_uid)
        if not d:
            return None
        d = dict(d)
        d["uid"] = "helper-%s" % str(uid)
        d["is_supporter"] = True
        # 支援角色用默认外观，避免对方衣装资源在本机未加载
        d["avatar"] = {}
        return d
    except Exception:
        return None
