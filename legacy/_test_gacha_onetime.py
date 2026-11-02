# -*- coding: utf-8 -*-
"""一次性/回数限定卡池抽完消失（2026-10-21，用户第 9 条）。

"只能抽取 1 次的卡池抽完后应消失，不能重登再出现"
实现：
  * conn.state["gacha_draws"] = {boxId: 已抽次数}（SAVE_KEYS）；
  * _valid_gacha_box_ids 过滤 limited>0 且已抽>=limited 的盒；
  * box 1（チュートリアル，limited=1）只认 gacha_draws；quest 9004 在教学
    流程里先于实际抽卡完成，不能再拿它当“已抽”依据（2026-10-30 修复）。
"""
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import handlers as H   # noqa: E402
import rpc_ids as R    # noqa: E402

real = json.load(open(os.path.join(HERE, "save_state.json"), encoding="utf-8"))


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# ---- G1 未抽过（且无 9004）→ box 1 在列表里 ------------------------------
st = copy.deepcopy(real)
st.pop("gacha_draws", None)
st.get("quests", {}).pop("9004", None)
ids = H._valid_gacha_box_ids(FakeConn(st))
assert 1 in ids, ("box1 应可抽", ids)
print("G1 OK：未抽过时 box 1 出现在有效列表")

# ---- G2 抽过一次（gacha_draws=1）→ box 1 消失 ----------------------------
st2 = copy.deepcopy(real)
st2["gacha_draws"] = {"1": 1}
ids2 = H._valid_gacha_box_ids(FakeConn(st2))
assert 1 not in ids2, ("box1 抽完应消失", ids2)
assert ids2, "列表不能为空（客户端会 NRE）"
print("G2 OK：抽满 1 次后 box 1 不再下发（其余盒 %d 个）" % len(ids2))

# ---- G3 教学：无 gacha_draws 但 9004 已完成 → box 1 仍可抽 ---------------
# 2026-10-30 修复：9004 在教学流程里先完成，不能据此判断已抽。
st3 = copy.deepcopy(real)
st3.pop("gacha_draws", None)
assert (st3.get("quests", {}).get("9004") or {}).get("status") == 4
ids3 = H._valid_gacha_box_ids(FakeConn(st3))
assert 1 in ids3, ("quest9004 完成但没抽过时应仍可抽", ids3)
print("G3 OK：quest9004 完成但无 gacha_draws → box 1 保留")

# ---- G4 cmd12 下发 box_limited = {boxId: 已抽次数} ------------------------
c = FakeConn(copy.deepcopy(st2))
H.h_gacha(c, [[12], []], [], [], [])
p = [x for x in c.pushes if x[0] == R.C_GACHA and x[1] and x[1][0] == [13]]
assert p, c.pushes
data = json.loads(p[-1][3][0][0])
assert data["box_limited"].get("1") == 1, data["box_limited"]
assert data["ever"], "ever 应为持有角色 id 列表"
print("G4 OK：GachaData box_limited={1:1}，ever %d 个角色"
      % len(data["ever"]))

print("ALL OK")
