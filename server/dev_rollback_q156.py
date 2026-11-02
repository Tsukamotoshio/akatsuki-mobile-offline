# -*- coding: utf-8 -*-
"""quest 156「未認可店舗の調査協力」回退到"接取之前"（2026-10-12，用户点名）。

回退内容：
  - quests["156"] + 六店铺子任务 25101-25106 删除（= 未受注；依頼面板里
    156 重新显示为可受注，重新接取后 step1 重走）
  - fired_interact_triggers 清掉 156 链的**场景只播一次**记录：
    115600-115699 段（店铺 AVG 115632+k / 报告 115659 等）+ 22115（六店齐收尾）。
    不清的话重玩时那些 AVG 会被"已播过"判定吞掉（现象=点了光点没剧情）。
  - 若中途已完成过某些店铺：子任务删除即可；q156_ensure_shops 在重新进
    step2 时会自动重接六个子任务（自愈挂点），无需手工。
  - 不动：经验/等级/货币/礼盒（未完成的链路本就没发这些；防连锁）。
幂等可重复跑；备份 save_state.json.bak_q156（已存在则不覆盖）。

⚠️ 必须在**停服**后运行（运行中的服务器会用内存态覆盖它）。
"""
import io
import json
import os
import shutil
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
P = os.path.join(HERE, "save_state.json")
BAK = P + ".bak_q156"

with open(P, encoding="utf-8") as f:
    d = json.load(f)

if not os.path.exists(BAK):
    shutil.copy2(P, BAK)
    print("已备份:", BAK)

changed = []

q = d.get("quests") or {}
main = q.pop("156", None)
if main:
    changed.append("quests[156] 删除（原样: %s）" % json.dumps(main, ensure_ascii=False))
for sq in range(25101, 25107):
    s = q.pop(str(sq), None)
    if s:
        changed.append("quests[%d] 删除" % sq)

ft = d.get("fired_interact_triggers")
if isinstance(ft, list):
    left = [t for t in ft if not (str(t).isdigit()
                                  and (115600 <= int(t) <= 115699
                                       or int(t) == 22115))]
    if len(left) != len(ft):
        d["fired_interact_triggers"] = left
        changed.append("fired_interact_triggers 清 156 链场景记录 %d 条：%s"
                       % (len(ft) - len(left),
                          [t for t in ft if t not in left]))

with io.open(P, "w", encoding="utf-8") as f:
    json.dump(d, f, ensure_ascii=False, separators=(",", ":"))

if changed:
    for c in changed:
        print(" -", c)
    print("OK：quest 156 已回到接取之前（可重新受注）")
else:
    print("（无变化——可能已经是未接取状态）")
