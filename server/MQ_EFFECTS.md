# 核心回路（マスタークオーツ）效果自动解析

来源：design `quartz` 表的 `_statusDescsOnTitle/Content`。
`[969696]` 预览（未解锁 rank）已跳过。

| quartz | rank | item | trigger | components | 原文 |
|---|---|---|---|---|---|
| 1 | 1 | 92016 | passive | [{"kind": "unparsed"}] | 所有導力合成屬性+20 |
| 1 | 1 | 92016 | passive | [{"kind": "unparsed"}] | 測試狀態2 |
| 1 | 1 | 92016 | passive | [{"kind": "unparsed"}] | 補血500 |
| 101 | 1 | 90501 | start | [{"kind": "stat", "mods": {"def": 10, "adf": 10}}] turns=2 | 2ターンの間、DEF・ADF+10% |
| 102 | 2 | 90502 | start | [{"kind": "stat", "mods": {"def": 15, "adf": 15}}] turns=3 | 3ターンの間、DEF・ADF+15% |
| 103 | 3 | 90503 | start | [{"kind": "stat", "mods": {"def": 20, "adf": 20}}] turns=4 | 4ターンの間、DEF・ADF+20% |
| 103 | 3 | 90503 | pinch | [{"kind": "damage_reduce", "pct": 30}] turns=2 hp_below=50/max_uses=2 | 2ターンの間、受けたダメージを最大30%軽減<br>HP50%以下で発動（戦闘中2回まで） |
| 104 | 4 | 90504 | start | [{"kind": "stat", "mods": {"def": 25, "adf": 25}}] turns=5 | 5ターンの間、DEF・ADF+25% |
| 104 | 4 | 90504 | pinch | [{"kind": "damage_reduce", "pct": 40}] turns=2 hp_below=50/max_uses=2 | 2ターンの間、受けたダメージを最大40%軽減<br>HP50%以下で発動（戦闘中2回まで） |
| 105 | 5 | 90505 | start | [{"kind": "stat", "mods": {"def": 30, "adf": 30}}] turns=6 | 6ターンの間、DEF・ADF+30% |
| 105 | 5 | 90505 | pinch | [{"kind": "damage_reduce", "pct": 50}] turns=2 hp_below=50/max_uses=2 | 2ターンの間、受けたダメージを最大50%軽減<br>HP50%以下で発動（戦闘中2回まで） |
| 111 | 1 | 90506 | start | [{"kind": "damage_reduce", "pct": 20}] turns=1 | 1ターンの間、受けるダメージを最大20%軽減 |
| 112 | 2 | 90507 | start | [{"kind": "damage_reduce", "pct": 40}] turns=1 | 1ターンの間、受けるダメージを最大40%軽減 |
| 113 | 3 | 90508 | start | [{"kind": "nullify", "physical": 1}] turns=2 | 2ターンの間、物理ダメージ1回を無効 |
| 113 | 3 | 90508 | pinch | [{"kind": "immune_any", "times": 1}, {"kind": "heal_hp", "value": 1000}] hp_below=20/max_uses=1 | HP1000を回復、1回「完全防御」効果<br>HP20%以下で発動（戦闘中1回まで） |
| 114 | 4 | 90509 | start | [{"kind": "nullify", "physical": 1}, {"kind": "nullify", "magical": 1}] turns=2 | 2ターンの間、物理ダメージ1回を無効、魔法ダメージ1回を無効 |
| 114 | 4 | 90509 | pinch | [{"kind": "immune_any", "times": 1}, {"kind": "heal_hp", "value": 2000}] hp_below=20/max_uses=1 | HP2000を回復、1回「完全防御」効果<br>HP20%以下で発動（戦闘中1回まで） |
| 115 | 5 | 90510 | start | [{"kind": "nullify", "physical": 1}, {"kind": "nullify", "magical": 1}] turns=3 | 3ターンの間、物理ダメージ1回を無効、魔法ダメージ1回を無効 |
| 115 | 5 | 90510 | pinch | [{"kind": "immune_any", "times": 1}, {"kind": "heal_hp", "value": 3000}] hp_below=20/max_uses=1 | HP3000を回復、1回「完全防御」効果<br>HP20%以下で発動（戦闘中1回まで） |
| 121 | 1 | 90511 | passive | [{"kind": "random_phys_damage", "pct": 10}] | 物理攻撃時、ランダムでダメージ0%～10%アップ |
| 122 | 2 | 90512 | passive | [{"kind": "random_phys_damage", "pct": 15}] | 物理攻撃時、ランダムでダメージ0%～15%アップ |
| 123 | 3 | 90513 | passive | [{"kind": "random_phys_damage", "pct": 20}] | 物理攻撃時、ランダムでダメージ0%～20%アップ |
| 123 | 3 | 90513 | passive | [{"kind": "hit_up", "value": 50}] | 命中値+50 |
| 124 | 4 | 90514 | passive | [{"kind": "random_phys_damage", "pct": 25}] | 物理攻撃時、ランダムでダメージ0%～25%アップ |
| 124 | 4 | 90514 | passive | [{"kind": "hit_up", "value": 75}] | 命中値+75 |
| 125 | 5 | 90515 | passive | [{"kind": "random_phys_damage", "pct": 30}] | 物理攻撃時、ランダムでダメージ0%～30%アップ |
| 125 | 5 | 90515 | passive | [{"kind": "hit_up", "value": 100}] | 命中値+100 |
| 601 | 1 | 90751 | passive | [{"kind": "heal_up", "pct": 10}] | 回復量+10% |
| 602 | 2 | 90752 | passive | [{"kind": "heal_up", "pct": 15}] | 回復量+15% |
| 603 | 3 | 90753 | passive | [{"kind": "heal_up", "pct": 15}] | 回復量+15% |
| 603 | 3 | 90753 | passive | [{"kind": "random_mag_damage", "pct": 20}] | 魔法攻撃時、ランダムでダメージ0%～20%アップ |
| 604 | 4 | 90754 | passive | [{"kind": "heal_up", "pct": 20}] | 回復量+20% |
| 604 | 4 | 90754 | passive | [{"kind": "random_mag_damage", "pct": 25}] | 魔法攻撃時、ランダムでダメージ0%～25%アップ |
| 605 | 5 | 90755 | passive | [{"kind": "heal_up", "pct": 20}] | 回復量+20% |
| 605 | 5 | 90755 | passive | [{"kind": "random_mag_damage", "pct": 30}] | 魔法攻撃時、ランダムでダメージ0%～30%アップ |
| 611 | 1 | 90756 | passive | [{"kind": "sepith_bonus", "count": 3, "arts": 0, "craft": 1}] | 通常攻撃・クラフトで敵を倒した時に確率20％で<br>敵の落とすセピスが属性毎に3個ずつ増える |
| 612 | 2 | 90757 | passive | [{"kind": "sepith_bonus", "count": 4, "arts": 0, "craft": 1}] | 通常攻撃・クラフトで敵を倒した時に確率30％で<br>敵の落とすセピスが属性毎に4個ずつ増える |
| 613 | 3 | 90758 | passive | [{"kind": "sepith_bonus", "count": 4, "arts": 0, "craft": 1}] | 通常攻撃・クラフトで敵を倒した時に確率40％で<br>敵の落とすセピスが属性毎に4個ずつ増える |
| 613 | 3 | 90758 | passive | [{"kind": "sepith_bonus", "count": 4, "arts": 1, "craft": 0}] | 攻撃アーツで敵を倒した時に確率40％で<br>敵の落とすセピスが属性毎に4個ずつ増える |
| 614 | 4 | 90759 | passive | [{"kind": "sepith_bonus", "count": 5, "arts": 0, "craft": 1}] | 通常攻撃・クラフトで敵を倒した時に確率50％で<br>敵の落とすセピスが属性毎に5個ずつ増える |
| 614 | 4 | 90759 | passive | [{"kind": "sepith_bonus", "count": 5, "arts": 1, "craft": 0}] | 攻撃アーツで敵を倒した時に確率50％で<br>敵の落とすセピスが属性毎に5個ずつ増える |
| 615 | 5 | 90760 | passive | [{"kind": "sepith_bonus", "count": 5, "arts": 0, "craft": 1}] | 通常攻撃・クラフトで敵を倒した時に確率60％で<br>敵の落とすセピスが属性毎に5個ずつ増える |
| 615 | 5 | 90760 | passive | [{"kind": "sepith_bonus", "count": 5, "arts": 1, "craft": 0}] | 攻撃アーツで敵を倒した時に確率60％で<br>敵の落とすセピスが属性毎に5個ずつ増える |
| 621 | 1 | 90761 | passive | [{"kind": "kill_recover_cp", "cp": 3}] | 1体ごとにCP3回復 |
| 622 | 2 | 90762 | passive | [{"kind": "kill_recover_cp", "cp": 4}] | 1体ごとにCP4回復 |
| 623 | 3 | 90763 | passive | [{"kind": "kill_recover_cp", "cp": 5}] | 1体ごとにCP5回復 |
| 623 | 3 | 90763 | passive | [{"kind": "kill_recover_ep", "ep": 5}] | 1体ごとにEP5回復 |
| 624 | 4 | 90764 | passive | [{"kind": "kill_recover_cp", "cp": 6}] | 1体ごとにCP6回復 |
| 624 | 4 | 90764 | passive | [{"kind": "kill_recover_ep", "ep": 7}] | 1体ごとにEP7回復 |
| 625 | 5 | 90765 | passive | [{"kind": "kill_recover_cp", "cp": 7}] | 1体ごとにCP7回復 |
| 625 | 5 | 90765 | passive | [{"kind": "kill_recover_ep", "ep": 10}] | 1体ごとにEP10回復 |
| 1101 | 1 | 91001 | start | [{"kind": "stat", "mods": {"str": 10}}] turns=1 | 1ターンの間、STR+10% |
| 1102 | 2 | 91002 | start | [{"kind": "stat", "mods": {"str": 15}}] turns=2 | 2ターンの間、STR+15% |
| 1103 | 3 | 91003 | start | [{"kind": "stat", "mods": {"str": 20}}] turns=2 | 2ターンの間、STR+20% |
| 1103 | 3 | 91003 | pinch | [{"kind": "hit_def_down", "turns": 1, "pct": 20}] hp_below=50/max_uses=1 | 攻撃命中時、1ターン対象のDEF-20%<br>HP50%以下で発動（戦闘中1回まで） |
| 1104 | 4 | 91004 | start | [{"kind": "stat", "mods": {"str": 25}}] turns=3 | 3ターンの間、STR+25% |
| 1104 | 4 | 91004 | pinch | [{"kind": "hit_def_down", "turns": 2, "pct": 20}] hp_below=50/max_uses=1 | 攻撃命中時、2ターン対象のDEF-20%<br>HP50%以下で発動（戦闘中1回まで） |
| 1105 | 5 | 91005 | start | [{"kind": "stat", "mods": {"str": 30}}] turns=3 | 3ターンの間、STR+30% |
| 1105 | 5 | 91005 | pinch | [{"kind": "hit_def_down", "turns": 3, "pct": 20}] hp_below=50/max_uses=1 | 攻撃命中時、3ターン対象のDEF-20%<br>HP50%以下で発動（戦闘中1回まで） |
| 1111 | 1 | 91006 | passive | [{"kind": "drain_hp", "pct": 5}] | 与えたダメージの5%回復 |
| 1112 | 2 | 91007 | passive | [{"kind": "drain_hp", "pct": 8}] | 与えたダメージの8%回復 |
| 1113 | 3 | 91008 | passive | [{"kind": "drain_hp", "pct": 11}] | 与えたダメージの11%回復 |
| 1113 | 3 | 91008 | pinch | [{"kind": "stat", "mods": {"str": 10}}, {"kind": "heal_cp", "value": 10}] turns=1 hp_below=20/max_uses=1 | CP10回復/1ターンの間、STR+10%<br>HP20%以下で発動（戦闘中1回まで） |
| 1114 | 4 | 91009 | passive | [{"kind": "drain_hp", "pct": 13}] | 与えたダメージの13%回復 |
| 1114 | 4 | 91009 | pinch | [{"kind": "stat", "mods": {"str": 15}}, {"kind": "heal_cp", "value": 20}] turns=1 hp_below=20/max_uses=1 | CP20回復/1ターンの間、STR+15%<br>HP20%以下で発動（戦闘中1回まで） |
| 1115 | 5 | 91010 | passive | [{"kind": "drain_hp", "pct": 15}] | 与えたダメージの15%回復 |
| 1115 | 5 | 91010 | pinch | [{"kind": "stat", "mods": {"str": 20}}, {"kind": "heal_cp", "value": 30}] turns=1 hp_below=20/max_uses=1 | CP30回復/1ターンの間、STR+20%<br>HP20%以下で発動（戦闘中1回まで） |
| 1121 | 1 | 91011 | start | [{"kind": "stat", "mods": {"str": 5, "ats": 5}}] turns=1 | 1ターンの間、STR・ATS+5% |
| 1122 | 2 | 91012 | start | [{"kind": "stat", "mods": {"str": 7, "ats": 7}}] turns=2 | 2ターンの間、STR・ATS+7% |
| 1123 | 3 | 91013 | start | [{"kind": "stat", "mods": {"str": 9, "ats": 9}}] turns=2 | 2ターンの間、STR・ATS+9% |
| 1123 | 3 | 91013 | pinch | [{"kind": "heal_party_hp_pct", "pct": 11}] | 味方全員のHPを11%回復<br>HPが20%以下で発動（戦闘中1回まで） |
| 1124 | 4 | 91014 | start | [{"kind": "stat", "mods": {"str": 11, "ats": 11}}] turns=3 | 3ターンの間、STR・ATS+11% |
| 1124 | 4 | 91014 | pinch | [{"kind": "heal_party_hp_pct", "pct": 13}] | 味方全員のHPを13%回復<br>HPが20%以下で発動（戦闘中1回まで） |
| 1125 | 5 | 91015 | start | [{"kind": "stat", "mods": {"str": 13, "ats": 13}}] turns=3 | 3ターンの間、STR・ATS+13% |
| 1125 | 5 | 91015 | pinch | [{"kind": "heal_party_hp_pct", "pct": 15}] | 味方全員のHPを15%回復<br>HPが20%以下で発動（戦闘中1回まで） |
| 1601 | 1 | 91251 | start | [{"kind": "stat", "mods": {"ats": 10}}] turns=1 | 1ターンの間、ATS+10% |
| 1602 | 2 | 91252 | start | [{"kind": "stat", "mods": {"ats": 15}}] turns=2 | 2ターンの間、ATS+15% |
| 1603 | 3 | 91253 | start | [{"kind": "stat", "mods": {"ats": 20}}] turns=2 | 2ターンの間、ATS+20% |
| 1603 | 3 | 91253 | pinch | [{"kind": "stat", "mods": {"ats": 10}}, {"kind": "heal_ep", "value": 10}] turns=1 | EP10回復/1ターンの間、ATS+10%<br>HPが20%以下で発動（戦闘中1回まで） |
| 1604 | 4 | 91254 | start | [{"kind": "stat", "mods": {"ats": 25}}] turns=3 | 3ターンの間、ATS+25% |
| 1604 | 4 | 91254 | pinch | [{"kind": "stat", "mods": {"ats": 15}}, {"kind": "heal_ep", "value": 20}] turns=1 | EP20回復/1ターンの間、ATS+15%<br>HPが20%以下で発動（戦闘中1回まで） |
| 1605 | 5 | 91255 | start | [{"kind": "stat", "mods": {"ats": 30}}] turns=3 | 3ターンの間、ATS+30% |
| 1605 | 5 | 91255 | pinch | [{"kind": "stat", "mods": {"ats": 20}}, {"kind": "heal_ep", "value": 30}] turns=1 | EP30回復/1ターンの間、ATS+20%<br>HPが20%以下で発動（戦闘中1回まで） |
| 1611 | 1 | 91256 | passive | [{"kind": "miss_up", "value": 30}] | 回避値+30 |
| 1612 | 2 | 91257 | passive | [{"kind": "miss_up", "value": 40}] | 回避値+40 |
| 1613 | 3 | 91258 | passive | [{"kind": "miss_up", "value": 50}] | 回避値+50 |
| 1613 | 3 | 91258 | pinch | [{"kind": "reflect", "physical": 0, "magical": 1}] turns=1 hp_below=20/max_uses=1 | 1ターンの間、1回だけ魔法を反射<br>HP20%以下で発動（戦闘中1回まで） |
| 1614 | 4 | 91259 | passive | [{"kind": "miss_up", "value": 60}] | 回避値+60 |
| 1614 | 4 | 91259 | pinch | [{"kind": "reflect", "physical": 0, "magical": 1}] turns=2 hp_below=20/max_uses=1 | 2ターンの間、1回だけ魔法を反射<br>HP20%以下で発動（戦闘中1回まで） |
| 1615 | 5 | 91260 | passive | [{"kind": "miss_up", "value": 70}] | 回避値+70 |
| 1615 | 5 | 91260 | pinch | [{"kind": "immune_any", "times": 1}, {"kind": "reflect", "physical": 1, "magical": 1}] turns=2 hp_below=20/max_uses=1 | 2ターンの間、1回魔法を反射、1回物理ダメージを完全防御<br>HP20%以下で発動（戦闘中1回まで） |
| 1621 | 1 | 91261 | passive | [{"kind": "crit_rate", "pct": 20}, {"kind": "evade_crit"}] | クリティカル率+20% |
| 1622 | 2 | 91262 | passive | [{"kind": "crit_rate", "pct": 25}, {"kind": "evade_crit"}] | クリティカル率+25% |
| 1623 | 3 | 91263 | passive | [{"kind": "crit_rate", "pct": 30}, {"kind": "evade_crit"}] | クリティカル率+30% |
| 1623 | 3 | 91263 | pinch | [{"kind": "instant_death", "pct": 5}] hp_below=20/max_uses=1 | 攻撃時、5%の確率で対象に即死効果を発動<br>HP20%以下で発動（戦闘中1回まで） |
| 1624 | 4 | 91264 | passive | [{"kind": "crit_rate", "pct": 35}, {"kind": "evade_crit"}] | クリティカル率+35% |
| 1624 | 4 | 91264 | pinch | [{"kind": "instant_death", "pct": 7}] hp_below=20/max_uses=1 | 攻撃時、7%の確率で対象に即死効果を発動<br>HP20%以下で発動（戦闘中1回まで） |
| 1625 | 5 | 91265 | passive | [{"kind": "crit_rate", "pct": 40}, {"kind": "evade_crit"}] | クリティカル率+40% |
| 1625 | 5 | 91265 | pinch | [{"kind": "instant_death", "pct": 9}] hp_below=20/max_uses=1 | 攻撃時、9%の確率で対象に即死効果を発動<br>HP20%以下で発動（戦闘中1回まで） |
| 2101 | 1 | 91501 | start | [{"kind": "stat", "mods": {"spd": 7}}] turns=1 | 1ターンの間、SPD+7% |
| 2102 | 2 | 91502 | start | [{"kind": "stat", "mods": {"spd": 9}}] turns=2 | 2ターンの間、SPD+9% |
| 2103 | 3 | 91503 | start | [{"kind": "stat", "mods": {"spd": 11}}] turns=2 | 2ターンの間、SPD+11% |
| 2103 | 3 | 91503 | pinch | [{"kind": "stat", "mods": {"spd": 10}}] turns=1 hp_below=20/max_uses=1 | 1ターンの間、SPD+10%<br>HP20%以下で発動（戦闘中1回まで） |
| 2104 | 4 | 91504 | start | [{"kind": "stat", "mods": {"spd": 13}}] turns=3 | 3ターンの間、SPD+13% |
| 2104 | 4 | 91504 | pinch | [{"kind": "stat", "mods": {"spd": 15}}] turns=1 hp_below=20/max_uses=1 | 1ターンの間、SPD+15%<br>HP20%以下で発動（戦闘中1回まで） |
| 2105 | 5 | 91505 | start | [{"kind": "stat", "mods": {"spd": 15}}] turns=3 | 3ターンの間、SPD+15% |
| 2105 | 5 | 91505 | pinch | [{"kind": "stat", "mods": {"spd": 20}}] turns=1 hp_below=20/max_uses=1 | 1ターンの間、SPD+20%<br>HP20%以下で発動（戦闘中1回まで） |
| 2111 | 1 | 91506 | start | [{"kind": "heal_hp", "value": 150}] | HP150回復 |
| 2112 | 2 | 91507 | start | [{"kind": "heal_hp", "value": 300}] | HP300回復 |
| 2113 | 3 | 91508 | start | [{"kind": "heal_hp", "value": 450}] | HP450回復 |
| 2113 | 3 | 91508 | pinch | [{"kind": "regen_hp", "value": 900}] turns=3 hp_below=20/max_uses=1 | 3ターンの間、HP900回復<br>HP20%以下で発動（戦闘中1回まで） |
| 2114 | 4 | 91509 | start | [{"kind": "heal_hp", "value": 600}] | HP600回復 |
| 2114 | 4 | 91509 | pinch | [{"kind": "regen_hp", "value": 1200}] turns=3 hp_below=20/max_uses=1 | 3ターンの間、HP1200回復<br>HP20%以下で発動（戦闘中1回まで） |
| 2115 | 5 | 91510 | start | [{"kind": "heal_hp", "value": 750}] | HP750回復 |
| 2115 | 5 | 91510 | pinch | [{"kind": "regen_hp", "value": 1500}] turns=3 hp_below=20/max_uses=1 | 3ターンの間、HP1500回復<br>HP20%以下で発動（戦闘中1回まで） |
| 2121 | 1 | 91511 | start | [{"kind": "heal_ep", "value": 5}] | EP5回復 |
| 2122 | 2 | 91512 | start | [{"kind": "heal_ep", "value": 7}] | EP7回復 |
| 2123 | 3 | 91513 | start | [{"kind": "heal_ep", "value": 9}] | EP9回復 |
| 2123 | 3 | 91513 | passive | [{"kind": "arts_crit", "pct": 15}] | クリティカル発生確率15% |
| 2124 | 4 | 91514 | start | [{"kind": "heal_ep", "value": 11}] | EP11回復 |
| 2124 | 4 | 91514 | passive | [{"kind": "arts_crit", "pct": 20}] | クリティカル発生確率20% |
| 2125 | 5 | 91515 | start | [{"kind": "heal_ep", "value": 13}] | EP13回復 |
| 2125 | 5 | 91515 | passive | [{"kind": "arts_crit", "pct": 25}] | クリティカル発生確率25% |
| 2601 | 1 | 91751 | start | [{"kind": "stat", "mods": {"maxhp": 10}}] turns=2 | 2ターンの間、MAXHP+10% |
| 2602 | 2 | 91752 | start | [{"kind": "stat", "mods": {"maxhp": 15}}] turns=3 | 3ターンの間、MAXHP+15% |
| 2603 | 3 | 91753 | start | [{"kind": "stat", "mods": {"maxhp": 20}}] turns=4 | 4ターンの間、MAXHP+20% |
| 2603 | 3 | 91753 | passive_hp_low | [{"kind": "hp_low_damage", "pct": 20}] | ダメージ最大20%アップ |
| 2604 | 4 | 91754 | start | [{"kind": "stat", "mods": {"maxhp": 25}}] turns=5 | 5ターンの間、MAXHP+25% |
| 2604 | 4 | 91754 | passive_hp_low | [{"kind": "hp_low_damage", "pct": 30}] | ダメージ最大30%アップ |
| 2605 | 5 | 91755 | start | [{"kind": "stat", "mods": {"maxhp": 30}}] turns=6 | 6ターンの間、MAXHP+30% |
| 2605 | 5 | 91755 | passive_hp_low | [{"kind": "hp_low_damage", "pct": 40}] | ダメージ最大40%アップ |
| 2611 | 1 | 91756 | passive | [{"kind": "heal_up", "pct": 10}, {"kind": "rng_up", "value": 1}] | RNG+1/HP回復量+10%（戦闘中のみ） |
| 2612 | 2 | 91757 | passive | [{"kind": "heal_up", "pct": 15}, {"kind": "rng_up", "value": 2}] | RNG+2/HP回復量+15%（戦闘中のみ） |
| 2613 | 3 | 91758 | passive | [{"kind": "heal_up", "pct": 20}, {"kind": "rng_up", "value": 2}] | RNG+2/HP回復量+20%（戦闘中のみ） |
| 2613 | 3 | 91758 | passive | [{"kind": "item_save", "pct": 5}] | 発生確率5% |
| 2614 | 4 | 91759 | passive | [{"kind": "heal_up", "pct": 25}, {"kind": "rng_up", "value": 3}] | RNG+3/HP回復量+25%（戦闘中のみ） |
| 2614 | 4 | 91759 | passive | [{"kind": "item_save", "pct": 10}] | 発生確率10% |
| 2615 | 5 | 91760 | passive | [{"kind": "heal_up", "pct": 30}, {"kind": "rng_up", "value": 3}] | RNG+3/HP回復量+30%（戦闘中のみ） |
| 2615 | 5 | 91760 | passive | [{"kind": "item_save", "pct": 15}] | 発生確率15% |
| 2621 | 1 | 91761 | passive | [{"kind": "crit_damage", "pct": 10}] turns=2 | 2ターンの間、クリティカルダメージ+10% |
| 2622 | 2 | 91762 | passive | [{"kind": "crit_damage", "pct": 15}] turns=3 | 3ターンの間、クリティカルダメージ+15% |
| 2623 | 3 | 91763 | passive | [{"kind": "crit_damage", "pct": 20}] turns=4 | 4ターンの間、クリティカルダメージ+20% |
| 2623 | 3 | 91763 | passive | [{"kind": "ambush", "pct": 5}] | 発生確率5% |
| 2624 | 4 | 91764 | passive | [{"kind": "crit_damage", "pct": 25}] turns=5 | 5ターンの間、クリティカルダメージ+25% |
| 2624 | 4 | 91764 | passive | [{"kind": "ambush", "pct": 10}] | 発生確率10% |
| 2625 | 5 | 91765 | passive | [{"kind": "crit_damage", "pct": 30}] turns=6 | 6ターンの間、クリティカルダメージ+30% |
| 2625 | 5 | 91765 | passive | [{"kind": "ambush", "pct": 15}] | 発生確率15% |
| 3101 | 1 | 92001 | start | [{"kind": "sleep", "pct": 5}] | 発生確率5% |
| 3102 | 2 | 92002 | start | [{"kind": "sleep", "pct": 7}] | 発生確率7% |
| 3103 | 3 | 92003 | start | [{"kind": "sleep", "pct": 9}] | 発生確率9% |
| 3103 | 3 | 92003 | passive | [{"kind": "kill_recover", "hp": 300, "ep": 6}, {"kind": "heal_ep", "value": 6}] | 1体ごとにHP300、EP6回復 |
| 3104 | 4 | 92004 | start | [{"kind": "sleep", "pct": 11}] | 発生確率11% |
| 3104 | 4 | 92004 | passive | [{"kind": "kill_recover", "hp": 500, "ep": 8}, {"kind": "heal_ep", "value": 8}] | 1体ごとにHP500、EP8回復 |
| 3105 | 5 | 92005 | start | [{"kind": "sleep", "pct": 13}] | 発生確率13% |
| 3105 | 5 | 92005 | passive | [{"kind": "kill_recover", "hp": 700, "ep": 10}, {"kind": "heal_ep", "value": 10}] | 1体ごとにHP700、EP10回復 |
| 3111 | 1 | 92006 | start | [{"kind": "stat", "mods": {"str": 5, "ats": 5, "spd": 5}}] turns=1 | 1ターンの間、STR・ATS・SPD+5% |
| 3112 | 2 | 92007 | start | [{"kind": "stat", "mods": {"str": 8, "ats": 8, "spd": 8}}] turns=1 | 1ターンの間、STR・ATS・SPD+8% |
| 3113 | 3 | 92008 | start | [{"kind": "stat", "mods": {"str": 12, "ats": 12, "spd": 12}}] turns=1 | 1ターンの間、STR・ATS・SPD+12% |
| 3113 | 3 | 92008 | passive | [{"kind": "preemptive", "pct": 10}] | 発生確率10% |
| 3114 | 4 | 92009 | start | [{"kind": "stat", "mods": {"str": 16, "ats": 16, "spd": 16}}] turns=1 | 1ターンの間、STR・ATS・SPD+16% |
| 3114 | 4 | 92009 | passive | [{"kind": "preemptive", "pct": 15}] | 発生確率15% |
| 3115 | 5 | 92010 | start | [{"kind": "stat", "mods": {"str": 20, "ats": 20, "spd": 20}}] turns=1 | 1ターンの間、STR・ATS・SPD+20% |
| 3115 | 5 | 92010 | passive | [{"kind": "preemptive", "pct": 20}] | 発生確率20% |
| 3121 | 1 | 92011 | passive | [{"kind": "weak_element_damage", "pct": 10}] | 弱点属性ダメージ+10% |
| 3122 | 2 | 92012 | passive | [{"kind": "weak_element_damage", "pct": 15}] | 弱点属性ダメージ+15% |
| 3123 | 3 | 92013 | passive | [{"kind": "weak_element_damage", "pct": 20}] | 弱点属性ダメージ+20% |
| 3123 | 3 | 92013 | passive | [{"kind": "absorb", "pct": 10, "magical": 1, "physical": 0}] | 確率10%で魔法ダメージを吸収し、HPを回復 |
| 3124 | 4 | 92014 | passive | [{"kind": "weak_element_damage", "pct": 25}] | 弱点属性ダメージ+25% |
| 3124 | 4 | 92014 | passive | [{"kind": "absorb", "pct": 15, "magical": 1, "physical": 0}] | 確率15%で魔法ダメージを吸収し、HPを回復 |
| 3125 | 5 | 92015 | passive | [{"kind": "weak_element_damage", "pct": 30}] | 弱点属性ダメージ+30% |
| 3125 | 5 | 92015 | passive | [{"kind": "absorb", "pct": 15, "magical": 1, "physical": 1}] | 確率15%で物理・魔法ダメージを吸収し、HPを回復 |
