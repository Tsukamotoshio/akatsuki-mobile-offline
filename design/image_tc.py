# -*- coding: utf-8 -*-
"""繁中图片：把画着日文字的图换成官方繁中的那一套（只换客户端引用的图集，不改图）。

客户端按地区读图片表 sprite_JAPAN；台服的 sprite_ZHTW 里同一个编号指着繁中图。日服包自带一部分繁中图集（47 张教学图、一百多张招募角色卡），
只是表没指过去；其余的从台服 OBB 取整个资源包，改内部名（两边的包同名、内容不同，同名的包 Unity 不让同时加载）后登记进 holder。
换的只有内容对得上的：教学图、招募角色卡（名字画在图里）、PICKED 列的横幅。别的活动横幅和卡池海报两边办的活动不同，不换。

输出照设备 files/ 的结构（design/、holder/、ngui/atlases/），就是补丁服的覆盖目录。包和 holder 不进仓库。
用法：python tools/jp_mobile/design/image_tc.py --bundles <补全过文本的 design_bin_*.unity3d 所在目录> --holder <现在在用的 assetbundleHolder.unity3d>
        --tw-obb <台服 main.201.com.userjoy.brcm.obb> --out <输出目录>
重跑时先去掉上一次登记的。
"""
import argparse
import glob
import hashlib
import json
import math
import os
import re
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ATLASES = "ngui/atlases/"
OURS = ATLASES + "nguiatlases_tc_"
SETS = ("manual_ZHTW/", "gacha/card_ZHTW/")            # 整套换的目录（sprite_ZHTW 里的写法）
POSTER = re.compile(r"gacha/card_(?:JP|ZHTW)/ui_gacha_sc[56]\d\d_")     # 卡池海报：和角色卡同目录、两边编号相同，画的是各自当期的活动
# 日服横幅 → 内容相同的繁中横幅：フェスティバル、覚醒の道、巨大魔獣襲来、試練の道、地下城
PICKED = {"banner_JAPAN/ad_001": "banner_ZHTW/ad_001", "banner_JAPAN/ad_009": "banner/ad_009", "banner_JAPAN/ad_012": "banner_ZHTW/ad_012",
          "banner_JAPAN/ui_challenge_banner_10": "banner_ZHTW/ui_challenge_banner_10",
          "banner_JAPAN/ui_expedition_banner": "banner_ZHTW/ui_expedition_banner",
          "eventdungeon/mobile_ui_banner_00_jp": "eventdungeon/mobile_ui_banner_00_zh",
          "eventdungeon/mobile_ui_banner_02_jp": "eventdungeon/mobile_ui_banner_02_zh"}
# 卡池横幅：教学招募、各章通关招募、主角招募、三个属性招募两边是同一个池；日服 14–19 和 00 一样是「现在没有活动」。
PICKED |= {"gacha/banner_JP/ui_gacha_banner_%02d" % jp: "gacha/banner_ZHTW/ui_gacha_banner_%02d" % tc
           for jp, tc in [(0, 0), *((n, 0) for n in range(14, 20)), *((n, n) for n in range(20, 27)), (4, 3), (5, 203), (6, 202)]}
# 历史卡池的封面（gacha_covers.py，h 后面是组号）：同一个角色的概率提升池，十连都送这个角色的介紹信。画上去的日期和张数是台服的。
PICKED |= {"gacha/banner_JP/ui_gacha_banner_h30185": "gacha/banner_ZHTW/ui_gacha_banner_04",          # 新選組・リィン
           "gacha/banner_JP/ui_gacha_banner_h30195": "gacha/banner_ZHTW/ui_gacha_banner_105"}         # パーティー・クロチルダ


def _sibling(name):
    """同目录的脚本（不按包导入，原因见 mall_charge.py）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("image_tc_" + name, os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def prefab(atlas):
    return (ATLASES + atlas + ".prefab").lower()


def plan(japan, zhtw, exists):
    """→ (改过的 sprite_JAPAN 行, 用到的繁中图集, 找不到图的图集)。exists(图集) 说日服或台服的包里有没有它。"""
    official = {r["_id"]: r for r in zhtw}
    sprites = {r["_atlas"]: r["_sprite"] for r in zhtw}       # 图集里的图名多半和图集同名，占位横幅的不同
    rows, used, lost = [], set(), set()
    for r in japan:
        tc = official.get(r["_id"])
        if POSTER.match(r["_atlas"]):
            rows.append({**r, "_atlas": r["_atlas"].replace("card_ZHTW", "card_JP")})        # 以前整套换过去的换回来
            continue
        if r["_atlas"] in PICKED:
            atlas = PICKED[r["_atlas"]]
            new = {**r, "_atlas": atlas, "_sprite": sprites.get(atlas) or atlas.rsplit("/", 1)[1]}
        elif tc and tc["_atlas"].startswith(SETS):
            new = {**r, "_atlas": tc["_atlas"], "_sprite": tc["_sprite"]}
        elif r["_atlas"] in PICKED.values():          # 上一次换好的
            new = {**r, "_sprite": sprites.get(r["_atlas"]) or r["_sprite"]}
        else:
            rows.append(r)
            continue
        found = exists(new["_atlas"])
        (used if found else lost).add(new["_atlas"])
        rows.append(new if found else r)
    return rows, used, lost


def holder_tree(source):
    import UnityPy
    env = UnityPy.load(source)
    obj = next(o for o in env.objects if o.type.name == "MonoBehaviour")
    return env, obj, obj.read_typetree()


def drop_ours(tree):
    """去掉上一次登记的包和指向它们的路径。"""
    paths, versions = tree["_mappingPathSerializeDic"], tree["_assetBundleVersionSerializeDic"]
    for dic, mine in ((paths, lambda k, v: v.startswith(OURS)), (versions, lambda k, v: k.startswith(OURS))):
        keep = [(k, v) for k, v in zip(dic["_keys"], dic["_values"]) if not mine(k, v)]
        dic["_keys"], dic["_values"] = [k for k, _ in keep], [v for _, v in keep]


def rename(data, internal):
    """台服的包换一个内部名：CAB 名、贴图数据流的路径、包名。"""
    import UnityPy
    env = UnityPy.load(data)
    files, new = env.file.files, "CAB-" + hashlib.md5(internal.encode()).hexdigest()
    old = next(n for n in files if not n.endswith(".resS"))
    for obj in env.objects:
        if obj.type.name == "Texture2D":
            tree = obj.read_typetree()
            tree["m_StreamData"]["path"] = tree["m_StreamData"]["path"].replace(old, new)
            obj.save_typetree(tree)
        elif obj.type.name == "AssetBundle":
            tree = obj.read_typetree()
            tree["m_Name"] = tree["m_AssetBundleName"] = internal
            obj.save_typetree(tree)
    renamed = {n.replace(old, new): f for n, f in files.items()}
    for n, f in renamed.items():
        f.name = n
    files.clear()
    files.update(renamed)
    return env.file.save(packer="original")


def check(data, prefabs):
    """改完的包重新读一遍：要用的图集都在，贴图取得出来。"""
    import UnityPy
    env = UnityPy.load(data)
    inside = {k.lower() for o in env.objects if o.type.name == "AssetBundle" for k, _ in o.read().m_Container}
    lost = [p for p in prefabs if not any(k.endswith("/" + p.lower()) for k in inside)]
    if lost:
        raise ValueError("包里没有 %s" % lost)
    for obj in env.objects:
        if obj.type.name == "Texture2D":
            obj.read().image


def build(bundles, holder, tw_obb, out):
    with open(os.path.join(HERE, "schema.json"), encoding="utf-8") as f:
        schema = json.load(f)
    text = _sibling("text_tc")
    names = ("sprite_JAPAN", "sprite_ZHTW")
    for source in glob.glob(os.path.join(bundles, "design_bin_*.unity3d")):
        tables = text._tables(source, names, schema)
        if tables:
            break
    if set(tables) != set(names):
        raise FileNotFoundError("%s 的设计包里没有 %s" % (bundles, "、".join(names)))
    with open(holder, "rb") as f:
        env, obj, tree = holder_tree(f.read())
    before = {k: list(v) for k, v in tree["_assetBundleVersionSerializeDic"].items()}
    drop_ours(tree)
    mapping, versions = tree["_mappingPathSerializeDic"], tree["_assetBundleVersionSerializeDic"]
    have = {k.lower() for k in mapping["_keys"]}
    with zipfile.ZipFile(tw_obb) as z:
        _, _, tw = holder_tree(z.read("assets/holder/assetbundleHolder.unity3d"))
        theirs = {k.lower(): (k, v) for k, v in zip(tw["_mappingPathSerializeDic"]["_keys"], tw["_mappingPathSerializeDic"]["_values"])}
        rows, used, lost = plan(tables[names[0]], tables[names[1]], lambda a: prefab(a) in have or prefab(a) in theirs)
        need = {}
        for atlas in sorted(used):
            if prefab(atlas) not in have:
                path, bundle = theirs[prefab(atlas)]
                need.setdefault(bundle, []).append(path)
        made = []
        for bundle, paths in need.items():
            stem = os.path.basename(bundle)[:-len(".unity3d")]
            entry = next(n for n in z.namelist() if re.fullmatch(re.escape("assets/%s/%s" % (os.path.dirname(bundle), stem)) + r"_\d+\.unity3d", n))
            data = z.read(entry)
            key = OURS + stem.removeprefix("nguiatlases_") + ".unity3d"
            version = _sibling("gacha_covers").next_version(before, key, time.time())
            data = rename(data, "%s_%d.unity3d" % (key[:-len(".unity3d")], version))
            check(data, paths)
            made.append((key, version, data, paths))
    for key, version, data, paths in made:
        mapping["_keys"] += paths
        mapping["_values"] += [key] * len(paths)
        versions["_keys"].append(key)
        versions["_values"].append({"_version": version, "_checksum": 0, "_fileSize": math.ceil(len(data) / 1024)})
    obj.save_typetree(tree)
    holder_data = env.file.save(packer="original")
    for folder in ("design", "holder", ATLASES):
        os.makedirs(os.path.join(out, folder), exist_ok=True)
    for old in glob.glob(os.path.join(out, OURS + "*.unity3d")):
        os.remove(old)
    for key, version, data, _ in made:
        with open(os.path.join(out, "%s_%d.unity3d" % (key[:-len(".unity3d")], version)), "wb") as f:
            f.write(data)
    _sibling("pack").patch_bundle(source, os.path.join(out, "design", os.path.basename(source)), {names[0]: rows})
    with open(os.path.join(out, "holder", "assetbundleHolder.unity3d"), "wb") as f:
        f.write(holder_data)
    return used, lost, made


def main():
    ap = argparse.ArgumentParser(description="繁中图片")
    ap.add_argument("--bundles", required=True)
    ap.add_argument("--holder", required=True)
    ap.add_argument("--tw-obb", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    used, lost, made = build(a.bundles, a.holder, a.tw_obb, a.out)
    print("换成繁中图 %d 张，从台服搬了 %d 个包；没有繁中图、留着日文的 %d 张：%s" % (len(used), len(made), len(lost), "、".join(sorted(lost))))


if __name__ == "__main__":
    main()
