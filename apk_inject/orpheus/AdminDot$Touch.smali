# 圆点的触摸：按下记位置；移动超过 20 像素算拖动，圆点的子窗口跟着手指走（popup.update，超出屏幕的部分系统会夹回来）；
# 抬起时没拖动过就算点击，打开管理页小窗（AdminDot.open）。圆点的触摸都吃掉（返回 true），不会漏给下面的游戏画面。
# x、y 是子窗口现在的位置（左上角，屏幕像素）。
.class final Lorpheus/AdminDot$Touch;
.super Ljava/lang/Object;
.source "AdminDot.smali"

.implements Landroid/view/View$OnTouchListener;


.field final activity:Landroid/app/Activity;

.field final popup:Landroid/widget/PopupWindow;

.field x:I

.field y:I

.field downX:F

.field downY:F

.field startX:I

.field startY:I

.field moved:Z


.method constructor <init>(Landroid/app/Activity;Landroid/widget/PopupWindow;)V
    .registers 3
    invoke-direct {p0}, Ljava/lang/Object;-><init>()V
    iput-object p1, p0, Lorpheus/AdminDot$Touch;->activity:Landroid/app/Activity;
    iput-object p2, p0, Lorpheus/AdminDot$Touch;->popup:Landroid/widget/PopupWindow;
    return-void
.end method


.method public onTouch(Landroid/view/View;Landroid/view/MotionEvent;)Z
    .registers 10

    invoke-virtual {p2}, Landroid/view/MotionEvent;->getActionMasked()I
    move-result v0
    if-nez v0, :not_down
    # 按下（ACTION_DOWN 0）
    invoke-virtual {p2}, Landroid/view/MotionEvent;->getRawX()F
    move-result v1
    iput v1, p0, Lorpheus/AdminDot$Touch;->downX:F
    invoke-virtual {p2}, Landroid/view/MotionEvent;->getRawY()F
    move-result v1
    iput v1, p0, Lorpheus/AdminDot$Touch;->downY:F
    iget v1, p0, Lorpheus/AdminDot$Touch;->x:I
    iput v1, p0, Lorpheus/AdminDot$Touch;->startX:I
    iget v1, p0, Lorpheus/AdminDot$Touch;->y:I
    iput v1, p0, Lorpheus/AdminDot$Touch;->startY:I
    const/4 v1, 0x0
    iput-boolean v1, p0, Lorpheus/AdminDot$Touch;->moved:Z
    goto :yes

    :not_down
    const/4 v1, 0x2
    if-ne v0, v1, :not_move
    # 移动（ACTION_MOVE 2）：dx、dy 是从按下起的位移
    invoke-virtual {p2}, Landroid/view/MotionEvent;->getRawX()F
    move-result v1
    iget v2, p0, Lorpheus/AdminDot$Touch;->downX:F
    sub-float/2addr v1, v2
    invoke-virtual {p2}, Landroid/view/MotionEvent;->getRawY()F
    move-result v2
    iget v3, p0, Lorpheus/AdminDot$Touch;->downY:F
    sub-float/2addr v2, v3
    iget-boolean v3, p0, Lorpheus/AdminDot$Touch;->moved:Z
    if-nez v3, :drag
    invoke-static {v1}, Ljava/lang/Math;->abs(F)F
    move-result v3
    invoke-static {v2}, Ljava/lang/Math;->abs(F)F
    move-result v4
    add-float/2addr v3, v4
    const/high16 v4, 0x41a00000
    cmpl-float v3, v3, v4
    if-lez v3, :yes
    const/4 v3, 0x1
    iput-boolean v3, p0, Lorpheus/AdminDot$Touch;->moved:Z

    :drag
    # x = startX + (int) dx; y = startY + (int) dy; popup.update(x, y, -1, -1)
    float-to-int v1, v1
    iget v3, p0, Lorpheus/AdminDot$Touch;->startX:I
    add-int/2addr v3, v1
    iput v3, p0, Lorpheus/AdminDot$Touch;->x:I
    float-to-int v2, v2
    iget v4, p0, Lorpheus/AdminDot$Touch;->startY:I
    add-int/2addr v4, v2
    iput v4, p0, Lorpheus/AdminDot$Touch;->y:I
    iget-object v5, p0, Lorpheus/AdminDot$Touch;->popup:Landroid/widget/PopupWindow;
    const/4 v6, -0x1
    invoke-virtual {v5, v3, v4, v6, v6}, Landroid/widget/PopupWindow;->update(IIII)V
    goto :yes

    :not_move
    const/4 v1, 0x1
    if-ne v0, v1, :yes
    # 抬起（ACTION_UP 1）：没拖动过就是点击
    iget-boolean v1, p0, Lorpheus/AdminDot$Touch;->moved:Z
    if-nez v1, :yes
    iget-object v1, p0, Lorpheus/AdminDot$Touch;->activity:Landroid/app/Activity;
    invoke-static {v1}, Lorpheus/AdminDot;->open(Landroid/app/Activity;)V

    :yes
    const/4 v0, 0x1
    return v0
.end method
