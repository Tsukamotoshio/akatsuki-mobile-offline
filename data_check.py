"""用真实的手游表把新服务器的规则全表跑一遍，查单元测试（只用假表）覆盖不到的数据问题。

单元测试保证规则写对了；这里保证每个角色、每件装备、每块石英在真实数据上都算得出来、算出来的在合理范围里。
要读导出的游戏数据（tools/jp_mobile/data/design），所以不进 CI，本机改了相关规则后手动跑一次。

  角色（玩家角色，稀有度 > 0）：RoleData 拼得出来；等级在等级组内；默认装备在 equipment 表；导力器槽等级不超上限；
    默认石英是存在的物品；能装上的默认石英符合插槽规则。
  装备物品（武器 / 防具 / 靴 / 饰品）：_param1 在 equipment 表；补出来的回数等于表里的初始回数；
    列出 (类别, 稀有度, 初始回数) 的分布，和 wiki 对（白 −1、绿 3、蓝紫 2、橙 1、饰品 −1）。
  导力器：每个槽的开槽、强化费用行在 cost 表；连线引用的槽号在 1 – 6。
  石英：升级的下一级是存在的石英物品、费用行在 cost 表。
  活动副本：会出现在列表里的副本（按星期轮换的、可选的一次性活动）都配了难度（services/event_dungeon.SECTIONS），
    难度个数等于 _passLimit 的个数（客户端按下标同时取两边，少了越界），配的 section 在 dgn_section_info 里，
    会列出的副本每个难度都有楼层（data/dungeon_floors.json）。
  地城战斗：rules/dungeon_battles.json 配的敌人组在 mob_group 里、敌人是 role 表里的敌方角色；
    楼层上每个敌人组都配得出敌人（配了编成，或者 dungeon_floors.json 有占位角色）；每层都有出生点坐标（重连用）。
  地城宝箱：rules/dungeon_chests.json 各档（和破坏箱）的奖励组在对应的表里；楼层上的每个宝箱都配了内容或分得出档；
    普通层的锚点都刷得出宝箱、分得出档，锚点配的宝箱号存在。
  地城结算：rules/dungeon_result.json 的档位字母合法、门槛从高到低在 0–1 之间，首次 S 的货币种类是整数；
    会列出的副本的结算行（_resultId）有翻牌礼盒的，礼盒都在 giftbox 表里。

用法：python tools/jp_mobile/data_check.py      有问题时列出（每类给一个例子）并以 1 退出
"""
import collections
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from server.data import Design                                   # noqa: E402
from server.services import dungeon as DG                        # noqa: E402
from server.services import dungeon_battle as DB                 # noqa: E402
from server.services import dungeon_loot as DL                   # noqa: E402
from server.services import dungeon_result as DR                 # noqa: E402
from server.services.rewards import Rewards                      # noqa: E402
from server.services import event_dungeon as ED                  # noqa: E402
from server.services import schedule                             # noqa: E402
from server.services.battle import state as S                    # noqa: E402
from server.services.equipment import Wear                       # noqa: E402
from server.services.orbment import Orbments                     # noqa: E402
from server.services.role_data import RoleData                   # noqa: E402

problems, examples = collections.Counter(), {}


def problem(kind, example):
    problems[kind] += 1
    examples.setdefault(kind, example)


def check_roles(d, rng):
    builder, orbs = RoleData(d), Orbments(d)
    items, equipment, levels = d.table("item"), d.table("equipment"), d.table("level")
    players = {rid: row for rid, row in d.table("role").items() if row["_rarity"] > 0}
    for rid, row in players.items():
        uid = "role-local-%d" % rid
        state = {"roles_owned": [rid], "role_lv": {uid: {"lv": rng.randint(0, 200)}},
                 "orbments": {uid: {"ranks": {str(s): rng.randint(0, 9) for s in range(1, 7)}}}}
        try:
            data = builder.build(state, rid, uid)
        except Exception as e:                       # 拼不出来本身就是要报的问题
            problem("角色数据拼不出来", (rid, repr(e)))
            continue
        group = levels.get(row["_levelGroup"])
        if not group:
            problem("玩家角色没有等级组", rid)
        elif not group["_lvMin"] <= data["level"] <= group["_lvMax"]:
            problem("等级越界", rid)
        for e in data["equipment"][:2]:
            if e and e not in equipment:
                problem("默认装备不在 equipment 表", (rid, e))
        orb = orbs.of_role(rid)
        if not orb:
            problem("玩家角色没有导力器", rid)
            continue
        for s in range(1, 7):
            if data["orbment"][s] > orbs.max_rank(orb, s):
                problem("导力器槽等级超上限", (rid, s))
        ranks = orbs.ranks(orb, {})
        for s, iid in enumerate(data["quartz"]):
            if iid and iid not in items:
                problem("默认石英不是物品", (rid, iid))
            elif iid and s and ranks[s] > 0 and not orbs.can_insert(orb, ranks, {}, s, orbs.quartz(iid)):
                problem("默认石英不符合插槽规则", (rid, s, iid))
    return len(players)


def check_equipment(d):
    wear, equipment = Wear(d), d.table("equipment")
    spread = collections.Counter()
    gear = [(iid, it) for iid, it in d.table("item").items() if it["_class"] in Wear.TYPE_CLASS.values()]
    for iid, it in gear:
        if it["_param1"] not in equipment:
            problem("装备物品的 _param1 不在 equipment 表", iid)
        if wear.attrs(iid, {})["enhancement"]["equipped_times"] != wear.initial_times(iid):
            problem("补出来的装備回数不对", iid)
        spread[(it["_class"], it["_rarity"], wear.initial_times(iid))] += 1
    return len(gear), spread


def check_orbments(d):
    cost, orbs = d.table("cost"), Orbments(d)
    for oid, orb in d.table("orbment").items():
        for s in range(1, 7):
            if orb["_slotCostsOnUnlock"][s - 1] and orb["_slotCostsOnUnlock"][s - 1] not in cost:
                problem("开槽费用行不在 cost 表", (oid, s))
            for c in str(orb["_slotCostsOnUpgrade"][s - 1]).split(","):
                if c.strip() and int(c) not in cost:
                    problem("强化槽费用行不在 cost 表", (oid, s, c))
        for line in orb["_links"]:
            if line and not all(0 <= int(x) <= 6 for x in line.split(",")):
                problem("连线里的槽号越界", (oid, line))
    quartz_items = [iid for iid, it in d.table("item").items() if it["_class"] in (6, 7)]
    for iid in quartz_items:
        q = orbs.quartz(iid)
        if not q:
            problem("石英物品没有石英行", iid)
        elif q["_rankOnUpgrade"] and (not orbs.quartz(q["_rankOnUpgrade"]) or q["_costOnUpgrade"] not in cost):
            problem("石英升级的下一级或费用不对", iid)
    return len(d.table("orbment")), len(quartz_items)


def check_event_dungeons(d):
    by_instance = {row["_instanceId"]: row["_id"] for row in d.table("event_dungeon").values()}
    floors = DG.floors()
    listed = set(schedule.weekly_dungeons(d)) | {row["_id"] for row, _ in ED.candidates(d)}
    shown = (set(schedule.weekly_dungeons(d)) | {row["_id"] for row, _ in ED.candidates(d)} | set(schedule.config()["event_dungeon"]) & set(d.table("event_dungeon"))        # 开着但表里没有的（没装 PC 的内容）服务器会忽略
             | {by_instance.get(inst, -inst) for inst in ED.SECTIONS if inst in by_instance or inst not in ED.PORTED})                # 配了难度的也查（教学用的ジオフロント）
    for eid in sorted(shown):
        row = d.row("event_dungeon", eid)
        secs = ED.SECTIONS.get(row["_instanceId"]) if row else None
        if not secs:
            problem("会列出的活动副本没有配难度", eid)
        elif len(secs) != len(ED.limits(row)):
            problem("活动副本的难度个数和 _passLimit 个数不同", eid)
        elif any(d.row("dgn_section_info", s) is None for s in secs):
            problem("活动副本配的 section 不存在", eid)
        elif row["_id"] in listed and any(str(s) not in floors["sections"] for s in secs):
            problem("会列出的活动副本没有楼层（data/dungeon_floors.json：python tools/jp_mobile/design/dungeon_floors.py --obb <手游 OBB>）", eid)
    return len(shown)


def check_dungeon_battles(d):
    floors, configured = DG.floors(), DB.rules()
    for group, entry in configured.items():
        if int(group) // 100000 and d.row("dgn_section_info", int(group) // 100000) is None:
            continue                                                               # 从 PC 版移来的，没装
        if d.row("mob_group", int(group)) is None:
            problem("地城战斗配的敌人组不在 mob_group 里", group)
        few, *many = entry.get("count") or (1, 1)
        if len(many) != 1 or not 0 <= few <= many[0]:
            problem("地城战斗掉落的 count 要写 [最少, 最多]", (group, entry["count"]))
        for item in entry.get("drops") or ():
            if d.row("item", item) is None:
                problem("地城战斗的掉落不在 item 表里", (group, item))
        for role, _ in entry["enemies"]:
            row = d.row("role", int(role))
            if row is None or row["_faction"] != 1:
                problem("地城战斗配的敌人不是 role 表里的敌方角色", (group, role))
    for name, floor in floors["floors"].items():
        if len(floor.get("born_at") or ()) != 2:
            problem("楼层没有出生点坐标，断线重连进不去（重新跑 design/dungeon_floors.py）", name)
    groups = {it[2] for floor in floors["floors"].values() for it in floor["interacts"] if it[1] == DG.MOB}
    for group in sorted(groups):
        if DB.spec(d, group, 0, configured, floors.get("groups") or {}, DG.BATTLE_SCENE) is None:
            problem("楼层上的敌人组配不出战斗里的敌人", group)
    for entry in (floors.get("groups") or {}).values():
        if isinstance(entry, dict) and (lost := [r for r, _ in entry["enemies"] if d.row("giftbox", r) is None]):
            problem("地城敌人掉的礼盒不在 giftbox 表里", lost)
    return len(groups)


def check_stage_battles(d):
    groups = DB.rules(DB.STAGES)
    for group, entry in groups.items():
        rows = [d.row("role", int(role)) for role, _ in entry["enemies"]]
        if None in rows:
            problem("关卡战斗配的敌人不在 role 表里", group)
        elif all(S.PILLAR in row["_addSkills"] for row in rows):
            problem("关卡战斗只配了打不动的石柱", group)
    return len(groups)


def check_dungeon_chests(d):
    configured, floors = DL.rules(), DG.floors()
    for name, floor in floors["floors"].items():
        if lost := {it[2] for it in floor["interacts"] if it[1] == 6 and d.row("dgn_break_box", it[2]) is None}:
            problem("破坏箱不在 dgn_break_box 表里，客户端不会显示", (name, sorted(lost)))
    for box, gift in (floors.get("boxes") or {}).items():
        if d.row("giftbox", gift) is None:
            problem("破坏箱的礼盒不在 giftbox 表里", (box, gift))
    if d.row("giftbox", configured.get("bc_giftbox")) is None:
        problem("宝箱配置的 bc_giftbox 不在 giftbox 表里", configured.get("bc_giftbox"))
    for name, groups in [*(configured.get("pools") or {}).items(), ("break_box", [configured.get("break_box") or {}])]:
        for group in groups:
            if group.get("table") not in DL.FORCE or len(group.get("by_difficulty") or ()) != 3:
                problem("宝箱奖励组的写法不对（table 是 giftbox / itemdrop，by_difficulty 要 3 个）", (name, group))
                continue
            for gid in group["by_difficulty"]:
                if d.row(group["table"], gid) is None:
                    problem("宝箱奖励组不在表里", (name, group["table"], gid))
    for salvage, entry in (configured.get("salvage") or {}).items():
        if any(n == [] for one in entry.get("pick") or [entry] for n in (one.get("currency") or {}).values()):
            problem("宝箱的货币写了一组数，但是空的", salvage)
        if lost := [i for one in entry.get("pick") or [entry] if "one" in one for i in one["one"] or [None] if d.row("item", i) is None]:
            problem("宝箱里抽的物品不在 item 表里", (salvage, lost))
    absent = {sec for instance in ED.PORTED for sec in ED.SECTIONS.get(instance, ()) if d.row("dgn_section_info", sec) is None}         # 从 PC 版移来的，没装
    for sec, entry in (configured.get("anchors") or {}).items():
        if entry.get("count") == 0 or int(sec) in absent:
            continue
        if d.row("salvage_group", int(entry["salvage"])) is None:
            problem("锚点配的宝箱不在 salvage_group 里", (sec, entry))
        if "count" in entry and int(entry["count"]) < 1:
            problem("锚点配的 count 要 ≥ 0（不写 = 每个锚点都刷）", (sec, entry))
    for sec, items in (configured.get("start") or {}).items():
        if any(d.row("item", int(i)) is None for i in items):
            problem("进副本时给的物品不在 item 表里", (sec, items))
    import random
    for sec, chain in floors["sections"].items():
        for floor in chain["pool"]:
            run = {"section": int(sec), "floors": [floor, chain["boss"]], "floor": 0}
            anchors = [it for it in floors["floors"][floor]["interacts"] if it[1] == 7]
            got = DL.anchor_chests(d, configured, floors, run, random.Random(0))
            entry = (configured.get("anchors") or {}).get(str(sec))
            if entry and entry.get("count") != 0 and not got:
                problem("配了锚点宝箱的副本，普通层上没有锚点", (sec, floor))
            if not entry and int(sec) < configured["anchors_empty_from"] and len(got) != len(anchors):
                problem("普通层有锚点刷不出宝箱（模型找不到 salvage_group）", (sec, floor, sorted({it[3] for it in anchors})))
            for it in got:
                listed = str(it[2]) in (configured.get("salvage") or {})
                if not listed and DL.tier(configured, d.row("salvage_group", it[2]) or {}) not in (configured.get("pools") or {}):
                    problem("锚点宝箱分不出档", (sec, it))
    chests = {(name, it[0], it[2]) for name, floor in floors["floors"].items() for it in floor["interacts"] if it[1] == DG.SALVAGE}
    for name, uid, sid in sorted(chests):
        listed = "%s/%s" % (name, uid) in (configured.get("chests") or {}) or str(sid) in (configured.get("salvage") or {})
        if not listed and DL.tier(configured, d.row("salvage_group", sid) or {}) not in (configured.get("pools") or {}):
            problem("宝箱没配内容也分不出档", (name, uid, sid))
    return len(chests)


def check_dungeon_result(d):
    configured = DR.rules()
    needs = [need for _, need in configured["rank"]]
    if [letter for letter, _ in configured["rank"]] != sorted({letter for letter, _ in configured["rank"]}, key=DR.ORDER.index)             or any(letter not in DR.ORDER[1:4] for letter, _ in configured["rank"]) or needs != sorted(needs, reverse=True)             or any(not 0 < need < 1 for need in needs):
        problem("结算评价的档位不对", configured["rank"])
    if configured["below"] not in DR.ORDER[1:4] or configured["ko_cap"] not in DR.ORDER[:4]:
        problem("结算评价的保底不是 A–C，或战斗不能上限不是 S–C", (configured["below"], configured["ko_cap"]))
    for t in (configured.get("first_s") or {}).get("currency") or {}:
        if not str(t).isdigit():
            problem("首次 S 的货币种类不是整数", t)
    for section, items in (configured.get("clear") or {}).items():
        for item, (lo, hi) in (pair for one in (items if isinstance(items, list) else [items]) for pair in one.items()):
            if d.row("item", int(item)) is None or not 0 < lo <= hi:
                problem("通关给的物品不在 item 表里，或者数量不对", (section, item))
    gifts = 0
    rewards = Rewards(d.table("giftbox"), d.table("itemdrop"))
    for row in d.table("dgn_section_info").values():
        for gid in DR.gift_ids(d.row("dgn_result", row.get("_resultId") or 0)):
            gifts += 1
            got = rewards.resolve(gid, force=1)
            if not got:
                problem("结算翻牌礼盒不在 giftbox 表或是空的", (row["_id"], gid))
            elif got["items"] or got["roles"]:
                problem("结算翻牌礼盒有物品或角色（只做了货币）", (row["_id"], gid))
    return gifts


def main():
    d = Design()
    check_dungeon_result(d)
    dungeons = check_event_dungeons(d)
    battles = check_dungeon_battles(d)
    stages = check_stage_battles(d)
    chests = check_dungeon_chests(d)
    roles = check_roles(d, random.Random(1))
    gear, spread = check_equipment(d)
    orbs, quartz = check_orbments(d)
    print("玩家角色 %d、装备物品 %d、导力器 %d、石英 %d、活动副本 %d、地城敌人组 %d、关卡敌人组 %d、宝箱 %d" % (roles, gear, orbs, quartz, dungeons, battles, stages, chests))
    print("装備回数分布（物品类别, 稀有度, 初始回数）：")
    for key, n in sorted(spread.items()):
        print("  %s × %d" % (key, n))
    for kind, n in problems.most_common():
        print("问题：%s × %d，例：%s" % (kind, n, examples[kind]))
    print("没有问题" if not problems else "共 %d 类问题" % len(problems))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
