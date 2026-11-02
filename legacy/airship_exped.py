# -*- coding: utf-8 -*-
"""飞行船遠征（PlayerExpedition）：许可列表 / 派遣 / 召回 / 结算。

wire（反编译 Game.Player.Expedition 考证，详见 docs/protocol/20-airship.md）：
    上行 PlayerExpeditionServerCmd：sync 272、start 273 [slot, eid, useMira, useItem]、
         get 275 [slot]、cancel 276 [slot]、list 277 [worldId]、allList 278
    下行 conn.push(R.C_EXPEDITION, uint32=[[cmd], [...]], strings=[[...]])：
         sync 528、start 529、get 531、cancel 532、list 533、allList 534、error 65535

存档 conn.state["airship"]["expeditions"] = {str(舱位): {eid, start, end, members, luck, level, rate}}。
遠征的 key 是**遠征準備室所在的舱位**，成员就是该舱的船员（上行不带成员）。
舱室里有活动遠征时 airship.busy_kind() 报 15，船员不能换。

规则来源：
  * 能派遣哪些：探索地（section）的评价是 S（客户端在评价第一次变 S 时自己把对应遠征加进许可表，
    服务器 list / allList 给出当前值，同 dungeon.rank_of 的口径）
  * 费用：可选的"多付"——useMira 付 _costMira[0] 得运 +[1]，useItem 付 _costItem 的 (物品, 数量) 得运 +[2]
  * 不在表里、**我们自定**（原版服务器逻辑已经没了，参数是下面的常量）：
      战力 = 成员战斗评价（max + 其余 10%，同 RoleUtil.GetTeamScore）+ 舱室"遠征Lv"加成
      达成率 = min(100, 战力 × 100 / 推荐战力 + 舱室"遠征成功"加成)
      运 = 多付的运 + 舱室"遠征运"加成（成员自身的运没有数据，按 0）
      大成功概率 = min(100, 运)%，大成功时掉落翻倍
      掉落：_dropID 的 itemdrop 每一格独立按达成率出货（100% 全出）；固定产出 _getID × _getCount 必出
        （_getLimit 含义不明，忽略）
      每个成员得 _getExp 经验
  * 召回：不发任何产出、不退费（wiki 评论：「一部物資が失われる」）
"""
import json
import random
import time

import airship as A
import airship_bonus as B
import rpc_ids as R

EXPEDITION_ORIGINS = (410, 420, 430)    # 第一 / 第二 / 第三遠征準備室
MAX_MEMBERS = 4

C_SYNC, C_START, C_GET, C_CANCEL, C_LIST, C_ALL_LIST, C_ERROR = 528, 529, 531, 532, 533, 534, 65535

now = time.time                         # 测试里替换
rng = random.Random()


def _store(conn):
    return A.state(conn).setdefault("expeditions", {})


def row(eid):
    return A.data()["expeditions"].get(str(int(eid)))


def permitted_ids(conn, world=None):
    """可派遣的遠征 id（所属探索地评价 S），可按地区过滤。"""
    import dungeon as DG
    out = []
    for eid, r in sorted(A.data()["expeditions"].items(), key=lambda kv: int(kv[0])):
        if world is not None and int(r["world"]) != int(world):
            continue
        if DG.rank_of(conn, r["section"]) == "S":
            out.append(int(eid))
    return out


def _json(e):
    left = max(0, int(round(float(e["end"]) - now())))
    return {"eid": int(e["eid"]), "left_time": left, "luck_v": int(e["luck"]),
            "level_v": int(e["level"]), "members": {u: True for u in e["members"]}}


def sync_json(conn):
    ex = _store(conn)
    if not ex:
        return "[]"
    return json.dumps({k: _json(v) for k, v in ex.items()}, ensure_ascii=False, separators=(",", ":"))


def push_sync(conn):
    conn.push(R.C_EXPEDITION, uint32=[[C_SYNC], []], strings=[[sync_json(conn)]])


def _fail(conn, code, msg):
    conn.push(R.C_EXPEDITION, uint32=[[C_ERROR], [int(code)]], strings=[[msg]])


def team_power(conn, uids):
    scores = sorted((int(B.role_params(conn, u)[15]) for u in uids), reverse=True)
    return (scores[0] + sum(scores[1:]) // 10) if scores else 0


def start(conn, slot, eid, use_mira, use_item):
    """StartProduce 的遠征版。返回 (遠征 dict, 原因)。"""
    cab = A.state(conn)["cabins"].get(str(int(slot)))
    if cab is None or int(cab["origin_id"]) not in EXPEDITION_ORIGINS:
        return None, "舱位 %s 不是遠征準備室" % slot
    if _store(conn).get(str(int(slot))):
        return None, "这个遠征準備室已经有遠征"
    members = list(cab["crew"])
    if not 1 <= len(members) <= MAX_MEMBERS:
        return None, "遠征需要 1–%d 个船员" % MAX_MEMBERS
    r = row(eid)
    if r is None or int(eid) not in permitted_ids(conn):
        return None, "遠征 %s 还不能派遣" % eid
    if int(A.state(conn)["rank"]) < int(r["ship_rank"]):
        return None, "船等级不足"
    if any(A.crew_slot_of(conn, u) != int(slot) for u in members):
        return None, "成员状态不一致"
    luck = 0
    cost = {"currency": {}, "items": {}}
    if use_mira and len(r["mira"]) >= 2 and r["mira"][0]:
        cost["currency"]["16"] = int(r["mira"][0])
        luck += int(r["mira"][1])
    if use_item and len(r["item"]) >= 3 and r["item"][0]:
        cost["items"][str(r["item"][0])] = int(r["item"][1])
        luck += int(r["item"][2])
    if not A.pay(conn, cost):
        return None, "费用不足"
    bonus = {b["type"]: b["final"] for b in B.cabin_bonus(conn, cab)}
    level = team_power(conn, members) + bonus.get(B.EXP_LEVEL, 0)
    rate = min(100, level * 100 // max(1, int(r["section_lv"])) + bonus.get(B.EXP_SUCCESS, 0))
    e = {"eid": int(eid), "start": now(), "end": now() + int(r["minutes"]) * 60, "members": members,
         "luck": luck + bonus.get(B.EXP_LUCK, 0), "level": level, "rate": rate}
    _store(conn)[str(int(slot))] = e
    A._persist(conn)
    A.push_behavior(conn, uids=members)
    A._achv_bump(conn, "cum_expedition")                # 9529 / 9534
    return e, ""


def claim(conn, slot):
    """get：返回 (None, 剩余秒) 未回来；((e, 大成功, 固定, 掉落), 0) 已结算；(None, -1) 没有遠征。"""
    e = _store(conn).get(str(int(slot)))
    if not e:
        return None, -1
    left = int(round(float(e["end"]) - now()))
    if left > 0:
        return None, left
    r = row(e["eid"])
    big = rng.random() * 100 < min(100, int(e["luck"]))
    mult = 2 if big else 1
    fixed = [[int(i), int(n)] for i, n, _lim in r["gets"] if i]
    drops = []
    pool = _drop_entries(r["drop"])
    for pid, amount in pool:
        if e["rate"] >= 100 or rng.random() * 100 < e["rate"]:
            drops.append([pid, amount * mult])
    # 先把遠征从账本里拿掉再发奖励：IT.grant 每次都会落盘，中途停服时
    # 存档里已没有这次遠征，重启后不会再领一次
    del _store(conn)[str(int(slot))]
    A._persist(conn)
    import items as IT
    for pid, n in fixed + drops:
        IT.grant(conn, pid, n)
    import rewards as RW
    import player_data as PD
    idx = PD.uid_index(conn)
    for u in e["members"]:
        ent = idx.get(u)
        if ent:
            RW.add_role_exp(conn, int(ent[0]), int(r["exp"]), u)
    A._persist(conn)
    A.push_behavior(conn, uids=e["members"])
    try:
        import achv as Ach
        Ach.on_daily(conn, "d_expedition")
    except Exception:
        pass
    return (e, big, fixed, drops), 0


def _drop_entries(drop_id):
    """itemdrop 行的 (物品 id, 数量) 列表（只取类型 2 的物品格）。"""
    try:
        import design as D
        row_ = D.table("itemdrop").get(str(int(drop_id))) or {}
    except Exception:
        return []
    out = []
    for t, i, a in zip(row_.get("_type") or [], row_.get("_item") or [], row_.get("_amount") or []):
        if int(t) == 2 and int(i) and int(a):
            out.append((int(i), int(a)))
    return out


def cancel(conn, slot):
    e = _store(conn).get(str(int(slot)))
    if not e:
        return False, "舱位 %s 没有遠征" % slot
    del _store(conn)[str(int(slot))]
    A._persist(conn)
    A.push_behavior(conn, uids=e["members"])
    return True, ""


def handle(conn, u32, u64, s32, strs):
    cmd = u32[0][0] if u32 and u32[0] else 0
    args = [int(x) for x in (u32[1] if len(u32) > 1 and u32[1] else [])]
    a = (args + [0, 0, 0, 0])[:4]
    if cmd == 272:                      # sync
        push_sync(conn)
    elif cmd == 273:                    # start
        e, why = start(conn, a[0], a[1], a[2], a[3])
        if e:
            conn.push(R.C_EXPEDITION, uint32=[[C_START], [a[0]]],
                      strings=[[json.dumps(_json(e), ensure_ascii=False, separators=(",", ":"))]])
        else:
            _fail(conn, 1, why)
        A._log("> [遠征] 舱位 %s 派遣 %s %s" % (a[0], a[1], "成功" if e else "失败：" + why))
    elif cmd == 275:                    # get
        got, left = claim(conn, a[0])
        if got:
            e, big, fixed, drops = got
            fx = (fixed + [[0, 0], [0, 0]])[:2]
            ints = [e["eid"], e["level"], e["luck"], e["rate"], int(row(e["eid"])["exp"]), 1 if big else 0,
                    fx[0][0], fx[0][1], fx[1][0], fx[1][1]] + [x for d in drops for x in d]
            conn.push(R.C_EXPEDITION, uint32=[[C_GET], ints], strings=[[str(int(a[0]))]])
        elif left > 0:
            conn.push(R.C_EXPEDITION, uint32=[[C_GET], [left]], strings=[[str(int(a[0]))]])
        else:
            _fail(conn, 2, "舱位 %s 没有遠征" % a[0])
        A._log("> [遠征] 舱位 %s 领取 %s" % (a[0], "成功" if got else "未回来 %s 秒" % left if left > 0 else "失败"))
    elif cmd == 276:                    # cancel
        ok, why = cancel(conn, a[0])
        if ok:
            conn.push(R.C_EXPEDITION, uint32=[[C_CANCEL], [a[0]]], strings=[[]])
        else:
            _fail(conn, 3, why)
        A._log("> [遠征] 舱位 %s 召回 %s" % (a[0], "成功" if ok else "失败：" + why))
    elif cmd == 277:                    # list [world]
        conn.push(R.C_EXPEDITION, uint32=[[C_LIST], permitted_ids(conn, a[0])], strings=[[str(a[0])]])
    elif cmd == 278:                    # allList
        worlds = sorted({int(r["world"]) for r in A.data()["expeditions"].values()})
        conn.push(R.C_EXPEDITION, uint32=[[C_ALL_LIST], worlds],
                  strings=[[json.dumps(permitted_ids(conn, w), separators=(",", ":")) for w in worlds]])
    else:
        A._log("! [遠征] 未实装的命令 %s %s" % (cmd, args))
