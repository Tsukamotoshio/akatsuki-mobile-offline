# -*- coding: utf-8 -*-
"""回退 quest 9017（装備按钮/抽卡引导教学）到"未接"——用户要求从引导开始重跑。

背景（2026-10-16）：用户要"完整把引导跑完"验证——9017 此前被服务器
trig 95172/95179 直接推完（抽卡界面遮罩卡死时的救急）。删掉后登入自愈
（_heal_9017：101 完成 + 9017 未接 + 未开始 → 推 95171）会重新下发引导，
用户可从头完整走一遍"引导 → 抽卡 → 自动推进 → 完成"。

用法：停服 → uv run python servers/dev_reset_q9017.py → 起服 → restart_client。
备份：save_state.json.bak_q9017
"""
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")


def main():
    st = json.load(open(SAVE, encoding="utf-8"))
    qs = st.get("quests") or {}
    q = qs.get("9017")
    if not q:
        print("9017 不在档——无需回退（登入自愈会重新下发）")
        return
    shutil.copyfile(SAVE, SAVE + ".bak_q9017")
    del qs["9017"]
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("已回退 9017（原 status=%s completed=%s）→ 未接状态（备份 .bak_q9017）"
          % (q.get("status"), q.get("completed_step")))
    print("起服后登入 → _heal_9017 自动推 95171 重新下发引导")


if __name__ == "__main__":
    main()
