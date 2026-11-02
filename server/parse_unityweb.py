"""解析真正的 UnityWeb 资源包容器头，摸清格式。"""
import os
import struct
import sys
import lzma

SAMPLES = [
    r"C:\Users\user\Desktop\Akatuki解包\11.18文件\design_1.unity3d",
    r"C:\Users\user\Desktop\Akatuki解包\2023.8.22\design_1.unity3d",
    r"C:\Users\user\Desktop\Akatuki解包\11.18文件\design_18.unity3d",
]


class R:
    def __init__(self, b):
        self.b = b
        self.o = 0

    def bytes(self, n):
        v = self.b[self.o:self.o + n]; self.o += n; return v

    def u32(self):
        v = struct.unpack_from(">I", self.b, self.o)[0]; self.o += 4; return v

    def i32(self):
        v = struct.unpack_from(">i", self.b, self.o)[0]; self.o += 4; return v

    def i64(self):
        v = struct.unpack_from(">q", self.b, self.o)[0]; self.o += 8; return v

    def cstr(self):
        e = self.b.index(b"\x00", self.o)
        v = self.b[self.o:e].decode("latin-1"); self.o = e + 1; return v


def parse(path):
    raw = open(path, "rb").read()
    r = R(raw)
    print(f"\n===== {os.path.basename(path)}  ({len(raw)} 字节)")
    print("  前 64 字节:", raw[:64].hex(" "))
    sig = r.cstr()
    print("  signature        =", repr(sig))
    ver = r.u32()
    print("  format_version   =", ver)
    uv = r.cstr()
    print("  unity_version    =", repr(uv))
    gv = r.cstr()
    print("  generator_version=", repr(gv))
    file_size = r.u32()
    print("  file_size        =", file_size, "(实际", len(raw), ")")
    header_size = r.i32()
    print("  header_size      =", header_size)
    fc = r.i32(); bc = r.i32()
    print("  file_count       =", fc, " bundle_count =", bc)
    if ver >= 2:
        bs = r.u32()
        print("  bundle_size      =", bs)
        if ver >= 3:
            ubs = r.u32()
            print("  decompressed_size=", ubs)
    print("  头部结束偏移      =", r.o)
    print("  头部剩余字节      =", raw[r.o:header_size].hex(" "))
    # 载荷
    payload = raw[header_size:]
    print("  载荷长度          =", len(payload), " 前 16 字节:", payload[:16].hex(" "))
    return raw, header_size, payload


for p in SAMPLES:
    if os.path.exists(p):
        raw, hs, payload = parse(p)
        # 试解 LZMA
        for name, data in (("载荷", payload), ("整文件去掉头 21 字节", raw[21:])):
            try:
                dec = lzma.decompress(data, format=lzma.FORMAT_ALONE)
                print(f"  [{name}] LZMA(alone) 解压成功 -> {len(dec)} 字节，"
                      f"前 16: {dec[:16].hex(' ')}")
                break
            except Exception as e:
                print(f"  [{name}] LZMA(alone) 失败: {type(e).__name__}")
    else:
        print("缺失:", p)
