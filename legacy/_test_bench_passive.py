# -*- coding: utf-8 -*-
"""替补角色的「味方全体」被动也要生效（2026-11-02 玩家反馈）。

玩家：怪盗B 的被动放在前排生效、放到替补（后排）就不生效。
P1 4505 放替补时，aura 参与构建
P2 全队（先发 4 人）吃到 magic_null 3 次
P3 替补不会生成 out["roles"] 的场上数值条目
P4 4505 放先发时行为不变（仍给全队）
P5 替补被动也要给上场队员挂图标（513 status 8038）
P6 passive_status 记录这些图标（战斗结束 514 清场用）
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B  # noqa: E402
import rpc_ids as R  # noqa: E402

FAIL = []


def chk(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAIL.append(msg)


class C:
    def __init__(self, st):
        self.state = st
        self.pushes = []

    def push(self, *a, **k):
        self.pushes.append((a, k))


real = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "save_state.json"), encoding="utf-8"))
owned = list(real.get("roles_owned") or [])
if 4505 not in owned:
    owned.append(4505)
base = [r for r in (real.get("deploy") or []) if int(r) != 4505][:4]
if len(base) < 4:
    base = (base + [201, 302, 2505, 62112])[:4]

# ---- P1/P2/P3：4505 在替补 --------------------------------------------
st = copy.deepcopy(real)
st["roles_owned"] = owned
st["deploy"] = list(base)
st["team_sub"] = [4505]
c = C(st)
out = B._passive_fx_build(c)
bench_aura = [a for a in out["auras"] if int(a.get("order") or -1) == 4]
chk(bool(bench_aura), "P1 替补 4505 的 aura 已参与构建")
chk(any(int(a.get("magic_null_cap") or 0) >= 3 for a in bench_aura),
    "P1 替补 aura 含魔法无效 3 次")
all_ok = True
for o in range(4):
    fx = out["roles"].get(str(o)) or {}
    if int(fx.get("magic_null_cap") or 0) < 3:
        all_ok = False
chk(all_ok, "P2 先发 4 人都吃到 magic_null 3 次")
chk("4" not in out["roles"], "P3 替补不生成场上 roles 条目")

# ---- P4：4505 放先发 ------------------------------------------------
st2 = copy.deepcopy(real)
st2["roles_owned"] = owned
st2["deploy"] = [4505] + [r for r in base if int(r) != 4505][:3]
st2["team_sub"] = []
c2 = C(st2)
out2 = B._passive_fx_build(c2)
chk(int((out2["roles"].get("0") or {}).get("magic_null_cap") or 0) >= 3,
    "P4 4505 先发时自身仍有 magic_null")
chk(all(int((out2["roles"].get(str(o)) or {}).get("magic_null_cap") or 0) >= 3
        for o in range(4)), "P4 先发时全队仍有 3 次")

# ---- P5/P6：替补被动的图标也要挂到上场队员 ------------------------------
# 玩家判断"被动生效"主要看头上图标（1054 + 剩余次数）；只改数值不够。
c3 = C(copy.deepcopy(st))
B.passive_inject(c3)
icon_uids = []
for a, k in c3.pushes:
    if not a or a[0] != R.C_STATUS:
        continue
    u32 = k.get("uint32") or []
    if not u32 or u32[0] != [513]:
        continue
    body = (k.get("strings") or [[None]])[0][0]
    try:
        ent = json.loads(body)
    except (TypeError, ValueError):
        continue
    if int((ent.get("status") or {}).get("id") or 0) == 8038:
        icon_uids.append(str(ent.get("uid") or ""))
chk(len(set(icon_uids)) >= 3,
    "P5 替补 4505 的魔法无效图标已挂到上场队员（513×%d）"
    % len(set(icon_uids)))
ps = [x for x in (c3.state.get("passive_status") or [])
      if int(x[1]) == 8038]
chk(len(ps) >= 3, "P6 passive_status 记录 8038 ×%d（战斗结束可清）" % len(ps))

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
