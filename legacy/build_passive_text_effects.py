# -*- coding: utf-8 -*-
"""从被动说明文本抽取**可确定实现**的数值效果 → passive_text_effects.json。

目前只收语义明确、无歧义的条目：
  counter_crit / counter_crit_extra
    「カウンター発動時のクリティカル率/ダメージ+N%」
      → 仅在反击（カウンター）伤害计算时生效。
后续可继续扩展其它 family（HP阈值、行动结束 survive 等）。

用法（cwd = stageA/servers）：
    uv run --offline python build_passive_text_effects.py
"""
import io
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "passive_text_effects.json")

_RE_COUNTER_CRIT = re.compile(
    r"カウンター発動時のクリティカル率\s*[+＋]?\s*(\d+)\s*%")
_RE_COUNTER_CE = re.compile(
    r"カウンター発動時のクリティカルダメージ\s*[+＋]?\s*(\d+)\s*%")
# 行動終了時 戦闘不能回避 N回(/Mターン)
#   [^0-9]{0,3} 只允许「(黒)」「」」这类短修饰，避免把
#   「戦闘不能回避効果を発動する時、3回」误当成授予 3 回。
_RE_SURVIVE = re.compile(
    r"戦闘不能回避[^0-9]{0,3}(\d+)\s*回"
    r"(?:\s*/\s*(\d+)\s*ターン)?")
_RE_CHANCE = re.compile(r"(\d+)\s*%\s*の確率")
# 微笑系文本（add 里没有 1068 的版本）：クラフト使用時に付与
_SMILE_TXT = {"微笑Ⅱ": 12332, "微笑": 11171, "冷血": 13471}
_RE_SMILE_GRANT = re.compile(
    r"クラフトを使用すると[^\n]*「(微笑Ⅱ|微笑|冷血)」\s*/\s*(\d+)\s*ターン")
_RE_SMILE_DMG = re.compile(r"ダメージ\s*[+＋]\s*(\d+)\s*%")
# 行动结束：味方全体 CP+N、敌全体 CP-N
_RE_CP_TRADE = re.compile(
    r"行動終了時、戦場の味方全体がCP\s*[+＋]\s*(\d+)、"
    r"戦場の敵全体がCP\s*[-−]\s*(\d+)")


def _smile_text_effects(text, add_cases):
    """文本版微笑（1322111/1322191）：返回 {status,turns,dmg} 或 None。

    只认**顶层**的「クラフトを使用すると…「微笑」/Nターンを付与」行。
    """
    if 1068 in add_cases:
        return None              # add 已有微笑，避免双计
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("・") or line.startswith("※"):
            continue
        m = _RE_SMILE_GRANT.search(line)
        if not m:
            continue
        status = _SMILE_TXT[m.group(1)]
        turns = int(m.group(2))
        # 伤害值在同一块的后续行里（1./A. 均可）
        tail = text[text.find(line) + len(line):]
        md = _RE_SMILE_DMG.search(tail)
        if not md:
            return None
        return {"status": status, "turns": turns, "dmg": int(md.group(1))}
    return None


_RE_ON_DMG_CP = re.compile(r"CP\s*[+＋]\s*(\d+)")
_RE_ON_DMG_AT = re.compile(r"AT\s*[+＋]\s*(\d+)")
_RE_CRIT_DMG = re.compile(r"クリティカルダメージ\s*[+＋]\s*(\d+)\s*%")
_RE_CRAFT_DMG = re.compile(r"攻撃クラフトダメージ\s*[+＋]\s*(\d+)\s*%")
_RE_TAKEN_DMG = re.compile(r"被ダメージ\s*[-−]\s*(\d+)\s*[%％]")


_GRANT_MARK = ("次の効果", "を付与する", "を獲得する", "を発動する")


def _on_damage_effects(text):
    """「敵にダメージを与えると CP+N、AT+M」——仅**授予块之前**的顶层编号行。"""
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("・") or line.startswith("※"):
            continue
        if any(k in line for k in _GRANT_MARK):
            return None          # 后面都是某个授予 buff 的内容
        if not re.match(r"^\d+[.．]", line):
            continue
        if "ダメージを与えると" not in line:
            continue
        mc = _RE_ON_DMG_CP.search(line)
        ma = _RE_ON_DMG_AT.search(line)
        if mc and ma:
            return {"cp": int(mc.group(1)), "at": int(ma.group(1))}
    return None


def _text_stats_effects(text):
    """**授予块之前**的顶层编号行里的常驻数值。

    一旦出现「次の効果/付与/獲得/得る/発動」行，后面的编号行都是该
    buff 的内容（161271 傀儡の守護、162081 改造オーブメント），不能
    当常驻被动。
    """
    out = {}
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("・") or line.startswith("※"):
            continue
        if any(k in line for k in _GRANT_MARK):
            break
        if not re.match(r"^\d+[.．]", line):
            continue
        if any(k in line for k in ("時", "場合", "使用", "発動", "確率",
                                   "ターン", "付与", "獲得", "与えると",
                                   "受けた")):
            continue
        m = _RE_CRIT_DMG.search(line)
        if m:
            out["crit_extra"] = out.get("crit_extra", 0) + int(m.group(1))
        m = _RE_CRAFT_DMG.search(line)
        if m:
            out.setdefault("dmg_rows", []).append(
                [0, 2, int(m.group(1)), int(m.group(1))])
        m = _RE_TAKEN_DMG.search(line)
        if m:
            out.setdefault("attr_pct", {})["26"] = (
                out.get("attr_pct", {}).get("26", 0) + int(m.group(1)))
    return out


# 行動終了時 具名护盾「アリスシールド」2回/3ターン
_RE_END_SHIELD = re.compile(
    r"行動終了時[^\n]*?「([^」]*シールド[^」]*)」\s*(\d+)\s*回"
    r"\s*/\s*(\d+)\s*ターン")


def _action_end_shield_effects(text):
    """顶层行动结束行里的具名护盾。target 只在行内出现味方全体时给全队。"""
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("・") or line.startswith("※"):
            continue
        if "行動終了時" not in line:
            continue
        m = _RE_END_SHIELD.search(line)
        if not m:
            continue
        chance = 100
        mc = _RE_CHANCE.search(line)
        if mc:
            chance = int(mc.group(1))
        return {"name": m.group(1), "uses": int(m.group(2)),
                "turns": int(m.group(3)), "chance": chance,
                "target": "party" if "味方全体" in line else "self"}
    return None


_RE_END_CP = re.compile(r"行動終了時、\s*(?:自身に)?CP\s*[+＋]\s*(\d+)")
_RE_END_CP_LOW = re.compile(
    r"毎ターンの行動終了時にCPが\s*(\d+)\s*未満の場合、CP\s*[+＋]\s*(\d+)")


def _action_end_cp_effects(text):
    """顶层「行動終了時、CP+N」+「毎ターン…CPがN未満→CP+M」。

    后者常见于 ・ bullet（163311/163348 系），是独立被动而非 buff 内容，
    用「毎ターン」关键词单独识别。
    """
    direct = None
    low = None
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        m = _RE_END_CP_LOW.search(line)
        if m:
            low = {"below": int(m.group(1)), "cp": int(m.group(2))}
            continue
        if line.startswith("・") or line.startswith("※"):
            continue
        if "行動終了時" not in line:
            continue
        m = _RE_END_CP.search(line)
        if m:
            direct = {"cp": int(m.group(1))}
    return direct, low


_RE_TURN_CP = re.compile(r"毎ターンCP\s*[+＋]\s*(\d+)")
_RE_TURN_CP_BELOW = re.compile(r"行動開始時にCPが\s*(\d+)\s*未満")


def _turn_cp_effects(text):
    """「毎ターンCP+N」+「行動開始時にCPがN未満」条件（制圧準備/バレットレイン）。"""
    cp = 0
    below = 0
    for line in text.split("\n"):
        m = _RE_TURN_CP.search(line)
        if m:
            cp = max(cp, int(m.group(1)))
        m = _RE_TURN_CP_BELOW.search(line)
        if m:
            below = max(below, int(m.group(1)))
    return cp, below


_RE_HURT_SELF = re.compile(
    r"ダメージを受ける度にAT\s*[+＋]\s*(\d+)\s*/\s*CP\s*[+＋]\s*(\d+)")
_RE_HURT_SELF_CP = re.compile(r"ダメージを受ける度にCP\s*[+＋]\s*(\d+)")


def _on_hurt_self_effects(text):
    """「ダメージを受ける度にAT+N/CP+M」（精度向上 4 条等）。"""
    at = 0
    cp = 0
    for line in text.split("\n"):
        m = _RE_HURT_SELF.search(line)
        if m:
            at = max(at, int(m.group(1)))
            cp = max(cp, int(m.group(2)))
            continue
        m = _RE_HURT_SELF_CP.search(line)
        if m:
            cp = max(cp, int(m.group(1)))
    return at, cp


_RE_ENEMY_PROC = re.compile(
    r"(\d+)%の確率で戦場の敵全体の戦闘不能回避効果"
    r"(?:（[^）]*）)?を解除するとともにCP\s*[-−]\s*(\d+)")


def _enemy_scope_proc(text):
    """敵全体被動的第 2 条：クラフト伤害/目标回避时概率清回避+敌CP-N。"""
    m = _RE_ENEMY_PROC.search(text)
    if not m:
        return None
    return {"chance": int(m.group(1)), "cp": int(m.group(2)),
            "clear_survive": 1}


_RE_DMG_ENEMY_CP = re.compile(
    r"ダメージ与える時、対象の敵のCP\s*[-−]\s*(\d+)、"
    r"自身にAT\s*[+＋]\s*(\d+)")
_RE_HURT_ENEMY_CP = re.compile(
    r"被ダメージ時、戦場の敵全体のCP\s*[-−]\s*(\d+)、"
    r"自身にAT\s*[+＋]\s*(\d+)")


def _enemy_cp_effects(text):
    """「与伤害时目标敌CP-30+自身AT」「被伤害时敌全体CP-30+自身AT」。"""
    dmg = hurt = None
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("・") or line.startswith("※"):
            continue
        m = _RE_HURT_ENEMY_CP.search(line)
        if m:
            hurt = {"enemy_cp": int(m.group(1)), "at": int(m.group(2))}
            continue
        m = _RE_DMG_ENEMY_CP.search(line)
        if m:
            dmg = {"enemy_cp": int(m.group(1)), "at": int(m.group(2))}
    return dmg, hurt


_RE_ON_USE_CP = re.compile(
    r"「([^」]+)」を使用する時、戦場の敵全体のCP\s*[-−]\s*(\d+)")


def _on_use_enemy_cp(text):
    """「<技能名>」を使用する時、戦場の敵全体 CP-N。"""
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("・") or line.startswith("※"):
            continue
        m = _RE_ON_USE_CP.search(line)
        if m:
            return {"skill": m.group(1), "enemy_cp": int(m.group(2))}
    return None


_RE_USE_FORCE_CRIT = re.compile(
    r"「([^」]+)」を使用する時、(\d+)%の確率で"
    r"与ダメージが必ずクリティカルダメージになる(?:/(\d+)ターン)?")
_RE_USE_SELF_AT = re.compile(
    r"「([^」]+)」を使用して敵にダメージを与える時、自身にAT\s*[+＋]\s*(\d+)")
_RE_AT15 = re.compile(
    r"クラフト/アーツ攻撃/道具使用後、(\d+)%の確率で"
    r"ターンの行動終了時にAT\s*[+＋]\s*(\d+)")


def _on_use_effects(text):
    """指定技能使用时的必暴击 / AT，以及战技/魔法后行动结束 AT 概率。"""
    force = self_at = at15 = None
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("・") or line.startswith("※"):
            continue
        m = _RE_USE_FORCE_CRIT.search(line)
        if m:
            force = {"skill": m.group(1), "chance": int(m.group(2)),
                     "turns": int(m.group(3) or 1)}
        m = _RE_USE_SELF_AT.search(line)
        if m:
            self_at = {"skill": m.group(1), "at": int(m.group(2))}
        m = _RE_AT15.search(line)
        if m:
            at15 = {"chance": int(m.group(1)), "at": int(m.group(2))}
    return force, self_at, at15


_RE_CLEANSE_SELF1 = re.compile(
    r"被ダメージ後、自身の状態異常(?:/能力低下)?効果を解除")
_RE_CLEANSE_SELF2 = re.compile(
    r"ダメージを受けた時、(\d+)\s*[%％]\s*の確率で"
    r"自身(?:の)?全状態異常(?:/能力低下)?解除")


def _hurt_cleanse_effects(text):
    """被伤害后解除**自身**状态异常/能力低下。返回 {chance} 或 None。

    只认两种明确句式；「敵全体の戦闘不能回避を解除」「味方全体の状態異常
    を解除」等不是自身净化，不能误收。
    """
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("・") or line.startswith("※"):
            continue
        if _RE_CLEANSE_SELF1.search(line):
            return {"chance": 100}
        m = _RE_CLEANSE_SELF2.search(line)
        if m:
            return {"chance": int(m.group(1))}
    return None


def _cleanse_family_effects(text):
    """返回 (on_use_cleanse, on_hurt_enemy_survive_clear, party_cleanse)。"""
    on_use = None
    enemy_surv = None
    party = None
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("・") or line.startswith("※"):
            continue
        if "クラフトを使用すると全状態異常を解除" in line:
            on_use = {"chance": 100}
        if ("被ダメージ時" in line and "敵全体の戦闘不能回避を解除" in line):
            m = re.search(r"(\d+)\s*[%％]\s*の確率", line)
            mc = re.search(r"敵のCP\s*[-−]\s*(\d+)", line)
            enemy_surv = {"chance": int(m.group(1)) if m else 100,
                          "cp": int(mc.group(1)) if mc else 0}
        if "味方全体の戦闘不能以外の状態異常を解除" in line:
            party = {
                "on_attack": ("通常攻撃" in line or "クラフト" in line
                              or "道具使用時" in line),
                "on_hurt": "被ダメージ時" in line,
                "on_evade": "攻撃回避時" in line,
            }
    return on_use, enemy_surv, party


def _cp_trade_effects(text):
    """顶层「行動終了時、味方全体CP+10、敵全体CP-10」。"""
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("・") or line.startswith("※"):
            continue
        m = _RE_CP_TRADE.search(line)
        if m:
            return {"party": int(m.group(1)), "enemy": int(m.group(2))}
    return None
# 行动结束的两种写法；「敵のターン終了時」不在此列（不是自身行动结束）
_MARKERS = ("行動終了時", "自身のターン終了時")
# 条件句：行动结束时的授予若依赖「発動した場合/する時」等，不能按无条件实现
_COND = ("発動した場合", "発動する時", "発動させた時", "場合")

# 戦闘開始時に得る「1回だけ戦闘不能寸前にHPが1で止まる/回復」
_RE_FATAL = re.compile(
    r"1回だけ戦闘不能(?:になる)?寸前にHPが1(?:で止まる|回復)")
_FATAL_SKIP = ("場合", "発動中", "使用", "ターン終了時", "行動終了時",
               "回避した時", "以上の時", "受けた時", "カウンター",
               "成功すると", "与えると")


def _fatal_passive_effects(text):
    """顶层条目的「1回だけ致死耐え」。条件/触发型（使用する時/回避時等）跳过。

    target 取首行头部（補助クラフト（Passive）：味方全体/自身）。
    turns：显式 /Nターン 或「戦闘開始時からNターンの間」，0=永续。
    """
    out, seen = [], set()
    header = text.split("\n", 1)[0]
    target = "party" if "味方全体" in header else "self"
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("・") or line.startswith("※") \
                or line.startswith("-"):
            continue
        m = _RE_FATAL.search(line)
        if not m:
            continue
        prefix = line[:m.start()]
        if any(k in prefix for k in _FATAL_SKIP):
            continue
        turns = 0
        mw = re.search(r"戦闘開始時から\s*(\d+)\s*ターンの間", line)
        if mw:
            turns = int(mw.group(1))
        tail = line[m.end():].split("。")[0]
        md = re.search(r"/(\d+)\s*ターン", tail)
        if md:
            turns = max(turns, int(md.group(1)))
        ent = {"count": 1, "turns": turns, "target": target}
        key = tuple(sorted(ent.items()))
        if key in seen:
            continue
        seen.add(key)
        out.append(ent)
    return out


def _action_end_effects(text, typ):
    """从**顶层行**（跳过・bullet/授予状态内部）抽取行动结束 survive。

    只取「行動終了時/自身のターン終了時」之后第一条句号前的子句；
    前缀含「発動中」（如完全防御・改を発動中は）或子句含条件句的条目
    无法无条件实现，跳过。没有「/Mターン」的条目视为**永续计数**
    （turns=0），与 1058 戦闘不能回避的原语义一致。
    """
    out, seen = [], set()
    for line in text.split("\n"):
        line = line.strip()
        if not line or line.startswith("・") or line.startswith("-"):
            continue
        marker = None
        for mk in _MARKERS:
            if mk in line:
                marker = mk
                break
        if not marker:
            continue
        head, _, tail = line.partition(marker)
        if "発動中" in head:
            continue
        clause = tail.split("。")[0]
        if any(c in clause for c in _COND):
            continue
        m = _RE_SURVIVE.search(clause)
        if not m:
            continue
        chance = 100
        mc = _RE_CHANCE.search(clause) or _RE_CHANCE.search(tail)
        if mc:
            chance = int(mc.group(1))
        count = int(m.group(1))
        turns = int(m.group(2)) if m.group(2) else 0
        if "味方全体" in line:
            target = "party"
        elif "自身" in line:
            target = "self"
        else:
            target = "party" if int(typ or 0) == 4 else "self"
        mw = re.search(r"戦闘開始時から\s*(\d+)\s*ターンの間", line)
        window = int(mw.group(1)) if mw else 0
        ent = {"chance": chance, "count": count,
               "turns": turns, "target": target, "window": window}
        key = tuple(sorted(ent.items()))
        if key in seen:
            continue
        seen.add(key)
        out.append(ent)
    return out


def _add_cases():
    """每技能 add 行实际使用的 status case 集合（用于避免文本/数值双计）。"""
    import json as _j
    with io.open(os.path.join(HERE, "skill_adds.json"),
                 encoding="utf-8") as f:
        adds = _j.load(f)
    with io.open(os.path.join(HERE, "status_meta.json"),
                 encoding="utf-8") as f:
        meta = _j.load(f)
    out = {}
    for sid, rows in adds.items():
        cases = set()
        for row in rows or []:
            try:
                aid = int(row[0])
            except (TypeError, ValueError, IndexError):
                continue
            cases.add(int((meta.get(str(aid)) or {}).get("case") or 0))
        out[str(sid)] = cases
    return out


def main():
    with io.open(os.path.join(HERE, "skill_passive_texts.json"),
                 encoding="utf-8") as f:
        texts = json.load(f)
    with io.open(os.path.join(HERE, "skill_passives.json"),
                 encoding="utf-8") as f:
        passives = json.load(f)
    try:
        with io.open(os.path.join(HERE, "passive_enemy_debuffs.json"),
                     encoding="utf-8") as f:
            enemy_ids = {int(k) for k in json.load(f).keys()}
    except (OSError, ValueError):
        enemy_ids = set()
    add_cases = _add_cases()
    out = {}
    for sid, rec in texts.items():
        text = rec.get("note1") or ""
        typ = int((passives.get(str(sid)) or {}).get("type") or 0)
        ent = {}
        m = _RE_COUNTER_CRIT.search(text)
        if m:
            ent["counter_crit"] = int(m.group(1))
        m = _RE_COUNTER_CE.search(text)
        if m:
            ent["counter_crit_extra"] = int(m.group(1))
        # 技能 add 里已有 1058（戦闘不能回避）时，文本描述的通常就是同一条
        # 效果——再按文本加一遍会双计。只在 add 完全没有 1058 时才用文本。
        cases = add_cases.get(str(sid), set())
        has_survive_add = 1058 in cases
        ae = ([] if int(sid) in enemy_ids or has_survive_add
              else _action_end_effects(text, typ))
        if ae:
            ent["survive_action_end"] = ae
        fp = ([] if int(sid) in enemy_ids or has_survive_add
              else _fatal_passive_effects(text))
        if fp:
            ent["survive_passive"] = fp
        st = _smile_text_effects(text, cases)
        if st:
            ent["smile_text"] = st
        if not st and 1068 not in cases:
            od = _on_damage_effects(text)
            if od:
                ent["on_damage_cp_at"] = od
        # 常驻数值只在 add 完全没有对应 case 时用文本（防止双计）
        if not (cases & {1068, 1080, 702, 538, 678, 706, 707}):
            ts = _text_stats_effects(text)
            if cases & {768, 769, 770, 771, 772, 773}:
                # event23 盾本身就是减伤，文本「被ダメージ-50%」就是它
                ts.pop("attr_pct", None)
            if ts:
                ent["text_stats"] = ts
        ct = _cp_trade_effects(text)
        if ct:
            ent["action_end_cp_trade"] = ct
        _ecp, _ecpl = _action_end_cp_effects(text)
        if _ecp:
            ent["action_end_cp"] = _ecp
        if _ecpl:
            ent["action_end_cp_low"] = _ecpl
        _tcp, _tcpl = _turn_cp_effects(text)
        if _tcp:
            ent["turn_cp"] = _tcp
        if _tcpl:
            ent["turn_cp_below"] = _tcpl
        _ha, _hc = _on_hurt_self_effects(text)
        if _ha:
            ent["on_hurt_self_at"] = _ha
        if _hc:
            ent["on_hurt_self_cp"] = _hc
        _eprc = _enemy_scope_proc(text)
        if _eprc:
            ent["enemy_proc"] = _eprc
        _edc, _ehc = _enemy_cp_effects(text)
        if _edc:
            ent["on_damage_enemy_cp"] = _edc
        if _ehc:
            ent["on_hurt_enemy_cp"] = _ehc
        _ouc = _on_use_enemy_cp(text)
        if _ouc:
            ent["on_use_enemy_cp"] = _ouc
        _frc, _sat, _a15 = _on_use_effects(text)
        if _frc:
            ent["on_use_force_crit"] = _frc
        if _sat:
            ent["on_use_self_at"] = _sat
        if _a15:
            ent["action_end_at15"] = _a15
        _clean = _hurt_cleanse_effects(text)
        if _clean:
            ent["on_hurt_cleanse"] = _clean
        _ouc2, _esv, _pc = _cleanse_family_effects(text)
        if _ouc2:
            ent["on_use_cleanse"] = _ouc2
        if _esv:
            ent["on_hurt_enemy_survive_clear"] = _esv
        if _pc:
            ent["party_cleanse"] = _pc
        if not (cases & {768, 769, 770, 771, 772, 773}):
            _esh = _action_end_shield_effects(text)
            if _esh:
                ent["action_end_shield"] = _esh
        if ent:
            if "counter_crit" in ent or "counter_crit_extra" in ent:
                ent["_text"] = (
                    _RE_COUNTER_CRIT.search(text).group(0)
                    if _RE_COUNTER_CRIT.search(text)
                    else _RE_COUNTER_CE.search(text).group(0))
            out[str(int(sid))] = ent
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, sort_keys=True)
    print("passive_text_effects.json：%d 条 -> %s" % (len(out), OUT))


if __name__ == "__main__":
    main()
