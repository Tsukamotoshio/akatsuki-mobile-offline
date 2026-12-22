# -*- coding: utf-8 -*-
"""旧实现桥（legacy_bridge.py）的消息改写：把 PC 版旧实现的消息改成日服手游 1.1.52 能读的样子（反之亦然）。
原来在转换代理 proxy.py 里，K2e 随代理删除搬到这里；每重写完一个模块，这里对应的改写就删掉。

消息编解码用原作者的 titan.py（legacy/ 里那份，只读不改）。每个方向一个实例，
feed(消息类型, 包体) 返回要发出去的 [(消息类型, 包体)]：可以原样放行、改写、暂存（返回空）或拆成多条。
一条消息里有多个 RPC 时拆成每条一个 RPC 逐个处理（客户端、服务器都按 RPC 逐个处理，拆开不影响语义）。

已处理的差异（依据见 docs/findings/06-jp-mobile.md 和 docs/MVP开发计划.md 的 J4b 记录）：
  - 手游独有、PC 服务器不认识的请求由桥代答（Shared.replies）：S_BACKPACK 115 EnchantTimesReq → 116；
    手游独有模块的同步见 STUBS
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "legacy"))   # 和旧实现用同一份编解码
import titan as T          # noqa: E402
import rpc_ids as R        # noqa: E402

MSG_RPC = T.MSG_RPC


# 手游独有模块的 RPC 哈希（上行 = 手游→服，下行 = 服→手游；PC 的 rpc_ids.py 里没有）。
# 上行来自 ServerRpc 反汇编，下行来自 ClientRpc.lookup；同一模块两者数值相近，按此配对
S_LIMITED_REWARD, C_LIMITED_REWARD = -974898706, -1001671048
S_OFFLINE_REWARD, C_OFFLINE_REWARD = 2056985402, 2067043500

# 离线奖励同步：OfflineRewardSyncData，什么都没领过、没有高级奖励
OFFLINE_REWARD_SYNC = json.dumps({
    "offline_time_acc": 0, "high_time_stamp": 0, "free_reward_status": {}, "high_reward_status": {},
    "reward_period_hours": 24, "total_high_period_day": 0, "reset_remain_time": 86400})

# 手游独有请求的代答：(上行哈希, 请求命令) → (下行哈希, 格式, 应答命令, ints, strs)
#   格式 "u"：(uint 命令, ulong 请求 id, List<uint>, List<string>)，ints[0] 是错误码
#   格式 "s"：(int 命令, List<int>, List<string>)，全在 sint32 桶里、没有请求 id
#   格式 "c"：(uint 命令, List<uint>, List<string>)，没有请求 id
#   格式 "i"：(uint 命令, List<int>, List<string>)，命令在 uint32 桶、整数在 sint32 桶
STUBS = {
    (S_LIMITED_REWARD, 1): (C_LIMITED_REWARD, "u", 17, [0], ["{}"]),                  # Sync：ReceivedTime 字典
    (S_OFFLINE_REWARD, 1): (C_OFFLINE_REWARD, "i", 17, [0], [OFFLINE_REWARD_SYNC]),     # Sync
}


def cmd_of(u32, s32):
    """请求 / 应答的命令号：多数在第一个 uint32 桶，Mall 这类在第一个 sint32 桶。"""
    if u32 and u32[0]:
        return u32[0][0]
    if s32 and s32[0]:
        return s32[0][0]
    return None


def split_body(body):
    """titan 消息包体 → (RPC 以外字段的原始字节, [每个 RPC 的原始字节])。按原始字节切，不改动其他字段的编码。"""
    head, rpcs, pos = bytearray(), [], 0
    while pos < len(body):
        start = pos
        key, pos = T.read_varint(body, pos)
        field, wire = key >> 3, key & 7
        if wire == 0:
            _, pos = T.read_varint(body, pos)
        elif wire == 1:
            pos += 8
        elif wire == 5:
            pos += 4
        elif wire == 2:
            ln, pos = T.read_varint(body, pos)
            if field == 31:
                rpcs.append(body[pos:pos + ln])
            pos += ln
        else:
            raise ValueError("unsupported wire type %d" % wire)
        if field != 31:
            head += body[start:pos]
    return bytes(head), rpcs


def rpc_body(head, rpc_raw):
    return head + T.f_bytes(31, rpc_raw)


def encode(index, uint32, uint64, sint32, strings, head=b""):
    return head + T.encode_client_rpc(T.encode_rpc(index, uint32=uint32, uint64=uint64, sint32=sint32, strings=strings))


class Shared:
    """一条连接上、上下行共享的状态。"""

    def __init__(self):
        # 桥自己回给手游的消息（手游独有、PC 服务器不认识的请求），由 legacy_bridge.py 发出
        self.replies = []


class Rewriter:
    def __init__(self, log, shared):
        self.log = log
        self.shared = shared

    def feed(self, mtype, body):
        if mtype != MSG_RPC:
            return [(mtype, body)]
        head, rpcs = split_body(body)
        if not rpcs:
            return [(mtype, body)]
        out = []
        for raw in rpcs:
            out += self.one(mtype, head, raw)
        return out


class Downstream(Rewriter):
    """服 → 手游。"""

    def one(self, mtype, head, raw):
        return [(mtype, rpc_body(head, raw))]


class Upstream(Rewriter):
    """手游 → 服。"""

    def one(self, mtype, head, raw):
        rpc = T.parse_rpc(raw)
        u32, u64, s32, strs = T.rpc_buckets(rpc)
        cmd = cmd_of(u32, s32)
        index = rpc["index"]
        keep = [(mtype, rpc_body(head, raw))]
        if index == R.S_BACKPACK and cmd == 115:
            # EnchantTimesReq（手游独有的附魔次数）：PC 不认识，代答 116（intargs = [错误码 0, 次数 0]）
            rid = u64[0][0] if u64 and u64[0] else 0
            self.shared.replies.append((MSG_RPC, encode(R.C_BACKPACK, [[116], [0, 0]], [[rid]], None, [[""]])))
            self.log("代答 S_BACKPACK 115 → 116")
            return []
        stub = STUBS.get((index, cmd))
        if stub:
            c_index, kind, reply, ints, texts = stub
            if kind == "u":
                rid = u64[0][0] if u64 and u64[0] else 0
                msg = encode(c_index, [[reply], list(ints)], [[rid]], None, [list(texts)])
            elif kind == "i":
                msg = encode(c_index, [[reply]], None, [list(ints)], [list(texts)])
            elif kind == "c":
                msg = encode(c_index, [[reply], list(ints)], None, None, [list(texts)])
            else:
                msg = encode(c_index, None, None, [[reply], list(ints)], [list(texts)])
            self.shared.replies.append((MSG_RPC, msg))
            self.log("代答 %d/%d → %d/%d" % (index, cmd, c_index, reply))
            return []
        return keep
