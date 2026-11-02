"""
把游戏的"自动战斗"开关打开（写 PlayerPrefs，等价于玩家在战斗界面点了 AI 按钮）。

为什么需要：
    我方单位的回合是 DiscState，要玩家用鼠标点技能/选目标。
    试玩是无人值守的（合成鼠标输入到不了客户端），点不了。
    但游戏自带 EntrustAISituation：
        NowUnit.GameTeam == Player && PlayerBattle.IsEntrustAI  ->  _condParams.IsAI = true
    打开之后我方单位也走 AIState，于是整场战斗都变成
        AIState -> RequestAction(111) -> 服务器给动作
    服务器就能把战斗完整推完。

    比改 DLL 好：这是玩家自己点一下就能做到的事，随时能关，也不影响正常手玩。

开关存在 PlayerPrefs 的 `<uid>_BattleAiMode`，Windows 下落在这个注册表键：
    HKCU\\Software\\UserJoy\\Akatsuki
键名会被 Unity 加后缀 `_h<无符号十进制>`，哈希是
    h = 5381; for c in key: h = (h * 33) ^ c        （32 位）
（用注册表里已有的十个键名验证过，10/10 命中，见 prefs_hash.py）

用法：
    uv run python set_battle_ai.py            # 打开（Complex）
    uv run python set_battle_ai.py 1          # Simple
    uv run python set_battle_ai.py 0          # 关掉（改回手动）
    uv run python set_battle_ai.py --uid xxx  # 指定账号
"""
import subprocess
import sys

REG_PATH = r"HKCU\Software\UserJoy\Akatsuki"
DEFAULT_UID = "uid-local-1"        # handlers.h_general 里下发的 uid


def key_hash(key: str) -> int:
    h = 5381
    for ch in key.encode("utf-8"):
        h = ((h * 33) ^ ch) & 0xFFFFFFFF
    return h


def reg_name(uid: str, name: str) -> str:
    key = f"{uid}_{name}"
    return f"{key}_h{key_hash(key)}"


def main(argv):
    mode = 2
    uid = DEFAULT_UID

    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--uid" and i + 1 < len(argv):
            uid = argv[i + 1]
            i += 2
            continue
        try:
            mode = int(a)
        except ValueError:
            print(f"无法解析参数 {a!r}")
            return 2
        i += 1

    name = reg_name(uid, "BattleAiMode")
    r = subprocess.run(["reg", "add", REG_PATH, "/v", name, "/t", "REG_DWORD",
                        "/d", str(mode), "/f"],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print("写入失败:", r.stderr.strip() or r.stdout.strip())
        return 1

    label = {0: "手动（关）", 1: "自动-简单", 2: "自动-复杂"}.get(mode, str(mode))
    print(f"OK  {uid}  BattleAiMode = {mode}（{label}）")
    print(f"    注册表键名: {name}")
    print("    下一次启动客户端生效（PlayerBattle.InitBattle 会读它）。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
