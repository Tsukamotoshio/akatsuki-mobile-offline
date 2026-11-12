"""每个 RPC 模块的每条上行命令现在由谁处理：新模块、桥的代答、旧实现，还是没人管。

用法（在 tools/jp_mobile 下）：python rpc_coverage.py [--all]
默认只列还没由新模块处理的命令；--all 全部列出。命令表来自 server/proto.py（客户端枚举生成）。
"旧"只精确到模块：旧实现按模块分发（legacy/handlers.py 的 HANDLERS），模块里具体哪条命令有分支这里看不出来。
旧实现导入不了时（没有它的数据文件）这一列留空。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from server import modules                                         # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.proto import MODULES                                   # noqa: E402

NEW, STUB, LEGACY, NONE = "新", "代答", "旧", "—"


def new_routes():
    router = Router()
    modules.register_all(router)
    return set(router.routes())


def stub_routes():
    from server import rewrite
    return set(rewrite.STUBS) | {(rewrite.R.S_BACKPACK, 115)}


def legacy_modules():
    try:
        import handlers                                           # 旧实现（rewrite 已经把 legacy/ 加进 sys.path）
    except Exception:
        return set()
    return set(handlers.HANDLERS)


def status(new, stubs, legacy):
    """{模块名: [(命令名, 命令号, 谁处理)]}，只含有上行命令的模块。"""
    out = {}
    for name, m in sorted(MODULES.items()):
        rows = []
        for cmd_name, cmd in sorted(m.up.items(), key=lambda kv: kv[1]):
            key = (m.up_index, cmd)
            who = NEW if key in new else STUB if key in stubs else LEGACY if m.up_index in legacy else NONE
            rows.append((cmd_name, cmd, who))
        if rows:
            out[name] = rows
    return out


def main():
    show_all = "--all" in sys.argv
    table = status(new_routes(), stub_routes(), legacy_modules())
    total = done = 0
    for name, rows in table.items():
        total += len(rows)
        done += sum(1 for r in rows if r[2] == NEW)
        left = rows if show_all else [r for r in rows if r[2] != NEW]
        if left:
            print("%-18s %s" % (name, "  ".join("%s=%d[%s]" % r for r in left)))
    print("\n上行命令 %d 条，新模块处理 %d 条（%d%%）" % (total, done, done * 100 // max(total, 1)))


if __name__ == "__main__":
    main()
