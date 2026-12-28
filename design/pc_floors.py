"""PC 版的探索地楼层（data/dungeon/floor/json）→ 手游的楼层文本（格式见 dungeon_floors.py）。

两边的地城是同一套设计：16 个房间排成 4×4，房间之间是通道，节点编号、旋转的算法一样；PC 房间的 ArtTableName 就是手游合并包的名字。
同名房间的可走格子两边差几格，跟着地形走：手游的楼层用过这个房间就照手游的（dungeon_floors.grids），没用过的（如 stre）照 PC 的。
  - 格子：PC 是房间自己的坐标，手游是整层的坐标，先转再平移；不可走的格子只有上面有物件时才写。
  - 物件：种类编号不同（KINDS）。朝向两边都按没转过的房间写，客户端画的时候再加上房间的旋转。
  - 门：各地形自己的门模型手游没有，一律用手游的通用门 obj018_01；地形自带的门，朝向在房间的美术文件里，不在楼层文件里。
    参数是「触发器 & 循环 & 能不能点 & 一开始就开着」。LaunchId 99999 的是封门：点不了，这一层的敌人清完由服务器打开（services/dungeon.sealed）。
  - 破坏箱：模型按箱号查表，要写进预载清单，否则箱子不出现。
雪地（snow）、樱花（saku）的房间手游没有，和街道（road）是同一套布局换了贴图，用街道的（familiar）。
PC 把几个敌人放在走不到的角落，只作预载（stray），不搬。关着不能点、也没有东西去开的门是牢房的布景（shut），不搬，那一格走不过去。
手游走不到的格子上的锚点不要（敌人、出口站在旁边一格就能碰，走不走得到由 dungeon_floors.cut_off 查）；压力板和开关去掉；传送台连着的两块地方断开时铺一条最短的路（bridged）。出生点落在走不到的格子上、由剧情或开关开的门、查不到的编号都报 Unsupported。敌人的等级、「不计入结算」不搬：编成和结算由服务器的规则定。
"""
import json
import re
from collections import deque

KINDS = {1: 1, 3: 2, 5: 3, 7: 4, 9: 5, 12: 6, 13: 7}                       # PC → 手游：敌人、采掘点、门、出口、出生点、破坏箱、动态锚点
MOB, SALVAGE, DOOR, EXIT, BORN, BOX, ANCHOR = 1, 3, 5, 7, 9, 12, 13                             # PC 的编号
PLATE, SWITCH = 4, 6                                                        # 压力板（陷阱、传送台）、开关：手游没有
SID = {MOB: "MobId", SALVAGE: "SalvageId", BOX: "BreakBoxId"}
PARAMS = {SALVAGE: "0", EXIT: "0&1&", BOX: "0"}                            # 照手游原有的楼层
GATE, SEALED = "obj018_01", 99999
ROOMS, UPRIGHT, SPAN = 16, 36, 20                                          # 节点号：0–15 房间，16–35 竖通道，36 起横通道；房间间距 20 格
LIKE_ROAD = re.compile(r'"(?:snow|saku)_')
CRATES = {"obj056_01": "obj041_01"}                                         # 万圣节的南瓜箱手游没有，用别的活动箱
EXITS = {"carg_601": (5, 14)}                                              # 手游改过的房间：出口照手游楼层的位置
CHEST = "obj005_01"                                                       # 锚点上刷的要钥匙的宝箱（PC salvage_group 22001 起）：模型按宝箱号查表，也要预载


class Unsupported(ValueError):
    pass


def place(node, x, y, degree):
    """房间自己的格子 → 整层的格子。"""
    if node < ROOMS:
        size, left, top = 16, 4 + node % 4 * SPAN, 4 + node // 4 * SPAN
    elif node < UPRIGHT:
        size, left, top = 4, 10 + (node - ROOMS) % 4 * SPAN, (node - ROOMS) // 4 * SPAN
    else:
        size, left, top = 4, (node - UPRIGHT) % 5 * SPAN, 10 + (node - UPRIGHT) // 5 * SPAN
    for _ in range(degree // 90 % 4):
        x, y = y, size - 1 - x
    return x + left, y + top


def familiar(text):
    """手游没有的地形换成布局一样的，没有的箱子换一种。"""
    for old, new in CRATES.items():
        text = text.replace(old, new)
    return LIKE_ROAD.sub('"road_', text)


def stray(cell):
    it = cell.get("Interact")
    return bool(it) and it["Kind"] == MOB and not cell["IsMovable"] and it.get("IgnoreInResult", False)


def shut(cell):
    it = cell.get("Interact")
    return bool(it) and it["Kind"] == DOOR and it["NonInteractive"] and not (it["DefaultOn"] or it["TriggerId"] or it["LaunchId"])


def look(table, key, what):
    if key not in table:
        raise Unsupported("%s没有这一行：%s" % (what, key))
    return table[key]


def door(it, tile):
    """(朝向, 参数)。tile：美术文件里这一格的东西。"""
    if it["TriggerId"] or it["NonInteractive"] and not it["DefaultOn"] and it["LaunchId"] != SEALED:
        raise Unsupported("由剧情开的门：%s" % it["Uid"])
    turn = it["Direction"]
    if not it["IsNativeToken"]:
        turn = next((round(part["EulerAngles"]["y"]) % 360 for parts in tile.get("Datas", {}).values() for part in parts if part["ModuleName"] == it["ModelName"]), None)
        if turn is None:
            raise Unsupported("美术文件里没有这扇门：%s" % it["Uid"])
    return turn, "0&%d&%d&%d" % (it["Loop"], not it["NonInteractive"], it["DefaultOn"])


def interact(it, tile, groups, boxes):
    """(「Uid:Sid:模型:Kind:朝向:参数」, 要预载的物件模型)"""
    kind, sid = look(KINDS, it["Kind"], "手游的物件种类里"), it.get(SID.get(it["Kind"]), 0)
    model, turn, params = it["ModelName"], it["Direction"], PARAMS.get(it["Kind"], "")
    load = model
    if it["Kind"] == MOB:
        sid, load = groups.get(sid, sid), "empty"
    elif it["Kind"] == DOOR:
        model = load = GATE
        turn, params = door(it, tile)
    elif it["Kind"] == BOX:
        load = look(boxes, sid, "破坏箱表")
    return ":".join(map(str, (10000000 + kind * 100000 + it["Uid"] % 100000, sid, model, kind, turn, params))), load


def models(text):
    """这一层用到的房间美术名。"""
    return {b["RoomData"]["ArtTableName"].removesuffix("_art") for b in json.loads(text)["Buildings"].values()}


def sids(text, kind):
    """这一层某种物件（MOB、SALVAGE、BOX）用到的编号。"""
    cells = (c for b in json.loads(text)["Buildings"].values() for c in b["RoomData"]["GridDatas"].values())
    return {c["Interact"][SID[kind]] for c in cells if c.get("Interact") and c["Interact"]["Kind"] == kind and not stray(c)}


def mobs(text):
    return sids(text, MOB)


def on_mobile(cells, own, way_out=None):
    """房间的格子按手游的可走格子改：[(x, y, 能不能走, 物件)]。own：手游这个房间能走的格子，None = 手游没用过这个房间；way_out：出口在手游的位置，None = 不动。门照 PC 的。"""
    out = {(c["TileId"]["x"], c["TileId"]["y"]): (c["IsMovable"], None if stray(c) or shut(c) else c.get("Interact")) for c in cells}
    if way_out and own:
        for at in [at for at, (_, it) in out.items() if it and it["Kind"] == EXIT]:
            out[way_out], out[at] = (True, out[at][1]), (out[at][0], None)
    for at in {*out, *own} if own is not None else ():
        walk, it = out.get(at, (False, None))
        if it and it["Kind"] == DOOR:
            continue
        if it and walk and at not in own:
            if it["Kind"] == BORN:
                raise Unsupported("出生点在手游走不到的格子上：%s" % it["Uid"])
            it = None if it["Kind"] == ANCHOR else it
        out[at] = at in own, it
    return [(*at, *cell) for at, cell in bridged(out).items()]


def bridged(cells):
    """去掉手游没有的压力板和开关。传送台把房间里断开的几块地连在一起，没有它就过不去：踩板所在的几块之间补上最少的可走格子。"""
    plates = [at for at, (_, it) in cells.items() if it and it["Kind"] in (PLATE, SWITCH)]
    out = {at: (walk, None if at in plates else it) for at, (walk, it) in cells.items()}
    for goal in plates[1:]:
        cost, came, todo = {plates[0]: 0}, {}, deque([plates[0]])
        while todo:                                                          # 0-1 最短路：可走的格子不花钱
            at = todo.popleft()
            for to in ((at[0] + 1, at[1]), (at[0] - 1, at[1]), (at[0], at[1] + 1), (at[0], at[1] - 1)):
                step = 0 if out.get(to, (False,))[0] else 1
                if 0 <= to[0] < 16 and 0 <= to[1] < 16 and cost[at] + step < cost.get(to, 999):
                    cost[to], came[to] = cost[at] + step, at
                    (todo.append if step else todo.appendleft)(to)
        while goal:
            out[goal] = True, out.get(goal, (True, None))[1]
            goal = came.get(goal)
    return out


def convert(text, art, skins, boxes, groups=None, grids=None):
    """一层的 json → 手游的文本。art：{美术名: 美术文件的 json}；skins：{手游的敌人组: 地图上的模型}；boxes：{箱号: 模型}；groups：敌人组换号 {PC 的: 手游的}；grids：{美术名: 手游能走的格子}。"""
    floor, groups = json.loads(text), groups or {}
    lines, chars, items = [], set(), set()
    for room in sorted(floor["Buildings"].values(), key=lambda b: b["SpaceId"]):
        node, degree, data = room["SpaceId"], room["Degree"], room["RoomData"]
        model = data["ArtTableName"].removesuffix("_art")
        tiles = look(art, model, "美术文件")["TileDatas"]
        lines += ["RNode=%d" % node, "Room=%s" % room["DataName"].removesuffix("_design"), "Rotate=%d" % degree, "ModelName=%s" % model, "BuildType=%d" % (16 if node < ROOMS else 4)]
        for x, y, walk, it in on_mobile(data["GridDatas"].values(), (grids or {}).get(model), EXITS.get(model)):
            said = ""
            if it:
                said, load = interact(it, tiles.get("%d_%d" % (x, y), {}), groups, boxes)
                items |= {load, CHEST} if it["Kind"] == ANCHOR else {load}
                if it["Kind"] == MOB:
                    chars.add(look(skins, groups.get(it["MobId"], it["MobId"]), "敌人组表"))
            if walk or it:
                lines.append("$C%d_%d=%d,%s" % (*place(node, x, y, degree), walk, said))
    if not chars and any(c.get("Interact", {}).get("LaunchId") == SEALED for r in floor["Buildings"].values() for c in r["RoomData"]["GridDatas"].values()):
        raise Unsupported("有封门却没有敌人，门永远不开")
    return "\r\n".join(["$Model_Char=" + ",".join(sorted(chars)), "$Model_Item=" + ",".join(sorted(items - {"empty"})), *lines, "", ""])
