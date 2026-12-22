"""行动顺序。纯函数，规则和客户端 TimeLineCtrl 一致——两边各算一份，每手结束时客户端会对账，对不上行动条会整条重建。

line：[[Order, 延迟], …]，按行动先后排，队首是当前行动者。倒下的单位不在里面。
"""
import math

MAX_SPD = 130
INIT_TARRY = 20                                                    # 开战、复活
MOVE_TARRY = 20                                                    # 移动、待机


def delay(tarry, spd):
    """客户端 CalcDelay：floor(tarry × 100 / SPD)，SPD 上限 130，SPD 为 0 时没有延迟。"""
    spd = max(0, min(MAX_SPD, int(spd)))
    return math.floor(round(tarry * 100 / spd, 4)) if tarry and spd else 0


def start(spds, shifts=None):
    """开战：{Order: SPD} → line。同延迟按 Order。shifts：{Order: 一开场推迟几格，负数是提前}。"""
    line = sorted(([order, max(0, delay(INIT_TARRY, spd) + (shifts or {}).get(order, 0))] for order, spd in spds.items()), key=lambda x: (x[1], x[0]))
    rebase(line)
    return line


def act(line, tarry, spd, affected=(), shift=0):
    """队首行动完，加上这一手的延迟。affected 里的单位同时推迟（shift 为负是提前，0 就当没碰到）；
    队首在里面就一起加。"""
    head = line[0][0]
    changes = {order: shift for order in affected} if shift else {}
    changes[head] = changes.get(head, 0) + delay(tarry, spd)
    _requeue(line, changes, head)
    rebase(line)


def push(line, orders, shift):
    """行动之外的推迟 / 提前（追加演出里的）。队首延迟到这一手结束（state.bury）才归零。"""
    if shift:
        _requeue(line, {order: shift for order in orders}, None)


def remove(line, order):
    line[:] = [x for x in line if x[0] != order]
    rebase(line)


def revive(line, order, spd):
    line.append([order, delay(INIT_TARRY, spd)])
    line.sort(key=lambda x: x[1])


def join(line, orders):
    """续战：全员一起回来，排在现在就轮到的人后面。"""
    line += [[order, 0] for order in orders]
    line.sort(key=lambda x: x[1])


def interrupt(line, order):
    """抢先行动（S ブレイク）：排到队首，其他人延迟 +1。"""
    for x in line:
        x[1] = -1 if x[0] == order else x[1]
    line.sort(key=lambda x: x[1])
    rebase(line)


def rebase(line):
    if line:
        base = line[0][1]
        for x in line:
            x[1] -= base


def payload(line):
    """SyncTimeline；id 是从 1 起的名次。"""
    return {"timeline_infos": {str(order): {"order": order, "id": i + 1, "delay": d} for i, (order, d) in enumerate(line)}}


def _requeue(line, changes, last):
    """改延迟（不低于 0）并重排。同延迟时没动的在前、改过的在后，行动者最后。"""
    stay = [x for x in line if x[0] not in changes]
    moved = sorted(([o, max(0, d + int(changes[o]))] for o, d in line if o in changes), key=lambda x: x[0] == last)
    line[:] = sorted(stay + moved, key=lambda x: x[1])
