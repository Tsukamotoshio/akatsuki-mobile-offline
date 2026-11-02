"""二级修复：拆"粘连行" + 逐行容忍反向还原 mojibake。

损坏链路：UTF-8 中文文件被 PowerShell 按 ANSI(CP936) 读：中文末字节（>=0x81）
与换行 0x0A 组成无效对，各被替换成一个 '?' —— **换行被吞**，下一行被粘进
注释/字符串。修法：
  1. 找到注释行里 '?' 紧跟着代码样 token（def/class/@/import/赋值等）的位置，
     在 token 前插入换行，恢复行结构（原文件这里本来就有换行）。
  2. 然后逐行做反向还原（gb18030-encode → utf-8-decode），失败处丢弃坏字节
     继续（容忍式）。

用法： uv run python servers/fix_mojibake2.py servers/dungeon.py servers/game_server.py
"""
import re
import sys

# '?' 后面紧跟这些 = 大概率是被吞掉换行后的代码/结构行开头
GLUE_PATTERN = re.compile(
    r"\?(?=(def |class |@|async def |from |import |if |for |while |try:|return |"
    r"[A-Za-z_][A-Za-z0-9_]*\s*=|#))")


def split_glued(text):
    return GLUE_PATTERN.sub("?\n", text)


def tolerant_reverse(line):
    """尽力把 mojibake 行还原成原 UTF-8 文本。"""
    if not line:
        return line
    out_bytes = bytearray()
    for ch in line:
        if ord(ch) < 128:
            out_bytes += ch.encode("ascii")
            continue
        for enc in ("gb18030", "gbk"):
            try:
                out_bytes += ch.encode(enc)
                break
            except Exception:
                continue
        # 两级都编不出来就跳过这个字节（信息已丢）
    try:
        return out_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return out_bytes.decode("utf-8", errors="replace")


def fix(path):
    with open(path, "rb") as f:
        raw = f.read()
    text = raw.decode("utf-8-sig")
    text = split_glued(text)
    lines = text.split("\n")
    fixed = []
    for ln in lines:
        # 只对含非 ASCII 的行做反向（纯 ASCII 行 = 代码，原样保留）
        if any(ord(c) > 127 for c in ln):
            fixed.append(tolerant_reverse(ln))
        else:
            fixed.append(ln)
    out = "\n".join(fixed)
    with open(path, "wb") as f:
        f.write(out.encode("utf-8"))
    print("%s: 拆粘行后 %d 行，容忍还原完成" % (path, len(fixed)))


if __name__ == "__main__":
    for p in sys.argv[1:]:
        fix(p)
