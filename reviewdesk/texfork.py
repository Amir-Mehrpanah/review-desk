"""texfork: LuaLaTeX passes forked from a warm engine that has already run the preamble.

A pass of a LuaLaTeX document spends seconds loading the preamble (classes,
packages, fonts, Lua modules) before \\begin{document}. A LuaTeX format cannot
keep that work: \\dump stores neither Lua state, nor PDF objects, nor
luaotfload's fonts. texfork keeps one server per build directory instead: a
lualatex run of the main file, with texfork.lua as its --lua init script, that
stops when TeX asks for the main file's \\begin{document} line. Each pass is a
fork of it that goes on from that line with the main file's current text, the
same as a plain run from there on (same PDF text, .aux, SyncTeX, log).

Use it in place of lualatex, for example from latexmk:

    latexmk -lualatex -e '$lualatex=q{python3 /path/to/texfork.py %O %S} if $lualatex eq q{lualatex %O %S}' ...

(`latexmk_args()` gives those two arguments: a project latexmkrc that sets its own
$lualatex keeps it; `environ()` gives the environment.)

    texfork.py [lualatex options] MAIN.tex          one pass, forked when it can be
    texfork.py --warm [lualatex options] MAIN.tex   have that pass's server ready, no pass
    texfork.py --status [DIR]                       the server of DIR (default .), as JSON
    texfork.py --stop [DIR]                         stop the server of DIR

--warm starts the server a pass with those options would fork from (a running one
whose key matches is asked whether its preamble inputs are unchanged and kept when
they are), so the next pass forks at once; a pass that comes meanwhile waits for it.
Each pass leaves its options and environment in the control directory (pass.json,
`last_passes()`), so a caller can warm the server of a pass another program ran (as
latexmk does, with an environment of its own). Starting a server leaves the directory
as it was: the files its preamble wrote (the log, the recorder file and its other
outputs there) are put back as they were before it started.

The server lives in DIR/.texfork (sock, pid, key, pass.json, server.log, server.out); a pass
with -output-directory=OUT or -jobname=JOB has a server of its own, in
DIR/.texfork/jobs/<hash of OUT and JOB>, whose preamble checks read the recorder
file and log in OUT (OUT may be emptied and refilled between passes: files there
are keyed by content like every file under DIR). A server exits after
TEXFORK_IDLE seconds without a request (default 900), when that directory
disappears, or when the process TEXFORK_OWNER (a pid, optional) ends. A lock in a
server's control directory makes its passes run one at a time.

A pass connects to the server's Unix socket and hands it its own stdin, stdout and
stderr; the forked child prints the preamble's terminal output (server.out) and
then its own through them, so a pass's output is a plain run's, in order, sharing
the caller's file position (a log latexmk and biber write too), on a file, pipe or
socket alike. A client that dies at any moment leaves the server a closed
connection: it neither blocks nor gets a signal.

A pass is a plain lualatex run, with the reason printed as a line starting
"texfork: plain lualatex run:", whenever a fork could be wrong or is not
possible: TEXFORK_DISABLE is set; the options name an aux directory, format or
init script, or give -output-directory or -jobname without "="; TeX may read
stdin (no -interaction=nonstopmode or batchmode, and stdin not /dev/null); the
main file has no \\begin{document} line; the server does not start or dies; the
fork fails. A server whose preamble inputs changed says so and exits; the pass
starts a new server (once) and forks from it. The inputs: the main file's lines
before \\begin{document}; every file the preamble read (the recorder's list, and
every path Lua's io and lfs functions touched); every file lookup it made, misses
included (\\input, \\openin, \\IfFileExists, kpse.find_file, require), whose
result would now differ; kpathsea's ls-R databases. Files the preamble wrote are
put back to their content at the fork point in every pass. A preamble that reads
a file it also writes (other than its log and .fls) makes the server serve its
first pass only. The server key also covers the options, the engine, texfork.lua
and the whole environment but texfork's own TEXFORK_* variables, so a change of
any of them starts a new server; a pass's \\year, \\month, \\day and \\time follow
SOURCE_DATE_EPOCH as in a plain run. Known difference: without SOURCE_DATE_EPOCH,
the PDF's creation and modification dates (and LaTeX's \\c_sys_timestamp_str)
are the server's start time, which LuaTeX fixes when it starts.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import select
import shutil
import signal
import socket
import stat
import subprocess
import sys

LUA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "texfork.lua")
CTL = ".texfork"
ENGINE = "lualatex"
BEGIN = re.compile(r"^[^%\n]*\\begin\s*\{document\}", re.M)
# options a server cannot share with its passes: outputs elsewhere, another job or format
UNSUPPORTED = re.compile(r"^--?(aux-directory|ini|fmt|lua|progname)\b")
# options that give a pass a server of its own (in DIR/.texfork/jobs/), in the "=" form only
JOB_OPTION = re.compile(r"^--?(output-directory|jobname)(=(.*))?$")
# interaction modes in which TeX never reads its terminal (the server's stdin is /dev/null)
NO_TERMINAL = re.compile(r"^--?interaction=(batchmode|nonstopmode)$")
JOBS = "jobs"
PASS = "pass.json"       # in a control directory: the latest pass's options and environment (last_passes)
START_TIMEOUT = 600      # seconds for a new server to reach \begin{document}
FORK_FAILED = 75         # texfork.lua's exit code when a child could not set up its files
# latexmk's own value of $lualatex (latexmk.pl, std_tex_cmds): only that one is replaced
LATEXMK_DEFAULT = "lualatex %O %S"
# The server key covers the whole environment but texfork's own variables: they set
# the server's lifetime (TEXFORK_IDLE, TEXFORK_OWNER) or switch texfork off
# (TEXFORK_DISABLE) and are read by texfork only, never by TeX or the document;
# TEXFORK_CALLER is the caller's own, recorded with each pass (pass.json) and read by
# nothing else (bundle.py: which build environment the pass ran in).
OWN_ENV = re.compile(r"^TEXFORK_")


def client(python=None):
    """The command that runs one pass through texfork, in place of `lualatex`."""
    return [python or sys.executable, os.path.abspath(__file__)]


def latexmk_args(python=None):
    """The latexmk options that make it run every lualatex pass through texfork -- unless
    a latexmkrc (read before the command line) set its own $lualatex: that one stays."""
    return ["-e", "$lualatex=q{%s %%O %%S} if $lualatex eq q{%s}" % (" ".join(client(python)), LATEXMK_DEFAULT)]


def environ(owner=None, idle=None):
    """Environment entries for the build: the server ends with process `owner`, after `idle` s."""
    env = {}
    if owner:
        env["TEXFORK_OWNER"] = str(owner)
    if idle:
        env["TEXFORK_IDLE"] = str(idle)
    return env


def _ctl(directory, job=None):
    """The control directory of the server of `directory`; `job`: (output directory,
    job name) of a pass that names either, None for the default server."""
    base = os.path.join(os.path.abspath(directory), CTL)
    if not job:
        return base
    return os.path.join(base, JOBS, hashlib.sha1(("%s\0%s" % job).encode()).hexdigest()[:16])


def _ctls(directory):
    """The control directories of every server of `directory`: the default one and the jobs'."""
    base = _ctl(directory)
    try:
        jobs = sorted(os.path.join(base, JOBS, n) for n in os.listdir(os.path.join(base, JOBS)))
    except OSError:
        jobs = []
    return [base] + jobs


def _pid(ctl):
    """the live server's pid of control directory `ctl`, or None"""
    try:
        with open(os.path.join(ctl, "pid")) as handle:
            pid = int(handle.read())
        os.kill(pid, 0)
    except (OSError, ValueError):
        return None
    try:   # a pid reused by another program is not our server
        with open("/proc/%d/cmdline" % pid, "rb") as handle:
            if LUA.encode() not in handle.read():
                return None
    except OSError:
        pass
    return pid


def status(directory=".", job=None):
    """{"pid", "key", "log"} of the server of `directory` (`job`: _ctl), or None when none runs."""
    return _status(_ctl(directory, job))


def _status(ctl):
    pid = _pid(ctl)
    if not pid:
        return None
    def read(name):
        try:
            with open(os.path.join(ctl, name)) as handle:
                return handle.read()
        except OSError:
            return ""
    return {"pid": pid, "key": read("key").strip(), "log": read("server.log").splitlines()[-5:]}


def stop(directory="."):
    """Stop every server of `directory` (the default one and the jobs'); True when one was running."""
    return any([_stop(ctl) for ctl in _ctls(directory)])


def _stop(ctl):
    pid = _pid(ctl)
    if pid:
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    for name in ("pid", "key", "sock"):
        try:
            os.unlink(os.path.join(ctl, name))
        except OSError:
            pass
    return bool(pid)


def _say(text):
    sys.stdout.write("texfork: " + text + "\n")
    sys.stdout.flush()


def _plain(args, reason):
    _say("plain lualatex run: " + reason)
    return subprocess.call([ENGINE] + args)


def _key(args):
    h = hashlib.sha1()
    for part in [os.getcwd(), shutil.which(ENGINE) or ""] + args:
        h.update(part.encode() + b"\0")
    with open(LUA, "rb") as handle:
        h.update(handle.read())
    for name in sorted(os.environ):
        if not OWN_ENV.match(name):
            h.update(("%s=%s\0" % (name, os.environ[name])).encode())
    return h.hexdigest()[:16]


def _sock(ctl):
    """the server's socket path, relative to the current directory (a Unix socket path
    has at most 107 bytes; the server runs in this directory too)"""
    return os.path.relpath(os.path.join(ctl, "sock"))


def _connect(ctl):
    """A connection to the server of `ctl`, or None when none listens."""
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        conn.connect(_sock(ctl))
        return conn
    except OSError:
        conn.close()
        return None


def _outputs(fls):
    """The files under the current directory that the run with recorder file `fls` wrote
    (its OUTPUT lines), absolute; empty without that file."""
    try:
        with open(fls, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return set()
    here = os.getcwd()
    out = set()
    for line in text.splitlines():
        if line.startswith("OUTPUT "):
            path = os.path.normpath(os.path.join(here, line[len("OUTPUT "):]))
            if path.startswith(here + os.sep):
                out.add(path)
    return out


def _files():
    """Every file under the current directory but the servers' control directories."""
    out = set()
    for base, dirs, files in os.walk(os.getcwd()):
        dirs[:] = [d for d in dirs if d != CTL]
        out.update(os.path.join(base, f) for f in files)
    return out


def _saved(paths):
    """{path: (bytes, stat)} of the files among `paths` that exist."""
    out = {}
    for path in paths:
        try:
            with open(path, "rb") as handle:
                out[path] = (handle.read(), os.stat(path))
        except OSError:
            pass
    return out


def _put_back(ctl, fls, log, saved, existed):
    """After a server start: the files its preamble wrote under the current directory (its
    recorder file's OUTPUT lines, the log and that file, and the files open for writing or
    written at the fork point that the server lists in `ctl`/written, such as the SyncTeX
    file being written) back as they were before it started
    (`saved`: _saved of the last run's outputs, log and recorder file; `existed`: _files then;
    a file that was not there is removed), so the directory holds the last pass's outputs
    until the next pass (latexmk compares them, a build reads them). Every pass writes those
    files afresh from the server's own copy of them (texfork.lua)."""
    try:
        with open(os.path.join(ctl, "written"), encoding="utf-8", errors="surrogateescape") as handle:
            listed = {os.path.normpath(line) for line in handle.read().splitlines() if line}
    except OSError:
        listed = set()
    here = os.getcwd() + os.sep
    for path in sorted(_outputs(fls) | {fls, log} | {p for p in listed if p.startswith(here)}):
        if path in saved:
            data, st = saved[path]
            try:
                with open(path, "rb") as handle:
                    same = handle.read() == data
            except OSError:
                same = False
            if not same:
                with open(path, "wb") as handle:
                    handle.write(data)
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        elif path not in existed:
            try:
                os.unlink(path)
            except OSError:
                pass
        # else: a file the last run there did not write (another preamble's, or copied in, as
        # onlypart.seed does) stays as the server wrote it: the next pass writes it afresh


def _start(ctl, args, main, key, outdir, job):
    """Start a server and wait until it listens: (connection, None) or (None, why). The
    files its preamble wrote are put back as they were (_put_back); `job`: the job name."""
    os.makedirs(ctl, exist_ok=True)
    stem = os.path.splitext(os.path.basename(main))[0]
    fls, log = (os.path.abspath(os.path.join(outdir or ".", job + ext)) for ext in (".fls", ".log"))
    saved, existed = _saved(_outputs(fls) | {fls, log}), _files()
    rfd, wfd = os.pipe()   # the server closes wfd when it listens; its death closes it too
    env = dict(os.environ, TEXFORK_CTL=ctl, TEXFORK_MAIN=stem, TEXFORK_OUTDIR=outdir, TEXFORK_SOCK=_sock(ctl),
               TEXFORK_READY=str(wfd))
    try:
        with open(os.path.join(ctl, "server.out"), "wb") as out:
            proc = subprocess.Popen([ENGINE, "--fmt=" + ENGINE, "--lua=" + LUA] + args, env=env, stdout=out,
                                    stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True,
                                    pass_fds=(wfd,))
    finally:
        os.close(wfd)
    with open(os.path.join(ctl, "pid"), "w") as handle:
        handle.write(str(proc.pid))
    with open(os.path.join(ctl, "key"), "w") as handle:
        handle.write(key)
    try:
        ready, _, _ = select.select([rfd], [], [], START_TIMEOUT)
    finally:
        os.close(rfd)
    if not ready:
        return None, "the server did not reach \\begin{document} in %d s" % START_TIMEOUT
    conn = _connect(ctl)
    if conn:
        _put_back(ctl, fls, log, saved, existed)
        return conn, None
    code = proc.wait()
    return None, {3: "no \\begin{document} line in the main file", 4: "LuaTeX without ffi"}.get(
        code, "the server ended before \\begin{document} (exit %s, see %s)" % (code, os.path.join(ctl, "server.out")))


def _std_fds():
    """this process's stdin, stdout and stderr that are open"""
    fds = []
    for fd in (0, 1, 2):
        try:
            os.fstat(fd)
            fds.append(fd)
        except OSError:
            pass
    return fds


def _request(conn):
    """One pass from the server on connection `conn`, which gets this process's stdin,
    stdout and stderr, so the pass writes where a plain run would:
    ("exit", code) | ("stale", why) | ("failed", why)."""
    child = None

    def forward(sig, frame):
        if child:
            try:
                os.kill(child, sig)
            except OSError:
                pass
        sys.exit(128 + sig)
    old = {s: signal.signal(s, forward) for s in (signal.SIGTERM, signal.SIGINT)}
    try:
        fds = _std_fds()
        sys.stdout.flush()
        socket.send_fds(conn, [(" ".join(map(str, fds)) + "\n").encode()], fds)
        _request_sent()
        pending = b""
        while True:
            data = conn.recv(4096)
            if not data:
                return "failed", "the server ended during the pass"
            pending += data
            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                word, _, rest = line.decode().partition(" ")
                if word == "pid":
                    child = int(rest)
                    _child_started(child)
                elif word == "exit":
                    return "exit", int(rest)
                elif word == "stale":
                    return "stale", rest
    finally:
        for s, handler in old.items():
            signal.signal(s, handler)
        conn.close()


def _request_sent():
    """test hook: the request is on its way"""


def _child_started(pid):
    """test hook: the forked pass `pid` runs"""


def _terminal_free():
    """True when no TeX run can read this process's stdin: closed or /dev/null"""
    try:
        st = os.fstat(0)
    except OSError:
        return True
    null = os.stat(os.devnull)
    return stat.S_ISCHR(st.st_mode) and st.st_rdev == null.st_rdev


def _job(args):
    """(output directory, job name) of a pass with `args` that names either, else None (_ctl)."""
    named = {m.group(1): m.group(3) for m in map(JOB_OPTION.match, args) if m}
    if not named:
        return None
    outdir = named.get("output-directory") or ""
    return (os.path.normpath(outdir) if outdir else "", named.get("jobname") or "")


@contextlib.contextmanager
def locked(directory, args=None):
    """Hold the lock of the server of `directory` that a pass with `args` forks from (None:
    of every server of `directory`) for the block: no such server starts and no pass of it
    runs meanwhile. For a caller that changes the files of `directory` a server reads."""
    ctls = [_ctl(directory, _job(args))] if args is not None else _ctls(directory)
    with contextlib.ExitStack() as stack:
        for ctl in sorted(ctls):
            os.makedirs(ctl, exist_ok=True)
            handle = stack.enter_context(open(os.path.join(ctl, "lock"), "w"))
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _plan(args):
    """What a pass with `args` needs: ({"ctl", "server_args", "key", "main", "outdir", "job"}, None),
    or (None, why it is a plain run), or (None, None) when there is no lualatex."""
    if os.environ.get("TEXFORK_DISABLE"):
        return None, "TEXFORK_DISABLE is set"
    files = [a for a in args if not a.startswith("-")]
    if not files:
        return None, "no main file in the arguments"
    bad = [a for a in args if UNSUPPORTED.match(a) or (JOB_OPTION.match(a) and not JOB_OPTION.match(a).group(2))]
    if bad:
        return None, "option %s" % bad[0]
    if not any(NO_TERMINAL.match(a) for a in args) and not _terminal_free():
        # the server's preamble cannot read this terminal as a plain run would
        return None, "TeX may read stdin (no -interaction=nonstopmode or batchmode)"
    named = {m.group(1): m.group(3) for m in map(JOB_OPTION.match, args) if m}
    outdir = named.get("output-directory") or ""
    job = _job(args)
    main = files[-1]
    path = main if os.path.isfile(main) else main + ".tex"
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            if not BEGIN.search(handle.read()):
                return None, "no \\begin{document} line in " + path
    except OSError:
        return None, "cannot read " + path
    if not shutil.which(ENGINE):
        return None, None
    server_args = args if "-recorder" in args or "--recorder" in args else ["-recorder"] + args
    ctl = _ctl(".", job)
    if len(_sock(ctl).encode()) > 107:
        return None, "socket path too long: " + _sock(ctl)
    return {"ctl": ctl, "server_args": server_args, "key": _key(server_args), "main": main, "outdir": outdir,
            "job": named.get("jobname") or os.path.splitext(os.path.basename(main))[0]}, None


def _record(ctl, args):
    """Keep this pass's options and environment in `ctl` (PASS), for `last_passes`."""
    tmp = os.path.join(ctl, PASS + ".tmp")
    with open(tmp, "w") as handle:
        json.dump({"args": args, "env": dict(os.environ)}, handle)
    os.replace(tmp, os.path.join(ctl, PASS))


def last_passes(directory="."):
    """[{"args", "env"}] of the latest pass of each server of `directory` that had one."""
    out = []
    for ctl in _ctls(directory):
        try:
            with open(os.path.join(ctl, PASS)) as handle:
                out.append(json.load(handle))
        except (OSError, ValueError):
            pass
    return out


def run(args):
    """One lualatex pass with options and file `args`, in the current directory; its exit code."""
    plan, why = _plan(args)
    if not plan:
        # no lualatex: fails as a plain run would
        return _plain(args, why) if why else subprocess.call([ENGINE] + args)
    ctl, server_args, key, main, outdir = plan["ctl"], plan["server_args"], plan["key"], plan["main"], plan["outdir"]
    os.makedirs(ctl, exist_ok=True)
    _record(ctl, args)
    with open(os.path.join(ctl, "lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = _status(ctl)
        if current and current["key"] != key:
            _say("server options or environment changed; starting a new server")
            _stop(ctl)
            current = None
        for attempt in (1, 2):
            conn = _connect(ctl) if current else None
            if not conn:
                _stop(ctl)
                conn, why = _start(ctl, server_args, main, key, outdir, plan["job"])
                if not conn:
                    _stop(ctl)
                    return _plain(args, why)
            pid = _pid(ctl)
            kind, value = _request(conn)
            if kind == "exit" and value != FORK_FAILED and value < 128:
                _say("forked pass from the server (pid %s) exited %d" % (pid, value))
                return value
            _stop(ctl)
            current = None
            if kind == "stale" and attempt == 1:
                _say("server stale (%s); starting a new one" % value)
                continue
            reason = value if kind != "exit" else "the forked pass failed (exit %d)" % value
            return _plain(args, reason)


def _check(conn):
    """Ask the server on `conn` whether its preamble inputs are unchanged: True, or False
    (stale: it exits; or gone)."""
    try:
        conn.sendall(b"check\n")
        reply = b""
        while b"\n" not in reply:
            data = conn.recv(4096)
            if not data:
                return False
            reply += data
        return reply.startswith(b"ok\n")
    except OSError:
        return False
    finally:
        conn.close()


def warm(args):
    """Have the server a pass with `args` (in the current directory) forks from ready, no pass
    run: the running one when its key matches and its preamble inputs are unchanged, else a
    new one. Waits for the server's lock like a pass (a pass that comes meanwhile waits for
    this one and forks from its server). -> 0, or 1 when no server can run."""
    plan, why = _plan(args)
    if not plan:
        _say("no server: " + (why or "no " + ENGINE))
        return 1
    ctl, key = plan["ctl"], plan["key"]
    os.makedirs(ctl, exist_ok=True)
    with open(os.path.join(ctl, "lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = _status(ctl)
        conn = _connect(ctl) if current and current["key"] == key else None
        if conn and _check(conn):
            _say("server (pid %s) is ready" % current["pid"])
            return 0
        _stop(ctl)
        conn, why = _start(ctl, plan["server_args"], plan["main"], key, plan["outdir"], plan["job"])
        if not conn:
            _stop(ctl)
            _say("no server: " + why)
            return 1
        conn.close()
        _say("server started (pid %s)" % _pid(ctl))
        return 0


def main(argv):
    if argv[:1] in (["--status"], ["--stop"]):
        directory = argv[1] if len(argv) > 1 else "."
        if argv[0] == "--stop":
            print("stopped" if stop(directory) else "no server")
        else:
            print(json.dumps(status(directory)))
        return 0
    if argv[:1] == ["--warm"]:
        return warm(argv[1:])
    return run(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
