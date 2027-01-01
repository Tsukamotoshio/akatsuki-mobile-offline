"""手游设计表写回：JSON 行 → 设计表二进制（export.py 的反过程），再塞回 design_bin_*.unity3d 里同名的 TextAsset。

用来给客户端补设计行（历史卡池等）：补在 `<表>_JAPAN` 这张叠加表里，客户端把它和基础表合并读（和服务器的 data.Design 同一个合并顺序）。
格式和 export.py 一致：4 字节时间戳 + u32 行数 + 各行字段；schema.json 给字段顺序和类型。
需要 UnityPy==1.25.4（只在打包时用）。
"""
import gc
import glob
import json
import os
import struct

HERE = os.path.dirname(os.path.abspath(__file__))


def write_table(rows, fields, stamp=b"\0\0\0\0"):
    out = [stamp, struct.pack("<I", len(rows))]
    for row in rows:
        for name, code, n in fields:
            vals = row[name] if n else [row[name]]
            if n and len(vals) != n:
                raise ValueError("%s 要 %d 个值" % (name, n))
            for v in vals:
                if code == "s":
                    data = str(v).encode("utf-8")
                    out.append(struct.pack("<H", len(data)) + data)
                else:
                    out.append(struct.pack("<" + code, v))
    return b"".join(out)


def script(asset):
    """TextAsset 的原始字节。"""
    return asset.m_Script.encode("utf-8", "surrogateescape") if isinstance(asset.m_Script, str) else bytes(asset.m_Script)


def code(data):
    """文本类的设计文件存的时候每个字节取反、整个倒过来。编码和解码是同一个操作。"""
    return bytes(255 - b for b in data)[::-1]


def patch_bundle(src, dst, tables):
    """tables = {表名: 行列表，或者现成的字节}：把这些表整张换掉，其余原样；dst 写出新的设计包。"""
    import UnityPy
    with open(os.path.join(HERE, "schema.json"), encoding="utf-8") as f:
        schema = json.load(f)
    env = UnityPy.load(src)
    done = set()
    for obj in env.objects:
        if obj.type.name != "TextAsset":
            continue
        asset = obj.read()
        if asset.m_Name in tables:
            new = tables[asset.m_Name]
            raw = new if isinstance(new, bytes) else write_table(new, schema[asset.m_Name], script(asset)[:4])
            asset.m_Script = raw.decode("utf-8", "surrogateescape")
            asset.save()
            done.add(asset.m_Name)
    if done != set(tables):
        raise ValueError("设计包里没有这些表：%s" % sorted(set(tables) - done))
    with open(dst, "wb") as f:
        f.write(env.file.save(packer="original"))


def replace_bundle(src, dst, tables):
    """patch_bundle，dst 可以就是 src。"""
    gc.collect()                                   # UnityPy 还开着源文件时 Windows 换不了
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    patch_bundle(src, dst + ".new", tables)
    gc.collect()
    os.replace(dst + ".new", dst)


def edit_tables(bundle_dir, out_dir, names, change):
    """在 bundle_dir 的设计包里找到这几张表，用 change(各表的行…) 原地改，有这些表的包写到 out_dir（可以是同一个目录）。返回 change 的返回值。"""
    import UnityPy
    from design import export
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.json"), encoding="utf-8") as f:
        schema = json.load(f)
    found = {}                                     # 包 → {表: 行}
    for path in sorted(glob.glob(os.path.join(bundle_dir, "design_bin_*.unity3d"))):
        for o in UnityPy.load(path).objects:
            name = o.read().m_Name if o.type.name == "TextAsset" else None
            if name in names:
                found.setdefault(path, {})[name] = export.read_table(script(o.read()), schema[name])
    rows = {name: r for tables in found.values() for name, r in tables.items()}
    if missing := set(names) - set(rows):
        raise FileNotFoundError("%s 里没有 %s" % (bundle_dir, sorted(missing)))
    changed = change(*(rows[name] for name in names))
    o = None
    for path, tables in found.items():
        replace_bundle(path, os.path.join(out_dir, os.path.basename(path)), tables)
    return changed
