# -*- coding: utf-8 -*-
"""③⁷⁷⑧ 聊天/社区教程（9050/9051）窗口测试。

规格（design 表 dump + 反编译 QuestTriggerCtype，2026-10-16）：
    95501/95511 = 点聊天/社区按钮时客户端上报的**接取**（atype2），
        cond = 对应任务 Startable(2)——"打开动作本身即第 1 步完成"；
    95509/95519 = 聊天室 输入/退出 按钮上报的**完成**（atype1），
        cond = CheckCompletedStep(step1)（无 pending + completed==1==Step）。
    → 接取必须直接落"窗口 1"（start_tutorial_windowed），否则卡 pending1、
    客户端条件永不满足（实机 2026-10-16："点开聊天后引导不消失"）。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D       # noqa: E402
import quests as Q       # noqa: E402

Q.persist = lambda conn: None          # 测试不落盘


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


# ① 95501 接取 → 9050 直接落"窗口 1"
c = FakeConn()
D.exec_trigger(c, 95501)
q = (c.state.get("quests") or {}).get("9050")
print("9050 after 95501:", q)
assert q and q["status"] == 3 and q["completed_step"] == 1 \
    and q["pending_step"] == 0, q
assert Q.window_of(c, 9050) == 1

# ①b 幂等：重复上报不破坏窗口
D.exec_trigger(c, 95501)
q = c.state["quests"]["9050"]
assert q["completed_step"] == 1 and q["pending_step"] == 0, q

# ② 95509 完成 → 9050 status 4（客户端 CheckCompletedStep 满足后的回传）
D.exec_trigger(c, 95509)
assert Q.status(c, 9050) == 4, c.state.get("quests")
assert Q.done(c, 9050)

# ②b 级联：9050 完成 → 自动开 9051（窗口1）。没有这一步 → 主界面左列被
#     [panel_main_quickbar] 的 98023（9051可接+9050完成）压住不还、
#     且无任何指引（实机 2026-10-16 晚"图标全部消失、进行不下去"）。
#     客户端从不发 95511（全量字节扫描）——服务器接续。
q51 = (c.state.get("quests") or {}).get("9051")
assert q51 and q51["status"] == 3 and q51["completed_step"] == 1 \
    and q51["pending_step"] == 0, q51

# ③ 9051 同款：95511 接取窗口 / 95519 完成
c2 = FakeConn()
D.exec_trigger(c2, 95511)
q = (c2.state.get("quests") or {}).get("9051")
assert q and q["status"] == 3 and q["completed_step"] == 1 \
    and q["pending_step"] == 0, q
D.exec_trigger(c2, 95519)
assert Q.done(c2, 9051)

# ④ 老档自愈：{status3, completed0, pending1} → 窗口 1（用户实机存档形状）
c3 = FakeConn({"quests": {"9050": {"id": 9050, "status": 3,
                                   "completed_step": 0,
                                   "pending_step": 1,
                                   "pending_step_data": {}}}})
fixed = Q._heal_tutorial_windows(c3)
assert fixed == [9050], fixed
q = c3.state["quests"]["9050"]
assert q["completed_step"] == 1 and q["pending_step"] == 0, q

# ④b 幂等：已窗口 / 已完成 / 未接都不动
assert Q._heal_tutorial_windows(c3) == []
c4 = FakeConn({"quests": {"9051": {"id": 9051, "status": 4,
                                   "completed_step": 1,
                                   "pending_step": 0,
                                   "pending_step_data": {}}}})
assert Q._heal_tutorial_windows(c4) == []
c5 = FakeConn({"quests": {}})
assert Q._heal_tutorial_windows(c5) == []

print("ALL OK")
