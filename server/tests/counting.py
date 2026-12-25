"""测试用的事件：只记下 count 事件里次数不为 0 的，不进存档。"""


class Counted(list):
    best = None

    def emit(self, name, ctx, **data):
        if name == "count":
            self.append({event: n for event, n in data["what"].items() if n})
            self.best = data.get("best")
