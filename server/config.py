"""服务器配置：tools/jp_mobile/config/server.json（不进仓库，首次运行按默认值生成）。

只放玩家可能要改的东西；其余配置文件（规则数值、卡池、排期……）等对应模块需要时再加。
"""
import json
import os

DEFAULT_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config", "server.json")
DEFAULTS = {
    "bind": "127.0.0.1",      # 真机连局域网时改成 0.0.0.0
    "port": 22710,            # local_server.py 下发给客户端的游戏服端口要和它一致
    "skip_tutorials": False,  # 跳过教学引导（新手教学任务一开就直接完成，送的东西照送）
    "lang": "jp",             # 服务器发的邮件用哪种文字：jp 日文、zh 繁中；和打包 APK 时的 --lang 一样
    "admin_port": 22711,      # 管理页（选开放哪些历史卡池）的端口，只听 127.0.0.1；0 = 不开
    # 以下三项只有 run_servers.py（一键启动 / 开机常驻）用，路径相对 tools/jp_mobile
    "game_host": "10.0.2.2",  # 下发给客户端的电脑地址（模拟器里是 10.0.2.2；真机填电脑的局域网地址，同时把 bind 改成 0.0.0.0）
    "patch_cache": "../../_client/jp_mobile/cache",   # 补丁服的下载缓存目录（设备 files/ 的拷贝）
    "patch_overlay": "data/overlay",                  # 补丁服的覆盖目录（design/gacha_covers.py 的输出，存在才用）
}


def load(path=DEFAULT_PATH):
    if not os.path.exists(path):
        if path != DEFAULT_PATH:                     # 自己指定的文件不存在多半是路径拼错，不要悄悄用默认值
            raise FileNotFoundError("配置文件不存在：%s" % path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(DEFAULTS, f, ensure_ascii=False, indent=2)
        return dict(DEFAULTS)
    with open(path, encoding="utf-8-sig") as f:      # 记事本、PowerShell 改过的文件可能带 BOM
        try:
            data = json.load(f)
        except json.JSONDecodeError as e:
            raise ValueError("%s 不是有效的 JSON：%s" % (path, e)) from None
    unknown = set(data) - set(DEFAULTS)
    if unknown:
        raise ValueError("%s 里有不认识的配置项：%s（可用的：%s）" % (path, "、".join(sorted(unknown)), "、".join(DEFAULTS)))
    if data.get("lang", "jp") not in ("jp", "zh"):
        raise ValueError("%s 的 lang 只能是 jp 或 zh，不能是 %r" % (path, data["lang"]))
    return {**DEFAULTS, **data}
