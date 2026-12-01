"""Shared set-up for the tests: a throwaway project in git, published without
a TeX run; a config file; an HTTP client with a cookie; a project snapshot."""
import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request

from reviewdesk import bundle, config

ENV = dict(os.environ, GIT_AUTHOR_NAME="Owner", GIT_AUTHOR_EMAIL="owner@example.org",
           GIT_COMMITTER_NAME="Owner", GIT_COMMITTER_EMAIL="owner@example.org")
INTRO = "\\section{Intro}\n\\label{sec:intro}\nFirst paragraph.\n\nSecond paragraph.\n"


def tex_bin():
    """The TeX bin directory for the tests that run TeX: $REVIEW_DESK_TEX when set, else
    the directory of the pdflatex on PATH, else None (those tests skip)."""
    chosen = os.environ.get("REVIEW_DESK_TEX")
    if chosen:
        return chosen if os.path.isfile(os.path.join(chosen, "pdflatex")) else None
    found = shutil.which("pdflatex")
    return os.path.dirname(found) if found else None


NO_TEX = "no TeX: set REVIEW_DESK_TEX to a TeX bin directory or put pdflatex on PATH"


def git(directory, *args):
    proc = subprocess.run(["git", "-C", directory] + list(args), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=ENV, check=True)
    return proc.stdout.decode().strip()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def make_project(tmp, in_git=True):
    """A project whose LaTeX root is the subdirectory `tex` of a git repository.

    -> (project config dict, data dir, repository dir)
    """
    top = os.path.join(tmp, "project")
    root = os.path.join(top, "tex")
    write(os.path.join(root, "main.tex"), "\\documentclass{article}\n\\begin{document}\n\\input{sec/intro}\n\\end{document}\n")
    write(os.path.join(root, "sec", "intro.tex"), INTRO)
    write(os.path.join(root, "figure.png"), "not really a png")
    write(os.path.join(top, "README"), "outside the LaTeX root\n")
    write(os.path.join(tmp, "doc.pdf"), "%PDF-1.4\n" + "0123456789" * 500 + "\n%%EOF\n")
    plans = os.path.join(tmp, "plans")
    write(os.path.join(plans, "00-root.md"), "---\nplan: 00-root\nstatus: live\ntitle: Root\n---\nbody\n")
    write(os.path.join(plans, "01-intro.md"), "---\nplan: 01-intro\nparent: 00-root\nstatus: trial\ntitle: Intro\n---\n\n"
                                               "**Source:** `sec/intro.tex`, label `sec:intro`.\n")
    write(os.path.join(tmp, "hitl.txt"), "1. Decide\n1. Decide p1, the first paragraph (sec/intro.tex:3): keep?\n")
    if in_git:
        git(tmp, "init", "-q", top)
        git(top, "add", "-A")
        git(top, "commit", "-q", "-m", "initial")
    project = {"id": "demo", "title": "Demo", "latex_root": root, "main": "main.tex",
               "pdf": os.path.join(tmp, "doc.pdf"), "plan_dir": plans, "hitl": os.path.join(tmp, "hitl.txt")}
    data = os.path.join(tmp, "data")
    os.makedirs(data)
    return project, data, top


def publish(project, data):
    """Publish the project (no TeX run: the PDF is the config's) and activate it. -> manifest"""
    return bundle.publish(project, data, do_build=False)[1]


def make_config(directory, projects, data_dir="data"):
    """Write review-desk.json in `directory`. -> config.Config"""
    path = os.path.join(directory, "review-desk.json")
    with open(path, "w") as handle:
        json.dump({"data_dir": data_dir, "projects": projects}, handle)
    return config.Config(path)


def snapshot(top):
    """Everything that would show a write into the project: refs, index state, file contents."""
    files = {}
    for base, dirs, names in os.walk(top):
        for name in names:
            path = os.path.join(base, name)
            with open(path, "rb") as handle:
                files[os.path.relpath(path, top)] = handle.read()
    return files


class Client:
    def __init__(self, base):
        self.base = base
        self.cookie = None

    def call(self, path, body=None, headers=None, method=None):
        request = urllib.request.Request(self.base + path, method=method)
        if body is not None:
            request.data = json.dumps(body).encode()
            request.add_header("Content-Type", "application/json")
        if self.cookie:
            request.add_header("Cookie", self.cookie)
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            response = urllib.request.urlopen(request)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            raw = response.read()
            set_cookie = response.headers.get("Set-Cookie")
            if set_cookie:
                self.cookie = set_cookie.split(";")[0]
            kind = response.headers.get("Content-Type", "")
            data = json.loads(raw.decode()) if kind.startswith("application/json") and \
                response.headers.get("Content-Encoding") != "gzip" else raw
            return response.status, data, response.headers

    def login(self, name):
        return self.call("/api/session", {"name": name})
