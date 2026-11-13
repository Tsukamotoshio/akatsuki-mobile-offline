"""装备养成规则（手游表）。纯计算：给出要付的成本和养成后的结果，扣成本、改存档由调用方做（先校验够不够，同成同败）。

熟練度（＋値）訓練（S_BACKPACK 35，手游上行 u32 [装备类型+1, 次数] + strs [角色 uid]）：
  - 角色的武器 / 防具 = equip_ovr[角色] 里升过阶的那件，没有就是 role 表的 _weapon / _armor；等级 equip_lv[角色] = [武器, 防具]（0–9）。
  - 每件装备在 upgrade 表占 10 行，从 equipment._equipUpgrade 起：第 0–8 行是 +1…+9，第 9 行是 +9 之后升到下一阶
    （_nextEquipId，等级回 0）的成本；升阶要角色稀有度 ≥ 下一阶的 _upgradeRarityRequirement（RoleRarityFail）。
    成本是 cost 表那一行的货币 + 素材，和手游 wiki「熟練度」表一致（+1：ミラ 100、セピス 10、リネン 1 … +9：202 / 18 / 5）。
  - 手游可以一次升 N 级：整串一起算成本，够了才一起扣、一起升。熟練度行的条件都是空的、成功率都是 100%。
存档键沿用旧实现：equip_lv {角色: [武器 lv, 防具 lv]}、equip_ovr {角色: [武器 equipment id, 防具 equipment id]}。

装備強化（S_BACKPACK 97 → 98，装备和石英共用）：按客户端 EnhancedItem.TestExpUp / UITransmuteCost 的算法，
服务器扣的就是界面上显示的：
  - 素材经验 = item_exp[(素材 enhanced_item._expGroup, 素材强化等级)]；目标按 level 表逐级吃经验（Level.CalcNewLv）。
  - 费用：每个吃到经验的等级 j 一段，占比 = round(这一级吃到的经验 / 这一级上限, 4)，
    cost 行 = _upgradePrice + (j − lvMin)，每种货币 / 物品 = ceil(占比 × 数量)（float 运算），不足 1 记 1，各段相加。
  - 客户端显示前还会套强化资源的加成（PlayerBouns，equipment_strengthen_resource）；服务器现在不下发加成所以两边一致，
    以后做加成活动时扣费也要按同一个加成算。
  - 满级（lvMax）不能再强化；超出满级的经验作废。手游表里 _nextItem 全是 0（强化满级不会变成别的物品），
    PC 版那段"满级进化"不实现，以后有数据再在 plan 里接。

装備錬成（S_BACKPACK 99 → 100）：客户端 UITransmute.Recreate / EnhancedItem.SyntheticCheck：
  - 目标要满级；素材按 enhanced_item._syntheticRequirement 凑：数组里每个非 0 值是一个强化组（素材 enhanced_item._group），
    出现几次就要几个，素材不能多也不能少（多一个、混进别组都不行）。素材等级不限。
  - 费用 = cost[_syntheticPrice] 整行（客户端按"已放素材 / 需要数"的比例显示，凑齐时是 1）；
    keepAttr = 1 时另扣 96 装備属性安定剤 1 个，产出保留目标的装備ステータスボーナス（attr.eq_extra_attr）。
  - 产出从 itemdrop[_syntheticBox] 抽一次（嵌套池接着抽，见 services/rewards）。
  - 客户端显示费用前同样会套加成（equipment_forging_resource），说明同上。
"""
import math
import struct
from collections import Counter

from .rewards import ITEM
# UpgradeRpcErrno（手游 dump）
OK, FAIL, NO_CURRENCY, NO_ITEMS, MAX_RANK, RARITY = 0, 1, 2, 3, 9, 10
KEEP_ATTR_ITEM = 96                  # 装備属性安定剤（客户端 UITransmute.KEEP_ATTR_ITEM_ID）
WEAPON, ARMOR = 0, 1
MAX_LV = 9


class Proficiency:
    def __init__(self, design):
        self._eq, self._up, self._cost, self._role = (design.table(n) for n in ("equipment", "upgrade", "cost", "role"))

    def current(self, s, rid, kind):
        """(equipment id, 等级)。equip_ovr 里的值不在基准装备的升阶链上就当脏数据、用基准（旧版穿装曾把物品 id 写进去）。"""
        ovr = (s.get("equip_ovr") or {}).get(str(rid)) or [0, 0]
        base = self._role.get(rid, {}).get(("_weapon", "_armor")[kind], 0)
        lv = ((s.get("equip_lv") or {}).get(str(rid)) or [0, 0])[kind]
        eqid = ovr[kind] if kind < len(ovr) and ovr[kind] else base
        return (eqid if eqid in self._chain(base) else base), lv

    def _chain(self, base):
        chain, eqid = [], base
        while eqid and eqid not in chain:
            chain.append(eqid)
            eqid = self._eq.get(eqid, {}).get("_nextEquipId", 0)
        return chain

    def plan(self, s, rid, kind, count):
        """升 count 次。返回 (错误码, {货币: 数}, {物品: 数}, 新 equipment id, 新等级)。"""
        eqid, lv = self.current(s, rid, kind)
        curr, items = {}, {}
        if count <= 0:
            return FAIL, curr, items, eqid, lv
        for _ in range(count):
            row = self._eq.get(eqid, {})
            if not row.get("_equipUpgrade"):
                return MAX_RANK, {}, {}, eqid, lv
            if lv >= MAX_LV:
                nxt = row.get("_nextEquipId", 0)
                if not nxt:
                    return MAX_RANK, {}, {}, eqid, lv
                if self._role.get(rid, {}).get("_rarity", 0) < self._eq.get(nxt, {}).get("_upgradeRarityRequirement", 0):
                    return RARITY, {}, {}, eqid, lv
            cost = self._cost.get(self._up.get(row["_equipUpgrade"] + lv, {}).get("_cost"), {})
            for t, a in zip(cost.get("_currType", []), cost.get("_currAmount", [])):
                if t and a:
                    curr[t] = curr.get(t, 0) + a
            for i, a in zip(cost.get("_itemId", []), cost.get("_itemAmount", [])):
                if i and a:
                    items[i] = items.get(i, 0) + a
            eqid, lv = (row["_nextEquipId"], 0) if lv >= MAX_LV else (eqid, lv + 1)
        return OK, curr, items, eqid, lv


def _f32(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


class Enhance:
    def __init__(self, design):
        self._item, self._ei, self._lv, self._ival, self._cost = (
            design.table(n) for n in ("item", "enhanced_item", "level", "level_ival", "cost"))
        self._exp = {(r["_group"], r["_lv"]): r["_exp"] for r in design.table("item_exp").values()}

    def row(self, iid):
        """物品的 enhanced_item 行；物品没有强化行（_enhancedItem 是 0）返回 None。"""
        eid = self._item.get(iid, {}).get("_enhancedItem")
        return self._ei.get(eid) if eid else None

    def can_enhance(self, iid):
        """客户端 EnhancedItemUtil.CanUpgrade：有强化行、等级组、费用。"""
        r = self.row(iid)
        return bool(r and r.get("_levelGroup") and r.get("_upgradePrice") and r["_levelGroup"] in self._lv)

    def levels(self, iid):
        """(等级组, lvMin, lvMax, {lv: 上限}, {lv: 是否自动升级})；lvMax 那一级上限是 0（客户端 GetXpCapLookup）。"""
        g = self.row(iid)["_levelGroup"]
        lv = self._lv[g]
        lo, hi, start = lv["_lvMin"], lv["_lvMax"], lv["_ivalIdStart"]
        ival = {i: self._ival.get(start + i - lo, {}) for i in range(lo, hi + 1)}
        caps = {i: (r.get("_xpCap", 0) if i < hi else 0) for i, r in ival.items()}
        return g, lo, hi, caps, {i: bool(r.get("_lvAutoUpdate")) for i, r in ival.items()}

    def provided(self, iid, lv):
        """当素材时给的经验；不能当素材（没有强化行、经验表里没有这一级）返回 0。"""
        r = self.row(iid)
        return self._exp.get((r.get("_expGroup"), lv), 0) if r else 0

    @staticmethod
    def _new_lv(hi, caps, auto, lv, xp, gain):
        """客户端 Level.CalcNewLv。"""
        while True:
            room = caps[lv] - xp
            if lv >= hi:
                return lv, max(0, min(xp + gain, room))
            if gain >= room:
                if not auto[lv]:
                    return lv, room                    # 照客户端写法；手游强化用的等级组都自动升级，走不到
                lv, xp, gain = lv + 1, 0, gain - room
            else:
                return lv, xp + gain
            if gain <= 0:
                return lv, xp

    def plan(self, iid, lv, xp, mats):
        """目标物品 iid 当前 (lv, xp)，素材 [(物品 id, 强化等级)]。
        返回 (错误码, {货币: 数}, {物品: 数}, 新 lv, 新 xp)。"""
        curr, items = {}, {}
        if not self.can_enhance(iid) or not mats:
            return FAIL, curr, items, lv, xp
        _, lo, hi, caps, auto = self.levels(iid)
        lv = min(max(lv, lo), hi)
        if lv >= hi:
            return MAX_RANK, curr, items, lv, xp
        gains = [self.provided(m, mlv) for m, mlv in mats]
        if not all(gains):
            return FAIL, curr, items, lv, xp
        nlv, nxp = self._new_lv(hi, caps, auto, lv, xp, sum(gains))
        if nlv == lv:
            parts = {lv: nxp - xp}
        else:
            parts = {lv: max(caps[lv] - xp, 0), **{j: caps[j] for j in range(lv + 1, nlv)}, nlv: nxp}
        base = self.row(iid)["_upgradePrice"]
        for j, part in parts.items():
            if nlv != lv and not part:
                continue
            rate = _f32(round(part / caps[j], 4)) if caps[j] else 0.0
            cost = self._cost.get(base + j - lo, {})
            for out, ks in ((curr, ("_currType", "_currAmount")), (items, ("_itemId", "_itemAmount"))):
                for t, a in zip(cost.get(ks[0], []), cost.get(ks[1], [])):
                    if t and a:
                        out[t] = out.get(t, 0) + (math.ceil(_f32(rate * a)) or 1)
        return OK, curr, items, nlv, nxp


class Recreate:
    def __init__(self, design, rewards):
        self._x, self._cost, self._rw = Enhance(design), design.table("cost"), rewards

    def requirement(self, iid):
        """{强化组: 个数}（客户端 DesignEnhancedItemRow.OnParsed）。"""
        return Counter(g for g in self._x.row(iid).get("_syntheticRequirement", []) if g)

    def plan(self, iid, lv, mats, keep):
        """目标 iid 当前强化等级 lv，素材 [物品 id]，keep 是否保留属性。
        返回 (错误码, {货币: 数}, {物品: 数}, 产出物品 id)。"""
        row = self._x.row(iid) if self._x.can_enhance(iid) else None
        if not row or not row.get("_syntheticBox") or lv < self._x.levels(iid)[2]:
            return FAIL, {}, {}, 0
        groups = Counter((self._x.row(m) or {}).get("_group") for m in mats)
        if not mats or groups != self.requirement(iid):
            return FAIL, {}, {}, 0
        cost = self._cost.get(row.get("_syntheticPrice"), {})
        curr = {t: a for t, a in zip(cost.get("_currType", []), cost.get("_currAmount", [])) if t and a}
        items = {i: a for i, a in zip(cost.get("_itemId", []), cost.get("_itemAmount", [])) if i and a}
        if keep:
            items[KEEP_ATTR_ITEM] = items.get(KEEP_ATTR_ITEM, 0) + 1
        got = self._rw.roll(row["_syntheticBox"], {"currency": {}, "items": {}, "roles": {}})
        if not got or got[0] != ITEM:
            return FAIL, {}, {}, 0
        return OK, curr, items, got[1]


class Wear:
    """穿脱装备（S_BACKPACK 33 → 34）和装備回数。规则照客户端 UIEquipment（PC 源码同名函数，手游反汇编核对过价格）：
      - 上行 u32 [装备类型, 页签, 背包槽, 物品 id] + strs [角色 uid]；脱下 = 槽和物品都是 0。
        装备类型 EquipmentItemType：1 武器、2 防具、3 靴、4 饰品，对应物品 _class 12 / 13 / 14 / 4。
      - 专用装备（equipment._master = 角色组，物品 _param1 是 equipment 行）只有那个角色组能穿（客户端 IsMasterOf）。
      - 装備回数在物品 attr.enhancement.equipped_times：−1 不限；穿上（含换下别的）减 1，脱下不减；
        是 0 时要付费才能穿：有装備使用券（物品 100）扣 1 张，没有扣 50 BC（手游 ConfirmCostBcToWearEq 比的是 50，
        PC 版是 250），付了也不加回数（还是 0）。文本 2000901 – 2000904。
      - 初始回数 = 物品强化行（item._enhancedItem → enhanced_item）的 _equippedTimes：白 −1、绿 3、蓝紫 2、橙 1，饰品 −1。
        attr 里没有 enhancement 块时客户端拿物品 id 去查强化行（饰品的物品 id 和强化行 id 不同，会查成 0 次），
        所以发给客户端的装备一律补上这个块。
      - 穿着的装备錬成后还穿在身上，回数 = 产出的初始回数 − 1（客户端 GetEquippedTimesAfterRecreate 的预览就是这个数）。
    """
    TYPE_CLASS = {1: 12, 2: 13, 3: 14, 4: 4}
    TICKET, TICKET_BC = 100, 50

    def __init__(self, design):
        self._item, self._eq, self._ei = (design.table(n) for n in ("item", "equipment", "enhanced_item"))

    def _ei_row(self, iid):
        eid = self._item.get(iid, {}).get("_enhancedItem")
        return self._ei.get(eid) if eid else None

    def initial_times(self, iid):
        row = self._ei_row(iid)
        return row.get("_equippedTimes", -1) if row else -1

    def attrs(self, iid, attr, times=None):
        """装备物品的 attr 补齐 enhancement 块（回数、等级组）。已有的回数不动，times 给了就用它。不改传进来的。"""
        a = dict(attr or {})
        e = dict(a["enhancement"]) if isinstance(a.get("enhancement"), dict) else {}
        initial = self.initial_times(iid)
        if times is not None:
            e["equipped_times"] = times
        elif not isinstance(e.get("equipped_times"), int):
            e["equipped_times"] = initial
        if not isinstance(e.get("max_equipped_times"), int):
            e["max_equipped_times"] = initial
        lv = dict(e["level"]) if isinstance(e.get("level"), dict) else {}
        row = self._ei_row(iid)
        if row and row.get("_levelGroup"):
            lv["id"] = row["_levelGroup"]
        lv["lv"], lv["xp"] = int(lv.get("lv") or 0), int(lv.get("xp") or 0)
        e["level"], a["enhancement"] = lv, e
        return a

    @staticmethod
    def times(attr):
        return attr["enhancement"]["equipped_times"]

    def fits(self, iid, eq_type, role_group):
        """物品能不能穿在这个装备栏、这个角色身上。"""
        item = self._item.get(iid)
        if not item or self.TYPE_CLASS.get(eq_type) != item.get("_class"):
            return False
        master = self._eq.get(item.get("_param1"), {}).get("_master", 0)
        return not master or master == role_group

    @staticmethod
    def after_wear(times):
        return times - 1 if times > 0 else times

    def after_recreate(self, iid):
        return self.after_wear(self.initial_times(iid))

    def reset(self, items, worn):
        """一次性：旧实现给所有装备写了 −1（不限次数），按表重置。倉庫里的给初始回数；身上穿着的算已经穿过一次。
        items 是背包 {键: 记录}，worn 是 equip_items {角色 uid: {装备类型: 记录}}，原地改。返回改了几件。"""
        n = 0
        for key, rec in items.items():
            n += self._reset_one(rec, int(str(key).split("@")[0]), False)     # 背包的键：物品 id，同 id 第二件起 "<id>@<槽>"
        for slots in worn.values():
            for rec in (slots or {}).values():
                if isinstance(rec, dict):
                    n += self._reset_one(rec, int(rec.get("iid") or 0), True)
        return n

    def _reset_one(self, rec, iid, worn):
        if not iid or self._item.get(iid, {}).get("_class") not in self.TYPE_CLASS.values():
            return 0
        initial = self.initial_times(iid)
        rec["attr"] = self.attrs(iid, rec.get("attr"), self.after_wear(initial) if worn else initial)
        rec["attr"]["enhancement"]["max_equipped_times"] = initial
        return 1
