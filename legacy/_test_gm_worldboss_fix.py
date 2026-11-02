# -*- coding: utf-8 -*-
"""GM 世界BOSS 测试战修复自测（2026-10-26 用户实报一进战斗就卡住）。

两个根因：
  1) battle.py 调用了不存在的 `_wb_self_art_fire`（实际函数名
     `_monday_boss_self_art_fire`）→ 火曜 self_arts 时服务器线程
     NameError，战斗卡死；
  2) GM 测试战不走挑战面板，客户端对 225/218 MASTER ARTS 开场演出
     处理不完整（RPCStartStatus.HandleCmd → GetAttackData NRE）。
     GM 测试战统一标记 gm_test_battle，开场只回 211。
"""
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import battle as B  # noqa: E402

fails = []


def chk(name, cond, detail=""):
    print("%-4s %-58s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


src = io.open(os.path.join(HERE, "battle.py"), encoding="utf-8").read()
chk("1 no stale name", "_wb_self_art_fire(" not in src)
chk("2 real name used",
    "_monday_boss_self_art_fire(conn, order, _sid)" in src)
chk("2 function exists", hasattr(B, "_monday_boss_self_art_fire"))

gs = io.open(os.path.join(HERE, "game_server.py"), encoding="utf-8").read()
chk("3 helper exists", "def _gm_start_battle(" in gs)
chk("3 helper marks flag", 'c.state["gm_test_battle"] = True' in gs)
chk("3 no raw GM run_auto_battle",
    gs.count("B.run_auto_battle(c, ") == 1,   # 只剩 helper 内部那一次
    gs.count("B.run_auto_battle(c, "))

print()
print("ALL OK" if not fails else "FAILS: %s" % fails)
sys.exit(0 if not fails else 1)
