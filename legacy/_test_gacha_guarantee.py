# -*- coding: utf-8 -*-
"""活动池 10连★4以上保底（2026-11-01 用户指定 5 个池）。

banner 上写明「10連申請で★4以上のキャラクター1体確定」的 5 个活动支援池：
13697 / 13702 / 13703 / 13704 / 13706。服务器侧规则：
  * 只对 count>=10 的抽卡生效；
  * 第10格从该盒的 ★4/★5 池按 rates 重掷（其余 9 格原概率）；
  * 不在 gacha_guarantee.json 的盒不保底。

G1 配置正好是这 5 个盒
G2 5 个盒十连最后一格必为 ★4 以上（确定性 monkeypatch）
G3 未配置的 13698 十连最后一格可以是 ★3（不被误伤）
G4 单抽不受影响（只出 1 个）
"""
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import handlers as H  # noqa: E402

FAIL = []
NAMES = (json.load(open(os.path.join(HERE, "role_names.json"),
                       encoding="utf-8")).get("roles") or {})


def chk(cond, name, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (" " + str(detail) if detail else ""))
    if not cond:
        FAIL.append(name)


def rarity(rid):
    return int((NAMES.get(str(rid)) or {}).get("rarity") or 0)


GUARANTEE = {13697, 13702, 13703, 13704, 13706}

# ---- G1 -----------------------------------------------------------------
chk(H._gacha_guarantee_boxes() == GUARANTEE,
    "G1 配置 = banner 有保底的 5 个盒", H._gacha_guarantee_boxes())

# 确定性：所有随机选择都取候选列表第一个。3★ 是 rates 里最小的 key，
# 所以未配置的盒最后一格会是 3★；配置的盒保底步会从 4/5 里取 4。
_orig_choices = random.choices
random.choices = lambda seq, weights=None, k=1, **kw: [seq[0]]
try:
    # ---- G2 -------------------------------------------------------------
    for bid in sorted(GUARANTEE):
        rolled = H._roll_gacha(bid, 2, 10)
        chk(len(rolled) == 10 and rarity(rolled[-1]) >= 4,
            "G2 box %s 十连最后一格 ★4+" % bid,
            (len(rolled), rolled[-1], rarity(rolled[-1])))

    # ---- G3 -------------------------------------------------------------
    r3 = H._roll_gacha(13698, 2, 10)
    chk(len(r3) == 10 and rarity(r3[-1]) == 3,
        "G3 未配置盒 13698 不保底（末格仍可 ★3）",
        (len(r3), r3[-1], rarity(r3[-1])))

    # ---- G4 -------------------------------------------------------------
    r1 = H._roll_gacha(13697, 1, 1)
    chk(len(r1) == 1, "G4 单抽长度 1（保底不影响单抽）", r1)
finally:
    random.choices = _orig_choices

print()
print("ALL OK — gacha guarantee" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
