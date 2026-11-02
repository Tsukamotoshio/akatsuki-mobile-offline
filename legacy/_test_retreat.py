# -*- coding: utf-8 -*-
"""③⁹⁶/wa215 战斗中「撤退」按钮（客户端 102 Retreat → 下行 204）。

客户端链路（反编译）：
  FleeState -> PlayerBattle.Retreat() 发上行 102
  -> 服务器回下行 204（BattleRpcClientCmd.Retreat）+ 226 EndTurn
  -> 226 派发 event 4 -> RPCFlee 完成 -> FleeMsg 弹出
  -> 玩家点击 -> FleeSuccessState 逃跑音效 -> Deinitialize -> 107 EndReward
  -> 服务器 push_end_reward 回 209 / 202(false)

R1 战斗中发 102 → 回 204[1,100] + 226；不立刻推 202
R2 不在战斗时忽略
R3 battle_lost / battle_retreat 标记落地，剧情战占位被清（可重试）
R4 handlers.h_battle 的 102 分支能走到 on_player_retreat
R5 StartBattle payload 的 retreat_rate 必须非 0（否则客户端锁死 Flee 按钮）
R6 下行命令号必须是 204（102 是上行号；旧实现回 102 → Unknown cmd）
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)

import battle as B  # noqa: E402


class C:
    def __init__(self, state):
        self.state = state
        self.pushes = []
        self.addr = "retreat-test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def _make():
    st = {
        "deploy": [201, 202], "team_sub": [],
        "in_battle": True,
        "battle_type": 1,
        "story_battle_trigger": 60351,
        "role_hp": [1000, 1000], "role_hp_max": [1000, 1000],
        "role_hp_base_max": [1000, 1000],
        "role_ep": {}, "cp": {},
        "pstatus": {}, "passive_status": [],
        "battle_mobs": {
            "roles": [100025], "uids": ["m1"], "group": 1, "lv": 1,
            "spds": [10.0], "hps": [500.0], "atk": 9301,
            "atk_list": [9301],
        },
    }
    return C(st)


def _find(c, cmd):
    return [p for p in c.pushes
            if p[1] and p[1][0] and int(p[1][0][0]) == int(cmd)]


def main():
    # ---- R1/R3 ----------------------------------------------------------
    c = _make()
    assert B.on_player_retreat(c) is True
    r204 = _find(c, 204)
    assert r204, c.pushes
    assert r204[0][2] == [[1, 100]], r204
    # 226 必须同批推出（event 4 = RPCFlee 完成）；202 不能提前推。
    assert _find(c, 226), c.pushes
    assert not _find(c, 202), c.pushes
    B._finish_retreat(c)
    e202 = _find(c, 202)
    assert e202, c.pushes
    payload = e202[0][3]
    assert payload and payload[0][0] == "false", payload
    # 2026-10-28 用户第 6 条：撤退标记必须随战斗结束清除（旧版从不清 →
    # 下一场再点撤退被忽略、客户端 FleeState 永久等待 = 撤退卡住）。
    assert c.state.get("battle_retreat") is None
    assert c.state.get("battle_lost") is True
    assert c.state.get("in_battle") is None
    assert "story_battle_trigger" not in c.state
    print("R1/R3 OK：撤退回 204[1,100]+226，收尾推 202(false)，占位已清")

    # ---- R2 非战斗 -------------------------------------------------------
    c2 = C({"in_battle": None})
    assert B.on_player_retreat(c2) is False
    assert not c2.pushes
    print("R2 OK：非战斗状态忽略 102")

    # ---- R4 handlers 102 分支 -------------------------------------------
    import handlers as H
    c3 = _make()
    H.h_battle(c3, [[102]], [], [], [])
    assert _find(c3, 204)
    B._finish_retreat(c3)
    assert _find(c3, 202)
    print("R4 OK：h_battle(cmd=102) 走到撤退处理")

    # ---- R5 开战 payload 的 retreat_rate 必须非 0 ------------------------
    # 客户端 HandleDiscLock：RetreatRate==0 时 Lock(EnBattleBtn.Flee)，
    # 撤退按钮根本点不动（连 102 都不发）。所以 payload 必须 100。
    c5 = _make()
    c5.state.pop("in_battle", None)
    B.run_auto_battle(c5, {
        "roles": [100025], "uids": ["m1"], "group": 1, "lv": 1,
        "spds": [10.0], "hps": [500.0], "atk": 9301,
    })
    blob = ""
    for p in c5.pushes:
        for bucket in (p[3] or []):
            for s in (bucket if isinstance(bucket, list) else [bucket]):
                blob += str(s)
    assert '"retreat_rate": 100' in blob or '"retreat_rate":100' in blob, \
        blob[:200]
    print("R5 OK：StartBattle payload retreat_rate=100（撤退按钮解锁）")

    # ---- R6 下行命令号 = 204（不是 102） --------------------------------
    c6 = _make()
    B.on_player_retreat(c6)
    assert _find(c6, 204), "下行应回 204（BattleRpcClientCmd.Retreat）"
    assert not _find(c6, 102), "102 是上行号，不能当回包"
    print("R6 OK：下行 Retreat 命令号 = 204")


if __name__ == "__main__":
    main()
    print("ALL OK（retreat）")
