"""楼层数据工具（design/dungeon_floors.py）：楼层文本的解析，和写给服务器的内容。手写的文本和小表。"""
import importlib.util
import os

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "dungeon_floors", os.path.join(os.path.dirname(os.path.dirname(HERE)), "design", "dungeon_floors.py"))
F = importlib.util.module_from_spec(spec)
spec.loader.exec_module(F)

NORMAL = "\r\n".join([
    "$Model_Char=uc010_07,nm031_01", "$Model_Item=obj006_01",
    "RNode=4", "Room=outs_108", "Rotate=90", "ModelName=outs_108", "BuildType=16",
    "$C19_31=1,", "$C18_30=1,10700114:0:obj006_01:7:270:", "$C15_32=1,10100155:70801:empty:1:0:", "$C12_28=0,",
    "$C12_31=1,10500160:0:empty:5:0:", "$C12_32=1,10300161:0:obj018_01:3:90:",
    "RNode=5", "Room=outs_202", "Rotate=270", "ModelName=outs_202", "BuildType=16",
    "$C28_29=1,10600114:1001:empty:6:0:0", "$C30_30=1,10400120:0:obj036_01:4:0:0&1&", "$C31_30=1,10200121:1005:obj005_01:2:180:0",
    "$C32_30=1,10100199:70899:empty:1:0:", ""])
BOSS = "$Model_Char=sc033_01\nRNode=1\nRoom=outs_301\nRotate=0\nModelName=outs_301\nBuildType=16\n$C5_5=1,10100119:70803:empty:1:0:\n$C4_3=1,10500180:0:empty:5:0:\n"


class Design:
    tables = {
        "dgn_section_info": {1001: {"_difficulty": 1, "_secNameId": 9}, 1002: {"_difficulty": 2, "_secNameId": 9}},
        "mob_group": {70801: {"_skin": "uc010_07", "_mobClass": 0}, 70803: {"_skin": "sc033_01", "_mobClass": 2},
                      70899: {"_skin": "zz999_01", "_mobClass": 0}},
        "role_model_info": {1: {"_battleModel": "uc010_07/uc010_07"}, 2: {"_battleModel": "sc033_01/sc033_01"},
                            3: {"_battleModel": "sc033_02/sc033_02"}},
        "role": {r["_id"]: r for r in (
            {"_id": 9901, "_modelInfo": 1, "_rarity": 1, "_hp": 160.0, "_spd": 20.0, "_commonAtk": 1},     # 玩家用的形态：不选
            {"_id": 105016, "_modelInfo": 1, "_rarity": 0, "_hp": 950.0, "_spd": 18.0, "_commonAtk": 8612},
            {"_id": 105003, "_modelInfo": 1, "_rarity": 0, "_hp": 450.0, "_spd": 16.0, "_commonAtk": 8611},
            {"_id": 109505, "_modelInfo": 1, "_rarity": 0, "_hp": 0.0, "_spd": 0.0, "_commonAtk": 0},      # 没有数值的占位行
            {"_id": 107027, "_modelInfo": 1, "_rarity": 0, "_hp": 10.0, "_spd": 15.0, "_commonAtk": 1},    # HP 10 的模板行
            {"_id": 350041, "_modelInfo": 2, "_rarity": 0, "_hp": 1200.0, "_spd": 15.0, "_commonAtk": 8052},
            {"_id": 350042, "_modelInfo": 3, "_rarity": 0, "_hp": 5.0, "_spd": 15.0, "_commonAtk": 8052})},  # 别的模型
    }

    def table(self, name):
        return self.tables[name]


def test_parse_reads_models_rooms_cells_and_interactables():
    floor = F.parse(NORMAL)
    assert floor["chars"] == ["uc010_07", "nm031_01"] and floor["items"] == ["obj006_01"]
    assert [(r["node"], r["room"], r["rotate"], r["model"], r["build_type"], len(r["cells"])) for r in floor["rooms"]] == [
        (4, "outs_108", 90, "outs_108", 16, 6), (5, "outs_202", 270, "outs_202", 16, 4)]
    first = floor["rooms"][0]["cells"]
    assert first[0] == {"x": 19, "y": 31, "walk": True, "interact": None} and first[3]["walk"] is False
    assert first[1]["interact"] == {"uid": 10700114, "sid": 0, "model": "obj006_01", "kind": 7, "dir": 270, "params": []}
    assert floor["rooms"][1]["cells"][1]["interact"]["params"] == ["0", "1", ""]         # 和客户端一样照 & 切，不丢空的
    assert len(F.interacts(floor)) == 8


def test_groups_pick_the_weakest_enemy_role_with_the_same_model():
    out = F.build({"30001_00001": NORMAL, "30002_00000": BOSS}, Design())
    assert out["groups"] == {"70801": 105003, "70803": 350041}                                  # 70899 找不到同模型的角色


def test_build_lists_sections_with_both_floors_and_each_floor_once():
    texts = {"30001_00002": NORMAL, "30001_00001": NORMAL, "30002_00000": BOSS, "30003_00001": NORMAL,
             "20001_00001": NORMAL, "20002_00000": BOSS}
    out = F.build(texts, Design())
    assert out["sections"]["1001"] == {"pool": ["30001_00001", "30001_00002"], "boss": "30002_00000"}
    assert "1002" not in out["sections"]                                                        # 没有头目层
    assert out["sections"]["8"] == out["sections"]["101"] == {"pool": ["20001_00001"], "boss": "20002_00000"}   # 共用楼层
    assert sorted(out["floors"]) == ["20001_00001", "20002_00000", "30001_00001", "30001_00002", "30002_00000"]
    assert out["floors"]["30001_00001"]["born"] == 10500160 and out["floors"]["30001_00001"]["born_at"] == [12, 31]
    assert out["floors"]["30002_00000"]["born"] == 10500180
    assert [10600114, 6, 1001, "empty", ["0"]] in out["floors"]["30001_00001"]["interacts"]               # 手游自己的 Kind


def test_every_section_maps_to_its_own_pair_except_the_shared_one():
    events = {s: p for s, p in F.SECTIONS.items() if 1000 < s < 2000}                   # 活动副本：除了共用的一对，各自一对
    pairs = list(events.values())
    assert len(events) == 42 and len(set(pairs)) == 41 and F.SECTIONS[1020] == F.SECTIONS[1024]
    floors = [f for p in set(pairs) for f in p]
    assert len(floors) == len(set(floors)) == 82
    assert F.SECTIONS[8] == F.SECTIONS[101] == (20001, 20002)                     # ジオフロント-訓練場（两个 section 同一个地方）
    # 有依据的几行钉住，免得手写表抄错
    assert F.SECTIONS[1001] == (30001, 30002) and F.SECTIONS[1004] == (30007, 30008) and F.SECTIONS[1005] == (30009, 30010)
    assert F.SECTIONS[1007] == (30013, 30014) and F.SECTIONS[1008] == (30015, 30016) and F.SECTIONS[1012] == (30031, 30032)
    assert F.SECTIONS[1013] == (30034, 30033) and F.SECTIONS[1020] == (30047, 30048) and F.SECTIONS[1042] == (30205, 30206)


def test_a_floor_cut_in_two_names_what_cannot_be_reached():
    row = lambda broken: "RNode=0\n" + "\n".join("$C%d_0=%d,%s" % (x, x not in broken, {0: "1:0:e:5:0:", 2: "2:0:g:3:0:", 4: "3:7:e:1:0:", 6: "4:0:o:4:0:"}.get(x, "")) for x in range(7))
    assert F.cut_off(F.parse(row({2}))) == []                                        # 门挡着的能过
    assert F.cut_off(F.parse(row({1}))) == [3, 4] and F.cut_off(F.parse(row({3, 4, 5}))) == [3, 4]
    assert F.cut_off(F.parse(row({5, 6}))) == [4] and F.cut_off(F.parse(row({6}))) == []
