"""接线自测：quest102 第 1 步动态刷怪 + 击杀记账 + battle spec（不连客户端）。

用法： uv run python servers/test_wiring.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


class FakeConn:
    def __init__(self):
        self.state = {}
        self.sent = []

    def push(self, index, uint32=None, uint64=None, sint32=None, strings=None):
        self.sent.append((index, uint32, uint64, sint32, strings))


def main():
    import quests as Q2
    import dungeon as D

    c = FakeConn()
    print("== 1) 接 quest 102")
    Q2.start(c, 102)
    print("   step =", Q2.step_of(c, 102), " started =", Q2.started(c, 102))

    print("== 2) 进 36505 层：动态任务魔獣注入")
    mobs = Q2.exam_dynamic_mobs(c, "36505_00001")
    print("   '6' ->", mobs)
    assert mobs == [{"21": 101000901, "22": 100101, "23": 1},
                    {"21": 101000902, "22": 100101, "23": 1}], "应刷 2 只"
    payload = D.floor_payload(
        {"section": 51, "floor": 1, "name": "36505_00001", "battle_group": 1}, c)
    print("   floor_payload 片段:", payload[:180])
    assert "101000901" in payload and "100101" in payload

    print("== 3) 战斗 spec 查询")
    spec = D.mob_spec_for(c, 101000901)
    print("   spec =", spec)
    assert spec and spec["group"] == 100101 and spec["roles"] == [100341]

    print("== 4) 击杀第 1 只 -> 529 计数 1")
    c.sent = []
    Q2.on_kill(c, 100101, 2, uid=101000901)
    for s in c.sent:
        print("   push:", s[0], s[1], s[4])
    assert any(u and u[0] == [529] for _, u, _, _, _ in c.sent), "应推 529"
    left = Q2.exam_dynamic_mobs(c, "36505_00001")
    print("   剩余怪:", left)
    assert len(left) == 1 and left[0]["21"] == 101000902

    print("== 5) 击杀第 2 只 -> 529 计数 2 + 兜底计时器")
    c.sent = []
    Q2.on_kill(c, 100101, 2, uid=101000902)
    for s in c.sent:
        print("   push:", s[0], s[1], s[4])
    left = Q2.exam_dynamic_mobs(c, "36505_00001")
    print("   剩余怪:", left)
    assert left == []
    print("== 全部通过 ==")
    return 0


if __name__ == "__main__":
    sys.exit(main())
