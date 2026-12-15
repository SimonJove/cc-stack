"""Evidence stays in the primary checkout. Never follow links or accept a manifest path."""
from fnmatch import fnmatchcase
from hashlib import sha256
import os
from pathlib import Path
import shutil
import stat


class Refused(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def canonical(path):
    require(path.resolve() == path and path.is_dir(), "missing or redirected directory")
    return path


def safe_name(name):
    key = name.casefold()
    require(name.isprintable() and "\\" not in name and
            key not in {"secrets", ".credentials.json", ".verify-fix.json"} and
            not key.startswith(".env") and not fnmatchcase(key, "application-*.yml"),
            "protected or unsafe file present")


def walk(folder):
    """Do not let an unreadable subtree disappear from an inventory."""
    for entry in sorted(folder.iterdir()):
        safe_name(entry.name)
        if entry.name.casefold() == ".git":
            require(folder.parent.name == ".worktrees" and entry.name == ".git",
                    "nested Git metadata")
        mode = entry.lstat().st_mode
        if stat.S_ISDIR(mode):
            require(entry.name.casefold() != ".git" and not entry.is_mount(), "nested repository or mount")
            yield from walk(entry)
        else:
            require(stat.S_ISREG(mode) or stat.S_ISLNK(mode), "special file present")
            yield entry


def regular(file):
    info = file.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "evidence must be regular files")
    return os.fdopen(os.open(file, os.O_RDONLY | os.O_NOFOLLOW), "rb")


def inventory(folder, slug):
    canonical(folder)
    rows = {}
    for file in walk(folder):
        digest = sha256()
        with regular(file) as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        rows[file.relative_to(folder)] = digest.hexdigest()
    report = Path("reports") / (slug + "-report.md")
    require(report in rows and rows[report] != sha256(b"").hexdigest(), "missing or empty task report")
    return rows


def archive(root, campaign, slug, create=False):
    source = canonical(root / ".worktrees" / slug / "scratchpad")
    reports = root / "scratchpad" / "campaigns" / campaign / "reports"
    require(reports.resolve() == reports, "redirected archive")
    target, manifest = reports / slug, reports / (slug + ".sha256")
    rows = inventory(source, slug)
    lines = "".join(f"{rows[p]}  {slug}/{p}\n" for p in sorted(rows)).encode()
    if create and not os.path.lexists(target) and not os.path.lexists(manifest):
        target.mkdir(parents=True, mode=0o700)
        for name in rows:
            dest = target / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with regular(source / name) as src, dest.open("xb") as out:
                shutil.copyfileobj(src, out)
        require(inventory(target, slug) == rows == inventory(source, slug), "copy verification failed")
        with manifest.open("xb") as out:
            out.write(lines)
    require(inventory(target, slug) == rows, "evidence differs from archive")
    with regular(manifest) as saved:
        require(saved.read(len(lines) + 1) == lines, "manifest mismatch")
    return {"files": len(rows), "sha256": sha256(lines).hexdigest()}


def adapter(root, wt, file):
    """Only generated links to the matching harness entry can be discarded."""
    rel = file.relative_to(wt)
    if not file.is_symlink():
        return False
    if str(rel) != "AGENTS.md" and rel.parts[0] not in {".agents", ".claude", ".codex"}:
        return False
    if file.resolve(strict=True) == (root / rel).resolve(strict=True):
        return True
    if rel.parts[:2] == (".agents", "skills") and len(rel.parts) == 3:
        counterpart = Path(".claude", "skills", file.name)
        return file.resolve() in {(wt / counterpart).resolve(), (root / counterpart).resolve()}
    return False


def check_files(root, wt, tracked):
    for file in walk(wt):
        name = file.relative_to(wt)
        if name == Path(".git") or str(name) in tracked or name.parts[0] == "scratchpad":
            continue
        require(adapter(root, wt, file), f"unarchived local file in {name.parent}")
