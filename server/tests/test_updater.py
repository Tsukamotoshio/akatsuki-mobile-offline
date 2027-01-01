"""自动更新：make_update.py 打的包，手机里 updater.py + app_boot.py 换上、拒绝、退回。"""
import http.client
import io
import json
import random
import zipfile

import app_boot
import make_update as MU
import updater as U

import pytest
from hypothesis import given
from hypothesis import strategies as st

KEY = MU.make_key(1024)                                      # 测试用短的，快
NOISE = random.Random(1).randbytes(9000)
OLD = {"app/server/a.py": NOISE[:900], "app/server/gone.py": b"x", "app/data/t.json": NOISE[1000:],
       "patch/design/d_1000000100.unity3d": NOISE[::-1], "patch/holder/assetbundleHolder.unity3d": b"holder 100", "patch/board/v.txt": b"1"}
NEW = {**{k: v for k, v in OLD.items() if "gone" not in k and "d_1000000100" not in k}, "app/server/a.py": OLD["app/server/a.py"] + b"print(2)\n", "app/server/new.py": b"new",
       "patch/design/d_1000000101.unity3d": OLD["patch/design/d_1000000100.unity3d"][:4000] + b"changed" + NOISE[::-1][4010:], "patch/holder/assetbundleHolder.unity3d": b"holder 101", "patch/board/v.txt": b"2"}


def make_apk(path, version="v1", files=OLD):
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        for name, data in files.items():
            if name.startswith("app/"):
                z.writestr(name[4:], data)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(app_boot.VERSION, version)
        z.writestr(app_boot.ASSET, inner.getvalue())
        z.writestr(app_boot.UPDATE, json.dumps({"url": "http://x", "key": KEY["n"], "build": 1}))
        for name, data in files.items():
            if name.startswith("patch/"):
                rel = name[6:]
                z.writestr(("assets/" if rel.endswith(".unity3d") else app_boot.FILES) + rel, data)
    return str(path)


class World:
    """一台手机和一个发布地址。"""

    def __init__(self, tmp):
        self.apk, self.root, self.site = make_apk(tmp / "1.apk"), tmp / "phone", tmp / "site"
        self.app = self.root / "app"
        self.site.mkdir()
        self.online, self.cut, self.loud = True, None, True

    def release(self, number, new=NEW, key=KEY, apk=None):
        base, whole = MU.package(self.apk, new, number, str(self.site / ("%d.zip" % number)))
        MU.publish(str(self.site), key, {base: (number, "%d.zip" % number)}, apk)
        return whole

    def get(self, name, seconds, limit, part=None, have=0):
        if not self.online:
            raise OSError("连不上")
        data = (self.site / name).read_bytes()
        if not part:
            return data
        with open(part, "ab") as f:
            f.write(data[have:self.cut])
        if self.cut and self.loud:
            raise TimeoutError("断了")

    def boot(self):
        """启动到服务器快要跑起来为止。"""
        up = app_boot.updates(self.apk, str(self.root))
        self.notice = up.check(self.get)
        app_boot.unpack(self.apk, str(self.app), up)
        up.ready = True
        return up

    def code(self):
        return (self.app / "server" / "a.py").read_bytes()


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


@given(st.lists(st.tuples(st.integers(0, 900), st.integers(0, 90), st.binary(max_size=40)), max_size=6), st.binary(max_size=1000))
def test_a_delta_gives_back_the_new_file(cuts, noise):
    old = bytes(range(256)) * 3 + noise
    new = b"".join(old[a:a + n] + extra for a, n, extra in cuts)
    assert b"".join(U.patched(old, MU.delta(old, new))) == new


def test_an_update_replaces_adds_and_drops_files(world):
    up = world.boot()
    assert up.number() == 0 and world.code() == OLD["app/server/a.py"]
    (world.app / "data" / "saves").mkdir()
    (world.app / "data" / "saves" / "1.json").write_text("mine")
    assert sorted(world.release(1)) == ["app/server/new.py", "patch/board/v.txt", "patch/holder/assetbundleHolder.unity3d"]        # 很短的整份放更小
    up = world.boot()
    assert up.number() == 1 and world.code() == NEW["app/server/a.py"] and (world.app / "server" / "new.py").exists() and not (world.app / "server" / "gone.py").exists()
    patch = world.root / "update" / "patch"
    assert (patch / "design" / "d_1000000101.unity3d").read_bytes() == NEW["patch/design/d_1000000101.unity3d"] and (patch / "board" / "v.txt").read_bytes() == b"2"
    assert (world.app / "data" / "saves" / "1.json").read_text() == "mine"
    with zipfile.ZipFile(world.site / "1.zip") as z:
        assert OLD["app/data/t.json"][:64] not in b"".join(z.read(n) for n in z.namelist())                 # 没改的不进包


def test_being_offline_changes_nothing(world):
    world.release(1)
    world.online = False
    assert world.boot().number() == 0 and world.code() == OLD["app/server/a.py"]
    world.online = True
    up = world.boot()
    up.steady()
    world.online = False
    assert world.boot().number() == 1 and world.code() == NEW["app/server/a.py"]


@pytest.mark.parametrize("loud", [True, False])                          # 到时间了；对方悄悄关掉连接
def test_a_broken_download_goes_on_next_time(world, loud):
    world.release(1)
    world.cut, world.loud = 100, loud
    assert world.boot().number() == 0 and (world.root / "update" / "1.part").stat().st_size == 100
    world.cut = None
    assert world.boot().number() == 1


def test_a_strange_network_does_not_stop_the_game(world, monkeypatch):
    def strange(*args):
        raise http.client.BadStatusLine("<html>")
    monkeypatch.setattr(world, "get", strange)
    assert world.boot().number() == 0 and world.code() == OLD["app/server/a.py"]


def test_forged_or_damaged_packages_are_refused(world):
    world.release(1, key=MU.make_key(1024))
    assert world.boot().number() == 0
    (world.site / "index.json").unlink()
    world.release(2)
    data = bytearray((world.site / "2.zip").read_bytes())
    data[60] ^= 1
    (world.site / "2.zip").write_bytes(data)
    assert world.boot().number() == 0 and not list((world.root / "update").glob("*.part"))


def test_a_version_that_does_not_run_is_taken_back(world):
    world.boot()
    save = world.app / "data" / "save.json"
    world.release(1)
    for n in range(U.TRIES):
        assert world.boot().number() == 1
        save.write_text(str(n))
    up = world.boot()
    assert up.number() == 0 and world.code() == OLD["app/server/a.py"] and not (world.root / "update" / "patch" / "design").exists()
    assert save.read_text() == str(U.TRIES - 1)                                  # 玩家的数据不动
    assert world.boot().number() == 0                                            # 不再下载它


def test_the_fix_for_a_bad_version_gets_its_own_tries(world):
    world.release(1, {**NEW, "app/server/a.py": b"raise"})
    world.boot().failed()
    world.release(2)
    assert world.boot().number() == 2 and world.code() == NEW["app/server/a.py"]


def test_an_error_before_switching_blames_nobody(world):
    world.release(1)
    up = app_boot.updates(world.apk, str(world.root))
    up.check(world.get)
    up.failed()
    assert world.boot().number() == 1


def test_being_cut_off_while_switching_starts_over(world, monkeypatch):
    world.boot()
    world.release(1)
    real, moved = app_boot.os.replace, []

    def replace(src, dst):
        if "stage" in str(src):
            if moved:
                raise KeyboardInterrupt
            moved.append(dst)
        real(src, dst)
    monkeypatch.setattr(app_boot.os, "replace", replace)
    with pytest.raises(KeyboardInterrupt):
        world.boot()
    monkeypatch.undo()
    app_boot.updates(world.apk, str(world.root))._reject(1)                       # 又正好不用这一版了：文件也要全换回来
    assert world.boot().number() == 0 and world.code() == OLD["app/server/a.py"] and (world.app / "server" / "gone.py").exists()


def test_a_full_disk_keeps_the_old_version_for_now(world, monkeypatch):
    world.boot()
    world.release(1)

    def full(*args):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(U, "store", full)
    for _ in range(U.TRIES + 2):
        up = world.boot()
        up.steady()
        assert up.running == 0 and world.code() == OLD["app/server/a.py"]
    monkeypatch.undo()
    assert world.boot().running == 1


def test_a_disk_filling_up_while_unpacking_blames_nobody(world, monkeypatch):
    world.release(1)

    def full(*args):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(zipfile.ZipFile, "extract", full)
    for _ in range(U.TRIES + 1):
        up = app_boot.updates(world.apk, str(world.root))
        up.check(world.get)
        with pytest.raises(OSError):
            app_boot.unpack(world.apk, str(world.app), up)
        up.failed()
    monkeypatch.undo()
    assert world.boot().number() == 1 and world.code() == NEW["app/server/a.py"]


def test_player_files_are_out_of_reach():
    assert U.allowed("app/server/a.py") and U.allowed("patch/board/x.json") and U.allowed("app/data/design/role.rows")
    for name in ("app//data/x", "app/../x", "/x", "other/x", "app/data/saves/1.json", "app/data/accounts.json", "app/a\\b", "app/config/server.json"):
        assert not U.allowed(name)


def test_a_crash_goes_back_to_the_last_steady_version(world):
    world.release(1)
    world.boot().steady()
    world.release(2, {**NEW, "app/server/a.py": b"raise"})
    up = world.boot()
    assert up.number() == 2 and world.code() == b"raise"
    up.failed()
    assert world.boot().number() == 1 and world.code() == NEW["app/server/a.py"]


def test_a_new_apk_forgets_old_packages_and_the_old_one_is_told(world, tmp_path):
    world.release(1, apk={"build": 2, "url": "http://y", "note": "新"})
    world.boot().steady()
    assert world.notice == {"url": "http://y", "note": "新"}
    world.apk = make_apk(tmp_path / "2.apk", "v2", NEW)
    assert world.boot().number() == 0 and world.code() == NEW["app/server/a.py"] and not list((world.root / "update").glob("*.zip"))


def test_a_new_apk_is_announced_without_a_package(world):
    MU.publish(str(world.site), KEY, apk={"build": 2, "url": "http://y", "note": "新"})
    up = world.boot()
    assert world.notice == {"url": "http://y", "note": "新"} and up.number() == 0
    with pytest.raises(SystemExit):
        MU.publish(str(world.site), KEY, apk={"build": 1, "url": "http://x", "note": ""})
    world.release(1)
    assert world.boot().number() == 1 and world.notice["url"] == "http://y"


def test_newer_versions_get_a_bigger_number():
    order = ["1.0.0", "1.0.1", "1.0.12", "1.2.0", "1.10.0", "2.0.0"]
    assert sorted(order, key=MU.build) == order and MU.build("1.0.0") > 2          # 1、2 是用版本号以前的编号
    for wrong in ("1", "v1", "1.0", "1.0.100", "1.01.0", "0.9.0", "1.0.0-beta"):
        with pytest.raises(SystemExit):
            MU.build(wrong)


def test_bundles_get_a_higher_number_only_when_they_change():
    ledger, packed = {}, {"a": (10, "x"), "b": (10, "x")}
    assert MU.renumber({"a": 10, "b": 10, "c": 5}, packed, {"a": "x", "b": "y", "c": "z"}, ledger) == {"a": 10, "b": 11, "c": 6}
    assert MU.renumber({"a": 10, "b": 10, "c": 5}, packed, {"a": "x", "b": "y", "c": "w"}, ledger) == {"a": 10, "b": 11, "c": 7}
    assert MU.renumber({"a": 10, "b": 10, "c": 5}, packed, {"a": "x", "b": "x", "c": "w"}, ledger)["b"] == 12                   # 改回去也要更大
    assert MU.renumber({"a": 10}, {"a": (12, "new")}, {"a": "old"}, {"a": ["old", 11]}) == {"a": 13}                                 # 新安装包的号更大
    assert MU.renumber({"a": 105}, {"a": (105, "s2")}, {"a": "s2"}, {"a": ["s1", 101]}) == {"a": 105}


def test_a_new_package_numbers_published_bundles_above_what_players_downloaded():
    """客户端已下载的版本号不低于安装包登记的，就一直用下载过的那份。"""
    ledger = {"a": ["old", 13], "b": ["same", 12]}
    assert MU.renumber({"a": 10, "b": 10, "c": 5}, {}, {"a": "new", "b": "same"}, ledger) == {"a": 14, "b": 12, "c": 5}
    assert ledger == {"a": ["new", 14], "b": ["same", 12]}
    packed = {"a": (14, "new"), "b": (12, "same")}                        # 接着给这个新安装包打更新：没改的不换号
    assert MU.renumber({"a": 10, "b": 10}, packed, {"a": "new", "b": "same"}, ledger) == {"a": 14, "b": 12}


def test_a_changed_bundle_needs_a_new_version(world):
    with pytest.raises(SystemExit, match="d_1000000100"):
        world.release(1, {**OLD, "patch/design/d_1000000100.unity3d": b"changed"})
    world.release(3)
    with pytest.raises(SystemExit, match="3"):
        world.release(3)


@pytest.mark.parametrize("old, new, sent", [(b'{"a": 1, "b": 2}', b'{"a":1,"b":2}', False), (b'{"a": 1, "b": 2}', b'{"b":2,"a":1}', True),
                                            (b'{"a": 1}', b'{"a":true}', True), (b'{"a": 1', b'{"a":1}', True)])
def test_json_that_only_differs_in_spaces_is_not_sent(old, new, sent, tmp_path):
    apk, path = make_apk(tmp_path / "1.apk", files={"app/data/t.json": old}), str(tmp_path / "1.zip")
    MU.package(apk, {"app/data/t.json": new}, 1, path)
    with zipfile.ZipFile(path) as z:
        assert bool(json.loads(z.read("manifest.json"))["files"]) == sent


def test_a_second_address_is_remembered_and_used_when_the_first_is_out(world):
    (world.site / "update.json").write_text(json.dumps({"url": "http://x", "mirrors": ["http://y"]}), encoding="utf-8")
    world.release(1)
    world.boot()
    world.release(2, {**NEW, "app/server/a.py": b"print(3)"})
    up, asked = app_boot.updates(world.apk, str(world.root)), []

    def get(name, *rest, **more):
        asked.append((up.url, name))
        if up.url == "http://x":
            raise OSError("连不上")
        return world.get(name, *rest, **more)
    up.check(get)
    assert asked == [("http://x", "index.json"), ("http://y", "index.json"), ("http://y", "2.zip")] and up.number() == 2


def test_a_package_missing_at_one_address_comes_from_the_next(world):
    (world.site / "update.json").write_text(json.dumps({"url": "http://x", "mirrors": ["http://y"]}), encoding="utf-8")
    world.release(1)
    world.boot()
    world.release(2, {**NEW, "app/server/a.py": b"print(3)"})
    up = app_boot.updates(world.apk, str(world.root))

    def get(name, *rest, **more):
        if up.url == "http://x" and name.endswith(".zip"):
            raise OSError("404")
        return world.get(name, *rest, **more)
    up.check(get)
    assert up.url == "http://y" and up.number() == 2
    (world.site / "update.json").write_text(json.dumps({"url": "http://x", "mirrors": []}), encoding="utf-8")
    world.release(3, {**NEW, "app/server/a.py": b"print(4)"})
    up.check(world.get)
    assert up.state["mirrors"] == []


def test_looking_up_the_address_does_not_hold_the_game(monkeypatch):
    monkeypatch.setattr(U.socket, "getaddrinfo", lambda *a: U.time.sleep(5))
    began = U.time.monotonic()
    with pytest.raises(TimeoutError):
        U.resolve("x", 0.05)
    assert U.time.monotonic() - began < 2
