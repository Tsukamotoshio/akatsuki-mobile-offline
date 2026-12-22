# -*- coding: utf-8 -*-
"""rewrite.py 的测试（不依赖游戏数据）。角色同步和编成已由 modules/role.py 接管，测试在 test_role.py。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server import rewrite as RW      # noqa: E402
import rpc_ids as R          # noqa: E402
import titan as T            # noqa: E402


def test_enchant_times_is_answered_by_the_bridge():
    """附魔次数（旧实现不认识）由桥代答，请求不往旧实现转。"""
    sh = RW.Shared()
    up = RW.Upstream(lambda *_: None, sh)
    assert up.feed(RW.MSG_RPC, T.f_varint(1, 3) + T.encode_client_rpc(T.encode_rpc(R.S_BACKPACK, uint32=[[115], []], uint64=[[7]]))) == []
    [(_, body)] = sh.replies
    rpc = T.parse_rpc(RW.split_body(body)[1][0])
    assert rpc["index"] == R.C_BACKPACK and T.rpc_buckets(rpc)[:2] == ([[116], [0, 0]], [[7]])
