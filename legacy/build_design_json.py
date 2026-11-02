"""把服务器端任务/触发器引擎要用的终版 design 表导出成 design_data.json。

游戏服务器跑在 `uv run python`（没有 UnityPy），所以这里先把表抓出来。
导出的表（只保留非零字段，压缩体积）：
    quest               —— 全部任务行
    trigger             —— 全部触发器行（quest 引擎按 _aQuest*/，面板按 _aPanel*）
    dgn_instance_info   —— 副本实例名
    dgn_section_info    —— 分区参数（名字/CP/怪组等）
    district_event      —— 街区事件（NPC 光点）
    text                —— 只导出被引用的文本 id（任务名/步骤描述等）

用法： uv run --with UnityPy python servers/build_design_json.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "webroot", "design")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "design_data.json")

TABLES = ["quest", "trigger", "dgn_instance_info", "dgn_section_info",
          "district_event",
          # 奖励引擎（rewards.py）用的表：
          "giftbox",        # 奖励组：type1 货币 / 2 物品 / 3 角色 / 4 → itemdrop 抽取池
          "itemdrop",       # 抽取池：每格 (type, item, amount)，抽一格
          "item",           # 容器物品（class=8）的 _param1/_param2 指向源表行
          "level",          # 等级档：lv_min/lv_max/ival_id_start
          "level_ival",     # 每级 xp_cap / lv_auto_update（角色升级曲线）
          "salvage_group",  # 采掘点（skin/fail_chance/use_tool…）
          "dgn_break_box",  # 破坏箱（skin）
          "role"]           # 只导出奖励相关字段（见 SLIM_FIELDS）

# 这些表体量大，只保留运行时要用的字段（其余丢掉压体积）：
#   role：战斗奖励用 _exp(ProvideExp 基数) / _giftGroup(耀晶片池) /
#         _dropGroup(掉落池) / _levelGroup(升级曲线) / _name(日志)
SLIM_FIELDS = {
    "role": ["_id", "_name", "_exp", "_giftGroup", "_dropGroup",
             "_levelGroup",
             # ★ 2026-10-11：稀有度成就（ランク★3/★4 系列）计数要用
             "_rarity"],
}

# text 里要带的 id（任务链用到的文案）
EXTRA_TEXT_IDS = [
    60001, 60002, 60003, 60004, 60005, 60006, 60026, 60027, 60028,
    60031, 60032, 60033, 60034, 60035, 60036,          # quest 101/102 文案
    613020, 613001, 613002,                             # section 名
]


def nonzero(row):
    out = {}
    for k, v in row.items():
        if v in (0, None, "", False):
            continue
        if isinstance(v, list) and not any(v):
            continue
        out[k] = v
    return out


def main():
    found = {}
    texts = {}
    for r, _, fs in os.walk(DESIGN):
        for f in sorted(fs):
            p = os.path.join(r, f)
            try:
                env = UnityPy.load(p)
            except Exception:
                continue
            for o in env.objects:
                if o.type.name != "MonoBehaviour":
                    continue
                try:
                    d = o.read_typetree()
                except Exception:
                    continue
                nm = (d.get("m_Name") or "").lower()
                rows = d.get("_rows")
                if not nm or rows is None:
                    continue
                if nm in TABLES and nm not in found:
                    keep = SLIM_FIELDS.get(nm)
                    if keep:
                        found[nm] = {
                            str(row["_id"]): nonzero({k: row.get(k)
                                                      for k in keep})
                            for row in rows}
                    else:
                        found[nm] = {str(row["_id"]): nonzero(row)
                                     for row in rows}
                    print("抓到 %s: %d 行 (from %s)" % (nm, len(rows), f))
                elif nm == "text":
                    for tid in EXTRA_TEXT_IDS:
                        for row in rows:
                            if row["_id"] == tid:
                                texts[str(tid)] = row.get("_text")
                                break

    data = dict(found)
    # ★ 星見の塔彩蛋入口（2026-10-21 wa134）：原设计 quest 10518 的
    #   browse/qualify 链 110097 / 20318 / 20368 带 Lv999，站点虽已按
    #   explore_unlock 解禁，但任务本身仍不可接。把三处 999 改成 46
    #   （与 site17 min_lv 一致）；客户端 design_8 同步由
    #   tools/questfix/build_star_tower_entry.py 打补丁。
    # ★ 战斗训练第7章/终章首关解锁（2026-10-21）：首关接取条件原为
    #   「第6章最后一关 41639 / 第7章最后一关 41739 完成」；用户主线
    #   801/901 已完成，按主线放开首关（章内仍逐关解锁）。客户端叠加由
    #   tools/questfix/build_training_ch78_unlock.py 同步。
    trigger_patch = {
        "110097": {"_cLevelLv1Val": 46},
        "20318": {"_cLevelLv2Val": 46},
        "20368": {"_cLevelLv1Val": 46},
        "37007": {"_cQuestId": 801},
        "380007": {"_cQuestId": 901},
    }
    for _tid, _patch in trigger_patch.items():
        _row = (data.get("trigger") or {}).get(_tid)
        if _row is not None:
            _row.update(_patch)
    # quest 10518 的推荐等级也是 999（任务详情显示用）；只改显示值。
    _q = (data.get("quest") or {}).get("10518")
    if _q is not None:
        _q["_recommendedLv"] = 46
    data["text_subset"] = texts
    with open(OUT, "w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, separators=(",", ":"))
    print("写出 %s  (%.2f MB)" % (OUT, os.path.getsize(OUT) / 1048576.0))


if __name__ == "__main__":
    main()
