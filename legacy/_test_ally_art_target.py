# -*- coding: utf-8 -*-
"""单体辅助/回复アーツ的目标以 103 吟唱目标为准（2026-11-01）。

实机 02:30:44-47：
  * ヨシュア（Order3）咏唱 ティアラ(161)，103 点 (7,11) = ティータ（Order2）
    的站位 → 服务器 103 解析目标 = Order2；
  * 客户端发动时 101 的 attackees 却是 [1] = リース（Order0）
    （ArtCastState 的 CastTargets 落到了队首/首个友军）；
  * 旧逻辑「以客户端 101 为准」→ 回复/辅助挂到 Order0，目标错。

本测试锁住：
  T1 单体（area1）回复アーツ：pending target（Order2）优先于 101 的 Order0
  T2 目标 2 实际回血、目标 0 不动
  T3 没有 pending（普通道具/普攻路径）时仍按 101 的目标
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import battle as B  # noqa: E402
import handlers as H  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None
FAIL = []


def chk(cond, name, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (" " + str(detail) if detail else ""))
    if not cond:
        FAIL.append(name)


class C:
    def __init__(self, state=None):
        self.state = state or {}
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn():
    c = C({"deploy": [1305, 806, 1605, 1106],
           "deploy_slots": [3, 0, 3, 2, 2, 1, 4, 1]})
    spec = {"roles": [100128], "uids": ["t-100128"], "group": 1,
            "lv": 1, "spds": [16.0], "hps": [50000.0],
            "atk": 9301, "atk_list": [9301]}
    B.run_auto_battle(c, spec)
    efo = B.enemy_first_order(c)
    n = max(5, efo + 1)
    c.state["role_hp"] = [702, 3832, 1000, 3487] + [50000] * (n - 4)
    c.state["role_hp_max"] = [702, 3832, 2159, 3487] + [50000] * (n - 4)
    c.pushes.clear()
    return c, efo


def last_infos(conn):
    out = []
    for _m, u32, s32, strs in conn.pushes:
        if s32 and s32[0] and s32[0][0] == B.POLLING_END and strs and strs[0]:
            slots = strs[0]
            if slots[0] == "1" and len(slots) == 1:
                continue
            out.append(tuple(slots))
    if not out:
        return []
    main, tick = out[-1][0], out[-1][1]
    raw = tick if (main == "[]" and tick != "[]") else main
    try:
        return json.loads(raw)
    except ValueError:
        return []


# ---- T1/T2：单体回复アーツ，pending 目标 Order2、101 带 Order0 -------------
c, efo = make_conn()
# 咏唱开始：caster=Order3, skill=161, target=Order2（103 点=ティータ站位）
B._spelling_set(c, 3, 161, 2, (7, 11))
strs = [json.dumps([4]), json.dumps([1]), json.dumps(161),
        json.dumps({"x": 8, "y": 10})]
ok = B.on_player_attack(c, strs)
chk(ok, "T1 cast ok")
chk(c.state["role_hp"][2] > 1000, "T2a Order2 回血", c.state["role_hp"])
chk(c.state["role_hp"][0] == 702, "T2b Order0 未被动到", c.state["role_hp"])
infos = last_infos(c)
ai = (infos[0]["attackees_info"] if infos else None) or {}
chk("2" in ai, "T1b 攻击包目标是 Order2", list(ai))
chk(int((ai.get("2") or {}).get("diff_hp") or 0) > 0,
    "T2c Order2 有正向回复飘字", ai.get("2"))
chk("0" not in ai or int((ai.get("0") or {}).get("diff_hp") or 0) == 0,
    "T2d Order0 没有回复飘字", ai.get("0"))

# ---- T3：无 pending 时仍按 101 的目标（普通路径不回归）-------------------
c3, _ = make_conn()
c3.state["role_hp"][0] = 100
strs3 = [json.dumps([4]), json.dumps([1]), json.dumps(161),
         json.dumps({"x": 8, "y": 10})]
ok3 = B.on_player_attack(c3, strs3)
chk(ok3, "T3 cast ok")
chk(c3.state["role_hp"][0] > 100, "T3 无 pending 时按客户端目标 Order0",
    c3.state["role_hp"])

# ---- T4：走真实 h_battle 入参（外层 strs 桶）-----------------------------
c4, _ = make_conn()
c4.state["role_hp"] = [702, 3832, 1000, 3487, 50000]
c4.state["role_hp_max"] = [702, 3832, 2159, 3487, 50000]
H.h_battle(c4, [[103]], [], [[4, 160]],
           [[json.dumps({"x": 7, "y": 11})]])
pend4 = B._spelling_get(c4, 3) or {}
chk(int(pend4.get("target") or -1) == 2,
    "T4a h_battle 103 外层桶仍解析出 103 点 → Order2", pend4)
H.h_battle(c4, [[101]], [], [],
           [[json.dumps([4]), json.dumps([1]), json.dumps(160),
             json.dumps({"x": 8, "y": 10})]])
chk(c4.state["role_hp"][2] > 1000,
    "T4b 101 带 Order0 时仍治 Order2", c4.state["role_hp"])

print()
print("ALL OK — ally art target" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
