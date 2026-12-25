"""成就的计数、进度和达成（services/achievement_count）。表是假的，规则用仓库里的 rules/achievement_counts.json。"""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, HERE)
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.modules.battle import COUNTED as BATTLE            # noqa: E402
from server.modules import achievement as M                        # noqa: E402
from server.services import achievement_count as AN                # noqa: E402
from server.services import bag as B                               # noqa: E402
from server.services import notification as NT                     # noqa: E402

NOW = datetime(2026, 12, 23, 12, tzinfo=timezone(timedelta(hours=9)))    # 星期三
DAY, WEEK, MONTH = timedelta(days=1), timedelta(days=7), timedelta(days=31)


def achv(i, parent, need, reward=0, note=0):
    return {"_id": i, "_achvParent": parent, "_checkCount": need, "_rewardType": 1 if reward else 0, "_rewardID": 16, "_rewardAmount": reward, "_rewardPoint": 10,
            "_achvNotification": note, "_achvType": 7}


def stage(book=1, chapter=0, difficulty=0, section=0, kind=1, group=0, stars=(0, 0, 0)):
    return {"_book": book, "_chapter": chapter, "_difficulty": difficulty, "_section": section, "_type": kind, "_chapterAchvGroup": group, "_stageAchv": list(stars), "_chapterStr": 0}


def role(rarity, model=0, after=0):
    return {"_rarity": rarity, "_modelInfo": model, "_next": after}


TABLES = {
    "achievement": {a["_id"]: a for a in (
        achv(9110, 911, 3), achv(9122, 911, 5, 100, 77), achv(9123, 911, 2), achv(9210, 921, 100), achv(9320, 932, 2), achv(9710, 971, 1, 100, 88), achv(9711, 971, 90, 100, 88),
        achv(9811, 981, 1), achv(200091001, 200091000, 1000))},
    "training_event": {1: stage(chapter=2), 2: stage(chapter=2, section=1), 3: stage(chapter=99), 4: stage(chapter=50), 5: stage(book=0), 6: stage(book=0, kind=0),
                       7: stage(book=0, group=1001, stars=(71, 72, 73))},
    "role": {1: role(1, after=2), 2: role(5, after=2), 3: role(5), 4: role(2, model=9), 5: role(4)},
    "role_model_info": {9: {"_name": 900}},
    "text_jp": {900: {"_text": "ねこみっしぃ"}},
    "item": {50: {"_class": 3}, 60: {"_class": 4}, 70: {"_class": 2}},
    "cabin_recipe": {1: {"_recipe_type": 1, "_recipe_id": [70, 0, 0, 0]}, 2: {"_recipe_type": 9, "_recipe_id": [71, 0, 0, 0]}},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(rid)


D = Design()


def events_in_code():
    """代码里 ctx.emit("count")、conn.count、ship.count 用到的事件名。"""
    names = set()
    for folder, _, files in os.walk(os.path.join(HERE, "server")):
        for f in files if "tests" not in folder else ():
            if f.endswith(".py"):
                with open(os.path.join(folder, f), encoding="utf-8") as fh:
                    text = fh.read()
                for body in re.findall(r'(?:emit\("count", what=|\.count\()\{(.*?)\}\)', text, re.S):
                    names |= set(re.findall(r'"(\w+)": ', body))
                if os.path.basename(folder) == "services" and f in ("airship.py", "expedition.py"):
                    names |= set(re.findall(r'(?:self|ship)\.count\("(\w+)"', text))
    return names


def test_every_event_the_code_reports_is_in_the_rules_and_every_counter_is_fed():
    rules = AN.rules()
    used = events_in_code()
    assert len(used) > 30 and used <= set(rules["events"])
    fed = {key for keys in rules["events"].values() for key in keys} | {"cum_guild_lv", *("cum_guild_tech%d" % n for n in range(2, 6)), "raid_best"}
    assert set(rules["counts"].values()) <= fed
    made = {"role", "mishi", "accessory", "mira", "gacha", "gacha_star2", "gacha_star4", "awaken", "awaken_special", "awaken_fail", "awaken_star1_to_5", "awaken_star2", "awaken_star3",
            "awaken_star4", "awaken_star5", "explore", "event_explore", "training_battle", "recollection", "melee_stage", "material_stage", "prologue_hard", "enhance", "enhance_weapon",
            "enhance_armor", "enhance_blue", "remake", "remake_weapon", "raid", "raid_damage", "raid_zero", "daily_achievement", "weekly_achievement", "guild_exp", "guild_tech_exp", *BATTLE}      # 由函数算出来的
    assert set(rules["events"]) - used - made == set()


def test_everything_asked_of_the_old_side_is_provided():
    source = ""
    for folder, _, files in os.walk(os.path.join(HERE, "server")):
        for f in files if "tests" not in folder else ():
            if f.endswith(".py"):
                with open(os.path.join(folder, f), encoding="utf-8") as fh:
                    text = fh.read()
                source += text if f != "legacy_bridge.py" else ""
                bridge = text if f == "legacy_bridge.py" else locals().get("bridge")
    given = set(re.findall(r'^            "(\w+)": ', bridge[bridge.index("def providers"):], re.M))
    asked = set(re.findall(r'legacy(?:\[|\.get\()"(\w+)"', source))
    assert len(asked) > 30 and asked <= given


def test_the_old_code_and_a_request_can_count_in_the_same_go():
    session = {}
    AN.count(session, NOW, {"arena": 1})
    ctx = Ctx(FixedClock(NOW), session, design=D, legacy={})
    M.count(ctx, {"arena": 1})
    ctx.commit()
    AN.count(session, NOW, {"arena": 1})
    assert session["achv_daily"]["counts"] == {"d_tournament": 3}


def test_everything_that_hands_out_items_declares_the_whole_store():
    for folder in ("modules", "services"):
        for f in os.listdir(os.path.join(HERE, "server", folder)):
            if f.endswith(".py") and f != "bag.py":
                with open(os.path.join(HERE, "server", folder, f), encoding="utf-8") as fh:
                    assert '"items", "item_slot_next"' not in fh.read(), "%s：存档键写 *B.STORE" % f


def test_counts_go_to_their_books_and_roll_over_with_the_period():
    s = {}
    AN.count(s, NOW, {"tower": 2, "gacha": 0})
    assert s["achv_daily"]["counts"] == {"d_tower": 2} and "achv_cum" not in s
    AN.count(s, NOW, {"daily_quest": 1, "awaken": 1})
    assert s["achv_daily"]["counts"]["d_quest"] == 1 and s["achv_weekly"]["counts"] and s["achv_cum"]
    s.update(achievements={"9122": 1, "9710": 1}, achv_rewarded=[9122, 9710])
    AN.count(s, NOW + DAY, {"tower": 1})
    assert s["achv_daily"]["counts"] == {"d_tower": 1} and s["achv_weekly"]["counts"]                 # 同一周
    assert s["achievements"] == {"9710": 1} and s["achv_rewarded"] == [9710] and s["achv_pending"] == [{"t": AN.EXPIRED, "id": 9122, "v1": 0}]
    AN.count(s, NOW + WEEK, {})
    assert s["achv_weekly"]["counts"] == {} and s["achv_monthly"]["counts"]
    AN.count(s, NOW + MONTH, {})
    assert s["achv_monthly"]["counts"] == {} and s["achv_cum"]


def test_best_only_goes_up_and_a_raid_counts_everywhere():
    s = {}
    AN.best(s, {"cum_guild_lv": 3})
    AN.best(s, {"cum_guild_lv": 1})
    assert s["achv_cum"] == {"cum_guild_lv": 3}
    AN.raid(s, NOW, 500)
    AN.raid(s, NOW, 0)
    assert s["raid_all"] == {"total": 500, "battles": 2, "best": 500} and s["achv_daily"]["counts"] == {"d_raid": 2, "d_raid_damage": 500}


def test_settling_achieves_once_and_queues_the_banner_the_points_and_the_percentages():
    s = {NT.SYNCED: True}
    AN.settle(D, s, NOW, silent=True)
    assert s["achievements"] == {} and s["achv_pending"] == []
    AN.count(s, NOW, {"tower": 4})
    assert AN.settle(D, s, NOW) == [] and s["achv_pending"] == [{"t": AN.PERCENT, "id": 9122, "v1": 80}]
    AN.count(s, NOW, {"tower": 1})
    changes = AN.settle(D, s, NOW)
    assert set(s["achievements"]) == {"9122", "9710", "9811"} and set(s[NT.KEY]) == {"77", "88"} and len(changes) == 2     # 达成了一条每日的，「通算 1 回」也达成
    kinds = [(p["t"], p["id"]) for p in s["achv_pending"]]
    assert kinds.index((AN.ACHIEVED, 9122)) + 1 == kinds.index((AN.POINT, 9122))
    points = [(p["v1"], p["v2"]) for p in s["achv_pending"] if p["t"] == AN.POINT]
    assert points == [(0, 10), (10, 20), (20, 30)]                                                    # 一条接一条
    before = json.dumps(s)
    assert AN.settle(D, s, NOW) == [] and json.dumps(s) == before


def test_a_shared_notification_stays_until_nothing_waits():
    s = {}
    AN.grant(D, s, NOW, [9710, 9711, 0, 9710])
    assert set(s["achievements"]) == {"9710", "9711"} and set(s[NT.KEY]) == {"88"}
    ctx = Ctx(FixedClock(NOW), dict(s, achv_rewarded=[9710]), design=D, legacy={})
    AN.claimed(ctx, [9710])
    assert set(ctx.state(NT.KEY)) == {"88"}
    ctx.put("achv_rewarded", [9710, 9711])
    AN.claimed(ctx, [9711])
    assert ctx.state(NT.KEY) == {}


def test_roles_accessories_and_mira_are_counted_from_what_was_gained():
    s = {"gained_items": {"r4": 1, "accessory": 2}, "currencies": {"gained": 700}}
    AN.settle(D, s, NOW)
    counted = lambda: {**s["achv_daily"]["counts"], **s.get("achv_cum", {})}
    assert not counted()                                                                             # 第一次只记下总数
    s["gained_items"].update(r4=2, r3=1, accessory=3)
    s["currencies"]["gained"] = 1000
    AN.settle(D, s, NOW)
    got = counted()
    events = AN.rules()["events"]
    assert got[events["role"][0]] == 2 and got[events["mira"][0]] == 300 and [n for n in s["achv_seen"].values()] == [3, 2, 3, 1000]
    AN.settle(D, s, NOW)
    assert counted() == got


def test_challenge_and_event_items_count_what_was_done_over_time():
    assert AN.cumulative_needs(D) == {9710: ("achv_cum", "cum_daily_done", 1), 9711: ("achv_cum", "cum_daily_done", 90), 9811: ("achv_cum", "cum_daily_done", 1),
                                      200091001: ("gained_items", "8351", 1000)}
    s = {}
    for item, amount in ((8351, 10), (8351, 15), (70, 3)):
        B.grant(s, B.Rules(D), item, amount, False)
    B.grant(s, B.Rules(D), 60, 1, False, back=True)                                                  # 脱下来的不算获得
    B.take(s, 8351, 20)                                                                             # 花掉的不减
    assert s["gained_items"] == {"8351": 25}


def test_the_group_achievements_count_the_others_of_the_group():
    s = {}
    AN.count(s, NOW, {"tower": 10})
    prog = AN.progress(D, s)
    assert prog[9122] == (10, 5) and prog[9123][0] == 1 and 9111 not in prog                         # 表里没有的不列


@pytest.mark.parametrize("te, items, want", [
    (1, {50: 3, 70: 9}, {"explore": 1, "material": 3}), (3, {50: 2}, {"event_explore": 1, "material": 2}), (4, {50: 2}, {"training_battle": 1, "recollection": 1}),
    (5, {50: 2}, {"training_battle": 1}), (6, {}, {})])
def test_what_a_cleared_stage_counts_as(te, items, want):
    got = {key: n for key, n in AN.stage_cleared(D, TABLES["training_event"][te], items).items() if n}
    assert got == want


def test_draws_and_awakenings():
    assert AN.drawn(D, [4, 4, 5, 3]) == {"gacha": 4, "gacha_star2": 2, "gacha_star4": 1} and AN.mishi(D) == {4} and AN.dishes(D) == {70}
    assert AN.awakened(D, {"ok": False}) == {"awaken_fail": 1}
    grown = AN.awakened(D, {"ok": True, "special": True, "old_id": 1, "id": 2})
    assert grown == {"awaken": 1, "awaken_special": 1, "awaken_star1_to_5": 1}
    assert AN.awakened(D, {"ok": True, "special": False, "old_id": 3, "id": 3}) == {"awaken": 1, "awaken_special": 0, "awaken_star5": 1}


def test_the_count_event_writes_the_save():
    session = {}
    ctx = Ctx(FixedClock(NOW), session, design=D, legacy={})
    M.count(ctx, {"arena": 1}, best={"cum_guild_lv": 2})
    ctx.commit()
    assert session["achv_daily"]["counts"] == {"d_tournament": 1} and session["achv_cum"]["cum_guild_lv"] == 2
