# cc-stack repository guidance

This repository implements a cmux + Git worktree orchestration layer. A Codex main session may
manage worktrees while dispatched child worktrees continue to run Claude Code.

- For a real dispatch from Codex, call `cc-dispatch.sh wt-claude`; Codex does not trigger the
  Claude Code PostToolUse hook that watches raw `git worktree add` commands.
- Preserve the split between provider-neutral worktree/merge/state code and Claude-specific child
  launch, trust, hook, and resume code.
- Runtime state belongs to `cc-state`; do not edit `cc-state.db` or generated ledgers directly.
- Keep installer changes idempotent, preserve unrelated user configuration, and back up a file only
  immediately before a real write.
- After changes, run `bash test.sh`. Treat shell diagnostics as failures even if the suite's final
  counter says zero failures.
- Changes to installed rules or hooks take effect only after `install.sh` is rerun and a new agent
  session starts.
- This file is the single source of the repository's own rules; the root `CLAUDE.md` is a thin
  pointer that imports it, so a Claude session and a Codex session read the same thing. Put repo
  guidance here, never in the pointer.
