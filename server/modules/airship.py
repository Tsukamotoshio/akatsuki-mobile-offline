"""飞行船（PlayerAirship）：船等级、舱位、舱室、船员、设备、生产。规则和存档见 services/airship。

上行 PlayerAirshipServerCmd(cmd, List<uint>, List<string>)；下行同形，整数第一个是结果（1 成功、0 失败），失败也必须回，客户端在等。
船员的 RoleBehavior 有变化时推 Role 564 [角色同步键] + [BehaviorInfo]。
AddCabinTime 576 [舱位] → 38 [结果, 舱位, 剩余秒]：客户端不看结果，直接把剩余时间写进去，所以失败时回现在的剩余时间。
探索技能（StartBacking 384、CancelBacking 528、CheckBacking 512）：正式的舱室都没有这种加成，一律回失败。

命令号和错误码：proto.MODULES["airship"]（从客户端枚举生成）。
"""
import logging

from ..ids import C_AIRSHIP, S_AIRSHIP
from ..proto import MODULES
from ..services import airship as AS
from ..services.airship_session import commit, dumps, limits, push_behavior, ship_of

M = MODULES["airship"]
SAVE_KEYS = (AS.BONUS_KEY,)
log = logging.getLogger(__name__)


def subscribe(events):
    events.on("login", refresh)


def refresh(ctx):
    """船员的能力值平时会变，登录时重算一次上限加成。"""
    bonus = limits(ctx.design, ctx.session)
    if bonus:
        ctx.put(AS.BONUS_KEY, bonus)


def register(router):
    def route(name, need=0, reply=None, on_fail=None):
        """need：至少几个参数。fn(ship, 参数, 字符串) → (整数, 字符串, 动过的角色)；抛 Refused 回 [0, 参数…]（on_fail 可以另给）。"""
        down = M.down[reply or name]

        def wrap(fn):
            @router.route(S_AIRSHIP, M.up[name])
            def handler(ctx, rpc):
                args = [int(x) for x in rpc.u32[1]] if len(rpc.u32) > 1 else []
                work = ctx.work(AS.KEYS, read=AS.READ)
                ship = ship_of(ctx, work)
                try:
                    if len(args) < need:
                        raise AS.Refused("参数不够 %s" % args)
                    ints, strs, crew = fn(ship, args, [x for x in (rpc.strs[0] if rpc.strs else []) if x])
                except AS.Refused as e:
                    log.info("飞行船 %s %s：%s", name, args, e)
                    ship = ship_of(ctx, ctx.work(AS.KEYS, read=AS.READ))
                    ints, strs = on_fail(ship, args) if on_fail else ([0, *args], [])
                    return ctx.send(C_AIRSHIP, u32=[[down], ints], strs=[strs])
                commit(ctx, work, ship)
                ctx.send(C_AIRSHIP, u32=[[down], ints], strs=[strs])
                if name == "SkipProduct":                          # 22 成功了客户端什么都不做，等收取的应答关 Loading、显示产出
                    ctx.send(C_AIRSHIP, u32=[[M.down["HarvestProduct"]], [1, *args[:2]]], strs=[strs])
                push_behavior(ctx, ship, crew)
                if name not in ("Sync", "Check", "CheckProductDone"):
                    log.info("飞行船 %s %s → %s", name, args, ints)
            handler.__qualname__ = "airship." + name
            return fn
        return wrap

    def crew_at(ship, slot):
        return ship.cabin(slot)["crew"]

    @route("Sync")
    def sync(ship, args, strs):
        return [1, ship.st["rank"]], [dumps(ship.sync_json())], ()

    @route("Check")
    def check(ship, args, strs):
        return [], [], ()

    @route("UpgradeShip")
    def upgrade_ship(ship, args, strs):
        ship.upgrade_ship()
        return [1, ship.st["rank"]], [], ()

    @route("UnlockCabin", 1)
    def unlock(ship, args, strs):
        ship.unlock(args[0])
        return [1, args[0]], [], ()

    @route("BuyCabin", 2)
    def buy(ship, args, strs):
        ship.buy(args[0], args[1])
        return [1, args[0]], [dumps(ship.cabin_json(ship.cabin(args[0])))], ()

    @route("MoveCabinToStorage", 1, "MoveCabinToSotrage")
    def to_storage(ship, args, strs):
        place, crew = ship.to_storage(args[0])
        return [1, args[0], place], [], crew

    @route("MoveCabinToShip", 2)
    def to_ship(ship, args, strs):
        ship.to_ship(args[0], args[1])
        return [1, args[0], args[1]], [], ()

    @route("SaleCabin", 1)
    def sell(ship, args, strs):
        ship.sell(args[0])
        return [1, args[0]], [], ()

    @route("UpgradeCabin", 1)
    def upgrade_cabin(ship, args, strs):
        cab = ship.upgrade_cabin(args[0])
        return [1, args[0], cab["cabin_id"], cab["level"]], [], ()

    @route("UnlockCabinTech", 2)
    def unlock_tech(ship, args, strs):
        ship.unlock_tech(args[0], args[1])
        return [1, args[0], args[1]], [], ()

    def time_left(ship, args):
        cab = ship.st["cabins"].get(str(args[0])) if args else None
        return [0, args[0] if args else 0, ship.left(cab) if cab else 0], []

    @route("AddCabinTime", 1, on_fail=time_left)
    def add_time(ship, args, strs):
        ship.add_time(args[0])
        return [1, args[0], ship.left(ship.cabin(args[0]))], [], ()

    @route("AddMultipleCrew", 1)
    def set_crew(ship, args, strs):
        crew, homes = ship.set_crew(args[0], strs)
        return [1, args[0], *homes], strs, crew

    @route("RemoveCabinCrew", 1)
    def clear_crew(ship, args, strs):
        return [1, args[0]], [], ship.clear_crew(args[0])

    @route("StartProduce", 5)
    def produce(ship, args, strs):
        slot, line, _, rid, count = args[:5]
        return [1, slot, line, rid, ship.produce(slot, line, rid, count), count], [], crew_at(ship, slot)

    def outputs(results):
        return dumps({"production_list": [iid for _, iid, _ in results], "indexs": [i for i, _, _ in results]})

    @route("HarvestProduct", 2)
    def harvest(ship, args, strs):
        return [1, args[0], args[1]], [outputs(ship.harvest(args[0], args[1]))], crew_at(ship, args[0])

    @route("HarvestAllProduct")
    def harvest_all(ship, args, strs):
        got = ship.harvest_all()
        crew = [uid for slot in sorted({entry[0] for entry in got}) for uid in crew_at(ship, slot)]
        return [1], [dumps({"all_product": [list(entry) for entry in got]})], crew

    @route("SkipProduct", 2)
    def haste(ship, args, strs):
        return [1], [outputs(ship.haste(args[0], args[1]))], crew_at(ship, args[0])

    @route("QuickProduce", 4, "QuickProduct")
    def quick(ship, args, strs):
        slot, line, rid, count = args[:4]
        return [1, rid], [outputs(ship.quick(slot, line, rid, count))], ()

    @route("CancelProduct", 2)
    def cancel(ship, args, strs):
        ship.cancel(args[0], args[1])
        return [1, args[0], args[1]], [], crew_at(ship, args[0])

    @route("CheckProductDone", 2, on_fail=lambda ship, args: ([1], []))
    def check_done(ship, args, strs):
        """倒计时到 0 时客户端自动问；不回它的计时器就不再走。"""
        left = ship.line_left(args[0], args[1])
        return ([0, args[0], args[1], left] if left else [1]), [], ()

    def refuse(ship, args, strs):
        raise AS.Refused("没有这个功能")

    route("AddCabinCrew", on_fail=lambda ship, args: ([0, *(args + [0])[:1], 0, 0], ["", ""]))(refuse)       # 客户端没有调用的地方
    route("StartBacking")(refuse)
    route("CancelBacking")(refuse)
    route("CheckBacking", reply="ChackBacking", on_fail=lambda ship, args: ([1, *(args + [0, 0])[:2]], []))(refuse)
