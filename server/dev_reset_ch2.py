# -*- coding: utf-8 -*-
"""用户要求（2026-10-16 深夜）的存档重置——停服时执行：

1. **新人訓練16「指名召集みっしぃ 5回達成」（achv 9516 = cum_gacha_mishi）**
   重置回未完成：cum_gacha_mishi → 0。（9516 不在 achv_rewarded，无需清领奖。）
   ——他此前抽卡顺带涨到 8，被误算完成（语义应是"指名召集"，待后续批次）。
2. **主线重置回女王诞辰2**：删 quests[202]/[203]/[204]
   （202=女王生誕祭の支援(2) 重新可接；203 步6 进行中、204 已完成一并回退）。
   201（女王生誕祭(1)）保留完成。
3. **支线重置回同时期（"屋根那些"）**：删 quests[251/252/253/254/257/259/260]
   （2 章期 Lv10-15 支线批；255/256 此前已删）。258 未做过、262/263 未接过，不动。

备份：save_state.json.bak_reset_ch2。
用法：停服 → uv run python servers/dev_reset_ch2.py → 起服 → restart_client。
"""
import io
import json
import os
import shutil
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")

QUESTS_DEL = [202, 203, 204, 251, 252, 253, 254, 257, 259, 260]


def main():
    st = json.load(open(SAVE, encoding="utf-8"))
    shutil.copyfile(SAVE, SAVE + ".bak_reset_ch2")

    cum = st.setdefault("achv_cum", {})
    old = cum.get("cum_gacha_mishi")
    cum["cum_gacha_mishi"] = 0
    print("cum_gacha_mishi: %s -> 0（9516 回未完成）" % old)

    qs = st.get("quests") or {}
    for qid in QUESTS_DEL:
        k = str(qid)
        if k in qs:
            q = qs.pop(k)
            print("删除 quest %s（原 status=%s completed=%s）" % (
                k, q.get("status"), q.get("completed_step")))
        else:
            print("quest %s 不在档（跳过）" % k)

    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("完成。备份 = %s.bak_reset_ch2" % SAVE)
    print("起服后：公会/街道浏览 202 应可重新接取；支线随进度重新出现。")


if __name__ == "__main__":
    main()
