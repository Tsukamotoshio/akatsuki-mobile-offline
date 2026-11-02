"""
各类 RPC 的处理函数：key = 客户端发来的 RPC index，value = fn(conn, u32, u64, s32, strs)

u32/u64/s32/strs 都是"桶列表"（每个逻辑参数一个桶），和 ServerRpc 里 push_* 的顺序一一对应：
    PlayerGeneralServerCmd(uint p1, List<uint> p2, List<string> p3)
      -> u32 = [[p1], [p2...]]      strs = [[p3...]]

推送时同理，桶的**个数**必须和客户端 ClientCmdRT 里的 pop_* 下标对得上——
少一个桶或者桶里少元素，客户端会抛 IndexOutOfRange，
而 StackCore.poll() 会把这个异常吞掉，表现为同步永久卡住（timeout=0，没有兜底）。
"""
import json
import os

import player_data as PD
import rpc_ids as R


def _json(mapping) -> str:
    return json.dumps(mapping, ensure_ascii=False, separators=(",", ":"))


def _tutorials_json() -> str:
    """全部教程 id 的"已读表"（general sync 的 tutorial 字段）。

    表由 build_tutorials.py 从 design 的 tutorial 表导出（tutorials.json）。
    读不到就退回空表（行为跟以前一样，会弹教学）。
    """
    import os
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tutorials.json")
    try:
        with open(p, encoding="utf-8") as f:
            ids = json.load(f)
    except (OSError, ValueError):
        return "{}"
    return json.dumps({str(i): 1 for i in ids}, separators=(",", ":"))



# --------------------------------------------------------------------------
# 会话
# --------------------------------------------------------------------------

def h_session(conn, u32, u64, s32, strs):
    """PlayerSessionServerCmd(uint cmd, ulong id)"""
    cmd = u32[0][0] if u32 and u32[0] else None
    sid = u64[0][0] if u64 and u64[0] else 0
    if cmd == 16:                       # HeartbeatRequest
        conn.push(R.C_SESSION, uint32=[[17], []], uint64=[[sid]], strings=[[]])


# --------------------------------------------------------------------------
# 同步步骤：商店 / 好友 / 邮件 / 签到 / 活动副本 / 通知 / 聊天室
# --------------------------------------------------------------------------

# AP 充能定价（BC 购买 AP）——progressive_price 表（2026-10-12 深夜11）
_AP_PRICE_ROWS = None


def _ap_price(times):
    """BC 购买 AP 的单价 = progressive_price 第 times 行的 _price。

    客户端 UISpendOption 显示的价格 = GetApPrice(PlayerShop.BuyApTimes)，
    服务器必须收同一个数。行 _price==-1 = 延续上一行（客户端 SetApLast
    同义）；超出最后一行沿用最后生效价（客户端 _lastData 同义）。
    """
    global _AP_PRICE_ROWS
    if _AP_PRICE_ROWS is None:
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "progressive_price.json")
        try:
            with open(p, encoding="utf-8") as f:
                _AP_PRICE_ROWS = {int(k): int(v.get("_price") or 0)
                                  for k, v in json.load(f).items()}
        except Exception:
            _AP_PRICE_ROWS = {}
    t = max(int(times or 1), 1)
    cur = 0
    for i in range(1, t + 1):
        pr = _AP_PRICE_ROWS.get(i)
        if pr is None:
            break
        if pr > 0:
            cur = pr
        # pr == -1 → 延续上一行（cur 不变）
    return cur


def h_shop(conn, u32, u64, s32, strs):
    """PlayerShopServerCmd(uint cmd, List<uint> p2, List<string> p3)

    客户端 cmd：OpenShop=256 / BuyItem=257 / SellItem=258 / SellSepith=259 /
                CombineQuartz=260 / QuickBuy=261 / BuyAp=262 / UseApItem=263 /
                BuyApTimes=264（服务器回包 = +256）
    """
    cmd = u32[0][0]
    if cmd == 256:                      # OpenShop [shopId] -> 512（products 表）
        # HandleOpenShopCmd 读 intargs[0]=shopId、intargs[1]=part（1=最后包），
        # strargs[0] = {"products":{商品行id: 已售数量}}——空表 = 都没卖过。
        # ★ 不回这条，panel_shop 的商品区就是空的（用户报"商店打不开"的一环）。
        sid = int(u32[1][0]) if len(u32) > 1 and u32[1] else 0
        conn.push(R.C_SHOP, uint32=[[512], [sid, 1]],
                  strings=[[_json({"products": {}})]])
    elif cmd == 257:                    # BuyItem [商品行id...] 数量在字符串桶
        # 实装购买（2026-10-10 用户要求）：对应 shop 表行 -> itemId + cost，
        # cost 表给"货币/物品"两种花费；够就扣、发物品、回 513（客户端按
        # 请求原样回显更新货架 + 弹购买成功）；不够回 BuyItemError=2。
        import currency as CUR
        import items as IT
        rows = [int(x) for x in (u32[1] if len(u32) > 1 and u32[1] else [])]
        amounts = []
        try:
            for s in (strs[0] if strs and strs[0] else []):
                amounts.append(max(int(s), 1))
        except (TypeError, ValueError):
            amounts = []
        meta = _shop_meta()
        cur_costs = []
        item_costs = []
        grants = []
        ok = bool(rows)
        for i, rid in enumerate(rows):
            amt = amounts[i] if i < len(amounts) else 1
            row = (meta.get("shops") or {}).get(str(rid))
            if not row or not row.get("item"):
                ok = False
                break
            cost = (meta.get("costs") or {}).get(str(row.get("cost"))) or [[], []]
            for t, a in cost[0]:
                cur_costs.append((t, a * amt))
            for iid, a in cost[1]:
                item_costs.append((iid, a * amt))
            grants.append((row["item"], amt))
        if ok:
            if not CUR.can_pay(conn, cur_costs):
                ok = False
            elif any(IT.count(conn, i) < a for i, a in item_costs):
                ok = False
        if not ok:
            conn.push(R.C_SHOP, uint32=[[65535], [2]], strings=[[]])
            import game_server as _GS0
            _GS0.log("! [商店] 购买被拒：rows=%s amounts=%s cost=%s"
                     % (rows, amounts, cur_costs))
            return
        if cur_costs:
            CUR.spend(conn, cur_costs)
        for i, a in item_costs:
            IT.take(conn, i, a)
        for i, a in grants:
            IT.grant(conn, i, a)
        conn.push(R.C_SHOP, uint32=[[513], rows],
                  strings=[[str(x) for x in amounts]])
        import game_server as _GS
        _GS.log("> [商店] 购买成功：rows=%s amounts=%s 花费=%s 获得=%s"
                % (rows, amounts, cur_costs, grants))
        # 日間 9120「特販ショップで買い物 1 回」（近似：本 mock 只有这一个商店）
        try:
            import achv as _A6
            _A6.on_daily(conn, "d_shop")
        except Exception:
            pass
        # 新人訓練 9512「工房でクオーツ 2 個を購入」（2026-10-11 全表挂钩）：
        # item 表 _class==6 = クオーツ系（商店的石英商品 id 30xxxx 全是 class 6；
        # 見 _incoming 考证：shop_meta 大 id 商品 = 300001/302001/304001…）。
        try:
            import design as _D8
            import achv as _A8
            _tbl8 = _D8.table("item")
            _nq = 0
            for _iid, _amt in grants:
                _row8 = _tbl8.get(str(_iid)) or {}
                if int(_row8.get("_class") or 0) == 6:
                    _nq += int(_amt)
            if _nq:
                _A8.bump(conn, "cum_shop_quartz", _nq)
        except Exception:
            pass
    elif cmd == 259:                    # SellSepith（耀晶片→米拉 交换）
        # 2026-10-12 深夜7（用户："耀晶片换米拉功能无效，点交换没反应"）：
        # 没处理 → 客户端 _btnExchange 等 SellSepith+256=515 一直锁着。
        # 客户端 UISellSepithList.SellSepith 发 rows=[shop 表行id…] + amounts；
        # 行 _productType==2、_itemId=CurrencyType（32..38 耀晶片）、
        # _cost → cost 表的米拉额；得米拉 = Σ miras × amount × _proportion/10000
        # （与客户端 CalcTotalMira L269320 同式）。回 515 →
        # HandleSellSepithCmd 派发事件 4（OnSellSepithFinish → ResetCost）。
        import currency as CUR
        srows = [int(x) for x in (u32[1] if len(u32) > 1 and u32[1] else [])]
        samt = []
        try:
            for s in (strs[0] if strs and strs[0] else []):
                samt.append(max(int(s), 1))
        except (TypeError, ValueError):
            pass
        meta9 = _shop_meta()
        pays = []
        mira_gain = 0
        ok9 = bool(srows)
        for i, srid in enumerate(srows):
            amt = samt[i] if i < len(samt) else 1
            row9 = (meta9.get("shops") or {}).get(str(srid))
            if not row9 or int(row9.get("ptype") or 0) != 2:
                ok9 = False
                break
            sep = int(row9.get("item") or 0)
            prop = float(row9.get("prop") or 1.0)
            c9 = (meta9.get("costs") or {}).get(str(row9.get("cost"))) or [[], []]
            m9 = 0
            for t, a in c9[0]:
                if int(t) == 16:
                    m9 = int(a)
            if not sep or m9 <= 0:
                ok9 = False
                break
            pays.append((sep, amt))
            mira_gain += int(m9 * amt * prop)
        if ok9 and not CUR.can_pay(conn, pays):
            ok9 = False
        if not ok9:
            conn.push(R.C_SHOP, uint32=[[65535], [4]], strings=[[]])
            import game_server as _GS9
            _GS9.log("! [商店] 耀晶片卖却被拒：rows=%s amounts=%s" % (srows, samt))
            return
        CUR.spend(conn, pays)
        if mira_gain:
            CUR.grant(conn, 16, mira_gain)
        conn.push(R.C_SHOP, uint32=[[515], [0]], strings=[[]])
        import game_server as _GS9b
        _GS9b.log("> [商店] 耀晶片卖却：rows=%s amounts=%s 扣=%s 得米拉=%s"
                  % (srows, samt, pays, mira_gain))
    elif cmd == 262:                    # BuyAp（BC 购买 AP 充能，+100）
        # 客户端 UISpendOption.AskConfirm -> SendBuyApCmd()（无参数）。
        # 价格 = progressive_price[BuyApTimes]（与客户端显示同源）；充值量 =
        # trigger 999 的 _aEnergyVal=100；上限封顶（客户端买前已查过超限）。
        # 回 518 后补推 520[新次数]——客户端 _buyApTimes 只在 520 里更新，
        # 不推的话下次价格还是旧的（登录同步 264 也是同一个值）。
        # （2026-10-12 深夜11 用户报"用 BC 买 AP 没反应"：262 之前没处理。）
        import currency as CUR
        import energy as E
        # ★ 2026-10-21（用户第 13 条）：BC 购买 AP 的次数档位**每业务日重置**
        # （JST 06:00，与每日任务/レイド周期同一边界）。旧实现 buy_ap_times
        # 永久累加 → 第二天价格继续按高档走，用户报"当天按次数递增，第二天
        # 应重置"。首次进新日时把档位打回 1（= progressive_price 首行）。
        _day = E.business_day()
        if int(conn.state.get("buy_ap_day") or 0) != _day:
            conn.state["buy_ap_day"] = _day
            conn.state["buy_ap_times"] = 1
        times = int(conn.state.get("buy_ap_times") or 1)
        price = _ap_price(times)
        if price <= 0 or not CUR.can_pay(conn, [(1, price)]):
            conn.push(R.C_SHOP, uint32=[[65535], [7]], strings=[[]])
            import game_server as _GSa
            _GSa.log("! [商店] BC 购买 AP 被拒：times=%s price=%s BC=%s"
                     % (times, price, CUR.get(conn, 1)))
            return
        CUR.spend(conn, [(1, price)])
        cap = E.get_cap(conn)
        new_ap = min(E.get(conn, E.ACTION) + 100, cap)
        E.set_energy(conn, E.ACTION, new_ap)    # 推 513 → HUD 实时刷新
        conn.state["buy_ap_times"] = times + 1
        conn.push(R.C_SHOP, uint32=[[518], []], strings=[[]])
        conn.push(R.C_SHOP, uint32=[[520], [times + 1]], strings=[[]])
        import game_server as _GSb
        _GSb.log("> [商店] BC 购买 AP：第 %s 次价=%s -> AP=%s（上限 %s）"
                 % (times, price, new_ap, cap))
        # 日間 9121「APチャージ 1 回」（挪到真正购买时——登录同步的 264
        # 查询不能算チャージ）
        try:
            import achv as _A7
            _A7.on_daily(conn, "d_ap")
        except Exception:
            pass
    elif cmd == 263:                    # UseApItem [itemId, amount]
        # 道具栏「使う」-> SendUseApItemCmd(itemId, count)。
        # 加量 = item._param1 触发器 _aEnergyVal（995-999 = 5/10/25/50/100）
        # × 个数；封顶同 262。回 519（成功）。
        # （2026-10-12 深夜11 用户报"使用 AP 药加 AP 没反应"：263 之前没处理。）
        import design as _D9
        import energy as E
        import items as IT
        iid = int(u32[1][0]) if len(u32) > 1 and u32[1] else 0
        amt = 1
        if len(u32) > 1 and len(u32[1]) > 1:
            amt = max(int(u32[1][1]), 1)
        irow = _D9.table("item").get(str(iid)) or {}
        trow = _D9.table("trigger").get(str(int(irow.get("_param1") or 0))) or {}
        gain = int(trow.get("_aEnergyVal") or 0) * amt
        if int(irow.get("_class") or 0) != 11 or gain <= 0 \
                or IT.count(conn, iid) < amt:
            conn.push(R.C_SHOP, uint32=[[65535], [7]], strings=[[]])
            import game_server as _GSc
            _GSc.log("! [商店] AP 药使用被拒：item=%s x%s（持有=%s gain=%s）"
                     % (iid, amt, IT.count(conn, iid), gain))
            return
        IT.take(conn, iid, amt)
        cap = E.get_cap(conn)
        new_ap = min(E.get(conn, E.ACTION) + gain, cap)
        E.set_energy(conn, E.ACTION, new_ap)
        conn.push(R.C_SHOP, uint32=[[519], []], strings=[[]])
        import game_server as _GSd
        _GSd.log("> [商店] AP 药使用：item=%s x%s -> AP=%s（上限 %s）"
                 % (iid, amt, new_ap, cap))
    elif cmd == 264:                    # BuyApTimes（查询当前档位）
        # 登录同步链里就会问（SceneSync 的 SyncCmd 列表，等事件 9）——
        # 必须回 520[times]；times = 已买次数+1 = 价格的档位（见 _ap_price）。
        # 2026-10-21：查询同 262 一样按业务日（JST 06:00）重置档位。
        import energy as E
        _day = E.business_day()
        if int(conn.state.get("buy_ap_day") or 0) != _day:
            conn.state["buy_ap_day"] = _day
            conn.state["buy_ap_times"] = 1
        times = int(conn.state.get("buy_ap_times") or 1)
        conn.push(R.C_SHOP, uint32=[[520], [times]], strings=[[]])


def h_friend(conn, u32, u64, s32, strs):
    """PlayerFriendServerCmd(uint cmd, List<uint> p2, List<string> p3)

    同步时客户端先发 274（黑名单）再发 273（好友）。
    副本准备面板另外要两条（section 的 _helperId==1 时）：
        272 helpers           -> 回 528：支援角色列表（strargs = 每条一个 Friend JSON，
                                 strargs2[0] = 已用支援记录 "[]"）
        337 use_helper(uid "")-> 回 592 use_helper_reply -> 客户端
                                 PlayerFriend.EnterDungeon() 真正进本。
                                 **不回这条就是"点开始没反应"（用户实测）**。
    """
    cmd = u32[0][0]
    if cmd == 273:                      # friends
        # string 两个桶：好友 JSON 列表 + 对应的 tag 列表，长度必须一致
        conn.push(R.C_FRIEND, uint32=[[529], []], strings=[[], []])
        # 顺手补两个可选应答，让聊天/副本准备界面也有数据
        conn.push(R.C_FRIEND, uint32=[[530], []], strings=[[], []])
        conn.push(R.C_FRIEND, uint32=[[528], []], strings=[[], ["[]"]])
    elif cmd == 274:                    # block_list
        conn.push(R.C_FRIEND, uint32=[[530], []], strings=[[], []])
    elif cmd == 272:                    # helpers：副本准备面板的支援列表
        conn.push(R.C_FRIEND, uint32=[[528], []],
                  strings=[_helper_friend_json_list(), ["[]"]])
    elif cmd == 337:                    # use_helper：玩家选了支援（uid 空=服务器自选）
        sel = strs[0][0] if (strs and strs[0]) else ""
        bot = next((b for b in HELPER_ROBOTS if b["uid"] == sel), HELPER_ROBOTS[0])
        conn.state["helper_uid"] = bot["uid"]
        conn.state["helper_rid"] = HELPER_RID
        conn.push(R.C_FRIEND, uint32=[[592], []], strings=[[], []])
        import game_server as GS
        GS.log("> [friend] 支援选中 %s → 回 use_helper_reply，客户端进本" % bot["uid"])


# 支援列表：10 个机器人（假玩家），队首角色统一クロエ（role 302 lv1）。
# 客户端把每条的 rid/rlv 变成 RoleData（列表里的立绘/等级），uid 是 337 选择回包里的键。
# JSON 字段名照 Friend 类的 JsonProperty —— 注意 "ptype" 映射 otype、"pid" 映射 oid。
HELPER_RID = 302          # クロエ（quest 101 奖励发的那个 role）
HELPER_RLV = 1
HELPER_ROBOTS = [
    {"uid": "robot%02d" % i, "name": name}
    for i, name in enumerate(
        ["カイト", "ミオ", "ユウキ", "セラ", "レン",
         "トワ", "ハル", "ナナ", "フィー", "リオ"], 1)
]


def _helper_friend_json_list():
    import json
    out = []
    for bot in HELPER_ROBOTS:
        out.append(json.dumps({
            "uid": bot["uid"], "playername": bot["name"],
            "rid": HELPER_RID, "rlv": HELPER_RLV, "ptype": 0, "pid": "",
            "alv": 1, "blv": 1, "friendnum": 0, "rbp": 0,
            "updatetime": 0, "teamname": "", "context": "", "attrbonus": 0,
        }, ensure_ascii=False))
    return out


def _mail_list_json(m):
    """邮件记录 -> 列表项 JSON（MailDataPattern 字段）。

    "6"=附件对象（字符串）: "7"=礼盒id "8"=货币 JSON 字符串 "9"=道具 JSON
    字符串 "13"=角色 JSON 字符串（客户端 SetMailList 反序列化后只用于
    **显示**——真正发奖在服务器领取时，见 _mail_grant）。
    """
    import json as _json
    return {
        "1": int(m.get("format", 1)),
        "2": m.get("uid", ""),
        "3": bool(m.get("read", False)),
        "4": [m.get("content", "")],
        "5": int(m.get("ts", 0)),
        "10": m.get("subject", "プレゼント"),
        "12": m.get("sender", "運営チーム"),
        "6": _json.dumps({
            "7": int(m.get("giftbox") or 0),
            "8": _json.dumps({str(k): int(v)
                              for k, v in (m.get("currencies") or {}).items()}),
            "9": _json.dumps({str(k): int(v)
                              for k, v in (m.get("items") or {}).items()}),
            "13": _json.dumps({str(k): int(v)
                               for k, v in (m.get("role") or {}).items()}),
            "11": 0, "14": 0,
        }, ensure_ascii=False),
    }


def _mail_grant(conn, m):
    """邮件附件实际入账（领取时服务器发奖）：物品 / 货币 / 礼盒 / 角色。

    2026-10-12：原来只发角色——GM 邮件发放功能要发道具/回路，这里补齐。
    物品走 items.grant（自带 145 推送）；货币走 currency.grant（513 推送）；
    礼盒用 rewards.resolve_group 展开成 货币+物品+角色；角色入账号 + 推
    角色同步（客户端弹窗前必须先有角色，同抽卡）。
    """
    granted = False
    items = m.get("items") or {}
    if items:
        import items as IT
        for iid_s, n in items.items():
            if int(n) > 0:
                IT.grant(conn, int(iid_s), int(n))
        granted = True
    curs = m.get("currencies") or {}
    if curs:
        import currency as CURR
        for t_s, n in curs.items():
            if int(n) > 0:
                CURR.grant(conn, int(t_s), int(n))
        granted = True
    gid = int(m.get("giftbox") or 0)
    if gid:
        try:
            import rewards as RW
            res = RW.resolve_group(gid)
            if res:
                RW.grant_result(conn, res, tag="邮件礼盒%s" % gid)
                granted = True
        except Exception:
            pass
    roles = m.get("role") or {}
    if roles:
        import player_data as PD
        for rid_s, amount in roles.items():
            rid = int(rid_s)
            n = max(int(amount), 1)
            # ×N = N 个实例（同指名召集）：新角色 = 本体 + (N-1) 複製体，
            # 已拥有 = N 个複製体（2026-10-12 深夜：GM mailrole 要能发多个）
            is_new = PD.grant_role(conn, rid)
            extra = (n - 1) if is_new else n
            if extra > 0:
                PD.add_role_dupe(conn, rid, extra)
                push_level_sync(conn)   # 複製体也要等级实体（缺了点它崩）
        push_role_sync(conn)            # ★ 先入角色表，客户端再弹提示（同抽卡）
        granted = True
    return granted


def _mail_summary(m):
    parts = []
    if m.get("items"):
        parts.append("物品%s" % m["items"])
    if m.get("currencies"):
        parts.append("货币%s" % m["currencies"])
    if m.get("giftbox"):
        parts.append("礼盒%s" % m["giftbox"])
    if m.get("role"):
        parts.append("角色%s" % m["role"])
    return "、".join(parts) or "(无附件)"


def h_mail(conn, u32, u64, s32, strs):
    """PlayerMailServerCmd(uint cmd, ulong id, List<uint> p3, List<string> p4)
    id 是客户端的托管 AsyncOp id，必须原样回传。

    邮件 JSON（MailDataPattern 字段，列表走 strargs[0] 的 List<JObject>）：
        "1"=formatId "2"=uid "3"=read "4"=content(List<string>) "5"=ts(Long)
        "10"=subject "12"=sender
        "6"=附件（对象字符串）: "7"=礼盒id "8"=货币(dict字符串)
                               "9"=道具(dict字符串) "13"=**角色**(dict字符串)
    领取（ReceiveReq=5）由**服务器**发奖（物品/货币/礼盒/角色，见 _mail_grant），
    客户端只把邮件标已读并弹提示（PlayerMail.ReceiveAttachment）。
    """
    import json as _json
    cmd = u32[0][0]
    rid = u64[0][0] if u64 and u64[0] else 0
    mails = conn.state.setdefault("mails", [])
    if cmd == 3:                        # UnreadMailCountReq
        # uint32[1] 必须有两个元素：[errno, 未读数]
        unread = sum(1 for m in mails if not m.get("read"))
        conn.push(R.C_MAIL, uint32=[[4], [0, unread]], uint64=[[rid]],
                  strings=[[]])
    elif cmd == 1:                      # MailListReq（邮件面板用）
        # uint32[1] = [errno, dataEnd]，dataEnd=1 表示整包发完
        arr = [_mail_list_json(m) for m in mails]
        conn.push(R.C_MAIL, uint32=[[2], [0, 1]], uint64=[[rid]],
                  strings=[[_json.dumps(arr, ensure_ascii=False)]])
    elif cmd == 5:                      # ReceiveReq（strArgs=[mailUid]）
        uid = strs[0][0] if strs and strs[0] else ""
        m = next((x for x in mails if x.get("uid") == uid), None)
        if m and not m.get("read"):
            m["read"] = True
            granted = _mail_grant(conn, m)
            import quests as Q
            Q.persist(conn)
            import game_server as GS
            GS.log("> 邮件 %s 领取：%s%s"
                   % (uid, _mail_summary(m),
                      "" if granted else "（无附件）"))
        conn.push(R.C_MAIL, uint32=[[6], [0]], uint64=[[rid]], strings=[[uid]])
    elif cmd == 7:                      # ReceiveAllReq
        uids = []
        for m in mails:
            if not m.get("read"):
                m["read"] = True
                uids.append(m.get("uid", ""))
                _mail_grant(conn, m)
        if uids:
            import quests as Q
            Q.persist(conn)
            import game_server as GS2
            GS2.log("> 邮件全领：%d 封" % len(uids))
        conn.push(R.C_MAIL, uint32=[[8], [0]], uint64=[[rid]],
                  strings=[[_json.dumps(uids)]])
    elif cmd == 9:                      # DeleteReq
        uid = strs[0][0] if strs and strs[0] else ""
        conn.state["mails"] = [m for m in mails if m.get("uid") != uid]
        conn.push(R.C_MAIL, uint32=[[10], [0]], uint64=[[rid]],
                  strings=[[uid]])
    elif cmd == 11:                     # DeleteAllReq
        # 回包 strargs[0] = **被删邮件 uid 的 JSON 数组**——客户端
        # PlayerMail.DeleteAllMails(strArg) 按这个列表从 _mailList 移除
        # （L333525 起）。之前回 "[]" = 一封都没删 → 用户报"邮件全部删除没反应"。
        uids = [m.get("uid", "") for m in mails]
        conn.state["mails"] = []
        conn.push(R.C_MAIL, uint32=[[12], [0]], uint64=[[rid]],
                  strings=[[_json.dumps(uids)]])


def h_login_bonus(conn, u32, u64, s32, strs):
    """PlayerLoginBonusServerCmd(uint cmd, ulong id, List<uint> p3)

    ③⁸⁴（2026-10-21 用户："登录ボックス点了没反应"）：旧实现 group_data 恒空
    → 客户端 UILoginBonus.GetNextValidMethodIndex 返回 -1 → ClosePanel()。
    现在 group_data 下发组 2（累计 3304 天）/ 组 8（每月 28 天）——prefab
    _displayMethods 与 design 表的交集；cmd17（ShowRewardList 末尾自动发）
    回 18 [0, group] 并发放当天 mail._gift 的 giftbox。详见 login_bonus.py。
    """
    cmd = u32[0][0]
    rid = u64[0][0] if u64 and u64[0] else 0
    if cmd == 1:                        # SyncReq
        # ⚠️ active 必须 =1：PanelBulletin.OpenBulletin 开头
        # `if (!PlayerLoginBonus.Active) { ClosePanel(); return; }`
        # （2026-10-16 用户："お知らせ点了没反应"）。
        import login_bonus as LB
        data = LB.sync_json(conn)
        conn.push(R.C_LOGIN_BONUS, uint32=[[2], [0]], uint64=[[rid]],
                  strings=[[data]])
    elif cmd == 17:                     # LoginBonusCheckedReq（intargs=[group]）
        # ⚠️ 请求的 intArgs 在 **uint32[1]**（生成代码
        # ServerRpc.PlayerLoginBonusServerCmd(cmd, id, List<uint>)；同形
        # PlayerBackpack/equip 都读 u32[1]，s32 是另一条 sint32 桶）。
        group = int(u32[1][0]) if len(u32) > 1 and u32[1] else 0
        import login_bonus as LB
        ok, day = LB.handle_checked(conn, group)
        import quests as Q
        Q.persist(conn)
        # 回包形状：uint32[1]=[errno, group]（客户端读 intArgs[1] 标记
        # GroupData[group].Checked=true，见 HandleLoginBonusCheckedCmd）。
        conn.push(R.C_LOGIN_BONUS, uint32=[[18], [0 if ok else 1, group]],
                  uint64=[[rid]], strings=[[""]])


def h_event_dungeon(conn, u32, u64, s32, strs):
    """PlayerEventDungeonServerCmd(uint cmd, ulong id, List<uint> p3, List<string> p4)

    EventDungeonRpcCmd：17 公开事件列表 / 19 私有事件列表（回包 18/20 形状一样：
    uint32[1] = [errno, dataEnd]，strings[0] = 列表 JSON）；37 事件副本开始
    → 回 38 [0]；21 解锁 → 回 22 [0]（防御，列表全开放后正常不再发）。

    17 和 19 是**成对出现的**：SceneSync 里这些模块串行同步，
    公开列表走完之后紧接着问私有列表，缺一个就静默卡在那里
    （加载小窗不关，但主界面还能用，不容易发现）。
    """
    cmd = u32[0][0]
    rid = u64[0][0] if u64 and u64[0] else 0
    if cmd == 17:                       # PublicEventListReq
        # uint32[1] = [errno, dataEnd]，dataEnd 必须=1
        # ⚠️ 2026-10-13 晚（用户："イベント探索点开没副本"）：此前回 "{}" →
        # 面板列表空。现按 event_dungeon 全表（119 个原版特殊イベント）下发
        # ——形状见 event_dungeon.public_list_json 头注释。
        import event_dungeon as ED
        conn.push(R.C_EVENT_DUNGEON, uint32=[[18], [0, 1]], uint64=[[rid]],
                  strings=[[ED.public_list_json(conn)]])
    elif cmd == 19:                     # PrivateEventListReq
        conn.push(R.C_EVENT_DUNGEON, uint32=[[20], [0, 1]], uint64=[[rid]],
                  strings=[["{}"]])
    elif cmd == 37:                     # StartEventDungeonReq（strArgs=[eventKey]）
        # 2026-10-13 晚②：回 38 [errno=0] —— 客户端只拿它关 loading 小窗 +
        # 完成 AsyncOp（OnClientCmdReceived 无 38 分支，真正的进本走 S_ENTER
        # 0 [instance, section]，见 dungeon.handler）。不回的话 AsyncOp 超时。
        conn.push(R.C_EVENT_DUNGEON, uint32=[[38], [0]], uint64=[[rid]],
                  strings=[[]])
    elif cmd == 21:                     # DungeonUnlockReq（章节「アンロック」）
        # 客户端发送（SendDungeonUnlockReq L326824）：intArgs=[eventType, index+1]、
        # strArgs=[eventKey]；回包 22 的读法（OnClientCmdReceived L326947）：
        #   UnlockDungeon(strArgs[0], (int)intArgs[1], long.Parse(strArgs[1]), int.Parse(strArgs[2]))
        #   → UnlockStatus[index-1] = strArgs[1]（**剩余秒数**，EventDungeon.Refresh
        #     每秒递减、到 0 回锁）、PassLimit[index-1] = strArgs[2]。
        # ⚠️ 2026-10-13 实机（用户："解锁第三个副本，却是第一个解锁了"）：
        # 此前 idx 取 u32[1][0]（=eventType，恒定 1）→ 回的永远是第 1 节。
        # 必须 **echo 请求里的 index+1**（u32[1][1]）。
        # strArgs[1]=时长（秒）：设计 _unlockTime 是**分钟**（30 → 1800s）；
        # strArgs[2]=passLimit：解锁后给的设计 _pass_limit（1）。
        key = strs[0][0] if strs and strs[0] else ""
        idx = int(u32[1][1]) if len(u32) > 1 and len(u32[1]) > 1 else 1
        secs = 1800                    # 30 分钟（设计 _unlockTime=30）
        pass_limit = "1"
        cost = 0
        try:
            import event_dungeon as _E21
            row = _E21.row_of(key)
            i0 = idx - 1
            _ut = list(row.get("unlock_time") or [])
            if 0 <= i0 < len(_ut) and int(_ut[i0] or 0) > 0:
                secs = int(_ut[i0]) * 60
            _pl = list(row.get("pass_limit") or [])
            if 0 <= i0 < len(_pl) and int(_pl[i0] or 0) != 0:
                pass_limit = str(int(_pl[i0]))
            _uc = list(row.get("unlock_cost") or [])
            if 0 <= i0 < len(_uc):
                cost = max(0, int(_uc[i0] or 0))
            # ---- 消耗「イベントの鍵」（2026-10-13 晚⑦）----
            # 设计 _unlockCost 每节 0/1/2/3（0=免费，如計略の森）；解锁文案
            # 8601 "鍵x{cost} を消費してステージを解錠"。不够 → errno=2
            # （EventDungeonRpcErrno.ApNotEnough → 客户端弹 8604「鍵が不足」，
            #  玩家随后可走 BC 购买流 cmd41）。够 → 先扣键再落账。
            if cost > 0:
                import energy as _EN7
                cur7 = _EN7.get(conn, _EN7.EVENTAP)
                if cur7 < cost:
                    conn.push(R.C_EVENT_DUNGEON,
                              uint32=[[22], [2, int(idx)]],
                              uint64=[[rid]], strings=[[key, "0", "0"]])
                    import game_server as _GS7
                    _GS7.log("> [事件] 解锁 %s[%d]：鍵不足（%s<%s）→ ApNotEnough"
                             % (key, i0, cur7, cost))
                    return
                _EN7.spend(conn, _EN7.EVENTAP, cost)
            # 落账（2026-10-13 晚⑥）：面板重开/点横幅会重新拉列表（cmd17），
            # 不存的话刚开的锁会被初值覆盖回去（"退出去重进又锁上"）。
            _E21.record_unlock(conn, _E21.event_id_of(key), i0, secs)
        except Exception:
            pass
        conn.push(R.C_EVENT_DUNGEON, uint32=[[22], [0, int(idx)]],
                  uint64=[[rid]], strings=[[key, str(secs), pass_limit]])

    elif cmd == 41:                     # BuyEvtApReq（BC 购买「イベントの鍵」，晚⑦）
        # 客户端 SendBuyEvtAp（L326886）：intArgs=[keyCount, eventType, index+1]、
        # strArgs=[eventKey]；回 **48**（BuyEvtApRply，errno=intArgs[0]；成功时
        # 客户端派发 event4 只关 loading）。
        # 流程（8624 文案"購入して探索地を開放"）：扣 BC（progressive_price
        # 价梯 × keyCount）→ 键 +keyCount（可超上限）→ **直接开放该节**
        # （index/eventKey 都随包送来）→ 推 40（购买次数，下次价阶梯进）+
        # 22（解锁数据，客户端 UnlockDungeon 落状态）。BC 不够 → errno 4。
        keyc = int(u32[1][0]) if len(u32) > 1 and len(u32[1]) > 0 else 0
        idx = int(u32[1][2]) if len(u32) > 1 and len(u32[1]) > 2 else 1
        key = strs[0][0] if strs and strs[0] else ""
        errno = 0
        try:
            import event_dungeon as _E41
            import energy as _EN41
            import currency as _C41
            per = _E41.evt_ap_price(conn)
            total = per * max(0, keyc)
            if keyc <= 0 or not _C41.spend(conn, [(1, total)]):
                errno = 4                       # ItemNotEnough（BC 不足）
            else:
                _EN41.grant(conn, _EN41.EVENTAP, keyc)
                times = int(conn.state.get("buy_evt_ap_times") or 0) + 1
                conn.state["buy_evt_ap_times"] = times
                conn.push(R.C_EVENT_DUNGEON, uint32=[[40], [0, times]],
                          uint64=[[rid]], strings=[[]])
                row = _E41.row_of(key)
                i0 = idx - 1
                secs = 1800
                pl = "1"
                _ut = list(row.get("unlock_time") or [])
                if 0 <= i0 < len(_ut) and int(_ut[i0] or 0) > 0:
                    secs = int(_ut[i0]) * 60
                _pl = list(row.get("pass_limit") or [])
                if 0 <= i0 < len(_pl) and int(_pl[i0] or 0) != 0:
                    pl = str(int(_pl[i0]))
                cost = 0
                _uc = list(row.get("unlock_cost") or [])
                if 0 <= i0 < len(_uc):
                    cost = max(0, int(_uc[i0] or 0))
                if cost > 0 and _EN41.get(conn, _EN41.EVENTAP) >= cost:
                    _EN41.spend(conn, _EN41.EVENTAP, cost)
                _E41.record_unlock(conn, _E41.event_id_of(key), i0, secs)
                conn.push(R.C_EVENT_DUNGEON, uint32=[[22], [0, int(idx)]],
                          uint64=[[rid]], strings=[[key, str(secs), pl]])
                import game_server as _GS41
                _GS41.log("> [事件] BC 买鍵 x%s（单价 %s，共 %s）→ 开放 %s[%d]"
                          % (keyc, per, total, key, i0))
        except Exception:
            errno = 4
        conn.push(R.C_EVENT_DUNGEON, uint32=[[48], [errno, 0]],
                  uint64=[[rid]], strings=[[]])


def h_notification(conn, u32, u64, s32, strs):
    """PlayerNotificationServerCmd(uint cmd, ulong id, List<uint> p3, List<string> p4)

    协议与全量/变更 json 形状见 notifications.py（客户端 Sync 拉全量列表、
    Poll 拉变更；Add 变更会弹快速栏横幅+未读角标——成就"報酬が受取可能です"
    通知就走这条路，2026-10-10 用户报"成就没同步到通知面板"补齐）。"""
    import notifications as N
    cmd = u32[0][0]
    rid = u64[0][0] if u64 and u64[0] else 0
    if cmd == 1:                        # Sync -> 17 全量列表
        conn.push(R.C_NOTIFICATION, uint32=[[17], [0]], uint64=[[rid]],
                  strings=[[N.sync_json(conn)]])
    elif cmd == 2:                      # Poll：有变更回 18，否则回 19
        # 必须回：没变更回 Empty(19)，客户端会安排 5 秒后再 Poll，节奏可控。
        # 回 Result(18) 配空数组会导致它以 RTT 速度无限刷。
        payload = N.poll_json(conn)
        if payload is not None:
            conn.push(R.C_NOTIFICATION, uint32=[[18], [0]], uint64=[[rid]],
                      strings=[[payload]])
        else:
            conn.push(R.C_NOTIFICATION, uint32=[[19], [0]], uint64=[[rid]],
                      strings=[[]])
    elif cmd == 3:                      # Add [id]（客户端侧请求，少见）
        nid = u32[1][0] if len(u32) > 1 and u32[1] else 0
        N.add(conn, nid)
        conn.push(R.C_NOTIFICATION, uint32=[[19], [0]], uint64=[[rid]],
                  strings=[[]])
    elif cmd == 4:                      # Remove [id]（领奖后客户端移除）
        nid = u32[1][0] if len(u32) > 1 and u32[1] else 0
        N.remove(conn, nid)
        conn.push(R.C_NOTIFICATION, uint32=[[19], [0]], uint64=[[rid]],
                  strings=[[]])
    elif cmd == 5:                      # Read：strings[0] = "id1, id2"
        txt = (strs[0][0] if strs and strs[0] else "") or ""
        ids = [int(x) for x in txt.replace(" ", "").split(",") if x]
        N.mark_read(conn, ids)
        conn.push(R.C_NOTIFICATION, uint32=[[19], [0]], uint64=[[rid]],
                  strings=[[]])


def h_chatroom(conn, u32, u64, s32, strs):
    """PlayerChatRoomServerCmd(uint cmd, List<uint> p2, List<string> p3)

    公屏协议（反编译 PlayerChatRoom 实证，2026-10-16 晚）：
      338 = public_msg：u32[1][0] = 客户端 GChatTimestamp，strings[0][0] = 正文；
      339 = get_pmsg_list：u32[1][0] = GChatTimestamp，无 strings（3.3s 轮询）；
      回包 769 = public_msg_list：**strings 桶每条消息一个 ChatMsgInfo JSON**
      （uid/ptype/pid/msg/name/time/bbcode）——uid=="" 的当系统跑马灯。
    客户端 GChatTimestamp 初始 = LoginTime（我们下发 0），发/收消息后 = 最后
    一条 time；338/339 都带着它来要"这之后的新消息"。

    离线单人：把玩家自己发的消息**回声**给他——此前 338 完全没接（"点送信
    没反应"）；并按时间戳回放未读（重开聊天窗能看回历史）。账本 chat_msgs
    不落盘（会话级）。"""
    import time as _t
    cmd = u32[0][0]
    log = conn.state.setdefault("chat_msgs", [])
    ts = 0
    if len(u32) > 1 and u32[1]:
        ts = int(u32[1][0] or 0)
    if cmd == 338:                      # public_msg（发送 → 回声）
        text = ""
        if strs and strs[0]:
            text = str(strs[0][0])
        if text:
            t_now = int(_t.time())
            if log and t_now <= int(log[-1].get("time") or 0):
                t_now = int(log[-1]["time"]) + 1   # 同秒多条：严格递增防漏
            msg = {
                "uid": "uid-local-1",
                "ptype": 0,
                "pid": "",
                "msg": text,
                "name": str(conn.state.get("player_name") or "Player"),
                "time": t_now,
                "bbcode": "[FFFFFF]",
            }
            log.append(msg)
            del log[:-200]              # 只留最近 200 条
            conn.push(R.C_CHATROOM, uint32=[[769], []],
                      strings=[[_json(msg)]])
            import game_server as _GSch
            _GSch.log("> [聊天] 公屏消息已回声：%r（%s）" % (text, msg["name"]))
        return
    if cmd == 339:                      # get_pmsg_list（轮询/进窗拉取）
        pending = [m for m in log if int(m.get("time") or 0) > ts]
        if pending:
            conn.push(R.C_CHATROOM, uint32=[[769], []],
                      strings=[[_json(m) for m in pending[-50:]]])
        else:
            conn.push(R.C_CHATROOM, uint32=[[769], []], strings=[[]])


# --------------------------------------------------------------------------
# 同步步骤：图鉴 / 导力器 / 任务 / 角色 / 状态
#
# 这四个模块用的是 DataSegment 分片协议：
#   第 1 条消息的 string 桶[0][0] 是"分片总数"（一个 JSON 整数，如 "1"）
#   随后 N 条消息每条是一个 JSON 文本分片，按序拼接
# 分片头只能发一次，多发会被当成数据片拼进 JSON 里导致解析失败。
# --------------------------------------------------------------------------

def h_monster_book(conn, u32, u64, s32, strs):
    """PlayerMonsterBookServerCmd —— 魔獣図鑑 + 戦闘手帳统计。

    这个是另一套分片：int 桶[1][0] == 1 表示"最后一片"。
    2026-10-11 用户报"手帐里战斗标签下的数据不计数，全是0"：
    数字来自这里（不是成就）——CombatInfoAll(258) 必须回**恰好 15 个 int**
    的数组（CombatRecordData.SetData，长度不对就整段丢弃 = 全是 0）。
    MeetList/WatchList 回真表（図鑑遭遇/登录；watch 数 = 手帳「情報記録数」）。
    """
    import battlestats as BS
    cmd = u32[0][0]
    if cmd == 256:                      # MeetList
        conn.push(R.C_MONSTER_BOOK, uint32=[[512], [1]],
                  strings=[[_json({"data": BS.book(conn).get("meet") or {}})]])
    elif cmd == 257:                    # WatchList
        conn.push(R.C_MONSTER_BOOK, uint32=[[513], [1]],
                  strings=[[_json({"data": BS.book(conn).get("watch") or {}})]])
    elif cmd == 258:                    # CombatInfoAll（不分片）
        conn.push(R.C_MONSTER_BOOK, uint32=[[516], []],
                  strings=[[_json(BS.record_payload(conn))]])


def _data_segment(conn, push_index, cmd, payload):
    """按 DataSegment 协议发一整块数据：先发片数，再发内容。"""
    conn.push(push_index, uint32=[[cmd], []], strings=[["1"]])
    conn.push(push_index, uint32=[[cmd], []], strings=[[payload]])


def _item_iid_by_slot(conn, sid):
    """按服务器背包槽号反查物品 id（导力器 272/273 用）。找不到回 0。
    ⚠️ 石英记录键可能是 "iid@slot"（同 id 多份分散记账），只取 @ 前段。"""
    try:
        for iid_s, rec in (conn.state.get("items") or {}).items():
            if int(rec.get("slot") or 0) == int(sid):
                return int(str(iid_s).split("@", 1)[0])
    except Exception:
        pass
    return 0


_QUP_CACHE = None


def _quartz_upgrade_table():
    """quartz_upgrade.json 懒加载（build_quartz_upgrade.py 导出）。"""
    global _QUP_CACHE
    if _QUP_CACHE is None:
        import json as _j
        import os as _os
        path = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                             "quartz_upgrade.json")
        try:
            with open(path, encoding="utf-8") as f:
                _QUP_CACHE = _j.load(f)
        except Exception:
            _QUP_CACHE = {"quartz": {}, "_costs": {}}
    return _QUP_CACHE


def _quartz_upgrade_info(item_id):
    """石英 item → 强化信息（None = 无升级链）。

    链（反编译 336660 / Quartz.TestUpgrade）：item._param1 = quartz 行 id →
    quartz_upgrade.json：_costOnUpgrade（cost 表 id）/ _rankOnUpgrade
    （下一个 item id）/ _xpOnUpgrade（大师石英满级 XP 门槛）/ _type
    （1=Master 2=Slot）。
    """
    try:
        import design as D
        row = D.table("item").get(str(int(item_id or 0))) or {}
        qid = str(int(row.get("_param1") or 0))
        t = _quartz_upgrade_table()
        q = (t.get("quartz") or {}).get(qid)
        if not q or not q.get("cost") or not q.get("next"):
            return None
        return {
            "qid": qid,
            "type": int(q.get("type") or 0),
            "rank": int(q.get("rank") or 0),
            "cost_id": int(q.get("cost") or 0),
            "xp_cap": int(q.get("xp") or 0),
            "next": int(q.get("next") or 0),
            "costs": (t.get("_costs") or {}).get(str(q.get("cost"))) or {},
        }
    except Exception:
        return None


MASTER_XP_PER_BATTLE = 30


def push_master_xp(conn, uids=None):
    """推 UpdateMasterQuartzXp(530)：装备中的大师石英当前 XP。

    客户端 HandleUpdateMasterQuartzXpCmd：masterQuartz.Xp = intargs[0]
    → 事件 6 → 面板"强化"按钮即时重判（Xp>=XpCap 才可点）。
    uids=None 推所有有导力器记账的角色；否则只推给出的 uid 集。
    """
    import items as _ITx
    n = 0
    for uid, m in (conn.state.get("orbments") or {}).items():
        if uids is not None and uid not in uids:
            continue
        mi = int((m or {}).get("master_iid") or 0)
        if not mi:
            continue
        info = _quartz_upgrade_info(mi)
        if not info or info["type"] != 1:
            continue
        msid = int((m or {}).get("master_sid") or 0)
        xp = _ITx.get_attr_xp(conn, mi, msid or None)
        conn.push(R.C_ORBMENT, uint32=[[530], [xp]], strings=[[uid]])
        n += 1
    return n


def award_battle_master_xp(conn, gain=None):
    """战斗胜利：给我方全员**装备中的**大师石英 +gain XP（封顶 XpOnUpgrade），
    并推 530（面板进度/放行强化）。返回 {uid: (old, new)}。

    2026-10-12：原版这里没有可考的公式（服务器侧逻辑），离线取每胜 +30
    （フォース 250 上限 ≈ 9 场）。原版行为核心 = XP 存 item attr + 530 推送
    （反编译 HandleUpdateMasterQuartzXpCmd 实锤），速率是我们的选择。
    """
    import items as _ITx
    if gain is None:
        gain = MASTER_XP_PER_BATTLE
    try:
        import battle as _B
        members = list(_B.player_starter_roles(conn)) + \
            list(_B.bench_roles(conn))
    except Exception:
        import player_data as _PD
        members = [int(r) for r in _PD.deploy_ids(conn)]
    out = {}
    for rid in members:
        uid = "role-local-%s" % rid
        m = (conn.state.get("orbments") or {}).get(uid) or {}
        mi = int(m.get("master_iid") or 0)
        if not mi:
            continue
        info = _quartz_upgrade_info(mi)
        if not info or info["type"] != 1 or info["xp_cap"] <= 0:
            continue
        # 按槽定位那一份（同 id 多份各自独立；master_sid 由 272 记账）
        msid = int(m.get("master_sid") or 0)
        old = _ITx.get_attr_xp(conn, mi, msid or None)
        new = min(old + int(gain), info["xp_cap"])
        if new != old:
            _ITx.set_attr_xp(conn, mi, new, slot=msid or None)  # 推 145
        out[uid] = (old, new)
    if out:
        push_master_xp(conn, uids=list(out.keys()))
    return out


def gm_max_master_quartz_xp(conn):
    """GM（qxpmax）：所有已拥有大师石英 XP 拉满（放行强化按钮）。
    返回 (改动物品数, 530 推送数)。"""
    import items as _ITx
    n = 0
    for iid_s, rec in list((conn.state.get("items") or {}).items()):
        try:
            iid = int(str(iid_s).split("@", 1)[0])
        except ValueError:
            continue
        info = _quartz_upgrade_info(iid)
        if not info or info["type"] != 1 or info["xp_cap"] <= 0:
            continue
        # 每条记录（石英一份一条）都拉满
        slot = int(rec.get("slot") or 0)
        if _ITx.get_attr_xp(conn, iid, slot or None) < info["xp_cap"]:
            _ITx.set_attr_xp(conn, iid, info["xp_cap"], slot=slot or None)
            n += 1
    p = push_master_xp(conn)
    try:
        import quests as _Q
        _Q.persist(conn)
    except Exception:
        pass
    return n, p


def _rid_by_uid(conn, uid):
    """uid → rid（**含覚醒变身覆写/複製体实例**；串解析兜底）。

    2026-10-12 深夜实锤：272 修了、273/274/288 漏了——变身后客户端发来的
    uid 仍是 "role-local-62105"，rsplit 拼出旧 rid 62105 → push_role_update
    推一条**幽灵条目**（roles_data 键 62105 / uid 重复）→ 真条目（pid 62106）
    保持旧数据 → "回路脱下后属性没有正确扣减"（槽位靠本地模型正确刷新，
    属性读的是没更新的旧角色数据）。
    """
    if not uid:
        return 0
    try:
        import player_data as _PD
        info = _PD.uid_index(conn).get(uid)
        if info:
            return int(info[0])
    except Exception:
        pass
    try:
        return int(uid.rsplit("-", 1)[-1])
    except (ValueError, AttributeError):
        return 0


def h_orbment(conn, u32, u64, s32, strs):
    """PlayerOrbmentServerCmd —— 回路（導力器）面板。

    2026-10-11 用户报"回路界面进不去，点了没反应"：
    登录时客户端发 Sync(256)，我们回的是 `{"orbments":{}}` **空表** ——
    面板打不开/没内容。现按真实数据回：
        {uid: {"id": role._orbment, "master_quartz_sid": 0,
               "slot_ranks": 设计默认解锁槽, "slot_quartz_iids/sids": {}}}
    插拔石英（272 Insert / 273 Remove）也得回包，否则插石英时挂住：
        528 [slot, 背包槽id] + uid / 529 [slot] + uid（客户端按背包槽反查石英）。
    288 开槽 / 289 升级槽：2026-10-11 实装 —— 回 544/545 + 按 design cost 表
    （1500xx 耀晶片）实际扣费，不够回 Error(65535, 4/5)；成功后重推角色数据
    （角色 MAX EP = Σ槽 EP，客户端只在收角色数据时重算）。
    """
    cmd = u32[0][0]
    arg = u32[1] if len(u32) > 1 else []
    if cmd == 256:                      # Sync
        _data_segment(conn, R.C_ORBMENT, 512, _orbment_payload(conn))
        # ③⁷⁹i：星盘（メディカルクォーツ）数据没有专用请求——登录后客户端
        # 必发这次 orbment Sync，在这里把每个角色的 StarPlateData 推下去；
        # 否则 panel_star_plate 打开时 GetStarPlateData=NRE（用户截图卡在
        # 强化页 + TestTestName 占位）。见 starplate.py 头注释。
        try:
            import starplate as _SP
            _SP.push_all(conn)
        except Exception as _e:
            try:
                import game_server as _GSsp
                _GSsp.log("! [星盘] 推送失败：%s %s"
                          % (type(_e).__name__, _e))
            except Exception:
                pass
    elif cmd == 272:                    # InsertQuartz [slot, bpType, 背包槽id] + uid
        uid = strs[0][0] if strs and strs[0] else ""
        slot = int(arg[0]) if arg else 0
        sid = int(arg[2]) if len(arg) > 2 else 0
        iid = _item_iid_by_slot(conn, sid)
        # ③⁷⁸ P0（orbmentM 调查）：无效插入若照回 528，客户端按
        # GetQuartzByBackpackSlotId(8, sid) 反查不到石英 → return，不发事件 4，
        # 面板 WaitForRpcEvents(超时 0f) 永久转圈。按协议回 Error(65535,1)。
        if not uid or not sid or not iid:
            conn.push(R.C_ORBMENT, uint32=[[65535], [1]], strings=[[uid]])
            import game_server as _GS0
            _GS0.log("! [回路] 插入被拒（errno=1）：uid=%r slot=%s sid=%s iid=%s"
                     % (uid, slot, sid, iid))
            return
        old_iid = 0
        if uid and sid:
            st = conn.state.setdefault("orbments", {})
            m = st.setdefault(uid, {})
            # 2026-10-12 修"替换装备后换下来的回路消失"：槽已有占用（替换插入）
            # 时，先把**旧石英**记下来——它当初装备时类型 2 展示镜像被撤掉了，
            # 覆盖记账后必须把它的镜像**还回背包**，否则它只剩类型 8（正常 UI
            # 看不到）→ "消失了"（重新登录前都看不见）。
            if slot == 0:
                old_iid = int(m.get("master_iid") or 0)
                old_sid = int(m.get("master_sid") or 0)
            else:
                old_iid = int((m.get("iids") or {}).get(str(slot)) or 0)
                old_sid = int((m.get("slots") or {}).get(str(slot)) or 0)
            if slot == 0:
                m["master_sid"] = sid
                if iid:
                    m["master_iid"] = iid
            else:
                m.setdefault("slots", {})[str(slot)] = sid
                if iid:
                    m.setdefault("iids", {})[str(slot)] = iid
        conn.push(R.C_ORBMENT, uint32=[[528], [slot, sid]], strings=[[uid]])
        if slot == 0:
            # ③⁷⁸ P1：装 M 石英（槽0）后顺带推 530（当前 Xp）——老档/无 attr 的
            # 副本也能立刻让"强化"按钮按 Xp>=XpCap 正确判定。
            try:
                push_master_xp(conn, [uid])
            except Exception:
                pass
        import game_server as _GS
        if iid:
            # 装备中：撤掉所在处（loc）展示副本（只留类型 8 查询源；拔下再推回）。
            # 2026-10-12 深夜9：按**槽**定位（同 id 多份各自独立）
            try:
                import items as _IT
                _IT.push_bag_mirror(conn, sid, add=False)
                if old_sid and old_sid != sid:
                    # 换下来的旧石英回到原处展示（同槽重插不动）
                    _IT.push_bag_mirror(conn, old_sid, add=True)
                    _GS.log("> [回路] %s 槽%s 替换：旧石英 %s（槽%s）还回背包"
                            % (uid, slot, old_iid, old_sid))
                _IT._persist(conn)
            except Exception:
                pass
        # 2026-10-11 晚修 + 2026-10-12 修正：必须重推**该角色**的角色数据
        # （SyncRole 561，派发 PlayerRole 事件 2）——RoleData.quartz 驱动属性
        # 重算，且事件 2 → 团队栏事件 6 → 面板 Role setter → _dashboard.Orbment
        # 重读本地 Orbment（槽位显示立即刷新）。为什么是 561 不是 513：
        # 见 push_role_update 注释（513 只派发事件 1，面板不刷新）。
        # uid → rid 反查走实例表（含覚醒变身 uid 覆写，见 _rid_by_uid）
        _rid = _rid_by_uid(conn, uid)
        if _rid:
            push_role_update(conn, [_rid])
        try:
            import quests as _Q3
            _Q3.persist(conn)
        except Exception:
            pass
        _GS.log("> [回路] %s 槽%s 插入石英（背包槽 %s / item %s）"
                % (uid, slot, sid, iid))
    elif cmd == 273:                    # RemoveQuartz [slot] + uid
        uid = strs[0][0] if strs and strs[0] else ""
        slot = int(arg[0]) if arg else 0
        # ③⁷⁸ P0：uid 空/无效时若回 529，客户端 HasOrbment 为假 → 不发事件 5 →
        # 面板转圈。按协议回 Error(65535,2)。（空槽回 529 保持原样：客户端
        # Remove 分支先判 HasOrbment，本地有导力器时 HasQuartz 由本地态决定。）
        if not uid:
            conn.push(R.C_ORBMENT, uint32=[[65535], [2]], strings=[[uid]])
            import game_server as _GS1
            _GS1.log("! [回路] 解除被拒（errno=2）：uid 空 slot=%s" % slot)
            return
        m = (conn.state.setdefault("orbments", {}).setdefault(uid, {})
             if uid else {})
        iid = 0
        sid_off = 0
        if slot == 0:
            iid = int(m.pop("master_iid", 0) or 0)
            sid_off = int(m.pop("master_sid", 0) or 0)
            # ⚠️ 0 标记：覆盖设计默认主石英（role_def 的 quartz[0] 覆盖要看到它，
            # 拔除后不能退回 _slotDefaultQuartzs 的默认值）
            m["master_iid"] = 0
        else:
            iid = int((m.get("iids") or {}).pop(str(slot), 0) or 0)
            sid_off = int((m.get("slots") or {}).pop(str(slot), 0) or 0)
            m.setdefault("iids", {})[str(slot)] = 0
        conn.push(R.C_ORBMENT, uint32=[[529], [slot]], strings=[[uid]])
        if iid and sid_off:
            # 拔下：恢复所在处（loc）展示副本（重新回到背包列表）。
            # 2026-10-12 深夜9：按**槽**定位（同 id 多份各自独立）
            try:
                import items as _IT2
                _IT2.push_bag_mirror(conn, sid_off, add=True)
                _IT2._persist(conn)
            except Exception:
                pass
        # 同 272：SyncRole 561 重推该角色（事件 2 → 面板立即刷新"装備なし"）。
        # ⚠️ 必须走 _rid_by_uid（变身角色 uid 与 rid 不一致，见其注释）
        _rid2 = _rid_by_uid(conn, uid)
        if _rid2:
            push_role_update(conn, [_rid2])
        try:
            import quests as _Q4
            _Q4.persist(conn)
        except Exception:
            pass
        try:
            import game_server as _GS2
            _GS2.log("> [回路] %s 槽%s 解除石英（item %s）" % (uid, slot, iid))
        except Exception:
            pass
    elif cmd == 274:                    # UpgradeQuartz [slot, bpType, 背包槽] + uid
        # 石英强化（2026-10-12 实装——之前 274 没接，面板 WaitForReply 永远收不到
        # 事件 7 → "强化没反应/一直转"）。链路（反编译考证）：
        #   费用 = quartz 行 _costOnUpgrade → cost 表（货币/物品）；
        #   强化 = 该石英 item **同背包槽**替换为 _rankOnUpgrade（下一个 item id）——
        #   客户端 531 处理按（原）背包槽 GetQuartzByBackpackSlotId 反查新石英，
        #   槽绝不能变（见 items.replace_item）。
        #   大师石英（type=1）要求 Xp >= _xpOnUpgrade —— XP 存 item.attr["xp"]
        #   （战斗胜利 award_battle_master_xp 累积 / GM qxpmax 拉满；
        #   530 推送让面板按钮即时放行）。
        # 回 531（原样回显 [slot, bpType, 背包槽] + uid）→ 客户端 Lookup 新石英 +
        # Remove/Insert 进本地 Orbment + 事件 7（面板收尾+弹"强化成功"）。
        # 装备中的还要 561 重推角色（quartz[] 里 id 变了 → 属性重算）。
        # 失败 → Error(65535, 3=UpgradeQuartzError)：事件 255 会打断 Waiter。
        import game_server as _GSU
        import currency as CUR2
        import items as IT3
        uid = strs[0][0] if strs and strs[0] else ""
        slot = int(arg[0]) if arg else 0
        bpt = int(arg[1]) if len(arg) > 1 else 0
        sid = int(arg[2]) if len(arg) > 2 else 0
        iid = _item_iid_by_slot(conn, sid)
        info = _quartz_upgrade_info(iid) if iid else None
        err = 0
        if not info:
            err = 3
        elif info["type"] == 1 and info["xp_cap"] > 0:
            # 大师石英门槛 = 实际 XP（item.attr.xp，战斗积累/530 推送的那条）。
            # 2026-10-12 起战斗胜利会给装备中的大师石英 +XP，满了即可强化。
            # ⚠️ 按槽取那一份的 XP（同 id 多份各自独立，深夜9）
            if IT3.get_attr_xp(conn, iid, sid) < info["xp_cap"]:
                err = 3
        pays = []
        item_costs = []
        if not err:
            cost = info.get("costs") or {}
            pays = [(int(t), int(a)) for t, a in (cost.get("curr") or [])]
            item_costs = [(int(i2), int(a)) for i2, a in (cost.get("item") or [])]
            if pays and not CUR2.can_pay(conn, pays):
                err = 3
            if not err:
                for i2, a in item_costs:
                    if IT3.count(conn, i2) < a:
                        err = 3
                        break
        if err:
            conn.push(R.C_ORBMENT, uint32=[[65535], [3]], strings=[[uid]])
            _GSU.log("! [回路] 强化失败（errno=3）：uid=%s 槽%s 背包槽%s item=%s"
                     % (uid, slot, sid, iid))
            return
        if pays:
            CUR2.spend(conn, pays)
        for i2, a in item_costs:
            IT3.take(conn, i2, a)
        # 先改导力器记账（旧 id -> 新 id）——replace_item 推 145 时 push_types
        # 要用新状态判断"装备中只留类型 8"。
        new_iid = int(info["next"])
        if uid:
            m = ((conn.state.get("orbments") or {}).get(uid)) or {}
            try:
                if slot == 0 and int(m.get("master_iid") or 0) == iid:
                    m["master_iid"] = new_iid
                elif slot != 0 and int((m.get("iids") or {}).get(str(slot))
                                       or 0) == iid:
                    m["iids"][str(slot)] = new_iid
            except Exception:
                pass
        # 按**背包槽**替换那一份（同 id 多份各自独立强化；深夜9）
        IT3.replace_item(conn, sid, new_iid, iid)
        # 顺序要紧：145（同槽替换）先于 531 —— 客户端 531 处理按背包槽反查
        # 新石英，查到的必须是替换后的 item（push 顺序 = 处理顺序）。
        # ③⁷⁸ P1：bpt 归一化为 BackpackType.Quartz(5)——客户端 531 处理用它转
        # ClientBackpackType 反查：只有 Quartz(8) 分支才把新石英塞回本地 Orbment
        # （否则已装备槽强化后槽位显示空）。5 对持ち物流也安全（恒存在的 8 键）。
        conn.push(R.C_ORBMENT, uint32=[[531], [slot, 5, sid]],
                  strings=[[uid]])
        _rid3 = _rid_by_uid(conn, uid)
        if _rid3:
            push_role_update(conn, [_rid3])
        try:
            import quests as _Q5
            _Q5.persist(conn)
        except Exception:
            pass
        # 成就（2026-10-12 深夜8，用户："新人训练强化回路任务不计数"）：
        #   9504「クオーツ強化3回」/9526(6回)/9545(10回) 的计数键 = cum_quartz；
        #   日間 9115 = d_quartz（achv.py 的键表实锤）。
        try:
            import achv as _A9
            _A9.bump(conn, "cum_quartz", 1)
            _A9.on_daily(conn, "d_quartz")
        except Exception:
            pass
        _GSU.log("> [回路] %s 槽%s 强化石英 %s -> %s（cost %s 扣 %s%s）"
                 % (uid, slot, iid, new_iid, info["cost_id"], pays,
                    (" + 物品 %s" % item_costs) if item_costs else ""))
    elif cmd in (288, 289):             # UnlockSlot [slot] / UpgradeSlot [slot] + uid
        # 客户端协议：回 [544] UnlockSlot / [545] UpgradeSlot + [slot] + uid
        # （OrbmentRpcClientCmd 枚举；HandleUnlockSlotCmd 里 orbment.UnlockSlot
        # 是本地改 rank，服务器只为权威记账 + 扣费）。
        # 消耗来自 design orbment 的 _slotCostsOnUnlock/_slotCostsOnUpgrade
        # （150001-150016，全部是 32-38 耀晶片），已在 orbment_defaults.json
        # 的 unlock_costs/upgrade_costs + _costs；不够 → Error(65535, 4/5)。
        # ⚠️ 成功后必须 push_role_sync：角色 MAX EP = Σ(各槽 EP)，而客户端只在
        # 收到角色数据时经 RoleData.SetRoleFormula 重算（读 orbment[] 数组）——
        # 不重推的话 544/545 只改了面板显示，角色身上没有（2026-10-11 修复）。
        uid = strs[0][0] if strs and strs[0] else ""
        slot = int(arg[0]) if arg else 0
        import game_server as _GS
        import currency as CUR
        rid = _rid_by_uid(conn, uid)    # 变身 uid 覆写安全
        oid = PD.orbment_id_of(rid) if rid else 0
        row = PD.orbment_row(oid)
        ranks = PD.orbment_slot_ranks(rid, conn) if rid else {}
        cur = int(ranks.get(slot) or 0)
        err = 0
        cost_id = 0
        if not (uid and rid and oid and 1 <= slot <= 6):
            err = 4 if cmd == 288 else 5
        elif cmd == 288:                # 开封：槽必须还锁着（rank 0）
            if cur > 0:
                err = 4
            else:
                cost_id = int((row.get("unlock_costs") or {}).get(str(slot)) or 0)
        else:                           # 强化：rank +1，必须有下一级
            if cur <= 0 or cur >= PD.orbment_max_rank(oid, slot):
                err = 5
            else:
                cost_id = int(((row.get("upgrade_costs") or {})
                               .get(str(slot)) or [0] * cur)[cur - 1] or 0)
        cost = PD.orbment_costs(cost_id) if cost_id else {}
        pays = [(int(t), int(a)) for t, a in (cost.get("curr") or [])]
        if cost.get("item"):
            # 现有 cost 行（1500xx）全是耀晶片，无物品项；真出现时报警不静默
            _GS.log("! [回路] cost %s 含物品消耗，未实装扣除：%s"
                    % (cost_id, cost.get("item")))
        if not err and pays and not CUR.can_pay(conn, pays):
            err = 4 if cmd == 288 else 5
        if err:
            conn.push(R.C_ORBMENT, uint32=[[65535], [err]], strings=[[uid]])
            _GS.log("> [回路] %s 槽%s %s失败（errno=%s 当前rank=%s）-> %s"
                    % (uid, slot, "开封" if cmd == 288 else "强化",
                       err, cur, conn.addr))
            return
        if pays:
            CUR.spend(conn, pays)       # 先查够了；扣完自动推 Currency Update
        st = conn.state.setdefault("orbments", {})
        rk = st.setdefault(uid, {}).setdefault("ranks", {})
        if cmd == 288:                  # 开封：rank 0 → 1
            rk[str(slot)] = 1
            conn.push(R.C_ORBMENT, uint32=[[544], [slot]], strings=[[uid]])
            _GS.log("> [回路] %s 槽%s 开封 → Lv1（cost %s 扣 %s）-> %s"
                    % (uid, slot, cost_id, pays, conn.addr))
        else:                           # 强化：rank +1
            rk[str(slot)] = cur + 1
            conn.push(R.C_ORBMENT, uint32=[[545], [slot]], strings=[[uid]])
            _GS.log("> [回路] %s 槽%s 强化 → Lv%s（cost %s 扣 %s）-> %s"
                    % (uid, slot, cur + 1, cost_id, pays, conn.addr))
        # 成就计数：9513「スロット解放3回」= cum_slot_open（开封/强化都算一次操作）
        try:
            import achv as _A9b
            if cmd == 288:
                _A9b.bump(conn, "cum_slot_open", 1)
        except Exception:
            pass
        push_role_update(conn, [rid])   # 角色 MAX EP 重算 + 面板刷新（561/事件 2）
        try:
            import quests as Q2
            Q2.persist(conn)
        except Exception:
            pass


def _valid_quartz_slot(conn, iid, sid):
    """槽上石英的背包校验：返回可用的背包槽 id；石英已不存在返回 None。

    ③⁷⁹f（用户报"orbmentM 按钮点进去还是错乱的"）数据侧自愈：
    62105 槽3 的账本写着 item 300006 / 背包槽 28，但存档 items 里根本没有
    这条记录（曾经卖掉/合成掉了）。客户端 Orbment.OnDeserialized 会走
    `GetQuartzByBackpackItemId(Quartz, 300006)` → null →
    `InsertQuartz(3, null)`：HasQuartz(3)=true 但 GetQuartz(3)=null，
    面板任何 GetQuartz(...).Id 都会 NRE/渲染错乱。规则：
      * Quartz 袋（bp=8）里还有该 iid 的记录 → 用记录槽；原 sid 失效时
        按 iid 重新定位并回写账本（石英槽号可能因整理/迁移变化）。
      * 没有记录 → 丢掉这个槽（不发给客户端）。"""
    try:
        import items as _ITq
        recs = [_r for _k, _r in _ITq._recs(conn, iid)
                if int(_r.get("bp") or 0) == 8
                and int(_r.get("a") or 0) > 0]
    except Exception:
        recs = []
    if not recs:
        return None
    slots = sorted({int(_r.get("slot") or 0) for _r in recs})
    try:
        sid = int(sid or 0)
    except (TypeError, ValueError):
        sid = 0
    if sid in slots:
        return sid
    return slots[0]


def _orbment_payload(conn):
    """orbments 同步载荷（Owned 角色逐人给导力器）。

    role._orbment -> 客户端 DesignOrbmentForm.SafeGetRow(id) 存在性已核查
    （283 个引用 id 全在 orbment 表）。插入的石英记账在 conn.state["orbments"]。

    ⚠️ 2026-10-11 修复：键必须用**角色 uid**（"role-local-<rid>"，与玩家
    角色/队伍数据一致），不能用裸 role id——否则客户端 HasOrbment(uid)
    查不到 → Orbment 属性返回 null → panel_orbment 打开时
    SubPanelOrbmentQuartzs.CreatePlainPreview() 里 Orbment.GetElements()
    抛 NullReferenceException（报错见 output_log.txt）。
    """
    import json as _j
    import player_data as PD

    st = conn.state.get("orbments") or {}
    out = {}
    for rid in PD.roles_owned(conn):
        oid = PD.orbment_id_of(rid)
        if not oid:
            continue
        # ⚠️ 2026-10-12 深夜：必须用 base_uid_of（含覚醒变身 uid 覆写）——
        # 62106 的角色 uid 是 "role-local-62105"，这里拼 "role-local-62106"
        # 客户端就 HasOrbment(uid)=false → Orbment null → 导力器页异常/空白
        # （用户报"觉醒以后回路全部不见了、装备列表错乱"）。
        uid = PD.base_uid_of(conn, rid)
        mine = st.get(uid) or {}
        # 默认 rank + state 覆盖 + 越界钳制（rank 超过 maxRank 时客户端
        # GetSlotEp 会 IndexOutOfRange —— 见 player_data.orbment_slot_ranks）
        ranks = {str(s): int(v)
                 for s, v in PD.orbment_slot_ranks(rid, conn).items()}
        # ⚠️ 过滤 0 值：273 拔除会写 0 标记（role_def 覆盖用），但同步载荷里
        # 带 0 会让客户端 Orbment.OnDeserialized 走 GetQuartzByBackpackSlotId
        # (Quartz, 0)=null → InsertQuartz(slot, null)（HasQuartz 变 true 但
        # GetQuartz 为 null，别处再查会炸）。"槽不在表里" = 无石英，语义一致。
        # 槽石英校验（③⁷⁹f）：记录已不存在 → 丢弃该槽；sid 失效 → 按 iid
        # 重新定位并回写账本（防止客户端 InsertQuartz(slot, null)）。
        qi, qs = {}, {}
        for s, v in sorted((mine.get("iids") or {}).items(),
                           key=lambda kv: int(kv[0])):
            try:
                iidq = int(v or 0)
            except (TypeError, ValueError):
                continue
            if not iidq:
                continue
            sidq = _valid_quartz_slot(
                conn, iidq, (mine.get("slots") or {}).get(s))
            if sidq is None:
                try:
                    import game_server as _GSq
                    _GSq.log("! [回路] uid=%s 槽%s 引用的 item %s 已不在"
                             "背包 -> 从同步载荷中丢弃（账本保留原值）"
                             % (uid, s, iidq))
                except Exception:
                    pass
                continue
            if int((mine.get("slots") or {}).get(s) or 0) != sidq:
                mine.setdefault("slots", {})[s] = sidq
            qi[s] = iidq
            qs[s] = sidq
        msid = int(mine.get("master_sid") or 0)
        miid = int(mine.get("master_iid") or 0)
        if miid:
            msid2 = _valid_quartz_slot(conn, miid, msid)
            if msid2 is None:
                msid = 0
                try:
                    import game_server as _GSm
                    _GSm.log("! [回路] uid=%s M 石英 item %s 已不在背包 ->"
                             " 同步时 M 槽按空处理" % (uid, miid))
                except Exception:
                    pass
            else:
                msid = msid2
                if int(mine.get("master_sid") or 0) != msid2:
                    mine["master_sid"] = msid2
        out[uid] = {
            "id": oid,
            "master_quartz_sid": msid,
            "slot_ranks": ranks,
            "slot_quartz_iids": qi,
            "slot_quartz_sids": qs,
        }
    return _j.dumps({"orbments": out}, ensure_ascii=False,
                    separators=(",", ":"))


def h_quest(conn, u32, u64, s32, strs):
    """PlayerQuestServerCmd(uint cmd, List<uint> p2)

    任务 101 是序章任务。SceneExploration.OnPanelLoaded 里：
        status = QuestUtil.GetStatus(101)
        if (status == Startable || status == Unstartable)  -> 播开场 AVG + 新手战斗
        else                                              -> ChangeToDistrict() 正常进场
    而 QuestUtil.GetStatusWithoutTriggerCheck 会优先采用服务器下发的任务状态，
    所以把 101 报成 Completed(4) 就能跳过序章那条分支。

    ⚠️ 另外三个 cmd 以前没接，**接任务会直接挂住**：
        257 Start    -> 回 Start(513)     客户端 UIGuildQuestButton.SendStartCmd 等事件 17
        258 Complete -> 回 Complete(514)  等事件 18
        259 Abort    -> 回 Abort(516)     等事件 20
    客户端 PlayerQuest.OnClientCmdReceived 里这三个的回包都只读 intargs[0] = 任务 id。

    回包形状（PlayerQuestClientCmdRT）：uint32[0]=cmd / uint32[1]=参数数组 / strings[0]=字符串数组。
    """
    import game_server as GS
    import quests as Q

    cmd = u32[0][0]
    arg = u32[1] if len(u32) > 1 else []

    # 日替任务周期复位（③⁷⁹f）：登录同步/接取/报告前都先过一次换期检查
    # （JST 06:00 换日；跨期时推 517 Reset，客户端条目删除后重新可接）。
    try:
        Q.daily_quests_rollover(conn)
    except Exception as e:
        GS.log("! [每日讨伐] 周期复位失败：%s %s" % (type(e).__name__, e))

    if cmd == 256:                      # Sync
        # 上报"可见任务表"：状态表 + 可接取的主线（101 没接过报 Startable）。
        # 101 不在表里=Startable 时 SceneExploration 会播开场 AVG(10001)（序章）；
        # 序章打完服务器自动接取 101（battle._send_back_to_city），
        # 之后同步的就是 Pending，AVG 不会再播。
        # ★ 先发 After/Future 日期覆盖（544），客户端优先于设计表日期
        #   （2026-10-18 用户指定窗口 2026-10-18 ～ 2050-10-18）。
        try:
            Q.push_after_future_dates(conn)
        except Exception as e:
            GS.log("! [After/Future] 日期覆盖失败：%s %s"
                   % (type(e).__name__, e))
        # 2026-10-20：visible_quests 的内部自愈可能调用 complete() →
        # _push_resync()，若此时再推 512 会与本次应答的 DataSegment 分片交织。
        # 用标记让 _push_resync 在本次构建期间直接跳过。
        _vis = None
        conn.state["_quest_sync_building"] = True
        try:
            _vis = Q.visible_quests(conn)
            data = _json({"quests": _vis})
        finally:
            conn.state.pop("_quest_sync_building", None)
        _data_segment(conn, R.C_QUEST, 512, data)
        # 可接主线/支线所在城市一并加入 CityList（任务面板 + 世界地图城市按钮，
        # 见 send_exploration_sync 的 2026-10-20 注释）。
        send_exploration_sync(conn, quests=_vis)

    elif cmd == 257:                    # Start（任务面板接任务）
        qid = arg[0] if arg else 0
        if qid:
            Q.start(conn, qid)
            GS.log(f"> 任务 {qid} 已接取（回 Start 513）")

    elif cmd == 258:                    # Complete（公会任务列表的「報告」按钮）
        qid = arg[0] if arg else 0
        if qid == 102:
            # 主线 102 走剧情状态机收尾（走到第 6 步才真的完成）。
            Q.on_guild_report(conn)
            return
        if qid:
            # 报告按钮只在"全部步骤完成"时出现（客户端 AllStepsCompleted =
            # Pending + 无 pending 步 + completed>=stepCount）；服务器同样校验，
            # 防止误报把没做完的任务直接完掉。
            import design as D
            sc = int((D.quest(qid) or {}).get("_stepCount") or 1)
            if (Q.status(conn, qid) == 3 and Q.pending_of(conn, qid) == 0
                    and Q.completed_of(conn, qid) >= sc):
                Q.complete(conn, qid)
                GS.log(f"> 任务 {qid} 报告完成（回 Complete 514）")
            else:
                GS.log(f"> 任务 {qid} 的报告被拒（步骤未完成）")

    elif cmd == 259:                    # Abort
        qid = arg[0] if arg else 0
        if qid:
            conn.state.setdefault("quests", {}).pop(str(qid), None)
            conn.push(R.C_QUEST, uint32=[[516], [qid]], strings=[[]])
            # 2026-10-20：放弃后同样全量重同步（任务表 + 探索城市表）。
            try:
                Q._push_resync(conn)
            except Exception as e:
                GS.log("! [任务] 放弃 %s 后重同步失败：%s %s"
                       % (qid, type(e).__name__, e))


# ---- 解雇（S_ROLE 265）用：design role._disband / _consumeContext 导出表 ----
_ROLE_DISBAND = None
# 不可解雇的固定角色（原版 roleType=LeadingRole/SupportingRole 的等价保护：
# 主角ナハト 201 / 女主 1001 / 剧情固定同伴クロエ 302——解掉会打断主线）。
_DISBAND_PROTECTED = frozenset((201, 1001, 302))

# 角色栏位（2026-10-23 用户要求 1000）：客户端 MaxNumber = 基础 + 扩充，
# MaxCapacity = 扩充 + 200。200 + 800 = 1000，扩建按钮视为已满。
_ROLE_BASE_MAX = 200
_ROLE_EXTRA_MAX = 800
ROLE_MAX_NUMBER = _ROLE_BASE_MAX + _ROLE_EXTRA_MAX


def role_shop_page_roles(page="general"):
    """指名召集某页签的角色 id（去重、按 sort/id 排序）。

    页签拆分与客户端 PlayerRoleShop.addRoleShopData（反编译 343641）一致：
      bit4 (notify&4) → 一般推薦（PAGE_NORMAL=0）
      bit8 (notify&8) → 衣装強化推薦（PAGE_AVATAR_ADVANCING=1）
      两者都没有       → 指定推薦（PAGE_SPECIAL=2）
    注意同时带 4|8 的行会同时出现在前两页。
    """
    rows = _roleshop_data().get("rows") or []
    key = str(page or "general").lower()
    if key in ("general", "normal", "0"):
        def _hit(nt):
            return bool(nt & 4)
    elif key in ("avatar", "advancing", "1"):
        def _hit(nt):
            return bool(nt & 8)
    elif key in ("special", "2"):
        def _hit(nt):
            return not (nt & 12)
    else:
        return []
    out = []
    seen = set()
    for r in rows:
        try:
            nt = int(r.get("notify") or 0)
            rid = int(r.get("role") or 0)
        except (TypeError, ValueError):
            continue
        if rid and rid not in seen and _hit(nt):
            seen.add(rid)
            out.append(rid)
    return out


def _role_disband():
    global _ROLE_DISBAND
    if _ROLE_DISBAND is None:
        import json as _j
        import os as _o
        p = _o.path.join(_o.path.dirname(_o.path.abspath(__file__)),
                         "role_disband.json")
        try:
            with open(p, encoding="utf-8") as f:
                _ROLE_DISBAND = _j.load(f)
        except Exception:
            _ROLE_DISBAND = {}
    return _ROLE_DISBAND


def _utf8_chunks(text, limit=60000):
    """按 UTF-8 字节数切字符串，不切断多字节字符（角色同步分包用）。

    Titan 的帧体长度是 16 位：单包 payload 超过 65535 会抛
    ValueError（2026-10-23 379 只角色时实测 120198 字节）。客户端
    `DataSegment` 本来就按"先发片数头、再发 N 个 data 片"重组，
    所以这里按 <=60000 字节切片即可。
    """
    chunks = []
    cur = []
    size = 0
    for ch in text:
        n = len(ch.encode("utf-8"))
        if size + n > limit and cur:
            chunks.append("".join(cur))
            cur = []
            size = 0
        cur.append(ch)
        size += n
    if cur:
        chunks.append("".join(cur))
    return chunks or [""]


def h_role(conn, u32, u64, s32, strs):
    """PlayerRoleServerCmd(uint cmd, List<uint> p2, List<string> p3)"""
    if u32[0][0] == 257:                # SyncData
        payload = _json({
            # 拥有的角色（初始只有ナハト 201；quest101 奖励把クロエ 302 加进来）
            "roles_data": PD.roles_payload(conn),
            # craft_data：手搓组 + 当前拥有角色的 craftGroup（详见 player_data.py）。
            "craft_data": PD.craft_data(conn),
            # 角色栏位：2026-10-23 用户要求扩充到 1000。
            # 客户端 PlayerRole.MaxNumber = additional_number + max_number
            # （反编译 339523）；MaxCapacity = additional_number + 200。
            # 基础 200 + 扩充 800 → 两处都到 1000（角色列表显示 Count/1000，
            # IsRoleOverflow 也以 1000 为界，扩建按钮显示已达上限）。
            "max_number": _ROLE_BASE_MAX,
            "additional_number": _ROLE_EXTRA_MAX,
            # deployment 是**编成槽位表**（[x,y] 整数对 ×4 先发，item=y*7+x），
            # 不是 role id！EditDeployment.GetRoleDeploymentIndex 会按 [i*2]
            # 直读下标 —— 发角色 id（长度 4）会让面板 OnEnable 直接越界异常。
            "deployment": PD.deploy_slots(conn),
        })
        # 379 只角色的 payload 约 120KB，必须分片（单帧 >65535 会被拒绝）。
        # 客户端 DataSegment 协议：第一包 = 片数（JSON int），随后每包一片，
        # 收满后 string.Concat 再反序列化。
        chunks = _utf8_chunks(payload)
        team_json = PD.team_order_json(conn)
        conn.push(R.C_ROLE, uint32=[[513], []],
                  strings=[[str(len(chunks))]])
        # 最后一片必须带两个字符串：分片内容 + 队伍顺序。
        #
        # ⚠️ 第二个字符串**不能是空串**！客户端 HandleServerSyncData 里
        #     string text = strargs[1];
        #     if (text != string.Empty) { _team.SyncTeamOrder(text); }
        # 空串直接跳过，Team._teamOrder 就一直是全 null —— 结果就是我方队伍为空，
        # 战斗里一个自己人都没有（详见 player_data.py 的注释）。
        for _i, _chunk in enumerate(chunks):
            _last = _i == len(chunks) - 1
            conn.push(R.C_ROLE, uint32=[[513], []],
                      strings=[[_chunk, team_json if _last else ""]])

    elif u32[0][0] == 258:              # EditTeam（队伍保存）
        # 客户端 Team.SetTeamOrder 发 `[[uid...4],[uid...4]]`（strargs[0]），
        # 然后等一条 **514 EditTeam** 推送才复位 RoleRpcClickFlag.EditTeam ——
        # 不回包就是"保存队伍一直转圈"，且守卫不放开、第二次点也发不出去。
        # PlayerRole.HandleServerEditTeam(strargs) 只读 strargs[0]：非空则
        # _team.SyncTeamOrder(json) 应用顺序 + 派发事件 4（UI 收尾）。
        raw = strs[0][0] if strs and strs[0] else ""
        ok = PD.save_team_order(conn, raw) if raw else False
        conn.push(R.C_ROLE, uint32=[[514], []],
                  strings=[[PD.team_order_json(conn)]])
        if ok:
            import quests as Q
            Q.persist(conn)

    elif u32[0][0] == 261:              # TrainRole（熟練度訓練：教官選択→Confirm）
        # 客户端 PlayerRole.TrainRole 发 strings=[基础uid, 被消耗uid...]；
        # 面板在等 RoleRpcClientCmd.TrainRole=517（u32[1][0]==1=成功）关转圈，
        # 完成后重新读 role 数据 —— 所以先推 role sync 再回 517。
        uids = [s for s in (strs[0] if strs and strs[0] else []) if s]
        import rewards as RW
        ok, info = RW.train_role(conn, uids[0] if uids else "", uids[1:])
        conn.push(R.C_ROLE, uint32=[[517], [1 if ok else 0]], strings=[[]])
        push_role_sync(conn)
        # 角色等级也重推一次（训练后 lv 变了；面板按 uid 查 level 显示）
        h_level(conn, [[256]], [], [], [])
        if ok:
            import quests as Q
            Q.persist(conn)
        import game_server as GS
        GS.log("> [训练] %s：%s" % ("成功" if ok else "失败", info))
        if ok:
            # 熟練度訓練回数成就（9505「5回達成」等）实时联动（train_count 已 +1）
            try:
                import achv as _A
                _A.sync_progress(conn)
            except Exception:
                pass

    elif u32[0][0] == 262:              # AdvanceRole（覚醒/昇格：panel_advancing）
        # 2026-10-12 用户实机：点了覚醒一直 loading——我们没处理 262。
        # 客户端 PlayerRole.AdvanceRole 发 u32=[consumeChanceItem, type] +
        # strings=[base uid, 素材uid...]（type 1=Normal 2=Special 3=Avatar）；
        # 等 RoleRpcClientCmd.AdvanceRole=518（intargs[0]==1 成功，面板播 FX）。
        # 语义/费用/成功率见 rewards.advance_role（design role_advance.json）。
        arg = u32[1] if len(u32) > 1 else []
        atype = int(arg[1]) if len(arg) > 1 else 1
        uids = [s for s in (strs[0] if strs and strs[0] else []) if s]
        import rewards as RW
        ok, info = RW.advance_role(conn, uids[0] if uids else "", uids[1:],
                                   atype)
        conn.push(R.C_ROLE, uint32=[[518], [1 if ok else 0]], strings=[[]])
        push_role_sync(conn)
        # 变身换 uid 后等级实体要跟上（新形态从 LvMin 起；缺实体会 LevelException）
        h_level(conn, [[256]], [], [], [])
        import quests as Q
        Q.persist(conn)
        import game_server as GS
        GS.log("> [覚醒] %s：%s" % ("成功" if ok else "失败", info))
        if ok:
            try:
                import achv as _A
                _A.sync_progress(conn)
            except Exception:
                pass

    elif u32[0][0] == 270:              # ChangeRoleAvatar（着替：换装）
        # 2026-10-12 深夜（用户："用普通リィシャ觉醒以后着替功能里还是不能
        # 换装"）——两个缺口：①role 载荷从没发过 avatar 字典（按钮门槛，
        # 见 player_data.role_def）；②270 没人处理（点了会卡 PanelLoadingMinor
        # "AvatarChanging"）。
        # 客户端 PlayerRole.ChangeRoleAvatar 发 u32=[avatarID] + strs=[uid]，
        # 等 RoleRpcClientCmd.AvatarChanging=528（HandleAvatarChanging 只读
        # strargs[0]=uid）→ 面板立即 GetRole(uid) 重读形态。
        # ⚠️ 顺序：必须**先推角色同步再回 528**——528 一到面板就查 RolePool。
        # 语义：同一个人换件衣服 = id 换成 AvatarLookUp[group][档位][avatarID]
        # 的目标形态，uid/等级/导力器全保留（_transform_role keep_level=True）。
        # 校验与客户端按钮一致：目标 avatarId 必须在该角色的 avatar 字典里
        # （avatar_ids_of_group = 已拥有装扮 ∪ 装扮收藏账）。
        av_id = int((u32[1] or [0])[0]) if len(u32) > 1 and u32[1] else 0
        uid = (strs[0] or [""])[0] if strs and strs[0] else ""
        import rewards as RW
        rid = _rid_by_uid(conn, uid) if uid else 0
        target = RW.avatar_switch_target(conn, rid, av_id) if rid else 0
        ok = False
        if rid and target and target != rid and RW.avatar_owned(conn, rid, av_id):
            RW._transform_role(conn, rid, int(target), keep_level=True)
            ok = True
        push_role_sync(conn)
        h_level(conn, [[256]], [], [], [])
        conn.push(R.C_ROLE, uint32=[[528], []], strings=[[uid]])
        if ok:
            import quests as Q
            Q.persist(conn)
        import game_server as GS
        GS.log("> [着替] %s：uid=%s avatar=%s -> role %s"
               % ("成功" if ok else "失败/无效", uid, av_id, target))

    elif u32[0][0] == 266:              # Deploy（编成槽位保存）
        # EditDeployment 保存时连发 258 + 266 两条，等 514 + **522** 两个回包
        # 都到了才关转圈（CheckRpcReceived 要两个 flag 都复位）。
        # 客户端 Deploy 发的就是槽位对 [x,y,...]（item=y*7+x），522 的 intargs
        # 被 HandleServerTeamDeployment 直接赋给 PlayerRole.Deployment + 事件14。
        slots = u32[1] if len(u32) > 1 else []
        ok = PD.save_deployment(conn, slots)
        conn.push(R.C_ROLE, uint32=[[522], PD.deploy_slots(conn)], strings=[[]])
        if ok:
            import quests as Q
            Q.persist(conn)
            # 新人訓練 9501「01 3人でチームを組む」：编成保存后按人数补授
            # （2026-10-11 实机：用户编成 3 人队后新人訓練面板仍是 0%/受取灰）
            try:
                import achv as A
                A.sync_tutorial(conn)
            except Exception:
                pass

    elif u32[0][0] == 260:              # SetLocked（编成页锁定开关；面板每 5s 自查会发）
        # 客户端 PlayerRole.SetLocked 发 strs[0] = {pid: bool} 的 JSON（pid 经
        # GetRolePid(uid) 转换）；HandleServerSetLocked 读回同构 JSON + 置
        # RolePool[pid].locked + 派发事件 11。落 conn.state["role_locked"]
        # （**按实例 uid 存**——pid 里的複製体编号跨登录不稳定）：
        #   · role_def 回写 "locked"（重登/面板重开保持锁定图标）
        #   · 解雇（265）校验镜像客户端 DisbandRule 的 IsLocked
        raw = strs[0][0] if strs and strs[0] else "{}"
        try:
            d = json.loads(raw) or {}
        except Exception:
            d = {}
        pid2uid = {str(p): u for p, u, _r in PD.role_instances(conn)}
        locked = set(conn.state.get("role_locked") or [])
        echo = {}
        for k, v in d.items():
            u = pid2uid.get(str(k))
            if not u:
                continue
            if v:
                locked.add(u)
            else:
                locked.discard(u)
            echo[str(k)] = bool(v)
        conn.state["role_locked"] = sorted(locked)
        conn.push(R.C_ROLE, uint32=[[516]],
                  strings=[[_json(echo)]])
        import game_server as _GS260
        _GS260.log("> [锁定] 编成锁定变更：%s（现 %d 个）"
                   % (echo, len(locked)))

    elif u32[0][0] == 265:              # Disband（队员解雇：编成菜单解雇页）
        # 客户端 PlayerRole.Disband 发 strs[0] = uid 列表（最多 10 人），等
        # RoleRpcClientCmd.Disband=521（intargs=[人数, 退款ミラ]）复位
        # RoleRpcClickFlag.Disband + 关 PanelLoadingMinor("EditDisband")。
        # **失败也必须回 [0,0]**——不回 = 转圈 + 之后再也点不动（必须重登）。
        # 校验（镜像客户端 DisbandRule）：锁定（260）、在队本体（deploy/team_sub）、
        # 固定角色（_DISBAND_PROTECTED）、_consumeContext 缺 ConsumeOnDisband 位；
        # 退款 = design role._disband × 每人（role_disband.json）。
        # 解雇后：清附随数据（orbments/role_lv/role_attr_bonus）+ 把装备中石英的
        # 背包展示镜像还回去（装备时 push_bag_mirror(add=False) 撤过）。
        uids = [s for s in (strs[0] if strs and strs[0] else []) if s][:10]
        done_n = 0
        mira_sum = 0
        if uids:
            idx = PD.uid_index(conn)
            locked = set(conn.state.get("role_locked") or [])
            team_rids = set(PD.deploy_ids(conn)) | set(conn.state.get("team_sub") or [])
            tab = _role_disband()
            for u in uids:
                ent = idx.get(u)
                if not ent:
                    continue
                rid, is_dupe = ent
                if u in locked:
                    continue
                if not is_dupe and (rid in _DISBAND_PROTECTED or rid in team_rids):
                    continue
                info = tab.get(str(rid)) or {}
                if not (int(info.get("c") or 1) & 1):
                    continue
                if not PD.consume_role_instance(conn, rid, u):
                    continue
                done_n += 1
                mira_sum += int(info.get("d") or 0)
                m = (conn.state.get("orbments") or {}).pop(u, None)
                if m:
                    sids = [int(m.get("master_sid") or 0)]
                    sids += [int(x or 0)
                             for x in (m.get("slots") or {}).values()]
                    for sid in sids:
                        if sid:
                            try:
                                import items as _ITD
                                _ITD.push_bag_mirror(conn, sid, add=True)
                            except Exception:
                                pass
                (conn.state.get("role_lv") or {}).pop(u, None)
                (conn.state.get("role_attr_bonus") or {}).pop(u, None)
                if u in locked:
                    locked.discard(u)
            conn.state["role_locked"] = sorted(locked)
        if mira_sum:
            import currency as _C265
            _C265.grant(conn, 16, mira_sum)      # CurrencyType.Mira = 16
        conn.push(R.C_ROLE, uint32=[[521], [done_n, mira_sum]], strings=[[]])
        push_role_sync(conn)
        h_level(conn, [[256]], [], [], [])
        import quests as Q
        Q.persist(conn)
        try:
            import achv as _A265
            _A265.sync_progress(conn)
        except Exception:
            pass
        import game_server as _GS265
        _GS265.log("> [解雇] %d 人（退款 %d ミラ）请求=%s"
                   % (done_n, mira_sum, uids))


def push_role_sync(conn):
    """把当前角色/队伍状态重新推一次（入队/编队变化后调）。"""
    h_role(conn, [[257]], [], [], [])


def push_role_update(conn, rids):
    """推 SyncRole(561)：只带变化角色的 RoleSyncData（roles_data 只含这些人）。

    ⚠️ 为什么不是 push_role_sync(513)（2026-10-12 修"点解除没有正常脱下"）：
    513=SyncData → 客户端 HandleServerSyncData **只派发 PlayerRole 事件 1**；
    而**导力器面板等 UI 的实时刷新挂在事件 2**：
        UIRoleTeamMenu.OnRoleUpdated（监听 PlayerRole 事件 2）
        → 团队栏事件 6 → SubPanelOrbmentQuartzs.OnRoleUpdatedEvent
        → UpdateRole() → Role setter → _dashboard.Orbment 重读本地 Orbment
        → 槽位显示/装備なし才更新。
    561=SyncRole → HandleServerSyncRole 合并角色数据并**派发事件 2**
    （intargs[0]=RoleCreateType.Normal(1)，strargs[0]=RoleSyncData JSON）——
    这才是原版"插拔石英后面板立即刷新"的那条推送。之前 272/273 后推的是
    513 → 面板不刷新 → 槽位一直显示打开面板时的旧状态（插上看不出、
    解除后"没脱下"）。561 的 payload 与 513 同构（RoleSyncData），
    可只带 roles_data。
    """
    import json as _j
    import player_data as PD
    roles = {}
    for rid in rids:
        try:
            rid = int(rid)
        except (TypeError, ValueError):
            continue
        try:
            _u = PD.base_uid_of(conn, rid)
        except Exception:
            _u = None
        d = PD.role_def(rid, conn, _u)
        if d:
            roles[str(rid)] = d
    if not roles:
        return
    data = _j.dumps({"roles_data": roles}, ensure_ascii=False,
                    separators=(",", ":"))
    conn.push(R.C_ROLE, uint32=[[561], [1]], strings=[[data]])


def push_role_got(conn, rids):
    """「角色获得」通知：561 SyncRole + intargs[0]=RoleCreateType.ItemDrop(3)。

    客户端 PlayerRole.HandleServerSyncRole 把 intargs[0] 当 CreateType 派发
    事件 2；GlobalCarouselHandler.OnRoleUpdateEvent 看到 CreateType != Normal
    就排队 PanelRewardNotifier(type 6, roleData)（CheckNotInBattle → 战斗
    结束后才弹）。这是原版 itemdrop 掉角色时玩家能「看见」的唯一途径——
    战斗结算 Reward JSON 只有 items/sepiths/exps/death，没有 roles 字段。
    """
    import json as _j
    import player_data as PD
    roles = {}
    for rid in rids:
        try:
            rid = int(rid)
        except (TypeError, ValueError):
            continue
        try:
            _u = PD.base_uid_of(conn, rid)
        except Exception:
            _u = None
        d = PD.role_def(rid, conn, _u)
        if d:
            roles[str(rid)] = d
    if not roles:
        return
    data = _j.dumps({"roles_data": roles}, ensure_ascii=False,
                    separators=(",", ":"))
    conn.push(R.C_ROLE, uint32=[[561], [3]], strings=[[data]])


def h_status(conn, u32, u64, s32, strs):
    """PlayerStatusServerCmd(uint cmd) —— 只推一个 uint32 桶"""
    if u32[0][0] == 256:                # Sync
        _data_segment(conn, R.C_STATUS, 512, '{"pools":{}}')


_QUEST_CITY = None


def _quest_city_map():
    """quest id → [城市 id]（design 的 district_event 表，按 _quest_id 聚合）。"""
    global _QUEST_CITY
    if _QUEST_CITY is None:
        mp = {}
        try:
            import design as D
            for t in D.table("district_event").values():
                qid = int(t.get("_quest_id") or 0)
                cid = int(t.get("_city_id") or 0)
                if qid and cid:
                    mp.setdefault(str(qid), set()).add(cid)
        except Exception:
            mp = {}
        _QUEST_CITY = {k: sorted(v) for k, v in mp.items()}
    return _QUEST_CITY


def send_exploration_sync(conn, quests=None):
    """组装并下发探索 Sync 应答（cmd 3）——客户端 HandleServerSync：
    _cityList/_mapList 全量替换 + Event.Dispatch(1)（任务面板 GetQuestStartable
    重算 + 世界地图按钮刷新）。

    ⚠️ 2026-10-13 修（用户报"任务栏没有任务/完成 201 后挡路委托消失"的根因）：
    探索クエスト面板只遍历 CityList 里的城市。旧实现只回 {"101"}∪{last_city}——
    离开某城后（如王都 201 → 回克洛斯贝尔）该城任务（女王链 202/251-255 全挂
    201）就从面板消失。改成"去过的城市永久累积"（visited_cities，SwitchCity/
    UpdateLocation 累积）+ 任务进度推断。抽成独立函数供 quests.complete 复用
    （完成 201 时主动推 = 客户端即时刷新，不必重登）。
    """
    # uint32[1] 必须 >=3 个元素：[lastMapId, lastCityId, isReconnected]
    # 101 = 克洛斯贝尔（ExplorationDefine.CROSSBELL_START_CITY），
    # 它的街区图 dmap_101_00 在 data_exploration_data_2.unity3d 里有。
    # last_city/last_map 由客户端的 SwitchCity(48)/UpdateLocation(96) 记录，
    # 存档里有 → 读档直接回到上次所在的城市（如 ボース 301）。
    city = int(conn.state.get("last_city") or 101)
    mp = int(conn.state.get("last_map") or 101)
    # visited 初始值按任务进度推断：101 起点；主线 105 在ボース(301)完成 →
    # 去过（map 100 利贝尔）；女王链 201 进行中/已完成 → 201 王都 + 5001 街道
    # （201 剧情 step 4+ 在グランセル；done(201) 后玩家也去过王都交任务）。
    visited = conn.state.setdefault("visited_cities", None)
    if not visited:
        visited = [101]
        conn.state["visited_cities"] = visited
    _qs = conn.state.get("quests") or {}
    q105 = _qs.get("105") or {}
    if int(q105.get("status") or 0) == 4 and 301 not in visited:
        visited.append(301)
    q201 = _qs.get("201") or {}
    if int(q201.get("status") or 0) in (3, 4):    # Pending / Completed
        for _c in (201, 5001):
            if _c not in visited:
                visited.append(_c)
    for _c in (city, 101):
        if _c not in visited:
            visited.append(_c)
    # ★ 2026-10-20（用户实报"任务面板只剩每日任务"）：
    #   客户端任务面板只遍历 CityList 里的城市。可接主线 607（ルーアン）所在
    #   city 701 没去过 → 不在 CityList → 面板不显示 607，世界地图上ルーアン
    #   的城市按钮也不出现（玩家没路可走）。原版语义：主线解锁时目的地城市
    #   一并开放。这里把"当前可接主/支线所在城市"加进 CityList。
    #   quests 由调用方（登录 256 / _push_resync）传入的 visible_quests 结果；
    #   只在 status==2（Startable）时解锁，避免把未来章节的城市提前点亮。
    qc = _quest_city_map()
    for _qk, _qv in (quests or {}).items():
        try:
            if int((_qv or {}).get("status") or 0) != 2:
                continue
        except Exception:
            continue
        for _cid in (qc.get(str(_qk)) or []):
            if int(_cid) not in visited:
                visited.append(int(_cid))
    city_list = {str(_c): True for _c in visited}
    # ★ 2026-10-21 wa134（用户裁定 B）：星見の塔彩蛋入口。site17 已按
    #   explore_unlock 解禁（quest506 + Lv46），但世界地图节点 5012 不在
    #   visited_cities 里 → 客户端 SubSceneWorld.InitWorldMapCity 只显示
    #   CityList 内的城市，节点永远不出现。站点解锁时把 5012 补进本次
    #   city_list（不写 visited，节点是否“去过”不影响任务逻辑）。
    try:
        import explore_unlock as _EU
        if _EU.site_unlocked(conn, "17"):
            city_list["5012"] = True
    except Exception:
        pass
    # 世界地图按钮（MapList）：同款累积。利贝尔(100)在 105/ボース 时期就已
    # 去过；运行时随 SwitchCity/UpdateLocation 累积。
    vmaps = conn.state.setdefault("visited_maps", None)
    if not vmaps:
        vmaps = [101]
        conn.state["visited_maps"] = vmaps
    for _c in visited:
        try:
            _m = int(_city_map(_c))
        except Exception:
            continue
        if _m not in vmaps:
            vmaps.append(_m)
    if mp not in vmaps:
        vmaps.append(mp)
    map_list = {str(_m): True for _m in vmaps}
    conn.push(R.C_EXPLORATION, uint32=[[3], [mp, city, 0]],
              strings=[[_json({"city_list": city_list,
                               "map_list": map_list})]])


def _achv_move_continent(conn):
    """9520「20 大陸移動 リーベル」计数（进入 map 100 = リベル；③⁷⁷d）。

    h_exploration 的 48/96/112 多处调用；失败不抛。
    """
    try:
        import achv as _A
        got = _A.on_move_continent(conn)
        if got:
            import game_server as _GS
            _GS.log("> [成就] 進入リベル（大陸移動）-> %s" % got)
    except Exception:
        pass


def h_exploration(conn, u32, u64, s32, strs):
    """PlayerExplorationServerCmd(uint cmd, List<uint> p2, List<string> p3)

    客户端命令字（ExplorationRpcServerCmd）：
        16 Sync / 32 DistrictEventCheck / 48 SwitchCity /
        64 SwitchDungeon / 80 SwitchBattle / 96 UpdateLocation /
        112 SwitchMap / 128 WorldEventCheck / 144 Reconnected
    回包命令字（ExplorationRpcClientCmd）：
         3 Sync /  4 DistrictEventCheck / 5 SwitchCity / 6 SwitchMap /
         7 WorldEventCheck / 65535 Error
    """
    cmd = u32[0][0]
    arg = u32[1] if len(u32) > 1 else []

    # ⚠️ 每个回包都必须凑齐**三个桶**：客户端 PlayerExplorationClientCmdRT.build 是
    #     uint   p1 = RpcUtil.pop_uint32(r, 0);
    #     List<uint>   p2 = RpcUtil.pop_uint32_array(r, 1);
    #     List<string> p3 = RpcUtil.pop_string_array(r, 0);   ← 字符串桶是第 0 个
    # 少任何一个都会 List.get_Item 越界 -> ArgumentOutOfRangeException，
    # 而且异常是在 StackCore.poll 里被记一笔就吞掉，同步/场景切换就静默卡住。
    # 字符串用不到时也要发一个空桶 strings=[[]]。

    if cmd == 16:                       # Sync
        send_exploration_sync(conn)
        # 注意：quest 101 保持"未接（Startable）"状态 —— SceneExploration.OnPanelLoaded
        # 在 GetStatus(101)==Startable/Unstartable 时会播开场 AVG(10001)（序章）。
        # 客户端随后自己发 trigger 110126（接取 101）；到公会找ミシェル（街区事件
        # 5001，或客户端发 110128）完成 → 奖励触发器 1000101 发クロエ(302)。

    elif cmd == 32:                     # DistrictEventCheck
        # HandleDistrictEventCheck 只读 intargs[0]：1 → 派发事件 9（有事件），
        # 其他 → 派发事件 16（无事件）。光点点击（PanelShowNpcInfo.BtnOnclick）
        # 发的就是这个 [32, [eventId]]。剧情分派全在 quests.on_district_event：
        #   5001 ミシェル（公会，quest101 完成 → クロエ入队）
        #   5003 ミシェル（quest102 接取）
        #   5004/5005 駅前通り（quest102 进行中 → **出击准备面板** trigger 1001）
        #   5002 ミシェル（quest102 报告 → 完成）
        ev = arg[0] if arg else 0
        import quests as Q
        if ev in (5001, 5002, 5003, 5004, 5005) or (45001 <= ev <= 45021):
            conn.push(R.C_EXPLORATION, uint32=[[4], [1]], strings=[[]])
            Q.on_district_event(conn, ev)
        else:
            # 32 [ev] 的分派（都来自客户端，客户端发起前已自查过条件）：
            #   1) ev 是任务接取条件触发器（qualify）——"接受"按钮发的（160→116001）；
            #   2) ev 是街区光点（district_event）——任务步骤机（quests.on_district_marker：
            #      CompleteStep → 场景 AVG → AVG 播完的推进触发器自动接上）；
            #   3) 其它已知触发器——执行 + 推 [1,tid] 让客户端演出（如 116002）。
            import conditions as C
            import design as D
            import shops as SH
            qid = Q.quest_by_qualify_trigger(ev)
            shop_trig = SH.event_shop_trigger(ev) if ev else 0
            # ★ 2026-10-19（用户实报"已接的几个任务卡在当前步、不播剧情"）：
            #   district_event 的 NPC id 可能**同时**是另一个任务（多为训练/活动
            #   任务）的接取触发器。例如 30062 既是 quest 5007 第 1 步的 NPC，
            #   又是 quest 41013 的 _triggerOnQualify。can_start() 只看条件、
            #   **不看任务状态**，41013 已完成时仍返回 True → 走 start 分支，
            #   start() 因已完成直接返回 False，on_district_marker 永远不执行
            #   → 点击被吞：AVG 不播、步骤不推进（5007-5012 全中招）。
            #   只有"未接/未完成"的任务才允许走接取分支；已接/已完成一律
            #   落到步骤机 on_district_marker。
            if (qid and not Q.started(conn, qid) and not Q.done(conn, qid)
                    and C.can_start(conn, qid)):
                conn.push(R.C_EXPLORATION, uint32=[[4], [1]], strings=[[]])
                Q.start(conn, qid)
            elif Q.on_district_marker(conn, ev):
                # 任务步骤机优先：调查任务（如 156 未認可店舗）点名拜访这家店时，
                # 这一击算任务进度（shops 里 ste/stc 都是 0 的店不会走到这里）。
                conn.push(R.C_EXPLORATION, uint32=[[4], [1]], strings=[[]])
            elif shop_trig:
                # 地图商店 NPC（ゲンテン/タリーズ/ナインヴァリ…）：推 OpenShop
                # 触发器 → 客户端 CBTriggerEvent 打开 panel_shop(shopId)。
                # 对应表（event→store→trigger）见 shops.py（用户报"商店打不开"）。
                conn.push(R.C_EXPLORATION, uint32=[[4], [1]], strings=[[]])
                D.fire_trigger(conn, shop_trig)
                import game_server as _GS
                _GS.log("> [商店] 地图事件 %s -> 开店铺触发器 %s（store %s）"
                        % (ev, shop_trig, SH.shop_for_event(ev)))
            elif ev and D.trigger(ev):
                conn.push(R.C_EXPLORATION, uint32=[[4], [1]], strings=[[]])
                D.fire_trigger(conn, ev)
            else:
                conn.push(R.C_EXPLORATION, uint32=[[4], [0]], strings=[[]])

    elif cmd == 128:                    # WorldEventCheck
        # HandleWorldEventCheck 同构：1 → 事件 17，否则事件 18。
        # ⚠️⚠️ 2026-10-13 晚九修（用户："到了警察学校还是没反应"）：故事点的
        # 点击走的是**这条 128**（不是 32！实机 17:23:43「128 [20527]」=
        # 20513 交付点/ホアン 的点击）。此前只回"无事件"空应答 → 世界表交互点
        # 永远无反应。现在与服务端步骤机接上（on_district_marker 内含
        # world_event 回退——见 quests 对应注释）。
        ev = arg[0] if arg else 0
        import quests as Q2
        if ev and Q2.on_district_marker(conn, ev):
            conn.push(R.C_EXPLORATION, uint32=[[7], [1]], strings=[[]])
            # ★ 2026-10-19（用户实报 451 步2「点好几下没反应，然后就跳过了」）：
            #   客户端点世界故事点（ActionTime=1 ARRIVE_CITY）时先发 128、随后
            #   本地 Dispatch(112) 刷新世界地图——那次刷新发生在服务器推进
            #   步骤**之前**，任务光点仍按旧状态显示；530/528 到达后客户端
            #   也不会再刷新 → 光点原地残留，重复点击被窗口校验拒绝（表现为
            #   "没反应"），任务面板却已经跳到下一步（"跳过了"）。
            #   这里在步骤机处理完后主动补一发 Sync：客户端 HandleServerSync
            #   → Event(1) → SubSceneWorld.InitWorldMapCity 重算光点，玩家
            #   立刻看到旧的剧情点消失（quest 451 步2→3 即此情形）。
            send_exploration_sync(conn)
        else:
            conn.push(R.C_EXPLORATION, uint32=[[7], [0]], strings=[[]])

    elif cmd == 48:                     # SwitchCity
        # HandleSwitchCity：LastCityID = intargs[0]; LastMapID = intargs[1]
        # map 由城市反查（district_event 的 _map_id；ボース 301 → 100）。
        # 记进 state（SAVE_KEYS 含 last_city/last_map）：剧情战斗后的"回城"
        # （battle._send_back_to_city）和下次登录 Sync 都靠它。
        city = arg[0] if arg else 101
        mp = _city_map(city)
        conn.state["last_city"] = int(city)
        conn.state["last_map"] = int(mp)
        # 去过的城市/世界累积（Sync 全量下发，见 send_exploration_sync 注释）。
        # 新城市 = 立即落盘（不然只活在内存里，重启就丢——2026-10-13 实亏）。
        _new = False
        _vc = conn.state.setdefault("visited_cities", [101])
        if int(city) not in _vc:
            _vc.append(int(city))
            _new = True
        _vm = conn.state.setdefault("visited_maps", [101])
        if int(mp) not in _vm:
            _vm.append(int(mp))
            _new = True
        if _new:
            try:
                import quests as _Qp
                _Qp.persist(conn)
            except Exception:
                pass
        if int(mp) == 100:              # リベル（③⁷⁷d：9520 大陸移動）
            _achv_move_continent(conn)
        conn.push(R.C_EXPLORATION, uint32=[[5], [city, mp]], strings=[[]])

    elif cmd == 96:                     # UpdateLocation（客户端自己换图后上报）
        # PlayerExploration.UpdateLocation(cityid, mapid) 发 [mapid, cityid]，
        # 服务器只记不答（客户端不等回包）。
        if len(arg) >= 2:
            conn.state["last_map"] = int(arg[0])
            conn.state["last_city"] = int(arg[1])
            _new = False
            _vc = conn.state.setdefault("visited_cities", [101])
            if int(arg[1]) not in _vc:
                _vc.append(int(arg[1]))
                _new = True
            _vm = conn.state.setdefault("visited_maps", [101])
            if int(arg[0]) not in _vm:
                _vm.append(int(arg[0]))
                _new = True
            if _new:
                try:
                    import quests as _Qp
                    _Qp.persist(conn)
                except Exception:
                    pass
            if int(arg[0]) == 100:      # リベル（③⁷⁷d：9520 大陸移動）
                _achv_move_continent(conn)

    elif cmd == 112:                    # SwitchMap
        # HandleSwitchMap：LastMapID = intargs[0]，再按地图 id 决定所属城市
        mp = arg[0] if arg else 101
        _vm = conn.state.setdefault("visited_maps", [101])
        if int(mp) not in _vm:
            _vm.append(int(mp))
        if int(mp) == 100:              # リベル（③⁷⁷d：9520 大陸移動）
            _achv_move_continent(conn)
        conn.push(R.C_EXPLORATION, uint32=[[6], [mp]], strings=[[]])


def _city_map(city):
    """城市 → 所属地图 id（99=公国 / 100=利贝尔 / 101=克洛斯贝尔）。

    取法：district_event 表里该城市任一行（_city_id）的 _map_id。
    例：301（ボース）→ 100；查不到就 101（克洛斯贝尔）兜底，
    其余非 101 的城市给 100。"""
    import design as D
    for t in D.table("district_event").values():
        if int(t.get("_city_id") or 0) == int(city):
            return int(t.get("_map_id") or 101)
    return 101 if int(city) == 101 else 100


def h_expedition(conn, u32, u64, s32, strs):
    """PlayerExpeditionServerCmd(uint cmd, List<uint> p2, List<string> p3)"""
    if u32[0][0] == 272:                # sync
        conn.push(R.C_EXPEDITION, uint32=[[528], []], strings=[["[]"]])


def h_gacha(conn, u32, u64, s32, strs):
    """PlayerGachaServerCmd(uint cmd, List<uint> p2, List<string> p3)
    uint32[1] = [0, 1] —— [0] 是门卫必须为 0，[1]==1 表示"最后分包"。

    GetValidBoxIdsReq(5) 必须回 GetValidBoxIdsRply(6)：客户端打开抽卡面板
    就靠这条（客户端 HandleValidBoxIds 把 intargs[1..] 当有效盒子 id 列表，
    收到事件 2 之后才建界面）。不回的话面板一直 LOADING 转圈
    （2026-10-09 城镇里那个"房间+转圈"卡死就是它）。空列表 = 没有可选盒子。"""
    cmd = u32[0][0]
    arg = u32[1] if len(u32) > 1 else []
    if cmd == 1:                        # GachaReq [boxId, methodType, number]
        # 抽卡！method=1(A)=单抽（number 次），method=2(B)=十连（method 表的 _numberB）。
        # 回包 GachaRply(2)：[0, errno=0, 角色id...] + strings=[uid的JSON, "", ""]
        # （HandleGacha 读 intargs[1]=errno、intargs[2..]=角色；strargs[0]=uid 列表）。
        import json as _json
        import player_data as PD
        import game_server as GS
        box_id = int(arg[0]) if arg else 0
        mtype = int(arg[1]) if len(arg) > 1 else 1
        num = int(arg[2]) if len(arg) > 2 else 1
        # 2026-10-11 晚修（用户报"协会十连没有实际扣除 BC"）：先按 gacha_method
        # 表扣费再抽。价格字段由 build_gacha_boxes.py 从设计表导出（见
        # _gacha_cost）。不够 → GachaRply errno=3(NotEnoughMoney)，不抽。
        import currency as CUR
        import items as IT2
        cost = _gacha_cost(box_id, mtype, num)
        if cost is None:
            # method 行缺失（老活动箱）：不拦，记一笔便于排查
            GS.log("! 抽卡 box=%s methodType=%s 无 method 行，未扣费"
                   % (box_id, mtype))
        else:
            cost_type, cost_amt = cost
            paid = True
            if cost_amt:
                if cost_type in (-1, -4):   # BC / 有偿BC（离线不区分，同扣 BC）
                    paid = CUR.spend(conn, [(1, cost_amt)])
                elif cost_type == -3:       # 友情点(48)
                    paid = CUR.spend(conn, [(48, cost_amt)])
                elif cost_type == -2:       # 抽卡券（item 121）
                    paid = IT2.take(conn, 121, cost_amt)
                elif cost_type > 0:         # 其他指定物品
                    paid = IT2.take(conn, cost_type, cost_amt)
            if not paid:
                conn.push(R.C_GACHA, uint32=[[2], [0, 3]],
                          strings=[['[]', "", ""]])
                GS.log("> 抽卡 box=%s methodType=%s 不足（priceType=%s 需 %s）-> 拒绝"
                       % (box_id, mtype, cost_type, cost_amt))
                return
            if cost_amt:
                GS.log("> 抽卡 box=%s methodType=%s 扣费 priceType=%s x%s"
                       % (box_id, mtype, cost_type, cost_amt))
        rolled = _roll_gacha(box_id, mtype, num, conn)
        uids = []
        for rid in rolled:
            PD.grant_role(conn, int(rid))
            uids.append("role-local-%s" % rid)
        # ③⁷⁹f アリアンロード二段池：前置池每抽附赠 FES 票券（item 3311）。
        # items.grant 会推背包更新 → 客户端二段池按钮的费用/持有点数立即刷新。
        try:
            _tb = _gacha_ticket_bonus(box_id)
            if _tb and rolled:
                _ti, _per = _tb
                _tn = _per * len(rolled)
                IT2.grant(conn, _ti, _tn)
                GS.log("> 抽卡 box=%s 附赠票券 item %s x%s（%d 抽）"
                       % (box_id, _ti, _tn, len(rolled)))
        except Exception as e:
            GS.log("! 抽卡票券附赠失败：%s %s" % (type(e).__name__, e))
        # ⚠️ 顺序要紧：**先**推角色同步（把抽到的角色塞进客户端角色表），**再**发
        # 抽卡回包——结算界面（PanelGacha.GachaComplete）会对每个 uid 调
        # PlayerRole.GetRole，角色表里没有就是 null -> NullReferenceException
        # （2026-10-09 实测栈：GetRole: role role-local-1105 could not be found
        #   -> GachaComplete NRE）。
        push_role_sync(conn)
        conn.push(R.C_GACHA, uint32=[[2], [0, 0] + [int(x) for x in rolled]],
                  strings=[[_json.dumps(uids), "", ""]])
        # ★ 2026-10-21（用户第 9 条）：回数限定盒（gacha_box._boxLimited）
        # 的已抽计数。box 1（チュートリアル）限 1 回，抽完必须从
        # GetValidBoxIds 列表里消失，否则重登又从客户端设计表冒出来。
        try:
            _gd = conn.state.setdefault("gacha_draws", {})
            _gd[str(box_id)] = int(_gd.get(str(box_id)) or 0) + len(rolled)
        except Exception:
            pass
        import quests as Q
        # ⚠️ persist 必须放在下面的成就计数**之后**（2026-10-16 实锤：原顺序
        # persist→bump 导致十连的 cum_gacha_* 只进内存不落盘——23:46 十连后
        # 存档（mtime=该秒）里没有 cum_gacha_mishi，bump 值在随后的重启/强退
        # 窗口里即丢失）。
        # 角色稀有度成就（ランク★3/★4 系列 3061../3071..）实时联动；
        # 2026-10-12 深夜9：新人訓練 06「支援で 6キャラクターゲット」=
        # **抽卡获得角色数**（用户报"06抽卡获得角色不计数"）——cum_gacha_roles；
        # 9516「ガチャでみっしぃ」= cum_gacha_mishi 一并记。
        try:
            import achv as _A
            _A.bump(conn, "cum_gacha_roles", len(rolled))
            try:
                _n_mishi = 0
                for _rid in rolled:
                    if int(_rid) in _A._mishi_roles():
                        _n_mishi += 1
                if _n_mishi:
                    _A.bump(conn, "cum_gacha_mishi", _n_mishi)
                    GS.log("> 抽卡みっしぃ计数 +%d（cum_gacha_mishi=%s）"
                           % (_n_mishi, (conn.state.get("achv_cum") or {})
                              .get("cum_gacha_mishi")))
            except Exception:
                import traceback as _tb
                GS.log("! 抽卡みっしぃ计数异常: "
                       + _tb.format_exc().replace("\n", " | ")[:400])
            _A.sync_progress(conn)
        except Exception:
            import traceback as _tb
            GS.log("! 抽卡成就计数异常: "
                   + _tb.format_exc().replace("\n", " | ")[:400])
        # ★ 抽卡教学（9017）自愈（2026-10-16 实机：十连成功后引导遮罩挂死，
        # "跳过/返回"全被挡）。原版流程 = 抽一次卡后**客户端主动上报**
        # 95172（step→2）/95179（完成）；老客户端没上报（服务器日志零到达）
        # → 教学链停步、遮罩常驻。服务器在此补齐：9017 还在教学链进行中
        # （status3）就直接 exec 推完（exec 会连推 528/530/514 同步客户端）。
        try:
            import design as _D9017
            _q = (conn.state.get("quests") or {}).get("9017") or {}
            if int(_q.get("status") or 0) == 3:
                if int(_q.get("pending_step") or 0) == 1:
                    _D9017.exec_trigger(conn, 95172, fired_by="server")
                _q2 = (conn.state.get("quests") or {}).get("9017") or {}
                if int(_q2.get("status") or 0) == 3:
                    _D9017.exec_trigger(conn, 95179, fired_by="server")
                GS.log("> [教学] 抽卡后服务器补推 9017 链（95172/95179）")
        except Exception:
            import traceback as _tb
            GS.log("! 抽卡 9017 教学链补推异常: "
                   + _tb.format_exc().replace("\n", " | ")[:400])
        Q.persist(conn)
        GS.log("> 抽卡 box=%s method=%s -> %d 个角色 %s"
               % (box_id, mtype, len(rolled), rolled))
    elif cmd == 3:                      # GachaHistoryReq
        conn.push(R.C_GACHA, uint32=[[4], [0, 1]], strings=[['{"box_id":[]}']])
    elif cmd == 5:                      # GetValidBoxIdsReq -> Rply(6)：有效盒 id 列表
        # ⚠️ 不能回空列表！空列表客户端走 PanelGacha.PlayGoOut()（关闭路径），
        # 里面 uiSupportBookCtrl._books 从未初始化 -> NullReferenceException
        # （2026-10-09 用户报"协会里的支援菜单打不开"，客户端日志实锤）。
        # 回真实盒子（按设计表时间窗过滤）-> GetGachaBoxsID 走 PlayGoIn 开书。
        ids = _valid_gacha_box_ids(conn)
        conn.push(R.C_GACHA, uint32=[[6], [0] + ids], strings=[[]])
    elif cmd == 12:                     # GachaDataReq —— 六个字段一个都不能少
        # ③⁸⁴（2026-10-19 用户："友情支援男2/女2未解锁"）：gacha 行锁
        # _gachaLocked=1 的角色行，客户端只认这里的 unlock 列表。旧版恒空
        # → 即使 quest 104/203 已完成，402/403/502/503 仍是黑剪影。
        # box_limited = {boxId: 已抽次数}（GachaDatas.Dictionary<int,int>）。
        # 客户端 GetBoxReserveLimitNumber = _boxLimited - 已抽；限 1 回的盒
        # 抽完即 IsLimitedBoxFull → 按钮变灰/隐藏。服务器 cmd6 已同步剔除。
        import player_data as _PDg
        _draws = conn.state.get("gacha_draws") or {}
        _bl = {int(k): int(v) for k, v in _draws.items()
               if str(k).lstrip("-").isdigit() and int(v or 0) > 0}
        data = json.dumps({
            "unlock": _gacha_unlock_rows(conn),
            # ever = 已获得过的角色 id（客户端用来把已获得角色打「獲得済」）。
            # 用当前持有的角色近似（重复获得的複製体也已经在本体里）。
            "ever": sorted({int(r) for r in _PDg.roles_owned(conn)}),
            "box_limited": _bl, "unlock_box": [],
            "daily_gacha": [], "progress_times": [],
        }, ensure_ascii=False, separators=(",", ":"))
        conn.push(R.C_GACHA, uint32=[[13], [0, 1]], strings=[[data]])


_ROLE_SHOP_DATA = None
_ROLE_SHOP_MTIME = None


def _roleshop_data():
    """role_shop.json 懒加载（build_role_shop.py 生成）。

    2026-10-21：按 mtime 热加载——tools/gacha_cfg 的「指名召集」改动会
    重新导出本文件，服务器不用重启就能生效（客户端仍需重启拉 design_5）。
    """
    global _ROLE_SHOP_DATA, _ROLE_SHOP_MTIME
    import json as _json
    import os as _os
    path = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                         "role_shop.json")
    try:
        mt = _os.path.getmtime(path)
    except OSError:
        mt = None
    if _ROLE_SHOP_DATA is not None and _ROLE_SHOP_MTIME == mt:
        return _ROLE_SHOP_DATA
    try:
        with open(path, encoding="utf-8") as f:
            _ROLE_SHOP_DATA = _json.load(f)
    except Exception:
        _ROLE_SHOP_DATA = {"rows": [], "coupon": {}}
    _ROLE_SHOP_MTIME = mt
    return _ROLE_SHOP_DATA


def h_role_shop(conn, u32, u64, s32, strs):
    """PlayerRoleShopServerCmd —— 指名召集（用推薦状换指定角色）。

    2026-10-12 用户报"指名召集里推荐状足够以后点要请没反应"。排查：
    客户端点要请 → RequestServerExchange（反编译 L343834）发
    S_ROLE_SHOP(730053871) 272 [roleID, NowTab, inviteCount]；我们服务器
    **没有这个模块的处理器** → 不回包 → 客户端等不到 528 → 无反应。
    服务器日志实锤：[13:57:29] < RPC idx=730053871 (S_ROLE_SHOP)
    u32=[[272], [66, 2, 1]] 之后再无下文。

    协议：
        收 272 u32=[roleID, NowTab, inviteCount]
        回 528 u32=[roleID] + 空 str 桶 → 客户端 Event.Dispatch(1,
            RoleShopEvent(roleID))（L343824）→ 弹"角色获得"通知 + 刷新列表
            （列表计数是本地 GetItemCount，145 推送会自动跟上）。
        失败 → 65535 + errno（客户端 RpcErrorToException 统一弹错）。

    费用（UICharExchange L219329/L219370）：need = row.ItemCount × inviteCount，
    先扣 row.ItemID（角色专属推薦状），不足部分用**免换券**补（也是 Soul 袋）：
    tab 0=system_define 16=1000 誰でも推薦状 / tab 1=15=999 ★5誰でも推薦状
    （FreeCoupon L281709）/ tab 2 无券（客户端本地就把这类行卡住）。
    扣费前先 push_role_sync（角色表里先有角色，再回包让客户端弹通知——
    同抽卡，L1338 注释：反之结算界面 GetRole 会 NRE），最后 persist。
    """
    cmd = u32[0][0] if u32 and u32[0] else 0
    if cmd != 272:
        return
    import game_server as GS
    import items as IT
    import player_data as PD
    arg = u32[1] if len(u32) > 1 else []
    role_id = int(arg[0]) if len(arg) > 0 else 0
    tab = int(arg[1]) if len(arg) > 1 else 0
    times = int(arg[2]) if len(arg) > 2 else 1
    if times <= 0:
        times = 1

    data = _roleshop_data()
    # ★ 2026-10-21 指名召集全角色开放（tools/shopfix/build_roleshop_all.py）：
    # 同一个 role 可能同时出现在「一般」和「衣装強化」页签（费用不同），
    # 所以先按客户端发来的 NowTab 匹配，再回退到第一条。
    def _rs_tab(r):
        nt = int(r.get("notify") or 0)
        if nt & 4:
            return 0
        if nt & 8:
            return 1
        return 2

    row = None
    for r in data.get("rows") or []:
        if (int(r.get("role") or 0) == role_id
                and _rs_tab(r) == tab):
            row = r
            break
    if row is None:
        for r in data.get("rows") or []:
            if int(r.get("role") or 0) == role_id:
                row = r
                break
    if row is None:
        conn.push(R.C_ROLE_SHOP, uint32=[[65535], [1]], strings=[[]])
        GS.log("> [指名召集] role=%s 不在 role_shop 表 -> 拒绝" % role_id)
        return

    need = int(row.get("need") or 1) * times
    item_id = int(row.get("item") or 0)
    coupon_id = int((data.get("coupon") or {}).get(str(tab)) or 0)
    have = IT.count(conn, item_id)
    use_soul = min(have, need)
    use_coup = need - use_soul
    if use_coup > 0 and (not coupon_id
                         or IT.count(conn, coupon_id) < use_coup):
        conn.push(R.C_ROLE_SHOP, uint32=[[65535], [1]], strings=[[]])
        GS.log("> [指名召集] role=%s ×%s 需 %s×%s（現有 %s，券 %s）不足 -> 拒绝"
               % (role_id, times, need, item_id, have, coupon_id))
        return

    if use_soul:
        IT.take(conn, item_id, use_soul)
    if use_coup:
        IT.take(conn, coupon_id, use_coup)
    # 要請 ×N = N 个**角色实例**（原版：みっしぃ 养殖——候补要請后当训练
    # 素材）。客户端 RolePool 是 {pid: RoleData} 实例表（GetRolePid 实锤），
    # 每只一个独立 uid。2026-10-12 实机修：用户 ×33 只拿到 1 只（grant_role
    # 对已拥有直接跳过，32 只被吞）。
    is_new = PD.grant_role(conn, role_id)   # 本体（新角色=入账+成就钩子）
    # 要請 ×N = N 个实例：新角色 = 本体 + (N-1) 複製体；已拥有 = N 个複製体
    # （原版みっしぃ养殖就是这么囤素材的——用户 ×33 那单只到 1 只就是这里漏了）
    extra = (times - 1) if is_new else times
    if extra > 0:
        PD.add_role_dupe(conn, role_id, extra)
    if extra > 0 or not is_new:
        push_level_sync(conn)           # 複製体 uid 都要等级实体（缺了点它崩）
    push_role_sync(conn)                # 先入角色表，再回包（同抽卡）
    # 528 触发客户端「{name}ゲット！」获取动画 + **交换面板列表计数即时刷新**
    # （onUpdate_RoleShop → refreshShop）。2026-10-12 深夜二修：早前做过
    # "只在首次回 528"，结果複製体要請没有获取动画、推荐状数字要重开面板
    # 才刷新（用户实机反馈）——改回**每次要請都回**。若弹窗太频繁再议。
    conn.push(R.C_ROLE_SHOP, uint32=[[528], [role_id]], strings=[[]])
    import quests as Q
    Q.persist(conn)
    # 角色获得类成就（成员数/★系列 3091-3097 等）实时联动。
    # ③⁷⁷c（2026-10-16 用户实报"新人训练16指名召集完不成"）：9516
    # 「16 指名召集「みっしぃ」5回達成」= **みっしぃ系要請计数**（要請数量）；
    # 原计数只挂在抽卡箱路径（h_gacha），role_shop 这条一直漏接——15:11/15:12
    # 他要請 role31×5 + role66×5 只有 [指名召集] 行、零计数实锤。bump 必须在
    # sync_progress 之前（bump 内部也 sync，双保险）。
    try:
        import achv as _A
        if role_id in _A._mishi_roles():
            _A.bump(conn, "cum_gacha_mishi", times)
            GS.log("> [指名召集] みっしぃ计数 +%s（cum_gacha_mishi=%s）"
                   % (times, (conn.state.get("achv_cum") or {})
                      .get("cum_gacha_mishi")))
        _A.sync_progress(conn)
    except Exception:
        pass
    GS.log("> [指名召集] 要請 role=%s ×%s：扣 %s×%s + 券 %s×%s -> 回 528（现有 %s 只）"
           % (role_id, times, item_id, use_soul, coupon_id, use_coup,
              1 + len(PD.role_dupes(conn).get(str(role_id)) or [])))


def _gacha_cost(box_id, mtype, num=1):
    """抽卡费用（2026-10-11 晚修，见 h_gacha）。

    返回 (cost_type, cost_amount)：cost_type 用客户端 GetToken 同款映射——
    -1=BC / -2=抽卡券 item121 / -3=友情点48 / -4=有偿BC / 正数=物品 id。
    A（单抽）= priceA × max(num,1)（快抽会带 num）；B（十连）= priceB。
    盒子或 method 行缺失 → None（调用方不拦、只记日志）。
    数据源：gacha_boxes.json 的 methods（build_gacha_boxes.py 导出）。
    """
    import json as _json
    import os as _os
    path = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                         "gacha_boxes.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = _json.load(f)
    except Exception:
        return None
    box = None
    for b in data.get("boxes") or []:
        if b.get("id") == box_id:
            box = b
            break
    if not box:
        return None
    mrow = (data.get("methods") or {}).get(str(box.get("method") or 0))
    if not mrow:
        return None
    ptype = int(mrow.get("priceType") or 0)
    if ptype == 0:
        return None
    if mtype == 2:
        return ptype, int(mrow.get("priceB") or 0)
    return ptype, int(mrow.get("priceA") or 0) * max(int(num or 1), 1)


def _gacha_ticket_bonus(box_id):
    """③⁷⁹f 前置池附赠票券：返回 (item_id, per_pull)；不是赠票盒返回 None。

    数据来自 gacha_boxes.json（build_gacha_boxes.py 从 gacha_aria_pools.json
    并入）：box 9001 = FES支援（BC 抽）每抽送 1 张
    FESアリアンロードガチャチケット2021（item 3311），box 9002 = 二段池
    （用票抽）。"""
    import json as _json
    import os as _os
    path = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                         "gacha_boxes.json")
    try:
        with open(path, encoding="utf-8") as f:
            boxes = _json.load(f).get("boxes") or []
    except Exception:
        return None
    for b in boxes:
        if int(b.get("id") or 0) != int(box_id):
            continue
        item = int(b.get("ticket_item") or 0)
        per = int(b.get("ticket_per_pull") or 0)
        if item and per:
            return item, per
        return None
    return None


# ★5確定（box 40）的「角色名单」（50 人）——2026-10-16 修正，见 _roll_gacha
# 内注释。顺序沿用 group43 行序（2022/12/21 追加在头、2015 初始在尾）。
_GACHA40_POOL = (
    20005, 20105, 60005, 18605, 18905, 19005, 19105, 19905, 19305, 18505,
    20205, 19705, 19805, 18105, 19605, 18705, 19205, 19405, 19505, 18005,
    18305, 18205, 18805, 18405, 6605, 4805, 1605, 5305, 7205, 1305,
    1205, 2505, 1705, 4605, 4705, 1405, 6305, 5805, 6005, 1905,
    5005, 7005, 7105, 2905, 5505, 3805, 2605, 3405, 2705, 5105,
)


_GACHA_BOXES = None


def _gacha_boxes_data():
    """gacha_boxes.json 懒加载（build_gacha_boxes.py 生成）。"""
    global _GACHA_BOXES
    if _GACHA_BOXES is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "gacha_boxes.json")
        try:
            with open(path, encoding="utf-8") as f:
                _GACHA_BOXES = json.load(f)
        except (OSError, ValueError):
            _GACHA_BOXES = {"boxes": [], "groups": {}, "methods": {},
                            "locks": []}
    return _GACHA_BOXES


def _gacha_unlock_rows(conn):
    """当前已解锁的 gacha 行 id（_gachaLocked=1 的行）。

    解锁条件 = 行 `_unlockNotify` 指向的触发器（910104/910203/…，只有
    `_cQuest*` 条件）。用 conditions.eval_trigger_conds 求值，和任务
    qualify/其它触发器共用同一套条件引擎。
    """
    import conditions as C
    out = []
    for row in _gacha_boxes_data().get("locks") or []:
        trig = int(row.get("trigger") or 0)
        if not trig or C.eval_trigger_conds(conn, trig):
            out.append(int(row.get("id") or 0))
    return sorted(x for x in out if x)


def _gacha_locked_roles(conn, group):
    """该抽卡组里仍锁定的角色 id 集合（供 roll 过滤）。"""
    if conn is None:
        return set()
    import conditions as C
    locked = set()
    unlocked = set()
    for row in _gacha_boxes_data().get("locks") or []:
        if int(row.get("group") or 0) != int(group or 0):
            continue
        trig = int(row.get("trigger") or 0)
        ok = (not trig) or C.eval_trigger_conds(conn, trig)
        (unlocked if ok else locked).update(
            int(x) for x in (row.get("roles") or []) if x)
    return locked - unlocked


def push_gacha_unlocks(conn, qid=None):
    """把当前已解锁的 gacha 行推给客户端（cmd11 UnlockGacha）。

    任务完成时调用：不必等下次登录 cmd13 才解锁。客户端对重复 id 幂等；
    用 `gacha_unlock_sig` 去重，避免每次 complete 都刷一遍。
    """
    rows = tuple(_gacha_unlock_rows(conn))
    if conn.state.get("gacha_unlock_sig") == list(rows):
        return 0
    conn.state["gacha_unlock_sig"] = list(rows)
    for rid in rows:
        conn.push(R.C_GACHA, uint32=[[11], [0, int(rid)]], strings=[[]])
    return len(rows)


def _roll_gacha(box_id, mtype, num, conn=None):
    """两步抽（与终版表结构一致，gacha_boxes.json 预导出）：

      1. 先按 box 的稀有度配比掷稀有度（_r_ratio/_sr_ratio/_ssr_ratio …，
         万分比。例 box 1321：3★86% / 4★9% / 5★5%）；
      2. 再在该稀有度的角色池里按 _roleRatio 加权掷角色（5★ 的 304 只是
         池内权重，不能和低稀有度拍平——拍平会"全是5星"）。

    box 配比全 0（老活动箱）时退回"整组拍平加权"兜底；再不行用 _gachaTarget。"""
    import json as _json
    import os as _os
    import random
    path = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                         "gacha_boxes.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = _json.load(f)
    except Exception:
        return []
    box = None
    for b in data.get("boxes") or []:
        if b.get("id") == box_id:
            box = b
            break
    if not box:
        return []
    import player_data as PD
    rj = PD._role_json().get("roles") or {}
    # ③⁸⁴：锁定行（gacha._gachaLocked=1 且 quest 未完成）不参与抽卡池，
    # 和客户端 UI 的"剩余数"口径一致。
    locked_roles = _gacha_locked_roles(
        conn, int(box.get("group") or 0)) if conn is not None else set()

    def clean(pool):
        pool = [(int(r), max(int(w or 1), 1)) for r, w in pool
                if str(r) in rj and int(r) not in locked_roles]
        return pool

    gdata = (data.get("groups") or {}).get(str(box.get("group") or 0)) or {}
    if isinstance(gdata, list):         # 兼容旧导出（拍平列表）
        gdata = {"0": gdata}

    count = max(num, 1)
    if mtype == 2:                      # B = 十连（以 method 表 _numberB 为准）
        mrow = (data.get("methods") or {}).get(str(box.get("method") or 0)) or {}
        count = max(int(mrow.get("numberB") or count), 1)

    rates = box.get("rates") or {}
    rarities = [k for k in sorted(rates) if int(rates.get(k) or 0) > 0]
    rweights = [int(rates[k]) for k in rarities]
    pools = {k: clean(v) for k, v in gdata.items() if isinstance(v, list)}
    pools = {k: v for k, v in pools.items() if v}

    # ── ★5確定（box 40）池修正（2026-10-16，用户实报"没有这么多角色"）──
    # 终版数据里 group40 的 22 行 = 198 个"★5卡"（含全部换装/活动版本，
    # 且 12 个老角色一个版本都没有——它不是"角色名单"）。sWIKI「★5キャラ
    # 確定ガチャ一覧」实锤的**角色名单** = 21 初始 + 2018/2019 追加（31 人，
    # 数据侧 100% 命中 group43）；ボーナス支援 有 2018/09/12→2022/12/21 的
    # 逐年追加日志，闭合成 50 人 = group43 全量（数据实锤）。box40 抽卡池
    # 改用这份 50 人名单（客户端显示列表同步 patch design_2，见
    # tools\shopfix\build_gacha_fix.py）。
    if box_id == 40:
        pools = {"5": clean([(r, 1) for r in _GACHA40_POOL])}

    rolled = []
    for _ in range(count):
        pool = []
        if rarities and pools:
            # 第一步：稀有度（只从"该稀有度池子非空"的档里掷）
            cand = [k for k in rarities if pools.get(k)]
            if cand:
                # 按比例重新归一：pools 里缺档时把对应权重去掉
                cw = [int(rates[k]) for k in cand]
                rar = random.choices(cand, weights=cw, k=1)[0]
                pool = pools[rar]
        if not pool:
            # 兜底：整组拍平
            flat = []
            for v in pools.values():
                flat.extend(v)
            pool = flat or clean([[r, 1] for r in (box.get("targets") or [])])
        if not pool:
            break
        ids = [r for r, _ in pool]
        weights = [w for _, w in pool]
        rolled.append(random.choices(ids, weights=weights, k=1)[0])
    return rolled


# 故事章节盒 → 通关判定 quest。由 gacha_box 表 _unlockNotify 解码实锤：
# 910206→206、910307→307、910407→407、910509→509、910612→612、910712→712、
# 910824→824 = 各章最后一条主线 quest（章节链：序章=101-107 / 1章=201-206 /
# 2章=301-307 / 3章=401-407 / 4章=501-509 / 5章=601-612 / 6章=701-712 /
# 7章=801-824，全表实查）。序章盒（11）数据里 _unlockNotify=0，按其名
# "序章クリアガチャ" 补 107（序章末）。通关 = quest status==4（quests.py 完成态）。
_STORY_BOX_CLEAR_QUEST = {11: 107, 12: 206, 13: 307, 14: 407,
                          15: 509, 16: 612, 17: 712, 18: 824}


def _quest_cleared(conn, qid):
    """quest 是否已完成（status==4；存档 quests 键为 str(qid)）。"""
    try:
        qs = (conn.state.get("quests") or {}) if conn is not None else {}
        rec = qs.get(str(qid)) or {}
        return int(rec.get("status") or 0) == 4
    except Exception:
        return False


_GACHA_OVERRIDE = None
_GACHA_OVERRIDE_MTIME = None


def _gacha_open_override():
    """gacha_open_override.json（tools/gacha_cfg 写）热加载。

    结构：{"open": [boxId...], "close": [boxId...]}
      * close：从自动开放列表里剔除；
      * open ：强制追加（无视时间窗 / 故事章节 / 限定抽满 / 友情页过滤）。
    文件不存在 = 纯自动。按 mtime 热加载，服务器不用重启。
    """
    global _GACHA_OVERRIDE, _GACHA_OVERRIDE_MTIME
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "gacha_open_override.json")
    try:
        mt = os.path.getmtime(path)
    except OSError:
        _GACHA_OVERRIDE = {"open": [], "close": []}
        _GACHA_OVERRIDE_MTIME = None
        return _GACHA_OVERRIDE
    if _GACHA_OVERRIDE is not None and _GACHA_OVERRIDE_MTIME == mt:
        return _GACHA_OVERRIDE
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    try:
        _GACHA_OVERRIDE = {
            "open": [int(x) for x in (d.get("open") or [])],
            "close": [int(x) for x in (d.get("close") or [])],
        }
    except (TypeError, ValueError):
        _GACHA_OVERRIDE = {"open": [], "close": []}
    _GACHA_OVERRIDE_MTIME = mt
    return _GACHA_OVERRIDE


def _valid_gacha_box_ids(conn):
    """"当前开放"的抽卡盒 id（gacha_boxes.json 预导出，按时间窗过滤）。

    没有盒子在窗口内时兜底给不限回数的常驻盒（保证书页能打开）。

    2026-10-16 晚（用户："故事卡池改成正常逻辑出现——通关一章主线才开启；
    友情页把常驻 4/5 星池也调出来"）：
    - **故事盒 11-18 逐章解锁**（见 _STORY_BOX_CLEAR_QUEST）：该章最后一条主线
      quest 完成（status==4）后，box 才出现在 cmd6 列表里；未通关的章节盒
      客户端完全不显示（书页列表 = 服务器给的 id 分组，无本地过滤）。
    - **フレンド支援页（GachaType=3）**：box 31（フレンド支援）+ 常驻 **36
      （★4確定）/40（★5確定）**；ボーナス支援（43）与曜日別日替（method 541
      轮换序列，含 12146）仍排除。
    - 常設vol.1（20）与活动系（1 チュートリアル / 1321 イベント支援）原样。"""
    import datetime
    import json as _json
    import os as _os
    path = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                         "gacha_boxes.json")
    try:
        with open(path, encoding="utf-8") as f:
            boxes = _json.load(f).get("boxes") or []
    except Exception:
        return []
    now = datetime.datetime.now().strftime("%Y%m%d%H%M")
    ids = [b["id"] for b in boxes if b["start"] <= now <= b["end"] and b["id"]]
    if not ids:
        ids = [b["id"] for b in boxes if not b["limited"] and b["id"]][:5]
    _byid = {b["id"]: b for b in boxes}
    _draws = conn.state.get("gacha_draws") or {}
    out = []
    for i in ids:
        box = _byid.get(i) or {}
        # ★ 2026-10-21（用户第 9 条）：回数限定盒抽满后不再下发。
        # box 1 = チュートリアル限 1 回；故事盒 11-18 是 30..500 次。
        _lim = int(box.get("limited") or 0)
        _cnt = int(_draws.get(str(i)) or 0)
        # 旧档自愈：box 1 的计数上线前没记，但教学 quest 9004（ガチャ）已完成
        # 就说明它已经抽过 → 按 1 次算，重登后不再出现。
        if i == 1 and _cnt == 0 and _quest_cleared(conn, 9004):
            _cnt = 1
        if _lim > 0 and _cnt >= _lim:
            continue
        if i in _STORY_BOX_CLEAR_QUEST:
            # 故事章节盒：通关对应章节才出现
            if _quest_cleared(conn, _STORY_BOX_CLEAR_QUEST[i]):
                out.append(i)
            continue
        if i in (31, 36, 40):           # 友情支援页三盒
            out.append(i)
            continue
        if int(box.get("type") or 0) in (1, 2):
            out.append(i)               # 常設vol.1 / 活动系
    if not out:
        # ⚠️ 不能回空列表（客户端 PlayGoOut→NRE，见 cmd5 注释）。限回盒
        # 全部抽满时兜底给常驻非限定盒。
        out = [b["id"] for b in boxes
               if b["id"] and not b.get("limited")
               and int(b.get("type") or 0) in (1, 2)][:5]
    # ★ 2026-10-21（用户第 5 条）：工具手动增减（gacha_open_override.json）。
    # 在自动结果上做相对增删；强制 open 优先于一切过滤。
    ov = _gacha_open_override()
    _close = set(ov.get("close") or [])
    _open = [i for i in (ov.get("open") or []) if i in _byid]
    out = [i for i in out if i not in _close]
    for i in _open:
        if i not in out:
            out.append(i)
    if not out:
        # 用户把所有盒都强制关了：兜底保留第一个存在的盒。
        out = [b["id"] for b in boxes if b["id"]][:1]
    return sorted(set(out))


def _general_sync_data(conn):
    """S_GENERAL 256 Sync 回包（512）的 JSON 载荷（GeneralSyncData）。
    这个 JSON 决定了登录后进哪个场景。

    275 改名成功 / 274 自己紹介之后都要**补推一次**（客户端 PlayerGeneral
    的 Name/ChangeNameCnt/Context 只在 Sync 更新——2026-10-16 实机："改名
    没生效、页面切换回来就重置、フレンド検索底下显示 player"）。集中在这里
    避免多处复制。"""
    return _json({
        "acc": "",
        "uid": "uid-local-1",
        "ptype": 0,
        "pid": "",
        "authority": {"acc_enabled": True, "gm_enabled": False,
                      "console_enabled": False},
        # 16 = CheckpointId.Exploration -> SceneSync 会切到 exploration 场景
        "checkpoint_id": 16,
        "name": str(conn.state.get("player_name") or "Player"),
        "teamname": "",
        "context": str(conn.state.get("player_context") or ""),
        # 必须是"内容是 JSON 对象的字符串"。**这里把全部教程都标成已读**：
        # 客户端 `!Tutorial.ContainsKey(id)` 才弹教学，全给上就一个都不弹。
        # （以前给 "{}" -> 每次战斗都弹"戦闘 - 基本操作"，
        #   图集 manual_4 缺失时弹窗还会卡死挡住结算界面。）
        "tutorial": _tutorials_json(),
        "login": 0,
        "last_login": 0,
        "change_name_cnt": int(conn.state.get("change_name_cnt") or 0),
        "design_timestamps": {},
    })


def h_general(conn, u32, u64, s32, strs):
    """PlayerGeneralServerCmd(uint cmd, List<uint> p2, List<string> p3)"""
    cmd = u32[0][0]
    if cmd == 256:                      # Sync
        conn.push(R.C_GENERAL, uint32=[[512], []],
                  strings=[[_general_sync_data(conn)]])
    elif cmd == 274:
        # ★ 自己紹介（SetContext）——客户端 RequestServerSetContext [274, 值]
        # 发完就走（无专属回包，本地先更新 label）。服务器侧必须落盘；并补推
        # 一次 Sync，否则切页/重登后同一"从 PlayerGeneral 读旧值"的坑。
        ctx = ""
        if strs and strs[0]:
            ctx = str(strs[0][0])
        conn.state["player_context"] = ctx
        import quests as _Qc
        _Qc.persist(conn)
        conn.push(R.C_GENERAL, uint32=[[512], []],
                  strings=[[_general_sync_data(conn)]])
        import game_server as _GSc
        _GSc.log("> [自己紹介] context 设为 %r（已存盘 + 补推 Sync 512）" % ctx)
    elif cmd == 275:
        # ★ 改名（身分証明/コードネーム）——2026-10-16 ③⁷⁷⑧ 实机补齐。
        # 客户端 UICardProfile.RequestServerChangeName → S_GENERAL [275]
        # strargs=[名字]；等 C_GENERAL [529]：intargs=[1]=成功 +
        # strargs=["", 新名]（成功时客户端 initProfile 显示新名并自己发
        # SendTriggerCmd(95092) —— 那是 quest 9009 的完成信号：お知らせ/
        # 聊天/手帳社区页的解锁链）。此前未实现 → 用户实机卡在身分証明页
        # （"卡住了"）。判空/超长时回 num=0（客户端弹 148 号通用文案）。
        name = ""
        if strs and strs[0]:
            name = str(strs[0][0]).strip()
        if not name or len(name) > 100:
            conn.push(R.C_GENERAL, uint32=[[529], [0]], strings=[[]])
            import game_server as _GSr
            _GSr.log("> [改名] 拒绝（空/超长 %r）" % name)
            return
        conn.state["player_name"] = name
        conn.state["change_name_cnt"] = \
            int(conn.state.get("change_name_cnt") or 0) + 1
        import quests as _Q
        _Q.persist(conn)
        conn.push(R.C_GENERAL, uint32=[[529], [1]], strings=[["", name]])
        # ★ 补推 Sync（512）：客户端 PlayerGeneral.Name/ChangeNameCnt 只在
        # Sync 里更新（UICardProfile.OnEnable 按 ChangeNameCnt==0 判"未命名"
        # 态）——不补推的话改名只在当页 initProfile 临时可见，切页即重置、
        # フレンド検索的自身名牌还是 "Player"（实机 2026-10-16 报）。
        conn.push(R.C_GENERAL, uint32=[[512], []],
                  strings=[[_general_sync_data(conn)]])
        import game_server as _GSn
        _GSn.log("> [改名] 名字设为 %r（change_name_cnt=%d）→ 回 529[1] + "
                 "补推 Sync，客户端将自报 95092 完成 quest 9009"
                 % (name, conn.state["change_name_cnt"]))


def h_guild(conn, u32, u64, s32, strs):
    """PlayerGuildServerCmd(uint cmd, List<uint> p2, List<string> p3)

    2026-10-17 起主逻辑移入 guild.py（检索/创建/申请/退出/成员/编辑）；
    此前只回 272→528[0]（无公会），检索 304 / 创建 273 等全部无响应。"""
    import guild as _G
    _G.handle(conn, u32, u64, s32, strs)


# LevelDefine._LEVEL_SETTING 里唯一等级类型用的是写死的 uid，
# PlayerHasUniqueLevel 先查 uid 在不在 levels 字典里，不在就抛
# LevelException(1, 'Player')。所以这两个 key 缺一不可。
PLAYER_LV_UID = "d1e613d6-ae76-4002-8429-f3c188a936a8"   # LevelType.Player = 1
BRACER_LV_UID = "7a7bad35-be9d-4980-b98b-77779d83cd94"   # LevelType.Bracer = 16


def h_level(conn, u32, u64, s32, strs):
    """PlayerLevelServerCmd(uint cmd) —— 这个要连发两包（DataSegment）

    Level.id 必须能查到设计表 level；表里 id=1 是玩家等级主档（1..110，
    曲线 level_curve.json）。lv/xp 从 leveling 的状态读（开发档默认 Lv50）。

    ⚠️ 2026-10-10 晚修（用户报"训练系统没法使用，点击角色后加不进素材"）：
    **每个角色也必须有一条 Level 实体**（LevelType.Role=32，id = 角色的
    _levelGroup）——客户端训练面板/角色详情按 `GetLevel(role.uid)` 读等级，
    缺了直接抛 `LevelException: level UID 'role-local-67' not found`
    （实机 output_log 原文）→ 点击（选基础/加素材）全部中断。此前只发
    玩家+游击士两条。
    """
    if u32[0][0] == 256:                # Sync
        import leveling as LV
        levels = {
            PLAYER_LV_UID: {"id": 1, "type": 1, "uid": PLAYER_LV_UID,
                            "lv": LV.level_of(conn), "xp": LV.xp_of(conn)},
            BRACER_LV_UID: {"id": 3, "type": 16, "uid": BRACER_LV_UID, "lv": 1, "xp": 0},
        }
        # 角色等级（type 32 = LevelType.Role；id = 该角色的等级组）
        # 2026-10-12：按**实例**列（本体+複製体，指名召集 ×N）——每个
        # 複製体 uid 没有等级实体的话，点它直接 LevelException。
        import player_data as PD
        import rewards as RW
        import design as D
        for _pid, u, rid in PD.role_instances(conn):
            lv, xp = RW.role_level(conn, rid, u)
            row = D.table("role").get(str(rid)) or {}
            lg = int(row.get("_levelGroup") or 0) or 1
            levels[u] = {"id": lg, "type": 32, "uid": u, "lv": lv, "xp": xp}
        conn.push(R.C_LEVEL, uint32=[[512], []], strings=[["1"]])
        conn.push(R.C_LEVEL, uint32=[[512], []], strings=[[_json({"levels": levels})]])


def push_level_sync(conn):
    """升级后把等级重推一次。"""
    h_level(conn, [[256]], [], [], [])


def h_achievement(conn, u32, u64, s32, strs):
    """PlayerAchievementServerCmd(uint cmd, ulong id, ...)

    全量实现见 achv.py（InitData 列表 / Result 推送 / Poll 轮询 / 领奖）。
    同步里发两次：先 RoleExchangeData(21)，后 InitData(17)，都要回显 id。"""
    import achv
    achv.handle(conn, u32, u64, s32, strs)


def h_airship(conn, u32, u64, s32, strs):
    """PlayerAirshipServerCmd(uint cmd, List<uint> p2, List<string> p3)"""
    cmd = u32[0][0] if u32 and u32[0] else 0
    if cmd == 16:                       # Sync
        # uint32[1][0] 必须 ==1，否则客户端只打日志不派发事件
        # uint32[1][1] = ShipRank，客户端拿它查 airship_upgrade 表：
        #     shipRank 0~9   -> shipModel 1 -> 场景 scene_a01
        #     shipRank 10~19 -> shipModel 2 -> 场景 scene_a02
        #     shipRank 20~50 -> shipModel 3 -> 场景 scene_a03（★当前选它）
        # （a01/a02/a03 三个包 webroot\art\scene 里其实都有，2026-10-13 复核）
        conn.push(R.C_AIRSHIP, uint32=[[1], [1, 20]],
                  strings=[['{"cabin_list":{},"cabin_storage":{},"unlock_list":{}}']])
    elif cmd == 32:                     # Check
        # 主环菜单「移動 → 船」点击时客户端发这个（OnClickbtnMove →
        # PlayerAirshipServerCmd(32)）。客户端 Check(2) 的处理是空 case，
        # 但 2026-10-13 用户报"航行图标点了没反应"——先补上应答（三桶齐全），
        # 排除"某调用链等事件 2 超时"的嫌疑。
        conn.push(R.C_AIRSHIP, uint32=[[2], []], strings=[[]])


def h_arena(conn, u32, u64, s32, strs):
    """PlayerArenaServerCmd(uint cmd, List<int> p2, List<string> p3)

    武術大会（2026-10-17 实装，见 arena.py）：sync 272/274 → 784；
    528 参戦 / 529,536 对战 / 530 刷新 / 531 编队 / 532 排名 / 533 战绩 /
    534 结算 / 535 奖励表 / 537 领奖。全模拟（客户端无战斗场景）。
    客户端硬性要求：784 的 sint32 恰 7 个、strings 恰 4 个（arena.py 内保证）。"""
    import arena as _A
    _A.handle(conn, u32, u64, s32, strs)


def h_referee(conn, u32, u64, s32, strs):
    """PlayerRefereeServerCmd(uint cmd, List<uint> p2, List<string> p3)

    手帐（PanelJournal）打开时调 RequestServerRefereeDataSync() 发 cmd=272，
    并 PanelLoadingMinor.Open("TutorSync") 挂起遮罩 + 等事件 256；只有收到
    ClientCmd sync(784) 才 Dispatch(256) 关闭遮罩。之前整个 referee 家族
    没注册 → 请求被静默丢弃 → 手帐永久 LOADING、输入被遮罩吃掉（2026-10-10
    从客户端日志 [PanelLoadingMinor]...TutorSync 抓到）。

    回两包（顺序随意，先数据后 sync）：
      * sync_referee(786)：sint32[1]=[0]（removeRefereeCD=0，客户端会读
        intargs[0]，至少一个元素）+ 空名单（strargs1/strargs2 空数组）。
      * sync(784)：单值 cmd → Event.Dispatch(256)。
    """
    # ⚠️ cmd 在 **sint32** 桶（PlayerRefereeServerCmd(int p1, ...) 用
    # push_sint32），不在 uint32——2026-10-10 首版读错桶，回包没发出去。
    cmd = s32[0][0] if s32 and s32[0] else 0
    if cmd == 272:
        conn.push(R.C_REFEREE, sint32=[[786], [0]], strings=[[], []])
        conn.push(R.C_REFEREE, sint32=[[784], []], strings=[[], []])


def h_backpack(conn, u32, u64, s32, strs):
    """PlayerBackpackServerCmd(uint cmd, ulong id, List<uint> p3, List<string> p4)"""
    # 装备三功能（35/36 熟練度訓練、97/98 装備強化、99/100 装備錬成）——
    # 全在 equip.py（2026-10-17 实装；协议实锤见其 docstring）。
    import equip as _EQ
    if _EQ.handle_backpack(conn, u32, u64, s32, strs):
        return
    if u32[0][0] == 81:                 # BackpackReq
        rid = u64[0][0] if u64 and u64[0] else 0
        # uint32[1] = [errno, flag]；string 桶两个元素：背包 JSON + 容量信息
        # 背包 JSON = 真实物品（items.py；商店购买/发放都进这里）
        import items as IT
        body = IT.sync_json(conn)
        info = backpack_info_json(conn)
        # 2026-10-12 深夜9②（用户："上不去游戏了"）：**分包发送**。客户端
        # HandleBackpackRply（反编译 L315281）：对同一 RPC id 把 strargs[0]
        # 逐包 Append 进 _package_strarg[id]，intargs[1]!=1 就 return 等下一
        # 包，==1 才拼装解析——原版就是用多个 82 包发大背包的。一包塞完会
        # 超 16 位长度域（65535）：长度截断+校验和错位→客户端 RC4 流永久
        # 错乱→"PlayerBackpack still in syncing" 卡登录（实机实锤）。
        # 按**字符**切（UTF-8 多字节符不能拆到两包里）。
        CHUNK = 50000
        n = max(1, (len(body) + CHUNK - 1) // CHUNK)
        for i in range(n):
            last = 1 if i == n - 1 else 0
            conn.push(R.C_BACKPACK, uint32=[[82], [0, last]], uint64=[[rid]],
                      strings=[[body[i * CHUNK:(i + 1) * CHUNK], info]])
        if n > 1:
            import game_server as _GSB
            _GSB.log("> [背包] 同步分包 %s 包（共 %s 字节）" % (n, len(body)))
    elif u32[0][0] == 3:                # SellReq（物品卖却）
        # 2026-10-12 深夜8（用户："贩卖物品点击卖却没反应"）：没处理 → 卖却面板
        # 锁死。客户端 SendSellReq(bpType, slot, itemId, amount)（intargs 原样
        # = [BackpackType, slot, iid, amount]）等 SellRply=4
        # （HandleSellItem → 事件 5 解锁；⚠️ RT 要求 u64+strings 桶）。
        # 获得 = _sell 米拉 + _sellCost（cost 行，石英→セピスパウダーⅠ×2）。
        ridS = u64[0][0] if u64 and u64[0] else 0
        argsS = u32[1] if len(u32) > 1 and u32[1] else []
        import items as IT_S
        sold = IT_S.sell(conn, argsS)
        if sold:
            import quests as _QS
            _QS.persist(conn)
        conn.push(R.C_BACKPACK, uint32=[[4], [0 if sold else 1]],
                  uint64=[[ridS]], strings=[[]])
        import game_server as _GSS
        _GSS.log("%s [背包] 卖却 %s" % (">" if sold else "!",
                                        [int(x) for x in argsS]))
    elif u32[0][0] == 25:               # ExchangeReq（リュック⇄倉庫移动）
        # 2026-10-12 深夜7（用户："リュック里的道具转移不到仓库"）：没处理 →
        # 客户端 _waitForExchangeReply 一直锁着（"点了没反应"）。
        # 客户端 SendExchangeReq(fromBp, toBp, slot, amount)（BackpackType）
        # 等 ExchangeRply=26：intargs[0]=errno + u64 回显 AsyncOp id；
        # HandleExchangeItem 只派发事件 9 解锁。列表/计数刷新靠 items.exchange
        # 里推的 145（带 backpack_info）。⚠️ 先推 145 数据再回 26 解锁。
        rid2 = u64[0][0] if u64 and u64[0] else 0
        args = u32[1] if len(u32) > 1 else []
        import items as IT2
        moved = IT2.exchange(conn,
                             args[0] if len(args) > 0 else 0,
                             args[1] if len(args) > 1 else 0,
                             args[2] if len(args) > 2 else 0,
                             args[3] if len(args) > 3 else 0)
        # ⚠️ strings 桶必须带上（Backpack RT build 无条件 pop_string_array；
        # 缺桶 = 整包被客户端丢弃 → _waitForExchangeReply 永远锁着 →
        # "第二次开始点按钮没反应、重开面板才行"（2026-10-12 深夜8 实机实锤）。
        conn.push(R.C_BACKPACK, uint32=[[26], [0 if moved else 1]],
                  uint64=[[rid2]], strings=[[]])
        import game_server as _GSE
        _GSE.log("%s [背包] Exchange %s" % (">" if moved else "!",
                                            [int(x) for x in args]))
    elif u32[0][0] == 27:               # IdentifyReq（鉴定未鉴定袋 全部）
        # IdentifyRply=28（PlayerBackpack.HandleIdentify 反编译）：
        #   intargs = [主errno, 鉴定errno] —— **两个都必须是 0**（它读 [1]
        #   作为 errno，非 0 直接 Log.Error 返回）；errno==0 且 json 解出来后
        #   派发事件 8 -> PanelIdentify.CbOnIdentifyDone 收结果。
        #   strings[0] = IdentifyDatas json：{"identify": {"item": {...},
        #   "currency": {...}, "role": {...}}}——三个键**必须都在**（LuaTable
        #   Converter 只在键出现时建字典，缺了就是 null 解引用）。
        rid = u64[0][0] if u64 and u64[0] else 0
        import rewards as RW
        payload, lines = RW.identify_all(conn)
        if payload is None:
            payload = {"identify": {"item": {}, "currency": {},
                                    "role": {}}}
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        conn.push(R.C_BACKPACK, uint32=[[28], [0, 0]], uint64=[[rid]],
                  strings=[[body]])
        GS_LOG = None
        try:
            import game_server as GS
            GS_LOG = GS.log
        except Exception:
            pass
        if GS_LOG:
            if lines:
                GS_LOG("> [鉴定] 全部鉴定：")
                for ln in lines:
                    GS_LOG(ln)
            else:
                GS_LOG("> [鉴定] 未鉴定袋是空的")


# 第二个字符串进 PlayerBackpack.SetBackpackInfo()，格式是**二维数组**：
#   下标 i  →  BackpackType(i+1)，每项 = [capacity, quantity, buyCapacityLimit, buyCapacity]
# BackpackType：1=Dungeon, 2=Storage, 3=Quest, 4=Accessory, 5=Quartz,
#               6=Remains, 7=Soul, 8=StarStone
#
# ⚠️ 少了第 6 项（Remains）会出大事：PanelTitleList.UpdateRemains() 直接
#    BackpackInfo[6].quantity —— KeyNotFoundException。而那个面板是在
#    ScenePanelCtrl.OpenScenePanels() 里打开的，正好位于场景切换协程
#    DoSwitch → WaitLoading → EnableSubScene 的调用链上，
#    异常一路冒出去把 WaitLoading 打断，**加载界面就永远关不掉了**。
# 每项 = [capacity, quantity, buyCapacityLimit, buyCapacity]；下标 i → 类型 (i+1)：
# 2026-10-12 深夜7 修（用户："仓库里没东西却显示 14/100，リュック里有东西
# 却显示 0/100"）：这个数组的**索引键是 BackpackType**（1=Dungeon リュック、
# 2=Storage 倉庫、3=Quest、4=Accessory、5=Quartz、6=Remains、7=Soul、
# 8=StarStone）——实锤：PanelItemList 把 BackpackInfo[1] 当 _backpackCapacity、
# [2] 当 _storageCapacity（L252634/252642），[6] 未鉴定（L295566），
# 而 SetBackpackInfo 是 obj[i] → 键 i+1。**物品记录的 bp 字段却是
# ClientBackpackType**（2=リュック 3..5=倉庫 6=未鉴定 8=石英 9=灵魂 16=星石）
# ——两套编号必须换算；之前把 cbp 当索引直接查 → 数量错位（リュック的 14 记到
# 「倉庫」栏头上、リュック显示 0）。
_CBP2BP = {1: 3, 2: 1, 3: 2, 4: 2, 5: 2, 6: 6, 7: 4, 8: 5, 9: 7, 16: 8}
# BackpackType 顺序容量：1 リュック100 / 2 倉庫500 / 3 Quest100 / 4 饰品100 /
# 5 石英100 / 6 鉴定袋200 / 7 灵魂100 / 8 星石100（尾部补 8 位防越界查）。
_BACKPACK_CAPS = (100, 500, 100, 100, 100, 200, 100, 100,
                  100, 100, 100, 100, 100, 100, 100, 100)


def backpack_info_json(conn):
    """背包容量信息串（SetBackpackInfo 用）。

    quantity = 该 BackpackType 已用槽位数（物品 bp=ClientBackpackType → 换算
    成 BackpackType）；145 背包变更推送也带它 —— 捡到/用掉/转移计数立刻刷新。
    """
    used = {}
    for rec in (conn.state.get("items") or {}).values():
        bp = _CBP2BP.get(int(rec.get("bp") or 2), 1)
        used[bp] = used.get(bp, 0) + 1
    arr = [[cap, int(used.get(i + 1, 0)), 0, 0]
           for i, cap in enumerate(_BACKPACK_CAPS)]
    return json.dumps(arr, ensure_ascii=False, separators=(",", ":"))


# 兼容旧调用（没有 conn 的场景/旧测试）：quantity 全 0 的静态版
_BACKPACK_INFO = json.dumps(
    [[cap, 0, 0, 0] for cap in _BACKPACK_CAPS],
    ensure_ascii=False, separators=(",", ":"))

_SHOP_META = None
_SHOP_META_MTIME = None


def _shop_meta():
    """shop_meta.json（build_shop_meta.py / 商店工具生成）：行 -> 商品/花费。

    2026-10-21：改为按 mtime 热载入——抽卡工具「城镇商店」应用补丁后
    立即生效，不需要重启服务器。
    """
    global _SHOP_META, _SHOP_META_MTIME
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "shop_meta.json")
    try:
        mt = os.path.getmtime(path)
    except OSError:
        return _SHOP_META or {}
    if _SHOP_META is not None and _SHOP_META_MTIME == mt:
        return _SHOP_META
    try:
        with open(path, encoding="utf-8") as f:
            _SHOP_META = json.load(f)
    except (OSError, ValueError):
        _SHOP_META = {}
    _SHOP_META_MTIME = mt
    return _SHOP_META


def h_challenge(conn, u32, u64, s32, strs):
    """PlayerChallengeServerCmd —— レイドバトル（challenge.py，2026-10-17 实装）。
    cmd 272 sync → 784 + 排行榜；528 fight → StartBattle(type=2)；529 reward_get。"""
    import challenge as _CH
    _CH.handle(conn, u32, u64, s32, strs)


def h_conquering(conn, u32, u64, s32, strs):
    """PlayerConqueringServerCmd(uint cmd, ulong id, List<uint> p3, List<string> p4)

    レイドボス討伐（2026-10-17 实装基础版，见 conquering.py）：Sync(1)/NewRound(2)
    回 ConqueringSyncData（分包）；BattleStart(3) 开 type=3 战斗；结算推 20/24。
    """
    import conquering as _CQ
    _CQ.handle(conn, u32, u64, s32, strs)


# CurrencyType：Cash=1, Cash_Real=2, Mira=16, 七曜石=32..38, Friendship=48
def _currency_payload():
    # 兼容旧调用：真实实现搬到 currency.py（带存档/扣减/Update 推送）
    import currency as C

    class _Stub(object):
        state = {}

    return C.payload(_Stub)


def h_currency(conn, u32, u64, s32, strs):
    """PlayerCurrencyServerCmd(uint cmd)"""
    if u32[0][0] == 256:                # Sync
        import currency as C
        conn.push(R.C_CURRENCY, uint32=[[512]], sint32=[[]],
                  strings=[[C.payload(conn)]])


def h_energy(conn, u32, u64, s32, strs):
    """PlayerEnergyServerCmd(uint cmd=256 Sync)
    EnergyType：Action=1, Arena=16, Arena_Re=17, EventAP=256, EndlessTower=4096
    值/扣减全在 energy.py（训练关 Execute 扣 Action）。"""
    if u32[0][0] == 256:                # Sync
        import energy as E
        conn.push(R.C_ENERGY, uint32=[[512], []],
                  strings=[[E.sync_payload(conn)]])


def h_training_event(conn, u32, u64, s32, strs):
    """S_TRAINING_EVENT —— 快速战斗「战斗训练」（QuickBattle）的同步/开战。

    客户端打开面板先 Sync(1)，不回就**一直转圈**（用户报的问题）；
    选关出战后 Execute(2)，服务器回 18 并推该关的战斗。细节见 training.py。"""
    import training as T
    T.handle(conn, u32, u64, s32, strs)


def h_trigger(conn, u32, u64, s32, strs):
    """PlayerTriggerServerCmd(uint cmd=256, List<uint> [triggerId])

    客户端剧情/事件点/条件达成时发这个上报"我触发了触发器 X"。
    **服务器侧动作在这里执行**（终版触发器行里 _aQuest*/_aRole*/_aLevelXp*/
    _aGiftbox* 等状态类动作）；表现类（AVG/面板/进本）客户端收到 [1, tid]
    事件后自己读 design 行执行。
    应答 TriggerRpcClientCmd.Trigger = 0x200 = 512：
        uint32[0] = [1]          成功标志（Convert.ToBoolean → true）
        uint32[1] = [1, triggerId]   [0]=flag, [1]=id（必须原样回显）
    收到后 AvgPlayerCtrl.CBTriggerEvent 才会走 OnAvgFinish()。
    """
    if u32[0][0] == 256:                # Trigger
        tid = u32[1][0] if len(u32) > 1 and u32[1] else 0
        ok = True
        if tid:
            import design as D
            # 2026-10-20：场景 AVG 的尾触发器（如 29024→59922 DgnEnd）回报时，
            # 立刻清除该任务的"场景播放中"防跳步守卫——否则要等 30s 超时，
            # 玩家点光点会长时间没反应（实机 656 步3）。
            try:
                import quests as _QG
                _QG.clear_scene_guard_for_trigger(conn, tid)
            except Exception:
                pass
            # quest 102 去重：110206（2×100101 -> 窗口 2）已经过窗口就不再执行
            # ——客户端自查与服务器 2s 兜底可能先后到达，ACK [1,tid] 会让
            # 客户端重放 AVG 20142；已完成（completed>=2）时整包作废。
            if tid == 110206:
                try:
                    import quests as _Q
                    if _Q.completed_of(conn, 102) >= 2:
                        ok = False
                except Exception:
                    pass
            # 251 s5→6 衔接（2026-10-13 晚）：s5 点灯场景 AVG 22132 播完后，
            # 客户端按 AVG 内嵌 triggerID 上报 125131（该 trigger 的动作 =
            # 接着播 AVG 29024「これ以上調べる必要はなさそうだな。それじゃ、
            # 街に戻るとするか」+ 结尾 59922 DgnEnd）。DgnEnd 的官方回城链路
            # 只在副本上下文有落点（城镇里放 = 玩家归属不明，见 design 的
            # DgnEnd 段），所以这里拦截：ACK 置 0（客户端不播 29024），把
            # 251 直接推进 s5→6（125135）——玩家自己走回王都向トム报告
            # （步 6 文本就是"報告しよう！"）。
            # ⚠️ 晚六修（2026-10-13 晚）：不再拦截——ACK 保持 1（客户端正常播 29024
            # 「それじゃ、街に戻るとするか」）。实机实测：客户端在 s5 这一步**根本
            # 不会上报 125131**（其自查 C3 s6 在 s5 时点不过）——推进由 quests 的
            # between-5 重按路径负责（那里会主动 fire_scene(125131) 播 29024，
            # 尾 59922 由 design 的 DgnEnd 分支处理成"送回王都"）。
            if tid == 125131:
                try:
                    import quests as _Q2
                    if (_Q2.started(conn, 251) and not _Q2.done(conn, 251)
                            and _Q2.completed_of(conn, 251) == 5
                            and not _Q2.pending_of(conn, 251)):
                        D.exec_trigger(conn, 125135, fired_by="client")
                        try:
                            import game_server as GS
                            GS.log("> [任务 251] s5 场景收尾（125131）-> 推 125135"
                                   "（步 5→6）")
                        except Exception:
                            pass
                except Exception:
                    pass
            # 201 出航确认链的"搭乘"尾触发（2026-10-13 晩五修，用户："点击
            # [出航]应该弹出'是否去利贝尔'的弹窗"）：52107 现在先弹确认
            # （5003 → AVG 29015「リーベル王国…チケットは…出発しますか？」→
            # 「飛行船に搭乗」→ AVG 29016「リーベル王国に向けて出発するぞ！」
            # → 上报本触发 20012）。确认乘坐后才播"乗船→到达"剧情 120132
            # （AVG 10025）；AVG 尾 120133 负责步 4→5 + 送王都（design 特判）。
            if tid == 20012:
                try:
                    import quests as _Q6
                    if (_Q6.started(conn, 201) and not _Q6.done(conn, 201)
                            and _Q6.completed_of(conn, 201) == 4
                            and not _Q6.pending_of(conn, 201)):
                        import time as _t
                        ts = conn.state.setdefault("scene_fire_ts", {})
                        if _t.time() - float(ts.get("120132") or 0) >= 30.0:
                            ts["120132"] = _t.time()
                            # 记账：AVG 10025 即将播出（防 set_step(5) 的
                            # _fire_done_scene_without_plate(4) 把它二连播）
                            conn.state.setdefault("fired_interact_triggers",
                                                  []).append(120132)
                            _Q6.persist(conn)
                            D.fire_scene(conn, 120132)
                            try:
                                import game_server as GS
                                GS.log("> [出航] 20012（乘船确认）-> 播到达剧情"
                                       "(120132/AVG 10025)；尾 120133 送王都")
                            except Exception:
                                pass
                except Exception:
                    pass
            if ok:
                D.exec_trigger(conn, tid, fired_by="client")
            # ★ 链播去重（quest 103 重复剧情实机定位）：AVG 播完 → 客户端上报
            #   内嵌推进触发器 → ACK [1,tid] 会让客户端**执行该触发器的动作**
            #   （含自带的 _aAvgId）。若这个 AVG 正好是"下一步完成时要播的
            #   场景"（如 110327 的 AVG 10007 == 第 2 步场景 110328），剧情会
            #   播两遍。这种情况 ACK 用 flag=0：客户端只收尾当前 AVG，动作不
            #   执行；场景留到该步完成时服务器推 S_n 播 —— 每段剧情只播一次。
            if ok and D.chain_replays_next_scene(tid):
                ok = False
                try:
                    import game_server as GS
                    GS.log("> [trigger %s] 链播去重：其 AVG 与下一步完成场景相同，"
                           "ACK 置 0（场景留到该步完成时播）" % tid)
                except Exception:
                    pass
        conn.push(R.C_TRIGGER, uint32=[[512], [1 if ok else 0, tid]])


def _quest_push(conn, cmd, qid):
    """把任务状态推给客户端（服务器主动下发，不经过客户端的 257/258/259）。

    回包和客户端请求时用的是同一套客户指令（513 Start / 514 Complete / 516 Abort），
    客户端 PlayerQuest.OnClientCmdReceived 只读 intargs[0] = 任务 id。
    """
    conn.push(R.C_QUEST, uint32=[[cmd], [qid]], strings=[[]])


def push_quest_start(conn, qid):
    conn.state.setdefault("quests", {})[str(qid)] = {
        "id": qid, "status": 3,          # QuestStatus.Pending
        "completed_step": 0, "pending_step": 1, "pending_step_data": {},
    }
    _quest_push(conn, 513, qid)


def push_quest_complete(conn, qid):
    q = conn.state.setdefault("quests", {}).setdefault(str(qid), {"id": qid})
    q["status"] = 4                      # Completed
    _quest_push(conn, 514, qid)


def push_quest_abort(conn, qid):
    conn.state.setdefault("quests", {}).pop(str(qid), None)
    _quest_push(conn, 516, qid)
    # 2026-10-19：GM abort 也要落盘，否则重启后任务又从 save_state.json 回来。
    try:
        import quests as _q
        _q.persist(conn)
    except Exception:
        pass


def h_dungeon(conn, u32, u64, s32, strs):
    """PlayerDungeonServerCmd(int cmd, List<int> p2, List<string> p3)

    ★ 这个模块的参数**全在 sint32 桶**里（字段 15），一个 uint32 桶都没有：
        s32[0] = [cmd]
        s32[1] = 参数数组
    所以 titan.py 必须对字段 15 做 zigzag 还原，否则这里的数值全是两倍。

    回 GetInstanceList(6) 用 REPLY_LIST(262)。这一步是**加载界面的关门钥匙**：
    SubSceneDistrict.CBDistrictInit → GetDungeonIntanceList → RPC →
    OnReceiveInstanceList → LaunchScene() → ProgressRecoder.Done()。
    服务器不回，加载界面就永远关不掉。

    具体实现在 servers/dungeon.py —— 那里还处理 EnterGame(0)，
    那是"下一个主线进不去"的直接原因（详见该文件的注释）。
    """
    import dungeon as D
    D.handler(conn, s32, strs)


def h_battle(conn, u32, u64, s32, strs):
    """PlayerBattleServerCmd(uint cmd, List<int> p2, List<string> p3)

    BattleRpcServerCmd：101 Attack / 102 Retreat / 103 Spell / 104 Move /
    105 Wait / 106 Use / 107 EndReward / 108 SBreak / 109 StartTurn /
    110 Continue / 111 RequestAction / 112 Change / 113 SkillPolling /
    114 OpeningSkill / 115 RolesHpRecord / 116 ResetCheckpoint /
    117 StartBattle / 118 ForceRetreat

    战斗是"客户端先问 -> 服务器才答"，四个入口：

        114 OpeningSkill  -> 回 211(空)  → 把 StartStatusState 放行
        109 StartTurn     -> 回 211(空)  → 把 ATBonusState 推到 SituationJudgeState
        111 RequestAction -> 203+225+226 推一个单位的动作（这是唯一会推进时间轴的通道）
        107 EndReward     -> 回 209      → 奖励界面收尾
        115 RolesHpRecord -> 不回，只记服务器账本（每行长度 = 战斗单位总数）

    为什么 211 只能当握手、动作必须走 203/225/226，见 battle.push_action 的注释。
    """
    import battle as B

    cmd = u32[0][0] if u32 and u32[0] else None

    # ⚠️ battle 通道的参数在 **s32[0]**（整个 sint32 桶就是参数数组），
    # 不像 dungeon 那样 s32[0]=[cmd]、s32[1]=参数。写成 s32[1] 的话
    # len(s32)>1 永远为假 -> 传空列表 -> on_player_move 直接静默 return，
    # 表现就是"点了移动服务器毫无反应"（排查了很久）。
    if cmd == 101:                      # Attack：玩家手动出招（手动战斗）
        B.on_player_attack(conn, strs[0] if strs else [])
    elif cmd == 103:                    # Spell：玩家放アーツ
        B.on_player_spell(conn, s32[0] if s32 else [], strs)
    elif cmd == 104:                    # Move：玩家选移动
        B.on_player_move(conn, s32[0] if s32 else [])
    elif cmd == 105:                    # Wait：玩家选待机
        B.on_player_wait(conn, s32[0] if s32 else [])
    elif cmd == 106:                    # Use：战斗中用道具（回 203+225+226 演出）
        # intargs=[slotId,itemId] 在 s32[0]（同 103/104/105）；
        # strs 的**内层列表**（攻击者/目标/点 三个 JSON 串）——与 101 同约定
        B.on_player_use(conn, s32[0] if s32 else [],
                        strs[0] if strs else [])
    elif cmd == 109:                    # AT 奖励阶段：客户端问"这一手怎么打"
        B.on_start_turn_request(conn)
    elif cmd == 108:                    # SBreak：放 S 技 —— 回 210 [1] 放行
        B.on_sbreak(conn)
    elif cmd == 110:                    # Continue：战斗不能后选コンティニュー
        # 110 [1, costType] → 回 212（复活演出 + SyncTimeline）。
        # 不处理 = 客户端 GameLoseState 的 RPCContinue 永远等不到 event 11。
        B.on_continue(conn, s32[0] if s32 else [])
    elif cmd == 112:                    # Change：入れ替え（替换替补/支援上场）
        # args 在 s32[0]（同 104/105）。不回 222 会在换人那步永久等待。
        B.on_change(conn, s32[0] if s32 else [])
    elif cmd == 111:                    # RequestAction：轮到队首那个单位了
        # s32[0] = [AiMode]（None=0 / Simple=1 / Complex=2）。0 也可能是
        # NerfSituation（麻痹/睡眠等无法行动）发的请求 → 回待機，别自动出手。
        B.on_action_request(conn, s32[0] if s32 else None)
    elif cmd == 114:                    # OpeningSkill —— StartStatusState 发出的开场请求
        # 必须回一条（空的 StartTurn 就行），否则客户端卡在 StartStatusState。
        # 详见 battle.on_battle_ready 的注释。
        conn.state["battle_ready"] = True
        B.on_battle_ready(conn)
    elif cmd == 107:                    # 奖励界面点完了
        B.push_end_reward(conn)
    elif cmd == 115:                    # RolesHpRecord：客户端上报血量记录
        # 形如 "[[879,191,1034,151]]"，一行 = 按下标（= Order）排的血量表。
        # HandleStartBattle 末尾那一包就是**开场满血值**，服务器存下来当基准，
        # 后面算"打死"时就按这个来（见 battle._death_update）。
        try:
            rows = json.loads(strs[0][0]) if strs and strs[0] else []
        except (ValueError, IndexError):
            rows = []
        if rows:
            # 最后一行才是当前状态（_rolesHpRecord 是累积的，每次发送后清空）。
            _old_hp = conn.state.get("role_hp")
            conn.state["role_hp"] = rows[-1]
            # wa148：客户端上报的血量变化也写战斗日志——爆雷符系 case 1078
            # （DamageByCasterAttr）的延迟固定伤害是**客户端自己结算**的，
            # 服务器只在 115 里看到 HP 归零（用户实报"黎恩某回合后直接战斗不能"）。
            try:
                import battle_log as _BLOG
                if isinstance(_old_hp, list):
                    for _i, (_a, _b) in enumerate(zip(_old_hp, rows[-1])):
                        try:
                            _a, _b = int(_a or 0), int(_b or 0)
                        except (TypeError, ValueError):
                            continue
                        if _a != _b:
                            _BLOG.system(
                                conn,
                                "%s（Order%d）客户端血量同步：%d → %d（%+d）"
                                % (B._battle_name(conn, _i), _i,
                                   _a, _b, _b - _a))
            except Exception:
                pass
            # ⑮⁸ 评价系统：副本内的"战斗不能"记录——下标 0-3 = 先发四人，
            # 任何一人血 ≤0 都算（玩家考据："戦闘不能は一度でも出すとSは
            # 取れなくなる"）。只在副本里记（dungeon_instance 在）。
            if conn.state.get("dungeon_instance"):
                try:
                    last = [int(v or 0) for v in rows[-1]]
                    # ③⁷⁹f（2026-10-17 用户："我这次没有人战斗不能，结算还是A"）：
                    # 115 的血量行 = [先发…, 替补…, 敌人…]（下标=Order）。旧实现
                    # 查 last[:4]——队伍不足 4 人时会把**敌人**算进来：2 人队
                    # Order2=敌人，被打死 HP=0 → 误记"战斗不能"，评价永远 A。
                    # 实机日志 hp=[29801,306,0]（前两个是我方，0 是怪）实锤。
                    # 只查我方上场角色 0..先发数-1。
                    try:
                        n_pl = len(B.player_starter_roles(conn))
                    except Exception:
                        n_pl = 4
                    n_pl = max(1, min(4, n_pl))
                    if any(v <= 0 for v in last[:n_pl]) \
                            and not conn.state.get("dungeon_ko"):
                        conn.state["dungeon_ko"] = 1
                        import game_server as GS2
                        GS2.log("> [评价] 战斗不能记录（Boss评价条件之一失败）:"
                                " hp=%s 我方Order=0-%s" % (last[:8], n_pl - 1))
                except (TypeError, ValueError):
                    pass
            # 逐值累计"见过的最大 HP"（role_hp_max）——副本回复魔法的上限参考：
            # 客户端 MaxHp 含装备/石英加成，服务器算不出精确值，用历史最大值
            # 近似（满血时回复不会溢出）。2026-10-11 加（回复魔法实装）。
            mx = conn.state.get("role_hp_max")
            if not isinstance(mx, list):
                mx = []
            for r in rows:
                for i2, v in enumerate(r):
                    v = int(v or 0)
                    if i2 >= len(mx):
                        mx.append(v)
                    elif v > mx[i2]:
                        mx[i2] = v
            conn.state["role_hp_max"] = mx
            if "role_hp_initial" not in conn.state:
                conn.state["role_hp_initial"] = rows[0]
                import game_server as GS
                GS.log(f"> 记录开战血量 role_hp={rows[0]}（下标 = Order）")
                # 2026-10-17 公会设施属性：开场 115 = 客户端真实上限（含装备），
                # 在这里应用 HP% / EP+（224 AttrUpdate 改客户端绝对值）。
                try:
                    B.apply_guild_battle_bonus(conn)
                except Exception:
                    pass


def h_star_plate(conn, u32, u64, s32, strs):
    """PlayerStarPlateServerCmd —— 星盘（メディカルクォーツ）LINE 组选择/开放。

    ③⁷⁹i：客户端此前完全没有 StarPlate 数据（服务器未实现），星盘面板
    GetStarPlateData=NRE、卡在星石强化页（TestTestName 占位）。数据同步见
    starplate.py（登录 orbment Sync 时推全部角色）。这里处理两个上行：
      cmd1 changeChooseSlotSkillGroup：选择 LINE 组
      cmd2 openSlotSkillGroup：开放 LINE 组
    处理完重推 cmd1 全量 json（客户端不等专用回包）。
    """
    import starplate as _SP
    _SP.handle(conn, u32, u64, s32, strs)


def h_endless_tower(conn, u32, u64, s32, strs):
    """PlayerEndlessTowerServerCmd —— 无限之塔（2026-10-21）。

    上行 cmd 在 sint32[0]，参数 sint32[1]：
      cmd1 StartStage [towerId, wipeOut]
      cmd2 Sync       []
      cmd3 BuyKey     [towerId, count, wipeOut]
    详见 endless_tower.py / 客户端 PlayerEndlessTower L325218。
    """
    import endless_tower as _ET
    _ET.handle(conn, u32, u64, s32, strs)


def h_star_stone(conn, u32, u64, s32, strs):
    """PlayerStarStoneServerCmd —— 星石镶嵌/取下/强化（③⁸¹）。

    cmd1 insertStarStone  intargs=[roleGroupId, socketNum]
                          strings=[roleUid, stoneUid]
    cmd2 takeOutStarStone intargs=[socketNum] strings=[stoneUid]
    cmd3 strengthen       intargs=[count] strings=[牺牲uid..., 目标uid]
    客户端不等专用回包：处理完推 C_STAR_STONE（cmd1 更新 / cmd2 移除）+
    C_STAR_PLATE 全量（星盘槽显示/属性合计）。
    """
    import starstone as _SS
    _SS.handle(conn, u32, u64, s32, strs)


HANDLERS = {
    R.S_SESSION: h_session,
    R.S_SHOP: h_shop,
    R.S_FRIEND: h_friend,
    R.S_MAIL: h_mail,
    R.S_LOGIN_BONUS: h_login_bonus,
    R.S_EVENT_DUNGEON: h_event_dungeon,
    R.S_NOTIFICATION: h_notification,
    R.S_CHATROOM: h_chatroom,
    R.S_MONSTER_BOOK: h_monster_book,
    R.S_ORBMENT: h_orbment,
    R.S_QUEST: h_quest,
    R.S_ROLE: h_role,
    R.S_STATUS: h_status,
    R.S_EXPLORATION: h_exploration,
    R.S_EXPEDITION: h_expedition,
    R.S_GACHA: h_gacha,
    R.S_ROLE_SHOP: h_role_shop,
    R.S_GENERAL: h_general,
    R.S_GUILD: h_guild,
    R.S_LEVEL: h_level,
    R.S_ACHIEVEMENT: h_achievement,
    R.S_AIRSHIP: h_airship,
    R.S_ARENA: h_arena,
    R.S_BACKPACK: h_backpack,
    R.S_REFEREE: h_referee,
    R.S_CONQUERING: h_conquering,
    R.S_CHALLENGE: h_challenge,
    R.S_CURRENCY: h_currency,
    R.S_ENERGY: h_energy,
    R.S_TRIGGER: h_trigger,
    R.S_DUNGEON: h_dungeon,
    R.S_BATTLE: h_battle,
    R.S_TRAINING_EVENT: h_training_event,
    R.S_STAR_PLATE: h_star_plate,
    R.S_STAR_STONE: h_star_stone,
    R.S_ENDLESS_TOWER: h_endless_tower,
}
