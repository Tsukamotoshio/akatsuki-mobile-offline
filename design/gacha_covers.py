"""历史卡池封面：把 wiki 逐期小表里的卡池横幅（游戏里的封面，转载自游戏本体）配给目录里的组，做成客户端的图集包，一起装进客户端。

做法（每张封面是一个单图集的预制件，和游戏自带的 ui_gacha_banner_* 同一种）：
  1. 目录（services/gacha_catalog，用 wiki 总表核对出每个组的日期）给有日期的组配横幅：起始日差 ≤ 7 天、UP 名字对上至少一半，一张横幅只给一个组；
  2. 下载这些横幅（520 x 158，存在 --covers 目录，已有的不再下）缩成 420 x 128（和自带封面同一个尺寸）放在 512 x 128 的 ETC 贴图里，
     另配一张全白的 alpha 贴图（自带的图集是 ETC1 + 单独的 alpha 贴图）；每个图集包放模板有的封面位那么多张（27 张） nguiatlases_gachacv_<序号>_<版本>.unity3d，
     用设备上现成的 nguiatlases_gacha_3 当模板（预制件、材质、着色器照抄，只换名字和贴图）；
  3. 图集包要登记进 assetbundleHolder（路径 → 包名、包的版本和大小），sprite_JAPAN 加一行 id → 图集（id = 1110000 + 组号 - 30000），
     gacha_box_JAPAN 里补的池的 _boxCover 换成这个 id（design/gacha_history.build 的 covers 参数）。
没配上横幅的组继续用中性的占位封面（「現在、イベントはありません」）；横幅上写着活动名和日期，宁可不配也不猜。
holder 读补丁服覆盖目录 data/overlay 里已有的（有的话），不冲掉地城背景、宝箱消失在里面的登记。
输出目录（照设备上 files/ 的结构）：design/design_bin_1_*.unity3d、holder/assetbundleHolder.unity3d、ngui/atlases/nguiatlases_gachacv_*.unity3d，
  还有 gacha_box_JAPAN.json（服务器读，覆盖 data/design 里的同名文件）。全部装进去（设备上 files/ 对应目录，同名覆盖）才完整：设计包、holder、图集包、服务器 JSON 是一套。
版权：横幅图本质上是游戏本体的图，可以进发布包；但仓库只放脚本，图和生成的包都不提交（data/ 和输出目录都在 .gitignore 里）。
用法：python tools/jp_mobile/design/gacha_covers.py --files <设备 files/ 目录的拷贝（要有 design/ holder/ ngui/atlases/）> --out <输出目录> [--covers data/covers] [--no-fetch]
  先跑 gacha_wiki.py 得到 data/gacha_wiki.json 和 data/gacha_banners.json。
"""
import argparse
import glob
import hashlib
import io
import json
import math
import os
import sys
import time
import urllib.request
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "data")
SIZE, SHEET = (420, 128), (512, 128)
SPRITE_DIR = "gacha/banner_JP"
HOLDER_DIR = "ngui/atlases/gacha/banner_JP/"
BUNDLE_KEY = "ngui/atlases/nguiatlases_gachacv_%d.unity3d"
VERSION_BASE = 1700000000                     # 包的版本 = 这个 + 内容（封面图）的校验和：内容变了版本才变，设备上缓存的旧包才会被换掉


def _sibling(name):
    """同目录的脚本。不按包导入：tools/jp_mobile/design 这个名字会和旧实现的 design.py 撞。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("gacha_covers_" + name, os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


history = _sibling("gacha_history")


def cover_name(group):
    return "ui_gacha_banner_h%d" % group


def plan(items, banners):
    """配上横幅的组 → [(组号, 横幅)]，按组号。items 是 services/gacha_catalog.build 的条目。"""
    by_file = {b["file"]: b for b in banners}
    return sorted(((it["id"], by_file[it["cover"]]) for it in items if it["cover"]), key=lambda x: x[0])


def sprite_rows(chosen):
    """sprite_JAPAN 的新行和 gacha_box 的封面对应：{"boxes": {组号: sprite id}, "sprites": [行]}。"""
    ids = {g: history.COVER_SPRITE + g - history.FIRST_ID for g, _ in chosen}
    return {"boxes": ids, "sprites": [{"_atlas": "%s/%s" % (SPRITE_DIR, cover_name(g)), "_sprite": cover_name(g), "_id": ids[g]} for g, _ in chosen]}


def fetch(banners, folder, pause=0.4):
    """下载横幅（已有的不下）。返回 {文件名: 本地路径}。"""
    os.makedirs(folder, exist_ok=True)
    out = {}
    for b in banners:
        path = os.path.join(folder, b["file"])
        if not os.path.exists(path):
            req = urllib.request.Request(b["url"], headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read()
            with open(path + ".part", "wb") as f:                      # 先写临时文件：下载中断不留空文件
                f.write(data)
            os.replace(path + ".part", path)
            time.sleep(pause)
        out[b["file"]] = path
    return out


def sheet(path):
    """横幅 → 512 x 128 的贴图图（左上 420 x 128 是封面，其余黑）。"""
    from PIL import Image
    canvas = Image.new("RGB", SHEET, (0, 0, 0))
    with Image.open(path) as im:
        canvas.paste(im.convert("RGB").resize(SIZE, Image.LANCZOS), (0, 0))
    return canvas


def _slots(env):
    """模板图集包里每张封面的各部件：{容器位置, 预制件, 图集脚本, 材质, 主贴图, alpha 贴图}。
    只收部件都不和前面的封面共用的：模板里有别名（同一个预制件登记了两次）和共用 alpha 贴图的封面（107 用 106 的 alpha），
    它们照常改会互相覆盖名字和贴图（实机第一次装时最后一个图集包里有两张封面是黑的）。"""
    by_id = {o.path_id: o for o in env.objects}
    bundle = next(o for o in env.objects if o.type.name == "AssetBundle")
    slots, seen = [], set()
    for index, (key, info) in enumerate(bundle.read().m_Container):
        go = info.asset.read()
        atlas = next((by_id[c.path_id] for c in go.m_Components if by_id[c.path_id].type.name == "MonoBehaviour"), None)
        if atlas is None:
            continue
        material = by_id[atlas.read_typetree()["material"]["m_PathID"]]
        tex = {name: by_id[env_["m_Texture"]["m_PathID"]] for name, env_ in material.read_typetree()["m_SavedProperties"]["m_TexEnvs"]}
        parts = (info.asset.path_id, atlas.path_id, material.path_id, tex["_MainTex"].path_id, tex["_AlphaTex"].path_id)
        if seen & set(parts):
            continue
        seen |= set(parts)
        slots.append({"index": index, "path_id": info.asset.path_id, "atlas": atlas, "material": material, "main": tex["_MainTex"], "alpha": tex["_AlphaTex"]})
    return slots


def capacity(template):
    """模板包里能放几张封面。"""
    import UnityPy
    return len(_slots(UnityPy.load(template)))


def verify_bundle(path, names):
    """读回做好的包，每张封面的各部件都要在、名字对、贴图尺寸对（做包的时候互相覆盖会在这里报错，不要等到客户端里发现黑块）。"""
    import UnityPy
    env = UnityPy.load(path)
    by_id = {o.path_id: o for o in env.objects}
    bundle = next(o for o in env.objects if o.type.name == "AssetBundle").read()
    keys = dict(bundle.m_Container)
    for name in names:
        info = keys.get("assets/game/ngui/atlases/gacha/banner_jp/%s.prefab" % name)
        if info is None:
            raise ValueError("%s：容器里没有 %s" % (path, name))
        go = info.asset.read()
        atlas = next(by_id[c.path_id] for c in go.m_Components if by_id[c.path_id].type.name == "MonoBehaviour")
        tree = atlas.read_typetree()
        material = by_id[tree["material"]["m_PathID"]].read_typetree()
        tex = {n: by_id[e["m_Texture"]["m_PathID"]].read() for n, e in material["m_SavedProperties"]["m_TexEnvs"]}
        got = (go.m_Name, tree["mSprites"][0]["name"], material["m_Name"], tex["_MainTex"].m_Name, tex["_AlphaTex"].m_Name, (tex["_MainTex"].m_Width, tex["_MainTex"].m_Height))
        if got != (name, name, name, name, name + "_alpha", SHEET):
            raise ValueError("%s：%s 的部件不对 %s" % (path, name, got))


def make_bundle(template, out_path, internal, sets):
    """用模板包做一个图集包：sets = [(名字, 512 x 128 的图)]，不够模板封面位（capacity）的用 8 x 8 的空图填。internal 是包的内部名（带版本）。"""
    import UnityPy
    from PIL import Image
    env = UnityPy.load(template)
    by_id = {o.path_id: o for o in env.objects}
    slots = _slots(env)
    if len(sets) > len(slots):
        raise ValueError("模板只有 %d 个封面位" % len(slots))
    bundle_obj = next(o for o in env.objects if o.type.name == "AssetBundle")
    bundle = bundle_obj.read()
    container = list(bundle.m_Container)
    white = Image.new("RGB", SHEET, (255, 255, 255))
    for i, slot in enumerate(slots):
        name, image = sets[i] if i < len(sets) else ("ui_gacha_banner_filler%d" % i, None)
        w, h = SHEET if image else (8, 8)
        go = by_id[slot["path_id"]].read()
        go.m_Name = name
        go.save()
        tree = slot["atlas"].read_typetree()
        tree["mSprites"][0].update(name=name, x=0, y=0, width=SIZE[0] if image else 8, height=SIZE[1] if image else 8)
        slot["atlas"].save_typetree(tree)
        tree = slot["material"].read_typetree()
        tree["m_Name"] = name
        slot["material"].save_typetree(tree)
        for part, suffix, img in (("main", "", image or Image.new("RGB", (8, 8))), ("alpha", "_alpha", white if image else Image.new("RGB", (8, 8), (255, 255, 255)))):
            tex = slot[part].read()
            tex.m_Name = name + suffix
            tex.set_image(img)
            tex.save()
        key, info = container[slot["index"]]
        container[slot["index"]] = ("assets/game/ngui/atlases/gacha/banner_jp/%s.prefab" % name, info)
    bundle.m_Container = container
    bundle.m_Name = bundle.m_AssetBundleName = internal
    bundle.save()
    _rename_cab(env, "CAB-" + hashlib.md5(internal.encode()).hexdigest())
    with open(out_path, "wb") as f:
        f.write(env.file.save(packer="original"))
    verify_bundle(out_path, [name for name, _ in sets])


def _rename_cab(env, new):
    """每个图集包的序列化文件名（CAB-…）要不一样（同名的包 Unity 不让同时加载）；没有贴图再引用 .resS 了，整个去掉。"""
    files = env.file.files
    renamed = {}
    for name, f in list(files.items()):
        if name.endswith(".resS"):
            continue
        renamed[new] = f
        f.name = new
    files.clear()
    files.update(renamed)


def drop_registered(dic, prefix):
    """holder 的一张字典（_keys / _values 两个平行列表）里去掉键以 prefix 开头的项（我们上一次登记的），别的原样。"""
    keep = [i for i, k in enumerate(dic["_keys"]) if not k.startswith(prefix)]
    dic["_keys"], dic["_values"] = [dic["_keys"][i] for i in keep], [dic["_values"][i] for i in keep]


def patch_holder(src, dst, bundles):
    """assetbundleHolder 里登记图集包：bundles = [{"key", "version", "size", "prefabs": [名字]}]。重跑时先去掉上一次登记的（我们的路径前缀）。"""
    import UnityPy
    env = UnityPy.load(src)
    obj = next(o for o in env.objects if o.type.name == "MonoBehaviour")
    tree = obj.read_typetree()
    mapping, versions = tree["_mappingPathSerializeDic"], tree["_assetBundleVersionSerializeDic"]
    drop_registered(mapping, HOLDER_DIR + "ui_gacha_banner_h")
    drop_registered(versions, "ngui/atlases/nguiatlases_gachacv_")
    for b in bundles:
        for name in b["prefabs"]:
            mapping["_keys"].append("%s%s.prefab" % (HOLDER_DIR, name))
            mapping["_values"].append(b["key"])
        versions["_keys"].append(b["key"])
        versions["_values"].append({"_version": b["version"], "_checksum": 0, "_fileSize": b["size"]})
    obj.save_typetree(tree)
    with open(dst, "wb") as f:
        f.write(env.file.save(packer="original"))


OVERLAY_HOLDER = os.path.join(DATA, "overlay", "holder", "assetbundleHolder.unity3d")


def holder_source(files):
    """改哪一份 holder：补丁服覆盖目录里已有的优先（地城背景 dungeon_bg.py、宝箱消失 chest_vanish.py 也登记在里面，
    从设备拷贝重新生成会冲掉它们），没有才用设备 files/ 拷贝里的。上一次登记的封面由 patch_holder 先去掉，重跑不会重复。"""
    return OVERLAY_HOLDER if os.path.exists(OVERLAY_HOLDER) else os.path.join(files, "holder", "assetbundleHolder.unity3d")


def build(files, out, covers_dir, no_fetch=False):
    sys.path.insert(0, ROOT)
    from server.data import Design
    from server.services import gacha_catalog
    with open(os.path.join(DATA, "gacha_wiki.json"), encoding="utf-8") as f:
        wiki = json.load(f)
    with open(os.path.join(DATA, "gacha_banners.json"), encoding="utf-8") as f:
        banners = json.load(f)
    chosen = plan(gacha_catalog.build(Design(), wiki, banners), banners)
    template = sorted(glob.glob(os.path.join(files, "ngui", "atlases", "nguiatlases_gacha_3_*.unity3d")))[-1:]
    holder = holder_source(files)
    if not template or not os.path.exists(holder):
        raise FileNotFoundError("%s 里要有 ngui/atlases/nguiatlases_gacha_3_*.unity3d 和 holder/assetbundleHolder.unity3d" % files)
    paths = {b["file"]: os.path.join(covers_dir, b["file"]) for _, b in chosen}
    if not no_fetch:
        fetch([b for _, b in chosen], covers_dir)
    atlas_dir = os.path.join(out, "ngui", "atlases")
    os.makedirs(atlas_dir, exist_ok=True)
    for old in glob.glob(os.path.join(atlas_dir, "nguiatlases_gachacv_*.unity3d")):
        os.remove(old)
    registered, per = [], capacity(template[0])
    for k in range(math.ceil(len(chosen) / per)):
        part = chosen[k * per:(k + 1) * per]
        images = [(cover_name(g), sheet(paths[b["file"]])) for g, b in part]
        key, version = BUNDLE_KEY % (k + 1), VERSION_BASE + zlib.crc32(b"".join(n.encode() + i.tobytes() for n, i in images)) % 100000000
        name = os.path.basename(key)[:-len(".unity3d")] + "_%d.unity3d" % version
        path = os.path.join(atlas_dir, name)
        make_bundle(template[0], path, "ngui/atlases/" + name, images)
        registered.append({"key": key, "version": version, "size": math.ceil(os.path.getsize(path) / 1024), "prefabs": [cover_name(g) for g, _ in part]})
    os.makedirs(os.path.join(out, "holder"), exist_ok=True)
    with open(holder, "rb") as f:
        holder_bytes = f.read()                                         # 输出可能就是覆盖目录，先读进内存
    patch_holder(holder_bytes, os.path.join(out, "holder", "assetbundleHolder.unity3d"), registered)
    os.makedirs(os.path.join(out, "design"), exist_ok=True)
    added = history.build(os.path.join(files, "design"), os.path.join(out, "design"), covers=sprite_rows(chosen))
    os.replace(os.path.join(out, "design", "gacha_box_JAPAN.json"), os.path.join(out, "gacha_box_JAPAN.json"))
    return chosen, added


def main():
    ap = argparse.ArgumentParser(description="历史卡池封面")
    ap.add_argument("--files", required=True, help="设备 files/ 目录的拷贝")
    ap.add_argument("--out", required=True)
    ap.add_argument("--covers", default=os.path.join(DATA, "covers"))
    ap.add_argument("--no-fetch", action="store_true", help="横幅不下载，用 --covers 里已有的")
    a = ap.parse_args()
    chosen, added = build(a.files, a.out, a.covers, a.no_fetch)
    print("%d 个组配上了封面（共补 %d 个池）→ %s" % (len(chosen), len(added), a.out))


if __name__ == "__main__":
    main()
