"""一次性功能测试：队伍保存 role 258 -> 514 EditTeam。

覆盖：正常保存 / 坏 JSON 也必须回 514 / 替补席落 state / 257 同步带上新顺序。
用真实存档拷贝当 conn，persist 打桩（不写盘）。
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import handlers as H
import player_data as PD
import quests as Q

Q.persist = lambda conn: None          # 测试不落盘（防误写真实存档）


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, strings))


HERE = os.path.dirname(os.path.abspath(__file__))
real = json.load(open(os.path.join(HERE, "save_state.json"), encoding="utf-8"))

# 角色仓库精简后 roles_owned 里可能留有已不存在的本体（例如 31），
# 以实际实例里的本体（uid=role-local-<rid>）为准，避免测试假失败。
_base = []
for _pid, _uid, _rid in PD.role_instances(FakeConn(copy.deepcopy(real))):
    if _uid == "role-local-%d" % _rid and _rid not in _base:
        _base.append(_rid)
owned = _base or list(real.get("roles_owned") or [201])
uids = [PD.role_def(r)["uid"] for r in owned[:3]]
order = json.dumps([uids + [None] * (4 - len(uids)), [None] * 4])

# ---- 1) 正常保存：必须回 514 + deploy 更新 --------------------------------
c = FakeConn(copy.deepcopy(real))
H.h_role(c, [[258], []], [], [], [[order]])
# 2026-10-27：飞行船 PR 之后，EditTeam 还会推角色 behavior（564）等
# 后续包，514 不再一定是最后一包；按命令找。
mod, u32, strs = next(p for p in c.pushes if p[1] and p[1][0][0] == 514)
print("reply cmd:", u32[0][0], "| buckets:", u32, "| strings:", strs)
assert u32[0][0] == 514, "must reply EditTeam(514)"
reply = json.loads(strs[0][0])
print("reply order:", reply)
print("deploy:", c.state.get("deploy"), "team_sub:", c.state.get("team_sub"))
assert c.state["deploy"] == owned[:3], "deploy should follow saved order"

# ---- 2) 坏 JSON：仍必须回 514（否则客户端一直转圈），deploy 不动 ----------
c2 = FakeConn(copy.deepcopy(real))
H.h_role(c2, [[258], []], [], [], [["not-json"]])
u32b, strsb = c2.pushes[-1][1], c2.pushes[-1][2]
print("bad-json reply cmd:", u32b[0][0], "| order:", strsb[0][0])
assert u32b[0][0] == 514
assert c2.state.get("deploy") == real.get("deploy")

# ---- 3) 替补席也要落 state + 回包 ----------------------------------------
c3 = FakeConn(copy.deepcopy(real))
sub_order = json.dumps([[uids[0], None, None, None],
                        [uids[1] if len(uids) > 1 else uids[0], None, None, None]])
H.h_role(c3, [[258], []], [], [], [[sub_order]])
print("with-sub deploy:", c3.state.get("deploy"), "sub:", c3.state.get("team_sub"))
assert c3.state["team_sub"] == [owned[1]] if len(owned) > 1 else True

# ---- 4) 保存后重连同步(257)：队伍顺序字符串要带新顺序 ----------------------
H.h_role(c, [[257]], [], [], [])
sync_strs = c.pushes[-1][2][0]
team = json.loads(sync_strs[1])
print("sync team order:", team)
assert team[0][:len(uids)] == uids
assert team[0][3] is None

# ---- 5) 编成槽位保存 266 -> 必须回 522（EditDeployment 的另一半转圈） ------
c4 = FakeConn(copy.deepcopy(real))
slots = [2, 0, 0, 1, 3, 0, 1, 0]
H.h_role(c4, [[266], slots], [], [], [[]])
u32c, strsc = c4.pushes[-1][1], c4.pushes[-1][2]
print("266 reply: u32:", u32c, "str:", strsc)
assert u32c[0][0] == 522, "must reply TeamDeployment(522)"
assert u32c[1] == slots
assert strsc == [[]]
print("deploy_slots:", c4.state.get("deploy_slots"))
assert c4.state["deploy_slots"] == slots

# 坏槽位（奇数个 = 不成对；2026-10-17 起 <8 已合法：短队伍只发有人的槽）：
# 仍回 522（转圈必须收），state 不动
c5 = FakeConn(copy.deepcopy(real))
H.h_role(c5, [[266], [1, 2, 3]], [], [], [[]])
print("bad-slots reply:", c5.pushes[-1][1])
assert c5.pushes[-1][1][0][0] == 522
assert c5.state.get("deploy_slots") == real.get("deploy_slots")

# 257 同步载荷里的 deployment 必须是槽位表（>=8 个 int），不是角色 id
# 2026-10-23：SyncData 改为 DataSegment 分片（首包片数，之后每包一片）。
_start = len(c4.pushes)
H.h_role(c4, [[257]], [], [], [])
_new = c4.pushes[_start:]
_n = int(_new[0][2][0][0])
assert _n == len(_new) - 1, (_n, len(_new))
payload = json.loads("".join(p[2][0][0] for p in _new[1:]))
print("sync deployment:", payload["deployment"])
assert payload["deployment"] == slots

print("ALL OK")
