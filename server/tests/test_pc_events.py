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
    quest = {q: {"_id": q, "_name": 90000 + q, "_triggerOnReward": 1000000 + q, "_triggerOnQualify": 0, "_dateStart": "202303080600", "_dateEnd": "202303300600", "_expirable": 1} for q in QUESTS}
    trigger = {1000000 + q: {"_aAvgEnabled": 0, "_aGiftboxEnabled": int(q != 48032), "_aGiftboxId": 1000000 + (43986 if q == 44176 else q)} for q in QUESTS}
    trigger.update({q: {"_aAvgEnabled": 1, "_aAvgId": avg, "_cQuestId": 0, "_aQuestId": q} for q, avg in QUESTS.items() if avg})
    for q, before in ((43982, 43981), (43986, 43982), (43987, 43986), (48032, 48031), (48041, 48032), (48088, 48081)):
        quest[q]["_triggerOnQualify"] = 2000000 + q
        trigger[2000000 + q] = {"_aAvgEnabled": 0, "_cQuestEnabled": 1, "_cQuestId": before}
    trigger.update({n: {"_aAvgEnabled": 1, "_aAvgId": 1100 + n, "_cQuestId": 5015, "_aQuestId": 5015} for n in (2, 1)})
    monkeypatch.setattr(P, "battles", lambda: LINES)
    monkeypatch.setattr(P, "ROLES", {300000009: (11, 901)})
    text = {90000 + q: {"_id": 90000 + q, "_text": "エピローグ" if q == 48032 else "(1/5) ロイド編" if q == 43981 else "ナハトの奮闘記Vol.%d" % q} for q in QUESTS}
    return {"quest": quest, "trigger": trigger, "giftbox": {1000000 + q: {"_id": 1000000 + q, "_amountData": [q]} for q in QUESTS},
            "text": {**text, 7: {"_id": 7, "_text": "台詞"}}, "avg_role": {i: {"_id": i, "_roleName": n} for i, n in ((3, "ナハト"), (4, "新顔"), (5, "ロイド"))}}


def story(*roles):
    return {201178: {"dialogueFrames": [{"strID": 7, "character": {"charID": r, "speaker": 0, "displayName": 0}} for r in roles]}}


LINES = {43981: {"enemies": [[11, 1], [12, 3]], "lv": 20, "source": "own", "score": 20000}, 43982: {"enemies": [[300000009, 1]], "lv": 90, "source": "own", "score": 80000}}
MOBILE = {"text": {1: {}, 501: {"_text": "リーヴ"}, 502: {"_text": "マフィア"}, 503: {"_text": "ハロウィン・リーヴ"}}, "text_zh": {501: {"_text": "里維"}, 502: {"_text": "黑幫"}, 503: {"_text": "萬聖節·里維"}},
          "role": {11: {"_id": 11, "_modelInfo": 900, "_element": 6, "_hp": 5}, 12: {"_id": 12, "_modelInfo": 902, "_element": 0, "_hp": 1}},
          "role_model_info": {900: {"_battleModel": "oc004_01/oc004_01", "_name": 501}, 901: {"_battleModel": "occ04_01/occ04_01", "_name": 503}, 902: {"_battleModel": "uc018_06/uc018_06", "_name": 502}},
          "sprite": {5: {"_sprite": "oc004_01", "_atlas": "item/atlas_icon_char"}, 6: {"_sprite": "occ04_01", "_atlas": "ui/other"}, 7: {"_sprite": "occ04_02", "_atlas": "item/atlas_icon_char"}},
          "avg_role_jp": {3: {"_roleName": "ナハト"}, 9: {"_roleName": "ロイド"}}, "avg_role_zh": {3: {"_roleName": "納哈特"}, 9: {"_roleName": "羅伊德"}}}


def test_an_event_keeps_all_its_quests_in_order(pc):
    assert P.events(pc) == {43981: [(43981, 0), (43982, 0), (43986, 1178), (43987, 0)], 44171: [(44176, 1239)], 48031: [(48031, 1200), (48032, 1201), (48041, 0)], 48081: [(48081, 1240), (48088, 0)]}


def test_battle_stages_use_the_line_ups_from_the_rules(pc):
    rows = {r["_id"]: r for r in P.stages(pc, MOBILE, LINES)}
    easy, hard = rows[43981], rows[43982]
    assert [easy[k] for k in ("_type", "_action", "_icon", "_attribute", "_battleScore", "_ap", "_grade", "_clearGift", "_cStage")] == [1, 300043981, 5, 6, 20000, 5, 0, 301043981, 0]
    assert [hard[k] for k in ("_type", "_action", "_icon", "_attribute", "_battleScore", "_ap", "_grade", "_cStage")] == [1, 300043982, 7, 6, 80000, 20, 2, 43981]      # 图标用同一个人物的
    assert (rows[43986]["_type"], rows[43986]["_cStage"], rows[43987]["_type"], rows[43987]["_cStage"]) == (0, 43982, 2, 43986)
    new = P.new_rows(pc, MOBILE, {}, ({}, {}))
    assert [(g["_id"], g["_mobClass"]) for g in new["mob_group"]] == [(300043981, 2), (300043982, 2)]
    assert new["role"] == [{"_id": 300000009, "_modelInfo": 901, "_element": 6, "_hp": 5}]
    zh, ja = ({r["_id"]: r["_text"] for r in new[t]} for t in ("text_zh", "text_jp"))
    assert (zh[300043981], ja[300043981], zh[300043982], zh[90000 + 43981]) == ("BOSS：里維\n協力者：黑幫×3", "BOSS：リーヴ\n協力者：マフィア×3", "BOSS：萬聖節·里維", "(1/5) 羅伊德篇")


def test_a_stage_that_was_free_from_the_start_stays_free(pc):
    pc["quest"][43982]["_triggerOnQualify"] = 0
    row = next(r for r in P.stages(pc, MOBILE, LINES) if r["_id"] == 43982)
    assert (row["_cStage"], row["_cTrigger"]) == (0, P.AFTER_201)


def test_every_battle_quest_has_a_line_up():
    lines = P.battles()
    assert set(lines) == {f + n for f in range(43981, 44172, 10) for n in range(5)} | {48003 + 5 * k + n for k in range(4) for n in range(3)} | {48023}
    assert all(g["lv"] and g["score"] and g["enemies"] for g in lines.values())
    assert {r for g in lines.values() for r, _ in g["enemies"] if r >= P.GROUP_BASE} == set(P.ROLES)


def test_a_quest_with_neither_line_up_nor_reward_is_refused(pc, monkeypatch):
    monkeypatch.setattr(P, "battles", lambda: {43982: LINES[43982]})
    pc["trigger"][1043981]["_aGiftboxEnabled"] = 0
    with pytest.raises(SystemExit):
        P.new_rows(pc, MOBILE, {}, ({}, {}))


def test_stages_follow_each_other_and_keep_their_dates(pc):
    rows = {r["_id"]: r for r in P.stages(pc, MOBILE, LINES)}
    first, last = rows[48031], rows[48041]
    assert (first["_type"], first["_action"], first["_cStage"], first["_cTrigger"], first["_dateEnd"]) == (0, 201200, 0, P.AFTER_201, "202303300600")
    assert (last["_type"], last["_action"], last["_cStage"], last["_cTrigger"], last["_sort"], last["_clearGift"]) == (2, 0, 48032, 0, 3, 301048041)
    assert rows[48032]["_clearGift"] == 0
    assert "_dateStart" not in rows[48081] and rows[48081]["_cTrigger"] == P.ALWAYS_TRIGGER                     # 主线结束后一直开着
    assert [rows[q]["_chapter"] for q in (43986, 48032)] == [43981, 48031] and rows[43986]["_chapterStr"] == rows[43986]["_newName"]


def test_a_story_the_client_still_has_only_gets_its_stages(pc, monkeypatch):
    parts = [r for r in P.stages(pc, MOBILE, LINES) if r["_chapter"] == 5015]
    assert [(r["_id"], r["_action"], r["_cStage"], r["_clearGift"], r["_newName"]) for r in parts] == [(501501, 1101, 0, 0, P.EPISODE + 1), (501502, 1102, 501501, 301005015, P.EPISODE + 2)]
    pc["quest"][5015]["_expirable"] = 0
    assert all("_dateEnd" not in r for r in P.stages(pc, MOBILE, LINES) if r["_chapter"] == 5015) and 1101 not in P.copies(pc)
    monkeypatch.setattr(P, "OLD", {5015: P.STORY_BASE})                                                             # 不能直接用的也搬一份
    assert [r["_action"] for r in P.stages(pc, MOBILE, LINES) if r["_chapter"] == 5015] == [201101, 201102] and P.copies(pc)[1101] == 201101


def test_the_last_event_waits_for_the_end_of_the_main_story(pc):
    gate, = P.new_rows(pc, MOBILE, {}, ({}, {}))["trigger_JAPAN"]
    assert (gate["_id"], gate["_cQuestEnabled"], gate["_cQuestId"], gate["_cQuestCtype"], gate["_cQuestStatus"]) == (P.ALWAYS_TRIGGER, 1, 932, 1, 4)
    assert [r["_id"] for r in P.stages(pc, MOBILE, LINES) if r["_cTrigger"] == gate["_id"]] == [48081]


def test_texts_and_names_come_with_their_translation(pc):
    rows = P.new_rows(pc, MOBILE, story(3, 4, 5), ({7: "台詞的譯文"}, {"新顔": "新面孔"}))
    zh = {r["_id"]: r["_text"] for r in rows["text_zh"]}
    assert (zh[7], zh[90000 + 48032], zh[90000 + 43986], zh[98801]) == ("台詞的譯文", "尾聲", "納哈特的奮鬥記Vol.43986", "Bracer's Kitchen！")
    assert [r["_id"] for r in rows["text_jp"]] == sorted(zh)
    assert [(r["_id"], r["_roleName"]) for r in rows["avg_role_zh"]] == [(4, "新面孔"), (5, "羅伊德")]              # 手游已有的不加，同名的用手游的译名
    assert len({r["_id"] for r in rows["giftbox"]}) == len(rows["giftbox"])                                    # 两期共用一个礼盒
    assert {"_id": 301043986, "_amountData": [43986]} in rows["giftbox"]
    left = P.new_rows(pc, MOBILE, story(4), ({1: "別句"}, {"新顔": "新面孔"}))                                      # 没有译文的台词留日文
    ja = {r["_id"]: r["_text"] for r in left["text_jp"]}
    assert ja[7] and {r["_id"]: r["_text"] for r in left["text_zh"]}[7] == ja[7]
