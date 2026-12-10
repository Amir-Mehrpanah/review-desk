#!/usr/bin/env bash
# Install the verification back ends of the rigorous-math skill in user space (no root):
#   - Lean 4 through elan, and one shared Lake project that depends on a pinned Mathlib,
#     filled from the prebuilt Mathlib cache (never a from-source Mathlib build);
#   - a Python virtual environment with sympy, numpy and mpmath.
# Idempotent: every step is skipped when its result is already in place.
#
# Environment:
#   RIGOROUS_MATH_HOME  install root            (default ~/.local/share/rigorous-math)
#   MATHLIB_REV         Mathlib tag or commit   (default below; the Lean toolchain follows it)
#   MIN_FREE_GB         free disk that must remain after the install (default 12)
set -euo pipefail

ROOT="${RIGOROUS_MATH_HOME:-$HOME/.local/share/rigorous-math}"
MATHLIB_REV="${MATHLIB_REV:-v4.36.0}"
MIN_FREE_GB="${MIN_FREE_GB:-12}"
SRC_GB=1    # Mathlib and dependency sources
CACHE_GB=7  # prebuilt cache: compressed archives plus unpacked oleans, at peak
PROJECT="$ROOT/lean"
VENV="$ROOT/venv"
export PATH="$HOME/.elan/bin:$PATH"

free_gb() { df -Pk "$1" | awk 'NR==2 {printf "%d", $4/1048576}'; }
say() { printf '[setup] %s\n' "$*"; }
need_room() {  # $1 = GB this step is about to add
  local free; free=$(free_gb "$ROOT")
  if [ "$free" -lt $(( MIN_FREE_GB + $1 )) ]; then
    say "STOP: $free GB free; this step needs about $1 GB and $MIN_FREE_GB GB must stay free."
    exit 3
  fi
}

mkdir -p "$ROOT"
say "root $ROOT, free disk before: $(free_gb "$ROOT") GB"

# 1. Python environment -----------------------------------------------------------------
if [ ! -x "$VENV/bin/python" ]; then
  need_room 1
  python3 -m venv "$VENV"
fi
if ! "$VENV/bin/python" -c 'import sympy, numpy, mpmath' 2>/dev/null; then
  need_room 1
  "$VENV/bin/python" -m pip install --quiet --upgrade pip
  "$VENV/bin/python" -m pip install --quiet sympy numpy mpmath
fi

# 2. elan --------------------------------------------------------------------------------
if ! command -v elan >/dev/null 2>&1; then
  need_room 1
  curl -sSfL https://elan.lean-lang.org/elan-init.sh | sh -s -- -y --default-toolchain none --no-modify-path
fi

# 3. Shared Lake project, pinned to one Mathlib revision ------------------------------------
mkdir -p "$PROJECT/Checks"
if [ ! -f "$PROJECT/lakefile.toml" ]; then
  cat > "$PROJECT/lakefile.toml" <<EOF
name = "rigorousMath"
defaultTargets = []

[[require]]
name = "mathlib"
scope = "leanprover-community"
rev = "$MATHLIB_REV"
EOF
fi
if [ ! -f "$PROJECT/lean-toolchain" ]; then
  # The toolchain is the one Mathlib itself pins at that revision.
  curl -sSfL "https://raw.githubusercontent.com/leanprover-community/mathlib4/$MATHLIB_REV/lean-toolchain" \
    > "$PROJECT/lean-toolchain"
fi

cd "$PROJECT"
if [ ! -f lake-manifest.json ] || [ ! -d .lake/packages/mathlib ]; then
  need_room "$SRC_GB"
  # Fetch sources only; the cache is fetched in the next step, under nice.
  MATHLIB_NO_CACHE_ON_UPDATE=1 nice -n 10 lake update
fi
if [ ! -f .lake/packages/mathlib/.lake/build/lib/lean/Mathlib.olean ]; then
  need_room "$CACHE_GB"
  archives_existed=0; [ -d "$HOME/.cache/mathlib" ] && archives_existed=1
  # Watchdog: abort the download if free disk falls below MIN_FREE_GB.
  nice -n 10 lake exe cache get &
  pid=$!
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$(free_gb "$ROOT")" -lt "$MIN_FREE_GB" ]; then
      pkill -P "$pid"; kill "$pid"
      say "STOP: free disk fell below $MIN_FREE_GB GB during the cache download; aborted."
      exit 3
    fi
    sleep 5
  done
  wait "$pid"
  # The compressed archives are not needed once unpacked; remove them unless they predate us.
  [ "$archives_existed" = 0 ] && rm -rf "$HOME/.cache/mathlib"
fi

# 4. Smoke test: a file that imports Mathlib must compile without building anything ----------
cat > Checks/_smoke.lean <<'EOF'
import Mathlib
theorem rigorous_math_smoke (a b : ℝ) : 2 * a * b ≤ a ^ 2 + b ^ 2 := by nlinarith [sq_nonneg (a - b)]
EOF
nice -n 10 lake env lean Checks/_smoke.lean
say "smoke test compiled"

# 5. Record what was installed ----------------------------------------------------------------
{
  echo "lean toolchain: $(cat lean-toolchain)"
  echo "lean: $(lake env lean --version)"
  echo "mathlib rev requested: $MATHLIB_REV"
  echo "mathlib commit: $(git -C .lake/packages/mathlib rev-parse HEAD)"
  echo "python: $("$VENV/bin/python" --version 2>&1)"
  "$VENV/bin/python" -m pip freeze | grep -iE '^(sympy|numpy|mpmath)=='
} > "$ROOT/VERSIONS.txt"
cat "$ROOT/VERSIONS.txt"
say "disk: project $(du -sh "$PROJECT" | cut -f1), venv $(du -sh "$VENV" | cut -f1), elan $(du -sh "$HOME/.elan" | cut -f1)"
say "free disk after: $(free_gb "$ROOT") GB"
