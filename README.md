# fb36-retro

Run the 2015 Facebook for Android app (Katana 36.0.0.0.20, May 2015) against a
self-hosted retro backend, plus a 2015-style desktop web client at `/`.

The phone app has no real Facebook data attached to it: login, feed, posting
(text/photo/video), likes, comments and video playback all go to the local
backend. The patched APK points at `http://<your-host>:8090` (or an
`https://` domain if built that way).

Quick start: `python backend/server.py --port 8090`, then `build.bat <host>:8090`
in this folder, install `fb36-retro.apk`, and open `http://<host>:8090/` on the
PC. Details below.

## What works

- Login / register against the local backend (any email + password creates a
  local user; no Meta credentials are involved).
- News feed over the app's persisted GraphQL surface.
- Posting from the app and from the web page: text, photo, video.
- Video playback: H.264/AAC MP4 streamed with HTTP Range support. Use the
  decoder-safe profile for the 2015 player: H.264 High@3.1, 1280x720, 30 fps,
  yuv420p, AAC-LC 44.1 kHz stereo, `-movflags +faststart`. A thumbnail named
  `<video-basename>.jpg` in `backend/media/` is picked up automatically.
- "Session Expired" on launch fixed in the APK: `MqttConnectionManager.p()` is
  a no-op so the app stops emitting `ACTION_MQTT_NO_AUTH`.
- Web client (`/`) skinned as the 2015 desktop home page: blue bar, left rail,
  feed column, composer, chat panel, likes.
- Delete API for posts (single and by category).
- In-app "Retro" button (floating, bottom-right of the main tabs) opens a
  separate **Retro Post** activity for posting text/photo/video directly to the
  backend and deleting all videos/photos/text/everything. The activity is also
  registered as a "Retro Post" launcher icon as a fallback. Its **Server URL**
  field is editable and saved on the device, so the same APK can post/delete
  against a LAN address, a playit.gg tunnel, or a hosted domain without a
  rebuild (the main Facebook UI still uses the address baked in at build time).

## Using the app (phone)

1. Start the backend on your PC (or host it, see below):
   `python server.py --host 0.0.0.0 --port 8090`
2. Build the APK for the address the phone can reach: run `build.bat` with no
   arguments (it auto-detects this PC's current LAN IP and builds for
   `http://<pc-ip>:8090`), or pass one explicitly:
   `build.bat 192.168.100.116:8090` -> `fb36-retro.apk`
3. Install `fb36-retro.apk` on the phone and open it (uninstall any earlier
   build first if the signature/host changed).
4. Log in — any email + any password creates a local account automatically
   (see [Creating an account](#creating-an-account); no Meta/Facebook signup
   or credentials are involved).
5. Feed/likes/comments/video work in the app. Tap the floating **Retro** button
   (or the **Retro Post** launcher icon) to post text/photo/video or delete all
   videos/photos/text/everything. The **Server URL** box at the top of Retro Post
   can be changed at any time to point at another server.
6. On the PC, open `http://<host>:8090/` for the 2015-style desktop web client.

If the login screen spins forever (and nothing shows up in the backend log), the
phone cannot reach the server baked into the APK. Check first that the PC's LAN
IP didn't change: open `http://<pc-ip>:8090/` in the phone's browser, and if it
doesn't load, rebuild with `build.bat` (auto-detects the current IP) and install
the new APK. Also make sure the phone is on the same Wi-Fi/network and that the
backend was started with `--host 0.0.0.0`.

## Creating an account

Accounts are local rows in `backend/fb.db`; there is no external signup page or
email verification. The backend creates them on demand:

- **From the phone app (normal way)**: on the login screen type any email
  (e.g. `you@example.com`) and any password, then tap **Log In**. If no account
  with that email exists yet, the backend creates it on the spot and logs you
  in. The app's **Create New Account / Sign Up** flow works too: the first
  login after signing up sets the password for that email. Use the same
  email + password when logging back in — once an account has a password, a
  different password is rejected with "Invalid email or password". The display
  name defaults to the part before `@` with dots/underscores turned into spaces
  (`john.doe@example.com` -> "John Doe").
- **From the web client**: no login needed. The **Posting as** box in the
  composer creates/reuses a local user from the name you type (saved as
  `<name>@retro.local`), so just type a name and post.
- **Pre-create with the register endpoint** (optional, e.g. to set a display
  name first), then log in once from the app:

  ```bat
  curl -s -X POST "http://192.168.0.106:8090/method/user.register?email=jane@example.com&firstname=Jane&lastname=Doe"
  ```

  Or create the account directly with a login request:

  ```bat
  curl -s -X POST "http://192.168.0.106:8090/method/auth.login" -d "email=jane@example.com&password=secret123"
  ```

The account list can be seen at `http://<host>:8090/api/state` (`users` array).

## Layout

```
backend/server.py        single-file threaded HTTP backend (stdlib only)
backend/web/index.html   2015-style web page template
build.bat                one-command APK build (wraps tools/build_all.py)
Dockerfile               24/7 backend container (state in /data)
tools/build_all.py       one-shot build: decode, patch, manager, sign
tools/build_apk.py       apktool build + zipalign + sign for a given host:port
tools/build_manager.py   compile the Retro Post activity and wire it in
tools/patch_hosts.py     rewrite API hosts in a decoded Katana tree
tools/patch_smali.py     MQTT no-op smali patch
tools/rename_package.py  retarget manifest to com.fbretro.katana
tools/manager/java/      sources for RetroManagerActivity + RetroOverlay
tools/fb36.keystore      dev signing key (pass: fb36retro, alias: fb36)
device/capture.sh        logcat capture helper
device/unpin.js          certificate-pinning bypass script
```

`re/` (decompiled notes and extracted GraphQL query table) and the decoded
APK tree are intentionally not committed.

## Backend quickstart

No dependencies beyond Python 3.

```
cd backend
python server.py --host 0.0.0.0 --port 8090
```

Optional: `--public http://your.domain:8090` forces the base URL used in
payloads instead of deriving it from the request Host header. The backend also
honors `X-Forwarded-Proto`, `X-Forwarded-Host`, `X-Forwarded-Ssl` and
`CF-Visitor` from reverse proxies/tunnels, plus these environment variables:

- `PORT` - listen port (default 8090), for PaaS/containers
- `FB36_HOST` - bind address (default `0.0.0.0`)
- `PUBLIC_BASE` or `FB36_PUBLIC_URL` - same as `--public`
- `FB36_DATA_DIR` - where `fb.db` and `media/` live (default: `backend/`)

State lives in `backend/fb.db` (SQLite) and `backend/media/`; both are created
on first run. Requests are logged to `backend/requests.jsonl`,
`backend/graphql.jsonl`, `backend/variants.jsonl`.

## Remote access / 24-7 hosting

### Option A: playit.gg tunnel from your PC (easiest)

The 2015 app speaks plain HTTP, so a TCP tunnel works with zero TLS setup.

1. Install the playit.gg agent on the PC running the backend and claim it at
   playit.gg. Create a **TCP** tunnel: local address `127.0.0.1`, local port
   `8090`. playit shows a public address such as `shy-bird.playit.gg:12345`.
2. Start the backend (the Host header from requests already carries the public
   address; `--public` is optional but makes media links explicit):
   `python server.py --host 0.0.0.0 --port 8090 --public http://shy-bird.playit.gg:12345`
3. Web UI: `http://shy-bird.playit.gg:12345/`
4. Phone app: rebuild for the tunnel address once with
   `build.bat shy-bird.playit.gg:12345`. The whole app (login/feed) then works
   from anywhere, even on mobile data. For an already-installed APK, posting and
   deleting still work over the tunnel by opening **Retro Post** and changing
   **Server URL** to `http://shy-bird.playit.gg:12345`.

The PC must stay on while the tunnel is used. If you create a playit HTTP
tunnel (HTTPS address), build with `build.bat https://your-address` instead.

### Option B: Cloudflare Tunnel / HTTPS reverse proxy

Any reverse proxy works: requests carrying `X-Forwarded-Proto: https` and
`X-Forwarded-Host` produce correct media/story URLs automatically. Example
quick tunnel (no account):

```bat
cloudflared tunnel --url http://localhost:8090
```

It prints an `https://xxxx.trycloudflare.com` URL; build the APK with
`build.bat https://xxxx.trycloudflare.com`. Note: the phone must trust the
HTTPS certificate; old Android 7.0 builds may not trust Let's Encrypt roots, so
plain HTTP (Option A or a VPS on port 8090) is the safest for the 2015 app.

### Option C: 24/7 without your PC

Docker is included (`Dockerfile` in this folder). State is stored in `/data`
via `FB36_DATA_DIR`, so mount a volume there to keep posts/media across
restarts:

```bat
docker build -t fb36-retro .
docker run -d --name fb36 --restart unless-stopped -p 8090:8090 -v fb36-data:/data fb36-retro
```

For any server that gives you a public hostname (VPS, Oracle Cloud Always Free
ARM instance, Render/Railway/Fly.io/Koyeb with a persistent disk):

- Run the container or `python3 server.py --port 80` (or 8090) behind Caddy/nginx.
- Set `PUBLIC_BASE=https://your.domain` if the proxy rewrites the Host header.
- On a plain VPS with systemd, run
  `python3 server.py --host 0.0.0.0 --port 8090 --public http://<server-ip>:8090`
  and open port 8090 in the firewall/security list; then `build.bat <server-ip>:8090`.
- Free PaaS tiers often sleep after idle time and/or wipe the filesystem on
  restart (SQLite DB + media are lost) unless you attach a persistent disk. For
  friends to use it 24/7 reliably, use a small VPS/free-tier VM, or keep the
  PC + playit.gg tunnel running.

**InfinityFree / free PHP shared hosting**: not usable for this backend. That
kind of hosting only runs PHP + MySQL scripts on their web servers; it cannot
run this Python HTTP server, SQLite, or long-lived routes. Use Option A or C.

### HTTP API used by the web client / phone

- `GET /` - web feed (2015 desktop skin)
- `POST /web/post` - multipart form: `name`, `message`, `file` (photo/video)
- `POST /web/like` - form: `post=<post_id>`
- `GET /api/state` - users + posts JSON
- `GET /api/feed` - feed JSON
- `POST /api/delete` (or `DELETE /api/delete?id=<post_id>`) - delete one post
- `POST /api/delete_all` - form/query `type=video|photo|text|all`

Deleting removes the post, its likes/comments rows, and its media file
(including the video thumbnail) once nothing else references it.

Posting from the PC with curl (cmd.exe one-liners):

```bat
curl -s -X POST "http://127.0.0.1:8090/3/feed" -F "message=hello from the pc"
curl -s -X POST "http://127.0.0.1:8090/3/photos" -F "message=pic" -F "file=@C:/path/pic.jpg"
curl -s -X POST "http://127.0.0.1:8090/3/videos" -F "message=clip" -F "video=@C:/path/clip.mp4"
```

App requests without a token are attributed to the first local user.

## Rebuilding the APK

`fb36-retro.apk` is a release asset, not part of git history. Rebuild with one
command from this folder (cmd.exe):

```bat
build.bat                               :: auto-detects this PC's LAN IP:8090
build.bat 192.168.100.116:8090          :: or pass host:port explicitly
build.bat shy-bird.playit.gg:12345      :: playit.gg TCP tunnel address
build.bat https://myapp.onrender.com    :: hosted HTTPS domain (builds https:// URLs)
```

The script runs everything and is safe to re-run: decode the stock APK into
`work/decoded_retro` when missing, patch hosts to `http://__FBHOST__/...`,
rename the package to `com.fbretro.katana`, stub MQTT (`p()` -> return-void),
compile the Retro Post activity with javac + d8 + baksmali, inject the overlay
hook, then build, zipalign, sign and verify `fb36-retro.apk`.

Fresh rebuild from the original Katana APK:

```bat
build.bat --fresh --apk C:\path\to\com.facebook.katana-36.0.0.0.20-minAPI21.apk
```

(Without `--apk`, `--fresh` zips the loose stock files in `apk/` and decodes
that.) Requirements: JDK 17+ (or a JDK with `-source 8`), `tools/apktool.jar`,
Android SDK build-tools with `zipalign`/`apksigner`, plus
`platforms/android-*/android.jar` and `build-tools/*/lib/d8.jar` for the
manager activity. The build signs with `tools/fb36.keystore` (v1+v2).

All build paths are relative to the folder you cloned/downloaded the repo
into; nothing points at a fixed user directory. Tools are found automatically:

- **Android SDK**: `ANDROID_HOME` / `ANDROID_SDK_ROOT`, then `adb` on `PATH`,
  then the standard SDK locations (`%LOCALAPPDATA%\Android\Sdk` on Windows,
  `~/Library/Android/sdk` on macOS, `~/Android/Sdk` and `/opt/android-sdk` on
  Linux, `C:\Android\Sdk` as an extra Windows fallback).
- **JDK**: `JAVA_HOME`, then `javac`/`java` on `PATH`, then standard install
  folders (Eclipse Adoptium/Temurin, Oracle JDK, Microsoft, Zulu, Liberica,
  `/usr/lib/jvm`, and the JDK bundled with Android Studio).

If a tool isn't found, install JDK 17+ and the Android SDK command-line
build-tools/platform, or set `JAVA_HOME` and `ANDROID_HOME`.

Note on dex headroom: `smali_classes2` (classes2.dex) sits exactly at the
65,536 method-reference limit, so new code lives in `smali_classes9` and the
App hook is placed in `DelegatingApplication.onCreate` (classes.dex), which has
plenty of room.

## Notes / limitations

- No push notifications, no real Facebook services, no Meta credentials.
- Delete endpoints have no authentication yet; keep the port on your LAN.
- The 2015 player fails silently on 1080p60 High@4.2 input; transcode with
  ffmpeg to the profile above first (see `backend/media` rules).
