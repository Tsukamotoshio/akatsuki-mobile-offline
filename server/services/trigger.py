"""触发器的规则：条件满足没有、这个触发器有哪些要服务器做的动作。纯数据，不改存档；执行动作是触发器模块的事。

trigger 表一行 = 若干条件组（列名 _c<组>…）+ 若干动作组（_a<组>…），每组有一个开关列。
条件照客户端自己的判断写（客户端用它决定按钮显不显示、任务能不能接，服务器的结果要和它一致；
依据见本地 docs/mobile/07-进度与实施手册.md 第 5 节、附录 A.12）：
  - 客户端发来条件不满足的触发器时回 0，它自己会接着发 _triggerFailTriggerId（19 行都指向 3001，一条提示）。
  - 一行里所有启用的条件都满足才算满足；没有条件的行恒满足；表里没有的触发器不满足。
  - 比较符（…Cmp 列）：1 ≥、2 <、3 =、4 ≠。
  - Quest：_cQuestCtype 1 看状态（要求「不可接 / 可接」时用 quest_status 算出来的状态，要求别的状态时任务得在存档里）；
    2 = 进行中且当前步骤是 Step；3 = 进行中、没有当前步骤、已完成到第 Step 步；4 = 已完成，或进行中且完成过第 Step 步。
  - QuestMob：任务有当前步骤，且这一步里每种怪的击杀数都够。
  - Trigger：最多三个别的触发器的条件结果，按 _cTriggerCtype 组合：1 全满足、2 全不满足、3 有一个满足；
    4（有一个不满足）在客户端里因为写法问题永远是假，表里也没有行用它，这里同样给假。
  - LevelLv / LevelXp：没有这种等级算不满足。Item：背包类型 0 = 所有背包合计。Platform：玩家平台是 0 时恒满足。
  - FunctionActive：就是列里写的真假。
任务状态（QuestStatus）：0 无、1 不可接、2 可接、3 进行中、4 已完成、5 失败。quest_status 的算法：存档里有就用存档的；
  表里没有这个任务是 0；任务有期限且现在不在期限内是 1；接取条件（任务行的 _triggerOnQualify）不满足是 1；否则 2。

动作分两半（旧实现实机考证过）：表现类（CLIENT_ACTIONS：剧情、面板、提示、轮播、打开商店 / 网页 / 市场）客户端收到
触发器应答后自己读表做；状态类由服务器做，server_actions 按固定顺序给出：
  ("currency", 类型, 增减)  ("energy", 增减)  ("item", 物品, 增减)  ("level_xp", 等级类型, 经验)  ("giftbox", 礼物盒)
  ("role", 角色, 数量, 类型)  ("quest", 动作类型, 任务, 步骤)  ("battle", 敌人组, 场景)
  增减是负数的就是花费。一行里几个动作谁先谁后原版读不到，这个顺序是自定的：先扣后给，开战放最后。
  任务动作类型（QuestTriggerAtype）：1 完成、2 接取、3 开始第 Step 步、4 放弃、5 跳过战斗完成（手游新增，只有 3 个教学触发器用）。
  等级类型（LevelType）：1 玩家（分队）、16 游击士、32 角色、48 角色羁绊。

玩家状态经 view 传进来（鸭子类型，触发器模块按存档实现）：
  view.currency(类型) -> 余额          view.energy() -> 主 AP          view.item_count(物品, 背包类型) -> 个数
  view.level(等级类型) -> (等级, 经验)，没有这种等级给 None            view.platform -> 平台号（0 = 不限）
  view.quest(任务) -> {"status", "completed_step", "pending_step", "killed_mobs": {怪: 数}}，存档里没有给 None
                     （killed_mobs 的键是整数；存档是 JSON、键读回来是字符串，view 要转）
  view.quest_closed(任务) -> 任务有期限且现在不在期限内（期限由任务模块按排期定）
"""
import operator

COMPARE = {1: operator.ge, 2: operator.lt, 3: operator.eq, 4: operator.ne}
NONE, UNSTARTABLE, STARTABLE, PENDING, COMPLETED, FAILED = range(6)
CLIENT_ACTIONS = ("Avg", "Panel", "SysMsg", "Carousel", "OpenShop", "OpenUrl", "OpenMarket")


def _compare(cmp, have, need):
    return COMPARE[cmp](have, need)


def _steps(quest):
    """客户端 Quest 的读法：不在进行中时当前步骤是 0；已完成的任务「完成到的步骤」算全部（这里用不到，给 0）。"""
    pending = quest["status"] == PENDING
    return (quest.get("pending_step", 0) if pending else 0), (quest.get("completed_step", 0) if pending else 0)


def quest_status(design, view, qid):
    quest = view.quest(qid)
    if quest:
        return quest["status"]
    row = design.row("quest", qid)
    if not row:
        return NONE
    if view.quest_closed(qid):
        return UNSTARTABLE
    qualify = row["_triggerOnQualify"]
    return UNSTARTABLE if qualify and not check(design, qualify, view) else STARTABLE


def _quest(design, row, view):
    qid, want, step = row["_cQuestId"], row["_cQuestStatus"], row["_cQuestStep"]
    quest, ctype = view.quest(qid), row["_cQuestCtype"]
    if ctype == 1:
        if want in (UNSTARTABLE, STARTABLE):
            return quest_status(design, view, qid) == want
        if quest:
            return quest["status"] == want
        return want == NONE and not design.row("quest", qid)      # 存档里没有：只有表里也没有的任务算「无」
    if not quest:
        return False
    pending, completed = _steps(quest)
    if ctype == 2:
        return pending > 0 and pending == step
    if ctype == 3:
        return quest["status"] == PENDING and pending == 0 and completed == step
    if ctype == 4:
        return quest["status"] == COMPLETED or (quest["status"] == PENDING and step <= completed)
    return False


def _quest_mob(design, row, view):
    mobs = [(row["_cQuestMob%dId" % n], row["_cQuestMob%dCount" % n]) for n in (1, 2, 3) if row["_cQuestMob%dId" % n] > 0]
    quest = view.quest(row["_cQuestMobQuestId"])
    if not mobs:
        return True
    if not quest or _steps(quest)[0] <= 0:
        return False
    killed = quest.get("killed_mobs") or {}
    return all(killed.get(mob, 0) >= count for mob, count in mobs)


def _trigger(design, row, view):
    flags = [check(design, row[k], view) for k in ("_cTrigger1Id", "_cTrigger2Id", "_cTrigger3Id") if row[k] > 0]
    ctype = row["_cTriggerCtype"]
    return {1: all(flags), 2: not any(flags), 3: any(flags)}.get(ctype, False)


def _level(view, ltype, cmp, val, part):
    level = view.level(ltype)
    return level is not None and _compare(cmp, level[part], val)


def _level_lv(design, row, view):
    return all(_level(view, row["_cLevelLv%dType" % n], row["_cLevelLv%dCmp" % n], row["_cLevelLv%dVal" % n], 0)
               for n in (1, 2) if row["_cLevelLv%dType" % n] > 0)


def _item(design, row, view):
    return all(_compare(row["_cItem%dCmp" % n], view.item_count(row["_cItem%dId" % n], row["_cItem%dBackpack" % n]),
                        row["_cItem%dVal" % n])
               for n in (1, 2, 3) if row["_cItem%dId" % n] > 0)


# 组名 → (开关列, 判断函数)
CONDITIONS = {
    "Quest": ("_cQuestEnabled", _quest),
    "QuestMob": ("_cQuestMobEnabled", _quest_mob),
    "Trigger": ("_cTriggerEnabled", _trigger),
    "LevelLv": ("_cLevelLvEnabled", _level_lv),
    "LevelXp": ("_cLevelXpEnabled", lambda design, row, view: _level(
        view, row["_cLevelXpType"], row["_cLevelXpCmp"], row["_cLevelXpVal"], 1)),
    "Item": ("_cItemEnabled", _item),
    "Curr": ("_cCurrEnabled", lambda design, row, view: _compare(
        row["_cCurrCmp"], view.currency(row["_cCurrType"]), row["_cCurrVal"])),
    "Energy": ("_cEnergyEnabled", lambda design, row, view: _compare(row["_cEnergyCmp"], view.energy(), row["_cEnergyVal"])),
    "Platform": ("_cPlatformEnabled", lambda design, row, view: view.platform == 0 or _compare(
        row["_cPlatformCmp"], view.platform, row["_cPlatformType"])),
    "FunctionActive": ("_cFunctionActiveEnabled", lambda design, row, view: bool(row["_cFunctionActive"])),
}


def check(design, tid, view):
    """触发器 tid 的条件现在满足没有。"""
    row = design.row("trigger", tid)
    if not row:
        return False
    return all(fn(design, row, view) for column, fn in CONDITIONS.values() if row.get(column))


def has_conditions(design, tid):
    row = design.row("trigger", tid) or {}
    return any(row.get(column) for column, _ in CONDITIONS.values())


def is_silent(design, tid):
    """触发器 tid 什么都不做（没有这一行，或者一个动作也没开）。"""
    row = design.row("trigger", tid) or {}
    return not any(row.get("_a%sEnabled" % name) for name in CLIENT_ACTIONS) and not server_actions(design, tid)


def _pairs(ids, vals):
    return [(i, v) for i, v in zip(ids, vals) if i > 0 and v]


# 组名 → (开关列, 行 → [动作])；顺序就是执行顺序
SERVER_ACTIONS = {
    "Curr": ("_aCurrEnabled", lambda r: [("currency", r["_aCurrType"], r["_aCurrVal"])] if r["_aCurrVal"] else []),
    "Energy": ("_aEnergyEnabled", lambda r: [("energy", r["_aEnergyVal"])] if r["_aEnergyVal"] else []),
    "Item": ("_aItemEnabled", lambda r: [("item", i, v) for i, v in _pairs(
        (r["_aItem%dId" % n] for n in range(1, 6)), (r["_aItem%dVal" % n] for n in range(1, 6)))]),
    "LevelXp": ("_aLevelXpEnabled", lambda r: [("level_xp", t, v) for t, v in _pairs(r["_aLevelXpTypes"], r["_aLevelXpVals"])]),
    "Giftbox": ("_aGiftboxEnabled", lambda r: [("giftbox", r["_aGiftboxId"])] if r["_aGiftboxId"] > 0 else []),
    "Role": ("_aRoleEnabled", lambda r: [("role", i, a, t) for i, a, t in zip(r["_aRoleID"], r["_aRoleAmount"], r["_aRoleType"])
                                         if i]),
    "Quest": ("_aQuestEnabled", lambda r: [("quest", r["_aQuestAtype"], r["_aQuestId"], r["_aQuestStep"])]),
    "Battle": ("_aBattleEnable", lambda r: [("battle", r["_aBattleMobGroup"], r["_aBattleScene"])]),
}
_COSTS = ("currency", "energy", "item")


def server_actions(design, tid):
    """触发器 tid 要服务器做的动作，按执行顺序。花费（负的货币、体力、物品）排在最前面，调用方先确认够扣再做后面的。"""
    row = design.row("trigger", tid)
    if not row:
        return []
    out = [a for column, parse in SERVER_ACTIONS.values() if row.get(column) for a in parse(row)]
    return sorted(out, key=lambda a: not (a[0] in _COSTS and a[-1] < 0))      # 稳定排序：花费提前，其余顺序不变


def unknown_groups(design):
    """表里启用了、但这里不认识的组（开关列名）。启动时查一次，应该是空的：表是固定的，出现了就是漏做。"""
    known = {c for c, _ in CONDITIONS.values()} | {c for c, _ in SERVER_ACTIONS.values()}
    known |= {"_a%sEnabled" % name for name in CLIENT_ACTIONS}
    return sorted({k for row in design.table("trigger").values() for k, v in row.items()
                   if v and k.endswith(("Enabled", "Enable")) and k not in known})
