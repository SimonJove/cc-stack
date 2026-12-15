"""Join Codex threads to cc-stack tasks using cmux's local hook records."""
import json
import os
import re
import subprocess
import sys
from threading import Timer

UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


def records():
    # Test and alternate cmux stores never fall through to a real user's sessions.
    path = os.environ.get("CC_CMUX_CODEX_SESSIONS")
    if not path and not os.environ.get("CC_CMUX_SESSIONS"):
        path = os.path.expanduser("~/.cmuxterm/codex-hook-sessions.json")
    if not path:
        return
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return
    sessions = data.get("sessions") if isinstance(data, dict) else None
    if not isinstance(sessions, dict):
        return
    for key, row in sessions.items():
        if not isinstance(row, dict):
            continue
        thread = str(row.get("sessionId") or key)
        surface = str(row.get("surfaceId") or "")
        cwd = row.get("cwd")
        if not UUID.fullmatch(thread) or not UUID.fullmatch(surface):
            continue
        if not isinstance(cwd, str) or not cwd.startswith("/") or "\0" in cwd:
            continue
        stamp = row.get("updatedAt")
        if not isinstance(stamp, (float, int)) or not 0 < stamp < 10**11:
            stamp = 0
        yield os.path.realpath(cwd), surface.upper(), thread.lower(), int(stamp), row


def match(rows, cwd, surface, thread):
    # A directory can have several unrelated threads. A recorded thread can
    # move to a new surface after native restore. Never guess from cwd alone.
    cwd = os.path.realpath(cwd)
    matches = [r for r in rows if r[0] == cwd and
               (r[2] == thread.lower() if thread else r[1] == surface.upper())]
    if len({r[2] for r in matches}) > 1:
        return None
    return max(matches, key=lambda r: r[3], default=None)


def dispatcher_parent(thread):
    """Resolve one delegated wt-dispatcher using local, metadata-only Codex RPC."""
    def request(method, params, number=None):
        msg = dict(method=method, params=params)
        if number is not None:
            msg["id"] = number
        print(json.dumps(msg), file=server.stdin, flush=True)
        if number is not None:
            for line in server.stdout:
                response = json.loads(line)
                if isinstance(response, dict) and response.get("id") == number:
                    return response["result"]
            raise ValueError("Codex did not return metadata")

    try:
        with subprocess.Popen(["codex", "app-server", "--stdio"], text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as server:
            timeout = Timer(5, server.kill)
            timeout.start()
            try:
                request("initialize", {"clientInfo": {"name": "cc-stack", "version": "1"}}, 1)
                request("initialized", {})
                info = request("thread/read", {"threadId": thread, "includeTurns": False}, 2)["thread"]
            finally:
                server.terminate()
                server.wait()
                timeout.cancel()
        parent = info["parentThreadId"]
        if (info["id"] == thread and info["agentRole"] == "wt-dispatcher"
                and os.path.realpath(info["cwd"]) == os.path.realpath(os.getcwd())
                and UUID.fullmatch(parent)):
            return parent.lower()
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        return None


def caller(rows, dispatch=False):
    """Recover the calling Codex tab when a shared server has no cmux environment."""
    thread = os.environ.get("CODEX_THREAD_ID", "").lower()
    if not UUID.fullmatch(thread):
        return
    matches = [r for r in rows if r[2] == thread]
    if not matches and dispatch and rows:
        thread = dispatcher_parent(thread)
        matches = [r for r in rows if r[2] == thread]
    if len(matches) != 1:
        return
    cwd, surface, _, _, row = matches[0]
    workspace = str(row.get("workspaceId") or "").upper()
    if cwd != os.path.realpath(os.getcwd()) or not UUID.fullmatch(workspace):
        return
    if row.get("hookEventName") == "SessionEnd" or any(
            r[1] == surface and r[2] != thread and r[4].get("hookEventName") != "SessionEnd"
            for r in rows):
        return
    # Never use the focused tab or a short ref as proof of identity.
    try:
        result = subprocess.run(["cmux", "identify", "--surface", surface, "--id-format", "both"],
                                env=dict(os.environ, CMUX_SURFACE_ID=surface, CMUX_WORKSPACE_ID=workspace),
                                capture_output=True, text=True, timeout=3, check=True)
        identity = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return
    tab = identity.get("caller") if isinstance(identity, dict) else None
    if (isinstance(tab, dict) and tab.get("surface_type") == "terminal"
            and str(tab.get("surface_id")).upper() == surface
            and str(tab.get("workspace_id")).upper() == workspace):
        print(surface, workspace, sep="\t")


def status(row):
    event, state = row.get("hookEventName"), row.get("runtimeStatus")
    if event == "PermissionRequest" or state in ("blocked", "waiting_for_approval"):
        return "blocked"
    if event in ("Stop", "SessionEnd") or row.get("turnSettled") is True:
        return "idle"
    if event in ("UserPromptSubmit", "PreToolUse", "PostToolUse") or state in ("running", "working"):
        return "working"
    if state == "idle":
        return "idle"
    return ""


def board(rows):
    for line in sys.stdin:
        fields = line.rstrip("\n").split("\t")
        if len(fields) >= 10:
            args = dict(s.split("=", 1) for s in fields[7].split(":") if "=" in s)
            if args.get("provider") == "codex":
                surface = args.get("suuid", "")
                record = match(rows, fields[3], surface, args.get("uuid", ""))
                if record and record[1] == surface.upper() and record[3]:
                    state = status(record[4])
                    if state:
                        fields[-2:] = [state, str(record[3])]
        print("\t".join(fields))


if __name__ == "__main__":
    sessions = list(records())
    if sys.argv[1] == "board":
        board(sessions)
    elif sys.argv[1] == "caller":
        caller(sessions, sys.argv[2:] == ["--dispatch"])
    elif sys.argv[1] == "find":
        record = match(sessions, *sys.argv[2:])
        if record:
            print(record[1], record[2], sep="\t")
