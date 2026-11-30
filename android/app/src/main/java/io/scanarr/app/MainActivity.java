package io.scanarr.app;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.DownloadManager;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.database.Cursor;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Environment;
import android.provider.OpenableColumns;
import android.text.InputType;
import android.util.Base64;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.URLEncoder;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Scanarr for Android: shows the Scanarr web page and receives magnet links and .torrent files
 * (tap a magnet link anywhere, open a .torrent file, or Share -> Scanarr), handing them to
 * Scanarr's Add dialog.
 */
public class MainActivity extends Activity {
    private static final String PREFS = "scanarr";
    private static final String KEY_SERVER = "server";
    private static final int PICK_FILE = 1;
    private static final int MAX_TORRENT = 10 * 1024 * 1024;
    private static final Pattern MAGNET = Pattern.compile("magnet:\\?[^\\s\"'<>]+", Pattern.CASE_INSENSITIVE);
    private static final Pattern LINK = Pattern.compile("https?://[^\\s\"'<>]+", Pattern.CASE_INSENSITIVE);

    private SharedPreferences prefs;
    private WebView web;
    private String server;            // e.g. http://192.168.1.20:9797 (no trailing slash)
    private ValueCallback<Uri[]> fileCallback;
    private String pendingB64, pendingName;   // a .torrent file waiting for the page to be ready

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        server = prefs.getString(KEY_SERVER, null);
        if (server == null) {
            showSetup(null, getIntent());
        } else {
            showWeb();
            if (state != null) {
                web.restoreState(state);
            } else {
                handle(getIntent(), true);
            }
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (server == null) {
            showSetup(null, intent);
        } else {
            showWeb();
            handle(intent, false);
        }
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        if (web != null) web.saveState(out);
    }

    @Override
    protected void onPause() {
        super.onPause();
        CookieManager.getInstance().flush();
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.getParent() != null && web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }

    // ------------------------------------------------------------------ incoming links and files
    private void handle(Intent intent, boolean first) {
        String action = intent == null ? null : intent.getAction();
        Uri data = intent == null ? null : intent.getData();
        if (Intent.ACTION_VIEW.equals(action) && data != null) {
            if ("magnet".equalsIgnoreCase(data.getScheme())) {
                openAdd(data.toString());
            } else {
                readTorrent(data);
            }
            return;
        }
        if (Intent.ACTION_SEND.equals(action)) {
            Uri stream = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (stream != null) {
                readTorrent(stream);
                return;
            }
            String text = intent.getStringExtra(Intent.EXTRA_TEXT);
            String link = findLink(text);
            if (link != null) {
                openAdd(link);
            } else {
                toast("No magnet link found in what was shared");
                if (first) load("/");
            }
            return;
        }
        if (first) load("/");
    }

    static String findLink(String text) {
        if (text == null) return null;
        Matcher m = MAGNET.matcher(text);
        if (m.find()) return m.group();
        m = LINK.matcher(text);
        return m.find() ? m.group() : null;
    }

    private void openAdd(String link) {
        try {
            load("/?add=" + URLEncoder.encode(link, "UTF-8"));
        } catch (Exception e) {
            toast("Couldn't open the link");
        }
    }

    private void readTorrent(Uri uri) {
        String name = "shared.torrent";
        try (Cursor c = getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null)) {
            if (c != null && c.moveToFirst() && !c.isNull(0)) name = c.getString(0);
        } catch (Exception ignored) {
            String last = uri.getLastPathSegment();
            if (last != null) name = last;
        }
        try (InputStream in = getContentResolver().openInputStream(uri)) {
            if (in == null) throw new Exception("empty");
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) > 0) {
                out.write(buf, 0, n);
                if (out.size() > MAX_TORRENT) throw new Exception("too big for a .torrent file");
            }
            pendingB64 = Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP);
            pendingName = name;
        } catch (Exception e) {
            toast("Couldn't read the file: " + e.getMessage());
            load("/");
            return;
        }
        String url = web.getUrl();
        if (url != null && url.startsWith(server) && !url.contains("/login") && web.getProgress() == 100) {
            deliverTorrent();
        } else {
            load("/");  // delivered when the page has loaded (and after signing in, if needed)
        }
    }

    private void deliverTorrent() {
        if (pendingB64 == null || web == null) return;
        String js = "(window.scanarrAddTorrent?window.scanarrAddTorrent(" + JSONObject.quote(pendingB64) + ","
                + JSONObject.quote(pendingName) + "):false)";
        web.evaluateJavascript(js, result -> {
            if ("true".equals(result)) {
                pendingB64 = null;
                pendingName = null;
            }
        });
    }

    // ------------------------------------------------------------------ the web page
    private void load(String path) {
        showWeb();
        web.loadUrl(server + path);
    }

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    private void showWeb() {
        if (web == null) {
            web = new WebView(this);
            web.setBackgroundColor(Color.parseColor("#1e1e1e"));
            WebSettings s = web.getSettings();
            s.setJavaScriptEnabled(true);
            s.setDomStorageEnabled(true);
            s.setUserAgentString(s.getUserAgentString() + " ScanarrApp/" + BuildConfigHolder.version(this));
            CookieManager.getInstance().setAcceptCookie(true);
            web.addJavascriptInterface(new Bridge(), "ScanarrApp");
            web.setWebViewClient(new Client());
            web.setWebChromeClient(new Chrome());
            web.setDownloadListener((url, ua, disposition, mime, length) -> download(url, ua, disposition, mime));
        }
        if (web.getParent() == null) setContentView(web);
    }

    private class Client extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
            Uri u = req.getUrl();
            String url = u.toString();
            if ("magnet".equalsIgnoreCase(u.getScheme())) {
                openAdd(url);
                return true;
            }
            if (url.startsWith(server + "/") || url.equals(server)) return false;
            try {  // other sites (indexer pages, GitHub) open in the browser
                startActivity(new Intent(Intent.ACTION_VIEW, u));
            } catch (ActivityNotFoundException e) {
                toast("No app can open this link");
            }
            return true;
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            if (pendingB64 != null && url != null && !url.contains("/login")) deliverTorrent();
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError err) {
            if (req.isForMainFrame()) {
                showProblem("Can't reach Scanarr at " + server + "\n\n" + err.getDescription()
                        + "\n\nIs this phone on the same network (or Tailscale), and is Scanarr running?");
            }
        }
    }

    private class Chrome extends WebChromeClient {
        @Override
        public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> cb, FileChooserParams params) {
            if (fileCallback != null) fileCallback.onReceiveValue(null);
            fileCallback = cb;
            Intent i = new Intent(Intent.ACTION_GET_CONTENT);
            i.addCategory(Intent.CATEGORY_OPENABLE);
            i.setType("*/*");
            try {
                startActivityForResult(Intent.createChooser(i, "Choose a file"), PICK_FILE);
            } catch (ActivityNotFoundException e) {
                fileCallback = null;
                toast("No file picker available");
                return false;
            }
            return true;
        }
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request == PICK_FILE && fileCallback != null) {
            fileCallback.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result, data));
            fileCallback = null;
        }
    }

    private void download(String url, String ua, String disposition, String mime) {
        try {  // e.g. Settings -> Download backup (needs the login cookie)
            String name = URLUtil.guessFileName(url, disposition, mime);
            DownloadManager.Request r = new DownloadManager.Request(Uri.parse(url));
            r.addRequestHeader("Cookie", CookieManager.getInstance().getCookie(url));
            r.addRequestHeader("User-Agent", ua);
            r.setTitle(name);
            r.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            r.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
            ((DownloadManager) getSystemService(DOWNLOAD_SERVICE)).enqueue(r);
            toast("Downloading " + name);
        } catch (Exception e) {
            toast("Download failed: " + e.getMessage());
        }
    }

    /** Called from Scanarr's page (Settings -> Phone & magnet links -> Change server address). */
    private class Bridge {
        @JavascriptInterface
        public void changeServer() {
            runOnUiThread(() -> showSetup(server, null));
        }
    }

    // ------------------------------------------------------------------ setup / error screens
    private LinearLayout screen() {
        LinearLayout l = new LinearLayout(this);
        l.setOrientation(LinearLayout.VERTICAL);
        l.setGravity(Gravity.CENTER_VERTICAL);
        int p = dp(24);
        l.setPadding(p, p, p, p);
        l.setBackgroundColor(Color.parseColor("#1e1e1e"));
        return l;
    }

    private TextView text(String s, int sp, String color) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(Color.parseColor(color));
        t.setPadding(0, 0, 0, dp(12));
        return t;
    }

    private void showSetup(String current, Intent after) {
        LinearLayout l = screen();
        l.addView(text("Scanarr", 26, "#ffffff"));
        l.addView(text("Enter the address you open Scanarr at in your browser, for example\nhttp://192.168.1.20:9797", 15, "#bbbbbb"));
        EditText in = new EditText(this);
        in.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        in.setHint("http://192.168.1.20:9797");
        in.setTextColor(Color.WHITE);
        in.setHintTextColor(Color.GRAY);
        in.setSingleLine(true);
        in.setImeOptions(EditorInfo.IME_ACTION_GO);
        if (current != null) in.setText(current);
        l.addView(in);
        Button go = new Button(this);
        go.setText("Connect");
        l.addView(go);
        View.OnClickListener connect = v -> {
            String s = in.getText().toString().trim();
            if (s.isEmpty()) {
                toast("Enter Scanarr's address");
                return;
            }
            if (!s.matches("(?i)^https?://.*")) s = "http://" + s;
            while (s.endsWith("/")) s = s.substring(0, s.length() - 1);
            if (Uri.parse(s).getHost() == null) {
                toast("That doesn't look like an address");
                return;
            }
            server = s;
            prefs.edit().putString(KEY_SERVER, s).apply();
            showWeb();
            handle(after, true);
            if (after == null) load("/");
        };
        go.setOnClickListener(connect);
        in.setOnEditorActionListener((v, id, ev) -> {
            connect.onClick(v);
            return true;
        });
        setContentView(l);
    }

    private void showProblem(String msg) {
        LinearLayout l = screen();
        l.addView(text("Not connected", 22, "#ffffff"));
        l.addView(text(msg, 15, "#bbbbbb"));
        Button retry = new Button(this);
        retry.setText("Try again");
        retry.setOnClickListener(v -> load("/"));
        l.addView(retry);
        Button change = new Button(this);
        change.setText("Change address");
        change.setOnClickListener(v -> showSetup(server, null));
        l.addView(change);
        setContentView(l);
    }

    private int dp(int v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics());
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_LONG).show();
    }

    /** App version without needing the generated BuildConfig class. */
    static final class BuildConfigHolder {
        static String version(Activity a) {
            try {
                return a.getPackageManager().getPackageInfo(a.getPackageName(), 0).versionName;
            } catch (Exception e) {
                return "?";
            }
        }
    }
}
