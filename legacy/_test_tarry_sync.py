# -*- coding: utf-8 -*-
"""wa237：-delay 被动/status 同步到客户端（219/220）。

客户端 SkillInfo.ComputeTarry 只认 RoleData.SkillTarryChange；
以前服务器只在内部按 -delay 推进时间轴，客户端预览仍是 base tarry
（SPD 130 时 tarry 20 → 显示 15）。本测试验证：
  * AllElementSkillTarry -30% → 该 SkillType 的 8 个元素键各发 219=70
  * SpellTarry -50% → 8 个元素键各发 220=50
  * 只发变化值；状态消失发 100 复位
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import battle as B  # noqa: E402

fails = []


def chk(name, cond, detail=""):
    print("%-4s %-52s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


class FakeConn:
    def __init__(self):
        self.state = {"atb": [[0, 130, 0, 0], [1, 130, 0, 1],
                              [2, 100, 0, 2]]}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


c = FakeConn()
mods = {0: {}, 1: {"tarry": {(2, 0): -30}}}
B._combat_status_mods = lambda conn, order: mods.get(int(order), {})
B._fx_role = lambda conn, order: {}
B._fx_party_at = lambda conn, order: {}
B._is_enemy = lambda conn, order: int(order) >= 2
B.enemy_first_order = lambda conn: 2

B._push_tarry_changes(c)
p = [(u[0][0], s[0]) for _m, u, s, _st in c.pushes]
chk("T1 all-element craft 8 keys",
    len(p) == 8 and all(x[0] == 219 and x[1][0] == 1 for x in p),
    p)
keys = sorted(x[1][1] for x in p)
chk("T2 keys type2*10+0..7", keys == list(range(20, 28)), keys)
chk("T3 value 70", all(x[1][2] == 70 for x in p),
    [x[1][2] for x in p])

# T4 第二次同状态：不再重复发
n0 = len(c.pushes)
B._push_tarry_changes(c)
chk("T4 dedupe", len(c.pushes) == n0, len(c.pushes) - n0)

# T5 状态消失：8 个键全部发 100 复位
mods[1] = {}
B._push_tarry_changes(c)
reset = c.pushes[n0:]
chk("T5 reset 100", len(reset) == 8
    and all(s[0][2] == 100 for _m, _u, s, _st in reset),
    [s[0] for _m, _u, s, _st in reset])

# T6 咏唱延迟 -50% → 220 的 8 个元素
mods[0] = {"spell_tarry": {0: -50}}
n1 = len(c.pushes)
B._push_tarry_changes(c)
sp = c.pushes[n1:]
chk("T6 spell 8 keys", len(sp) == 8
    and all(u[0][0] == 220 and s[0][2] == 50 for _m, u, s, _st in sp),
    [(u[0][0], s[0]) for _m, u, s, _st in sp])
chk("T7 spell keys 0..7",
    sorted(s[0][1] for _m, _u, s, _st in sp) == list(range(8)),
    sorted(s[0][1] for _m, _u, s, _st in sp))

# T8 指定元素/类型只发一个键（先把咏唱状态清掉，避免复位包混进来）
mods[0] = {}
B._push_tarry_changes(c)
n2 = len(c.pushes)
mods[0] = {"tarry": {(1, 3): -10}}
B._push_tarry_changes(c)
one = c.pushes[n2:]
chk("T8 specific key", len(one) == 1
    and one[0][1][0][0] == 219
    and one[0][2][0][1] == 13
    and one[0][2][0][2] == 90,
    [(u[0][0], s[0]) for _m, u, s, _st in one])

print("")
if fails:
    print("FAIL:", fails)
    sys.exit(1)
print("ALL OK (8 checks)")
