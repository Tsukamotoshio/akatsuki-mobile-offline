# -*- coding: utf-8 -*-
r"""一键生成 servers/ 运行数据：按依赖顺序跑全部导出脚本（只编排，不改各脚本的生成逻辑）

两种用法：
    uv run --with UnityPy==1.25.4 python servers\build_all.py --assets <AssetBundles 目录>
        用公开的终版资源（archive.org 的 AssetBundles.zip 解出来的目录）。先在仓库根建 webroot\：
        全部文件硬链接到 --assets（不在同一分区就复制），design\ 下的设计包是实体副本——
        玩法补丁（fix_helper_id、patch_scraft）会原地改 design_2，不能写穿到原件。
        客户端也要读这份打过补丁的资源（补丁服直接发 webroot；--patch localhost 时让客户端旁边的
        AssetBundles 指向它）。
    uv run --with UnityPy==1.25.4 python servers\build_all.py
        仓库根已经有自己准备好的 webroot\（原作者的布局）：直接在它上面打补丁、导出。

其它参数：
    --skip-patches   不打玩法补丁
    --list           只列出步骤
    --from NAME      从某一步开始（前面的导出步骤认为已经跑过；带 --assets 时副本是新建的，补丁照样打）

依赖顺序见 docs（M5-A1 盘点）：design_data / section_floors 由几个脚本依次写，顺序不能乱。
已提交的手写配置（event_sections.json、tutorials.json）有导出脚本，但以仓库里的版本为准：
脚本写出的内容和仓库不同时，恢复仓库版本并提示。
"""
import argparse
import io
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WEBROOT = os.path.join(ROOT, "webroot")
INCOMING = os.path.join(ROOT, "_incoming")
MARK = ".build_all_mirror"  # webroot 是 build_all 建的副本
COPY_DIRS = ("design",)       # 这些子目录放实体副本（补丁会原地改）

# 玩法补丁：fix_helper_id 每次从 _incoming 的备份重打，必须在 patch_scraft 之前
PATCHES = ["fix_helper_id.py", "patch_scraft.py"]
# 被 fix_helper_id / patch_scraft 当作"原件"的备份；副本模式下每次重建副本后作废
PATCH_BACKUPS = ["design_2.backup.unity3d", "design_2.unity3d.bak_scraft"]

STEPS = [
    # 有先后依赖的
    "build_design_json.py", "_build_world_event.py",          # design_data.json（后者补列）
    "build_login_bonus.py", "build_endless_tower.py",
    "build_text_full.py",                                     # text_full.json
    "build_section_floors.py", "_build_floors_v2.py",         # section_floors.json 依次覆盖（v2 末尾套 _floors_overrides）
    # _build_event_sections.py 不跑：它也写 section_floors.json，会把 v2 的多变体链冲成单张；
    # 它产出的 event_sections.json 以仓库里的手写版为准
    "build_explore_runs.py",
    "build_floor_interacts.py", "build_floor_mobs.py",        # 读 section_floors / explore_runs
    "build_training_events.py", "build_trigger_mobs.py",
    "_dev_role_battle_info.py",                               # 读 text_full
    "build_tower_mobs.py",                                    # 读 endless_tower / role_battle_info / text_full
    "build_mob_skills.py",                                    # 读 floor_mobs / trigger_mobs / role_battle_info
    "build_explore_sections.py",
    "build_daily_sites.py", "build_item_catalog.py",          # 读 design_data / text_full / explore_*
    # 只读设计包、互不依赖的
    "_build_ep_data.py", "_build_event_dungeon.py", "_build_item_battle.py",
    "_build_monster_book.py",
    "build_orbment_data.py",                                  # 也写 orbment_defaults.json（完整版），必须在上一个之后
    "_build_role_stats.py", "_dev_dump_progressive.py",
    "build_achv_meta.py", "build_battle_meta.py", "build_dgn_result_bonus.py",
    "build_gacha_boxes.py", "build_level_curve.py", "build_quartz_upgrade.py",
    "build_role_advance.py", "build_role_defs.py", "build_role_shop.py",
    "build_role_training.py", "build_shop_events.py", "build_shop_meta.py",
    "build_skill_adds.py", "build_tutorials.py",
    "build_equipment_tables.py", "build_role_disband.py",
    "dev_dump_craft_learning.py", "dev_dump_more.py",
]
# 随 #10 / #11 进来的脚本：还没合进来时跳过（提示一句），合进来后自动跑
OPTIONAL = {"build_orbment_data.py", "build_equipment_tables.py", "build_role_disband.py"}
HANDWRITTEN = ["event_sections.json", "tutorials.json"]


def mirror(src, dst):
    """dst 成为 src 的副本：普通文件硬链接，COPY_DIRS 下实体复制。返回 (链接, 复制) 数。"""
    linked = copied = 0
    for d, _, files in os.walk(src):
        rel_d = os.path.relpath(d, src)
        top = rel_d.split(os.sep)[0]
        os.makedirs(os.path.join(dst, rel_d), exist_ok=True)
        for f in files:
            s, t = os.path.join(d, f), os.path.join(dst, rel_d, f)
            if os.path.exists(t):
                os.remove(t)
            if top in COPY_DIRS:
                shutil.copy2(s, t)
                copied += 1
                continue
            try:
                os.link(s, t)
                linked += 1
            except OSError:
                shutil.copy2(s, t)
                copied += 1
    with open(os.path.join(dst, MARK), "w", encoding="utf-8") as f:
        f.write(os.path.abspath(src))
    return linked, copied


def prepare_webroot(assets):
    if os.path.exists(WEBROOT) and not os.path.exists(os.path.join(WEBROOT, MARK)):
        raise SystemExit("%s 已存在，而且不是 build_all 建的副本——不覆盖。"
                         "要用自己的 webroot 就去掉 --assets；要重建就先挪走它" % WEBROOT)
    if os.path.isdir(WEBROOT):
        shutil.rmtree(WEBROOT)
    t = time.time()
    linked, copied = mirror(assets, WEBROOT)
    print("webroot 副本 ← %s：硬链接 %d，实体复制 %d（%.0f 秒）" % (assets, linked, copied, time.time() - t))
    for b in PATCH_BACKUPS:  # 副本是新的，旧备份作废
        p = os.path.join(INCOMING, b)
        if os.path.exists(p):
            os.remove(p)


def run(script, *args):
    t = time.time()
    r = subprocess.run([sys.executable, os.path.join(HERE, script), *args], cwd=HERE,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = r.stdout.decode("utf-8", "replace")
    if r.returncode != 0:
        print(out[-3000:])
        raise SystemExit("出错，已停止：%s（退出码 %d）" % (script, r.returncode))
    print("  %-28s %3.0f 秒" % (script, time.time() - t))


def main():
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace", line_buffering=True)
    ap = argparse.ArgumentParser(description="一键生成 servers/ 运行数据")
    ap.add_argument("--assets", help="公开终版资源目录（AssetBundles）；不给就用仓库根现有的 webroot")
    ap.add_argument("--skip-patches", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--from", dest="start")
    a = ap.parse_args()

    steps = list(STEPS)
    if a.list:
        print("补丁：" + " → ".join(PATCHES))
        print("\n".join("%2d %s" % (i + 1, s) for i, s in enumerate(steps)))
        return
    if a.start:
        if a.start not in steps:
            raise SystemExit("没有这一步：%s" % a.start)
        steps = steps[steps.index(a.start):]
    absent = [s for s in PATCHES + steps if not os.path.exists(os.path.join(HERE, s))]
    missing = [s for s in absent if s not in OPTIONAL]
    if missing:
        raise SystemExit("缺少脚本：%s" % ", ".join(missing))
    if absent:
        print("跳过还没有的脚本：%s" % ", ".join(absent))
        steps = [s for s in steps if s not in absent]

    t0 = time.time()
    if a.assets:
        if not os.path.isdir(os.path.join(a.assets, "design")):
            raise SystemExit("%s 下没有 design\\——不像资源目录" % a.assets)
        prepare_webroot(a.assets)
    elif not os.path.isdir(os.path.join(WEBROOT, "design")):
        raise SystemExit("仓库根没有 webroot\\design——用 --assets 指定公开资源目录")
    os.makedirs(INCOMING, exist_ok=True)

    # --assets 每次都重建副本（未打补丁），所以即使带 --from 也要打；
    # 只有沿用现有 webroot 从中途继续时，才认为补丁已经打过
    if not a.skip_patches and (a.assets or not a.start):
        print("玩法补丁：")
        for p in PATCHES:
            run(p)

    kept = {}
    for h in HANDWRITTEN:
        p = os.path.join(HERE, h)
        if os.path.exists(p):
            kept[h] = open(p, "rb").read()

    print("导出（%d 步）：" % len(steps))
    for s in steps:
        run(s)

    for h, data in kept.items():
        p = os.path.join(HERE, h)
        if open(p, "rb").read() != data:
            with open(p, "wb") as f:
                f.write(data)
            print("  %s：导出脚本写出的内容和仓库里的不同，保留仓库版本（手写配置）" % h)
    print("完成，共 %.0f 秒" % (time.time() - t0))


if __name__ == "__main__":
    main()
