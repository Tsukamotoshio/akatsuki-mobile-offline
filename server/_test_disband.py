"""编成：解雇 265 / 锁定 260 / 阵型短表 266 的离线测试。"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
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


def last(c):
    return c.pushes[-1]


def find(c, cmd, mod=R.C_ROLE):
    """按 (module, cmd) 找推送（265 后面还跟 513/等级同步，last 不一定是回执）。"""
    for x in reversed(c.pushes):
        if x[0] == mod and x[1] and x[1][0] and x[1][0][0] == cmd:
            return x
    return None


# ---- 1) 260 SetLocked：落账 + 516 回显 + role_def 透传 ---------------------
c = FakeConn(copy.deepcopy(real))
H.h_role(c, [[260]], [], [], [[json.dumps({"302": True})]])
p = find(c, 516)
assert p is not None, "260 → 516"
assert p[3][0] and json.loads(p[3][0][0]) == {"302": True}, "516 应回显设置"
assert "role-local-302" in (c.state.get("role_locked") or []), "落账 uid"
d = PD.role_def(302, c)
assert d.get("locked") is True, "role_def 应带 locked"
H.h_role(c, [[260]], [], [], [[json.dumps({"302": False})]])
assert "role-local-302" not in (c.state.get("role_locked") or []), "解锁"
print("1) SetLocked ok")

# ---- 2) 265 保护角色：201 → [0,0]；在队角色 → [0,0] ------------------------
c = FakeConn(copy.deepcopy(real))
H.h_role(c, [[265]], [], [], [["role-local-201"]])
p = find(c, 521)
assert p is not None and p[1][1] == [0, 0], "201 应被拒 [0,0]"
# 在队（非保护）角色本体
dep = [r for r in PD.deploy_ids(c) if r not in (201, 1001, 302)]
if dep:
    u = PD.base_uid_of(c, dep[0])
    H.h_role(c, [[265]], [], [], [[u]])
    assert find(c, 521)[1][1] == [0, 0], "在队本体应被拒"
print("2) 保护/在队拦截 ok（deploy=%s）" % dep)

# ---- 3) 265 正常解雇複製体：521=[1, 100]，退款入账，dupe 消失 -------------
c = FakeConn(copy.deepcopy(real))
import currency as C
uids = PD.add_role_dupe(c, 67, 1)          # みっしぃ _disband=100
before = C.get(c, 16)
H.h_role(c, [[265]], [], [], [[uids[0]]])
p = find(c, 521)
assert p[1][1] == [1, 100], "应解雇 1 人退 100: %s" % (p[1][1],)
assert uids[0] not in (PD.role_dupes(c).get("67") or []), "dupe 应删除"
after = C.get(c, 16)
assert after - before == 100, "退款 %s -> %s" % (before, after)
assert find(c, 513) is not None, "应补推角色同步"
print("3) 解雇複製体 ok（+100 ミラ）")

# ---- 4) 265 无效 uid：仍回 [0,0]（防转圈） --------------------------------
c = FakeConn(copy.deepcopy(real))
H.h_role(c, [[265]], [], [], [["no-such-uid"]])
assert find(c, 521)[1][1] == [0, 0], "无效也应回 521"
print("4) 无效请求回包 ok")

# ---- 5) 266 短槽位表（3 人队发 6 个 int）：接受 + 522 垫齐 8 个 ------------
c = FakeConn(copy.deepcopy(real))
slots6 = [2, 0, 0, 1, 3, 0]
H.h_role(c, [[266], slots6], [], [], [[]])
p = last(c)
assert p[1][0][0] == 522, "266 → 522"
assert len(p[1][1]) == 8, "522 槽位表应垫齐 8 个，得 %d" % len(p[1][1])
assert c.state["deploy_slots"] == slots6, "存原始短表"
assert PD.deploy_slots(c)[:6] == slots6 and len(PD.deploy_slots(c)) == 8
print("5) 短表保存 ok（存 6 垫 8）")

print()
print("ALL OK — 编成（解雇/锁定/阵型）通过")
