"""BC 充值页：往客户端的商城表里补几行「现金标价、给 BC」的商品，放在「ブレイサーコイン」页签（商城的第一个页签 _tab 0，商店里 BC 旁边的チャージ打开的就是商城；页签里现有的 6 行是用 BC 换米拉）。

为什么要补：日服手游的商城表里没有一行是用现金买 BC 的（现金标价的行一个都没有），原版的 BC 充值档位在客户端从应用商店的商品列表里取，
设计表和服务器数据里都没有；wiki 也没有列档位。离线版没有应用商店，所以做一个本地的充值页：点一下直接得到 BC，不花钱（2026-11-24 用户定）。

补出来的行（档位、数量、日元标价全部是**自定**，没有原版依据；要改只改下面的 TIERS，重跑本脚本）：
  - 商城行 9001 起，页签 0、_currency_type 0（现金）、_price 是日元；_registration_id 写成 local.bc.<有偿本金>.<附送无偿>，服务器靠它认出这是充值行
    （services/mall.charge_of），按本金记有偿 BC、附送记无偿 BC（services/currency.charge；规则来自游戏内文本：购买时的おまけ和游戏里得到的算无偿）；
  - 礼盒行 9100001 起，内容是 BC 合计数（客户端显示用，服务器不靠它发）。
  - 商城行 9011 起，页签 3：大乱闘VIPパス，5 周各一种，免费、每种限领 1 次（用户定；原版是有償 BC 1280，表里只剩两周的商品行）。
    _registration_id 写成 local.brawl.<第几周，从 0 起>，服务器只在那一周上架（services/mall.is_valid）；给的物品 7170 – 7174 是 VIP 关的进入条件，
    原版的使用期限（到下次维护）不做。
写进 mall_JAPAN / giftbox_JAPAN 两张叠加表（客户端和服务器都把基础表和 _JAPAN 叠加表合并着读）。
  - 图标：sprite 801 – 806（ui_prepaid_item_01 – 06）是和米拉包（817 – 822）成对的 6 个档位图标，按档位顺序用；
  - 价格按钮：客户端对现金价格显示「货币符号文本 + 价格 / 100」（符号是文本 2001817「￥」），要写成「無料」得同时改客户端：
    patch_apk.py 把 SetPrice 里拼数字的那一步去掉，这里把文本 2001817 改成「無料」（text 和 text_jp 两张表，在 design_bin_2 里）；
    现金商品点击后要直接发购买请求，也靠 patch_apk.py 的另一处补丁（原本要先开 Bili / Mars SDK 才能买）。**设计包和 APK 补丁要一起装。**
用法：python tools/jp_mobile/design/mall_charge.py --bundles <设备上的 design_bin_1_* 和 design_bin_2_* 所在目录> --out <输出目录>
  输出目录里得到打了补丁的两个设计包（放进设备 files/design/，同名替换）和 mall_JAPAN.json、giftbox_JAPAN.json（服务器读，放进 data/design/）。
  **客户端的设计包和服务器的两个 JSON 必须成对装**：包里有这些行而服务器没有，买的时候服务器回「商品不对」；反过来客户端不认。
  重复运行结果一样：上一次补的行（按行号段）先去掉再生成，对已经打过补丁的包重跑也一样。输入的包应该是设备上现在在用的那个（带着历史卡池补丁），不要用原版。
"""
import argparse
import glob
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def _sibling(name):
    """同目录的 export.py / pack.py。不按包导入：design 目录不是包，各脚本单独能跑。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("mall_charge_" + name, os.path.join(HERE, name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


export, pack = _sibling("export"), _sibling("pack")
TAB = 0                                         # 商城的第一个页签「ブレイサーコイン」（_tab 0；_tab 1 是「ミラ」页）
FIRST_ROW, FIRST_BOX, SPAN = 9001, 9100001, 99
SORT_BASE = 1                                   # 页签里现有的行 _sort 是 103 – 108；补的用更小的号，排在前面还是后面要看客户端按哪个方向排（实机确认）
ICONS = (801, 802, 803, 804, 805, 806)          # ui_prepaid_item_01 – 06：BC 的宝石图（实机确认），和米拉包的 817 – 822 成对
PRICE_TEXT, FREE = 2001817, "無料"             # 现金价格前面的符号文本（「￥」）；改成「無料」
TEXT_TABLES = ("text", "text_jp")
REGISTRATION = "local.bc."
# （日元标价, 有偿 BC 本金, 附送的无偿 BC）——自定
TIERS = ((120, 120, 0), (480, 480, 30), (1000, 1000, 100), (3000, 3000, 400), (5000, 5000, 750), (10000, 10000, 2000))

PASS_ROW, PASS_BOX, PASS_ITEMS, PASS_TAB, PASS_ICON = 9011, 9100011, (7170, 7171, 7172, 7173, 7174), 3, 839
PASS_PRICE = 1280                              # 原价。不收钱，但客户端对小于 1 的价格显示 PRICE_ERROR 并禁用购买按钮
PASS_NAME, PASS_DESC = "大乱闘VIPパス", "大乱闘ステージ-VIPに何度でも挑戦できるようになります。"


def mall_rows():
    rows = []
    for n, (yen, paid, bonus) in enumerate(TIERS):
        desc = "有償ブレイサーコイン%d枚が手に入ります。" % paid
        if bonus:
            desc += "\nおまけとして無償ブレイサーコイン%d枚が付きます。" % bonus
        rows.append({"_tab": TAB, "_sort": SORT_BASE + n, "_time_zone": 0, "_start_time": "", "_end_time": "", "_times_limited": 0, "_reset_type": 0,
                     "_name": "ブレイサーコイン x %d" % (paid + bonus), "_goods_box": FIRST_BOX + n, "_currency_type": 0, "_price": yen,
                     "_registration_id": "%s%d.%d" % (REGISTRATION, paid, bonus), "_bonus_mail_id": 0, "_tag_text": "おまけ+%d" % bonus if bonus else "",
                     "_icon": ICONS[n], "_desc": desc, "_banner": "", "_banner_ver": 0, "_trigger_id": 0, "_holding_time": 0, "_id": FIRST_ROW + n})
    return rows


def pass_rows():
    return [{**mall_rows()[0], "_tab": PASS_TAB, "_times_limited": 1, "_name": PASS_NAME, "_goods_box": PASS_BOX + week, "_price": PASS_PRICE,
             "_registration_id": "local.brawl.%d" % week, "_tag_text": "", "_icon": PASS_ICON, "_desc": PASS_DESC, "_id": PASS_ROW + week}
            for week in range(len(PASS_ITEMS))]


def giftbox_rows(slots=25):
    goods = [(FIRST_BOX + n, 1, 1, paid + bonus) for n, (_, paid, bonus) in enumerate(TIERS)]             # 货币 1 = BC
    goods += [(PASS_BOX + week, 2, item, 1) for week, item in enumerate(PASS_ITEMS)]                      # 物品
    rows = []
    for box, kind, pid, amount in goods:
        types, pids, amounts = [0] * slots, [0] * slots, [0] * slots
        types[1], pids[1], amounts[1] = kind, pid, amount
        rows.append({"_typeData": types, "_pidData": pids, "_amountData": amounts, "_id": box})
    return rows


def _keep(rows, first):
    return [r for r in rows if not first <= r["_id"] <= first + SPAN]


def _read(bundle, names, schema):
    import UnityPy
    out = {}
    for o in UnityPy.load(bundle).objects:
        if o.type.name == "TextAsset":
            a = o.read()
            if a.m_Name in names:
                raw = a.m_Script.encode("utf-8", "surrogateescape") if isinstance(a.m_Script, str) else bytes(a.m_Script)
                out[a.m_Name] = export.read_table(raw, schema[a.m_Name])
    return out


def _find(bundle_dir, number):
    found = sorted(glob.glob(os.path.join(bundle_dir, "design_bin_%d_*.unity3d" % number)))
    if len(found) != 1:
        raise FileNotFoundError("%s 里要有一个 design_bin_%d_*.unity3d" % (bundle_dir, number))
    return found[0]


def build(bundle_dir, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(HERE, "schema.json"), encoding="utf-8") as f:
        schema = json.load(f)
    one, two = _find(bundle_dir, 1), _find(bundle_dir, 2)
    tables = _read(one, ("mall_JAPAN", "giftbox_JAPAN"), schema)
    if set(tables) != {"mall_JAPAN", "giftbox_JAPAN"}:
        raise FileNotFoundError("%s 里没有 mall_JAPAN 和 giftbox_JAPAN" % one)
    texts = _read(two, TEXT_TABLES, schema)
    if set(texts) != set(TEXT_TABLES):
        raise FileNotFoundError("%s 里没有 %s" % (two, " 和 ".join(TEXT_TABLES)))
    mall = _keep(tables["mall_JAPAN"], FIRST_ROW) + mall_rows() + pass_rows()
    boxes = _keep(tables["giftbox_JAPAN"], FIRST_BOX) + giftbox_rows()
    pack.patch_bundle(one, os.path.join(out_dir, os.path.basename(one)), {"mall_JAPAN": mall, "giftbox_JAPAN": boxes})
    for name, rows in texts.items():
        hit = [r for r in rows if r["_id"] == PRICE_TEXT]
        if len(hit) != 1:
            raise ValueError("%s 里没有文本 %d" % (name, PRICE_TEXT))
        hit[0]["_text"] = FREE
    pack.patch_bundle(two, os.path.join(out_dir, os.path.basename(two)), texts)
    for name, rows in (("mall_JAPAN", mall), ("giftbox_JAPAN", boxes)):
        with open(os.path.join(out_dir, name + ".json"), "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, separators=(",", ":"))
    return mall


def main():
    ap = argparse.ArgumentParser(description="BC 充值页")
    ap.add_argument("--bundles", required=True, help="装着 design_bin_1_*.unity3d 和 design_bin_2_*.unity3d 的目录")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    added = build(a.bundles, a.out)
    print("补了 %d 个充值档位、%d 种 VIP 通行证 → %s" % (len(TIERS), len(PASS_ITEMS), a.out))
    for r in added[-len(TIERS) - len(PASS_ITEMS):]:
        print("  %s（客户端上标「%s」）" % (r["_name"], FREE))


if __name__ == "__main__":
    main()
