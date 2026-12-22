"""主石英的两条能力。表里只有标题和说明文字（quartz._statusDescsOnTitle / Content，没解锁的说明是空的），这里按句式读成效果。纯函数。

abilities 返回 {"opening": [{"chance", "cast", "adds", "_type"}]（开战给的，和被动一样由 passive.py 给）,
  "triggers": [trigger.py 的触发]（由 turn.py 触发）,
  "traits": {名字: 百分比}（一直有、没有图标的）}。adds 的一项和 status.adds 的一样。
"""
import functools
import logging
import re

from . import effect as E
from . import modifier as M
from . import skill as K
from . import status as ST
from . import trigger as Q
from .hero import PERCENT, POINT

ALL, ARTS, BLOWS = 0, 3, 4                                         # → modifier.KINDS
CRITICAL_RATE = 678
GAINS = {"HP": E.GAIN_HP, "EP": E.GAIN_EP, "CP": E.GAIN_CP}
STATS = {"MAXHP": 512, "STR": 516, "DEF": 518, "ATS": 520, "ADF": 522, "SPD": 524, "DEX": 528, "AGL": 530}
ICONS = {512: 2141, 516: 49, 518: 8132, 520: 8166, 522: 521, 524: 2079, 528: 8331, 530: 8362, 519: 119, CRITICAL_RATE: 2512, 706: 2718, M.CRITICAL: 2584, M.BY_TYPE: 9068, M.BY_LOST_HP: 2212, M.OVERCOMING: 710,
         M.HURT_TO_HP: 716, 768: 9291, 770: 68051, 772: 68054, 773: 2072, 1045: 107, ST.BASIC: ST.REGEN}
# ↑ 用 status 表的哪一行显示：尽量挑没有技能在用的，免得和战技的同一个状态互相顶替
PINCH_ICONS = {516: 50, 520: 74, 524: 8302}                       # ピンチ時的另用一行，和开场给的叠
SLEEP_TURNS = 3                                                    # 说明没写几回合，按技能给睡眠最常见的
SURPRISE = 100                                                     # 奇襲：提前这么多格，全队都排到敌人前面
log = logging.getLogger(__name__)


def _add(case, *params, cap=0, chance=100):
    params = [*params, 0, 0, 0, 0, 0, 0][:6]
    return {"id": ICONS.get(case, 0), "case": case, "params": params, "chance": chance, "bonus": 0, "without": [], "cures": [], "cap": cap, "bound": 0, "blocks": [], "harmful": ST.harmful(case, params)}


def _gains(text, turns):
    """说明里列的好处。turns：几回合，0 不限。"""
    out = []
    for names, value, percent in re.findall(r"((?:MAXHP|STR|DEF|ATS|ADF|SPD|DEX|AGL)(?:[・、](?:STR|DEF|ATS|ADF|SPD|DEX|AGL))*)[+＋](\d+)(%?)", text):
        out += [_add(STATS[name], turns, PERCENT if percent else POINT, int(value)) for name in re.split("[・、]", names)]
    for case, pattern in ((706, r"ダメージを最大(\d+)%軽減"), (M.CRITICAL, r"クリティカルダメージ\+(\d+)%")):
        out += [_add(case, turns, *([POINT] if case == 706 else []), int(n)) for n in re.findall(pattern, text)]
    for case, pattern in ((768, r"(\d+)回「完全防御」"), (770, r"物理ダメージ(\d+)回を無効|(\d+)回物理ダメージを完全防御"), (772, r"魔法ダメージ(\d+)回を無効"), (773, r"(\d+)回(?:だけ)?魔法を反射")):
        out += [_add(case, turns, cap=int(m[1] or m[m.lastindex])) for m in re.finditer(pattern, text)]
    for word, value, percent in re.findall(r"(?<![A-Z])([HEC]P)を?(\d+)(%?)(?=を?回復|、EP)", text):
        regen = "ターンの間、HP" in text
        out.append(_add(ST.BASIC, turns, POINT, int(value)) if regen else _add(GAINS[word], PERCENT if percent else POINT, int(value)))
    return out


def _read(title, text):
    """一条能力 → (哪一类, 内容)；没做的返回 None。"""
    def number(pattern, where=text):
        found = re.search(pattern, where)
        return int(found[1]) if found else 0

    turns, below, times = number(r"(\d+)ターン"), number(r"HPが?(\d+)%以下"), number(r"戦闘中(\d+)回まで") or -1
    kind = BLOWS if "通常攻撃・クラフト" in title else ARTS if "アーツ" in title else ALL

    def trigger(when, adds, to=Q.ME):
        return "triggers", Q.make(when, [(to, add) for add in adds], kinds=list(M.KINDS[kind]), power=when == Q.HIT, need=[["hp", True, "以下", below]] if below else [], times=times)

    def opening(adds, cast=K.SELF, chance=100):
        return "opening", {"_type": K.PASSIVE, "chance": chance, "cast": cast, "adds": adds}

    team = K.SELF | K.TEAM if "味方全" in title else K.SELF
    if "落とすセピス" in text:
        chance, amount = (int(n) for n in re.search(r"確率\s*(\d+)[%％]で\s*敵の落とすセピスが、?属性毎に\s*(\d+)\s*個", text).groups())
        return "triggers", Q.make(Q.KILL, [(Q.ME, _add(E.SEPITH, amount))], kinds=list(M.KINDS[kind]), chance=chance)
    if "アイテム" in title:
        found = {M.ITEM_RANGE: number(r"RNG\+(\d+)"), M.ITEM_HEAL: number(r"HP回復量\+(\d+)%"), M.ITEM_KEPT: number(r"発生確率(\d+)%")}
        return "traits", {name: value for name, value in found.items() if value}
    if "体ごとに" in text:
        return trigger(Q.KILL, _gains(text, 0))
    if "対象のDEF-" in text:
        return trigger(Q.HIT, [_add(519, turns, PERCENT, number(r"DEF-(\d+)%"))], Q.FOE)
    if "即死" in text:
        return trigger(Q.HIT, [_add(E.DEATH, chance=number(r"(\d+)%の確率"))], Q.FOE)
    if below:
        return trigger(Q.WHILE, [{**a, "id": PINCH_ICONS.get(a["case"], a["id"])} for a in _gains(text, turns)], Q.TEAM if "味方全" in text else Q.ME)
    if "回避成功時" in title:
        return trigger(Q.EVADE, [_add(CRITICAL_RATE, 0, POINT, number(r"\+(\d+)%"), cap=1)])
    if "睡眠" in title:
        return opening([_add(ST.SLEEP, SLEEP_TURNS, chance=number(r"(\d+)%"))], K.FOE)
    if "奇襲" in title:
        return opening([_add(E.LOSE_DELAY, SURPRISE), _add(CRITICAL_RATE, 0, POINT, 100, cap=1)], K.SELF | K.TEAM, number(r"(\d+)%"))
    if "被ダメージ" in text:
        return opening([_add(M.HURT_TO_HP, 0, PERCENT, number(r"(\d+)[%％]吸収"))], team, number(r"(\d+)[%％]の確率", title) or 100)
    for case, pattern, params in ((M.BY_TYPE, r"^アーツダメージ\+(\d+)%", (0, ARTS)), (M.OVERCOMING, r"^弱点属性ダメージ\+(\d+)%", ()), (M.BY_LOST_HP, r"^ダメージ最大(\d+)%アップ", (100, 0))):
        if value := number(pattern):
            return opening([_add(case, 0, *params, value, *([value] if case == M.BY_TYPE else []))])
    for name, pattern in ((M.PHYSICAL, r"^物理攻撃時、.*～(\d+)%"), (M.MAGIC, r"^魔法攻撃時、.*～(\d+)%"), (M.HEAL_ARTS, r"^回復量\+(\d+)%"), (M.ARTS_CRITICAL, r"^クリティカル発生確率(\d+)%"), (M.DRAIN, r"^与えたダメージの(\d+)%回復")):
        if value := number(pattern):
            return "traits", {name: value}
    adds = _gains(text, turns)
    return opening(adds, team) if adds else None


@functools.lru_cache(maxsize=256)
def _abilities(design, qid):
    out = {"opening": [], "triggers": [], "traits": {}}
    row = design.row("quartz", qid) or {"_statusDescsOnTitle": (), "_statusDescsOnContent": ()}
    for title, text in zip(row["_statusDescsOnTitle"], row["_statusDescsOnContent"]):
        title, text = ((design.row("text_jp", i) or {"_text": ""})["_text"] if i else "" for i in (title, text))
        if not text:
            continue
        found = _read(title, text)
        if not found:
            log.info("主石英 %d 没做：%s", qid, title)
        elif found[0] == "traits":
            out["traits"].update(found[1])
        else:
            out[found[0]].append(found[1])
    return out


def abilities(design, iid):
    """iid：装着的主石英（item），0 没装。"""
    item = design.row("item", iid) if iid else None
    return _abilities(design, item["_param1"] if item else 0)
