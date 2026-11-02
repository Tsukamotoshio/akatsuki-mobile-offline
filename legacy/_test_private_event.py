# -*- coding: utf-8 -*-
"""好友共斗（私设活动副本 + 邮件邀请）服务端测试（2026-10-31）。

覆盖：
  P1 开房：扣挑戦状、生成 eventKey、邀请邮件 format=31
  P2 私人列表 JSON：type2 成员表/解锁数组/passLimit
  P3 参加：pending -> member、邮件已读、重复参加/错误 mail
  P4 满员/非房主/错误事件
  P5 进入：StartEventDungeonReq 记录 eventKey；通关水位回写
  P6 公开列表必须带 "5":"{}"（10/11 改成 type=2 后不炸公开页）
"""
import json
import os
import shutil
import sys
import tempfile

os.environ["AKATSUKI_RULES"] = "online"
os.environ.pop("AKATSUKI_ONLINE", None)
os.environ.pop("AKATSUKI_DEV_MULTI", None)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import event_dungeon as ED          # noqa: E402
import handlers as H                # noqa: E402
import private_event as PE          # noqa: E402
import quests as Q                  # noqa: E402
import rpc_ids as R                 # noqa: E402
import server_config as SC          # noqa: E402

Q.persist = lambda conn: None

TMP = tempfile.mkdtemp(prefix="akatsuki_private_event_")
PE.reset_for_test(os.path.join(TMP, "private_events.json"))
FAIL = []
TAKEN = []


class FakeConn:
    def __init__(self, uid, name):
        self.account_uid = uid
        self.username = name
        self.state = {"player_name": name, "deploy": [62112]}
        self.pushes = []
        self.addr = ("test", 0)

    def push(self, index, uint32=None, uint64=None, sint32=None,
             strings=None):
        self.pushes.append((index, uint32, uint64, sint32, strings))


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


def find_push(c, index, cmd=None):
    for p in reversed(c.pushes):
        if p[0] != index:
            continue
        if cmd is None:
            return p
        if p[1] and p[1][0] and p[1][0][0] == cmd:
            return p
    return None


INFO = {
    "guest-1": ("Guest1", 62112),
    "guest-2": ("Guest2", 302),
    "guest-3": ("Guest3", 4405),
    "guest-4": ("Guest4", 201),
    "guest-5": ("Guest5", 201),
}


def fake_find(uid):
    v = INFO.get(str(uid))
    if not v:
        return None
    return {"uid": str(uid), "name": v[0], "rid": v[1], "rlv": 44,
            "online": False, "last_login": 0}


PE.HP.find_player = fake_find
PE.IT.count = lambda conn, iid: 1


def fake_take(conn, iid, n=1):
    TAKEN.append((conn.account_uid, iid, n))
    return True


PE.IT.take = fake_take

host = FakeConn("host-1", "Host")
guest = FakeConn("guest-1", "Guest1")
# 在线投递：S.find 返回 guest 的 conn
PE.S.find = lambda uid: guest if str(uid) == "guest-1" else None


# P1 开房（走 handler 形状）
H.h_event_dungeon(host, [[23], [135]], [[10]], [], [["guest-1"]])
p24 = find_push(host, R.C_EVENT_DUNGEON, 24)
chk(p24 is not None, "P1 收到 24")
chk(p24[1] == [[24], [0, 0]], "P1 24 成功 errno=0：%s" % (p24[1],))
key = p24[4][0][0]
chk(key == "host-1_10", "P1 eventKey=%s" % key)
chk(TAKEN == [("host-1", 135, 1)], "P1 扣 1 张挑戦状：%s" % TAKEN)

mails = guest.state.get("mails") or []
chk(len(mails) == 1, "P1 邀请邮件 1 封")
m = mails[0]
chk(m.get("format") == 31, "P1 mail.format=31（活動邀請信 type2）")
chk(m.get("subject") == key, "P1 mail.subject=eventKey")
chk(m.get("sender") == "Host", "P1 mail.sender=房主名")
chk(not m.get("read"), "P1 邮件未读（客户端才显示「参加」）")
chk(not any(m.get(k) for k in ("giftbox", "items", "currencies",
                               "role")), "P1 邀请邮件无附件")

# P1b 测试账号不能进入好友共斗邀请/成员列表
TEST_UID = "u825df6536f5d3063"
INFO[TEST_UID] = ("AkatsukiTest", 201)
PE._deliver_mail = lambda uid, mail: True
err_t, _ = PE.invite(host, key, [TEST_UID])
room_t = PE._load()["events"][key]
chk(err_t == 0 and TEST_UID not in (room_t.get("pending") or {}),
    "P1b 邀请测试账号被忽略")

# P2 房主私人列表
H.h_event_dungeon(host, [[19]], [], [], [])
p20 = find_push(host, R.C_EVENT_DUNGEON, 20)
chk(p20 is not None, "P2 收到 20")
data = json.loads(p20[4][0][0])
chk(key in data, "P2 私人列表含房间")
room = data[key]
chk(set(room.keys()) == {"1", "2", "3", "4", "5", "9", "10"},
    "P2 字段 1/2/3/4/5/9/10：%s" % sorted(room.keys()))
chk(len(room["3"]) >= 8 and all(v == -1 for v in room["3"]),
    "P2 計略の森解锁数组 8 格常开：%s" % (room["3"],))
chk(len(room["9"]) >= 8 and room["9"][-1] == -1,
    "P2 passLimit 补齐 -1：%s" % (room["9"],))
mem = json.loads(room["5"])
chk(mem["host-1"]["6"] == "master" and mem["guest-1"]["6"] == "pending",
    "P2 成员表 master + pending：%s" % mem)

# P3 参加（走 handler 形状）
H.h_event_dungeon(guest, [[33]], [], [], [[key, m["uid"]]])
p34 = find_push(guest, R.C_EVENT_DUNGEON, 34)
chk(p34 is not None and p34[1] == [[34], [0, 0]], "P3 收到 34 成功")
chk(p34[4] == [[key, m["uid"]]], "P3 34 回 [eventKey, mailUid]")
chk((guest.state["mails"][0].get("read")), "P3 邮件已标已读")
H.h_event_dungeon(guest, [[19]], [], [], [])
data2 = json.loads(find_push(guest, R.C_EVENT_DUNGEON, 20)[4][0][0])
mem2 = json.loads(data2[key]["5"])
chk(mem2["guest-1"]["6"] == "member", "P3 pending -> member")
chk("guest-1" not in (PE._load()["events"][key].get("pending") or {}),
    "P3 pending 已移除")

# 重复参加 / 错误 mail
H.h_event_dungeon(guest, [[33]], [], [], [[key, m["uid"]]])
p34b = find_push(guest, R.C_EVENT_DUNGEON, 34)
chk(p34b[1] == [[34], [9, 0]], "P3 重复参加 errno=9")
guest5 = FakeConn("guest-5", "Guest5")
H.h_event_dungeon(guest5, [[33]], [], [], [[key, "bad-mail"]])
p34c = find_push(guest5, R.C_EVENT_DUNGEON, 34)
chk(p34c[1] == [[34], [16, 0]], "P3 mail 不匹配 errno=16")
chk(p34c[4] == [["bad-mail"]], "P3 错误回包 strArgs[0]=mailUid（客户端标已读）")

# P4 非房主邀请 / 满员
other = FakeConn("guest-2", "Guest2")
H.h_event_dungeon(other, [[25]], [], [], [[key, "guest-3"]])
p32 = find_push(other, R.C_EVENT_DUNGEON, 32)
chk(p32[1] == [[32], [19, 0]], "P4 非房主 errno=19")
# 房主再邀请 2 人 -> 满员（离线投递用桩，避免依赖测试存档）
PE.S.find = lambda uid: None
PE._deliver_mail = lambda uid, mail: True
H.h_event_dungeon(host, [[25]], [], [], [[key, "guest-2", "guest-3"]])
p32b = find_push(host, R.C_EVENT_DUNGEON, 32)
chk(p32b[1] == [[32], [0, 0]], "P4 邀请 2 人成功")
H.h_event_dungeon(host, [[25]], [], [], [[key, "guest-4"]])
p32c = find_push(host, R.C_EVENT_DUNGEON, 32)
chk(p32c[1] == [[32], [8, 0]], "P4 满员 errno=8")

# P5 进入 + 通关水位
H.h_event_dungeon(guest, [[37]], [], [], [[key]])
p38 = find_push(guest, R.C_EVENT_DUNGEON, 38)
chk(p38 is not None and p38[1] == [[38], [0, 0]], "P5 37 -> 38 成功")
chk(guest.state.get("event_dungeon_key") == key, "P5 记录 eventKey")
PE.on_section_clear(guest, 110, 8001)
roomnow = PE._load()["events"][key]
chk(roomnow["clears"].get("8001") == 1, "P5 通关计数 8001=1")
chk(roomnow["water"] == 1, "P5 水位 +1")
ok, why = PE.entry_allowed(guest, 110, 8001)
chk(ok, "P5 成员进本放行：%s" % why)
ok2, _ = PE.entry_allowed(host, 110, 8001)
chk(ok2, "P5 房主也放行")

# P8 房主通关 → 房间结束（用户实机："通关出来以后不能重新选择挑战状，
# 还是选择完挑战状后的备战状态"）。客人通关只算自己的一次攻略，不动房间。
PE.start(host, key)
chk(PE.finish_for_master(guest) is False, "P8 客人通关不结束房间")
chk(key in PE._load()["events"], "P8 客人通关后房间仍在")
chk(PE.finish_for_master(host) is True, "P8 房主通关结束房间")
chk(key not in PE._load()["events"], "P8 房间已删除")
chk(host.state.get("event_dungeon_key") is None, "P8 房主 eventKey 已清")

# P6 公开列表 "5"（忽略玩家自定义轮换，直接验证默认表）
pub = json.loads(ED.public_list_json(use_override=False))
chk(pub.get("10", {}).get("5") == "{}", "P6 公开 10 带空成员表")
chk(all(v.get("5") == "{}" for v in pub.values()),
    "P6 公开列表每条都有空成员表")

# P7 邮件「全领」不能吃掉活動邀請信（format 31），否则 Join 按钮消失
box = FakeConn("guest-6", "Guest6")
box.state["mails"] = [
    {"uid": "invite-1", "format": 31, "read": False,
     "subject": key, "sender": "Host", "content": "invite"},
    {"uid": "normal-1", "format": 1, "read": False,
     "subject": "gift", "sender": "運営", "content": "gift"},
]
H.h_mail(box, [[7], [0]], [[10]], [], [[]])
m0, m1 = box.state["mails"][0], box.state["mails"][1]
chk(m0["read"] is False, "P7 全领不标已读邀请信")
chk(m1["read"] is True, "P7 全领照常标已读普通邮件")

print("ALL OK" if not FAIL else "FAILED: %s" % FAIL)
try:
    shutil.rmtree(TMP, ignore_errors=True)
except Exception:
    pass
sys.exit(1 if FAIL else 0)
