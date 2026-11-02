"""把 design_13 里 role_model_info 行 1（ナハト）的战斗模型改成 oc001 系。

背景：行 1 的 _battleModel = "scz98_01/scz98_01"，但全资源集（7598 个包）
根本没有 scz98 系；而 oc001（他的头像/语音代号）的战斗资源齐全
（artchar_oc001 / databattleasset_oc001_atk+c01..c05 / artcamera_oc001 /
audiovoice_oc001）。全游戏其余角色都是 `<代号>_NN` 命名（クロエ 301 =
oc002_01）。所以这是设计表里的脏数据，官方后期大概修过。

实现：**等长字符串原地替换**（scz98→oc001 都是 5 字符，字符串长度不变，
序列化文件的长度前缀/对齐全不用动）：
    1. unwrap（wrap_unityweb 的容器格式）拿原始序列化文件
    2. 二进制里替换两处字符串
    3. wrap 回去（内部 CAB 名用 MD5 重命名，与 wrap_unityweb --all 一致）
    4. UnityPy 重读校验
产物写到 webroot/design/design_13.unity3d（原件已备份 _incoming/design_13.backup.unity3d）。

用法: uv run --with UnityPy python fix_nahat_model.py
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wrap_unityweb as W

import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKUP = os.path.join(ROOT, "_incoming", "design_13.backup.unity3d")
DEST = os.path.join(ROOT, "webroot", "design", "design_13.unity3d")

REPL = {
    b"scz98_01/scz98_01": b"oc001_01/oc001_01",
    b"scz98_00/scz98_controller_bat": b"oc001_00/oc001_controller_bat",
}


def main():
    blob = open(BACKUP, "rb").read()
    raw = W.unwrap(blob)
    print("原始序列化文件 %d 字节" % len(raw))

    for old, new in REPL.items():
        assert len(old) == len(new)
        n = raw.count(old)
        print("  %r 出现 %d 次" % (old, n))
        if n == 0:
            print("  !! 没找到，终止（也许已经改过）")
            return 1
        raw = raw.replace(old, new)

    # 重封装（与 wrap_unityweb.py --all 相同逻辑）
    out = W.wrap(raw, W.cab_name_for(raw, "design/design_13.unity3d"))
    assert W.unwrap(out) == raw, "自检失败：unwrap(wrap(x)) != x"

    with open(DEST, "wb") as f:
        f.write(out)
    print("已写出", DEST, len(out), "字节")

    # UnityPy 重读校验
    env = UnityPy.load(DEST)
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        d = o.read_typetree()
        if d.get("m_Name") == "role_model_info":
            r = next(x for x in d["_rows"] if x.get("_id") == 1)
            print("校验: _battleModel=%r _battleAct=%r 行数=%d"
                  % (r.get("_battleModel"), r.get("_battleAct"), len(d["_rows"])))
            break
    return 0


if __name__ == "__main__":
    sys.exit(main())
