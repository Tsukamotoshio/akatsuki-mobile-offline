# -*- coding: utf-8 -*-
"""发布守卫工具回归（R1-R6）。

R1 snapshot 过滤：测试/临时/存档/运行时 state 不进发布树
R2 哈希清单：文件哈希可复算
R3 篡改检测：release 内文件被改 -> verify 失败
R4 构建目录对比：缺文件/旧哈希 -> 失败
R5 跨模块 API 检查：handlers 调用 endless_tower.entry_unlocked，
   旧 endless_tower 没有该函数 -> 检查报错
R6 当前 stageA/servers 关键功能标记齐全 -> semantic_checks 通过
"""
import io
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(HERE), "tools", "deploy_online")
sys.path.insert(0, TOOL)
import release  # noqa: E402

FAIL = []


def check(name, cond, detail=""):
    if cond:
        print("  OK   %s" % name)
    else:
        print("  FAIL %s %s" % (name, detail))
        FAIL.append(name)


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def r1_runtime_filter():
    root = tempfile.mkdtemp(prefix="relguard_r1_")
    try:
        _write(os.path.join(root, "game_server.py"), "import handlers\n")
        _write(os.path.join(root, "handlers.py"), "def h():\n    pass\n")
        _write(os.path.join(root, "data.json"), "{}\n")
        _write(os.path.join(root, "save_state.json"), "{}\n")
        _write(os.path.join(root, "save_state.fresh_newgame_template.json"),
               "{}\n")
        _write(os.path.join(root, "chatroom_state.json"), "{}\n")
        _write(os.path.join(root, "_test_skip.py"), "x = 1\n")
        _write(os.path.join(root, "_tmp_skip.py"), "x = 1\n")
        _write(os.path.join(root, "world", "guild_serial.json"), "{}\n")
        _write(os.path.join(root, "__pycache__", "x.pyc"), "x")
        rels = [rel for _p, rel in release._iter_runtime_files(root)]
        check("R1 runtime files", set(rels) == {
            "game_server.py", "handlers.py", "data.json",
            "save_state.fresh_newgame_template.json"}, rels)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def r2_manifest_and_r3_tamper():
    root = tempfile.mkdtemp(prefix="relguard_r2_")
    try:
        src = os.path.join(root, "src")
        _write(os.path.join(src, "game_server.py"), "x = 1\n")
        _write(os.path.join(src, "data.json"), '{"a":1}\n')
        files = release._file_map(src)
        rel = os.path.join(root, "RELEASE.json")
        release._write_json(rel, {
            "format": 1, "release_id": "t", "files": files,
            "source_tree_sha256": release._tree_hash(files),
        })
        release._write_sums(os.path.join(root, "SHA256SUMS.txt"), files)
        check("R2 manifest has 2 files", len(files) == 2)
        check("R2 tree hash stable",
              release._tree_hash(files) == release._tree_hash(
                  release._file_map(src)))
        # tamper
        _write(os.path.join(src, "data.json"), '{"a":2}\n')
        rc = release.main(["verify", "--release", root,
                           "--skip-semantic"])
        check("R3 tamper detected", rc == 1, "rc=%s" % rc)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def r4_build_dir_compare():
    root = tempfile.mkdtemp(prefix="relguard_r4_")
    try:
        src = os.path.join(root, "src")
        build = os.path.join(root, "build")
        _write(os.path.join(src, "game_server.py"),
               "import a\nimport b\n")
        _write(os.path.join(src, "a.py"), "x = 1\n")
        _write(os.path.join(src, "b.py"), "y = 2\n")
        files = release._file_map(src)
        _write(os.path.join(build, "a.py"), "x = 1\n")
        errs, _w = release._compare_build_dir(files, build)
        check("R4 missing build file", any("b.py" in e for e in errs), errs)
        _write(os.path.join(build, "b.py"), "y = 999\n")
        errs, _w = release._compare_build_dir(files, build)
        check("R4 stale build hash", any("b.py" in e for e in errs), errs)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def r5_cross_module_api():
    root = tempfile.mkdtemp(prefix="relguard_r5_")
    try:
        _write(os.path.join(root, "game_server.py"), "import handlers\n")
        _write(os.path.join(root, "handlers.py"),
               "import endless_tower as ET\n"
               "def f(conn):\n"
               "    return ET.entry_unlocked(conn)\n")
        _write(os.path.join(root, "endless_tower.py"),
               "def sync(conn):\n    return True\n")
        errs, _w = release.semantic_checks(root)
        hit = [e for e in errs if "entry_unlocked" in e]
        check("R5 cross-module mismatch", bool(hit), errs)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def r6_local_source_checks():
    real = os.path.join(os.path.dirname(HERE), "servers")
    errs, _w = release.semantic_checks(real)
    check("R6 local source passes", not errs, errs[:8])


def main():
    print("release guard tests")
    r1_runtime_filter()
    r2_manifest_and_r3_tamper()
    r4_build_dir_compare()
    r5_cross_module_api()
    r6_local_source_checks()
    if FAIL:
        print("FAIL: %s" % ", ".join(FAIL))
        return 1
    print("ALL OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
