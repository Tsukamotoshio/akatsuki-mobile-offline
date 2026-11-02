# -*- coding: utf-8 -*-
"""楼层链"人工补正"显式覆盖表（生成链最后一步）。

链顺序：`build_section_floors.py`（家族扫描 + ANCHOR + EXPLORE_CHAINS）
      → `_build_floors_v2.py`（floor_generating 权威：七曜/宝物庫/みっしぃ/
        夢みっしぃ/計略の森 8001-8013）
      → **本文件（覆盖表）** → `build_floor_mobs.py` / `build_floor_interacts.py`

以下条目无法从 floor_generating / webroot 文件组合自动推出（无行，或会被
扫描兜底误连），必须显式钉死。`apply()` 幂等：已在列表里的条目不会重复加。

## 10 处人工补正对照（2026-10-16 整理；每条的负责方）

| # | section | 补正内容 | 负责方 |
|---|---------|----------|--------|
| 1 | 51 | 追加考试 P2 链 `20051_00000 / 20052_00000 / 20053_00000`（ジオフロントA 試験会場；floor_generating 无 51 行，ANCHOR 只钉 60001） | 本表 ADD |
| 2 | 3201 | 追加第 5 变体 `32001_00005`（定版 _randomCount=5） | 本表 ADD |
| 3 | 3203 | 追加第 5 变体 `32003_00005` | 本表 ADD |
| 4 | 3601 | 追加第 5 变体 `36001_00005` | 本表 ADD |
| 5 | 3603 | 追加第 5 变体 `36003_00005` | 本表 ADD |
| 6 | 8009 | 家族号修正 `80009_00000`（扫描兜底会误连 68009） | _build_floors_v2（已扩到 8013，按 floor_generating 生成） |
| 7 | 8010 | 同上 `80010_00001` | 同上 |
| 8 | 8011 | 同上 `80011_00001` | 同上 |
| 9 | 8012 | 同上 `80012_00000` | 同上 |
| 10 | 8013 | 追加 `80013_00001` | 同上 |

验证（2026-10-16）：本机 `build_section_floors.py → _build_floors_v2.py`
整链重跑，产物与终版存档 `section_floors.json` **逐键一致**（185 键，值
100% 相同；键序以生成链顺序为准，语义不受影响）。
"""

# 追加型：在这些 section 现有链尾补条目（缺则加、已有则跳过）
ADD = {
    "51": ["20051_00000", "20052_00000", "20053_00000"],  # 考试 P2 链
    "3201": ["32001_00005"],                              # 宝物庫 5 变体
    "3203": ["32003_00005"],
    "3601": ["36001_00005"],                              # みっしぃ 5 变体
    "3603": ["36003_00005"],
}

# 整段替换型：需要覆盖自动结果时用（当前无——8009-8013 已由 _v2 自动生成）
SET = {}


def apply(cur):
    """把覆盖表应用到 {section: [floor...]} 上。返回改动条目数。"""
    n = 0
    for k, chain in SET.items():
        if cur.get(k) != list(chain):
            cur[k] = list(chain)
            n += 1
    for k, add in ADD.items():
        old = cur.get(k)
        lst = list(old or [])
        for x in add:
            if x not in lst:
                lst.append(x)
        if lst != old:
            cur[k] = lst
            n += 1
    return n


if __name__ == "__main__":
    # 独立应用（幂等）：uv run python servers/_floors_overrides.py
    import json
    import os
    HERE = os.path.dirname(os.path.abspath(__file__))
    p = os.path.join(HERE, "section_floors.json")
    cur = json.load(open(p, encoding="utf-8"))
    n = apply(cur)
    json.dump(cur, open(p, "w", encoding="utf-8"), ensure_ascii=False,
              indent=1)
    print("覆盖表应用：%d 条改动（共 %d 键）" % (n, len(cur)))
