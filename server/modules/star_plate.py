"""星盘（PlayerStarPlate）：换当前 LINE、开放 LINE。规则和存档见 services/star_stone。

上行 PlayerStarPlateServerCmd(uint cmd, List<uint>, List<string>)：1 换选中的 LINE 组 [LINE 组] + ["角色 uid"]；2 开放 LINE 组（扣 star_plate._openSlotCostId）。
客户端不等专用应答：改完重推星盘 1（全量 JSON）；开放失败（费用不够）也重推，客户端回到未开放。
登录时给每个角色推一次星盘（面板空引用）还在旧实现（导力器同步之后，桥提供者 after_sync），那里还会一次性补发 LINE 開放設計図，等第 5 组再收。
"""
import copy
import logging

from ..ids import C_BACKPACK, S_STAR_PLATE
from ..services import bag as B
from ..services import currency as CUR
from ..services.star_stone import Stones
from ..services.role_training import Failed

log = logging.getLogger(__name__)
CHOOSE, OPEN = 1, 2
SAVE_KEYS = ("star_plates",)
KEYS = ("items", "item_slot_next", "star_plates", "currencies", "orbments", "roles_owned", "role_dupes", "role_base_gone", "role_uid_override")


def register(router):
    def run(ctx, rpc, cmd):
        uid = rpc.strs[0][0].split(",")[0] if rpc.strs and rpc.strs[0] else ""
        line = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0
        work = {k: copy.deepcopy(ctx.session[k]) for k in KEYS if k in ctx.session}
        stones, result = Stones(ctx.design), {"plates": [uid]}
        group = stones.role_group_of(work, uid)
        try:
            if group is None:
                raise Failed("角色不存在")
            if cmd == CHOOSE:
                stones.choose_line(work, uid, line)
            else:
                result.update(stones.open_line(work, uid, line))
        except Failed as e:
            log.info("星盘操作失败：%s", e)
            work, result = {k: copy.deepcopy(ctx.session[k]) for k in KEYS if k in ctx.session}, {"plates": [uid] if group is not None else []}
        except Exception:
            log.exception("星盘操作出错")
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

    router.route(S_STAR_PLATE, CHOOSE)(lambda ctx, rpc: run(ctx, rpc, CHOOSE))
    router.route(S_STAR_PLATE, OPEN)(lambda ctx, rpc: run(ctx, rpc, OPEN))
