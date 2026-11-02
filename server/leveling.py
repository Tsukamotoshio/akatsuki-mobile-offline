"""玩家等级 / 经验系统（LevelType.Player = 1）。

数据：
  level 表 id=1 = 玩家等级档（lvMax=110，曲线 = level_ival 1..110）
  level_curve.json = 每级升到下一级所需 XP（build_level_curve.py 生成）

状态（conn.state，随 quests 存档）：
  player_lv / player_xp

起步等级：
  DEV_START_LEVEL = 1 —— 2026-10-10 晚恢复自然成长：任务奖励的经验已是真源
  （101 的 exp100 实测入账）。旧值 50 是开发期为过等级门槛的临时值，副作用：
  出击编成面板底部 4 个栏位（レベル10/12/14/16解除）全部显示为已开放——
  用户对照视频确认为 bug。临时提级请用 gm_now.txt: lv <N> / exp <N>。

经验来源（逐项接）：
  * 任务奖励 _aLevelXp 里 type==1 的项 -> add_xp()（design.exec_trigger 调用）
  * （待接）战斗胜利、委托等
"""
import json
import os

import rpc_ids as R

CURVE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "level_curve.json")

DEV_START_LEVEL = 1
LV_MAX = 110

_CURVE = None


def curve():
    global _CURVE
    if _CURVE is None:
        try:
            with open(CURVE_PATH, encoding="utf-8") as f:
                _CURVE = {int(k): int(v) for k, v in json.load(f).items()}
        except (OSError, ValueError):
            _CURVE = {}
    return _CURVE


def level_of(conn):
    return int(conn.state.get("player_lv") or DEV_START_LEVEL)


def xp_of(conn):
    return int(conn.state.get("player_xp") or 0)


def need_xp(lv):
    return curve().get(int(lv), 999999999)


def add_xp(conn, amount):
    """加经验。返回升级次数（xp 满自动升，到 LV_MAX 停止累计）。"""
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return 0
    if amount <= 0:
        return 0
    lv = level_of(conn)
    xp = xp_of(conn) + amount
    ups = 0
    while lv < LV_MAX and xp >= need_xp(lv):
        xp -= need_xp(lv)
        lv += 1
        ups += 1
    conn.state["player_lv"] = lv
    conn.state["player_xp"] = xp
    if ups:
        _log("> [等级] 升到 Lv%d（剩余经验 %d/%d）"
             % (lv, xp, need_xp(lv)))
        # 分隊升级效果：客户端自动弹「AP 全回復、MAX AP アップ！」通知
        # （panel_rewardnotifier/_rewardnotifier5，由 Level 事件触发），
        # 但 AP 数值是服务器的事——不回满+抬上限，HUD 不动 = bug。
        try:
            import energy as E
            E.raise_cap_and_fill(conn, ups)
        except Exception:
            pass
        # 「レベル達成」系列成就（用户报"达成2级但成就未完成"）：
        # 2..N 全部补授（幂等），入待播队列 → 客户端 poll 到弹「実績達成」。
        try:
            import achv as A
            A.sync_level(conn)
            # 新人訓練 9510/9530/9541/9550（分隊 Lv7/12/18/20）+ 全表进度
            A.sync_tutorial(conn)
            A.sync_progress(conn)
        except Exception:
            pass
    return ups


def push(conn):
    """把等级状态推给客户端（复用 h_level 的 512 DataSegment 两包）。"""
    try:
        import handlers as H
        H.push_level_sync(conn)
    except Exception:
        pass


def push_update(conn):
    """以 Update(513) 增量推送玩家等级（单条 Level json，不用 DataSegment）。

    客户端 HandleUpdateCmd：反序列化 Level -> SetLevel -> 派发事件 2（顶部
    经验条刷新）-> Lv 变化时 OnConditionChanged(CheckLevelLv)、Xp 变化时
    CheckLevelXp —— 等级类解锁条件会当场重评估（实测 2026-10-10）。
    uid 必须与 sync 时一致（客户端 HasLevel 校验）；
    JSON 字段名 = Level 的 JsonProperty：id/type/uid/lv/xp。
    """
    try:
        import handlers as H
        import rpc_ids as R
    except Exception:
        return
    obj = {"id": 1, "type": 1, "uid": H.PLAYER_LV_UID,
           "lv": level_of(conn), "xp": xp_of(conn)}
    try:
        conn.push(R.C_LEVEL, uint32=[[513], []],
                  strings=[[json.dumps(obj, ensure_ascii=False,
                                       separators=(",", ":"))]])
    except Exception:
        pass


def grant(conn, amount):
    """GM/奖励入口：加经验 -> 推 513 -> 落盘。返回升级次数。"""
    ups = add_xp(conn, amount)
    push_update(conn)
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    return ups


def set_level(conn, lv, xp=0):
    """直接设定玩家等级（GM 用）：改状态 -> 推 513 -> 落盘。"""
    lv = max(1, min(LV_MAX, int(lv)))
    conn.state["player_lv"] = lv
    conn.state["player_xp"] = int(xp or 0)
    push_update(conn)
    try:
        import achv as A
        A.sync_level(conn)
    except Exception:
        pass
    try:
        import quests as Q
        Q.persist(conn)
    except Exception:
        pass
    return lv


def _log(msg):
    try:
        import game_server as GS
        GS.log(msg)
    except Exception:
        pass


def grant_from_types(conn, types, vals):
    """任务奖励的 _aLevelXpTypes/_aLevelXpVals（3 个槽）——type==1 的项进玩家等级。

    其它 type（16=Bracer 等）暂不实现，返回给调用方记录。
    """
    ups = 0
    skipped = []
    n = max(len(types or []), len(vals or []))
    for i in range(n):
        t = int((types[i] if i < len(types or []) else 0) or 0)
        v = int((vals[i] if i < len(vals or []) else 0) or 0)
        if not v:
            continue
        if t == 1:
            ups += add_xp(conn, v)
        else:
            skipped.append((t, v))
    return ups, skipped
