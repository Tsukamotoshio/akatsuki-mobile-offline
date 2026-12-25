"""导力器：插拔石英、石英升级、开槽 / 强化槽、同步（不依赖游戏数据，表是假的）。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.ids import C_BACKPACK, C_ORBMENT, C_ROLE, C_STAR_PLATE, S_ORBMENT    # noqa: E402
from server.modules import orbment as N                            # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402
from server.services import bag as B                              # noqa: E402
from server.services import role_sync as RSY                       # noqa: E402
from server.services.orbment import Orbments                       # noqa: E402
from server.tests.counting import Counted  # noqa: E402

HP1, HP2, ATK1, ATK1B, FIRE1, MASTER, MASTER2, ORE = 300001, 300002, 300101, 300102, 300201, 94000, 94001, 501
UID = "role-local-201"


def quartz(qid, qtype, group, element, rank, cost=160001, nxt=0, xp=0):
    return {"_id": qid, "_type": qtype, "_group": group, "_elementType": element, "_rank": rank, "_costOnUpgrade": cost,
            "_rankOnUpgrade": nxt, "_xpOnUpgrade": xp}


TABLES = {
    "role": {201: {"_roleGroup": 201, "_avatarId": 0, "_orbment": 7, "_levelGroup": 0, "_weapon": 0, "_armor": 0}},
    # 两条线：中心 → 1 → 6 → 5、中心 → 4 → 3 → 2；槽 6 只能装属性 5 的石英；槽 1 / 5 / 6 默认开着
    "orbment": {7: {"_id": 7, "_defaultMasterQuartz": 0, "_links": ["0,1,6,5", "0,4,3,2", "", ""],
                    "_slotElementTypes": [0, 0, 0, 0, 0, 5], "_slotDefaultRanks": [1, 0, 0, 0, 1, 1],
                    "_slotDefaultQuartzs": [HP1, 0, 0, 0, 0, 0], "_slotCostsOnUnlock": [150001, 150002, 150003, 150004, 0, 0],
                    "_slotCostsOnUpgrade": ["150011,150012", "150011", "150011", "150011", "150011", "150011"],
                    "_slotEpsOnUpgrade": ["37,50", "75", "50", "37", "75", "50"]}},
    "quartz": {10001: quartz(10001, 2, 2, 1, 1, nxt=HP2), 10002: quartz(10002, 2, 2, 1, 2, cost=0),
               10101: quartz(10101, 2, 3, 2, 1), 10102: quartz(10102, 2, 3, 2, 1),
               10201: quartz(10201, 2, 4, 5, 1), 20000: quartz(20000, 1, 0, 0, 1, cost=160009, nxt=MASTER2, xp=10),
               20001: quartz(20001, 1, 0, 0, 2)},
    "item": {HP1: {"_class": 6, "_param1": 10001}, HP2: {"_class": 6, "_param1": 10002}, ATK1: {"_class": 6, "_param1": 10101},
             ATK1B: {"_class": 6, "_param1": 10102}, FIRE1: {"_class": 6, "_param1": 10201},
             MASTER: {"_class": 7, "_param1": 20000}, MASTER2: {"_class": 7, "_param1": 20001}, ORE: {"_class": 3}},
    "cost": {150001: {"_currType": [32], "_currAmount": [100], "_itemId": [], "_itemAmount": []},
             150002: {"_currType": [33], "_currAmount": [100], "_itemId": [], "_itemAmount": []},
             150004: {"_currType": [32], "_currAmount": [50], "_itemId": [], "_itemAmount": []},
             150011: {"_currType": [32], "_currAmount": [300], "_itemId": [], "_itemAmount": []},
             150012: {"_currType": [32], "_currAmount": [600], "_itemId": [], "_itemAmount": []},
             160001: {"_currType": [32, 0], "_currAmount": [30, 0], "_itemId": [ORE, 0], "_itemAmount": [1, 0]},
             160009: {"_currType": [32], "_currAmount": [10], "_itemId": [], "_itemAmount": []}},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(rid)


O = Orbments(Design())
ORB = TABLES["orbment"][7]


def q(slot, a=1, attr=None, loc=3):
    return {"a": a, "slot": slot, "bp": 8, "loc": loc, **({"attr": attr} if attr else {})}


def test_insert_rules_follow_the_client():
    ranks = O.ranks(ORB, {})
    assert ranks == {1: 1, 2: 0, 3: 0, 4: 0, 5: 1, 6: 1}
    hp, atk, fire, master = (O.quartz(i) for i in (HP1, ATK1, FIRE1, MASTER))
    assert O.can_insert(ORB, ranks, {}, 0, master) and not O.can_insert(ORB, ranks, {}, 0, hp)       # 槽 0 只装核心回路
    assert O.can_insert(ORB, ranks, {}, 1, hp) and not O.can_insert(ORB, ranks, {}, 1, master)
    assert not O.can_insert(ORB, ranks, {}, 2, hp)                                                   # 锁着
    assert not O.can_insert(ORB, ranks, {}, 6, hp) and O.can_insert(ORB, ranks, {}, 6, fire)         # 属性槽
    assert not O.can_insert(ORB, ranks, {}, 1, O.quartz(HP2))                                        # 石英 2 级、槽 1 级
    assert not O.can_insert(ORB, ranks, {5: 3}, 1, atk) and O.can_insert(ORB, ranks, {1: 3}, 1, atk)  # 同组只能一个（换同一槽可以）
    assert not O.can_insert(ORB, ranks, {}, 7, hp) and not O.can_insert(ORB, ranks, {}, 1, None)


def test_slot_costs_follow_links_and_ranks():
    ranks = O.ranks(ORB, {})
    assert O.unlock_cost(ORB, ranks, 4) == 150004                                    # 紧挨中心
    assert O.unlock_cost(ORB, ranks, 3) is None                                      # 前面的 4 还锁着
    assert O.unlock_cost(ORB, {**ranks, 4: 1}, 3) == 150003                          # 4 开了，3 就能开
    assert O.unlock_cost(ORB, {**ranks, 4: 1, 3: 1}, 2) == 150002
    assert O.unlock_cost(ORB, ranks, 1) is None                                      # 已经开了
    assert O.upgrade_cost(ORB, ranks, 1) == 150011 and O.upgrade_cost(ORB, {**ranks, 1: 2}, 1) == 150012
    assert O.upgrade_cost(ORB, {**ranks, 1: 3}, 1) is None and O.upgrade_cost(ORB, ranks, 2) is None
    assert O.max_rank(ORB, 1) == 3 and O.max_rank(ORB, 2) == 2
    assert O.ranks(ORB, {"ranks": {"1": 9, "2": 1}}) == {1: 3, 2: 1, 3: 0, 4: 0, 5: 1, 6: 1}


def test_quartz_upgrade_needs_cost_row_next_item_and_master_xp():
    assert O.upgrade(HP1, 0) == (HP2, 160001)
    assert O.upgrade(HP2, 0) is None                                                 # 没有下一级
    assert O.upgrade(MASTER, 9) is None and O.upgrade(MASTER, 10) == (MASTER2, 160009)
    assert O.upgrade(ORE, 0) is None


class Game:
    def __init__(self, items, books=None, money=0):
        self.session = {"roles_owned": [201], "items": items, "item_slot_next": 100, "orbments": books or {},
                        "currencies": {"32": money, "33": money}}
        self.router = Router()
        N.register(self.router)
        self.legacy = {"role_extra": None}
        self.calls = Counted()

    def call(self, cmd, *ints, uid=UID):
        ctx = Ctx(None, self.session, design=Design(), legacy=self.legacy, events=self.calls)
        return self.router.dispatch(ctx, Rpc.make(S_ORBMENT, u32=[[cmd], list(ints)], strs=[[uid]]))

    @property
    def mine(self):
        return self.session["orbments"].get(UID, {})


def orb_reply(out):
    return [(r.u32, r.strs) for r in out if r.index == C_ORBMENT]


def bag_change(out):
    return [json.loads(r.strs[0][0])["backpack_type"] for r in out if r.index == C_BACKPACK]


def test_insert_hides_it_from_storage_and_pushes_before_the_reply():
    g = Game({"300001": q(5)})
    out = g.call(N.INSERT, 1, 5, 5)
    assert orb_reply(out)[0] == (((N.INSERT_REPLY,), (1, 5)), ((UID,),))
    assert [r.index for r in out][:2] == [C_BACKPACK, C_ORBMENT] and out[-1].index == C_ROLE
    # 应答之后整个 512（片数、各片），面板才会刷新；最后 561
    cmds = [r.u32[0][0] for r in out if r.index == C_ORBMENT]
    assert cmds[0] == N.INSERT_REPLY and set(cmds[1:]) == {N.SYNC_REPLY}
    pieces = [r.strs[0][0] for r in out if r.index == C_ORBMENT and r.u32[0][0] == N.SYNC_REPLY]
    assert int(pieces[0]) == len(pieces) - 1                                     # 先片数，再各片
    synced = json.loads("".join(pieces[1:]))
    assert synced["orbments"][UID]["slot_quartz_iids"] == {"1": HP1}
    change = bag_change(out)[0]
    assert change["8"]["sid"]["5"]["iid"] == HP1 and change["3"]["sid"]["5"]["iid"] == 0      # 倉庫那份删掉
    assert g.mine == {"slots": {"1": 5}, "iids": {"1": HP1}}
    role = json.loads(out[-1].strs[0][0])["roles_data"]["201"]
    assert role["quartz"][1] == HP1


def test_insert_from_a_stack_takes_one_and_replacing_returns_the_old_one():
    g = Game({"300001": q(5, a=3), "300101": q(6)}, {UID: {"slots": {"1": 6}, "iids": {"1": ATK1}}})
    out = g.call(N.INSERT, 1, 5, 5)
    assert orb_reply(out)[0][0] == ((N.INSERT_REPLY,), (1, 100))                     # 拆出来的新一格
    items = g.session["items"]
    assert items["300001"]["a"] == 2 and items["300001@100"]["a"] == 1 and g.mine["slots"] == {"1": 100}
    change = bag_change(out)[0]
    assert change["3"]["sid"]["6"]["iid"] == ATK1 and change["8"]["sid"]["6"]["iid"] == ATK1   # 换下来的回倉庫显示


def test_bad_inserts_change_nothing():
    base = {"300001": q(5), "300101": q(6), "94000": q(7), "501": {"a": 3, "slot": 8, "bp": 5}}
    for slot, sid, uid in ((2, 5, UID), (0, 5, UID), (1, 8, UID), (1, 9, UID), (1, 5, "nobody"), (1, 6, UID)):
        books = {UID: {"slots": {"5": 6}, "iids": {"5": ATK1}}}
        g = Game(json.loads(json.dumps(base)), json.loads(json.dumps(books)))
        out = g.call(N.INSERT, slot, 5, sid, uid=uid)
        assert orb_reply(out) == [(((N.ERROR,), (N.INSERT_ERR,)), ((uid,),))] and len(out) == 1
        assert g.session["items"] == base and g.session["orbments"] == books


def test_master_insert_pushes_its_xp_and_remove_marks_zero():
    g = Game({"94000": q(7, attr={"xp": 4})})
    out = g.call(N.INSERT, 0, 5, 7)
    assert (((N.MASTER_XP,), (4,)), ((UID,),)) in orb_reply(out)
    assert g.mine == {"master_sid": 7, "master_iid": MASTER}
    out = g.call(N.REMOVE, 0)
    assert orb_reply(out)[0][0] == ((N.REMOVE_REPLY,), (0,)) and g.mine == {"master_iid": 0}
    assert bag_change(out)[0]["3"]["sid"]["7"]["iid"] == MASTER                       # 回倉庫显示
    role = json.loads(out[-1].strs[0][0])["roles_data"]["201"]
    assert role["quartz"][0] == 0
    out = g.call(N.REMOVE, 1)                                                        # 默认石英拔掉：记 0，不回默认
    assert g.mine["iids"] == {"1": 0} and json.loads(out[-1].strs[0][0])["roles_data"]["201"]["quartz"][1] == 0
    assert orb_reply(g.call(N.REMOVE, 1, uid="nobody"))[0][0] == ((N.ERROR,), (N.REMOVE_ERR,))


def test_quartz_upgrade_pays_replaces_in_place_and_updates_the_orbment():
    g = Game({"300001": q(5, attr={"xp": 3}), "501": {"a": 2, "slot": 9, "bp": 5}}, {UID: {"slots": {"1": 5}, "iids": {"1": HP1}}},
             money=100)
    out = g.call(N.UPGRADE, 1, 5, 5)
    assert orb_reply(out)[0][0] == ((N.UPGRADE_REPLY,), (1, 5, 5))
    items = g.session["items"]
    assert "300001" not in items and items["300002"] == {"a": 1, "slot": 5, "bp": 8, "loc": 3, "attr": {}}
    assert items["501"]["a"] == 1 and g.session["currencies"]["32"] == [70, 0] and g.mine["iids"] == {"1": HP2}
    assert g.calls == [{"quartz": 1}] and out[-1].index == C_ROLE


def test_upgrade_from_a_stack_and_failures():
    g = Game({"300001": q(5, a=2), "501": {"a": 1, "slot": 9, "bp": 5}}, money=30)
    out = g.call(N.UPGRADE, 0, 5, 5, uid="")
    assert orb_reply(out)[0][0] == ((N.UPGRADE_REPLY,), (0, 5, 100)) and g.session["items"]["300001"]["a"] == 1
    assert g.session["items"]["300002"] == {"a": 1, "slot": 100, "bp": 8, "loc": 3, "attr": {}}
    for items, money in (({"300001": q(5), "501": {"a": 1, "slot": 9, "bp": 5}}, 29),            # 钱不够
                         ({"300001": q(5)}, 100),                                                 # 素材不够
                         ({"300002": q(5), "501": {"a": 1, "slot": 9, "bp": 5}}, 100),            # 没有下一级
                         ({"94000": q(5, attr={"xp": 9})}, 100)):                                 # 核心回路经验不够
        g = Game(json.loads(json.dumps(items)), money=money)
        assert orb_reply(g.call(N.UPGRADE, 1, 5, 5))[0][0] == ((N.ERROR,), (N.UPGRADE_ERR,))
        assert g.session["items"] == items and g.calls == []


def test_unlock_and_upgrade_slot_pay_and_raise_the_rank():
    g = Game({}, money=1000)
    out = g.call(N.UNLOCK, 4)
    assert orb_reply(out)[0][0] == ((N.UNLOCK_REPLY,), (4,)) and g.mine == {"ranks": {"4": 1}} and g.calls == [{"slot": 1}]
    assert g.session["currencies"]["32"] == [950, 0] and json.loads(out[-1].strs[0][0])["roles_data"]["201"]["orbment"][4] == 1
    assert orb_reply(g.call(N.UPGRADE_SLOT, 1))[0][0] == ((N.UPGRADE_SLOT_REPLY,), (1,)) and g.mine["ranks"]["1"] == 2
    assert orb_reply(g.call(N.UPGRADE_SLOT, 1))[0][0] == ((N.UPGRADE_SLOT_REPLY,), (1,)) and g.mine["ranks"]["1"] == 3
    assert g.session["currencies"]["32"] == [50, 0]
    for cmd, slot, err in ((N.UPGRADE_SLOT, 1, N.UPGRADE_SLOT_ERR),          # 已经最高级
                           (N.UNLOCK, 2, N.UNLOCK_ERR),                      # 线上前面的 3 还锁着
                           (N.UNLOCK, 1, N.UNLOCK_ERR),                      # 已经开了
                           (N.UPGRADE_SLOT, 2, N.UPGRADE_SLOT_ERR),          # 锁着不能强化
                           (N.UNLOCK, 9, N.UNLOCK_ERR)):
        before = json.loads(json.dumps(g.session))
        assert orb_reply(g.call(cmd, slot))[0][0] == ((N.ERROR,), (err,)) and g.session == before
    g = Game({}, money=10)
    assert orb_reply(g.call(N.UNLOCK, 4))[0][0] == ((N.ERROR,), (N.UNLOCK_ERR,)) and g.mine == {}       # 钱不够


def test_sync_payload_skips_missing_quartz_and_relocates_moved_ones():
    g = Game({"300001": q(5), "300101@12": q(12), "94000": q(7)},
             {UID: {"ranks": {"4": 1}, "slots": {"1": 5, "2": 99, "3": 40}, "iids": {"1": HP1, "2": FIRE1, "3": ATK1},
                    "master_sid": 3, "master_iid": MASTER}})
    out = g.call(N.SYNC)
    data = json.loads("".join(r.strs[0][0] for r in out[1:] if r.index == C_ORBMENT))["orbments"][UID]
    assert data == {"id": 7, "master_quartz_sid": 7, "slot_ranks": {"1": 1, "2": 0, "3": 0, "4": 1, "5": 1, "6": 1},
                    "slot_quartz_iids": {"1": HP1, "3": ATK1}, "slot_quartz_sids": {"1": 5, "3": 12}}
    assert g.mine["slots"]["3"] == 12 and g.mine["master_sid"] == 7 and [r.strs[0][0] for r in out if r.index == C_STAR_PLATE] == [UID]


def test_a_new_role_comes_with_its_own_quartz_once():
    s = {"roles_owned": [201], "role_dupes": {"201": [UID + "#1"]}, "items": {"300001": q(5, a=3)}, "item_slot_next": 6}
    slots = O.fit_defaults(s, B.Rules(Design()))
    assert len(slots) == 2 and s["items"]["300001"]["a"] == 3                                        # 各装各的，不动背包里原有的一叠
    assert [s["orbments"][u]["slots"]["1"] for u in (UID, UID + "#1")] == slots
    assert set(json.loads(O.payload(s)[0])["orbments"][UID]["slot_quartz_iids"].values()) == {HP1}
    assert N.remove(s["orbments"], UID, 1) == slots[0] and O.fit_defaults(s, B.Rules(Design())) == []  # 拔掉的不再送


def test_own_quartz_is_not_given_again_after_awakening_or_return():
    rules, s = B.Rules(Design()), {"roles_owned": [201], "items": {}, "item_slot_next": 1}
    s["orbments"] = {UID: {"iids": {"5": HP1}, "slots": {"5": 9}}}                                      # 觉醒前的形态自带石英在槽 5，新形态在槽 1
    assert O.fit_defaults(s, rules) == [] and s["orbments"][UID]["iids"] == {"5": HP1, "1": 0} and not s["items"]
    s["orbments"] = {UID: {"iids": {}}}                                                               # 强化返还之后
    assert O.fit_defaults(s, rules) == [] and s["orbments"][UID]["iids"] == {"1": 0} and not s["items"]


def test_role_sync_remembers_the_quartz_it_did_not_give(monkeypatch):
    monkeypatch.setattr(RSY, "messages", lambda *a: [])
    monkeypatch.setattr(RSY.LV, "messages", lambda *a: [])

    def push(s, design):
        ctx = Ctx(None, s, design=design)
        RSY.push(ctx)
        ctx.commit()
        return [r for r in ctx.out if r.index == C_BACKPACK]

    s = {"roles_owned": [201], "items": {}, "orbments": {UID: {"iids": {}}}}                            # 强化返还之后
    assert not push(s, Design()) and s["orbments"][UID]["iids"] == {"1": 0} and not s["items"]

    class Bare(Design):                                                                                # 觉醒前的形态没有自带石英
        def table(self, name):
            return {7: {**ORB, "_slotDefaultQuartzs": [0] * 6}} if name == "orbment" else super().table(name)

    s = {"roles_owned": [201], "items": {}}
    assert not push(s, Bare()) and not push(s, Design()) and s["orbments"][UID]["iids"] == {"1": 0} and not s["items"]
    s = {"roles_owned": [201], "items": {}}
    assert len(push(s, Design())) == 1 and s["orbments"][UID]["iids"] == {"1": HP1}
