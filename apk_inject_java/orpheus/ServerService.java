package orpheus;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.os.Binder;
import android.os.Build;
import android.os.IBinder;
import android.os.Process;
import android.util.Log;
import com.chaquo.python.Python;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/** 在自己的进程（清单里的 android:process）里跑 Python 服务器。Python 部分见 app_boot.py。 */
public class ServerService extends Service implements Runnable {
    private static final String TAG = "orpheus";
    private static final String[] LIBS = {
        "crypto_chaquopy", "ssl_chaquopy", "sqlite3_chaquopy", "crypto_python", "ssl_python", "sqlite3_python",
        "python3.13", "python3", "chaquopy_java"};

    @Override
    public void onCreate() {
        super.onCreate();
        try {
            startForeground(1, notification());
        } catch (Exception e) {
            Log.w(TAG, "not in the foreground", e);
        }
        new Thread(null, this, "server", 8 << 20).start();
    }

    /**
     * 前台服务要挂的通知，点它回到游戏。不当前台服务的话，游戏切到后台后系统会冻结这个进程，在浏览器里导出、导入存档就没有回应。
     * 编译用的 android.jar 是 4.1 的，8.0 才有的通知渠道只能反射调用。
     */
    private Notification notification() throws ReflectiveOperationException {
        Notification.Builder builder;
        if (Build.VERSION.SDK_INT >= 26) {
            Class<?> type = Class.forName("android.app.NotificationChannel");
            Object channel = type.getConstructor(String.class, CharSequence.class, int.class)
                .newInstance(TAG, getApplicationInfo().loadLabel(getPackageManager()), 2);        // IMPORTANCE_LOW：不响
            NotificationManager.class.getMethod("createNotificationChannel", type)
                .invoke(getSystemService(Context.NOTIFICATION_SERVICE), channel);
            builder = Notification.Builder.class.getConstructor(Context.class, String.class).newInstance(this, TAG);
        } else {
            builder = new Notification.Builder(this);
        }
        Intent game = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
            .setClassName(this, getPackageName() + ".MainActivity").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        return builder.setSmallIcon(android.R.drawable.star_on)
            .setContentTitle(getApplicationInfo().loadLabel(getPackageManager()))
            .setContentIntent(PendingIntent.getActivity(this, 0, game, 1 << 26))        // FLAG_IMMUTABLE
            .setOngoing(true).build();
    }

    /**
     * 游戏进程没了：服务器跟着结束。Python 在一个进程里只能启动一次，留着这个进程下次开游戏会起不来。
     * 不用 System.exit：它要先跑退出清理，服务器的线程还在跑时可能卡住，进程就留下了。
     */
    @Override
    public void onDestroy() {
        super.onDestroy();
        Process.killProcess(Process.myPid());
    }

    @Override
    public IBinder onBind(Intent intent) {
        return new Binder();
    }

    @Override
    public void run() {
        try {
            File root = new File(getFilesDir(), "orpheus");
            final File py = new File(root, "python");
            unpackPython(py);
            for (String lib : LIBS) {
                System.loadLibrary(lib);
            }
            Python.start(new Python.Platform() {
                @Override
                public String getPath() {
                    return py + "/stdlib.zip:" + py + "/bootstrap.zip:" + py + "/native:" + py + "/boot";
                }
            });
            Python.getInstance().getModule("app_boot").callAttr("main", getPackageCodePath(), root.getPath());
            Log.e(TAG, "server returned");
        } catch (Throwable e) {
            Log.e(TAG, "server failed", e);
        }
        Process.killProcess(Process.myPid());
    }

    /** assets/orpheus/python.zip 解到 dir；版本号（assets/orpheus/python.version）没变就不解。 */
    private void unpackPython(File dir) throws IOException {
        byte[] version = readAll(getAssets().open("orpheus/python.version"));
        File stamp = new File(dir, "version");
        if (stamp.isFile() && java.util.Arrays.equals(version, readAll(new FileInputStream(stamp)))) {
            return;
        }
        stamp.delete();
        ZipInputStream zip = new ZipInputStream(getAssets().open("orpheus/python.zip"));
        try {
            for (ZipEntry entry; (entry = zip.getNextEntry()) != null; ) {
                File out = new File(dir, entry.getName());
                out.getParentFile().mkdirs();
                write(out, zip);
            }
        } finally {
            zip.close();
        }
        write(stamp, new java.io.ByteArrayInputStream(version));
    }

    private static void write(File path, InputStream in) throws IOException {
        FileOutputStream out = new FileOutputStream(path);
        try {
            copy(in, out);
            out.getFD().sync();
        } finally {
            out.close();
        }
    }

    private static byte[] readAll(InputStream in) throws IOException {
        java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
        try {
            copy(in, out);
        } finally {
            in.close();
        }
        return out.toByteArray();
    }

    private static void copy(InputStream in, OutputStream out) throws IOException {
        byte[] buffer = new byte[65536];
        for (int n; (n = in.read(buffer)) > 0; ) {
            out.write(buffer, 0, n);
        }
    }
}
