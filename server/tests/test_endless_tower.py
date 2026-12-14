"""无限之塔的同步和编成（services/endless_tower、modules/endless_tower）、每日补满的钥匙（services/energy）。不依赖游戏数据，表是假的。"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_ENDLESS_TOWER, S_ENDLESS_TOWER            # noqa: E402
from server.modules import endless_tower as N                      # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import endless_tower as ET                    # noqa: E402
from server.services import energy as EN                           # noqa: E402

JST = timezone(timedelta(hours=9))
MONDAY = datetime(2026, 12, 14, 12, 0, tzinfo=JST)                 # 业务日 12-14 周一


def cron(cid, action, group, energy=0, wday="", year="", month="", day="", hour="6", repeat=0):
    return cid, {"_id": cid, "_action": action, "_intargs": [group, 0, energy, 0], "_wday": wday, "_year": year, "_month": month,
                 "_day": day, "_hour": hour, "_minute": "0", "_repeattimes": repeat, "_strargs": ["", "", "", ""]}


TABLES = {
    "cron": dict([cron(5001, 4, 0, 4096, year="2019", month="12", day="19"), cron(5002, 5, 0, year="2030", month="12", day="31"),
                  cron(5003, 4, 1, 5001, year="2020", month="5", day="14"), cron(5004, 5, 1, year="2020", month="6", day="4"),
                  cron(5005, 4, 2, 5002, wday="1,2,5"), cron(5006, 5, 2, wday="2,3,6", hour="5"),
                  cron(5007, 4, 3, 5003, wday="1,3,6"), cron(5008, 5, 3, wday="2,4,7", hour="5")]),
    "energy": {t: {"_energyDefault": d, "_energyCapDefault": d, "_energyAutoFillType": ft, "_energyAutoFillParam": p, "_energyAutoFillAmount": a}
               for t, (d, ft, p, a) in {1: (40, 0, "360", 1), 16: (8, 0, "3600", 1), 17: (3, 0, "3600", 1), 256: (3, 0, "21600", 1),
                                        4096: (10, 0, "900", 1), 5002: (15, 1, "0,1,2,3,4,5,6", 15),
                                        5003: (15, 1, "0", 15)}.items()},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(int(rid))


D = Design()
MAIN = '[["role-local-1","role-local-2","role-local-3","role-local-4"],["role-local-5",null,null,null]]'
DEPLOY = [0, 2, 1, 2, 2, 2, 3, 2]
DEFAULT = ET.default_team(MAIN, DEPLOY)
OWNED = ["role-local-%d" % i for i in range(1, 6)]


class Legacy(dict):
    def __init__(self):
        super().__init__(team=lambda: MAIN, deployment=lambda: DEPLOY)


def call(session, cmd, ints=(), strs=()):
    router = Router()
    N.register(router)
    ctx = Ctx(FixedClock(MONDAY), session, design=D, legacy=Legacy())
    return router.dispatch(ctx, Rpc.make(S_ENDLESS_TOWER, s32=[[cmd], list(ints)], strs=[list(strs)]))


def test_default_team_is_the_current_main_team_flattened():
    assert DEFAULT == (["role-local-1", "role-local-2", "role-local-3", "role-local-4", "role-local-5"], DEPLOY)
    assert ET.default_team('[["a",null,"b",null],["c",null,null,null]]', DEPLOY)[0] == ["a", "b"]     # 先发不满 4 人不带替补
    assert ET.default_team("坏", None) == ([], [])


def test_sync_gives_teams_only_for_groups_open_today():
    teams, remain, deploys = (json.loads(x) for x in ET.sync_strings(D, MONDAY.date(), {}, DEFAULT, OWNED))
    assert set(teams) == {"0", "2"} and teams["0"] == DEFAULT[0] and deploys["2"] == DEPLOY   # 周一（cron 星期 2）；限时塔（组 1）早关了
    assert remain == []
    saved = {"3": {"members": ["role-local-9"], "deploy": [1] * 8}}
    teams, _, deploys = (json.loads(x) for x in ET.sync_strings(D, MONDAY.date() + timedelta(days=1), saved, DEFAULT, OWNED + ["role-local-9"]))
    assert set(teams) == {"0", "3"} and teams["3"] == ["role-local-9"] and deploys["3"] == [1] * 8   # 周二：主塔和组 3


def test_sync_drops_roles_no_longer_owned():
    saved = {"0": {"members": ["role-local-9", "role-local-2"], "deploy": [1] * 8}, "2": {"members": ["role-local-9"], "deploy": [1] * 8}}
    teams, _, deploys = (json.loads(x) for x in ET.sync_strings(D, MONDAY.date(), saved, DEFAULT, OWNED))
    assert teams["0"] == ["role-local-2"] and deploys["0"] == [1] * 8
    assert teams["2"] == DEFAULT[0] and deploys["2"] == DEPLOY                # 一个都不剩：用当前那套编成


def test_save_team_checks_group_and_members():
    owned = ["role-local-1", "role-local-2", "role-local-7"]
    out, members, deploy = ET.save_team({}, D, 2, ["role-local-7", "role-local-1"], [3, 2, 1, 2, 2, 2, 0, 2], DEFAULT, owned)
    assert out == {"2": {"members": ["role-local-7", "role-local-1"], "deploy": [3, 2, 1, 2, 2, 2, 0, 2]}}
    assert ET.save_team(out, D, 2, ["role-local-2"], [], DEFAULT, owned)[2] == [3, 2, 1, 2, 2, 2, 0, 2]   # 只带塔组：站位沿用
    for group, members in ((9, ["role-local-1"]), (2, []), (2, ["role-local-1", "role-local-1"]), (2, ["role-local-99"]), (2, ["role-local-1"] * 9)):
        try:
            ET.save_team({}, D, group, members, DEPLOY, DEFAULT, owned)
        except ValueError:
            continue
        raise AssertionError((group, members))


def test_routes_sync_and_edit_team():
    s = {"roles_owned": [1, 2, 3, 4, 5]}
    [sync] = call(s, 2)
    assert sync.index == C_ENDLESS_TOWER and sync.s32 == ((4098,), (0, 1)) and set(json.loads(sync.strs[0][0])) == {"0", "2"}
    [edit] = call(s, 4, (2, 1, 2, 0, 2, 2, 2, 3, 2), ("role-local-3", "role-local-1"))
    assert edit.s32 == ((4100,), (0,)) and json.loads(edit.strs[0][0]) == ["role-local-3", "role-local-1"]
    assert s[ET.KEY]["2"]["deploy"] == [1, 2, 0, 2, 2, 2, 3, 2]
    [bad] = call(s, 4, (2,), ("role-local-999",))
    assert bad.s32 == ((4100,), (ET.INVALID_TOWER_ID,)) and s[ET.KEY]["2"]["members"] == ["role-local-3", "role-local-1"]
    assert json.loads(call(s, 2)[0].strs[0][0])["2"] == ["role-local-3", "role-local-1"]


def test_daily_fill_keys_top_up_once_per_business_day():
    rules = EN.Rules(D)
    assert 5002 in rules.types
    s, t = {}, MONDAY.timestamp()
    assert EN.get(s, rules, 5002, t) == 15
    EN.spend(s, rules, 5002, 12, t)
    assert EN.get(s, rules, 5002, t + 3600) == 3                          # 同一个业务日不补
    assert EN.get(s, rules, 5002, t + 86400) == 15                        # 第二天 06:00 以后补满
    EN.grant(s, rules, 5002, 10, t + 86400)
    assert EN.get(s, rules, 5002, t + 2 * 86400) == 25                   # 买来的超过补满量不往下压


def test_daily_fill_only_on_listed_weekdays():
    rules = EN.Rules(D)
    s, t = {}, MONDAY.timestamp()
    EN.spend(s, rules, 5003, 12, t)
    assert EN.get(s, rules, 5003, t + 86400) == 3                         # 周二不在补满日里
    assert EN.get(s, rules, 5003, t + 6 * 86400) == 15                    # 周日补满
