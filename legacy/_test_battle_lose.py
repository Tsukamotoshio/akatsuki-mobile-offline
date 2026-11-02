# -*- coding: utf-8 -*-
"""败北流程 / コンティニュー / 即死 50% 自测（2026-10-17 wa64）。

覆盖：
  L1 常量：INSTAKILL_CHANCE=0.5 / PLAYER_MIN_HP=0（不再卡 1 血）；
  L2 我方掉血收尾：个别死亡 → 滞留 ATB 但不判负；全员 0 → 推 202 win=false
     （battle_lost 标记、in_battle 清掉、reward 空档）；
  L3 110 Continue → 212：time 计数、skill 100001、全员回复绝对值、
     死者 status 538（_case=1057 Resurrect）、SyncTimeline "timeline_infos"、
     复活单位从 9000000 滞留位拉回；
  L4 handlers.h_battle 的 110 分支转给 battle.on_continue。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B      # noqa: E402
import handlers as H    # noqa: E402


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def find(c, cmd, mod=None):
    for x in reversed(c.pushes):
        if (mod is None or x[0] == mod) and x[1] and x[1][0] \
                and x[1][0][0] == cmd:
            return x
    return None


# ---- L1 常量 ----
assert B.INSTAKILL_CHANCE == 0.5, B.INSTAKILL_CHANCE
assert B.PLAYER_MIN_HP == 0, B.PLAYER_MIN_HP
print("L1 常量 OK：即死 50% / 玩家血量下限 0")

# 固定 4 人先发（空 FakeConn 的默认队伍人数不稳定，测试要可控）
N = 4
B.enemy_first_order = lambda conn=None: N
# 2026-10-31：败北判定改为只看先发（网页反馈 #6），这里连队伍函数一起固定，
# 否则空 FakeConn 的 deploy 只有 1 人，L2a 会被当成"先发全灭 + 替补活人"。
B.player_starter_roles = lambda conn=None: [201, 302, 62112, 62006][:N]
B.bench_roles = lambda conn=None: []
B.player_battle_orders = lambda conn: list(range(N))
B._alive_player_orders = lambda conn: [o for o in range(N)
                                       if int((conn.state.get("role_hp") or [0] * N)[o]) > 0] or [0]

# ---- L2a 个别死亡：滞留但不判负 ----
c = FakeConn()
n = N
c.state["role_hp"] = [0] + [100] * (n - 1)
c.state["atb"] = [[o, 10, B.RA.calc_delay(B.ATB_DEFAULT_TARRY, 10)] for o in range(n)] \
    + [[n, 10, B.RA.calc_delay(B.ATB_DEFAULT_TARRY, 10)]]
assert B._after_player_damage(c) is False
assert not c.state.get("battle_lost")
u0 = [u for u in c.state["atb"] if u[0] == 0][0]
assert u0[2] >= 9000000, u0
print("L2a 单个战斗不能：ATB 滞留、未判负 OK")

# ---- L2b 全员 0 HP：202(false) ----
c2 = FakeConn()
n2 = B.enemy_first_order(c2)
c2.state["role_hp"] = [0] * n2
c2.state["atb"] = [[o, 10, B.RA.calc_delay(B.ATB_DEFAULT_TARRY, 10)] for o in range(n2 + 1)]
c2.state["in_battle"] = True
assert B._after_player_damage(c2) is True
p = find(c2, B.C2_END_BATTLE)
assert p is not None, "应推 EndBattle(202)"
assert p[3][0][0] == "false", p[3]
assert c2.state.get("battle_lost") is True
assert c2.state.get("battle_won") is False
assert "in_battle" not in c2.state
assert json.loads(p[3][0][1]) == B._EMPTY_REWARD
print("L2b 全员战斗不能：EndBattle(false) OK")

# ---- L3 110 Continue → 212 ----
c3 = FakeConn()
n3 = B.enemy_first_order(c3)
c3.state["role_hp"] = [0] * n3
c3.state["role_hp_max"] = [500] * n3
c3.state["player_pos"] = (2, 2)
c3.state["atb"] = [[o, 10, 9000000] for o in range(n3)] \
    + [[n3, 10, 5]]
c3.state["battle_lost"] = True
c3.state["in_battle"] = True
assert B.on_continue(c3, [1, 1]) is True
p = find(c3, B.C2_CONTINUE)
assert p is not None, "应推 212"
assert p[2][0][0] == 1, p[2]
strs = p[3][0]
assert len(strs) == 3, strs
assert json.loads(strs[0]) is True
infos = json.loads(strs[1])
assert len(infos) == 1
info = infos[0]
assert info["skill"] == B.CONTINUE_SKILL == 100001
assert info["caster"] == [0]
rdu = info["roles_data_update"]["role_update"]
for o in range(n3):
    assert str(o) in info["attackees_info"], o
    assert int(rdu[str(o)]["hp"]) == 500, (o, rdu.get(str(o)))
    st = info["attackees_info"][str(o)]["status"]
    assert any(int(s["status"]["id"]) == 538 for s in st), (o, st)
    assert int(rdu[str(o)]["cp"]) == B.CP_MAX
tl = json.loads(strs[2])
assert "timeline_infos" in tl and isinstance(tl["timeline_infos"], dict)
assert c3.state["battle_continue_times"] == 1
assert "battle_lost" not in c3.state
assert c3.state.get("in_battle") is True
assert all(u[2] < 9000000 for u in c3.state["atb"] if u[0] < n3), \
    "复活单位应从 ATB 滞留位拉回"
# 2026-10-22 用户："BC 复活后 AT 排到猴年马月" —— 复活单位应回到当前
# 最小 delay（归一化后 0），而不是 CalcDelay(20,spd) 的 33-40 被甩到最右。
assert all(int(u[2]) == 0 for u in c3.state["atb"] if u[0] < n3), \
    ("复活单位应在 AT 队首附近", c3.state["atb"])
assert B._atb_order(c3)[0] == n3, ("当前队首（敌方）先演完", B._atb_order(c3))
# 再继续一次 → 计数递增、仍只推一条 212
assert B.on_continue(c3, [1, 1]) is True
p = find(c3, B.C2_CONTINUE)
assert p[2][0][0] == 2, p[2]
print("L3 Continue→212：100001 复活演出 + 全员满血 + 538 载荷 OK")

# ---- L4 handlers 110 分支 ----
called = {}
_orig = B.on_continue
B.on_continue = lambda conn, args=None: called.setdefault("args", args) or True
try:
    H.h_battle(FakeConn(), [[110]], [], [[1, 1]], [])
finally:
    B.on_continue = _orig
assert called.get("args") == [1, 1], called
print("L4 handlers 110 → on_continue OK")

print("ALL OK")
