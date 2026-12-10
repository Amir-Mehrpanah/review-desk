#!/bin/sh
# The Claude skills the desk's agents use, bundled with the desk.
#   skills/sync.sh           copy them from ~/.claude/skills into this folder
#   skills/sync.sh install   copy this folder's skills into ~/.claude/skills
# The list is derived, not kept by hand: orchestrator and relay (the workflows and their rule delivery), plus every
# installed skill whose name the desk's code or the workflow engine's code names.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
desk=$(dirname "$here")
live=${CLAUDE_SKILLS:-$HOME/.claude/skills}
case "${1:-pull}" in
  pull)    src=$live; dst=$here ;;
  install) src=$here; dst=$live ;;
  *) echo "usage: $0 [pull|install]" >&2; exit 2 ;;
esac
names="orchestrator relay"
for d in "$src"/*/; do
  n=$(basename "$d")
  case " $names " in *" $n "*) continue ;; esac
  [ -f "$d/SKILL.md" ] || continue
  if grep -rqw --include='*.py' --include='*.js' -e "$n" "$desk/reviewdesk" "$src/orchestrator/workflows/src" 2>/dev/null; then
    names="$names $n"
  fi
done
mkdir -p "$dst"
for n in $names; do
  rsync -a --delete --exclude __pycache__ --exclude '*.pyc' --exclude node_modules "$src/$n/" "$dst/$n/"
done
echo "copied $names from $src to $dst"
