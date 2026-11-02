# -*- coding: utf-8 -*-
"""检查 build_all 包含登录奖励与无限之塔运行数据生成步骤。"""
import build_all as BA


steps = BA.STEPS
required = ("build_login_bonus.py", "build_endless_tower.py",
            "build_tower_mobs.py")
for script in required:
    assert script in steps, "build_all 缺少 %s" % script

assert steps.index("build_design_json.py") < steps.index("build_login_bonus.py")
assert steps.index("build_design_json.py") < steps.index("build_endless_tower.py")
assert steps.index("_dev_role_battle_info.py") < steps.index("build_tower_mobs.py")
assert steps.index("build_endless_tower.py") < steps.index("build_tower_mobs.py")

print("ALL OK — build_all 包含登录奖励与高塔数据生成步骤且顺序正确")
