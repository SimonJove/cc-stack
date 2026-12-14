#!/usr/bin/env bash
# cc-stack installer — one script, two modes; idempotent, backs up, interactive.
#
#   A) Remote one-liner (recommended):
#        curl -fsSL https://raw.githubusercontent.com/SimonJove/cc-stack/main/install.sh | bash
#      It auto git-clones into the target dir (default ~/.config/cc-stack) and installs.
#
#   B) Local (clone anywhere, e.g. ~/Desktop/cc-stack):
#        git clone https://github.com/SimonJove/cc-stack.git ~/Desktop/cc-stack && cd ~/Desktop/cc-stack && ./install.sh
#      Guides you interactively, installs the files into the target dir (default ~/.config/cc-stack), then configures the environment.
#
#   Options / env vars:
#     --dir <path> | CC_STACK_DIR    install target dir (default ~/.config/cc-stack)
#     --repo <url> | CC_STACK_REPO   git repo URL for remote mode
#     --yes                          non-interactive, take all defaults
#     --dry-run                      report only, change nothing
#     --cmux                         hint about recommended cmux.json settings
set -u

say(){ printf '%s\n' "$*"; }

DEFAULT_REPO="https://github.com/SimonJove/cc-stack.git"
DEFAULT_DEST="$HOME/.config/cc-stack"

# A value-taking flag given no value used to HANG the installer: bash's `shift 2` with $# < 2
# returns 1 without shifting, and this script sets only -u (no -e), so $# stayed 1 forever.
# Taking "${2:-}" silently would be worse than stopping — `--dir` with no path would install into
# the default dir, i.e. somewhere the caller did not ask for. Fail loudly instead.
need(){ [ "$1" -ge 2 ] || { say "✗ $2 needs $3"; exit 2; }; }
DEST=""; REPO=""; YES=""; DRY=""; CMUX=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dir) need $# --dir "a path (e.g. --dir ~/.config/cc-stack)"; DEST="$2"; shift 2;;
    --repo) need $# --repo "a URL (e.g. --repo $DEFAULT_REPO)"; REPO="$2"; shift 2;;
    --yes|-y) YES=1; shift;;
    --dry-run) DRY=1; shift;;
    --cmux) CMUX=1; shift;;
    *) shift;;
  esac
done
DEST="${DEST:-${CC_STACK_DIR:-}}"
REPO="${REPO:-${CC_STACK_REPO:-$DEFAULT_REPO}}"
ts="$(date +%Y%m%d-%H%M%S)"

tilde(){ case "$1" in "$HOME"/*) printf '~%s' "${1#$HOME}";; *) printf '%s' "$1";; esac; }
# Interactive input (reads from /dev/tty even when stdin is a pipe, e.g. curl|bash); --yes or no tty → take default
ask(){ local __v="$1" __p="$2" __d="$3" __a=""
  if [ -z "$YES" ] && [ -e /dev/tty ]; then printf '%s [%s]: ' "$__p" "$__d" >/dev/tty; IFS= read -r __a </dev/tty || __a=""; fi
  [ -n "$__a" ] || __a="$__d"; printf -v "$__v" '%s' "$__a"; }
confirm(){ local __p="$1" __d="${2:-y}" __a=""
  [ -n "$YES" ] && return 0
  if [ -e /dev/tty ]; then printf '%s [%s]: ' "$__p" "$([ "$__d" = y ] && echo Y/n || echo y/N)" >/dev/tty; IFS= read -r __a </dev/tty || __a=""; fi
  __a="${__a:-$__d}"; case "$__a" in [yY]*) return 0;; *) return 1;; esac; }
bak(){ [ -f "$1" ] || return 0; [ -n "$DRY" ] && { say "  [dry-run] back up $(tilde "$1")"; return 0; }; cp -p "$1" "$1.bak.$ts" && say "  backed up → $(tilde "$1").bak.$ts"; }

# ── Decide source: local (cc-stack files next to this script) or remote (piped via curl, needs downloading) ──
SELF="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd -P || true)"
LOCAL_SRC=""
[ -n "$SELF" ] && [ -f "$SELF/worktree.zsh" ] && [ -f "$SELF/cc-dispatch.sh" ] && LOCAL_SRC="$SELF"

say "╭─ cc-stack installer ${DRY:+ [DRY-RUN]}"
say "│  source: $([ -n "$LOCAL_SRC" ] && echo "local $(tilde "$LOCAL_SRC")" || echo "remote git clone")"

# ── Target dir ──
if [ -z "$DEST" ]; then
  if [ -n "$LOCAL_SRC" ] && [ "$LOCAL_SRC" = "$DEFAULT_DEST" ]; then DEST="$DEFAULT_DEST"
  else ask DEST "│  install into which directory?" "$DEFAULT_DEST"; fi
fi
DEST="${DEST/#\~/$HOME}"
say "│  target: $(tilde "$DEST")"
say "╰─"

# ── Obtain the source into a staging area (remote: clone; local: use LOCAL_SRC) ──
TMP=""; SRC=""
cleanup(){ [ -n "$TMP" ] && rm -rf "$TMP" 2>/dev/null || true; }
trap cleanup EXIT
if [ -n "$LOCAL_SRC" ]; then
  SRC="$LOCAL_SRC"
else
  case "$REPO" in *CHANGE-ME*)
    if [ -e /dev/tty ] && [ -z "$YES" ]; then ask REPO "remote mode needs a git repo URL" ""; fi
    ;; esac
  case "$REPO" in ""|*CHANGE-ME*) say "✗ no repo URL. Use --repo <url> or CC_STACK_REPO=<url>, or edit DEFAULT_REPO at the top of this script."; exit 1;; esac
  command -v git >/dev/null 2>&1 || { say "✗ git is required for remote download"; exit 1; }
  say "▸ download: git clone $REPO"
  if [ -n "$DRY" ]; then say "  [dry-run] skip clone"; SRC="$LOCAL_SRC"
  else TMP="$(mktemp -d)"; git clone --depth 1 "$REPO" "$TMP/cc-stack" >/dev/null 2>&1 || { say "✗ git clone failed: $REPO"; exit 1; }; SRC="$TMP/cc-stack"; fi
fi

# ── Install (copy source into DEST, excluding .git / backups / runtime-generated files) ──
say "▸ install files → $(tilde "$DEST")"
if [ -n "$SRC" ] && [ "$SRC" != "$DEST" ]; then
  if [ -d "$DEST" ] && [ -n "$(ls -A "$DEST" 2>/dev/null)" ]; then
    confirm "  target already exists, overwrite (changed files are backed up first)?" y || { say "  cancelled."; exit 1; }
  fi
  if [ -n "$DRY" ]; then say "  [dry-run] copy $(tilde "$SRC")/* → $(tilde "$DEST")/ (excluding .git/*.bak/generated)"
  else
    mkdir -p "$DEST"
    # `! -name .git` is not redundant with `! -path ./.git/*`: in a LINKED WORKTREE .git is a FILE
    # (`gitdir: …/.git/worktrees/<name>`), which the path filter does not catch. Copying it made the
    # install dir look to git like a worktree of the SOURCE repo — `git -C <dest> rev-parse` then
    # answered with the source's git dir, and everything keyed off that (step 4b wrote a hook into
    # the source repo; a gwt-* run from the install dir would have operated on it too). Caught
    # 2026-08-16 by the commit-gate migration, whose own test run leaked a hook this way.
    ( cd "$SRC" && find . -type f ! -path './.git/*' ! -name '.git' ! -name '*.bak.*' \
        ! -name 'worktree-tasks.tsv' ! -name 'worktree-tasks-archive.tsv' ! -name 'worktree-status.tsv' \
        ! -name 'opened-tabs.tsv' ! -name 'cc-failures.log' ! -name '.DS_Store' \
        ! -name 'cc-state.db' ! -name 'cc-state.db-wal' ! -name 'cc-state.db-shm' \
        ! -name '*.migrated.*' -print0 ) \
      | while IFS= read -r -d '' f; do mkdir -p "$DEST/$(dirname "$f")"; cp -p "$SRC/$f" "$DEST/$f"; done
    say "  ✓ installed"
    say "    state: the four *.tsv ledgers become one sqlite library (cc-state.db) on first"
    say "           use; the old files are kept as <name>.migrated.<ts>, never deleted."
  fi
else
  say "  ✓ source is the target, configuring in place"
fi

CC="$DEST"; CCT="$(tilde "$CC")"

# Retired artifacts: a copy-based install never deletes what a previous version shipped, so a
# retired PreToolUse gate would sit in the install dir forever, unregistered but present (and
# confusing). Their registrations are swept in step 4; the files go here.
#   block-unsafe-close.sh    — tab-close text gate, retired 2026-08-16 (ledgers + sanctioned paths)
#   block-worktree-commit.sh — commit text gate, retired 2026-08-16; replaced by hooks/git-pre-commit.sh,
#                              which git itself runs at commit time (step 4b)
for retired in block-unsafe-close.sh block-worktree-commit.sh; do
  [ -f "$CC/hooks/$retired" ] || continue
  if [ -n "$DRY" ]; then say "  [dry-run] remove retired hooks/$retired"
  else rm -f "$CC/hooks/$retired" && say "  ✓ removed retired hooks/$retired (PreToolUse text gate, retired 2026-08-16)"; fi
done

# ── 1. Executable bits ──
say "▸ 1. executable bits"
[ -n "$DRY" ] || chmod +x "$CC"/*.sh "$CC/cc-claude" "$CC/cc-state" "$CC/gwt-done" "$CC"/hooks/*.sh 2>/dev/null || true
say "  ✓"

# ── 2. Dependency check ──
say "▸ 2. dependency check"
miss=""; for c in git python3 zsh shasum column; do command -v "$c" >/dev/null 2>&1 || miss="$miss $c"; done
ext=""; for c in cmux claude; do command -v "$c" >/dev/null 2>&1 || ext="$ext $c"; done
[ -z "$miss" ] && say "  ✓ base deps present" || say "  ✗ missing: $miss"
[ -z "$ext" ] && say "  ✓ cmux / claude present" || say "  ⚠ not found: $ext (fine on remote/no-GUI machines, scripts will no-op)"

# ── 3. zsh loading ──
say "▸ 3. zsh auto-source"
RC="$HOME/.zshrc"
# Idempotence judges the line for THIS target only, in either spelling we ever write it. The old
# check also accepted the bare substring "cc-stack/worktree.zsh", so an .zshrc left over from an
# install into a DIFFERENT directory satisfied it and the new location was never sourced at all —
# while the README advertises --dir <anywhere>.
if [ -f "$RC" ] && { grep -qF "$CCT/worktree.zsh" "$RC" 2>/dev/null || grep -qF "$CC/worktree.zsh" "$RC" 2>/dev/null; }; then
  say "  ✓ already sourcing $CCT, skipping"
else
  OTHERS=""
  [ -f "$RC" ] && OTHERS="$(grep -F '/worktree.zsh' "$RC" 2>/dev/null | grep -vF "$CCT/worktree.zsh" | grep -vF "$CC/worktree.zsh")"
  # Old lines are KEPT: a second copy can be deliberate, and pruning someone's .zshrc is not the
  # installer's call. But never silently — ours is appended last, so this target is the one that wins.
  if [ -n "$OTHERS" ]; then
    say "  ⚠ $(tilde "$RC") already sources another cc-stack copy:"
    printf '%s\n' "$OTHERS" | sed 's/^/      /'
    say "    kept as-is; this install is appended after it, so $CCT wins. Delete the old line by hand if you meant to move."
  fi
  bak "$RC"
  if [ -z "$DRY" ]; then { printf '\n# cc-stack: cmux + git worktree dev stack\nfor f in %s/worktree.zsh %s/aliases.zsh; do\n  [ -r "$f" ] && source "$f"\ndone\n' "$CCT" "$CCT"; } >> "$RC"; fi
  say "  ✓ added to $(tilde "$RC")"
fi

# ── 4. Claude Code hooks ──
say "▸ 4. Claude Code hooks (settings.json)"
SET="$HOME/.claude/settings.json"; mkdir -p "$HOME/.claude"
SET_NEW=""
[ -f "$SET" ] || { [ -n "$DRY" ] || echo '{}' > "$SET"; SET_NEW=1; say "  (created settings.json)"; }
# No `bak` here any more. Steps 4/5/6 each already compute whether the content changes at all;
# the backup now happens inside that python, right before the write. README's "backs up before
# changing anything" still holds — a no-op re-run of a deliberately re-runnable installer just
# stops growing one more generation of *.bak.<ts> every time.
CC_SET="$SET" CC_HOOK="$CCT/cc-hooks.sh worktree" CC_STAT="$CCT/cc-hooks.sh status" \
CC_TS="$ts" CC_CREATED="$SET_NEW" \
CC_DRY="$DRY" python3 - <<'PY'
import json,os,shutil,sys,tempfile
p=os.environ["CC_SET"];hook=os.environ["CC_HOOK"];stat=os.environ["CC_STAT"];dry=os.environ.get("CC_DRY","")
TS=os.environ.get("CC_TS","");HM=os.environ.get("HOME","");created=os.environ.get("CC_CREATED","")
def tilde(q): return "~"+q[len(HM):] if HM and q.startswith(HM+"/") else q
def bak(q):                        # call only once the write is decided; a file this run created itself has no prior state
    if created or not os.path.exists(q): return
    if dry: print("  [dry-run] back up "+tilde(q)); return
    b=q+".bak."+TS
    try: shutil.copy2(q,b); print("  backed up → "+tilde(b))
    except Exception as e: print("  ⚠ backup failed ("+str(e)+"), changing anyway")
try: d=json.load(open(p,encoding="utf-8"))
except Exception: d={}
if not isinstance(d,dict): d={}
hk=d.setdefault("hooks",{})
def has(ev,cmd):
    for g in hk.get(ev,[]) or []:
        for h in (g.get("hooks") or []):
            if h.get("command")==cmd: return True
    return False
added=[]
if not has("PostToolUse",hook): hk.setdefault("PostToolUse",[]).append({"matcher":"Bash|EnterWorktree","hooks":[{"type":"command","command":hook}]}); added.append("PostToolUse")
# cc-hooks.sh status: sub-task agent state (working/idle/blocked) for gwt-status's STATUS column.
# Lifecycle events, not tool events → no matcher key.
for ev in ("UserPromptSubmit","Stop","Notification"):
    if not has(ev,stat): hk.setdefault(ev,[]).append({"hooks":[{"type":"command","command":stat}]}); added.append(ev)
# NOTHING is registered on PreToolUse any more. Both text-parsing gates that used to live there
# were retired on 2026-08-16 and are swept below:
#   block-unsafe-close.sh    — tab-close gate; the close policy now lives in the two ledgers + the
#                              sanctioned `cc-dispatch.sh close` path + the CLAUDE.md rules.
#   block-worktree-commit.sh — commit gate; it now runs where git itself runs it, as the repo's
#                              pre-commit hook (step 4b). A PreToolUse hook could only ever guess
#                              the commit's target out of the command TEXT, and on 2026-08-16 it
#                              guessed wrong in both directions on one day — blocking briefs that
#                              merely quoted `git … commit`, waving through a real
#                              `git -C "$W" commit` whose directory hid inside a variable.
# Migration: strip stale hook commands from older layouts, wherever they appear — cc-notify.sh
# (long gone), cc-worktree-cmux-hook.sh / cc-status-hook.sh (absorbed into cc-hooks.sh by the
# cc-* consolidation), and the two retired gates, each matched on the BARE file name so every
# registration goes: the repo copy, and the pre-repo ~/.claude/hooks/ one. Only matching commands
# are removed; every other hook is left untouched (the registrations above share these events and
# must survive the sweep — and no surviving registration contains either bare name, so the sweep
# cannot bite the live stack).
STALE=("cc-notify","cc-worktree-cmux-hook.sh","cc-status-hook.sh","block-worktree-commit.sh","block-unsafe-close.sh")
removed=[]
for ev in list(hk.keys()):
    groups=hk.get(ev,[]) or []
    if not groups: continue
    new_groups=[]; changed=False
    for g in groups:
        hs=g.get("hooks") or []
        keep=[h for h in hs if not any(s in (h.get("command","") or "") for s in STALE)]
        if len(keep)!=len(hs): changed=True
        if keep: gg=dict(g); gg["hooks"]=keep; new_groups.append(gg)
    if changed:
        removed.append(ev)
        if new_groups: hk[ev]=new_groups
        else: hk.pop(ev,None)            # event emptied → drop the key, keep settings.json tidy
if not added and not removed: print("  ✓ already in place (all hooks present, nothing stale)"); sys.exit(0)
bak(p)
if dry:
    msg=[]
    if added: msg.append("would add: "+", ".join(added))
    if removed: msg.append("would remove stale hooks on: "+", ".join(removed))
    print("  [dry-run] "+"; ".join(msg)); sys.exit(0)
fd,tmp=tempfile.mkstemp(dir=os.path.dirname(p),prefix=".settings.cc.")
with os.fdopen(fd,"w",encoding="utf-8") as f: json.dump(d,f,ensure_ascii=False,indent=2)
os.replace(tmp,p)
msg=[]
if added: msg.append("added: "+", ".join(added))
if removed: msg.append("removed stale hooks on: "+", ".join(removed))
print("  ✓ "+"; ".join(msg))
PY

# ── 4b. Commit gate (git's own pre-commit hook) ──
# Every OTHER repo gets the gate the moment cc-stack opens a tab for a worktree in it
# (cc-dispatch.sh surface / workspace mount it). What this step covers is the INSTALL DIR, so
# cc-stack's own sub-tasks are gated without waiting for the first dispatch.
# .git/hooks is shared by every linked worktree, so this is once per repo, and re-running is a
# no-op. A repo with core.hooksPath, or with a pre-commit that is not ours, is reported and left
# to the human — the mount logic never overwrites someone else's hook.
#
# ONLY $DEST, deliberately — never the clone the installer happened to be run from. That version
# lasted one test run: `bash test.sh` from a cc-stack WORKTREE runs install.sh with --dir <tmp>,
# and the source-clone arm resolved the worktree to its parent repo and mounted a hook in the
# live cc-stack checkout that nobody asked for. An installer writes into the directory it was
# given; a repo it merely read files from is not a target. A dev clone gets the gate at its first
# dispatch anyway, exactly like every other repo.
say "▸ 4b. commit gate (git pre-commit)"
if [ -n "$DRY" ]; then
  say "  [dry-run] would mount $CCT/hooks/git-pre-commit.sh as $CCT/.git/hooks/pre-commit (if the install dir is a repo)"
elif ! git -C "$CC" rev-parse --git-dir >/dev/null 2>&1; then
  say "  – $CCT is not a git repo, nothing to gate here (every repo cc-stack dispatches into still gets it)"
else
  out="$(bash "$CC/cc-dispatch.sh" commit-gate mount "$CC" 2>&1)"; rc=$?
  if [ -n "$out" ]; then printf '%s\n' "$out" | sed 's/^  ↳ commit gate: /  ✓ /'
  elif [ "$rc" = 0 ]; then say "  ✓ already mounted on $CCT"; fi
  [ "$rc" = 0 ] || say "  ⚠ not mounted on $CCT (see above) — every other repo is still gated at dispatch time"
  say "  note: --no-verify bypasses this by design; the gate stops a slip, it is not a security boundary"
fi

# ── 4c. Antigravity CLI hooks (~/.gemini/config/hooks.json) ──
# Drives gwt-status's STATUS column (working/idle) for sub-tasks launched with `gwt-provider agy`.
# Top-level key `"cc-stack-status"` is merged in idempotently without disturbing any other hook.
say "▸ 4c. Antigravity hooks (~/.gemini/config/hooks.json)"
AGY_HK="$HOME/.gemini/config/hooks.json"
CC_AGY_HK="$AGY_HK" CC_AGY_STAT="$CCT/cc-hooks.sh agy-status" \
CC_TS="$ts" CC_DRY="$DRY" python3 - <<'PY'
import json,os,shutil,sys,tempfile
p=os.environ["CC_AGY_HK"];cmd=os.environ["CC_AGY_STAT"];dry=os.environ.get("CC_DRY","")
TS=os.environ.get("CC_TS","");HM=os.environ.get("HOME","")
def tilde(q): return "~"+q[len(HM):] if HM and q.startswith(HM+"/") else q
def bak(q):
    if not os.path.exists(q): return
    if dry: print("  [dry-run] back up "+tilde(q)); return
    b=q+".bak."+TS
    try: shutil.copy2(q,b); print("  backed up → "+tilde(b))
    except Exception as e: print("  ⚠ backup failed ("+str(e)+"), changing anyway")
existed=os.path.exists(p)
try: d=json.load(open(p,encoding="utf-8")) if existed else {}
except Exception: d={}
if not isinstance(d,dict): d={}
want={
    "PreInvocation":[{"type":"command","command":cmd}],
    "Stop":[{"type":"command","command":cmd}],
}
if d.get("cc-stack-status")==want:
    print("  ✓ already in place")
    sys.exit(0)
if existed: bak(p)
if dry:
    print("  [dry-run] would register cc-stack-status (PreInvocation, Stop) in "+tilde(p))
    sys.exit(0)
d["cc-stack-status"]=want
os.makedirs(os.path.dirname(p),exist_ok=True)
fd,tmp=tempfile.mkstemp(dir=os.path.dirname(p),prefix=".hooks.cc.")
with os.fdopen(fd,"w",encoding="utf-8") as f: json.dump(d,f,ensure_ascii=False,indent=2)
os.replace(tmp,p)
print("  ✓ registered cc-stack-status (PreInvocation, Stop) in "+tilde(p))
PY

# ── 5. Global agent rules (one managed block per agent's global instructions file) ──
# ONE mechanism, ONE table. Every agent whose global instructions cc-stack manages gets the same
# semantics: replace our own block in place, keep everything the user wrote around it, and back up
# only once we know the block really changes. Adding an agent is a ROW here, never a second copy of
# the python — the first copy (Codex, 2026-08-27) was 26 lines differing in 5, and had already
# dropped the comment explaining WHY bak() fires late. Rows are "<target>|<rules source>".
say "▸ 5. global agent rules"
for _row in \
  "$HOME/.claude/CLAUDE.md|$CC/claude-rules.md" \
  "$HOME/.codex/AGENTS.md|$CC/codex-rules.md"
do
  _tgt="${_row%%|*}"; _src="${_row#*|}"
  say "  • $(tilde "$_tgt")"
  if [ ! -f "$_src" ]; then say "    ✗ $(basename "$_src") missing, skipping"; continue; fi
  mkdir -p "$(dirname "$_tgt")"
  CC_CMD="$_tgt" CC_RULES="$_src" CC_TS="$ts" CC_DRY="$DRY" python3 - <<'PY'
import os,shutil,sys,re,tempfile
cmd=os.environ["CC_CMD"];rules=os.environ["CC_RULES"];dry=os.environ.get("CC_DRY","")
TS=os.environ.get("CC_TS","");HM=os.environ.get("HOME","")
def tilde(q): return "~"+q[len(HM):] if HM and q.startswith(HM+"/") else q
def bak(q):                        # backup happens only once we know the managed block really changes
    if not os.path.exists(q): return
    if dry: print("    [dry-run] back up "+tilde(q)); return
    b=q+".bak."+TS
    try: shutil.copy2(q,b); print("    backed up → "+tilde(b))
    except Exception as e: print("    ⚠ backup failed ("+str(e)+"), changing anyway")
# The marker names ~/.config/cc-stack/<rules file> even when --dir installed elsewhere, ON PURPOSE:
# it is the KEY this block is found by on the next run. Deriving it from the real install dir would
# stop matching the block already sitting in a user's file, and the update would append a SECOND
# copy instead of replacing the first. Basename only, so one line serves every row of the table.
B="<!-- cc-stack:begin (managed by install.sh; content comes from ~/.config/cc-stack/"+os.path.basename(rules)+", don't edit this block by hand) -->"
E="<!-- cc-stack:end -->"
body=open(rules,encoding="utf-8").read().rstrip("\n"); block=B+"\n"+body+"\n"+E+"\n"
try: cur=open(cmd,encoding="utf-8").read()
except Exception: cur=""
if B in cur and E in cur: new=re.sub(re.escape(B)+r".*?"+re.escape(E)+r"\n?",block,cur,count=1,flags=re.S); act="updated managed block"
elif cur.strip(): new=cur.rstrip("\n")+"\n\n"+block; act="appended managed block (kept existing content)"
else: new=block; act="created "+os.path.basename(cmd)
if new==cur: print("    ✓ already up to date"); sys.exit(0)
bak(cmd)
if dry: print("    [dry-run]",act); sys.exit(0)
fd,tmp=tempfile.mkstemp(dir=os.path.dirname(cmd) or ".",prefix="."+os.path.basename(cmd)+".cc.")
with os.fdopen(fd,"w",encoding="utf-8") as f: f.write(new)
os.replace(tmp,cmd); print("    ✓",act)
PY
done

# ── 6. cmux.json (optional, --cmux) ──
say "▸ 6. cmux.json (workflow config)"
if [ -z "$CMUX" ]; then
  say "  skipped (re-run with --cmux to deep-merge the workflow cmux.json — minimalMode, workspace/tab nav keys, etc.)"
elif [ ! -f "$CC/config/cmux.json" ]; then
  say "  ✗ config/cmux.json missing, skipping"
else
  CMUXDST="$HOME/.config/cmux/cmux.json"; mkdir -p "$HOME/.config/cmux"
  CC_SRC="$CC/config/cmux.json" CC_DST="$CMUXDST" CC_TS="$ts" CC_DRY="$DRY" python3 - <<'PY'
import json,os,shutil,sys,tempfile
src=os.environ["CC_SRC"];dst=os.environ["CC_DST"];dry=os.environ.get("CC_DRY","")
TS=os.environ.get("CC_TS","");HM=os.environ.get("HOME","")
def tilde(q): return "~"+q[len(HM):] if HM and q.startswith(HM+"/") else q
def bak(q):                        # backup happens only once the deep-merge really changes something
    if not os.path.exists(q): return
    if dry: print("  [dry-run] back up "+tilde(q)); return
    b=q+".bak."+TS
    try: shutil.copy2(q,b); print("  backed up → "+tilde(b))
    except Exception as e: print("  ⚠ backup failed ("+str(e)+"), changing anyway")
def load(p):
    try:
        with open(p,encoding="utf-8") as f: return json.load(f)
    except Exception: return {}
def merge(a,b):  # deep-merge b into a (b wins on leaves); returns merged copy
    out=dict(a)
    for k,v in b.items():
        if isinstance(v,dict) and isinstance(out.get(k),dict): out[k]=merge(out[k],v)
        else: out[k]=v
    return out
cur=load(dst); add=load(src)
new=merge(cur,add)
if new==cur: print("  ✓ already up to date"); sys.exit(0)
bak(dst)
if dry: print("  [dry-run] would deep-merge workflow cmux.json (yours would be backed up first)"); sys.exit(0)
fd,tmp=tempfile.mkstemp(dir=os.path.dirname(dst),prefix=".cmux.cc.")
with os.fdopen(fd,"w",encoding="utf-8") as f: json.dump(new,f,ensure_ascii=False,indent=2)
os.replace(tmp,dst); print("  ✓ merged workflow settings into cmux.json (restart cmux, or run: cmux reload-config)")
PY
fi

say ""
say "✅ install complete: $(tilde "$DEST")"
say "   • new terminals load gwt-* automatically; for the current one: source $CCT/worktree.zsh"
say "   • hooks and the global agent rules take effect in NEWLY started agent sessions"
say "   • self-test: gwt-test    cheatsheet: gwt-help"
