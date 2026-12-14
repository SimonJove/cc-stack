"""Join Codex threads to cc-stack tasks using cmux's local hook records."""
import json
import os
import re
import sys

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
    elif sys.argv[1] == "find":
        record = match(sessions, *sys.argv[2:])
        if record:
            print(record[1], record[2], sep="\t")
