"""开发档：解锁全部主菜单功能（一次性脚本）。

原理（终版表结构考证，2026-10-09）：
  客户端菜单按钮 = 按触发器前置条件显隐/可用，链条是：
    30xx（"打开面板 X"触发器）要求 120xx（"功能开放标记"触发器）通过；
    120xx 的条件是某个任务 Completed（CheckStatus==4）或某等级。
    30xx 未通过时点击会经 _triggerFailTriggerId=3001 弹 sysmsg 1046（未开放）。

  已考证的门槛任务：
    102 -> 抽卡(3002)          9004 -> 战斗训练(3003)
    156 -> 装备强化(3004)      204 -> 挑战(3005)
    264 -> 竞技场(3006)        151 -> 手帳+邮箱(3008/3009/3010)
    201 -> 电文+生产(3011/3012/3013，需 Lv13/20，开发档 Lv50 已过)

  本脚本把上述任务在存档里标成"已完成"（等价于原版玩家把这些任务打完），
  客户端下次登录同步任务表后，菜单按钮即可用。
  160 顺带正式完成（含报酬：经验+100、礼物盒 1000160）。

用法: uv run python servers/dev_unlock_menus.py
然后重启游戏服 + 客户端。
"""
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import design as D  # noqa: E402

SAVE = os.path.join(HERE, "save_state.json")

# 门槛任务 -> （解锁的功能，注释用）
GATES = {
    102: "抽卡",
    9004: "战斗训练",
    156: "装备强化",
    204: "挑战",
    264: "竞技场",
    151: "手帳+邮箱",
    201: "电文+生产",
}
# 顺带补上级联任务（151 的接取前置 41006 等，保持主线一致性）
EXTRA = {
    41006: "151 接取前置（序章战斗收尾）",
}


def main():
    shutil.copyfile(SAVE, SAVE + ".bak_unlock")
    st = json.load(open(SAVE, encoding="utf-8"))
    qs = st.setdefault("quests", {})

    for qid, what in list(GATES.items()) + list(EXTRA.items()):
        row = D.quest(qid) or {}
        sc = int(row.get("_stepCount") or 1)
        qs[str(qid)] = {"id": qid, "status": 4, "completed_step": sc,
                        "pending_step": 0, "pending_step_data": {}}
        st.pop("q%d" % qid, None)
        print("完成 %s -> %s" % (qid, what))

    # 160 正式完成 + 报酬（等价于走报告流程：经验 100 + 礼物盒 1000160）
    row = D.quest(160) or {}
    sc = int(row.get("_stepCount") or 7)
    qs["160"] = {"id": 160, "status": 4, "completed_step": sc,
                 "pending_step": 0, "pending_step_data": {}}
    st["player_xp"] = int(st.get("player_xp") or 0) + 100
    boxes = st.setdefault("pending_giftboxes", [])
    if 1000160 not in boxes:
        boxes.append(1000160)
    print("完成 160（含报酬：经验+100、礼物盒 1000160）")

    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("已写入 %s（备份 %s.bak_unlock）" % (SAVE, SAVE))


if __name__ == "__main__":
    main()
