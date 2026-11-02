# -*- coding: utf-8 -*-
"""wa277 自测：背包/仓库/鉴定袋容量扩张 + 角色栏位扩张。"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import currency as CUR  # noqa: E402
import handlers as H  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None
fails = []


def chk(name, cond, detail=""):
    print("%-4s %-58s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


class C:
    def __init__(self, state):
        self.state = state
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, strings))


def info(c):
    return json.loads(H.backpack_info_json(c))


def push_of(c, cmd):
    return [p for p in c.pushes if p[1] and p[1][0] and p[1][0][0] == cmd]


def submit(c, bp):
    H.h_backpack(c, [[29], [bp]], [[7]], [], [[]])


c = C({"currencies": {"1": [1000, 0]}, "items": {}})

# ---- 1) リュック bp1：20→21，70 BC ------------------------------------
submit(c, 1)
i1 = info(c)[0]
chk("1 bag cap 21", i1[0] == 21, i1)
chk("1 bag limit/buy", i1[2] == 180 and i1[3] == 1, i1)
chk("1 bag BC 930", CUR.get(c, 1) == 930, CUR.get(c, 1))
chk("1 reply 30 ok", push_of(c, 30)[-1][1] == [[30], [0, 0]],
    push_of(c, 30)[-1])
chk("1 push 146", len(push_of(c, 146)) == 1, push_of(c, 146))

# ---- 2) 倉庫 bp2：100→105 ---------------------------------------------
submit(c, 2)
i2 = info(c)[1]
chk("2 storage cap 105", i2[0] == 105, i2)
chk("2 storage BC 860", CUR.get(c, 1) == 860, CUR.get(c, 1))

# ---- 3) 鑑定袋 bp6：20→21 ---------------------------------------------
submit(c, 6)
i6 = info(c)[5]
chk("3 remains cap 21", i6[0] == 21, i6)
chk("3 remains BC 790", CUR.get(c, 1) == 790, CUR.get(c, 1))

# ---- 4) 超上限 -> err 26，不扣钱 --------------------------------------
c2 = C({"currencies": {"1": [1000, 0]}, "items": {},
        "backpack_buys": {"1": 180}})
submit(c2, 1)
chk("4 limit err 26", push_of(c2, 30)[-1][1] == [[30], [0, 26]],
    push_of(c2, 30)[-1])
chk("4 limit no charge", CUR.get(c2, 1) == 1000, CUR.get(c2, 1))

# ---- 5) BC 不足 -> err 200，容量不变 ----------------------------------
c3 = C({"currencies": {"1": [0, 0]}, "items": {}})
submit(c3, 1)
chk("5 no money err 200", push_of(c3, 30)[-1][1] == [[30], [0, 200]],
    push_of(c3, 30)[-1])
chk("5 no money no cap", info(c3)[0][0] == 20, info(c3)[0])

# ---- 6) 角色栏位：50→55，BC -70，520 回客户端 max_number -------------
# additional=800，所以 520 的 max_number = 真实容量 - 800 = -745；客户端
# MaxNumber = 800 + (-745) = 55。
c4 = C({"currencies": {"1": [1000, 0]}})
H.h_role(c4, [[264]], [[1]], [], [[]])
r520 = push_of(c4, 520)
chk("6 role max 55", r520 and r520[-1][1] == [[520], [-745]], r520)
chk("6 role BC 930", CUR.get(c4, 1) == 930, CUR.get(c4, 1))
chk("6 saved extra 5", c4.state.get("role_max_extra") == 5,
    c4.state.get("role_max_extra"))

# ---- 7) 角色栏位到 1000 上限不再涨 -----------------------------------
c5 = C({"currencies": {"1": [1000, 0]}, "role_max_extra": 945})
H.h_role(c5, [[264]], [[1]], [], [[]])
chk("7 cap 1000", push_of(c5, 520)[-1][1] == [[520], [200]],
    push_of(c5, 520)[-1])
chk("7 cap BC 930", CUR.get(c5, 1) == 930, CUR.get(c5, 1))
chk("7 cap saved extra 950", c5.state.get("role_max_extra") == 950,
    c5.state.get("role_max_extra"))
H.h_role(c5, [[264]], [[1]], [], [[]])
chk("7 beyond cap no charge", CUR.get(c5, 1) == 930, CUR.get(c5, 1))
chk("7 beyond cap push 200", push_of(c5, 520)[-1][1] == [[520], [200]],
    push_of(c5, 520)[-1])

# ---- 8) 倉庫上限 1000：995→1000 可买，之后拒绝且不扣钱 ----------------
c6 = C({"currencies": {"1": [1000, 0]}, "backpack_caps": {"2": 995}})
submit(c6, 2)
chk("8 storage 1000", info(c6)[1][0] == 1000, info(c6)[1])
chk("8 storage BC 930", CUR.get(c6, 1) == 930, CUR.get(c6, 1))
submit(c6, 2)
chk("8 storage max err", push_of(c6, 30)[-1][1] == [[30], [0, 26]],
    push_of(c6, 30)[-1])
chk("8 storage max no charge", CUR.get(c6, 1) == 930, CUR.get(c6, 1))

# ---- 9) 容量账必须落盘（否则重启丢失）--------------------------------
chk("9 save keys", all(k in Q.SAVE_KEYS for k in
                       ("backpack_caps", "backpack_buys",
                        "role_max_extra")),
    [k for k in ("backpack_caps", "backpack_buys",
                 "role_max_extra") if k not in Q.SAVE_KEYS])

# ---- 10) 旧档自动垫栏位：必须按**实例数**（本体+複製体），不是基础 role 数 --
# A01 实档：79 个本体 + 156 只複製体 = 235 → 栏位 235（extra=185）。
c7 = C({"roles_owned": list(range(1, 80)),
        "role_dupes": {"55": ["role-local-55#%d" % i
                              for i in range(1, 157)]}})
chk("10 instances 235", len(__import__("player_data").role_instances(c7)) == 235)
H._ensure_role_fit(c7)
chk("10 role cap 235", c7.state.get("role_max_extra") == 185,
    c7.state.get("role_max_extra"))
H._ensure_role_fit(c7)
chk("10 role cap no growth", c7.state.get("role_max_extra") == 185,
    c7.state.get("role_max_extra"))

# ---- 11) 解雇 flag：_consumeContext 是行 id，必须解析 role_consume_context ----
# role 55 グリーンみっしぃ★5：行 6 → flags [1,1,0,0] → 3（可解雇）
# role 65/66：行 7 → flags [1,0,1,0] → 5（可解雇）
_d = json.load(open(os.path.join(HERE, "role_disband.json"),
                    encoding="utf-8"))
chk("11 role55 disbandable", _d["55"]["c"] == 3, _d["55"])
chk("11 role65 disbandable", _d["65"]["c"] == 5, _d["65"])

print()
print("ALL OK" if not fails else "FAILS: %s" % fails)
sys.exit(0 if not fails else 1)
