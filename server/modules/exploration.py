"""街区和世界地图。已接管：断线续玩的选择 Reconnected 144（6h）、点光点 DistrictEventCheck 32 / WorldEventCheck 128（5b）。其余旧实现处理。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 5c、6h。
Sync 16、各种 Switch。
点光点 [事件]（32 是 district_event 的行，128 是 world_event 的行）→ 4 / 7 [1 有事发生 / 0 没有]：任务的光点交给剧情引擎（services/story），
没有任务可做的：商店执行它开店的触发器；「出航」（图标 515）推 SwitchMap 6 [地图]，客户端切到这张世界地图。
命令号和错误码：proto.MODULES["exploration"]（从客户端枚举生成）。
Reconnected [0 继续 / 1 放弃]：探索同步里「是否重连」为 1 时客户端进街区后发，规则见 services/resume。
这里只管地城以外的战斗（世界、讨伐、任务等）；地城走 S_DUNGEON 的 RECONNECT（modules/dungeon）。
"""
import logging

from ..ids import C_EXPLORATION, S_EXPLORATION
from ..proto import MODULES
from ..services import resume as RS
from ..services import story as ST

M = MODULES["exploration"]
SAVE_KEYS = (RS.KEY,)
GIVE_UP = 1
SAIL_ICON = 515
log = logging.getLogger(__name__)


def register(router):
    def spot(name, table, column):
        @router.route(S_EXPLORATION, M.up[name])
        def click(ctx, rpc):
            event = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0
            row, at = ctx.design.row(table, event) or {}, len(ctx.out)
            try:
                if ctx.session.get("story_battle_clearing"):
                    raise ST.Refused("刚打赢的剧情战还在收尾")            # 这时再点会把战前的剧情重放一遍
                happened = ST.play(ctx, "click", row.get(column) or 0)
                shop = ctx.legacy["event_shop"](event)
                if not happened and row.get("_npc_icon") == SAIL_ICON:
                    ctx.send(C_EXPLORATION, u32=[[M.down["SwitchMap"]], [row["_map_id"]]], strs=[[]])
                    happened = True
                elif not happened and ctx.design.row("trigger", shop):
                    ST.play(ctx, "server_trigger", shop)
                    happened = True
            except ST.Refused as e:
                log.info("光点 %s 没做成：%s", event, e)
                happened = False
            log.info("光点 %s（任务 %s）：%s", event, row.get(column), "有事" if happened else "没有事")
            ctx.send(C_EXPLORATION, u32=[[M.down[name]], [int(happened)]], strs=[[]])
            ctx.out.insert(at, ctx.out.pop())                      # 应答在前，剧情在后

    spot("DistrictEventCheck", "district_event", "_quest_id")
    spot("WorldEventCheck", "world_event", "_questID")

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
