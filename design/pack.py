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


def patch_bundle(src, dst, tables):
    """tables = {表名: 行列表}：把这些表整张换成给的行，其余原样；dst 写出新的设计包。"""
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
            old = asset.m_Script
            raw = old.encode("utf-8", "surrogateescape") if isinstance(old, str) else bytes(old)
            asset.m_Script = write_table(tables[asset.m_Name], schema[asset.m_Name], raw[:4]).decode("utf-8", "surrogateescape")
            asset.save()
            done.add(asset.m_Name)
    if done != set(tables):
        raise ValueError("设计包里没有这些表：%s" % sorted(set(tables) - done))
    with open(dst, "wb") as f:
        f.write(env.file.save(packer="original"))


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
                script = o.read().m_Script
                raw = script.encode("utf-8", "surrogateescape") if isinstance(script, str) else bytes(script)
                found.setdefault(path, {})[name] = export.read_table(raw, schema[name])
    rows = {name: r for tables in found.values() for name, r in tables.items()}
    if missing := set(names) - set(rows):
        raise FileNotFoundError("%s 里没有 %s" % (bundle_dir, sorted(missing)))
    changed = change(*(rows[name] for name in names))
    o = None
    gc.collect()                                   # UnityPy 还开着源文件，输入输出是同一目录时 Windows 换不了
    os.makedirs(out_dir, exist_ok=True)
    for path, tables in found.items():
        out = os.path.join(out_dir, os.path.basename(path))
        patch_bundle(path, out + ".new", tables)
        gc.collect()
        os.replace(out + ".new", out)
    return changed
