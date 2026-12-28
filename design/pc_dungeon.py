"""PC 版独有的探索地（活动副本）移到手游：副本、难度、敌人组的行和楼层。跟着 pc_story.py 一起做。

楼层的转换见 pc_floors.py。手游里还留着这些副本的名字、说明、横幅、敌人角色和奖励物品，缺的是表里的行和楼层文本。
  - 副本号 = EVENT + PC 的号（手游一次性活动的号都在 1000 以上）；实例、难度、结算行沿用 PC 的号。
  - PC 的楼层号、敌人组号和手游的有重复，一律换成按难度编的：楼层号 = 难度 × 10 + 1（普通层）/ 2（头目层），敌人组号见 group。几个难度共用楼层的副本也因此各有一份，等级才能分开配（rules/dungeon_battles.json）。
  - 难度 → 楼层不在任何表里：楼层号和难度号各按顺序一一对上，头目层的敌人组接在普通层后面。初級的号排在最后，是后来加的。
  - 难度行里 PC 和手游写法不同的几列（FIXED）照手游的活动副本填；手游的扫荡没有做，扫荡券数给 0。
  - 一层有几个变体，转不了的（要踩压力板等）不收；一个都不剩就报错。
  - ミラの宝物庫的宝箱要「古ぼけた鍵」：宝箱行（KEYED）和它的条件触发器手游没有，一起移来。
"""
import glob
import json
import os

from . import pc_floors

FLOOR_KEY, FLOOR_DIR = "data/data_dungeon_floor_txt_pc.unity3d", "data/dungeon/floor/"
EVENT = 2000
DUNGEONS = {8: {3204: (32007, 32008), 3201: (32001, 32002), 3202: (32003, 32004), 3203: (32005, 32006)},           # {PC 副本号: {难度: PC 的 (普通层, 头目层)}}，难度从低到高：ミラの宝物庫
            9: {3604: (36007, 36008), 3601: (36001, 36002), 3602: (36003, 36004), 3603: (36005, 36006)},           # みっしぃ☆パラダイス
            18: {3651: (36501, 36502), 3652: (36503, 36504), 3653: (36505, 36506)},                                # 覚醒用 / 訓練用 / クラフト育成用：夢のみっしぃパラダイス
            19: {3701: (37001, 37002), 3702: (37003, 37004), 3703: (37005, 37006)},
            20: {3751: (37501, 37502), 3752: (37503, 37504), 3753: (37505, 37506)}}
KEYED = {3204: 22001, 3201: 22002, 3202: 22003, 3203: 22004}                 # 难度 → 锚点上刷的宝箱（salvage_group），内容见 rules/dungeon_chests.json
PLACES = {section: pair for sections in DUNGEONS.values() for section, pair in sections.items()}
SECTIONS = {section: (section * 10 + 1, section * 10 + 2) for section in PLACES}
FIXED = {"_secType": 0, "_dgnType": 0, "_campingScenes": "21", "_wipe_out_tickets": [0, 0]}
TABLES = ("event_dungeon", "dgn_instance_info", "dgn_section_info", "dgn_result", "mob_group", "salvage_group", "trigger")


def group(section, old):
    """这个难度自己的敌人组号。"""
    return section * 100000 + old


def copies(names):
    """{新楼层名: (难度, PC 楼层名)}"""
    out = {}
    for section, pair in PLACES.items():
        for new, old in zip(SECTIONS[section], pair):
            found = [n for n in names if n.split("_")[0] == str(old)]
            if not found:
                raise SystemExit("PC 版没有这个楼层：%s" % old)
            out.update(("%d_%s" % (new, n.split("_")[1]), (section, n)) for n in found)
    return out


def new_rows(pc, floors):
    """{手游表: [PC 的行，换了号]}，列由 pc_story.convert 对齐。floors：做好的楼层里 {难度: {PC 敌人组}}。"""
    events = [pc["event_dungeon"][i] for i in DUNGEONS]
    sections = [pc["dgn_section_info"][s] for s in PLACES]
    chests = [pc["salvage_group"][i] for i in KEYED.values()]
    return {"event_dungeon": [{**r, "_id": EVENT + r["_id"]} for r in events],
            "dgn_instance_info": [pc["dgn_instance_info"][r["_instanceId"]] for r in events],
            "dgn_section_info": [{**r, **FIXED} for r in sections],
            "dgn_result": [pc["dgn_result"][i] for i in sorted({r["_resultId"] for r in sections})],
            "mob_group": [{**pc["mob_group"][g], "_id": group(section, g)} for section, groups in floors.items() for g in sorted(groups)],
            "salvage_group": chests, "trigger_JAPAN": [pc["trigger"][i] for i in sorted({r["_prepareTrigger"] for r in chests})]}


def build(source, art, pc, grids=None):
    """→ ({楼层名: 手游的文本}, 表里要加的行)。source、art：read 读出来的；grids：手游各房间能走的格子。"""
    texts, used = {}, {}
    skins = {i: r["_skin"] for i, r in pc["mob_group"].items()}
    boxes = {i: r["_skin"] for i, r in pc["dgn_break_box"].items()}
    for name, (section, old) in copies(source).items():
        mine = pc_floors.mobs(source[old])
        numbers = {g: group(section, g) for g in mine}
        try:
            texts[name] = pc_floors.convert(source[old], art, {numbers[g]: skins[g] for g in mine}, boxes, numbers, grids)
        except pc_floors.Unsupported as e:
            print("不收 PC 的楼层 %s：%s" % (old, e))
            continue
        used.setdefault(section, set()).update(mine)
    gone = {str(n) for pair in SECTIONS.values() for n in pair} - {name.split("_")[0] for name in texts}
    if gone:
        raise SystemExit("这些楼层一个能用的变体都没有：%s" % sorted(gone))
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
