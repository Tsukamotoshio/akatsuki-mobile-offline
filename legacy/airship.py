# -*- coding: utf-8 -*-
"""飞行船（PlayerAirship）服务器侧。

wire（PlayerAirshipServerCmd / ClientCmd，反编译 Game.Player.Airship 考证）：
    上行 PlayerAirshipServerCmd(uint cmd, List<uint> p2, List<string> p3)
    下行 conn.push(R.C_AIRSHIP, uint32=[[cmd], [intargs…]], strings=[[strargs…]])
    下行 intargs[0] = 结果（1 成功，其它失败）；客户端不论成败都会派发上行在等的
    "RECEIVED" 事件，**不回包就一直转圈**，所以失败也要回。
    完整命令表见 docs/protocol/20-airship.md（本地）。

存档 conn.state["airship"]（进 quests.SAVE_KEYS）：
    rank      船等级（airship_upgrade 的 shipRank，0–50）
    cabins    {slot: 舱室}（船上，slot = 场景舱位序号 + 1）
    storage   {storageSlot: 舱室}（舱室仓库）
    unlocked  [slot, …] 已开放的舱位

起始等级：第一次读到没有飞行船数据的存档时定——任务 201（女王生誕祭の支援1，
飞行船解锁）已完成的旧存档从 OLD_SAVE_RANK 级开始，其余从 0 开始（2026-10-20
用户定）。在此之前的桩代码一直报 20 级。

数据：airship_data.json（build_airship_data.py 导出，价格已展开）。
"""
import json
import os

import rpc_ids as R

OLD_SAVE_RANK = 5

# 下行命令（AirshipRpcClientCmd）
C_SYNC, C_CHECK = 1, 2
C_BUY_CABIN, C_SALE_CABIN = 3, 4
C_MOVE_TO_STORAGE, C_MOVE_TO_SHIP = 5, 6
C_UNLOCK_CABIN = 7
C_ADD_CREW, C_REMOVE_CREW = 8, 9
C_UNLOCK_TECH = 16
C_ON_CREW_REMOVED = 17
C_UPGRADE_CABIN = 18
C_UPGRADE_SHIP = 19
C_ADD_MULTIPLE_CREW = 36

# 角色 behavior（RoleBehavior）：编队 2 先发 / 3 替补，船员 11 待机 / 12 生产 / 15 遠征
BHV_NONE, BHV_STARTER, BHV_SUB, BHV_IDLE_CABIN, BHV_PRODUCTION, BHV_EXPEDITION = 0, 2, 3, 11, 12, 15

# 场景里的舱位数（AirshipDefine）：船型 1 / 2 / 3
GATES_BY_MODEL = {1: 9, 2: 14, 3: 18}
# 大舱位（CabinModleType.Medium）：scene_a02 / a03 的 CabinCtrl._cabinGates 里只有第 11 个
# 是 Medium，其余都是 Normal（2026-10-21 从场景包读出）。普通舱位只能放 _cabin_size 1
# 的舱室，大舱位只能放 > 1 的（客户端购买 / 仓库列表就是这么筛的）
MEDIUM_GATES = {11}

_DATA = None


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def data():
    global _DATA
    if _DATA is None:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "airship_data.json")
        with open(p, encoding="utf-8") as f:
            _DATA = json.load(f)
    return _DATA


# ---------------------------------------------------------------------------
# 存档
# ---------------------------------------------------------------------------

def state(conn):
    st = conn.state.get("airship")
    if st is None:
        import quests as Q
        rank = OLD_SAVE_RANK if Q.done(conn, 201) else 0
        st = {"rank": rank, "cabins": {}, "storage": {}, "unlocked": []}
        conn.state["airship"] = st
        _log("> [飞行船] 新建飞行船数据：起始等级 %s" % rank)
    return st


def _persist(conn):
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass


def rank_row(rank):
    return data()["ship_ranks"].get(str(int(rank)))


def ship_model(conn):
    return int(rank_row(state(conn)["rank"])["model"])


def gate_count(conn):
    return GATES_BY_MODEL.get(ship_model(conn), 18)


# ---------------------------------------------------------------------------
# 付费：cost = {"currency": {类型: 数}, "items": {物品 id: 数}}（导出时已展开）
# ---------------------------------------------------------------------------

def can_pay(conn, cost):
    if cost is None:
        return False
    import currency as C
    import items as IT
    return (all(C.get(conn, int(t)) >= int(n) for t, n in cost["currency"].items())
            and all(IT.count(conn, int(i)) >= int(n) for i, n in cost["items"].items()))


def pay(conn, cost):
    """够就全扣（货币推 Update、物品推背包变化）并返回 True；不够什么都不扣。"""
    if not can_pay(conn, cost):
        return False
    import currency as C
    import items as IT
    cur = [(int(t), int(n)) for t, n in cost["currency"].items() if int(n)]
    if cur:
        C.spend(conn, cur)
    for i, n in cost["items"].items():
        if int(n):
            IT.take(conn, int(i), int(n))
    return True


def _player_level(conn):
    import leveling as LV
    return LV.level_of(conn)


# ---------------------------------------------------------------------------
# 同步
# ---------------------------------------------------------------------------

def cabin_json(conn, cab):
    """存档里的舱室 → 客户端 CabinDataInfo。"""
    import airship_bonus as B
    return {
        "cabin_id": int(cab["cabin_id"]), "origin_id": int(cab.get("origin_id") or 0),
        "slot_id": int(cab["slot_id"]), "level": int(cab.get("level") or 0),
        "crew_list": {u: True for u in cab.get("crew") or []},
        "tech_list": {str(t): True for t in cab.get("tech") or []},
        "produce_menu": {},
        "produce_line": produce_lines_json(cab),
        "backing_line": {},
        "produce_line_count": B.produce_line_count(conn, cab),
    }


def produce_lines_json(cab):
    """存档生产线 → 客户端 {line: [recipeId, 总秒数, 剩余秒数, 批数]}（空线不发）。"""
    import airship_prod as P
    out = {}
    for k, ln in (cab.get("produce_line") or {}).items():
        if isinstance(ln, dict):
            out[str(k)] = [int(ln["recipe"]), int(ln["total"]), P.left_seconds(ln), int(ln["count"])]
        elif ln:
            out[str(k)] = list(ln)
    return out


def sync_json(conn):
    st = state(conn)
    return json.dumps({
        "cabin_list": {str(s): cabin_json(conn, c) for s, c in st["cabins"].items()},
        "cabin_storage": {str(s): cabin_json(conn, c) for s, c in st["storage"].items()},
        "unlock_list": {str(s): True for s in st["unlocked"]},
    }, ensure_ascii=False, separators=(",", ":"))


def push_sync(conn):
    conn.push(R.C_AIRSHIP, uint32=[[C_SYNC], [1, int(state(conn)["rank"])]],
              strings=[[sync_json(conn)]])


# ---------------------------------------------------------------------------
# 舰桥改装（UpgradeShip 288）
# ---------------------------------------------------------------------------

def upgrade_ship(conn):
    """当前等级行的 next = 升到下一级的条件和价格。返回 (ok, 原因)。"""
    st = state(conn)
    cur = int(st["rank"])
    nxt = (rank_row(cur) or {}).get("next")
    if rank_row(cur + 1) is None or nxt is None:
        return False, "已是最高等级"
    if _player_level(conn) < int(nxt["level"]):
        return False, "分队等级不足（要 %s）" % nxt["level"]
    if nxt["quest"]:
        import quests as Q
        if not Q.done(conn, int(nxt["quest"])):
            return False, "任务 %s 未完成" % nxt["quest"]
    if not pay(conn, nxt["cost"]):
        return False, "材料不足"
    st["rank"] = cur + 1
    _persist(conn)
    # 成就 9522「エインセル号 Rank3 を改装」：累计值 = 历史最高船等级
    try:
        import achv as A
        c = conn.state.setdefault("achv_cum", {})
        c["cum_cabin_rank3"] = max(int(c.get("cum_cabin_rank3") or 0), cur + 1)
        A.sync_progress(conn)
    except Exception:
        pass
    return True, ""


# ---------------------------------------------------------------------------
# 舱位开放（UnlockCabin 112）
# ---------------------------------------------------------------------------

def unlock_cabin(conn, slot):
    """第 n 个开放的舱位（n = 已开放数 + 1）按 cabin_unlock[n] 收费。"""
    st = state(conn)
    slot = int(slot)
    if not 1 <= slot <= gate_count(conn):
        return False, "舱位 %s 不在当前船型里" % slot
    if slot in st["unlocked"]:
        return False, "舱位 %s 已开放" % slot
    row = data()["cabin_unlock"].get(str(len(st["unlocked"]) + 1))
    if row is None:
        return False, "没有更多可开放的舱位"
    if _player_level(conn) < int(row["level"]):
        return False, "分队等级不足（要 %s）" % row["level"]
    if int(st["rank"]) < int(row["ship_rank"]):
        return False, "船等级不足（要 %s）" % row["ship_rank"]
    if not pay(conn, row["cost"]):
        return False, "ミラ不足"
    st["unlocked"].append(slot)
    _persist(conn)
    return True, ""


# ---------------------------------------------------------------------------
# 舱室：购买 / 放置 / 撤下 / 出售 / 改装 / 设备
# 存档里的舱室：{cabin_id, origin_id, slot_id, level, crew[], tech[], produce_line{}}
# ---------------------------------------------------------------------------

def cabin_row(cabin_id):
    return data()["cabins"].get(str(int(cabin_id)))


def owned_count(conn, origin):
    """同种舱室持有数：船上 + 仓库（客户端 GetPlayerCabinOwnCount 同口径）。"""
    st = state(conn)
    return sum(1 for c in list(st["cabins"].values()) + list(st["storage"].values())
               if int(c["origin_id"]) == int(origin))


def gate_fits(slot, row):
    """普通舱位只放尺寸 1，大舱位只放尺寸 > 1。"""
    return (int(row["size"]) > 1) == (int(slot) in MEDIUM_GATES)


def _check_gate(conn, slot, row):
    st = state(conn)
    if int(slot) not in st["unlocked"]:
        return "舱位 %s 未开放" % slot
    if str(int(slot)) in st["cabins"]:
        return "舱位 %s 已有舱室" % slot
    if not gate_fits(slot, row):
        return "舱位 %s 放不下尺寸 %s 的舱室" % (slot, row["size"])
    return ""


def _stop_work(conn, cab, keep_crew=False):
    """舱室离开船 / 换船员时中止它的工作（客户端同样清空生产线），默认连船员一起撤下。"""
    if not keep_crew:
        cab["crew"] = []
    cab["produce_line"] = {}


def buy_cabin(conn, slot, cabin_id):
    """BuyCabin：只卖商店里那种 rank 0 行（id == origin、type 不是 1 / 8、有价格），买完直接放到舱位。"""
    row = cabin_row(cabin_id)
    if (row is None or int(cabin_id) != int(row["origin"]) or int(row["type"]) in (1, 8)
            or not row["buy_price_id"] or row["buy"] is None):
        return None, "舱室 %s 不在商店里" % cabin_id
    if _player_level(conn) < int(row["buy_level"]):
        return None, "分队等级不足（要 %s）" % row["buy_level"]
    if int(state(conn)["rank"]) < int(row["buy_ship_rank"]):
        return None, "船等级不足（要 %s）" % row["buy_ship_rank"]
    if owned_count(conn, row["origin"]) >= int(row["have_limit"]):
        return None, "已达持有上限 %s" % row["have_limit"]
    why = _check_gate(conn, slot, row)
    if why:
        return None, why
    if not pay(conn, row["buy"]):
        return None, "费用不足"
    cab = {"cabin_id": int(cabin_id), "origin_id": int(row["origin"]), "slot_id": int(slot),
           "level": int(row["rank"]), "crew": [], "tech": [], "produce_line": {}}
    state(conn)["cabins"][str(int(slot))] = cab
    _persist(conn)
    return cab, ""


def move_to_storage(conn, slot):
    """MoveCabinToStorage：撤下到仓库，分配最小的空仓库位。等级、设备保留。"""
    st = state(conn)
    cab = st["cabins"].get(str(int(slot)))
    if cab is None:
        return 0, "舱位 %s 没有舱室" % slot
    if busy_kind(conn, cab) == BHV_EXPEDITION:
        return 0, "遠征中的舱室不能撤下"
    sslot = 1
    while str(sslot) in st["storage"]:
        sslot += 1
    old_crew = list(cab["crew"])
    _stop_work(conn, cab)
    del st["cabins"][str(int(slot))]
    cab["slot_id"] = sslot
    st["storage"][str(sslot)] = cab
    _persist(conn)
    if old_crew:
        push_behavior(conn, uids=old_crew)
    return sslot, ""


def move_to_ship(conn, sslot, slot):
    """MoveCabinToShip：从仓库放到舱位。"""
    st = state(conn)
    cab = st["storage"].get(str(int(sslot)))
    if cab is None:
        return False, "仓库位 %s 没有舱室" % sslot
    why = _check_gate(conn, slot, cabin_row(cab["cabin_id"]))
    if why:
        return False, why
    del st["storage"][str(int(sslot))]
    cab["slot_id"] = int(slot)
    st["cabins"][str(int(slot))] = cab
    _persist(conn)
    return True, ""


def _refund(conn, cost):
    import currency as C
    import items as IT
    for t, n in cost["currency"].items():
        C.grant(conn, int(t), int(n))
    for i, n in cost["items"].items():
        IT.grant(conn, int(i), int(n))


def sale_cabin(conn, sslot):
    """SaleCabin：只能卖仓库里的（客户端只从仓库删），按当前等级行的 _sale_price 退钱。"""
    st = state(conn)
    cab = st["storage"].get(str(int(sslot)))
    if cab is None:
        return False, "仓库位 %s 没有舱室" % sslot
    row = cabin_row(cab["cabin_id"])
    del st["storage"][str(int(sslot))]
    if row and row["sale"]:
        _refund(conn, row["sale"])
    _persist(conn)
    return True, ""


def upgrade_cabin(conn, slot):
    """UpgradeCabin：付当前等级行的 _upgrade_price，换成 _upgrade_cabin_id 那一行。"""
    cab = state(conn)["cabins"].get(str(int(slot)))
    if cab is None:
        return None, "舱位 %s 没有舱室" % slot
    row = cabin_row(cab["cabin_id"])
    nxt = cabin_row(row["upgrade_to"]) if row and row["upgrade_to"] else None
    if nxt is None or row["upgrade"] is None:
        return None, "已是最高等级"
    if not pay(conn, row["upgrade"]):
        return None, "材料不足"
    cab["cabin_id"] = int(row["upgrade_to"])
    cab["level"] = int(nxt["rank"])
    _persist(conn)
    _achv_bump(conn, "cum_cabin_remodel")       # 9523 キャビン改装
    return cab, ""


def unlock_tech(conn, slot, tech_id):
    """UnlockCabinTech：设备要在该舱的设备组里、techRank ≤ 舱室当前 rank（客户端同判）。"""
    cab = state(conn)["cabins"].get(str(int(slot)))
    if cab is None:
        return False, "舱位 %s 没有舱室" % slot
    row = cabin_row(cab["cabin_id"])
    tech = data()["techs"].get(str(int(tech_id)))
    group = data()["tech_groups"].get(str(int(row["tech_group"])), [])
    if tech is None or int(tech_id) not in group:
        return False, "设备 %s 不属于这个舱室" % tech_id
    if int(tech_id) in cab["tech"]:
        return False, "设备 %s 已解锁" % tech_id
    if int(tech["rank"]) > int(row["rank"]):
        return False, "舱室等级不足（设备要 %s）" % tech["rank"]
    if not pay(conn, tech["cost"]):
        return False, "材料不足"
    cab["tech"].append(int(tech_id))
    _persist(conn)
    _achv_bump(conn, "cum_cabin_facility")      # 9524 キャビン改造設備の設置
    return True, ""


def _achv_bump(conn, key):
    _achv_bump_n(conn, key, 1)


def _achv_bump_n(conn, key, n):
    try:
        import achv as Ach
        Ach.bump(conn, key, n)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 船员与角色 behavior
# 角色 JSON 的 "behavior": {"id": RoleBehavior, "is_real": true}（客户端 BehaviorInfo）；
# 变化时推 Role ChangeBehavior(564)：intargs[0] = 角色实例 pid，strargs[0] = BehaviorInfo。
# 编队成员也要报 2 / 3，客户端的船员候选列表靠它排除在队的角色（GetCrewList）。
# ---------------------------------------------------------------------------

def team_rids(conn):
    """(先发 rid 列表, 替补 rid 列表)。先发最多 4 人。"""
    import player_data as PD
    return ([int(r) for r in PD.deploy_ids(conn)][:4],
            [int(r) for r in (conn.state.get("team_sub") or [])])


def busy_kind(conn, cab):
    """舱室正在做的事：遠征 → 15，生产线上有活 → 12，否则 0。"""
    if (conn.state.get("airship") or {}).get("expeditions", {}).get(str(cab["slot_id"])):
        return BHV_EXPEDITION
    if any(line for line in (cab.get("produce_line") or {}).values()):
        return BHV_PRODUCTION
    return 0


def is_expedition_member(conn, uid):
    """正在遠征的成员不能被解雇；遠征记录是成员归属的权威来源。"""
    expeditions = (conn.state.get("airship") or {}).get("expeditions") or {}
    return any(uid in (expedition.get("members") or [])
               for expedition in expeditions.values())


def expedition_members_in_team(conn, raw):
    """EditTeam(258) 要编进队、但正在遠征的船员 uid（非空就整次拒绝保存）。

    on_team_changed 会把编进队的船员 drop_crew 撤下，但不动遠征记录——
    遠征成员要是被编进队，遠征就成了孤儿（仍可领取、仍给该成员加经验）。
    和舱室 move/remove、解雇一样，遠征中的成员不能动。队伍按 rid 判定，
    所以同 rid 的非複製体实例在遠征中也算。"""
    import json
    import player_data as PD
    try:
        obj = json.loads(raw)
        uids = [u for grp in obj[:2] for u in (grp or []) if u]
    except (ValueError, TypeError):
        return []
    idx = PD.uid_index(conn)
    rids = {int(idx[u][0]) for u in uids if u in idx}
    hit = {u for u in uids if is_expedition_member(conn, u)}
    hit |= {u for u, (rid, dupe) in idx.items()
            if not dupe and int(rid) in rids and is_expedition_member(conn, u)}
    return sorted(hit)


def crew_slot_of(conn, uid):
    for slot, cab in (conn.state.get("airship") or {}).get("cabins", {}).items():
        if uid in cab["crew"]:
            return int(slot)
    return 0


def behavior_info(conn, uid, rid, is_dupe=False):
    """角色实例的 behavior；空闲返回 None（不发字段）。"""
    slot = crew_slot_of(conn, uid)
    if slot:
        cab = conn.state["airship"]["cabins"][str(slot)]
        return {"id": busy_kind(conn, cab) or BHV_IDLE_CABIN, "is_real": True}
    if not is_dupe:
        starters, subs = team_rids(conn)
        if int(rid) in starters:
            return {"id": BHV_STARTER, "is_real": True}
        if int(rid) in subs:
            return {"id": BHV_SUB, "is_real": True}
    return None


def push_behavior(conn, uids=None, rids=None):
    """给这些角色实例（uid 或本体 rid）推 ChangeBehavior(564)。"""
    import player_data as PD
    want_u, want_r = set(uids or ()), {int(r) for r in (rids or ())}
    for pid, uid, rid in PD.role_instances(conn):
        if uid in want_u or (int(pid) == int(rid) and int(rid) in want_r):
            info = behavior_info(conn, uid, rid, "#" in uid) or {"id": BHV_NONE, "is_real": False}
            conn.push(R.C_ROLE, uint32=[[564], [int(pid)]],
                      strings=[[json.dumps(info, separators=(",", ":"))]])


def _remove_from_cabins(conn, uids, keep_slot=0):
    """把这些 uid 从所在舱室移走（该舱的活同时中止）。返回 {uid: 原舱位}。"""
    st = conn.state.get("airship")
    if not st:                          # 没碰过飞行船的存档，别顺手建档
        return {}
    gone = {}
    for slot, cab in st["cabins"].items():
        if int(slot) == int(keep_slot):
            continue
        hit = [u for u in cab["crew"] if u in uids]
        if hit:
            for u in hit:
                gone[u] = int(slot)
            cab["crew"] = [u for u in cab["crew"] if u not in uids]
            _stop_work(conn, cab, keep_crew=True)
    return gone


def set_crew(conn, slot, uids):
    """AddMultipleCrew：整组设为该舱船员。返回 (ok, 原因, 被抽走船员的原舱位列表)。

    客户端同样把被抽走的舱和目标舱的生产线都清掉（HandleAddMultipleCrew），所以
    换人会中止工作；遠征中的舱不能换（客户端按钮就是灰的）。"""
    import player_data as PD
    st = state(conn)
    cab = st["cabins"].get(str(int(slot)))
    if cab is None:
        return False, "舱位 %s 没有舱室" % slot, []
    uids = list(dict.fromkeys(u for u in uids if u))
    if len(uids) > int(cabin_row(cab["cabin_id"])["people_limit"]):
        return False, "超过船员上限", []
    idx = PD.uid_index(conn)
    starters, subs = team_rids(conn)
    for u in uids:
        ent = idx.get(u)
        if ent is None:
            return False, "没有这个角色 %s" % u, []
        if not ent[1] and int(ent[0]) in starters + subs:
            return False, "角色 %s 在编队里" % u, []
    touched = [cab] + [st["cabins"][str(crew_slot_of(conn, u))] for u in uids
                       if crew_slot_of(conn, u) and crew_slot_of(conn, u) != int(slot)]
    if any(busy_kind(conn, c) == BHV_EXPEDITION for c in touched):
        return False, "遠征中的舱室不能换船员", []
    import airship_bonus as B
    projected_cabins = {}
    for cabin_slot, existing in st["cabins"].items():
        projected_cab = dict(existing)
        if int(cabin_slot) == int(slot):
            projected_cab["crew"] = uids
        else:
            projected_cab["crew"] = [u for u in existing["crew"] if u not in uids]
        projected_cabins[cabin_slot] = projected_cab
    projected_crew = {u for c in projected_cabins.values() for u in c["crew"]}
    if len(projected_crew) > B.ship_stats(conn, cabins=projected_cabins)["passengers"]:
        return False, "超过全船乘员上限", []
    old = list(cab["crew"])
    gone = _remove_from_cabins(conn, set(uids), keep_slot=slot)
    _stop_work(conn, cab, keep_crew=True)
    cab["crew"] = uids
    _persist(conn)
    push_behavior(conn, uids=set(uids) | set(old))
    return True, "", sorted(set(gone.values()))


def remove_crew(conn, slot):
    """RemoveCabinCrew：撤下该舱全部船员，工作中止。"""
    cab = state(conn)["cabins"].get(str(int(slot)))
    if cab is None:
        return False, "舱位 %s 没有舱室" % slot
    if busy_kind(conn, cab) == BHV_EXPEDITION:
        return False, "遠征中的舱室不能撤下船员"
    old = list(cab["crew"])
    _stop_work(conn, cab)
    _persist(conn)
    push_behavior(conn, uids=old)
    return True, ""


def drop_crew(conn, uids, push=True):
    """服务器侧强行撤下这些角色的船员身份（编队占用、解雇）：推 OnCrewRemoved(17)。"""
    gone = _remove_from_cabins(conn, set(uids))
    if not gone:
        return []
    _persist(conn)
    conn.push(R.C_AIRSHIP, uint32=[[C_ON_CREW_REMOVED], []],
              strings=[[json.dumps({"remove_crew_list": {u: True for u in gone}},
                                   separators=(",", ":"))]])
    if push:
        push_behavior(conn, uids=set(gone))
    return sorted(gone)


def on_team_changed(conn, old_rids):
    """队伍保存之后：编进队的船员撤下，受影响角色的 behavior 重推。"""
    import player_data as PD
    starters, subs = team_rids(conn)
    now = set(starters + subs)
    clash = [u for u, (rid, dupe) in PD.uid_index(conn).items()
             if not dupe and int(rid) in now and crew_slot_of(conn, u)]
    if clash:
        drop_crew(conn, clash, push=False)
    push_behavior(conn, rids={int(r) for r in old_rids} | now)


# ---------------------------------------------------------------------------
# 分发
# ---------------------------------------------------------------------------

def handle(conn, u32, u64, s32, strs):
    cmd = u32[0][0] if u32 and u32[0] else 0
    args = [int(x) for x in (u32[1] if len(u32) > 1 and u32[1] else [])]
    if cmd == 16:                       # Sync
        push_sync(conn)
    elif cmd == 32:                     # Check：客户端 Check(2) 是空分支，回空包即可
        conn.push(R.C_AIRSHIP, uint32=[[C_CHECK], []], strings=[[]])
    elif cmd == 288:                    # UpgradeShip
        ok, why = upgrade_ship(conn)
        rank = int(state(conn)["rank"])
        conn.push(R.C_AIRSHIP, uint32=[[C_UPGRADE_SHIP], [1 if ok else 0, rank]], strings=[[]])
        _log("> [飞行船] 舰桥改装 %s" % ("→ %s 级" % rank if ok else "失败：" + why))
    elif cmd == 112:                    # UnlockCabin [slot]
        slot = args[0] if args else 0
        ok, why = unlock_cabin(conn, slot)
        conn.push(R.C_AIRSHIP, uint32=[[C_UNLOCK_CABIN], [1 if ok else 0, slot]], strings=[[]])
        _log("> [飞行船] 开放舱位 %s %s" % (slot, "成功" if ok else "失败：" + why))
    elif cmd == 80:                     # BuyCabin [slot, cabinId]
        slot, cid = (args + [0, 0])[:2]
        cab, why = buy_cabin(conn, slot, cid)
        _reply(conn, C_BUY_CABIN, cab is not None, [slot],
               [json.dumps(cabin_json(conn, cab), ensure_ascii=False, separators=(",", ":"))] if cab else [])
        _log("> [飞行船] 购买舱室 %s → 舱位 %s %s" % (cid, slot, "成功" if cab else "失败：" + why))
    elif cmd == 48:                     # MoveCabinToStorage [slot]
        slot = args[0] if args else 0
        sslot, why = move_to_storage(conn, slot)
        _reply(conn, C_MOVE_TO_STORAGE, bool(sslot), [slot, sslot])
        _log("> [飞行船] 撤下舱位 %s → 仓库 %s %s" % (slot, sslot, "成功" if sslot else "失败：" + why))
    elif cmd == 64:                     # MoveCabinToShip [storageSlot, slot]
        sslot, slot = (args + [0, 0])[:2]
        ok, why = move_to_ship(conn, sslot, slot)
        _reply(conn, C_MOVE_TO_SHIP, ok, [sslot, slot])
        _log("> [飞行船] 仓库 %s → 舱位 %s %s" % (sslot, slot, "成功" if ok else "失败：" + why))
    elif cmd == 96:                     # SaleCabin [storageSlot]
        sslot = args[0] if args else 0
        ok, why = sale_cabin(conn, sslot)
        _reply(conn, C_SALE_CABIN, ok, [sslot])
        _log("> [飞行船] 出售仓库 %s %s" % (sslot, "成功" if ok else "失败：" + why))
    elif cmd == 272:                    # UpgradeCabin [slot]
        slot = args[0] if args else 0
        cab, why = upgrade_cabin(conn, slot)
        _reply(conn, C_UPGRADE_CABIN, cab is not None,
               [slot, cab["cabin_id"], cab["level"]] if cab else [slot, 0, 0])
        _log("> [飞行船] 改装舱位 %s %s" % (slot, "→ %s" % cab["cabin_id"] if cab else "失败：" + why))
    elif cmd == 256:                    # UnlockCabinTech [slot, techId]
        slot, tid = (args + [0, 0])[:2]
        ok, why = unlock_tech(conn, slot, tid)
        _reply(conn, C_UNLOCK_TECH, ok, [slot, tid])
        _log("> [飞行船] 舱位 %s 设备 %s %s" % (slot, tid, "成功" if ok else "失败：" + why))
    elif cmd in (304, 320, 336, 352, 368, 400, 560):       # 生产
        import airship_prod
        airship_prod.handle(conn, cmd, args)
    elif cmd == 544:                    # AddMultipleCrew [slot] + strings [uid…]
        slot = args[0] if args else 0
        uids = [u for u in (strs[0] if strs and strs[0] else []) if u]
        ok, why, frm = set_crew(conn, slot, uids)
        _reply(conn, C_ADD_MULTIPLE_CREW, ok, [slot] + (frm if ok else []), uids if ok else [])
        _log("> [飞行船] 舱位 %s 设船员 %s %s" % (slot, uids, "成功" if ok else "失败：" + why))
    elif cmd == 144:                    # RemoveCabinCrew [slot]
        slot = args[0] if args else 0
        ok, why = remove_crew(conn, slot)
        _reply(conn, C_REMOVE_CREW, ok, [slot])
        _log("> [飞行船] 舱位 %s 撤下船员 %s" % (slot, "成功" if ok else "失败：" + why))
    elif cmd == 128:                    # AddCabinCrew：客户端没有调用点（被 544 取代），只回失败
        slot = args[0] if args else 0
        _reply(conn, C_ADD_CREW, False, [slot, 0, 0], ["", ""])
    else:
        _log("! [飞行船] 未实装的命令 %s %s" % (cmd, args))


def _reply(conn, ccmd, ok, ints, strings=()):
    conn.push(R.C_AIRSHIP, uint32=[[ccmd], [1 if ok else 0] + [int(x) for x in ints]],
              strings=[list(strings)])
