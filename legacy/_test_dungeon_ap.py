# -*- coding: utf-8 -*-
"""进本 AP 改到「客户端回 18（楼层建好）」才扣（2026-11-02 用户第 2 条）。

在线版实锤：地下空间A区画-究极-2（section 5012，AP 45）点两次都没进去，
体力 101→56→11。旧版 S_ENTER 就扣；客户端一直不回 ReplyGameStart(18)
（加载失败/卡住）时，玩家重点出击 → 每点一次扣一次。

A1 S_ENTER 只登记 pending，不扣 AP
A2 同一 floor_key 重复 S_ENTER 不重复登记/扣费
A3 cmd18 楼层建好 → 只扣一次（15）
A4 重复 cmd18 不再扣
A5 已扣后同 key 再 S_ENTER + cmd18 → 仍不扣（重连/重进只重发 256）
A6 push_exit 清标记 → 新一局重新扣
A7 entry_allowed 仍先查 AP：44 < 45 拒绝，45 放行
A8 重连（有 paid_key、无 pending）再回 18 不补扣
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import design as D  # noqa: E402
import dungeon as DU  # noqa: E402
import energy as E  # noqa: E402
import explore_unlock as EU  # noqa: E402
import quests as Q  # noqa: E402
import server_config as SC  # noqa: E402

Q.persist = lambda conn: None
DU.schedule_gate_push = lambda conn, delay: None   # 测试里不起定时器


class FakeConn:
    def __init__(self, state=None):
        self.state = state if state is not None else {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((module, uint32, sint32, strings))


def new_conn(ap=100, section=5001, inst=25):
    return FakeConn({
        "dungeon_section": section, "dungeon_instance": inst,
        "dgn_cleared": [section], "deploy": [201], "roles_owned": [201],
        "currencies": {}, "items": {}, "quests": {},
        "energies": {"1": ap},
    })


def enter(c, inst=25, sec=5001):
    DU.handler(c, [[DU.S_ENTER], [inst, sec]], [[]])


def ready(c):
    DU.handler(c, [[DU.S_REPLY_GAME_START], []], [[]])


def ap(c):
    return E.get(c, 1)


FAIL = []


def chk(ok, msg):
    print(("PASS " if ok else "FAIL ") + msg)
    if not ok:
        FAIL.append(msg)


AP5001 = int((D.section(5001) or {}).get("_ap_ticket") or 0)
assert AP5001 > 0
KEY = "25:5001"

# ---- A1：S_ENTER 不扣，只登记 -------------------------------------------
c = new_conn(100)
enter(c)
chk(ap(c) == 100, "A1 S_ENTER 不扣 AP：%s" % ap(c))
pend = c.state.get("dungeon_ap_pending") or {}
chk(pend.get("key") == KEY and int(pend.get("ap") or 0) == AP5001,
    "A1 登记 pending：%s" % pend)

# ---- A2：重复 S_ENTER 不重复登记 -----------------------------------------
enter(c)
pend2 = c.state.get("dungeon_ap_pending") or {}
chk(ap(c) == 100 and pend2 == pend, "A2 重复 S_ENTER 不重复扣/不改登记")
chk(sum(1 for p in c.pushes if p[0] == __import__("rpc_ids").C_DUNGEON
        and p[2] and p[2][0] and p[2][0][0] == DU.C_ENTER) == 2,
    "A2 每次 S_ENTER 都重发 256（客户端重试靠它）")

# ---- A3：cmd18 才扣一次 ---------------------------------------------------
ready(c)
chk(ap(c) == 100 - AP5001, "A3 18 扣 AP %s：%s" % (AP5001, ap(c)))
chk(c.state.get("dungeon_ap_paid_key") == KEY,
    "A3 记 paid_key：%s" % c.state.get("dungeon_ap_paid_key"))
chk("dungeon_ap_pending" not in c.state, "A3 pending 已清")

# ---- A4：重复 cmd18 不再扣 -----------------------------------------------
ready(c)
chk(ap(c) == 100 - AP5001, "A4 重复 18 不再扣：%s" % ap(c))

# ---- A5：已扣后同 key 再进（重连/重进）→ 不扣 ---------------------------
enter(c)
chk(ap(c) == 100 - AP5001, "A5 同 key 再 S_ENTER 不扣：%s" % ap(c))
ready(c)
chk(ap(c) == 100 - AP5001, "A5 同 key 再 18 仍不扣：%s" % ap(c))
chk("dungeon_ap_pending" not in c.state, "A5 没有留下 pending")

# ---- A6：离本清标记 → 新一局重新扣 ---------------------------------------
DU.push_exit(c)
chk("dungeon_ap_paid_key" not in c.state, "A6 push_exit 清 paid_key")
c.state["dungeon_instance"] = 25
c.state["dungeon_section"] = 5001
enter(c)
chk(ap(c) == 100 - AP5001, "A6 新一局 S_ENTER 仍不扣：%s" % ap(c))
ready(c)
chk(ap(c) == 100 - 2 * AP5001, "A6 新一局 18 再扣 %s：%s"
    % (AP5001, ap(c)))

# ---- A7：entry_allowed 仍然先查 AP --------------------------------------
_old_rules = SC.ONLINE_RULES
_old_en = EU.section_enabled
SC.ONLINE_RULES = True
EU.section_enabled = lambda conn, sec: True
try:
    AP5012 = int((D.section(5012) or {}).get("_ap_ticket") or 0)
    c7 = FakeConn({"energies": {"1": AP5012 - 1}})
    ok7, why7 = DU.entry_allowed(c7, 25, 5012)
    chk(not ok7 and "AP" in why7, "A7 44<45 拒绝：%s" % why7)
    c7.state["energies"]["1"] = AP5012
    ok7b, why7b = DU.entry_allowed(c7, 25, 5012)
    chk(ok7b, "A7 45>=45 放行：%s" % why7b)
finally:
    SC.ONLINE_RULES = _old_rules
    EU.section_enabled = _old_en

# ---- A8：重连（paid_key 已恢复、无 pending）再回 18 不补扣 --------------
c8 = FakeConn({"dungeon_instance": 25, "dungeon_section": 5001,
               "dungeon_floor_key": KEY, "dungeon_ap_paid_key": KEY,
               "energies": {"1": 55}})
ready(c8)
chk(ap(c8) == 55, "A8 重连再回 18 不补扣：%s" % ap(c8))

# ---- A9：paid_key 进存档白名单 -------------------------------------------
chk("dungeon_ap_paid_key" in Q.SAVE_KEYS, "A9 SAVE_KEYS 含 dungeon_ap_paid_key")

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
