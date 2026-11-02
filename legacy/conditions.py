"""任务接取条件（qualify）的通用求值器 —— 主线/支线"连接层"核心。

条件三类（118 条全表统计过）：
  _cQuestId/_cQuestStatus       某任务达到某状态（4=完成）   组开关 _cQuestEnabled
  _cTrigger1/2/3Id              "另一触发器已满足"——递归求值它的条件
                                                              组开关 _cTriggerEnabled
  _cLevelLv1Type/Cmp/Val        等级比较（type1=玩家等级；Cmp1=≥）
                                                              组开关 _cLevelLvEnabled

用法：
  can_start(conn, qid)   —— 现在能不能接这个任务（qualify 条件全满足）
  explain(conn, qid)     —— 不满足时的逐项原因
"""
import design as D
import leveling as LV


def _as_list(v):
    if isinstance(v, (list, tuple)):
        return [x for x in v if x not in (0, None, "", False)]
    return [v] if v not in (0, None, "", False) else []


def _qstatus(conn, qid):
    row = (conn.state.get("quests") or {}).get(str(qid))
    return int(row.get("status", 0)) if row else 0


def _cmp(cmp_id, have, need):
    if cmp_id == 1:
        return have >= need
    if cmp_id == 2:
        return have <= need
    if cmp_id == 3:
        return have == need
    if cmp_id == 4:
        return have > need
    if cmp_id == 5:
        return have < need
    return False


def _lv_have(conn, lv_type):
    if lv_type in (0, 1):
        return LV.level_of(conn)
    return 1          # 其它等级（Bracer 等）暂按 1（未实装）


def eval_trigger_conds(conn, tid, _depth=0, out=None):
    """求值一个触发器的条件部分。out（list）收集失败原因。"""
    t = D.trigger(tid)
    if not t:
        if out is not None:
            out.append("trigger %s 不存在" % tid)
        return False
    ok = True

    # ---- quest 组 ----
    # _cQuestCtype（QuestTriggerCtype）：1=CheckStatus(精确等于)
    #   2=CheckPendingStep 3=CheckCompletedStep 4=CheckEverCompletedStep
    if t.get("_cQuestEnabled"):
        st = int(t.get("_cQuestStatus") or 0)
        ct = int(t.get("_cQuestCtype") or 1)
        step = int(t.get("_cQuestStep") or 0)
        for qid in _as_list(t.get("_cQuestId")):
            have = _qstatus(conn, qid)
            if ct == 1:
                good = (have == st)
            elif ct == 4:
                # "曾到过第 step 步"：已完成(4)恒真；进行中(3)需要步骤记录（mock 暂无）
                good = (have == 4)
            else:
                # 2/3 需要"进行中 + 步骤游标"，mock 未跟踪 → 不满足
                good = False
            if not good:
                ok = False
                if out is not None:
                    out.append("任务 %s 的条件(type%d)不满足（状态 %d，要求 %d%s）"
                               % (qid, ct, have, st,
                                  "" if ct != 4 else " 或曾达第%d步" % step))

    # ---- trigger 组（递归 + 组合语义）----
    # _cTriggerCtype（TriggerCtype）：1=AllPassed 2=AllNonePassed
    #   3=AnyPassed 4=AnyNonePassed
    if t.get("_cTriggerEnabled"):
        if _depth > 8:
            ok = False
            if out is not None:
                out.append("trigger 条件递归过深（疑似环）")
        else:
            ids = []
            for f in ("_cTrigger1Id", "_cTrigger2Id", "_cTrigger3Id"):
                ids += _as_list(t.get(f))
            if ids:
                subs = []
                flags = []
                for tid2 in ids:
                    sub = []
                    flags.append(eval_trigger_conds(conn, tid2, _depth + 1, sub))
                    subs.append(sub)
                ct = int(t.get("_cTriggerCtype") or 1)
                if ct == 1:
                    passed = all(flags)
                elif ct == 2:
                    passed = not any(flags)
                elif ct == 3:
                    passed = any(flags)
                elif ct == 4:
                    passed = not all(flags)
                else:
                    passed = False
                if not passed:
                    ok = False
                    if out is not None:
                        if ct in (3, 4):
                            out.append("触发器组合(type%d)不满足（%d 个子条件均不达标）"
                                       % (ct, len(ids)))
                            for sub in subs:
                                out.extend(sub[:2])
                        else:
                            for sub in subs:
                                out.extend(sub)

    # ---- level 组 ----
    if t.get("_cLevelLvEnabled"):
        lv_type = int(t.get("_cLevelLv1Type") or 0)
        need = int(t.get("_cLevelLv1Val") or 0)
        cmp_id = int(t.get("_cLevelLv1Cmp") or 1)
        have = _lv_have(conn, lv_type)
        if need and not _cmp(cmp_id, have, need):
            ok = False
            if out is not None:
                out.append("等级不足：需要 type%s %s%d（现 %d）"
                           % (lv_type, "≥" if cmp_id == 1 else "cmp%d " % cmp_id,
                              need, have))
    return ok


def can_start(conn, qid):
    """这个任务现在能不能接。"""
    q = D.quest(qid)
    if not q:
        return False
    tq = q.get("_triggerOnQualify") or 0
    if not tq:
        return True
    return eval_trigger_conds(conn, tq)


def explain(conn, qid):
    """逐项原因（满足返回空列表）。"""
    out = []
    q = D.quest(qid)
    if not q:
        return ["quest 表里没有 %s" % qid]
    tq = q.get("_triggerOnQualify") or 0
    if tq:
        eval_trigger_conds(conn, tq, out=out)
    if not out and tq and not D.trigger(tq):
        out.append("qualify trigger %s 缺失" % tq)
    return out


def deps_of(qid):
    """任务的全部前置集合（qualify 条件里，嵌套任意层的任务引用）。

    注意：trigger 条件可以多层嵌套（140201 -> 140291 -> 140295 -> 任务454），
    所以这里要递归收集，否则闭包不完整、"模拟完成"跑不到这些任务。
    """
    q = D.quest(qid) or {}
    tq = q.get("_triggerOnQualify") or 0
    out = set()

    def walk(tid, depth=0, seen=None):
        if not tid or depth > 8:
            return
        if seen is None:
            seen = set()
        if tid in seen:
            return
        seen.add(tid)
        t = D.trigger(tid) or {}
        out.update(_as_list(t.get("_cQuestId")))
        for f in ("_cTrigger1Id", "_cTrigger2Id", "_cTrigger3Id"):
            for t2 in _as_list(t.get(f)):
                walk(t2, depth + 1, seen)

    if tq:
        walk(int(tq))
    return out
