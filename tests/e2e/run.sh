#!/usr/bin/env bash
# Browser check of the whole page against a throwaway data directory.
#   tests/e2e/run.sh PROJECT [chromium|firefox] [BROWSER_EXECUTABLE]
# PROJECT is "paper" (the example in review-desk.json, built here with the TeX on PATH),
# or one of your own projects in review-desk.local.json: it reuses var/build/<project> from
# an earlier `review-desk publish <project>`, and its checks' places (the PLAN object
# below, with that project's node names, files, lines and pages) come from
# tests/e2e/local/<project>.json, which git ignores.
# Needs Node 18+ and playwright-core:  (cd var/tools && npm install playwright-core)
# The real data directory is not touched, nor (for the example) the real build directory.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PROJECT="${1:-paper}"; BROWSER="${2:-chromium}"; EXE="${3:-}"
DATA="$ROOT/var/e2e/$PROJECT-$BROWSER"
# Screenshots of the example go into the repository; screenshots of your own
# project go to docs/screenshots/private/, which git ignores.
SHOTS="$ROOT/docs/screenshots"; [ "$PROJECT" = paper ] || SHOTS="$SHOTS/private"
if [ "$PROJECT" = paper ]; then
  CFG="$ROOT/review-desk.json"
else
  CFG="$ROOT/review-desk.local.json"; LOCAL="$ROOT/tests/e2e/local/$PROJECT.json"
  [ -f "$LOCAL" ] || { echo "run.sh: no $LOCAL (the PLAN object for project $PROJECT)" >&2; exit 2; }
fi
rm -rf "$DATA" "$DATA-build"; mkdir -p "$DATA" "$SHOTS"
CONF="$ROOT/var/e2e/$PROJECT-$BROWSER.json"
# The project's sources come from a throwaway clone of its repository (for the example, this
# repository, whose history holds the hitl item's base), with the working tree's LaTeX root
# copied over it: desk saves land in that clone's working tree and the browser commits there;
# the real repositories are never written. The example gets one uncommitted
# line that the browser commits.
SRC="$ROOT/var/e2e/$PROJECT-$BROWSER-src"; rm -rf "$SRC"
LR="$(python3 -c 'import json, os, sys; root, cfg, name = sys.argv[1:]
p = json.load(open(cfg))["projects"][name]
print(os.path.normpath(os.path.join(root, p["latex_root"])))' "$ROOT" "$CFG" "$PROJECT")"
TOP="$(git -C "$LR" rev-parse --show-toplevel)"; PREFIX="$(git -C "$LR" rev-parse --show-prefix)"; PREFIX="${PREFIX%/}"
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
RD=("$ROOT/review-desk" --config "$CONF")
if [ "$PROJECT" = paper ]; then "${RD[@]}" publish paper; else "${RD[@]}" publish "$PROJECT" --no-build; fi
PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')"
"${RD[@]}" serve --port "$PORT" --quiet & SERVER=$!
trap 'kill $SERVER 2>/dev/null || true' EXIT
for _ in $(seq 50); do curl -s -o /dev/null "http://127.0.0.1:$PORT/" && break; sleep 0.1; done
if [ "$PROJECT" != paper ]; then
  PLAN="$(cat "$LOCAL")"
else
  PLAN='{"nodeFilter":"Details","node":"02-method-details","nodeFile":"sections/method.tex","nodePage":2,"hitl":"intro-formula","hitlFile":"sections/intro.tex","hitlLine":6,"hitlEnd":7,"hitlPage":1,"hitlBase":"9818a93","approve":"method-approve","revise":"intro-review","clickLine":9,"clickPage":1,"otherFile":"main.tex","goal":{"node":"03-related-attribution","status":"angles-proposed","planStatus":"trial","title":"Attribution methods","takeaway":"Attribution methods do not always point to the features a model uses.","gutterNode":"02-method"},"paragraph":{"node":"03-related-attribution","file":"sections/related.tex","line":9,"end":10,"page":2,"unplaced":"03-related-remark"},"markers":{"file":"sections/related.tex","parent":"03-related","lines":[3,12],"removed":"03-related-remark","newNode":"03-related-p1","status":"stale","title":"3 p1 -- Two older works set the scene.","node":"03-related-attribution","conflictLine":10,"emptyFile":"sections/method.tex","emptyLine":13},"placed":[{"node":"01-intro-contribution","how":"heading","file":"sections/intro.tex","line":6,"page":1},{"node":"01-intro-related","how":"inherited","file":"sections/intro.tex","line":2,"page":1,"label":"sec:intro","notice":"Inherited from 1 Introduction"}],"label":{"node":"01-intro","file":"sections/intro.tex","line":2,"key":"sec:intro","page":1,"commentFile":"sections/method.tex","commentLine":11},"select":{"page":1,"word":"introduction","lines":["This is the first","in two sentences"],"line":3},"links":{"ref":"subsection.2.1","cite":"cite.knuth84","page":2},"grounding":{"file":"sections/intro.tex","page":1,"label":"[1]","dest":"cite.knuth84","quote":"Let us change our traditional attitude","quotePage":1,"staleFile":"sections/method.tex","stalePage":2,"placed":11,"real":{"file":"sections/related.tex","page":2,"key":"zhou22"},"unchecked":{"file":"sections/related.tex","key":"knuth84","todo":"todo-example"}},"compile":true}'
fi
node "$ROOT/tests/e2e/run.mjs" --base "http://127.0.0.1:$PORT" --data "$DATA" --project "$PROJECT" \
  --browser "$BROWSER" --exe "$EXE" --shots "$SHOTS" --tag "$PROJECT-$BROWSER" \
  --user "Test Reviewer" --plan "$PLAN" --source "$SRC" --prefix "$PREFIX" --config "$CONF" \
  --playwright "${PLAYWRIGHT_CORE:-$ROOT/var/tools/node_modules/playwright-core}"
