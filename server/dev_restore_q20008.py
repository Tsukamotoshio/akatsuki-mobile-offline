# -*- coding: utf-8 -*-
"""把毎日討伐 20008【太陽の砦・中級】恢复成**进行中第 1 步**（0/7）。

背景（2026-10-18 用户实报）：通关 5071 时只击破了 1/7 只 100246，
旧 finish_daily_for_section 无条件 complete_step → 20008 被完成。
修复后（quests._finish_mob_step 按 _cQuestMob 计数推进）。

⚠️ 不能只删任务条目：7108 的接取窗口是 **Lv24-27**（cmp2=2），玩家
现在 Lv29 已超出窗口，删掉后客户端 GetStatus 会算成 Unstartable，任务
彻底消失。服务器任务表里有条目时客户端优先用它
（QuestUtil.GetStatusWithoutTriggerCheck），所以直接把 20008 写成
status=3 / pending_step=1（0/7），无视窗口重新可玩。

注意：2026-10-18 12:15 的完成已经发过奖励；重打完成会再发一次
（EXP/礼盒）。用户明确要求"还回来"，按用户要求处理。

用法（**必须在服务器停止时**跑）：
    uv run --offline python servers/dev_restore_q20008.py
然后重启游戏服 + 客户端。
"""
import json
import os
import shutil
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")


def main():
    with open(SAVE, encoding="utf-8") as f:
        st = json.load(f)
    qs = st.setdefault("quests", {})
    q = qs.get("20008")
    bak = SAVE + ".bak_q20008_restore_" + time.strftime("%Y%m%d_%H%M%S")
    shutil.copyfile(SAVE, bak)
    print("备份:", os.path.basename(bak))
    print("修改前:", json.dumps(q, ensure_ascii=False))
    qs["20008"] = {"id": 20008, "status": 3, "completed_step": 0,
                   "pending_step": 1, "pending_step_data": {}}
    st.pop("q20008", None)
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("已把 20008 设为进行中第 1 步（0/7）——重启客户端后可直接玩")


if __name__ == "__main__":
    main()
