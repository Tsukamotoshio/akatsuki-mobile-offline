"""繁中版「获得 BC」提示：补上预制件里缺的排版组件引用，登记进 assetbundleHolder。

客户端语言是繁中（2）时，BC 一增加就弹 panel_rewardnotifier 里的 BC 提示（GlobalCarouselHandler.OnBcUpdateEvent）；日文版从来不弹，
所以日服包里 BCUpdater 的 _uiGrid 一直空着。BCUpdater.UpdateNotifier 最后要用它重排，空引用抛异常，留下看不见的面板挡住后面的界面：
报告任务的奖励弹窗「確認」点不动，只能重新登录。台服包里这个字段是接好的，但它的图集不在包里，不能直接换。
做法：_uiGrid 指向同一个包里现成的一个 UIGrid（在别的提示下面，重排它不改变画面），包改版本号后登记进 holder。
holder 接在别的覆盖之后：读覆盖目录里现有的那份，只改这个包的版本；重跑覆盖上一次的。包和 holder 不进仓库。
用法：python tools/jp_mobile/design/bc_notice_tc.py --obb <日服 main.360.com.userjoy.brcmjp.obb> [--out data/overlay]
"""
import argparse
import glob
import importlib.util
import math
import os
import struct
import time

HERE = os.path.dirname(os.path.abspath(__file__))
KEY = "ngui/prefabs/panels/ngui_panel_rewardnotifier.unity3d"
SCRIPT, NAME, GRID = 16, 28, 32             # MonoBehaviour 里 m_Script、m_Name 和第一个自定义字段（_uiGrid）的位置：物体 12、启用 4、脚本 12、空名字 4
POINTER = struct.Struct("<iq")


def _sibling(name):
    spec = importlib.util.spec_from_file_location("bc_notice_" + name, os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def behaviours(env, name):
    """脚本类名是 name 的组件。"""
    scripts = {o.path_id for o in env.objects if o.type.name == "MonoScript" and o.read().m_ClassName == name}
    return [o for o in env.objects if o.type.name == "MonoBehaviour" and POINTER.unpack_from(o.get_raw_data(), SCRIPT)[1] in scripts]


def patch(data):
    import UnityPy
    env = UnityPy.load(data)
    notice, = behaviours(env, "BCUpdater")
    raw = bytearray(notice.get_raw_data())
    if raw[NAME:GRID] != bytes(GRID - NAME):
        raise ValueError("BCUpdater 有名字，字段的位置不对")
    if POINTER.unpack_from(raw, GRID)[1]:
        raise ValueError("_uiGrid 已经接好了")
    POINTER.pack_into(raw, GRID, 0, min(o.path_id for o in behaviours(env, "UIGrid")))
    notice.set_raw_data(bytes(raw))
    data = env.file.save(packer="original")
    check(data)
    return data


def check(data):
    """读回：_uiGrid 指着包里的 UIGrid。"""
    import UnityPy
    env = UnityPy.load(data)
    notice, = behaviours(env, "BCUpdater")
    if POINTER.unpack_from(notice.get_raw_data(), GRID)[1] not in {o.path_id for o in behaviours(env, "UIGrid")}:
        raise ValueError("_uiGrid 没有接好")


def build(obb, out):
    chest = _sibling("chest_vanish")
    holder = os.path.join(out, "holder", "assetbundleHolder.unity3d")
    with open(holder, "rb") as f:
        env, obj, tree = chest.holder_tree(f.read())
    versions = tree["_assetBundleVersionSerializeDic"]
    at = versions["_keys"].index(KEY)
    patched, stem = patch(chest.bundle_source(obb, None, KEY)), KEY[:-len(".unity3d")]
    version = int(versions["_values"][at]["_version"])
    data = chest.rename_bundle(patched, "%s_%d.unity3d" % (stem, version))
    old = os.path.join(out, "%s_%d.unity3d" % (stem, version))
    same = False
    if os.path.exists(old):
        with open(old, "rb") as f:
            same = f.read() == data
    if not same:                                                               # 内容没变就不换版本
        version = _sibling("gacha_covers").next_version(versions, KEY, time.time())
        data = chest.rename_bundle(patched, "%s_%d.unity3d" % (stem, version))
    versions["_values"][at] = {"_version": version, "_checksum": 0, "_fileSize": math.ceil(len(data) / 1024)}
    obj.save_typetree(tree)
    holder_data = env.file.save(packer="original")
    target = os.path.join(out, "%s_%d.unity3d" % (stem, version))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as f:
        f.write(data)
    with open(holder + ".tmp", "wb") as f:
        f.write(holder_data)
    os.replace(holder + ".tmp", holder)
    for old in glob.glob(os.path.join(out, stem + "_*.unity3d")):
        if os.path.basename(old)[len(os.path.basename(stem)) + 1:-len(".unity3d")].isdigit() and os.path.normpath(old) != os.path.normpath(target):
            os.remove(old)
    return target


def main():
    ap = argparse.ArgumentParser(description="繁中版「获得 BC」提示补上排版组件")
    ap.add_argument("--obb", required=True)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(HERE), "data", "overlay"))
    a = ap.parse_args()
    print("→", build(a.obb, a.out))


if __name__ == "__main__":
    main()
