# -*- coding: utf-8 -*-
"""把玩家位置改回クロスベル市（last_city/last_map = 101/101）。

背景（2026-10-11 中午）：
  用户被 104 的剧情带到ボース市（リーベル 301）后，回退 104 → 回程手段
  （飞行船自由移动 = trigger 12011 = quest 201 完成门控）未解锁 → 回不去。
  登录 Sync（S_EXPLORATION cmd16）读 last_city/last_map 决定进场城市，
  战斗回城（battle._send_back_to_city）也走同一对字段——改它即可送回去。

用法: uv run python servers/dev_back_to_crossbell.py
然后重启游戏服 + 客户端（登录即回クロスベル市）。
"""
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")


def main():
    st = json.load(open(SAVE, encoding="utf-8"))
    if int(st.get("last_city") or 101) == 101 and int(st.get("last_map") or 101) == 101:
        print("已在クロスベル（101/101），无需处理")
        return
    shutil.copyfile(SAVE, SAVE + ".bak_backcity")
    st["last_city"] = 101
    st["last_map"] = 101
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("已改回クロスベル（last_city/last_map=101/101）"
          "（备份 .bak_backcity）——重启后登录即回クロスベル市")


if __name__ == "__main__":
    main()
