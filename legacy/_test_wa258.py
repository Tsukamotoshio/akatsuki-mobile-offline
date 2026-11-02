# -*- coding: utf-8 -*-
"""wa258：初始货币/容量 + 首发队伍不吸入登录奖励角色。

C1 初始 BC(1)=0 / 友情(48)=0
C2 初始リュック=20 / 鉴定袋=20
C3 角色栏位=50（基础 50 + 扩充 0）
C4 deploy 为空时只回初始主角，不把全部已拥有角色拉进队伍
C5 剧情入队（grant_role join_team=True）在 deploy 为空时落初始队伍
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import currency as CUR
import handlers as H
import player_data as PD


class FakeConn:
    def __init__(self, state=None):
        self.state = dict(state or {})
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))

    # grant_role 内部的 push_level_sync / achv 钩子需要的最小属性
    addr = "test"


# C1：初始货币
c1 = FakeConn()
assert CUR.get(c1, 1) == 0, CUR.get(c1, 1)
assert CUR.get(c1, 48) == 0, CUR.get(c1, 48)
assert CUR._INIT[1] == 0 and CUR._INIT[48] == 0, CUR._INIT
print("C1 OK：初始 BC=0 / 友情=0")

# C2：初始背包 / 倉庫 / 鉴定格
assert H._BACKPACK_CAPS[0] == 20, H._BACKPACK_CAPS
assert H._BACKPACK_CAPS[1] == 100, H._BACKPACK_CAPS
assert H._BACKPACK_CAPS[5] == 20, H._BACKPACK_CAPS
assert H._BP_MAX_CAPS.get(2) == 1000, H._BP_MAX_CAPS
print("C2 OK：リュック 20 / 倉庫 100（上限1000）/ 鉴定袋 20")

# C3：角色栏位初始 50，上限 1000
assert H._ROLE_BASE_MAX == 50 and H._ROLE_EXTRA_MAX == 950, (
    H._ROLE_BASE_MAX, H._ROLE_EXTRA_MAX)
assert H.ROLE_MAX_NUMBER == 1000, H.ROLE_MAX_NUMBER
assert H._ROLE_CLIENT_ADDITIONAL == 800, H._ROLE_CLIENT_ADDITIONAL
print("C3 OK：角色栏位 50（上限 1000）")

# C4：deploy 为空时不把全部已拥有角色拉进队伍（登录奖励 73 咪西）
c4 = FakeConn({"roles_owned": [201, 302, 73]})
assert PD.deploy_ids(c4) == [201], PD.deploy_ids(c4)
c4b = FakeConn({"roles_owned": [201, 302, 73], "deploy": [201, 302]})
assert PD.deploy_ids(c4b) == [201, 302], PD.deploy_ids(c4b)
print("C4 OK：deploy 为空 → 只回 201（咪西 73 不自动出战）")

# C5：剧情入队（302）在 deploy 为空时创建 [201, 302]
c5 = FakeConn({"roles_owned": [201]})
assert PD.grant_role(c5, 302, join_team=True) is True
assert c5.state.get("deploy") == [201, 302], c5.state.get("deploy")
assert PD.deploy_ids(c5) == [201, 302], PD.deploy_ids(c5)
print("C5 OK：剧情入队 302 会创建 deploy=[201,302]")

print("ALL OK — wa258 初始值 + 队伍默认")
