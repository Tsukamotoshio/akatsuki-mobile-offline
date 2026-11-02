# -*- coding: utf-8 -*-
"""冻结/毒 DOT 的跳字必须随「待機/行动结束」的 225 一起发出（2026-11-02）。

旧版 _push_end_turn 只弹 CP/回复跳字，_dot_float_infos 会滞留到下一次
push_action，带着过期绝对 HP 落地，表现为「冻结没伤害 / 中毒像加血」。
F1 冻结敌人行动结束 → 225 tick 里包含 DOT attack_info（diff_hp 负数）
F2 毒同理
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import battle as B  # noqa: E402
import rpc_ids as R  # noqa: E402

FAIL = []


def chk(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAIL.append(msg)


class C:
    def __init__(self, state):
        self.state = state
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


def run(case, sid, label):
    c = C({
        "deploy": [], "roles_owned": [], "team_sub": [],
        "battle_mobs": {"roles": [800001], "hps": [10000], "lv": 1},
        "mob_hp": [10000],
        "pstatus": {"0": [{"id": sid, "case": case, "left": 3,
                           "params": [3, 0, 0, 0, 0, 0]}]},
        "at_bonus_turn_seq": 0,
        "role_hp": [], "role_hp_max": [],
        "atb": [{"order": 0}],
    })
    B._push_end_turn(c, 0)
    tick = None
    for mod, u32, u64, s32, strs in c.pushes:
        if mod != R.C_BATTLE or not u32 or u32[0] != [B.C2_SKILL_POLLING]:
            continue
        if strs and len(strs[0]) >= 2 and strs[0][1] not in ("[]", ""):
            try:
                data = json.loads(strs[0][1])
            except Exception:
                continue
            if isinstance(data, list) and data:
                tick = data
    chk(tick is not None, "%s 有待機 225 tick" % label)
    if tick:
        ai = tick[0].get("attackees_info") or {}
        got = ai.get("0") or {}
        chk(got.get("is_hit") is True and int(got.get("diff_hp") or 0) < 0,
            "%s 跳字含负 diff_hp：%s" % (label, got.get("diff_hp")))


_orig_adv = B._advance_atb
_orig_tl = B._timeline_infos
_orig_next = B._next_at_bonus
B._advance_atb = lambda conn, o, t: None
B._timeline_infos = lambda atb: []
B._next_at_bonus = lambda conn: {}
try:
    run(1048, 103, "F1 冻结")
    run(1046, 101, "F2 毒")
finally:
    B._advance_atb = _orig_adv
    B._timeline_infos = _orig_tl
    B._next_at_bonus = _orig_next

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
