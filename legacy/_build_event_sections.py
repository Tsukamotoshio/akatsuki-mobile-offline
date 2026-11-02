# -*- coding: utf-8 -*-
"""一次性：事件副本 instance→section 映射 + 楼层补充（2026-10-13 晚）。

背景（用户："イベント探索地实际开始时显示的全是实验会场，没有正确连接到
相应的探索地"）：S_DUNGEON 6（GetList）此前一律回 conn.state 里残留的
section（默认 51 試験会場），所以每个事件副本的选择面板都显示考试场。

映射考证：
  * dgn_instance_info 只有名字（_instNameId = event_dungeon._name 同源）；
    trigger 表没有事件副本的 _aDgnEnter* 行；全表反查无 instance↔section 链接
    —— 原版服务端的这份配置数据不在客户端的 7600 包里，只能按名字/结构重建。
  * section = dgn_section_info 行；事件类 section 的 _dgnType=2（51/探索地=0/1）。
  * 名字对照（desc 文本实锤）：
      地セピス探索地 desc=【探索地：巨石回廊】→ 巨石回廊 2001(中)/2002(上)/2003(究)/2022(初)
      水→翠色回廊 2004-2006/2023、火→溶岩 2007-2009/2024、風→緑雅 2010-2012/2025、
      時→時空 2013-2015/2026、空→蒼穹 2016-2018/2027、幻→夢幻 2019-2021/2028
      （初級 2023-2028 只有地(2022)在 webroot 有楼层文件，其余初級自动剔除）
      ミラの宝物庫 → 3201-3204；みっしぃ☆パラダイス → 3601-3604；
      夢のみっしぃ（18/19/20）→ 365x/370x/375x；計略の森 → 8001-8013；
      レンのハロウィン 2909 / リーシャ挑戦状 2910-2912 / 幻惑の鈴 2934-2937 /
      ロイドショー 2944-2946 / 道化師 2951-2954 / 黄金の結晶 2955。
  * 楼层解析优先级：
      1) floor_generating（_id=section → _floorId=家族；**终版权威**，覆盖
         3201-3204/3601-3604/365x/370x/375x/8001-8013 → 32001.. 系列）
      2) 老式 {P}{section:04d} 家族（P∈2..7，文件存在者，升序）
      3) 已有 section_floors.json 值原样保留（2001-2022 等已可玩）
    变体选择：_00000 优先，否则最小变体号（同 build_section_floors 约定）。
  产物：
    a) event_sections.json { "<instance>": [sections...] }——只含**有楼层**的
       section（进本必能加载；没有楼盘的难度宁可不显示）。
    b) （③⁷⁷l 起**不再**写 section_floors.json——该文件由 _build_floors_v2
       + _floors_overrides.py 权威生成；本脚本只解析、只产 event_sections）。
"""
import io
import json
import os
import re
import sys
from glob import glob

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
import UnityPy

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # 仓库根目录
HERE = os.path.join(BASE, "servers")

# instance → sections（人工考证表；顺序 = 面板里的显示顺序）
INSTANCE_SECTIONS = {
    101: [2022, 2001, 2002, 2003],   # 地セピス探索地 → 巨石回廊
    102: [2023, 2004, 2005, 2006],   # 水 → 翠色
    103: [2024, 2007, 2008, 2009],   # 火 → 溶岩
    104: [2025, 2010, 2011, 2012],   # 風 → 緑雅
    105: [2026, 2013, 2014, 2015],   # 時 → 時空
    106: [2027, 2016, 2017, 2018],   # 空 → 蒼穹
    107: [2028, 2019, 2020, 2021],   # 幻 → 夢幻
    108: [3204, 3201, 3202, 3203],   # ミラの宝物庫（初/中/上/究）
    109: [3604, 3601, 3602, 3603],   # みっしぃ☆パラダイス
    # 計略の森：只收 8001-8008（迷宮×4 + タイムリミット×4）。
    # ⚠️ 晚③修：8009-8012 的名字是「東ボース街道・計略・究極－1..4」= **街道委托**
    # （用户实机："点进去显示的探索地还是不对"——計略の森里混进了街道关卡）；
    # 8013 在 dgn_section_info 里**没有行**（客户端 SectionInfo 会显示 Unknown）。
    110: list(range(8001, 8009)),
    113: [2909],                     # レンのハロウィンパーティー
    114: [2910, 2911, 2912],         # リーシャの挑戦状
    132: [2934, 2935, 2936, 2937],   # 幻惑の鈴
    136: [2944, 2945, 2946],         # ロイドとのバトルショー
    138: [2951, 2952, 2953, 2954],   # 道化師
    139: [2955],                     # 黄金の結晶が眠る迷宮
    117: [3651, 3652, 3653],         # 夢のみっしぃ（3 组）
    118: [3701, 3702, 3703],
    119: [3751, 3752, 3753],
}


def load_tbl(design, name):
    env = UnityPy.load(os.path.join(BASE, "webroot", "design", design))
    for o in env.objects:
        try:
            if o.type.name != "MonoBehaviour":
                continue
            d = o.read_typetree()
            if (d.get("m_Name") or "") == name:
                return d
        except Exception:
            pass
    return None


# ---- 文件清单：fam -> [variants] ----
files = {}
for p in glob(os.path.join(BASE, "webroot", "data", "*floor_json_*.unity3d")):
    m = re.search(r"floor_json_(\d+)_(\d+)\.unity3d$", os.path.basename(p))
    if m:
        files.setdefault(int(m.group(1)), []).append(int(m.group(2)))


def pick_variant(fam):
    vs = sorted(files.get(fam) or [])
    if not vs:
        return None
    v = 0 if 0 in vs else vs[0]
    return "%05d_%05d" % (fam, v)


# ---- floor_generating：section(_id) → [families]（表序） ----
fg = load_tbl("design_2.unity3d", "floor_generating")
fg_map = {}
for r in fg["_rows"]:
    try:
        sid = int(r.get("_id"))
    except (TypeError, ValueError):
        continue
    fg_map.setdefault(sid, []).append(int(r.get("_floorId") or 0))

cur = json.load(open(os.path.join(HERE, "section_floors.json"), encoding="utf-8"))


def floors_for(sid):
    """(楼层链, 来源)。floor_generating 权威值优先。"""
    if sid in fg_map:
        chain = [pick_variant(f) for f in fg_map[sid]]
        chain = [c for c in chain if c]
        if chain:
            return chain, "floor_generating"
    cand = []
    for p in (2, 3, 5, 6, 7):
        f = p * 10000 + sid
        v = pick_variant(f)
        if v:
            cand.append(v)
    if cand:
        return cand, "{P}{sec}"
    if str(sid) in cur:
        return list(cur[str(sid)]), "既有"
    return None, "无"


# ---- 解析全部涉及 section ----
all_secs = sorted({s for secs in INSTANCE_SECTIONS.values() for s in secs})
resolved = {}
src_count = {}
for sid in all_secs:
    chain, src = floors_for(sid)
    resolved[sid] = chain
    src_count[src] = src_count.get(src, 0) + 1
    if chain:
        # floor_generating 权威值覆盖；其余只补缺
        if src == "floor_generating" or str(sid) not in cur:
            cur[str(sid)] = chain

# ---- 生成 event_sections.json（只保留有楼层的 section） ----
# ⚠️ ③⁷⁷h+（2026-10-16）白名单：七曜初级 2022-2028 没有独立楼层文件，但
# dungeon.SEPITH_RUNS 已把它们映射到池/BOSS（[池抽1→BOSS 单间]），服务器
# 有楼层可跑——用户口径"除了地有初级，其他耀晶片副本都没有初级，把初级
# 还回来"→ 一律保留（重跑本脚本不应把初级剔掉）。
SEPITH_KEEP = set(range(2022, 2029))
out = {}
for inst, secs in sorted(INSTANCE_SECTIONS.items()):
    keep = [s for s in secs if resolved.get(s) or s in SEPITH_KEEP]
    drop = [s for s in secs if not resolved.get(s) and s not in SEPITH_KEEP]
    if keep:
        out[str(inst)] = keep
    print("inst %-4d 保留 %-28s %s" % (inst, keep, ("丢弃（无楼层）%s" % drop) if drop else ""))

json.dump(out, open(os.path.join(HERE, "event_sections.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=0)
# ③⁷⁷l（2026-10-16，PR #11 review 里对方指出）：**不再写 section_floors.json**。
# 本脚本在 _build_floors_v2 之后跑会把多变异链冲成单张（3203/3601/3603/3751
# 等 12 处）——section_floors.json 的唯一权威生成器 = _build_floors_v2
# （+ _floors_overrides.py）。本脚本只产 event_sections.json（它仍需要被
# 重新生成——比如"其他元素初级 2023-2028 加回"）。
print("（③⁷⁷l：不写 section_floors.json —— 那是 _build_floors_v2 的职责）")
print()
print("event_sections.json: %d 个 instance" % len(out))
print("section_floors.json: %d 键（来源分布 %s）" % (len(cur), src_count))
for probe in (3201, 3204, 3601, 3651, 8001, 8009, 2001, 2002, 2022, 2910, 2023):
    print("  sec %-5s -> %s" % (probe, cur.get(str(probe), "（缺）")))
