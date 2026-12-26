"""PC 版的剧情图（背景、插图）、角色立绘和曲子 → 手游格式的包，给 pc_story.py 用。

图：手游的 single_atlases 包里一张图一个预制件（图集脚本 + 材质 + 贴图）。拿手游的一个包当模板，换掉名字、贴图和图块位置，多余的删掉。
立绘：两边都是一张图集加半身、头像两个预制件（各带一个表情子节点），图块坐标一样。手游的图集补成正方形、颜色不预乘，透明度另存一张贴图。
  拿手游的一套当模板，换掉名字、贴图、图块和各节点的位置大小，一个角色一个包。
曲子：两边都是 Vorbis，PC 是 ogg 文件，手游是 FSB5。只换封装、不重新编码：FSB5 不存码表，只存码表的 crc32，由 FMOD 从内置的表里找；
  码表不在 FMOD 表里的曲子放不出来，所以做完用 FMOD 解码一遍，和 ogg 直接解码的长度对上才算数。
"""
import glob
import hashlib
import os
import struct
import zipfile
import zlib

from design.gacha_covers import _rename_cab

IMAGE_KEY = "ngui/atlases/nguiatlases_single_atlases_pc.unity3d"
IMAGE_DIR = "ngui/atlases/single_atlases/"
MUSIC_KEY = "audio/bgm/audiobgm_pc_"
BUST_KEY = "ngui/atlases/nguiatlases_character_bust_pc_"
BUST_DIR = "ngui/atlases/character_bust/"
SAME = 8                                                                   # 人像平均差这么多以内算同一张
BUST_PARTS = ("avg", "half", "head")                                        # 图集、半身、头像
IMAGE_TEMPLATE = "assets/ngui/atlases/nguiatlases_single_atlases_4_"
MUSIC_TEMPLATE = "assets/audio/bgm/audiobgm_ed6323_"
BUST_TEMPLATE, BUST_MODEL = "assets/ngui/atlases/nguiatlases_character_bust_oc001_", "oc001_01"


def cab(name):
    return "CAB-" + hashlib.md5(name.encode()).hexdigest()


def trim(env, keep, name):
    """包里只留 keep = {资源编号: 资源路径} 和它们用到的东西（共用的着色器、脚本一直留着），容器改成 keep，包名改成 name。"""
    asset = next(f for f in env.file.files.values() if hasattr(f, "objects"))
    bundle_obj = next(o for o in env.objects if o.type.name == "AssetBundle")
    tree = bundle_obj.read_typetree()
    needed = set().union(*(reach(asset, i) for i in keep))
    for i, o in list(asset.objects.items()):
        if i not in needed and o.type.name not in ("AssetBundle", "Shader", "MonoScript"):
            del asset.objects[i]
    shared = [i for i, o in asset.objects.items() if o.type.name in ("Shader", "MonoScript")]
    tree["m_PreloadTable"], tree["m_Container"] = [], []
    for i, path in keep.items():
        mine = sorted(reach(asset, i) | set(shared))
        info = {"preloadIndex": len(tree["m_PreloadTable"]), "preloadSize": len(mine), "asset": {"m_FileID": 0, "m_PathID": i}}
        tree["m_PreloadTable"] += [{"m_FileID": 0, "m_PathID": p} for p in mine]
        tree["m_Container"].append((path, info))
    tree["m_Container"].sort(key=lambda c: c[0])
    tree["m_Name"] = tree["m_AssetBundleName"] = name
    bundle_obj.save_typetree(tree)


def pointers(tree):
    """一个对象里指向同一个文件的所有编号。"""
    if isinstance(tree, dict):
        if tree.get("m_FileID") == 0 and tree.get("m_PathID"):
            yield tree["m_PathID"]
        for v in tree.values():
            yield from pointers(v)
    elif isinstance(tree, (list, tuple)):
        for v in tree:
            yield from pointers(v)


def reach(asset, start):
    """从一个对象出发用得到的所有对象。"""
    seen, todo = set(), [start]
    while todo:
        i = todo.pop()
        if i not in seen and i in asset.objects:
            seen.add(i)
            todo += pointers(asset.objects[i].read_typetree())
    return seen


def newest(obb, cache, prefix):
    """手游的包：下载缓存里有就用缓存的，没有用 OBB 里的。"""
    found = sorted(glob.glob(os.path.join(cache, prefix[len("assets/"):] + "[0-9]*.unity3d"))) if cache else []
    if found:
        with open(found[-1], "rb") as f:
            return f.read()
    with zipfile.ZipFile(obb) as z:
        return z.read(max(n for n in z.namelist() if n.startswith(prefix)))


def pc_images(folder, names):
    """{图名: (整张贴图, 图块位置)}"""
    import UnityPy
    out = {}
    for path in sorted(glob.glob(os.path.join(folder, "ngui", "atlases", "nguiatlases_atlases_single_atlases_*.unity3d"))):
        objects = UnityPy.load(path).objects
        textures = {o.peek_name(): o for o in objects if o.type.name == "Texture2D"}
        if not set(textures) & set(names):
            continue
        for o in objects:
            if o.type.name == "MonoBehaviour":
                for s in o.read_typetree().get("mSprites", ()):
                    if s["name"] in names and s["name"] in textures:
                        out[s["name"]] = (textures[s["name"]].read().image.convert("RGBA"), s)
    if set(names) - set(out):
        raise SystemExit("PC 版没有这些图：%s" % sorted(set(names) - set(out)))
    return out


def image_bundle(template, out_path, images):
    import UnityPy
    env = UnityPy.load(template)
    by_id = {o.path_id: o for o in env.objects}
    roots = [o for o in env.objects if o.type.name == "GameObject"]
    if len(roots) < len(images):
        raise ValueError("模板图集包只有 %d 张图" % len(roots))
    keep = {}
    for root, (name, (image, sprite)) in zip(roots, sorted(images.items())):
        go = root.read_typetree()
        go["m_Name"] = name
        root.save_typetree(go)
        atlas = next(by_id[i] for i in pointers(go["m_Component"]) if by_id[i].type.name == "MonoBehaviour")
        tree = atlas.read_typetree()
        tree["mSprites"] = [{**tree["mSprites"][0], **{k: v for k, v in sprite.items() if k in tree["mSprites"][0]}}]
        atlas.save_typetree(tree)
        material = by_id[tree["material"]["m_PathID"]]
        look = material.read_typetree()
        look["m_Name"] = name
        material.save_typetree(look)
        texture = by_id[dict(look["m_SavedProperties"]["m_TexEnvs"])["_MainTex"]["m_Texture"]["m_PathID"]]
        tex = texture.read()
        tex.m_Name = name
        tex.set_image(image)
        tex.save()
        keep[root.path_id] = "assets/game/%s%s.prefab" % (IMAGE_DIR, name)
    trim(env, keep, os.path.basename(out_path))
    _rename_cab(env, cab(os.path.basename(out_path)))
    with open(out_path, "wb") as f:
        f.write(env.file.save(packer="original"))
    got = {o.peek_name(): (o.read().m_Width, o.read().m_Height) for o in UnityPy.load(out_path).objects if o.type.name == "Texture2D"}
    if got != {n: i.size for n, (i, _) in images.items()}:
        raise ValueError("读回来的图不对：%s" % got)


def bust_nodes(env, folder):
    """一套立绘的各个节点：{"avg" / "half" / "head" / "half face" / "head face": {"GameObject" / "Transform" / "MonoBehaviour": 对象}}"""
    by_id = {o.path_id: o for o in env.objects}

    def node(o):
        return {"GameObject": o, **{by_id[i].type.name: by_id[i] for i in pointers([c["component"] if isinstance(c, dict) else c[1] for c in o.read_typetree()["m_Component"]])}}
    roots = {o.read_typetree()["m_Name"]: o for o in env.objects if o.type.name == "GameObject"}
    out = {}
    for part in BUST_PARTS:
        out[part] = node(roots["%s_%s" % (folder, part)])
        for child in out[part]["Transform"].read_typetree()["m_Children"]:
            out[part + " face"] = node(by_id[by_id[child["m_PathID"]].read_typetree()["m_GameObject"]["m_PathID"]])
    return out, by_id


def plain(image):
    """颜色预乘过透明度的图 → 普通的 RGBA。"""
    from PIL import Image
    return Image.frombytes("RGBa", image.size, image.tobytes()).convert("RGBA")


def square(image):
    """PC 的图集 → 手游的两张：补成正方形、还原预乘的颜色、透明处铺上旁边的颜色（缩放时边缘不发黑）；透明度单独一张。"""
    from PIL import Image, ImageFilter
    side = max(image.size)
    full = Image.new("RGBA", (side, side))
    full.paste(image, (0, 0))
    out, alpha = plain(full), full.getchannel("A")
    for radius in (2, 8):
        out = Image.composite(out, plain(full.filter(ImageFilter.GaussianBlur(radius))), out.getchannel("A").point(lambda v: 255 if v else 0))
    out.putalpha(alpha)
    return out, Image.merge("RGBA", (alpha,) * 4)


def bust_atlas(env, folder):
    return bust_nodes(env, folder)[0]["avg"]["MonoBehaviour"].read_typetree()


def bust_half(env, folder):
    """半身图。"""
    atlas, by_id = bust_atlas(env, folder), {o.path_id: o for o in env.objects}
    half = next(s for s in atlas["mSprites"] if s["name"] == folder + "_half")
    slots = dict((k if isinstance(k, str) else k["name"], v) for k, v in by_id[atlas["material"]["m_PathID"]].read_typetree()["m_SavedProperties"]["m_TexEnvs"])
    image = by_id[slots["_MainTex"]["m_Texture"]["m_PathID"]].read().image.convert("RGBA")
    if "_AlphaTex" not in slots:
        image = plain(image)
    return image.crop((half["x"], half["y"], half["x"] + half["width"], half["y"] + half["height"]))


def same_picture(a, b):
    """不透明的部分平均差多少（0–255）：两边压缩方式不同，同一张图也差几个数。"""
    from PIL import Image, ImageChops, ImageStat
    if a.size != b.size:
        return False
    one, two = (Image.composite(i.convert("RGB"), Image.new("RGB", i.size), b.getchannel("A").point(lambda v: 255 if v > 250 else 0)) for i in (a, b))
    return max(ImageStat.Stat(ImageChops.difference(one, two)).mean) < SAME


def richer_busts(pc, obb, cache, used):
    """used = {立绘目录: 要用的表情图块}。手游的图集缺、PC 的有，并且人像是同一张的目录。"""
    import UnityPy
    out = []
    for folder, names in sorted(used.items()):
        who = folder.split("_")[0]
        path = os.path.join(pc, "ngui", "atlases", "nguiatlases_character_bust_%s.unity3d" % who)
        ours = UnityPy.load(newest(obb, cache, "assets/ngui/atlases/nguiatlases_character_bust_%s_" % who))
        mine = {s["name"] for s in bust_atlas(ours, folder)["mSprites"]}
        if names - mine and os.path.exists(path):
            theirs = UnityPy.load(path)
            more = {s["name"] for s in bust_atlas(theirs, folder)["mSprites"]}
            if names & more - mine and mine <= more and same_picture(bust_half(theirs, folder), bust_half(ours, folder)):
                out.append(folder)
    return out


def bust_bundle(template, out_path, folder, source):
    """source = PC 的立绘包。"""
    import UnityPy
    env, pc = UnityPy.load(template), UnityPy.load(source)
    new, old = bust_nodes(env, BUST_MODEL), bust_nodes(pc, folder)
    if set(new[0]) != set(old[0]):
        raise ValueError("%s 的立绘节点和手游的不一样：%s" % (folder, sorted(old[0])))
    keep = {}
    for part, node in new[0].items():
        for kind, o in node.items():
            mine, theirs = o.read_typetree(), old[0][part][kind].read_typetree()
            links = [k for k, v in mine.items() if any(pointers({k: v})) or k in ("m_Component", "m_Script", "m_Children")]
            mine.update({k: v for k, v in theirs.items() if k in mine and k not in links and not (isinstance(v, dict) and "m_PathID" in v)})
            if "mSprites" in mine:
                mine["mSprites"] = [{k: s[k] for k in mine["mSprites"][0]} for s in theirs["mSprites"]]
            o.save_typetree(mine)
        if " " not in part:
            keep[node["GameObject"].path_id] = "assets/game/%s%s/%s_%s.prefab" % (BUST_DIR, folder, folder, part)
    name = "%s_avg" % folder
    material = new[1][new[0]["avg"]["MonoBehaviour"].read_typetree()["material"]["m_PathID"]]
    look = material.read_typetree()
    look["m_Name"] = name
    material.save_typetree(look)
    image = next(o for o in pc.objects if o.type.name == "Texture2D" and o.peek_name() == name).read().image.convert("RGBA")
    textures = dict(look["m_SavedProperties"]["m_TexEnvs"])
    for slot, title, picture in zip(("_MainTex", "_AlphaTex"), (name, name + "_alpha"), square(image)):
        tex = new[1][textures[slot]["m_Texture"]["m_PathID"]].read()
        tex.m_Name = title
        tex.set_image(picture)
        tex.save()
    trim(env, keep, os.path.basename(out_path))
    _rename_cab(env, cab(os.path.basename(out_path)))
    with open(out_path, "wb") as f:
        f.write(env.file.save(packer="original"))
    bust_nodes(UnityPy.load(out_path), folder)


def ogg_packets(data):
    """ogg → (各个包, 总采样数)"""
    packets, part, at, samples = [], b"", 0, 0
    while at < len(data):
        if data[at:at + 4] != b"OggS":
            raise ValueError("不是 ogg")
        samples = struct.unpack_from("<q", data, at + 6)[0]
        count = data[at + 26]
        body = at + 27 + count
        for size in data[at + 27:body]:
            part += data[body:body + size]
            body += size
            if size < 255:
                packets.append(part)
                part = b""
        at = body
    return packets, samples


FREQUENCY = {8000: 1, 11000: 2, 11025: 3, 16000: 4, 22050: 5, 24000: 6, 32000: 7, 44100: 8, 48000: 9}


def fsb5(ogg):
    """ogg → (FSB5, 声道数, 采样率, 总采样数)。样本头：1 位有附加块、4 位采样率、2 位声道、27 位位置、30 位采样数；
    附加块 11 = 码表 crc32 + 跳转表（这里留空，从头放、循环放不需要）；数据 = 每个音频包前面 2 字节长度。"""
    packets, samples = ogg_packets(ogg)
    channels, rate = packets[0][11], struct.unpack_from("<I", packets[0], 12)[0]
    if channels not in (1, 2):
        raise ValueError("%d 声道的曲子没有处理" % channels)
    data = b"".join(struct.pack("<H", len(p)) + p for p in packets[3:])
    data += b"\0" * (-len(data) % 32)
    head = struct.pack("<Q", 1 | FREQUENCY[rate] << 1 | (channels - 1) << 5 | samples << 34)
    head += struct.pack("<I", 11 << 25 | 8 << 1) + struct.pack("<II", zlib.crc32(packets[2]), 0)
    head += b"\0" * (-(60 + len(head)) % 32)
    out = b"FSB5" + struct.pack("<6I", 1, 1, len(head), 0, len(data), 15) + struct.pack("<II", 1, 0) + hashlib.md5(data).digest() + b"\0" * 8
    return out + head + data, channels, rate, samples


def music_bundle(template, out_path, name, ogg):
    import UnityPy
    from UnityPy.streams import EndianBinaryWriter
    bank, channels, rate, samples = fsb5(ogg)
    env = UnityPy.load(template)
    clip = next(o for o in env.objects if o.type.name == "AudioClip")
    inner = cab(os.path.basename(out_path))
    tree = clip.read_typetree()
    tree.update(m_Name=name, m_Channels=channels, m_Frequency=rate, m_Length=samples / rate,
                m_Resource={"m_Source": "archive:/%s/%s.resource" % (inner, inner), "m_Offset": 0, "m_Size": len(bank)})
    clip.save_typetree(tree)
    trim(env, {clip.path_id: "assets/game/audio/bgm/%s.ogg" % name}, os.path.basename(out_path))
    files = env.file.files
    resource = next(f for n, f in files.items() if n.endswith(".resource"))
    fresh = EndianBinaryWriter(bank)
    fresh.flags = resource.flags
    asset = next(f for f in files.values() if hasattr(f, "objects"))
    asset.name = inner
    files.clear()
    files.update({inner: asset, inner + ".resource": fresh})
    with open(out_path, "wb") as f:
        f.write(env.file.save(packer="original"))
    check_music(out_path, name, samples)


def check_music(path, name, samples):
    """用 FMOD 把做好的包解码一遍：码表找不到会在这里报错，不要等到游戏里没有声音。"""
    import io
    import wave
    import UnityPy
    clip = next(o for o in UnityPy.load(path).objects if o.type.name == "AudioClip").read()
    (wav,) = clip.samples.values()
    with wave.open(io.BytesIO(wav)) as w:
        if clip.m_Name != name or w.getnframes() != samples:
            raise ValueError("%s：读回来是 %s，%d 个采样，应该是 %d" % (path, clip.m_Name, w.getnframes(), samples))


def pc_song(folder, name):
    import UnityPy
    path = os.path.join(folder, "audio", "bgm", "audiobgm_%s.unity3d" % name)
    return bytes(next(o for o in UnityPy.load(path).objects if o.type.name == "AudioClip").read().m_AudioData)


def build(pc, obb, cache, out, images, songs, busts):
    """images = 图名，songs = 曲名（不带扩展名），busts = 立绘的目录名。返回 {包: [资源路径]}。"""
    entries = {}
    if images:
        path = os.path.join(out, IMAGE_KEY)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        image_bundle(newest(obb, cache, IMAGE_TEMPLATE), path, pc_images(pc, images))
        entries[IMAGE_KEY] = [IMAGE_DIR + n + ".prefab" for n in images]
    for name in busts:
        key = "%s%s.unity3d" % (BUST_KEY, name)
        path = os.path.join(out, key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        bust_bundle(newest(obb, cache, BUST_TEMPLATE), path, name, os.path.join(pc, "ngui", "atlases", "nguiatlases_character_bust_%s.unity3d" % name.split("_")[0]))
        entries[key] = ["%s%s/%s_%s.prefab" % (BUST_DIR, name, name, part) for part in BUST_PARTS]
    for name in songs:
        key = "%s%s.unity3d" % (MUSIC_KEY, name)
        path = os.path.join(out, key)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        music_bundle(newest(obb, cache, MUSIC_TEMPLATE), path, name, pc_song(pc, name))
        entries[key] = ["audio/bgm/%s.ogg" % name]
    return entries
