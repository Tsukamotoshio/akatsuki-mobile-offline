# -*- coding: utf-8 -*-
"""装备三功能（都走 S_BACKPACK）：

  35/36  熟練度/＋値 訓練：按 design upgrade 链（equipUpgrade+lv）花 ミラ/セピス/
         素材把角色的武器/防具 +1；+9 后转下一件（next_equip_id）。
         状态 conn.state["equip_lv"] = {rid: [武器lv, 防具lv]} / ["equip_ovr"] 转生覆写。
  97/98  装備強化：投入 ≤5 个装备素材 → 目标物品 attr.enhancement 涨经验/升级
         （经验值 = item_exp 表按素材强化 lv 查）。先推 145 再回 98[lvUp]。
  99/100 装備錬成：满级装备 + 素材 → 同系上位装备（design `synthetic_box`
         是 itemdrop 池 id，例 410000→110003→420xxx 同系 ★3 武器）。

协议实锤（_scout 2026-10-17）：应答 = C_BACKPACK u32=[[rply],[errno...]] +
u64=[[请求 AsyncOp id]] 回显 + strings 桶（缺 u64/strings 整条 poll 会丢）。
"""
import copy
import json
import os
import random

import game_server as GS

_REPLY_UPGRADE = 36
_REPLY_ENHANCE = 98
_REPLY_RECREATE = 100

# UpgradeRpcErrno（客户端 L321264）：0 成功 / 1 失败 / 2 货币不足 / 3 素材不足 /
# 4 取出错 / 5 删除错 / 6 等级条件 / 7 任务条件 / 8 玩家等级 / 9 最大 / 10 稀有度
E_OK, E_FAIL, E_CURR, E_ITEM, E_MAX, E_RARITY = 0, 1, 2, 3, 9, 10

_T = None


def _tables():
    global _T
    if _T is None:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "equipment_tables.json")
        try:
            with open(p, encoding="utf-8") as f:
                _T = json.load(f)
        except Exception:
            _T = {}
    return _T


def _slot_of(uid):
    """客户端物品 uid（"item-<slot>"）→ 背包槽；解析不了返回 0。"""
    s = str(uid or "")
    if s.startswith("item-"):
        s = s[5:]
    if s.isdigit():
        return int(s)
    return 0


def _chain_reaches(base, target):
    """target 是否在 base 的熟练度转生链（next_equip_id 链）上。

    装备语义（客户端 RoleData.SetRoleFormula）：
      * `equipment[0/1]` = 角色**基准**武器/防具行（设计 row.Weapon/Armor），
        只在 +9 转生时沿 `_nextEquipId` 换成下一阶；
      * `equipment_item` = 身上真正穿的装备**物品实例**，其属性按 0.7
        （非 master 武器/防具）另行加算。
    → 穿一件新武器**不应该**改写 equipment[0]。旧版 `_wear_equipment`
    把物品 id（如 410000 緋紅丸）写进 `equip_ovr` → 客户端 `HasRow` 失败/
    查错链：面板照默认剑 506301 的 +N 链放行训练，服务器拿 410000 查不到
    upgrade 行 → 35 恒 errno=9（用户实报"武器熟练度升级出错，防具没事"）。
    自愈：`equip_ovr` 里的值必须在设计基准的 next 链上，否则回退基准。
    """
    base = int(base or 0)
    target = int(target or 0)
    if base and base == target:
        return True
    if not base or not target:
        return False
    eq = _tables().get("equip") or {}
    cur = base
    for _ in range(50):
        nxt = int((eq.get(str(cur)) or {}).get("next") or 0)
        if not nxt:
            return False
        if nxt == target:
            return True
        cur = nxt
    return False


def _reply(conn, rply, rid_req, *ints):
    import rpc_ids as R
    conn.push(R.C_BACKPACK, uint32=[[rply], list(ints)],
              uint64=[[int(rid_req or 0)]], strings=[[]])


def _equip_lv(conn, rid):
    d = (conn.state.get("equip_lv") or {}).get(str(rid))
    if not d or len(d) < 2:
        return [0, 0]
    return [int(d[0] or 0), int(d[1] or 0)]


def _set_equip_lv(conn, rid, lv):
    (conn.state.setdefault("equip_lv", {}))[str(rid)] = [int(lv[0]), int(lv[1])]


# ---------------------------------------------------------------------------
# 35/36 熟練度（＋値）訓練
# ---------------------------------------------------------------------------

def _pay_cost(conn, T, row_id):
    """按 upg 行支付升级成本（货币 + 素材）。返回 errno（E_OK / E_CURR /
    E_ITEM / E_MAX）。行缺失回 E_MAX。"""
    urow = (T.get("upg") or {}).get(str(int(row_id)))
    if not urow:
        return E_MAX
    cost = (T.get("costs") or {}).get(str(urow)) or {}
    curr = [(int(a), int(b)) for a, b in (cost.get("curr") or [])]
    its = [(int(a), int(b)) for a, b in (cost.get("item") or [])]
    import currency as C
    import items as IT
    if not all(C.get(conn, a) >= b for a, b in curr):
        return E_CURR
    if not all(IT.count(conn, a) >= b for a, b in its):
        return E_ITEM
    if curr:
        C.spend(conn, curr)
    for a, b in its:
        IT.take(conn, a, b)
    return E_OK

def _upgrade_equipment(conn, u32, u64, s32, strs):
    rid_req = u64[0][0] if u64 and u64[0] else 0
    t = int((u32[1] or [1])[0]) if len(u32) > 1 and u32[1] else 1
    utype = 0 if t <= 1 else 1              # 客户端发 EquipmentType+1：1=武器 2=防具
    uid = (strs[0] or [""])[0] if strs and strs[0] else ""
    import handlers as H
    rid = H._rid_by_uid(conn, uid) if uid else 0
    if not rid:
        return _reply(conn, _REPLY_UPGRADE, rid_req, 0, E_FAIL)
    import player_data as PD
    d = PD.role_def(int(rid)) or {}
    base_eq = list(d.get("equipment") or [0, 0, 0])
    baseid = int(base_eq[utype] or 0) if utype < len(base_eq) else 0
    ovr = (conn.state.get("equip_ovr") or {}).get(str(rid)) or []
    T = _tables()
    eqid = int(ovr[utype] or 0) if (ovr and utype < len(ovr)
                                     and int(ovr[utype] or 0)) else baseid
    # ③⁸⁰ 続：旧版穿脱把**物品 id**（410000 緋紅丸）写进了 equip_ovr，
    # 但 equip_ovr 只应保存 +9 转生后的 equipment 行（next 链）。
    # 不在链上 → 视为脏数据回退设计基准，并回写账本（客户端 payload 同规则）。
    if eqid and baseid and not _chain_reaches(baseid, eqid):
        eqid = baseid
        if ovr and utype < len(ovr):
            ovr[utype] = baseid
            (conn.state.setdefault("equip_ovr", {}))[str(rid)] = ovr
    er = (T.get("equip") or {}).get(str(eqid)) or {}
    lv = _equip_lv(conn, rid)
    cur = lv[utype]
    errno = E_OK
    if not er.get("up"):
        # 该装备没有熟练度升级链（如 緋紅丸 1410000：只有装备强化 97/98）
        errno = E_MAX
    if errno == E_OK and cur >= 9:
        # 满级 → 转次阶：equip_ovr 覆写成 next_equip_id、+值归零（"1+9"→"2+0"）
        # ⚠️ 2026-10-16 修（用户实报："1+9 以后应该到 2，最后又回到 1+0"）：
        # 原实现只把 ovr 复制成原 id + 归零 = 同阶退回 +0（还把 +9 丢了）。
        # 转生成本 = upg 链第 [up+9] 行（与 +1..+9 同表同格式）。
        nxt = int(er.get("next") or 0)
        if not nxt:
            errno = E_MAX
        elif errno == E_OK:
            errno = _pay_cost(conn, T, int(er.get("up") or 0) + cur)
            if errno == E_OK:
                new_ovr = list(ovr or [])
                while len(new_ovr) < 2:
                    new_ovr.append(0)
                for _i in (0, 1):
                    if not int(new_ovr[_i] or 0):
                        new_ovr[_i] = int(base_eq[_i]
                                           if _i < len(base_eq) else 0)
                new_ovr[utype] = nxt
                (conn.state.setdefault("equip_ovr", {}))[str(rid)] = new_ovr
                lv[utype] = 0
                _set_equip_lv(conn, rid, lv)
    elif errno == E_OK:
        errno = _pay_cost(conn, T, int(er.get("up") or 0) + cur)
        if errno == E_OK:
            lv[utype] = cur + 1
            _set_equip_lv(conn, rid, lv)
    _reply(conn, _REPLY_UPGRADE, rid_req, 0, errno)
    if errno == E_OK:
        try:
            import handlers as H2
            H2.push_role_update(conn, [int(rid)])
            import quests as Q
            Q.persist(conn)
        except Exception:
            pass
    GS.log("> [装备训练] rid=%s type=%s lv %s -> %s errno=%s"
           % (rid, utype, cur, _equip_lv(conn, rid)[utype], errno))


# ---------------------------------------------------------------------------
# 97/98 装備強化（强化经验）
# ---------------------------------------------------------------------------

def _enh_attr(rec):
    attr = rec.get("attr") or {}
    e = attr.get("enhancement") or {}
    lv = 0
    xp = 0
    l = e.get("level") or {}
    try:
        lv = int(l.get("lv") or 0)
        xp = int(l.get("xp") or 0)
    except (TypeError, ValueError):
        pass
    return attr, e, lv, xp


def _level_group(tiid):
    """item id → 设计 LevelGroup（客户端 Level JSON 的 "id"）。

    客户端 `Level.LvMax = Row(设计level表 by id).LvMax`——**level JSON 里
    缺 id 会被查成 id=0 → LvMax=0 → `IsLvMax(lv 0 == 0)` 恒真**，增强/錬成
    界面直接显示"已满"（2026-10-16 用户实报三连问题的根）。必填。"""
    T = _tables()
    ti = (T.get("items") or {}).get(str(int(tiid or 0))) or {}
    eh = (T.get("enh") or {}).get(str(int(ti.get("ei") or 0))) or {}
    return int(eh.get("lg") or 0)


def _mk_level(tiid, lv, xp, prev=None):
    """构造客户端要的 level JSON：{"id": LevelGroup, "lv", "xp"}。"""
    l = dict(prev or {})
    lg = _level_group(tiid)
    if lg:
        l["id"] = lg
    l["lv"] = int(lv)
    l["xp"] = int(xp)
    return l


def _lv_limits(tiid):
    """返回 (lv_max, caps{lv: xp_cap})——**客户端 Level 模型的升级阈值**。

    2026-10-16 实锤（用户："预览显示满级但只 +1 级、完成度 750% 不升级"）：
    客户端的升级 / 进度条 / 预览全部按 level 表的 `level_ival.xp_cap` 消费
    （DesignLevelRow.GetXpCap；緋紅丸=100/级、410000=500/级、最高级
    999999=不封顶）。服务器此前误用 item_exp 曲线（250/500/750…）当阈值 →
    预览与结果必然错位。数据缺失时回退 item_exp 曲线（旧行为）。"""
    T = _tables()
    ti = (T.get("items") or {}).get(str(int(tiid or 0))) or {}
    eh = (T.get("enh") or {}).get(str(int(ti.get("ei") or 0))) or {}
    d = (T.get("lvl") or {}).get(str(int(eh.get("lg") or 0))) or {}
    if d and int(d.get("max") or 0) > 0:
        caps = {str(k): int(v) for k, v in (d.get("caps") or {}).items()}
        return int(d.get("max") or 5), caps
    curve = (T.get("exp") or {}).get(str(int(eh.get("eg") or 0))) or {}
    cap = max((int(k) for k in curve), default=5)
    return (cap if cap > 0 else 5), {k: int(v) for k, v in curve.items()}


def _normalize_level_pair(tiid, lv, xp):
    """把存档里的 (lv, xp) 规范到 level_ival 模型（只升不降，幂等）。

    旧实现按 item_exp 曲线消费（阈值偏大）→ 存档会留下 xp ≥ cap 的中间态
    （如 lv3 xp750 @ 每级 100 = "750%"）。折回总经验（已消费等级按正确
    cap 计 + 余量）再逐级重放。缺数据原样返回。"""
    lv = int(lv or 0)
    xp = max(0, int(xp or 0))
    lvmax, caps = _lv_limits(tiid)
    if not caps or lvmax <= 0:
        return lv, xp
    total = sum(int(caps.get(str(i)) or 0)
                for i in range(0, min(lv, lvmax))) + xp
    nl, nx = 0, total
    while nl < lvmax:
        need = int(caps.get(str(nl)) or 0)
        if need <= 0 or nx < need:
            break
        nx -= need
        nl += 1
    if nl < lv:                          # 防御：不低于原等级
        return lv, xp
    return nl, nx


def _find_target(conn, target_uid, role_uid):
    """定位强化/錬成目标：背包（uid=item-<背包槽>）优先，否则穿着中的装备
    （equip_items 里 slot 相同的记录——原 uid 在穿装时已从背包移除）。

    ⚠️ role_uid 两种坑都要兜住（2026-10-16 实机实锤：他点"穿着中装备强化"
    被拒，客户端发的 role 是複製体实例 uid）：
      ① **複製体实例 uid**（"role-local-62106#78"——# 前缀 rid 是创建时的
         形态，穿装记录却存在**本体 uid** 键下，且 role_def 对複製体有
         "借用本体装备"的回退 → 客户端把複製体也认成穿着者）；
      ② 覚醒/着替后的旧 uid。
    → 精确键 miss 后按 **slot 全表扫描**（槽号全局唯一）定位真实归属。

    返回 (tiid, holder, mode, slot, owner)：holder = 带 "attr" 的账本（直接
    改）；mode = "bag"（推 145）/"worn"（推 561）；owner = 穿着记录的
    equip_items 键（后续推送/摘除都用它，不能再用客户端给的 uid）。"""
    import items as IT
    tslot = _slot_of(target_uid)
    key, rec = IT._rec_by_slot(conn, tslot)
    if rec:
        return IT._key_iid(key), rec, "bag", tslot, ""
    eis = conn.state.get("equip_items") or {}
    if role_uid:                        # ① 请求角色精确匹配（快路径）
        ei = eis.get(role_uid) or {}
        for _k, v in ei.items():
            if isinstance(v, dict) and int(v.get("slot") or 0) == tslot \
                    and int(v.get("iid") or 0):
                return int(v["iid"]), v, "worn", tslot, str(role_uid)
    for ru, m in eis.items():           # ② 全角色扫描（複製体/覆写 uid 兜底）
        if ru == role_uid or not isinstance(m, dict):
            continue
        for _k, v in m.items():
            if isinstance(v, dict) and int(v.get("slot") or 0) == tslot \
                    and int(v.get("iid") or 0):
                if role_uid and str(ru) != str(role_uid):
                    GS.log("> [装备] 目标归属纠正：客户端 role=%s → 实际 %s"
                           "（槽 %s）" % (role_uid, ru, tslot))
                return int(v["iid"]), v, "worn", tslot, str(ru)
    return 0, None, "", tslot, ""


def _push_after_enh(conn, holder, mode, tslot, tiid, role_uid):
    """强化/錬成落账后的推送：背包 → 145（含新 attr）；穿着中 → 561。

    role_uid = **真实归属的 equip_items 键**（_find_target 的 owner）——
    客户端给的複製体 uid 解析不出账号，用 owner 才能推对角色。"""
    import items as IT
    attr = dict(holder.get("attr") or {})
    if mode == "worn":
        try:
            import handlers as H
            rid = H._rid_by_uid(conn, role_uid)
            if rid:
                H.push_role_update(conn, [int(rid)])
        except Exception:
            pass
    else:
        IT.push_attr(conn, tslot, tiid, int(holder.get("a") or 1), attr, holder)


def _enhance(conn, u32, u64, s32, strs):
    rid_req = u64[0][0] if u64 and u64[0] else 0
    arg = u32[1] if len(u32) > 1 else []
    ttype = int(arg[0]) if arg else 0
    if ttype != 0:                      # 石英强化（1）暂不支持：明确回失败
        GS.log("! [装备强化] 拒绝：transmuteType=%s（只支持装备 0）" % ttype)
        return _reply(conn, _REPLY_ENHANCE, rid_req, 0, E_FAIL, 0)
    # ⚠️ 不能过滤空串！strs[0] = [roleUid, 目标uid, 素材uid...]，roleUid
    # 空串（未穿着）是占位——过滤会把"目标"错位成第一个素材。
    uids = list(strs[0] if strs and strs[0] else [])
    if len(uids) < 2:
        GS.log("! [装备强化] 拒绝：strs 缺目标（%s）" % uids)
        return _reply(conn, _REPLY_ENHANCE, rid_req, 0, E_FAIL, 0)
    import items as IT
    role_uid = str(uids[0] or "")
    tiid, trec, mode, tslot, owner = _find_target(conn, uids[1], role_uid)
    if not trec:
        GS.log("! [装备强化] 拒绝：目标找不到（uid=%s role=%s）"
               % (uids[1], role_uid or "-"))
        return _reply(conn, _REPLY_ENHANCE, rid_req, 0, E_FAIL, 0)
    T = _tables()
    gain = 0
    mat_slots = [_slot_of(u) for u in uids[2:7] if u]
    usable = []
    for ms in mat_slots:
        if not ms or ms == tslot:
            continue
        mkey, mrec = IT._rec_by_slot(conn, ms)
        if not mrec:
            continue
        miid = IT._key_iid(mkey)
        minfo = (T.get("items") or {}).get(str(miid)) or {}
        mei = str(int(minfo.get("ei") or 0))
        meh = (T.get("enh") or {}).get(mei) or {}
        _a, _e, mlv, _x = _enh_attr(mrec)
        egt = (T.get("exp") or {}).get(str(int(meh.get("eg") or 0))) or {}
        gain += int(egt.get(str(mlv)) or 100)
        usable.append(ms)
    if not usable:
        GS.log("! [装备强化] 拒绝：素材全无效（%s，目标槽 %s）"
               % (mat_slots, tslot))
        return _reply(conn, _REPLY_ENHANCE, rid_req, 0, E_FAIL, 0)

    attr, e, clv, cxp = _enh_attr(trec)
    lv, xp = clv, cxp + gain
    lvmax, caps = _lv_limits(tiid)
    while lv < lvmax:
        need = int(caps.get(str(lv)) or 0) or 10 ** 9
        if xp < need:
            break
        xp -= need
        lv += 1
    lv_up = 1 if lv > clv else 0
    # 素材扣除（槽位精确，去重防同槽双扣）
    for ms in _dedup(usable):
        IT.take_slot(conn, ms, 1)
    # 目标 attr 落账 + 推送（level 必须带 id=LevelGroup，见 _level_group 注释）
    e = dict(e or {})
    e.setdefault("equipped_times", -1)
    e.setdefault("max_equipped_times", -1)
    e["level"] = _mk_level(tiid, lv, min(xp, 999999),
                           e.get("level") if isinstance(e.get("level"),
                                                       dict) else {})
    attr = dict(attr or {})
    attr["enhancement"] = e
    trec["attr"] = attr
    _push_after_enh(conn, trec, mode, tslot, tiid, owner)
    IT._persist(conn)
    _reply(conn, _REPLY_ENHANCE, rid_req, 0, 0, lv_up)
    GS.log("> [装备强化] item=%s(%s%s) 经验+%s → Lv%s(xp %s)%s"
           % (tiid, mode, (":" + owner) if owner else "", gain, lv, xp,
              " ↑" if lv_up else ""))


# 独立实现：素材别重复扣两次的保险（usable 去重）
def _dedup(seq):
    out = []
    for x in seq:
        if x not in out:
            out.append(x)
    return out


# ---------------------------------------------------------------------------
# 99/100 装備錬成
# ---------------------------------------------------------------------------

def _recreate(conn, u32, u64, s32, strs):
    rid_req = u64[0][0] if u64 and u64[0] else 0
    arg = u32[1] if len(u32) > 1 else []
    keep_attr = int(arg[2]) if len(arg) > 2 else 0
    uids = list(strs[0] if strs and strs[0] else [])   # 空 roleUid 占位不能滤！
    if len(uids) < 2:
        GS.log("! [装备錬成] 拒绝：strs 缺目标（%s）" % uids)
        return _reply(conn, _REPLY_RECREATE, rid_req, 0, E_FAIL)
    import items as IT
    import currency as C
    role_uid = str(uids[0] or "")
    tiid, trec, mode, tslot, owner = _find_target(conn, uids[1], role_uid)
    if not trec:
        GS.log("! [装备錬成] 拒绝：目标找不到（uid=%s role=%s）"
               % (uids[1], role_uid or "-"))
        return _reply(conn, _REPLY_RECREATE, rid_req, 0, E_FAIL)
    T = _tables()
    tinfo = (T.get("items") or {}).get(str(tiid)) or {}
    enh = (T.get("enh") or {}).get(str(tiid)) or {}
    lvmax, _caps = _lv_limits(tiid)
    _a, _e, clv, _x = _enh_attr(trec)
    # keepAttr：0/1 = 官方錬成；20+slot（21..24）= 改造。
    #   slot 1-3 = 只重滚第 N 条词条（无则追加）
    #   slot 4   = 只重滚套装（eq_set_id / 文本 / 名称）
    reforge = keep_attr >= 20
    slot = max(1, min(4, keep_attr - 20)) if reforge else 0
    if reforge:
        import equip_affix as EA
        if not getattr(EA, "TRAITS_ENABLED", True):
            GS.log("! [装备改造] 在线版已关闭特殊词条改造")
            return _reply(conn, _REPLY_RECREATE, rid_req, 0, E_FAIL)
        sprice = int(enh.get("sprice") or 0)
        cost = (T.get("costs") or {}).get(str(sprice)) or {}
        # 2026-10-29 改定：不再按档位倍率，所有改造槽位统一费用。
        cost_curr = [(int(a), int(b)) for a, b in (cost.get("curr") or [])]
        cost_item = [(int(a), int(b)) for a, b in (cost.get("item") or [])]
        # 空槽不能改造：只有实际存在的词条才能重滚；否则每件装备都能被
        # 刷成 3 词条。校验在扣费之前，失败不消耗任何材料。
        if slot <= 3:
            _attr0 = trec.get("attr")
            if not isinstance(_attr0, dict) \
                    or not EA.has_slot(_attr0, slot - 1):
                _have = len(EA._entries(_attr0)) \
                    if isinstance(_attr0, dict) else 0
                GS.log("! [装备改造] 拒绝：槽位%s无词条（当前 %s 条，item=%s）"
                       % (slot, _have, tiid))
                return _reply(conn, _REPLY_RECREATE, rid_req, 0, E_FAIL)
        if IT.count(conn, 96) < 1:
            GS.log("! [装备改造] 拒绝：缺 item96（item=%s slot=%s）"
                   % (tiid, slot))
            return _reply(conn, _REPLY_RECREATE, rid_req, 0, E_ITEM)
        if not all(C.get(conn, a) >= b for a, b in cost_curr):
            GS.log("! [装备改造] 拒绝：货币不足（slot=%s %s）"
                   % (slot, cost_curr))
            return _reply(conn, _REPLY_RECREATE, rid_req, 0, E_CURR)
        if not all(IT.count(conn, a) >= b for a, b in cost_item):
            GS.log("! [装备改造] 拒绝：费用素材不足（slot=%s %s）"
                   % (slot, cost_item))
            return _reply(conn, _REPLY_RECREATE, rid_req, 0, E_ITEM)
        # 扣费：1 个安定剤 + 米拉
        IT.take(conn, 96, 1)
        if cost_curr:
            C.spend(conn, cost_curr)
        for a, b in cost_item:
            IT.take(conn, a, b)
        a = trec.get("attr")
        if not isinstance(a, dict):
            a = {}
            trec["attr"] = a
        if slot <= 3:
            EA.reroll_slot(tiid, a, slot - 1)
        else:
            EA.reroll_set(a)
        if "eq_set_id" not in a:
            a["eq_set_id"] = EA._new_set_id()
        if "eq_set_text" not in a:
            a["eq_set_text"] = EA.set_text(a.get("eq_set_id"), 0)
        EA.refresh_texts(a)
        IT._persist(conn)
        _push_after_enh(conn, trec, mode, tslot, tiid, owner)
        # intargs 布局与官方錬成一致：[0]=0、[1]=errno、[2]=结果 item id。
        # 少一个 0 会让客户端把 tiid 当 errno（"handle recreate eq error:..."）。
        _reply(conn, _REPLY_RECREATE, rid_req, 0, 0, tiid)
        GS.log("> [装备改造] %s（%s）slot%s -> %s"
               % (tiid, mode, slot,
                  "重滚套装" if slot >= 4 else "重滚词条%d" % slot))
        return
    if clv < lvmax:
        GS.log("! [装备錬成] 拒绝：未满级（item=%s Lv%s/%s）"
               % (tiid, clv, lvmax))
        return _reply(conn, _REPLY_RECREATE, rid_req, 0, E_FAIL)
    # 产出：官方 `synthetic_box` 是 itemdrop 池 id（410000→110003→420xxx
    # 同系 ★3 武器）。旧实现错误地用了全稀有度 pick 池，会炼成任意部位。
    # 必须先定结果再消耗目标——池为空时不能把目标/素材吃掉。
    rar = int(tinfo.get("rar") or 1)
    sbox = int(enh.get("sbox") or 0)
    result = 0
    if sbox:
        try:
            import rewards as RW
            out = {"currency": {}, "items": {}, "roles": {}}
            RW.roll_itemdrop_into(sbox, out)
            for _iid, _n in (out.get("items") or {}).items():
                if int(_n) > 0:
                    result = int(_iid)
                    break
        except Exception as _ex:
            GS.log("! [装备錬成] synthetic_box 抽取失败（%s）：%s"
                   % (sbox, _ex))
    if not result:
        # 兜底：老档/缺表时用 pick 池，保证功能不至于完全不可用。
        pick = T.get("pick") or {}
        pool = pick.get(str(rar + 1)) or pick.get(str(min(6, rar + 1))) or []
        if not pool:
            pool = pick.get(str(rar)) or []
        result = int(random.choice(pool)) if pool else 0
    if not result:
        GS.log("! [装备錬成] 拒绝：没有可产出的装备池（item=%s ★%s sbox=%s）"
               % (tiid, rar, sbox))
        return _reply(conn, _REPLY_RECREATE, rid_req, 0, E_FAIL)
    # 錬成费：`synthetic_price` 是 cost 行 id（410000=205020 → ミラ 30000）。
    # 客户端 IsResourceEnough 会置灰按钮，服务器仍要实扣。
    sprice = int(enh.get("sprice") or 0)
    cost = (T.get("costs") or {}).get(str(sprice)) or {}
    cost_curr = [(int(a), int(b)) for a, b in (cost.get("curr") or [])]
    cost_item = [(int(a), int(b)) for a, b in (cost.get("item") or [])]
    if not all(C.get(conn, a) >= b for a, b in cost_curr):
        GS.log("! [装备錬成] 拒绝：货币不足（cost=%s %s）"
               % (sprice, cost_curr))
        return _reply(conn, _REPLY_RECREATE, rid_req, 0, E_CURR)
    if not all(IT.count(conn, a) >= b for a, b in cost_item):
        GS.log("! [装备錬成] 拒绝：费用素材不足（cost=%s %s）"
               % (sprice, cost_item))
        return _reply(conn, _REPLY_RECREATE, rid_req, 0, E_ITEM)
    # 官方 96 装備属性安定剤：保留目标的随机词条组合。
    target_attr = trec.get("attr") or {}
    target_extra = target_attr.get("eq_extra_attr")
    keep_extra = bool(keep_attr and isinstance(target_extra, dict))
    # 扣 keepAttr 道具（96 装備属性安定剤）
    if keep_attr:
        if IT.count(conn, 96) < 1:
            GS.log("! [装备錬成] 拒绝：keepAttr 缺 item96")
            return _reply(conn, _REPLY_RECREATE, rid_req, 0, E_ITEM)
    # 素材：客户端保证资格，这里只要求存在；逐个扣 1
    mat_slots = _dedup([_slot_of(u) for u in uids[2:8] if u])
    for ms in mat_slots:
        if ms and ms != tslot:
            IT.take_slot(conn, ms, 1)
    if keep_attr:
        IT.take(conn, 96, 1)
    # 錬成费实扣（货币 16 = ミラ）
    if cost_curr:
        C.spend(conn, cost_curr)
    for a, b in cost_item:
        IT.take(conn, a, b)
    # 目标本体消耗（背包 → 扣槽；穿着中 → 从 **owner（真实归属键）** 的
    # equip_items 摘掉并刷 role——客户端给的複製体 uid 会落错账，用 owner）
    if mode == "worn":
        ei = (conn.state.get("equip_items") or {}).get(owner) or {}
        for k, v in list(ei.items()):
            if isinstance(v, dict) \
                    and int(v.get("slot") or 0) == tslot:
                ei.pop(k, None)
        try:
            import handlers as H
            rid = H._rid_by_uid(conn, owner)
            if rid:
                H.push_role_update(conn, [int(rid)])
        except Exception:
            pass
    else:
        IT.take_slot(conn, tslot, 1)
    # 产出装备：keep_extra=1 时把旧词条组合原样带过去；否则 items.grant
    # 会按新装备稀有度重新滚词条 + 套装标签。
    result_attr = None
    if keep_extra:
        result_attr = {"eq_extra_attr": copy.deepcopy(target_extra)}
        if isinstance(target_attr.get("eq_traits"), dict):
            result_attr["eq_traits"] = copy.deepcopy(
                target_attr["eq_traits"])
    IT.grant(conn, result, 1, attr=result_attr)
    IT._persist(conn)
    _reply(conn, _REPLY_RECREATE, rid_req, 0, 0, result)
    GS.log("> [装备錬成] %s(%s★, %s%s) + 素材 -> %s（keepAttr=%s%s）"
           % (tiid, rar, mode, (":" + owner) if owner else "", result,
              keep_attr, "，保留词条" if keep_extra else "，重滚词条"))


# ---------------------------------------------------------------------------
# 33/34 装備穿脱（WearEquipmentReq/Rply）——2026-10-16 实装（用户："装备装不上去"）
# 协议实锤（反编译 L313813-313843 / L314922-314933 / L315545）：
#   请求 u32=[[33],[eqType, bpType, slotId, eqId]]、u64=[[AsyncOp]]、
#        strs=[["roleUid"]]；eqType：1=武器 2=防具 3=靴 4=饰品；
#   **脱装 = 同一条 33，slotId=0 & eqId=0**；
#   应答必须回 34（u32=[[34],[errno]] + u64 回显 + strings=[[]]），
#   失败也要回（客户端 _waitRpc 只靠 34/事件 3 解锁，不回=面板点不动）。
#   数据更新全靠推送：145（背包删/增）+ C_ROLE 561（role_def 的
#   `equipment_item` 字段驱动"身上那件"显示与"脱下"按钮——不推 561
#   客户端脱装按钮直接不响应，见 ShowReserveRemoveEqTimes）。
# 账本：conn.state["equip_items"] = {roleUid: {"1".."4": {"iid","attr"}}}。
# 校验（镜像客户端）：role 存在、槽上物品存在且 id 一致、class 与 eqType
# 匹配（12→1 13→2 14→3 4→4）。穿新件时旧件自动回背包（倉庫·装备）。
# ---------------------------------------------------------------------------

_EQT_CLASS = {1: 12, 2: 13, 3: 14, 4: 4}     # EquipmentItemType -> item class


def _normalize_eq_attrs(attr, tiid=0):
    """给装备类物品的 attrs 兜底 enhancement 块（背包 145 / equipment_item 通用）。

    * 客户端确认穿装时会读 `attrs.enhancement.equipped_times`；缺块会
      `new EnhancementData(0)` → SafeGetRow(0)=null → NPE（确认框炸）。
    * **equipped_times = -1（∞，无装备回数限制）强制写**——2026-10-16 实报
      "每个饰品都是0次、要花100道具/250BC才能带上"：客户端对"物品 id ≠
      强化行 id"的装备（饰品 65162→ei65002 等）在 attr 无 enhancement 时会
      走 `new EnhancementData(item.Id)` 拿 **物品 id 去查强化表** → 查不到 →
      NullRow.EquippedTimes=0 → 弹 BC 消费框（原版饰品设计值就是 -1=∞）。
      客户端 L193487：-1 显示 "∞"、穿装流程 `EquippedTimes<0` 直接放行。
      服务器不实现回数消耗 → 统一 -1 是唯一自洽值。
    * **level 必须带 id=设计 LevelGroup**（`_level_group`）——客户端
      `Level.LvMax` 按 id 查表，缺 id → LvMax=0 → `IsLvMax` 恒真 → 强化/錬成
      界面显示"已满"（2026-10-16 用户实报的根因）。已有 lv/xp 原样保留。"""
    a = dict(attr or {})
    e = a.get("enhancement")
    if not isinstance(e, dict):
        e = {}
    e["equipped_times"] = -1
    e["max_equipped_times"] = -1
    l = e.get("level") if isinstance(e.get("level"), dict) else {}
    e["level"] = _mk_level(tiid, int(l.get("lv") or 0),
                           int(l.get("xp") or 0), l)
    a["enhancement"] = e
    return a


def _wear_equipment(conn, u32, u64, s32, strs):
    rid_req = u64[0][0] if u64 and u64[0] else 0
    arg = u32[1] if len(u32) > 1 else []
    eqt = int(arg[0]) if len(arg) > 0 and arg[0] is not None else 0
    slot = int(arg[2]) if len(arg) > 2 and arg[2] is not None else 0
    eqid = int(arg[3]) if len(arg) > 3 and arg[3] is not None else 0
    role_uid = str((strs[0] or [""])[0]) if strs and strs[0] else ""
    if eqt not in _EQT_CLASS or not role_uid:
        return _reply(conn, 34, rid_req, E_FAIL)
    import handlers as H
    rid = H._rid_by_uid(conn, role_uid)
    if not rid:
        return _reply(conn, 34, rid_req, E_FAIL)
    import items as IT
    ei_all = conn.state.setdefault("equip_items", {})
    ei = ei_all.setdefault(role_uid, {})
    changed = False
    if slot == 0 and eqid == 0:
        # 脱装：回背包（倉庫·装备，独立一格）
        old = ei.pop(str(eqt), None)
        if old and int(old.get("iid") or 0):
            IT.grant(conn, int(old["iid"]), 1, attr=old.get("attr"))
            changed = True
    else:
        key, rec = IT._rec_by_slot(conn, slot)
        if not rec:
            return _reply(conn, 34, rid_req, E_FAIL)
        iid = IT._key_iid(key)
        if iid != eqid:
            return _reply(conn, 34, rid_req, E_FAIL)
        if IT.item_class(iid) != _EQT_CLASS[eqt]:
            return _reply(conn, 34, rid_req, E_FAIL)
        # 旧件（同槽位）自动脱下回背包
        old = ei.pop(str(eqt), None)
        if old and int(old.get("iid") or 0):
            IT.grant(conn, int(old["iid"]), 1, attr=old.get("attr"))
        # 从背包取走 1 件（装备类 a=1；旧堆积最多也就扣 1 件）
        if not IT.take_slot(conn, slot, 1):
            return _reply(conn, 34, rid_req, E_FAIL)
        ei[str(eqt)] = {"iid": iid, "slot": int(slot),
                        "attr": dict(rec.get("attr") or {})}
        # ⚠️ **不要动 equip_ovr**：它只记录 +9 转生后的 equipment 行
        # （_nextEquipId 链）。穿上的装备物品由 equip_items / RoleData.
        # equipment_item 表达；把 item id（410000 等）写进 equipment[0]
        # 会让客户端查错装备行 → 35 熟练度训练恒 errno=9（2026-10-18 实报）。
        changed = True
    _reply(conn, 34, rid_req, 0)
    if changed:
        try:
            import handlers as H2
            H2.push_role_update(conn, [int(rid)])
            import quests as Q
            Q.persist(conn)
        except Exception:
            pass
    GS.log("> [装备穿脱] role=%s eqt=%s slot=%s eqid=%s -> %s"
           % (rid, eqt, slot, eqid, "OK" if changed else "空脱（无变化）"))


def handle_backpack(conn, u32, u64, s32, strs):
    """h_backpack 入口先调这个；返回 True = 已处理。"""
    cmd = u32[0][0] if u32 and u32[0] else 0
    if cmd == 33:
        _wear_equipment(conn, u32, u64, s32, strs)
        return True
    if cmd == 35:
        _upgrade_equipment(conn, u32, u64, s32, strs)
        return True
    if cmd == 97:
        _enhance(conn, u32, u64, s32, strs)
        return True
    if cmd == 99:
        _recreate(conn, u32, u64, s32, strs)
        return True
    return False
