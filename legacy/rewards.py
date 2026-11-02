"""奖励引擎：giftbox / itemdrop 统一解析 + 容器鉴定 + 战斗奖励。

数据模型（终版 design 表 + 客户端反编译双向考证，2026-10-10）：

  "奖励组 id" G —— 破坏箱的 BreakBoxId / 采掘点的 SalvageId / 容器物品的
  _param1 用的是**同一套 id 空间**，按下面的规则查表：

  * giftbox 行（确定内容）：
      _typeData/_pidData/_amountData（25 槽，平行数组）：
        type=1 → 货币（pid = CurrencyType：1=BC 16=米拉 32..38=七曜石耀晶片）
        type=2 → 物品（pid = item id）
        type=3 → 角色（pid = role id）
        type=4 → 抽取池（pid = itemdrop 行 id，amount = 抽取次数）：
                 **先随机挑一个池**，再从池里抽 amount 次。
    直接项（1/2/3）**全部发放**。
    证据：giftbox 29102 = APチャージIII x35 + 30006 x3 + (4,29113,5)
          —— 前两项是"确定给"，drops 抽 5 次；giftbox 29116 = 100x76801
          + drops [上/中/下三档装备池] —— 一次给一档，符合"挑一个池"。

  * itemdrop 行（抽取池）：
      _type/_item/_amount（30 槽）：每次抽取**等概率挑一格**（空槽跳过），
      发该格的 (type, item, amount)。
      证据：itemdrop 29117 = シャーリィの推薦状 x1/x2/x3 三格 —— 同物品
      不同数量的三格只能是"抽一格"的权重池，"全发"会变成 x6。

  * 两张表都有 G 时优先 giftbox（仅个别 id 撞车；容器物品由 _param2 显式
    指定源表：0=itemdrop，1=giftbox，见下）。

  "容器物品"（未鉴定，item._class=8）：
      item(_param1=N, _param2=0) → 内容 = itemdrop N（抽一格）
      item(_param1=N, _param2=1) → 内容 = giftbox N（全发+抽池）
      例：75551 琥耀色のキューブⅠ → itemdrop 20701（宝石/素材池）
          51001 岩石 → itemdrop 51001（鉱石の欠片Ⅰ..Ⅳ 里抽一格）
          301 毎日補給ボックス → giftbox 29101（四类池里挑一个）

  协议入口（客户端反编译考证）：
  * 破坏箱（Kind=12）：dungeon interact → 回 278 [success, type, sid]
      type 2=耀晶片箱 / 5=其它货币箱 / 3=物品箱（sid = giftbox 行 id，
      客户端用它显示飘字）；0 = 无内容（DefaultBreakBoxRequestHandler）。
  * 采掘点（Kind=3）：dungeon interact → 回 515
      [salvageId, success, GiftBoxResultInfo json, luck]
  * 鉴定：背包 IdentifyReq(27) → IdentifyRply(28)（remains 袋 bp=6）。
  * 战斗胜利：battle.push_end_battle 的 Reward json
      exp = role._exp + (lv-1)*2（ProvideExp，客户端敌卡显示同款公式）
      耀晶片 = giftbox(role._giftGroup).Currency（全类型）
      掉落 = itemdrop(role._dropGroup) 抽一格（每杀一只抽一次）
"""
import random

_CUR = {1: "BC", 16: "米拉", 32: "地耀晶片", 33: "水耀晶片", 34: "火耀晶片",
        35: "风耀晶片", 36: "时耀晶片", 37: "空耀晶片", 38: "幻耀晶片",
        48: "友情"}


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def _t(name):
    import design
    return design.table(name)


def _box_override(side, rid, row, keys):
    """Studio「盒子内容」的覆盖槽位 → 设计行同款平行数组。

    box_overrides.json 由 tools/studio/box_tab.py 写，mtime 热加载；
    None = 没覆盖（返回原设计行），[] = 明确清空。
    """
    try:
        import box_overrides as BO
    except Exception:               # 老环境/离线测试没有该模块
        return row
    slots = BO.slots(side, rid)
    if slots is None:
        return row
    out = dict(row or {"_id": int(rid)})
    for idx, key in enumerate(keys):
        out[key] = [int(s[idx]) for s in slots]
    return out


def gift_row(gid):
    rid = int(gid)
    return _box_override("giftbox", rid, _t("giftbox").get(str(rid)),
                         ("_typeData", "_pidData", "_amountData"))


def drop_row(did):
    rid = int(did)
    return _box_override("itemdrop", rid, _t("itemdrop").get(str(rid)),
                         ("_type", "_item", "_amount"))


def item_row(iid):
    return _t("item").get(str(int(iid)))


def role_row(rid):
    return _t("role").get(str(int(rid)))


def item_name(iid):
    try:
        import design
        row = item_row(iid) or {}
        return design.text(row.get("_itemName")) or ("item %s" % iid)
    except Exception:
        return "item %s" % iid


# ---------------------------------------------------------------------------
# 抽取池 / 奖励组解析（纯数据，无副作用）
# ---------------------------------------------------------------------------

def _add(out, t, i, a):
    key = {1: "currency", 2: "items", 3: "roles"}.get(int(t))
    if not key or not i or a <= 0:
        return
    d = out[key]
    d[int(i)] = d.get(int(i), 0) + int(a)


def _slots(row, tkey, ikey, akey):
    """平行数组 -> [(type, item, amount)]（非零槽）。"""
    types = row.get(tkey) or []
    its = row.get(ikey) or []
    amts = row.get(akey) or []
    out = []
    for k in range(min(len(types), len(its), len(amts))):
        if int(its[k] or 0):
            out.append((int(types[k]), int(its[k]), int(amts[k])))
    return out


def roll_itemdrop_into(gid, out, depth=0):
    """从 itemdrop 池 gid 抽一格（等概率），结果累加进 out。

    type=4 是**嵌套池**（_item 指向另一个 itemdrop 行）——继续往下抽一格。
    2026-10-21：无限之塔每层掉落（itemdrop 86101 等第 5 格是 28012
    「未鑑定の武器/防具」池）暴露了旧实现：_add 不认识 type4，整格被吞掉。
    """
    if depth > 8:
        return None
    row = drop_row(gid)
    if not row:
        return None
    slots = _slots(row, "_type", "_item", "_amount")
    if not slots:
        return None
    t, i, a = random.choice(slots)
    if t == 4:
        return roll_itemdrop_into(i, out, depth + 1)
    _add(out, t, i, a)
    return (t, i, a)


# 2026-11-02 鉴定审计：说明写「全部获得」的多池礼盒 → 逐池发放。
# 默认语义仍是「多个 type4 池随机择一」（例如 item 326 装備パック 的
# 「緑武器か緑防具を1つ」）；只有下面 4 个礼盒的说明明确列了多个类别：
#   29101 毎日補給ボックス  item 301：
#         APチャージ + 上級曜晶(300) + 分隊経験値 + 料理
#   29116 装備支給ボックスⅠ item 705：
#         緑武器×1 + 緑防具×1 + 白装備×3 + Uマテリアル粒子×100
#   29117 装備支給ボックスⅡ item 706：
#         青武器×1 + 青防具×1 + 緑装備×3 + Uマテリアル粒子×200
#   29118 装備支給ボックスⅢ item 707：
#         紫武器×1 + 紫防具×1 + 青装備×3 + Uマテリアル粒子×300/×50
# 这 4 个 giftbox id 在设计数据里只被上述容器引用（其它地方无引用）。
_GIFTBOX_GRANT_ALL = {
    29101: ((29101, 1), (29102, 1), (29103, 1), (29104, 2)),
    29116: ((129001, 1), (129002, 1), (129003, 3)),
    29117: ((129004, 1), (129005, 1), (129006, 3)),
    29118: ((129007, 1), (129008, 1), (129009, 3)),
}


def open_giftbox_into(gid, out):
    """giftbox gid：直接项全发；drops 默认挑一个池、抽 amount 次。

    例外：`_GIFTBOX_GRANT_ALL` 里的礼盒按说明逐池发放（见上方注释）。
    """
    row = gift_row(gid)
    if not row:
        return None
    pools = []
    for t, i, a in _slots(row, "_typeData", "_pidData", "_amountData"):
        if t == 4:
            pools.append((i, a))
        else:
            _add(out, t, i, a)
    rolls = _GIFTBOX_GRANT_ALL.get(int(gid))
    if rolls:
        for pid, times in rolls:
            for _ in range(max(1, int(times))):
                roll_itemdrop_into(pid, out)
        return True
    if pools:
        pid, times = random.choice(pools)
        for _ in range(max(1, int(times))):
            roll_itemdrop_into(pid, out)
    return True


def resolve_group(gid, force=None):
    """解析奖励组 id G -> {"currency":{}, "items":{}, "roles":{}}。

    force: 0=只查 itemdrop / 1=只查 giftbox / None=先 giftbox 再 itemdrop。
    查无内容返回 None（调用方决定"空箱"怎么回应）。

    2026-10-15（東ボース采集点实机事故）：giftbox 表里有大量**空壳行**
    （行存在但无任何槽位，全表 935 个）——以前 open_giftbox_into 对空壳也
    返回"已处理"，同名 itemdrop 里的真掉落被整行挡住（salvage 70001：
    giftbox 70001 空壳 / itemdrop 70001 有 10 条材料，实机"采集没东西"）。
    现在：空壳 giftbox 不当成交，先让 itemdrop 试；itemdrop 也没内容才把
    空壳当"已处理（空）"返回——**其余所有既有语义不变**（非空礼盒照旧）。
    """
    gid = int(gid)
    out = {"currency": {}, "items": {}, "roles": {}}
    gb_handled = False
    if force in (None, 1) and open_giftbox_into(gid, out):
        gb_handled = True
        if out["currency"] or out["items"] or out["roles"]:
            return out
    if force in (None, 0) and roll_itemdrop_into(gid, out) is not None:
        return out
    if gb_handled:
        return out
    return None


def result_summary(res):
    """给日志用的一行摘要。"""
    if res is None:
        return "(无内容)"
    parts = []
    for t, n in sorted(res["currency"].items()):
        parts.append("%s x%d" % (_CUR.get(t, "货币%s" % t), n))
    for i, n in sorted(res["items"].items()):
        parts.append("%s x%d" % (item_name(i), n))
    for r, n in sorted(res["roles"].items()):
        parts.append("角色 %s x%d" % (r, n))
    return "、".join(parts) if parts else "(空)"


def merge_into(totals, res, mult=1):
    for k in totals:
        for key, n in (res.get(k) or {}).items():
            totals[k][key] = totals[k].get(key, 0) + int(n) * int(mult)


# ---------------------------------------------------------------------------
# 发放（带副作用：入账 + 推送）
# ---------------------------------------------------------------------------

def grant_result(conn, res, tag=""):
    """把一份解析结果发到玩家账上（货币/物品/角色）。"""
    if not res:
        return
    import currency as C
    import items as IT
    for ctype, n in (res.get("currency") or {}).items():
        if n:
            C.grant(conn, ctype, n)
    for iid, n in (res.get("items") or {}).items():
        if n:
            # 2026-10-15：不再显式传 bp——交给 items.grant 的语境判定：
            # 探索地内获得 → リュック(2)（通关自动搬回），其余 → 倉庫。
            # （显式 bp 会让探索中奖励绕过"探险中→リュック"，副本背包里看不到。）
            IT.grant(conn, iid, n)
    roles = res.get("roles") or {}
    if roles:
        import player_data as PD
        gained = []
        for rid, n in roles.items():
            rid = int(rid)
            for _ in range(max(0, int(n))):
                if PD.grant_role(conn, rid):
                    if rid not in gained:
                        gained.append(rid)
                else:
                    # 已拥有 → 複製体（与邮件/抽卡/战斗掉落同一语义）。
                    # 旧实现只调 grant_role，第二次起返回 False 被吞：
                    # 礼盒里「ゴールドみっしぃ★3 ×20」只会到账 1 只。
                    PD.add_role_dupe(conn, rid)
                    if rid not in gained:
                        gained.append(rid)
        if gained:
            import handlers as H
            H.push_role_sync(conn)
            try:
                H.push_level_sync(conn)      # 複製体也要等级实体
            except Exception:
                pass
    if tag:
        _log("> [奖励/%s] %s" % (tag, result_summary(res)))


def settle_pending_giftboxes(conn):
    """一次性迁移：把老档 pending_giftboxes 积压的礼盒全部补发（发完清空）。

    2026-10-11：design.exec_trigger 的礼盒动作历史上只入队不发放（全库无
    消费者）——用户实机 31 个任务/训练礼盒（1000101…1041013，含「アーツに
    ご注意」的 1041013：セプチウム×5 / 妨害石英 / シェラザードの推薦状×5）
    全没到账。修复后新触发直接发放；这里把积压的补上。
    幂等：发完把队列清空；重复调用（每次同步都会跑）无残留就秒返回。
    """
    pend = conn.state.get("pending_giftboxes")
    if not pend:
        if pend is not None:
            conn.state["pending_giftboxes"] = []
        return 0
    n = 0
    for gid in list(pend):
        try:
            res = resolve_group(int(gid))
            if res is None:
                _log("! [礼盒迁移] %s 查无内容，跳过" % gid)
                continue
            grant_result(conn, res, tag="礼盒迁移%s" % gid)
            n += 1
        except Exception as e:
            _log("! [礼盒迁移] %s 失败：%s" % (gid, e))
    conn.state["pending_giftboxes"] = []
    return n


# ---------------------------------------------------------------------------
# 容器鉴定（未鉴定袋 bp=6）
# ---------------------------------------------------------------------------

def grant_all_itemdrop_into(gid, out):
    """itemdrop 池 gid：**全条目发放**（鉴定路径用）。

    2026-10-12 深夜9（用户："原木破片鉴定的材料有点少——3 种只鉴定出 4 个
    低稀有度物品"）：设计行本身就是一个"可获得内容清单"（每条目 type/item/
    amount，无权重），客户端奖励预览 UI SetUIItemByDrop(反编译 213800) 也是把
    ItemDic 全部条目当内容列出来；原木の破片 的 5 条目（ルビー+セピア材×4）
    每个都该给。⚠️ 保守起见只用于鉴定路径——战斗掉落/破坏箱仍走
    roll_itemdrop_into 单抽（那些之前实机验证过，不动）。
    返回 True/None（无行/空行）。
    """
    row = drop_row(gid)
    if not row:
        return None
    slots = _slots(row, "_type", "_item", "_amount")
    if not slots:
        return None
    for t, i, a in slots:
        _add(out, t, i, a)
    return True


def _is_stone_item(iid):
    row = item_row(iid) or {}
    return int(row.get("_class") or 0) == 16


def _is_starstone_pool(gid, depth=0):
    """该 itemdrop 是否整池都是星石（含 type=4 嵌套池）。

    ★NメディカルクオーツBOX 鉴定必须是**随机 1 颗**，不是"全条目发放"——
    属性箱（28136 等）直接列 13 颗，通用箱（28201-28207）是 7 个 type=4
    子池（每元素一池）。2026-10-18 用户实机：旧实现把 type=4 整块忽略，
    日志 `★6メディカルクオーツBOX x1 -> (空)`。
    """
    if depth > 2:
        return False
    row = drop_row(gid)
    if not row:
        return False
    slots = _slots(row, "_type", "_item", "_amount")
    if not slots:
        return False
    for t, i, a in slots:
        if t == 4:
            if not _is_starstone_pool(i, depth + 1):
                return False
        elif t != 2 or not _is_stone_item(i):
            return False
    return True


def roll_star_pool_into(gid, out, depth=0):
    """星石池：type=4 先随机选子池，再从最终池里随机抽 1 颗。"""
    row = drop_row(gid)
    if not row:
        return None
    slots = _slots(row, "_type", "_item", "_amount")
    if not slots:
        return None
    nested = [(t, i, a) for t, i, a in slots if t == 4]
    if nested:
        t, i, a = random.choice(nested)
        return roll_star_pool_into(i, out, depth + 1)
    direct = [(t, i, a) for t, i, a in slots if t == 2]
    if not direct:
        return None
    t, i, a = random.choice(direct)
    _add(out, 2, i, 1)
    return (2, i, 1)


def identify_container(iid):
    """单个容器物品 -> 结果 dict；不是容器返回 None。"""
    row = item_row(iid) or {}
    if int(row.get("_class") or 0) != 8:
        return None
    p1 = int(row.get("_param1") or 0)
    p2 = int(row.get("_param2") or 0)
    if not p1:
        return None
    # 2026-11-02 审计：设计里存在 46 个「容器行指向不存在的池」的旧数据
    # （鉱石の欠片Ⅴ/Ⅵ、秘宝系等，当前不可获得）。以前会返回空结果并在
    # identify_all 里把整叠吞掉；现在返回 None → 容器保留，避免误删。
    if drop_row(p1) is None and gift_row(p1) is None:
        return None
    out = {"currency": {}, "items": {}, "roles": {}}
    # 星石箱（メディカルクオーツBOX）：随机 1 颗，先于通用"全条目发放"
    if _is_starstone_pool(p1):
        roll_star_pool_into(p1, out)
        return out
    if p2 == 1:                 # giftbox 型
        if open_giftbox_into(p1, out):
            return out
        if grant_all_itemdrop_into(p1, out):
            return out
        return out
    # p2=0：itemdrop 型
    # 2026-11-01（用户第 5 条「鉴定BOX后没有道具」）：锻造/未鉴定武器防具箱的
    # 池**整池都是 type=4 子池**（例 320-325 → 97001-97006），旧实现走
    # grant_all → _add 不认识 type4 → 鉴定结果为空。设计备注实锤
    # 「鑑定したらランダムで～一本/一個」（item 320/321…）；
    # 同理 direct 池里备注带「ランダム」的（材料箱/上級刀剣パック…）也只该
    # 出 1 个。备注不含「ランダム」的清单型池（原木の破片等）才是"全条目"。
    slot_list = _slots(drop_row(p1) or {}, "_type", "_item", "_amount")
    note = ""
    try:
        import design as _DG
        note = _DG.text(row.get("_note1")) or ""
    except Exception:
        note = ""
    if "ランダム" in note or any(t == 4 for t, _i, _a in slot_list):
        if roll_itemdrop_into(p1, out) is not None:
            return out
    elif grant_all_itemdrop_into(p1, out):
        return out
    # 空行兜底 giftbox
    if open_giftbox_into(p1, out):
        return out
    return out


def identify_all(conn):
    """把 remains 袋里所有容器全部鉴定。

    返回 (IdentifyDatas json dict, 日志行)；没有可鉴定的返回 (None, None)。
    """
    import items as IT
    remains = IT.bp_list(conn, 6)
    if not remains:
        return None, None
    totals = {"currency": {}, "items": {}, "roles": {}}
    lines = []
    for rec in remains:
        iid = int(rec["id"])
        amt = max(1, int(rec["amount"]))
        # ★ 2026-11-02 用户："怎么刚才能鉴定3把相同的武器出来"
        #   旧实现只调用一次 identify_container()，再按数量 mult=amt 放大：
        #   一叠 3 个随机武器箱会得到「同一样东西 ×3」。随机池必须**每个
        #   箱子各滚一次**；固定清单型箱子重复滚结果相同，语义不变。
        got = {"currency": {}, "items": {}, "roles": {}}
        first = identify_container(iid)
        if first is None:
            _log("! [鉴定] item %s 不是未鉴定容器或没有掉落池，跳过（保留）"
                 % iid)
            continue
        merge_into(got, first)
        for _ in range(amt - 1):
            once = identify_container(iid)
            if once is not None:
                merge_into(got, once)
        merge_into(totals, got)
        lines.append("  %s x%d -> %s" % (item_name(iid), amt, result_summary(got)))
        IT.remove(conn, iid, None)      # 全部拿掉（None = 整叠）
    if not lines:
        return None, None
    grant_result(conn, totals, tag="鉴定")
    payload = {"identify": {
        "item": {str(k): v for k, v in totals["items"].items()},
        "currency": {str(k): v for k, v in totals["currency"].items()},
        "role": {str(k): v for k, v in totals["roles"].items()},
    }}
    return payload, lines


# ---------------------------------------------------------------------------
# 角色等级 / 战斗奖励
# ---------------------------------------------------------------------------

def role_level(conn, rid, uid=None):
    """角色当前 (lv, xp) —— **按实例（uid）记账**，钳制到该 role level 组的
    [lvMin, lvMax]。

    2026-10-12 深夜7（用户："重复的リィシャ不应该是复制体，应该要算单独的
    个体，不能我升级一个其他全部升级"）：原来 role_lv 按 **rid** 记账 ——
    ×N 召集/邮件发的複製体与本体共享同一条等级记录（练一个全练）。改成按
    **实例 uid** 记账：本体 "role-local-<rid>"（覚醒变身走 role_uid_override
    仍同一串）、複製体 "role-local-<rid>#<serial>" 各记各的。
    老档兼容：uid == 本体 uid 且没有 uid 键时回退读旧 rid 键（写回时迁移）。

    ★ 固定档级组钳制（2026-10-11）：Level.CalcNewLv 的 xpCapLookup 键域 =
    [LvMin, LvMax]，越界 KeyNotFoundException——固定档角色（501 组
    lvMin=lvMax=30）没钳制时点训练面板必炸。
    """
    import player_data as PD
    rid = int(rid)
    try:
        base = PD.base_uid_of(conn, rid)
    except Exception:
        base = str(rid)
    key = uid or base
    st = conn.state.get("role_lv") or {}
    rec = st.get(key)
    if rec is None and key == base:
        rec = st.get(str(rid))      # 老档：rid 键（旧共享模型）
    rec = rec or {}
    lv = int(rec.get("lv") or 1)
    xp = int(rec.get("xp") or 0)
    row = role_row(rid) or {}
    curve = level_curve(row.get("_levelGroup"))
    if curve:
        lv_min = int(curve.get("lv_min") or 1)
        lv_max = int(curve.get("lv_max") or lv_min)
        if lv < lv_min:
            lv = lv_min
        elif lv > lv_max:
            lv = lv_max
    return lv, xp


_LEVEL_CURVE = {}


def level_curve(level_group):
    """role._levelGroup -> {"lv_max", "cap"(lv)->xp_cap, "auto"(lv)->bool}。

    客户端 DesignLevelRow.OnParsed：lv 的 ival 行 = level_ival[ival_id_start
    + (lv - lv_min)]。查不到返回 None。
    """
    lg = int(level_group or 0)
    if not lg:
        return None
    if lg in _LEVEL_CURVE:
        return _LEVEL_CURVE[lg]
    row = _t("level").get(str(lg))
    curve = None
    if row:
        lv_min = int(row.get("_lvMin") or 1)
        lv_max = int(row.get("_lvMax") or 1)
        start = int(row.get("_ivalIdStart") or 0)
        ivals = _t("level_ival")

        def _cap(lv, start=start, lv_min=lv_min, ivals=ivals):
            r = ivals.get(str(start + (int(lv) - lv_min)))
            return int((r or {}).get("_xpCap") or 0)

        def _auto(lv, start=start, lv_min=lv_min, ivals=ivals):
            r = ivals.get(str(start + (int(lv) - lv_min)))
            return bool((r or {}).get("_lvAutoUpdate"))

        curve = {"lv_max": lv_max, "lv_min": lv_min, "cap": _cap, "auto": _auto}
    _LEVEL_CURVE[lg] = curve
    return curve


# ---------------------------------------------------------------------------
# ミッシィ（みっしぃ）训练/素材特殊效果（2026-10-12 深夜7，设计说明文实锤）
# ---------------------------------------------------------------------------
# role_model_info._comment 原文（猫角色的说明文）+ 表行：
#   21 バイオレット(紫): 训练素材 → HP・STR・DEF 之一的**潜在力**上升
#        role 行 _attrBonusGroup=2 → role_attribute_bonus 行2：骰 1 次、
#        属性 [2,6,7]、每骰 +1 点
#   31 サクラ(樱/粉): → EP・ATS・ADF 之一   _attrBonusGroup=3 → 行3 [4,8,9]
#   41 アクア(水蓝): 满足习得条件 → 学指令战技；已习得/不满足 →
#        **30%** 概率战技等级 +1（用户记的 20% 与设计文不符，照表取 30%）
#   91 グレン(红莲/红): 训练素材 → 战技等级上升（说明文无概率 = 必升）
#   （63 ゴールド / 66 シルバー = 经验大戶，role_training XP 已实装）
# 潜在力 = role 载荷 "attr_bonus" {RoleAttribute: 点数}：客户端按
# attribute_up 行（growValue 2.0/点）加到属性、面板显示 "+N"。
# 战技等级 = 技能 id 沿 skill._nextLevel 链升级（服务器 craft_data 下发，
# 客户端 PanelCraftUpgrade 在训练/覚醒后 diff 播动画）。
# 每只猫**各自独立判定**（一次喂 5 只 = 5 次独立 roll，用户口径一致）。
_MISHI_ATTR = {21: [2, 6, 7], 31: [4, 8, 9]}   # 紫 / 樱：随机潜在力
_MISHI_CRAFT = {91: 1.0, 41: 0.30}             # 红 / 蓝：战技升级概率

import random as _RND                          # 测试可替换（注入确定性）

_CRAFT_CHAINS = None


def _skill_chains():
    global _CRAFT_CHAINS
    if _CRAFT_CHAINS is None:
        import json
        import os
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "skill_chains.json"), encoding="utf-8") as f:
                _CRAFT_CHAINS = json.load(f)
        except (OSError, ValueError):
            _CRAFT_CHAINS = {}
    return _CRAFT_CHAINS


_CRAFT_LEARN = None


def _craft_learn():
    global _CRAFT_LEARN
    if _CRAFT_LEARN is None:
        import json
        import os
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "craft_learning.json"), encoding="utf-8") as f:
                _CRAFT_LEARN = json.load(f)
        except (OSError, ValueError):
            _CRAFT_LEARN = {}
    return _CRAFT_LEARN


def attr_bonus_of(conn, uid):
    """角色实例的潜在力账 {str(attrId): 点数}（per-uid，複製体各自独立）。"""
    st = conn.state.setdefault("role_attr_bonus", {})
    return st.setdefault(uid, {})


def craft_upgrade_once(conn, base_rid):
    """给基础角色升 1 级"随机一个战技"。

    候选 = 该角色**能看见的**战技（复刻客户端 Craft.GetCrafts 的条件过滤，
    反编译 L338647 + CheckCraftLearning L338591）：
      学习行条件 CraftLearningCond：1=Rarity（rarity>=param）、
      3=Aura（该技能组已在服务器列表里，learned=true 时要求 contains）、
      4=Avatar（role._avatarId == param —— リィシャ系 36/43 行都是
      avatar=62101 的制服专属，不过滤就会升到"看不见的技能"→ 训练面板
      的 PanelCraftUpgrade diff 为空 → 播不出动画，实机"红猫后面吃没效果"）、
      5=Equipment（mock 无装备组数据，保守跳过该行）；
      行 → 列表当前 id 用 GetLearningSkill 同款映射（同 skillGroup 找列表条目）。
    被选中的当前 id 沿 _nextLevel 换成下一级；记 conn.state["craft_swap"]
    （player_data.craft_data 重建时应用）。返回新 skill id（0=没有可升的）。
    """
    import player_data as PD
    # ⚠️ 用 role_advance.json 的导出行（design.py 的 role 表是子集，没有
    # _craftGroup；导出行的键 = craft_group/rarity/avatar_id）
    ra = _ra_role(base_rid)
    g = int(ra.get("craft_group") or 0)
    rar = int(ra.get("rarity") or 0)
    avatar = int(ra.get("avatar_id") or 0)
    if not g:
        return 0
    server = [int(x) for x in (PD.craft_data(conn).get(str(g)) or {})
              .get("crafts") or []]
    chains = _skill_chains()

    def grp_of(s):
        return int((chains.get(str(s)) or {}).get("grp") or s)

    def contains(lst, sk):
        gs = grp_of(sk)
        return any(grp_of(x) == gs for x in lst)

    cands = []
    seen_g = set()
    for row in (_craft_learn().get(str(g)) or []):
        try:
            sk = int(row[0])
        except (TypeError, ValueError):
            continue
        ok = True
        for i in (1, 2, 3):
            c = int(row[i * 2 - 1])
            p = int(row[i * 2])
            if c == 1 and rar < p:
                ok = False
            elif c == 3 and not contains(server, sk):
                ok = False              # Aura：需已持有
            elif c == 4 and avatar != p:
                ok = False              # Avatar：装扮条件（本命过滤）
            elif c == 5:
                ok = False              # Equipment：无法核对 → 跳过
        if not ok:
            continue
        gs = grp_of(sk)
        if gs in seen_g:
            continue
        seen_g.add(gs)
        # 行 → 列表当前 id（GetLearningSkill 兜底：列表里没有则该行显示自身
        # 的 id，但升级只能改列表条目 → 无条目就没有可升项）
        cur = None
        for s in server:
            if grp_of(s) == gs:
                cur = s
                break
        if cur is None:
            continue
        nxt = int((chains.get(str(cur)) or {}).get("next") or 0)
        if nxt:
            cands.append((cur, nxt))
    if not cands:
        return 0
    s0, n0 = cands[_RND.randint(0, len(cands) - 1)]
    sw = conn.state.setdefault("craft_swap", {})
    gm = sw.setdefault(str(g), {})
    key = None
    for k, v in gm.items():
        if int(v) == s0:
            key = k       # 同一技能升第 2 次：覆写已链到的键
            break
    gm[key or str(s0)] = int(n0)
    return int(n0)


# ---------------------------------------------------------------------------
# 熟練度訓練（panel_training 教官選択 → Confirm；S_ROLE cmd 261）
# ---------------------------------------------------------------------------
# 客户端协议（PlayerRole.TrainRole 反编译）：
#   C→S `PlayerRoleServerCmd(261, null, [基础角色uid, 被消耗uid...])`；
#   S→C `RoleRpcClientCmd.TrainRole=517`，u32[1][0]==1 = 成功（面板播结果 FX）。
# 经验/米拉按 design `role_training` 表（被消耗角色的 training_group + 当前 lv
# → xp / currency_amount）求和——与客户端 CalcTrainingResult 同表同式
# （不含 PlayerBonus 加成，离线档没有 bonus 系统）。
# 玩法：被消耗角色从账号移除（含队伍），基础角色得经验（会升级）；
# 素材是ミッシィ时另有效果（见上：潜在力/战技升级）。
_ROLE_TRAINING = None


def _role_training():
    global _ROLE_TRAINING
    if _ROLE_TRAINING is None:
        import json
        import os
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "role_training.json"), encoding="utf-8") as f:
                _ROLE_TRAINING = json.load(f)
        except (OSError, ValueError):
            _ROLE_TRAINING = {"rows": {}, "groups": {}}
    return _ROLE_TRAINING


_ROLE_ADVANCE = None

# 必要素材数 = GetAdvancingConsumableCount(rarity)（反编译 L340931）：
# N=1 HN=2 R=3 SR=4 SSR/UR/LE=5。客户端只作显示（"必要数"），实际选几个
# 由玩家定；这里按"至少 1"放行，全收下（原版服务端语义不可考）。
_RARITY_MATS = {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 5, 7: 5}


def _role_advance_data():
    global _ROLE_ADVANCE
    if _ROLE_ADVANCE is None:
        import json
        import os
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "role_advance.json"), encoding="utf-8") as f:
                _ROLE_ADVANCE = json.load(f)
        except (OSError, ValueError):
            _ROLE_ADVANCE = {"roles": {}, "upgrades": {}, "costs": {}}
    return _ROLE_ADVANCE


# ---------------------------------------------------------------------------
# 着替（衣装切换）/ 衣装強化 —— 2026-10-12 深夜（用户："着替功能里不能换装"）
# ---------------------------------------------------------------------------
# 机制（反编译 UIAvatarMenu L182697 / CalcAvatarAdvancingResult L340718）：
#   * 装扮系列 = 同 roleGroup 的一族角色行；每行带 AvatarId（装扮 id，
#     如 62101=制服・リーシャ、6601=普通リーシャ）、AvatarSwitchGroup
#     （可互换档位 = 同稀有度+同覚醒深度，如 6★ 普通 6606 与 6★ 制服 62106
#     都是 sg 6606；覚醒一次后进入 sg 6607 档），AvatarLvMax（衣装強化上限）。
#   * 换装面板列出 AvatarLookUp[group][sg] 里**全部**装扮（没到手的显示锁定
#     _level<0）；"能不能换"= 角色载荷 role.Avatar 字典里有没有目标 avatarId
#     （值 = 该装扮的衣装等级，参与属性加成 AvatarBonus 行 GetAttrs(lv)）。
#   * 点"変更"→ 客户端 ChangeRoleAvatar 发 cmd 270 [avatarID]+[uid]，
#     等 528（AvatarChanging，strargs[0]=uid）→ 面板立即 GetRole(uid) 重读
#     → **服务端必须先推同步再回 528**。
#   * 服务端语义：同一个人换件衣服 —— 角色 id 换成该档位查表的目标 roleID，
#     uid/等级/导力器全部保留（_transform_role keep_level=True）。
#   * 衣装強化（262 type=3）：素材 = role._avatarUpgradeRoles（62106→'62135'），
#     requiredCount=1，chance=行 _chance（30101=100 必成），米拉 = _cost；
#     成功后该装扮的衣装等级 +1（封顶 AvatarLvMax），角色 id 不变。


def _ra_role(rid):
    return (_role_advance_data().get("roles") or {}).get(str(int(rid))) or {}


def is_same_character(rid_a, rid_b):
    """同名角色判定（2026-11-01 用户裁定原版规则 3）。

    本体 / 複製体 / 不同衣装 / 不同稀有度档都算**同一个角色** —— 以
    `role_advance.json` 的 `role_group` 为准（同组即同名）。
    role_group=0 的行（14191 行里有 9895 行没有组数据）只认同 rid，
    避免把一大堆 0 组角色误判成同名。

    原版规则（雛鳥ブログ + 游戏内说明 4092/4048/2000501）：
      同キャラでの訓練・覚醒・究極覚醒はレインボー・グレン・クロガネを
      同時に使うのと同効果 = 覚醒 100% 成功 + クラフトレベル +1 +
      究極覚醒の素材にできる。
    """
    a = int(rid_a)
    b = int(rid_b)
    if a == b:
        return True
    ga = int(_ra_role(a).get("role_group") or 0)
    return bool(ga) and ga == int(_ra_role(b).get("role_group") or 0)


def avatar_id_of(rid):
    """角色的装扮 id（0 = 无装扮系统）。"""
    return int(_ra_role(rid).get("avatar_id") or 0)


def avatar_switch_group_of(rid):
    """角色的可互换档位组（0 = 无）。"""
    return int(_ra_role(rid).get("avatar_switch_group") or 0)


def avatar_lv_max_of(rid):
    return int(_ra_role(rid).get("avatar_lv_max") or 0)


def avatar_upgrade_roles_of(rid):
    return set(int(x) for x in (_ra_role(rid).get("avatar_upgrade_roles") or []))


def avatar_switch_target(conn, rid, avatar_id):
    """着替查表：AvatarLookUp[group][sg(rid)][avatarID] -> 目标 roleID（0=无）。"""
    rid = int(rid or 0)
    row = _ra_role(rid)
    grp = int(row.get("role_group") or 0)
    sg = int(row.get("avatar_switch_group") or 0)
    if not (grp and sg and avatar_id):
        return 0
    look = (_role_advance_data().get("avatar_lookup") or {})
    return int((((look.get(str(grp)) or {}).get(str(sg)) or {})
                .get(str(int(avatar_id))) or 0))


def avatar_owned(conn, rid, avatar_id):
    """账号是否"拥有"该装扮。客户端判定 = 角色载荷 role.Avatar 字典里有没有
    这个 avatarId；role_def 与这里都走 player_data.avatar_ids_of_group
    （已拥有角色 ∪ 装扮收藏账 avatar_unlock —— 着替换走的装扮 id 不丢）。"""
    import player_data as PD
    row = _ra_role(rid)
    grp = int(row.get("role_group") or 0)
    if not grp or not avatar_id:
        return False
    return int(avatar_id) in PD.avatar_ids_of_group(conn, grp)


def advance_role(conn, base_uid, consume_uids, atype=1, roll=None):
    """覚醒/昇格结算（S_ROLE cmd 262 → 回 518）。返回 (成功?, 摘要行)。

    协议与语义（反编译 RoleAdvancingType L339316 / CalcNormalAdvancingResult
    L340638 / AdvanceRole L340200 / HandleServerAdvanceRole L339868）：
      * type 1=Normal：base 满级且 role._next != 0 → 成功变身为 _next 角色；
        素材=**同稀有度**角色；成功率 = upgrade 行 _chance + Σ素材加成
        （素材同 role_group 或 _catalyst bit1 → +素材的 _upgradeBonusChance），
        封顶 100；米拉 = upgrade 行 _cost → cost 表 _currType=16 的行。
      * type 2=Special：素材限 role._specialUpgradeRoles；变身 _specialNext
        （_specialNext == base 时是"再诞生"[等级回 LvMax 循环]）。
      * 素材无论成败一律消耗（挑战制的原版语义；成功再扣变身逻辑）。
    2026-10-12 用户实机：点了覚醒没回包一直 loading（我们没处理 262）。
    roll 参数仅供自测注入（None = random）。
    """
    import currency as C
    import random as _rnd
    import player_data as PD
    d = _role_advance_data()
    roles_t = d.get("roles") or {}
    idx = PD.uid_index(conn)
    bi = idx.get(base_uid)
    if not bi:
        return False, "基础角色无效"
    base_rid = int(bi[0])
    rb = roles_t.get(str(base_rid)) or {}
    if not rb:
        return False, "role %s 不在表内" % base_rid
    av_id = 0
    av_lvmax = 0
    if atype == 3:
        # 衣装強化：给"当前装扮"的衣装等级 +1（角色 id 不变）。
        # 素材 = role._avatarUpgradeRoles（62106→'62135'），必要数 1；
        # chance = avatar_upgrade_request 行 _chance（30101=100 必成）；
        # 米拉 = 同一行的 _cost。封顶 role._avatarLvMax。
        av_id = int(rb.get("avatar_id") or 0)
        av_lvmax = int(rb.get("avatar_lv_max") or 0)
        nxt = 0
        req = int(rb.get("avatar_upgrade_request") or 0)
        allow = set(int(x) for x in (rb.get("avatar_upgrade_roles") or []))
        if not av_id or not av_lvmax or not req or not allow:
            return False, "role %s 不可衣装強化（装扮/请求缺失）" % base_rid
        cur_av = int((conn.state.get("avatar_lv") or {}).get(str(av_id)) or 0)
        if cur_av >= av_lvmax:
            return False, "衣装等级已满（%s/%s）" % (cur_av, av_lvmax)
    elif atype == 2:
        nxt = int(rb.get("special_next") or 0)
        req = int(rb.get("special_upgrade_request") or 0)
        allow = set(int(x) for x in (rb.get("special_upgrade_roles") or []))
    else:
        nxt = int(rb.get("next") or 0)
        req = int(rb.get("upgrade_request") or 0)
        allow = None
    if (atype != 3 and not nxt) or not req:
        return False, "role %s 不可覚醒（next/请求缺失）" % base_rid
    up = (d.get("upgrades") or {}).get(str(req)) or {}
    # 等级门槛（upgrade 行 condition1=1 → lv >= param1；客户端也这么卡）
    if int(up.get("condition1") or 0) == 1 and int(up.get("param1") or 0):
        lv, _xp = role_level(conn, base_rid, base_uid)
        if lv < int(up.get("param1") or 0):
            return False, "等级不足（%s/%s）" % (lv, up.get("param1"))
    # 素材校验：Normal = 同稀有度；Special = 客户端 IsSpecialConsumable 同款：
    #   ① 素材 id ∈ special_upgrade_roles，**或**
    #   ② 同 role_group 且双方 _specialUpgradeMaterialRank != 0 且
    #      base 的 rank >= 素材的 rank
    # ⚠️ 2026-10-12 深夜实锤：原来只实现了①——用户拿 6606（普通リィシャ★6）/
    # 62106（制服リィシャ★6）（组 6601、rank 1）当究极觉醒素材被错拒成
    # "究极觉醒失败"（客户端明明放行）。与用户口径一致：究极觉醒 = 必成
    # （chain 各行 _chance 全 100），卡的只是素材/米拉。
    mats = []
    seen = set()
    for u in consume_uids:
        info = idx.get(u)
        if not info or u == base_uid or u in seen:
            continue
        rid = int(info[0])
        rc = roles_t.get(str(rid)) or {}
        if atype == 3:
            # 衣装強化素材：客户端 IsAvatarConsumable = id∈_avatarUpgradeRoles
            if rid not in allow:
                continue
        elif atype == 2:
            # 究極覚醒素材（客户端 IsSpecialConsumable + 2026-11-01 原版规则）：
            #   ① 素材 id ∈ special_upgrade_roles；
            #   ② 同 role_group 且双方 rank 有效、base rank >= 素材 rank；
            #   ③ **同名角色 = 黑铁咪西**：本体/複製体/不同衣装都能直接当
            #      素材，不再看 rank（黑猫效果）。
            if rid not in allow:
                b_rank = int(rb.get("special_upgrade_material_rank") or 0)
                m_rank = int(rc.get("special_upgrade_material_rank") or 0)
                same_name = is_same_character(rid, base_rid)
                same_group = (int(rc.get("role_group") or 0)
                              == int(rb.get("role_group") or 0))
                if not same_name and not (same_group and b_rank and m_rank
                                          and b_rank >= m_rank):
                    continue
        elif int(rc.get("rarity") or 0) != int(rb.get("rarity") or 0):
            continue
        seen.add(u)
        mats.append((u, rid))
    if atype == 3:
        mats = mats[:1]          # 必要数 1（CalcAvatarAdvancingResult）
    if not mats:
        return False, "素材无效/为空"
    # 同名素材（2026-11-01 原版规则）：訓練/覚醒/究極覚醒 里用本体、複製体、
    # 不同衣装当素材都算「同名角色」，同时获得
    #   彩虹咪西（覚醒 100% 成功）+ 红猫（战技等级 +1）+ 黑猫（可当究極覚醒素材）。
    same_mats = ([] if atype == 3
                 else [(u, rid) for u, rid in mats
                       if is_same_character(rid, base_rid)])
    # 米拉
    costrow = (d.get("costs") or {}).get(str(up.get("cost") or 0)) or {}
    mira = 0
    for t, a in costrow.get("curr") or []:
        if int(t) == 16:
            mira = int(a)
    if mira and not C.can_pay(conn, [(16, mira)]):
        return False, "米拉不足（需 %s）" % mira
    # 成功率
    chance = int(up.get("chance") or 0)
    for _u, rid in mats:
        rc = roles_t.get(str(rid)) or {}
        if (int(rc.get("role_group") or 0) == int(rb.get("role_group") or 0)
                or (int(rc.get("catalyst") or 0) & 1)):
            chance += int(rc.get("upgrade_bonus_chance") or 0)
    # 彩虹咪西效果：只要素材里有同名角色，覚醒成功率固定 100%。
    if atype != 3 and same_mats:
        chance = 100
    chance = max(0, min(100, chance))
    # 消耗：素材 + 米拉（成败都扣）
    for u, rid in mats:
        PD.consume_role_instance(conn, rid, u)
    if mira:
        C.spend(conn, [(16, mira)])
    r = _rnd.randint(1, 100) if roll is None else int(roll)
    ok = r <= chance
    detail = ("type=%s base=%s mats=%s chance=%s%% roll=%s mira=%s"
              % (atype, base_rid, [u for u, _r in mats], chance, r, mira))
    if not ok:
        _log("! [覚醒] 失败 %s" % detail)
        return False, detail
    if atype == 3:
        alp = conn.state.setdefault("avatar_lv", {})
        alp[str(av_id)] = min(int(alp.get(str(av_id)) or 0) + 1, av_lvmax)
        _log("> [衣装強化] 成功 %s -> avatar %s lv %s"
             % (detail, av_id, alp[str(av_id)]))
        return True, detail
    _transform_role(conn, base_rid, nxt, base_uid=base_uid)
    # 红猫效果：每只同名素材在**成功时**让战技等级 +1（与训练同款必升）。
    # 3,506 组 next/special_next 前后 craft_group 全部相同，所以用变身后的
    # nxt 取组与旧形态等价；再誕生（nxt == base_rid）也走这里。
    same_notes = []
    for _u, rid in same_mats:
        sk = craft_upgrade_once(conn, nxt)
        if sk:
            same_notes.append("%s 战技升级 -> skill %s" % (rid, sk))
        else:
            same_notes.append("%s 战技无可升级项" % rid)
    if same_notes:
        _log("> [覚醒] 同名素材效果：%s" % "；".join(same_notes))
    # 2026-10-27 用户第 2 条：新人訓練 48「キャラクター覚醒をする」需要
    # cum_awaken≥2，旧版覚醒成功没有计数点。衣装強化（type=3）不算覚醒。
    try:
        import achv as _A
        _A.bump(conn, "cum_awaken", 1)
    except Exception:
        pass
    _log("> [覚醒] 成功 %s -> role %s（cum_awaken +1）" % (detail, nxt))
    return True, detail


def _transform_role(conn, old_rid, new_rid, keep_level=False, base_uid=None):
    """覚醒成功：旧形态 → 新形态（角色 id 置换；uid 保留！）。

    ⚠️ **uid 必须保留为旧形态的 uid**（2026-10-12 深夜实机修"覚醒完成以后
    界面卡死"）：客户端成功后用 `_oldBaseRole.uid` 回查新形态
    （PanelAdvancing.OnFxFinished → GetRole(_oldBaseRole.uid) →
    panel_craftupgrade / SetUpgradedBaseRole；实机 output_log：
    `role role-local-62105 counld not be found` → NRE → 面板卡死）。
    原版语义：变身的"人"没变，uid 是身份、id 才是形态。
    做法：role_uid_override[新rid] = 旧 uid（role_instances/roles_payload/
    h_level/team_order 全部走覆写）。

    `base_uid` = 本次覚醒/着替面板真正选中的实例 uid（缺省 = 本体代表 uid）。
    2026-11-01：玩家可以拿**複製体**当觉醒基座（如 #100 Lv30），客户端成功后
    仍用那个实例 uid 查新形态；因此必须用请求里的 base_uid，而不是只按 rid
    取代表 uid。

    - 出战/替补列表里的旧 id 原地替换成新 id（同一个人换了个形态）；
    - 複製体改挂到新 rid（uid 字符串沿用——客户端只把它当不透明键）；
    - **specialNext == 自己（再誕生）**：形态不变，不能从 roles_owned 移除，
      也不能把同一 uid 再并进複製体（否则客户端的 RolePool 里角色消失 /
      uid 重复 → GetRole 找不到 → 觉醒面板 NRE）。
    - 等级账：覚醒（keep_level=False）新形态从它自己等级组的 LvMin 起步
      （specialNext==自己 的"再诞生"例外：直接回该组 LvMax）；
      着替（keep_level=True）等级原样搬过去（按新形态组钳制）；
    - 旧形态导力器槽里的石英**还回背包展示**（push_bag_mirror add=True，
      否则类型 2 镜像缺失 = "换了个形态石英看不见了"）。
    """
    import player_data as PD
    old_rid = int(old_rid)
    new_rid = int(new_rid)
    same = (old_rid == new_rid)
    old_uid = str(base_uid or "") or PD.base_uid_of(conn, old_rid)
    old_base_raw = PD._base_uid_raw(conn, old_rid)
    old_gone = str(old_rid) in [str(x) for x in PD.role_base_gone(conn)]
    owned = PD.roles_owned(conn)
    for key in ("deploy", "team_sub"):
        lst = conn.state.get(key)
        if lst:
            conn.state[key] = [new_rid if int(x) == old_rid else x for x in lst]
    already = new_rid in owned
    dupes = PD.role_dupes(conn)
    moved = []
    if not same and str(old_rid) in dupes:
        moved = list(dupes.pop(str(old_rid)))
        if not old_gone:
            # 选中的实例原本是複製体 → 它成为新形态的本体，不能同时留在複製体表。
            if old_uid in moved:
                moved.remove(old_uid)
            # 旧形态剩下的本体实例不能丢，挂到新形态的複製体里。
            if old_base_raw != old_uid and old_base_raw not in moved:
                moved.insert(0, old_base_raw)
        dupes[str(new_rid)] = moved + list(dupes.get(str(new_rid)) or [])
    if same:
        # 「再誕生」：同一形态。必须保留角色归属；不能走下面的 remove 分支。
        if old_rid not in owned:
            owned.append(old_rid)
    else:
        if old_rid in owned:
            owned.remove(old_rid)
        if not already:
            owned.append(new_rid)
            if old_gone:
                # 2026-10-27：旧形态本体已被单独解雇，只剩複製体。它们已经
                # 整批搬到新 rid，不能再给新 rid 设本体 uid（否则 old_uid
                # 同时出现在本体行和複製体行，客户端 RolePool/GetRole 重复）。
                PD.role_uid_override(conn).pop(str(new_rid), None)
                _bgnew = PD.role_base_gone(conn)
                if str(new_rid) not in [str(x) for x in _bgnew]:
                    _bgnew.append(str(new_rid))
            else:
                # 身份延续：新形态继承旧 uid（旧 uid 可能本身就是更早一次变身的覆写）
                PD.role_uid_override(conn)[str(new_rid)] = old_uid
        else:
            # 罕见：用户本来就拥有新形态 → 变身结果作为它的**複製体**并进去，
            # uid 用旧形态的（并进複製体列表，任意字符串 uid 都可）。
            # 旧本体已不存在时 moved 里已经包含 old_uid，不能再加一次。
            if not old_gone:
                if old_uid not in (dupes.get(str(new_rid)) or []):
                    PD.add_role_dupe(conn, new_rid, 1, uid=old_uid)
        PD.role_uid_override(conn).pop(str(old_rid), None)
        _bg = PD.role_base_gone(conn)
        while str(old_rid) in _bg:
            _bg.remove(str(old_rid))
    # 等级账：旧形态条目换到新形态名下。
    #   2026-10-12 深夜修（用户报"究极觉醒结束以后 1 级的リィシャ属性不太对"）：
    #   原来只 pop 旧条目——新形态没有 role_lv 记录 → role_def payload level=1、
    #   属性按 Lv1 算。原版语义（客户端预览 CreateDummyRole(specialNext, LvMin)）
    #   = 覚醒变身从**新形态等级组的 LvMin** 起步（リィシャ系 6★ 就是 30 级）；
    #   着替（keep_level）则连等级一起搬（同一个人换件衣服）。
    st = conn.state.setdefault("role_lv", {})
    # 等级账按**实例 uid** 记账（2026-10-12 深夜7）——変身保留旧 uid，
    # 所以新旧同键：原值取出、换内容写回同一 uid；顺带清老档 rid 键。
    old_rec = st.pop(old_uid, None)
    if old_rec is None:
        old_rec = st.pop(str(old_rid), None)
    curve = level_curve((role_row(new_rid) or {}).get("_levelGroup")) or {}
    if keep_level:
        rec = dict(old_rec or {})
        rec["lv"] = max(int(curve.get("lv_min") or 1),
                        min(int(rec.get("lv") or 1),
                            int(curve.get("lv_max") or 10 ** 6)))
        st[old_uid] = rec
    elif old_rid == new_rid:
        # "再诞生"循环：等级回该组 LvMax
        st[old_uid] = {"lv": int(curve.get("lv_max") or 1), "xp": 0}
    else:
        st[old_uid] = {"lv": int(curve.get("lv_min") or 1), "xp": 0}
    # 装备熟练度账（equip_lv / equip_ovr）按 **rid** 记账（equip.py）。
    # 覚醒/究极觉醒换了形态 = 换 rid；旧实现不搬 → 新形态熟练度从 0 开始
    # （2026-11-01 用户第 1 条："觉醒会不会导致装备熟练度重置"）。
    # 同一个人换形态，强化进度必须延续：
    #   * 旧 rid 的账并到新 rid，同槽取较高值（新形态自己已有的进度不丢）；
    #   * equip_ovr（+9 转生后的后继装备）一并搬；新形态若已有自己的覆盖
    #     则保留，role_def 侧还有 _chain_reaches 过滤，不会串到别的装备链；
    #   * 「再誕生」（old_rid == new_rid）形态不变，不动。
    if not same:
        for key in ("equip_lv", "equip_ovr"):
            d = conn.state.get(key)
            if not isinstance(d, dict):
                continue
            old_vals = d.pop(str(old_rid), None)
            if old_vals is None:
                old_vals = d.pop(old_rid, None)
            if not old_vals:
                continue
            cur_vals = d.get(str(new_rid))
            if not cur_vals:
                d[str(new_rid)] = list(old_vals)
                continue
            n = max(len(cur_vals), len(old_vals))
            merged = []
            for _i in range(n):
                try:
                    _a = int(cur_vals[_i] or 0) if _i < len(cur_vals) else 0
                except (TypeError, ValueError):
                    _a = 0
                try:
                    _b = int(old_vals[_i] or 0) if _i < len(old_vals) else 0
                except (TypeError, ValueError):
                    _b = 0
                merged.append(max(_a, _b))
            d[str(new_rid)] = merged
    # 装扮收藏账（avatar_unlock）：变换走掉的装扮 id 记下来 —— 着替回换时
    # role_def 的 Avatar 字典（客户端换装按钮的唯一门槛）还能查到它。
    avs = conn.state.setdefault("avatar_unlock", [])
    for _r in (old_rid, new_rid):
        _a = avatar_id_of(_r)
        if _a and int(_a) not in [int(x) for x in avs]:
            avs.append(int(_a))
    # 导力器记账**不动**：uid 保留 = "role-local-<old_rid>" 这个键在新形态下
    # 依然是它的（base_uid_of 同一字符串）——装备中的石英继续装备着
    # （同一台導力器、同一个人）。2026-10-12 深夜曾错误地 pop 掉把石英退回
    # 背包 → 用户报"觉醒以后回路全部不见了"；且 _orbment_payload 当时还按
    # 新 rid 拼 key → 客户端导力器页 null 异常（"装备列表错乱"）。
    # 但**导力器 id 可能随形态变化**（role._orbment），客户端登录时的
    # Orbment 条目还是旧 id；标记脏，下一次 h_role 257 后补发 512 同步。
    try:
        PD.mark_orbment_dirty(conn)
    except Exception:
        pass


def train_role(conn, base_uid, consume_uids):
    """结算一次熟練度訓練。返回 (ok, 摘要行)；调用方回 517 / 推 role sync。

    2026-10-12：按**实例**（uid）消耗——指名召集 ×N 会给同名複製体
    （role-local-<rid>#<serial>），5 只同角色素材一次训练全收下（各算一份
    经验）；本体素材被吃时若有複製体自动晋升（见 PD.consume_role_instance）。

    2026-11-01 原版规则（用户裁定）：**同名角色可以当素材**——本体/複製体/
    不同衣装/不同稀有度档都算同一个角色，正常消耗并给经验，且每只同名素材
    触发一次战技等级 +1（= 红猫 91 效果）。旧实现直接 `rid == base_rid`
    跳过，导致「拿本体训练没反应」。
    """
    import player_data as PD
    idx = PD.uid_index(conn)
    base_info = idx.get(base_uid)
    if not base_info:
        return False, "基础角色无效"
    base_rid = base_info[0]
    consumes = []                       # [(uid, rid)]
    seen = set()
    for u in consume_uids:
        info = idx.get(u)
        if not info or u == base_uid or u in seen:
            continue
        rid = info[0]
        seen.add(u)
        consumes.append((u, rid))
    if not consumes:
        return False, "基础/消耗角色无效"
    tbl = _role_training()
    gain = 0
    cost = 0
    for _u, rid in consumes:
        lv, _ = role_level(conn, rid, _u)
        grp = (tbl.get("groups") or {}).get(str(rid))
        row = (tbl.get("rows") or {}).get("%s|%s" % (grp, lv)) if grp else None
        if not row:
            continue
        gain += int(row[0] or 0)
        if int(row[1] or 0) == 16:          # CurrencyType.Mira
            cost += int(row[2] or 0)
    import currency as C
    if cost and not C.can_pay(conn, [(16, cost)]):
        return False, "米拉不足（需 %s）" % cost
    for u, rid in consumes:
        PD.consume_role_instance(conn, rid, u)
    old_lv, new_lv, ups = add_role_exp(conn, base_rid, gain, base_uid)
    if cost:
        C.spend(conn, [(16, cost)])
    # ミッシィ特殊效果（2026-10-12 深夜7）：每只猫各自独立判定 ——
    # 21/31 潜在力（随机 1 项 +1 点）、41 30% / 91 必升 战技等级 +1。
    mishi_notes = []
    for u, rid in consumes:
        if rid in _MISHI_ATTR:
            attrs = list(_MISHI_ATTR[rid])
            # 2026-10-31 用户：紫猫(21)/粉猫(31) 的潜在力最多 +99/项。
            # 在线版由 rules_online.potential_cap() 给 99；离线版返回 0 =
            # 不设上限（冻结基线行为不变）。
            cap = 0
            try:
                cap = int(_RULES.potential_cap() or 0)
            except Exception:                   # noqa: BLE001
                cap = 0
            b = attr_bonus_of(conn, base_uid)
            if cap:
                attrs = [a for a in attrs
                         if int(b.get(str(a)) or 0) < cap]
                if not attrs:
                    mishi_notes.append(
                        "%s 潜在力已满 +%s（%s）"
                        % (rid, cap, _MISHI_ATTR[rid]))
                    continue
            a = attrs[_RND.randint(0, len(attrs) - 1)]
            b[str(a)] = int(b.get(str(a)) or 0) + 1
            mishi_notes.append("%s 潜在力 attr%s +1" % (rid, a))
        elif rid in _MISHI_CRAFT:
            ch = _MISHI_CRAFT[rid]
            if ch >= 1.0 or _RND.random() < ch:
                sk = craft_upgrade_once(conn, base_rid)
                if sk:
                    mishi_notes.append("%s 战技升级 -> skill %s" % (rid, sk))
                else:
                    mishi_notes.append("%s 战技无可升级项" % rid)
            else:
                mishi_notes.append("%s 战技升级未触发（%.0f%%）"
                                   % (rid, ch * 100))
    if mishi_notes:
        _log("> [训练] ミッシィ效果：%s" % "；".join(mishi_notes))
    # 同名素材效果（2026-11-01 原版规则）：每只同名角色素材必升一次战技
    # （红猫 91 同款）。猫素材不同名，上面 91/41 判定与这里互不重复。
    same_notes = []
    for _u, rid in consumes:
        if not is_same_character(rid, base_rid):
            continue
        sk = craft_upgrade_once(conn, base_rid)
        if sk:
            same_notes.append("%s 战技升级 -> skill %s" % (rid, sk))
        else:
            same_notes.append("%s 战技无可升级项" % rid)
    if same_notes:
        _log("> [训练] 同名素材效果：%s" % "；".join(same_notes))
    # 训练计数 + 成就（熟練度訓練 3121 系 / 9505 系 / キャラクター訓練 3101 系
    # / 日间 9113/9114 —— 统一由 achv.on_train 记账 + 排进度刷新）。
    # 2026-10-11 用户报"训练角色后成就中没有计数"：原来只加了个
    # conn.state["train_count"]，① 没进 SAVE_KEYS 重启就丢 ② 没排
    # 百分比推送，面板一直 0%。
    try:
        import achv as A
        A.on_train(conn)
        # 9517「みっしぃを使用し訓練 5回」：消耗素材里含みっしぃ系角色
        try:
            if any(rid in A._mishi_roles() for _u, rid in consumes):
                A.on_train_use_mishi(conn)
        except Exception:
            pass
    except Exception:
        pass
    _log("> [训练] 基础角色 %s 消耗 %s → 经验 +%s（米拉 -%s）；Lv%s→%s（升 %s 级）"
         % (base_rid, [u for u, _r in consumes], gain, cost,
            old_lv, new_lv, ups))
    return True, "consumed=%s gain=%s cost=%s lv %s->%s" % (
        [u for u, _r in consumes], gain, cost, old_lv, new_lv)


def add_role_exp(conn, rid, amount, uid=None):
    """给角色实例加经验（照客户端 Level.CalcNewLv 的规则升级）。

    uid = 实例 uid（複製体各记各的；None = 本体 uid）。返回 (old_lv, new_lv, ups)。
    """
    import player_data as PD
    rid = int(rid)
    amount = int(amount)
    try:
        base = PD.base_uid_of(conn, rid)
    except Exception:
        base = str(rid)
    key = uid or base
    st = conn.state.setdefault("role_lv", {})
    lv, xp = role_level(conn, rid, uid)
    old = lv
    row = role_row(rid) or {}
    curve = level_curve(row.get("_levelGroup"))
    if amount <= 0 or curve is None:
        if curve is None and amount > 0:
            _log("! [等级] role %s 没有 level_group/曲线，经验不入账" % rid)
        return old, lv, 0
    lv_max = curve["lv_max"]
    gain = amount
    while gain > 0:
        if lv >= lv_max:
            xp += gain
            gain = 0
            break
        need = curve["cap"](lv) - xp
        if need <= 0:
            # xp_cap 为 0 的档：按客户端逻辑也不能自动升，堆着
            xp += gain
            gain = 0
            break
        if gain >= need and curve["auto"](lv):
            lv += 1
            xp = 0
            gain -= need
        elif gain >= need:
            xp = need
            gain = 0
        else:
            xp += gain
            gain = 0
    st[key] = {"lv": lv, "xp": xp}
    if key != str(rid):
        st.pop(str(rid), None)      # 老键（rid 键）迁移清理
    # 成就：角色升级计数（週間 9223「キャラクターレベルアップ 50回」）+
    # 9533「キャラクターLv30 まで育成」（2026-10-11 全表挂钩批次）
    if lv > old:
        try:
            import achv as _A
            _A.on_role_levelup(conn, rid, lv - old, lv)
        except Exception:
            pass
    return old, lv, lv - old


def enemy_provide_exp(rid, lv):
    """敌人提供的经验 = role._exp + (lv-1)*2（客户端 RoleData.ProvideExp 同式）。"""
    row = role_row(rid) or {}
    return int(row.get("_exp") or 0) + (max(1, int(lv)) - 1) * 2


def enemy_sepith(rid):
    """敌人掉的耀晶片 = giftbox(_giftGroup).Currency（全类型）。"""
    row = role_row(rid) or {}
    g = int(row.get("_giftGroup") or 0)
    out = {}
    if not g:
        return out
    gr = gift_row(g)
    if not gr:
        return out
    for t, i, a in _slots(gr, "_typeData", "_pidData", "_amountData"):
        if t == 1 and a > 0:
            out[int(i)] = out.get(int(i), 0) + int(a)
    return out


def enemy_gift_extras(rid):
    """giftbox(_giftGroup) 的**非货币槽**（道具/角色/抽取池）——晚⑮。

    此前只取 t==1 耀晶片 → 礼物盒里的道具全丢。实机证据：ドン・スードルード
    (role 100252) 的 giftbox 252 = 心眼1（item 310501，class=6 石英）×1 +
    七属性耀晶片 → 用户"米拉副本第二层BOSS的掉落不对"（少了心眼1）。
    返回 {"currency","items","roles"}（货币槽跳过——由 enemy_sepith 走，
    避免双发）；t==4 的池抽 1 格（与 open_giftbox_into 同语义）。
    """
    row = role_row(rid) or {}
    g = int(row.get("_giftGroup") or 0)
    out = {"currency": {}, "items": {}, "roles": {}}
    if not g:
        return out
    gr = gift_row(g)
    if not gr:
        return out
    for t, i, a in _slots(gr, "_typeData", "_pidData", "_amountData"):
        if t == 4:
            roll_itemdrop_into(i, out)
        elif t != 1:
            _add(out, t, i, a)
    return out


# 事件副本「节」掉落（晚⑨，2026-10-14 全表核对）：
# 普通怪按 role._dropGroup 掉素材；在此之外，原版还按 **section id 查
# itemdrop** 追加副本特色掉落：
#   3201-3204 = 古ぼけた鍵(item 112) ×1~5 抽一格（宝物庫开箱钥匙；
#               注释"探索地用鍵アイテム——探索地から離れる時、回収される"）
#   3601-3604 = シルバー/ブロンズみっしぃ推薦状（みっしぃ☆パラダイス）
#   3651-3753 = グリーン/アクア/グレンみっしぃ推薦状（夢のみっしぃ）
# 每次击杀抽取次数：宝物庫 1 次（wiki"道中モンスターから3~5個ドロップ"）；
# みっしぃ系 4 次（wiki"4枚×4~5回=16~20枚"）。
# 2026-10-15 用户口径："米拉副本怪掉落的钥匙数量改为 5 个"——宝物庫
# （3201-3204）道中怪改为**固定 5 把**「古ぼけた鍵」（item 112）。
# 原实现 = itemdrop 3201-3204（键×1~5 五格）抽 1 格（均 3 把）→ 不再抽格，
# 固定值见 battle_reward（BOSS 不参与；离本回收逻辑不变）。
_MIRA_KEY_SECTIONS = (3201, 3202, 3203, 3204)
_MIRA_KILL_KEYS = 5
# ③⁷⁹b（2026-10-17 用户）：咪西副本关底 BOSS 的「角色掉落」改成**同数量
# 推荐状**（1 只 → 对应的 20 张推荐状；2 只 → 40 张）。角色本身不给：
# 训练用みっしぃ的用途就是推荐状素材，且客户端战斗结算 Reward 没有 roles
# 字段，角色掉落在结算面板里根本看不见。
# 对应关系 = 角色名 → 同名「★N 推荐状」item（名称来自 text_cn.csv）：
#   61-63 ゴールド★1-3 → 51110/51111/51112
#   64-66 シルバー★1-3 → 1113/1114/1115
#   67-69 ブロンズ★1-3 → 1116/1117/1118
#   52-54 グリーン★2-4 → 1127/1128/1129
#   72-74 レインボー★2-4 → 51120/51121/51122
_MISHI_ROLE_LETTER = {
    61: 51110, 62: 51111, 63: 51112,
    64: 1113, 65: 1114, 66: 1115,
    67: 1116, 68: 1117, 69: 1118,
    52: 1127, 53: 1128, 54: 1129,
    72: 51120, 73: 51121, 74: 51122,
}
_MISHI_LETTER_PER_ROLE = 20
_SECTION_DROP_ROLLS = {}
for _s in (3601, 3602, 3603, 3604, 3651, 3652, 3653,
           3701, 3702, 3703, 3751, 3752, 3753):
    _SECTION_DROP_ROLLS[_s] = 4


# ---- 2026-10-30 模式规则分发 ----
# 本任务只改开发版/在线版；离线版规则固定。在线-only 规则写
# rules_online.py，离线 rules_offline.py 不在本任务里改。
import server_config as _SC

if _SC.ONLINE_RULES:
    import rules_online as _RULES
else:
    import rules_offline as _RULES


def _extra_battle_bonus(conn):
    """本场胜利的模式追加奖励 -> (items, currency, display_items)。

    离线版由 rules_offline 返回空；在线版由 rules_online 计算。
    """
    try:
        return _RULES.extra_battle_bonus(conn)
    except Exception as e:                      # noqa: BLE001
        _log("! [奖励] 追加奖励计算失败：%s %s"
             % (type(e).__name__, e))
        return {}, {}, {}


def tower_clear_drops(conn, tower, detail=None):
    """无限之塔通关掉落（正常攻略 / 自动攻略共用，2026-11-02 用户要求一致）。

    正常攻略在 battle_reward 里调用；自动攻略（wipeOut）在
    endless_tower._wipe_out 里调用同一函数，避免两套掉落不一致：
      * 现有 itemdrop 池（_rRewardTextId 86101…）roll 1 格；
      * 按层说明追加一次判定：1-70 层回路 10%，71-200 层制覇者券/
        真・制覇者券 10%（2026-11-02 晚三类统一改为 10%）；
      * reward_overrides 的「无限之塔」追加物品/米拉。
    返回 {"currency": {}, "items": {}, "roles": {}}，由调用方发放入账。
    """
    out = {"currency": {}, "items": {}, "roles": {}}
    try:
        import endless_tower as ET
        tw = int(tower or 0)
        row = ET.floor_row(tw)
        did = int(row.get("drop_id") or 0)
        if did:
            got = roll_itemdrop_into(did, out)
            if detail is not None and got:
                detail.append("无限之塔第%s层掉落池 %s -> %s"
                              % (tw, did, got))
        iid = ET.roll_normal_drop(tw)
        if iid:
            out["items"][iid] = out["items"].get(iid, 0) + 1
            if detail is not None:
                rate = ET.normal_drop(tw)[1]
                detail.append("无限之塔第%s层追加掉落 %s（%.0f%% 命中）"
                              % (tw, iid, rate * 100))
        # wa244：奖励编辑器「无限之塔」追加物品/米拉。
        import reward_overrides as RO
        RO.merge_into(out["items"], "tower", tw)
        RO.grant_currency(conn, "tower", tw, tag="无限之塔")
    except Exception:
        pass
    return out


def battle_reward(conn):
    """战斗胜利结算（幂等由调用方保证）。

    算：经验/耀晶片/掉落 -> 发到账上 -> 返回客户端 Reward json 用的 dict。
    """
    import battle as B
    import currency as C
    import items as IT

    mobs = conn.state.get("battle_mobs") or {}
    roles = [int(r) for r in (mobs.get("roles") or [])]
    lv = int(mobs.get("lv") or 1)

    total_exp = 0
    sepiths = {}
    drops = {"currency": {}, "items": {}, "roles": {}}
    detail = []
    # 副本节掉落：只在探索地中（dungeon_instance 在）时生效。
    # ⚠️ 晚⑮：**BOSS（cls>=2）不参与节掉落**——wiki"道中のモンスターから
    # 「宝物のロックを解除する鍵」が3～5個ドロップ"：钥匙是道中怪掉的；
    # 4 只道中 × 均 ~3 把 + 进本 3 把 ≈ 15 = 恰好开满一图宝箱（设计意图）。
    _sec = int(conn.state.get("dungeon_section") or 0)
    _is_boss = int(mobs.get("cls") or 0) >= 2
    _sec_rolls = _SECTION_DROP_ROLLS.get(_sec, 0) \
        if (conn.state.get("dungeon_instance") and not _is_boss) else 0
    for rid in roles:
        e = enemy_provide_exp(rid, lv)
        total_exp += e
        se = enemy_sepith(rid)
        for t, n in se.items():
            sepiths[t] = sepiths.get(t, 0) + n
        row = role_row(rid) or {}
        dg = int(row.get("_dropGroup") or 0)
        if dg:
            roll_itemdrop_into(dg, drops)
        # giftbox 的非货币槽（道具/石英——如ドン様的心眼1；晚⑮）
        merge_into(drops, enemy_gift_extras(rid))
        # 关底 BOSS 掉落（下午⑰，用户实锤"咪西是关底BOSS直接掉落的"）：
        # 设计表**并行编号** scheme——mob_group X ↔ itemdrop X（同名行）：
        #   3207（初/中 BOSS）/3214（上/究 BOSS）的行 = 限定みっしぃブローチ108 /
        #   フォトフレーム109 / マグカップ110 各×2 —— wiki「クリア報酬」行
        #   （三种×2）恰为该行内容 → **全槽发放**（同鉴定路径 grant_all）。
        #   道中怪的节钥匙仍走 _SECTION_DROP_ROLLS 单抽（1~5 把，wiki 3~5 個）。
        #   仅在探索地内生效（防剧情战/训练战误发）。
        if _is_boss and conn.state.get("dungeon_instance"):
            _bgrp = int(mobs.get("group") or 0)
            if _bgrp and grant_all_itemdrop_into(_bgrp, drops):
                detail.append("BOSS组掉落 itemdrop %s（全槽）" % _bgrp)
        for _sr in range(_sec_rolls):
            roll_itemdrop_into(_sec, drops)
        # 宝物庫道中怪：固定掉 5 把「古ぼけた鍵」（item 112；2026-10-15 用户
        # 口径；BOSS 不参与；dungeon_instance 在时才发，防剧情/训练误发）。
        if (conn.state.get("dungeon_instance") and not _is_boss
                and _sec in _MIRA_KEY_SECTIONS):
            drops["items"][112] = drops["items"].get(112, 0) + _MIRA_KILL_KEYS
        detail.append("role %s exp+%s %s" % (rid, e, se))

    # 2026-10-27 用户第 7 条：日版本セピス探索地（instance 124-130，
    # 「○セピスの日ドロップUP」）战斗掉落的耀晶片也必须是平时的 2 倍。
    # 破坏箱/采掘已在 dungeon 里双倍；战斗结算这条此前漏掉（实机 14:30
    # 風日版本 6 只怪只给 138 = 23×6，未翻倍）。
    try:
        import event_dungeon as _ED7
        if int(conn.state.get("dungeon_instance") or 0) in _ED7.DAY_INSTANCES \
                and sepiths:
            _before7 = dict(sepiths)
            sepiths = {t: int(n) * 2 for t, n in sepiths.items()}
            detail.append("セピスの日 2×：%s → %s" % (_before7, sepiths))
    except Exception:
        pass

    # 无限之塔（2026-11-02）：正常攻略与自动攻略共用同一掉落函数。
    # 现有 itemdrop 池（86101…）roll 1 格 + 按层说明追加判定
    # （1-70 层回路 10% / 71-200 层制覇者券・真・制覇者券 10%）
    # + reward_overrides。
    _tw = int(conn.state.get("tower_battle") or 0)
    if _tw:
        try:
            merge_into(drops, tower_clear_drops(conn, _tw, detail))
        except Exception:
            pass

    # 公会设施（2026-10-17）：経験技術（5660x）= 战斗经验 +N%；
    # セピス技術（566xx）= 击破敌人时 50% 获得全セピス N 个。
    try:
        _exp_pct = B._gb(conn, "exp_pct")
        if _exp_pct > 0:
            _raw = total_exp
            total_exp = int(round(total_exp * (1.0 + _exp_pct / 100.0)))
            detail.append("公会経験+%d%%（%s→%s）"
                          % (int(round(_exp_pct)), _raw, total_exp))
        _sep_ch = B._gb(conn, "sepith_chance")
        _sep_amt = int(B._gb(conn, "sepith_amount"))
        if _sep_ch > 0 and _sep_amt > 0 and roles:
            import random as _rd
            _hits = 0
            for _rid in roles:
                if _rd.random() >= _sep_ch:
                    continue
                _hits += 1
                for _t in range(32, 39):
                    sepiths[_t] = sepiths.get(_t, 0) + _sep_amt
            if _hits:
                detail.append("公会セピス技術発動×%d（全セピス+%d）"
                              % (_hits, _sep_amt))
    except Exception:
        pass

    # 飞行船舱室加成（船員室 / 七耀教会等的"戦闘ボーナス経験値"和"セピス"，百分点）
    try:
        import airship_bonus as _AB
        total_exp, sepiths = _AB.apply_battle_bonus(conn, total_exp, sepiths)
    except Exception:
        pass

    # 我方全员拿全额经验（后发/助っ人同额；本 mock 没有替补）
    members = list(B.player_starter_roles(conn)) + list(B.bench_roles(conn))
    # 大师石英 XP（2026-10-12）：每胜 +30 给装备中的主石英（存 item.attr.xp，
    # 推 530 让导力器面板的强化按钮即时放行）。结果界面 exps[i][1].exp 填本场加成。
    try:
        import handlers as _H
        mq = _H.award_battle_master_xp(conn)
    except Exception:
        mq = {}
    exps = {}
    total_ups = 0
    for order, rid in enumerate(members):
        old, new, ups = add_role_exp(conn, rid, total_exp)
        total_ups += ups
        # 第二条 = 主石英（客户端 ResultData 无条件读 exp[1]，必须给；
        # old_lv/new_lv 我们不做等级曲线（attrs.enhancement 那条），保持 1/1
        # → 不弹「マスタークォーツLvup」注记；exp = 本场石英经验加成）
        # ★ 2026-11-01：award_battle_master_xp 按实例 uid 记账（#serial /
        #   role_uid_override），这里必须用同一 key，否则结果面板恒 0。
        try:
            import player_data as _PDMQ
            _mq_uid = _PDMQ.base_uid_of(conn, int(rid))
        except Exception:
            _mq_uid = "role-local-%s" % rid
        g = mq.get(_mq_uid)
        mq_gain = (g[1] - g[0]) if g else 0
        exps[str(order)] = [
            {"old_lv": old, "new_lv": new, "exp": total_exp},
            {"old_lv": 1, "new_lv": 1, "exp": mq_gain},
        ]
        if ups:
            _log("> [战斗] 角色 %s 升到 Lv%s（+%s exp）" % (rid, new, total_exp))
    # 升级标记：给 battle.push_end_reward 决定要不要重推角色同步（没升级就别推，
    # 副本中推全量 role sync 属于无收益的风险动作）
    conn.state["battle_levelups"] = total_ups
    # 注：分隊（玩家）经验**不在这里发**——战斗训练走关卡设计行的 _rewardExp，
    # 由 training.after_battle 发放（2026-10-11 用户实机对齐："说明=450"）。

    # 发耀晶片 / 掉落物
    for t, n in sepiths.items():
        if n:
            C.grant(conn, t, n)
    for iid, n in drops["items"].items():
        if n:
            # 2026-10-15：不传 bp——探索中战斗掉落进リュック（副本背包可见），
            # 其余场景同旧行为（按 bag_for_item 进倉庫）。用户实报"米拉副本
            # 战斗获得道具没有显示在背包里"=显式 bp 把掉落全塞进倉庫页签。
            IT.grant(conn, iid, n)
    if drops["roles"]:
        # ③⁷⁹b（2026-10-17 用户）：咪西副本关底 BOSS 的**角色掉落改成同数量
        # 推荐状**（1 只 → 对应推荐状 ×20；2 只 → ×40），角色本体不再发。
        # 理由：①训练用みっしぃ的用途本来就是推荐状素材；②客户端战斗结算
        # Reward 没有 roles 字段，角色掉落在结算面板里根本看不见（用户实报
        # "关底BOSS击败后没有掉落东西"）。推荐状走 items → 结算面板直接显示。
        for rid, n in list(drops["roles"].items()):
            rid = int(rid)
            n = int(n)
            letter = _MISHI_ROLE_LETTER.get(rid)
            if letter and n > 0:
                cnt = n * _MISHI_LETTER_PER_ROLE
                drops["items"][letter] = drops["items"].get(letter, 0) + cnt
                drops["roles"].pop(rid, None)
                detail.append("咪西角色 %s ×%s → 推薦状 %s ×%s"
                              % (rid, n, letter, cnt))
        # 其余（非咪西）角色掉落保持原语义：首次本体 / 重复複製体，结算后
        # 由 push_end_reward 推 561 通知。
        if drops["roles"]:
            import player_data as PD
            _new_roles, _dupe_roles = [], []
            for rid, n in drops["roles"].items():
                rid = int(rid)
                for _ in range(int(n)):
                    if PD.grant_role(conn, rid):
                        if rid not in _new_roles:
                            _new_roles.append(rid)
                    else:
                        PD.add_role_dupe(conn, rid)
                        if rid not in _dupe_roles:
                            _dupe_roles.append(rid)
            _gain_roles = _new_roles + [r for r in _dupe_roles
                                        if r not in _new_roles]
            if _gain_roles:
                conn.state["battle_role_gain"] = {
                    "roles": _gain_roles,
                    "new": _new_roles,
                    "dupe": _dupe_roles,
                }
                detail.append("角色掉落 %s（新 %d / 複製体 %d）"
                              % (_gain_roles, len(_new_roles),
                                 len(_dupe_roles)))
    # ---- 2026-10-30 用户指定追加奖励 ----
    # 塔/训练/大乱斗的 BC 与推荐状：真实发放的物品进 drops（随结算发），
    # BC 直接进货币账；BC 展示道具只进返回 JSON，不发放（见 helpers）。
    _bonus_items, _bonus_curr, _bonus_disp = {}, {}, {}
    try:
        _bonus_items, _bonus_curr, _bonus_disp = _extra_battle_bonus(conn)
    except Exception as _be:
        _log("! [奖励] 追加奖励计算失败：%s %s"
             % (type(_be).__name__, _be))
    for _iid, _n in _bonus_items.items():
        drops["items"][_iid] = drops["items"].get(_iid, 0) + int(_n)
        # 掉落发放循环在本段之前已跑过，追加物品在这里单独入账
        try:
            IT.grant(conn, _iid, int(_n))
        except Exception as _ie:
            _log("! [奖励] 追加物品 %s x%s 发放失败：%s %s"
                 % (_iid, _n, type(_ie).__name__, _ie))
    for _cid, _n in _bonus_curr.items():
        if _n:
            C.grant(conn, _cid, int(_n))
            detail.append("追加奖励：货币 %s +%s" % (_cid, _n))
    if _bonus_items:
        detail.append("追加奖励：物品 %s" % _bonus_items)

    _log("> [战斗] 结算：exp+%s（每人）| %s | 掉落 %s | %s"
         % (total_exp, result_summary({"currency": sepiths, "items": {},
                                       "roles": {}}),
            result_summary(drops), "; ".join(detail)))
    try:
        import quests as Q
        Q.persist(conn)     # 只有角色经验入账时也要落盘
    except Exception:
        pass

    _out_items = {str(k): v for k, v in drops["items"].items()}
    for _iid, _n in _bonus_disp.items():      # BC 展示道具（不发放）
        _out_items[str(_iid)] = _out_items.get(str(_iid), 0) + int(_n)
    return {
        "items": _out_items,
        "sepiths": {str(k): v for k, v in sepiths.items()},
        "exps": exps,
        "death": 0,
    }
