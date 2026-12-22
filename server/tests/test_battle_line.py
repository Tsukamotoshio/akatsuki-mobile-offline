"""オーブメント・M 的 LINE 效果：说明读成什么、什么时候发动。例句照游戏内文本，不读导出数据。"""
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.battle import effect as E                    # noqa: E402
from server.services.battle import line as L                      # noqa: E402
from server.services.battle import modifier as M                  # noqa: E402
from server.services.battle import passive as P                   # noqa: E402
from server.services.battle import state as S                     # noqa: E402
from server.services.battle import status as ST                   # noqa: E402
from server.services.battle import trigger as Q                   # noqa: E402
from server.services.battle import turn as T                      # noqa: E402
from server.tests.test_battle_master import fight, strike          # noqa: E402
from server.tests.test_battle_note import Design as Notes, again   # noqa: E402
from server.tests.test_battle_skill import battle, turn, unit      # noqa: E402
from server.tests.test_battle_turn import CRAFT, RULES             # noqa: E402

ON_USE, ON_HIT, ONCE = "自身：クラフト「蝶舞」を使用すると、10％の確率で", "クラフト「蝶舞」で敵にダメージを与えると、10％の確率で", "（効果の付与は1回のみ）"
SWITCHED = 92061


def shape(effects):
    return [(x["to"], *(["carrier", x["params"][0], [(when, limits.get("times"), shape(held)) for when, limits, held in x["holds"]]] if x["case"] == "carrier" else [x["case"], *x["params"], *([x["cap"]] if x["cap"] else [])])) for x in effects]


@pytest.mark.parametrize("text, expect", [
    ("クラフトダメージ5％上昇", [(Q.ME, M.BY_TYPE, 0, 0, 2, 5, 5)]), ("被ダメージを5％吸収", [(Q.ME, M.HURT_TO_HP, 0, 2, 5)]),
    ("自身：水属性の相手に与えるダメージが5％上昇", [(Q.ME, 710, 0, 2, 5)]), ("自身：無属性の相手からの被ダメージが5％減少", [(Q.ME, 713, 0, 0, 5)]),
    ("自身：風属性からのダメージが5％減少", [(Q.ME, 549, 0, 1, 5)]), ("自身：全属性からのダメージが5％減少", [(Q.ME, 557, 0, 1, 5)]),
    ("自身：時属性魔法使用後のディレイを5％減少", [(Q.ME, 1063, 0, 3, 5, 5)]), ("自身：時属性魔法の消費EP-5％", [(Q.ME, 689, 0, 2, 5)])])
def test_lasting(text, expect):
    (when, limits, effects), = L.parse(text)
    assert (when, limits, shape(effects)) == (Q.START, {}, expect)


@pytest.mark.parametrize("text, when, expect", [
    (ON_USE + "次の効果「自身が敵からのダメージを受けると、味方全体にSTR/ATS＋25%/5ターン」を1ターン獲得します" + ONCE, Q.USE, [(Q.ME, "carrier", 1, [(Q.HURT, 1, [(Q.TEAM, 516, 5, 2, 25), (Q.TEAM, 520, 5, 2, 25)])])]),
    (ON_USE + "次の効果「自身が攻撃をミスすると、AT+10」を獲得します" + ONCE, Q.USE, [(Q.ME, "carrier", 1, [(Q.MISS, 1, [(Q.ME, E.LOSE_DELAY, 10)])])]),
    (ON_USE + "次の効果「敵が戦闘不能になる寸前にHPが回復した時、敵自身の被ダメージ＋40%/1ターン」を1ターン獲得します", Q.USE, [(Q.ME, "carrier", 1, [(Q.SPARED, -1, [(Q.FOE, 707, 1, 1, 40)])])]),
    (ON_USE + "次の効果「敵が攻撃をミスすると、敵自身のCP-20」を1ターン獲得する", Q.USE, [(Q.ME, "carrier", 1, [(Q.EVADE, -1, [(Q.FOE, E.LOSE_CP, 1, 20)])])]),
    (ON_USE + "次の効果「自身が攻撃をミスすると、命中率＋25%/1ターン、「状態異常：暗闇」解除、CP+25」を獲得します" + ONCE, Q.USE, [(Q.ME, "carrier", 1, [(Q.MISS, 1, [(Q.ME, 672, 1, 1, 25), (Q.ME, "cure"), (Q.ME, E.GAIN_CP, 1, 25)])])]),
    (ON_USE + "次の効果「敵にダメージを与えると、1ターンの間に1回だけ完全防御」を獲得します" + ONCE, Q.USE, [(Q.ME, "carrier", 1, [(Q.HIT, 1, [(Q.ME, 768, 1, 1)])])]),
    (ON_USE + "次の効果「自身が敵からのダメージを受けると、1回だけ戦闘不能になる寸前にHPが1回復する/2ターン」を1ターン獲得します" + ONCE, Q.USE, [(Q.ME, "carrier", 1, [(Q.HURT, 1, [(Q.ME, M.UNDYING, 2, 1)])])]),
    (ON_USE + "次の効果「戦闘不能になると、自身以外の戦闘不能になっている戦場の味方キャラクターを蘇生・HP70%回復」を1ターン獲得します" + ONCE, Q.USE, [(Q.ME, "carrier", 1, [(Q.FALL, 1, [(Q.TEAM, E.REVIVE, 2, 70, 1, 0, 1, 0)])])]),
    (ON_USE + "次の効果「自身が敵からのダメージを受けると、ステルス1回/3ターン、行動終了時にAT+5/3ターン」を1ターン獲得します" + ONCE, Q.USE,
     [(Q.ME, "carrier", 1, [(Q.HURT, 1, [(Q.ME, M.INVISIBLE, 3, 1), (Q.ME, "carrier", 3, [(Q.END, None, [(Q.ME, E.LOSE_DELAY, 5)])])])])]),
    (ON_USE + "次の効果「味方全体回復量50%上昇」を獲得します", Q.USE, [(Q.TEAM, 714, 1, 2, 50)]), (ON_USE + "AT DOWN無効/1ターンを獲得します。", Q.USE, [(Q.ME, "immune", 1)]),
    (ON_HIT + "次の効果「条件付きCP減少Ⅱ」/1ターンを敵に付与します\n条件：味方キャラクターが上記効果を付与された敵の攻撃により戦闘不能になると、敵全体のCP-20" + ONCE, Q.HIT, [(Q.FOE, "carrier", 1, [(Q.KILL, 1, [(Q.TEAM, E.LOSE_CP, 1, 20)])])]),
    (ON_HIT + "次の効果「条件付きATUP」/1ターンを敵に付与します\n条件：上記効果を付与された敵が戦闘不能になると、撃破したキャラクターにAT+10" + ONCE, Q.HIT, [(Q.FOE, "carrier", 1, [(Q.FALL, 1, [(Q.FOE, E.LOSE_DELAY, 10)])])]),
    (ON_HIT + "次の効果「条件付きCP減少Ⅰ」/1ターンを敵に付与します\n条件：味方キャラクターが上記効果を付与された敵からのダメージを受けると、ダメージを与えた敵自身のCP-20", Q.HIT, [(Q.FOE, "carrier", 1, [(Q.HIT, -1, [(Q.ME, E.LOSE_CP, 1, 20)])])]),
    (ON_HIT + "次の効果「条件付き命中率上昇」/1ターンを敵に付与します\n条件：味方キャラクターが上記効果を付与された敵からのダメージを受けると、命中率＋20%/2ターンの効果を獲得する。", Q.HIT, [(Q.FOE, "carrier", 1, [(Q.HIT, -1, [(Q.FOE, 672, 2, 1, 20)])])]),
    (ON_HIT + "次の効果「条件付きCP上昇Ⅱ」/1ターンを敵に付与します\n条件：上記効果を付与された敵に対し、味方キャラクターは攻撃をミスすると、CP+20" + ONCE, Q.HIT, [(Q.FOE, "carrier", 1, [(Q.EVADE, 1, [(Q.FOE, E.GAIN_CP, 1, 20)])])]),
    (ON_HIT + "次の効果「条件付き状態異常解除」/1ターンを敵に付与します\n条件：味方キャラクターが上記効果を付与された敵の攻撃により戦闘不能になる寸前にHPが回復した時、状態異常解除とともに、自身全状態異常無効/1ターンの効果を得る",
     Q.HIT, [(Q.FOE, "carrier", 1, [(Q.SPARED, -1, [(Q.FOE, "cure"), (Q.FOE, "immune", 1)])])]),
    (ON_HIT + "次の効果「HP回復量減少」/1ターンを敵に付与します\n・敵自身のHP回復量-70%", Q.HIT, [(Q.FOE, 715, 1, 2, 70)]),
    (ON_HIT + "次の効果を付与する\n・敵は2ターンの間、時属性の被ダメージが50%上昇する", Q.HIT, [(Q.FOE, 550, 2, 1, 50)]),
    ("自身：戦闘開始時に、10％の確率で全状態異常を解除するとともに、全状態異常無効/1ターンの効果を獲得します", Q.START, [(Q.ME, "immune", 1)]),
    ("自身：戦闘開始時に、10％の確率で1ターンの間、被ダメージ-100%", Q.START, [(Q.ME, 706, 1, 1, 100)]),
    ("自身：戦闘開始時に、10％の確率で1ターンの間、敵からのダメージを受けると、敵自身にAT-15の効果を4回付与します", Q.START, [(Q.ME, "carrier", 1, [(Q.HURT, 4, [(Q.FOE, E.GAIN_DELAY, 15)])])])])
def test_sentences(text, when, expect):
    (found, limits, effects), = L.parse(text)
    assert (found, limits.get("names"), limits["chance"]) == (when, None if when == Q.START else ["蝶舞"], 10)
    assert shape(effects) == expect


def test_another_move_in_the_usual_clothes():
    text = ON_USE + "次の効果「戦闘不能になる寸前にHPが回復した時、味方全体にCP＋30」を1ターン獲得します" + ONCE + "\n(通常衣装のランディ・オルランドの場合はクラフト「パワースマッシュ」を使用すると、10％の確率で上記の効果を得ることが可能となります。)"
    (_, limits, _), = L.parse(text)
    assert limits["names"] == ["蝶舞", "パワースマッシュ"]


def test_nothing_to_do():
    assert L.parse("なし") == [] and L.parse("自身：何か不思議な効果") == []


class Design(Notes):
    def __init__(self, text):
        super().__init__("")
        self.rows |= {"star_plate": {"_skillNote": 1, "_slotSkillGroup": 1, "_skillGroup": 200001, "_switch_add1": SWITCHED}, "text_jp": {"_text": text}}


def given(text):
    return [{**t, "names": [], "chance": 100} for t in L.of_hero(Design(text), [1])[0]]


def test_a_spent_status_is_gone():
    b = fight(miss=False, reach=5)
    me, foe = b["units"].values()
    foe["triggers"] = given(ON_USE + "次の効果「自身が敵からのダメージを受けると、味方全体にSTR＋25%/5ターン」を1ターン獲得します" + ONCE)
    me["triggers"] = given(ON_HIT + "次の効果「条件付きCP減少」/1ターンを敵に付与します\n条件：上記効果を付与された敵はダメージを受けると、敵自身のSPD-25%/3ターン" + ONCE)
    strike(b)
    assert [s["id"] for s in foe["status"]] == [SWITCHED]          # 挂上它的这一下不算
    me["triggers"] = []
    again(b)
    assert [s["case"] for s in foe["status"]] == [525]


def test_a_miss():
    b = fight(reach=5)
    me, foe = b["units"].values()
    foe["counter"] = 0
    me["triggers"] = [Q.make(Q.MISS, [(Q.FOE, {**L.N._plain(516, (3, 2, 10)), "id": 7}), (Q.ME, {**L.N._plain(516, (3, 2, 10)), "id": 7})])]
    strike(b)
    assert [len(u["status"]) for u in (me, foe)] == [1, 1]


def test_who_brought_it_down():
    left = []
    for gain in (0, 33):
        b = battle([unit(S.PLAYER, (0, 0), skills=[CRAFT], cp=100)], [unit(S.ENEMY, (1, 0)), unit(S.ENEMY, (9, 9))])
        b["units"][1].update(hp=1, triggers=[Q.make(Q.FALL, [(Q.FOE, L.N._plain(E.GAIN_CP, (1, gain)))])])
        strike(b)
        left.append(b["units"][0]["cp"])
    assert left[1] == left[0] + 33


def test_the_one_who_survives():
    b = fight(miss=False, reach=5)
    me, foe = b["units"].values()
    foe["hp"] = 1
    ST.attach(foe, {**L.N._plain(M.UNDYING, (0,)), "id": 8, "cap": 1})
    me["triggers"] = given(ON_USE + "次の効果「敵が戦闘不能になる寸前にHPが回復した時、敵自身の被ダメージ＋40%/1ターン」を1ターン獲得します")
    strike(b)                                                      # 出手后才得到
    assert foe["hp"] == 1 and SWITCHED in [s["id"] for s in me["status"]]
    ST.attach(foe, {**L.N._plain(M.UNDYING, (0,)), "id": 8, "cap": 1})
    again(b)
    assert foe["hp"] == 1 and [s["case"] for s in foe["status"]] == [707]


def test_lasting_ones_do_not_push_each_other_out():
    """每行、每个来源各用一个状态编号，用完了才重复。"""
    design = Design("自身：水属性の相手に与えるダメージが5％上昇")
    ids = [i for i, row in design.table("status").items() if row["_case"] == 710]
    triggers, opening = L.of_hero(design, [1, 1], taken=ids[:1])
    assert triggers == [] and [x["adds"][0]["id"] for x in opening] == ids[1:] and len(ids) == 3


def test_lasting_ones_come_back():
    b = battle([unit(S.PLAYER, (0, 0))], [unit(S.ENEMY, (9, 9))])
    me = b["units"][0]
    me["opening"] = L.of_hero(Design("クラフトダメージ5％上昇"), [1])[1]
    P.opening(b, None, RULES, random.Random(1))
    (s,) = me["status"]
    ST.remove(me)
    P.rejoin(b, None, [0], set(), RULES, random.Random(1))
    assert [x["id"] for x in me["status"]] == [s["id"]]


def test_no_damage_no_trigger():
    """不造成伤害的招式打中了，「敵にダメージを与えると」不发动，也不用掉。"""
    (when, limits, _), = L.parse(ON_HIT + "次の効果「HP回復量減少」/1ターンを敵に付与します\n・敵自身のHP回復量-70%")
    assert when == Q.HIT and limits["power"]
    held, = given(ON_USE + "次の効果「敵にダメージを与えると、CP＋15」を獲得します" + ONCE)[0]["gives"][0][1]["holds"]
    me, craft = unit(S.PLAYER, (0, 0)), {"_type": 1, "_subType": 0, "_atkType": 0, "_element": 0, "name": "蝶舞"}
    assert [Q.ready(me, held, Q.HIT, {**craft, "_power": power}) for power in (0, 100)] == [False, True]


def test_the_true_form_of_a_craft():
    me, craft = unit(S.PLAYER, (0, 0)), {"_type": 1, "_subType": 0, "_atkType": 0, "_element": 0, "_power": 100}
    t = Q.make(Q.USE, [], names=["蝶舞"])
    assert [bool(Q.ready(me, t, Q.USE, {**craft, "name": name})) for name in ("蝶舞Ⅱ", "真・蝶舞Ⅱ", "新蝶舞")] == [True, True, False]


@pytest.mark.parametrize("how", ["reflect", "hurt"])
def test_struck_back_down(how):
    """被反射、被挨打触发的效果打倒，也算对方打倒的。"""
    b = battle([unit(S.PLAYER, (0, 0), skills=[CRAFT], cp=100), unit(S.PLAYER, (9, 9))], [unit(S.ENEMY, (1, 0))])
    me, foe = b["units"][0], b["units"][2]
    me.update(hp=1, triggers=[Q.make(Q.FALL, [(Q.FOE, L.N._plain(516, (3, 2, 10)) | {"id": 7})])])
    if how == "hurt":
        foe["triggers"] = [Q.make(Q.HURT, [(Q.FOE, L.N._plain(E.DEATH, ()))])]
    else:
        ST.attach(foe, {**L.N._plain(769, (0,)), "id": 9})
    turn(b)[0].attack([2], CRAFT, (1, 0))
    assert me["hp"] <= 0 and 7 in [s["id"] for s in foe["status"]]


def test_the_fallen_spend_nothing(monkeypatch):
    """倒下的人用完了载体，不另演一条。"""
    b = battle([unit(S.PLAYER, (0, 0), skills=[CRAFT], cp=100)], [unit(S.ENEMY, (1, 0)), unit(S.ENEMY, (9, 9))])
    foe = b["units"][1]
    foe["hp"] = 1
    ST.attach(foe, given(ON_HIT + "次の効果「条件付きATUP」/1ターンを敵に付与します\n条件：上記効果を付与された敵が戦闘不能になると、撃破したキャラクターにCP+10" + ONCE)[0]["gives"][0][1])
    t, _ = turn(b)
    shown, floating = [], T.floating
    monkeypatch.setattr(T, "floating", lambda u, *a, **k: shown.append(u["order"]) or floating(u, *a, **k))
    t.attack([1], CRAFT, (1, 0))
    assert foe["hp"] <= 0 and foe["status"] == [] and 1 not in shown
