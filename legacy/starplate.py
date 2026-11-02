# -*- coding: utf-8 -*-
"""StarPlate（メディカルクォーツ／星盤）同步与请求处理（③⁷⁹i）。

背景（2026-10-17 用户："orbment一打开就是这个界面" + 截图）：
    截图是 `panel_star_plate / star_strengthen_panel`（星石强化页）卡在
    占位文案 "TestTestName"（resources.assets 里该 prefab 的默认 Label 文本），
    右侧星石列表 0/0。客户端日志同时刷：
        [PlayerStarPlate] GetStarPlateData: roleUID = role-local-62112,
        has no starPlateData
        NullReferenceException at UIStarPlateSocketSlot.SetStoneUI ...
    根因：服务器**完全没有实现 StarPlate 协议**（rpc_ids 里只有模块 id），
    登录后所有角色都没有 StarPlateData → PanelStarPlate.OnPanelEnable 里
    GetStarPlateData(uid) 返回 null → 初始化 NRE 中断，面板停在强化页。

客户端协议（反编译 345361/347979/356797）：
    * 下行模块 PlayerStarPlateClientCmd = -1852859246（R.C_STAR_PLATE）：
        cmd1 updateStarPlateData: strings=[roleUid, json]
        json = StarPlateData：
          role_group_id / choose_slot_skill_group_id /
          star_stone_list {socket: stoneUid} /
          open_slot_skill_group_list {slotGroupId: 1} /
          attr_sum_list {id: {id,value_type,value}}
    * 上行模块 PlayerStarPlateServerCmd = -1876946172（R.S_STAR_PLATE）：
        cmd1 changeChooseSlotSkillGroup: intargs=[slotGroupId], strings=[roleUid]
        cmd2 openSlotSkillGroup:        intargs=[slotGroupId], strings=[roleUid]
      客户端不等专用回包——服务器改完账本**重推 cmd1 全量 json** 即可。

本模块给每个已拥有角色一份最小合法盘面（role_group 取设计 role 表
`_roleGroup`，默认选择 0 号 slot 组，空星石/空属性合计）。星石本体是
class 16 item，走背包 attr["star_stone"]（客户端 PlayerBackpack 反序列化
时自动注册到 PlayerStarStone，见反编译 315347），不归本模块管。
"""
import json

import rpc_ids as R


def _role_group(rid):
    """角色的 role_group（客户端 RoleData.RoleGroup 同源）。

    design_data.json 的 role 表是裁剪子集（没有 _roleGroup），改用
    role_advance.json 的导出行（build_role_advance.py，字段 role_group）。"""
    try:
        import rewards as RW
        return int((RW._ra_role(int(rid)) or {}).get("role_group") or 0)
    except (TypeError, ValueError, ImportError):
        return 0


def _book(conn):
    return conn.state.setdefault("star_plates", {})


def entry_of(conn, uid, role_group=0):
    """该角色的 StarPlate 账本（没有就建一份最小合法数据）。

    ★ 2026-10-21（用户第 11 条）：LINE **初始必须是「なし」**——
      `choose_slot_skill_group_id=0` + `open_slot_skill_group_list={}`。
      旧版为了修"星石属性合计不显示"默认白送第 1 组（战技強化1），
      用户实机看到初始就是战技強化1、且解锁按钮点了没反应（没有
      LINE開放設計図 item 3067，客户端 IsResourceEnough 直接拦下）。
      现在：
        * 新盘面 choose=0 / open={} / _v=2；
        * 旧盘面（无 _v）迁移：撤掉白送的第 1 组（open 只剩 {"1":1}
          时清空；有其他组也只删 1），choose==1 → 0，写 _v=2；
        * 登录时一次性发 LINE開放設計図 ×50（见 _grant_line_bp），
          让客户端解锁按钮真的有材料可扣。
    """
    book = _book(conn)
    cur = book.get(str(uid))
    if not isinstance(cur, dict):
        cur = {}
        book[str(uid)] = cur
    cur.setdefault("role_group_id", int(role_group or 0))
    cur.setdefault("choose_slot_skill_group_id", 0)
    cur.setdefault("star_stone_list", {})
    cur.setdefault("open_slot_skill_group_list", {})
    cur.setdefault("attr_sum_list", {})
    # ---- 旧档迁移（v1 → v2）：撤销白送的 LINE 1 ----
    if int(cur.get("_v") or 0) < 2:
        ol = cur.get("open_slot_skill_group_list")
        if not isinstance(ol, dict):
            ol = {}
            cur["open_slot_skill_group_list"] = ol
        if set(ol.keys()) == {"1"} and int(ol.get("1") or 0):
            cur["open_slot_skill_group_list"] = {}
        else:
            ol.pop("1", None)
        try:
            if int(cur.get("choose_slot_skill_group_id") or 0) == 1:
                cur["choose_slot_skill_group_id"] = 0
        except (TypeError, ValueError):
            cur["choose_slot_skill_group_id"] = 0
        cur["_v"] = 2
    return cur


def payload_json(conn, uid, role_group=0):
    """StarPlateData JSON（客户端 StarPlateData 同构）。"""
    e = entry_of(conn, uid, role_group)
    out = {
        "role_group_id": int(e.get("role_group_id") or 0),
        "choose_slot_skill_group_id": int(
            e.get("choose_slot_skill_group_id") or 0),
        "star_stone_list": {str(k): str(v)
                            for k, v in (e.get("star_stone_list") or {}).items()
                            if v},
        "open_slot_skill_group_list": {
            str(k): int(v)
            for k, v in (e.get("open_slot_skill_group_list") or {}).items()},
        "attr_sum_list": e.get("attr_sum_list") or {},
    }
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def _push_one(conn, uid, role_group=0):
    conn.push(R.C_STAR_PLATE, uint32=[[1], []],
              strings=[[str(uid), payload_json(conn, uid, role_group)]])


def _grant_line_bp(conn):
    """一次性发 LINE 開放設計図（item 3067）×50。

    2026-10-21 用户第 11 条："unlock 点了没反应"——客户端
    OnConfirmButtonClick 先 `CostHandler.IsResourceEnough(openSlotCostId)`，
    没有设计图就直接弹 2002029 并不发包。本服从来没有发过 3067，所以
    解锁按钮永远失败。私服用补偿方式一次性给足（每角色每条 LINE 1 张）。
    """
    if conn.state.get("star_line_bp_v1"):
        return 0
    try:
        import items as IT
        IT.grant(conn, 3067, 50)
        conn.state["star_line_bp_v1"] = 1
        import game_server as GS
        GS.log("> [星盘] 发放 LINE開放設計図 ×50（解锁 LINE 用）")
        return 50
    except Exception as e:
        try:
            import game_server as GS2
            GS2.log("! [星盘] LINE設計図发放失败：%s %s"
                    % (type(e).__name__, e))
        except Exception:
            pass
        return 0


def push_all(conn):
    """给所有已拥有角色推一份 StarPlateData（登录 orbment Sync 时调）。

    放在 S_ORBMENT 256（客户端登录后必发的一次同步）之后：这时客户端
    RPC 分发器/PlayerStarPlate 已就绪，且早于玩家第一次打开星盘。
    """
    # 2026-10-21：解锁 LINE 用的設計図（一次性补偿，见 _grant_line_bp）。
    _grant_line_bp(conn)
    # ③⁸²：旧星石 attr_list 为空 → 按元素生成属性并重算盘面合计
    # （必须在 push_all 之前，否则第一次推送仍是空属性）。
    try:
        import starstone as _SS
        _SS.heal_attrs(conn)
        # 2026-10-19：attr_sum 语义改为“所有已镶嵌”后，旧存档的 attr_sum
        # 仍是旧算法结果；登录推送前无条件按最新算法重算所有盘面。
        _SS.recalc_all_plates(conn)
    except Exception:
        pass
    try:
        import player_data as PD
    except Exception:
        return 0
    n = 0
    try:
        rids = list(PD.roles_owned(conn))
    except Exception:
        return 0
    for rid in rids:
        try:
            uid = PD.base_uid_of(conn, rid)
        except Exception:
            uid = "role-local-%s" % rid
        if not uid:
            continue
        _push_one(conn, uid, _role_group(rid))
        n += 1
    if n:
        try:
            import game_server as GS
            GS.log("> [星盘] 推送 StarPlateData：%d 个角色" % n)
        except Exception:
            pass
    return n


def _pay_open_cost(conn, role_group, slot_group):
    """开放 LINE 组的费用（star_plate._openSlotCostId -> cost 表）。

    找不到 design 行/费用行 → 视为免费开放（不挡玩家）。货币/素材不足 →
    返回 False（不开放）。扣费与开放在同一调用里完成。"""
    import design as D
    row = None
    for r in D.table("star_plate").values():
        if int(r.get("_roleGroup") or 0) != int(role_group):
            continue
        if int(r.get("_slotSkillGroup") or 0) != int(slot_group):
            continue
        row = r
        break
    if not row:
        return True
    cid = int(row.get("_openSlotCostId") or 0)
    crow = D.table("cost").get(str(cid)) if cid else None
    if not crow:
        return True
    cur = {}
    its = {}
    for t, a in zip(crow.get("_currType") or [], crow.get("_currAmount") or []):
        if int(t or 0) and int(a or 0):
            cur[int(t)] = cur.get(int(t), 0) + int(a)
    for i, a in zip(crow.get("_itemId") or [], crow.get("_itemAmount") or []):
        if int(i or 0) and int(a or 0):
            its[int(i)] = its.get(int(i), 0) + int(a)
    import currency as C
    import items as IT
    if cur and not C.can_pay(conn, list(cur.items())):
        return False
    for iid, n in its.items():
        if IT.count(conn, iid) < n:
            return False
    if cur:
        C.spend(conn, list(cur.items()))
    for iid, n in its.items():
        IT.take(conn, iid, n)
    return True


def handle(conn, u32, u64, s32, strs):
    """PlayerStarPlateServerCmd(uint cmd, List<uint> p2, List<string> p3)。"""
    cmd = int((u32[0] if u32 else [0])[0] or 0)
    arg = u32[1] if len(u32) > 1 and u32[1] else []
    uid = str(strs[0][0]) if strs and strs[0] else ""
    slot_group = int(arg[0]) if arg else 0

    # uid 没带/未知：按当前编队第一个角色兜底（客户端总会带，防御用）
    if not uid:
        try:
            import player_data as PD
            rids = list(PD.roles_owned(conn))
            if rids:
                uid = PD.base_uid_of(conn, rids[0])
        except Exception:
            pass
    if not uid:
        return

    role_group = 0
    try:
        # role id 从 uid 反推（role-local-<rid>）
        rid = int(str(uid).split("-")[-1])
        role_group = _role_group(rid)
    except Exception:
        pass

    e = entry_of(conn, uid, role_group)
    if cmd == 1:                        # changeChooseSlotSkillGroup
        e["choose_slot_skill_group_id"] = slot_group
        _push_one(conn, uid, role_group)
        try:
            import game_server as GS
            GS.log("> [星盘] %s 选择 LINE 组 %s" % (uid, slot_group))
        except Exception:
            pass
    elif cmd == 2:                      # openSlotSkillGroup
        # ③⁸¹：开放 LINE 组要按 star_plate._openSlotCostId 扣费（cost 表）。
        # 客户端按钮只看本地资源够不够，服务器必须自己也扣；不足则不开放
        # （重推原数据 = 客户端回到未开放状态）。
        paid = _pay_open_cost(conn, role_group, slot_group)
        if paid:
            e.setdefault("open_slot_skill_group_list", {})[
                str(slot_group)] = 1
        _push_one(conn, uid, role_group)
        try:
            import game_server as GS
            GS.log("%s [星盘] %s %s LINE 组 %s（open=%s）"
                   % (">" if paid else "!",
                      uid, "开放" if paid else "材料不足·未开放",
                      slot_group, e.get("open_slot_skill_group_list")))
        except Exception:
            pass
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
