"""PC 版后期的活动剧情移到手游的活动面板：季节剧情 6 期（48001–48088）、「ナハトの奮闘記」Vol.11–28 和 EX.1–2（43981–44177），由 pc_story.py 一起生成。

手游的活动剧情写成 training_event 的剧情关：_type 0，_action 填剧情号，不用任务和触发器；首通奖励是 _clearGift。所以只取 PC 任务的名称、剧情、奖励礼盒和档期。
两边各自往后加活动，剧情号和礼盒号撞了（同号、内容不同），搬过来的换成新编号；台词、角色、背景、曲子的编号没有撞，直接补进手游的表。
- 一期一章，章号是这一期第一个任务号，关卡号是任务号。只在日期窗里开的由管理页开放，和手游原有的历史活动一样；
  After/Future 不带日期窗，主线最终话（932）完成后一直开着（2026-10-18 用户定）。
- 全话通关的奖励做成宝箱关。有战斗关的活动（ハロウィン、ナハトの奮闘記）敌人编组在客户端和 wiki 里都没有，战斗关不做，打完全部挑战才给的奖励也不给。
- 2017 年的「シャーリィのお願い事」「第１回《ハロウィンフェス》」手游有剧情没有关卡，补关卡：一段剧情一关，做完最后一段给原来的任务奖励。
- 分队经验没有搬：手游的剧情关不发经验。
"""
import csv
import os

HERE = os.path.dirname(os.path.abspath(__file__))
MANUAL = os.path.join(os.path.dirname(os.path.dirname(HERE)), "loc_tc", "manual")
# 每期第一个任务号: (章名的文本号, 日文, 繁中)。章名在 PC 的表里只有 After/Future 有，其余照官方更新公告；没有写的用剧情自己的名称。
NAMES = {48001: (98800, "ハロウィンイベント", "萬聖節活動"), 48031: (98801, "Bracer's Kitchen！", "Bracer's Kitchen！"), 48051: (98802, "Bride or…?", "Bride or…?"),
         48061: (98803, "Blue Air", "Blue Air"), 48071: (98804, "Bye Bye Missing", "Bye Bye Missing"), 48081: (99100, "After/Future", "After/Future")}
STARTS, LONGEST = (*range(43981, 44172, 10), *NAMES), 30                   # 一期占的任务号：到下一期为止，最多 30 个
ALWAYS, ALWAYS_AFTER, ALWAYS_TRIGGER = 48081, 932, 300321                  # 一直开着的一期、之前要完成的任务、检查它的触发器
STORY_BASE, GIFT_BASE = 200000, 300000000                                  # 剧情、礼盒的新编号 = 这个数 + PC 的编号
OLD = {5004: STORY_BASE, 5015: 0, 5016: 0}                                  # 剧情还在手游里的 PC 任务；关卡号 = 任务号 × 100 + 第几段
# 5004 的剧情播完要发的触发器手游没有，客户端会卡住，所以也搬一份不发触发器的。它的任务行没有期限，档期照官方公告：2017-03-29 实装的限时活动。
WINDOWS = {5004: {"_dateStart": "201703290600", "_dateEnd": "201704260600"}}
EPISODE, EPISODES = 98810, 10                                              # 「第N話」的文本号从这里 + N
TITLES = {"第1話「ハロウィンイベント開催！」": "第1話「萬聖節活動開始！」", "第2話「ジオフロントの怪」": "第2話「地下空間的怪事」", "第3話「東通りの不死者」": "第3話「東街的不死者」",
          "第4話「暗黒の微笑み」": "第4話「黑暗的微笑」", "第5話「旧市街Ｗａｒ」": "第5話「舊市街Ｗａｒ」", "第6話「この街を愛する者たち」": "第6話「深愛這座城市的人們」",
          "エピローグ": "尾聲", "おまけエピソード": "附贈篇", "全話のクリア報酬": "全話通關報酬", "全挑戦クリア": "全部挑戰通關"}
BOOK, BOOK_NAME, AFTER_201, EVERY_DAY = 3, 19004, 120200, "1,2,3,4,5,6,7"   # 手游原有的剧情活动都这样填：活动书、201 完成后才开


def title(ja):
    return TITLES.get(ja) or ja.replace("ナハトの奮闘記", "納哈特的奮鬥記")


def played_in(pc):
    """{任务号: [剧情号]}"""
    out = {}
    for t in pc["trigger"].values():
        if t["_aAvgEnabled"]:
            for q in {t["_cQuestId"], t["_aQuestId"]} - {0}:
                out.setdefault(q, set()).add(t["_aAvgId"])
    return {q: sorted(found) for q, found in out.items()}


def events(pc):
    """{第一个任务号: [(任务号, 剧情号)]}，剧情号 0 = 全话通关的奖励。"""
    played = {q: found[0] for q, found in played_in(pc).items()}
    out = {}
    for first in STARTS:
        end = min([s for s in STARTS if s > first] + [first + LONGEST])
        quests = [q for q in range(first, end) if q in pc["quest"]]
        rest = [q for q in quests if q not in played]
        out[first] = [(q, played.get(q, 0)) for q in quests if q in played or len(rest) == 1]
    return out


def copies(pc):
    """要搬的剧情 {PC 的编号: 新编号}。"""
    found = {avg for quests in events(pc).values() for _, avg in quests if avg} | {avg for q, base in OLD.items() if base for avg in played_in(pc)[q]}
    return {avg: STORY_BASE + avg for avg in sorted(found)}


def translations():
    with open(os.path.join(MANUAL, "text_tc_manual.csv"), encoding="utf-8-sig", newline="") as f:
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


def window(row):
    return {"_dateStart": row["_dateStart"], "_dateEnd": row["_dateEnd"]} if row["_expirable"] else {}


def reward(pc, quest):
    return GIFT_BASE + g if (g := gift(pc, quest)) else 0


def stages(pc):
    out = []
    for q in OLD:
        row, parts = pc["quest"][q], played_in(pc)[q]
        for n, avg in enumerate(parts, 1):
            out.append(stage(q * 100 + n, q, row["_name"], n, OLD[q] + avg, q * 100 + n - 1 if n > 1 else 0, AFTER_201, _newName=EPISODE + n,
                             _clearGift=reward(pc, q) if n == len(parts) else 0, **WINDOWS.get(q, window(row))))
    for first, quests in events(pc).items():
        before = 0
        for n, (q, avg) in enumerate(quests, 1):
            row = pc["quest"][q]
            out.append(stage(q, first, NAMES[first][0] if first in NAMES else row["_name"], n, STORY_BASE + avg if avg else 0, before,
                             ALWAYS_TRIGGER if first == ALWAYS else AFTER_201, _newName=row["_name"], _clearGift=reward(pc, q), **({} if first == ALWAYS else window(row))))
            before = q
    return out


def new_rows(pc, mobile, story, words=None):
    """{手游表: [要加的行]}，列照 PC 的或者只写不是 0 的。story = {新剧情号: 剧情}，words = (台词 {编号: 繁中}, 人名 {日文: 繁中})。"""
    texts, names = words or translations()
    rows = {"training_event_JAPAN": stages(pc)}
    rows["trigger_JAPAN"] = [{"_id": ALWAYS_TRIGGER, "_cQuestEnabled": 1, "_cQuestId": ALWAYS_AFTER, "_cQuestCtype": 1, "_cQuestStatus": 4}]
    rows["giftbox"] = [{**pc["giftbox"][g - GIFT_BASE], "_id": g} for g in sorted({r["_clearGift"] for r in rows["training_event_JAPAN"]} - {0})]
    frames = [f for d in story.values() for f in d["dialogueFrames"]]

    ours = {i: (ja, zh) for i, ja, zh in NAMES.values()}
    ours.update((EPISODE + n, ("第%d話" % n,) * 2) for n in range(1, EPISODES + 1))
    for r in rows["training_event_JAPAN"]:
        if r["_newName"] in ours:
            continue
        ja = pc["text"][r["_newName"]]["_text"]
        ours[r["_newName"]] = (ja, title(ja))
    for i in sorted({f["strID"] for f in frames} - {0} - set(mobile["text"])):
        ours[i] = (pc["text"][i]["_text"], texts.get(i))
    rows["text_jp"] = [{"_id": i, "_text": ja} for i, (ja, _) in sorted(ours.items())]
    rows["text_zh"] = [{"_id": i, "_text": zh} for i, (_, zh) in sorted(ours.items())]

    known = {r["_roleName"]: mobile["avg_role_zh"][i]["_roleName"] for i, r in mobile["avg_role_jp"].items() if i in mobile["avg_role_zh"]}
    used = {f["character"][k] for f in frames for k in ("charID", "speaker", "displayName")} - {0} - set(mobile["avg_role_jp"])
    rows["avg_role_jp"] = [pc["avg_role"][i] for i in sorted(used)]
    rows["avg_role_zh"] = [{**r, "_roleName": names.get(r["_roleName"]) or known.get(r["_roleName"])} for r in rows["avg_role_jp"]]
    lost = [(t, r["_id"]) for t in ("text_zh", "avg_role_zh") for r in rows[t] if not r.get("_text", r.get("_roleName"))]
    if lost:
        raise SystemExit("没有译文：%s" % lost[:20])
    return rows
