# -*- coding: utf-8 -*-
"""抽卡界面图全量导出：ui_gacha_banner_*/sc*/oc* → webroot_fix + webroot_cn 的
ngui/atlases/banner/，并重建 data/banner/banner_version.txt（全部 bump 新版本，
强制客户端丢弃旧缓存重下）。

2026-10-16 晚第三版（用户："左边图片显示不全，右边图片太大，**把原图按框比例
缩小一点填进去**"）——**按框缩小 = 最终正解**：
- 客户端显示尺寸 = PNG 原生像素（MakePixelPerfect）。**框（设计窗口）尺寸才是
  PNG 该有的尺寸**，原画必须等比缩到框里，不能原尺寸硬塞（会裁）也不能紧裁
  （尺寸不一）。
- **框尺寸来源（实机截图量化，_tmp_measure_slots.py + 网格裁剪图）**：
  * 列表条目窗（banner）：v2（原画 490 宽）与 v3（原画 512 宽）两版实机截图里
    **可见美术宽度恒为 470px**（两侧被卡片窗裁掉）→ 窗 = **470x118**（条目
    pitch 122 - 4 间隙）。原画等比缩到 470x118 即"缩小一点"（~8%）。
  * 封面大图（sc/oc）：gacha 图集 UIAtlas 里 sc*/oc* 的 mSprites rect 全 =
    **(0,6,412,506)**（此前误判为"占位垃圾"——它其实是封面窗尺寸；③⁷² 之前
    无 web 图时走图集回退显示的正是这个尺寸=当时"契合"）。原画 512x512 等比
    缩到 **412x412** 居中放进 **412x506** 画布。
  * （banner 的 420x128 rect 与实测 470 不符——实测优先；sc 的 412x506 与
    实测吻合，采用。）
- ui_gacha_banner_null（打包图集 rect 420x128，无独立纹理）：rect 裁 + alpha
  内裁后等比缩到 470x118 居中。
- 版本表：原名值来自 webroot（只读），overlay 副本把全部 ui_gacha_* 名 bump 成
  NEW_VER——客户端 `LoadFromCacheOrDownload(url+"?v="+ver)` 是拿 URL+版本当
  cache key 的，不 bump 的话曾被缓存的（占位图）永远不会更新。

用法: uv run --with "UnityPy==1.25.4" python servers/export_gacha_banners.py
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import unitypy_fix  # noqa: F401  (UnityPy 1.25.4 双 bug 修复)
except Exception:
    pass
import UnityPy  # noqa: E402
from PIL import Image  # noqa: E402

STAGE = os.path.normpath(os.path.join(HERE, ".."))
ATL = os.path.join(STAGE, "webroot", "ngui", "atlases")
DESTS = [
    os.path.join(STAGE, "webroot_fix", "ngui", "atlases", "banner"),
    os.path.join(STAGE, "webroot_cn", "ngui", "atlases", "banner"),
]
NEW_VER = "20261016130000"
KEEP = ("ui_gacha_banner_", "ui_gacha_sc", "ui_gacha_oc")
# 在打包图集里的精灵（不是独立 Texture2D），单独列出处理
PACKED = {"ui_gacha_banner_null"}
# 框（设计窗口）尺寸——PNG 等比缩到这个尺寸保存：
#   banner 列表条目窗 = 470x118（两版实机截图可见宽恒 470 / 条目 pitch-间隙）
#   封面大图窗 = 412x506（gacha 图集 UIAtlas 的 sc*/oc* mSprites rect，四处一致）
BANNER_SLOT = (470, 118)
COVER_SLOT = (412, 506)


def fit_slot(img, slot):
    """等比缩小到能放进 slot（contain），居中贴到 slot 大小的透明画布上。

    只缩不放（原画比框小则原样居中）；宽高两轴独立算比例取小者 = 不变形。"""
    sw, sh = slot
    k = min(sw / img.size[0], sh / img.size[1])
    if k < 1.0:
        nw, nh = max(1, int(round(img.size[0] * k))), \
            max(1, int(round(img.size[1] * k)))
        img = img.resize((nw, nh), Image.LANCZOS)
    canvas = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    canvas.paste(img, ((sw - img.size[0]) // 2, (sh - img.size[1]) // 2))
    return canvas


def tex_of(o):
    """MonoBehaviour(UIAtlas) → 它的 Texture2D（经 material._MainTex）。"""
    try:
        m = o.read().material.read()
        for _, te in m.m_SavedProperties.m_TexEnvs:
            if te.m_Texture is not None:
                return te.m_Texture.read()
    except Exception:
        return None
    return None


def main():
    os.makedirs(DESTS[0], exist_ok=True)
    os.makedirs(DESTS[1], exist_ok=True)

    done = {}

    # ---- ① 独立纹理（banner_00~27/101~107/201~205、sc*、oc*）----
    for n in range(1, 30):
        p = os.path.join(ATL, "nguiatlases_atlases_gacha_%d.unity3d" % n)
        if not os.path.exists(p):
            continue
        try:
            env = UnityPy.load(p)
        except Exception as e:
            print("g%d 打开失败 %s" % (n, e))
            continue
        for obj in env.objects:
            if obj.type.name != "Texture2D":
                continue
            try:
                d = obj.read()
                nm = getattr(d, "m_Name", "") or ""
                if not nm.startswith(KEEP) or nm in done:
                    continue
                # 原画（banner=512x128 / sc·oc=512x512 整画布）→ 按框处理：
                # banner 等比缩小进 470x118；**封面直接拉伸铺满 412x506**
                # （用户："右边图片的上下区域又没填满了"——封面必须填满整框）。
                img = d.image.convert("RGBA")
                if nm.startswith("ui_gacha_sc") or nm.startswith("ui_gacha_oc"):
                    img = img.resize(COVER_SLOT, Image.LANCZOS)
                else:
                    img = fit_slot(img, BANNER_SLOT)
                for dd in DESTS:
                    img.save(os.path.join(dd, nm + ".png"))
                done[nm] = img.size
            except Exception as e:
                print("失败 %s: %s" % (obj, str(e)[:60]))

    # ---- ② 打包图集里的精灵（banner_null 等：rect 裁 + alpha 内裁）----
    for n in range(1, 30):
        p = os.path.join(ATL, "nguiatlases_atlases_gacha_%d.unity3d" % n)
        if not os.path.exists(p):
            continue
        try:
            env = UnityPy.load(p)
        except Exception:
            continue
        for o in env.objects:
            if o.type.name != "MonoBehaviour":
                continue
            try:
                d = o.read_typetree()
            except Exception:
                continue
            if not isinstance(d, dict) or "mSprites" not in d:
                continue
            for s in (d.get("mSprites") or []):
                nm = (s or {}).get("name") or ""
                if nm not in PACKED or nm in done:
                    continue
                tex = tex_of(o)
                if tex is None:
                    continue
                img = tex.image.convert("RGBA")
                x, y, w, h = (int(s["x"]), int(s["y"]),
                              int(s["width"]), int(s["height"]))
                crop = img.crop((x, y, x + w, y + h))
                bb = crop.split()[3].getbbox()
                if bb and bb != (0, 0) + crop.size:
                    crop = crop.crop(bb)
                # 等比缩到列表条目窗（470x118）居中——与独立 banner 同规格。
                crop = fit_slot(crop, BANNER_SLOT)
                for dd in DESTS:
                    crop.save(os.path.join(dd, nm + ".png"))
                done[nm] = crop.size

    print("共导出 %d 张 -> %s" % (len(done), DESTS[0]))
    bn = sum(1 for k in done if k.startswith("ui_gacha_banner"))
    sc = sum(1 for k in done if k.startswith("ui_gacha_sc"))
    oc = sum(1 for k in done if k.startswith("ui_gacha_oc"))
    print("banner %d / sc %d / oc %d" % (bn, sc, oc))

    # ---- ③ 清掉 overlay 里已不再是产物的 ui_gacha 垃圾（含旧占位/旧裁剪）----
    removed = []
    for d in DESTS:
        for f in os.listdir(d):
            base = f[:-4] if f.endswith(".png") else None
            if base and base.startswith("ui_gacha") and base not in done:
                os.remove(os.path.join(d, f))
                removed.append(base)
    if removed:
        print("清理旧文件 %d 个: %s" % (len(removed), removed[:10]))

    # ---- ④ 重建 banner_version.txt（原表 + 全部图名 → NEW_VER）----
    src_v = os.path.join(STAGE, "webroot", "data", "banner", "banner_version.txt")
    orig = json.load(open(src_v, encoding="utf-8"))
    for k in [k for k in orig if "gacha" in k]:
        if k in done:
            orig[k] = NEW_VER
        else:
            del orig[k]
    for k in done:
        orig[k] = NEW_VER
    for dd in (os.path.join(STAGE, "webroot_fix", "data", "banner"),
               os.path.join(STAGE, "webroot_cn", "data", "banner")):
        os.makedirs(dd, exist_ok=True)
        with open(os.path.join(dd, "banner_version.txt"), "w",
                  encoding="utf-8") as f:
            json.dump(orig, f, ensure_ascii=False, separators=(",", ":"))
    print("已写两份 banner_version.txt（%d 键，gacha 全部 bump %s）"
          % (len(orig), NEW_VER))
    return 0


if __name__ == "__main__":
    sys.exit(main())
