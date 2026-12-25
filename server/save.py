"""存档。过渡期就是旧实现的 save_state.json（格式不变：顶层是各个存档键），写入改成原子的。

旧实现和新模块经同一个 Store 落盘：桥启动时用它接管旧的 quests.persist，新模块要存的键用 add_keys 注册
（旧实现只存白名单 SAVE_KEYS 里的键，不注册就会在它下一次落盘时被冲掉）。
每个账号一份文件（accounts.py）。
"""
import json
import os
import shutil
import tempfile
import threading
import time


def replace(src, dst, tries=20, wait=0.05):
    """os.replace；Windows 上目标正被别的程序（杀毒、备份）打开时会拒绝访问，等一会儿再试。"""
    for left in reversed(range(tries)):
        try:
            return os.replace(src, dst)
        except PermissionError:
            if not left:
                raise
            time.sleep(wait)


def write_json(path, data):
    """同目录临时文件 → fsync → 替换；替换前留一份 .bak。"""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        if os.path.exists(path):
            shutil.copyfile(path, path + ".bak")
        replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class Store:
    """一个账号的存档文件。owner：登录着这个账号的会话（net/session）。"""
    owner = None
    _swapped = False                                 # 文件被 overwrite 换过，会话里的还是旧状态

    def __init__(self, path, keys):
        self.path = path
        self.keys = list(keys)
        self._lock = threading.Lock()                # 旧代码的定时器、GM 线程也会落盘

    def beside(self, path):
        """另一个账号的存档：存档键和这个共用同一份，以后 add_keys 两边都有。"""
        other = Store(path, ())
        other.keys = self.keys
        return other

    def add_keys(self, keys):
        self.keys += [k for k in keys if k not in self.keys]

    def load(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def restore(self):
        """登录读档：存档键里有值的。没有存档 = 新号；存档坏了照常抛出（不能当新号开始，下次落盘会冲掉它）。"""
        try:
            data = self.load()
        except FileNotFoundError:
            return {}
        self._swapped = False
        return {k: data[k] for k in self.keys if data.get(k)}

    def overwrite(self, data):
        """管理页回档、导入：整份换掉。到下次登录读档之前不再落盘，否则还在线的会话会用旧状态盖掉它。"""
        with self._lock:
            write_json(self.path, data)
            self._swapped = True

    def save(self, state):
        """只写存档键里有值的（和旧实现一致）。
        没有任务进度（quests）不写：读档失败时的空状态不能把存档冲掉（旧 persist 的保护，所有落盘入口共用）。"""
        if not state.get("quests"):
            return
        with self._lock:
            if self._swapped:
                return
            write_json(self.path, {k: state[k] for k in self.keys if state.get(k)})
