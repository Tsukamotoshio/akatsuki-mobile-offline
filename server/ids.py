"""RPC 模块哈希（rpc.index）。上行 S_*（客户端 → 服务器），下行 C_*。用到哪个加哪个。
数值和原作者 legacy/rpc_ids.py 一致（手游和 PC 的 40 个共有模块哈希相同，见本地 docs/findings/06-jp-mobile.md）。
"""
S_SESSION, C_SESSION = -1862137685, -1867675843
S_STATUS, C_STATUS = -1278837488, -1301679482
S_ENERGY, C_ENERGY = -1343753489, -1370980999
S_CURRENCY, C_CURRENCY = -1121954326, -1131423108
