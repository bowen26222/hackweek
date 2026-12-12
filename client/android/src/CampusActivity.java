package top.bowen26223.lifeinhust;

import android.Manifest;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.KeyEvent;
import android.view.WindowInsets;
import android.webkit.CookieManager;
import android.webkit.GeolocationPermissions;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.Toast;
import android.window.OnBackInvokedDispatcher;

import java.io.IOException;
import java.io.InputStream;
import java.net.URLConnection;

public final class CampusActivity extends Activity {
    private static final String ORIGIN = "https://www.bowen26223.top:28443";
    private static final int LOCATION = 1, PHOTO = 2;
    private static final String[] IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"};
    private WebView web;
    private ValueCallback<Uri[]> photoResult;
    private GeolocationPermissions.Callback locationResult;
    private String locationOrigin;

    private static boolean local(Uri uri) {
        return "https".equals(uri.getScheme()) && ORIGIN.equals("https://" + uri.getEncodedAuthority());
    }

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        FrameLayout frame = new FrameLayout(this);
        frame.setBackgroundColor(0xff123973);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            frame.setOnApplyWindowInsetsListener((view, insets) -> {
                Insets edges = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(edges.left, edges.top, edges.right, edges.bottom);
                return WindowInsets.CONSUMED;
            });
        }
        web = new WebView(this);
        frame.addView(web);
        setContentView(frame);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setGeolocationEnabled(true);
        web.addJavascriptInterface(new LocationAccess(), "CampusLocationAccess");
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        CookieManager.getInstance().setAcceptThirdPartyCookies(web, false);
        web.setWebViewClient(new CampusResources());
        web.setWebChromeClient(new SystemRequests());
        if (Build.VERSION.SDK_INT >= 33) {
            getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                OnBackInvokedDispatcher.PRIORITY_DEFAULT, this::navigateBack);
        }
        web.loadUrl(ORIGIN + "/");
    }

    private static String mime(String path) {
        if (path.endsWith(".js")) return "text/javascript";
        if (path.endsWith(".css")) return "text/css";
        if (path.endsWith(".json")) return "application/json";
        if (path.endsWith(".svg")) return "image/svg+xml";
        if (path.endsWith(".glb")) return "model/gltf-binary";
        if (path.endsWith(".hdr")) return "image/vnd.radiance";
        String guess = URLConnection.guessContentTypeFromName(path);
        return guess != null ? guess : "application/octet-stream";
    }

    private final class CampusResources extends WebViewClient {
        @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
            Uri url = request.getUrl();
            String path = url.getPath();
            if (!local(url) || !"GET".equals(request.getMethod()) || path == null) return null;
            // Only packaged client files. API requests keep the real HTTPS origin, cookies and TLS checks.
            if (path.equals("/")) path = "/index.html";
            if (!(path.equals("/index.html") || path.startsWith("/assets/") || path.startsWith("/static/"))
                    || path.contains("..") || path.contains("\\")) return null;
            try {
                InputStream data = getAssets().open(path.substring(1));
                return new WebResourceResponse(mime(path), null, data);
            } catch (IOException unavailable) {
                return null;
            }
        }

        @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri url = request.getUrl();
            if (local(url)) return false;
            // Leave the app's device-authorization session open while the user confirms in their browser.
            if (request.isForMainFrame() && request.hasGesture() &&
                    ("https".equals(url.getScheme()) || "http".equals(url.getScheme()))) {
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, url).addCategory(Intent.CATEGORY_BROWSABLE));
                } catch (ActivityNotFoundException missing) {
                    Toast.makeText(CampusActivity.this, "未找到可打开此链接的浏览器", Toast.LENGTH_SHORT).show();
                }
            }
            return true;
        }
    }

    private boolean hasLocation() {
        return checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED
            || checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    // WebView site permissions do not report the lifetime of Android's runtime grant.
    // This read-only check never requests permission or returns coordinates.
    private final class LocationAccess {
        @JavascriptInterface public boolean granted() { return hasLocation(); }
    }

    private final class SystemRequests extends WebChromeClient {
        @Override public void onGeolocationPermissionsShowPrompt(String origin, GeolocationPermissions.Callback callback) {
            if (!local(Uri.parse(origin)) || locationResult != null) {
                callback.invoke(origin, false, false);
            } else if (hasLocation()) {
                callback.invoke(origin, true, false);
            } else {
                locationResult = callback;
                locationOrigin = origin;
                requestPermissions(new String[]{Manifest.permission.ACCESS_COARSE_LOCATION,
                    Manifest.permission.ACCESS_FINE_LOCATION}, LOCATION);
            }
        }

        @Override public void onGeolocationPermissionsHidePrompt() {
            locationResult = null;
        }

        @Override public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
            if (view.getUrl() == null || !local(Uri.parse(view.getUrl())) || photoResult != null) return false;
            Intent picker = new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType("image/*").putExtra(Intent.EXTRA_MIME_TYPES, IMAGE_TYPES);
            try {
                startActivityForResult(picker, PHOTO);
                photoResult = callback;
                return true;
            } catch (ActivityNotFoundException missing) {
                return false;
            }
        }
    }

    @Override public void onRequestPermissionsResult(int code, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(code, permissions, results);
        if (code == LOCATION && locationResult != null) {
            GeolocationPermissions.Callback callback = locationResult;
            locationResult = null;
            callback.invoke(locationOrigin, hasLocation(), false);
        }
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (code != PHOTO || photoResult == null) return;
        Uri selected = result == RESULT_OK && data != null ? data.getData() : null;
        ValueCallback<Uri[]> callback = photoResult;
        photoResult = null;
        callback.onReceiveValue(selected != null && "content".equals(selected.getScheme()) ? new Uri[]{selected} : null);
    }

    private void navigateBack() {
        web.evaluateJavascript("!!document.querySelector('dialog[open],.plan-tip')", modal -> {
            if (isFinishing() || isDestroyed()) return;
            if ("true".equals(modal)) {
                web.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_ESCAPE));
                web.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_ESCAPE));
            } else if (web.canGoBack()) web.goBack();
            else moveTaskToBack(true);
        });
    }

    @Override public void onBackPressed() { navigateBack(); }
    @Override protected void onPause() {
        web.onPause();
        CookieManager.getInstance().flush();
        super.onPause();
    }
    @Override protected void onResume() {
        super.onResume();
        web.onResume();
    }
    @Override protected void onDestroy() {
        if (photoResult != null) photoResult.onReceiveValue(null);
        if (locationResult != null) locationResult.invoke(locationOrigin, false, false);
        ((FrameLayout) web.getParent()).removeView(web);
        web.destroy();
        super.onDestroy();
    }
}
