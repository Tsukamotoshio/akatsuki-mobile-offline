# -*- coding: utf-8 -*-
"""导力器"装备核心回路一直 loading"修复自测（2026-10-11 晚）。

根因：客户端 272 的 528 处理用 GetQuartzByBackpackSlotId(ClientBackpackType
.Quartz=8, 背包槽) 反查 `_eqQuartzList`——只收 CbpType==8 的条目；而服务器
把石英推在 bp=2 → 反查 null → 静默 return → 事件 4 永不发 → 无限 loading。
修复：石英（class 6/7/15）记 bp=8（查询源）+ 未装备时叠加类型 2 展示镜像；
272 成功后撤掉镜像（装备中），273 恢复。

本测覆盖：
  1. migrate_bags：老档石英 bp 2 → 8
  2. sync_json：石英出现于类型 8 + 类型 2 两处
  3. 272：回 528 + 记 master_iid + 撤类型 2 镜像（Id=0 删除）
  4. sync_json（装备中）：只剩类型 8
  5. 273：回 529 + 恢复类型 2 镜像
"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import handlers as H
import items as IT
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


BASE = {
    "items": {
        "308001": {"a": 1, "slot": 20, "bp": 2},     # 妨害（普通石英，老档错在 bp2）
        "91001": {"a": 1, "slot": 21, "bp": 2},      # フォース（大师石英）
        "131": {"a": 5, "slot": 4, "bp": 2},         # セプチウム（素材，不动）
        "75153": {"a": 2, "slot": 15, "bp": 6},      # 未鉴定袋（不动）
    },
    "item_slot_next": 30,
}

# ---- 1) 迁移 ---------------------------------------------------------------
# 深夜10 版迁移：① 石英 bp→8 + loc 默认 3（缺省补）② 旧随身(bp2)非石英 → 倉庫类
c = FakeConn(copy.deepcopy(BASE))
n = IT.migrate_bags(c)
# 308001：bp2→8 + loc 补 +1 = 2 处；91001 同 = 2 处；131 bp2→5 = 1 处 → 共 5
assert n == 5, ("应迁移 5 处（2×石英bp+loc、1×素材搬倉庫）", n)
assert c.state["items"]["308001"]["bp"] == 8, c.state["items"]["308001"]
assert c.state["items"]["308001"]["loc"] == 3
assert c.state["items"]["91001"]["bp"] == 8
assert c.state["items"]["131"]["bp"] == 5      # 素材 → StorageMaterial
assert c.state["items"]["75153"]["bp"] == 6    # 未鉴定袋不动
print("§1 迁移 OK：石英 bp 2->8 + loc=3；素材搬倉庫(5)；未鉴定袋不动")

# ---- 2) sync_json 双类型 ---------------------------------------------------
data = json.loads(IT.sync_json(c))
bt = data["backpack_type"]
assert "8" in bt and "20" in bt["8"]["sid"], ("类型 8 应有 308001", bt.get("8"))
assert bt["8"]["sid"]["20"]["iid"] == 308001
assert "3" in bt and "20" in bt["3"]["sid"], ("类型 3 镜像应有 308001", bt.get("3"))
assert bt["3"]["sid"]["20"]["iid"] == 308001
assert "21" in bt["8"]["sid"] and "21" in bt["3"]["sid"], "大师石英同样双类型"
assert "4" in bt["5"]["sid"] and "4" not in bt.get("8", {}).get("sid", {}), \
    "素材只在类型 5（倉庫·素材）"
assert "15" in bt["6"]["sid"] and "15" not in bt.get("3", {}).get("sid", {}), \
    "未鉴定袋只在类型 6"
print("§2 sync_json OK：石英在类型 8+3 双出现；素材/袋单类型")

# ---- 3) 272 插入（после实机同款：slot=0, bp=1, 背包槽 20） -----------------
c.pushes.clear()
H.h_orbment(c, [[272], [0, 1, 20]], [], [], [["role-local-62105"]])
p528 = [u32 for _, u32, _, _ in c.pushes if u32 and u32[0] and u32[0][0] == 528]
assert p528 and p528[-1][1] == [0, 20], ("应回 528 [0, 20]", p528)
m = c.state["orbments"]["role-local-62105"]
assert m.get("master_iid") == 308001 and m.get("master_sid") == 20, m
# 类型 2 镜像删除（145 里 backpack_type.2.sid.20.iid==0）
p145 = [s for _, _, _, strs in c.pushes if strs for row in strs for s in row
        if isinstance(s, str) and 'backpack_type' in s]
assert p145, "应推 145 撤镜像"
pay = json.loads(p145[-1])
assert pay["backpack_type"]["3"]["sid"]["20"]["iid"] == 0, pay
assert "8" not in pay["backpack_type"], "镜像删除只动类型 3（所在处）"
print("§3 272 OK：528 [0,20] + master_iid 记录 + 撤类型 3 镜像")

# ---- 4) 装备中 sync：只剩类型 8 -------------------------------------------
data = json.loads(IT.sync_json(c))
bt = data["backpack_type"]
assert "20" in bt.get("8", {}).get("sid", {})
assert "20" not in bt.get("3", {}).get("sid", {}), ("装备中不应有镜像", bt.get("3"))
print("§4 装备中 sync OK：308001 只剩类型 8（面板不再重影）")

# ---- 5) 273 拔下：恢复镜像 -------------------------------------------------
c.pushes.clear()
H.h_orbment(c, [[273], [0]], [], [], [["role-local-62105"]])
p529 = [u32 for _, u32, _, _ in c.pushes if u32 and u32[0] and u32[0][0] == 529]
assert p529 and p529[-1][1] == [0], ("应回 529 [0]", p529)
m = c.state["orbments"]["role-local-62105"]
assert not m.get("master_iid") and not m.get("master_sid"), m
p145b = [s for _, _, _, strs in c.pushes if strs for row in strs for s in row
         if isinstance(s, str) and 'backpack_type' in s]
pay = json.loads(p145b[-1])
assert pay["backpack_type"]["3"]["sid"]["20"]["iid"] == 308001, pay
print("§5 273 OK：529 [0] + 恢复类型 3 镜像")

# ---- 6) 迁移不再合并石英实例（ed49567034 幽灵槽回归） ----------------------
c6 = FakeConn({
    "items": {
        "300001": {"a": 9, "slot": 103, "bp": 8, "loc": 3},
        "300001@45": {"a": 1, "slot": 45, "bp": 8, "loc": 3},
    },
    "item_slot_next": 200,
})
IT.migrate_bags(c6)
assert "300001@45" in c6.state["items"], c6.state["items"]
assert int(c6.state["items"]["300001@45"]["slot"]) == 45
assert IT.count(c6, 300001) == 10, IT.count(c6, 300001)
print("§6 迁移 OK：石英 @45 实例保留，不并回首条")

# ---- 7) 幽灵槽 272/274：回错误前推 145 删除，客户端立即清掉 -----------------
c6.pushes.clear()
H.h_orbment(c6, [[272], [6, 2, 46]], [], [], [["role-local-4605#183"]])
errs = [(u32, _s) for _m, u32, _s, _strs in c6.pushes
        if u32 and u32[0] and u32[0][0] == 65535]
assert errs and errs[-1][0][1] == [1], c6.pushes
p145 = [json.loads(s) for _m, _u, _s, strs in c6.pushes if strs
        for row in strs for s in row
        if isinstance(s, str) and "backpack_type" in s]
assert p145 and p145[-1]["backpack_type"]["8"]["sid"]["46"]["iid"] == 0, p145
print("§7a 272 幽灵槽 OK：65535[1] + 145 删除槽 46")

c6.pushes.clear()
H.h_orbment(c6, [[274], [0, 2, 46]], [], [], [["role-local-4605#183"]])
errs = [(u32, _s) for _m, u32, _s, _strs in c6.pushes
        if u32 and u32[0] and u32[0][0] == 65535]
assert errs and errs[-1][0][1] == [3], c6.pushes
p145 = [json.loads(s) for _m, _u, _s, strs in c6.pushes if strs
        for row in strs for s in row
        if isinstance(s, str) and "backpack_type" in s]
assert p145 and p145[-1]["backpack_type"]["8"]["sid"]["46"]["iid"] == 0, p145
print("§7b 274 幽灵槽 OK：65535[3] + 145 删除槽 46")

print()
print("ALL OK")
