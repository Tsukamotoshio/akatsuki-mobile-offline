"""玩家侧固定数据：角色、队伍（全部按终版 design 表还原）。

单独一个模块，是因为**两处都要用**：
  * handlers.h_role     —— role sync（角色 + craft_data + deployment + 队伍顺序）
  * battle.deployment   —— 战斗里敌我单位的 Order 由队伍顺序推出

按终版 design 还原（2026-10-09）：
  * **ナハト・ヴァイス = roleGroup 201**（不是旧的 role 1！）。
    201 是 r1 基础版：_rarity=1、_battleModel=oc001_01（资源齐全，不需要任何
    design 打补丁 —— 旧套的 role 1 模型 scz98_01 在终版 design 里仍是脏数据，
    但终版里主角的正规 id 是 201，压根用不到 scz98）。
  * **クロエ・バーネット = roleGroup 301**（r1=301）。quest 101「遊撃士協会へ」
    的完成奖励（trigger 1000101）里 `_aRoleID=[302]` —— クロエ以 r2（302）入队。
  * 初始队伍 = 只有ナハト(201)；跑完 quest 101 后 302 入队（= 用户记忆里
    "男女主都在"的状态，发生在序章结束、认定试验之前）。
  * quartz 用各自 orbment 的 `_slotDefaultQuartzs` 原值：
    orbment 102（ナハト）=[302001,...]，orbment 103（クロエ）=[304001,...]。
  * craft 列表 = craft_learning 里对应 _group 的全部 _skill（终版 id）。

`conn.state` 里维护：
    roles_owned : [role_id...] 已拥有（初始 [201]，quest101 完加 302）
    deploy      : [role_id...] 出战顺序（默认 = roles_owned）
"""

import json
import os

# 客户端 RoleDefine.ATTRIBUTE_DEFAULT 的完整键集（RoleData 的 resume
# 覆盖会整字典逐个写回；缺键时残留初值会把 ConstructRole 算好的值盖掉，
# 所以测试阵容的 "attribute" 必须给全）。19=Critical 不在默认字典里，
# 但 enemy_roles 一直显式给 19，客户端也能接受。
_ROLE_ATTR_DEFAULT = {
    1: 0, 2: 0, 3: 0, 4: 0, 5: 0,
    6: 0, 7: 0, 8: 0, 9: 0, 10: 0, 11: 0, 12: 0, 13: 0, 14: 0,
    15: 0, 16: 0, 17: 0, 18: 0, 19: 0, 20: 0, 21: 0, 22: 0, 23: 0,
    24: 100, 25: 0, 26: 0, 27: 0,
    31: 0, 32: 0,
    41: 100, 42: 100, 43: 100, 44: 100, 45: 100, 46: 100, 47: 100,
    48: 100, 49: 0,
    51: 0, 52: 0, 53: 0, 54: 0, 55: 0, 56: 0, 57: 0,
}

# 全量角色兜底（role_defs.json，由 build_role_defs.py 从终版表导出）：
# 抽卡抽到的角色不在这张手搓表里，就用它生成 role sync 载荷。
_ROLE_JSON = None


def _role_json():
    global _ROLE_JSON
    if _ROLE_JSON is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "role_defs.json")
        try:
            with open(path, encoding="utf-8") as f:
                _ROLE_JSON = json.load(f)
        except Exception:
            _ROLE_JSON = {"roles": {}, "orbments": {}, "crafts": {}}
    return _ROLE_JSON


# ---------------------------------------------------------------------------
# 着替（衣装）支持：读 role_advance.json 的 role 行（avatar_id/role_group）。
# ⚠️ 不去 import rewards —— rewards 反过来 import 本模块（循环），这里只做
# 纯文件读（同一份导出，字段见 build_role_advance.py）。
# ---------------------------------------------------------------------------
_ADV_JSON = None


def _adv_json():
    global _ADV_JSON
    if _ADV_JSON is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "role_advance.json")
        try:
            with open(path, encoding="utf-8") as f:
                _ADV_JSON = json.load(f)
        except Exception:
            _ADV_JSON = {"roles": {}}
    return _ADV_JSON


_AV2GROUP = None


def _av2group():
    """avatarId(str) -> roleGroup（同组装扮互查用）。"""
    global _AV2GROUP
    if _AV2GROUP is None:
        m = {}
        for r in (_adv_json().get("roles") or {}).values():
            a = int(r.get("avatar_id") or 0)
            g = int(r.get("role_group") or 0)
            if a and g and str(a) not in m:
                m[str(a)] = g
        _AV2GROUP = m
    return _AV2GROUP


def avatar_ids_of_group(conn, grp):
    """该角色组里账号可用的装扮 id 集合。

    = 已拥有角色的 avatarId ∪ 装扮收藏账 avatar_unlock
    （着替换走的旧装扮 id 仍在账上 —— 客户端换装按钮只认 role.Avatar
    字典里有没有目标 avatarId，这条保证换出去还能换回来）。"""
    grp = int(grp or 0)
    out = set()
    if not grp:
        return out
    av2g = _av2group()
    for a in (conn.state.get("avatar_unlock") or []):
        try:
            a = int(a)
        except (TypeError, ValueError):
            continue
        if int(av2g.get(str(a)) or 0) == grp:
            out.add(a)
    adv = (_adv_json().get("roles") or {})
    for rid2 in roles_owned(conn):
        r2 = adv.get(str(int(rid2))) or {}
        if int(r2.get("role_group") or 0) == grp:
            a2 = int(r2.get("avatar_id") or 0)
            if a2:
                out.add(a2)
    return out


# ---------------------------------------------------------------------------
# 回路（導力器）槽位数据：servers/orbment_defaults.json
#   （_incoming/_build_orbment_data.py 从 design orbment/cost 表导出；
#    ⚠️ 槽号一律 1 基——客户端 DesignOrbmentRow.ParseSlots 是 key=i+1、
#    IsValidSlot 也是 1..6。build 脚本 2026-10-11 修过 0 基错位。）
#   {orbment_id: {"ranks": {"1":1,...}, "unlock_costs": {槽:costId},
#                 "unlock_eps": {...}, "upgrade_costs": {槽:[costId...]},
#                 "upgrade_eps": {槽:[ep...]}},
#    "_costs": {costId: {"curr": [[type,amount],...], "item": [[id,amt],...]}}}
# ---------------------------------------------------------------------------
_ORB_JSON = None
_ROLE_ORB_MAP = None


def _orb_json():
    global _ORB_JSON
    if _ORB_JSON is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "orbment_defaults.json")
        try:
            with open(path, encoding="utf-8") as f:
                _ORB_JSON = json.load(f)
        except Exception:
            _ORB_JSON = {}
    return _ORB_JSON


def _role_orbment_map():
    """role id -> orbment id（server 端 design_data.json 的 role 行是精简子集，
    没有 _orbment 字段，这份静态表由 _incoming/_build_monster_book.py 导出）。"""
    global _ROLE_ORB_MAP
    if _ROLE_ORB_MAP is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "role_orbment_map.json")
        try:
            with open(path, encoding="utf-8") as f:
                _ROLE_ORB_MAP = json.load(f)
        except Exception:
            _ROLE_ORB_MAP = {}
    return _ROLE_ORB_MAP


def orbment_id_of(rid):
    return int(_role_orbment_map().get(str(rid)) or 0)


def orbment_row(oid):
    """orbment id -> 槽位数据行（ranks/costs/eps）。"""
    return _orb_json().get(str(oid)) or {}


def orbment_max_rank(oid, slot):
    """槽可达到的最大 rank（客户端语义 maxRank = 升级表长度 + 1）。

    GetSlotMaxRank = _slotCostsOnUpgradeLookup[slot].Length + 1；
    GetSlotEp 按 rank 直接索引 _slotEpsOnUpgrade[slot]——两表必须等长才是
    安全上界（build 脚本保证 design 是等长的）。没有任何升级数据 = 只能
    开封到 1。"""
    row = orbment_row(oid)
    c = (row.get("upgrade_costs") or {}).get(str(slot))
    e = (row.get("upgrade_eps") or {}).get(str(slot))
    if c is None and e is None:
        return 1
    return min(len(c or []), len(e or [])) + 1


def orbment_slot_ranks(rid, conn=None, uid=None):
    """角色各槽当前 rank：{槽(1基,int): rank}。设计默认 + conn.state 覆盖。

    conn.state["orbments"][<uid>]["ranks"] 是 288/289（开封/强化）的账本，
    键是 str(槽号)。uid 给了就按该**实例**读（複製体各自的开槽进度）；
    没给才回退 base_uid_of（含覚醒变身覆写/编成选中实例）。

    ⚠️ 读时钳制到 orbment_max_rank：旧版 289 不封顶，state 里可能存着
    越界 rank——客户端 GetSlotEp 会按 rank 索引 _slotEpsOnUpgrade[slot]
    → IndexOutOfRange → 角色构造（SetRoleFormula）直接崩。"""
    oid = orbment_id_of(rid)
    ranks = {}
    for k, v in (orbment_row(oid).get("ranks") or {}).items():
        ranks[int(k)] = int(v)
    if conn is not None:
        u = str(uid) if uid else base_uid_of(conn, rid)  # 含覚醒变身覆写
        mine = (conn.state.get("orbments") or {}).get(u) or {}
        for k, v in (mine.get("ranks") or {}).items():
            ranks[int(k)] = int(v)
    if oid:
        for s in list(ranks.keys()):
            mx = orbment_max_rank(oid, s)
            if ranks[s] > mx:
                ranks[s] = mx
    return ranks


def orbment_array(rid, conn=None, uid=None):
    """role sync 的 "orbment" 数组：[0, 槽1rank, ..., 槽6rank]。

    ⚠️ 必须真实反映槽等级！客户端 RoleData.SetRoleFormula：
        num += OrbmentUtil.GetSlotEp(row.Orbment, i, orbment[i])  (i=1..6)
        MaxEp += num
    全 0 时角色 MAX EP 永远拿不到回路加成（"开封/强化加的 EP 没加到
    人物身上"的根因——2026-10-11 修复）。
    uid 给了按实例取（複製体的开槽进度各自独立）。"""
    r = orbment_slot_ranks(rid, conn, uid)
    return [0] + [int(r.get(i) or 0) for i in range(1, 7)]


def orbment_costs(cost_id):
    """cost 表行：{"curr": [[type, amount], ...], "item": [[id, amt], ...]}"""
    return (_orb_json().get("_costs") or {}).get(str(cost_id)) or {}


def role_def(rid, conn=None, uid=None):
    """角色 sync 载荷：手搓表优先，其余按终版表生成（equipment/orbment/quartz
    的构造方式与 201/302 完全一致；等级/属性客户端自行重建）。

    conn 给了就读 conn.state["role_lv"]（战斗结算的升级账本，见
    rewards.add_role_exp）覆盖 level —— 打完怪回城后角色面板才会显示新等级。
    **uid = 实例 uid**（2026-10-12 深夜7：複製体等级各自独立，见
    rewards.role_level）。orbment 数组也按当前槽等级实时算（见 orbment_array）。
    """
    rid = int(rid)
    if rid in ROLE_DEFS:
        out = dict(ROLE_DEFS[rid])
    else:
        row = (_role_json().get("roles") or {}).get(str(rid))
        if not row:
            return None
        orb = (_role_json().get("orbments") or {}).get(str(row.get("orbment") or 0)) or []
        # role_defs.json 的 orbments = [主石英, 槽1..槽6]（槽号 1 基）。
        # ⚠️ 旧版把 orb[0]（= 槽1 的默认普通石英）当主石英塞进 quartz[0]，
        # 客户端 RoleData.HasMasterQuartz 只看 quartz[0]!=0 → 全角色被误判
        # 成"有核心回路"（用户 2026-10-18 报"克洛伊/纳哈特原本有核心回路"）。
        qdef = [int(x or 0) for x in orb[:7]]
        qdef += [0] * (7 - len(qdef))
        out = {
            "id": rid,
            "level": 1,
            "uid": "role-local-%s" % rid,
            "equipment": [row.get("weapon") or 0, row.get("armor") or 0, 0],
            "equipment_lv": [0, 0, 0],
            "orbment": [0, 0, 0, 0, 0, 0, 0],
            "quartz": qdef,
            "locked": False,
            "faction": 0,
        }
    if conn is not None:
        # 等级按实例 uid 取（rewards.role_level 钳制 + 老档 rid 键回退）。
        # 无记录 = 覚醒新形态/固定档/複製体 —— 按该形态等级组 LvMin 起步
        # （2026-10-12 深夜修"1 级リィシャ"，同日深夜7 改实例账）。
        try:
            import rewards as _RW
            out["level"] = int(_RW.role_level(conn, rid, uid)[0])
        except Exception:
            pass
        # 2026-10-11 晚修（用户报"核心回路确实装备上去了，但是还是显示装备なし、
        # 属性也没加上"）：角色数据的 quartz 原来写死设计默认值——客户端
        # RoleData.SetRoleFormula 只按这里给的数组加属性（item.Param1→
        # DesignQuartzRow.GetAttrs）并驱动核心回路显示；插进导力器的石英根本没
        # 进数组。现从 conn.state["orbments"][uid]（272/273 已记账）实时覆盖：
        #   master_iid → quartz[0]；iids["<槽>"] → quartz[槽]。
        # ⚠️ 用 `in` 判 0 标记（273 拔除时写 0），不能把拔掉的槽退回设计默认值。
        # ⚠️ 实例 uid：调用方给了 uid（複製体/覚醒实例）就用它，没给才回退
        # base_uid_of（含覚醒变身覆写）。2026-11-01 用户报「喂金猫突然
        # 潜在力+9」：旧实现一律用 base_uid_of(rid)，队伍里改选複製体时
        # "代表实例"变化会让同一实例的 attr_bonus/导力器在 0 和真实值之间
        # 跳，客户端训练结算把它当成本次增量弹 2000853；且同 rid 的
        # #75/#76/#77 会共用同一份潜在力/石英。
        _luid = str(uid) if uid else base_uid_of(conn, rid)
        out["uid"] = _luid
        m = (conn.state.get("orbments") or {}).get(_luid) or {}
        if m:
            q = [int(x or 0) for x in (out.get("quartz") or [])]
            q += [0] * (7 - len(q))
            if "master_iid" in m:
                q[0] = int(m.get("master_iid") or 0)
            for s, v in (m.get("iids") or {}).items():
                try:
                    idx = int(s)
                except (TypeError, ValueError):
                    continue
                if 1 <= idx <= 6:
                    q[idx] = int(v or 0)
            out["quartz"] = q
    if conn is not None:
        # 着替（UIAvatarMenu L182697）：role.Avatar 字典 = 该角色组里可用的
        # 装扮 {avatarId: 衣装等级}。客户端"変更"按钮的门槛就是这个字典
        # （GetRoleAvatarLevel(_baseRole, target) >= 0 才可点）；衣装等级还
        # 参与属性加成（SetRoleFormula → DesignAttributeUpRow(AvatarBonus)
        # 按等级取属性）。2026-10-12 深夜之前我们从不发这个字段 → 装扮全
        # 锁定、按钮永远灰（用户："着替功能里还是不能换装"）。
        arow = (_adv_json().get("roles") or {}).get(str(rid)) or {}
        if int(arow.get("avatar_id") or 0):
            alv = conn.state.get("avatar_lv") or {}
            out["avatar"] = {
                str(a): int(alv.get(str(a)) or 0)
                for a in sorted(avatar_ids_of_group(
                    conn, int(arow.get("role_group") or 0)))}
        # 潜在力（ミッシィ 21/31 训练效果，2026-10-12 深夜7）：role 载荷
        # "attr_bonus" = {RoleAttribute: 点数}（per-实例 uid）。客户端
        # SetRoleFormula 按 attribute_up 行 growValue(2.0)/点 加到属性，
        # 面板显示 "+N"。
        ab = (conn.state.get("role_attr_bonus") or {}).get(out["uid"]) or {}
        if ab:
            out["attr_bonus"] = {str(k): int(v) for k, v in ab.items()}
        # 编成锁定（S_ROLE 260 SetLocked → conn.state["role_locked"]，实例 uid
        # 列表）。客户端 RoleData.locked 驱动锁定图标 + DisbandRule/EditTeamRule
        # 的置灰；不落载荷的话重登就丢。
        _luid = str(uid) if uid else out.get("uid")
        if _luid and _luid in (conn.state.get("role_locked") or []):
            out["locked"] = True
        # 角色状态（飞行船船员 11 / 12 / 15、编队 2 / 3，见 airship.behavior_info）。
        # 客户端的船员候选列表靠它排除编队成员和别处的船员；空闲不发字段。
        if _luid:
            try:
                import airship as _AS
                _bhv = _AS.behavior_info(conn, _luid, rid, "#" in _luid)
                if _bhv:
                    out["behavior"] = _bhv
            except Exception:
                pass
        # 装备强化（S_BACKPACK 35，equip.py 落账）：
        #   equip_lv  = {rid: [武器+N, 防具+N]}（0..9）
        #   equip_ovr = {rid: [武器id, 防具id]}（+9 满级转生后的后继装备覆写）
        el = (conn.state.get("equip_lv") or {}).get(str(rid))
        if el:
            out["equipment_lv"] = [int(el[0] or 0), int(el[1] or 0), 0]
        eo = (conn.state.get("equip_ovr") or {}).get(str(rid))
        if eo:
            eq = list(out.get("equipment") or [0, 0, 0])
            # ③⁸⁰ 続：equip_ovr 只保存 **+9 转生后的 equipment 行**
            # （设计基准 → _nextEquipId 链）。旧版穿脱会把物品 id（410000
            # 緋紅丸）写进来；不在链上的值一律忽略（保持设计基准行），
            # 否则客户端 `GetEquipUpgrade` 会照错误行算 35 训练。
            try:
                import equip as _EQ
                for _i in (0, 1):
                    want = int(eo[_i] or 0) if _i < len(eo) else 0
                    if want and want != int(eq[_i] or 0) and \
                            _EQ._chain_reaches(int(eq[_i] or 0), want):
                        eq[_i] = want
            except Exception:
                pass
            out["equipment"] = eq
        # 装备穿脱（S_BACKPACK 33，equip.py 落账）：equipment_item = 身上实际
        # 穿着的物品实例——客户端"身上那件"显示 + "脱下"按钮的存在判据
        # （GetEquipmentItem 读它；缺了脱装按钮点不动，2026-10-16 实装）。
        # 键 = EquipmentItemType 1..4；值 = ItemData JSON（attrs 结构；
        # 非强化物品补 equipped_times=-1 兜底——缺 enhancement 块客户端
        # 确认穿装时 new EnhancementData(0) 会空引用炸）。
        eis = conn.state.get("equip_items") or {}
        # ⚠️ 2026-10-16（③⁷⁶c）：**複製体（实例 uid）不借用本体的装备**。
        # 旧回退会让 4 只複製体全都显示"穿着本体的武器"（"突然出现5个头像
        # 装备五把武器"），客户端还把複製体 uid 当成穿着者发强化请求
        # （③⁷⁶b 的根）。只有"没给实例 uid"或 uid==本体 uid 时才回退。
        ei = (eis.get(str(uid)) or {}) if uid else {}
        if not ei and (not uid or str(uid) == str(out.get("uid"))):
            ei = eis.get(str(out.get("uid"))) or {}
        if ei:
            # attrs 兜底（含 level.id=LevelGroup）统一走 equip._normalize_eq_attrs：
            # 缺 id 客户端会按 lvMax=0 判"已强化满"（2026-10-16 实报）。
            import equip as EQ
            eij = {}
            for k, v in ei.items():
                if not isinstance(v, dict) or not int(v.get("iid") or 0):
                    continue
                a = EQ._normalize_eq_attrs(v.get("attr"), int(v["iid"]))
                eij[str(k)] = {
                    "iid": int(v["iid"]),
                    "uid": "item-%s" % int(v.get("slot") or 0),
                    "quantity": 1, "capacity": 1, "attrs": a,
                }
            if eij:
                # P0-1：套装 2/3 件效果注入本次 RoleData 的装备副本。
                # 只改下发副本，不写存档；客户端 SetRoleFormula 与服务端
                # role_attrs 都会把注入的 eq_extra_attr 算进去。
                try:
                    import equip_affix as _EA
                    _EA.inject_set_bonus(eij)
                except Exception:
                    pass
                out["equipment_item"] = eij
    out["orbment"] = orbment_array(rid, conn, uid)
    # ── 计算器「发送测试阵容」覆盖（2026-10-25 wa241）──
    # conn.state["test_lineup"] = {"active": True, "members": {rid: {...}}}
    # 只改**本次 RoleData 载荷**：等级 80、客户端 attribute（resume 保留）、
    # crafts（满技能）。不写 role_lv / role_attr_bonus / 设计表，关闭即恢复。
    try:
        _tl = conn.state.get("test_lineup") or {}
        _e = ((_tl.get("members") or {}).get(str(int(rid)))
              if _tl.get("active") else None)
        # 成员表里有这个 rid 就算启用（配置可能是空 dict）。
        if _e is not None:
            out["level"] = int(_e.get("level") or 80)
            _attrs = {}
            for _k, _v in (_e.get("attrs") or {}).items():
                try:
                    _attrs[int(_k)] = float(_v)
                except (TypeError, ValueError):
                    continue
            # 先用（不含测试覆盖的）完整属性算一遍，得到客户端
            # ConstructRole 在 Lv80 下的整套值；再叠用户填写值。
            # attribute 必须给全键，否则 resume 回写会拿初值盖掉
            # 计算值（如 EP/CostRate）。
            _full = {}
            try:
                import role_attrs as _RA
                _full = _RA.player_attrs(
                    conn, rid, uid, rd=out, apply_test=False) or {}
            except Exception:
                _full = {}
            _all = dict(_ROLE_ATTR_DEFAULT)
            _all.update({int(k): int(v) for k, v in _full.items()})
            for _k, _v in _attrs.items():
                _all[int(_k)] = _v
            # 2026-10-25 用户第 4 条：计算器下发角色 EP 固定 9999
            # （3=Ep / 4=MaxEp，RoleAttribute 枚举）。只在本 RoleData
            # 载荷里覆盖，不改存档/设计表。
            _all[3] = 9999.0
            _all[4] = 9999.0
            out["resume"] = True
            out["attribute"] = {str(k): float(v)
                                for k, v in _all.items()}
            _skills = [int(x) for x in (_e.get("skills") or [])
                       if int(x or 0) > 0]
            if _skills:
                # 只放满级 id（客户端 GetLearningSkill 取同组第一项；
                # 根 id 在前会被选成 Lv1，见 _max_craft_skills 注释）
                out["crafts"] = _max_craft_skills(_skills)
    except Exception:
        pass
    return out


def battle_role_def(conn, rid, uid=None):
    """RoleData prototype：客户端会**直接拿它当战斗单位**的场合用
    （试炼の道 roles_prototype / 武術大会 ateams）。

    ⚠️ 2026-10-21（用户实报"试炼之道进入战斗后没有战技、S技和魔法"）：
    客户端 GetConqueringTeamRolesClone 优先用 RoleOriData（= 服务器
    roles_prototype），拿不到才克隆 PlayerRole。而 RoleData 反序列化后的
    ConstructRole→SetRoleGrow 只有 **crafts != null** 时才重建战技列表并
    SetDefaultScraft；proto 缺 crafts → 战斗菜单里战技/S技全空。
    这里按 craft_group 带上与 PlayerRole 同源的 craft_learning 全量列表
    （客户端再按稀有度/装扮/装备条件过滤，和正常队伍一致）。
    """
    d = role_def(rid, conn, uid)
    if not d:
        return None
    d = dict(d)
    if uid:
        d["uid"] = uid
    adv = (_adv_json().get("roles") or {}).get(str(int(rid))) or {}
    cg = int(adv.get("craft_group") or 0)
    if cg:
        cd = craft_data(conn)
        d["crafts"] = list((cd.get(str(cg)) or {}).get("crafts") or [])
    return d


# ---------------------------------------------------------------------------
# 角色定义（终版 design 原值摘录）
# ---------------------------------------------------------------------------

# 每个角色的 role sync 载荷。equipment/orbment/quartz 是定长数组，
# 客户端 RoleData.OnDeserialized 直接读 Length，缺一个就是 NRE。
ROLE_DEFS = {
    # ナハト・ヴァイス r1（role 201）：
    #   _weapon=500001 _armor=400001 _orbment=102 _craftGroup=201 _commonAtk=8012
    #   _spd=15.163 _rarity=1 _levelGroup=111
    201: {
        "id": 201,
        "level": 1,
        "uid": "role-local-201",
        "equipment": [500001, 400001, 0],
        "equipment_lv": [0, 0, 0],
        "orbment": [0, 0, 0, 0, 0, 0, 0],
        # quartz[0]=主石英（orbment 102 的 _defaultMasterQuartz = 0，
        # 即ナハト**没有**默认核心回路）；302001 是**槽1**的默认普通石英
        # （HP 1）——旧版误放进 quartz[0]，客户端就把他当成有核心回路。
        "quartz": [0, 302001, 0, 0, 0, 0, 0],
        "locked": False,
        "faction": 0,
    },
    # クロエ・バーネット r2（role 302，quest 101 奖励）：
    #   _weapon=500101 _armor=400101 _orbment=103 _craftGroup=301 _commonAtk=8013
    #   _spd=15.424 _rarity=2 _levelGroup=116
    302: {
        "id": 302,
        "level": 1,
        "uid": "role-local-302",
        "equipment": [500101, 400101, 0],
        "equipment_lv": [0, 0, 0],
        "orbment": [0, 0, 0, 0, 0, 0, 0],
        # quartz[0]=主石英（orbment 103 的 _defaultMasterQuartz = 0，
        # クロエ**没有**默认核心回路）；304001（攻撃1）是**槽1**默认普通
        # 石英，放在 quartz[1]（旧版误当主石英 → "自带核心回路"假象）。
        "quartz": [0, 304001, 0, 0, 0, 0, 0],
        "locked": False,
        "faction": 0,
    },
}

# 初始拥有（quest 101 完成后 302 由奖励触发加入，见 handlers._grant_role）
STARTER_ROLE_IDS = [201]

# ---------------------------------------------------------------------------
# 角色栏位（2026-11-01 用户裁定：严格上限）
#   * 初始 50，可购买扩充（70BC +5）到 1000；
#   * **不再随角色入库自动扩充**（旧的 _ensure_role_fit 只在旧档首次登录
#     迁移一次，见 handlers._ensure_role_fit）；
#   * 非剧情入库超过栏位 → 拒绝；剧情固定加入（join_team=True）例外。
# 客户端 MaxNumber = additional_number + max_number（handlers 发 520/513 时
# 用 -_ROLE_CLIENT_ADDITIONAL 折算）。
ROLE_BASE_MAX = 50
ROLE_EXTRA_MAX = 950
ROLE_CLIENT_ADDITIONAL = 800
ROLE_MAX_NUMBER = ROLE_BASE_MAX + ROLE_EXTRA_MAX
# 栏位已满提示：客户端 design_8 触发器 59990（_aSysMsgId=83
# 「隊員の所持数が上限を超えました」）。补丁工具
# tools/questfix/build_role_full_msg.py；客户端没打补丁时此触发无副作用。
ROLE_FULL_TRIGGER_ID = 59990


def role_capacity(conn):
    """当前角色栏位上限（基础 + 已购扩充）。"""
    return ROLE_BASE_MAX + int(conn.state.get("role_max_extra") or 0)


def role_instance_count(conn):
    """已占用栏位 = 本体 + 複製体实例数（与客户端 RolePool.Count 同口径）。"""
    try:
        return len(role_instances(conn))
    except Exception:
        return len(roles_owned(conn))


def role_slots_left(conn):
    return max(0, role_capacity(conn) - role_instance_count(conn))


def role_capacity_full(conn):
    return role_slots_left(conn) <= 0


def notify_role_full(conn):
    """推 design_8 的栏位已满 sysmsg（text 83）。无补丁客户端安全忽略。"""
    try:
        import rpc_ids as _R
        conn.push(_R.C_TRIGGER, uint32=[[512], [1, ROLE_FULL_TRIGGER_ID]])
    except Exception:
        pass

# 战技（クラフト）—— craft_data 按 craft_group 索引：
#     {<craft_group>: {"craft_group": N, "crafts": [已学会 skill id...]}}
# 列表 = 终版 craft_learning 里该 _group 的全部 _skill（客户端再按条件过滤）。
CRAFT_GROUPS = {
    201: [120011, 120031, 120061, 120071, 120091, 120111, 120121, 120131,
          120141, 120151, 120153, 120159, 120165, 120171, 120177, 120180,
          120183, 200001, 200021, 200031,
          1200111, 1200121],                          # ナハト role 201（25 条）
    301: [120211, 120241, 120261, 120271, 120291, 120311, 120321, 120331,
          120341, 120351, 120353, 120361, 200001, 200041, 200051,
          1202111, 1202121, 1202131, 1202141, 1202151, 1202161, 1202171,
          1202181, 1202191, 1202201, 1202211],        # クロエ role 301（31 条）
}


# 【已回退 2026-10-16】这里曾有 CRAFT_EXTRA = {2501: [124071]} "废案复活"补丁
# （2026-10-09 patch_scraft.py 把理查德 S 技 124051→124071 桜花残月，并在此
# 把 124071 塞进下发列表）。用户要求"把理查德的 S 技换回原来的"——已整体回退：
#   * webroot\design\design_2.unity3d 恢复原版（craft_learning 行 5013 = 124051）
#   * role_defs.json 重生成（crafts[2501] 回到 124051）
# 别再向理查德组补 124071。


def _max_craft_skills(skills):
    """把战技 id 列表规范成「每条 SkillGroup 只保留满级 id」。

    ⚠️ 为什么不能同时放根 id 和满级 id（wa241d 的错误假设）：
    客户端 `Craft.GetCrafts` → `GetLearningSkill(_crafts, root)` 是**按列表
    顺序取第一个同 SkillGroup 的项**（反编译 338619-338629），不是「找最高级」。
    列表排序后根 id 永远在满级 id 前面 → 客户端始终选到根 id（Lv1），
    所以「发放的测试阵容技能没有全满」。
    Aura 条件 `CraftContains` 只比较 SkillGroup，满级 id 与根 id 同组，
    因此列表里**只放满级 id** 就能同时满足 Aura 条件。
    """
    out = []
    seen = set()
    try:
        import rewards as _RW
        chains = _RW._skill_chains()
    except Exception:
        chains = {}
    for sid in skills:
        try:
            cur = int(sid)
        except (TypeError, ValueError):
            continue
        seen_chain = set()
        while cur and cur not in seen_chain:
            seen_chain.add(cur)
            nxt = int((chains.get(str(cur)) or {}).get("next") or 0)
            if not nxt or nxt in seen_chain:
                break
            cur = nxt
        row = chains.get(str(cur)) or chains.get(str(sid)) or {}
        grp = row.get("grp")
        key = int(grp) if grp else ("id", int(cur))
        if key in seen:
            continue
        seen.add(key)
        out.append(int(cur))
    return out


def craft_data(conn=None):
    """craft_data 按 craft_group 索引。除手搓的 201/301 外，把"当前拥有角色"
    的 craftGroup 也从全量表补上（抽卡角色要有战技菜单）。"""
    out = {str(g): {"craft_group": g, "crafts": sorted(set(v))}
           for g, v in CRAFT_GROUPS.items()}
    if conn is not None:
        rj = _role_json()
        for rid in roles_owned(conn):
            row = (rj.get("roles") or {}).get(str(rid))
            if not row:
                continue
            g = row.get("craftGroup")
            if g and str(g) not in out:
                skills = list((rj.get("crafts") or {}).get(str(g)) or [])
                if skills:
                    out[str(g)] = {"craft_group": g,
                                   "crafts": sorted(set(skills))}
    # 战技升级账（2026-10-12 深夜7，ミッシィ 91/41 训练效果）：
    # craft_swap = {craft_group: {原id: 当前id}}（rewards.craft_upgrade_once 记，
    # skill._nextLevel 链推进）。重建时把列表里的旧 id 换成当前 id。
    if conn is not None:
        for g, m in (conn.state.get("craft_swap") or {}).items():
            if str(g) not in out or not isinstance(m, dict):
                continue
            cur = []
            for s in out[str(g)]["crafts"]:
                try:
                    cur.append(int(m.get(str(s), s)))
                except (TypeError, ValueError):
                    cur.append(s)
            out[str(g)]["crafts"] = sorted(set(cur))
    # ── 计算器测试阵容：相关 craftGroup 的技能列表提升到满级链末端 ──
    # 客户端 HandleServerSyncData → CheckAndSetCraft 会拿这里的 Craft 对象
    # **覆盖** RoleData.crafts。只改 RoleData.crafts 不够——必须同时把
    # craft_data 的该组换成满级（根 id + 链末端），否则又会回落到实际等级。
    if conn is not None:
        try:
            _tl = conn.state.get("test_lineup") or {}
            if _tl.get("active"):
                _rj = _role_json()
                for _rid_s in (_tl.get("members") or {}):
                    try:
                        _row = ((_rj.get("roles") or {})
                                .get(str(int(_rid_s))) or {})
                    except (TypeError, ValueError):
                        continue
                    _g = _row.get("craftGroup")
                    _base = [int(x) for x in
                             ((_rj.get("crafts") or {}).get(str(_g)) or [])]
                    if not _g or not _base:
                        continue
                    # 只放满级 id：客户端 GetLearningSkill 按列表顺序取
                    # 第一个同组项，根 id 在前 → 永远显示 Lv1（wa242b）
                    out[str(_g)] = {
                        "craft_group": int(_g),
                        "crafts": sorted(set(_max_craft_skills(_base)))}
        except Exception:
            pass
    return out


# 男女主默认普通石英（设计 orbment 102/103 的槽1 默认值）：
#   201 ナハト = HP1（302001）/ 302 クロエ = 攻撃1（304001）。
# 原版是"角色自带、可拔下"的实物；旧版只在 role_def 里当默认值显示，
# 背包里没有实物 → 拔不下来，装上别的再拔掉就永久消失（2026-11-01
# 用户第 3 条：女主 302 的槽1 已被 273 写成 0，怎么都装不回来）。
DEFAULT_SLOT_QUARTZ = {201: (1, 302001), 302: (1, 304001)}


def _free_quartz_sid(conn, iid):
    """找一份未装备、数量 1 的石英记录；没有就拆堆叠/新发一份。"""
    import items as IT
    iid = int(iid)
    used = IT._equipped_sids(conn)
    recs = [(int(r.get("slot") or 0), r) for _k, r in IT._recs(conn, iid)]
    for slot, r in recs:
        if slot and slot not in used and int(r.get("a") or 0) == 1:
            return slot
    # 堆叠（a>1）里拆一份：装备中的记录必须是独立实例（同 272 的语义）。
    for slot, r in recs:
        if not slot or slot in used or int(r.get("a") or 0) <= 1:
            continue
        ns = IT._next_slot(conn)
        st = IT._store(conn)
        new = {"a": 1, "slot": ns,
               "bp": int(r.get("bp") or IT._TYPE_QUARTZ),
               "loc": int(r.get("loc") or IT._CBT_STORAGE_N)}
        key = str(iid)
        if key in st:
            key = "%s@%s" % (iid, ns)
        st[key] = new
        r["a"] = int(r.get("a") or 0) - 1
        IT._persist(conn)
        IT._push_change_multi(conn, [(iid, r), (iid, new)])
        return ns
    before = {int(r.get("slot") or 0) for _k, r in IT._recs(conn, iid)}
    IT.grant(conn, iid, 1, push=False)
    for _k, r in IT._recs(conn, iid):
        slot = int(r.get("slot") or 0)
        if slot and slot not in before and int(r.get("a") or 0) == 1:
            return slot
    for _k, r in IT._recs(conn, iid):
        slot = int(r.get("slot") or 0)
        if (slot and slot not in IT._equipped_sids(conn)
                and int(r.get("a") or 0) == 1):
            return slot
    return 0


def ensure_default_quartz(conn, rids=None):
    """把男女主设计自带的槽1默认石英补成**真实物品**并装上（只补一次）。

    2026-11-01 用户第 3 条："从新手战斗出来的男主理应默认带着 HP1，
    女主默认带着攻击1"。旧实现只在 role_def 的 quartz[] 里给默认值，
    背包没有实物——拔下时装的是"空气"，装上别的再拔掉默认值也回不来。
    这里在登录（_after_login）和角色获得（grant_role）时补实物：
      * 记 `default_quartz_done`（rid 列表）——玩家之后自己拔掉/换掉
        不会被再次塞回；
      * 槽1 已有别的石英 → 不覆盖，只记 done；
      * 本体已被解雇（role_base_gone）→ 不补，记 done；
      * 只在在线/开发规则下执行（离线冻结基线不改）。
    返回本次补上的 [(rid, slot, iid, sid), ...]。
    """
    try:
        import server_config as _SC
        if not _SC.ONLINE_RULES:
            return []
    except Exception:
        return []
    import items as IT
    owned = {int(x) for x in roles_owned(conn)}
    todo = [int(r) for r in (rids if rids is not None else DEFAULT_SLOT_QUARTZ)
            if int(r) in owned and int(r) in DEFAULT_SLOT_QUARTZ]
    done = conn.state.setdefault("default_quartz_done", [])
    done_set = {str(x) for x in done}
    gone = {str(x) for x in role_base_gone(conn)}
    orb = conn.state.setdefault("orbments", {})
    changed = []
    for rid in todo:
        if str(rid) in done_set:
            continue
        slot, iid = DEFAULT_SLOT_QUARTZ[rid]
        iid = int(iid)
        if str(rid) in gone:
            done.append(str(rid))
            done_set.add(str(rid))
            continue
        base = _base_uid_raw(conn, rid)
        m = orb.setdefault(base, {})
        cur_iid = int((m.get("iids") or {}).get(str(slot)) or 0)
        if cur_iid and cur_iid != iid:
            # 玩家已在这个槽装了别的石英：尊重现状，不覆盖。
            done.append(str(rid))
            done_set.add(str(rid))
            continue
        sid = 0
        if cur_iid == iid:
            cur_sid = int((m.get("slots") or {}).get(str(slot)) or 0)
            live = {int(r.get("slot") or 0)
                    for _k, r in IT._recs(conn, iid)
                    if int(r.get("bp") or 0) == 8
                    and int(r.get("a") or 0) > 0}
            if cur_sid and cur_sid in live:
                sid = cur_sid
        if not sid:
            sid = _free_quartz_sid(conn, iid)
        if not sid:
            continue                    # 背包异常：不记 done，下次登录再试
        m.setdefault("iids", {})[str(slot)] = iid
        m.setdefault("slots", {})[str(slot)] = sid
        changed.append((rid, slot, iid, sid))
        done.append(str(rid))
        done_set.add(str(rid))
    for rid, slot, iid, sid in changed:
        try:
            import game_server as _GS
            _GS.log("> [角色] 补默认石英：role %s 槽%s item %s"
                    "（背包槽 %s）" % (rid, slot, iid, sid))
        except Exception:
            pass
    if changed:
        # items.grant/_free_quartz_sid 的落盘发生在设置账本之前；这里再落
        # 一次，保证 orbments/default_quartz_done 与物品同时进存档
        # （中途断线不会出现"物品有了、槽1 还空着"→ 下次重复发给新份）。
        try:
            IT._persist(conn)
        except Exception:
            pass
    return changed


def roles_owned(conn):
    """当前账号拥有的角色 id（初始 [201]，quest101 后 +302）。"""
    return conn.state.setdefault("roles_owned", list(STARTER_ROLE_IDS))


def grant_role(conn, role_id, join_team=False, push_level=True):
    """角色入账。join_team=True（剧情奖励，如 quest101 的クロエ）时同时编入出战队伍。

    push_level=False：调用方要在入账后改写本体 uid（抽卡首只的独立 UID）
    时用——避免先用默认 uid 推一次等级实体，再推一次正确 uid。

    ⚠️ 2026-10-10 修的坑：旧代码在 "deploy" 已存在时走到 `return False`，
    奖励层（design.exec_trigger）把它当"没入账" → **不推 role sync** →
    客户端永远看不到新角色（用户实测：quest101 完成、クロエ没入队）。
    另外 deploy 已存在时即使入账也不会自动编队——剧情入队角色应带上
    （原版：101 后男女主同队；TEAM_SIZE 满员则不塞）。
    """
    owned = roles_owned(conn)
    if role_id in owned:
        return False
    # 2026-11-01 严格栏位：非剧情固定加入（join_team）在栏位满时拒绝入库。
    # 剧情固定加入例外（用户裁定：不拒绝，避免卡主线）。
    if not join_team and role_capacity_full(conn):
        notify_role_full(conn)
        try:
            import game_server as _GSrc
            _GSrc.log("! [角色栏位] 已满（%d/%d）→ 拒绝入库 role=%s"
                      % (role_instance_count(conn), role_capacity(conn),
                         role_id))
        except Exception:
            pass
        return False
    # 罕见：覚醒变身的旧形态占着这个默认 uid（role_uid_override）时，
    # 真身（原形态）回来了 → 旧形态让位（改回它自己的默认 uid）
    ov = role_uid_override(conn)
    mine = "role-local-%s" % role_id
    prev_uid = _base_uid_raw(conn, role_id)
    for k in [k for k, v in ov.items() if v == mine]:
        ov.pop(k, None)
    # 新获得的本体角色必须从干净状态开始。role_lv / role_attr_bonus /
    # orbments / equip_items 都是按实例 uid 记账，角色被消耗/解雇/回档后
    # 这些键可能残留；不清理的话再次获得会继承上次的等级、潜在力、装备
    # 和 M 石英（2026-10-22 用户实报：抽到 62105 显示 Lv30 / 潜在力+8 /
    # 战技列表带旧 M 效果）。prev_uid 覆盖抽卡首只曾用独立 UID 的情况。
    # ⚠️ craft_swap 是**按 craftGroup 共享**的（客户端
    # PlayerRole.GetCraft(role.CraftGroup) 以组为键，6601 的所有莉夏
    # 共用）——原版模型，不要在这里清。
    for key in ("role_lv", "role_attr_bonus", "orbments", "equip_items"):
        d = conn.state.get(key)
        if isinstance(d, dict):
            d.pop(mine, None)
            if prev_uid != mine:
                d.pop(prev_uid, None)
    for key in ("equip_lv", "equip_ovr"):
        d = conn.state.get(key)
        if isinstance(d, dict):
            d.pop(str(role_id), None)
            d.pop(role_id, None)
    dupes = conn.state.get("role_dupes")
    if isinstance(dupes, dict):
        dupes.pop(str(role_id), None)
    # 本体单独解雇后留下的"本体已移除"标记也清掉：这次是全新获得。
    bg = conn.state.get("role_base_gone")
    if isinstance(bg, list):
        while str(role_id) in bg:
            bg.remove(str(role_id))
    locks = conn.state.get("role_locked")
    if isinstance(locks, list) and mine in locks:
        locks.remove(mine)
    ov.pop(str(role_id), None)
    owned.append(role_id)
    mark_orbment_dirty(conn)
    # 男女主默认普通石英实物化（201 HP1 / 302 攻撃1，2026-11-01）。
    # 放在 grant_role 里：quest101 奖励クロエ加入时当场补，不用等重登。
    if int(role_id) in DEFAULT_SLOT_QUARTZ:
        try:
            ensure_default_quartz(conn, [role_id])
        except Exception:
            pass
    # 旧队伍/替补列表里如果还残留这个 rid，先移除；剧情入队由 join_team
    # 在下面重新加入。否则新抽到的角色会直接占用旧队伍位置。
    for key in ("deploy", "team_sub"):
        lst = conn.state.get(key)
        if isinstance(lst, list):
            while role_id in lst:
                lst.remove(role_id)
    if join_team:
        dep = conn.state.get("deploy")
        if dep is None:
            # 2026-10-26：旧实现 deploy=None 时什么都不做 → deploy_ids 的
            # "默认=全部已拥有角色" 把登录奖励拿到的みっしぃ也塞进出战队伍
            # （用户实报"队里为什么会有咪西"）。剧情入队先落初始队伍。
            dep = [r for r in STARTER_ROLE_IDS if r in owned]
            conn.state["deploy"] = dep
        if len(dep) < TEAM_SIZE and role_id not in dep:
            dep.append(role_id)
    # ⚠️ 2026-10-10 深夜修：新角色必须**立刻补推等级实体**。客户端 PlayerLevel
    # 缺 role-local-<id> 时，训练面板/角色详情点该角色直接抛 LevelException
    # （实机复现：报告前重放中鉴定拿到米西(67) 后点训练面板 → 异常打在
    # UICamera 点击管线里 → 之后的引导层失去响应）。此前只在登录/训练结算
    # 时会推 S_LEVEL，中途入队的角色要等下次登录才补上。
    if push_level:
        try:
            import handlers as _H
            _H.push_level_sync(conn)
        except Exception:
            pass
    # 日間「中級挑戦」9132「キャラクターを10人獲得」= 当日获得角色数
    try:
        import achv as _A2
        _A2.on_daily(conn, "d_role_get")
    except Exception:
        pass
    # 全表挂钩批次：みっしぃ 计数（9320）+ 成员数/★5★6 进度刷新（3091-3097 等）
    try:
        import achv as _A3
        _A3.on_role_get(conn, role_id)
    except Exception:
        pass
    return True


def grant_roles_bulk(conn, role_ids):
    """批量直接入账（GM「一般召集全员」用），不逐只推送/不计成就。

    与 grant_role 的差别：不调用 push_level_sync / achv.on_role_get——
    247 只逐个推会刷屏且客户端卡顿；由调用方在最后统一重推角色表+等级表
    并 persist。返回本次新增的 role id 列表（已拥有→跳过）。
    """
    owned = roles_owned(conn)
    owned_set = {int(x) for x in owned}
    ov = role_uid_override(conn)
    added = []
    for rid in sorted({int(x) for x in role_ids if int(x or 0) > 0}):
        if rid in owned_set:
            continue
        mine = "role-local-%d" % rid
        # 新获得的本体角色从干净状态开始（同 grant_role）。
        for k in [k for k, v in ov.items() if v == mine]:
            ov.pop(k, None)
        ov.pop(str(rid), None)
        for key in ("role_lv", "role_attr_bonus", "orbments", "equip_items"):
            d = conn.state.get(key)
            if isinstance(d, dict):
                d.pop(mine, None)
        for key in ("equip_lv", "equip_ovr"):
            d = conn.state.get(key)
            if isinstance(d, dict):
                d.pop(str(rid), None)
                d.pop(rid, None)
        dupes = conn.state.get("role_dupes")
        if isinstance(dupes, dict):
            dupes.pop(str(rid), None)
        bg = conn.state.get("role_base_gone")
        if isinstance(bg, list):
            while str(rid) in bg:
                bg.remove(str(rid))
        locks = conn.state.get("role_locked")
        if isinstance(locks, list) and mine in locks:
            locks.remove(mine)
        for key in ("deploy", "team_sub"):
            lst = conn.state.get(key)
            if isinstance(lst, list):
                while rid in lst:
                    lst.remove(rid)
        owned.append(rid)
        owned_set.add(rid)
        added.append(rid)
    return added


def revoke_roles_bulk(conn, role_ids):
    """从角色仓库删除一批角色（GM `roledel` / 计算器「从仓库删除阵容」）。

    - 只动 roles_owned；同时从 deploy / team_sub 移除，避免出战列表引用
      不存在的角色（客户端编成/战斗会查不到 RoleData）。
    - 等级/回路/装备等按 uid 的记账保留：重新发放时 grant_roles_bulk
      会按"新获得"清掉（见上）。
    返回实际删除的 role id 列表。
    """
    owned = roles_owned(conn)
    owned_set = {int(x) for x in owned}
    removed = []
    for rid in sorted({int(x) for x in role_ids if int(x or 0) > 0}):
        if rid not in owned_set:
            continue
        while rid in owned:
            owned.remove(rid)
        owned_set.discard(rid)
        bg = conn.state.get("role_base_gone")
        if isinstance(bg, list):
            while str(rid) in bg:
                bg.remove(str(rid))
        for key in ("deploy", "team_sub"):
            lst = conn.state.get(key)
            if isinstance(lst, list):
                while rid in lst:
                    lst.remove(rid)
        removed.append(rid)
    return removed


def heal_stale_role_state(conn):
    """一次性修复历史残留的角色进度（2026-10-22）。

    症状：抽到 62105（制服・リーシャ ★5）时直接显示 Lv30、潜在力+8、
    旧 M 石英效果——这些是角色以前被消耗/回档后没有清掉的按 uid 记账
    （role_lv / role_attr_bonus / orbments / equip_items）。
    判定：`role_lv[uid].lv` 超过该 role 等级组的 lv_max（正常等级会被
    钳在 lv_max，超过 = 旧进度残留），按新获得处理：回到 lv_min、xp=0，
    清掉潜在力/回路/装备。craft_swap 不清（按 craftGroup 共享，原版模型）。
    """
    if conn.state.get("role_state_heal_v1"):
        return 0
    try:
        import rewards as _RW
    except Exception:
        return 0
    n = 0
    for rid in list(roles_owned(conn)):
        uid = base_uid_of(conn, rid)
        rec = (conn.state.get("role_lv") or {}).get(uid)
        if not rec:
            continue
        try:
            row = _RW.role_row(int(rid)) or {}
            curve = _RW.level_curve(row.get("_levelGroup")) or {}
            lv_max = int(curve.get("lv_max") or 0)
            lv = int(rec.get("lv") or 0)
        except Exception:
            continue
        if not lv_max or lv <= lv_max:
            continue
        rec["lv"] = int(curve.get("lv_min") or 1)
        rec["xp"] = 0
        for key in ("role_attr_bonus", "orbments", "equip_items"):
            d = conn.state.get(key)
            if isinstance(d, dict):
                d.pop(uid, None)
        for key in ("equip_lv", "equip_ovr"):
            d = conn.state.get(key)
            if isinstance(d, dict):
                d.pop(str(rid), None)
                d.pop(rid, None)
        n += 1
    conn.state["role_state_heal_v1"] = 1
    return n


def deploy_ids(conn):
    """出战队伍（role id 列表）。默认 = 初始队伍（201；101 后 +302）。

    2026-10-26：旧默认是 `list(roles_owned(conn))`——所有已拥有角色自动
    出战；登录奖励/抽卡拿到的角色会直接挤进队伍（用户实报队里出现咪西）。
    没有 deploy 账本时只回初始主角，剧情入队由 grant_role(join_team=True)
    落 deploy。
    """
    dep = conn.state.get("deploy")
    if dep:
        return list(dep)
    owned = set(roles_owned(conn))
    return [r for r in STARTER_ROLE_IDS if r in owned]


def roles_payload(conn):
    """role sync 的 roles_data：{pid: role_payload}。

    pid = 字符化的实例 id（本体=rid，複製体=1e9+serial，见 role_instances）；
    每个实例的 uid 覆写成自己的实例 uid（複製体 "role-local-<rid>#<serial>"），
    否则 33 只みっしぃ会全指向同一个 uid。
    """
    out = {}
    for pid, uid, rid in role_instances(conn):
        d = role_def(rid, conn, uid)
        if d:
            d = dict(d)
            d["uid"] = uid
            out[str(pid)] = d
    return out


def deploy_payload(conn):
    return [int(rid) for rid in deploy_ids(conn)]


# 编成槽位（EditDeployment 面板）：7 列 × N 行的布阵格，客户端把"槽位编号"
# 编码成 [x, y] 整数对（item = y*7 + x），4 个先发各一对 —— role sync 的
# "deployment" 字段与 266(Deploy) 的 522 回包**都是这个格式，不是 role id**！
# （吃过亏：发 role id 列表时 EditDeployment.OnEnable -> GetRoleDeploymentIndex
#   直接 List 越界，面板一开就抛异常、保存永远等不到 522 回包 → 转圈。）
DEFAULT_SLOTS = [0, 2, 1, 2, 2, 2, 3, 2]   # 先发 i 站中间一行第 i 格


def _normalize_deployment_slots(slots):
    """把客户端/旧档的槽位表整理成 4 个**唯一且在范围内**的 (x,y)。

    2026-11-01 用户实报（long021）：
      * 编成面板第 4 人拖不动；
      * 点保存一直 loading。
    客户端 `EditDeployment.SendRoleTeamAndDeploymentRpc` 先发 258，再按
    `_deployRoleIconList` 找每个攻击角色的格位；只要有一个攻击角色找不到
    格位就 `return`，266 永远不发 → 保存永久转圈。
    根因是服务器槽位表可能出现**重复格位**（旧 266 只发 3 对，服务器用
    DEFAULT_SLOTS 垫第 4 对时撞上已有格），`_deploymentIndex` 两角色同槽 →
    其中一个没有图标。这里统一去重/补空位，保证 4 个攻击角色各有独立格。
    """
    try:
        vals = [int(v) for v in (slots or [])]
    except (TypeError, ValueError):
        vals = []
    pairs = []
    seen = set()
    for i in range(0, len(vals) - 1, 2):
        x, y = vals[i], vals[i + 1]
        if 0 <= x < 7 and 0 <= y < 6 and (x, y) not in seen:
            pairs.append((x, y))
            seen.add((x, y))
        if len(pairs) >= 4:
            break
    # 先按默认槽补，再全 42 格扫空位（默认槽本身也必须唯一）。
    preferred = [(DEFAULT_SLOTS[i], DEFAULT_SLOTS[i + 1])
                 for i in range(0, len(DEFAULT_SLOTS), 2)]
    for x, y in preferred + [(x, y) for y in range(6) for x in range(7)]:
        if len(pairs) >= 4:
            break
        if (x, y) not in seen:
            pairs.append((x, y))
            seen.add((x, y))
    out = []
    for x, y in pairs[:4]:
        out.extend([x, y])
    return out


def deploy_slots(conn):
    slots = conn.state.get("deploy_slots")
    if not slots:
        return list(DEFAULT_SLOTS)
    vals = _normalize_deployment_slots(slots)
    return vals if len(vals) >= 8 else list(DEFAULT_SLOTS)


def save_deployment(conn, slots):
    """客户端 Deploy(266) 发来的槽位表 -> conn.state。

    2026-10-17 修：不再要求 >=8（<4 人的队伍只发 2×人数 个 int，旧校验直接
    拒绝 → 保存被回弹"摆位弹回去"）；只要偶数组（x,y 对）就收，输出时
    deploy_slots() 负责垫齐。
    2026-11-01：统一去重并补到 4 个唯一格位（否则第 4 人没有图标 → 保存
    转圈，见 _normalize_deployment_slots）。"""
    try:
        vals = [int(v) for v in slots]
    except (TypeError, ValueError):
        return False
    if len(vals) < 2 or len(vals) % 2:
        return False
    norm = _normalize_deployment_slots(vals)
    if len(norm) < 8:
        return False
    conn.state["deploy_slots"] = norm
    return True


def uid_of(rid):
    d = role_def(rid)
    return d.get("uid") if d else None


# ---------------------------------------------------------------------------
# 角色複製体（2026-10-12 晚：指名召集"要請×N"实机修）
#
# 实机证据：用户要請×33 消耗了 33 份材料，但只拿到 1 只角色——我们原来
# `grant_role` 按"已拥有就跳过"处理，複製体全被吞了。
# 客户端模型实锤（反编译 PlayerRole L339529）：RolePool 是
# **Dictionary<int pid, RoleData>**，pid 是**角色实例 id**（GetRolePid(uid)/
# GetRoleClone(pid)/GetTeamStartersPid），uid 是实例字符串——同一角色
# 可以有多份实例（原版みっしぃ养殖的模型：候选人要請 ×N → N 只训练素材）。
#
# 本服方案（2026-10-27 起每个实例从创建起就是独立 UID）：
#   本体    pid = rid，uid = "role-local-<rid>"（可在 role_uid_override
#           里覆写成别的字符串——**覚醒变身保留旧 uid**；**抽卡首次获得**
#           也覆写成 "role-local-<rid>#<serial>"，见 handlers._grant_rolled_roles）
#   複製体  pid = 1_000_000_000 + 全局序号（每份 payload 内唯一即可——
#           消费/发放都走 513 全量替换重建，不需要跨 payload 稳定）
#          uid = "role-local-<rid>#<serial>"（serial 单调递增持久化；
#          也允许任意字符串 uid——覚醒时旧形态作为複製体并进来的场景）
#   本体被单独解雇但複製体还在 → role_base_gone，不再生成本体行；
#   解雇不再把複製体"晋升"回本体，避免同一个本体 UID 反复被解雇。
# 等级**按实例 uid 记账**（role_lv 的键 = uid；2026-10-12 深夜7 用户：
# "重复的リィシャ应该算单独的个体，不能我升级一个其他全部升级"——
# 原来按 rid 共享，练本体=练全部複製体，已改成 per-uid；
# 老档 rid 键在 rewards.role_level 里做读取回退、写入时迁移）。
#
# **覚醒变身保留 uid（2026-10-12 深夜实机修卡死）**：客户端覚醒成功后
# 用 `_oldBaseRole.uid` 回查新形态（PanelAdvancing.OnFxPlayingFinished →
# GetRole(_oldBaseRole.uid) → panel_craftupgrade/SetUpgradedBaseRole；
# 实机 output_log：`GetRole: role role-local-62105 counld not be found`
# → NRE → 面板卡死）。原版语义：变身的"人"没变，uid 保持，只换 id。
# 所以 _transform_role 把旧 uid 记进 role_uid_override[新rid]。
# ---------------------------------------------------------------------------

_DUPE_PID_BASE = 1000000000


def role_dupes(conn):
    """{str(rid): [複製体 uid, ...]}。"""
    return conn.state.setdefault("role_dupes", {})


def mark_orbment_dirty(conn):
    """标记导力器同步载荷需要重发（角色实例新增/删除/变身）。

    2026-11-01 用户实报：切换角色后导力器仍显示上一个角色。根因是
    PlayerOrbment 只在登录 cmd256 同步；登录后抽到/邮件领到的新实例
    （role-local-<rid>#N）没有 Orbment 条目 → 客户端 HasOrbment(uid)=false，
    SubPanelOrbmentQuartzs.Role setter 不更新 _dashboard，保留旧角色面板。
    角色变化时置脏，下一次 h_role 257 全量角色同步后补发 512 导力器同步。
    """
    conn.state["_orbment_dirty"] = True


def role_uid_override(conn):
    """{str(rid): uid} —— 本体 uid 覆写表。

    - 覚醒变身保留旧 uid（62105→62106 时新 rid 仍用旧 uid）；
    - 2026-10-27 起，**抽卡首次获得的角色**也用它给本体分配一个独立
      `role-local-<rid>#<serial>`（见 handlers._grant_rolled_roles）。
    """
    return conn.state.setdefault("role_uid_override", {})


def role_base_gone(conn):
    """已经单独解雇掉本体的 rid 列表（複製体还在）。

    2026-10-27 用户要求每个角色实例从创建起就是独立 UID：解雇本体时
    不再"晋升"一只複製体占回本体位置，而是把本体 UID 从角色表移除，
    剩下的複製体各自保留自己的 UID。`roles_owned` 仍表示"账号还拥有
    这个角色"（只要还有一个实例），本列表只负责告诉 role_instances
    不要再生成本体那一行。
    """
    return conn.state.setdefault("role_base_gone", [])


def _base_uid_raw(conn, rid):
    """本体的账本 uid（不含 base_gone 的複製体回退）。"""
    rid = int(rid)
    return (role_uid_override(conn).get(str(rid))
            or "role-local-%s" % rid)


def team_selected_uid(conn, rid):
    """编成里为该 rid 选中的**实例 uid**（没选/已失效返回 ""）。

    2026-11-01：EditTeam(258) 保留玩家选中的複製体实例（例如选择
    `role-local-2405#100` Lv30，而不是本体 `#51` Lv1）。
    `deploy_uids`/`team_sub_uids` 与 `deploy`/`team_sub` 按同一顺序
    保存 uid；这里只认可仍存在的实例（本体未解雇 / 在 role_dupes 里），
    失效时回退空串，让调用方用本体 uid。
    """
    rid = int(rid)
    base = _base_uid_raw(conn, rid)
    base_ok = str(rid) not in {str(x) for x in role_base_gone(conn)}
    dupes = role_dupes(conn).get(str(rid)) or []
    for key in ("deploy_uids", "team_sub_uids"):
        for u in (conn.state.get(key) or []):
            u = str(u or "")
            if not u:
                continue
            if u == base:
                if base_ok:
                    return u
            elif u in dupes:
                return u
    return ""


def base_uid_of(conn, rid):
    """角色当前的代表实例 uid（含覆写；本体被解雇后回退到複製体）。

    2026-11-01：**编成中选中的副本优先**——玩家把 Lv30 的レン #100
    编进队伍后，战斗属性/等级/状态池都必须按 #100 算；否则客户端显示
    Lv30、服务器按本体 #51 Lv1 结算。没选中副本时行为与旧版一致。

    训练/战斗/导力器/竞技场等只需要一个代表 uid 的系统用它。判断
    "本体是否还存在"请用 role_instances / role_base_gone，不要拿本函数
    的返回值当身份。
    """
    rid = int(rid)
    sel = team_selected_uid(conn, rid)
    if sel:
        return sel
    if str(rid) in [str(x) for x in role_base_gone(conn)]:
        dupes = role_dupes(conn).get(str(rid)) or []
        if dupes:
            return str(dupes[0])
    return _base_uid_raw(conn, rid)


# 计算器「发送测试阵容」角色默认装备的核心回路：92016 大无敌核心回路
# （2026-10-25 用户第 3 条）。石英本体进背包，master_iid/master_sid 记账
# 与 272 手动装备完全同构，所以面板/战斗/核心回路演出都会生效。
TEST_MASTER_QUARTZ = 92016


def equip_test_master_quartz(conn, rid, item_id=None):
    """给测试阵容角色默认装备大无敌核心回路（92016）。返回 (itemId, slot)。

    每个角色占**各自的一份**石英实例（不同 master_sid）：客户端
    Orbment 用 master_quartz_sid 反查背包记录，多个角色共用同一 slot
    会被背包查找当成同一条，装上/卸下互相打架。
    已有其他核心回路时直接覆盖（测试阵容以计算器配置为准，旧的那份
    留在背包里不丢）。
    """
    item_id = int(TEST_MASTER_QUARTZ if item_id is None else item_id)
    try:
        import items as IT
        uid = base_uid_of(conn, int(rid))
        orb = conn.state.setdefault("orbments", {})
        mine = orb.setdefault(uid, {})
        used = set()
        for _u, _m in orb.items():
            if str(_u) == str(uid):
                continue
            try:
                _s = int((_m or {}).get("master_sid") or 0)
            except (TypeError, ValueError):
                continue
            if _s:
                used.add(_s)
        # 2026-10-31 PR #23 复审：只能选 **a == 1** 的独立实例。
        # 旧实现取 `a > 0`，会把 a>1 的堆叠标成 master_sid，制造
        # “已装备回路 amount>1”的坏状态；没有独立实例时拆 1 个或新建一条。
        sid = 0
        for _k, rec in IT._recs(conn, item_id):
            try:
                _s = int(rec.get("slot") or 0)
            except (TypeError, ValueError):
                continue
            if (_s and _s not in used
                    and int(rec.get("a") or 0) == 1):
                sid = _s
                break
        if not sid:
            # 从 a>1 的堆叠拆 1 个到新槽（背包/仓库的 loc 原样保留）。
            for _k, rec in IT._recs(conn, item_id):
                try:
                    _s = int(rec.get("slot") or 0)
                except (TypeError, ValueError):
                    continue
                if not _s or _s in used or int(rec.get("a") or 0) <= 1:
                    continue
                _ns = IT._next_slot(conn)
                _st = IT._store(conn)
                _new = {"a": 1, "slot": _ns,
                        "bp": int(rec.get("bp") or IT._TYPE_QUARTZ),
                        "loc": int(rec.get("loc") or IT._CBT_STORAGE_N)}
                _key = str(item_id)
                if _key in _st:
                    _key = "%s@%s" % (item_id, _ns)
                _st[_key] = _new
                rec["a"] = int(rec.get("a") or 0) - 1
                IT._persist(conn)
                IT._push_change_multi(
                    conn, [(item_id, rec), (item_id, _new)])
                sid = _ns
                break
        if not sid:
            # 没有任何记录：直接建一条 a=1 的独立实例，避免 IT.grant
            # 在 class 7 分支里把数量并到已有未装备记录上。
            _ns = IT._next_slot(conn)
            _st = IT._store(conn)
            _new = {"a": 1, "slot": _ns, "bp": IT._TYPE_QUARTZ,
                    "loc": IT._CBT_STORAGE_N}
            _key = str(item_id)
            if _key in _st:
                _key = "%s@%s" % (item_id, _ns)
            _st[_key] = _new
            IT._persist(conn)
            IT._push_change_multi(conn, [(item_id, _new)])
            sid = _ns
        if not sid:
            return 0, 0
        mine["master_iid"] = item_id
        mine["master_sid"] = int(sid)
        return item_id, int(sid)
    except Exception:
        return 0, 0


def _role_dupe_serial(conn):
    """取下一个複製体 serial（单调递增、持久化，uid 永不重用）。"""
    n = int(conn.state.get("role_dupe_serial") or 0) + 1
    conn.state["role_dupe_serial"] = n
    return n


def new_instance_uid(conn, rid):
    """生成新的独立实例 uid（`role-local-<rid>#<serial>`，serial 单调递增）。"""
    return "role-local-%s#%s" % (int(rid), _role_dupe_serial(conn))


def heal_role_ownership(conn):
    """自愈：`role_dupes` 里还挂着实例、但 `roles_owned` 丢了该 rid。

    2026-11-01 究极觉醒（special_next == 自己）在旧 `_transform_role` 里
    先 `owned.remove(old_rid)`、又因 `already=True` 没有加回 → 角色的全部
    实例还在 role_dupes，但 role_instances 不再生成它，客户端 RolePool
    里实例消失（`GetRole: role-local-... could not be found`）。
    同时给每个 role_dupes 列表去重（同 uid 被重复并进去过）。
    返回 (补回的 rid 列表, 去掉的重复 uid 数)。
    """
    owned = roles_owned(conn)
    added = []
    dedup = 0
    for rid_s, lst in list(role_dupes(conn).items()):
        try:
            rid = int(rid_s)
        except (TypeError, ValueError):
            continue
        if lst and rid not in owned:
            owned.append(rid)
            added.append(rid)
        seen = set()
        out = []
        for u in (lst or []):
            u = str(u)
            if u in seen:
                dedup += 1
                continue
            seen.add(u)
            out.append(u)
        if len(out) != len(lst or []):
            role_dupes(conn)[rid_s] = out
    if added or dedup:
        mark_orbment_dirty(conn)
    return added, dedup


def role_instances(conn):
    """[ (pid, uid, rid), ... ] —— 本体在前，複製体按加入顺序。

    本体被单独解雇（role_base_gone）但複製体还在时，**不再生成本体行**；
    剩下的複製体保持各自 uid。这样每个实例从创建起就是独立的，解雇哪只
    就只消失哪只，不会出现"同一个 uid 解雇多次"。
    """
    out = []
    n = 0
    gone = {str(x) for x in role_base_gone(conn)}
    for rid in roles_owned(conn):
        rid = int(rid)
        if str(rid) not in gone:
            out.append((rid, _base_uid_raw(conn, rid), rid))
        for u in (role_dupes(conn).get(str(rid)) or []):
            out.append((_DUPE_PID_BASE + n, str(u), rid))
            n += 1
    return out


def add_role_dupe(conn, rid, count=1, uid=None):
    """给已有角色追加 count 个複製体，返回新 uid 列表。

    uid 给了就整个列表共用那一个字符串（叫一次只加一个的场景：覚醒时
    旧形态并进已有新形态——uid 用旧形态的 uid）。
    """
    rid = int(rid)
    # 2026-11-01 严格栏位：複製体也占栏位；超出部分直接不生成。
    left = role_slots_left(conn)
    count = min(max(0, int(count)), left)
    if count <= 0:
        return []
    lst = role_dupes(conn).setdefault(str(rid), [])
    added = []
    for _ in range(max(0, int(count))):
        u = str(uid) if uid else new_instance_uid(conn, rid)
        lst.append(u)
        added.append(u)
    if added:
        mark_orbment_dirty(conn)
    return added


def _drop_instance_ledgers(conn, uid):
    """清掉某个实例 uid 的等级/潜在力/锁定残留。

    ⚠️ **不要在这里删 orbments**：h_role 265 解雇流程在
    consume_role_instance 之后还要 `orbments.pop(u)`，把装备中的石英
    push_bag_mirror 还回背包展示。这里先删会让那段拿不到记录 → 石英
    装备镜像残留（2026-10-27 复核）。training/覚醒消耗留下的 orbments
    旧账由 grant_role 重新获得时按 uid 清理。
    """
    uid = str(uid)
    for key in ("role_lv", "role_attr_bonus"):
        d = conn.state.get(key)
        if isinstance(d, dict):
            d.pop(uid, None)
    locks = conn.state.get("role_locked")
    if isinstance(locks, list):
        while uid in locks:
            locks.remove(uid)
    # 编成里选中的实例被消耗/删掉 → 两个 uid 队伍账也要清，避免
    # team_order_json 继续指向已不存在的副本。
    for key in ("deploy_uids", "team_sub_uids"):
        lst = conn.state.get(key)
        if isinstance(lst, list):
            while uid in lst:
                lst.remove(uid)


def _remove_role_entirely(conn, rid):
    """角色最后一个实例也没了：从账号/队伍/实例账本里移除。"""
    rid = int(rid)
    mark_orbment_dirty(conn)
    owned = roles_owned(conn)
    while rid in owned:
        owned.remove(rid)
    for key in ("deploy", "team_sub"):
        lst = conn.state.get(key) or []
        while rid in lst:
            lst.remove(rid)
    # 该角色的所有实例 uid 从编成队伍账里清掉（含本体覆写与複製体）。
    gone_uids = {str(_base_uid_raw(conn, rid))}
    gone_uids.update(str(x) for x in (role_dupes(conn).get(str(rid)) or []))
    for key in ("deploy_uids", "team_sub_uids"):
        lst = conn.state.get(key)
        if isinstance(lst, list):
            lst[:] = [u for u in lst if str(u) not in gone_uids]
    role_dupes(conn).pop(str(rid), None)
    role_uid_override(conn).pop(str(rid), None)
    bg = conn.state.get("role_base_gone")
    if isinstance(bg, list):
        while str(rid) in bg:
            bg.remove(str(rid))


def consume_role_instance(conn, rid, uid):
    """消耗一个实例（训练/覚醒素材/解雇），**只删指定的那只**。

    2026-10-27 用户要求：所有实例从创建起独立 UID，解雇本体时不再把
    第一只複製体"晋升"成本体（旧行为会让本体 UID 反复出现在解雇记录里）。
    本体被删但複製体还在 → 记 role_base_gone，角色仍归账号所有。
    返回 True 表示消耗成功。
    """
    rid = int(rid)
    uid = str(uid or "")
    dupes = role_dupes(conn).get(str(rid)) or []
    if uid and uid in dupes:
        dupes.remove(uid)
        _drop_instance_ledgers(conn, uid)
        mark_orbment_dirty(conn)
        if not dupes and str(rid) in [str(x) for x in role_base_gone(conn)]:
            _remove_role_entirely(conn, rid)
        return True
    raw_base = _base_uid_raw(conn, rid)
    if not uid or uid != raw_base:
        return False
    if str(rid) in [str(x) for x in role_base_gone(conn)]:
        return False                     # 本体已经被删过
    _drop_instance_ledgers(conn, raw_base)
    mark_orbment_dirty(conn)
    if dupes:
        # 不晋升：本体 UID 直接消失，剩下的複製体各自保留自己的 UID。
        role_base_gone(conn).append(str(rid))
        return True
    _remove_role_entirely(conn, rid)
    return True


def uid_index(conn):
    """{uid: (rid, is_dupe)} —— 实例反查（训练/队伍解析用）。

    is_dupe 用"是否为本体那一行"判断，而不是看 uid 里有没有 `#`：抽卡
    首只从 2026-10-27 起也是 `#<serial>` 的独立 UID，但它仍是本体行，
    编成锁定/在队保护要与本体一致。
    """
    out = {}
    gone = {str(x) for x in role_base_gone(conn)}
    for _pid, uid, rid in role_instances(conn):
        is_base = (str(rid) not in gone
                   and str(uid) == _base_uid_raw(conn, rid))
        out[uid] = (rid, not is_base)
    return out


def uid_to_role(conn):
    """uid -> role id 反查（EditTeam 保存解析用）。"""
    return {u: rid for u, (rid, _d) in uid_index(conn).items()}


def save_team_order(conn, raw):
    """保存客户端 EditTeam(258) 发来的队伍 JSON -> conn.state。

    客户端发的就是 `[[先发uid...4],[替补uid...4]]`（Team.SetTeamOrder 里
    JsonConvert.SerializeObject(_teamOrder)），这里把 uid 映射回 role id
    写入 deploy / team_sub。空/坏 JSON/全空队伍一律拒绝（返回 False，保持
    旧顺序）——但调用方**仍必须回 514**，否则客户端
    RoleRpcClickFlag.EditTeam 永不复位（保存按钮永久转圈 + 点不动）。
    """
    try:
        obj = json.loads(raw)
        starters = list(obj[0]) if obj and obj[0] else []
        subs = list(obj[1]) if len(obj) > 1 and obj[1] else []
    except (ValueError, TypeError, IndexError):
        return False
    m = uid_to_role(conn)
    # 2026-11-01：保留**实例 uid**（複製体各记各的）。deploy/team_sub
    # 继续存 role id 给战斗/旧逻辑用；deploy_uids/team_sub_uids 与它们
    # 同序，供 team_order_json / base_uid_of 还原玩家真正选中的副本。
    deploy_uids = [str(u) for u in starters if u in m]
    deploy = [int(m[u]) for u in deploy_uids]
    if not deploy:
        return False
    sub_uids = [str(u) for u in subs if u in m]
    conn.state["deploy"] = deploy
    conn.state["team_sub"] = [int(m[u]) for u in sub_uids]
    conn.state["deploy_uids"] = deploy_uids
    conn.state["team_sub_uids"] = sub_uids
    return True


def helper_payload(conn):
    """进本回包 SectionFloorInfo "5" 的支援 RoleData JSON（无支援 = "[]"）。

    客户端 EnterDungeonHandler.CreateRoleData -> PlayerRole.AddSupporter 会
    把这里的 RoleData **追加进先发队末尾**（<4 人时）——这就是"支援参战"
    的服务器侧通道（客户端 SectionFloorInfoConverter.ParseHelper：
    "[]" -> null = 无支援，否则反序列化成 RoleData）。

    字段形状直接沿用 ROLE_DEFS（同 role sync 的载荷）——它在客户端走同一个
    OnDeserialized -> ConstructRole 路径（属性从设计表重建），实测可用。
    额外补：唯一 uid（战斗单位靠 uid 区分）、is_supporter、crafts（战技表）。
    """
    rid = conn.state.get("helper_rid")
    if not rid:
        return "[]"
    uid = conn.state.get("helper_uid") or "x"
    # 在线版：用对方的真实存档构造（等级/装备/回路/战技）；离线机器人走旧模板。
    base = None
    try:
        import helpers as HP
        if not str(uid).startswith("robot"):
            base = HP.build_role_payload(uid, rid)
    except Exception:
        base = None
    if base is None:
        base = dict(ROLE_DEFS.get(int(rid)) or ROLE_DEFS[302])
        base["uid"] = "helper-%s" % uid
        base["is_supporter"] = True
        # 302 的 craftGroup = 301（CRAFT_GROUPS 的键）。
        base["crafts"] = list(CRAFT_GROUPS.get(301, []))
        base["avatar"] = {}
    else:
        base["uid"] = "helper-%s" % uid
        base["is_supporter"] = True
        base["avatar"] = {}
    return json.dumps(base, separators=(",", ":"))


# ---------------------------------------------------------------------------
# 队伍顺序（给 role sync 的第二个字符串）
# ---------------------------------------------------------------------------

TEAM_SIZE = 4        # Team 内部是定长 4 的 string[]，多出来的补 null


def team_order_json(conn=None):
    """`[[先发 uid...], [替补 uid...]]`（固定长度 4，尾部补 null）。

    空串会被客户端跳过（_teamOrder 全 null → 我方队伍为空），所以必须发。
    先发来自 deploy、替补来自 team_sub（EditTeam 保存时写入）——两者都经
    role_def 反查 uid（抽卡角色不在手搓 ROLE_DEFS 里，不能直接查 ROLE_DEFS）。
    """
    def pad(uids):
        return (list(uids) + [None] * TEAM_SIZE)[:TEAM_SIZE]

    if conn is not None:
        # 2026-11-01 用户第 7 条（同角色两实例 Lv80/Lv64，换上 80 保存后变回
        # 64）：**按槽位回发保存时选中的实例 uid**。旧实现逐 rid 调
        # base_uid_of ——同一 rid 的两个实例同时在场（先发+替补各一只）时，
        # 两个槽都会回成同一个 uid（team_selected_uid 扫到哪个算哪个），
        # 客户端按 uid 取 RoleData 就显示成另一只的等级。
        # deploy_uids/team_sub_uids 与 deploy/team_sub 同序；仍验证该 uid
        # 属于这个 rid（老档没有 uids / 覚醒改 id 时回退 base_uid_of）。
        try:
            _uid_map = uid_index(conn)
        except Exception:
            _uid_map = {}

        def _slot_uids(rids, uids):
            out = []
            for _i, _rid in enumerate(rids):
                _rid = int(_rid)
                _u = str(uids[_i]) if _i < len(uids) and uids[_i] else ""
                if _u and (_uid_map.get(_u) or (None,))[0] == _rid:
                    out.append(_u)
                else:
                    out.append(base_uid_of(conn, _rid))
            return out

        starters = _slot_uids(deploy_ids(conn),
                              conn.state.get("deploy_uids") or [])
        subs = _slot_uids(list(conn.state.get("team_sub") or []),
                          conn.state.get("team_sub_uids") or [])
    else:
        starters = [ROLE_DEFS[rid]["uid"] for rid in STARTER_ROLE_IDS]
        subs = []
    starters = [u for u in starters if u]
    subs = [u for u in subs if u]
    return json.dumps([pad(starters), pad(subs)], separators=(",", ":"))


# 兼容旧代码的常量（battle.py 等直接 import 过这些名字）
TEAM_STARTER_UIDS = [ROLE_DEFS[rid]["uid"] for rid in STARTER_ROLE_IDS]
TEAM_STARTER_ROLE_IDS = list(STARTER_ROLE_IDS)
TEAM_SUBSTITUE_UIDS = []
TEAM_SUBSTITUE_ROLE_IDS = []
