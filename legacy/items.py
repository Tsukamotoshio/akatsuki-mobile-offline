"""背包物品（PlayerBackpack）服务器侧：发放 / 全量同步 / 变更推送。

wire（BackpacksData / BackpackItemsData / BackpackItemData 反编译考证）：
    全量：BackpackReq(81) -> BackpackRply(82)
        strings = [BackpacksData json, BackpackInfo json]
        BackpacksData = {"backpack_type": {<type>: {"sid": {<slot>: item}}}}
        item = {"sid": slot, "iid": itemId, "amount": N, "uid": "...", "attr": {...}}
        ⚠️ type 号是**客户端枚举 ClientBackpackType**（不是服务端 BackpackType！）：
        1=Quest 2=DungeonNormal(随身) 3=StorageNormal 4=StorageEquipment
        5=StorageMaterial 6=Remains(未鉴定) 7=Accessory 8=Quartz 9=Soul 16=StarStone。
        客户端 IsDungeonBackpack(cbt) 判的是 `cbt == 2`——2026-10-10 之前我们
        按服务端枚举发 1，物品全落进了"任务物品栏"，所持物里看不到（用户报的
        "购买扣款但没入背包"就是这个）。
    增量：服务器推 BackpackChange(145)，json 同上（只带变化的物品）+ info 串。
        ⚠️ 客户端在首次同步（收到 82）之前会**丢弃** 145 —— 所以权威是打开
        所持物面板时的 81 全量；145 只是让"已经开着背包"的玩家立刻看到变化。

存储：conn.state["items"] = {str(itemId): {"a": amount, "slot": slot, "bp": bp}}；
    slot 单调递增分配 —— 客户端按 slot 归并同一件物品的数量。
    bp = 背包页签（客户端 ClientBackpackType）。
    **2026-10-12 深夜10 模型**（用户："所有道具获得后在仓库；リュック只存放
    探索地获得的；同名回路叠加"）：
      * 普通物品获得 → 倉庫（3/4/5 按类，见 bag_for_item）；**探险中**（in_dungeon）
        的获得 → 2 リュック，通关/撤退/离开时 move_rucksack_to_storage 自动搬回。
      * 石英同名叠一条（a=N；强化时拆一份，见 replace_item）；带 loc（2=リュック
        3=倉庫）决定展示镜像。旧档由 migrate_bags 一次性迁移。
    2026-10-11 修"装备核心回路一直 loading"：客户端 272 的 528 处理用
    GetQuartzByBackpackSlotId(ClientBackpackType.Quartz=8, 背包槽) 反查
    `_eqQuartzList`，而 `_eqQuartzList` 只收 **CbpType==8** 的条目；但导力器
    面板的石英列表（BpNormalQuartzList）和所持物石英页只收 **CbpType 2..5**
    （IsInBackpack 范围）——所以原版数据里石英同时以类型 8（查询源）和
    类型 2（展示镜像）下发。只推 8 → 面板空白；只推 2 → 528 静默 return
    （事件 4 永不发）→ 无限 loading。装备中的石英镜像撤掉（只留 8），
    拔下时重新推类型 2 镜像。
"""
import json

_TYPE_DUNGEON = 2                # DungeonNormal=リュック（只存探索地获得物）
_TYPE_REMAINS = 6
_TYPE_QUARTZ = 8
_TYPE_SOUL = 9                   # 灵魂栏（推薦状等 class 9；指名召集读它）
_CBT_QUEST = 1                   # ClientBackpackType.Quest
_CBT_STORAGE_N = 3               # StorageNormal（倉庫·普通）
_CBT_STORAGE_E = 4               # StorageEquipment（倉庫·装备）
_CBT_STORAGE_M = 5               # StorageMaterial（倉庫·素材）
_CBT_ACCESSORY = 7
_CBT_STARSTONE = 16

# 探索中"进リュック"覆写的目标页签（2026-10-15 扩展）：
# 用户模型"リュック只存放探索地探险时获得的东西"。③⁵² 之后仍有两类副本
# 掉落漏网：采集/开箱的原木・キューブ（class8 → 页 6 未鉴定）与咪西ブローチ
# （饰品 → 页 7）会直接落各自页签 → 探索中"副本背包看不到"。星石（16）同理。
_RUCK_PAGES = (_CBT_STORAGE_N, _CBT_STORAGE_E, _CBT_STORAGE_M,
               _TYPE_REMAINS, _CBT_ACCESSORY, _CBT_STARSTONE)
QUARTZ_CLASSES = (6, 7, 15)      # 普通/大师/强化石英（客户端 IsEqQuartz 分类）


def in_dungeon(conn):
    """是否在探索地/副本内（grant 据此决定リュック or 倉庫）。"""
    try:
        return bool(conn.state.get("dungeon_instance"))
    except Exception:
        return False


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def _store(conn):
    return conn.state.setdefault("items", {})


def _key_iid(key):
    """store 键 -> item id。

    2026-10-12 深夜9：**石英一份一条记录**（design _backpack_stack=1，リュック
    里不堆叠；用户报"多个相同回路强化一个把全部强化了"——原来按 itemId 一条
    记录，强化即全改）。首条键 = str(iid)，多出的 = "<iid>@<slot>"。
    """
    return int(str(key).split("@", 1)[0])


def _recs(conn, item_id):
    """该 itemId 的全部记录 [(key, rec), ...]（普通物品恒一条）。"""
    st = _store(conn)
    out = []
    k0 = str(int(item_id))
    r0 = st.get(k0)
    if r0 is not None:
        out.append((k0, r0))
    pre = k0 + "@"
    for k in sorted(st.keys()):
        if isinstance(k, str) and k.startswith(pre):
            out.append((k, st[k]))
    return out


def _rec_by_slot(conn, slot):
    """按背包槽定位记录 (key, rec)——石英实例的唯一标识（272/273/274 全用槽）。"""
    try:
        slot = int(slot)
    except (TypeError, ValueError):
        return None, None
    for k, r in (_store(conn) or {}).items():
        try:
            if int(r.get("slot") or 0) == slot:
                return k, r
        except (TypeError, ValueError):
            continue
    return None, None


def _bp_of(rec):
    return int(rec.get("bp") or _TYPE_DUNGEON)


def bag_for_item(item_id):
    """按 item 表 _class 决定物品**获得时**进哪个背包页签（ClientBackpackType）。

    2026-10-12 深夜10（用户："所有道具在获得后就在仓库中，リュック中只存放
    探索地探险时获得的东西"）：普通获得 → **倉庫**按类细分——
      12/13/14（武器/防具/鞋）、5（装备）、**4（饰品）** → 4 StorageEquipment
      3（素材）                      → 5 StorageMaterial
      1（任务道具）                  → 1 Quest
      其余（0/2/10/11…）             → 3 StorageNormal
    石英 6/7/15 → 8；未鉴定容器 8 → 6；灵魂 9 → 9；星石 16 → 16。
    **リュック(2)** 只由"探险中"的 grant 覆写进来（见 in_dungeon 判定），
    通关/撤退/离开副本时由 move_rucksack_to_storage 自动搬回倉庫。

    ⚠️ 2026-10-16（用户："饰品获得以后消失了"）：**饰品（class 4）不再放
    cbt 7**——客户端背包 UI 只渲染 _storageList（3/4/5）与少数专用页（未鉴定
    6 等），**_eqAccessoryList(7) 没有任何展示入口**（全函数扫描：只有增删/
    排序维护，无 UI 读取）→ 放 7 的饰品在背包里完全看不到。原版语义：
    饰品平时就在倉庫·装备（4）里展示，穿上后按 equipment_item 显示在角色上。
    旧档里 bp=7 的记录由 migrate_bags ② 自动改回 4。
    """
    try:
        import design
        row = design.table("item").get(str(int(item_id))) or {}
        cls = int(row.get("_class") or 0)
        if cls == 8:
            return _TYPE_REMAINS
        if cls in QUARTZ_CLASSES:
            return _TYPE_QUARTZ
        if cls == 9:
            return _TYPE_SOUL
        if cls == _CBT_STARSTONE:
            return _CBT_STARSTONE
        if cls in (12, 13, 14, 5, 4):
            return _CBT_STORAGE_E
        if cls == 3:
            return _CBT_STORAGE_M
        if cls == 1:
            return _CBT_QUEST
    except Exception:
        pass
    return _CBT_STORAGE_N


# 「每件独立一格」的装备类（用户："装备的堆叠方式应该是每件装备单独一格，
# 即使是同名"——武器/防具/鞋/饰品有强化值/属性等实例差异，不能按 id 合并）。
_UNSTACK_CLASSES = (12, 13, 14, 4)


def item_class(item_id):
    try:
        import design
        row = design.table("item").get(str(int(item_id))) or {}
        return int(row.get("_class") or 0)
    except Exception:
        return 0


def is_unstack(item_id):
    """装备类（不堆叠，每件独立记录/槽）。"""
    return item_class(item_id) in _UNSTACK_CLASSES


def is_starstone(item_id):
    """星石（class 16）：每颗独立实例（uid/等级/镶嵌状态都不同）。"""
    return item_class(item_id) == _CBT_STARSTONE


def _equipped_sids(conn):
    """已插到导力器（装备中）的**背包槽**集合。

    2026-10-12 深夜9：按槽识别（同一石英多份时按 id 无法区分哪份装着；
    导力器账 272 起就记 master_sid/slots）。类型 2/3 的展示副本只给
    **未装备**的石英——装备中只留类型 8（528/529 按槽反查），否则导力器
    面板里已装备的还会留在背包栏（重影）。
    """
    out = set()
    for m in (conn.state.get("orbments") or {}).values():
        if not isinstance(m, dict):
            continue
        try:
            v = int(m.get("master_sid") or 0)
            if v:
                out.add(v)
        except Exception:
            pass
        for v in (m.get("slots") or {}).values():
            try:
                if v:
                    out.add(int(v))
            except Exception:
                pass
    return out


def push_types(conn, iid, rec):
    """这条记录要出现在哪些背包类型（客户端 ClientBackpackType）。

    石英：类型 8 恒在（528/529 GetQuartzByBackpackSlotId / 装备确认查它）
          + 未装备时加"所在处"副本：**loc**（默认 2=リュック；转移进仓库=3
          StorageNormal——装备选择列表读 cbt 2..5，仓库里的也能装备）。
          装备中（槽在 _equipped_sids）只留 8。
    其余：按 bp。
    """
    bp = _bp_of(rec)
    if bp != _TYPE_QUARTZ:
        return [bp]
    try:
        int(iid)
    except Exception:
        return [_TYPE_QUARTZ]
    if int(rec.get("slot") or 0) in _equipped_sids(conn):
        return [_TYPE_QUARTZ]
    return [_TYPE_QUARTZ, int(rec.get("loc") or _CBT_STORAGE_N)]


def migrate_bags(conn):
    """老档迁移（sync_json 登录时跑）。返回改动数。

    2026-10-12 深夜10 版（用户："回路同名叠加"+"所有道具获得后在仓库"）：
    ① **石英拆份并回一条**：深夜9 的按份拆记录（"iid@slot"）合并回
       str(iid) 一条、数量求和（强化界面本来就是客户端按 id 合并显示，
       列表也要一致；274 强化时再拆出一份去变强，见 replace_item）。
       ⚠️ 装备中的记录（槽在导力器账上）**不合并**（并了账就悬空）。
    ② 石英 bp→8、缺 loc 补 3（获得默认在倉庫）。
    ③ 非石英旧模型（全部 bp=2 随身）→ 按类搬去倉庫页签；
       此后**只跑一次**（bag_v2_migrated 标记）——否则会把玩家手动
       转移回リュック的东西每次登录又搬走。
    """
    st = _store(conn)
    n = 0
    eq = _equipped_sids(conn)
    # ① 合并拆份（幂等，每次都做；保留一条首记录）
    for key in list(st.keys()):
        if not isinstance(key, str) or "@" not in key:
            continue
        rec = st.get(key)
        if not rec:
            continue
        if int(rec.get("slot") or 0) in eq:
            continue                         # 装备中的那份不动
        iid = _key_iid(key)
        if is_unstack(iid):
            continue                         # 装备类每件独立一格，不合并
        if is_starstone(iid):
            continue                         # 星石每颗独立实例，不合并
        if item_class(iid) in QUARTZ_CLASSES:
            # 2026-11-02（ed49567034 实报"装备/强化防御1一直报错 65"）：
            # 石英自 ③⁷⁹ 起是**一份一条记录/一个槽**（split_one/replace_item
            # 都按槽操作）。旧迁移把 "iid@slot" 并回首条，会在登录后把客户端
            # 已看到的槽位删掉；中途没有 145 删除信号时客户端留下"幽灵槽"，
            # 272/274 拿旧槽来找 iid=0 → Error(65535,1/3) → 客户端统一显示
            # 错误代码 65。这里不再合并石英，保留每个实例自己的槽。
            continue
        base = st.get(str(iid))
        if base is None:
            st.pop(key)
            st[str(iid)] = rec
        else:
            if int(base.get("slot") or 0) in eq:
                continue                     # 首记录是装备中的 → 这份保留
            base["a"] = int(base.get("a") or 0) + int(rec.get("a") or 0)
            if "loc" not in base and "loc" in rec:
                base["loc"] = rec["loc"]
            st.pop(key)
        n += 1
    # ①b 装备类堆叠拆件（2026-10-16 用户："每件装备单独一格，即使同名"；
    #     幂等——拆完都是 a=1。旧档里 65162×6 这类会拆成 6 条独立记录）
    for key in list(st.keys()):
        rec = st.get(key)
        if not rec:
            continue
        try:
            iid = _key_iid(key)
        except (TypeError, ValueError):
            continue
        if not is_unstack(iid):
            continue
        if int(rec.get("slot") or 0) in eq:
            continue
        n_a = int(rec.get("a") or 0)
        if n_a <= 1:
            continue
        rec["a"] = 1
        for _i in range(n_a - 1):
            s2 = _next_slot(conn)
            st["%s@%s" % (iid, s2)] = {
                "a": 1, "slot": s2, "bp": _bp_of(rec),
                **({"attr": dict(rec["attr"])} if rec.get("attr") else {})}
        n += n_a - 1
    # ①c enhancement.level 补 id=LevelGroup（2026-10-16 实报修复；幂等）
    #    旧档/旧强化把 level 写成了 {lv,xp}——客户端 Level.LvMax 按 JSON 里的
    #    id 查设计表，缺 id → lvMax=0 → IsLvMax 恒真 → 强化/錬成显示"已满"。
    try:
        import equip as EQ
        holders = [st]
        for _ru, m in (conn.state.get("equip_items") or {}).items():
            if isinstance(m, dict):
                holders.append(m)
        for holder in holders:
            for _k, rec in list(holder.items()):
                if not isinstance(rec, dict):
                    continue
                attr = rec.get("attr")
                if not isinstance(attr, dict):
                    continue
                e = attr.get("enhancement")
                if not isinstance(e, dict):
                    continue
                l = e.get("level")
                if not isinstance(l, dict) or l.get("id"):
                    continue
                iid = int(rec.get("iid") or 0)
                if not iid:
                    try:
                        iid = _key_iid(_k)
                    except (TypeError, ValueError):
                        continue
                lg = EQ._level_group(int(iid or 0))
                if lg:
                    l["id"] = lg
                    if holder is st:
                        n += 1
    except Exception:
        pass
    # ①d 强化经验按客户端 Level 模型（level_ival.xp_cap）归位（2026-10-16
    #    ③⁷⁶c，幂等）：旧实现阈值错表（item_exp 曲线），存档会留下
    #    xp ≥ 每级 cap 的中间态（"完成度 750%"、预览满级实际+1）。折回总
    #    经验（已消费等级按正确 cap 计）再逐级重放 → 显示与消耗全对齐。
    try:
        import equip as EQ
        holders2 = [st]
        for _ru, m in (conn.state.get("equip_items") or {}).items():
            if isinstance(m, dict):
                holders2.append(m)
        for holder in holders2:
            for _k, rec in list(holder.items()):
                if not isinstance(rec, dict):
                    continue
                e = (rec.get("attr") or {}).get("enhancement")
                if not isinstance(e, dict):
                    continue
                l = e.get("level")
                if not isinstance(l, dict) or not l.get("id"):
                    continue
                iid = int(rec.get("iid") or 0)
                if not iid:
                    try:
                        iid = _key_iid(_k)
                    except (TypeError, ValueError):
                        continue
                old = (int(l.get("lv") or 0), int(l.get("xp") or 0))
                nl, nx = EQ._normalize_level_pair(iid, old[0], old[1])
                if (nl, nx) != old:
                    l["lv"], l["xp"] = nl, nx
                    if holder is st:
                        n += 1
    except Exception:
        pass
    # ①e 装备类记录统一带 enhancement 块（equipped_times=-1 + level.id）——
    #    客户端对"attr 缺 enhancement"的饰品会拿物品 id 去查强化表（查不到 →
    #    装备回数=0）→ 弹"花100道具/250BC"框（2026-10-16 实报）。幂等。
    try:
        import equip as EQ
        holders3 = [st]
        for _ru, m in (conn.state.get("equip_items") or {}).items():
            if isinstance(m, dict):
                holders3.append(m)
        for holder in holders3:
            for _k, rec in list(holder.items()):
                if not isinstance(rec, dict):
                    continue
                iid = int(rec.get("iid") or 0)
                if not iid:
                    try:
                        iid = _key_iid(_k)
                    except (TypeError, ValueError):
                        continue
                if not is_unstack(iid):
                    continue
                oldattr = rec.get("attr")
                na = EQ._normalize_eq_attrs(oldattr, iid)
                if na != oldattr:
                    rec["attr"] = na
                    if holder is st:
                        n += 1
    except Exception:
        pass
    # ② 石英页签/所在处修正（幂等）
    for key in list(st.keys()):
        rec = st.get(key)
        if not rec:
            continue
        try:
            iid = _key_iid(key)
        except (TypeError, ValueError):
            continue
        try:
            want = bag_for_item(iid)
        except Exception:
            continue
        if int(rec.get("bp") or 0) != want:
            rec["bp"] = want
            n += 1
        if want == _TYPE_QUARTZ and "loc" not in rec:
            rec["loc"] = _CBT_STORAGE_N
            n += 1
        elif want != _TYPE_QUARTZ and "loc" in rec:
            rec.pop("loc", None)
            n += 1
    # ③ 一次性：把旧"全进リュック"的普通物品搬去倉庫
    if not conn.state.get("bag_v2_migrated"):
        for key, rec in list(st.items()):
            if not rec:
                continue
            if int(rec.get("bp") or 0) != _TYPE_DUNGEON:
                continue
            if int(rec.get("slot") or 0) in eq:
                continue
            try:
                want = bag_for_item(_key_iid(key))
            except Exception:
                continue
            if want in (_CBT_STORAGE_N, _CBT_STORAGE_E, _CBT_STORAGE_M):
                rec["bp"] = want
                n += 1
        conn.state["bag_v2_migrated"] = True
        _log("[背包] v2 迁移：石英合并 + 獲得物搬入倉庫（改动 %s）" % n)
    # ④ 装备中的石英数量>1 → 拆出未装备份（wa244，幂等）
    # 旧 grant 把邮件/奖励的新份并进 master_sid 指向的记录；该槽在装备中
    # → `push_types` 只推类型 8，核心回路列表（读类型 2..5 副本）看不到。
    for key in list(st.keys()):
        rec = st.get(key)
        if not rec:
            continue
        if int(rec.get("bp") or 0) != _TYPE_QUARTZ:
            continue
        if int(rec.get("slot") or 0) not in eq:
            continue
        a = int(rec.get("a") or 0)
        if a <= 1:
            continue
        try:
            iid = _key_iid(key)
        except (TypeError, ValueError):
            continue
        rec["a"] = 1
        s2 = _next_slot(conn)
        st["%s@%s" % (iid, s2)] = {
            "a": a - 1, "slot": s2, "bp": _TYPE_QUARTZ,
            "loc": _CBT_STORAGE_N}
        n += 1
        _log("[背包] 装备中石英 %s 拆出 %s 份到仓库（槽 %s → %s）"
             % (iid, a - 1, rec.get("slot"), s2))
    return n


def count(conn, item_id):
    tot = 0
    for _k, rec in _recs(conn, item_id):
        tot += int(rec.get("a") or 0)
    return tot


def sell(conn, args):
    """物品卖却（S_BACKPACK cmd 3 SellReq → 回 4 SellRply）。

    2026-10-12 深夜8（用户："贩卖物品点击卖却没反应"）。
    客户端 SendSellReq(bpType, slot, itemId, amount)：
    intargs = [BackpackType, slot, itemId, amount]；等 SellRply=4
    （HandleSellItem → 事件 5 解锁；⚠️ Backpack RT 要求 u64+strings 桶）。
    获得（客户端 HoverItem/OnInputChange 同款显示——`SetCostCurrencyInfo(sell)`
    + `SetCostItemInfo(sellCost)`）：
      * item._sell（米拉）× amount；
      * item._sellCost（cost 行，实锤：石英 300001 → 170501 → セピスパウダーⅠ
        (item 501) ×2 —— 卖石英得粉末，不是米拉）× amount。
    返回 True/False。
    """
    try:
        slot = int(args[1])
        iid = int(args[2])
        n = int(args[3])
    except (TypeError, ValueError, IndexError):
        return False
    if n <= 0:
        return False
    # 按槽定位（石英同 id 多份各自独立卖）
    key, rec = _rec_by_slot(conn, slot)
    if rec is None or int(rec.get("a") or 0) < n:
        return False
    iid = _key_iid(key)
    try:
        import design as D
        row = D.table("item").get(str(iid)) or {}
    except Exception:
        row = {}
    mira = int(row.get("_sell") or 0) * n
    sell_cost = int(row.get("_sellCost") or 0)
    reward_items = []
    reward_cur = []
    if sell_cost:
        try:
            import rewards as _RW
            c = (_RW._role_advance_data().get("costs") or {}).get(str(sell_cost)) or {}
            reward_cur = [(int(t), int(a) * n) for t, a in (c.get("curr") or [])]
            reward_items = [(int(x), int(a) * n) for x, a in (c.get("item") or [])]
        except Exception:
            pass
    take(conn, iid, n)
    for x, a in reward_items:
        grant(conn, x, a)
    if mira or reward_cur:
        import currency as C
        if mira:
            C.grant(conn, 16, mira)
        for t, a in reward_cur:
            C.grant(conn, t, a)
    _log("> [背包] 卖却 %s 槽%s x%s -> 米拉+%s 物品%s 货币%s"
         % (iid, slot, n, mira, reward_items, reward_cur))
    return True


def exchange(conn, from_bp, to_bp, slot, amount):
    """リュック⇄倉庫 移动（S_BACKPACK cmd 25 ExchangeReq → 回 26）。

    2026-10-12 深夜7（用户："リュック里的道具转移不到仓库"）：
    客户端 UIBagPanel.SendExchangeReq(fromBp, toBp, slot, amount)，类型是
    **BackpackType**（1=Dungeon リュック / 2=Storage 倉庫）；物品记录的 bp
    字段是 **ClientBackpackType**（DungeonNormal=2 / StorageNormal=3）。
    回 ExchangeRply=26（intargs[0]=errno，u64 回显 AsyncOp id）→ 客户端
    派发事件 9 解除 _waitForExchangeReply；列表/计数刷新靠 145 推送。

    ⚠️ mock 简化：整叠移动（我们按 itemId 一条记录记账，一条只能属于一个
    容器；amount 小于整叠时也按整叠处理）。返回 True/False。
    """
    st = _store(conn)
    try:
        slot = int(slot)
    except (TypeError, ValueError):
        return False
    cbp = {1: _TYPE_DUNGEON, 2: _CBT_STORAGE_N}   # BackpackType -> ClientBackpackType
    src = cbp.get(int(from_bp or 0))
    dst = cbp.get(int(to_bp or 0))
    if not src or not dst or src == dst:
        return False
    key, rec = _rec_by_slot(conn, slot)
    if rec is None:
        return False
    iid = _key_iid(key)
    n = int(rec.get("a") or 0)
    if n <= 0:
        return False
    try:
        n_move = int(amount or 0)
    except (TypeError, ValueError):
        n_move = 0
    if n_move <= 0 or n_move > n:
        n_move = n                              # 没给数量/超过整叠 = 整叠搬
    # 搬回倉庫时按物品类挑目标页签（装备/素材/普通）
    if dst == _CBT_STORAGE_N:
        try:
            want = bag_for_item(iid)
        except Exception:
            want = dst
        if want in (_CBT_STORAGE_N, _CBT_STORAGE_E, _CBT_STORAGE_M):
            dst = want
    if _bp_of(rec) == _TYPE_QUARTZ:
        # 石英：类型 8 恒在（装备用），动的是"所在处" loc（2=リュック 3=倉庫）。
        # 2026-10-12 深夜9（用户连试数次被拒："回路能不能进仓库"——设计上
        # _storage_stack=99，可以；装备选择列表读 cbt 2..5，仓库里的也能装备）。
        loc = int(rec.get("loc") or _CBT_STORAGE_N)
        if loc != src:
            return False
        if n_move < n:
            s2 = _next_slot(conn)
            part = {"a": n_move, "slot": s2, "bp": _TYPE_QUARTZ, "loc": dst,
                    "attr": dict(rec.get("attr") or {})}
            key2 = str(iid)
            if key2 in st:
                key2 = "%s@%s" % (iid, s2)
            st[key2] = part
            rec["a"] = n - n_move
            _push_change(conn, [_TYPE_QUARTZ, src], slot, iid, rec["a"])
            _push_change(conn, [_TYPE_QUARTZ, dst], s2, iid, n_move)
        else:
            _push_change(conn, [loc], slot, 0, 0)
            rec["loc"] = dst
            _push_change(conn, [dst], slot, iid, n)
        _persist(conn)
        _log("> [背包] 转移石英 %s 槽%s：loc %s -> %s（x%s）"
             % (iid, slot, loc, dst, n_move))
        return True
    if _bp_of(rec) != src:
        return False
    if n_move < n:
        s2 = _next_slot(conn)
        part = {"a": n_move, "slot": s2, "bp": dst}
        key2 = "%s@%s" % (iid, s2)
        st[key2] = part
        rec["a"] = n - n_move
        _push_change(conn, [src], slot, iid, rec["a"])
        _push_change(conn, [dst], s2, iid, n_move)
    else:
        _push_change(conn, [src], slot, 0, 0)   # 源容器删除信号（iid 0）
        rec["bp"] = dst
        _push_change(conn, [dst], slot, iid, n)  # 目标容器新增
    _persist(conn)
    _log("> [背包] 转移 %s 槽%s：类型 %s -> %s（x%s）"
         % (iid, slot, src, dst, n_move))
    return True


def _push_moves(conn, moves):
    """批量推容器搬家，145 多 sid 一包。

    每条 = (dels, add_t, add_rec, iid)：dels = [(类型, 槽)] 删除信号（iid 0），
    add_rec = 目标记录（None = 只删不加）。合并场景：删リュック份 + 更新倉庫份。
    """
    import rpc_ids as R
    import handlers as H
    MAX = 150
    try:
        for i in range(0, len(moves), MAX):
            by = {}
            for dels, add_t, add_rec, iid in moves[i:i + MAX]:
                for t, slot in (dels or []):
                    by.setdefault(str(t), {}).setdefault("sid", {})[
                        str(slot)] = _item_json(slot, 0, 0, {})
                if add_rec is not None:
                    slot = int(add_rec.get("slot") or 0)
                    by.setdefault(str(add_t), {}).setdefault("sid", {})[
                        str(slot)] = _item_json(slot, iid,
                                                int(add_rec.get("a") or 0),
                                                add_rec.get("attr") or {})
            conn.push(R.C_BACKPACK, uint32=[[145], [0, 1]], uint64=[[0]],
                      strings=[[json.dumps({"backpack_type": by},
                                           ensure_ascii=False,
                                           separators=(",", ":")),
                                H.backpack_info_json(conn)]])
    except Exception:
        pass


def move_rucksack_to_storage(conn, push=True):
    """通关/撤退/离开副本：リュック（探索中获得）的东西全部搬回倉庫。

    2026-10-12 深夜10（用户："リュック中只存放探索地探险时获得的东西，
    在通关后自动移到仓库中去"）。石英 loc 2→3；普通物品 bp 2→按类倉庫页签；
    倉庫里已有同 id 记录时**并进那条**（保持同名一条）。返回搬运条数。
    """
    st = _store(conn)
    moves = []
    for key, rec in list(st.items()):
        if not rec:
            continue
        if _bp_of(rec) == _TYPE_QUARTZ:
            if int(rec.get("loc") or 0) == _TYPE_DUNGEON:
                rec["loc"] = _CBT_STORAGE_N
                # 石英"换处" = 所在处镜像删 2 + 加 3（类型 8 条目本身不变）
                moves.append(([(_TYPE_DUNGEON, int(rec.get("slot") or 0))],
                              _CBT_STORAGE_N, rec, _key_iid(key)))
            continue
        if _bp_of(rec) != _TYPE_DUNGEON:
            continue
        iid = _key_iid(key)
        try:
            want = bag_for_item(iid)
        except Exception:
            want = _CBT_STORAGE_N
        if want in (_TYPE_QUARTZ, _TYPE_DUNGEON):
            # 石英恒 bp=8、走上面分支（理论到不了这里）；兜底倉庫·普通。
            # 2026-10-15：不再把 6/7/16 折成 3——未鉴定/饰品/星石按类回自己页签
            # （否则探索中拾取的原木・ブローチ通关后会掉进倉庫·普通页）。
            want = _CBT_STORAGE_N
        # 并进倉庫里已有的同 id 记录（若有）
        # ⚠️ 星石不合并：每颗是独立实例（uid/等级/镶嵌状态不同），合并会
        # 丢掉 attr.star_stone 且星盘引用的 uid 悬空（③⁸¹）。
        merged = None
        if not is_starstone(iid):
            for _k2, r2 in _recs(conn, iid):
                if r2 is rec:
                    continue
                if _bp_of(r2) == want:
                    r2["a"] = int(r2.get("a") or 0) + int(rec.get("a") or 0)
                    st.pop(key, None)
                    merged = r2
                    break
        if merged is not None:
            moves.append(([(_TYPE_DUNGEON, int(rec.get("slot") or 0))], want,
                          merged, iid))
        else:
            rec["bp"] = want
            moves.append(([(_TYPE_DUNGEON, int(rec.get("slot") or 0))], want,
                          rec, iid))
    if moves:
        _persist(conn)
        if push:
            _push_moves(conn, moves)
        _log("> [背包] 通关/离开副本：リュック %s 条搬回倉庫" % len(moves))
    return len(moves)


def _next_slot(conn):
    n = int(conn.state.get("item_slot_next") or 1)
    conn.state["item_slot_next"] = n + 1
    return n


def split_one(conn, slot):
    """从 slot 的**叠层**里拆出 1 个，返回新槽号；a<=1 时原槽原样返回。

    2026-11-01 用户第 1 条（"堆叠的回路一装备就全装备上了"）：
    石英同名叠成一条（a=N）。导力器 272 装备时旧实现直接把整条记录当成
    "装备中"（push_types 只留类型 8、撤掉整叠的展示镜像）→ 玩家看到
    整叠从背包消失，拔下又整叠回来。这里先把 1 份拆成独立记录：
      * 原叠层 a=N-1 留在原槽继续显示；
      * 新记录 a=1 用新槽，只推类型 8（马上装备，不做 loc 展示）；
      * 返回新槽给 272 的 528 回包 / 导力器账本使用。
    非叠层（a<=1）返回原槽，行为与旧版一致。
    """
    st = _store(conn)
    key, rec = _rec_by_slot(conn, slot)
    if rec is None:
        return None
    try:
        n = int(rec.get("a") or 0)
    except (TypeError, ValueError):
        return slot
    if n <= 1:
        return int(slot)
    try:
        iid = _key_iid(key)
    except (TypeError, ValueError):
        return int(slot)
    loc = rec.get("loc")
    rec["a"] = n - 1
    # 原叠层：类型 8 + 所在处镜像都更新成 N-1
    _push_change(conn, push_types(conn, iid, rec), int(slot), iid, n - 1)
    s2 = _next_slot(conn)
    newrec = {"a": 1, "slot": s2, "bp": _TYPE_QUARTZ}
    if loc is not None:
        newrec["loc"] = loc
    if rec.get("attr"):
        newrec["attr"] = dict(rec["attr"])
    k2 = str(iid)
    if k2 in st:
        k2 = "%s@%s" % (iid, s2)
    st[k2] = newrec
    # 新单件只推类型 8（客户端 528 按 GetQuartzByBackpackSlotId(8, sid) 反查）
    _push_change(conn, [_TYPE_QUARTZ], s2, iid, 1)
    _persist(conn)
    _log("> [物品] 从叠层拆出石英 %s ×1（原槽 %s 余 %s → 新槽 %s）"
         % (iid, slot, n - 1, s2))
    return s2


def _item_json(slot, item_id, amount, attr=None):
    return {"sid": slot, "iid": int(item_id), "amount": int(amount),
            "uid": "item-%s" % slot, "attr": attr or {}}


def _push_change(conn, types, slot, item_id, amount):
    """推 BackpackChange(145)。types = 客户端背包类型列表（石英双类型，见
    push_types）。**删除 = item_id 传 0**（客户端按 Id==0 移除，不是
    amount<=0——2026-10-11 反编译实锤并修掉 ×0 残留）。

    attr 从物品记录带出（2026-10-12：大师石英 XP 存在 item.attr["xp"]，
    客户端 `Quartz(ItemStruct)` 读 `item.Attr["xp"]` ——背包/物品推送必须
    带 attr，否则石英 XP 永远是 0、强化按钮点不动）。"""
    if isinstance(types, int):
        types = [types]
    rec = _store(conn).get(str(int(item_id))) if item_id else None
    attr = (rec or {}).get("attr") or {}
    payload = {"backpack_type": {
        str(t): {"sid": {str(slot): _item_json(slot, item_id, amount, attr)}}
        for t in types}}
    try:
        import rpc_ids as R
        import handlers as H
        # ⚠️ u64 桶必须带上：客户端 PlayerBackpackClientCmdRT.build 对每条
        # 背包消息都无条件 pop_uint64(r, 0)，少这个桶整个 poll 里抛
        # ArgumentOutOfRangeException（2026-10-10 实机：战斗结算发物品时
        # "poll: event execution error"，这条 145 直接被吞掉）。
        # 145(BackpackChange) 的 u64 值客户端不使用，给 0 即可。
        conn.push(R.C_BACKPACK, uint32=[[145], [0, 1]], uint64=[[0]],
                  strings=[[json.dumps(payload, ensure_ascii=False,
                                       separators=(",", ":")),
                            H.backpack_info_json(conn)]])
    except Exception:
        pass


def _push_change_multi(conn, recs):
    """145 推多条到各自类型的 payload（石英批量发放用；payload 支持多 sid）。

    recs = [(iid, rec), ...]。桶要求同 _push_change（u64+strings 必须带）。
    条目多时**按条数分包**再推（每包 ≤300 条 ≈37KB，安全低于 16 位长度域
    65535 上限；2000+ 份石英一次推会超 → 截断 → RC4 流错位，2026-10-12
    深夜9 实机教训）。多条 145 客户端逐包应用，无需拼装。
    """
    import rpc_ids as R
    import handlers as H
    MAX_RECS = 300
    try:
        for i in range(0, len(recs), MAX_RECS):
            # ⚠️ 外层必须有 "backpack_type" 包装：客户端 145 走
            # BackpacksData（backpacksData ← JsonProperty "backpack_type"，
            # 反编译 L314115/L315089）——缺了反序列化出 null 直接炸
            # （2026-10-12 深夜9 N6 测试抓出：原来批量路径一直漏这层）。
            payload = {"backpack_type": {}}
            for iid, rec in recs[i:i + MAX_RECS]:
                attr = rec.get("attr") or {}
                for t in push_types(conn, iid, rec):
                    payload["backpack_type"].setdefault(str(t), {}).setdefault(
                        "sid", {})[str(rec.get("slot") or 0)] = _item_json(
                            rec.get("slot") or 0, int(iid),
                            int(rec.get("a") or 0), attr)
            conn.push(R.C_BACKPACK, uint32=[[145], [0, 1]], uint64=[[0]],
                      strings=[[json.dumps(payload, ensure_ascii=False,
                                           separators=(",", ":")),
                                H.backpack_info_json(conn)]])
    except Exception:
        pass


def push_bag_mirror(conn, slot, add):
    """只推石英"所在处副本"（loc：2=リュック / 3=倉庫）的增/删（导力器插拔时用）。

    2026-10-12 深夜9：改按**槽**定位（同 id 多份各自独立）。add=True：把石英
    放回展示（拔下）；add=False：撤掉展示（插上=装备中，只留类型 8）。类型 8
    那条始终由 grant/remove/replace 维护，这里不碰。
    """
    key, rec = _rec_by_slot(conn, slot)
    if rec is None:
        return
    loc = int(rec.get("loc") or _CBT_STORAGE_N)
    iid = _key_iid(key)
    if add:
        _push_change(conn, [loc], int(slot), iid, int(rec.get("a") or 0))
    else:
        _push_change(conn, [loc], int(slot), 0, 0)


def _persist(conn):
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass


def _acc_loot(conn, kind, sid, amount):
    """探索中入账 → 记进本次副本战利品（通关报告"获得物"用）。"""
    try:
        if not in_dungeon(conn) or not sid or int(amount) <= 0:
            return
        d = conn.state.setdefault("dungeon_loot", {})
        m = d.setdefault(kind, {})
        m[str(int(sid))] = int(m.get(str(int(sid))) or 0) + int(amount)
    except Exception:
        pass


def grant(conn, item_id, amount=1, push=True, bp=None, attr=None):
    """发物品：入账 +（可选）推 145。返回发后的总数量。

    bp 不给就按规则：**石英同名叠加一条**（强化界面同款显示；强化时再拆
    一份出去，见 replace_item）；普通物品获得 → **倉庫**（bag_for_item），
    **探险中**（in_dungeon）则进リュック、通关自动搬回（move_rucksack_to_storage）。

    **装备类（4/12/13/14）= 每件独立一格**（2026-10-16 用户："装备的堆叠方式
    应该是每件装备单独一格，即使是同名"）：不合并，逐件新记录；attr 给了 =
    按实例发放（装备穿脱"脱下归还"用——属性原样保留、也不合并）。
    """
    item_id = int(item_id or 0)
    amount = int(amount or 0)
    if not item_id or amount <= 0:
        return 0
    # P0-1：新装备统一滚原生随机词条 + 套装标签。attr 已给的旧装备
    # （脱下归还/重铸保留）只补缺失的套装标签，不重滚词条。
    try:
        import equip_affix as _EA
        if item_class(item_id) in _EA._EQ_CLASSES:
            attr = _EA.ensure_item_attr(
                item_id, attr, new_item=(attr is None))
    except Exception:
        pass
    st = _store(conn)
    if bp is None and bag_for_item(item_id) == _TYPE_QUARTZ:
        # wa244：**装备中的同名石英不能并进同一条记录**。旧实现把新份
        # 加到 master_sid 指向的那条上，`push_types` 见槽在装备中 →
        # 只推类型 8、不推仓库副本 → 邮件/奖励发来的核心回路在背包/
        # 核心回路列表里看不到（用户实报）。
        eq = _equipped_sids(conn)
        rec = None
        for _k, _r in _recs(conn, item_id):
            if int(_r.get("slot") or 0) not in eq:
                rec = _r
                break
        if rec is None:
            _slot_q = _next_slot(conn)
            key = str(item_id)
            if key in st:
                key = "%s@%s" % (item_id, _slot_q)
            rec = {"a": int(amount), "slot": _slot_q,
                   "bp": _TYPE_QUARTZ,
                   "loc": _TYPE_DUNGEON if in_dungeon(conn) else
                          _CBT_STORAGE_N}
            st[key] = rec
        else:
            rec["a"] = int(rec.get("a") or 0) + int(amount)
        _acc_loot(conn, "item", item_id, amount)
        _persist(conn)
        if push:
            _push_change_multi(conn, [(item_id, rec)])
        _log("> [物品] +%s x%s（现有 %s，页签 %s）"
             % (item_id, amount, count(conn, item_id), _TYPE_QUARTZ))
        return count(conn, item_id)
    want = int(bp) if bp is not None else bag_for_item(item_id)
    dungeon_gain = (bp is None and in_dungeon(conn) and want in _RUCK_PAGES)
    # ★星石（class 16）：每颗独立实例 + attr["star_stone"]（③⁸¹）。
    # 客户端 PlayerBackpack 只在**完整背包同步(82)** 时把 class16 注册进
    # PlayerStarStone（反编译 L1204）；145 增量不注册——所以这里发完必须
    # 另推 C_STAR_STONE cmd1，否则星盘"可镶嵌星石"列表直到重登都空着。
    if is_starstone(item_id):
        import starstone as SS
        made = []
        for _i in range(amount):
            s = _next_slot(conn)
            r = {"a": 1, "slot": s,
                 "bp": _TYPE_DUNGEON if dungeon_gain else want}
            r["attr"] = SS.new_stone_attr(item_id, s)
            key = str(item_id)
            if key in st:
                key = "%s@%s" % (item_id, s)
            st[key] = r
            made.append(r)
        _acc_loot(conn, "item", item_id, amount)
        _persist(conn)
        if push and made:
            _push_change_multi(conn, [(item_id, r) for r in made])
            for r in made:
                SS.push_stone(conn, SS.uid_of_slot(r["slot"]),
                              r["attr"]["star_stone"])
        _log("> [物品] +%s x%s（星石独立实例，共 %s 颗）"
             % (item_id, amount, count(conn, item_id)))
        return count(conn, item_id)
    # 探险中捡到的普通物品 → リュック：优先并进已有リュック份，否则拆新记录
    # （倉庫里已有的同 id 不混动；通关时 move_rucksack_to_storage 并回）
    unstack = is_unstack(item_id) or attr is not None
    if unstack:
        # 装备类/实例发放：每件独立记录（a=1），不合并
        # ⚠️ 装备类（含 attr 为 None 的普通发放）一律带 enhancement 块
        # （equipped_times=-1=∞ + level.id）——客户端对"物品 id≠强化行 id"的
        # 饰品会拿错 id 查表得"装备回数 0"→弹 100道具/250BC 框（2026-10-16
        # 实报修复，见 equip._normalize_eq_attrs 注释）。
        made = []
        for _i in range(amount):
            r = {"a": 1, "slot": _next_slot(conn),
                 "bp": _TYPE_DUNGEON if dungeon_gain else want}
            if is_unstack(item_id):
                try:
                    import equip as _EQ
                    r["attr"] = _EQ._normalize_eq_attrs(attr or {}, item_id)
                except Exception:
                    if attr:
                        r["attr"] = dict(attr)
            elif attr:
                r["attr"] = dict(attr)
            key = str(item_id)
            if key in st:
                key = "%s@%s" % (item_id, r["slot"])
            st[key] = r
            made.append(r)
        _acc_loot(conn, "item", item_id, amount)
        _persist(conn)
        if push and made:
            _push_change_multi(conn, [(item_id, r) for r in made])
        _log("> [物品] +%s x%s（装备类独立发放，共 %s 件）"
             % (item_id, amount, count(conn, item_id)))
        return count(conn, item_id)
    rec = None
    if dungeon_gain:
        for _k, r in _recs(conn, item_id):
            if _bp_of(r) == _TYPE_DUNGEON:
                rec = r
                break
    if rec is None and not dungeon_gain:
        rec = st.get(str(item_id))
        if rec is None:
            rs = _recs(conn, item_id)    # 拆分过的（"iid@slot"）记到首条
            rec = rs[0][1] if rs else None
    if rec:
        rec["a"] = int(rec.get("a") or 0) + amount
    else:
        rec = {"a": amount, "slot": _next_slot(conn),
               "bp": _TYPE_DUNGEON if dungeon_gain else want}
        key = str(item_id)
        if key in st:
            key = "%s@%s" % (item_id, rec["slot"])
        st[key] = rec
    _acc_loot(conn, "item", item_id, amount)
    _persist(conn)
    if push:
        _push_change(conn, push_types(conn, item_id, rec), rec["slot"],
                     item_id, rec["a"])
    _log("> [物品] +%s x%s（现有 %s，页签 %s）"
         % (item_id, amount, rec["a"], _bp_of(rec)))
    return rec["a"]


def take(conn, item_id, amount=1):
    """扣物品（数量不足返回 False）。石英跨多份记录逐条扣。"""
    item_id = int(item_id or 0)
    amount = int(amount or 0)
    if amount <= 0:
        return False
    st = _store(conn)
    if count(conn, item_id) < amount:
        return False
    left_n = amount
    for k, rec in _recs(conn, item_id):
        if left_n <= 0:
            break
        have = int(rec.get("a") or 0)
        slot = rec["slot"]
        types = push_types(conn, item_id, rec)
        if have <= left_n:
            st.pop(k, None)
            # ⚠️ 2026-10-12 修正：**删除信号 = iid 0**（客户端 if Id!=0 更新
            # else RemoveAt；推"原 id + 0"只留 ×0 残留）。
            _push_change(conn, types, slot, 0, 0)
            left_n -= have
        else:
            rec["a"] = have - left_n
            left_n = 0
            _push_change(conn, types, slot, item_id, rec["a"])
    _persist(conn)
    return True


def take_slot(conn, slot, n=1):
    """按**槽位**精确扣除（同 id 多份各自独立；装备强化/錬成素材用）。

    客户端 97/99 的素材给的是物品 uid（"item-<slot>"）——同 id 的其它份
    不能跟着被扣（take() 是按 id 扣的）。返回 True/False。
    """
    try:
        slot = int(slot)
        n = int(n)
    except (TypeError, ValueError):
        return False
    if slot <= 0 or n <= 0:
        return False
    key, rec = _rec_by_slot(conn, slot)
    if not rec:
        return False
    have = int(rec.get("a") or 0)
    if have < n:
        return False
    iid = _key_iid(key or "")
    types = push_types(conn, iid, rec)
    if have > n:
        rec["a"] = have - n
        _push_change(conn, types, slot, iid, rec["a"])
    else:
        st = _store(conn)
        st.pop(key, None)
        _push_change(conn, types, slot, 0, 0)
    _persist(conn)
    return True


def push_attr(conn, slot, item_id, amount, attr, rec=None):
    """按槽位推送物品更新（含新 attr）——97 目标装备的强化账更新用。"""
    import rpc_ids as R
    import handlers as H
    try:
        item_id = int(item_id)
        types = push_types(conn, item_id, rec or {"bp": bag_for_item(item_id)})
        payload = {"backpack_type": {
            str(t): {"sid": {str(slot): _item_json(slot, item_id, amount,
                                                   attr or {})}}
            for t in types}}
        conn.push(R.C_BACKPACK, uint32=[[145], [0, 1]], uint64=[[0]],
                  strings=[[json.dumps(payload, ensure_ascii=False,
                                       separators=(",", ":")),
                            H.backpack_info_json(conn)]])
    except Exception:
        pass


def remove(conn, item_id, amount=None, push=True):
    """删除物品：amount=None 删全部；否则只扣 amount。返回删掉的数量。"""
    item_id = int(item_id or 0)
    st = _store(conn)
    recs = _recs(conn, item_id)
    have = sum(int(r.get("a") or 0) for _k, r in recs)
    if have <= 0:
        return 0
    n = have if amount is None else min(have, int(amount))
    if n <= 0:
        return 0
    left_n = n
    for k, rec in recs:
        if left_n <= 0:
            break
        hv = int(rec.get("a") or 0)
        slot = rec["slot"]
        types = push_types(conn, item_id, rec)
        if hv <= left_n:
            st.pop(k, None)
            if push:
                # ⚠️ 删除信号 = iid 0（客户端 if Id!=0 更新 else 移除）
                _push_change(conn, types, slot, 0, 0)
            left_n -= hv
        else:
            rec["a"] = hv - left_n
            left_n = 0
            if push:
                _push_change(conn, types, slot, item_id, rec["a"])
    _persist(conn)
    return n


# GM 工具「清空仓库道具」：只清这些客户端背包页（倉庫/装备/素材/未鉴定/
# 饰品/石英/灵魂/星石），保留任务道具页(1)与リュック(2)。
_WAREHOUSE_CLEAR_PAGES = (3, 4, 5, 6, 7, 8, 9, 16)


def _socketed_star_slots(conn):
    """星盘上已镶嵌星石的背包槽集合（star_plates[*].star_stone_list）。"""
    out = set()
    for e in (conn.state.get("star_plates") or {}).values():
        if not isinstance(e, dict):
            continue
        for uid in (e.get("star_stone_list") or {}).values():
            try:
                slot = int(str(uid).rsplit("-", 1)[-1])
            except (TypeError, ValueError):
                continue
            if slot:
                out.add(slot)
    return out


def clear_warehouse(conn):
    """清空仓库页道具（GM 工具用）。返回 (删除条数, 剩余条数, 移除星石数)。

    保留：
      * 任务道具页(1)、リュック(2)；
      * 已穿装备（equip_items，本来就不在 items 里）；
      * 已装备核心回路/普通回路（orbments 的 master_sid / slots）；
      * 已镶嵌星石（star_plates / attr.star_stone.insert_plate_role_uid）；
      * 石英等以 loc=2 显示在リュック里的记录；
      * class 1 任务道具（即使被旧数据放在仓库页）。
    """
    st = _store(conn)
    protected = _equipped_sids(conn) | _socketed_star_slots(conn)
    removable = []
    for key, rec in list(st.items()):
        if not isinstance(rec, dict):
            continue
        if _bp_of(rec) not in _WAREHOUSE_CLEAR_PAGES:
            continue
        try:
            slot = int(rec.get("slot") or 0)
        except (TypeError, ValueError):
            slot = 0
        if slot and slot in protected:
            continue
        try:
            if int(rec.get("loc") or 0) == _TYPE_DUNGEON:
                continue
        except (TypeError, ValueError):
            pass
        try:
            iid = _key_iid(key)
        except (TypeError, ValueError):
            continue
        if item_class(iid) == 1:
            continue
        _ss = (rec.get("attr") or {}).get("star_stone") or {}
        if isinstance(_ss, dict) and _ss.get("insert_plate_role_uid"):
            continue
        removable.append((key, slot, iid, push_types(conn, iid, rec)))
    if not removable:
        return 0, len(st), 0
    # 先删账，再推 145（backpack_info 用删除后的数量）。
    for key, _slot, _iid, _types in removable:
        st.pop(key, None)
    _persist(conn)
    try:
        import rpc_ids as R
        import handlers as H
        batch = {}
        n = 0
        for _key, slot, _iid, types in removable:
            for t in types:
                batch.setdefault(str(t), {}).setdefault("sid", {})[
                    str(slot)] = _item_json(slot, 0, 0, {})
                n += 1
                if n >= 300:
                    conn.push(R.C_BACKPACK, uint32=[[145], [0, 1]],
                              uint64=[[0]],
                              strings=[[json.dumps(
                                  {"backpack_type": batch},
                                  ensure_ascii=False,
                                  separators=(",", ":")),
                                  H.backpack_info_json(conn)]])
                    batch, n = {}, 0
        if n:
            conn.push(R.C_BACKPACK, uint32=[[145], [0, 1]],
                      uint64=[[0]],
                      strings=[[json.dumps(
                          {"backpack_type": batch},
                          ensure_ascii=False,
                          separators=(",", ":")),
                          H.backpack_info_json(conn)]])
    except Exception:
        pass
    # 星石另有一份客户端注册表，145 不会清它；逐颗推 removeStarStoneData。
    stones = 0
    try:
        import starstone as SS
        for _key, slot, iid, _types in removable:
            if is_starstone(iid):
                SS.push_remove(conn, SS.uid_of_slot(slot))
                stones += 1
    except Exception:
        pass
    _log("> [仓库] GM 清空仓库：删除 %d 条（剩余 %d 条，星石 %d 颗）"
         % (len(removable), len(st), stones))
    return len(removable), len(st), stones


def get_attr_xp(conn, iid, slot=None):
    """物品 attr.xp（大师石英经验；客户端 Quartz(ItemStruct) 读它当
    Quartz.Xp —— 强化门槛 Xp>=XpOnUpgrade 就卡在这）。没有回 0。
    slot 给了就取该槽那一份（石英多份各自独立）。"""
    if slot is not None:
        _k, rec = _rec_by_slot(conn, slot)
        rec = rec or {}
    else:
        rs = _recs(conn, iid)
        rec = rs[0][1] if rs else {}
    try:
        return int((rec.get("attr") or {}).get("xp") or 0)
    except (TypeError, ValueError):
        return 0


def set_attr_xp(conn, iid, xp, push=True, slot=None):
    """设物品 attr.xp（石英经验记账）+（可选）推 145 让客户端副本同步。
    slot 给了就作用于该槽那份；否则作用于该 id 的第一份。
    返回设后的值。"""
    iid = int(iid or 0)
    if slot is not None:
        _k, rec = _rec_by_slot(conn, slot)
    else:
        rs = _recs(conn, iid)
        rec = rs[0][1] if rs else None
    if not rec:
        return 0
    rec.setdefault("attr", {})["xp"] = int(xp)
    if push:
        _push_change(conn, push_types(conn, iid, rec), int(rec.get("slot") or 0),
                     iid, int(rec.get("a") or 0))
        _persist(conn)
    return int(xp)


def replace_item(conn, slot, new_iid, old_iid=None):
    """**强化一份**：把 slot 上那叠石英取出 1 个换成 new_iid。
    返回 True=成功。

    2026-10-12 深夜10（用户："同名回路叠加"+"强化一个不应该把所有都强化
    了"）：同名石英平时叠成一条（a=N），强化时拆出一份——
      * 原槽 slot := 新石英 ×1（⚠️ 必须沿用原槽号：客户端 531 处理按
        （原）背包槽 GetQuartzByBackpackSlotId 反查新石英再塞回导器/
        刷新列表（反编译 336660），槽变了就查不到 → 事件 7 不发 → 面板挂住）；
      * 余量 旧石英 ×(N-1) → 挪去新分配的槽（推 145 新增）；
      * 合并：其它**未装备**的同 new_iid 记录合并进 slot 这条（保持
        "同名一条"，客户端刷新后列表不碎片化）。
    """
    st = _store(conn)
    old_key, rec = _rec_by_slot(conn, slot)
    if rec is None:
        return False
    old_iid = int(old_iid or _key_iid(old_key))
    new_iid = int(new_iid)
    n = int(rec.get("a") or 0)
    loc = rec.get("loc")
    st.pop(old_key, None)
    # 余量（旧 id）挪去新槽
    if n > 1:
        s2 = _next_slot(conn)
        rem = {"a": n - 1, "slot": s2, "bp": _TYPE_QUARTZ}
        if loc is not None:
            rem["loc"] = loc
        key2 = str(old_iid)
        if key2 in st:
            key2 = "%s@%s" % (old_iid, s2)
        st[key2] = rem
        _push_change(conn, push_types(conn, old_iid, rem), s2, old_iid, n - 1)
    # 新石英 ×1 留在原槽（强化出的新石英 XP 归零）
    newrec = {"a": 1, "slot": slot, "bp": _TYPE_QUARTZ, "attr": {}}
    if loc is not None:
        newrec["loc"] = loc
    newkey = str(new_iid)
    if newkey in st:                         # 已有同 id（可能装备中）→ 用 @ 键
        newkey = "%s@%s" % (new_iid, slot)
    st[newkey] = newrec
    # 合并其它未装备的同 new_iid 记录（含占位 @ 键）
    eq = _equipped_sids(conn)
    for k, r in _recs(conn, new_iid):
        if r is newrec:
            continue
        if int(r.get("slot") or 0) == slot:
            continue
        if int(r.get("slot") or 0) in eq:
            continue                         # 装备中的不动
        newrec["a"] = int(newrec.get("a") or 0) + int(r.get("a") or 0)
        st.pop(k, None)
        _push_change(conn, [_TYPE_QUARTZ] + ([int(r.get("loc"))]
                     if r.get("loc") is not None else []),
                     int(r.get("slot") or 0), 0, 0)
    _push_change(conn, push_types(conn, new_iid, newrec),
                 slot, new_iid, int(newrec["a"]))
    _persist(conn)
    _log("> [物品] 强化 %s -> %s ×1（槽 %s；余 %s 份挪槽）"
         % (old_iid, new_iid, slot, max(0, n - 1)))
    return True


def bp_list(conn, bp):
    """某页签当前所有物品：[{"id": iid, "amount": n, "slot": s}]。"""
    out = []
    for iid_s, rec in _store(conn).items():
        if _bp_of(rec) != int(bp):
            continue
        out.append({"id": _key_iid(iid_s), "amount": int(rec.get("a") or 0),
                    "slot": int(rec.get("slot") or 0)})
    out.sort(key=lambda r: r["slot"])
    return out


def sync_json(conn):
    """全量 BackpacksData 的 json（BackpackRply 用）。

    结构必须三层：{"backpack_type": {<type>: {"sid": {<slot>: item}}}} ——
    中间这层 "sid" 对应 BackpackItemsData.backpackItemData；
    漏掉它客户端反序列化出 backpackItemData=null，HandleBackpackRply
    里 .Count 直接 NullReferenceException，SyncProcedure 卡死在
    "PlayerBackpack still in syncing"（2026-10-10 实机踩过）。

    石英走 push_types 的双类型（8 + 未装备时的 2 镜像，见模块头注释）。
    顺带跑一次 migrate_bags（石英老档 bp 2→8）——81/82 是客户端登录后
    拉背包的必经之路，保证迁移先于数据下发。
    """
    try:
        if migrate_bags(conn):
            _persist(conn)          # 迁移结果立刻落盘（否则重启又回 bp2 重迁）
    except Exception:
        pass
    by_type = {}
    store = _store(conn)
    for iid_s, rec in store.items():
        iid = _key_iid(iid_s)
        for t in push_types(conn, iid, rec):
            by_type.setdefault(str(t), {}).setdefault("sid", {})[
                str(rec["slot"])] = _item_json(rec["slot"], iid,
                                               rec["a"],
                                               rec.get("attr") or {})
    return json.dumps({"backpack_type": by_type}, ensure_ascii=False,
                      separators=(",", ":"))
