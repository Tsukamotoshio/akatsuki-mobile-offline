"""PC 版独有的主线结局移到手游：主线 921–932（终章后半和 Epilogue）、支线 981–986。后期的活动剧情（见 pc_events.py）、PC 版独有的探索地（见 pc_dungeon.py）一起做，装在同一批包里。

手游的表里本来就有这些任务的台词、中文、世界地图光点、发奖和 5 场战斗（触发器 60721–60725），缺的是：
任务行、接取和推进的触发器、28 段剧情、回顾列表，以及剧情用到的几张图和一首曲子（图和曲子见 pc_media.py）。
两个地名（「廃坑」）手游的文本表里没有，中文写在 PLACES 里。
行从 PC 版的设计包里读，按手游的列写回；手游多出来的列填 0，两边都有的行（光点、发奖）用手游的。
接取等级：PC 是 50，手游把终章后面的任务调成了 61，跟着手游。

输出目录（照补丁服覆盖目录的结构）：design/ 改过的设计包、data/ 新的剧情包和楼层包、ngui/atlases/ 图、audio/bgm/ 曲子、holder/ 登记；
  server/*.json 是服务器读的表（覆盖 data/design 里的同名文件）。整套一起装才完整。
用法：python tools/jp_mobile/design/pc_story.py --pc <PC 版 AssetBundles 目录> --obb <手游 OBB> [--cache <下载缓存目录>]
        --bundles <现在在用的 design_bin_* 所在目录> --holder <现在在用的 assetbundleHolder.unity3d> --out <输出目录>
  重跑结果一样。台词和人名只加手游没有的，改了译文要从 build_all.py 的 events 步重做。
"""
import argparse
import glob
import json
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from design import avg_link, dungeon_floors, export, pack, pc_dungeon, pc_event_dungeon, pc_events, pc_media, training_event_open  # noqa: E402
from design.gacha_covers import _rename_cab, drop_registered, holder_tree, next_version  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(os.path.dirname(HERE), "data")
QUESTS = (*range(921, 933), *range(981, 987))
LEVEL = 61
PLACES = {3908: "廢棄礦山", 8040: "廢棄礦山"}
AVG_KEY, AVG_DIR = "data/data_avg_data_pc.unity3d", "data/avg/data/"
# 手游表 ← PC 表：新行放在哪张表里（客户端把 _JAPAN 盖在基础表上读）
TABLES = {"quest_JAPAN": "quest", "trigger_JAPAN": "trigger", "avg_replay": "avg_replay", "background": "background", "bgm": "bgm", "sprite": "sprite",
          "text_jp": "text", "text_zh": "text", "training_event_JAPAN": None, "giftbox": "giftbox", "avg_role_jp": "avg_role", "avg_role_zh": "avg_role",
          **{t: pc_dungeon.SOURCES.get(t, t) for t in pc_dungeon.TABLES}}


def convert(row, fields, **change):
    """PC 的行 → 手游的列；PC 没有的列填 0。"""
    out = {}
    for name, code, n in fields:
        empty = "" if code == "s" else 0
        value = row.get(name, [empty] * n if n else empty)
        out[name] = [bool(v) for v in value] if n and code == "?" else bool(value) if code == "?" else value
    out.update(change)
    return out


def triggers(rows, quests):
    """这些任务的触发器：接取、步骤用的都编在 1QQQxx（QQQ 是任务号），发奖的 1000QQQ 手游已有。"""
    return {i: r for i, r in rows.items() if i // 100 - 1000 in quests and i < 200000}


def stories(rows):
    return sorted({r["_aAvgId"] for r in rows.values() if r["_aAvgEnabled"]})


def new_rows(pc, mobile, schema, story):
    """{手游表: [要加的行]}。pc / mobile = {表: {编号: 行}}（mobile 的 _JAPAN 已经盖在基础表上），story = {剧情号: 剧情}。"""
    out = {"quest_JAPAN": [convert(pc["quest"][q], schema["quest_JAPAN"], _recommendedLv=LEVEL) for q in QUESTS]}
    out["trigger_JAPAN"] = []
    for i, r in sorted(triggers(pc["trigger"], QUESTS).items()):
        level = {"_cLevelLv1Val": LEVEL} if r["_cLevelLvEnabled"] else {}
        out["trigger_JAPAN"].append(convert(r, schema["trigger_JAPAN"], **level))
    out["avg_replay"] = [convert(r, schema["avg_replay"]) for _, r in sorted(pc["avg_replay"].items()) if r["_unlockId"] in QUESTS]
    places = sorted({r[c] for r in mobile["district_event"].values() if r["_quest_id"] in QUESTS for c in ("_loc_name", "_npc_name_id")} - {0} - set(mobile["text"]))
    out["text_jp"] = [convert(pc["text"][i], schema["text_jp"]) for i in places]
    out["text_zh"] = [{**r, "_text": PLACES[r["_id"]]} for r in out["text_jp"]]
    return {**out, **media_rows(pc, mobile, schema, story)}


def media_rows(pc, mobile, schema, story):
    """剧情用到、手游表里没有的背景、曲子、插图。"""
    out = {}
    frames = [f for d in story.values() for f in d["dialogueFrames"]]
    used = {"background": {b["id"] for d in story.values() for b in d["backgrounds"]}, "bgm": {b["id"] for d in story.values() for b in d["bgm"]},
            "sprite": {f["avgImageID"] for f in frames}}
    for table, ids in used.items():
        out[table] = [convert(pc[table][i], schema[table]) for i in sorted(ids - {0} - set(mobile[table]))]
    return out


def missing(pc, mobile, story, rows):
    """用到而手游没有、我们也没加的编号。"""
    frames = [f for d in story.values() for f in d["dialogueFrames"]]
    used = {"text": {f["strID"] for f in frames} | {v for q in QUESTS for c in ("_name", "_client", "_descOnQualify", "_descOnPending", "_descOnComplete", "_descOnFail", "_stepDescsOnPending", "_stepDescsOnComplete")
                                                    for v in (pc["quest"][q][c] if isinstance(pc["quest"][q][c], list) else [pc["quest"][q][c]])},
            "avg_role_jp": {f["character"][k] for f in frames for k in ("charID", "speaker", "displayName")},
            "avg_face": {f["expression"] for f in frames}, "sfx": {f["sfx"]["id"] for f in frames},
            "trigger": {d["triggerID"] for d in story.values()} | {pc["quest"][q]["_triggerOnReward"] for q in QUESTS}}
    added = {t: {r["_id"] for r in rows.get(new, ())} for t, new in (("trigger", "trigger_JAPAN"), ("text", "text_jp"), ("avg_role_jp", "avg_role_jp"))}
    return {t: lost for t, ids in used.items() if (lost := sorted(ids - {0} - set(mobile[t]) - added.get(t, set())))}


def read_pc(folder, tables):
    import UnityPy
    out = {}
    for path in glob.glob(os.path.join(folder, "design", "*.unity3d")):
        for o in UnityPy.load(path).objects:
            if o.type.name == "MonoBehaviour" and (name := o.peek_name()) in tables:
                out[name] = {r["_id"]: r for r in o.read_typetree()["_rows"]}
    if set(tables) - set(out):
        raise SystemExit("PC 版设计包里没有这些表：%s" % sorted(set(tables) - set(out)))
    return out


def read_pc_stories(folder, ids):
    import UnityPy
    out = {}
    for path in glob.glob(os.path.join(folder, "data", "data_avg_data_*.unity3d")):
        for o in UnityPy.load(path).objects:
            if o.type.name == "MonoBehaviour" and (name := o.peek_name()).isdigit() and int(name) in ids:
                out[int(name)] = o.read_typetree()
    if set(ids) - set(out):
        raise SystemExit("PC 版没有这些剧情：%s" % sorted(set(ids) - set(out)))
    return out


def read_mobile(folder, schema):
    """设计包 → ({包文件名: {表: 行}})"""
    import UnityPy
    out = {}
    for path in sorted(glob.glob(os.path.join(folder, "design_bin_*.unity3d"))):
        tables = out[os.path.basename(path)] = {}
        for o in UnityPy.load(path).objects:
            if o.type.name == "TextAsset" and (name := o.peek_name()) in schema:
                script = o.read().m_Script
                tables[name] = export.read_table(script.encode("utf-8", "surrogateescape") if isinstance(script, str) else bytes(script), schema[name])
    return out


def story_bundle(template, out_path, story):
    """用手游的一个剧情包做新的剧情包：留下要用的几段，内容换成 PC 的，其余删掉。"""
    import UnityPy
    env = UnityPy.load(template)
    slots = [o for o in env.objects if o.type.name == "MonoBehaviour" and o.read_typetree()["m_Name"].isdigit()]
    if len(slots) < len(story):
        raise ValueError("模板剧情包只有 %d 段" % len(slots))
    names = {}
    for o, (number, d) in zip(slots, sorted(story.items())):
        old = o.read_typetree()
        o.save_typetree({**d, **{k: old[k] for k in ("m_GameObject", "m_Enabled", "m_Script")}, "m_Name": str(number)})
        names[o.path_id] = "assets/game/%s%d/%d.asset" % (AVG_DIR, number, number)
    pc_media.trim(env, names, os.path.basename(out_path))
    _rename_cab(env, pc_media.cab(os.path.basename(out_path)))
    with open(out_path, "wb") as f:
        f.write(env.file.save(packer="original"))
    got = {r["_id"]: r for r in avg_link.rows(open(out_path, "rb").read())}
    if set(got) != set(story):
        raise ValueError("读回来的剧情不对：%s" % sorted(set(got) ^ set(story)))
    return [got[i] for i in sorted(got)]


def floor_bundle(template, out_path, texts):
    """用手游的楼层包（字节）做新的楼层包：同上。"""
    import UnityPy
    env = UnityPy.load(template)
    slots = [o for o in env.objects if o.type.name == "TextAsset"]
    if len(slots) < len(texts):
        raise ValueError("模板楼层包只有 %d 层" % len(slots))
    names = {}
    for o, (name, text) in zip(slots, sorted(texts.items())):
        o.save_typetree({**o.read_typetree(), "m_Name": name, "m_Script": text})
        names[o.path_id] = "assets/game/%s%s.txt" % (pc_dungeon.FLOOR_DIR, name)
    pc_media.trim(env, names, os.path.basename(out_path))
    _rename_cab(env, pc_media.cab(os.path.basename(out_path)))
    with open(out_path, "wb") as f:
        f.write(env.file.save(packer="original"))
    with open(out_path, "rb") as f:
        if dungeon_floors.read_bundle(f.read()) != texts:
            raise ValueError("读回来的楼层不对")


def register(src, dst, entries, now):
    """holder 里登记新包：entries = {包: ([资源路径], 大小 KB)}。先去掉上一次登记的。"""
    import UnityPy
    env = UnityPy.load(src)
    obj = next(o for o in env.objects if o.type.name == "MonoBehaviour")
    tree = obj.read_typetree()
    mapping, versions = tree["_mappingPathSerializeDic"], tree["_assetBundleVersionSerializeDic"]
    fresh = {key: next_version(versions, key, now) for key in entries}
    for key, (paths, size) in entries.items():
        for path in paths:
            drop_registered(mapping, path)
        drop_registered(versions, key)
        mapping["_keys"] += paths
        mapping["_values"] += [key] * len(paths)
        versions["_keys"].append(key)
        versions["_values"].append({"_version": fresh[key], "_checksum": 0, "_fileSize": size})
    obj.save_typetree(tree)
    with open(dst, "wb") as f:
        f.write(env.file.save(packer="original"))
    return fresh


def art(story, tables, have):
    """要从 PC 版拿的 (图名, 曲名, 立绘目录)：剧情用到、手游没有登记（或者登记的是我们上一次做的包）的。have = {资源路径: 包}"""
    def ours(path):
        return have.get(path.lower(), pc_media.IMAGE_KEY).startswith((pc_media.IMAGE_KEY, pc_media.MUSIC_KEY, pc_media.BUST_KEY))
    images = {tables["background"][b["id"]]["_bgName"] for d in story.values() for b in d["backgrounds"]}
    images |= {tables["sprite"][f["avgImageID"]]["_sprite"] for d in story.values() for f in d["dialogueFrames"] if f["avgImageID"]}
    songs = {tables["bgm"][b["id"]]["_bgmName"].rsplit(".", 1)[0] for d in story.values() for b in d["bgm"]}
    busts = {tables["avg_role_jp"][i]["_folderName"] for d in story.values() for f in d["dialogueFrames"] if (i := f["character"]["charID"])} - {""}
    return (sorted(n for n in images if ours(pc_media.IMAGE_DIR + n + ".prefab")), sorted(n for n in songs if ours("audio/bgm/%s.ogg" % n)),
            sorted(n for n in busts if ours("%s%s/%s_avg.prefab" % (pc_media.BUST_DIR, n, n))))


def tiles(story, roles, faces):
    """{立绘目录: 剧情用到的表情图块}"""
    out = {}
    for d in story.values():
        for f in d["dialogueFrames"]:
            folder = roles[f["character"]["charID"]]["_folderName"] if f["character"]["charID"] else ""
            if folder and f["expression"]:
                out.setdefault(folder, set()).add("%s_%s" % (folder, faces[f["expression"]]["_faceName"]))
    return out


def dead_ends(stages, links, triggers):
    """放不出来或者播完客户端会卡住的剧情关。"""
    fired = lambda r: {r["_trigger"], *r["_optionTriggers"]} - {0}
    return [r["_id"] for r in stages if not r["_type"] and (r["_action"] not in links or fired(links[r["_action"]]) - set(triggers))]


def holder_paths(holder):
    mapping = holder_tree(holder)["_mappingPathSerializeDic"]
    return {k.lower(): v for k, v in zip(mapping["_keys"], mapping["_values"])}


def both_sides(name, server, client, new):
    """新行加进服务器的表和客户端的表。历史活动关卡在客户端没有日期窗，服务器的留着（见 training_event_open.py）。"""
    ids = {r["_id"] for r in new}
    server, client = ([r for r in rows if r["_id"] not in ids] + [dict(r) for r in new] for rows in (server, client))
    if name == training_event_open.TABLE:
        training_event_open.convert(client)
    return server, client


def build(a):
    with open(os.path.join(HERE, "schema.json"), encoding="utf-8") as f:
        schema = json.load(f)
    pc = read_pc(a.pc, sorted((set(TABLES.values()) - {None}) | {"item", "role_model_info"}))
    ending = stories(triggers(pc["trigger"], QUESTS))
    moved = pc_events.copies(pc)
    story = {moved.get(i, i): {**d, "triggerID": 0} if i in moved else d for i, d in read_pc_stories(a.pc, [*ending, *moved]).items()}
    bundles = read_mobile(a.bundles, schema)
    table = {name: rows for tables in bundles.values() for name, rows in tables.items()}
    mobile = {}
    for name in ("quest", "trigger", "avg_replay", "background", "bgm", "sprite", "text", "district_event", "avg_role_jp", "avg_role_zh", "avg_face", "sfx", "text_zh", "role", "role_model_info", "giftbox", "item"):
        source = "text_jp" if name == "text" else name
        mobile[name] = {r["_id"]: r for t in (source, name + "_JAPAN") for r in table.get(t, ())}
    rows = new_rows(pc, mobile, schema, story)
    for name, new in pc_events.new_rows(pc, mobile, {i: story[i] for i in moved.values()}).items():
        rows[name] = rows.get(name, []) + [convert(r, schema[name]) for r in new]
    original = dungeon_floors.obb_bundle(a.obb)
    own_floors = dungeon_floors.read_bundle(original)
    grids = dungeon_floors.grids(map(dungeon_floors.parse, own_floors.values()))
    floors, new = pc_dungeon.build(*pc_dungeon.read(a.pc, {f for pair in pc_dungeon.PLACES.values() for f in pair}), pc, mobile, grids, lambda text: not dungeon_floors.cut_off(dungeon_floors.parse(text)))
    if taken := {n.split("_")[0] for n in floors} & {n.split("_")[0] for n in own_floors}:
        raise SystemExit("移来的楼层号手游已经用了：%s" % sorted(taken))
    new["giftbox"] = [r for r in new["giftbox"] if r["_id"] not in mobile["giftbox"] or pc_event_dungeon.ported(r["_id"])]             # 手游有的用手游的数
    installed = any(r["_id"] == pc_dungeon.EVENT + pc_event_dungeon.QUARTZ for r in table["event_dungeon"])                     # 装过一次的，那些号就是自己的
    if not installed and (taken := pc_event_dungeon.taken(new["text_jp"], mobile["text"], mobile["text_zh"])):
        raise SystemExit("新文本号手游已经用了：%s" % taken)
    lineups = new.pop(pc_dungeon.LINEUP)
    for name, more in new.items():
        rows[name] = rows.get(name, []) + [convert(r, schema[name]) for r in more]
    lost = missing(pc, mobile, story, rows)
    if lost:
        raise SystemExit("手游缺这些行：%s" % lost)
    for sub in ("design", "data", "holder", "server"):
        os.makedirs(os.path.join(a.out, sub), exist_ok=True)

    with open(os.path.join(a.out, "server", pc_dungeon.LINEUP + ".json"), "w", encoding="utf-8") as f:
        json.dump(lineups, f, separators=(",", ":"))
    changed = {}
    for name, new in rows.items():
        with open(os.path.join(a.tables, name + ".json"), encoding="utf-8") as f:
            server, changed[name] = both_sides(name, json.load(f), table[name], new)
        with open(os.path.join(a.out, "server", name + ".json"), "w", encoding="utf-8") as f:
            json.dump(server, f, ensure_ascii=False, separators=(",", ":"))
    for path, tables in bundles.items():
        part = {t: changed[t] for t in tables if t in changed}
        if part:
            pack.patch_bundle(os.path.join(a.bundles, path), os.path.join(a.out, "design", path), part)

    source = avg_link.bundles(a.obb, a.cache)
    found = {n: list(avg_link.rows(raw)) for n, raw in source.items()}
    links = story_bundle(source[max(found, key=lambda n: len(found[n]))], os.path.join(a.out, AVG_KEY), story)
    old = {r["_id"]: r for part in found.values() for r in part}
    played = {r["_id"]: r for r in [*old.values(), *links]}
    stuck = dead_ends(rows["training_event_JAPAN"], played, {*mobile["trigger"], *(r["_id"] for r in rows["trigger_JAPAN"])})
    if stuck:
        raise SystemExit("这些关卡的剧情没有，或者播完要发的触发器没有：%s" % stuck)
    with open(os.path.join(a.out, "server", "avg_link.json"), "w", encoding="utf-8") as f:
        json.dump([played[i] for i in sorted(played)], f, separators=(",", ":"))

    packs = pc_dungeon.bundles(floors)
    for key, texts in packs.items():
        floor_bundle(original, os.path.join(a.out, key), texts)

    entries = {AVG_KEY: ["%s%d/%d.asset" % (AVG_DIR, i, i) for i in story],
               **{key: ["%s%s.txt" % (pc_dungeon.FLOOR_DIR, name) for name in sorted(texts)] for key, texts in packs.items()}}
    roles = {**mobile["avg_role_jp"], **{r["_id"]: r for r in rows["avg_role_jp"]}}
    images, songs, busts = art(story, {t: {**mobile[t], **{r["_id"]: r for r in rows[t]}} for t in ("background", "bgm", "sprite", "avg_role_jp")}, holder_paths(a.holder))
    busts = sorted({*busts, *pc_media.richer_busts(a.pc, a.obb, a.cache, {k: v for k, v in tiles(story, roles, mobile["avg_face"]).items() if k not in busts})})
    entries.update(pc_media.build(a.pc, a.obb, a.cache, a.out, images, songs, busts))
    register(a.holder, os.path.join(a.out, "holder", "assetbundleHolder.unity3d"),
             {k: (v, math.ceil(os.path.getsize(os.path.join(a.out, k)) / 1024)) for k, v in entries.items()}, time.time())
    return rows, story, entries


def main():
    ap = argparse.ArgumentParser(description="PC 版主线结局和后期活动剧情 → 手游")
    ap.add_argument("--pc", required=True)
    ap.add_argument("--obb", required=True)
    ap.add_argument("--cache")
    ap.add_argument("--bundles", default=os.path.join(DATA, "overlay", "design"))
    ap.add_argument("--tables", default=os.path.join(DATA, "design"), help="服务器现在读的表")
    ap.add_argument("--holder", default=os.path.join(DATA, "overlay", "holder", "assetbundleHolder.unity3d"))
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rows, story, entries = build(a)
    print("加行：%s；剧情 %d 段" % ("、".join("%s %d" % (t, len(r)) for t, r in rows.items()), len(story)))
    for key, paths in entries.items():
        print("  %s：%d 个，%d KB" % (key, len(paths), os.path.getsize(os.path.join(a.out, key)) // 1024))


if __name__ == "__main__":
    main()
