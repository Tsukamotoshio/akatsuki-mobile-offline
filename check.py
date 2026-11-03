"""新服务器（server/）的代码规则检查，不查 legacy/（原作者代码，只读）。

  1. 不吞异常：禁止裸 except，禁止 except 块里只有 pass（错误边界只在 core/dispatch）。
  2. 模块之间不互相 import：server/modules/<甲>/ 或 <甲>.py 里不能 import 别的模块（跨模块走核心接口）；
     modules/__init__.py 负责汇总注册，不算。
  3. 服务不依赖模块：server/services/ 里不能 import server.modules（服务是模块共用的下层）。
路由重复不在这里查：Router 注册时已经直接报错。

用法：python tools/jp_mobile/check.py [目录]   有违规时列出并以 1 退出
"""
import ast
import os
import sys

SERVER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "server")


def imported(node, package):
    """一条 import 引用的完整模块路径（相对导入按文件所在的包还原）。"""
    if isinstance(node, ast.Import):
        return [a.name.split(".") for a in node.names]
    base = package[:len(package) - node.level + 1] if node.level else []
    base += node.module.split(".") if node.module else []
    return [base + [a.name] for a in node.names]                    # from X import Y：Y 也可能是子模块


def check_file(path, root):
    tree = ast.parse(open(path, encoding="utf-8").read(), path)
    package = ["server"] + os.path.relpath(os.path.dirname(path), root).split(os.sep)
    if package[1:2] == ["modules"] and len(package) > 2:
        own = package[2]                                            # modules/<甲>/…
    elif package[1:] == ["modules"] and not path.endswith("__init__.py"):
        own = os.path.splitext(os.path.basename(path))[0]           # 单文件模块 modules/<甲>.py
    else:
        own = None
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if node.type is None:
                yield node.lineno, "裸 except"
            elif all(isinstance(s, ast.Pass) for s in node.body):
                yield node.lineno, "except 里只有 pass（吞掉了异常）"
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for parts in imported(node, package):
                if own and parts[:2] == ["server", "modules"] and len(parts) > 2 and parts[2] != own:
                    yield node.lineno, "模块 %s 直接 import 了模块 %s" % (own, parts[2])
                if package[1:2] == ["services"] and parts[:2] == ["server", "modules"]:
                    yield node.lineno, "服务 import 了模块 %s" % ".".join(parts[2:3])


def check(root=SERVER):
    problems = []
    for d, _, files in os.walk(root):
        for f in files:
            if f.endswith(".py"):
                p = os.path.join(d, f)
                problems += ["%s:%d %s" % (os.path.relpath(p, root), n, msg) for n, msg in check_file(p, root)]
    return problems


if __name__ == "__main__":
    found = check(sys.argv[1] if len(sys.argv) > 1 else SERVER)
    print("\n".join(found) or "没有违规")
    sys.exit(1 if found else 0)
