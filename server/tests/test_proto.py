"""协议表（proto.py，生成的）和手写的 ids.py、已有模块对得上；覆盖率报告的判定。"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
from server import ids, modules                                    # noqa: E402
from server.core.dispatch import Router                            # noqa: E402
from server.proto import MODULES                                   # noqa: E402


def test_hashes_agree_with_ids():
    for name, value in vars(ids).items():
        if name[:2] in ("S_", "C_"):
            m = MODULES[name[2:].lower()]
            assert (m.up_index if name[0] == "S" else m.down_index) == value, name


def test_every_route_of_the_new_modules_is_a_known_uplink_command():
    by_index = {m.up_index: (name, m) for name, m in MODULES.items() if m.up_index is not None}
    router = Router()
    modules.register_all(router)
    for index, cmd in router.routes():
        name, m = by_index[index]
        assert cmd in m.up.values(), "%s 没有上行命令 %d" % (name, cmd)


def test_coverage_status():
    spec = importlib.util.spec_from_file_location("jpm_coverage", os.path.join(ROOT, "rpc_coverage.py"))
    cov = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cov)
    energy, mall, raid = MODULES["energy"], MODULES["mall"], MODULES["raid"]
    cmd = min(energy.up.values())
    table = cov.status({(energy.up_index, cmd)}, {mall.up_index})
    assert (next(r for r in table["energy"] if r[1] == cmd)[2], table["mall"][0][2]) == ("新", "旧")
    assert {r[2] for r in table["raid"]} == {"—"} and "apk_noti" not in table     # 只有下行的模块不列
    assert cov.new_routes() and raid.bucket == "s32"


def test_every_client_module_has_a_file_or_a_reason():
    have = {m.__name__.rsplit(".", 1)[1] for m in modules.ALL}
    assert len(have) == len(modules.ALL) and not have & set(modules.NOT_PLANNED)
    uplink = {name for name, m in MODULES.items() if m.up}
    assert uplink - have - set(modules.NOT_PLANNED) == set()
    for m in modules.ALL:                                          # 骨架里的 M 指向自己的协议表项
        if hasattr(m, "M"):
            assert m.M is MODULES.get(m.__name__.rsplit(".", 1)[1], m.M) and m.M in MODULES.values()          # 一个协议模块可以拆成几个文件（backpack、equipment）
