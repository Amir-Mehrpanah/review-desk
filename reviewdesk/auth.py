"""Who is asking: reviewer names and sessions.

The app is reached only through an SSH tunnel to 127.0.0.1, so SSH is the
gate; inside it a reviewer just picks a name. The first login with a new name
creates that reviewer. The server only ever calls `Auth.identify(cookie_header)`;
everything a reviewer writes is stamped with the user that returns, never with
a name sent with the write.

Files in the data directory:
    users.json      reviewers: id, display name, created
    sessions.json   live sessions: sha256 of the cookie value -> user id, expiry

"Claude" is reserved: it cannot log in; only the CLI writes as Claude.
"""
import hashlib
import os
import re
import secrets
import time

from . import util

COOKIE = "rd_session"
SESSION_DAYS = 30
RESERVED = ("claude", "review-desk", "system", "anonymous")


class AuthError(Exception):
    pass


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")


def clean_name(name):
    """-> (display name, id). Raises AuthError on an empty, odd or reserved name."""
    name = " ".join((name or "").split())
    user_id = slug(name)
    if not user_id or len(name) > 60 or re.search(r"[<>\"\\\x00-\x1f]", name):
        raise AuthError("pick a name (letters or digits, at most 60 characters)")
    if user_id in RESERVED:
        raise AuthError("'{}' is a reserved name".format(name))
    return name, user_id


class User:
    def __init__(self, user_id, name):
        self.id = user_id
        self.name = name


class Auth:
    """Reviewer names and a session cookie."""

    def __init__(self, data_dir):
        self.users_path = os.path.join(data_dir, "users.json")
        self.sessions_path = os.path.join(data_dir, "sessions.json")
        self.lock_path = os.path.join(data_dir, ".auth.lock")

    def _lock(self):
        """One writer at a time, across threads and processes (server and CLI)."""
        return util.file_lock(self.lock_path)

    # ---- accounts (used by the CLI) ----------------------------------
    def users(self):
        return util.read_json(self.users_path, default=[])

    def add_user(self, name):
        """Create the reviewer if new; -> user id. Used by login and the CLI."""
        name, user_id = clean_name(name)
        with self._lock():
            users = self.users()
            if not any(u["id"] == user_id for u in users):
                users.append({"id": user_id, "name": name, "created": util.now()})
                util.write_json(self.users_path, users, mode=0o600)
        return user_id

    def remove_user(self, user_id):
        with self._lock():
            users = self.users()
            kept = [u for u in users if u["id"] != user_id]
            if len(kept) == len(users):
                raise AuthError("no such account: " + user_id)
            util.write_json(self.users_path, kept, mode=0o600)
            self._drop_sessions(user_id)

    # ---- sessions (used by the server) -------------------------------
    def _sessions(self):
        return util.read_json(self.sessions_path, default={})

    def _drop_sessions(self, user_id):
        sessions = {k: v for k, v in self._sessions().items() if v["user"] != user_id}
        util.write_json(self.sessions_path, sessions, mode=0o600)

    def login(self, name):
        """-> (User, cookie value)."""
        user_id = self.add_user(name)
        record = next(u for u in self.users() if u["id"] == user_id)
        token = secrets.token_urlsafe(32)
        with self._lock():
            sessions = self._sessions()
            now = time.time()
            sessions = {k: v for k, v in sessions.items() if v["expires"] > now}
            sessions[hashlib.sha256(token.encode()).hexdigest()] = {
                "user": user_id, "expires": now + SESSION_DAYS * 86400}
            util.write_json(self.sessions_path, sessions, mode=0o600)
        return User(record["id"], record["name"]), token

    def logout(self, cookie_header):
        token = _cookie(cookie_header)
        if token:
            with self._lock():
                sessions = self._sessions()
                if sessions.pop(hashlib.sha256(token.encode()).hexdigest(), None):
                    util.write_json(self.sessions_path, sessions, mode=0o600)

    def identify(self, cookie_header):
        """The request's Cookie header -> User, or None when not logged in."""
        token = _cookie(cookie_header)
        if not token:
            return None
        session = self._sessions().get(hashlib.sha256(token.encode()).hexdigest())
        if not session or session["expires"] < time.time():
            return None
        record = next((u for u in self.users() if u["id"] == session["user"]), None)
        if not record:
            return None
        return User(record["id"], record["name"])

    def cookie_header(self, token, secure=False):
        parts = ["{}={}".format(COOKIE, token), "Path=/", "HttpOnly", "SameSite=Strict",
                 "Max-Age={}".format(SESSION_DAYS * 86400 if token else 0)]
        if secure:
            parts.append("Secure")
        return "; ".join(parts)


def _cookie(header):
    for part in (header or "").split(";"):
        key, _, value = part.strip().partition("=")
        if key == COOKIE and value:
            return value
    return None
