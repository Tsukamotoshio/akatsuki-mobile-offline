"""商店（PlayerShop）：开店、购买、耀晶片卖却、快捷购买、买 AP、用 AP 药、AP 购买次数。规则和存档见 services/shop 和 services/ap_shop。

上行 PlayerShopServerCmd(uint cmd, List<uint>, List<string>)；下行 Invoke：
  256 开店 [店号] → 512 [店号, 1（最后一片）] + [{"products": {商品行: 已售份数}}]
  257 购买 [商品行…] + [份数…] → 513 [商品行…] + [份数…]（客户端按这个更新已售数量并弹购买成功）；失败 65535 [2]
  259 卖耀晶片 [商品行…] + [份数…] → 515 [0]；失败 65535 [4]
  261 快捷购买 [商品行…]（客户端选中的 QuickShopIds，每行一份）→ 517（无数据）；失败 65535 [6]
  262 买 AP（BC 买 +100）→ 518 [0] 再推 520 [下一次的档位]；失败 65535 [7]
  263 用 AP 药 [物品, 个数] → 519 [0]；失败 65535 [7]。262 / 263 在 AP 已满时回 [1]
  264 查 AP 购买次数 → 520 [档位]（登录同步链里就会问；按业务日重置）
  258 卖物品、260 合成石英：客户端没有发这两条的代码（PlayerShop 里只有处理函数），不做
买之后：145 背包变化、货币更新、有新角色的整套角色同步（先于 513）；角色栏满弹文本 83。成就数买了几次、几件、几件クオーツ。
"""
import json
import logging

from ..core.clock import business_day
from ..ids import C_BACKPACK, C_ENERGY, C_SHOP, S_SHOP
from ..proto import MODULES
from ..services import ap_shop as AP
from ..services import bag as B
from ..services import currency as CUR
from ..services import energy as EN
from ..services import shop as SH
from ..services.role_instances import full_message
from ..services.role_training import Failed

M = MODULES["shop"]
log = logging.getLogger(__name__)
OPEN, BUY, SELL_SEPITH, QUICK_BUY, BUY_AP, USE_AP_ITEM, AP_TIMES = 256, 257, 259, 261, 262, 263, 264
QUICK_BUY_REPLY, BUY_AP_REPLY, USE_AP_ITEM_REPLY, AP_TIMES_REPLY = 517, 518, 519, 520
DONE, AT_CAP = 0, 1                                   # 518 / 519 的结果：客户端收到 1 弹「已到上限」（文本 76 / 75）
ERROR, BUY_ERROR, OPEN_ERROR, SELL_SEPITH_ERROR, QUICK_BUY_ERROR, AP_ERROR = 65535, 2, 1, 4, 6, 7
QUARTZ = 6                                       # item._class
SAVE_KEYS = ("shop_sold", *AP.KEYS)
KEYS = (*SAVE_KEYS, *EN.KEYS, "player_lv", *B.STORE, "currencies", "backpack_buys", "ship_bonus", "orbments", "roles_owned", "role_dupes", "role_base_gone",
        "role_uid_override", "role_dupe_serial", "role_lv", "role_attr_bonus", "role_luck", "role_locked", "equip_items", "role_max_extra", "role_book",
        "equip_lv", "equip_ovr", "star_plates", "kizuna", "deploy", "team_sub", "_orbment_dirty")


def bought(ctx, items):
    """记进成就：买了几次、几件、其中几件クオーツ。"""
    quartz = sum(n for iid, n in items.items() if (ctx.design.row("item", int(iid)) or {}).get("_class") == QUARTZ)
    ctx.emit("count", what={"shop": 1, "shop_item": sum(items.values()), "shop_quartz": quartz})


def register(router):
    def fail(ctx, errno):
        ctx.send(C_SHOP, u32=[[ERROR], [errno]], strs=[[]])

    def pairs(rpc):
        rows = [int(x) for x in (rpc.u32[1] if len(rpc.u32) > 1 else [])]
        try:
            amounts = [int(x) for x in (rpc.strs[0] if rpc.strs and rpc.strs[0] else [])]
        except ValueError:
            amounts = []
        return rows, amounts

    def work_copy(ctx):
        return ctx.work(KEYS)

    @router.route(S_SHOP, OPEN)
    def open_shop(ctx, rpc):
        shop_id = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0
        if not SH.has_shop(ctx.design, shop_id):
            return fail(ctx, OPEN_ERROR)
        ctx.send(C_SHOP, u32=[[512], [shop_id, 1]], strs=[[json.dumps(SH.sold_json(ctx.design, ctx.session, shop_id), separators=(",", ":"))]])

    def commit(ctx, work):
        for key in KEYS:
            if key in work:
                ctx.put(key, work[key])

    def run_buy(ctx, rows, amounts, error):
        """购买和快捷购买共用：副本上算、成功才落地；返回结果，失败回错误码并返回 None。"""
        work = work_copy(ctx)
        try:
            result = SH.buy(ctx.design, work, rows, amounts)
        except Failed as e:
            log.info("购买失败：%s（%s %s）", e, rows, amounts)
            if "角色栏" in str(e):
                msg = full_message()
                ctx.send(msg[0], u32=msg[1], strs=msg[2])
            fail(ctx, error)
            return None
        except Exception:
            log.exception("购买出错")
            fail(ctx, error)
            return None
        commit(ctx, work)
        if result["changes"]:
            u32, u64, strs = B.change_rpcs(work, result["changes"], B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        if result["gave_roles"]:
            teams = ctx.legacy["roles_teams"](ctx.state("teams"))
            ctx.put("teams", teams)
            ctx.put("_orbment_dirty", True)
            ctx.defer(lambda: ctx.legacy["roles_sync"](teams))
            ctx.defer(ctx.legacy["level_messages"])
        return result

    @router.route(S_SHOP, BUY)
    def buy(ctx, rpc):
        rows, amounts = pairs(rpc)
        result = run_buy(ctx, rows, amounts, BUY_ERROR)
        if result is None:
            return
        ctx.send(C_SHOP, u32=[[513], rows], strs=[[str(n) for n in amounts]])
        bought(ctx, result["items"])

    @router.route(S_SHOP, QUICK_BUY)
    def quick_buy(ctx, rpc):
        rows = pairs(rpc)[0]
        if not rows:
            return fail(ctx, QUICK_BUY_ERROR)
        result = run_buy(ctx, rows, [1] * len(rows), QUICK_BUY_ERROR)
        if result is None:
            return
        ctx.send(C_SHOP, u32=[[QUICK_BUY_REPLY], []], strs=[[]])
        bought(ctx, result["items"])

    @router.route(S_SHOP, SELL_SEPITH)
    def sell_sepith(ctx, rpc):
        rows, amounts = pairs(rpc)
        work = {"currencies": ctx.state("currencies", {})}
        try:
            result = SH.sell_sepith(ctx.design, work, rows, amounts)
        except Failed as e:
            log.info("耀晶片卖却失败：%s", e)
            return fail(ctx, SELL_SEPITH_ERROR)
        except Exception:
            log.exception("耀晶片卖却出错")
            return fail(ctx, SELL_SEPITH_ERROR)
        ctx.put("currencies", work["currencies"])
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        ctx.send(C_SHOP, u32=[[515], [0]], strs=[[]])

    def ap_state(ctx):
        return ctx.work(KEYS)

    def today(ctx):
        return AP.day_number(business_day(ctx.clock.now()))

    def send_energy(ctx, updates):
        for j in updates:
            ctx.send(C_ENERGY, u32=[[EN.UPDATE], []], strs=[[j]])

    @router.route(S_SHOP, BUY_AP)
    def buy_ap(ctx, rpc):
        work = ap_state(ctx)
        try:
            result = AP.buy_ap(ctx.design, work, EN.Rules(ctx.design), ctx.clock.now().timestamp(), today(ctx))
        except AP.Full:
            return ctx.send(C_SHOP, u32=[[BUY_AP_REPLY], [AT_CAP]], strs=[[]])
        except Failed as e:
            log.info("买 AP 失败：%s", e)
            return fail(ctx, AP_ERROR)
        except Exception:
            log.exception("买 AP 出错")
            return fail(ctx, AP_ERROR)
        commit(ctx, work)
        for update in result["updates"]:
            index, u32, s32, strs = CUR.update_rpc(update)
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        send_energy(ctx, result["ap_updates"])
        ctx.send(C_SHOP, u32=[[BUY_AP_REPLY], [DONE]], strs=[[]])
        ctx.send(C_SHOP, u32=[[AP_TIMES_REPLY], [result["times"]]], strs=[[]])
        ctx.emit("count", what={"ap_charge": 1})

    @router.route(S_SHOP, USE_AP_ITEM)
    def use_ap_item(ctx, rpc):
        args = [int(x) for x in (rpc.u32[1] if len(rpc.u32) > 1 else [])]
        work = ap_state(ctx)
        try:
            if len(args) < 2:
                raise Failed("请求不对")
            result = AP.use_potion(ctx.design, work, EN.Rules(ctx.design), args[0], args[1], ctx.clock.now().timestamp())
        except AP.Full:
            return ctx.send(C_SHOP, u32=[[USE_AP_ITEM_REPLY], [AT_CAP]], strs=[[]])
        except Failed as e:
            log.info("用 AP 药失败：%s", e)
            return fail(ctx, AP_ERROR)
        except Exception:
            log.exception("用 AP 药出错")
            return fail(ctx, AP_ERROR)
        commit(ctx, work)
        if result["changes"]:
            u32, u64, strs = B.change_rpcs(work, result["changes"], B.equipped_slots(work.get("orbments")))
            ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
        send_energy(ctx, result["ap_updates"])
        ctx.send(C_SHOP, u32=[[USE_AP_ITEM_REPLY], [DONE]], strs=[[]])

    @router.route(S_SHOP, AP_TIMES)
    def ap_times(ctx, rpc):
        ctx.send(C_SHOP, u32=[[AP_TIMES_REPLY], [AP.times(ctx.session, today(ctx))]], strs=[[]])
