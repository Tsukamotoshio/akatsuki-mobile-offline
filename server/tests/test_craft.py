"""战技升级和指挥技能开启（services/craft.py）：手写的小表。"""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.services.craft import Crafts                           # noqa: E402

GROUP = 500


def skill(sid, group, nxt=0, kind=0):
    return {"_id": sid, "_skillGroup": group, "_nextLevel": nxt, "_type": kind}


def learn(rid, sid, *conds):
    row = {"_id": rid, "_group": GROUP, "_skill": sid}
    for i in (1, 2, 3):
        cond = conds[i - 1] if i <= len(conds) else (0, 0)
        row["_condition%d" % i], row["_cond%dParam1" % i] = cond
    return row


class Design:
    tables = {
        # 技能组 10：1 → 2 → 3 级；组 20 只有 1 级；组 30 是指挥技能（要开启）；组 40 要 ★5；组 50 只有 avatar 7 能用
        "skill": {s["_id"]: s for s in (skill(101, 10, 102), skill(102, 10, 103), skill(103, 10), skill(201, 20),
                                        skill(301, 30, 302, kind=4), skill(302, 30, 0, kind=4), skill(401, 40, 402),
                                        skill(402, 40), skill(501, 50, 502), skill(502, 50), skill(601, 0, 602), skill(602, 0), skill(701, 70, kind=4))},
        "craft_learning": {r["_id"]: r for r in (learn(1, 101, (1, 1)), learn(2, 201), learn(3, 301, (1, 1), (3, 0)),
                                                 learn(4, 401, (1, 5)), learn(5, 501, (4, 7)), learn(6, 601),
                                                 learn(7, 701, (1, 8)))},
    }

    def table(self, name):
        return self.tables[name]


C = Crafts(Design())


class Fixed(random.Random):
    """每次都抽第一个；random() 给定值。"""
    def __init__(self, chance=0.0):
        super().__init__(0)
        self.chance = chance

    def randrange(self, n):
        return 0

    def random(self):
        return self.chance


def test_visible_follows_conditions_and_the_server_list():
    server = [102, 201]
    assert C.visible(GROUP, server, 1, 0) == [(101, 102), (201, 201), (601, None)]      # 指挥技能没开、★5 的不到、avatar 7 的不是
    assert C.visible(GROUP, [102, 201, 301, 401], 5, 7) == [(101, 102), (201, 201), (301, 301), (401, 401), (501, None), (601, None)]
    assert C.visible(GROUP, server, 5, 0)[2:] == [(401, None), (601, None)]             # ★5 够了，但列表里没有
    assert C.visible(999, server, 5, 0) == []                                           # 没有这个战技组


def test_upgradable_lists_next_levels_only_for_skills_the_server_has():
    assert C.upgradable(GROUP, [102, 201, 601], 1, 0) == [(102, 103), (601, 602)]       # 201 没有下一级；组号 0 的技能按自己的 id
    assert C.upgradable(GROUP, [103, 201], 1, 0) == []                                  # 都满级了


def test_activatable_auras_are_the_ones_not_yet_in_the_list():
    assert C.activatable(GROUP, [101], 1, 0) == [301]
    assert C.activatable(GROUP, [101, 301], 1, 0) == []                                 # 开了（按技能组算，升过级的也算）
    assert C.activatable(GROUP, [101, 302], 1, 0) == []
    assert C.activatable(GROUP, [101, 301, 701], 8, 0) == [] and not C.is_aura(701) and C.is_aura(302)    # ★8 自带的不是要开启的


def test_upgrade_effect_picks_one_and_records_the_swap_chain():
    state, server = {}, [101, 201]
    done = C.train(state, GROUP, server, 1, 0, ["upgrade"], Fixed())
    assert done == [("upgrade", 101, 102)] and server == [102, 201] and state["craft_swap"] == {"500": {"101": 102}}
    C.train(state, GROUP, server, 1, 0, ["upgrade"], Fixed())                          # 同一个技能再升：改它已经链到的那一项
    assert server == [103, 201] and state["craft_swap"] == {"500": {"101": 103}}
    assert C.train(state, GROUP, server, 1, 0, ["upgrade"], Fixed()) == [] and server == [103, 201]   # 没有能升的：什么都不发生


def test_each_material_sees_the_result_of_the_one_before():
    state, server = {}, [101]
    assert [d[:2] for d in C.train(state, GROUP, server, 1, 0, ["upgrade", "upgrade", "upgrade"], Fixed())] == \
        [("upgrade", 101), ("upgrade", 102)] and server == [103]


def test_aura_effect_activates_first_then_falls_back_to_a_chance_of_upgrade():
    state, server = {}, [101]
    assert C.train(state, GROUP, server, 1, 0, ["aura"], Fixed(0.99)) == [("aura", 301)]       # 有可开的：必定开，和概率无关
    assert server == [101, 301] and state["craft_extra"] == {"500": [301]}
    assert C.train(state, GROUP, server, 1, 0, ["aura"], Fixed(0.99)) == []                    # 没有可开的：30% 才升战技，这次没中
    assert C.train(state, GROUP, server, 1, 0, ["aura"], Fixed(0.29)) == [("upgrade", 101, 102)]


def test_book_gives_every_owned_group_what_needs_no_opening():
    out = C.book({"craft_extra": {"500": [301], "999": [5]}}, [{"_craftGroup": GROUP}, {"_craftGroup": GROUP}, {"_craftGroup": 999}])
    assert out == {"500": {"craft_group": 500, "crafts": [101, 201, 301, 401, 501, 601, 701]}}    # 没有学习行的组不给
    assert C.book({}, [{"_craftGroup": GROUP}])["500"]["crafts"] == [101, 201, 401, 501, 601, 701]   # 指挥技能要先开启；没有 Aura 条件的 701 自带


def test_book_keeps_upgrades_of_crafts_and_opened_auras():
    state = {"craft_extra": {"500": [301]}, "craft_swap": {"500": {"101": 103, "301": 302}}}
    assert C.book(state, [{"_craftGroup": GROUP}])["500"]["crafts"] == [103, 201, 302, 401, 501, 601, 701]
