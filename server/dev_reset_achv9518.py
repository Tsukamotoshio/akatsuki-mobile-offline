# -*- coding: utf-8 -*-
"""把新人訓練 18「シナリオ【序章】完了」(achv 9518) 的**受取**状态回退。

⚠️ 2026-10-16 下午：用户更正"说错了，是 16"——本脚本的 9518 回退已由
   dev_reset_achv9516.py 撤销（9518 恢复已受取）；保留此脚本仅作历史参考，
   不要再执行（除非用户明确要求退 18）。

背景（2026-10-16 用户要求："新人训练18进度回退一下，没测试呢"）：
  9518 =「18 シナリオ【序章】完了」，奖励 = 物品 1125「グレンみっしぃの
  推薦状」×10（指名召集用）。用户正在测指名召集みっしぃ，要重新领这份奖励。
  现状：achieved（达成）+ 已受取（achv_rewarded 里）。
  回退 = 从 achv_rewarded 移除（**保留达成**，避免与 sync_tutorial 的
  补授逻辑打架：序章 quest 107 已完成、达成会被自动补回，受取不会）——
  之后在 新人訓練面板/実績页会重新出现「受取」按钮，可再领。

⚠️ 保留达成状态是有意为之：quest 107 已完成，若把达成也清掉，
  sync_tutorial（编成保存/任务完成时调用）会立刻静默补授回来。
  若用户真要"达成也回退"，需另行处理（目前无重触发条件）。

用法（先停服，再跑，再起服 + restart_client——用户在线时等发话）：
    uv run python servers/dev_reset_achv9518.py
"""
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")


def main():
    st = json.load(open(SAVE, encoding="utf-8"))
    rw = st.get("achv_rewarded") or []
    acc = st.get("achievements") or {}
    print("现状：9518 achieved=%s, rewarded=%s"
          % ("9518" in acc, 9518 in rw))
    if 9518 not in rw:
        print("9518 已是未受取状态，无需处理")
        return
    shutil.copyfile(SAVE, SAVE + ".bak_achv9518")
    st["achv_rewarded"] = [i for i in rw if int(i) != 9518]
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("已回退：9518 从 achv_rewarded 移除（达成保留）"
          "（备份 .bak_achv9518）")
    print("重启后：新人訓練面板/実績页会出现「18 シナリオ【序章】完了」"
          "的受取按钮，可再领 物品1125×10（グレンみっしぃ推薦状）")


if __name__ == "__main__":
    main()
