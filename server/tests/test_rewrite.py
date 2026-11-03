# -*- coding: utf-8 -*-
"""rewrite.py 的测试（不依赖游戏数据）：编成在 PC 一套 / 手游多套之间的转换、选队、保存、514 应答、重推角色同步。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server import rewrite as RW      # noqa: E402
import rpc_ids as R          # noqa: E402
import titan as T            # noqa: E402


def test_rewrite():
    PC = '[["role-local-201","role-local-302",null,null],[null,null,null,null]]'

    # T1 PC 一套 → 手游 TEAM_SETS 套，第 1 套原样、其余为空；再转回来和原串一致
    mob = RW.team_to_mobile(PC)
    v = json.loads(mob)
    assert len(v) == RW.TEAM_SETS, len(v)
    assert v[0] == json.loads(PC) and all(RW.is_empty_team(t) for t in v[1:])
    assert RW.team_to_pc(mob) == PC
    print("T1 一套 ↔ 多套往返 OK")

    # T2 空串原样
    assert RW.team_to_mobile("") == "" and RW.team_to_pc("") == ""
    print("T2 空串 OK")

    # T3 已经 ≥ TEAM_SETS 套：不截断、不出错
    many = json.dumps([json.loads(PC)] * (RW.TEAM_SETS + 2))
    assert len(json.loads(RW.team_to_mobile(many))) == RW.TEAM_SETS + 2
    print("T3 套数够多时不截断 OK")

    # T4 第 2 套以后非空：取第 1 套，并给出警告
    sets = [RW.EMPTY_TEAM] * RW.TEAM_SETS
    sets = [json.loads(PC), sets[1], [["role-local-73", None, None, None], [None] * 4]] + sets[3:]
    warns = []
    assert RW.team_to_pc(json.dumps(sets), warn=warns.append) == PC
    assert warns and "[3]" in warns[0], warns          # 下标 2 = 第 3 套
    print("T4 其余套非空时警告 OK")

    # T5 选队 / 保存编成 / 514 应答
    sh = RW.Shared()
    up, down = RW.Upstream(lambda *_: None, sh), RW.Downstream(lambda *_: None, sh)
    head = T.f_varint(1, 3)


    def req(cmd, ints, texts):
        return head + T.encode_client_rpc(T.encode_rpc(R.S_ROLE, uint32=[[cmd], ints], strings=[texts]))


    def buckets(body):
        return T.rpc_buckets(T.parse_rpc(RW.split_body(body)[1][0]))


    T2ND = '[["r2",null,null,null],[null,null,null,null]]'
    sh.teams = [PC, T2ND] + [json.dumps(RW.EMPTY_TEAM)] * 6                          # 角色同步后的各套


    def pc514(text):
        return RW.encode(R.C_ROLE, [[514], []], None, None, [[text]])


    out = up.feed(RW.MSG_RPC, req(263, [2], []))                                       # 选第 2 套
    assert sh.team_no == 2 and buckets(sh.replies.pop()[1])[0] == [[519], [2]]         # 本地回 519，套号 2
    assert len(out) == 1 and buckets(out[0][1])[0] == [[258]] and buckets(out[0][1])[3] == [[T2ND]]
    assert down.feed(RW.MSG_RPC, pc514(T2ND)) == []                                    # 代理自己同步的，514 不给手游
    assert up.feed(RW.MSG_RPC, req(263, [3], [])) == [] and sh.team_no == 3            # 空套：不同步给 PC
    sh.replies.clear()
    up.feed(RW.MSG_RPC, req(263, [1], [])); sh.replies.clear()
    out = up.feed(RW.MSG_RPC, req(258, [], [PC]))                                      # 第 1 套保存：照常转给 PC
    assert len(out) == 1 and T.parse_client(out[0][1])[0] == 3 and buckets(out[0][1])[3] == [[PC]]
    assert down.feed(RW.MSG_RPC, pc514(PC)) == []                                      # 先吃掉选第 1 套时的同步应答
    up.feed(RW.MSG_RPC, req(263, [2], [])); sh.replies.clear()                         # 等应答期间换了套
    u32, _, _, strs = buckets(down.feed(RW.MSG_RPC, pc514(PC))[0][1])
    assert u32 == [[514], [1]] and strs == [[PC]], (u32, strs)                         # 套号按发 258 时的
    print("T5 选队 / 保存编成 / 514 应答 OK")

    # T6 会话中途重推角色同步：保留各套缓存，PC 那套写回当前套，team_select = 当前套号
    def role_sync(team):
        data = json.dumps({"roles_data": {}, "deployment": [1, 2, 3, 4, 5, 6, 7, 8]})
        msgs = [RW.encode(R.C_ROLE, [[513], []], None, None, [["1"]]),
                RW.encode(R.C_ROLE, [[513], []], None, None, [[data, team]])]
        out = []
        for m in msgs:
            out += down.feed(RW.MSG_RPC, m)
        return [buckets(b)[3][0] for _, b in out]


    sh = RW.Shared(); sh.replies.clear()
    up, down = RW.Upstream(lambda *_: None, sh), RW.Downstream(lambda *_: None, sh)
    role_sync(PC)                                                                      # 首次：第 1 套 = PC，其余空
    assert sh.team_no == 1 and sh.teams[0] == PC and len(sh.teams) == RW.TEAM_SETS
    sh.teams[1] = T2ND
    up.feed(RW.MSG_RPC, req(263, [2], [])); sh.replies.clear()
    down.feed(RW.MSG_RPC, pc514(T2ND))                                                 # 吞掉代理同步的应答
    strs = role_sync(T2ND)                                                             # PC 重推（存的是第 2 套）
    assert json.loads(strs[1][0])["team_select"] == 2, strs[1][0]
    assert json.loads(strs[1][1])[0] == json.loads(PC) and json.loads(strs[1][1])[1] == json.loads(T2ND)
    up.feed(RW.MSG_RPC, req(258, [], [T2ND]))
    u32, _, _, _ = buckets(down.feed(RW.MSG_RPC, pc514(T2ND))[0][1])
    assert u32 == [[514], [2]] and sh.teams[0] == PC, u32                              # 第 1 套没被覆盖
    print("T6 中途重推角色同步 OK")

    print("ALL OK")


def test_training_event_sync_keys():
    """手游训练活动同步：五个字典都要有、键名是 JsonProperty 的短名（缺了客户端字典是 null，快捷栏启动时空引用）。"""
    down = RW.Downstream(lambda *_: None, RW.Shared())
    pc = RW.encode(R.C_TRAINING_EVENT, [[17], [0]], [[5]], None, [['{"entrance": {"1001": 2}, "purchase": {}}']])
    [(_, body)] = down.feed(T.MSG_RPC, pc)
    u32, u64, s32, strs = T.rpc_buckets(T.parse_rpc(RW.split_body(body)[1][0]))
    assert u32[1] == [0, 0] and json.loads(strs[0][0]) == {
        "hidden": {}, "reward": {}, "reset": {}, "entrance": {"1001": 2}, "purchase": {}}
