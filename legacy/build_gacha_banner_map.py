# -*- coding: utf-8 -*-
"""导出服务器/gacha 工具的 banner 对照表（cover sprite id → 精灵名）。

客户端抽卡盒的封面 = design_6 `sprite` 表里 `_boxCover`（gacha_boxes.json 的
`cover` 字段）对应行的 `_sprite`；补丁服按
`/ngui/atlases/banner/<sprite>.png` 提供图片（webroot_fix → webroot_cn →
webroot 依次命中）。

本脚本把整张 `ui_gacha_banner_*` 对照表导出成 `servers/gacha_banner_map.json`，
供 `tools/gacha_cfg/gacha_tool.py` 显示 banner 预览——工具本身只依赖标准库，
不必为了看图去装 UnityPy。

用法（stageA 目录）：
  uv run --offline --with UnityPy==1.25.4 python servers\\build_gacha_banner_map.py
"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools", "loc"))
import unitypy_fix  # noqa: F401
import UnityPy

OUT = os.path.join(HERE, "gacha_banner_map.json")
BOXES = os.path.join(HERE, "gacha_boxes.json")
# 2026-10-27：自定义卡池的 sprite 行在补丁叠加目录（webroot_fix /
# webroot_cn）的 design_6 里，base design_6 没有。旧版只读 base →
# 自定义 banner 永远进不了 map（工具提示"没有对应 banner"）。
DESIGN6_LIST = [
    os.path.join(ROOT, d, "design", "design_6.unity3d")
    for d in ("webroot", "webroot_fix", "webroot_cn")
]
PREFIX = "ui_gacha_banner_"


def _sprite_rows():
    """合并 base + 叠加目录的 sprite 行（后读的覆盖同 id）。"""
    byid = {}
    for path in DESIGN6_LIST:
        if not os.path.exists(path):
            continue
        env = UnityPy.load(path)
        for o in env.objects:
            if o.type.name != "MonoBehaviour":
                continue
            try:
                d = o.read_typetree()
            except Exception:
                continue
            if (d.get("m_Name") or "").lower() != "sprite":
                continue
            for r in d.get("_rows") or []:
                try:
                    byid[int(r.get("_id") or 0)] = r
                except (TypeError, ValueError):
                    pass
    return [byid[k] for k in sorted(byid)]


def main():
    rows = _sprite_rows()
    if not rows:
        raise SystemExit("design_6 里找不到 sprite 表")
    banners = {}
    for r in rows:
        name = r.get("_sprite") or ""
        if not name.startswith(PREFIX):
            continue
        banners[str(int(r.get("_id") or 0))] = {
            "sprite": name,
            "atlas": r.get("_atlas") or "",
        }
    try:
        boxes = json.load(io.open(BOXES, encoding="utf-8")).get("boxes") or []
    except (OSError, ValueError):
        boxes = []
    covers = {}
    missing = []
    for b in boxes:
        try:
            cid = int(b.get("cover") or 0)
        except (TypeError, ValueError):
            continue
        if not cid or str(cid) in covers:
            continue
        info = banners.get(str(cid))
        if info:
            covers[str(cid)] = info["sprite"]
        else:
            missing.append(cid)
    data = {
        "covers": covers,          # 盒子封面 id → banner 精灵名
        "banners": banners,        # 全部 ui_gacha_banner_* 精灵（id → sprite/atlas）
    }
    with io.open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("写出 %s：banner 精灵 %d 个，盒子封面 %d 个"
          % (OUT, len(banners), len(covers)))
    if missing:
        print("警告：%d 个封面在 sprite 表里找不到：%s"
              % (len(missing), missing[:10]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
