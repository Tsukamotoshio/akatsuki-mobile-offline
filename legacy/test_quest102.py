"""quest102 剧情状态机的离线自测（不需要客户端）。

    uv run python test_quest102.py
"""
import sys

sys.path.insert(0, ".")
import quest102 as Q2


class FakeConn:
    def __init__(self):
        self.state = {}
        self.pushes = []

    def push(self, ch, **kw):
        self.pushes.append((ch, kw))

    def take(self):
        out = self.pushes
        self.pushes = []
        return out


def show(tag, pushes):
    print("[%s]" % tag)
    for ch, kw in pushes:
        u = kw.get("uint32")
        print("   ch=%s uint32=%s" % (ch, u))


def main():
    conn = FakeConn()

    Q2.ensure_started(conn)
    show("受领任务", conn.take())
    assert Q2.started(conn)
    assert Q2.step(conn) == 0

    Q2.enter_exam(conn)
    show("进副本(trigger 50012)", conn.take())

    Q2.on_dungeon_enter(conn)
    show("进门开第1步", conn.take())
    assert Q2.step(conn) == 1

    Q2.on_kill(conn, 3661, 0)
    show("杀1只（不够）", conn.take())
    assert Q2.step(conn) == 1

    Q2.on_kill(conn, 3661, 0)
    show("杀2只（-> 步骤2 + AVG 20142）", conn.take())
    assert Q2.step(conn) == 2

    Q2.on_kill(conn, 3662, 0)
    Q2.on_kill(conn, 3663, 0)
    show("步骤2 杀2只（-> 步骤3）", conn.take())
    assert Q2.step(conn) == 3

    Q2.on_kill(conn, 3661, 0)
    show("步骤3 杀1只（-> 步骤4）", conn.take())
    assert Q2.step(conn) == 4

    Q2.on_plate(conn, 5004, floor="36505_00004")
    show("踩绿板救出（-> 步骤5）", conn.take())
    assert Q2.step(conn) == 5

    Q2.on_kill(conn, 3661, 0)
    show("步骤5 杀杂怪（不算数）", conn.take())
    assert Q2.step(conn) == 5

    Q2.on_kill(conn, 3664, 2)
    show("打倒猟兵 Boss（-> 步骤6 + AVG 10126）", conn.take())
    assert Q2.step(conn) == 6

    ok = Q2.on_guild_report(conn)
    show("回协会报告（完成 530+514）", conn.take())
    assert ok and Q2.step(conn) == 7

    # 再点一次报告（重复点不应崩）
    Q2.on_guild_report(conn)
    show("重复报告", conn.take())

    print("ALL OK")


if __name__ == "__main__":
    main()
