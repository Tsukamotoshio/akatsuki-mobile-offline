# -*- coding: utf-8 -*-
"""离线导出 servers/skill_adds.json —— 全量 skill 表的 _add1..9 附加状态。

玩家战技/アーツ用（③⁶⁷ 莉夏战技效果：爆雷符 141 即死、月光蝶 522 SPD↑ /
501 隐身 / 709 暴伤↑）。格式：
    {"132251": [[522, [3,2,25,0,0,0]], [501, [3,0,0,0,0,0]], [709, [3,10,0,0,0,0]]], …}
只收 _add* > 0 的技能；_addN_replace 一并存：
    [[add_id, params, replace], …]
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from peek_quest import table  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    _, SK = table('skill')
    out = {}
    for sid, s in SK.items():
        adds = []
        for i in range(1, 10):
            a = int(s.get('_add%d' % i) or 0)
            if not a:
                continue
            params = [int(x or 0) for x in (s.get('_add%d_param' % i) or [])]
            params = (params + [0] * 6)[:6]
            repl = int(s.get('_add%d_replace' % i) or 0)
            adds.append([a, params, repl])
        if adds:
            out[str(int(sid))] = adds
    p = os.path.join(HERE, 'skill_adds.json')
    with io.open(p, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, separators=(',', ':'))
    print('写', p, '技能数', len(out))
    for sid in (132231, 132251, 132261, 132211):
        print(sid, out.get(str(sid)))

    # 同时导出 status_cases.json（{状态id: StatusCase 枚举值}）——
    # battle.py 用 case 判定即死(1056)/隐身(1049)/SPD(524)/暴伤(1080)。
    _, ST = table('status')
    sc = {}
    for sid, s in ST.items():
        try:
            sc[str(int(sid))] = int(s.get('_case') or 0)
        except (TypeError, ValueError):
            continue
    p2 = os.path.join(HERE, 'status_cases.json')
    with io.open(p2, 'w', encoding='utf-8') as f:
        json.dump(sc, f, ensure_ascii=False, separators=(',', ':'))
    print('写', p2, '状态数', len(sc))
    for sid in (141, 522, 501, 709, 538):
        print(sid, sc.get(str(sid)))


if __name__ == '__main__':
    main()
