"""解出外层包里的 Release_1.9.6-213839.zip（终版客户端）并列出内容；顺带看 CAB __info。

用法： uv run python servers/extract_213839.py
"""
import os
import zipfile

OUTER = r"F:\downloads\data\Data\Files\01a11f53-c546-73df-833c-fcefb7bfafe5.zip"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DST = os.path.join(ROOT, "_incoming", "release_213839")


def main():
    z = zipfile.ZipFile(OUTER)

    # 1. 终版客户端
    os.makedirs(DST, exist_ok=True)
    print("=== Release_1.9.6-213839.zip 内容 ===")
    with z.open("Release_1.9.6-213839.zip") as f:
        rel = zipfile.ZipFile(f)
        for info in rel.infolist():
            print("  %12d  %s" % (info.file_size, info.filename))
        rel.extractall(DST)
    print("已解出到", DST)

    # 2. CAB __info 抽样
    print("\n=== CAB __info 抽样 ===")
    with z.open("AssetBundles (CAB).zip") as f:
        cab = zipfile.ZipFile(f)
        infos = [n for n in cab.namelist() if n.endswith("__info")]
        print("__info 数量:", len(infos))
        for n in infos[:4]:
            data = cab.read(n)
            print("---", n)
            print(repr(data[:200]))


if __name__ == "__main__":
    main()
