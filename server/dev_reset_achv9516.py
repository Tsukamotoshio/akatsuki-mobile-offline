# -*- coding: utf-8 -*-
"""回退新人訓練16（achv 9516「指名召集みっしぃ 5回達成」）+ 撤销对 18 的误回退。

背景（2026-10-16 下午）：用户先要求"新人训练18进度回退"，随即更正：
  "说错了，新人训练16进度回退"。
  9516 现状 = 已达成（01:05:39 计数修复后实机过）+ 未受取；计数器
  achv_cum.cum_gacha_mishi 已被 dev_reset_ch2（#68）清零。
  回退 = 从 achievements 移除 9516：计数 0 < 5 → 登录 sync_progress 不会
  自动补授；他再抽 5 次みっしぃ → bump → sync_progress 越过阈值 →
  实机触发「達成」+ 达成率 0→100%（复测 #61 计数修复后的完整链路）。
  ⚠️ 9516 不在 achv_rewarded（无领奖状态要清）。
  同时把 9518 放回 achv_rewarded（撤销上午误做的"受取回退"→18 恢复原状）。

用法（先停服，再跑，再起服 + restart_client）：
    uv run python servers/dev_reset_achv9516.py
"""
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")


def main():
    st = json.load(open(SAVE, encoding="utf-8"))
    acc = st.get("achievements") or {}
    rw = st.get("achv_rewarded") or []
    cum = st.get("achv_cum") or {}
    print("现状：9516 achieved=%s rewarded=%s | 9518 rewarded=%s | "
          "cum_gacha_mishi=%s"
          % ("9516" in acc, 9516 in rw, 9518 in rw,
             cum.get("cum_gacha_mishi")))
    changed = False
    shutil.copyfile(SAVE, SAVE + ".bak_achv9516")

    # ① 9516 达成回退
    if "9516" in acc:
        acc.pop("9516")
        print("已回退：9516 从 achievements 移除（再抽 5 次みっしぃ可重新达成）")
        changed = True
    else:
        print("9516 已是未达成状态")

    # 计数器确保为 0（#68 已清零；防呆）
    if int(cum.get("cum_gacha_mishi") or 0) != 0:
        print("cum_gacha_mishi: %s -> 0" % cum.get("cum_gacha_mishi"))
        cum["cum_gacha_mishi"] = 0
        st["achv_cum"] = cum
        changed = True

    # ② 撤销 9518 受取回退（放回 achv_rewarded）
    if 9518 not in rw:
        try:
            pos = rw.index(3382) + 1        # 原位置：3382 与 9511 之间
        except ValueError:
            pos = len(rw)
        rw.insert(pos, 9518)
        st["achv_rewarded"] = rw
        print("已恢复：9518 放回 achv_rewarded（受取状态复原）")
        changed = True
    else:
        print("9518 已是已受取状态（无需恢复）")

    if changed:
        with open(SAVE, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1)
        print("已写入（备份 .bak_achv9516）")
    else:
        print("无改动")


if __name__ == "__main__":
    main()
