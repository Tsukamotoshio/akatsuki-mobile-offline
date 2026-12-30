"""星石（メディカルクォーツ）和星盘（StarPlate）：镶嵌、取下、强化、LINE 选择 / 开放。规则从旧实现整理过来，
改成纯函数：校验全过才改存档（抛 Failed 时 s 没动）；s 是工作副本；推送由模块做。

星石数据模型（客户端反编译）：星石是背包物品（class 16，页签 16），每颗一个实例（不叠加），
item.attr["star_stone"] = StarStoneData：star_stone_uid（"item-<背包槽>"）/ item_id / item_sid / backpack_type / stone_design_id（item._param1）/
insert_plate_role_uid（镶在谁的星盘上）/ extra_rule_first / element_sum_tbl（七元素点数）/ level_tbl {id 等级组, type, uid, lv, xp} / attr_ver / attr_list。
客户端只在整个背包同步（82）时才把 class 16 的物品登记成星石，145 增量不登记，所以改动之后要另推星石模块：
  1 更新 [uid, StarStoneData JSON]、2 移除 [uid]；星盘模块 1 更新 [角色 uid, StarPlateData JSON]。
星盘存档 star_plates[角色实例 uid] = {role_group_id, choose_slot_skill_group_id（当前 LINE，0 = なし）, star_stone_list {孔: 星石 uid},
  open_slot_skill_group_list {LINE 组: 1}, attr_sum_list {序号: {id, value_type, value}}}。

规则：
  - 镶嵌：孔要有这颗星石的元素（star_plate._slotElement 按当前 LINE 组取，0 = 不限）；同一 _insertGroup 的星石全盘只能装一颗（用户 2026-10-20 确认）；
    星石原来镶在别的角色上的先从那边摘掉；不在当前 LINE 有效孔（_activeSlot）里的也能装，只是七元素 / LINE 技能不计，属性照加。
  - 属性合计（attr_sum_list）= 所有已镶嵌星石的 attr_list 之和，和当前 LINE 无关（客户端 PlayerStarPlate.GetAttrs 直接遍历它，
    预览换石时还要从里面减掉该孔现在的星石）。
  - 强化：最后一个是目标，前面是被吃掉的（必须是没镶嵌的）；经验 = item_exp[(目标星石的 _expGroup, 被吃星石的等级)]，等级照客户端
    Level.CalcNewLv；费用 = cost[_upgradePrice] 按每级吃到的比例逐级累加、向上取整、每项至少 1（客户端 UITransmuteCost 同式）。
    目标可以是已镶嵌的星石（强化按钮在星盘的星石列表上）。
  - 开放 LINE：费用是 star_plate._openSlotCostId（cost 表），没有行就免费；货币 / 物品够才开。
  - 星石属性（attr_list）的数值表不在客户端数据里，按社区考证（白龍 blog 2019-09 / 10「メディカルクォーツ」+ wikiwiki，自定标注）：
    rank = 等级组 2001 – 2007（其余回退 item._rarity）；rank 1 – 5 一条基础属性，rank 6 – 7 再有一条追加属性；基础属性从 HP / EP / STR / ATS / DEF / ADF
    里按 uid 种子随机一项，数值按「副属性」（除主属性外点数最高的元素）在 A 表里是否含该项取 Base A / Base B；追加属性固定 rank 1 的 Base B。
"""
import json
import math
import random
import zlib

from ..ids import C_STAR_PLATE, C_STAR_STONE
from . import bag as B
from . import currency as CUR
from .orbment import cost_parts
from .role_data import instances
from .role_training import Failed

STONE_CLASS, BP_STONE = 16, 16
ATTR_VER = 3                                    # 3：HP / EP 从当前值（1、3）改成上限（2、4），和石英、装备一样，角色属性才加得上
_ATTR_IDS = (2, 4, 6, 7, 8, 9)                  # 最大 HP / 最大 EP / STR / DEF / ATS / ADF
_RANK_BASE = {r: {2: hp, 4: ep, 6: ep, 7: df, 8: ep, 9: df} for r, hp, ep, df in
              ((1, 50, 5, 15), (2, 100, 10, 30), (3, 150, 15, 45), (4, 200, 20, 60), (5, 250, 25, 75), (6, 300, 30, 90), (7, 500, 50, 150))}
_RANK_A = {r: {2: hp, 4: ep, 6: ep, 7: df, 8: ep, 9: df} for r, hp, ep, df in
           ((1, 100, 10, 30), (2, 150, 15, 45), (3, 200, 20, 60), (4, 250, 25, 75), (5, 300, 30, 90), (6, 350, 35, 105), (7, 600, 60, 180))}
_A_STATS = {1: (2, 7), 2: (2, 9), 3: (6, 7), 4: (9, 4), 5: (8, 6), 6: (9, 7), 7: (8, 4)}      # 地水火風時空幻 → 副属性 A 表含的两项


def uid_of_slot(slot):
    return "item-%d" % int(slot)


def slot_of_uid(uid):
    text = str(uid or "")
    return int(text[5:]) if text.startswith("item-") and text[5:].isdigit() else 0


class Stones:
    def __init__(self, design):
        self._d = design
        self._item, self._stone, self._level, self._ival = (design.table(n) for n in ("item", "star_stone", "level", "level_ival"))
        self._exp = {(r["_group"], r["_lv"]): r["_exp"] for r in design.table("item_exp").values()}

    def is_stone(self, iid):
        return self._item.get(iid, {}).get("_class") == STONE_CLASS

    def row(self, iid):
        return self._stone.get(self._item.get(iid, {}).get("_param1")) or {}

    # ---- 等级 ----
    def lv_min(self, group):
        return (self._level.get(group) or {}).get("_lvMin", 0)

    def _caps(self, group):
        row = self._level.get(group) or {}
        lo, hi, start = row.get("_lvMin", 0), row.get("_lvMax", 0), row.get("_ivalIdStart", 0)
        return {lv: ((self._ival.get(start + lv - lo) or {}).get("_xpCap", 0), bool((self._ival.get(start + lv - lo) or {}).get("_lvAutoUpdate"))) for lv in range(lo, hi + 1)}, hi

    def level_up(self, group, lv, xp, gain):
        """客户端 Level.CalcNewLv。返回 (新等级, 新经验, [(等级, 这一级吃到的比例)])。"""
        caps, hi = self._caps(group)
        proc = []
        for _ in range(200):
            if gain <= 0 or lv >= hi:
                return lv, (0 if lv >= hi else xp), proc
            cap, auto = caps.get(lv, (0, False))
            need = max(cap - xp, 0)
            if need <= 0:
                if not auto:
                    return lv, cap, proc
                proc.append((lv, 1.0))
                lv, xp = lv + 1, 0
            elif gain >= need:
                proc.append((lv, 1.0))
                if auto:
                    lv, xp, gain = lv + 1, 0, gain - need
                else:
                    return lv, cap, proc
            else:
                proc.append((lv, gain / float(cap or 1)))
                return lv, xp + gain, proc
        return lv, xp, proc

    def sacrifice_exp(self, iid, lv):
        return self._exp.get((self.row(iid).get("_expGroup"), lv), 0)

    def upgrade_cost(self, iid, proc):
        """强化费用：({货币: 数}, {物品: 数})。"""
        row = self._d.row("cost", self.row(iid).get("_upgradePrice"))
        curr, items = {}, {}
        for _, rate in proc:
            if rate <= 0:
                continue
            for out, kind in ((curr, 0), (items, 1)):
                keys, vals = (("_currType", "_currAmount"), ("_itemId", "_itemAmount"))[kind]
                for t, a in zip((row or {}).get(keys, []), (row or {}).get(vals, [])):
                    if t and a:
                        out[t] = out.get(t, 0) + max(int(math.ceil(rate * a)), 1)
        return curr, items

    # ---- 星石数据 ----
    def new_stone(self, iid, slot):
        """新星石的 StarStoneData（uid 要和背包 uid 一致）。"""
        row, uid = self.row(iid), uid_of_slot(slot)
        group = row.get("_levelGroup", 0)
        ss = {"star_stone_uid": uid, "item_id": iid, "item_sid": slot, "backpack_type": BP_STONE,
              "stone_design_id": self._item.get(iid, {}).get("_param1", 0), "insert_plate_role_uid": "", "extra_rule_first": 0,
              "element_sum_tbl": {str(i): row["_element%d" % i] for i in range(1, 8) if row.get("_element%d" % i)},
              "level_tbl": {"id": group, "type": 0, "uid": uid, "lv": self.lv_min(group), "xp": 0}, "attr_ver": ATTR_VER, "attr_list": {}}
        ss["attr_list"] = self.attr_list(iid, ss)
        return ss

    def _rank(self, iid):
        group = self.row(iid).get("_levelGroup", 0)
        return group - 2000 if 2001 <= group <= 2007 else max(1, min(7, self._item.get(iid, {}).get("_rarity", 1)))

    def attr_list(self, iid, ss):
        main = self.row(iid).get("_slotElementType", 0)
        elems = {int(k): int(v) for k, v in (ss.get("element_sum_tbl") or {}).items() if int(k) and int(v) > 0}
        if not elems and main:
            elems[main] = 1
        if not elems:
            return {}
        rank = self._rank(iid)
        others = sorted(((n, e) for e, n in elems.items() if e != main), key=lambda t: (-t[0], t[1]))
        sub = others[0][1] if others else main
        seed = (zlib.crc32(str(ss.get("star_stone_uid") or ss.get("item_sid") or 0).encode()) & 0xffffffff) * 1000003 + iid
        rng = random.Random(seed)
        basic = rng.choice(_ATTR_IDS)
        stats = [(basic, (_RANK_A if basic in _A_STATS.get(sub, ()) else _RANK_BASE)[rank][basic])]
        if rank >= 6:
            extra = rng.choice(_ATTR_IDS)
            stats.append((extra, _RANK_BASE[1][extra]))
        return {str(i): {"id": st, "value_type": 1, "value": val} for i, (st, val) in enumerate(stats)}

    # ---- 背包里找星石 ----
    def data(self, rec, iid):
        """背包记录的 StarStoneData，没有就补一份；属性是按旧规则算的就重算（同一颗随机到的还是那几项）。"""
        attr = rec.setdefault("attr", {})
        if not isinstance(attr.get("star_stone"), dict):
            attr["star_stone"] = self.new_stone(iid, rec["slot"])
        stone = attr["star_stone"]
        if stone.get("attr_ver") != ATTR_VER:
            stone.update(attr_ver=ATTR_VER, attr_list=self.attr_list(iid, stone))
        return stone

    def find(self, s, uid):
        """(背包槽, 物品 id, 记录, StarStoneData)；没有给 None。没有星石数据的记录当场补一份。"""
        slot = slot_of_uid(uid)
        key, rec = B.find(s, slot) if slot else (None, None)
        if not rec or not self.is_stone(B.key_iid(key)):
            return None
        iid = B.key_iid(key)
        return slot, iid, rec, self.data(rec, iid)

    # ---- 星盘 ----
    def plate(self, s, uid, group):
        book = s.setdefault("star_plates", {})
        entry = book.get(uid)
        if not isinstance(entry, dict):
            entry = book[uid] = {}
        entry["role_group_id"] = entry.get("role_group_id") or group
        entry.setdefault("choose_slot_skill_group_id", 0)
        entry.setdefault("star_stone_list", {})
        entry.setdefault("open_slot_skill_group_list", {})
        entry.setdefault("attr_sum_list", {})
        entry.setdefault("_v", 2)
        return entry

    def plate_row(self, group, line):
        """这个角色组的 LINE 组的设计行（_level 最小的那行）。"""
        rows = [r for r in self._d.table("star_plate").values() if r["_roleGroup"] == group and r["_slotSkillGroup"] == line]
        return min(rows, key=lambda r: r["_level"]) if rows else None

    def socket_element(self, group, line, socket):
        row = self.plate_row(group, line)
        vals = [int(x) for x in str((row or {}).get("_slotElement") or "").split(",") if x != ""]
        return vals[socket - 1] if 0 < socket <= len(vals) else 0

    def active_sockets(self, group, line):
        row = self.plate_row(group, line)
        raw = {int(x) for x in str((row or {}).get("_activeSlot") or "").split(",") if x.strip()}
        return raw or None

    def element_sum(self, s, entry, group):
        """镶着的星石的七元素点数 {1–7: 合计}：选了 LINE 时只算它的有效孔。"""
        total = dict.fromkeys(range(1, 8), 0)
        line = int(entry.get("choose_slot_skill_group_id") or 0)
        active = (self.active_sockets(group, line) or ()) if line else None
        for socket, uid in (entry.get("star_stone_list") or {}).items():
            got = self.find(s, uid) if active is None or int(socket) in active else None
            for element, n in ((got[3].get("element_sum_tbl") or {}).items() if got else ()):
                total[int(element)] += int(n)
        return total

    def line_rows(self, s, uid, group, learned):
        """当前 LINE 生效的星盘行：角色学了的技能组里，有效孔的星石元素够的最高一级（客户端 StarPlateData.GetMaxLvLevelSkillDataList）。"""
        entry = (s.get("star_plates") or {}).get(uid) or {}
        line, owned, total, best = int(entry.get("choose_slot_skill_group_id") or 0), {sid // 10 * 10 + 1 for sid in learned}, self.element_sum(s, entry, group), {}
        for row in self._d.table("star_plate").values() if line else ():
            if row["_roleGroup"] == group and row["_slotSkillGroup"] == line and row["_skillGroup"] in owned and all(total[i] >= row["_element%dNeed" % i] for i in range(1, 8)):
                best[row["_skillGroup"]] = max(best.get(row["_skillGroup"], row), row, key=lambda r: r["_level"])
        return [row["_id"] for _, row in sorted(best.items())]

    def recalc(self, s, uid, group):
        entry, total = self.plate(s, uid, group), {}
        for socket, stone_uid in (entry["star_stone_list"] or {}).items():
            got = self.find(s, stone_uid)
            for a in ((got[3].get("attr_list") or {}).values() if got else ()):
                key = (int(a.get("id") or 0), int(a.get("value_type") or 0))
                total[key] = total.get(key, 0) + int(a.get("value") or 0)
        entry["attr_sum_list"] = {str(i): {"id": k[0], "value_type": k[1], "value": v} for i, (k, v) in enumerate(sorted(total.items()))}

    def plate_json(self, s, uid, group):
        """客户端照着合计表逐个元素取数，少一个键星盘界面就打不开，所以七个都给。"""
        e = self.plate(s, uid, group)
        stones = {k: self.find(s, v) for k, v in (e.get("star_stone_list") or {}).items() if v}
        return json.dumps({"role_group_id": int(e.get("role_group_id") or 0), "choose_slot_skill_group_id": int(e.get("choose_slot_skill_group_id") or 0),
                           "star_stone_list": {str(k): str(v) for k, v in (e.get("star_stone_list") or {}).items() if v},
                           "star_stone_element_type_list": {str(k): self.row(got[1])["_slotElementType"] for k, got in stones.items() if got},
                           "all_stone_element_sum_tbl": {str(k): n for k, n in self.element_sum(s, e, group).items()},
                           "open_slot_skill_group_list": {str(k): int(v) for k, v in (e.get("open_slot_skill_group_list") or {}).items()},
                           "attr_sum_list": e.get("attr_sum_list") or {}}, ensure_ascii=False, separators=(",", ":"))

    # ---- 操作 ----
    def choose_line(self, s, uid, line):
        """换当前 LINE：0 = なし，其余要是这个角色组有的、已经开放的。"""
        group = self.role_group_of(s, uid)
        if group is None:
            raise Failed("角色不存在")
        entry = self.plate(s, uid, group)
        if line and not (self.plate_row(group, line) and entry["open_slot_skill_group_list"].get(str(line))):
            raise Failed("LINE %d 不存在或还没开放" % line)
        entry["choose_slot_skill_group_id"] = line

    def role_group_of(self, s, uid):
        rid = next((r for _, u, r in instances(s) if u == uid), None)
        return (self._d.row("role", rid) or {}).get("_roleGroup", 0) if rid else None

    def insert(self, s, group, socket, role_uid, stone_uid):
        """镶嵌。返回 {"stones": [uid], "plates": [角色 uid]}（要推送的）。"""
        got = self.find(s, stone_uid)
        mine = self.role_group_of(s, role_uid)
        if not got or mine is None:
            raise Failed("找不到星石 %s 或角色 %s" % (stone_uid, role_uid))
        _, iid, _, ss = got
        row, entry = self.row(iid), self.plate(s, role_uid, mine)
        element = self.socket_element(mine, int(entry.get("choose_slot_skill_group_id") or 0), socket)
        if element and row.get("_slotElementType") != element:
            raise Failed("孔 %d 要元素 %d" % (socket, element))
        for k, other_uid in (entry["star_stone_list"] or {}).items():
            other = self.find(s, other_uid)
            if int(k) != socket and other and self.row(other[1]).get("_insertGroup") == row.get("_insertGroup"):
                raise Failed("孔 %s 已经有同组的星石" % k)
        plates = [role_uid]
        previous = str(ss.get("insert_plate_role_uid") or "")
        if previous:
            old = self.plate(s, previous, self.role_group_of(s, previous) or 0)
            for k, u in list(old["star_stone_list"].items()):
                if u == stone_uid:
                    old["star_stone_list"].pop(k)
            self.recalc(s, previous, old["role_group_id"])
            plates.append(previous)
        replaced = entry["star_stone_list"].get(str(socket))
        if replaced:
            gone = self.find(s, replaced)
            if gone:
                gone[3]["insert_plate_role_uid"] = ""
        ss["insert_plate_role_uid"] = role_uid
        entry["star_stone_list"][str(socket)] = stone_uid
        self.recalc(s, role_uid, mine)
        return {"stones": [stone_uid] + ([replaced] if replaced else []), "plates": plates}

    def take_out(self, s, socket, stone_uid):
        got = self.find(s, stone_uid)
        if not got:
            raise Failed("找不到星石 %s" % stone_uid)
        ss, role_uid = got[3], str(got[3].get("insert_plate_role_uid") or "")
        ss["insert_plate_role_uid"] = ""
        plates = []
        if role_uid:
            entry = self.plate(s, role_uid, self.role_group_of(s, role_uid) or 0)
            for k, u in list(entry["star_stone_list"].items()):
                if u == stone_uid:
                    entry["star_stone_list"].pop(k)
            self.recalc(s, role_uid, entry["role_group_id"])
            plates.append(role_uid)
        return {"stones": [stone_uid], "plates": plates}

    def strengthen(self, s, uids):
        """强化：uids 最后一个是目标。返回 {"stones", "removed", "plates", "changes", "updates"}。"""
        if len(uids) < 2 or len(set(uids)) != len(uids):
            raise Failed("要一个目标和至少一颗素材")
        target = self.find(s, uids[-1])
        if not target:
            raise Failed("找不到目标星石")
        sacrifices = [self.find(s, u) for u in uids[:-1]]
        if not all(sacrifices) or any(g[3].get("insert_plate_role_uid") for g in sacrifices):
            raise Failed("素材不存在或已经镶嵌")
        tss = target[3]
        level = tss.setdefault("level_tbl", {})
        gain = sum(self.sacrifice_exp(g[1], int((g[3].get("level_tbl") or {}).get("lv") or 0)) for g in sacrifices)
        new_lv, new_xp, proc = self.level_up(level.get("id", 0), int(level.get("lv") or 0), int(level.get("xp") or 0), gain)
        if gain <= 0 or not proc:
            raise Failed("这些素材给不了经验（或目标已经满级）")
        curr, items = self.upgrade_cost(target[1], proc)
        equipped = B.equipped_slots(s.get("orbments"))
        if (curr and not CUR.can_pay(s, sorted(curr.items()))) or any(B.count(s, i, equipped) < n for i, n in items.items()):
            raise Failed("费用不够")
        paid, updates = CUR.spend(s, sorted(curr.items())) if curr else (True, [])
        if not paid:
            raise RuntimeError("费用校验过了却扣不掉")
        changes = []
        for iid, n in items.items():
            changes += B.take(s, iid, n, equipped)[1]
        for slot, _, _, _ in sacrifices:
            taken, more = B.take_slot(s, slot, 1, equipped)
            if not taken:
                raise RuntimeError("素材 %d 校验过了却扣不掉" % slot)
            changes += more
        level["lv"], level["xp"] = new_lv, new_xp
        role_uid = str(tss.get("insert_plate_role_uid") or "")
        plates = []
        if role_uid:
            self.recalc(s, role_uid, self.role_group_of(s, role_uid) or 0)
            plates.append(role_uid)
        return {"stones": [uids[-1]], "removed": [uid_of_slot(g[0]) for g in sacrifices], "plates": plates, "changes": changes, "updates": updates}

    def open_line(self, s, uid, line):
        group = self.role_group_of(s, uid)
        if group is None:
            raise Failed("角色不存在")
        row = next((r for r in self._d.table("star_plate").values() if r["_roleGroup"] == group and r["_slotSkillGroup"] == line), None)
        if not row:
            raise Failed("没有这个 LINE 组")
        if self.plate(s, uid, group)["open_slot_skill_group_list"].get(str(line)):
            return {"changes": [], "updates": []}                   # 已经开了：不再收费（连点、重放）
        currencies, items = cost_parts(self._d.row("cost", row["_openSlotCostId"]))
        equipped = B.equipped_slots(s.get("orbments"))
        if not CUR.can_pay(s, currencies) or any(B.count(s, i, equipped) < n for i, n in items):
            raise Failed("开放 LINE 的费用不够")
        paid, updates = CUR.spend(s, currencies) if currencies else (True, [])
        if not paid:
            raise RuntimeError("费用校验过了却扣不掉")
        changes = []
        for iid, n in items:
            changes += B.take(s, iid, n, equipped)[1]
        self.plate(s, uid, group)["open_slot_skill_group_list"][str(line)] = 1
        return {"changes": changes, "updates": updates}

    # ---- 推送 ----
    def messages(self, s, result):
        """操作之后要推的（模块哈希, u32, strs）：星石更新 / 移除、星盘全量。s 是提交后的状态。"""
        out = []
        for uid in result.get("stones", []):
            got = self.find(s, uid)
            if got:
                out.append((C_STAR_STONE, [[1], []], [[uid, json.dumps(got[3], ensure_ascii=False, separators=(",", ":"))]]))
        for uid in result.get("removed", []):
            out.append((C_STAR_STONE, [[2], []], [[uid]]))
        for uid in dict.fromkeys(result.get("plates", [])):
            out.append((C_STAR_PLATE, [[1], []], [[uid, self.plate_json(s, uid, self.role_group_of(s, uid) or 0)]]))
        return out
