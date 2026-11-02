# -*- coding: utf-8 -*-
"""离线导出 servers/daily_sites.json —— 毎日討伐（type=16）任务 → 目标探索地。

背景（③⁶⁸ 2026-10-16 用户实报"每日讨伐 B区画接取后点击下一步直接完成"）：
毎日討伐 quest 20001-20019（type=16，日替）的 játékmenet = 接取 → **去对应
探索地清一趟** → 完成发奖（102000x）。旧 mock 把"目的地光点"当普通步骤点
complete_step 一步推完（点一下就完成）。修复模型：
  * 点光点 = 打开对应探索地列表（进本入口）——不推步；
  * 通关对应 section（dungeon 摸球钩子）→ quests.finish_daily_for_section
    → complete。

数据源：quest 表（design，名字 = 毎日討伐【站点名（・难度）】）+ explore_runs.json
（每 section 的 站点名・难度－N）+ explore_unlock.json（站点 → instance）。
输出：{"20005": {"instance": 12, "site": "ジオフロント・Ｂ区画",
                 "tier": "中級", "sections": [5031, 5032, 5033, 5034]}, …}
无难度的（20001 東ボース街道）→ tier="" sections=该站全部。
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D  # noqa: E402  （只读 design_data.json，不需要 UnityPy）

HERE = os.path.dirname(os.path.abspath(__file__))
TIERS = ("初級", "中級", "上級", "究極")


def main():
    tf = json.load(io.open(os.path.join(HERE, 'text_full.json'), encoding='utf-8'))
    er = json.load(io.open(os.path.join(HERE, 'explore_runs.json'), encoding='utf-8'))
    ul = json.load(io.open(os.path.join(HERE, 'explore_unlock.json'), encoding='utf-8'))

    sites = []
    raw_sites = ul.get('sites') or ul
    rows = (raw_sites.items() if isinstance(raw_sites, dict)
            else enumerate(raw_sites))
    for k, v in rows:
        if not isinstance(v, dict):
            continue
        nm = str(v.get('name') or '')
        inst_v = v.get('instance')
        if isinstance(inst_v, list):
            inst_v = inst_v[0] if inst_v else 0
        try:
            inst = int(inst_v or 0)
        except (TypeError, ValueError):
            inst = 0
        if nm and inst:
            sites.append((nm, inst))
    # 长名优先匹配（ジオフロント・Ａ区画 先于 ジオフロント）
    sites.sort(key=lambda x: -len(x[0]))

    # ⚠️ instance 以 explore_sections.json（105xx 的 prepare 触发器 200x 实锤）
    # 为准——unlock 表里 ジオフロント・Ｂ区画 = 11 与触发器矛盾（2005=[12,5031]、
    # 10505/A 区画 10502 都是 12；客户端实测 GetList(12)）。按站点名覆盖。
    try:
        _es = json.load(io.open(os.path.join(HERE, 'explore_sections.json'),
                                encoding='utf-8'))
    except (OSError, ValueError):
        _es = {}
    inst_by_name = {}
    for _q, _r in _es.items():
        _n = str(_r.get('name') or '')
        _i = int(_r.get('instance') or 0)
        if _n and _i:
            inst_by_name[_n] = _i

    out = {}
    qt = D.table('quest')
    for qid in range(20001, 20020):
        v = qt.get(str(qid)) or {}
        if int(v.get('_type') or 0) != 16:
            continue
        try:
            name = tf.get(str(int(v.get('_name') or 0)), '')
        except (TypeError, ValueError):
            name = ''
        if '【' not in name or '】' not in name:
            continue
        inner = name[name.index('【') + 1:name.rindex('】')]
        parts = [p for p in inner.split('・') if p]
        tier = parts[-1] if parts and parts[-1] in TIERS else ''
        sitename = '・'.join(parts[:-1]) if tier else inner
        hit = None
        for nm, inst in sites:
            if nm == sitename or sitename.startswith(nm):
                hit = (nm, inst)
                break
        if not hit:
            print("! %s (%s) 找不到站点" % (qid, inner))
            continue
        nm, inst = hit
        for _n, _i in inst_by_name.items():
            if _n == nm or _n.startswith(nm + '・') or nm.startswith(_n):
                inst = _i
                break
        pref = nm + '・' + tier if tier else nm
        secs = []
        for sk, rec in er.items():
            rn = str(rec.get('name') or '')
            if rn.startswith(pref):     # "…・中級" 命中 "…・中級－１"
                secs.append(int(sk))
        out[str(qid)] = {"instance": inst, "site": nm, "tier": tier,
                         "sections": sorted(secs)}
        print("%s %s %s%s -> inst %s, %d sections" % (
            qid, name, nm, ("・" + tier) if tier else "", inst, len(secs)))

    p = os.path.join(HERE, 'daily_sites.json')
    with io.open(p, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print('写', p, '任务数', len(out))


if __name__ == '__main__':
    main()
