# -*- coding: utf-8 -*-
"""解锁主环「オーブメント」按钮（一次性脚本，幂等）。

原理（2026-10-11 客户端考证）：
  Button_Orbment（panel_main_menubtn 的 _Sub/_Inventory 下）挂 1652 门控组件，
  组件 raw@16=1652、raw@28=条件 trigger id=12017；
  design trigger 12017 条件 = _cQuestId=151 / _cQuestStatus=4
  （quest 151《メゾン・イメルダ》の手配魔獣，序章依頼）。
  同一 trigger 也挂在 panel_charinfo 的 Button_3Orbment 上，语义一致。

  与 dev_unlock_menus.py 同思路：门槛任务"等价于玩家打完"。151 的接取前置
  41006 已在正式流程完成；本脚本只把 151 标成完成，不动其它任务/奖励。

用法: uv run python servers/dev_unlock_orbment.py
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
QID = 151


def main():
    st = json.load(open(SAVE, encoding="utf-8"))
    qs = st.setdefault("quests", {})
    cur = qs.get(str(QID))
    if cur and cur.get("status") == 4:
        print("quest 151 已完成，无需处理")
        return
    shutil.copyfile(SAVE, SAVE + ".bak_unlock_orbment")
    row = D.quest(QID) or {}
    sc = int(row.get("_stepCount") or 1)
    qs[str(QID)] = {"id": QID, "status": 4, "completed_step": sc,
                    "pending_step": 0, "pending_step_data": {}}
    st.pop("q%d" % QID, None)
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("已置 quest 151《メゾン・イメルダ》の手配魔獣 完成"
          " -> 12017（オーブメント开放）满足（备份 .bak_unlock_orbment）")


if __name__ == "__main__":
    main()
