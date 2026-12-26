"""街区和世界地图：同步 Sync 16、去城市 SwitchCity 48、上报位置 UpdateLocation 96（5c）、点光点 DistrictEventCheck 32 / WorldEventCheck 128（5b）、
断线续玩的选择 Reconnected 144（6h）。换地图在客户端本地做，做完发 96；SwitchDungeon 64、SwitchBattle 80、SwitchMap 112 手游不发。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 5c、6h。
Sync → 3 [地图, 城市, 是否重连] + JSON 能去的城市和地图（services/cities）。
SwitchCity [城市]（任务面板的「前往」）→ 5 [城市, 地图]；没开放的回错误 65535。UpdateLocation [地图, 城市]：世界地图上到了一处之后发，没有应答；
在「場所選択」里选了光点进城的手游不发，由光点本身（_actionTime 2）记下人在哪。
点光点 [事件]（32 是 district_event 的行，128 是 world_event 的行）→ 4 / 7 [1 有事发生 / 0 没有]：任务的光点交给剧情引擎（services/story），
没有任务可做的，商店执行它开店的触发器。「出航」（图标 515）推 SwitchMap 6 [地图]，客户端切到这张世界地图；它挂的任务号只管什么时候出现，不推进任务。
命令号和错误码：proto.MODULES["exploration"]（从客户端枚举生成）。
Reconnected [0 继续 / 1 放弃]：探索同步里「是否重连」为 1 时客户端进街区后发，规则见 services/resume。
这里只管地城以外的战斗（世界、讨伐、任务等）；地城走 S_DUNGEON 的 RECONNECT（modules/dungeon）。
"""
import logging

from ..ids import C_EXPLORATION, S_EXPLORATION
from ..proto import MODULES
from ..services import battle_flow as BF
from ..services import battle_resume as BR
from ..services import cities as CT
from ..services import resume as RS
from ..services import shop as SH
from ..services import story as ST
from ..services import story_link as SL

M = MODULES["exploration"]
SAVE_KEYS = (RS.KEY, *CT.SAVE_KEYS)
GIVE_UP = 1
SAIL_ICON = 515
log = logging.getLogger(__name__)


def register(router):
    def arrive(ctx, city):
        work = ctx.work(CT.SAVE_KEYS)
        if CT.arrive(ctx.design, work, city):
            ctx.emit("count", what={"liberl": 1})
        ctx.put_work(work)

    def spot(name, table, column):
        @router.route(S_EXPLORATION, M.up[name])
        def click(ctx, rpc):
            event = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0
            row, at = ctx.design.row(table, event) or {}, len(ctx.out)
            if row.get("_actionTime") == SL.ENTER_CITY:
                arrive(ctx, row["_storyPoint"])
            try:
                if ctx.session.get(BF.IN):
                    raise ST.Refused("战斗正在加载")                       # 剧情播完到加载画面出来之间还点得到街区
                if ctx.session.get("story_battle_clearing"):
                    raise ST.Refused("刚打赢的剧情战还在收尾")            # 这时再点会把战前的剧情重放一遍
                if row.get("_npc_icon") == SAIL_ICON:
                    ctx.send(C_EXPLORATION, u32=[[M.down["SwitchMap"]], [row["_map_id"]]], strs=[[]])
                    happened = True
                else:
                    happened = ST.play(ctx, "click", row.get(column) or 0)
                    shop = SH.open_trigger(ctx.design, row)
                    if not happened and ctx.design.row("trigger", shop):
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

    @router.route(S_EXPLORATION, M.up["Sync"])
    def sync(ctx, rpc):
        ctx.emit("arrived")
        ctx.defer(lambda: CT.sync_rpcs(ctx))

    @router.route(S_EXPLORATION, M.up["SwitchCity"])
    def switch_city(ctx, rpc):
        ctx.emit("arrived")
        city = rpc.u32[1][0] if len(rpc.u32) > 1 and rpc.u32[1] else 0
        if city not in CT.city_maps(ctx.design) or city not in CT.open_cities(ctx.design, ctx.session, ctx.clock.now().timestamp()):
            log.info("去不了城市 %s：没有开放", city)
            ctx.send(C_EXPLORATION, u32=[[M.down["Error"]], [M.errno["EventCheckFail"], city]], strs=[[]])
            return
        arrive(ctx, city)
        ctx.send(C_EXPLORATION, u32=[[M.down["SwitchCity"]], [city, CT.city_maps(ctx.design)[city]]], strs=[[]])

    @router.route(S_EXPLORATION, M.up["UpdateLocation"])
    def update_location(ctx, rpc):
        ctx.emit("arrived")
        city = rpc.u32[1][1] if len(rpc.u32) > 1 and len(rpc.u32[1]) > 1 else 0
        if city in CT.city_maps(ctx.design):
            arrive(ctx, city)

    @router.route(S_EXPLORATION, M.up["Reconnected"])
    def reconnected(ctx, rpc):
        if len(rpc.u32) > 1 and rpc.u32[1][:1] == (GIVE_UP,):
            log.info("断线续玩：放弃战斗")
            BR.give_up(ctx)
            return
        going = RS.load(ctx) and BR.go_on(ctx)
        log.info("断线续玩：%s", "继续战斗" if going else "没有可以继续的战斗")
        if not going:
            ctx.defer(lambda: CT.sync_rpcs(ctx))
