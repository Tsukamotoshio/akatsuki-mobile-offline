"""手游的地城楼层 → 旧实现进副本要读的四个数据文件（section_floors / explore_runs / floor_interacts / floor_mobs）。

手游的地城只有活动副本（dgn_section_info 48 行）。楼层在一个资源包里（OBB 的
assets/data/data_dungeon_floor_txt_1_*.unity3d），275 个文本，名字是 <楼层号>_<变体 00001 – 00005>。
PC 版每个楼层是一个 JSON 资源包、哪个副本用哪些楼层按命名规律找；手游两样都不同，所以不走旧的导出脚本，直接生成。

文本格式（客户端 FloorDataConverter / InteractDataParser）：
  $Model_Char=…  $Model_Item=…           这一层要预载的敌人、物件模型
  RNode=4 / Room=… / Rotate=… / ModelName=… / BuildType=…     一个房间开始
  $C<x>_<y>=<1 可走 / 0 不可走>,<交互物>   房间里的一格；交互物可以没有
  交互物：Uid:Sid:模型:Kind:朝向:参数（& 分隔）。Kind 是**手游的** InteractiveKind，和 PC 的编号不同：
  1 敌人（Sid = mob_group）、2 采掘点 / 宝箱（Sid = salvage_group）、3 门、4 出口、5 出生点、6 破坏箱（Sid = dgn_break_box）、
  7 动态锚点（随机摆采掘点的位置）。
  旧实现按 PC 的编号办事（3 采掘、5 门、7 出口、9 玩家、12 破坏箱、13 动态锚点），所以写 floor_interacts 时换成 PC 的编号，
  Sid 写到旧代码读的键里（mob / salvage / box）。客户端上行的交互请求带的是手游编号，接入时要在桥里换算（这里不管）。

副本 → 楼层（SECTIONS）不在任何表里，原来由服务器下发，这里是重建的：两边按编号排正好一一对上，
每个副本、每个楼层都用一次。两条依据：有名字的 6 个副本，头目层的敌人对得上（《劫炎》、キングポム、紅騎士・エステル、
サンタ・みっしぃ、クロウ、シグムント）；普通层里破坏箱的编号（dgn_break_box 1001 – 1041）跟着副本走——1023 以前等于
副本号，1025 – 1033 等于副本的结算行号，1034 起是副本号 − 1（1024 和 1020 共用楼层，没有自己的箱号）。
细节见本地 docs/mobile/07-进度与实施手册.md 2.3。
一个副本两层：普通层（5 个变体，进副本时由服务器挑一个）→ 头目层（1 个变体）。

自定、以后要定的：敌人组（mob_group）只有地图上的模型，战斗里是哪个角色、多强，原来是服务器定的，读不到。
这里先取「战斗模型相同的敌方角色里 HP 最低的一个」（HP 10 以下的是占位行，不算），只保证能开战，
强度不代表原版（三档难度现在是同一个角色，个别头目比杂兵还弱）。

接入运行流程时要注意的（这次只是工具）：
  - legacy_data/build.py 每次会清空默认输出目录，它的步骤里那五个旧的楼层脚本在手游上只产出空表：
    要么把那五步拿掉，要么让它最后调这里，否则这四个文件会被空表盖掉。
  - 旧 dungeon.py 的 STORY_SECTION_FLOORS 把副本 1010 写死成 PC 的一层，排在 explore_runs 前面，要在桥里清掉。

另外写一份新服务器地城模块读的 data/dungeon_floors.json（runtime()：手游自己的 Kind 编号，不换算）。

用法（在仓库根；要 UnityPy，只在这里用）：
  python tools/jp_mobile/legacy_data/floors.py --obb <main.*.obb> [--out 输出目录]
  python tools/jp_mobile/legacy_data/floors.py --txt <已经解出来的文本目录>
"""
import argparse
import fnmatch
import glob
import io
import json
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
MOBILE = os.path.dirname(HERE)
DEFAULT_OUT = os.path.join(MOBILE, "data", "legacy_json")
RUNTIME_OUT = os.path.join(MOBILE, "data", "dungeon_floors.json")     # 新服务器的地城模块读（手游自己的 Kind 编号，不换算），legacy_data/build.py 不会清它
PLAYER = 5
BUNDLE = "assets/data/data_dungeon_floor_txt_1_*.unity3d"
MOB = 1
# 手游的 Kind → (旧实现用的 PC 编号, Sid 写到哪个键)
LEGACY_KIND = {1: (1, "mob"), 2: (3, "salvage"), 3: (5, "sid"), 4: (7, "sid"), 5: (9, "sid"), 6: (12, "box"), 7: (13, "sid")}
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


def floor_interacts(floor):
    """旧实现 floor_interacts.json 里一层的内容：{uid: {"kind" PC 的编号, "mob" / "salvage" / "box" / "sid", "params", "model"}}。"""
    out = {}
    for it in interacts(floor):
        kind, key = LEGACY_KIND.get(it["kind"], (it["kind"], "sid"))
        rec = {"kind": kind}
        if it["sid"]:
            rec[key] = it["sid"]
        if it["params"]:
            rec["params"] = it["params"]
        if it["model"] and it["model"] != "empty":
            rec["model"] = it["model"]
        out[str(it["uid"])] = rec
    return out


def pick_role(skin, roles, models):
    """地图模型 skin 的敌人在战斗里用哪个角色（自定，见文件开头）：战斗模型相同的敌方角色（稀有度 0）里 HP 最低的，占位行不算。"""
    ids = {i for i, m in models.items() if (m.get("_battleModel") or "").split("/")[0] == skin}
    cands = [r for r in roles.values() if r["_modelInfo"] in ids and not r["_rarity"] and r["_hp"] > PLACEHOLDER_HP]
    return min(cands, key=lambda r: (r["_hp"], r["_id"])) if cands else None


def floor_mobs(floor, groups, roles, models):
    """旧实现 floor_mobs.json 里一层的内容：{uid: {"group", "skin", "role", "lv", "spd", "hp", "atk", "cls"}}。
    找不到角色的敌人不写（返回的第二项列出它们的 mob_group）。"""
    out, missing = {}, []
    for it in interacts(floor):
        if it["kind"] != MOB:
            continue
        group = groups.get(it["sid"]) or {}
        role = pick_role(group.get("_skin") or "", roles, models)
        if not role:
            missing.append(it["sid"])
            continue
        out[str(it["uid"])] = {"group": it["sid"], "skin": group["_skin"], "role": role["_id"], "lv": 1,
                               "spd": float(role["_spd"]), "hp": float(role["_hp"]), "atk": int(role["_commonAtk"]),
                               "cls": int(group.get("_mobClass") or 0)}
    return out, sorted(set(missing))


def variants(names, floor_id):
    return sorted(n for n in names if n.split("_")[0] == str(floor_id))


def build(texts, design, names=None):
    """texts {楼层名: 文本}，design 给 table(名字) → {id: 行}，names {副本: 名字}。
    返回 ({文件名: 内容}, [问题])。楼层不全的副本不写进去。"""
    sections, groups = design.table("dgn_section_info"), design.table("mob_group")
    roles, models = design.table("role"), design.table("role_model_info")
    files = {"section_floors.json": {}, "explore_runs.json": {}, "floor_interacts.json": {}, "floor_mobs.json": {}}
    problems = []
    for sid, (normal, boss) in sorted(SECTIONS.items()):
        pool, last = variants(texts, normal), variants(texts, boss)
        if sid not in sections or not pool or not last:
            problems.append("副本 %d：表里没有这个副本，或者缺楼层 %d / %d" % (sid, normal, boss))
            continue
        name = (names or {}).get(sid, "")
        files["section_floors.json"][str(sid)] = [pool[0], last[0]]
        files["explore_runs.json"][str(sid)] = {"site": name, "tier": sections[sid]["_difficulty"], "name": name,
                                                "pools": [pool], "boss": last[0]}
        for floor_name in pool + last:
            if floor_name in files["floor_interacts.json"]:
                continue
            floor = parse(texts[floor_name])
            files["floor_interacts.json"][floor_name] = floor_interacts(floor)
            files["floor_mobs.json"][floor_name], missing = floor_mobs(floor, groups, roles, models)
            problems += ["%s：敌人组 %d 找不到战斗角色" % (floor_name, g) for g in missing]
    return files, problems


def runtime(texts, design=None):
    """新服务器地城模块要的楼层数据（services/dungeon）：
    {"sections": {副本: {"pool": [普通层的变体名], "boss": 头目层名}},
     "floors": {楼层名: {"born": 出生点 uid（Kind 5，有几个取最小的）, "born_at": 它的格子 [x, y], "interacts": [[uid, Kind, Sid, 模型, [参数]]]}},
     "groups": {敌人组: 占位的战斗角色}}。
    Kind 是手游的编号（1 敌人、2 采掘 / 宝箱、3 门、4 出口、5 出生点、6 破坏箱、7 动态锚点）。楼层不全的副本不写。
    groups 只在给了 design 时写：地图上出现的敌人组 → pick_role 选的角色（自定的占位，rules/dungeon_battles.json 里没写编成的组才用它）。"""
    out = {"sections": {}, "floors": {}, "groups": {}}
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
    if design is not None:
        groups, roles, models = design.table("mob_group"), design.table("role"), design.table("role_model_info")
        for floor in out["floors"].values():
            for uid, kind, sid, _, _ in floor["interacts"]:
                role = pick_role((groups.get(sid) or {}).get("_skin") or "", roles, models) if kind == MOB else None
                if role:
                    out["groups"][str(sid)] = role["_id"]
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


def read_obb(path):
    with zipfile.ZipFile(path) as z:
        found = [n for n in z.namelist() if fnmatch.fnmatch(n, BUNDLE)]
        if len(found) != 1:
            raise SystemExit("OBB 里找不到楼层资源包（%s），找到 %d 个" % (BUNDLE, len(found)))
        return read_bundle(z.read(found[0]))


def read_txt_dir(path):
    out = {}
    for f in glob.glob(os.path.join(path, "*.txt")):
        with open(f, encoding="utf-8") as fp:
            out[os.path.splitext(os.path.basename(f))[0]] = fp.read()
    return out


def section_names(design):
    texts = {}
    for table in ("text", "text_jp"):
        try:
            rows = design.table(table)
        except OSError:
            continue
        for i, row in rows.items():
            texts[i] = next((v for v in row.values() if isinstance(v, str)), "")
    return {i: texts.get(r["_secNameId"], "") for i, r in design.table("dgn_section_info").items()}


def main():
    ap = argparse.ArgumentParser(description="手游地城楼层 → 旧实现的四个数据文件")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--obb", help="手游的 OBB 文件")
    src.add_argument("--txt", help="已经解出来的楼层文本目录")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--runtime", default=RUNTIME_OUT, help="新服务器地城模块读的 dungeon_floors.json 写到哪")
    a = ap.parse_args()
    sys.path.insert(0, MOBILE)
    from server.data import Design
    design = Design()
    texts = read_obb(a.obb) if a.obb else read_txt_dir(a.txt)
    files, problems = build(texts, design, section_names(design))
    os.makedirs(a.out, exist_ok=True)
    for name, content in files.items():
        with open(os.path.join(a.out, name), "w", encoding="utf-8", newline="\n") as f:
            json.dump(content, f, ensure_ascii=False, indent=1)
        print("%s：%d 项" % (name, len(content)))
    data = runtime(texts, design)
    os.makedirs(os.path.dirname(os.path.abspath(a.runtime)), exist_ok=True)
    with open(a.runtime, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    print("%s：%d 个副本、%d 层" % (a.runtime, len(data["sections"]), len(data["floors"])))
    for p in problems:
        print("!!", p)
    print("写到", a.out)


if __name__ == "__main__":
    main()
