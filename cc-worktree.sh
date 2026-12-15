#!/usr/bin/env bash
# Shared by the Bash dispatcher and the zsh worktree commands.
set -eu -o pipefail
cmd=$1
root=$2
profile="$root/.git/info/cc-stack-sparse"

default_dir() {
  if [[ ! -d "$root/.claude" ]] || grep -qxF '/.worktrees/' "$root/.gitignore" 2>/dev/null; then
    printf '%s\n' "$root/.worktrees"
  else
    printf '%s\n' "$root/.claude/worktrees"
  fi
}

# A live registration wins over a newly selected default. A failed initial
# checkout with a zero HEAD is never a valid target for an old-line cleanup.
resolve() {
  local name="$1" entry wt="" found=""
  case "/$name/" in *//*|*/../*|*/./*) echo "Invalid worktree name" >&2; return 2 ;; esac
  git -C "$root" worktree list --porcelain -z | {
    while IFS= read -r -d '' entry; do
      case "$entry" in
        "worktree "*) wt="${entry#worktree }" ;;
        "HEAD "*[1-9a-f]*)
          [[ "$wt" == "$root/.worktrees/$name" || "$wt" == "$root/.claude/worktrees/$name" ]] || continue
          if [[ -n "$found" ]]; then
            echo "Ambiguous worktree name $name in both layouts" >&2
            return 1
          fi
          found="$wt" ;;
      esac
    done
    printf '%s\n' "${found:-$(default_dir)/$name}"
  }
}

# The primary profile can change while a sparse task is still live.
# Only seed a verified full checkout, including on resume.
can_seed() {
  local rules
  [[ ! -e "$profile" && ! -L "$profile" ]] || return 1
  rules="$(git -C "$1" rev-parse --path-format=absolute --git-path info/sparse-checkout)" || return 1
  [[ -n "$rules" && ! -e "$rules" && ! -L "$rules" ]]
}

add_worktree() {
  local dest=$1 branch=$2 base=$3
  local -a args=()
  if [[ -n "${CC_WT_PREPARE:-}" && ( "$CC_WT_PREPARE" != /* || ! -x "$CC_WT_PREPARE" || ! -f "$CC_WT_PREPARE" ) ]]; then
    echo "CC_WT_PREPARE must name an absolute executable file" >&2
    return 1
  fi
  if [[ -e "$profile" || -L "$profile" ]]; then
    if [[ ! -f "$profile" || -L "$profile" || ! -r "$profile" ]] ||
       ! grep -Eq '^[^!#[:space:]]' "$profile"; then
      echo "Invalid worktree sparse profile $profile" >&2
      return 1
    fi
    args+=(--no-checkout)
  fi
  if git -C "$root" show-ref --verify --quiet "refs/heads/$branch"; then
    args+=("$dest" "$branch")
  else
    args+=("$dest" -b "$branch" "$base")
  fi
  git -C "$root" worktree add "${args[@]}"
  if [[ "${args[0]}" == --no-checkout ]]; then
    git -C "$dest" sparse-checkout set --no-cone --stdin < "$profile"
    git -C "$dest" read-tree -mu HEAD
    echo "Sparse checkout ready at $dest"
  fi
  if [[ -n "${CC_WT_PREPARE:-}" ]]; then
    "$CC_WT_PREPARE" "$dest"
  fi
}

case "$cmd" in
  dir) default_dir ;;
  can-seed) can_seed "$3" ;;
  resolve) resolve "$3" ;;
  add) add_worktree "$3" "$4" "$5" ;;
  *) exit 2 ;;
esac
