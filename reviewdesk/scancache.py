"""The build's cache of the source scans that place the position marks.

Finding the safe places for the word, line and comment marks (commentmarks.py,
linemarks.py) reads every .tex file token by token, seconds for a book, and the
result depends on nothing but the file's text and whether it is the main file.
So a build keeps those results in a file in its build directory, keyed on the
text's hash, and the next build scans again only the files whose text changed.
The cache also holds a hash of the desk's code (every module of the package: the
scans use constants and helpers of several), so a new version of the desk never
reads an old version's results. A missing or unreadable cache file
is an empty cache; the file keeps only what the last build used.
"""
import hashlib
import os
import pickle
import tempfile


def _code_version():
    """A hash of the package's modules (*.py beside this one)."""
    digest = hashlib.sha256()
    here = os.path.dirname(os.path.abspath(__file__))
    for name in sorted(os.listdir(here)):
        if name.endswith(".py"):
            digest.update(name.encode() + b"\0")
            with open(os.path.join(here, name), "rb") as handle:
                digest.update(handle.read())
    return digest.hexdigest()


class ScanCache:
    """get(kind, text, compute, *extra): compute() once per (kind, text, extra), kept
    in `path` by save() for the next build; without a path, compute() every time.
    A value is shared: never change it."""

    def __init__(self, path=None):
        self.path = path
        self.version = _code_version() if path else None
        self.old, self.new = {}, {}
        if path:
            try:
                with open(path, "rb") as handle:
                    data = pickle.load(handle)
                if data.get("version") == self.version:
                    self.old = data["entries"]
            except Exception:   # missing, partly written or of another format: an empty cache
                self.old = {}

    def get(self, kind, text, compute, *extra):
        if not self.path:
            return compute()
        key = (kind, hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest()) + extra
        if key in self.new:
            return self.new[key]
        value = self.old[key] if key in self.old else compute()
        self.new[key] = value
        return value

    def save(self):
        if not self.path:
            return
        directory = os.path.dirname(self.path) or "."
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".scans-")
        try:
            with os.fdopen(fd, "wb") as handle:
                pickle.dump({"version": self.version, "entries": self.new}, handle, protocol=pickle.HIGHEST_PROTOCOL)
            os.replace(tmp, self.path)
        except BaseException:
            os.unlink(tmp)
            raise


NONE = ScanCache()   # no cache: every scan runs
