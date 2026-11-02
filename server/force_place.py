"""
定点把某个包放到指定路径：找出包含指定资源（可带类型）的最佳 CAB，封装后写入。

用于 repair_by_type 处理不了的个别情况，比如缓存里一整张图集
（loading00~loading05 在一个 CAB 里）而 holder 要求它分散在 18 和 19 两个包——
同一个 CAB 放到两个路径即可（多出来的资源不影响）。

用法：
    python force_place.py <包相对路径> <资源名> [资源名...]
例：
    python force_place.py ngui/atlases/nguiatlases_atlases_single_atlases_19.unity3d loading03 loading04 loading05
"""
import json
import os
import sys

import wrap_unityweb as W

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEBROOT = os.path.join(ROOT, "webroot")
CACHE = os.path.join(ROOT, "cache4g", "WebPlayer", "Cache", "UserJoy_Akatsuki")
PLAYER_VERSION = b"4.7.0f1"
VER_OFF = 0x14

if len(sys.argv) < 3:
    print(__doc__)
    sys.exit(2)

bundle_rel = sys.argv[1]
names = {n.lower() for n in sys.argv[2:]}

data = json.load(open(os.path.join(ROOT, "scan_cache4g.json"), encoding="utf-8"))
best, best_hit = None, 0
for cab_path, objs in data.items():
    have = {n for n, _t in objs}
    hit = len(names & have)
    if hit > best_hit:
        best, best_hit = cab_path, hit

if best is None:
    print(f"没有 CAB 包含 {sorted(names)}")
    sys.exit(1)

print(f"选中 {best}（命中 {best_hit}/{len(names)}）")
raw = bytearray(open(best, "rb").read())
if raw[VER_OFF:VER_OFF + 7] != PLAYER_VERSION:
    raw[VER_OFF:VER_OFF + 7] = PLAYER_VERSION
    raw[VER_OFF + 7] = 0
blob = W.wrap(bytes(raw), os.path.basename(best))

dst = os.path.join(WEBROOT, bundle_rel.replace("/", os.sep))
os.makedirs(os.path.dirname(dst), exist_ok=True)
with open(dst, "wb") as fh:
    fh.write(blob)
print(f"已写入 {dst}")
