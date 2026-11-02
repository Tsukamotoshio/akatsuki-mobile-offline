"""一次性功能测试：①支援不进先发（满 4 人时）、②Boss 层封门自动开。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B
import dungeon as DU


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# ---- ① 满 4 人 + 助っ人：助っ人在替补（order 4），不在先发 ---------------
# ③⁷⁹p：助っ人只在副本内计入队伍（城镇战客户端不带 supporter），
# 所以这两条用例要带 dungeon_instance。
c = FakeConn({"deploy": [201, 302, 2505, 39805], "helper_rid": 302,
              "dungeon_instance": 12})
starters = B.player_starter_roles(c)
bench = B.bench_roles(c)
print("starters:", starters, "| bench:", bench, "| enemy_first:", B.enemy_first_order(c))
assert starters == [201, 302, 2505, 39805]
assert bench == [302]
assert B.enemy_first_order(c) == 5
units = B._atb_units(c)
print("atb orders:", [u[0] for u in units])
assert 4 not in [u[0] for u in units], "替补(order 4)不该进出手队列"

# 先发只有 3 人时：助っ人补进先发（order 3），替补为空
c2 = FakeConn({"deploy": [201, 302, 2505], "helper_rid": 302,
               "dungeon_instance": 12})
print("3人 starters:", B.player_starter_roles(c2), "| bench:", B.bench_roles(c2))
assert B.player_starter_roles(c2) == [201, 302, 2505, 302]
assert B.bench_roles(c2) == []
assert B.enemy_first_order(c2) == 4

# ---- ② Boss 层（37006）怪全清 -> 推封门开启 -----------------------------
c3 = FakeConn({"dungeon_section": 80, "dungeon_floor_idx": 1})
DU.maybe_open_sealed_gates(c3, 101000152)
print("boss floor pushes:", [(u32, s32) for _, u32, s32, _ in c3.pushes])
assert any(s32 and s32[0][0] == 258 and s32[1][:2] == [105000104, 5]
           for _, _, s32, _ in c3.pushes), "缺封门开启(258 [105000104,5,..])"

# 普通层（37005）怪没清完：不推任何门
c4 = FakeConn({"dungeon_section": 80, "dungeon_floor_idx": 0})
DU.maybe_open_sealed_gates(c4, 101000102)
print("normal floor pushes:", c4.pushes)
assert not c4.pushes
# 清完 4 只：也不推（该层没有 launch=99999 的封门，普通门（launch=0）不动）
for u in (101000102, 101000222, 101000363, 101000410):
    DU.maybe_open_sealed_gates(c4, u)
print("normal floor after all dead:", c4.pushes)
assert not c4.pushes

print("ALL OK")
