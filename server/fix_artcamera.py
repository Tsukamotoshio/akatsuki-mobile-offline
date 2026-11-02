"""修 art/camera 错位包：webroot 里的 artcamera_sc016 装的是 oc003_00（错），
正确版（含 sc016_00）在完整集 AssetBundles.zip 里。

背景（2026-10-09 深夜实机）：
    S 技演出时要加载 art/camera/sc016_00/sc016_00.controller（sc016 = S 技
    脚本前缀）。webroot 的 artcamera_sc016.unity3d 里却是 oc003_00 →
    客户端 AssetException 无限重试 → 客户端卡死（用户实测：放 S 技卡住）。
    zip 版本 13751 字节，容器里是 bat_scraft1/bat_scraft2/sc016_00（正确）。

顺手审计：webroot 里所有 artcamera_<xxx>.unity3d 的容器名里有没有和文件
    名对得上的键（xxx_00 之类），不匹配的列出来。

用法:
    uv run --with UnityPy python servers/fix_artcamera.py --audit   # 只审计
    uv run --with UnityPy python servers/fix_artcamera.py           # 修 sc016
"""
import io
import os
import shutil
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAM = os.path.join(ROOT, "webroot", "art", "camera")
Bak = os.path.join(ROOT, "_incoming")
OUTER = r"F:\\downloads\\data\\Data\\Files\\01a11f53-c546-73df-833c-fcefb7bfafe5.zip"


def container_keys(blob):
    env = UnityPy.load(blob)
    return list(env.container.keys())


def audit():
    bad = []
    for f in sorted(os.listdir(CAM)):
        if not f.endswith(".unity3d"):
            continue
        stem = f[len("artcamera_"):-len(".unity3d")]        # e.g. sc016 / oc001 / batca
        keys = container_keys(os.path.join(CAM, f))
        # 期望里有一个键以 "<stem>_" 开头（batca/bsc/cam01/camp 这类除外）
        if stem[:2] in ("sc", "oc"):
            want = stem + "_"
            if not any(k.startswith(want) for k in keys):
                bad.append((f, keys))
    print("== 审计：容器名与文件名不匹配的 artcamera 包 ==")
    for f, keys in bad:
        print("  !", f, "->", keys)
    if not bad:
        print("  （本次范围内全部匹配）")
    return bad


def fix_sc016():
    z = zipfile.ZipFile(OUTER)
    inner = zipfile.ZipFile(io.BytesIO(z.read("AssetBundles.zip")))
    data = inner.read("art/camera/artcamera_sc016.unity3d")
    keys = container_keys(data)
    print("zip 版本容器:", keys)
    assert any(k.startswith("sc016_") for k in keys), "zip 里也没有 sc016_00？！"

    dst = os.path.join(CAM, "artcamera_sc016.unity3d")
    bak = os.path.join(Bak, "artcamera_sc016.bak_misplaced.unity3d")
    if not os.path.exists(bak):
        shutil.copyfile(dst, bak)
        print("备份 ->", bak)
    with open(dst, "wb") as f:
        f.write(data)
    print("已写出", dst, len(data), "字节")

    keys2 = container_keys(dst)
    assert any(k.startswith("sc016_") for k in keys2)
    print("重读校验:", keys2)


def fix_all():
    """批量：webroot 里容器名和文件名对不上的 artcamera 包，全从 zip 换正确版。"""
    z = zipfile.ZipFile(OUTER)
    inner = zipfile.ZipFile(io.BytesIO(z.read("AssetBundles.zip")))
    zip_names = {os.path.basename(n): n for n in inner.namelist()
                 if n.startswith("art/camera/") and n.endswith(".unity3d")}
    replaced, trouble = [], []
    for f in sorted(os.listdir(CAM)):
        if not f.endswith(".unity3d"):
            continue
        stem = f[len("artcamera_"):-len(".unity3d")]
        if stem[:2] not in ("sc", "oc"):
            continue
        dst = os.path.join(CAM, f)
        cur_keys = container_keys(dst)
        if any(k.startswith(stem + "_") for k in cur_keys):
            continue                                   # 本来就对
        zn = zip_names.get(f)
        if not zn:
            trouble.append((f, "zip 里没有同名文件"))
            continue
        data = inner.read(zn)
        keys = container_keys(data)
        if not any(k.startswith(stem + "_") for k in keys):
            trouble.append((f, "zip 版也不含 %s_*：%s" % (stem, keys[:4])))
            continue
        bak = os.path.join(Bak, f + ".bak_misplaced")
        if not os.path.exists(bak):
            shutil.copyfile(dst, bak)
        with open(dst, "wb") as fh:
            fh.write(data)
        replaced.append((f, keys[:3]))
    print("== 批量替换 %d 个 ==" % len(replaced))
    for f, keys in replaced:
        print("  √", f, "->", keys)
    if trouble:
        print("== 仍然有问题 %d 个 ==" % len(trouble))
        for f, why in trouble:
            print("  !", f, "-", why)


if __name__ == "__main__":
    if "--audit" in sys.argv:
        audit()
    elif "--all" in sys.argv:
        fix_all()
        audit()
    else:
        fix_sc016()
        audit()
