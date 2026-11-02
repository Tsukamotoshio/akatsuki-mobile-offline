# -*- coding: utf-8 -*-
"""在线版友情池必须扣友情点；离线仍免收。

2026-10-31 追加：box 31 的客户端会优先用 gacha_method2（フレンド支援
チケット item 122，十连 10 张），服务器必须按同一条行扣，否则界面显示
扣券、实际扣友情点。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import server_config as SC
import handlers as H
import currency as CUR
import items as IT
import quests as Q

Q.persist = lambda conn: None

FAIL = []


def chk(cond, name):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAIL.append(name)


class C:
    def __init__(self, pts, tickets=0):
        self.state = {"currencies": {"48": [pts, 0]},
                      "quests": {}, "gacha_draws": {}}
        if tickets:
            self.state["items"] = {
                "122": {"a": int(tickets), "slot": 18, "bp": 3}}
        self.pushes = []

    def push(self, m, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((m, uint32, sint32, strings))

    def last(self, cmd):
        for p in reversed(self.pushes):
            if p[1] and int(p[1][0][0]) == int(cmd):
                return p
        return None


orig_roll = H._roll_gacha
orig_grant = H._grant_rolled_roles
H._roll_gacha = lambda box_id, mtype, num, conn=None: [11, 21]
H._grant_rolled_roles = lambda conn, rolled: ["role-local-11", "role-local-21"]
try:
    # 在线：1000 点 → 扣光
    SC.ONLINE_RULES = True
    c = C(1000)
    H.h_gacha(c, [[1], [31, 2, 1]], [], [], [])
    p = c.last(2)
    chk(p and int(p[1][1][1]) == 0, "G1 在线友情十连成功")
    chk(CUR.get(c, 48) == 0, "G2 在线友情十连扣 1000（剩 %s）" % CUR.get(c, 48))

    # 在线：不足 → errno 3，不抽
    c2 = C(999)
    H.h_gacha(c2, [[1], [31, 2, 1]], [], [], [])
    p2 = c2.last(2)
    chk(p2 and int(p2[1][1][1]) == 3, "G3 在线友情点不足 → errno=3")
    chk(CUR.get(c2, 48) == 999, "G4 不足时不扣")

    # 2026-10-31：method2（フレンド支援チケット）优先——界面显示扣券
    # 就必须扣券，不能偷扣友情点。
    c10 = C(1000, tickets=160)
    H.h_gacha(c10, [[1], [31, 2, 1]], [], [], [])
    p10 = c10.last(2)
    chk(p10 and int(p10[1][1][1]) == 0, "G10 有券时十连成功")
    chk(IT.count(c10, 122) == 150, "G11 扣 10 张支援券（剩 %s）"
        % IT.count(c10, 122))
    chk(CUR.get(c10, 48) == 1000, "G12 友情点不动（%s）" % CUR.get(c10, 48))

    # 券只有 1 张（< fast 十连门槛 priceA×2=2）→ 客户端退回友情点行
    c11 = C(1000, tickets=1)
    H.h_gacha(c11, [[1], [31, 2, 1]], [], [], [])
    p11 = c11.last(2)
    chk(p11 and int(p11[1][1][1]) == 0, "G13 券不足时走友情点十连")
    chk(IT.count(c11, 122) == 1, "G14 券不动（%s）" % IT.count(c11, 122))
    chk(CUR.get(c11, 48) == 0, "G15 扣友情点 1000（剩 %s）" % CUR.get(c11, 48))

    # 友情点 0 + 券 160：以前会 errno=3（点了没反应），现在应扣券成功
    c12 = C(0, tickets=160)
    H.h_gacha(c12, [[1], [31, 2, 1]], [], [], [])
    p12 = c12.last(2)
    chk(p12 and int(p12[1][1][1]) == 0, "G16 友情点 0 但有券 → 仍能十连")
    chk(IT.count(c12, 122) == 150, "G17 扣 10 张券（剩 %s）"
        % IT.count(c12, 122))

    # 单抽也按券（method2 单抽 1 张）
    c13 = C(1000, tickets=160)
    H.h_gacha(c13, [[1], [31, 1, 1]], [], [], [])
    p13 = c13.last(2)
    chk(p13 and int(p13[1][1][1]) == 0, "G18 单抽成功")
    chk(IT.count(c13, 122) == 159, "G19 单抽扣 1 张券（剩 %s）"
        % IT.count(c13, 122))
    chk(CUR.get(c13, 48) == 1000, "G20 单抽友情点不动")

    # 快抽十连回退（客户端发 A + num=9）：按券价扣 9 张
    c14 = C(1000, tickets=9)
    H.h_gacha(c14, [[1], [31, 1, 9]], [], [], [])
    p14 = c14.last(2)
    chk(p14 and int(p14[1][1][1]) == 0, "G21 快抽回退 A×9 成功")
    chk(IT.count(c14, 122) == 0, "G22 扣 9 张券（剩 %s）"
        % IT.count(c14, 122))
    chk(CUR.get(c14, 48) == 1000, "G23 快抽回退不扣友情点")

    # 友情点 0 + 券 1 张：客户端按钮本来就不放行；直接发包应 errno=3
    c15 = C(0, tickets=1)
    H.h_gacha(c15, [[1], [31, 2, 1]], [], [], [])
    p15 = c15.last(2)
    chk(p15 and int(p15[1][1][1]) == 3, "G24 券/点都不够 → errno=3")
    chk(IT.count(c15, 122) == 1, "G25 失败不扣券")

    # 离线版冻结：不做 method2 切换，友情池仍免收，券不动
    SC.ONLINE_RULES = False
    c16 = C(0, tickets=160)
    H.h_gacha(c16, [[1], [31, 2, 1]], [], [], [])
    p16 = c16.last(2)
    chk(p16 and int(p16[1][1][1]) == 0, "G26 离线有券仍免收")
    chk(IT.count(c16, 122) == 160, "G27 离线不扣券")
    chk(CUR.get(c16, 48) == 0, "G28 离线不扣友情点")

    # 离线：免收
    SC.ONLINE_RULES = False
    c3 = C(0)
    H.h_gacha(c3, [[1], [31, 2, 1]], [], [], [])
    p3 = c3.last(2)
    chk(p3 and int(p3[1][1][1]) == 0, "G5 离线友情池仍免收")
    chk(CUR.get(c3, 48) == 0, "G6 离线不扣")
finally:
    H._roll_gacha = orig_roll
    H._grant_rolled_roles = orig_grant

# 每日友情点（在线/开发；离线不发放）
import login_bonus as LB
SC.ONLINE_RULES = True
c4 = C(0)
LB.sync_json(c4)
chk(CUR.get(c4, 48) == 1000, "G7 在线每日友情点 +1000（得 %s）"
    % CUR.get(c4, 48))
LB.sync_json(c4)
chk(CUR.get(c4, 48) == 1000, "G8 同一天不重复发")
SC.ONLINE_RULES = False
c5 = C(0)
LB.sync_json(c5)
chk(CUR.get(c5, 48) == 0, "G9 离线不发每日友情点")

print("ALL OK — friend gacha" if not FAIL else "FAILED: %s" % FAIL)
sys.exit(1 if FAIL else 0)
