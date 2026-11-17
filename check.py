"""新服务器（server/）的代码规则检查，不查 legacy/（原作者代码，只读）。

  1. 不吞异常：禁止裸 except，禁止 except 块里只有 pass（错误边界只在 core/dispatch）。
  2. 模块之间不互相 import：server/modules/<甲>/ 或 <甲>.py 里不能 import 别的模块（跨模块走核心接口）；
     modules/__init__.py 负责汇总注册，不算。
  3. 服务不依赖模块：server/services/ 里不能 import server.modules（服务是模块共用的下层）。
  4. 测试里没有空断言：assert 里不能有 `or True`、恒真的条件表达式、`assert True` 这类怎么都成立的写法（审查反复抓到过）。
  5. 引用的名字要存在：`from ..services import energy as EN` 这种把 server 里的模块绑成别名后，`EN.xxx` 读的 xxx
     必须是那个文件顶层定义或导入的名字（规则搬家后桥还在用旧位置的名字，运行到那里才抛 AttributeError——审查抓到过）。
     只查 server 里能找到文件的模块；模块有 __getattr__ 的不查；赋值（打补丁）不查。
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
    rel = os.path.relpath(os.path.dirname(path), root)
    package = ["server"] + ([] if rel == "." else rel.split(os.sep))
    yield from missing_names(tree, package, root)
    if package[1:2] == ["tests"]:
        yield from vacuous_asserts(tree)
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


def _always_true(node):
    if isinstance(node, ast.Constant):
        return bool(node.value)
    if isinstance(node, (ast.Tuple, ast.List)):                     # assert (cond, "msg")：非空元组恒真
        return bool(node.elts)
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
        return any(_always_true(v) for v in node.values)
    if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And):
        return all(_always_true(v) for v in node.values)
    if isinstance(node, ast.IfExp) and isinstance(node.test, ast.Constant):
        return _always_true(node.body if node.test.value else node.orelse)
    return False


def _has_constant_branch(node):
    """断言本身（或 and 连起来的某一段）是 `… or 常量真值` / `X if 常量 else …`：那一段被架空了。
    只看断言这一层的结构，`(x or "默认") == "默认"` 这种在比较里面的不算。"""
    parts = node.values if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And) else [node]
    for sub in parts:
        if isinstance(sub, ast.BoolOp) and isinstance(sub.op, ast.Or) and any(isinstance(v, ast.Constant) and v.value for v in sub.values):
            return True
        if isinstance(sub, ast.IfExp) and isinstance(sub.test, ast.Constant):
            return True
    return False


def vacuous_asserts(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Assert) and (_always_true(node.test) or _has_constant_branch(node.test)):
            yield node.lineno, "空断言（恒真或有一段被常量架空）"


_EXPORTS = {}


def _exports(path, root=SERVER):
    """文件顶层定义 / 导入的名字；有模块级 __getattr__ 返回 None（不查）。`from X import *` 展开 X 里不以下划线开头的名字。"""
    if path not in _EXPORTS:
        tree = ast.parse(open(path, encoding="utf-8").read(), path)
        rel = os.path.relpath(os.path.dirname(path), root)
        package = ["server"] + ([] if rel == "." else rel.split(os.sep))
        names = set()
        _EXPORTS[path] = names                                       # 循环导入时先给个半成品，免得无限递归
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names):
                star = _module_file(imported(node, package)[0][:-1], root)
                inner = _exports(star, root) if star else None
                names |= {n for n in inner or () if not n.startswith("_")}
                continue
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                for t in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                    names |= {n.id for n in ast.walk(t) if isinstance(n, ast.Name)}
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                names |= {(a.asname or a.name).split(".")[0] for a in node.names}
            elif isinstance(node, (ast.For, ast.With)):
                names |= {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
            elif isinstance(node, (ast.If, ast.Try)):
                names |= {n.name for n in ast.walk(node) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
                names |= {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
                names |= {(a.asname or a.name).split(".")[0] for n in ast.walk(node) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        _EXPORTS[path] = None if "__getattr__" in names else names
    return _EXPORTS[path]


def _module_file(parts, root):
    if parts[:1] != ["server"]:
        return None
    base = os.path.join(root, *parts[1:])
    for p in (base + ".py", os.path.join(base, "__init__.py")):
        if os.path.isfile(p):
            return p
    return None


def missing_names(tree, package, root):
    """别名.名字 读的名字在目标文件里不存在。别名按作用域算（函数里的 import 只在函数里有效）。"""
    def own_nodes(scope):
        stack = list(ast.iter_child_nodes(scope))
        while stack:
            n = stack.pop()
            yield n
            if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                stack.extend(ast.iter_child_nodes(n))

    def visit(scope, aliases, outer=None):
        aliases = dict(aliases)
        if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            for a in ast.walk(scope.args):
                if isinstance(a, ast.arg):
                    aliases.pop(a.arg, None)                         # 参数和别名同名：用的是参数
        nodes = list(own_nodes(scope))
        for n in nodes:
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                aliases.pop(n.id, None)                              # 作用域里另外赋过值：不知道是什么，不查
        for n in nodes:
            if isinstance(n, (ast.Import, ast.ImportFrom)):
                for a, parts in zip(n.names, imported(n, package)):
                    path = _module_file(parts, root)
                    name = a.asname or (a.name if isinstance(n, ast.ImportFrom) else None)
                    if name:
                        aliases[name] = path
        for n in nodes:
            if isinstance(n, ast.Attribute) and isinstance(n.ctx, ast.Load) and isinstance(n.value, ast.Name) and aliases.get(n.value.id):
                names = _exports(aliases[n.value.id], root)
                if names is not None and n.attr not in names:
                    yield n.lineno, "%s.%s：%s 里没有这个名字" % (n.value.id, n.attr, os.path.relpath(aliases[n.value.id], root))
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                # 类体里的名字在方法里看不见：方法从类外面那层的别名接着算
                yield from visit(n, outer if isinstance(scope, ast.ClassDef) else aliases, aliases)

    yield from visit(tree, {})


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
