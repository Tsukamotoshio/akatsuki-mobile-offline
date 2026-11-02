# -*- coding: utf-8 -*-
"""一次性功能测试（2026-10-13 晚②）：事件副本「正确连接」（GetList/Enter）。

覆盖：
  ① sections_of：宝物庫/みっしぃ/計略の森/セピス 的 instance→section 映射；
     挑戦状系（无楼层）不在表里。
  ② GetList（S_DUNGEON 6）：事件 instance → 回它自己的 section 列表（不再是
     残留的 51 試験会場）；未知 instance → 走老路径。
  ③ Enter（S_DUNGEON 0）：section=0 时用登记表第一节；dungeon_section /
     dungeon_instance 落账；楼层 = section_floors.json 的真实链。
  ④ 楼层补充：七曜回廊 2001/2010/2022、二层链 3201/3601（宝物庫/みっしぃ）、
     8001 与 51 都在，且文件存在。
  ⑥ 宝物庫/みっしぃ 二层链（初/中=池A+bossA；上/究=池B+bossB；场景 29）。
  ⑦ 寶箱：七曜=地段耀晶片；宝物庫=ミラ（无键拒绝/有键开/离本回收）。
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dungeon as D
import event_dungeon as ED
import handlers as H
import items as IT
import rpc_ids as R

# 本测试校验「默认表」；活动轮换 override 由
# _test_event_list_override.py 单独覆盖。
ED._load_override = lambda: {}


class FakeConn:
    def __init__(self, state=None):
        self.state = dict(state or {})
        # 本测试验证进本机制本身；2026-10-30 起 S_ENTER 会校验活动副本的
        # イベントの鍵解锁窗口 —— 默认给常時事件 1-9 全节预置未过期解锁。
        # 解锁门的拒绝用例见 _test_online_security.py S6a/S6c。
        self.state.setdefault("evt_unlock", {
            str(e): {str(i): int(time.time()) + 86400 for i in range(8)}
            for e in range(1, 10)})
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


# ---------- ① 映射表 ----------
assert ED.sections_of(108) == [3204, 3201, 3202, 3203], ED.sections_of(108)
assert ED.sections_of(109) == [3604, 3601, 3602, 3603]
assert ED.sections_of(110) == list(range(8001, 8009)), \
    "計略の森只收 8001-8008（街道 8009-8012 与无行 8013 已剔除）"
assert ED.sections_of(101) == [2022, 2001, 2002, 2003]
# ③⁷⁷h+（用户："把初级还回来"）：初级 2023-2028 已加回（走 SEPITH_RUNS 池链）
assert ED.sections_of(102) == [2023, 2004, 2005, 2006], \
    "水初级 2023 应加回（SEPITH_RUNS 有池/BOSS 链）"
assert ED.sections_of(114) == [], "挑戦状无楼层，不应在表里"
assert ED.sections_of(9999) == []
print("① 映射 OK：108=%s / 110=%d节 / 102=%s"
      % (ED.sections_of(108), len(ED.sections_of(110)), ED.sections_of(102)))

# ---------- ①b ③⁷⁷g：セピスの日（event 26-32 / instance 124-130） ----------
# 日版本 section 链 = 同元素常時（放 section 选择面板用）；列表按今天星期
# 用日版本替换常時（月=地/火=火/水=水/木=風/金=時/土=空/日=幻）。
assert ED.sections_of(124) == ED.sections_of(101), "日·地=常時·地同链"
assert ED.sections_of(125) == [2023, 2004, 2005, 2006], "日·水=常時水（含初级）"
assert ED.sections_of(126) == ED.sections_of(103)
assert ED.sections_of(130) == ED.sections_of(107)
assert ED.DAY_INSTANCES == frozenset(range(124, 131))
import server_time as _ST
_j = json.loads(ED.public_list_json(None))
# 服务器按 **JST 06:00 业务日** 换星期（server_time.weekday），
# 不能拿本地 datetime.now() 比——深夜 00:00-06:00 两边会差一天。
_de, _nr = ED.DAY_BY_WEEKDAY[_ST.weekday()]
assert str(_de) in _j and str(_nr) not in _j, (_de, _nr, sorted(_j))
for _i in range(1, 10):
    if _i != _nr:
        assert str(_i) in _j, ("其余常時应保留", _i, sorted(_j))
assert "10" in _j
# 从日版本 instance 进本：section 兜底 + 二层跑法链完好
# （2026-10-30 安全审计：事件副本付费节要有未过期 evt_unlock 才放行）
_c124 = FakeConn()
_c124.state["evt_unlock"] = {"26": {"1": int(time.time()) + 600}}
H.h_dungeon(_c124, [], [], [[0], [124, 2001]], [])
assert _c124.state["dungeon_instance"] == 124 and \
    _c124.state["dungeon_section"] == 2001
_fl124 = D.floors_of(_c124)
assert len(_fl124) == 2 and _fl124[1] == "32010_00000" and \
    _fl124[0].startswith("32009_"), _fl124
print("①b セピスの日 OK：今日 wd=%d → 日版本 event %d 替换常時 %d；"
      "124 进本链 %s" % (_ST.weekday(), _de, _nr, _fl124))

# ---------- ② GetList ----------
c = FakeConn()
H.h_dungeon(c, [], [], [[6], [108]], [])
p = c.pushes[-1]
assert p[0] == R.C_DUNGEON and p[3] == [[262], [108]], "GetList 应答形状 %s" % (p,)
secs = json.loads(p[4][0][0])
assert [s["1"] for s in secs] == [3204, 3201, 3202, 3203], secs
assert all(s["8"] and s["9"] is False and s["10"] for s in secs)
print("② GetList OK：instance 108 -> sections %s" % [s["1"] for s in secs])

# 未知 instance → 老路径（回 state/默认 section）。
# ⚠️ 2026-10-14 下午⑲：instance 12（クロスベル市）现在命中普通探索地表，
# 回 5007-5012+5031-5042（见 _test_explore_list.py），不再走老路径——
# 这里改用真正未登记的 instance 9999 验证兜底分支。
c2 = FakeConn({"dungeon_section": 5031})
H.h_dungeon(c2, [], [], [[6], [9999]], [])
secs2 = json.loads(c2.pushes[-1][4][0][0])
assert [s["1"] for s in secs2] == [5031], "未登记 instance 应走老路径（state section）"
print("②b GetList 老路径 OK：instance 9999 -> [5031]")

# ---------- ③ Enter ----------
c3 = FakeConn()
H.h_dungeon(c3, [], [], [[0], [108, 0]], [])
assert c3.state.get("dungeon_section") == 3204, c3.state.get("dungeon_section")
assert c3.state.get("dungeon_instance") == 108, c3.state.get("dungeon_instance")
enter = [q for q in c3.pushes
         if q[0] == R.C_DUNGEON and q[3] and q[3][0] == [256] and q[3][1][0] == 108]
assert enter, "应有 256 Enter 推送，实际 %s" % [q[3] for q in c3.pushes if q[0] == R.C_DUNGEON]
floor_json = enter[-1][4][0][0]
# 晚⑪：3204 初級 = [32001 池抽 1 张 → 32002_00000 BOSS]（初/中共享池A）
_fl3 = D.floors_of(c3)
assert _fl3[0] in floor_json and _fl3[1] == "32002_00000", (_fl3, floor_json[:120])
print("③ Enter OK：section=0 -> 3204 初級（池 %s → BOSS 32002_00000）" % _fl3[0])

# 带显式 section（用户在面板里选了上級 3202）
# 晚⑪：上級 = [32003 池抽 1 张 → 32004_00000 BOSS]（wiki：ケツアルコアトル 道中 +
# ドン・スードルード BOSS；第一层名来自池、BOSS 层摸球后才推）
c4 = FakeConn()
H.h_dungeon(c4, [], [], [[0], [108, 3202]], [])
assert c4.state.get("dungeon_section") == 3202
_fl4 = D.floors_of(c4)
assert _fl4[0] in D._section_floors()["3203"] and _fl4[1] == "32004_00000", _fl4
_pj4 = [q for q in c4.pushes if q[0] == R.C_DUNGEON][-1][4][0][0]
assert _fl4[0] in _pj4, _pj4
print("③b Enter 显式 section OK：3202 上級（池 %s → BOSS 32004_00000）" % _fl4[0])

# ---------- ④ 楼层链 ----------
# ⚠️ 2026-10-13 晚⑦ 重建：七曜回廊 2001-2028 换到 32009-32022（元素区实锤：
# eart/wate/fire/wind/time/spac/illu），宝物庫/みっしぃ/夢/計略の森 按
# floor_generating 的 _length 展开为多层（3201=4 层、8001=5 层、3209=2 层）。
# ⚠️ 2026-10-16（③⁷⁷）：七曜回廊改**二层跑法**（用户口径"只有1层普通层+
# 1层BOSS层"）—— [5 图池抽 1 → BOSS 单间]，见 dungeon.SEPITH_RUNS 与
# _test_sepith_runs.py；旧"两普通层对"断言作废。
_c = FakeConn({"dungeon_section": 2001})
_fl2001 = D.floors_of(_c)
assert len(_fl2001) == 2 and _fl2001[1] == "32010_00000", _fl2001
assert _fl2001[0] in ("32009_00001", "32009_00002", "32009_00003",
                      "32009_00004", "32009_00005"), _fl2001
_c.state["dungeon_section"] = 2010        # 跨池旧抽签自动重抽
_fl2010 = D.floors_of(_c)
assert len(_fl2010) == 2 and _fl2010[1] == "32016_00000", _fl2010
assert _fl2010[0].startswith("32015_"), "風=池 32015"
_c.state["dungeon_section"] = 2022
_fl2022 = D.floors_of(_c)
assert (len(_fl2022) == 2 and _fl2022[1] == "32010_00000"
        and _fl2022[0].startswith("32009_")), "地初級=[池 → BOSS]"
_c.state["dungeon_section"] = 3201
# ⚠️ 晚⑪ 定案：宝物庫/みっしぃ = **二层链** [池抽 1 张 → BOSS 单文件]
# —— 晚⑧ 的"单层模式图"已被用户实机证伪（"宝物库有第二层"）。
# fresh conn（没抽签）→ floors_of 现抽一张并落账。
_fl3201 = D.floors_of(_c)
assert len(_fl3201) == 2 and _fl3201[1] == "32002_00000", _fl3201
assert _fl3201[0] in ("32001_00001", "32001_00002", "32001_00003",
                      "32001_00004", "32001_00005"), _fl3201
assert _c.state.get("dungeon_floor_name") == _fl3201[0], "抽签应落账"
_c.state["dungeon_section"] = 3601
_fl3601 = D.floors_of(_c)
assert len(_fl3601) == 2 and _fl3601[1] == "36002_00000", _fl3601
assert _fl3601[0].startswith("36001_"), _fl3601
_c.state["dungeon_section"] = 8001
# 2026-10-31：計略の森 = [普通层池抽 1 → BOSS 单层]，不是 5 个连续普通层。
_fl8001 = D.floors_of(_c)
assert len(_fl8001) == 2 and _fl8001[1] == "80003_00000", _fl8001
assert _fl8001[0] in ("80001_00001", "80001_00002", "80001_00003",
                      "80001_00004", "80001_00005"), _fl8001
_c.state["dungeon_section"] = 8003
assert D.floors_of(_c) == ["80003_00000"], "8003=上級 BOSS 单层"
_c.state["dungeon_section"] = 51
assert D.floors_of(_c)[0] == "60001_00000", "51 的锚定不能被破坏"
print("④ 楼层链 OK：2001/2010/2022/二层链(3201→%s)/3601/8001/51 全对"
      % _fl3201[0])

# ---------- ⑤ 楼层键：新副本从 0 层 / 同副本续层（2026-10-13 晚⑤） ----------
# 用户："风探索地入场直达 BOSS 层，没有普通层"——旧版 dungeon_floor_idx 只
# 按数值续层，换副本后 clamp 到最后一层。现在 dungeon_floor_key="instance:section"
# 绑定：不匹配 = 新副本 → 0 层；匹配才续（检查点恢复/重连同副本）。
c5 = FakeConn({"dungeon_floor_key": "999:999", "dungeon_floor_idx": 1,
               "dungeon_section": 2001})
H.h_dungeon(c5, [], [], [[0], [101, 2001]], [])
assert c5.state["dungeon_floor_idx"] == 0, \
    "新副本应回 0 层，实际 %d" % c5.state["dungeon_floor_idx"]
assert c5.state["dungeon_floor_key"] == "101:2001"
print("⑤ 新副本从 0 层 OK（旧 key 999:999 + idx=1 被丢弃）")

c6 = FakeConn({"dungeon_floor_key": "101:2001", "dungeon_floor_idx": 1,
               "dungeon_section": 2001})
H.h_dungeon(c6, [], [], [[0], [101, 2001]], [])
assert c6.state["dungeon_floor_idx"] == 1 and \
    c6.state["dungeon_floor_key"] == "101:2001", c6.state
print("⑤b 同副本续层 OK（idx=1 保留 → floor %s）"
      % D.floors_of(c6)[c6.state["dungeon_floor_idx"]])

# ---------- ⑥ 宝物庫/みっしぃ = 二层链（2026-10-14 晚⑪） ----------
# 用户实锤："宝物库有第二层，左边[ケツアルコアトル]是第一层出现，右边
# [ドン・スードルード]是BOSS领主层出现"；wiki 怪表：初/中=セピスデーモン+
# キングスカイバット（池 32001 → boss 32002），上=ケツアルコアトル+ドン・
# スードルード（池 32003 → boss 32004）。
# 进本 = 从池里抽 1 张作第一层（重进沿用）；第二层 = BOSS 单文件。
_pool = D._section_floors()["3201"]
assert len(_pool) == 5, _pool
c8 = FakeConn()
H.h_dungeon(c8, [], [], [[0], [108, 3201]], [])
pick = c8.state.get("dungeon_floor_name")
assert pick in _pool, ("S_ENTER 应抽中池内一张，实际 %s" % pick)
assert D.floors_of(c8) == [pick, "32002_00000"], D.floors_of(c8)
# 晚⑨：宝物庫进本发 3 把「古ぼけた鍵」（item 112）
assert IT.count(c8, D.CHEST_KEY_IID) == 3, \
    "宝物庫进本应发 3 把古ぼけた鍵，实际 %s" % IT.count(c8, D.CHEST_KEY_IID)
# 第二层 = BOSS 文件（mob_spec 带战斗场景 29=scene_b19，下午⑯ 定量定案）
c8.state["dungeon_floor_idx"] = 1
assert D._cur_floor(c8) == "32002_00000", D._cur_floor(c8)
c8.state["dungeon_floor_idx"] = 0
_uidm = int(list(D.FLOOR_MOBS[pick].keys())[0])
assert (D.mob_spec_for(c8, _uidm) or {}).get("scene") == 29, \
    "宝物庫战斗场景应为 29(scene_b19)"
_fp8 = json.loads(D.floor_payload(
    dict(D.DEFAULT_FLOOR, name=pick, section=3201), c8))
assert _fp8["4"] == "29", ("SectionFloorInfo[4] 应为 29", _fp8["4"])
# 同副本同 key 重进（断线恢复）→ 沿用同一张
H.h_dungeon(c8, [], [], [[0], [108, 3201]], [])
assert c8.state.get("dungeon_floor_name") == pick, "重进应沿用已抽布局"
assert IT.count(c8, D.CHEST_KEY_IID) == 3, "重连重进不应重复发鍵"
# 撤退清账后新进 → 重新抽（可能同张，但名字必须来自池）
D.clear_used_interacts(c8)
c8.state.pop("dungeon_floor_key", None)
c8.state.pop("dungeon_floor_name", None)
H.h_dungeon(c8, [], [], [[0], [108, 3201]], [])
assert c8.state.get("dungeon_floor_name") in _pool
# 初級（3204）与上級（3202）的链配对
_pool3 = D._section_floors()["3203"]
H.h_dungeon(c8, [], [], [[0], [108, 3204]], [])
_fl3204 = D.floors_of(c8)
assert _fl3204[0] in _pool and _fl3204[1] == "32002_00000", _fl3204
H.h_dungeon(c8, [], [], [[0], [108, 3202]], [])
_fl3202 = D.floors_of(c8)
assert _fl3202[0] in _pool3 and _fl3202[1] == "32004_00000", _fl3202
H.h_dungeon(c8, [], [], [[0], [109, 3602]], [])
_fl3602 = D.floors_of(c8)
assert _fl3602[0].startswith("36003_") and _fl3602[1] == "36004_00000", _fl3602
print("⑥ 二层链 OK：3201 抽中 %s → BOSS 32002_00000；初/上級配对正确" % pick)

# ⑥b 晚⑮：钥匙补发判定 = "手上一把都没有就补"（不再看 _same）——复现用户实报
# "进副本就发放的钥匙不见了"（服务器重启后 floor_key 残留 → 进本被当重连 → 不发）。
c8b = FakeConn()
H.h_dungeon(c8b, [], [], [[0], [108, 3203]], [])
assert IT.count(c8b, D.CHEST_KEY_IID) == 3, "首次进本应发 3 把"
H.h_dungeon(c8b, [], [], [[0], [108, 3203]], [])          # 重进（有键）
assert IT.count(c8b, D.CHEST_KEY_IID) == 3, "手上还有键时重进不重复发"
IT.remove(c8b, D.CHEST_KEY_IID, None)                     # 键被花光/丢失
H.h_dungeon(c8b, [], [], [[0], [108, 3203]], [])          # 同 key 再进
assert IT.count(c8b, D.CHEST_KEY_IID) == 3, \
    "0 把键再进本应补发 3 把（floor_key 残留不再挡）"
print("⑥b 钥匙补发 OK：0 把→补 3；有键→不重复")

# ---------- ⑦ 箱子掉落（2026-10-13 晚⑧） ----------
# ① 七曜回廊水晶 = 破坏箱（③⁷⁷j：用户"不是采集，而是可破坏"）：
#    floor 条目 kind12 + BreakBoxId 5087（皮肤=dgn_break_box→obj030_01 蓝水晶），
#    走 278。掉落=单元素耀晶片档位行：平日 {100,150,200}（giftbox 基+2/+3/+4），
#    日版本进本 2× {200,300,400}（+4/+6/+8）；发放量=档位行值（飘字一致）。
c9 = FakeConn({"dungeon_section": 2001, "dungeon_instance": 101,
               "dungeon_floor_idx": 0, "dungeon_floor_key": "101:2001",
               "dungeon_floor_name": "32009_00001"})   # ③⁷⁷ 池抽签钉死
uid9 = 103000112       # 32009_00001（巨石回廊）的真实水晶 uid
_i9 = D.interact_info(c9, uid9)
assert _i9.get("kind") == D.KIND_BREAKBOX, ("应已改破坏箱", _i9)
assert _i9.get("box") == D.SEPITH_CRYSTAL_BOX and \
    _i9.get("salvage") == 22009, _i9
D._on_break_box(c9, uid9)
p9 = [q for q in c9.pushes if q[3] and q[3][0] == [D.C_BREAK_BOX]][-1]
assert p9[4][0][0] == "1" and p9[4][0][1] == "2", ("278 [1,2,sid]", p9[4])
_sid9 = int(p9[4][0][2])
assert _sid9 in (10002, 10003, 10004), ("平日档位行", _sid9)
_amt9 = {10002: 100, 10003: 150, 10004: 200}[_sid9]
assert c9.state["currencies"]["32"][0] == _amt9, \
    ("发放量应=档位值", c9.state["currencies"])
c9b = FakeConn({"dungeon_section": 2005, "dungeon_instance": 102,
                "dungeon_floor_idx": 0, "dungeon_floor_key": "102:2005",
                "dungeon_floor_name": "32011_00002"})   # ③⁷⁷ 池抽签钉死
uid9b = 103000105      # 32011_00002（翠色回廊）的水晶
D._on_break_box(c9b, uid9b)
_sid9b = int([q for q in c9b.pushes
              if q[3] and q[3][0] == [D.C_BREAK_BOX]][-1][4][0][2])
assert _sid9b in (10102, 10103, 10104), ("水档位行", _sid9b)
assert c9b.state["currencies"]["33"][0] == {10102: 100, 10103: 150,
                                            10104: 200}[_sid9b]
# 日版本进本（instance 124-130）→ 2× 档 {200,300,400}
c9c = FakeConn({"dungeon_section": 2001, "dungeon_instance": 124,
                "dungeon_floor_idx": 0, "dungeon_floor_key": "124:2001",
                "dungeon_floor_name": "32009_00001"})
D._on_break_box(c9c, uid9)
_sid9c = int([q for q in c9c.pushes
              if q[3] and q[3][0] == [D.C_BREAK_BOX]][-1][4][0][2])
assert _sid9c in (10004, 10006, 10008), ("日版档位行", _sid9c)
_amt9c = {10004: 200, 10006: 300, 10008: 400}[_sid9c]
assert c9c.state["currencies"]["32"][0] == _amt9c, c9c.state["currencies"]
print("⑦① 七曜水晶(破坏箱) OK：地 sid=%s×%s / 水 sid=%s / 日版 sid=%s×%s"
      % (_sid9, _amt9, _sid9b, _sid9c, _amt9c))

# ①b ③⁷⁹j（2026-10-17 用户："撤退的时候耀晶片还是显示在这里"）：
# 撤退 259 的奖励卡**不再**显示耀晶片（撤销 ③⁷⁷k 的 [1,+N]）——
# 即使本局有获得，也回 cashGetStatus/cashCount = 0/0。
# （_gem_summary 本身仍保留：其它地方/将来要用；只是 push_reward 不再调用它。）
c9d = FakeConn({"dungeon_section": 2001, "dungeon_instance": 101,
                "dungeon_floor_idx": 0, "dungeon_floor_key": "101:2001",
                "dungeon_floor_name": "32009_00001"})
D._on_break_box(c9d, uid9)          # 打碎一个水晶
_amt_d = c9d.state["currencies"]["32"][0]
assert c9d.state["dungeon_loot"]["currency"]["32"] == _amt_d, \
    ("currency.grant 应记 dungeon_loot", c9d.state.get("dungeon_loot"))
_cs, _cc = D._gem_summary(c9d)
assert (_cs, _cc) == (1, _amt_d), (_cs, _cc)
D.push_reward(c9d, D.GAME_RETREAT, section_id=2001, rank="D")
_pd = [q for q in c9d.pushes if q[3] and q[3][0] == [D.C_REWARD]][-1]
assert _pd[3][1][3] == 0 and _pd[3][1][8] == 0, \
    ("撤退不应显示耀晶片（0/0）", _pd[3])
# 无获得同样 0/0
c9e = FakeConn({"dungeon_section": 2001, "dungeon_instance": 101,
                "dungeon_floor_idx": 0, "dungeon_floor_key": "101:2001",
                "dungeon_floor_name": "32009_00001"})
D.push_reward(c9e, D.GAME_RETREAT, section_id=2001, rank="D")
_pd2 = [q for q in c9e.pushes if q[3] and q[3][0] == [D.C_REWARD]][-1]
assert _pd2[3][1][3] == 0 and _pd2[3][1][8] == 0, _pd2[3]
print("⑦①b 撤退不显示耀晶片 OK：有/无获得都 [0, 0]（本局实际 +%s）"
      % _amt_d)

# ② ミラの宝物庫（3201-3204）：服务器往池图的锚点刷宝箱 → 开箱出ミラ。
# 晚⑨校正 + 晚⑪扩展：箱 id=22001(初/中級,池A)/22003(上/究極,池B)；上級金额
# 四档 {32k,48k,64k,80k}、究極 {48k,72k,96k,120k}；每池图 15 个；「古ぼけた鍵」
# (item112) 进本发 3、开箱**必须有键**（扣 1）、离本回收。
c10 = FakeConn({"dungeon_section": 3201, "dungeon_instance": 108,
                "dungeon_floor_idx": 0, "dungeon_floor_key": "108:3201",
                "dungeon_floor_name": _pool[0]})
objs10 = D._dyn_chest_objs(c10, _pool[0])
assert len(objs10) == 15, ("应刷 15 个宝箱", len(objs10))
assert all(o["22"] == 22001 and o["23"] == D.KIND_SALVAGE for o in objs10)
fp10 = json.loads(D.floor_payload(
    dict(D.DEFAULT_FLOOR, name=_pool[0], section=3201), c10))
assert len(fp10["6"]) == 15, ("floor_payload 的 6 应带 15 个动态宝箱", fp10["6"])
uid10 = int(objs10[0]["21"])
info10 = D.interact_info(c10, uid10)
assert info10 and info10.get("mira") and info10.get("salvage") == 22001, info10
IT.grant(c10, D.CHEST_KEY_IID, 3)      # 模拟进本发的 3 把
D._on_salvage(c10, uid10)
s10 = json.loads(c10.pushes[-1][4][0][2])
assert list(s10["currency"]) == ["16"], ("宝物庫宝箱=ミラ", s10)
assert 3500 <= s10["currency"]["16"] <= 8500, s10
assert IT.count(c10, D.CHEST_KEY_IID) == 2, "开箱应扣 1 把古ぼけた鍵"
# 晚⑩：再点一次（防连点）→ 回「真 id + 失败」空结果（回 "0" 客户端查表会出问题）
D._on_salvage(c10, uid10)
p_dup = c10.pushes[-1][4][0]
assert p_dup[0] == "22001" and p_dup[1] == "0", ("重复点击应回真 id+失败", p_dup)
# 已开的宝箱重建楼层时不再摆（removal 记账）
assert all(int(o["21"]) != uid10 for o in D._dyn_chest_objs(c10, _pool[0]))
# 离本回收：push_exit → 键清零 + 宝箱账作废
D.push_exit(c10)
assert IT.count(c10, D.CHEST_KEY_IID) == 0, "离本应回收古ぼけた鍵"
assert not c10.state.get("dyn_chest"), "离本后宝箱账应清空"

# ②a2 晚⑪/⑬：无「古ぼけた鍵」**开之前就拦下**（用户："应该在开之前就阻止玩家
# 开箱并弹窗提示（原版就是如此）"）。机制（设计表实锤）：salvage_group 的
# _prepareTrigger=56301（条件 = item112≥1）失败 → 56900（_aSysMsgId=1170
# 「アイテム『古ぼけた鍵』が必要です。」）→ 服务器推 C_TRIGGER [0, 56301]，
# 客户端自动链弹 1170。**不推 515**（不存在"打开空箱"观感）、不消耗不标记。
c10x = FakeConn({"dungeon_section": 3201, "dungeon_instance": 108,
                 "dungeon_floor_idx": 0, "dungeon_floor_key": "108:3201",
                 "dungeon_floor_name": _pool[1]})
objs10x = D._dyn_chest_objs(c10x, _pool[1])
uid10x = int(objs10x[0]["21"])
_n_before = len(c10x.pushes)
D._on_salvage(c10x, uid10x)              # 无键
_new = c10x.pushes[_n_before:]
trig = [q for q in _new if q[0] == R.C_TRIGGER]
assert trig and trig[-1][1] == [[512], [0, 56301]], \
    ("无键应推 trigger-failed 56301（客户端弹 1170）", _new)
assert not [q for q in _new
            if q[0] == R.C_DUNGEON and q[3] and q[3][0] == [D.C_SALVAGE]], \
    ("无键不应推 515（不再有'何も入っていない'空包）", _new)
assert IT.count(c10x, D.CHEST_KEY_IID) == 0
assert not D.interact_used(c10x, uid10x), "被拦的箱子不算用过（还能回来开）"
assert any(int(o["21"]) == uid10x
           for o in D._dyn_chest_objs(c10x, _pool[1])), "被拦的箱子应留在图上"
IT.grant(c10x, D.CHEST_KEY_IID, 1)       # 拿到钥匙后再开 → 成功
D._on_salvage(c10x, uid10x)
s10x = json.loads(c10x.pushes[-1][4][0][2])
assert list(s10x["currency"]) == ["16"] and \
    IT.count(c10x, D.CHEST_KEY_IID) == 0, s10x
print("⑦②a 无键拦下 OK（trigger-failed 56301→弹 1170；不消耗/不标记/箱子保留；"
      "有键后正常开）")

# ⑦②a3 handler 层（晚⑬ 实机定案）：点无键宝箱 → 必须回 **uid=0 空应答**
# ——通用 push_interact 的 enable=1 会让客户端 UpdateInteractiveState 把箱子
# Status=true（"已开"外观+开箱动画，用户实机"还是把箱子开掉了"的根因）；
# uid=0 空应答 = 客户端派发 OnInteractReply 解锁回合机，但按 uid 找对象落空 →
# 零副作用（对象不动、不播动画；两处 TryGetValue 守卫）。
c10h = FakeConn({"dungeon_section": 3201, "dungeon_instance": 108,
                 "dungeon_floor_idx": 0, "dungeon_floor_key": "108:3201",
                 "dungeon_floor_name": _pool[2]})
uid_h = int(D._dyn_chest_objs(c10h, _pool[2])[0]["21"])
H.h_dungeon(c10h, [], [], [[2], [uid_h, 3, 20, 20]], [["0", "0", "0"]])
_ac = [q for q in c10h.pushes
       if q[0] == R.C_DUNGEON and q[3] and q[3][0] == [D.C_INTERACT]]
assert _ac and _ac[-1][3] == [[D.C_INTERACT], [0, 3, 0, 0]], \
    ("无键应回 uid=0 空应答（enable=1/真 uid 会把箱子翻成已开）", _ac)
assert not [q for q in c10h.pushes
            if q[0] == R.C_DUNGEON and q[3] and q[3][0] == [D.C_SALVAGE]], \
    "无键不得推 515"
assert [q for q in c10h.pushes
        if q[0] == R.C_TRIGGER and q[1] == [[512], [0, 56301]]], "应推 56301 失败"
assert not D.interact_used(c10h, uid_h) and \
    any(int(o["21"]) == uid_h for o in D._dyn_chest_objs(c10h, _pool[2])), \
    "箱子应保持原样可再点"
# 有键时同一入口 → enable=1 应答 + 正常开箱 515 + 扣键
c10i = FakeConn({"dungeon_section": 3201, "dungeon_instance": 108,
                 "dungeon_floor_idx": 0, "dungeon_floor_key": "108:3201",
                 "dungeon_floor_name": _pool[2]})
uid_i = int(D._dyn_chest_objs(c10i, _pool[2])[0]["21"])
IT.grant(c10i, D.CHEST_KEY_IID, 1)
H.h_dungeon(c10i, [], [], [[2], [uid_i, 3, 20, 20]], [["0", "0", "0"]])
_ac2 = [q for q in c10i.pushes
        if q[0] == R.C_DUNGEON and q[3] and q[3][0] == [D.C_INTERACT]]
assert _ac2 and _ac2[-1][3][1][3] == 1, ("有键应回 enable=1", _ac2)
assert [q for q in c10i.pushes
        if q[0] == R.C_DUNGEON and q[3] and q[3][0] == [D.C_SALVAGE]], "有键应开箱"
assert IT.count(c10i, D.CHEST_KEY_IID) == 0
print("⑦②a3 handler 拦下 OK：无键→enable=0 应答+56301（无 515）；有键→enable=1+开箱")

# ②b 究極（3203）：箱 id=22003、金额 ∈ 48k/72k/96k/120k
_pool3 = D._section_floors()["3203"]
c10b = FakeConn({"dungeon_section": 3203, "dungeon_instance": 108,
                 "dungeon_floor_idx": 0, "dungeon_floor_key": "108:3203",
                 "dungeon_floor_name": _pool3[0]})
objs10b = D._dyn_chest_objs(c10b, _pool3[0])
assert objs10b and all(o["22"] == 22003 for o in objs10b), objs10b[:2]
uid10b = int(objs10b[0]["21"])
IT.grant(c10b, D.CHEST_KEY_IID, 1)
D._on_salvage(c10b, uid10b)
s10b = json.loads(c10b.pushes[-1][4][0][2])
assert list(s10b["currency"]) == ["16"] and \
    s10b["currency"]["16"] in D.DYN_CHEST_MIRA[3203], s10b

# ②c 上級（3202）：箱 id=22003（同池 B）、金额 ∈ {32000,48000,64000,80000}
c10c = FakeConn({"dungeon_section": 3202, "dungeon_instance": 108,
                 "dungeon_floor_idx": 0, "dungeon_floor_key": "108:3202",
                 "dungeon_floor_name": _pool3[0]})
objs10c = D._dyn_chest_objs(c10c, _pool3[0])
assert objs10c and all(o["22"] == 22003 for o in objs10c), objs10c[:2]
uid10c = int(objs10c[0]["21"])
IT.grant(c10c, D.CHEST_KEY_IID, 1)
D._on_salvage(c10c, uid10c)
s10c = json.loads(c10c.pushes[-1][4][0][2])
assert s10c["currency"]["16"] in D.DYN_CHEST_MIRA[3202], s10c
# 初級（3204）：箱 id=22001（同池 A）
c10d = FakeConn({"dungeon_section": 3204, "dungeon_instance": 108,
                 "dungeon_floor_idx": 0, "dungeon_floor_key": "108:3204",
                 "dungeon_floor_name": _pool[2]})
objs10d = D._dyn_chest_objs(c10d, _pool[2])
assert objs10d and all(o["22"] == 22001 for o in objs10d), objs10d[:2]

# 非米拉 section 不刷
c11 = FakeConn({"dungeon_section": 3601, "dungeon_instance": 109,
                "dungeon_floor_idx": 0})
assert D._dyn_chest_objs(c11, "36001_00001") == []
print("⑦② 宝物庫宝箱 OK：15 个/箱 id 22001(初·中)/22003(上·究)/开箱扣鍵/"
      "四档 %s ミラ" % s10b["currency"]["16"])

# ③ 计略の森的两枚"查无掉落"采掘点：就近映射（60004→60001 的素材池）
f80 = "80001_00001"
u60004 = next(int(u) for u, e in D.FLOOR_INTERACTS[f80].items()
              if e.get("salvage") == 60004)
c13 = FakeConn({"dungeon_section": 8001, "dungeon_instance": 110,
                "dungeon_floor_idx": 0, "dungeon_floor_key": "110:8001"})
D._on_salvage(c13, u60004)
s13 = json.loads(c13.pushes[-1][4][0][2])
assert s13["item"], ("60004 应兜底出 60001 的素材池", s13)
print("⑦③ 采掘兜底 OK：s60004 → %s" % s13["item"])

# ④ 破坏箱兜底：b7053（剧情层，giftbox/itemdrop 均无行）→ 兜底 5005 耀晶片包
fl53 = D._section_floors().get("53") or []
f53 = "70053_00001"
assert f53 in fl53, fl53
c14 = FakeConn({"dungeon_section": 53, "dungeon_instance": 0,
                "dungeon_floor_idx": fl53.index(f53),
                "dungeon_floor_key": "0:53"})
uid14 = int(next(u for u, e in D.FLOOR_INTERACTS[f53].items()
                 if e.get("kind") == D.KIND_BREAKBOX and e.get("box")))
D._on_break_box(c14, uid14)
p14 = [q for q in c14.pushes if q[3] and q[3][0] == [D.C_BREAK_BOX]]
assert p14 and p14[-1][4][0][0] == "1" and p14[-1][4][0][2] == "5005", \
    ("b7053 应兜底 5005", p14)
print("⑦④ 破坏箱兜底 OK：b7053 → 5005（success=1，sid 换成 5005）")

# ---------- ⑦⑤ 副本节掉落池（2026-10-14 晚⑨；2026-10-15 钥匙改固定 5） ----------
# 设计 itemdrop 按 section 给副本特色掉落：3201-3204=古ぼけた鍵×1~5 抽一格
# （**2026-10-15 用户口径：宝物庫道中怪改固定掉 5 把**，不再走抽格——
#  _SECTION_DROP_ROLLS 里 3201-3204 已移除，见 rewards._MIRA_KILL_KEYS）；
# 3601-3604=シルバー/ブロンズ推薦状。战斗结算对"探索中"的每只怪追加抽。
import rewards as RW
_o1 = {"currency": {}, "items": {}, "roles": {}}
RW.roll_itemdrop_into(3201, _o1)     # 表本身仍在（抽格函数不再被 battle_reward 用）
assert list(_o1["items"]) == [112] and 1 <= _o1["items"][112] <= 5, _o1
_o2 = {"currency": {}, "items": {}, "roles": {}}
RW.roll_itemdrop_into(3601, _o2)
assert _o2["items"] and set(_o2["items"]) <= {1113, 1116}, _o2
assert RW._SECTION_DROP_ROLLS.get(3601) == 4 and 3201 not in RW._SECTION_DROP_ROLLS, \
    "宝物庫不再走抽格（改固定 5 把）；みっしぃ 4 抽/击"
assert RW._MIRA_KILL_KEYS == 5, RW._MIRA_KILL_KEYS
print("⑦⑤ 节掉落池 OK：3201 表仍在（键×%s）/ 3601→推荐状 %s / 宝物庫固定 %s 把"
      % (_o1["items"][112], dict(_o2["items"]), RW._MIRA_KILL_KEYS))

# ---------- ⑦⑤b 晚⑮：BOSS 掉落（cls>=2 不掉节钥匙；giftbox 非货币槽必发） ----------
# 用户："米拉副本第二层BOSS的掉落不对"。设计数据：
#   ドン様 100252：itemdrop252 = 三色玄米(80009)×1；giftbox252 = 心眼1(310501)×1
#   + 七属性耀晶片 5/5/5/5/6/5/5。旧代码只取 giftbox 的货币槽 → 心眼1 丢失。
#   wiki："道中のモンスターから鍵が3～5個ドロップ" → BOSS 不参与节钥匙掉落。
_ex_g = RW.enemy_gift_extras(100252)
assert _ex_g["items"].get(310501) == 1, ("ドン様 giftbox 应含心眼1×1", _ex_g)
assert not _ex_g["currency"], ("货币槽由 enemy_sepith 走，不重复", _ex_g)
c_boss = FakeConn({"quests": {}, "currencies": {}, "roles_owned": [201],
                   "dungeon_section": 3203, "dungeon_instance": 108,
                   "battle_mobs": {"roles": [100252], "uids": ["b1"],
                                   "group": 3214, "lv": 1, "cls": 2}})
_r = RW.battle_reward(c_boss)
_js = json.dumps(_r, ensure_ascii=False)
assert '"112"' not in _js and "310501" in _js and "80009" in _js, \
    ("BOSS：无钥匙、有心眼1+三色玄米", _js[:300])
# 道中怪（cls=0/1）：固定掉 5 把钥匙（2026-10-15），且入账进**リュック(2)**
# （探索中获得——副本背包可见；用户实报"战斗获得道具没有显示在背包里"）
c_mid = FakeConn({"quests": {}, "currencies": {}, "roles_owned": [201],
                  "dungeon_section": 3203, "dungeon_instance": 108,
                  "battle_mobs": {"roles": [100409], "uids": ["m1"],
                                  "group": 3223, "lv": 2, "cls": 1}})
_r2 = RW.battle_reward(c_mid)
assert _r2["items"].get("112") == 5, \
    ("道中怪应固定掉 5 把钥匙", json.dumps(_r2, ensure_ascii=False)[:200])
_rec112 = c_mid.state.get("items", {}).get("112")
assert _rec112 and int(_rec112["bp"]) == 2, \
    ("探索中掉落的钥匙应进リュック(bp=2)", _rec112)
print("⑦⑤b BOSS 掉落 OK：不掉钥匙、心眼1/三色玄米在；道中怪固定 5 把（入リュック）")

# ---------- ⑦⑤b2 ③⁷⁹b：咪西 BOSS 角色掉落 → 同数量推荐状 ----------
# 用户 2026-10-17："咪西副本关底掉落改成同等的推荐状（掉1只咪西→对应20张，
# 2只→40）"。itemdrop 3614 的 type3 = 角色 65（シルバーみっしぃ★2）→
# 1114（シルバーみっしぃ★2の推薦状）×20；3607 = 64×1 + 64×2 → 1113×60。
_c_rb = FakeConn({"quests": {}, "currencies": {}, "roles_owned": [201, 65],
                  "dungeon_section": 3604, "dungeon_instance": 109,
                  "battle_mobs": {"roles": [108504], "uids": ["b1"],
                                  "group": 3614, "lv": 1, "cls": 2}})
_rb = RW.battle_reward(_c_rb)
assert _rb["items"].get("1114") == 20, \
    ("1 只咪西应换 20 张推荐状", _rb)
assert not _c_rb.state.get("battle_role_gain"), \
    ("推荐状路径不应再弹角色获得", _c_rb.state.get("battle_role_gain"))
_c_r2 = FakeConn({"quests": {}, "currencies": {}, "roles_owned": [201],
                  "dungeon_section": 3602, "dungeon_instance": 109,
                  "battle_mobs": {"roles": [108504], "uids": ["b2"],
                                  "group": 3607, "lv": 1, "cls": 2}})
_r2 = RW.battle_reward(_c_r2)
assert _r2["items"].get("1113") == 60, \
    ("3607 = 64×1 + 64×2 共 3 只 → 60 张推荐状", _r2)
print("⑦⑤b2 咪西 BOSS 掉落 OK：角色 → 推荐状 ×20/只")

# ⑦⑤c 2026-10-15：究極刷箱 20 个（3203）；其余难度 15
c_box3 = FakeConn({"dungeon_section": 3203, "dungeon_instance": 108,
                   "dungeon_floor_idx": 0, "dungeon_floor_key": "108:3203"})
_boxes3 = D._dyn_chests(c_box3, _pool3[0])
assert len(_boxes3) == 20, ("究極应刷 20 箱", len(_boxes3))
c_box1 = FakeConn({"dungeon_section": 3201, "dungeon_instance": 108,
                   "dungeon_floor_idx": 0, "dungeon_floor_key": "108:3201"})
_boxes1 = D._dyn_chests(c_box1, _pool[1])
assert len(_boxes1) == 15, ("其余难度仍 15 箱", len(_boxes1))
print("⑦⑤c 刷箱数 OK：究極 20 / 中级 15")

# ⑦⑤d grant_result 的探索语境（2026-10-15）：道具进リュック(2)
c_gr = FakeConn({"dungeon_section": 3203, "dungeon_instance": 108,
                 "quests": {}, "currencies": {}})
RW.grant_result(c_gr, {"currency": {}, "items": {80009: 2}, "roles": {}}, tag="t")
_rg = c_gr.state.get("items", {}).get("80009")
assert _rg and int(_rg["bp"]) == 2, ("探索中奖励道具应进リュック", _rg)
# 非探索语境照旧进倉庫
c_gr2 = FakeConn({"quests": {}, "currencies": {}})
RW.grant_result(c_gr2, {"currency": {}, "items": {80009: 2}, "roles": {}}, tag="t")
_rg2 = c_gr2.state.get("items", {}).get("80009")
assert _rg2 and int(_rg2["bp"]) == IT.bag_for_item(80009), _rg2
print("⑦⑤d grant_result 背包语境 OK：探索→リュック / 非探索→倉庫")

print("ALL OK")
