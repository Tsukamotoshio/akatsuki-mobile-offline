# -*- coding: utf-8 -*-
"""导出「敌对全体」的被动技能 → passive_enemy_debuffs.json。

判定：skill_passive_texts.json 的 note1 第一行含「敵全体」。
这些技能的 add 是**挂到敌人身上**的 debuff，不能按自身 buff 结算
（否则 120791 公女の輝き 会把 ATS-25% 加到玩家自己头上）。

③⁸⁸（2026-10-23）：改为收**全部**首行「敵全体」的技能，不再要求正文
含「戦闘開始時」。原先只收开场型，导致 転生流舞（SPD-3）、緋色の信念
（通常クラフトCP消費+4）、魅了（クリティカル率-25%）这些常驻型被当成
自身 buff 挂到玩家头上——正好反了。

用法（cwd = stageA/servers）：
    uv run --offline python build_passive_enemy_debuffs.py
"""
import io
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "passive_enemy_debuffs.json")


def main():
    with io.open(os.path.join(HERE, "skill_passive_texts.json"),
                 encoding="utf-8") as f:
        texts = json.load(f)
    out = {}
    for sid, rec in texts.items():
        text = rec.get("note1") or ""
        head = text.split("\n")[0]
        if "敵全体" in head:
            out[str(int(sid))] = 1
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, sort_keys=True)
    print("passive_enemy_debuffs.json：%d 条 -> %s" % (len(out), OUT))


if __name__ == "__main__":
    main()
