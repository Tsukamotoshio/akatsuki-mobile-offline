"""手游的地城楼层 → data/dungeon_floors.json（服务器的地城模块读）。

手游的地城只有活动副本（dgn_section_info 48 行）。楼层在一个资源包里（OBB 的
assets/data/data_dungeon_floor_txt_1_*.unity3d），275 个文本，名字是 <楼层号>_<变体 00001 – 00005>。

文本格式（客户端 FloorDataConverter / InteractDataParser）：
  $Model_Char=…  $Model_Item=…           这一层要预载的敌人、物件模型
  RNode=4 / Room=… / Rotate=… / ModelName=… / BuildType=…     一个房间开始
  $C<x>_<y>=<1 可走 / 0 不可走>,<交互物>   房间里的一格；交互物可以没有
  交互物：Uid:Sid:模型:Kind:朝向:参数（& 分隔）。Kind 是**手游的** InteractiveKind：
  1 敌人（Sid = mob_group）、2 采掘点 / 宝箱（Sid = salvage_group）、3 门、4 出口、5 出生点、6 破坏箱（Sid = dgn_break_box）、
  7 动态锚点（随机摆采掘点的位置）。

副本 → 楼层（SECTIONS）不在任何表里，原来由服务器下发，这里是重建的：两边按编号排正好一一对上，
每个副本、每个楼层都用一次。两条依据：有名字的 6 个副本，头目层的敌人对得上（《劫炎》、キングポム、紅騎士・エステル、
サンタ・みっしぃ、クロウ、シグムント）；普通层里破坏箱的编号（dgn_break_box 1001 – 1041）跟着副本走——1023 以前等于
副本号，1025 – 1033 等于副本的结算行号，1034 起是副本号 − 1（1024 和 1020 共用楼层，没有自己的箱号）。
细节见本地 docs/mobile/07-进度与实施手册.md 2.3。
一个副本两层：普通层（5 个变体，进副本时由服务器挑一个）→ 头目层（1 个变体）。

groups（自定）：敌人组（mob_group）只有地图上的模型，战斗里是哪个角色原来由服务器定，读不到。先取「战斗模型相同的敌方角色里 HP 最低的
一个」（HP 10 以下的是占位行，不算）。只有 rules/dungeon_battles.json 没写编成的组才用它。

读不全的副本（缺普通层或头目层）不写。

用法（在仓库根；要 UnityPy，只在这里用）：
  python tools/jp_mobile/design/dungeon_floors.py --obb <main.*.obb>
  python tools/jp_mobile/design/dungeon_floors.py --txt <已经解出来的文本目录>
"""
import argparse
import fnmatch
import glob
import io
import json
import os
import sys
import zipfile
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
MOBILE = os.path.dirname(HERE)
sys.path.insert(0, MOBILE)
from design import pc_dungeon, pc_event_dungeon, pc_floors  # noqa: E402
OUT = os.path.join(MOBILE, "data", "dungeon_floors.json")
PLAYER = 5
BUNDLE = "assets/data/data_dungeon_floor_txt_1_*.unity3d"
ADDED = os.path.join(MOBILE, "data", "overlay", pc_dungeon.FLOOR_KEY % "*")
MOB, GATE, EXIT, BOX, ANCHOR = 1, 3, 4, 6, 7
PLACEHOLDER_HP = 10

# 副本 → (普通层, 头目层)
SECTIONS = {
    8: (20001, 20002), 101: (20001, 20002),                                # ジオフロント-訓練場【wiki：訓練場-1 宝箱 1 个、-2 宝箱 2 个，和两层的采掘点个数对上】
    1001: (30001, 30002), 1002: (30003, 30004), 1003: (30005, 30006),      # 執行者の栄光 三档【头目名字对上】
    1004: (30007, 30008),                                                  # 宝物庫【对上】
    1005: (30009, 30010), 1006: (30011, 30012), 1007: (30013, 30014),      # 三种みっしぃ秘境（按顺序推断）
    1008: (30015, 30016),                                                  # 白の姫救出大作戦【对上】
    1009: (30017, 30018), 1010: (30019, 30020), 1011: (30021, 30022),
    1012: (30031, 30032),                                                  # サンタ・みっしぃの大冒険【对上】
    1013: (30034, 30033),                                                  # クロウ先輩のサヴァイヴ訓練【对上】；这一对头目层是单数号
    1014: (30035, 30036), 1015: (30037, 30038), 1016: (30039, 30040),
    1017: (30041, 30042), 1018: (30043, 30044), 1019: (30045, 30046),
    1020: (30047, 30048), 1024: (30047, 30048),                            # 猟兵団《赤い星座》の逆襲【对上】，两个副本同一个结算行
    1021: (30051, 30052), 1022: (30053, 30054), 1023: (30055, 30056),
    1025: (30061, 30062), 1026: (30063, 30064), 1027: (30065, 30066),
    1028: (30071, 30072), 1029: (30073, 30074), 1030: (30075, 30076),
    1031: (30081, 30082), 1032: (30083, 30084), 1033: (30085, 30086),
    1034: (30091, 30092), 1035: (30093, 30094), 1036: (30095, 30096),
    1037: (30101, 30102), 1038: (30103, 30104), 1039: (30105, 30106),
    1040: (30201, 30202), 1041: (30203, 30204), 1042: (30205, 30206),
    **pc_dungeon.SECTIONS,                                                 # 从 PC 版移来的，装了才有
}


def parse_interact(text):
    """「Uid:Sid:模型:Kind:朝向:参数」→ 字典；空串给 None。"""
    if not text:
        return None
    p = text.split(":")
    return {"uid": int(p[0]), "sid": int(p[1]), "model": p[2], "kind": int(p[3]), "dir": int(p[4]),
            "params": p[5].split("&") if p[5] else []}


def parse(text):
    """一层的文本 → {"chars": [模型], "items": [模型], "rooms": [{"node", "room", "rotate", "model", "build_type",
    "cells": [{"x", "y", "walk", "interact"}]}]}。"""
    floor, room = {"chars": [], "items": [], "rooms": []}, None
    for line in text.splitlines():
        key, eq, value = line.strip().partition("=")
        if not eq:
            continue
        if key in ("$Model_Char", "$Model_Item"):
            floor["chars" if key == "$Model_Char" else "items"] = [m for m in value.split(",") if m]
        elif key == "RNode":
            room = {"node": int(value), "room": "", "rotate": 0, "model": "", "build_type": 0, "cells": []}
            floor["rooms"].append(room)
        elif key.startswith("$C"):
            x, _, y = key[2:].partition("_")
            walk, _, interact = value.partition(",")
            room["cells"].append({"x": int(x), "y": int(y), "walk": walk == "1", "interact": parse_interact(interact)})
        elif key == "Room":
            room["room"] = value
        elif key == "Rotate":
            room["rotate"] = int(value)
        elif key == "ModelName":
            room["model"] = value
        elif key == "BuildType":
            room["build_type"] = int(value)
    return floor


def interacts(floor):
    return [c["interact"] for r in floor["rooms"] for c in r["cells"] if c["interact"]]


def cut_off(floor):
    """从出生点走不到的敌人、出口和锚点 [uid]。门都算能过；走到旁边一格就算到。"""
    things = [((c["x"], c["y"]), c["interact"]) for r in floor["rooms"] for c in r["cells"] if c["interact"]]
    walk = {(c["x"], c["y"]) for r in floor["rooms"] for c in r["cells"] if c["walk"]} | {at for at, it in things if it["kind"] == GATE}
    around = lambda x, y: ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))
    seen = {at for at, it in things if it["kind"] == PLAYER}
    todo = list(seen)
    while todo:
        new = {at for at in around(*todo.pop()) if at in walk} - seen
        seen |= new
        todo += new
    return [it["uid"] for at, it in things if it["kind"] in (MOB, EXIT, ANCHOR) and not seen & {at, *around(*at)}]


def grids(floors):
    """{房间的模型: 能走的格子（房间自己的坐标）}：手游的楼层里最常见的那种。有的楼层（10000）坐标是另一套，不算。"""
    seen = {}
    for room in (r for floor in floors for r in floor["rooms"]):
        size = 16 if room["node"] < pc_floors.ROOMS else 4
        local = {pc_floors.place(room["node"], x, y, room["rotate"]): (x, y) for x in range(size) for y in range(size)}
        walk = {(c["x"], c["y"]) for c in room["cells"] if c["walk"]}
        if walk <= set(local):
            seen.setdefault(room["model"], Counter())[frozenset(map(local.get, walk))] += 1
    return {model: found.most_common(1)[0][0] for model, found in seen.items()}


def pick_role(skin, roles, models):
    """地图模型 skin 的敌人在战斗里用哪个角色（自定，见文件开头）：战斗模型相同的敌方角色（稀有度 0）里 HP 最低的，占位行、从 PC 移来的活动敌人不算。"""
    ids = {i for i, m in models.items() if (m.get("_battleModel") or "").split("/")[0] == skin}
    cands = [r for r in roles.values() if r["_modelInfo"] in ids and not pc_event_dungeon.ported(r["_id"]) and not r["_rarity"] and r["_hp"] > PLACEHOLDER_HP]
    return min(cands, key=lambda r: (r["_hp"], r["_id"])) if cands else None


def variants(names, floor_id):
    return sorted(n for n in names if n.split("_")[0] == str(floor_id))


def build(texts, design):
    """服务器地城模块要的楼层数据（services/dungeon）：
    {"sections": {副本: {"pool": [普通层的变体名], "boss": 头目层名}},
     "floors": {楼层名: {"born": 出生点 uid（Kind 5，有几个取最小的）, "born_at": 它的格子 [x, y], "interacts": [[uid, Kind, Sid, 模型, [参数]]]}},
     "groups": {敌人组: 占位的战斗角色，或者整份编成（pc_dungeon.battle）}, "boxes": {破坏箱: 礼盒}（没写的按难度给）}。
    Kind 是手游的编号（1 敌人、2 采掘 / 宝箱、3 门、4 出口、5 出生点、6 破坏箱、7 动态锚点）。楼层不全的副本不写。
    groups：地图上出现的敌人组 → pick_role 选的角色（自定的占位，rules/dungeon_battles.json 里没写编成的组才用它）。"""
    out = {"sections": {}, "floors": {}, "groups": {}, "boxes": {}}
    for sid, (normal, boss) in sorted(SECTIONS.items()):
        pool, last = variants(texts, normal), variants(texts, boss)
        if not pool or not last:
            continue
        out["sections"][str(sid)] = {"pool": pool, "boss": last[0]}
        for floor_name in pool + last:
            if floor_name in out["floors"]:
                continue
            floor = parse(texts[floor_name])
            found = interacts(floor)
            born, x, y = min((c["interact"]["uid"], c["x"], c["y"]) for r in floor["rooms"] for c in r["cells"]
                             if c["interact"] and c["interact"]["kind"] == PLAYER)
            out["floors"][floor_name] = {"born": born, "born_at": [x, y],
                                         "interacts": [[it["uid"], it["kind"], it["sid"], it["model"], it["params"]] for it in found]}
    groups, roles, models = design.table("mob_group"), design.table("role"), design.table("role_model_info")
    for floor in out["floors"].values():
        for uid, kind, sid, _, _ in floor["interacts"]:
            if kind == MOB and str(sid) not in out["groups"]:
                role = pick_role((groups.get(sid) or {}).get("_skin") or "", roles, models)
                entry = pc_dungeon.battle(sid, design) or (role and role["_id"])
                if entry:
                    out["groups"][str(sid)] = entry
            elif kind == BOX and pc_dungeon.box_gift(sid):
                out["boxes"][str(sid)] = pc_dungeon.box_gift(sid)
    return out


def read_bundle(data):
    """资源包的字节 → {楼层名: 文本}。"""
    import UnityPy
    out = {}
    for obj in UnityPy.load(io.BytesIO(data)).objects:
        if obj.type.name == "TextAsset":
            tree = obj.read_typetree()
            out[tree["m_Name"]] = tree["m_Script"]
    return out


def obb_bundle(path):
    """OBB 里楼层资源包的字节。"""
    with zipfile.ZipFile(path) as z:
        found = [n for n in z.namelist() if fnmatch.fnmatch(n, BUNDLE)]
        if len(found) != 1:
            raise SystemExit("OBB 里找不到楼层资源包（%s），找到 %d 个" % (BUNDLE, len(found)))
        return z.read(found[0])


def read_obb(path):
    """手游自己的楼层，加上从 PC 版移来的（装了才有，见 pc_dungeon.py）。"""
    out = read_bundle(obb_bundle(path))
    for added in glob.glob(ADDED):
        with open(added, "rb") as f:
            out.update(read_bundle(f.read()))
    return out


def read_txt_dir(path):
    out = {}
    for f in glob.glob(os.path.join(path, "*.txt")):
        with open(f, encoding="utf-8") as fp:
            out[os.path.splitext(os.path.basename(f))[0]] = fp.read()
    return out


def main():
    ap = argparse.ArgumentParser(description="手游地城楼层 → data/dungeon_floors.json")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--obb", help="手游的 OBB 文件")
    src.add_argument("--txt", help="已经解出来的楼层文本目录")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()
    from server.data import Design
    data = build(read_obb(a.obb) if a.obb else read_txt_dir(a.txt), Design())
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print("%s：%d 个副本、%d 层" % (a.out, len(data["sections"]), len(data["floors"])))


if __name__ == "__main__":
    main()
