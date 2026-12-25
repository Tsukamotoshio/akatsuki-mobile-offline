"""把服务器装进游戏 APK（patch_apk.py --embed 用）：装上就能玩，不用另开电脑。

往 apktool 解开的目录里加：
- lib/<ABI>/：Python 3.14 和它的依赖库
- assets/orpheus/python.zip：标准库、JNI 桥、入口 app_boot.py 和 local_server.py（ServerService.java 解到应用数据目录）
- assets/orpheus/server.zip：服务器代码、规则、生成好的数据、下载缓存（app_boot.py 解）
- classesN.dex：apk_inject_java/ 的两个类和 Chaquopy 的 Java 类；清单里登记 provider 和单独进程的 service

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

from server import rowfile

HERE = os.path.dirname(os.path.abspath(__file__))
JAVA_SRC = os.path.join(HERE, "apk_inject_java", "orpheus")
ABI = "arm64-v8a"
CENTRAL = "https://repo.maven.apache.org/maven2/"
CHAQUO = CENTRAL + "com/chaquo/python/"
PARTS = {
    "target": (CHAQUO + "target/3.14.8-0/target-3.14.8-0-arm64-v8a.zip",
               "13e1b17b2bd52983e13bf830a47317109f51a00ed23ecd91e8bc7d007c3f9033"),
    "stdlib": (CHAQUO + "target/3.14.8-0/target-3.14.8-0-stdlib-pyc.zip",
               "5d31a87468ad6d7db6783e34b7857dcebb7405cf4b33dfeac077e2f9ad20e9f3"),
    "bootstrap": (CHAQUO + "runtime/bootstrap/17.2.0/bootstrap-17.2.0-3.14.imy",
                  "159e157116566534ae79df48d4cea413e250e923e5647c25d2e64237d12dea56"),
    "bridge": (CHAQUO + "runtime/chaquopy/17.2.0/chaquopy-17.2.0-3.14-arm64-v8a.so",
               "f88a24ef3ba606519ef4418aad7e197147a9a42dd1c268bda7dff157ddccbbcd"),
    "jni": (CHAQUO + "runtime/libchaquopy_java/17.2.0/libchaquopy_java-17.2.0-3.14-arm64-v8a.so",
            "de578f4afcbb89037f27fa15f24ff5c162230e5bfd3269440543fe90d6131a71"),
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
MIN_API = "24"
COMPONENTS = ('<provider android:authorities="com.userjoy.brcmjp.orpheus.server" android:exported="false" android:name="orpheus.ServerStarter"/>\n'
              '        <service android:exported="false" android:name="orpheus.ServerService" android:process=":server"/>')
# 不进包的：个人的存档和日志、只有生成数据时才用的、测试
DATA_SKIP = {"build", "backups", "saves", "legacy_build", "legacy_json", "legacy_pc_backup",
             "accounts.json", "accounts.json.bak", "gacha_wiki.html"}
LEGACY_SKIP = ("save_state.json", "chatroom_state.json", "live_stats.json", "dev_", "_")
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


def server_files(cache):
    """[(包里的路径, 本机路径)]：和 tools/jp_mobile 的目录结构一样，另加 cache/。"""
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
    add("legacy", lambda rel: rel.count(os.sep) == 1 and not os.path.basename(rel).startswith(LEGACY_SKIP)
        and rel.endswith((".py", ".json", ".tsv")))
    for root, dirs, files in os.walk(cache):
        dirs.sort()
        out += [("cache/" + os.path.relpath(os.path.join(root, n), cache).replace(os.sep, "/"), os.path.join(root, n)) for n in sorted(files)]
    return out


def compact(name, path):
    """大的数据文件换成占内存少的格式：设计表按需读，旧战斗代码的整个读但合并相同的值。返回 (包里的名字, 内容)。"""
    folder = name.rpartition("/")[0]
    if not name.endswith(".json") or folder not in ("data/design", "legacy") or os.path.getsize(path) < BIG:
        return name, path
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if folder == "legacy":
        return name, rowfile.dump_whole(data)
    return name[:-len(".json")] + rowfile.EXT, rowfile.dump(data)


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
            # Unity 的包已经压过，再压只会拖慢安装后的第一次启动
            info.compress_type = zipfile.ZIP_STORED if name.endswith((".unity3d", ".so", ".zip")) else zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    return digest.hexdigest()


def add_python(work, parts):
    libs = os.path.join(work, "lib", ABI)
    entries = [("stdlib.zip", parts["stdlib"]), ("bootstrap.zip", parts["bootstrap"]), ("native/java/chaquopy.so", parts["bridge"]),
               *(("boot/" + n, os.path.join(HERE, n)) for n in ("app_boot.py", "local_server.py"))]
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


def embed(work, cache, lang, java, tools_dir, tmp, run, dex_number):
    parts = {k: fetch(k, tools_dir) for k in PARTS}
    assets = os.path.join(work, "assets", "orpheus")
    os.makedirs(assets)
    for name, entries in (("python", add_python(work, parts)), ("server", [compact(*e) for e in server_files(cache)] + [("app.json", json.dumps({"lang": lang, "game_host": "127.0.0.1"}).encode())])):
        path = os.path.join(assets, name + ".zip")
        version = write_zip(path, entries)
        with open(os.path.join(assets, name + ".version"), "w", newline="") as f:
            f.write(version)
        print("%s.zip：%d 个文件，%.1f MB" % (name, len(entries), os.path.getsize(path) / 1e6))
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
