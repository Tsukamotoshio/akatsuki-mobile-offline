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
from server.tests.test_battle_skill import battle, turn, unit      # noqa: E402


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
    ("4.Sクラフトを使用する度に、下記の効果を得る。\na.クリティカルダメージ+35%/3ターン\nb.ステルス/3ターン", [(Q.USE, 100, [(Q.ME, M.CRITICAL, 3, 35), (Q.ME, M.INVISIBLE, 3, 1)])]),
    ("1.アーツを使用すると、自分に次の効果を獲得する。\n・クラフト/アーツダメージ+70%/2ターン\n・EP+15", [(Q.USE, 100, [(Q.ME, M.BY_TYPE, 2, 0, 6, 70, 70), (Q.ME, E.GAIN_EP, 1, 15)])]),
    ("2.戦闘不能になった場合、敵全体に被ダメージ+15%/5ターンの効果を付与するとともに戦場の味方全員に被ダメージ-15%/5ターン効果を付与する。", [(Q.FALL, 100, [(Q.FOES, 707, 5, 1, 15), (Q.TEAM, 706, 5, 1, 15)])]),
    ("3.「落葉・極」を使用して敵を戦闘不能にすると、30%の確率で味方全員のクリティカルダメージ+100％/2ターンを獲得する。", [(Q.KILL, 30, [(Q.TEAM, M.CRITICAL, 2, 100)])]),
    ("8.アーツを使用して敵にダメージを与えた時、敵の戦闘不能回避効果を解除する。", [(Q.HIT, 100, [(Q.FOE, "cure")])]),
    ("5.魔法攻撃を受けて戦闘不能回避効果を発動した場合、AT DOWN無効/1ターンと戦闘不能回避2回/3ターンの効果を得る。", [(Q.SAVED, 100, [(Q.ME, "immune", 1), (Q.ME, M.UNDYING, 3, 2)])]),
    ("4.CPが100以上、150未満の場合、攻撃クラフトダメージ+15%", [(Q.WHILE, 100, [(Q.ME, M.BY_TYPE, 0, 0, 2, 15, 15)])]),
    ("5.EPが100%の時、「緋の領域」/1回、戦闘不能回避1回を獲得する。（何度でも獲得可能、EPが100%未満になった場合も効果は継続します）", [(Q.WHILE, 100, [(Q.ME, 768, 0, 1), (Q.ME, M.UNDYING, 0, 1)])]),
    ("1.HPが90%以上の時、戦闘不能になる寸前にHPが1で止まる効果を得る。（何度でも発動が可能）", [(Q.WHILE, 100, [(Q.ME, M.UNDYING, 0)])]),
    ("1.毎ターンの行動終了時にCPが70未満の場合、CP+20", [(Q.END, 100, [(Q.ME, E.GAIN_CP, 1, 20)])]),
    ("4.アーツを使用する時、30%の確率でシールド貫通", [(Q.STRIKE, 30, [(Q.ME, M.PIERCING)])]),
    ("5.攻撃クラフトを使用する時、敵の被ダメージ減少効果の20%分を無視してダメージを与えるとともに自身にCP+20", [(Q.STRIKE, 100, [(Q.ME, M.IGNORE, 20)]), (Q.USE, 100, [(Q.ME, E.GAIN_CP, 1, 20)])]),
    ("2.通常攻撃/クラフトを使用して敵にダメージを与えた時、敵がノックバックしない。", [(Q.STRIKE, 100, [(Q.ME, M.FIRM, 1)])]),
    ("6.攻撃クラフトを使用して敵にダメージを与える時、敵1体に最大で連撃ダメージを2回発生させる。（連撃ダメージは敵の被ダメージ減少効果を無視し、AGL×5000%の固定ダメージを与えるとともに敵のCP-10）", [(Q.HIT, 100, [(Q.FOE, E.EXTRA, 13, 5000, 2, 10, 0, 1)])]),
    ("4.アーツを使用して敵にダメージを与えると、最大で3体の敵に多段アーツダメージを1回与える。（多段アーツダメージは、「MAX EPx5」の固定ダメージを与える）", [(Q.HIT, 100, [(Q.FOE, E.EXTRA, 4, 500, 1, 0, 0, 3)])]),
    ("3.敵の攻撃により戦闘不能にされた場合、1回だけ戦場の敵全体に地属性の追撃ダメージを1回発生させる。（追撃ダメージは通常攻撃の200%になり、CPは通常加算されるとともに敵はCP-30）", [(Q.FALL, 100, [(Q.FOES, E.EXTRA, 0, 200, 1, 30, 1, 0), (Q.ME, E.STRIKE_CP)])]),
    ("5.クラフトを使用する時、30%の確率で戦場の味方全体を蘇生、状態異常/能力低下を解除、さらにHP+50%、CP+20を付与する。", [(Q.USE, 30, [(Q.TEAM, E.REVIVE, 2, 0, 1, 0, 1, 0), (Q.TEAM, "cure"), (Q.TEAM, E.GAIN_HP, 2, 50), (Q.TEAM, E.GAIN_CP, 1, 20)])])])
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
    assert (limits["need"], limits["kinds"], limits["power"], limits["times"]) == ([["hp", True, "以下", 30]], [K.CRAFT], True, 1)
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
        self.rows = {"skill": {"_id": 5, "_type": K.PASSIVE, "_skillGroup": 5, "_note1": 1}, "text_jp": {"_text": "補助クラフト（Passive）：自身\n" + text}}

    def row(self, table, rid):
        return self.rows.get(table)

    def table(self, name):
        return {i: {"_iconId": int(case not in NO_ICON), "_case": case, "_event": 0, "_excludingGroupId": 0} for i, case in enumerate(CASES, 1)} if name == "status" else {5: self.rows["skill"]}


NO_ICON = (695, 513, 515)
CASES = [c for c in sorted(ST.ATTACHED) for _ in range(3)] + [ST.BASIC] * 5 + [E.REVIVE]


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
    """「X」/3ターン 后面的 A. B. 是 X 的内容：数值跟着给，带时机的由载体带着；不能变成自己一直有的。"""
    text = "8.クラフトを使用する時、戦場の敵全体に次の効果「鬼謀」/3ターンを付与する。\nA.被ダメージ+20%\nB.行動終了時、自身のCP-30"
    item, = N.items(text)
    (when, _, effects), = N.parse(item)[0]
    assert (when, [(x["to"], x["case"], x["params"][0]) for x in effects]) == (Q.USE, [(Q.FOES, 707, 3), (Q.FOES, "carrier", 3)])
    assert N.items("補助クラフト（Passive）：敵全体\n戦闘開始時、「エアー」/1ターンを付与\n・行動終了時、CP-10")[0].count("\n") == 1
    assert len(N.items("A.行動終了時、CP+10\nB.行動終了時、HP+5%")) == 2


def test_lines_under_an_unread_line_are_dropped_too():
    found, missed = N.parse("7.敵にダメージを与えると、次の効果を得る。\n・STR+10%\n・防御が成功した場合、次の効果を付与する。\n　・クリティカルダメージ+50%/2ターン\n・DEF+10%")
    assert [x["case"] for x in found[0][2]] == [516, 518] and len(missed) == 1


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


# ---- 看条件的、贯穿、追加伤害、复活 ----
def again(b):
    """再轮到我方打一下。"""
    b["line"], b["ready"] = [[0, 0], [1, 50]], True
    strike(b)


@pytest.mark.parametrize("word, alive", [("この戦闘不能回避を発動する時", False), ("物理攻撃を受けて、戦闘不能回避効果を発動した場合", True)])
def test_a_spare_life_is_given_back_once_unless_tied_to_a_kind_of_attack(word, alive):
    """「この戦闘不能回避を発動する時、1回を獲得する」：补的那一层用掉时不再补；限定攻击类型的一直接得上。"""
    b = fight(miss=False)
    foe = b["units"][1]
    foe["triggers"] = [dict(t, src=None) for t in given("1.戦闘開始時、戦闘不能回避1回/4ターンを獲得する。%s、戦闘不能回避1回/4ターンを獲得する。" % word)]
    ST.attach(foe, {**N.plain(M.UNDYING, (4,)), "id": 8, "cap": 1})
    foe["hp"] = 1
    strike(b)
    assert foe["hp"] == 1 and [s["case"] for s in foe["status"]] == [M.UNDYING]
    again(b)
    assert foe["hp"] == 1
    if alive:
        again(b)
    assert [s["case"] for s in foe["status"]] == [M.UNDYING] * alive
    if not alive:
        again(b)
        assert foe["hp"] == 0


def test_two_ways_of_giving_a_spare_life_back_do_not_feed_each_other():
    b = fight(miss=False)
    foe = b["units"][1]
    foe["triggers"] = [dict(given("1.%s、戦闘不能回避1回/%dターンを獲得する。" % (when, n))[0], src=None) for when, n in (("戦闘不能回避を発動する時", 4), ("戦闘不能を回避した時", 5))]
    ST.attach(foe, {**N.plain(M.UNDYING, (4,)), "id": 8, "cap": 1})
    foe["hp"] = 1
    strike(b)
    assert foe["hp"] == 1
    for _ in range(3):
        if foe["hp"] > 0:
            again(b)
    assert foe["hp"] == 0


def test_a_spare_life_from_a_craft_also_comes_with_its_give_back():
    found = given("1.戦闘開始時/クラフトを使用する時、戦闘不能回避1回/4ターンを獲得する。この戦闘不能回避を発動する時、戦闘不能回避1回/4ターンを獲得する。")
    assert [(t["when"], [("last" in add) for _, add in t["gives"]]) for t in found] == [(Q.USE, [False]), (Q.SAVED, [True])]


def test_a_bonus_only_while_the_condition_holds():
    b = fight(miss=False)
    me = b["units"][0]
    me["triggers"], me["cp"] = given("4.HPが50%以上の時、次の効果を発動する。\n・STR+10%\n・DEF+10%"), 0
    strike(b)
    assert sorted(s["case"] for s in me["status"]) == [516, 518]
    before = list(me["status"])
    again(b)
    assert me["status"] == before                                  # 一直满足的不重给
    me["hp"] = 1
    again(b)
    assert me["status"] == []
    me["hp"] = me["attrs"][S.MAX_HP]
    again(b)
    assert len(me["status"]) == 2


def test_what_stays_after_the_condition_ends():
    b = fight(miss=False)
    me = b["units"][0]
    me["triggers"], me["hp"] = given("3.HPが25%以下になると、戦闘終了まで次の効果「麗刃状態」を発動する。\n・SPD+25%"), 1
    strike(b)
    me["hp"] = me["attrs"][S.MAX_HP]
    again(b)
    assert [s["case"] for s in me["status"]] == [524]


def test_conditions_met_at_the_start():
    me = unit(S.PLAYER, (0, 0))
    me["passives"] = [1]
    b = battle([me], [unit(S.ENEMY, (9, 9))])
    P.opening(b, {1: {"_type": K.PASSIVE, "cast": K.SELF, "adds": []}}.get, B.RULES, random.Random(0), lambda sid: given("1.HPが90%以上の時、SPD+10%\n") + given("2.CPが100以上の場合、STR+10%"))
    assert [s["case"] for s in b["units"][0]["status"]] == [524]


def test_the_top_up_does_not_follow_a_hand_that_spent_it():
    """「CPがN以上からN未満になった場合は付与されません」。"""
    text = "4.CPが100未満の場合、CP+10（行動終了時にCPが100以上から100未満になった場合は付与されません）"
    b, plain = fight(miss=False), fight(miss=False)
    b["units"][0]["triggers"] = given(text)
    strike(b), strike(plain)                                       # 100 开始，花掉一些
    assert b["units"][0]["cp"] == plain["units"][0]["cp"] < 100
    again(b), again(plain)
    assert b["units"][0]["cp"] == plain["units"][0]["cp"] + 10


def test_piercing_and_ignoring_the_reduction():
    def loss(text, **more):
        b = fight(miss=False)
        for case, params, cap in ((768, (0,), 1), (706, (0, 1, 50), 0)):
            if case in more["has"]:
                ST.attach(b["units"][1], N._add(Design(""), {"case": case, "params": params, "cases": [], "cap": cap, "odds": 100, "stack": 0, "keep": False}, "x"))
        b["units"][0]["triggers"] = given(text) if text else []
        strike(b)
        return b["units"][1]["attrs"][S.MAX_HP] - b["units"][1]["hp"]

    assert loss("", has=[768]) == loss("1.アーツを使用する時、シールド貫通", has=[768]) == 0
    assert loss("1.クラフトを使用する時、シールド貫通", has=[768]) == loss("", has=[]) > 0
    assert loss("1.アーツ/クラフト攻撃時、A-リフレクト/アーツ無効を無視する", has=[768]) == 0
    whole = loss("1.攻撃クラフトを使用する時、敵の被ダメージ減少効果の100%分を無視してダメージを与える。", has=[706])
    assert loss("", has=[706]) < whole == loss("", has=[])


def test_extra_damage():
    text = "1.クラフトを使用して敵にダメージを与えると、敵1体に連撃ダメージを2回発生させる。（連撃ダメージは敵の被ダメージ減少効果を無視し、DEF×10%の固定ダメージを与えるとともに敵はCP-5）"
    plain, more = fight(miss=False, cp=50), fire(text, cp=50)
    each = more["units"][0]["attrs"][7] // 10
    assert each > 0 and plain["units"][1]["cp"] == 50
    strike(plain)
    assert more["units"][1]["hp"] == plain["units"][1]["hp"] - 2 * each and more["units"][1]["cp"] == plain["units"][1]["cp"] - 10
    gain = fire("1.クラフトを使用して敵にダメージを与えると、風属性の追加ダメージを最大2回まで発生させる。（追加ダメージは通常攻撃の60%になり、CPは通常加算となる。）")
    assert gain["units"][1]["hp"] < plain["units"][1]["hp"] and gain["units"][0]["cp"] == plain["units"][0]["cp"] + 2 * B.RULES["cp"]


def test_the_fallen_get_up():
    b = fight(miss=False)
    for order in (2, 3):
        b["units"][order] = {**unit(S.PLAYER if order == 2 else S.ENEMY, (5, 5)), "order": order, "hp": 0}
    b["units"][0]["triggers"] = given("5.クラフトを使用する時、戦場の味方全体を蘇生、さらにHP+50%。")
    attacks, ticks = strike(b)
    ally = b["units"][2]
    assert abs(ally["hp"] - ally["attrs"][S.MAX_HP] // 2) <= 1 and 2 in [o for o, _ in b["line"]] and b["units"][3]["hp"] == 0
    shown = next(x["attackees_info"]["2"] for x in ticks if "2" in x["attackees_info"])
    assert shown["diff_hp"] == ally["hp"] and len(shown["status"]) == 1


def test_a_shield_the_table_already_pierces():
    design = Design("1.クラフトを使用する時、シールド貫通")
    assert len(N.read(design, 5)) == 1
    design = Design("1.クラフトを使用する時、シールド貫通")
    design.rows["skill"].update({"_add1": 1, "_add1_replace": True, "_add1_param": [0, 0, 30, 0, 0, 0]})
    design.rows["status"] = {"_id": 1, "_case": M.PIERCE, "_excludingGroupId": 0, "_event": 0, "_eventCounterCap": 0}
    assert N.read(design, 5) == []


def test_a_death_under_an_unread_letter_does_not_reach_our_side():
    text = "6.クラフトを使用する時、戦場の味方全体が次の効果「時の領域」1回/3ターンを獲得する。\nA.攻撃クラフトを使用する時、対象の敵に不思議な効果を付与する。\n・戦闘不能回避効果を解除\n・100%の確率で即死\nB.STR+10%"
    (_, _, effects), = N.parse(N.items(text)[0])[0]
    assert [x["case"] for x in effects] == [768, 516]
    assert N.parse("1.クラフトを使用する時、戦場の味方全体が次の効果を得る。\n・即死")[0] == []


def test_lines_for_everyone_but_the_holder():
    (_, _, effects), = N.parse("6.「技」を使用すると、自身以外の戦場にいる味方全体に次の効果「X」/6ターンを付与する。\n・ダメージ+20%")[0]
    assert [x["to"] for x in effects] == [Q.MATES]


def buff(case, sid, *params, src=None):
    return {**N._add(Design(""), {"case": case, "params": params, "cases": [], "cap": 0, "odds": 100, "stack": 0, "keep": False}, "x"), "id": sid}


def test_a_condition_bonus_that_shares_an_id_with_another():
    b = fight(miss=False)
    me = b["units"][0]
    (_, add), = given("8.HPが60%以上の場合、SPD+20%")[0]["gives"]
    me["passives"], me["triggers"] = [1], given("8.HPが60%以上の場合、SPD+20%")
    skills = {1: {"_type": K.PASSIVE, "cast": K.SELF, "adds": [buff(524, add["id"], 0, 1, 1)]}}
    P.opening(b, skills.get, B.RULES, random.Random(0))
    b["line"], b["ready"] = [[0, 0], [1, 50]], True
    assert [s["params"][2] for s in me["status"]] == [20]
    me["hp"] = 1
    t, _ = turn(b)
    plain = t.skill
    t.skill = lambda sid: skills.get(sid) or plain(sid)
    t.wait()
    assert [s["params"][2] for s in me["status"]] == [1]           # 收回后，被它顶掉的回来


def test_a_condition_bonus_comes_back_after_a_stronger_one_runs_out():
    b = fight(miss=False)
    me = b["units"][0]
    me["triggers"] = given("8.HPが1%以上の場合、SPD+20%")
    strike(b)
    ST.attach(me, buff(524, me["status"][0]["id"], 1, 2, 50))
    again(b)
    assert [s["params"][:3] for s in me["status"]] == [[0, 2, 20]]


def test_conditions_see_what_the_opening_gives():
    me = unit(S.PLAYER, (0, 0), cp=50)
    me["passives"] = [1]
    b = battle([me], [unit(S.ENEMY, (9, 9))])
    P.opening(b, {1: {"_type": K.PASSIVE, "cast": K.SELF, "adds": [buff(E.GAIN_CP, 0, 1, 60)]}}.get, B.RULES, random.Random(0), lambda sid: given("1.CPが100以上の場合、STR+10%"))
    assert b["units"][0]["cp"] == 110 and [s["case"] for s in b["units"][0]["status"]] == [516]


def test_no_cp_for_extra_hits_that_never_came():
    tail = "（追撃ダメージは通常攻撃の60%になり、CPは通常加算される）"
    b, plain = (fire(text, hp=1) for text in ("1.クラフトを使用して敵にダメージを与えると、追撃ダメージを3回発生させる。" + tail, "1.アーツを使用する時、CP+1"))
    assert b["units"][1]["hp"] == 0 and b["units"][0]["cp"] == plain["units"][0]["cp"]


def test_the_number_in_the_remark():
    when, limits, _ = N.parse("1.毎ターンの行動終了時にCPが50未満の場合、CP+20\n※行動終了時にCPが70以上から70未満になった場合は付与されません")[0][0]
    assert (when, limits["need"], limits["settled"]) == (Q.END, [["cp", False, "未満", 50]], [["cp", False, "未満", 70]])


# ---- 有名字的状态 ----

FURY = "1.クラフトを使用する時、戦場の味方全体に次の効果「狂気」/3ターンを付与する。\n・STR+10%\n・行動終了時、CP+7\n・「狂気」を発動中にクラフトを使用すると、「狂気」/2ターンを得る。"


def test_a_named_status_carries_its_own_triggers():
    b = fire(FURY)
    me = b["units"][0]
    carrier, strong = me["status"]
    assert (carrier["case"], carrier["params"][0], strong["case"], strong["bound"]) == (ST.BASIC, 3, 516, carrier["id"])
    me["status"] = json.loads(json.dumps(me["status"]))             # 续战
    cp = me["cp"]
    me["triggers"] = []
    for s in me["status"]:
        s["tick"] = 2
    again(b)                                                       # 发动中再用战技：从头算 2 回合
    assert [(s["params"][0], s["tick"]) for s in me["status"]] == [(2, 0), (2, 0)]
    plain = fight(miss=False, cp=0)
    plain["units"][0]["cp"] = cp
    strike(plain)
    assert me["cp"] == plain["units"][0]["cp"] + 7
    ST.remove(me, lambda s: s["case"] == ST.BASIC)
    assert me["status"] == []


def test_a_named_status_on_a_foe_that_shakes_it_off():
    b = fire("1.クラフトを使用して敵にダメージを与えると、「凍え」/3ターンを付与する。\n・SPD-10%\n・行動終了時、CP-10\n・被ダメージ時、「凍え」を解除する")
    foe = b["units"][1]
    assert [s["case"] for s in foe["status"]] == [ST.BASIC, 525]   # 挂上它的那一下不算
    again(b)
    assert foe["status"] == []


def test_only_the_name_is_written():
    """内容写在同一个技能的另一条里。"""
    text = "1.戦闘開始時、次の効果「羅刹」/3ターンを獲得する。\n・STR+10%\n・行動終了時、CP+5\n2.アーツを使用する時、「羅刹」/2ターンを獲得する。"
    start, use = given(text)
    assert (start["when"], [a["case"] for _, a in start["gives"]]) == (Q.START, [ST.BASIC])      # 数值表里已经给了
    assert (use["when"], [(a["case"], a["params"][0], len(a.get("holds", ()))) for _, a in use["gives"]]) == (Q.USE, [(ST.BASIC, 2, 1), (516, 2, 0)])


def test_the_opening_gives_the_carrier():
    me = unit(S.PLAYER, (0, 0))
    me["passives"] = [1]
    b = battle([me], [unit(S.ENEMY, (9, 9))])
    P.opening(b, {1: {"_type": K.PASSIVE, "cast": K.SELF, "adds": []}}.get, B.RULES, random.Random(0), lambda sid: given("1.戦闘開始時、次の効果「羅刹」/3ターンを獲得する。\n・行動終了時、CP+5"))
    assert [(s["case"], s["params"][0]) for s in b["units"][0]["status"]] == [(ST.BASIC, 3)]


@pytest.mark.parametrize("text, expect", [
    ("1.アーツを使用する時、敵全体に「水属性有効率+20%」/3ターンを付与する。", (Q.FOES, 542 + 2, (3, 1, 20))),
    ("1.行動終了時、戦場の敵全体にCP獲得無効/1ターン", (Q.FOES, "ban", (1,))),
    ("1.アーツを使用する時、敵のCP回復手段を無効/2ターン", (Q.FOE, "ban", (2,)))])
def test_rates_and_bans(text, expect):
    (_, _, (effect,)), = N.parse(text)[0]
    assert (effect["to"], effect["case"], effect["params"]) == expect


def test_no_cp_while_banned():
    b = fire("1.クラフトを使用する時、敵全体にCP獲得無効/3ターン", cp=0)
    assert b["units"][1]["status"] and b["units"][1]["cp"] > 0     # 挨打在前
    b["units"][1]["cp"] = 0
    again(b)
    assert b["units"][1]["cp"] == 0


def test_fewer_extra_hits():
    text = "1.クラフトを使用して敵にダメージを与えると、敵に連撃ダメージを3回発生させる。（連撃ダメージは、DEF×10%の固定ダメージを与える）"
    def loss(fewer):
        b = fight(miss=False)
        b["units"][0]["triggers"] = given(text) + [Q.make(Q.COMBO, [(Q.ME, N.plain(M.FEWER, (fewer,)))])] * bool(fewer)
        strike(b)
        return b["units"][1]["attrs"][S.MAX_HP] - b["units"][1]["hp"]
    one = (loss(0) - loss(3)) / 3
    assert one > 0 and loss(2) == loss(3) + one
    trigger, = given("1.クラフトを使用して敵にダメージを与えると、敵に「X」/2ターンを付与する。\n・連撃効果または多段アーツダメージ効果を持つキャラクターは連撃・多段攻撃回数が2回減少する。")
    (to, carrier), = trigger["gives"]
    assert to == Q.FOE and carrier["holds"][0]["when"] == Q.COMBO and carrier["holds"][0]["gives"][0][1]["params"][0] == 2


def test_two_timings_in_one_sentence():
    found, _ = N.parse("6.通常攻撃/クラフト使用時/被ダメージ時/攻撃回避時、次の効果「心眼」/2ターンを得る。\n・AGL+10%")
    assert [when for when, _, _ in found] == [Q.USE, Q.HURT, Q.EVADE]


def test_a_list_that_belongs_to_the_line_above():
    """「・」下面的「-」是另一个状态的内容，各是各的。"""
    trigger, = given("1.クラフトを使用する時、次の効果「羅刹」/2ターンを獲得する。\n・「羅刹」発動中にクラフトを使用すると、次の効果「黄金」/1ターンを獲得する。\n　-アーツを使用する時、CP+5\n　-攻撃クラフトダメージ+100%")
    (_, carrier), = trigger["gives"]
    inner, = carrier["holds"]
    assert inner["during"] == carrier["id"]
    assert [(to, a["case"], a["params"][0], len(a.get("holds", ()))) for to, a in inner["gives"]] == [(Q.ME, ST.BASIC, 1, 1), (Q.ME, M.BY_TYPE, 1, 0)]


@pytest.mark.parametrize("line, expect", [
    ("攻撃クラフト/アーツを使用時、敵に与えるダメージが50%上昇", [(Q.ME, M.BY_TYPE, [1, 0, 6, 50, 50, 0])]),
    ("水属性攻撃アーツを使用する時、アーツダメージ+60%", [(Q.ME, ST.BASIC, [1, 0, 0, 0, 0, 0])])])
def test_a_bonus_for_some_moves_is_not_piled_up(line, expect):
    found = given("1.戦闘開始時、次の効果「狂撃」/1ターンを発動する。\n・" + line)
    assert [(to, a["case"], a["params"]) for t in found for to, a in t["gives"]] == expect


def test_the_enemy_of_the_one_who_cast_it():
    trigger, = given("1.行動終了時、戦場の敵全体に次の効果「逢魔時」/4ターンを付与する。\n・行動終了時、戦場の敵全体がCP-15")
    (to, carrier), = trigger["gives"]
    assert (to, [x[0] for x in carrier["holds"][0]["gives"]]) == (Q.FOES, [Q.TEAM])


def test_several_names_at_once():
    text = "1.「メガトン」が命中した時、敵に次の効果「α」/2ターンを付与する。\n・行動終了時、CP-5\n2.「スレッジ」が命中した時、敵に次の効果「β」/2ターンを付与する。\n・行動終了時、CP-10\n3.「ギガント」が命中した時、敵に次の効果「α」、「β」/2ターンを付与する。\n※状態異常として解除が可能です。"
    found = given(text)
    lost = [a["holds"][0]["gives"][0][1]["params"][1] for t in found for _, a in t["gives"]]
    assert lost == [5, 10, 5, 10] and [a["id"] for t in found for _, a in t["gives"]][:2] == [a["id"] for t in found for _, a in t["gives"]][2:]


def open_with(text, cast=K.SELF):
    me, foe = unit(S.PLAYER, (0, 0)), unit(S.ENEMY, (1, 0))
    me["passives"] = [1]
    b = battle([me], [foe])
    P.opening(b, {1: {"_type": K.PASSIVE, "cast": cast, "adds": []}}.get, B.RULES, random.Random(0), lambda sid: given(text))
    return b["units"]


def test_an_opening_status_meant_for_the_foes():
    """没写「敵」，表里却是给敌人的。"""
    ours, theirs = open_with("1.戦闘開始時、次の効果「劣等」/2ターンを付与する。\n・行動終了時、CP-5", K.FOE).values()
    assert ours["status"] == [] and [s["case"] for s in theirs["status"]] == [ST.BASIC]


@pytest.mark.parametrize("text", ["1.戦闘開始時、「羅刹」/2ターンを解除/無効\n2.アーツを使用する時、次の効果「羅刹」/2ターンを獲得する。\n・行動終了時、CP+5",
                                  "1.戦闘開始時、戦闘不能回避1回を得る。この戦闘不能回避を発動した時、次の効果「羅刹」/2ターンを獲得する。\n・行動終了時、CP+5"])
def test_not_given_at_the_start(text):
    assert Q.START not in [t["when"] for t in given(text)] and given(text)


def test_everything_goes_with_the_shield():
    me = unit(S.PLAYER, (0, 0))
    for sid, case, bound in ((1, 768, 0), (2, ST.BASIC, 1), (3, 516, 2)):
        ST.attach(me, {**N.plain(case, (0, 2, 10)), "id": sid, "bound": bound, "cap": case == 768, "holds": []})
    assert len(me["status"]) == 3
    ST.use(me, me["status"][0])
    assert me["status"] == []


def ending(turns, remark=""):
    """带着「行動終了時、CP+7」的状态，几手之后一共得到多少 CP。"""
    b = fight(miss=False, cp=0)
    me = b["units"][0]
    me["triggers"] = [dict(t, src=None, times=1) for t in given("1.クラフトを使用する時、次の効果「羅刹」/%dターンを獲得する。\n・行動終了時、CP+7%s" % (turns, remark))]
    plain = fight(miss=False, cp=0)
    for n in range(4):
        (again if n else strike)(b)
        (again if n else strike)(plain)
    return me["cp"] - plain["units"][0]["cp"]


def test_the_last_turn_counts():
    assert ending(1) == 14 and ending(2) == 21                     # 得到的那一手也算
    assert ending(2, "\n※「羅刹」を付与したターンはCP+7の効果を得られません") == 14


def test_one_step_at_a_time():
    b = fire("1.被ダメージ時、次の効果「甲」/3ターンを獲得する。\n・行動終了時、CP+1\n2.「甲」を発動中に被ダメージ時、次の効果「乙」/3ターンを獲得する。\n・行動終了時、CP+1", hurt=True)
    foe = b["units"][1]
    assert len(foe["status"]) == 1
    again(b)
    assert len(foe["status"]) == 2


def test_the_old_one_does_not_shorten_the_new_one():
    """剩下的比说好的多，不会变少。"""
    b = fire("1.クラフトを使用する時、次の効果「氷」/3ターンを獲得する。\n・「氷」を発動中にクラフトを使用すると、「氷」/2ターンを獲得する。")
    again(b)
    assert [s["params"][0] for s in b["units"][0]["status"]] == [3]


def test_a_condition_inside_a_status_ends_with_it():
    trigger, = given("1.アーツを使用する時、次の効果「闘気」/2ターンを獲得する。\n・HPが50%以上の時、STR+30%")
    (_, carrier), = trigger["gives"]
    (_, strong), = carrier["holds"][0]["gives"]
    assert (carrier["holds"][0]["when"], strong["bound"]) == (Q.WHILE, carrier["id"])


def test_several_names_dispelled_together():
    found = given("1.アーツを使用する時、次の効果「甲」、「乙」/2ターンを獲得する。\n2.「甲」/2ターンを獲得する。\n3.攻撃クラフトを使用して敵にダメージを与えると、敵の「甲」、「乙」を解除する。\n4.被ダメージ時、「甲」/1ターンを獲得する")
    assert [a["case"] for t in found if t["when"] == Q.HIT for _, a in t["gives"]].count(E.DISPEL) == 2


def test_a_bonus_for_some_moves_goes_where_the_status_goes():
    trigger, = given("1.行動終了時、敵全体に次の効果「呪」/2ターンを付与する。\n・アーツを使用する時、ダメージ-30%")
    assert [(to, a["case"]) for to, a in trigger["gives"]] == [(Q.FOES, M.BY_TYPE)]


@pytest.mark.parametrize("one, two", ["12", "AB"])
def test_contents_numbered_under_an_unnumbered_line(one, two):
    trigger, = given("行動終了時、次の効果「アピール」/1ターンを獲得する。\n%s.STR+10%%\n%s.アーツを使用する時、CP+20" % (one, two))
    assert [(a["case"], len(a.get("holds", ()))) for _, a in trigger["gives"]] == [(ST.BASIC, 1), (516, 0)]


def test_the_other_line_break():
    text = "1.クラフトを使用する時、次の効果「羅刹」/2ターンを獲得する。\n・STR+10%\n・行動終了時、CP+5\n※重複しません。"
    assert N.items(text.replace("\n", "\r\n")) == N.items(text)


def test_a_cure_is_not_the_ailment():
    trigger, = given("1.クラフトを使用すると、次の効果「盾」/1ターンを発動する。\n・STR+10%\n・「状態異常：炎傷」と「劫炎状態」を解除")
    assert [(to, a["case"]) for to, a in trigger["gives"]] == [(Q.ME, 516)]


def ruled(*notes):
    """两个敌人对一个我方，带着战斗规则开战。notes：(哪一方, 句子, [指挥的敌人])。"""
    b = battle([unit(S.PLAYER, (0, 0))], [unit(S.ENEMY, (1, 0)), unit(S.ENEMY, (2, 0))])
    for i, (side, text, leaders) in enumerate(notes):
        N.attach(Design(""), b, side, text, "rule-%d" % i, leaders)
    P.opening(b, {}.get, B.RULES, random.Random(0))
    return b, *b["units"].values()


def test_a_battle_rule_is_carried_by_the_whole_side():
    b, me, *foes = ruled((S.ENEMY, "ダメージ+25%", []), (S.PLAYER, "行動終了時、敵全体にAT+20", []))
    assert [[s["case"] for s in u["status"]] for u in (me, *foes)] == [[], [M.BY_TYPE], [M.BY_TYPE]]
    assert [[t["when"] for t in u["triggers"]] for u in (me, *foes)] == [[Q.END], [], []]


def test_a_battle_rule_ends_when_its_leader_falls():
    b, me, leader, other = ruled((S.ENEMY, "ダメージ+25%", [0]), (S.ENEMY, "ダメージを受けた時、CP+15", [0]))
    assert [s["case"] for u in (leader, other) for s in u["status"]] == [M.BY_TYPE] * 2
    assert other["triggers"][0]["src"] == [leader["order"]]
    S.change(leader, hp=-leader["hp"])
    P.rejoin(b, {}.get, set(), set(), B.RULES, random.Random(0))
    assert other["status"] == []


@pytest.mark.parametrize("text, expect", [("敵にダメージを与えた時、20%の確率でアーツ駆動解除", [(Q.HIT, 20, [(Q.FOE, ST.INTERRUPT, 0)])]),
                                          ("ダメージを受けた時、アーツ駆動解除を無効化", [(Q.HURT, 100, [(Q.ME, "immune", 0)])])])
def test_breaking_a_spell_and_being_immune_to_it(text, expect):
    assert brief(text) == expect


def lasting(text):
    """不带时机的一句，每项都能一直挂着。"""
    found = N.scan(text, Q.ME)
    return bool(found) and all(P._stays(add) for _, add in N._gives(Design(""), found, "x"))


def test_healing_the_foes_that_were_not_hit():
    b = battle([unit(S.PLAYER, (0, 0))], [unit(S.ENEMY, (1, 0)), unit(S.ENEMY, (2, 0))])
    (when, limits, [effect]), = N.parse("敵にダメージを与えた時、対象以外の敵全体にHP+20%")[0]
    me, hit, other = b["units"].values()
    assert (when, effect["to"], effect["case"]) == (Q.HIT, Q.OTHERS, E.GAIN_HP) and Q.targets(b, me, Q.OTHERS, [hit]) == [other]


def test_what_ones_own_side_costs_leaves_one_hp():
    b, me, foe, _ = ruled((S.PLAYER, "行動終了時、戦場の味方全体にHP-15%", []))
    me["hp"] = 1
    turn(b)[0].wait()
    assert me["hp"] == 1


def test_every_tower_rule_can_be_read():
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "rules", "tower_effects.json")
    with open(path, encoding="utf-8") as f:
        texts = [text for rule in json.load(f)["effects"] for text in rule["notes"]]
    assert [text for text in texts if N.parse(text)[1] or not (N.parse(text)[0] or lasting(text))] == []
