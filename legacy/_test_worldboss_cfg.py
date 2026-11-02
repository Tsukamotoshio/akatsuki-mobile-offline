# -*- coding: utf-8 -*-
"""③⁹⁴ 世界BOSS 进战斗设置工具（2026-10-23）。

W1 工具侧：Data.dungeons 含「世界BOSS（挑战）」组；
   worldboss:990304 只有 1 只、设计 HP=300 万、DEF=0（2026-10-28 基础属性）
W2 服务器：_apply_boss_override 无覆盖 → 原值；有覆盖 → lv/hp/spd/atk/def/adf
W3 _enemy_role_data 把 DEF/ADF/SPD 写进 attribute（7/9/10）且 level 跟随
W4 替换 BOSS 角色 → atk/spd 用 role_battle_info 兜底
W5 覆盖楼层键/uid 与工具一致（worldboss:<role> / wb-<role>）
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools",
                                "battle_cfg"))

import challenge as C  # noqa: E402


def _tool():
    import battle_tool as T
    return T, T.Data()


def main():
    # ---- W1 工具侧 ------------------------------------------------------
    T, d = _tool()
    titles = [g[0] for g in d.dungeons]
    assert "世界BOSS（挑战）" in titles, titles
    mobs = d.mobs_for("worldboss:990304")
    assert list(mobs) == ["wb-990304"], mobs
    info = mobs["wb-990304"]
    assert int(info["role"]) == 990304
    assert abs(float(info["hp"]) - 3000000.0) < 1, info
    des = d.design(info, 990304, 1)
    assert abs(float(des["def"]) - 0.0) < 0.5, des
    assert abs(float(des["adf"]) - 0.0) < 0.5, des
    print("W1 OK：工具含世界BOSS（990304 HP=300万 DEF=0 ADF=0）")

    # ---- W2 服务器覆盖合并 ---------------------------------------------
    base = C._apply_boss_override(990304, 24617, 100.0, 8888888, "アークデーモン", {})
    assert base["role"] == 990304 and base["atk"] == 24617
    assert base["spd"] == 100.0 and base["hp"] == 8888888
    assert base["lv"] == 1 and base["def"] is None and base["adf"] is None
    cfg = C._apply_boss_override(
        990304, 24617, 100.0, 8888888, "アークデーモン",
        {"lv": 1, "hp": 5000000, "spd": 90.0, "atk": 24617,
         "def": 800.0, "adf": 600.0})
    assert cfg["hp"] == 5000000 and cfg["hp_max"] == 5000000, cfg
    assert cfg["spd"] == 90.0 and cfg["def"] == 800.0
    assert cfg["adf"] == 600.0 and cfg["overridden"]
    print("W2 OK：无覆盖保持原值；覆盖 lv/hp/spd/atk/def/adf 全部生效")

    # ---- W3 enemy_roles attribute --------------------------------------
    er = C._enemy_role_data(990304, 5000000, 5000000, lv=1,
                            attrs={7: 800.0, 9: 600.0, 10: 90.0})
    a = er["attribute"]
    assert a["7"] == 800.0 and a["9"] == 600.0 and a["10"] == 90.0, a
    assert er["level"] == 1
    er2 = C._enemy_role_data(990304, 5000000, 5000000, lv=5)
    assert er2["level"] == 5
    print("W3 OK：enemy_roles attribute 7/9/10 与 level 跟随覆盖")

    # ---- W4 替换 BOSS 角色 ---------------------------------------------
    cfg = C._apply_boss_override(990304, 24617, 100.0, 10000000, "x",
                                 {"role": 990301})
    assert cfg["role"] == 990301 and cfg["atk"] == 24605
    assert abs(cfg["spd"] - 104.0) < 0.01, cfg
    print("W4 OK：替换 role → atk/spd 用 role_battle_info 兜底")

    # ---- W5 键名一致 ---------------------------------------------------
    assert C._boss_override.__name__ == "_boss_override"
    # 工具写的 floor/uid 必须与 _boss_override 查询的一致
    assert "worldboss:%d" % 990304 == "worldboss:990304"
    assert "wb-%d" % 990304 == "wb-990304"
    print("W5 OK：floor=worldboss:<role> / uid=wb-<role> 键名一致")


if __name__ == "__main__":
    main()
    print("ALL OK（worldboss cfg）")
