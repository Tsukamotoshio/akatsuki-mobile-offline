# -*- coding: utf-8 -*-
"""AT 奖励左侧图标与服务器队列必须同步（2026-11-02 玩家反馈）。

玩家：大乱闘里左侧 buff 和实际效果错位一回合（显示 10% HP，实际给 50CP）。

机制（客户端反编译）：
  * 任何带 `_battleCmd` 的 226 EndTurn → `PlayerBattle.AddATBonusData` 无条件
    弹掉 ATBonusDatas[0]、追加新奖励（数据队列每 226 都转一格）。
  * 但**左侧图标列表** `UIATBonus.Icons` 只在主行动
    `TimeLinePerformCmd`（BattleAttackInfo.is_main_skill=true）或
    `DeathPerformCmd` 里 `Next()` 转一格。
  → 服务器若在某个 226 转了队列，而该动作包的主 info 是 `is_main_skill=false`
    （且客户端不是 RPCArt/RPCMove 那种会补 DeathPerform 的通道），图标就会
    比实际效果慢一格，之后一直错位。

约束：`push_action(...)` 是一个动作的**主包**（203/205 + 225 + 226），它必然
让客户端数据队列转一格 → 主 info 必须 main_skill=true。附加演出/跳字/連撃
用 `attack_info(main_skill=False)`（push_action 的 extra_infos/post_infos）。

A1 源码 lint：battle.py 里没有任何 push_action(main_skill=False/非常量)
A2 push_action 默认 main_skill=True
A3 每个 226 发送所在的函数里都调用了 _next_at_bonus（队列同步转格）
"""
import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import battle as B  # noqa: E402

FAIL = []


def chk(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAIL.append(msg)


src = open(os.path.join(HERE, "battle.py"), encoding="utf-8").read()
lines = src.splitlines()
tree = ast.parse(src)


def call_name(node):
    fn = node.func
    return getattr(fn, "id", None) or getattr(fn, "attr", None)


# ---- A1：所有 push_action 调用的 main_skill 关键字必须是 True 常量 -------------
bad = []
for node in ast.walk(tree):
    if not isinstance(node, ast.Call) or call_name(node) != "push_action":
        continue
    for kw in node.keywords:
        if kw.arg != "main_skill":
            continue
        v = kw.value
        if not (isinstance(v, ast.Constant) and v.value is True):
            bad.append((node.lineno, ast.dump(v)[:60]))
chk(not bad, "A1 push_action 主包一律 main_skill=True：%s" % (bad or "OK"))

# ---- A2：push_action 默认值 ------------------------------------------------
sig = __import__("inspect").signature(B.push_action)
chk(sig.parameters["main_skill"].default is True,
    "A2 push_action 默认 main_skill=True")

# ---- A3：每个 C2_END_TURN 发送点所在函数都调用 _next_at_bonus -----------------
funcs = []
for node in ast.walk(tree):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        funcs.append((node.lineno, node.end_lineno, node.name,
                      {call_name(n) for n in ast.walk(node)
                       if isinstance(n, ast.Call)}))


def enclosing(ln):
    best = None
    for lo, hi, name, attrs in funcs:
        if lo <= ln <= hi and (best is None or (hi - lo) < (best[1] - best[0])):
            best = (lo, hi, name, attrs)
    return best


end_sites = [n.lineno for n in ast.walk(tree)
             if isinstance(n, ast.Name) and n.id == "C2_END_TURN"
             and n.lineno > 60]          # 第 59 行是常量定义本身
end_sites.sort()
rot_sites = sum(1 for n in ast.walk(tree)
                if isinstance(n, ast.Call) and call_name(n) == "_next_at_bonus")
chk(len(end_sites) == 4, "A3 226 发送点 = 4 处：%s" % end_sites)
chk(rot_sites >= len(end_sites), "A3 _next_at_bonus 调用点 = %s 处" % rot_sites)
missing = []
for ln in end_sites:
    f = enclosing(ln)
    if not f or "_next_at_bonus" not in f[3]:
        missing.append((ln, f[2] if f else "?"))
chk(not missing, "A3 每个 226 所在函数都调 _next_at_bonus：%s" % (missing or "OK"))

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
