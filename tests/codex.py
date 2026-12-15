"""End-to-end dispatcher checks with real Git and cc-state, and a private cmux stub."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

STACK = Path(__file__).resolve().parents[1]
PARENT = "AAAAAAAA-1111-1111-1111-AAAAAAAAAAAA"
CHILD = "BBBBBBBB-2222-2222-2222-BBBBBBBBBBBB"
SESSION = "cccccccc-3333-3333-3333-cccccccccccc"
WORKSPACE = "EEEEEEEE-4444-4444-4444-EEEEEEEEEEEE"
BRIEF = "Read the docs\nKeep $(echo literal) and 'quotes' intact"

CMUX = r"""#!/bin/bash
echo "$*" >> "$HOME/log"
case "$1" in
  ping|restore-session|move-surface|notify) exit 0 ;;
  identify)
    if [[ "$2" == --no-caller || ( "$2" == --surface && "$4" == --workspace ) ]]; then
      [[ -s "$HOME/front" ]] || exit 1
      echo "{\"focused\":{\"workspace_id\":\"$WORKSPACE\",\"surface_id\":\"$(cat "$HOME/front")\"},"
      if [[ "$2" == --surface && ! -f "$HOME/closed" ]]; then
        echo "\"caller\":{\"workspace_id\":\"$5\",\"surface_id\":\"$3\"}}"
      else echo '"caller":null}'; fi
    elif [[ "$CMUX_WORKSPACE_ID" == "$WORKSPACE" && "$CMUX_SURFACE_ID" == "$PARENT" && "$3" == "$PARENT" ]]; then
      echo "{\"caller\":{\"workspace_id\":\"$WORKSPACE\",\"surface_id\":\"${IDENTIFIED:-$PARENT}\",\"surface_type\":\"terminal\",\"workspace_ref\":\"workspace:4\",\"surface_ref\":\"surface:7\",\"pane_ref\":\"pane:5\"}}"
    elif [[ "$CMUX_WORKSPACE_ID" == "workspace:4" && "$CMUX_SURFACE_ID" == "$PARENT" ]]; then
      echo '{"caller":{"workspace_ref":"workspace:4","surface_ref":"surface:7","pane_ref":"pane:5"}}'
    else echo '{"caller":null}'; fi ;;
  new-surface)
    [[ "$JUMP" == *create* ]] && echo "$CHILD" > "$HOME/front"
    [[ "$JUMP" == *manual* ]] && echo "$PARENT" > "$HOME/front"
    echo "OK surface:8 ($CHILD) pane:5 (p) workspace:4 (w)" ;;
  focus-panel)
    [[ "$2" == --panel && "$4" == --workspace && "$5" == "$WORKSPACE" ]] || exit 1
    echo "$3" > "$HOME/front" ;;
  list-workspaces) echo '* workspace:4 test' ;;
  list-pane-surfaces)
    if [[ -f "$HOME/deferred" ]]; then
      mv "$HOME/deferred" "$HOME/front"
    fi
    if [[ "$*" != *--json* ]]; then cat "$HOME/live"
    elif [[ -f "$HOME/pane" ]]; then cat "$HOME/pane"
    else printf '{"workspace_ref":"workspace:4","pane_ref":"pane:5","surfaces":[{"id":"%s","index":0},{"id":"%s","index":1}]}\n' "$PARENT" "$CHILD"; fi ;;
  reorder-surface)
    [[ "$JUMP" == *move* ]] && echo "$CHILD" > "$HOME/front"
    [[ "$JUMP" == *delayed* ]] && echo "$CHILD" > "$HOME/deferred"
    if [[ "$4" == --index && -f "$HOME/pane" && ! -f "$HOME/stuck" ]]; then
      python3 - "$HOME/pane" "$3" "$5" <<'PY'
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
pane = json.loads(path.read_text())
rows = pane["surfaces"]
tab = next(row for row in rows if row["id"].upper() == sys.argv[2].upper())
rows.remove(tab)
rows.insert(int(sys.argv[3]), tab)
for i, row in enumerate(rows):
    row["index"] = i
path.write_text(json.dumps(pane))
PY
    fi ;;
  read-screen)
    echo RDY22
    if [ -f "$HOME/draft" ]; then echo "› human draft"; mv "$HOME/draft" "$HOME/held"
    elif [ -f "$HOME/dialog" ]; then echo "Do you trust the contents of this directory?"
    else echo "› Ask Codex to do anything"; echo "? for shortcuts"; fi ;;
  send)
    [ -e "$HOME/draft" ] && touch "$HOME/collision"
    case "$4" in
      "cmux codex-teams "*)
        [[ "$JUMP" == *launch* ]] && echo "$CHILD" > "$HOME/front"
        [ -e "$HOME/reject" ] && exit 1
        zsh -fc "$4" ;;
      "echo RDY"*) [[ "$JUMP" == *ready* ]] && echo "$CHILD" > "$HOME/front" ;;
    esac ;;
  codex-teams) shift; printf '%s\0' "$@" > "$HOME/args" ;;
  send-key) echo "$*" >> "$HOME/keys" ;;
esac
exit 0
"""


class Codex(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = h = Path(temp.name).resolve()
        self.repo = h / "repo"
        self.repo.mkdir()
        (h / ".config").mkdir()
        (h / ".config/cc-stack").symlink_to(STACK)
        (h / "bin").mkdir()
        (h / "live").touch()
        self.store = h / "codex.json"
        self.env = dict(HOME=str(h), TMPDIR=str(h), PATH=str(h / "bin") + ":" + os.environ["PATH"],
                        CC_STATE_DB=str(h / "test.db"), CC_LAUNCH_FILE=str(h / "provider"),
                        CC_SEND_FAILLOG=str(h / "failures"), CC_TRUST_CFG_OVERRIDE=str(h / "trust"),
                        CC_CMUX_SESSIONS=str(h / "claude.json"), CC_CMUX_CODEX_SESSIONS=str(self.store),
                        CC_WT_SHARE="", CC_RESUME_SETTLE="0", CC_SEND_VERIFY_SEC="0.01",
                        CMUX_WORKSPACE_ID="workspace:4", CMUX_SURFACE_ID=PARENT,
                        CHILD=CHILD, PARENT=PARENT, WORKSPACE=WORKSPACE, LC_ALL="en_US.UTF-8")
        for name, script in (("cmux", CMUX), ("codex", "#!/bin/sh\nexit 99\n"),
                             ("sleep", "#!/bin/sh\nexit 0\n")):
            f = h / "bin" / name
            f.write_text(script)
            f.chmod(0o755)
        self.call("git", "init", "-q", "-b", "campaign")
        self.call("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                  "commit", "-qm", "fixture", "--allow-empty")
        (self.repo / ".claude").mkdir()
        (self.repo / "AGENTS.md").write_text("project instructions")
        (self.repo / ".agents").mkdir()
        (self.repo / ".agents/skill").write_text("project skill")
        self.wt = self.repo / ".claude/worktrees/line"

    def call(self, *args, ok=True, cwd=None, **env):
        result = subprocess.run(args, env={**self.env, **env}, cwd=cwd or self.repo, capture_output=True,
                                text=True, timeout=20)
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def dispatch(self, *args, **kw):
        return self.call(STACK / "cc-dispatch.sh", *args, **kw)

    def row(self, directory):
        return self.call(STACK / "cc-state", "task-get", directory).stdout.rstrip("\n").split("\t")

    def args(self):
        log = (self.home / "log").read_text()
        self.assertTrue((self.home / "args").exists(), log)
        return (self.home / "args").read_bytes().decode().split("\0")[:-1]

    def test_provider(self):
        self.call("zsh", "-fc", 'source "$1"; gwt-provider codex', "zsh", STACK / "worktree.zsh")
        self.assertEqual((self.home / "provider").read_text().strip(), "codex")
        self.dispatch("surface", self.repo, BRIEF)
        self.assertIn("workspace-write", self.args())

    def test_neutral_sparse_dispatch_reuses_branch_and_keeps_hooks(self):
        (self.home / "provider").write_text("codex\n")
        (self.repo / ".gitignore").write_text("/.claude/worktrees/\n/.worktrees/\n")
        (self.repo / ".githooks").mkdir()
        (self.repo / ".githooks/pre-commit").write_text("fixture")
        (self.repo / "private.txt").write_text("skip")
        self.call("git", "add", ".gitignore", ".githooks", "private.txt")
        self.call("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                  "commit", "-qm", "fixture files")
        self.call("git", "branch", "issue/line")
        (self.repo / ".git/info/cc-stack-sparse").write_text("/*\n!private.txt\n")
        setup = self.home / "prepare"
        setup.write_text('#!/bin/sh\n[ -f "$1/.githooks/pre-commit" ] && touch "$1/prepared"\n')
        setup.chmod(0o755)
        self.dispatch("wt-claude", "line", BRIEF, "--base", "campaign", "--prefix", "issue",
                      CC_WT_PREPARE=str(setup), CC_WT_COPY="private.txt")
        wt = self.repo / ".worktrees/line"
        self.assertTrue((wt / "prepared").exists())
        self.assertFalse((wt / "private.txt").exists())
        self.assertTrue((self.repo / "private.txt").exists())
        self.assertEqual(self.call("git", "ls-files", "-t", "private.txt", cwd=wt).stdout, "S private.txt\n")
        self.assertEqual(self.call("git", "diff", "--cached", "--name-only", cwd=wt).stdout, "")
        self.assertEqual(self.call("git", "branch", "--show-current", cwd=wt).stdout, "issue/line\n")
        self.assertEqual(self.row(wt)[6], "campaign")
        self.assertIn("provider=codex", self.row(wt)[7])

    def test_legacy_lookup_and_ambiguous_slug(self):
        self.call("git", "worktree", "add", "--detach", self.wt, "HEAD")
        (self.repo / ".gitignore").write_text("/.worktrees/\n")
        lookup = ("zsh", "-fc", 'source "$1"; _gwt_wt_path line', "zsh", STACK / "worktree.zsh")
        self.assertEqual(self.call(*lookup).stdout.strip(), str(self.wt))
        self.call("git", "worktree", "add", "--detach", self.repo / ".worktrees/line", "HEAD")
        self.assertNotEqual(self.call(*lookup, ok=False).returncode, 0)
        failed = self.dispatch("wt-claude", "line", BRIEF, "--base", "campaign", ok=False)
        self.assertNotEqual(failed.returncode, 0)
        self.assertFalse((self.home / "args").exists())

    def test_zero_head_registration_is_not_a_live_legacy_line(self):
        (self.repo / ".gitignore").write_text("/.worktrees/\n")
        broken = self.repo / ".git/worktrees/broken"
        broken.mkdir(parents=True)
        self.wt.mkdir(parents=True)
        (broken / "gitdir").write_text(str(self.wt / ".git") + "\n")
        (self.wt / ".git").write_text(f"gitdir: {broken}\n")
        rows = self.call("git", "worktree", "list", "--porcelain").stdout
        self.assertIn(f"worktree {self.wt}\nHEAD " + "0" * 40, rows)
        self.dispatch("wt-claude", "line", BRIEF, "--base", "campaign", "--agent", "codex")
        self.assertEqual(self.row(self.repo / ".worktrees/line")[6], "campaign")
        self.assertTrue((self.wt / ".git").exists())

    def test_failed_preparation_stops_before_opening_a_tab(self):
        setup = self.home / "prepare"
        setup.write_text('#!/bin/sh\nexit 23\n')
        setup.chmod(0o755)
        r = self.dispatch("wt-claude", "line", BRIEF, "--base", "campaign", "--agent", "codex",
                          CC_WT_PREPARE=str(setup), ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue((self.wt / ".git").exists())
        self.assertNotIn("new-surface", (self.home / "log").read_text())
        self.assertFalse((self.home / "args").exists())

    def test_sparse_surface_does_not_reseed_after_profile_removal(self):
        profile = self.repo / ".git/info/cc-stack-sparse"
        profile.write_text("/*\n!private.txt\n")
        (self.repo / "private.txt").write_text("must stay in the primary")
        self.call("bash", STACK / "cc-worktree.sh", "add", self.repo, self.wt, "feat/line", "campaign")
        profile.unlink()
        self.dispatch("surface", self.wt, BRIEF, CC_WT_PROVIDER="codex", CC_WT_COPY="private.txt")
        self.assertIn("workspace-write", self.args())
        self.assertFalse((self.wt / "private.txt").exists())

    def test_empty_sparse_profile_fails_before_checkout(self):
        (self.repo / ".git/info/cc-stack-sparse").touch()
        r = self.dispatch("wt-claude", "line", BRIEF, "--base", "campaign", "--agent", "codex", ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(self.wt.exists())
        self.assertFalse((self.home / "args").exists())

    def test_explicit_campaign_dispatch(self):
        (self.home / "provider").write_text("agy\n")
        self.dispatch("wt-claude", "line", BRIEF, "--base", "campaign", "--agent", "codex",
                      CC_WT_MODEL="test-model")
        args = self.args()
        self.assertEqual(args[:-1], ["--sandbox", "workspace-write", "--ask-for-approval",
                                     "on-request", "--model", "test-model", "--"])
        self.assertTrue(args[-1].startswith(BRIEF))
        for fragment in ("AGENTS.md", "gwt-done", "cc-dispatch.sh send", PARENT, "authorization"):
            self.assertIn(fragment, args[-1])
        self.assertEqual(self.row(self.wt)[4:5], ["surface:7"])
        self.assertEqual(self.row(self.wt)[6:], ["campaign", "provider=codex:pm=auto:csuuid=" +
                                                 PARENT + ":suuid=" + CHILD + ":model=test-model"])
        self.assertEqual((self.wt / "AGENTS.md").read_text(), "project instructions")
        self.assertEqual((self.wt / ".agents/skill").read_text(), "project skill")
        self.assertFalse((self.home / "trust").exists())
        self.assertEqual((self.home / "provider").read_text(), "agy\n")

    def test_nested_codex_reports_to_its_direct_parent(self):
        (self.home / "provider").write_text("agy\n")
        self.dispatch("wt-claude", "line", BRIEF, "--base", "campaign", "--agent", "codex")
        grandchild = "DDDDDDDD-4444-4444-4444-DDDDDDDDDDDD"
        self.pane(PARENT, CHILD, grandchild, SESSION)
        self.dispatch("wt-claude", "nested", BRIEF, "--base", "feat/line", "--agent", "codex",
                      cwd=self.wt, CMUX_SURFACE_ID=CHILD, PARENT=CHILD, CHILD=grandchild)
        nested = self.wt.parent / "nested"
        self.assertIn("cc-dispatch.sh send " + CHILD, self.args()[-1])
        self.assertEqual(self.tabs(), [PARENT, CHILD, SESSION.upper(), grandchild])
        self.assertEqual(self.row(nested)[6:], ["feat/line", "provider=codex:pm=auto:csuuid=" +
                                                CHILD + ":suuid=" + grandchild])
        self.assertEqual(self.row(self.wt)[6], "campaign")
        self.assertEqual(self.call("git", "config", "--get", "branch.feat/nested.ccMergeInto").stdout.strip(),
                         "feat/line")
        self.call(STACK / "gwt-done", cwd=nested)
        self.assertEqual(self.call("git", "config", "--get", "branch.feat/nested.ccDone").stdout.strip(), "true")
        self.assertNotEqual(self.call("git", "config", "--get", "branch.feat/line.ccDone", ok=False).returncode, 0)
        self.assertEqual((self.home / "provider").read_text(), "agy\n")

    def test_plan_and_untrusted_directory(self):
        (self.home / "dialog").touch()
        out = self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex",
                            CC_WT_PERMISSION_MODE="plan", CC_WT_SESSION_ID=SESSION)
        self.assertEqual(self.args()[:-1], ["--sandbox", "read-only", "--ask-for-approval", "on-request", "--"])
        self.assertIn("plan", self.args()[-1])
        self.assertIn("trust", (out.stderr + out.stdout).lower())
        self.assertEqual(len((self.home / "keys").read_text().splitlines()), 2)
        self.assertNotIn("uuid=" + SESSION, self.row(self.repo)[7])

    def test_bad_agent_rejected_before_worktree(self):
        r = self.dispatch("wt-claude", "line", BRIEF, "--base", "campaign", "--agent", "bogus", ok=False)
        self.assertEqual(r.returncode, 2)
        self.assertFalse((self.repo / ".gitignore").exists())
        self.assertFalse(self.wt.exists())

    def test_launch_failure_is_visible(self):
        (self.home / "reject").touch()
        r = self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex", ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("initial prompt sent", r.stdout)

    def test_draft_is_protected(self):
        (self.home / "draft").touch()
        self.dispatch("send", PARENT, "done")
        self.assertFalse((self.home / "collision").exists())
        self.assertGreaterEqual((self.home / "log").read_text().count("read-screen"), 3)
        self.assertFalse((self.home / "failures").exists())

    def test_filtered_caller_is_pinned(self):
        ps = self.home / "bin/ps"
        ps.write_text("""#!/bin/sh
case "$*" in
  "-o ppid="*) echo 98760 ;;
  "-o comm="*) echo /bin/codex ;;
  "eww "*) echo "codex CMUX_WORKSPACE_ID=workspace:4 CMUX_SURFACE_ID=$PARENT" ;;
esac
""")
        ps.chmod(0o755)
        self.dispatch("surface", self.repo, BRIEF, CMUX_SURFACE_ID="", CMUX_WORKSPACE_ID="",
                      CC_WT_PROVIDER="codex")
        self.assertEqual(self.row(self.repo)[4], "surface:7")
        self.assertIn("--workspace workspace:4 --pane pane:5", (self.home / "log").read_text())
        self.assertIn("cc-dispatch.sh send " + PARENT, self.args()[-1])

        (self.home / "live").write_text("* surface:8\t" + CHILD + "\tline\n")
        self.call(STACK / "cc-state", "tab-add", SESSION, CHILD, self.repo, "")
        with (self.home / "live").open("a") as f:
            f.write("  surface:9\t" + SESSION + "\tforeign\n")
        listing = self.dispatch("tabs", CMUX_SURFACE_ID="", CMUX_WORKSPACE_ID="")
        self.assertNotIn("surface:9", listing.stdout)
        self.assertIn(CHILD, listing.stdout)
        self.assertIn("(self)", listing.stdout)

    def filtered_codex(self, sessions):
        # A shared Codex server has no terminal identity in the process tree.
        ps = self.home / "bin/ps"
        ps.write_text("#!/bin/sh\nexit 1\n")
        ps.chmod(0o755)
        self.store.write_text(json.dumps({"sessions": sessions}))
        return dict(CMUX_SURFACE_ID="", CMUX_WORKSPACE_ID="", CODEX_THREAD_ID=SESSION,
                    CC_WT_PROVIDER="codex")

    def test_thread_identifies_parent_without_cmux_environment(self):
        env = self.filtered_codex({
            SESSION: dict(cwd=str(self.repo), surfaceId=PARENT, workspaceId=WORKSPACE),
            CHILD: dict(cwd=str(self.repo), surfaceId=CHILD, workspaceId=WORKSPACE, updatedAt=2000000000),
        })
        result = self.dispatch("wt-claude", "line", BRIEF, "--base", "campaign", **env)
        self.assertIn("backchannel:", result.stdout)
        self.assertIn("cc-dispatch.sh send " + PARENT, self.args()[-1])
        self.assertEqual(self.row(self.wt)[4], "surface:7")
        self.assertIn("csuuid=" + PARENT, self.row(self.wt)[7])
        log = (self.home / "log").read_text()
        self.assertIn("identify --surface " + PARENT + " --id-format both", log)
        self.assertIn("list-pane-surfaces --workspace workspace:4 --pane pane:5", log)
        self.assertNotIn("reorder-surface", log)
        self.assertIn("--workspace workspace:4 --pane pane:5", log)
        self.assertNotIn("NO parent", result.stderr)

    def pane(self, *ids, pane="pane:5"):
        rows = [dict(id=uid.lower(), index=i) for i, uid in enumerate(ids)]
        (self.home / "pane").write_text(json.dumps(dict(workspace_ref="workspace:4", pane_ref=pane, surfaces=rows)))

    def tabs(self):
        pane = json.loads((self.home / "pane").read_text())
        return [row["id"].upper() for row in pane["surfaces"]]

    def test_child_moves_to_end_without_stealing_focus(self):
        self.pane(CHILD, SESSION, PARENT, WORKSPACE)
        self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex")
        log = (self.home / "log").read_text()
        self.assertEqual(self.tabs(), [SESSION.upper(), PARENT, WORKSPACE, CHILD])
        self.assertIn(f"reorder-surface --surface {CHILD} --index 3 --workspace workspace:4 --focus false", log)
        self.assertEqual(log.count("reorder-surface "), 1)
        self.assertEqual(log.count("list-pane-surfaces --workspace workspace:4 --pane pane:5"), 2)
        self.assertEqual(log.count("new-surface "), 1)
        self.assertFalse((self.home / "failures").exists())

    def test_keep_viewed_tab_through_creation_move_and_launch(self):
        self.pane(PARENT, CHILD, SESSION)
        front = self.home / "front"
        front.write_text(SESSION)
        self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex", JUMP="create move ready launch")
        self.assertEqual(self.tabs(), [PARENT, SESSION.upper(), CHILD])
        self.assertEqual(front.read_text().strip().lower(), SESSION)
        log = (self.home / "log").read_text()
        self.assertEqual(log.count(f"focus-panel --panel {SESSION.upper()} --workspace {WORKSPACE}"), 4)
        self.assertNotIn("focus-panel --panel " + PARENT, log)
        self.assertIn("cc-dispatch.sh send " + PARENT, self.args()[-1])

    def test_leave_manual_tab_switch_alone(self):
        front = self.home / "front"
        front.write_text(SESSION)
        self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex", JUMP="manual")
        self.assertEqual(front.read_text().strip(), PARENT)
        self.assertNotIn("focus-panel", (self.home / "log").read_text())

    def test_deferred_select_after_reorder_keeps_last_viewed_tab(self):
        self.pane(PARENT, CHILD, SESSION)
        front = self.home / "front"
        front.write_text(SESSION)
        self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex", JUMP="delayed")
        self.assertEqual(front.read_text().strip().lower(), SESSION)
        self.assertEqual(self.tabs(), [PARENT, SESSION.upper(), CHILD])

    def test_deferred_select_after_manual_switch_keeps_new_choice(self):
        self.pane(PARENT, CHILD, SESSION)
        front = self.home / "front"
        front.write_text(SESSION)
        self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex", JUMP="manual delayed")
        self.assertEqual(front.read_text().strip(), PARENT)

    def test_refocus_latest_tab_if_launch_steals_it(self):
        front = self.home / "front"
        front.write_text(SESSION)
        self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex", JUMP="manual launch")
        self.assertEqual(front.read_text().strip(), PARENT)
        self.assertNotIn("focus-panel --panel " + SESSION.upper(), (self.home / "log").read_text())

    def test_closed_original_tab_never_gets_focused(self):
        (self.home / "front").write_text(SESSION)
        (self.home / "closed").touch()
        self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex", JUMP="create")
        self.assertNotIn("focus-panel", (self.home / "log").read_text())
        self.assertIn("suuid=" + CHILD, self.row(self.repo)[7])

    def test_sequential_children_append_after_existing_tabs(self):
        self.pane(PARENT, CHILD, SESSION)
        self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex")
        self.assertEqual(self.tabs(), [PARENT, SESSION.upper(), CHILD])
        second = "DDDDDDDD-4444-4444-4444-DDDDDDDDDDDD"
        self.pane(PARENT, second, *self.tabs()[1:])
        self.dispatch("wt-claude", "line", BRIEF, "--base", "campaign", "--agent", "codex", CHILD=second)
        self.assertEqual(self.tabs(), [PARENT, SESSION.upper(), CHILD, second])
        self.assertNotIn("--after", (self.home / "log").read_text())

    def test_missed_slot_is_rechecked_and_does_not_block_launch(self):
        self.pane(PARENT, CHILD, SESSION)
        (self.home / "stuck").touch()
        self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex")
        log = (self.home / "log").read_text()
        self.assertIn(f"reorder-surface --surface {CHILD} --index 2 --workspace workspace:4 --focus false", log)
        self.assertEqual(log.count("reorder-surface "), 1)
        self.assertIn("could not place", (self.home / "failures").read_text())
        self.assertIn("suuid=" + CHILD, self.row(self.repo)[7])
        self.assertIn("cc-dispatch.sh send " + PARENT, self.args()[-1])

    def test_never_guess_an_index_from_another_pane(self):
        self.pane(CHILD, PARENT, pane="pane:9")
        self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex")
        self.assertNotIn("reorder-surface", (self.home / "log").read_text())
        self.assertIn("could not place", (self.home / "failures").read_text())

    def test_stale_surface_is_not_a_parent(self):
        env = self.filtered_codex({SESSION: dict(cwd=str(self.repo), surfaceId=PARENT,
                                                workspaceId=WORKSPACE)})
        result = self.dispatch("surface", self.repo, BRIEF, IDENTIFIED=CHILD, **env)
        self.assertIn("NO parent", result.stderr)
        self.assertNotIn("reorder-surface", (self.home / "log").read_text())
        self.assertNotIn("backchannel:", result.stdout)
        self.assertNotIn("cc-dispatch.sh send", self.args()[-1])
        self.assertNotIn("csuuid=", self.row(self.repo)[7])

    def test_no_thread_guess_from_directory_or_duplicate_records(self):
        row = dict(cwd=str(self.repo), surfaceId=PARENT, workspaceId=WORKSPACE)
        for rows in ({CHILD: row}, {SESSION: dict(row, cwd=str(self.home))},
                     {SESSION: row, CHILD: dict(row, sessionId=SESSION, surfaceId=CHILD)},
                     {SESSION: row, CHILD: row}, {SESSION: dict(row, workspaceId="bad")},
                     {SESSION: dict(row, hookEventName="SessionEnd")}):
            with self.subTest(rows=rows):
                env = self.filtered_codex(rows)
                r = self.call("python3", STACK / "cc-codex.py", "caller", **env)
                self.assertEqual(r.stdout, "")

    def delegated_env(self, role="wt-dispatcher"):
        env = self.filtered_codex({
            CHILD: dict(cwd=str(self.repo), surfaceId=PARENT, workspaceId=WORKSPACE),
        })
        (self.home / "bin/codex").write_text("""#!/usr/bin/env python3
import json, os, sys
assert sys.argv[1:] == ["app-server", "--stdio"]
for line in sys.stdin:
    request = json.loads(line)
    if request["method"] == "initialize":
        print(json.dumps({"id": request["id"], "result": {}}), flush=True)
    elif request["method"] == "thread/read":
        key = os.environ["CODEX_THREAD_ID"]
        assert request["params"] == {"threadId": key, "includeTurns": False}
        thread = dict(id=key, cwd=os.getcwd(), parentThreadId=os.environ["DELEGATOR"],
                      agentRole=os.environ["ROLE"])
        print(json.dumps({"id": request["id"], "result": {"thread": thread}}), flush=True)
    else:
        assert request["method"] == "initialized"
""")
        return dict(env, ROLE=role, DELEGATOR=CHILD)

    def test_delegated_dispatch_resolves_the_original_terminal(self):
        env = self.delegated_env()
        result = self.dispatch("wt-claude", "line", BRIEF, "--base", "campaign", **env)
        self.assertIn("backchannel:", result.stdout)
        self.assertIn("cc-dispatch.sh send " + PARENT, self.args()[-1])
        self.assertIn("csuuid=" + PARENT, self.row(self.wt)[7])
        # A brief composer cannot inherit the parent's tab management privileges.
        self.assertEqual(self.call("python3", STACK / "cc-codex.py", "caller", **env).stdout, "")

    def test_unrelated_subagent_cannot_claim_the_parent(self):
        env = self.delegated_env("code-reviewer")
        self.assertEqual(self.call("python3", STACK / "cc-codex.py", "caller", "--dispatch", **env).stdout, "")

    def test_bind_parent_only_fills_empty_matching_live_records(self):
        self.seed(False)
        state = STACK / "cc-state"
        launch = "uuid=" + SESSION + ":provider=codex:pm=plan:suuid=" + CHILD + ":model=lab:x"
        self.call(state, "task-set-launch", self.repo, "", launch)
        self.call(state, "tab-add", CHILD, "", self.repo, SESSION)
        self.call(state, "task-set-state", self.repo, "working")
        status = self.call(state, "dump", "status").stdout
        args = ("task-bind-parent", "surface:7", PARENT, self.repo, CHILD, SESSION)
        before = self.row(self.repo)
        tab = self.call(state, "tab-list", "--all").stdout
        for bad in (args[:-1] + (CHILD,), args + (self.home, WORKSPACE, SESSION), args[:2] + (CHILD,) + args[3:]):
            self.assertNotEqual(self.call(state, *bad, ok=False).returncode, 0)
            self.assertEqual(self.row(self.repo), before)
            self.assertEqual(self.call(state, "tab-list", "--all").stdout, tab)
        self.call(state, *args)
        before[4] = "surface:7"
        before[7] = launch.replace(":suuid=", ":csuuid=" + PARENT + ":suuid=")
        self.assertEqual(self.row(self.repo), before)
        self.assertEqual(self.call(state, "tab-list", "--all").stdout, tab.replace("\t-\t", "\t"+PARENT+"\t"))
        self.assertEqual(self.call(state, "dump", "status").stdout, status)
        self.assertNotEqual(self.call(state, *args, ok=False).returncode, 0)
        self.assertEqual(self.row(self.repo), before)

    def test_missing_cli_stops_before_worktree(self):
        (self.home / "bin/codex").unlink()
        r = self.dispatch("wt-claude", "line", BRIEF, "--base", "campaign", "--agent", "codex",
                          PATH=str(self.home / "bin") + ":/usr/bin:/bin", ok=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Codex CLI unavailable", r.stderr)
        self.assertFalse(self.wt.exists())

    def test_resume_failure_is_visible(self):
        self.seed()
        (self.home / "reject").touch()
        result = self.dispatch("resume", "--all", ok=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("1 re-opened by us", result.stdout)
        self.assertEqual(self.row(self.repo)[2], "surface:88")

    def test_stale_codex_does_not_close_unrelated_claude(self):
        self.dispatch("wt-claude", "line", BRIEF, "--base", "campaign", "--agent", "codex")
        other = "dddddddd-3333-3333-3333-dddddddddddd"
        (self.home / "claude.json").write_text(json.dumps({"sessions": {
            SESSION: dict(surfaceId=other, cwd=str(self.wt))}}))
        (self.home / "live").write_text("* surface:8\t" + other + "\tother\n")
        self.dispatch("close", self.wt)
        self.assertNotIn("close-surface", (self.home / "log").read_text())

    def test_wrong_session_is_not_replayed(self):
        self.seed()
        entry = json.loads(self.store.read_text())
        entry["sessions"][SESSION]["surfaceId"] = PARENT
        self.store.write_text(json.dumps(entry))
        (self.home / "claude.json").write_text(json.dumps(entry))
        (self.home / "live").write_text("* surface:88\t" + PARENT + "\tother\n")
        result = self.dispatch("resume", "--all")
        self.assertIn("idle codex", result.stdout.lower())
        self.assertNotIn("resume", self.args())

    def seed(self, session=True):
        self.call(STACK / "cc-state", "task-add", self.repo, "", "surface:88", "check", "campaign")
        self.call(STACK / "cc-state", "task-set-launch", self.repo, "surface:7",
                  "provider=codex:pm=plan:csuuid=" + PARENT + ":suuid=" + CHILD + ":model=test-model")
        if session:
            self.store.write_text(json.dumps({"sessions": {SESSION: dict(sessionId=SESSION, surfaceId=CHILD,
                updatedAt=1700000000, runtimeStatus="running", hookEventName="UserPromptSubmit", cwd=str(self.repo))}}))

    def test_ambiguous_threads_do_not_pick_the_latest(self):
        self.seed()
        data = json.loads(self.store.read_text())
        other = "eeeeeeee-3333-3333-3333-eeeeeeeeeeee"
        data["sessions"][other] = dict(sessionId=other, surfaceId=CHILD, cwd=str(self.repo), updatedAt=1800000000)
        self.store.write_text(json.dumps(data))
        self.dispatch("resume", "--all")
        self.assertNotIn("resume", self.args())

    def test_capture_real_thread_for_offline_resume(self):
        self.store.write_text(json.dumps({"sessions": {SESSION: dict(surfaceId=CHILD, cwd=str(self.repo))}}))
        self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex")
        self.assertIn("uuid=" + SESSION + ":provider=codex", self.row(self.repo)[7])
        self.store.unlink()
        self.dispatch("resume", "--all")
        self.assertEqual(self.args()[:2], ["resume", SESSION])

    def test_hook_can_arrive_after_the_tui(self):
        # cmux may render the composer before it publishes UserPromptSubmit.
        (self.home / "pending").write_text(json.dumps({"sessions": {
            SESSION: dict(surfaceId=CHILD, cwd=str(self.repo))}}))
        (self.home / "bin/sleep").write_text("""#!/bin/sh
if [ -f "$HOME/args" ] && [ -f "$HOME/pending" ]; then
    mv "$HOME/pending" "$CC_CMUX_CODEX_SESSIONS"
fi
""")
        self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex")
        self.assertIn("uuid=" + SESSION + ":provider=codex", self.row(self.repo)[7])
        self.store.unlink()
        self.dispatch("resume", "--all")
        self.assertEqual(self.args()[:2], ["resume", SESSION])

    def use_project_permissions(self, name="example"):
        (self.repo / ".git/info/cc-stack-codex-permissions").write_text(name + "\n")
        (self.repo / ".codex").mkdir()
        (self.repo / ".codex/config.toml").write_text(
            'default_permissions = "example"\n[permissions.example]\nextends = ":workspace"\n'
            '[permissions.example-plan]\nextends = ":read-only"\n')

    def test_profile_used_in_linked_checkout_and_on_reopen(self):
        self.use_project_permissions()
        self.call("git", "worktree", "add", "--detach", self.wt, "HEAD")
        (self.wt / ".codex").mkdir()
        (self.wt / ".codex/config.toml").symlink_to(self.repo / ".codex/config.toml")
        self.dispatch("surface", self.wt, BRIEF, CC_WT_PROVIDER="codex")
        options = ["-c", "default_permissions=example", "--ask-for-approval", "on-request"]
        self.assertEqual(self.args()[:-2], options)
        self.dispatch("resume", "--all")
        self.assertEqual(self.args(), options)

    def test_plan_and_resume_preserve_named_read_only_profile(self):
        self.use_project_permissions()
        self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex", CC_WT_PERMISSION_MODE="plan")
        options = ["-c", "default_permissions=example-plan", "--ask-for-approval", "on-request"]
        self.assertEqual(self.args()[:-2], options)
        self.call(STACK / "cc-state", "task-set-launch", self.repo, "surface:7",
                  f"uuid={SESSION}:provider=codex:pm=plan:csuuid={PARENT}:suuid={CHILD}")
        self.dispatch("resume", "--all")
        self.assertEqual(self.args(), ["resume", SESSION, *options])

    def test_profile_refuses_unprepared_worktree_and_invalid_input(self):
        self.use_project_permissions()
        self.call("git", "worktree", "add", "--detach", self.wt, "HEAD")
        for name in ["example", ":danger-full-access", "abc --yolo", "abc\nextra", ""]:
            (self.repo / ".git/info/cc-stack-codex-permissions").write_text(name + "\n")
            result = self.dispatch("surface", self.wt if name == "example" else self.repo,
                                   BRIEF, CC_WT_PROVIDER="codex", ok=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("permissions", result.stderr)
        self.assertNotIn("new-surface", (self.home / "log").read_text())

    def test_resume_exact_thread(self):
        self.seed()
        self.dispatch("resume", "--all")
        self.assertEqual(self.args(), ["resume", SESSION, "--sandbox", "read-only",
                                       "--ask-for-approval", "on-request", "--model", "test-model"])

    def test_resume_missing_thread_opens_idle_codex(self):
        self.seed(False)
        result = self.dispatch("resume", "--all")
        self.assertIn("idle codex", result.stdout.lower())
        self.assertEqual(self.args(), ["--sandbox", "read-only", "--ask-for-approval",
                                       "on-request", "--model", "test-model"])

    def test_native_restore_and_status(self):
        self.seed()
        (self.home / "live").write_text("* surface:99\t" + CHILD + "\tline\n")
        self.dispatch("resume", "--all")
        self.assertEqual(self.row(self.repo)[2], "surface:99")
        self.assertNotIn("new-surface", (self.home / "log").read_text())
        board = self.call("bash", STACK / "cc-board.sh", "--all").stdout
        self.assertIn("working", board)
        self.assertIn("codex", board.lower())
        for event, expected in (("PermissionRequest", "blocked"), ("Stop", "idle")):
            data = json.loads(self.store.read_text())
            data["sessions"][SESSION]["hookEventName"] = event
            self.store.write_text(json.dumps(data))
            self.assertIn(expected, self.call("bash", STACK / "cc-board.sh", "--all").stdout)

    def test_invalid_store_does_not_override_codex_runner(self):
        self.seed(False)
        self.store.write_text("invalid json")
        self.dispatch("resume", "--all")
        self.assertEqual(self.args()[0], "--sandbox")

    def test_unconfirmed_start_is_not_reported_as_delivered(self):
        (self.home / "dialog").touch()
        result = self.dispatch("surface", self.repo, BRIEF, CC_WT_PROVIDER="codex")
        self.assertNotIn("initial prompt sent", result.stdout)
        self.assertIn("blocked", self.call("bash", STACK / "cc-board.sh", "--all").stdout)



if __name__ == "__main__":
    unittest.main()
