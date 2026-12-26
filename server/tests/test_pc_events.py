"""design/pc_events.py：PC 后期活动剧情 → 手游活动面板的剧情关。"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from design import pc_events as P  # noqa: E402

QUESTS = {5015: 0, 43981: 0, 43982: 0, 43986: 1178, 43987: 0, 44176: 1239, 45001: 1181, 48031: 1200, 48032: 1201, 48041: 0, 48081: 1240, 48088: 0}


@pytest.fixture
def pc(monkeypatch):
    monkeypatch.setattr(P, "STARTS", (43981, 44171, 48031, 48081))
    monkeypatch.setattr(P, "OLD", {5015: 0})
    quest = {q: {"_id": q, "_name": 90000 + q, "_triggerOnReward": 1000000 + q, "_dateStart": "202303080600", "_dateEnd": "202303300600", "_expirable": 1} for q in QUESTS}
    trigger = {1000000 + q: {"_aAvgEnabled": 0, "_aGiftboxEnabled": int(q != 48032), "_aGiftboxId": 1000000 + (43986 if q == 44176 else q)} for q in QUESTS}
    trigger.update({q: {"_aAvgEnabled": 1, "_aAvgId": avg, "_cQuestId": 0, "_aQuestId": q} for q, avg in QUESTS.items() if avg})
    trigger.update({n: {"_aAvgEnabled": 1, "_aAvgId": 1100 + n, "_cQuestId": 5015, "_aQuestId": 5015} for n in (2, 1)})
    text = {90000 + q: {"_id": 90000 + q, "_text": "エピローグ" if q == 48032 else "ナハトの奮闘記Vol.%d" % q} for q in QUESTS}
    return {"quest": quest, "trigger": trigger, "giftbox": {1000000 + q: {"_id": 1000000 + q, "_amountData": [q]} for q in QUESTS},
            "text": {**text, 7: {"_id": 7, "_text": "台詞"}}, "avg_role": {i: {"_id": i, "_roleName": n} for i, n in ((3, "ナハト"), (4, "新顔"), (5, "ロイド"))}}


def story(*roles):
    return {201178: {"dialogueFrames": [{"strID": 7, "character": {"charID": r, "speaker": 0, "displayName": 0}} for r in roles]}}


MOBILE = {"text": {1: {}}, "avg_role_jp": {3: {"_roleName": "ナハト"}, 9: {"_roleName": "ロイド"}}, "avg_role_zh": {3: {"_roleName": "納哈特"}, 9: {"_roleName": "羅伊德"}}}


def test_only_stories_and_the_reward_for_seeing_them_all_are_taken(pc):
    assert P.events(pc) == {43981: [(43986, 1178)], 44171: [(44176, 1239)], 48031: [(48031, 1200), (48032, 1201), (48041, 0)], 48081: [(48081, 1240), (48088, 0)]}


def test_stages_follow_each_other_and_keep_their_dates(pc):
    rows = {r["_id"]: r for r in P.stages(pc)}
    first, last = rows[48031], rows[48041]
    assert (first["_type"], first["_action"], first["_cStage"], first["_cTrigger"], first["_dateEnd"]) == (0, 201200, 0, P.AFTER_201, "202303300600")
    assert (last["_type"], last["_action"], last["_cStage"], last["_cTrigger"], last["_sort"], last["_clearGift"]) == (2, 0, 48032, 0, 3, 301048041)
    assert rows[48032]["_clearGift"] == 0
    assert "_dateStart" not in rows[48081] and rows[48081]["_cTrigger"] == P.ALWAYS_TRIGGER                     # 主线结束后一直开着
    assert [rows[q]["_chapter"] for q in (43986, 48032)] == [43981, 48031] and rows[43986]["_chapterStr"] == rows[43986]["_newName"]


def test_a_story_the_client_still_has_only_gets_its_stages(pc, monkeypatch):
    parts = [r for r in P.stages(pc) if r["_chapter"] == 5015]
    assert [(r["_id"], r["_action"], r["_cStage"], r["_clearGift"], r["_newName"]) for r in parts] == [(501501, 1101, 0, 0, P.EPISODE + 1), (501502, 1102, 501501, 301005015, P.EPISODE + 2)]
    pc["quest"][5015]["_expirable"] = 0
    assert all("_dateEnd" not in r for r in P.stages(pc) if r["_chapter"] == 5015) and 1101 not in P.copies(pc)
    monkeypatch.setattr(P, "OLD", {5015: P.STORY_BASE})                                                             # 不能直接用的也搬一份
    assert [r["_action"] for r in P.stages(pc) if r["_chapter"] == 5015] == [201101, 201102] and P.copies(pc)[1101] == 201101


def test_the_last_event_waits_for_the_end_of_the_main_story(pc):
    gate, = P.new_rows(pc, MOBILE, {}, ({}, {}))["trigger_JAPAN"]
    assert (gate["_id"], gate["_cQuestEnabled"], gate["_cQuestId"], gate["_cQuestCtype"], gate["_cQuestStatus"]) == (P.ALWAYS_TRIGGER, 1, 932, 1, 4)
    assert [r["_id"] for r in P.stages(pc) if r["_cTrigger"] == gate["_id"]] == [48081]


def test_texts_and_names_come_with_their_translation(pc):
    rows = P.new_rows(pc, MOBILE, story(3, 4, 5), ({7: "台詞的譯文"}, {"新顔": "新面孔"}))
    zh = {r["_id"]: r["_text"] for r in rows["text_zh"]}
    assert (zh[7], zh[90000 + 48032], zh[90000 + 43986], zh[98801]) == ("台詞的譯文", "尾聲", "納哈特的奮鬥記Vol.43986", "Bracer's Kitchen！")
    assert [r["_id"] for r in rows["text_jp"]] == sorted(zh)
    assert [(r["_id"], r["_roleName"]) for r in rows["avg_role_zh"]] == [(4, "新面孔"), (5, "羅伊德")]              # 手游已有的不加，同名的用手游的译名
    assert len({r["_id"] for r in rows["giftbox"]}) == len(rows["giftbox"])                                    # 两期共用一个礼盒
    assert {"_id": 301043986, "_amountData": [43986]} in rows["giftbox"]
    with pytest.raises(SystemExit):
        P.new_rows(pc, MOBILE, story(4), ({}, {"新顔": "新面孔"}))
