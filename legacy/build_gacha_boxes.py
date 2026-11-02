"""导出抽卡盒表（gacha_box）到 gacha_boxes.json，供游戏服过滤"当前有效盒子"。

游戏服（uv run python）没有 UnityPy，所以这里预导出。字段：
    id      -- 盒 id（下发给客户端的"有效盒列表"用）
    start/end -- 开放时间窗（本地格式 yyyyMMddHHmm，游戏服按 now 过滤）
    type    -- GachaType（客户端书页：1=Tale 2=Gem 3=Friendly 4=Tutorial）
    limited -- 回数限定（原版语义，仅记录）

用法: uv run --with UnityPy python servers/build_gacha_boxes.py
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import UnityPy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESIGN = os.path.join(ROOT, "webroot", "design")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gacha_boxes.json")

# 2026-10-20 ③⁸⁶：用户要移除故事/活动页最底下两个 FES 支援池。
# 客户端 design_2 已删 gacha_box 9001/9002（tools/shopfix/remove_aria_gacha.py），
# 服务器导表也必须同步删——否则 cmd6「有效盒列表」还会发 9001，
# 客户端 PlayerGacha.HandleValidBoxIds → DesignGachaBoxRow.GetRow(9001)
# 抛 DesignException（实机 23:56:25 "抽卡界面进不去"）。
REMOVED_BOX_IDS = {9001, 9002}


def find_rows(want):
    """在 webroot/design 里找指定 m_Name 的第一张表。"""
    for r, _, fs in os.walk(DESIGN):
        for f in sorted(fs):
            p = os.path.join(r, f)
            try:
                env = UnityPy.load(p)
            except Exception:
                continue
            for o in env.objects:
                if o.type.name != "MonoBehaviour":
                    continue
                try:
                    d = o.read_typetree()
                except Exception:
                    continue
                if (d.get("m_Name") or "").lower() == want:
                    return d.get("_rows") or []
    return None


def main():
    rows = find_rows("gacha_box")
    if rows is None:
        print("gacha_box table not found!")
        return 1
    out = []
    for row in rows:
        if int(row.get("_id") or 0) in REMOVED_BOX_IDS:
            continue
        out.append({
            "id": int(row.get("_id") or 0),
            "start": str(row.get("_startTime") or "201501010000"),
            "end": str(row.get("_endTime") or "205001010000"),
            "type": int(row.get("_gachaType") or 0),
            "limited": int(row.get("_boxLimited") or 0),
            "group": int(row.get("_gachaGroupId") or 0),
            "method": int(row.get("_gachaMethod") or 0),
            # 2026-10-31：客户端 UpdateLotteryButton 在第二种费用付得起时
            # 优先用 gacha_method2（box 31：method=31 友情点 / method2=32
            # フレンド支援チケット）。服务器扣费必须跟随同一条行，否则
            # “界面显示扣券、实际扣友情点”。fast=1 时十连可负担性按
            # priceA×2 判（客户端 IsTokenEnough）。
            "method2": int(row.get("_gachaMethod2") or 0),
            "fast": int(row.get("_fastGacha") or 0),
            "targets": [int(x) for x in (row.get("_gachaTarget") or []) if x],
            # 两步抽的"第一步"：稀有度配比（万分比）。字段顺序即稀有度 1..7：
            # N=1★/HN=2★/R=3★/SR=4★/SSR=5★/UR=6★/LE=7★。
            # 例：box 1321 R=8600, SR=900, SSR=500（86% / 9% / 5%）。
            "rates": {
                "1": int(row.get("_n_ratio") or 0),
                "2": int(row.get("_hn_ratio") or 0),
                "3": int(row.get("_r_ratio") or 0),
                "4": int(row.get("_sr_ratio") or 0),
                "5": int(row.get("_ssr_ratio") or 0),
                "6": int(row.get("_ur_ratio") or 0),
                "7": int(row.get("_le_ratio") or 0),
            },
            # 封面图 icon id（sprite 表 → ui_gacha_banner_XX 文件）；
            # 仅记录（客户端自己按 boxCover 取图）。
            "cover": int(row.get("_boxCover") or 0),
            # 解锁通知 id _unlockNotify 的解码值 = 该盒对应章节的**末主线
            # quest**（910206→206 … 910824→824；0=常驻/无）。章节盒的显示
            # 门控在 handlers._STORY_BOX_CLEAR_QUEST（以此表实查为准）。
            "unlock": (int(row.get("_unlockNotify") or 0) - 910000
                       if 910000 < int(row.get("_unlockNotify") or 0) < 920000
                       else 0),
        })
    # gacha 表：抽卡组 -> {稀有度: [(role, ratio), ...]}（"第二步"：按行稀有度
    # 分池，池内按 _roleRatio 加权。5★ 的高 ratio（如 304）只是池内权重，
    # 不能再和低稀有度拍平——拍平就是"全是5星"的 bug）
    groups = {}
    # 盒内角色行锁（2026-10-19 ③⁸⁴，用户："友情支援男2/女2未解锁"）：
    #   gacha._gachaLocked=1 的行，客户端只认服务器 cmd13 的 unlock 列表。
    #   _unlockNotify 指向一条只有 `_cQuest*` 条件的触发器（如 910104 →
    #   quest 104 Completed），由 conditions.eval_trigger_conds 求值。
    #   roles 是该行的 _role；unlock_msg 是锁定提示文本 id。
    locks = []
    for row in find_rows("gacha") or []:
        g = int(row.get("_gachaGroupId") or 0)
        if not g:
            continue
        rar = str(int(row.get("_gachaRarity") or 0))
        roles = row.get("_role") or []
        ratios = row.get("_roleRatio") or []
        pool = (groups.setdefault(str(g), {})).setdefault(rar, [])
        for i, rid in enumerate(roles):
            if not rid:
                continue
            ratio = int(ratios[i]) if i < len(ratios) and ratios[i] else 1
            pool.append([int(rid), ratio])
        if int(row.get("_gachaLocked") or 0) == 1:
            locks.append({
                "id": int(row.get("_id") or 0),
                "group": g,
                "trigger": int(row.get("_unlockNotify") or 0),
                "roles": [int(x) for x in roles if x],
                "unlock_msg": [int(x) for x in (row.get("_unlockMsg") or [])
                               if x],
            })
    # gacha_method 表：抽数 + 费用（2026-10-11 晚修"协会十连没扣 BC"）：
    #   _priceType -1=BC / -2=抽卡券物品121 / -3=友情点(48) / -4=有偿BC /
    #              正数=物品 id（客户端 GetToken 同款映射，见反编译
    #              HandleGachaButton.GetToken L195100）
    #   _priceA/_numberA = 单抽价格/数量；_priceB/_numberB = 十连价格/数量。
    # 例 method 20（box 1）：-1 BC，单抽 250 / 十连 2250。
    methods = {}
    for row in find_rows("gacha_method") or []:
        mid = int(row.get("_id") or 0)
        if mid:
            methods[str(mid)] = {
                "numberA": int(row.get("_numberA") or 1),
                "numberB": int(row.get("_numberB") or 1),
                "priceType": int(row.get("_priceType") or 0),
                "priceA": int(row.get("_priceA") or 0),
                "priceB": int(row.get("_priceB") or 0),
            }
    # ③⁷⁹f アリアンロード原皮二段池（重建）——见 gacha_aria_pools.json。
    # 终版 design 删掉了 FES 期间限定盒/组（只留下 gacha_method 694 引用票券
    # 3311），客户端侧由 tools/shopfix/build_aria_gacha.py 补 design_2/design_6
    # 行；这里把同样的池子并进服务器导表，保证两边一致。
    aria_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "gacha_aria_pools.json")
    if os.path.exists(aria_path):
        with open(aria_path, encoding="utf-8") as fp:
            aria = json.load(fp)
        for b in aria.get("boxes") or []:
            if int(b["id"]) in REMOVED_BOX_IDS:
                continue
            out.append({
                "id": int(b["id"]),
                "start": "201501010000",
                "end": "205001010000",
                "type": int(b.get("type") or 2),
                "limited": 0,
                "group": int(b.get("group") or 0),
                "method": int(b.get("method") or 0),
                "method2": 0,
                "fast": 0,
                "targets": [int(x) for x in (b.get("target") or []) if x],
                "rates": {str(k): int(v)
                          for k, v in (b.get("rates") or {}).items()},
                "cover": int(b.get("cover") or 0),
                "unlock": 0,
                # 抽完送票券（前置池）：每抽 ticket_per_pull 张
                "ticket_item": int(b.get("ticket_item") or 0),
                "ticket_per_pull": int(b.get("ticket_per_pull") or 0),
            })
        for g, pools in (aria.get("groups") or {}).items():
            if str(g) in {str(x) for x in REMOVED_BOX_IDS}:
                continue
            groups[str(g)] = {
                str(r): [[int(x), int(w)] for x, w in rows]
                for r, rows in pools.items()}
        print("merged aria pools: boxes %s groups %s"
              % ([b["id"] for b in aria.get("boxes") or []],
                 sorted((aria.get("groups") or {}).keys())))
    data = {"boxes": out, "groups": groups, "methods": methods,
            "locks": locks}
    with open(OUT, "w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, separators=(",", ":"))
    print("dumped %d boxes / %d groups / %d methods / %d locks -> %s (%.1f KB)"
          % (len(out), len(groups), len(methods), len(locks), OUT,
             os.path.getsize(OUT) / 1024.0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
