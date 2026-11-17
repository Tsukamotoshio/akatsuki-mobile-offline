"""商店（PlayerShop）：开店、购买、耀晶片卖却。规则和存档见 services/shop。快捷购买、买 AP、用 AP 药、AP 购买次数（261 – 264）还在旧实现（4d-2）。

上行 PlayerShopServerCmd(uint cmd, List<uint>, List<string>)；下行 Invoke：
  256 开店 [店号] → 512 [店号, 1（最后一片）] + [{"products": {商品行: 已售份数}}]
  257 购买 [商品行…] + [份数…] → 513 [商品行…] + [份数…]（客户端按这个更新已售数量并弹购买成功）；失败 65535 [2]
  259 卖耀晶片 [商品行…] + [份数…] → 515 [0]；失败 65535 [4]
  258 卖物品、260 合成石英：客户端没有发这两条的代码（PlayerShop 里只有处理函数），不做
买之后：145 背包变化、货币更新、有新角色的整套角色同步（先于 513）；角色栏满弹文本 83。成就计数（日常「特販ショップで買い物」、新人訓練「工房でクオーツ 2 個を購入」）还在旧实现（桥 shop_bought）。
"""
import copy
import json
import logging

from ..ids import C_BACKPACK, C_SHOP, S_SHOP
from ..proto import MODULES
from ..services import bag as B
from ..services import currency as CUR
from ..services import shop as SH
from ..services.role_instances import full_message
from ..services.role_training import Failed

M = MODULES["shop"]
log = logging.getLogger(__name__)
OPEN, BUY, SELL_SEPITH = 256, 257, 259
ERROR, BUY_ERROR, OPEN_ERROR, SELL_SEPITH_ERROR = 65535, 2, 1, 4
SAVE_KEYS = ("shop_sold",)
KEYS = ("shop_sold", "items", "item_slot_next", "currencies", "backpack_buys", "orbments", "roles_owned", "role_dupes", "role_base_gone",
        "role_uid_override", "role_dupe_serial", "role_lv", "role_attr_bonus", "role_luck", "role_locked", "equip_items", "role_max_extra", "role_book",
        "equip_lv", "equip_ovr", "star_plates", "kizuna", "deploy", "team_sub")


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
        return {k: copy.deepcopy(ctx.session[k]) for k in KEYS if k in ctx.session}

    @router.route(S_SHOP, OPEN)
    def open_shop(ctx, rpc):
        shop_id = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0
        if not SH.has_shop(ctx.design, shop_id):
            return fail(ctx, OPEN_ERROR)
        ctx.send(C_SHOP, u32=[[512], [shop_id, 1]], strs=[[json.dumps(SH.sold_json(ctx.design, ctx.session, shop_id), separators=(",", ":"))]])

    @router.route(S_SHOP, BUY)
    def buy(ctx, rpc):
        rows, amounts = pairs(rpc)
        work = work_copy(ctx)
        try:
            result = SH.buy(ctx.design, work, rows, amounts)
        except Failed as e:
            log.info("购买失败：%s（%s %s）", e, rows, amounts)
            if "角色栏" in str(e):
                msg = full_message()
                ctx.send(msg[0], u32=msg[1], strs=msg[2])
            return fail(ctx, BUY_ERROR)
        except Exception:
            log.exception("购买出错")
            return fail(ctx, BUY_ERROR)
        for key in KEYS:
            if key in work:
                ctx.put(key, work[key])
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
            if result["new_roles"]:
                ctx.defer(lambda: ctx.legacy["roles_got"](result["new_roles"]) or [])
        ctx.send(C_SHOP, u32=[[513], rows], strs=[[str(n) for n in amounts]])
        ctx.defer(lambda: ctx.legacy["shop_bought"](result["items"]) or [])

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
