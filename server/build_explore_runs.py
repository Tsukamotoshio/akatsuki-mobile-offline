# -*- coding: utf-8 -*-
"""建 explore_runs.json：普通探索地（一般探索）的 [池, BOSS] 二层链。

背景（2026-10-14 下午⑲，用户实报"点探索地只出现上一次进过的探索地"）：
    普通探索地 = dgn_section_info 里 _dgnType=1 的 section 段 5001-5342
    （342 条 = 21 站点 × 中/上/究 × N stage）。移动版 wiki（akatuki.swiki）+
    haru33 实机记录实锤结构：
      * 每站"中級 2 层 / 上級 3 层 / 究極 4 层"（wiki 一覧表）；
      * 一个 stage 的跑法 = **[程序生成池图（5 变体）→ BOSS 单间层]**——
        family 文件内容实读：池层 = 10-15 房间+道中怪+关底球，
        BOSS 层 = 单房间 + 1 只 BOSS + 关底球；
      * 池家族号 = 50<f>0<m>，BOSS 家族号 = 50<f>5<k>：
        f = 站点序号（0=東ボース街道 … 20=紺碧の塔，见 SITES），
        k = 站内 stage 序号（1 起），m = 难度内层号 ((N-1)%2)+1（N=名字"－N"）。
    校验（内容实读 + wiki 对照）：
      * f0 東ボース：池 50001 = ロックラッタ/ヒツジン（wiki 破壊魔獣表一致）、
        BOSS 50051 = ビッグロック系；
      * f4 ジオフロントＢ：池 50401 怪 = ブルーバット/オーアラッタ/アッシュポム/
        ニードル・ポー/グルム・ナー/ベルガ蟲 = haru33「ジオフロントＢ中-1」同表；
      * f5 リッター：池 = キツノガエル+グラス・ナー → BOSS 巨大キツノガエル/
        ドン・グラス（wiki リッターboss 表）；BOSS 家族数 12 = 站 stage 数 12 ✓；
      * f6 マインツ：池 = ベニマダラキラー（マインツ破壊魔獣=ベニマダラ）、
        BOSS キングブラッドバット；BOSS 家族数 15 = stage 数 15 ✓；
      * f7 太陽：池 = ボーンウォリアー/ボーンシューター/ゴルドフライヤー
        （太陽破壊魔獣=ゴルドフライヤー）；家族数 15 ✓。
    ⚠️ 2026-10-15（③⁵⁹）全 21 站点收录：重扫 webroot 实锤 **f0-f20 的池
    (50<f>0<m>)/BOSS (50<f>5<k>) 家族全部存在**（517xx/520xx 俱在；只有
    "6"+section 的 65xxx 单层导出一族止于 65069——那不是本脚本用的家族）。
    此前"只有 f0-f6 有楼层数据"的判断有误，星見の塔等后期站点因此一直被
    排除在外——现已全部纳入。

产物（③⁶⁰ 起**多层**）：{ "5001": {"site": "東ボース街道", "tier": 1,
        "name": "東ボース街道・中級－１",
        "pools": [["50001_00001", ..., "50001_00005"]],   # 每层一个池家族
        "boss": "50051_00000"}, ... }

**③⁶⁰ 多层跑法（2026-10-15，用户："中級普通层1+BOSS / 上級2+BOSS / 究極3+BOSS"）**
依据：sWIKI 一覧表「フロア数 中2 / 上3 / 究4」（下是全ダンジョン共通）——
2/3/4 = 普通层 1/2/3 + BOSS 1。floor_generating 实锤每站池家族
50<f>01..0M（5~7 个、每个 5 变体），家族按档成块、mob 组逐档升级、
roomGroup 滑窗衔接（211 → 211,212 → 212,213 …）——即"连续楼层链"。
家族分档规则（按滑窗）：中=[fams0] / 上=[fams1, fams2] / 究=[fams3..5]；
若该站仅 5 个家族（占多数）→ 究=[fams2..4]（与上級尾部衔接）。
原实现（每档只跑 1 池 + BOSS = 全档 2 层）是错的——上/究 缺层。
"""
import io
import json
import os
import re
import sys
from glob import glob

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from peek_quest import table, text_of

WEB = os.path.join(ROOT, "webroot")

# 站点序 = field 号（BOSS 家族数逐站与 stage 数一致，2026-10-14 实证；
# 2026-10-15 ③⁵⁹ 扩到全 21 站——段 = dgn_section_info 名字分组的实际区间）：
#   f0 東ボース(6) / f1 A区画(6) / f2 巨石南(9) / f3 王都東(9) /
#   f4 B区画(12) / f5 リッター(12) / f6 マインツ(15) / f7 太陽(15) /
#   f8 ミスト(15) / f9 碧苔(18) / f10 溶岩(18) / f11 巨石西(18) /
#   f12 シギュン(21) / f13 公都(21) / f14 レミフェリア(21) /
#   f15 廃棄アパート(21) / f16 忘却(21) / f17 星見の塔(21) /
#   f18 月の僧院(21) / f19 翡翠(21) / f20 紺碧(21)
SITES = [
    (0, 5001, 5006, "東ボース街道"),
    (1, 5007, 5012, "ジオフロント・Ａ区画"),
    (2, 5013, 5021, "巨石の砦・南区画"),
    (3, 5022, 5030, "王都地下水路・東区画"),
    (4, 5031, 5042, "ジオフロント・Ｂ区画"),
    (5, 5043, 5054, "リッター街道"),
    (6, 5055, 5069, "マインツ鉱山"),
    (7, 5070, 5084, "太陽の砦"),
    (8, 5085, 5099, "ミストヴァルト"),
    (9, 5100, 5117, "碧苔遺跡"),
    (10, 5118, 5135, "溶岩遺跡"),
    (11, 5136, 5153, "巨石の砦・西区画"),
    (12, 5154, 5174, "シギュンの森"),
    (13, 5175, 5195, "公都地下水道"),
    (14, 5196, 5216, "レミフェリアロッジ"),
    (15, 5217, 5237, "廃棄アパート"),
    (16, 5238, 5258, "忘却の地下遺跡"),
    (17, 5259, 5279, "星見の塔"),
    (18, 5280, 5300, "月の僧院"),
    (19, 5301, 5321, "翡翠の塔"),
    (20, 5322, 5342, "紺碧の塔"),
]


def floor_files():
    hits = glob(os.path.join(WEB, "**", "data_dungeon_floor_json_*.unity3d"),
                recursive=True)
    byname = {}
    for p in hits:
        n = os.path.basename(p).replace("data_dungeon_floor_json_", "").replace(
            ".unity3d", "")
        byname[n] = p
    return byname


def main():
    byname = floor_files()
    _, SI = table("dgn_section_info")

    out = {}
    n_ok = n_skip = 0
    for f, first, last, site in SITES:
        base = 50000 + f * 100
        # 池家族链 50<f>01,02,...（webroot 实存，5~7 个，每个 5 变体）
        fams = []
        m = 1
        while True:
            vs = sorted(int(nn.split("_")[1]) for nn in byname
                        if nn.startswith("%05d_" % (base + m)))
            if not vs:
                break
            fams.append(["%05d_%05d" % (base + m, v) for v in vs])
            m += 1
        # ★ ③⁶⁰ 多层分档（见文件头考证）：中=1层 / 上=2层 / 究=3层（+BOSS）
        if not fams:
            print("!! f%d %s 无池家族" % (f, site))
            continue
        if len(fams) >= 6:
            blocks = {1: fams[0:1], 2: fams[1:3], 3: fams[3:6]}
        else:
            blocks = {1: fams[0:1], 2: fams[1:3], 3: fams[len(fams) - 3:]}
        for sid in range(first, last + 1):
            row = SI.get(sid)
            if not row:
                print("!! section %s 不存在" % sid)
                continue
            name = text_of(row.get("_secNameId")) or ""
            tier = int(row.get("_secType") or 0)          # 1=中級 2=上級 3=究極
            k = sid - first + 1                            # 站内 stage 序号
            boss = "%05d_00000" % (base + 50 + k)
            pools = blocks.get(tier) or [fams[0]]
            if boss not in byname:
                n_skip += 1
                print("  跳过 %s %s（boss=%s 不存在）" % (sid, name, boss))
                continue
            out[str(sid)] = {"site": site, "tier": tier, "name": name,
                             "pools": [list(v) for v in pools], "boss": boss}
            n_ok += 1

    dst = os.path.join(HERE, "explore_runs.json")
    with open(dst, "w", encoding="utf-8") as fp:
        json.dump(out, fp, ensure_ascii=False, indent=1)
    print("写出 %s：%d 个 stage（跳过 %d）" % (dst, n_ok, n_skip))
    for k in ("5001", "5003", "5007", "5069", "5259", "5279"):
        e = out.get(k)
        if e:
            print("  %s %s -> %d 普通层（%s）+ BOSS %s"
                  % (k, e["name"], len(e["pools"]),
                     "/".join(p[0][:5] for p in e["pools"]), e["boss"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
