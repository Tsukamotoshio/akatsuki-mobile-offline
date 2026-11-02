# -*- coding: utf-8 -*-
"""把指名召集「一般推薦」页签的全部角色各发 1 只到角色仓库（直接入账）。

2026-10-23 用户要求：不要把角色塞进邮件，直接进角色仓库。
本脚本改的是 `servers/save_state.json`（**必须在服务器停止时运行**，
否则运行中的服务器会用内存状态把它覆盖）。

用法（cwd = stageA）：
    uv run --offline python servers\\grant_general_roles.py            # 预览
    uv run --offline python servers\\grant_general_roles.py --apply    # 写入存档
    uv run --offline python servers\\grant_general_roles.py --out X.json
                                                                      # 写副本
    uv run --offline python servers\\grant_general_roles.py --page avatar
                                                                      # 别的页签

幂等：已拥有的角色跳过；重复运行不会产生複製体。
"""
import argparse
import io
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import handlers as H        # noqa: E402  （role_shop_page_roles）
import player_data as PD    # noqa: E402

SAVE_PATH = os.path.join(HERE, "save_state.json")


class C:
    """最小连接桩：只需要 .state（grant_roles_bulk 也只读 state）。"""

    def __init__(self, state):
        self.state = state


def _load(path):
    with io.open(path, encoding="utf-8") as f:
        return json.load(f)


def _dump(path, data):
    tmp = path + ".tmp"
    with io.open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description="指名召集角色直发角色仓库")
    ap.add_argument("--apply", action="store_true",
                    help="写入 servers/save_state.json（先备份）")
    ap.add_argument("--out", help="把结果写到指定路径（用于预览矩阵）")
    ap.add_argument("--page", default="general",
                    help="general（默认）/ avatar / special")
    ap.add_argument("--save", default=SAVE_PATH, help="读取的存档路径")
    args = ap.parse_args(argv)

    sv = _load(args.save)
    rids = H.role_shop_page_roles(args.page)
    if not rids:
        print("页签 %s 没有角色（检查 role_shop.json）" % args.page)
        return 1
    c = C(sv)
    added = PD.grant_roles_bulk(c, rids)
    owned = PD.roles_owned(c)
    print("页签 %s：%d 个角色；已拥有 %d，新增 %d；角色总数 %d"
          % (args.page, len(rids), len(rids) - len(added), len(added),
             len(owned)))
    print("栏位：%d（基础 %d + 扩充 %d）"
          % (H.ROLE_MAX_NUMBER, H._ROLE_BASE_MAX, H._ROLE_EXTRA_MAX))
    if added:
        print("新增 role id：" + ",".join(str(x) for x in added))
    if not added and not args.out:
        print("存档已是最新，无需写入。")
        return 0

    if args.out:
        _dump(args.out, sv)
        print("已写副本：%s" % args.out)
        return 0
    if not args.apply:
        print("预览模式：未写存档。加 --apply 写入（服务器必须先停止）。")
        return 0

    ts = time.strftime("%Y%m%d_%H%M")
    bak = "%s.bak_general_roles_%s" % (args.save, ts)
    with io.open(args.save, "rb") as f, io.open(bak, "wb") as g:
        g.write(f.read())
    _dump(args.save, sv)
    print("已备份：%s" % bak)
    print("已写入：%s（现在可以启动服务器）" % args.save)
    return 0


if __name__ == "__main__":
    sys.exit(main())
