import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from reviewdesk import texfork
from tests import helpers

TEX_BIN = helpers.tex_bin()
HAS_LUALATEX = bool(TEX_BIN) and os.path.isfile(os.path.join(TEX_BIN, "lualatex"))
CLIENT = os.path.abspath(texfork.__file__)
ROOT = os.path.dirname(os.path.dirname(CLIENT))

MAIN = """\\documentclass{article}
\\usepackage{hyperref}
\\input{macros}
\\directlua{local f = io.open("data.txt"); tex.sprint("\\\\gdef\\\\data{" .. f:read("l") .. "}"); f:close()}
\\makeindex
\\newcommand{\\who}{world}
\\begin{document}
\\section{One}\\label{one}
Hello \\who, \\mac, \\data. See \\ref{two}.\\index{hello}
\\input{body}
\\end{document}
"""
CLIENT_CODE = "import sys; from reviewdesk import texfork; sys.exit(texfork.main(sys.argv[1:]))"
ARGS = ["-synctex=1", "-interaction=nonstopmode", "main.tex"]
FILES = {"main.tex": MAIN, "macros.tex": "\\newcommand{\\mac}{macro one}\n", "data.txt": "data one\n",
         "body.tex": "\\section{Two}\\label{two}\nBody text, see \\ref{one}.\n"}


def alive(pid):
    try:
        with open("/proc/%d/stat" % pid) as handle:
            return handle.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


@unittest.skipUnless(HAS_LUALATEX, "no lualatex: set REVIEW_DESK_TEX to a TeX bin directory with lualatex")
class TexFork(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = dict(os.environ, PATH=TEX_BIN + os.pathsep + os.environ.get("PATH", ""))
        self.env.pop("TEXFORK_OWNER", None)
        self.dirs = []

    def project(self, name, files=FILES):
        d = os.path.join(self.tmp, name)
        os.makedirs(d)
        for f, text in files.items():
            self.write(d, f, text)
        self.dirs.append(d)
        self.addCleanup(texfork.stop, d)
        return d

    def write(self, d, name, text):
        with open(os.path.join(d, name), "w") as handle:
            handle.write(text)

    def fork(self, d, env=None, code="import sys; from reviewdesk import texfork; sys.exit(texfork.main(sys.argv[1:]))"):
        proc = subprocess.run([sys.executable, "-c", code, "-synctex=1", "-interaction=nonstopmode", "main.tex"],
                              cwd=d, env=dict(self.env, PYTHONPATH=ROOT, **(env or {})),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
        return proc.returncode, proc.stdout.decode(errors="replace")

    def plain(self, d, env=None, stdout=subprocess.DEVNULL):
        return subprocess.run(["lualatex"] + ARGS, cwd=d, env=dict(self.env, **(env or {})),
                              stdout=stdout, timeout=300).returncode

    def plain_out(self, d, env=None):
        return subprocess.run(["lualatex"] + ARGS, cwd=d, env=dict(self.env, **(env or {})), stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=300).stdout.decode(errors="replace")

    def client(self, d, stdout, env=None, code=CLIENT_CODE):
        """a pass through texfork with stdout `stdout` (a file object or descriptor); its exit code"""
        return subprocess.run([sys.executable, "-c", code] + ARGS, cwd=d, env=dict(self.env, PYTHONPATH=ROOT, **(env or {})),
                              stdout=stdout, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=300).returncode

    def text(self, d):
        return subprocess.run(["pdftotext", os.path.join(d, "main.pdf"), "-"], stdout=subprocess.PIPE,
                              check=True).stdout.decode()

    def aux(self, d):
        with open(os.path.join(d, "main.aux"), "rb") as handle:
            return handle.read()

    def wait_gone(self, d, seconds=15):
        deadline = time.time() + seconds
        while time.time() < deadline:
            if texfork.status(d) is None:
                return True
            time.sleep(0.2)
        return False

    @unittest.skipUnless(shutil.which("pdftotext"), "no pdftotext")
    def test_forked_pass_equals_plain_run(self):
        a, b = self.project("a"), self.project("b")
        for _ in range(2):
            self.assertEqual(self.plain(b), 0)
        code, out = self.fork(a)
        self.assertEqual(code, 0, out)
        code, out = self.fork(a)
        self.assertEqual(code, 0, out)
        self.assertIn("texfork: forked pass", out)
        self.assertNotIn("plain lualatex run", out)
        self.assertEqual(self.text(a), self.text(b))
        self.assertIn("Hello world, macro one, data one. See 2.", self.text(a))
        self.assertEqual(self.aux(a), self.aux(b))
        self.assertTrue(os.path.isfile(os.path.join(a, "main.synctex.gz")))
        # the body is read afresh by every pass
        self.write(a, "body.tex", "\\section{Two}\\label{two}\nChanged body.\n")
        code, out = self.fork(a)
        self.assertIn("texfork: forked pass", out)
        self.assertIn("Changed body.", self.text(a))

    @unittest.skipUnless(shutil.which("pdftotext"), "no pdftotext")
    def test_changed_preamble_starts_a_new_server(self):
        d = self.project("d")
        self.fork(d)
        first = texfork.status(d)["pid"]
        cases = [("main.tex", MAIN.replace("{world}", "{there}"), "Hello there", "main file: preamble line"),
                 ("macros.tex", "\\newcommand{\\mac}{macro two}\n", "macro two", "input changed"),
                 ("data.txt", "data two\n", "data two", "input changed: data.txt")]  # a Lua io.open read
        for name, text, expect, why in cases:
            self.write(d, name, text)
            code, out = self.fork(d)
            self.assertEqual(code, 0, out)
            self.assertIn("server stale (" + why, out)
            self.assertIn("texfork: forked pass", out)
            self.assertIn(expect, self.text(d))
        self.assertNotEqual(texfork.status(d)["pid"], first)

    def test_falls_back_to_a_plain_run(self):
        d = self.project("d")
        # a server that dies before \begin{document}
        self.write(d, "dead.lua", "os.exit(1)\n")
        broken = ("import sys; from reviewdesk import texfork; texfork.LUA = %r; sys.exit(texfork.main(sys.argv[1:]))"
                  % os.path.join(d, "dead.lua"))
        code, out = self.fork(d, code=broken)
        self.assertEqual(code, 0, out)
        self.assertIn("texfork: plain lualatex run: the server ended before", out)
        self.assertTrue(os.path.isfile(os.path.join(d, "main.pdf")))
        # no \begin{document} line in the main file
        e = self.project("e", dict(FILES, **{"main.tex": "\\input{whole}\n", "whole.tex": MAIN}))
        code, out = self.fork(e)
        self.assertEqual(code, 0, out)
        self.assertIn("plain lualatex run: no \\begin{document} line", out)
        self.assertIsNone(texfork.status(e))
        # switched off
        code, out = self.fork(d, env={"TEXFORK_DISABLE": "1"})
        self.assertIn("plain lualatex run: TEXFORK_DISABLE", out)

    def test_server_exits_on_its_own(self):
        d = self.project("idle")
        code, out = self.fork(d, env={"TEXFORK_IDLE": "1"})
        self.assertIn("texfork: forked pass", out)
        self.assertTrue(self.wait_gone(d), "the server outlived its idle timeout")
        # its control directory removed
        code, out = self.fork(d)
        self.assertIsNotNone(texfork.status(d))
        pid = texfork.status(d)["pid"]
        shutil.rmtree(os.path.join(d, ".texfork"))
        deadline = time.time() + 15
        while time.time() < deadline and alive(pid):
            time.sleep(0.2)
        self.assertFalse(alive(pid), "the server outlived its control directory")
        # its owner gone
        owner = subprocess.Popen(["sleep", "60"])
        code, out = self.fork(d, env={"TEXFORK_OWNER": str(owner.pid)})
        self.assertIn("texfork: forked pass", out)
        self.assertIsNotNone(texfork.status(d))
        owner.kill()
        owner.wait()
        self.assertTrue(self.wait_gone(d), "the server outlived its owner")

    @unittest.skipUnless(shutil.which("pdftotext"), "no pdftotext")
    def test_a_pass_with_its_own_output_directory_and_job_name(self):
        """-output-directory=OUT -jobname=JOB: a server of its own, its log and recorder file
        in OUT; OUT emptied and refilled between passes; the default server not touched."""
        d, plain = self.project("o"), self.project("p")
        self.write(d, "copy.tex", MAIN)   # another main file, named after the job
        for _ in range(2):
            self.plain(plain)
        args = ["-output-directory=out", "-jobname=main", "-synctex=1", "-interaction=nonstopmode", "copy.tex"]
        code = "import sys; from reviewdesk import texfork; sys.exit(texfork.main(sys.argv[1:]))"

        def run():
            os.makedirs(os.path.join(d, "out"), exist_ok=True)
            proc = subprocess.run([sys.executable, "-c", code] + args, cwd=d, env=dict(self.env, PYTHONPATH=ROOT),
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
            return proc.returncode, proc.stdout.decode(errors="replace")
        for _ in range(2):
            code_, out = run()
            self.assertEqual(code_, 0, out)
        self.assertIn("texfork: forked pass", out)
        self.assertNotIn("plain lualatex run", out)
        out_dir = os.path.join(d, "out")
        text = lambda path: subprocess.run(["pdftotext", path, "-"], stdout=subprocess.PIPE, check=True).stdout.decode()
        self.assertEqual(text(os.path.join(out_dir, "main.pdf")), self.text(plain))
        self.assertTrue(os.path.isfile(os.path.join(out_dir, "main.synctex.gz")))
        self.assertFalse(os.path.exists(os.path.join(d, "main.pdf")))
        self.assertIsNone(texfork.status(d))   # the default server: none
        job = texfork.status(d, ("out", "main"))
        self.assertIsNotNone(job)
        # the output directory emptied and refilled with the last pass's .aux: the same server
        with open(os.path.join(out_dir, "main.aux"), "rb") as handle:
            aux = handle.read()
        shutil.rmtree(out_dir)
        os.makedirs(out_dir)
        with open(os.path.join(out_dir, "main.aux"), "wb") as handle:
            handle.write(aux)
        code_, out = run()
        self.assertIn("texfork: forked pass", out)
        self.assertNotIn("stale", out)
        self.assertEqual(texfork.status(d, ("out", "main"))["pid"], job["pid"])
        self.assertEqual(text(os.path.join(out_dir, "main.pdf")), self.text(plain))
        # a preamble input changed: stale, a new server
        self.write(d, "macros.tex", "\\newcommand{\\mac}{macro two}\n")
        code_, out = run()
        self.assertIn("server stale (input changed", out)
        self.assertIn("macro two", text(os.path.join(out_dir, "main.pdf")))
        # the option without "=": a plain run
        args[0:2] = ["-output-directory", "out"]
        code_, out = run()
        self.assertIn("plain lualatex run: option -output-directory", out)
        self.assertTrue(texfork.stop(d))   # every server of the directory
        self.assertIsNone(texfork.status(d, ("out", "main")))

    def warm(self, d):
        proc = subprocess.run([sys.executable, "-c", CLIENT_CODE, "--warm"] + ARGS, cwd=d, stdin=subprocess.DEVNULL,
                              env=dict(self.env, PYTHONPATH=ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
        return proc.returncode, proc.stdout.decode(errors="replace")

    @unittest.skipUnless(shutil.which("pdftotext"), "no pdftotext")
    def test_warm_has_the_server_ready_and_leaves_the_directory_as_it_was(self):
        """--warm starts the server a pass forks from, no pass run: the files its preamble
        wrote are as they were (none, then the last pass's); a server that is ready is kept, a
        stale one replaced."""
        d = self.project("warm")
        code, out = self.warm(d)
        self.assertEqual(code, 0, out)
        pid = texfork.status(d)["pid"]
        self.assertIn("server started (pid %d)" % pid, out)
        self.assertEqual(sorted(n for n in os.listdir(d) if n.startswith("main.")), ["main.tex"])
        code, out = self.fork(d)
        self.assertIn("forked pass from the server (pid %d)" % pid, out)
        self.assertIn("Hello world, macro one", self.text(d))
        outputs = {}
        for name in ("main.log", "main.fls", "main.idx"):
            with open(os.path.join(d, name), "rb") as handle:
                outputs[name] = handle.read()
        stamps = {n: os.stat(os.path.join(d, n)).st_mtime_ns for n in outputs}
        code, out = self.warm(d)
        self.assertIn("server (pid %d) is ready" % pid, out)
        self.write(d, "macros.tex", "\\newcommand{\\mac}{macro two}\n")
        code, out = self.warm(d)
        self.assertEqual(code, 0, out)
        renewed = texfork.status(d)["pid"]
        self.assertNotEqual(renewed, pid)
        self.assertIn("server started (pid %d)" % renewed, out)
        for name, data in outputs.items():   # the last pass's outputs, not the new server's
            with open(os.path.join(d, name), "rb") as handle:
                self.assertEqual(handle.read(), data, name)
            self.assertEqual(os.stat(os.path.join(d, name)).st_mtime_ns, stamps[name], name)
        code, out = self.fork(d)
        self.assertIn("forked pass from the server (pid %d)" % renewed, out)
        self.assertIn("macro two", self.text(d))
        passes = texfork.last_passes(d)
        self.assertEqual([p["args"] for p in passes], [ARGS])

    def test_status_and_stop(self):
        d = self.project("s")
        self.assertIsNone(texfork.status(d))
        self.fork(d)
        self.assertIsNotNone(texfork.status(d))
        self.assertTrue(texfork.stop(d))
        self.assertTrue(self.wait_gone(d, 5))
        self.assertFalse(texfork.stop(d))
        args = texfork.latexmk_args("python3")
        self.assertEqual(args[0], "-e")
        self.assertIn(CLIENT, args[1])

    # -- each pass's output is the caller's own, in order and complete --------------------

    def test_pass_output_shares_the_callers_stdout(self):
        """The pass writes through the caller's stdout itself: a log the caller and latexmk
        write too (one file position, no O_APPEND) keeps every line, in order."""
        d = self.project("f")
        log = os.path.join(d, "build.log")
        with open(log, "wb") as handle:
            for i in range(2):   # the server's first pass, then a forked one from the warm server
                handle.write(b"BEFORE %d\n" % i)
                handle.flush()
                self.assertEqual(self.client(d, handle), 0)
                handle.write(b"AFTER %d\n" % i)
                handle.flush()
        with open(log, "rb") as handle:
            data = handle.read().decode(errors="replace")
        for i in range(2):
            part = data[data.index("BEFORE %d\n" % i):data.index("AFTER %d\n" % i)]
            self.assertIn("This is LuaHBTeX", part)
            self.assertIn("Transcript written on main.log.", part)
            self.assertIn("texfork: forked pass", part)
            self.assertLess(part.index("Transcript written"), part.index("texfork: forked pass"))
        self.assertTrue(data.endswith("AFTER 1\n"))

    def test_pass_output_reaches_a_socket_stdout(self):
        d = self.project("k")
        for _ in range(2):
            ours, theirs = socket.socketpair()
            got = []
            reader = threading.Thread(target=lambda: got.append(b"".join(iter(lambda: ours.recv(65536), b""))))
            reader.start()
            code = self.client(d, theirs.fileno())
            theirs.close()
            reader.join(60)
            ours.close()
            self.assertEqual(code, 0)
            text = got[0].decode(errors="replace")
            self.assertIn("texfork: forked pass", text)
            self.assertIn("Transcript written on main.log.", text)

    @unittest.skipUnless(shutil.which("pdftotext"), "no pdftotext")
    def test_every_pass_prints_the_preamble_output_as_a_plain_run(self):
        """What the preamble prints (warnings, errors) is in every pass's output: the
        output equals a plain run's apart from the texfork lines."""
        main = MAIN.replace("\\makeindex", "\\makeindex\n\\typeout{PREAMBLE NOTE}\\PackageWarning{mine}{PREAMBLE WARNING}")
        files = dict(FILES, **{"main.tex": main})
        d, p = self.project("pre", files), self.project("preplain", files)
        for _ in range(3):
            code, out = self.fork(d)
            self.assertEqual(code, 0, out)
            self.assertIn("PREAMBLE NOTE", out)
            self.assertIn("Package mine Warning: PREAMBLE WARNING", out)
        self.assertIn("texfork: forked pass", out)
        self.plain(p)
        self.plain(p)
        plain = self.plain_out(p)
        self.assertEqual("".join(l for l in out.splitlines(True) if not l.startswith("texfork: ")), plain)

    # -- the preamble's lookups, Lua reads and environment are checked ------------------

    @unittest.skipUnless(shutil.which("pdftotext"), "no pdftotext")
    def test_lookups_the_preamble_made_are_rechecked(self):
        """Files the preamble looked for and did not find, or found elsewhere, make the
        server stale once the lookup would differ."""
        main = MAIN.replace("\\makeindex", "\\makeindex\n\\InputIfFileExists{extra}{}{\\def\\extra{no extra}}\n"
                            "\\IfFileExists{flag.tex}{\\def\\flag{flag yes}}{\\def\\flag{flag no}}\n\\usepackage{verbatim}")
        main = main.replace("\\input{body}", "\\extra, \\flag, \\ifdefined\\shadow\\shadow\\fi.\n\\input{body}")
        d = self.project("look", dict(FILES, **{"main.tex": main}))
        code, out = self.fork(d)
        self.assertIn("no extra, flag no", self.text(d))
        cases = [("extra.tex", "\\def\\extra{extra here}\n", "extra here"),          # \InputIfFileExists miss
                 ("flag.tex", "\n", "flag yes"),                                     # \IfFileExists miss
                 ("verbatim.sty", "\\ProvidesPackage{verbatim}\\def\\shadow{shadowed}\n", "shadowed")]  # shadows the tree
        for name, text, expect in cases:
            self.write(d, name, text)
            code, out = self.fork(d)
            self.assertEqual(code, 0, out)
            self.assertIn("server stale (lookup changed: " + name.split(".")[0], out)
            self.assertIn("texfork: forked pass", out)
            self.assertIn(expect, self.text(d))

    @unittest.skipUnless(shutil.which("pdftotext"), "no pdftotext")
    def test_lua_io_lines_reads_are_checked(self):
        main = MAIN.replace("\\makeindex", "\\makeindex\n\\directlua{for l in io.lines(\"lines.txt\") do "
                                           "tex.sprint(\"\\\\gdef\\\\lns{\" .. l .. \"}\") end}")
        main = main.replace("\\input{body}", "\\lns.\n\\input{body}")
        d = self.project("lines", dict(FILES, **{"main.tex": main, "lines.txt": "lines one\n"}))
        self.fork(d)
        self.assertIn("lines one", self.text(d))
        self.write(d, "lines.txt", "lines two\n")
        code, out = self.fork(d)
        self.assertIn("server stale (input changed: lines.txt", out)
        self.assertIn("lines two", self.text(d))

    @unittest.skipUnless(shutil.which("pdftotext") and shutil.which("pdfinfo"), "no pdftotext or pdfinfo")
    def test_environment_and_source_date_epoch(self):
        """A pass sees the environment it was started with; SOURCE_DATE_EPOCH and
        FORCE_SOURCE_DATE set \\year, \\month, \\day, \\time and the PDF dates as in a plain run."""
        body = ("ENV=\\directlua{tex.sprint(os.getenv(\"RD_TEST_VALUE\") or \"unset\")}. "
                "DATE=\\the\\year/\\the\\month/\\the\\day/\\the\\time.\n\\input{body}")
        main = MAIN.replace("\\input{body}", body)
        files = dict(FILES, **{"main.tex": main})
        d, p = self.project("env", files), self.project("envplain", files)
        self.fork(d, env={"RD_TEST_VALUE": "first"})
        self.assertIn("ENV=first.", self.text(d))
        code, out = self.fork(d, env={"RD_TEST_VALUE": "second"})
        self.assertIn("texfork: forked pass", out)
        self.assertIn("ENV=second.", self.text(d))
        info = lambda path: [l for l in subprocess.run(["pdfinfo", path], stdout=subprocess.PIPE).stdout.decode()
                             .splitlines() if "Date" in l]
        date = lambda text: text[text.index("DATE="):].split(".")[0]
        for env in ({"SOURCE_DATE_EPOCH": "1000000000", "FORCE_SOURCE_DATE": "1"}, {"SOURCE_DATE_EPOCH": "1000000000"}):
            for _ in range(2):
                code, out = self.fork(d, env=env)
                self.assertIn("texfork: forked pass", out)
            self.plain(p, env=env)
            self.assertEqual(date(self.text(d)), date(self.text(p)))
            self.assertEqual(info(os.path.join(d, "main.pdf")), info(os.path.join(p, "main.pdf")))
            self.assertIn("DATE=2001/9/", self.text(d))

    # -- files the preamble wrote are there in every pass -------------------------------

    @unittest.skipUnless(shutil.which("pdftotext"), "no pdftotext")
    def test_files_the_preamble_wrote_are_restored(self):
        main = MAIN.replace("\\makeindex", "\\makeindex\n\\newwrite\\gen\\immediate\\openout\\gen=gen.tex\n"
                                           "\\immediate\\write\\gen{Generated text.}\\immediate\\closeout\\gen")
        main = main.replace("\\input{body}", "\\input{gen}\n\\input{body}")
        d = self.project("gen", dict(FILES, **{"main.tex": main}))
        self.fork(d)
        code, out = self.fork(d)
        self.assertIn("texfork: forked pass", out)
        os.unlink(os.path.join(d, "gen.tex"))   # an rsync --delete or a cleaned directory
        code, out = self.fork(d)
        self.assertEqual(code, 0, out)
        self.assertIn("texfork: forked pass", out)
        self.assertNotIn("stale", out)
        self.assertIn("Generated text.", self.text(d))

    # -- latexmk: only its default $lualatex is replaced -------------------------------

    @unittest.skipUnless(TEX_BIN and os.path.isfile(os.path.join(TEX_BIN, "latexmk")), "no latexmk")
    def test_latexmk_keeps_a_projects_own_lualatex(self):
        def value(d):
            out = subprocess.run(["latexmk", "-lualatex"] + texfork.latexmk_args("python3") +
                                 ["-e", 'print "LUALATEX=<$lualatex>\\n"; exit 0', "main.tex"], cwd=d, env=self.env,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60).stdout.decode()
            return out[out.index("LUALATEX=<") + 10:].split(">\n")[0]
        d = self.project("mk")
        self.assertEqual(value(d), "python3 %s %%O %%S" % CLIENT)
        self.write(d, "latexmkrc", "$lualatex = 'lualatex -shell-escape %O %S';\n")
        self.assertEqual(value(d), "lualatex -shell-escape %O %S")

    # -- a dead client never blocks or misleads the server ------------------------------

    def test_a_dead_client_never_blocks_the_server(self):
        d = self.project("dead")
        code, out = self.fork(d)
        pid = texfork.status(d)["pid"]
        # connected and gone without a request
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        conn.connect(os.path.join(d, ".texfork", "sock"))
        conn.close()
        # killed once its request is sent, and once its forked pass runs (the server's
        # replies then go to a closed connection)
        for hook in ("_request_sent", "_child_started"):
            kill = ("import os, signal, sys; from reviewdesk import texfork; "
                    "texfork.%s = lambda *a: os.kill(os.getpid(), signal.SIGKILL); sys.exit(texfork.main(sys.argv[1:]))" % hook)
            with open(os.devnull, "wb") as null:
                self.assertEqual(self.client(d, null, code=kill), -signal.SIGKILL)
            code, out = self.fork(d)   # subprocess.run's timeout: a blocked server fails the test
            self.assertEqual(code, 0, out)
            self.assertIn("texfork: forked pass", out)
            self.assertEqual(texfork.status(d)["pid"], pid)
