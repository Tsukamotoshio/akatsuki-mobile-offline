"""角色模块：角色同步的信封、5 套编成的保存 / 选套 / 重登（不依赖游戏数据，旧实现用假的函数表代替）。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_ORBMENT, C_ROLE, S_ROLE                   # noqa: E402
from server.modules import role as N                               # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.tests.test_role_data import design                      # noqa: E402

A = '[["role-local-201","role-local-302",null,null],[null,null,null,null]]'
B = '[["r2",null,null,null],[null,null,null,null]]'
C = '[["r3",null,null,null],["r4",null,null,null]]'
D = '[["r7",null,null,null],[null,null,null,null]]'
E = N.EMPTY_TEAM


def T(select, pc, sets, deploy=None):
    """期望的 teams：阵形没动过就是各套都用旧实现那份（默认位置）。"""
    return {"select": select, "pc": pc, "sets": sets, "deploy": deploy or [N.DEFAULT_DEPLOY] * N.TEAM_SETS}


class Legacy:
    """旧实现的替身：只存一套编成；busy 里的 uid 在队里就拒绝保存（遠征中的船员）。"""

    def __init__(self, team=A):
        self.team, self.busy, self.saves, self.orbments = team, set(), [], None
        self.deploy, self.off = list(N.DEFAULT_DEPLOY), []

    def save_team(self, raw):
        try:
            rows = json.loads(raw)
        except ValueError:
            return None
        if not rows or not any(rows[0]) or self.busy & {u for row in rows for u in row}:
            return None
        self.saves.append(raw)
        self.team = raw
        return raw

    def providers(self):
        return {"role_extra": lambda rid, uid, data: None, "craft_data": lambda: {},
                "capacity": lambda: (-750, 800), "deployment": lambda: self.deploy,
                "save_deployment": lambda slots: setattr(self, "deploy", list(slots)), "off_ship": self.off.extend,
                "team": lambda: self.team, "save_team": self.save_team,
                "orbment_resync": lambda: self.orbments}


class Game:
    """一个存档 + 一个旧实现；call 走真实的路由和提交。relog 换一条新连接（会话状态只留存档里的键）。"""

    def __init__(self, legacy=None, saved=None):
        self.legacy = legacy or Legacy()
        self.session = {} if saved is None else {"teams": saved}
        self.router = Router()
        N.register(self.router)

    def call(self, cmd, ints=(), texts=()):
        ctx = Ctx(None, self.session, design=design(), legacy=self.legacy.providers())
        return self.router.dispatch(ctx, Rpc.make(S_ROLE, u32=[[cmd], list(ints)], strs=[list(texts)]))

    def sync(self):
        out = self.call(N.SYNC)
        role = [r for r in out if r.index == C_ROLE]
        assert role[0].u32 == ((N.SYNC_REPLY,), ()) and int(role[0].strs[0][0]) == len(role) - 1
        assert all(r.strs[0][1] == "" for r in role[1:-1])                 # 编成只在最后一片
        data = json.loads("".join(r.strs[0][0] for r in role[1:]))
        return data, json.loads(role[-1].strs[0][1]), out

    def relog(self):
        self.session = {"teams": json.loads(json.dumps(self.session["teams"]))}
        return self.sync()

    @property
    def teams(self):
        return self.session["teams"]


def test_first_sync_builds_five_sets_from_the_legacy_team():
    g = Game()
    data, sets, _ = g.sync()
    assert len(sets) == N.TEAM_SETS == 5 and sets[0] == json.loads(A) and all(N.is_empty(json.dumps(t)) for t in sets[1:])
    assert data["team_select"] == 1 and data["max_number"] == -750 and data["additional_number"] == 800
    assert data["deployment"] == [[0, 2, 1, 2, 2, 2, 3, 2]] * 5 and data["roles_data"]["201"]["uid"] == "role-local-201"
    assert g.teams == T(1, 1, [A, E, E, E, E])


def test_sync_splits_large_payload_and_keeps_teams_on_last_chunk():
    legacy = Legacy()
    prov = legacy.providers()
    prov["role_extra"] = lambda rid, uid, data: data.update(pad="界" * 400)          # 多字节字符，超过一片
    state = {"roles_owned": [201], "role_dupes": {"201": ["role-local-201#%d" % i for i in range(150)]}}
    teams, msgs = N.sync_messages(design(), state, prov)
    assert int(msgs[0][2][0][0]) == len(msgs) - 1 >= 3
    roles = json.loads("".join(m[2][0][0] for m in msgs[1:]))["roles_data"]
    assert len(roles) == 151 and roles["1000000149"]["uid"] == "role-local-201#149" and roles["201"]["pad"] == "界" * 400
    assert [m[2][0][1] != "" for m in msgs[1:]] == [False] * (len(msgs) - 2) + [True]


def test_save_goes_to_selected_set_and_reply_carries_set_number():
    g = Game()
    g.sync()
    [r] = g.call(N.EDIT_TEAM, texts=[B])
    assert r.u32 == ((N.EDIT_TEAM_REPLY,), (1,)) and r.strs == ((B,),)
    assert g.teams["sets"][0] == B and g.legacy.team == B
    [r] = g.call(N.SELECT_TEAM, ints=[2])
    assert r.u32 == ((N.SELECT_TEAM_REPLY,), (2,)) and g.teams["select"] == 2
    [r] = g.call(N.EDIT_TEAM, texts=[C])
    assert r.u32 == ((N.EDIT_TEAM_REPLY,), (2,)) and g.teams == T(2, 2, [B, C, E, E, E])


def test_selecting_a_filled_set_hands_it_to_legacy_once():
    g = Game(saved={"select": 1, "pc": 1, "sets": [A, B, E, E, E]})
    g.sync()
    g.call(N.SELECT_TEAM, ints=[2])
    assert g.legacy.team == B and g.teams["pc"] == 2 and g.legacy.saves == [B]
    g.call(N.SELECT_TEAM, ints=[2])                                         # 再选同一套：旧实现已经是它，不重复交
    assert g.legacy.saves == [B]


def test_selecting_an_empty_set_keeps_legacy_team_and_survives_relog():
    g = Game(saved={"select": 2, "pc": 2, "sets": [A, B, E, E, E]}, legacy=Legacy(B))
    g.sync()
    g.call(N.SELECT_TEAM, ints=[3])
    assert g.teams["select"] == 3 and g.teams["pc"] == 2 and g.legacy.team == B
    data, sets, _ = g.relog()
    assert data["team_select"] == 3 and N.is_empty(json.dumps(sets[2])) and sets[1] == json.loads(B) and sets[0] == json.loads(A)


def test_rejected_save_changes_nothing_and_replies_the_old_set():
    g = Game(saved={"select": 1, "pc": 1, "sets": [A, B, E, E, E]})
    g.sync()
    g.legacy.busy = {"r9"}
    bad = '[["r9",null,null,null],[null,null,null,null]]'
    [r] = g.call(N.EDIT_TEAM, texts=[bad])
    assert r.u32 == ((N.EDIT_TEAM_REPLY,), (1,)) and r.strs == ((A,),) and g.teams["sets"][0] == A and g.legacy.team == A
    for junk in ("", "not json", E):                                        # 坏数据、空队也一样
        [r] = g.call(N.EDIT_TEAM, texts=[junk])
        assert r.strs == ((A,),) and g.teams == T(1, 1, [A, B, E, E, E])


def test_rejected_select_keeps_pc_so_relog_does_not_overwrite_the_selected_set():
    g = Game(saved={"select": 2, "pc": 2, "sets": [A, B, E, E, E]}, legacy=Legacy(B))
    g.sync()
    g.legacy.busy = {"role-local-201"}                                      # 第 1 套里有人在遠征：旧实现不收
    g.call(N.SELECT_TEAM, ints=[1])
    assert g.teams["select"] == 1 and g.teams["pc"] == 2 and g.legacy.team == B
    data, sets, _ = g.relog()
    assert data["team_select"] == 1 and sets[0] == json.loads(A) and sets[1] == json.loads(B)


def test_legacy_team_changed_behind_our_back_lands_in_the_pc_slot():
    g = Game(saved={"select": 3, "pc": 2, "sets": [A, B, C, E, E]}, legacy=Legacy(B))
    g.legacy.team = D                                                       # 剧情入队等：旧实现自己改了它那套
    _, sets, _ = g.sync()
    assert sets[1] == json.loads(D) and sets[2] == json.loads(C) and sets[0] == json.loads(A)


def test_crash_between_the_two_saves_does_not_overwrite_another_set():
    """选第 2 套时旧实现先落盘（它那套 = B），teams 的 pc 还没来得及写成 2 就停服：重登不能把 B 盖到第 1 套上。"""
    g = Game(saved={"select": 1, "pc": 1, "sets": [A, B, C, E, E]}, legacy=Legacy(B))
    _, sets, _ = g.sync()
    assert [json.dumps(t, separators=(",", ":")) for t in sets[:3]] == [A, B, C] and g.teams["pc"] == 2
    spaced = json.dumps(json.loads(C), indent=1)                            # 写法不同也认得出是同一套
    assert N.load_teams({"select": 1, "pc": 1, "sets": [A, B, C, E, E]}, spaced)["pc"] == 3


def test_select_keeps_what_legacy_actually_stored():
    g = Game(saved={"select": 1, "pc": 1, "sets": [A, C, E, E, E]})
    g.sync()
    g.legacy.save_team = lambda raw: B                                      # 旧实现滤掉了已经不在的角色
    g.call(N.SELECT_TEAM, ints=[2])
    assert g.teams == T(2, 2, [A, B, E, E, E])


def test_old_saves_and_bad_shapes():
    eight = [A, B, C, E, E, E, E, E]
    assert N.load_teams({"select": 2, "pc": 2, "sets": eight}, B) == T(2, 2, [A, B, C, E, E])
    assert N.load_teams({"select": 2, "sets": eight}, B)["pc"] == 2         # 没有 pc 的早期存档：旧实现存的是选中那套
    assert N.load_teams({"select": 7, "pc": 8, "sets": eight}, A) == T(1, 1, [A, B, C, E, E])
    # 越界的套号按第 1 套算；旧实现那套和哪一套都对不上时写进 pc 的位置（客户端只发 1–5，正常存档到不了这里）
    assert N.load_teams({"select": 7, "pc": 8, "sets": eight}, D) == T(1, 1, [D, B, C, E, E])
    fresh = T(1, 1, [A, E, E, E, E])
    for bad in (None, ["x"], {"sets": [A, B]}, {"sets": [1] * 5}, {"select": "x", "pc": True, "sets": [A] * 5}):
        got = N.load_teams(bad, A)
        assert got == fresh or (bad == {"select": "x", "pc": True, "sets": [A] * 5} and got["select"] == got["pc"] == 1), bad


def test_select_out_of_range_is_clamped():
    g = Game()
    g.sync()
    assert g.call(N.SELECT_TEAM, ints=[9])[0].u32 == ((N.SELECT_TEAM_REPLY,), (5,)) and g.teams["select"] == 5
    assert g.call(N.SELECT_TEAM, ints=[0])[0].u32 == ((N.SELECT_TEAM_REPLY,), (1,))
    assert g.call(N.SELECT_TEAM)[0].u32 == ((N.SELECT_TEAM_REPLY,), (1,))


def test_orbment_resync_follows_the_role_sync():
    g = Game()
    g.legacy.orbments = '{"orbments":{}}'
    _, _, out = g.sync()
    tail = [r for r in out if r.index == C_ORBMENT]
    assert out[-2:] == tail and tail[0].strs == (("1",),) and tail[1].strs == (('{"orbments":{}}',),)
    assert tail[0].u32 == ((N.ORBMENT_SYNC,), ())


def test_unchanged_sync_does_not_dirty_the_save():
    g = Game(saved=T(1, 1, [A, E, E, E, E]))
    before = g.session["teams"]
    g.sync()
    assert g.session["teams"] is before                                     # 内容没变就不写回（也就不落盘）


def test_bridge_push_sends_whole_sync_at_once_and_respects_quiet_mode():
    """旧代码中途重推角色同步（handlers.push_role_sync）：整套同步一次发出、编成有变化就写回并落盘；静默段不推。"""
    import pytest
    try:
        from server import legacy_bridge as B
        import handlers as H
        import quests as Q
    except Exception as e:                                                  # 旧实现要它自己的数据文件，CI 上没有
        pytest.skip("旧实现导入失败：%r" % e)
    legacy = Legacy()
    legacy.orbments = '{"orbments":{}}'

    class Conn:
        silent = False

        def __init__(self):
            self.state, self.sent, self.saved = {"teams": None}, [], 0

        def providers(self):
            return legacy.providers()

        def out(self, msgs):
            self.sent.append(msgs)

    old_push, old_persist = H.push_role_sync, Q.persist
    try:
        Q.persist = lambda conn: setattr(conn, "saved", conn.saved + 1)
        B.install_role(design())
        conn = Conn()
        H.push_role_sync(conn)
        assert len(conn.sent) == 1 and len(conn.sent[0]) == 4               # 片数、一片、导力器片数、一片：一次发出
        assert conn.state["teams"] == T(1, 1, [A, E, E, E, E]) and conn.saved == 1
        H.push_role_sync(conn)
        assert conn.saved == 1                                              # 编成没变不落盘
        conn.silent = True                                                  # 跳过教学的静默段
        H.push_role_sync(conn)
        assert len(conn.sent) == 2
    finally:
        H.push_role_sync, Q.persist = old_push, old_persist


def test_deploy_is_per_set_and_follows_legacy_only_for_its_set():
    g = Game()
    g.sync()
    [r] = g.call(N.DEPLOY, ints=[3, 1, 4, 1])                               # 两人的队只发两对
    assert r.u32 == ((N.DEPLOY_REPLY,), (3, 1, 4, 1, 0, 2, 1, 2)) and g.legacy.deploy == [3, 1, 4, 1, 0, 2, 1, 2]
    g.call(N.SELECT_TEAM, ints=[2])                                         # 空套：旧实现不换
    [r] = g.call(N.DEPLOY, ints=[6, 5, 6, 5, 9, 9, 0, 0, 1, 0])               # 重复、越界的去掉，多的照收到 4 个为止
    assert r.u32[1] == (6, 5, 0, 0, 1, 0, 0, 2) and g.legacy.deploy == [3, 1, 4, 1, 0, 2, 1, 2]
    data, _, _ = g.sync()
    assert data["deployment"][:2] == [[3, 1, 4, 1, 0, 2, 1, 2], [6, 5, 0, 0, 1, 0, 0, 2]]
    assert data["deployment"][2:] == [N.DEFAULT_DEPLOY] * 3
    g.call(N.EDIT_TEAM, texts=[B])                                          # 第 2 套交给旧实现：这套的阵形一起交过去
    assert g.legacy.deploy == [6, 5, 0, 0, 1, 0, 0, 2] and g.teams["pc"] == 2
    g.call(N.SELECT_TEAM, ints=[1])                                         # 换回第 1 套：阵形一起交过去
    assert g.legacy.deploy == [3, 1, 4, 1, 0, 2, 1, 2] and g.teams["pc"] == 1
    g.call(N.SELECT_TEAM, ints=[2])
    assert g.legacy.deploy == [6, 5, 0, 0, 1, 0, 0, 2] and g.teams["pc"] == 2
    data, _, _ = g.relog()
    assert data["deployment"][1] == [6, 5, 0, 0, 1, 0, 0, 2] and data["team_select"] == 2


def test_bad_deploy_is_refused_and_replies_the_current_one():
    g = Game()
    g.sync()
    for bad in ([], [1], [1, 2, 3]):
        [r] = g.call(N.DEPLOY, ints=bad)
        assert r.u32 == ((N.DEPLOY_REPLY,), tuple(N.DEFAULT_DEPLOY))
    assert g.legacy.deploy == N.DEFAULT_DEPLOY


def test_old_save_without_deploy_takes_the_legacy_one_for_every_set():
    legacy = Legacy()
    legacy.deploy = [5, 5, 4, 4, 3, 3, 2, 2]
    teams = N.load_teams({"select": 1, "pc": 1, "sets": [A, E, E, E, E]}, A, legacy.deploy)
    assert teams["deploy"] == [[5, 5, 4, 4, 3, 3, 2, 2]] * 5
    teams = N.load_teams(dict(teams, pc=2, deploy=[[0, 0]] * 5), E, [1, 1])   # 旧实现那份写回 pc 那套；坏的整理好
    assert teams["deploy"][1] == [1, 1, 0, 2, 1, 2, 2, 2] and teams["deploy"][0] == [0, 0, 0, 2, 1, 2, 2, 2]


def lock_game():
    g = Game()
    g.session.update(roles_owned=[201, 302], role_dupes={"201": ["role-local-201#1"]}, role_locked=["role-local-302"])
    return g


def test_lock_is_stored_per_instance_and_reply_has_both_u32_groups():
    g = lock_game()
    [r] = g.call(N.SET_LOCKED, texts=['{"201":true,"1000000000":true,"302":false,"999":true}'])
    assert r.u32 == ((N.SET_LOCKED_REPLY,), ()) and json.loads(r.strs[0][0]) == {"201": True, "1000000000": True, "302": False}
    assert g.session["role_locked"] == ["role-local-201", "role-local-201#1"]
    [r] = g.call(N.SET_LOCKED, texts=["not json"])
    assert r.strs == (("{}",),) and g.session["role_locked"] == ["role-local-201", "role-local-201#1"]


def test_on_off_ship_drops_only_behavior_none_and_always_replies():
    g = lock_game()
    [r] = g.call(N.ON_OFF_SHIP, texts=['{"302":0,"1000000000":11,"201":0,"77":0}'])
    assert r.u32 == ((N.ON_OFF_SHIP_REPLY,), ()) and g.legacy.off == ["role-local-302", "role-local-201"]
    [r] = g.call(N.ON_OFF_SHIP, texts=["[]"])
    assert r.u32 == ((N.ON_OFF_SHIP_REPLY,), ()) and g.legacy.off == ["role-local-302", "role-local-201"]
