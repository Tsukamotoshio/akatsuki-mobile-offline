# -*- coding: utf-8 -*-
"""离线导出 servers/battle_meta.json —— 全量 skill 表的伤害/选目标参数子集。

玩家伤害计算（battle.player_damage，③⁶² 正常伤害）+ 施法目标字段选择
（③⁶³，_skill_select_map）用：
    {"<skillId>": [power, atkType, formulaType, sMaps, kbDirection, kbDistance, element], …}
      power       = _power（%）
      atkType     = _atkType：0 = 物理（STR vs DEF）、1 = 魔法（ATS vs ADF）
      formulaType = _formulaType（0=通常）
      sMaps       = skill_target 表（_skillTarget → 行）的 _sMaps：1 = 点选系
                    （BattleCmd 只带 target_point）/ 0 = 单位系（只带
                    target_battle_order）。给错字段客户端强转 InvalidCast
                    卡死（③⁶³ 实锤：1142→skill_target 103→s_maps=0）。

数据源 = peek_quest.table('skill') + table('skill_target')。**全量导出**
（16040 行）——客户端在 101/103 里可能带任何 skill id：普攻（8012/8013）、
クラフト、S技、アーツ，运行时只做 id 查表，缺省 [100, 0, 0, 0]（普攻基准）。

链路核对样点（2026-10-15）：
    8012/8013（oc001/oc002_atk）  power=100  atkType=0
    120011（oc001_c01 クラフト）  power=105  atkType=0
    180（arts_fr01 アーツ）       power=105  atkType=1
    1142（arts_wt03 アーツ）      power=190  atkType=1  sMaps=0
    124071（sc016_sc02 S技）      power=300  atkType=0
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from peek_quest import table

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    _, SK = table('skill')
    _, ST = table('skill_target')

    def s_maps_of(sid_row):
        tid = int(sid_row.get('_skillTarget') or 0)
        trow = ST.get(tid) or ST.get(str(tid)) or {}
        return 1 if trow.get('_sMaps') else 0

    out = {}
    ft_count = {}
    sm_count = {}
    skipped = 0
    for sid, s in SK.items():
        try:
            i = int(sid)
        except (TypeError, ValueError):
            skipped += 1
            continue
        # 2026-10-25：`_power=0` 是**明确的 0 伤害**（補助/解析技），
        # 不能和"字段缺失"一起用 `or 100` 兜底——旧版把 アナライズ/
        # ラ・フォルテ/HP 消耗自我强化等全变成 100 威力伤害。
        p = float(s.get('_power')
                  if s.get('_power') is not None else 100.0)
        t = int(s.get('_atkType') or 0)
        ft = int(s.get('_formulaType') or 0)
        sm = s_maps_of(s)
        # ③⁶⁷续7：kb = 击退/牵引（龙爪斬 _kbDirection=4 _kbDistance=-3 = 拉近 3 格）。
        # 负距离=朝施法者拉，正=推离。battle._kb_destination 用它算 new_position。
        kb_d = int(s.get('_kbDirection') or 0)
        kb_n = int(s.get('_kbDistance') or 0)
        # ③⁸⁸：元素（1地 2水 3火 4风 5时 6空 7幻）
        elem = int(s.get('_element') or 0)
        out[str(i)] = [round(p, 2), t, ft, sm, kb_d, kb_n, elem]
        ft_count[ft] = ft_count.get(ft, 0) + 1
        sm_count[sm] = sm_count.get(sm, 0) + 1

    p = os.path.join(HERE, 'battle_meta.json')
    with io.open(p, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))

    print('写', p, 'skills', len(out), 'skipped', skipped)
    print('formulaType 分布:', ft_count)
    print('sMaps 分布:', sm_count)
    for sid in (8012, 8013, 120011, 180, 1142, 124071, 3010, 9001,
                132211, 132231):
        print(sid, out.get(str(sid)))


if __name__ == '__main__':
    main()
