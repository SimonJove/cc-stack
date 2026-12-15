"""One launchd socket per opted-in primary checkout. No background sweep."""
import ctypes
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from evidence import Refused, regular, require
from verify import Gate, batch, repository


def encode(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":")) + "\n").encode()


def write(path, data, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        os.fchmod(f.fileno(), mode)
    os.replace(f.name, path)


def read(path):
    with regular(path) as f:
        blob = f.read(65537)
    require(len(blob) <= 65536, "oversized record")
    return json.loads(blob)


def digest(plan):
    return sha256(encode(plan)).hexdigest()


def token(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value), "expected full plan digest")
    return value


def pin(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{40}(?:[0-9a-f]{24})?", value),
            "invalid origin/main commit")
    return value


def prepare(gate, campaign, names, main):
    batch(campaign, names)
    pin(main)
    items = [gate.inspect(campaign, name, main, create=True) for name in names]
    return dict(campaign=campaign, items=items, main=main, created=int(time.time()),
                nonce=secrets.token_hex(16))


def validate(plan, main):
    require(set(plan) == {"campaign", "items", "main", "created", "nonce"} and
            plan["main"] == pin(main), "origin/main or plan changed")
    require(type(plan["created"]) is int and 0 <= time.time() - plan["created"] < 900,
            "expired plan")
    require(type(plan["items"]) is list, "invalid plan")
    batch(plan["campaign"], [item["name"] for item in plan["items"]])


def log_path(folder, key):
    return folder / (token(key) + ".result.json")


def failure(exc):
    if isinstance(exc, FileNotFoundError):
        name = Path(exc.filename or "").name
        if name in {"job.sock", "registration.json", "plan.json", "cc-state", "cc-merge.sh", "git", "cmux"}:
            return "missing " + name
        return "required file or directory missing during verification"
    return str(exc) if isinstance(exc, Refused) else type(exc).__name__


def execute(gate, folder, key, main, connected):
    output = log_path(folder, key)
    require(not os.path.lexists(output), "already submitted, check status")
    plan = read(folder / "plan.json")
    require(digest(plan) == key, "plan replaced or modified")
    validate(plan, main)
    result = dict(ok=False, confirmed=key, started=int(time.time()), removed=[], state="checking")
    with output.open("xb") as log:
        log.write(encode(result))
    try:
        for item in plan["items"]:
            result["current"] = item["name"]
            require(gate.inspect(plan["campaign"], item["name"], main) == item, "task changed")
        for item in plan["items"]:
            result.update(state="removing", current=item["name"])
            write(output, encode(result))
            require(gate.inspect(plan["campaign"], item["name"], main) == item, "task changed")
            validate(plan, main)
            require(connected(), "client disconnected")
            gate.remove(item)
            result["removed"].append({"branch": item["branch"], "retained": item["tip"]})
            write(output, encode(result))
        result.pop("current")
        result.update(ok=True, state="complete")
    except Exception as exc:
        result.update(state="stopped", error=failure(exc))
    write(output, encode(result))
    return result


def request(gate, folder, repo, message, connected):
    require(repository(gate.root) == repo, "registered repository changed")
    if message == {"doctor": True}:
        return dict(ok=True, **gate.doctor())
    require(set(message) == {"confirm", "main", "sent"} and type(message["sent"]) is int and
            0 <= time.time() - message["sent"] < 30, "expected a fresh confirmation")
    return execute(gate, folder, message["confirm"], message["main"], connected)


def receive(conn):
    with conn.makefile("rb") as reader:
        data = reader.readline(65537)
        require(len(data) <= 65536 and data.endswith(b"\n"), "invalid message")
        return json.loads(data)


def listener():
    """Adopt the private AF_UNIX listener opened by launchd."""
    lib = ctypes.CDLL(None)
    fds = ctypes.POINTER(ctypes.c_int)()
    count = ctypes.c_size_t()
    rc = lib.launch_activate_socket(b"Reclaim", ctypes.byref(fds), ctypes.byref(count))
    require(rc == 0 and count.value == 1, "launchd socket required")
    fd = fds[0]
    lib.free(fds)
    return socket.socket(fileno=fd)


def probe(conn):
    # The cmux-only socket accepts descendants of the terminal. Ask the
    # foreground client for a new inventory every time the gate checks a tab.
    nonce = secrets.token_hex(16)
    conn.sendall(encode({"probe": nonce}))
    response = receive(conn)
    require(set(response) == {"probe", "tree"} and response["probe"] == nonce,
            "missing or stale cmux response")
    return response["tree"]


def handle(conn):
    conn.settimeout(5)
    try:
        cfg = read(HERE / "registration.json")
        gate = Gate(Path(cfg["repo"]["root"]), HERE, lambda: probe(conn))
        result = request(gate, HERE, cfg["repo"], receive(conn),
                         lambda: not select.select([conn], [], [], 0)[0])
    except Exception as exc:
        result = dict(ok=False, error=failure(exc))
    conn.sendall(encode(result))


if __name__ == "__main__":
    os.umask(0o077)
    with listener() as sock:
        sock.settimeout(3)
        while True:
            try:
                conn, _ = sock.accept()
            except socket.timeout:
                break
            with conn:
                try:
                    handle(conn)
                except OSError:
                    pass
