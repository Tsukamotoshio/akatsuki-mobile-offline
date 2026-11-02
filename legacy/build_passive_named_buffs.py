# -*- coding: utf-8 -*-
"""从被动说明文本抽取「具名 buff」的数值内容 → passive_named_buffs.json。

具名 buff 例：
  傀儡の守護（攻撃クラフト伤害/被伤害时 40%，1 回合）
  白銀の守護・EX/極/SP（特定 S 技给队友，Lv1/4-6 回合）
  狂気（特定战技 40%，2 回合）
文本结构：授予行 + 后续 ・ 行是 buff 内容。只收**可数值化**的内容：
  被ダメージ-N%、ダメージ+N%、クリティカルダメージ/率、
  攻撃クラフト/アーツ伤害、STR/ATS/DEF/ADF/SPD/命中/回避、
  行動終了時CP、与/被伤害时CP、戦闘不能回避、完全防御。
道具/领域贯通/追撃/ステルス等暂不建模，直接忽略。

用法（cwd = stageA/servers）：
    uv run --offline python build_passive_named_buffs.py
"""
import io
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "passive_named_buffs.json")

# 「次の効果「NAME」レベルN/Mターン」「「NAME」/Mターンを得る」
_RE_GRANT = re.compile(
    r"「([^」]{1,24})」\s*(?:レベル\s*(\d+))?\s*/\s*(\d+)\s*ターン")
_RE_CHANCE = re.compile(r"(\d+)\s*%の確率")
_RE_SKILL = re.compile(r"「([^」]{1,24})」を使用")

_RE_TAKEN = re.compile(r"被ダメージ\s*[-−]\s*(\d+)\s*[%％]")
_RE_CRIT_DMG = re.compile(r"クリティカルダメージ\s*[+＋]\s*(\d+)\s*[%％]")
_RE_CRIT = re.compile(r"クリティカル率\s*[+＋]\s*(\d+)\s*[%％]")
_RE_CRAFT_DMG = re.compile(r"攻撃クラフトダメージ\s*[+＋]\s*(\d+)\s*[%％]")
_RE_ARTS_DMG = re.compile(r"アーツダメージ\s*[+＋]\s*(\d+)\s*[%％]")
_RE_DMG = re.compile(r"(?<!クリティカル)(?<!クラフト)(?<!アーツ)(?<!被)"
                     r"ダメージ\s*[+＋]\s*(\d+)\s*[%％]")
_RE_HIT = re.compile(r"命中率\s*[+＋]\s*(\d+)\s*[%％]")
_RE_AVOID = re.compile(r"回避率\s*[+＋]\s*(\d+)\s*[%％]")
_RE_ATTR = re.compile(r"(STR|ATS|DEF|ADF|SPD|DEX|AGL)\s*[+＋]\s*(\d+)\s*[%％]")
_RE_END_CP = re.compile(r"行動終了時、?CP\s*[+＋]\s*(\d+)")
_RE_HIT_CP = re.compile(
    r"(?:敵にダメージを与える|ダメージを与える)、?または敵のダメージを受けた時、?"
    r"CP\s*[+＋]\s*(\d+)")
_RE_SURVIVE = re.compile(r"戦闘不能回避\s*(\d+)\s*回"
                         r"(?:\s*/\s*(\d+)\s*ターン)?")
_RE_SHIELD = re.compile(r"完全防御\s*(\d+)\s*回"
                        r"(?:\s*/\s*(\d+)\s*ターン)?")

_ATTR_ID = {"STR": "6", "DEF": "7", "ATS": "8", "ADF": "9",
            "SPD": "10", "DEX": "12", "AGL": "13"}

# battle_start 型具名 buff 与源技能 add 状态逐条对账后的差值（wa201）。
# add 已覆盖的维度不再发放；这里只列**文本有、add 没有**的部分。
# 旋風系的 survive 6 回已经由 passive_text_effects 的 survive_action_end
# 实现，不能重复列在这里。
_BS_DELTA = {
    "咆哮": {"crit_extra": 100},
    "狂喜乱舞": {"crit_extra": 100},
    "旋風・EX": {"attr_pct": {"18": 25}, "crit_extra": 100},
    "旋風・SP": {"attr_pct": {"18": 25}, "crit_extra": 100},
    "旋風・改": {"attr_pct": {"18": 25}, "crit_extra": 140},
    "旋風・極": {"attr_pct": {"18": 25}, "crit_extra": 100},
    "風の導き": {"action_end_cp": 30},
}

# 狂気（アイリ）：add 只有伤害+100/300/500/700，狂気本体全在文本里。
# 这里补数值部分；ステルス/領域貫通 由 battle 侧处理。
# 142521-4（味方全体被动）战斗开始发狂気；142511-4（自身被动）只在
# ブレードメイデン 使用 / 回避成功 时发（不写进 sources，避免开场误发）。
# sid -> (被伤害减少无视%, 追撃概率%)
_KYOKI = {
    "142511": (40, 40),
    "142512": (60, 60),
    "142513": (80, 80),
    "142514": (100, 100),
    "142521": (40, 40),
    "142522": (60, 60),
    "142523": (80, 80),
    "142524": (100, 100),
}
_KYOKI_BATTLE_START = ["142521", "142522", "142523", "142524"]


def _kyoki_effects(ignore, chance):
    return {
        "dmg_reduce_ignore": ignore,
        # 領域貫通（地/水/火/風/時/空）——本服没有领域系统，数值保留，
        # battle 侧只写日志；实际减伤无视仍由 dmg_reduce_ignore 执行。
        "domain_pierce": ignore,
        "pursuit": {"chance": chance, "hits": 6, "stat": 13,
                    "mult": 3600, "cp": 10},
    }


def _trigger(line):
    if any(k in line for k in ("解除/無効", "無効化", "無効にする")):
        return None
    chance = 100
    m = _RE_CHANCE.search(line)
    if m:
        chance = int(m.group(1))
    skill = None
    ms = _RE_SKILL.search(line)
    if ms:
        skill = ms.group(1)
    if "戦闘開始時" in line:
        trig = "battle_start"
    elif "行動終了時" in line:
        trig = "action_end"
    elif "ダメージを与える" in line and "ダメージを受けた" in line:
        trig = "on_damage_or_hurt"
    elif "ダメージを与え" in line:
        trig = "on_damage"
    elif "被ダメージ" in line or "ダメージを受けた" in line:
        trig = "on_hurt"
    elif "アーツ攻撃時" in line or "アーツを使用" in line:
        trig = "on_arts"
    elif "回避成功" in line or "カウンター" in line:
        return None
    elif "クラフトを使用" in line or "クラフト使用時" in line \
            or "使用すると" in line or "使用時" in line:
        trig = "on_craft"
    else:
        return None
    # 目标看“授予对象”，不能因为句子里提到“敵にダメージ”就判成敌方
    if "味方全体" in line and "次の効果" in line:
        target = "party"
    elif "敵全体" in line and "次の効果" in line:
        target = "enemy"
    elif "対象となる敵に" in line or "敵に次の効果" in line:
        target = "enemy"
    else:
        target = "self"
    if trig in ("on_damage", "on_hurt", "on_damage_or_hurt"):
        skill = None
    return {"trigger": trig, "chance": chance,
            "target": target, "skill": skill}


def _effects(lines, start, allow_numbered=False):
    eff = {"attr_pct": {}}
    i = start
    while i < len(lines):
        raw = lines[i].strip()
        if raw.startswith("・"):
            line = raw[1:].strip()
        elif allow_numbered and re.match(
                r"^\s*(?:\d+[.．]|[A-Za-z][.．])", raw):
            line = re.sub(r"^\s*(?:\d+[.．]|[A-Za-z][.．])",
                          "", raw).strip()
        elif raw.startswith("※") or not raw:
            i += 1
            continue
        else:
            break
        m = _RE_TAKEN.search(line)
        if m:
            eff["attr_pct"]["26"] = eff["attr_pct"].get("26", 0) + int(m.group(1))
        m = _RE_CRIT_DMG.search(line)
        if m:
            eff["crit_extra"] = eff.get("crit_extra", 0) + int(m.group(1))
        m = _RE_CRIT.search(line)
        if m:
            eff["crit"] = eff.get("crit", 0) + int(m.group(1))
        m = _RE_CRAFT_DMG.search(line)
        if m:
            eff.setdefault("dmg_rows", []).append(
                [0, 2, int(m.group(1)), int(m.group(1))])
        m = _RE_ARTS_DMG.search(line)
        if m:
            eff.setdefault("dmg_rows", []).append(
                [0, 3, int(m.group(1)), int(m.group(1))])
        m = _RE_DMG.search(line)
        if m:
            eff["dmg_pct"] = eff.get("dmg_pct", 0) + int(m.group(1))
        m = _RE_HIT.search(line)
        if m:
            eff["attr_pct"]["16"] = eff["attr_pct"].get("16", 0) + int(m.group(1))
        m = _RE_AVOID.search(line)
        if m:
            eff["attr_pct"]["18"] = eff["attr_pct"].get("18", 0) + int(m.group(1))
        for am in _RE_ATTR.finditer(line):
            k = _ATTR_ID[am.group(1)]
            eff["attr_pct"][k] = eff["attr_pct"].get(k, 0) + int(am.group(2))
        m = _RE_END_CP.search(line)
        if m:
            eff["action_end_cp"] = eff.get("action_end_cp", 0) + int(m.group(1))
        m = _RE_HIT_CP.search(line)
        if m:
            eff["on_damage_cp"] = eff.get("on_damage_cp", 0) + int(m.group(1))
            eff["on_hurt_cp"] = eff.get("on_hurt_cp", 0) + int(m.group(1))
        m = _RE_SURVIVE.search(line)
        if m:
            eff["survive"] = {"count": int(m.group(1)),
                              "turns": int(m.group(2) or 0)}
        m = _RE_SHIELD.search(line)
        if m:
            eff["shield"] = {"uses": int(m.group(1)),
                             "turns": int(m.group(2) or 1)}
        i += 1
    if not eff["attr_pct"]:
        eff.pop("attr_pct")
    return eff, i


def main():
    with io.open(os.path.join(HERE, "skill_passive_texts.json"),
                 encoding="utf-8") as f:
        texts = json.load(f)
    out = {}
    for sid, rec in texts.items():
        lines = (rec.get("note1") or "").split("\n")
        for idx, line in enumerate(lines):
            # ・行 / A.E. 这种是上一个 buff 的内容，不是独立的授予行
            if re.match(r"^\s*(?:・|[A-Za-z][.．])", line):
                continue
            m = _RE_GRANT.search(line)
            if not m:
                continue
            name, level, turns = m.group(1), int(m.group(2) or 1), int(m.group(3))
            trig = _trigger(line)
            if not trig or trig["target"] == "enemy":
                continue
            numbered = bool(re.match(r"^\s*\d+[.．]", line))
            eff, _ = _effects(lines, idx + 1,
                              allow_numbered=not numbered)
            if not eff:
                continue
            key = name
            ent = out.setdefault(key, {
                "name": name, "turns": turns, "level": level,
                "trigger": trig["trigger"], "chance": trig["chance"],
                "target": trig["target"], "skill": trig["skill"],
                "effects": {}, "sources": []})
            # 同名 buff 的多条定义通常一致；保留第一条，避免不同版本
            # 的追加效果（如被ダメージ+50%）污染主体数值。
            if not ent["effects"]:
                ent["effects"] = eff
            if str(sid) not in ent["sources"]:
                ent["sources"].append(str(sid))
    for key, eff in _BS_DELTA.items():
        if key in out:
            out[key]["battle_start_effects"] = eff
    # 狂気：A-E 是字母编号的内容行，通用解析器只认「・」行；
    # 单独建表（142521-4 的差异只在无视减伤/追撃概率）。
    _ks = sorted(_KYOKI_BATTLE_START)
    _base = _kyoki_effects(*_KYOKI[_ks[0]])
    out["狂気"] = {
        "name": "狂気", "turns": 2, "level": 1,
        "trigger": "battle_start", "chance": 100, "target": "party",
        "skill": None, "effects": _base,
        "sources": _ks,
        "source_effects": {sid: _kyoki_effects(*_KYOKI[sid])
                           for sid in sorted(_KYOKI)},
    }
    # ③⁸⁴ 具名 buff 的战斗状态图标：design_6 status 190001-190070
    # （tools/skillfix/build_passive_icons.py 生成；case=Basic、无效果）
    # ③⁸⁵ Command 具名 debuff：数据在 command_named_buffs.json，
    # 触发/目标/数值由 battle._command_named_* 使用。
    _cmd_path = os.path.join(HERE, "command_named_buffs.json")
    if os.path.exists(_cmd_path):
        with io.open(_cmd_path, encoding="utf-8") as f:
            _cmd = json.load(f)
        out.update(_cmd)
        print("command named buffs: %d 个已合并" % len(_cmd))
    _icon_path = os.path.join(HERE, "passive_icon_status.json")
    if os.path.exists(_icon_path):
        with io.open(_icon_path, encoding="utf-8") as f:
            _icons = json.load(f)
        _hit = 0
        for key, ent in out.items():
            ic = _icons.get(key)
            if not ic:
                continue
            ent["icon_status"] = int(ic["status"])
            ent["icon_sprite"] = ic.get("sprite") or ""
            ent["icon_sprite_id"] = int(ic.get("sprite_id") or 0)
            _hit += 1
        print("passive icon: %d/%d 个具名 buff 已配图标"
              % (_hit, len(out)))
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, sort_keys=True)
    print("passive_named_buffs.json：%d 个具名 buff -> %s"
          % (len(out), OUT))
    for key in ("傀儡の守護", "白銀の守護・EX", "白銀の守護・極", "狂気"):
        if key in out:
            print(key, out[key]["trigger"], out[key]["chance"],
                  out[key]["turns"], json.dumps(out[key]["effects"],
                                                ensure_ascii=False))


if __name__ == "__main__":
    main()
