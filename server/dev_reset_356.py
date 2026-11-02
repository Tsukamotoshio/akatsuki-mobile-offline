# -*- coding: utf-8 -*-
"""把 356 エルモ温泉の魔獣退治(2) 重置成"未接取"（2026-10-18 用户委托）。

用户实拍：
  * 点任务寻路、人还没进エルモ就播了战前 AVG；
  * 战斗胜利后再次寻路，在战后收尾 AVG 窗口里又触发了一遍第一步场景，
    到地点后再进一次战斗。
修复已进代码（world event 推迟到进街、post_battle_guard）；本脚本把
356 从头清掉，让用户重新亲玩。

⚠️ 必须在服务器**停止**时运行。
用法（stageA\\servers 下）：
    uv run --offline python dev_reset_356.py
"""
import json
import os
import shutil
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")
QID = 356
CLEAR_TRIGGERS = {135627, 135628, 135629, 135606, 60353}
GIFT_KEYS = ("1000356:1000356",)


def main():
    with open(SAVE, encoding="utf-8") as f:
        data = json.load(f)
    quests = data.get("quests") or {}
    removed = quests.pop(str(QID), None)
    data.pop("q%s" % QID, None)
    ft = data.get("fired_interact_triggers") or []
    before = len(ft)
    kept = [x for x in ft if int(x) not in CLEAR_TRIGGERS]
    data["fired_interact_triggers"] = kept
    gt = data.get("granted_giftbox_triggers") or []
    data["granted_giftbox_triggers"] = [x for x in gt if x not in GIFT_KEYS]
    paid = data.get("quest_reward_paid") or []
    data["quest_reward_paid"] = [x for x in paid if int(x) != QID]
    pb = data.get("post_battle_guard")
    if isinstance(pb, dict):
        pb.pop(str(QID), None)
    bak = SAVE + ".bak_reset_q356_%s" % time.strftime("%Y%m%d_%H%M%S")
    shutil.copy2(SAVE, bak)
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("备份:", bak)
    print("删除任务 356:", "是" if removed else "(本来就不在)")
    print("fired_interact_triggers: %d -> %d（清掉 %d）"
          % (before, len(kept), before - len(kept)))
    print("完成：356 已回到未接状态")


if __name__ == "__main__":
    main()
