"""Disposable local repositories, private cc-state and a fake cmux. No launchd changes."""
import json
import os
from pathlib import Path
import plistlib
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

STACK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STACK / "reclaim"))
import client
import service
from verify import Gate, Refused, batch, repository, surfaces


def tree(uid):
    pane = dict(surface_count=1, surface_ids=[uid], surfaces=[dict(id=uid)])
    return dict(windows=[dict(workspace_count=1, workspaces=[dict(panes=[pane])])])


class Reclaim(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "repo"
        self.root.mkdir()
        self.folder, _ = self.paths()
        self.folder.mkdir(mode=0o700, parents=True)
        self.cmux = self.base / "cmux"
        self.cmux.write_text('#!/bin/sh\ncat "$HOME/tree"\n')
        self.cmux.chmod(0o700)
        self.uid = str(uuid4())
        self.live(str(uuid4()))
        self.gate = Gate(self.root, STACK, lambda: client.tab_snapshot(self.cmux))
        self.git("init", "-q", "-b", "campaign")
        self.git("remote", "add", "origin", str(self.root))
        (self.root / ".gitignore").write_text("/.worktrees/\n/scratchpad/\n/AGENTS.md\n/local/\n")
        (self.root / "tracked").write_text("original")
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture")
        self.tip = self.git("rev-parse", "HEAD")
        self.git("branch", "main")
        self.git("update-ref", "refs/remotes/origin/main", self.tip)
        self.repo = repository(self.root)
        self.wt = self.line("alpha")
        self.report = self.wt / "scratchpad/reports/alpha-report.md"
        self.reports = self.root / "scratchpad/campaigns/wave/reports"

    def paths(self):
        home = patch.dict(os.environ, {"HOME": str(self.base), "CC_STATE_DB": ""})
        home.start()
        self.addCleanup(home.stop)
        return client.location(self.root)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.root, *args], text=True,
                                       stderr=subprocess.PIPE).strip()

    def live(self, uid):
        (self.base / "tree").write_text(json.dumps(tree(uid)))

    def state(self, *args):
        return subprocess.check_output([STACK / "cc-state", *args], text=True)

    def line(self, name):
        wt = self.root / ".worktrees" / name
        branch = "issue/" + name
        self.git("worktree", "add", "-qb", branch, wt)
        self.state("task-add", wt, branch, "surface:5", "test", "issue/wave")
        self.state("task-set-launch", wt, "surface:1", "provider=codex:suuid=" + self.uid)
        self.state("task-archive", branch, "issue/wave", "--repo", self.root)
        subprocess.check_call([STACK / "cc-merge.sh", "done", self.root, branch])
        reports = wt / "scratchpad/reports"
        reports.mkdir(parents=True)
        (reports / (name + "-report.md")).write_text("passed")
        (wt / "scratchpad/log").write_text("proof")
        (self.root / "AGENTS.md").write_text("local adapter")
        (wt / "AGENTS.md").symlink_to("../../AGENTS.md")
        return wt

    def plan(self, *names):
        plan = service.prepare(self.gate, "wave", list(names or ["alpha"]), self.tip)
        service.write(self.folder / "plan.json", service.encode(plan))
        return dict(confirm=service.digest(plan), main=self.tip, sent=int(time.time()))

    def apply(self, msg, connected=True):
        return service.request(self.gate, self.folder, self.repo, msg, lambda: connected)

    def test_cli_health_plan_archive_remove_keep_branch_and_reject_replay(self):
        self.assertEqual(client.remote_main(self.root), self.tip)
        self.assertTrue(self.apply({"doctor": True})["ok"])
        msg = self.plan()
        self.assertTrue(self.wt.exists())
        self.assertEqual((self.reports / "alpha/log").read_text(), "proof")
        self.assertEqual(self.plan()["main"], self.tip)
        with self.assertRaises(Refused):
            self.apply(msg)
        msg = self.plan()
        result = self.apply(msg)
        self.assertTrue(result["ok"], result)
        self.assertFalse(self.wt.exists())
        self.assertEqual(self.git("rev-parse", "issue/alpha"), self.tip)
        self.assertTrue((self.root / "AGENTS.md").exists())
        self.assertEqual(result, service.read(service.log_path(self.folder, msg["confirm"])))
        with self.assertRaises(Refused):
            self.apply(msg)

    def test_gate_entire_batch_before_removing_anything(self):
        second = self.line("beta")
        msg = self.plan("alpha", "beta")
        (second / "tracked").write_text("modified")
        result = self.apply(msg)
        self.assertFalse(result["ok"])
        self.assertEqual(result["current"], "beta")
        self.assertTrue(self.wt.exists() and second.exists())

    def test_new_ignored_evidence_after_planning(self):
        msg = self.plan()
        (self.wt / "scratchpad/late").write_text("more")
        self.assertFalse(self.apply(msg)["ok"])
        self.assertTrue(self.wt.exists())
        with self.assertRaises(Refused):
            self.plan()

    def test_changed_manifest_and_changed_archive(self):
        msg = self.plan()
        (self.reports / "alpha.sha256").write_text("outside\n")
        self.assertFalse(self.apply(msg)["ok"])
        (self.reports / "alpha/log").write_text("changed")
        with self.assertRaises(Refused):
            self.plan()

    def test_closed_tab_proof_and_complete_inventory(self):
        self.live(self.uid)
        with self.assertRaisesRegex(Refused, "tab is open"):
            self.plan()
        snapshot = tree(self.uid)
        snapshot["windows"][0]["workspace_count"] += 1
        with self.assertRaises(Refused):
            surfaces(snapshot)
        reopened = str(uuid4())
        self.live(reopened)
        self.state("tab-add", reopened, str(uuid4()), self.wt, "")
        with self.assertRaisesRegex(Refused, "tab is open"):
            self.plan()

    def test_missing_completion_or_new_board_entry(self):
        subprocess.check_call([STACK / "cc-merge.sh", "done", self.root, "issue/alpha", "false"])
        with self.assertRaisesRegex(Refused, "gwt-done"):
            self.plan()
        self.state("task-add", self.wt, "issue/alpha", "surface:5", "retry", "issue/wave")
        with self.assertRaisesRegex(Refused, "board"):
            self.plan()

    def test_foreign_paths_links_and_unknown_ignored_files(self):
        for name in ["../alpha", "a/b", "", ".", "-x", "alpha;true", "A", "a\n"]:
            with self.assertRaises(Refused):
                batch("wave", [name])
        with self.assertRaises(Refused):
            batch("wave", ["alpha", "alpha"])
        (self.wt / "scratchpad/link").symlink_to(self.root)
        with self.assertRaises(Refused):
            self.plan()
        (self.wt / "local").mkdir()
        (self.wt / "local/unknown").touch()
        with self.assertRaisesRegex(Refused, "unarchived"):
            self.plan()

    def test_dirty_unmerged_and_locked(self):
        (self.wt / "tracked").write_text("local changes")
        with self.assertRaisesRegex(Refused, "uncommitted"):
            self.plan()
        self.git("-C", self.wt, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "commit", "-qam", "local only")
        with self.assertRaisesRegex(Refused, "merge-base"):
            self.plan()
        self.git("worktree", "lock", self.wt)
        with self.assertRaisesRegex(Refused, "locked"):
            self.plan()

    def test_expired_digest_disconnected_client_and_extra_fields(self):
        msg = self.plan()
        for bad in [dict(msg, command="other"), dict(msg, sent=0), dict(msg, confirm="a" * 64),
                    dict(msg, main="0" * 40), dict(msg, confirm="../file")]:
            with self.assertRaises(Refused):
                self.apply(bad)
        with patch.object(service.time, "time", return_value=msg["sent"] + 901):
            with self.assertRaisesRegex(Refused, "expired"):
                self.apply(dict(msg, sent=msg["sent"] + 901))
        self.assertFalse(self.apply(msg, False)["ok"])
        self.assertTrue(self.wt.exists())

    def test_update_idle_agent_only_with_identical_registration(self):
        worker = self.folder / "service.py"
        registration = self.folder / "registration.json"
        worker.write_bytes(b"before")
        registration.write_bytes(b"pinned")
        files = {worker: b"after", registration: b"other"}
        idle = b"state = not running"
        with self.assertRaises(Refused):
            client.refresh(files, self.folder, idle)
        files[registration] = b"pinned"
        with self.assertRaises(Refused):
            client.refresh(files, self.folder, b"state = running")
        self.assertEqual(worker.read_bytes(), b"before")
        client.refresh(files, self.folder, idle)
        client.refresh(files, self.folder, idle)
        self.assertEqual(worker.read_bytes(), b"after")
        self.assertEqual([p.read_bytes() for p in self.folder.glob("*.bak.*")], [b"before"])

    def test_socket_failure_and_plist(self):
        plist = plistlib.loads(client.plist_for(Path("/private/tmp/example"), Path("test.plist")))
        self.assertEqual(plist["Sockets"]["Reclaim"]["SockPathMode"], 0o600)
        self.assertNotIn("RunAtLoad", plist)
        self.assertNotIn("StartInterval", plist)
        a, b = socket.socketpair()
        with a, b, patch.object(service, "HERE", self.folder):
            service.write(self.folder / "registration.json", service.encode(
                {"repo": self.repo, "cmux": str(self.cmux)}))
            a.sendall(service.encode({"path": str(self.wt)}))
            service.handle(b)
            self.assertFalse(service.receive(a)["ok"])

    def exchange(self, message, on_probe=None):
        service.write(self.folder / "registration.json", service.encode(
            {"repo": self.repo, "cmux": str(self.base / "unavailable-to-launchd")}))
        for name in ("cc-state", "cc-merge.sh"):
            (self.folder / name).write_bytes((STACK / name).read_bytes())
        a, b = socket.socketpair()
        calls = []
        def foreground():
            calls.append(1)
            if on_probe:
                on_probe(len(calls))
            return client.tab_snapshot(self.cmux)
        with a, b, patch.object(service, "HERE", self.folder):
            a.settimeout(8)
            worker = threading.Thread(target=service.handle, args=(b,), daemon=True)
            worker.start()
            result = client.exchange(a, message, foreground)
            worker.join(8)
            self.assertFalse(worker.is_alive())
        return result, len(calls)

    def test_agent_asks_foreground_for_live_tabs_only(self):
        data = tree(self.uid)
        data["windows"][0]["workspaces"][0]["panes"][0]["surfaces"][0]["title"] = "private"
        (self.base / "tree").write_text(json.dumps(data))
        self.assertEqual(client.tab_snapshot(self.cmux), tree(self.uid))
        result, calls = self.exchange({"doctor": True})
        self.assertTrue(result["ok"], result)
        self.assertEqual((calls, result["surfaces"]), (1, 1))

    def test_second_live_probe_detects_reopened_tab(self):
        def reopen(n):
            if n == 2:
                self.live(self.uid)
        result, calls = self.exchange(self.plan(), reopen)
        self.assertEqual(calls, 2)
        self.assertEqual(result.get("error"), "task tab is open")
        self.assertTrue(self.wt.is_dir())

    def test_stale_or_partial_tab_response_never_removes(self):
        a, b = socket.socketpair()
        with a, b:
            b.sendall(service.encode({"probe": "stale", "tree": tree(self.uid)}))
            with self.assertRaises(Refused):
                service.probe(a)
        def incomplete(n):
            data = tree(str(uuid4()))
            data["windows"][0]["workspace_count"] = 2
            (self.base / "tree").write_text(json.dumps(data))
        result, _ = self.exchange(self.plan(), incomplete)
        self.assertFalse(result["ok"])
        self.assertTrue(self.wt.is_dir())


if __name__ == "__main__":
    unittest.main()
