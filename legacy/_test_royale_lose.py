# -*- coding: utf-8 -*-
"""大乱斗败北判定自测（2026-10-31，网页反馈 #6）。

用户反馈：「低等级打大乱斗-1，前排被击败时不选择切换后排，最后一个
角色倒下后一直鞭尸无法退出」。

根因：旧 `_all_players_dead` 用 enemy_first_order（先发 + 替补）判定，
后排替补有活人就永远不算全灭；敌方选靶只看先发（全死时兜底 [0]），
于是敌人对着已经倒下的 Order 0 反复出手、202 永不下发。

覆盖：
  R1 场上先发全灭 + 替补有活人：_after_player_damage 不判负、不推 202
     （客户端会逐个弹换人）
  R2 玩家拒绝换人后进入下一回合：on_action_request 兜底判负 → 202(false)
     + 207 待機 + 226，battle_lost 置位、in_battle 清掉
  R3 场上先发全灭 + 替补也没有活人：_after_player_damage 立即判负
  R4 先发还有活人：_after_player_damage 不判负
  R5 _all_players_dead 只看先发：替补全活也返回 True（旧实现为 False）
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import battle as B      # noqa: E402
import quests as Q      # noqa: E402

Q.persist = lambda conn: None

STARTERS = [201, 302, 62112, 62006]
SUBS = [2505, 62105, 4405, 62007]
N_FIELD = len(STARTERS)
N_ALL = N_FIELD + len(SUBS)


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def find(c, cmd):
    for x in reversed(c.pushes):
        if x[1] and x[1][0] and x[1][0][0] == cmd:
            return x
    return None


def make_conn(field_hp, bench_hp):
    c = FakeConn()
    c.state["deploy"] = list(STARTERS)
    c.state["team_sub"] = list(SUBS)
    c.state["role_hp"] = list(field_hp) + list(bench_hp) + [50000.0]
    c.state["role_hp_max"] = list(c.state["role_hp"])
    c.state["mob_hp"] = [50000.0]
    c.state["in_battle"] = True
    c.state["pstatus"] = {}
    c.state["cp"] = {}
    # 敌人 Order 8 放队首（延迟 0），其余延后
    c.state["atb"] = [[o, 16, 0 if o == N_ALL else 100 + o]
                      for o in range(N_ALL + 1)]
    c.state["battle_spd"] = {o: 16 for o in range(N_ALL + 1)}
    c.pushes.clear()
    return c


def has_end_battle(c):
    return find(c, B.C2_END_BATTLE)


# ---- R1：前排全灭 + 替补有活人 → 先不判负 ----
c1 = make_conn([0, 0, 0, 0], [100, 100, 100, 100])
assert B._all_players_dead(c1) is True, "先发全灭应判定全灭（不计替补）"
assert B._has_live_bench(c1) is True, "替补应还有活人"
assert B._after_player_damage(c1) is False, "有活替补时不应立即判负"
assert has_end_battle(c1) is None, "不应推 202(false)"
assert not c1.state.get("battle_lost")
print("R1 OK：先发全灭 + 替补活人 → 不判负，等客户端弹换人")

# ---- R2：拒绝换人后下一回合 → 兜底判负 ----
assert B.on_action_request(c1), "on_action_request 应返回 True"
assert c1.state.get("battle_lost") is True
p202 = has_end_battle(c1)
assert p202 is not None, "应先推 EndBattle(202)"
assert p202[3][0][0] == "false", p202[3]
assert json.loads(p202[3][0][1]) == B._EMPTY_REWARD
pwait = find(c1, B.C2_WAIT)
assert pwait is not None, "应回 207 待機（不能只发 202 让客户端干等）"
pend = find(c1, B.C2_END_TURN)
assert pend is not None, "应回 226 EndTurn"
assert "in_battle" not in c1.state
print("R2 OK：场上无人 → 202(false) + 207 待機 + 226，客户端可进败北界面")

# ---- R3：前排全灭 + 替补也无活人 → 立即判负 ----
c2 = make_conn([0, 0, 0, 0], [0, 0, 0, 0])
assert B._has_live_bench(c2) is False
assert B._after_player_damage(c2) is True, "无活替补应立即判负"
p202 = has_end_battle(c2)
assert p202 is not None and p202[3][0][0] == "false"
assert c2.state.get("battle_lost") is True
print("R3 OK：先发全灭 + 替补全灭 → 立即 EndBattle(false)")

# ---- R4：先发还有活人 → 不判负 ----
c3 = make_conn([0, 100, 0, 0], [0, 0, 0, 0])
assert B._all_players_dead(c3) is False
assert B._after_player_damage(c3) is False
assert has_end_battle(c3) is None
print("R4 OK：先发还有 1 人存活 → 不判负")

# ---- R5：旧实现回归点（替补全活不能让 _all_players_dead 变 False） ----
c4 = make_conn([0, 0, 0, 0], [9999, 9999, 9999, 9999])
assert B._all_players_dead(c4) is True, "替补血量不应参与全灭判定"
print("R5 OK：_all_players_dead 只看先发（旧实现会被活替补骗过）")

print("ALL OK（R1-R5）")
