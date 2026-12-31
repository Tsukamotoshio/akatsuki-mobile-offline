"""PC 版后期的活动剧情移到手游的活动面板：季节剧情 6 期（48001–48088）、「ナハトの奮闘記」Vol.11–28 和 EX.1–2（43981–44177），由 pc_story.py 一起生成。

手游的活动剧情写成 training_event 的剧情关：_type 0，_action 填剧情号，不用任务和触发器；首通奖励是 _clearGift。所以只取 PC 任务的名称、剧情、奖励礼盒和档期。
两边各自往后加活动，剧情号和礼盒号撞了（同号、内容不同），搬过来的换成新编号；台词、角色、背景、曲子的编号没有撞，直接补进手游的表。
- 一期一章，章号是这一期第一个任务号，关卡号是任务号。只在日期窗里开的由管理页开放，和手游原有的历史活动一样；
  After/Future 不带日期窗，主线最终话（932）完成后一直开着（2026-10-18 用户定）。
- 全话通关、全部挑战的奖励做成宝箱关。
- 战斗关（ハロウィン、ナハトの奮闘記）的敌人编组在客户端和 wiki 里都没有，自定的编组、等级、战力在 rules/stage_battles.json 里（source 是 own，组号 = GROUP_BASE + 任务号）；AP、经验照手游自己的奮闘記（普通关）和万圣节活动（高难度关）。
- 2017 年的「シャーリィのお願い事」「第１回《ハロウィンフェス》」手游有剧情没有关卡，补关卡：一段剧情一关，做完最后一段给原来的任务奖励。
- 分队经验没有搬：手游的剧情关不发经验。
"""
import csv
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
BATTLES = os.path.join(os.path.dirname(HERE), "rules", "stage_battles.json")
MANUAL = os.path.join(os.path.dirname(HERE), "translations")
# 每期第一个任务号: (章名的文本号, 日文, 繁中)。章名在 PC 的表里只有 After/Future 有，其余照官方更新公告；没有写的用剧情自己的名称。
NAMES = {48001: (98800, "ハロウィンイベント", "萬聖節活動"), 48031: (98801, "Bracer's Kitchen！", "Bracer's Kitchen！"), 48051: (98802, "Bride or…?", "Bride or…?"),
         48061: (98803, "Blue Air", "Blue Air"), 48071: (98804, "Bye Bye Missing", "Bye Bye Missing"), 48081: (99100, "After/Future", "After/Future")}
STARTS, LONGEST = (*range(43981, 44172, 10), *NAMES), 30                   # 一期占的任务号：到下一期为止，最多 30 个
ALWAYS, ALWAYS_AFTER, ALWAYS_TRIGGER = 48081, 932, 300321                  # 一直开着的一期、之前要完成的任务、检查它的触发器
STORY_BASE, GIFT_BASE = 200000, 300000000                                  # 剧情、礼盒的新编号 = 这个数 + PC 的编号
GROUP_BASE = DESC_BASE = 300000000                                         # 战斗关的敌人组、说明的文本号 = 这个数 + 任务号
ROLES = {300350005: (350005, 63601)}                                       # 手游没有的敌人 {新角色号: (照哪一行, 换成哪个模型)}：ハロウィン・リーヴ
GROUP = {"_skin": "nm001_05", "_actionId": 5, "_cameraIn": 1, "_combatState": 4, "_bodySize": 1, "_plusCpPlayer": 20, "_plusCpEnemy": 20}
HARD = 70000                                                               # 推荐战力到这个数的是高难度关
OLD = {5004: STORY_BASE, 5015: 0, 5016: 0}                                  # 剧情还在手游里的 PC 任务；关卡号 = 任务号 × 100 + 第几段
# 5004 的剧情播完要发的触发器手游没有，客户端会卡住，所以也搬一份不发触发器的。它的任务行没有期限，档期照官方公告：2017-03-29 实装的限时活动。
WINDOWS = {5004: {"_dateStart": "201703290600", "_dateEnd": "201704260600"}}
EPISODE, EPISODES = 98810, 10                                              # 「第N話」的文本号从这里 + N
TITLES = {"第1話「ハロウィンイベント開催！」": "第1話「萬聖節活動開始！」", "第2話「ジオフロントの怪」": "第2話「地下空間的怪事」", "第3話「東通りの不死者」": "第3話「東街的不死者」",
          "第4話「暗黒の微笑み」": "第4話「黑暗的微笑」", "第5話「旧市街Ｗａｒ」": "第5話「舊市街Ｗａｒ」", "第6話「この街を愛する者たち」": "第6話「深愛這座城市的人們」",
          "エピローグ": "尾聲", "おまけエピソード": "附贈篇", "全話のクリア報酬": "全話通關報酬", "全挑戦クリア": "全部挑戰通關",
          "全挑戦のクリア報酬": "全部挑戰通關報酬", "EXステージ": "EX關卡"}
WORDS = {"ナハトの奮闘記": "納哈特的奮鬥記", "小悪党": "小惡黨", "悪の女帝": "惡之女帝", "大幹部（裏切り者）": "大幹部（叛徒）"}
HEROES = {"クローゼ": "克蘿賽", "アラン・リシャール": "亞蘭·理查"}                  # 台词的说话人里没有这样写的
BOOK, BOOK_NAME, AFTER_201, EVERY_DAY = 3, 19004, 120200, "1,2,3,4,5,6,7"   # 手游原有的剧情活动都这样填：活动书、201 完成后才开


def title(ja, names):
    """任务名的繁中；names 是人名 {日文: 繁中}，用在「(1/5) ロイド編」。"""
    if ja in TITLES:
        return TITLES[ja]
    if whose := re.fullmatch(r"(\(\d/\d\) ?)(.+)編", ja):
        return whose[1] + {**names, **HEROES}[whose[2]] + "篇"
    for word, zh in WORDS.items():
        ja = ja.replace(word, zh)
    return ja


def battles():
    """{任务号: 敌人编组}"""
    with open(BATTLES, encoding="utf-8") as f:
        return {int(g) - GROUP_BASE: one for g, one in json.load(f)["groups"].items() if one["source"] == "own"}


def played_in(pc):
    """{任务号: [剧情号]}"""
    out = {}
    for t in pc["trigger"].values():
        if t["_aAvgEnabled"]:
            for q in {t["_cQuestId"], t["_aQuestId"]} - {0}:
                out.setdefault(q, set()).add(t["_aAvgId"])
    return {q: sorted(found) for q, found in out.items()}


def events(pc):
    """{第一个任务号: [(任务号, 剧情号)]}，剧情号 0 = 战斗关或者奖励。"""
    played = {q: found[0] for q, found in played_in(pc).items()}
    out = {}
    for first in STARTS:
        end = min([s for s in STARTS if s > first] + [first + LONGEST])
        out[first] = [(q, played.get(q, 0)) for q in range(first, end) if q in pc["quest"]]
    return out


def chained(pc, quest):
    """要先做完前面的任务才能接。"""
    trigger = pc["trigger"].get(pc["quest"][quest]["_triggerOnQualify"]) or {}
    return bool(trigger.get("_cQuestEnabled") and trigger["_cQuestId"])


def named(mobile, role):
    """敌人的 (模型名, 名字的文本号)"""
    info = mobile["role_model_info"][ROLES[role][1] if role in ROLES else mobile["role"][role]["_modelInfo"]]
    return info["_battleModel"].split("/")[0], info["_name"]


def copies(pc):
    """要搬的剧情 {PC 的编号: 新编号}。"""
    found = {avg for quests in events(pc).values() for _, avg in quests if avg} | {avg for q, base in OLD.items() if base for avg in played_in(pc)[q]}
    return {avg: STORY_BASE + avg for avg in sorted(found)}


def translations():
    """(台词 {编号: 繁中}, 人名 {日文: 繁中})。台词的译文表可以没有，那时是空的。"""
    path, texts = os.path.join(MANUAL, "text_tc_manual.csv"), {}
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig", newline="") as f:
            texts = {int(r["id"]): r["zh"] for r in csv.DictReader(f) if r["zh"]}
    with open(os.path.join(MANUAL, "avg_role_manual.csv"), encoding="utf-8-sig", newline="") as f:
        return texts, {r["ja"]: r["zh"] for r in csv.DictReader(f)}


def gift(pc, quest):
    trigger = pc["trigger"][pc["quest"][quest]["_triggerOnReward"]]
    return trigger["_aGiftboxId"] if trigger["_aGiftboxEnabled"] else 0


def stage(number, chapter, name, sort, avg, before, trigger, **more):
    """关卡行里要填的列（其余是 0）。avg 0 = 宝箱关。"""
    return {"_id": number, "_book": BOOK, "_bookStr": BOOK_NAME, "_chapter": chapter, "_chapterStr": name, "_sort": sort, "_type": 0 if avg else 2, "_grade": 0 if avg else 2,
            "_action": avg, "_dailyTimes": -1, "_cStage": before, "_cTrigger": 0 if before else trigger, "_weekday": EVERY_DAY, "_dateTimeZone": 9, "_clearGift": 0, **more}


def fight(quest, line, mobile):
    """战斗关和剧情关不同的列。"""
    enemies = line["enemies"]
    icons = {r["_sprite"]: i for i, r in sorted(mobile["sprite"].items(), reverse=True) if r["_atlas"].startswith("item/atlas_icon_")}
    models = [named(mobile, r)[0] for r, _ in enemies]
    icon = next((icons[m] for m in models if m in icons), 0) or next((icons[k] for k in sorted(icons) if k.split("_")[0] == models[0].split("_")[0]), 0)    # 没有这个颜色的用同一种怪的
    if not icon:
        raise SystemExit("没有图标：%s（%d）" % (models, quest))
    hard = line["score"] >= HARD
    return {"_type": 1, "_grade": 2 if hard else 0, "_action": GROUP_BASE + quest, "_icon": icon, "_attribute": mobile["role"][ROLES.get(enemies[0][0], enemies[0])[0]]["_element"],
            "_battleScore": line["score"], "_ap": 20 if hard else 5, "_rewardExp": 200 if hard else 50, "_newDesc": DESC_BASE + quest}


def hero(mobile, role):
    return named(mobile, role)[0][0] in "os"                                # 剧情人物的模型，杂兵是 n、u 开头


def foes(line, mobile, texts, zh):
    """关卡说明里的敌人，写法照手游的活动关。"""
    def names(some):
        return "、".join(texts[named(mobile, r)[1]]["_text"] + ("×%d" % n if n > 1 else "") for r, n in some)
    boss, rest = ([e for e in line["enemies"] if hero(mobile, e[0]) == want] for want in (True, False))
    return "\n".join(head + names(some) for head, some in (("BOSS：", boss), (("協力者：" if boss else "敵人：") if zh else ("協力者：" if boss else "敵："), rest)) if some)


def window(row):
    return {"_dateStart": row["_dateStart"], "_dateEnd": row["_dateEnd"]} if row["_expirable"] else {}


def reward(pc, quest):
    return GIFT_BASE + g if (g := gift(pc, quest)) else 0


def stages(pc, mobile, lines):
    out = []
    for q in OLD:
        row, parts = pc["quest"][q], played_in(pc)[q]
        for n, avg in enumerate(parts, 1):
            out.append(stage(q * 100 + n, q, row["_name"], n, OLD[q] + avg, q * 100 + n - 1 if n > 1 else 0, AFTER_201, _newName=EPISODE + n,
                             _clearGift=reward(pc, q) if n == len(parts) else 0, **WINDOWS.get(q, window(row))))
    for first, quests in events(pc).items():
        chapter = NAMES[first][0] if first in NAMES else next(pc["quest"][q]["_name"] for q, avg in quests if avg)
        before = 0
        for n, (q, avg) in enumerate(quests, 1):
            row, before = pc["quest"][q], before if chained(pc, q) else 0
            more = fight(q, lines[q], mobile) if q in lines else {}
            out.append(stage(q, first, chapter, n, STORY_BASE + avg if avg else 0, before,
                             ALWAYS_TRIGGER if first == ALWAYS else AFTER_201, _newName=row["_name"], **{"_clearGift": reward(pc, q), **more, **({} if first == ALWAYS else window(row))}))
            before = q
    return out


def new_rows(pc, mobile, story, words=None):
    """{手游表: [要加的行]}，列照 PC 的或者只写不是 0 的。story = {新剧情号: 剧情}，words = (台词 {编号: 繁中}, 人名 {日文: 繁中})。"""
    texts, names = words or translations()
    known = {r["_roleName"]: mobile["avg_role_zh"][i]["_roleName"] for i, r in mobile["avg_role_jp"].items()
             if i in mobile["avg_role_zh"] and not re.search("[\ue000-\uf8ff]", mobile["avg_role_zh"][i]["_roleName"])}       # 有的行是私用区的乱码
    lines = battles()
    rows = {"training_event_JAPAN": stages(pc, mobile, lines)}
    empty = [r["_id"] for r in rows["training_event_JAPAN"] if r["_type"] == 2 and not r["_clearGift"]]
    if empty:
        raise SystemExit("没有编组也没有奖励的关：%s" % empty)
    rows["mob_group"] = [{**GROUP, "_id": GROUP_BASE + q, "_mobClass": 2 if any(hero(mobile, r) for r, _ in line["enemies"]) else 1} for q, line in lines.items()]
    rows["role"] = [{**mobile["role"][source], "_id": new, "_modelInfo": model} for new, (source, model) in ROLES.items()]
    rows["trigger_JAPAN"] = [{"_id": ALWAYS_TRIGGER, "_cQuestEnabled": 1, "_cQuestId": ALWAYS_AFTER, "_cQuestCtype": 1, "_cQuestStatus": 4}]
    rows["giftbox"] = [{**pc["giftbox"][g - GIFT_BASE], "_id": g} for g in sorted({r["_clearGift"] for r in rows["training_event_JAPAN"]} - {0})]
    frames = [f for d in story.values() for f in d["dialogueFrames"]]

    ours = {i: (ja, zh) for i, ja, zh in NAMES.values()}
    ours.update((EPISODE + n, ("第%d話" % n,) * 2) for n in range(1, EPISODES + 1))
    for r in rows["training_event_JAPAN"]:
        if r["_newName"] in ours:
            continue
        ja = pc["text"][r["_newName"]]["_text"]
        ours[r["_newName"]] = (ja, title(ja, {**known, **names}))
    ours.update((DESC_BASE + q, (foes(line, mobile, mobile["text"], False), foes(line, mobile, mobile["text_zh"], True))) for q, line in lines.items())
    for i in sorted({f["strID"] for f in frames} - {0} - set(mobile["text"])):
        ours[i] = (pc["text"][i]["_text"], texts.get(i) or pc["text"][i]["_text"])          # 没有译文的留日文
    rows["text_jp"] = [{"_id": i, "_text": ja} for i, (ja, _) in sorted(ours.items())]
    rows["text_zh"] = [{"_id": i, "_text": zh} for i, (_, zh) in sorted(ours.items())]

    used = {f["character"][k] for f in frames for k in ("charID", "speaker", "displayName")} - {0} - set(mobile["avg_role_jp"])
    rows["avg_role_jp"] = [pc["avg_role"][i] for i in sorted(used)]
    rows["avg_role_zh"] = [{**r, "_roleName": names.get(r["_roleName"]) or known.get(r["_roleName"])} for r in rows["avg_role_jp"]]
    lost = [(t, r["_id"]) for t in ("text_zh", "avg_role_zh") for r in rows[t] if not r.get("_text", r.get("_roleName"))]
    if lost:
        raise SystemExit("没有译文：%s" % lost[:20])
    return rows
