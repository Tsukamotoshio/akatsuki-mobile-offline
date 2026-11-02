"""终版 design 表读取 + 触发器"服务器侧动作"执行器。

design_data.json 由 build_design_json.py 从 webroot/design 里导出（终版表）。

**触发器机制（已实机考证）**：一个触发器行的动作分两半：
  * 表现类（AVG / 面板 / 进副本 / 轮播 …）——**客户端**在收到 Trigger 事件
    （[1, tid]）后自己读 design 行执行（AvgPlayerCtrl / PanelManager /
    DungeonGlobalComponent 等）。证据：50012 一推客户端就自己 EnterGame。
  * 状态类（任务状态 / 角色授予 / 经验 / 礼物盒 / 道具 / 货币 / 体力）——
    **服务器**执行（原服务器收到客户端 SendTriggerCmd(256,[tid]) 后做这些）。
本模块实现"状态类"部分；表现类交给 push_trigger 让客户端做。
"""

import json
import os

import server_config as SC

_HERE = os.path.dirname(os.path.abspath(__file__))
_DATA = None


def _load():
    global _DATA
    if _DATA is None:
        with open(os.path.join(_HERE, "design_data.json"), encoding="utf-8") as f:
            _DATA = json.load(f)
    return _DATA


def table(name):
    return _load().get(name, {})


def quest(qid):
    return table("quest").get(str(qid))


def trigger(tid):
    return table("trigger").get(str(tid))


_FULL_TEXT = None


def text(tid):
    v = table("text_subset").get(str(tid))
    if v:
        return v
    # 回退到全量文本表（build_text_full.py 生成，调试用）
    global _FULL_TEXT
    if _FULL_TEXT is None:
        path = os.path.join(_HERE, "text_full.json")
        try:
            with open(path, encoding="utf-8") as f:
                _FULL_TEXT = json.load(f)
        except Exception:
            _FULL_TEXT = {}
    return _FULL_TEXT.get(str(tid))


def section(sid):
    return table("dgn_section_info").get(str(sid))


def instance(iid):
    return table("dgn_instance_info").get(str(iid))


def district_event(eid):
    return table("district_event").get(str(eid))


def world_event(eid):
    """故事点（world_event 表，2026-10-13 晚抽取，字段已规范化为 district 同款）。

    一部分任务的交互点只存在于世界表（如 20513「クロスベル警察学校の依頼(1)」
    的交付点 20527 = ホアン/警察学校[6004]）——客户端点击会送 32[evid]，
    on_district_marker 里用它做回退查询，否则"没反应"（用户实机）。
    """
    return table("world_event").get(str(eid))


def step_desc(qid, step):
    """任务第 step 步的文案（_stepDescsOnPending[step-1]）。"""
    q = quest(qid)
    if not q:
        return None
    ids = q.get("_stepDescsOnPending") or []
    if 1 <= step <= len(ids) and ids[step - 1]:
        return text(ids[step - 1])
    return None


def quest_name(qid):
    q = quest(qid)
    return text(q["_name"]) if q and q.get("_name") else None


# ---------------------------------------------------------------------------
# 服务器侧动作执行
# ---------------------------------------------------------------------------

def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def _push(conn, module_cmd, *args):
    import rpc_ids as R
    conn.push(module_cmd, uint32=[[args[0]], list(args[1:])], strings=[[]])


def _grant_giftbox_now(conn, tid, gid):
    """礼盒动作：**立刻发放**（2026-10-11 修"领取后回路/推荐状未入背包"）。

    历史 bug：这里只把 gid 塞进 conn.state["pending_giftboxes"]，全代码库
    没有任何消费者 → 从 1000101 到 1041013 共 31 个任务/训练礼盒全部没到账
    （用户实机证据：存档 pending_giftboxes 31 条，items 里没有 1014 推荐状 /
    308001 石英）。现在解析（giftbox 表）→ grant_result 入账 + 推送。
    幂等：granted_giftbox_triggers 记 "tid:gid"——客户端链播/重复点火同一
    触发器时不双发。旧档积压由 rewards.settle_pending_giftboxes 一次性补发。
    """
    if not gid:
        return
    granted = conn.state.setdefault("granted_giftbox_triggers", [])
    key = "%s:%s" % (int(tid or 0), gid)
    if key in granted:
        _log("· [trigger %s] 礼盒 %s 已发过（幂等跳过）" % (tid, gid))
        return
    import rewards as RW
    res = RW.resolve_group(gid)
    if res is None:
        _log("! [trigger %s] 礼盒 %s 查无内容（不发，留日志）" % (tid, gid))
        return
    granted.append(key)
    RW.grant_result(conn, res, tag="礼盒%s(trigger %s)" % (gid, tid))
    _log("> [trigger %s] 礼盒 %s 发放：%s"
         % (tid, gid, RW.result_summary(res)))


def _send_to_grancel_airport(conn):
    """120133（AVG 10025 尾触发器）的收尾：把玩家送去王都グランセル。

    201 出航链（2026-10-13 用户第三次修："空港剧情要在移动地图之前播放"）：
    克洛斯贝尔 52107 点出航 -> 服务器只播到达剧情（120132 = AVG 10025
    「エインセル号到达グランセル空港」）-> AVG 播完客户端回传 120133
    （步 4→5）-> **此刻才切场景送玩家去王都（201,100）**，顺序 = 剧情先、
    移动地图后。1.2s 缓冲让 AVG 收干净。
    """
    try:
        import quests as Q
        import rpc_ids as R
        conn.state["last_city"] = 201
        conn.state["last_map"] = 100
        vc = conn.state.setdefault("visited_cities", [101])
        if 201 not in vc:
            vc.append(201)
        vm = conn.state.setdefault("visited_maps", [101])
        if 100 not in vm:
            vm.append(100)
        Q.persist(conn)
        # 9520「20 大陸移動 リーベル」（③⁷⁷d）：201 出航送王都 = 剧情版大陸移動
        try:
            import achv as _A
            _A.on_move_continent(conn)
        except Exception:
            pass
        conn.push(R.C_EXPLORATION, uint32=[[5], [201, 100]], strings=[[]])
        _log("> [出航] 120133（AVG 10025 播完）-> 送玩家去王都グランセル（201,100）")
    except Exception as e:
        _log("! [出航] 120133 送王都失败：%s %s" % (type(e).__name__, e))


def _as_int_list(v):
    if isinstance(v, (list, tuple)):
        return [int(x) for x in v if str(x).lstrip("-").isdigit() and int(x)]
    try:
        n = int(v or 0)
        return [n] if n else []
    except (TypeError, ValueError):
        return []


def _cquest_ok(conn, t):
    """在线安全：触发器自带的 _cQuest* 条件是否真的成立。

    conditions.eval_trigger_conds 对 Ctype2/3 旧版一律返回 False（那是
    mock 早期没有步骤游标时的占位）；这里按客户端 CheckCompletedStep /
    CheckPendingStep 的真实语义求值。
    """
    if not t.get("_cQuestEnabled"):
        return True
    ct = int(t.get("_cQuestCtype") or 1)
    st_req = int(t.get("_cQuestStatus") or 0)
    step = int(t.get("_cQuestStep") or 0)
    for qid in _as_int_list(t.get("_cQuestId")):
        q = (conn.state.get("quests") or {}).get(str(qid)) or {}
        st = int(q.get("status") or 0)
        pend = int(q.get("pending_step") or 0)
        comp = int(q.get("completed_step") or 0)
        if ct == 1:
            good = (st == st_req)
        elif ct == 2:
            good = (st == 3 and (pend == step if step else True))
        elif ct == 3:
            good = (st == 3 and pend == 0 and comp == step)
        elif ct == 4:
            good = (st == 4 or comp >= step)
        else:
            good = False
        if not good:
            return False
    return True


def _cquest_mob_ok(conn, t):
    """在线安全：_cQuestMob 讨伐计数条件（客户端不能伪造）。"""
    if not t.get("_cQuestMobEnabled"):
        return True
    qid = int(t.get("_cQuestMobQuestId") or 0)
    q = (conn.state.get("quests") or {}).get(str(qid)) or {}
    km = ((q.get("pending_step_data") or {}).get("killed_mobs") or {})
    for i in (1, 2, 3):
        mid = int(t.get("_cQuestMob%dId" % i) or 0)
        cnt = int(t.get("_cQuestMob%dCount" % i) or 0)
        if mid and cnt > 0 and int(km.get(str(mid)) or 0) < cnt:
            return False
    return True


def client_trigger_allowed(conn, tid):
    """客户端直接上报的触发器是否允许执行服务器侧动作。

    线上客户端可被改包，不能凭“tid 存在”就执行：
      * 任务接取/推进/完成必须与当前任务状态、步骤、讨伐计数一致；
      * 只带奖励（角色/经验/礼盒）的触发器只能由服务器在任务完成时执行，
        客户端直接发送一律拒绝。
    纯演出触发器（没有状态类动作）放行，避免影响 AVG/面板。
    """
    # 2026-10-30 用户口径：本任务只改开发版/在线版；离线版保持旧行为
    # （不做客户端上报校验，GM/调试链路也不受影响）。
    import server_config as _SC
    if not _SC.ONLINE_RULES:
        return True
    t = trigger(tid)
    if not t:
        return True
    qid = int(t.get("_aQuestId") or 0)
    atype = int(t.get("_aQuestAtype") or 0)
    step = int(t.get("_aQuestStep") or 0)
    if qid:
        import quests as Q
        st = Q.status(conn, qid)
        if atype == 2:                      # 接取
            if st in (3, 4):
                return False
            import conditions as C
            return bool(C.can_start(conn, qid))
        if atype == 3:                      # 推进
            if st != 3 or not _cquest_ok(conn, t) \
                    or not _cquest_mob_ok(conn, t):
                return False
            cur = Q.pending_of(conn, qid)
            if not cur:
                cur = int((conn.state.get("q%s" % qid) or {}).get("step") or 0)
            # 防止一次跳多步；正常推进只允许“当前步 → 下一步”。
            if step and cur and step > cur + 1:
                return False
            return True
        if atype == 1:                      # 完成
            if st != 3 or not _cquest_ok(conn, t) \
                    or not _cquest_mob_ok(conn, t):
                return False
            sc = int((quest(qid) or {}).get("_stepCount") or 1)
            if (not t.get("_cQuestEnabled") and sc > 1
                    and Q.completed_of(conn, qid) < sc - 1):
                return False
            return True
        # 其它 atype（4 等）在 exec_trigger 里没有任务动作——只放行
        # 纯演出；带奖励动作的仍拒绝（客户端不能凭空领奖）。
        if (t.get("_aRoleEnabled") or t.get("_aGiftboxEnabled")
                or t.get("_aLevelXpEnabled")):
            return False
        return True
    # 没有任务动作、却直接发角色/经验/礼盒的，只有服务器完成奖励时才会执行。
    if (t.get("_aRoleEnabled") or t.get("_aGiftboxEnabled")
            or t.get("_aLevelXpEnabled")):
        return False
    return True


def exec_trigger(conn, tid, fired_by="server"):
    """执行一个触发器的服务器侧动作（任务状态/角色/经验/礼盒）。

    返回 True 表示这个触发器至少有服务器侧动作被执行。
    表现类动作（AVG/面板/进本）不在这里做 —— 调用方需要**另外**推
    `[1, tid]` 给客户端（fire_trigger），客户端自己会演出。
    """
    import rpc_ids as R
    import quests as Q
    t = trigger(tid)
    if not t:
        _log("! design.exec_trigger: trigger %s 不存在" % tid)
        return False
    if fired_by == "client" and not client_trigger_allowed(conn, tid):
        _log("! [安全] 客户端触发 %s 被拒（任务状态/步骤/奖励条件不成立）"
             % tid)
        return False
    did = False
    # ③⁸⁰ 続13：记录 quest 304 步3 的分歧（ティータ 130432 / ティオ 130430）。
    # 后续 305 等步骤的 AVG 有 Tita/Tio 两版，自动选场景时按这个匹配角色集。
    try:
        if int(tid or 0) == 130432:
            conn.state["q304_companion"] = "tita"
        elif int(tid or 0) == 130430:
            conn.state["q304_companion"] = "tio"
    except Exception:
        pass

    # ---- 任务动作 ----
    if t.get("_aQuestEnabled"):
        qid = int(t.get("_aQuestId") or 0)
        atype = int(t.get("_aQuestAtype") or 0)
        step = int(t.get("_aQuestStep") or 0)
        if qid:
            if atype == 1:              # 完成（会连带执行该任务的 reward 触发器）
                Q.complete(conn, qid)
                _log("> [trigger %s] 任务 %s 完成" % (tid, qid))
                if int(tid or 0) == 110128:
                    # 序章剧情（AVG 10002）的结尾触发器：这段剧情是"先剧情、
                    # 后回城"（battle.push_end_reward 对 60004 不推 SwitchCity），
                    # 剧情看完在这里把玩家送回克洛斯贝尔（等 1.5s 让 AVG 收干净）。
                    import threading
                    import battle as _B
                    threading.Timer(1.5, _B._send_back_to_city,
                                    args=(conn,)).start()
            elif atype == 2:            # 接取
                # 聊天/社区教程（9050/9051，"打开动作=第 1 步完成"）：直接开到
                # "窗口 1"（无 pending + completed==1）。客户端完成信号
                # 95509/95519 的条件是 CheckCompletedStep——只 Start 会卡在
                # pending1（实机 2026-10-16：点开聊天后引导不消失）。
                # 考点开场 AVG 的尾触发器正常到达 → 清掉「再点 5003 直接
                # 接取 + 弹面板」的恢复标记（见 quests.EXAM_INTRO_RETRY_SECONDS）。
                if int(tid or 0) == 110227:
                    conn.state.pop("exam_intro", None)
                if qid in Q.TUTORIAL_WINDOW_QUESTS:
                    began = Q.start_tutorial_windowed(conn, qid, "聊天/社区教程")
                else:
                    began = Q.start(conn, qid)
                if began:
                    _log("> [trigger %s] 任务 %s 接取" % (tid, qid))
                    if qid == 102:
                        # 考点剧情（AVG 10003，trigger 110226）末尾的接取
                        # 触发器 110227：接取后弹「出击准备」面板 —— 用户
                        # 对照视频"对话结束后弹出进入副本准备界面"。
                        # 延迟 EXAM_PANEL_DELAY 秒等 AVG 收尾（面板推送不是
                        # AVG，不走场景闸门，这里只是给演出一点缓冲）。
                        import threading
                        threading.Timer(Q.EXAM_PANEL_DELAY,
                                        Q.fire_exam_prepare,
                                        args=(conn,)).start()
                else:
                    _log("> [trigger %s] 任务 %s 已接过，忽略" % (tid, qid))
            elif atype == 3 and step:   # 推进到第 step 步
                if Q.done(conn, qid):
                    # 已完成的任务不再推进。2026-10-11 156 六店铺链：客户端 AVG
                    # 尾触发器可能在服务器已收尾（子任务 complete）之后才回来，
                    # 无脑执行会把 Completed 的任务拉回 Pending（观察得到的
                    # AVG 尾触发器回传竞态），这里加护栏。
                    _log("· [trigger %s] 任务 %s 已完成，忽略 atype3 推进" % (tid, qid))
                elif qid == 102:
                    # quest 102 是"完成窗口"模型（客户端 CheckCompletedStep
                    # 精确相等，场景板/蓝光点靠它门控）——推进 = completed_step
                    # 推到 step，全程无 pending。见 quests.advance_window。
                    Q.advance_window(conn, qid, step)
                else:
                    sc = int((quest(qid) or {}).get("_stepCount") or 1)
                    if step >= sc:
                        # 最后一步：推 CompleteStep（completed=stepCount、无 pending）。
                        # 客户端 AllStepsCompleted 变 true -> 公会任务列表出现「報告」按钮
                        # -> 玩家点报告（SendCompleteCmd 258）才真正完成 + 弹报酬
                        # （UIGuildQuestButton.ReturnTweenUse 先在客户端本地按 reward
                        #   触发器读礼物盒内容弹预览，确认后才发 258）。
                        Q.complete_step(conn, qid, step)
                        _log("> [trigger %s] 任务 %s -> 全部步骤完成（待公会报告）"
                             % (tid, qid))
                    else:
                        Q.set_step(conn, qid, step)
                        _log("> [trigger %s] 任务 %s -> 第 %s 步：%s"
                             % (tid, qid, step, step_desc(qid, step)))
                if int(tid or 0) == 120133:
                    # 201 出航到达（AVG 10025 尾触发器）：步 4→5 推进完成之后，
                    # 才把玩家从克洛斯贝尔切场景送去王都（见 _send_to_grancel_airport
                    # 的头注释；用户口径："空港剧情要在移动地图之前播放"）。
                    if Q.started(conn, 201) and not Q.done(conn, 201):
                        import threading
                        threading.Timer(1.2, _send_to_grancel_airport,
                                        args=(conn,)).start()
            elif atype == 4:            # 中止（AbortQuest）——只记录
                # 156 六店铺链的 115664-669 用 atype4 兜底中止未完成的子任务；
                # 我们服务器在收尾时已把六个子任务 complete 掉，流程不依赖它。
                _log("· [trigger %s] 任务 %s 要求中止（atype4，忽略）" % (tid, qid))
            did = True

    # ---- 角色授予 ----
    if t.get("_aRoleEnabled"):
        ids = t.get("_aRoleID") or []
        amounts = t.get("_aRoleAmount") or []
        import player_data as PD
        gained = []
        for i, rid in enumerate(ids):
            if not rid:
                continue
            n = amounts[i] if i < len(amounts) and amounts[i] else 1
            for _ in range(int(n)):
                if PD.grant_role(conn, int(rid), join_team=True):
                    gained.append(int(rid))
        if gained:
            import handlers as H
            H.push_role_sync(conn)
            _log("> [trigger %s] 角色加入: %s（已推 role sync）" % (tid, gained))
            did = True

    # ---- 经验（任务侧已接通：type1=玩家等级；其它 type 仍只记账）----
    if t.get("_aLevelXpEnabled"):
        types = t.get("_aLevelXpTypes") or []
        vals = t.get("_aLevelXpVals") or []
        pairs = [(int(a), int(b)) for a, b in zip(types, vals) if a or b]
        exp = conn.state.setdefault("pending_exp", {})
        for ty, v in pairs:
            exp[ty] = exp.get(ty, 0) + v
        import leveling as LV
        ups, skipped = LV.grant_from_types(conn, types, vals)
        # type1=玩家等级只要入了账就推 513 实时刷新经验条（升级时客户端还会
        # 重评估等级类解锁条件）。此前只在升级时推 512 全量，涨了经验但没升级
        # 的那部分要重登才显示（2026-10-10 改）。
        if ups or any(ty == 1 and v for ty, v in pairs):
            LV.push_update(conn)
        _log("> [trigger %s] 经验 +%s（玩家等级已入账，升级 %d 次%s）"
             % (tid, pairs, ups,
                "" if not skipped else "；未接 type %s 记账" % skipped))
        did = True

    # ---- 礼物盒（2026-10-11 修：**立刻发放**）----
    if t.get("_aGiftboxEnabled"):
        _grant_giftbox_now(conn, tid, int(t.get("_aGiftboxId") or 0))
        did = True

    # ---- 战斗动作（_aBattleEnable）：服务器直接开一场剧情战 ----
    # 序章实测：AVG 60004 播完 -> 客户端发 SendTriggerCmd(60004) ->
    # 这里看到 _aBattleEnable -> 推 StartBattle(mob_group 119 / scene 301)。
    if t.get("_aBattleEnable"):
        mg = int(t.get("_aBattleMobGroup") or 0)
        scene = int(t.get("_aBattleScene") or 0)
        # 记录"这场剧情战已开"——给点光点重入守卫用（351 步2：战斗胜利后
        # 客户端又发一次 32[135103]，不能把战前 AVG 重播/战斗重开）。
        # 战败时 battle.push_end_reward 清掉；收尾链 after_story_battle 也清。
        conn.state["story_battle_trigger"] = int(tid)
        import battle as B
        import threading
        # 用户要求（考试猟兵："剧情和战斗保持连贯，剧情结束立即读战斗"）：
        # 收到尾触发器 = 客户端 AVG 已经收完才会发——直接开战是安全的。
        # 0.2s 只是让 ACK [1,tid] 先落（同 tick 排队），肉眼即"无缝读取"。
        threading.Timer(0.2, B.start_trigger_battle,
                        args=(conn, mg, scene, int(tid))).start()
        _log("> [trigger %s] 战斗动作：mob_group %s / scene %s"
             "（立即推 StartBattle）" % (tid, mg, scene))
        did = True

    # ---- 退副本（DgnEnd：如 29024 侧边对话结尾的 59922）----
    # 官方回城链路（与"关底球通关"同一条，实测过）：回 **259 REPLY_REWARD
    # (gameType=Complete)** -> 客户端 RewardHolder.SetData -> ResultFlow ->
    # BeginResult（GamePlayType.Complete 分支）-> **客户端自己**调 ExitGame()
    # 发 S_EXIT(5) -> 服务器回 C_EXIT(261) -> OnExitDungeonGame ->
    # SwitchScene('exploration') 回城。
    # 实机两连坑记录：客户端侧 DgnEnd 动作无"下一层信息"时空操作；凭空回
    # C_EXIT 无效（listener 只在客户端自己 ExitGame() 后才挂）；副本内推
    # SwitchCity 也不动。259 是唯一验证过的通道。只对 client-fired 生效。
    if t.get("_aDgnEndEnabled") and fired_by == "client":
        import threading
        _lc = int(conn.state.get("last_city") or 0)
        if conn.state.get("dungeon_floor_idx") is None and _lc == 5001:
            # 街道（城 5001）里的退场（晚六修）：251 等街道委托完成后播
            # 「それじゃ、街に戻るとするか」（AVG 29024，尾 59922）。客户端侧
            # DgnEnd 动作无"下一层信息"时是空操作（见上），所以由服务器推
            # SwitchCity 完成回城——送去**王都グランセル**（委托报告地）。
            def _back_to_city():
                try:
                    import quests as _Q
                    import rpc_ids as _R
                    conn.state["last_city"] = 201
                    conn.state["last_map"] = 100
                    vc = conn.state.setdefault("visited_cities", [101])
                    if 201 not in vc:
                        vc.append(201)
                    vm = conn.state.setdefault("visited_maps", [101])
                    if 100 not in vm:
                        vm.append(100)
                    _Q.persist(conn)
                    conn.push(_R.C_EXPLORATION, uint32=[[5], [201, 100]],
                              strings=[[]])
                    _log("> [trigger %s] DgnEnd(街道) -> 送回王都グランセル"
                         "（201,100）" % tid)
                except Exception:
                    pass
            threading.Timer(0.8, _back_to_city).start()
            _log("> [trigger %s] DgnEnd(街道)：0.8 秒后推 SwitchCity(201,100) 回王都"
                 % tid)
            did = True
        elif conn.state.get("dungeon_instance") is None:
            # ⚠️ ③⁷⁹p（2026-10-18 实机）：DgnEnd 在**城镇里**也会被客户端 AVG
            # 尾巴上报（302 步7 的 AVG 29024「それじゃ、街に戻るとするか」结尾
            # 59922）。旧逻辑不分场合推 259(gameType=Complete)——客户端
            # RewardHolder 留下 stale Complete；下一次进副本时
            # SubSceneFloor.OnSceneSwitched 看到 HasReward() →
            # DungeonComposition.BeginResult() → GameType==Complete →
            # 立刻 ExitGame()，实机 02:45:52 进 5058、02:46:16 被弹回城镇。
            # 不在副本里就没有结算可言 → 忽略（客户端自己的 DgnEnd 动作
            # 无"下一层信息"时本来也是空操作，见上）。
            _log("> [trigger %s] DgnEnd：玩家不在副本内 → 忽略（不推结算）" % tid)
            did = True
        else:
            def _leave_dungeon():
                try:
                    import dungeon as _DG
                    conn.state.pop("dungeon_instance", None)
                    conn.state.pop("dungeon_floor_idx", None)
                    conn.state.pop("dungeon_mob_uid", None)
                    _DG.push_reward(conn, _DG.GAME_COMPLETE)
                    import quests as _Q
                    _Q.persist(conn)
                    _log("> [trigger %s] DgnEnd：已推 259 结算(Complete) 退副本回城"
                         % tid)
                except Exception:
                    pass
            threading.Timer(0.6, _leave_dungeon).start()
            _log("> [trigger %s] DgnEnd：0.6 秒后推 259 结算(Complete) 回城" % tid)
            did = True

    # ---- 其它动作只记日志（体力/货币/道具/系统消息等）----
    for key, label in (("_aEnergyEnabled", "体力"), ("_aCurrEnabled", "货币"),
                       ("_aItemEnabled", "道具"), ("_aSysMsgEnabled", "系统消息"),
                       ("_aNotificationEnabled", "通知"), ("_aCarouselEnabled", "轮播")):
        if t.get(key):
            _log("· [trigger %s] 还有%s动作（未实现，忽略）: %s"
                 % (tid, label, {k: v for k, v in t.items()
                                 if k.startswith(key[:3]) and "Enabled" not in k}))
            did = True

    # ③⁸⁰ 続13：quest 304 步3 选ティオ（AVG 10063 尾 130430）时，原数据
    # 只 `_aQuestAtype=2` 接取 quest 25227，**没有推进 304** → 选 Tio 的分支
    # 会永久停在步3。这里补上与 Tita 分支对称的 304 步3→4（全主线自查）。
    if int(tid or 0) == 130430:
        try:
            import quests as _Q
            if (_Q.started(conn, 304) and not _Q.done(conn, 304)
                    and _Q.pending_of(conn, 304) == 3):
                _Q.set_step(conn, 304, 4)
                _log("> [trigger 130430] ティオ分岐：任务 304 -> 第4步"
                     "（原数据缺推进，服务器补）")
                did = True
        except Exception as e:
            _log("! [trigger 130430] 304 步4 补推进失败：%s %s"
                 % (type(e).__name__, e))

    return did


def fire_trigger(conn, tid, exec_server=True, fired_by="server"):
    """推 [1, tid] 给客户端（它自己跑表现类动作）+ 执行服务器侧动作。

    ★ 2026-10-19（用户实报 451 步2"点好几下没反应，然后就跳过了"）：
    带 AVG + 任务推进的触发器（145128/145307 等）如果**先**执行任务动作，
    CompleteStep/SetStep 的 530 会先到客户端，触发器自身的 Ctype3 条件
    被推进破坏 → 客户端不播这段 AVG。改成**先推演出、再执行服务器动作**：
    客户端收到触发器时条件仍满足，先开始播 AVG；服务器随后推进步骤。
    AVG 播完时客户端可能因条件已变不再回尾触发器，但该触发器的任务推进
    已经由这里完成，链子不会断。
    """
    import quests as Q
    t = trigger(tid) or {}
    if fired_by == "client" and not client_trigger_allowed(conn, tid):
        _log("! [安全] 客户端触发 %s 被拒（任务状态/步骤/奖励条件不成立）"
             % tid)
        return False
    # 2026-10-31：无限之塔入口 trigger 724 只在 quest 204 完成后开放。
    # 仅在线/开发版生效；离线版保持冻结基线。
    if SC.ONLINE_RULES and int(tid or 0) == 724:
        try:
            import endless_tower as _ET
            if not _ET.entry_unlocked(conn):
                _log("· [无限之塔] 入口未开放（quest %s 未完成）-> 忽略 724"
                     % _ET.ENTRY_QUEST)
                return False
        except Exception:
            pass
    if exec_server and t.get("_aAvgEnabled") and t.get("_aQuestEnabled"):
        Q.push_trigger(conn, tid)
        if fired_by == "client":
            exec_trigger(conn, tid, fired_by="client")
        else:
            exec_trigger(conn, tid)
        return True
    if exec_server:
        if fired_by == "client":
            exec_trigger(conn, tid, fired_by="client")
        else:
            exec_trigger(conn, tid)
    Q.push_trigger(conn, tid)
    return True


# ---------------------------------------------------------------------------
# 场景闸门：带 AVG 的触发器推送串行化（2026-10-10 深夜实机定位）
# ---------------------------------------------------------------------------
# 实机证据（客户端 output_log）：29010（宝箱提示）在播时服务器又推了 20142
# （110206 的兜底场景）——两段 AVG 叠播后客户端 OnAvgPlayComplete 只走了一次，
# 播放状态没清干净，玩家在地图上输入锁死（"卡住动不了"）。客户端
# AvgPlayerCtrl 虽有一层 _playQueue，但同秒两段仍会坏。
# 对策：所有"带 AVG 的触发器"推送（板/蓝光点/兜底场景）都过这一道闸——
# 距上次推送 < SCENE_GAP 秒就延迟重试（幂等，等画面安静再弹）。
# 场景自身时长实测 1~3 秒（自动推进），8 秒 = 2 倍余量；幂等调用方
# （fired 列表/窗口状态）已去重，重复排期不会重复播。

SCENE_GAP = 8.0


def scene_busy(conn):
    import time
    return (time.time() - float(conn.state.get("scene_last_ts") or 0)) < SCENE_GAP


def _scene_defer(conn, tid, exec_server, tries):
    try:
        fire_scene(conn, tid, exec_server, _tries=tries)
    except Exception:
        pass


def fire_scene(conn, tid, exec_server=True, _tries=0, force=False):
    """带闸门的触发器推送。带 AVG 的：距上次 AVG 推送 < SCENE_GAP 时延迟重试。
    不带 AVG 的直接推。返回 True=已推（或非 AVG 直接推了）。

    force=True：**跳过 8 秒闸门**，立即推。用于"上一步的 AVG 已经播完、
    下一步光点才会出现"的场景（如 quest 304 的 _marker_avg）——此时客户端
    发回的 AVG 尾触发器已到，画面已结束，再按 8 秒窗口延迟只会让下一段
    剧情晚 1~4 秒才弹出来（2026-10-18 用户实报"剧情动画跳出来很慢"：
    13:50:17 步5 光点、13:50:21 才真正收到触发器）。仍然更新时间戳，
    让其它路径继续受闸门保护。"""
    t = trigger(tid) or {}
    if t.get("_aAvgEnabled"):
        import threading
        import time
        if not force:
            left = SCENE_GAP - (time.time() - float(conn.state.get("scene_last_ts") or 0))
            if left > 0 and _tries < 120:
                threading.Timer(min(left, 2.0) + 0.3,
                                lambda: _scene_defer(conn, tid, exec_server, _tries + 1)).start()
                return False
        conn.state["scene_last_ts"] = time.time()
    fire_trigger(conn, tid, exec_server)
    return True


# ---------------------------------------------------------------------------
# 任务步骤机用的查询（点街区光点 → CompleteStep → 场景 AVG → 推进触发器）
# ---------------------------------------------------------------------------

_AVG_GRAPH = None


def _avg_graph():
    """AVG id → {tail, options, ...}（build_avg_tails.py 生成）。"""
    global _AVG_GRAPH
    if _AVG_GRAPH is None:
        try:
            with open(os.path.join(_HERE, "avg_graph.json"),
                      encoding="utf-8") as f:
                _AVG_GRAPH = {int(k): v for k, v in json.load(f).items()}
        except Exception:
            _AVG_GRAPH = {}
    return _AVG_GRAPH


def scene_trigger_for_step(qid, n):
    """第 n 步"已完成"时要播的场景触发器（Ctype3=CheckCompletedStep + AVG）。

    步骤机的关键一环：点光点 → 服务器推 530 CompleteStep(n)（客户端进入
    completed=n / 无 pending 的窄窗口）→ 推本触发器 → 客户端放 AVG；
    AVG 数据里内嵌的 triggerID（如 12037→116027）会在播完后由客户端发
    回来，服务器再推进到第 n+1 步。实测 160 的各步场景：
      n=1→116026(12037)  n=2→116028(12038)  n=3→116053(12043)
      n=4→116040(12044)  n=5→116044(12046)  n=6→116050(12049)

    ★ 2026-10-20（656 月末の金曜日，用户实报 2/7、4/7、5/7、7/7 剧情没播）：
    同一步可能有**多个** Ctype3 场景触发器——既有"回城/离场"通用场景
    （AVG 29024，尾 59922 = DgnEnd），也有本任务的剧情（AVG 12529/12532，
    尾正好是推进触发器 165635/165643）。旧实现"取第一个"会选中通用场景，
    本任务剧情被跳过（656 步3/步5 实机只播 29024）。
    仅在"第一个候选是 29024 通用场景"时，改选另一个 AVG 尾 == 本步推进
    触发器（advance_trigger_id）的候选；其余情况保持旧的第一个匹配。
    （不用"尾==推进"无条件优先：302 步9 / 307 步1 等是多段 AVG 链，
    链首才是入口，直接选链尾会跳过前几段。）
    """
    # 251「キルシェ通り・街道灯の交換」步场景钉死（2026-10-13 晚全量数据拆解：
    # AVG triggerID 全扫描 + 文本对照，用户报"战斗胜利出来后又循环了一遍"）：
    #   s2: 50035  → AVG 22124（"王都前ってことは…この辺の街道灯を探せば"）
    #   s3: 125129 → AVG 22127（发现坏灯,"おいでなすったな"）→ 125129 →
    #               AVG 22129（"魔獣か！？"）→ **60251 战斗**（mob 1603/scene 171）
    #   s4: 无场景 —— 战斗胜利后由服务器补（125134 步3→4；125109 = AVG 22131
    #               "敵襲、撃退成功です…修理を続ける" + 步4→5），见
    #               quests.after_story_battle 的 60251 分支。
    #   s5: 50126  → AVG 22132（"やりました！無事点灯です！…報告しよう"）
    #   s6: 125132 → AVG 12133（王都"交換作業お疲れ様…"報告对话）→ 125133（s6→7）
    # 旧映射把 125130 当第 4 步场景是错的：AVG 22128/22130 与 22127/22129 **同文**
    # （charID 1/3 双版本），终点同为 60251 —— 点上重播同一场战斗（第二场循环）。
    if qid == 251:
        _m251 = {2: 50035, 3: 125129, 5: 50126, 6: 125132}
        if n in _m251:
            return _m251[n]
    adv = advance_trigger_id(qid, n)
    graph = _avg_graph()
    cands = []
    for key, t in table("trigger").items():
        # ③⁹³：部分场景触发器在数据里**缺 _cQuestEnabled 字段**（None），
        # 例如 quest 455 第 2 步的 50062/AVG 12313——旧过滤把它当未启用
        # 跳过 → 直接 advance_after 推到第 3 步，第 2 步剧情永远不播。
        # 只有显式 0 才算关闭。
        _ce = t.get("_cQuestEnabled")
        if not t.get("_aAvgEnabled") or (_ce is not None
                                         and int(_ce or 0) == 0):
            continue
        if int(t.get("_cQuestCtype") or 0) != 3:
            continue
        if int(t.get("_cQuestId") or 0) == qid and int(t.get("_cQuestStep") or 0) == n:
            cands.append((int(key), int(t.get("_aAvgId") or 0)))
    if not cands:
        return 0
    first_tid, first_avg = cands[0]
    # ★ 2026-10-26（用户：303「ツァイス支部の応援要請(2)」1/3、2/3 卡住）：
    #   同一步的多个 Ctype3 场景里，排在前面的可能是**别的任务**的共用场景
    #   （AVG 数据里内嵌的尾触发器指向别的 quest）：
    #     303 步1 的 130326/AVG 10059 尾 = 126430（quest 264 步1）；
    #     303 步2 的 130329/20098 尾 = 130338（quest 25224 步1）…
    #   客户端播完 AVG 自查尾触发器时，那些任务已完成/不是当前任务 →
    #   不上报 → 场景守卫挂 30 秒，玩家再点光点才靠 between 兜底推进
    #   （实机："1/3 卡住" 20:54:55→20:56:32、"2/3 卡住" 20:56:34→…）。
    #   处理：若首候选的 AVG 尾指向**别的任务**，改选"尾正好推进本任务本步"
    #   的候选（尾 = _aQuestId 本方 / atype3 / cStep=n）。全表扫描确认只有
    #   303 命中（其余共用场景 555/556/10518/25322-4 没有本任务候选，
    #   保持旧行为）。
    _fa_tail = int((graph.get(first_avg) or {}).get("tail") or 0)
    _fa_tt = trigger(_fa_tail) or {}
    try:
        _fa_q = int(_fa_tt.get("_aQuestId") or 0)
    except (TypeError, ValueError):
        _fa_q = 0
    if _fa_q and _fa_q != int(qid):
        for tid, avg in cands[1:]:
            _tail = int((graph.get(avg) or {}).get("tail") or 0)
            _tt = trigger(_tail) or {}
            try:
                if (int(_tt.get("_aQuestId") or 0) == int(qid)
                        and int(_tt.get("_aQuestAtype") or 0) == 3
                        and int(_tt.get("_cQuestStep") or 0) == int(n)):
                    return tid
            except (TypeError, ValueError):
                continue
    if first_avg == 29024:
        for tid, avg in cands[1:]:
            if avg == 29024:
                continue
            if adv and int((graph.get(avg) or {}).get("tail") or 0) == adv:
                return tid
    return first_tid


def advance_trigger_id(qid, n):
    """第 n 步完成后推进的触发器（atype=3 + Ctype3 第 n 步）。

    既是场景 AVG 播完后客户端发回来的那个（AVG 的 triggerID，如 116027），
    也用于没有场景时的兜底推进（直接 exec 它）。"""
    for key, t in table("trigger").items():
        if not t.get("_aQuestEnabled") or int(t.get("_aQuestAtype") or 0) != 3:
            continue
        if not t.get("_cQuestEnabled") or int(t.get("_cQuestCtype") or 0) != 3:
            continue
        if int(t.get("_aQuestId") or 0) == qid and int(t.get("_cQuestStep") or 0) == n:
            return int(key)
    return 0


def pending_scene_trigger(qid, n):
    """第 n 步"进行中"时要播的场景触发器（Ctype2=CheckPendingStep + AVG）。

    和 scene_trigger_for_step（C3=完成后）是一对：有的步骤在**进行中**就
    有剧情（如 104 第 6 步的伏击：50079 = AVG 10011 + 战斗 60102），播完由
    客户端发回内嵌触发器继续链条。只认"没有额外条件"的（带体力/等级条件
    的是给链播用的，不走这条路）。"""
    for key, t in table("trigger").items():
        _ce = t.get("_cQuestEnabled")
        if not t.get("_aAvgEnabled") or (_ce is not None
                                         and int(_ce or 0) == 0):
            continue
        if int(t.get("_cQuestCtype") or 0) != 2:
            continue
        if int(t.get("_cQuestId") or 0) == qid and int(t.get("_cQuestStep") or 0) == n:
            if any(k.startswith(("_cEnergy", "_cLevel", "_cItem", "_cCurr",
                                 "_cTrigger", "_cFunction", "_cPlatform"))
                   for k in t.keys()):
                continue
            return int(key)
    return 0


def chain_replays_next_scene(tid):
    """链播去重：这个触发器播的 AVG 是否正好等于"它推进到的那一步"的完成场景。

    背景（实测 quest 103 的重复剧情）：场景 AVG 播完，客户端发回内嵌推进
    触发器（如 110327），服务器 ACK 的 [1,tid] 会让客户端**执行该触发器的
    动作**——包括它自带的 _aAvgId（110327 的 AVG 10007）。而 10007 又是
    下一（2）步完成时的场景（110328）。于是同一段剧情会播两遍：一次在
    上一步结束的链播，一次在本步完成时。
    → 这种"链播 == 下一步完成场景"的触发器，ACK 要用 flag=0（客户端只
    收尾当前 AVG、不执行动作），场景留给该步完成时服务器推的 S_n 播。
    返回 True = 应该抑制链播。"""
    t = trigger(tid)
    if not t or not t.get("_aAvgEnabled") or not t.get("_aQuestEnabled"):
        return False
    if int(t.get("_aQuestAtype") or 0) != 3:
        return False
    qid = int(t.get("_aQuestId") or 0)
    step = int(t.get("_aQuestStep") or 0)
    avg = int(t.get("_aAvgId") or 0)
    if not (qid and step and avg):
        return False
    s = scene_trigger_for_step(qid, step)
    if not s:
        return False
    st = trigger(s) or {}
    return int(st.get("_aAvgId") or 0) == avg
