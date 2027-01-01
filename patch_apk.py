# -*- coding: utf-8 -*-
"""把日服手游 APK（com.userjoy.brcmjp 1.1.52）改成连本机服务器。

改五处 Unity 配置（APK 里 sharedassets0.assets 的 MonoBehaviour）、一处安卓资源和清单，然后重新打包签名：

- ConfigSdk（名为 sdk）：GameSdkType 0x10（UJMars）→ 0x40000000（None）。登录不再走 Mars SDK，
  改走登录面板的用户名 / 密码直连（SceneLogin.LoginWithUserNamePassword）
- ConfigWebApis（webapis）：游戏 Web API 基址 → http://<host>:<web-port>/
- ConfigPatch（patch）：资源缓存授权（CacheAuthorization）的域名 → http://<host>:<patch-port>/，和补丁服一致。
  APK 里的补丁服列表本身是空的，由 Web API 的 GetAllLoginServers 下发（见 local_server.py）
- ConfigVersion（version）：语言（E_Lang）Jp → --lang 指定的。zh = 繁中：客户端改读 text_zh、avg_role_zh 和名字带 zh 的界面图集（包里都有），
  文本先用 design/text_tc.py 补全，
  字库里没有的假名和汉字用 design/font_tc.py 从日文、简中字库搬过来。版本（E_Edition）仍是日服，内容不变
- ConfigLogin（login）：登录画面默认填的用户名和密码（原版留下的开发账号）清空
- res/xml/dmm_olgid_network_security_config.xml：加 base-config 放行明文 HTTP
  （原文件只放行 dmm.com / dmm.co.jp，有它在时 usesCleartextTraffic 不起作用）
- AndroidManifest.xml：去掉 Facebook 和广告 SDK 的自启动入口；classes2.dex：不初始化 Facebook 和 DMM 的 SDK（联网上报、查手机上的应用）
- lib/arm64-v8a/libil2cpp.so 的指令（1–3 是本地充值页要用的，见 design/mall_charge.py；改前先核对原来的字节，版本不对就停）：
  1. UIMallItem.OnBuyClick：现金标价的商品点击后原本要先走年龄 / 充值额度确认面板。把「版本号不是 3 就直接付款」的条件跳转改成无条件跳转，
     并把它直接付款的调用（RunPay）换成点图标的处理（OnItemClick，弹带「購入 / キャンセル」的确认窗口），点价格按钮也先确认。
  2. PlayerMall.RequestBuy：发购买请求前，现金标价的商品要求开启 Bili 或 Mars SDK（这个包的 SDK 是「无」，所以请求发不出去、只在日志里写
     「開啟Bili或MarsSDK選項才能購買」）。把「货币种类不是 0 就发」的条件跳转改成无条件跳转。
  3. UIMallItem.SetPrice：现金标价的价格按钮原本是「货币符号 + 数字」，把拼接那一步去掉，只剩货币符号文本（设计表把它改成「無料」）。
  4. DistrictObjInfo.OnClick：街区里没有事件的地点图标不显示、但点得到，点了之后整个界面点不动，只能重新登录。
     改成事件列表是空的就直接返回（占用函数里「已锁住」分支写开发日志的位置）。
  5. UIRoleMenu.RefreshMenu：角色一览的主页面把「顯示全角色」开关藏起来，補佐员的教学（9043）要点它，就做不下去。改成显示（默认仍是开）。
  6. PanelAgeWarning.CheckAge：购买窗口点「購入」后还会问年龄、按年龄限制每月充值额（日元），都是免费的，直接跳过。
  7. BR.GIsInternetNotReachable：手机没有网络时客户端不肯启动（「連線終止，網路狀態不佳」）。服务器就在本机，改成总当有网。
  8. WebApiRequest.OnTick：连不上 Web API 就马上重试，10 次（不到一秒）用完报「獲取伺服器列表失敗」。本机服务器比客户端起得慢时正好撞上，
     改成 4096 次，大约等一两分钟。
  只改 arm64-v8a；armeabi-v7a 的包没有改（32 位手机上现金标价的商品照旧点不了）。

- lib/arm64-v8a/libunity.so 21 处立即数（修「连续玩一两个小时后加载时崩溃」）：引擎的分配器用一张 5 格的表登记自己分配的地址，每格管高 32 位相同的
  4GB；地址散到第 6 个 4GB 就报 Using memoryadresses from more that 16GB of memory，再用下标 -1 读表，崩在 UnityPreload 线程。
  每格的两级索引从各 7 位扩到各 10 位，一格管 256GB（高 26 位相同）。登记、查询、注销三个函数一起改，计数从 +0x400 挪到 +0x2000。表仍是 5 格，地址散到第 6 个 256GB 才会再崩。

- 游戏内的管理页入口（apk_inject/ 下手写的 smali）：画面上一个可拖动的小圆点，点一下弹出小窗（WebView）打开管理页
  http://<host>:<admin-port>/（server/admin.py；管理页要认这个地址，所以 config/server.json 的 game_host 要和 --host 一样）。
  放进新的 classesN.dex，在清单里登记成 ContentProvider（应用启动时系统先建它，它再挂 Activity 生命周期回调），游戏自己的代码不动。
  --admin-port 0 不加。管理页只听 127.0.0.1：服务器装在应用里（--embed）时手机和模拟器都能用，服务器在电脑上时只有模拟器能用。

包名不变，--embed 的包里已经有 OBB 的内容；--host 的包，OBB 仍放在 Android/obb/com.userjoy.brcmjp/。签名换成调试密钥，装之前要先卸载原版。

用法：
  python patch_apk.py <原版 APK> -o <输出 APK> --embed <下载缓存目录> --obb <OBB>    服务器装在应用里
  python patch_apk.py <原版 APK> -o <输出 APK> --host 10.0.2.2           服务器在电脑上（开发用）

需要 Java 17+（--java，或 PATH 里的 java）。apktool 和 uber-apk-signer 不在时会下载到 --tools-dir，
版本固定、校验 sha256。
"""
import argparse
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.request
import zlib

import UnityPy

import embed
import make_update
from design import first_atlas_tc, font_tc

TOOLS = {
    "apktool": ("https://github.com/iBotPeaches/Apktool/releases/download/v3.0.3/apktool_3.0.3.jar",
                "apktool_3.0.3.jar",
                "dbf930b076c6b9be08d57c449cacefc3bdd6b71ebd59b3066fc0e1f5b14f9423"),
    "signer": ("https://github.com/patrickfav/uber-apk-signer/releases/download/v1.3.0/uber-apk-signer-1.3.0.jar",
               "uber-apk-signer-1.3.0.jar",
               "e1299fd6fcf4da527dd53735b56127e8ea922a321128123b9c32d619bba1d835"),
}
DATA_DIR = os.path.join("assets", "bin", "Data")
ALIAS = "release"                      # 自己的签名密钥在密钥库里的名字
SHARED = "sharedassets0.assets"
SPLIT_SIZE = 1 << 20
NSC = os.path.join("res", "xml", "dmm_olgid_network_security_config.xml")
LANGS = {"zh": 2, "jp": 3}
JAPAN = 3                                  # E_Edition.JAPAN
SDK_NONE = 0x40000000
SDK_UJMARS = 0x10
IL2CPP = os.path.join("lib", "arm64-v8a", "libil2cpp.so")
UNITY = os.path.join("lib", "arm64-v8a", "libunity.so")
INJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "apk_inject")
PROVIDER = '<provider android:authorities="com.userjoy.brcmjp.orpheus.admindot" android:exported="false" android:name="orpheus.AdminDot"/>'
# (说明, 文件偏移（和虚拟地址相同）, 原来的 4 字节, 改成的 4 字节)：b.ne 0x12c3d14 → b 0x12c3d14；cbnz w20 → b；bl String.Concat → nop
IL2CPP_PATCHES = (
    ("UIMallItem.OnBuyClick：现金商品直接付款，跳过年龄确认", 0x12C3A94, bytes.fromhex("01140054"), bytes.fromhex("a0000014")),
    ("PlayerMall.RequestBuy：现金商品不再要求开启 Bili / Mars SDK 才发购买请求", 0x15163A8, bytes.fromhex("f4000035"), bytes.fromhex("07000014")),
    ("UIMallItem.OnBuyClick：现金商品点价格按钮也先弹确认窗口（和点图标一样）", 0x12C3D18, bytes.fromhex("5efbff97"), bytes.fromhex("0dfeff97")),
    ("UIMallItem.SetPrice：现金价格只显示货币符号文本", 0x12C2644, bytes.fromhex("31fd2594"), bytes.fromhex("1f2003d5")),
    ("DistrictObjInfo.OnClick：没有事件的地点点了不处理", 0x1758EE0, bytes.fromhex("a8040034"), bytes.fromhex("48000034")),   # cbz w8, 0x1758ee8：没锁住
    ("DistrictObjInfo.OnClick：没有事件的地点点了不处理", 0x1758EE4, bytes.fromhex("e8190190"), bytes.fromhex("ff000014")),   # b 0x17592e0：锁住就返回
    ("DistrictObjInfo.OnClick：没有事件的地点点了不处理", 0x1758EE8, bytes.fromhex("08e142f9"), bytes.fromhex("681240f9")),   # ldr x8, [x19, #0x20]：_eventList
    ("DistrictObjInfo.OnClick：没有事件的地点点了不处理", 0x1758EEC, bytes.fromhex("000140f9"), bytes.fromhex("a81f00b4")),   # cbz x8, 0x17592e0
    ("DistrictObjInfo.OnClick：没有事件的地点点了不处理", 0x1758EF0, bytes.fromhex("089c4439"), bytes.fromhex("081940b9")),   # ldr w8, [x8, #0x18]：个数
    ("DistrictObjInfo.OnClick：没有事件的地点点了不处理", 0x1758EF4, bytes.fromhex("88000836"), bytes.fromhex("681f0034")),   # cbz w8, 0x17592e0
    ("DistrictObjInfo.OnClick：没有事件的地点点了不处理", 0x1758EF8, bytes.fromhex("08d840b9"), bytes.fromhex("1f000014")),   # b 0x1758f74：照原来的走
    ("PanelAgeWarning.CheckAge：不问年龄、不限每月充值额", 0x10C6B44, bytes.fromhex("41130054"), bytes.fromhex("9a000014")),   # b.ne → b：照日服以外的版本走
    ("UIRoleMenu.RefreshMenu：角色一览显示「顯示全角色」开关", 0x12CDF84, bytes.fromhex("e2031f2a"), bytes.fromhex("e2030032")),   # mov w2, #1：显示开关
    ("BR.GIsInternetNotReachable：没有网络也照样启动", 0x182CAF8, bytes.fromhex("f44fbea9"), bytes.fromhex("e0031f2a")),   # mov w0, wzr
    ("BR.GIsInternetNotReachable：没有网络也照样启动", 0x182CAFC, bytes.fromhex("fd7b01a9"), bytes.fromhex("c0035fd6")),   # ret
    ("WebApiRequest.OnTick：服务器还没起来时多重试一会儿", 0x11F7CE0, bytes.fromhex("1f250071"), bytes.fromhex("1ffd3f71")),   # cmp w8, #0xfff
)
# 登录走自己的服务器，这两个平台 SDK 用不到：(说明, 文件偏移, 原来的字节码, 改成的)
CLASSES2 = "classes2.dex"
DEX_PATCHES = (
    ("MarsMain.SetOperation：不启动 Facebook SDK（启动就联网上报安装和广告编号）", 0x473EA4,
     bytes.fromhex("710003bb00000c026e1000bb0200710003bb00000c021a005d976e2002bb0200"), bytes(32)),
    ("UJDMMPlugin.IntiDMM：直接返回，不初始化 DMM SDK（它会查手机上的应用，有的系统因此弹「获取应用列表」）", 0x4B34A6, bytes.fromhex("38000300"), bytes(4)),
)
# 分配器的地址表：(函数, 文件偏移, 原来的 4 字节, 改成的 4 字节)
UNITY_PATCHES = (
    ("查询", 0xA0E834, bytes.fromhex("28fc60d3"), bytes.fromhex("28fc66d3")),   # lsr x8, x1, #0x26
    ("查询", 0xA0E89C, bytes.fromhex("297c59d3"), bytes.fromhex("29945cd3")),   # ubfx x9, x1, #0x1c, #0xa
    ("查询", 0xA0E8A8, bytes.fromhex("296052d3"), bytes.fromhex("296c52d3")),   # ubfx x9, x1, #0x12, #0xa
    ("登记", 0xA0E918, bytes.fromhex("89fe60d3"), bytes.fromhex("89fe66d3")),   # lsr x9, x20, #0x26
    ("登记", 0xA0E9E0, bytes.fromhex("20108052"), bytes.fromhex("20808052")),   # mov w0, #0x401
    ("登记", 0xA0EA00, bytes.fromhex("1f0102f9"), bytes.fromhex("1f0110f9")),   # str xzr, [x8, #0x2000]
    ("登记", 0xA0EA08, bytes.fromhex("957e59d3"), bytes.fromhex("95965cd3")),   # ubfx x21, x20, #0x1c, #0xa
    ("登记", 0xA0EA10, bytes.fromhex("966252d3"), bytes.fromhex("966e52d3")),   # ubfx x22, x20, #0x12, #0xa
    ("登记", 0xA0EA18, bytes.fromhex("20108052"), bytes.fromhex("20808052")),   # mov w0, #0x401
    ("登记", 0xA0EA40, bytes.fromhex("1f0102f9"), bytes.fromhex("1f0110f9")),   # str xzr, [x8, #0x2000]
    ("登记", 0xA0EB08, bytes.fromhex("2a0144b9"), bytes.fromhex("2a0160b9")),   # ldr w10, [x9, #0x2000]
    ("登记", 0xA0EB10, bytes.fromhex("2a0104b9"), bytes.fromhex("2a0120b9")),   # str w10, [x9, #0x2000]
    ("登记", 0xA0EB14, bytes.fromhex("090144b9"), bytes.fromhex("090160b9")),   # ldr w9, [x8, #0x2000]
    ("登记", 0xA0EB24, bytes.fromhex("090104b9"), bytes.fromhex("090120b9")),   # str w9, [x8, #0x2000]
    ("注销", 0xA0EB70, bytes.fromhex("89fe60d3"), bytes.fromhex("89fe66d3")),   # lsr x9, x20, #0x26
    ("注销", 0xA0EC34, bytes.fromhex("967e59d3"), bytes.fromhex("96965cd3")),   # ubfx x22, x20, #0x1c, #0xa
    ("注销", 0xA0EC38, bytes.fromhex("976252d3"), bytes.fromhex("976e52d3")),   # ubfx x23, x20, #0x12, #0xa
    ("注销", 0xA0ECFC, bytes.fromhex("2a0144b9"), bytes.fromhex("2a0160b9")),   # ldr w10, [x9, #0x2000]
    ("注销", 0xA0ED04, bytes.fromhex("2a0104b9"), bytes.fromhex("2a0120b9")),   # str w10, [x9, #0x2000]
    ("注销", 0xA0ED34, bytes.fromhex("090144b9"), bytes.fromhex("090160b9")),   # ldr w9, [x8, #0x2000]
    ("注销", 0xA0ED3C, bytes.fromhex("090104b9"), bytes.fromhex("090120b9")),   # str w9, [x8, #0x2000]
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


def run(cmd, secret=None):
    print("$", " ".join("***" if c == secret else c for c in cmd))
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise SystemExit("命令失败（%d）：\n%s\n%s" % (r.returncode, r.stdout[-3000:], r.stderr[-3000:]))
    return r.stdout


def password_file(keystore):
    return os.path.splitext(keystore)[0] + ".txt"


def signing(keystore):
    """签名用的参数和密码。不给密钥库就用 uber-apk-signer 自带的公开密钥，只适合自己测试。"""
    if not keystore:
        return ["--allowResign"], None
    with open(password_file(keystore), encoding="utf-8-sig") as f:
        password = f.read().strip()
    return ["--allowResign", "--ks", keystore, "--ksAlias", ALIAS, "--ksPass", password, "--ksKeyPass", password], password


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


def blank_login(raw):
    """ConfigLogin 开头两个字符串是登录画面默认填的用户名和密码（原版留下的开发账号），清空。"""
    off = end = body_offset(raw)
    for _ in range(2):
        n = struct.unpack_from("<i", raw, end)[0]
        if not 0 <= n < 64:
            raise SystemExit("ConfigLogin 的格式和预期不符")
        end += 4 + n + (-n % 4)
    return raw[:off] + bytes(8) + raw[end:]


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
        if name not in ("sdk", "webapis", "patch", "version", "login"):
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
        elif name == "login":
            raw = blank_login(raw)
            print("ConfigLogin：清空默认的用户名和密码")
        else:
            old = only_url(raw, off, "ConfigPatch")
            raw = replace_string(raw, old, patch_url)
            print("ConfigPatch（缓存授权域名）：%s → %s" % (old, patch_url))
        obj.set_raw_data(raw)
        found[name] = True
    missing = {"sdk", "webapis", "patch", "version", "login"} - set(found)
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


def patch_bytes(work, lib, patches):
    path, name = os.path.join(work, lib), os.path.basename(lib)
    with open(path, "rb") as f:
        so = bytearray(f.read())
    for what, off, old, new in patches:
        if so[off:off + len(new)] == new:
            print("%s 0x%x：%s（已经改过）" % (name, off, what))
            continue
        if so[off:off + len(old)] != old:
            raise SystemExit("%s 0x%x 处是 %s，不是预期的 %s：版本不对，不改" % (name, off, so[off:off + len(old)].hex(), old.hex()))
        so[off:off + len(old)] = new
        print("%s 0x%x：%s" % (name, off, what))
    if name.endswith(".dex"):                                    # 文件头里的校验：SHA-1 管它后面的内容，Adler-32 再管 SHA-1 和内容
        so[12:32] = hashlib.sha1(so[32:]).digest()
        so[8:12] = struct.pack("<I", zlib.adler32(so[12:]))
    with open(path, "wb") as f:
        f.write(so)


def next_dex(work):
    """下一个空着的 classesN.dex 的编号（已有的 dex 和 smali 目录都算）。"""
    names = os.listdir(work)
    taken = [int(n[len("classes"):-len(".dex")] or 1) for n in names if n.startswith("classes") and n.endswith(".dex")]
    taken += [int(n[len("smali_classes"):]) for n in names if n.startswith("smali_classes")] + [1] * ("smali" in names)
    return max(taken, default=1) + 1


def drop_trackers(work):
    """去掉 Facebook 和广告 SDK 的自启动入口：它们一开游戏就联网上报，单机版用不到。"""
    manifest = os.path.join(work, "AndroidManifest.xml")
    with open(manifest, encoding="utf-8") as f:
        text = f.read()
    for name in ("com.facebook.internal.FacebookInitProvider", "com.google.android.gms.ads.MobileAdsInitProvider"):
        text, n = re.subn(r'\s*<provider [^>]*android:name="%s"[^>]*/>' % re.escape(name), "", text)
        if n != 1:
            raise SystemExit("AndroidManifest.xml 里没有 %s" % name)
    with open(manifest, "w", encoding="utf-8") as f:
        f.write(text)


def add_components(work, xml):
    """往清单的 <application> 末尾加组件。"""
    manifest = os.path.join(work, "AndroidManifest.xml")
    with open(manifest, encoding="utf-8") as f:
        text = f.read()
    if text.count("</application>") != 1:
        raise SystemExit("AndroidManifest.xml 的格式和预期不符")
    if xml in text:
        raise SystemExit("清单里已经有我们加的组件：这个 APK 改过了，请用原版")
    with open(manifest, "w", encoding="utf-8") as f:
        f.write(text.replace("</application>", "    " + xml + "\n    </application>"))


def inject_admin_dot(work, url):
    """apk_inject/ 的 smali 放进下一个 smali_classesN（URL 填进去），清单里登记 provider。"""
    add_components(work, PROVIDER)
    target = os.path.join(work, "smali_classes%d" % next_dex(work))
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
    print("管理页小圆点：%s → %s，打开 %s" % (INJECT, os.path.basename(target), url))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("apk", help="原版 APK（com.userjoy.brcmjp-1.1.52.360.apk）")
    ap.add_argument("-o", "--out", required=True, help="输出 APK")
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument("--host", help="服务器在电脑上：从手机 / 模拟器看到的电脑地址，如 MuMu 里是 10.0.2.2")
    where.add_argument("--embed", metavar="CACHE", help="把服务器装进 APK（见 embed.py），连应用自己；值是客户端下载缓存的目录")
    ap.add_argument("--update", metavar="JSON", help="--embed 时可选：自动更新的配置（make_update.py key 生成的 update.json）；不给就不查更新")
    ap.add_argument("--obb", help="--embed 要的：OBB 的内容并进 APK，装一个文件就能玩")
    ap.add_argument("--lang", choices=sorted(LANGS), default="jp", help="界面语言：jp 日文（默认）、zh 繁中")
    ap.add_argument("--web-port", type=int, default=8081, help="游戏 Web API 端口（默认 8081）")
    ap.add_argument("--patch-port", type=int, default=8082, help="补丁服端口（默认 8082）")
    ap.add_argument("--admin-port", type=int, default=22711,
                    help="管理页端口（默认 22711，和 config/server.json 的 admin_port 一致）；0 = 不加游戏内的小圆点")
    ap.add_argument("--java", default=shutil.which("java") or "java", help="java 可执行文件")
    ap.add_argument("--tools-dir", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".tools"),
                    help="apktool / uber-apk-signer 存放目录")
    ap.add_argument("--keystore", help="自己的签名密钥库（密钥名 %s），同名的 .txt 里放密码；不给就用公开的测试密钥" % ALIAS)
    ap.add_argument("--keep-work", action="store_true", help="保留解包目录（调试用）")
    a = ap.parse_args()
    if a.embed and not a.obb:
        ap.error("--embed 还要 --obb")
    sign, secret = signing(a.keystore)            # 先读好：打包要几分钟，别到最后才发现缺文件
    a.java = shutil.which(a.java) or a.java
    if os.path.exists(a.java):
        a.java = os.path.abspath(a.java)       # Windows 的 CreateProcess 不认带 / 的相对路径

    apktool = fetch_tool("apktool", a.tools_dir)
    signer = fetch_tool("signer", a.tools_dir)
    a.host = a.host or "127.0.0.1"
    web_url = "http://%s:%d/" % (a.host, a.web_port)
    patch_url = "http://%s:%d/" % (a.host, a.patch_port)

    tmp = tempfile.mkdtemp(prefix="jpapk_")
    work = os.path.join(tmp, "work")
    if a.embed:
        cache = os.path.abspath(a.embed)
        record = a.update and os.path.join(os.path.dirname(os.path.abspath(a.update)), "versions.json")       # make_update.py 记的发布过的版本号
        ledger = make_update.load(record) if record else {}
        versions, registry = make_update.holder(cache, ledger)
    try:
        run([a.java, "-jar", apktool, "d", "-s", "-f", "-o", work, a.apk])
        patch_nsc(work)
        drop_trackers(work)
        patch_shared(os.path.join(work, DATA_DIR), web_url, patch_url, a.lang)
        patch_bytes(work, IL2CPP, IL2CPP_PATCHES)
        patch_bytes(work, UNITY, UNITY_PATCHES)
        patch_bytes(work, CLASSES2, DEX_PATCHES)
        if a.admin_port:
            inject_admin_dot(work, "http://%s:%d/" % (a.host, a.admin_port))
        if a.embed:
            add_components(work, embed.embed(work, a.lang, a.java, a.tools_dir, tmp, run, next_dex(work), embed.fingerprint(cache, registry), a.update))
        unsigned = os.path.join(tmp, "unsigned.apk")
        run([a.java, "-jar", apktool, "b", "-o", unsigned, work])
        if a.embed:
            changed = first_atlas_tc.build(os.path.join(work, DATA_DIR), a.obb) if a.lang == "zh" else {}
            embed.add_files(unsigned, cache, a.obb, changed, versions, registry)
        signed_dir = os.path.join(tmp, "signed")
        run([a.java, "-jar", signer, "-a", unsigned, "-o", signed_dir, *sign], secret)
        outs = [f for f in os.listdir(signed_dir) if f.endswith(".apk")]
        if len(outs) != 1:
            raise SystemExit("签名输出异常：%s" % outs)
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        if a.embed and record:
            make_update.save(record, ledger)
        shutil.move(os.path.join(signed_dir, outs[0]), a.out)
        print("完成：%s" % a.out)
    finally:
        if a.keep_work:
            print("解包目录保留在 %s" % tmp)
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
