# -*- coding: utf-8 -*-
"""补记用户 15:11/15:12 两单みっしぃ指名召集（修复前漏计）：计数 +10。

背景（2026-10-16 ③⁷⁷c）：9516 计数只挂了抽卡箱路径，指名召集（h_role_shop）
漏接 → 用户 role=31×5、role=66×5 两单零计数（日志实锤）。钩子已修（handlers）；
本脚本把他已付出的这两单补进 cum_gacha_mishi（5+5=+10 → 越 5 → 登录
sync_progress 静默授予 9516，面板显示达成+受取可）。

用法（先停服，再跑，再起服 + restart_client）：
    uv run python servers/dev_credit_9516_named.py
"""
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
SAVE = os.path.join(HERE, "save_state.json")

CREDIT = 10      # 15:11 role31×5 + 15:12 role66×5


def main():
    st = json.load(open(SAVE, encoding="utf-8"))
    cum = st.setdefault("achv_cum", {})
    old = int(cum.get("cum_gacha_mishi") or 0)
    if old >= 5:
        print("cum_gacha_mishi=%s 已达阈，无需补记" % old)
        return
    shutil.copyfile(SAVE, SAVE + ".bak_credit9516")
    cum["cum_gacha_mishi"] = old + CREDIT
    with open(SAVE, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    print("已补记：cum_gacha_mishi %s -> %s（+%s；备份 .bak_credit9516）"
          % (old, cum["cum_gacha_mishi"], CREDIT))
    print("重启登录后 sync_progress 应静默授予 9516"
          "（面板：16 达成 100% + 受取）")


if __name__ == "__main__":
    main()
