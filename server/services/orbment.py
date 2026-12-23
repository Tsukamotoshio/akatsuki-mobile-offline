"""导力器（戦術オーブメント）的规则和同步数据。除了 fit_defaults 都是纯计算，不改存档；扣费、改账由 modules/orbment.py 做。

规则照客户端自己的检查（PC 源码 Orbment.TestInsertQuartz / TestUnlockSlot / TestUpgradeSlot、Quartz.TestUpgrade，
和手游同一套代码；服务器的结果要和客户端按钮能不能点一致）：
  - 插石英：槽 0 是核心回路（マスタークオーツ），只能装 quartz._type 1；槽 1 – 6 只能装 _type 2，而且
    槽得开着（等级 > 0）、槽有属性（orbment._slotElementTypes 非 0）时石英属性（_elementType）要一样、
    槽等级 ≥ 石英的 _rank、别的槽里没有同一组（_group 非 0）的石英。
  - 开槽：槽锁着（等级 0）；连线（orbment._links，如 "0,1,6,5"：从中心 0 出发的一条线）上排在它前面的槽要先开
    （紧挨中心的第一个槽不受限）；费用 cost[_slotCostsOnUnlock[槽 − 1]]，开了是 1 级。
  - 强化槽：槽开着、没到最高等级；费用 cost[_slotCostsOnUpgrade[槽 − 1] 的第（现等级）项]（逗号分隔，一级一项）。
    最高等级 = 升级费用的项数 + 1；每级加的 EP 在 _slotEpsOnUpgrade，项数比费用少时以 EP 为准（超过了客户端算 EP 会越界）。
  - 石英升级：quartz._costOnUpgrade 和 _rankOnUpgrade（下一级的物品 id）都要有；核心回路还要经验（物品 attr.xp）
    ≥ _xpOnUpgrade，手游的表里都是 0，等于不要。同一格换成下一级，槽号不变。
石英是物品（item._class 6 普通、7 核心回路），石英行 = quartz[item._param1]。

存档（沿用旧实现，按角色实例 uid）：orbments[uid] = {"ranks": {槽: 等级}（只记改过的，其余是表里的默认），
  "master_iid" / "master_sid"（核心回路的物品 id / 背包槽），"iids" / "slots": {槽: 物品 id / 背包槽}}。
  角色自带的石英（orbment._slotDefaultQuartzs）是真的物品，入队时装好（fit_defaults）；拔掉的记 0（master_iid 0、iids[槽] 0）：角色数据（RoleData.quartz）按它盖掉表里的默认石英。
石英放在背包里：装着的只在石英页签（客户端 8），没装的另在倉庫（或リュック）显示一份（旧实现的做法，背包模块的 push_types）。
原版是没装的只在倉庫、装上才进石英页签；客户端看到的一样，存法留到切 SQLite 时统一（3e 装备同样处理）。

同步 512 的 JSON：{"orbments": {uid: {"id": 导力器, "master_quartz_sid": 背包槽, "slot_ranks": {槽: 等级},
  "slot_quartz_iids": {槽: 物品}, "slot_quartz_sids": {槽: 背包槽}}}}。客户端按背包槽去石英页签找石英；
  找不到会插进一个空石英、之后面板出错，所以记录里的物品已经不在背包的槽不发（槽号失效的按物品 id 重新找一格）。
"""
import json

from .bag import QUARTZ, find, grant, key_iid
from .role_data import instances, slot_max_rank

SLOTS = 6
MASTER, NORMAL = 1, 2                            # quartz._type
QUARTZ_CLASSES = (6, 7)


def _steps(column):
    return [int(x) for x in str(column).split(",") if x.strip()]


def cost_parts(row):
    """cost 行 → ([(货币, 数量)], [(物品, 数量)])，空格子去掉。"""
    row = row or {}
    curr = [(t, a) for t, a in zip(row.get("_currType", []), row.get("_currAmount", [])) if t and a]
    items = [(i, a) for i, a in zip(row.get("_itemId", []), row.get("_itemAmount", [])) if i and a]
    return curr, items


class Orbments:
    def __init__(self, design):
        self._role, self._orb, self._quartz, self._item, self._cost = (
            design.table(n) for n in ("role", "orbment", "quartz", "item", "cost"))

    def of_role(self, rid):
        return self._orb.get((self._role.get(rid) or {}).get("_orbment"))

    def quartz(self, iid):
        """物品对应的石英行；不是石英给 None。"""
        item = self._item.get(iid) or {}
        return self._quartz.get(item.get("_param1")) if item.get("_class") in QUARTZ_CLASSES else None

    def cost(self, cost_id):
        return cost_parts(self._cost.get(cost_id))

    max_rank = staticmethod(slot_max_rank)

    def ranks(self, orb, mine):
        """各槽现在的等级 {槽: 等级}：表里的默认，改过的按存档，钳到最高等级。"""
        saved = {int(k): int(v) for k, v in ((mine or {}).get("ranks") or {}).items()}
        return {s: min(saved.get(s, orb["_slotDefaultRanks"][s - 1]), self.max_rank(orb, s)) for s in range(1, SLOTS + 1)}

    def can_insert(self, orb, ranks, groups, slot, quartz):
        """groups：{槽: 别的槽现在装着的石英的组}。"""
        if not quartz:
            return False
        if slot == 0:
            return quartz["_type"] == MASTER
        if not 1 <= slot <= SLOTS or quartz["_type"] != NORMAL or ranks[slot] <= 0:
            return False
        element = orb["_slotElementTypes"][slot - 1]
        if element and element != quartz["_elementType"]:
            return False
        if ranks[slot] < quartz["_rank"]:
            return False
        return not quartz["_group"] or all(g != quartz["_group"] for s, g in groups.items() if s != slot)

    def unlock_cost(self, orb, ranks, slot):
        """开槽的 cost 行号；不能开给 None。"""
        if not 1 <= slot <= SLOTS or ranks[slot] > 0:
            return None
        for line in orb["_links"]:
            path = _steps(line)
            if slot in path[2:] and ranks.get(path[path.index(slot) - 1], 0) <= 0:
                return None
        return orb["_slotCostsOnUnlock"][slot - 1]

    def upgrade_cost(self, orb, ranks, slot):
        """强化槽的 cost 行号；不能强化给 None。"""
        if not 1 <= slot <= SLOTS or ranks[slot] <= 0 or ranks[slot] >= self.max_rank(orb, slot):
            return None
        return _steps(orb["_slotCostsOnUpgrade"][slot - 1])[ranks[slot] - 1]

    def upgrade(self, iid, xp):
        """石英升级：(下一级的物品 id, cost 行号)；不能升给 None。xp 是这一格物品的 attr.xp。"""
        q = self.quartz(iid)
        if not q or not q["_costOnUpgrade"] or not q["_rankOnUpgrade"] or q["_rankOnUpgrade"] not in self._item:
            return None
        if q["_type"] == MASTER and xp < q["_xpOnUpgrade"]:
            return None
        return q["_rankOnUpgrade"], q["_costOnUpgrade"]

    def fit_defaults(self, s, rules):
        """还没有石英记录的角色（新入队的）：发自带的石英装上。改 s 的 items、orbments，返回新的背包槽。
        一只只发一次：觉醒换了形态、强化返还之后，表里的默认石英槽只补记 0（没装）。"""
        slots, books = [], s.setdefault("orbments", {})
        for _, uid, rid in instances(s):
            mine, defaults = books.setdefault(uid, {}), (self.of_role(rid) or {}).get("_slotDefaultQuartzs", ())
            joined = "iids" not in mine
            iids = mine.setdefault("iids", {})
            for n, iid in enumerate(defaults, 1):
                if not self.quartz(iid) or str(n) in iids:
                    continue
                iids[str(n)] = iid if joined else 0
                if joined:
                    slot = grant(s, rules, iid, 1, False, attr={})[0][1]
                    mine.setdefault("slots", {})[str(n)] = slot
                    slots.append(slot)
        return slots

    def payload(self, state):
        """同步 512 的 JSON，和要回写的背包槽修正 {uid: {"master_sid": 槽, "slots": {槽: 背包槽}}}。"""
        items, books, out, fixes = state.get("items") or {}, state.get("orbments") or {}, {}, {}
        by_iid = {}
        for key, rec in items.items():
            if rec.get("bp") == QUARTZ and rec.get("a", 0) > 0:
                by_iid.setdefault(key_iid(key), []).append(rec["slot"])

        def locate(iid, sid):
            slots = sorted(by_iid.get(iid, ()))
            return (sid if sid in slots else slots[0]) if slots else None

        for _, uid, rid in instances(state):
            orb = self.of_role(rid)
            if not orb or uid in out:
                continue
            mine = books.get(uid) or {}
            qi, qs, fix = {}, {}, {}
            for s, iid in sorted((mine.get("iids") or {}).items(), key=lambda kv: int(kv[0])):
                iid, old = int(iid or 0), int((mine.get("slots") or {}).get(s) or 0)
                sid = locate(iid, old) if iid else None
                if sid is None:
                    continue
                if sid != old:
                    fix.setdefault("slots", {})[str(s)] = sid
                qi[str(s)], qs[str(s)] = iid, sid
            master = int(mine.get("master_iid") or 0)
            msid = locate(master, int(mine.get("master_sid") or 0)) if master else None
            if master and msid != int(mine.get("master_sid") or 0) and msid is not None:
                fix["master_sid"] = msid
            if fix:
                fixes[uid] = fix
            out[uid] = {"id": orb["_id"], "master_quartz_sid": msid or 0,
                        "slot_ranks": {str(s): r for s, r in self.ranks(orb, mine).items()},
                        "slot_quartz_iids": qi, "slot_quartz_sids": qs}
        return json.dumps({"orbments": out}, ensure_ascii=False, separators=(",", ":")), fixes
