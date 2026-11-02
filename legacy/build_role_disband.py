# -*- coding: utf-8 -*-
"""把 design role 表的 `_disband`（解雇退款ミラ）与 `_consumeContext`
解析成真正的 RoleConsumeContextFlag 位图（1=ConsumeOnDisband / 2=Advance /
4=Train / 8=Instruct）导出为 servers/role_disband.json，供解雇（S_ROLE 265）
校验与退款使用——游戏服没有 UnityPy，必须预导出。

⚠️ 2026-10-26 修：`_consumeContext` **不是位图**，而是
`role_consume_context` 表的行 id。客户端
`DesignRoleRow.ConsumeContextFlag` 的实现是
`GetForm<DesignRoleConsumeContextForm>().SafeGetRow(_consumeContext).ContextFlags`，
`ContextFlags` 再由该行 `_flags`（bool[4]）经
`BitwiseFlagHelper.ToValue` 转成位图（_flags[i] → 1<<i）。
旧版直接拿 `_consumeContext` 当位图 → グリーンみっしぃ★5（role 55，
`_consumeContext=6`）被当成 6（bit0=0，不可解雇），而客户端解析为
flags [1,1,0,0] = 3（**可解雇**）→ 客户端允许选择、服务器回 0 人
（用户 2026-10-26 实报"解雇一次不退出再进会提示 0 名"）。

用法: uv run --with UnityPy python servers/build_role_disband.py
"""
import io
import json
import os
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import peek_quest as P  # noqa: E402

OUT = os.path.join(HERE, "role_disband.json")


def _context_masks():
    """role_consume_context 行 id → 位图（_flags[i] → 1<<i）。"""
    _, rows = P.table("role_consume_context")
    out = {}
    for k, r in rows.items():
        flags = r.get("_flags") or []
        out[int(k)] = sum(1 << i for i, v in enumerate(flags) if v)
    return out


def main():
    _, roles = P.table("role")
    masks = _context_masks()
    out = {}
    for k, r in roles.items():
        # SafeGetRow 找不到时客户端返回 DesignRoleConsumeContextNullRow
        # （ContextFlags=Any=0）——这里同样按 0 处理。
        ctx = int(r.get("_consumeContext") or 0)
        out[str(k)] = {
            "d": int(r.get("_disband") or 0),
            "c": int(masks.get(ctx, 0)),
        }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("导出 %d 行 -> %s（%.1f KB）" % (len(out), OUT,
                                          os.path.getsize(OUT) / 1024.0))
    # 抽查
    for rid in ("201", "302", "67", "2505", "62112"):
        print("  role %s: %s" % (rid, out.get(rid)))


if __name__ == "__main__":
    main()
