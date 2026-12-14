"""开发档全开（dev_unlock.py）：按入口触发器的「任务已完成」条件标任务，连带教学任务，最后按客户端规则复核。表是假的。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import dev_unlock as U                                               # noqa: E402

BLANK = {"_cQuestEnabled": False, "_cQuestId": 0, "_cQuestCtype": 0, "_cQuestStatus": 0, "_cQuestStep": 0,
         "_cLevelLvEnabled": False, "_cLevelLv1Type": 0, "_cLevelLv1Cmp": 0, "_cLevelLv1Val": 0,
         "_cLevelLv2Type": 0, "_cLevelLv2Cmp": 0, "_cLevelLv2Val": 0, "_cTriggerEnabled": False, "_cTriggerCtype": 0,
         "_cTrigger1Id": 0, "_cTrigger2Id": 0, "_cTrigger3Id": 0, "_aQuestEnabled": False, "_aQuestAtype": 0, "_aQuestId": 0}


def trig(tid, quest=0, status=4, lv=0, triggers=(), ctype=1, start=0):
    row = dict(BLANK, _clientTriggerable=True)
    if quest:
        row.update(_cQuestEnabled=True, _cQuestId=quest, _cQuestCtype=1, _cQuestStatus=status)
    if lv:
        row.update(_cLevelLvEnabled=True, _cLevelLv1Type=1, _cLevelLv1Cmp=1, _cLevelLv1Val=lv)
    if triggers:
        row.update(_cTriggerEnabled=True, _cTriggerCtype=ctype, **{"_cTrigger%dId" % (k + 1): t for k, t in enumerate(triggers)})
    if start:
        row.update(_aQuestEnabled=True, _aQuestAtype=U.QUEST_START, _aQuestId=start)
    return tid, row


TABLES = {
    "trigger": dict([trig(1, quest=101), trig(2, triggers=(3, 4)), trig(3, quest=102), trig(4, lv=12),
                     trig(5, triggers=(6, 7), ctype=U.ANY), trig(6, quest=103), trig(7, quest=104),
                     trig(8, triggers=(1,), ctype=U.NONE_OF), trig(9, quest=105, status=3),
                     trig(50, quest=102, start=9001), trig(51, quest=9001, start=9002), trig(52, quest=300, start=9003)]),
    "quest": {101: {"_stepCount": 3}, 102: {}, 103: {}, 104: {}, 105: {},
              9001: {"_type": U.TUTORIAL}, 9002: {"_type": U.TUTORIAL}, 9003: {"_type": U.TUTORIAL}},
}


class Design:
    def table(self, name):
        return TABLES.get(name, {})

    def row(self, name, rid):
        return self.table(name).get(rid)


def test_unlock_marks_gate_quests_and_their_tutorials():
    state = {"quests": {"102": {"id": 102, "status": 4}}, "q101": {"step": 1}, "player_lv": 5}
    done, closed = U.unlock(state, Design(), gates={1: "", 2: "", 5: "", 8: "", 9: ""})
    assert done == [101, 103, 9001, 9002]               # 有一个满足：只要 103；全不满足、进行中：不动；教学连着展开；9003 不相干
    assert state["quests"]["101"] == {"id": 101, "status": 4, "completed_step": 3, "pending_step": 0, "pending_step_data": {}}
    assert "q101" not in state
    assert closed == [2, 8, 9]                          # 等级不够、101 完成后「全不满足」不成立、要进行中
