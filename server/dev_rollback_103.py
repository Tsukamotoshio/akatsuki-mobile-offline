# -*- coding: utf-8 -*-
"""回退 103《詐欺事件の調査（1）》到"协会报告之前"，并删除 104《（2）》。

背景（2026-10-11 中午）：
  11:38-11:40 用户完成 103 的最终报告（第 6 步"報告しよう！"）时遇到
  "剧情动画重复播放并卡住"；随后 11:42-12:03 又接了 104《詐欺事件の調査（2）》
  并推进到第 4 步。用户要求把存档退回"协会报告之前"重做。

目标状态：
  - 103: status=3, completed_step=5（= complete_step(5) 的窗口形态，
    第 6 步 "報告しよう！" 未完成 → 依頼列表会重新出现"报告"）
  - 104: 删除（103 完成后才接取的后续；退回后一并取消）
  - pending_giftboxes 撤销 1000103（103 完成礼盒；重做报告时会再发）
  - player_xp 不动（重做会再 +300；避免等级回退连锁，多给无碍）

用法: uv run python servers/dev_rollback_103.py
然后重启游戏服 + 客户端。
"""
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")


def main():
    st = json.load(open(SAVE, encoding="utf-8"))
    qs = st.get("quests") or {}
    q103 = qs.get("103")
    if not q103:
        print("quest 103 不存在，无需处理")
        return
    if q103.get("status") == 3 and int(q103.get("completed_step") or 0) == 5:
        print("103 已是待报告状态，无需处理")
        return
    shutil.copyfile(SAVE, SAVE + ".bak_rollback_103")
    qs["103"] = {"id": 103, "status": 3, "completed_step": 5,
                 "pending_step": 0, "pending_step_data": {}}
    qs.pop("104", None)
    st.pop("q103", None)
    st.pop("q104", None)
    boxes = st.get("pending_giftboxes") or []
    st["pending_giftboxes"] = [b for b in boxes if b != 1000103]
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("已回退：103 -> 第 5 步完成（待报告）；104 已删除；"
          "礼物盒 1000103 已撤销（备份 .bak_rollback_103）")


if __name__ == "__main__":
    main()
