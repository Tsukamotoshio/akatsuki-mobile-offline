"""PC 版独有的探索地（活动副本）移到手游：副本、难度、敌人组的行和楼层。跟着 pc_story.py 一起做。

楼层的转换见 pc_floors.py。手游里还留着这些副本的名字、说明、横幅、敌人角色和奖励物品，缺的是表里的行和楼层文本。
  - 副本号 = EVENT + PC 的号（手游一次性活动的号都在 1000 以上）；实例、难度、结算行沿用 PC 的号。
  - PC 的楼层号、敌人组号和手游的有重复，一律换成按难度编的：楼层号 = 难度 × 10 + 1（普通层）/ 2（头目层），敌人组号见 group。几个难度共用楼层的副本也因此各有一份，等级才能分开配（rules/dungeon_battles.json）。
  - 难度 → 楼层不在任何表里：楼层号和难度号各按顺序一一对上，头目层的敌人组接在普通层后面。初級的号排在最后，是后来加的。
  - 难度行里 PC 和手游写法不同的几列（FIXED）照手游的活动副本填；手游的扫荡没有做，扫荡券数给 0。
"""
import glob
import json
import os

from . import pc_floors

FLOOR_KEY, FLOOR_DIR = "data/data_dungeon_floor_txt_pc.unity3d", "data/dungeon/floor/"
EVENT = 2000
DUNGEONS = {9: {3604: (36007, 36008), 3601: (36001, 36002), 3602: (36003, 36004), 3603: (36005, 36006)}}      # {PC 副本号: {难度: PC 的 (普通层, 头目层)}}，难度从低到高：みっしぃ☆パラダイス
SKIPPED = {"36005_00002"}                                                    # 要踩压力板（手游没有）才走得到出口的变体
PLACES = {section: pair for sections in DUNGEONS.values() for section, pair in sections.items()}
SECTIONS = {section: (section * 10 + 1, section * 10 + 2) for section in PLACES}
FIXED = {"_secType": 0, "_dgnType": 0, "_campingScenes": "21", "_wipe_out_tickets": [0, 0]}
TABLES = ("event_dungeon", "dgn_instance_info", "dgn_section_info", "dgn_result", "mob_group")


def group(section, old):
    """这个难度自己的敌人组号。"""
    return section * 100000 + old


def copies(names):
    """{新楼层名: (难度, PC 楼层名)}"""
    out = {}
    for section, pair in PLACES.items():
        for new, old in zip(SECTIONS[section], pair):
            found = [n for n in names if n.split("_")[0] == str(old) and n not in SKIPPED]
            if not found:
                raise SystemExit("PC 版没有这个楼层：%s" % old)
            out.update(("%d_%s" % (new, n.split("_")[1]), (section, n)) for n in found)
    return out


def new_rows(pc, floors):
    """{手游表: [PC 的行，换了号]}，列由 pc_story.convert 对齐。floors：做好的楼层里 {难度: {PC 敌人组}}。"""
    events = [pc["event_dungeon"][i] for i in DUNGEONS]
    sections = [pc["dgn_section_info"][s] for s in PLACES]
    return {"event_dungeon": [{**r, "_id": EVENT + r["_id"]} for r in events],
            "dgn_instance_info": [pc["dgn_instance_info"][r["_instanceId"]] for r in events],
            "dgn_section_info": [{**r, **FIXED} for r in sections],
            "dgn_result": [pc["dgn_result"][i] for i in sorted({r["_resultId"] for r in sections})],
            "mob_group": [{**pc["mob_group"][g], "_id": group(section, g)} for section, groups in floors.items() for g in sorted(groups)]}


def build(source, art, pc):
    """→ ({楼层名: 手游的文本}, 表里要加的行)。source、art：read 读出来的。"""
    texts, used = {}, {}
    skins = {i: r["_skin"] for i, r in pc["mob_group"].items()}
    boxes = {i: r["_skin"] for i, r in pc["dgn_break_box"].items()}
    for name, (section, old) in copies(source).items():
        mine = pc_floors.mobs(source[old])
        used.setdefault(section, set()).update(mine)
        numbers = {g: group(section, g) for g in mine}
        texts[name] = pc_floors.convert(source[old], art, {numbers[g]: skins[g] for g in mine}, boxes, numbers)
    return texts, new_rows(pc, used)


def read(folder, wanted):
    """PC 版的 AssetBundles 目录 → (楼层 json, 房间的美术文件)，只读 wanted 楼层和它们用到的房间。"""
    import UnityPy

    def texts(kind, name):
        out = {}
        for path in glob.glob(os.path.join(folder, "data", "data_dungeon_%s_json_%s.unity3d" % (kind, name))):
            out.update((o.peek_name(), o.read().m_Script) for o in UnityPy.load(path).objects if o.type.name == "TextAsset")
        return out
    floors = {name: text for floor in wanted for name, text in texts("floor", "%d_*" % floor).items()}
    rooms = sorted(set().union(*map(pc_floors.models, floors.values())))
    return floors, {room: json.loads(text) for room in rooms for text in texts("art", room + "_art").values()}
