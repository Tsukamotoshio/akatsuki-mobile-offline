# -*- coding: utf-8 -*-
"""③⁷⁷⑧ 改名/自己紹介回包测试：S_GENERAL 275 → C_GENERAL 529 (+512)。

规格（反编译 UICardProfile.cb_changeName，L205378；PlayerGeneral
.HandleSyncCmd，L330383）：
    成功 = intargs=[1] + strargs=["", 新名]；
    成功时客户端 initProfile(新名) 并自报 SendTriggerCmd(95092)
    （= quest 9009 完成信号：お知らせ/聊天/社区页解锁链）。
失败 = num!=1 → 客户端弹 148-num/2 号文案；本实现空/超长回 num=0。
    服务端还要**补推一包 Sync(512)**——Name/ChangeNameCnt/Context 只在
    Sync 里更新（实机"改名没生效、切页重置、フレンド検索显示 player"）。
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import handlers as H
import quests as Q

Q.persist = lambda conn: None          # 测试不落盘


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _find(pushes, spec):
    return [p for p in pushes if p[1] == spec]


# ① 正常改名 → 529 [1] ["", 名字]，随后补推 512 Sync
c = FakeConn()
H.h_general(c, [[275], []], [], [], [["エステル"]])
p529 = _find(c.pushes, [[529], [1]])
print("pushes:", [(p[1], p[3]) for p in c.pushes])
assert p529 and p529[0][3] == [["", "エステル"]], p529
assert c.state["player_name"] == "エステル"
assert c.state["change_name_cnt"] == 1
# ①b 补推 Sync（512）带新名 + cnt —— "改名没生效/切页重置"修复关键
mod, u32, s32, strings = c.pushes[-1]
data = json.loads(strings[0][0])
assert u32 == [[512], []], u32
assert data["name"] == "エステル" and data["change_name_cnt"] == 1, data

# ② 随后 256 Sync 带新名 + cnt（客户端 Name/ChangeNameCnt 读取处）
H.h_general(c, [[256], []], [], [], [])
mod, u32, s32, strings = c.pushes[-1]
data = json.loads(strings[0][0])
print("sync name:", data["name"], "cnt:", data["change_name_cnt"])
assert u32 == [[512], []], u32
assert data["name"] == "エステル"
assert data["change_name_cnt"] == 1

# ③ 空名/纯空白 → num=0（失败，状态不动；也不补推 512）
c2 = FakeConn()
H.h_general(c2, [[275], []], [], [], [["   "]])
assert c2.pushes[-1][1] == [[529], [0]], c2.pushes
assert "player_name" not in c2.state

# ④ 无 str 桶（脏包）→ 同失败
c2b = FakeConn()
H.h_general(c2b, [[275], []], [], [], [])
assert c2b.pushes[-1][1] == [[529], [0]]

# ⑤ 超长（>100 字）→ num=0
c2c = FakeConn()
H.h_general(c2c, [[275], []], [], [], [["あ" * 101]])
assert c2c.pushes[-1][1] == [[529], [0]]

# ⑥ 二次改名：cnt 递增、名字替换（客户端 2000102 虽有"不能再改"提示，
#    离线服不拦——保持可用）
c3 = FakeConn()
H.h_general(c3, [[275], []], [], [], [["クロエ"]])
H.h_general(c3, [[275], []], [], [], [["ナハト"]])
assert c3.state["change_name_cnt"] == 2
assert c3.state["player_name"] == "ナハト"

# ⑦ 改名成功链路的下半段：客户端自报 95092 → 完成 quest 9009
#    （exec_trigger 端到端：atype1 → Q.complete）
import design as D
c4 = FakeConn({"quests": {"9009": {"id": 9009, "status": 3,
                                   "completed_step": 0,
                                   "pending_step": 0,
                                   "pending_step_data": {}}}})
D.exec_trigger(c4, 95092, fired_by="client")
assert Q.status(c4, 9009) == 4, c4.state.get("quests")
print("95092 → quest 9009 完成 ✓")

# ⑧ 自己紹介 274：存 context + 补推 Sync（无专属回包）
c5 = FakeConn({"player_name": "エステル", "change_name_cnt": 1})
H.h_general(c5, [[274], []], [], [], [["よろしくおねがいしますー"]])
assert c5.state["player_context"] == "よろしくおねがいしますー"
mod, u32, s32, strings = c5.pushes[-1]
assert u32 == [[512], []], u32
data = json.loads(strings[0][0])
assert data["context"] == "よろしくおねがいしますー", data
assert data["name"] == "エステル"
print("274 → context 存盘 + Sync 补推 ✓")

# ⑨ 空 context 也允许（清除自己紹介）
c6 = FakeConn()
H.h_general(c6, [[274], []], [], [], [[""]])
assert c6.state["player_context"] == ""
assert c6.pushes[-1][1] == [[512], []]

print("ALL OK")
