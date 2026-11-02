# -*- coding: utf-8 -*-
"""导出某个 artchar_<model> 的骨架（Avatar rest + body bindpose 映射）。

用法：
    uv run --offline --with UnityPy==1.25.4 python build_char_skeleton.py sc039
产物：
    servers/<model>_skeleton.json
      nodes: [{i,parent,name,path,pos}]
      body_bones: [{bind,node,name,dist,W}]
其中 W = bindpose 的逆矩阵（mesh 局部空间，Z-up；行主序 4x4）。
"""
import io
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8",
                              errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
import UnityPy


def mm(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)]
            for i in range(4)]


def inv(m):
    a = [r[:] + [1.0 if i == j else 0.0 for j in range(4)]
         for i, r in enumerate(m)]
    for i in range(4):
        p = max(range(i, 4), key=lambda r: abs(a[r][i]))
        a[i], a[p] = a[p], a[i]
        d = a[i][i]
        a[i] = [x / d for x in a[i]]
        for r in range(4):
            if r != i:
                f = a[r][i]
                a[r] = [a[r][c] - f * a[i][c] for c in range(8)]
    return [r[4:] for r in a]


def qm(q):
    x, y, z, w = q
    return [[1 - 2*(y*y + z*z), 2*(x*y - w*z), 2*(x*z + w*y), 0],
            [2*(x*y + w*z), 1 - 2*(x*x + z*z), 2*(y*z - w*x), 0],
            [2*(x*z - w*y), 2*(y*z + w*x), 1 - 2*(x*x + y*y), 0],
            [0, 0, 0, 1]]


def local(t, q, s):
    m = qm(q)
    for i in range(3):
        m[i][0] *= s[0]; m[i][1] *= s[1]; m[i][2] *= s[2]
        m[i][3] = t[i]
    return m


def mesh_space(p):
    return (p[0], -p[2], p[1])


def main():
    model = sys.argv[1] if len(sys.argv) > 1 else "sc039"
    bundle = os.path.join(ROOT, "webroot", "art", "char",
                          "artchar_%s.unity3d" % model)
    if not os.path.exists(bundle):
        raise SystemExit("missing " + bundle)
    out_path = os.path.join(HERE, "%s_skeleton.json" % model)
    env = UnityPy.load(bundle)
    av = None
    meshes = []
    for o in env.objects:
        if o.type.name == "Avatar":
            d = o.read_typetree() or {}
            if model in str(d.get("m_Name")) or "Avatar" in str(d.get("m_Name")):
                av = d
        if o.type.name == "Mesh":
            ob = o.read()
            nm = str(getattr(ob, "m_Name", ""))
            bps = getattr(ob, "m_BindPose", []) or []
            meshes.append((o.path_id, nm, ob, len(bps)))
    if not av:
        raise SystemExit("avatar not found")
    print("Avatar:", av.get("m_Name"))
    print("Meshes:", [(m[0], m[1], m[3]) for m in meshes])
    body = None
    for entry in meshes:
        if "body" in entry[1].lower() and entry[3] > (body[3] if body else 0):
            body = entry
    if body is None:
        body = max(meshes, key=lambda m: m[3])
    print("Body:", body[0], body[1], "bindposes", body[3])

    a = av["m_Avatar"]
    sk = a["m_AvatarSkeleton"]["data"]
    pose = a["m_AvatarSkeletonPose"]["data"]
    nodes = sk["m_Node"]
    ids = sk["m_ID"]
    xs = pose["m_X"]
    tos = {int(h): p for h, p in av.get("m_TOS") or []}
    recs = []
    w = []
    for i, nd in enumerate(nodes):
        x = xs[i]
        lm = local((x["t"]["x"], x["t"]["y"], x["t"]["z"]),
                   (x["q"]["x"], x["q"]["y"], x["q"]["z"], x["q"]["w"]),
                   (x["s"]["x"], x["s"]["y"], x["s"]["z"]))
        ww = lm if nd["m_ParentId"] < 0 else mm(w[nd["m_ParentId"]], lm)
        w.append(ww)
        path = tos.get(int(ids[i]), "")
        recs.append({"i": i, "parent": int(nd["m_ParentId"]),
                     "name": path.split("/")[-1] if path else "root",
                     "path": path,
                     "pos": list(mesh_space((ww[0][3], ww[1][3],
                                             ww[2][3])))})
    R = [[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]]
    node_mesh = [mm(R, ww) for ww in w]

    def nearest(p, rot):
        cands = []
        for r in recs:
            d = math.sqrt(sum((r["pos"][k] - p[k]) ** 2 for k in range(3)))
            if d < 1e-4:
                cands.append((d, r["i"]))
        if cands:
            best = (1e9, cands[0][1])
            for d, ni in cands:
                wm = node_mesh[ni]
                rd = math.sqrt(sum((rot[i][j] - wm[i][j]) ** 2
                                   for i in range(3) for j in range(3)))
                if rd < best[0]:
                    best = (rd, ni)
            return best
        best = (1e9, -1)
        for r in recs:
            d = math.sqrt(sum((r["pos"][k] - p[k]) ** 2 for k in range(3)))
            if d < best[0]:
                best = (d, r["i"])
        return best

    body_bones = []
    for bi, bp in enumerate(body[2].m_BindPose):
        er = [[getattr(bp, "e%d%d" % (i, j)) for j in range(4)]
              for i in range(4)]
        wr = inv(er)
        pos = (wr[0][3], wr[1][3], wr[2][3])
        d, ni = nearest(pos, wr)
        body_bones.append({"bind": bi, "node": ni,
                           "name": recs[ni]["name"],
                           "dist": d, "W": wr})
        print("bind %2d -> node %2d %-30s score %.6f"
              % (bi, ni, recs[ni]["name"], d))
    with io.open(out_path, "w", encoding="utf-8") as f:
        json.dump({"avatar": av.get("m_Name"), "nodes": recs,
                   "body_bones": body_bones}, f, ensure_ascii=False, indent=1)
    print("written", out_path, "nodes", len(recs), "body", len(body_bones))


if __name__ == "__main__":
    main()
