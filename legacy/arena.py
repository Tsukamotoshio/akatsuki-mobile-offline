# -*- coding: utf-8 -*-
"""武術大会（客户端 Arena 系统）= 服务端全模拟排名战。

链路（arena-scout 2026-10-17 实锤，行号=反编译）：
  打开面板 272/274 → 784（**sint32 恰 7 个、strings 恰 4 个**）
  首次参戦 531(force=1) → 786；528 season_start → 784+785
  列表 785：sint32 与 strings 成对 (rank, win_cnt) + ArenaPlayerInfo JSON
  打一场：529 [0] → 790（5 int + FightRecord JSON）→ VS 动画 → 534 → 1041（4 int + JSON）→ 272 重同步
  排名 532 → 787；战绩 533 → 788；奖励表 535 → 789；领奖 537 → 791
  刷新对手 530 [type]（type0 耗 Arena_Re 体力=17；type1 耗 item95 更新券）→ 785
  ⚠️ 无战斗场景：胜负服务器掷骰（客户端只播 VS 动画）。

JSON 键名实锤（L312687-312838）：ArenaPlayerInfo = uid/ptype/pid/tbp/update/name/alv/rids/ateams；
FightRecord = result/suid/stbp/sname/salv/sptype/spid/srids + tuid/ttbp/tname/talv/tptype/tpid/trids；
ArenaRewardBlock = lower_limit/upper_limit/rewards[{id,count}]。

对手 = 机器人（名字池 + role 表随机 4 人阵容——用户："先造几个机器人，阵容随机"）。
"""
import json
import random

import game_server as GS  # noqa: F401  （日志）
import rpc_ids as R

ME_UID = "arena-me"
TOTAL_PLAYERS = 101          # 榜单人数（rankRate 分母）
DAY_RESET_HOUR = 6           # 每日 6 点重置（原版周四 6 点周重置的日版简化）

_NAME_POOL = [
    "リシャール", "レン", "エステル", "ヨシュア", "アガット", "ティータ",
    "オリビエ", "クローゼ", "ジン", "ミュラー", "ケビン", "アネラス",
    "キール", "セラ", "ソフィア", "アリエッタ", "ヴァルド", "ロナード",
    "デュバリエ", "マルコ", "イーグレット", "ジオルグ", "ハロルド",
    "ベッキー", "レイン", "カプア", "ドロシー", "ロイド", "エリィ",
]


def _st(conn):
    st = conn.state.setdefault("arena", {})
    st.setdefault("season", 0)
    return st


def _my_team(conn):
    """大会队伍 [(uid, rid), ...]（最多 4）。没设置过/失效时用出战队补足。

    ⚠️ wa243：保存的 `team` 里的 uid 可能在「测试阵容删除角色/解雇」后
    失效（uid_to_role 里没有）。旧实现只过滤失效项 → 可能返回空列表 →
    786 的 `ateams` 为空 → 客户端 `MyArenaTeam.teams.Count==0` →
    `UIColosseumTeamEditor.Init` 的 `uiCrewInfo.UpdateRole(nowTeam[0])`
    抛 IndexOutOfRange → 编成界面卡住退不出来（用户实报「进去后出不来」）。
    """
    import player_data as PD
    st = _st(conn)
    u2r = PD.uid_to_role(conn)
    saved = list(st.get("team") or [])
    out = []
    seen = set()
    for u in saved:
        rid = u2r.get(str(u))
        if rid and str(u) not in seen:
            seen.add(str(u))
            out.append((str(u), int(rid)))
    # 保存的队伍里仍有效的部分（补足前）。旧实现把补足后的 4 人写回
    # st["team"]，玩家故意保存的 2 人队会被静默改成 4 人。
    saved_valid = list(out)
    # 用当前出战队补足到 4 人（换过队/删过角色也能自愈）
    if len(out) < 4:
        for rid in PD.deploy_ids(conn):
            u = PD.base_uid_of(conn, int(rid))
            if u and u not in seen:
                seen.add(u)
                out.append((u, int(rid)))
            if len(out) >= 4:
                break
    # 出战队也空（异常存档）：从角色仓库补
    if not out:
        for rid in PD.roles_owned(conn)[:4]:
            u = PD.base_uid_of(conn, int(rid))
            if u and u not in seen:
                seen.add(u)
                out.append((u, int(rid)))
    # 只把「确实修掉了失效/重复项」的结果写回，绝不把补足出来的
    # 临时 3/4 人写进存档；没有保存过队伍时也保持空，等玩家自己保存。
    if saved and len(saved_valid) != len(saved):
        st["team"] = [u for u, _r in saved_valid]
    return out[:4]


def _role_stats():
    global _RS
    try:
        return _RS
    except NameError:
        pass
    import os
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "role_stats.json")
    try:
        with open(p, encoding="utf-8") as f:
            _RS = json.load(f)
    except Exception:
        _RS = {}
    return _RS


def _stat_sum(rid, lv):
    r = _role_stats().get(str(rid)) or {}
    if not r:
        return 300.0
    base = (float(r.get("hp", 100)) * 0.5 + float(r.get("str", 10)) * 2.0
            + float(r.get("def", 10)) * 2.0 + float(r.get("ats", 10)) * 2.0
            + float(r.get("adf", 10)) * 2.0 + float(r.get("spd", 10)) * 5.0)
    grow = 1.0 + 0.12 * max(0, int(lv) - 1)
    return base * grow


def _my_tbp(conn):
    lv = int(conn.state.get("player_lv") or 1)
    total = sum(_stat_sum(rid, lv) for _u, rid in _my_team(conn))
    return max(100, int(total))


# 机器人池：hero 区间（201-1499）里抽——**必须全部是 design role 表真实存在的行**
# ⚠️ 2026-10-16：原池里 601/602 不存在（600 段直接跳到 701）→ 客户端
# SetMobRole(602) → GetRow 抛 DesignException "row ID 602 not found"
# （output_log 实锤，武術大会敌方预览）→ 换成 505/506；_test_arena 有防回归断言。
ROBOT_ROLE_POOL = [201, 202, 203, 204, 205, 206, 301, 302, 303, 304, 401,
                   402, 501, 502, 505, 506, 701, 702, 901, 902, 1001, 1101,
                   1201, 1301, 1401, 1501, 1601]


def _robot_for_rank(rank):
    """名次 → 机器人的稳定描述（seeded，随叫随到一致）。"""
    rng = random.Random(9000 + int(rank))
    name = rng.choice(_NAME_POOL)
    # 随机 4 人阵容：hero 区间（201-1499）里抽
    rids = rng.sample(ROBOT_ROLE_POOL, 4)
    alv = rng.randint(8, 45)
    tbp = max(400, int(4200 - rank * 8 + rng.randint(-120, 120)))
    score = max(100, 5200 - rank * 42 + rng.randint(-30, 30))
    return {"uid": "npc-%d" % rank, "ptype": 0, "pid": "",
            "name": "%s#%d" % (name, rank % 100), "alv": alv, "tbp": tbp,
            "rids": {str(i + 1): rid for i, rid in enumerate(rids)},
            "_score": score}


def _my_info(conn):
    """我的 ArenaPlayerInfo（786 的主队用 ateams；他处只用 rids）。"""
    import player_data as PD
    st = _st(conn)
    rids = {}
    at = {}
    for i, (uid, rid) in enumerate(_my_team(conn)):
        rids[str(i + 1)] = rid
        # ateams 会被客户端直接拿去打（GetArenaTeamRolesClone）→ 与试炼
        # 同款：必须带 crafts，否则大会战斗没有战技/S技/アーツ。
        d = PD.battle_role_def(conn, rid, uid)
        if d:
            at[str(i + 1)] = d
    return {"uid": ME_UID, "ptype": 0, "pid": "", "tbp": _my_tbp(conn),
            "update": 0, "name": "Player",
            "alv": int(conn.state.get("player_lv") or 1),
            "rids": rids, "ateams": at}


def _scores(st):
    st.setdefault("score", 1000)
    st.setdefault("rank", 50)
    return int(st["score"]), int(st["rank"])


def _reset_seconds():
    """到明晨 JST 06:00 还有几秒（784 的 resetCount = **负数**）。"""
    import server_time as _ST
    return -_ST.next_reset_seconds()


def _daily(conn):
    """跨天重置免费挑战次数（3/日，JST 06:00 换日）。"""
    import server_time as _ST
    st = _st(conn)
    today = _ST.day_key()
    if st.get("day") != today:
        st["day"] = today
        st["free"] = 3
    st.setdefault("free", 3)
    return st


# ---------------------------------------------------------------------------
# 应答构造
# ---------------------------------------------------------------------------

def push_784(conn):
    st = _daily(conn)
    score, rank = _scores(st)
    conn.push(R.C_ARENA, uint32=[[784]],
              sint32=[[rank, score, TOTAL_PLAYERS,
                       int(st.get("last_rank") or 0),
                       int(st.get("last_score") or 0),
                       4111, 1]],
              strings=[[str(int(st.get("wins") or 0)),
                        str(int(st.get("loses") or 0)), "0", "0"]])


def push_785(conn):
    st = _daily(conn)
    ops = st.get("opponents") or []
    ints = []
    strs = []
    for op in ops:
        ints.append(int(op.get("rank") or 0))
        ints.append(int(op.get("win") or 0))
        strs.append(json.dumps({k: v for k, v in op.items()
                                if not k.startswith("_") and k != "win"},
                               ensure_ascii=False))
    conn.push(R.C_ARENA, uint32=[[785]], sint32=[ints], strings=[strs])


def push_786(conn):
    conn.push(R.C_ARENA, uint32=[[786]],
              sint32=[[]], strings=[[json.dumps(_my_info(conn),
                                                ensure_ascii=False)]])


def push_787(conn, a, b):
    st = _st(conn)
    score, rank = _scores(st)
    ints = []
    strs = []
    for r in range(int(a), int(b) + 1):
        if r < 0 or r >= TOTAL_PLAYERS:
            continue
        if r == rank:
            ints.extend([rank, score])
            strs.append(json.dumps({k: v for k, v in _my_info(conn).items()
                                    if k != "ateams"}, ensure_ascii=False))
        else:
            ro = _robot_for_rank(r)
            ints.extend([r, ro["_score"]])
            strs.append(json.dumps({k: v for k, v in ro.items()
                                    if not k.startswith("_")},
                                   ensure_ascii=False))
    conn.push(R.C_ARENA, uint32=[[787]], sint32=[ints], strings=[strs])


def push_788(conn):
    st = _st(conn)
    strs = [json.dumps(rec, ensure_ascii=False)
            for rec in (st.get("records") or [])[-8:]]
    conn.push(R.C_ARENA, uint32=[[788]], sint32=[[]], strings=[strs])


def push_789(conn):
    blocks = [
        # 0) 順位（绝对名次）
        [{"lower_limit": 1, "upper_limit": 10,
          "rewards": [{"id": 92, "count": 1}]},
         {"lower_limit": 11, "upper_limit": 50,
          "rewards": [{"id": 91, "count": 1}]},
         {"lower_limit": 51, "upper_limit": 9999,
          "rewards": [{"id": 61, "count": 1}]}],
        # 1) ランク%（上位百分位）
        [{"lower_limit": 1, "upper_limit": 25,
          "rewards": [{"id": 93, "count": 1}]}],
        # 2) ポイント
        [{"lower_limit": 1000, "upper_limit": 1099,
          "rewards": [{"id": 61, "count": 1}]},
         {"lower_limit": 1100, "upper_limit": 999999,
          "rewards": [{"id": 62, "count": 1}]}],
        # 3) 挑戦回数
        [{"lower_limit": 1, "upper_limit": 4,
          "rewards": [{"id": 61, "count": 1}]},
         {"lower_limit": 5, "upper_limit": 999999,
          "rewards": [{"id": 63, "count": 1}]}],
    ]
    # ③⁷⁸（2026-10-17）：**必须凑齐三个桶**（PlayerArenaClientCmdRT.build 无条件
    # pop uint32[0]/sint32[0]/string[0]）——此前缺 sint32 桶 → 客户端抛
    # ArgumentOutOfRangeException 整包丢弃 → 报酬页等 20 秒弹「操作失敗」
    # （客户端日志 00:30:14 实锤，用户报"リザルト打不开/操作失败"）。
    conn.push(R.C_ARENA, uint32=[[789]], sint32=[[]],
              strings=[[json.dumps(blocks, ensure_ascii=False)]])


def _record(conn, opp, result):
    me = _my_info(conn)
    return {
        "result": int(result),
        "suid": me["uid"], "stbp": me["tbp"], "sname": me["name"],
        "salv": me["alv"], "sptype": 0, "spid": "", "srids": me["rids"],
        "tuid": opp.get("uid") or "", "ttbp": int(opp.get("tbp") or 0),
        "tname": opp.get("name") or "", "talv": int(opp.get("alv") or 1),
        "tptype": 0, "tpid": "", "trids": opp.get("rids") or {},
    }


# ---------------------------------------------------------------------------
# 请求处理
# ---------------------------------------------------------------------------

def _new_opponents(conn, n=5):
    """生成/刷新对手列表（随机机器人，含名次与胜负标记）。"""
    st = _st(conn)
    score, rank = _scores(st)
    st["gen"] = int(st.get("gen", 0)) + 1
    rng = random.Random()
    ops = []
    for i in range(n):
        r = rank + rng.randint(-8, 8)
        r = max(0, min(TOTAL_PLAYERS - 1, r))
        ro = _robot_for_rank(r + 200 + rng.randint(0, 50))  # 与榜单错开
        ro["rank"] = r
        ro["win"] = 0
        ro["uid"] = "npc-%d-%d" % (int(st["gen"]), i)
        ops.append(ro)
    st["opponents"] = ops
    return ops


def _on_fight_apply(conn, s32, strs):
    """529/536：申请对战 → 790（VS 开场）。"""
    st = _daily(conn)
    opp_uid = (strs[0][0] if strs and strs[0] else "") or ""
    ops = st.get("opponents") or []
    opp = next((o for o in ops if o.get("uid") == opp_uid), None)
    if opp is None and st.get("records"):
        # sim（再战）：从记录里翻对手
        rec = st["records"][-1]
        opp = {"uid": rec.get("tuid"), "name": rec.get("tname"),
               "tbp": rec.get("ttbp"), "alv": rec.get("talv"),
               "rids": rec.get("trids"), "rank": 0, "win": 0}
    if opp is None:
        return
    st["cur_opp"] = opp
    # ③⁷⁸ VS 画面文案修正（用户："这里感觉有一排小字，而且原本显示的是这些文字吗"）：
    # 790 的 sint32[1]/[2] 是**场地名/场地说明**（PanelArenaVS mFieldName/mFieldInfo），
    # 此前错填了帮助系列的 4111「イベント - 武道大会」/4112（8 行每周大会规则——
    # 就是那"一排小字"）。4111 另有正当用途（784 的 themeTextID）。改为：
    #   场地名 = 3217「グランアリーナ」；说明 = 1007389「──王都グランセル・王立競技場──」。
    conn.push(R.C_ARENA, uint32=[[790]],
              sint32=[[1, 3217, 1007389, 0, 0]],
              strings=[[json.dumps(_record(conn, opp, 0),
                                   ensure_ascii=False)]])
    import game_server as _G
    _G.log("> [武術大会] VS 开场：对手 %s（tbp=%s）"
           % (opp.get("name"), opp.get("tbp")))


def _on_fight_begin(conn):
    """534：掷骰结算 → 1041（4 int + FightRecord JSON）。"""
    st = _daily(conn)
    opp = st.get("cur_opp") or {}
    score, rank = _scores(st)
    my = _my_tbp(conn)
    opp_tbp = int(opp.get("tbp") or 3000)
    p = my / float(my + opp_tbp)
    p = max(0.15, min(0.85, p))
    win = random.random() < p
    before = score
    bonus_all = 0
    if win:
        bonus = random.randint(20, 30)
        st["wins"] = int(st.get("wins") or 0) + 1
        delta = bonus
        # 全名单击破奖励（本轮对手 5 人全胜 → +50；文本 2648/2541）
        for o in (st.get("opponents") or []):
            if o.get("uid") == opp.get("uid"):
                o["win"] = 1
        ops = st.get("opponents") or []
        if ops and all(int(o.get("win") or 0) > 0 for o in ops):
            bonus_all = 50
            delta += bonus_all
        st["score"] = score + delta
        new_rank = max(0, rank - random.randint(1, 4))
        st["rank"] = new_rank
    else:
        delta = -random.randint(8, 18)
        st["loses"] = int(st.get("loses") or 0) + 1
        st["score"] = max(0, score + delta)
        st["rank"] = min(TOTAL_PLAYERS - 1, rank + random.randint(1, 3))
    if int(st.get("score") or 0) > int(st.get("best_score") or 0):
        st["best_score"] = int(st["score"])
    st["battles"] = int(st.get("battles") or 0) + 1
    rec = _record(conn, opp, 1 if win else 0)
    st.setdefault("records", []).append(rec)
    # 统计/成就联动
    try:
        import battlestats as BS
        BS.bump(conn, "arena", 1)
        if win:
            BS.bump(conn, "arena_wins", 1)
        # 最高排名（越小越好）
        ar = conn.state.setdefault("combat_stats", {})
        best = ar.get("arena_rank")
        abs_rank = int(st["rank"]) + 1
        if best is None or abs_rank < int(best or 9999):
            ar["arena_rank"] = abs_rank
    except Exception:
        pass
    try:
        import achv as A
        A.bump(conn, "d_tournament", 1)
        A.bump(conn, "cum_tournament", 1)
    except Exception:
        pass
    conn.push(R.C_ARENA, uint32=[[1041]],
              sint32=[[delta, 0, before, 0]],
              strings=[[json.dumps(rec, ensure_ascii=False)]])
    if bonus_all:
        # 1044 ArenaBonus → 弹文本 2541「全挑戦者勝利 +スコア{0}点」
        # ③⁷⁸：补 strings 空桶（RT 无条件 pop_string_array，缺 → 整包丢）
        conn.push(R.C_ARENA, uint32=[[1044]], sint32=[[bonus_all]],
                  strings=[[]])
    import game_server as _G
    _G.log("> [武術大会] 结算：%s（%+d 分，现 %s 分 / 第 %s 位）"
           % ("胜利" if win else "败北", delta, st["score"], int(st["rank"]) + 1))
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass


def _on_reward_get(conn):
    st = _st(conn)
    score, rank = _scores(st)
    rate = max(1, rank * 100 // TOTAL_PLAYERS) if TOTAL_PLAYERS else 0
    battles = int(st.get("battles") or 0)
    claimed = st.setdefault("claimed", {})
    stats = {0: (rank + 1, "rank"), 1: (rate, "rate"),
             2: (score, "score"), 3: (battles, "battles")}
    granted = {}
    blocks = json.loads("[]")
    # 与 789 相同来源：内联构造（避免多次 push）
    def _list():
        return [
            [(1, 10, 92, 1), (11, 50, 91, 1), (51, 9999, 61, 1)],
            [(1, 25, 93, 1)],
            [(1000, 1099, 61, 1), (1100, 999999, 62, 1)],
            [(1, 4, 61, 1), (5, 999999, 63, 1)],
        ]
    for g, lst in enumerate(_list()):
        val = stats[g][0]
        best = None
        for lo, hi, iid, cnt in lst:
            if lo <= val <= hi:
                best = (lo, iid, cnt)
        if not best:
            continue
        key = "%d-%d" % (g, best[0])
        if claimed.get(key):
            continue
        claimed[key] = 1
        granted.setdefault(str(g), []).append(
            {"id": best[1], "count": best[2]})
        try:
            import items as IT
            IT.grant(conn, best[1], best[2], push=False)
        except Exception:
            pass
    # 结算后记录「前回成績」
    st["last_rank"] = rank
    st["last_score"] = score
    conn.push(R.C_ARENA, uint32=[[791]],
              sint32=[[rank, rate, score, battles]],
              strings=[[json.dumps(granted, ensure_ascii=False)]])
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    import game_server as _G
    _G.log("> [武術大会] 领取奖励：%s" % granted)


def handle(conn, u32, u64, s32, strs):
    """从 h_arena 进来。cmd = u32[0][0]。"""
    cmd = u32[0][0] if u32 and u32[0] else 0
    import game_server as _G

    if cmd in (272, 274):                    # sync / sync_login
        st = _daily(conn)
        # 未参戦（honorScore==0）：只回 784 的零态，客户端显示「参戦」入口
        if not st.get("season"):
            conn.push(R.C_ARENA, uint32=[[784]],
                      sint32=[[0, 0, 0, 0, 0, 4111, 1]],
                      strings=[["NIL", "NIL", "NIL", "NIL"]])
            return
        push_784(conn)
        push_785(conn)
        push_786(conn)
        return

    if cmd == 528:                           # season_start（首次参戦）
        st = _st(conn)
        st["season"] = 1
        st.setdefault("score", 1000)
        st.setdefault("rank", 50)
        st["group"] = 1
        _daily(conn)
        _new_opponents(conn)
        push_784(conn)
        push_786(conn)
        push_785(conn)
        _G.log("> [武術大会] 首次参戦：score=1000 rank=51/%d"
               % TOTAL_PLAYERS)
        try:
            import quests as Q
            Q.persist(conn)
        except Exception:
            pass
        return

    if cmd == 529 or cmd == 536:             # fight_apply / sim_fight_apply
        _on_fight_apply(conn, s32, strs)
        return

    if cmd == 530:                           # refresh_enemy
        t = int((s32[0] or [0])[0]) if s32 and s32[0] else 0
        ok = False
        if t == 0:
            import energy as E
            if E.get(conn, 17) >= 1:         # Arena_Re（cap 3 / 1h 恢复）
                E.spend(conn, 17, 1)
                ok = True
        else:
            import items as IT
            ok = IT.take(conn, 95, 1)        # 武術大会更新チケット
        if ok:
            _new_opponents(conn)
            push_785(conn)
        else:
            # 1043 send_note：2654「リストの更新回数が上限に達しました…」
            # ③⁷⁸：补 strings 空桶（同上）
            conn.push(R.C_ARENA, uint32=[[1043]], sint32=[[2654]],
                      strings=[[]])
        return

    if cmd == 531:                           # set_arena_team
        st = _st(conn)
        uids = [s for s in ((strs[0] if strs and strs[0] else [])) if s]
        if uids:
            st["team"] = uids[:4]
        push_786(conn)
        try:
            import quests as Q
            Q.persist(conn)
        except Exception:
            pass
        return

    if cmd == 532:                           # ranking_board [start, end]
        a = int((s32[0] or [0])[0]) if s32 and s32[0] else 0
        b = int((s32[0] or [0, 49])[1]) if s32 and s32[0] else 49
        push_787(conn, a, b)
        return

    if cmd == 533:                           # fight_record
        push_788(conn)
        return

    if cmd == 534:                           # fight_begin（VS 动画结束）
        _on_fight_begin(conn)
        return

    if cmd == 535:                           # reward_list
        push_789(conn)
        return

    if cmd == 537:                           # reward_get
        _on_reward_get(conn)
        return

    _G.log("! [武術大会] 未处理 cmd=%s" % cmd)
