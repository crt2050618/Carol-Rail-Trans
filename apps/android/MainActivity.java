package io.github.crt2050618.aeropattern;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.view.WindowInsets;
import android.webkit.*;
import android.widget.*;

// Only the project page gets this WebView's persistent storage. No JS/native bridge.
public final class MainActivity extends Activity {
    private static final String HOME = "https://crt2050618.github.io/Carol-Rail-Trans/";
    private WebView web;
    private FrameLayout frame;
    private boolean failed;

    private static boolean internal(Uri uri) {
        return "https".equals(uri.getScheme()) && "crt2050618.github.io".equals(uri.getEncodedAuthority())
            && ("/Carol-Rail-Trans/".equals(uri.getEncodedPath()) ||
                "/Carol-Rail-Trans/index.html".equals(uri.getEncodedPath()));
    }

    private void external(Uri uri) {
        if (!"https".equals(uri.getScheme()) || uri.getHost() == null) return;
        try { startActivity(new Intent(Intent.ACTION_VIEW, uri)); }
        catch (ActivityNotFoundException e) {
            Toast.makeText(this, "未找到可用浏览器", Toast.LENGTH_SHORT).show();
        }
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        frame = new FrameLayout(this);
        frame.setBackgroundColor(Color.rgb(7,13,24));
        frame.setOnApplyWindowInsetsListener((v, insets) -> {
            if (android.os.Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets safe = insets.getInsets(WindowInsets.Type.systemBars()
                    | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                v.setPadding(safe.left, safe.top, safe.right, safe.bottom);
            }
            return insets;
        });
        web = new WebView(this);
        web.setBackgroundColor(Color.rgb(7,13,24));
        frame.addView(web);
        setContentView(frame);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setUserAgentString(settings.getUserAgentString() + " AeroPatternAndroid/1.0.0");
        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri url = request.getUrl();
                if (internal(url)) return false;
                if (request.isForMainFrame() && request.hasGesture()) external(url);
                return true;
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) showError();
            }
            @Override public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse response) {
                if (request.isForMainFrame()) showError();
            }
            @Override public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                frame.removeView(view);
                view.destroy();
                web = null;
                recreate();
                return true;
            }
        });
        web.loadUrl(HOME);
    }

    private void showError() {
        if (failed || isFinishing()) return;
        failed = true;
        new AlertDialog.Builder(this).setTitle("暂时无法连接 AeroPattern")
            .setMessage("请检查网络后重试。已保存的收藏和历史仍会保留。")
            .setCancelable(false)
            .setPositiveButton("重试", (dialog, which) -> { failed = false; web.loadUrl(HOME); })
            .setNegativeButton("退出", (dialog, which) -> finish()).show();
    }

    @Override protected void onResume() { super.onResume(); if (web != null) web.onResume(); }
    @Override protected void onPause() { if (web != null) web.onPause(); super.onPause(); }
    @Override protected void onDestroy() {
        if (web != null) { frame.removeView(web); web.destroy(); }
        super.onDestroy();
    }
}
