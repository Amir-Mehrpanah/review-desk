"""The page's assets as the server sends them: its JavaScript bundled by esbuild
(node_modules/.bin/esbuild, pinned in package.json; `npm install` puts it there)
with the vendored classic scripts before it, and all of its CSS in one file, each
under a content-hashed name (cached for a year, immutable) and gzipped beside it.
Built once per change of static/ into var/assets/ (gitignored); without esbuild
the page loads the files of static/ one by one, as before. Standard library only."""
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys

from . import util

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "var", "assets")
ESBUILD = os.path.join(ROOT, "node_modules", ".bin", "esbuild")

# the classic scripts, in order; then the page's own code (js/main.js and its imports)
VENDOR_JS = ["vendor/codemirror/codemirror.js", "vendor/codemirror/stex.js", "vendor/codemirror/searchcursor.js",
             "vendor/codemirror/dialog.js", "vendor/codemirror/search.js", "vendor/codemirror/jump-to-line.js",
             "vendor/codemirror/active-line.js", "vendor/codemirror/comment.js", "vendor/codemirror/sublime.js",
             "vendor/pdfjs/pdf.min.js", "vendor/pdfjs/pdf_viewer.js", "vendor/htmx/htmx.min.js"]
CSS = ["vendor/codemirror/codemirror.css", "vendor/codemirror/dialog.css", "vendor/pdfjs/pdf_viewer.css",
       "app.css", "diff.css", "statusmarks.css", "selcomment.css", "grounding.css"]
HEAD_JS = "js/theme.js"   # first in <head>: the theme is set before the body is painted
MAIN_JS = "js/main.js"
URL = re.compile(r"""url\((['"]?)(?!data:|#|/|[a-z]+:)([^'")]+)\1\)""")


class Assets:
    """The tags of the page's assets: bundled (`files`: name -> path under OUT) or, without
    esbuild or when the build failed, the files of static/ one by one."""

    def __init__(self, files=None, names=None):
        self.files = files or {}
        self.names = names or {}   # "css", "js", "head" -> hashed file name
        self.bundled = bool(names)

    def head(self):
        if self.bundled:
            return ('<link rel="stylesheet" href="/assets/{css}">\n<script src="/assets/{head}"></script>'
                    .format(**self.names))
        return "\n".join(['<link rel="stylesheet" href="/static/{}">'.format(c) for c in CSS] +
                         ['<script src="/static/{}"></script>'.format(HEAD_JS)])

    def body(self):
        if self.bundled:
            return '<script src="/assets/{js}"></script>'.format(**self.names)
        return "\n".join(['<script src="/static/{}"></script>'.format(v) for v in VENDOR_JS] +
                         ['<script type="module" src="/static/{}"></script>'.format(MAIN_JS)])

    def path(self, name):
        """The built file `name` (or None): only the names this build made."""
        return self.files.get(name)


def source_stamp():
    """A hash of every file under static/ (paths, sizes, mtimes) and of this recipe: a new
    build when one changes."""
    digest = hashlib.sha1()
    with open(os.path.abspath(__file__), "rb") as handle:
        digest.update(handle.read())
    for directory, dirs, names in sorted(os.walk(STATIC)):
        dirs.sort()
        for name in sorted(names):
            path = os.path.join(directory, name)
            st = os.stat(path)
            digest.update("{}\0{}\0{}\n".format(os.path.relpath(path, STATIC), st.st_size, st.st_mtime_ns).encode())
    return digest.hexdigest()[:16]


def css_text():
    """All the CSS in order, each file's relative url(...) made absolute (they move to /assets/)."""
    parts = []
    for name in CSS:
        base = "/static/" + os.path.dirname(name)
        with open(os.path.join(STATIC, name), encoding="utf-8") as handle:
            text = handle.read()
        parts.append("/* {} */\n".format(name) + URL.sub(
            lambda m: "url({0}{1}/{2}{0})".format(m.group(1), base.rstrip("/"), m.group(2)), text))
    return "\n".join(parts)


def put(name, data):
    """Write OUT/name and OUT/name.gz (atomically: several servers may build at once)."""
    os.makedirs(OUT, exist_ok=True)
    for path, blob in ((os.path.join(OUT, name), data), (os.path.join(OUT, name + ".gz"), gzip.compress(data, 9, mtime=0))):
        if not os.path.exists(path):
            tmp = "{}.{}.tmp".format(path, os.getpid())
            with open(tmp, "wb") as handle:
                handle.write(blob)
            os.replace(tmp, path)


def prune(keep, days=7):
    """Remove the builds older than `days` (a server still running an older build keeps its files that long)."""
    import time
    for name in os.listdir(OUT):
        path = os.path.join(OUT, name)
        if name not in keep and name.split(".gz")[0] not in keep and time.time() - os.path.getmtime(path) > days * 86400:
            try:
                os.unlink(path)
            except OSError:
                pass


def hashed(stem, ext, data):
    return "{}.{}.{}".format(stem, hashlib.sha256(data).hexdigest()[:12], ext)


def build(log=None):
    """Bundle the page (see the module's text), reusing a build of the same static/ files.
    -> Assets; unbundled, with a warning line, when esbuild is missing or fails."""
    log = log or (lambda text: sys.stderr.write(text + "\n"))
    if not os.path.isfile(ESBUILD):
        log("warning: no esbuild ({}; run npm install in {}): the page's files are served one by one".format(ESBUILD, ROOT))
        return Assets()
    stamp = source_stamp()
    manifest = os.path.join(OUT, "manifest-{}.json".format(stamp))
    names = util.read_json(manifest) if os.path.isfile(manifest) else None
    if names and all(os.path.isfile(os.path.join(OUT, n)) for n in names.values()):
        return Assets({n: os.path.join(OUT, n) for n in names.values()}, names)
    try:
        app = subprocess.run([ESBUILD, os.path.join(STATIC, MAIN_JS), "--bundle", "--format=iife", "--minify",
                              "--target=es2020", "--legal-comments=none", "--log-level=warning"],
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=120).stdout
    except (OSError, subprocess.SubprocessError) as error:
        detail = getattr(error, "stderr", b"") or b""
        log("warning: esbuild failed ({}): the page's files are served one by one\n{}".format(
            error, detail.decode("utf-8", "replace")))
        return Assets()
    vendor = []
    for name in VENDOR_JS:
        with open(os.path.join(STATIC, name), "rb") as handle:
            data = handle.read()
        if not name.endswith(".min.js"):   # minified as a classic script: its top-level names stay as they are
            try:
                data = subprocess.run([ESBUILD, "--minify", "--loader=js", "--legal-comments=none", "--log-level=error"],
                                      input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=120).stdout
            except (OSError, subprocess.SubprocessError):
                pass   # as it is
        vendor.append(b"/* " + name.encode() + b" */\n" + data + b"\n;\n")
    js = b"".join(vendor) + app
    css = css_text().encode("utf-8")
    with open(os.path.join(STATIC, HEAD_JS), "rb") as handle:
        head = handle.read()
    names = {"js": hashed("app", "js", js), "css": hashed("app", "css", css), "head": hashed("theme", "js", head)}
    for key, data in (("js", js), ("css", css), ("head", head)):
        put(names[key], data)
    tmp = "{}.{}.tmp".format(manifest, os.getpid())
    with open(tmp, "w") as handle:
        json.dump(names, handle)
    os.replace(tmp, manifest)
    prune(set(names.values()) | {os.path.basename(manifest)})
    return Assets({n: os.path.join(OUT, n) for n in names.values()}, names)
