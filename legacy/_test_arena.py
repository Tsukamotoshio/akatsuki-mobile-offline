"""武術大会（arena.py）全流程离线测试：272→784 / 528 参戦 / 529→790 /
534→1041 / 531→786 / 532→787 / 533→788 / 535→789 / 537→791。

FakeConn 无 addr → quests.persist 自动跳过（不会写真实存档）。
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import handlers as H
import rpc_ids as R


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


HERE = os.path.dirname(os.path.abspath(__file__))
real = json.load(open(os.path.join(HERE, "save_state.json"), encoding="utf-8"))


def last(c):
    return c.pushes[-1]


def cmds(c):
    return [p[1][0][0] for p in c.pushes if p[1] and p[1][0]]


# ---- 1) 未参戦 sync：784 零态（7 int + 4 str）----------------------------
c = FakeConn(copy.deepcopy(real))
c.state.pop("arena", None)
H.h_arena(c, [[272]], [], [], [])
mod, u32, s32, strs = last(c)
assert mod == R.C_ARENA and u32[0][0] == 784, "272 → 784"
assert len(s32[0]) == 7, "784 必须恰 7 int"
assert len(strs[0]) == 4, "784 必须恰 4 str"
assert s32[0][1] == 0, "未参戦 honorScore=0"
print("1) 未参戦 784 ok:", u32, s32, strs)

# ---- 2) 528 参戦：784+786+785 ------------------------------------------
c = FakeConn(copy.deepcopy(real))
c.state.pop("arena", None)
H.h_arena(c, [[528]], [], [], [])
got = cmds(c)
assert 784 in got and 786 in got and 785 in got, "参戦应推 784+786+785, got %s" % got
st = c.state["arena"]
assert st.get("season") == 1 and st.get("score") == 1000, st
assert len(st.get("opponents") or []) == 5, "应有 5 个对手"
# 785 校验：ints == strs*2
p785 = [p for p in c.pushes if p[1][0][0] == 785][-1]
assert len(p785[2][0]) == len(p785[3][0]) * 2, "785 ints==strs*2"
op0 = json.loads(p785[3][0][0])
assert op0.get("uid") and op0.get("rids") and op0.get("name"), op0
print("2) 参戦 ok：对手 %s/%s..." % (op0["name"], op0["uid"]))

# ---- 3) 529 → 790；534 → 1041（结算）-----------------------------------
opp_uid = st["opponents"][0]["uid"]
H.h_arena(c, [[529]], [], [[0]], [[opp_uid]])
p = last(c)
assert p[1][0][0] == 790, "529 → 790"
assert len(p[2][0]) == 5 and len(p[3][0]) == 1, "790 恰 5 int + 1 str"
rec = json.loads(p[3][0][0])
assert rec["tuid"] == opp_uid and rec["srids"], rec
H.h_arena(c, [[534]], [], [], [])
p = last(c)
assert p[1][0][0] == 1041, "534 → 1041"
assert len(p[2][0]) == 4 and len(p[3][0]) == 1, "1041 恰 4 int + 1 str"
rec2 = json.loads(p[3][0][0])
assert rec2["result"] in (0, 1), rec2
st = c.state["arena"]
print("3) 对战结算 ok：result=%s score=%s rank=%s"
      % (rec2["result"], st["score"], st["rank"]))
assert st.get("battles") == 1

# ---- 4) 272 重同步（战后再开面板）---------------------------------------
H.h_arena(c, [[272]], [], [], [])
assert last(c)[1][0][0] == 786, "272 应补推 785/786"

# ---- 5) 531 编队 → 786；532 排名；533 战绩；535 奖励表；537 领奖 ---------
import player_data as PD
team_uids = [PD.base_uid_of(c, r) for r in (PD.deploy_ids(c) or [])[:4]]
H.h_arena(c, [[531]], [], [[0]], [team_uids])
assert last(c)[1][0][0] == 786, "531 → 786"
my = json.loads(last(c)[3][0][0])
assert len(my["ateams"]) == len(team_uids), "786 ateams 应含全队"

H.h_arena(c, [[532]], [], [[45, 56]], [])
p = last(c)
assert p[1][0][0] == 787 and len(p[2][0]) == len(p[3][0]) * 2, "787 成对"
assert len(p[3][0]) == 12, "45..56 应 12 条"
mine = [i for i, s in enumerate(p[3][0]) if json.loads(s).get("uid") == "arena-me"]
print("5a) 排名 ok：范围 12 条，含自己 = %s" % bool(mine))

H.h_arena(c, [[533]], [], [], [])
assert last(c)[1][0][0] == 788, "533 → 788"
H.h_arena(c, [[535]], [], [], [])
assert last(c)[1][0][0] == 789, "535 → 789"
blocks = json.loads(last(c)[3][0][0])
assert len(blocks) == 4, "奖励表 4 组"
H.h_arena(c, [[537]], [], [], [])
p = last(c)
assert p[1][0][0] == 791 and len(p[2][0]) == 4, "537 → 791（4 int）"
granted = json.loads(p[3][0][0])
print("5b) 领奖 ok：granted=%s" % granted)

# ---- 6) 530 刷新（无体力/无券 → 1043[2654]；给体力后 → 785）------------
#   ⚠️ 必须先钉住 energy_cycle：用户存活档里 17 的周期起点很旧，只写
#   energies=0 会让 _materialize 按流逝时间补出+1 → 刷新成功（1043 断言失败）。
import time
c.state.setdefault("energies", {})["17"] = 0
c.state.setdefault("energy_cycle", {})["17"] = time.time()
H.h_arena(c, [[530]], [], [[0]], [])
p = last(c)
assert p[1][0][0] == 1043 and p[2][0][0] == 2654, "无 Re → 1043"
c.state["energies"]["17"] = 3
c.state.setdefault("energy_cycle", {}).pop("17", None)
H.h_arena(c, [[530]], [], [[0]], [])
assert last(c)[1][0][0] == 785, "刷新 → 785"
print("6) 刷新 ok（1043 提示 + 785 重推）")

# ---- 7) 机器人池 role id 防回归（③⁷⁷：601/602 不存在 → 客户端 DesignException）
import arena as A   # noqa: E402
_rs = A._role_stats()
miss = [r for r in A.ROBOT_ROLE_POOL if str(r) not in _rs]
assert not miss, "ROBOT_ROLE_POOL 含 role_stats 不存在的 id: %s" % miss
for _rk in range(1, 130):        # 覆盖全部区间名次（含曾出 601/602 的种子区）
    _rb = A._robot_for_rank(_rk)
    assert len(_rb["rids"]) == 4, _rb
print("7) 机器人池 ok：%d 个 id 全部有效；名次 1-129 全量可配对"
      % len(A.ROBOT_ROLE_POOL))

# ---- 8) 失效大会队伍自愈（wa243：编成界面退不出来）-------------------
# 保存的 arena.team 指向已删除角色（测试阵容删除/解雇）时，旧 _my_team
# 返回空 → 786 的 ateams 空 → 客户端 UIColosseumTeamEditor.Init 的
# nowTeam[0] 越界 → 编成界面卡住。现在必须用出战队补足。
for _state, _want in (
        ({"roles_owned": [2505, 302, 1606, 62006],
          "deploy": [2505, 302, 1606, 62006],
          "arena": {"season": 1, "team": ["role-local-99999"]}}, 4),
        ({"roles_owned": [2505, 302], "deploy": [],
          "arena": {"season": 1, "team": ["role-local-88888"]}}, 2)):
    _c = FakeConn(_state)
    _tm = A._my_team(_c)
    assert len(_tm) == _want, (_tm, _want)
    assert all(u and r for u, r in _tm), _tm
    # 保存项全部失效 → 只清掉坏项，不把补足出来的临时队伍写回。
    assert _c.state["arena"]["team"] == [], _c.state["arena"]
    _c.pushes.clear()
    H.h_arena(_c, [[272]], [], [], [])
    _p786 = [p for p in _c.pushes if p[1][0][0] == 786][-1]
    _info = json.loads(_p786[3][0][0])
    assert len(_info.get("ateams") or {}) == _want, _info

# 玩家故意保存的 2 人队：显示补足 4 人，但存档里仍是 2 人。
_c = FakeConn({"roles_owned": [2505, 302, 1606, 62006],
               "deploy": [2505, 302, 1606, 62006],
               "arena": {"season": 1, "team": ["role-local-2505",
                                               "role-local-302"]}})
_tm = A._my_team(_c)
assert len(_tm) == 4, _tm
assert _c.state["arena"]["team"] == ["role-local-2505",
                                    "role-local-302"], _c.state["arena"]
print("8) 失效大会队伍自愈 ok（坏项清理；2 人队不被静默补成 4 人）")

print()
print("ALL OK — 武術大会全流程通过（1-8）")
