"""The project's own git repository (the source repository),
found from the config's `latex_root`; never from a request.

Three uses, all from the server:

- The editor's text is the working-tree file as it is on disk now, and a
  save (Ctrl+S) writes it back there: no commit, no branch. The save names
  the blob id the editor loaded; if the file changed on disk since (VS Code,
  Claude), it is refused and nothing is written. The write is atomic (a
  temporary file in the same directory, renamed over it, mode kept).
- HEAD for the diff gutter is this repository's HEAD as it is now, so a saved
  edit shows as an uncommitted change at once, and a line committed after the
  last build (in VS Code, by Claude, or with Commit below) stops showing as
  changed without a publish.
- Commit: one hunk, or all hunks, of a file shown in the desk becomes a commit
  on the repository's current branch. Only the index and the history are
  written, never the working tree: the new lines are taken from the
  working-tree file, after checking that it still has them at that place.
"""
import os
import stat
import subprocess
import tempfile

from . import diff, repo

MAX_MESSAGE = 2000


class Source:
    def __init__(self, top, prefix):
        self.top = top
        self.prefix = prefix

    @classmethod
    def at(cls, latex_root):
        """-> Source for the git repository holding `latex_root`, or None."""
        def ask(*args):
            proc = subprocess.run(["git", "-C", latex_root] + list(args), stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL)
            return proc.stdout.decode(errors="replace").strip() if proc.returncode == 0 else None
        if not latex_root or not os.path.isdir(latex_root):
            return None
        top = ask("rev-parse", "--show-toplevel")
        if not top:
            return None
        return cls(top, (ask("rev-parse", "--show-prefix") or "").strip("/"))

    def git(self, *args, data=None, check=True):
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
        proc = subprocess.run(["git", "-C", self.top] + list(args), input=data,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        if check and proc.returncode != 0:
            raise repo.RepoError("git {} failed in the source repository: {}".format(
                " ".join(args[:2]), proc.stderr.decode(errors="replace").strip()))
        return proc

    def out(self, *args, **kwargs):
        return self.git(*args, **kwargs).stdout.decode(errors="replace").strip()

    def name(self, path):
        """A project-relative path -> its path in the repository (checked to stay inside)."""
        name = (self.prefix + "/" if self.prefix else "") + path
        full = os.path.realpath(os.path.join(self.top, name))
        root = os.path.realpath(self.top)
        if not full.startswith(root + os.sep) or os.sep + ".git" + os.sep in full + os.sep:
            raise repo.RepoError("path leaves the repository")
        return name

    def path_of(self, path):
        """A project-relative path -> its absolute path on disk (checked to stay inside)."""
        return os.path.realpath(os.path.join(self.top, self.name(path)))

    def read(self, path):
        """-> (bytes, blob sha) of the working-tree file, or (None, None)."""
        full = self.path_of(path)
        if not os.path.isfile(full):
            return None, None
        with open(full, "rb") as handle:
            data = handle.read()
        return data, repo.blob_sha(data)

    def save(self, path, text, base_sha):
        """Write `text` into the working-tree file; nothing is committed or staged.

        `base_sha` is the blob id the editor loaded: if the file on disk is not
        that any more, Conflict and nothing is written. -> {"sha", "changed"}"""
        data = text.encode("utf-8")
        full = self.path_of(path)
        current, current_sha = self.read(path)
        if current is None:
            raise repo.Conflict("{} is not in the working tree any more; nothing was written".format(path))
        if base_sha != current_sha:
            raise repo.Conflict("{} changed on disk since you opened it; nothing was written".format(path))
        if data == current:
            return {"sha": current_sha, "changed": False}
        mode = stat.S_IMODE(os.stat(full).st_mode)
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(full), prefix="." + os.path.basename(full) + ".",
                                   suffix=".review-desk-tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp, mode)
            os.replace(tmp, full)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return {"sha": repo.blob_sha(data), "changed": True}

    def resolve(self, base):
        """A revision (HEAD: this repository's HEAD now) -> commit id, or None when
        it is not here (it may be a commit of the review repository)."""
        base = repo.check_rev(base)
        return self.out("rev-parse", "-q", "--verify", base + "^{commit}", check=False) or None

    def show(self, rev, path):
        """The text of `path` (project-relative) at commit `rev`, or None."""
        proc = self.git("show", "{}:{}".format(rev, self.name(path)), check=False)
        return proc.stdout.decode("utf-8", errors="replace") if proc.returncode == 0 else None

    def _ready(self):
        """Refuse (Conflict) unless a commit would hold only what we stage."""
        if not self.out("symbolic-ref", "-q", "HEAD", check=False):
            raise repo.Conflict("the source repository is not on a branch (detached HEAD); nothing was committed")
        for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"):
            if os.path.exists(os.path.join(self.top, self.out("rev-parse", "--git-path", marker))):
                raise repo.Conflict("the source repository is in the middle of a merge, rebase or cherry-pick; "
                                    "nothing was committed")
        if self.git("diff", "--cached", "--quiet", check=False).returncode != 0:
            raise repo.Conflict("the source repository already has staged changes; commit or unstage them "
                                "first (git status in {}). Nothing was committed".format(self.top))

    def commit(self, path, hunks, message):
        """Commit these hunks of `path` (diff.hunks of HEAD against what the desk
        shows) on the current branch. -> the new commit id.

        Conflict when the repository is not ready or the working-tree file no
        longer has a hunk's new lines at that place."""
        message = (message or "").strip()
        if not message:
            raise ValueError("a commit message is required")
        if len(message) > MAX_MESSAGE:
            raise ValueError("the commit message is too long")
        if not hunks:
            raise repo.Conflict("no changes against HEAD in {}; nothing was committed".format(path))
        name = self.name(path)
        self._ready()
        try:
            with open(os.path.join(self.top, name), "rb") as handle:
                work = handle.read().decode("utf-8")
        except FileNotFoundError:
            raise repo.Conflict("{} is not in the source repository's working tree; nothing was committed".format(path))
        except UnicodeDecodeError:
            raise repo.Conflict("{} is not UTF-8 text; commit it with git".format(path))
        head = self.show("HEAD", path)
        try:
            new = diff.apply_hunks(head or "", work, hunks)
        except diff.Mismatch as error:
            raise repo.Conflict("{} in {} differs from the desk's copy: {}. Reload the file; "
                                "nothing was committed".format(path, self.top, error))
        if head is not None and new == head:
            raise repo.Conflict("nothing to commit: HEAD already has these lines")
        listed = self.out("ls-files", "-s", "--", name).split()
        mode = listed[0] if listed else "100644"
        blob = self.out("hash-object", "-w", "--stdin", "--path=" + name, data=new.encode("utf-8"))
        self.git("update-index", "--add", "--cacheinfo", "{},{},{}".format(mode, blob, name))
        done = self.git("commit", "-q", "-m", message, check=False)
        if done.returncode != 0:
            self.git("reset", "-q", "--", name, check=False)     # leave the index as it was
            raise repo.RepoError("git commit failed in the source repository: {}".format(
                (done.stderr or done.stdout).decode(errors="replace").strip()))
        return self.out("rev-parse", "HEAD")


def parse_hunk(value):
    """A hunk from a request -> the dict apply_hunks takes, or ValueError."""
    if not isinstance(value, dict):
        raise ValueError("hunk must be an object")
    try:
        hunk = {"start": int(value["start"]), "old_start": int(value["old_start"]),
                "old": list(value["old"]), "new": list(value["new"])}
    except (KeyError, TypeError, ValueError):
        raise ValueError("a hunk needs start, old_start, old and new")
    if hunk["start"] < 1 or hunk["old_start"] < 1 or not all(isinstance(x, str) for x in hunk["old"] + hunk["new"]):
        raise ValueError("bad hunk")
    if not hunk["old"] and not hunk["new"]:
        raise ValueError("an empty hunk")
    return hunk
