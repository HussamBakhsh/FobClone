package com.fobclone.kiosk;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.admin.DevicePolicyManager;
import android.content.pm.ActivityInfo;
import android.content.ComponentName;
import android.content.Context;
import android.graphics.Color;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.Gravity;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.widget.FrameLayout;
import android.widget.TextView;

import java.io.BufferedReader;
import java.io.InputStreamReader;

public class MainActivity extends Activity {
    private static final String FOBCLONE_URL = "http://127.0.0.1:5001/";
    private final Handler handler = new Handler(Looper.getMainLooper());
    private WebView webView;
    private TextView loading;

    private final Runnable keepAlive = new Runnable() {
        @Override
        public void run() {
            startServer();
            enterImmersiveMode();
            lockCurrentTask();
            if (webView != null && loading.getVisibility() == View.VISIBLE) {
                webView.loadUrl(FOBCLONE_URL);
            }
            handler.postDelayed(this, 5000);
        }
    };

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        requestWindowFeature(Window.FEATURE_NO_TITLE);
        getWindow().setFlags(
            WindowManager.LayoutParams.FLAG_FULLSCREEN | WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON,
            WindowManager.LayoutParams.FLAG_FULLSCREEN | WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
        );
        setRequestedOrientation(ActivityInfo.SCREEN_ORIENTATION_USER_LANDSCAPE);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.rgb(250, 250, 249));

        webView = new WebView(this);
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageFinished(WebView view, String url) {
                loading.setVisibility(View.GONE);
                webView.setVisibility(View.VISIBLE);
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request != null && request.isForMainFrame()) {
                    loading.setText("Starting FobClone...");
                    loading.setVisibility(View.VISIBLE);
                    webView.setVisibility(View.INVISIBLE);
                    handler.postDelayed(new Runnable() {
                        @Override
                        public void run() {
                            webView.loadUrl(FOBCLONE_URL);
                        }
                    }, 2500);
                }
            }
        });

        loading = new TextView(this);
        loading.setText("Starting FobClone...");
        loading.setTextColor(Color.rgb(26, 26, 26));
        loading.setTextSize(22);
        loading.setGravity(Gravity.CENTER);

        root.addView(webView, new FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT,
            FrameLayout.LayoutParams.MATCH_PARENT
        ));
        root.addView(loading, new FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT,
            FrameLayout.LayoutParams.MATCH_PARENT
        ));
        webView.setVisibility(View.INVISIBLE);
        setContentView(root);

        startServer();
        configureDeviceOwnerMode();
        webView.loadUrl(FOBCLONE_URL);
        handler.post(keepAlive);
    }

    @Override
    protected void onResume() {
        super.onResume();
        startServer();
        enterImmersiveMode();
        lockCurrentTask();
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) {
            enterImmersiveMode();
            lockCurrentTask();
        }
    }

    @Override
    public void onBackPressed() {
        enterImmersiveMode();
    }

    private void enterImmersiveMode() {
        getWindow().getDecorView().setSystemUiVisibility(
            View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                | View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
        );
    }

    private void configureDeviceOwnerMode() {
        try {
            DevicePolicyManager dpm = (DevicePolicyManager) getSystemService(Context.DEVICE_POLICY_SERVICE);
            ComponentName admin = new ComponentName(this, KioskDeviceAdminReceiver.class);
            if (dpm != null && dpm.isDeviceOwnerApp(getPackageName())) {
                dpm.setLockTaskPackages(admin, new String[]{getPackageName()});
            }
        } catch (Exception ignored) {
        }
    }

    private void lockCurrentTask() {
        runRootCommand(
            "wifi_until=/data/user/0/com.termux/files/home/.fobclone_wifi_until; " +
            "focus=\"$(dumpsys activity activities 2>/dev/null | grep -m 1 mCurrentFocus)\"; " +
            "if [ -f \"$wifi_until\" ] && echo \"$focus\" | grep -q 'com.android.settings'; then " +
            "until=\"$(cat \"$wifi_until\" 2>/dev/null)\"; now=\"$(date +%s)\"; " +
            "case \"$until\" in ''|*[!0-9]*) ;; *) [ \"$now\" -lt \"$until\" ] && exit 0 ;; esac; " +
            "fi; " +
            "task_id=\"$(dumpsys activity recents 2>/dev/null | grep -m 1 'com.fobclone.kiosk' | sed -n 's/.*#\\([0-9][0-9]*\\).*/\\1/p')\"; " +
            "[ -n \"$task_id\" ] && am task lock \"$task_id\""
        );
    }

    private void startServer() {
        runRootCommand("/system/bin/sh /data/user/0/com.termux/files/home/fobclone_start_server.sh");
    }

    private void runRootCommand(final String command) {
        new Thread(new Runnable() {
            @Override
            public void run() {
                String[] suCandidates = new String[]{"/debug_ramdisk/su", "/system/xbin/su", "su"};
                for (String su : suCandidates) {
                    try {
                        Process process = new ProcessBuilder(su, "-mm", "-c", command)
                            .redirectErrorStream(true)
                            .start();
                        BufferedReader reader = new BufferedReader(new InputStreamReader(process.getInputStream()));
                        while (reader.readLine() != null) {
                            // Drain output so su cannot block.
                        }
                        int code = process.waitFor();
                        if (code == 0) {
                            return;
                        }
                    } catch (Exception ignored) {
                    }
                }
            }
        }).start();
    }
}
