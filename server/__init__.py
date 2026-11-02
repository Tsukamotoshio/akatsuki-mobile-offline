"""日服手游《暁の軌跡モバイル》1.1.52 的离线服务器。

架构见本地的 docs/mobile/01-服务器架构.md：net（传输）→ core（分发、上下文）→ services → modules。
还没重写的功能经 legacy_bridge 交给 ../legacy（原作者 PC 版离线服务器的分叉，只作参考和过渡）。
"""
