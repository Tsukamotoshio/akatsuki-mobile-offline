# -*- coding: utf-8 -*-
"""★5確定（box 40）池修正离线测试（2026-10-16）。

背景：用户实报"5星确定卡池没有这么多角色"。终版数据 group40 = 198 个
"★5卡"（含全部换装/活动版本，且 12 个老角色缺失）不是角色名单；
sWIKI「★5キャラ確定ガチャ一覧」+ ボーナス支援 逐年追加日志 = 50 人
（= group43 数据实锤）。box40 roll 池改用这 50 人。

- P1 _GACHA40_POOL = 50 人、无重复
- P2 _roll_gacha(40, …) 结果 ⊆ 50 人集合
- P3 ★4確定（box 36）不受影响（⊆ group36 的 17 人，wiki 名单一致）
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import handlers as H

POOL = set(H._GACHA40_POOL)

# ---- P1 ----------------------------------------------------------------
assert len(H._GACHA40_POOL) == 50, len(H._GACHA40_POOL)
assert len(POOL) == 50
print("P1 OK：池 = 50 人、无重复")

# ---- P2 ----------------------------------------------------------------
rolled = []
for _ in range(300):
    rolled.extend(H._roll_gacha(40, 1, 1))
    rolled.extend(H._roll_gacha(40, 2, 1))
bad = [r for r in rolled if r not in POOL]
assert not bad, bad[:10]
assert len(set(rolled)) >= 25, "300+ 次抽样只出了 %d 种？" % len(set(rolled))
print("P2 OK：box40 roll %d 次全部落在 50 人名单（抽出 %d 种）"
      % (len(rolled), len(set(rolled))))

# ---- P3 ----------------------------------------------------------------
G36 = {1304, 4604, 4704, 1404, 2504, 2904, 6004, 5804, 6304, 3804,
       1904, 7004, 7104, 3504, 5004, 3404, 5504}
r36 = []
for _ in range(200):
    r36.extend(H._roll_gacha(36, 1, 1))
bad36 = [r for r in r36 if r not in G36]
assert not bad36, bad36[:10]
print("P3 OK：★4確定（36）未受影响（200 次 ⊆ 17 人）")

print("ALL OK")
