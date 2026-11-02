# -*- coding: utf-8 -*-
"""wa148 自测：战场实时属性快照 + 战斗日志文件。

L1 开战写 battle_log.jsonl：标题/我方先发/敌方名单/战斗类型
L2 build_live_stats：in_battle / 队伍/敌人 / HP/EP/CP/AT / 状态字段
L3 日志无行数上限、按事件类型分 kind（action/damage/status）
L4 新一场战斗 battle id +1（工具据此从头读）
"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("AKATSUKI_BATTLE_LOG",
                      os.path.join(HERE, "_tmp_battle_log_test.jsonl"))
sys.path.insert(0, HERE)
import battle as B
import battle_log as BL
import quests as Q

Q.persist = lambda conn: None


class FakeConn:
    def __init__(self, state=None, addr="test"):
        self.state = state if state is not None else {}
        self.addr = addr
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def read_lines():
    out = []
    with io.open(BL.LOG_FILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def make_conn():
    c = FakeConn({})
    B.run_auto_battle(c, {"roles": [100128], "uids": ["t"], "group": 1,
                          "lv": 1, "spds": [20.0], "hps": [100000.0],
                          "atk": 9301, "atk_list": [9301]})
    c.state["role_hp"] = [5000] * max(1, B.enemy_first_order(c))
    c.state["role_hp_max"] = [5000] * max(1, B.enemy_first_order(c))
    c.state["mob_hp"] = [100000.0]
    c.pushes.clear()
    return c


# L1 开战日志
c = make_conn()
lines = read_lines()
texts = [r.get("text") or "" for r in lines]
assert any("战斗开始" in t for t in texts), texts[:5]
assert any("我方先发" in t for t in texts), texts[:8]
assert any("敌方" in t for t in texts), texts[:8]
assert all(r.get("battle") for r in lines), "每行都要带 battle id"
bid1 = lines[0]["battle"]
print("L1 OK：战斗日志标题/名单已写入（%d 行）" % len(lines))

# L2 实时属性（战斗外：HP=上限、EP=上限、CP/AT 不显示）
c.state["in_battle"] = False
c.state["role_hp"] = [1] * max(1, B.enemy_first_order(c))
c.state["role_hp_max"] = [99999] * max(1, B.enemy_first_order(c))
snap0 = B.build_live_stats(c)
p0 = snap0["party"][0]
assert p0["hp"] == p0["hp_max"], p0
assert p0["ep"] == p0["ep_max"], p0
assert p0["cp"] is None and p0["at"] is None, p0
print("L2a OK：战斗外用面板值 HP=%s/%s EP=%s/%s CP/AT 隐藏"
      % (p0["hp"], p0["hp_max"], p0["ep"], p0["ep_max"]))

# L2b 战斗内：账本 HP/CP/AT
c.state["in_battle"] = True
c.state["role_hp"] = [4321] * max(1, B.enemy_first_order(c))
c.state["role_hp_max"] = [5000] * max(1, B.enemy_first_order(c))
snap = B.build_live_stats(c)
assert snap["in_battle"] is True
assert snap["party"], snap
p = snap["party"][0]
assert p["hp"] == 4321, p
assert p["hp_max"] >= 4321, p
assert p["name"], p
assert "ep" in p and "cp" in p and "at" in p
assert "dmg_rate" in p and "crit_rate" in p and "crit_extra" in p
assert isinstance(p.get("statuses"), list)
assert snap["enemies"], snap
print("L2 OK：实时属性 %s HP=%s/%s EP=%s/%s CP=%s AT=%s"
      % (p["name"], p["hp"], p["hp_max"], p["ep"], p["ep_max"],
         p["cp"], p["at"]))

# L3 事件日志：手动写三类，确认 kind 与内容（工具按 kind 着色）
BL.action(c, "测试行动：莉夏使用爆雷符Ⅲ → 黎恩")
BL.damage(c, "测试伤害：莉恩受到 1234 伤害")
BL.status(c, "测试状态：我方全体获得微笑Ⅱ 4 回合")
lines = read_lines()
kinds = {r.get("kind") for r in lines}
assert {"action", "damage", "status"} <= kinds, kinds
assert any("爆雷符" in (r.get("text") or "") for r in lines)
assert len(lines) >= 8
print("L3 OK：日志 kind=%s，共 %d 行（无上限，文件持续追加）"
      % (sorted(kinds), len(lines)))

# L4 新战斗：battle id +1，文件重写
c2 = make_conn()
lines2 = read_lines()
assert lines2[0]["battle"] == bid1 + 1, (bid1, lines2[0]["battle"])
assert lines2[0]["seq"] == 1, lines2[0]
print("L4 OK：新战斗 battle id %s→%s，seq 从 1 重新开始"
      % (bid1, lines2[0]["battle"]))
print("ALL OK（L1-L4）")
