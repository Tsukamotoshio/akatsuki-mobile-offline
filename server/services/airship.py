"""飞行船：船等级、舱位、舱室、船员、设备、生产、加成。纯函数，改的是存档字典 s；抛 Refused 时改动可能只做了一半，调用方丢掉工作副本。

存档键 airship（沿用旧实现）：
  "rank" 船等级、"unlocked" [开放的舱位]、"expeditions" {舱位: 遠征}（遠征模块写），
  "cabins" {舱位: 舱室}、"storage" {仓库位: 舱室}。舱室 = {"cabin_id", "origin_id", "slot_id", "level", "crew": [uid], "tech": [设备],
  "produce_line": {线: {"recipe", "count", "total" 没缩短时的秒数, "end" 完成时刻}}, "expires": 使用时限到什么时候（没有时限的舱室没有这个键）}。
存档键 ship_bonus：{"1": リュック, "2": 倉庫, "6": 遺物保管（キューブ）各加几格, "crew": 角色栏加几个}，飞行船有变化时重算，bag / role_instances 算上限时读
  （wiki「乗船人数とは、所持できるキャラクター数のこと」；这四个上限客户端只显示，由服务器执行）。

规则来自客户端（手游反汇编 CabinDataInfo、CabinCrewBonusCalculator、UICabinUtil、UICabinManage；没列的和 PC 版源码一致）：
  - 加成：每个舱室最多 5 组，每组 3 个值 = int(表值 + 设备 + 船员)，手游全程浮点、最后才取整（PC 是每个船员先取整）。
    最终值：战斗 EXP、セピス 取第 2 个，探索技能 0，其余取第 1 个；超过 _addition_limit 截断。不认识的类型（表里有 21）是 0。
  - 使用时限：表里 _add_time_min 不是 0 的舱室（EX）。买的时候给一份，之后 AddCabinTime 按买价再加一份；剩余 900 小时以上不能再加，
    到期了还能加（文本 800175、800176、800178）。到期的舱室客户端只禁掉生产，加成照算，这里一样。
  - 生产时间 = 批数 × _recipe_time 分钟，按全船「製作時間短縮」百分比减；取消不退材料（文本 800118）。
  - 加速做完就直接收取（客户端点加速前先查背包满没满，之后等的是收取应答）。加速、直接生产收 BC（手游 _recipe_ap 全是 0）：_recipe_bc × 批数，加速按剩余时间折算，分母是没缩短的时间（客户端 HandleStartProduce 自己算的就是这个）；_recipe_bc 是 0 的不能加速。
  - 素材用的角色（_nonRegular）和試練の道编成里的角色不能当船员；全船乘员总数不限制；出售舱室所得放不下就不能卖。
  - 新存档从 0 级开始。旧实现买的 EX 舱室没有 expires，算到期。
  - 每批按 _recipe_rate 抽一格。类型 12、14 出货币，其余出物品。放不下就不能收。
"""
import math
import random

from . import bag as B
from . import currency as CUR
from .mail import bag_fits
from .orbment import cost_parts
from . import team as TM
from .role_data import instances
from .trigger import COMPLETED

KEY, BONUS_KEY = "airship", "ship_bonus"
KEYS = (KEY, BONUS_KEY, "currencies", *B.STORE)
READ = ("quests", "player_lv", "orbments", "backpack_buys", *TM.READ)
BC, MIRA = 1, 16
GATES = {1: 9, 2: 14, 3: 18}                                       # 船型 → 舱位数（AirshipDefine）
MEDIUM_GATES = {11}                                                # 只放大舱室的舱位（场景包 CabinCtrl._cabinGates）
NOT_SOLD = (1, 8)                                                  # CabinType：商店里没有的
MAX_LIFE = 3240000                                                 # UICabinManage.MAX_LIFE_TIME_SEC
IDLE, PRODUCING, EXPEDITION = 11, 12, 15                           # RoleBehavior
CREW_MAX, STORAGE, CONSERVE, BACKPACK, MORALE = 1, 2, 3, 4, 5      # BonusType
LINES, EXPLORATION, RECIPE, TIME_DOWN, BATTLE_EXP, SEPITH = 7, 8, 12, 13, 14, 15
SECOND_VALUE, KNOWN = (BATTLE_EXP, SEPITH), range(1, 17)
CURRENCY_RECIPES = (12, 14)
COOKING_ORIGINS, COOKING_RECIPES = (310, 380, 820), (1, 15)        # 「調理室で料理を作る」
ELEMENT_STONES = range(75602, 75606)                               # 琥耀色、蒼耀色、紅耀色、翠耀色の強化石：資材加工室「四種類の属性強化石」
DONE_TOLERANCE = 3                                                 # 客户端的倒计时可能比服务器快几秒
MAX_TIME_DOWN = 90
CREW_LUCK, CREW_SCORE = 15, 16                                     # crewmod._para
LEVEL, QUEST = 3, 2                                                # upgrade._condition
ATTRIBUTES = {4: 2, 5: 4, 6: 6, 7: 7, 8: 8, 9: 9, 10: 10, 11: 12, 12: 13, 13: 11, 14: 14}       # crewmod._para → RoleAttribute


class Refused(Exception):
    pass


def new():
    return {"rank": 0, "cabins": {}, "storage": {}, "unlocked": [], "expeditions": {}}


def behaviors(s):
    """{uid: RoleBehavior}：主编成里的和船上的，空闲的不在里面。"""
    st, out = s.get(KEY) or {}, TM.positions(s)
    for slot, cab in (st.get("cabins") or {}).items():
        out.update(dict.fromkeys(cab["crew"], busy(st, slot) or IDLE))
    return out


def away(s):
    """正在遠征的 uid：不能进编成、下船。"""
    return {uid for task in ((s.get(KEY) or {}).get("expeditions") or {}).values() for uid in task["members"]}


def busy(st, slot):
    """舱室正在做的事：遠征、生产，闲着是 0。"""
    if (st.get("expeditions") or {}).get(str(slot)):
        return EXPEDITION
    return PRODUCING if any((st["cabins"][str(slot)].get("produce_line") or {}).values()) else 0


def crew_params(data, attrs, score):
    """船员加成取的属性 {_para: 值}（GetRoleParaValue）。data：RoleData；attrs：最终能力值；score：战斗评价。"""
    return {1: data["level"], 3: data["rarity"], **{para: attrs[a] for para, a in ATTRIBUTES.items()}, CREW_LUCK: data["luck"], CREW_SCORE: score}


def _formula(kind, a, b, c, d):
    if kind == 1:
        return a / b
    if kind == 2:
        return a / b + c / d
    return a / 100 * b if kind == 3 else 0


def _round(x):
    return math.floor(x + 0.5)


def upgradable(design, s):
    """船现在升得了的那一级，升不了是 0。"""
    ship = Ship(design, s, None, 0)
    try:
        ship.check(ship.upgrade_price())
    except Refused:
        return 0
    return ship.st["rank"] + 1


class Ship:
    """crew：fn(uid) → crew_params，查不到的角色给 {}；now：现在（epoch 秒）。"""

    def __init__(self, design, s, crew, now, rng=random):
        self.design, self.s, self._crew, self.now, self.rng = design, s, crew, now, rng
        self.st = s.get(KEY) or new()
        self._params, self.changes, self.updates, self.counts = {}, [], [], {}

    # ---- 表 ----
    def rank_row(self, rank):
        return next((r for r in self.design.table("airship_upgrade").values() if r["_shipRank"] == rank), None)

    def _cost(self, cid, times=1):
        """→（货币, 物品）。0 是免费；表里没有的不能用。"""
        row = self.design.row("cost", cid)
        if cid and not row:
            raise Refused("费用 %s 不在表里" % cid)
        return tuple([(k, n * times) for k, n in part] for part in cost_parts(row))

    def _origin(self, cab):
        return self.design.row("cabin", cab["origin_id"])

    def cabin(self, slot, where="cabins"):
        cab = self.st[where].get(str(slot))
        if not cab:
            raise Refused("%s 的 %s 号位没有舱室" % (where, slot))
        return cab

    def _row(self, cab):
        return self.design.row("cabin", cab["cabin_id"])

    # ---- 收支 ----
    def check(self, cost):
        """付得起才返回 {物品: 数}，不扣。"""
        curr, items = cost
        equipped = B.equipped_slots(self.s.get("orbments"))
        need = {}
        for iid, n in items:
            need[iid] = need.get(iid, 0) + n
        if not CUR.can_pay(self.s, curr) or any(B.count(self.s, iid, equipped) < n for iid, n in need.items()):
            raise Refused("付不起 %s" % (cost,))
        return need

    def pay(self, cost):
        need, equipped = self.check(cost), B.equipped_slots(self.s.get("orbments"))
        if cost[0]:
            self.updates += CUR.spend(self.s, cost[0])[1]
        for iid, n in need.items():
            self.changes += B.take(self.s, iid, n, equipped)[1]

    def give(self, curr, items):
        """发货币和物品（{id: 数}）；物品放不下就都不发。"""
        equipped = B.equipped_slots(self.s.get("orbments"))
        if not bag_fits(self.design, self.s, items, equipped):
            raise Refused("背包放不下 %s" % items)
        for t, n in sorted(curr.items()):
            self.updates += CUR.grant(self.s, t, n)[1]
        for iid, n in sorted(items.items()):
            self.changes += B.grant(self.s, B.Rules(self.design), iid, n, False, None, equipped)

    def count(self, key, n=1):
        self.counts[key] = self.counts.get(key, 0) + n

    def _level(self, need):
        if int(self.s.get("player_lv") or 1) < need:
            raise Refused("分队等级不够 %s" % need)

    # ---- 加成 ----
    def _tech_value(self, cab, kind, j):
        total = 0
        for tid in cab["tech"]:
            row = self.design.row("cabin_technology", tid)
            if not row or row["_techAdditionType"] != kind:
                continue
            how, n = row["_techMeth"][j], row["_techMod"][j]
            total = {1: total + n, 2: total * n, 3: n}.get(how, 0)
        return total

    def member(self, uid):
        """crew_params（算过的留着）。"""
        if uid not in self._params:
            self._params[uid] = self._crew(uid)
        return self._params[uid]

    def _crew_value(self, cab, mod, j):
        row = self.design.row("crewmod", mod)
        if not row or not row["_enable_mod"][j]:
            return 0
        total = 0
        for uid in cab["crew"]:
            a, c = (self.member(uid).get(row[k][j], 0) for k in ("_para1", "_para2"))
            total += _formula(row["_crewModifier"][j], a, row["_alt1"][j], c, row["_alt2"][j])
        return total

    def bonuses(self, cab):
        """[(BonusType, 最终值)]。"""
        row, out = self._row(cab), []
        for i, kind in enumerate(row["_addition_type"]):
            if kind not in KNOWN:
                continue
            j = 1 if kind in SECOND_VALUE else 0
            value = int(row["_addition_v%d" % (j + 1)][i] + self._tech_value(cab, kind, j) + self._crew_value(cab, row["_addition_modifire"][i], j))
            out.append((kind, 0 if kind == EXPLORATION else min(value, row["_addition_limit"][i])))
        return out

    def bonus(self, cab, kind):
        return sum(value for k, value in self.bonuses(cab) if k == kind)

    def total(self, kind):
        return sum(self.bonus(cab, kind) for cab in self.st["cabins"].values())

    def limits(self):
        """存档键 ship_bonus。"""
        row = self.rank_row(self.st["rank"])
        return {key: row[column] + self.total(kind) for key, column, kind in (
            ("1", "_backpackCount", BACKPACK), ("2", "_storageCount", STORAGE), ("6", "_conserveCount", CONSERVE), ("crew", "_crewCount", CREW_MAX))}

    # ---- 船和舱位 ----
    def upgrade_ship(self):
        """升一级。当前等级那一行的 _upgradePrice = 升到下一级的条件和价格。"""
        self.pay(self.upgrade_price())
        self.st["rank"] += 1

    def upgrade_price(self):
        """升一级的费用；条件不够抛 Refused。"""
        rank = self.st["rank"]
        row = self.design.row("upgrade", self.rank_row(rank)["_upgradePrice"])
        if not row or not self.rank_row(rank + 1):
            raise Refused("已经是最高等级")
        for kind, n in ((row["_condition1"], row["_param1"]), (row["_condition2"], row["_param2"])):
            if kind == LEVEL:
                self._level(n)
            elif kind == QUEST and ((self.s.get("quests") or {}).get(str(n)) or {}).get("status") != COMPLETED:
                raise Refused("任务 %s 没完成" % n)
        return self._cost(row["_cost"])

    def unlock(self, slot):
        """开放一个舱位；价格看这是第几个开放的。"""
        if not 1 <= slot <= GATES[self.rank_row(self.st["rank"])["_shipModel"]] or slot in self.st["unlocked"]:
            raise Refused("舱位 %s 不能开放" % slot)
        nth = len(self.st["unlocked"]) + 1
        row = next((r for r in self.design.table("cabin_unlock").values() if r["_unlockConut"] == nth), None)
        if not row or self.st["rank"] < row["_shipRank"]:
            raise Refused("船等级不够开放第 %s 个舱位" % nth)
        self._level(row["_playerLevel"])
        self.pay(self._cost(row["_unlockPrice"]))
        self.st["unlocked"].append(slot)

    # ---- 舱室 ----
    def _check_gate(self, slot, row):
        if slot not in self.st["unlocked"] or str(slot) in self.st["cabins"]:
            raise Refused("舱位 %s 没开放或者有舱室了" % slot)
        if (row["_cabin_size"] > 1) != (slot in MEDIUM_GATES):
            raise Refused("舱位 %s 的大小不合" % slot)

    def buy(self, slot, cid):
        row = self.design.row("cabin", cid)
        if not row or cid != row["_origin_id"] or row["_cabin_type"] in NOT_SOLD or not row["_buy_price"]:
            raise Refused("舱室 %s 不卖" % cid)
        self._level(row["_buy_level_cap"])
        if self.st["rank"] < row["_buy_shiprank_cap"]:
            raise Refused("船等级不够 %s" % row["_buy_shiprank_cap"])
        if sum(cab["origin_id"] == cid for where in ("cabins", "storage") for cab in self.st[where].values()) >= row["_have_limit"]:
            raise Refused("舱室 %s 到持有上限了" % cid)
        self._check_gate(slot, row)
        self.pay(self._cost(row["_buy_price"]))
        cab = {"cabin_id": cid, "origin_id": cid, "slot_id": slot, "level": row["_cabin_rank"], "crew": [], "tech": [], "produce_line": {}}
        if row["_add_time_min"]:
            cab["expires"] = self.now + row["_add_time_min"] * 60
        self.st["cabins"][str(slot)] = cab
        self.count("cabin_build")

    def left(self, cab):
        """还能用几秒；没有时限的舱室是 0。"""
        return max(0, int(cab.get("expires", 0) - self.now))

    def alive(self, cab):
        return not self._origin(cab)["_add_time_min"] or self.left(cab) > 0

    def add_time(self, slot):
        cab = self.cabin(slot)
        row = self._origin(cab)
        if not row["_add_time_min"] or self.left(cab) >= MAX_LIFE:
            raise Refused("舱位 %s 不能再加使用时间" % slot)
        self.pay(self._cost(row["_buy_price"]))
        cab["expires"] = max(self.now, cab.get("expires", 0)) + row["_add_time_min"] * 60

    def to_storage(self, slot):
        """撤下到仓库最小的空位；等级、设备、使用时限保留，船员下来，生产中止。返回（仓库位, 下来的船员）。"""
        cab = self.cabin(slot)
        if busy(self.st, slot) == EXPEDITION:
            raise Refused("遠征中")
        place = next(n for n in range(1, len(self.st["storage"]) + 2) if str(n) not in self.st["storage"])
        crew = cab["crew"]
        del self.st["cabins"][str(slot)]
        cab.update(slot_id=place, crew=[], produce_line={})
        self.st["storage"][str(place)] = cab
        return place, crew

    def to_ship(self, place, slot):
        cab = self.cabin(place, "storage")
        self._check_gate(slot, self._row(cab))
        del self.st["storage"][str(place)]
        cab["slot_id"] = slot
        self.st["cabins"][str(slot)] = cab

    def sell(self, place):
        """只能卖仓库里的（客户端只从仓库删），按现在这一级的 _sale_price 给钱。"""
        curr, items = self._cost(self._row(self.cabin(place, "storage"))["_sale_price"])
        self.give(dict(curr), dict(items))
        del self.st["storage"][str(place)]

    def upgrade_cabin(self, slot):
        cab = self.cabin(slot)
        row = self._row(cab)
        better = self.design.row("cabin", row["_upgrade_cabin_id"])
        if not better or not row["_upgrade_price"]:
            raise Refused("已经是最高级")
        self.pay(self._cost(row["_upgrade_price"]))
        cab.update(cabin_id=better["_id"], level=better["_cabin_rank"])
        self.count("cabin_remodel")
        return cab

    def unlock_tech(self, slot, tid):
        cab = self.cabin(slot)
        row = self._row(cab)
        tech, group = self.design.row("cabin_technology", tid), self.design.row("cabin_technology_group", row["_implement_group"]) or {}
        if not tech or tid not in [group.get("_techID%d" % i) for i in range(1, 21)] or tid in cab["tech"]:
            raise Refused("设备 %s 不能装" % tid)
        if tech["_techRank"] > row["_cabin_rank"]:
            raise Refused("舱室等级不够 %s" % tech["_techRank"])
        self.pay(self._cost(tech["_techPrice"]))
        cab["tech"].append(tid)
        self.count("cabin_facility")

    # ---- 船员 ----
    def set_crew(self, slot, uids):
        """整组换成 uids。生产中止（客户端也清）。返回（动过的角色, 原来在哪些舱）。"""
        cab, uids = self.cabin(slot), list(dict.fromkeys(uids))
        if len(uids) > self._row(cab)["_people_limit"]:
            raise Refused("超过船员上限")
        owned, teamed = {uid: rid for _, uid, rid in instances(self.s)}, TM.in_teams(self.s)
        for uid in uids:
            if uid not in owned or self.design.row("role", owned[uid])["_nonRegular"] or uid in teamed:
                raise Refused("%s 不能当船员" % uid)
        homes = [where for where, other in self.st["cabins"].items() if where != str(slot) and set(uids) & set(other["crew"])]
        if any(busy(self.st, where) == EXPEDITION for where in (slot, *homes)):
            raise Refused("遠征中")
        touched = {*uids, *cab["crew"], *self.leave(uids)[1]}
        cab.update(crew=uids, produce_line={})
        return sorted(touched), sorted(int(where) for where in homes)

    def leave(self, uids):
        """这些角色下船，所在舱室停产；遠征中的不动。返回（下来的, 状态变了的——包括同舱剩下的人：从生产变成待机）。"""
        gone, touched = [], []
        for slot, cab in self.st["cabins"].items():
            here = [uid for uid in cab["crew"] if uid in uids]
            if here and busy(self.st, slot) != EXPEDITION:
                gone += here
                touched += cab["crew"]
                cab.update(crew=[uid for uid in cab["crew"] if uid not in uids], produce_line={})
        return gone, touched

    def clear_crew(self, slot):
        cab = self.cabin(slot)
        if busy(self.st, slot) == EXPEDITION:
            raise Refused("遠征中")
        crew = cab["crew"]
        cab.update(crew=[], produce_line={})
        return crew

    # ---- 生产 ----
    def lines(self, cab):
        return 1 + self.bonus(cab, LINES)

    def recipes(self, cab):
        """现在能做的配方组：同种舱室到这一级为止的 + 设备的 + 「研究中」的（UICabinUtil.GetTotalRecipeOfCabin）。"""
        row = self._row(cab)
        groups = {r["_produce_recipe"] for r in self.design.table("cabin").values() if r["_origin_id"] == row["_origin_id"] and r["_cabin_rank"] <= row["_cabin_rank"]}
        groups |= {(self.design.row("cabin_technology", tid) or {}).get("_techRecipe") for tid in cab["tech"]}
        return (groups | {value for kind, value in self.bonuses(cab) if kind == RECIPE}) - {0, None}

    def _prepare(self, slot, line, rid, count):
        cab, recipe = self.cabin(slot), self.design.row("cabin_recipe", rid)
        if not cab["crew"] or busy(self.st, slot) == EXPEDITION or not self.alive(cab):
            raise Refused("舱位 %s 没人、在遠征或者到期了" % slot)
        if not 1 <= line <= self.lines(cab):
            raise Refused("没有第 %s 条生产线" % line)
        if not recipe or recipe["_recipe_group"] not in self.recipes(cab) or not 1 <= count <= recipe["_recipe_stack_max"]:
            raise Refused("配方 %s × %s 做不了" % (rid, count))
        return cab, recipe

    def _line(self, slot, line):
        cab = self.cabin(slot)
        job = cab["produce_line"].get(str(line))
        if not job:
            raise Refused("舱位 %s 的生产线 %s 是空的" % (slot, line))
        return cab, job

    def produce(self, slot, line, rid, count):
        """返回要几秒。"""
        cab, recipe = self._prepare(slot, line, rid, count)
        if cab["produce_line"].get(str(line)):
            raise Refused("生产线 %s 在用" % line)
        self.pay(self._cost(recipe["_recipe_price"], count))
        down = min(MAX_TIME_DOWN, max(0, self.total(TIME_DOWN)))
        total = count * recipe["_recipe_time"] * 60
        left = max(1, total * (100 - down) // 100)
        cab["produce_line"][str(line)] = {"recipe": rid, "count": count, "total": total, "end": self.now + left}
        return left

    def job_left(self, job):
        return max(0, _round(job["end"] - self.now))

    def done(self, job):
        return job["end"] - self.now <= DONE_TOLERANCE

    def line_left(self, slot, line):
        """这条线还要几秒；做完了是 0。"""
        _, job = self._line(slot, line)
        return 0 if self.done(job) else max(1, self.job_left(job))

    def _roll(self, cab, recipe, count):
        """出货并发放。返回 [(格下标, 产出, 数量)]。"""
        slots = [i for i, iid in enumerate(recipe["_recipe_id"]) if iid and recipe["_recipe_rate"][i] > 0]
        picked = self.rng.choices(slots, weights=[recipe["_recipe_rate"][i] for i in slots], k=count)
        results, got = [(i, recipe["_recipe_id"][i], recipe["_stack"][i]) for i in picked], {}
        for _, iid, n in results:
            got[iid] = got.get(iid, 0) + n
        money = recipe["_recipe_type"] in CURRENCY_RECIPES
        self.give(got if money else {}, {} if money else got)
        self.count("cabin_make")
        if cab["origin_id"] in COOKING_ORIGINS and recipe["_recipe_type"] in COOKING_RECIPES:
            self.count("cooking")
            self.count("dish", sum(got.values()))
        self.count("element_stone", sum(iid in ELEMENT_STONES for _, iid, _ in results))
        if money and got.get(MIRA):
            self.count("airship_income", got[MIRA])
        return results

    def harvest(self, slot, line):
        cab, job = self._line(slot, line)
        if not self.done(job):
            raise Refused("还要 %s 秒" % self.job_left(job))
        results = self._roll(cab, self.design.row("cabin_recipe", job["recipe"]), job["count"])
        del cab["produce_line"][str(line)]
        return results

    def harvest_all(self):
        """[(舱位, 线, 产出, 格下标)]。放不下的留着；一条都没收到抛 Refused。"""
        out, why = [], "没有做完的"
        for slot, cab in sorted(self.st["cabins"].items(), key=lambda kv: int(kv[0])):
            for line in sorted((k for k, job in cab["produce_line"].items() if job and self.done(job)), key=int):
                try:
                    out += [(int(slot), int(line), iid, i) for i, iid, _ in self.harvest(slot, line)]
                except Refused as e:
                    why = str(e)
        if not out:
            raise Refused(why)
        return out

    def _haste(self, recipe, count):
        if not recipe["_recipe_bc"]:
            raise Refused("配方 %s 不能加速" % recipe["_id"])
        return recipe["_recipe_bc"] * count

    def haste_price(self, job):
        """UICabinUtil.GetNowTimeRequireNum：按剩余时间折算，四舍五入，还没完就至少 1。"""
        left = self.job_left(job)
        return _round(left / job["total"] * self._haste(self.design.row("cabin_recipe", job["recipe"]), job["count"])) or min(left, 1)

    def haste(self, slot, line):
        """付 BC 立刻做完并收取。"""
        _, job = self._line(slot, line)
        self.pay(([(BC, self.haste_price(job))], []))
        job["end"] = self.now
        return self.harvest(slot, line)

    def quick(self, slot, line, rid, count):
        """付 BC 当场做完，不占生产线。"""
        cab, recipe = self._prepare(slot, line, rid, count)
        curr, items = self._cost(recipe["_recipe_price"], count)
        self.pay(([*curr, (BC, self._haste(recipe, count))], items))
        return self._roll(cab, recipe, count)

    def cancel(self, slot, line):
        cab, _ = self._line(slot, line)
        del cab["produce_line"][str(line)]

    # ---- 发给客户端 ----
    def cabin_json(self, cab):
        return {"cabin_id": cab["cabin_id"], "origin_id": cab["origin_id"], "slot_id": cab["slot_id"], "level": cab["level"],
                "crew_list": {uid: True for uid in cab["crew"]}, "tech_list": {str(tid): True for tid in cab["tech"]}, "produce_menu": {},
                "produce_line": {line: [job["recipe"], job["total"], self.job_left(job), job["count"]] for line, job in cab["produce_line"].items() if job},
                "backing_line": {}, "produce_line_count": self.lines(cab), "remaining_time_sec": self.left(cab)}

    def sync_json(self):
        return {"cabin_list": {slot: self.cabin_json(cab) for slot, cab in self.st["cabins"].items()},
                "cabin_storage": {slot: self.cabin_json(cab) for slot, cab in self.st["storage"].items()},
                "unlock_list": {str(slot): True for slot in self.st["unlocked"]}}
