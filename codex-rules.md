# cc-stack worktree orchestration (Codex main session)

When the user asks to create/open a worktree, delegate work in parallel, or start a Claude Code
sub-task, use cc-stack's explicit dispatcher:

```bash
~/.config/cc-stack/cc-dispatch.sh wt-claude <name> "<full prompt>" --base <parent-branch>
```

- Do not rely on `CC_WT_PROMPT=... git worktree add ...`: that automatic PostToolUse path belongs
  to Claude Code and does not fire for commands run by Codex.
- Always pass the intended direct parent branch with `--base` — the campaign branch for a top-level
  line, the parent task's branch for a nested one. It is recorded as that line's merge target, and
  omitting it falls back to the dispatching session's cwd branch, which is wrong the moment you
  dispatch from inside a sibling's worktree. Check the echoed target names the parent you meant.
- Do not dispatch a top-level task directly from `main`/`master`; use a campaign branch, asking the
  user for its name when needed.
- Before the first dispatch in a repo, make sure `/.claude/worktrees/` is in its root `.gitignore`
  — worktree contents must not pollute git status.
- The child worktree intentionally runs Claude Code. Codex remains the parent/orchestrator. The
  child starts in `--permission-mode auto`; a dispatch that must present a plan first carries
  `CC_WT_PERMISSION_MODE=plan` in the environment of the `wt-claude` call.
- Use `bash ~/.config/cc-stack/cc-board.sh` for the task board. Most other `gwt-*` commands are zsh
  functions, so from a non-interactive tool shell run, for example:
  `zsh -lc 'source ~/.config/cc-stack/worktree.zsh; gwt-tree'`.
- Commit, rebase, merge, push, removing a worktree, deleting a branch, and any `--force` operation
  require the user's explicit authorization. Read-only status/board/tree checks do not. You never
  choose where a branch merges — the target was recorded at creation and lands only through the
  user's explicit `gwt-merge` / `gwt-collect`.
- Close a cc-stack tab only through `~/.config/cc-stack/cc-dispatch.sh close <worktree-dir>` or
  `gwt-rm <name> --close`; never address a cmux surface by a guessed short ref or numeric index.
  A LIVE sub-task's tab is closable by its dispatching parent only. Once the sub-task has reported
  back and run `gwt-done` — which marks its branch ready, green on `gwt-tree` — that tab is
  collectible by any automated caller, which is what makes campaign cleanup possible after the
  dispatching session is gone. Parent and primary-checkout tabs stay the human's in the cmux UI.
- cc-stack is cmux-only: outside cmux (a remote SSH shell, a bare terminal) the whole tab-opening
  chain is an automatic no-op, so say that instead of reporting a dispatch that did not happen.
- A dispatch needs cmux's unix socket, which your default sandbox denies. `Failed to connect to
  socket … (Operation not permitted)` means the command was sandboxed, not that cmux is down —
  rerun it with the escalated permissions the dispatcher entry is approved for, and never work
  around it by editing state files by hand.
- A dispatch that prints `⚠ no $CMUX_SURFACE_ID …` recorded no parent for that tab: cc-stack could
  not read the caller's surface out of your process either. Report it — that tab has no
  backchannel and only the human can close it — instead of retrying.
