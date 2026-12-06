"""Small shared helpers: atomic JSON files, ids, time."""
import contextlib
import datetime
import fcntl
import json
import os
import re
import secrets
import tempfile


def now():
    """UTC time as an ISO string, to the second."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_id(prefix):
    """Sortable by creation time, unique: c-20261127T150102-1a2b3c."""
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S")
    return "{}-{}-{}".format(prefix, stamp, secrets.token_hex(3))


def safe_name(text):
    """A string usable as one file name component."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", text)[:150] or "_"


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default


def write_json(path, data, mode=0o644):
    """Write through a temporary file and rename, so readers never see half a file."""
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=1)
            handle.write("\n")
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


class Sources:
    """The text of a bundle's source files, read once each: `text(name)` is
    the file's text, or None when `name` is not one of `files`."""

    def __init__(self, directory, files):
        self.directory = directory
        self.files = set(files)
        self._cache = {}

    def text(self, name):
        if name not in self.files:
            return None
        if name not in self._cache:
            with open(os.path.join(self.directory, name), encoding="utf-8") as handle:
                self._cache[name] = handle.read()
        return self._cache[name]


@contextlib.contextmanager
def file_lock(path):
    """Hold an exclusive lock on `path` (created if missing) for the block.

    The web server and the CLI are separate processes that write the same
    files; this keeps a read-modify-write of one of them whole. flock locks
    an open file, so two threads of one process exclude each other too (the
    lock is not re-entrant: never nest it on the same path).
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def lock_is_free(path):
    """True when nobody holds file_lock(path) right now (a probe; does not keep it). A shared
    lock: two probes never see each other as a holder."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError:
            return False
        fcntl.flock(handle, fcntl.LOCK_UN)
        return True
