"""装在应用里的服务器自动更新：启动时查一次发布地址，有新的就下载、核对、换上（app_boot.py 调用，make_update.py 打包）。

- 发布地址下的 index.json：{"body": 一段 JSON, "sig": 它的签名}。body = {"packages": {安装包版本: {"number", "file", "sha256", "size"}},
  "apk": {"build", "url", "note"}}。签名用 RSA（PKCS#1 v1.5 + SHA-256），公钥在安装包里，签名不对的一律不要；更新包由签过名的 sha256 认。
- 更新包是 zip：manifest.json {"base": 安装包版本, "number", "files": {名字: {"sha256", "from"}}, "drop": [名字]} 和 files/ 下的内容。
  名字以 app/（服务器程序和数据）或 patch/（补丁服发给客户端的文件）开头。from 是安装包里原文件的名字：内容是差异，和它拼出新文件；没有 from 的是整份。
- 每个更新包都是相对安装包的，换上 = 重新解开安装包再换掉改过的文件，退回 = 不换。新的一版连着几次没跑稳就记进 bad，退回上一个跑稳过的。
  玩家的数据（存档、账号）更新和退回都不碰；改存档格式前 save.py 自己会另存一份。
- 配置里可以有 "mirrors"：[备用的发布地址]，url 取不到清单时挨个试。清单的 body 里也可以有，记在 state.json 里，不换安装包也能加地址。
连不上、下载不完都不影响进游戏：下次启动接着来。
"""
import hashlib
import json
import os
import posixpath
import shutil
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib

TRIES = 3                       # 新的一版几次没跑稳就不用了
CHECK, AGAIN, DOWNLOAD = 3, 6, 25         # 秒。查清单、换备用地址查清单、下载最多等多久
OPS = struct.Struct("<III")     # 差异的一步：从原文件的哪里、抄多少、后面跟着多少新内容
DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")
PLAYERS = ("app/data/saves/", "app/data/backups/", "app/data/accounts", "app/config/", "app/installed.json")       # 玩家的数据和本机状态，更新包不能动
CERTS = ("/apex/com.android.conscrypt/cacerts", "/system/etc/security/cacerts")


class Refused(Exception):
    """更新包或清单不能用。"""


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def encoded(data, size):
    tail = DIGEST_INFO + hashlib.sha256(data).digest()
    return int.from_bytes(b"\0\1" + b"\xff" * (size - len(tail) - 3) + b"\0" + tail, "big")


def signed(data, sig, n, e=65537):
    return pow(int(sig, 16), e, n) == encoded(data, (n.bit_length() + 7) // 8)


def allowed(name):
    return name.startswith(("app/", "patch/")) and posixpath.normpath(name) == name and "\\" not in name and ":" not in name and not name.startswith(PLAYERS)


def patched(old, delta):
    """原文件 + 差异 → 新文件的一段段内容。"""
    old, at = memoryview(old), 0
    while at < len(delta):
        start, size, extra = OPS.unpack_from(delta, at)
        at += OPS.size
        yield old[start:start + size]
        yield delta[at:at + extra]
        at += extra


def store(path, parts):
    """写成文件，返回 sha256。资源包有几十 MB，边拼边写。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    digest = hashlib.sha256()
    with open(path, "wb") as f:
        for part in parts:
            f.write(part)
            digest.update(part)
    return digest.hexdigest()


def trust():
    """安卓的 Python 不知道系统证书放在哪。"""
    context = ssl.create_default_context()
    folder = next((f for f in CERTS if os.path.isdir(f)), None)
    for name in os.listdir(folder) if folder else ():
        try:
            context.load_verify_locations(os.path.join(folder, name))
        except (OSError, ssl.SSLError) as e:
            print("证书 %s 读不了：%s" % (name, e))
    return context


def resolve(host, seconds):
    """查域名没有超时可设，网络不好时要等很久：先在别的线程里查，到时间就当没网。查到的系统会记住，连接时不用再查。"""
    found = threading.Event()

    def look():
        try:
            socket.getaddrinfo(host, None)
            found.set()
        except OSError:
            pass
    thread = threading.Thread(target=look, daemon=True)
    thread.start()
    thread.join(seconds)
    if not found.is_set():
        raise TimeoutError("查不到 %s 的地址" % host)


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def write_json(path, data):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)


class Updater:
    """root：放更新包的目录；base：安装包里程序的版本；config：安装包里的 {"url", "key", "build"}，key 是公钥的模数（十六进制）。"""

    def __init__(self, root, base, config):
        self.root, self.base, self.config = root, base, config
        self.patch, self.stage = os.path.join(root, "patch"), os.path.join(root, "stage")
        os.makedirs(root, exist_ok=True)
        self.ready = False                                          # 换好了，开始跑这一版的程序了
        self.running = 0                                            # 真正解开在用的是哪一版，app_boot.unpack 记
        fresh = {"base": base, "good": 0, "bad": [], "trying": 0, "tries": 0, "mirrors": []}
        self.state = {**fresh, "base": None, **read_json(self._path("state.json"), {})}
        self.url = config["url"]
        if self.state.get("base") != base:                        # 装了新的安装包：以前的更新包都是相对旧包的
            for name in os.listdir(root):
                if name.endswith((".zip", ".part")):
                    os.remove(self._path(name))
            self.state = {**fresh, "mirrors": self.state["mirrors"]}
            self._save()

    def _path(self, name):
        return os.path.join(self.root, name)

    def _save(self):
        write_json(self._path("state.json"), self.state)

    def package(self, number):
        return self._path("%d.zip" % number)

    def number(self):
        """现在该用哪一版更新，0 = 安装包原样。"""
        have = [int(n[:-4]) for n in os.listdir(self.root) if n.endswith(".zip") and n[:-4].isdigit()]
        return max((n for n in have if n not in self.state["bad"]), default=0)

    # ---- 查和下载 ----
    def check(self, get=None):
        """查清单，有新的就下载好。返回要不要提示换安装包（{"url", "note"} 或 None）。网络上什么怪事都可能有，出什么错都不能挡住进游戏。"""
        get = get or self._get
        try:
            body = self._index(get)
            new = body["packages"].get(self.base)
            if new and new["number"] > self.number() and new["number"] not in self.state["bad"]:
                self._fetch(new, get)
            apk = body.get("apk") or {}
            return {"url": apk["url"], "note": apk.get("note", "")} if apk.get("build", 0) > self.config.get("build", 0) else None
        except Exception as e:
            print("没有更新：%s: %s" % (type(e).__name__, e))
            return None

    def _urls(self):
        return list(dict.fromkeys([self.config["url"], *self.config.get("mirrors", []), *self.state["mirrors"]]))

    def _index(self, get):
        """第一个取得到、签名对的清单。self.url 留在给它的那个地址上，更新包先从那里下。"""
        urls = self._urls()
        for i, self.url in enumerate(urls, 1):
            try:
                index = json.loads(get("index.json", CHECK if i == 1 else AGAIN, 1 << 20))
                body = index["body"].encode()
                if not signed(body, index["sig"], int(self.config["key"], 16)):
                    raise Refused("清单的签名不对")
                break
            except Exception as e:
                if i == len(urls):
                    raise
                print("换下一个地址：%s: %s" % (type(e).__name__, e))
        body = json.loads(body)
        if (mirrors := body.get("mirrors") or []) != self.state["mirrors"]:
            self.state["mirrors"] = mirrors
            self._save()
        return body

    def _fetch(self, new, get):
        """从给清单的地址下更新包，那里没有就换别的地址（包是按清单里的 sha256 认的）。只是慢就不换，下次启动接着下。"""
        rest = [u for u in self._urls() if u != self.url]
        while True:
            try:
                return self._download(new, get)
            except TimeoutError:
                raise
            except Exception as e:
                if not rest:
                    raise
                print("换下一个地址：%s: %s" % (type(e).__name__, e))
                self.url = rest.pop(0)

    def _download(self, new, get):
        part = self._path("%d.part" % new["number"])
        have = os.path.getsize(part) if os.path.exists(part) else 0
        if have < new["size"]:
            get(new["file"], DOWNLOAD, new["size"], part, have)
        with open(part, "rb+") as f:
            data = f.read()
            os.fsync(f.fileno())                                    # 落盘了才改成正式的名字
        if len(data) < new["size"]:
            raise TimeoutError("%s 没下载完（%d / %d）" % (new["file"], len(data), new["size"]))
        got = sha256(data)
        if got != new["sha256"]:
            os.remove(part)
            raise Refused("更新包 %s 校验不对" % new["file"])
        os.replace(part, self.package(new["number"]))
        print("更新包 %d 下载好了（%d 字节）" % (new["number"], new["size"]))

    def _get(self, name, seconds, limit, part=None, have=0):
        """取一个文件。给了 part 就接着 have 往后写，到时间没下完抛 TimeoutError，已经下到的留着。"""
        end = time.monotonic() + seconds
        url = self.url.rstrip("/") + "/" + name
        resolve(urllib.parse.urlsplit(url).hostname, min(seconds, AGAIN))
        request = urllib.request.Request(url, headers={"User-Agent": "orpheus", "Cache-Control": "no-cache", **({"Range": "bytes=%d-" % have} if have else {})})
        with urllib.request.urlopen(request, timeout=min(seconds, AGAIN), context=trust() if url.startswith("https:") else None) as r:
            if have and r.status != 206:                         # 不支持续传，从头给的
                have = 0
            chunks, size = [], have
            out = open(part, "ab" if have else "wb") if part else None
            try:
                while chunk := r.read(65536):
                    size += len(chunk)
                    if size > limit:
                        raise Refused("%s 比说好的大" % name)
                    out.write(chunk) if out else chunks.append(chunk)
                    if time.monotonic() > end:
                        raise TimeoutError("%s 没下载完（%d / %d）" % (name, size, limit))
            finally:
                if out:
                    out.close()
        return b"".join(chunks)

    # ---- 换上 ----
    def prepare(self, original):
        """把该用的那一版改过的文件拼好放在 self.stage 下，返回 ([名字], [去掉的名字])。original(名字) → 安装包里的原文件。
        内容对不上的整版不要；写不进去（空间不够）抛 OSError，不算这一版的错。"""
        while number := self.number():
            shutil.rmtree(self.stage, ignore_errors=True)
            try:
                with zipfile.ZipFile(self.package(number)) as z:
                    manifest = json.loads(z.read("manifest.json"))
                    if manifest["base"] != self.base or manifest["number"] != number:
                        raise Refused("不是给这个安装包的")
                    if bad := [n for n in (*manifest["files"], *manifest["drop"]) if not allowed(n)]:
                        raise Refused("不该动的文件 %s" % bad)
                    for name, info in manifest["files"].items():
                        data = z.read("files/" + name)
                        if store(os.path.join(self.stage, name), patched(original(info["from"]), data) if info["from"] else [data]) != info["sha256"]:
                            raise Refused("%s 拼出来的不对" % name)
                    return list(manifest["files"]), manifest["drop"]
            except (ValueError, KeyError, TypeError, struct.error, zlib.error, zipfile.BadZipFile, Refused) as e:
                print("更新 %d 不能用：%s: %s" % (number, type(e).__name__, e))
                self._reject(number)
        return [], []

    def _reject(self, number):
        self.state["bad"].append(number)
        self._save()

    def begin(self):
        """要跑 number() 这一版了，先记一次；连着 TRIES 次没跑稳的不用了，换成上一版。"""
        while (number := self.number()) != self.state["good"]:
            if self.state["trying"] != number:
                self.state.update(trying=number, tries=0)
            if self.state["tries"] < TRIES:
                self.state["tries"] += 1
                return self._save()
            print("更新 %d 跑不起来，退回" % number)
            self._reject(number)

    def postpone(self, running):
        """这次换不上，还用原来的 running 那一版；不算新的一版没跑稳。"""
        self.running = running
        self.state["tries"] = 0
        self._save()

    def failed(self):
        """出错退出了。还没跑稳的这一版下次直接退回；还没开始跑它就出的错（比如解到一半空间满了）不算它的。"""
        if self.state["tries"] and self.running == self.state["trying"]:
            self.state["tries"] = TRIES if self.ready else self.state["tries"] - 1
            self._save()

    def steady(self):
        """服务器起来了：以后最多退到这一版，更旧的包删掉。"""
        if self.running != self.state["good"] or self.state["tries"]:
            self.state.update(good=self.running, trying=0, tries=0)
            self._save()
            for name in os.listdir(self.root):
                if name.endswith((".zip", ".part")) and int(name.split(".")[0]) < self.running:
                    os.remove(self._path(name))
