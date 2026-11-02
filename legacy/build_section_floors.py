"""建 section -> 楼层 JSON 清单（section_floors.json）。

命名规律（2026-10-10 考证）：
    楼层家族号 = {P}{section:04d}，P ∈ {2,5,6,7,…}，一个 section 可有多个家族
    （不同楼层）；每个家族有 N 份"预生成变体" _{序号:05d}：
        *_00000 = 固定单一层（floor_generating _specific=1）
        *_00001.. = 程序生成层的候选（_randomCount=N → N 份）
    例：section 1002（東ボース街道）→ 家族 21002 / 51002（各 5 份变体）；
        section 5031（ジオフロントB区画 中級-1）→ 65031。

特殊：**section 51（ジオフロントA区画・試験会場）锚定 60001_00000**——
    考试专用层（cros 钢系美术，触发器条件直指 quest 102，2026-10-10
    对照国服首测视频重考证；旧的 36505/36506 是训练层，见 ANCHOR 处注释）。
    quest102 的步骤机/动态怪/猟兵 boss 都按这层索引，动它剧情链就断。

产物：{ "1002": ["21002_00001", "51002_00001"], ... }（每个家族取一份变体，
优先 _00000，否则 _00001；家族按编号升序 = 楼层顺序）
"""
import json
import os
import re
import sys
from glob import glob

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WEB = os.path.join(ROOT, "webroot")

# section 51（ジオフロントA区画・試験会場）锚定 —— 2026-10-10 重新考证后改写。
#
# 旧锚 36505/36506 是**错认**：那是"みっしぃ"训练层（oc000 系 = 绿色吉祥物
# 敌人+风系美术），只是用户当年在缓存里下过而已。对照国服首测视频实锤：
#   考试层 = cros 钢系美术（"地下空间A区域"= ジオフロント），目标是
#   「魔物讨伐数 0/3」「发现宝箱 0/1」，打完走救援 AVG → 打猟兵 → 回公会。
#   cros 贴图（蓝灰金属板+警示条纹）与实际楼层 20051_00000 的 cros_602 房间
#   一致；floor_generating 里这条 P2 链 = 20051→20052→20053（cros_602/603/702
#   三个单间层，20053 预载 bm002 boss 模型；20051 内嵌 quest10502
#   【探索】ジオフロントA区画的 AVG 触发器——同一片场地）。
# ⚠️ 锚定 **60001_00000** —— 全表扫描（_incoming/scan_floor_quests.py）实锤：
# 楼层里 kind4/7/10 的触发器条件是 quest 102 的只有这一层
# （50015/50017 的 AVG 20003/20004 = 考试第 1/2 步的剧情场景）；
# 结构也全对上视频：cros 钢系、3 只静态怪（mob_group 101/102/103 =
# nm003/nm008/nm002，预载模型一致）、1 个采掘点（SalvageId 5004 =
# 「发现宝箱 0/1」）、9 扇门、13 块压力板（救援剧情）。
ANCHOR = {"51": ["60001_00000"]}


def find_floor_dir():
    hits = glob(os.path.join(WEB, "**", "*floor_json_36505*"), recursive=True)
    return os.path.dirname(hits[0]) if hits else None


def main():
    base = find_floor_dir()
    if not base:
        print("!! 找不到楼层 JSON 目录"); return 1
    fams = {}   # family -> [variants]
    for p in glob(os.path.join(base, "*.unity3d")):
        m = re.match(r".*floor_json_(\d+)_(\d+)\.unity3d$", os.path.basename(p))
        if m:
            fams.setdefault(int(m.group(1)), []).append(int(m.group(2)))
    print("楼层家族 %d 个，变体合计 %d" % (len(fams), sum(len(v) for v in fams.values())))

    # section 列表：全部 dgn_section_info（含探索 + 剧情副本）
    sys.path.insert(0, HERE)
    from peek_quest import table
    _, SI = table("dgn_section_info")

    out = dict(ANCHOR)
    n_ok = 0
    # 2026-10-11 二次修正（重要）：初级探索地（section 1001-1006）**不能用
    # 「家族尾号=section」规则**——那条规则找到的 2XXXX（road 旧编号）/5XXXX
    # （fire，另一批内容）都错。官方终版探索地 = **50XXX 家族体系**：
    #     50<field>01..06 = 三个难度档（每档 2 层）× 5 变体；50<field>51..56 = boss 单层。
    # 实证（wiki + 设计表）：東ボース街道 = 50001（ロックラッタ/ヒツジン，
    # role lv3-5；关底球在层里）。boss = 50051 ビッグロック（wiki 中級-1 BOSS）。
    # 硬编码六条链（稳定优先；以后加新探索地按同样考证补）。
    EXPLORE_CHAINS = {
        "1001": ["50101_00001", "50151_00000"],  # A区画
        "1002": ["50001_00001", "50051_00000"],  # 東ボース街道
        "1003": ["50201_00001", "50251_00000"],  # 巨石の砦・南区画
        "1004": ["50301_00001", "50351_00000"],  # 王都地下水路・東区画
        # ⚠️ 2026-10-14 下午⑲ 修正（原为 50501/50601）：field 号 = 站点序号
        # （東ボース0/A区画1/巨石2/王都3/B区画4/リッター5/マインツ6/太陽7，
        # build_explore_runs.py 实证：BOSS 家族数逐站=stage 数 + 怪组成核对——
        # f5 池含 キツノガエル/グラス・ナー（リッター BOSS 巨大キツノガエル/
        # ドン・グラス），f6 池含 ベニマダラキラー（マインツ），f7 池含
        # ボーン系+ゴルドフライヤー（太陽））。
        "1005": ["50601_00001", "50651_00000"],  # マインツ鉱山（f6）
        "1006": ["50701_00001", "50751_00000"],  # 太陽の砦（f7）
    }
    # 旧版残留楼层家族（引用旧编号 mob，终版 design_3 无行 → 客户端刷怪 NRE
    # 卡加载）。列出以备审计，不再被自动选取。
    STALE_FAMILIES = {21001, 21002, 21003, 21004, 21005, 21006, 51006}
    for sid in sorted(SI.keys()):
        key = str(sid)
        if key in out:
            continue
        if key in EXPLORE_CHAINS:
            out[key] = list(EXPLORE_CHAINS[key])
            n_ok += 1
            continue
        cand = [f for f in fams if str(f).endswith(str(sid).zfill(4))
                and f not in STALE_FAMILIES]
        if not cand:
            continue
        floors = []
        for f in sorted(cand):
            vs = sorted(fams[f])
            pick = 0 if 0 in vs else (vs[0] if vs else None)
            if pick is None:
                continue
            floors.append("%05d_%05d" % (f, pick))
        if floors:
            out[key] = floors
            n_ok += 1

    dst = os.path.join(HERE, "section_floors.json")
    with open(dst, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("写出 %s：%d 个 section 有楼层（另锚定 %d）" % (dst, n_ok, len(ANCHOR)))
    for k in ("51", "80", "57", "58", "1001", "1002", "1005", "5031", "1008"):
        print("  section %-5s -> %s" % (k, out.get(k, "（无，将回退考试楼层）")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
