# -*- coding: utf-8 -*-
"""给繁中的静态点阵字体补字（patch_apk.py --lang zh 时调用）。

客户端的字体不是矢量字体，是 sharedassets0 里的三套点阵字库（NGUI UIFont：一张 2048×2048 的图集 + 字形表），按语言选一套：
static_font_zh（繁中，6 千字）、static_font_jp、static_font_cn。字库里没有的字直接不显示。繁中字库没有假名，也缺一部分汉字和符号，
玩家起的日文名、服务器下发的日文、补译用到的字都会缺。图集下方有空着的行，从日文、简中字库把字形连图搬过来，放到放满为止。

三套字号相同（30），基线差一两个像素，搬的时候按共有汉字的中心位置对齐。
"""
import struct
from statistics import median

UV_AT = 44                   # UIFont：头 32 + 材质 12，后面是 UV 矩形 16
SIZE_AT = 60                 # 接着是 mSize mBase mWidth mHeight mSpriteName mSaved
SIZE = 30                    # 三套共同的字号
GAP = 1                      # 字形之间留的空白，避免缩放时采样到旁边的字
CJK = range(0x3400, 0xA000)
JIS_LEVEL_2 = 0x989F         # Shift_JIS 里第二水准的起点


def read_font(raw):
    """UIFont 的原始数据 → (字形表在 raw 里的起点, 终点, {字: (x, y, 宽, 高, 左偏, 上偏, 步进, 通道, *字距)})。"""
    _, uv_y, _, _ = struct.unpack_from("<4f", raw, UV_AT)
    size, _, width, height, n = struct.unpack_from("<5i", raw, SIZE_AT)
    start = pos = SIZE_AT + 20 + n + (-n % 4)
    count = struct.unpack_from("<i", raw, pos)[0]
    pos += 4
    down = -round(uv_y * height)         # 日文字库的图整体往下挪了 129 像素，靠 UV 矩形补回来
    glyphs = {}
    for _ in range(count):
        index, *rest, kerning = struct.unpack_from("<10i", raw, pos)
        pos += 40
        rest[1] += down
        glyphs[index] = (*rest, *struct.unpack_from("<%di" % kerning, raw, pos))
        pos += 4 * kerning
    return (size, width, height), start, pos, glyphs


def write_glyphs(glyphs):
    out = [struct.pack("<i", len(glyphs))]
    for index, g in glyphs.items():
        out.append(struct.pack("<10i", index, *g[:8], len(g) - 8) + struct.pack("<%di" % (len(g) - 8), *g[8:]))
    return b"".join(out)


def order(index):
    """放不下时先放谁：假名和符号、日文常用汉字（JIS 第一水准）、繁体字（Big5）、其余。"""
    if index not in CJK:
        return 0, index
    c = chr(index)
    jis = int.from_bytes(c.encode("shift_jis", "ignore"), "big")
    big5 = int.from_bytes(c.encode("big5", "ignore"), "big")
    if 0 < jis < JIS_LEVEL_2:
        return 1, jis
    return (2, big5) if big5 else (3, index)


def shift(dst, src):
    """src 的字搬进 dst 后左偏、上偏要加多少：共有汉字中心位置之差的中位数。"""
    common = [c for c in dst if c in src and c in CJK]
    if not common:
        return 0, 0
    return tuple(round(median(dst[c][o] + dst[c][s] / 2 - src[c][o] - src[c][s] / 2 for c in common))
                 for o, s in ((4, 2), (5, 3)))


def extend(glyphs, pixels, width, sources):
    """glyphs 补上 sources 里有而自己没有的字。pixels 是从上到下的单通道图（bytearray，就地改）；sources 是 [(字形表, 图)]，靠前的优先。
    返回补了的字（按放的先后）。"""
    height = len(pixels) // width
    x, y, row = 0, max(g[1] + g[3] for g in glyphs.values()) + GAP, 0
    added = []
    todo = {}
    for glyphs2, pixels2 in sources:
        move = shift(glyphs, glyphs2)
        for c, g in glyphs2.items():
            if c > 32 and c not in glyphs:
                todo.setdefault(c, (g, pixels2, move))
    for c in sorted(todo, key=order):
        (gx, gy, w, h, ox, oy, advance, channel, *_), pixels2, (dx, dy) = todo[c]
        if x + w > width:
            x, y, row = 0, y + row + GAP, 0
        if y + h > height:
            break
        for line in range(h):
            at = (gy + line) * width + gx
            to = (y + line) * width + x
            pixels[to:to + w] = pixels2[at:at + w]
        glyphs[c] = (x, y, w, h, ox + dx, oy + dy, advance, channel)
        added.append(c)
        x, row = x + w + GAP, max(row, h)
    return added


def flip(data, width):
    """Unity 的贴图从下往上存，字形表从上往下数。"""
    return bytearray(b"".join(data[i:i + width] for i in range(len(data) - width, -1, -width)))


def patch(env):
    """在 sharedassets0 里就地给 static_font_zh 补字，返回补了的字。"""
    objects = {o.path_id: o for o in env.objects}
    owners = {o.read().m_Name: o.path_id for o in env.objects if o.type.name == "GameObject"}
    fonts = {}
    for obj in env.objects:
        if obj.type.name != "MonoBehaviour":
            continue
        raw = obj.get_raw_data()
        owner = struct.unpack_from("<q", raw, 4)[0]
        for lang in ("zh", "jp", "cn"):
            if owner == owners.get("static_font_" + lang) and len(raw) > 10000:
                material = objects[struct.unpack_from("<q", raw, 36)[0]].read()
                texture = objects[dict(material.m_SavedProperties.m_TexEnvs)["_MainTex"].m_Texture.m_PathID]
                head, start, end, glyphs = read_font(raw)
                image = bytes(texture.read().image_data)
                if head[0] != SIZE or len(image) != head[1] * head[2]:
                    raise SystemExit("字库 %s 的字号或图集格式和预期不符：%s，%d 字节" % (lang, head, len(image)))
                fonts[lang] = obj, raw, start, end, glyphs, texture, image, head[1]
    if len(fonts) != 3:
        raise SystemExit("sharedassets0 里的点阵字库不是预期的三套：%s" % sorted(fonts))
    obj, raw, start, end, glyphs, texture, image, width = fonts["zh"]
    pixels = flip(image, width)
    added = extend(glyphs, pixels, width, [(f[4], flip(f[6], f[7])) for f in (fonts["jp"], fonts["cn"])])
    data = texture.get_raw_data()
    if data.count(image) != 1:
        raise SystemExit("繁中字库的图集不在 sharedassets0 里")
    texture.set_raw_data(data.replace(image, bytes(flip(pixels, width))))
    obj.set_raw_data(raw[:start] + write_glyphs(glyphs) + raw[end:])
    return added
