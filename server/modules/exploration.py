"""街区和世界地图。已接管：断线续玩的选择 Reconnected 144（6h）。其余旧实现处理。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 5c、6h。
Sync 16、各种 Switch、DistrictEventCheck 32、WorldEventCheck 128。
命令号和错误码：proto.MODULES["exploration"]（从客户端枚举生成）。
Reconnected [0 继续 / 1 放弃]：探索同步里「是否重连」为 1 时客户端进街区后发，规则见 services/resume。
这里只管地城以外的战斗（世界、讨伐、任务等）；地城走 S_DUNGEON 的 RECONNECT（modules/dungeon）。
"""
import logging

from ..ids import S_EXPLORATION
from ..proto import MODULES
from ..services import resume as RS

M = MODULES["exploration"]
SAVE_KEYS = (RS.KEY,)
GIVE_UP = 1
log = logging.getLogger(__name__)


def register(router):
    @router.route(S_EXPLORATION, M.up["Reconnected"])
    def reconnected(ctx, rpc):
        if len(rpc.u32) > 1 and rpc.u32[1][:1] == (GIVE_UP,):
            log.info("断线续玩：放弃战斗")
            ctx.legacy["resume_drop"](None)
            return
        messages = ctx.legacy["resume_battle"]() if ctx.legacy["resume_load"](None) else []
        log.info("断线续玩：%s", "继续战斗" if messages else "没有可以继续的战斗")
        for index, u32, s32, strs in messages:
            ctx.send(index, u32=u32, s32=s32, strs=strs)
        if not messages:
            ctx.defer(lambda: ctx.legacy["exploration_sync"]() or [])
