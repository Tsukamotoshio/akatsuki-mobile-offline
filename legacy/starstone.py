# -*- coding: utf-8 -*-
"""星石（メディカルクォーツ）服务器侧：发放 / 图鉴属性 / 镶嵌 / 取下 / 强化（③⁸¹）。

背景（2026-10-18 用户："我明明鉴定过星石但是哪里都找不到"）：
    ★NメディカルクォーツBOX（item 407-412/441）鉴定结果是 **空**——它们的
    itemdrop（28201-28207）条目全是 type=4 的**嵌套池**，而 `rewards._add`
    只认 type 1/2/3，嵌套池整块被丢弃（日志 `★6メディカルクォーツBOX x1
    -> (空)` 实锤）。属性箱（413-448）是直接列出 13 种星石的池，旧"全条目
    发放"语义会一次给 13 颗，也不对——星石箱应该是**随机 1 颗**。

星石数据模型（客户端反编译）：
    * 物品 class=16，走背包类型 16（ClientBackpackType.StarStone）。
    * `item.attr["star_stone"]` = StarStoneData JSON（StarStoneData.cs）：
        star_stone_uid / item_id / item_sid / backpack_type /
        stone_design_id(=item._param1) / insert_plate_role_uid /
        extra_rule_first / element_sum_tbl / level_tbl / attr_list
    * 客户端 PlayerBackpack 反编译 L1204：**只有完整背包同步(82)** 时才把
      class16+attr.star_stone 注册进 PlayerStarStone；145 增量不注册。
      所以发放/改动后必须另推 C_STAR_STONE(-1501396049)：
        cmd1 updateStarStoneData: strings=[uid, json]
        cmd2 removeStarStoneData: strings=[uid]
    * 星盘星石槽引用的是**物品 uid**（items._item_json 的 "item-<slot>"）。

上行（PlayerStarStoneServerCmd = S_STAR_STONE -1490219975，RT 无条件 pop
uint32[0]/uint32[1]/strings[0]）：
    cmd1 insertStarStone:  intargs=[roleGroupId, socketNum], strings=[roleUid, stoneUid]
    cmd2 takeOutStarStone: intargs=[socketNum],            strings=[stoneUid]
    cmd3 strengthen:       intargs=[count], strings=[牺牲uid..., 目标uid]
强化经验 = item_exp[expGroup][lv]._exp；升级曲线 = level[levelGroup] +
level_ival（客户端 Level.CalcNewLv 同款）。升级花费 = cost[upgradePrice]，
按每级进度比例 × 数量（客户端 UITransmuteCost 同款，向上取整）。
"""
import json
import math
import random
import zlib

import design as D
import rpc_ids as R

STONE_CLASS = 16
_BP_STONE = 16


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def _item_row(iid):
    return D.table("item").get(str(int(iid))) or {}


def is_stone(iid):
    try:
        return int(_item_row(iid).get("_class") or 0) == STONE_CLASS
    except (TypeError, ValueError):
        return False


def design_id_of(iid):
    return int(_item_row(iid).get("_param1") or 0)


def stone_row(iid):
    return D.table("star_stone").get(str(design_id_of(iid)))


def uid_of_slot(slot):
    return "item-%s" % int(slot)


def slot_of_uid(uid):
    s = str(uid or "")
    if not s.startswith("item-"):
        return 0
    try:
        return int(s[5:])
    except ValueError:
        return 0


# ---------------------------------------------------------------------------
# 等级 / 经验 / 花费
# ---------------------------------------------------------------------------

def level_row(gid):
    return D.table("level").get(str(int(gid))) or {}


def level_caps(gid):
    """{lv: (xpCap, lvAutoUpdate)} —— 客户端 DesignLevelRow.OnParsed 同款。"""
    row = level_row(gid)
    lo = int(row.get("_lvMin") or 0)
    hi = int(row.get("_lvMax") or 0)
    start = int(row.get("_ivalIdStart") or 0)
    ivals = D.table("level_ival")
    out = {}
    n = start
    for lv in range(lo, hi + 1):
        r = ivals.get(str(n)) or {}
        out[lv] = (int(r.get("_xpCap") or 0),
                   1 if int(r.get("_lvAutoUpdate") or 0) else 0)
        n += 1
    return out


def lv_min(gid):
    return int(level_row(gid).get("_lvMin") or 0)


def lv_max(gid):
    return int(level_row(gid).get("_lvMax") or 0)


def calc_level_up(gid, lv, xp, add_xp):
    """客户端 Level.CalcNewLv 同款。返回 (new_lv, new_xp, [(lv, rate)...])。"""
    caps = level_caps(gid)
    hi = lv_max(gid)
    cur_lv = int(lv)
    cur_xp = int(xp)
    left = int(add_xp)
    proc = []
    guard = 0
    while left > 0 and guard < 200:
        guard += 1
        cap = caps.get(cur_lv, (0, 0))[0]
        auto = caps.get(cur_lv, (0, 0))[1]
        if cur_lv >= hi:
            cur_xp = 0
            break
        need = max(cap - cur_xp, 0)
        if need <= 0:
            if auto:
                proc.append((cur_lv, 1.0))
                cur_lv += 1
                cur_xp = 0
                continue
            cur_xp = cap
            break
        if left >= need:
            proc.append((cur_lv, 1.0))
            if auto:
                cur_lv += 1
                cur_xp = 0
                left -= need
            else:
                cur_xp = cap
                left = 0
        else:
            proc.append((cur_lv, float(left) / float(cap or 1)))
            cur_xp += left
            left = 0
    return cur_lv, cur_xp, proc


def item_exp_group(iid):
    row = stone_row(iid) or {}
    return int(row.get("_expGroup") or 0)


def sacrifice_exp(iid, lv):
    gid = item_exp_group(iid)
    best = None
    for r in D.table("item_exp").values():
        if int(r.get("_group") or 0) != gid:
            continue
        if int(r.get("_lv") or 0) == int(lv):
            best = int(r.get("_exp") or 0)
            break
    return int(best or 0)


def _cost_row(cost_id):
    return D.table("cost").get(str(int(cost_id))) or {}


def _cost_lines(cost_id, rates):
    """[(ctype, amount)] + [(iid, amount)]（按 rates=[(lv,rate)] 逐级累加）。"""
    row = _cost_row(cost_id)
    cur = {}
    items = {}
    if not row:
        return cur, items
    for lv, rate in rates:
        if rate <= 0:
            continue
        ctypes = row.get("_currType") or []
        camts = row.get("_currAmount") or []
        for t, a in zip(ctypes, camts):
            if int(t or 0) and int(a or 0):
                n = int(math.ceil(rate * int(a)))
                cur[int(t)] = cur.get(int(t), 0) + max(n, 1)
        iids = row.get("_itemId") or []
        iamts = row.get("_itemAmount") or []
        for i, a in zip(iids, iamts):
            if int(i or 0) and int(a or 0):
                n = int(math.ceil(rate * int(a)))
                items[int(i)] = items.get(int(i), 0) + max(n, 1)
    return cur, items


# ---------------------------------------------------------------------------
# 物品记录上的星石数据
# ---------------------------------------------------------------------------

def _element_list(row):
    out = {}
    for i in range(1, 8):
        v = int(row.get("_element%d" % i) or 0)
        if v:
            out[str(i)] = v
    return out


def new_stone_attr(iid, slot):
    """新星石的 item.attr（StarStoneData JSON；uid 必须与背包 uid 一致）。"""
    row = stone_row(iid) or {}
    gid = int(row.get("_levelGroup") or 0)
    uid = uid_of_slot(slot)
    ss = {
        "star_stone_uid": uid,
        "item_id": int(iid),
        "item_sid": int(slot),
        "backpack_type": _BP_STONE,
        "stone_design_id": design_id_of(iid),
        "insert_plate_role_uid": "",
        "extra_rule_first": 0,
        "element_sum_tbl": _element_list(row),
        "level_tbl": {"id": gid, "type": 0, "uid": uid,
                      "lv": lv_min(gid), "xp": 0},
        "attr_ver": ATTR_VER,
        "attr_list": {},
    }
    ss["attr_list"] = gen_attr_list(iid, ss)
    return {"star_stone": ss}


# ---------------------------------------------------------------------------
# 星石属性生成
# ---------------------------------------------------------------------------
# 客户端只显示服务器下发的 attr_list（StarStoneData.GetAttrs）。原版服务端
# 的星石属性表不在客户端 design 包里（star_stone 只有七元素），按官方社区
# 考证的规则生成（白龍 blog 2019-09/2019-10「メディカルクオーツ」+ wikiwiki）：
#
#   1. 星石 rank = 1..7（_levelGroup 2001..2007；特殊石回退 item._rarity）。
#   2. rank 1-5 只有 1 条「基础属性」；rank 6-7 还有 1 条「追加属性」。
#      基础属性 = 从 6 项（HP/EP/STR/ATS/DEF/ADF）随机 1 项；
#      追加属性 = 再随机 1 项（可与基础相同，客户端 GetAttrs 会相加）。
#   3. **基础属性**的数值由「副属性」决定：副属性在 A 表里包含该 stat →
#      Base A，否则 Base B。**追加属性**固定为 rank1 Base B（截图为证：
#      rank6 风/空石 HP300 + ADF15、土石 HP350 + ATS5、火石 HP300+HP50）。
#   4. 各 rank 的 Base B / Base A 表（rank: B/A）：
#        HP       50/100 100/150 150/200 200/250 250/300 300/350 500/600
#        EP/STR/ATS 5/10   10/15   15/20   20/25   25/30   30/35   50/60
#        DEF/ADF   15/30   30/45   45/60   60/75   75/90   90/105 150/180
#   5. 副属性 A 表：地=HP/DEF、水=HP/ADF、火=STR/DEF、風=ADF/EP、
#      時=ATS/STR、空=ADF/DEF、幻=ATS/EP。
#
# 同一名称的星石效果是随机的（wiki 明说），所以基础/追加 stat 用稳定的
# uid 种子随机；数值表是官方精确值，不再用旧版的“元素点数×系数”近似。
# attr_ver 用来识别旧版错误数据：不等于 2 的登录时全部重生成。
ATTR_VER = 2

_ATTR_IDS = (1, 3, 6, 7, 8, 9)          # HP / EP / STR / DEF / ATS / ADF
_RANK_BASE = {
    1: {1: 50, 3: 5, 6: 5, 7: 15, 8: 5, 9: 15},
    2: {1: 100, 3: 10, 6: 10, 7: 30, 8: 10, 9: 30},
    3: {1: 150, 3: 15, 6: 15, 7: 45, 8: 15, 9: 45},
    4: {1: 200, 3: 20, 6: 20, 7: 60, 8: 20, 9: 60},
    5: {1: 250, 3: 25, 6: 25, 7: 75, 8: 25, 9: 75},
    6: {1: 300, 3: 30, 6: 30, 7: 90, 8: 30, 9: 90},
    7: {1: 500, 3: 50, 6: 50, 7: 150, 8: 50, 9: 150},
}
_RANK_A = {
    1: {1: 100, 3: 10, 6: 10, 7: 30, 8: 10, 9: 30},
    2: {1: 150, 3: 15, 6: 15, 7: 45, 8: 15, 9: 45},
    3: {1: 200, 3: 20, 6: 20, 7: 60, 8: 20, 9: 60},
    4: {1: 250, 3: 25, 6: 25, 7: 75, 8: 25, 9: 75},
    5: {1: 300, 3: 30, 6: 30, 7: 90, 8: 30, 9: 90},
    6: {1: 350, 3: 35, 6: 35, 7: 105, 8: 35, 9: 105},
    7: {1: 600, 3: 60, 6: 60, 7: 180, 8: 60, 9: 180},
}
_A_STATS = {1: (1, 7), 2: (1, 9), 3: (6, 7), 4: (9, 3),
            5: (8, 6), 6: (9, 7), 7: (8, 3)}


def _item_rarity(iid):
    try:
        import design as D
        row = D.table("item").get(str(int(iid))) or {}
        return int(row.get("_rarity") or 1)
    except Exception:
        return 1


def _rank_of(iid, ss):
    """星石 rank（1-7）：_levelGroup 2001-2007 优先，否则 item._rarity。"""
    row = stone_row(iid) or {}
    lg = int(row.get("_levelGroup") or 0)
    if 2001 <= lg <= 2007:
        return lg - 2000
    return max(1, min(7, _item_rarity(iid)))


def _sub_element(main, elems):
    """副属性 = 除主属性外元素值最高的那个；单属性石 = 主属性。"""
    best = None
    for e, n in elems.items():
        if e == main or n <= 0:
            continue
        if best is None or int(n) > best[1] or \
                (int(n) == best[1] and int(e) < best[0]):
            best = (int(e), int(n))
    return best[0] if best else int(main)


def gen_attr_list(iid, ss):
    """按官方 rank 表 + 副属性生成 attr_list。

    返回 {key: {"id": RoleAttribute, "value_type": 1, "value": n}}。
    rank<=5 = 1 条；rank>=6 = 2 条（基础 + 追加）。同一 stat 的两条由
    客户端 StarStoneData.GetAttrs 相加（截图的 HP300+HP50=HP350 同款）。
    """
    row = stone_row(iid) or {}
    main = int(row.get("_slotElementType") or 0)
    elems = {}
    for k, v in (ss.get("element_sum_tbl") or {}).items():
        try:
            e, n = int(k), int(v)
        except (TypeError, ValueError):
            continue
        if e and n > 0:
            elems[e] = n
    if not elems and main:
        elems[main] = 1
    if not elems:
        return {}
    rank = _rank_of(iid, ss)
    sub = _sub_element(main, elems)
    a_stats = set(_A_STATS.get(sub, ()))
    # 稳定种子：uid（item-<slot>）不变则每次登录/重启结果一致。
    seed_src = str(ss.get("star_stone_uid") or ss.get("item_sid") or 0)
    seed = ((zlib.crc32(seed_src.encode("utf-8")) & 0xffffffff) * 1000003
            + int(iid))
    rng = random.Random(seed)
    basic = rng.choice(_ATTR_IDS)
    basic_val = (_RANK_A[rank][basic] if basic in a_stats
                 else _RANK_BASE[rank][basic])
    stats = [(basic, basic_val)]
    if rank >= 6:
        extra = rng.choice(_ATTR_IDS)
        stats.append((extra, _RANK_BASE[1][extra]))
    out = {}
    for i, (st, val) in enumerate(stats):
        out[str(i)] = {"id": int(st), "value_type": 1, "value": int(val)}
    return out


def heal_attrs(conn):
    """旧版/空 attr_list → 按官方 rank 表重生成并推送（登录 StarPlate 同步时调用）。

    attr_ver != 2 的星石全部重算（旧版“元素点数×系数”数值错误）；
    版本已是最新的不重复推。
    """
    n = 0
    for slot, iid, rec, ss in iter_stones(conn):
        if ss.get("attr_ver") == ATTR_VER:
            continue
        ss["attr_ver"] = ATTR_VER
        ss["attr_list"] = gen_attr_list(iid, ss)
        rec.setdefault("attr", {})["star_stone"] = ss
        push_stone(conn, ss.get("star_stone_uid") or uid_of_slot(slot), ss)
        n += 1
    if n:
        for role_uid, e in (conn.state.get("star_plates") or {}).items():
            if (e or {}).get("star_stone_list"):
                recalc_attr_sum(conn, role_uid)
                push_plate(conn, role_uid)
        try:
            import quests as Q
            Q.persist(conn)
        except Exception:
            pass
        _log("> [星石] 补生成属性：%d 颗" % n)
    return n


def stone_of_record(rec):
    ss = ((rec or {}).get("attr") or {}).get("star_stone")
    return ss if isinstance(ss, dict) else None


def iter_stones(conn):
    """[(slot, iid, rec, ss)] —— 遍历背包里所有星石记录。"""
    import items as IT
    out = []
    for key, rec in list((conn.state.get("items") or {}).items()):
        try:
            iid = IT._key_iid(key)
        except (TypeError, ValueError):
            continue
        if not is_stone(iid):
            continue
        ss = stone_of_record(rec)
        if not ss:
            ss = new_stone_attr(iid, rec.get("slot") or 0)["star_stone"]
            rec.setdefault("attr", {})["star_stone"] = ss
        out.append((int(rec.get("slot") or 0), int(iid), rec, ss))
    out.sort()
    return out


def by_uid(conn, uid):
    slot = slot_of_uid(uid)
    for s, iid, rec, ss in iter_stones(conn):
        if s == slot or str(ss.get("star_stone_uid")) == str(uid):
            return s, iid, rec, ss
    return None


# ---------------------------------------------------------------------------
# 推送
# ---------------------------------------------------------------------------

def push_stone(conn, uid, ss):
    conn.push(R.C_STAR_STONE, uint32=[[1], []],
              strings=[[str(uid),
                        json.dumps(ss, ensure_ascii=False,
                                   separators=(",", ":"))]])


def push_remove(conn, uid):
    conn.push(R.C_STAR_STONE, uint32=[[2], []], strings=[[str(uid)]])


def push_plate(conn, role_uid):
    import starplate as SP
    try:
        rid = int(str(role_uid).split("-")[-1])
        rg = SP._role_group(rid)
    except (TypeError, ValueError):
        rg = 0
    SP._push_one(conn, role_uid, rg)


def _plate_group(role_uid):
    import starplate as SP
    try:
        return SP._role_group(int(str(role_uid).split("-")[-1]))
    except (TypeError, ValueError):
        return 0


def plate_entry(conn, role_uid):
    import starplate as SP
    return SP.entry_of(conn, role_uid, _plate_group(role_uid))


def _plate_design(role_group, group_id):
    """该 role_group / LINE 组的设计行（取 _level 最小的那行）。"""
    best = None
    for row in D.table("star_plate").values():
        if int(row.get("_roleGroup") or 0) != int(role_group):
            continue
        if int(row.get("_slotSkillGroup") or 0) != int(group_id):
            continue
        if best is None or int(row.get("_level") or 0) < int(best.get("_level") or 0):
            best = row
    return best


def _socket_element(role_group, group_id, socket_num):
    row = _plate_design(role_group, group_id)
    if not row:
        return 0
    vals = [int(x) for x in str(row.get("_slotElement") or "").split(",") if x != ""]
    idx = int(socket_num) - 1
    if 0 <= idx < len(vals):
        return vals[idx]
    return 0


def _active_sockets(role_group, group_id):
    """当前 LINE 组的有效槽集合（star_plate._activeSlot；无设计行返回 None）。"""
    try:
        row = _plate_design(int(role_group), int(group_id)) or {}
        raw = str(row.get("_activeSlot") or "")
        out = set()
        for x in raw.split(","):
            x = x.strip()
            if x:
                out.add(int(x))
        return out or None
    except Exception:
        return None


def recalc_attr_sum(conn, role_uid):
    """星盘 attr_sum_list = **所有已镶嵌星石** attr_list 的合计。

    ★ 2026-10-19（用户实报"有的星石装备上去属性面板 ATS 不加"）：
      客户端 `PlayerStarPlate.GetAttrs` 直接遍历 `attrSumList` 作为角色属性，
      并且预览换石时会**从 attrSumList 里减掉该槽当前星石**（反编译
      L345442-345499）。如果 attrSum 只算当前 LINE 的有效槽，槽 2/7 这类
      非有效槽的星石会被减出负数/报「星石属性不存在於星盤屬性中」，
      实际面板也不加 ATS。
      **正确语义**：星石属性 = 所有已镶嵌星石（与 LINE 无关）；
      只有**七元素合计/LINE 技能**才只算当前 LINE 的 `_activeSlot`
      （客户端 `GetSumElement` 自己算，不依赖本字段）。
    """
    e = plate_entry(conn, role_uid)
    total = {}
    for sock, uid in (e.get("star_stone_list") or {}).items():
        got = by_uid(conn, uid)
        if not got:
            continue
        for a in (got[3].get("attr_list") or {}).values():
            if not isinstance(a, dict):
                continue
            key = (int(a.get("id") or 0), int(a.get("value_type") or 0))
            total[key] = total.get(key, 0) + int(a.get("value") or 0)
    e["attr_sum_list"] = {
        str(i): {"id": k[0], "value_type": k[1], "value": v}
        for i, (k, v) in enumerate(sorted(total.items()))}
    return e["attr_sum_list"]


def recalc_all_plates(conn):
    """登录时按最新算法重算所有有星石的盘面（不依赖 attr_ver 是否变化）。

    2026-10-19 修正 attr_sum 语义（所有已镶嵌 vs 有效槽）后，旧存档里的
    attr_sum 是旧算法结果；即使星石 attr_ver 已是 2，heal_attrs 也不会
    重算盘面。push_all 在推送前调用本函数，保证客户端第一次拿到的就是
    新合计。
    """
    n = 0
    for role_uid, e in (conn.state.get("star_plates") or {}).items():
        if not (e or {}).get("star_stone_list"):
            continue
        recalc_attr_sum(conn, role_uid)
        n += 1
    if n:
        try:
            import quests as Q
            Q.persist(conn)
        except Exception:
            pass
    return n


# ---------------------------------------------------------------------------
# 操作：镶嵌 / 取下 / 强化
# ---------------------------------------------------------------------------

def do_insert(conn, role_group, socket_num, role_uid, stone_uid):
    got = by_uid(conn, stone_uid)
    if not got:
        _log("! [星石] insert 找不到星石 uid=%s" % stone_uid)
        return
    slot, iid, rec, ss = got
    design = stone_row(iid) or {}
    # 槽位元素校验（客户端 CheckStoneInsert 同款；不合法就不动）
    sock_el = _socket_element(role_group, plate_entry(conn, role_uid).get(
        "choose_slot_skill_group_id") or 0, socket_num)
    if sock_el and int(design.get("_slotElementType") or 0) != sock_el:
        _log("! [星石] insert 槽元素不符：socket %s 需要 %s，星石 %s 是 %s"
             % (socket_num, sock_el, iid, design.get("_slotElementType")))
        return
    e = plate_entry(conn, role_uid)
    e.setdefault("star_stone_list", {})
    # 非当前 LINE 有效槽：客户端允许插（可提前摆盘），但不计入七元素/属性
    # 合计。日志写明，免得以后把“面板没变化”误判成属性生成 bug。
    _gid = int(e.get("choose_slot_skill_group_id") or 0)
    _active = _active_sockets(int(role_group or e.get("role_group_id") or 0),
                              _gid)
    if _active is not None and int(socket_num) not in _active:
        _log("· [星石] 槽 %s 不在当前 LINE %s 的有效槽 %s 内："
             "**七元素/LINE 技能不计入**；星石属性（HP/ATS 等）仍计入面板"
             % (socket_num, _gid, ",".join(str(x) for x in sorted(_active))))
    # 同 insertGroup 的其它槽（客户端也校验；防脏账）
    # 2026-10-20 用户确认：同一种星石全盘只能插 1 颗是正确规则，撤回放开。
    ig = int(design.get("_insertGroup") or 0)
    for k, uid in list(e["star_stone_list"].items()):
        if int(k) == int(socket_num):
            continue
        other = by_uid(conn, uid)
        if other and int((stone_row(other[1]) or {}).get("_insertGroup") or 0) == ig:
            _log("! [星石] insert 同组冲突：socket %s 已有组 %s 的星石" % (k, ig))
            return
    # 星石原来插在别的槽 → 先摘掉
    old_role = str(ss.get("insert_plate_role_uid") or "")
    if old_role:
        old_e = plate_entry(conn, old_role)
        for k, uid in list((old_e.get("star_stone_list") or {}).items()):
            if str(uid) == str(stone_uid):
                old_e["star_stone_list"].pop(k, None)
        recalc_attr_sum(conn, old_role)
        push_plate(conn, old_role)
    ss["insert_plate_role_uid"] = str(role_uid)
    e["star_stone_list"][str(int(socket_num))] = str(stone_uid)
    recalc_attr_sum(conn, role_uid)
    push_stone(conn, stone_uid, ss)
    push_plate(conn, role_uid)
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    _log("> [星石] %s：%s（%s）插槽 %s -> %s"
         % (role_uid, iid, stone_uid, socket_num, role_uid))


def do_takeout(conn, socket_num, stone_uid):
    got = by_uid(conn, stone_uid)
    if not got:
        _log("! [星石] takeout 找不到星石 uid=%s" % stone_uid)
        return
    slot, iid, rec, ss = got
    role_uid = str(ss.get("insert_plate_role_uid") or "")
    ss["insert_plate_role_uid"] = ""
    if role_uid:
        e = plate_entry(conn, role_uid)
        for k, uid in list((e.get("star_stone_list") or {}).items()):
            if str(uid) == str(stone_uid) or int(k) == int(socket_num):
                if str(uid) == str(stone_uid):
                    e["star_stone_list"].pop(k, None)
        recalc_attr_sum(conn, role_uid)
        push_plate(conn, role_uid)
    push_stone(conn, stone_uid, ss)
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    _log("> [星石] 取下 %s（%s）<- %s" % (iid, stone_uid, role_uid or "(未镶嵌)"))


def do_strengthen(conn, uids):
    if len(uids) < 2:
        return
    target_uid = uids[-1]
    sacs = uids[:-1]
    got = by_uid(conn, target_uid)
    if not got:
        _log("! [星石] 强化找不到目标 uid=%s" % target_uid)
        return
    tslot, tiid, trec, tss = got
    # 目标可以是**已镶嵌**的星石（客户端强化按钮就在星盘槽的星石列表上，
    # 见 UIStarStoneList.OnStrengthenClick）；牺牲只能是从未镶嵌的自由星石。
    lv_obj = tss.get("level_tbl") or {}
    gid = int(lv_obj.get("id") or 0)
    old_lv = int(lv_obj.get("lv") or 0)
    old_xp = int(lv_obj.get("xp") or 0)
    add_xp = 0
    valid = []
    import items as IT
    for uid in sacs:
        g = by_uid(conn, uid)
        if not g:
            continue
        if str(g[3].get("insert_plate_role_uid") or ""):
            continue
        add_xp += sacrifice_exp(g[1], int((g[3].get("level_tbl") or {}).get("lv") or 0))
        valid.append(g)
    if not valid:
        return
    # 花费检查（按每级进度比例）
    _, _, proc = calc_level_up(gid, old_lv, old_xp, add_xp)
    crow = stone_row(tiid) or {}
    cur_cost, item_cost = _cost_lines(
        int(crow.get("_upgradePrice") or 0), proc)
    import currency as C
    if cur_cost and not C.can_pay(conn, list(cur_cost.items())):
        _log("! [星石] 强化货币不足：%s" % cur_cost)
        return
    for iid, n in item_cost.items():
        if IT.count(conn, iid) < n:
            _log("! [星石] 强化素材不足：%s x%s" % (iid, n))
            return
    new_lv, new_xp, _ = calc_level_up(gid, old_lv, old_xp, add_xp)
    if cur_cost:
        C.spend(conn, list(cur_cost.items()))
    for iid, n in item_cost.items():
        IT.take(conn, iid, n)
    # 牺牲星石：按**槽**删（同 id 多颗各自独立；按 id 删会误删目标）
    for slot, iid, rec, ss in valid:
        IT.take_slot(conn, slot, 1)
        push_remove(conn, uid_of_slot(slot))
    lv_obj["lv"] = new_lv
    lv_obj["xp"] = new_xp
    tss["level_tbl"] = lv_obj
    push_stone(conn, target_uid, tss)
    # 目标若已镶嵌（理论上拒绝，这里兜底重算）
    role_uid = str(tss.get("insert_plate_role_uid") or "")
    if role_uid:
        recalc_attr_sum(conn, role_uid)
        push_plate(conn, role_uid)
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    _log("> [星石] 强化 %s：Lv%s xp%s +%s -> Lv%s xp%s（牺牲 %d 颗）"
         % (tiid, old_lv, old_xp, add_xp, new_lv, new_xp, len(valid)))


# ---------------------------------------------------------------------------
# 上行入口
# ---------------------------------------------------------------------------

def handle(conn, u32, u64, s32, strs):
    """PlayerStarStoneServerCmd(uint cmd, List<uint> p2, List<string> p3)。"""
    cmd = int((u32[0] if u32 else [0])[0] or 0)
    args = u32[1] if len(u32) > 1 and u32[1] else []
    strs0 = strs[0] if strs and strs[0] else []

    if cmd == 1:                            # insertStarStone
        role_group = int(args[0]) if len(args) > 0 else 0
        socket_num = int(args[1]) if len(args) > 1 else 0
        role_uid = str(strs0[0]) if len(strs0) > 0 else ""
        stone_uid = str(strs0[1]) if len(strs0) > 1 else ""
        do_insert(conn, role_group, socket_num, role_uid, stone_uid)
    elif cmd == 2:                          # takeOutStarStone
        socket_num = int(args[0]) if args else 0
        stone_uid = str(strs0[0]) if strs0 else ""
        do_takeout(conn, socket_num, stone_uid)
    elif cmd == 3:                          # strengthenStarStone
        do_strengthen(conn, [str(s) for s in strs0])
