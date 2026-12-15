"""The project's own git repository (the source repository),
found from the config's `latex_root`; never from a request.

Three uses, all from the server:

- The editor's text is the working-tree file as it is on disk now, and a
  save (Ctrl+S) writes it back there: no commit, no branch. The save names
  the blob id the editor loaded, and its text; if the file changed on disk
  since (VS Code, Claude), the editor's edits of that text are merged into
  the file on disk by paragraph (merge.py): edits in different paragraphs always
  merge; a paragraph both changed keeps the disk's text, the rest is written, and
  the save names that paragraph so the editor keeps its own text there, unsaved. The write is atomic (a temporary file in
  the same directory, renamed over it, mode kept).
- HEAD for the diff gutter is this repository's HEAD as it is now, so a saved
  edit shows as an uncommitted change at once, and a line committed after the
  last build (in VS Code, by Claude, or with Commit below) stops showing as
  changed without a publish.
- Commit: one hunk, or all hunks, of a file shown in the desk becomes a commit
  on the repository's current branch (a hunk: one unit's piece, diff.py). Only
  the index and the history are written, never the working tree: the new lines
  are taken from the working-tree file, after checking that each hunk is still
  one of the file's hunks against HEAD (diff.current). `review-desk queue
  commit` commits the same way the hunks on a comment's units (diff.scoped).
- Discard: the same hunk, or all hunks, of a file thrown away: the working-tree
  file gets HEAD's lines back at that place (all hunks: the file at HEAD). Only
  the working tree is written, as a save is, and only when the file on disk is
  still the one the desk showed (its blob id).
"""
import os
import stat
import subprocess
import tempfile

from . import anchor, diff, repo, util
from . import journal as journal_mod
from . import merge as merge_mod

MAX_MESSAGE = 2000


class Source:
    def __init__(self, top, prefix):
        self.top = top
        self.prefix = prefix
        self.ids = {}             # full path -> ((mtime_ns, size), blob sha): sha() reads a file only when its stat changed
        self.journal = None       # journal.Journal: when set, every write here records its exact edit operations

    @classmethod
    def for_project(cls, latex_root, data_dir, project_id, bare=False):
        """-> Source for `latex_root` carrying the project's journal (every write here is recorded), or None (`bare`: a directory
        without a repository too). The one way to build a Source that writes."""
        found = cls.at(latex_root)
        if found is None and bare and latex_root and os.path.isdir(latex_root):
            found = cls(os.path.abspath(latex_root), "")      # no repository: files on disk, still journaled
        if found is not None:
            found.journal = journal_mod.Journal(data_dir, util.safe_name(project_id))
        return found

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

    def reader(self, path):
        """A function returning the file's text as it is on disk when called (None when absent),
        for Journal.reconcile, which calls it under its lock."""
        def read():
            data, _ = self.read(path)
            return None if data is None else data.decode("utf-8")
        return read

    def sha(self, path):
        """-> the blob sha of the working-tree file (None when absent), read again only when its mtime or size changed."""
        full = self.path_of(path)
        try:
            st = os.stat(full)
        except OSError:
            return None
        if not stat.S_ISREG(st.st_mode):
            return None
        key = (st.st_mtime_ns, st.st_size)
        hit = self.ids.get(full)
        if hit and hit[0] == key:
            return hit[1]
        data, sha = self.read(path)
        if sha is not None:
            self.ids[full] = (key, sha)
        return sha

    def merge(self, path, base, text, steps=None, utf16=False):
        """The edits that turned `base` into `text` (the editor's), merged by paragraph
        with the changes made on disk since (merge.py): edits in different paragraphs
        always merge; only a paragraph both changed differently is a conflict.
        -> {"text": the merged text, the editor's own in a conflicting paragraph,
            "written": the same with the disk's text there (what a save writes),
            "conflicts": [{"start", "end"}: lines of those paragraphs in "text"],
            "disk": the file's text now, "sha": its blob id,
            "steps" (only with `steps`, the editor's exact edits of `base`, and a journal chain
            from `base` to the disk's text): journal.transform of them over the disk's changes,
            lists of operations on the disk text (UTF-16 offsets when `utf16`) that give the
            editor's text merged with the disk's; "step_conflicts": [[start, end]] of the
            ranges of that text where an edit and a disk change overlapped};
            Conflict when it is gone."""
        current, current_sha = self.read(path)
        if current is None:
            raise repo.Conflict("{} is not in the working tree any more; nothing was written".format(path))
        disk = current.decode("utf-8")
        if base == disk:
            merged = {"text": text, "written": text, "conflicts": []}
        else:
            merged = merge_mod.merge(base, text, disk)
        out = dict(merged, disk=disk, sha=current_sha)
        if steps is not None and base != disk:
            out.update(self.transformed(path, base, disk, steps, utf16))
        return out

    def transformed(self, path, base, disk, steps, utf16):
        """{"steps", "step_conflicts"} (see merge) or {} when there is no journal chain from `base`
        to `disk` or the steps do not apply to `base`."""
        if not self.journal:
            return {}
        self.journal.reconcile(path, self.reader(path))
        chain = self.journal.chain(path, anchor.text_id(base), anchor.text_id(disk))
        if not chain:
            return {}
        try:
            _, mine = self.run_steps(base, steps, utf16)
            moved, conflicts = journal_mod.transform(base, mine, [e["ops"] for e in chain])
        except (ValueError, TypeError):
            return {}
        text = disk
        for ops in moved:
            text = journal_mod.apply_ops(text, ops)
        if not utf16:
            return {"steps": moved, "step_conflicts": [list(c) for c in conflicts]}

        def units(s, i):
            return i + sum(1 for c in s[:i] if ord(c) > 0xFFFF)
        out, text = [], disk
        for ops in moved:
            out.append([[units(text, o), units(text, o + d) - units(text, o), t] for o, d, t in ops])
            text = journal_mod.apply_ops(text, ops)
        return {"steps": out, "step_conflicts": [[units(text, a), units(text, b)] for a, b in conflicts]}

    @staticmethod
    def run_steps(before, steps, utf16=False):
        """(texts, steps): the texts `before` goes through by `steps` (lists of edit operations,
        journal.py, each on the text the one before made), `before` first, and the steps in
        characters (`utf16`: they came in UTF-16 code units, as a browser counts). ValueError
        when an operation is out of range, or cuts a surrogate pair."""
        texts, chars = [before], []
        for ops in steps:
            text = texts[-1]
            if utf16 and any(ord(c) > 0xFFFF for c in text):
                at, unit = {}, 0
                for i, c in enumerate(text + "\0"):
                    at[unit] = i
                    unit += 2 if ord(c) > 0xFFFF else 1
                try:
                    ops = [[at[o[0]], at[o[0] + o[1]] - at[o[0]], o[2]] for o in ops]
                except (KeyError, TypeError, IndexError):
                    raise ValueError("an operation is out of range or inside a character")
            chars.append(ops)
            texts.append(journal_mod.apply_ops(text, ops))
        return texts, chars

    def record(self, path, texts, steps, kind):
        """Append one journal entry per step (when there is a journal): `texts` from run_steps."""
        if self.journal:
            for i, ops in enumerate(steps):
                a, b = anchor.text_id(texts[i]), anchor.text_id(texts[i + 1])
                if a != b:
                    self.journal.append({"file": path, "before": a, "after": b, "ops": ops,
                                         "by": {"kind": kind}, "text": texts[i]})

    def save(self, path, text, base_sha, base=None, partial=True, steps=None, kind="desk", utf16=False, brk=False):
        """Write `text` into the working-tree file; nothing is committed or staged.

        `base_sha` is the blob id the editor loaded and `base` its text: if the file
        on disk is not that any more, the editor's edits of `base` are merged into
        it by paragraph (merge). A paragraph both changed keeps the disk's text and
        is named in "conflicts"; with `partial` False such a paragraph is a Conflict
        and nothing is written. No `base` of that blob id: Conflict, nothing written.

        With a journal, `steps` are required: the exact edit operations (journal.py) that turned
        the text the writer started from (`base`) into `text`, one list per change, each on
        the text the one before made. They must produce `text` (else Conflict, nothing written);
        they are recorded as they are, by `kind`, when the file on disk is that text, else the
        operations the merge applied to the disk's text are.
        `brk`: a journal break, for an editor whose edits of the disk's text are unknown: the text is
        written as it is (the file on disk must still be `base_sha`, else Conflict) and recorded as the
        character diff from the disk's text by kind "external" (Journal.reconcile).
        -> {"sha", "changed", "text": the text written, "conflicts": [{"start", "end"}],
            "editor": the merged text with the editor's own paragraphs where they conflict}"""
        full = self.path_of(path)
        current, current_sha = self.read(path)
        if current is None:
            raise repo.Conflict("{} is not in the working tree any more; nothing was written".format(path))
        merged = {"written": text, "text": text, "conflicts": []}
        texts, orig_steps = None, steps
        if self.journal:                         # an unseen write since `base` is journaled first
            if base is not None and repo.blob_sha(base.encode("utf-8")) == base_sha:
                self.journal.put_blob(base)
            self.journal.reconcile(path, self.reader(path), base=base_sha)
        if brk:
            if base_sha != current_sha:
                raise repo.Conflict("{} changed on disk since you opened it; nothing was written".format(path))
        elif self.journal:
            start = base if base_sha != current_sha else current.decode("utf-8")
            try:
                if steps is None or start is None:
                    raise ValueError("none were sent")
                texts, steps = self.run_steps(start, steps, utf16)
                if texts[-1] != text:
                    raise ValueError("they do not produce the text")
            except ValueError as error:
                raise repo.Conflict("the edit operations of {} do not match the text sent ({}); nothing "
                                    "was written".format(path, error))
        if base_sha != current_sha and not brk:
            if base is None or repo.blob_sha(base.encode("utf-8")) != base_sha:
                raise repo.Conflict("{} changed on disk since you opened it; nothing was written".format(path))
            merged = self.merge(path, base, text, steps=orig_steps, utf16=utf16)
            if merged["conflicts"] and not partial:
                raise repo.Conflict("{} changed on disk in the same paragraph ({}); nothing was written".format(
                    path, conflict_lines(merged["conflicts"])))
        text = merged["written"]
        out = {"text": text, "conflicts": merged["conflicts"], "editor": merged["text"]}
        if "steps" in merged:
            out["steps"], out["step_conflicts"] = merged["steps"], merged["step_conflicts"]
        data = text.encode("utf-8")
        if data == current:
            return dict(out, sha=current_sha, changed=False)
        self._write(full, data)
        if brk and self.journal:                 # edits unknown: journaled as the diff (kind external)
            self.journal.reconcile(path, self.reader(path), base=current_sha)
        elif merged.get("ops") is not None:        # merged onto a changed disk: what was applied to it
            disk = current.decode("utf-8")
            self.record(path, [disk, text], [merged["ops"]], kind)
        elif texts:
            self.record(path, texts, steps, kind)
        return dict(out, sha=repo.blob_sha(data), changed=True)

    @staticmethod
    def _write(full, data):
        """Write `data` over the file `full` atomically, its mode kept."""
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

        Conflict when the repository is not ready or a hunk is no longer one of
        the working-tree file's hunks against HEAD (diff.current)."""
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
            if not diff.current(hunks, head, work):
                raise diff.Mismatch("a change is not one of its changes against HEAD any more", None)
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

    def discard(self, path, base_sha, hunk=None):
        """Throw away one hunk (diff.hunks of HEAD against the working-tree file whose
        blob id is `base_sha`) of `path`, or with no hunk all of them, in the working
        tree: HEAD's lines come back at their place; all: the file becomes HEAD's.
        Nothing is staged or committed. -> {"sha"}

        Conflict when the file on disk is not `base_sha` any more, is not at HEAD,
        has no changes, or HEAD no longer has the hunk's old lines at that place."""
        data, sha = self.read(path)
        if data is None:
            raise repo.Conflict("{} is not in the working tree any more; nothing was discarded".format(path))
        if sha != base_sha:
            raise repo.Conflict("{} changed on disk since the desk showed its changes; reload it. "
                                "Nothing was discarded".format(path))
        head = self.show("HEAD", path)
        if head is None:
            raise repo.Conflict("{} is not at HEAD (a new file); delete it with git. Nothing was discarded".format(path))
        try:
            work = data.decode("utf-8")
        except UnicodeDecodeError:
            raise repo.Conflict("{} is not UTF-8 text; discard its changes with git".format(path))
        if not diff.hunks(head, work):
            raise repo.Conflict("no changes against HEAD in {}; nothing was discarded".format(path))
        if hunk is None:
            new = head
            try:
                got, ops = diff.apply_hunks_ops(work, head, [diff.reverse(h) for h in diff.hunks(head, work)])
            except diff.Mismatch:
                got = None
            if got != head:
                ops = [[0, len(work), head]]                # the hunks do not give HEAD: the whole text replaced
        else:
            try:
                if not diff.current([hunk], head, work):
                    raise diff.Mismatch("the change is not one of its changes against HEAD any more", hunk)
                new, ops = diff.apply_hunks_ops(work, head, [diff.reverse(hunk)])
            except diff.Mismatch as error:
                raise repo.Conflict("HEAD of {} changed since the desk showed this change ({}). Reload; "
                                    "nothing was discarded".format(path, error))
        out = new.encode("utf-8")
        self._write(self.path_of(path), out)
        self.record(path, [work, new], [ops], "desk")
        return {"sha": repo.blob_sha(out)}

def conflict_lines(conflicts):
    """[{"start", "end"}] -> "lines 9-12, line 20"."""
    return ", ".join("line {}".format(c["start"]) if c["end"] <= c["start"] else
                     "lines {}-{}".format(c["start"], c["end"]) for c in conflicts)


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
