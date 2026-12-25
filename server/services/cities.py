"""能去哪些城市、人在哪（探索同步的内容）。

步骤：本地 docs/mobile/07-进度与实施手册.md 的 5c-1。
客户端的任务面板只列开放城市里的任务，世界地图也只显示开放的城市。开放的有：
- 去过的（visited_cities）和现在所在的，起点克洛斯贝尔一直开放；
- 能接的任务的接取地点：district_event 里 _step_npc_enabled 0、_step_npc_closed 1 的行（两列都是 0 的是各城市协会的常驻柜台，不算）；
- 进行中的任务走到过的步骤所在的地方（_step_npc_enabled ≤ 当前步骤）；
- 做完的任务走过的城镇（_city_type 1、3；街道和遗迹去过才留着）。
地图的开放跟着城市。
"""
import json

from ..ids import C_EXPLORATION
from . import dungeon as DG
from . import quest as Q
from . import resume as RS
from . import story as ST
from . import trigger as TR

SAVE_KEYS = ("last_city", "last_map", "visited_cities")
START = 101                                          # 克洛斯贝尔市，所在地图也是 101
LIBERL = 100
TOWNS = (1, 3)
SYNC, SWITCH_CITY = 3, 5


def city_maps(design):
    """{城市: 所在地图}"""
    return {r["_city_id"]: r["_map_id"] for r in design.table("exploration_city").values()}


def position(s):
    """(地图, 城市)：上次所在的地方。"""
    return int(s.get("last_map") or START), int(s.get("last_city") or START)


def open_cities(design, s, now):
    view = ST.View(s, lambda: 0, lambda qid: Q.closed(design, s, qid, now))
    towns = {r["_city_id"] for r in design.table("exploration_city").values() if r["_city_type"] in TOWNS}
    out = {START, position(s)[1], *map(int, s.get("visited_cities") or ())}
    statuses = {}
    for event in design.table("district_event").values():
        qid, city, step = event["_quest_id"], event["_city_id"], event["_step_npc_enabled"]
        row = design.row("quest", qid)
        if city in out or not row or not (step or event["_step_npc_closed"] == 1):
            continue
        if qid not in statuses:
            statuses[qid] = TR.quest_status(design, view, qid)
        status = statuses[qid]
        if status == Q.STARTABLE:
            opened = not step and row["_type"] in Q.BOARD
        elif status == Q.PENDING:
            quest = view.quest(qid)
            opened = step <= max(quest["pending_step"], quest["completed_step"])
        else:
            opened = status == Q.COMPLETED and city in towns
        if opened:
            out.add(city)
    return out


def sync(design, s, now, reconnect):
    """探索同步 3 的内容：(u32, strs)。reconnect：客户端进街区后问「戦闘を再開しますか」。"""
    cities, maps = open_cities(design, s, now), city_maps(design)
    where = position(s)
    data = {"city_list": {str(c): True for c in sorted(cities)},
            "map_list": {str(m): True for m in sorted({maps[c] for c in cities if c in maps} | {where[0]})}}
    return [[SYNC], [*where, int(reconnect)]], [[json.dumps(data, separators=(",", ":"))]]


def sync_rpcs(ctx):
    """探索同步，给 ctx.defer 用：提交之后才拼。地城的在登录时就问过续不续。"""
    offered = ctx.session.get(RS.OFFER) and not RS.in_dungeon(ctx.session.get(DG.RUN))
    u32, strs = sync(ctx.design, ctx.session, ctx.clock.now().timestamp(), bool(offered))
    return [(C_EXPLORATION, u32, strs)]


def go_home(ctx):
    """把客户端送进上次所在的城市（序章里它自己没有可以回的地方）。"""
    city = position(ctx.session)[1]
    ctx.send(C_EXPLORATION, u32=[[SWITCH_CITY], [city, city_maps(ctx.design).get(city, START)]], strs=[[]])


def arrive(design, s, city):
    """人到了这座城市：记下来。返回是不是刚从别的地图进利贝尔（成就「大陸移動」）。"""
    before, there = position(s)[0], city_maps(design)[city]
    s["last_city"], s["last_map"] = city, there
    if city not in (visited := list(s.get("visited_cities") or [START])):
        s["visited_cities"] = visited + [city]
    return there == LIBERL != before
