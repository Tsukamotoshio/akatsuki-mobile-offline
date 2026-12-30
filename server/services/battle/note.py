"""被动说明里「何时、对谁、做什么」的句子 → 触发效果（trigger.py）。表里这些只有一行没有内容的 Basic 状态，做什么只写在说明里。纯函数。

一条（1. 2. / A. B.）读成：时机 + 概率 + 给谁 + 效果……。读不懂的句子整句不要，不猜；一条里分行列的（・）各读各的。
不带时机的句子（一直有的、「戦闘開始時」给的）已经写在 _add1–12 里，由 passive.py 给；「HPがN%以上の場合」这样只看条件的是 trigger.WHILE。
贯穿、无视减伤、不击退变成 trigger.STRIKE。少见的写法先由 wording.py 换掉；护盾是哪种領域也在那里认，说明列了哪几种就只贯穿、解除哪几种。
"""
import functools
import logging
import re
import zlib

from . import damage as D
from . import effect as E
from . import modifier as M
from . import skill as K
from . import state as S
from . import status as ST
from . import trigger as Q
from . import wording as W
from .hero import PERCENT, POINT

log = logging.getLogger(__name__)
CRAFT, ART, ATTACK = M.CRAFT, M.ART, M.ATTACK
STATS = {"最大HP": 512, "HP上限": 512, "MAXHP": 512, "最大EP": 514, "STR": 516, "DEF": 518, "ATS": 520, "ADF": 522, "SPD": 524, "MOV": 526, "DEX": 528, "AGL": 530,
         "命中率": 672, "命中": 672, "回避率": 674, "回避": 674, "クリティカル率": 678, "クリティカル確率": 678, "クリティカル発生率": 678}      # 降低的是下一个编号
DAMAGE = {"": 0, "全": 0, "通常攻撃": 1, "攻撃クラフト": 2, "クラフト": 2, "アーツ": 3, "通常攻撃/クラフト": 4, "通常攻撃/攻撃クラフト": 4, "クラフト/アーツ": 6, "攻撃クラフト/アーツ": 6}      # → modifier.KINDS
ELEMENTS = {name: i for i, name in enumerate("無地水火風時空幻")}
CURES = {"状態異常": ST.AILMENTS, "能力低下": tuple(case for case, (_, sign) in ST.CHANGES.items() if sign < 0), "戦闘不能回避": (M.UNDYING,), "領域": tuple(M.SHIELDS), "シールド": tuple(M.SHIELDS),
         "ステルス": (M.INVISIBLE,), "被ダメージ減少": (706,), "CP消費": (697, 695), "崩し": (712,), "AT DOWN": ()}
WORDS = {"AT DOWN": (E.GAIN_DELAY,), "崩し": (712,), "通常クラフトのCP消費上昇効果": (694, 696), "CP消費0": (695,), "CP消費減少": (695, 697)}      # 「…」列出来的里面，不是状态名字的
IMMUNE = {"状態異常": ST.AILMENTS, "能力低下": CURES["能力低下"], "AT DOWN": (E.GAIN_DELAY,), "遅延": (E.GAIN_DELAY,), "即死": (E.DEATH,), "駆動解除": (ST.INTERRUPT,)}
AILMENTS = {**{word: case for case, word in ST.WORDS.items() if case in ST.AILMENTS}, "凍傷": ST.FREEZE, "炎傷": ST.BURN, "気絶": ST.STUN}
EXTRA_BY = {"MAX EP": S.MAX_EP, "MAXEP": S.MAX_EP, "STR": D.STR, "DEF": D.DEF, "ATS": D.ATS, "ADF": D.ADF, "AGL": D.AGL}      # 追加伤害按哪项能力值
ALL_SHIELDS = "シールド|領域|防御|障壁"
AILMENT_TURNS = 3                                                  # 说明没写几回合的异常
MOVES = r"(?:通常攻撃|通常|(?:物理系|魔法系)?(?:攻撃)?クラフト|Sクラフト|(?:[地水火風時空幻]属性)?攻撃アーツ|アーツ|道具)"
MOVE_LIST = r"「?(?P<moves>%s(?:「[^」]*」)?(?:攻撃)?(?:(?:[/、]|または)%s(?:攻撃)?)*)」?" % (MOVES, MOVES)
NAMES = r"(?:S?クラフト|アーツ)?(?P<names>[「『][^」』]+[」』](?:(?:、|/|または|と)?[「『][^」』]+[」』])*)"
FOE_WORD = r"(?:対象の|対象となる|攻撃対象の)?(?:敵|相手)"
DEALT = r"(?:%s(?:単体|全体)?[にへ])?ダメージを与え(?:ると|た(?:時に|時|とき|場合|後|際|キャラクター)?|る(?:時|度に|毎に|たびに|場合|とき|際)|、)" % FOE_WORD
BLOCKED = r"(?:または|あるいは|と)、?(?:%s[にが])?(?:ダメージを)?(?:防御された場合|防御された時|シールド効果により防御が成功した(?:場合|時)|%sが防御に成功した場合)" % (FOE_WORD, FOE_WORD)
USED = r"(?:を?(?:使用|発動)(?:すると|(?:する|した)(?:時に|時|度に|たびに|とき|後|場合|際)|時に|時|後)|を使うと|攻撃時に?)(?!の)"
GUARDED = r"(?:を?使用(?:して|し|した時|する時|すると))、?%s[がは](?:[「『][^」』]+[」』]|シールド効果)?(?:により、?)?防御[がに]?成功した場合(?:と|または)、?%sにダメージを与え(?:る|た)場合に?" % (FOE_WORD, FOE_WORD)
BY = r"(?P<by>(?:(?:通常攻撃|(?:攻撃)?クラフト|アーツ(?:攻撃)?|連撃|追撃)/?)+)"      # 敌人用什么打过来的
HURT = r"(?:(?:(?P<how>魔法)攻撃|%s)による)?(?:自身が)?(?:敵(?:から|に)?の?(?:攻撃により|攻撃で|攻撃を受け)?、?)?(?:被ダメージ(?:時に?|後)|ダメージを受け(?:る(?:度に|たびに|時|と)|た(?:時に|時|とき|場合|後|際)|ると)|攻撃を受け(?:た時|ると|る時))" % BY
WHENS = [(re.compile(pattern), when, limits) for pattern, when, limits in (
    (r"敵[にを]攻撃する時(?P<guarded>%s)" % GUARDED.removeprefix(r"(?:を?使用(?:して|し|した時|する時|すると))"), Q.HIT, {"power": True}),
    (r"(?:%s|%s)(?P<guarded>%s)" % (MOVE_LIST, NAMES, GUARDED), Q.HIT, {"power": True}),
    (r"(?:%s|%s)(?:を?使用(?:して|し)|で|が|を使って|によって)?、?(?:%s(?P<guarded>%s)?)" % (MOVE_LIST, NAMES, DEALT, BLOCKED), Q.HIT, {"power": True}),
    (r"(?:%s|%s)(?:を|が)?(?:命中(?:時|した時|する時|すると|した場合|後)|当たった時)[はに]?" % (MOVE_LIST, NAMES), Q.HIT, {"power": True}),
    (r"(?:%s|%s)を?使用して、?敵が防御に成功した場合" % (MOVE_LIST, NAMES), Q.FOILED, {"power": True}),
    (r"%s(?P<guarded>%s)?" % (DEALT, BLOCKED), Q.HIT, {"power": True}),
    (r"攻撃が(?:当たった時|命中した時|命中すると|当たると)に?", Q.HIT, {"power": True}),
    (r"(?:%s|%s)(?:で|を使用して|により)、?(?:%sを)(?:戦闘不能に(?:すると|した時|した場合|する度に)|倒(?:すと|した時|した場合)|撃破(?:すると|した時|した場合))" % (MOVE_LIST, NAMES, FOE_WORD), Q.KILL, {}),
    (r"%sを(?:戦闘不能に(?:すると|した時|した場合|する度に)|倒(?:すと|した時|した場合)|撃破(?:すると|した時|した場合))" % FOE_WORD, Q.KILL, {}),
    (r"%s(?P<guarded>(?:または|、または|/)(?:(?:敵の攻撃により)?(?:ダメージを防(?:ぐと|いだ時)|防御[がに]成功した場合)|ガード時))?" % HURT, Q.HURT, {}),
    (r"\d+回だけ戦闘不能になる寸前に(?=HPが\d+%?(?:回復|、))", Q.SAVED, {}),
    (r"(?:%s|%s)(?:を?使用して|により)、?敵[のに]戦闘不能回避(?:効果)?を発動させ(?:た(?:場合|時)|ると)" % (MOVE_LIST, NAMES), Q.SPARED, {}),
    (r"(?:「[^「」]+」により)?(?:敵の%s(?:の攻撃)?(?:により|に対し)、?|敵の(?P<how>魔法|物理)攻撃(?:により|に対し)、?|敵(?:からの|の攻撃により|の攻撃を))?(?:「[^「」]+」で|シールド効果により)?(?:ダメージを防(?:ぐと|いだ(?:時に?|場合))|防御(?:が|は|に)?成功(?:した(?:場合|時)|する時|時))" % BY, Q.GUARD, {}),
    (r"「[^「」]+」が消滅/解除すると", Q.GONE, {}),
    (r"(?:%s|%s)が回避された時" % (MOVE_LIST, NAMES), Q.MISS, {"power": True}),
    (r"(?:自身が)?(?:(?:敵の|敵からの)?(?:(?P<how>魔法|物理)|%s)?(?:攻撃)?(?:を受けて|により)、?)?(?:この)?戦闘不能回避(?:効果)?(?:を発動(?:した(?:場合|時)|する時|させ(?:る時|た(?:時|場合))|すると)|が発動(?:すると|した(?:場合|時)))|戦闘不能を回避した(?:場合|時)" % BY, Q.SAVED, {}),
    (r"(?:自身が)?(?:敵の攻撃により)?戦闘不能[にと](?:なった(?:場合|時)|された(?:場合|時)|なると|なる時)", Q.FALL, {}),
    (r"(?:自身の)?カウンター(?:攻撃)?(?:発動)?(?:時の|時に|時)", Q.COUNTER, {}),
    (r"(?:敵の攻撃を|攻撃)?回避(?:時|成功時に?|に成功(?:した時|すると|した場合)|した時|する時|すると)", Q.EVADE, {}),
    (r"(?:戦闘開始時から(?P<until>\d+)ターンの間、)?(?:自身の|毎ターンの|毎|[^、。「」\n]{2,10}・[^、。「」\n]{2,6}の)?(?:ターン(?:の行動)?|行動)(?:が)?(?:終了(?:時に?|後に?|する(?:時|度に))|を終了すると)", Q.END, {}),
    (r"毎ターン", Q.END, {}),
    (r"(?:%s|%s)%s" % (MOVE_LIST, NAMES, USED), Q.USE, {}))]
COND = re.compile(r"(?:自身の)?(?P<pool>[HEC]P)が(?P<low>\d+)(?P<percent>%)?(?P<op>以上|以下|未満)?(?:、(?P<high>\d+)%?未満)?(?:の(?:時|場合)|になると)、?")
SPEC = re.compile(r"。?\s*（[^（）]*?(?:ダメージ|撃)[^（）]*?(?:通常攻撃の|「?(?P<attr>%s)\s*[×xXｘ]\s*)(?:(?P<percent>\d+)%%|(?P<times>\d+)(?!\d))[^（）]*?）" % "|".join(EXTRA_BY))
CHANCE = re.compile(r"(?P<each>敵毎に)?(\d+)%の?確率で、?")
TO = [(re.compile(pattern), to) for pattern, to in (
    (r"自身と大円の範囲内にいる仲間に", Q.NEAR), (r"付与者が", Q.GIVER),
    (r"(?:戦場(?:にいる|の))?(?:自身|自分)以外の(?:戦場(?:の|にいる))?味方(?:全体|全員)?(?:に対し、|に対して|に|の|が|は|へ)?、?", Q.MATES),
    (r"(?:戦場(?:にいる|の))?味方(?:全体|全員)?(?:に対し、|に対して|に|の|が|は|へ)?、?", Q.TEAM),
    (r"(?:自身|自分)(?:に対し、|に|の|が|は|へ)、?", Q.ME),
    (r"対象以外の敵全体に", Q.OTHERS),
    (r"(?:戦場(?:にいる|の))?敵全(?:体|員)(?:に対し、|に対して|に|の|が|は|へ)?、?", Q.FOES),
    (r"(?:対象(?:の|となる)|攻撃対象の|その)?(?:敵|相手)(?:に対し、|に対して|に|の|が|は|へ)、?", Q.FOE))]
GLUE = re.compile(r"(?:さらに|再(?=獲得)|展開する|与える|その後|また|そして|次の効果|下記の効果|以下の効果|次の|(?:が)?付与されている|全ての|全て|すべての|毎回|効果|するとともに|とともに|同時に|および|及び|最大で|[、。・:/]|戦闘終了まで|その時受けている|自身が?(?=「)|と|を|に|が|の|も|し|て|は"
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
    ups = [{"HP": E.GAIN_HP, "EP": E.GAIN_EP, "CP": E.GAIN_CP}[x] for x in m["pool"].split("/")]
    return [_signed(up, up + 1, _value(m), _kind(m)) for up in ups]


def _immune(m):
    return [("immune", (_turns(m),), [case for word, cases in IMMUNE.items() if word in m[0] for case in cases], 0)]


def _cure(m):
    return [("cure", (), [case for word, cases in CURES.items() if word in m[0] for case in cases], 0)]


def _shield(case):
    return lambda m: [(case, (_turns(m),), (), int(m["count"] or 1))]


def _ailment(m):
    return [(AILMENTS[m["word"]], (_turns(m),))]


def _pierce(m):
    """「A-リフレクト/アーツ無効」只管魔法的护盾。"""
    return [(M.PIERCING, (), tuple(case for case, (_, magic) in M.SHIELDS.items() if magic or re.search(ALL_SHIELDS, m[0])), 0, {"domains": W.domains(m[0])})]


def _strip(m):
    """解除护盾、免死、减伤……；写了「無効」「再獲得できない」的，还不让他再得到。"""
    cases, turns = [case for word, cases in CURES.items() if word in m["what"] for case in cases] + [E.STRIP] * bool(m["sure"]), int(m["turns"] or m["later"] or 0)
    where = {"domains": W.domains(m["what"])} if set(cases) & set(M.SHIELDS) else {}
    return [("cure", (), cases, 0, where)] + [("ban", (turns,), cases, 0, where)] * bool(m["ban"] or m["later"])


def _purge(m):
    """「「A」、「B」を含む全ての状態異常/能力低下を解除/無効」：点了名的也在内。"""
    names, how = QUOTED.findall(m["names"]), m["how"]
    if not m["names"] and "解除" not in how or all(W.domains(x) for x in names if "領域" in x or "聖域" in x) and any("領域" in x or "聖域" in x for x in names):
        return None
    cases = [case for word, cases in IMMUNE.items() if word in (m["all"] or "") + (m["first"] or "") for case in cases]
    cases += [case for x in names for case in WORDS.get(x) or [AILMENTS[w] for w in re.findall("状態異常[:：](.+)", x) if w in AILMENTS]]
    fewer, turns = [int(w) for x in names for w in re.findall(r"回数-(\d)", x)], int(m["turns"] or m["later"] or 0)
    out = [("cure", (), cases, 0, {"names": names, "own": True})] if "解除" in how else []
    return out + [("immune", (turns,), cases, 0, {"names": names, "fewer": fewer, "own": True})] * ("無効" in how)


def _extra(m):
    """追加伤害，后面跟着 _spec 换过的写法。CP 按普攻加的，一次触发只算一份。"""
    return [(E.EXTRA, (int(m["attr"]), int(m["percent"]), int(m["hits"] or 1), int(m["loss"]), "無地水火風時空幻".index(m["element"] or "無"), int(m["most"] or m["many"] or 0)))] + [("me", E.STRIKE_CP, ())] * int(m["gain"])


def _spec(m):
    """追加伤害的括号「（追撃ダメージは通常攻撃の60%になり、CPは通常加算されるとともに敵はCP-30）」→【属性 % 自己加不加 CP 敌人扣多少 CP】。"""
    loss = re.search(r"CP-(\d+)", m[0])
    percent = m["percent"] or 100 * int(m["times"])                # 「STRx5」
    return "【%d %s %d %s】" % (EXTRA_BY.get(m["attr"], 0), percent, "通常加算" in m[0], loss[1] if loss else 0)


QUOTED = re.compile("「([^「」]+)」")
THING = r"(?:%s|戦闘不能回避|ステルス|被ダメージ減少|CP消費減少|CP消費\d+)(?:の?効果)?" % W.ONE
THINGS = r"「?%s(?:%s%s)*」?" % (THING, W.JOIN, THING)
EVERY = r"(?:全て?の)?(?:状態異常|能力低下)(?:/(?:状態異常|能力低下))*"
CLAUSES = [(re.compile(pattern), read) for pattern, read in (
    (r"「?シールド貫通を無効化", lambda m: [("ban", (0,), [M.PIERCE], 0)]),
    (r"(?P<plain>固定ダメージ以外の)?(?:(?:攻撃)?クラフト/多段アーツダメージ追撃を無効化|連撃ダメージ、追撃ダメージ、追加ダメージ[をが]発動できない)" + TURNS, lambda m: [("ban", (_turns(m),), [E.EXTRA if not m["plain"] else E.PLAIN_EXTRA], 0)]),
    (r"戦闘不能回避を解除/無効にする能力を無効化", lambda m: [("immune", (0,), [E.STRIP], 0)]),
    (r"(?:(?P<first>%s)/)?(?P<names>(?:「[^「」]+」[、/と]?)*)(?P<all>(?:を含む)?%s)?(?:の?(?:効果|獲得))?を?(?P<how>解除し、さらに[^。\n]*?無効にする効果|解除/無効(?:化)?|完全無効|無効化?(?!/)|無効化?(?=/\d+ターン))(?:効果)?(?:する)?(?:/(?P<turns>\d+)ターン|を(?P<later>\d+)ターン)?" % (EVERY, EVERY), _purge),
    (r"(?P<names>(?:「[^「」]+」[、/]?)+)(?P<all>を含む%s)を(?P<how>解除)(?P<first>)(?P<turns>)(?P<later>)(?:する)?" % EVERY, _purge),
    (r"(?P<what>%s)(?:の?状態)?(?:の?(?:効果|獲得))?を?(?P<sure>必ず)?解除(?P<ban>&無効|/無効)?(?:化|にする)?(?:する)?(?:/(?P<turns>\d+)ターン)?(?:する)?(?:、?また、(?P<later>\d+)ターンの間、?(?:%s|その領域)の?(?:効果)?を?再獲得(?:できない|不可))?" % (THINGS, THINGS), _strip),
    (r"(?P<of>[無地水火風時空幻])属性の相手からの被ダメージ" + AMOUNT + TURNS, lambda m: [_signed(712, 713, _value(m), _turns(m), ELEMENTS[m["of"]])]),
    (r"(?P<of>全|[地水火風時空幻])属性(?:からの|の被)ダメージ" + AMOUNT + TURNS, lambda m: [_signed(556, 557, _value(m), _turns(m), POINT)] if m["of"] == "全" else [_signed(540 + 2 * ELEMENTS[m["of"]], 541 + 2 * ELEMENTS[m["of"]], _value(m), _turns(m), POINT)]),
    (r"(?P<of>[地水火風時空幻])属性(?:魔法|アーツ)(?:の消費EP|のEP消費)" + AMOUNT + TURNS, lambda m: [_signed(678 + 2 * ELEMENTS[m["of"]], 679 + 2 * ELEMENTS[m["of"]], _value(m), _turns(m), _kind(m))]),
    (r"(?P<of>[地水火風時空幻])属性(?:魔法|アーツ)使用後のディレイ" + AMOUNT + TURNS, lambda m: [(1062 if _value(m) > 0 else 1063, (_turns(m), 3, ELEMENTS[m["of"]], abs(_value(m))))]),
    (r"被ダメージを?(?P<value>\d+)%を?吸収" + TURNS, lambda m: [(M.HURT_TO_HP, (_turns(m), PERCENT, int(m["value"])))]),
    (r"(?:HP)?回復量" + AMOUNT + TURNS, lambda m: [_signed(714, 715, _value(m), _turns(m), PERCENT)] if m["percent"] else None),
    (r"「?状態異常[:：]「?(?P<word>%s)」?を?解除" % "|".join(AILMENTS), lambda m: [("cure", (), [AILMENTS[m["word"]]], 0)]),
    (r"(?:対象の)?(?:敵の)?被ダメージ減少効果の(?P<value>\d+)%分を無視して、?ダメージを与える", lambda m: [(M.IGNORE, (int(m["value"]),))]),
    (r"(?:敵の)?%s(?:の?効果)?(?:を貫通|貫通|を無視)(?:する)?(?!を?無効)" % W.SHIELD_LIST, _pierce),
    (r"HPがターン中の与えたダメージの(?P<value>\d+)%分を回復", lambda m: [(M.LEECH, (int(m["value"]),))]),
    (r"被ダメージを反射|反射ダメージ", lambda m: [(769, (0,), (), 1)]),
    (r"(?P<of>物理|魔法)攻撃無効(?:(?P<count>\d+)回)?" + TURNS, lambda m: [(772 if m["of"] == "魔法" else 770, (_turns(m),), (), int(m["count"] or 1))]),
    (r"攻撃反射(?P<count>\d+)回" + TURNS, _shield(769)),
    (r"「?(?P<of>全|[地水火風時空幻](?:/[地水火風時空幻])*)属性有効率" + AMOUNT + "」?" + TURNS,
     lambda m: [_signed(556, 557, _value(m), _turns(m), POINT)] if m["of"] == "全" else [_signed(540 + 2 * ELEMENTS[x], 541 + 2 * ELEMENTS[x], _value(m), _turns(m), POINT) for x in m["of"].split("/")]),
    (r"「?(?P<of>CP獲得|CP回復手段|AT UP)(?:効果)?」?を?(?:無効化?)(?:する|にする)?" + TURNS, lambda m: [("ban", (_turns(m),), [E.LOSE_DELAY if "AT" in m["of"] else E.GAIN_CP], 0)]),
    (r"「?(?:連撃効果(?:または|はまたは)?)?(?:多段式?アーツダメージ効果)?(?:を持つキャラクターは)?(?:連撃・多段攻撃|多段攻撃|連撃|多段アーツダメージの)回数(?:が|-)(?P<value>\d+)(?:回減少する)?」?(?!を?解除)", lambda m: [(M.FEWER, (int(m["value"]),))]),
    (r"(?:自身には)?加速効果を受けない", lambda m: [(M.SLOW, (1,))]),
    (r"敵がノックバックしない", lambda m: [(M.FIRM, (1,))]),
    (r"(?:最大で?)?(?:(?:対象の)?敵(?:(?P<most>\d+)体)?に|(?P<many>\d+)体の敵に)?(?:最大で?)?(?:(?P<element>[地水火風時空幻])属性の)?(?:連撃|追撃|追加|多段アーツ|アーツ)ダメージを?(?:最大で?)?(?:(?P<hits>\d+)回)?(?:まで)?を?(?:発生(?:させる|する)?|付与(?:する)?|与える)?【(?P<attr>\d+) (?P<percent>\d+) (?P<gain>\d) (?P<loss>\d+)】", _extra),
    (r"「[^」]+」を発動し、?(?:対象の)?敵を(?:(?P<hits>\d+)回)?追撃する【(?P<attr>\d+) (?P<percent>\d+) (?P<gain>\d) (?P<loss>\d+)】(?P<element>)(?P<most>)(?P<many>)", _extra),
    (r"(?:戦場(?:の|にいる))?味方全体を蘇生(?:する)?", lambda m: [("team", E.REVIVE, (PERCENT, 0, POINT, 0, POINT, 0))]),
    (r"自身以外の戦闘不能になっている戦場の味方キャラクターを蘇生・HP(?P<value>\d+)%回復", lambda m: [("team", E.REVIVE, (PERCENT, int(m["value"]), POINT, 0, POINT, 0))]),
    (r"被ダメージ減少(?:効果)?\+(?P<value>\d+)%" + TURNS, lambda m: [(706, (_turns(m), POINT, int(m["value"])))]),
    (r"(?:%s|「?AT DOWN」?|「?即死」?|遅延|アーツ駆動解除)(?:[/、と](?:%s|「?AT DOWN」?|「?即死」?|遅延|アーツ駆動解除))*(?:を)?(?:全て|すべて)?(?:に)?(?:する)?(?:無効化?)(?:する|の)?(?:効果)?%s" % (LIST, LIST, TURNS), _immune),
    (r"(?:%s|「?AT DOWN」?)(?:[/、と](?:%s|「?AT DOWN」?))*(?:を|は)?(?:全て|すべて)?解除(?:させる|される)?" % (LIST, LIST), _cure),
    (r"(?:ディレイ)(?:を|が)?-?(?P<value>\d+)(?![\d%%])%s" % r"(?P<verb>減少|短縮)?", lambda m: [(E.LOSE_DELAY, (int(m["value"]),))]),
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
    (r"HPが少ないほど敵に与えるダメージ量が変化する最大(?P<most>\d+)%" + TURNS, lambda m: [(1070, (_turns(m), 1, 0, int(m["most"]) // 100))]),
    (r"(?P<element>[無地水火風時空幻])属性(?:の相手)?に(?:対する|与える)(?:与)?ダメージ" + AMOUNT + TURNS, lambda m: [_signed(710, 711, _value(m), _turns(m), ELEMENTS[m["element"]])]),
    (r"(?:(?P<type>物理|魔法)系)?(?P<of>%s)?の?(?:与|(?:敵)?に?与える)?ダメージ" % "|".join(sorted(filter(None, DAMAGE), key=len, reverse=True)) + AMOUNT + TURNS,
     lambda m: [(M.BY_TYPE, (_turns(m), {None: 0, "物理": 1, "魔法": 2}[m["type"]], DAMAGE[m["of"] or ""], _value(m), _value(m)))] if m["percent"] else None),
    (r"(?P<pool>[HEC]P(?:/[HEC]P)*)(?:の|を|が)?" + AMOUNT + r"(?!/\d+ターン)", _pool),
    (r"最大HPの(?P<value>\d+)%分?(?:のHP)?を?回復", lambda m: [(E.GAIN_HP, (PERCENT, int(m["value"])))]),
    (NAME_GROUP + AMOUNT + TURNS, _stats),
    (r"(?:「状態異常[::]?)?「?(?P<word>%s)」?%s(?!耐性|[^。\n]*を?(?:解除|無効))" % ("|".join(AILMENTS), TURNS), _ailment),
    (r"「?状態異常[:：]「?(?P<word>%s)」?%s(?![^。\n]*を?(?:解除|無効))" % ("|".join(AILMENTS), TURNS), _ailment),
    (r"「?アーツ駆動解除(?!無効|を無効)」?", lambda m: [(ST.INTERRUPT, (0,))]),
    (r"「?即死」?", lambda m: [(E.DEATH, ())]),
    (r"「?戦闘不能回避」?(?:/?(?P<count>\d+)回)?%s" % TURNS, _shield(M.UNDYING)),
    (r"(?:(?P<count>\d+)回だけ)?戦闘不能になる寸前にHPが\d+(?:で止まる|回復する)(?:効果)?" + TURNS, _shield(M.UNDYING)),
    (r"「?ステルス(?:(?P<count>\d+)回)?」?" + TURNS, lambda m: [(M.INVISIBLE, (_turns(m),), (), int(m["count"] or 1))]),
    (r"「?完全防御(?:・改)?」?(?:/?(?P<count>\d+)回)?" + TURNS, _shield(768)),
    (r"被ダメージを無効化?(?P<count>)" + TURNS, _shield(768)),
    (r"固定ダメージを無効化?", lambda m: []),
    (r"(?:次の効果)?「[^「」]*(?:領域|聖域|シールド)[^「」]*」/?(?P<count>\d+)回" + TURNS, _shield(768)),
    (r"(?:「?(?:ダメージ|完全)反射」?)(?:/?(?P<count>\d+)回)?" + TURNS, _shield(769)),
    (r"敵の攻撃を(?P<count>\d+)回反射(?:する(?:追加)?)?" + TURNS, _shield(769)),
    (r"(?:「?アーツ反射」?)(?:/?(?P<count>\d+)回)?" + TURNS, _shield(773)))]
NUMBER = re.compile("[0-9A-Z]+[.．]")
HEADER = re.compile(r"(?:次の|下記の|以下の)?(?:効果)?「(?P<name>[^」]+)」(?:/?(?P<count>\d+)回)?(?:/(?P<turns>\d+)ターン)?")
BARE = re.compile(r"(?:次の|下記の|以下の)効果(?:/?(?P<count>\d+)回)?(?:/?(?P<turns>\d+)ターン)?")
NAMED = re.compile(r"「([^「」]+)」(?!(?:/?\d+回)?(?:/\d+ターン)?(?:の?効果)?を?(?:解除|無効))(?=/?\d+回|/\d+ターン|を?(?:発動|獲得|付与|得)|\s*:?\s*$)")      # 给出来的状态的名字
DURING = re.compile(r"「([^「」]+)」を?発動中に?、?")
DISPEL = re.compile(r"(?P<of>「[^「」]+」(?:[、/と]?「[^「」]+」)*)(?:の?効果)?を?解除(?:する)?")
PURGED = re.compile(r"(?:「[^「」]+」[、/と]?)+(?:の(?:効果|獲得))?(?:を含む[^\n]*?)?を?(?:解除|(?:完全)?無効)")
THEN = re.compile(r"(?P<first>[^。\n「」]*(?:「[^「」]*」[^。\n「」]*)*)。(?:(?P<also>さらに(?!、?このクラフト)、?)|さらに、?)?(?:このクラフトで得た完全防御で)?(?P<then>.+)", re.S)
EVERYONE = re.compile(r"(?:^|、)(?:(?P<turns>\d+)ターンの間、)?(?P<who>(?:(?:自分|自身)以外の)?(?:戦場の)?味方全体)[がは](?P<then>.+)", re.S)
WHOSE = re.compile(r"^[^、。\n]{2,9}・[^、。はの\n]{2,6}は(?=攻撃クラフト)")      # 「白ウサギ・フィーは」：给全队，但只有本人用得上
LATE = re.compile(r"「([^「」]+)」を(?:付与|発動|獲得)したターン[はに][^※\n]*得られません")
SPAN = re.compile(r"(\d+)ターンの間、?")
CAP = re.compile(r"最大(?:で)?(\d+)回(?:まで)?、?")


def _span(text):
    """句子里的「次の効果「X」2回/3ターン」，写了几回合或几次的才算。"""
    return next((m for m in (*HEADER.finditer(text), *BARE.finditer(text)) if m["turns"] or m["count"]), None)


def halfwidth(text):
    return text.replace("\r", "").translate(str.maketrans("％＋－ｰ：／，０１２３４５６７８９", "%+--:/、0123456789"))


def items(text):
    """一条一条的（1. 2. / A. B.），换行留着；没有编号的旧写法按「・」分。"""
    text = W.plain(re.sub(r"[ \t]+(?=\n|$)", "", halfwidth(text)))
    text = re.sub(r"（・?改以降を?含む）|・?改以降含む", "", text)
    text = re.sub(r"「(敵にダメージを与えた(?:時|キャラクター))」", r"\1", text)
    text = re.sub(r"^補助クラフト（(?:Passive|Command)[）)]:?(?:(?:自身|自分|戦場の味方全体|味方全体)(?:・(?:戦場の)?味方全体)?\s*(?=\n|・|$))?", "", text)
    text = re.sub(r"\(([^()\d][^()]+)\)", r"（\1）", text).replace("」 を", "」を")
    text = re.sub(r"(?<=ダメージ)（[A-Z]）", "", text)
    out, loose = [], False
    for x in re.split(r"\n\s*(?=[0-9A-Z]+[.．])", "\n" + text):
        if not loose and NUMBER.match(x) and len(out) == 1 and not NUMBER.match(out[0]) and (_span(out[0].split("\n")[-1]) or re.search("時、[^\n]*下記の効果を得る。?$", out[0])):
            out, loose = [line.strip("・ ") for line in out[0].split("\n")], True      # 没有编号的「…次の効果「X」/3ターン」下面用 1. 2. 或 A. B. 列内容
        if loose or out and _span(out[-1]) and x[:1].isalpha() and out[-1][:1].isdigit():
            out[-1] += "\n" + x.strip()                           # 「次の効果「X」/3ターン」后面的 A. B. C. 是 X 的内容，不是自己一直有的
        elif x.strip():
            out.append(x.strip())
    old = len(out) == 1 and not re.match("[0-9A-Z]+[.．]", out[0]) and not re.search("次の|下記|以下|上記|^戦闘開始時、敵全体に「", out[0]) and not _span(out[0]) and not _when(out[0].strip("・ "))
    return [x.strip("・ \n") for x in re.split(r"\n?(?=・[^\n]*[+\-時])", out[0])] if old else W.upon(out)


def scan(text, to, turns=0, count=0, chance=100, each=100, line=False, known=(), named=(), place=""):
    """效果的部分 → [{"chance", "each"（每个目标各掷的概率）, "odds"（这一项自己的）, "to", "case", "params", "cases", "cap", "stack"}]，读不懂返回 None。turns、count、chance：开头那句已经说了的；line：分行列的，里面写的概率只管这一项；known：正在说的那几个状态，再提到就是从头算；named：能按名字解除的；place：正在说的护盾是哪种領域。"""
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
                whose, effect = (Q.ME, effect[1:]) if effect[0] == "me" else (Q.TEAM, effect[1:]) if effect[0] == "team" else (to, effect)
                case, params, cases, cap, more = (*effect, *((), 0, {})[len(effect) - 2:])
                more = {**more, **({"names": [x for x in more["names"] if x in named]} if "names" in more else {}), **({"domain": W.domain(m[0]) or place} if case in M.SHIELDS else {})}
                to = Q.TEAM if case == E.REVIVE else to            # 「さらにHP+N%」也是给全队
                if case not in ("cure", *E.INSTANT, *M.PERKS) and not params[0] and turns:
                    params = (turns, *params[1:])
                params = (AILMENT_TURNS,) if case in ST.AILMENTS and params == (0,) else params
                if case in M.COUNTED and count and "回" not in m[0]:
                    cap = count
                chance = 100 if case == M.LEECH else chance        # 「50%の確率で追加ダメージ…。また、…」：后一句不归前面的概率
                out.append({"chance": chance, "each": each, "odds": odds, "to": whose, "case": case, "params": params, "cases": list(cases), "cap": cap, "stack": stack, "keep": False, "bound": (line or bool(count)) and not turns, **more})
        elif found := next(((m, x) for pattern, x in TO if (m := pattern.match(text, at))), None):
            m, to = found
        elif (m := DISPEL.match(text, at)) and (whose := [x for x in QUOTED.findall(m["of"]) if x in named]) or (m := HEADER.match(text, at)) and m["name"] in known and m["turns"]:
            case, params, whose = (E.RENEW, (int(m["turns"]),), [m["name"]]) if m.re is HEADER else (E.DISPEL, (), whose)
            for x in out if case == E.RENEW else ():               # 「被ダメージ+50%の効果とともに、「劫炎状態Ⅱ」/2ターン」：没写回合的跟着它
                if x["to"] == to and x["case"] not in ("cure", *E.INSTANT, *M.PERKS) and not x["params"][0]:
                    x["params"] = (*params, *x["params"][1:])
            out += [{"chance": chance, "each": each, "odds": odds, "to": to, "case": case, "params": params, "cases": [], "cap": 0, "stack": 0, "keep": False, "bound": False, "of": x} for x in whose]
        elif m := (HEADER.match(text, at) or BARE.match(text, at)):
            turns, count = int(m["turns"] or turns), int(m["count"] or count)
        elif not (m := GLUE.match(text, at)):
            return None
        at = m.end()
    return out


def _moves(words):
    """「攻撃クラフト/アーツ」→ kinds 等限制。"""
    out = {"kinds": []}
    for word in re.findall(MOVES, words):
        out["kinds"] += [Q.S_CRAFT if word == "Sクラフト" else ATTACK if word.startswith("通常") else ART if "アーツ" in word else Q.ITEM if word == "道具" else CRAFT]
    if "攻撃クラフト" in words or "攻撃アーツ" in words:
        out["power"] = True
    if m := re.search("([地水火風時空幻])属性", words):
        out["element"] = ELEMENTS[m[1]]
    if "物理系" in words or "魔法系" in words:
        out["magic"] = "魔法系" in words
    return out


def _need(text):
    """开头的「HPがN%以上の場合、」→ (trigger.meets 的条件, 剩下的)。"""
    if text.startswith(W.UP):
        return [["shield", False, "以上", 1]], text[len(W.UP):]
    m = COND.match(text)
    if not m:
        return [], text
    key, percent = m["pool"].lower(), bool(m["percent"])
    return [[key, percent, m["op"] or "以上", int(m["low"])]] + ([[key, percent, "未満", int(m["high"])]] if m["high"] else []), text[m.end():]


def _when(item):
    """开头的时机 → (什么时候, 限制, 剩下的)，没有时机的是 None。"""
    need, item = _need(item)
    limits = {"need": need} if need else {}
    if m := re.match(r"(?:戦闘開始時?から)?(\d+)ターンの間、?(?!.{0,12}行動終了|.{0,12}ターン終了)", item):
        limits["until"], item = int(m[1]), item[m.end():]
    if m := DURING.match(item):
        limits["during"], item = m[1], item[m.end():]
    found = next(((m, when, more) for pattern, when, more in WHENS if (m := pattern.match(item))), None)
    if not found:
        return (Q.WHILE, limits, item) if need and "until" not in limits else None
    m, when, more = found
    said = m.groupdict()
    limits.update(more)
    if said.get("moves"):
        limits.update(_moves(said["moves"]))
    if names := re.findall(r"[「『]([^」』]+)[」』]", said.get("names") or said.get("moves") or ""):      # 「Sクラフト「…」」也是点了名的
        limits["names"] = [x.strip() for x in names]
    if said.get("guarded"):
        limits["guarded"] = True
    if said.get("by"):
        limits["kinds"] = _moves(said["by"])["kinds"]
    if said.get("how"):
        limits["magic"] = said["how"] == "魔法"
    if said.get("until"):
        limits["until"] = int(said["until"])
    rest = re.sub(r"^[はにも]?、?\s*", "", item[m.end():])
    if when == Q.END:                                              # 「行動終了時にCPがN未満の場合、」
        need, rest = _need(rest)
        limits.update({"need": need} if need else {})
    return when, limits, rest


def _default(when, effect, head):
    """没说给谁的：坏的、解除护盾那样的给对方，别的给自己。"""
    if effect.get("own"):                                          # 「…を解除/無効」：说的是带着它的人
        return effect["to"]
    if effect["case"] == E.EXTRA:
        return Q.FOE if effect["to"] == Q.ME else effect["to"]
    if effect["case"] in (E.DISPEL, "ban") and effect["to"] == Q.ME and (when in (Q.HIT, Q.SPARED, Q.FOILED) or when == Q.USE and not effect.get("under")) and not re.search("自身|自分", head):
        return Q.FOE
    if effect["to"] != Q.ME or when not in (Q.HIT, Q.USE, Q.HURT, Q.SPARED, Q.FOILED) or re.search("自身|自分", head):
        return effect["to"]
    if effect["case"] == "cure":
        return Q.ME if ST.STUN in effect["cases"] or CURES["能力低下"][0] in effect["cases"] else Q.FOE
    return Q.FOE if effect["case"] != "immune" and ST.harmful(effect["case"], effect["params"]) and when != Q.USE else Q.ME


def _clean(text):
    return re.sub(r"（[^（）]*）|※[^\n]*", "", text)


def _aside(text):
    return "".join(re.findall(r"（[^（）]*）|※[^\n]*", text))


def _blocks(lines):
    """分行列的 → [(原文, 去掉行首的「・」「A.」的原文, 是不是上一行的下一层, 自己有没有时机)]。有时机的把它的下一层并进来。"""
    out, lettered, deep = [], False, bool(lines) and lines[0][0] in " 　-"
    for line in lines:
        under = not deep and line[0] in " 　-" or lettered and line[0] == "・"      # 「A.」下面的「・」也是下一层
        lettered = lettered or bool(re.match("[0-9A-Za-z][.．]", line))
        body = re.sub(r"^\s*(?:・|-|[0-9A-Za-z][.．]|\(\d\))?\s*", "", line)
        if under and out and out[-1][3]:
            out[-1] = (*out[-1][:1], out[-1][1] + "\n" + line.strip(), *out[-1][2:])
        elif _clean(body).strip():
            out.append((line, body, under, bool(_when(WHOSE.sub("", _clean(body))))))
    return out


def _alternatives(when, limits, rest):
    """「…時、または…時」：几个时机给同样的。"""
    out = [(when, limits)]
    while (m := re.match(r"(?:、?または|/)、?", rest)) and (more := _when(rest[m.end():])) and more[0] != Q.WHILE:
        out.append((more[0], {**({"during": limits["during"]} if "during" in limits else {}), **more[1]}))
        rest = more[2]
    return out, rest


def parse(item, contents=lambda name: None, named=(), within=()):
    """一条 → ([(什么时候, 限制, [效果])], [没读懂的句子])；不带时机的是 ([], [])。contents：只提了名字的状态，它的内容（分行的原文）；named：别处按名字提到的，要认得出来；within：这一条写在哪些状态里面。
    「次の効果「X」/3ターン」里带时机的，由一个载体（"carrier"）带着，X 没了就没；「戦闘開始時」给的 X，数值在表里，这里只补载体。"""
    item = SPEC.sub(_spec, re.sub(r"^(?:[0-9A-Z]+[.．]+|・)\s*", "", item))
    if both := re.match(r"戦闘開始時(?:/|、?または)([^\n、]*?使用(?:すると|する時|時))、?", item):
        rest = item[both.end():]
        first, second = (parse(x, contents, named, within) for x in (both[1] + "、" + re.sub(r"。この戦闘不能回避[^\n]*", "。", rest), "戦闘開始時、" + rest))      # 「この…を発動する時」那句只算一次
        return first[0] + second[0], first[1]
    first, *lines = item.split("\n")
    if several := re.search(r"(?:「[^「」]+」、)+「[^「」]+」(?=/\d+ターン)", first):      # 「闘気Ⅰ」、「闘気Ⅱ」、「闘気Ⅲ」/4ターン：一个一个给
        parts = re.findall("「[^「」]+」", several[0])
        if all(contents(x[1:-1]) for x in parts) and not any(_clean(x).strip() for x in lines):
            each = [parse("\n".join([first.replace(several[0], x), *lines]), contents, named, within) for x in parts]
            return [x for found, _ in each for x in found], [x for _, missed in each for x in missed]
    plain = re.sub(r"^[^、。\n]{2,9}・[^、。はの\n]{2,6}は(?=自身の|回避)|^自身が(?=(?:攻撃)?クラフト|アーツ)", "", _clean(first).strip())      # 「白ウサギ・フィーは」
    found, start = _when(plain), re.match(r"戦闘開始時(?:、|に、?|(?=から\d+ターンの間))", plain)
    if start and (later := re.match("[^。「」]*。(?:この|その)?(.+)", plain)) and (_when(later[1]) or (Q.WHILE,))[0] != Q.WHILE:
        return parse("\n".join([later[1], *lines]), contents, named, within)      # 「戦闘開始時、戦闘不能回避1回を得る。この戦闘不能回避を発動した時、…」：开战那句在表里
    if not found and start:
        found = (Q.START, {}, plain[start.end():])
    if (all_of := EVERYONE.search(plain)) and (_when(all_of["then"]) or (Q.WHILE,))[0] != Q.WHILE:      # 「味方全体は攻撃クラフトを使用して敵にダメージを与えた時、…」：人人带着
        got, missed = parse("\n".join([all_of["then"], *lines]), contents, named, within)
        when, limits, _ = _when(plain[:all_of.start()]) or (Q.START, {}, "")
        return [(when, {**limits, "chance": 100, "each": 100}, [carrier(int(all_of["turns"] or 0), Q.MATES if "以外" in all_of["who"] else Q.TEAM, got)])] if got else [], missed
    if not found:                                                  # 旧写法：一直有的后面接着写时机
        late = re.match(r"[^\n]*?、((?:毎ターン|ダメージを受けた時)[^\n]*)$", plain)
        return parse(late[1], contents, named, within) if late and not lines else ([], [])
    whens, head = _alternatives(*found)
    when, limits = whens[0]
    if (two := THEN.match(head)) and _when(two["then"]) and (_when(two["then"]) or (Q.WHILE,))[0] != Q.WHILE:      # 「…完全防御1回を得る。このクラフトで得た完全防御で敵からのダメージを防いだ時、…」：后一句由前一句给的带着
        if two["also"] and not re.search("味方全体", two["first"]):      # 「…「創刃」/3ターンを獲得する。さらに攻撃クラフトを使用して…時、「創刃」/3ターンを発動する」：两件事
            each = [parse("\n".join([x, *lines]), contents, named, within) for x in (plain[:len(plain) - len(head)] + two["first"], two["then"])]
            return each[0][0] + each[1][0], each[0][1] + each[1][1]
        head, own = two["first"], two["then"]
        turns = re.search(r"/\d+ターン", head)
        to = next((m[0] for pattern, to in TO if to in (Q.TEAM, Q.MATES) and (m := pattern.search(head))), "自身に")
        head, lines = head + "、%s次の効果%s" % (to, turns[0] if turns else "/99ターン"), [*lines, "・" + own]
    known = {*within, limits.get("during")}
    names = [m[1] for m in NAMED.finditer(head)]
    remarks = [x for x in lines if not _clean(x).strip()]
    if len(remarks) == len(lines):
        lines = [x for name in names if name not in known for x in (contents(name) or "").split("\n") if x.strip()]
    rows = _blocks(lines)
    aside = _aside("\n".join([first, *remarks, *(body for _, body, _, own in rows if not own)]))
    shared = {}
    if spent := re.search(r"行動終了時に([HEC]P)が(\d+)(%?)以上から", aside):      # 「行動終了時にCPがN以上からN未満になった場合は付与されません」：每手结束时看
        whens, shared["settled"] = [(Q.END, limits)], [[spent[1].lower(), bool(spent[3]), "未満", int(spent[2])]]
    elif when == Q.WHILE:
        shared["lapse"] = not re.search("継続|戦闘終了まで", aside + head)
    if once := re.search(r"(?:付与は|発動は|戦闘中、?(?:最大)?)(\d+)回(?:のみ|だけ|まで)", aside + head):
        shared["times"] = int(once[1])
    if once := re.match(r"(\d+)回だけ、?(?!戦闘不能になる寸前)", head):
        shared["times"], head = int(once[1]), head[once.end():]
    effects = scan(head, Q.ME, known=known, named=named) if when != Q.START or re.search("敵全体の[^次]*を解除", head) else []
    if effects is None:
        return [], [head]
    if any(x["case"] == "ban" and not x["params"][0] for x in effects):      # 当场解除的不会一直无效；只有无效、没写几回合的算 1 回合（自定）
        effects = [{**x, "params": (1,)} if x["case"] == "ban" and not x["params"][0] else x for x in effects if x["case"] != "ban" or x["params"][0] or all(e["case"] != "cure" for e in effects)]
    said = {"to": Q.ME, "turns": 0, "count": 0, "chance": 100, "each": 100}      # 分行列的，按开头那句说的给谁、几回合
    at = 0
    while to := min(((m.start(), n, m.end(), to) for n, (pattern, to) in enumerate(TO) if (m := pattern.search(head, at))), default=None):      # 从左到右，「自身以外の味方全体」不再算一次「味方全体」
        _, _, at, said["to"] = to
    if m := _span(head):
        said.update(turns=int(m["turns"] or 0), count=int(m["count"] or 0))
    if m := SPAN.search(head):
        said["turns"] = int(m[1])
    if m := CHANCE.search(head):
        said["each" if m["each"] else "chance"] = int(m[2])
    missed, lost, holds, beside = [], False, [], []
    lasting = names or said["turns"] or said["count"] or when in (Q.WHILE, Q.START)
    for line, body, under, own in rows:
        if lost and under:
            got = None
        elif own:
            theirs = WHOSE.match(body)
            got, more = parse(body[theirs.end():] if theirs else body, contents, named, (*known, *names))
            got = [(x[0], {**x[1], **({"mine": True} if theirs else {}), **({"again": True} if "再獲得" in body else {})}, x[2]) for x in got]
            if not lasting and (alone := re.search(r"/(\d+)ターン$", body)) and not got:      # 「行動終了時、EP-10%/3ターン」：自己带几回合
                got, more = parse(body[:alone.start()], contents, named, (*known, *names))
                effects.append(carrier(int(alone[1]), said["to"], got))
            elif not lasting:                                      # 「使用すると、次の効果を得る」下面再写「クラフトを使用する時」：就是这一次
                beside += [x for x in got if x[0] == when]
                more += [body.split("\n")[0]] if any(x[0] != when for x in got) else []
            else:
                for x in got:
                    more += [body.split("\n")[0]] if (fit := _always(x, said["turns"], said["to"])) is None else []
                    effects += fit or []
                    holds += [(_of_perk(x[2][0]) or x[0], *x[1:])] if fit == [] else []
            missed += more
            continue
        else:
            got = scan(_clean(body), line=True, known=known, named=named, place=W.domain(head), **said)
            got = got and [x for x in got if x["case"] not in ("ban", "immune") or x["params"][0] or lasting]      # 当场生效的只解除，不会一直无效
        if got and (most := re.search(r"最大(\d+)回まで", head)):
            got = [{**x, "stack": int(most[1])} for x in got]
        if when != Q.START:
            effects += [{**x, "under": True} for x in got or [] if x["case"] not in M.PERKS]
        perks = [x for x in got or [] if x["case"] in M.PERKS]
        holds += [(_of_perk(x), {"chance": x["odds"]}, [{**x, "to": Q.ME, "keep": False}]) for x in perks if lasting]
        missed += [line.strip()] if got is None and (when != Q.START or re.search("^(?!戦闘開始).*(?:時|場合)、", _clean(body))) or perks and not lasting else []
        lost = got is None if not under else lost
    keep = bool(re.search("上書きされません|再付与されない", aside))
    name = _main(names)
    for x in (x for when, _, mine in holds if when == Q.FALL and "重複します" in aside for x in mine):
        x["stack"] = 9                                             # 倒下几个加几份
    if holds or name in named and name not in known:
        whose = {_default(when, x, head) for x in effects if x.get("under")} - {Q.ME}
        guess = said["to"] if said["to"] != Q.ME or when not in (Q.HIT, Q.HURT) or re.search("自身|自分", head) else Q.FOE if whose or not effects and "付与" in head else Q.ME
        guess = Q.ME if guess == Q.FOE and re.search("(?:得る|獲得する)。?$", head) else guess
        if guess in (Q.FOE, Q.FOES):                               # 「戦場の敵全体」是从施加的人那边说的，挂着它的人这边就是全队
            holds = [(when, limits, [{**x, "to": Q.TEAM if x["to"] == Q.FOES else x["to"]} for x in mine]) for when, limits, mine in holds]
        for x in (x for when, _, mine in holds if when in (Q.END, Q.WHILE, Q.GONE) for x in mine if x["to"] == Q.FOE):      # 没有对手的时机说「敵」，就是带着它的人
            x["to"] = Q.ME
        for x in effects:
            x["to"] = guess if x.get("own") and x.get("under") and x["to"] == Q.ME else x["to"]
        effects.append({**carrier(said["turns"], guess, holds, name), "chance": said["chance"], "each": said["each"], "bound": bool(said["count"]) and not said["turns"]})
    groups = {}
    for effect in effects:
        effect.update(to=effect["to"] if effect["case"] == "carrier" else _default(when, effect, head), keep=keep)
        if effect["case"] == E.DEATH and effect["to"] in (Q.ME, Q.TEAM, Q.MATES):
            missed.append("即死は%s" % effect["to"])               # 一定是读错了对象
            continue
        if effect["case"] == M.UNDYING and "何度でも発動" in aside:
            effect["cap"] = 0                                      # 条件满足就一直有
        groups.setdefault((_of_perk(effect), effect["chance"], effect["each"]), []).append(effect)
    return [(what or own, {**limits, **shared, "chance": chance, "each": each}, mine) for own, limits in whens for (what, chance, each), mine in groups.items()] + beside, missed


def _main(names):
    """一起给的几个名字里，下面的内容写的是哪一个：不是領域的优先，其次最后一个。"""
    return next((x for x in reversed(names) if not W.domain("「%s」" % x)), names[-1] if names else "")


def _always(trigger, turns, to):
    """状态里的「アーツを使用する時、ダメージ+N%」没写回合：就是这几种出手的伤害一直加，不用等时机 → 这些效果；别的触发是 []；表达不了的是 None。"""
    when, limits, effects = trigger
    if when != Q.USE or not any(x["case"] == M.BY_TYPE and not x["params"][0] and not x.get("under") for x in effects):
        return []
    kind = {(ATTACK,): 1, (CRAFT,): 2, (ART,): 3, (ATTACK, CRAFT): 4, (CRAFT, ART): 6}.get(tuple(k for k in (ATTACK, CRAFT, ART) if k in limits.get("kinds", ())))
    if (limits.get("element") or limits.get("names")) and all(x["case"] == M.BY_TYPE for x in effects):      # 「水属性攻撃アーツを使用する時、アーツダメージ+100%」、点了名的招式：出手的时候加
        trigger[2][:] = [{**x, "case": M.MORE, "params": (x["params"][3],)} for x in effects]
        return []
    if not kind or set(limits) - {"kinds", "power", "chance", "each"} or limits["chance"] < 100 or any(x["case"] != M.BY_TYPE for x in effects):
        return None
    return [{**x, "to": to, "under": True, "params": (turns, 0, kind, *x["params"][3:])} for x in effects]


def carrier(turns, to, holds, name=""):
    """带着 holds 的状态，当作一项效果。"""
    return {"case": "carrier", "params": (turns,), "cases": [], "cap": 0, "stack": 0, "odds": 100, "chance": 100, "each": 100, "bound": False, "keep": False, "to": to, "name": name, "holds": holds}


def _of_perk(effect):
    """出手的特性是哪个时机的，别的效果是 None。"""
    return None if effect["case"] not in M.PERKS else Q.COMBO if effect["case"] == M.FEWER else Q.STRIKE


# ---- 只提了名字的状态 ----
@functools.lru_cache(maxsize=4)
def _book(design):
    """({名字: {技能组: [(技能, 内容)]}}, 按名字提到的 [名字], 给出来过的 [名字], 给的那一手没有效果的 {名字})。"""
    written, asked, given, late = {}, set(), set(), set()
    for sid, row in sorted(design.table("skill").items()):
        for item in items(ST.notes_of(design, row)[0]) if row["_type"] in (ST.PASSIVE, ST.AURA) else ():
            asked |= {m[1] for m in DURING.finditer(item)} | {x for m in DISPEL.finditer(item) for x in QUOTED.findall(m["of"])} | {x for m in PURGED.finditer(item) for x in QUOTED.findall(m[0])}
            given |= set(NAMED.findall(_clean(item)))
            late |= set(LATE.findall(item))
            first, *lines = item.split("\n")
            names = [m[1] for m in NAMED.finditer(_clean(first))]
            lines = [x for x in lines if _clean(x).strip()]
            if names and lines:
                written.setdefault(_main(names), {}).setdefault(row["_skillGroup"] or sid, []).append((sid, "\n".join(lines)))
    return written, sorted(asked & given), sorted(given), late


def _contents(design, sid, name):
    """这个技能里写的；没有就找编号最近的技能组（多半是同一个角色的另一个被动）里同一级的。"""
    groups = _book(design)[0].get(name)
    if not groups:
        return None
    mine = design.row("skill", sid)["_skillGroup"] or sid
    near = groups[min(groups, key=lambda g: (g != mine, abs(g - mine)))]
    level = sum(s < sid for s, row in design.table("skill").items() if row["_skillGroup"] == mine) if mine != sid else 0
    return next((text for s, text in near if s == sid), near[min(level, len(near) - 1)][1])


@functools.lru_cache(maxsize=4)
def _carriers(design):
    """载体用的状态行：自己没有效果、有图标的。免疫用的（_icons）排在后面，留给没名字的。"""
    return [sid for sid, row in sorted(design.table("status").items(), key=lambda x: (not x[1]["_event"], x[0])) if row["_case"] == ST.BASIC and row["_iconId"] and not row["_excludingGroupId"] and sid not in ST.SPECIAL] or [ST.BASIC]


@functools.lru_cache(maxsize=4)
def _numbers(design):
    names = _book(design)[2]
    return {name: _carriers(design)[i % len(_carriers(design))] for i, name in enumerate(names)}


def _carrier(design, name, key=""):
    return _numbers(design).get(name) or icon(design, ST.BASIC, key)


# ---- 用 status 表的哪一行显示 ----
@functools.lru_cache(maxsize=4)
def _icons(design):
    """{StatusCase: [有图标、不会顺带解除别的、没有触发时机的行]}，一行都没有的用没图标的；要次数的那几种都有时机，不看。另有用处的几行除外。"""
    out, plain = {}, {}
    for sid, row in sorted(design.table("status").items()):
        if not sid or sid in ST.SPECIAL:
            continue
        good = row["_iconId"] and (row["_case"] in M.COUNTED or not row["_event"] and not row["_excludingGroupId"])
        (out if good else plain).setdefault(row["_case"], []).append(sid)
    taken = set(_numbers(design).values())
    out[ST.BASIC] = [sid for sid in out.get(ST.BASIC, ()) if sid not in taken] or [ST.BASIC]      # 有名字的状态占着的不能顶掉
    return {**plain, **out}


def icon(design, case, key):
    """同一种状态按 key 分散开，免得两个被动给的互相顶替。"""
    rows = _icons(design).get(case) or [0]
    return rows[zlib.crc32(key.encode()) % len(rows)]


def spare(design, add, taken):
    """add 的状态编号，被占了就换同一种的另一个，有图标的优先；都占了还用原来的。"""
    if add["id"] not in taken:
        return add["id"]
    plain = (sid for sid, row in sorted(design.table("status").items()) if sid and row["_case"] == add["case"] and not row["_event"] and not row["_excludingGroupId"])
    return next((sid for sid in (*_icons(design).get(add["case"], ()), *plain) if sid not in taken), add["id"])


def _add(design, effect, key):
    if effect["case"] == "carrier":
        sid = _carrier(design, effect["name"], key)
        holds = [{**make(design, *x, "%s-%d" % (key, n)), "late": effect["name"] in _book(design)[3]} for n, x in enumerate(effect["holds"])]
        for add in (add for t in holds if t["when"] == Q.WHILE for _, add in t["gives"]):
            add["bound"] = add["bound"] or sid * (not add["params"][0])      # 看条件给的，状态没了也没
        return {**plain(ST.BASIC, effect["params"]), "id": sid, "keep": effect["keep"], "harmful": effect["to"] in (Q.FOE, Q.FOES), "holds": holds}
    if effect["case"] in (E.RENEW, E.DISPEL):
        return {**plain(effect["case"], effect["params"]), "chance": effect["odds"], "of": _carrier(design, effect["of"])}
    case, cure = effect["case"], effect["case"] == "cure"
    immune = case in ("immune", "ban")
    where = effect.get("domains")
    case = ST.BASIC if cure or immune else case
    params = [*effect["params"], 0, 0, 0, 0, 0, 0][:6]
    return {"id": 0 if case in (*E.INSTANT, *M.PERKS) and case != E.REVIVE or cure else icon(design, case, key), "case": case, "params": params, "chance": effect["odds"], "bonus": 0, "without": [], "cures": effect["cases"] if cure else [], "cases": effect["cases"] if case == M.PIERCING else [], "cap": effect["cap"], "bound": 0,
            "blocks": [[0, c, 0] for c in effect["cases"] if where is None or c not in M.SHIELDS] + [[_carrier(design, x), 0, 0] for x in effect.get("names", ())] + [[n, M.FEWER, 0] for n in effect.get("fewer", ())] if immune else [], "harmful": effect["case"] == "ban" if immune else not cure and ST.harmful(case, params), "stack": effect["stack"], "keep": effect["keep"],
            **({"domain": effect["domain"]} if "domain" in effect else {}), **({"bars" if immune else "domains": where} if where is not None else {})}


def plain(case, params):
    return {"id": 0, "case": case, "params": [*params, 0, 0, 0, 0, 0, 0][:6], "chance": 100, "bonus": 0, "without": [], "cures": [], "cap": 0, "bound": 0, "blocks": [], "harmful": False, "stack": 0, "keep": False}


def make(design, when, limits, effects, key):
    again = limits.pop("again", False) if "again" in (limits := dict(limits)) else False
    if "during" in limits:
        limits = {**limits, "during": _carrier(design, limits["during"])}
    trigger = {**Q.make(when, _gives(design, effects, key), **limits), "key": key}
    if when == Q.SAVED and trigger["magic"] is None:               # 「この戦闘不能回避を発動する時、戦闘不能回避1回を獲得する」：补的那层不是「この」，用掉时不再补；限定「物理攻撃を受けて」这类的写明每次都上書き，一直接得上
        for add in (add for _, add in trigger["gives"] if add["case"] == M.UNDYING):
            add["last"] = True
    if when == Q.GUARD or again:
        for add in (add for _, add in trigger["gives"] if add["case"] in (M.UNDYING, *M.SHIELDS)):
            add["last"] = True
            if again and add["case"] in M.SHIELDS:
                add["refill"] = True                               # 连同领域带着的一起再来（status.refill）
    return trigger


def _gives(design, effects, key):
    out, shields, carriers = [], {}, {}
    for n, effect in enumerate(sorted(effects, key=lambda x: (x["case"] not in M.SHIELDS, x["case"] == 768, x["case"] != "carrier"))):
        if effect["case"] in M.SHIELDS and effect["to"] in shields:
            continue                                               # 「水の領域」和下一行的「被ダメージを無効化」是一回事
        add = _add(design, effect, "%s-%d" % (key, n))
        if effect["case"] in M.SHIELDS:
            shields[effect["to"]] = add["id"]
        elif effect["case"] == "carrier":
            carriers[effect["to"]], add["bound"] = add["id"], shields.get(effect["to"], 0) if effect["bound"] else 0
        elif effect.get("under") and effect["to"] in carriers and add["case"] not in E.INSTANT and not add["cures"] and effect["case"] not in M.COUNTED:
            add["bound"] = carriers[effect["to"]]                  # 有名字的状态：没了一起没，从头算也一起
        elif effect["bound"] and add["case"] not in E.INSTANT and not add["cures"] and effect["case"] not in M.COUNTED:
            add["bound"] = shields.get(effect["to"], 0)            # 有次数的护盾带着的，护盾没了就没
        out.append((effect["to"], add))
    return out


def attach(design, battle, side, text, key, leaders=()):
    """战斗规则里的一句，side 每人带着，在 passive.opening 之前调。leaders：指挥的是第几个敌人，都倒下就失效，空的是各人自己的。一直有的进 "opening"，带时机的进 "triggers"。"""
    units, foes, found = S.alive(battle, side), S.alive(battle, S.ENEMY), parse(text)[0]
    leaders = [foes[n]["order"] for n in leaders]
    assert found or side == S.ENEMY or not leaders, "一直有的效果，指挥的人要在这一方：%s" % text
    if found:
        for unit in units:
            unit["triggers"] += [{**make(design, *x, "%s-%d" % (key, n)), "src": list(leaders) or None} for n, x in enumerate(found)]
        return
    for unit in [u for u in units if u["order"] in leaders] or units:
        adds = [add for _, add in _gives(design, scan(text, Q.ME), key)]
        taken = {a["id"] for given in (*(K.load(design, sid) for sid in unit["passives"]), *unit["opening"]) for a in given["adds"]}
        for add in adds:
            add["id"] = spare(design, add, taken)
            taken.add(add["id"])
        unit["opening"].append({"_type": K.AURA if leaders else K.PASSIVE, "chance": 100, "cast": K.SELF | (K.TEAM if leaders else 0), "adds": adds})


@functools.lru_cache(maxsize=4096)
def read(design, sid):
    """一个被动的触发效果。返回的是缓存本身，只读。"""
    row, out = design.row("skill", sid), []
    real, named = ST.adds(design, row), _book(design)[1]
    pierces = any(a["case"] == M.PIERCE for a in real)             # 表里已经有的不重复给
    notes = ST.notes_of(design, row)[0]
    for n, item in enumerate(items(notes)):
        found, missed = parse(item, lambda name: _contents(design, sid, name), named)
        for text in missed:
            log.info("被动 %d 没做：%s", sid, text)
        for part, (when, limits, effects) in enumerate(found):
            effects = [x for x in effects if x["case"] != M.PIERCING or not pierces]
            if effects:
                key = "%d-%d-%d" % (row["_skillGroup"] or sid, n, part)
                out.append(make(design, when, {**limits, "again": "再獲得" in item}, effects, key))
                for _, add in out[-1]["gives"]:
                    if add["case"] == M.UNDYING and not add["cap"] and (beaten := ST.UNSAFE.search(notes)):
                        add["beaten"] = beaten[1] == "魔法"
                    if add["case"] == M.UNDYING and ST.FIRM.search(notes):
                        add["firm"] = True
                if when == Q.START:                                # 护盾和数值是表里给的，载体跟着护盾，数值跟着载体
                    for _, add in out[-1]["gives"]:
                        turns = add["params"][0]
                        add["bound"] = 0 if turns else next((a["id"] for a in real if a["case"] in M.SHIELDS and a["cap"]), 0)
                        add["parts"] = [a["id"] for a in real if turns and a["params"] and a["params"][0] == turns and a["case"] not in (*M.COUNTED, *E.INSTANT)]
    return out
