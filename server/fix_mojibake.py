"""恢复被 PowerShell 编码坑写坏的中文注释（GBK 错读 → 反向还原）。

原理：原 UTF-8 字节 --[被当作 ANSI/GBK 读]--> mojibake 文本 --[按 UTF-8 写]-->
现在的文件字节。逆向：现在文本 .encode('gbk') 应还原出原 UTF-8 字节，再 decode。

用法： uv run python servers/fix_mojibake.py servers/dungeon.py servers/game_server.py
"""
import sys

for path in sys.argv[1:]:
    with open(path, "rb") as f:
        raw = f.read()
    had_bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    bad = text.count("�")
    try:
        restored = text.encode("gb18030").decode("utf-8")
        status = "OK"
    except Exception as e:
        restored = None
        status = "FAIL: %s" % e
    print("%s: BOM=%s 现有U+FFFD=%d 逆向=%s" % (path, had_bom, bad, status))
    if restored is not None:
        with open(path, "wb") as f:
            f.write(restored.encode("utf-8"))   # 无 BOM UTF-8 写回
        print("   已还原写回（无 BOM UTF-8）")
