"""装备养成规则（手游表）。纯计算：给出要付的成本和养成后的结果，扣成本、改存档由调用方做（先校验够不够，同成同败）。

熟練度（＋値）訓練（S_BACKPACK 35，手游上行 u32 [装备类型+1, 次数] + strs [角色 uid]）：
  - 角色的武器 / 防具 = equip_ovr[角色] 里升过阶的那件，没有就是 role 表的 _weapon / _armor；等级 equip_lv[角色] = [武器, 防具]（0–9）。
  - 每件装备在 upgrade 表占 10 行，从 equipment._equipUpgrade 起：第 0–8 行是 +1…+9，第 9 行是 +9 之后升到下一阶
    （_nextEquipId，等级回 0）的成本；升阶要角色稀有度 ≥ 下一阶的 _upgradeRarityRequirement（RoleRarityFail）。
    成本是 cost 表那一行的货币 + 素材，和手游 wiki「熟練度」表一致（+1：ミラ 100、セピス 10、リネン 1 … +9：202 / 18 / 5）。
  - 手游可以一次升 N 级：整串一起算成本，够了才一起扣、一起升。熟練度行的条件都是空的、成功率都是 100%。
存档键沿用旧实现：equip_lv {角色: [武器 lv, 防具 lv]}、equip_ovr {角色: [武器 equipment id, 防具 equipment id]}。
"""
# UpgradeRpcErrno（手游 dump）
OK, FAIL, NO_CURRENCY, NO_ITEMS, MAX_RANK, RARITY = 0, 1, 2, 3, 9, 10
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
