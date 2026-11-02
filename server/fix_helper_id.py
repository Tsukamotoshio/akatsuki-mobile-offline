"""把 dgn_section_info 行 51（考试关）的 _helperId 从 1 改成 0。

背景：HelperId==1 时，客户端「スタート」按钮直接 RequestServerSelectHelper("")
（服务器直配支援、不弹选择列表）；==0 时弹支援选择列表（列表数据来自 528，
现在回 10 个机器人，见 handlers.HELPER_ROBOTS）。全表 799 行里只有 51/70
是 1，其余都是 0 —— 把 51 改回 0 即恢复"进本前可选支援"的正常流程。

手法（只动 1 个字节）：
    unwrap -> UnityPy read_typetree -> 改行 51 -> save_typetree 的返回值
    与原块 diff（应恰好 1 字节 01->00：行 51 里 _resultId/_helperId/_defalutCP
    三个 int 连续 = 20,1,25，只有一个字节不同）-> 在文件偏移处定点改写 ->
    wrap 回去。不用 SerializedFile.save 全量重写（1.25.4 里它是坏的，而且
    全量重写的字节保真度风险大）。

    原件备份到 _incoming/design_2.backup.unity3d（首次运行时从 webroot 拷）。

用法： uv run --with UnityPy python servers/fix_helper_id.py
"""
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wrap_unityweb as W

import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKUP = os.path.join(ROOT, "_incoming", "design_2.backup.unity3d")
DEST = os.path.join(ROOT, "webroot", "design", "design_2.unity3d")


def main():
    if not os.path.exists(BACKUP):
        shutil.copyfile(DEST, BACKUP)
        print("备份原件 ->", BACKUP)

    raw = W.unwrap(open(BACKUP, "rb").read())

    env = UnityPy.load(raw)
    target = None
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        d = o.read_typetree()
        if d.get("m_Name") == "dgn_section_info":
            target = o
            break
    assert target is not None, "dgn_section_info not found"

    raw_old = target.get_raw_data()
    pos = raw.find(raw_old)
    assert pos >= 0 and raw.find(raw_old, pos + 1) == -1, "raw block not unique"

    d = target.read_typetree()
    row = next(r for r in d["_rows"] if r["_id"] == 51)
    cur = row.get("_helperId")
    print("row51 _helperId =", cur)
    if cur == 0:
        print("已经是 0，无需改")
        return 0

    row["_helperId"] = 0
    data_new = target.save_typetree(d)
    assert len(data_new) == len(raw_old), "size changed"

    diffs = [i for i in range(len(raw_old)) if raw_old[i] != data_new[i]]
    ok = bool(diffs) and all(raw_old[i] == 1 and data_new[i] == 0 for i in diffs)
    print("diff bytes:", len(diffs), [hex(x) for x in diffs[:8]])
    assert ok, "unexpected diff pattern"

    raw2 = bytearray(raw)
    for i in diffs:
        raw2[pos + i] = 0
    raw2 = bytes(raw2)

    out = W.wrap(raw2, W.cab_name_for(raw2, "design/design_2.unity3d"))
    assert W.unwrap(out) == raw2
    with open(DEST, "wb") as f:
        f.write(out)
    print("已写出", DEST, len(out), "字节")

    env2 = UnityPy.load(W.unwrap(open(DEST, "rb").read()))
    for o in env2.objects:
        if o.type.name != "MonoBehaviour":
            continue
        dd = o.read_typetree()
        if dd.get("m_Name") == "dgn_section_info":
            rows = {r["_id"]: r for r in dd["_rows"]}
            print("校验: rows=%d row51=%s row70=%s"
                  % (len(rows), rows[51].get("_helperId"), rows[70].get("_helperId")))
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
