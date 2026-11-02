# -*- coding: utf-8 -*-
"""一次性：事件副本楼层链重建（2026-10-13 晚⑦）。

背景（用户实机）：
  "巨石回廊连接错了（是米拉副本的图）、熔岩也是同一个副本、其他的自查"
  "米拉副本直接进第二层""咪西副本直接进第二层"
根因（本次考证，全部实锤）：
  1. 七曜回廊 sections(2001-2028) 在 floor_generating 里**没有行**，旧
     _build_event_sections 的 `{P}{sec}` 兜底把它们撞进了 320xx 家族——
     而 32001-32008 是**宝物庫(anci)**、32009-32022 才是七曜七区的图
     （ModuleList 前缀实测：32009/10=eart, 11/12=wate, 13/14=fire,
      15/16=wind, 17/18=time, 19/20=spac, 21/22=illu）。
  2. 楼层数 = floor_generating 的 `_length`（3201=4 层、8001=5 层、
     3209=2 层…），`_randomCount` = 预生成布局数（文件变体数）。
     旧链只取 1 个文件 → 多层副本变单层（"直接进第二层"的观感）。
规则：
  * 单图 section（_specific=1）→ [fam_00000]
  * 多层 section → 按 _length 取前 N 个变体 [fam_00001..fam_0000N]；
    文件数不足 N 时裁剪（如 8002 只有 1 个文件 → 1 层）。
  * 七曜 legacy sections 2001-2028 → 用新系列 fam（上表），按难度给
    不同的布局对：中=(1,2) 上=(2,3) 究=(4,5) 初=单图。
产物：更新 section_floors.json（只动这些 section，其余原样保留）。
"""
import io
import json
import os
import re
import sys
from glob import glob

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.join(ROOT, "servers")

# 可用变体（webroot 实际存在的文件）
avail = {}
for p in glob(os.path.join(ROOT, "webroot", "data", "*floor_json_*.unity3d")):
    m = re.search(r"floor_json_(\d+)_(\d+)\.unity3d$", os.path.basename(p))
    if m:
        avail.setdefault(int(m.group(1)), set()).add(int(m.group(2)))

# floor_generating：section -> (floorId, length, specific, randomCount)
import sys as _s
_s.path.insert(0, HERE)
import peek_quest as P

_, fg = P.table("floor_generating")
rows = {}
for k, r in fg.items():
    try:
        sid = int(r.get("_id") or 0)
    except (TypeError, ValueError):
        continue
    rows[sid] = r


def chain_for(sid):
    """按 floor_generating 行生成一条链（返回 None = 没行/生成不了）。"""
    r = rows.get(sid)
    if not r:
        return None
    fam = int(r.get("_floorId") or 0)
    length = int(r.get("_length") or 0)
    specific = int(r.get("_specific") or 0)
    vs = sorted(avail.get(fam) or [])
    if not vs:
        return None
    if specific == 1 or length <= 0:
        return ["%05d_%05d" % (fam, 0)] if 0 in vs else ["%05d_%05d" % (fam, vs[0])]
    picks = [v for v in vs if v >= 1][:length]
    if not picks:
        return None
    return ["%05d_%05d" % (fam, v) for v in picks]


def chain_multi(fam, vs_wanted):
    """七曜新系列：指定变体（缺失则退回最小可用）。"""
    vs = sorted(avail.get(fam) or [])
    if not vs:
        return None
    out = []
    for v in vs_wanted:
        use = v if v in vs else (vs[0] if vs else None)
        if use is None:
            return None
        out.append("%05d_%05d" % (fam, use))
    return out


cur = json.load(open(os.path.join(HERE, "section_floors.json"), encoding="utf-8"))


def put(sid, chain, why=""):
    if not chain:
        print("  !! sec %-5s 无法生成（%s）" % (sid, why))
        return 0
    cur[str(sid)] = chain
    print("  sec %-5s -> %-58s %s" % (sid, chain, why))
    return 1


print("== 七曜回廊（2001-2028 → 32009-32022 新系列） ==")
ELEM = {  # (multi_fam, single_fam, 初級 section)
    "地": (32009, 32010, 2022), "水": (32011, 32012, 2023),
    "火": (32013, 32014, 2024), "風": (32015, 32016, 2025),
    "時": (32017, 32018, 2026), "空": (32019, 32020, 2027),
    "幻": (32021, 32022, 2028),
}
MID = {  # 中/上/究 section 基数（+0 中 / +1 上 / +2 究）
    "地": 2001, "水": 2004, "火": 2007, "風": 2010,
    "時": 2013, "空": 2016, "幻": 2019,
}
n = 0
for el, (mf, sf, chu) in ELEM.items():
    base = MID[el]
    n += put(chu, chain_multi(sf, [0]), "初級(单图) %s" % el)
    n += put(base, chain_multi(mf, [1, 2]), "中級 %s" % el)
    n += put(base + 1, chain_multi(mf, [2, 3]), "上級 %s" % el)
    n += put(base + 2, chain_multi(mf, [4, 5]), "究極 %s" % el)

print("== 宝物庫 3201-3204 / みっしぃ 3601-3604（floor_generating 权威） ==")
for sid in (3201, 3202, 3203, 3204, 3601, 3602, 3603, 3604):
    n += put(sid, chain_for(sid), "floor_generating")

print("== 夢みっしぃ 365x/370x/375x ==")
for sid in list(range(3651, 3657)) + list(range(3701, 3707)) + list(range(3751, 3757)):
    n += put(sid, chain_for(sid), "floor_generating")

print("== 計略の森/宝物庫系 8001-8013 ==")
# 2026-10-16：由 8001-8008 扩到 8013（8009-8012 的扫描兜底会误连 680xx 家族，
# floor_generating 8009-8013 行才是权威 —— 见 _floors_overrides.py 对照表）。
for sid in range(8001, 8014):
    n += put(sid, chain_for(sid), "floor_generating")

# 覆盖表（最后一步）：10 处人工补正中无法自动推出的条目（考试 P2 链等）
import _floors_overrides  # noqa: E402
n_ov = _floors_overrides.apply(cur)
print("覆盖表 _floors_overrides：%d 条人工补正" % n_ov)

json.dump(cur, open(os.path.join(HERE, "section_floors.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
print()
print("section_floors.json 更新 %d 个 section（共 %d 键）" % (n, len(cur)))
