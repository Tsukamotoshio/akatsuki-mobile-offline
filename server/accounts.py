"""账号库：用户名 + 密码，每个账号一份存档。客户端没有注册界面，在管理页注册；没注册的用户名登不进去。

data/accounts.json：{"accounts": [{"id", "name", "salt", "hash", "rounds", "created", "last_login"}]}
存档：data/saves/<编号>.json。每天第一次登录留一份备份，在 data/backups/（1 号账号）、data/backups/<编号>/。
用户名不分大小写（登录框里首字母容易被输入法改成大写）；密码只存 PBKDF2 的结果。没有 hash 的账号（管理页重设过）用下一次登录输入的密码。
"""
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone

from .core.clock import business_day
from .save import Store, keep_copy, write_json

log = logging.getLogger(__name__)
NAME = re.compile(r"[A-Za-z0-9_-]{4,20}")
PASSWORD = re.compile(rb"[A-Za-z0-9]{4,30}")               # 登录框的密码栏只收字母和数字，别的字符会丢掉
ROUNDS = 200_000
FIRST = 1
FIELDS = {"id", "name", "salt", "hash", "rounds", "created", "last_login"}
BAD_NAME = "用户名要 4 到 20 位的字母、数字、_ 或 -"
BAD_PASSWORD = "密码要 4 到 30 位的字母、数字"


class Refused(Exception):
    """没有这个用户名，或者密码不对、不合格式。"""


def _digest(password, salt, rounds):
    return hashlib.pbkdf2_hmac("sha256", password, bytes.fromhex(salt), rounds).hex()


def _set_password(account, password):
    salt = secrets.token_hex(16)
    account.update(salt=salt, rounds=ROUNDS, hash=_digest(password, salt, ROUNDS))


def _named(accounts, name):
    return next((a for a in accounts if a["name"].lower() == name.lower()), None)


def _numbered(accounts, number):
    account = next((a for a in accounts if a["id"] == number), None)
    if not account:
        raise ValueError("没有这个账号")
    return account


class Accounts:
    def __init__(self, path, folder, keys, backups):
        """path：账号文件；folder：存档目录；keys：存档键；backups：备份目录。"""
        self.path, self.folder, self._keys, self._backups = path, folder, keys, backups
        self._stores, self._lock = {}, threading.RLock()       # 游戏服和管理页是两个线程

    def _load(self):
        """没有文件 = 还没有账号。文件坏了，或者文件不见了而别的账号的存档还在，都抛 ValueError：当成没有账号的话，存档会认错主人。"""
        try:
            with open(self.path, encoding="utf-8") as f:
                accounts = json.load(f)["accounts"]
            if any(not FIELDS <= set(a) for a in accounts):
                raise ValueError("账号文件里有缺项的账号")
            return accounts
        except FileNotFoundError:
            if os.path.exists(self.path + ".bak") or self._others():
                raise ValueError("账号文件 %s 不见了，用同目录的 .bak 恢复" % self.path) from None
            return []
        except (KeyError, TypeError, json.JSONDecodeError) as e:
            raise ValueError("账号文件的格式不对：%r" % e) from None

    def _others(self):
        """1 号以外的账号的存档。只有 1 号的：账号库出现之前的存档，归第一个注册的人。"""
        return os.path.isdir(self.folder) and any(name.split(".")[0] != str(FIRST) for name in os.listdir(self.folder))

    def _save(self, accounts):
        write_json(self.path, {"accounts": accounts})

    def _path(self, number):
        return os.path.join(self.folder, "%d.json" % number)

    def _next(self, accounts):
        """新账号的编号。跳过已经有存档文件的编号：账号文件丢了重建时，不会接到别人的存档。"""
        if not accounts:
            return FIRST
        number = max(a["id"] for a in accounts) + 1
        while os.path.exists(self._path(number)):
            number += 1
        return number

    def store(self, number):
        with self._lock:
            if number not in self._stores:
                self._stores[number] = Store(self._path(number), self._keys)
                self._stores[number].number = number
            return self._stores[number]

    def register(self, name, password, now):
        """注册新账号 → 编号。填得不对抛 ValueError。"""
        with self._lock:
            accounts = self._load()
            if not isinstance(name, str) or not NAME.fullmatch(name):
                raise ValueError(BAD_NAME)
            if _named(accounts, name):
                raise ValueError("已经有叫 %s 的账号" % name)
            password = str(password or "").encode()
            if not PASSWORD.fullmatch(password):
                raise ValueError(BAD_PASSWORD)
            account = {"id": self._next(accounts), "name": name, "created": now, "last_login": 0}
            _set_password(account, password)
            self._save([*accounts, account])
            return account["id"]

    def login(self, name, password, now):
        """验证 → (编号, Store)。"""
        with self._lock:
            accounts = self._load()
            account = _named(accounts, name)
            if not account:
                raise Refused("没有叫 %s 的账号" % name)
            if account["hash"]:
                if not hmac.compare_digest(_digest(password, account["salt"], account["rounds"]), account["hash"]):
                    raise Refused("%s 的密码不对" % account["name"])
            elif PASSWORD.fullmatch(password):
                _set_password(account, password)
            else:
                raise Refused(BAD_PASSWORD)
            account["last_login"] = now
            self._save(accounts)
            return account["id"], self.store(account["id"])

    def open_save(self, name, password):
        """会话层登录用：验证 → 这个账号的 Store。"""
        number, store = self.login(name, password, int(time.time()))
        try:
            keep_copy(store.path, self.backups(number), business_day(datetime.now(timezone.utc)))
        except OSError:
            log.exception("每日备份没留下")
        return store

    def backups(self, number):
        return self._backups if number == FIRST else os.path.join(self._backups, str(number))

    def list(self):
        with self._lock:
            return [{key: a[key] for key in ("id", "name", "last_login")} for a in self._load()]

    def reset_password(self, number):
        with self._lock:
            accounts = self._load()
            _numbered(accounts, number)["hash"] = None
            self._save(accounts)

    def rename(self, number, name):
        with self._lock:
            accounts = self._load()
            account = _numbered(accounts, number)
            if not isinstance(name, str) or not NAME.fullmatch(name):
                raise ValueError(BAD_NAME)
            if _named(accounts, name) not in (None, account):
                raise ValueError("已经有叫 %s 的账号" % name)
            account["name"] = name
            self._save(accounts)
