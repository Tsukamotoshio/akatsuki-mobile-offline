# -*- coding: utf-8 -*-
"""wa275 自测：战斗训练第一章怪物 HP = 当前的 1/3；其它章节/大乱闘不变。"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import training_tuning as T  # noqa: E402

fails = []


def chk(name, cond, detail=""):
    print("%-4s %-58s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


# ---- 1) 第一章三档难度：35000/43750/52500 → 1/3 ------------------------
t0 = T._tier("training", 1, 0)
t1 = T._tier("training", 1, 1)
t2 = T._tier("training", 1, 2)
chk("1 normal hp 35000/3", t0["hp"] == 11667, t0)
chk("1 hard hp 43750/3", t1["hp"] == 14583, t1)
chk("1 extra hp 52500/3", t2["hp"] == 17500, t2)
chk("1 atk/def/spd unchanged",
    t0["atk"] == 1500 and t0["def"] == 800 and t0["spd"] == 45, t0)

# ---- 2) 第2章不变 / 序章 HP 减半 / 大乱闘不变 -------------------------
chk("2 chapter2 hp unchanged", T._tier("training", 2, 0)["hp"] == 45000,
    T._tier("training", 2, 0))
_p = T.tune_for(70001)
chk("2 prologue tuned", bool(_p) and _p.get("kind") == "prologue", _p)
_ps = T.apply({"roles": [310011, 100101], "uids": ["a", "b"],
               "hps": [120.0, 15.0], "atk": 9003, "atk_list": [9003, 9003],
               "spds": [15.0, 14.0]}, 70001, 5001)
chk("2 prologue hp halved", _ps["hps"] == [60.0, 8.0], _ps["hps"])
chk("2 prologue keeps roster", _ps["roles"] == [310011, 100101], _ps["roles"])
chk("2 prologue no enemy_roles", not _ps.get("enemy_roles"), _ps.get("enemy_roles"))
chk("2 royale unchanged", T._tier("royale", 1, 0)["hp"] == 90000,
    T._tier("royale", 1, 0))


def spec():
    return {"roles": [100017], "uids": ["tmob-5101-1"],
            "atk": 9008, "atk_list": [9008],
            "hps": [99999.0], "strs": [1.0], "atss": [1.0],
            "defs": [1.0], "adfs": [1.0], "spds": [1.0]}


# ---- 3) apply：第一章 6 只全部 11667，RoleData attribute 1/2 同步 -----
out = T.apply(spec(), 71001, 5101)
chk("3 6 enemies", len(out["hps"]) == 6, out["hps"])
chk("3 all hp 11667", all(int(x) == 11667 for x in out["hps"]),
    out["hps"])
chk("3 enemy_roles hp sync",
    all(int(r["attribute"]["1"]) == 11667
        and int(r["attribute"]["2"]) == 11667 for r in out["enemy_roles"]),
    [r["attribute"]["1"] for r in out["enemy_roles"]])

# ---- 4) apply：第二章保持 45000 ----------------------------------------
out2 = T.apply(spec(), 72001, 5201)
chk("4 chapter2 45000", all(int(x) == 45000 for x in out2["hps"]),
    out2["hps"])

print()
print("ALL OK" if not fails else "FAILS: %s" % fails)
sys.exit(0 if not fails else 1)
