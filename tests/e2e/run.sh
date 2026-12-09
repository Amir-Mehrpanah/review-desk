#!/usr/bin/env bash
# Browser check of the whole page against a throwaway data directory, in sections.
#   tests/e2e/run.sh PROJECT [chromium|firefox] [BROWSER_EXECUTABLE] [--only SECTION[,SECTION...]] [--shards N]
#   tests/e2e/run.sh --help        this text and the sections, with what each checks
# PROJECT is "paper" (the example in review-desk.json, built here with the TeX on PATH),
# or one of your own projects in review-desk.local.json: it reuses var/build/<project> from
# an earlier `review-desk publish <project>`, and its checks' places (the PLAN object
# below, with that project's node names, files, lines and pages) come from
# tests/e2e/local/<project>.json, which git ignores.
# Needs Node 18+ and playwright-core:  (cd var/tools && npm install playwright-core)
# The real data directory is not touched, nor (for the example) the real build directory.
#
# The project is published once; run.mjs then runs each section in a fresh desk: the throwaway
# directories put back as they were after the publish (a snapshot, <run>/<tag>.pristine), a
# server of its own and a new browser context. A section makes what it needs itself, so
#   --only SECTION[,SECTION...]   runs just those sections (in the order of run.mjs), e.g.
#                                 tests/e2e/run.sh paper chromium EXE --only compile,commit
#   --shards N                    runs the sections in N processes at once, each with its own
#                                 throwaway copy (its own clone, publish and servers): about N times faster
# Each run has a directory of its own, var/e2e/PROJECT-BROWSER.XXXXXX (mktemp): its clones, data,
# builds, warm TeX servers and logs, and its servers bind ports the system picks, so runs started
# at the same time do not touch each other. A run that passes removes its directory; one that
# fails keeps it and prints where it is (E2E_KEEP=1 keeps it always).
# The page runs with short timings (run.mjs TIMING: URL parameters of the page); the section
# "defaults" checks the page at its real ones.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
POS=(); ONLY=""; SHARDS=1
while [ $# -gt 0 ]; do
  case "$1" in
    --only) ONLY="$2"; shift 2 ;;
    --only=*) ONLY="${1#--only=}"; shift ;;
    --shards) SHARDS="$2"; shift 2 ;;
    --shards=*) SHARDS="${1#--shards=}"; shift ;;
    -h|--help) sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; echo; echo 'Sections:'
               node "$ROOT/tests/e2e/run.mjs" --list | sed 's/^/  /'; exit 0 ;;
    *) POS+=("$1"); shift ;;
  esac
done
PROJECT="${POS[0]:-paper}"; BROWSER="${POS[1]:-chromium}"; EXE="${POS[2]:-}"
[[ "$SHARDS" =~ ^[1-9][0-9]*$ ]] || { echo "run.sh: --shards takes a number, not $SHARDS" >&2; exit 2; }
# Screenshots of the example go into the repository; screenshots of your own
# project go to docs/screenshots/private/, which git ignores.
SHOTS="$ROOT/docs/screenshots"; [ "$PROJECT" = paper ] || SHOTS="$SHOTS/private"
if [ "$PROJECT" = paper ]; then
  CFG="$ROOT/review-desk.json"
else
  CFG="$ROOT/review-desk.local.json"; LOCAL="$ROOT/tests/e2e/local/$PROJECT.json"
  [ -f "$LOCAL" ] || { echo "run.sh: no $LOCAL (the PLAN object for project $PROJECT)" >&2; exit 2; }
fi
mkdir -p "$SHOTS"
if [ "$PROJECT" != paper ]; then
  PLAN="$(cat "$LOCAL")"
else
  PLAN='{"nodeFilter":"Details","node":"02-method-details","nodeFile":"sections/method.tex","nodePage":2,"hitl":"intro-formula","hitlFile":"sections/intro.tex","hitlLine":6,"hitlEnd":7,"hitlPage":1,"hitlBase":"9818a93","approve":"method-approve","revise":"intro-review","clickLine":9,"clickPage":1,"otherFile":"main.tex","goal":{"node":"03-related-attribution","status":"angles-proposed","planStatus":"trial","title":"Attribution methods","takeaway":"Attribution methods do not always point to the features a model uses.","gutterNode":"02-method"},"paragraph":{"node":"03-related-attribution","file":"sections/related.tex","line":9,"end":10,"page":2,"unplaced":"03-related-remark"},"markers":{"file":"sections/related.tex","parent":"03-related","lines":[3,12],"removed":"03-related-remark","newNode":"03-related-p1","status":"stale","title":"3 p1 -- Two older works set the scene.","node":"03-related-attribution","conflictLine":10,"emptyFile":"sections/method.tex","emptyLine":13},"placed":[{"node":"01-intro-contribution","how":"heading","file":"sections/intro.tex","line":6,"page":1},{"node":"01-intro-related","how":"inherited","file":"sections/intro.tex","line":2,"page":1,"label":"sec:intro","notice":"Inherited from 1 Introduction"}],"label":{"node":"01-intro","file":"sections/intro.tex","line":2,"key":"sec:intro","page":1,"commentFile":"sections/method.tex","commentLine":11},"select":{"page":1,"word":"introduction","lines":["This is the first","in two sentences"],"line":3},"links":{"ref":"subsection.2.1","cite":"cite.knuth84","page":2},"grounding":{"file":"sections/intro.tex","page":1,"label":"[1]","dest":"cite.knuth84","quote":"Let us change our traditional attitude","quotePage":1,"staleFile":"sections/method.tex","stalePage":2,"placed":11,"real":{"file":"sections/related.tex","page":2,"key":"zhou22"},"unchecked":{"file":"sections/related.tex","key":"knuth84","todo":"todo-example"}},"compile":true}'
fi
# The project's sources come from a throwaway clone of its repository (for the example, this
# repository, whose history holds the hitl item's base), with the working tree's LaTeX root
# copied over it: desk saves land in that clone's working tree and the browser commits there;
# the real repositories are never written. The example gets one uncommitted
# line that the browser commits.
LR="$(python3 -c 'import json, os, sys; root, cfg, name = sys.argv[1:]
p = json.load(open(cfg))["projects"][name]
print(os.path.normpath(os.path.join(root, p["latex_root"])))' "$ROOT" "$CFG" "$PROJECT")"
TOP="$(git -C "$LR" rev-parse --show-toplevel)"; PREFIX="$(git -C "$LR" rev-parse --show-prefix)"; PREFIX="${PREFIX%/}"

# prepare TAG: the throwaway directories RUN/TAG* published, and their snapshot TAG.pristine
prepare() {
  local TAG="$1"
  local DATA="$RUN/$TAG" CONF="$RUN/$TAG.json" SRC="$RUN/$TAG-src" PRISTINE="$RUN/$TAG.pristine"
  rm -rf "$DATA" "$DATA-build" "$DATA-plans" "$SRC" "$PRISTINE"; mkdir -p "$DATA"
  git clone -q "$TOP" "$SRC"
  mkdir -p "$SRC/$PREFIX"
  rsync -a --delete --exclude .git "$LR/" "$SRC/$PREFIX/"
  git -C "$SRC" config user.name "E2E Owner"; git -C "$SRC" config user.email "e2e@example.org"
  # uncommitted work in the real tree becomes one commit of the clone, so the desk's own
  # saves and the line below are the clone's only uncommitted changes
  if [ -n "$(git -C "$SRC" status --porcelain -- "$PREFIX")" ]; then
    git -C "$SRC" add -A -- "$PREFIX"; git -C "$SRC" commit -q -m "e2e: the working tree"
  fi
  if [ "$PROJECT" = paper ]; then
    printf '%% e2e: a line to commit from the desk\n' >> "$SRC/$PREFIX/main.tex"
  fi
  python3 - "$ROOT" "$CFG" "$CONF" "$DATA" "$SRC" "$PROJECT" "$PREFIX" <<'PY'
import json, os, sys
root, cfg_file, conf, data, src, project, prefix = sys.argv[1:]
cfg = json.load(open(cfg_file))
cfg["data_dir"] = data
for name, p in cfg["projects"].items():
    for key in ("latex_root", "plan_dir", "hitl", "pdf", "synctex", "writing_root"):
        if p.get(key):
            p[key] = os.path.normpath(os.path.join(root, p[key]))
    if p.get("plan_dir") and os.path.isdir(p["plan_dir"]):   # status edit: the page changes statuses; a throwaway copy
        import shutil
        copy = os.path.join(os.path.dirname(data), os.path.basename(data) + "-plans", name)
        shutil.rmtree(copy, ignore_errors=True); shutil.copytree(p["plan_dir"], copy); p["plan_dir"] = copy
    work = os.path.normpath(os.path.join(root, p["build"]["work_dir"]))
    if name == project == "paper":   # the example builds in a throwaway build directory of its own
        work = data + "-build"
    p["build"]["work_dir"] = work
    stem = os.path.splitext(p["main"])[0]
    if name == project:       # the throwaway clone (see above); the writing root too when it is in that repository
        top = p["latex_root"][:-len(prefix)].rstrip("/") if prefix else p["latex_root"]
        if p.get("writing_root") and (p["writing_root"] + "/").startswith(top + "/"):
            p["writing_root"] = src + p["writing_root"][len(top):]
        p["latex_root"] = os.path.join(src, prefix)
    if name == "paper":       # the example's hitl file in the JSON format (docs/hitl-format.md)
        p["hitl"] = os.path.join(root, "examples", "paper-hitl.json")
    if name == project != "paper":   # your project: reuse the last SyncTeX build instead of running TeX again
        p["pdf"] = os.path.join(work, "src", stem + ".pdf")
        p["synctex"] = os.path.join(work, "src", stem + ".synctex.gz")
json.dump(cfg, open(conf, "w"), indent=1)
PY
  local RD=("$ROOT/review-desk" --config "$CONF")
  if [ "$PROJECT" = paper ]; then "${RD[@]}" publish paper; else "${RD[@]}" publish "$PROJECT" --no-build; fi
  # the snapshot each section starts from (fresh.mjs); the example's build directory is its own
  mkdir -p "$PRISTINE"
  rsync -a "$DATA/" "$PRISTINE/data/"; rsync -a "$SRC/" "$PRISTINE/src/"; cp "$CONF" "$PRISTINE/config.json"
  if [ -d "$DATA-plans" ]; then rsync -a "$DATA-plans/" "$PRISTINE/plans/"; fi
  if [ "$PROJECT" = paper ]; then rsync -a "$DATA-build/" "$PRISTINE/build/"; fi
}

# sections TAG [SHARD]: run.mjs on the prepared directories of TAG, the sections of SHARD (I/N)
sections() {
  local TAG="$1" SHARD="${2:-}"
  node "$ROOT/tests/e2e/run.mjs" --data "$RUN/$TAG" --project "$PROJECT" \
    --browser "$BROWSER" --exe "$EXE" --shots "$SHOTS" --tag "$PROJECT-$BROWSER" \
    --user "Test Reviewer" --plan "$PLAN" --source "$RUN/$TAG-src" --prefix "$PREFIX" \
    --config "$RUN/$TAG.json" --pristine "$RUN/$TAG.pristine" ${ONLY:+--only "$ONLY"} ${SHARD:+--shard "$SHARD"} \
    --playwright "${PLAYWRIGHT_CORE:-$ROOT/var/tools/node_modules/playwright-core}"
}

# the sections asked for exist (before any publish)
KNOWN="$(node "$ROOT/tests/e2e/run.mjs" --list | awk '{print $1}')"
for s in ${ONLY//,/ }; do
  grep -qx "$s" <<< "$KNOWN" || { echo "run.sh: no section $s (run.sh --help lists them)" >&2; exit 2; }
done

# this run's own directory (see above)
mkdir -p "$ROOT/var/e2e"
RUN="$(mktemp -d "$ROOT/var/e2e/$PROJECT-$BROWSER.XXXXXX")"
finish() {
  local code=$?
  if [ "$code" = 0 ] && [ -z "${E2E_KEEP:-}" ]; then rm -rf "$RUN"; else echo "run.sh: this run's directories are in $RUN" >&2; fi
}
trap finish EXIT

if [ "$SHARDS" = 1 ]; then
  prepare "$PROJECT-$BROWSER"
  sections "$PROJECT-$BROWSER"
  exit
fi
# N shards: each its own tag, prepared and run in the background; their output in turn
LOGS=(); PIDS=()
for i in $(seq "$SHARDS"); do
  TAG="$PROJECT-$BROWSER-$i"; LOG="$RUN/$TAG.log"
  ( prepare "$TAG" && sections "$TAG" "$i/$SHARDS" ) > "$LOG" 2>&1 & PIDS+=($!); LOGS+=("$LOG")
done
# a shard that finished ends its output with run.mjs's count line; one that did not was cut short
CRASHED=()
for k in "${!PIDS[@]}"; do
  wait "${PIDS[$k]}" || true
  tail -n 1 "${LOGS[$k]}" | grep -qE '^(all [0-9]+ checks passed|[0-9]+ check\(s\) FAILED)' || CRASHED+=("$((k + 1))")
done
for k in "${!LOGS[@]}"; do echo "== shard $((k + 1))/$SHARDS"; cat "${LOGS[$k]}"; done
OK=$(cat "${LOGS[@]}" | grep -c '^ok  ' || true); BAD=$(cat "${LOGS[@]}" | grep -c '^FAIL' || true)
if [ "${#CRASHED[@]}" = 0 ] && [ "$BAD" = 0 ]; then echo "all $((OK + BAD)) checks passed ($BROWSER, $SHARDS shards)"; exit 0; fi
[ "${#CRASHED[@]}" = 0 ] || echo "shard(s) ${CRASHED[*]} of $SHARDS did not finish: their sections after the failure did not run (see the output above)"
echo "$BAD check(s) FAILED ($BROWSER, $SHARDS shards)"; exit 1
