package orpheus;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.Application;
import android.content.DialogInterface;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.view.WindowManager;
import java.io.IOException;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.Scanner;

/** 有新的安装包时弹一次提示，点「下載」用浏览器打开下载页。提示的内容由 app_boot.py 查完更新后写给补丁服：第一行是网址，后面是说明；没有新安装包时是空的。 */
class UpdatePrompt implements Application.ActivityLifecycleCallbacks, Runnable, DialogInterface.OnClickListener {
    private static final String NOTICE = "http://127.0.0.1:8082/update_notice.txt";
    private static final int TRIES = 60;
    private Activity activity;
    private boolean started;
    private boolean shown;
    private volatile String url;
    private String note;

    @Override
    public void onActivityResumed(Activity shown) {
        activity = shown;
        if (!started) {
            started = true;
            new Thread(this, "update-notice").start();
        } else {
            show();
        }
    }

    @Override
    public void run() {
        try {
            for (int i = 0; i < TRIES; i++) {
                Thread.sleep(1000);
                String text = read();
                if (text != null) {
                    if (!text.isEmpty()) {
                        String[] parts = text.split("\n", 2);
                        note = parts.length > 1 ? parts[1] : "";
                        url = parts[0];
                        new Handler(Looper.getMainLooper()).post(new Runnable() {
                            @Override
                            public void run() {
                                show();
                            }
                        });
                    }
                    return;
                }
            }
        } catch (InterruptedException e) {
            Log.w("orpheus", "no update notice", e);
        }
    }

    /** 还没查完时是 404，服务器还没起来时连不上，都返回 null。 */
    private static String read() {
        try {
            HttpURLConnection connection = (HttpURLConnection) new URL(NOTICE).openConnection();
            try {
                if (connection.getResponseCode() != 200) {
                    return null;
                }
                Scanner in = new Scanner(connection.getInputStream(), "UTF-8").useDelimiter("\\A");
                return in.hasNext() ? in.next() : "";
            } finally {
                connection.disconnect();
            }
        } catch (IOException e) {
            return null;
        }
    }

    /** 只在主线程调用。界面正在换的时候弹不出来，等下一次 onActivityResumed。 */
    private void show() {
        if (url == null || shown || activity.isFinishing()) {
            return;
        }
        try {
            shown = true;
            new AlertDialog.Builder(activity).setTitle("有新版本").setMessage(note)
                .setPositiveButton("下載", this).setNegativeButton("以後再說", null).show();
        } catch (WindowManager.BadTokenException e) {
            shown = false;
        }
    }

    @Override
    public void onClick(DialogInterface dialog, int which) {
        try {
            activity.startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (android.content.ActivityNotFoundException e) {
            Log.w("orpheus", "no browser", e);
        }
    }

    @Override
    public void onActivityCreated(Activity a, Bundle state) {
    }

    @Override
    public void onActivityStarted(Activity a) {
    }

    @Override
    public void onActivityPaused(Activity a) {
    }

    @Override
    public void onActivityStopped(Activity a) {
    }

    @Override
    public void onActivitySaveInstanceState(Activity a, Bundle state) {
    }

    @Override
    public void onActivityDestroyed(Activity a) {
    }
}
