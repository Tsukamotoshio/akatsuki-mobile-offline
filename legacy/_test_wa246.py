# -*- coding: utf-8 -*-
"""wa246：石化限制全部行动入口 / アナライズ（情報分析）/ 测试阵容大无敌核心回路。

背景（2026-10-25 用户三条）：
  1. "对面放了BUFF魔法，我方有人被石化了，并且被石化的人还能动"
     → 101/111 之外的动作入口（103 咏唱 / 104 移动 / 106 道具 / 112 换人）
       都没查 _action_block_status，服务器会照常放行。
  2. "情报分析这个导力魔法怎么变成伤害技能了，应该是解析出敌人的情报才对"
     → skill 360/1360 アナライズ 的 _add1=549（StatusCase.Observe=1285）。
       原效果：power=0、不造成伤害；客户端 AttackeeInfo.show_mob_info →
       DamageArgs.IsWatch → WatchPerformCmd 弹出敌人情报卡。
  3. "计算器下发的角色要自带大无敌核心回路"
     → GM testlineup 给每个成员装 92016（每人一份实例）。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B          # noqa: E402
import battlestats as BS    # noqa: E402
import items as IT         # noqa: E402
import player_data as PD    # noqa: E402
import quests as Q          # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "wa246"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _has(c, cmd):
    return any(p[1] and p[1][0] and p[1][0][0] == cmd for p in c.pushes)


def _last_infos(c):
    out = []
    for _, u32, s32, strs in c.pushes:
        if s32 and s32[0] and s32[0][0] == B.POLLING_END and strs and strs[0]:
            slots = strs[0]
            if slots[0] == "1" and len(slots) == 1:
                continue
            raw = slots[1] if (slots[0] == "[]" and slots[1] != "[]") \
                else slots[0]
            try:
                out = json.loads(raw)
            except ValueError:
                pass
    return out


def make_conn(mob_role=100113, hp=5000):
    c = FakeConn({})
    c.state["deploy"] = [401]
    spec = {"roles": [mob_role], "uids": ["t-%s" % mob_role], "group": 1,
            "lv": 1, "spds": [10.0], "hps": [hp],
            "atk": 9001, "atk_list": [9001]}
    B.run_auto_battle(c, spec)
    c.state["role_hp"] = [5000, hp]
    c.state["role_hp_max"] = [5000, hp]
    c.state["passive_fx"] = {}
    c.state["passive_status_params"] = {}
    c.state["pstatus"] = {}
    c.pushes.clear()
    return c


# ---- O1：アナライズ识别 ------------------------------------------------
assert B._observe_add(360) == (549, [-1, 0, 0, 0, 0, 0]), B._observe_add(360)
assert B._observe_add(1360) == (549, [-1, 0, 0, 0, 0, 0])
assert B._observe_add(8012) is None
assert B._observe_add(180) is None
print("O1 OK：skill 360/1360 = status 549（case 1285 Observe）")

# ---- O2：attack_info 的 show_mob_info 只落在指定目标 -------------------
info = B.attack_info(0, 360, [1, 2], (0, 0), 0, kill=False, diffs={},
                     show_mob_orders={1})
assert info["attackees_info"]["1"]["show_mob_info"] is True
assert "show_mob_info" not in info["attackees_info"]["2"]
print("O2 OK：AttackeeInfo.show_mob_info（客户端情报卡通道）")

# ---- O3：図鑑 watch 登记 + 515 推送 -----------------------------------
# 2026-10-25 wa251：客户端 IsWatched 的键是 role id（不是 booktabs 行 id）
c3 = FakeConn({"monster_book": {}})
bid = BS.watch_role(c3, 100113)
assert bid == 100113, bid
assert c3.state["monster_book"]["watch"]["100113"] is True
assert any(p[1] == [[515], [100113]] for p in c3.pushes), c3.pushes
print("O3 OK：watch_role(100113) → 100113 + 515 WatchChanged")

# ---- O4：实战 アナライズ：0 伤害 + 情报卡 + 図鑑登录 -------------------
c4 = make_conn(100113, hp=5000)
strs = [json.dumps([1]), json.dumps([2]), json.dumps(360),
        json.dumps({"x": 7, "y": 4})]
assert B.on_player_attack(c4, strs, is_spell=False)
assert c4.state["mob_hp"] == [5000], c4.state.get("mob_hp")
infos = _last_infos(c4)
assert infos, "没有 225 载荷"
show = [i for i in infos
        if any(a.get("show_mob_info") for a in
               (i.get("attackees_info") or {}).values())]
assert show, infos
assert c4.state["monster_book"]["watch"].get("100113") is True
print("O4 OK：アナライズ HP 不变 + show_mob_info + 図鑑登录")

# ---- P1-P4：石化（status 110/case 1041）封住全部行动入口 ---------------
def petrified():
    c = make_conn()
    c.state["pstatus"] = {"0": [{"id": 110, "case": 1041, "left": 3,
                                 "params": [3, 0, 0, 0, 0, 0]}]}
    return c


c = petrified()
c.pushes.clear()
assert B.on_player_spell(c, [1, 360], ['{"x":7,"y":4}'])
assert _has(c, B.C2_WAIT) and not _has(c, B.C2_SPELL), c.pushes
print("P1 OK：石化时 103 咏唱 → 待機")

c = petrified()
c.pushes.clear()
assert B.on_player_move(c, [1, 8, 8])
assert _has(c, B.C2_WAIT) and not _has(c, B.C2_MOVE), c.pushes
print("P2 OK：石化时 104 移动 → 待機")

c = petrified()
c.pushes.clear()
assert B.on_player_use(c, [1, 40001], ['[1]', '[1]', '{"x":7,"y":4}'])
assert _has(c, B.C2_WAIT), c.pushes
assert not (c.state.get("items") or {}), "石化时道具不该被消耗"
print("P3 OK：石化时 106 道具 → 待機（不消耗）")

c = petrified()
c.pushes.clear()
B.on_change(c, [0, 4])
assert any(p[1] == [[B.C2_CHANGE], []] and p[2] == [[0, 0, 4]]
           for p in c.pushes), c.pushes
print("P4 OK：石化时 112 换人 → 222 mode=0（取消）")

# ---- T1/T2：测试阵容默认大无敌核心回路 --------------------------------
c = FakeConn({"items": {}, "item_slot_next": 1})
mi, ms = PD.equip_test_master_quartz(c, 401)
assert (mi, ms) == (92016, ms) and ms > 0, (mi, ms)
assert c.state["orbments"]["role-local-401"]["master_iid"] == 92016
recs = IT._recs(c, 92016)
assert len(recs) == 1 and int(recs[0][1].get("slot")) == ms, recs
mi2, ms2 = PD.equip_test_master_quartz(c, 402)
assert mi2 == 92016 and ms2 > 0 and ms2 != ms, (ms, ms2)
assert len(IT._recs(c, 92016)) == 2
print("T1 OK：测试阵容角色装备 92016（每人一份实例 %s / %s）" % (ms, ms2))

# 同一角色再次下发不重复发石英
mi3, ms3 = PD.equip_test_master_quartz(c, 401)
assert (mi3, ms3) == (92016, ms), (mi3, ms3)
assert len(IT._recs(c, 92016)) == 2
print("T2 OK：重复下发复用同一份，不刷石英")

print("ALL OK（wa246）")
