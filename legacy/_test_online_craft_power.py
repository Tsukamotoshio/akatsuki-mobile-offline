# -*- coding: utf-8 -*-
"""在线版 A/B 组原皮战技增强（目标 1200）。

P1 数据表：普通链 1125 + S技 182（76人）、排除 52 条回复链 + 1 个回复S，
   アーサー（801）整体排除；
P2 离线模式：任何战斗都用 battle_meta 原值；
P3 在线普通战斗（剧情/副本/训练/竞技场/讨伐）：普通链 + S技整链增强；
P4 在线世界BOSS：伤害技能链/S技增强、回复链/回复S原值；
P5 在线世界BOSS 掉线恢复（只剩 challenge_boss）：增强值；
P6 GM 世界BOSS 测试（mobs.world_boss_role）：增强值；
P7 表外技能原值不变。
"""
import io
import json
import os
import sys

os.environ.pop("AKATSUKI_ONLINE", None)
os.environ.pop("AKATSUKI_RULES", None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import battle as B              # noqa: E402
import rules_online as RO       # noqa: E402
import server_config as SC      # noqa: E402


class FakeConn:
    def __init__(self, state=None):
        self.state = state or {}


def power(conn, sid):
    # 不缓存覆盖表，保证各段独立。
    B._CRAFT_POWER_ONLINE = None
    return B._skill_power(conn, sid)


# ---- P1 数据表 ----
ov = RO.craft_power_override()
with io.open(os.path.join(HERE, "craft_power_online.json"),
             encoding="utf-8") as f:
    raw = json.load(f)
assert len(ov) == 1307, len(ov)
assert raw.get("counts") == {"A": 20, "B": 104}, raw.get("counts")
assert raw.get("excluded_heal") == 52, raw.get("excluded_heal")
assert raw.get("excluded_heal_s") == 1, raw.get("excluded_heal_s")
assert raw.get("excluded_role_groups") == [801], raw.get("excluded_role_groups")
assert raw.get("s_characters") == 76, raw.get("s_characters")
assert raw.get("s_skills") == 182, raw.get("s_skills")
assert raw.get("chain_skills") == 1307, raw.get("chain_skills")
assert min(ov.values()) == 309, min(ov.values())
assert max(ov.values()) == 2627, max(ov.values())
assert sum(1 for v in ov.values() if v == 1200) == 83
print("P1 OK：普通链 1125 + S技 182（76人）；アーサー整体排除；威力 309–2627")

base = B._battle_meta()
old_011 = float(base["120011"][0])
old_016 = float(base["120016"][0])
old_231 = float(base["122231"][0])
old_233 = float(base["122233"][0])
old_132231 = float(base["132231"][0])
old_s071 = float(base["120071"][0])
old_s263 = float(base["142263"][0])
old_arthur_reg = float(base["142214"][0])
old_heal_s = float(base["121452"][0])
assert SC.ONLINE_RULES is False
assert (old_011, old_016) == (105.0, 155.0)
assert (old_231, old_233) == (150.0, 210.0)
assert old_132231 == 130.0
assert (old_s071, old_s263, old_heal_s) == (300.0, 686.0, 150.0)
assert old_arthur_reg == 100.0

# ---- P2 离线 ----
c = FakeConn({"battle_type": 2, "challenge_battle": True})
assert power(c, 120011) == old_011
assert power(c, 120016) == old_016
assert power(c, 122231) == old_231
assert power(c, 122233) == old_233
assert power(c, 120071) == old_s071
assert power(c, 142263) == old_s263
assert power(c, 121452) == old_heal_s
print("P2 OK：离线模式恒为原值（含技能链低级/S技/回复S）")

# ---- P3-P7 在线 ----
SC.ONLINE_RULES = True
try:
    # 在线普通战斗（剧情/副本/训练/竞技场/讨伐）同样增强
    c3 = FakeConn({"battle_type": 0})
    assert power(c3, 120011) == 536.0
    assert power(c3, 120016) == 791.0
    assert power(c3, 132231) == 684.0
    assert power(c3, 120071) == 1532.0
    assert power(c3, 120072) == 1746.0
    # アーサー（role_group 801）整体排除：普通链和 S技都保持原值
    assert power(c3, 142214) == old_arthur_reg
    assert power(c3, 142263) == old_s263
    c3b = FakeConn({"battle_type": 3})
    assert power(c3b, 120016) == 791.0
    # 正式挑战
    c4 = FakeConn({"battle_type": 2, "challenge_battle": True})
    assert power(c4, 120016) == 791.0
    assert power(c4, 120071) == 1532.0
    # 回复/辅助战技整条链（122231/232/233）保持原值
    assert power(c4, 122231) == old_231
    assert power(c4, 122232) == 180.0
    assert power(c4, 122233) == old_233
    # 回复 S技（ケビン 121452）保持原值
    assert power(c4, 121452) == old_heal_s
    # 掉线恢复只剩 challenge_boss
    c5 = FakeConn({"battle_type": 2,
                   "challenge_boss": {"role": 990305}})
    assert power(c5, 120016) == 791.0
    # GM 世界BOSS 测试
    c6 = FakeConn({"battle_mobs": {"world_boss_role": 990305}})
    assert power(c6, 120016) == 791.0
    # 普通 GM 测试战同样增强；表外技能保持原值
    c7 = FakeConn({"battle_mobs": {}})
    assert power(c7, 120016) == 791.0
    assert power(c4, int(list(ov.keys())[0])) == float(ov[list(ov.keys())[0]])
    assert power(c4, 100) == 100.0
finally:
    SC.ONLINE_RULES = False
    B._CRAFT_POWER_ONLINE = None

print("P3 OK：在线普通战斗增强（120011 105→536、S技 120071 300→1532）；アーサー 100/686 不变")
print("P4 OK：正式世界BOSS 整链/S技增强；回复链 150/180/210、回复S 150 不变")
print("P5 OK：掉线恢复（challenge_boss）仍增强")
print("P6 OK：GM 世界BOSS 测试增强")
print("P7 OK：普通 GM 测试战也增强；表外技能保持原值")
print("ALL OK")
