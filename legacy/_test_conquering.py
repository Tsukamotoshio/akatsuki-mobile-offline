"""レイドボス討伐（conquering.py）离线测试：Sync 分包 / BattleStart / 结算 / Restart。"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conquering as CQ
import handlers as H
import player_data as PD
import quests as Q
import rpc_ids as R

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


HERE = os.path.dirname(os.path.abspath(__file__))
real = json.load(open(os.path.join(HERE, "save_state.json"), encoding="utf-8"))


def pushes_of(c, cmd):
    return [x for x in c.pushes
            if x[0] == R.C_CONQUERING and x[1] and x[1][0] and x[1][0][0] == cmd]


# ---- 1) Sync（1）：分包 + JSON 可解析 + 关键字段 --------------------------
c = FakeConn(copy.deepcopy(real))
c.state.pop("conquering", None)
H.h_conquering(c, [[1], []], [[99]], [], [])
ps = pushes_of(c, 17)
assert ps, "Sync → 17"
parts = ps[-1][1][1][2]
assert parts == len(ps), "分包数一致"
blob = "".join(x[3][0][0] for x in ps)
data = json.loads(blob)
assert data["in_period"] == 1, "in_period=1"
assert len(data["enemy_data"]) == 9, "9 关"
assert data["team_data"]["1"]["credit"] == 3, "队 credit=3（每队 3 回）"
assert data["max_credit"] == 5 and data["cur_credit"] == 5, "重置次数 5"
assert data["roles_prototype"], "应有角色 prototype"
# ★ 2026-10-21：proto 会被客户端当战斗单位用（GetConqueringTeamRolesClone
# 优先 GetOriRoleData）；crafts 为空 → 战技/S技菜单为空（用户实报）。
_adv = PD._adv_json().get("roles") or {}
for _uid, _role in data["roles_prototype"].items():
    _cg = int((_adv.get(str(_role.get("id"))) or {}).get("craft_group") or 0)
    if _cg:
        assert _role.get("crafts"), "proto %s(cg=%s) 缺 crafts → 战斗无战技/S技" % (_uid, _cg)
assert len(data["enemy_data"]) == 9, "9 关"
for e in data["enemy_data"]:
    assert 4 == len(e["roles"]) == len(e["levels"]), e
    assert e["score"] > 0, e
print("1) Sync ok（%d 包，%d 字节，prototype %d 人，enemy 4 人×9）"
      % (len(ps), len(blob), len(data["roles_prototype"])))

# ---- 1b) 初始 team_data 必须为空 -----------------------------------------
# ★ 2026-10-26 用户截图：没进过试炼，克罗艾却提示「《試練の道》挑戦中」，
#   不能当训练素材。根因是旧 _team_uids 自动从前 12 个角色切 3 队。
for _i in range(3):
    _td = data["team_data"][str(_i + 1)]
    assert _td["ori_role_uids"] == [], _td
    assert _td["cur_role_uids"] == [], _td
print("1b) Sync team_data 初始为空 ok（不再误锁前 12 个角色）")

# ---- 1c) 未编成不允许出击；编成第 1 队 4 人 --------------------------------
H.h_conquering(c, [[3], [1, 2]], [[100]], [], [])
_deny = pushes_of(c, 19)
assert _deny and _deny[-1][1][1][0] == 1, "空队伍应拒绝出击: %s" % (_deny,)
_uids = [u for _p, u, _r in PD.role_instances(c)][:4]
assert len(_uids) == 4, _uids
H.h_conquering(c, [[7], []], [[101]], [], [[",".join(_uids), "", ""]])
assert c.state["conquering"]["teams"]["1"] == _uids, c.state["conquering"]
print("1c) 空队伍拒绝出击 + TeamEdit 编成第 1 队 ok（%d 人）" % len(_uids))

# ---- 2) BattleStart（3）：credit 减、开战 type=3、出战队替换 -----------------
old_deploy = list(PD.deploy_ids(c))
H.h_conquering(c, [[3], [1, 1]], [[100]], [], [])
p = pushes_of(c, 19)
assert p and p[-1][1][1][:2] == [0, 1], "19 应答 [0, stage]"
bs = [x for x in c.pushes if x[0] == R.C_BATTLE and x[1] and x[1][0][0] == 201]
assert bs, "应推 StartBattle"
assert c.state.get("battle_type") == 3, "type=3"
# ✅ 防回归：mob_group_id 必须真实存在（同 challenge 999001 坑）。
import battle as _B4
payload = json.loads(bs[-1][3][0][0])
assert payload["mob_group_id"] == _B4.MOB_GROUP_ID
assert payload.get("enemy_roles") and len(payload["enemy_roles"]) == 4, payload
assert all(int(r.get("faction") or 0) == 1 for r in payload["enemy_roles"])
print("2) BattleStart ok（type=3，4 只 enemy_roles，出战队替换）")

# ---- 3) 结算：credit 3→2、推 20/24、还原出战队 -----------------------------
CQ.on_battle_end(c)
assert pushes_of(c, 20), "应推 BattleEnd(20)"
p24 = pushes_of(c, 24)
assert p24 and p24[-1][1][1][1] == 5, "cur_credit=5（重置次数）: %s" % (p24[-1][1],)
assert PD.deploy_ids(c) == old_deploy, "出战队应还原"
assert c.state["conquering"]["credit"]["1"] == 2
print("3) 结算 ok（队 credit 2/3，重置次数 5，进度 stage=%s）"
      % c.state["conquering"]["stage"])

# ---- 4) Restart（6）：22 + 新 Sync（credit 回满） ---------------------------
H.h_conquering(c, [[6], []], [[101]], [], [])
assert pushes_of(c, 22), "应推 22"
blob2 = "".join(x[3][0][0] for x in pushes_of(c, 22))
d2 = json.loads(blob2)
assert d2["team_data"]["1"]["credit"] == 3, "restart 后队 credit 回满 3"
assert d2["cur_credit"] == 4, "restart 消耗 1 次重置（5→4）"
print("4) Restart ok（队 credit 3，重置次数 4）")

# ---- 5) TeamEdit（7）：23 + team_data JSON ---------------------------------
H.h_conquering(c, [[7], []], [[102]], [],
               [["role-local-201,role-local-302", "", ""]])
p23 = pushes_of(c, 23)
assert p23 and "team_data" in p23[-1][3][0][0], "23 应带 team_data"
d3 = json.loads(p23[-1][3][0][0])
assert d3["team_data"]["1"]["cur_role_uids"][:2] == ["role-local-201",
                                                     "role-local-302"]
print("5) TeamEdit ok")

# ---- 6) NewRound（2）：重新筛机器人 ---------------------------------------
old_seed = c.state["conquering"]["seed"]
before = copy.deepcopy(c.state["conquering"]["enemy_data"])
H.h_conquering(c, [[2], []], [[103]], [], [])
assert c.state["conquering"]["seed"] == old_seed + 1
assert pushes_of(c, 18), "应推 NewRound(18)"
after = c.state["conquering"]["enemy_data"]
assert len(after) == 9 and all(len(e["roles"]) == 4 for e in after)
assert after != before, "NewRound 应重新筛选机器人"
print("6) NewRound ok（重新筛 9 队）")

print()
print("ALL OK — レイドボス討伐（Conquering）通过")
