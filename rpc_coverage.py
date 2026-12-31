"""还有哪些上行命令没有处理器。

用法（在 tools/jp_mobile 下）：python rpc_coverage.py [--all]
默认只列没有处理器的命令；--all 全部列出。命令表来自 server/proto.py（客户端枚举生成）。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from server import modules                                         # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.proto import MODULES                                   # noqa: E402

DONE, NONE = "有", "—"


def routes():
    router = Router()
    modules.register_all(router)
    return set(router.routes())


def status(handled):
    """{模块名: [(命令名, 命令号, 有没有处理器)]}，只含有上行命令的模块。"""
    out = {}
    for name, m in sorted(MODULES.items()):
        rows = []
        for cmd_name, cmd in sorted(m.up.items(), key=lambda kv: kv[1]):
            rows.append((cmd_name, cmd, DONE if (m.up_index, cmd) in handled else NONE))
        if rows:
            out[name] = rows
    return out


def main():
    show_all = "--all" in sys.argv
    table = status(routes())
    total = done = 0
    for name, rows in table.items():
        total += len(rows)
        done += sum(1 for r in rows if r[2] == DONE)
        left = rows if show_all else [r for r in rows if r[2] != DONE]
        if left:
            print("%-18s %s" % (name, "  ".join("%s=%d[%s]" % r for r in left)))
    print("\n上行命令 %d 条，有处理器的 %d 条（%d%%）" % (total, done, done * 100 // max(total, 1)))


if __name__ == "__main__":
    main()
