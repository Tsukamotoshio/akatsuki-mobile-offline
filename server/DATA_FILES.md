# servers/ 数据文件来源对照表（初稿，2026-10-16）

本文回答三件事：**每个数据 json 由哪个脚本生成、数据来自哪里、运行时谁在读它**。
供一键生成（build_all）与维护参考；发现出入直接改本表或指出。

约定：导出数据**不入库**（`servers/` 下 `.gitignore` 有白名单，入库的即手写配置）；
生成脚本 + 本表 = 数据的完整可复现来源。

---

## 1. 入库的手写配置（9 个）

| 文件 | 用途 | 来源 |
|---|---|---|
| `battle_spec.json` | 测试战斗规格（**运行时生成**：GM `battle` 命令写入，`battle_now.txt` 触发；平时不存在） | 工具生成/手改 |
| `bscene_override.json` | 副本战斗场景热切换表 `{section: battle_sceneId}`（改文件即时生效） | 实机对图考证（用户逐站确认） |
| `gacha_open_override.json` | 卡池强制增删 `{open:[boxId], close:[boxId]}`（`tools/gacha_cfg` 写，服务器按 mtime 热加载） | 抽卡工具生成 |
| `role_shop_custom.json` | 指名召集三页签待增删 `{add:{tab:[role]},remove:{tab:[role]}}`（工具写，应用后清空） | 抽卡工具生成 |
| `shop_star_rule.json` | 指名召集星数上限 + 推荐状数量 `{tab,cap_rarity,cost_5,cost_4,cost_overrides}`（高于上限的行改指向同角色的既有低星形态；★5=600/★4=120，cost_overrides 按行覆盖；cap=6 恢复原状） | 手写配置 / 抽卡工具写 |
| `shop_star_map.json` | 兑换映射 `{原roleID: 兑换roleID}`；同值表示 99997-99999 测试角色直接改星的特例（apply_shop_star_cap.py 生成） | apply_shop_star_cap.py |
| `mail_template.json` | GM 邮件模板 `{format,subject,sender,content}`；format=设计表 mail 行（1-4 Type1 角色发件人 / 5 Type3 運営チーム / 6 Type4 自定义但不可领取），sender 仅 Type4 用；content 支持 `{summary}`（附件摘要）。热读，下一次 GM 发邮件即生效 | 手写配置 / 抽卡工具写 |
| `role_shop_baseline.json` | 指派名召集 519 行基线快照（工具重新添加被删角色时克隆原费用） | `role_shop.json` 初始快照 |
| `mob_overrides.json` | 战斗设置工具的楼层/uid 覆盖（阵容、属性、站位、BUFF、被动） | `tools/battle_cfg` 写入 |
| `deploy_positions.json` | 战斗站位表（`battle.deploy_slots` 现读现用） | 手写整理（原版 layout 对照） |
| `dungeon_arts.json` | アーツ参数表（id → power/cost/element/target/range_kind；`dungeon.py` 读取） | 设计表整理（一次性） |
| `event_sections.json` | イベント副本实例 → section 列表 | **实测修正表**：生成器表达不了的个例（如 10513 走 prepare 回退）以本表为准 |
| `explore_unlock.json` | 探索地解锁表（触发器 20301-20371 全解码） | 设计 trigger 表全量解码（文件内含来源注释） |
| `mishi_roles.json` | みっしぃ role id 列表 | 设计表整理 |
| `section_achv_map.json` | 讨伐/扫讨类成就组 → section 列表的对应表 | 设计表整理 |
| `tutorials.json` | 教程解锁 id 列表（build_tutorials.py 可重生成，手写增补后入库） | 设计 tutorial/trigger + 人工订正 |
| `tower_floor_lineups.json` | 无限之塔 1-200 层「敵：」栏（名字+数量，含 195/200=ランダム） | akatuki.swiki.jp「無限の塔」报酬表（2026-10-21 抓取） |

## 2. 生成数据 → 生成脚本 → 来源（不入库）

| 数据文件 | 生成脚本 | 来源（design 表 / 资产） |
|---|---|---|
| `achv_meta.json` | build_achv_meta.py | design：achv / role 系 |
| `battle_meta.json` | build_battle_meta.py | design：skill 全量（power/atkType/formulaType/sMaps） |
| `skill_range.json` | build_skill_range.py | design：skill `_rng` + skill_target/role_target（`[rng, self_only, target_kind]`；target_kind 0 Map/1 自身·我方/2 敌方/3 两边，走位/自身圆心/矩阵取目标用） |
| `skill_numeric_audit.md/json` | tools/skill_numeric_audit.py | 数值审计报告：N1 数据、N2 公式差分、N3 敏感性、资源增减、黄金变化 |
| `skill_numeric_golden.json` | tools/skill_numeric_audit.py --update-golden | 数值黄金快照（固定场景 damage/资源，回归对比用） |
| `skill_passive_texts.json` | build_skill_passive_texts.py | design：skill `_note1/_note2` + text_full（type3/4 被动说明文本，审计用） |
| `passive_enemy_debuffs.json` | build_passive_enemy_debuffs.py | 文本头「敵全体」+「戦闘開始時」的被动技能 id（add 挂到敌人） |
| `passive_numeric_audit.md/json` | tools/passive_numeric_audit.py | 被动/指挥技审计：说明文本 vs add（静态）+ add vs 实际生效（行为） |
| `passive_stacking_audit.md/json` | tools/passive_stacking_audit.py | 被动数值叠加审计：原始 add vs 属性/fx/观察面板/幂等（144 组） |
| `passive_chain_audit.md/json` | tools/passive_chain_audit.py | 技能链逐级（lv1→max）数值/叠加审计（144 组 / 2311 版本） |
| `passive_text_effects.json` | build_passive_text_effects.py | 从说明文本抽出的确定性效果（反击会心/暴伤、行动结束戦闘不能回避、文本版微笑、行动结束 CP 交换/CP 回复、伤害时 CP/AT、敌 CP/自身 AT、指定技能敌 CP、必暴击/出招 AT/行动结束 AT15、被伤害净化/全队净化/使用战技净化、敌方 survive 解除、常驻会心/战技伤害/减伤、行动结束具名护盾；add 已有对应 case 时自动过滤避免双计） |
| `passive_named_buffs.json` | build_passive_named_buffs.py | 具名 buff 数值表（傀儡の守護/白銀の守護 等 69 个；授予行+内容行解析，只收可数值化效果；battle_start 型暂不发放避免覆盖 add 双计） |
| `craft_learning.json` | （本地一次性 dev_dump_craft_learning.py，**待收编**） | design：craft_learning |
| `daily_sites.json` | build_daily_sites.py | design：quest / trigger / dgn_section_info |
| `dgn_result_bonus.json` | build_dgn_result_bonus.py | design：district_event 等 |
| `equipment_tables.json` | build_equipment_tables.py | design：equipment / upgrade / cost / item / enhanced_item / item_exp / level / level_ival |
| `event_dungeons.json` | _build_event_dungeon.py | design：event_dungeon 系 |
| `explore_runs.json` | build_explore_runs.py | design：dgn_section_info / mob_group / role / role_model_info / salvage_group |
| `explore_sections.json` | build_explore_sections.py | design：dgn_section_info / quest / salvage_group / trigger |
| `floor_mobs.json` | build_floor_mobs.py | webroot 楼层 JSON（data/*floor_json*）+ design mob_group/role |
| `floor_interacts.json` | build_floor_interacts.py | webroot 楼层 JSON + design salvage_group |
| `gacha_boxes.json` | build_gacha_boxes.py | design：gacha 系 / district_event / item / role / trigger |
| `item_battle.json` | _build_item_battle.py | design：role / text |
| `level_curve.json` | build_level_curve.py | design：level_ival 系 / role |
| `mob_skills.json` | build_mob_skills.py | design：role（_skill1..6 / _addSkills）/ skill |
| `monster_book_map.json` | （`_incoming` 一次性，**待收编**） | design：monster_book 系 |
| `orbment_defaults.json` | build_orbment_data.py | design：orbment / cost |
| `progressive_price.json` | （本地一次性，**待收编**） | design：shop / progressive 系 |
| `quartz_upgrade.json` | build_quartz_upgrade.py | design：quartz 系 |
| `role_advance.json` | build_role_advance.py | design：role / skill |
| `role_names.json` | build_role_name_cache.py | design：role / role_model_info / item + text_full（抽卡工具显示名字用） |
| `gacha_banner_map.json` | build_gacha_banner_map.py | design_6：sprite 表 `ui_gacha_banner_*`（盒子封面 id → banner 精灵名，gacha_cfg 预览用） |
| `gacha_history.json` | build_gacha_history.py | 历史客户端快照（11.18 / 2023.8.22 / 2023.8.30）里终版已删除的 16 个活动池（盒/角色组/价格/封面） |
| `role_defs.json` | build_role_defs.py | design：role / role_model_info / item / skill（craftGroup 2501 = 原版 124051；2026-10-16 废案 124071 已回退） |
| `role_disband.json` | build_role_disband.py | design：role（_disband / _consumeContext） |
| `role_ep.json` | _build_ep_data.py | design：role / skill |
| `role_orbment_map.json` | （`_incoming` 一次性，**待收编**） | design：role / orbment |
| `role_shop.json` | build_role_shop.py | design：role / shop |
| `role_stats.json` | _build_role_stats.py | design：role（基础+成长） |
| `role_training.json` | build_role_training.py | design：role_training |
| `section_floors.json` | build_section_floors.py → _build_floors_v2.py（含 `_floors_overrides.py` 覆盖表） | design：dgn_section_info / floor_generating + webroot 楼层文件；10 处人工补正见覆盖表内注释 |
| `shop_meta.json` | build_shop_meta.py | design：shop / store / cost |
| `skill_adds.json` / `status_cases.json` | build_skill_adds.py | design：skill 系（附加效果/状态用例） |
| `skill_names.json` | build_skill_names.py | design：skill 表 `_name`（10066 条；含 8076/8131 通常攻撃；战斗日志/实时属性显示用） |
| `status_labels.json` | build_status_labels.py | 反编译 StatusCase/RoleAttribute 枚举 + status_cases.json + 人工中文覆盖（战斗日志人话化） |
| `skill_chains.json` | （本地一次性 dev_dump_more.py，**待收编**） | design：skill / craft 链 |
| `skill_cost.json` | _build_ep_data.py | design：role / skill |
| `text_full.json` | tools/loc export_text.py 系 | webroot design_7 文本表 |
| `training_events.json` | build_training_events.py | design：training_event / mob_group / role |
| `tower_mobs.json` | build_tower_mobs.py | `tower_floor_lineups.json`（swiki）+ design role/role_model_info + `role_battle_info.json`；1-70 层为 800001-800322 原版套装，71-199 层按目标 HP 选同名 role 变体，195/200 层 random_pool |
| `trigger_mobs.json` | build_trigger_mobs.py | design：trigger / mob_group / role（含脚本内 COUNT_OVERRIDE={1501:1,1502:1,1503:1,1623:1}，AVG 实锚） |

## 3. 备注

- **生成链验证方式**（本机惯例）：重跑脚本 → 产物与终版逐键比对（值级 diff），
  不一致先当回归处理。已如此验证：`section_floors.json`（185 键 0 差异）、
  `orbment_defaults.json`（0 差异）。
- **待收编脚本**（上表标注项）：craft_learning / skill_chains / progressive_price
  （本地已有一次性脚本）、monster_book_map / role_orbment_map（`_incoming`）——
  随后续 PR 收编进 `servers/` 后，本表同步改注。
- 生成脚本运行环境：`uv run --with UnityPy python servers/build_xxx.py`
  （读 webroot 资产的需要 UnityPy；纯 json 转换不需要）。
- 免收导出数据样例：`*_tmp*`、`save_state*`、`table_*.json`、`floor_raw_*.json`
  等为本地调试产物，不属本表。
