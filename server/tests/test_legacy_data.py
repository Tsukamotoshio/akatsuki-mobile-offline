"""数据换源工具（legacy_data/）：假的 UnityPy 怎么把手游表喂给旧导出脚本，以及构建目录的准备和收尾。用临时目录里的小表，不读游戏数据。"""
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(os.path.dirname(HERE)), "legacy_data")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write(folder, name, rows):
    with open(os.path.join(folder, name + ".json"), "w", encoding="utf-8") as f:
        json.dump(rows, f)


def test_shim_serves_merged_tables_like_typetrees(tmp_path, monkeypatch):
    design = tmp_path / "design"
    design.mkdir()
    write(design, "quest", [{"_id": 1, "_name": 10, "_repeatable": False}, {"_id": 2, "_name": 20, "_repeatable": True}])
    write(design, "quest_JAPAN", [{"_id": 2, "_name": 21, "_repeatable": True}, {"_id": 3, "_name": 30, "_repeatable": False}])
    write(design, "quest_ZHTW", [{"_id": 1, "_name": 99, "_repeatable": True}])          # 别的地区版：不合并
    write(design, "text", [{"_id": 5, "_text": "基础"}])
    write(design, "text_jp", [{"_id": 5, "_text": "日文"}])
    monkeypatch.setenv("MOBILE_DESIGN", str(design))
    shim = load("fake_unitypy", os.path.join(TOOL, "shim", "UnityPy", "__init__.py"))

    web = tmp_path / "webroot" / "design"
    web.mkdir(parents=True)
    for name in ("quest", "text"):
        (web / (name + ".tbl")).write_text("")

    [obj] = shim.load(str(web / "quest.tbl")).objects                                 # 一张表一个占位文件
    assert obj.type.name == "MonoBehaviour"
    tree = obj.read_typetree()
    assert tree["m_Name"] == "quest"
    assert tree["_rows"] == [{"_id": 1, "_name": 10, "_repeatable": 0}, {"_id": 2, "_name": 21, "_repeatable": 1},
                             {"_id": 3, "_name": 30, "_repeatable": 0}]                  # JAPAN 覆盖、追加；布尔变整数
    assert shim.load(str(web / "text.tbl")).objects[0].read_typetree()["_rows"] == [{"_id": 5, "_text": "日文"}]
    # 脚本里写死的包名（design_2.unity3d 之类）：给全部表
    assert [o.read_typetree()["m_Name"] for o in shim.load(str(web / "design_2.unity3d")).objects] == ["quest", "text"]
    # 设计表以外的资源包：空的
    assert shim.load(str(tmp_path / "webroot" / "data" / "floor.unity3d")).objects == []


def test_build_helpers(tmp_path, monkeypatch):
    build = load("legacy_data_build", os.path.join(TOOL, "build.py"))
    design = tmp_path / "design"
    design.mkdir()
    for name in ("trigger", "trigger_JAPAN", "quest", "text_jp", "giftbox_ZHTW"):
        write(design, name, [])
    assert build.table_names(str(design)) == ["giftbox", "quest", "text", "trigger"]
    assert build.nonzero({"_id": 7, "a": 0, "b": "", "c": [0, 0], "d": [0, 3], "e": False, "f": None}) == {"_id": 7, "d": [0, 3]}

    # 撤销原作者的数据补丁：改过的行按原表写回；原表没有的行、别的行都不动
    write(design, "trigger", [{"_id": 110097, "_cLevelLv1Val": 999, "_x": 0, "_flags": [True, False]}, {"_id": 5, "_y": 1}])
    write(design, "quest", [{"_id": 10518, "_recommendedLv": 999}])
    servers = tmp_path / "servers"
    servers.mkdir()
    patched = {"trigger": {"110097": {"_id": 110097, "_cLevelLv1Val": 46}, "5": {"_id": 5, "_y": 1}},
               "quest": {"10518": {"_id": 10518, "_recommendedLv": 46}}}
    (servers / "design_data.json").write_text(json.dumps(patched), encoding="utf-8")
    assert build.undo_patches(str(servers), str(design)) == 2
    assert "UnityPy" not in sys.modules or "legacy_data" not in (getattr(sys.modules["UnityPy"], "__file__", "") or "")
    assert json.loads((servers / "design_data.json").read_text(encoding="utf-8")) == {
        "trigger": {"110097": {"_id": 110097, "_cLevelLv1Val": 999, "_flags": [1, 0]}, "5": {"_id": 5, "_y": 1}},
        "quest": {"10518": {"_id": 10518, "_recommendedLv": 999}}}                    # 列表里的布尔也转成整数


def test_collect_install_restore_never_touch_saves_or_tracked_files(tmp_path, monkeypatch):
    build = load("legacy_data_build3", os.path.join(TOOL, "build.py"))
    monkeypatch.setattr(build, "tracked_data", lambda: ["tutorials.json"])
    legacy, servers, out, backup = (tmp_path / n for n in ("legacy", "servers", "out", "backup"))
    for d in (legacy, servers):
        d.mkdir()
    monkeypatch.setattr(build, "LEGACY", str(legacy))
    (legacy / "save_state.json").write_text("存档", encoding="utf-8")
    (legacy / "save_state.json.bak").write_text("存档备份", encoding="utf-8")
    (legacy / "tutorials.json").write_text("手写", encoding="utf-8")
    (legacy / "role_defs.json").write_text("PC 角色", encoding="utf-8")
    (legacy / "avg_tails.json").write_text("PC 剧情", encoding="utf-8")                                  # 这次不会重新生成的

    (servers / "tutorials.json").write_text("脚本重写的", encoding="utf-8")
    (servers / "role_defs.json").write_text("手游角色", encoding="utf-8")
    (servers / "skill_range.json").write_text("手游新增", encoding="utf-8")
    (servers / "save_state.json").write_text("构建目录里冒出来的存档", encoding="utf-8")
    made, rewritten = build.collect(str(servers), str(out))
    assert made == ["role_defs.json", "skill_range.json"] and rewritten == ["tutorials.json"]

    build.install(str(out), str(legacy), str(backup))
    assert (legacy / "role_defs.json").read_text(encoding="utf-8") == "手游角色" and (legacy / "skill_range.json").exists()
    assert (legacy / "save_state.json").read_text(encoding="utf-8") == "存档" and (legacy / "tutorials.json").read_text(encoding="utf-8") == "手写"
    assert sorted(os.listdir(backup)) == ["avg_tails.json", "installed.json", "role_defs.json"]
    (out / "role_defs.json").write_text("手游角色 v2", encoding="utf-8")
    build.install(str(out), str(legacy), str(backup))                                # 第二次装入：备份还是 PC 的那份
    assert (backup / "role_defs.json").read_text(encoding="utf-8") == "PC 角色" and (legacy / "role_defs.json").read_text(encoding="utf-8") == "手游角色 v2"

    build.restore(str(legacy), str(backup))
    assert (legacy / "role_defs.json").read_text(encoding="utf-8") == "PC 角色" and not (legacy / "skill_range.json").exists()
    assert (legacy / "avg_tails.json").read_text(encoding="utf-8") == "PC 剧情" and (legacy / "save_state.json").read_text(encoding="utf-8") == "存档"
    assert (legacy / "save_state.json.bak").read_text(encoding="utf-8") == "存档备份" and not (legacy / "installed.json").exists()


def test_run_step_reports_missing_script(tmp_path):
    build = load("legacy_data_build2", os.path.join(TOOL, "build.py"))
    assert build.run_step(str(tmp_path), "no_such_script.py", str(tmp_path)) == (False, "脚本不存在")
    (tmp_path / "ok.py").write_text("print('第一行')\nprint('最后一行')\n", encoding="utf-8")
    (tmp_path / "bad.py").write_text("raise SystemExit('坏了')\n", encoding="utf-8")
    assert build.run_step(str(tmp_path), "ok.py", str(tmp_path)) == (True, "最后一行")
    assert build.run_step(str(tmp_path), "bad.py", str(tmp_path)) == (False, "坏了")
