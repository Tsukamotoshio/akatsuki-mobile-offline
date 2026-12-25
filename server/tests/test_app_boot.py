"""手机里的入口 app_boot.py：解包、升级、配置；embed.py 选进包的文件。"""
import io
import json
import types
import zipfile

import app_boot
import embed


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


def test_app_config_wins_but_other_settings_stay(tmp_path):
    (tmp_path / "app.json").write_text(json.dumps({"lang": "zh"}))
    config = types.SimpleNamespace(DEFAULTS={"lang": "jp", "skip_tutorials": False})
    path = tmp_path / "config" / "server.json"
    app_boot.apply_app_config(str(tmp_path), config)
    assert json.loads(path.read_text()) == {"lang": "zh"}
    path.write_text(json.dumps({"lang": "jp", "skip_tutorials": True, "dropped": 1}))
    app_boot.apply_app_config(str(tmp_path), config)
    assert json.loads(path.read_text()) == {"lang": "zh", "skip_tutorials": True}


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
    app_boot.apply_app_config(str(app), types.SimpleNamespace(DEFAULTS={"lang": "jp"}))
    assert json.loads((app / "config" / "server.json").read_text()) == {"lang": "zh"}


def test_package_skips_hidden_folders(tmp_path, monkeypatch):
    (tmp_path / "server" / ".cache").mkdir(parents=True)
    (tmp_path / "server" / ".cache" / "x").write_text("x")
    (tmp_path / "server" / "main.py").write_text("x")
    monkeypatch.setattr(embed, "HERE", str(tmp_path))
    assert [name for name, _ in embed.server_files(str(tmp_path / "none"))] == ["server/main.py"]


def test_package_leaves_out_saves_and_tests(tmp_path):
    (tmp_path / "art").mkdir()
    (tmp_path / "art" / "x.unity3d").write_text("x")
    names = {name for name, _ in embed.server_files(str(tmp_path))}
    assert {"server/main.py", "legacy/battle_log.py", "cache/art/x.unity3d"} <= names
    bad = ("server/tests/", "data/saves/", "data/accounts", "data/backups/", "legacy/save_state.json", "legacy/_test_", "config/", "logs/")
    assert not [n for n in names if n.startswith(bad)]
