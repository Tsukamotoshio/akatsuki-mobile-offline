"""回放对照：把旧实现桥录下的夹具（JPM_RECORD，见 server/legacy_bridge.py）喂给新实现，逐条比较发出的消息。

用法：python tools/jp_mobile/replay.py [夹具目录或文件…]（默认 _scratch/jpm/fixtures）
只回放新实现有路由的请求，并且一行只含一个 RPC 的（同一条消息里的多个 RPC 录在一行，分不开各自的输出，跳过并计数）。
会话状态用录制时"之前"的值（只有变了的键才录了，没变的键这里拿不到，依赖它们的模块要另补状态）。
现在只比较发出的消息；第一个会改状态或依赖时间的模块接进来时，再补上状态比较和录制时间戳。
"""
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
from server.net.rpc import Rpc                                     # noqa: E402

DEFAULT_FIXTURES = os.path.join(HERE, "..", "..", "_scratch", "jpm", "fixtures")


def as_json(rpcs):
    lists = lambda bs: [list(b) for b in bs]
    return [{"index": r.index, "u32": lists(r.u32), "u64": lists(r.u64), "s32": lists(r.s32), "strs": lists(r.strs)}
            for r in rpcs]


def entries(paths):
    for p in paths:
        files = sorted(glob.glob(os.path.join(p, "*.jsonl"))) if os.path.isdir(p) else [p]
        for f in files:
            with open(f, encoding="utf-8") as fh:
                for n, line in enumerate(fh, 1):
                    yield "%s:%d" % (os.path.basename(f), n), json.loads(line)


def replay(paths):
    router = Router()
    modules.register_all(router)
    total, skipped, diffs = 0, 0, []
    for where, e in entries(paths):
        if not isinstance(e.get("in"), list):
            continue
        rpcs = [Rpc.make(q["index"], q["u32"], q["u64"], q["s32"], q["strs"]) for q in e["in"]]
        if not any(router.handles(r) for r in rpcs):
            continue
        if len(rpcs) != 1:
            skipped += 1
            continue
        total += 1
        session = {k: before for k, (before, _) in e["state"].items()}
        mine = as_json(router.dispatch(Ctx(FixedClock(datetime.now(timezone.utc)), session), rpcs[0]))
        legacy = [m for out in e["out"] if isinstance(out, list) for m in out]
        if mine != legacy:
            diffs.append((where, e["in"][0], mine, legacy))
    return total, skipped, diffs


def main():
    total, skipped, diffs = replay(sys.argv[1:] or [DEFAULT_FIXTURES])
    for where, q, mine, legacy in diffs[:20]:
        print("不同 %s\n  请求 %s\n  新 %s\n  旧 %s" % (where, q, mine, legacy))
    print("回放 %d 条，一致 %d 条，不同 %d 条；和别的 RPC 合在一行、跳过 %d 条"
          % (total, total - len(diffs), len(diffs), skipped))
    sys.exit(1 if diffs or not total else 0)                       # 一条都没回放到也算失败


if __name__ == "__main__":
    main()
