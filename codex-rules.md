# cc-stack worktree orchestration (Codex main session)

When the user asks to create/open a worktree, delegate work in parallel, or start an agent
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
- Use the primary checkout's root `.gitignore` to select the worktree layout. An exact
  `/.worktrees/` entry selects that directory for every provider. Otherwise a project with
  `.claude` uses `/.claude/worktrees/`. Keep both ignored during a transition. Use the
  dispatcher for sparse checkouts and verify the reported path and merge target.
- When the user wants Codex children, append `--agent codex` on **each** dispatch, including
  nested tasks. Otherwise honor the configured provider. `--agent claude` and `--agent agy` select
  the other runners for a single task. Do not change the global default for a single campaign.
- For a plan-first task set `CC_WT_PERMISSION_MODE=plan` on the dispatcher. Codex starts read-only
  in plan mode and uses workspace-write otherwise. A pending trust prompt needs human attention.
- As a child, work only in the assigned worktree, report via the supplied `cc-dispatch.sh send`
  command, then run `~/.config/cc-stack/gwt-done` when complete. Request escalation for the
  specific command if the sandbox denies access to the cmux socket or shared Git configuration.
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
