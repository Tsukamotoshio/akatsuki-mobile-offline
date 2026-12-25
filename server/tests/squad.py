"""分队等级的假表：Lv1 → 2 要 200、2 → 3 要 300，最高 3 级。"""
LEVEL = {"level": {1: {"_lvMin": 1, "_lvMax": 3, "_ivalIdStart": 1}}, "level_ival": {1: {"_xpCap": 200}, 2: {"_xpCap": 300}, 3: {"_xpCap": 500}}}
ENERGY = {t: {"_id": t, "_energyDefault": 40 if t == 1 else 3, "_energyCapDefault": 40 if t == 1 else 3, "_energyAutoFillType": 0, "_energyAutoFillParam": "360"}
          for t in (1, 16, 17, 256, 4096)}
