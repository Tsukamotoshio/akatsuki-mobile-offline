# -*- coding: utf-8 -*-
"""飞行船生产：开始 / 到点确认 / 收取 / 一键收取 / 取消 / AP 加速 / AP 直接生产。

存档里的生产线（cab["produce_line"][str(line)]）：
    {"recipe": 配方 id, "count": 批数, "total": 总秒数, "end": 完成时刻（epoch 秒）}
发给客户端时转成 [recipeId, 总秒数, 剩余秒数, 批数]（见 airship.cabin_json）。
时间按墙钟走，离线期间也在走，重新登录同步时就是已经完成。

规则来源：
  * 菜单 = 同种舱室 rank ≤ 当前 rank 各行的 _produce_recipe 组 + 已装设备的 _techRecipe 组
    + 加成类型 12（"研究中配方"）算出的组（客户端 UICabinUtil.GetTotalRecipeOfCabin）
  * 材料 = 配方 _recipe_price × 批数；时间 = 批数 × _recipe_time 分钟，按全船「生产时间缩短」
    加成（类型 13，百分数）缩短
  * 收取：每批按 _recipe_rate 抽一格，得 _recipe_id[格] × _stack[格]（类型 12 / 14 入货币，其余入背包）
  * AP 加速价格 = 客户端 PlayerBonus.GetNowTimeRequireNum：
        ap = ⌊剩余秒 / 总秒 × (recipe_ap × 批数)⌋，剩余不是总数的整倍数时 +1，夹在 [0, recipe_ap × 批数]
    AP 直接生产 = recipe_ap × 批数。体力种类 Action(1)
  * 取消：不退材料（客户端确认框 800118「消費したアイテムは戻りません」）
"""
import json
import random
import time

import airship as A
import airship_bonus as B
import rpc_ids as R

CURRENCY_RECIPE_TYPES = (12, 14)        # 产出是货币（12 ミラ / セピス，14 BC）
COOKING_ORIGINS = (310, 380, 820)       # 調理室 / EX / 船内レストラン
ACTION = 1                              # EnergyType.Action
DONE_TOLERANCE = 3                      # 客户端计时器比服务器快几秒也算完成

C_START, C_HARVEST, C_SKIP, C_CHECK_DONE, C_CANCEL, C_QUICK, C_HARVEST_ALL = 20, 21, 22, 23, 24, 32, 37

now = time.time                         # 测试里替换
rng = random.Random()                   # 测试里换成固定种子

_BY_GROUP = None


def _by_group():
    global _BY_GROUP
    if _BY_GROUP is None:
        _BY_GROUP = {}
        for rid, r in A.data()["recipes"].items():
            _BY_GROUP.setdefault(int(r["group"]), []).append(int(rid))
    return _BY_GROUP


def recipe(rid):
    return A.data()["recipes"].get(str(int(rid)))


def available_ids(conn, cab):
    """这个舱室现在能生产的配方 id 集合。"""
    D = A.data()
    row = A.cabin_row(cab["cabin_id"])
    groups = {int(c["recipe_group"]) for c in D["cabins"].values()
              if int(c["origin"]) == int(row["origin"]) and int(c["rank"]) <= int(row["rank"])
              and int(c["recipe_group"]) > 0}
    for tid in cab.get("tech") or []:
        g = int((D["techs"].get(str(int(tid))) or {}).get("recipe_group") or 0)
        if g:
            groups.add(g)
    for b in B.cabin_bonus(conn, cab):
        if b["type"] == B.RECIPE and b["final"]:
            groups.add(int(b["final"]))
    return {rid for g in groups for rid in _by_group().get(g, [])}


def _scaled(cost, n):
    if cost is None:
        return None
    return {"currency": {t: a * n for t, a in cost["currency"].items()},
            "items": {i: a * n for i, a in cost["items"].items()}}


def total_seconds(conn, rec, count):
    sec = int(count) * int(rec["minutes"]) * 60
    pct = min(90, max(0, B.ship_totals(conn).get(B.PRODUCTION_TIME_DOWN, 0)))
    return max(1, sec * (100 - pct) // 100)


def left_seconds(line):
    return max(0, int(round(float(line["end"]) - now())))


def is_done(line):
    return float(line["end"]) - now() <= DONE_TOLERANCE


def _cabin(conn, slot):
    return A.state(conn)["cabins"].get(str(int(slot)))


def _line_no(conn, cab, line):
    return 1 <= int(line) <= B.produce_line_count(conn, cab)


def _check_start(conn, slot, line, rid, count, need_free):
    cab = _cabin(conn, slot)
    if cab is None:
        return None, None, "舱位 %s 没有舱室" % slot
    if not cab["crew"]:
        return None, None, "舱室无人"
    if A.busy_kind(conn, cab) == A.BHV_EXPEDITION:
        return None, None, "遠征中的舱室不能生产"
    if not _line_no(conn, cab, line):
        return None, None, "没有第 %s 条生产线" % line
    if need_free and (cab.get("produce_line") or {}).get(str(int(line))):
        return None, None, "生产线 %s 正在使用" % line
    rec = recipe(rid)
    if rec is None or int(rid) not in available_ids(conn, cab):
        return None, None, "这个舱室不能生产配方 %s" % rid
    if not 1 <= int(count) <= int(rec["stack_max"]):
        return None, None, "批数 %s 超出范围（上限 %s）" % (count, rec["stack_max"])
    return cab, rec, ""


def start(conn, slot, line, group, rid, count):
    """StartProduce：返回 (剩余秒, 原因)；失败时剩余秒为 None。"""
    cab, rec, why = _check_start(conn, slot, line, rid, count, need_free=True)
    if cab is None:
        return None, why
    if int(rec["group"]) != int(group):
        return None, "配方 %s 不在组 %s" % (rid, group)
    if not A.pay(conn, _scaled(rec["cost"], count)):
        return None, "材料不足"
    total = total_seconds(conn, rec, count)
    cab.setdefault("produce_line", {})[str(int(line))] = {
        "recipe": int(rid), "count": int(count), "total": total, "end": now() + total}
    A._persist(conn)
    A.push_behavior(conn, uids=cab["crew"])
    return total, ""


def check_done(conn, slot, line):
    """CheckProductDone：(完成?, 剩余秒)；没有这条线算失败（None）。"""
    cab = _cabin(conn, slot)
    ln = (cab.get("produce_line") or {}).get(str(int(line))) if cab else None
    if not ln:
        return None, 0
    return is_done(ln), left_seconds(ln)


def _roll(rec, count):
    """每批按概率抽一格，返回 [(格下标, 产出 id, 数量)]。"""
    slots = [(i, o) for i, o in enumerate(rec["out"]) if o["id"] and o["rate"] > 0]
    out = []
    for _ in range(int(count)):
        i, o = rng.choices(slots, weights=[s[1]["rate"] for s in slots])[0]
        out.append((i, int(o["id"]), int(o["stack"])))
    return out


def _grant(conn, rec, results):
    """发放产出，返回发出的 ミラ 总数（成就 9538 用）。"""
    import currency as C
    import items as IT
    mira = 0
    for _i, pid, amount in results:
        if int(rec["type"]) in CURRENCY_RECIPE_TYPES:
            C.grant(conn, pid, amount)
            if pid == 16:
                mira += amount
        else:
            IT.grant(conn, pid, amount)
    return mira


def _payload(results):
    return json.dumps({"production_list": [r[1] for r in results], "indexs": [r[0] for r in results]},
                      separators=(",", ":"))


def _after_harvest(conn, cab, rec, mira):
    A._achv_bump(conn, "cum_cabin_make")
    if int(cab["origin_id"]) in COOKING_ORIGINS and int(rec["type"]) in (1, 15):
        A._achv_bump(conn, "cum_cooking")
    if mira:
        A._achv_bump_n(conn, "cum_airship_income", mira)
    try:
        import achv as Ach
        Ach.on_daily(conn, "d_airship")
    except Exception:
        pass


def harvest(conn, slot, line):
    """HarvestProduct：返回 (结果列表, 原因)；失败时结果为 None。"""
    cab = _cabin(conn, slot)
    ln = (cab.get("produce_line") or {}).get(str(int(line))) if cab else None
    if not ln:
        return None, "生产线 %s 是空的" % line
    if not is_done(ln):
        return None, "还没完成（剩 %s 秒）" % left_seconds(ln)
    rec = recipe(ln["recipe"])
    results = _roll(rec, ln["count"])
    del cab["produce_line"][str(int(line))]
    mira = _grant(conn, rec, results)
    _after_harvest(conn, cab, rec, mira)
    A._persist(conn)
    A.push_behavior(conn, uids=cab["crew"])
    return (results, rec), ""


def harvest_all(conn):
    """HarvestAllProduct：所有已完成的线，返回 ([(slot, line, 格下标, 产出 id)…], 原因)。"""
    entries = []
    for slot, cab in sorted(A.state(conn)["cabins"].items(), key=lambda kv: int(kv[0])):
        for line in sorted(cab.get("produce_line") or {}, key=int):
            ln = cab["produce_line"][line]
            if ln and is_done(ln):
                got, _why = harvest(conn, slot, line)
                entries += [(int(slot), int(line), r[0], r[1]) for r in got[0]]
    return (entries, "") if entries else (None, "没有可收取的产出")


def skip_price(ln):
    rec = recipe(ln["recipe"])
    full = int(rec["ap"]) * int(ln["count"])
    left, total = left_seconds(ln), int(ln["total"])
    price = left / total * full
    if left % total != 0:
        price += 1
    return max(0, min(int(price), full))


def skip(conn, slot, line):
    """SkipProduct：用 AP 立刻完成。返回 (ok, 原因)。"""
    import energy as EN
    cab = _cabin(conn, slot)
    ln = (cab.get("produce_line") or {}).get(str(int(line))) if cab else None
    if not ln:
        return False, "生产线 %s 是空的" % line
    price = skip_price(ln)
    if EN.get(conn, ACTION) < price:
        return False, "AP 不足（要 %s）" % price
    EN.spend(conn, ACTION, price)
    ln["end"] = now()
    A._persist(conn)
    return True, ""


def quick(conn, slot, line, rid, count):
    """QuickProduce：材料 + AP 当场出货。返回 ((结果, 配方), 原因)。"""
    import energy as EN
    cab, rec, why = _check_start(conn, slot, line, rid, count, need_free=False)
    if cab is None:
        return None, why
    ap = int(rec["ap"]) * int(count)
    if EN.get(conn, ACTION) < ap:
        return None, "AP 不足（要 %s）" % ap
    if not A.pay(conn, _scaled(rec["cost"], count)):
        return None, "材料不足"
    EN.spend(conn, ACTION, ap)
    results = _roll(rec, count)
    _after_harvest(conn, cab, rec, _grant(conn, rec, results))
    A._persist(conn)
    return (results, rec), ""


def cancel(conn, slot, line):
    """CancelProduct：直接清掉，不退材料。"""
    cab = _cabin(conn, slot)
    if not cab or not (cab.get("produce_line") or {}).get(str(int(line))):
        return False, "生产线 %s 是空的" % line
    del cab["produce_line"][str(int(line))]
    A._persist(conn)
    A.push_behavior(conn, uids=cab["crew"])
    return True, ""


def handle(conn, cmd, args):
    """分发 304 / 320 / 336 / 352 / 368 / 400 / 560。"""
    a = (list(args) + [0] * 5)[:5]
    if cmd == 304:                      # StartProduce [slot, line, group, recipeId, count]
        left, why = start(conn, a[0], a[1], a[2], a[3], a[4])
        A._reply(conn, C_START, left is not None, [a[0], a[1], a[3], left or 0, a[4]])
        A._log("> [飞行船] 生产 舱位 %s 线 %s 配方 %s ×%s %s" % (a[0], a[1], a[3], a[4], "开始" if left is not None else "失败：" + why))
    elif cmd == 320:                    # HarvestProduct [slot, line]
        got, why = harvest(conn, a[0], a[1])
        A._reply(conn, C_HARVEST, got is not None, [a[0], a[1]], [_payload(got[0])] if got else [])
        A._log("> [飞行船] 收取 舱位 %s 线 %s %s" % (a[0], a[1], "成功" if got else "失败：" + why))
    elif cmd == 560:                    # HarvestAllProduct
        entries, why = harvest_all(conn)
        A._reply(conn, C_HARVEST_ALL, entries is not None, [],
                 [json.dumps({"all_product": [list(e) for e in entries]}, separators=(",", ":"))] if entries else [])
        A._log("> [飞行船] 一键收取 %s" % ("%d 批" % len(entries) if entries else "失败：" + why))
    elif cmd == 336:                    # SkipProduct [slot, line]
        ok, why = skip(conn, a[0], a[1])
        A._reply(conn, C_SKIP, ok, [])
        if ok:                          # 客户端 22 只派发事件，完成状态要另外告知
            conn.push(R.C_AIRSHIP, uint32=[[C_CHECK_DONE], [1]], strings=[[]])
        A._log("> [飞行船] AP 加速 舱位 %s 线 %s %s" % (a[0], a[1], "成功" if ok else "失败：" + why))
    elif cmd == 352:                    # CheckProductDone [slot, line]：客户端倒计时到 0 时自动发
        done, left = check_done(conn, a[0], a[1])
        if done:
            conn.push(R.C_AIRSHIP, uint32=[[C_CHECK_DONE], [1]], strings=[[]])
        elif done is not None:
            conn.push(R.C_AIRSHIP, uint32=[[C_CHECK_DONE], [0, int(a[0]), int(a[1]), left]], strings=[[]])
    elif cmd == 368:                    # CancelProduct [slot, line]
        ok, why = cancel(conn, a[0], a[1])
        A._reply(conn, C_CANCEL, ok, [a[0], a[1]])
        A._log("> [飞行船] 取消生产 舱位 %s 线 %s %s" % (a[0], a[1], "成功" if ok else "失败：" + why))
    elif cmd == 400:                    # QuickProduce [slot, line, recipeId, count]
        got, why = quick(conn, a[0], a[1], a[2], a[3])
        A._reply(conn, C_QUICK, got is not None, [a[2]], [_payload(got[0])] if got else [])
        A._log("> [飞行船] AP 直接生产 舱位 %s 配方 %s ×%s %s" % (a[0], a[2], a[3], "成功" if got else "失败：" + why))
