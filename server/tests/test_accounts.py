"""账号库（server/accounts.py）：注册、验密码、每个账号一份存档。"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from server import accounts as A                                   # noqa: E402
from server.core.context import ACCOUNT, uid_of                    # noqa: E402
from server.modules import general                                 # noqa: E402
from server.save import Store                                      # noqa: E402


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "ROUNDS", 1)
    Store(str(tmp_path / "saves" / "1.json"), ["quests"]).save({"quests": {"1": 1}})
    return lambda: A.Accounts(str(tmp_path / "accounts.json"), str(tmp_path / "saves"), ["quests"], str(tmp_path / "backups"))


def join(accounts, *names, password="pass"):
    return [accounts.register(name, password, 0) for name in names]


def test_first_account_takes_over_the_existing_save_and_others_get_their_own(book):
    join(book(), "Lloyd")
    number, store = book().login("Lloyd", b"pass", 5)
    assert number == 1 and store.restore() == {"quests": {"1": 1}}
    accounts = book()                                                   # 重启后还认得
    join(accounts, "Elie", password="word")
    number, other = accounts.login("Elie", b"word", 6)
    assert number == 2 and other.restore() == {}
    other.save({"quests": {"2": 2}})
    assert accounts.login("elie", b"word", 7)[1].restore() == {"quests": {"2": 2}}      # 用户名不分大小写
    assert accounts.login("Lloyd", b"pass", 8)[1].restore() == {"quests": {"1": 1}}
    assert accounts.list() == [{"id": 1, "name": "Lloyd", "last_login": 8}, {"id": 2, "name": "Elie", "last_login": 7}]


def test_the_session_gets_the_save_itself(book):
    accounts = book()
    join(accounts, "Lloyd")
    assert accounts.open_save("Lloyd", b"pass").restore() == {"quests": {"1": 1}} and accounts.list()[0]["last_login"] > 0


def test_each_day_the_first_login_leaves_a_copy(book, tmp_path):
    accounts = book()
    join(accounts, "Lloyd", "Elie")
    store = accounts.open_save("Lloyd", b"pass")
    accounts.open_save("Elie", b"pass").save({"quests": {"2": 2}})
    assert len(os.listdir(tmp_path / "backups")) == 1                    # 新账号还没有存档可留
    store.save({"quests": {"1": 9}})
    accounts.open_save("Lloyd", b"pass")                                 # 同一天再登录：还是当天最早的那份
    accounts.open_save("Elie", b"pass")
    [name] = [n for n in os.listdir(tmp_path / "backups") if n != "2"]
    assert json.loads((tmp_path / "backups" / name).read_text(encoding="utf-8"))["quests"] == {"1": 1}
    assert os.listdir(tmp_path / "backups" / "2") == [name]


@pytest.mark.parametrize("name,password", [("Lloyd", b"wrong"), ("abc", b"pass"), ("a" * 21, b"pass"), ("ロイドさん", b"pass"), ("../../x", b"pass"), ("Randy", b"pass")])
def test_wrong_passwords_and_unknown_names_are_refused_without_a_trace(book, name, password):
    accounts = book()
    join(accounts, "Lloyd")
    accounts.login("Lloyd", b"pass", 1)
    with pytest.raises(A.Refused):
        accounts.login(name, password, 2)
    assert accounts.list() == [{"id": 1, "name": "Lloyd", "last_login": 1}]


@pytest.mark.parametrize("name,password", [("lloyd", "pass"), ("abc", "pass"), ("a" * 21, "pass"), ("ロイドさん", "pass"), ("../../x", "pass"), (None, "pass"), ("Randy", "123"), ("Randy", "1" * 31), ("Randy", "a_b-c"), ("Randy", "パスワード"), ("Randy", "a b c"), ("Randy", None)])
def test_registering_needs_a_free_name_and_a_password_the_client_can_send(book, name, password):
    accounts = book()
    join(accounts, "Lloyd")
    with pytest.raises(ValueError):
        accounts.register(name, password, 1)
    assert accounts.list() == [{"id": 1, "name": "Lloyd", "last_login": 0}]


def test_reset_password_takes_the_next_one_and_keeps_the_save(book):
    accounts = book()
    join(accounts, "Lloyd")
    accounts.login("Lloyd", b"pass", 1)
    accounts.reset_password(1)
    with pytest.raises(A.Refused):
        accounts.login("Lloyd", b"1", 2)                                # 新密码也要合格式
    assert accounts.login("Lloyd", b"newpass", 3)[1].restore() == {"quests": {"1": 1}}
    with pytest.raises(A.Refused):
        accounts.login("Lloyd", b"pass", 4)
    with pytest.raises(ValueError):
        accounts.reset_password(9)


def test_passwords_are_not_stored_and_a_broken_file_is_not_overwritten(book, tmp_path):
    path = tmp_path / "accounts.json"
    join(book(), "Lloyd", password="secretpass")
    assert "secretpass" not in path.read_text(encoding="utf-8")
    for broken in ("{", "[]", "{}", '{"accounts": [{"id": 1}]}'):
        path.write_text(broken, encoding="utf-8")
        with pytest.raises(ValueError):
            book().login("Lloyd", b"secretpass", 2)
        with pytest.raises(ValueError, match="账号文件"):
            join(book(), "Elie")
        assert path.read_text(encoding="utf-8") == broken


def test_a_rebuilt_account_file_does_not_hand_out_someone_elses_save(book, tmp_path):
    accounts = book()
    join(accounts, "Lloyd", "Elie")
    accounts.login("Lloyd", b"pass", 1)
    accounts.login("Elie", b"pass", 1)[1].save({"quests": {"2": 2}})
    (tmp_path / "accounts.json").write_text(json.dumps({"accounts": []}), encoding="utf-8")
    accounts = book()
    assert join(accounts, "Lloyd", "Randy") == [1, 3]


def test_a_lost_account_file_locks_the_door_instead_of_giving_away_the_first_save(book, tmp_path):
    join(book(), "Lloyd", "Elie")
    book().login("Elie", b"pass", 1)[1].save({"quests": {"2": 2}})
    (tmp_path / "accounts.json").unlink()
    with pytest.raises(ValueError):
        book().login("Elie", b"pass", 2)
    with pytest.raises(ValueError):
        join(book(), "Randy")
    (tmp_path / "accounts.json.bak").unlink()                           # 只剩别的账号的存档也一样
    with pytest.raises(ValueError):
        book().login("Elie", b"pass", 2)


def test_rename(book):
    accounts = book()
    join(accounts, "Lloyf", "Elie")
    for bad in ("elie", "x", None):
        with pytest.raises(ValueError):
            accounts.rename(1, bad)
    accounts.rename(1, "Lloyd")
    assert accounts.login("Lloyd", b"pass", 2)[0] == 1
    accounts.rename(1, "LLOYD")                                         # 只改大小写也行


def test_every_account_has_its_own_uid(book):
    """客户端按 uid 存战斗模式等本机设置，uid 一样的话新账号会接着用上一个账号的。"""
    accounts = book()
    join(accounts, "Lloyd", "Elie")
    stores = [accounts.login(name, b"pass", 1)[1] for name in ("Lloyd", "Elie")]
    assert [uid_of({ACCOUNT: store.number}) for store in stores] == ["uid-local-1", "uid-local-2"]
    assert json.loads(general.sync_json({ACCOUNT: 2}))["uid"] == "uid-local-2"
