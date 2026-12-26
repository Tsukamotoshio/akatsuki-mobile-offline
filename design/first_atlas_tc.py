# -*- coding: utf-8 -*-
"""安装后第一次启动时的界面文字图集换成繁中（patch_apk --embed 用）。

客户端还没下载过资源时，文字图集取自带的 Resources「PreAtlas/main_text」（日文），下载完也不换，
要重开游戏才用上同在 OBB 里的 ui_text_zh。这里把自带的那份换成繁中图集的内容。
"""
import os
import zipfile

import UnityPy

NAME = "preatlas/main_text"
DATA = "assets/bin/Data/"
BUNDLE = "assets/ngui/atlases/nguiatlases_atlases_ui_text_zh_"
MATERIAL = 32       # UIAtlas 开头：GameObject、enabled、脚本、名字（空）、材质（这里开始）
SPRITES = 44        # 后面是精灵表，不含引用


def only(items, what):
    items = list(items)
    if len(items) != 1:
        raise SystemExit("%s 应只有一个，实际 %d 个" % (what, len(items)))
    return items[0]


def one(env, kind):
    return only((o for o in env.objects if o.type.name == kind), kind)


def swap_sprites(old, new):
    """精灵表换成 new 的，引用留 old 的。"""
    if len(new) <= SPRITES or any(raw[MATERIAL - 4:MATERIAL] != bytes(4) for raw in (old, new)):
        raise SystemExit("UIAtlas 的结构和预期不符")
    return old[:SPRITES] + new[SPRITES:]


def build(data_dir, obb_path):
    """data_dir 是解开的 APK 里的 assets/bin/Data → {OBB 里的路径: 换过的内容}"""
    with zipfile.ZipFile(obb_path) as obb, open(os.path.join(data_dir, "globalgamemanagers"), "rb") as f:
        return replace(UnityPy.load(f.read()), obb)


def replace(main, obb):
    def follow(env, file_id):
        path = DATA + env.file.externals[file_id - 1].path
        return path, UnityPy.load(obb.read(path))

    refs = one(main, "ResourceManager").read_typetree()["m_Container"]
    atlas_path, atlas = follow(main, only((ref for name, ref in refs if name == NAME), NAME)["m_FileID"])
    sprites = one(atlas, "MonoBehaviour")
    raw = sprites.get_raw_data()
    _, material = follow(atlas, int.from_bytes(raw[MATERIAL:MATERIAL + 4], "little"))
    slots = dict(one(material, "Material").read_typetree()["m_SavedProperties"]["m_TexEnvs"])
    tex_path, texture = follow(material, slots["_MainTex"]["m_Texture"]["m_FileID"])

    new = UnityPy.load(obb.read(only((n for n in obb.namelist() if n.startswith(BUNDLE)), BUNDLE)))
    sprites.set_raw_data(swap_sprites(raw, one(new, "MonoBehaviour").get_raw_data()))

    new_tex, old_tex = one(new, "Texture2D").read(), one(texture, "Texture2D")
    tree, pixels = old_tex.read_typetree(), new_tex.get_image_data()
    if (new_tex.m_Width, new_tex.m_Height, new_tex.m_TextureFormat, len(pixels)) != (
            tree["m_Width"], tree["m_Height"], tree["m_TextureFormat"], len(tree["image data"])):
        raise SystemExit("繁中文字图集和自带的大小或格式不同")
    tree["image data"] = pixels
    old_tex.save_typetree(tree)
    return {atlas_path: atlas.file.save(), tex_path: texture.file.save()}
