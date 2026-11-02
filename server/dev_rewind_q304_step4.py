# -*- coding: utf-8 -*-
"""把 quest 304 回退到第 4 步，重看被跳过的剧情（2026-10-18）。

背景：修复前 304 步4/5 点光点直接推进（见 README ③⁸⁰ 続10）。玩家当时
已经推进到 completed=5/pending=6，步4 的 AVG 10068（レン来访）和步5 的
AVG 10071（解析班）都没播。修复后 `_marker_avg` 会从步4 起正确播放入场
AVG；本脚本只负责把任务退回步4，让玩家重新点光点看剧情。

**必须在服务器停止时运行**（服务器运行中改 save_state.json 会被覆盖）。
用法：
    uv run --offline python servers/dev_rewind_q304_step4.py
然后启动服务器 + 重启客户端；任务面板显示第4步，点中央工房光点（53405）
→ AVG 10068 → 步5 → 点光点（53406）→ AVG 10071 → 步6 ...
"""
import json
import os
import shutil
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")

# 修复后 304 步4-10 的入场场景触发器；退档时清掉已播记录
SCENE_TRIGGERS = [130437, 130443, 130447, 130452, 130456, 130460, 130464]


def main():
    with open(SAVE, encoding="utf-8") as f:
        st = json.load(f)
    qs = st.get("quests") or {}
    q = qs.get("304")
    if not q:
        print("quest 304 不在任务表里，无需回退")
        return
    cur = (q.get("status"), q.get("completed_step"), q.get("pending_step"))
    if cur != (3, 5, 6):
        print("当前 304 状态 %s（非预期的 completed=5/pending=6）；"
              "为避免覆盖其它进度，脚本不执行。" % (cur,))
        return
    bak = SAVE + ".bak_q304_step4_" + time.strftime("%Y%m%d_%H%M%S")
    shutil.copyfile(SAVE, bak)
    print("备份:", os.path.basename(bak))
    print("回退前:", json.dumps(q, ensure_ascii=False))
    q.update({"status": 3, "completed_step": 3, "pending_step": 4,
              "pending_step_data": {}})
    qs["304"] = q
    st["quests"] = qs
    st.pop("q304", None)
    fired = st.get("fired_interact_triggers") or []
    removed = [x for x in fired if x in SCENE_TRIGGERS]
    if removed:
        st["fired_interact_triggers"] = [x for x in fired
                                         if x not in SCENE_TRIGGERS]
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("已回退到第4步；清理场景记账:", removed)
    print("启动服务器+客户端后：点 53405（中央工房）看 AVG 10068，"
          "再点 53406 看 AVG 10071。")


if __name__ == "__main__":
    main()
