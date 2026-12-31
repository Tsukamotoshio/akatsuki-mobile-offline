"""新手教学：什么时候开、什么时候由服务器完成（rules/tutorials.json），以及客户端右下角的「Skip」。

教学是 _type 32 的任务。客户端按任务状态显示指引（进行中、没有当前步骤、完成到第 n 步），多数步骤由客户端自己发触发器推进。
接取触发器是 95<任务后两位>1：条件只有「还没接」，9014、9016、9051 的还送教学要用的东西，所以由服务器执行它来开，不直接接任务。
Skip：客户端把这一组教学剩下的步骤、完成触发器一起发来（TutorialSkipTriggers 257），全部完成了按钮才消失。
"""
import functools
import json
import os

from . import airship as SHIP
from . import quest as Q

RULES = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "rules", "tutorials.json")
TYPE = 32                                                   # QuestType：教学，剧情里的子任务也是这种
IDS = range(9001, 9100)
GIFTS = 2000000


@functools.lru_cache(None)
def rules(path=RULES):
    with open(path, encoding="utf-8") as f:
        return {int(k): v for k, v in json.load(f)["tutorials"].items()}


def start_trigger(qid):
    return 95001 + (qid - 9000) * 10


def opening(design, qid):
    """开一个教学要执行的触发器：接取的、送练习用品的（2000000 + 接取的那个，有的教学才有）、规则文件里另外写的。"""
    start = start_trigger(qid)
    return [t for t in (start, GIFTS + start, rules().get(qid, {}).get("gift")) if t and design.row("trigger", t)]


def restart_trigger(design, tid):
    """客户端点进某个画面时放弃教学的触发器（985xx）→ 紧跟着的那个：重新接同一个教学（步骤从头，不再送东西）。不是这种触发器给 None。"""
    drop, take = design.row("trigger", tid), design.row("trigger", tid + 1)
    if not (drop and take and drop["_aQuestEnabled"] and take["_aQuestEnabled"]) or drop["_aQuestId"] not in guides(design):
        return None
    same = drop["_aQuestId"] == take["_aQuestId"] and (drop["_aQuestAtype"], take["_aQuestAtype"]) == (4, 2)
    return tid + 1 if same else None


def started_by(design, tid):
    """触发器 tid 接取的教学，不是接取教学的给 None。"""
    qid = 9000 + (tid - 95001) // 10
    return qid if tid == start_trigger(qid) and qid in guides(design) else None


def guides(design):
    """所有教学任务（不含剧情里的子任务）。"""
    return frozenset(q for q in IDS if (design.row("quest", q) or {}).get("_type") == TYPE)


def named_by(design, tids):
    """这些触发器推进的教学任务，按出现的顺序。"""
    rows = [design.row("trigger", t) for t in tids]
    known = guides(design)
    return list(dict.fromkeys(r["_aQuestId"] for r in rows if r and r["_aQuestEnabled"] and r["_aQuestId"] in known))


def _done(design, s, need):
    if isinstance(need, dict):
        if "ship_up" in need:
            return SHIP.upgradable(design, s) == need["ship_up"]
        if "level" in need:
            return int(s.get("player_lv") or 1) >= need["level"]
        return int((s.get("airship") or {}).get("rank") or 0) >= need["ship"]
    qid, step = need if isinstance(need, list) else (need, 0)
    q = Q.get(s, qid)
    return bool(q) and (q["status"] == Q.COMPLETED or bool(step) and int(q.get("completed_step") or 0) >= step)


def due(design, s, opened, seen=(), only=("open", "mark", "finish"), skip=False):
    """现在该做的一件事：("open" / "mark" / "finish", 教学)，没有给 None。opened：这次请求里开过的，不再开。
    seen：这次请求里发生的事 [("trigger", 触发器)、("event", 名字)]。
    only：只找这几种。skip：玩家设了跳过教学，客户端自己开的（client）也替它开，战斗里的直接算做完。"""
    busy = any(rule.get("queue") and running(s, qid) for qid, rule in rules().items())
    for qid, rule in rules().items():
        if not design.row("quest", qid):
            continue
        q, over = Q.get(s, qid), "until" in rule and _done(design, s, rule["until"])
        if not q:
            fits = (skip or not rule.get("client")) and all(_done(design, s, need) for need in rule["after"] + rule.get("while", [])) and not (busy and rule.get("queue"))
            what = "mark" if over or rule.get("again") or skip and "battle" in rule else "open" if fits and "battle" not in rule else None
            if what in only and qid not in opened:
                return what, qid
        elif q["status"] == Q.PENDING and "finish" in only:
            if over or not all(_done(design, s, need) for need in rule.get("while", [])):
                return "finish", qid
            for what, value in rule.get("finish", {}).items():
                if what in ("quest", "step") and _done(design, s, value) or what == "taken" and Q.get(s, value) or (what, value) in seen:
                    return "finish", qid
    return None


def running(s, qid):
    return (Q.get(s, qid) or {}).get("status") == Q.PENDING


def lessons(design, s, trigger):
    """触发器 trigger 开的剧情战里还没练完的 [(教学, 要用的招式, 指引指着菜单第几行, 该谁来用，0 是谁都行)]，按先后。"""
    return [(qid, rule["use"], rule.get("row", 1), rule.get("role", 0)) for qid, rule in rules().items()
            if rule.get("battle") == trigger and design.row("quest", qid) and _untaught(design, s, qid, rule)]


def _untaught(design, s, qid, rule):
    q = Q.get(s, qid) or {}
    return q.get("status") != Q.COMPLETED or bool(rule.get("again")) and not q.get("taught") and not _done(design, s, rule["until"])


def interrupted(s):
    """重新接上（again）却没练完、战斗已经结束的教学。"""
    return [qid for qid, rule in rules().items() if rule.get("again") and running(s, qid)]
