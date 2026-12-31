"""存档。每个账号一个 JSON 文件（accounts.py）：顶层是各个存档键，加一个 version（格式版本号）。写入是原子的，留一份 .bak。

改了存档格式（换键名、换结构）：VERSION 加 1，在 MIGRATIONS 里写从上一版改过来的函数。读到旧版本的存档时先另存一份原样的，
再一步步改到现在的版本；比程序还新的存档不读（改装了旧版程序），免得丢掉它不认识的东西。
"""
import json
import os
import shutil
import tempfile
import threading
import time
from copy import deepcopy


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


def copy(src, dst):
    """拷一份：写完落了盘才换成正式的名字，断电不会留下半个文件。"""
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    shutil.copyfile(src, dst + ".tmp")
    with open(dst + ".tmp", "rb+") as f:
        os.fsync(f.fileno())
    replace(dst + ".tmp", dst)


VERSION = 1
MIGRATIONS = {}                                      # {版本号: fn(data)}：把这一版的存档原地改成下一版。没写的就是只换了版本号（0 → 1：加版本号之前的存档）
# 好几个模块共用的存档键；只有一个模块用的写在那个模块的 SAVE_KEYS 里
SHARED_KEYS = (
    "quests", "granted_giftbox_triggers", "player_name", "change_name_cnt", "player_context", "player_lv", "player_xp",
    "currencies", "energies", "energy_cycle", "energy_cap", "items", "item_slot_next", "backpack_buys", "mails", "notifications", "login_bonus", "airship",
    "roles_owned", "role_dupes", "role_dupe_serial", "role_uid_override", "role_base_gone", "role_max_extra", "role_locked",
    "role_lv", "role_attr_bonus", "avatar_lv", "avatar_unlock", "role_avatars", "craft_swap", "orbments", "role_fit_migrated", "equip_lv", "equip_ovr", "equip_items",
    "deploy", "deploy_uids", "team_sub", "team_sub_uids", "deploy_slots",
    "achievements", "achv_rewarded", "achv_daily", "achv_weekly", "achv_monthly", "achv_cum", "achv_pct_snapshot",
    "train_count", "char_train_count", "qb_clear_count", "raid_all", "combat_stats", "monster_book")


def migrate(data, path=None):
    """存档内容改成现在的版本。path 给了就先把旧版本的文件另存为 <path>.v<版本号>（已经有了就留着最早那份）。
    不是存档、版本太新、改不过来都抛 ValueError。"""
    if not isinstance(data, dict):
        raise ValueError("不是存档")
    version = data.get("version", 0)
    if type(version) is not int or version > VERSION:
        raise ValueError("存档的版本（%s）比程序的（%d）新，先更新程序" % (version, VERSION))
    if version < VERSION and path and not os.path.exists("%s.v%d" % (path, version)):
        copy(path, "%s.v%d" % (path, version))
    try:
        for old in range(version, VERSION):
            MIGRATIONS.get(old, lambda data: None)(data)
    except (KeyError, TypeError, AttributeError) as e:
        raise ValueError("版本 %d 的存档改不成现在的格式：%r" % (version, e)) from e
    data["version"] = VERSION
    return data


class Store:
    """一个账号的存档文件。owner：登录着这个账号的会话（net/session）。"""
    owner = None
    number = 1                                       # 账号编号
    _swapped = False                                 # 文件被 overwrite 换过，会话里的还是旧状态

    def __init__(self, path, keys):
        self.path, self.keys = path, tuple(keys)
        self._lock = threading.Lock()                # 会话的定时器、管理页在别的线程

    def load(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)

    def restore(self):
        """登录读档：存档键里有值的。没有存档 = 新号；存档坏了照常抛出（不能当新号开始，下次落盘会冲掉它）。"""
        try:
            data = self.load()
        except FileNotFoundError:
            return {}
        migrate(data, self.path)
        self._swapped = False
        return {k: data[k] for k in self.keys if data.get(k)}

    def overwrite(self, data):
        """管理页回档、导入：整份换掉。到下次登录读档之前不再落盘，否则还在线的会话会用旧状态盖掉它。"""
        migrate(deepcopy(data))                      # 太新的不收；旧的等登录读档时再改
        with self._lock:
            write_json(self.path, data)
            self._swapped = True

    def save(self, state):
        """只写存档键里有值的。没有任务进度（quests）不写：读档失败时的空状态不能把存档冲掉。"""
        if not state.get("quests"):
            return
        with self._lock:
            if self._swapped:
                return
            write_json(self.path, {"version": VERSION, **{k: state[k] for k in self.keys if state.get(k)}})


def adopt(old, new):
    """存档换了位置：新位置还没有、旧位置有，就拷过来（旧的留着）。"""
    if os.path.exists(old) and not os.path.exists(new):
        copy(old, new)


def keep_copy(path, folder, day, keep=10):
    """每天第一次登录时留一份存档（管理页可以回到它），只留最近几份。坏了的存档不留，免得挤掉好的。"""
    name = "daily_%s_000000.json" % day.strftime("%Y%m%d")
    if not os.path.exists(path) or os.path.exists(os.path.join(folder, name)):
        return
    try:
        migrate(Store(path, ()).load())
    except ValueError:
        return
    copy(path, os.path.join(folder, name))
    for old in sorted(n for n in os.listdir(folder) if n.startswith("daily_") and n.endswith(".json"))[:-keep]:
        os.remove(os.path.join(folder, old))
