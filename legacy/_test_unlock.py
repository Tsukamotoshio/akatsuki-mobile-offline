# -*- coding: utf-8 -*-
"""探索地解锁系统（③⁵⁹ 2026-10-15）自测。

用户："查看探索地列表不同难度的出现条件……否则有的究极的回路如果初期就
能拿到不太行"。定案：①站点门（前置任务+分隊Lv，触发器 20301-20321 实锤）
②难度/关卡 = 逐级推进（站点内 section 升序线性链）③未解锁发 enable=false
（客户端隐藏）④星見の塔解禁（Lv999→46）⑤初回 S BC = 每（站点,难度档）一次，
数额按时代 30/60/90 / 37/75/112 / 45/90/135（sWIKI 实锤）。

覆盖：site_of/chain 反查、站点门、逐级推进、grandfather、等级门、星見の塔、
first_s_bc 数额、GetList 载荷、record_rank 的 BC 去重。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import explore_unlock as EU
import dungeon as DU
import currency as CUR
import handlers as H
import rpc_ids as R


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


def _q(*done_ids):
    return {str(q): {"id": q, "status": 4} for q in done_ids}


def _conn(quests=None, lv=30, cleared=None, ranks=None, currencies=None):
    c = FakeConn({"quests": quests or {}, "player_lv": lv})
    if cleared is not None:
        c.state["dgn_cleared"] = cleared
    if ranks is not None:
        c.state["dgn_ranks"] = ranks
    if currencies is not None:
        c.state["currencies"] = currencies
    return c


# ---- 1) site_of / chain 反查 -------------------------------------------------
assert EU.site_of(5001) == "0" and EU.site_of(5006) == "0"
assert EU.site_of(5030) == "3" and EU.site_of(5259) == "17"
assert EU.site_of(5342) == "20"
assert EU.site_of(3201) is None, "米拉宝物庫不在探索地表"
assert EU.chain_of("0") == list(range(5001, 5007))
assert EU.chain_of("17") == list(range(5259, 5280))
print("§1 OK：site_of/chain（5001->s0, 5259->s17, 3201->None）")

# ---- 2) 站点门：前置任务未完成 → 全锁；完成 → 只开第一关 --------------------
c = _conn(quests=_q(104), lv=30)
assert EU.section_enabled(c, 5001) is True
assert EU.section_enabled(c, 5002) is False, "第二关要前三关（这里=第一关）通关"
assert EU.section_enabled(c, 5007) is False, "A区画要任务106"
c2 = _conn(quests=_q(106), lv=30)
assert EU.section_enabled(c2, 5007) is True and EU.section_enabled(c2, 5008) is False
print("§2 OK：站点门（任务104->東ボース首关；任务106->A区画首关）")

# ---- 2b) 离线服前置未做但已接本站探索委托 -> 仍放行（2026-10-26 实报） ------
c2b = _conn(quests={}, lv=30)
c2b.state["quests"]["10501"] = {"id": 10501, "status": 3}
assert EU.section_enabled(c2b, 5001) is True, "10501 已接取应放行東ボース首关"
assert EU.section_enabled(c2b, 5002) is False, "逐级推进仍然生效"
c2c = _conn(quests=_q(10501), lv=30)
assert EU.section_enabled(c2c, 5001) is True, "10501 已完成也放行"
print("§2b OK：探索委托 10501 已接取/完成 -> 站点放行（修列表空）")

# ---- 3) 逐级推进：同难度内逐关 + 跨难度（中-2 通关才开上-1） -----------------
c3 = _conn(quests=_q(104), lv=30, cleared=[5001])
assert EU.section_enabled(c3, 5002) is True and EU.section_enabled(c3, 5003) is False
c3.state["dgn_cleared"] = [5001, 5002]
assert EU.section_enabled(c3, 5003) is True, "中-2 通关 -> 上-1 开"
assert EU.section_enabled(c3, 5004) is False
c3.state["dgn_cleared"] = [5001, 5002, 5003]
assert EU.section_enabled(c3, 5004) is True and EU.section_enabled(c3, 5005) is False
print("§3 OK：逐级推进（5001->5002->5003(上-1)->5004；究極未到）")

# ---- 4) grandfather：通关过的永远解锁（含站点门失效/断链） -------------------
c4 = _conn(quests={}, lv=1, cleared=[5005])
assert EU.section_enabled(c4, 5005) is True, "通关过的锁不回去"
assert EU.section_enabled(c4, 5001) is False, "没通关的仍按站点门锁着"
c4b = _conn(quests=_q(104), lv=30, cleared=[5003])
assert EU.section_enabled(c4b, 5004) is True, "链上前一关(5003)通关即开"
print("§4 OK：grandfather / 断链语义")

# ---- 5) 等级门：リッター街道 任务205 + Lv16 ---------------------------------
c5 = _conn(quests=_q(205), lv=15)
assert EU.section_enabled(c5, 5043) is False, "Lv15 < 16"
c5.state["player_lv"] = 16
assert EU.section_enabled(c5, 5043) is True
print("§5 OK：等级门（Lv15 锁 / Lv16 开）")

# ---- 6) 星見の塔解禁：任务506 + Lv46（原版 Lv999 死锁已拆） -----------------
c6 = _conn(quests=_q(506), lv=45)
assert EU.section_enabled(c6, 5259) is False
c6.state["player_lv"] = 46
assert EU.section_enabled(c6, 5259) is True and EU.section_enabled(c6, 5260) is False
import io
_p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                  "explore_unlock.json")
_d = json.load(io.open(_p, encoding="utf-8"))
assert int(_d["sites"]["17"]["min_lv"]) < 100, "Lv999 死锁必须已拆"
print("§6 OK：星見の塔（任务506 + Lv46 解锁，Lv999 已拆）")

# ---- 7) first_s_bc 数额（sWIKI 三档实锤） -----------------------------------
assert EU.first_s_bc(5001) == 30 and EU.first_s_bc(5016) == 60
assert EU.first_s_bc(5019) == 90, "早期究極=90"
assert EU.first_s_bc(5055) == 37, "マインツ（中期）中級=37"
assert EU.first_s_bc(5142) == 75 and EU.first_s_bc(5148) == 112, "巨石西=中期"
assert EU.first_s_bc(5154) == 45, "シギュン（后期）中級=45"
assert EU.first_s_bc(5259) == 45 and EU.first_s_bc(5273) == 135, \
    "星見の塔=后期 45/90/135"
assert EU.first_s_bc(3201) is None, "非探索地 -> None（调用方回落旧估价）"
print("§7 OK：初回S BC 三档（30/60/90、37/75/112、45/90/135）")

# ---- 8) GetList 载荷：启用标记 + 隐藏语义 -----------------------------------
c8 = _conn(quests=_q(104), lv=30)
H.h_dungeon(c8, [], [], [[6], [25]], [])
secs = json.loads(c8.pushes[-1][4][0][0])
en = {s["1"]: s["8"] for s in secs}
assert [s["1"] for s in secs] == list(range(5001, 5007))
assert en[5001] is True and all(en[x] is False for x in range(5002, 5007)), en
print("§8a OK：GetList(25) 東ボース -> 只 5001 enable=True")

c8b = _conn(quests=_q(106, 204), lv=30)
H.h_dungeon(c8b, [], [], [[6], [12]], [])
secs8b = json.loads(c8b.pushes[-1][4][0][0])
en8b = {s["1"]: s["8"] for s in secs8b}
assert en8b[5007] is True and en8b[5031] is True, "A/B 两区画首关各自开"
assert sum(1 for v in en8b.values() if v) == 2, sum(en8b.values())
assert len(secs8b) == 18, "锁定的 section 照发（客户端自己隐藏）"
print("§8b OK：GetList(12) -> 18 条、A/B 首关 enable=True")

c8c = _conn(quests={}, lv=30)
H.h_dungeon(c8c, [], [], [[6], [27]], [])
secs8c = json.loads(c8c.pushes[-1][4][0][0])
assert len(secs8c) == 21 and not any(s["8"] for s in secs8c), "任务506 未做 -> 全锁"
print("§8c OK：GetList(27) 星見の塔 -> 21 条全锁（任务506 未完成）")

# ---- 9) record_rank：初回 S BC 按（站点,难度档）去重 ------------------------
c9 = _conn(currencies={}, cleared=[])
base = CUR.get(c9, 1)
DU.record_rank(c9, 5001, "S")
assert CUR.get(c9, 1) == base + 30, CUR.get(c9, 1)
assert "site0:tier1" in c9.state.get("dgn_first_s", []), c9.state
DU.record_rank(c9, 5002, "S")
assert CUR.get(c9, 1) == base + 30, "同档第二个 S 不重复发"
DU.record_rank(c9, 5003, "S")          # 上級-1（档 2）-> +60
assert CUR.get(c9, 1) == base + 90, CUR.get(c9, 1)
print("§9 OK：S 发 BC（中+30）、同档去重、上級+60")

# ---- 10) unlock_report 冒烟 -------------------------------------------------
ok, lk, why = EU.unlock_report(c8, list(range(5001, 5007)))
assert (ok, lk) == (1, 5) and "東ボース" in why, (ok, lk, why)
print("§10 OK：unlock_report -> 1 开 5 锁（%s）" % why)

print()
print("ALL OK")
