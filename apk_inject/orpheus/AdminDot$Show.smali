# 把圆点的子窗口显示出来：主窗口还没挂上（getWindowToken() 为 null，刚回到前台时可能这样）就 200 毫秒后再试，
# 否则 showAtLocation 会抛 BadTokenException 把游戏带崩。
# 界面很快又回到前台一次时 attach 会再建一个弹窗、再排一个 Show：只显示现在登记的那个，旧的直接作废（否则多出一个去不掉的圆点）。
# run(): if (popup != AdminDot.popup) return;
#        if (decor.getWindowToken() == null) { decor.postDelayed(this, 200); return; }
#        if (!popup.isShowing()) popup.showAtLocation(decor, Gravity.TOP | Gravity.LEFT, x, y);
.class final Lorpheus/AdminDot$Show;
.super Ljava/lang/Object;
.source "AdminDot.smali"

.implements Ljava/lang/Runnable;


.field final popup:Landroid/widget/PopupWindow;

.field final decor:Landroid/view/View;

.field final x:I

.field final y:I


.method constructor <init>(Landroid/widget/PopupWindow;Landroid/view/View;II)V
    .registers 5
    invoke-direct {p0}, Ljava/lang/Object;-><init>()V
    iput-object p1, p0, Lorpheus/AdminDot$Show;->popup:Landroid/widget/PopupWindow;
    iput-object p2, p0, Lorpheus/AdminDot$Show;->decor:Landroid/view/View;
    iput p3, p0, Lorpheus/AdminDot$Show;->x:I
    iput p4, p0, Lorpheus/AdminDot$Show;->y:I
    return-void
.end method


.method public run()V
    .registers 7
    sget-object v0, Lorpheus/AdminDot;->popup:Landroid/widget/PopupWindow;
    iget-object v1, p0, Lorpheus/AdminDot$Show;->popup:Landroid/widget/PopupWindow;
    if-ne v0, v1, :done
    iget-object v0, p0, Lorpheus/AdminDot$Show;->decor:Landroid/view/View;
    invoke-virtual {v0}, Landroid/view/View;->getWindowToken()Landroid/os/IBinder;
    move-result-object v1
    if-nez v1, :ready
    const-wide/16 v1, 0xc8
    invoke-virtual {v0, p0, v1, v2}, Landroid/view/View;->postDelayed(Ljava/lang/Runnable;J)Z
    return-void

    :ready
    iget-object v1, p0, Lorpheus/AdminDot$Show;->popup:Landroid/widget/PopupWindow;
    invoke-virtual {v1}, Landroid/widget/PopupWindow;->isShowing()Z
    move-result v2
    if-nez v2, :done
    const/16 v2, 0x33
    iget v3, p0, Lorpheus/AdminDot$Show;->x:I
    iget v4, p0, Lorpheus/AdminDot$Show;->y:I
    invoke-virtual {v1, v0, v2, v3, v4}, Landroid/widget/PopupWindow;->showAtLocation(Landroid/view/View;III)V

    :done
    return-void
.end method
