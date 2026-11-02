# -*- coding: utf-8 -*-
"""抽卡每角色累计历史（2026-11-01）。

背景：序章盒 10 连出了 6102/5902/2002 各 2 次，但盒内每角色只有 1 个；
客户端 `_gachaRoleHistory` 由抽卡回包累加，重登清零 → 超抽显示黑剪影。
修复：
  * 客户端 DLL `--gacha-reserve-clamp`：total-own < 0 时钳到 0，
    显示 `0/X`（locked 行仍 -1，保持黑剪影）；
  * 服务器 `gacha_role_draws` 记录每盒每角色抽取数，cmd3 历史回包
    回给客户端，跨会话保持。
只在线/开发版；离线冻结版不记录、回空历史。

G1 离线：不记录、历史为空
G2 在线：同角色多次累加
G3 在线：多盒分开、JSON 结构符合 GachaBoxDic
G4 脏键/0 值跳过，不炸
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import handlers as H  # noqa: E402

FAIL = []


def chk(cond, name, detail=""):
    print(("PASS " if cond else "FAIL ") + name
          + (" " + str(detail) if detail else ""))
    if not cond:
        FAIL.append(name)


class FakeConn:
    def __init__(self, state=None):
        self.state = state or {}


_orig = H.SC.ONLINE_RULES
try:
    # ---- G1 -------------------------------------------------------------
    H.SC.ONLINE_RULES = False
    c = FakeConn()
    H._record_gacha_role_draws(c, 11, [6102, 6102, 5902])
    hist = json.loads(H._gacha_history_json(c))
    chk("gacha_role_draws" not in c.state,
        "G1a 离线不记录 gacha_role_draws", c.state)
    chk(hist == {"box_id": {}}, "G1b 离线历史为空", hist)

    # ---- G2 -------------------------------------------------------------
    H.SC.ONLINE_RULES = True
    c = FakeConn()
    H._record_gacha_role_draws(c, 11, [6102, 6102, 5902, 2002, 2002, 5702])
    H._record_gacha_role_draws(c, 11, [5702])
    hist = json.loads(H._gacha_history_json(c))
    box11 = ((hist.get("box_id") or {}).get("11") or {})
    rows = ((box11.get("gacha_id") or {}).get("0") or {})
    roles = rows.get("role_id") or {}
    amounts = {int(k): int(v.get("amount") or 0) for k, v in roles.items()}
    chk(amounts.get(6102) == 2, "G2a 6102 累计 2", amounts)
    chk(amounts.get(5902) == 1, "G2b 5902 累计 1", amounts)
    chk(amounts.get(2002) == 2, "G2c 2002 累计 2", amounts)
    chk(amounts.get(5702) == 2, "G2d 5702 两抽累计 2", amounts)
    chk(int(rows.get("total") or 0) == 7, "G2e total=7", rows.get("total"))

    # ---- G3 -------------------------------------------------------------
    H._record_gacha_role_draws(c, 12, [5804])
    hist = json.loads(H._gacha_history_json(c))
    box12 = ((hist.get("box_id") or {}).get("12") or {})
    roles12 = (((box12.get("gacha_id") or {}).get("0") or {})
               .get("role_id") or {})
    chk(set(roles12) == {"5804"}, "G3a box12 独立", roles12)
    chk("11" in (hist.get("box_id") or {}), "G3b box11 仍在", hist)

    # ---- G4 -------------------------------------------------------------
    c.state["gacha_role_draws"] = {
        "11": {"6102": 1, "bad": 3, "0": 9, "-5": 2, "5902": 0}}
    hist = json.loads(H._gacha_history_json(c))
    roles = ((((hist.get("box_id") or {}).get("11") or {})
              .get("gacha_id") or {}).get("0") or {}).get("role_id") or {}
    chk(set(roles) == {"6102"}, "G4 脏键/0/负 id 被跳过", roles)
finally:
    H.SC.ONLINE_RULES = _orig

print()
print("ALL OK — gacha role history" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
