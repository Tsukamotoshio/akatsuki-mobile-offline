# -*- coding: utf-8 -*-
"""把 20520 / 354 / 356 重置成"未接取"（2026-10-18 用户委托）。

用户实报：
  * 20520《リジョンフード》の依頼(1)：第 1 步没播任何东西就被跳过；
  * 354 エルモ温泉の魔獣退治 / 356 (2)：没跳战斗就直接完成。
修复已进代码；这两个任务要让用户从头亲玩，所以把任务记录整个删掉。

⚠️ 必须在服务器**停止**时运行（存档是 json，服务器运行中会被覆盖）。

用法（stageA\\servers 下）：
    uv run --offline python dev_reset_20520_354_356.py
"""
import json
import os
import shutil
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")

RESET_QUESTS = (20520, 354, 356)
# 这些 trigger 只是"该任务步骤机"的点火/推进记录，删任务时一并清掉，
# 保证重接后场景能再播（其余任务的记录不动）。
CLEAR_TRIGGERS = {
    25020, 25420, 29009, 29010,           # 20520：AVG 24037/24038 + 推进
    50920,                                 # 20520 步1 光点判定（客户端自查用）
    50087, 50088, 60352,                   # 354 战前 AVG / 战斗
    135428, 135429, 135430, 135431,
    135432, 135433, 135434, 135407,        # 354 步1/2 相关
    135627, 135628, 135629, 60353,         # 356 战前 AVG / 战斗
    135606,
}


def main():
    with open(SAVE, encoding="utf-8") as f:
        data = json.load(f)
    quests = data.get("quests") or {}
    removed = []
    for qid in RESET_QUESTS:
        if str(qid) in quests:
            removed.append(quests.pop(str(qid)))
    # q<id> 草稿态（step/kills/arts/craft）不在 SAVE_KEYS 里，但保险起见也清
    for qid in RESET_QUESTS:
        data.pop("q%s" % qid, None)
    # 已播场景名单
    ft = data.get("fired_interact_triggers") or []
    before = len(ft)
    kept = [x for x in ft if int(x) not in CLEAR_TRIGGERS]
    data["fired_interact_triggers"] = kept
    # 任务报酬礼盒的"已发"标记也清掉，重玩时能再领一次（这三条是
    # _triggerOnReward 的礼盒：20520=1020520 / 354=1000354 / 356=1000356）。
    GIFT_KEYS = ("1020520:1020520", "1000354:1000354", "1000356:1000356")
    gt = data.get("granted_giftbox_triggers") or []
    kept_g = [x for x in gt if x not in GIFT_KEYS]
    data["granted_giftbox_triggers"] = kept_g
    # 旧的"奖励已提前发放"跳过标记（本档没有，保险）
    paid = data.get("quest_reward_paid") or []
    data["quest_reward_paid"] = [x for x in paid
                                 if int(x) not in RESET_QUESTS]
    # 训练掉落补发标记不动。
    bak = SAVE + ".bak_reset_q20520_354_356_%s" % time.strftime("%Y%m%d_%H%M%S")
    shutil.copy2(SAVE, bak)
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("备份:", bak)
    print("删除任务:", [r.get("id") for r in removed] or "(无)")
    print("fired_interact_triggers: %d -> %d（清掉 %d）"
          % (before, len(kept), before - len(kept)))
    print("完成：20520 / 354 / 356 已回到未接状态")


if __name__ == "__main__":
    main()
