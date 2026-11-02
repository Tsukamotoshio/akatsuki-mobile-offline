# -*- coding: utf-8 -*-
"""把 quest 151 回退到"第 2 步进行中"（公寓入口可再点，触发魔獣战）。

背景（2026-10-11 中午）：
  用户点公寓入口（115103）时服务器把 step2 直接完成/推到"待报告"，但
  "进本打魔獣"没有发生（战斗触发器不在 design 表——客户端内嵌数据驱动）。
  现已实装 _q151_start_battle（quests.py）：第 2 步点 115103 = 开剧情战
  （スペリオルヤ・カー role 106024 / scene 221 / trigger_id 60151），打完
  由 after_story_battle 走 STORY_BATTLE_CHECK 通用路径补推 115107（AVG
  12002 + step3"報告しよう！"）。

  本脚本把 151 放回"第 2 步进行中"（status=3, completed=1, pending=2），
  让用户重新走到公寓入口开战。

用法: uv run python servers/dev_reset_q151.py
然后重启游戏服 + 客户端。
"""
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")


def main():
    st = json.load(open(SAVE, encoding="utf-8"))
    qs = st.get("quests") or {}
    q = qs.get("151")
    if not q:
        print("quest 151 不存在，无需处理")
        return
    if (int(q.get("completed_step") or 0) == 1
            and int(q.get("pending_step") or 0) == 2):
        print("151 已是第 2 步进行中，无需处理")
        return
    shutil.copyfile(SAVE, SAVE + ".bak_q151")
    qs["151"] = {"id": 151, "status": 3, "completed_step": 1,
                 "pending_step": 2, "pending_step_data": {}}
    st.pop("q151", None)
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("已回退 151 -> 第 2 步进行中（completed=1, pending=2）"
          "（备份 .bak_q151）——重启后点公寓入口 = 开魔獣战")


if __name__ == "__main__":
    main()
