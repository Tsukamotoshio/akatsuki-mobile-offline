# Activity 生命周期回调：回到前台时 AdminDot.attach(activity)（只认游戏主界面，已有圆点就提到最上层）。其余回调不用。
.class final Lorpheus/AdminDot$Hook;
.super Ljava/lang/Object;
.source "AdminDot.smali"

.implements Landroid/app/Application$ActivityLifecycleCallbacks;


.method constructor <init>()V
    .registers 1
    invoke-direct {p0}, Ljava/lang/Object;-><init>()V
    return-void
.end method

.method public onActivityResumed(Landroid/app/Activity;)V
    .registers 2
    invoke-static {p1}, Lorpheus/AdminDot;->attach(Landroid/app/Activity;)V
    return-void
.end method

.method public onActivityCreated(Landroid/app/Activity;Landroid/os/Bundle;)V
    .registers 3
    return-void
.end method

.method public onActivityStarted(Landroid/app/Activity;)V
    .registers 2
    return-void
.end method

.method public onActivityPaused(Landroid/app/Activity;)V
    .registers 2
    return-void
.end method

.method public onActivityStopped(Landroid/app/Activity;)V
    .registers 2
    return-void
.end method

.method public onActivitySaveInstanceState(Landroid/app/Activity;Landroid/os/Bundle;)V
    .registers 3
    return-void
.end method

.method public onActivityDestroyed(Landroid/app/Activity;)V
    .registers 2
    return-void
.end method
