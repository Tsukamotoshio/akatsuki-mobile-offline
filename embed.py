"""把服务器装进游戏 APK（patch_apk.py --embed 用）：装上就能玩，不用另开电脑。

往 apktool 解开的目录里加：
- lib/<ABI>/：Python 3.13 和它的依赖库
- assets/orpheus/python.zip：标准库、JNI 桥、入口 app_boot.py 和 local_server.py（ServerService.java 解到应用数据目录）
- assets/orpheus/server.zip：服务器代码、规则、生成好的数据（app_boot.py 解）
- assets/：OBB 的资源和更新过的资源包；assets/orpheus/files/：补丁服发的其他文件。都直接从安装包读（add_files）
- classesN.dex：apk_inject_java/ 的类和 Chaquopy 的 Java 类；清单里登记 provider 和单独进程的 service

Python 用 Chaquopy（MIT 许可证）发布在 Maven Central 的现成组件，不需要 Android SDK：Java 用 ecj 编译、r8 转成 dex，都是下载来的 jar，
用跑 apktool 的那个 Java 就行。版本固定，校验 sha256。
"""
import hashlib
import json
import os
import shutil
import subprocess
import urllib.request
import zipfile
import zlib

from app_boot import FILES
from local_server import STAMP
from server import rowfile

HERE = os.path.dirname(os.path.abspath(__file__))
JAVA_SRC = os.path.join(HERE, "apk_inject_java", "orpheus")
ABI = "arm64-v8a"
CENTRAL = "https://repo.maven.apache.org/maven2/"
CHAQUO = CENTRAL + "com/chaquo/python/"
# 用 3.13，不用 3.14：3.14.8 在 MuMu（把 arm 指令翻译成 x86 跑）里会写坏内存，几个线程同时干活时大多数会段错误；3.13 同样的测试没有问题
PARTS = {
    "target": (CHAQUO + "target/3.13.16-0/target-3.13.16-0-arm64-v8a.zip",
               "fae8cfd4d3910b6f978b22279fe820c0c6ba49d0ea20f7b106aa6130f1c8f355"),
    "stdlib": (CHAQUO + "target/3.13.16-0/target-3.13.16-0-stdlib-pyc.zip",
               "170942687a810350589202a65b4ee3b4b4c6344c5ddd750cdef35ab6cb727066"),
    "bootstrap": (CHAQUO + "runtime/bootstrap/17.2.0/bootstrap-17.2.0-3.13.imy",
                  "7f9baf492f6f55ffaf92de492e239b7d4e8e5ca7a0ab3a07698a35f413495276"),
    "bridge": (CHAQUO + "runtime/chaquopy/17.2.0/chaquopy-17.2.0-3.13-arm64-v8a.so",
               "24fdece46f44d5a0037191235d33f700d65cd6761742b747dd7594c5bc0924ad"),
    "jni": (CHAQUO + "runtime/libchaquopy_java/17.2.0/libchaquopy_java-17.2.0-3.13-arm64-v8a.so",
            "afc927a07bb62edd108315ed062fe5276029e7bebe692465fa95ae17fff1e3a2"),
    "classes": (CHAQUO + "runtime/chaquopy_java/17.2.0/chaquopy_java-17.2.0.jar",
                "9cf6f66ba74f89e334f9da3ffade49cfd3f48ed06030557299087216d7054c35"),
    # 再新的 ecj 要用 java.compiler 模块，裁剪过的 JRE（如 jadx 自带的）里没有
    "ecj": (CENTRAL + "org/eclipse/jdt/ecj/3.16.0/ecj-3.16.0.jar",
            "b382e19c6b48d50d00eb4e8bd5464883ba2e0de33dec1b39cda3d7f5dadd63a2"),
    "android": (CENTRAL + "com/google/android/android/4.1.1.4/android-4.1.1.4.jar",
                "84072541cbb711eff89f7277100ff854929a446dba7ceb1b195c340e0b4fd3cb"),
    "r8": ("https://dl.google.com/dl/android/maven2/com/android/tools/r8/9.6.3/r8-9.6.3.jar",
           "1b6a1ae2e088c7821256c71e1e5df7b0d0b1e4ed397bede779bfe116754895ac"),
}
HOLDER = "holder/assetbundleHolder.unity3d"
HOLDER_VERSION = "assets/holder/holderVersion.txt"
MIN_API = "24"
COMPONENTS = ('<provider android:authorities="com.userjoy.brcmjp.orpheus.server" android:exported="false" android:name="orpheus.ServerStarter"/>\n'
              '        <service android:exported="false" android:name="orpheus.ServerService" android:process=":server"/>')
# 不进包的：个人的存档和日志、只有生成数据时才用的、测试
DATA_SKIP = {"overlay", "build", "backups", "saves", "accounts.json", "accounts.json.bak", "gacha_wiki.html"}
BIG = 500_000                      # 字节
FIXED_TIME = (2020, 1, 1, 0, 0, 0)


def fetch(key, folder):
    url, sha = PARTS[key]
    path = os.path.join(folder, url.rsplit("/", 1)[1])
    if not os.path.exists(path):
        os.makedirs(folder, exist_ok=True)
        print("下载 %s …" % os.path.basename(path))
        urllib.request.urlretrieve(url, path + ".part")
        os.replace(path + ".part", path)
    with open(path, "rb") as f:
        got = hashlib.sha256(f.read()).hexdigest()
    if got != sha:
        raise SystemExit("%s 校验失败：%s（应为 %s），删掉它重新下载" % (path, got, sha))
    return path


def server_files():
    """[(包里的路径, 本机路径)]：和 tools/jp_mobile 的目录结构一样。"""
    out = []

    def add(top, keep):
        for root, dirs, files in os.walk(os.path.join(HERE, top)):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__" and not d.startswith(".") and keep(os.path.relpath(os.path.join(root, d), HERE)))
            for name in sorted(files):
                rel = os.path.relpath(os.path.join(root, name), HERE)
                if keep(rel):
                    out.append((rel.replace(os.sep, "/"), os.path.join(root, name)))

    add("server", lambda rel: not rel.startswith(os.path.join("server", "tests")))
    add("rules", lambda rel: True)
    add("data", lambda rel: rel.split(os.sep)[1] not in DATA_SKIP)
    return out


def stem(name):
    """资源包去掉文件名里的更新时间，认出同一个包的新旧版本。dpdncs 的尾数是内容校验值，不同的数是不同的包。"""
    return name if "dpdncs/" in name else STAMP.sub(r"\1\2", name)


def patch_files(cache):
    """补丁服发给客户端的文件 {相对路径: 本机路径}：原版的下载缓存，我们改过的（overlay）盖住同名的。"""
    found = {}
    for top in (cache, os.path.join(HERE, "data", "overlay")):
        for root, _, files in os.walk(top):
            for name in files:
                rel = os.path.relpath(os.path.join(root, name), top).replace(os.sep, "/")
                found[stem(rel)] = (rel, os.path.join(root, name))
    return dict(sorted(found.values()))


def content(rel, path):
    """资源包放进应用的内容：设计表和 holder 不压缩，更新时才能只发改过的几行（压缩过的改一处后面全变）。"""
    with open(path, "rb") as f:
        data = f.read()
    if not rel.startswith(("design/", "holder/")) or not rel.endswith(".unity3d"):
        return data
    import UnityPy
    return UnityPy.load(data).file.save(packer="none")


def compact(name, path):
    """大的数据文件换成占内存少的格式：设计表按需读。返回 (包里的名字, 内容)。"""
    folder = name.rpartition("/")[0]
    if not name.endswith(".json") or folder != "data/design" or os.path.getsize(path) < BIG:
        return name, path
    with open(path, encoding="utf-8") as f:
        return name[:-len(".json")] + rowfile.EXT, rowfile.dump(json.load(f))


def write_zip(path, entries):
    """entries：[(名字, bytes 或本机路径)]。时间戳固定，内容一样时文件也一样；返回内容的 sha256 作版本号。"""
    digest = hashlib.sha256()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for name, data in entries:
            if isinstance(data, str):
                with open(data, "rb") as f:
                    data = f.read()
            digest.update(name.encode() + b"\0" + hashlib.sha256(data).digest())
            info = zipfile.ZipInfo(name, FIXED_TIME)
            # 压过的和要直接读的不再压，省第一次启动的时间
            info.compress_type = zipfile.ZIP_STORED if name.endswith((".so", ".zip")) else zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    return digest.hexdigest()


def add_python(work, parts):
    libs = os.path.join(work, "lib", ABI)
    entries = [("stdlib.zip", parts["stdlib"]), ("bootstrap.zip", parts["bootstrap"]), ("native/java/chaquopy.so", parts["bridge"]),
               *(("boot/" + n, os.path.join(HERE, n)) for n in ("app_boot.py", "local_server.py", "updater.py"))]
    with zipfile.ZipFile(parts["target"]) as z:
        for name in sorted(z.namelist()):
            if name.startswith("jniLibs/%s/" % ABI) and name.endswith(".so"):
                with open(os.path.join(libs, os.path.basename(name)), "wb") as f:
                    f.write(z.read(name))
            elif name.startswith("lib-dynload/%s/" % ABI) and name.endswith(".so") and "test" not in name:
                entries.append(("native/" + os.path.basename(name), z.read(name)))
    shutil.copyfile(parts["jni"], os.path.join(libs, "libchaquopy_java.so"))
    return entries


def java_home(java):
    """PATH 里的 java 可能只是转发程序，问它自己。"""
    r = subprocess.run([java, "-XshowSettings:properties", "-version"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    for line in (r.stderr + r.stdout).splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "java.home":
            return value.strip()
    raise SystemExit("认不出 %s 的安装目录，请用 --java 指定" % java)


def add_classes(work, parts, java, tmp, run, number):
    out = os.path.join(tmp, "java")
    sources = [os.path.join(JAVA_SRC, n) for n in sorted(os.listdir(JAVA_SRC))]
    run([java, "-jar", parts["ecj"], "-source", "8", "-target", "8", "-encoding", "UTF-8", "-nowarn", "-proc:none",
         "-classpath", os.pathsep.join((parts["classes"], parts["android"])), "-d", out, *sources])
    classes = [os.path.join(root, n) for root, _, names in os.walk(out) for n in names]
    dex = os.path.join(tmp, "dex")
    os.makedirs(dex)
    run([java, "-cp", parts["r8"], "com.android.tools.r8.D8", "--release", "--min-api", MIN_API, "--lib", parts["android"],
         "--lib", java_home(java), "--output", dex, parts["classes"], *classes])
    shutil.move(os.path.join(dex, "classes.dex"), os.path.join(work, "classes%d.dex" % number))


def stamped(rel, versions):
    """包里的文件名：客户端按 holder 登记的版本号拼「包名_版本.unity3d」去读，文件名里没有或不同的照登记的来。dpdncs 和 holder 本来就不带。"""
    key = stem(rel)
    if rel.startswith(("dpdncs/", "holder/")):
        return rel
    if key not in versions:
        raise SystemExit("资源包没有在 holder 里登记：%s" % rel)
    return "%s_%d.unity3d" % (key[:-len(".unity3d")], versions[key])


def add_files(apk, cache, obb, changed, versions, registry):
    """往还没签名的 APK 里加大文件（不经过 apktool，省得解出来再压一遍）。
    OBB 里的资源并进来：Unity 的资源在 OBB 里和在 APK 里路径一样，没有 OBB 时引擎直接从 APK 读，装一个文件就能玩。
    资源包有更新的直接换成新的（连同登记它们的 holder），客户端第一次打开就是最新，不用下载。
    changed：{OBB 里的路径: 换成的内容}；versions：各资源包的版本；registry：登记着它们的 holder。"""
    files = patch_files(cache)
    bundles = {rel: path for rel, path in files.items() if rel.endswith(".unity3d")}
    newer = {"assets/" + stem(rel) for rel in bundles}
    with zipfile.ZipFile(apk, "a") as z, zipfile.ZipFile(obb) as src:
        taken = set(z.namelist())
        for info in src.infolist():
            if info.is_dir() or info.filename == HOLDER_VERSION or stem(info.filename) in newer:
                continue
            if info.filename in taken:
                raise SystemExit("OBB 和 APK 里都有 %s" % info.filename)
            new = zipfile.ZipInfo(info.filename, info.date_time)
            new.compress_type = info.compress_type
            z.writestr(new, changed[info.filename] if info.filename in changed else src.read(info))
        for rel, path in files.items():
            bundle = rel in bundles
            z.writestr("assets/" + stamped(rel, versions) if bundle else FILES + rel, registry if rel == HOLDER else content(rel, path), zipfile.ZIP_STORED if bundle else zipfile.ZIP_DEFLATED)
        # 客户端记着上次见过的这个数，变了才按包里的 holder 重新登记资源版本；不改的话，升级安装后会去下载、甚至找不到换过的包
        z.writestr(HOLDER_VERSION, str(zlib.crc32(z.read("assets/holder/assetbundleHolder.unity3d")) & 0x7FFFFFFF or 1))
    print("加完文件：%.0f MB" % (os.path.getsize(apk) / 1e6))


def fingerprint(cache, registry):
    """补丁服文件的指纹。只有资源不同的两个安装包也要分得开，更新包才不会给错。"""
    digest = hashlib.sha256(registry)
    for rel, path in patch_files(cache).items():
        with open(path, "rb") as f:
            digest.update(rel.encode() + hashlib.file_digest(f, "sha256").digest())
    return digest.hexdigest()


def server_entries(lang, release=None):
    """server.zip 的内容。release：安装包版本、热更新号和说明（server/release.py 读）。"""
    return [compact(*e) for e in server_files()] + [("app.json", json.dumps({"lang": lang, "game_host": "127.0.0.1"}).encode())] + (
        [("release.json", json.dumps(release, ensure_ascii=False).encode())] if release else [])


def embed(work, lang, java, tools_dir, tmp, run, dex_number, files, update=None):
    """files：fingerprint() 的结果。"""
    parts = {k: fetch(k, tools_dir) for k in PARTS}
    assets = os.path.join(work, "assets", "orpheus")
    os.makedirs(assets)
    release = None
    if update:
        with open(update, encoding="utf-8") as f:
            release = {"version": json.load(f)["version"], "number": 0, "note": ""}
    for name, entries in (("python", add_python(work, parts)), ("server", server_entries(lang, release))):
        path = os.path.join(assets, name + ".zip")
        version = write_zip(path, entries)
        if name == "server":
            version = hashlib.sha256((version + files).encode()).hexdigest()
        with open(os.path.join(assets, name + ".version"), "w", newline="") as f:
            f.write(version)
        print("%s.zip：%d 个文件，%.1f MB" % (name, len(entries), os.path.getsize(path) / 1e6))
    if update:
        shutil.copyfile(update, os.path.join(assets, "update.json"))
    add_classes(work, parts, java, tmp, run, dex_number)
    # 32 位的库留着的话，32 位手机会装上一个没有服务器的游戏
    shutil.rmtree(os.path.join(work, "lib", "armeabi-v7a"), ignore_errors=True)
    # server.zip 存成不压缩的，app_boot.py 才能直接在 APK 里随机读
    config = os.path.join(work, "apktool.yml")
    with open(config, encoding="utf-8") as f:
        text = f.read()
    if text.count("doNotCompress:\n") != 1 or text.count("minSdkVersion: 23\n") != 1:
        raise SystemExit("apktool.yml 的格式和预期不符")
    with open(config, "w", encoding="utf-8", newline="\n") as f:
        f.write(text.replace("minSdkVersion: 23\n", "minSdkVersion: %s\n" % MIN_API).replace("doNotCompress:\n", "doNotCompress:\n- assets/orpheus/server.zip\n- assets/orpheus/python.zip\n"))
    return COMPONENTS
