"""オーブメント・M 的 LINE 效果：星盘行（star_plate）的说明 → 触发效果（trigger.py）。纯函数。

哪几行生效由 services/star_stone.Stones.line_rows 算。星盘行把一个空的 Basic 状态换进「HP強化（オーブメント・M効果）」那类被动，做什么只写在说明里，句式固定：
  一直有的（「水属性の相手に与えるダメージが5％上昇」）→ 开战就给；
  「…を使用すると / …で敵にダメージを与えると / 戦闘開始時に、N％の確率で」+ 自己带着的「…すると、…」、挂在敌人身上的「条件：…」、或者直接给的效果。
一直有的和主石英开场给的走同一路（passive.py），复活、被限时的顶替过都补得回来；和这个人的被动撞了状态编号就换一个，来源不同的都算数。
自己带着的、挂在敌人身上的是一个载体（note.py 的 "carrier"），用换进去的那个状态的编号；「効果の付与は1回のみ」是载体里的触发只发动一次，发动过载体就没用了。
"""
import functools
import logging
import re

from . import note as N
from . import skill as K
from . import status as ST
from . import trigger as Q

log = logging.getLogger(__name__)
HEAD = re.compile(r"(?:クラフト「(?P<name>[^」]+)」(?:で(?P<hit>敵にダメージを与えると)|を使用すると)|戦闘開始時に)、(?P<chance>\d+)%の確率で")
ALSO = re.compile(r"\n[（(]通常衣装[^\n]*クラフト「([^」]+)」[^\n]*")      # 平时那身衣服用的是另一招
ONCE = re.compile(r"[（(]効果の付与は(\d+)回のみ[）)]")
OWN = re.compile(r"次の効果「(?P<body>.*)」を(?:(?P<turns>\d+)ターン)?獲得")
CURSE = re.compile(r"次の効果「[^」]*」/(?P<turns>\d+)ターンを敵に付与\n(?P<body>.*)")
DIRECT = re.compile(r"次の効果を付与\n・敵は(?P<body>.*)")
WHILE = re.compile(r"(?P<turns>\d+)ターンの間、(?P<body>.*と、.*)の効果を(?P<times>\d+)回付与")
ENDING = re.compile(r"、行動終了時に(?P<body>[^、]*)/(?P<turns>\d+)ターン$")
SELF_WHENS = [(re.compile(pattern), when) for pattern, when in (      # 自己带着的
    ("(?:自身が)?敵からのダメージを受けると、", Q.HURT), ("自身が攻撃をミスすると、", Q.MISS), ("敵が攻撃をミスすると、|敵の攻撃を回避すると、", Q.EVADE), ("敵にダメージを与えると、?", Q.HIT),
    ("敵が戦闘不能になる寸前にHPが回復した時、", Q.SPARED), ("敵が戦闘不能になると、", Q.KILL), ("戦闘不能になる寸前にHPが回復した時、", Q.SAVED), ("戦闘不能になると、", Q.FALL))]
MARKED, FRIEND = "条件:上記効果を付与された敵", "条件:味方(?:キャラクター)?が上記効果を付与された敵"
FOE_WHENS = [(re.compile(pattern), when, to) for pattern, when, to in (      # 挂在敌人身上的：对敌人来说是什么时候，没写给谁的给谁
    (MARKED + "はダメージを受けると、", Q.HURT, Q.ME), (MARKED + "が戦闘不能になると、", Q.FALL, Q.FOE), (MARKED + "[はが]戦闘不能になる寸前にHPが回復した時、", Q.SAVED, Q.ME),
    (MARKED + "は攻撃をミスすると、?", Q.MISS, Q.ME), (MARKED + "に対し、味方(?:キャラクター)?は攻撃をミスすると、", Q.EVADE, Q.FOE),
    (FRIEND + "からのダメージを受けると、", Q.HIT, Q.FOE), (FRIEND + "の攻撃により戦闘不能になると、", Q.KILL, Q.FOE), (FRIEND + "の攻撃により戦闘不能になる寸前にHPが回復した時、", Q.SPARED, Q.FOE))]
SEEN = {"ダメージを与えた": "", "、自身": "、", "敵自身": "自身", "敵全体": "味方全体", "撃破したキャラクター": "敵"}      # 说明里的称呼 → 挂着它的敌人那边的称呼


def _effects(text, to, turns=0):
    """→ 效果，读不懂是 None。"""
    text = re.sub("[「」]|/1回", "", re.sub(r"(付与|獲得)(?:されます|します)|。$", r"\1", text)).replace("全状態異常を解除するとともに", "")      # 开战时身上还没有异常
    text = re.sub(r"(\d+)ターンの間に(\d+)回だけ完全防御", r"完全防御\2回/\1ターン", text)
    text = re.sub("属性のダメージが", "属性の被ダメージが", re.sub("自身(?=全|AT)", "自身に", text))
    return N.scan(text, to, turns)


def _struck(when):
    """「敵にダメージを与えると」：没有威力的招式不算。"""
    return {"power": True} if when == Q.HIT else {}


def _carried(body, turns, times, foe=False):
    """「…すると、…」→ 载体；没有时机的 → 直接给的效果。读不懂是 None。"""
    if foe:
        when, to, m = next(((when, to, m) for pattern, when, to in FOE_WHENS if (m := pattern.match(body))), (None, None, None))
    else:
        when, to, m = next(((when, Q.ME, m) for pattern, when in SELF_WHENS if (m := pattern.match(body))), (None, Q.ME, None))
    text = body[m.end():] if m else body.lstrip("・")
    for word, seen in SEEN.items() if foe and m else [("敵自身", "敵")]:
        text = text.replace(word, seen)
    if not m:
        return _effects(text, Q.FOE if foe else Q.ME, turns)
    ending = ENDING.search(text)                                   # 给的东西里又有一个自己带触发的
    held = _effects(ENDING.sub("", text), to)
    if held and ending:
        held.append(N.carrier(int(ending["turns"]), to, [(Q.END, {}, _effects(ending["body"], Q.ME))]))
    return held and [N.carrier(turns, Q.FOE if foe else Q.ME, [(when, {"times": times, **_struck(when)}, held)])]


def parse(text):
    """→ [(什么时候, 限制, [效果])]，读不懂是 []。"""
    text = N.halfwidth(text).removeprefix("自身:")
    names = ALSO.findall(text)
    once = ONCE.search(text)
    text = re.sub("(付与|獲得)(?:します|する)", r"\1", ONCE.sub("", ALSO.sub("", text))).strip("。\n ")
    times, head = int(once[1]) if once else -1, HEAD.match(text)
    if not head:
        effects = _effects(text, Q.ME) if text != "なし" else []
        return [(Q.START, {}, effects)] if effects else []
    body, when = text[head.end():], Q.HIT if head["hit"] else Q.USE if head["name"] else Q.START
    if m := CURSE.match(body):
        effects = _carried(m["body"], int(m["turns"]), times, foe=True)
    elif m := OWN.match(body):
        effects = _carried(m["body"], int(m["turns"] or 1), times)
    elif m := DIRECT.match(body):
        effects = _effects(m["body"], Q.FOE)
    elif m := WHILE.match(body):
        effects = _carried(m["body"], int(m["turns"]), int(m["times"]))
    else:
        effects = _effects(body, Q.ME)
    limits = {"names": [head["name"], *names]} if head["name"] else {}
    return [(when, {**limits, **_struck(when), "chance": int(head["chance"])}, effects)] if effects else []


@functools.lru_cache(maxsize=1024)
def read(design, rid):
    """星盘的一行 → 触发效果。返回的是缓存本身，只读。"""
    row = design.row("star_plate", rid)
    text = (design.row("text_jp", row["_skillNote"]) or {}).get("_text") or ""
    found = parse(text)
    if not found and text != "なし":
        log.info("LINE %d 没做：%s", rid, text)
    out = [N.make(design, when, limits, effects, "line-%d-%d" % (row["_slotSkillGroup"], row["_skillGroup"])) for when, limits, effects in found]
    for _, add in (x for t in out for x in t["gives"]):
        if "holds" in add and row["_switch_add1"]:
            add["id"] = row["_switch_add1"]
    return out


def _lasts(t):
    return t["when"] == Q.START and t["chance"] == 100 and not any("holds" in add or add["params"][0] for _, add in t["gives"])


def of_hero(design, rows, taken=()):
    """→ (触发效果, 开场给的)，加进单位的 "triggers"、"opening"。taken：这个人别的常驻加成占着的状态编号。"""
    triggers, opening, taken = [], [], set(taken)
    for t in (t for rid in rows for t in read(design, rid)):
        if not _lasts(t):
            triggers.append({**t, "src": None})
            continue
        adds = []
        for _, add in t["gives"]:
            adds.append({**add, "id": N.spare(design, add, taken)})
            taken.add(adds[-1]["id"])
        opening.append({"_type": K.PASSIVE, "chance": 100, "cast": K.SELF, "adds": adds})
    return triggers, opening
