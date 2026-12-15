package com.fbretro.manager;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ContentResolver;
import android.content.DialogInterface;
import android.content.Intent;
import android.database.Cursor;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.OpenableColumns;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.util.UUID;

public class RetroManagerActivity extends Activity {
    private static final String DEFAULT_SERVER = "http://__FBHOST__";
    private static final String PREFS = "retro_config";
    private static final int REQ_PICK = 1001;

    private EditText serverUrl;
    private EditText message;
    private TextView status;
    private String pendingKind;
    private final Handler ui = new Handler(Looper.getMainLooper());

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        setTitle("Retro Post");

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.parseColor("#f0f2f5"));
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        int pad = dp(16);
        root.setPadding(pad, pad, pad, pad);
        scroll.addView(root, new ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));

        TextView title = new TextView(this);
        title.setText("Retro Post");
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 24);
        title.setTextColor(Color.parseColor("#1c1e21"));
        title.setTypeface(null, Typeface.BOLD);
        root.addView(title);

        TextView serverLabel = new TextView(this);
        serverLabel.setText("Server URL (LAN IP, playit.gg tunnel or hosted domain)");
        serverLabel.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        serverLabel.setTextColor(Color.parseColor("#606770"));
        root.addView(serverLabel, lp());

        serverUrl = new EditText(this);
        serverUrl.setSingleLine(true);
        serverUrl.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        serverUrl.setText(getSharedPreferences(PREFS, MODE_PRIVATE)
                .getString("server_url", DEFAULT_SERVER));
        serverUrl.setHint("http://host:port or https://domain");
        serverUrl.setBackgroundColor(Color.WHITE);
        serverUrl.setPadding(dp(10), dp(10), dp(10), dp(10));
        serverUrl.setTextColor(Color.parseColor("#1c1e21"));
        serverUrl.setHintTextColor(Color.parseColor("#90949c"));
        root.addView(serverUrl, lp());

        message = new EditText(this);
        message.setHint("What's on your mind?");
        message.setInputType(InputType.TYPE_CLASS_TEXT
                | InputType.TYPE_TEXT_FLAG_MULTI_LINE
                | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        message.setMinLines(3);
        message.setGravity(Gravity.TOP | Gravity.START);
        message.setBackgroundColor(Color.WHITE);
        message.setPadding(dp(10), dp(10), dp(10), dp(10));
        message.setTextColor(Color.parseColor("#1c1e21"));
        message.setHintTextColor(Color.parseColor("#90949c"));
        root.addView(message, lp());

        LinearLayout row1 = row();
        row1.addView(button("Post Text", Color.parseColor("#1877f2"), new View.OnClickListener() {
            public void onClick(View v) {
                postText();
            }
        }), weight());
        row1.addView(button("Photo", Color.parseColor("#42b72a"), new View.OnClickListener() {
            public void onClick(View v) {
                pick("image/*", "photo");
            }
        }), weight());
        row1.addView(button("Video", Color.parseColor("#42b72a"), new View.OnClickListener() {
            public void onClick(View v) {
                pick("video/*", "video");
            }
        }), weight());
        root.addView(row1, lp());

        TextView hint = new TextView(this);
        hint.setText("Pick a Photo or Video to upload it right away; the text above becomes its caption.");
        hint.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        hint.setTextColor(Color.parseColor("#606770"));
        root.addView(hint, lp());

        TextView del = new TextView(this);
        del.setText("Delete posts");
        del.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        del.setTextColor(Color.parseColor("#1c1e21"));
        del.setTypeface(null, Typeface.BOLD);
        LinearLayout.LayoutParams dlp = lp();
        dlp.topMargin = dp(24);
        root.addView(del, dlp);

        LinearLayout row2 = row();
        row2.addView(button("All Videos", Color.parseColor("#e53935"),
                deleteListener("video", "all videos")), weight());
        row2.addView(button("All Photos", Color.parseColor("#e53935"),
                deleteListener("photo", "all photos")), weight());
        root.addView(row2, lp());

        LinearLayout row3 = row();
        row3.addView(button("All Text", Color.parseColor("#e53935"),
                deleteListener("text", "all text posts")), weight());
        row3.addView(button("Everything", Color.parseColor("#b71c1c"),
                deleteListener("all", "EVERYTHING")), weight());
        root.addView(row3, lp());

        status = new TextView(this);
        status.setText("Ready.");
        status.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        status.setTypeface(Typeface.MONOSPACE);
        status.setTextColor(Color.parseColor("#1c1e21"));
        status.setBackgroundColor(Color.WHITE);
        status.setPadding(dp(10), dp(10), dp(10), dp(10));
        LinearLayout.LayoutParams slp = lp();
        slp.topMargin = dp(20);
        root.addView(status, slp);

        setContentView(scroll);
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density + 0.5f);
    }

    private String currentBase() {
        String s = serverUrl.getText().toString().trim();
        if (s.length() == 0) {
            s = DEFAULT_SERVER;
        }
        if (!s.contains("://")) {
            s = "http://" + s;
        }
        while (s.endsWith("/")) {
            s = s.substring(0, s.length() - 1);
        }
        getSharedPreferences(PREFS, MODE_PRIVATE).edit().putString("server_url", s).apply();
        return s;
    }

    private LinearLayout.LayoutParams lp() {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        p.bottomMargin = dp(8);
        return p;
    }

    private LinearLayout.LayoutParams weight() {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        p.leftMargin = dp(2);
        p.rightMargin = dp(2);
        return p;
    }

    private LinearLayout row() {
        LinearLayout r = new LinearLayout(this);
        r.setOrientation(LinearLayout.HORIZONTAL);
        return r;
    }

    private Button button(String text, int color, View.OnClickListener listener) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextColor(Color.WHITE);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        b.setBackgroundColor(color);
        b.setPadding(dp(4), 0, dp(4), 0);
        b.setOnClickListener(listener);
        return b;
    }

    private void log(final String line) {
        ui.post(new Runnable() {
            public void run() {
                CharSequence cur = status.getText();
                String s = cur == null ? "" : cur.toString();
                if ("Ready.".equals(s)) {
                    s = "";
                }
                if (s.length() > 4000) {
                    s = s.substring(s.length() - 3000);
                }
                status.setText(s.length() == 0 ? line : s + "\n" + line);
            }
        });
    }

    private String shorten(String s) {
        if (s == null) {
            return "";
        }
        return s.length() > 400 ? s.substring(0, 400) + "..." : s;
    }

    private void clearMessage() {
        ui.post(new Runnable() {
            public void run() {
                message.setText("");
            }
        });
    }

    private void postText() {
        final String m = message.getText().toString().trim();
        if (m.length() == 0) {
            log("Type a message first.");
            return;
        }
        log("Posting text...");
        final String base = currentBase();
        new Thread(new Runnable() {
            public void run() {
                try {
                    String bound = "----retro" + UUID.randomUUID().toString().replace("-", "");
                    String body = "--" + bound + "\r\n"
                            + "Content-Disposition: form-data; name=\"message\"\r\n\r\n"
                            + m + "\r\n--" + bound + "--\r\n";
                    String r = send(base, "POST", "/3/feed",
                            "multipart/form-data; boundary=" + bound,
                            body.getBytes("UTF-8"), null, null);
                    log("Post text -> " + shorten(r));
                    if (r.startsWith("200")) {
                        clearMessage();
                    }
                } catch (Exception e) {
                    log("Post text failed: " + e);
                }
            }
        }).start();
    }

    private void pick(String mime, String kind) {
        pendingKind = kind;
        Intent i = new Intent(Intent.ACTION_GET_CONTENT);
        i.setType(mime);
        i.addCategory(Intent.CATEGORY_OPENABLE);
        try {
            startActivityForResult(
                    Intent.createChooser(i, "video".equals(kind) ? "Pick a video" : "Pick a photo"),
                    REQ_PICK);
        } catch (Exception e) {
            log("No file picker available: " + e);
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQ_PICK || resultCode != RESULT_OK || data == null) {
            return;
        }
        final Uri uri = data.getData();
        if (uri == null) {
            return;
        }
        final String kind = pendingKind == null ? "photo" : pendingKind;
        final String name = displayName(uri, kind);
        final String caption = message.getText().toString().trim();
        final String base = currentBase();
        log("Uploading " + kind + " " + name + " ...");
        new Thread(new Runnable() {
            public void run() {
                uploadMedia(base, kind, name, uri, caption);
            }
        }).start();
    }

    private String displayName(Uri uri, String kind) {
        String name = null;
        Cursor c = null;
        try {
            c = getContentResolver().query(uri,
                    new String[]{OpenableColumns.DISPLAY_NAME}, null, null, null);
            if (c != null && c.moveToFirst()) {
                int idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                if (idx >= 0) {
                    name = c.getString(idx);
                }
            }
        } catch (Exception ignored) {
        } finally {
            if (c != null) {
                c.close();
            }
        }
        if (name == null || name.length() == 0) {
            name = "video".equals(kind) ? "upload.mp4" : "upload.jpg";
        }
        return name;
    }

    private String safeName(String name) {
        String s = name.replaceAll("[^A-Za-z0-9._-]", "_");
        return s.length() == 0 ? "upload.bin" : s;
    }

    private File copyToCache(Uri uri, String safe) throws IOException {
        File out = new File(getCacheDir(), "retro_" + System.currentTimeMillis() + "_" + safe);
        InputStream in = getContentResolver().openInputStream(uri);
        if (in == null) {
            throw new IOException("cannot open selected file");
        }
        FileOutputStream fos = new FileOutputStream(out);
        try {
            byte[] buf = new byte[64 * 1024];
            int n;
            while ((n = in.read(buf)) > 0) {
                fos.write(buf, 0, n);
            }
        } finally {
            try {
                in.close();
            } catch (IOException ignored) {
            }
            try {
                fos.close();
            } catch (IOException ignored) {
            }
        }
        return out;
    }

    private void uploadMedia(String base, String kind, String name, Uri uri, String caption) {
        File tmp = null;
        try {
            String safe = safeName(name);
            tmp = copyToCache(uri, safe);
            String mime = null;
            try {
                ContentResolver cr = getContentResolver();
                mime = cr.getType(uri);
            } catch (Exception ignored) {
            }
            if (mime == null || mime.length() == 0) {
                mime = "video".equals(kind) ? "video/mp4" : "image/jpeg";
            }
            String endpoint = "video".equals(kind) ? "/3/videos" : "/3/photos";
            String bound = "----retro" + UUID.randomUUID().toString().replace("-", "");
            ByteArrayOutputStream head = new ByteArrayOutputStream();
            if (caption.length() > 0) {
                head.write(("--" + bound + "\r\n"
                        + "Content-Disposition: form-data; name=\"message\"\r\n\r\n"
                        + caption + "\r\n").getBytes("UTF-8"));
            }
            head.write(("--" + bound + "\r\n"
                    + "Content-Disposition: form-data; name=\"file\"; filename=\"" + safe + "\"\r\n"
                    + "Content-Type: " + mime + "\r\n\r\n").getBytes("UTF-8"));
            byte[] prefix = head.toByteArray();
            byte[] suffix = ("\r\n--" + bound + "--\r\n").getBytes("UTF-8");
            String r = send(base, "POST", endpoint, "multipart/form-data; boundary=" + bound,
                    prefix, tmp, suffix);
            log("Upload " + kind + " -> " + shorten(r));
            if (r.startsWith("200")) {
                clearMessage();
            }
        } catch (Exception e) {
            log("Upload failed: " + e);
        } finally {
            if (tmp != null) {
                tmp.delete();
            }
        }
    }

    private View.OnClickListener deleteListener(final String type, final String label) {
        return new View.OnClickListener() {
            public void onClick(View v) {
                new AlertDialog.Builder(RetroManagerActivity.this)
                        .setTitle("Delete posts")
                        .setMessage("Delete " + label + " from the server? This cannot be undone.")
                        .setPositiveButton("Delete", new DialogInterface.OnClickListener() {
                            public void onClick(DialogInterface d, int which) {
                                deleteAll(type, label);
                            }
                        })
                        .setNegativeButton("Cancel", null)
                        .show();
            }
        };
    }

    private void deleteAll(final String type, final String label) {
        log("Deleting " + label + " ...");
        final String base = currentBase();
        new Thread(new Runnable() {
            public void run() {
                try {
                    String r = send(base, "POST",
                            "/api/delete_all?type=" + URLEncoder.encode(type, "UTF-8"),
                            "application/x-www-form-urlencoded", new byte[0], null, null);
                    log("Delete " + label + " -> " + shorten(r));
                } catch (Exception e) {
                    log("Delete failed: " + e);
                }
            }
        }).start();
    }

    private String send(String base, String method, String path, String contentType,
                        byte[] body, File file, byte[] tail) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(base + path).openConnection();
        c.setRequestMethod(method);
        c.setConnectTimeout(15000);
        c.setReadTimeout(180000);
        c.setDoOutput(true);
        c.setRequestProperty("Content-Type", contentType);
        long total = (body == null ? 0 : body.length)
                + (file == null ? 0 : file.length())
                + (tail == null ? 0 : tail.length);
        c.setFixedLengthStreamingMode(total);
        OutputStream out = c.getOutputStream();
        try {
            if (body != null) {
                out.write(body);
            }
            if (file != null) {
                InputStream in = new FileInputStream(file);
                try {
                    byte[] buf = new byte[64 * 1024];
                    int n;
                    while ((n = in.read(buf)) > 0) {
                        out.write(buf, 0, n);
                    }
                } finally {
                    in.close();
                }
            }
            if (tail != null) {
                out.write(tail);
            }
            out.flush();
        } finally {
            out.close();
        }
        int code = c.getResponseCode();
        InputStream res = code >= 400 ? c.getErrorStream() : c.getInputStream();
        StringBuilder sb = new StringBuilder();
        if (res != null) {
            ByteArrayOutputStream rb = new ByteArrayOutputStream();
            try {
                byte[] buf = new byte[4096];
                int n;
                while ((n = res.read(buf)) > 0) {
                    rb.write(buf, 0, n);
                }
            } finally {
                res.close();
            }
            sb.append(rb.toString("UTF-8"));
        }
        c.disconnect();
        return code + " " + sb.toString();
    }
}
