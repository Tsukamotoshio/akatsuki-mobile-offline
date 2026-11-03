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
