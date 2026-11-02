# -*- coding: utf-8 -*-
"""战斗日志（wa148，2026-10-22 用户要求）。

把战斗中发生的事件写成 JSONL，供综合工具的「战斗日志」页签实时读取：
  servers/battle_log.jsonl
每行：{"seq": 1, "ts": "12:34:56", "kind": "battle", "text": "..."}

设计要点：
  * **每场战斗开始时截断**（工具端检测文件变短会自动从头读；已显示的行
    留在工具里，不会消失——用户要求"储存到关闭工具为止"）。
  * 服务器只负责追加；任何异常都吞掉，绝不影响战斗。
  * 名称解析（角色/技能）懒加载 role_names.json / skill_names.json，
    找不到就回退 "role 123" / "skill 456"。
"""
import io
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
# 跑离线测试时由 _run_tests.py 指向 _tmp_battle_log_test.jsonl，避免测试
# 开战把正在运行的服务器的战斗日志截断。
# ⚠️ 2026-10-22（用户实报"挂机看日志时又跳出开场获得被动"）：单独运行
# `python _test_xxx.py` 时不会经过 _run_tests.py，没有环境变量，会把测试
# 日志写进正在看的 battle_log.jsonl（battle id 0、seq 从 1 重来），工具端
# 看起来就是"战斗中又冒出一遍开场被动"。这里按进程名兜底：只要脚本名是
# `_test_*` / `_tmp_*` 就强制写临时文件（显式设置 AKATSUKI_BATTLE_LOG 的
# 测试仍优先）。`_tmp_*` 是开发期临时脚本（探针/一次性验证），同样不能
# 碰正在看的 battle_log.jsonl。
_argv0 = os.path.basename(sys.argv[0] or "")
if ((_argv0.startswith("_test_") or _argv0.startswith("_tmp_"))
        and not os.environ.get("AKATSUKI_BATTLE_LOG")):
    os.environ["AKATSUKI_BATTLE_LOG"] = os.path.join(
        HERE, "_tmp_battle_log_%d.jsonl" % os.getpid())
LOG_FILE = (os.environ.get("AKATSUKI_BATTLE_LOG")
            or os.path.join(HERE, "battle_log.jsonl"))
ROLE_NAMES = os.path.join(HERE, "role_names.json")
TOOL_ROLES = os.path.join(HERE, "battle_tool_roles.json")
SKILL_NAMES = os.path.join(HERE, "skill_names.json")

_lock = threading.RLock()
_seq = 0
_battle_id = 0
_battle_tag = ""
_role_cache = None
_skill_cache = None


def _load_json(path):
    try:
        with io.open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _roles():
    global _role_cache
    if _role_cache is None:
        names = {}
        tool = _load_json(TOOL_ROLES).get("roles") or {}
        for rid, rec in tool.items():
            if isinstance(rec, dict):
                nm = rec.get("name")
                if nm:
                    names[str(rid)] = nm
        base = _load_json(ROLE_NAMES).get("roles") or {}
        for rid, rec in base.items():
            if isinstance(rec, dict) and rec.get("name"):
                names[str(rid)] = rec["name"]
        _role_cache = names
    return _role_cache


def _skills():
    global _skill_cache
    if _skill_cache is None:
        _skill_cache = _load_json(SKILL_NAMES)
    return _skill_cache


def role_name(rid):
    try:
        rid = int(rid)
    except (TypeError, ValueError):
        return str(rid)
    return _roles().get(str(rid)) or ("role %s" % rid)


def skill_name(sid):
    try:
        sid = int(sid)
    except (TypeError, ValueError):
        return str(sid)
    nm = _skills().get(str(sid)) or ""
    return nm or ("技能 %s" % sid)


def _online_debug_off():
    try:
        import server_config as _SC
        return bool(_SC.ONLINE and not _SC.DEBUG_TOOLS)
    except Exception:
        return False


def begin(conn, title, lines=None):
    """新战斗：截断日志文件，写标题与开场信息。"""
    if _online_debug_off():
        return
    global _seq, _battle_id, _battle_tag
    with _lock:
        _seq = 0
        _battle_id += 1
        # conn.addr 是 ('127.0.0.1', port) 元组；`"%s" % tuple` 会把它当
        # 多个格式参数 → TypeError: not all arguments converted。
        _battle_tag = str(getattr(conn, "addr", ""))
        # 新一场截断前留一份上一场的副本（.prev），误覆盖时还能找回。
        try:
            if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 0:
                import shutil
                shutil.copyfile(LOG_FILE, LOG_FILE + ".prev")
        except OSError:
            pass
        try:
            with io.open(LOG_FILE, "w", encoding="utf-8", newline="\n"):
                pass
        except OSError:
            pass
    emit(conn, title, kind="battle")
    for line in lines or []:
        emit(conn, line, kind="battle")


def emit(conn, text, kind="event"):
    """追加一条日志。失败静默（战斗优先）。"""
    if _online_debug_off():
        return
    if not text:
        return
    global _seq
    try:
        ts = time.strftime("%H:%M:%S")
        with _lock:
            _seq += 1
            rec = {"seq": _seq, "ts": ts, "kind": kind,
                   "battle": _battle_id, "text": str(text)}
            try:
                with io.open(LOG_FILE, "a", encoding="utf-8",
                             newline="\n") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            except OSError:
                pass
    except Exception:
        pass


def status(conn, text):
    emit(conn, text, kind="status")


def action(conn, text):
    emit(conn, text, kind="action")


def damage(conn, text):
    emit(conn, text, kind="damage")


def at_bonus(conn, text):
    emit(conn, text, kind="at_bonus")


def system(conn, text):
    emit(conn, text, kind="system")
