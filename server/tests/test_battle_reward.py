"""打赢一场的奖励（services/battle_reward）。不依赖游戏数据，表是假的。"""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                 # noqa: E402
from server.services import battle_flow as BF                      # noqa: E402
from server.services import battle_reward as BR                    # noqa: E402
from server.services.battle import state as S                      # noqa: E402
from server.services.rewards import Rewards                        # noqa: E402
from server.tests.test_battle_skill import battle, unit            # noqa: E402

TABLES = {
    "role": {1: {"_id": 1, "_levelGroup": 1, "_avatarId": 1, "_roleGroup": 1}, 2: {"_id": 2, "_levelGroup": 1, "_avatarId": 2, "_roleGroup": 2}, 50: {"_id": 50, "_avatarId": 0, "_exp": 20, "_giftGroup": 0}, 51: {"_id": 51, "_avatarId": 0, "_exp": 0, "_giftGroup": 7}},
    "level": {1: {"_lvMin": 1, "_lvMax": 3, "_ivalIdStart": 1}},
    "level_ival": {i: {"_xpCap": 100, "_lvAutoUpdate": True} for i in (1, 2, 3)},
    "giftbox": {7: {"_typeData": [1, 1], "_pidData": [32, 33], "_amountData": [5, 6]}, 8: {"_typeData": [1], "_pidData": [16], "_amountData": [10000]}},
    "skill": {90: {"_add1": 900, "_add1_param": [0, 8, 0, 0, 0, 0]}, 91: {"_add1": 901, "_add1_param": [0, 8, 0, 0, 0, 0]}},
    "status": {900: {"_case": BR.GIFT}, 901: {"_case": 516}},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(rid)


def fight(*passives, **extra):
    ours = [unit(S.PLAYER, (0, 0)), unit(S.PLAYER, (1, 0))]
    for i, u in enumerate(ours, 1):
        u.update(uid="role-local-%d" % i, role=i)
    ours[0]["passives"] = list(passives)
    b = battle(ours[:1], [unit(S.ENEMY, (5, 5), hp=0)])
    return {**b, "bench": [{**ours[1], "order": 1}], "waves": [{"roles": [50, 51], "lv": 3}, {"roles": [50], "lv": 1}], **extra}


def earned(b, chance=100):
    return BR.earned(Design(), Rewards(TABLES["giftbox"], {}), b, chance, random.Random(0))


def test_every_enemy_of_every_wave_counts():
    assert earned(fight()) == ((20 + 4) + (0 + 4) + 20, {32: 5, 33: 6})


def test_sepith_from_kills_goes_to_all_seven():
    assert earned(fight(sepith=2))[1] == {**{t: 2 for t in range(32, 39)}, 32: 7, 33: 8}


def test_a_passive_gift_is_opened_by_chance():
    assert earned(fight(90, 91))[1] == {32: 5, 33: 6, 16: 10000} and 16 not in earned(fight(90), 0)[1]


def test_the_whole_team_levels_and_the_old_key_moves():
    s = {"roles_owned": [1, 2], "role_lv": {"1": {"lv": 1, "xp": 90}}}
    levels = BR.level_up(Design(), s, fight(), 120)
    assert [(uid, old, new) for _, uid, _, old, new in levels] == [("role-local-1", 1, 3), ("role-local-2", 1, 2)]
    assert s["role_lv"] == {"role-local-1": {"lv": 3, "xp": 0}, "role-local-2": {"lv": 2, "xp": 20}}


def test_the_result_always_has_two_exp_entries():
    out = BR.result_json(50, {32: 1}, [(0, "u", 1, 3, 4), (1, "v", 2, 3, 3)])
    assert out["sepiths"] == {"32": 1} and len(out["exps"]["0"]) == 2 and out["exps"]["1"] == [{"old_lv": 3, "new_lv": 3, "exp": 50}, {"old_lv": 1, "new_lv": 1, "exp": 0}]


def test_a_duplicate_keeps_its_own_level():
    s = {"roles_owned": [1], "role_dupes": {"1": ["role-local-1#2"]}, "role_lv": {"1": {"lv": 2, "xp": 5}}}
    b = fight()
    b["units"][0]["uid"], b["bench"] = "role-local-1#2", []
    BR.level_up(Design(), s, b, 10)
    assert s["role_lv"] == {"1": {"lv": 2, "xp": 5}, "role-local-1#2": {"lv": 1, "xp": 10}}


def test_guild_and_ship_bonuses_apply_but_not_to_mira(monkeypatch):
    given = []
    monkeypatch.setattr("server.services.guild.sepith", lambda design, g: [(100, 2)])                  # 每个敌人必得 2 个
    monkeypatch.setattr(BF, "battle_bonus", lambda design, session: (0, 100))
    monkeypatch.setattr("server.services.battle.damage.load", lambda: {"gift_chance": 100})
    monkeypatch.setattr(BF, "give", lambda ctx, got: given.append(got["currency"]))
    ctx = Ctx(None, {"roles_owned": [1, 2], "battle_result": {}, "dungeon_run": {}}, design=Design())
    out, levels = BF.earn(ctx, fight(90))
    ctx.commit()
    assert out["exps"]["0"][0]["exp"] == 48 and not levels and not ctx.out
    assert given == [{16: 10000, 32: (5 + 6) * 2, 33: (6 + 6) * 2, **{t: 6 * 2 for t in range(34, 39)}}]
    assert out["sepiths"] == {str(t): n for t, n in given[0].items()} and set(ctx.session["role_lv"]) == {"role-local-1", "role-local-2"}


def test_items_and_currency_are_shown_on_top_of_the_battle_reward():
    out = {"items": {"7": 1}, "sepiths": {"32": 5}}
    BR.show(out, {"items": {7: 2, 8: 1}, "currency": {32: 1, 16: 9}, "roles": {302: 1}})
    assert out == {"items": {"7": 3, "8": 1}, "sepiths": {"32": 6, "16": 9}}
