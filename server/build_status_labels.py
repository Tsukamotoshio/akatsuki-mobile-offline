# -*- coding: utf-8 -*-
"""战斗日志显示用的名称表：status case / status id / RoleAttribute / EnType。

数据源：
  * src213839/Assembly-CSharp.decompiled.cs 的 StatusCase / RoleAttribute 枚举
  * status_cases.json（status id -> case）
  * 人工中文覆盖表（见 CASE_ZH / STATUS_ZH）
产物：servers/status_labels.json
用法：uv run --offline python servers/build_status_labels.py
"""
import io
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, "src213839", "Assembly-CSharp.decompiled.cs")
STATUS_CASES = os.path.join(HERE, "status_cases.json")
OUT = os.path.join(HERE, "status_labels.json")

CASE_ZH = {
    256: "HP 回复", 257: "HP 减少", 258: "EP 回复", 259: "EP 减少",
    260: "CP 回复", 261: "CP 减少",
    262: "行动延迟（AT 后退）", 263: "行动提前（AT 前进）",
    512: "HP 上限提升", 513: "HP 上限下降",
    514: "EP 上限提升", 515: "EP 上限下降",
    516: "STR 提升", 517: "STR 下降",
    518: "DEF 提升", 519: "DEF 下降",
    520: "ATS 提升", 521: "ATS 下降",
    522: "ADF 提升", 523: "ADF 下降",
    524: "SPD 提升", 525: "SPD 下降",
    526: "MOV 提升", 527: "MOV 下降",
    528: "DEX 提升", 529: "DEX 下降",
    530: "AGL 提升", 531: "AGL 下降",
    532: "RNG 提升", 533: "RNG 下降",
    534: "命中提升", 535: "命中下降",
    536: "回避提升", 537: "回避下降",
    538: "暴击提升", 539: "暴击下降",
    540: "幸运提升", 541: "幸运下降",
    672: "命中追加率提升", 673: "命中追加率下降",
    674: "回避追加率提升", 675: "回避追加率下降",
    676: "暴击伤害提升", 677: "暴击伤害下降",
    678: "暴击率提升", 679: "暴击率下降",
    702: "总伤害率提升", 703: "总伤害率下降",
    704: "总伤害值提升", 705: "总伤害值下降",
    768: "免疫所有伤害", 769: "反弹所有伤害",
    770: "免疫物理伤害", 771: "反弹物理伤害",
    772: "免疫魔法伤害", 773: "反弹魔法伤害",
    1024: "禁止战技", 1025: "禁止魔法", 1026: "禁止道具",
    1040: "气绝", 1041: "石化", 1042: "混乱", 1043: "黑暗",
    1044: "逃跑", 1045: "睡眠", 1046: "中毒", 1047: "炎伤",
    1048: "冻结", 1049: "隐身",
    1056: "即死", 1057: "复活", 1058: "戦闘不能回避",
    1059: "咏唱打断",
    1068: "伤害增加（按技能类型）",
    1078: "固定伤害（按施术者属性）",
    1080: "暴击伤害增加",
    1088: "单体挑衅", 1089: "范围挑衅",
    1090: "无视护盾", 1091: "追加暴击",
}

STATUS_ZH = {
    141: "即死",
    901: "HP 回复 10%", 902: "HP 回复 50%",
    903: "EP 回复 10%", 904: "EP 回复 50%",
    905: "CP 回复 10", 906: "CP 回复 50",
    11162: "爆雷符・SP 固定伤害（STR×50）",
    12298: "爆雷符・SP 固定伤害（STR×100）",
    11171: "微笑",
    12332: "微笑Ⅱ",
    13471: "冷血",
    11163: "隐身（ステルス）",
    2027: "核心回路 ATS 提升",
    709: "暴击伤害增加",
    8057: "AT UP（行动提前）",
    12309: "戦闘不能回避",
}

ATTR_ZH = {
    1: "HP", 2: "最大HP", 3: "EP", 4: "最大EP", 5: "CP",
    6: "STR", 7: "DEF", 8: "ATS", 9: "ADF", 10: "SPD",
    11: "MOV", 12: "DEX", 13: "AGL", 14: "RNG",
    15: "命中", 16: "命中追加率", 17: "回避", 18: "回避追加率",
    19: "暴击", 20: "暴击伤害", 21: "暴击率",
    22: "经验追加", 23: "经验追加率", 24: "总伤害率", 25: "总伤害值",
    26: "最终减伤率", 27: "最终减伤值", 31: "友情", 32: "幸运",
}

ENTITY_TYPE_ZH = {
    0: "战技", 1: "魔法", 2: "攻击", 3: "被动", 4: "指挥/光环",
}


def _enum(src, name):
    m = re.search(r"enum\s+%s\s*\{(.*?)\n\t\}" % name, src, re.S)
    out = {}
    if not m:
        return out
    for k, v in re.findall(r"(\w+)\s*=\s*(0x[0-9A-Fa-f]+|\d+)", m.group(1)):
        try:
            out[int(v, 0)] = k
        except ValueError:
            pass
    return out


def main():
    with io.open(SRC, encoding="utf-8") as f:
        src = f.read()
    cases = _enum(src, "StatusCase")
    attrs = _enum(src, "RoleAttribute")
    with io.open(STATUS_CASES, encoding="utf-8") as f:
        status_case = json.load(f)
    out = {
        "cases": {str(k): {"enum": v, "zh": CASE_ZH.get(k, v)}
                  for k, v in sorted(cases.items())},
        "statuses": {str(k): v for k, v in STATUS_ZH.items()},
        "status_case": {str(k): int(v) for k, v in status_case.items()},
        "attrs": {str(k): ATTR_ZH.get(k, v)
                  for k, v in sorted(attrs.items())},
        "entypes": {str(k): v for k, v in ENTITY_TYPE_ZH.items()},
    }
    with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("status_labels.json: cases=%d statuses=%d attrs=%d -> %s"
          % (len(out["cases"]), len(out["statuses"]),
             len(out["attrs"]), OUT))


if __name__ == "__main__":
    main()
