"""复活理查德废案 S 技 桜花残月（124071）—— design_2 等长二进制补丁。

背景（已考证）：
    客户端战技列表由**设计表 craft_learning 驱动**（Craft.GetCrafts）：
      * 列表 = 组内每行 skill 经 GetLearningSkill 用服务器 craft_data 里
        同 SkillGroup 的 id 替换（没有同组条目就回退行里的原 id）；
      * S 技 = 列表排序（_order 升序）后第一个 SubType==SCraft(1) 的条目；
      * craft_learning 组 2501（理查德）**没有 124071 的行**，只在服务器
        craft_data 里补 124071 永远不会显示。
    组 2501 唯一的 S 行 = _id 5013 -> skill 124051（残光破砕剣, order 91）。

本补丁（纯数据、等长替换、不动 exe）：
    把行 5013 的 _skill 124051 -> 124071（桜花残月, order 92）。
    效果：行解析 124071（服务器 craft_data 里有它，SkillGroup 命中）→
    列表里唯一 SCraft = 124071 → 自动成为默认 S 技（SBreak 用的就是它）。
    副作用：124051 残光破砕剣 不再出现在理查德战技表（被废案顶替）。

实现 = fix_nahat_model 同款：unwrap → 二进制等长替换（行的 15 个 int32
作为唯一模板）→ wrap 回 → UnityPy 重读校验。

用法:
    uv run --with UnityPy python servers/patch_scraft.py --check   # 只扫描
    uv run --with UnityPy python servers/patch_scraft.py           # 打补丁
"""
import os
import shutil
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wrap_unityweb as W

import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "webroot", "design")
BAK = os.path.join(ROOT, "_incoming")

# craft_learning 行 5013 的全部字段（_id.._cond3Param3，typetree 顺序）
OLD = [5013, 2501, 124051, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
NEW = list(OLD)
NEW[2] = 124071
OLD_B = struct.pack("<15i", *OLD)
NEW_B = struct.pack("<15i", *NEW)


def find_files():
    return sorted(f for f in os.listdir(WEB)
                  if f.startswith("design_") and f.endswith(".unity3d"))


def main():
    do_patch = "--check" not in sys.argv
    hits = []
    for name in find_files():
        blob = open(os.path.join(WEB, name), "rb").read()
        raw = W.unwrap(blob)
        n = raw.count(OLD_B)
        done = raw.count(NEW_B)
        solo = raw.count(struct.pack("<i", 124051))
        if n or done or solo:
            hits.append((name, raw, n, done, solo))
            print("%s: 旧模板 x%d, 新模板 x%d, 124051 单独出现 x%d"
                  % (name, n, done, solo))
    patchable = [h for h in hits if h[2]]
    if not patchable:
        print("没有待补文件（design_2 旧模板 0 且新模板 1 即为已打过）")
        return 0

    if not do_patch:
        return 0

    for name, raw, n, done, solo in patchable:
        if n != 1:
            print("!! %s 模板出现 %d 次，跳过（需人工看）" % (name, n))
            return 1
        raw2 = raw.replace(OLD_B, NEW_B)
        assert len(raw2) == len(raw)
        out = W.wrap(raw2, W.cab_name_for(raw2, "design/" + name))
        assert W.unwrap(out) == raw2, "wrap 自检失败"

        dst = os.path.join(WEB, name)
        bak = os.path.join(BAK, name + ".bak_scraft")
        if not os.path.exists(bak):
            shutil.copyfile(dst, bak)
            print("备份 ->", bak)
        with open(dst, "wb") as f:
            f.write(out)
        print("已写出", dst, len(out), "字节")

        # UnityPy 重读校验
        env = UnityPy.load(out)
        ok = False
        for o in env.objects:
            if o.type.name != "MonoBehaviour":
                continue
            try:
                d = o.read_typetree()
            except Exception:
                continue
            if d.get("m_Name") == "craft_learning":
                rows = d["_rows"]
                r = [x for x in rows if x["_id"] == 5013]
                print("校验: 行数=%d, 5013._skill=%s" % (len(rows), r[0]["_skill"]))
                assert len(r) == 1 and r[0]["_skill"] == 124071
                ok = True
                break
        assert ok, "重读没找到 craft_learning"

    print("DONE")
    return 0


if __name__ == "__main__":
    sys.exit(main())
