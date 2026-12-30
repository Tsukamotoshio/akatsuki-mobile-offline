"""少见的写法、护盾是哪种領域、挂在别人身上的状态。例句照游戏内文本，不读导出数据。"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.battle import effect as E                    # noqa: E402
from server.services.battle import modifier as M                  # noqa: E402
from server.services.battle import note as N                      # noqa: E402
from server.services.battle import state as S                     # noqa: E402
from server.services.battle import status as ST                   # noqa: E402
from server.services.battle import trigger as Q                   # noqa: E402
from server.services.battle import wording as W                   # noqa: E402
from server.tests import test_battle_turn as B                    # noqa: E402
from server.tests.test_battle_master import fight, strike          # noqa: E402
from server.tests.test_battle_note import given                    # noqa: E402
from server.tests.test_battle_skill import battle, turn, unit      # noqa: E402

FULL = 768                                                         # 完全防御


def shielded(place, cap=3):
    return {**N.plain(FULL, [0, cap]), "id": 77, "cap": cap, "domain": place}


def carrying(texts, foe=(), **more):
    """我方带着 texts 这些被动去打一个敌人，敌人身上有 foe 这些状态。"""
    b = fight(miss=False, **more)
    for add in foe:
        ST.attach(b["units"][1], add, 1)
    b["units"][0]["triggers"] = [dict(t, src=None) for text in texts for t in given(text)]
    return b


@pytest.mark.parametrize("text, expect", [
    ("シールド、水/火の領域", ["", "水", "火"]), ("水/火の聖域", ["水聖", "火聖"]), ("風の領域・EX", ["風"]), ("黒兎/魔導/我流の領域", ["黒兎", "魔導", "我流"])])
def test_which_shields_are_meant(text, expect):
    assert W.domains(text) == expect


@pytest.mark.parametrize("text, expect", [("次の効果「空の領域・EX」3回/3ターンを付与", "空"), ("「時の聖域」3回", "時聖"), ("次の効果「アリスシールド」2回", ""), ("完全防御2回", "")])
def test_which_shield_is_given(text, expect):
    assert W.domain(text) == expect


def test_names_of_what_can_dispel_it_are_not_effects():
    text = "1.行動終了時、戦場の敵全体に次の効果「断気」/1ターンを付与する。\n・SPD-40\n※「断気」は下記のクラフト効果で解除/無効が可能です。\n・次の一手・EX\n・「軍神」"
    assert N.items(text) == ["1.行動終了時、戦場の敵全体に次の効果「断気」/1ターンを付与する。\n・SPD-40"]


def test_the_effects_of_other_items():
    rows = ["1.行動終了時、次の効果\n・STR+10%", "2.戦闘開始時、\n・CP+5", "3.「剣」を使用すると、戦場の味方全体に上記1と2の効果を付与する。", "4.「盾」を使用すると、上記2点の効果を付与する。"]
    assert [x.split("\n")[1:] for x in W.upon(rows)[2:]] == [["・STR+10%", "・CP+5"]] * 2


def test_both_halves_of_furthermore():
    """开战那半句由表里给。"""
    head = "1.戦闘開始時から2ターンの間、次の効果「蒼刃」を発動する。さらに攻撃クラフトを使用して敵にダメージを与えた時、「蒼刃」/3ターンを発動する。   \n・被ダメージ-10%   \n・攻撃クラフトダメージ+20%"
    found, missed = N.parse(N.items(head)[0])
    assert missed == [] and [(when, sorted(str(x["case"]) for x in effects)) for when, _, effects in found] == [(Q.HIT, ["1068", "706"])]


def test_what_the_given_shield_does_belongs_to_it():
    (when, _, (shield, carrier)), = N.parse("『クレセントシェル・改』を使用後、完全防御/1回を得る。さらに、このクラフトで得た完全防御で敵からのダメージを防いだ時に、AT+15の効果を得る。")[0]
    assert (when, shield["case"], [(x[0], x[2][0]["case"]) for x in carrier["holds"]]) == (Q.USE, FULL, [(Q.GUARD, E.LOSE_DELAY)])


@pytest.mark.parametrize("place, through", [("水", True), ("風", False), ("", False)])
def test_only_the_listed_shields_are_pierced(place, through):
    b = carrying(["1.攻撃クラフトを使用する時、水/火の領域を貫通"], [shielded(place)])
    strike(b)
    assert (b["units"][1]["hp"] < b["units"][1]["attrs"][S.MAX_HP]) is through


def test_only_the_listed_shields_are_taken_off():
    foe = unit(S.ENEMY, (1, 0))
    ST.attach(foe, shielded("水"))
    (_, off), = given("1.攻撃クラフトを使用して敵にダメージを与えると、敵の火の領域を解除する。")[0]["gives"]
    assert ST.attach(foe, off) == []
    (_, off), = given("1.攻撃クラフトを使用して敵にダメージを与えると、敵の水の領域を解除する。")[0]["gives"]
    assert len(ST.attach(foe, off)) == 1 and foe["status"] == []


def test_a_shield_that_cannot_be_had_again():
    foe = unit(S.ENEMY, (1, 0))
    for _, add in given("1.敵にダメージを与えると、30%の確率で「シールド、地/水の領域」を解除、まだ、3ターンの間「シールド、地/水の領域」の効果を再獲得できない。")[0]["gives"]:
        ST.attach(foe, add)
    assert [ST.passes(foe, shielded(x)) for x in ("", "地", "水", "風")] == [0, 0, 0, 100]


def test_piercing_can_be_forbidden():
    b = carrying(["1.攻撃クラフトを使用する時、シールドを貫通"], [shielded("")])
    ST.attach(b["units"][0], {**N.plain(ST.BASIC, [2]), "id": 78, "blocks": [[0, M.PIERCE, 0]]}, 1)
    strike(b)
    assert b["units"][1]["hp"] == b["units"][1]["attrs"][S.MAX_HP]


def test_hitting_a_shield_counts_only_when_written():
    for text, cp in (("1.攻撃クラフトを使用して敵にダメージを与えると、敵のCP-30", 100), ("1.攻撃クラフトを使用した時、敵が防御に成功した場合、敵のCP-30", 70)):
        b = carrying([text], [shielded("")], cp=100)
        strike(b)
        assert b["units"][1]["cp"] == cp


def test_blocking_a_blow():
    b = carrying([], [shielded("")])
    b["units"][1]["triggers"] = [dict(t, src=None) for t in given("1.敵からのダメージを防いだ時、敵のCP-30")]
    cp = strike(b) and b["units"][0]["cp"]
    b = carrying([], [shielded("")])
    strike(b)
    assert b["units"][0]["cp"] - cp == 30


def test_the_one_who_gave_it_profits():
    b = carrying([])
    me, foe = b["units"][0], b["units"][1]
    (_, given_to), = [x for x in given("1.攻撃クラフトを使用して敵にダメージを与えると、敵に次の効果「撃断」/2ターンを付与する。\n・敵がクラフトを使用する時、味方のラウラ（衣装替え含む）が「水の領域」3回/3ターンを獲得する。")[0]["gives"] if "holds" in x[1]]
    ST.attach(foe, given_to, me["order"])
    held, = Q.held(foe)
    assert Q.source(foe, held) == me["order"] and [to for to, _ in held["gives"]] == [Q.GIVER]
    act, _ = turn(b)
    assert act._reached(foe, Q.GIVER, held["gives"][0][1], [], held) == [me]


def test_only_the_named_one_may_use_it():
    text = "1.行動終了時、味方全体に次の効果「旋風・EX」/1ターンを付与する。\n・回避率+25%\n・白ウサギ・フィーは攻撃クラフトを使用して敵にダメージを与えると、敵のCP-30"
    carrier = next(add for _, add in given(text)[0]["gives"] if "holds" in add)
    assert [t["mine"] for t in carrier["holds"]] == [True]
    left = []
    for src in (0, 5):
        b = carrying([], cp=100)
        ST.attach(b["units"][0], carrier, src)
        strike(b)
        left.append(b["units"][1]["cp"])
    assert left[1] - left[0] == 30


def test_those_close_by():
    b = battle([unit(S.PLAYER, (0, 0)), unit(S.PLAYER, (0, Q.NEAR_BY)), unit(S.PLAYER, (0, Q.NEAR_BY + 1))], [unit(S.ENEMY, (1, 0))])
    assert [u["order"] for u in Q.targets(b, b["units"][0], Q.NEAR)] == [0, 1]


@pytest.mark.parametrize("hurt, layers", [(1, 0), (0, 1)])
def test_an_enemy_does_not_stand_up_for_ever(hurt, layers):
    """自定：敌人用掉的已经是补的那层就不再补；我方照说明一直补。"""
    text = "1.戦闘開始時、戦闘不能回避1回を獲得する。敵の通常攻撃/攻撃クラフト/連撃/追撃で戦闘不能回避効果を発動させた時、戦闘不能回避1回を再獲得する。"
    b = fight(miss=False)
    me, foe = b["units"][0], b["units"][1]
    trigger = [dict(t, src=None) for t in given(text)]
    act, _ = turn(b)
    holder, other = (foe, me) if hurt else (me, foe)
    holder["triggers"] = trigger
    act.saved[holder["order"]] = {"last": True}
    act._fire(holder, Q.SAVED, act.skill(B.CRAFT), [other], among=trigger)
    assert len([s for s in holder["status"] if s["case"] == M.UNDYING]) == layers


def test_healing_by_the_damage_of_one_move():
    b = carrying([])
    b["units"][0].update(hp=1, triggers=[{**Q.make(Q.STRIKE, [(Q.ME, N.plain(M.LEECH, [50]))]), "src": None}])
    strike(b)
    foe = b["units"][1]
    assert b["units"][0]["hp"] == min(b["units"][0]["attrs"][S.MAX_HP], 1 + (foe["attrs"][S.MAX_HP] - foe["hp"]) // 2)


@pytest.mark.parametrize("kind, lost", [(S.SCORED, False), (0, True)])
def test_a_raid_boss_does_not_lose_hp_by_share(kind, lost):
    b = carrying(["1.行動終了時、戦場の敵全体のHP-5%"])
    b["info"]["type"] = kind
    turn(b)[0].wait()
    assert (b["units"][1]["hp"] < b["units"][1]["attrs"][S.MAX_HP]) is lost


def test_when_the_status_is_gone():
    b = carrying([])
    me = b["units"][0]
    ST.attach(me, {**N.plain(ST.BASIC, [1]), "id": 79, "holds": [Q.make(Q.GONE, [(Q.ME, N.plain(E.GAIN_CP, [1, 20]))])]}, 0)
    act, _ = turn(b)
    cp = me["cp"]
    act._note(me, ST.remove(me, lambda s: s["id"] == 79))
    for u, _, t in act.gone:
        act._fire(u, Q.GONE, among=[t])
    assert me["cp"] == cp + 20


def brief(text):
    """说明 → [(时机, [(对谁, 效果, 参数)], 状态里带着的 [(时机, [(对谁, 效果, 参数)])])]，都要读得懂。"""
    out = []
    for found, missed in map(N.parse, N.items(text)):
        assert missed == []
        out += [(when, [(x["to"], x["case"], tuple(x["params"])) for x in effects],
                 [(h[0], [(y["to"], y["case"], tuple(y["params"])) for y in h[2]]) for x in effects for h in x.get("holds", ())]) for when, _, effects in found]
    return out


def test_numbered_contents_of_a_status():
    text = ("敵にダメージを与えた時、敵毎に50%の確率で次の効果「劫炎状態」/2ターンを付与する。（ターン数は上書きされます）\n"
            "1.「劫炎状態」を付与された敵は行動終了後、自身と大円の範囲内にいる仲間に50%の確率でHP-3%の効果とともに、「劫炎状態」/2ターンを付与する。\n2.火属性有効率+30%")
    (when, given_to, held), = brief(text)
    assert when == Q.HIT and [x[:2] for x in given_to] == [(Q.FOE, 546), (Q.FOE, "carrier")]
    assert [(h, [x[0] for x in effects]) for h, effects in held] == [(Q.END, [Q.NEAR, Q.NEAR])]


@pytest.mark.parametrize("text, expect", [
    ("1.敵にダメージを与えると、70%の確率で「空崩し」/2ターンの効果を付与する", [(Q.HIT, [(Q.FOE, 712, (2, 6, 25))], [])]),
    ("1.攻撃クラフトが回避された時、CP+10", [(Q.MISS, [(Q.ME, E.GAIN_CP, (1, 10))], [])]),
    ("1.戦闘開始時、敵全体の「水の領域」を解除する。", [(Q.START, [(Q.FOES, "cure", ())], [])]),
    ("1.行動終了時、次の効果「加速拒否」/2ターンを得る。\n・加速効果を受けない", [(Q.END, [(Q.ME, "carrier", (2,))], [(Q.STRIKE, [(Q.ME, M.SLOW, (1,))])])]),
    ("1.戦闘開始時、次の効果「大合奏」/3ターンを得る。\n・アーツ「ユグドラシエル」、「アラウンドノア」を使用時、「アーツダメージ+50%」を得る。",
     [(Q.START, [(Q.ME, "carrier", (3,))], [(Q.STRIKE, [(Q.ME, M.MORE, (50,))])])]),
    ("1.行動終了時、次の効果「Ｘ」/5ターンを得る。\n・HPが少ないほど敵に与えるダメージ量が変化する（最大で300%アップ）", [(Q.END, [(Q.ME, M.BY_LOST_HP, (5, 1, 0, 3))], [])])])
def test_rare_sentences(text, expect):
    assert brief(text) == expect


def test_a_status_given_beside_another_effect():
    """「CP+30と「狂撃」を付与」：状态另成一条，次数照旧。"""
    items = N.items("1.戦闘不能回避を発動した時、3回だけ、次の効果を得る。\n・自身のHPが55%回復する。\n・戦場にいる味方全体のCP+30と「狂撃」/5ターンを付与する。")
    assert [x.split(".", 1)[1] for x in items[1:]] == ["戦闘不能回避を発動した時、3回だけ、戦場の味方全体に「狂撃」/5ターンを付与する。"]


def test_a_renewed_status_is_not_gone():
    b = carrying([])
    me = b["units"][0]
    add = {**N.plain(ST.BASIC, [5]), "id": 79, "holds": [Q.make(Q.GONE, [(Q.ME, N.plain(E.GAIN_CP, [1, 20]))])]}
    ST.attach(me, add, 0)
    act, _ = turn(b)
    act._note(me, ST.remove(me, lambda s: s["id"] == 79))
    ST.attach(me, add, 0)
    cp = me["cp"]
    act.wait()
    assert me["cp"] == cp


@pytest.mark.parametrize("how, firm, blocked, left", [("", False, False, 0), ("", False, True, 1), ("必ず", False, True, 0), ("必ず", True, False, 1)])
def test_taking_away_the_last_stand(how, firm, blocked, left):
    """「…を無視し」不管那种免疫；「この効果は解除できません」的谁也解除不了。"""
    foe = unit(S.ENEMY, (1, 0))
    ST.attach(foe, {**N.plain(M.UNDYING, [0]), "id": 5, "cap": 2, **({"firm": True} if firm else {})})
    if blocked:
        ST.attach(foe, {**N.plain(ST.BASIC, [0]), "id": 6, "blocks": [[0, E.STRIP, 0]]})
    (_, off), = given("1.敵にダメージを与えると、敵の戦闘不能回避を%s解除する。" % how)[0]["gives"]
    ST.attach(foe, off)
    assert len([s for s in foe["status"] if s["case"] == M.UNDYING]) == left


def test_only_while_the_shield_is_up():
    text = "1.STR+50%\n2.完全防御・改を発動中はダメージ+100%、さらに行動終了時、自身が戦闘不能回避2回の効果を得るとともに敵の攻撃時に下記が発生した場合、敵は戦闘不能回避効果が解除される。\n・戦闘不能回避効果を発動させた場合"
    end = next(t for t in given(text) if t["when"] == Q.END)
    me = unit(S.PLAYER, (0, 0))
    assert not Q.ready(me, end, Q.END)
    ST.attach(me, shielded(""))
    assert Q.ready(me, end, Q.END)


def test_an_item_counts_as_a_move():
    use = given("1.攻撃クラフト/道具を使用すると、CP+10")[0]
    item, craft = {**B.skill(B.POTION), "name": "", "kind": Q.ITEM}, {**B.skill(B.HEAL), "name": "", "_power": 0}
    assert Q.ready(unit(S.PLAYER, (0, 0)), use, Q.USE, item) and not Q.ready(unit(S.PLAYER, (0, 0)), use, Q.USE, craft)


def test_a_status_passes_to_those_nearby():
    b = battle([unit(S.PLAYER, (0, 0))], [unit(S.ENEMY, (1, 0)), unit(S.ENEMY, (2, 0))])
    one, other = b["units"][1], b["units"][2]
    ST.attach(one, {**N.plain(ST.BASIC, [2]), "id": 81, "holds": []}, 0)
    ST.attach(one, {**N.plain(707, [2, 1, 30]), "id": 82, "bound": 81}, 0)
    ST.spread(one, other, 81, 2)
    assert sorted((s["id"], s["src"], s["params"][0]) for s in other["status"]) == [(81, 0, 2), (82, 0, 2)]


def test_a_used_up_shield_comes_back_with_what_it_carried():
    me, trigger = unit(S.PLAYER, (0, 0)), Q.make(Q.GUARD, [])
    ST.attach(me, {**shielded("水", 1), "id": 90})
    ST.attach(me, {**N.plain(ST.BASIC, [0]), "id": 91, "bound": 90, "holds": [trigger]})
    ST.attach(me, {**N.plain(1068, [0, 0, 0, 50, 50]), "id": 92, "bound": 91})
    pool = list(me["status"])
    held, = Q.held(me)
    ST.use(me, me["status"][0])
    assert me["status"] == []
    ST.refill(me, pool, held, {**shielded("水", 2), "id": 99}, 0)
    assert sorted((s["id"], s["used"]) for s in me["status"]) == [(90, 0), (91, 0), (92, 0)]


def test_losing_a_status_at_the_end_of_the_turn():
    cps = []
    for holds in ([], [Q.make(Q.GONE, [(Q.ME, N.plain(E.GAIN_CP, [1, 20]))])]):
        b = carrying([], cp=100)
        me = b["units"][0]
        ST.attach(me, {**N.plain(ST.BASIC, [1]), "id": 79, "holds": holds}, 0)
        turn(b)[0].wait()
        cps.append(me["cp"])
        assert me["status"] == []
    assert cps[1] - cps[0] == 20
