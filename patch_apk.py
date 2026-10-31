# -*- coding: utf-8 -*-
"""把日服手游 APK（com.userjoy.brcmjp 1.1.52）改成连本机服务器。

改三处 Unity 配置（APK 里 sharedassets0.assets 的 MonoBehaviour）和一处安卓资源，然后重新打包签名：

- ConfigSdk（名为 sdk）：GameSdkType 0x10（UJMars）→ 0x40000000（None）。登录不再走 Mars SDK，
  改走登录面板的用户名 / 密码直连（SceneLogin.LoginWithUserNamePassword）
- ConfigWebApis（webapis）：游戏 Web API 基址 → http://<host>:<web-port>/
- ConfigPatch（patch）：资源缓存授权（CacheAuthorization）的域名 → http://<host>:<patch-port>/，和补丁服一致。
  APK 里的补丁服列表本身是空的，由 Web API 的 GetAllLoginServers 下发（见 local_server.py）
- res/xml/dmm_olgid_network_security_config.xml：加 base-config 放行明文 HTTP
  （原文件只放行 dmm.com / dmm.co.jp，有它在时 usesCleartextTraffic 不起作用）

包名不变，OBB 仍放在 Android/obb/com.userjoy.brcmjp/。签名换成调试密钥，装之前要先卸载原版。

用法：
  python tools/jp_mobile/patch_apk.py <原版 APK> -o <输出 APK> --host 10.0.2.2

需要 Java 17+（--java，或 PATH 里的 java）。apktool 和 uber-apk-signer 不在时会下载到 --tools-dir，
版本固定、校验 sha256。
"""
import argparse
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.request

import UnityPy

TOOLS = {
    "apktool": ("https://github.com/iBotPeaches/Apktool/releases/download/v3.0.3/apktool_3.0.3.jar",
                "apktool_3.0.3.jar",
                "dbf930b076c6b9be08d57c449cacefc3bdd6b71ebd59b3066fc0e1f5b14f9423"),
    "signer": ("https://github.com/patrickfav/uber-apk-signer/releases/download/v1.3.0/uber-apk-signer-1.3.0.jar",
               "uber-apk-signer-1.3.0.jar",
               "e1299fd6fcf4da527dd53735b56127e8ea922a321128123b9c32d619bba1d835"),
}
DATA_DIR = os.path.join("assets", "bin", "Data")
SHARED = "sharedassets0.assets"
SPLIT_SIZE = 1 << 20
NSC = os.path.join("res", "xml", "dmm_olgid_network_security_config.xml")
SDK_NONE = 0x40000000
SDK_UJMARS = 0x10


def fetch_tool(key, tools_dir):
    url, name, sha = TOOLS[key]
    path = os.path.join(tools_dir, name)
    if not os.path.exists(path):
        os.makedirs(tools_dir, exist_ok=True)
        print("下载 %s …" % name)
        urllib.request.urlretrieve(url, path + ".part")
        got = hashlib.sha256(open(path + ".part", "rb").read()).hexdigest()
        if got != sha:
            os.remove(path + ".part")
            raise SystemExit("%s 校验失败：%s（应为 %s）" % (name, got, sha))
        os.replace(path + ".part", path)
    got = hashlib.sha256(open(path, "rb").read()).hexdigest()
    if got != sha:
        raise SystemExit("%s 校验失败：%s（应为 %s），删掉它重新下载" % (path, got, sha))
    return path


def run(cmd):
    print("$", " ".join(cmd))
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise SystemExit("命令失败（%d）：\n%s\n%s" % (r.returncode, r.stdout[-3000:], r.stderr[-3000:]))
    return r.stdout


def aligned_string(s):
    b = s.encode("utf-8")
    return struct.pack("<i", len(b)) + b + b"\0" * (-len(b) % 4)


def replace_string(raw, old, new):
    """换掉一个 Unity 序列化字符串（长度 + 内容 + 补齐 4 字节）；只许出现一次。"""
    src = aligned_string(old)
    if raw.count(src) != 1:
        raise SystemExit("找不到唯一的字符串 %r（出现 %d 次）" % (old, raw.count(src)))
    return raw.replace(src, aligned_string(new))


def body_offset(raw):
    """MonoBehaviour 头：m_GameObject(12) m_Enabled(4，含对齐) m_Script(12) m_Name(字符串)。"""
    n = struct.unpack_from("<i", raw, 28)[0]
    return 32 + n + (-n % 4)


def mono_name(raw):
    n = struct.unpack_from("<i", raw, 28)[0]
    return raw[32:32 + n].decode("utf-8", "replace")


def strings_after(raw, start, prefix):
    """body 里所有以 prefix 开头的序列化字符串。"""
    out, pos = [], start
    while pos + 4 <= len(raw):
        n = struct.unpack_from("<i", raw, pos)[0]
        if 0 < n < 512 and pos + 4 + n <= len(raw):
            s = raw[pos + 4:pos + 4 + n]
            if s.startswith(prefix.encode()):
                out.append(s.decode("utf-8"))
        pos += 4
    return out


def only_url(raw, start, what):
    """配置里必须恰好只有一个 http 地址，多了说明版本不同，宁可停下。"""
    urls = strings_after(raw, start, "http")
    if len(urls) != 1:
        raise SystemExit("%s 里应只有一个 http 地址，实际 %s" % (what, urls))
    return urls[0]


def patch_shared(data_dir, web_url, patch_url):
    parts = sorted((f for f in os.listdir(data_dir) if f.startswith(SHARED + ".split")),
                   key=lambda f: int(f.rsplit("split", 1)[1]))
    if not parts:
        raise SystemExit("%s 里没有 %s.split*" % (data_dir, SHARED))
    blob = b"".join(open(os.path.join(data_dir, p), "rb").read() for p in parts)
    env = UnityPy.load(blob)
    found = {}
    for obj in env.objects:
        if obj.type.name != "MonoBehaviour":
            continue
        raw = obj.get_raw_data()
        name = mono_name(raw)
        if name not in ("sdk", "webapis", "patch"):
            continue
        off = body_offset(raw)
        if name == "sdk":
            cur = struct.unpack_from("<i", raw, off)[0]
            if cur not in (SDK_UJMARS, SDK_NONE):
                raise SystemExit("ConfigSdk 的 GameSdkType 是 0x%x，不是预期的 UJMars" % cur)
            raw = raw[:off] + struct.pack("<i", SDK_NONE) + raw[off + 4:]
            print("ConfigSdk：GameSdkType 0x%x → 0x%x" % (cur, SDK_NONE))
        elif name == "webapis":
            old = only_url(raw, off, "ConfigWebApis")
            if "service.php" not in raw.decode("latin1"):
                raise SystemExit("ConfigWebApis 内容和预期不符")
            raw = replace_string(raw, old, web_url)
            print("ConfigWebApis：%s → %s" % (old, web_url))
        else:
            old = only_url(raw, off, "ConfigPatch")
            raw = replace_string(raw, old, patch_url)
            print("ConfigPatch（缓存授权域名）：%s → %s" % (old, patch_url))
        obj.set_raw_data(raw)
        found[name] = True
    missing = {"sdk", "webapis", "patch"} - set(found)
    if missing:
        raise SystemExit("sharedassets0 里没找到配置：%s" % ", ".join(sorted(missing)))
    out = env.file.save()
    if -(-len(out) // SPLIT_SIZE) != len(parts):
        # 多出来的分片不在 apktool.yml 的 doNotCompress 里，会被压缩打包
        raise SystemExit("%s 改后要切 %d 份，原来 %d 份；地址太长了"
                         % (SHARED, -(-len(out) // SPLIT_SIZE), len(parts)))
    for p in parts:
        os.remove(os.path.join(data_dir, p))
    for i in range(0, len(out), SPLIT_SIZE):
        with open(os.path.join(data_dir, "%s.split%d" % (SHARED, i // SPLIT_SIZE)), "wb") as f:
            f.write(out[i:i + SPLIT_SIZE])
    print("%s：%d 字节，切成 %d 份" % (SHARED, len(out), -(-len(out) // SPLIT_SIZE)))


def patch_nsc(work):
    path = os.path.join(work, NSC)
    text = open(path, encoding="utf-8").read()
    if "<base-config" in text or "<network-security-config>" not in text:
        raise SystemExit("%s 的格式和预期不符，没法放行明文" % NSC)
    text = text.replace("<network-security-config>",
                        '<network-security-config>\n    <base-config cleartextTrafficPermitted="true" />', 1)
    open(path, "w", encoding="utf-8").write(text)
    print("network_security_config：加 base-config 放行明文")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("apk", help="原版 APK（com.userjoy.brcmjp-1.1.52.360.apk）")
    ap.add_argument("-o", "--out", required=True, help="输出 APK")
    ap.add_argument("--host", required=True,
                    help="服务器地址（从手机 / 模拟器看到的电脑地址，如 MuMu 里是 10.0.2.2）")
    ap.add_argument("--web-port", type=int, default=8081, help="游戏 Web API 端口（默认 8081）")
    ap.add_argument("--patch-port", type=int, default=8082, help="补丁服端口（默认 8082）")
    ap.add_argument("--java", default=shutil.which("java") or "java", help="java 可执行文件")
    ap.add_argument("--tools-dir", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".tools"),
                    help="apktool / uber-apk-signer 存放目录")
    ap.add_argument("--keep-work", action="store_true", help="保留解包目录（调试用）")
    a = ap.parse_args()
    if os.path.exists(a.java):
        a.java = os.path.abspath(a.java)       # Windows 的 CreateProcess 不认带 / 的相对路径

    apktool = fetch_tool("apktool", a.tools_dir)
    signer = fetch_tool("signer", a.tools_dir)
    web_url = "http://%s:%d/" % (a.host, a.web_port)
    patch_url = "http://%s:%d/" % (a.host, a.patch_port)

    tmp = tempfile.mkdtemp(prefix="jpapk_")
    work = os.path.join(tmp, "work")
    try:
        run([a.java, "-jar", apktool, "d", "-s", "-f", "-o", work, a.apk])
        patch_nsc(work)
        patch_shared(os.path.join(work, DATA_DIR), web_url, patch_url)
        unsigned = os.path.join(tmp, "unsigned.apk")
        run([a.java, "-jar", apktool, "b", "-o", unsigned, work])
        signed_dir = os.path.join(tmp, "signed")
        run([a.java, "-jar", signer, "-a", unsigned, "-o", signed_dir, "--allowResign"])
        outs = [f for f in os.listdir(signed_dir) if f.endswith(".apk")]
        if len(outs) != 1:
            raise SystemExit("签名输出异常：%s" % outs)
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        shutil.move(os.path.join(signed_dir, outs[0]), a.out)
        print("完成：%s" % a.out)
    finally:
        if a.keep_work:
            print("解包目录保留在 %s" % tmp)
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
