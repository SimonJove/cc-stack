# cc-stack repository guidance

The rules for developing **this** repository live in [`AGENTS.md`](AGENTS.md), one file for every
agent that works here — Claude Code reads this file, Codex reads that one, and duplicating the
content is how the two halves start disagreeing (see `docs/known-issues.md`, the two-rule-sets
drift pinned by `test.sh`).

@AGENTS.md

If the import above did not resolve, read `AGENTS.md` before touching anything: it carries the
non-obvious ones — run `bash test.sh` after changes and treat shell diagnostics as failures even
when the counter says zero, never hand-edit `cc-state.db` or the generated ledgers, and keep
installer changes idempotent.
