"""历史卡池封面：把 wiki 逐期小表里的卡池横幅（游戏里的封面，转载自游戏本体）配给目录里的组，做成客户端的图集包，一起装进客户端。

做法（每张封面是一个单图集的预制件，和游戏自带的 ui_gacha_banner_* 同一种）：
  1. 目录（services/gacha_catalog，用 wiki 总表核对出每个组的日期）给每个组配横幅：先按日期和 UP 名字，再按角色完全相同；
     没有横幅的组用游戏自己的招募卡面（gacha/card_*）拼一张，最多 5 个角色，不写字，也存在 --covers 目录；
  2. 下载这些横幅（520 x 158，存在 --covers 目录，已有的不再下）缩成 420 x 128（和自带封面同一个尺寸）放在 512 x 128 的 ETC 贴图里，
     另配一张全白的 alpha 贴图（自带的图集是 ETC1 + 单独的 alpha 贴图）；每个图集包放模板有的封面位那么多张（27 张） nguiatlases_gachacv_<序号>_<版本>.unity3d，
     用设备上现成的 nguiatlases_gacha_3 当模板（预制件、材质、着色器照抄，只换名字和贴图）；
  3. 图集包要登记进 assetbundleHolder（路径 → 包名、包的版本和大小），sprite_JAPAN 加一行 id → 图集（id = 1110000 + 组号 - 30000），
     gacha_box_JAPAN 里补的池的 _boxCover 换成这个 id（design/gacha_history.build 的 covers 参数）。
给了 --tw-obb（繁中版）时，台服自带同一角色横幅的组换成那张（covers_tc.py）。
卡面和头像都取不到的组（没给 --obb 时设备拷贝里没有的那些）继续用中性的占位封面（「現在、イベントはありません」）。
holder 读补丁服覆盖目录 data/overlay 里已有的（有的话），不冲掉地城背景、宝箱消失在里面的登记。
输出目录（照设备上 files/ 的结构）：design/design_bin_1_*.unity3d、holder/assetbundleHolder.unity3d、ngui/atlases/nguiatlases_gachacv_*.unity3d，
  还有 gacha_box_JAPAN.json（服务器读，覆盖 data/design 里的同名文件）。全部装进去（设备上 files/ 对应目录，同名覆盖）才完整：设计包、holder、图集包、服务器 JSON 是一套。
版权：横幅图本质上是游戏本体的图，可以进发布包；但仓库只放脚本，图和生成的包都不提交（data/ 和输出目录都在 .gitignore 里）。
用法：python tools/jp_mobile/design/gacha_covers.py --files <设备 files/ 目录的拷贝（要有 design/ holder/ ngui/atlases/）> --out <输出目录> [--obb <日服 main.360.com.userjoy.brcmjp.obb>] [--tw-obb <台服 OBB>] [--covers data/covers] [--no-fetch]
  先跑 gacha_wiki.py 得到 data/gacha_wiki.json 和 data/gacha_banners.json，再跑 gacha_extra.py 把缺的池补进 data/design/gacha_JAPAN.json（export.py 会重写这个文件，重导后要再补）。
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

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA = os.path.join(ROOT, "data")
SIZE, SHEET = (420, 128), (512, 128)
SPRITE_DIR = "gacha/banner_JP"
HOLDER_DIR = "ngui/atlases/gacha/banner_JP/"
BUNDLE_KEY = "ngui/atlases/nguiatlases_gachacv_%d.unity3d"


def _sibling(name):
    """同目录的脚本。不按包导入：design 目录不是包，各脚本单独能跑。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("gacha_covers_" + name, os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


history = _sibling("gacha_history")


def cover_name(group):
    return "ui_gacha_banner_h%d" % group


def plan(items, banners):
    """每个组的封面 → [(组号, 横幅)]，按组号；要拼的是 {"file", "cast"}。items 是 services/gacha_catalog.build 的条目。"""
    by_file = {b["file"]: b for b in banners}
    return sorted(((it["id"], by_file.get(it["cover"]) or {"file": it["cover"], "cast": it["cast"]}) for it in items if it["cover"]), key=lambda x: x[0])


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


CARD = (12, 70, 400, 494)                                             # 512 x 512 卡面贴图里画着人的部分：去掉边框和上面的名字


def slices(count):
    """封面横着分给 count 个角色，每个角色的 (左, 右)。"""
    edges = [round(SIZE[0] * i / count) for i in range(count + 1)]
    return list(zip(edges, edges[1:]))


def window(width):
    """卡面上取哪一块：和格子同比例，尽量宽，从上往下取（脸在上半部）。"""
    left, top, right, bottom = CARD
    w, h = right - left, bottom - top
    ratio = width / SIZE[1]
    if ratio >= w / h:
        return left, top, right, top + round(w / ratio)
    side = round((w - h * ratio) / 2)
    return left + side, top, right - side, bottom


def holder_tree(holder):
    import UnityPy
    return next(o for o in UnityPy.load(holder).objects if o.type.name == "MonoBehaviour").read_typetree()


class Cards:
    """角色号 → 招募卡面图。包先在设备拷贝里找，再在 OBB 里找。"""

    def __init__(self, design, holder, files, obb=None):
        import zipfile
        mapping = holder_tree(holder)["_mappingPathSerializeDic"]
        self.design, self.files = design, files
        self.bundle = {k.lower(): v for k, v in zip(mapping["_keys"], mapping["_values"])}
        self.obb = zipfile.ZipFile(obb) if obb else None
        self.loaded = {}

    def _open(self, key):
        """包 → {贴图名: 贴图对象}"""
        import re
        import UnityPy
        if key not in self.loaded:
            stem, data = key[:-len(".unity3d")], None
            found = sorted(glob.glob(os.path.join(self.files, stem + "_[0-9]*.unity3d")))
            if found:
                with open(found[-1], "rb") as f:
                    data = f.read()
            elif self.obb:
                name = next((n for n in self.obb.namelist() if re.fullmatch(re.escape("assets/" + stem) + r"_\d+\.unity3d", n)), None)
                data = self.obb.read(name) if name else None
            env = UnityPy.load(data) if data else None
            self.loaded[key] = {o.peek_name(): o for o in env.objects if o.type.name == "Texture2D"} if env else {}
        return self.loaded[key]

    def _texture(self, table, sid):
        sprite = self.design.row(table, sid) if sid else None
        key = self.bundle.get(("ngui/atlases/%s.prefab" % sprite["_atlas"]).lower()) if sprite else None
        texture = self._open(key).get(sprite["_sprite"]) if key else None
        return texture.read().image if texture else None

    def image(self, rid):
        """招募卡面；没有卡面的角色（みっしぃ、几个活动角色）把头像图放在同样大小的底上。"""
        from PIL import Image
        role = self.design.row("role", rid)
        info = self.design.row("role_model_info", role["_modelInfo"]) if role else None
        card = info and self._texture("sprite_JAPAN", info["_charGachaCard"])
        if card:
            return card.convert("RGB")
        icon = info and self._texture("sprite", info["_portrait256"])
        if not icon:
            return None
        left, top, right, _ = CARD
        icon = icon.convert("RGBA")
        icon = icon.crop(icon.getchannel("A").getbbox())                  # 头像在贴图里的位置和留白各不相同
        side = right - left
        scale = min(side / icon.width, side / icon.height)
        icon = icon.resize((round(icon.width * scale), round(icon.height * scale)), Image.LANCZOS)
        out = Image.new("RGB", (512, 512), (176, 196, 240))
        out.paste(icon, (left + (side - icon.width) // 2, top), icon)
        return out


def paint(images):
    """几张卡面 → 一张 420 x 128 的封面。"""
    from PIL import Image, ImageDraw, ImageFilter
    if len(images) == 1:                                              # 一个人不拉满：两边是同一张卡面的虚化
        canvas = images[0].crop(window(SIZE[0])).resize(SIZE, Image.LANCZOS).filter(ImageFilter.GaussianBlur(16))
        canvas.paste(images[0].crop(window(SIZE[0] // 2)).resize((SIZE[0] // 2, SIZE[1]), Image.LANCZOS), (SIZE[0] // 4, 0))
        return canvas
    canvas = Image.new("RGB", SIZE)
    spans = slices(len(images))
    for image, (left, right) in zip(images, spans):
        canvas.paste(image.crop(window(right - left)).resize((right - left, SIZE[1]), Image.LANCZOS), (left, 0))
    draw = ImageDraw.Draw(canvas)
    for left, _ in spans[1:]:
        draw.line((left, 0, left, SIZE[1]), fill=(255, 255, 255), width=2)
    return canvas


def paint_missing(chosen, cards, folder):
    """拼要拼的封面，存进 folder；一张卡面都取不到的组去掉。返回留下的 chosen。
    卡面没取齐（没给 --obb）而上次拼过的，用上次的，不拿缺人的盖掉。"""
    os.makedirs(folder, exist_ok=True)
    out, short = [], []
    for group, b in chosen:
        if "cast" in b:
            images = [i for i in map(cards.image, b["cast"]) if i]
            path = os.path.join(folder, b["file"])
            if len(images) < len(b["cast"]):
                short.append(group)
            if len(images) == len(b["cast"]) or images and not os.path.exists(path):
                paint(images).save(path + ".part", format="JPEG", quality=95)
                os.replace(path + ".part", path)
            elif not os.path.exists(path):
                continue
        out.append((group, b))
    if short:
        print("%d 个组的卡面没取齐（设备拷贝里没有的要用 --obb 从 OBB 取）：%s" % (len(short), short))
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


def next_version(versions, key, now):
    """包的新版本号：时间，但总比上一次登记的大——客户端只在版本变大时才重新下载，变小的话设备上留着旧包。versions 是 holder 的版本字典。"""
    before = dict(zip(versions["_keys"], versions["_values"])).get(key)
    return max(int(now), before["_version"] + 1 if before else 0)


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


def build(files, out, covers_dir, no_fetch=False, obb=None, tw_obb=None):
    sys.path.insert(0, ROOT)
    from server.data import Design
    from server.services import gacha_catalog
    with open(os.path.join(DATA, "gacha_wiki.json"), encoding="utf-8") as f:
        wiki = json.load(f)
    with open(os.path.join(DATA, "gacha_banners.json"), encoding="utf-8") as f:
        banners = json.load(f)
    design = Design()
    items = gacha_catalog.build(design, wiki, banners)
    chosen = plan(items, banners)
    template = sorted(glob.glob(os.path.join(files, "ngui", "atlases", "nguiatlases_gacha_3_*.unity3d")))[-1:]
    holder = holder_source(files)
    if not template or not os.path.exists(holder):
        raise FileNotFoundError("%s 里要有 ngui/atlases/nguiatlases_gacha_3_*.unity3d 和 holder/assetbundleHolder.unity3d" % files)
    chosen = paint_missing(chosen, Cards(design, holder, files, obb), covers_dir)
    paths = {b["file"]: os.path.join(covers_dir, b["file"]) for _, b in chosen}
    if not no_fetch:
        fetch([b for _, b in chosen if "url" in b], covers_dir)
    chinese = _sibling("covers_tc").extract(tw_obb, items, covers_dir) if tw_obb else {}
    atlas_dir = os.path.join(out, "ngui", "atlases")
    os.makedirs(atlas_dir, exist_ok=True)
    before = set(glob.glob(os.path.join(atlas_dir, "nguiatlases_gachacv_*.unity3d")))
    with open(holder, "rb") as f:
        holder_bytes = f.read()                                         # 输出可能就是覆盖目录，先读进内存
    versions = holder_tree(holder_bytes)["_assetBundleVersionSerializeDic"]
    registered, per, now = [], capacity(template[0]), time.time()
    for k in range(math.ceil(len(chosen) / per)):
        part = chosen[k * per:(k + 1) * per]
        images = [(cover_name(g), sheet(chinese.get(g) or paths[b["file"]])) for g, b in part]
        key = BUNDLE_KEY % (k + 1)
        version = next_version(versions, key, now)
        name = os.path.basename(key)[:-len(".unity3d")] + "_%d.unity3d" % version
        path = os.path.join(atlas_dir, name)
        make_bundle(template[0], path, "ngui/atlases/" + name, images)
        before.discard(path)
        registered.append({"key": key, "version": version, "size": math.ceil(os.path.getsize(path) / 1024), "prefabs": [cover_name(g) for g, _ in part]})
    os.makedirs(os.path.join(out, "holder"), exist_ok=True)
    patch_holder(holder_bytes, os.path.join(out, "holder", "assetbundleHolder.unity3d"), registered)
    for old in before:                                                  # 新的 holder 写好了才删上一次的包
        os.remove(old)
    os.makedirs(os.path.join(out, "design"), exist_ok=True)
    added = history.build(os.path.join(files, "design"), os.path.join(out, "design"), covers=sprite_rows(chosen))
    os.replace(os.path.join(out, "design", "gacha_box_JAPAN.json"), os.path.join(out, "gacha_box_JAPAN.json"))
    return chosen, added


def main():
    ap = argparse.ArgumentParser(description="历史卡池封面")
    ap.add_argument("--files", required=True, help="设备 files/ 目录的拷贝")
    ap.add_argument("--out", required=True)
    ap.add_argument("--covers", default=os.path.join(DATA, "covers"))
    ap.add_argument("--obb", help="日服 OBB：设备拷贝里没有的角色卡面从这里取")
    ap.add_argument("--tw-obb", help="台服 OBB：有繁中横幅的组用繁中的")
    ap.add_argument("--no-fetch", action="store_true", help="横幅不下载，用 --covers 里已有的")
    a = ap.parse_args()
    chosen, added = build(a.files, a.out, a.covers, a.no_fetch, a.obb, a.tw_obb)
    print("%d 个组配上了封面（共补 %d 个池）→ %s" % (len(chosen), len(added), a.out))


if __name__ == "__main__":
    main()
