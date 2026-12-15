"""Independent checks for a named, completed cc-stack campaign line."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import UUID

from evidence import Refused, archive, canonical, check_files, require


def slug(value):
    require(isinstance(value, str) and re.fullmatch("[a-z0-9][a-z0-9_-]{0,79}", value),
            "invalid campaign or task name")
    return value


def batch(campaign, names):
    slug(campaign)
    require(type(names) is list and 1 <= len(names) <= 24 and
            len({slug(n) for n in names}) == len(names), "expected 1-24 distinct tasks")


def signature(path):
    info = path.lstat()
    return [info.st_dev, info.st_ino]


def surfaces(tree):
    found = []
    for window in tree["windows"]:
        spaces = window["workspaces"]
        require(len(spaces) == window["workspace_count"] > 0, "partial cmux workspace list")
        for space in spaces:
            require(space["panes"], "empty cmux workspace")
            for pane in space["panes"]:
                ids = [UUID(row["id"]) for row in pane["surfaces"]]
                require(len(ids) == pane["surface_count"] > 0 and
                        ids == list(map(UUID, pane["surface_ids"])), "partial cmux surface list")
                found.extend(ids)
    require(found and len(found) == len(set(found)), "empty or ambiguous cmux probe")
    return set(found)


def run(args, data=None, timeout=20):
    env = dict(PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
               HOME=str(Path.home()), LANG="en_US.UTF-8", GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
    result = subprocess.run(args, env=env, input=data or b"", capture_output=True, timeout=timeout,
                            cwd="/", close_fds=True)
    require(not result.returncode and not result.stderr, f"{Path(args[0]).name} check failed")
    return result.stdout.decode().rstrip("\n")


def repository(root):
    canonical(root)
    gitdir = canonical(root / ".git")
    require(git(root, "rev-parse", "--show-toplevel") == str(root) and
            git(root, "rev-parse", "--absolute-git-dir") == str(gitdir), "primary checkout required")
    origin = git(root, "remote", "get-url", "origin")
    return {"root": str(root), "identity": signature(gitdir),
            "origin": hashlib.sha256(origin.encode()).hexdigest()}


def git(path, *args, data=None):
    try:
        return run(["git", "--no-optional-locks", "--no-replace-objects", "-C", str(path),
                    "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
                    "-c", "core.untrackedCache=false", "-c", "gc.auto=0", *args], data)
    except Refused:
        raise Refused(f"git {args[0]} failed or reported a warning") from None


def registrations(root):
    data = git(root, "worktree", "list", "--porcelain", "-z")
    return [line.split("\0") for line in data.split("\0\0") if line]


def checkout(root, wt):
    canonical(wt)
    require(not os.path.lexists(root / ".claude/worktrees" / wt.name), "ambiguous legacy worktree")
    marker = wt / ".git"
    require(marker.is_file() and not marker.is_symlink(), "linked worktree required")
    records = [r for r in registrations(root) if Path(r[0][9:]).name == wt.name]
    require(len(records) == 1 and records[0][0] == f"worktree {wt}" and len(records[0]) == 3,
            "unregistered, ambiguous or locked worktree")
    admin = canonical(Path(git(wt, "rev-parse", "--absolute-git-dir")))
    require(admin.parent == root / ".git/worktrees" and
            git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir") == str(root / ".git") and
            git(wt, "rev-parse", "--show-toplevel") == str(wt), "foreign worktree")
    for flag in ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD",
                 "REVERT_HEAD", "BISECT_START", "sequencer", "index.lock", "locked"):
        require(not os.path.lexists(admin / flag), "Git operation in progress")
    branch = git(wt, "symbolic-ref", "--short", "HEAD")
    tip = git(wt, "rev-parse", "--verify", "HEAD")
    require(branch in ("issue/" + wt.name, "feat/" + wt.name) and
            records[0][1:] == ["HEAD " + tip, "branch refs/heads/" + branch], "unexpected branch or tip")
    return {"name": wt.name, "branch": branch, "tip": tip, "directory": signature(wt),
            "registration": signature(admin)}


def clean(root, wt):
    require(not os.path.lexists(wt / ".gitmodules"), "submodules require separate review")
    tracked = set()
    for entry in git(wt, "ls-files", "-v", "-z").split("\0"):
        if not entry:
            continue
        require(entry[:2] in ("H ", "S "), "unmerged or assume-unchanged entry")
        if entry.startswith("S "):
            require(not os.path.lexists(wt / entry[2:]), "file present outside sparse checkout")
        tracked.add(entry[2:])
    check_files(root, wt, tracked)
    require(not os.path.lexists(wt / ".commit-authorized"), "outstanding commit grant")
    attrs = git(wt, "check-attr", "-z", "--stdin", "filter",
                data=("\0".join(tracked) + "\0").encode()).split("\0")
    require(len(attrs) == 3 * len(tracked) + 1 and
            all(value in {"unspecified", "unset"} for value in attrs[2::3]), "custom Git filter")
    require(not git(wt, "status", "--porcelain=v1", "-z", "--untracked-files=all",
                    "--ignore-submodules=none"), "uncommitted changes")


class Gate:
    def __init__(self, root, helpers, read_tree):
        self.root = root
        self.helpers = helpers
        self.read_tree = read_tree

    def rows(self, *args):
        data = run([sys.executable, "-I", "-B", self.helpers / "cc-state", *args])
        return [row.split("\t") for row in data.split("\n") if row]

    def live(self):
        return surfaces(self.read_tree())

    def doctor(self):
        self.rows("dump", "archive")
        self.rows("dump", "tasks")
        self.rows("dump", "tabs")
        return {"surfaces": len(self.live()), "checkout": str(self.root)}

    def completed(self, wt, branch, campaign):
        current = self.rows("dump", "tasks")
        require(not any(row[3] == str(wt) or
                        (row[3].startswith(str(self.root) + "/") and row[6] == branch) for row in current),
                "task or dependent still on board")
        rows = self.rows("dump", "archive")
        matching = [r for r in rows if r[3] == str(wt)]
        require(matching, "missing merge record")
        row = matching[-1]
        require(len(row) == 10 and row[1] == branch and row[6] == row[9] and row[8] and
                row[6] in (campaign, "issue/" + campaign, "feat/" + campaign),
                "campaign or merge target mismatch")
        try:
            run(["/bin/bash", self.helpers / "cc-merge.sh", "is-done", self.root, branch])
        except Refused:
            raise Refused("task has no gwt-done mark") from None
        ids = [piece[6:] for piece in row[7].split(":") if piece.startswith("suuid=")]
        require(len(ids) == 1, "missing or ambiguous task tab")
        tabs = {UUID(ids[0])}
        tabs.update(UUID(r[0]) for r in self.rows("dump", "tabs") if r[2] == str(wt))
        require(not tabs.intersection(self.live()), "task tab is open")
        return hashlib.sha256("\t".join(row).encode()).hexdigest()

    def inspect(self, campaign, name, main, create=False):
        wt = self.root / ".worktrees" / slug(name)
        item = checkout(self.root, wt)
        require(main == git(self.root, "rev-parse", "--verify", "refs/remotes/origin/main"),
                "refresh origin/main before planning")
        git(self.root, "merge-base", "--is-ancestor", item["tip"], main)
        item["task"] = self.completed(wt, item["branch"], campaign)
        clean(self.root, wt)
        item.update(archive(self.root, slug(campaign), name, create))
        return item

    def remove(self, item):
        wt = self.root / ".worktrees" / item["name"]
        git(self.root, "worktree", "remove", str(wt))
        require(not os.path.lexists(wt) and
                all(r[0] != "worktree " + str(wt) for r in registrations(self.root)),
                "worktree removal incomplete")
        require(git(self.root, "rev-parse", "--verify", "refs/heads/" + item["branch"]) == item["tip"],
                "branch verification failed")
