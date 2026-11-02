# -*- coding: utf-8 -*-
"""試練の道（客户端 Conquering）——9 关 × 3 队，敌方为机器人队伍。

2026-10-19 ③⁸⁴ 按用户口径重做敌方生成：
    原版 enemy_data 不是设计表的 mob_group 怪物编成，而是服务器下发的
    「角色 rival 队」：roles[]（role 表角色 id）+ levels[]（每人独立等级）+
    score（队伍总战力）。客户端把它当对手编成展示（UIConqueringRivalMenu），
    战斗时同样走 RoleData（enemy_roles），不是 mob_ids 克隆。
    离线实现：先造一批机器人（随机 4 人阵容、等级/战力按玩家战力缩放），
    再按每一关的目标战力从机器人里筛选，9 关各取一队；NewRound 重新掷。

协议（src213839 L321478-322458 / L282710）：
  Sync=1 → 17；NewRound=2 → 18；BattleStart=3 [stage,team] → 19 + StartBattle；
  BattleEnd=20；Reward=5 → 21；Restart=6 → 22；TeamEdit=7 → 23；
  CreditUpdate=24。Sync 载荷 40KB 一片，u32[1]=[0,part,total]。
  max_credit/cur_credit = **重置次数**（上限 5）；team_data.credit = 每队
  出击数（文本规则 3 回，败北/撤退不消耗）。
"""
import json
import random

import game_server as GS
import rpc_ids as R
import server_config as SC

_STAGES = 9
_TEAM_CREDIT = 3            # 每队出击 3 回（text 2432）
_RESET_CREDIT = 5           # 每日 06:00 恢复、上限 5（text 2432）
_BOT_COUNT = 18             # 机器人池：9 关各筛一队，留 9 队备选
_DEFAULT_POWER = 12000


def _st(conn):
    st = conn.state.setdefault("conquering", {})
    st.setdefault("round", 1)
    st.setdefault("seed", 1)
    st.setdefault("teams", {})
    st.setdefault("credit", {})
    st.setdefault("reset_credit", _RESET_CREDIT)
    st.setdefault("claimed", [])
    st.setdefault("stage", 0)
    st.setdefault("count", 0)
    st.setdefault("roles_status", {})
    return st


# ---------------------------------------------------------------------------
# 机器人编成
# ---------------------------------------------------------------------------
_ROLE_POOL = None
_ROLE_STATS = None


def _role_stats():
    global _ROLE_STATS
    if _ROLE_STATS is None:
        try:
            import achv
            _ROLE_STATS = achv._role_stats()
        except Exception:
            _ROLE_STATS = {}
    return _ROLE_STATS


def _role_pool():
    """可选角色池：每个 role_group 取一个 ★5+ 的正式角色。

    role_advance.json 的 14191 行包含敌人/换装/衣替强化；这里只取
    `non_regular=0`、`craft_group>0`、`avatar_id>0` 的角色，并按 role_group
    去重，避免同一角色（不同换装）占满机器人队伍。
    """
    global _ROLE_POOL
    if _ROLE_POOL is not None:
        return _ROLE_POOL
    import os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "role_advance.json")
    try:
        with open(path, encoding="utf-8") as f:
            rows = (json.load(f).get("roles") or {})
    except (OSError, ValueError):
        rows = {}
    import player_data as PD
    rj = PD._role_json().get("roles") or {}
    best = {}
    # 优先 ★5 标准形态：★6/特殊形态的成长率太高，低等级也远超前期目标战力。
    for want_rarity in (5, 6):
        for rid_s, row in rows.items():
            try:
                rid = int(rid_s)
            except (TypeError, ValueError):
                continue
            if str(rid) not in rj:
                continue
            if int(row.get("rarity") or 0) != want_rarity:
                continue
            if not int(row.get("craft_group") or 0):
                continue
            if not int(row.get("avatar_id") or 0):
                continue
            if int(row.get("non_regular") or 0):
                continue
            grp = int(row.get("role_group") or 0)
            if grp <= 0:
                continue
            best.setdefault(grp, rid)
        if len(best) >= 16:
            break
    _ROLE_POOL = sorted(best.values())
    if not _ROLE_POOL:
        # 极端兜底：arena 的机器人池
        try:
            import arena
            _ROLE_POOL = list(arena.ROBOT_ROLE_POOL)
        except Exception:
            _ROLE_POOL = [201, 301, 1001, 1101]
    return _ROLE_POOL


def _grow(s, key, lv):
    return float(s.get(key) or 0) + float(s.get(key + "r") or 0) * (lv - 1)


def _role_score(rid, lv):
    s = _role_stats().get(str(rid)) or {}
    if not s:
        return 300
    hp = _grow(s, "hp", lv)
    st = _grow(s, "str", lv)
    ats = _grow(s, "ats", lv)
    de = _grow(s, "def", lv)
    adf = _grow(s, "adf", lv)
    spd = _grow(s, "spd", lv)
    if spd <= 0:
        return 0
    return int((hp * 4 + st * 10 + ats * 10 + de * 5 + adf * 5) * spd / 200.0)


def _team_score(roles, levels):
    scores = [_role_score(r, lv) for r, lv in zip(roles, levels)]
    if not scores:
        return 0
    top = max(scores)
    return top + int(sum(scores) - top) // 10


def _player_power(conn):
    try:
        import achv
        return max(1000, int(achv._team_power(conn) or 0))
    except Exception:
        return _DEFAULT_POWER


def _make_bot(conn, rng, idx, pool, base_power):
    """造一只机器人：4 个不同 role_group、等级按目标战力收敛。"""
    roles = rng.sample(pool, min(4, len(pool)))
    # 目标战力：0.55× ~ 1.45× 玩家当前战力
    target = base_power * (0.55 + 0.90 * idx / max(1, _BOT_COUNT - 1))
    lv = max(5, min(99, int(16 + idx * 2 + rng.randint(-3, 3))))
    best = None
    for _ in range(100):
        levels = [max(1, lv + rng.randint(-2, 2)) for _ in roles]
        score = _team_score(roles, levels)
        if best is None or abs(score - target) < abs(best[0] - target):
            best = (score, levels)
        if score < target * 0.90:
            lv += 1
        elif score > target * 1.10:
            lv -= 1
        else:
            break
        lv = max(3, min(99, lv))
        if lv in (3, 99) and _ > 4:
            break
    score, levels = best
    return {"roles": [int(r) for r in roles],
            "levels": [int(x) for x in levels],
            "score": int(score)}


def _build_bots(conn, seed):
    rng = random.Random(int(seed) * 7919 + 17)
    pool = _role_pool()
    base = _player_power(conn)
    return [_make_bot(conn, rng, i, pool, base) for i in range(_BOT_COUNT)]


def _select_enemies(conn, seed):
    """把机器人池按 9 关目标战力筛成 enemy_data。"""
    bots = _build_bots(conn, seed)
    base = _player_power(conn)
    used = set()
    out = []
    for stage in range(1, _STAGES + 1):
        target = base * (0.55 + 0.15 * (stage - 1))
        cand = [(abs(b["score"] - target), i) for i, b in enumerate(bots)
                if i not in used]
        if not cand:
            cand = [(abs(b["score"] - target), i)
                    for i, b in enumerate(bots)]
        cand.sort()
        # 战力最接近的 3 个里随机挑一个（避免每轮完全一样）
        pick = random.Random(int(seed) * 131 + stage).choice(cand[:3])[1]
        used.add(pick)
        b = bots[pick]
        # 高关目标战力可能超过 ★5 角色 99 级的实际上限：用倍率补足。
        # 客户端预览只读 score；战斗时 RoleData.attribute 会按 boost 放大。
        boost = max(1.0, float(target) / max(1.0, float(b["score"])))
        out.append({"score": int(b["score"] * boost), "boost": round(boost, 3),
                    # 3002 = conquering 的奖励箱（giftbox 表 3001/3002 都是
                    # 77001×1；原版 _rewardBoxOpenIcon 3002/3004/3006 里只有
                    # 3002/3004 在表内，统一用 3002 保证奖励面板不空）。
                    "gift_box": 3002,
                    "roles": list(b["roles"]), "levels": list(b["levels"])})
    return out


def _ensure_enemies(conn, reroll=False):
    st = _st(conn)
    if reroll or not st.get("enemy_data") or \
            len(st.get("enemy_data") or []) != _STAGES:
        st["enemy_data"] = _select_enemies(conn, int(st.get("seed") or 1))
    return st["enemy_data"]


# ---------------------------------------------------------------------------
# Sync / 战斗
# ---------------------------------------------------------------------------
def _team_uids(conn, idx):
    """第 idx 队（0 基）的 uid 列表；**未编成时为空**。

    ★ 2026-10-26 用户实报（截图）：从没进过《試練の道》，克罗艾却被
      训练界面提示「このキャラクターは《試練の道》挑戦中です。」（文本
      1216），不能当训练素材。根因就是这里：旧实现没有编成记录时自动
      从前 12 个持有角色里切 3 队，客户端 `IsRoleAttendingConquering`
      读 `team_data.oriRoleUIDs` → 前 12 人全被判成"编成中"。
      官方语义：只有玩家实际编成/出击的队伍才锁定角色，所以默认必须为空。
    """
    st = _st(conn)
    return list((st.get("teams") or {}).get(str(idx + 1)) or [])


def _sync_json(conn):
    import player_data as PD
    st = _st(conn)
    proto = {}
    for _pid, uid, rid in PD.role_instances(conn):
        # ★ 2026-10-21：roles_prototype 会被客户端直接当成战斗单位
        # （PlayerConquering.GetConqueringTeamRolesClone 优先 GetOriRoleData，
        # 有这条就不走 PlayerRole 克隆），必须带 crafts 否则战技/S技菜单
        # 全空——见 player_data.battle_role_def 注释。
        d = PD.battle_role_def(conn, rid, uid)
        if d:
            proto[uid] = d
    teams = {}
    for i in range(3):
        uids = _team_uids(conn, i)
        c = int((st.get("credit") or {}).get(str(i + 1), _TEAM_CREDIT))
        teams[str(i + 1)] = {
            "id": i + 1,
            "credit": c,
            "ori_role_uids": uids,
            "cur_role_uids": uids,
        }
    data = {
        "in_period": 1,
        "max_credit": _RESET_CREDIT,
        "cur_credit": int(st.get("reset_credit") or 0),
        "stage": int(st.get("stage") or 0),
        "reward": len(st.get("claimed") or []),
        "count": int(st.get("count") or 0),
        "roles_prototype": proto,
        "roles_status": st.get("roles_status") or {},
        "enemy_data": _ensure_enemies(conn),
        "team_data": teams,
    }
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _push_sync(conn, rid_req, cmd=17):
    payload = _sync_json(conn)
    CHUNK = 40000
    parts = max(1, (len(payload) + CHUNK - 1) // CHUNK)
    for i in range(parts):
        conn.push(R.C_CONQUERING, uint32=[[cmd], [0, i + 1, parts]],
                  uint64=[[int(rid_req or 0)]],
                  strings=[[payload[i * CHUNK:(i + 1) * CHUNK]]])


def _reply(conn, cmd, rid_req, errno, *ints_init):
    conn.push(R.C_CONQUERING, uint32=[[cmd], [errno] + list(ints_init)],
              uint64=[[int(rid_req or 0)]], strings=[[]])


def _enemy_attr(rid, lv, boost=1.0):
    """敌方 RoleData 的 attribute（完整键集，缺键客户端会 KeyNotFound）。"""
    s = _role_stats().get(str(rid)) or {}
    boost = max(0.1, float(boost or 1.0))
    hp = _grow(s, "hp", lv) * boost if s else 1000.0 * boost
    st = _grow(s, "str", lv) * boost if s else 100.0 * boost
    de = _grow(s, "def", lv) * boost if s else 50.0 * boost
    ats = _grow(s, "ats", lv) * boost if s else 100.0 * boost
    adf = _grow(s, "adf", lv) * boost if s else 50.0 * boost
    spd = _grow(s, "spd", lv) * (1.0 + (boost - 1.0) * 0.35) if s else 15.0
    if hp <= 0:
        hp = 1000.0
    if spd <= 0:
        spd = 15.0
    return {
        "1": float(hp), "2": float(hp),
        "3": 100.0, "4": 100.0,
        "5": 0.0,
        "6": float(st), "7": float(de), "8": float(ats),
        "9": float(adf), "10": float(spd),
        "11": 4.0, "12": 10.0, "13": 10.0, "14": 3.0,
        "15": 0.0, "16": 0.0, "17": 0.0, "18": 0.0,
        "19": 0.0, "20": 0.0, "21": 0.0,
        "22": 0.0, "23": 0.0,
        "24": 100.0, "25": 0.0,
        "26": 0.0, "27": 0.0,
        "31": 0.0, "32": 0.0,
        "41": 100.0, "42": 100.0, "43": 100.0, "44": 100.0,
        "45": 100.0, "46": 100.0, "47": 100.0,
        "48": 100.0, "49": 0.0,
        "51": 0.0, "52": 0.0, "53": 0.0, "54": 0.0,
        "55": 0.0, "56": 0.0, "57": 0.0,
    }


def _enemy_role_data(conn, rid, lv, uid, boost=1.0):
    import player_data as PD
    d = PD.role_def(int(rid), None)
    if not d:
        d = {"id": int(rid), "level": int(lv)}
    d = dict(d)
    d.update({
        "uid": str(uid),
        "level": int(lv),
        "faction": 1,
        "appear": True,
        "resume": True,
        "locked": False,
        "crafts": [],
        "default_scraft": 0,
        "attribute": _enemy_attr(int(rid), int(lv), boost),
        "equipment": [0, 0, 0],
        "equipment_lv": [0, 0, 0],
        "equipment_item": {},
        "orbment": [0, 0, 0, 0, 0, 0, 0],
        "quartz": [0, 0, 0, 0, 0, 0, 0],
        "quartz_lv": [0, 0, 0, 0, 0, 0, 0],
    })
    return d


def _role_atk(rid):
    try:
        import os
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "role_battle_info.json")
        with open(path, encoding="utf-8") as f:
            row = json.load(f).get(str(int(rid))) or {}
        return int(row.get("atk") or 0)
    except (OSError, ValueError):
        return 0


def _start_battle(conn, stage, team_idx):
    import battle as B
    st = _st(conn)
    enemy = _ensure_enemies(conn)[max(0, min(_STAGES - 1, int(stage) - 1))]
    st["cur_stage"] = int(stage)
    st["cur_team"] = int(team_idx)
    st["count"] = int(st.get("count") or 0) + 1
    import player_data as PD
    old_deploy = list(PD.deploy_ids(conn))
    u2r = PD.uid_to_role(conn)
    rids = [u2r[u] for u in _team_uids(conn, int(team_idx) - 1) if u in u2r]
    conn.state["conquering_old_deploy"] = old_deploy
    if rids:
        conn.state["deploy"] = rids
    conn.state["conquering_battle"] = True
    conn.state["battle_type"] = 3
    roles = [int(x) for x in (enemy.get("roles") or [])]
    levels = [int(x) for x in (enemy.get("levels") or [])]
    boost = float(enemy.get("boost") or 1.0)
    while len(levels) < len(roles):
        levels.append(1)
    uids = ["conquering-bot-%d-%d" % (int(stage), i + 1)
            for i in range(len(roles))]
    hps = [_enemy_attr(r, lv, boost)["2"] for r, lv in zip(roles, levels)]
    spds = [_enemy_attr(r, lv, boost)["10"] for r, lv in zip(roles, levels)]
    atk_list = [(_role_atk(r) or B.MOB_ATK_SKILL) for r in roles]
    spec = {
        "roles": roles,
        "uids": uids,
        # 客户端 SetBattleRole 会先查 DesignMobGroupRow，必须是真实 id。
        "group": B.MOB_GROUP_ID,
        "lv": 1,
        "spds": spds,
        "hps": hps,
        "atk": atk_list[0] if atk_list else B.MOB_ATK_SKILL,
        "atk_list": atk_list,
        "cls": 0,
        "scene": 0,
        "trigger_id": 0,
        "enemy_art_rate": 0,
        "client_mob_ids": [],
        "total_mob_ids": roles,
        "enemy_roles": [_enemy_role_data(conn, r, lv, u, boost)
                        for r, lv, u in zip(roles, levels, uids)],
    }
    B.run_auto_battle(conn, spec)
    GS.log("> [试炼] 出击 stage=%s team=%s：enemy roles=%s levels=%s score=%s"
           % (stage, team_idx, roles, levels, enemy.get("score")))


def on_battle_end(conn):
    """讨伐战斗结算（battle.push_end_reward 调）。败北/撤退不扣出击数。"""
    st = _st(conn)
    stage = int(st.get("cur_stage") or 1)
    team = int(st.get("cur_team") or 1)
    lost = bool(conn.state.get("battle_lost"))
    old = conn.state.pop("conquering_old_deploy", None)
    if old is not None:
        conn.state["deploy"] = old
    conn.state.pop("conquering_battle", None)
    conn.state.pop("battle_type", None)
    creds = st.setdefault("credit", {})
    if lost:
        GS.log("> [试炼] 败北/撤退：stage=%s team=%s 不扣出击数" % (stage, team))
    else:
        creds[str(team)] = max(0, int(creds.get(str(team), _TEAM_CREDIT)) - 1)
        if stage >= int(st.get("stage") or 0):
            st["stage"] = min(_STAGES, stage)
    conn.push(R.C_CONQUERING, uint32=[[20], [0, stage]],
              uint64=[[0]], strings=[[]])
    conn.push(R.C_CONQUERING, uint32=[[24], [0, int(st.get("reset_credit") or 0)]],
              uint64=[[0]], strings=[[]])
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    GS.log("> [试炼] 结算：stage=%s team=%s lost=%s 队 credit=%s 重置次数=%s"
           % (stage, team, lost, creds.get(str(team)),
              st.get("reset_credit")))


def handle(conn, u32, u64, s32, strs):
    cmd = u32[0][0] if u32 and u32[0] else 0
    rid_req = u64[0][0] if u64 and u64[0] else 0
    arg = u32[1] if len(u32) > 1 and u32[1] else []

    if cmd == 1:                             # Sync
        _ensure_enemies(conn)
        _push_sync(conn, rid_req, 17)
        return

    if cmd == 2:                             # NewRound：重新筛机器人
        st = _st(conn)
        st["seed"] = int(st.get("seed") or 1) + 1
        st["round"] = int(st.get("round") or 1) + 1
        _ensure_enemies(conn, reroll=True)
        _push_sync(conn, rid_req, 18)
        return

    if cmd == 3:                             # BattleStart [stageID, teamIndex]
        stage = int(arg[0]) if len(arg) > 0 else 1
        team = int(arg[1]) if len(arg) > 1 else 1
        st = _st(conn)
        cred = int((st.get("credit") or {}).get(str(team), _TEAM_CREDIT))
        if cred <= 0:
            _reply(conn, 19, rid_req, 1)
            return
        if not (1 <= stage <= _STAGES) or not (1 <= team <= 3):
            _reply(conn, 19, rid_req, 1)
            return
        # 线上安全：不能跳过未通关的关卡直接打高关（否则可领后面关卡的奖励）。
        if SC.ONLINE_RULES and stage > int(st.get("stage") or 0) + 1:
            GS.log("! [试炼] 跳关出击被拒：stage=%s 当前进度=%s"
                   % (stage, st.get("stage")))
            _reply(conn, 19, rid_req, 1)
            return
        # 没有编成记录时不能出击（_team_uids 现在默认空）；
        # 客户端 GetConqueringTeamRolesClone 也读同一份 team_data。
        if not _team_uids(conn, team - 1):
            GS.log("! [试炼] 第 %s 队未编成，拒绝出击" % team)
            _reply(conn, 19, rid_req, 1)
            return
        _reply(conn, 19, rid_req, 0, stage)
        _start_battle(conn, stage, team)
        return

    if cmd == 5:                             # Reward [rewardID]
        rwid = int(arg[0]) if arg else 0
        st = _st(conn)
        enemies = _ensure_enemies(conn)
        gid = 0
        if 1 <= rwid <= len(enemies):
            gid = int(enemies[rwid - 1].get("gift_box") or 0)
        gift_json = '{"currency":{},"item":{},"role":{}}'
        # 线上安全：只能领取**已经通关**的关卡奖励。旧实现只要 rwid 没领过
        # 就发礼盒，改包可以直接把 9 关奖励全领走。
        cleared = int(st.get("stage") or 0)
        if SC.ONLINE_RULES and (rwid < 1 or rwid > cleared):
            GS.log("! [安全] 试炼奖励 %s 未通关（进度 %s）-> 拒绝"
                   % (rwid, cleared))
            conn.push(R.C_CONQUERING, uint32=[[21], [0, rwid, 0]],
                      uint64=[[rid_req]], strings=[[gift_json]])
            return
        if rwid not in (st.get("claimed") or []):
            st.setdefault("claimed", []).append(rwid)
            if gid:
                try:
                    import rewards as RW
                    res = RW.resolve_group(gid)
                    if res:
                        RW.grant_result(conn, res, tag="试炼奖励%s" % gid)
                        gift_json = json.dumps({
                            "currency": {str(k): v
                                         for k, v in (res.get("currency") or {}).items()},
                            "item": {str(k): v
                                     for k, v in (res.get("items") or {}).items()},
                            "role": {str(k): v
                                     for k, v in (res.get("roles") or {}).items()},
                        }, ensure_ascii=False, separators=(",", ":"))
                except Exception as e:
                    GS.log("! [试炼] 奖励发放失败：%s %s"
                           % (type(e).__name__, e))
        conn.push(R.C_CONQUERING, uint32=[[21], [0, rwid, gid]],
                  uint64=[[rid_req]], strings=[[gift_json]])
        return

    if cmd == 6:                             # Restart（消耗一次重置次数）
        st = _st(conn)
        left = int(st.get("reset_credit") or 0)
        if left <= 0:
            _reply(conn, 22, rid_req, 1)
            return
        st["reset_credit"] = left - 1
        st["round"] = int(st.get("round") or 1) + 1
        st["seed"] = int(st.get("seed") or 1) + 1
        st["credit"] = {}
        st["claimed"] = []
        st["stage"] = 0
        st["count"] = 0
        st["roles_status"] = {}
        _ensure_enemies(conn, reroll=True)
        _push_sync(conn, rid_req, 22)
        return

    if cmd == 7:                             # TeamEdit strs=[3×"uid,uid,..."]
        st = _st(conn)
        lists = strs[0] if strs and strs[0] else []
        for i in range(3):
            raw = lists[i] if i < len(lists) else ""
            uids = [u for u in str(raw).split(",") if u]
            # ★ 2026-10-26：空列表也要写入（清空队伍/取消编成），
            #   否则客户端移除角色后服务器仍保留旧 UID → 训练界面继续锁人。
            st.setdefault("teams", {})[str(i + 1)] = uids
        data = {"team_data": {
            str(i + 1): {
                "id": i + 1,
                "credit": int((st.get("credit") or {}).get(str(i + 1), _TEAM_CREDIT)),
                "ori_role_uids": _team_uids(conn, i),
                "cur_role_uids": _team_uids(conn, i),
            } for i in range(3)}}
        conn.push(R.C_CONQUERING, uint32=[[23], [0]],
                  uint64=[[rid_req]],
                  strings=[[json.dumps(data, ensure_ascii=False,
                                       separators=(",", ":"))]])
        try:
            import quests as Q
            Q.persist(conn)
        except Exception:
            pass
        return

    GS.log("! [试炼] 未处理 cmd=%s" % cmd)
