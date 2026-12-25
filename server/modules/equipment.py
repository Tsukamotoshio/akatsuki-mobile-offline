"""装备养成和鉴定（都是 S_BACKPACK 的命令；背包本身在 modules/backpack）。规则见 services/equipment、services/rewards.identify。

  27 鉴定全部 → 28 [0, 0] + [{"identify": {"item": {…}, "currency": {…}, "role": {…}}}]（两个 0 都是错误码，三个键都要有）
  35 熟練度訓練 [装备类型 + 1, 次数] + [角色 uid] → 36 [0, 错误码]
  97 装備強化 [0, 装备种类] + [穿着的角色 uid 或空串, 目标 uid, 素材 uid…] → 98 [0, 错误码, 升级了没有]
  99 装備錬成 [0, 装备种类, 保留属性] + 同上 → 100 [0, 错误码(, 产出物品)]
  115 附魔次数 [物品 uid…] → 116 [0, 0]：附魔没有上线，没有次数
强化、錬成的第一个数是 1 的是石英，不放行。变化先推送、再回应答。失败的请求什么都不留。
目标在背包里或穿在角色身上，按背包槽找（槽号不重复；穿着的不看客户端给的角色 uid，複製体借用本体的装备时对不上）。
素材要在背包里、各不相同、不是目标、不是装在导力器上的石英。
"""
import json
import logging

from ..core.errors import GameError
from ..ids import C_BACKPACK, S_BACKPACK
from ..net.rpc import Rpc
from ..proto import MODULES
from ..services import bag as B
from ..services import beginner_carnival as BC
from ..services import currency as CUR
from ..services import dungeon as DG
from ..services import equipment as E
from ..services import gifts
from ..services import resume as RS
from ..services import role_instances as RI
from ..services.airship import behaviors
from ..services.rewards import Rewards
from ..services.role_data import instances, sync_role_message

log = logging.getLogger(__name__)
M = MODULES["backpack"]
KEYS = (*B.STORE, "currencies", "equip_items")
BAG_INFO = ("orbments", "backpack_buys", "ship_bonus")               # 推背包变化时要读的（装着的石英、容量）
MAX_MATERIALS = 5                                    # 客户端的素材格


def _rid(rpc):
    return rpc.u64[0][0] if rpc.u64 and rpc.u64[0] else 0


def _args(rpc):
    return list(rpc.u32[1]) if len(rpc.u32) > 1 else []


def _strs(rpc):
    return list(rpc.strs[0]) if rpc.strs else []


def _reply(rpc, name, *ints, strs=()):
    return Rpc.make(C_BACKPACK, u32=[[M.down[name]], [0, *ints]], u64=[[_rid(rpc)]], strs=[list(strs)])


def _slot(uid):
    """物品 uid「item-<背包槽>」→ 背包槽，不是的给 0。"""
    number = uid.removeprefix("item-")
    return int(number) if number.isdecimal() else 0


def _level(rec):
    level = ((rec.get("attr") or {}).get("enhancement") or {}).get("level") or {}
    return int(level.get("lv") or 0), int(level.get("xp") or 0)


def _worn(s, slot):
    """穿在身上的装备：(角色 uid, 记录)，没有给 (None, None)。"""
    return next(((uid, rec) for uid, slots in (s.get("equip_items") or {}).items() for rec in (slots or {}).values()
                 if isinstance(rec, dict) and rec.get("iid") and rec.get("slot") == slot), (None, None))


class Bench:
    """一次强化或錬成：在工作副本上找目标和素材、扣费用、推变化。"""

    def __init__(self, ctx, rpc, refuse):
        self._ctx, self._refuse = ctx, refuse
        self.s = ctx.work(KEYS, read=BAG_INFO)
        self.equipped = B.equipped_slots(self.s.get("orbments"))
        self.changes = []
        args, uids = _args(rpc), _strs(rpc)
        self.slot, self._slots = _slot(uids[1]) if len(uids) > 1 else 0, [_slot(u) for u in uids[2:]]
        key, self.rec = B.find(self.s, self.slot)
        self.wearer = None
        if self.rec:
            self.iid = B.key_iid(key)
        else:
            self.wearer, self.rec = _worn(self.s, self.slot)
            self.iid = self.rec["iid"] if self.rec else 0
        found = [B.find(self.s, slot) for slot in self._slots]
        if (args[:1] != [0] or not self.rec or not self.slot or not 1 <= len(found) <= MAX_MATERIALS or len(set(self._slots)) != len(found)
                or self.slot in self._slots or any(rec is None or rec["slot"] in self.equipped for _, rec in found)):
            raise refuse(E.FAIL)
        self.materials = [(B.key_iid(key), _level(rec)[0]) for key, rec in found]

    def pay(self, currency, items):
        """扣货币、素材、费用物品，不够就整个作罢。"""
        paid, self._updates = CUR.spend(self.s, list(currency.items()))
        if not paid:
            raise self._refuse(E.NO_CURRENCY)
        took = [B.take_slot(self.s, slot, 1, self.equipped) for slot in self._slots] + [B.take(self.s, iid, n, self.equipped) for iid, n in items.items()]
        if not all(ok for ok, _ in took):
            raise self._refuse(E.NO_ITEMS)
        self.changes += [change for _, changes in took for change in changes]

    def finish(self):
        self._ctx.put_work(self.s)
        for update in self._updates:
            index, u32, s32, strs = CUR.update_rpc(update)
            self._ctx.send(index, u32=u32, s32=s32, strs=strs)
        if self.changes:
            u32, u64, strs = B.change_rpcs(self.s, self.changes, self.equipped)
            self._ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        if self.wearer:
            push_roles(self._ctx, self.s, [self.wearer])


def push_roles(ctx, changed, uids):
    message = sync_role_message(ctx.design, {**ctx.session, **changed}, uids, behaviors(ctx.session))
    if message:
        ctx.send(message[0], u32=message[1], strs=message[2])


def register(router):
    def rewards(ctx):
        return Rewards(ctx.design.table("giftbox"), ctx.design.table("itemdrop"))

    @router.route(S_BACKPACK, M.up["IdentifyReq"])
    def identify(ctx, rpc):
        """每一叠要么全鉴定、要么原样留着：解析不了的、要出的角色放不下或角色表里没有的留着。"""
        work, box, got = ctx.work((*B.STORE,), read=RI.GRANT_KEYS), rewards(ctx), gifts.merged()
        room, changes = RI.slots_left(work), []
        for key, rec in sorted((work.get("items") or {}).items(), key=lambda kr: kr[1]["slot"]):
            if rec.get("bp") != B.REMAINS:
                continue
            iid = B.key_iid(key)
            each = [box.identify(ctx.design.row("item", iid) or {}) for _ in range(rec["a"])]
            if None in each:
                log.warning("鉴定：%d 不是能解析的容器，保留", iid)
                continue
            pile = gifts.merged(*each)
            roles = sum(pile["roles"].values())
            if roles > room or not all(ctx.design.row("role", rid) for rid in pile["roles"]):
                log.warning("鉴定：%d 要出角色 %s，角色栏不够（剩 %d）或表里没有这个角色，保留", iid, pile["roles"], room)
                continue
            room -= roles
            got = gifts.merged(got, pile)
            changes += B.take_slot(work, rec["slot"], rec["a"])[1]
        if changes:
            ctx.put_work(work)
            u32, u64, strs = B.change_rpcs(work, changes, B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
            gifts.give(ctx, got, RS.in_dungeon(ctx.state(DG.RUN)))
        shown = {name: {str(k): n for k, n in got[kind].items()} for name, kind in (("item", "items"), ("currency", "currency"), ("role", "roles"))}
        ctx.out.append(_reply(rpc, "IdentifyRply", 0, strs=[json.dumps({"identify": shown}, separators=(",", ":"))]))

    @router.route(S_BACKPACK, M.up["UpgradeEquipmentReq"])
    def train(ctx, rpc):
        """熟練度訓練。按角色 id 记，同一个角色的複製体一起变。"""
        def refuse(err):
            return GameError("熟練度訓練：错误码 %d" % err, _reply(rpc, "UpgradeEquipmentRply", err))
        args, uid = _args(rpc) + [0] * 2, (_strs(rpc) or [""])[0]
        role = next((r for _, u, r in instances(ctx.session) if u == uid), None)
        if role is None or args[0] not in (E.WEAPON + 1, E.ARMOR + 1):
            raise refuse(E.FAIL)
        kind, times, rules = args[0] - 1, args[1], E.Proficiency(ctx.design)
        s = ctx.work((*B.STORE, "currencies", "equip_lv", "equip_ovr"), read=BAG_INFO)
        err, currency, items, equipment, level = rules.plan(s, role, kind, times)
        if err != E.OK:
            raise refuse(err)
        equipped, changes = B.equipped_slots(s.get("orbments")), []
        paid, updates = CUR.spend(s, list(currency.items()))
        if not paid:
            raise refuse(E.NO_CURRENCY)
        for iid, n in items.items():
            ok, change = B.take(s, iid, n, equipped)
            if not ok:
                raise refuse(E.NO_ITEMS)
            changes += change
        gear = [rules.current(s, role, k) for k in (E.WEAPON, E.ARMOR)]
        gear[kind] = (equipment, level)
        for key, at in (("equip_ovr", 0), ("equip_lv", 1)):
            s.setdefault(key, {})[str(role)] = [g[at] for g in gear]
        ctx.put_work(s)
        for update in updates:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        if changes:
            u32, u64, strs = B.change_rpcs(s, changes, equipped)
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        ctx.out.append(_reply(rpc, "UpgradeEquipmentRply", E.OK))
        push_roles(ctx, s, [u for _, u, r in instances(ctx.session) if r == role])
        ctx.emit("count", what={"proficiency": times})

    @router.route(S_BACKPACK, M.up["UpgradeEnhanceEquipmentReq"])
    def enhance(ctx, rpc):
        def refuse(err):
            return GameError("装備強化：错误码 %d" % err, _reply(rpc, "UpgradeEnhanceEquipmentRply", err, 0))
        bench, rules = Bench(ctx, rpc, refuse), E.Enhance(ctx.design)
        old, xp = _level(bench.rec)
        err, currency, items, level, xp = rules.plan(bench.iid, old, xp, bench.materials)
        if err != E.OK:
            raise refuse(err)
        bench.pay(currency, items)
        grown = bench.rec.setdefault("attr", {}).setdefault("enhancement", {})
        grown["level"] = {**(grown.get("level") or {}), "id": rules.levels(bench.iid)[0], "lv": level, "xp": xp}
        if not bench.wearer:
            bench.changes.append(B.change(bench.rec, bench.iid, bench.equipped))
        bench.finish()
        ctx.out.append(_reply(rpc, "UpgradeEnhanceEquipmentRply", E.OK, int(level > old)))
        ctx.emit("count", what=dict.fromkeys(BC.enhanced(ctx.design.row("item", bench.iid)), 1))

    @router.route(S_BACKPACK, M.up["RecreateEquipmentReq"])
    def recreate(ctx, rpc):
        """产出代替目标：目标在背包里就进背包，穿着的还穿在原来的角色身上（槽号、也就是客户端的 uid 不变），装備回数少 1。"""
        def refuse(err):
            return GameError("装備錬成：错误码 %d" % err, _reply(rpc, "RecreateEquipmentRply", err))
        keep = (_args(rpc)[2:3] or [None])[0]
        if keep not in (0, 1):
            raise refuse(E.FAIL)
        bench, wear = Bench(ctx, rpc, refuse), E.Wear(ctx.design)
        target = bench.iid
        err, currency, items, made = E.Recreate(ctx.design, rewards(ctx)).plan(target, _level(bench.rec)[0], [iid for iid, _ in bench.materials], bool(keep))
        if err != E.OK:
            raise refuse(err)
        bench.pay(currency, items)
        bonus = (bench.rec.get("attr") or {}).get("eq_extra_attr") if keep else None
        attr = wear.attrs(made, {"eq_extra_attr": bonus} if bonus else {}, wear.after_recreate(made) if bench.wearer else None)
        if bench.wearer:
            bench.rec.update(iid=made, attr=attr)
        else:
            bench.changes += B.take_slot(bench.s, bench.slot, 1, bench.equipped)[1]
            bench.changes += B.grant(bench.s, B.Rules(ctx.design), made, 1, RS.in_dungeon(ctx.state(DG.RUN)), attr, bench.equipped, back=True)      # 錬成的产物不算「入手」
        bench.finish()
        ctx.out.append(_reply(rpc, "RecreateEquipmentRply", E.OK, made))
        ctx.emit("count", what=dict.fromkeys(BC.remade(ctx.design.row("item", target)), 1))

    @router.route(S_BACKPACK, M.up["EnchantTimesReq"])
    def enchant_times(ctx, rpc):
        ctx.send(C_BACKPACK, u32=[[M.down["EnchantTimesRply"]], [0, 0]], u64=[[_rid(rpc)]], strs=[[""]])
