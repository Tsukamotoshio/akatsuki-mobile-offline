"""手机里的入口 app_boot.py：解包、升级、配置；embed.py 选进包的文件。"""
import io
import json
import types
import zipfile
from pathlib import Path

import app_boot
import embed
import local_server

import pytest


def make_apk(path, version, files):
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(app_boot.VERSION, version)
        z.writestr(app_boot.ASSET, inner.getvalue())
    return str(path)


def test_upgrade_keeps_player_files_and_drops_removed_ones(tmp_path):
    app = tmp_path / "app"
    app_boot.unpack(make_apk(tmp_path / "1.apk", "1", {"server/a.py": "old", "server/gone.py": "x"}), str(app))
    (app / "data").mkdir()
    (app / "data" / "save.json").write_text("mine")
    app_boot.unpack(make_apk(tmp_path / "2.apk", "2", {"server/a.py": "new"}), str(app))
    assert (app / "server" / "a.py").read_text() == "new"
    assert not (app / "server" / "gone.py").exists()
    assert (app / "data" / "save.json").read_text() == "mine"


def test_same_version_is_not_unpacked_again(tmp_path):
    app = tmp_path / "app"
    apk = make_apk(tmp_path / "1.apk", "1", {"a.txt": "packed"})
    app_boot.unpack(apk, str(app))
    (app / "a.txt").write_text("touched")
    app_boot.unpack(apk, str(app))
    assert (app / "a.txt").read_text() == "touched"


def test_app_config_replaces_the_old_one(tmp_path):
    (tmp_path / "app.json").write_text(json.dumps({"lang": "zh"}))
    path = tmp_path / "config" / "server.json"
    app_boot.apply_app_config(str(tmp_path))
    assert json.loads(path.read_text()) == {"lang": "zh"}
    path.write_text(json.dumps({"lang": "jp", "skip_tutorials": True, "dropped": 1}))
    app_boot.apply_app_config(str(tmp_path))
    assert json.loads(path.read_text()) == {"lang": "zh"}


def test_broken_files_are_rebuilt(tmp_path):
    app = tmp_path / "app"
    apk = make_apk(tmp_path / "1.apk", "1", {"a.txt": "packed", "app.json": json.dumps({"lang": "zh"})})
    app_boot.unpack(apk, str(app))
    (app / "installed.json").write_text("")
    (app / "a.txt").write_text("")
    app_boot.unpack(apk, str(app))
    assert (app / "a.txt").read_text() == "packed"
    (app / "config").mkdir()
    (app / "config" / "server.json").write_text("")
    app_boot.apply_app_config(str(app))
    assert json.loads((app / "config" / "server.json").read_text()) == {"lang": "zh"}


def test_package_skips_hidden_folders(tmp_path, monkeypatch):
    (tmp_path / "server" / ".cache").mkdir(parents=True)
    (tmp_path / "server" / ".cache" / "x").write_text("x")
    (tmp_path / "server" / "main.py").write_text("x")
    monkeypatch.setattr(embed, "HERE", str(tmp_path))
    assert [name for name, _ in embed.server_files()] == ["server/main.py"]


def test_package_leaves_out_saves_and_tests():
    names = {name for name, _ in embed.server_files()}
    assert {"server/main.py", "server/net/session.py"} <= names
    bad = ("server/tests/", "data/saves/", "data/accounts", "data/backups/", "data/overlay/", "legacy/", "config/", "logs/")
    assert not [n for n in names if n.startswith(bad)]


def test_updated_bundles_replace_the_old_ones_in_the_apk(tmp_path, monkeypatch):
    cache, overlay = tmp_path / "cache", tmp_path / "data" / "overlay"
    for path, text in ((cache / "art" / "a_1600000002.unity3d", "newer"), (cache / "art" / "b_1600000002.unity3d", "newer"),
                       (overlay / "art" / "b_1700000000.unity3d", "ours"), (overlay / "art" / "new.unity3d", "made"), (cache / "board" / "x.json", "board"),
                       (cache / "holder" / "assetbundleHolder.unity3d", "holder 2"), (cache / "dpdncs" / "Mesh_1_1600000002.unity3d", "mesh 2")):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    monkeypatch.setattr(embed, "HERE", str(tmp_path))
    monkeypatch.setattr(embed, "content", lambda rel, path: Path(path).read_bytes())
    apk, obb = tmp_path / "x.apk", tmp_path / "x.obb"
    with zipfile.ZipFile(apk, "w") as z:
        z.writestr("classes.dex", "x")
    with zipfile.ZipFile(obb, "w") as z:
        for name in ("a_1500000000", "b_1500000000", "c_1500000000"):
            z.writestr("assets/art/%s.unity3d" % name, "old")
        z.writestr("assets/holder/assetbundleHolder.unity3d", "holder 1")
        z.writestr("assets/holder/holderVersion.txt", "123")
        z.writestr("assets/bin/Data/x", "jp")
        z.writestr("assets/dpdncs/Mesh_1_1500000000.unity3d", "mesh 1")
    versions = {"art/a.unity3d": 1600000002, "art/b.unity3d": 1700000009, "art/new.unity3d": 1700000001}
    embed.add_files(str(apk), str(cache), str(obb), {"assets/bin/Data/x": b"zh"}, versions, b"holder 3")
    with zipfile.ZipFile(apk) as z:
        assert z.read("assets/bin/Data/x") == b"zh"
        assert {n: z.read(n).decode() for n in z.namelist() if n.startswith("assets/art/")} == {
            "assets/art/a_1600000002.unity3d": "newer", "assets/art/b_1700000009.unity3d": "ours", "assets/art/c_1500000000.unity3d": "old",
            "assets/art/new_1700000001.unity3d": "made"}                                 # 客户端按登记的版本号找文件
        assert z.read("assets/holder/assetbundleHolder.unity3d") == b"holder 3" and z.read("assets/holder/holderVersion.txt") != b"123"
        assert z.read("assets/dpdncs/Mesh_1_1500000000.unity3d") == b"mesh 1" and z.read("assets/dpdncs/Mesh_1_1600000002.unity3d") == b"mesh 2"
    with pytest.raises(SystemExit, match="art/new"):
        embed.stamped("art/new.unity3d", {})
    before = embed.fingerprint(str(cache), b"holder 3")
    assert before == embed.fingerprint(str(cache), b"holder 3") != embed.fingerprint(str(cache), b"holder 4")
    (cache / "board" / "x.json").write_text("changed")
    assert embed.fingerprint(str(cache), b"holder 3") != before
    handler = local_server.Patch.__new__(local_server.Patch)
    handler.cfg = types.SimpleNamespace(roots=[local_server.Archive(apk, app_boot.FILES), local_server.Archive(apk, "assets/")])
    assert handler._read("art/b_1700000009.unity3d") == b"ours"
    assert handler._read("board/x.json") == b"board"
    assert handler._read("art/none.unity3d") is None
