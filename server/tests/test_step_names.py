"""design/step_names.py：剧情入口的名字带上第几步。"""
import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from design import step_names as SN  # noqa: E402


def spot(sid, quest, enabled, closed):
    return {"_id": sid, "_quest_id": quest, "_step_npc_enabled": enabled, "_step_npc_closed": closed, "_npc_name_id": 7}


def test_each_step_says_how_far_the_quest_is():
    spots = [spot(1, 102, 0, 1), spot(2, 102, 1, 2), spot(3, 102, 7, 0), spot(4, 103, 2, 3), spot(5, 101, 0, 0), spot(6, 102, 1, 2)]
    japan = [spot(2, 102, 1, 2)]
    quests = [{"_id": q, "_name": n} for q, n in ((101, 50), (102, 51), (103, 52))]
    texts = [[{"_id": 7, "_text": "地下"}, {"_id": 51, "_text": "考試"}, {"_id": 52, "_text": "調查"}], [{"_id": 51, "_text": "試験"}]]
    world = [{"_id": i, "_questID": q, "_stepNpcEnabled": n, "_actionTime": t} for i, q, n, t in ((1, 102, 9, 1), (2, 102, 1, 1), (3, 999, 0, 1), (4, 103, 3, 2))]
    tables = [spots, japan, world, quests, [], *texts]
    assert SN.convert(*tables) == 5
    names = {r["_id"]: r["_text"] for r in texts[0]}
    assert [names[r["_npc_name_id"]] for r in spots] == ["考試 1/4", "考試 2/4", "考試 3/4", "調查", "地下", "考試 2/4"]
    assert names[japan[0]["_npc_name_id"]] == "考試 2/4" and [r["_text"] for r in texts[1]] == ["試験", "試験 1/4", "試験 2/4", "試験 3/4", "試験 4/4"]
    before = copy.deepcopy(tables)
    SN.convert(*tables)
    assert tables == before
