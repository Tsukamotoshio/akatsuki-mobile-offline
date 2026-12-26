"""星石（PlayerStarStone）：镶嵌 / 取下 / 强化。规则和存档见 services/star_stone。

上行 PlayerStarStoneServerCmd(uint cmd, List<uint>, List<string>)（命令号在 u32 桶，没有 256 偏移）：
  1 镶嵌 [角色组, 孔] + ["角色 uid,星石 uid"]；2 取下 [孔] + ["星石 uid"]；3 强化 ["素材 uid,…,目标 uid"]
客户端不等专用应答：改完推星石 1 更新 / 2 移除，再推星盘 1 全量。失败（找不到、孔元素不对、同组星石、费用不够）也推一次现状，
客户端的面板按它回到原样。新得到的星石也要推更新（背包变更 145 不登记星石）。强化改背包（吃掉的星石、费用物品），所以先推 145、货币更新。
"""
import logging

from ..ids import C_BACKPACK, S_STAR_STONE
from ..services import bag as B
from ..services import currency as CUR
from ..services.star_stone import Stones, uid_of_slot
from ..services.role_training import Failed

log = logging.getLogger(__name__)
INSERT, TAKE_OUT, STRENGTHEN = 1, 2, 3
SAVE_KEYS = ("star_plates",)
KEYS = (*B.STORE, "backpack_buys", "ship_bonus", "star_plates", "currencies", "orbments", "roles_owned", "role_dupes", "role_base_gone", "role_uid_override")


def subscribe(events):
    events.on("items_changed", show_new)
    events.on("login", fill_data)


def show_new(ctx, before):
    had, stones = {rec["slot"] for rec in (before or {}).values()}, Stones(ctx.design)
    new = [uid_of_slot(rec["slot"]) for rec in (ctx.state("items") or {}).values() if rec["slot"] not in had]
    for index, u32, strs in stones.messages({"items": ctx.state("items")}, {"stones": new}):                    # 不是星石的它会跳过
        ctx.send(index, u32=u32, strs=strs)


def fill_data(ctx):
    """以前发的星石有的没带星石数据、属性是按旧规则算的，登录时补上，镶着星石的星盘重算合计。"""
    stones = Stones(ctx.design)
    for key, rec in (ctx.state("items") or {}).items():
        if stones.is_stone(B.key_iid(key)):
            stones.data(rec, B.key_iid(key))
    book = {"items": ctx.state("items") or {}, "star_plates": ctx.state("star_plates") or {}}
    for uid, plate in book["star_plates"].items():
        if isinstance(plate, dict) and plate.get("star_stone_list"):
            stones.recalc(book, uid, plate.get("role_group_id") or 0)


def register(router):
    def run(ctx, rpc, op):
        uids = [u for text in (rpc.strs[0] if rpc.strs and rpc.strs[0] else ()) for u in text.split(",") if u]
        args = list(rpc.u32[1]) if len(rpc.u32) > 1 else []
        work = ctx.work(KEYS)
        stones = Stones(ctx.design)
        try:
            result = op(stones, work, args, uids)
        except Failed as e:
            log.info("星石操作失败：%s", e)
            result = {"stones": [u for u in uids[-1:]], "plates": []}
        except Exception:
            log.exception("星石操作出错")
            return
        else:
            for key in KEYS:
                if key in work:
                    ctx.put(key, work[key])
            if result.get("changes"):
                u32, u64, strs = B.change_rpcs(work, result["changes"], B.equipped_slots(work.get("orbments")))
                ctx.send(C_BACKPACK, u32=u32, u64=u64, strs=strs)
            for update in result.get("updates", []):
                index, u32, s32, strs = CUR.update_rpc(update)
                ctx.send(index, u32=u32, s32=s32, strs=strs)
        for index, u32, strs in stones.messages(work, result):
            ctx.send(index, u32=u32, strs=strs)

    @router.route(S_STAR_STONE, INSERT)
    def insert(ctx, rpc):
        run(ctx, rpc, lambda st, s, a, u: st.insert(s, a[0] if a else 0, a[1] if len(a) > 1 else 0, u[0] if u else "", u[1] if len(u) > 1 else ""))

    @router.route(S_STAR_STONE, TAKE_OUT)
    def take_out(ctx, rpc):
        run(ctx, rpc, lambda st, s, a, u: st.take_out(s, a[0] if a else 0, u[0] if u else ""))

    @router.route(S_STAR_STONE, STRENGTHEN)
    def strengthen(ctx, rpc):
        run(ctx, rpc, lambda st, s, a, u: st.strengthen(s, u))
