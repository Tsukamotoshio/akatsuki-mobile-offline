"""繁中版的游戏公告和首充横幅的标题。

原版这两样是客户端登录时从补丁服拉的 JSON（board/、incentive/），本地只有停服前最后一期：日文的停服通知、卖礼包和别的游戏的宣传。
公告换成单机版自己的说明；奖励表只改首充那一行的标题（横幅图没有中文版，用原图），别的行早过期，客户端不显示。
客户端比对 *_version.txt 里的数，变了才重新下载：改了文字要把 VERSION 改大。
用法：python tools/jp_mobile/design/notices.py --cache <整机数据的 files 目录> [--out data/overlay]
"""
import argparse
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION = 1798650001
NOTICES = (
    ("單機版說明", """帳號和存檔只在這台裝置上，解除安裝會一起刪掉。

▼備份存檔
點畫面上帶星星的藍色圓點，拉到最下面，在瀏覽器裡匯出存檔。換手機或重裝後，註冊帳號，再在同一個頁面匯入。

▼連網
遊玩不用連網。有網路時，每次啟動會檢查一次更新。"""),
    ("活動和卡池", """點畫面上帶星星的藍色圓點，在「普通设置」裡選擇要開放哪一期活動和卡池，重新登入後生效。

▼開放順序
依原版當年的開放順序排列，可以跳到任何一期。"""),
    ("儲值和禮包", """▼遊擊士幣
在商城的「遊擊士幣」頁點一下就能獲得，不花錢。首次獲得時，初次儲值獎勵會寄到信箱。

▼禮包
標價是有償遊擊士幣的禮包，會扣有償遊擊士幣。"""),
)
FIRST_CHARGE = "初次儲值獎勵"


def board():
    return {"rows": {str(i): {"id": i, "board_id": "1", "sort": str(i), "title": title, "title_type": "0", "content": text}
                     for i, (title, text) in enumerate(NOTICES, 1)}, "gtime": VERSION}


def incentives(table):
    row = {**table["rows"]["1"], "title": FIRST_CHARGE}
    return {**table, "rows": {**table["rows"], "1": row}, "gtime": VERSION}


def write(out, name, data):
    os.makedirs(os.path.dirname(os.path.join(out, name)), exist_ok=True)
    with open(os.path.join(out, name + ".json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(out, name + "_version.txt"), "w", encoding="ascii", newline="\n") as f:
        f.write(str(VERSION))


def main():
    ap = argparse.ArgumentParser(description="繁中公告和首充横幅的标题")
    ap.add_argument("--cache", required=True)
    ap.add_argument("--out", default=os.path.join(HERE, "..", "data", "overlay"))
    a = ap.parse_args()
    with open(os.path.join(a.cache, "incentive", "incentive_table_JAPAN.json"), encoding="utf-8-sig") as f:
        table = json.load(f)
    write(a.out, "board/pandora_board_JAPAN", board())
    write(a.out, "incentive/incentive_table_JAPAN", incentives(table))
    print("写好了 %d 条公告" % len(NOTICES))


if __name__ == "__main__":
    main()
