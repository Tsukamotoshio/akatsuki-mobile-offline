"""一次性功能测试（2026-10-13 晚②）：イベント探索列表（cmd 17 → 18）。

用户口径（10-13 晚改版）：只保留 **1 个特殊**（id 10 計略の森，
subtype=1 → 客户端顶部大横幅）+ **日常 1..9**（セピス探索地×7 +
ミラの宝物庫 + みっしぃ）。客户端 SetEventList 读形见
event_dungeon.public_list_json。（晚②把特殊从 id 15 リーシャ挑戦状
换成 10——15 的 section 没有楼层文件，进不去。）
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_dungeon as ED
import handlers as H
import rpc_ids as R

# 本测试校验「默认表」；战斗工具的 event_list_override.json 由
# _test_event_list_override.py 单独覆盖，这里强制忽略轮换配置。
ED._load_override = lambda: {}


class FakeConn:
    def __init__(self):
        self.state = {}
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


c = FakeConn()
H.h_event_dungeon(c, [[17], []], [[7]], [], [])
p = c.pushes[-1]
assert p[0] == R.C_EVENT_DUNGEON and p[1] == [[18], [0, 1]] and p[2] == [[7]], \
    "应答应为 18 [0,1]（dataEnd=1），实际 %s" % (p,)
data = json.loads(p[4][0][0])
assert len(data) == 10, "应下发 1 特殊 + 9 日常 = 10 项，实际 %d" % len(data)
# ③⁷⁷g：当日元素的常時（1-7 之一）被「○セピスの日」（26-32）替换。
import server_time as _ST
# 服务器按 JST 06:00 业务日换星期；用同一函数取期望值（深夜不误报）。
_de, _nr = ED.DAY_BY_WEEKDAY[_ST.weekday()]
_expect = ({"10"} | {str(i) for i in range(1, 10) if i != _nr}
           | ({str(_de)} if _nr in range(1, 8) else set()))
assert set(data.keys()) == _expect, \
    "应含 10 + 日常（当日元素换日版本），实际 %s" % sorted(data.keys())
# 特殊 id=10 是 subtype=1（客户端大横幅取第一条 subtype==1）
assert ED._load()["10"]["subtype"] == 1, "id10 应为 subtype=1（Main）"
assert ED._load()["1"]["subtype"] == 0
# 取样用**任一未被当日替换**的元素常時（保持跨星期可跑）
_probe = str([i for i in range(1, 8) if i != _nr][0])
e1 = data[_probe]
assert set(e1.keys()) == {"1", "2", "3", "4", "5", "9", "10"}, \
    "条目字段应为 1/2/3/4/5/9/10，实际 %s" % sorted(e1.keys())
# "5" 必须给空对象：公开列表里的 event 10/11 现在是 Private(type=2)，
# 客户端只在 Type==2 时解析成员表；缺 "5" 会空引用打断整页。
assert e1["5"] == "{}", "公开列表成员表应为空对象，实际 %r" % (e1["5"],)
# 2026-10-13 晚⑤ 语义修正：unlockStatus 的值 = **剩余秒数**（Refresh 每秒递减）；
# 0=未开放（面板显示「アンロック」→ cmd21 解锁）、-1=常开（无倒计时）。
# ⚠️ 2026-10-14（用户："改成原版都要钥匙"）：日课组 セピス/ミラ/みっしぃ 的
# **第一个难度也要 1 把鍵**——设计 _unlock_cost=1,1,1,1 → 四节全部初始锁定。
# （旧的"首节送 7 天开放"是开发期豁免，已撤。）
assert e1["3"] == [0, 0, 0, 0], "日课组四节应全锁（各需 1 把鍵），实际 %s" % (e1["3"],)
assert e1["10"] == 0 and e1["2"] > 0
# startTime：special 最大（排最前），其后递减
assert data["10"]["1"] > e1["1"]
# ⚠️ 解锁/passLimit 数组长度必须 >= max(4, passLimit, section 数)
# （客户端 CheckSectionClose 越界根因，2026-10-13 实机 ArgumentOutOfRange）。
# 計略の森 = 8 个 section（街道 4 关与无行 8013 已剔除）→ 补齐到 8。
e10 = data["10"]
assert len(e10["3"]) == 8, "計略の森解锁数组应为 8 格，实际 %d" % len(e10["3"])
assert all(v == -1 for v in e10["3"]), \
    "計略の森 unlock_cost 全 0 → 全节常开（-1 无倒计时），实际 %s" % (e10["3"],)
assert len(e10["9"]) == 8 and e10["9"][-1] == -1, \
    "passLimit 应以末值(-1)补齐到 8，实际 %s" % (e10["9"],)
print("event list OK: %d 项（1 特殊 計略の森 + 9 日常），样例 %s"
      % (len(data), json.dumps(e1)))

# ---- cmd 21 解锁回包（2026-10-13 晚⑤：索引 echo + 30 分钟 + passLimit）----
# 客户端请求 intArgs=[eventType, index+1]（用户点了列表第 3 个 → index+1=3）。
# 回包必须 intArgs[1]=3（此前取错成 eventType=1 → "解锁第三个却第一个解锁"）。
c3 = FakeConn()
H.h_event_dungeon(c3, [[21], [1, 3]], [[9]], [], [["EventDungeon_1"]])
p3 = c3.pushes[-1]
assert p3[0] == R.C_EVENT_DUNGEON and p3[1] == [[22], [0, 3]], \
    "解锁应答 intArgs 应 echo 请求 index（3），实际 %s" % (p3[1],)
assert p3[4] == [["EventDungeon_1", "1800", "1"]], \
    "strArgs 应为 [key, 1800s, passLimit=1]，实际 %s" % (p3[4],)
print("cmd21 解锁 OK：index=3 echo、1800s、passLimit=1")

# ---- 解锁持久化（2026-10-13 晚⑥：用户"退出去重进又锁上"）----
# cmd21 必须落账（conn.state["evt_unlock"]）——面板重开重拉列表时该节仍开放。
# ③⁷⁷g：用**当日列表里实际存在的**元素事件（周一 event1 会被日版本换掉）。
_ev4 = _de if _nr == 1 else 1
c4 = FakeConn()
H.h_event_dungeon(c4, [[21], [1, 2]], [[9]], [], [["EventDungeon_%d" % _ev4]])
assert c4.state["evt_unlock"][str(_ev4)]["1"] > 0, c4.state.get("evt_unlock")
H.h_event_dungeon(c4, [[17], []], [[9]], [], [])
lst = json.loads(c4.pushes[-1][4][0][0])[str(_ev4)]["3"]
assert 1700 <= lst[1] <= 1800, ("重拉列表第 2 节应剩 ~1800s", lst)
assert lst[2] == 0 and lst[0] == 0, ("其余不变（首节也锁定——原版要钥匙）", lst)
print("cmd21 解锁持久化 OK：重拉列表第 2 节剩 %ss（未开的仍 0）" % lst[1])

# ---- 解锁消耗「イベントの鍵」（2026-10-13 晚⑦）----
# 设计 _unlockCost：event1 = 1,1,1,1（每节 1 把键）；EventAP(type 256) 上限 3
# （3→10 / 3h 的线上改版由 _test_bonus_rewards 在 AKATSUKI_ONLINE=1 下覆盖）。
assert c3.state["energies"]["256"] == 2, \
    ("cmd21 解锁第 3 节应扣 1 把鍵（3->2），实际 %s" % c3.state.get("energies"))
upd3 = [q for q in c3.pushes if q[0] == R.C_ENERGY]
assert upd3 and "256" in upd3[-1][4][0][0], "应推 513 鍵更新，实际 %s" % upd3
# 鍵不足 → errno 2（ApNotEnough → 客户端 8604），且不落解锁账
c5 = FakeConn()
c5.state["energies"] = {"256": 0}
H.h_event_dungeon(c5, [[21], [1, 3]], [[9]], [], [["EventDungeon_1"]])
p5 = c5.pushes[-1]
assert p5[1] == [[22], [2, 3]], "鍵不足应回 errno=2，实际 %s" % p5[1]
assert not (c5.state.get("evt_unlock") or {}).get("1"), "失敗不应落解锁账"
print("cmd21 扣鍵 OK：3->2（推 513）；不足 errno=2 不落账")

# ---- cmd41 BuyEvtAp（BC 买鍵）：价梯回退 500（times=0）→ 扣 BC、加鍵、即开 ----
c6 = FakeConn()
c6.state["currencies"] = {"1": [5000, 0]}       # BC
c6.state["energies"] = {"256": 0}
assert ED.evt_ap_price(c6) == 500, "times=0 无行 → 回退 500（=id4）"
H.h_event_dungeon(c6, [[41], [2, 1, 3]], [[9]], [], [["EventDungeon_1"]])
cmds6 = [q[1][0][0] for q in c6.pushes if q[0] == R.C_EVENT_DUNGEON]
assert cmds6 == [40, 22, 48], "回包应 40→22→48，实际 %s" % cmds6
p48 = c6.pushes[-1]
assert p48[1] == [[48], [0, 0]], "买鍵成功 errno=0，实际 %s" % p48[1]
assert c6.state["currencies"]["1"][0] == 4000, \
    ("2 把 x500 = 1000 BC，应余 4000，实际 %s" % c6.state["currencies"])
# 鍵 0+2=2，第 3 节解锁扣 1 → 余 1
assert c6.state["energies"]["256"] == 1, \
    ("买后即开应扣 1 把鍵（2->1），实际 %s" % c6.state.get("energies"))
assert c6.state["buy_evt_ap_times"] == 1
p22b = [q for q in c6.pushes if q[1][0][0] == 22][0]
assert p22b[1] == [[22], [0, 3]] and p22b[4] == [["EventDungeon_1", "1800", "1"]]
# BC 不够 → errno 4，不落任何账
c7 = FakeConn()
c7.state["currencies"] = {"1": [10, 0]}
c7.state["energies"] = {"256": 0}
H.h_event_dungeon(c7, [[41], [2, 1, 3]], [[9]], [], [["EventDungeon_1"]])
assert c7.pushes[-1][1] == [[48], [4, 0]], "BC 不足应 errno=4"
assert c7.state["energies"]["256"] == 0 and not (c7.state.get("evt_unlock") or {})
print("cmd41 买鍵 OK：500x2 扣 1000BC → 鍵+2 → 即开（40/22/48）；BC不足 errno=4")

# ---- 鍵的自然回复（2026-10-14 晚⑫：用户"我明明有1把钥匙，但是开不了锁"） ----
# 客户端 Energy.Refresh（反编译 325648）低于上限时按 elapsed//21600 **本地加键**、
# 余数=refresh_time_bias；服务器此前没有回复记账 → 客户端显示 1 把、服务器账上 0
# → cmd21 校验 0<1 拒绝。现服务器同模型（energy._materialize/_bias）。
import time as _t
import energy as EN
# ① 8 小时前起的周期 → 正好 +1 把、余 ~2h（= 昨晚 00:49 消耗、今晨 06:49 回复）
c8t = FakeConn()
c8t.state["energies"] = {"256": 0}
c8t.state["energy_cycle"] = {"256": _t.time() - 8 * 3600}
assert EN.get(c8t, 256) == 1, "8h 应回复 1 把鍵"
_b = EN._bias(c8t, 256)
assert 2 * 3600 - 120 <= _b <= 2 * 3600 + 120, ("bias 应余 ~2h", _b)
# ② 回复出的键再消耗：周期保持（bias 不变——客户端同款"中途消耗不重置"）
EN.spend(c8t, 256, 1)
assert EN.get(c8t, 256) == 0 and EN._bias(c8t, 256) >= 2 * 3600 - 120
# ③ 到顶停表：20h 回 3 把到上限，且周期表清空（不再积累）
c9t = FakeConn()
c9t.state["energies"] = {"256": 0}
c9t.state["energy_cycle"] = {"256": _t.time() - 20 * 3600}
assert EN.get(c9t, 256) == 3
assert "256" not in (c9t.state.get("energy_cycle") or {}), "到顶应停表"
# ④ 满值被消耗 → 新周期从当下起算（bias≈0；与客户端收 513 重建对象一致）
c10t = FakeConn()
c10t.state["energies"] = {"256": 3}
EN.spend(c10t, 256, 1)
assert EN.get(c10t, 256) == 2 and EN._bias(c10t, 256) <= 5
# ⑤ sync 报文带 bias（不再恒 0——恒 0 会让客户端每收一次更新就重置倒计时）
_pay = json.loads(EN.sync_payload(c8t))
assert _pay["energies"]["256"]["energy"] == 0
assert _pay["energies"]["256"]["refresh_time_bias"] >= 2 * 3600 - 120
assert _pay["energies"]["256"]["energy_cap"] == 3
print("鍵自然回复 OK：8h→+1/余数 bias/到顶停表/满耗重计/sync 带 bias")

# 私有（19）仍回空表（语义=参加中），应答 20 [0,1]
c2 = FakeConn()
H.h_event_dungeon(c2, [[19], []], [[8]], [], [])
p2 = c2.pushes[-1]
assert p2[1] == [[20], [0, 1]] and json.loads(p2[4][0][0]) == {}
print("private list OK")

# 模块直测：排序存在（sort 升序）
rows = ED._load()
sorts = [r.get("sort") for r in rows.values()]
assert all(isinstance(s, int) for s in sorts)
print("ALL OK")
