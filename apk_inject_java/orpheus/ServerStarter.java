package orpheus;

import android.app.ActivityManager;
import android.app.Application;
import android.content.ComponentName;
import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.database.Cursor;
import android.net.Uri;
import android.os.IBinder;
import android.os.Process;
import android.os.SystemClock;

/** 应用启动时系统最先建 ContentProvider，借这个时机绑定服务器进程，不用改游戏自己的代码。绑定期间服务器进程退出后系统会自动重建它。 */
public class ServerStarter extends ContentProvider implements ServiceConnection {
    @Override
    public boolean onCreate() {
        Context app = getContext().getApplicationContext();
        for (int i = 0; i < 40 && killOld(app); i++) {
            SystemClock.sleep(50);
        }
        app.bindService(new Intent(app, ServerService.class), this, Context.BIND_AUTO_CREATE | Context.BIND_IMPORTANT);
        if (app instanceof Application) {
            ((Application) app).registerActivityLifecycleCallbacks(new UpdatePrompt());
        }
        return true;
    }

    /** 上次没退干净的服务器进程占着端口，绑到它上面也起不来新的：先结束掉。返回还有没有。 */
    private static boolean killOld(Context app) {
        ActivityManager manager = (ActivityManager) app.getSystemService(Context.ACTIVITY_SERVICE);
        java.util.List<ActivityManager.RunningAppProcessInfo> running = manager.getRunningAppProcesses();
        boolean found = false;
        if (running != null) {
            for (ActivityManager.RunningAppProcessInfo p : running) {
                if (p.processName.equals(app.getPackageName() + ":server")) {
                    Process.killProcess(p.pid);
                    found = true;
                }
            }
        }
        return found;
    }

    @Override
    public void onServiceConnected(ComponentName name, IBinder binder) {
    }

    @Override
    public void onServiceDisconnected(ComponentName name) {
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection, String[] args, String order) {
        return null;
    }

    @Override
    public String getType(Uri uri) {
        return null;
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        return null;
    }

    @Override
    public int delete(Uri uri, String selection, String[] args) {
        return 0;
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] args) {
        return 0;
    }
}
