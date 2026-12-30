"""从自备的原版文件一键生成服务器和客户端要用的全部数据，最后做出装上就能玩的 APK（服务器在里面）。

只编排：每一步都是一个单独能跑的脚本，规则和做法看各脚本开头的说明。

用法（在哪个目录都行）：
  python tools/jp_mobile/build_all.py --cache <整机数据的 files 目录> --obb <main.360.com.userjoy.brcmjp.obb>
         [--apk <brcmjp-1.1.52.360.apk>] [--tw-obb <台服 main.201.com.userjoy.brcm.obb>] [--host <电脑地址>] [--java java.exe]
  给了 --tw-obb 做繁中版，没给做日文版。没给 --apk 就不改包，只生成数据。
  给了 --pc（PC 版 1.9.6 的 AssetBundles 目录）就加上手游没有的主线结局（921–932、981–986）和后期活动（剧情和战斗关）、独有的探索地。
  给了 --host 时服务器不装进 APK，客户端连这个地址上的电脑（开发用；用 run_servers.py 起服务器，模拟器里电脑是 10.0.2.2）。
  --list 列出步骤；--from <步骤> 从某一步接着做（前面的认为已经做完）；--no-fetch 不联网（用上次下载的 wiki 页面和横幅）。
  wiki 页面下载过一次就一直用，要更新先删掉 data/gacha_wiki.html。

输出都在 data/（被忽略）：data/design 服务器读的表、data/overlay 补丁服先找的覆盖目录、data/build 中间文件和改好的 APK。
重复运行结果一样；存档、账号和 config/ 里别的设置不动。
"""
import argparse
import csv
import glob
import os
import shutil
import subprocess
import sys
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
DATA = os.path.join(HERE, "data")
TABLES, OVERLAY, WORK = (os.path.join(DATA, x) for x in ("design", "overlay", "build"))
FILES = os.path.join(WORK, "files")                                   # 改过的设计包放这里，下载缓存不动
MANUAL = os.path.join(REPO, "tools", "loc_tc", "manual")
ATLASES = os.path.join("ngui", "atlases")
HOLDER = os.path.join("holder", "assetbundleHolder.unity3d")


class Build:
    def __init__(self, a):
        self.a = a

    def run(self, script, *args):
        subprocess.run([sys.executable, os.path.join(HERE, script), *args], check=True, stdin=subprocess.DEVNULL,
                       env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"})

    def tables(self):
        """设计表 → data/design/*.json（下载缓存里的设计包比 OBB 里的新）"""
        self.run("design/export.py", "--bundles", os.path.join(self.a.cache, "design"))

    def story(self):
        """每段剧情接什么 → data/design/avg_link.json"""
        self.run("design/avg_link.py", "--obb", self.a.obb, "--cache", self.a.cache)

    def files(self):
        """要改的包先拷出来"""
        shutil.rmtree(FILES, ignore_errors=True)
        for part in ("design", "holder", ATLASES):
            shutil.copytree(os.path.join(self.a.cache, part), os.path.join(FILES, part))

    def switches(self):
        """打开放置奖励；充值页"""
        design = os.path.join(FILES, "design")
        self.run("design/system_switch.py", "--bundles", design, "--out", design)
        self.run("design/mall_charge.py", "--bundles", design, "--out", design)
        for path in glob.glob(os.path.join(design, "*.json")):
            shutil.move(path, os.path.join(TABLES, os.path.basename(path)))

    def gacha(self):
        """历史卡池：wiki 日期 → 补缺的池 → 封面"""
        page = os.path.join(DATA, "gacha_wiki.html")
        self.run("design/gacha_wiki.py", *(["--no-fetch"] if self.a.no_fetch or os.path.exists(page) else []))
        self.run("design/gacha_extra.py")
        self.run("design/gacha_covers.py", "--files", FILES, "--out", OVERLAY, "--obb", self.a.obb, *(["--tw-obb", self.a.tw_obb] if self.a.tw_obb else []),
                 *(["--no-fetch"] if self.a.no_fetch else []))
        shutil.move(os.path.join(OVERLAY, "gacha_box_JAPAN.json"), os.path.join(TABLES, "gacha_box_JAPAN.json"))

    def events(self):
        """历史活动关卡改由服务器开关"""
        self.run("design/training_event_open.py", "--bundles", os.path.join(FILES, "design"), "--out", os.path.join(OVERLAY, "design"))

    def chinese(self):
        """繁中文本、图片、BC 提示"""
        if not self.a.tw_obb:
            print("没给 --tw-obb：做日文版")
            return
        official, done = os.path.join(WORK, "tw_text.csv"), os.path.join(WORK, "tc")
        tw_text(self.a.tw_obb, official)
        self.run("design/text_tc.py", "--bundles", os.path.join(OVERLAY, "design"), "--out", done, "--first", os.path.join(MANUAL, "mobile_text_manual.csv"),
                 "--csv", os.path.join(MANUAL, "text_tc_manual.csv"), official, "--names", os.path.join(MANUAL, "avg_role_manual.csv"), official,
                 "--todo", os.path.join(WORK, "todo.csv"))
        self.run("design/image_tc.py", "--bundles", done, "--holder", os.path.join(OVERLAY, HOLDER), "--tw-obb", self.a.tw_obb, "--out", OVERLAY)
        for path in glob.glob(os.path.join(done, "design_bin_2_*.unity3d")):         # design_bin_1 由上一步写好
            shutil.copy2(path, os.path.join(OVERLAY, "design"))
        self.run("design/bc_notice_tc.py", "--obb", self.a.obb)
        self.run("design/notices.py", "--cache", self.a.cache)

    def fixes(self):
        """宝箱开完消失；放错位置的剧情光点；战斗从手动开始（要在别的步骤改完设计包之后）"""
        self.run("design/chest_vanish.py", "--obb", self.a.obb, "--cache", self.a.cache)
        design = os.path.join(OVERLAY, "design")
        self.run("design/event_spots.py", "--bundles", design, "--out", design)
        self.run("design/manual_start.py", "--bundles", design, "--out", design)

    def finale(self):
        """PC 版的主线结局、后期活动和独有的探索地"""
        if not self.a.pc:
            print("没给 --pc：不加")
            return
        out = os.path.join(WORK, "pc")
        shutil.rmtree(out, ignore_errors=True)
        self.run("design/pc_story.py", "--pc", self.a.pc, "--obb", self.a.obb, "--cache", self.a.cache, "--out", out)
        for path in glob.glob(os.path.join(out, "server", "*.json")):
            shutil.move(path, os.path.join(TABLES, os.path.basename(path)))
        os.rmdir(os.path.join(out, "server"))
        shutil.copytree(out, OVERLAY, dirs_exist_ok=True)
        design = os.path.join(OVERLAY, "design")
        self.run("design/manual_start.py", "--bundles", design, "--out", design)            # 加进来的敌人编组

    def names(self):
        """剧情入口的名字带上第几步（要在别的步骤改完文本和任务之后）"""
        design = os.path.join(OVERLAY, "design")
        self.run("design/step_names.py", "--bundles", design, "--out", design)

    def server(self):
        """地城楼层"""
        self.run("design/dungeon_floors.py", "--obb", self.a.obb)

    def config(self):
        """电脑上起服务器用的 config/server.json：下载缓存在哪、界面语言、客户端看到的电脑地址"""
        import json
        sys.path.insert(0, HERE)
        from server import config
        config.load()
        with open(config.DEFAULT_PATH, encoding="utf-8-sig") as f:
            saved = json.load(f)
        saved.update(patch_cache=os.path.abspath(self.a.cache).replace("\\", "/"), lang=self.lang)
        if self.a.host:
            saved["game_host"] = self.a.host
        with open(config.DEFAULT_PATH, "w", encoding="utf-8") as f:
            json.dump(saved, f, ensure_ascii=False, indent=2)

    def check(self):
        """用真实的表把规则跑一遍"""
        self.run("data_check.py")

    def apk(self):
        """改 APK"""
        if not self.a.apk:
            print("没给 --apk：不改包")
            return
        out = os.path.join(WORK, "brcmjp-local-%s%s.apk" % (self.lang, "-host" if self.a.host else ""))
        where = ["--host", self.a.host] if self.a.host else ["--embed", self.a.cache, "--obb", self.a.obb, *(["--update", self.a.update] if self.a.update else [])]
        self.run("patch_apk.py", self.a.apk, "-o", out, *where, "--lang", self.lang, *(["--java", self.a.java] if self.a.java else []),
                 *(["--keystore", self.a.keystore] if self.a.keystore else []))
        print("改好的 APK：%s" % out)

    @property
    def lang(self):
        return "zh" if self.a.tw_obb else "jp"


STEPS = ("tables", "story", "files", "switches", "gacha", "events", "chinese", "fixes", "finale", "names", "server", "config", "check", "apk")


def tw_text(obb, out):
    """台服客户端的日文 / 官方繁中对照（同编号两种语言）→ text_tc.py 用的译文表。手游后来换了编号的句子靠它找到译文。"""
    import UnityPy
    sys.path.insert(0, HERE)
    import json
    from design import export
    with open(export.SCHEMA, encoding="utf-8") as f:
        schema = json.load(f)
    tables = {}
    with zipfile.ZipFile(obb) as z:
        for name in z.namelist():
            if name.startswith("assets/design/design_bin_"):
                for obj in UnityPy.load(z.read(name)).objects:
                    if obj.type.name == "TextAsset" and (asset := obj.read()).m_Name in ("text_jp", "text_zh", "avg_role_jp", "avg_role_zh"):
                        raw = asset.m_Script
                        tables[asset.m_Name] = export.read_table(raw.encode("utf-8", "surrogateescape") if isinstance(raw, str) else bytes(raw), schema[asset.m_Name])
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(("ja", "zh"))
        for table, column in (("text", "_text"), ("avg_role", "_roleName")):
            zh = {r["_id"]: r[column] for r in tables[table + "_zh"]}
            w.writerows((r[column], zh[r["_id"]]) for r in tables[table + "_jp"] if zh.get(r["_id"]))


def missing(a):
    """要的文件和目录缺了哪些。"""
    out = [flag for flag, path in (("--obb", a.obb), ("--apk", a.apk), ("--tw-obb", a.tw_obb), ("--update", a.update), ("--keystore", a.keystore),
                                 ("--keystore 同名的 .txt", a.keystore and os.path.splitext(a.keystore)[0] + ".txt")) if path and not os.path.isfile(path)]
    if a.pc and not all(os.path.isdir(os.path.join(a.pc, part)) for part in ("design", "data", "ngui", "audio")):
        out.append("--pc 里的 design、data、ngui、audio")
    for part in ("design", "holder", ATLASES):
        if not os.path.isdir(os.path.join(a.cache, part)):
            out.append("--cache 里的 %s" % part.replace("\\", "/"))
    return out


def main():
    ap = argparse.ArgumentParser(description="一键生成手游服务器和客户端要用的数据")
    if "--list" in sys.argv[1:]:
        for step in STEPS:
            print("%-9s %s" % (step, getattr(Build, step).__doc__))
        return
    ap.add_argument("--cache", required=True, help="整机数据里 Android/data/com.userjoy.brcmjp/files 目录")
    ap.add_argument("--obb", required=True, help="日服 main.360.com.userjoy.brcmjp.obb")
    ap.add_argument("--apk", help="日服原版 APK；不给就不改包")
    ap.add_argument("--tw-obb", help="台服 main.201.com.userjoy.brcm.obb；给了做繁中版")
    ap.add_argument("--pc", help="PC 版 1.9.6 的 AssetBundles 目录；给了就加上手游没有的主线结局、后期活动和探索地")
    ap.add_argument("--host", help="服务器在电脑上时：客户端看到的电脑地址（MuMu、官方模拟器都是 10.0.2.2）；不给就把服务器装进 APK")
    ap.add_argument("--update", help="自动更新的配置（make_update.py key 生成的 update.json）；不给就不查更新")
    ap.add_argument("--keystore", help="自己的安装包签名密钥库，同名的 .txt 里放密码；不给就用公开的测试密钥")
    ap.add_argument("--java", help="java 可执行文件（默认用 PATH 里的）")
    ap.add_argument("--from", dest="start", choices=STEPS, default=STEPS[0])
    ap.add_argument("--no-fetch", action="store_true", help="卡池横幅不下载，用已有的")
    ap.add_argument("--list", action="store_true", help="列出步骤")
    a = ap.parse_args()
    if a.update and a.host:
        ap.error("--update 只用于把服务器装进应用的安装包，不能和 --host 一起用")
    if a.update and not a.keystore:
        print("没给 --keystore：安装包用公开的测试密钥签名，不要发给别人")
    for name in ("cache", "obb", "apk", "tw_obb", "pc", "update", "keystore"):
        if getattr(a, name):
            setattr(a, name, os.path.abspath(getattr(a, name)))
    if lost := missing(a):
        raise SystemExit("找不到：%s" % "、".join(lost))
    build, steps = Build(a), STEPS[STEPS.index(a.start):]
    os.makedirs(WORK, exist_ok=True)
    for n, step in enumerate(steps, 1):
        t = time.time()
        print("\n[%d/%d] %s：%s" % (n, len(steps), step, getattr(Build, step).__doc__), flush=True)
        try:
            getattr(build, step)()
        except subprocess.CalledProcessError as e:
            raise SystemExit("「%s」失败（退出码 %s）。看上面的输出，处理后用 --from %s 接着做。" % (step, e.returncode, step)) from None
        print("  用时 %.0f 秒" % (time.time() - t), flush=True)


if __name__ == "__main__":
    main()
