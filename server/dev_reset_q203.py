# -*- coding: utf-8 -*-
"""把 quest 203 回退到"第 5 步进行中"（完整重走水路段：两场剧情战都能打）。

背景（2026-10-16）：
  用户 2026-10-15 晚实玩到第 6 步时卡住（"要进地下水路时点了没反应"）——
  第 5/6 步的进行中场景此前被白名单挡住，两场剧情战（60201/60202，强化
  猟兵）整段被跳过。现已实装修复（quests.py）：
    步5 点 52305（王都地下水路・東区画）→ 50033 = AVG 20041 → 尾 60201
    （战1）→ 战后 120310（AVG 20042 + 进第 6 步）→ 尾 60202（战2 强化猟兵）
    → 战后 120311（AVG 20043 + 进第 7 步）→ 尾链 20044/29024 回城。

  用户偏好"正式流程"——把 203 放回第 5 步进行中可完整重打两场剧情战；
  保持当前第 6 步则只会补打战2（人质场景）。

用法: uv run python servers/dev_reset_q203.py
然后重启游戏服 + 客户端（用户在线时先问）。
"""
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")


def main():
    st = json.load(open(SAVE, encoding="utf-8"))
    qs = st.get("quests") or {}
    q = qs.get("203")
    if not q:
        print("quest 203 不存在，无需处理")
        return
    if (int(q.get("pending_step") or 0) == 5
            and int(q.get("completed_step") or 0) == 4):
        print("203 已是第 5 步进行中，无需处理")
        return
    shutil.copyfile(SAVE, SAVE + ".bak_q203")
    qs["203"] = {"id": 203, "status": 3, "completed_step": 4,
                 "pending_step": 5, "pending_step_data": {}}
    st.pop("q203", None)
    # 进行中场景重播账本（防连点冷却）也清掉，保证重开时能再推 50033
    qd = st.get("quests") or {}
    _q = qd.get("203")
    if isinstance(_q, dict):
        _q.pop("pending_scene_fired", None)
        _q.pop("pending_scene_at", None)
        _q.pop("check_fired", None)
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("已回退 203 -> 第 5 步进行中（completed=4, pending=5）"
          "（备份 .bak_q203）——重启后点地下水路光点 = 播人质前剧情 + 两场战斗")


if __name__ == "__main__":
    main()
