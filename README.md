# fb36-retro

Run the 2015 Facebook for Android app (Katana 36.0.0.0.20, May 2015) against a
self-hosted retro backend, plus a 2015-style desktop web client at `/`.

The phone app has no real Facebook data attached to it: login, feed, posting
(text/photo/video), likes, comments and video playback all go to the local
backend. The patched APK points at `http://<your-host>:8090`.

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
  registered as a "Retro Post" launcher icon as a fallback.

## Layout

```
backend/server.py        single-file threaded HTTP backend (stdlib only)
backend/web/index.html   2015-style web page template
build.bat                one-command APK build (wraps tools/build_all.py)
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
payloads instead of deriving it from the request Host header.

State lives in `backend/fb.db` (SQLite) and `backend/media/`; both are created
on first run. Requests are logged to `backend/requests.jsonl`,
`backend/graphql.jsonl`, `backend/variants.jsonl`.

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
build.bat                          :: uses default host 192.168.0.106:8090
build.bat 192.168.0.106:8090       :: or pass host:port positionally
build.bat --host 192.168.0.106:8090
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
Android SDK build-tools with `zipalign`/`apksigner` (auto-detected under
`ANDROID_HOME`, `C:\Android\Sdk` or `%LOCALAPPDATA%\Android\Sdk`), plus
`platforms/android-*/android.jar` and `build-tools/*/lib/d8.jar` for the
manager activity. The build signs with `tools/fb36.keystore` (v1+v2).

Note on dex headroom: `smali_classes2` (classes2.dex) sits exactly at the
65,536 method-reference limit, so new code lives in `smali_classes9` and the
App hook is placed in `DelegatingApplication.onCreate` (classes.dex), which has
plenty of room.

## Notes / limitations

- No push notifications, no real Facebook services, no Meta credentials.
- Delete endpoints have no authentication yet; keep the port on your LAN.
- The 2015 player fails silently on 1080p60 High@4.2 input; transcode with
  ffmpeg to the profile above first (see `backend/media` rules).
