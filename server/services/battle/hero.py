"""我方角色的能力值。照客户端 RoleData.SetRoleGrow / SetRoleFormula：血条、行动顺序客户端自己按同步的 RoleData 算，两边要一致。

输入是 services/role_data.RoleData.build 的结果（和发给客户端的是同一份）+ 星盘的 attr_sum_list。
加成的顺序照客户端：导力器槽 EP → 衣装 → 潜在力 → 熟練度武器 / 防具 → 穿着的装备 → 石英 → 星盘 → 羁绊。
百分比按成长后的基础值算；每加一项都取整（正数进一、负数舍去），所以顺序不能换。
"""
import math

from .damage import CRITICAL_RATE, DEFAULTS, ELEMENT
from .mob import ELEMENT_COLUMNS
from .single import add, f32, mul

POINT, PERCENT = 1, 2                                              # ValueType；equipment 表里全是 0，当点数
MINIMUM = {2: 1, 10: 1, 15: -1000, 16: -1000, 17: -1000, 18: -1000, 26: -1000, 27: -1000, 49: -1000}      # RoleDefine.ATTRIBUTE_MIN，其余 0
OFF_MASTER = 0.7                                                   # 武器 / 防具的系统和角色不合
WEAPON, ARMOR = 1, 2                                               # EquipmentItemType
KIZUNA_ATTRS = (6, 7, 8, 9)
GROWN = {6: ("_str", "_strr"), 7: ("_def", "_defr"), 8: ("_ats", "_atsr"), 9: ("_adf", "_adfr"), 10: ("_spd", "_spdr"),
         12: ("_dex", "_dexr"), 13: ("_agl", "_aglr")}


def base(role, level, lv_min, element_effect=None):
    up = level - lv_min if role["_rarity"] else 0                  # RARITY_GROW：稀有度 0 不成长
    hp = math.floor(add(role["_hp"], mul(mul(up, role["_hpr"]), 25)))
    out = {1: hp, 2: hp, 3: role["_ep"], 4: role["_ep"], 5: 0, 11: role["_mov"], 14: role["_rng"]}
    for attr, (start, grow) in GROWN.items():
        out[attr] = math.floor(round(add(role[start], mul(up, role[grow])), 4) if attr == 10 else add(role[start], mul(up, role[grow])))
    for i, column in enumerate(ELEMENT_COLUMNS):
        out[ELEMENT + 1 + i] = element_effect[column] if element_effect else DEFAULTS[ELEMENT + 1 + i]
    return out


class Sheet:
    """一张能力值表：在基础值上逐项加（RoleData.AddAttribute）。"""

    def __init__(self, start):
        self.base, self.attrs = start, dict(start)

    def add(self, attr, kind, amount):
        if attr not in self.attrs and attr not in DEFAULTS:
            return
        old = self.attrs.get(attr, DEFAULTS.get(attr))
        gain = f32(mul(self.base.get(attr, DEFAULTS.get(attr)), amount) / 100) if kind == PERCENT else amount
        new = add(old, gain)
        new = max(MINIMUM.get(attr, 0), math.ceil(new) if amount > 0 else math.floor(new))
        self.attrs[attr] = new
        if attr in (2, 4):                                         # 上限变了，当前值跟着变
            self.attrs[attr - 1] += new - old

    def add_all(self, bonuses, rate=1):
        for (attr, kind), amount in bonuses.items():
            self.add(attr, kind, mul(amount, rate))


def grown(attrs, kinds, start, grow, lv):
    """属性列 → {(属性, 类型): 值}，同一种先加起来。"""
    out = {}
    for attr, kind, a, b in zip(attrs, kinds, start, grow):
        if attr > 0:
            out[(attr, kind)] = out.get((attr, kind), 0) + math.floor(add(a, mul(lv, b)))
    return out


class Heroes:
    def __init__(self, design):
        self._design = design
        self._points = {r["_attrID"]: r["_indicateValue"] for r in design.table("role_attribute_bonus_rule").values()}
        self._kizuna = sorted((r["_roleScore"], r["_addPercent"]) for r in design.table("kizuna_base_addition").values())

    def _columns(self, table, rid, lv):
        row = self._design.row(table, rid)
        return grown(row["_attrs"], row["_valueTypes"], row["_initValue"], row["_growValue"], lv) if row else {}

    def _orbment_ep(self, role, ranks):
        orb = self._design.row("orbment", role["_orbment"])
        total = 0
        for slot, rank in enumerate(ranks[1:7] if orb else ()):
            if rank > 0:
                steps = [int(x) for x in str(orb["_slotEpsOnUpgrade"][slot]).split(",") if x.strip()]
                total += orb["_slotEpsOnUnlock"][slot] + sum(steps[:rank - 1])
        return total

    def _worn(self, role, kind, item):
        """穿着的一件：(加成, 倍率, 装備ステータスボーナス)。"""
        row = self._design.row("item", item["iid"])
        gear = self._design.row("equipment", row["_param1"]) if row else None
        if not gear:
            return {}, 1, {}
        level = item["attrs"]["enhancement"]["level"]
        group = self._design.row("level", level.get("id", 0))
        lv = level["lv"] - (group["_lvMin"] if group else 0)
        master = {WEAPON: role["_masterWeapon"], ARMOR: role["_masterArmor"]}.get(kind, 0)
        off = master and gear["_mainType"] == kind and gear["_subType"] and gear["_subType"] != master
        extra = {}
        for e in ((item["attrs"].get("eq_extra_attr") or {}).get("attrs") or {}).values():
            key = (int(e["id"]), int(e["value_type"]))
            extra[key] = extra.get(key, 0) + int(e["value"])
        return self._columns("equipment", gear["_id"], lv), OFF_MASTER if off else 1, extra

    def _quartz(self, iid):
        item = self._design.row("item", iid) if iid else None
        row = self._design.row("quartz", item["_param1"]) if item else None
        return grown(row["_attrIds"], row["_attrValueTypes"], row["_attrValues"], row["_attrGrowValues"], 0) if row else {}

    def _kizuna_percent(self, score):
        return max((r for r in self._kizuna if r[0] <= score), default=(0, 0))[1]

    def sheet(self, data, plate=None):
        """data：RoleData.build 的结果；plate：这只的 attr_sum_list。返回 Sheet：attrs 和 base 都是 {RoleAttribute: 值}，没有的属性用 damage.DEFAULTS。"""
        role = self._design.row("role", data["id"])
        group = self._design.row("level", role["_levelGroup"])
        start = base(role, data["level"], group["_lvMin"] if group else 1, self._design.row("element_effect", role["_elementEffect"]))
        sheet = Sheet(start)
        ep = self._orbment_ep(role, data["orbment"])
        sheet.attrs[4] += ep
        sheet.attrs[3] += ep
        sheet.add_all(self._columns("attribute_up", role["_avatarBonus"], (data.get("avatar") or {}).get(str(role["_avatarId"]), 0)))
        for attr, points in (data.get("attr_bonus") or {}).items():
            sheet.add(int(attr), POINT, self._points.get(int(attr), 0) * points)
        for eid, lv in zip(data["equipment"][:2], data["equipment_lv"]):
            sheet.add_all(self._columns("equipment", eid, lv))
        weapon = self._design.row("equipment", data["equipment"][0])
        if weapon:                                                 # 武器说明里的「クリティカル率+N%」：客户端只显示、不算进能力值
            sheet.add(CRITICAL_RATE, POINT, weapon["_wCritical"])
        for kind, item in (data.get("equipment_item") or {}).items():
            bonus, rate, extra = self._worn(role, int(kind), item)
            sheet.add_all(bonus, rate)
            sheet.add_all(extra)
        for iid in data["quartz"]:
            sheet.add_all(self._quartz(iid))
        for a in (plate or {}).values():
            sheet.add(int(a["id"]), int(a["value_type"]), int(a["value"]))
        percent = 0
        for score in data.get("kizuna_members_score") or []:
            percent = add(percent, self._kizuna_percent(score))
        for attr in KIZUNA_ATTRS:
            sheet.add(attr, PERCENT, percent)
        return sheet
