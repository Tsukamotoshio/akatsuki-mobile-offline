# -*- coding: utf-8 -*-
"""rewrite.py 的测试（不依赖游戏数据）。角色同步和编成已由 modules/role.py 接管，测试在 test_role.py。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server import rewrite as RW      # noqa: E402
import rpc_ids as R          # noqa: E402
import titan as T            # noqa: E402


def test_mobile_only_sync_requests_are_answered_by_the_bridge():
    """手游独有模块的同步（旧实现不认识）由桥代答，请求不往旧实现转。"""
    sh = RW.Shared()
    up = RW.Upstream(lambda *_: None, sh)
    head = T.f_varint(1, 3)
    for (index, cmd), (c_index, kind, reply, ints, texts) in RW.STUBS.items():
        req = head + T.encode_client_rpc(T.encode_rpc(index, uint32=[[cmd], []], uint64=[[7]]))
        assert up.feed(RW.MSG_RPC, req) == []
        [(_, body)] = sh.replies
        sh.replies.clear()
        rpc = T.parse_rpc(RW.split_body(body)[1][0])
        u32, u64, s32, strs = T.rpc_buckets(rpc)
        assert rpc["index"] == c_index and RW.cmd_of(u32, s32) == reply and strs[0] == list(texts)
        assert (u64 == [[7]]) == (kind == "u")
