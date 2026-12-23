"""新手教学：什么时候开、什么时候由服务器完成（rules/tutorials.json），以及客户端右下角的「Skip」。

教学是 _type 32 的任务。客户端按任务状态显示指引（进行中、没有当前步骤、完成到第 n 步），多数步骤由客户端自己发触发器推进。
接取触发器是 95<任务后两位>1：条件只有「还没接」，9014、9016、9051 的还送教学要用的东西，所以由服务器执行它来开，不直接接任务。
Skip：客户端把这一组教学剩下的步骤、完成触发器一起发来（TutorialSkipTriggers 257），全部完成了按钮才消失。
"""
import functools
import json
import os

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


def _done(s, need):
    qid, step = need if isinstance(need, list) else (need, 0)
    q = Q.get(s, qid)
    return bool(q) and (q["status"] == Q.COMPLETED or bool(step) and int(q.get("completed_step") or 0) >= step)


def due(design, s, opened, seen=(), only=("open", "mark", "finish"), skip=False):
    """现在该做的一件事：("open" / "mark" / "finish", 教学)，没有给 None。opened：这次请求里开过的，不再开。
    seen：这次请求里发生的事 [("trigger", 触发器)、("event", 名字)]。
    only：只找这几种。skip：玩家设了跳过教学，客户端自己开的（client）也替它开。"""
    for qid, rule in rules().items():
        if not design.row("quest", qid):
            continue
        q = Q.get(s, qid)
        if not q:
            if qid not in opened and (skip or not rule.get("client")) and all(_done(s, need) for need in rule["after"]):
                what = "mark" if rule.get("mark") else "open"
                if what in only:
                    return what, qid
        elif q["status"] == Q.PENDING:
            for what, value in rule.get("finish", {}).items():
                if what == "quest" and _done(s, value) or what == "taken" and Q.get(s, value) or (what, value) in seen:
                    return "finish", qid
    return None
