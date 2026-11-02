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
# wa216：角色仓库已按用户要求精简（只留素材咪西/莉夏/编队），锁定的 pid
# 必须取当前实际拥有的实例，不能写死 302（已不在仓库）。
c = FakeConn(copy.deepcopy(real))
_pid, _uid, _rid = PD.role_instances(c)[0]
H.h_role(c, [[260]], [], [], [[json.dumps({str(_pid): True})]])
p = find(c, 516)
assert p is not None, "260 → 516"
assert p[3][0] and json.loads(p[3][0][0]) == {str(_pid): True}, "516 应回显设置"
assert _uid in (c.state.get("role_locked") or []), "落账 uid"
d = PD.role_def(_rid, c)
assert d.get("locked") is True, "role_def 应带 locked"
H.h_role(c, [[260]], [], [], [[json.dumps({str(_pid): False})]])
assert _uid not in (c.state.get("role_locked") or []), "解锁"
print("1) SetLocked ok（pid=%s uid=%s）" % (_pid, _uid))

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
if 67 not in PD.roles_owned(c):
    PD.grant_role(c, 67)                   # 当前存档可能已没有 67 本体
uids = PD.add_role_dupe(c, 67, 1)          # みっしぃ _disband=100
before = C.get(c, 16)
H.h_role(c, [[265]], [], [], [[uids[0]]])
p = find(c, 521)
assert p[1][1] == [1, 100], "应解雇 1 人退 100: %s" % (p[1][1],)
assert uids[0] not in (PD.role_dupes(c).get("67") or []), "dupe 应删除"
after = C.get(c, 16)
assert after - before == 100, "退款 %s -> %s" % (before, after)
assert find(c, 513) is not None, "应补推角色同步"
# ★ wa278：513 必须**先于** 521——客户端收到 521 立刻 Reset()，
#   用当时的 RolePool 重建解雇列表；反序会把被解雇角色留在列表里，
#   再点它 HasRole=false，265 发不出去（用户实报"要退出界面重进"）。
_i521 = next(i for i, x in enumerate(c.pushes)
             if x[0] == R.C_ROLE and x[1] and x[1][0]
             and x[1][0][0] == 521)
_i513 = next(i for i, x in enumerate(c.pushes)
             if x[0] == R.C_ROLE and x[1] and x[1][0]
             and x[1][0][0] == 513)
assert _i513 < _i521, ("513 必须先于 521（实际 513@%d 521@%d）"
                       % (_i513, _i521))
print("3) 解雇複体 ok（+100 ミラ，513 先于 521）")

# ---- 3b) グリーンみっしぃ★5（role 55）：_consumeContext 是行 id，不是位图 --
# 客户端解析 role_consume_context 行 6 → flags [1,1,0,0] → 3（可解雇）。
# 旧服务器把 6 当位图 → 6&1=0 → 客户端允许选择、服务器回 0 人
# （用户 2026-10-26 实报"解雇一次不退出再进会提示 0 名"）。
c = FakeConn(copy.deepcopy(real))
if 55 not in PD.roles_owned(c):
    PD.grant_role(c, 55)
u55 = PD.add_role_dupe(c, 55, 1)[0]
H.h_role(c, [[265]], [], [], [[u55]])
p = find(c, 521)
assert p[1][1] == [1, 500], "role 55 应可解雇（500 ミラ）: %s" % (p[1][1],)
assert u55 not in (PD.role_dupes(c).get("55") or []), "role 55 dupe 应删除"
print("3b) グリーンみっしぃ★5(55) 可解雇 ok（+500 ミラ）")

# ---- 3c) 解雇时 orbments 要留给 h_role 还原背包镜像 ----------------------
# consume_role_instance 内部不能提前 pop orbments：h_role 265 之后还要
# 拿 master_sid/slots 调 push_bag_mirror(add=True)。
c = FakeConn(copy.deepcopy(real))
if 67 not in PD.roles_owned(c):
    PD.grant_role(c, 67)
u67 = PD.add_role_dupe(c, 67, 1)[0]
c.state.setdefault("orbments", {})[u67] = {
    "master_iid": 91002, "master_sid": 991230,
    "slots": {"1": 991231},
}
import items as IT
_calls = []
_orig_mirror = IT.push_bag_mirror
IT.push_bag_mirror = lambda conn, sid, add=False: _calls.append((sid, add))
try:
    H.h_role(c, [[265]], [], [], [[u67]])
finally:
    IT.push_bag_mirror = _orig_mirror
assert u67 not in (c.state.get("orbments") or {}), "解雇后账本应清"
assert {s for s, _a in _calls} >= {991230, 991231}, \
    ("解雇应收回装备中的石英镜像", _calls)
print("3c) 解雇还原装备石英镜像 ok（%s）" % (_calls,))

# ---- 3d0) 离线默认上限仍是 10：12 人只处理前 10 ---------------------------
H._DISBAND_MAX = 10
c = FakeConn(copy.deepcopy(real))
# 2026-11-01 严格栏位：先给足栏位，避免 add_role_dupe 被容量截断
c.state["role_max_extra"] = PD.ROLE_EXTRA_MAX
if 67 not in PD.roles_owned(c):
    PD.grant_role(c, 67)
_u12o = PD.add_role_dupe(c, 67, 12)
H.h_role(c, [[265]], [], [], [_u12o])
_p = find(c, 521)
assert _p[1][1] == [10, 1000], "离线 12 人应截到 10: %s" % (_p[1][1],)
_dupes = PD.role_dupes(c).get("67") or []
assert sum(1 for u in _u12o if u in _dupes) == 2, "离线应只留下 2 只"
print("3d0) 离线默认上限 10 ok（12 请求 → 解雇 10，留 2）")

# ---- 3d) 在线/开发版一批 12 人（上限 10 → 100） --------------------------
H._DISBAND_MAX = 100
c = FakeConn(copy.deepcopy(real))
c.state["role_max_extra"] = PD.ROLE_EXTRA_MAX
if 67 not in PD.roles_owned(c):
    PD.grant_role(c, 67)
_u12 = PD.add_role_dupe(c, 67, 12)
_before = C.get(c, 16)
H.h_role(c, [[265]], [], [], [_u12])
_p = find(c, 521)
assert _p[1][1] == [12, 1200], "12 人应全部解雇: %s" % (_p[1][1],)
_dupes = PD.role_dupes(c).get("67") or []
assert all(u not in _dupes for u in _u12), "12 只 dupe 都应删除"
assert C.get(c, 16) - _before == 1200, "退款应为 1200"
print("3d) 一批 12 人解雇 ok（+1200 ミラ）")

# ---- 3e) 上限 100：发 101 只处理前 100 -----------------------------------
c = FakeConn(copy.deepcopy(real))
# 2026-11-01 严格栏位：先给足 1000 栏位，避免 add_role_dupe 被栏位截断
# （本用例只验证解雇上限 100，不验证栏位）。
c.state["role_max_extra"] = PD.ROLE_EXTRA_MAX
if 67 not in PD.roles_owned(c):
    PD.grant_role(c, 67)
_u101 = PD.add_role_dupe(c, 67, 101)
H.h_role(c, [[265]], [], [], [_u101])
_p = find(c, 521)
assert _p[1][1] == [100, 10000], "101 人应截到 100: %s" % (_p[1][1],)
_dupes = PD.role_dupes(c).get("67") or []
_remain = [u for u in _u101 if u in _dupes]
assert len(_remain) == 1, "应只留下 1 只未被处理: %d" % len(_remain)
print("3e) 上限 100 ok（101 请求 → 解雇 100，留 1）")

# ---- 4) 265 无效 uid：仍回 [0,0]（防转圈） --------------------------------
c = FakeConn(copy.deepcopy(real))
H.h_role(c, [[265]], [], [], [["no-such-uid"]])
assert find(c, 521)[1][1] == [0, 0], "无效也应回 521"
print("4) 无效请求回包 ok")

# ---- 4b) 单个角色 consume 异常：不能卡 loading，其余照常 + 仍回 521 --------
# 玩家实报"批量解雇卡 loading"；客户端 EditDisband 只在收到 521 后关
# loading。任何 uid 处理异常都不能越过 521。
c = FakeConn(copy.deepcopy(real))
c.state["role_max_extra"] = PD.ROLE_EXTRA_MAX
if 67 not in PD.roles_owned(c):
    PD.grant_role(c, 67)
_u2 = PD.add_role_dupe(c, 67, 2)
_orig_consume = PD.consume_role_instance


def _boom_consume(conn, rid, uid):
    if uid == _u2[0]:
        raise RuntimeError("boom-265")
    return _orig_consume(conn, rid, uid)


PD.consume_role_instance = _boom_consume
try:
    H.h_role(c, [[265]], [], [], [_u2])
finally:
    PD.consume_role_instance = _orig_consume
_p = find(c, 521)
assert _p is not None, "单个 uid 异常也必须回 521"
assert _p[1][1] == [1, 100], "其余角色照常解雇: %s" % (_p[1][1],)
_dupes = PD.role_dupes(c).get("67") or []
assert _u2[1] not in _dupes and _u2[0] in _dupes, (_u2, _dupes)
print("4b) 单个 consume 异常仍回 521（其余照常解雇）")

# ---- 5) 266 短槽位表（3 人队发 6 个 int）：接受 + 522 垫齐 8 个 ------------
c = FakeConn(copy.deepcopy(real))
slots6 = [2, 0, 0, 1, 3, 0]
H.h_role(c, [[266], slots6], [], [], [[]])
p = last(c)
assert p[1][0][0] == 522, "266 → 522"
assert len(p[1][1]) == 8, "522 槽位表应垫齐 8 个，得 %d" % len(p[1][1])
_vals = c.state["deploy_slots"]
assert len(_vals) == 8 and _vals[:6] == slots6, "存归一 4 对（前 3 对保留）"
_pairs = [(_vals[i], _vals[i + 1]) for i in range(0, 8, 2)]
assert len(set(_pairs)) == 4, "4 对必须唯一: %s" % (_pairs,)
assert PD.deploy_slots(c) == _vals, "读回与保存一致"
print("5) 短表保存 ok（归一 4 对唯一）")

print()
print("ALL OK — 编成（解雇/锁定/阵型）通过")
