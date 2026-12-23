"""剧情怎么接：点了任务的光点该播哪一段、剧情战打赢了接哪一步。从表里反查；表没写全的十几处在 rules/story.json。纯函数。

表里只有零件：光点（district_event / world_event）只写「哪个任务、第几步」；触发器写「任务在第几步时、播哪段剧情 / 推进到第几步 / 开哪场战斗」；
剧情（avg_link，design/avg_link.py 从剧情包导出）写「播完发哪个触发器、选项接哪段剧情或哪个触发器」。接法：
  - 某一步的候选 = 任务条件正好写着这一步的触发器（Ctype 2 当前步骤是 n；Ctype 3 完成到第 n 步）。其中会被某段剧情发出来的是剧情的后续，
    不是入口；剩下带剧情的就是入口。这样 905 个有光点的步骤里 875 个入口唯一。
  - 客户端播完剧情自己发后续触发器，发之前按当时的任务状态查条件，所以播的时候服务器不动任务。
  - 剧情接下去没有任何触发器能推进这个任务的（多是编号 50xxx 的旁白），服务器播的同时执行这一步的推进触发器；没有剧情的步骤（交货）只执行推进触发器。
推进触发器 = 动作是「开始第 n+1 步」或「完成任务」、条件里写着完成到第 n 步的；没有这样的就用没写任务条件的。
检查触发器（_stepTriggersOnCheck）写了条件的，条件满足步骤就完成（quest.due_steps）；**没有条件的是等服务器自己判断的事**：
  这一步的剧情里有战斗，就是打赢这场战斗（129 场剧情战都这样对得上）；没有战斗，点了光点就完成。
同一步的另一版剧情（同行的角色不同，如 304 起的ティオ版）条件里写的是别的任务，不写这一步；它的后续触发器写着推进哪个任务的哪一步，照这个归位，
条件满足时优先于普通版。
子任务：一步里要跑几个地方时，每个地方是一个教学类（_type 32）的小任务，有自己的光点，剧情或后续触发器的条件写着父任务的这一步。
父任务到了这一步就接上它们，离开这一步还没做的就放弃（表里各有一个没有剧情会发的接取、放弃触发器）；父任务这一步没有自己的光点的，全做完就接着往下走。
剧情战从「完成到第 n 步」的剧情引出来的，打赢后接第 n+1 步（它有没有条件的检查触发器就连它一起完成），没有就执行推进触发器。
"""
import json
import os

from . import quest as Q
from . import trigger as TR

RULES_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "rules", "story.json")

TR_STATUS, ON_STEP, STEP_DONE = 1, 2, 3    # QuestTriggerCtype：任务状态 / 当前步骤是 n / 完成到第 n 步、没有当前步骤
FINISH, ACCEPT, STEP = 1, 2, 3             # QuestTriggerAtype
TUTORIAL = 32                              # QuestType
ENTER_CITY = 2                             # world_event._actionTime：1 到了就播剧情，不进城；2 进城


def _flat(plays):
    """[[触发器 或 [几选一]]] → [触发器]"""
    return [t for play in plays for item in play for t in (item if isinstance(item, list) else [item])]


class Links:
    """从表里建的索引，建一次。"""
    def __init__(self, design, rules=None):
        self.design = design
        if rules is None:
            with open(RULES_PATH, encoding="utf-8") as f:
                rules = json.load(f)
        self.after = {int(t): then for t, then in rules["after"].items()}
        self.placed = {tuple(map(int, step.split(","))): play for step, play in rules["scenes"].items()}
        self.avgs = design.table("avg_link")
        self.fired = {t for r in self.avgs.values() for t in (r["_trigger"], *r["_optionTriggers"]) if t} | set(_flat(self.after.values()))
        self.by_step, self.by_target = {}, {}
        for tid, row in design.table("trigger").items():
            if row["_cQuestEnabled"] and row["_cQuestCtype"] in (ON_STEP, STEP_DONE):
                self.by_step.setdefault((row["_cQuestId"], row["_cQuestCtype"], row["_cQuestStep"]), []).append(int(tid))
            if row["_aQuestEnabled"]:
                self.by_target.setdefault(row["_aQuestId"], []).append(int(tid))
        for step, play in self.placed.items():
            self.by_step[step] = list(dict.fromkeys(_flat([play]) + self.by_step.get(step, [])))
        self.children = {}                 # (父任务, 步) → 子任务
        hidden = {row["_aQuestId"] for tid, row in design.table("trigger").items() if int(tid) not in self.fired
                  and row["_aQuestEnabled"] and row["_aQuestAtype"] == ACCEPT and row["_cQuestEnabled"]
                  and row["_cQuestId"] == row["_aQuestId"] and row["_cQuestStatus"] == TR.STARTABLE
                  and (design.row("quest", row["_aQuestId"]) or {}).get("_type") == TUTORIAL}
        variants = {}
        for tid, row in design.table("trigger").items():
            tid = int(tid)
            own = (row["_cQuestId"], row["_cQuestCtype"], row["_cQuestStep"]) if row["_cQuestEnabled"] else None
            for t in {tid} | (self.follow(tid) if tid not in self.fired else set()):
                r = design.row("trigger", t)
                if not r or not r["_aQuestEnabled"] or r["_aQuestAtype"] not in (FINISH, STEP):
                    continue
                if own and own[1] == STEP_DONE and r["_aQuestId"] in hidden and own[0] not in hidden:
                    self.children.setdefault((own[0], own[2]), set()).add(r["_aQuestId"])
                step = (r["_cQuestId"], r["_cQuestCtype"], r["_cQuestStep"])
                if r["_aQuestId"] in hidden and r["_aQuestAtype"] == STEP:         # 子任务的后续触发器条件写的可能是父任务
                    step = (r["_aQuestId"], STEP_DONE, r["_aQuestStep"] - 1)
                elif not r["_cQuestEnabled"]:
                    continue
                if t != tid and step[0] == r["_aQuestId"] and step[1] in (ON_STEP, STEP_DONE) and step != own:
                    variants.setdefault(step, []).append(tid)
        for step, tids in variants.items():
            own = self.by_step.get(step, [])
            special = [t for t in sorted(set(tids)) if TR.has_conditions(self.design, t)]
            self.by_step[step] = special + own + [t for t in sorted(set(tids)) if t not in special]
        self.spots = {(r["_quest_id"], r["_step_npc_enabled"]) for r in design.table("district_event").values()}
        self.spots |= {(r["_questID"], r["_stepNpcEnabled"]) for r in design.table("world_event").values() if r["_actionTime"] != ENTER_CITY}  # 进城的光点，人已经在城里就点不到
        self.battles = {}                  # 战斗触发器 → {(任务, Ctype, 步)}
        for step, tids in self.by_step.items():
            for tid in tids:
                for reached in {tid} | self.follow(tid):
                    if (design.row("trigger", reached) or {}).get("_aBattleEnable"):
                        self.battles.setdefault(reached, set()).add(step)

    def follow(self, tid):
        """触发器 tid 的剧情一路接下去，客户端可能发的所有触发器。"""
        out, seen, todo = set(), set(), [tid]
        while todo:
            tid = todo.pop()
            row = self.design.row("trigger", tid)
            new = set(_flat([self.after.get(tid, ())])) - out
            out |= new
            todo += new
            avgs = [row["_aAvgId"]] if row and row["_aAvgEnabled"] else []
            while avgs:
                avg = avgs.pop()
                link = self.avgs.get(avg)
                if not link or avg in seen:
                    continue
                seen.add(avg)
                avgs += [a for a in link["_optionAvgs"] if a]
                new = {t for t in (link["_trigger"], *link["_optionTriggers"]) if t} - out
                out |= new
                todo += new
        return out

    def is_scene(self, tid):
        row = self.design.row("trigger", tid)
        return bool(row["_aAvgEnabled"] or row["_aBattleEnable"])


def links(design):
    cached = getattr(design, "story_links", None)
    if cached is None:
        cached = design.story_links = Links(design)
    return cached


def waits_for_event(design, qid, n):
    """第 n 步有检查触发器但没写条件：等打赢战斗，或者点光点。"""
    tid = Q.check_trigger(design, qid, n)
    return (qid, n) in Q.EVENT_STEPS or bool(design.row("trigger", tid)) and not TR.has_conditions(design, tid)


def _choose(design, play, view):
    """一串 [触发器 或 [几选一]] 里现在该执行的。"""
    out = []
    for item in play:
        out += [t for t in (item if isinstance(item, list) else [item]) if TR.check(design, t, view)][:1]
    return out


def after(design, tid, view):
    """触发器 tid 做完（战斗的是打赢）以后服务器接着执行的。"""
    return _choose(design, links(design).after.get(tid, ()), view)


def scenes(design, qid, ctype, n, view):
    """这一步的入口剧情，条件现在满足的。"""
    index = links(design)
    if (qid, ctype, n) in index.placed:
        return _choose(design, index.placed[(qid, ctype, n)], view)
    return [t for t in index.by_step.get((qid, ctype, n), ()) if t not in index.fired and index.is_scene(t) and TR.check(design, t, view)]


def advance(design, qid, n):
    """完成到第 n 步以后的推进触发器，没有给 0。"""
    loose = 0
    for tid in links(design).by_target.get(qid, ()):
        row = design.row("trigger", tid)
        if not (row["_aQuestAtype"] == FINISH or (row["_aQuestAtype"] == STEP and row["_aQuestStep"] == n + 1)):
            continue
        if row["_cQuestEnabled"]:
            if (row["_cQuestId"], row["_cQuestCtype"], row["_cQuestStep"]) == (qid, STEP_DONE, n):
                return tid
        elif row["_aQuestAtype"] == STEP and not loose:
            loose = tid
    return loose


def _moves(design, tid, qid, n):
    """tid 的剧情接下去能不能推进任务 qid（现在完成到第 n 步）：推进它，或者开一场剧情战。"""
    for t in {tid} | links(design).follow(tid):
        row = design.row("trigger", t) or {}
        if row.get("_aBattleEnable"):
            return True
        if not row.get("_aQuestEnabled") or row["_aQuestId"] != qid:
            continue
        forward = row["_aQuestAtype"] == FINISH or (row["_aQuestAtype"] == STEP and row["_aQuestStep"] > n)
        if forward and (not row["_cQuestEnabled"] or row["_cQuestId"] != qid or row["_cQuestStep"] == n):
            return True
    return False


def _has_battle(design, tid):
    return any((design.row("trigger", t) or {}).get("_aBattleEnable") for t in {tid} | links(design).follow(tid))


def _blocked(design, qid, n):
    """完成到第 n 步以后有能推进任务的剧情。现在一段都放不了时，是条件还没满足（例：156 的六家店没查完），不能跳过剧情直接推进。"""
    index = links(design)
    return any(t not in index.fired and index.is_scene(t) and _moves(design, t, qid, n) for t in index.by_step.get((qid, STEP_DONE, n), ()))


def on_click(design, s, qid, view):
    """点了任务 qid 的光点：要依次做的事，没有可做的给空表：
    ("step", n) 完成第 n 步并执行它的检查触发器、("fire", 触发器)、("go on", 任务) 到时候再问一次 on_click（刚完成的步骤没有东西可播，
    同一个光点接着就是下一段）。"""
    q = Q.get(s, qid)
    if not q:                                                          # 还没接的任务的光点（第 0 步，只有考试）：剧情里接取
        return [("fire", t) for t in scenes(design, qid, TR_STATUS, 0, view)] if (qid, TR_STATUS, 0) in links(design).placed else []
    if q["status"] != Q.PENDING:
        return []
    n = q.get("pending_step") or 0
    if n:
        found = scenes(design, qid, ON_STEP, n, view)
        if not waits_for_event(design, qid, n):
            return [("fire", found[0])] if found else []
        fight = [t for t in found if _has_battle(design, t)]
        if fight:
            return [("fire", fight[0])]
        check = Q.check_trigger(design, qid, n)
        if TR.is_silent(design, check):
            return [("step", n)] + ([("fire", found[0])] if found else [("go on", qid)])
        return [("step", n)] + ([("fire", found[0])] if found and not design.row("trigger", check)["_aAvgEnabled"] else [])
    n = q.get("completed_step") or 0
    found = scenes(design, qid, STEP_DONE, n, view)
    moving = [t for t in found if _moves(design, t, qid, n)]
    if (qid, STEP_DONE, n) in links(design).placed:
        tid = 0 if moving else advance(design, qid, n)
        return [("fire", t) for t in found + ([tid] if tid else [])]
    if moving:
        return [("fire", moving[0])]
    if _blocked(design, qid, n):
        return []
    tid = advance(design, qid, n)
    return [("fire", t) for t in found[:1] + ([tid] if tid else [])]


def _finish_step(design, qid, n):
    return [("step", n)] + ([("go on", qid)] if TR.is_silent(design, Q.check_trigger(design, qid, n)) else [])


def on_win(design, s, tid, view):
    """打赢了触发器 tid 开的剧情战：和 on_click 一样的事情表，任务在前。[(任务, 事情…)]，事情多一种 ("start", n) 开始第 n 步。"""
    then = after(design, tid, view)
    if then:
        return [(0, ("fire", t)) for t in then]
    out = []
    for qid, ctype, n in sorted(links(design).battles.get(tid, ())):
        q = Q.get(s, qid)
        if not q or q["status"] != Q.PENDING:
            continue
        pending, done = q.get("pending_step") or 0, q.get("completed_step") or 0
        if ctype == ON_STEP and pending == n and waits_for_event(design, qid, n):
            out += [(qid, op) for op in _finish_step(design, qid, n)]
        elif ctype == STEP_DONE and not pending and done == n:
            if waits_for_event(design, qid, n + 1):
                out += [(qid, op) for op in [("start", n + 1)] + _finish_step(design, qid, n + 1)]
            elif advance(design, qid, n):
                out.append((qid, ("fire", advance(design, qid, n))))
    return out


def _at(s, qid, n):
    q = Q.get(s, qid)
    return bool(q) and q["status"] == Q.PENDING and not q.get("pending_step") and q.get("completed_step") == n


def child_changes(design, s, view):
    """任务变了以后子任务要做的事：[("accept" | "drop", 子任务)]，和 ("go on", 父任务)（子任务都做完了，父任务这一步没有光点可点的，接着推进）。"""
    index, wanted, out = links(design), set(), []
    for (qid, n), kids in index.children.items():
        if not _at(s, qid, n):
            continue
        wanted |= kids
        out += [("accept", k) for k in sorted(kids) if not Q.get(s, k)]
        if (qid, n) not in index.spots and all(Q.get(s, k) and Q.all_steps_done(design, Q.get(s, k)) for k in kids):
            out.append(("go on", qid))
    known = {k for kids in index.children.values() for k in kids}
    out += [("drop", k) for k in sorted(known - wanted) if (Q.get(s, k) or {}).get("status") == Q.PENDING]
    return out
