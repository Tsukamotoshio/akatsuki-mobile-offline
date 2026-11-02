# -*- coding: utf-8 -*-
"""10501（東ボース街道 探索）回退到"任务前"状态（2026-10-11 初版；2026-10-12
用户再点："存档从东柏斯街道任务前开始"）。

回退内容：
  - quests["10501"] 删除（= 未接取；探索地列表点击后重新走 start→进本→摸球）
  - pending_giftboxes / pending_exp 里移除 1010501 相关项（老格式清理，幂等）
  - granted_giftbox_triggers 里移除 "*:1010501" 幂等键
    （不然重新通关时礼盒会被幂等挡掉；当前存档该键为空，防将来重跑）
  - dgn_cleared 移除 1002（東ボース街道 section —— 列表重新显示未通关；
    成就计数不动（achievements 里已有进度不回退），与"只回任务"口径一致）
  - conn.state 的 explore_qid / dungeon_section / dungeon_instance /
    dungeon_floor_idx 清掉（下次进本从第 1 层开始）
  - 不动：经验/等级/货币（防连锁）；last_city/last_map（人还在ボース市 301）
幂等可重复跑；备份 save_state.json.bak_rollback10501（已存在则不覆盖）。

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
BAK = P + ".bak_rollback10501"

with open(P, encoding="utf-8") as f:
    d = json.load(f)

if not os.path.exists(BAK):
    shutil.copy2(P, BAK)
    print("已备份:", BAK)

changed = []

q = (d.get("quests") or {}).pop("10501", None)
if q:
    changed.append("quests[10501] 删除（原样: %s）" % json.dumps(q, ensure_ascii=False))

pg = d.get("pending_giftboxes")
if isinstance(pg, list) and 1010501 in pg:
    pg.remove(1010501)
    changed.append("pending_giftboxes 移除 1010501")

gt = d.get("granted_giftbox_triggers")
if isinstance(gt, list):
    left = [k for k in gt if not str(k).endswith(":1010501")]
    if len(left) != len(gt):
        d["granted_giftbox_triggers"] = left
        changed.append("granted_giftbox_triggers 移除 *:1010501（%d 条）"
                       % (len(gt) - len(left)))

dc = d.get("dgn_cleared")
if isinstance(dc, list) and 1002 in dc:
    dc.remove(1002)
    changed.append("dgn_cleared 移除 1002（東ボース街道重新显示未通关）")

pe = d.get("pending_exp")
if isinstance(pe, dict):
    if "10501" in pe:
        pe.pop("10501")
        changed.append("pending_exp 移除 10501")
    if "1010501" in pe:
        pe.pop("1010501")
        changed.append("pending_exp 移除 1010501")
elif isinstance(pe, list) and 1010501 in pe:
    pe.remove(1010501)
    changed.append("pending_exp(list) 移除 1010501")

for k in ("explore_qid", "dungeon_section", "dungeon_instance",
          "dungeon_floor_idx"):
    if k in d:
        v = d.pop(k)
        changed.append("%s 清理（%s）" % (k, v))

with io.open(P, "w", encoding="utf-8") as f:
    json.dump(d, f, ensure_ascii=False, separators=(",", ":"))

if changed:
    for c in changed:
        print(" -", c)
    print("OK：10501 已回到未接取状态（任务前）")
else:
    print("（无变化——可能已经是未接取状态）")
