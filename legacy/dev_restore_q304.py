# -*- coding: utf-8 -*-
"""把主线 quest 304 回退到"没接这个任务之前"（2026-10-18 用户要求）。

背景：304 步3→4 的完成场景重复补播（130428/130429 是同一 (quest,step) 的
兄弟场景，AVG 尾触发器同为 130432），客户端 OnAvgPlayComplete 判重复后
直接 return、不走 OnAvgFinish → 剧情面板永久卡死。修复见
quests._fire_done_scene_without_plate（同一步任一候选已播 → 不再补播）。

本脚本（**必须在服务器停止时**跑）：
  * 删除 quests["304"]（客户端 GetStatus 回到 _triggerOnQualify 130401
    现算 = 重新可接；前置 303 已完成）；
  * 删除 q304 草稿状态；
  * 把 fired_interact_triggers 里属于 quest 304 的完成场景记录清掉
    （否则重玩时 _fire_done_scene_without_plate 会以为已经播过）。
不做：整档回滚（会连带丢掉 11:56 之后的其它进度）。

用法：
    uv run --offline python servers/dev_restore_q304.py
然后重启游戏服 + 客户端（客户端必须重开，清掉卡住的 AVG 面板）。
"""
import json
import os
import shutil
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")
DESIGN = os.path.join(HERE, "design_data.json")


def main():
    with open(SAVE, encoding="utf-8") as f:
        st = json.load(f)
    qs = st.get("quests") or {}
    if "304" not in qs:
        print("quest 304 不在任务表里（已是未接取/已回退），无需处理")
        return
    with open(DESIGN, encoding="utf-8") as f:
        trig = (json.load(f).get("trigger") or {})
    q304_triggers = set()
    for k, t in trig.items():
        try:
            if int(t.get("_cQuestId") or 0) == 304 or \
                    int(t.get("_aQuestId") or 0) == 304:
                q304_triggers.add(int(k))
        except (TypeError, ValueError):
            continue
    bak = SAVE + ".bak_q304_restore_" + time.strftime("%Y%m%d_%H%M%S")
    shutil.copyfile(SAVE, bak)
    print("备份:", os.path.basename(bak))
    print("删除前:", json.dumps(qs.get("304"), ensure_ascii=False))
    qs.pop("304", None)
    st.pop("q304", None)
    fired = st.get("fired_interact_triggers") or []
    kept = []
    removed = []
    for tid in fired:
        try:
            if int(tid) in q304_triggers:
                removed.append(int(tid))
                continue
        except (TypeError, ValueError):
            pass
        kept.append(tid)
    if removed:
        st["fired_interact_triggers"] = kept
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("已移除 quest 304；清理 304 场景记账:", removed)
    print("重启客户端后，主线 304 重新可接（303 已完成）")


if __name__ == "__main__":
    main()
