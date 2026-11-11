# -*- coding: utf-8 -*-
"""旧实现桥（legacy_bridge.py）的消息改写：把 PC 版旧实现的消息改成日服手游 1.1.52 能读的样子（反之亦然）。
原来在转换代理 proxy.py 里，K2e 随代理删除搬到这里；每重写完一个模块，这里对应的改写就删掉。

消息编解码用原作者的 titan.py（legacy/ 里那份，只读不改）。每个方向一个实例，
feed(消息类型, 包体) 返回要发出去的 [(消息类型, 包体)]：可以原样放行、改写、暂存（返回空）或拆成多条。
一条消息里有多个 RPC 时拆成每条一个 RPC 逐个处理（客户端、服务器都按 RPC 逐个处理，拆开不影响语义）。

已处理的差异（依据见 docs/findings/06-jp-mobile.md 和 docs/MVP开发计划.md 的 J4b 记录）：
  - 竞技场（C_ARENA）：手游 Invoke 是 (uint, uint, List<int>, List<string>)，PC 少第二个 uint，
    这个 uint 是竞技场模式（ArenaMode：0 Normal、1 Ban；登录时两种各同步一次）。PC 对一个请求可能连推
    好几条应答，所以每转发一个竞技场请求就紧跟一条带特殊 id 的心跳当"围栏"：服务器按顺序处理请求，
    围栏的心跳应答一到，前一个请求的应答就全发完了。围栏之前的竞技场应答都填这个请求的模式，围栏应答吞掉。
    784 sync_reply 手游要字符串 ≥7 个（PC 发 4 个），补空串
  - 手游独有、PC 服务器不认识的请求由桥代答（Shared.replies）：S_BACKPACK 115 EnchantTimesReq → 116；
    手游独有模块的同步见 STUBS
  - 无限之塔同步（C_ENDLESS_TOWER 4098，命令在 sint32）：手游多读 3 个字符串（队伍数据），补 {} [] []
  - 训练活动同步（C_TRAINING_EVENT 17）：手游读 intArgs[0..1]，JSON 五个字典 hidden / reward / reset / entrance / purchase；
    暂时给空数据（玩法没对接）
"""
import collections
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "legacy"))   # 和旧实现用同一份编解码
import titan as T          # noqa: E402
import rpc_ids as R        # noqa: E402

MSG_RPC = T.MSG_RPC
FENCE_BASE = 0x7E57_0000_0000_0000      # 围栏心跳的请求 id（远大于客户端自己的递增 id）
HEARTBEAT_REQ, HEARTBEAT_REPLY = 16, 17


# 手游独有模块的 RPC 哈希（上行 = 手游→服，下行 = 服→手游；PC 的 rpc_ids.py 里没有）。
# 上行来自 ServerRpc 反汇编，下行来自 ClientRpc.lookup；同一模块两者数值相近，按此配对
S_LIMITED_REWARD, C_LIMITED_REWARD = -974898706, -1001671048
S_MALL, C_MALL = -485628283, -492672749
S_PROGRESSIVE, C_PROGRESSIVE = 1400804080, 1389436262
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
    (S_PROGRESSIVE, 1): (C_PROGRESSIVE, "c", 99, [], ["{}"]),                          # Sync：Dictionary<int, ProgressiveData>
    (S_OFFLINE_REWARD, 1): (C_OFFLINE_REWARD, "i", 17, [0], [OFFLINE_REWARD_SYNC]),     # Sync
    (S_MALL, 1): (C_MALL, "s", 257, [1025], ['{"goods_dic":{}}']),                     # mall_sync：1025 = Success；JSON 字段名 goods_dic（JsonProperty 改了名）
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
        # 竞技场：[(模式, 围栏 id)]，队头是服务器正在应答的那个请求
        self.arena = collections.deque()
        self.next_fence = FENCE_BASE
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
        rpc = T.parse_rpc(raw)
        u32, u64, s32, strs = T.rpc_buckets(rpc)
        cmd = cmd_of(u32, s32)
        index = rpc["index"]
        keep = [(mtype, rpc_body(head, raw))]
        if index == R.C_SESSION and cmd == HEARTBEAT_REPLY and u64 and u64[0] and u64[0][0] >= FENCE_BASE:
            arena = self.shared.arena
            if arena and arena[0][1] == u64[0][0]:
                arena.popleft()
            return []                                   # 围栏应答不给手游
        if index == R.C_TRAINING_EVENT and cmd == 17:
            # 手游的 TrainingEventSyncData 有五个字典，JSON 名是 hidden / reward / reset / entrance / purchase
            # （json_names.py 读的；PC 只有 entrance / purchase）。缺哪个客户端那个字典就是 null：
            # 没有任务的关卡（手游 4273 关里 3784 关）判"已通关"查的是 reward，快捷栏启动时就空引用，
            # 主界面左列建不起来，指向它的教学引导走不完、遮罩一直在（2026-11-04 实机）。
            # entrance / purchase 照旧实现的数据给；reward（通关的关卡）等训练模块重写时记账，先给空的
            ints = list(u32[1]) if len(u32) > 1 else []
            ints += [0] * (2 - len(ints))
            pc = json.loads(strs[0][0]) if strs and strs[0] and strs[0][0] else {}
            strs = [[json.dumps({"hidden": {}, "reward": {}, "reset": {},
                                 "entrance": pc.get("entrance", {}), "purchase": pc.get("purchase", {})})]]
            return [(mtype, encode(index, [u32[0], ints], u64, s32, strs, head))]
        if index == R.C_ENDLESS_TOWER and cmd == 4098:
            # 手游的无限之塔同步多了队伍数据：读 strArgs[0]（JSON 对象）、[1] [2]（JSON 数组），
            # 先判类型再用；PC 一个字符串都不发 → 越界、同步卡住。补成空的
            texts = list(strs[0]) if strs else []
            for i, empty in enumerate(("{}", "[]", "[]")):
                if len(texts) <= i:
                    texts.append(empty)
                elif not texts[i]:
                    texts[i] = empty
            return [(mtype, encode(index, u32 or None, u64 or None, s32, [texts], head))]
        if index == R.C_ARENA and len(u32) == 1:
            arena = self.shared.arena
            mode = arena[0][0] if arena else 0
            if cmd == 784 and strs:
                # 手游 SyncArenaDataReply 要 sint32 和字符串都 ≥7 个，否则直接返回、同步永远不完成；
                # PC 只发 4 个字符串，后面几个手游先判空再用，补空串
                strs[0] = strs[0] + [""] * (7 - len(strs[0]))
            return [(mtype, encode(index, u32 + [[mode]], u64, s32, strs, head))]
        return keep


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
        if index == R.S_ARENA:
            mode = u32[1][0] if len(u32) > 1 and u32[1] else 0
            fence = self.shared.next_fence
            self.shared.next_fence += 1
            self.shared.arena.append((mode, fence))
            return keep + [(mtype, encode(R.S_SESSION, [[HEARTBEAT_REQ]], [[fence]], None, None, head))]
        return keep
