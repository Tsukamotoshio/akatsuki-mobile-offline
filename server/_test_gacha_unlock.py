# -*- coding: utf-8 -*-
"""③⁷⁴ 卡池章节解锁 + 友情页 ★4/★5 确定 离线测试。

- S1 无 quests → 故事盒 11-18 全隐；常驻（20/31/36/40/1/1321）可见；43 排除
- S2 = 真实存档（107 已通）→ 序章盒 11 出现、1 章盒 12 未出现
- S3 逐章推进：206→12 出现；307→13 出现（14 仍未）
- S4 全章通 → 11-18 全出现
- S5 h_gacha cmd5 端到端 → 推送 R.C_GACHA [6]=[0]+ids
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import handlers as H
import quests as Q
import rpc_ids as R

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


HERE = os.path.dirname(os.path.abspath(__file__))
real = json.load(open(os.path.join(HERE, "save_state.json"), encoding="utf-8"))

# ③⁸² 续：Gacha_Tool 的强制开放/关闭（gacha_open_override.json）会改变
# _valid_gacha_box_ids 的结果，本测试只验证"自动解锁规则"，先中和覆盖表。
H._gacha_open_override = lambda: {"open": [], "close": []}

STORY = (11, 12, 13, 14, 15, 16, 17, 18)
ENDS = (107, 206, 307, 407, 509, 612, 712, 824)

# ---- S1 无 quests ------------------------------------------------------
c1 = FakeConn(copy.deepcopy(real))
c1.state["quests"] = {}
ids1 = H._valid_gacha_box_ids(c1)
assert not any(i in ids1 for i in STORY), ids1
assert set((1, 20, 31, 36, 40, 1321)).issubset(ids1), ids1
assert 43 not in ids1, ids1
print("S1 OK（无进度）：", ids1)

# ---- S2 真实存档归一化（序章已通、1章未通）-----------------------------
# 2026-10-17：玩家进度会推进（现在 206 已经通了），直接拿真实存档断言
# "206 未通"会随游玩漂移。这里把章末任务统一清掉、只保留 107 完成，
# 让 S2/S5 的期望稳定可复现。
c2 = FakeConn(copy.deepcopy(real))
c2.state["quests"] = dict(c2.state.get("quests") or {})
for qid in ENDS:
    c2.state["quests"].pop(str(qid), None)
c2.state["quests"]["107"] = {"id": 107, "status": 4}
ids2 = H._valid_gacha_box_ids(c2)
# 107 通 → 11 在；206 未通 → 12 不在
assert 11 in ids2, ids2
assert 12 not in ids2, ids2
assert set((31, 36, 40)).issubset(ids2), ids2
print("S2 OK（107 通/206 未通：11 在、12 不在）：", ids2)

# ---- S3 逐章推进 -------------------------------------------------------
# 与 S2 同款归一化：真实存档里章节进度会随游玩漂移（2026-10-19 档里
# 307 已通 → 13 会直接出现）。先把各章末任务清掉，只保留本段要测的 206。
c3 = FakeConn(copy.deepcopy(real))
c3.state["quests"] = dict(c3.state.get("quests") or {})
for qid in ENDS:
    c3.state["quests"].pop(str(qid), None)
c3.state["quests"]["206"] = {"id": 206, "status": 4}
ids3 = H._valid_gacha_box_ids(c3)
assert 12 in ids3 and 13 not in ids3, ids3
c3.state["quests"]["307"] = {"id": 307, "status": 4}
ids3b = H._valid_gacha_box_ids(c3)
assert 13 in ids3b and 14 not in ids3b, ids3b
print("S3 OK（206→12 出现、307→13 出现）：", ids3b)

# ---- S4 全章通 ---------------------------------------------------------
c4 = FakeConn(copy.deepcopy(real))
c4.state["quests"] = dict(c4.state.get("quests") or {})
for qid in ENDS:
    c4.state["quests"][str(qid)] = {"id": qid, "status": 4}
ids4 = H._valid_gacha_box_ids(c4)
assert all(i in ids4 for i in STORY), ids4
print("S4 OK（全章通 → 11-18 全出现）：", ids4)

# ---- S5 端到端 cmd5（用与 S2 相同的归一化状态）-------------------------
c5 = FakeConn(copy.deepcopy(c2.state))
H.h_gacha(c5, [[5], []], [[1]], [], [])
p6 = [x for x in c5.pushes
      if x[0] == R.C_GACHA and x[1] and x[1][0] and x[1][0][0] == 6]
assert p6, "应有 cmd6 应答"
sent = list(p6[-1][1][1])
assert sent[0] == 0, sent
assert sent[1:] == ids2, (sent, ids2)
print("S5 OK（cmd6 = 与过滤一致）：", sent)

# ---- S6 ③⁸⁴ gacha 行锁：cmd12 unlock 列表 ------------------------------
c6 = FakeConn(copy.deepcopy(real))
c6.state["quests"] = {
    "104": {"id": 104, "status": 4},
    "203": {"id": 203, "status": 4},
    "206": {"id": 206, "status": 4},
}
H.h_gacha(c6, [[12], []], [[1]], [], [])
p13 = [x for x in c6.pushes
       if x[0] == R.C_GACHA and x[1] and x[1][0] and x[1][0][0] == 13]
assert p13, "应有 cmd13 应答"
unlock = json.loads(p13[-1][3][0][0])["unlock"]
assert sorted(unlock) == [2005, 3102, 3103, 3106, 3107], unlock
print("S6 OK（104/203/206 完成 → unlock 行）：", unlock)

# ---- S7 未完成时不解锁 ------------------------------------------------
c7 = FakeConn(copy.deepcopy(real))
c7.state["quests"] = {}
assert H._gacha_unlock_rows(c7) == [], H._gacha_unlock_rows(c7)
print("S7 OK（无进度 → 无 unlock）")

# ---- S8 触发器求值（910104/910203）-------------------------------------
import conditions as C
assert C.eval_trigger_conds(c6, 910104) is True
assert C.eval_trigger_conds(c6, 910203) is True
print("S8 OK（conditions.eval_trigger_conds 910104/910203）")

# ---- S9 抽卡池过滤锁定角色 --------------------------------------------
c9a = FakeConn(copy.deepcopy(real))
c9a.state["quests"] = {}
assert H._gacha_locked_roles(c9a, 31) == {402, 403, 502, 503}, \
    H._gacha_locked_roles(c9a, 31)
c9b = FakeConn(copy.deepcopy(c6.state))
assert H._gacha_locked_roles(c9b, 31) == set(), \
    H._gacha_locked_roles(c9b, 31)
print("S9 OK（未完成锁定 402/403/502/503；完成后放开）")

# ---- S10 完成任务时推 UnlockGacha(11) ----------------------------------
c10 = FakeConn(copy.deepcopy(c6.state))
c10.state.pop("gacha_unlock_sig", None)
n = H.push_gacha_unlocks(c10, 104)
p11 = [x for x in c10.pushes
       if x[0] == R.C_GACHA and x[1] and x[1][0] and x[1][0][0] == 11]
assert n == 5 and p11, (n, p11)
assert all(x[2] == [[0, x[1][1][0]]] or x[2] is None for x in p11)
print("S10 OK（完成 104 → 推 cmd11 ×%d）" % len(p11))

print()
print("ALL OK — 卡池章节解锁 + gacha 行锁 通过")
