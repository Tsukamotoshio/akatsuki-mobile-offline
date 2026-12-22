"""战场的格子：走得到哪里、站到哪里打得着。纯函数。

照客户端 BattleMovableCtrl（GetMovablePoints、GetAttackPath2）：203 / 206 只给落点，路是客户端自己寻的，两边规则要一样，不然会走到半路停下。
单位：state.unit；pos 是中心格，size 1 的占 3×3。
"""
SIDE = 17                                                          # 战场 17×17
CAMP = {(x, y) for x in range(5, 12) for y in range(10, 16)}       # 我方布阵的红圈，敌人不放在里面
STEPS = [(x, y) for x in (-1, 0, 1) for y in (-1, 0, 1) if x or y]


def body(pos, size):
    r = 1 if size else 0
    return {(pos[0] + x, pos[1] + y) for x in range(-r, r + 1) for y in range(-r, r + 1)}


def spread(spots, sizes, ours):
    """敌人的落点，每个敌人一个。spots：站位表给每个敌人的格子，第一格周围空出 3×3；sizes：占 3×3 格的不是 0；ours：我方的格子。
    占 3×3 的先挑，从第一格挑起；其余的站自己那格。放不下的换别人不要的，再不行找最近的空处。"""
    taken, out = {tuple(p) for p in ours}, list(spots)
    field = [(x, y) for x in range(SIDE) for y in range(SIDE) if (x, y) not in CAMP]

    def fits(pos, size):
        return not body(pos, size) & taken and body(pos, size) <= set(field)

    for i in sorted(range(len(spots)), key=lambda i: not sizes[i]):
        near = sorted(field, key=lambda p: (_square(p, spots[i]), p[1], p[0]))
        out[i] = next((p for p in [*([] if sizes[i] else [spots[i]]), *spots, *near] if fits(p, sizes[i])), spots[i])
        taken |= body(out[i], sizes[i])
    return out


def _square(a, b):
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2


def _gap(cells, others):
    return min(_square(a, b) for a in cells for b in others)


def walkable(unit, units):
    """{格子: 步数}，包括原地。八方向走；离起点的直线距离不超过 MOV；斜走时两边至少空一格。units：占着格子的单位（state.on_field）。"""
    start, size, mov = tuple(unit["pos"]), unit["size"], unit["attrs"][11]
    taken = {cell for u in units if u["order"] != unit["order"] for cell in body(u["pos"], u["size"])}
    steps, queue = {start: 0}, [start]
    for at in queue:
        for dx, dy in STEPS:
            to = (at[0] + dx, at[1] + dy)
            if to in steps or _square(start, to) > mov * mov:
                continue
            if any(not (0 <= x < SIDE and 0 <= y < SIDE) or (x, y) in taken for x, y in body(to, size)):
                continue
            if (at[0], to[1]) in taken and (to[0], at[1]) in taken:
                continue
            steps[to] = steps[at] + 1
            queue.append(to)
    return steps


def stand(unit, cells, reach, steps):
    """走到能打着目标格子 cells 的最近一格，打不着就走到离它最近的一格。返回 (格子, 打不打得着)。reach：射程，1 含斜角。"""
    start, size, limit = tuple(unit["pos"]), unit["size"], 2 if reach == 1 else reach * reach + 1e-4
    hit = [to for to in steps if _gap(body(to, size), cells) <= limit]
    if hit:
        return min(hit, key=lambda to: (steps[to], _square(start, to), to)), True
    return min(steps, key=lambda to: (_gap([to], cells), steps[to], _square(start, to), to)), False


def push(unit, units, origin, steps):
    """被推开（steps 为正）或拉近（为负）最多几格：沿 origin 和自己的连线走，碰到人、出界、拉到 origin 就停。返回停下的格子。units：占着格子的单位。"""
    start, size = tuple(unit["pos"]), unit["size"]
    dx, dy = start[0] - origin[0], start[1] - origin[1]
    far = max(abs(dx), abs(dy))
    taken = {cell for u in units if u["order"] != unit["order"] for cell in body(u["pos"], u["size"])}
    at = start
    for n in range(1, (abs(steps) if steps > 0 else min(-steps, far)) + 1 if far else 0):
        go = n if steps > 0 else -n
        to = (start[0] + round(dx * go / far), start[1] + round(dy * go / far))
        if any(not (0 <= x < SIDE and 0 <= y < SIDE) or (x, y) in taken for x, y in body(to, size)):
            break
        at = to
    return at
