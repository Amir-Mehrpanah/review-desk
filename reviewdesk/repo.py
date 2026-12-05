"""The app's snapshot repository for a project: what the PDF was built from,
kept for diffs against a hitl item's `base` when the project is not a git
repository (or the revision is not in it).

It lives at <data>/review/<project>/repo (a bare repository) and holds one
ref, refs/desk/published, which is not a branch: the sources of the current
bundle. When the project is a git repository and its commit has been fetched
into this one, `published` is that very commit (or one commit on top of it
holding the uncommitted state that was built). Otherwise it is a chain of
snapshot commits.

Browser saves do not come here: they are written into the project's own
working tree (source.py). A repository from before that change may still have
the branches `review` and `published`; they are left exactly as they were
(state "legacy_review" counts the saves on `review` that `published` lacks).

Nothing here ever writes outside the repository directory.
"""
import hashlib
import os
import re
import subprocess

from . import util

BOT_NAME = "review-desk"
BOT_EMAIL = "review-desk@localhost"


class RepoError(Exception):
    pass


class Conflict(RepoError):
    pass


def blob_sha(data):
    """git's blob id for these bytes."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def check_rev(base):
    """A revision as a hitl item or the page names it (default HEAD), checked so
    that it cannot be read as an option or a range. -> the stripped revision"""
    base = (base or "HEAD").strip()
    if not re.fullmatch(r"[\w][\w./~^@{}-]{0,120}", base) or ".." in base:
        raise RepoError("not a revision: {}".format(base))
    return base


def _ident_env():
    return {"GIT_AUTHOR_NAME": BOT_NAME, "GIT_AUTHOR_EMAIL": BOT_EMAIL,
            "GIT_COMMITTER_NAME": BOT_NAME, "GIT_COMMITTER_EMAIL": BOT_EMAIL}


PUBLISHED = "refs/desk/published"
LEGACY_PUBLISHED = "refs/heads/published"     # repositories made before saves went to the working tree
LEGACY_REVIEW = "refs/heads/review"


class Repo:
    def __init__(self, data_dir, project):
        self.base = os.path.join(data_dir, "review", util.safe_name(project))
        self.dir = os.path.join(self.base, "repo")
        self.state_path = os.path.join(self.base, "repo-state.json")

    def _locked(self):
        return util.file_lock(os.path.join(self.base, ".repo.lock"))

    def exists(self):
        return os.path.isdir(os.path.join(self.dir, ".git")) or os.path.isfile(os.path.join(self.dir, "HEAD"))

    def git(self, *args, env=None, data=None, check=True):
        full_env = dict(os.environ)
        full_env.update({"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
        full_env.update(_ident_env())
        if env:
            full_env.update(env)
        proc = subprocess.run(["git", "-C", self.dir] + list(args), input=data,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=full_env)
        if check and proc.returncode != 0:
            raise RepoError("git {} failed: {}".format(" ".join(args[:2]),
                                                       proc.stderr.decode(errors="replace").strip()))
        return proc

    def out(self, *args, **kwargs):
        return self.git(*args, **kwargs).stdout.decode(errors="replace").strip()

    def has(self, rev):
        if not rev:
            return False
        return self.git("cat-file", "-e", rev + "^{commit}", check=False).returncode == 0

    def rev(self, ref):
        """-> the commit id of `ref`, or None."""
        return self.out("rev-parse", "-q", "--verify", ref + "^{commit}", check=False) or None

    def state(self):
        return util.read_json(self.state_path, default={})

    def init(self):
        if not self.exists():
            os.makedirs(self.dir, exist_ok=True)
            subprocess.run(["git", "init", "-q", "--bare", self.dir], check=True)
            self.git("config", "gc.auto", "0")

    def fetch_from(self, source_repo, ref="HEAD"):
        """Copy the project's history into this repository (reads the source only)."""
        self.init()
        self.git("fetch", "-q", "--no-tags", source_repo, ref)

    def sync_bundle(self, bundle_dir, manifest):
        """Make refs/desk/published hold the bundle's sources.

        -> the repo state dict (also written to repo-state.json).
        """
        with self._locked():
            self.init()
            source = manifest.get("source", {})
            prefix = (source.get("prefix") or "").strip("/")
            commit = source.get("commit")
            old_published = self.rev(PUBLISHED) or self.rev(LEGACY_PUBLISHED)
            shared = self.has(commit)
            base = commit if shared else old_published

            index = os.path.join(self.out("rev-parse", "--absolute-git-dir"), "review-desk-index")
            if os.path.exists(index):
                os.unlink(index)
            env = {"GIT_INDEX_FILE": index}
            modes = {}
            if shared:
                self.git("read-tree", base, env=env)
                for line in self.out("ls-files", "-s", env=env).splitlines():
                    meta, _, path = line.partition("\t")
                    modes[path] = meta.split()[0]
            else:
                self.git("read-tree", "--empty", env=env)
            names = [entry["path"] for entry in source.get("files", [])]
            shas = self.hash_files([os.path.join(bundle_dir, "source", name) for name in names])
            lines = []
            for name, sha in zip(names, shas):
                path = (prefix + "/" if prefix else "") + name
                lines.append("{} {}\t{}".format(modes.get(path, "100644"), sha, path))
            self.git("update-index", "--add", "--index-info", env=env,
                     data=("\n".join(lines) + "\n").encode())
            tree = self.out("write-tree", env=env)
            os.unlink(index)

            if base and self.out("rev-parse", base + "^{tree}") == tree:
                published = self.out("rev-parse", base)
            else:
                message = "Publish bundle {}".format(manifest["bundle_id"])
                if shared and source.get("dirty"):
                    message += "\n\nThe sources that were built differ from commit {} (uncommitted changes).".format(commit[:12])
                args = ["commit-tree", tree, "-m", message]
                if base:
                    args += ["-p", base]
                published = self.out(*args)
            self.git("update-ref", PUBLISHED, published)
            # `head`: the project's own commit, what a diff against HEAD compares with
            state = {"bundle": manifest["bundle_id"], "published": published, "prefix": prefix,
                     "shared_history": bool(shared), "head": commit if shared else None,
                     "legacy_review": self.legacy_review(), "time": util.now()}
            util.write_json(self.state_path, state)
            return state

    def hash_files(self, paths):
        """Write the files as blobs (no filters); -> their ids, in order. One git process
        for all of them (--stdin-paths takes a path per line: one with a newline in its
        name gets its own process; absolute, so none starts with the quote git unquotes)."""
        paths = [os.path.abspath(p) for p in paths]
        plain = [p for p in paths if "\n" not in p]
        shas = dict(zip(plain, self.out("hash-object", "-w", "--no-filters", "--stdin-paths",
                                        data=b"".join(os.fsencode(p) + b"\n" for p in plain)).split()
                        if plain else []))
        return [shas[p] if p in shas else self.out("hash-object", "-w", "--no-filters", "--", p) for p in paths]

    def legacy_review(self):
        """Saves on an old `review` branch that its `published` lacks (never touched here)."""
        review, published = self.rev(LEGACY_REVIEW), self.rev(LEGACY_PUBLISHED)
        if not review:
            return 0
        if not published:
            return int(self.out("rev-list", "--count", "--no-merges", review) or 0)
        return int(self.out("rev-list", "--count", "--no-merges", published + ".." + review) or 0)

    def resolve(self, base, head=None):
        """A revision named in a hitl item (default HEAD) -> its commit id here.
        HEAD (also HEAD~2, HEAD^) means the project's own commit `head`, else
        the published snapshot."""
        base = check_rev(base)
        if base == "HEAD" or base.startswith(("HEAD~", "HEAD^")):
            base = (head or self.state().get("head") or self.state().get("published") or PUBLISHED) + base[4:]
        sha = self.out("rev-parse", "-q", "--verify", base + "^{commit}", check=False)
        if not sha:
            raise RepoError("unknown revision: {}".format(base))
        return sha

    def show(self, rev, path):
        """The text of `path` (relative to the project's root) at commit `rev`,
        or None when the file is not there."""
        prefix = self.state().get("prefix", "")
        name = (prefix + "/" if prefix else "") + path
        proc = self.git("show", "{}:{}".format(rev, name), check=False)
        return proc.stdout.decode("utf-8", errors="replace") if proc.returncode == 0 else None
