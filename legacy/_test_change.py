"""一次性功能测试：战斗内入れ替え（112 Change -> 222）。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


st = {
    "role_hp": [404, 247, 646, 605, 999, 221],
    "role_hp_initial": [404, 247, 646, 605, 999, 221],
    "cp": {1: 80, 4: 130},          # 真机里键是 int（order）；JSON 存盘才会变字符串
    "atb": [[0, 15.0, 20], [1, 11.0, 30], [4, 12.0, 40]],
}
c = FakeConn(st)
B.on_change(c, [1, 4])
mod, u32, s32, strings = c.pushes[-1]
print("push u32:", u32, "| s32:", s32)
print("timeline:", strings[0][0][:120])
assert u32[0][0] == 222
assert s32 == [[1, 1, 4]], s32
tl = json.loads(strings[0][0])
assert "timeline_infos" in tl and tl["timeline_infos"], tl
print("role_hp after:", st["role_hp"])
assert st["role_hp"] == [404, 999, 646, 605, 247, 221]
assert st["cp"] == {1: 130, 4: 80}, st["cp"]
print("atb after:", st["atb"])
# wa242：_swap_orders 现在统一走 _normalize_atb（队首 delay=0 + 追加 tie 位），
# 并在没有完整身份映射时对调 SPD。延迟/SPD 仍按旧语义跟角色走。
assert st["atb"] == [[0, 15.0, 0, 0], [1, 12.0, 20, 2],
                     [4, 11.0, 10, 1]], st["atb"]

# 取消路径（target=-1）：mode 0，账本不动
c2 = FakeConn({"role_hp": [1, 2, 3, 4, 5], "atb": [[0, 10.0, 0], [1, 11.0, 1]]})
B.on_change(c2, [2, -1])
u32b, s32b, strb = c2.pushes[-1][1], c2.pushes[-1][2], c2.pushes[-1][3]
print("cancel push s32:", s32b)
assert s32b == [[0, 2, -1]]
assert c2.state["role_hp"] == [1, 2, 3, 4, 5]

print("ALL OK")
