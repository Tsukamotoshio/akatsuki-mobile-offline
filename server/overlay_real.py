"""
把用户手上真实的 .unity3d 原始包（容器格式正确、平台匹配）覆盖进 webroot。

映射关系以真实的 assetbundleHolder 为准：
    _mappingPathSerializeDic : 资源路径 -> 包路径（就是客户端请求的 URL 后缀）

同名包在多个日期文件夹里有多份，取"最新修改"的那份。
"""
import json
import os
import shutil
import collections
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEBROOT = os.path.join(ROOT, "webroot")
HOLDER = os.path.join(WEBROOT, "holder", "assetbundleHolder.unity3d")
SEARCH_ROOTS = [r"C:\Users\user\Desktop\Akatuki解包", r"C:\Users\user\Desktop\素材",
                r"C:\Users\user\Downloads"]

print("[1/3] 读取真实 holder 的映射表 ...")
env = UnityPy.load(HOLDER)
holder = [o.read_typetree() for o in env.objects if o.type.name == "MonoBehaviour"][0]
asset_paths = holder["_mappingPathSerializeDic"]["_keys"]
asset_bundles = holder["_mappingPathSerializeDic"]["_values"]
print(f"      资源条目 {len(asset_paths)}，涉及包 {len(set(asset_bundles))}")

# 包文件名(basename) -> 完整包路径
base2path = {}
for b in set(asset_bundles):
    base2path.setdefault(os.path.basename(b).lower(), b)
json.dump({"asset_to_bundle": dict(zip(asset_paths, asset_bundles))},
          open(os.path.join(ROOT, "holder_mapping.json"), "w", encoding="utf-8"),
          ensure_ascii=False)

print("[2/3] 扫描真实包文件 ...")
found = {}          # basename(lower) -> (mtime, fullpath)
for r in SEARCH_ROOTS:
    if not os.path.isdir(r):
        continue
    for dirpath, _, files in os.walk(r):
        for f in files:
            if not f.lower().endswith(".unity3d"):
                continue
            p = os.path.join(dirpath, f)
            key = f.lower().replace(" (1)", "").replace(" (2)", "").replace(" (3)", "")
            key = key.replace("(1).unity3d", ".unity3d")
            k = os.path.basename(key).lower()
            m = os.path.getmtime(p)
            if k not in found or m > found[k][0]:
                found[k] = (m, p)
print(f"      找到 {len(found)} 个唯一名字的真实包")

print("[3/3] 覆盖进 webroot ...")
copied = skipped = 0
for cab_base, (mtime, src) in sorted(found.items()):
    if cab_base == "assetbundleholder.unity3d":
        continue
    bundle = base2path.get(cab_base)
    if not bundle:
        print(f"      ? holder 里没有这个包名: {cab_base}")
        skipped += 1
        continue
    dst = os.path.join(WEBROOT, bundle.replace("/", os.sep))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)
    copied += 1
    print(f"      √ {cab_base:<52} -> {bundle}")

print(f"\n覆盖 {copied} 个，跳过 {skipped} 个")
