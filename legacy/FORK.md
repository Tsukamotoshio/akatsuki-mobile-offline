# 日服手游离线服务器（分叉）

这个目录（原 `tools/jp_mobile/server/`，2026-11-03 改名为 `legacy/`）分叉自原作者 ywx530103141 的 PC 版离线服务器（仓库 main 的 `servers/`，提交 `6b35c5e`），导入提交 `88e622d` 署原作者。之后改成原生支持日服手游《暁の軌跡モバイル》1.1.52，逐步由同级的新服务器 `server/` 取代（新服务器只把这里当参考和过渡用的旧实现）。是否公开、如何公开由原作者决定（issue #29）。

## 已知限制

- **导出脚本还不能在这里跑**：`build_all.py` 和各 `build_*.py` 按 `servers/` 在仓库根下一级写的路径（`ROOT/servers/`、`ROOT/tools/loc`、`ROOT/webroot`），分叉后 `ROOT` 变成 `tools/jp_mobile/`，会找不到文件。暂时的做法：在仓库根用 `servers/build_all.py` 生成数据，再把生成的 `*.json` / `*.tsv` 拷进这里。数据改成从手游设计表生成时一起重写。
- 少数测试也引用 `ROOT/tools`，在这里跑同样会找不到。
- `game_server.py` 的 `BASEDIR` 是 `tools/jp_mobile/`：日志、触发文件（`*_now.txt`）写在那里。
