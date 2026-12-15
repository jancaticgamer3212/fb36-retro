#!/usr/bin/env python3
"""Retro Facebook (Katana 36, 2015) backend.

Serves the legacy REST/GraphQL surface the app expects plus a browser feed at /.
Storage: SQLite. Media: ./media, streamed with HTTP Range.

Run:
  python server.py --host 0.0.0.0 --port 8090
  python server.py --port 8090 --public http://mydomain.example

Works behind a tunnel or reverse proxy (playit.gg, Cloudflare Tunnel, nginx):
X-Forwarded-Proto / X-Forwarded-Host / CF-Visitor are honored, or set --public
(PUBLIC_BASE / FB36_PUBLIC_URL) to force the external base URL. PaaS style
PORT and FB36_DATA_DIR env vars are supported.
"""

import argparse
import base64
import gzip
import hashlib
import html
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import struct
import threading
import time
import urllib.parse
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("FB36_DATA_DIR") or APP_DIR
os.makedirs(DATA_DIR, exist_ok=True)
DB_FILE = os.path.join(DATA_DIR, "fb.db")
MEDIA_DIR = os.path.join(DATA_DIR, "media")
LOG_FILE = os.path.join(APP_DIR, "requests.jsonl")
GQL_LOG = os.path.join(APP_DIR, "graphql.jsonl")
QUERIES_TSV = os.path.join(APP_DIR, "..", "re", "queries.tsv")
PUBLIC_BASE = ""

SECRET_PARAMS = {"password", "pass", "old_password", "new_password"}
PREFIXES = ("/b-api", "/b-graph", "/graph-video", "/rupload", "/graph", "/api", "/secure", "/h")
RESERVED = {"api", "web", "media", "avatar", "method", "graph", "graphql", "upload",
            "rupload", "video", "secure", "h", "b-api", "b-graph", "graph-video"}
DB = None
DB_LOCK = threading.RLock()
QUERY_NAMES = {}

FEED_QUERIES = re.compile(
    r"NewsFeed|FetchAppFeed|FetchFeed|FeedQuery|FetchNewsFeed|UserTimelineQuery|TimelineQuery",
    re.I,
)
POST_QUERIES = re.compile(
    r"ComposerPublish|FBComposerPublish|PostMutation|CreatePost|StoryCreate|PublishStory",
    re.I,
)
LIKE_QUERY_IDS = {"10153689094056729"}
UNLIKE_QUERY_IDS = {"10153689094061729"}
REACT_QUERY_IDS = {"10153710983696729"}


# ---------------------------------------------------------------- storage

def db():
    global DB
    with DB_LOCK:
        if DB is None:
            DB = sqlite3.connect(DB_FILE, check_same_thread=False)
            DB.row_factory = sqlite3.Row
            DB.executescript(
                """
                CREATE TABLE IF NOT EXISTS users(
                  id INTEGER PRIMARY KEY,
                  email TEXT UNIQUE NOT NULL,
                  name TEXT NOT NULL,
                  password TEXT,
                  token TEXT NOT NULL,
                  xs TEXT NOT NULL,
                  secret TEXT NOT NULL,
                  machine_id TEXT NOT NULL DEFAULT '',
                  created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS posts(
                  id TEXT PRIMARY KEY,
                  user_id INTEGER NOT NULL,
                  message TEXT NOT NULL DEFAULT '',
                  media TEXT,
                  media_type TEXT,
                  created REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS likes(
                  post_id TEXT NOT NULL,
                  user_id INTEGER NOT NULL,
                  created REAL NOT NULL,
                  PRIMARY KEY(post_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS comments(
                  id TEXT PRIMARY KEY,
                  post_id TEXT NOT NULL,
                  user_id INTEGER NOT NULL,
                  message TEXT NOT NULL DEFAULT '',
                  created REAL NOT NULL
                );
                """
            )
            for ddl in (
                "ALTER TABLE users ADD COLUMN fbid TEXT",
                "ALTER TABLE users ADD COLUMN avatar TEXT",
            ):
                try:
                    DB.execute(ddl)
                except sqlite3.OperationalError:
                    pass
            DB.commit()
        return DB


def hash_pw(pw):
    return hashlib.sha256(("fb36:" + (pw or "")).encode("utf-8")).hexdigest()


def fbid_of(row):
    val = row["fbid"] if "fbid" in row.keys() else None
    return val or str(100000000000000 + row["id"])


def new_user(email, password, machine_id, name=None):
    d = db()
    email = email.strip().lower()
    with DB_LOCK:
        row = d.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if row:
            d.execute(
                "UPDATE users SET machine_id=?, fbid=COALESCE(fbid,?) WHERE id=?",
                (machine_id, str(100000000000000 + row["id"]), row["id"]),
            )
            if not row["password"] or row["password"] == hash_pw(""):
                d.execute("UPDATE users SET password=? WHERE id=?", (hash_pw(password), row["id"]))
            d.commit()
            return d.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone()
        nxt = d.execute("SELECT COALESCE(MAX(id),0)+1 FROM users").fetchone()[0]
        name = name or email.split("@")[0].replace(".", " ").replace("_", " ").title() or "User"
        cur = d.execute(
            "INSERT INTO users(email,name,password,token,xs,secret,machine_id,fbid,created)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (
                email,
                name,
                hash_pw(password),
                secrets.token_hex(20),
                secrets.token_hex(16),
                secrets.token_hex(8),
                machine_id,
                str(100000000000000 + nxt),
                time.time(),
            ),
        )
        d.commit()
        return d.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()


def user_by_token(token):
    if not token:
        return None
    return db().execute("SELECT * FROM users WHERE token=?", (token,)).fetchone()


def add_post(user_id, message, media=None, media_type=None, created=None):
    pid = str(100000000000000 + secrets.randbelow(899999999999999))
    with DB_LOCK:
        db().execute(
            "INSERT INTO posts(id,user_id,message,media,media_type,created) VALUES(?,?,?,?,?,?)",
            (pid, user_id, message or "", media, media_type, created or time.time()),
        )
        db().commit()
    return pid


def all_posts(limit=100):
    return db().execute(
        "SELECT p.*, u.name, u.fbid FROM posts p JOIN users u ON u.id=p.user_id"
        " ORDER BY p.created DESC LIMIT ?",
        (limit,),
    ).fetchall()


def delete_posts_by(where, args=()):
    with DB_LOCK:
        rows = db().execute(
            f"SELECT id, media, media_type FROM posts WHERE {where}", args
        ).fetchall()
        for row in rows:
            db().execute("DELETE FROM likes WHERE post_id=?", (row["id"],))
            db().execute("DELETE FROM comments WHERE post_id=?", (row["id"],))
            db().execute("DELETE FROM posts WHERE id=?", (row["id"],))
        db().commit()
        for row in rows:
            media = row["media"]
            if not media:
                continue
            still_used = db().execute(
                "SELECT 1 FROM posts WHERE media=? LIMIT 1", (media,)
            ).fetchone()
            if still_used:
                continue
            names = [media]
            if row["media_type"] == "video":
                names.append(os.path.splitext(media)[0] + ".jpg")
            for name in names:
                try:
                    os.remove(os.path.join(MEDIA_DIR, os.path.basename(name)))
                except OSError:
                    pass
    return [row["id"] for row in rows]



def like_count(pid):
    return db().execute("SELECT COUNT(*) FROM likes WHERE post_id=?", (pid,)).fetchone()[0]


def toggle_like(pid, uid):
    d = db()
    with DB_LOCK:
        row = d.execute("SELECT 1 FROM likes WHERE post_id=? AND user_id=?", (pid, uid)).fetchone()
        if row:
            d.execute("DELETE FROM likes WHERE post_id=? AND user_id=?", (pid, uid))
            liked = False
        else:
            d.execute("INSERT INTO likes(post_id,user_id,created) VALUES(?,?,?)", (pid, uid, time.time()))
            liked = True
        d.commit()
    return liked


def set_like(pid, uid, liked):
    d = db()
    with DB_LOCK:
        row = d.execute("SELECT 1 FROM likes WHERE post_id=? AND user_id=?", (pid, uid)).fetchone()
        if liked and row is None:
            d.execute("INSERT INTO likes(post_id,user_id,created) VALUES(?,?,?)", (pid, uid, time.time()))
        elif not liked and row is not None:
            d.execute("DELETE FROM likes WHERE post_id=? AND user_id=?", (pid, uid))
        d.commit()
    return liked


def comment_count(pid):
    return db().execute("SELECT COUNT(*) FROM comments WHERE post_id=?", (pid,)).fetchone()[0]


def comments_of(pid, limit=25):
    return db().execute(
        "SELECT c.*, u.name, u.fbid FROM comments c JOIN users u ON u.id=c.user_id"
        " WHERE c.post_id=? ORDER BY c.created ASC LIMIT ?",
        (pid, limit),
    ).fetchall()


def add_comment(pid, uid, message):
    cid = str(100000000000000 + secrets.randbelow(899999999999999))
    with DB_LOCK:
        db().execute(
            "INSERT INTO comments(id,post_id,user_id,message,created) VALUES(?,?,?,?,?)",
            (cid, pid, uid, message or "", time.time()),
        )
        db().commit()
    return cid


def post_by_id(pid):
    return db().execute(
        "SELECT p.*, u.name, u.fbid FROM posts p JOIN users u ON u.id=p.user_id WHERE p.id=?",
        (pid,),
    ).fetchone()


def norm_id(raw):
    """Accept 123, 1000123_123, Story:123, base64-wrapped ids."""
    if raw is None:
        return None
    s = urllib.parse.unquote(str(raw)).strip()
    if s.startswith("Story:"):
        s = s[len("Story:"):]
    if s.startswith("t_"):
        s = s[2:]
    s = s.split("?")[0].strip()
    m = re.match(r"^\d+_(\d+)$", s)
    if m:
        return m.group(1)
    if s.isdigit():
        return s
    try:
        dec = base64.b64decode(s + "=" * (-len(s) % 4), validate=False).decode("ascii", "ignore")
    except Exception:
        return None
    m = re.search(r"(\d{8,})$", dec)
    return m.group(1) if m else None


def resolve_post(raw):
    pid = norm_id(raw)
    if pid:
        row = post_by_id(pid)
        if row is not None:
            return row
    return None


def deep_strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from deep_strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from deep_strings(v)


def find_post_in_params(params, qparams):
    for raw in [params.get("feedback_id"), params.get("story_id"), params.get("object_id"),
                params.get("legacy_api_post_id"), params.get("id")]:
        row = resolve_post(raw)
        if row is not None:
            return row
    for s in deep_strings(qparams):
        row = resolve_post(s)
        if row is not None:
            return row
    return None


# ---------------------------------------------------------------- payloads

def base_url(handler):
    if PUBLIC_BASE:
        return PUBLIC_BASE
    hdrs = handler.headers
    host = (hdrs.get("X-Forwarded-Host", "").split(",")[0].strip()
            or hdrs.get("Host")
            or f"{handler.server.server_address[0]}:{handler.server.server_address[1]}")
    proto = hdrs.get("X-Forwarded-Proto", "").split(",")[0].strip().lower()
    if not proto:
        if hdrs.get("X-Forwarded-Ssl", "").lower() == "on" or '"https"' in hdrs.get("CF-Visitor", ""):
            proto = "https"
        else:
            proto = "http"
    if proto not in ("http", "https"):
        proto = "http"
    return f"{proto}://{host}"


def media_url(handler, name):
    return f"{base_url(handler)}/media/{urllib.parse.quote(name)}"


def avatar_url(handler, user_id):
    return f"{base_url(handler)}/avatar/{user_id}.png"


def name_parts(name):
    words = name.split()
    parts, pos = [], 0
    for i, word in enumerate(words):
        start = name.index(word, pos)
        pos = start + len(word)
        if len(words) == 1:
            kind = "first"
        elif i == 0:
            kind = "first"
        elif i == len(words) - 1:
            kind = "last"
        else:
            kind = "middle"
        parts.append({"part": kind, "offset": start, "length": len(word)})
    return parts


def user_payload(user, handler):
    uid = fbid_of(user)
    name = (user["name"] if user is not None else "") or "User"

    def img(size):
        return {
            "__type__": "Image",
            "__typename": "Image",
            "uri": avatar_url(handler, user["id"]),
            "width": size,
            "height": size,
        }

    return {
        "__type__": {"name": "User"},
        "id": uid,
        "name": name,
        "structured_name": {"text": name, "parts": name_parts(name), "locale": "en_US"},
        "email_addresses": [],
        "all_phones": [],
        "is_minor": False,
        "is_mobile_pushable": True,
        "is_partial": False,
        "is_work_user": False,
        "profile_picture_is_silhouette": False,
        "squareProfilePicSmall": img(50),
        "squareProfilePicBig": img(200),
        "squareProfilePicHuge": img(400),
    }


def composer_privacy_options_payload(handler, viewer=None):
    uid = (viewer["id"] if viewer is not None else 1)

    def option(name, type_, value, explanation):
        return {
            "name": name,
            "label": name,
            "explanation": explanation,
            "type": type_,
            "legacy_graph_api_privacy_json": json.dumps({"value": value}),
            # PrivacyOptionsResultFactory rejects options without icon_image.name.
            "icon_image": {
                "name": type_,
                "uri": avatar_url(handler, uid),
                "width": 24,
                "height": 24,
            },
            "is_manual_privacy": False,
            "current_tag_expansion": "NONE",
            "tag_expansion_options": [],
            "included_members": [],
            "excluded_members": [],
        }

    def edge(node, primary, selected):
        return {
            "is_primary": primary,
            "is_currently_selected": selected,
            "is_most_recent": selected,
            "option_type": "BASIC",
            "node": node,
        }

    public = option("Public", "EVERYONE", "EVERYONE", "Anyone on or off Facebook")
    friends = option("Friends", "FRIENDS", "ALL_FRIENDS", "Your friends on Facebook")
    return {
        "viewer": {
            "composer_privacy_options": {
                "edges": [edge(public, True, True), edge(friends, False, False)],
            },
        },
    }


def auth_payload(user, machine_id, handler):
    uid = fbid_of(user)
    expires = int(time.time()) + 60 * 60 * 24 * 365
    host = (handler.headers.get("Host") or "").split(":")[0] or "facebook.com"

    def cookie(name, value, httponly=True):
        return {
            "name": name,
            "value": value,
            "expires": expires,
            "path": "/",
            "domain": host,
            "secure": False,
            "httponly": httponly,
        }

    return {
        "session_key": user["token"],
        "uid": int(uid),
        "secret": user["secret"],
        "access_token": user["token"],
        "machine_id": machine_id or user["machine_id"],
        "confirmed": True,
        "session_cookies": [
            cookie("c_user", uid, False),
            cookie("xs", user["xs"]),
            cookie("fr", secrets.token_hex(12)),
            cookie("datr", secrets.token_hex(10)),
        ],
    }


def feedback_payload(post, viewer, handler, likes, viewer_liked, ncomments=None):
    pid = post["id"]
    uid = post["fbid"] or str(100000000000000 + post["user_id"])
    if ncomments is None:
        ncomments = comment_count(pid)
    if likes and viewer_liked:
        if likes > 1:
            sentence = "You and %d %s like this." % (likes - 1, "other" if likes == 2 else "others")
        else:
            sentence = "You like this."
        viewer_sentence = "You like this."
        not_like_sentence = "Unlike"
    else:
        sentence = ("%d %s like this." % (likes, "person" if likes == 1 else "people")) if likes else ""
        viewer_sentence = "Like"
        not_like_sentence = "Like"
    comments = [
        comment_payload(row, handler) for row in comments_of(pid)
    ]
    return {
        "__type__": "Feedback",
        "__typename": "Feedback",
        "id": pid,
        "legacy_api_post_id": f"{uid}_{pid}",
        "url": f"{base_url(handler)}/story/{pid}",
        "can_viewer_comment": True,
        "can_viewer_comment_with_photo": True,
        "can_viewer_like": True,
        "can_viewer_react": True,
        "can_viewer_subscribe": True,
        "does_viewer_like": viewer_liked,
        "is_viewer_subscribed": False,
        "likers": {"count": likes},
        "like_sentence": {"text": sentence},
        "viewer_likes_sentence": {"text": viewer_sentence},
        "viewer_does_not_like_sentence": {"text": not_like_sentence},
        "viewer_reaction": "LIKE" if viewer_liked else "NONE",
        "comments": {"count": ncomments, "total_count": ncomments},
        "top_level_comments": {"count": ncomments, "total_count": ncomments},
        "most_recent_top_level_comments": comments,
    }


def comment_payload(row, handler):
    uid = row["fbid"] or str(100000000000000 + row["user_id"])
    author = {
        "__type__": "User",
        "__typename": "User",
        "id": uid,
        "name": row["name"],
        "profile_picture": {"uri": avatar_url(handler, row["user_id"])},
    }
    return {
        "__type__": "Comment",
        "__typename": "Comment",
        "id": row["id"],
        "url": f"{base_url(handler)}/comment/{row['id']}",
        "body": {"__type__": "TextWithEntities", "text": row["message"]},
        "message": {"text": row["message"]},
        "created_time": int(row["created"]),
        "author": author,
        "can_viewer_delete": True,
        "can_viewer_edit": True,
        "feedback": {
            "__type__": "Feedback",
            "__typename": "Feedback",
            "id": row["id"],
            "does_viewer_like": False,
            "can_viewer_like": True,
            "can_viewer_comment": True,
            "likers": {"count": 0},
            "comments": {"count": 0},
        },
    }


def story_payload(post, viewer, handler, likes=0, viewer_liked=False):
    uid = post["fbid"] or str(100000000000000 + post["user_id"])
    attachments = None
    if post["media"] and post["media_type"] == "video":
        url = media_url(handler, post["media"])
        video = {
            "__type__": "Video",
            "__typename": "Video",
            "id": post["id"],
            "is_playable": True,
            "playable_url": url,
            "playable_url_hd": url,
            "preferred_playable_url": url,
            "url": url,
            "width": 640,
            "height": 360,
            "playable_duration_in_ms": 0,
            "videoThumbnail": {"uri": url, "width": 640, "height": 360},
            "image": {"uri": url, "width": 640, "height": 360},
            "owner": {
                "__type__": "User", "__typename": "User",
                "id": uid, "name": post["name"],
                "profile_picture": {"uri": avatar_url(handler, post["user_id"])},
            },
        }
        attachments = [{
            "__type__": "VideoAttachment",
            "__typename": "VideoAttachment",
            "url": url,
            "media": video,
            "target": video,
            "style_list": ["photo"],
        }]
    elif post["media"]:
        url = media_url(handler, post["media"])
        photo = {
            "__type__": "Photo",
            "__typename": "Photo",
            "id": post["id"],
            "url": url,
            "image": {"uri": url, "width": 720, "height": 720},
            "imageHigh": {"uri": url, "width": 720, "height": 720},
            "owner": {
                "__type__": "User", "__typename": "User",
                "id": uid, "name": post["name"],
                "profile_picture": {"uri": avatar_url(handler, post["user_id"])},
            },
        }
        attachments = [{
            "__type__": "PhotoAttachment",
            "__typename": "PhotoAttachment",
            "url": url,
            "media": photo,
            "target": photo,
            "style_list": ["photo"],
        }]

    story = {
        "__type__": "Story",
        "__typename": "Story",
        "id": post["id"],
        "story_id": post["id"],
        "legacy_api_story_id": f"{uid}_{post['id']}",
        "url": f"{base_url(handler)}/story/{post['id']}",
        "creation_time": int(post["created"]),
        "message": {"__type__": "TextWithEntities", "text": post["message"]},
        "actors": [{
            "__type__": "User",
            "__typename": "User",
            "id": uid,
            "name": post["name"],
            "profile_picture": {"uri": avatar_url(handler, post["user_id"])},
        }],
        "attachments": attachments,
        "feedback": feedback_payload(post, viewer, handler, likes, viewer_liked),
        "privacy_scope": {"value": "EVERYONE", "description": "Public"},
        "privacy": {"value": "EVERYONE"},
        "is_hidden": False,
        "can_viewer_remove": viewer is not None and viewer["id"] == post["user_id"],
        "can_viewer_delete": viewer is not None and viewer["id"] == post["user_id"],
        "to": {"__type__": "Profile", "id": uid, "name": post["name"]},
    }
    return story


def graphql_image(handler, user_id, size):
    return {"uri": avatar_url(handler, user_id), "width": size, "height": size}


def graphql_actor(user_id, fbid, name, handler, size=50):
    return {
        "__type__": {"name": "User"},
        "id": fbid,
        "name": name,
        "profile_picture": graphql_image(handler, user_id, size),
    }


ATTACHMENT_VARIANTS = [
    "full",
    "no_target",
    "no_style",
    "mediaonly",
    "media_style",
    "media_style_target",
    "photo_media",
    "none",
]
VARIANT_LOG = os.path.join(APP_DIR, "variants.jsonl")
VARIANT_LOCK = threading.Lock()
VARIANT_STATE = {"index": 0}


def pick_attachment_variant():
    try:
        with open(os.path.join(APP_DIR, "rotate.txt")) as f:
            enabled = f.read().strip().lower() in ("on", "1", "rotate", "yes")
    except OSError:
        enabled = False
    if not enabled:
        return "full"
    with VARIANT_LOCK:
        idx = VARIANT_STATE["index"] % len(ATTACHMENT_VARIANTS)
        VARIANT_STATE["index"] += 1
    return ATTACHMENT_VARIANTS[idx]


def log_variant(pid, variant):
    try:
        with open(VARIANT_LOG, "a") as f:
            f.write(json.dumps({"t": round(time.time(), 3), "post": pid, "variant": variant}) + "\n")
    except OSError:
        pass


def graphql_attachment(post, handler, variant="full"):
    if not post["media"]:
        return None
    pid = post["id"]
    uid = post["fbid"] or str(100000000000000 + post["user_id"])
    url = media_url(handler, post["media"])
    owner = graphql_actor(post["user_id"], uid, post["name"], handler)
    if post["media_type"] == "video":
        thumb_name = os.path.splitext(post["media"])[0] + ".jpg"
        thumb = (media_url(handler, thumb_name)
                 if os.path.isfile(os.path.join(MEDIA_DIR, thumb_name)) else url)
        image = {"uri": thumb, "width": 640, "height": 360}
        media = {
            "__type__": {"name": "Video"},
            "id": pid,
            "url": url,
            "width": 640,
            "height": 360,
            "is_playable": True,
            "is_age_restricted": False,
            "playable_url": url,
            "playableUrlHdString": url,
            "preferredPlayableUrlString": url,
            "playable_duration_in_ms": 5000,
            "image": image,
            "imageBlurred": image,
            "imageLargeAspect": image,
            "animated_image": None,
            "owner": owner,
        }
        style = ["video"]
    else:
        media = {
            "__type__": {"name": "Photo"},
            "id": pid,
            "url": url,
            "width": 720,
            "height": 720,
            "image": {"uri": url, "width": 720, "height": 720},
            "imageHigh": {"uri": url, "width": 720, "height": 720},
            "imageLargeAspect": {"uri": url, "width": 720, "height": 720},
            "owner": owner,
        }
        style = ["photo"]
    att = {
        "title": "",
        "subtitle": None,
        "description": None,
        "url": f"{base_url(handler)}/story/{pid}",
        "source": {"text": ""},
        "style_list": style,
        "media_reference_token": None,
        "properties": [],
        "action_links": [],
        "subattachments": [],
        "media": media,
        "target": media,
    }
    log_variant(pid, variant)
    if variant == "none":
        return None
    if variant == "mediaonly":
        return {"media": media}
    if variant == "media_style":
        return {"media": media, "style_list": style}
    if variant == "media_style_target":
        return {"media": media, "style_list": style, "target": media}
    if variant == "no_target":
        att.pop("target", None)
    elif variant == "no_style":
        att.pop("style_list", None)
    elif variant == "photo_media":
        att["media"] = dict(media, **{"__type__": {"name": "Photo"}})
        att["target"] = att["media"]
        att["style_list"] = ["photo"]
    return att


def graphql_feedback(post, viewer, handler, likes, viewer_liked):
    pid = post["id"]
    uid = post["fbid"] or str(100000000000000 + post["user_id"])
    ncomments = comment_count(pid)
    return {
        "id": pid,
        "legacy_api_post_id": f"{uid}_{pid}",
        "can_viewer_like": True,
        "can_viewer_comment": True,
        "can_viewer_comment_with_photo": True,
        "can_viewer_comment_with_sticker": True,
        "can_viewer_subscribe": True,
        "can_viewer_react": True,
        "does_viewer_like": viewer_liked,
        "is_viewer_subscribed": False,
        "viewer_reaction": "LIKE" if viewer_liked else "NONE",
        "comments": {"count": ncomments},
        "top_level_comments": {"count": ncomments},
        "likers": {"count": likes},
        "reactors": {"count": likes},
        "viewer_acts_as_page": None,
        "comments_mirroring_domain": None,
    }


def graphql_story_payload(post, viewer, handler, likes=0, viewer_liked=False, variant="full"):
    pid = post["id"]
    uid = post["fbid"] or str(100000000000000 + post["user_id"])
    author = graphql_actor(post["user_id"], uid, post["name"], handler)
    can_delete = viewer is not None and viewer["id"] == post["user_id"]
    attachment = graphql_attachment(post, handler, variant)
    return {
        "__type__": {"name": "Story"},
        "id": pid,
        "cache_id": pid,
        "legacy_api_story_id": f"{uid}_{pid}",
        "creation_time": int(post["created"]),
        "url": f"{base_url(handler)}/story/{pid}",
        "title": {"text": ""},
        "message": {"text": post["message"] or "", "ranges": []},
        "actors": [author],
        "tracking": "",
        "privacy_scope": {"label": "Public", "type": "EVERYONE", "can_viewer_edit": False},
        "save_info": None,
        "substory_count": 0,
        "attachments": [attachment] if attachment else [],
        "to": {
            "__type__": {"name": "User"},
            "id": uid,
            "name": post["name"],
            "profile_picture": graphql_image(handler, post["user_id"], 50),
        },
        "with_tags": {"nodes": []},
        "action_links": [],
        "attached_action_links": [],
        "attached_story": None,
        "all_substories": {
            "remaining_count": 0,
            "nodes": [],
            "page_info": {"end_cursor": None, "has_next_page": False},
        },
        "followup_feed_units": {"available_actions": [], "edges": []},
        "feedback": graphql_feedback(post, viewer, handler, likes, viewer_liked),
        "feedback_context": {"read_likelihood": 0},
        "seen_state": "SEEN_AND_READ",
        "is_see_first_bumped": False,
        "can_viewer_delete": can_delete,
        "can_viewer_edit": False,
        "can_viewer_edit_tag": False,
        "can_viewer_edit_post_privacy": False,
        "can_viewer_append_photos": False,
        "translation_available_for_viewer": False,
        "hideable_token": "",
    }


def graphql_feed_payload(viewer, handler, root="news_feed"):
    variant = pick_attachment_variant()
    edges = []
    for p in all_posts():
        liked = False
        if viewer is not None:
            liked = bool(db().execute(
                "SELECT 1 FROM likes WHERE post_id=? AND user_id=?",
                (p["id"], viewer["id"]),
            ).fetchone())
        edges.append({
            "cursor": p["id"],
            "sort_key": str(p["created"]),
            "ranking_weight": 1.0,
            "deduplication_key": p["id"],
            "is_in_low_engagement_block": False,
            "bump_reason": None,
            "node": graphql_story_payload(p, viewer, handler, like_count(p["id"]), liked, variant),
        })
    page_info = {
        "has_next_page": False,
        "has_previous_page": False,
        "end_cursor": None,
        "start_cursor": None,
    }
    return {
        "viewer": {
            root: {
                "edges": edges,
                "page_info": page_info,
                "low_engagement_deduplication_keys": [],
                "debug_info": None,
            },
        },
    }


def feed_payload(viewer, handler, root="news_feed"):
    edges = []
    for p in all_posts():
        liked = False
        if viewer is not None:
            liked = bool(db().execute(
                "SELECT 1 FROM likes WHERE post_id=? AND user_id=?", (p["id"], viewer["id"])
            ).fetchone())
        story = story_payload(p, viewer, handler, like_count(p["id"]), liked)
        edges.append({
            "__type__": "NewsFeedEdge",
            "__typename": "NewsFeedEdge",
            "cursor": p["id"],
            "node": story,
            "sort_key": p["created"],
            "ranking_weight": 1.0,
            "deduplication_key": p["id"],
            "is_in_low_engagement_block": False,
            "bump_reason": None,
        })
    return {
        "viewer": {
            "__type__": "User",
            "__typename": "User",
            "id": fbid_of(viewer) if viewer is not None else "0",
            "name": viewer["name"] if viewer is not None else "Guest",
            "profile_picture": {"uri": avatar_url(handler, viewer["id"])} if viewer is not None else None,
            root: {
                "__type__": "NewsFeedConnection",
                "__typename": "NewsFeedConnection",
                "edges": edges,
                "page_info": {
                    "__type__": "PageInfo",
                    "has_next_page": False,
                    "has_previous_page": False,
                    "end_cursor": edges[-1]["cursor"] if edges else None,
                    "start_cursor": edges[0]["cursor"] if edges else None,
                },
                "low_engagement_deduplication_keys": {"keys": []},
                "debug_info": None,
            },
        },
    }


# ---------------------------------------------------------------- assets / queries

def load_query_names():
    try:
        with open(QUERIES_TSV, encoding="utf-8") as fh:
            next(fh, None)
            for line in fh:
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 2 and parts[0]:
                    QUERY_NAMES[parts[0]] = parts[1]
    except OSError:
        pass


def solid_png(r, g, b):
    """8x8 solid PNG, no dependencies."""
    w = h = 8
    raw = b"".join(b"\x00" + bytes([r, g, b]) * w for _ in range(h))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


# ---------------------------------------------------------------- multipart

def parse_multipart(ctype, body):
    m = re.search(r"boundary=(?:\"([^\"]+)\"|([^;]+))", ctype or "")
    if not m:
        return {}
    boundary = (m.group(1) or m.group(2)).strip().encode()
    out = {}
    for part in body.split(b"--" + boundary):
        if part.startswith(b"--"):
            continue
        part = part.strip(b"\r\n")
        if not part or b"\r\n\r\n" not in part:
            continue
        head, data = part.split(b"\r\n\r\n", 1)
        if data.endswith(b"\r\n"):
            data = data[:-2]
        text = head.decode("utf-8", "replace")
        nm = re.search(r'name="([^"]*)"', text)
        fn = re.search(r'filename="([^"]*)"', text)
        if nm:
            out[nm.group(1)] = (fn.group(1) if fn else None, data)
    return out


def save_upload(filename, data, user_id):
    ext = os.path.splitext(filename or "")[1].lower()
    kind = "video" if ext in (".mp4", ".m4v", ".mov", ".3gp", ".webm", ".mkv") else "photo"
    name = f"{user_id}-{secrets.token_hex(8)}{ext or ('.mp4' if kind == 'video' else '.jpg')}"
    os.makedirs(MEDIA_DIR, exist_ok=True)
    with open(os.path.join(MEDIA_DIR, name), "wb") as fh:
        fh.write(data)
    return name, kind


def existing_media(value):
    name = os.path.basename(urllib.parse.unquote(str(value or "")))
    if name and os.path.isfile(os.path.join(MEDIA_DIR, name)):
        kind = "video" if name.lower().endswith((".mp4", ".m4v", ".mov", ".3gp", ".webm", ".mkv")) else "photo"
        return name, kind
    return None, None


# ---------------------------------------------------------------- server

class Handler(BaseHTTPRequestHandler):
    server_version = "fb36/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    # -------- io helpers

    def _read_body(self):
        enc = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in enc:
            chunks = []
            while True:
                line = self.rfile.readline().strip()
                try:
                    n = int(line.split(b";")[0], 16)
                except ValueError:
                    break
                if n == 0:
                    self.rfile.readline()
                    break
                chunks.append(self.rfile.read(n))
                self.rfile.read(2)
            body = b"".join(chunks)
        else:
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else b""
        ce = (self.headers.get("Content-Encoding") or "").lower()
        if body and "gzip" in ce:
            try:
                body = gzip.decompress(body)
            except OSError:
                pass
        elif body and "deflate" in ce:
            try:
                body = zlib.decompress(body)
            except zlib.error:
                pass
        return body

    def _params(self, body):
        raw_ctype = self.headers.get("Content-Type") or ""
        ctype = raw_ctype.lower()
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query, keep_blank_values=True)
        params = {k: v[-1] for k, v in qs.items()}
        if "application/json" in ctype and body:
            try:
                data = json.loads(body)
                if isinstance(data, dict):
                    params.update({k: v for k, v in data.items() if not isinstance(v, (dict, list))})
            except ValueError:
                pass
        elif "multipart/form-data" in ctype:
            for k, (fn, data) in parse_multipart(raw_ctype, body).items():
                if fn is None:
                    params[k] = data.decode("utf-8", "replace")
        elif body:
            try:
                form = urllib.parse.parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)
                params.update({k: v[-1] for k, v in form.items()})
            except Exception:
                pass
        return params

    def _log(self, params):
        safe = {k: v for k, v in params.items() if k not in SECRET_PARAMS}
        rec = {
            "t": round(time.time(), 3),
            "method": self.command,
            "path": self.path,
            "ctype": self.headers.get("Content-Type"),
            "params": {k: (v[:2000] if isinstance(v, str) else v) for k, v in safe.items()},
        }
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not getattr(self, '_head', False):
            self.wfile.write(data)

    def _text(self, text, code=200, ctype="text/html; charset=utf-8"):
        data = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if not getattr(self, '_head', False):
            self.wfile.write(data)

    def _redirect(self, where):
        self.send_response(303)
        self.send_header("Location", where)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _user(self, params):
        return user_by_token(params.get("access_token") or params.get("session_key"))

    # -------- routing

    def do_GET(self):
        self._dispatch(b"")

    def do_POST(self):
        self._dispatch(self._read_body())

    def do_PUT(self):
        self._dispatch(self._read_body())

    def do_DELETE(self):
        self._dispatch(b"")

    def do_HEAD(self):
        self._head = True
        self._dispatch(b"")

    def _dispatch(self, body):
        raw = urllib.parse.urlparse(self.path).path
        params = self._params(body)
        self._log(params)

        if params.get("batch"):
            return self._batch(params)

        native = (raw in ("/", "/index.html", "/admin", "/api/feed", "/api/state",
                          "/api/delete", "/api/delete_all", "/web/post", "/web/like")
                  or raw.startswith(("/media/", "/avatar/")))
        upload = raw.startswith(("/upload", "/rupload", "/video", "/media/upload"))
        path = raw
        if not native:
            for pref in PREFIXES:
                if path == pref or path.startswith(pref + "/"):
                    path = path[len(pref):] or "/"
                    break

        try:
            if path.endswith("/method/auth.login") or path in ("/auth/login", "/method/auth.login"):
                return self._auth_login(params)
            if path.endswith("/method/user.register"):
                return self._register(params)
            if path.endswith("/method/auth.logout") or path == "/auth/logout":
                return self._json({"success": True})
            if path == "/graphql" or path.endswith("/graphql"):
                return self._graphql(params)
            m = re.match(r"^/([^/]+)/(feed|comments|likes|photos|videos)$", path)
            if m and m.group(1) not in RESERVED:
                return self._legacy_object(m.group(1), m.group(2), body, params)
            if path.startswith("/method/") or path.startswith("/method."):
                return self._json({})
            if upload:
                return self._upload(body, params)
            if path == "/media" or path.startswith("/media/"):
                return self._serve_media(path[len("/media/"):])
            if path.startswith("/avatar/"):
                return self._serve_avatar(path[len("/avatar/"):])
            if path == "/api/feed":
                return self._json(feed_payload(self._user(params), self))
            if path == "/api/state":
                return self._api_state()
            if path == "/api/delete":
                return self._api_delete(params)
            if path == "/api/delete_all":
                return self._api_delete_all(params)
            if path == "/web/post":
                return self._web_post(body, params)
            if path == "/web/like":
                return self._web_like(params)
            if path == "/admin":
                return self._admin_page()
            if path in ("/", "/index.html"):
                return self._web_page()
            return self._json({})
        except BrokenPipeError:
            pass
        except Exception as exc:
            try:
                self._json({"error": {"code": 1, "description": f"{type(exc).__name__}: {exc}"}}, code=500)
            except Exception:
                pass

    # -------- handlers

    def _auth_login(self, params):
        code, obj = self._auth_login_obj(params)
        self._json(obj, code)

    def _auth_login_obj(self, params):
        email = (params.get("email") or "").strip().lower()
        password = params.get("password") or ""
        machine_id = params.get("machine_id") or ""
        if not email:
            return 400, {"error_code": 1, "error_msg": "Invalid email or password",
                         "error_subcode": 1348131}
        existing = db().execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        stored = (existing["password"] if existing is not None else "") or ""
        if stored and stored != hash_pw("") and hash_pw(password) != stored:
            return 400, {"error_code": 1, "error_msg": "Invalid email or password",
                         "error_subcode": 1348131}
        user = new_user(email, password, machine_id or secrets.token_hex(8))
        return 200, auth_payload(user, machine_id, self)

    def _register(self, params):
        code, obj = self._register_obj(params)
        self._json(obj, code)

    def _register_obj(self, params):
        email = (params.get("email") or params.get("phone") or "").strip().lower()
        name = " ".join(x.strip() for x in (params.get("firstname"), params.get("lastname"))
                        if x and x.strip())
        if email:
            new_user(email, "", params.get("device_id") or secrets.token_hex(8),
                     name=name or None)
        return 200, {"success": 1, "error_code": 0}

    def _upload(self, body, params):
        self._json(self._upload_obj(body, params))

    def _upload_obj(self, body, params):
        files = parse_multipart(self.headers.get("Content-Type") or "", body)
        viewer = self._user(params) or db().execute("SELECT * FROM users ORDER BY id LIMIT 1").fetchone()
        if viewer is None:
            viewer = new_user("admin@retro.local", "", "admin", name="Admin")
        for key in ("file", "video", "source", "media", "upload"):
            if key in files and files[key][1]:
                fn, data = files[key]
                name, kind = save_upload(fn, data, viewer["id"])
                return {
                    "id": name, "video_id": name, "photo_id": name,
                    "success": True, "error_code": 0,
                    "uri": media_url(self, name), "url": media_url(self, name),
                    "media_type": kind,
                }
        return {"success": True, "error_code": 0}

    def _graphql(self, params):
        self._json(self._graphql_obj(params))

    def _graphql_obj(self, params):
        qids = []
        raw_q = params.get("q") or ""
        viewer = self._user(params)
        if viewer is None:
            viewer = db().execute("SELECT * FROM users ORDER BY id LIMIT 1").fetchone()

        if raw_q:
            try:
                parsed = json.loads(raw_q)
                if isinstance(parsed, list):
                    qids = [str(x.get("query_id") or "") for x in parsed if isinstance(x, dict)]
            except ValueError:
                pass

        query_id = params.get("query_id") or (qids[0] if qids else "")
        name = (params.get("query_name") or params.get("fb_api_req_friendly_name")
                or QUERY_NAMES.get(query_id, ""))
        doc = raw_q if raw_q.startswith(("Query ", "query ", "mutation ")) else ""

        try:
            with open(GQL_LOG, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "t": round(time.time(), 3),
                    "query_id": query_id,
                    "query_name": name,
                    "query_params": params.get("query_params"),
                    "q": raw_q[:4000],
                    "all": {k: (v[:4000] if isinstance(v, str) else v)
                            for k, v in params.items() if k not in SECRET_PARAMS},
                }, ensure_ascii=False) + "\n")
        except OSError:
            pass

        blob = (name + " " + doc + " " + raw_q).lower()
        qparams = {}
        try:
            if params.get("query_params"):
                qparams = json.loads(params["query_params"])
        except ValueError:
            pass

        if "_parse_error" in blob:
            return {}

        if viewer is None:
            viewer = new_user("admin@retro.local", "", "admin", name="Admin")

        client_mutation_id = ""
        for s in deep_strings(qparams):
            if s.startswith("client:") or re.fullmatch(r"\d{8,}", s or ""):
                client_mutation_id = s
                break

        # --- logged-in viewer (GetLoggedInUserQuery)
        if (query_id == "10153437257771729" or "GetLoggedInUserQuery" in name
                or "GetLoggedInUser" in (params.get("fb_api_req_friendly_name") or "")):
            return {"viewer": {"actor": user_payload(viewer, self), "is_fb_employee": False}}

        # --- like / unlike / react mutations
        if (query_id in LIKE_QUERY_IDS or "feedback_like" in doc
                or "FBFeedbackLikeCoreMutation" in name):
            post = find_post_in_params(params, qparams)
            if post is not None:
                set_like(post["id"], viewer["id"], True)
                fb = feedback_payload(post, viewer, self, like_count(post["id"]), True)
                return ({
                    "feedback_like": {"feedback": fb},
                    "client_mutation_id": client_mutation_id,
                })
            return ({"feedback_like": {"feedback": None}})

        if (query_id in UNLIKE_QUERY_IDS or "feedback_unlike" in doc
                or "FBFeedbackUnlikeCoreMutation" in name):
            post = find_post_in_params(params, qparams)
            if post is not None:
                set_like(post["id"], viewer["id"], False)
                fb = feedback_payload(post, viewer, self, like_count(post["id"]), False)
                return ({
                    "feedback_unlike": {"feedback": fb},
                    "client_mutation_id": client_mutation_id,
                })
            return ({"feedback_unlike": {"feedback": None}})

        if query_id in REACT_QUERY_IDS or "feedback_react" in doc:
            post = find_post_in_params(params, qparams)
            if post is not None:
                set_like(post["id"], viewer["id"], True)
                fb = feedback_payload(post, viewer, self, like_count(post["id"]), True)
                return ({
                    "feedback_react": {"feedback": fb},
                    "client_mutation_id": client_mutation_id,
                })
            return ({"feedback_react": {"feedback": None}})

        # --- comment mutations (usually legacy POST /<id>/comments instead)
        if "comment_create" in doc or "AddComment" in name:
            post = find_post_in_params(params, qparams)
            message = next((s for s in deep_strings(qparams)
                            if isinstance(s, str) and len(s) > 0), "")
            if post is not None and message:
                cid = add_comment(post["id"], viewer["id"], message)
                row = db().execute(
                    "SELECT c.*, u.name, u.fbid FROM comments c JOIN users u ON u.id=c.user_id"
                    " WHERE c.id=?", (cid,)).fetchone()
                fb = feedback_payload(post, viewer, self, like_count(post["id"]), False)
                return ({
                    "comment_create_shim": {
                        "comment": comment_payload(row, self),
                        "feedback": fb,
                    },
                    "client_mutation_id": client_mutation_id,
                })
            return ({"comment_create_shim": {"comment": None}})

        # --- composer publish (GraphQL path; REST path is /<id>/feed)
        if POST_QUERIES.search(name) or "composer_publish" in doc:
            message = ""
            for s in deep_strings(qparams):
                if isinstance(s, str) and len(s) > 3:
                    message = s
                    break
            pid = add_post(viewer["id"], message)
            return ({
                "story_id": pid, "id": pid, "success": True,
                "composer_publish": {"story": {"id": pid}},
                "client_mutation_id": client_mutation_id,
            })

        if "ViewerStatusIconDataQuery" in name or "NowViewerStatus" in name:
            actor = None
            if viewer is not None:
                actor = graphql_actor(viewer["id"], fbid_of(viewer), viewer["name"],
                                      self, 50)
            return ({
                "viewer": {
                    "actor": actor,
                    "now_updates": {"nodes": []},
                    "now_feed": {"nodes": []},
                },
            })

        if "AdminedPages" in name:
            return ({
                "viewer": {
                    "admined_pages": {"count": 0, "nodes": []},
                },
            })

        if "ComposerPrivacyOptions" in name or "composer_privacy_options" in doc:
            return (composer_privacy_options_payload(self, viewer))

        if "StickerPacks" in name or "sticker_store" in doc:
            empty = {"nodes": [], "page_info": {"has_next_page": False, "end_cursor": None}}
            return ({
                "viewer": {
                    "sticker_store": {
                        "tray_packs": dict(empty),
                        "owned_packs": dict(empty),
                        "available_packs": dict(empty),
                    },
                },
            })

        if "AppFeed" in name:
            return ({
                "viewer": {
                    "__type__": {"name": "User"},
                    "id": fbid_of(viewer),
                    "name": viewer["name"],
                    "more_apps": {"edges": [], "page_info": {"has_next_page": False}},
                },
            })

        if FEED_QUERIES.search(name) or "news_feed" in doc:
            root = "news_feed"
            m = re.search(r"viewer\(\)\{(\w+)", doc)
            if m:
                root = m.group(1)
            return (graphql_feed_payload(viewer, self, root))

        return {}

    # -------- batched API requests

    def _batch(self, params):
        try:
            items = json.loads(params.get("batch") or "[]")
        except ValueError:
            return self._json([])
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list):
            return self._json([])
        stream = (params.get("streamable_json_response") == "true"
                  or params.get("flush") == "1")
        outer = {k: params[k] for k in ("access_token", "session_key", "format")
                 if params.get(k)}
        results, keyed = [], {}
        named = {}
        for it in items:
            if not isinstance(it, dict):
                continue
            rel = it.get("relative_url") or "/graphql"
            method = (it.get("method") or "GET").upper()
            sub_body = it.get("body") or ""
            if isinstance(sub_body, dict):
                sub_body = json.dumps(sub_body)
            sub_params = dict(outer)
            path = rel
            if "?" in rel:
                path, qs = rel.split("?", 1)
                sub_params.update({k: v[-1] for k, v in urllib.parse.parse_qs(
                    qs, keep_blank_values=True).items()})
            if sub_body:
                if sub_body.lstrip().startswith("{"):
                    try:
                        sd = json.loads(sub_body)
                        if isinstance(sd, dict):
                            sub_params.update({k: v for k, v in sd.items()
                                               if not isinstance(v, (dict, list))})
                    except ValueError:
                        pass
                else:
                    sub_params.update({k: v[-1] for k, v in urllib.parse.parse_qs(
                        sub_body, keep_blank_values=True).items()})
            for key, val in list(sub_params.items()):
                m = re.fullmatch(r"\{result=([^:}]+):\$\.(\w+)\}", val) if isinstance(val, str) else None
                if m:
                    src = named.get(m.group(1)) or {}
                    got = src.get(m.group(2))
                    sub_params[key] = got if isinstance(got, str) else (
                        json.dumps(got) if got is not None else "")
            try:
                code, obj = self._batch_obj(path, method, sub_body.encode("utf-8"), sub_params)
            except Exception as exc:
                code, obj = 500, {"error": {"code": 1, "description": f"{type(exc).__name__}: {exc}"}}
            name = it.get("name") or ""
            if isinstance(obj, dict):
                named[name] = obj
            if stream:
                keyed[name] = {"code": code,
                               "body": json.dumps(obj, ensure_ascii=False)}
            else:
                results.append({"name": name, "code": code,
                                "body": json.dumps(obj, ensure_ascii=False)})
        self._json(keyed if stream else results)

    def _batch_obj(self, path, method, body, params):
        p = path or "/"
        for pref in PREFIXES:
            if p == pref or p.startswith(pref + "/"):
                p = p[len(pref):] or "/"
                break
        if not p.startswith("/"):
            p = "/" + p
        if p in ("/graphql", "/graphql/") or p.endswith("/graphql"):
            return 200, self._graphql_obj(params)
        if p.endswith("/method/auth.login") or p == "/auth/login":
            return self._auth_login_obj(params)
        if p.endswith("/method/user.register"):
            return self._register_obj(params)
        m = re.match(r"^/([^/]+)/(feed|comments|likes|photos|videos)$", p)
        if m and m.group(1) not in RESERVED:
            return self._legacy_obj(m.group(1), m.group(2), method, body, params)
        if p.startswith(("/upload", "/rupload")):
            return 200, self._upload_obj(body, params)
        if p.startswith(("/method/", "/method.")):
            return 200, {}
        return 200, {}

    # -------- legacy REST objects (composer, comments)

    def _legacy_object(self, target, kind, body, params):
        code, obj = self._legacy_obj(target, kind, self.command, body, params)
        self._json(obj, code)

    def _legacy_obj(self, target, kind, method, body, params):
        viewer = self._user(params)
        if viewer is None:
            viewer = db().execute("SELECT * FROM users ORDER BY id LIMIT 1").fetchone()
        if viewer is None:
            return 401, {"error": {"message": "Not logged in", "code": 190}}

        ctype = self.headers.get("Content-Type") or ""
        files = parse_multipart(ctype, body) if "multipart/form-data" in ctype else {}

        if kind in ("feed", "photos", "videos"):
            message = (params.get("message") or params.get("caption")
                       or params.get("description") or "").strip()
            if not message:
                for key in ("message", "caption", "description", "status"):
                    part = files.get(key)
                    if part and part[1]:
                        message = part[1].decode("utf-8", "replace").strip()
                        break
            media = media_type = None
            for key in ("file", "video", "source", "media", "picture"):
                if key in files and files[key][1]:
                    media, media_type = save_upload(files[key][0], files[key][1], viewer["id"])
                    break
            if media is None:
                for key in ("source", "video_id", "photo_id", "picture", "object_id", "attachment_id"):
                    cand, cand_kind = existing_media(params.get(key))
                    if cand:
                        media, media_type = cand, cand_kind
                        break
            if kind == "videos" and media is None:
                cand, cand_kind = existing_media(params.get("video"))
                if cand:
                    media, media_type = cand, "video"
            if not message and media is None:
                return 400, {"error": {"message": "Nothing to publish", "code": 100}}
            pid = add_post(viewer["id"], message, media, media_type)
            uid = fbid_of(viewer)
            return 200, {
                "id": f"{uid}_{pid}", "post_id": pid, "story_id": pid,
                "success": True, "published": True,
            }

        post = resolve_post(target) if target not in ("me", "") else None
        if post is None and kind == "comments":
            post = resolve_post(params.get("feedback_id") or params.get("object_id"))
        if post is None:
            post = db().execute(
                "SELECT p.*, u.name, u.fbid FROM posts p JOIN users u ON u.id=p.user_id"
                " ORDER BY p.created DESC LIMIT 1").fetchone()
        if post is None:
            return 404, {"error": {"message": "No story", "code": 100}}

        if kind == "comments":
            if method == "GET":
                rows = comments_of(post["id"])
                return 200, {
                    "data": [comment_payload(r, self) for r in rows],
                    "count": len(rows),
                    "paging": {"cursors": {"before": "", "after": ""}, "next": None},
                }
            message = (params.get("message") or params.get("comment") or params.get("body") or "").strip()
            if not message:
                return 400, {"error": {"message": "Empty comment", "code": 100}}
            cid = add_comment(post["id"], viewer["id"], message)
            row = db().execute(
                "SELECT c.*, u.name, u.fbid FROM comments c JOIN users u ON u.id=c.user_id"
                " WHERE c.id=?", (cid,)).fetchone()
            cp = comment_payload(row, self)
            fb = feedback_payload(post, viewer, self, like_count(post["id"]), False)
            fb = {"id": fb["id"], "legacy_api_post_id": fb["legacy_api_post_id"],
                  "comments": fb["comments"], "does_viewer_like": fb["does_viewer_like"],
                  "likers": fb["likers"]}
            out = dict(cp)
            out.update({"comment": cp, "feedback": fb})
            return 200, out

        if kind == "likes":
            if method == "GET":
                rows = db().execute(
                    "SELECT u.id, u.name, u.fbid FROM likes l JOIN users u ON u.id=l.user_id"
                    " WHERE l.post_id=?", (post["id"],)).fetchall()
                data = [{"__type__": "User", "__typename": "User",
                         "id": r["fbid"] or str(100000000000000 + r["id"]),
                         "name": r["name"], "profile_picture": {"uri": avatar_url(self, r["id"])}}
                        for r in rows]
                return 200, {"data": data, "count": len(data)}
            liked = method != "DELETE"
            if params.get("like") in ("false", "0"):
                liked = False
            set_like(post["id"], viewer["id"], liked)
            fb = feedback_payload(post, viewer, self, like_count(post["id"]), liked)
            return 200, {"success": True, "does_viewer_like": liked, "feedback": fb}

        return 200, {}

    def _api_state(self):
        posts = [dict(p) for p in all_posts()]
        for p in posts:
            p["likes"] = like_count(p["id"])
        users = [dict(u) for u in db().execute("SELECT id,email,name,fbid FROM users ORDER BY id").fetchall()]
        self._json({"posts": posts, "users": users})

    def _api_delete(self, params):
        pid = (params.get("id") or params.get("post_id") or "").strip()
        if not pid:
            return self._json({"success": False, "error": "id required"}, code=400)
        deleted = delete_posts_by("id=?", (pid,))
        self._json({"success": bool(deleted), "deleted": deleted})

    def _api_delete_all(self, params):
        kind = (params.get("type") or params.get("kind") or "all").strip().lower()
        where = {
            "video": "media_type='video'",
            "videos": "media_type='video'",
            "photo": "media_type='photo'",
            "photos": "media_type='photo'",
            "text": "(media IS NULL OR media='')",
            "all": "1=1",
            "everything": "1=1",
        }.get(kind)
        if where is None:
            return self._json({"success": False, "error": "unknown type"}, code=400)
        deleted = delete_posts_by(where)
        self._json({"success": True, "type": kind, "count": len(deleted), "deleted": deleted})


    def _web_post(self, body, params):
        name = (params.get("name") or "").strip() or "Guest"
        message = params.get("message") or ""
        email = (params.get("email") or "").strip() or (name.lower().replace(" ", ".") + "@retro.local")
        user = new_user(email, "", "web", name=name)
        media = media_type = None
        ctype = self.headers.get("Content-Type") or ""
        if "multipart/form-data" in ctype:
            files = parse_multipart(ctype, body)
            for key in ("file", "media", "video", "photo"):
                if key in files and files[key][1]:
                    media, media_type = save_upload(files[key][0], files[key][1], user["id"])
                    break
        if message or media:
            add_post(user["id"], message, media, media_type)
        self._redirect("/")

    def _web_like(self, params):
        uid = params.get("uid") or ""
        pid = params.get("post") or ""
        user = None
        if uid:
            user = db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if user is None:
            user = new_user("like" + secrets.token_hex(3) + "@retro.local", "", "web", name="Guest")
        if pid:
            toggle_like(pid, user["id"])
        self._json({"ok": True})

    # -------- media

    def _serve_avatar(self, name):
        m = re.match(r"(\d+)\.png", name)
        uid = int(m.group(1)) if m else 0
        colors = [(59, 89, 152), (66, 103, 178), (24, 119, 242), (76, 110, 245), (142, 68, 173)]
        r, g, b = colors[uid % len(colors)]
        data = solid_png(r, g, b)
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=86400")
        self.end_headers()
        if not getattr(self, '_head', False):
            self.wfile.write(data)

    def _serve_media(self, name):
        name = urllib.parse.unquote(name)
        if "/" in name or "\\" in name or name.startswith("."):
            return self._text("bad path", 400)
        path = os.path.join(MEDIA_DIR, name)
        if not os.path.isfile(path):
            return self._text("not found", 404)
        size = os.path.getsize(path)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
        if start > end or start >= size:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if getattr(self, "_head", False):
            return
        with open(path, "rb") as fh:
            fh.seek(start)
            remaining = end - start + 1
            while remaining > 0:
                chunk = fh.read(min(65536, remaining))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except BrokenPipeError:
                    return
                remaining -= len(chunk)

    # -------- pages

    def _web_page(self):
        posts = all_posts()
        users = db().execute("SELECT id, name FROM users ORDER BY id").fetchall()
        viewer = users[0] if users else None
        viewer_name = viewer["name"] if viewer is not None else "Guest"
        viewer_id = viewer["id"] if viewer is not None else 0
        cards = []
        for p in posts:
            media = ""
            if p["media"]:
                src = f"/media/{urllib.parse.quote(p['media'])}"
                if p["media_type"] == "video":
                    media = (f'<div class="media"><video controls preload="metadata" '
                             f'playsinline src="{src}"></video></div>')
                else:
                    media = f'<div class="media"><img loading="lazy" src="{src}" alt=""></div>'
            likes = like_count(p["id"])
            comments = db().execute(
                "SELECT COUNT(*) FROM comments WHERE post_id=?", (p["id"],)
            ).fetchone()[0]
            stats = ""
            if likes or comments:
                bits = []
                if likes:
                    bits.append(f'<span class="thumbs">&#128077;</span> {likes}')
                if comments:
                    bits.append(f"{comments} comments")
                stats = '<div class="stats">%s</div>' % " &middot; ".join(bits)
            cards.append(
                '<article class="story">'
                '<div class="story-head"><img class="av" src="/avatar/%d.png" alt="">'
                '<div class="who-col"><a class="author" href="/">%s</a>'
                '<div class="when">%s</div></div></div>'
                '<div class="story-text">%s</div>%s%s'
                '<div class="actions">'
                '<a class="act like" data-id="%s">Like</a>'
                '<a class="act">Comment</a><a class="act">Share</a>'
                '</div></article>'
                % (
                    p["user_id"], html.escape(p["name"]),
                    time.strftime("%B %d at %H:%M", time.localtime(p["created"])),
                    html.escape(p["message"]).replace("\n", "<br>") or "&nbsp;",
                    media, stats, p["id"],
                )
            )
        if not cards:
            cards = ['<div class="story empty">No posts yet. Be the first to share something.</div>']
        contacts = "".join(
            '<a class="contact" href="/"><span class="dot%s"></span>'
            '<img class="avs" src="/avatar/%d.png" alt="">%s</a>'
            % ("" if i < 4 else " off", u["id"], html.escape(u["name"]))
            for i, u in enumerate(users[:12])
        ) or '<div class="empty">No one is online.</div>'
        with open(os.path.join(APP_DIR, "web", "index.html"), encoding="utf-8") as fh:
            page = fh.read()
        page = (page.replace("__CARDS__", "".join(cards))
                    .replace("__CONTACTS__", contacts)
                    .replace("__VIEWER__", html.escape(viewer_name))
                    .replace("__VIEWER_UID__", str(viewer_id))
                    .replace("__COUNT__", str(len(posts))))
        self._text(page)

    def _admin_page(self):
        rows = []
        for p in all_posts():
            rows.append(f"<li>#{p['id']} <b>{html.escape(p['name'])}</b> {html.escape(p['message'])}"
                        f" <small>{time.strftime('%Y-%m-%d %H:%M', time.localtime(p['created']))}</small></li>")
        users = db().execute("SELECT id,email,name,fbid,created FROM users ORDER BY id").fetchall()
        urows = "".join(
            f"<li>#{u['id']} {html.escape(u['name'])} &lt;{html.escape(u['email'])}&gt; {u['fbid']}</li>"
            for u in users
        )
        self._text(
            "<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<h1>fb36 admin</h1><p><a href=/>feed</a></p>"
            f"<h2>Posts ({len(rows)})</h2><ul>{''.join(rows)}</ul>"
            f"<h2>Users ({len(users)})</h2><ul>{urows}</ul>"
        )


def main():
    global PUBLIC_BASE
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("FB36_HOST", "0.0.0.0"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8090")))
    ap.add_argument("--public", default="", help="external base URL used in media links")
    args = ap.parse_args()

    os.makedirs(MEDIA_DIR, exist_ok=True)
    public = (args.public or os.environ.get("PUBLIC_BASE")
              or os.environ.get("FB36_PUBLIC_URL") or "").strip().rstrip("/")
    if public and "://" not in public:
        public = "http://" + public
    PUBLIC_BASE = public
    db()
    load_query_names()

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"fb36 backend on http://{args.host}:{args.port}  public={PUBLIC_BASE or '(request host)'}")
    print(f"db={DB_FILE} media={MEDIA_DIR}")
    print(f"known queries: {len(QUERY_NAMES)}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
