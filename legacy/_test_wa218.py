# -*- coding: utf-8 -*-
"""wa218 世界BOSS 5 条修复（2026-10-24 用户实报）。

W1 曜日切换按 JST 06:00（不再用本地 midnight）
W2 レイド演出 info 都带累计分（不再把右上角刷成 0）
W3 世界BOSS 的异常伤害（毒/炎伤/冻结）计入挑战分
W4 射程 = skill._rng + 角色 RNG（_plusRoleRng=1），相同 RNG 射程一致
W5 タイム（24623）_kbDirection=5 → 把目标拉向施法者（原实现忽略 dir5）
"""
import datetime
import io
import json
import os
import sys
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"

import battle as B  # noqa: E402
import challenge as C  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None):
        self.state = state or {}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _ts(y, mo, d, h, mi):
    return datetime.datetime(
        y, mo, d, h, mi, tzinfo=datetime.timezone.utc).timestamp()


# ---- W1 曜日：JST 06:00 换日 ----
TS_FRI = _ts(2026, 10, 23, 20, 59)   # JST 10/24 05:59（周五）
TS_SAT = _ts(2026, 10, 23, 21, 1)    # JST 10/24 06:01（周六）
with mock.patch("time.time", return_value=TS_FRI):
    assert C._game_weekday() == 4, C._game_weekday()   # 金
    role_fri = C._boss_state(FakeConn())[0]
    day_fri = C._game_day()
with mock.patch("time.time", return_value=TS_SAT):
    assert C._game_weekday() == 5, C._game_weekday()   # 土
    role_sat = C._boss_state(FakeConn())[0]
    day_sat = C._game_day()
assert role_fri == 990304, role_fri      # 金 = アークデーモン
assert role_sat == 990305, role_sat      # 土 = ゴールデンスターク
assert day_fri == "20261023" and day_sat == "20261024", (day_fri, day_sat)
print("W1 OK：JST 06:00 换日（05:59 金=990304 / 06:01 土=990305）")


# ---- W2 演出 info 带累计分 ----
c = FakeConn({"battle_type": 2, "challenge_dmg": 1234,
              "cp": {0: 100}, "cp_float_q": [[0, 5]],
              "player_pos_by_order": {"0": [5, 5]},
              "deploy": [62112], "team_sub": []})
assert B._raid_score(c) == 1234
infos = B._cp_float_pop(c)
assert infos and int(infos[0]["total_damage"]) == 1234, infos
c2 = FakeConn({"cp": {0: 100}, "cp_float_q": [[0, 5]],
               "player_pos_by_order": {"0": [5, 5]}})
assert B._raid_score(c2) is None
assert int(B._cp_float_pop(c2)[0]["total_damage"]) == 0
print("W2 OK：レイド CP 飘字 info total_damage=1234（非レイド仍 0）")


# ---- W3 异常伤害计入挑战分 ----
c = FakeConn({
    "battle_type": 2, "challenge_dmg": 1234,
    "deploy": [62112], "team_sub": [],
    "pstatus": {"1": [{"id": 101, "case": 1046, "params": [6, 0, 0, 0, 0, 0],
                       "left": 3}]},
    "battle_mobs": {"roles": [990305], "hps": [100000.0],
                    "uids": ["wb-test"],
                    "enemy_roles": [{"attribute": {"2": "100000.0"}}]},
    "mob_hp": [100000.0],
    "enemy_pos": {"1": [7, 4]},
})
out = B._dot_end_turn(c, 1)
_pct = int(B.STATUS_DOT_PCT[1046])
_dmg = max(1, int(round(100000 * _pct / 100.0)))
assert out and out[0][0] == 1046 and out[0][2] == _dmg, out
assert int(c.state["challenge_dmg"]) == 1234 + _dmg, c.state["challenge_dmg"]
assert int(c.state["mob_hp"][0]) == 100000 - _dmg, c.state["mob_hp"]
p227 = [p for p in c.pushes
        if p[1] and int(p[1][0][0]) == B.C2_TOTAL_DAMAGE]
assert p227 and p227[-1][2] == [[1234 + _dmg]], p227
dot_infos = c.state.get("_dot_float_infos") or []
assert dot_infos and int(dot_infos[0]["total_damage"]) == 1234 + _dmg, dot_infos
print("W3 OK：毒 %d 计入挑战分（1234→%d，227 + 飘字 info 同步）"
      % (_dmg, 1234 + _dmg))


# ---- W4 有效射程 = skill._rng + 角色 RNG ----
def make_conn(rid):
    c = FakeConn({"deploy": [rid], "team_sub": []})
    B.run_auto_battle(c, {
        "roles": [100128], "uids": ["t"], "group": 1, "lv": 1,
        "spds": [16.0], "hps": [100000.0], "atk": [9301],
        "atk_list": [9301]})
    c.state["player_pos_by_order"] = {"0": [5, 5]}
    return c


# 2306 卡西乌斯：面板 RNG=3，commonAtk 8033（_rng=0, plus=1）→ 3 格
c = make_conn(2306)
atk = B._common_atk_skill(c, 0)
assert atk == 8033, atk
c.state["enemy_pos"] = {"1": [8, 5]}          # 距离 3
assert B._skill_move_to(c, 0, [1], atk, {"x": 8, "y": 5}) == (5, 5)
c.state["enemy_pos"] = {"1": [9, 5]}          # 距离 4 → 走 1 格
assert B._skill_move_to(c, 0, [1], atk, {"x": 9, "y": 5}) == (6, 5)
# 62006 シャーリィ：面板 RNG=2，commonAtk 8135（_rng=3, plus=1）→ 5 格
c = make_conn(62006)
atk2 = B._common_atk_skill(c, 0)
assert atk2 == 8135, atk2
c.state["enemy_pos"] = {"1": [10, 5]}         # 距离 5
assert B._skill_move_to(c, 0, [1], atk2, {"x": 10, "y": 5}) == (5, 5)
# 反击射程：防御方 2306 的普攻射程 3
c = make_conn(2306)
c.state["enemy_pos"] = {"1": [8, 5]}
assert B.in_normal_attack_range(c, 1, 0) is True   # 距离 3
c.state["enemy_pos"] = {"1": [9, 5]}
assert B.in_normal_attack_range(c, 1, 0) is False  # 距离 4
print("W4 OK：8033 射程 3（距离3不动/4走1）；8135 射程 5；反击射程 3")


# ---- W5 タイム 24623：dir5 吸引 10 格 ----
c = FakeConn({"deploy": [62112], "team_sub": [],
              "enemy_pos": {"1": [7, 4]},
              "player_pos_by_order": {"0": [7, 10]}})
nxt = B._kb_destination(c, 1, 0, 10, 5)
assert nxt == (7, 5), nxt                    # 拉到 BOSS 相邻格
# dir4 仍是推离（百烈撃）
c = FakeConn({"deploy": [62112], "team_sub": [],
              "enemy_pos": {"1": [7, 4]},
              "player_pos_by_order": {"0": [7, 10]}})
nxt2 = B._kb_destination(c, 0, 1, 10, 4)
assert nxt2 == (7, 0), nxt2
print("W5 OK：24623 dir5 吸引 → (7,5)；dir4 仍推离 → (7,0)")


# ---- W6 敌方 AI 实跑：远程技能不贴脸 + タイム 吸引 ----
c = FakeConn({"deploy": [62112], "team_sub": []})
B.run_auto_battle(c, {
    "roles": [990305], "uids": ["wb"], "group": 1, "lv": 1,
    "spds": [100.0], "hps": [10000000.0], "atk": [24621],
    "atk_list": [24621], "enemy_craft_rate": 1.0,
    "hp_override": True,
})
c.state["battle_type"] = 2
c.state["challenge_dmg"] = 0
c.state["role_hp"] = [50000]
c.state["role_hp_max"] = [50000]
c.state["player_pos_by_order"] = {"0": [7, 10]}
c.state["enemy_pos"] = {"1": [7, 4]}
c.state["atb"] = [[1, 0.0, 0]]
c.state["pstatus"] = {}
_orig_crafts = B._enemy_ai_crafts
B._enemy_ai_crafts = lambda *a, **k: [24623]
try:
    assert B.on_action_request(c, [0])
finally:
    B._enemy_ai_crafts = _orig_crafts
_boss = c.state["enemy_pos"]["1"]
_p = c.state["player_pos_by_order"]["0"]
# 990305 是 3x3：玩家中心要停在 BOSS 脚印外（中心距离 2），
# 不能像旧实现那样停在距离 1（落进 BOSS 占格里）。
assert max(abs(int(_boss[0]) - int(_p[0])),
           abs(int(_boss[1]) - int(_p[1]))) == 2, (_boss, _p)
assert _boss != (7, 10), _boss          # 远程技能不该贴到玩家格
print("W6 OK：BOSS 停在 %s、玩家被吸到 %s（3x3 脚印外）"
      % (tuple(_boss), tuple(_p)))

print("ALL OK（wa218 世界BOSS 5 条）")
