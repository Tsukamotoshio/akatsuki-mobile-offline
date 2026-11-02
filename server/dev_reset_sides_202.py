# -*- coding: utf-8 -*-
"""回退 255/256（女王生誕祭2 同步出现的支线）到未接取——用户测试用。

背景（2026-10-16 用户）：
  重玩 202/203 验收时，"女王诞辰2同步出现的后续支线"已经做过了（档里
  done），没法重测"202 完成 → 支线出现"的流程。用户要求"还回来"。
  数据（qualify 触发器实锤）：
    255 エインセル号の探索支援 = 202 done + Lv12
    256 先輩遊撃士に差し入れ配達 = 202 done
  （202 当前已完成 ✓、Lv 满足 ✓ → 删掉接取记录后应重新出现在可接列表）

用法（必须停服时跑——运行中的服务器会把内存态写回覆盖）：
  uv run python servers/dev_reset_sides_202.py
  然后起服 + 重启客户端。
备份：save_state.json.bak_sides202
"""
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")
QIDS = ("255", "256")


def main():
    st = json.load(open(SAVE, encoding="utf-8"))
    qs = st.get("quests") or {}
    changed = []
    for k in QIDS:
        q = qs.get(k)
        if q:
            changed.append((k, q.get("status"), q.get("completed_step")))
            del qs[k]
    if not changed:
        print("255/256 都不在档（可能已回退过）——无操作")
        return
    shutil.copyfile(SAVE, SAVE + ".bak_sides202")
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    for k, stt, cs in changed:
        print("已移除 quests[%s]（原 status=%s completed=%s）" % (k, stt, cs))
    print("完成（备份 .bak_sides202）——重启服务器后，"
          "255/256 应重新出现在可接取列表（202 已完成条件满足）")


if __name__ == "__main__":
    main()
