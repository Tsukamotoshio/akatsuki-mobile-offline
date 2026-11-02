# -*- coding: utf-8 -*-
"""艾莉神圣子弹（128431）自身 CP 回复回归（2026-11-02）。

H1 满 CP 200：先扣 60 再 +20 → 自身 160（不是 140）
H2 自身 attackees_info 有 show_cp_diff / diff_cp=20
H3 队友同样 +20
"""
import json
import os
import sys

os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import battle as B          # noqa: E402
import quests as Q          # noqa: E402

Q.persist = lambda conn: None


class FakeConn(object):
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def make_conn():
    c = FakeConn({})
    c.state["deploy"] = [4705, 302, 62112, 62006]
    spec = {"roles": [100128], "uids": ["t-100128"], "group": 1, "lv": 1,
            "spds": [10.0], "hps": [50000.0], "atk": [9301],
            "atk_list": [9301]}
    B.run_auto_battle(c, spec)
    c.state.setdefault("cp", {})
    c.state["cp"][0] = 200
    for o in (1, 2, 3):
        c.state["cp"][o] = 100
    c.pushes.clear()
    return c


def infos_of(c, skill):
    out = []
    for _mod, u32, _s32, strs in c.pushes:
        if not (u32 and u32[0] and u32[0][0] == B.C2_SKILL_POLLING):
            continue
        for blk in (strs[0] if strs and strs[0] else []):
            if not blk or not blk.startswith("["):
                continue
            try:
                arr = json.loads(blk)
            except ValueError:
                continue
            for it in (arr if isinstance(arr, list) else []):
                if isinstance(it, dict) and it.get("skill") == skill:
                    out.append(it)
    return out


c = make_conn()
strs = [json.dumps([1]), json.dumps([1, 2, 3, 4]),
        json.dumps(128431), json.dumps({"x": 7, "y": 4})]
assert B.on_player_attack(c, strs)
infos = infos_of(c, 128431)
assert infos, "缺神圣子弹演出包"
info = infos[-1]
assert int(c.state["cp"][0]) == 160, ("自身 CP 应为 200-60+20=160",
                                      c.state["cp"])
ai = info.get("attackees_info") or {}
self_info = ai.get("0") or {}
assert self_info.get("show_cp_diff") is True, self_info
assert int(self_info.get("diff_cp") or 0) == 20, self_info
for o in (1, 2, 3):
    assert int(c.state["cp"][o]) == 120, (o, c.state["cp"])
    assert (ai.get(str(o)) or {}).get("show_cp_diff") is True, (o, ai)
print("H1 OK：200 CP → 扣 60 + 回复 20 = 160")
print("H2 OK：自身 attackees_info diff_cp=20 / show_cp_diff=true")
print("H3 OK：队友 100 → 120，全部有 +20 飘字")
print("ALL OK")
