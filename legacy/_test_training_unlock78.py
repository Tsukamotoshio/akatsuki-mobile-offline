# -*- coding: utf-8 -*-
"""战斗训练第7章/终章首关解锁（2026-10-21）回归。

user："第七章和终章的战斗训练没有解锁，我已完成对应任务。"
原设计：第7章首关 41702 接取条件 = quest 41639（第6章最后一关）完成；
终章首关 41802 = quest 41739（第7章最后一关）完成。存档里两关都没做，
章内所有关卡 Unstartable → 难度按钮锁死。
修法：只放开首关接取条件到主线（801 / 901），章内仍逐关解锁。
客户端 design_8 叠加由 tools/questfix/build_training_ch78_unlock.py 打补丁
（--check 验证）；本测试盯服务器 design_data 与 quest 行。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

with open(os.path.join(HERE, "design_data.json"), encoding="utf-8") as f:
    DD = json.load(f)

trig = DD["trigger"]
quest = DD["quest"]

# E1 首关接取条件 = 主线
assert int(trig["37007"]["_cQuestId"]) == 801, trig["37007"]
assert int(trig["37007"]["_cQuestCtype"]) == 1
assert int(trig["37007"]["_cQuestStatus"]) == 4
assert int(trig["380007"]["_cQuestId"]) == 901, trig["380007"]
assert int(trig["380007"]["_cQuestCtype"]) == 1
assert int(trig["380007"]["_cQuestStatus"]) == 4
print("E1 OK：37007→801 / 380007→901（requirement=完成，ctype=1）")

# E2 章节可见条件（browse）本来就是主线；确认没被改坏
assert int(trig[str(quest["41702"]["_triggerOnBrowse"])]["_cQuestId"]) == 801
assert int(trig[str(quest["41802"]["_triggerOnBrowse"])]["_cQuestId"]) == 901
print("E2 OK：41702 browse=801；41802 browse=901（章节可见不变）")

# E3 不能再退回旧条件（防重建 design_data 时丢 patch）
for tid, bad in (("37007", 41639), ("380007", 41739)):
    assert int(trig[tid]["_cQuestId"]) != bad, (tid, bad)
print("E3 OK：首关不再依赖上一章训练最终关")

print("ALL OK")
