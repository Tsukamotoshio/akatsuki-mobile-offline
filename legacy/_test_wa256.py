# -*- coding: utf-8 -*-
"""wa256：鳳凰烈波语音恢复卡西乌斯原版（2026-10-25）。

T1 两个 overlay 的 audiovoice_bcv_sc014 与 base 完全一致（卡西乌斯语音）
T2 holder 里该资源的 version 已 bump（客户端重启会重下）
T3 craft_learning：group 2301 有 123661（卡西乌斯凤凰烈波）；
   旅服艾斯蒂尔 group 1001 行 1939 仍是 1210141 太極輪・EX
"""
import hashlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools", "loc"))
import unitypy_fix  # noqa: E402
import UnityPy        # noqa: E402

VOICE = "audio/voice/audiovoice_bcv_sc014.unity3d"


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def path(root, rel):
    return os.path.join(ROOT, root, rel.replace("/", os.sep))


# ---- T1 语音包 == base ----
base = path("webroot", VOICE)
assert os.path.exists(base), base
hb = sha(base)
for root in ("webroot_fix", "webroot_cn"):
    p = path(root, VOICE)
    assert os.path.exists(p), p
    assert sha(p) == hb, (root, "语音包仍是艾斯蒂尔版（未恢复 base）")
print("T1 OK：overlay 语音包 == base（%d bytes）" % os.path.getsize(base))

# ---- T2 holder version 已 bump ----
versions = {}
for root in ("webroot", "webroot_fix", "webroot_cn"):
    hp = path(root, "holder/assetbundleHolder.unity3d")
    env = UnityPy.load(hp)
    got = None
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        d = o.read_typetree()
        if d.get("m_Name") != "assetbundleHolder":
            continue
        vd = d.get("_assetBundleVersionSerializeDic") or {}
        vk, vv = vd.get("_keys") or [], vd.get("_values") or []
        if VOICE in vk:
            got = int(vv[vk.index(VOICE)].get("_version") or 0)
        break
    assert got is not None, (root, "holder 缺 version")
    versions[root] = got
assert versions["webroot_fix"] != versions["webroot"], versions
assert versions["webroot_cn"] != versions["webroot"], versions
assert versions["webroot_fix"] == versions["webroot_cn"], versions
print("T2 OK：holder version base=%d / overlay=%d"
      % (versions["webroot"], versions["webroot_fix"]))

# ---- T3 技能归属 ----
def craft_hits(root):
    env = UnityPy.load(path(root, "design/design_2.unity3d"))
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        d = o.read_typetree()
        if (d.get("m_Name") or "").lower() != "craft_learning":
            continue
        out = []
        for r in (d.get("_rows") or []):
            sk = int(r.get("_skill") or 0)
            if sk in (123661, 1210141):
                out.append((int(r.get("_group") or 0),
                            int(r.get("_id") or 0), sk))
        return out
    return []


for root in ("webroot_fix", "webroot_cn"):
    hits = craft_hits(root)
    assert (2301, 4614, 123661) in hits, (root, hits)
    assert (1001, 1939, 1210141) in hits, (root, hits)
print("T3 OK：group2301=123661（卡西乌斯）/ 艾斯蒂尔1939=1210141")

print("ALL OK（wa256）")
