# -*- coding: utf-8 -*-
"""wa149 自测：战斗日志人话化 + 多选筛选。

F1 Order→名字/号位、技能名、状态效果（爆雷符延迟伤害 STR×50）
F2 内部同步（属性/旗标/观察面板）默认作为 debug 类别隐藏
F3 多选筛选：关掉行动、打开伤害；再打开 debug
"""
import io
import json
import os
import sys
import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["AKATSUKI_BATTLE_LOG"] = os.path.join(
    HERE, "_tmp_battle_log_test.jsonl")
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools", "studio"))
import battle_log_tab as T  # noqa: E402

recs = [
    {"seq": 1, "ts": "10:00:00", "kind": "battle", "battle": 1,
     "text": "═══ 战斗开始 · 测试 ═══"},
    {"seq": 2, "ts": "10:00:00", "kind": "battle", "battle": 1,
     "text": "我方先发：Order0 制服・リーシャ(62112)"},
    {"seq": 3, "ts": "10:00:00", "kind": "battle", "battle": 1,
     "text": "敌方：Order1 リィン・シュバルツァー(800672) HP1500000"},
    {"seq": 4, "ts": "10:00:01", "kind": "action", "battle": 1,
     "text": "制服・リーシャ（Order0）使用「技能 8076」（8076）→ 目标："
             "リィン・シュバルツァー（Order1）"},
    {"seq": 5, "ts": "10:00:02", "kind": "damage", "battle": 1,
     "text": "制服・リーシャ → リィン・シュバルツァー：造成 100 伤害"},
    {"seq": 6, "ts": "10:00:02", "kind": "status", "battle": 1,
     "text": "[状态] 敌方 Order 1 获得 11162（case 1078，6 回合，图标/池已推）"},
    {"seq": 7, "ts": "10:00:02", "kind": "status", "battle": 1,
     "text": "[状态] Order 0 属性同步：attr 6 -> 6936 (flat 0 / pct 25%)"},
]
with io.open(T.LOG_FILE, "w", encoding="utf-8", newline="\n") as f:
    for r in recs:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")

root = tk.Tk()
root.withdraw()
tab = T.BattleLogTab(root)
tab.POLL_MS = 100000
tab._read_new()
body = tab.text.get("1.0", "end")
assert "制服・リーシャ（我方1号位）" in body, body
assert "リィン・シュバルツァー（敌方1号位）" in body, body
assert "爆雷符・SP 固定伤害（STR×50）" in body, body
assert "属性同步" not in body, "debug 默认应隐藏"
print("F1 OK：Order→名字/号位、技能名、状态效果已人话化")

tab.var_kind["damage"].set(True)
tab.var_kind["action"].set(False)
tab._rebuild()
body = tab.text.get("1.0", "end")
assert "造成 100 伤害" in body
assert "使用「通常攻击」" not in body
print("F2 OK：多选筛选（伤害显示/行动隐藏）")

tab.var_kind["debug"].set(True)
tab._rebuild()
assert "属性同步" in tab.text.get("1.0", "end")
print("F3 OK：内部同步类别可单独打开")
print("ALL OK（F1-F3）")
root.destroy()
