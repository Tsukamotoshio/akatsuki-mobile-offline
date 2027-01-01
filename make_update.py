"""打应用内自动更新的更新包（怎么用、格式见 updater.py）。

  key   生成签名用的一对密钥：私钥 private.json 只留在自己电脑上，update.json（发布地址 + 公钥）给 patch_apk.py --update
          python make_update.py key --url https://… --version 1.0.0 --out <目录>
  pack  比较发出去的安装包和现在的代码、数据，改过的部分打成更新包，连同签过名的 index.json 放进 --out；把这两样传到发布地址
        （--out 里的 versions.json 记着资源包发布过的版本号，要留着；它和 update.json 在同一个目录，patch_apk.py --update 也要用）
          python make_update.py pack --apk <发出去的安装包> --cache <下载缓存目录> --key <private.json> --out <目录> --number 1
        发了几个安装包时，每个还要支持的各打一次
  apk   登记新安装包：版本比它旧的安装包启动时提示换新的，点了用浏览器打开 --apk-url
          python make_update.py apk --version 1.1.0 --apk-url https://… --note "<说明>" --key <private.json> --out <目录>

更新包只有和安装包里原文件的差异，没有整份的游戏文件；新加的文件是整份放的，会列出来；其中有资源包、图片或数据时停下，确认过再加 --whole。
"""
import argparse
import json
import math
import os
import re
import secrets
import zipfile
import zlib

import embed
from app_boot import ASSET, UPDATE, VERSION, original
from updater import OPS, encoded, sha256

BITS, E = 3072, 65537
STEP = 32                      # 字节。按这么长的块找相同的内容


def build(version):
    """版本号 → 比较新旧用的编号：1.2.3 → 10203。"""
    if not re.fullmatch(r"[1-9]\d*(\.(0|[1-9]\d?)){2}", version):
        raise SystemExit("版本号要写成 1.0.0 这样的三段，后两段不超过 99：%s" % version)
    major, minor, patch = map(int, version.split("."))
    return major * 10000 + minor * 100 + patch


# ---- 签名 ----
def prime(bits):
    while True:
        n = secrets.randbits(bits) | 3 << (bits - 2) | 1
        if all(n % p for p in (3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)) and n % E != 1 and probably_prime(n):
            return n


def probably_prime(n, rounds=40):
    d, s = n - 1, 0
    while not d % 2:
        d, s = d // 2, s + 1
    for _ in range(rounds):
        x = pow(secrets.randbelow(n - 3) + 2, d, n)
        if x not in (1, n - 1) and not any((x := x * x % n) == n - 1 for _ in range(s - 1)):
            return False
    return True


def make_key(bits=BITS):
    p, q = prime(bits // 2), prime(bits // 2)
    return {"n": "%x" % (p * q), "d": "%x" % pow(E, -1, math.lcm(p - 1, q - 1))}


def sign(data, key):
    n = int(key["n"], 16)
    return "%x" % pow(encoded(data, (n.bit_length() + 7) // 8), int(key["d"], 16), n)


# ---- 差异 ----
def delta(old, new):
    """updater.patched 的反过来：new 里和 old 一样的段落记成「从哪里抄多少」，其余照放。"""
    where = {}
    for i in range(0, len(old) - STEP + 1, STEP):
        where.setdefault(old[i:i + STEP], i)
    steps, fresh, at = [], 0, 0                     # steps：[(从哪里, 抄多少, 前面的新内容)]；fresh：还没写出去的新内容从哪开始
    while at + STEP <= len(new):
        found = where.get(new[at:at + STEP])
        if found is None:
            at += 1
            continue
        a, b = found, at
        while a and b > fresh and old[a - 1] == new[b - 1]:
            a, b = a - 1, b - 1
        size = at - b + STEP
        while a + size + 4096 <= len(old) and old[a + size:a + size + 4096] == new[b + size:b + size + 4096]:
            size += 4096
        while a + size < len(old) and b + size < len(new) and old[a + size] == new[b + size]:
            size += 1
        steps.append((a, size, new[fresh:b]))
        fresh = at = b + size
    out, pending = [], (0, 0)
    for start, size, before in steps:
        out += (OPS.pack(*pending, len(before)), before)
        pending = (start, size)
    return b"".join((*out, OPS.pack(*pending, len(new) - fresh), new[fresh:]))


# ---- 打包 ----
def renumber(versions, packed, shas, ledger):
    """客户端只重新下载版本号变大的资源包，生成数据的脚本重跑时不一定换号，这里统一定：和安装包里一样的用安装包的号，和上次发布一样的用上次的号，否则再大一号。
    versions：holder 登记的 {包: 版本}；packed：安装包里的 {包: (版本, sha256)}；shas：现在的 {包: sha256}；ledger：{包: [上次发布的 sha256, 版本]}，改成这次的。"""
    out = dict(versions)
    for key, sha in shas.items():
        first, was = packed.get(key, (0, None))
        last = ledger.get(key)
        if sha == was and (not last or first > last[1] or last == [sha, first]):
            out[key] = first
        elif last and last[0] == sha and last[1] > first:
            out[key] = last[1]
        else:
            out[key] = max(versions[key], first, last[1] if last else 0) + 1
            ledger[key] = [sha, out[key]]
    return out


def holder(cache, ledger, apk=None):
    """→ (各资源包的版本, 改好的 holder)。
    apk：更新包要比较的安装包。不给就是在做新安装包：只有发布过更新的包要换号，不然客户端会一直用以前下载的那份。"""
    import UnityPy
    files = {embed.stem(rel): path for rel, path in embed.patch_files(cache).items() if rel.endswith(".unity3d") and not rel.startswith("dpdncs/")}       # dpdncs 的号是内容校验值，不同内容就是不同的包
    data = embed.content(embed.HOLDER, files[embed.HOLDER])
    env = UnityPy.load(data)
    obj = next(o for o in env.objects if o.type.name == "MonoBehaviour")
    tree = obj.read_typetree()
    table = tree["_assetBundleVersionSerializeDic"]
    versions = {k: v["_version"] for k, v in zip(table["_keys"], table["_values"])}
    packed = {}
    if apk:
        with zipfile.ZipFile(apk) as z:
            for name in z.namelist():
                key = embed.stem(name.removeprefix("assets/"))
                if key in files and key in versions and name.startswith("assets/"):
                    packed[key] = (int(name[:-len(".unity3d")].rsplit("_", 1)[1]), sha256(z.read(name)))
    if gone := sorted(ledger.keys() - files.keys()):
        raise SystemExit("发布过更新的资源包不见了，更新过的玩家会一直用改过的那份；想改回原版就把原版文件放回来：%s" % gone)
    new = renumber(versions, packed, {k: sha256(embed.content(k, p)) for k, p in files.items() if k in versions and (apk or k in ledger)}, ledger)
    if new != versions:
        table["_values"] = [{**v, "_version": new[k], "_checksum": 0} if new[k] != v["_version"] else v for k, v in zip(table["_keys"], table["_values"])]
        obj.save_typetree(tree)
        data = env.file.save(packer="none")
    return new, data


def now(cache, lang, apk, ledger, number=0, note=""):
    """现在的代码和数据：{更新包里的名字: 内容}。"""
    with zipfile.ZipFile(apk) as z:
        release = {"version": json.loads(z.read(UPDATE))["version"], "number": number, "note": note}
    versions, registry = holder(cache, ledger, apk)
    out = {}
    for name, data in embed.server_entries(lang, release):
        out["app/" + name] = data if isinstance(data, bytes) else read(data)
    for rel, path in embed.patch_files(cache).items():
        name = embed.stamped(rel, versions) if rel.endswith(".unity3d") else rel
        out["patch/" + name] = registry if name == embed.HOLDER else embed.content(rel, path)
    return out


def read(path):
    with open(path, "rb") as f:
        return f.read()


def same(name, old, new):
    """JSON 只有空白不同也算一样，不用发；键的先后有用处，换了顺序算不同。"""
    if old == new or not name.endswith(".json"):
        return old == new
    try:
        before = json.loads(old.decode("utf-8"))
    except ValueError:
        return False                                    # 安装包里的那份是坏的：照发
    return json.dumps(before) == json.dumps(json.loads(new.decode("utf-8")))


def package(apk, new, number, path):
    """→ (安装包版本, 大半是新内容的文件)。"""
    with zipfile.ZipFile(apk) as z, zipfile.ZipFile(z.open(ASSET)) as inner:
        base, was = z.read(VERSION).decode(), original(z, inner)
        app = {"app/" + n for n in inner.namelist() if not n.endswith("/")}
        assets = {n[len("assets/"):] for n in z.namelist() if n.startswith("assets/")}
        bundles = {embed.stem(n): n for n in assets if n.endswith(".unity3d")}
        files, blobs, whole = {}, {}, []
        for name, data in new.items():
            top, _, rel = name.partition("/")
            source = name if name in app or top == "patch" and (rel in assets or "orpheus/files/" + rel in assets) else None
            if not source and top == "patch" and embed.stem(rel) in bundles:
                source = "patch/" + bundles[embed.stem(rel)]
            old = was(source) if source else None
            if source == name and same(name, old, data):
                continue
            if source == name and top == "patch" and rel.endswith(".unity3d") and not rel.startswith(("holder/", "dpdncs/")):
                raise SystemExit("%s 改了内容，holder 里的版本号没变，客户端不会重新下载" % rel)
            change = delta(old, data) if source else None
            smaller = change is not None and len(zlib.compress(change)) < len(zlib.compress(data))
            files[name] = {"sha256": sha256(data), "from": source if smaller else None}
            blobs[name] = change if smaller else data
            if not smaller or len(change) > len(data) // 2:
                whole.append(name)
        manifest = {"base": base, "number": number, "files": files, "drop": sorted(app - new.keys())}
    embed.write_zip(path, [("manifest.json", json.dumps(manifest, ensure_ascii=False).encode()), *(("files/" + n, b) for n, b in sorted(blobs.items()))])
    return base, whole


def publish(out, key, packages=None, apk=None):
    """把 packages（{安装包版本: (更新号, 文件名)}）和新安装包 apk 登记进 --out 里的 index.json，重新签名。"""
    path = os.path.join(out, "index.json")
    old = load(path)
    body = json.loads(old["body"]) if old else {"packages": {}}
    for base, (number, file) in (packages or {}).items():
        if number <= body["packages"].get(base, {"number": 0})["number"]:
            raise SystemExit("更新号要比上次的 %d 大" % body["packages"][base]["number"])
        data = read(os.path.join(out, file))
        body["packages"][base] = {"number": number, "file": file, "sha256": sha256(data), "size": len(data)}
    if apk:
        if apk["build"] < body.get("apk", {"build": 0})["build"]:
            raise SystemExit("版本比登记过的旧（编号 %d < %d）" % (apk["build"], body["apk"]["build"]))
        body["apk"] = apk
    config = load(os.path.join(out, "update.json"))
    body.pop("mirrors", None)
    if config.get("mirrors"):
        body["mirrors"] = [config["url"], *config["mirrors"]]
    text = json.dumps(body, ensure_ascii=False)
    save(path, {"body": text, "sig": sign(text.encode(), key)})


def load(path):
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path, data):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="what", required=True)
    k = sub.add_parser("key")
    k.add_argument("--url", required=True, help="发布地址（index.json 所在的目录）")
    k.add_argument("--mirror", action="append", default=[], help="备用的发布地址，放同样的文件；可以写几次")
    k.add_argument("--version", required=True, help="这个安装包的版本号，如 1.0.0，每发一个新安装包加大")
    k.add_argument("--out", required=True)
    p = sub.add_parser("pack")
    p.add_argument("--apk", required=True)
    p.add_argument("--cache", required=True)
    p.add_argument("--key", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--number", type=int, required=True, help="更新号，一次比一次大")
    p.add_argument("--note", default="", help="这次更新的说明，显示在管理页最上面")
    p.add_argument("--lang", default="zh")
    p.add_argument("--whole", action="store_true", help="允许放整份的资源包、图片和数据（先看过不是原游戏的内容）")
    n = sub.add_parser("apk")
    n.add_argument("--version", required=True, help="新安装包的版本号，和生成它时 key 给的一样")
    n.add_argument("--apk-url", required=True, help="新安装包的下载地址")
    n.add_argument("--note", default="", help="给玩家看的说明")
    n.add_argument("--key", required=True)
    n.add_argument("--out", required=True)
    a = ap.parse_args()
    number = build(a.version) if a.what != "pack" else None
    os.makedirs(a.out, exist_ok=True)
    if a.what == "key":
        private = os.path.join(a.out, "private.json")
        if os.path.exists(private):
            with open(private, encoding="utf-8") as f:
                key = json.load(f)
        else:                                               # 已经发出去的安装包只认原来的那把，不能重新生成
            key = make_key()
            with open(private, "w", encoding="utf-8") as f:
                json.dump(key, f)
        with open(os.path.join(a.out, "update.json"), "w", encoding="utf-8") as f:
            json.dump({"url": a.url, "mirrors": a.mirror, "key": key["n"], "version": a.version, "build": number}, f)
        return
    with open(a.key, encoding="utf-8") as f:
        key = json.load(f)
    if a.what == "apk":
        return publish(a.out, key, apk={"build": number, "url": a.apk_url, "note": ("版本 %s\n%s" % (a.version, a.note)).strip()})
    record = os.path.join(a.out, "versions.json")
    ledger = load(record)
    file = "update-%d-%s.zip" % (a.number, secrets.token_hex(3))       # 每次换名字：发布地址有缓存时也不会取到旧的
    path = os.path.join(a.out, file)
    base, whole = package(a.apk, now(a.cache, a.lang, a.apk, ledger, a.number, a.note), a.number, path)
    print("更新包 %s：%.2f MB" % (file, os.path.getsize(path) / 1e6))
    for name in whole:
        print("  整份：%s" % name)
    if not a.whole and any(not n.startswith(("app/server/", "app/rules/")) and not n.endswith((".txt", ".json")) or n.startswith("app/data/") for n in whole):
        os.remove(path)
        raise SystemExit("有整份的资源包、图片或数据，没有发布。确认不是原游戏的内容后加 --whole")
    save(record, ledger)                                # 先记账再登记：断在中间也不会把同一个号发给不同的内容
    publish(a.out, key, {base: (a.number, file)})


if __name__ == "__main__":
    main()
