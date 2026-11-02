# 日服手游离线服务器的旧实现（分叉）

这个目录（原 `tools/jp_mobile/server/`，2026-11-03 改名为 `legacy/`）分叉自原作者 ywx530103141 的 PC 版离线服务器。它只作参考和过渡用的旧实现：同级的新服务器 `server/` 原生支持日服手游《暁の軌跡モバイル》1.1.52，并逐步取代这里。是否公开、如何公开由原作者决定（issue #29）。

## 来源

- 最初：仓库 main 的 `servers/`（`6b35c5e`），导入提交 `88e622d`，署原作者。
- 2026-11-03：更新到原作者同步 PR #30 的分支头（`sync/latest-20261102`，`673a828`），更新提交署原作者，内容和该分支的 `servers/` 逐字节一致。
- 同日：#30 特意不含飞行船（归我们的 PR #18），但它的 `handlers.py` 会导入飞行船模块，所以另从 `feat/airship` 补了 `airship.py`、`airship_bonus.py`、`airship_exped.py`、`airship_prod.py`、`build_airship_data.py`（我们自己的代码）。

## 已知限制

- **导出脚本还不能在这里跑**：`build_all.py` 和各 `build_*.py` 按 `servers/` 在仓库根下一级写的路径（`ROOT/servers/`、`ROOT/tools/loc`、`ROOT/webroot`），分叉后 `ROOT` 变成 `tools/jp_mobile/`，会找不到文件。
- **数据要从同一版本的检出生成**：另开一个 `sync/latest-20261102` 的检出，把上面 5 个飞行船文件放进它的 `servers/`，跑 `servers/build_all.py --assets <AssetBundles>`（它的步骤表已含 `build_airship_data.py`），再把生成的 `*.json` / `*.tsv` 拷进这里。**不能用 main 的 `servers/build_all.py`**：main 上没有飞行船导出，也没有 #30 新增的导出脚本，生成不出 `airship_data.json` 等文件，手游会卡在飞行船同步。数据改成从手游设计表生成时一起重写。
- 少数测试也引用 `ROOT/tools`，在这里跑同样会找不到。
- `game_server.py` 的 `BASEDIR` 是 `tools/jp_mobile/`：日志、触发文件（`*_now.txt`）写在那里；存档快照写在这里的 `backups_rescue/`（已忽略）。
