"""被动说明里「何时、对谁、做什么」的句子 → 触发效果（trigger.py）。表里这些只有一行没有内容的 Basic 状态，做什么只写在说明里。纯函数。

一条（1. 2. / A. B.）读成：时机 + 概率 + 给谁 + 效果……。读不懂的句子整句不要，不猜；一条里分行列的（・）各读各的。
不带时机的句子（一直有的、「戦闘開始時」给的）已经写在 _add1–12 里，由 passive.py 给；按 HP / CP 多少生效的、贯穿、追击还没做。
"""
import functools
import logging
import re
import zlib

from . import effect as E
from . import modifier as M
from . import status as ST
from . import trigger as Q
from .hero import PERCENT, POINT

log = logging.getLogger(__name__)
CRAFT, ART, ATTACK = M.CRAFT, M.ART, M.ATTACK
STATS = {"最大HP": 512, "HP上限": 512, "MAXHP": 512, "最大EP": 514, "STR": 516, "DEF": 518, "ATS": 520, "ADF": 522, "SPD": 524, "MOV": 526, "DEX": 528, "AGL": 530,
         "命中率": 672, "命中": 672, "回避率": 674, "回避": 674, "クリティカル率": 678, "クリティカル確率": 678, "クリティカル発生率": 678}      # 降低的是下一个编号
DAMAGE = {"": 0, "全": 0, "通常攻撃": 1, "攻撃クラフト": 2, "クラフト": 2, "アーツ": 3, "通常攻撃/クラフト": 4, "通常攻撃/攻撃クラフト": 4, "クラフト/アーツ": 6, "攻撃クラフト/アーツ": 6}      # → modifier.KINDS
ELEMENTS = {name: i for i, name in enumerate("無地水火風時空幻")}
CURES = {"状態異常": ST.AILMENTS, "能力低下": tuple(case for case, (_, sign) in ST.CHANGES.items() if sign < 0), "戦闘不能回避": (M.UNDYING,), "領域": tuple(M.SHIELDS), "シールド": tuple(M.SHIELDS),
         "ステルス": (M.INVISIBLE,), "被ダメージ減少": (706,), "CP消費": (697, 695), "崩し": (712,), "AT DOWN": ()}
IMMUNE = {"状態異常": ST.AILMENTS, "能力低下": CURES["能力低下"], "AT DOWN": (E.GAIN_DELAY,), "遅延": (E.GAIN_DELAY,), "即死": (E.DEATH,)}
AILMENTS = {**{word: case for case, word in ST.WORDS.items() if case in ST.AILMENTS}, "凍傷": ST.FREEZE, "炎傷": ST.BURN, "気絶": ST.STUN}
AILMENT_TURNS = 3                                                  # 说明没写几回合的异常
MOVES = r"(?:通常攻撃|通常|(?:物理系|魔法系)?(?:攻撃)?クラフト|Sクラフト|攻撃アーツ|アーツ|道具)"
MOVE_LIST = r"「?(?P<moves>%s(?:「[^」]*」)?(?:攻撃)?(?:(?:[/、]|または)%s(?:攻撃)?)*)」?" % (MOVES, MOVES)
NAMES = r"(?:S?クラフト|アーツ)?(?P<names>[「『][^」』]+[」』](?:(?:、|/|または|と)?[「『][^」』]+[」』])*)"
FOE_WORD = r"(?:対象の|対象となる|攻撃対象の)?(?:敵|相手)"
DEALT = r"(?:%s(?:単体|全体)?[にへ])?ダメージを与え(?:ると|た(?:時に|時|とき|場合|後|際|キャラクター)?|る(?:時|度に|毎に|たびに|場合|とき|際)|、)" % FOE_WORD
BLOCKED = r"(?:または|あるいは|と)、?(?:%s[にが])?(?:ダメージを)?(?:防御された場合|防御された時|シールド効果により防御が成功した(?:場合|時))" % FOE_WORD
USED = r"(?:を?(?:使用|発動)(?:すると|(?:する|した)(?:時に|時|度に|たびに|とき|後|場合|際)|時に|時|後)|を使うと|攻撃時に?)(?!の)"
GUARDED = r"(?:を?使用(?:して|し|した時|する時|すると))、?%s[がは](?:[「『][^」』]+[」』]|シールド効果)?(?:により、?)?防御[がに]?成功した場合と、?%sにダメージを与え(?:る|た)場合に?" % (FOE_WORD, FOE_WORD)
HURT = r"(?:自身が)?(?:敵(?:から|に)?の?(?:攻撃により|攻撃で|攻撃を受け)?、?)?(?:被ダメージ(?:時に?|後)|ダメージを受け(?:る(?:度に|たびに|時|と)|た(?:時に|時|とき|場合|後|際)|ると)|攻撃を受け(?:た時|ると|る時))"
WHENS = [(re.compile(pattern), when, limits) for pattern, when, limits in (
    (r"敵[にを]攻撃する時(?P<guarded>%s)" % GUARDED.removeprefix(r"(?:を?使用(?:して|し|した時|する時|すると))"), Q.HIT, {"power": True}),
    (r"(?:%s|%s)(?P<guarded>%s)" % (MOVE_LIST, NAMES, GUARDED), Q.HIT, {"power": True}),
    (r"(?:%s|%s)(?:を?使用(?:して|し)|で|が|を使って|によって)?、?(?:%s(?P<guarded>%s)?)" % (MOVE_LIST, NAMES, DEALT, BLOCKED), Q.HIT, {"power": True}),
    (r"(?:%s|%s)(?:を|が)?(?:命中(?:時|した時|する時|すると|した場合|後)|当たった時)[はに]?" % (MOVE_LIST, NAMES), Q.HIT, {"power": True}),
    (r"%s(?P<guarded>%s)?" % (DEALT, BLOCKED), Q.HIT, {"power": True}),
    (r"攻撃が(?:当たった時|命中した時|命中すると|当たると)に?", Q.HIT, {"power": True}),
    (r"(?:%s|%s)(?:で|を使用して|により)、?(?:%sを)(?:戦闘不能に(?:すると|した時|した場合|する度に)|倒(?:すと|した時|した場合)|撃破(?:すると|した時|した場合))" % (MOVE_LIST, NAMES, FOE_WORD), Q.KILL, {}),
    (r"%sを(?:戦闘不能に(?:すると|した時|した場合|する度に)|倒(?:すと|した時|した場合)|撃破(?:すると|した時|した場合))" % FOE_WORD, Q.KILL, {}),
    (r"%s(?P<guarded>(?:または|、または|/)(?:ダメージを防(?:ぐと|いだ時)|ガード時))?" % HURT, Q.HURT, {}),
    (r"\d+回だけ戦闘不能になる寸前に(?=HPが\d+%?(?:回復|、))", Q.SAVED, {}),
    (r"(?:(?:敵の|敵からの)?(?:(?P<how>魔法|物理)|(?:通常|/|攻撃クラフト|連撃|追撃)+)?(?:攻撃)?(?:を受けて|により)、?)?戦闘不能回避(?:効果)?を発動(?:した(?:場合|時)|する時|させ(?:る|た)時|すると)|戦闘不能回避(?:効果)?が発動すると|戦闘不能を回避した(?:場合|時)", Q.SAVED, {}),
    (r"(?:自身が)?(?:敵の攻撃により)?戦闘不能に(?:なった(?:場合|時)|された(?:場合|時)|なると|なる時)", Q.FALL, {}),
    (r"(?:自身の)?カウンター(?:攻撃)?(?:発動)?(?:時の|時に|時)", Q.COUNTER, {}),
    (r"(?:敵の攻撃を)?回避(?:成功時に?|に成功(?:した時|すると|した場合)|した時|すると)", Q.EVADE, {}),
    (r"(?:戦闘開始時から(?P<until>\d+)ターンの間、)?(?:自身の|毎ターンの|毎)?(?:ターン(?:の行動)?|行動)(?:が)?(?:終了(?:時に?|後に?|する(?:時|度に))|を終了すると)", Q.END, {}),
    (r"毎ターン", Q.END, {}),
    (r"(?:%s|%s)%s" % (MOVE_LIST, NAMES, USED), Q.USE, {}))]
BELOW = re.compile(r"(?:自身の)?HPが(\d+)%(以上|以下|未満)の(?:時|場合)、")
CHANCE = re.compile(r"(?P<each>敵毎に)?(\d+)%の?確率で、?")
TO = [(re.compile(pattern), to) for pattern, to in (
    (r"(?:戦場(?:にいる|の))?(?:自身|自分)以外の(?:戦場の)?味方(?:全体|全員)?(?:に対し、|に対して|に|の|が|は|へ)?、?", Q.MATES),
    (r"(?:戦場(?:にいる|の))?味方(?:全体|全員)?(?:に対し、|に対して|に|の|が|は|へ)?、?", Q.TEAM),
    (r"(?:自身|自分)(?:に対し、|に|の|が|は|へ)、?", Q.ME),
    (r"(?:戦場(?:にいる|の))?敵全(?:体|員)(?:に対し、|に対して|に|の|が|は|へ)?、?", Q.FOES),
    (r"(?:対象(?:の|となる)|攻撃対象の|その)?(?:敵|相手)(?:に対し、|に対して|に|の|が|は|へ)、?", Q.FOE))]
GLUE = re.compile(r"(?:さらに|その後|また|そして|次の効果|下記の効果|以下の効果|次の|(?:が)?付与されている|全ての|全て|すべての|毎回|効果|するとともに|とともに|同時に|および|及び|最大で|[、。・:/]|と|を|に|が|の|も|し|て|は"
                  r"|(?:獲得|付与|発動|発生)(?:します|する|させる|し|される)?|得る|得て|受ける|状態になる|なる|する)")
TURNS = r"(?:/+(?P<turns>\d+)ターン(?:の間)?)?"
COUNT = r"/?(?P<count>\d+)回"
NAME_GROUP = r"(?P<stats>(?:%s)(?:[/、・と](?:%s))*)" % (("|".join(sorted(STATS, key=len, reverse=True)),) * 2)
AMOUNT = r"(?:を|が|は)?(?P<sign>[+-])?(?P<value>\d+)(?P<percent>%)?(?:分)?(?:を|が)?(?P<verb>上昇|増加|アップ|減少|低下|ダウン|回復|軽減|短縮)?"
LIST = "(?:「?(?:戦闘不能以外の)?(?:全て?の?)?(?:行動)?(?:状態異常|能力低下)」?(?:の?効果)?)"


def _value(m):
    return (-1 if m["sign"] == "-" or m["verb"] in ("減少", "低下", "ダウン", "軽減", "短縮") else 1) * int(m["value"])


def _kind(m):
    return PERCENT if m["percent"] else POINT


def _turns(m):
    return int(m["turns"] or 0)


def _signed(up, down, value, *head, tail=1):
    """增减各用一个 case：(case, 参数)。"""
    return (up if value > 0 else down), (*head, *[abs(value)] * tail)


def _stats(m):
    out = []
    for name in re.split("[/、・と]", m["stats"]):
        case = STATS[name] + (_value(m) < 0)
        out.append((case, (_turns(m), POINT if case >= 672 else _kind(m), abs(_value(m)))))
    return out


def _pool(m):
    """HP、EP、CP 当场增减。"""
    up = {"HP": E.GAIN_HP, "EP": E.GAIN_EP, "CP": E.GAIN_CP}[m["pool"]]
    return [_signed(up, up + 1, _value(m), _kind(m))]


def _immune(m):
    return [("immune", (_turns(m),), [case for word, cases in IMMUNE.items() if word in m[0] for case in cases], 0)]


def _cure(m):
    return [("cure", (), [case for word, cases in CURES.items() if word in m[0] for case in cases], 0)]


def _shield(case):
    return lambda m: [(case, (_turns(m),), (), int(m["count"] or 1))]


def _ailment(m):
    return [(AILMENTS[m["word"]], (int(m["turns"] or AILMENT_TURNS),))]


CLAUSES = [(re.compile(pattern), read) for pattern, read in (
    (r"(?:%s|「?AT DOWN」?|「?即死」?|遅延)(?:[/、と](?:%s|「?AT DOWN」?|「?即死」?|遅延))*(?:を)?(?:全て|すべて)?(?:に)?(?:する)?(?:無効化?)(?:する|の)?(?:効果)?%s" % (LIST, LIST, TURNS), _immune),
    (r"(?:%s|「?AT DOWN」?)(?:[/、と](?:%s|「?AT DOWN」?))*(?:を)?(?:全て|すべて)?解除" % (LIST, LIST), _cure),
    (r"「?(?:(?:シールド|[地水火風時空幻](?:/[地水火風時空幻])*の領域(?:・EX)?|戦闘不能回避|ステルス|被ダメージ減少|CP消費減少(?:/CP消費\d+)?|CP消費\d+)(?:の?効果)?」?[/、と]?「?)+(?:の?効果)?を?解除(?:/無効(?:化|に)?)?", _cure),
    (r"(?:ディレイ)(?:を|が)?-?(?P<value>\d+)%s" % r"(?P<verb>減少|短縮)?", lambda m: [(E.LOSE_DELAY, (int(m["value"]),))]),
    (r"遅延(?:効果)?\+?(?P<value>\d+)", lambda m: [(E.GAIN_DELAY, (int(m["value"]),))]),
    (r"AT(?P<sign>[+-])(?P<value>\d+)", lambda m: [(E.LOSE_DELAY if m["sign"] == "+" else E.GAIN_DELAY, (int(m["value"]),))]),
    (r"CP(?:を)?(?P<value>\d+)(?:を)?吸収", lambda m: [(E.LOSE_CP, (POINT, int(m["value"]))), ("me", E.GAIN_CP, (POINT, int(m["value"])))]),
    (r"(?:Sクラフト以外の)?(?:クラフトの?)?CP消費量?が?0" + TURNS, lambda m: [(695, (_turns(m), PERCENT, 100))]),
    (r"(?:Sクラフト以外の)?(?:クラフトの?)?(?:CP消費量?|消費CP)" + AMOUNT + TURNS, lambda m: [_signed(694 if m["percent"] else 696, 695 if m["percent"] else 697, _value(m), _turns(m), _kind(m))]),
    (r"(?:アーツの)?(?:EP消費量?|消費EP)" + AMOUNT + TURNS, lambda m: [_signed(1060, 1061, _value(m), _turns(m), PERCENT)] if m["percent"] else None),
    (r"(?:アーツの?)?(?:駆動|詠唱)時間" + AMOUNT + TURNS, lambda m: [_signed(1074, 1075, _value(m), _turns(m))]),
    (r"(?P<of>通常攻撃/クラフト/アーツ|通常攻撃/クラフト|クラフト/アーツ|クラフト|アーツ|通常攻撃|全)?(?:使用後)?の?ディレイ(?:を|が)?(?P<sign>[+-])?(?P<value>\d+)(?P<percent>%)(?P<verb>減少|増加|上昇)?" + TURNS,
     lambda m: [_signed(1064, 1065, _value(m), _turns(m), {"クラフト": 2, "アーツ": 3, "通常攻撃": 1, "通常攻撃/クラフト": 4, "クラフト/アーツ": 6}.get(m["of"], 0))]),
    (r"クリティカルダメージ" + AMOUNT + TURNS, lambda m: [(M.CRITICAL, (_turns(m), _value(m)))]),
    (r"「?被ダメージ" + AMOUNT + "」?" + TURNS, lambda m: [_signed(707, 706, _value(m), _turns(m), POINT)] if m["percent"] else None),
    (r"(?P<element>[無地水火風時空幻])属性(?:の相手)?に(?:対する|与える)(?:与)?ダメージ" + AMOUNT + TURNS, lambda m: [_signed(710, 711, _value(m), _turns(m), ELEMENTS[m["element"]])]),
    (r"(?P<of>%s)?の?(?:与|に?与える)?ダメージ" % "|".join(sorted(filter(None, DAMAGE), key=len, reverse=True)) + AMOUNT + TURNS,
     lambda m: [(M.BY_TYPE, (_turns(m), 0, DAMAGE[m["of"] or ""], _value(m), _value(m)))] if m["percent"] else None),
    (r"(?P<pool>[HEC]P)(?:の|を|が)?" + AMOUNT + r"(?!/\d+ターン)", _pool),
    (r"最大HPの(?P<value>\d+)%分?(?:のHP)?を?回復", lambda m: [(E.GAIN_HP, (PERCENT, int(m["value"])))]),
    (NAME_GROUP + AMOUNT + TURNS, _stats),
    (r"(?:「状態異常[::]?)?「?(?P<word>%s)」?%s(?!耐性)" % ("|".join(AILMENTS), TURNS), _ailment),
    (r"「?状態異常[:：]「?(?P<word>%s)」?%s" % ("|".join(AILMENTS), TURNS), _ailment),
    (r"「?即死」?", lambda m: [(E.DEATH, ())]),
    (r"「?戦闘不能回避」?(?:/?(?P<count>\d+)回)?%s" % TURNS, _shield(M.UNDYING)),
    (r"(?:(?P<count>\d+)回だけ)?戦闘不能になる寸前にHPが\d+で止まる(?:効果)?" + TURNS, _shield(M.UNDYING)),
    (r"「?ステルス」?" + TURNS, lambda m: [(M.INVISIBLE, (_turns(m),))]),
    (r"「?完全防御(?:・改)?」?(?:/?(?P<count>\d+)回)?" + TURNS, _shield(768)),
    (r"被ダメージを無効化?(?P<count>)" + TURNS, _shield(768)),
    (r"固定ダメージを無効化?", lambda m: []),
    (r"(?:次の効果)?「[^」]*(?:領域|聖域|シールド)」/?(?P<count>\d+)回" + TURNS, _shield(768)),
    (r"(?:「?(?:ダメージ|完全)反射」?)(?:/?(?P<count>\d+)回)?" + TURNS, _shield(769)),
    (r"敵の攻撃を(?P<count>\d+)回反射(?:する(?:追加)?)?" + TURNS, _shield(769)),
    (r"(?:「?アーツ反射」?)(?:/?(?P<count>\d+)回)?" + TURNS, _shield(773)))]
HEADER = re.compile(r"(?:次の|下記の|以下の)?(?:効果)?「[^」]+」(?:/?(?P<count>\d+)回)?(?:/(?P<turns>\d+)ターン)?")
BARE = re.compile(r"(?:次の|下記の|以下の)効果(?:/?(?P<count>\d+)回)?(?:/?(?P<turns>\d+)ターン)?")
SPAN = re.compile(r"(\d+)ターンの間、?")
CAP = re.compile(r"最大(?:で)?(\d+)回(?:まで)?、?")


def _span(text):
    """句子里的「次の効果「X」2回/3ターン」，写了几回合或几次的才算。"""
    return next((m for m in (*HEADER.finditer(text), *BARE.finditer(text)) if m["turns"] or m["count"]), None)


def items(text):
    """一条一条的（1. 2. / A. B.），换行留着；没有编号的旧写法按「・」分。"""
    text = text.translate(str.maketrans("％＋－ｰ：／，０１２３４５６７８９", "%+--:/、0123456789"))
    text = re.sub(r"（・?改以降を?含む）|・?改以降含む", "", text)
    text = re.sub(r"「(敵にダメージを与えた(?:時|キャラクター))」", r"\1", text)
    text = re.sub(r"^補助クラフト（(?:Passive|Command)[）)]:?(?:(?:自身|自分|戦場の味方全体|味方全体)(?:・(?:戦場の)?味方全体)?\s*(?=\n|・|$))?", "", text)
    out = []
    for x in re.split(r"\n\s*(?=[0-9A-Z]+[.．])", "\n" + text):
        if out and x[:1].isalpha() and out[-1][:1].isdigit() and _span(out[-1]):
            out[-1] += "\n" + x.strip()                           # 「次の効果「X」/3ターン」后面的 A. B. C. 是 X 的内容，不是自己一直有的
        elif x.strip():
            out.append(x.strip())
    old = len(out) == 1 and not re.match("[0-9A-Z]+[.．]", out[0]) and not re.search("次の|下記|以下|上記", out[0]) and not _span(out[0]) and not _when(out[0].strip("・ "))
    return [x.strip("・ \n") for x in re.split(r"\n?(?=・[^\n]*[+\-時])", out[0])] if old else out


def _scan(text, to, turns=0, count=0, chance=100, each=100, line=False):
    """效果的部分 → [{"chance", "each"（每个目标各掷的概率）, "odds"（这一项自己的）, "to", "case", "params", "cases", "cap", "stack"}]，读不懂返回 None。turns、count、chance：开头那句已经说了的；line：分行列的，里面写的概率只管这一项。"""
    out, at, stack, odds = [], 0, 0, 100
    while at < len(text):
        if m := CHANCE.match(text, at):
            if line:
                odds = int(m[2])
            else:
                chance, each = (100, int(m[2])) if m["each"] else (int(m[2]), 100)
        elif m := SPAN.match(text, at):
            turns = int(m[1])
        elif m := CAP.match(text, at):
            stack = int(m[1])
        elif found := next(((m, x) for pattern, read in CLAUSES if (m := pattern.match(text, at)) and (x := read(m)) is not None), None):
            m, effects = found
            for effect in effects:
                whose, effect = (Q.ME, effect[1:]) if effect[0] == "me" else (to, effect)
                case, params, cases, cap = (*effect, (), 0)[:4]
                if case not in ("cure", *E.INSTANT) and not params[0] and turns:
                    params = (turns, *params[1:])
                if case in M.COUNTED and count and "回" not in m[0]:
                    cap = count
                out.append({"chance": chance, "each": each, "odds": odds, "to": whose, "case": case, "params": params, "cases": list(cases), "cap": cap, "stack": stack, "bound": (line or bool(count)) and not turns})
        elif found := next(((m, x) for pattern, x in TO if (m := pattern.match(text, at))), None):
            m, to = found
        elif m := (HEADER.match(text, at) or BARE.match(text, at)):
            turns, count = int(m["turns"] or turns), int(m["count"] or count)
        elif not (m := GLUE.match(text, at)):
            return None
        at = m.end()
    return out


def _moves(words):
    """「攻撃クラフト/アーツ」→ kinds 等限制。道具还没做，只写了道具的不会发动。"""
    out = {"kinds": []}
    for word in re.findall(MOVES, words):
        out["kinds"] += [Q.S_CRAFT if word == "Sクラフト" else ATTACK if word.startswith("通常") else ART if "アーツ" in word else "item" if word == "道具" else CRAFT]
    if "攻撃クラフト" in words or "攻撃アーツ" in words:
        out["power"] = True
    if "物理系" in words or "魔法系" in words:
        out["magic"] = "魔法系" in words
    return out


def _when(item):
    """开头的时机 → (什么时候, 限制, 剩下的)，没有时机的是 None。"""
    limits = {}
    if m := BELOW.match(item):
        limits["above" if m[2] == "以上" else "below"] = int(m[1])
        item = item[m.end():]
    found = next(((m, when, more) for pattern, when, more in WHENS if (m := pattern.match(item))), None)
    if not found:
        return None
    m, when, more = found
    said = m.groupdict()
    limits.update(more)
    if said.get("moves"):
        limits.update(_moves(said["moves"]))
    if names := re.findall(r"[「『]([^」』]+)[」』]", said.get("names") or said.get("moves") or ""):      # 「Sクラフト「…」」也是点了名的
        limits["names"] = [x.strip() for x in names]
    if said.get("guarded"):
        limits["guarded"] = True
    if said.get("how"):
        limits["magic"] = said["how"] == "魔法"
    if said.get("until"):
        limits["until"] = int(said["until"])
    return when, limits, re.sub(r"^[はにも]?、?\s*", "", item[m.end():])


def _default(when, effect, head):
    """没说给谁的：坏的、解除护盾那样的给对方，别的给自己。"""
    if effect["to"] != Q.ME or when not in (Q.HIT, Q.USE, Q.HURT) or re.search("自身|自分", head):
        return effect["to"]
    if effect["case"] == "cure":
        return Q.ME if ST.STUN in effect["cases"] or CURES["能力低下"][0] in effect["cases"] else Q.FOE
    return Q.FOE if effect["case"] != "immune" and ST.harmful(effect["case"], effect["params"]) and when != Q.USE else Q.ME


def parse(item):
    """一条 → ([(什么时候, 限制, [效果])], [没读懂的句子])；不带时机的是 ([], [])。"""
    item = re.sub(r"^[0-9A-Z]+[.．]\s*", "", item)
    aside = "".join(re.findall(r"（[^（）]*）|※[^\n]*", item))
    item = re.sub(r"（[^（）]*）|※[^\n]*", "", item).strip()
    item = re.sub(r"^[^、。\n]{2,9}・[^、。はの\n]{2,6}は(?=自身の|回避)", "", item)      # 「白ウサギ・フィーは」
    found = _when(item)
    if not found:                                                  # 旧写法：一直有的后面接着写时机
        late = re.match(r"[^\n]*?、((?:毎ターン|ダメージを受けた時)[^\n]*)$", item)
        return parse(late[1]) if late else ([], [])
    when, limits, rest = found
    if once := re.search(r"(?:付与は|発動は|戦闘中、?(?:最大)?)(\d+)回(?:のみ|だけ|まで)", aside + rest):
        limits["times"] = int(once[1])
    if once := re.match(r"(\d+)回だけ、?(?!戦闘不能になる寸前)", rest):
        limits["times"], rest = int(once[1]), rest[once.end():]
    head, *lines = [x for x in rest.split("\n") if x.strip()] or [""]
    effects = _scan(head, Q.ME)
    if effects is None:
        return [], [head]
    said = {"to": Q.ME, "turns": 0, "count": 0, "chance": 100, "each": 100}      # 分行列的，按开头那句说的给谁、几回合
    if marks := [(m.start(), to) for pattern, to in TO for m in pattern.finditer(head)]:
        said["to"] = max(marks)[1]
    if m := _span(head):
        said.update(turns=int(m["turns"] or 0), count=int(m["count"] or 0))
    if m := SPAN.search(head):
        said["turns"] = int(m[1])
    if m := CHANCE.search(head):
        said["each" if m["each"] else "chance"] = int(m[2])
    missed, lost, keep = [], False, bool(re.search("上書きされません|再付与されない", aside))
    for line in lines:
        under = line[0] in " 　-"                                  # 上一行的下一层，上一行没读懂就跟着不要
        got = None if lost and under else _scan(re.sub(r"^\s*(?:・|-|[A-Za-z][.．])?\s*", "", line), line=True, **said)
        effects += got or []
        missed += [line.strip()] if got is None else []
        lost = got is None if not under else lost
    groups = {}
    for effect in effects:
        effect.update(to=_default(when, effect, head), keep=keep)
        groups.setdefault((effect["chance"], effect["each"]), []).append(effect)
    return [(when, {**limits, "chance": chance, "each": each}, mine) for (chance, each), mine in groups.items()], missed


# ---- 用 status 表的哪一行显示 ----
@functools.lru_cache(maxsize=4)
def _icons(design):
    """{StatusCase: [有图标、不会顺带解除别的、没有触发时机的行]}，一行都没有的用没图标的；要次数的那几种都有时机，不看。另有用处的几行除外。"""
    out, plain = {}, {}
    for sid, row in sorted(design.table("status").items()):
        if sid in (0, ST.REGEN, ST.CURE_ALL, ST.CURE_DECREASES, *ST.CURE):
            continue
        good = row["_iconId"] and (row["_case"] in M.COUNTED or not row["_event"] and not row["_excludingGroupId"])
        (out if good else plain).setdefault(row["_case"], []).append(sid)
    return {**plain, **out}


def _icon(design, case, key):
    """同一种状态按 key 分散开，免得两个被动给的互相顶替。"""
    rows = _icons(design).get(case) or [0]
    return rows[zlib.crc32(key.encode()) % len(rows)]


def _add(design, effect, key):
    case, cure = effect["case"], effect["case"] == "cure"
    immune = case == "immune"
    case = ST.BASIC if cure or immune else case
    params = [*effect["params"], 0, 0, 0, 0, 0, 0][:6]
    return {"id": 0 if case in E.INSTANT or cure else _icon(design, case, key), "case": case, "params": params, "chance": effect["odds"], "bonus": 0, "without": [], "cures": effect["cases"] if cure else [], "cap": effect["cap"], "bound": 0,
            "blocks": [[0, c, 0] for c in effect["cases"]] if immune else [], "harmful": not (cure or immune) and ST.harmful(case, params), "stack": effect["stack"], "keep": effect["keep"]}


def _gives(design, effects, key):
    out, shields = [], {}
    for n, effect in enumerate(sorted(effects, key=lambda x: x["case"] not in M.SHIELDS)):
        if effect["case"] in M.SHIELDS and effect["to"] in shields:
            continue                                               # 「水の領域」和下一行的「被ダメージを無効化」是一回事
        add = _add(design, effect, "%s-%d" % (key, n))
        if effect["case"] in M.SHIELDS:
            shields[effect["to"]] = add["id"]
        elif effect["bound"] and add["case"] not in E.INSTANT and not add["cures"] and effect["case"] not in M.COUNTED:
            add["bound"] = shields.get(effect["to"], 0)            # 有次数的护盾带着的，护盾没了就没
        out.append((effect["to"], add))
    return out


@functools.lru_cache(maxsize=4096)
def read(design, sid):
    """一个被动的触发效果。返回的是缓存本身，只读。"""
    row, out = design.row("skill", sid), []
    for n, item in enumerate(items(ST.notes_of(design, row)[0])):
        found, missed = parse(item)
        for text in missed:
            log.info("被动 %d 没做：%s", sid, text)
        for part, (when, limits, effects) in enumerate(found):
            if effects:
                key = "%d-%d-%d" % (row["_skillGroup"] or sid, n, part)
                out.append({**Q.make(when, _gives(design, effects, key), **limits), "key": key})
    return out
