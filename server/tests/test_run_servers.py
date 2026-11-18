"""一键启动脚本（run_servers.py）的命令行拼装和端口清单。不起进程。"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, HERE)


def load():
    import importlib.util
    spec = importlib.util.spec_from_file_location("t_run_servers", os.path.join(HERE, "run_servers.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


R = load()
CFG = {**R.config.DEFAULTS, "patch_overlay": "no/such/dir"}


def test_commands_pass_ports_hosts_and_cache_to_the_patch_server():
    cmds = R.commands({**CFG, "game_host": "192.168.1.5", "bind": "0.0.0.0", "port": 22799})
    assert cmds["server"][1:] == ["-m", "server.main"]
    patch = cmds["local_server"]
    assert patch[1] == "local_server.py" and patch[patch.index("--game-host") + 1] == "192.168.1.5"
    assert patch[patch.index("--game-port") + 1] == "22799" and patch[patch.index("--bind") + 1] == "0.0.0.0"
    assert os.path.isabs(patch[patch.index("--cache") + 1]) and "--overlay" not in patch               # 覆盖目录不存在就不带


def test_overlay_is_passed_only_when_the_directory_exists(tmp_path):
    cmds = R.commands({**CFG, "patch_overlay": str(tmp_path)})
    assert cmds["local_server"][cmds["local_server"].index("--overlay") + 1] == str(tmp_path)


def test_port_list_includes_the_admin_page_only_when_enabled():
    assert list(R.ports(CFG)) == ["游戏服", "补丁服", "Web API", "管理页"]
    assert "管理页" not in R.ports({**CFG, "admin_port": 0})
