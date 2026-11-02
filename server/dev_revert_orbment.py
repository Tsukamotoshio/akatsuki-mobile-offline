# -*- coding: utf-8 -*-
"""还原「提前开启 orbment」——删除被强制置完成的 quest 151（幂等）。

背景（2026-10-11）：
  主环 オーブメント 按钮的 1652 门控 = trigger 12017 = quest 151 完成。
  为了修"点击无反应"曾用 dev_unlock_orbment.py 把 151 置完成（提前开启）。
  用户决定改走**正式流程**：自己去依頼面板接 151《メゾン・イメルダ》の
  手配魔獣（受注条件已满足：quest 160 完成 + quest 41006 完成），走完流程
  后由游戏逻辑自然开启。本脚本把 151 恢复成"未接取"状态。

  151 的受注资格链（design trigger）：
    115100 浏览  = quest 160 完成
    115101 资格  = quest 160 完成 + trigger 115199（= quest 41006 完成）
    step2→step3  = trigger 115107（AVG 12002，客户端检查即过）
    完成报酬     = 1000151（经验 600 + 礼物盒 1000151）——由服务器完成流程发。

用法: uv run python servers/dev_revert_orbment.py
然后重启游戏服 + 客户端。
"""
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")
QID = 151


def main():
    st = json.load(open(SAVE, encoding="utf-8"))
    qs = st.get("quests") or {}
    cur = qs.get(str(QID))
    if not cur and ("q%d" % QID) not in st:
        print("quest 151 已是原始状态（未接取），无需处理")
        return
    shutil.copyfile(SAVE, SAVE + ".bak_revert_orbment")
    qs.pop(str(QID), None)
    st.pop("q%d" % QID, None)
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("已删除 quest 151（恢复未接取）——orbment 回到由正式流程开启"
          "（备份 .bak_revert_orbment）")


if __name__ == "__main__":
    main()
