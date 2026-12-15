"""The web server: serves the page, the current bundle of each project, and
stores what reviewers add. Standard library only.

It binds to 127.0.0.1 and refuses requests whose Host header is not a loopback
name, so it is reachable only from this machine or through an ssh tunnel.
Every write is stamped with the user of the session cookie.
"""
import gzip
import zlib
import hashlib
import json
import mimetypes
import os
import re
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import anchor, auth as auth_mod, bundle, compile as compile_mod, diff as diff_mod, repo, store, util
from . import config as config_mod, source as source_mod   # commit
from . import journal as journal_mod
from . import goaldata, statusedit   # status edit
from . import donetext   # done paragraphs changed outside a desk save go back to trial
from . import plantree, planmarks   # plan markers: paragraph changes and their one-click actions
from . import plansync   # plan sync: the plan tree brought in line with the sources
from . import grounding as grounding_mod   # live grounding
from . import citemarks as citemarks_mod   # exact citation positions
from . import commentmarks   # exact comment positions
from . import linemarks   # exact line positions: the PDF change bars
from . import diffmarks   # exact word positions: the diff underline
from . import synctex as synctex_mod   # the SyncTeX lookups the page asks for
from . import agent as agent_mod   # the Goal tab's requests name the desk's command
from . import render, assets as assets_mod   # the comments pane rendered here (htmx); the page's bundled assets
from . import panes   # the plan tree, plan node detail, items to decide and plan sync icon rendered here (htmx)
from . import viewstate, viewhtml   # the viewer's layout and place, kept per user

# The Goal tab's requests to Claude (a Claude chat on the plan node, store.ask_loop): fixed texts
ANGLES_REQUEST = """Propose angles for plan node {node}; do not write the paragraph, and change no source file. Its goal \
and requests are in its goal data, {goal_file}. Post two to four angles, each one line on how the paragraph will \
present its point, with a short outline (its axis, what it foregrounds, what it gives up), to the angles unit \
plan:{node}, one command each:

    {desk} --config {config} angles add {project} plan:{node} "STATEMENT" --outline "OUTLINE"

Use the academic-writing skill's planner rules for angles. Then answer this thread with the angles you posted, one \
line each."""
WRITE_REQUEST = """Write the paragraph of plan node {node} with the writing loop: call the Workflow tool once, with

    scriptPath: {script}
    args: {args}

Do not write, edit or plan the paragraph yourself, and change no file by hand. The loop plans the paragraph from the \
goal and the chosen angle in the node's goal data, writes it below its marker `% plan: {node}` and, once it is \
written, sets the node's plan status to trial. When the workflow returns, answer this thread with its status and its \
report (when it waits for an angle choice, say so: the angles to choose from are on the node)."""

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
MAX_BODY = 4 * 1024 * 1024
GZIP_MIN = 1024   # HTML and JSON bodies larger than this go gzipped to a client that accepts it
CHUNK = 256 * 1024
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; font-src 'self' data:; worker-src 'self' blob:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
LOOPBACK = ("127.0.0.1", "localhost", "[::1]")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("application/octet-stream", ".bcmap")
mimetypes.add_type("application/octet-stream", ".pfb")


PLACE_KEYS = ("file", "line", "end_line", "how", "label", "missing")   # a plan node's place the page reads


class HttpError(Exception):
    def __init__(self, status, message):
        Exception.__init__(self, message)
        self.status = status
        self.message = message


class App:
    """State shared by all requests."""

    def __init__(self, data_dir, secure_cookies=False, config=None):
        self.data_dir = data_dir
        self.auth = auth_mod.Auth(data_dir)
        self.secure_cookies = secure_cookies
        self.builds = compile_mod.Builds(data_dir, config)
        self.config = config   # commit
        # the page's code as this process serves it (the newest file under static/): an open page
        # loaded before an update sees it change in /live and asks for a reload (main.js pollLive)
        self.page_version = max(os.path.getmtime(os.path.join(d, f)) for d, _, fs in os.walk(STATIC) for f in fs)
        self.grounding_lock = threading.Lock()   # live grounding: per project, its roots and the last placed file
        self.grounding_roots = {}
        self.grounding_cache = {}
        self.grounding_live = {}   # per project: the records with their editor places in the files on disk
        self.words_lock = threading.Lock()   # a bundle's word marks (commentmarks.Words), by bundle directory
        self.words_cache = {}
        self.bib_cache = {}   # the current bundle's bib.json, by directory
        self.plan_lock = threading.Lock()   # the live plan (App.plan): per project, its key and JSON
        self.plan_cache = {}
        self.comments_lock = threading.Lock()   # the comments polls: per ETag sent, the rows it showed (a diff answers the next poll)
        self.comments_seen = {}
        self.plan_light_cache = {}
        self.sync_lock = threading.Lock()   # SyncTeX lookups: the last bundle's index and its gzipped lines
        self.sync_cache = None
        self.sources = {}                        # latex_root -> Source, see source()
        self.source_lock = threading.Lock()
        self.plan_sync_lock = threading.Lock()   # plan sync (plansync.py): per project, a run in this process and one more asked
        self.plan_sync_runs = {}
        self.assets = assets_mod.Assets()        # the page's assets (assets.py): one by one until make_server bundles them
        self.labels_lock = threading.Lock()      # the panes' data (parts): the live plan parsed and the hitl items, by their source
        self.labels_cache = {}
        self.check_lock = threading.Lock()       # the plan check of the files on disk (Handler.plan_check_out): per project, its key and result
        self.check_cache = {}
        self.done_seen_lock = threading.Lock()   # done paragraphs (done_live): per project, the files' blob ids the last /live saw
        self.done_seen = {}

    def parts(self, project, directory, manifest):
        """The live plan (App.plan) parsed, plan node id -> title, and the bundle's hitl file,
        read once per change; shared, never to be changed. -> (plan, titles, hitl)"""
        data = self.plan(project, directory, manifest)
        with self.labels_lock:
            cached = self.labels_cache.get(project)
            if cached and cached[0] is data and cached[1] == directory:
                return cached[2]
        plan = json.loads(data.decode("utf-8"))
        titles = {i: n.get("title") or i for i, n in (plan.get("nodes") or {}).items()}
        hitl = util.read_json(os.path.join(directory, "hitl.json"), default={"sections": [], "items": []})
        with self.labels_lock:
            self.labels_cache[project] = (data, directory, (plan, titles, hitl))
        return plan, titles, hitl

    def labels(self, project, directory, manifest):
        """What the anchor labels need: plan node id -> title and the hitl items. -> (titles, items)"""
        _, titles, hitl = self.parts(project, directory, manifest)
        return titles, hitl.get("items") or []

    def plan_sync_soon(self, project):
        """A plan sync of the project in a thread, when its config turns them on (plansync.auto): after a
        save, a discard and a commit, so they are not slowed. One run at a time per project here; asked
        again while one runs, one more run follows it (the file locks order it with the CLI's runs)."""
        try:
            entry = self.config.project(project) if self.config else None
        except config_mod.ConfigError:
            return
        if not plansync.auto(entry):
            return
        with self.plan_sync_lock:
            run = self.plan_sync_runs.setdefault(project, {"running": False, "again": False})
            if run["running"]:
                run["again"] = True
                return
            run["running"] = True

        def work():
            while True:
                try:
                    plansync.run(entry, self.data_dir)
                except Exception:   # recorded in plan-sync.json for the page (plansync.run)
                    pass
                with self.plan_sync_lock:
                    if not run["again"]:
                        run["running"] = False
                        return
                    run["again"] = False

        threading.Thread(target=work, name="plan-sync-" + project, daemon=True).start()

    def plan_sync_status(self, project):
        """The /live field: plansync.status, None without a plan_sync config."""
        try:
            entry = self.config.project(project) if self.config else None
        except config_mod.ConfigError:
            return None
        with self.plan_sync_lock:
            busy = (self.plan_sync_runs.get(project) or {}).get("running", False)
        return plansync.status(entry, self.data_dir, busy) if entry else None

    def source(self, project):   # commit: the project's own git repository, from the config only
        if not self.config:
            return None
        try:
            root = self.config.project(project)["latex_root"]
        except config_mod.ConfigError:
            return None
        with self.source_lock:   # two git processes per Source.at; only found repositories are kept
            if root not in self.sources:
                found = source_mod.Source.at(root)
                if found is None:
                    return None
                self.sources[root] = found
            self.sources[root].journal = journal_mod.Journal(self.data_dir, util.safe_name(project))
            return self.sources[root]

    def store(self, project):   # with the project's mention -> model table (store.models_of)
        return store.Store(self.data_dir, project, store.models_of(self.config, project))

    def bundle(self, project):
        directory, manifest = bundle.current_bundle(self.data_dir, project)
        if not manifest:
            raise HttpError(404, "no such project")
        return directory, manifest

    def file_text(self, project, manifest, directory, path):
        """Current text of an editable file: the source working tree's file as it
        is on disk now (source.py), else the published copy. -> (text, sha, published text)"""
        if path not in {f["path"] for f in manifest["source"]["files"]}:
            raise HttpError(404, "no such file")
        with open(os.path.join(directory, "source", path), "rb") as handle:
            published = handle.read()
        source = self.source(project)
        data, sha = source.read(path) if source else (None, None)
        if data is None:
            data, sha = published, repo.blob_sha(published)
        return data.decode("utf-8", errors="replace"), sha, published.decode("utf-8", errors="replace")

    def plan_light(self, project, directory, manifest):
        """The live plan without the nodes' text (body) and goal data: what the page's JS reads. The text comes
        server-rendered with the node's detail (ui/detail). Kept per plan data."""
        data = self.plan(project, directory, manifest)
        with self.plan_lock:
            cached = self.plan_light_cache.get(project)
            if cached and cached[0] is data:
                return cached[1]
        plan = json.loads(data.decode("utf-8"))
        keep = ("id", "title", "status", "note", "source")   # what the marks draw; the rest comes with the node's detail
        plan["nodes"] = {key: {k: node[k] for k in keep if k in node} for key, node in (plan.get("nodes") or {}).items()}
        for node in plan["nodes"].values():   # a place keeps what the marks and the jump read; no reason text
            src = node.get("source")
            if isinstance(src, dict):
                node["source"] = {k: src[k] for k in PLACE_KEYS if k in src}
        light = json.dumps(plan, separators=(",", ":")).encode()
        with self.plan_lock:
            self.plan_light_cache[project] = (data, light)
        return light

    def plan(self, project, directory, manifest):
        """The plan tree as it is on disk now (bundle.live_plan: every plan file and goal
        data file, placed in the bundle's sources), as JSON bytes, read again when the
        bundle or a plan file changes (plantree.stamp): a node added on disk after the
        last build is on the page without a build."""
        try:
            entry = self.config.project(project) if self.config else None
        except config_mod.ConfigError:
            entry = None
        plan_dir = entry and entry.get("plan_dir")
        key = (manifest["bundle_id"], plantree.stamp(plan_dir) if plan_dir and os.path.isdir(plan_dir) else None)
        with self.plan_lock:
            cached = self.plan_cache.get(project)
            if cached and cached[0] == key:
                return cached[1]
            data = json.dumps(bundle.live_plan(entry, directory, manifest, log=lambda text: None)).encode()
            self.plan_cache[project] = (key, data)
            return data

    def words(self, directory):
        """The word marks of the bundle at `directory` (commentmarks.Words), read once."""
        with self.words_lock:
            words = self.words_cache.get(directory)
            if words is None:
                words = commentmarks.Words(commentmarks.load_words(os.path.join(directory, "wordmarks.json.gz")))
                self.words_cache = {directory: words}   # only the current bundle's
            return words

    def bib_entries(self, directory):
        """The bundle's bib.json ({key: entry}; {} for an older bundle), read once per bundle."""
        with self.words_lock:
            cached = self.bib_cache.get(directory)
            if cached is None:
                try:
                    with open(os.path.join(directory, "bib.json"), encoding="utf-8") as handle:
                        cached = json.load(handle)
                except (OSError, ValueError):
                    cached = {}
                self.bib_cache = {directory: cached}
            return cached

    def sync_index(self, directory):
        """The bundle's SyncTeX index (synctex.Index) and its forward map as gzipped
        JSON (Index.lines), made once per bundle. -> (index, gzipped bytes)"""
        with self.sync_lock:
            if self.sync_cache and self.sync_cache[0] == directory:
                return self.sync_cache[1:]
        path = os.path.join(directory, "synctex.json.gz")
        data = {"files": [], "pages": []}
        if os.path.isfile(path):
            with gzip.open(path, "rt", encoding="utf-8") as handle:
                data = json.load(handle)
        index = synctex_mod.Index(data)
        lines = gzip.compress(json.dumps({"lines": index.lines()}, separators=(",", ":")).encode("utf-8"), 6)
        with self.sync_lock:
            self.sync_cache = (directory, index, lines)
        return index, lines

    def published_text(self, manifest, directory, path):
        """The text the bundle's build compiled for `path` (its source copy), or None."""
        if path not in {f["path"] for f in manifest["source"]["files"]}:
            return None
        try:
            with open(os.path.join(directory, "source", path), "rb") as handle:
                return handle.read().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    def grounding(self, project, directory, manifest):
        """Live grounding records: the project's cited_papers/grounding.json as it is
        on disk now, placed in the current bundle's sources for the PDF (grounding.py,
        as publish does) and in the files on disk for the editor (grounding_editor),
        so a grounding run shows without a republish. Reread only when the bundle,
        the file's mtime or size, or a cited file on disk changes. -> (stamp, data);
        the stamp changes exactly when the data does. Without a config: the bundle's copy."""
        try:
            entry = self.config.project(project) if self.config else None
        except config_mod.ConfigError:
            entry = None
        published = os.path.join(directory, "grounding.json")
        if entry is None:
            if not os.path.isfile(published):
                return manifest["bundle_id"], grounding_mod.empty()
            with open(published, encoding="utf-8") as handle:
                return manifest["bundle_id"], json.load(handle)
        with self.grounding_lock:
            roots = self.grounding_roots.get(project)
            if roots is None:
                roots = self.grounding_roots[project] = grounding_mod.roots(entry)
            cached = self.grounding_cache.get(project)
        path = grounding_mod.find_file(roots)
        try:
            st = os.stat(path) if path else None
        except OSError:
            st = None
        stamp = "{}:{}:{}:{}".format(manifest["bundle_id"], path or "", st.st_mtime_ns if st else 0, st.st_size if st else 0)
        files = [f["path"] for f in manifest["source"]["files"]]
        if cached and cached[0] == stamp:
            data = cached[1]
        else:
            # the PDF's side: each record placed in the bundle's own sources (the PDF's text)
            read_source = util.Sources(os.path.join(directory, "source"), files).text
            try:
                marks = citemarks_mod.load(os.path.join(directory, "citemarks.json"))
                followed = grounding_mod.Marks(self.data_dir, project)   # anchors followed through the journal
                data = grounding_mod.place(path if st else None, entry, files, read_source, marks, followed=followed)
                followed.save()
            except grounding_mod.GroundingError:
                # half written (the skill is saving it) or broken: keep what was shown, try again next time
                if cached and cached[0].startswith(manifest["bundle_id"] + ":"):
                    stamp, data = cached
                else:
                    stamp, data = stamp + ":broken", grounding_mod.empty()
            else:
                with self.grounding_lock:
                    self.grounding_cache[project] = (stamp, data)
        return self.grounding_editor(project, stamp, data, files)

    def grounding_editor(self, project, stamp, data, files):
        """The editor's side: each record placed by the same rules in its file as it
        is on disk now (the text the editor shows), never mapped from the PDF's
        sources, and the citations of the .tex files on disk that no record grounds
        as they read now (grounding.unchecked_editor). The stamp also changes when
        one of those files does."""
        source = self.source(project)
        if not source:
            return stamp, data
        names = sorted({c["file"] for c in data["citations"]} & set(files) | {f for f in files if f.endswith(".tex")})
        shas = {name: source.sha(name) for name in names}   # by stat: no file is read while none changed
        stamp = "{}:{}".format(stamp, repo.blob_sha("\n".join(
            "{} {}".format(name, shas[name]) for name in names).encode()))
        with self.grounding_lock:
            cached = self.grounding_live.get(project)
        if cached and cached[0] == stamp:
            return cached
        disk = {name: source.read(name) for name in names}
        texts = {name: data_sha[0].decode("utf-8", errors="replace") for name, data_sha in disk.items()
                 if data_sha[0] is not None}
        cites = []
        followed = grounding_mod.Marks(self.data_dir, project)   # anchors followed through the journal
        for c in data["citations"]:
            e = grounding_mod.editor_place(c, texts.get(c["file"]), disk.get(c["file"], (None, None))[1], followed)
            cites.append(dict(c, editor=e, stale_reason=grounding_mod.pdf_reason(c, e)))
        followed.save()
        out = dict(data, citations=cites)
        out["unchecked"] = dict(data.get("unchecked") or {"pdf": []}, editor=grounding_mod.unchecked_editor(
            out, {name: (texts[name], disk[name][1]) for name in texts if name.endswith(".tex")}))
        out = (stamp, out)
        with self.grounding_lock:
            self.grounding_live[project] = out
        return out

    def disk_status(self, project, manifest):
        """How the working tree differs from the sources of the PDF: `changed`
        (files saved or edited since the build), `tree` (a stamp of the files'
        blob ids, so the page knows when to refetch diffs), `can_save`."""
        source = self.source(project)
        changed, shas = [], []
        for entry in manifest["source"]["files"]:
            sha = source.sha(entry["path"]) if source else None
            if sha and sha != entry.get("sha"):
                changed.append(entry["path"])
            shas.append(sha or entry.get("sha") or "")
        legacy = repo.Repo(self.data_dir, project).state().get("legacy_review", 0)
        return {"ready": True, "changed": changed, "can_save": bool(source), "legacy_review": legacy,
                "tree": repo.blob_sha("\n".join(shas).encode())}

    def lock(self, project):
        """One save or commit at a time per project."""
        return util.file_lock(os.path.join(self.data_dir, "review", util.safe_name(project), ".commit.lock"))

    # ---- done paragraphs (donetext.py): changed by anyone but the reviewer -> trial
    def done_entry(self, project):
        """-> (entry, plan_dir, latex_root) of a project with a plan dir, else None."""
        try:
            entry = self.config.project(project) if self.config else None
        except config_mod.ConfigError:
            return None
        if not entry or not entry.get("plan_dir") or not os.path.isdir(entry["plan_dir"]) \
                or not os.path.isdir(entry.get("latex_root") or ""):
            return None
        return entry, entry["plan_dir"], entry["latex_root"]

    @staticmethod
    def disk_text(root, name):
        try:
            with open(os.path.join(root, name), "rb") as handle:
                return handle.read().decode("utf-8", errors="replace")
        except OSError:
            return None

    @staticmethod
    def plan_statuses(plan_dir):
        return {i: n.get("status") or "" for i, n in plantree.load(plan_dir)["nodes"].items()}

    def done_check(self, project, files=None, why="check"):
        """donetext.check of the project's source files (`files`: those only, else all) on disk
        now, under the project's lock (a desk save refreshes its fingerprints under it): a done
        node whose text changed outside a desk save goes to trial; each flip is logged.
        -> [ids set to trial]"""
        got = self.done_entry(project)
        if not got:
            return []
        entry, plan_dir, root = got
        names = bundle.source_files(root, tracked_only=True) if files is None else list(files)
        names = [n for n in names if n.endswith(".tex")]
        if not names:
            return []
        try:
            with self.lock(project):
                flipped = donetext.check(self.data_dir, project, plan_dir, names,
                                         lambda n: self.disk_text(root, n), main=entry.get("main"))
        except (statusedit.StatusError, OSError, ValueError) as error:
            sys.stderr.write("done check of {} failed: {}\n".format(project, error))
            return []
        for node_id in flipped:
            self.done_log(project, node_id, why)
        return flipped

    def done_log(self, project, node_id, why):
        """A flip done -> trial: a line on stderr and in <data>/review/<project>/done-trial.log."""
        line = "{} {}: plan node {} done -> trial: its paragraph text changed outside a desk editor save ({})".format(
            time.strftime("%Y-%m-%d %H:%M:%S"), project, node_id, why)
        sys.stderr.write(line + "\n")
        try:
            with open(os.path.join(self.data_dir, "review", util.safe_name(project), "done-trial.log"), "a",
                      encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass

    def done_live(self, project, files):
        """From /live: `files` {path: blob id} of the project now. The files whose id changed
        since the last /live (all at the first) are checked (done_check). -> [ids set to trial]"""
        with self.done_seen_lock:
            seen = self.done_seen.get(project)
            changed = [p for p, sha in files.items() if seen is None or seen.get(p) != sha]
            self.done_seen[project] = dict(files)
        return self.done_check(project, changed, why="file changed on disk") if changed else []

    def done_run_end(self, project):
        """A desk agent run ended (agent.ON_RUN_END): done_check of all the project's files,
        as the run could have touched any, with no page open to poll /live."""
        return self.done_check(project, why="changed by a desk agent run")

    def done_startup(self):
        """At start: done_check of every project (catches the changes made while the desk was down)."""
        for project in sorted((self.config.raw.get("projects") or {}) if self.config else {}):
            self.done_check(project, why="changed while the desk was down")

    def done_desk_save(self, project, path, old_text):
        """After the reviewer's editor save of `path` (`old_text`: the file on disk before it),
        under the project's lock: the done paragraphs it changed stay done (donetext.refresh_on_desk_save)."""
        got = self.done_entry(project)
        if not got or old_text is None:
            return []
        entry, plan_dir, root = got
        new_text = self.disk_text(root, path)
        if new_text is None or new_text == old_text:
            return []
        return donetext.refresh_on_desk_save(self.data_dir, project, path, old_text, new_text,
                                             self.plan_statuses(plan_dir), main=path == entry.get("main"))

    def done_status_set(self, project, node, status):
        """The reviewer set `node` to `status` in the desk: done records its text now (a fresh
        fingerprint), any other status drops it."""
        got = self.done_entry(project)
        if not got:
            return
        entry, plan_dir, root = got
        if status != "done":
            donetext.forget(self.data_dir, project, node)
            return
        names = [n for n in bundle.source_files(root, tracked_only=True) if n.endswith(".tex")]
        texts = donetext.node_texts(names, lambda n: self.disk_text(root, n), main=entry.get("main"))
        if node in texts:
            donetext.record(self.data_dir, project, node, texts[node])
        else:
            donetext.forget(self.data_dir, project, node)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "review-desk"
    sys_version = ""
    app = None
    quiet = False

    # ---- plumbing --------------------------------------------------------
    def log_message(self, fmt, *args):
        if not self.quiet:
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    # ---- request timing: one log line per request, to find the slow one ----
    class _Counted:
        """The response stream, counting the bytes written to it."""
        def __init__(self, raw):
            self.raw, self.count = raw, 0

        def write(self, data):
            self.count += len(data)
            return self.raw.write(data)

        def __getattr__(self, name):
            return getattr(self.raw, name)

    def setup(self):
        super().setup()
        self.wfile = self._Counted(self.wfile)

    def parse_request(self):
        self._t0 = time.monotonic()
        self._status = "-"
        self.wfile.count = 0
        return super().parse_request()

    def send_response(self, code, message=None):
        self._status = code
        super().send_response(code, message)

    def log_request(self, code="-", size="-"):
        pass   # replaced by the timed line of handle_one_request

    def handle_one_request(self):
        self._t0 = None
        super().handle_one_request()
        if self._t0 is None or not getattr(self, "command", None):
            return
        keys = sorted(urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query, keep_blank_values=True))
        path = urllib.parse.urlsplit(self.path).path + ("?" + "&".join(keys) if keys else "")
        self.log_message("%s %s %s %d bytes %.1f ms", self.command, path, self._status, self.wfile.count,
                         (time.monotonic() - self._t0) * 1000)

    def _headers(self, status, ctype, length, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def send_json(self, data, status=200, extra=None):
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = {"Cache-Control": "no-store"}
        headers.update(extra or {})
        self.send_body(body, "application/json; charset=utf-8", status, headers)

    def gzip_ok(self):
        return any(part.split(";")[0].strip() == "gzip" for part in self.headers.get("Accept-Encoding", "").split(","))

    def send_body(self, body, ctype, status=200, headers=None):
        """A response body, gzipped when larger than GZIP_MIN and the client accepts gzip.
        With an ETag header and a matching If-None-Match: 304, no body."""
        headers = dict(headers or {})
        etag = headers.get("ETag")
        if etag:
            headers["Vary"] = "Accept-Encoding"
            if status == 200 and etag in [t.strip() for t in self.headers.get("If-None-Match", "").split(",")]:
                return self._headers(304, ctype, 0, headers)
        if len(body) > GZIP_MIN and self.gzip_ok():
            body = gzip.compress(body, 6)
            headers["Content-Encoding"] = "gzip"
            headers["Vary"] = "Accept-Encoding"
        self._headers(status, ctype, len(body), headers)
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_html(self, text, status=200, etag=None, extra=None):
        """An HTML page or fragment (never cached: an ETag revalidates it, see send_body)."""
        headers = {"Cache-Control": "no-store"}
        if etag:
            headers["ETag"] = etag
        headers.update(extra or {})
        self.send_body(text.encode("utf-8"), "text/html; charset=utf-8", status, headers)

    def send_file(self, path, ctype=None, extra=None):
        """Stream a file in chunks, honouring a single Range; a JSON or HTML file up to MAX_BODY
        goes whole instead, gzipped when the client takes it (send_body)."""
        try:
            size = os.path.getsize(path)
            handle = open(path, "rb")
        except OSError:
            raise HttpError(404, "not found")
        with handle:
            ctype = ctype or mimetypes.guess_type(path)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype == "application/json":
                ctype += "; charset=utf-8"
            if ctype.startswith(("application/json", "text/html")) and size <= MAX_BODY and \
                    not (extra or {}).get("Content-Encoding") and not self.headers.get("Range"):
                return self.send_body(handle.read(), ctype, headers=extra)   # gzipped when larger than GZIP_MIN
            start, end, status = 0, size - 1, 200
            headers = {"Accept-Ranges": "bytes"}
            headers.update(extra or {})
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", "").strip())
            if match and (match.group(1) or match.group(2)) and "Content-Encoding" not in headers:
                if match.group(1):
                    start = int(match.group(1))
                    end = min(int(match.group(2)), size - 1) if match.group(2) else size - 1
                else:
                    start = max(0, size - int(match.group(2)))
                if start > end or start >= size:
                    self._headers(416, ctype, 0, {"Content-Range": "bytes */{}".format(size)})
                    return
                status = 206
                headers["Content-Range"] = "bytes {}-{}/{}".format(start, end, size)
            self._headers(status, ctype, end - start + 1, headers)
            if self.command == "HEAD":
                return
            handle.seek(start)
            left = end - start + 1
            while left > 0:
                block = handle.read(min(CHUNK, left))
                if not block:
                    break
                self.wfile.write(block)
                left -= len(block)

    def read_form(self):
        """An htmx post (application/x-www-form-urlencoded) -> {name: last value}"""
        if "application/x-www-form-urlencoded" not in self.headers.get("Content-Type", ""):
            raise HttpError(415, "send a form")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise HttpError(400, "bad Content-Length")
        if length > MAX_BODY:
            raise HttpError(413, "request too large")
        pairs = urllib.parse.parse_qsl(self.rfile.read(length).decode("utf-8", errors="replace"), keep_blank_values=True)
        return dict(pairs)

    def read_json(self):
        if "application/json" not in self.headers.get("Content-Type", ""):
            raise HttpError(415, "send application/json")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise HttpError(400, "bad Content-Length")
        if length > MAX_BODY:
            raise HttpError(413, "request too large")
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError:
            raise HttpError(400, "bad JSON")
        if not isinstance(data, dict):
            raise HttpError(400, "expected a JSON object")
        return data

    def check_origin(self):
        """Loopback Host only (stops DNS rebinding); same-origin writes only."""
        host = self.headers.get("Host", "")
        name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
        if name not in LOOPBACK:
            raise HttpError(403, "this server answers only on localhost")
        if self.command == "POST":
            origin = self.headers.get("Origin")
            if origin and urllib.parse.urlsplit(origin).netloc != host:
                raise HttpError(403, "cross-origin request refused")
            if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                raise HttpError(403, "cross-site request refused")

    def user(self):
        user = self.app.auth.identify(self.headers.get("Cookie"))
        if not user:
            raise HttpError(401, "log in first")
        return user

    def dispatch(self):
        try:
            self.check_origin()
            url = urllib.parse.urlsplit(self.path)
            query = urllib.parse.parse_qs(url.query)
            parts = [urllib.parse.unquote(p) for p in url.path.split("/") if p]
            self.route(parts, query)
        except HttpError as error:
            if self.headers.get("Content-Length", "0") != "0":   # a body perhaps unread: never parse it as the next request
                self.close_connection = True
            self.send_json({"error": error.message}, error.status)
        except store.Gone as error:   # deleted elsewhere: the page is told in its terms, and refreshes (main.js api)
            self.send_json({"error": error.page, "gone": True}, 409)
        except (store.StoreError, auth_mod.AuthError) as error:
            self.send_json({"error": str(error)}, 400)
        except repo.Conflict as error:
            self.send_json({"error": str(error)}, 409)
        except repo.RepoError as error:
            self.send_json({"error": str(error)}, 500)
        except compile_mod.BuildError as error:
            self.send_json({"error": str(error)}, error.status)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as error:  # a bug: report it, keep serving
            sys.stderr.write("error: {!r} on {}\n".format(error, self.path))
            try:
                self.send_json({"error": "internal error"}, 500)
            except Exception:
                self.close_connection = True

    do_GET = do_POST = do_HEAD = dispatch

    # ---- routes ----------------------------------------------------------
    def route(self, parts, query):
        get = self.command in ("GET", "HEAD")
        post = self.command == "POST"
        if get and not parts:
            return self.index(query)
        if get and parts[0] == "static":
            return self.static(parts[1:])
        if get and parts[0] == "assets" and len(parts) == 2:
            return self.asset(parts[1])
        if parts[:2] == ["api", "session"] and len(parts) == 2:
            return self.session()
        if parts[:1] != ["api"]:
            raise HttpError(404, "not found")
        user = self.user()
        if get and parts == ["api", "projects"]:
            return self.send_json([{"id": m["project"], "title": m["title"], "bundle": m["bundle_id"]}
                                   for m in bundle.list_projects(self.app.data_dir)])
        if len(parts) >= 4 and parts[1] == "p":
            project, what, rest = parts[2], parts[3], parts[4:]
            directory, manifest = self.app.bundle(project)
            if get and what == "manifest" and not rest:
                return self.send_json(self.manifest_data(project, manifest))
            if get and what == "status" and not rest:
                return self.send_json(self.status_data(project, manifest))
            if what == "compile" and not rest:
                if post:
                    body = self.read_json() or {}
                    # {"level": "part"}: the compile level (bundle.LEVELS), default normal
                    build, started = self.app.builds.start(project, user, str(body.get("level") or "normal"))
                    return self.send_json(dict(self.app.builds.status(project), build=build, started=started))
                if get:
                    return self.send_json(self.app.builds.status(project))
            if get and what == "grounding" and not rest:   # live grounding (App.grounding)
                return self.send_json(self.grounding_data(project, directory, manifest))
            if get and what == "grounding" and rest == ["marks"]:   # the not-yet-grounded icons of a file / of pages
                return self.grounding_marks(project, directory, manifest, query)
            if post and what == "grounding" and rest == ["redo"]:   # redo a grounding check
                return self.redo_grounding(project, directory, manifest, user)
            if post and what == "grounding" and rest == ["unsaved"]:   # the editor's unsaved text: its icons
                return self.grounding_unsaved(manifest)
            if get and what == "live" and not rest:   # the page's cheap poll: a new bundle, new grounding records, a new HEAD
                source = self.app.source(project)   # head: a commit outside the desk moves the diff base
                # files: each source file's blob id in the working tree now, so the editor
                # shows a change made on disk (an agent, another editor) without a reload
                files = {f["path"]: source.sha(f["path"]) for f in manifest["source"]["files"]} if source else {}
                # one digest of all ids (the plan-marks change test) and the ids of the files open in the editor (?open=a,b) only
                digest = repo.blob_sha(json.dumps(files, sort_keys=True).encode())
                self.app.done_live(project, files)   # a done paragraph changed on disk (agent, loop): trial
                opened = {p for p in (query.get("open") or [""])[0].split(",") if p}
                files = {p: files[p] for p in opened if p in files}
                running = self.app.builds.status(project)   # build: what the page's build poll needs to see change
                return self.send_json({"bundle": manifest["bundle_id"],
                                       "build": [(running[k] or {}).get("id") and [running[k]["id"], running[k].get("state")] for k in ("build", "other")],
                                       "grounding": self.app.grounding(project, directory, manifest)[0],
                                       "head": source.resolve("HEAD") if source else None,
                                       "files": files, "files_digest": digest, "plan": self.plan_stamp(project),   # plan: the plan files on disk
                                       "plan_sync": self.app.plan_sync_status(project),   # the plan sync icon
                                       "page": self.app.page_version})   # the page's code: changed after an update
            if get and what == "labels" and not rest:   # the labels' exact places (bundle.label_marks_read); none in an older bundle
                keys = {k for k in (query.get("keys") or [""])[0].split(",") if k}
                files = set(query.get("file") or [])
                data = self.labels_data(directory)   # only the asked labels: by key, or all of a file's
                data["labels"] = [e for e in data["labels"] if e.get("key") in keys or e.get("file") in files]
                etag = '"labels-{}-{:x}"'.format(manifest["bundle_id"], zlib.crc32(json.dumps(data["labels"], sort_keys=True).encode()))
                return self.send_json(data, extra={"ETag": etag, "Cache-Control": "private, no-cache"})
            if get and what == "plan" and not rest:   # the plan on disk now (App.plan)
                light = self.app.plan_light(project, directory, manifest)
                return self.send_body(light, "application/json; charset=utf-8", headers={
                    "Cache-Control": "no-cache", "ETag": '"{:x}"'.format(zlib.crc32(light))})
            if get and what == "hitl" and rest == ["item"]:   # one item with its places (the page's boot carries none)
                ident = (query.get("id") or [""])[0]
                item = next((i for i in self.hitl_data(directory).get("items") or [] if i.get("id") == ident), None)
                if item is None:
                    raise HttpError(404, "no such hitl item")
                etag = '"hitl-{}-{:x}"'.format(manifest["bundle_id"], zlib.crc32(json.dumps(item, sort_keys=True).encode()))
                return self.send_json(item, extra={"ETag": etag, "Cache-Control": "private, no-cache"})
            if get and what == "hitl" and not rest:
                return self.send_file(os.path.join(directory, what + ".json"), "application/json",
                                      {"Cache-Control": "no-cache"})
            if get and what == "synctex" and rest == ["lines"]:   # every line's PDF rects (synctex.Index.lines)
                part = None   # ?names=1: the files with typeset lines; ?file=F: that file's lines; ?pages=1,2: those pages' lines and left margins
                if "names" in query:
                    part = lambda index: {"files": sorted(index.lines())}
                elif "file" in query:
                    part = lambda index: index.subset(file=query["file"][0])
                elif "pages" in query:
                    try:
                        pages = sorted({int(n) for n in query["pages"][0].split(",") if n})
                    except ValueError:
                        raise HttpError(400, "pages are numbers")
                    part = lambda index: index.subset(pages=pages)
                etag = '"lines-{}{}"'.format(manifest["bundle_id"], "-{:x}".format(zlib.crc32(self.path.encode())) if part else "")
                if self.headers.get("If-None-Match") == etag:
                    return self._headers(304, "application/json", 0, {"ETag": etag, "Cache-Control": "private, no-cache"})
                body = self.app.sync_index(directory)[1] if not part else gzip.compress(
                    json.dumps(part(self.app.sync_index(directory)[0]), separators=(",", ":")).encode("utf-8"), 6)
                self._headers(200, "application/json", len(body),
                              {"Content-Encoding": "gzip", "Cache-Control": "private, no-cache", "ETag": etag})
                if self.command != "HEAD":
                    self.wfile.write(body)
                return None
            if get and what == "synctex" and rest == ["inverse"]:   # a PDF point -> its source line (synctex.Index.inverse)
                try:
                    page, x, y = (float(query[k][0]) for k in ("page", "x", "y"))
                except (KeyError, ValueError):
                    raise HttpError(400, "page, x and y are required")
                return self.send_json({"hit": self.app.sync_index(directory)[0].inverse(int(page), x, y)})
            if get and what == "synctex" and not rest:
                path = os.path.join(directory, "synctex.json.gz")
                if not os.path.isfile(path):
                    return self.send_json({"version": 1, "unit": 10, "files": [], "pages": []})
                # one URL for every bundle: revalidated by the bundle id, never a stale index after a republish
                etag = '"{}"'.format(manifest["bundle_id"])
                if self.headers.get("If-None-Match") == etag:
                    return self._headers(304, "application/json", 0, {"ETag": etag, "Cache-Control": "private, no-cache"})
                return self.send_file(path, "application/json",
                                      {"Content-Encoding": "gzip", "Cache-Control": "private, no-cache", "ETag": etag})
            if get and what == "pdf" and not rest:
                return self.send_file(os.path.join(directory, "document.pdf"), "application/pdf",
                                      {"Cache-Control": "private, max-age=86400",
                                       "ETag": '"{}"'.format(manifest["pdf"]["sha256"][:32])})
            if what == "file" and not rest:
                return self.file(project, directory, manifest, query, user)
            if get and what == "diff" and not rest:
                return self.diff(project, directory, manifest, query)
            if post and what == "commit" and not rest:   # commit
                return self.commit(project, directory, manifest, user)
            if post and what == "discard" and not rest:   # commit: Discard
                return self.discard(project, directory, manifest, user)
            if post and what == "verdict" and not rest:
                return self.verdict(project, directory, user)
            if post and what == "status" and not rest:   # status edit
                return self.set_status(project, user)
            if get and what == "plancheck" and not rest:   # plan markers: the paragraph changes on disk now
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query, keep_blank_values=True)
                if "file" not in query:   # the whole check (tests, tools)
                    return self.send_json(self.plan_check_data(project, directory, manifest))
                data = self.plan_check_data(project, directory, manifest, [f for f in query["file"] if f])   # the page: the open files' places
                etag = '"plancheck-{:x}"'.format(zlib.crc32(json.dumps(data, sort_keys=True).encode()))
                return self.send_json(data, extra={"ETag": etag, "Cache-Control": "private, no-cache"})
            if post and what == "plannode" and not rest:   # plan markers: Add node / Remove node
                return self.plan_node(project, directory, manifest, user)
            if post and what == "pdfwords" and not rest:   # a PDF selection -> its source words
                return self.pdf_words(directory, manifest)
            if what == "comments":
                return self.comments(project, directory, manifest, rest, user)
            if get and what == "ui" and rest == ["grounding"]:   # a citation's card (panes.grounding_card)
                return self.grounding_card(project, directory, manifest, query)
            if get and what == "ui" and rest == ["marks"]:   # the marks of a file / the pins of pages / one thread
                return self.ui_marks(project, directory, manifest, user, query)
            if get and what == "ui" and rest == ["bib"]:   # one bibliography entry's hover card (panes.bib_card)
                key = (query.get("key") or [""])[0]
                return self.send_html(panes.bib_card(key, self.app.bib_entries(directory).get(key)),
                                      etag='"bc-{}-{}"'.format(manifest["bundle_id"], hashlib.sha1(key.encode()).hexdigest()[:16]))
            if what == "ui" and rest == ["state"] and (get or post):   # the viewer's layout and place, kept per user (viewstate.py)
                if get:
                    return self.send_json(viewstate.read(self.app.data_dir, project, user.name))
                if int(self.headers.get("Content-Length") or 0) > viewstate.MAX_BYTES:
                    raise HttpError(413, "the state is larger than 64 KB")
                try:
                    viewstate.update(self.app.data_dir, project, user.name, self.read_json())
                except viewstate.ViewError as error:
                    raise HttpError(400, str(error))
                return self.send_html("", status=204)
            if what == "ui" and rest:   # the comments pane as HTML (render.py), for htmx
                return self.ui(project, directory, manifest, rest, query, user)
            if what == "angles":
                return self.angles(project, rest, user)
            if post and what == "goal" and len(rest) in (1, 2):   # the Goal tab of a plan node
                return self.goal(project, directory, manifest, rest, user)
            if what == "settings" and not rest:   # default model: the reviewer's settings
                if post:
                    self.app.store(project).set_default_model(user.name, (self.read_json() or {}).get("default_model"))
                return self.send_json(self.settings_data(project, user))
            if post and what == "engine" and not rest:   # the project's LaTeX engine, for every viewer
                self.app.builds.set_engine(project, str((self.read_json() or {}).get("engine") or ""))
                return self.send_json(self.engine_info(project))
        raise HttpError(404 if get or post else 405, "not found")

    # ---- the data of the endpoints the page's start needs, also embedded in the page (boot_script) ----
    def manifest_data(self, project, manifest):
        """The manifest the page reads: the source files as a list of paths (a file's sha and size come with GET file)."""
        source = dict(manifest["source"], files=[f["path"] for f in manifest["source"]["files"]])
        return {"manifest": dict(manifest, source=source), "repo": self.app.disk_status(project, manifest)}

    def status_data(self, project, manifest):
        return {"bundle": manifest["bundle_id"], "repo": self.app.disk_status(project, manifest)}

    # what only a citation's card reads: it comes with ui/grounding?id= when the card opens
    CARD_FIELDS = ("claim", "quote", "explanation", "checked", "anchor", "claim_sha256", "paper_status",
                   "stale_reason", "page", "assessed")

    def grounding_data(self, project, directory, manifest):
        """The records with what the icons need; the not-yet-grounded citations come per open file /
        visible page (grounding_marks), the card of a record when it opens (grounding_card)."""
        stamp, data = self.app.grounding(project, directory, manifest)
        cites = [{k: v for k, v in c.items() if k not in self.CARD_FIELDS} for c in data.get("citations") or []]
        out = dict(data, stamp=stamp, unchecked={}, citations=cites)
        out.pop("papers", None)      # the paper's status is in each record; the title comes with its card
        out.pop("titles", None)
        return out

    def grounding_card(self, project, directory, manifest, query):
        """GET ui/grounding?id=<record id>: the card's body (claim, quote, explanation ...) as HTML;
        ETag: the grounding stamp and the id."""
        stamp, data = self.app.grounding(project, directory, manifest)
        record_id = (query.get("id") or [""])[0]
        key = (query.get("key") or [""])[0]
        record = next((c for c in data.get("citations") or [] if record_id and c.get("id") == record_id), None)
        if record is None and not (key and not record_id):
            raise HttpError(404, "no grounding record " + record_id)
        key = record["key"] if record else key
        entry = self.app.bib_entries(directory).get(key) or {}
        title = entry.get("title") or (data.get("titles") or {}).get(key)
        etag = '"gc-{}"'.format(hashlib.sha1("{}|{}|{}|{}".format(stamp, record_id, key, manifest["bundle_id"]).encode()).hexdigest()[:20])
        head = panes.bib_title(title)
        return self.send_html(head + (panes.grounding_card(record) if record else ""), etag=etag)

    def ui_marks(self, project, directory, manifest, user, query):
        """The marks data (render.mark_data) of threads, as the editor marks and PDF pins need
        it: ?file=F (anchored in F), ?pages=a,b (pins on those PDF pages: a PDF anchor, the build's
        mark, or the first typeset line of the comment's text), ?id=ID (one thread). Each may repeat
        and they combine (one request for everything fetched): the union, one ETag. Resolved
        ones only with resolved=1. {"threads": [...]}; ETag + gzip (send_body)."""
        threads = self.comment_threads(project, directory, manifest, user)
        if (query.get("resolved") or [""])[0] != "1":
            threads = [t for t in threads if t["status"] != "resolved"]
        files, idents = set(query.get("file") or []), set(query.get("id") or [])
        try:
            pages = {int(n) for value in query.get("pages") or [] for n in value.split(",") if n}
        except ValueError:
            raise HttpError(400, "pages are numbers")
        lines = self.app.sync_index(directory)[0].subset(pages=sorted(pages))["lines"] if pages else {}

        def wanted(t):   # any one of the parts asks for it
            a = t["anchor"]
            if t["id"] in idents:
                return True
            if a.get("type") == "source" and a.get("file") in files:
                return True
            if a.get("type") == "pdf":
                return a.get("page") in pages
            if a.get("type") != "source" or not pages:
                return False
            if t.get("mark"):
                return t["mark"].get("page") in pages
            return bool(lines.get(a.get("file"), {}).get((t.get("at") or {}).get("line")))
        threads = [t for t in threads if wanted(t)]
        out = json.dumps({"threads": [render.mark_data(t) for t in threads]}, separators=(",", ":"), sort_keys=True).encode("utf-8")
        return self.send_body(out, "application/json; charset=utf-8", headers={
            "Cache-Control": "private, no-cache", "ETag": '"marks-{:x}"'.format(zlib.crc32(out))})

    def grounding_marks(self, project, directory, manifest, query):
        """The not-yet-grounded citations the overlay needs: ?file=<name> (the editor: the file on
        disk) or ?pages=1,2 (the PDF: the bundle's text, with `at` limited to those pages).
        {"stamp", "files": [{"file", "sha", "items": [{state, key, line, from, ch, ki (key index),
        nth, at?, previous?}]}]}; ETag: the grounding stamp and the query."""
        stamp, data = self.app.grounding(project, directory, manifest)
        un = data.get("unchecked") or {}
        file = (query.get("file") or [None])[0]
        pages = None
        if not file:
            try:
                pages = {int(n) for n in (query.get("pages") or [""])[0].split(",") if n}
            except ValueError:
                raise HttpError(400, "pages: a comma separated list of page numbers")
        by = {}
        for u in un.get("editor" if file else "pdf") or []:
            if file and u["file"] != file:
                continue
            at = [a for a in u.get("at") or [] if a["page"] in pages] if pages is not None else None
            if pages is not None and not at:
                continue
            item = {"state": u["state"], "key": u["key"], "line": u["line"], "from": u["from"], "ch": u["ch"],
                    "ki": u["cite"]["key_index"], "nth": u["cite"]["nth"]}
            if at is not None:
                item["at"] = at
            if u.get("previous"):
                item["previous"] = u["previous"]
            by.setdefault((u["file"], u["sha"]), []).append(item)
        body = {"stamp": stamp, "files": [{"file": f, "sha": sha, "items": items} for (f, sha), items in sorted(by.items())]}
        etag = '"gm-{}-{}"'.format(hashlib.sha1("{}|{}|{}".format(stamp, file, sorted(pages) if pages is not None else "").encode()).hexdigest()[:20], manifest["bundle_id"])
        return self.send_body(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
                              "application/json; charset=utf-8", 200, {"Cache-Control": "no-cache", "ETag": etag})

    def plan_check_data(self, project, directory, manifest, files=None):
        """The check; with `files` (a list, maybe empty) only what the page needs: the paragraph changes
        and the places (nodes) lying in those files, no shas and no order."""
        out = self.plan_check_out(project, directory, manifest) or self.plan_check(project, directory, manifest)["out"]
        if files is None:
            return out
        keep = set(files)
        slim = {k: v for k, v in out.items() if k not in ("nodes", "shas", "order")}
        slim["nodes"] = {i: n for i, n in out.get("nodes", {}).items() if n.get("file") in keep}
        return slim

    def settings_data(self, project, user):
        st = self.app.store(project)
        return dict({"default_model": st.default_model(user.name), "models": sorted(st.models)}, **self.engine_info(project))

    @staticmethod
    def labels_data(directory):
        path = os.path.join(directory, "labels.json")
        if not os.path.isfile(path):
            return {"version": 1, "labels": []}
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)

    def hitl_data(self, directory):
        return util.read_json(os.path.join(directory, "hitl.json"), default={"sections": [], "items": []})

    def boot_script(self, project, directory, manifest, user):
        """What the page's start would fetch (manifest, plan, hitl, labels, settings, plancheck, grounding), as the endpoints answer it, in one <script type="application/json" id="boot">."""
        boot = {"project": project, "manifest": self.manifest_data(project, manifest),
                "plan": json.loads(self.app.plan_light(project, directory, manifest)),
                "settings": self.engine_info(project),   # the engine only (the compile levels); the model and its list come when the gear opens or the ask button shows
                "plancheck": self.plan_check_data(project, directory, manifest, []),
                "grounding": self.grounding_data(project, directory, manifest),
                "view": viewstate.read(self.app.data_dir, project, user.name)}   # the user's layout and place (viewstate.py)
        place = boot["view"].get("place") if isinstance(boot["view"].get("place"), dict) else {}
        if place.get("file") in (manifest.get("source") or {}).get("files", []):   # the open file's text: the editor starts with it
            try:
                boot["file"] = self.file_data(project, directory, manifest, place["file"])
            except (OSError, ValueError, HttpError):
                pass
        text = json.dumps(boot, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
        return '<script type="application/json" id="boot">' + text + "</script>"

    def engine_info(self, project):
        """{"engine": the project's build engine, None without a build, "engines": the choices}"""
        engine = self.app.builds.can_build(project) and self.app.config.engine(project)
        return {"engine": engine or None, "engines": list(config_mod.ENGINES)}

    def static(self, rest):
        if not rest or any(p.startswith(".") or "/" in p or "\\" in p for p in rest):
            raise HttpError(404, "not found")
        path = os.path.join(STATIC, *rest)
        if not os.path.isfile(path):
            raise HttpError(404, "not found")
        if rest[0] == "vendor":
            return self.send_file(path, extra={"Cache-Control": "public, max-age=604800"})
        # the page's own files (served one by one without a bundle): revalidated, a 304 when unchanged
        st = os.stat(path)
        etag = '"{:x}-{:x}"'.format(st.st_mtime_ns, st.st_size)
        if self.headers.get("If-None-Match") == etag:
            return self._headers(304, mimetypes.guess_type(path)[0] or "application/octet-stream", 0,
                                 {"ETag": etag, "Cache-Control": "no-cache"})
        return self.send_file(path, extra={"Cache-Control": "no-cache", "ETag": etag})

    def asset(self, name):
        """A bundled asset (assets.py): its name holds its content's hash, so it never changes."""
        path = self.app.assets.path(name)
        if not path:
            raise HttpError(404, "not found")
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        headers = {"Cache-Control": "public, max-age=31536000, immutable", "Vary": "Accept-Encoding"}
        if self.gzip_ok() and os.path.isfile(path + ".gz"):
            headers["Content-Encoding"] = "gzip"
            return self.send_file(path + ".gz", ctype, headers)
        return self.send_file(path, ctype, headers)

    def index(self, query):
        """The page, with the panes rendered in it for the project of ?project=, else the
        cookie rd_project, else the first one: the plan tree (its folds from the cookie
        rd_fold_<project>), the items to decide, the comments list, the plan sync icon, and
        in the detail panel the thread of ?thread=, the plan node of ?node= or the item of
        ?item=."""
        user = self.app.auth.identify(self.headers.get("Cookie"))
        poll = poll_ms(query)
        projects = [m["project"] for m in bundle.list_projects(self.app.data_dir)]
        cookie = re.search(r"(?:^|;\s*)rd_project=([^;]+)", self.headers.get("Cookie", ""))
        wanted = (query.get("project") or [None])[0] or (urllib.parse.unquote(cookie.group(1)) if cookie else None)
        project = wanted if wanted in projects else (projects[0] if projects else None)
        sel = (query.get("thread") or [""])[0]
        pick = next((("plan" if k == "node" else "hitl", query[k][0]) for k in ("node", "item") if query.get(k)), None)
        fill = {"ui:comments": '<div id="comments-list" data-project=""></div>', "ui:detail": render.placeholder(),
                "ui:plan": '<div id="plan-list" data-project=""></div>', "ui:hitl": '<div id="hitl-list" data-project=""></div>',
                "ui:plansync": panes.plan_sync(None), "ui:count-plan": "", "ui:count-hitl": "", "ui:count-comments": "", "ui:boot": ""}
        if user and project:
            directory, manifest = self.app.bundle(project)
            ctx = self.ui_ctx(project, directory, manifest, user, poll)
            threads = self.comment_threads(project, directory, manifest, user)
            # the comments tab, when hidden: its list comes by ajax when the tab is clicked; the marks
            # and pins come by ajax (ui/marks) for the open file and the rendered pages
            fill["ui:comments"] = '<div id="comments-list" data-project="{}"></div>'.format(render.esc(project))
            if viewstate.read(self.app.data_dir, project, user.name).get("sideTab") == "comments":
                fill["ui:comments"] = render.comments_list(threads, ctx, "", True, sel or None)[0]   # the tab the viewer left open: its list is in the page
            fill["ui:count-comments"] = str(sum(1 for t in threads if t["status"] == "open") or "")
            data = PaneData(self, project, directory, manifest, user)
            thread = next((t for t in threads if t["id"] == sel), None)
            if thread:
                fill["ui:detail"] = render.thread_detail(thread, ctx, self.steps(project, thread))
                pick = None
            else:
                sel = ""
            fill["ui:plan"] = self.ui_plan_list(project, data, ctx, {}, pick)[0]
            fill["ui:hitl"] = self.ui_hitl_list(data, ctx, {}, pick)[0]
            fill["ui:count-plan"] = str(len(data.plan.get("nodes") or {}) or "")
            fill["ui:count-hitl"] = re.search(r'data-count="(\d*)"', fill["ui:hitl"]).group(1)
            fill["ui:plansync"] = panes.plan_sync(self.app.plan_sync_status(project), project)
            try:
                fill["ui:boot"] = self.boot_script(project, directory, manifest, user)
            except (OSError, ValueError):
                pass   # the page then fetches each, as a later project switch does
            if pick:
                fill["ui:detail"] = self.ui_detail(data, ctx, pick)[0]
        with open(os.path.join(STATIC, "index.html"), encoding="utf-8") as handle:
            page = handle.read()
        fill.update({"assets:head": self.app.assets.head(), "assets:body": self.app.assets.body(), "ui:sel": render.esc(sel),
                     "ui:pick": render.esc(":".join(pick) if pick else ""), "ui:poll": str(poll)})
        for key, value in fill.items():
            page = page.replace("<!--{}-->".format(key), value)
        if user and project:
            view = viewstate.read(self.app.data_dir, project, user.name)
            page = viewhtml.apply(page, view)   # the layout, as the page was left
            shown = (view.get("place") or {}).get("file") if isinstance(view.get("place"), dict) else None
            if isinstance(shown, str) and shown in (manifest.get("source") or {}).get("files", []):
                page = page.replace('<span id="file" title="Open file"></span>', '<span id="file" title="Open file">{}</span>'.format(render.esc(shown)), 1)
        etag = '"{}"'.format(repo.blob_sha(page.encode("utf-8"))[:20])
        return self.send_html(page, etag=etag, extra={"Cache-Control": "private, no-cache"})

    # ---- the panes, rendered here (render.py, panes.py) and swapped in by htmx ----------
    def ui_ctx(self, project, directory, manifest, user, poll):
        """What the fragments need besides the threads (render.Ctx)."""
        titles, items = self.app.labels(project, directory, manifest)
        return render.Ctx(project, user.name, titles, items, manifest["bundle_id"],
                          self.app.store(project).default_model(user.name), poll,
                          viewstate.reads(self.app.data_dir, project, user.name))

    def mark_read(self, project, ctx, threads):
        """The viewer opened `threads`: record it (viewstate.mark_read) and show it in this request's chips."""
        ctx.reads.update(viewstate.mark_read(self.app.data_dir, project, ctx.user, [t for t in threads if t]))

    def steps(self, project, thread):
        """A working request's last steps (store.activity), for its Details."""
        if (thread.get("request") or {}).get("state") != "working":
            return None
        return self.app.store(project).activity(thread["id"])

    def plan_check_out(self, project, directory, manifest):
        """plan_check's "out" (the plan placed in the files on disk now), kept until the bundle,
        a plan file or a source file on disk changes; None without a plan directory."""
        entry = self.plan_entry(project)
        if not entry or not entry.get("plan_dir") or not os.path.isdir(entry["plan_dir"]):
            return None
        source = self.app.source(project)
        names = [f["path"] for f in manifest["source"]["files"]]
        key = (manifest["bundle_id"], plantree.stamp(entry["plan_dir"]),
               tuple(source.read(n)[1] for n in names) if source else None)
        with self.app.check_lock:
            cached = self.app.check_cache.get(project)
            if cached and cached[0] == key:
                return cached[1]
        out = self.plan_check(project, directory, manifest)["out"]
        with self.app.check_lock:
            self.app.check_cache[project] = (key, out)
        return out

    def ui_plan_list(self, project, data, ctx, params, pick):
        """The plan tree (panes.plan_list) with its folds from the cookie rd_fold_<project>."""
        name = "rd_fold_" + re.sub(r"[^A-Za-z0-9_-]", "_", project)
        got = re.search(r"(?:^|;\s*)" + re.escape(name) + r"=([^;]*)", self.headers.get("Cookie", ""))
        toggled = [x for x in urllib.parse.unquote(got.group(1)).split(",") if x] if got else []
        return panes.plan_list(data.view(), ctx, params.get("pq", ""), toggled, pick, oob_swap=params.get("oob") == "1")

    def ui_hitl_list(self, data, ctx, params, pick, oob_swap=False):
        return panes.hitl_list(data.hitl, data.threads, ctx, params.get("q", ""), params.get("settled") == "1", pick, oob_swap)

    def ui_detail(self, data, ctx, pick):
        """The detail panel of a plan node or an item to decide. -> (html, etag)"""
        kind, ident = pick
        if kind == "plan":
            anchor = {"type": "plan", "node": ident}
            return panes.plan_detail(data.view(), ident, ctx, data.angles.get("plan:" + ident), data.threads,
                                     data.steps(panes.open_on(data.threads, **anchor)))
        return panes.hitl_detail(data.hitl, ident, ctx, data.threads,
                                 data.steps(panes.open_on(data.threads, type="hitl", item=ident)))

    def ui(self, project, directory, manifest, rest, query, user):
        """GET ui/comments: the comments list (render.comments_list; its ETag: a 304 when
        unchanged); ui/thread/ID: a thread's detail; ui/thread/ID/view: its messages and
        request chip (polled while a request is pending); ui/compose?anchor=JSON[&ask=1]: a
        new comment's composer; ui/plan: the plan tree; ui/plan/ID: a plan node's detail;
        ui/hitl: the items to decide; ui/hitl/ID: an item's detail; ui/plansync: the plan
        sync icon; ui/angle/UNIT/ID/edit: an angle's edit form. POST (forms): ui/comments (a
        new comment, or a draft posted), ui/drafts (what is typed in a composer, kept as a
        draft), ui/thread/ID/ reply, status, delete, stop, discard; ui/status (a plan or
        writing-loop status), ui/plannode (Add, Remove or Create node), ui/goal/ID[/angles|/write],
        ui/angle/UNIT/ propose, edit, choose; ui/verdict. A post answers with the fragments
        to swap, out of band: the lists it changed, and the detail panel when it shows what
        was acted on (the form fields sel: the thread selected, pick: plan:ID or hitl:ID),
        with HX-Trigger events for the page's own code (main.js)."""
        post = self.command == "POST"
        params = {k: v[-1] for k, v in query.items()}
        if post:
            params.update(self.read_form())
        ctx = self.ui_ctx(project, directory, manifest, user, poll_ms({"poll": [params.get("poll", "")]}))
        sel = params.get("sel") or ""
        kind, _, ident = (params.get("pick") or "").partition(":")
        pick = (kind, ident) if kind in ("plan", "hitl") and ident and not sel else None
        open_only, q = params.get("open") == "1", params.get("q", "")
        data = PaneData(self, project, directory, manifest, user)
        if not post:
            if rest == ["compose"]:
                try:
                    target = json.loads(params.get("anchor") or "")
                except ValueError:
                    raise HttpError(400, "anchor must be JSON")
                if not isinstance(target, dict) or target.get("type") != "source":
                    raise HttpError(400, "a new comment's composer is for source text")
                return self.send_html(render.new_comment(ctx, target, params.get("ask") == "1"))
            if rest == ["plan"]:
                text, etag = self.ui_plan_list(project, data, ctx, params, pick)
                return self.send_html(text, etag=etag)
            if rest == ["hitl"]:
                text, etag = self.ui_hitl_list(data, ctx, params, pick)
                return self.send_html(text, etag=etag)
            if len(rest) == 2 and rest[0] in ("plan", "hitl"):
                self.mark_read(project, ctx, panes.open_on(data.threads, **({"type": "plan", "node": rest[1]} if rest[0] == "plan" else {"type": "hitl", "item": rest[1]})))
                text, etag = self.ui_detail(data, ctx, (rest[0], rest[1]))
                return self.send_html(text, etag=etag)
            if rest == ["plansync"]:
                return self.send_html(panes.plan_sync(self.app.plan_sync_status(project), project))
            if len(rest) == 4 and rest[0] == "angle" and rest[3] == "edit":
                record = data.angles.get(rest[1]) or {}
                proposal = next((x for x in record.get("proposals") or [] if x["id"] == rest[2]), None)
                if not proposal:
                    raise HttpError(404, "no such angle")
                return self.send_html(panes.angle_edit(rest[1], proposal, ctx, params.get("node") or ""))
            threads = self.comment_threads(project, directory, manifest, user)
            by_id = {t["id"]: t for t in threads}
            if rest == ["comments"]:
                key = (project, user, q, open_only, sel, ctx.poll)
                seen = self.headers.get("If-None-Match", "").strip().strip('"')
                with self.app.comments_lock:
                    prev = self.app.comments_seen.get(seen)
                prev = prev[1] if prev and prev[0] == key else None
                text, etag, snap, meta = render.comments_poll(threads, ctx, q, open_only, sel, prev=prev)
                with self.app.comments_lock:
                    cache = self.app.comments_seen
                    cache[etag.strip('"')] = (key, snap)
                    while len(cache) > 32:
                        cache.pop(next(iter(cache)))
                if meta is None:
                    return self.send_html(text, etag=etag)
                # only the rows that changed: swapped out of band; the list's ETag and count by an event (main.js)
                return self.send_html(text, etag=etag, extra={"HX-Reswap": "none", "HX-Trigger": json.dumps(
                    {"desk-comments-meta": {"etag": etag.strip('"'), "count": str(meta["count"])}})})
            if len(rest) == 2 and rest[0] == "thread":
                thread = by_id.get(rest[1])
                self.mark_read(project, ctx, [thread])
                return self.send_html(render.thread_detail(thread, ctx, thread and self.steps(project, thread)))
            if len(rest) == 3 and rest[0] == "thread" and rest[2] == "view":
                thread = by_id.get(rest[1])
                if thread is None and params.get("ident"):   # one under a plan node or an item: gone from it
                    return self.send_html("")
                if thread is None:
                    return self.send_html(render.detail_oob(render.thread_detail(None, ctx)), extra={"HX-Reswap": "none"})   # (out of band: a retarget fails when the polling view is already gone)
                self.mark_read(project, ctx, [thread])
                text, etag = render.thread_view(thread, ctx, self.steps(project, thread), ident=params.get("ident") or "thread-view")
                return self.send_html(text, etag=etag)
            raise HttpError(404, "not found")
        answer = Answer(self, data, ctx, params, sel, pick)
        if rest in (["comments"], ["drafts"]):
            return self.ui_compose(rest[0], params, user, answer)
        if rest == ["status"]:
            return self.ui_status(params, user, answer)
        if rest == ["plannode"]:
            return self.ui_plannode(params, user, answer)
        if rest[:1] == ["goal"] and len(rest) in (2, 3):
            return self.ui_goal(rest[1:], params, user, answer)
        if rest[:1] == ["angle"] and len(rest) == 3:
            return self.ui_angle(rest[1], rest[2], params, user, answer)
        if rest == ["verdict"]:
            thread = self.verdict_action(project, directory, params, user)
            answer.say({"approve": "Approved; queued for Claude", "revise": "Revise request queued for Claude",
                        "withdraw": "Verdict withdrawn"}.get(params.get("verdict"), "Verdict recorded"))
            return answer.send(lists=("comments", "hitl"), detail=("hitl", thread["anchor"]["item"]))
        if len(rest) != 3 or rest[0] != "thread":
            raise HttpError(404, "not found")
        st = self.app.store(project)
        tid, action = rest[1], rest[2]
        show = None   # the thread whose detail goes out with the list
        try:
            if action == "reply":
                st.reply(tid, user.name, params.get("text"))
                self.mark_read(project, ctx, [st.thread(tid)])
                answer.events["desk-reply-sent"] = {"thread": tid}
                show = tid if not pick else None
            elif action == "status":
                st.set_status(tid, user.name, params.get("status"))
                answer.say("Comment resolved" if params.get("status") == "resolved" else "Comment reopened")
                if params.get("status") == "resolved":
                    answer.events["desk-reply-sent"] = {"thread": tid}   # a resolved thread keeps no reply draft
            elif action == "delete":
                if params.get("all") == "1":
                    st.delete_thread(tid, user.name)
                    answer.say("Comment deleted")
                else:
                    was = st.thread(tid)
                    answered = store.answers_to(was, params.get("message") or "")
                    st.delete_message(tid, user.name, params.get("message") or "")
                    answer.say("Message and Claude's answer deleted" if answered else "Message deleted")
            elif action == "stop":
                working = (st.requests().get(tid) or {}).get("state") == "working"
                st.stop(tid, user.name)   # out of the queue first: the session ends as stopped
                agent_mod.stop(project, tid)   # its running session, if any: the process group killed
                answer.say("Claude stopped" if working else "Request cancelled")
            elif action == "discard":
                st.discard_draft(tid, user.name)
                answer.say("Draft deleted")
                if sel == tid:
                    answer.events["desk-select"] = {"id": None}
            else:
                raise HttpError(404, "not found")
        except store.NotYours as error:
            raise HttpError(403, str(error))
        except (store.Busy, store.NothingPending) as error:
            raise HttpError(409, str(error))
        if action != "discard" and sel == tid:
            show = tid
        return answer.send(show=show)

    def ui_compose(self, what, params, user, answer):
        """POST ui/comments: post the composer's text, a new comment on its anchor, or its
        draft (submit_draft) when it has one; POST ui/drafts: keep the text as a draft (made,
        changed, or deleted when the box is left empty). A comment on a plan node or an item
        leaves the selection on it: its detail comes back with the new thread in it."""
        project, directory, manifest = answer.data.project, answer.data.directory, answer.data.manifest
        st = self.app.store(project)
        draft_id, text, ask = params.get("draft") or "", params.get("text") or "", params.get("ask") == "1"
        try:
            target = json.loads(params.get("anchor") or "{}")
        except ValueError:
            raise HttpError(400, "anchor must be JSON")
        on_source = isinstance(target, dict) and target.get("type") == "source"
        try:
            if what == "comments":
                if draft_id:
                    thread = st.submit_draft(draft_id, user.name, text)
                else:
                    if on_source:
                        target = self.source_anchor(project, directory, manifest, target)
                    thread = st.add_thread(user.name, target, text, claude_chat=ask)
                answer.say("Asked Claude" if thread.get("claude_chat") else "Comment added")
                if answer.pick:
                    return answer.send()
                answer.events["desk-select"] = {"id": thread["id"]}
                answer.sel = thread["id"]
                return answer.send(show=thread["id"])
            if draft_id and not text.strip():
                st.discard_draft(draft_id, user.name)
                draft_id = ""
            elif draft_id:
                st.edit_draft(draft_id, user.name, text)
            elif text.strip():
                if on_source:
                    target = self.source_anchor(project, directory, manifest, target)
                draft_id = st.add_draft(user.name, target, text, claude_chat=ask)["id"]
                if not answer.pick:   # (a draft in a plan node's or an item's detail stays there, the selection on it)
                    answer.events["desk-draft"] = {"id": draft_id}
            else:
                return self.send_html("", status=204)
        except store.NotYours as error:
            raise HttpError(403, str(error))
        except store.NoDraft:   # posted or deleted already (a late save): nothing to keep
            return self.send_html("", status=204)
        if not answer.pick:
            answer.sel = draft_id or answer.sel
        return answer.send(detail=False, extra=render.draft_box(answer.ctx, draft_id, oob=True))

    def ui_status(self, params, user, answer):
        """POST ui/status: a plan node's status (the plans tool, with its roll-up) or its
        writing-loop status (its goal data), picked in the status menu."""
        r = self.status_action(answer.data.project, params, user)
        answer.say(" · ".join("{}: {} → {}".format(c["id"], c.get("was") or "none", c["status"]) for c in r["changed"]) +
                   ("" if r["bundle"] else " (the plan pane updates when the running build ends)"))
        answer.events["desk-plan"] = {}
        return answer.send(lists=("plan",))

    def ui_plannode(self, params, user, answer):
        """POST ui/plannode: Add node, Remove node or Create node (plan_node)."""
        r = self.plan_node_action(answer.data.project, answer.data.directory, answer.data.manifest, params, user)
        later = "" if r["bundle"] else " (the plan pane updates when the running build ends)"
        action = params.get("action")
        if action == "add":
            answer.say("Added plan node {} and its marker above {}:{}".format(r["node"], params.get("file"), params.get("line")) + later)
        elif action == "create":
            answer.say("Created plan node {} under {} (backlog), placed by its marker at {}:{}".format(
                r["node"], r.get("parent"), params.get("file"), params.get("line")) + later)
        else:
            answer.say("Removed plan node {}".format(r["node"]) + later)
            if answer.pick == ("plan", r["node"]):
                answer.events["desk-select"] = {"id": None}
                answer.pick = None
        answer.events["desk-plan"] = {"file": r.get("file"), "sha": r.get("sha")}
        return answer.send(lists=("plan",))

    def ui_goal(self, rest, params, user, answer):
        """POST ui/goal/ID: the node's goal; ui/goal/ID/angles, /write: ask Claude (goal)."""
        data = answer.data
        r = self.goal_action(data.project, data.directory, data.manifest, rest, params, user)
        node = rest[0]
        if len(rest) == 1:
            answer.say("Goal of {} saved in its goal data ({})".format(node, r["goal"].get("status")) +
                       ("" if r["bundle"] else " (the plan pane updates when the running build ends)"))
            answer.events["desk-plan"] = {}
            return answer.send(lists=("plan",), detail=("plan", node))
        what = "angles for {}".format(node) if rest[1] == "angles" else "write the paragraph of {}".format(node)
        answer.say(("Asked Claude: " if r["created"] else "Already asked Claude: ") + what)
        return answer.send(lists=("comments", "plan"), detail=("plan", node))

    def ui_angle(self, unit, action, params, user, answer):
        """POST ui/angle/UNIT/propose (the comment box's text: "Add as angle", its draft
        deleted with it), edit or choose."""
        body = dict(params, statement=params.get("text")) if action == "propose" else params
        self.angle_action(answer.data.project, unit, action, body, user)
        lists = ("plan", "comments") if action == "propose" else ("plan",)
        if action == "propose":
            answer.say("Angle added")
        elif unit.startswith("plan:"):
            answer.events["desk-plan"] = {}   # the goal data changed
        node = params.get("node") or (unit[len("plan:"):] if unit.startswith("plan:") else "")
        return answer.send(lists=lists, detail=("plan", node) if node else None)

    def session(self):
        auth = self.app.auth
        if self.command == "POST":
            body = self.read_json()
            if body.get("logout"):
                auth.logout(self.headers.get("Cookie"))
                return self.send_json({"user": None},
                                      extra={"Set-Cookie": auth.cookie_header("", self.app.secure_cookies)})
            try:
                user, token = auth.login(str(body.get("name", "")))
            except auth_mod.AuthError as error:
                raise HttpError(403, str(error))
            return self.send_json({"user": {"id": user.id, "name": user.name}},
                                  extra={"Set-Cookie": auth.cookie_header(token, self.app.secure_cookies)})
        user = auth.identify(self.headers.get("Cookie"))
        return self.send_json({"user": {"id": user.id, "name": user.name} if user else None})

    def file(self, project, directory, manifest, query, user):
        if self.command == "POST":
            body = self.read_json()
            path, text = body.get("path"), body.get("text")
            if not isinstance(path, str) or not isinstance(text, str):
                raise HttpError(400, "path and text are required")
            self.app.file_text(project, manifest, directory, path)  # 404 unless editable
            if len(text.encode("utf-8")) > bundle.MAX_SOURCE_BYTES:
                raise HttpError(413, "file too large")
            source = self.app.source(project)
            if not source:
                raise HttpError(400, "the project's sources are not in a git repository the server knows "
                                     "(config), so the desk cannot save")
            base = body.get("base") if isinstance(body.get("base"), str) else None
            if body.get("merge"):   # the editor's unsaved edits onto the file on disk now; nothing written
                if base is None:
                    raise HttpError(400, "base is required to merge")
                steps = body.get("steps")
                return self.send_json(source.merge(path, base, text, steps=steps if isinstance(steps, list) else None,
                                                   utf16=True))
            with self.app.lock(project):
                steps = body.get("steps")
                before = source.read(path)[0]   # the file on disk just before the save
                before = before.decode("utf-8", errors="replace") if before is not None else None
                saved = source.save(path, text, str(body.get("base_sha", "")), base,
                                    steps=steps if isinstance(steps, list) else None, kind="editor", utf16=True,
                                    brk=body.get("break") is True)
                if saved.get("changed"):   # the reviewer's own save: its done paragraphs stay done
                    self.app.done_desk_save(project, path, before)
            if saved.get("changed"):
                self.app.plan_sync_soon(project)
            saved["repo"] = self.app.disk_status(project, manifest)
            return self.send_json(saved)
        return self.send_json(self.file_data(project, directory, manifest, (query.get("path") or [""])[0]))

    def file_data(self, project, directory, manifest, path):
        """What GET file answers; also embedded in the page for the open file of the saved place (boot_script)."""
        text, sha, published = self.app.file_text(project, manifest, directory, path)
        out = {"path": path, "text": text, "sha": sha, "same_as_published": text == published}
        if text != published:
            out["line_map"] = anchor.line_map(published, text)
        return out

    def diff(self, project, directory, manifest, query):
        """The hunks of a source file (the working tree's now) against a revision: `base`
        names it as git does; HEAD is the source repository's HEAD now (commit:
        source.py), or without one the project's commit of the build (repo.resolve)."""
        path = (query.get("path") or [""])[0]
        base = (query.get("base") or ["HEAD"])[0] or "HEAD"
        text, sha, published = self.app.file_text(project, manifest, directory, path)
        source, rev = self.app.source(project), None   # commit
        if source:
            try:
                rev = source.resolve(base)
            except repo.RepoError as error:
                raise HttpError(400, str(error))
            old = source.show(rev, path) if rev else None
        if not rev:
            work = repo.Repo(self.app.data_dir, project)
            if not work.state():
                return self.send_json({"path": path, "base": base, "rev": None, "hunks": [],
                                       "error": "no review repository"})
            src = manifest["source"]
            head = work.state().get("head")
            if not head and work.has(src.get("commit")):
                head = src["commit"]
            try:
                rev = work.resolve(base, head)
            except repo.RepoError as error:
                raise HttpError(400, str(error))
            old = work.show(rev, path)
        # sha: the blob id of the text diffed, which a Discard names (source.discard)
        out = {"path": path, "base": base, "rev": rev, "sha": sha, "new_file": old is None, "hunks": diff_mod.hunks(old, text),
               "can_commit": bool(source) and base == "HEAD"}   # commit
        # the PDF change bars from the build's line marks; saved edits since the build: only
        # the lines the build had (anchor.line_map) have marks
        line_map = anchor.line_map(published, text) if text != published else None
        marks = linemarks.load(os.path.join(directory, "linemarks.json"))
        for hunk, bars in zip(out["hunks"], linemarks.bars(out["hunks"], marks, path, line_map)):
            hunk["bars"] = bars
        # the diff underline: each hunk's added and removed words, in the source and (diffmarks) the PDF
        if out["hunks"]:
            saved = diff_mod.lines(text)
            for hunk in out["hunks"]:
                hunk["changes"] = diff_mod.changes(hunk, saved)
            words = self.app.words(directory)
            for hunk, found in zip(out["hunks"], diffmarks.places([h["changes"] for h in out["hunks"]], words, path,
                                                                  published, text, line_map)):
                hunk["word_marks"] = found
        return self.send_json(out)

    def commit(self, project, directory, manifest, user):   # commit
        """Commit one hunk ({"hunk": ...}) or all hunks ({"all": true}) of a file, as
        the desk shows it against HEAD, in the source repository (source.py)."""
        body = self.read_json()
        path = body.get("path")
        if not isinstance(path, str) or not isinstance(body.get("message"), str):
            raise HttpError(400, "path and message are required")
        text = self.app.file_text(project, manifest, directory, path)[0]   # 404 unless a source file
        source = self.app.source(project)
        if not source:
            raise HttpError(400, "the project's sources are not in a git repository the server knows (config)")
        try:
            if body.get("all") is True:
                hunks = diff_mod.hunks(source.show("HEAD", path), text)
            else:
                hunks = [source_mod.parse_hunk(body.get("hunk"))]
            with self.app.lock(project):
                sha = source.commit(path, hunks, body["message"])
        except ValueError as error:
            raise HttpError(400, str(error))
        self.app.plan_sync_soon(project)
        return self.send_json({"commit": sha, "short": sha[:7], "path": path, "hunks": len(hunks), "by": user.name})

    def discard(self, project, directory, manifest, user):   # commit: Discard
        """Throw away one hunk ({"hunk": ...}) or all hunks ({"all": true}) of a file
        against HEAD in the source repository's working tree (source.discard), the
        file named by the blob id the desk showed ({"sha": ...})."""
        body = self.read_json()
        path, sha = body.get("path"), body.get("sha")
        if not isinstance(path, str) or not isinstance(sha, str):
            raise HttpError(400, "path and sha are required")
        self.app.file_text(project, manifest, directory, path)   # 404 unless a source file
        source = self.app.source(project)
        if not source:
            raise HttpError(400, "the project's sources are not in a git repository the server knows (config)")
        try:
            hunk = None if body.get("all") is True else source_mod.parse_hunk(body.get("hunk"))
            with self.app.lock(project):
                out = source.discard(path, sha, hunk)
        except ValueError as error:
            raise HttpError(400, str(error))
        self.app.plan_sync_soon(project)
        return self.send_json(dict(out, path=path, all=hunk is None, by=user.name,
                                   repo=self.app.disk_status(project, manifest)))

    def set_status(self, project, user):   # status edit
        """Set a plan node's status through the plans tool (it writes the roll-up of the
        ancestors; kind "plan") or its writing-loop status in its goal data (goaldata.py;
        kind "goal"), then reread the plan into a new bundle (publish --plan-only).
        -> {"changed": [...], "bundle"}"""
        return self.send_json(self.status_action(project, self.read_json(), user))

    def status_action(self, project, body, user):
        """set_status's change, from a JSON body or a form. -> {"changed", "bundle", "by"}"""
        kind, node, status = body.get("kind"), body.get("node"), body.get("status")
        if kind not in ("plan", "goal") or not isinstance(node, str) or not isinstance(status, str) or not node:
            raise HttpError(400, "kind (plan or goal), node and status are required")
        entry = self.plan_entry(project)
        if not entry:
            raise HttpError(400, "the project is not in the server's config")
        try:
            if kind == "plan":
                changed = statusedit.set_plan_status(entry.get("plan_dir"), node, status)
                self.app.done_status_set(project, node, status)   # done: its text now is the reviewer's
            else:
                changed = goaldata.set_status(entry.get("plan_dir"), node, status)
        except (statusedit.StatusError, goaldata.GoalDataError) as error:
            raise HttpError(error.status, error.message)
        self.log_message("status edit: %s set %s %s to %s (changed: %s)", user.name, kind, node, status,
                         ", ".join("{} {}->{}".format(c["id"], c["was"], c["status"]) for c in changed) or "none")
        return {"changed": changed, "bundle": self.reread_plan(entry, "status edit"), "by": user.name}

    def reread_plan(self, entry, what):
        """A new bundle with the plan (and its goal data) read again (publish --plan-only), or
        None while a build runs (it rereads them itself). -> the bundle id or None"""
        if util.lock_is_free(bundle.build_lock_path(self.app.data_dir)):   # a running build rereads the plan itself
            try:
                return bundle.publish(entry, self.app.data_dir, plan_only=True)[1]["bundle_id"]
            except bundle.PublishError as error:
                self.log_message("%s: plan reread failed: %s", what, error)
        return None

    def plan_entry(self, project):
        try:
            return self.app.config.project(project) if self.app.config else None
        except config_mod.ConfigError:
            return None

    def plan_stamp(self, project):
        """A stamp of the plan files on disk (plantree.stamp: each .md and .goal.json), or
        None: with the source files' blob ids of /live, the page knows when to read the
        plan (App.plan) and check its places (plan_check) again."""
        entry = self.plan_entry(project)
        plan_dir = entry and entry.get("plan_dir")
        if not plan_dir or not os.path.isdir(plan_dir):
            return None
        return repo.blob_sha(plantree.stamp(plan_dir).encode())

    def plan_check(self, project, directory, manifest):
        """The plan tree placed in the source files as they are on disk now, and its
        paragraph changes (planmarks.check). -> {"out": {"unplanned", "conflicts",
        "removed", "files", "nodes" (every node's place, by id: label, heading,
        marker, inherited or none, in lines of the files on disk now; the page's
        editor marks and plan places, live), "shas" (the blob id of each file checked), "order" (the
        children, in text order, of each node with a child placed by a marker)},
        "tree", "entry",
        "texts" ({file: (text, sha)}), "markers"}"""
        entry = self.plan_entry(project)
        empty = {"unplanned": [], "conflicts": [], "removed": [], "files": [], "nodes": {}, "shas": {}}
        if not entry or not entry.get("plan_dir") or not os.path.isdir(entry["plan_dir"]):
            return {"out": empty, "tree": None, "entry": entry, "texts": {}, "markers": None}
        names = [f["path"] for f in manifest["source"]["files"]]
        texts = {}

        def read(name):
            if name not in texts:
                try:
                    text, sha, _ = self.app.file_text(project, manifest, directory, name)
                except HttpError:
                    text, sha = None, None
                texts[name] = (text, sha)
            return texts[name][0]

        markers = planmarks.Markers(names, read, manifest["main"])
        tree = plantree.resolve_sources(plantree.load(entry["plan_dir"]), read, files=names,
                                        main=manifest["main"], markers=markers)
        out = planmarks.check(tree, names, read, manifest["main"], markers)
        out["nodes"] = {i: n["source"] for i, n in tree["nodes"].items() if n.get("source")}
        out["shas"] = {name: texts[name][1] for name in out["files"]}
        # the children of each node with a child placed by a marker, in text order (plantree._text_order) on disk now
        out["order"] = {i: n["children"] for i, n in tree["nodes"].items()
                        if any((tree["nodes"][k].get("source") or {}).get("how") == "marker" for k in n["children"])}
        return {"out": out, "tree": tree, "entry": entry, "texts": texts, "markers": markers, "main": manifest["main"],
                "names": names, "read": read}

    def plan_node(self, project, directory, manifest, user):
        """One click on a paragraph change (planmarks.py):
          {"action": "add", "file", "line", "sha"}: the unplanned paragraph starting at
            that line of the file whose blob id on disk is `sha` gets a new plan node
            `<parent>-p<N>` (planmarks.new_node) and its marker line above it, saved
            to the working tree like a desk save (409 when the file changed on disk);
          {"action": "remove", "node"}: a node whose marker was removed loses its
            plan file and its goal data file, if it has one;
          {"action": "create", "file", "line", "node"}: the marker `% plan: <node>` at
            that line on disk, naming no plan node, gets its plan file
            (planmarks.create_node: that id, backlog, under its section's node); no
            source file is written, a bare marker stays bare.
        Nothing is guessed: a paragraph, parent or node that is not exactly so is a 409.
        Then the plan is read again into a new bundle. -> {"node", "file", "sha", "bundle"}"""
        return self.send_json(self.plan_node_action(project, directory, manifest, self.read_json() or {}, user))

    def plan_node_action(self, project, directory, manifest, body, user):
        """plan_node's change, from a JSON body or a form. -> {"node", "file", "sha", "bundle"}
        (and "parent" for a node created)"""
        action = body.get("action")
        if action not in ("add", "remove", "create"):
            raise HttpError(400, "action (add, remove or create) is required")
        with self.app.lock(project):
            got = self.plan_check(project, directory, manifest)
            entry, tree = got["entry"], got["tree"]
            if not entry:
                raise HttpError(400, "the project is not in the server's config")
            if tree is None:
                raise HttpError(400, "the project has no plan directory")
            plan_dir = entry["plan_dir"]
            if action == "remove":
                node_id = str(body.get("node") or "")
                node = tree["nodes"].get(node_id)
                if not node:
                    raise HttpError(404, "no plan node {}".format(node_id))
                if not (node.get("source") or {}).get("removed"):
                    raise HttpError(409, "{} is not a node whose marker was removed; nothing was deleted".format(node_id))
                if node["children"]:
                    raise HttpError(409, "{} has child nodes ({}); nothing was deleted".format(node_id, ", ".join(node["children"])))
                os.unlink(os.path.join(plan_dir, os.path.basename(node["file"])))
                with util.file_lock(goaldata.lock_path(plan_dir, node_id)):
                    if os.path.isfile(goaldata.path(plan_dir, node_id)):
                        os.unlink(goaldata.path(plan_dir, node_id))
                self.log_message("plan node: %s removed %s (its marker was removed)", user.name, node_id)
                out = {"node": node_id, "file": None, "sha": None}
            elif action == "create":
                try:
                    path, line, node_id = str(body["file"]), int(body["line"]), str(body["node"])
                except (KeyError, TypeError, ValueError):
                    raise HttpError(400, "file, line and node are required")
                try:
                    parent = planmarks.create_node(plan_dir, tree, got["names"], got["read"], path, line, node_id,
                                                   got["main"], got["markers"])
                except planmarks.PlanNodeError as error:
                    raise HttpError(409, str(error))
                self.log_message("plan node: %s created %s under %s for its marker at %s:%s", user.name, node_id, parent,
                                 path, line)
                out = {"node": node_id, "file": None, "sha": None, "parent": parent}
            else:
                out = self.add_plan_node(project, got, body, user)
        out["bundle"] = self.reread_plan(entry, "plan node")
        return out

    def add_plan_node(self, project, got, body, user):
        """`plan_node`'s add, under the project's lock."""
        try:
            path, line = str(body["file"]), int(body["line"])
        except (KeyError, TypeError, ValueError):
            raise HttpError(400, "file and line are required")
        source = self.app.source(project)
        if not source:
            raise HttpError(400, "the project's sources are not in a git repository the server knows (config), so the desk cannot save")
        text, sha = got["texts"].get(path, (None, None))
        if text is None:
            raise HttpError(404, "no such file")
        if str(body.get("sha") or "") != sha:
            raise HttpError(409, "{} changed on disk since it was checked; reload it and try again".format(path))
        para = next((u for u in got["out"]["unplanned"] if u["file"] == path and u["line"] == line), None)
        if para is None:
            raise HttpError(409, "no unplanned paragraph starts at {}:{}".format(path, line))
        if not para["parent"]:
            raise HttpError(409, "the paragraph at {}:{} has no plan node to go under: {}".format(path, line, para["reason"]))
        nodes, saved = got["tree"]["nodes"], {}

        def save(new_text, ops):   # a change on disk since the read: merged by paragraph
            saved.update(source.save(path, new_text, sha, text, partial=False, steps=[ops]))

        try:
            node_id = planmarks.add_node(got["entry"]["plan_dir"], got["tree"], set(got["markers"].by_id) | set(nodes),
                                         path, text, line, para["parent"], save, main=path == got["main"])
        except planmarks.PlanNodeError as error:
            raise HttpError(409, str(error))
        self.log_message("plan node: %s added %s at %s:%s", user.name, node_id, path, line)
        return {"node": node_id, "file": path, "sha": saved["sha"]}

    def verdict(self, project, directory, user):
        """Approve or revise a hitl item, or withdraw the verdict (store.verdict)."""
        return self.send_json(self.verdict_action(project, directory, self.read_json(), user))

    def verdict_action(self, project, directory, body, user):
        """verdict's change, from a JSON body or a form. -> the thread"""
        item_id = str(body.get("item") or "")
        items = util.read_json(os.path.join(directory, "hitl.json"), default={"items": []})
        item = next((i for i in items["items"] if i["id"] == item_id), None)
        if not item:
            raise HttpError(404, "no such hitl item")
        text = body.get("text") if isinstance(body.get("text"), str) else ""
        return self.app.store(project).verdict(user.name, item_id, body.get("verdict"), text, item["text"][:200])

    def comments(self, project, directory, manifest, rest, user):
        st = self.app.store(project)
        if self.command != "POST" and len(rest) == 2 and rest[1] == "activity":
            return self.send_json(st.activity(rest[0]))   # a working request's last steps: its Details
        if self.command != "POST":
            return self.send_json(self.comment_threads(project, directory, manifest, user, st))
        body = self.read_json()
        if not rest or rest == ["drafts"]:   # a new comment, or a new draft (store.add_draft)
            target = body.get("anchor")
            if isinstance(target, dict) and target.get("type") == "source":
                target = self.source_anchor(project, directory, manifest, target)
            elif isinstance(target, dict) and target.get("type") == "pdf":
                raise HttpError(400, "a comment made in the PDF is on its source words: select them (pdfwords)")
            add = st.add_draft if rest else st.add_thread
            return self.send_json(add(user.name, target, body.get("text"), claude_chat=body.get("ask_claude") is True))
        if len(rest) == 2 and rest[1] in ("draft", "submit", "discard"):   # a draft, by its author
            try:
                if rest[1] == "discard":
                    st.discard_draft(rest[0], user.name)
                    return self.send_json({"discarded": rest[0]})
                change = st.edit_draft if rest[1] == "draft" else st.submit_draft
                return self.send_json(change(rest[0], user.name, body.get("text")))
            except store.NotYours as error:
                raise HttpError(403, str(error))
            except store.NoDraft as error:   # posted or deleted already: a late save the page drops (main.js writeDraft)
                raise HttpError(409, str(error))
        if len(rest) == 2 and rest[1] == "reply":
            return self.send_json(st.reply(rest[0], user.name, body.get("text")))
        if len(rest) == 2 and rest[1] == "status":
            return self.send_json(st.set_status(rest[0], user.name, body.get("status")))
        if len(rest) == 2 and rest[1] == "delete":   # a message, by its author; {"all": true}: the thread
            try:
                if body.get("all") is True:
                    return self.send_json(st.delete_thread(rest[0], user.name))
                return self.send_json(st.delete_message(rest[0], user.name, str(body.get("message") or "")))
            except store.NotYours as error:
                raise HttpError(403, str(error))
            except store.Busy as error:
                raise HttpError(409, str(error))
        if len(rest) == 2 and rest[1] == "stop":   # Stop: the thread's request, queued or working
            try:
                thread = st.stop(rest[0], user.name)   # out of the queue first: the session ends as stopped
            except store.NothingPending as error:
                raise HttpError(409, str(error))
            agent_mod.stop(project, rest[0])   # its running session, if any: the process group killed
            return self.send_json(thread)
        raise HttpError(404, "not found")

    def comment_threads(self, project, directory, manifest, user, st=None):
        """The threads as the page shows them: not removed ones, one's own drafts; a source
        comment's place in the file on disk now (`at`), its build's mark in the PDF (`mark`),
        a pending request (`request`)."""
        st = st or self.app.store(project)
        threads = [t for t in st.threads() if t["status"] != "removed"]   # gone with their text
        threads += st.drafts(user.name)   # drafts: their author's only
        texts = {}
        for thread in threads:
            target = thread["anchor"]
            if target["type"] == "pdf":   # an older comment on a PDF spot: shown at its spot, no source place
                target.pop("src", None)
            if target["type"] == "source":
                name = target["file"]
                if name not in texts:
                    try:
                        texts[name] = self.app.file_text(project, manifest, directory, name)[0]
                    except HttpError:
                        texts[name] = None
                if texts[name] is not None:   # (a file not among the sources: no place, nothing removed)
                    thread["at"] = st.place(thread, texts[name])
        threads = [t for t in threads if t["status"] != "removed"]
        # a source comment's exact place in the PDF: the build's mark at its start, when
        # its anchor is still the range of the text that build compiled (commentmarks.py);
        # builds mark no drafts
        pins = commentmarks.load(os.path.join(directory, "commentmarks.json"))
        for thread in threads:
            mark = thread["status"] != "draft" and commentmarks.mark_for(pins, thread)
            if mark:
                thread["mark"] = mark
        requests = st.requests()
        for thread in threads:
            if thread["id"] in requests:
                thread["request"] = requests[thread["id"]]
        return threads

    def pdf_words(self, directory, manifest):
        """The source range of a selection in the PDF (commentmarks.Words.select): body
        {"from": {"page", "x", "y"}, "to": {...}} in PDF points from the page's bottom
        left. -> {"file", "base", "start", "end", "line", "ch", "end_line", "quote"}, or
        409 with the reason there is none."""
        body = self.read_json()
        try:
            a, b = body["from"], body["to"]
            points = [{"page": int(p["page"]), "x": float(p["x"]), "y": float(p["y"])} for p in (a, b)]
        except (KeyError, TypeError, ValueError):
            raise HttpError(400, "from and to need page, x and y")
        got = self.app.words(directory).select(points[0], points[1],
                                               lambda name: self.app.published_text(manifest, directory, name))
        if "error" in got:
            raise HttpError(409, got["error"])
        text = self.app.published_text(manifest, directory, got["file"])
        made = anchor.make_range(text, got["file"], got["start"], got["end"])
        return self.send_json(dict(got, line=made["line"], end_line=made["end_line"],
                                   ch=got["start"] - text.rfind("\n", 0, got["start"]) - 1, quote=made["quote"]))

    def source_anchor(self, project, directory, manifest, target):
        """Build the stored anchor from the saved file, not from what the client
        claims. The client's line, column and quote are of its editor's copy of
        the file: `sha` names that copy and `dirty` says it has unsaved edits.
        Unless the copy is the file on disk, 409: no guessing where it is.
        A range from the PDF's words (pdf_words: `base`, `start`, `end`) is of the
        text the current bundle was built from: it must be that text (else 409)."""
        if target.get("base") is not None and "start" in target:
            path = str(target.get("file") or "")
            text = self.app.published_text(manifest, directory, path)
            try:
                start, end = int(target["start"]), int(target["end"])
            except (TypeError, ValueError):
                raise HttpError(400, "start and end must be numbers")
            if text is None or anchor.text_id(text) != str(target["base"]) or not 0 <= start < end <= len(text):
                raise HttpError(409, "{}: the PDF was rebuilt since the words were selected; select them again".format(path))
            self.app.store(project).put_blob(text)
            return anchor.make_range(text, path, start, end)
        try:
            path = str(target["file"])
            line = int(target["line"])
            end_line = int(target.get("end_line") or line)
            ch = None if target.get("ch") is None else int(target["ch"])
        except (KeyError, TypeError, ValueError):
            raise HttpError(400, "a source anchor needs file and line")
        quote = str(target.get("quote") or "")
        text, sha, _ = self.app.file_text(project, manifest, directory, path)
        if target.get("dirty") or str(target.get("sha") or "") != sha:
            raise HttpError(409, "{} in the editor is not the saved file (unsaved edits, or it changed on disk): "
                                 "save it, or reload it, and select the text again".format(path))
        try:
            made = anchor.make(text, path, line, end_line, quote, ch)
        except anchor.AnchorError as error:
            raise HttpError(409, "{}: {}; reload it and select the text again".format(path, error))
        self.app.store(project).put_blob(text)
        return made

    def grounding_unsaved(self, manifest):
        """The editor's grounding icons for its unsaved text of a source file
        (grounding.unsaved, the same rules as for the file on disk): the body
        {"path", "text", "marks": [{"key", "key_index", "cite": [was, now], "claims":
        [[was, now]]}]} -> {"marks": [{"state", "key", "previous"}], "cites": [...]}."""
        body = self.read_json()
        path, text, marks = body.get("path"), body.get("text"), body.get("marks") or []
        if not isinstance(path, str) or not isinstance(text, str) or not isinstance(marks, list):
            raise HttpError(400, "path, text and marks are required")
        if path not in {f["path"] for f in manifest["source"]["files"]}:
            raise HttpError(404, "no such file")
        try:
            out = grounding_mod.unsaved(path, text, marks)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise HttpError(400, "each mark needs key, key_index, cite [was, now] and claims [[was, now]]")
        return self.send_json(out)

    def redo_grounding(self, project, directory, manifest, user):
        """Ask Claude about one citation: a Claude chat anchored on exactly its \\cite
        in the file on disk. The body names the citation either
          {"id": record id, "sha"}: a record's \\cite (its `editor` place), asking for
            a new grounding check; or
          {"file", "line", "nth", "key", "sha"}: the `nth` \\cite of the line holding
            `key` (an unchecked item's place), asking to ground it, or for a
            placeholder key (todo...), to suggest citations first;
        `sha` the blob id of the text the page found it in, which must be the file on
        disk now. No exact place, or a file changed since: 409, nothing guessed.
        While a request of an earlier chat on the same citation is pending, that
        thread instead. -> {"thread", "created"}"""
        body = self.read_json()
        if body.get("id") is not None or "file" not in body:
            return self.redo_record(project, directory, manifest, user, body)
        try:
            path, line, nth, key = str(body["file"]), int(body["line"]), int(body["nth"]), str(body["key"])
        except (KeyError, TypeError, ValueError):
            raise HttpError(400, "file, line, nth and key are required")
        text, sha, _ = self.app.file_text(project, manifest, directory, path)
        if str(body.get("sha") or "") != sha:
            raise HttpError(409, "{} on disk is not the text this citation was found in: reload it (or rebuild) "
                                 "and try again from the editor".format(path))
        found = [d for d in grounding_mod.detect(text) if d["line"] == line and d["cite"]["nth"] == nth and d["key"] == key]
        if len(found) != 1:
            raise HttpError(409, "no \\cite of {} at {}:{} (citation {} of the line)".format(key, path, line, nth))
        if grounding_mod.is_placeholder(key):
            request = ("Suggest citations for this sentence (citation-grounding skill, add step: find candidates "
                       "and ground them). List the candidates here and do not change the text until I choose one.")
        else:
            request = ("Ground \\cite{{{}}} here: check it against the sentence as it reads now, "
                       "with the citation-grounding skill.").format(key)
        made = self.cite_anchor(text, path, found[0])
        st = self.app.store(project)
        st.put_blob(text)
        thread, created = st.redo_grounding(user.name, made, request, grounding_mod.ident(path, line, nth, key))
        return self.send_json({"thread": thread, "created": created})

    def cite_anchor(self, text, path, cite):
        """The stored anchor of exactly one \\cite (start, end, line of live_cites/detect)."""
        start, end = cite["start"], cite["end"]
        line_start = text.rfind("\n", 0, start) + 1
        return anchor.make(text, path, cite["line"], cite["line"], text[start:end], start - line_start)

    def redo_record(self, project, directory, manifest, user, body):
        """grounding/redo for a record ({"id", "sha"}): see redo_grounding."""
        record_id = str(body.get("id") or "")
        if not record_id:
            raise HttpError(400, "the record id is required")
        records = self.app.grounding(project, directory, manifest)[1]["citations"]
        record = next((c for c in records if c.get("id") == record_id), None)
        if record is None:
            raise HttpError(404, "no grounding record " + record_id)
        place = record.get("editor") or {}
        if place.get("line") is None:
            raise HttpError(409, "citation {} has no exact place in {}: {}; nothing to anchor the request on".format(
                record["key"], record["file"], place.get("stale_reason") or "not placed"))
        text, sha, _ = self.app.file_text(project, manifest, directory, record["file"])
        if place.get("sha") != sha or str(body.get("sha") or "") != sha:
            raise HttpError(409, "{} changed on disk since the citation was placed: reload it and try again".format(record["file"]))
        cites = [c for c in grounding_mod.live_cites(text) if c["line"] == place["line"] and c["ch"] == place["ch"]]
        if len(cites) != 1:
            raise HttpError(409, "no \\cite ends at {}:{} column {}".format(record["file"], place["line"], place["ch"]))
        made = self.cite_anchor(text, record["file"], cites[0])
        st = self.app.store(project)
        st.put_blob(text)
        request = ("Redo the grounding check of \\cite{{{}}} here (record {}): ground it again against the "
                   "sentence as it reads now, with the citation-grounding skill.").format(record["key"], record_id)
        thread, created = st.redo_grounding(user.name, made, request, record_id)
        return self.send_json({"thread": thread, "created": created})

    def angles(self, project, rest, user):
        st = self.app.store(project)
        if self.command != "POST":
            return self.send_json(st.angles())
        if len(rest) != 2:
            raise HttpError(404, "not found")
        return self.send_json(self.angle_action(project, rest[0], rest[1], self.read_json(), user))

    def angle_action(self, project, unit, action, body, user):
        """An angle proposed, edited or chosen (a choice, or an edit of the chosen angle, of a
        plan node goes into its goal data too: goal_angle). -> the unit's record"""
        st = self.app.store(project)
        if action == "propose":
            return st.propose_angle(unit, user.name, body.get("statement"), body.get("outline") or "", draft=body.get("draft") or None)
        if action == "edit":
            record = st.edit_angle(unit, user.name, body.get("id"), body.get("statement"), body.get("outline") or "")
            if (record.get("choice") or {}).get("proposal") == body.get("id"):   # the chosen angle, as it now reads
                self.goal_angle(project, unit, record, user)
            return record
        if action == "choose":
            record = st.choose_angle(unit, user.name, body.get("id") or None)
            self.goal_angle(project, unit, record, user)
            return record
        raise HttpError(404, "not found")

    def goal_angle(self, project, unit, record, user):
        """The angle chosen for a plan node's unit `plan:<id>` goes into its goal data too
        (goaldata.set_angle; the file is made when missing), and the plan is reread.
        Nothing for a project without a plan directory or a unit that is no plan node."""
        entry = self.plan_entry(project)
        plan_dir = entry and entry.get("plan_dir")
        node_id = unit[len("plan:"):] if unit.startswith("plan:") else None
        if not node_id or not plan_dir or not os.path.isdir(plan_dir) or node_id not in plantree.load(plan_dir)["nodes"]:
            return
        choice = record.get("choice")
        proposal = next((p for p in record["proposals"] if choice and p["id"] == choice["proposal"]), None)
        try:
            goaldata.set_angle(plan_dir, node_id, proposal, user.name)
        except goaldata.GoalDataError as error:
            raise HttpError(error.status, "the choice is recorded, but not in the goal data: " + error.message)
        self.log_message("goal data: %s chose angle %s for %s", user.name, proposal and proposal["id"], node_id)
        self.reread_plan(entry, "angle choice")

    def goal(self, project, directory, manifest, rest, user):
        """The Goal tab of plan node rest[0]:
          POST goal/<id> {"goal"}: the goal in its goal
            data (goaldata.set_goal; the file is made when missing); the plan is reread.
            -> {"goal", "bundle"}
          POST goal/<id>/angles: ask Claude for angles (ANGLES_REQUEST);
          POST goal/<id>/write: ask Claude to run the write-paragraph loop for the node
            (WRITE_REQUEST, its args from the project's config): only for a node with a
            goal whose marker is above a paragraph or bare, a paragraph not written yet
            (its place on disk now, plan_check).
            Each a Claude chat on the node (store.ask_loop). -> {"thread", "created"}"""
        body = self.read_json() or {}   # read first: an unread body would spoil the connection's next request
        return self.send_json(self.goal_action(project, directory, manifest, rest, body, user))

    def goal_action(self, project, directory, manifest, rest, body, user):
        """goal's change, from a JSON body or a form. -> {"goal", "bundle"} or {"thread", "created"}"""
        node_id = rest[0]
        entry = self.plan_entry(project)
        plan_dir = entry and entry.get("plan_dir")
        if not plan_dir or not os.path.isdir(plan_dir):
            raise HttpError(400, "the project has no plan directory")
        if node_id not in plantree.load(plan_dir)["nodes"]:
            raise HttpError(404, "no plan node {}".format(node_id))
        if len(rest) == 1:
            try:
                goal = goaldata.set_goal(plan_dir, node_id, body.get("goal"))
            except goaldata.GoalDataError as error:
                raise HttpError(error.status, error.message)
            self.log_message("goal data: %s set the goal of %s", user.name, node_id)
            return {"goal": goal, "bundle": self.reread_plan(entry, "goal")}
        action = rest[1]
        if action not in ("angles", "write"):
            raise HttpError(404, "not found")
        try:
            data = goaldata.read(plan_dir, node_id)
        except goaldata.GoalDataError as error:
            raise HttpError(error.status, error.message)
        goal = ((data or {}).get("goal") or {}).get("goal")
        if not goal:
            raise HttpError(409, "plan node {} has no goal yet: write it in its Goal tab first".format(node_id))
        config_path = os.path.abspath(self.app.config.path)
        if action == "angles":
            text = ANGLES_REQUEST.format(node=node_id, goal_file=goaldata.path(plan_dir, node_id), desk=agent_mod.DESK,
                                         config=config_path, project=project)
        else:
            place = self.plan_check(project, directory, manifest)["out"]["nodes"].get(node_id) or {}
            if place.get("how") != "marker":
                raise HttpError(409, "plan node {} is not placed by its marker above a paragraph or bare ({}); nothing was asked".format(
                    node_id, place.get("reason") or "no marker names it"))
            text = self.write_request(project, entry, node_id, goal, config_path)
        thread, created = self.app.store(project).ask_loop(user.name, node_id, text, action)
        self.log_message("goal tab: %s asked Claude (%s) for %s%s", user.name, action, node_id, "" if created else " (already asked)")
        return {"thread": thread, "created": created}

    @staticmethod
    def write_request(project, entry, node_id, goal, config_path):
        """WRITE_REQUEST for the node: the script and its args from the project's config
        (writing.scripts, writing.genre, writing.bib, writing.terms, writing.verbatim_gate, writing.papers;
        writing_root, plan_dir, latex_root), each path with its links resolved, and a new nonce."""
        writing = entry.get("writing") or {}
        if not writing.get("scripts") or not writing.get("genre") or not entry.get("writing_root"):
            raise HttpError(400, "Write paragraph needs the project's writing_root and its writing entry "
                                 "(scripts, genre) in the desk's config")
        args = {"root": os.path.realpath(entry["writing_root"]), "plansDir": os.path.realpath(entry["plan_dir"]),
                "texRoot": os.path.realpath(entry["latex_root"]), "unit": node_id, "goal": goal,
                "desk": {"project": project, "config": config_path}, "genre": writing["genre"]}
        if writing.get("bib"):
            args["bib"] = writing["bib"]
        if writing.get("terms"):
            args["termsFile"] = os.path.realpath(os.path.expanduser(writing["terms"]))
        for key, arg in (("verbatim_gate", "verbatimGate"), ("papers", "papers")):   # the loop's verbatim check
            if writing.get(key):
                args[arg] = os.path.realpath(os.path.expanduser(writing[key]))
        args["nonce"] = util.new_id("n")
        return WRITE_REQUEST.format(node=node_id, script=os.path.join(writing["scripts"], "write-paragraph.js"),
                                    args=json.dumps(args, ensure_ascii=False))

class PaneData:
    """What the panes of one request need, each read once when first asked for (after the
    request's change, so the answer shows the state it left): the live plan, the plan check,
    the hitl file, the angles and the threads (not removed ones, one's own drafts, with
    their pending requests)."""

    def __init__(self, handler, project, directory, manifest, user):
        self.handler, self.project, self.directory, self.manifest, self.user = handler, project, directory, manifest, user
        self.got = {}

    def _get(self, key, make):
        if key not in self.got:
            self.got[key] = make()
        return self.got[key]

    @property
    def plan(self):
        return self._get("plan", lambda: self.handler.app.parts(self.project, self.directory, self.manifest)[0])

    @property
    def hitl(self):
        return self._get("hitl", lambda: self.handler.app.parts(self.project, self.directory, self.manifest)[2])

    @property
    def angles(self):
        return self._get("angles", lambda: self.handler.app.store(self.project).angles())

    @property
    def threads(self):
        def make():
            st = self.handler.app.store(self.project)
            threads = [t for t in st.threads() if t["status"] != "removed"] + st.drafts(self.user.name)
            requests = st.requests()
            for t in threads:
                if t["id"] in requests:
                    t["request"] = requests[t["id"]]
            return threads
        return self._get("threads", make)

    def view(self):
        return self._get("view", lambda: panes.Plan(self.plan, self.handler.plan_check_out(
            self.project, self.directory, self.manifest), self.angles, self.threads))

    def steps(self, threads):
        """The last steps of the working requests of `threads`, by thread id."""
        return {t["id"]: self.handler.steps(self.project, t) for t in threads if (t.get("request") or {}).get("state") == "working"}


class Answer:
    """A post's answer (Handler.ui): the fragments it changed, out of band, and its
    HX-Trigger events."""

    def __init__(self, handler, data, ctx, params, sel, pick):
        self.handler, self.data, self.ctx, self.params, self.sel, self.pick = handler, data, ctx, params, sel, pick
        self.events = {}

    def say(self, text):
        self.events["desk-say"] = {"text": text}

    def send(self, show=None, lists=("comments",), detail=None, extra=""):
        """`lists`: the lists to send again; show: a thread whose detail goes out; else the
        plan node or item shown (pick), when `detail` is None or names it; detail False: none."""
        h, data, ctx, params = self.handler, self.data, self.ctx, self.params
        parts = []
        if "comments" in lists:
            threads = h.comment_threads(data.project, data.directory, data.manifest, data.user)
            parts.append(render.comments_list(threads, ctx, params.get("q", ""), params.get("open") == "1", show or self.sel, oob=True)[0])
        if "plan" in lists:
            parts.append(h.ui_plan_list(data.project, data, ctx, dict(params, oob="1"), self.pick)[0])
        if "hitl" in lists:
            parts.append(h.ui_hitl_list(data, ctx, params, self.pick, oob_swap=True)[0])
        parts.append(extra)
        if show:
            thread = next((t for t in h.comment_threads(data.project, data.directory, data.manifest, data.user)
                           if t["id"] == show), None)
            parts.append(render.detail_oob(render.thread_detail(thread, ctx, thread and h.steps(data.project, thread))))
        elif "desk-select" in self.events and self.events["desk-select"]["id"] is None:
            parts.append(render.detail_oob(render.placeholder()))
        elif detail is not False and self.pick and detail in (None, self.pick):
            parts.append(render.detail_oob(h.ui_detail(data, ctx, self.pick)[0]))
        headers = {"HX-Trigger": json.dumps(self.events)} if self.events else None
        return h.send_html("".join(parts), extra=headers)


def poll_ms(query):
    """The page's poll interval in ms: its ?poll= (the browser tests), else 4000."""
    try:
        value = int((query.get("poll") or [""])[0])
    except ValueError:
        return 4000
    return value if 50 <= value <= 600000 else 4000


def make_server(data_dir, port, quiet=False, secure_cookies=False, config=None, bundle_assets=False):
    """An HTTP server bound to 127.0.0.1 (always), not yet serving. `config`
    (a config.Config) is needed only for the Compile button. bundle_assets: the page's
    assets bundled (assets.build), else served one by one."""
    app = App(data_dir, secure_cookies, config)
    if bundle_assets:
        app.assets = assets_mod.build()
    handler = type("BoundHandler", (Handler,), {"app": app, "quiet": quiet})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    return server


def serve(data_dir, port, quiet=False, secure_cookies=False, config=None):
    server = make_server(data_dir, port, quiet=quiet, secure_cookies=secure_cookies, config=config, bundle_assets=True)
    server.RequestHandlerClass.app.builds.warm_all()   # the warm LuaLaTeX servers of the first builds
    agent_mod.ON_RUN_END = server.RequestHandlerClass.app.done_run_end
    server.RequestHandlerClass.app.done_startup()   # done paragraphs changed while the desk was down: trial
    print("review desk on http://127.0.0.1:{}/  (data: {})".format(server.server_address[1], data_dir), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def start_in_thread(data_dir, port=0, config=None):
    """For tests: -> (server, base url)."""
    server = make_server(data_dir, port, quiet=True, config=config)
    # A short poll interval so that shutdown() returns at once instead of after up to 0.5 s.
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    return server, "http://127.0.0.1:{}".format(server.server_address[1])
