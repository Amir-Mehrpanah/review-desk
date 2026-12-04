// Editor search box, from the stock CodeMirror pieces: the dialog (dialog.js) and the
// search cursor (searchcursor.js), with the matches marked by markText.
// The query: each whitespace run in it matches any whitespace run in the text (spaces,
// tabs, line breaks); /re/flags is a regular expression and an all-lowercase query
// ignores case, as in the stock search addon.
// Enter: next match, Shift+Enter: previous, Esc: close; the box shows "3 of 7".
const CM = window.CodeMirror;
const MAX = 1000;          // matches counted and marked at most

export function queryRegExp(text) {
  let re = null;
  const m = text.match(/^\/(.+)\/([a-z]*)$/);
  if (m) { try { re = new RegExp(m[1], m[2].includes('i') ? 'i' : ''); } catch (e) { re = null; } }
  if (!re && text) {
    const src = text.split(/\s+/).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+');
    re = new RegExp(src, text === text.toLowerCase() ? 'i' : '');
  }
  return re && !re.test('') ? re : null;
}

// Returns the key map to add to the editor (Ctrl/Cmd+F, Ctrl/Cmd+G, F3, with Shift: previous).
export function findBar(cm) {
  let query = null, last = '', matches = [], marks = [], close = null, input = null, count = null, origin = null;
  const cmp = CM.cmpPos;

  function collect() {
    cm.operation(() => {
      marks.forEach((k) => k.clear());
      marks = []; matches = [];
      if (!query) return;
      const cur = cm.getSearchCursor(query, CM.Pos(cm.firstLine(), 0));
      while (matches.length < MAX && cur.findNext()) {
        const from = cur.from(), to = cur.to();
        if (!cmp(from, to)) break;
        matches.push({ from, to });
        marks.push(cm.markText(from, to, { className: 'cm-searching' }));
      }
    });
    show();
  }

  function show() {
    if (!count) return;
    const a = cm.getCursor('from'), b = cm.getCursor('to');
    const i = matches.findIndex((k) => !cmp(k.from, a) && !cmp(k.to, b));
    const n = matches.length >= MAX ? `${MAX}+` : `${matches.length}`;
    count.textContent = !query ? '' : !matches.length ? 'No matches'
      : i >= 0 ? `${i + 1} of ${n}` : `${n} match${matches.length === 1 ? '' : 'es'}`;
  }

  // the next match after the selection (rev: the one before it), wrapping around
  function step(rev, at) {
    if (!matches.length) return show();
    let k;
    if (rev) {
      at = at || cm.getCursor('from');
      k = matches.findLastIndex((x) => cmp(x.from, at) < 0);
      if (k < 0) k = matches.length - 1;
    } else {
      at = at || cm.getCursor('to');
      k = matches.findIndex((x) => cmp(x.from, at) >= 0);
      if (k < 0) k = 0;
    }
    cm.setSelection(matches[k].from, matches[k].to);
    cm.scrollIntoView({ from: matches[k].from, to: matches[k].to }, 20);
    show();
  }

  function search(text, move) {
    last = text;
    query = queryRegExp(text);
    collect();
    if (move) step(false, origin);       // as you type: the first match from where the search began
  }

  function open() {
    if (close) { input.focus(); input.select(); return; }
    const sel = cm.getSelection();
    origin = cm.getCursor('from');
    const box = document.createDocumentFragment();
    const label = document.createElement('label');
    label.className = 'CodeMirror-search-label';
    label.append('Search: ');
    input = document.createElement('input');
    input.type = 'text';
    input.className = 'CodeMirror-search-field';
    label.append(input);
    count = document.createElement('span');
    count.className = 'rd-find-count';
    box.append(label, count);
    close = cm.openDialog(box, () => {}, {
      value: sel && !sel.includes('\n') ? sel : last,
      closeOnEnter: false,
      onInput: (e, v) => search(v, true),
      onKeyDown: (e, v) => {
        const key = CM.keyName(e);
        const nav = key === 'Enter' ? () => step(false) : key === 'Shift-Enter' ? () => step(true) : keys[key];
        if (!nav) return false;            // Esc and the rest: the dialog's own handling
        CM.e_stop(e);
        if (v !== last) search(v, false);
        nav();
        return true;
      },
      onClose: () => {
        close = input = count = null;
        query = null;
        collect();
      },
    });
    search(input.value, false);
  }

  function next(rev) {
    if (!close) open();
    step(rev);
  }

  cm.on('swapDoc', () => { if (close) collect(); });       // another file opened with the box open
  cm.on('changes', () => { if (close) collect(); });
  cm.on('cursorActivity', show);

  const keys = {
    'Ctrl-F': open, 'Cmd-F': open,
    'Ctrl-G': () => next(false), 'Cmd-G': () => next(false), 'F3': () => next(false),
    'Shift-Ctrl-G': () => next(true), 'Shift-Cmd-G': () => next(true), 'Shift-F3': () => next(true),
  };
  return keys;
}
