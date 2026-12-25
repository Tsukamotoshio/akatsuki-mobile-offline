# 游戏内的管理页入口：画面上一个可拖动的小圆点（蓝底、白边、金色 ★），点一下弹出小窗（WebView）打开管理页（server/admin.py）。
# patch_apk.py 把这个目录放进 APK 的下一个 smali_classesN，在清单里登记成 ContentProvider（应用启动时系统会先建它，不用改游戏自己的代码），
# 并把下面的 @ADMIN_URL@ 换成「从手机 / 模拟器看到的管理页地址」。
# onCreate 注册 Activity 生命周期回调（AdminDot$Hook），游戏主界面（MainActivity）回到前台时显示圆点（已经显示着就不动）。
# 圆点放在自己的子窗口里（PopupWindow），不加进游戏的 DecorView：Unity 的画面是 SurfaceView，加在 DecorView 上的 View
# 关过一次小窗后就不再画出来（实机：还能点，但看不见）。子窗口要等主窗口挂上（有 window token）才能显示，见 AdminDot$Show。
# 拖动和点击见 AdminDot$Touch。手写的 smali（本机没有 Android SDK），对应的 Java 大意写在每个方法前。
.class public Lorpheus/AdminDot;
.super Landroid/content/ContentProvider;
.source "AdminDot.smali"

.field public static final URL:Ljava/lang/String; = "@ADMIN_URL@"

# 正在显示的圆点和它属于哪个界面
.field static popup:Landroid/widget/PopupWindow;

.field static owner:Landroid/app/Activity;


.method public constructor <init>()V
    .registers 1
    invoke-direct {p0}, Landroid/content/ContentProvider;-><init>()V
    return-void
.end method


# ((Application) getContext().getApplicationContext()).registerActivityLifecycleCallbacks(new Hook()); return true;
.method public onCreate()Z
    .registers 3
    invoke-virtual {p0}, Lorpheus/AdminDot;->getContext()Landroid/content/Context;
    move-result-object v0
    invoke-virtual {v0}, Landroid/content/Context;->getApplicationContext()Landroid/content/Context;
    move-result-object v0
    check-cast v0, Landroid/app/Application;
    new-instance v1, Lorpheus/AdminDot$Hook;
    invoke-direct {v1}, Lorpheus/AdminDot$Hook;-><init>()V
    invoke-virtual {v0, v1}, Landroid/app/Application;->registerActivityLifecycleCallbacks(Landroid/app/Application$ActivityLifecycleCallbacks;)V
    const/4 v0, 0x1
    return v0
.end method


# 只是借 ContentProvider 的启动时机，数据接口都不用
.method public query(Landroid/net/Uri;[Ljava/lang/String;Ljava/lang/String;[Ljava/lang/String;Ljava/lang/String;)Landroid/database/Cursor;
    .registers 7
    const/4 v0, 0x0
    return-object v0
.end method

.method public getType(Landroid/net/Uri;)Ljava/lang/String;
    .registers 3
    const/4 v0, 0x0
    return-object v0
.end method

.method public insert(Landroid/net/Uri;Landroid/content/ContentValues;)Landroid/net/Uri;
    .registers 4
    const/4 v0, 0x0
    return-object v0
.end method

.method public delete(Landroid/net/Uri;Ljava/lang/String;[Ljava/lang/String;)I
    .registers 5
    const/4 v0, 0x0
    return v0
.end method

.method public update(Landroid/net/Uri;Landroid/content/ContentValues;Ljava/lang/String;[Ljava/lang/String;)I
    .registers 6
    const/4 v0, 0x0
    return v0
.end method


# if (!"com.userjoy.brcmjp.MainActivity".equals(a.getClass().getName())) return;   // Facebook 登录之类的别的界面不加
# if (popup != null && owner == a && popup.isShowing()) return;
# float d = density; int size = (int) (44 * d);
# GradientDrawable bg = new GradientDrawable(); bg.setShape(OVAL); bg.setColor(0xF02457D6); bg.setStroke((int) (3 * d), 0xFFFFFFFF);
# TextView dot = new TextView(a); dot.setText("★"); dot.setTextSize(DIP, 26); dot.setTextColor(0xFFFFD54A); dot.setGravity(CENTER);
# dot.setIncludeFontPadding(false); dot.setBackground(bg);   // 尺寸用 dp，不跟系统字号变
# PopupWindow pw = new PopupWindow(dot, size, size); pw.setBackgroundDrawable(new ColorDrawable(0));   // 不抢焦点，圆点外的触摸照常给游戏
# Touch t = new Touch(a, pw); t.x = max(widthPixels, heightPixels) - size - (int) (8 * d); t.y = min(widthPixels, heightPixels) * 7 / 10;   // 右边一列图标的下面，可以拖走；刚启动时屏幕可能还是竖的，所以取长边和短边
# dot.setOnTouchListener(t); popup = pw; owner = a;
# View decor = a.getWindow().getDecorView(); decor.post(new Show(pw, decor, t.x, t.y));
.method static attach(Landroid/app/Activity;)V
    .registers 12

    invoke-virtual {p0}, Ljava/lang/Object;->getClass()Ljava/lang/Class;
    move-result-object v0
    invoke-virtual {v0}, Ljava/lang/Class;->getName()Ljava/lang/String;
    move-result-object v0
    const-string v1, "com.userjoy.brcmjp.MainActivity"
    invoke-virtual {v1, v0}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v0
    if-eqz v0, :done

    sget-object v0, Lorpheus/AdminDot;->popup:Landroid/widget/PopupWindow;
    if-eqz v0, :create
    sget-object v1, Lorpheus/AdminDot;->owner:Landroid/app/Activity;
    if-ne v1, p0, :create
    invoke-virtual {v0}, Landroid/widget/PopupWindow;->isShowing()Z
    move-result v1
    if-nez v1, :done

    :create
    invoke-virtual {p0}, Landroid/app/Activity;->getResources()Landroid/content/res/Resources;
    move-result-object v0
    invoke-virtual {v0}, Landroid/content/res/Resources;->getDisplayMetrics()Landroid/util/DisplayMetrics;
    move-result-object v0
    iget v1, v0, Landroid/util/DisplayMetrics;->density:F

    new-instance v2, Landroid/graphics/drawable/GradientDrawable;
    invoke-direct {v2}, Landroid/graphics/drawable/GradientDrawable;-><init>()V
    const/4 v3, 0x1
    invoke-virtual {v2, v3}, Landroid/graphics/drawable/GradientDrawable;->setShape(I)V
    const v3, 0xf02457d6
    invoke-virtual {v2, v3}, Landroid/graphics/drawable/GradientDrawable;->setColor(I)V
    const/high16 v3, 0x40400000
    mul-float/2addr v3, v1
    float-to-int v3, v3
    const/4 v4, -0x1
    invoke-virtual {v2, v3, v4}, Landroid/graphics/drawable/GradientDrawable;->setStroke(II)V

    new-instance v3, Landroid/widget/TextView;
    invoke-direct {v3, p0}, Landroid/widget/TextView;-><init>(Landroid/content/Context;)V
    const-string v4, "\u2605"
    invoke-virtual {v3, v4}, Landroid/widget/TextView;->setText(Ljava/lang/CharSequence;)V
    const/4 v4, 0x1
    const/high16 v5, 0x41d00000
    invoke-virtual {v3, v4, v5}, Landroid/widget/TextView;->setTextSize(IF)V
    const v4, 0xffffd54a
    invoke-virtual {v3, v4}, Landroid/widget/TextView;->setTextColor(I)V
    const/16 v4, 0x11
    invoke-virtual {v3, v4}, Landroid/widget/TextView;->setGravity(I)V
    const/4 v4, 0x0
    invoke-virtual {v3, v4}, Landroid/widget/TextView;->setIncludeFontPadding(Z)V
    invoke-virtual {v3, v2}, Landroid/view/View;->setBackground(Landroid/graphics/drawable/Drawable;)V

    # size
    const/high16 v4, 0x42300000
    mul-float/2addr v4, v1
    float-to-int v4, v4

    new-instance v5, Landroid/widget/PopupWindow;
    invoke-direct {v5, v3, v4, v4}, Landroid/widget/PopupWindow;-><init>(Landroid/view/View;II)V
    new-instance v6, Landroid/graphics/drawable/ColorDrawable;
    const/4 v7, 0x0
    invoke-direct {v6, v7}, Landroid/graphics/drawable/ColorDrawable;-><init>(I)V
    invoke-virtual {v5, v6}, Landroid/widget/PopupWindow;->setBackgroundDrawable(Landroid/graphics/drawable/Drawable;)V

    # t.x = 长边 - size - 8dp；t.y = 短边 * 7 / 10
    new-instance v6, Lorpheus/AdminDot$Touch;
    invoke-direct {v6, p0, v5}, Lorpheus/AdminDot$Touch;-><init>(Landroid/app/Activity;Landroid/widget/PopupWindow;)V
    iget v7, v0, Landroid/util/DisplayMetrics;->widthPixels:I
    iget v8, v0, Landroid/util/DisplayMetrics;->heightPixels:I
    invoke-static {v7, v8}, Ljava/lang/Math;->max(II)I
    move-result v7
    sub-int/2addr v7, v4
    const/high16 v8, 0x41000000
    mul-float/2addr v8, v1
    float-to-int v8, v8
    sub-int/2addr v7, v8
    iput v7, v6, Lorpheus/AdminDot$Touch;->x:I
    iget v8, v0, Landroid/util/DisplayMetrics;->widthPixels:I
    iget v9, v0, Landroid/util/DisplayMetrics;->heightPixels:I
    invoke-static {v8, v9}, Ljava/lang/Math;->min(II)I
    move-result v8
    mul-int/lit8 v8, v8, 0x7
    div-int/lit8 v8, v8, 0xa
    iput v8, v6, Lorpheus/AdminDot$Touch;->y:I
    invoke-virtual {v3, v6}, Landroid/view/View;->setOnTouchListener(Landroid/view/View$OnTouchListener;)V

    sput-object v5, Lorpheus/AdminDot;->popup:Landroid/widget/PopupWindow;
    sput-object p0, Lorpheus/AdminDot;->owner:Landroid/app/Activity;

    invoke-virtual {p0}, Landroid/app/Activity;->getWindow()Landroid/view/Window;
    move-result-object v0
    invoke-virtual {v0}, Landroid/view/Window;->getDecorView()Landroid/view/View;
    move-result-object v0
    new-instance v9, Lorpheus/AdminDot$Show;
    invoke-direct {v9, v5, v0, v7, v8}, Lorpheus/AdminDot$Show;-><init>(Landroid/widget/PopupWindow;Landroid/view/View;II)V
    invoke-virtual {v0, v9}, Landroid/view/View;->post(Ljava/lang/Runnable;)Z

    :done
    return-void
.end method


# Dialog d = new Dialog(a); d.requestWindowFeature(NO_TITLE); d.setCanceledOnTouchOutside(true);
# WebView w = new WebView(a); w.getSettings().setJavaScriptEnabled(true); w.getSettings().setDomStorageEnabled(true);
# w.setWebViewClient(new Links());   // 链接留在小窗里，只有 ?browser 结尾的转到外部浏览器
# w.loadUrl(URL); d.setContentView(w); d.show(); d.getWindow().setLayout(widthPixels * 9 / 10, heightPixels * 9 / 10);
# 关小窗：点小窗外面或按返回键。
.method static open(Landroid/app/Activity;)V
    .registers 8

    new-instance v0, Landroid/app/Dialog;
    invoke-direct {v0, p0}, Landroid/app/Dialog;-><init>(Landroid/content/Context;)V
    const/4 v1, 0x1
    invoke-virtual {v0, v1}, Landroid/app/Dialog;->requestWindowFeature(I)Z
    invoke-virtual {v0, v1}, Landroid/app/Dialog;->setCanceledOnTouchOutside(Z)V

    new-instance v1, Landroid/webkit/WebView;
    invoke-direct {v1, p0}, Landroid/webkit/WebView;-><init>(Landroid/content/Context;)V
    invoke-virtual {v1}, Landroid/webkit/WebView;->getSettings()Landroid/webkit/WebSettings;
    move-result-object v2
    const/4 v3, 0x1
    invoke-virtual {v2, v3}, Landroid/webkit/WebSettings;->setJavaScriptEnabled(Z)V
    invoke-virtual {v2, v3}, Landroid/webkit/WebSettings;->setDomStorageEnabled(Z)V
    new-instance v2, Lorpheus/AdminDot$Links;
    invoke-direct {v2}, Lorpheus/AdminDot$Links;-><init>()V
    invoke-virtual {v1, v2}, Landroid/webkit/WebView;->setWebViewClient(Landroid/webkit/WebViewClient;)V
    sget-object v2, Lorpheus/AdminDot;->URL:Ljava/lang/String;
    invoke-virtual {v1, v2}, Landroid/webkit/WebView;->loadUrl(Ljava/lang/String;)V

    invoke-virtual {v0, v1}, Landroid/app/Dialog;->setContentView(Landroid/view/View;)V
    invoke-virtual {v0}, Landroid/app/Dialog;->show()V

    invoke-virtual {p0}, Landroid/app/Activity;->getResources()Landroid/content/res/Resources;
    move-result-object v2
    invoke-virtual {v2}, Landroid/content/res/Resources;->getDisplayMetrics()Landroid/util/DisplayMetrics;
    move-result-object v2
    iget v3, v2, Landroid/util/DisplayMetrics;->widthPixels:I
    mul-int/lit8 v3, v3, 0x9
    div-int/lit8 v3, v3, 0xa
    iget v4, v2, Landroid/util/DisplayMetrics;->heightPixels:I
    mul-int/lit8 v4, v4, 0x9
    div-int/lit8 v4, v4, 0xa
    invoke-virtual {v0}, Landroid/app/Dialog;->getWindow()Landroid/view/Window;
    move-result-object v5
    invoke-virtual {v5, v3, v4}, Landroid/view/Window;->setLayout(II)V
    return-void
.end method
