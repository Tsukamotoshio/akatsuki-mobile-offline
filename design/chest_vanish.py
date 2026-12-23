"""地城宝箱开完后整个消失：改宝箱模型的「打开后保持」动画，做成资源包，登记进 assetbundleHolder。

为什么改资源（2026-12-08 用户定「开完整个宝箱消失，免得看错」）：
  - 宝箱模型（salvage_group._skin，art/item/<模型>）的动画控制器有 close_idle / close / open / open_idle 四个状态，
    参数 Status（布尔）和 PlayAnime（触发器）。服务器回开箱的 258 [uid, 2, 锁 1, 状态 1] 时客户端播 open，播完按 exit time 进 open_idle。
  - obj005_01 的 open_idle 是空动画，状态又都开着「写回默认值」，一进 open_idle 盖子就弹回关着；别的模型停在开盖的样子。
  - 手游没有让宝箱消失的消息：514（移除交互物）的处理 SubSceneFloor.OnRemoveInteract 只认类型 1（魔兽，DungeonManager.RemoveRole），
    其余地城消息也没有隐藏交互物的（反汇编 Game.Player.Dungeon.Handler.*）。所以只能改资源。
做法（照 gacha_covers.py 那条路，模板就是原来的包，只改动画）：
  1. 每种宝箱模型（salvage_group 里出现过的 _skin）在 holder 里的资源包，从下载缓存（有就优先）或 OBB 读；
  2. 找控制器名等于模型名的 Animator，把它的 open_idle 动画换成一段固定值动画：Animator 所在物体的直接子物体里，
     自己或任一后代带渲染组件（各种 Renderer、ParticleSystem）的，m_IsActive = 0（路径哈希 = 子物体名的 CRC32，属性 m_IsActive 的 CRC32，
     typeID 1 = GameObject；和同一个控制器里 close 动画开关光效用的绑定一样）。骨骼不动。播完 open 进 open_idle，宝箱就不见了；
     重连时已开的宝箱直接进 open_idle，同样不显示；
  3. 包保留原来的 CAB 名（别的包按 CAB 名引用它），换一个新版本号（比上一次登记的大），登记进 holder（只改这个包的版本和大小）。
没有 open_idle、open_idle 复用了别的状态的动画（改它会连带改 open）、或者找不到带渲染的子物体的模型跳过并列出来
（obj008–011 是这种，只在 PC 主线楼层出现，手游楼层用不到）。
holder 要接在别的覆盖（卡池封面 gacha_covers.py）之后：读覆盖目录里现有的 holder，只改这几个包的版本，重跑覆盖上一次的。
输出照设备 files/ 的结构（art/item/、holder/），就是补丁服的覆盖目录（local_server.py --overlay）。包和 holder 不进仓库。
用法：python tools/jp_mobile/design/chest_vanish.py --obb <手游 OBB> [--cache <下载缓存目录>] [--holder <现有 holder>] [--out data/overlay]
"""
import argparse
import glob
import importlib.util
import math
import os
import re
import sys
import time
import zipfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OVERLAY = os.path.join(ROOT, "data", "overlay")
PREFAB_KEY = "art/item/%s/%s.prefab"
IS_ACTIVE = zlib.crc32(b"m_IsActive")
GAME_OBJECT = 1
RENDERING = ("Renderer", "ParticleSystem")         # 组件类型名里带这些的算「会显示出来」
VERSION_BASE = 1700000000
MUSCLE_CLIP_SIZE = 4096                            # 运行时给动画数据分的空间（原版三条曲线的动画是 2904），给足


def _d(x):
    return x.get("data", x) if isinstance(x, dict) else x


def chest_skins(design):
    """salvage_group 里出现过的宝箱模型。"""
    return sorted({r.get("_skin") for r in design.table("salvage_group").values() if r.get("_skin")})


def holder_tree(path_or_bytes):
    import UnityPy
    env = UnityPy.load(path_or_bytes)
    obj = next(o for o in env.objects if o.type.name == "MonoBehaviour")
    return env, obj, obj.read_typetree()


def bundle_source(obb, cache, key):
    """资源包的字节：下载缓存里同名的最新版优先，否则 OBB 里的。key 如 art/item/artitem_item_16.unity3d。"""
    base = os.path.basename(key)[:-len(".unity3d")]
    if cache:                                  # 跳过本工具生成的（版本号从 VERSION_BASE 起）：设备拷贝里可能已经装过
        found = sorted(f for f in glob.glob(os.path.join(cache, os.path.dirname(key), base + "_*.unity3d"))
                       if int(re.search(r"_(\d+)\.unity3d$", f).group(1)) < VERSION_BASE)
        if found:
            with open(found[-1], "rb") as f:
                return f.read()
    with zipfile.ZipFile(obb) as z:
        names = [n for n in z.namelist() if re.fullmatch(r"assets/%s_\d+\.unity3d" % re.escape(key[:-len(".unity3d")]), n)]
        if not names:
            raise FileNotFoundError("OBB 里没有 %s" % key)
        return z.read(sorted(names)[-1])


def _components(by_id, go_tree):
    return [by_id[c["component"]["m_PathID"]] for c in go_tree["m_Component"]]


def _children(by_id, go_tree):
    transform = next(c for c in _components(by_id, go_tree) if c.type.name == "Transform").read_typetree()
    return [by_id[by_id[ch["m_PathID"]].read_typetree()["m_GameObject"]["m_PathID"]].read_typetree() for ch in transform["m_Children"]]


def _shows(by_id, go_tree):
    """这个物体或它的任一后代带渲染组件。"""
    return any(any(w in c.type.name for w in RENDERING) for c in _components(by_id, go_tree)) or         any(_shows(by_id, ch) for ch in _children(by_id, go_tree))


def shown_children(by_id, go_tree):
    """物体的直接子物体里，自己或后代会显示出来的（名字）。"""
    return [ch["m_Name"] for ch in _children(by_id, go_tree) if _shows(by_id, ch)]


def vanish_clip(tree, names):
    """把一段动画（typetree）改成：names 这些子物体 m_IsActive = 0 的固定值动画。"""
    tree["m_ClipBindingConstant"]["genericBindings"] = [
        {"path": zlib.crc32(n.encode()), "attribute": IS_ACTIVE, "script": {"m_FileID": 0, "m_PathID": 0},
         "typeID": GAME_OBJECT, "customType": 0, "isPPtrCurve": 0} for n in names]
    tree["m_ClipBindingConstant"]["pptrCurveMapping"] = []
    muscle = tree["m_MuscleClip"]
    clip = _d(muscle["m_Clip"])
    clip["m_StreamedClip"] = {"data": [], "curveCount": 0}
    clip["m_DenseClip"].update(m_FrameCount=0, m_CurveCount=0, m_SampleArray=[])
    clip["m_ConstantClip"] = {"data": [0.0] * len(names)}
    muscle["m_ValueArrayDelta"] = [{"m_Start": 0.0, "m_Stop": 0.0} for _ in names]
    muscle["m_ValueArrayReferencePose"] = []
    tree["m_MuscleClipSize"] = max(int(tree.get("m_MuscleClipSize") or 0), MUSCLE_CLIP_SIZE)
    for k in ("m_RotationCurves", "m_CompressedRotationCurves", "m_EulerCurves", "m_PositionCurves", "m_ScaleCurves", "m_FloatCurves", "m_PPtrCurves"):
        tree[k] = []
    return tree


def _state_names(ctree):
    names = dict(ctree["m_TOS"])
    machine = _d(ctree["m_Controller"]["m_StateMachineArray"][0])
    return {names.get(_d(st)["m_NameID"]) for st in machine["m_StateConstantArray"]}


def patch_bundle(data, skins):
    """改一个包里属于 skins 的宝箱：返回 (新包字节, {模型: [隐藏的子物体]}, [跳过的模型和原因])。没有可改的返回 (None, {}, 跳过)。"""
    import UnityPy
    env = UnityPy.load(data)
    by_id = {o.path_id: o for o in env.objects}
    done, skipped, used_by = {}, [], {}
    for o in env.objects:
        if o.type.name != "Animator":
            continue
        anim = o.read_typetree()
        ctrl = by_id.get(anim["m_Controller"]["m_PathID"])
        if ctrl is None:
            continue
        ctree = ctrl.read_typetree()
        skin = ctree["m_Name"]
        if skin not in skins:
            continue
        clips = {by_id[c["m_PathID"]].read_typetree()["m_Name"]: c["m_PathID"] for c in ctree["m_AnimationClips"] if c["m_PathID"] in by_id}
        if "open_idle" not in clips:
            skipped.append((skin, "open_idle 复用了别的状态的动画" if _state_names(ctree) >= {"open_idle"} else "没有 open_idle"))
            continue
        names = shown_children(by_id, by_id[anim["m_GameObject"]["m_PathID"]].read_typetree())
        if not names:
            skipped.append((skin, "找不到带渲染的子物体"))
            continue
        pid = clips["open_idle"]
        if pid in used_by and used_by[pid] != names:
            raise ValueError("%s 的 open_idle 和 %s 共用，但要隐藏的子物体不同" % (skin, used_by[pid]))
        used_by[pid] = names
        clip = by_id[pid]
        clip.save_typetree(vanish_clip(clip.read_typetree(), names))
        done[skin] = names
    if not done:
        return None, done, skipped
    return env.file.save(packer="original"), done, skipped


def rename_bundle(data, internal):
    """包的内部名换成带新版本号的文件名（CAB 名不动）。"""
    import UnityPy
    env = UnityPy.load(data)
    bundle = next(o for o in env.objects if o.type.name == "AssetBundle")
    tree = bundle.read_typetree()
    tree["m_Name"] = tree["m_AssetBundleName"] = internal
    bundle.save_typetree(tree)
    return env.file.save(packer="original")


def verify(data, done):
    """读回：每个改过的模型的 open_idle 只剩 m_IsActive = 0 的绑定，个数对。"""
    import UnityPy
    env = UnityPy.load(data)
    by_id = {o.path_id: o for o in env.objects}
    for o in env.objects:
        if o.type.name != "Animator":
            continue
        ctrl = by_id.get(o.read_typetree()["m_Controller"]["m_PathID"])
        if ctrl is None or ctrl.read_typetree()["m_Name"] not in done:
            continue
        ctree = ctrl.read_typetree()
        names = done[ctree["m_Name"]]
        clip = next(by_id[c["m_PathID"]].read_typetree() for c in ctree["m_AnimationClips"]
                    if c["m_PathID"] in by_id and by_id[c["m_PathID"]].read_typetree()["m_Name"] == "open_idle")
        got = [(b["path"], b["attribute"], b["typeID"]) for b in clip["m_ClipBindingConstant"]["genericBindings"]]
        want = [(zlib.crc32(n.encode()), IS_ACTIVE, GAME_OBJECT) for n in names]
        if got != want or _d(clip["m_MuscleClip"]["m_Clip"])["m_ConstantClip"]["data"] != [0.0] * len(names):
            raise ValueError("%s 的 open_idle 不对：%s" % (ctree["m_Name"], got))


def _next_version(versions, key):
    spec = importlib.util.spec_from_file_location("chest_vanish_gacha_covers", os.path.join(HERE, "gacha_covers.py"))
    covers = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(covers)
    return covers.next_version(versions, key, time.time())


def build(design, obb, cache, holder, out):
    env, obj, tree = holder_tree(holder)
    mapping = dict(zip(tree["_mappingPathSerializeDic"]["_keys"], tree["_mappingPathSerializeDic"]["_values"]))
    versions = tree["_assetBundleVersionSerializeDic"]
    skins = chest_skins(design)
    by_bundle = {}
    for skin in skins:
        key = mapping.get(PREFAB_KEY % (skin, skin))
        if key:
            by_bundle.setdefault(key, set()).add(skin)
    report, skipped = {}, [(s, "holder 里没有") for s in skins if not mapping.get(PREFAB_KEY % (s, s))]
    made = []                                  # 先全部做好、校验完，再一起写：中途出错时覆盖目录里的包和 holder 不会对不上
    for key, wanted in sorted(by_bundle.items()):
        data, done, skip = patch_bundle(bundle_source(obb, cache, key), wanted)
        skipped += skip
        if data is None:
            continue
        version = _next_version(versions, key)
        name = os.path.basename(key)[:-len(".unity3d")] + "_%d.unity3d" % version
        data = rename_bundle(data, os.path.dirname(key) + "/" + name)
        verify(data, done)
        i = versions["_keys"].index(key)
        versions["_values"][i] = {"_version": version, "_checksum": 0, "_fileSize": math.ceil(len(data) / 1024)}
        made.append((key, name, data))
        report.update(done)
    obj.save_typetree(tree)
    holder_data = env.file.save(packer="original")
    folder = os.path.join(out, "art", "item")
    os.makedirs(folder, exist_ok=True)
    for key, name, data in made:
        with open(os.path.join(folder, name), "wb") as f:
            f.write(data)
    os.makedirs(os.path.join(out, "holder"), exist_ok=True)
    with open(os.path.join(out, "holder", "assetbundleHolder.unity3d"), "wb") as f:
        f.write(holder_data)
    for key, name, _ in made:                  # holder 已经改指新版本，旧版本的文件这才删
        base = os.path.basename(key)[:-len(".unity3d")]
        for old in glob.glob(os.path.join(folder, base + "_*.unity3d")):
            if os.path.basename(old) != name:
                os.remove(old)
    return report, skipped


def main():
    ap = argparse.ArgumentParser(description="地城宝箱开完后消失")
    ap.add_argument("--obb", required=True, help="手游 OBB（main.*.obb）")
    ap.add_argument("--cache", help="下载缓存目录（设备 files/ 的拷贝，有新版的包优先用）")
    ap.add_argument("--holder", help="现有的 holder（默认覆盖目录里的）")
    ap.add_argument("--out", default=OVERLAY)
    a = ap.parse_args()
    holder = a.holder or os.path.join(a.out, "holder", "assetbundleHolder.unity3d")
    if not os.path.exists(holder):
        raise SystemExit("没有 holder：%s（用 --holder 指定）" % holder)
    with open(holder, "rb") as f:
        holder_bytes = f.read()                                     # 输出可能覆盖它，先读进内存
    sys.path.insert(0, ROOT)
    from server.data import Design
    report, skipped = build(Design(), a.obb, a.cache, holder_bytes, a.out)
    for skin, names in sorted(report.items()):
        print("%s：开完隐藏 %s" % (skin, "、".join(names)))
    for skin, why in skipped:
        print("跳过 %s：%s" % (skin, why))
    print("改了 %d 种宝箱 → %s" % (len(report), a.out))


if __name__ == "__main__":
    main()
