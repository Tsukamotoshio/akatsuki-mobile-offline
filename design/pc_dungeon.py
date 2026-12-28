"""PC 版独有的探索地（活动副本）移到手游：副本、难度、敌人组的行和楼层。跟着 pc_story.py 一起做。

楼层的转换见 pc_floors.py。手游里还留着这些副本的名字、说明、横幅、敌人角色和奖励物品，缺的是表里的行和楼层文本。
  - 副本号 = EVENT + PC 的号（手游一次性活动的号都在 1000 以上）；实例、难度、结算行沿用 PC 的号。
  - PC 的楼层号、敌人组号和手游的有重复，一律换成按难度编的：楼层号 = 难度 × 10 + 1（普通层）/ 2（头目层），见 SECTIONS，敌人组号见 group。几个难度共用楼层的副本也因此各有一份，等级才能分开配（rules/dungeon_battles.json）。
  - 难度 → 楼层不在任何表里：楼层号和难度号各按顺序一一对上，头目层的敌人组接在普通层后面。初級的号排在最后，是后来加的。
  - 难度行里 PC 和手游写法不同的几列（FIXED）照手游的活动副本填；手游的扫荡没有做，扫荡券数给 0。
  - 一层有几个变体，转不了的不收；一个都不剩就报错。
  - ミラの宝物庫的宝箱要「古ぼけた鍵」：宝箱行（KEYED）和它的条件触发器手游没有，一起移来。
  - 七种セピス探索地和它们的「ドロップUP」（SEPITH）：楼层 70001–70137，每种占 10 个号，依次是中級、上級、究極、初級。
    敌人、掉落、破坏箱都有原版数据：战斗角色 = 敌人组号 + ROLE（模型、属性、HP 档都对得上），打倒掉的是和角色同号的礼盒；
    礼盒两边都有的用手游的数（pc_story.py）；破坏箱的礼盒 16001 起，按属性、难度排，初級在最后。每战几只读不到，自定：普通 3 只，头目 1 只（不算破坏箱，一趟的七曜石落在攻略 wiki 写的 500–2000，UP 1000–4000）。
"""
import glob
import json
import os

from . import pc_event_dungeon as late
from . import pc_floors

FLOOR_KEY, FLOOR_DIR = "data/data_dungeon_floor_txt_pc_%s.unity3d", "data/dungeon/floor/"          # 一个副本一个包
EVENT = 2000
DUNGEONS = {8: {3204: (32007, 32008), 3201: (32001, 32002), 3202: (32003, 32004), 3203: (32005, 32006)},           # {PC 副本号: {难度: PC 的 (普通层, 头目层)}}，难度从低到高：ミラの宝物庫
            9: {3604: (36007, 36008), 3601: (36001, 36002), 3602: (36003, 36004), 3603: (36005, 36006)},           # みっしぃ☆パラダイス
            18: {3651: (36501, 36502), 3652: (36503, 36504), 3653: (36505, 36506)},                                # 覚醒用 / 訓練用 / クラフト育成用：夢のみっしぃパラダイス
            19: {3701: (37001, 37002), 3702: (37003, 37004), 3703: (37005, 37006)},
            20: {3751: (37501, 37502), 3752: (37503, 37504), 3753: (37505, 37506)}}
SEPITH, SEPITH_FLOORS = {1: (2022, 2001, 0), 26: (2050, 2029, 1)}, 70001     # {第一个副本: (初級, 中級, 掉落 UP)}，七种属性接着排
for _event, (_low, _rest, _up) in SEPITH.items():
    for _i in range(7):
        _f = SEPITH_FLOORS + _up * 70 + _i * 10
        DUNGEONS[_event + _i] = {_low + _i: (_f + 6, _f + 7), **{_rest + _i * 3 + t: (_f + t * 2, _f + t * 2 + 1) for t in range(3)}}
DUNGEONS.update(late.DUNGEONS)
INSTANCES = {101: 901}                                                       # PC 的实例号手游占用了的（101 是训练场），换一个
ROLE, ROLE_GROUPS, BOX, BOX_GIFTS, BOXES_EACH = 830000, range(70001, 70535), 7000, 16001, 28
KEYED = {3204: 22001, 3201: 22002, 3202: 22003, 3203: 22004}                 # 难度 → 锚点上刷的宝箱（salvage_group），内容见 rules/dungeon_chests.json
PLACES = {section: pair for sections in DUNGEONS.values() for section, pair in sections.items()}
SECTIONS = {section: tuple(section * 10 + n + (100000 if section in late.OWNER else 0) for n in (1, 2)) for section in PLACES}          # 后期活动的再加 100000，30001 起手游有了
FIXED = {"_secType": 0, "_dgnType": 0, "_campingScenes": "21", "_wipe_out_tickets": [0, 0]}
TABLES = ("event_dungeon", "dgn_instance_info", "dgn_section_info", "dgn_result", "mob_group", "salvage_group", "trigger", "giftbox", "dgn_break_box", "role", "text_jp", "text_zh")
SOURCES = {"text_jp": "text", "text_zh": "text"}
LINEUP = "pc_lineup"                                                         # 只有服务器读的表：{敌人组: 编成}


def group(section, old):
    """这个难度自己的敌人组号。"""
    return section * 100000 + old


def battle(number, design):
    """从 PC 移来的敌人组在战斗里的编成（rules/dungeon_battles.json 的写法，gift：掉和角色同号的礼盒）；没有原版角色的返回 None。"""
    section, old = divmod(number, 100000)
    row = (old in ROLE_GROUPS or section in late.OWNER) and design.row("mob_group", number)
    if not row:                                    # 没有行：楼层包还在，表已经换回不带 PC 内容的
        return None
    if section in late.OWNER:
        return {k: v for k, v in design.row(LINEUP, number).items() if k != "_id"}
    boss = row["_mobClass"] >= 2
    return {"enemies": [[old + ROLE, 1 if boss else 3]], "lv": int(design.row("dgn_section_info", section)["_suggestPower"]) // 130, "gift": True}


def box_gift(box):
    """セピス探索地的破坏箱 → 礼盒；别的返回 None。"""
    up, rest = divmod(box - BOX - 1, 70)
    element, tier = rest // 10, rest % 10 // 2
    return BOX_GIFTS + up * BOXES_EACH + (element * 3 + tier if tier < 3 else 21 + element) if 0 <= up < 2 else None


def crates_of(pc):
    return {i: {**r, "_skin": pc_floors.CRATES.get(r["_skin"], r["_skin"])} for i, r in pc["dgn_break_box"].items()}


def bundles(texts):
    """{资源包: {楼层名: 文本}}"""
    owner = {str(n): FLOOR_KEY % i for i, sections in DUNGEONS.items() for s in sections for n in SECTIONS[s]}
    out = {}
    for name, text in texts.items():
        out.setdefault(owner[name.split("_")[0]], {})[name] = text
    return out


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


def new_rows(pc, floors, mobile, chests=(), boxes=()):
    """{手游表: [PC 的行，换了号]}，列由 pc_story.convert 对齐。floors：做好的楼层里 {难度: {PC 敌人组}}；chests、boxes：楼层上的采掘点和破坏箱。"""
    events = [{**pc["event_dungeon"][i], "_id": EVENT + i} for i in DUNGEONS]
    instances = {r["_instanceId"]: {**pc["dgn_instance_info"][r["_instanceId"]], "_id": INSTANCES.get(r["_instanceId"], r["_instanceId"])} for r in events}
    sections = {s: {**pc["dgn_section_info"][s], **FIXED} for s in PLACES}
    lineups = late.battles(pc, floors)
    fighters = sorted({r for groups in lineups.values() for one in groups.values() for r, _ in one["enemies"]})
    dropped = {r: late.gift(pc, mobile, r - late.ROLE_BASE) for r in fighters}
    texts = []
    for n, (event, own) in enumerate(late.DUNGEONS.items()):
        row = events[list(DUNGEONS).index(event)]
        columns, named, said = late.names(pc, mobile, event, n)
        got = [dropped[r] for s in own for one in lineups.get(s, {}).values() for r, _ in one["enemies"]]
        texts += [*said, (columns["_desc2"], *(late.reward_text(mobile, got) if got else late.QUARTZ_REWARDS))]
        instances[row["_instanceId"]].update(_instNameId=columns["_name"], _describeId=columns["_name"])
        row.update(columns, _passLimit=",".join((row["_passLimit"].split(",") * len(own))[:len(own)]))
        for tier, (s, number) in enumerate(named.items(), 1):
            sections[s].update(_secNameId=number, _secDescribeId=number, _difficulty=2 if event == late.QUARTZ else min(tier, 3))
        if event == late.QUARTZ:
            row.update({c: pc["event_dungeon"][late.QUARTZ_BANNER][c] for c in ("_banner1", "_banner2")})
    for r in events:
        r["_instanceId"] = INSTANCES.get(r["_instanceId"], r["_instanceId"])
    keyed = [pc["salvage_group"][i] for i in KEYED.values()]
    results = [pc["dgn_result"][i] for i in sorted({r["_resultId"] for r in sections.values()})]
    gifts = {int(i) for r in results for i in str(r.get("_giftString") or "").split(",") if i.strip()}
    gifts |= {g + ROLE for groups in floors.values() for g in groups if g in ROLE_GROUPS} | {i for i in map(box_gift, pc["dgn_break_box"]) if i}
    return {"event_dungeon": events, "dgn_instance_info": list(instances.values()), "dgn_section_info": list(sections.values()),
            "dgn_break_box": [r for i, r in sorted(crates_of(pc).items()) if box_gift(i) or i in boxes],
            "dgn_result": results, "giftbox": [pc["giftbox"][i] for i in sorted(gifts)] + list(dropped.values()),
            "mob_group": [{**pc["mob_group"][g], "_id": group(section, g)} for section, groups in floors.items() for g in sorted(groups)],
            "salvage_group": keyed + [pc["salvage_group"][i] for i in sorted(chests)], "trigger_JAPAN": [pc["trigger"][i] for i in sorted({r["_prepareTrigger"] for r in keyed})],
            "role": [{**pc["role"][r - late.ROLE_BASE], "_id": r} for r in [*fighters, *(late.ROLE_BASE + r for r in late.QUARTZ_ROLES)]],
            "text_jp": [{"_id": i, "_text": ja} for i, ja, _ in texts], "text_zh": [{"_id": i, "_text": zh} for i, _, zh in texts],
            LINEUP: [{"_id": group(s, g), **one} for s, groups in lineups.items() for g, one in groups.items()]}


def build(source, art, pc, mobile, grids=None, usable=lambda text: True):
    """→ ({楼层名: 手游的文本}, 表里要加的行)。source、art：read 读出来的；mobile：手游现在的表；grids：手游各房间能走的格子；usable：转好的楼层能不能用（敌人、出口走得到）。"""
    texts, used, chests, crates = {}, {}, set(), set()
    skins = {i: r["_skin"] for i, r in pc["mob_group"].items()}
    boxes = {i: r["_skin"] for i, r in crates_of(pc).items()}
    for name, (section, old) in copies(source).items():
        mine = pc_floors.mobs(source[old])
        numbers = {g: group(section, g) for g in mine}
        try:
            text = pc_floors.convert(source[old], art, {numbers[g]: skins[g] for g in mine}, boxes, numbers, grids)
            if not usable(text):
                raise pc_floors.Unsupported("有走不到的敌人、出口或锚点")
        except pc_floors.Unsupported as e:
            print("不收 PC 的楼层 %s：%s" % (old, e))
            continue
        texts[name] = text
        used.setdefault(section, set()).update(mine)
        chests |= pc_floors.sids(source[old], pc_floors.SALVAGE)
        crates |= pc_floors.sids(source[old], pc_floors.BOX)
    gone = {str(n) for pair in SECTIONS.values() for n in pair} - {name.split("_")[0] for name in texts}
    if gone:
        raise SystemExit("这些楼层一个能用的变体都没有：%s" % sorted(gone))
    return texts, new_rows(pc, used, mobile, chests, crates)


def read(folder, wanted):
    """PC 版的 AssetBundles 目录 → (楼层 json, 房间的美术文件)，只读 wanted 楼层和它们用到的房间。"""
    import UnityPy

    def texts(kind, name):
        out = {}
        for path in glob.glob(os.path.join(folder, "data", "data_dungeon_%s_json_%s.unity3d" % (kind, name))):
            out.update((o.peek_name(), o.read().m_Script) for o in UnityPy.load(path).objects if o.type.name == "TextAsset")
        return out
    floors = {name: pc_floors.familiar(text) for floor in wanted for name, text in texts("floor", "%d_*" % floor).items()}
    rooms = sorted(set().union(*map(pc_floors.models, floors.values())))
    return floors, {room: json.loads(text) for room in rooms for text in texts("art", room + "_art").values()}
