"""角色模块：角色同步的信封、5 套编成的保存 / 选套 / 重登、阵形、编进队伍的船员下船、锁定（不依赖游戏数据）。"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.clock import SystemClock                          # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_AIRSHIP, C_BACKPACK, C_ORBMENT, C_ROLE, S_ROLE   # noqa: E402
from server.modules import role as N                               # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import airship as AS                          # noqa: E402
from server.services import role_sync as RSY                       # noqa: E402
from server.services import team as TM                             # noqa: E402
from server.tests.test_role_data import design                      # noqa: E402

R1, R2, R3 = "role-local-201", "role-local-302", "role-local-201#1"


def team(starters, subs=()):
    return json.dumps([(list(row) + [None] * 4)[:4] for row in (starters, subs)], separators=(",", ":"))


A, B, C, E = team([R1]), team([R2]), team([R2], [R1]), TM.EMPTY


def main(starters, subs=()):
    """主编成的明细。"""
    rid = {R1: 201, R2: 302, R3: 201}
    return {"deploy": [rid[u] for u in starters], "deploy_uids": list(starters), "team_sub": [rid[u] for u in subs], "team_sub_uids": list(subs)}


def T(select, pc, sets, deploy=None):
    return {"select": select, "pc": pc, "sets": sets, "deploy": deploy or [TM.DEFAULT_DEPLOY] * TM.SETS}


class Game:
    """一个存档；call 走真实的路由和提交。"""

    def __init__(self, **saved):
        self.session = {"roles_owned": [201, 302], "role_dupes": {"201": [R3]}, **saved}
        self.router = Router()
        N.register(self.router)

    def call(self, cmd, ints=(), texts=()):
        ctx = Ctx(SystemClock(), self.session, design=design())
        return self.router.dispatch(ctx, Rpc.make(S_ROLE, u32=[[cmd], list(ints)], strs=[list(texts)]))

    def edit(self, text):
        """258 的应答（(套号, 编成)）和别的包。"""
        *rest, reply = self.call(N.EDIT_TEAM, texts=[text])
        assert reply.u32[0] == (N.EDIT_TEAM_REPLY,)
        return (reply.u32[1][0], reply.strs[0][0]), rest

    def sync(self):
        out = self.call(N.SYNC)
        role = [r for r in out if r.index == C_ROLE]
        assert role[0].u32 == ((RSY.SYNC_REPLY,), ()) and int(role[0].strs[0][0]) == len(role) - 1
        assert all(r.strs[0][1] == "" for r in role[1:-1])                 # 编成只在最后一片
        data = json.loads("".join(r.strs[0][0] for r in role[1:]))
        return data, json.loads(role[-1].strs[0][1]), out

    @property
    def main(self):
        return TM.main_uids(self.session)

    @property
    def teams(self):
        return self.session["teams"]


def test_new_save_starts_with_the_starter_in_the_first_set():
    g = Game()
    data, sets, _ = g.sync()
    assert sets == [json.loads(t) for t in (A, E, E, E, E)]
    assert data["team_select"] == 1 and data["max_number"] == -750 and data["additional_number"] == 800
    assert data["deployment"] == [[0, 2, 1, 2, 2, 2, 3, 2]] * 5 and data["roles_data"]["201"]["uid"] == R1
    assert data["roles_data"]["201"]["behavior"] == {"id": 2, "is_real": True} and "behavior" not in data["roles_data"]["302"]


def test_an_old_save_with_too_many_roles_gets_room_once():
    g = Game(role_dupes={"201": ["role-local-201#%d" % n for n in range(60)]}, role_max_extra=5)
    assert g.sync()[0]["max_number"] == 65 - 800                             # 62 个角色
    g.session["role_dupes"]["201"] += ["role-local-201#%d" % n for n in range(60, 70)]
    assert g.sync()[0]["max_number"] == 65 - 800
    g = Game(role_max_extra=20)
    assert g.sync()[0]["max_number"] == 70 - 800


def test_sync_splits_large_payload_and_keeps_teams_on_last_chunk():
    state = {"roles_owned": [201], "role_dupes": {"201": ["role-local-201#%d" % i for i in range(700)]}}
    msgs = RSY.messages(design(), state)
    assert int(msgs[0][2][0][0]) == len(msgs) - 1 >= 3
    roles = json.loads("".join(m[2][0][0] for m in msgs[1:]))["roles_data"]
    assert len(roles) == 701 and roles["1000000699"]["uid"] == "role-local-201#699"
    assert [m[2][0][1] != "" for m in msgs[1:]] == [False] * (len(msgs) - 2) + [True]


def test_save_goes_to_the_selected_set_and_becomes_the_main_team():
    g = Game()
    assert g.edit(B)[0] == (1, B) and g.main == [[R2], []]
    [r] = g.call(N.SELECT_TEAM, ints=[2])
    assert r.u32 == ((N.SELECT_TEAM_REPLY,), (2,)) and g.teams["select"] == 2 and g.main == [[R2], []]          # 空套：主编成不换
    assert g.edit(C)[0] == (2, C) and g.teams == T(2, 2, [B, C, E, E, E])
    assert {k: g.session[k] for k in main([])} == main([R2], [R1])
    assert g.sync()[0]["team_select"] == 2


def test_a_dupe_in_the_team_is_told_apart_from_the_base():
    g = Game()
    _, rest = g.edit(team([R3], [R2]))
    doing = {r.u32[1][0]: json.loads(r.strs[0][0])["id"] for r in rest if r.u32[0] == (564,)}
    assert doing == {201: 0, 1000000000: 2, 302: 3}                          # 本体下来、複製体上去
    assert g.main == [[R3], [R2]] and TM.in_teams(g.session) == {R3, R2}
    assert g.edit(team([R3, R1]))[0] == (1, team([R3, R1])) and g.main == [[R3, R1], []]


def test_selecting_another_set_switches_the_main_team_with_its_formation():
    g = Game(teams=T(1, 1, [A, C, E, E, E], [[1, 1]] + [[4, 4]] * 4), deploy_slots=[1, 1])
    g.call(N.SELECT_TEAM, ints=[2])
    assert g.main == [[R2], [R1]] and g.teams["pc"] == 2 and TM.slots(g.session)[:2] == [4, 4]
    g.call(N.SELECT_TEAM, ints=[3])
    assert g.teams["select"] == 3 and g.teams["pc"] == 2 and g.main == [[R2], [R1]]


def test_bad_saves_change_nothing_and_reply_the_old_set():
    g = Game(teams=T(1, 1, [A, B, E, E, E]))
    for junk in ("", "not json", "5", "[5]", E, team([], [R2]), team(["nobody"])):
        assert g.edit(junk)[0] == (1, A) and g.main == [[R1], []], junk
    assert g.edit(team([R2, "nobody"]))[0] == (1, B)                         # 不认识的去掉
    assert g.edit(team([R1, R1]))[0] == (1, A)                               # 重复的不换成另一只


def test_roles_joining_later_land_in_the_main_set():
    g = Game(teams=T(3, 2, [B, B, C, E, E]), deploy=[302, 201], deploy_uids=[R2])          # 剧情加入的只有角色 id
    assert g.sync()[1][:3] == [json.loads(t) for t in (B, team([R2, R1]), C)]


def test_old_saves_and_bad_shapes():
    load = lambda teams, **more: TM.load({"roles_owned": [201, 302], "teams": teams, **more})
    eight = [A, B, C, E, E, E, E, E]
    assert load({"select": 2, "pc": 2, "sets": eight}, **main([R2])) == T(2, 2, [A, B, C, E, E])
    assert load({"select": 2, "sets": eight}, **main([R2]))["pc"] == 2       # 没有 pc 的早期存档
    assert load({"select": 7, "pc": 8, "sets": eight}) == T(1, 1, [A, B, C, E, E])
    for bad in (None, ["x"], {"sets": [A, B]}, {"sets": [1] * 5}):
        assert load(bad) == T(1, 1, [A, E, E, E, E]), bad
    teams = {"select": 1, "pc": 2, "sets": [A, B, E, E, E]}
    assert load(teams, deploy_slots=[5, 5])["deploy"] == [[5, 5, 0, 2, 1, 2, 2, 2]] * 5       # 没有阵形：各套都用主编成那份
    assert load(dict(teams, deploy=[[0, 0]] * 5), deploy_slots=[1, 1])["deploy"][:2] == [[0, 0, 0, 2, 1, 2, 2, 2], [1, 1, 0, 2, 1, 2, 2, 2]]


def test_select_out_of_range_is_clamped():
    g = Game()
    assert g.call(N.SELECT_TEAM, ints=[9])[0].u32 == ((N.SELECT_TEAM_REPLY,), (5,)) and g.teams["select"] == 5
    assert g.call(N.SELECT_TEAM, ints=[0])[0].u32 == ((N.SELECT_TEAM_REPLY,), (1,))
    assert g.call(N.SELECT_TEAM)[0].u32 == ((N.SELECT_TEAM_REPLY,), (1,))


def test_orbments_follow_the_role_sync_only_when_roles_changed():
    g = Game(_orbment_dirty=True)                                            # 旧代码发的角色
    out = g.sync()[2]
    assert [r.u32 for r in out[-2:]] == [((RSY.ORBMENT_SYNC,), ())] * 2 and out[-1].index == C_ORBMENT
    assert not [r for r in g.sync()[2] if r.index == C_ORBMENT]


def test_bridge_push_sends_the_whole_sync_at_once():
    """旧代码中途重推角色同步（handlers.push_role_sync）。"""
    try:
        from server import legacy_bridge as B
        import handlers as H
    except Exception as e:                                                  # 旧实现要它自己的数据文件，CI 上没有
        pytest.skip("旧实现导入失败：%r" % e)

    class Conn:
        silent = False

        def __init__(self):
            self.state, self.sent = {"_orbment_dirty": True}, []
            self.out = self.sent.append

    old_push = H.push_role_sync
    try:
        B.install_role(design())
        conn = Conn()
        H.push_role_sync(conn)
        assert len(conn.sent) == 1 and len(conn.sent[0]) == 4               # 片数、一片、导力器片数、一片：一次发出
    finally:
        H.push_role_sync = old_push


def test_formation_is_per_set_and_only_the_main_one_is_used():
    g = Game(teams=T(1, 1, [A, E, E, E, E]))
    [r] = g.call(N.DEPLOY, ints=[3, 1, 4, 1])                               # 两人的队只发两对
    assert r.u32 == ((N.DEPLOY_REPLY,), (3, 1, 4, 1, 0, 2, 1, 2)) and g.session["deploy_slots"] == [3, 1, 4, 1, 0, 2, 1, 2]
    g.call(N.SELECT_TEAM, ints=[2])
    [r] = g.call(N.DEPLOY, ints=[6, 5, 6, 5, 9, 9, 0, 0, 1, 0])              # 重复、越界的去掉
    assert r.u32[1] == (6, 5, 0, 0, 1, 0, 0, 2) and g.session["deploy_slots"][:2] == [3, 1]
    data, _, _ = g.sync()
    assert data["deployment"] == [[3, 1, 4, 1, 0, 2, 1, 2], [6, 5, 0, 0, 1, 0, 0, 2]] + [TM.DEFAULT_DEPLOY] * 3
    g.edit(B)
    assert g.session["deploy_slots"][:2] == [6, 5] and g.teams["pc"] == 2
    g.call(N.SELECT_TEAM, ints=[1])
    assert g.session["deploy_slots"][:2] == [3, 1] and g.teams["pc"] == 1


def test_bad_formation_is_refused_and_replies_the_current_one():
    g = Game()
    for bad in ([], [1], [1, 2, 3]):
        [r] = g.call(N.DEPLOY, ints=bad)
        assert r.u32 == ((N.DEPLOY_REPLY,), tuple(TM.DEFAULT_DEPLOY))
    assert "deploy_slots" not in g.session


def lock_game():
    return Game(role_locked=[R2])


def test_lock_is_stored_per_instance_and_reply_has_both_u32_groups():
    g = lock_game()
    [r] = g.call(N.SET_LOCKED, texts=['{"201":true,"1000000000":true,"302":false,"999":true}'])
    assert r.u32 == ((N.SET_LOCKED_REPLY,), ()) and json.loads(r.strs[0][0]) == {"201": True, "1000000000": True, "302": False}
    assert g.session["role_locked"] == [R1, R3]
    [r] = g.call(N.SET_LOCKED, texts=["not json"])
    assert r.strs == (("{}",),) and g.session["role_locked"] == [R1, R3]


def cabin(crew, line=None):
    return {"cabin_id": 1, "origin_id": 1, "slot_id": 1, "level": 1, "crew": list(crew), "tech": [], "produce_line": line or {}}


@pytest.fixture
def ship(monkeypatch):
    """R2、R3 在生产的舱室里。上限加成不在这里测。"""
    monkeypatch.setattr(AS.Ship, "limits", lambda self: {"crew": 0})
    return Game(airship={**AS.new(), "cabins": {"1": cabin([R2, R3], {"1": {"recipe": 1}})}}, ship_bonus={"crew": 0})


def pushes(out):
    """飞行船 17 的名单，和 564 {同步键: 状态}。"""
    gone = [json.loads(r.strs[0][0])["remove_crew_list"] for r in out if r.index == C_AIRSHIP]
    return gone, {r.u32[1][0]: json.loads(r.strs[0][0])["id"] for r in out if r.u32[0] == (564,)}


def test_crew_put_into_the_team_leave_the_ship(ship):
    reply, rest = ship.edit(team([R1, R2]))
    assert reply == (1, team([R1, R2])) and ship.session["airship"]["cabins"]["1"]["crew"] == [R3]
    assert pushes(rest) == ([{R2: True}], {201: 2, 302: 2, 1000000000: AS.IDLE})            # 同舱剩下的人从生产变成待机
    assert ship.session["airship"]["cabins"]["1"]["produce_line"] == {}


def test_losing_a_crew_bonus_pushes_the_smaller_limits(ship, monkeypatch):
    ship.session["ship_bonus"] = {"crew": 5}
    monkeypatch.setattr(AS.Ship, "limits", lambda self: {"crew": len(self.st["cabins"]["1"]["crew"])})
    _, rest = ship.edit(team([R1, R2]))
    assert ship.session["ship_bonus"] == {"crew": 1} and [r for r in rest if r.index == C_BACKPACK]
    data = json.loads([r for r in rest if r.u32[0] == (RSY.SYNC_REPLY,)][1].strs[0][0])
    assert data["max_number"] == 51 - 800


def test_roles_on_an_expedition_cannot_join_a_team_or_leave_the_ship(ship):
    ship.session["airship"]["expeditions"] = {"1": {"members": [R2, R3]}}
    ship.session["teams"] = T(1, 1, [A, B, E, E, E])
    before = json.dumps(ship.session["airship"])
    assert ship.edit(team([R1, R2]))[0] == (1, A)
    ship.call(N.SELECT_TEAM, ints=[2])
    assert ship.teams["select"] == 2 and ship.teams["pc"] == 1 and ship.main == [[R1], []]
    [r] = ship.call(N.ON_OFF_SHIP, texts=['{"302":0}'])
    assert r.u32 == ((N.ON_OFF_SHIP_REPLY,), ()) and json.dumps(ship.session["airship"]) == before


def test_on_off_ship_drops_only_behavior_none_and_always_replies(ship):
    *rest, r = ship.call(N.ON_OFF_SHIP, texts=['{"302":0,"1000000000":11,"201":0,"77":0}'])
    assert r.u32 == ((N.ON_OFF_SHIP_REPLY,), ()) and pushes(rest) == ([{R2: True}], {302: 0, 1000000000: AS.IDLE})
    [r] = ship.call(N.ON_OFF_SHIP, texts=["[]"])
    assert r.u32 == ((N.ON_OFF_SHIP_REPLY,), ())
