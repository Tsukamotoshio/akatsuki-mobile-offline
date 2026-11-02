# -*- coding: utf-8 -*-
"""星見の塔入口恢复（B 方案，2026-10-21 wa134）自测。

E1 服务器 design_data：20318 Lv2 / 20368 Lv1 / 110097 Lv1 的 999 -> 46
E2 can_start(10518)：quest506+42999 完成且 Lv110 -> True；缺 506 -> False
E3 send_exploration_sync：site17 解锁 -> city_list 含 5012；未解锁 -> 不含
E4 通关 5259 -> quest 10518 推完全部步骤（status 仍 Pending，等公会报告）
E5（有 UnityPy 时）客户端 design_8 两个叠加的三处字段已改
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import conditions as C          # noqa: E402
import handlers as H           # noqa: E402
import quests as Q              # noqa: E402
import rpc_ids as R             # noqa: E402

PATCH = {"20318": ("_cLevelLv2Val", 46),
         "20368": ("_cLevelLv1Val", 46),
         "110097": ("_cLevelLv1Val", 46)}


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


def base_state():
    return {"player_lv": 110,
            "quests": {"506": {"id": 506, "status": 4},
                       "42999": {"id": 42999, "status": 4}},
            "visited_cities": [101], "visited_maps": [101]}


def city_list(c):
    H.send_exploration_sync(c)
    for p in reversed(c.pushes):
        if p[0] == R.C_EXPLORATION and p[1] and p[1][0] == [3]:
            return json.loads(p[4][0][0])["city_list"]
    raise AssertionError("没有探索 Sync 推送")


# ---- E1 服务器 design_data ---------------------------------------------------
with open(os.path.join(HERE, "design_data.json"), encoding="utf-8") as f:
    _dd = json.load(f)
trig = _dd["trigger"]
for tid, (field, want) in PATCH.items():
    got = int((trig.get(tid) or {}).get(field) or 0)
    assert got == want, (tid, field, got)
assert int((_dd["quest"].get("10518") or {}).get("_recommendedLv")) == 46
print("E1 OK：design_data 20318/20368/110097 的 Lv999 -> 46；"
      "quest10518 推荐 Lv46")

# ---- E2 can_start(10518) ----------------------------------------------------
c = FakeConn(base_state())
assert C.can_start(c, 10518), C.explain(c, 10518)
st = base_state()
st["quests"].pop("506")
assert not C.can_start(FakeConn(st), 10518), "缺 quest506 不应可接"
st2 = base_state()
st2["player_lv"] = 45
assert not C.can_start(FakeConn(st2), 10518), "Lv45 不应可接"
print("E2 OK：10518 接取条件 = quest506 完成 + Lv46（110 过 / 45 不过）")

# ---- E3 世界地图节点 5012 ---------------------------------------------------
c = FakeConn(base_state())
cl = city_list(c)
assert cl.get("5012") is True, "site17 解锁后 city_list 应含 5012"
st = base_state()
st["quests"].pop("506")
cl2 = city_list(FakeConn(st))
assert "5012" not in cl2, "site17 未解锁不应显示 5012"
print("E3 OK：site17 解锁 -> city_list 含 5012；未解锁不含")

# ---- E4 通关 5259 -> 10518 步骤完成 -----------------------------------------
st = base_state()
st["quests"]["10518"] = {"id": 10518, "status": 3, "completed_step": 0,
                         "pending_step": 1, "pending_step_data": {}}
st["q10518"] = {"step": 1}
c = FakeConn(st)
out = Q.finish_explore_for_section(c, 5259)
q = c.state["quests"]["10518"]
assert out == [10518], out
assert q["status"] == 3 and q["completed_step"] == 2, q
assert q["pending_step"] == 0, q
print("E4 OK：section 5259 -> quest 10518 步骤 2/2（Pending 等公会报告）")

# ---- E5 客户端 design_8 叠加（无 UnityPy 时跳过） ---------------------------
try:
    sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools", "loc"))
    import unitypy_fix  # noqa: F401
    import UnityPy
except ImportError:
    print("E5 SKIP：当前环境无 UnityPy（客户端表已由 --check 校验）")
else:
    def _rows(path, table):
        env = UnityPy.load(path)
        for o in env.objects:
            if o.type.name != "MonoBehaviour":
                continue
            try:
                d = o.read_typetree()
            except Exception:
                continue
            if (d.get("m_Name") or "").lower() == table:
                return {int(r.get("_id") or 0): r
                        for r in (d.get("_rows") or [])}
        return {}

    for label, root in (("webroot_fix", "webroot_fix"),
                        ("webroot_cn", "webroot_cn")):
        dpath = os.path.join(os.path.dirname(HERE), root, "design")
        rows = _rows(os.path.join(dpath, "design_8.unity3d"), "trigger")
        for tid, (field, want) in PATCH.items():
            got = int((rows.get(int(tid)) or {}).get(field) or 0)
            assert got == want, (label, tid, field, got)
        qrows = _rows(os.path.join(dpath, "design_4.unity3d"), "quest")
        got = int((qrows.get(10518) or {}).get("_recommendedLv") or 0)
        assert got == 46, (label, "10518 recommendedLv", got)
    print("E5 OK：客户端 design_8 三处 + design_4 quest10518 推荐 Lv46")

print("ALL OK")
