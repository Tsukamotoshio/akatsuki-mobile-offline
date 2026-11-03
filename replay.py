"""回放对照：把旧实现桥录下的夹具（JPM_RECORD，见 server/legacy_bridge.py）喂给新实现，逐条比较发出的消息和处理后的状态。

用法：python tools/jp_mobile/replay.py [夹具目录或文件…]（默认 _scratch/jpm/fixtures）
- 每个文件从头按顺序走，把每条记录"之后"的状态累加进会话，还原出每个请求发生时的完整状态
  （登录那条包含恢复出来的全部存档键）。
- 时间用录制时的时间戳（没有时间戳的旧夹具用现在，依赖时间的结果可能不同）。
- 只回放新实现有路由、并且一行只含一个 RPC 的请求（多个 RPC 录在一行，分不开各自的输出，跳过并计数）。
- 状态只比较新实现写了的键和旧实现这一条改了的键；空值视为相同（存档层只写有值的键），下划线开头的会话标记不比较。
"""
import copy
import glob
import json
import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from server import modules                                         # noqa: E402
from server.core.clock import FixedClock                           # noqa: E402
from server.core.context import Ctx                                # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.data import Design                                     # noqa: E402
from server.net.rpc import Rpc                                     # noqa: E402

DEFAULT_FIXTURES = os.path.join(HERE, "..", "..", "_scratch", "jpm", "fixtures")


def as_json(rpcs):
    lists = lambda bs: [list(b) for b in bs]
    return [{"index": r.index, "u32": lists(r.u32), "u64": lists(r.u64), "s32": lists(r.s32), "strs": lists(r.strs)}
            for r in rpcs]


def files(paths):
    for p in paths:
        yield from sorted(glob.glob(os.path.join(p, "*.jsonl"))) if os.path.isdir(p) else [p]


def replay(paths, design=None):
    router = Router()
    modules.register_all(router)
    design = design or Design()
    total, skipped, diffs = 0, 0, []
    for f in files(paths):
        session = {}
        with open(f, encoding="utf-8") as fh:
            for n, line in enumerate(fh, 1):
                e = json.loads(line)
                changes = e.get("state") or {}
                # 用这条记录的"之前"校正：两条请求之间旧代码定时器改的状态，会出现在下一条的"之前"里
                session = {**session, **{k: v[0] for k, v in changes.items()}}
                after = {**session, **{k: v[1] for k, v in changes.items()}}
                if isinstance(e.get("in"), list):
                    rpcs = [Rpc.make(q["index"], q["u32"], q["u64"], q["s32"], q["strs"]) for q in e["in"]]
                    if any(router.handles(r) for r in rpcs):
                        if len(rpcs) != 1:
                            skipped += 1
                        else:
                            total += 1
                            d = check(router, design, rpcs[0], e, session, after, changes)
                            if d:
                                diffs.append(("%s:%d" % (os.path.basename(f), n), e["in"][0]) + d)
                session = after
    return total, skipped, diffs


def check(router, design, rpc, e, session, after, changes):
    when = datetime.fromtimestamp(e["t"], timezone.utc) if "t" in e else datetime.now(timezone.utc)
    s = copy.deepcopy(session)
    mine = as_json(router.dispatch(Ctx(FixedClock(when), s, design=design), rpc))
    legacy = [m for out in e["out"] if isinstance(out, list) for m in out]
    keys = {k for k in s.keys() | session.keys() if s.get(k) != session.get(k)} | set(changes)
    # 空值（None、{}、[]、0）当作相同：存档层只写有值的键，落盘后没有区别
    # 下划线开头的是只在本次连接有效的会话标记（不落盘），新实现可以有自己的，不比较
    state = {k: (s.get(k), after.get(k)) for k in sorted(keys)
             if not k.startswith("_") and (s.get(k) or None) != (after.get(k) or None)}
    if mine != legacy or state:
        return mine, legacy, state
    return None


def main():
    total, skipped, diffs = replay(sys.argv[1:] or [DEFAULT_FIXTURES])
    for where, q, mine, legacy, state in diffs[:20]:
        print("不同 %s\n  请求 %s" % (where, q))
        if mine != legacy:
            print("  新 %s\n  旧 %s" % (mine, legacy))
        for k, (a, b) in state.items():
            print("  状态 %s：新 %s / 旧 %s" % (k, a, b))
    print("回放 %d 条，一致 %d 条，不同 %d 条；和别的 RPC 合在一行、跳过 %d 条"
          % (total, total - len(diffs), len(diffs), skipped))
    sys.exit(1 if diffs or not total else 0)                       # 一条都没回放到也算失败


if __name__ == "__main__":
    main()
