# -*- coding: utf-8 -*-
"""新人訓練链回退：16/17 完全归零；18/19 退受取（用户 2026-10-16 要求
"把19，18，17的进度都归0，并且把档回到16未完成的时候"）。

处理（服务器停服时跑）：
  9516「16 指名召集みっしぃ5回」：achievements 移除 + achv_rewarded 移除
        + cum_gacha_mishi 归 0   —— 他再指名召集 ×5 可重新做出（0→100%）。
  9517「17 みっしぃ使用し訓練5回」：同上 + cum_train_mishi 归 0。
  9518「18 序章完了」/ 9519「19 総戦力2000」：**只退受取**。
        ⚠️ 这两个的达成退不掉——条件早已恒满足（序章 quest107 已完成、
        分队战力早破 2000），登录 sync_tutorial/sync_progress 会立刻
        **静默补回达成**（原版里这种进度的号也必然是已达成）。退受取后
        它们在面板里变成「達成 100% + 受取」——他走到时能再点受取（复测发奖）。
  最终面板链 = 16(0%) → 17(0%) → 18(受取) → 19(受取) → 20(0%，配合 ③⁷⁷d
  大陆移動钩子，进入リベル即完成)。

用法（先停服，再跑，再起服 + restart_client）：
    uv run python servers/dev_reset_chain16_19.py
"""
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")

FULL = (9516, 9517)      # 达成+受取+计数 全归零
UNCLAIM = (9518, 9519)   # 只退受取（达成退不掉，见文件头）


def main():
    st = json.load(open(SAVE, encoding="utf-8"))
    acc = st.get("achievements") or {}
    rw = st.get("achv_rewarded") or []
    cum = st.setdefault("achv_cum", {})
    print("现状：achieved=%s | rewarded=%s | cum_gacha_mishi=%s | "
          "cum_train_mishi=%s"
          % ([i for i in (9516, 9517, 9518, 9519) if str(i) in acc],
             [i for i in (9516, 9517, 9518, 9519) if i in rw],
             cum.get("cum_gacha_mishi"), cum.get("cum_train_mishi")))
    shutil.copyfile(SAVE, SAVE + ".bak_chain1619")

    for aid in FULL:
        acc.pop(str(aid), None)
        while aid in rw:
            rw.remove(aid)
    cum["cum_gacha_mishi"] = 0
    cum["cum_train_mishi"] = 0
    for aid in UNCLAIM:
        while aid in rw:
            rw.remove(aid)

    st["achv_rewarded"] = rw
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("已写入（备份 .bak_chain1619）：")
    print("  16/17 = 未达成 + 未受取 + 计数 0（可重新做出）")
    print("  18/19 = 达成保留 + 受取已退（面板会显示「達成 + 受取」）")
    print("  面板链：16(0%%) → 17(0%%) → 18(受取) → 19(受取) → 20(0%%)")


if __name__ == "__main__":
    main()
