"""跳过教学：只管教学链上的任务；接取即完成并接续下一环；同步里直接写成进行中的会被收掉、不推包。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))


def legacy():
    import pytest
    try:
        from server import legacy_bridge as B
        import design as D
        import quests as Q
    except Exception as e:                                         # CI 没有旧实现的运行数据
        pytest.skip("旧实现导入失败：%r" % e)
    try:
        D.trigger(95461)                                           # 接续要读旧实现的触发器表（导出的运行数据）
    except FileNotFoundError as e:
        pytest.skip("没有旧实现的运行数据：%s" % e)
    return B, Q


# 手游触发器表里教学链接续的那几行（_aQuestId = 下一环），不读导出的设计表
TRIGGERS = {95461: 9046, 95041: 9004, 95471: 9047, 95131: 9013, 95101: 9010, 95351: 9035, 95511: 9051}


class Design:
    def table(self, name):
        assert name == "trigger"
        return {t: {"_aQuestId": q} for t, q in TRIGGERS.items()}


class Conn:
    def __init__(self, quests):
        self.state, self.pushed = {"quests": quests}, []

    def push(self, index, **kw):
        self.pushed.append(kw.get("uint32"))


def test_chain_only_and_cascades():
    B, Q = legacy()
    names = ("start", "start_tutorial_windowed", "tutorial_chain_heal", "exam_flags_apply", "persist")
    saved, fixes = {n: getattr(Q, n) for n in names}, list(B.LOGIN_FIXES)
    try:
        Q.persist = lambda conn: None
        chain = B.install_tutorial_skip(Design())
        assert {9018, 9046, 9004, 9047, 9013, 9010, 9035, 9021} <= chain
        assert not chain & {25101, 25322, 9016, 9501}                # 剧情子任务、章节标记不管
        c = Conn({"9018": {"id": 9018, "status": 4, "completed_step": 1}})
        Q.start(c, 9046)                                             # 接 9046 → 一路接续完成到 9035
        assert all(Q.done(c, q) for q in (9046, 9004, 9047, 9013, 9010, 9035))
        assert c.pushed[0][0] == [513]                               # 先推接取，客户端才认后面的完成
        c = Conn({"9018": {"id": 9018, "status": 4, "completed_step": 1},
                  "9046": {"id": 9046, "status": 3, "completed_step": 1}})   # 旧代码直接写成的进行中
        B.LOGIN_FIXES[-1](c)
        assert Q.done(c, 9010) and c.pushed == [] and not {"push", "silent"} & set(vars(c))  # 只改状态，不推包
    finally:
        for n, f in saved.items():
            setattr(Q, n, f)
        B.LOGIN_FIXES[:] = fixes
