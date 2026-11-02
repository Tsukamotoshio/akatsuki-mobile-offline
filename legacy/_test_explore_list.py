# -*- coding: utf-8 -*-
"""一次性功能测试（2026-10-14 下午⑲）：普通探索地列表（一般探索）。

背景：用户"主界面点探索地只会出现上一次进过的探索地"——mock 对
GetList(城市行 dungeon_id)（クロスベル市=12）只回当前 section 一条。
本测覆盖修复后的行为：

  ① explore_sections：全 21 站点（③⁵⁹ 扩表）的 instance→section 段；
     A/B=11/12、巨石南+西=15、星見=27…；未登记 instance → []。
  ② GetList（S_DUNGEON 6）：instance 12 → 18 条（5007-5012 + 5031-5042）、
     enable 按 ③⁵⁹ 解锁门（夹具：任务106/204 完成 → A/B 首关各开，其余锁）、
     clear 按 dgn_cleared；未登记 → 老路径。
  ③ floors_of：普通探索地 = [池抽 1 张 → BOSS 单间层] 二层链（同宝物庫模型）：
     5031 → 池 50401 / BOSS 50451_00000；抽签落账、同局重进沿用、
     换 section（新一局）重抽。
  ④ explore_runs.json 342 个 stage（全 21 站点）的池/BOSS 文件在 webroot
     真实存在；池变体全 5 个。
"""
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dungeon as D
import handlers as H
import rpc_ids as R

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class FakeConn:
    def __init__(self, state=None):
        self.state = dict(state or {})
        self.pushes = []

    def push(self, module, uint32=None, uint64=None, sint32=None, strings=None):
        self.pushes.append((module, uint32, uint64, sint32, strings))


# ---------- ① 映射表 ----------
assert D.explore_sections(12) == list(range(5007, 5013)) + list(range(5031, 5043))
assert D.explore_sections(11) == D.explore_sections(12), "11/12 同名（A/B 両区画）"
assert D.explore_sections(25) == list(range(5001, 5007)), "東ボース"
assert D.explore_sections(13) == list(range(5022, 5031)), "王都地下水路"
assert D.explore_sections(14) == list(range(5043, 5055)), "リッター街道"
assert D.explore_sections(15) == list(range(5013, 5022)) + list(range(5136, 5154)), \
    "巨石の砦 南+西（③⁵⁹ 扩表）"
assert D.explore_sections(20) == list(range(5055, 5070)), "マインツ鉱山"
assert D.explore_sections(19) == list(range(5070, 5085)), "太陽の砦"
assert D.explore_sections(17) == list(range(5100, 5118)), "碧苔遺跡"
assert D.explore_sections(21) == list(range(5217, 5238)), "廃棄アパート"
assert D.explore_sections(27) == list(range(5259, 5280)), "星見の塔（解禁）"
assert D.explore_sections(30) == list(range(5322, 5343)), "紺碧の塔"
assert D.explore_sections(9999) == []
print("① 映射 OK：12=%d 节 / 25=%d / 20=%d / 未登记=[]"
      % (len(D.explore_sections(12)), len(D.explore_sections(25)),
         len(D.explore_sections(20))))

# ---------- ② GetList ----------
_Q_FIX = {"106": {"status": 4}, "204": {"status": 4}}
c = FakeConn({"quests": dict(_Q_FIX), "player_lv": 30})
H.h_dungeon(c, [], [], [[6], [12]], [])
p = c.pushes[-1]
assert p[0] == R.C_DUNGEON and p[3] == [[262], [12]], "GetList 应答形状 %s" % (p,)
secs = json.loads(p[4][0][0])
want = list(range(5007, 5013)) + list(range(5031, 5043))
assert [s["1"] for s in secs] == want, [s["1"] for s in secs]
assert all(s["9"] is False and s["10"] is True for s in secs)
en = {s["1"]: s["8"] for s in secs}
assert en[5007] is True and en[5031] is True, "A/B 区画首关各开"
assert sum(1 for v in en.values() if v) == 2, en
print("② GetList OK：instance 12 -> %d 条（5007/5031 解锁，其余按门锁定）"
      % len(secs))

# clear 标记按 dgn_cleared + 逐级推进（通关 5031 -> 5032 解锁）
c2 = FakeConn({"dgn_cleared": [5031], "quests": dict(_Q_FIX), "player_lv": 30})
H.h_dungeon(c2, [], [], [[6], [12]], [])
secs2 = json.loads(c2.pushes[-1][4][0][0])
assert [s["9"] for s in secs2 if s["1"] == 5031] == [True], secs2
assert all(s["9"] is False for s in secs2 if s["1"] != 5031)
en2 = {s["1"]: s["8"] for s in secs2}
assert en2[5031] is True and en2[5032] is True and en2[5033] is False, en2
print("②b clear 标记 OK：dgn_cleared=[5031] -> 9=True；5032 推进解锁")

# 未登记 instance → 老路径（回 state section）
c3 = FakeConn({"dungeon_section": 3203})
H.h_dungeon(c3, [], [], [[6], [9999]], [])
secs3 = json.loads(c3.pushes[-1][4][0][0])
assert [s["1"] for s in secs3] == [3203]
print("②c 未登记 OK：instance 9999 -> [3203]（老路径）")

# ---------- ③ 楼层链 ----------
assert len(D._explore_runs()) == 342, len(D._explore_runs())
# 中級（tier1）= 1 普通层 + BOSS（5031 = B区画・中級-1）
c4 = FakeConn({"dungeon_section": 5031})
fl = D.floors_of(c4)
assert len(fl) == 2 and fl[1] == "50451_00000", fl
assert fl[0] in D._explore_runs()["5031"]["pools"][0], fl
assert c4.state.get("dungeon_floor_names") == [fl[0]], "抽签应落账"
# 同局重进（重连/场景重载）沿用同一张池图
fl_again = D.floors_of(c4)
assert fl_again[0] == fl[0] and fl_again[1] == fl[1], (fl, fl_again)
# A 区画中級-1 → 池 50101 / BOSS 50151
c5 = FakeConn({"dungeon_section": 5007})
fl5 = D.floors_of(c5)
assert fl5[1] == "50151_00000" and fl5[0].startswith("50101_"), fl5
print("③ 楼层链 OK：5031 -> [%s, 50451_00000]；5007 -> [%s, 50151_00000]"
      % (fl[0], fl5[0]))

# ③c ③⁶⁰ 多层：上級 = 2 普通层 + BOSS；究極 = 3 普通层 + BOSS
c8 = FakeConn({"dungeon_section": 5003})
fl8 = D.floors_of(c8)
assert len(fl8) == 3 and fl8[2] == "50053_00000", fl8
assert fl8[0].startswith("50002_") and fl8[1].startswith("50003_"), fl8
c9 = FakeConn({"dungeon_section": 5005})
fl9 = D.floors_of(c9)
assert len(fl9) == 4 and fl9[3] == "50055_00000", fl9
assert [x[:5] for x in fl9[:3]] == ["50004", "50005", "50006"], fl9
# 同局重进沿用全部层的抽签
fl9b = D.floors_of(c9)
assert fl9b == fl9, (fl9, fl9b)
print("③c 多层 OK：5003(上) -> %d 层；5005(究) -> %d 层（%s）"
      % (len(fl8), len(fl9), "/".join(x[:5] for x in fl9[:3])))

# S_ENTER 进本：floor_payload 用池图；换 section 新一局重抽
# （2026-10-30 安全审计：S_ENTER 会校验探索地解锁，测试用已通关标记放行）
c6 = FakeConn({"dgn_cleared": [5031, 5032]})
H.h_dungeon(c6, [], [], [[0], [12, 5031]], [])
assert c6.state.get("dungeon_section") == 5031
assert c6.state.get("dungeon_instance") == 12
enter = [q for q in c6.pushes if q[0] == R.C_DUNGEON and q[3]
         and q[3][0] == [256]]
assert enter, [q[3] for q in c6.pushes if q[0] == R.C_DUNGEON]
pj = enter[-1][4][0][0]
fl6 = D.floors_of(c6)
assert fl6[0] in pj and fl6[1] == "50451_00000", (fl6, pj[:100])
old_name = fl6[0]
H.h_dungeon(c6, [], [], [[0], [12, 5032]], [])   # 换 section = 新一局
fl7 = D.floors_of(c6)
assert fl7[1] == "50452_00000" and fl7[0] in D._explore_runs()["5032"]["pools"][0], fl7
assert c6.state.get("dungeon_floor_names") == [fl7[0]], "新一局应重抽并落账"
print("③b S_ENTER OK：5031 池 %s -> 5032 池 %s（新一局重抽；同为中級块 50401）"
      % (old_name, fl7[0]))

# ---------- ④ 文件存在 ----------
HITS = glob.glob(os.path.join(ROOT, "webroot", "**",
                              "data_dungeon_floor_json_*.unity3d"), recursive=True)
NAMES = set(os.path.basename(x).replace("data_dungeon_floor_json_", "").replace(
    ".unity3d", "") for x in HITS)
missing = []
n_files = 0
for sid, e in D._explore_runs().items():
    for pl in e["pools"]:
        assert len(pl) == 5, (sid, pl)
        for n in pl:
            n_files += 1
            if n not in NAMES:
                missing.append(n)
    n_files += 1
    if e["boss"] not in NAMES:
        missing.append(e["boss"])
assert not missing, missing[:8]
print("④ 文件 OK：%d stage 的 %d 个池/BOSS 楼层文件全在"
      % (len(D._explore_runs()), n_files))

print("ALL OK")
