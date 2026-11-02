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


def orbment_slot_ranks(rid, conn=None):
    """角色各槽当前 rank：{槽(1基,int): rank}。设计默认 + conn.state 覆盖。

    conn.state["orbments"]["role-local-<rid>"]["ranks"] 是 288/289
    （开封/强化）的账本，键是 str(槽号)。

    ⚠️ 读时钳制到 orbment_max_rank：旧版 289 不封顶，state 里可能存着
    越界 rank——客户端 GetSlotEp 会按 rank 索引 _slotEpsOnUpgrade[slot]
    → IndexOutOfRange → 角色构造（SetRoleFormula）直接崩。"""
    oid = orbment_id_of(rid)
    ranks = {}
    for k, v in (orbment_row(oid).get("ranks") or {}).items():
        ranks[int(k)] = int(v)
    if conn is not None:
        uid = base_uid_of(conn, rid)    # 含覚醒变身 uid 覆写
        mine = (conn.state.get("orbments") or {}).get(uid) or {}
        for k, v in (mine.get("ranks") or {}).items():
            ranks[int(k)] = int(v)
    if oid:
        for s in list(ranks.keys()):
            mx = orbment_max_rank(oid, s)
            if ranks[s] > mx:
                ranks[s] = mx
    return ranks


def orbment_array(rid, conn=None):
    """role sync 的 "orbment" 数组：[0, 槽1rank, ..., 槽6rank]。

    ⚠️ 必须真实反映槽等级！客户端 RoleData.SetRoleFormula：
        num += OrbmentUtil.GetSlotEp(row.Orbment, i, orbment[i])  (i=1..6)
        MaxEp += num
    全 0 时角色 MAX EP 永远拿不到回路加成（"开封/强化加的 EP 没加到
    人物身上"的根因——2026-10-11 修复）。"""
    r = orbment_slot_ranks(rid, conn)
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
        # ⚠️ uid = base_uid_of（含覚醒变身覆写；272/273 也用这个 uid 记账）。
        # 2026-10-12 深夜：payload 输出的 uid 同样要覆写——覚醒后客户端用旧
        # uid 回查新形态（见 role_uid_override 注释），发默认 uid 会查不到。
        out["uid"] = base_uid_of(conn, rid)
        m = ((conn.state.get("orbments") or {})
             .get(base_uid_of(conn, rid))) or {}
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
                out["equipment_item"] = eij
    out["orbment"] = orbment_array(rid, conn)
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
    return out


def roles_owned(conn):
    """当前账号拥有的角色 id（初始 [201]，quest101 后 +302）。"""
    return conn.state.setdefault("roles_owned", list(STARTER_ROLE_IDS))


def grant_role(conn, role_id, join_team=False):
    """角色入账。join_team=True（剧情奖励，如 quest101 的クロエ）时同时编入出战队伍。

    ⚠️ 2026-10-10 修的坑：旧代码在 "deploy" 已存在时走到 `return False`，
    奖励层（design.exec_trigger）把它当"没入账" → **不推 role sync** →
    客户端永远看不到新角色（用户实测：quest101 完成、クロエ没入队）。
    另外 deploy 已存在时即使入账也不会自动编队——剧情入队角色应带上
    （原版：101 后男女主同队；TEAM_SIZE 满员则不塞）。
    """
    owned = roles_owned(conn)
    if role_id in owned:
        return False
    # 罕见：覚醒变身的旧形态占着这个默认 uid（role_uid_override）时，
    # 真身（原形态）回来了 → 旧形态让位（改回它自己的默认 uid）
    ov = role_uid_override(conn)
    mine = "role-local-%s" % role_id
    for k in [k for k, v in ov.items() if v == mine]:
        ov.pop(k, None)
    # 新获得的本体角色必须从干净状态开始。role_lv / role_attr_bonus /
    # orbments / equip_items 都是按实例 uid 记账，角色被消耗/解雇/回档后
    # 这些键可能残留；不清理的话再次获得会继承上次的等级、潜在力、装备
    # 和 M 石英（2026-10-22 用户实报：抽到 62105 显示 Lv30 / 潜在力+8 /
    # 战技列表带旧 M 效果）。
    # ⚠️ craft_swap 是**按 craftGroup 共享**的（客户端
    # PlayerRole.GetCraft(role.CraftGroup) 以组为键，6601 的所有莉夏
    # 共用）——原版模型，不要在这里清。
    for key in ("role_lv", "role_attr_bonus", "orbments", "equip_items"):
        d = conn.state.get(key)
        if isinstance(d, dict):
            d.pop(mine, None)
    for key in ("equip_lv", "equip_ovr"):
        d = conn.state.get(key)
        if isinstance(d, dict):
            d.pop(str(role_id), None)
            d.pop(role_id, None)
    dupes = conn.state.get("role_dupes")
    if isinstance(dupes, dict):
        dupes.pop(str(role_id), None)
    locks = conn.state.get("role_locked")
    if isinstance(locks, list) and mine in locks:
        locks.remove(mine)
    ov.pop(str(role_id), None)
    owned.append(role_id)
    # 旧队伍/替补列表里如果还残留这个 rid，先移除；剧情入队由 join_team
    # 在下面重新加入。否则新抽到的角色会直接占用旧队伍位置。
    for key in ("deploy", "team_sub"):
        lst = conn.state.get(key)
        if isinstance(lst, list):
            while role_id in lst:
                lst.remove(role_id)
    if join_team:
        dep = conn.state.get("deploy")
        if dep is not None and len(dep) < TEAM_SIZE and role_id not in dep:
            dep.append(role_id)
    # ⚠️ 2026-10-10 深夜修：新角色必须**立刻补推等级实体**。客户端 PlayerLevel
    # 缺 role-local-<id> 时，训练面板/角色详情点该角色直接抛 LevelException
    # （实机复现：报告前重放中鉴定拿到米西(67) 后点训练面板 → 异常打在
    # UICamera 点击管线里 → 之后的引导层失去响应）。此前只在登录/训练结算
    # 时会推 S_LEVEL，中途入队的角色要等下次登录才补上。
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
    """出战队伍（role id 列表）。默认 = owned（按入队顺序）。"""
    return conn.state.get("deploy") or list(roles_owned(conn))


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
DEFAULT_SLOTS = [0, 0, 1, 0, 2, 0, 3, 0]   # 先发 i 站第一行第 i 格


def deploy_slots(conn):
    slots = conn.state.get("deploy_slots")
    if not slots or len(slots) % 2:
        return list(DEFAULT_SLOTS)
    vals = [int(v) for v in slots]
    # 2026-10-17：队伍不足 4 人时客户端只为"有人的槽"发对（4/6 个 int），
    # 但 513/522 载荷必须 >=8（EditDeployment.GetRoleDeploymentIndex 直读
    # i*2 下标）——尾部用默认槽垫齐，避免面板 OnEnable 越界。
    if len(vals) < 8:
        vals = vals + list(DEFAULT_SLOTS[len(vals):8])
    return vals


def save_deployment(conn, slots):
    """客户端 Deploy(266) 发来的槽位表 -> conn.state。

    2026-10-17 修：不再要求 >=8（<4 人的队伍只发 2×人数 个 int，旧校验直接
    拒绝 → 保存被回弹"摆位弹回去"）；只要偶数组（x,y 对）就收，输出时
    deploy_slots() 负责垫齐。"""
    try:
        vals = [int(v) for v in slots]
    except (TypeError, ValueError):
        return False
    if len(vals) < 2 or len(vals) % 2:
        return False
    conn.state["deploy_slots"] = vals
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
# 本服方案：
#   本体    pid = rid，uid = "role-local-<rid>"（可在 role_uid_override
#           里覆写成别的字符串——**覚醒变身保留旧 uid**，见下）
#   複製体  pid = 1_000_000_000 + 全局序号（每份 payload 内唯一即可——
#           消费/发放都走 513 全量替换重建，不需要跨 payload 稳定）
#          uid = "role-local-<rid>#<serial>"（serial 单调递增持久化；
#          也允许任意字符串 uid——覚醒时旧形态作为複製体并进来的场景）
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


def role_uid_override(conn):
    """{str(rid): uid} —— 本体 uid 覆写表（覚醒变身保留旧 uid 用）。"""
    return conn.state.setdefault("role_uid_override", {})


def base_uid_of(conn, rid):
    """角色本体的实例 uid（含覆写）。"""
    rid = int(rid)
    return (role_uid_override(conn).get(str(rid))
            or "role-local-%s" % rid)


def _role_dupe_serial(conn):
    """取下一个複製体 serial（单调递增、持久化，uid 永不重用）。"""
    n = int(conn.state.get("role_dupe_serial") or 0) + 1
    conn.state["role_dupe_serial"] = n
    return n


def role_instances(conn):
    """[ (pid, uid, rid), ... ] —— 本体在前，複製体按加入顺序。"""
    out = []
    n = 0
    for rid in roles_owned(conn):
        rid = int(rid)
        out.append((rid, base_uid_of(conn, rid), rid))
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
    lst = role_dupes(conn).setdefault(str(rid), [])
    added = []
    for _ in range(max(0, int(count))):
        if uid:
            u = str(uid)
        else:
            u = "role-local-%s#%s" % (rid, _role_dupe_serial(conn))
        lst.append(u)
        added.append(u)
    return added


def consume_role_instance(conn, rid, uid):
    """消耗一个实例（训练/覚醒素材）。複製体直接删；本体删除时若有複製体
    则**晋升**（角色的实体还在，只是少了一份）。

    返回 True 表示消耗成功（rid 仍被拥有或已删光）。
    """
    rid = int(rid)
    dupes = role_dupes(conn).get(str(rid)) or []
    if uid and uid in dupes:
        dupes.remove(uid)
        return True
    if uid != base_uid_of(conn, rid):
        return False
    # 本体：有複製体 → 晋升第一只；没有 → 整角色移除
    if dupes:
        dupes.pop(0)
        return True
    owned = roles_owned(conn)
    if rid in owned:
        owned.remove(rid)
    for key in ("deploy", "team_sub"):
        lst = conn.state.get(key) or []
        if rid in lst:
            lst.remove(rid)
    role_dupes(conn).pop(str(rid), None)
    role_uid_override(conn).pop(str(rid), None)
    return True


def uid_index(conn):
    """{uid: (rid, is_dupe)} —— 实例反查（训练/队伍解析用）。"""
    out = {}
    for _pid, uid, rid in role_instances(conn):
        out[uid] = (rid, "#" in uid)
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
    deploy = [m[u] for u in starters if u in m]
    if not deploy:
        return False
    conn.state["deploy"] = deploy
    conn.state["team_sub"] = [m[u] for u in subs if u in m]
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
    base = dict(ROLE_DEFS.get(int(rid)) or ROLE_DEFS[302])
    base["uid"] = "helper-%s" % conn.state.get("helper_uid", "x")
    base["is_supporter"] = True
    # 302 的 craftGroup = 301（CRAFT_GROUPS 的键）。
    base["crafts"] = list(CRAFT_GROUPS.get(301, []))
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
        # ⚠️ 用 base_uid_of（含覚醒变身 uid 覆写）——uid_of 是纯静态版，
        # 变身过的角色会拼出错误的默认 uid → 队伍栏全空/对不上
        starters = [base_uid_of(conn, r) for r in deploy_ids(conn)]
        subs = [base_uid_of(conn, r)
                for r in (conn.state.get("team_sub") or [])]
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
