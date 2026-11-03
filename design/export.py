"""手游设计表导出：design_bin_*.unity3d 里的表 → 每张表一个 JSON（行的列表）。

表的二进制格式：4 字节时间戳 + u32 行数 + 各行；每行按 schema.json 里的字段顺序紧挨着排，
字段类型是 struct 的格式字符（i 整数、f 浮点、? 布尔、B 字节……），s 是字符串（u16 长度 + UTF-8），
定长数组给出长度。schema.json 由 research/export_jp_design_schema.py 从客户端推出、逐张逐字节验证过。

用法：python tools/jp_mobile/design/export.py --bundles <design_bin_*.unity3d 所在目录> [--out 输出目录]
  手游的下载缓存（Android/data/com.userjoy.brcmjp/files/ 里的 design/）比 OBB 里的新，用缓存那份。
需要 UnityPy==1.25.4：只在导出时用，服务器运行时只读导出的 JSON。
"""
import argparse
import glob
import json
import os
import struct

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA = os.path.join(HERE, "schema.json")
DEFAULT_OUT = os.path.join(os.path.dirname(HERE), "data", "design")


def read_table(raw, fields):
    count, p, rows = struct.unpack_from("<I", raw, 4)[0], 8, []
    for _ in range(count):
        row = {}
        for name, code, n in fields:
            vals = []
            for _ in range(n or 1):
                if code == "s":
                    ln = struct.unpack_from("<H", raw, p)[0]
                    vals.append(raw[p + 2:p + 2 + ln].decode("utf-8"))
                    p += 2 + ln
                else:
                    vals.append(struct.unpack_from("<" + code, raw, p)[0])
                    p += struct.calcsize(code)
            row[name] = vals if n else vals[0]
        rows.append(row)
    if p != len(raw):
        raise ValueError("没读完：%d / %d 字节（客户端版本和 schema.json 不一致？）" % (p, len(raw)))
    return rows


def export(bundle_dir, out_dir=DEFAULT_OUT):
    import UnityPy
    with open(SCHEMA, encoding="utf-8") as f:
        schema = json.load(f)
    paths = sorted(glob.glob(os.path.join(bundle_dir, "design_bin_*.unity3d")))
    if not paths:
        raise FileNotFoundError("%s 里没有 design_bin_*.unity3d" % bundle_dir)
    print("用的设计包：%s" % "、".join(os.path.basename(p) for p in paths))     # 文件名里的时间戳就是版本
    os.makedirs(out_dir, exist_ok=True)
    done, skipped = [], []
    for path in paths:
        for obj in UnityPy.load(path).objects:
            if obj.type.name != "TextAsset":
                continue
            asset = obj.read()
            if asset.m_Name not in schema:
                skipped.append(asset.m_Name)
                continue
            s = asset.m_Script
            raw = s.encode("utf-8", "surrogateescape") if isinstance(s, str) else bytes(s)
            try:
                rows = read_table(raw, schema[asset.m_Name])
            except ValueError as e:
                raise ValueError("%s：%s" % (asset.m_Name, e)) from None
            with open(os.path.join(out_dir, asset.m_Name + ".json"), "w", encoding="utf-8") as f:
                json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))
            done.append(asset.m_Name)
    return done, skipped


def main():
    ap = argparse.ArgumentParser(description="手游设计表导出")
    ap.add_argument("--bundles", required=True, help="design_bin_*.unity3d 所在目录")
    ap.add_argument("--out", default=DEFAULT_OUT)
    a = ap.parse_args()
    done, skipped = export(a.bundles, a.out)
    print("导出 %d 张表 → %s" % (len(done), a.out))
    if skipped:
        print("跳过（schema.json 里没有）：%s" % "、".join(sorted(skipped)))


if __name__ == "__main__":
    main()
