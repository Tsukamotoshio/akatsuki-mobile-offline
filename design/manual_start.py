"""每场战斗都从手动开始，自动战斗由玩家在战斗里自己打开。

客户端按账号记着上次的自动战斗模式，开战时照着用；功能还没解锁的时候（102 完成之前）按钮不显示，记着的是自动就关不掉，战斗教学也演不下去。
开战时客户端看 mob_group 的 _closeAiMode：为真就把模式改回手动（原版只有武術大会这类用它），这里全部设成真。
连续战的后几战（_nextMobGroup 指着的）不动，第一战里打开的自动能一直用到最后。
用法：python tools/jp_mobile/design/manual_start.py --bundles <design_bin_*.unity3d 所在目录> --out <输出目录>
  两个目录可以相同。要在别的改设计包的步骤之后跑；重复运行结果一样。
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from design import pack  # noqa: E402

TABLES = ("mob_group", "mob_group_JAPAN")          # 日服表同号的行盖住基础表的


def convert(base, japan):
    """改行（原地），返回改了几行。"""
    merged = {r["_id"]: r for r in (*base, *japan)}
    later = {r["_nextMobGroup"] for r in merged.values() if r["_nextMobGroup"]}
    first = [r for r in (*base, *japan) if r["_id"] not in later and not r["_closeAiMode"]]
    for row in first:
        row["_closeAiMode"] = True
    return len(first)


def main():
    ap = argparse.ArgumentParser(description="每场战斗都从手动开始")
    ap.add_argument("--bundles", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    print("改了 %d 行 → %s" % (pack.edit_tables(a.bundles, a.out, TABLES, convert), a.out))


if __name__ == "__main__":
    main()
