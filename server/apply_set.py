"""
用同一版本的一套 design 包替换 webroot/design/，保证设计表整批自洽。

混用不同日期的 design 包会导致"某个表加载失败 -> DesignManager 整表回滚并抛异常"，
表现就是 DesignTextForm not found / Invalid text ID(-1)。
"""
import json
import os
import collections
import shutil
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEBROOT = os.path.join(ROOT, "webroot")
SRC = r"C:\Users\user\Desktop\Akatuki解包\11.18文件"

mapping = json.load(open(os.path.join(ROOT, "holder_mapping.json"), encoding="utf-8"))["asset_to_bundle"]
exp = collections.defaultdict(set)
for a, b in mapping.items():
    if a.startswith("design/"):
        exp[b].add(os.path.splitext(os.path.basename(a))[0].lower())

print(f"[1/4] 从 {SRC} 铺 design 包 ...")
n = 0
for f in sorted(os.listdir(SRC)):
    if not f.lower().startswith("design_") or not f.lower().endswith(".unity3d"):
        continue
    dst = os.path.join(WEBROOT, "design", f)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(os.path.join(SRC, f), dst)
    n += 1
print(f"      铺了 {n} 个")

print("[2/4] 校验 ...")


def keys(p):
    try:
        env = UnityPy.load(p)
        return {k.lower() for k in env.container.keys()}
    except Exception:
        return set()


bad = []
for bundle, want in sorted(exp.items()):
    p = os.path.join(WEBROOT, bundle.replace("/", os.sep))
    ks = keys(p) if os.path.isfile(p) else set()
    miss = want - ks
    if miss:
        bad.append((bundle, miss))

print(f"      不匹配 {len(bad)} 个:")
for b, miss in bad:
    print(f"        {b:<44} 缺 {sorted(miss)}")

print("[3/4] 为缺失的表找替代文件 ...")
if bad:
    # 收集候选
    cands = []
    for r, _, fs in os.walk(os.path.join(ROOT, "candidates")):
        for f in fs:
            cands.append(os.path.join(r, f))
    for r in (r"C:\Users\user\Desktop", r"C:\Users\user\Downloads"):
        for dirpath, _, fs in os.walk(r):
            for f in fs:
                if f.lower().endswith(".unity3d"):
                    cands.append(os.path.join(dirpath, f))

    for bundle, miss in bad:
        need = set(miss)
        best, bestn = None, 0
        for p in cands:
            ks = keys(p)
            if not ks:
                continue
            hit = len(need & ks)
            if hit > bestn:
                best, bestn = p, hit
        if best and bestn == len(need):
            dst = os.path.join(WEBROOT, bundle.replace("/", os.sep))
            shutil.copyfile(best, dst)
            print(f"        {bundle} <- {best}")
        else:
            print(f"        {bundle} 找不到同时含 {sorted(need)} 的文件（最佳 {bestn}/{len(need)}）")

print("[4/4] 复查 ...")
still = []
for bundle, want in sorted(exp.items()):
    p = os.path.join(WEBROOT, bundle.replace("/", os.sep))
    ks = keys(p) if os.path.isfile(p) else set()
    if want - ks:
        still.append((bundle, sorted(want - ks)))
print("      仍不匹配:", still if still else "无 ✅")
