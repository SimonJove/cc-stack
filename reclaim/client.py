"""Opt in one checkout. Only an explicit confirmation can request removal."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from service import digest, encode, failure, log_path, pin, prepare, read, receive, token, validate, write
from verify import Gate, Refused, repository, require, run


def location(root):
    key = sha256(os.fsencode(root)).hexdigest()[:16]
    label = "local.cc-stack.reclaim." + key
    library = Path.home() / "Library"
    return (library / "Application Support/cc-stack/reclaim" / key,
            library / "LaunchAgents" / (label + ".plist"))


def save(file, data):
    require(not file.is_symlink(), "refusing to overwrite symlink")
    if file.exists():
        if file.read_bytes() == data:
            return
        backup = file.with_name(file.name + ".bak." + str(time.time_ns()))
        shutil.copy2(file, backup)
    write(file, data)


def plist_for(folder, plist):
    require(len(os.fsencode(folder / "job.sock")) < 104, "socket path too long")
    return plistlib.dumps(dict(Label=plist.stem, ThrottleInterval=1,
        ProgramArguments=[sys.executable, "-I", "-B", str(folder / "service.py")],
        Sockets={"Reclaim": {"SockPathName": str(folder / "job.sock"), "SockPathMode": 0o600}}))


def install(root, folder, plist):
    require(sys.platform == "darwin" and os.getuid() != 0, "install as the logged-in macOS user")
    cmux = shutil.which("cmux")
    require(cmux and Path(cmux).is_absolute(), "cmux CLI missing")
    cfg = {"repo": repository(root), "cmux": str(Path(cmux).resolve(strict=True))}
    require(folder.resolve() == folder and plist.resolve() == plist, "redirected install location")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    private(folder)
    plist.parent.mkdir(parents=True, exist_ok=True)
    files = {folder / name: (HERE / name).read_bytes()
             for name in ("service.py", "verify.py", "evidence.py")}
    for name in ("cc-state", "cc-merge.sh"):
        files[folder / name] = (HERE.parent / name).read_bytes()
    files[folder / "registration.json"] = encode(cfg)
    files[plist] = plist_for(folder, plist)
    domain = f"gui/{os.getuid()}"
    job = subprocess.run(["/bin/launchctl", "print", domain + "/" + plist.stem], capture_output=True)
    if job.returncode == 0:
        refresh(files, folder, job.stdout)
        return
    for path, data in files.items():
        save(path, data)
    subprocess.run(["/usr/bin/plutil", "-lint", plist], check=True)
    subprocess.run(["/bin/launchctl", "bootstrap", domain, plist], check=True)


def refresh(files, folder, status):
    # The socket and registration stay pinned. An idle job loads its Python
    # modules from disk on the next connection, without a launchctl reboot.
    changed = []
    for path, data in files.items():
        require(path.is_file() and not path.is_symlink(), "unexpected installation layout")
        if path.read_bytes() != data:
            require(path.parent == folder and path.name in {"service.py", "verify.py", "evidence.py"},
                    "disable the installed job before changing its registration or helpers")
            changed.append(path)
    if changed:
        require(b"state = not running" in status, "worker is busy, retry install when idle")
        for path in changed:
            save(path, files[path])


def private(folder):
    require(folder.is_dir(), "cc-reclaim is not installed for this checkout")
    info = folder.lstat()
    require(folder.resolve() == folder and folder.is_dir() and info.st_uid == os.getuid() and
            not info.st_mode & 0o077, "private installation required")


def remote_main(root):
    # Authentication stays in the foreground. The LaunchAgent only uses the local tracking ref.
    result = subprocess.run(["git", "-C", root, "ls-remote", "--exit-code", "origin", "refs/heads/main"],
                            timeout=30, capture_output=True, stdin=subprocess.DEVNULL,
                            env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    require(result.returncode == 0, "could not verify remote origin/main")
    tip, ref = result.stdout.decode().strip().split("\t")
    require(ref == "refs/heads/main", "unexpected remote response")
    return pin(tip)


def tab_snapshot(cmux):
    try:
        data = json.loads(run([cmux, "tree", "--all", "--json", "--id-format", "both"], timeout=4))
    except Refused:
        raise Refused("cmux unavailable, run cc-reclaim inside a cmux terminal") from None
    # Keep the independent completeness checks. Never transmit titles, URLs or terminal data.
    def pane(p):
        return dict(surface_count=p["surface_count"], surface_ids=p["surface_ids"],
                    surfaces=[{"id": row["id"]} for row in p["surfaces"]])

    def window(w):
        return dict(workspace_count=w["workspace_count"], workspaces=[
            {"panes": [pane(p) for p in space["panes"]]} for space in w["workspaces"]])

    return {"windows": [window(w) for w in data["windows"]]}


def exchange(conn, message, snapshot):
    conn.sendall(encode(message))
    for _ in range(49):  # up to 24 lines, checked twice, plus the result
        answer = receive(conn)
        if "probe" not in answer:
            return answer
        require(set(answer) == {"probe"} and re.fullmatch("[a-f0-9]{32}", answer["probe"]),
                "invalid live tab request")
        conn.sendall(encode({"probe": answer["probe"], "tree": snapshot()}))
    raise Refused("too many cmux checks")


def call(folder, message, snapshot):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(300)
        for attempt in range(11):
            try:
                conn.connect(str(folder / "job.sock"))
                break
            except (FileNotFoundError, ConnectionRefusedError):
                if attempt == 10:
                    raise Refused("LaunchAgent socket unavailable, check the installation") from None
                time.sleep(0.1)
        return exchange(conn, message, snapshot)


def parse():
    parser = argparse.ArgumentParser(prog="cc-reclaim", description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("install", "doctor", "disable"):
        actions.add_parser(name)
    plan = actions.add_parser("plan")
    plan.add_argument("campaign")
    plan.add_argument("names", nargs="+")
    actions.add_parser("apply").add_argument("--confirm", required=True)
    actions.add_parser("status").add_argument("digest")
    return parser.parse_args()


def main():
    args = parse()
    root = Path.cwd()
    folder, plist = location(root)
    if args.action == "install":
        install(root, folder, plist)
    private(folder)
    if args.action == "disable":
        subprocess.run(["/bin/launchctl", "bootout", f"gui/{os.getuid()}", plist], check=True)
        plist.rename(folder / ("disabled." + str(time.time_ns()) + ".plist"))
        return {"ok": True, "disabled": plist.stem}
    if args.action == "status":
        return read(log_path(folder, args.digest))
    cfg = read(folder / "registration.json")
    require(cfg["repo"] == repository(root), "registered repository changed")

    def snapshot():
        return tab_snapshot(cfg["cmux"])

    if args.action in ("doctor", "install"):
        return call(folder, {"doctor": True}, snapshot)
    if args.action == "plan":
        health = call(folder, {"doctor": True}, snapshot)
        require(health["ok"], health.get("error", "LaunchAgent health check failed"))
        gate = Gate(root, folder, snapshot)
        plan = prepare(gate, args.campaign, args.names, remote_main(root))
        write(folder / "plan.json", encode(plan))
        return dict(ok=True, approval_required=digest(plan), **plan)
    key = token(args.confirm)
    plan = read(folder / "plan.json")
    require(digest(plan) == key, "plan changed")
    tip = remote_main(root)
    validate(plan, tip)
    return call(folder, {"confirm": key, "main": tip, "sent": int(time.time())}, snapshot)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        answer = main()
    except Exception as exc:
        answer = dict(ok=False, error=failure(exc))
    print(encode(answer).decode(), end="")
    sys.exit(0 if answer.get("ok") else 1)
