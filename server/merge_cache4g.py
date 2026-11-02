"""
把 cache4g（别的玩家机器上的 4G 缓存）按 holder 权威映射铺进 webroot。

思路和 reconcile.py 一样，但换了数据源、加了倒排索引（7357×2681 两两比太慢）：

    holder 说：资源 X 在包 P 里  ->  包 P 应该包含 {X 的文件名}
    cache4g 每个 CAB 能列出自己包含的资源名
    给每个包路径挑重合度最高的那个 CAB

和 reconcile 的区别：
  * 候选只有 cache4g（旧批次内容已经在 webroot 里了，上面单独算）
  * 封装时用**缓存里真实的 CAB 名**，不是 MD5 生成的
  * 封装前把裸文件偏移 0x14 的 Unity 版本串改成播放器的 4.7.0f1
    （这批是 4.7.1f1 编译的，Unity 拒绝加载比自己新的包）

用法：
    python merge_cache4g.py --dry          # 只看会动哪些
    python merge_cache4g.py --add-only     # 只补 webroot 里没有的（安全）
    python merge_cache4g.py                # 连内容对不上的一起换
"""
import collections
import json
import os
import sys

import wrap_unityweb as W

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEBROOT = os.path.join(ROOT, "webroot")
HOLDER = os.path.join(ROOT, "holder_mapping.json")
INDEX = os.path.join(ROOT, "cache4g_index.json")
CACHE = os.path.join(ROOT, "cache4g", "WebPlayer", "Cache", "UserJoy_Akatsuki")

DRY = "--dry" in sys.argv
ADD_ONLY = "--add-only" in sys.argv
PLAYER_VERSION = b"4.7.0f1"
VER_OFF = 0x14          # 裸序列化文件里 Unity 版本串的位置


def base_noext(s):
    return os.path.splitext(os.path.basename(s))[0].lower()


# ---------------------------------------------------------------- holder 期望
print("[1/5] 读 holder 映射 ...")
mapping = json.load(open(HOLDER, encoding="utf-8"))["asset_to_bundle"]
expect = collections.defaultdict(set)
for asset, bundle in mapping.items():
    expect[bundle].add(base_noext(asset))
print(f"      包路径 {len(expect)} 个")

# ------------------------------------------------------------- cache4g 索引
print("[2/5] 读 cache4g 索引 ...")
idx = json.load(open(INDEX, encoding="utf-8"))
cabs = {}
inv = collections.defaultdict(set)          # 资源名 -> {folder}
for folder, info in idx.items():
    if info["error"] or not info["keys"]:
        continue
    cabs[folder] = info
    for k in info["keys"]:
        inv[k.lower()].add(folder)
print(f"      可解析 {len(cabs)} 个包，资源名 {len(inv)} 种")

# --------------------------------------------------- webroot 现状（作为对照）
print("[3/5] 扫 webroot 现状 ...")
cur = {}
cur_inv = collections.defaultdict(set)
import UnityPy
for r, _, fs in os.walk(WEBROOT):
    for f in fs:
        p = os.path.join(r, f)
        rel = os.path.relpath(p, WEBROOT).replace("\\", "/")
        try:
            keys = {k.lower() for k in UnityPy.load(p).container.keys()}
        except Exception:
            keys = set()
        cur[rel] = keys
        for k in keys:
            cur_inv[k].add(rel)
print(f"      webroot 现有 {len(cur)} 个包")

# --------------------------------------------------------------- 逐个包匹配
print("[4/5] 匹配 ...")
plan_add, plan_fix, skipped = [], [], 0
for bundle, want in sorted(expect.items()):
    if not want:
        continue
    votes = collections.Counter()
    for a in want:
        for folder in inv.get(a, ()):
            votes[folder] += 1
    best_folder, best_hit = (votes.most_common(1)[0] if votes else (None, 0))
    new_score = best_hit / len(want)

    rel = bundle.replace("/", "/")
    exists = rel in cur
    if exists:
        cur_score = len(want & cur[rel]) / len(want)
    else:
        cur_score = 0.0

    if not exists:
        if best_folder and new_score >= 0.5:
            plan_add.append((bundle, best_folder, new_score))
        else:
            skipped += 1
    else:
        # 已有文件：只有新内容明显更对得上、且不是 design 表（表要整套一致），才换
        if (not ADD_ONLY and best_folder and new_score >= 0.5
                and new_score > cur_score + 0.15
                and not bundle.startswith("design/")):
            plan_fix.append((bundle, best_folder, new_score, cur_score))

print(f"      新增 {len(plan_add)} 个，替换 {len(plan_fix)} 个，"
      f"无合适来源 {skipped} 个")

if plan_fix:
    print("      替换明细（前 20）:")
    for b, fo, ns, cs in sorted(plan_fix, key=lambda x: x[3])[:20]:
        print(f"        {b:<56} {cs:.0%} -> {ns:.0%}")

if DRY:
    print("\n--dry：没动任何文件")
    raise SystemExit(0)

# ------------------------------------------------------------------- 写入
def write_one(bundle, folder):
    """把一个 CAB 封装置入 webroot 对应路径。返回 None 或错误字符串。"""
    info = cabs[folder]
    src = os.path.join(CACHE, folder, info["cab"])
    try:
        raw = bytearray(open(src, "rb").read())
        if raw[VER_OFF:VER_OFF + 7] != PLAYER_VERSION:
            raw[VER_OFF:VER_OFF + 7] = PLAYER_VERSION     # 4.7.1f1 -> 4.7.0f1
            raw[VER_OFF + 7] = 0
        blob = W.wrap(bytes(raw), info["cab"])            # 用缓存里真实的 CAB 名
        dst = os.path.join(WEBROOT, bundle.replace("/", os.sep))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "wb") as fh:
            fh.write(blob)
        return None
    except Exception as e:
        return f"{type(e).__name__}: {e}"


print("[5/5] 封装并写入 ...")
done = 0
errors = []
jobs = [(b, f) for b, f, _ in plan_add] + [(b, f) for b, f, _, _ in plan_fix]
for i, (bundle, folder) in enumerate(jobs):
    err = write_one(bundle, folder)
    if err:
        errors.append((bundle, folder, err))
        continue
    done += 1
    if (i + 1) % 200 == 0:
        print(f"        {i+1}/{len(jobs)}  成功 {done} 失败 {len(errors)}", flush=True)

print(f"\n完成：写入 {done} 个包，失败 {len(errors)} 个")
for b, f, e in errors[:15]:
    print(f"  [×] {b}  <- {f}  {e}")
