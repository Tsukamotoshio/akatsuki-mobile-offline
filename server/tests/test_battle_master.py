"""反击和主石英（services/battle/master.py、turn.py 的触发器）。句式照游戏里的，数字和单位是编的。"""
import json
import os
import random
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.battle import damage as D                     # noqa: E402
from server.services.battle import effect as E                     # noqa: E402
from server.services.battle import master as Q                     # noqa: E402
from server.services.battle import trigger as TR                   # noqa: E402
from server.services.battle import modifier as M                   # noqa: E402
from server.services.battle import passive as P                    # noqa: E402
from server.services.battle import skill as K                      # noqa: E402
from server.services.battle import state as S                      # noqa: E402
from server.services.battle import status as ST                    # noqa: E402
from server.tests import test_battle_turn as B                     # noqa: E402
from server.tests.test_battle_skill import battle, turn, unit      # noqa: E402

TITLES = {"core": "★ピンチ時に「STRアップ」", "kill": "★通常攻撃・クラフトで敵に止めを刺すとCP回復"}


def read(title, text):
    """(哪一类, 内容简写)。"""
    kind, found = Q._read(title, text)
    adds = found if kind == "traits" else [(a["case"], *a["params"][:3], a["cap"], a["chance"]) for a in found.get("adds") or [x for _, x in found["gives"]]]
    return kind, adds


@pytest.mark.parametrize("title, text, kind, adds", [
    ("★戦闘開始時に「DEF・ADFアップ」", "2ターンの間、DEF・ADF+10%", "opening", [(518, 2, 2, 10, 0, 100), (522, 2, 2, 10, 0, 100)]),
    ("★戦闘開始時に自身のMAXHPを上昇", "2ターンの間、MAXHP+10%", "opening", [(512, 2, 2, 10, 0, 100)]),
    ("★戦闘開始時に「ダメージ軽減」", "2ターンの間、物理ダメージ1回を無効、魔法ダメージ1回を無効", "opening", [(770, 2, 0, 0, 1, 100), (772, 2, 0, 0, 1, 100)]),
    ("★DEX、AGLアップ", "戦闘開始時、DEX、AGL＋30", "opening", [(528, 0, 1, 30, 0, 100), (530, 0, 1, 30, 0, 100)]),
    ("★戦闘開始時にHP回復", "HP150回復", "opening", [(E.GAIN_HP, 1, 150, 0, 0, 100)]),
    ("★戦闘開始時、敵を「睡眠」にする", "発生確率5%", "opening", [(ST.SLEEP, 3, 0, 0, 0, 5)]),
    ("★アーツダメージ上昇", "アーツダメージ+5%", "opening", [(M.BY_TYPE, 0, 0, 3, 0, 100)]),
    ("HPが少なくなるほどダメージアップ", "ダメージ最大20%アップ", "opening", [(M.BY_LOST_HP, 0, 100, 0, 0, 100)]),
    ("★ピンチ時に「完全防御」を発動", "HP1000を回復、1回「完全防御」効果\nHP20%以下で発動（戦闘中1回まで）", "triggers", [(768, 0, 0, 0, 1, 100), (E.GAIN_HP, 1, 1000, 0, 0, 100)]),
    ("★ピンチ時に「HP持続回復」を発動", "3ターンの間、HP900回復\nHP20%以下で発動（戦闘中1回まで）", "triggers", [(ST.BASIC, 3, 1, 900, 0, 100)]),
    ("★ピンチ時、味方全員に「HP回復」を発動", "味方全員のHPを11%回復\nHPが20%以下で発動（戦闘中1回まで）", "triggers", [(E.GAIN_HP, 2, 11, 0, 0, 100)]),
    ("★ピンチ時に「物理防御・魔法反射」", "2ターンの間、1回魔法を反射、1回物理ダメージを完全防御\nHP20%以下で発動（戦闘中1回まで）", "triggers", [(770, 2, 0, 0, 1, 100), (773, 2, 0, 0, 1, 100)]),
    ("★ピンチ時に「即死」を発動", "攻撃時、5%の確率で対象に即死効果を発動\nHP20%以下で発動（戦闘中1回まで）", "triggers", [(E.DEATH, 0, 0, 0, 0, 5)]),
    ("★敵を倒した時にHP・EP回復", "1体ごとにHP300、EP6回復", "triggers", [(E.GAIN_HP, 1, 300, 0, 0, 100), (E.GAIN_EP, 1, 6, 0, 0, 100)]),
    ("★ランダムで物理ダメージアップ", "物理攻撃時、ランダムでダメージ0%～10%アップ", "traits", {M.PHYSICAL: 10}),
    ("★通常攻撃・クラフトでHP回復", "与えたダメージの3%回復", "traits", {M.DRAIN: 3})])
def test_sentences(title, text, kind, adds):
    assert read(title, text) == (kind, adds)


def test_who_when_and_how_often():
    _, pinch = Q._read("★ピンチ時、味方全員に「HP回復」を発動", "味方全員のHPを11%回復\nHPが20%以下で発動（戦闘中1回まで）")
    assert (pinch["when"], pinch["need"], pinch["times"], pinch["gives"][0][0]) == (TR.WHILE, [["hp", True, "以下", 20]], 1, TR.TEAM)
    kinds = [Q._read(title, "1体ごとにCP3回復")[1]["kinds"] for title in (TITLES["kill"], "★攻撃アーツで敵に止めを刺すとEP回復", "★敵を倒した時にHP・EP回復")]
    assert kinds == [[2, 0], [1], [0, 1, 2]]
    _, all_ = Q._read("★味方全体に50％の確率で被ダメージ吸収効果を与える", "被ダメージ20％吸収")
    assert (all_["chance"], all_["cast"]) == (50, K.SELF | K.TEAM)
    _, sepith = Q._read("★攻撃アーツで敵を倒した時確率でセピスを入手", "攻撃アーツで敵を倒した時に確率20％で\n敵の落とすセピスが属性毎に6個ずつ増える")
    assert (sepith["when"], sepith["kinds"], sepith["chance"], sepith["gives"][0][1]["params"][0]) == (TR.KILL, [1], 20, 6)


def test_a_kill_can_leave_sepith_behind():
    b = battle([unit(S.PLAYER, (0, 0))], [unit(S.ENEMY, (1, 0), hp=1), unit(S.ENEMY, (9, 9))])
    b["units"][0]["triggers"] = [Q._read("★敵を倒した時確率でセピスを入手", "敵を倒した時に確率100%で敵の落とすセピスが、属性毎に 4 個増える。")[1]]
    t, _ = turn(b)
    t.attack([1], B.NEAR, (1, 0))
    assert b["units"][1]["hp"] == 0 and b["sepith"] == 4


def test_item_quartz():
    assert Q._read("★回復アイテムの効果、射程距離アップ", "RNG+2/HP回復量+15%（戦闘中のみ）") == ("traits", {M.ITEM_RANGE: 2, M.ITEM_HEAL: 15})
    assert Q._read("★回復アイテムを使う時、一定確率で消費しない", "発生確率5%") == ("traits", {M.ITEM_KEPT: 5})


def test_locked_abilities_do_nothing():
    text = {1: "★回避アップ", 2: "戦闘開始時、AGL＋10", 3: "[969696]★ピンチ時に「STRアップ」[-]"}
    tables = {"item": {9: {"_param1": 7}}, "quartz": {7: {"_statusDescsOnTitle": [1, 3], "_statusDescsOnContent": [2, 0]}}, "text_jp": {i: {"_text": t} for i, t in text.items()}}

    class Design:
        def row(self, table, i):
            return tables[table].get(i)

    design = Design()
    got = Q.abilities(design, 9)
    assert len(got["opening"]) == 1 and got["triggers"] == [] and got["traits"] == {}
    assert Q.abilities(design, 0) == {"opening": [], "triggers": [], "traits": {}}


def test_pinch_and_opening_boosts_use_different_statuses():
    opening = Q._read("★戦闘開始時に「STRアップ」", "3ターンの間、STR+30%")[1]["adds"][0]
    pinch = Q._read(TITLES["core"], "CP10回復\n1ターンの間、STR+10%\nHP20%以下で発動（戦闘中1回まで）")[1]["gives"][0][1]
    assert opening["case"] == pinch["case"] and opening["id"] != pinch["id"]


def test_surprise_puts_the_whole_team_first():
    ours, foe = [unit(S.PLAYER, (i, 10)) for i in range(2)], unit(S.ENEMY, (0, 0))
    foe["raw"][S.SPD] = foe["attrs"][S.SPD] = 130
    ours[1]["opening"] = [{**Q._read("★一定確率で必ず「奇襲攻撃」", "戦闘開始時、クリティカルダメージ発生確率100%")[1]}]
    b = battle(ours, [foe])
    P.opening(b, None, B.RULES, random.Random(0))
    assert [o for o, _ in b["line"]] == [0, 1, 2] and all(D.critical_rate(u, B.RULES) == 100 for u in S.alive(b, S.PLAYER))


def test_a_trigger_never_replaces_something_stronger():
    b = fight(miss=False)
    me, foe = b["units"].values()
    me["triggers"] = [Q._read("★ピンチ時に敵に攻撃を当てるとDEFダウンを発動", "攻撃命中時、1ターン対象のDEF-20%\nHP100%以下で発動（戦闘中1回まで）")[1]]
    ST.attach(foe, Q._add(519, 3, 2, 50))
    strike(b)
    assert foe["status"][0]["params"][:3] == [3, 2, 50] and me["triggers"][0]["times"] == 1


def test_one_blow_counts_once_and_reaches_everyone_it_hit():
    b = battle([unit(S.PLAYER, (0, 0), skills=[B.CRAFT], cp=100)], [unit(S.ENEMY, (1, 0)), unit(S.ENEMY, (0, 1))])
    me, *foes = b["units"].values()
    me["triggers"] = [Q._read("★ピンチ時に敵に攻撃を当てるとDEFダウンを発動", "攻撃命中時、1ターン対象のDEF-20%\nHP100%以下で発動（戦闘中1回まで）")[1]]
    t, _ = turn(b)
    t.attack([1, 2], B.CRAFT, (1, 0))
    assert [[s["case"] for s in f["status"]] for f in foes] == [[519], [519]] and me["triggers"][0]["times"] == 0


# ---- 战斗里 ----
def fight(reach=1, miss=True, gap=1, **more):
    """我方 (0,0) 打 gap 格外的敌人；miss：敌人一定躲开。"""
    me, foe = unit(S.PLAYER, (0, 0), skills=[B.CRAFT], cp=100), unit(S.ENEMY, (gap, 0))
    foe.update({"counter": B.COUNTER, **more})
    foe["raw"][14] = foe["attrs"][14] = reach
    if miss:
        foe["raw"][13] = foe["attrs"][13] = 500
    return battle([me], [foe])


def strike(b, sid=B.CRAFT):
    t, sent = turn(b)
    foe = b["units"][1]
    t.attack([1], sid, tuple(foe["pos"]))
    return [json.loads(x) for x in next(m[2] for m in sent if m[0] == 225)]


def test_a_dodge_is_answered_once():
    b = fight()
    first, second = strike(b)[0]
    assert (first["caster"], first["is_main_skill"], first["attackees_info"]["1"]["is_hit"]) == ([0], True, False)
    assert (second["caster"], second["skill"], second["is_main_skill"], second["attackees_info"]["0"]["is_hit"]) == ([1], B.COUNTER, False, True)
    hp = [info["roles_data_update"]["role_update"]["0"]["hp"] for info in (first, second)]
    assert hp[0] == b["units"][0]["attrs"][S.MAX_HP] and hp[1] == b["units"][0]["hp"] < hp[0]              # 主演出里还没挨反击
    assert b["units"][1]["cp"] > 0


@pytest.mark.parametrize("change", [{"miss": False}, {"gap": 3}, {"counter": 0}])
def test_no_answer(change):
    assert len(strike(fight(**change))[0]) == 1


def test_the_answer_never_misses_and_is_not_answered():
    b = fight()
    b["units"][0]["counter"] = B.COUNTER
    b["units"][0]["raw"][13] = b["units"][0]["attrs"][13] = 900
    infos = strike(b)[0]
    assert len(infos) == 2 and infos[1]["attackees_info"]["0"]["is_hit"]


def test_the_boost_from_a_dodge_goes_into_the_answer():
    b = fight(triggers=[Q._read("★回避成功時、次の攻撃の「クリティカル率」が上昇", "クリティカル率+100%")[1]])
    first, second = strike(b)[0]
    assert first["extra_status"]["1"][0]["status_change"] == ST.ADDED and second["extra_status"]["1"][0]["status_change"] == ST.REMOVED
    assert second["attackees_info"]["0"]["is_critical"] and b["units"][1]["status"] == []


def test_pinch_works_once():
    b = fight(miss=False, triggers=[Q._read(TITLES["core"], "CP30回復\n2ターンの間、STR+20%\nHP50%以下で発動（戦闘中1回まで）")[1]])
    foe = b["units"][1]
    strike(b)
    assert foe["status"] == [] and foe["triggers"][0]["times"] == 1
    S.change(foe, hp=foe["attrs"][S.MAX_HP] // 2 - foe["hp"])
    b["line"].sort(key=lambda x: x[0])
    floats = strike(b)[1]
    assert [s["case"] for s in foe["status"]] == [516] and foe["status"][0]["tick"] == 0 and foe["triggers"][0]["times"] == 0
    assert any(f["attackees_info"].get("1", {}).get("diff_cp") == 30 for f in floats)


def test_kills_pay_by_the_kind_of_attack():
    for title, cp in ((TITLES["kill"], 7), ("★攻撃アーツで敵に止めを刺すとEP回復", 0)):
        b = fight(miss=False, hp=1)
        me = b["units"][0]
        me["triggers"] = [Q._read(title, "1体ごとにCP7回復")[1]]
        plain = fight(miss=False, hp=1)
        strike(plain), strike(b)
        assert me["cp"] - plain["units"][0]["cp"] == cp


def test_regeneration_heals_after_every_action():
    b = fight(miss=False)
    me = b["units"][0]
    S.change(me, hp=-500)
    ST.attach(me, Q._add(ST.BASIC, 2, 1, 100))
    strike(b)
    assert me["hp"] == me["attrs"][S.MAX_HP] - 400 and me["status"][0]["tick"] == 1


def test_traits_change_the_numbers():
    me, foe, rules = unit(S.PLAYER, (0, 0)), unit(S.ENEMY, (1, 0)), B.RULES
    skill, art = K.load(B.Design(), B.CRAFT), K.load(B.Design(), B.HEAL_ART)
    plain, heal, craft = M.damage(me, foe, skill, rules), M.heal(me, me, art, rules), M.heal(me, me, K.load(B.Design(), B.HEAL), rules)
    me["traits"] = {M.PHYSICAL: 50, M.MAGIC: 900, M.HEAL_ARTS: 50}
    assert M.damage(me, foe, skill, rules, luck=0) == plain and M.damage(me, foe, skill, rules, luck=1) == pytest.approx(plain * 1.5, abs=1)
    assert M.heal(me, me, art, rules) == heal * 3 // 2 and M.heal(me, me, K.load(B.Design(), B.HEAL), rules) == craft
