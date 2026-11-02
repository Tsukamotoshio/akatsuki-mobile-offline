"""
把资源包头里的 Unity 版本串改写成播放器的版本。

Unity 规则：资源包必须由 **不高于** 播放器的 Unity 版本编译，否则拒绝加载。
缓存里有一批包是 4.7.1f1 编译的，而我们的播放器是 4.7.0f1 —— 会被直接拒掉。

版本串位于包头偏移 0x14，NUL 结尾，长度不变（都是 7 字符），所以可以原地改写。

用法：
    python fix_bundle_version.py           # 改写
    python fix_bundle_version.py --dry     # 只看会改哪些
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEBROOT = os.path.join(ROOT, "webroot")
PLAYER_VERSION = b"4.7.0f1"
OFF = 0x14
LEN = 7

dry = "--dry" in sys.argv
changed = 0
seen = {}
for r, _, fs in os.walk(WEBROOT):
    for f in fs:
        p = os.path.join(r, f)
        with open(p, "r+b") as fh:
            head = fh.read(32)
            ver = head[OFF:OFF + LEN]
            try:
                txt = ver.decode("ascii")
            except UnicodeDecodeError:
                seen["<非版本串>"] = seen.get("<非版本串>", 0) + 1
                continue
            seen[txt] = seen.get(txt, 0) + 1
            if ver == PLAYER_VERSION or not (txt[0].isdigit()):
                continue
            # 只处理 "x.y.zfN" 形式
            if len(txt) != LEN or "f" not in txt or "." not in txt:
                continue
            if dry:
                changed += 1
                continue
            fh.seek(OFF)
            fh.write(PLAYER_VERSION)
            fh.write(b"\x00")
            changed += 1

print("改写前版本分布:", seen)
print(f"{'将改写' if dry else '已改写'} {changed} 个资源包 -> {PLAYER_VERSION.decode()}")
