"""check.py 的测试：故意违规的样例要被抓出来，正常写法不报。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import check                                                       # noqa: E402


def write(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_catches_violations(tmp_path):
    write(tmp_path, "core/a.py", "try:\n    x()\nexcept:\n    y()\n")
    write(tmp_path, "core/b.py", "try:\n    x()\nexcept Exception:\n    pass\n")
    write(tmp_path, "modules/role/logic.py", "from ..quest import logic\n")
    write(tmp_path, "modules/role/handlers.py", "from server.modules.gacha import logic\n")
    write(tmp_path, "modules/role/state.py", "from .. import quest\n")
    write(tmp_path, "modules/role/x.py", "from ...modules import shop\nfrom server.modules import mail\n")
    write(tmp_path, "services/rewards.py", "from ..modules import backpack\n")
    found = sorted(check.check(str(tmp_path)))
    assert [f.split(":")[0].replace("\\", "/") for f in found] == [
        "core/a.py", "core/b.py", "modules/role/handlers.py", "modules/role/logic.py",
        "modules/role/state.py", "modules/role/x.py", "modules/role/x.py", "services/rewards.py"], found


def test_allows_normal_code(tmp_path):
    write(tmp_path, "core/a.py", "try:\n    x()\nexcept ValueError:\n    log()\n")
    write(tmp_path, "modules/role/handlers.py", "from . import logic\nfrom ...core.errors import GameError\n")
    write(tmp_path, "modules/role/sub/x.py", "from ..helpers import h\nfrom .. import logic\n")   # 本模块自己的子包
    write(tmp_path, "modules/role/y.py", "from ...services import rewards\n")                  # 模块用服务
    assert check.check(str(tmp_path)) == []


def test_server_is_clean():
    assert check.check() == []


def test_catches_vacuous_asserts_in_tests(tmp_path):
    write(tmp_path, "tests/test_a.py", "def test_x():\n    assert f() == 1 or True\n    assert True\n    assert (a if False else b)\n"
                                       "    assert f() and (g() or 1)\n    assert f() == 1\n    assert not f()\n")
    write(tmp_path, "core/a.py", "assert x or True\n")                              # 只查测试
    found = check.check(str(tmp_path))
    assert sorted(int(f.split(":")[1].split(" ")[0]) for f in found) == [2, 3, 4, 5], found


def test_catches_names_missing_from_an_aliased_module(tmp_path):
    write(tmp_path, "services/energy.py", "def get():\n    pass\n\n\ndef _json():\n    pass\n")
    write(tmp_path, "modules/energy.py", "from ..services.energy import *  # noqa\nfrom ..services.energy import get as fetch\n\nUPDATE = 1\n")
    write(tmp_path, "bridge.py", "def a():\n    from .modules import energy as N\n    return N.get, N.fetch, N.UPDATE, N._json\n\n\n"
                                 "def b():\n    from .services import energy as N\n    N.patched = 1\n    return N._json, N.get\n")
    write(tmp_path, "modules/role.py", "from ..services import energy as EN\n\n\ndef f():\n    return EN.gone\n")
    found = sorted(f.replace("\\", "/") for f in check.check(str(tmp_path)))
    assert len(found) == 2 and found[0].startswith("bridge.py:3 N._json") and found[1].startswith("modules/role.py:5 EN.gone"), found


def test_assert_rules_catch_tuples_and_allow_defaults_inside_comparisons(tmp_path):
    write(tmp_path, "tests/test_a.py", "def test_x():\n    assert (f(), 'msg')\n    assert (x or 'd') == 'd'\n    assert [y]\n")
    found = check.check(str(tmp_path))
    assert sorted(int(f.split(":")[1].split(" ")[0]) for f in found) == [2, 4], found


def test_name_rule_respects_parameters_local_assignments_and_loop_exports(tmp_path):
    write(tmp_path, "services/energy.py", "for LOOPED in (1,):\n    pass\n\n\ndef get():\n    pass\n")
    write(tmp_path, "modules/a.py", "from ..services import energy as EN\n\n\ndef f(EN):\n    return EN.anything\n\n\n"
                                    "def g():\n    EN = object()\n    return EN.anything\n\n\ndef h():\n    return EN.LOOPED, EN.get\n")
    assert check.check(str(tmp_path)) == []
