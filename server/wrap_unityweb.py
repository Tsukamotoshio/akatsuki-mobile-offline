"""
把 Unity 缓存里的裸序列化文件重新封装成真正的 UnityWeb 资源包。

外层容器（60 字节定长头，从真实下载的 design_*.unity3d 反推）：
   0   9   "UnityWeb\0"
   9   4   format_version = 3          (uint32 BE)
  13   6   unity_version = "3.x.x\0"
  19   8   generator_version = "4.7.0f1\0"
  27   4   file_size              = 60 + 载荷长度
  31   4   header_size            = 60
  35   4   file_count             = 1
  39   4   bundle_count           = 1
  43   4   bundle_size            = 载荷长度
  47   4   decompressed_size      = 解压后长度（含内层目录）
  51   4   compressed_file_size   = file_size
  55   4   asset_header_size      = 52
  59   1   0x00
  60  ...  LZMA-alone 流

解压后的内层布局（目录 + 序列化文件）：
   0   4   file_count = 1
   4  37   "CAB-xxxxxxxx...\0"  （36 字符 + NUL）
  41   4   目录总长度 = 52
  45   4   序列化文件长度
  49   3   0x00 0x00 0x00
  52  ...  序列化文件本体

用法：
    python wrap_unityweb.py --only holder/assetbundleHolder.unity3d
    python wrap_unityweb.py --all
    python wrap_unityweb.py --all --unwrap
"""
import hashlib
import lzma
import os
import re
import struct
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEBROOT = os.path.join(ROOT, "webroot")
MANIFEST = os.path.join(ROOT, "webroot_manifest.json")
MAGIC = b"UnityWeb"
HEADER_SIZE = 60
DIR_SIZE = 52
PLAYER_VERSION = b"4.7.0f1"
FILTERS = [{"id": lzma.FILTER_LZMA1, "preset": 1, "dict_size": 1 << 19}]

_hex = re.compile(r"^CAB-[0-9a-f]{32}$")


def outer_header(payload_len: int, raw_len: int) -> bytes:
    file_size = HEADER_SIZE + payload_len
    h = bytearray()
    h += MAGIC + b"\x00"
    h += struct.pack(">I", 3)
    h += b"3.x.x\x00"
    h += PLAYER_VERSION + b"\x00"
    h += struct.pack(">I", file_size)
    h += struct.pack(">I", HEADER_SIZE)
    h += struct.pack(">I", 1)
    h += struct.pack(">I", 1)
    h += struct.pack(">I", payload_len)
    h += struct.pack(">I", raw_len)
    h += struct.pack(">I", file_size)
    h += struct.pack(">I", DIR_SIZE)
    h += b"\x00"
    assert len(h) == HEADER_SIZE, len(h)
    return bytes(h)


def inner_directory(name: str, file_len: int) -> bytes:
    """目录长度固定 52：4(计数) + 37(名字) + 4 + 4 + 3

    名字字段是 37 字节，容得下"名字 + NUL + 补零"，所以名字**不一定是 36 字符**。
    Unity 自己生成 CAB 名时两种都有：
        CAB-52c12b26583db1148a71d11aa9a91c07   （哈希名，36 字符）
        CAB-audiosfx_bat_music                  （可读名，22 字符）
    之前这里写死 36，把 38 个 short-name 包全挡在外面了。
    """
    nb = name.encode("ascii")
    if len(nb) > 36:
        raise ValueError(f"名字太长了（最多 36），实际 {len(nb)}: {name!r}")
    d = bytearray()
    d += struct.pack(">I", 1)
    d += nb + b"\x00" * (37 - len(nb))
    d += struct.pack(">I", DIR_SIZE)
    d += struct.pack(">I", file_len)
    d += b"\x00\x00\x00"
    assert len(d) == DIR_SIZE, len(d)
    return bytes(d)


def cab_name_for(raw: bytes, relpath: str) -> str:
    """给序列化文件起一个 CAB-<32位十六进制> 名字（Unity 内部就是这种命名）。"""
    # 优先用资源包路径里的哈希线索，否则按内容取 MD5，保证同名文件同名、
    # 不同文件不同名，跨包引用才有可能对上。
    h = hashlib.md5(raw).hexdigest()
    return "CAB-" + h


def wrap(raw: bytes, name: str) -> bytes:
    inner = inner_directory(name, len(raw)) + raw
    payload = bytearray(lzma.compress(inner, format=lzma.FORMAT_ALONE, filters=FILTERS))
    payload[5:13] = struct.pack("<Q", len(inner))
    return outer_header(len(payload), len(inner)) + bytes(payload)


def unwrap(blob: bytes) -> bytes:
    body = blob[HEADER_SIZE:]
    try:
        inner = lzma.decompress(body, format=lzma.FORMAT_ALONE)
    except lzma.LZMAError:
        # wrap() 写的是"已知大小 + 结束标记"；较新的 liblzma（如 Python 3.14 自带的）不接受这种组合，
        # 把大小字段当作未知（全 FF）再解一次
        body = bytearray(body)
        body[5:13] = b"\xff" * 8
        inner = lzma.decompress(bytes(body), format=lzma.FORMAT_ALONE)
    return inner[DIR_SIZE:]


def main():
    args = sys.argv[1:]
    only = args[args.index("--only") + 1] if "--only" in args else None
    do_unwrap = "--unwrap" in args
    if not only and "--all" not in args:
        print("请指定 --only <相对路径> 或 --all")
        return 1

    targets = []
    for r, _, fs in os.walk(WEBROOT):
        for f in fs:
            p = os.path.join(r, f)
            if only and os.path.relpath(p, WEBROOT).replace("\\", "/") != only:
                continue
            targets.append(p)
    targets.sort()

    t0 = time.time()
    done = skip = 0
    before = after = 0
    for i, p in enumerate(targets):
        with open(p, "rb") as f:
            head = f.read(8)
        is_wrapped = head == MAGIC
        if do_unwrap:
            if not is_wrapped:
                skip += 1
                continue
            blob = open(p, "rb").read()
            raw = unwrap(blob)
            before += len(blob)
            open(p, "wb").write(raw)
            after += len(raw)
        else:
            raw = open(p, "rb").read()
            if raw[:8] == MAGIC:
                raw = unwrap(raw)          # 之前用错格式封装过，先还原
            blob = wrap(raw, cab_name_for(raw, p))
            assert unwrap(blob) == raw, f"自检失败 {p}"
            before += len(raw)
            open(p, "wb").write(blob)
            after += len(blob)
        done += 1
        if (i + 1) % 50 == 0:
            print(f"  {i+1}/{len(targets)}  已用 {time.time()-t0:.0f}s", flush=True)

    verb = "还原" if do_unwrap else "封装"
    print(f"\n{verb}完成: {done} 个（跳过 {skip}）用了 {time.time()-t0:.0f} 秒")
    if before:
        print(f"体积: {before/1024/1024:.1f} MB -> {after/1024/1024:.1f} MB "
              f"({after/before*100:.0f}%)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
