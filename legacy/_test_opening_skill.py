# -*- coding: utf-8 -*-
"""③⁷⁹n 战斗开场演出（114 → 225 skill 100099 + 218）自测。

客户端实证：
  * RPCStartStatus.OnSendRPC → OpeningSkill() 发 114，并新建空 BattleCmd；
  * HandleSkillPolling(225) 把 attack info 追加进当前 _battleCmd；
  * HandleOpeningSkill(218) 只读 strargs[0]（SyncTimeline），把 _battleCmd
    用事件 15 派发 → RPCStartStatus.HandleCmd 演 battleAttackInfo；
  * design skill 100099 的 _skillScript = battle_battlestart
    （BSC = cam01_01 + battle_battlestart.prefab + 2 个 sfx）。

以前服务器只回空 211（放行状态机）→ 开场特效缺失（用户实报）。
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B


class FakeConn:
    def __init__(self):
        self.state = {"atb": [[0, 100, 0, 0], [1, 90, 10, 1],
                              [2, 200, 20, 2]]}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


c = FakeConn()
# ③⁷⁹p：MASTER ARTS 开场演出只在队伍有人装备核心回路时播。
B._party_has_master_quartz = lambda conn: True
ret = B.on_battle_ready(c)
ids = [u32[0][0] for _m, u32, _s, _st in c.pushes]
assert ids == [225, 225, 218], c.pushes

# 第一包：分片头
assert c.pushes[0][3] == [["1"]], c.pushes[0]
# 第二包：attack info 列表
infos = json.loads(c.pushes[1][3][0][0])
assert len(infos) == 1, infos
info = infos[0]
assert info["skill"] == 100099, info
assert info["is_opening"] is True, info
assert info["caster"] == [0], info
assert info["attackees_info"] == {} and info["extra_status"] == {}, info
# ⚠️ 实机 02:13:13 NRE：AttackPerformCmd.OnDataUpdate → UpdateRoleData(null)
# 两个 RoleDataUpdate 必须是非 null 且内层两个字典也非 null。
for _k in ("cost_update", "roles_data_update"):
    assert isinstance(info[_k], dict), (info.get(_k), _k)
    assert info[_k]["role_update"] == {}, info[_k]
    assert info[_k]["role_update_by_status"] == {}, info[_k]
assert c.pushes[1][3][0][1] == "[]", c.pushes[1]
# 第三包：218 + SyncTimeline
tl = json.loads(c.pushes[2][3][0][0])
assert "timeline_infos" in tl and len(tl["timeline_infos"]) == 3, tl
assert set(tl["timeline_infos"]) == {"0", "1", "2"}, tl
assert ret["skill"] == 100099
print("O1 114 -> 225(头) + 225(skill 100099 battle_battlestart) + 218(时间轴) OK")

# O2：全队没有核心回路 → 只回空 211（不播 MASTER ARTS）
c2 = FakeConn()
B._party_has_master_quartz = lambda conn: False
ret2 = B.on_battle_ready(c2)
ids2 = [u32[0][0] for _m, u32, _s, _st in c2.pushes]
assert ids2 == [211], c2.pushes
assert ret2 == []
print("O2 无核心回路 -> 仅 211(空) 放行 OK")
print("ALL OK")
