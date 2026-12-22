"""被动说明里的触发效果：句子读成什么、什么时候发动、给谁。例句照游戏内文本，不读导出数据。"""
import json
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.battle import effect as E                    # noqa: E402
from server.services.battle import modifier as M                  # noqa: E402
from server.services.battle import note as N                      # noqa: E402
from server.services.battle import passive as P                   # noqa: E402
from server.services.battle import skill as K                     # noqa: E402
from server.services.battle import state as S                     # noqa: E402
from server.services.battle import status as ST                   # noqa: E402
from server.services.battle import trigger as Q                   # noqa: E402
from server.tests import test_battle_turn as B                    # noqa: E402
from server.tests.test_battle_master import fight, strike          # noqa: E402
from server.tests.test_battle_skill import battle, unit            # noqa: E402


def brief(text):
    """[(什么时候, 概率, [(给谁, 效果, 参数, 次数)])]。"""
    found, missed = N.parse(N.items(text)[0])
    assert missed == []
    return [(when, limits["chance"], [(x["to"], x["case"], *x["params"], *([x["cap"]] if x["cap"] else [])) for x in effects]) for when, limits, effects in found]


@pytest.mark.parametrize("text, expect", [
    ("3.攻撃が当たった時に25%の確率でディレイ15減少", [(Q.HIT, 25, [(Q.ME, E.LOSE_DELAY, 15)])]),
    ("4.ダメージを受ける度にAT+15/CP+20", [(Q.HURT, 100, [(Q.ME, E.LOSE_DELAY, 15), (Q.ME, E.GAIN_CP, 1, 20)])]),
    ("2.行動終了時、戦場の味方全体がCP+5、戦場の敵全体がCP-10", [(Q.END, 100, [(Q.TEAM, E.GAIN_CP, 1, 5), (Q.FOES, E.LOSE_CP, 1, 10)])]),
    ("1.通常攻撃/攻撃クラフトを使用して敵にダメージを与えた時、味方全体CP+5。", [(Q.HIT, 100, [(Q.TEAM, E.GAIN_CP, 1, 5)])]),
    ("5.攻撃クラフト/アーツを使用して敵にダメージを与えると、被ダメージ-10%/1ターンの効果を獲得する。", [(Q.HIT, 100, [(Q.ME, 706, 1, 1, 10)])]),
    ("2.クラフト/アーツを使用して敵にダメージを与えた時、以下の効果を付与する。\n・命中率-20%/2ターン\n・SPD-30%/2ターン", [(Q.HIT, 100, [(Q.FOE, 673, 2, 1, 20), (Q.FOE, 525, 2, 2, 30)])]),
    ("3.行動終了時、30%の確率で次の効果「幻の領域」/2回を獲得する。\n・被ダメージを無効化\n・固定ダメージを無効化\n・回避率+50%", [(Q.END, 30, [(Q.ME, 768, 0, 2), (Q.ME, 768, 0, 2), (Q.ME, 674, 0, 1, 50)])]),
    ("4.Sクラフトを使用する度に、下記の効果を得る。\na.クリティカルダメージ+35%/3ターン\nb.ステルス/3ターン", [(Q.USE, 100, [(Q.ME, M.CRITICAL, 3, 35), (Q.ME, M.INVISIBLE, 3)])]),
    ("1.アーツを使用すると、自分に次の効果を獲得する。\n・クラフト/アーツダメージ+70%/2ターン\n・EP+15", [(Q.USE, 100, [(Q.ME, M.BY_TYPE, 2, 0, 6, 70, 70), (Q.ME, E.GAIN_EP, 1, 15)])]),
    ("2.戦闘不能になった場合、敵全体に被ダメージ+15%/5ターンの効果を付与するとともに戦場の味方全員に被ダメージ-15%/5ターン効果を付与する。", [(Q.FALL, 100, [(Q.FOES, 707, 5, 1, 15), (Q.TEAM, 706, 5, 1, 15)])]),
    ("3.「落葉・極」を使用して敵を戦闘不能にすると、30%の確率で味方全員のクリティカルダメージ+100％/2ターンを獲得する。", [(Q.KILL, 30, [(Q.TEAM, M.CRITICAL, 2, 100)])]),
    ("8.アーツを使用して敵にダメージを与えた時、敵の戦闘不能回避効果を解除する。", [(Q.HIT, 100, [(Q.FOE, "cure")])]),
    ("5.魔法攻撃を受けて戦闘不能回避効果を発動した場合、AT DOWN無効/1ターンと戦闘不能回避2回/3ターンの効果を得る。", [(Q.SAVED, 100, [(Q.ME, "immune", 1), (Q.ME, M.UNDYING, 3, 2)])])])
def test_sentences(text, expect):
    assert brief(text) == expect


@pytest.mark.parametrize("text", ["1.アーツ使用後のディレイ-25%", "2.SPD+16", "3.戦闘開始時、CP+10", "4.消費CP-7", "5.アーツ使用時の消費EP-20%"])
def test_lasting_sentences_are_left_to_the_table(text):
    assert N.parse(text) == ([], [])


def test_what_cannot_be_read_is_not_guessed():
    assert N.parse("1.クラフトを使用する時、50%の確率で戦場の味方全体に不思議な効果を付与、HP+10%") == ([], ["50%の確率で戦場の味方全体に不思議な効果を付与、HP+10%"])
    found, missed = N.parse("1.クラフトを使用すると、次の効果を得る。\n・STR+10%\n・不思議な効果")
    assert len(found) == 1 and missed == ["・不思議な効果"]


def test_old_notes_without_numbers():
    assert [N.parse(x)[0][0][0] for x in N.items("補助クラフト（Passive）：味方全体のDEF+10%、ダメージを受けた時、HP100回復")] == [Q.HURT]
    assert [bool(N.parse(x)[0]) for x in N.items("補助クラフト（Passive）：自身・STR+10%・行動終了時、HP+5%")] == [False, False, True]
    assert all(not N.parse(x)[0] for x in N.items("補助クラフト（Passive）：自身\n上記の技が当たると敵に次の効果を付与。\n・行動終了時、CP-5"))      # 是给敌人的状态，不是自己的


def test_coming_back_from_the_brink():
    b = fire("2.1回だけ戦闘不能になる寸前にHPが100%回復、CP+50。その後、全ての行動状態異常を解除、被ダメージを30%減少/1ターン。", hurt=True, hp=1, status=[
        {"id": 1, "case": M.UNDYING, "params": [0] * 6, "tick": 0, "used": 0, "cap": 1, "bound": 0, "blocks": [], "src": None, "aura": False}])
    foe = b["units"][1]
    assert foe["hp"] == foe["attrs"][S.MAX_HP] and foe["cp"] >= 50 and [s["case"] for s in foe["status"]] == [706]


def test_conditions():
    _, limits, _ = N.parse("1.HPが30%以下の時、「攻撃クラフト」を使用して敵にダメージを与えた時、CP+10（効果の付与は1回のみ）")[0][0]
    assert (limits["below"], limits["kinds"], limits["power"], limits["times"]) == (30, [K.CRAFT], True, 1)
    assert N.parse("1.戦闘開始時から5ターンの間、行動終了後にAT+10")[0][0][1]["until"] == 5
    assert N.parse("1.「我流・居合斬り」を使用すると、CP+10")[0][0][1]["names"] == ["我流・居合斬り"]
    assert N.items("1.「我流・居合斬り（・改以降含む）」を使用すると、CP+10") == ["1.「我流・居合斬り」を使用すると、CP+10"]
    assert N.parse("1.Sクラフト「奥義・太極輪」を使用すると、CP+10")[0][0][1]["names"] == ["奥義・太極輪"]
    part = N.parse("1.クラフトを使用すると、30%の確率で次の効果を得る。\n・STR+10%\n・50%の確率でCP+10")[0]
    assert len(part) == 1 and part[0][1]["chance"] == 30 and [x["odds"] for x in part[0][2]] == [100, 50]
    each = N.parse("1.敵にダメージを与えた時、敵毎に70%の確率でSPD-10%/2ターンを付与する。")[0][0]
    assert (each[1]["chance"], each[1]["each"]) == (100, 70)


class Design:
    def __init__(self, text):
        self.rows = {"skill": {"_id": 5, "_skillGroup": 5, "_note1": 1}, "text_jp": {"_text": "補助クラフト（Passive）：自身\n" + text}}

    def row(self, table, rid):
        return self.rows.get(table)

    def table(self, name):
        return {i: {"_iconId": int(case not in NO_ICON), "_case": case, "_event": 0, "_excludingGroupId": 0} for i, case in enumerate(CASES, 1)} if name == "status" else {}


NO_ICON = (695, 513, 515)
CASES = [c for c in sorted(ST.ATTACHED) for _ in range(3)] + [ST.BASIC]


def given(text):
    return N.read(Design(text), 5)


def fire(text, hurt=False, **more):
    """带着这个被动的敌人挨打（hurt），或者带着它的我方去打；返回这场战斗。"""
    b = fight(miss=False, **more)
    b["units"][int(hurt)]["triggers"] = [dict(t, src=None) for t in given(text)]
    strike(b)
    return b


def test_the_bonus_that_comes_with_a_shield_leaves_with_it():
    trigger, = given("1.行動終了時、次の効果「風の領域」/1回を獲得する。\n・被ダメージを無効化\n・アーツダメージ+100%")
    (_, shield), (_, bonus) = trigger["gives"]
    assert (shield["case"], shield["cap"], bonus["bound"]) == (768, 1, shield["id"]) and json.loads(json.dumps(trigger))["when"] == Q.END
    b = fire("1.行動終了時、次の効果「風の領域」/1回を獲得する。\n・被ダメージを無効化\n・アーツダメージ+100%")
    me = b["units"][0]
    assert [s["case"] for s in me["status"]] == [768, M.BY_TYPE]
    ST.use(me, me["status"][0])
    assert me["status"] == []


def test_being_hit_hits_back():
    b = fire("1.敵からの被ダメージ時またはダメージを防ぐと、対象となる敵にSTR-10%/3ターン、自身にCP+30", hurt=True)
    assert [s["case"] for s in b["units"][0]["status"]] == [517] and b["units"][1]["cp"] >= 30
    b = fight(miss=False)
    ST.attach(b["units"][1], {**N._add(Design(""), {"case": 768, "params": (0,), "cases": [], "cap": 1, "odds": 100, "stack": 0, "keep": False}, "x")})
    b["units"][1]["triggers"] = given("1.敵からの被ダメージ時またはダメージを防ぐと、自身にCP+30") + [dict(t, key="b") for t in given("1.ダメージを受けた時、CP+100")]
    strike(b)
    assert b["units"][1]["cp"] == 30                               # 挡住了：写了「防ぐと」的才算


def test_at_up_moves_the_holder_forward():
    text = "1.クラフトを使用する時、AT+15"
    plain, moved = fight(miss=False), fire(text)
    strike(plain)
    delay = [dict(b["line"]) for b in (plain, moved)]
    assert delay[0][0] - delay[0][1] - 15 == delay[1][0] - delay[1][1]


def test_kinds_and_names():
    for text, fires in (("1.アーツを使用する時、CP+9", False), ("1.クラフトを使用する時、CP+9", True), ("1.「違う技」を使用する時、CP+9", False), ("1.通常攻撃/クラフトを使用する時、CP+9", True)):
        assert bool(fire(text)["units"][0]["cp"] - fire("1.アーツを使用する時、CP+9")["units"][0]["cp"]) == fires, text


def test_stacks_up_to_the_limit():
    b = fight(miss=False)
    me = b["units"][0]
    add = given("1.敵にダメージを与えると、最大3回までダメージ+10%")[0]["gives"][0][1]
    for want in (10, 20, 30, 30):
        now = ST.stacked(me, add)
        if not ST.outranked(me, now):
            ST.attach(me, now)
        assert [s["params"][3:5] for s in me["status"]] == [[want, want]]


def test_the_same_bonus_is_renewed_after_a_turn():
    me, add = unit(S.PLAYER, (0, 0)), N._add(Design(""), {"case": 516, "params": (3, 2, 20), "cases": [], "cap": 0, "odds": 100, "stack": 0, "keep": False}, "x")
    ST.attach(me, add)
    assert ST.outranked(me, add)
    ST.tick(me)
    assert not ST.outranked(me, add) and ST.outranked(me, {**add, "params": [3, 2, 10, 0, 0, 0]})


def test_who_gets_the_triggers():
    """全队的给每个人，两个人带着同一个只留一份；指挥的跟着指挥者倒下失效。"""
    ours, foe = [unit(S.PLAYER, (i, 0)) for i in range(3)], unit(S.ENEMY, (9, 9))
    ours[0]["passives"], ours[1]["passives"], ours[2]["passives"] = [1], [1, 2], [3]
    skills = {1: {"_type": K.PASSIVE, "cast": K.SELF | K.TEAM, "adds": []}, 2: {"_type": K.PASSIVE, "cast": K.SELF, "adds": []}, 3: {"_type": K.AURA, "cast": K.SELF | K.TEAM, "adds": []}}
    b = battle(ours, [foe])
    P.opening(b, skills.get, B.RULES, random.Random(0), lambda sid: [{**Q.make(Q.END, []), "key": str(sid)}])
    assert [[(t["key"], t["src"]) for t in u["triggers"]] for u in b["units"].values()] == [[("1", None), ("3", [2])], [("1", None), ("2", None), ("3", [2])], [("1", None), ("3", [2])], []]


def test_when_the_holder_falls_or_the_commander_is_gone():
    b = fight(miss=False)
    me, foe = b["units"][0], b["units"][1]
    foe["triggers"] = given("1.戦闘不能になった場合、敵全体にSTR-10%/3ターンを付与する。")
    me["triggers"] = [dict(t, src=[1]) for t in given("1.行動終了時、CP+50")]
    foe["hp"], cp = 1, me["cp"]
    b["units"][2] = {**unit(S.ENEMY, (9, 9)), "order": 2}
    b["line"].append([2, 99])
    strike(b)
    assert foe["hp"] == 0 and [s["case"] for s in me["status"]] == [517] and me["cp"] < cp + 50


def test_a_battle_can_be_won_by_what_happens_at_the_end():
    b = fight(miss=False)
    b["units"][1]["hp"] = b["units"][1]["attrs"][S.MAX_HP] = b["units"][1]["raw"][S.MAX_HP] = 100000
    b["units"][0]["triggers"] = [Q.make(Q.END, [(Q.FOES, N._add(Design(""), {"case": E.DEATH, "params": (), "cases": [], "cap": 0, "odds": 100, "stack": 0, "keep": False}, "x"))])]
    strike(b)
    assert b["units"][1]["hp"] == 0 and S.winner(b) == S.PLAYER


def test_what_belongs_to_a_timed_status_is_not_ours():
    """「X」/3ターン 后面的 A. B. 是 X 的内容：数值跟着给，带时机的不做；不能变成自己一直有的。"""
    text = "8.クラフトを使用する時、戦場の敵全体に次の効果「鬼謀」/3ターンを付与する。\nA.被ダメージ+20%\nB.行動終了時、自身のCP-30"
    item, = N.items(text)
    (when, _, effects), = N.parse(item)[0]
    assert (when, [(x["to"], x["case"], x["params"][0]) for x in effects]) == (Q.USE, [(Q.FOES, 707, 3)])
    assert N.items("補助クラフト（Passive）：敵全体\n戦闘開始時、「エアー」/1ターンを付与\n・行動終了時、CP-10")[0].count("\n") == 2
    assert len(N.items("A.行動終了時、CP+10\nB.行動終了時、HP+5%")) == 2


def test_lines_under_an_unread_line_are_dropped_too():
    found, missed = N.parse("7.敵にダメージを与えると、次の効果を得る。\n・STR+10%\n・防御が成功した場合、次の効果を付与する。\n　・クリティカルダメージ+50%/2ターン\n・DEF+10%")
    assert [x["case"] for x in found[0][2]] == [516, 518] and len(missed) == 2


def test_statuses_without_an_icon_do_not_share_a_number():
    b = fire("1.クラフトを使用する時、次の効果を得る。\n・最大HP-50%/3ターン\n・最大EP-50%/3ターン\n・CP消費0/3ターン\n・CP+20")
    me, alone = b["units"][0], fire("1.クラフトを使用する時、CP+20")["units"][0]
    assert sorted(s["case"] for s in me["status"]) == [513, 515, 695] and 0 not in {s["id"] for s in me["status"]}
    assert me["cp"] == alone["cp"]


def test_a_bonus_that_is_not_renewed():
    for tail, tick in (("（ターン数は上書きされません）", 1), ("", 0)):
        b = fight(miss=False)
        me, trigger = b["units"][0], given("1.行動終了時、SPD+5%/3ターンを獲得する。" + tail)
        me["triggers"] = trigger
        ST.attach(me, trigger[0]["gives"][0][1])
        me["status"][0]["tick"] = 0
        strike(b)
        assert me["status"][0]["tick"] == tick


def test_only_the_first_turns_and_each_foe_on_its_own():
    for acted, gains in ((4, True), (5, False)):
        b = fight(miss=False)
        b["units"][0].update(acted=acted, triggers=given("1.戦闘開始時から5ターンの間、行動終了後にSTR+5%/3ターンを得る。"))
        strike(b)
        assert bool(b["units"][0]["status"]) == gains
    b = fire("1.敵にダメージを与えた時、敵毎に0%の確率でSPD-10%/2ターンを付与する。")
    assert b["units"][1]["status"] == []


def test_two_commanders():
    ours = [unit(S.PLAYER, (i, 0)) for i in range(2)]
    for u in ours:
        u["passives"] = [3]
    b = battle(ours, [unit(S.ENEMY, (9, 9))])
    P.opening(b, {3: {"_type": K.AURA, "cast": K.SELF | K.TEAM, "adds": []}}.get, B.RULES, random.Random(0), lambda sid: [{**Q.make(Q.END, []), "key": "k"}])
    assert [t["src"] for u in b["units"].values() for t in u["triggers"]] == [[0, 1], [0, 1]]


def test_nothing_from_a_skill_that_only_reaches_foes():
    me = unit(S.PLAYER, (0, 0))
    me["passives"] = [1]
    b = battle([me], [unit(S.ENEMY, (9, 9))])
    P.opening(b, {1: {"_type": K.PASSIVE, "cast": K.FOE, "adds": []}}.get, B.RULES, random.Random(0), lambda sid: [{**Q.make(Q.END, []), "key": "k"}])
    assert all(u["triggers"] == [] for u in b["units"].values())


def test_the_bonus_goes_with_a_reflection_used_up():
    trigger, = given("4.通常攻撃/クラフト命中時は45%の確率で次の効果「無想状態」を獲得する。\n・AGL+30%\n・敵の攻撃を1回反射する追加効果を得る")
    (_, shield), (_, bonus) = trigger["gives"]
    assert (shield["case"], shield["cap"], bonus["case"], bonus["bound"]) == (769, 1, 530, shield["id"])
