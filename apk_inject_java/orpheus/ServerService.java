package orpheus;

import android.app.Service;
import android.content.Intent;
import android.os.Binder;
import android.os.IBinder;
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
        "python3.14", "python3", "chaquopy_java"};

    @Override
    public void onCreate() {
        super.onCreate();
        new Thread(null, this, "server", 8 << 20).start();
    }

    /** 游戏进程没了：服务器跟着结束。Python 在一个进程里只能启动一次，留着这个进程下次开游戏会起不来。 */
    @Override
    public void onDestroy() {
        super.onDestroy();
        System.exit(0);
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
        System.exit(1);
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
