# -*- coding: utf-8 -*-
"""旧实现桥（legacy_bridge.py）的消息改写：把 PC 版旧实现的消息改成日服手游 1.1.52 能读的样子（反之亦然）。
原来在转换代理 proxy.py 里，K2e 随代理删除搬到这里；每重写完一个模块，这里对应的改写就删掉。

消息编解码用原作者的 titan.py（legacy/ 里那份，只读不改）。每个方向一个实例，
feed(消息类型, 包体) 返回要发出去的 [(消息类型, 包体)]：可以原样放行、改写、暂存（返回空）或拆成多条。
一条消息里有多个 RPC 时拆成每条一个 RPC 逐个处理（客户端、服务器都按 RPC 逐个处理，拆开不影响语义）。

已处理的差异（依据见 docs/findings/06-jp-mobile.md 和 docs/MVP开发计划.md 的 J4b 记录）：
  - 角色同步（C_ROLE 513，DataSegment 分片）：RoleSyncData.deployment PC 是一套编成槽位表
    List<int>，手游是多套 List<List<int>>（补到 TEAM_SETS 套，其余用同一站位），另有 team_select（当前第几套，从 1 开始）
  - 队伍顺序 JSON：PC 是一套 [[前排×4],[后排×4]]，手游是多套 [[[前排],[后排]], …]。
    PC 只存一套，桥让它始终存"当前选中的那套"（战斗按它开），各套缓存在 Shared.teams（只在本次连接有效）。
    角色同步（513 最后一片的第二个字符串）：首次补到 TEAM_SETS 套（第 1 套是 PC 的，其余为空）；
    会话中途重推时保留缓存，只把 PC 那套写回当前套，team_select 给当前套号。
  - 编成套号从 1 开始数（手游 HandleServerEditTeam / HandleServerSelectTeam 都是 intargs[0] - 1）。
    上行 SelectTeam（S_ROLE 263，参数 = 套号）：PC 的 263 是别的命令，桥记下套号、本地回 519；
    这套非空就替手游发一条 258 同步给 PC，PC 的 514 应答吞掉。
    上行 EditTeam（S_ROLE 258）发的是当前那一套（单套 JSON，不带套号）：照转给 PC 保存。
    下行 514 EditTeam 应答：保持单套，intargs = [发出那条 258 时的套号]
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
CHUNK = 60000              # 重新分片的大小（字节，按 UTF-8 切，不切断字符）
FENCE_BASE = 0x7E57_0000_0000_0000      # 围栏心跳的请求 id（远大于客户端自己的递增 id）
HEARTBEAT_REQ, HEARTBEAT_REPLY = 16, 17
DEBUG = bool(os.environ.get("JPM_DEBUG"))      # 设 JPM_DEBUG=1 打印角色模块的下行消息
TEAM_SETS = 8              # 手游编成套数上限（PlayerRole.GetTeamSlotCount：基础 3，条件解锁最多 8）
EMPTY_TEAM = [[None] * 4, [None] * 4]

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


def team_to_mobile(text):
    """PC 一套队伍 [[…],[…]] → 手游多套 [[[…],[…]], …]，补到 TEAM_SETS 套（其余为空队伍）。
    界面会按可用套数逐个取（GetTeam），只给一套会越界。空串原样返回。"""
    if not text:
        return text
    v = json.loads(text)
    if isinstance(v, list) and v and isinstance(v[0], list) and (not v[0] or not isinstance(v[0][0], list)):
        v = [v]
    v = v + [EMPTY_TEAM] * (TEAM_SETS - len(v))
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def same_team(a, b):
    """两个单套 JSON 是否同一个编成（不看空白、格式）。"""
    try:
        return json.loads(a) == json.loads(b)
    except ValueError:
        return False


def is_empty_team(team):
    return all(not uid for row in (team or []) for uid in (row or []))


def team_to_pc(text, warn=None):
    """手游多套 → PC 一套（取第一套）。第 2 套以后非空时调用 warn（PC 只存一套，那些会丢）。"""
    if not text:
        return text
    v = json.loads(text)
    if isinstance(v, list) and v and isinstance(v[0], list) and v[0] and isinstance(v[0][0], list):
        lost = [i + 1 for i, t in enumerate(v[1:], 1) if not is_empty_team(t)]
        if lost and warn:
            warn("编成第 %s 套不是空的，PC 服务器只存第 1 套，这些会丢" % lost)
        v = v[0]
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def utf8_chunks(s, size=CHUNK):
    b = s.encode("utf-8")
    out, i = [], 0
    while i < len(b):
        j = min(i + size, len(b))
        while j < len(b) and (b[j] & 0xC0) == 0x80:
            j -= 1
        out.append(b[i:j].decode("utf-8"))
        i = j
    return out or [""]


class Shared:
    """一条连接上、上下行共享的状态。"""

    def __init__(self, load=None, save=None):
        # 编成各套存进存档（3a-1，2026-11-10）：load() 取 {"select", "pc", "sets"}，save(同样的字典) 写回并落盘。
        # 不给就和原来一样只在本次连接有效（测试用）
        self.load = load or (lambda: None)
        self.save = save or (lambda data: None)
        # 竞技场：[(模式, 围栏 id)]，队头是服务器正在应答的那个请求
        self.arena = collections.deque()
        self.next_fence = FENCE_BASE
        # 桥自己回给手游的消息（手游独有、PC 服务器不认识的请求），由 legacy_bridge.py 发出
        self.replies = []
        self.team_no = 1           # 手游当前选中的编成套号（从 1 开始）
        # PC 实际存着的是第几套：选空套、PC 拒绝保存（遠征中的船员等）时它和 team_no 不同。
        # 角色同步里 PC 那套只能写回这个位置，写到 team_no 会把选中的那套覆盖掉
        self.pc_no = 1
        # 手游各套编成（单套 JSON，下标 = 套号 - 1），角色同步时填、保存时更新。
        # PC 只存一套，桥让它始终存"当前选中的那套"，战斗按它开
        self.teams = []
        # 发给 PC 的 258 依次对应的 (套号, 是否桥自己发的, 发出的单套 JSON)；PC 的 514 按顺序取
        self.team_saves = collections.deque()

    def persist(self):
        self.save({"select": self.team_no, "pc": self.pc_no, "sets": list(self.teams)})

    def restore(self):
        """读回存档里的各套；形状不对（不是本程序写的、套数变了）就当没有。"""
        saved = self.load()
        sets = saved.get("sets") if isinstance(saved, dict) else None
        if not (isinstance(sets, list) and len(sets) == TEAM_SETS and all(isinstance(t, str) for t in sets)):
            return
        no = lambda k: min(max(saved[k], 1), TEAM_SETS) if isinstance(saved.get(k), int) else 1
        self.teams, self.team_no = list(sets), no("select")
        self.pc_no = no("pc") if "pc" in saved else self.team_no     # 没有 pc 的早期存档：当时 PC 存的就是选中那套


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

    def __init__(self, log, shared):
        super().__init__(log, shared)
        self.role_left = None      # 角色同步还差几片
        self.role_parts = []
        self.role_team = ""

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
        if index == R.C_ROLE and DEBUG:
            self.log("DEBUG C_ROLE cmd=%s u32=%s strs=%s" % (cmd, u32, [x[:80] for x in (strs[0] if strs else [])]))
        if index == R.C_ROLE and cmd == 513:
            return self.role_sync(head, strs)
        if index == R.C_ROLE and cmd == 514:
            # 手游：_team[intargs[0] - 1].SyncTeamOrder(strargs[0])，strargs[0] 是单套。
            # 套号取发出那条 258 时的，不取现在的（等应答期间可能又换了套）
            saves = self.shared.team_saves
            sh = self.shared
            no, silent, sent = saves.popleft() if saves else (sh.team_no, False, None)
            got = strs[0][0] if strs and strs[0] and strs[0][0] else ""
            if got and sent and same_team(got, sent):
                sh.pc_no = no                           # PC 收下了：它现在存的是这一套（拒绝时回的是原来那套）
            if silent:
                sh.persist()
                return []                               # 换套时桥替手游同步给 PC 的，手游没在等
            if got and 0 < no <= len(sh.teams):
                sh.teams[no - 1] = got                  # 手游按 514 显示这一套，以 PC 回的为准（拒绝时是原来那套）
            sh.persist()
            return [(mtype, encode(index, [[514], [no]], u64, s32, strs, head))]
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

    def role_sync(self, head, strs):
        first = strs[0] if strs else []
        if self.role_left is None:                 # 第一包：片数
            self.role_left = int(first[0])
            self.role_parts, self.role_team = [], ""
            return []
        self.role_parts.append(first[0] if first else "")
        if len(first) > 1 and first[1]:
            fmt = os.environ.get("JPM_TEAMFMT") if DEBUG else None     # 调试对照：single = 原样发 PC 的单套
            if fmt == "single":
                self.role_team = first[1]
            else:
                sh = self.shared
                sets = [json.dumps(t, ensure_ascii=False, separators=(",", ":"))
                        for t in json.loads(team_to_mobile(first[1]))]
                if not sh.teams:
                    sh.restore()                        # 首次同步：读回存档里的各套
                if sh.teams:
                    # PC 存的那套写回它所在的位置（pc_no）；会话中途重推（抽卡、战斗结算等）也一样，其余几套不动
                    sh.teams[sh.pc_no - 1] = sets[0]
                else:
                    sh.teams, sh.team_no, sh.pc_no = sets, 1, 1
                sh.persist()
                self.role_team = "[" + ",".join(sh.teams) + "]"
        self.role_left -= 1
        if self.role_left > 0:
            return []
        self.role_left = None
        data = json.loads("".join(self.role_parts))
        dep = data.get("deployment")
        if isinstance(dep, list) and (not dep or not isinstance(dep[0], list)):
            dep = [dep]
        if isinstance(dep, list) and dep:
            data["deployment"] = dep + [list(dep[0])] * (TEAM_SETS - len(dep))   # 其余几套用同一站位
        # RoleSyncData.teamSelect（JSON 名 team_select）从 1 开始：手游做 TeamSelect = team_select - 1，
        # 给 0 会变成 -1，主菜单 GetTeam(-1) 越界。首次同步是 1（PC 存的那套放在第 1 套）
        data["team_select"] = self.shared.team_no
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        chunks = utf8_chunks(payload)
        if DEBUG:
            self.log("队伍顺序（%d 字节）：%s" % (len(self.role_team), self.role_team[:120]))
        self.log("改写角色同步：%d 个角色，deployment → %d 套，%d 片"
                 % (len(data.get("roles_data") or {}), len(data["deployment"]), len(chunks)))
        out = [(MSG_RPC, encode(R.C_ROLE, [[513], []], None, None, [[str(len(chunks))]], head))]
        for i, c in enumerate(chunks):
            last = i == len(chunks) - 1
            out.append((MSG_RPC, encode(R.C_ROLE, [[513], []], None, None, [[c, self.role_team if last else ""]], head)))
        if DEBUG and os.environ.get("JPM_PROBE514") and self.role_team:
            # 调试探测：同步后立刻发一条 514（第 1 套），看手游的 _team 这时有没有建好
            first = json.dumps(json.loads(self.role_team)[0], separators=(",", ":"))
            out.append((MSG_RPC, encode(R.C_ROLE, [[514], [1]], None, None, [[first]], head)))
            self.log("DEBUG 同步后补发 514 探测")
        return out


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
        if index == R.S_ROLE and cmd == 263:
            # SelectTeam：参数 = 套号（从 1 开始）。PC 的 263 不是选队，本地回 519
            sh = self.shared
            no = u32[1][0] if len(u32) > 1 and u32[1] else 1
            no = min(max(no, 1), TEAM_SETS)
            sh.team_no = no
            sh.persist()
            sh.replies.append((MSG_RPC, encode(R.C_ROLE, [[519], [no]], None, None, [[""]])))
            self.log("选编成第 %d 套（代答 519）" % no)
            team = sh.teams[no - 1] if 0 < no <= len(sh.teams) else ""
            if not team or is_empty_team(json.loads(team)):
                return []                               # 空套不同步，PC 留着原来那套
            # 把这套同步给 PC，战斗按它开；PC 的 514 应答不转给手游
            sh.team_saves.append((no, True, team))
            return [(mtype, encode(R.S_ROLE, [[258]], None, None, [[team]], head))]
        if index == R.S_ROLE and cmd == 258 and strs and strs[0]:
            # 手游只发当前那一套（单套）；PC 也只存一套，所以哪套都照转，重登后各套只剩最后选的那套
            team = team_to_pc(strs[0][0], warn=self.log)
            no = self.shared.team_no
            if 0 < no <= len(self.shared.teams):
                self.shared.teams[no - 1] = team
            self.shared.team_saves.append((no, False, team))
            strs[0][0] = team
            return [(mtype, encode(index, u32, u64, s32, strs, head))]
        return keep
