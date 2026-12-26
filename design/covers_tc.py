# -*- coding: utf-8 -*-
"""历史卡池的繁中横幅：台服客户端自带的活动招募横幅里，角色和池类型（概率提升 / BOX）与日服某个组相同的，裁出来当那个组的封面。
图上的日期、赠品张数是台服那一期的。台服包里有新旧两批横幅，编号相同、图不同，所以按包取，不按路径取。
输出 <covers>/tc_<组号>.jpg（420 x 128）；gacha_covers.py 用它做游戏里的封面，管理页切到繁中时显示它。图不进仓库。
"""
import glob
import os
import re

# 角色 → (图集包, 图)。概率提升池按 UP 角色，BOX 池按头奖
UP = {"新選組・リィン": ("gacha_2", "04"), "新選組・シャーリィ": ("gacha_3", "101"), "新選組・クロウ": ("gacha_3", "201"),
      "オーレリア・ルグィン": ("gacha_3", "204"), "パーティー・クロチルダ": ("gacha_3", "105"), "エマ・ミルスティン": ("gacha_2", "203"),
      "ギフト・ノエル": ("gacha_1", "104")}
BOX = {"Xmas・カンパネルラ": ("gacha_2", "02"), "ヨシュア・ブライト": ("gacha_2", "205"), "魔王・シグムント": ("gacha_1", "103"),
       "パーティー・ロイド": ("gacha_1", "05"), "パーティー・ランディ": ("gacha_2", "202")}


def file_name(group):
    return "tc_%d.jpg" % group


def plan(items):
    """{组号: (图集包, 图)}。items 是 services/gacha_catalog.build 的条目。"""
    out = {}
    for it in items:
        up, pool = it["up_names"], it["pool_names"]
        found = UP.get(up[0]) if len(up) == 1 else BOX.get(pool[0]) if not up and len(pool) == 1 else None
        if found:
            out[it["id"]] = found
    return out


def pictures(tw_obb, wanted):
    """{(图集包, 图): 裁好的图}"""
    import zipfile
    import UnityPy
    out = {}
    with zipfile.ZipFile(tw_obb) as z:
        for bundle in sorted({b for b, _ in wanted}):
            entry = next(n for n in z.namelist() if re.fullmatch(r"assets/ngui/atlases/nguiatlases_%s_\d+\.unity3d" % bundle, n))
            names = {"ui_gacha_banner_" + n: n for b, n in wanted if b == bundle}
            textures, places = {}, {}
            for obj in UnityPy.load(z.read(entry)).objects:
                if obj.type.name == "Texture2D" and obj.peek_name() in names:
                    textures[obj.peek_name()] = obj
                elif obj.type.name == "MonoBehaviour":
                    places.update({s["name"]: s for s in obj.read_typetree().get("mSprites", ())})
            for full, n in names.items():
                s = places[full]
                image = textures[full].read().image.convert("RGB")
                out[bundle, n] = image.crop((s["x"], s["y"], s["x"] + s["width"], s["y"] + s["height"]))
    return out


def extract(tw_obb, items, folder):
    """裁图存进 folder（先清掉以前裁的）→ {组号: 路径}"""
    chosen = plan(items)
    images = pictures(tw_obb, set(chosen.values()))
    os.makedirs(folder, exist_ok=True)
    for old in glob.glob(os.path.join(folder, "tc_*.jpg")):
        os.remove(old)
    out = {}
    for group, key in chosen.items():
        out[group] = os.path.join(folder, file_name(group))
        images[key].save(out[group], format="JPEG", quality=95)
    return out
