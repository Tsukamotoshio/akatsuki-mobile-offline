# -*- coding: utf-8 -*-
"""每账号存档的读写层。

离线（AKATSUKI_ONLINE=0）继续使用 servers/save_state.json，
保证现有 263 份测试和单机玩法完全不变。
线上（AKATSUKI_ONLINE=1）使用：

    <SAVE_DIR>/<uid>.json            主档
    <SAVE_DIR>/<uid>.json.bak        上一次成功写入
    <BACKUP_DIR>/saves/<uid>/*.json  带时间戳的备份（默认保留 30 份）

写入一律 tmp + fsync + os.replace；每账号一把 RLock。
"""
import io
import json
import os
import shutil
import tempfile
import threading
import time

import server_config as SC


_LOCKS = {}
_LOCKS_GUARD = threading.Lock()
# 每账号最多每 5 分钟一份时间戳备份（正常事件驱动写档 + 5 分钟自动存档；
# 保留 36 份 ≈ 最近 3 小时，另有每日 03:00 全量 tar 备份 7 天）。
_BACKUP_EVERY = 300
_BACKUP_KEEP = 36
_last_backup = {}


def _log(msg):
    try:
        print("[save_store] %s" % msg, flush=True)
    except Exception:
        pass


def conn_uid(conn):
    if conn is None:
        return None
    uid = getattr(conn, "account_uid", None)
    if not uid:
        try:
            uid = conn.state.get("account_uid")
        except Exception:
            uid = None
    return str(uid) if uid else None


def _lock_for(uid):
    uid = str(uid)
    with _LOCKS_GUARD:
        lock = _LOCKS.get(uid)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[uid] = lock
        return lock


def _safe_dev_name(name):
    name = str(name or "").strip()
    return "".join(c if (c.isalnum() or c in "._-") else "_"
                   for c in name) or "player"


def dev_save_path(username):
    """开发版多账号：localtest 用原全局档，其余用 saves/dev-<name>.json。"""
    if str(username or "") == "localtest":
        return SC.LEGACY_SAVE_PATH
    return os.path.join(SC.SAVE_DIR, "dev-%s.json" % _safe_dev_name(username))


def save_path(conn):
    """在线按账号；开发版多账号按 --token；离线回退旧全局档。"""
    uid = conn_uid(conn)
    if getattr(conn, "dev_multi", False) and uid:
        return dev_save_path(getattr(conn, "username", "") or uid)
    if SC.ONLINE and uid:
        return os.path.join(SC.SAVE_DIR, uid + ".json")
    return SC.LEGACY_SAVE_PATH


def save_path_for_uid(uid):
    return os.path.join(SC.SAVE_DIR, str(uid) + ".json")


def load_for_uid(uid):
    """不依赖 conn 的按账号读档（私人活动给离线好友发邮件用）。"""
    path = save_path_for_uid(uid)
    if not os.path.exists(path):
        return {}
    try:
        with io.open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_for_uid(uid, data):
    """不依赖 conn 的按账号写档（只给已存在的账号存档补字段）。"""
    if not isinstance(data, dict):
        return False
    path = save_path_for_uid(uid)
    with _lock_for(uid):
        try:
            _atomic_write(path, _json_text(data), backup=bool(SC.ONLINE))
            if SC.ONLINE:
                _maybe_backup(uid, path)
            return True
        except OSError as e:
            _log("账号 %s 存档写入失败：%s" % (uid, e))
            return False


def _json_text(data):
    return json.dumps(data, ensure_ascii=False, indent=1)


def _atomic_write(path, text, backup=False):
    """同目录临时文件 + fsync + os.replace。"""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(
        prefix=os.path.basename(path) + ".tmp.", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if backup and os.path.exists(path):
            try:
                shutil.copy2(path, path + ".bak")
            except OSError:
                pass
        os.replace(tmp, path)
        # 目录 fsync（Linux 上保证 rename 持久化；Windows 没有 O_DIRECTORY）
        if hasattr(os, "O_DIRECTORY"):
            try:
                dfd = os.open(d, os.O_DIRECTORY)
                os.fsync(dfd)
                os.close(dfd)
            except OSError:
                pass
        return True
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def ensure(conn, account=None):
    """确保该账号有存档；没有就从新账号模板复制。返回路径。"""
    dev = bool(getattr(conn, "dev_multi", False))
    if not SC.ONLINE and not dev:
        return SC.LEGACY_SAVE_PATH
    uid = conn_uid(conn)
    if not uid and account is not None:
        uid = getattr(account, "uid", None)
    if not uid:
        return SC.LEGACY_SAVE_PATH
    path = save_path(conn) if dev else save_path_for_uid(uid)
    if os.path.exists(path):
        return path
    with _lock_for(uid):
        if os.path.exists(path):
            return path
        data = None
        try:
            with io.open(SC.TEMPLATE_PATH, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            _log("读取新账号模板失败：%s" % e)
        if not isinstance(data, dict):
            data = {"quests": {}}
        _atomic_write(path, _json_text(data), backup=False)
        _log("新账号存档已创建：%s" % path)
    return path


def load(conn):
    """读取存档；缺失返回 {}。线上损坏时尝试 .bak，再移到 corrupt。"""
    path = save_path(conn)
    if not os.path.exists(path):
        return {}
    try:
        with io.open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
        raise ValueError("not a dict")
    except Exception as e:
        bak = path + ".bak"
        if os.path.exists(bak):
            try:
                with io.open(bak, encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    _log("主档损坏，使用 .bak：%s" % path)
                    return data
            except Exception:
                pass
        if SC.ONLINE:
            try:
                cdir = os.path.join(SC.DATA_DIR, "corrupt")
                os.makedirs(cdir, exist_ok=True)
                dst = os.path.join(
                    cdir, os.path.basename(path) + "." +
                    time.strftime("%Y%m%d_%H%M%S"))
                shutil.move(path, dst)
                _log("主档损坏且无可用备份，已隔离：%s -> %s" % (path, dst))
            except OSError:
                pass
        _log("读取存档失败：%s（%s）" % (path, e))
        return {}


def _maybe_backup(uid, path, force=False):
    if not SC.ONLINE or not os.path.exists(path):
        return None
    now = time.time()
    last = _last_backup.get(uid, 0)
    if not force and now - last < _BACKUP_EVERY:
        return None
    bdir = os.path.join(SC.BACKUP_DIR, "saves", str(uid))
    try:
        os.makedirs(bdir, exist_ok=True)
        name = time.strftime("%Y%m%d_%H%M%S", time.localtime(now))
        dst = os.path.join(bdir, name + ".json")
        if os.path.exists(dst):
            dst = os.path.join(bdir, name + "_%d.json" % int(now * 1000 % 1000))
        shutil.copy2(path, dst)
        _last_backup[uid] = now
        _prune_dir(bdir, _BACKUP_KEEP)
        return dst
    except OSError as e:
        _log("备份失败 %s：%s" % (uid, e))
        return None


def _prune_dir(path, keep):
    try:
        names = sorted(n for n in os.listdir(path) if n.endswith(".json"))
        for n in names[:-keep] if keep > 0 else names:
            try:
                os.unlink(os.path.join(path, n))
            except OSError:
                pass
    except OSError:
        pass


def backup_dir_for(uid):
    return os.path.join(SC.BACKUP_DIR, "saves", str(uid))


def list_backups(uid, limit=50):
    """时间戳备份列表（新→旧）：[(文件名, 字节, mtime)]。"""
    bdir = backup_dir_for(uid)
    out = []
    try:
        for name in os.listdir(bdir):
            if not name.endswith(".json"):
                continue
            p = os.path.join(bdir, name)
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append((name, st.st_size, st.st_mtime))
    except OSError:
        return []
    out.sort(key=lambda x: (x[2], x[0]), reverse=True)
    return out[:max(1, int(limit))]


def _safe_backup_name(name):
    name = os.path.basename(str(name or ""))
    if not name.endswith(".json") or name.startswith("."):
        raise ValueError("备份文件名不合法：%s" % name)
    return name


def restore_backup(uid, name):
    """把指定时间戳备份恢复到主档；恢复前先备份当前主档。"""
    uid = str(uid)
    name = _safe_backup_name(name)
    bdir = backup_dir_for(uid)
    src = os.path.join(bdir, name)
    if not os.path.isfile(src):
        raise ValueError("备份不存在：%s" % name)
    path = save_path_for_uid(uid)
    with _lock_for(uid):
        if os.path.exists(path):
            try:
                os.makedirs(bdir, exist_ok=True)
                stamp = time.strftime("%Y%m%d_%H%M%S")
                shutil.copy2(path, os.path.join(
                    bdir, stamp + "_before_restore.json"))
                _prune_dir(bdir, _BACKUP_KEEP)
            except OSError:
                pass
        shutil.copy2(src, path)
        try:
            _log("账号 %s 已回档到 %s" % (uid, name))
        except Exception:
            pass
        return path


def backup_uid(uid, reason="manual"):
    """不需要 conn 的即时备份（管理台/回档前用）。"""
    uid = str(uid)
    path = save_path_for_uid(uid)
    if not os.path.exists(path):
        return None
    bdir = backup_dir_for(uid)
    try:
        os.makedirs(bdir, exist_ok=True)
        name = time.strftime("%Y%m%d_%H%M%S") + "_" + reason + ".json"
        dst = os.path.join(bdir, name)
        shutil.copy2(path, dst)
        _prune_dir(bdir, _BACKUP_KEEP)
        return dst
    except OSError as e:
        _log("备份失败 %s：%s" % (uid, e))
        return None


def save_exists(uid):
    return os.path.isfile(save_path_for_uid(uid))


def copy_save(src_uid, dst_uid, reason="copy"):
    """把源账号主档复制到目标账号（目标先备份）。两账号都应离线。"""
    src = save_path_for_uid(src_uid)
    dst = save_path_for_uid(dst_uid)
    if not os.path.isfile(src):
        raise ValueError("源账号没有存档：%s" % src_uid)
    try:
        with io.open(src, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("源存档不是 JSON 对象")
    except Exception as e:
        raise ValueError("源存档读取失败：%s" % e)
    with _lock_for(dst_uid):
        if os.path.exists(dst):
            backup_uid(dst_uid, "before_" + reason)
        os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
        shutil.copy2(src, dst)
        _log("存档复制 %s -> %s (%s)" % (src_uid, dst_uid, reason))
        return dst


def archive_save(uid, reason="deleted"):
    """删除账号时把主档和 .bak 移到 data/deleted_saves/，不直接销毁。"""
    uid = str(uid)
    path = save_path_for_uid(uid)
    if not os.path.isfile(path):
        return None
    adir = os.path.join(SC.DATA_DIR, "deleted_saves")
    os.makedirs(adir, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    dst = os.path.join(adir, "%s_%s_%s.json" % (uid, stamp, reason))
    with _lock_for(uid):
        shutil.move(path, dst)
        bak = path + ".bak"
        if os.path.isfile(bak):
            try:
                shutil.move(bak, dst + ".bak")
            except OSError:
                pass
        _log("存档归档 %s -> %s" % (uid, dst))
        return dst


def save(conn, data, force=False):
    """写入存档。data 必须是 dict（quests.SAVE_KEYS 过滤后的结果）。"""
    if not isinstance(data, dict):
        return False
    uid = conn_uid(conn)
    online = bool((SC.ONLINE or getattr(conn, "dev_multi", False)) and uid)
    path = save_path(conn)
    try:
        text = _json_text(data)
    except (TypeError, ValueError) as e:
        _log("存档序列化失败：%s" % e)
        return False
    if not online:
        try:
            _atomic_write(path, text, backup=False)
            return True
        except OSError as e:
            _log("离线存档写入失败：%s" % e)
            return False
    with _lock_for(uid):
        try:
            _atomic_write(path, text, backup=True)
            _maybe_backup(uid, path, force=force)
            return True
        except OSError as e:
            _log("账号 %s 存档写入失败：%s" % (uid, e))
            return False


def backup(conn, reason="manual"):
    """立即生成一份带时间戳的备份；返回路径或 None。"""
    path = save_path(conn)
    if not os.path.exists(path):
        return None
    uid = conn_uid(conn) or "legacy"
    bdir = os.path.join(SC.BACKUP_DIR, "saves", str(uid))
    try:
        os.makedirs(bdir, exist_ok=True)
        name = time.strftime("%Y%m%d_%H%M%S") + "_" + reason + ".json"
        dst = os.path.join(bdir, name)
        shutil.copy2(path, dst)
        _prune_dir(bdir, _BACKUP_KEEP)
        return dst
    except OSError as e:
        _log("手动备份失败 %s：%s" % (uid, e))
        return None


def import_file(conn, src_path):
    """把旧存档 JSON 导入该账号；导入前备份现有档。"""
    try:
        with io.open(src_path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        raise ValueError("读取导入文件失败：%s" % e)
    if not isinstance(data, dict):
        raise ValueError("导入文件不是 JSON 对象")
    ensure(conn)
    path = save_path(conn)
    if os.path.exists(path):
        backup(conn, "before_import")
    ok = save(conn, data, force=True)
    if not ok:
        raise OSError("写入存档失败")
    return path


def cleanup_tmp(root=None, max_age=3600):
    """清理异常退出留下的临时文件。"""
    root = root or SC.DATA_DIR
    now = time.time()
    removed = 0
    try:
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                if ".tmp." not in name:
                    continue
                p = os.path.join(dirpath, name)
                try:
                    if now - os.path.getmtime(p) > max_age:
                        os.unlink(p)
                        removed += 1
                except OSError:
                    pass
    except OSError:
        pass
    return removed
