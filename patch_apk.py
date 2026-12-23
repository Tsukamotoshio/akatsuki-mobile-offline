# -*- coding: utf-8 -*-
"""把日服手游 APK（com.userjoy.brcmjp 1.1.52）改成连本机服务器。

改四处 Unity 配置（APK 里 sharedassets0.assets 的 MonoBehaviour）和一处安卓资源，然后重新打包签名：

- ConfigSdk（名为 sdk）：GameSdkType 0x10（UJMars）→ 0x40000000（None）。登录不再走 Mars SDK，
  改走登录面板的用户名 / 密码直连（SceneLogin.LoginWithUserNamePassword）
- ConfigWebApis（webapis）：游戏 Web API 基址 → http://<host>:<web-port>/
- ConfigPatch（patch）：资源缓存授权（CacheAuthorization）的域名 → http://<host>:<patch-port>/，和补丁服一致。
  APK 里的补丁服列表本身是空的，由 Web API 的 GetAllLoginServers 下发（见 local_server.py）
- ConfigVersion（version）：语言（E_Lang）Jp → --lang 指定的。zh = 繁中：客户端改读 text_zh、avg_role_zh 和名字带 zh 的界面图集（包里都有），
  文本先用 design/text_tc.py 补全，
  字库里没有的假名和汉字用 design/font_tc.py 从日文、简中字库搬过来。版本（E_Edition）仍是日服，内容不变
- res/xml/dmm_olgid_network_security_config.xml：加 base-config 放行明文 HTTP
  （原文件只放行 dmm.com / dmm.co.jp，有它在时 usesCleartextTraffic 不起作用）
- lib/arm64-v8a/libil2cpp.so 四处指令（本地充值页要用，见 design/mall_charge.py；改前先核对原来的字节，版本不对就停）：
  1. UIMallItem.OnBuyClick：现金标价的商品点击后原本要先走年龄 / 充值额度确认面板。把「版本号不是 3 就直接付款」的条件跳转改成无条件跳转，
     并把它直接付款的调用（RunPay）换成点图标的处理（OnItemClick，弹带「購入 / キャンセル」的确认窗口），点价格按钮也先确认。
  2. PlayerMall.RequestBuy：发购买请求前，现金标价的商品要求开启 Bili 或 Mars SDK（这个包的 SDK 是「无」，所以请求发不出去、只在日志里写
     「開啟Bili或MarsSDK選項才能購買」）。把「货币种类不是 0 就发」的条件跳转改成无条件跳转。
  3. UIMallItem.SetPrice：现金标价的价格按钮原本是「货币符号 + 数字」，把拼接那一步去掉，只剩货币符号文本（设计表把它改成「無料」）。
  只改 arm64-v8a；armeabi-v7a 的包没有改（32 位手机上现金标价的商品照旧点不了）。

- 游戏内的管理页入口（apk_inject/ 下手写的 smali）：画面上一个可拖动的小圆点，点一下弹出小窗（WebView）打开管理页
  http://<host>:<admin-port>/（server/admin.py；管理页要认这个地址，所以 config/server.json 的 game_host 要和 --host 一样）。
  放进新的 classesN.dex，在清单里登记成 ContentProvider（应用启动时系统先建它，它再挂 Activity 生命周期回调），游戏自己的代码不动。
  --admin-port 0 不加。现在只在模拟器里能用：管理页只听电脑的 127.0.0.1，真机经局域网连不到（手机内运行 K7 时地址换成 127.0.0.1）。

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

from design import font_tc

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
LANGS = {"zh": 2, "jp": 3}
JAPAN = 3                                  # E_Edition.JAPAN
SDK_NONE = 0x40000000
SDK_UJMARS = 0x10
IL2CPP = os.path.join("lib", "arm64-v8a", "libil2cpp.so")
INJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "apk_inject")
PROVIDER = '<provider android:authorities="com.userjoy.brcmjp.orpheus.admindot" android:exported="false" android:name="orpheus.AdminDot"/>'
# (说明, 文件偏移（和虚拟地址相同）, 原来的 4 字节, 改成的 4 字节)：b.ne 0x12c3d14 → b 0x12c3d14；cbnz w20 → b；bl String.Concat → nop
IL2CPP_PATCHES = (
    ("UIMallItem.OnBuyClick：现金商品直接付款，跳过年龄确认", 0x12C3A94, bytes.fromhex("01140054"), bytes.fromhex("a0000014")),
    ("PlayerMall.RequestBuy：现金商品不再要求开启 Bili / Mars SDK 才发购买请求", 0x15163A8, bytes.fromhex("f4000035"), bytes.fromhex("07000014")),
    ("UIMallItem.OnBuyClick：现金商品点价格按钮也先弹确认窗口（和点图标一样）", 0x12C3D18, bytes.fromhex("5efbff97"), bytes.fromhex("0dfeff97")),
    ("UIMallItem.SetPrice：现金价格只显示货币符号文本", 0x12C2644, bytes.fromhex("31fd2594"), bytes.fromhex("1f2003d5")),
)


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


def set_lang(raw, lang):
    """ConfigVersion 最后两个字段：版本（E_Edition）、语言（E_Lang）。"""
    edition, cur = struct.unpack("<2i", raw[-8:])
    if edition != JAPAN or cur not in LANGS.values():
        raise SystemExit("ConfigVersion 的版本 / 语言是 %d / %d，不是预期的日服包" % (edition, cur))
    return raw[:-4] + struct.pack("<i", LANGS[lang])


def patch_shared(data_dir, web_url, patch_url, lang):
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
        if name not in ("sdk", "webapis", "patch", "version"):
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
        elif name == "version":
            raw = set_lang(raw, lang)
            print("ConfigVersion：语言 → %s" % lang)
        else:
            old = only_url(raw, off, "ConfigPatch")
            raw = replace_string(raw, old, patch_url)
            print("ConfigPatch（缓存授权域名）：%s → %s" % (old, patch_url))
        obj.set_raw_data(raw)
        found[name] = True
    missing = {"sdk", "webapis", "patch", "version"} - set(found)
    if missing:
        raise SystemExit("sharedassets0 里没找到配置：%s" % ", ".join(sorted(missing)))
    if lang == "zh":
        print("繁中字库：补了 %d 字" % len(font_tc.patch(env)))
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


def patch_il2cpp(work):
    path = os.path.join(work, IL2CPP)
    with open(path, "rb") as f:
        so = bytearray(f.read())
    for what, off, old, new in IL2CPP_PATCHES:
        if bytes(so[off:off + 4]) == new:
            print("libil2cpp.so：%s（已经改过）" % what)
            continue
        if bytes(so[off:off + 4]) != old:
            raise SystemExit("libil2cpp.so 0x%x 处是 %s，不是预期的 %s：版本不对，不改" % (off, so[off:off + 4].hex(), old.hex()))
        so[off:off + 4] = new
        print("libil2cpp.so：%s" % what)
    with open(path, "wb") as f:
        f.write(so)


def inject_admin_dot(work, url):
    """apk_inject/ 的 smali 放进下一个 smali_classesN（URL 填进去），清单里登记 provider。"""
    manifest = os.path.join(work, "AndroidManifest.xml")
    text = open(manifest, encoding="utf-8").read()
    if "orpheus.AdminDot" in text:
        raise SystemExit("清单里已经有 orpheus.AdminDot：这个 APK 改过了，请用原版")
    if text.count("</application>") != 1:
        raise SystemExit("AndroidManifest.xml 的格式和预期不符")
    names = os.listdir(work)
    taken = [int(n[len("classes"):-len(".dex")] or 1) for n in names if n.startswith("classes") and n.endswith(".dex")]
    taken += [int(n[len("smali_classes"):]) for n in names if n.startswith("smali_classes")] + [1] * ("smali" in names)
    target = os.path.join(work, "smali_classes%d" % (max(taken, default=1) + 1))
    for root, _, files in os.walk(INJECT):
        for name in files:
            if name.endswith(".smali"):
                src = os.path.join(root, name)
                dst = os.path.join(target, os.path.relpath(src, INJECT))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(src, encoding="utf-8") as f:
                    code = f.read().replace("@ADMIN_URL@", url)
                with open(dst, "w", encoding="utf-8") as f:
                    f.write(code)
    with open(manifest, "w", encoding="utf-8") as f:
        f.write(text.replace("</application>", "    " + PROVIDER + "\n    </application>"))
    print("管理页小圆点：%s → %s，打开 %s" % (INJECT, os.path.basename(target), url))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("apk", help="原版 APK（com.userjoy.brcmjp-1.1.52.360.apk）")
    ap.add_argument("-o", "--out", required=True, help="输出 APK")
    ap.add_argument("--host", required=True,
                    help="服务器地址（从手机 / 模拟器看到的电脑地址，如 MuMu 里是 10.0.2.2）")
    ap.add_argument("--lang", choices=sorted(LANGS), default="jp", help="界面语言：jp 日文（默认）、zh 繁中")
    ap.add_argument("--web-port", type=int, default=8081, help="游戏 Web API 端口（默认 8081）")
    ap.add_argument("--patch-port", type=int, default=8082, help="补丁服端口（默认 8082）")
    ap.add_argument("--admin-port", type=int, default=22711,
                    help="管理页端口（默认 22711，和 config/server.json 的 admin_port 一致）；0 = 不加游戏内的小圆点（只在模拟器里能用）")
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
        patch_shared(os.path.join(work, DATA_DIR), web_url, patch_url, a.lang)
        patch_il2cpp(work)
        if a.admin_port:
            inject_admin_dot(work, "http://%s:%d/" % (a.host, a.admin_port))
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
