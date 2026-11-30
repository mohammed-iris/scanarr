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
import android.os.SystemClock;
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
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Scanarr for Android: shows the Scanarr web page and receives magnet links and .torrent files
 * (tap a magnet link anywhere, open a .torrent file, or Share -> Scanarr), handing them to
 * Scanarr's Add dialog.
 *
 * Two addresses: home (e.g. http://192.168.1.20:9797) and away (Tailscale, e.g. http://scanarr:9797).
 * The home one is tried first; when it doesn't answer, the away one is used.
 */
public class MainActivity extends Activity {
    private static final String PREFS = "scanarr";
    private static final String KEY_HOME = "server";       // kept from the first version of the app
    private static final String KEY_AWAY = "server_away";
    private static final String TAILSCALE_PKG = "com.tailscale.ipn";
    private static final int PICK_FILE = 1;
    private static final int MAX_TORRENT = 10 * 1024 * 1024;
    private static final int PROBE_MS = 2500;
    private static final long REPICK_AFTER_MS = 5 * 60 * 1000;
    private static final Pattern MAGNET = Pattern.compile("magnet:\\?[^\\s\"'<>]+", Pattern.CASE_INSENSITIVE);
    private static final Pattern LINK = Pattern.compile("https?://[^\\s\"'<>]+", Pattern.CASE_INSENSITIVE);

    private SharedPreferences prefs;
    private WebView web;
    private String home, away;         // saved addresses (no trailing slash); away may be null
    private String server;             // the one in use right now
    private long pickedAt;
    private boolean triedAway;         // after a failed page load on the home address
    private String lastPath = "/";
    private ValueCallback<Uri[]> fileCallback;
    private String pendingB64, pendingName;   // a .torrent file waiting for the page to be ready

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        home = prefs.getString(KEY_HOME, null);
        away = emptyToNull(prefs.getString(KEY_AWAY, null));
        if (home == null && away == null) {
            showSetup(getIntent());
            return;
        }
        showWaiting();
        Intent first = getIntent();
        pickServer(() -> handle(first, true));
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (home == null && away == null) {
            showSetup(intent);
        } else if (server == null) {
            pickServer(() -> handle(intent, true));
        } else {
            handle(intent, false);
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        // back after a while: maybe left home Wi-Fi (or came back) - switch address if needed
        if (server != null && away != null && home != null && SystemClock.elapsedRealtime() - pickedAt > REPICK_AFTER_MS) {
            String before = server;
            pickServer(() -> {
                if (!server.equals(before)) load("/");
            });
        }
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

    // ------------------------------------------------------------------ choosing home / away address
    private void pickServer(Runnable then) {
        new Thread(() -> {
            String pick;
            if (home == null) pick = away;
            else if (away == null || reachable(home)) pick = home;
            else pick = away;
            runOnUiThread(() -> {
                server = pick;
                pickedAt = SystemClock.elapsedRealtime();
                triedAway = false;
                then.run();
            });
        }).start();
    }

    static boolean reachable(String base) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(base + "/login").openConnection();
            c.setConnectTimeout(PROBE_MS);
            c.setReadTimeout(PROBE_MS);
            c.setInstanceFollowRedirects(false);
            c.setRequestMethod("GET");
            return c.getResponseCode() > 0;
        } catch (Exception e) {
            return false;
        } finally {
            if (c != null) c.disconnect();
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
            String link = findLink(intent.getStringExtra(Intent.EXTRA_TEXT));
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
        String url = web == null ? null : web.getUrl();
        if (url != null && url.startsWith(server) && !url.contains("/login") && web.getProgress() == 100
                && web.getParent() != null) {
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
        lastPath = path;
        showWeb();
        web.loadUrl(server + path);
    }

    private boolean ours(String url) {
        for (String b : new String[]{home, away}) {
            if (b != null && (url.equals(b) || url.startsWith(b + "/"))) return true;
        }
        return false;
    }

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    private void showWeb() {
        if (web == null) {
            web = new WebView(this);
            web.setBackgroundColor(Color.parseColor("#1e1e1e"));
            WebSettings s = web.getSettings();
            s.setJavaScriptEnabled(true);
            s.setDomStorageEnabled(true);
            s.setUserAgentString(s.getUserAgentString() + " ScanarrApp/" + appVersion());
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
            if (ours(url)) return false;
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
            if (!req.isForMainFrame()) return;
            if (away != null && server.equals(home) && !triedAway) {   // not at home: use the Tailscale address
                triedAway = true;
                server = away;
                pickedAt = SystemClock.elapsedRealtime();
                web.loadUrl(server + lastPath);
                return;
            }
            showProblem("Can't reach Scanarr at " + server + "\n\n" + err.getDescription() + "\n\n"
                    + (away != null || (home != null && home.contains("ts.net"))
                    ? "Away from home? Check that Tailscale is connected on this phone."
                    : "Is this phone on your home Wi-Fi, and is Scanarr running? To use it away from home, add your Tailscale address."));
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
            runOnUiThread(() -> showSetup(null));
        }

        @JavascriptInterface
        public String addresses() {
            try {
                return new JSONObject().put("home", home).put("away", away).put("current", server).toString();
            } catch (Exception e) {
                return "{}";
            }
        }
    }

    private void openTailscale() {
        Intent i = getPackageManager().getLaunchIntentForPackage(TAILSCALE_PKG);
        try {
            startActivity(i != null ? i : new Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=" + TAILSCALE_PKG)));
        } catch (ActivityNotFoundException e) {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse("https://play.google.com/store/apps/details?id=" + TAILSCALE_PKG)));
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

    private void showScreen(LinearLayout l) {
        ScrollView sv = new ScrollView(this);
        sv.setFillViewport(true);
        sv.setBackgroundColor(Color.parseColor("#1e1e1e"));
        sv.addView(l);
        setContentView(sv);
    }

    private TextView text(String s, int sp, String color) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(Color.parseColor(color));
        t.setPadding(0, dp(4), 0, dp(8));
        return t;
    }

    private EditText field(String hint, String value) {
        EditText in = new EditText(this);
        in.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        in.setHint(hint);
        in.setTextColor(Color.WHITE);
        in.setHintTextColor(Color.GRAY);
        in.setSingleLine(true);
        if (value != null) in.setText(value);
        return in;
    }

    private Button button(String label, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(label);
        b.setOnClickListener(l);
        return b;
    }

    static String normalize(String s) {
        s = s == null ? "" : s.trim();
        if (s.isEmpty()) return null;
        if (!s.matches("(?i)^https?://.*")) s = "http://" + s;
        while (s.endsWith("/")) s = s.substring(0, s.length() - 1);
        return s;
    }

    private static String emptyToNull(String s) {
        return s == null || s.trim().isEmpty() ? null : s;
    }

    private void showWaiting() {
        LinearLayout l = screen();
        l.setGravity(Gravity.CENTER);
        l.addView(text("Connecting to Scanarr…", 16, "#bbbbbb"));
        showScreen(l);
    }

    private void showSetup(Intent after) {
        LinearLayout l = screen();
        l.addView(text("Scanarr", 26, "#ffffff"));
        l.addView(text("At home", 17, "#ffffff"));
        l.addView(text("The address you open Scanarr at on your home Wi-Fi, e.g. http://192.168.1.20:9797", 14, "#bbbbbb"));
        EditText homeIn = field("http://192.168.1.20:9797", home);
        l.addView(homeIn);
        l.addView(text("Away from home (Tailscale) · optional", 17, "#ffffff"));
        l.addView(text("With the Tailscale app connected on this phone: http://scanarr:9797, or "
                + "https://scanarr.<your-tailnet>.ts.net if you turned on HTTPS. Used when the home address doesn't answer.", 14, "#bbbbbb"));
        EditText awayIn = field("http://scanarr:9797", away);
        awayIn.setImeOptions(EditorInfo.IME_ACTION_GO);
        l.addView(awayIn);
        View.OnClickListener connect = v -> {
            String h = normalize(homeIn.getText().toString()), a = normalize(awayIn.getText().toString());
            if (h == null && a == null) {
                toast("Enter Scanarr's address");
                return;
            }
            for (String x : new String[]{h, a}) {
                if (x != null && Uri.parse(x).getHost() == null) {
                    toast("That doesn't look like an address: " + x);
                    return;
                }
            }
            home = h;
            away = a;
            prefs.edit().putString(KEY_HOME, h).putString(KEY_AWAY, a).apply();
            showWaiting();
            pickServer(() -> handle(after, true));
        };
        l.addView(button("Connect", connect));
        if (getPackageManager().getLaunchIntentForPackage(TAILSCALE_PKG) == null) {
            l.addView(text("Tailscale isn't installed on this phone yet.", 13, "#888888"));
            l.addView(button("Get Tailscale", v -> openTailscale()));
        }
        awayIn.setOnEditorActionListener((v, id, ev) -> {
            connect.onClick(v);
            return true;
        });
        showScreen(l);
    }

    private void showProblem(String msg) {
        LinearLayout l = screen();
        l.addView(text("Not connected", 22, "#ffffff"));
        l.addView(text(msg, 15, "#bbbbbb"));
        l.addView(button("Try again", v -> {
            showWaiting();
            pickServer(() -> load(lastPath));
        }));
        if (away != null || (server != null && server.contains("ts.net"))) {
            l.addView(button("Open Tailscale", v -> openTailscale()));
        }
        l.addView(button("Change addresses", v -> showSetup(null)));
        showScreen(l);
    }

    private int dp(int v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics());
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_LONG).show();
    }

    private String appVersion() {
        try {
            return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (Exception e) {
            return "?";
        }
    }
}
