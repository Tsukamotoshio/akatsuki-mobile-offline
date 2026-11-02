# -*- coding: utf-8 -*-
"""断线续玩：探索地 / 副本的恢复点。

在线版目标（2026-10-29 用户第 1 条）：
  玩家在探索地掉线，重新登录后回到掉线前的楼层；
  在战斗中掉线，回到同一层（队伍 HP/CP/EP 保留，敌人重新出现——精确回合
  续战需要客户端 214 Resume，后续单独做）。

持久化时机：quests.persist（断线 flush_save / 任务进度 / 退本）会调用
snapshot()，把当前探索地状态写进 `resume_state`。登录时 quests.restore 读回，
send_exploration_sync 把 isReconnected 置 1，客户端发 144，
on_reconnected() 回 256（isReconnect=1 + 7 段重连载荷）。
"""
import copy
import json

SAVE_KEY = "resume_state"


def _restore_floor_map(d):
    """dead_mobs / used_interacts：key 是**楼层名**（字符串），原样恢复。"""
    return {str(k): list(v or []) for k, v in (d or {}).items()}


def _int_keyed(d):
    out = {}
    for k, v in (d or {}).items():
        try:
            out[int(k)] = v
        except (TypeError, ValueError):
            continue
    return out


def _team_roles(conn):
    """当前队伍 → [[先发 RoleData], [替补 RoleData]]（带当前 HP/CP/EP）。

    与战斗里的 BattleRoles 顺序一致：先发 + 替补；RoleData 字段用
    player_data.battle_role_def（含 crafts/equipment/orbment），属性用
    role_attrs.player_attrs 的全量值，再覆盖服务器账本里的 HP/CP/EP。
    """
    try:
        import battle as B
        import player_data as PD
        import role_attrs as RA
    except Exception:
        return None
    try:
        n_all = B.enemy_first_order(conn)
        roles = list(B.battle_order_roles(conn) or [])
    except Exception:
        return None
    try:
        n_starter = len(B.player_starter_roles(conn))
    except Exception:
        n_starter = n_all
    rh = conn.state.get("role_hp") or []
    cp = _int_keyed(conn.state.get("cp") or {})
    ep = _int_keyed(conn.state.get("role_ep") or {})
    out = [[], []]
    for i in range(n_all):
        rid = int(roles[i]) if i < len(roles) and roles[i] else 0
        if not rid:
            continue
        try:
            uid = PD.base_uid_of(conn, rid)
            d = PD.battle_role_def(conn, rid, uid)
        except Exception:
            d = None
        if not d:
            continue
        try:
            attrs = RA.player_attrs(conn, rid, uid) or {}
            attr = {str(int(k)): float(v) for k, v in attrs.items()}
        except Exception:
            attr = {}
        if i < len(rh):
            attr["1"] = float(rh[i])
        if i in cp:
            attr["5"] = float(cp[i])
        if i in ep:
            attr["3"] = float(ep[i])
        d = dict(d)
        d["uid"] = uid
        d["faction"] = 0
        d["appear"] = bool(i < n_starter)
        if attr:
            d["attribute"] = attr
        out[0 if i < n_starter else 1].append(d)
    return out


def snapshot(conn):
    """把当前探索地状态写进 conn.state["resume_state"]（无则清掉）。"""
    if not conn.state.get("in_dungeon"):
        conn.state.pop(SAVE_KEY, None)
        return None
    inst = int(conn.state.get("dungeon_instance") or 0)
    sec = int(conn.state.get("dungeon_section") or 0)
    if not inst or not sec:
        conn.state.pop(SAVE_KEY, None)
        return None
    idx = int(conn.state.get("dungeon_floor_idx") or 0)
    data = {
        "in_dungeon": True,
        "instance": inst,
        "section": sec,
        "floor_idx": idx,
        "floor_key": conn.state.get("dungeon_floor_key") or "",
        "floor_name": conn.state.get("dungeon_floor_name") or "",
        "floor_names": copy.deepcopy(conn.state.get("dungeon_floor_names") or []),
        "used": copy.deepcopy(conn.state.get("used_interacts") or {}),
        "dead": copy.deepcopy(conn.state.get("dead_mobs") or {}),
        "role_hp": list(conn.state.get("role_hp") or []),
        "role_hp_max": list(conn.state.get("role_hp_max") or []),
        "mob_hp": list(conn.state.get("mob_hp") or []),
        "cp": {str(k): v for k, v in
               _int_keyed(conn.state.get("cp") or {}).items()},
        "role_ep": {str(k): v for k, v in
                    _int_keyed(conn.state.get("role_ep") or {}).items()},
        "battle_type": int(conn.state.get("battle_type") or 0),
        "battle_mobs": copy.deepcopy(conn.state.get("battle_mobs") or {}),
        "battle_order_roles": list(conn.state.get("battle_order_roles") or []),
        "challenge_boss": copy.deepcopy(conn.state.get("challenge_boss") or {}),
    }
    # 2026-11-01：CP 继承键按实例 uid（助っ人 helper:<rid>）保存。
    # 只按 role id 的话，同角色的本体和助っ人会互相覆盖（媞妲实机）。
    try:
        import battle as _B
        data["cp_keys"] = list(_B._battle_cp_keys(conn))
    except Exception:
        pass
    team = _team_roles(conn)
    if team is not None:
        data["team"] = team
    conn.state[SAVE_KEY] = data
    return data


def should_reconnect(conn):
    # 只在线服启用（离线版保持原登录流程，避免老存档突然被拉进副本）。
    try:
        import server_config as _SC
        if not _SC.ONLINE:
            return False
    except Exception:
        pass
    rs = conn.state.get(SAVE_KEY) or {}
    try:
        return bool(rs.get("in_dungeon") and int(rs.get("instance") or 0))
    except (TypeError, ValueError):
        return False


def _restore_runtime(conn, rs):
    """把快照装回 conn.state，供 dungeon.floors_of / push_enter 使用。"""
    conn.state["in_dungeon"] = True
    conn.state["dungeon_instance"] = int(rs.get("instance") or 0)
    conn.state["dungeon_section"] = int(rs.get("section") or 0)
    conn.state["dungeon_floor_idx"] = int(rs.get("floor_idx") or 0)
    key = rs.get("floor_key")
    if key:
        conn.state["dungeon_floor_key"] = key
    name = rs.get("floor_name")
    if name:
        conn.state["dungeon_floor_name"] = name
    names = rs.get("floor_names")
    if isinstance(names, list) and names:
        conn.state["dungeon_floor_names"] = list(names)
    used = rs.get("used")
    if isinstance(used, dict):
        conn.state["used_interacts"] = _restore_floor_map(used)
    dead = rs.get("dead")
    if isinstance(dead, dict):
        conn.state["dead_mobs"] = _restore_floor_map(dead)
    if rs.get("role_hp"):
        conn.state["role_hp"] = list(rs["role_hp"])
    if rs.get("role_hp_max"):
        conn.state["role_hp_max"] = list(rs["role_hp_max"])
    if rs.get("role_ep"):
        conn.state["role_ep"] = _int_keyed(rs["role_ep"])
    if rs.get("cp"):
        conn.state["cp"] = _int_keyed(rs["cp"])
    # 2026-11-01：探索地 CP 继承账也按快照里的 Order->role 映射重建，
    # 避免断线重登后下一场用上一场结束的旧 CP 覆盖掉战斗中快照。
    # 键优先用快照里的 cp_keys（实例 uid / helper:rid）；旧快照没有时
    # 退回 role id（旧行为）。
    try:
        _cp_rs = _int_keyed(rs.get("cp") or {})
        _bor = rs.get("battle_order_roles") or []
        _keys = rs.get("cp_keys") or []
        if _cp_rs and _bor:
            _book = {}
            _seen = {}
            for _o, _rid in enumerate(_bor):
                if _o not in _cp_rs:
                    continue
                if _o < len(_keys) and _keys[_o]:
                    _k = str(_keys[_o])
                else:
                    # 旧快照没有 cp_keys：同 rid 第二次出现视为助っ人，
                    # 不能再拿本体键覆盖（媞妲同角色实机）。
                    _ri = int(_rid)
                    _cnt = _seen.get(_ri, 0)
                    _seen[_ri] = _cnt + 1
                    _k = ("helper:%d" % _ri) if _cnt else str(_ri)
                _book[_k] = int(_cp_rs[_o])
            if _book:
                conn.state["dungeon_cp"] = _book
    except Exception:
        pass
    # 战斗账本在战斗中掉线时保留；但 v1 不续战，只用于队伍 HP/CP 恢复。
    if rs.get("battle_type"):
        conn.state["battle_type"] = int(rs["battle_type"])
    if rs.get("challenge_boss"):
        conn.state["challenge_boss"] = copy.deepcopy(rs["challenge_boss"])


def _interacts_payload(conn, floor_name):
    """[uid, kind, isLock, enable] 列表 JSON。

    dead_mobs 里的怪 → IsLock=1；used_interacts 里的采掘/破坏箱 → IsLock=1
    （客户端 UpdateInteractiveState 会把已用节点置为不可再点）。
    """
    import dungeon as D
    # dead_mobs / used_interacts 的键是**楼层名**（_cur_floor），不是层号。
    dead = set(str(x) for x in
               ((conn.state.get("dead_mobs") or {}).get(floor_name) or []))
    used = set(str(x) for x in
               ((conn.state.get("used_interacts") or {}).get(floor_name) or []))
    rows = []
    for uid, it in (D.FLOOR_INTERACTS.get(floor_name) or {}).items():
        try:
            kind = int(it.get("kind") or 0)
        except (TypeError, ValueError):
            continue
        if kind <= 0:
            continue
        locked = 1 if (str(uid) in dead or str(uid) in used) else 0
        rows.append([int(uid), kind, locked, 1])
    return json.dumps(rows, ensure_ascii=False, separators=(",", ":"))


def _reconnect_strings(conn, floor, rs):
    """REPLY_ENTER_DUNGEON 的 7 段 strings。"""
    import dungeon as D
    payload = [
        D.floor_payload(floor, conn),
        _interacts_payload(conn, floor["name"]),
        json.dumps(rs.get("team") or [[], []], ensure_ascii=False,
                   separators=(",", ":")),
        "-1", "-1", "0", "[]",
    ]
    return payload


def on_reconnected(conn):
    """客户端 144 Reconnected → 回 256 进本（isReconnect=1）。"""
    rs = conn.state.get(SAVE_KEY) or {}
    if not should_reconnect(conn):
        return False
    try:
        _restore_runtime(conn, rs)
        import dungeon as D
        floors = D.floors_of(conn)
        idx = int(conn.state.get("dungeon_floor_idx") or 0)
        idx = max(0, min(idx, len(floors) - 1))
        conn.state["dungeon_floor_idx"] = idx
        conn.state["dungeon_floor_key"] = "%s:%s" % (
            int(conn.state.get("dungeon_instance") or 0),
            int(conn.state.get("dungeon_section") or 0))
        floor = dict(D.DEFAULT_FLOOR)
        floor["section"] = int(conn.state.get("dungeon_section") or 0)
        floor["name"] = floors[idx]
        strings = _reconnect_strings(conn, floor, rs)
        D.push_enter(conn, int(conn.state.get("dungeon_instance") or 0),
                     is_reconnect=1, floor=floor, raw_strings=strings)
        return True
    except Exception as e:
        try:
            import game_server as GS
            GS.log("! [断线续玩] 恢复失败，回城：%s %s"
                   % (type(e).__name__, e))
        except Exception:
            pass
        conn.state.pop(SAVE_KEY, None)
        conn.state.pop("in_dungeon", None)
        return False


def on_floor_ready(conn):
    """S_REPLY_GAME_START(18) 后调用；v1 无需额外动作（战斗不续回合）。"""
    return False


def clear(conn):
    conn.state.pop(SAVE_KEY, None)
    conn.state.pop("in_dungeon", None)
