"""自测：trigger 60004 的战斗动作 -> StartBattle 包内容。

用法： uv run python servers/test_trigger_battle.py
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
    import design as D
    import battle as B
    import rpc_ids as R

    c = FakeConn()
    ok = D.exec_trigger(c, 60004, fired_by="client")
    print("exec_trigger(60004) ->", ok)
    assert ok
    import time
    time.sleep(0.5)          # battle 动作走 0.2s Timer（让 ACK [1,tid] 先落），等它执行
    battle_pkts = [s for s in c.sent if s[0] == R.C_BATTLE]
    print("StartBattle 帧数:", len(battle_pkts))
    assert len(battle_pkts) == 2, "DataSegment: 先片数后内容"
    payload = battle_pkts[-1][4][0][0]
    import json
    d = json.loads(payload)
    print("battle_scene_id =", d["battle_scene_id"])
    print("deployment      =", d["deployment"])
    print("trigger_id      =", d["trigger_id"])
    print("mob_ids         =", d["mob_ids"])
    print("mob_group_id    =", d["mob_group_id"])
    print("mob_lv          =", d["mob_lv"])
    assert d["battle_scene_id"] == 301 and d["trigger_id"] == 60004
    # mob_group 119 按国服视频钉死为軍用魔獣 100099（build_trigger_mobs.ROLE_OVERRIDE）
    assert d["mob_ids"] == [100099]
    print("== 通过 ==")
    return 0


if __name__ == "__main__":
    sys.exit(main())
