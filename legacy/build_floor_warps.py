"""生成 floor_warps.json：楼层里「传送地板」的成对映射。

背景（2026-11-01 用户实报「时空回廊的传送地板无效」）：
    * 七曜回廊/剧情副本里的传送地板 = kind=4 压力板，
      模型 obj019_01，LaunchId=5002/5003（5004/5005 是第二组），
      TriggerId=51502/51503（51504/51505 是第二组）。
    * 这些板子成对摆在**互不相连的两个走行区域**里：踩一块，原版服务器回
      S_DUNGEON cmd 534（REPLY_PLAYER_TRANSPORT）[目标uid, 来源uid]，
      客户端 ReplyPlayerTransport 把玩家移动到目标交互物所在格（带传送特效）。
    * 本脚本按「楼层 + space（建筑/RoomData）」分组配对：
        - launch 5002 ↔ 5003、5004 ↔ 5005（trigger 51502↔51503、51504↔51505）
        - 一对一 → 双向映射
        - 一侧多块（36505_00001/00002 的三板布局）→ 多块全部回到单块；
          单块 → 按 uid 升序选第一块，并打印警告（原版服务器数据里
          具体指向哪块不可考，选错也能从对面板再传回来）
    * 输出 {floor: {uid: target_uid}}，服务器 dungeon.py 直接读。

用法（需要 UnityPy 读客户端楼层包）：
    uv run --offline --with UnityPy==1.25.4 python build_floor_warps.py
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import build_floor_interacts as BFI  # noqa: E402

OUT = os.path.join(HERE, "floor_warps.json")

# LaunchId → 配对组。5002/5003 一组、5004/5005 一组。
GROUP_BY_LAUNCH = {
    5002: "L5002_5003",
    5003: "L5002_5003",
    5004: "L5004_5005",
    5005: "L5004_5005",
}
# TriggerId 作兜底（launch=0 时仍能识别）。
GROUP_BY_TRIGGER = {
    51502: "L5002_5003",
    51503: "L5002_5003",
    51504: "L5004_5005",
    51505: "L5004_5005",
}
# 组内「主板 / 侧板」的 LaunchId：侧板多块时全部指向主板（回程方向）。
MAIN_LAUNCH = {"L5002_5003": 5003, "L5004_5005": 5004}
SIDE_LAUNCH = {"L5002_5003": 5002, "L5004_5005": 5005}
MAIN_TRIGGER = {"L5002_5003": 51502, "L5004_5005": 51504}
SIDE_TRIGGER = {"L5002_5003": 51503, "L5004_5005": 51505}


def _warp_candidates():
    """要扫描的楼层：floor_interacts.json 里含传送板的楼层。"""
    p = os.path.join(HERE, "floor_interacts.json")
    with open(p, encoding="utf-8") as f:
        fi = json.load(f)
    out = []
    for fl, items in fi.items():
        for it in items.values():
            if (int(it.get("launch") or 0) in GROUP_BY_LAUNCH
                    or int(it.get("trigger") or 0) in GROUP_BY_TRIGGER):
                out.append(fl)
                break
    return sorted(out)


def _collect_plates(floor, data):
    """{spaceId: [(uid, launch, trigger, (x, y))]}"""
    spaces = {}
    buildings = data.get("Buildings") or {}
    for sid, b in buildings.items():
        grid = (b.get("RoomData") or {}).get("GridDatas") or {}
        rows = []
        for _key, tile in grid.items():
            it = tile.get("Interact") or {}
            if int(it.get("Kind") or 0) != 4:
                continue
            launch = int(it.get("LaunchId") or 0)
            trig = int(it.get("TriggerId") or 0)
            if launch not in GROUP_BY_LAUNCH and trig not in GROUP_BY_TRIGGER:
                continue
            tid = tile.get("TileId") or {}
            rows.append((int(it.get("Uid") or 0), launch, trig,
                         (int(tid.get("x", 0)), int(tid.get("y", 0)))))
        if rows:
            spaces[str(sid)] = rows
    return spaces


def _group_of(launch, trig):
    if launch in GROUP_BY_LAUNCH:
        return GROUP_BY_LAUNCH[launch]
    return GROUP_BY_TRIGGER.get(trig)


def _is_main(group, launch, trig):
    if launch:
        return launch == MAIN_LAUNCH[group]
    return trig == MAIN_TRIGGER[group]


def build_floor(floor, data, warnings):
    """返回 {uid: target_uid}；配对不了只记警告。"""
    mapping = {}
    spaces = _collect_plates(floor, data)
    for sid in sorted(spaces, key=lambda x: int(x)):
        groups = {}
        for uid, launch, trig, pos in spaces[sid]:
            g = _group_of(launch, trig)
            groups.setdefault(g, []).append((uid, launch, trig, pos))
        for g, rows in groups.items():
            main = [r for r in rows if _is_main(g, r[1], r[2])]
            side = [r for r in rows if not _is_main(g, r[1], r[2])]
            if len(main) == 1 and len(side) == 1:
                mapping[main[0][0]] = side[0][0]
                mapping[side[0][0]] = main[0][0]
                continue
            if len(main) == 1 and len(side) > 1:
                side.sort(key=lambda r: r[0])
                for r in side:
                    mapping[r[0]] = main[0][0]
                mapping[main[0][0]] = side[0][0]
                warnings.append(
                    "%s space %s: %d 块侧板 → 主板 %s；主板回程固定选 uid 最小"
                    "的侧板 %s（其它侧板 uid=%s）"
                    % (floor, sid, len(side), main[0][0], side[0][0],
                       [r[0] for r in side[1:]]))
                continue
            if len(side) == 1 and len(main) > 1:
                main.sort(key=lambda r: r[0])
                for r in main:
                    mapping[r[0]] = side[0][0]
                mapping[side[0][0]] = main[0][0]
                warnings.append(
                    "%s space %s: %d 块主板 → 侧板 %s；侧板回程固定选 uid 最小"
                    "的主板 %s（其它主板 uid=%s）"
                    % (floor, sid, len(main), side[0][0], main[0][0],
                       [r[0] for r in main[1:]]))
                continue
            warnings.append("%s space %s: 组 %s 无法配对（主 %d / 侧 %d）"
                            % (floor, sid, g, len(main), len(side)))
    return mapping


def main():
    floors = _warp_candidates()
    out = {}
    warnings = []
    for fl in floors:
        raw = BFI.load_json(fl)
        if not raw:
            warnings.append("%s: 楼层 JSON 读取失败" % fl)
            continue
        try:
            data = json.loads(raw)
        except ValueError:
            warnings.append("%s: 楼层 JSON 解析失败" % fl)
            continue
        m = build_floor(fl, data, warnings)
        if m:
            out[fl] = m
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    total = sum(len(v) for v in out.values())
    print("floor_warps.json: %d 层 / %d 个传送点 -> %s"
          % (len(out), total, OUT))
    for w in warnings:
        print("! " + w)


if __name__ == "__main__":
    main()
