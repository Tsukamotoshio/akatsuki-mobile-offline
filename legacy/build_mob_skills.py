# -*- coding: utf-8 -*-
"""离线导出 servers/mob_skills.json —— 敌方（怪物 role）的可用战技/アーツ。

链路（peek_quest → UnityPy 读终版 design 包）：
    role._commonAtk      = 普攻技能 id
    role._craftGroup     → craft_learning 组（少数 boss；_subType==1 = S技）
    role._skill1.._skill6 + role._addSkills = **技能槽**：
        其中 skill._type==1        = アーツ（法术，脚本 arts_*）
             skill._type==0 且 _costBattle>0 = クラフト（战技，脚本 *_cNN，CP 消耗）
             脚本 battle_at / cost==0 的杂项（15003/15004、普攻变体）不导出

输出：
    {"roles": { "<role>": {"atk": id, "scraft": id, "crafts": [id…],
                           "arts": [id…]}, …},
     "skills": { "<id>": {"name":…, "script":…, "cost":…, "element":…,
                          "delay":…, "spell_delay":…, "sub":…, "type":…} …}}

2026-10-15 深夜（③⁶¹ 敌人 AI 用）：数据源 = 全量 role 表；覆盖面先取
「实际能进战斗的 role」= floor_mobs.json ∪ trigger_mobs.json ∪ role_battle_info
∪ DEFAULT_MOB_IDS，运行时查不到就当无战技/无アーツ。
"""
import io
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from peek_quest import table

HERE = os.path.dirname(os.path.abspath(__file__))
tf = json.load(io.open(os.path.join(HERE, 'text_full.json'), encoding='utf-8'))


def tn(v):
    return str(tf.get(str(v or ''), ''))


def main():
    _, RO = table('role')
    _, SK = table('skill')
    _, CL = table('craft_learning')

    # 收集要导出的 role 集合
    roles = set()
    try:
        rbi = json.load(io.open(os.path.join(HERE, 'role_battle_info.json'),
                                encoding='utf-8'))
        roles.update(int(k) for k in rbi.keys())
    except (OSError, ValueError):
        pass
    for fname in ('floor_mobs.json', 'trigger_mobs.json'):
        try:
            data = json.load(io.open(os.path.join(HERE, fname), encoding='utf-8'))
        except (OSError, ValueError):
            continue
        for v in data.values():
            if not isinstance(v, dict):
                continue
            # floor_mobs: {floor: {uid: {role…}}}; trigger_mobs: {group: {role…, roster:[…]}}
            cand = []
            if v.get('role'):
                cand.append(v)
            for m in (v.get('roster') or []):
                if isinstance(m, dict):
                    cand.append(m)
            for m in v.values():
                if isinstance(m, dict) and m.get('role'):
                    cand.append(m)
            for m in cand:
                try:
                    roles.add(int(m['role']))
                except (TypeError, ValueError, KeyError):
                    pass
    roles.update((100025, 100026, 100125))

    out_roles = {}
    used_skills = {}

    def skill_row(sid):
        s = SK.get(sid) or SK.get(str(sid)) or {}
        if not s:
            return None
        if sid not in used_skills:
            used_skills[sid] = {
                'name': tn(s.get('_name')),
                'script': str(s.get('_skillScript') or ''),
                'cost': int(s.get('_costBattle') or 0),
                'element': int(s.get('_element') or 0),
                'delay': float(s.get('_delay') or 0),
                'spell_delay': float(s.get('_spellDelay') or 0),
                'sub': int(s.get('_subType') or 0),
                'type': int(s.get('_type') or 0),
            }
        return used_skills[sid]

    skipped = 0
    for rid in sorted(roles):
        r = RO.get(rid) or RO.get(str(rid)) or {}
        if not r:
            skipped += 1
            continue
        atk = int(r.get('_commonAtk') or 0)
        slots = [int(r.get('_skill%d' % i) or 0) for i in range(1, 7)]
        slots += [int(x or 0) for x in (r.get('_addSkills') or [])]
        crafts, arts = [], []
        for sid in slots:
            if not sid:
                continue
            info = skill_row(sid)
            if not info:
                continue
            script = info['script']
            if script == 'battle_at':
                continue
            if info['type'] == 1 and info['sub'] == 3:
                # アーツ（攻击型 sub=3；sub=4 是回复/辅助，敌人 AI 暂不用）
                if sid not in arts:
                    arts.append(sid)
            elif info['type'] == 0 and re.search(r'_c\d{2}$', script):
                # クラフト：脚本名 *_cNN（nm013_c01 / em002_c01…）。
                # ⚠️ 怪物变体 cost=0（与 mob アーツ同理），不能用 cost 过滤！
                if sid not in crafts:
                    crafts.append(sid)
        sc = 0  # S技（抢S 用）走 role_battle_info.json，不在本表
        if atk or crafts or arts:
            out_roles[str(rid)] = {'atk': atk, 'scraft': sc,
                                   'crafts': crafts, 'arts': arts}

    out = {'roles': out_roles, 'skills': used_skills}
    p = os.path.join(HERE, 'mob_skills.json')
    with io.open(p, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))

    # 统计
    nc = sum(1 for v in out_roles.values() if v['crafts'])
    na = sum(1 for v in out_roles.values() if v['arts'])
    print('写', p, 'roles', len(out_roles), 'skills', len(used_skills))
    print('带战技的 role:', nc, ' 带アーツ的 role:', na)
    # 抽样确认
    for rid in (100110, 100146, 100286, 100128, 100107):
        v = out_roles.get(str(rid))
        if v:
            print(rid, 'crafts=', [(x, used_skills[x]['name'],
                                    used_skills[x]['cost']) for x in v['crafts']],
                  'arts=', [(x, used_skills[x]['name']) for x in v['arts']])


if __name__ == '__main__':
    main()
