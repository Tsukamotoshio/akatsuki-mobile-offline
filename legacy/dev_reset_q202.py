# -*- coding: utf-8 -*-
"""把 202/203 回退到"未接取"（用户 2026-10-16 要求重玩女王生誕祭 2/3）。

背景：用户 ③⁶⁶/③⁶⁷ 修复后想正式重走女王生誕祭（2）→（3）链（含 203 的
水路段两场剧情战——已实测通过一次）。本脚本把：
  * quest 202「女王生誕祭の支援（2）」、203「女王生誕祭の支援（3）」
    从存档 quests 里移除（= 未接取；公会面板重新可接）;
  * q202/q203 草稿键（含 203 的 pending_scene_fired/check_fired 账）一并清。
204 及之后保持现状（B区画解锁等不回退）。202/203 的奖励礼盒有幂等保护，
重做不会重复领；经验会再入账一次（量小）。

用法: uv run python servers/dev_reset_q202.py
然后重启游戏服 + 客户端（用户在线时先问）。
"""
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")


def main():
    st = json.load(open(SAVE, encoding="utf-8"))
    qs = st.get("quests") or {}
    changed = [qid for qid in ("202", "203") if qid in qs]
    if not changed:
        print("202/203 已不在存档（已是未接取），无需处理")
        return
    shutil.copyfile(SAVE, SAVE + ".bak_q202")
    for qid in changed:
        qs.pop(qid, None)
    st.pop("q202", None)
    st.pop("q203", None)
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("已回退 %s -> 未接取（备份 .bak_q202）——重启后去公会重新接"
          "女王生誕祭（2）" % ", ".join(changed))


if __name__ == "__main__":
    main()
