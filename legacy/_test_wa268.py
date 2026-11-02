# -*- coding: utf-8 -*-
"""wa268 自测：156 六店铺 AVG 串行 + A 区画实例列表主动刷新。"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ["AKATSUKI_NO_AT_BONUS"] = "1"
import design as D  # noqa: E402
import dungeon as DU  # noqa: E402
import quests as Q  # noqa: E402

Q.persist = lambda conn: None
fails = []


def chk(name, cond, detail=""):
    print("%-4s %-58s %s" % (name, "PASS" if cond else "FAIL", detail))
    if not cond:
        fails.append(name)


class C:
    def __init__(self, state):
        self.state = state
        self.pushes = []
        self.addr = "test"

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def qrow(qid, status=3, done_step=0, pending=1):
    return {"id": qid, "status": status, "completed_step": done_step,
            "pending_step": pending, "pending_step_data": {}}


def make_conn():
    # 156 第2步现在是 completed=2 窗口（无 pending）
    st = {"quests": {"156": qrow(156, 3, 2, 0)}, "player_lv": 30,
          "dgn_cleared": [], "fired_interact_triggers": []}
    for sq in Q.Q156_SHOPS:
        st["quests"][str(sq)] = qrow(sq, 3, 0, 1)
    return C(st)


# 避免真实 AVG 推送 / 8 秒闸门定时器
_scenes = []
D.fire_scene = lambda conn, tid, **kw: (_scenes.append(int(tid)),
                                        conn.pushes.append(("scene", int(tid))),
                                        True)[-1]

# ---- 1) 点第一家：只进入等待，不立刻 complete；第二家点击被忽略 ----------
c = make_conn()
Q._q156_shop_click(c, 25101, 115603)
chk("1 25101 not done yet", not Q.done(c, 25101), c.state["quests"]["25101"])
chk("1 wait=q25101", int((c.state.get("q156_shop_wait") or {}).get("qid") or 0)
    == 25101, c.state.get("q156_shop_wait"))
chk("1 AVG fired", 115632 in _scenes, _scenes[-3:])
Q._q156_shop_click(c, 25102, 115604)
chk("1 second click ignored", not Q.done(c, 25102)
    and int((c.state.get("q156_shop_wait") or {}).get("qid") or 0) == 25101,
    c.state.get("q156_shop_wait"))

# ---- 2) AVG 尾回来：收 25101；156 仍停 step2 ------------------------------
Q.q156_on_shop_avg_tail(c, 115646)
chk("2 25101 done by tail", Q.done(c, 25101), c.state["quests"]["25101"])
chk("2 wait cleared", not c.state.get("q156_shop_wait"))
chk("2 156 still step2 window",
    Q.pending_of(c, 156) == 0 and Q.completed_of(c, 156) == 2,
    c.state["quests"]["156"])

# ---- 3) 六家逐店 → 六条尾 → 才进 step3 + 播 22115 --------------------------
pairs = list(zip(Q.Q156_SHOPS[1:], [115647, 115648, 115649, 115650, 115651]))
for sq, tail in pairs:
    Q._q156_shop_click(c, sq, 115603)
    Q.q156_on_shop_avg_tail(c, tail)
chk("3 all six done", all(Q.done(c, s) for s in Q.Q156_SHOPS),
    {s: Q.done(c, s) for s in Q.Q156_SHOPS})
chk("3 156 -> step3", Q.pending_of(c, 156) == 3, c.state["quests"]["156"])
chk("3 final AVG queued", 115663 in c.state.get("fired_interact_triggers") or
    115663 in _scenes, c.state.get("fired_interact_triggers"))

# ---- 4) 超时兜底：wait 过期后下一击先把上一家收掉 --------------------------
c2 = make_conn()
Q._q156_shop_click(c2, 25101, 115603)
c2.state["q156_shop_wait"]["ts"] = 0
Q._q156_shop_click(c2, 25102, 115604)
chk("4 timeout completes 25101", Q.done(c2, 25101),
    c2.state["quests"]["25101"])
chk("4 next shop waits", int((c2.state.get("q156_shop_wait") or {}).get("qid")
                            or 0) == 25102,
    c2.state.get("q156_shop_wait"))

# ---- 5) A 区画主动推列表：5007 enable=True，5008 仍锁 ----------------------
c3 = C({"quests": {"106": qrow(106, 4, 4, 0)}, "player_lv": 30,
        "dgn_cleared": []})
ok = DU.push_instance_list_all(c3, 12)
chk("5 push ok", ok is True)
raw = c3.pushes[-1][3][0][0]
arr = json.loads(raw)
en = {int(x["1"]): bool(x["8"]) for x in arr}
chk("5 A-zone 5007 enabled", en.get(5007) is True, en)
chk("5 A-zone 5008 locked", en.get(5008) is False, en)
chk("5 A-zone 18 rows", len(arr) == 18, len(arr))

# ---- 6) 156 步1：客户端通用尾 115627 必须清掉场景守卫 ---------------------
c4 = C({"quest_scene_guard": {
    "156": {"step": 1, "ts": 1.0, "tid": 115626, "avg": 12102}}})
Q.clear_scene_guard_for_trigger(c4, 999999)
chk("6 unrelated trigger keeps guard", bool(c4.state.get("quest_scene_guard")),
    c4.state.get("quest_scene_guard"))
Q.clear_scene_guard_for_trigger(c4, 115627)
chk("6 115627 clears 156 s1 guard",
    not (c4.state.get("quest_scene_guard") or {}).get("156"),
    c4.state.get("quest_scene_guard"))

# ---- 7) 旧版 reset 遗留：156 step2 + 六子任务全 done -> 自动重开六店铺 ------
c5 = make_conn()
for sq in Q.Q156_SHOPS:
    c5.state["quests"][str(sq)] = qrow(sq, 4, 2, 0)
c5.state["fired_interact_triggers"] = [115632, 115634, 115663,
                                       115646, 115647]
Q.q156_ensure_shops(c5)
chk("7 all six reopened", all(Q.started(c5, s) and
                              Q.completed_of(c5, s) == 0
                              for s in Q.Q156_SHOPS),
    {s: c5.state["quests"].get(str(s)) for s in Q.Q156_SHOPS})
chk("7 shop AVG fired flags cleared",
    not ({115632, 115634, 115663, 115646, 115647}
         & set(c5.state.get("fired_interact_triggers") or [])),
    c5.state.get("fired_interact_triggers"))
Q._q156_shop_click(c5, 25101, 115603)
chk("7 replay can fire AVG again",
    int((c5.state.get("q156_shop_wait") or {}).get("qid") or 0) == 25101,
    c5.state.get("q156_shop_wait"))

# ---- 8) reset_quest(156) 连带清子任务 + 517 -------------------------------
c6 = make_conn()
for sq in Q.Q156_SHOPS:
    c6.state["quests"][str(sq)] = qrow(sq, 4, 2, 0)
c6.state["fired_interact_triggers"] = [115632, 115663]
Q.reset_quest(c6, 156)
chk("8 parent+children removed",
    all(str(s) not in (c6.state.get("quests") or {})
        for s in (156,) + Q.Q156_SHOPS),
    list(c6.state.get("quests") or {}))
resets = []
for _m, u32, _s32, _strs in c6.pushes:
    if u32 and u32[0] and u32[0][0] == 517:
        resets.extend(u32[1] if len(u32) > 1 else [])
chk("8 517 for 156 + six shops",
    set([156] + list(Q.Q156_SHOPS)).issubset(set(resets)), sorted(set(resets)))
chk("8 shop AVG flags cleared", 115632 not in
    (c6.state.get("fired_interact_triggers") or []),
    c6.state.get("fired_interact_triggers"))

print()
print("ALL OK" if not fails else "FAILS: %s" % fails)
sys.exit(0 if not fails else 1)
