"""任务（PlayerQuest）的状态机：接取、步骤开始 / 完成、整个任务完成、放弃、重置。纯函数，改的是存档字典 s（键 quests）；
不行就抛 Refused，s 不动。这里只改状态、告诉调用方要推什么、要执行哪个触发器；推送和执行触发器动作是模块的事（5a-2、5b）。

存档键 quests（沿用旧实现，save.Store 靠它判断空档）：{任务号字符串: {"id", "status", "completed_step", "pending_step", "pending_step_data"}}，
  就是客户端 Quest 类的 JSON（同步 512 原样发）。pending_step_data = {"killed_mobs": {怪: 数}, "won_battles": {战斗: true}}（QuestPendingStepData）。
状态（QuestStatus）：0 无、1 不可接、2 可接、3 进行中、4 已完成、5 失败；存档里只有 3、4（不在存档里的由 trigger.quest_status 算）。

规则（客户端 PlayerQuest 的各推送处理 + 表的统计，依据见本地 docs/mobile/07-进度与实施手册.md 5a-1 完成记录）：
  - 接取：存档里没有、算出来是「可接」（接取条件 _triggerOnQualify 满足、不在期限外）。接了 = 进行中、第 1 步开始。
    触发器动作接取（Atype 2）不查接取条件（表里就是这么用的），已有的不重接。
  - 开始第 n 步：当前步骤 = n。这一步有检查触发器（_stepTriggersOnCheck[n-1]）就等它的条件满足；**没有就当场完成**（completed = n、
    没有当前步骤）。依据：开始一个没有检查触发器的步骤后，表里等它的触发器全是「完成到第 n 步、没有当前步骤」（Ctype 3，640 处），
    没有一处等「当前步骤是 n」（Ctype 2）；最后一步同样（403 处，等的都是 Ctype 3）。有检查触发器的步骤才有人等 Ctype 2。
  - 检查触发器没写条件的，等服务器自己判断的事（打赢剧情战、点光点，story_link），不在 due_steps 里。
  - 检查触发器满足了（due_steps 找出来）：这一步完成，再执行这个触发器的动作（多是开始下一步、完成任务）。
  - 完成任务：客户端「報告」（Complete 258）要求进行中且所有步骤完成（没有当前步骤、completed ≥ 步数）；
    触发器动作完成（Atype 1）不查步骤。都会把 completed 设成步数，返回奖励触发器（_triggerOnReward）给调用方执行。
  - 放弃（Abort 259 / Atype 4）：只有进行中的能放弃，从存档里删掉（客户端同样删）。重置（每日任务跨日）也是删掉。
推送（返回的 events，元组第一项是下行命令号）：(513 Start, 任务)、(514 Complete, 任务)、(516 Abort, 任务)、(517 Reset, 任务)、
  (528 StartStep, 任务, 步)、(530 CompleteStep, 任务, 步)。客户端收到 513 自己把当前步骤设成 1，所以接取不另推 528。
"""
from datetime import datetime, timedelta, timezone

from . import trigger as TR

NONE, UNSTARTABLE, STARTABLE, PENDING, COMPLETED, FAILED = TR.NONE, TR.UNSTARTABLE, TR.STARTABLE, TR.PENDING, TR.COMPLETED, TR.FAILED
START, COMPLETE, ABORT, RESET, START_STEP, COMPLETE_STEP = 513, 514, 516, 517, 528, 530
START_ERROR, COMPLETE_ERROR, ABORT_ERROR = 16, 17, 18
DATE = 544
SAVE_KEYS = ("quests",)
MAIN, SIDE, DAILY = BOARD = 1, 2, 16           # QuestType：任务面板上列的主线、支线、每日
DAY = 24 * 60                                  # quest._dateCycle 的单位是分钟
# アフターストーリー / 未来（活动书）的 8 个任务：表里的期限早就过了，改成一直开着，主线最终话完成后才开（2026-10-18 用户定）
EXTRA, EXTRA_START, EXTRA_END, EXTRA_AFTER = range(48081, 48089), "202610180600", "205010180600", 932
EVENT_STEPS = {(657, 4)}                     # 表里没有检查触发器、剧情里却有战斗的步骤：等这场战斗打赢

MARKERS = (42999,)                           # 没有名字、没有触发器会完成的标记，原版由服务器在活动期打上：42999 开大乱闘各章


class Refused(Exception):
    """errno 是客户端的 QuestRpcErrno。"""
    def __init__(self, errno):
        super().__init__(errno)
        self.errno = errno


def _stamp(text, tz):
    return datetime.strptime(text, "%Y%m%d%H%M").replace(tzinfo=timezone(timedelta(hours=tz))).timestamp()


def date_overrides(design, quests):
    """和表里不一样的期限：[(任务, 开始, 结束)]。"""
    if (quests.get(str(EXTRA_AFTER)) or {}).get("status") != COMPLETED:
        return []
    return [(q, EXTRA_START, EXTRA_END) for q in EXTRA if design.row("quest", q)]


def closed(design, s, qid, now):
    """任务有期限且现在不在期限内（和客户端 QuestUtil.GetStatusWithoutTriggerCheck 一样）。"""
    row = design.row("quest", qid)
    if not row or not row["_expirable"]:
        return False
    start, end = row["_dateStart"], row["_dateEnd"]
    if int(qid) in EXTRA:
        start, end = next(((a, b) for q, a, b in date_overrides(design, s.get("quests") or {}) if q == int(qid)), (start, end))
    return not _stamp(start, row["_dateTimeZone"]) <= now <= _stamp(end, row["_dateTimeZone"])


def get(s, qid):
    return (s.get("quests") or {}).get(str(qid))


def marked(book):
    """{任务号: Quest} 补上还没打的标记。"""
    return {**{str(q): {"id": q, "status": COMPLETED, "completed_step": 1, "pending_step": 0, "pending_step_data": {}} for q in MARKERS}, **book}


def _book(s):
    book = dict(s.get("quests") or {})
    s["quests"] = book
    return book


def _put(s, qid, **fields):
    book = _book(s)
    q = dict(book.get(str(qid)) or {"id": int(qid), "status": PENDING, "completed_step": 0, "pending_step": 0, "pending_step_data": {}})
    q.update(fields)
    book[str(qid)] = q
    return q


def step_count(design, qid):
    return int(design.row("quest", qid)["_stepCount"])


def check_trigger(design, qid, n):
    """第 n 步的检查触发器，没有给 0。"""
    checks = design.row("quest", qid)["_stepTriggersOnCheck"]
    return int(checks[n - 1]) if 1 <= n <= len(checks) else 0


def all_steps_done(design, q):
    return q["status"] == COMPLETED or (q["status"] == PENDING and not q.get("pending_step") and
                                        q.get("completed_step", 0) >= step_count(design, q["id"]))


def _begin(design, s, qid):
    _put(s, qid, status=PENDING, completed_step=0, pending_step=1, pending_step_data={})
    return [(START, int(qid))] + _settle(design, s, qid, 1)


def _settle(design, s, qid, n):
    """第 n 步刚开始：没有检查触发器就当场完成。"""
    return [] if check_trigger(design, qid, n) or (qid, n) in EVENT_STEPS else complete_step(s, qid, n)


def start(design, s, qid, view):
    """客户端接取（Start 257）。view 给 trigger.quest_status 用（接取条件、期限）。"""
    if not design.row("quest", qid) or TR.quest_status(design, view, qid) != STARTABLE:
        raise Refused(START_ERROR)
    return _begin(design, s, qid)


def start_by_trigger(design, s, qid):
    """触发器动作接取（Atype 2）：不查接取条件；已经在存档里的不动。"""
    if not design.row("quest", qid) or get(s, qid):
        return []
    return _begin(design, s, qid)


def start_step(design, s, qid, n):
    """开始第 n 步（Atype 3）。已完成的任务不动（旧实现实机遇到过剧情结尾的触发器晚到）；还没接的先接上；
    每日任务除外：剧情播到一半换了日，刚清掉的任务不能从中间接回来。"""
    row = design.row("quest", qid)
    if not row or not 1 <= n <= step_count(design, qid):
        return []
    q = get(s, qid)
    if q and q["status"] != PENDING or not q and n > 1 and row["_type"] == DAILY:
        return []
    events = [] if q else [(START, int(qid))]
    _put(s, qid, status=PENDING, pending_step=n, pending_step_data={})
    return events + [(START_STEP, int(qid), n)] + _settle(design, s, qid, n)


def complete_step(s, qid, n):
    _put(s, qid, completed_step=n, pending_step=0, pending_step_data={})
    return [(COMPLETE_STEP, int(qid), n)]


def count_kills(s, qid, mobs):
    """当前步骤的击杀数加上 {怪: 只数}，返回新的 pending_step_data（529 UpdateStep 的内容）。"""
    data = dict(get(s, qid).get("pending_step_data") or {})
    killed = dict(data.get("killed_mobs") or {})
    for mob, count in mobs.items():
        killed[str(mob)] = int(killed.get(str(mob)) or 0) + count
    data["killed_mobs"] = killed
    _put(s, qid, pending_step_data=data)
    return data


def due_steps(design, s, view):
    """当前步骤的检查触发器已经满足的任务：[(任务, 步, 检查触发器)]。调用方对每一项 complete_step，再执行触发器的动作。
    没有检查触发器的步骤一开始就会完成（_settle），还停在上面的是旧实现存下的，也算（检查触发器给 0）。"""
    out = []
    for key, q in sorted((s.get("quests") or {}).items(), key=lambda kv: int(kv[0])):
        n = q.get("pending_step") or 0
        if q.get("status") != PENDING or not n or not design.row("quest", int(key)):
            continue
        tid = check_trigger(design, int(key), n)
        if (TR.has_conditions(design, tid) and TR.check(design, tid, view)) if tid else (int(key), n) not in EVENT_STEPS:
            out.append((int(key), n, tid))
    return out


def _finish(design, s, qid):
    sc = step_count(design, qid)
    q = get(s, qid)
    events = [] if q else [(START, int(qid))]                        # 客户端只对有的任务处理 514 / 530，没接过的先让它建出来
    if not (q and q.get("completed_step", 0) >= sc and not q.get("pending_step")):
        events.append((COMPLETE_STEP, int(qid), sc))
    _put(s, qid, status=COMPLETED, completed_step=sc, pending_step=0, pending_step_data={})
    return events + [(COMPLETE, int(qid))], int(design.row("quest", qid)["_triggerOnReward"])


def report(design, s, qid):
    """客户端報告（Complete 258）：进行中且所有步骤完成。返回 (events, 奖励触发器)。"""
    q = get(s, qid)
    if not design.row("quest", qid) or not q or q["status"] != PENDING or not all_steps_done(design, q):
        raise Refused(COMPLETE_ERROR)
    return _finish(design, s, qid)


def complete_by_trigger(design, s, qid):
    """触发器动作完成（Atype 1）：不查步骤；已完成的不动（返回 [], 0）。"""
    q = get(s, qid)
    if not design.row("quest", qid) or (q and q["status"] == COMPLETED):
        return [], 0
    return _finish(design, s, qid)


def abort(s, qid):
    """放弃（Abort 259）：只有进行中的能放弃。"""
    q = get(s, qid)
    if not q or q["status"] != PENDING:
        raise Refused(ABORT_ERROR)
    del _book(s)[str(qid)]
    return [(ABORT, int(qid))]


def abort_by_trigger(s, qid):
    """触发器动作放弃（Atype 4）：不是进行中的不动。"""
    try:
        return abort(s, qid)
    except Refused:
        return []


def reset(s, qid):
    """重置（每日任务跨日）：删掉，客户端重新按接取条件算。"""
    if not get(s, qid):
        return []
    del _book(s)[str(qid)]
    return [(RESET, int(qid))]


def new_day(design, s):
    """换日（06:00）：周期是一天的任务（每日）从头来过，做到一半的也算。周期 30 天的是无限之塔的层，由塔管。"""
    out = []
    for key in list(s.get("quests") or {}):
        row = design.row("quest", int(key))
        if row and row["_dateCycle"] == DAY and row["_type"] == DAILY:
            out += reset(s, int(key))
    return out


def sync_data(s):
    """同步 512 的内容：{"quests": {任务号: Quest}}。"""
    return {"quests": {k: dict(v) for k, v in (s.get("quests") or {}).items()}}
