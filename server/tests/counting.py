"""测试用的事件：记下 count 事件里次数不为 0 的，不进存档；names 是所有事件的名字。"""


class Counted(list):
    best = None

    def __init__(self):
        super().__init__()
        self.names = []

    def emit(self, name, ctx, **data):
        self.names.append(name)
        if name == "count":
            self.append({event: n for event, n in data["what"].items() if n})
            self.best = data.get("best")

    def subscribers(self, name):
        return ()
