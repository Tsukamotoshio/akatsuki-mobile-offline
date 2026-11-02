class GameError(Exception):
    """预期内的失败（条件不满足、资源不够……）。

    分发层收到它时丢掉处理器已排队的消息，只发 replies：错误应答长什么样各模块自己知道
    （通常是同一个应答命令、某个桶里放错误码），所以由抛出的一方给出。
    """

    def __init__(self, message, *replies):
        super().__init__(message)
        self.replies = replies
