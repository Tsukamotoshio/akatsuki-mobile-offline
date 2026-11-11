"""把旧实现（legacy/）的运行数据从手游设计表重新生成一遍（"数据换源"）。

旧实现现在读的 legacy/*.json 是照 PC 版资源导出的，和手游对不上（数值、内容都不同，新号过不了序章）。
旧实现的导出脚本读的列名和手游导出的列名一样，所以不改脚本，只换它们读到的东西：
在一个临时的构建目录里放旧脚本的副本和一个假的 UnityPy（shim/UnityPy），让脚本读到手游的表。

用法（在仓库根）：
  python tools/jp_mobile/legacy_data/build.py            生成到 tools/jp_mobile/data/legacy_json/
  python tools/jp_mobile/legacy_data/build.py --install  生成后装进 legacy/（原来的文件先备份到 data/legacy_pc_backup/）
  python tools/jp_mobile/legacy_data/build.py --restore  把备份装回去，并删掉装入时多出来的文件
  --only a.py b.py   只跑这几个脚本（调试用）；--list 只列出步骤
先要有手游设计表的导出（tools/jp_mobile/data/design/*.json，design/export.py 生成）。

目录都固定在 tools/jp_mobile/data/ 下（被忽略；每次运行会清空重建，所以不做成参数）：legacy_build 构建目录、
legacy_json 输出、legacy_pc_backup 备份。构建目录的样子照旧脚本的要求（它们按 ROOT/servers、ROOT/webroot 找文件）：
  <work>/servers/         legacy/*.py + 入库的手写 json + 假的 UnityPy
  <work>/webroot/design/  每张表一个空的 <表名>.tbl
  <work>/tools/loc        仓库里的 tools/loc（个别脚本要）

还读不到的（脚本会失败或输出是空的，汇总里会列出来）：楼层、剧情这些设计表以外的资源包，以及脚本里写死 PC 编号的地方。
旧脚本顺带重写的入库手写文件（tutorials.json 等）不装入：legacy/ 里入库的文件不动，汇总里会列出来，要用手游版的在桥里另行处理。
原作者的数据补丁不带过来：build_design_json.py 的 trigger_patch 会改几行触发器和一个任务的推荐等级，这里按原表写回去。
"""
import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
MOBILE = os.path.dirname(HERE)                       # tools/jp_mobile
REPO = os.path.dirname(os.path.dirname(MOBILE))
LEGACY = os.path.join(MOBILE, "legacy")
WORK = os.path.join(MOBILE, "data", "legacy_build")
OUT = os.path.join(MOBILE, "data", "legacy_json")
BACKUP = os.path.join(MOBILE, "data", "legacy_pc_backup")
INSTALLED = "installed.json"                         # 备份目录里记着装入过哪些文件，restore 用
REGIONS = ("_jp", "_zh", "_JAPAN", "_CNAN", "_CNCH", "_CNIOS", "_ZHTW")

# 顺序有讲究：前半是旧 build_all.py 的 STEPS（后面的读前面写出的文件），后半是它没列、但运行时要读的。
STEPS = [
    "build_design_json.py", "_build_world_event.py", "build_login_bonus.py", "build_endless_tower.py",
    "build_text_full.py", "build_section_floors.py", "_build_floors_v2.py", "build_explore_runs.py",
    "build_floor_interacts.py", "build_floor_mobs.py", "build_training_events.py", "build_trigger_mobs.py",
    "_dev_role_battle_info.py", "build_tower_mobs.py", "build_mob_skills.py", "build_explore_sections.py",
    "build_daily_sites.py", "build_item_catalog.py", "_build_ep_data.py", "_build_event_dungeon.py",
    "_build_item_battle.py", "_build_monster_book.py", "build_orbment_data.py", "_build_role_stats.py",
    "_dev_dump_progressive.py", "build_achv_meta.py", "build_battle_meta.py", "build_dgn_result_bonus.py",
    "build_gacha_boxes.py", "build_level_curve.py", "build_quartz_upgrade.py", "build_role_advance.py",
    "build_role_defs.py", "build_role_shop.py", "build_role_training.py", "build_shop_events.py",
    "build_shop_meta.py", "build_skill_adds.py", "build_tutorials.py", "build_equipment_tables.py",
    "build_role_disband.py", "dev_dump_craft_learning.py", "dev_dump_more.py",
    "build_status_meta.py", "build_skill_passives.py", "build_star_data.py", "build_attr_tables.py",
    "build_role_species.py", "build_guild_tables.py", "build_challenge_rewards.py", "build_skill_range.py",
    "build_skill_targets.py", "build_skill_names.py", "build_element_data.py", "build_status_resist.py",
    "build_mq_effects.py", "build_training_food_drops.py", "build_royale_rosters.py", "build_role_sizes.py",
    "build_auto_arts_data.py", "build_skill_passive_texts.py", "build_passive_enemy_debuffs.py",
    "build_passive_named_buffs.py", "build_passive_text_effects.py", "build_dispel_skills.py",
    "build_role_name_cache.py", "build_airship_data.py",
]
# build_design_json.py 的 trigger_patch 改掉的行（原作者给 PC 版做的玩法调整）：按原表写回
PATCHED = {"trigger": (110097, 20318, 20368, 37007, 380007), "quest": (10518,)}


def table_names(design):
    names = set()
    for f in os.listdir(design):
        if f.endswith(".json"):
            name = f[:-5]
            for suffix in REGIONS:
                if name.endswith(suffix):
                    name = name[:-len(suffix)]
                    break
            names.add(name)
    return sorted(names)


def tracked_data():
    """legacy/ 里入库的手写数据文件（导出的数据都被忽略，不在这个列表里）。"""
    out = subprocess.run(["git", "ls-files", "*.json", "*.tsv"], cwd=LEGACY, capture_output=True, text=True, check=True)
    return [f for f in out.stdout.split() if "/" not in f]


def prepare(work, design):
    if os.path.isdir(work):
        shutil.rmtree(work)
    servers = os.path.join(work, "servers")
    os.makedirs(os.path.join(work, "webroot", "design"))
    os.makedirs(servers)
    for f in os.listdir(LEGACY):
        if f.endswith(".py"):
            shutil.copy2(os.path.join(LEGACY, f), servers)
    for f in tracked_data():
        shutil.copy2(os.path.join(LEGACY, f), servers)
    shutil.copytree(os.path.join(HERE, "shim", "UnityPy"), os.path.join(servers, "UnityPy"))
    for name in table_names(design) + ["design_0.unity3d"]:      # 后一个：给按 design_*.unity3d 通配找设计包的脚本
        open(os.path.join(work, "webroot", "design", name if "." in name else name + ".tbl"), "w").close()
    loc = os.path.join(REPO, "tools", "loc")
    if os.path.isdir(loc):
        shutil.copytree(loc, os.path.join(work, "tools", "loc"))
    else:
        os.makedirs(os.path.join(work, "tools", "loc"))
    # 有的脚本先 import tools/loc/unitypy_fix（给真 UnityPy 打的补丁，会 import 它的内部模块）：换成空的
    with open(os.path.join(work, "tools", "loc", "unitypy_fix.py"), "w", encoding="utf-8") as f:
        f.write("# 构建目录里用的是假的 UnityPy，不需要补丁" + os.linesep)
    return servers


def run_step(servers, script, design):
    """跑一个导出脚本。返回 (成败, 输出的最后一行)；脚本不在（旧实现更新后改了名）也算失败。"""
    if not os.path.exists(os.path.join(servers, script)):
        return False, "脚本不存在"
    env = dict(os.environ, MOBILE_DESIGN=design, PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, script], cwd=servers, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    lines = [ln for ln in r.stdout.decode("utf-8", "replace").strip().splitlines() if ln.strip()]
    return r.returncode == 0, (lines[-1].strip() if lines else "")


def nonzero(row):
    """和 build_design_json.py 的同名函数一样：去掉零值字段。"""
    return {k: v for k, v in row.items() if v not in (0, None, "", False) and not (isinstance(v, list) and not any(v))}


def shim():
    """假的 UnityPy（只用它的合并读表）。按文件路径加载成别的名字，不碰 sys.path，也不和真的 UnityPy 撞名。"""
    spec = importlib.util.spec_from_file_location("legacy_data_shim", os.path.join(HERE, "shim", "UnityPy", "__init__.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def undo_patches(servers, design):
    """把 trigger_patch 改过的行按手游原表写回 design_data.json（补丁只改已有的行，不会多出行）。返回写回的行数。"""
    path = os.path.join(servers, "design_data.json")
    if not os.path.exists(path):
        return 0
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    rows, fixed = shim().rows, 0
    for table, ids in PATCHED.items():
        original = {r["_id"]: r for r in rows(table, design)}
        for rid in ids:
            if str(rid) in data.get(table, {}) and rid in original:
                data[table][str(rid)] = nonzero(original[rid])
                fixed += 1
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    return fixed


def is_data(name):
    return name.endswith((".json", ".tsv")) and not name.startswith("save_state")       # 存档永远不碰


def same_bytes(a, b):
    with open(a, "rb") as fa, open(b, "rb") as fb:
        return fa.read() == fb.read()


def collect(servers, out):
    """把构建目录里生成的数据文件收到 out。返回 (收了的文件名, 脚本重写过但不收的入库文件名)。"""
    handwritten = set(tracked_data())
    if os.path.isdir(out):
        shutil.rmtree(out)
    os.makedirs(out)
    made = sorted(f for f in os.listdir(servers) if is_data(f) and f not in handwritten)
    for f in made:
        shutil.copy2(os.path.join(servers, f), out)
    rewritten = sorted(f for f in handwritten
                       if os.path.exists(os.path.join(servers, f)) and os.path.exists(os.path.join(LEGACY, f))
                       and not same_bytes(os.path.join(servers, f), os.path.join(LEGACY, f)))
    return made, rewritten


def runtime_files(legacy=None):
    """legacy/ 里被忽略的数据文件：旧实现运行时要读的那些（存档除外）。"""
    handwritten = set(tracked_data())
    return sorted(f for f in os.listdir(legacy or LEGACY) if is_data(f) and f not in handwritten)


def install(out, legacy=None, backup=None):
    """备份 legacy/ 里现有的导出数据（只在还没有备份时做，免得第二次把手游版当成 PC 版备份），再装入新生成的。
    备份先写到临时目录、全部写完再改名：中途被打断不会留下一个半截的"已备份"。"""
    legacy, backup = legacy or LEGACY, backup or BACKUP
    if not os.path.isdir(backup):
        tmp = backup + ".tmp"
        if os.path.isdir(tmp):
            shutil.rmtree(tmp)
        os.makedirs(tmp)
        for f in runtime_files(legacy):
            shutil.copy2(os.path.join(legacy, f), tmp)
        os.replace(tmp, backup)
        print("原来的数据已备份到", backup)
    files = sorted(f for f in os.listdir(out) if is_data(f))
    with open(os.path.join(backup, INSTALLED), "w", encoding="utf-8") as f:
        json.dump(files, f)
    for name in files:
        shutil.copy2(os.path.join(out, name), legacy)
    print("已装入 %d 个文件到 %s" % (len(files), legacy))


def restore(legacy=None, backup=None):
    """把备份装回去；装入时多出来的（备份里没有的）文件删掉，免得两套数据混着用。"""
    legacy, backup = legacy or LEGACY, backup or BACKUP
    if not os.path.isdir(backup):
        raise SystemExit("没有备份（%s）" % backup)
    saved = sorted(f for f in os.listdir(backup) if is_data(f) and f != INSTALLED)
    manifest = os.path.join(backup, INSTALLED)
    installed = []
    if os.path.exists(manifest):
        with open(manifest, encoding="utf-8") as f:
            installed = json.load(f)
    for name in installed:
        if name not in saved and is_data(name) and os.path.exists(os.path.join(legacy, name)):
            os.remove(os.path.join(legacy, name))
    for name in saved:
        shutil.copy2(os.path.join(backup, name), legacy)
    print("已从备份装回 %d 个文件" % len(saved))


def main():
    ap = argparse.ArgumentParser(description="从手游设计表重新生成旧实现的运行数据")
    ap.add_argument("--design", default=os.path.join(MOBILE, "data", "design"), help="手游设计表导出目录（只读）")
    ap.add_argument("--only", nargs="+", metavar="脚本")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--restore", action="store_true")
    a = ap.parse_args()
    if a.only and a.install:
        raise SystemExit("--only 只生成一部分文件，不能和 --install 一起用")
    if a.list:
        print("\n".join(STEPS))
        return
    if a.restore:
        restore()
        return
    if not os.path.isdir(a.design) or not table_names(a.design):
        raise SystemExit("没有手游设计表：%s（先跑 design/export.py）" % a.design)
    servers = prepare(WORK, a.design)
    failed = []
    for script in a.only or STEPS:
        ok, last = run_step(servers, script, a.design)
        print("%s %-34s %s" % ("  " if ok else "✗ ", script, last[:110]))
        if not ok:
            failed.append(script)
    print("撤销原作者的数据补丁：%d 行" % undo_patches(servers, a.design))
    made, rewritten = collect(servers, OUT)
    missing = [f for f in runtime_files() if f not in made]
    print("\n生成 %d 个文件 → %s" % (len(made), OUT))
    print("失败的脚本（%d）：%s" % (len(failed), " ".join(failed) or "无"))
    print("legacy/ 里现有、这次没生成的（%d）：%s" % (len(missing), " ".join(missing) or "无"))
    print("脚本重写了、但不装入的入库文件（%d）：%s" % (len(rewritten), " ".join(rewritten) or "无"))
    if a.install:
        install(OUT)


if __name__ == "__main__":
    main()
