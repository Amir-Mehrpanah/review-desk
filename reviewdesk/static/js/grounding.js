// Citation grounding icons (docs/grounding-format.md): for each record of the bundle's
// grounding.json (reviewdesk/grounding.py), an icon at the top right of the citation in
// the PDF and an inline marker after the \cite in the editor.
// - PDF: exactly where the build typeset the \cite: the record's `at` (citemarks.py: TeX
//   saves the position at shipout with \pdfsavepos right after the label, so nothing is
//   guessed from the PDF). The icon sits at the top right of the label, like a
//   superscript: its left at the label's right end, its bottom 0.35 em above the
//   baseline; a key list's icons side by side. No `at` (a prebuilt PDF, the record not
//   placed in the PDF's sources): no PDF icon.
// - Editor: a CodeMirror bookmark widget at the record's `editor` place (the server's,
//   in the file on disk), right after its \cite. Nothing is searched for here. While
//   the editor's text is not the blob placed (unsaved edits, or saved and the new
//   placements not yet polled) the icons drawn stay and move with the text, and each
//   shows its citation's state as the text reads now (restate): its \cite (the server's
//   columns `from`..`ch`) and the record's claim (the server's `claim_spans`) are tracked
//   as text marks and compared with all whitespace removed; a key changed to a
//   placeholder shows "placeholder", to another key or the claim's words changed "not
//   checked". A \cite typed (or a key added to one) gets a local icon at once, where the
//   server will place its own (addLocal: the server's rules, exact matches only), until
//   the server's places for the saved text arrive (the page reloads them after a save).
//   Each open file (CodeMirror doc) keeps its own icons while another is shown.
// Both places follow grounding.py's find_cite rules; a record with no place has no icon.
// Green shield grounded, yellow warning partial, red danger ungrounded or unavailable,
// drawn only where the record grounds the text as it reads now (rule a, claim unchanged).
// Every other citation of the skill's commands (the server's `unchecked` lists, one item
// per key, at the same exact places: "pdf" in the bundle's sources with `at`, "editor" in
// the file on disk) gets a hollow grey shield, "not checked": no record, or the text
// changed since the check (the earlier verdict shown as earlier); a placeholder key
// (\cite{todo...}) a dashed shield with "?". Holding the pointer on an icon for DELAY ms
// (like citehover.js) or keyboard focus opens a popover with verdict, claim, quote and
// page, explanation and date; it stays while the pointer or focus is in it. Its button
// asks Claude (app.redo: a Claude chat on exactly that \cite in the file on disk, opened
// in the comments pane): "Redo check" for a record, "Ground this citation" for a not
// checked one, "Suggest citations" for a placeholder; while such a request is pending
// the button opens that thread. A toolbar toggle hides the icons; the choice is kept per
// browser (`rd-grounding`).
import { h } from './dom.js';

const KEY = 'rd-grounding';
const DELAY = 2000;    // ms the pointer stays on an icon before its popover opens
const SIZE = 9;        // icon size in PDF points (at least 12 px)
const VERDICT = {
  grounded: { label: 'Grounded', icon: 'shield' }, partial: { label: 'Partly grounded', icon: 'warning' },
  ungrounded: { label: 'Not grounded', icon: 'danger' }, unavailable: { label: 'Unavailable', icon: 'danger' },
};
const STATE = {
  unchecked: { label: 'Not checked', icon: 'unchecked' }, placeholder: { label: 'Placeholder', icon: 'placeholder' },
};
const SHIELD = 'M12 2.9 4.9 5.6v5.5c0 4.6 3 8.5 7.1 9.8 4.1-1.3 7.1-5.2 7.1-9.8V5.6z';
const PATHS = {
  unchecked: `<path fill="none" stroke="currentColor" stroke-width="2.2" stroke-linejoin="round" d="${SHIELD}"/>`,
  placeholder: `<path fill="none" stroke="currentColor" stroke-width="2.2" stroke-dasharray="3.2 2.2" stroke-linejoin="round" d="${SHIELD}"/>` +
               '<path fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" d="M9.9 9.7a2.2 2.2 0 1 1 3.1 2c-.6.3-1 .8-1 1.4v.4M12 16.3v.1"/>',

  shield: '<path fill="currentColor" d="M12 2 4 5v6c0 5.2 3.4 9.6 8 11 4.6-1.4 8-5.8 8-11V5z"/>' +
          '<path fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" d="m8.2 12.2 2.6 2.6 5-5.4"/>',
  warning: '<path fill="currentColor" d="M12 2.5 1.5 21h21z"/>' +
           '<path stroke="#1d1d1b" stroke-width="2.4" stroke-linecap="round" d="M12 9.5v5M12 17.8v.1"/>',
  danger: '<path fill="currentColor" d="M8 2h8l6 6v8l-6 6H8l-6-6V8z"/>' +
          '<path stroke="#fff" stroke-width="2.4" stroke-linecap="round" d="M12 7v6.5M12 16.8v.1"/>',
  redo: '<path fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" ' +
        'd="M20 12a8 8 0 1 1-2.34-5.66M20 4v5h-5"/>',
};
// a whole \cite command (grounding.py's CITE); its group 1 the key list
const CITE = /^\\[A-Za-z]*cite[A-Za-z]*\*?(?:\s*\[[^\]]*\]){0,2}\s*\{([^}]*)\}$/;
// the same, every match in a line (live_cites' finditer), and the skill's commands
// (SKILL_CITE, fullmatch), the verbatim-like environments (citemarks.py's VERBATIM)
const CITES = new RegExp(CITE.source.slice(1, -1), 'g');
const SKILL_CITE = /^\\(?:cite|citep|citet|citealp|citealt|parencite|textcite|autocite|footcite)\*?\s*(?:\[[^\]]*\]\s*){0,2}\{([^}]*)\}$/;
const VERBATIM = /\\(begin|end)\s*\{(verbatim|Verbatim|lstlisting|minted|comment|alltt)\*?\}/g;
const isPlaceholder = (key) => /^todo/i.test(key);   // grounding.py's is_placeholder
const squeeze = (text) => text.replace(/\s+/g, '');
// citemarks.py's _code_end: where the line's comment starts (an unescaped %), or its length
const codeEnd = (line) => {
  for (let i = 0; i < line.length; i++) { if (line[i] === '\\') i++; else if (line[i] === '%') return i; }
  return line.length;
};
// grounding.py's live_cites and detect over a CodeMirror doc, kept to lines lo..hi
// (0-based): every live citation of the skill's commands there (not in a comment or a
// verbatim-like environment, the environments followed from the first line) ->
// [{line, from, ch, keys}], from..ch the command's columns (UTF-16 units, as the server's).
function liveCites(doc, lo, hi) {
  const out = [];
  let inVerbatim = false;
  const follow = (text, at) => { for (const v of text.slice(at).matchAll(VERBATIM)) inVerbatim = v[1] === 'begin'; };
  for (let n = 0; n <= hi; n++) {
    const line = doc.getLine(n);
    if (!line.includes('\\')) continue;
    const end = codeEnd(line);
    let scanned = 0;
    for (const m of line.matchAll(CITES)) {
      const upto = Math.min(m.index, end);
      follow(line.slice(0, upto), scanned);
      scanned = Math.max(scanned, upto);
      if (inVerbatim || m.index >= end || n < lo || !SKILL_CITE.test(m[0])) continue;
      out.push({ line: n, from: m.index, ch: m.index + m[0].length, keys: m[1].split(',').map((k) => k.trim()).filter(Boolean) });
    }
    follow(line.slice(0, end), scanned);
  }
  return out;
}
const svg = (kind) => `<svg viewBox="0 0 24 24" width="100%" height="100%" aria-hidden="true" focusable="false">${PATHS[kind]}</svg>`;

// app: {cm, pdf, S, api, redo(record) -> promise, openThread(id)}
export class Grounding {
  constructor(app) {
    this.app = app;
    this.cites = [];
    this.unchecked = { pdf: [], editor: [] };
    this.marks = new WeakMap(); // per CodeMirror doc, its icons: [{item, shows, bm (bookmark), cite, claims (text marks), ...}]
    this.watched = new WeakSet(); // the docs whose change event runs restate
    this.pageSeq = new Map();   // per page, the latest drawPage (it awaits the page's links)
    this.on = true;
    try { this.on = localStorage.getItem(KEY) !== 'off'; } catch (e) { /* storage blocked: shown */ }
    this.button = document.getElementById('grounding-toggle');
    if (this.button) {
      this.button.setAttribute('aria-pressed', String(this.on));
      this.button.addEventListener('click', () => this.toggle());
    }
    this.pop = h('div', { id: 'gr-pop', class: 'gr-pop', role: 'dialog', 'aria-label': 'Citation grounding', hidden: true });
    this.pop.addEventListener('mouseenter', () => clearTimeout(this.hideTimer));
    this.pop.addEventListener('mouseleave', () => this.hideSoon());
    this.pop.addEventListener('focusout', (ev) => { if (!this.pop.contains(ev.relatedTarget) && ev.relatedTarget !== this.popFor) this.hideSoon(); });
    document.body.append(this.pop);
    document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape' && !this.pop.hidden) this.hidePop(); });
    const { cm, pdf } = app;
    cm.on('swapDoc', () => this.drawEditor());
    cm.on('changes', () => { clearTimeout(this.editTimer); this.editTimer = setTimeout(() => this.drawEditor(), 300); });
    pdf.bus.on('textlayerrendered', (e) => this.drawPage(e.pageNumber));
    pdf.bus.on('pagerendered', (e) => this.drawPage(e.pageNumber));
    pdf.bus.on('scalechanging', () => setTimeout(() => this.drawPdf(), 0));
  }

  // The records as the server has them now (it rereads cited_papers/grounding.json when
  // it changes); `stamp` changes with them, so the page's live poll reloads only then.
  async load(project) {
    const seq = this.seq = (this.seq || 0) + 1;
    const data = await this.app.api(`/api/p/${project}/grounding`);
    if (seq !== this.seq) return;           // a later load is on its way
    this.stamp = data && data.stamp;
    this.cites = (data && data.citations) || [];
    this.unchecked = { pdf: [], editor: [], ...((data && data.unchecked) || {}) };
    this.draw();
  }

  toggle() {
    this.on = !this.on;
    try { localStorage.setItem(KEY, this.on ? 'on' : 'off'); } catch (e) { /* private mode */ }
    if (this.button) this.button.setAttribute('aria-pressed', String(this.on));
    this.hidePop();
    this.draw();
  }

  draw() { this.drawEditor(); this.drawPdf(); }

  // c: a record (its verdict), or an unchecked item (c.state unchecked | placeholder)
  icon(c, tag, extra = {}) {
    const v = STATE[c.state] || VERDICT[c.verdict] || VERDICT.unavailable;
    const label = c.state === 'placeholder' ? 'placeholder: suggest citations first'
      : c.state ? `not checked${c.previous ? ' since the text changed' : ''}`
      : `${v.label.toLowerCase()}${c.accepted ? ' (accepted by ' + c.accepted.by + ')' : ''}`;
    const el = h(tag, { class: `gr-mark gr-${c.state || c.verdict}`, tabindex: '0', 'aria-label': `Citation ${c.key}: ${label}`,
      dataset: { id: c.state ? c.ident : (c.id || ''), key: c.key, state: c.state || 'checked', verdict: c.state ? '' : c.verdict,
        stale: c.state && c.previous ? 'true' : 'false', unsaved: c.unsaved ? 'true' : 'false' }, ...extra });
    if (tag === 'button') el.type = 'button';
    el.innerHTML = svg(v.icon);
    el.addEventListener('mouseenter', () => {
      clearTimeout(this.hideTimer);
      if (this.popFor === el && !this.pop.hidden) return;
      clearTimeout(this.showTimer);
      this.showTimer = setTimeout(() => { if (el.isConnected && el.matches(':hover')) this.showPop(c, el); }, DELAY);
    });
    el.addEventListener('mouseleave', () => { clearTimeout(this.showTimer); this.hideSoon(); });
    el.addEventListener('focus', () => this.showPop(c, el));
    el.addEventListener('blur', (ev) => { if (!this.pop.contains(ev.relatedTarget)) this.hideSoon(); });
    el.addEventListener('keydown', (ev) => {   // Tab from the icon goes into its popover (its buttons)
      const first = this.popFor === el && !this.pop.hidden && this.pop.querySelector('button:not([disabled])');
      if (ev.key === 'Tab' && !ev.shiftKey && first) { ev.preventDefault(); first.focus(); }
    });
    el.addEventListener('mousedown', (ev) => ev.stopPropagation());
    el.addEventListener('click', (ev) => { ev.stopPropagation(); this.showPop(c, el); });
    el.addEventListener('dblclick', (ev) => ev.stopPropagation());
    return el;
  }

  // ---- popover ----
  showPop(c, el) {
    clearTimeout(this.hideTimer);
    clearTimeout(this.showTimer);
    this.pop.replaceChildren(...this.popBody(c));
    this.popItem = c;
    this.popFor = el;
    this.pop.hidden = false;
    for (const other of document.querySelectorAll('[aria-describedby="gr-pop"]')) other.removeAttribute('aria-describedby');
    el.setAttribute('aria-describedby', 'gr-pop');
    const r = el.getBoundingClientRect(), w = this.pop.offsetWidth, ht = this.pop.offsetHeight;
    this.pop.style.left = Math.max(4, Math.min(r.left, window.innerWidth - w - 4)) + 'px';
    this.pop.style.top = (r.bottom + ht + 6 < window.innerHeight ? r.bottom + 4 : Math.max(4, r.top - ht - 4)) + 'px';
  }

  popBody(c) { return c.state ? this.uncheckedBody(c) : this.recordBody(c); }

  // The comments were fetched again (app: refreshReview): an open popover is drawn anew,
  // so its button says whether a request is pending now (queued, in progress, or none
  // once answered), not when the popover opened. Focus in it stays on its button.
  refreshPop() {
    if (this.pop.hidden || !this.popItem) return;
    const focused = this.pop.contains(document.activeElement);
    this.pop.replaceChildren(...this.popBody(this.popItem));
    if (focused) {
      const b = this.pop.querySelector('button:not([disabled])');
      if (b) b.focus();
      clearTimeout(this.hideTimer);
    }
  }

  // a not-checked citation (with the earlier check, if the text changed since) or a placeholder
  uncheckedBody(c) {
    const p = c.previous;
    const head = h('div', { class: 'gr-head' }, h('span', { class: `gr-badge gr-${c.state}` }, STATE[c.state].label), ' ', h('code', {}, c.key));
    if (c.state === 'placeholder') {
      return [head, h('p', {}, 'A placeholder citation. Claude suggests candidates first; you choose one in the chat, then it is grounded.'),
        this.askButton(c)];
    }
    const pv = p && (VERDICT[p.verdict] || VERDICT.unavailable);
    return [head,
      p ? h('p', { class: 'gr-stale-note' }, 'Not checked since the text changed') : h('p', {}, 'This citation has not been grounded yet.'),
      p ? h('p', { class: 'gr-earlier' }, h('b', {}, 'Earlier: '), h('span', { class: `gr-badge gr-${p.verdict}` }, pv.label),
        p.checked ? h('span', { class: 'muted' }, ` (checked ${p.checked})`) : null) : null,
      p && p.quote ? h('p', { class: 'muted small' }, 'Earlier quote:') : null,
      p && p.quote ? h('blockquote', { class: 'gr-quote' }, p.quote, p.page ? h('span', { class: 'muted' }, ` (p. ${p.page})`) : null) : null,
      this.askButton(c)].filter(Boolean);
  }

  recordBody(c) {
    const v = VERDICT[c.verdict] || VERDICT.unavailable;
    const quote = c.quote ? h('blockquote', { class: 'gr-quote' }, c.quote, c.page ? h('span', { class: 'muted' }, ` (p. ${c.page})`) : null) : null;
    return [
      h('div', { class: 'gr-head' }, h('span', { class: `gr-badge gr-${c.verdict}${c.stale ? ' gr-stale' : ''}` }, v.label), ' ',
        h('code', {}, c.key)),
      c.stale ? h('p', { class: 'gr-stale-note' }, c.stale_reason === 'claim changed since the check' || !c.stale_reason
        ? 'Claim changed since the check' : c.stale_reason[0].toUpperCase() + c.stale_reason.slice(1)) : null,
      c.claim ? h('p', {}, h('b', {}, 'Claim: '), c.claim) : null,
      c.verdict === 'unavailable' ? h('p', { class: 'muted' }, c.paper_status === 'mismatch'
        ? 'The downloaded PDF is not the cited work; place the right one in cited_papers/.' : 'No copy of the paper in cited_papers/.') : quote,
      c.accepted ? h('p', { class: 'gr-accepted' }, `Accepted as supported by ${c.accepted.by} on ${c.accepted.date}` +
        (c.assessed ? ` (the check judged it ${VERDICT[c.assessed] ? VERDICT[c.assessed].label.toLowerCase() : c.assessed})` : '') + '.') : null,
      c.explanation ? h('p', {}, c.explanation) : null,
      c.checked ? h('p', { class: 'muted small' }, `Checked ${c.checked}`) : null,
      this.redoButton(c)].filter(Boolean);
  }

  // An open Claude chat asked about `c` (a record: its id; an unchecked item: its ident)
  // whose request is queued or being worked on (the comments as last fetched), else null.
  pendingRedo(c) {
    const handle = c.state ? c.ident : c.id;
    return (this.app.S.threads || []).find((t) => handle && t.grounding === handle && t.claude_chat &&
      t.status === 'open' && t.request) || null;
  }

  // "Ground this citation" / "Suggest citations" for an unchecked item: a Claude chat on
  // exactly its \cite (the server checks that the file on disk is the text it was found in)
  askButton(c) {
    if (c.unsaved) return h('p', { class: 'muted' }, 'The text has unsaved edits: save it, then ask Claude about this citation.');
    const pending = this.pendingRedo(c);
    const suggest = c.state === 'placeholder';
    const label = pending ? `${suggest ? 'Suggestions' : 'Grounding'} ${pending.request.state === 'working' ? 'in progress' : 'queued'}: open thread`
      : suggest ? 'Suggest citations' : 'Ground this citation';
    const b = h('button', { type: 'button', class: 'gr-redo gr-ask' + (pending ? ' pending' : ''),
      title: pending ? 'Claude is already asked about this citation; open its thread'
        : suggest ? 'Ask Claude to suggest citations for this sentence; the chat opens in the comments pane'
          : 'Ask Claude to ground this citation; the request opens as a chat in the comments pane' });
    b.innerHTML = svg(suggest ? 'placeholder' : 'unchecked').replace('width="100%" height="100%"', 'width="14" height="14"');
    b.append(' ' + label);
    b.addEventListener('click', async () => {
      if (pending) { this.hidePop(); this.app.openThread(pending.id); return; }
      b.disabled = true;
      const out = await this.app.redo({ file: c.file, line: c.line, nth: c.cite.nth, key: c.key, sha: c.sha },
        suggest ? `suggest citations for \\cite{${c.key}}` : `ground \\cite{${c.key}}`);
      if (out) this.hidePop(); else b.disabled = false;
    });
    return b;
  }

  // "Redo check": a Claude chat on the record's \cite asking for a new check; disabled
  // (the reason in its title) when the record has no exact place in the file on disk.
  redoButton(c) {
    const pending = this.pendingRedo(c);
    const e = c.editor;
    const reason = !c.id ? 'This record has no id to name in the request.'
      : !e || e.line == null ? `No exact place of this \\cite in ${c.file}: ${(e && e.stale_reason) || 'not placed'}; nothing to anchor the request on.`
      : '';
    const label = pending ? `Redo ${pending.request.state === 'working' ? 'in progress' : 'queued'}: open thread` : 'Redo check';
    const b = h('button', { type: 'button', class: 'gr-redo' + (pending ? ' pending' : ''),
      title: pending ? 'A new grounding check of this citation is already asked for; open its thread'
        : reason || 'Ask Claude to ground this citation again; the request opens as a chat in the comments pane',
      ...(reason && !pending ? { disabled: true } : {}) });
    b.innerHTML = svg('redo').replace('width="100%" height="100%"', 'width="14" height="14"');
    b.append(' ' + label);
    b.addEventListener('click', async () => {
      if (pending) { this.hidePop(); this.app.openThread(pending.id); return; }
      b.disabled = true;
      const out = await this.app.redo({ id: c.id, sha: c.editor && c.editor.sha }, `redo the grounding check of \\cite{${c.key}}`);
      if (out) this.hidePop(); else b.disabled = false;
    });
    return b;
  }

  // hidden after 250 ms unless the pointer or the focus is in the popover by then
  hideSoon() {
    clearTimeout(this.hideTimer);
    this.hideTimer = setTimeout(() => {
      if (this.pop.matches(':hover') || this.pop.contains(document.activeElement)) return;
      this.hidePop();
    }, 250);
  }

  hidePop() {
    clearTimeout(this.hideTimer);
    clearTimeout(this.showTimer);
    this.popFor = null;
    this.pop.hidden = true;
    for (const el of document.querySelectorAll('[aria-describedby="gr-pop"]')) el.removeAttribute('aria-describedby');
  }

  // ---- editor ----
  // Exactly where the server placed the record in the file on disk (`editor`: line, ch
  // of the end of its \cite), and only while the editor holds exactly that file (the same
  // blob, no unsaved edits); no place (rule c) or another text: no icon. A record shows its
  // verdict only where it grounds the text as it reads now (rule a, not stale); the
  // unchecked items of the file on disk (the earlier records among them) show "not checked".
  // The icons are kept per CodeMirror doc (one per open file): a doc keeps its own when
  // another file is shown and has them again when it is shown again. While a doc's text is
  // not the blob placed (unsaved edits, or saved and the server's places still for the
  // earlier blob) the icons drawn in it stay where CodeMirror moved them, each showing its
  // state in the edited text (restate).
  drawEditor() {
    const { cm, S } = this.app;
    const doc = cm.getDoc();
    const entry = S.current && S.docs.get(S.current);
    const shown = this.on && !!entry && entry.doc === doc;
    const placed = shown && !entry.dirty && this.placedFor(S.current, entry.sha);
    if (shown && !placed && this.marks.has(doc)) return;
    cm.operation(() => {
      for (const m of this.marks.get(doc) || []) this.unmark(m);
      this.marks.delete(doc);
      if (!shown) return;
      if (!this.watched.has(doc)) {        // the doc's own event: also its changes while another file is shown
        this.watched.add(doc);
        doc.on('change', (d, change) => this.restate(d, change));
      }
      const marks = [];
      this.marks.set(doc, marks);
      if (!placed) return;
      // the \cite (its columns from..ch) and, for a record, every span of its claim
      // (claim_spans, the server's claim check), tracked by CodeMirror as the text is edited
      const mark = (item, place, keyIndex, spans) => {
        const line = place.line - 1;
        const cite = doc.markText({ line, ch: place.from }, { line, ch: place.ch });
        const claims = (spans || []).map(([a, b]) => doc.markText({ line: a.line - 1, ch: a.ch }, { line: b.line - 1, ch: b.ch }));
        const m = { item, keyIndex, cite, citeText: squeeze(doc.getRange(cite.find().from, cite.find().to)),
                    claims, claimTexts: claims.map((c) => squeeze(doc.getRange(c.find().from, c.find().to))), shows: item };
        m.bm = this.bookmark(doc, m);
        marks.push(m);
      };
      for (const c of this.cites) {
        const e = c.editor;
        if (c.file !== S.current || !e || e.line == null || e.sha !== entry.sha || e.rule !== 'a' || e.stale) continue;
        mark(c, e, e.key_index, e.claim_spans);
      }
      for (const u of this.unchecked.editor || []) if (u.file === S.current && u.sha === entry.sha) mark(u, u, u.cite.key_index, []);
    });
  }

  bookmark(doc, m) {
    return doc.setBookmark(m.cite.find().to, { widget: this.icon(m.shows, 'span', { role: 'img' }) });
  }

  unmark(m) {
    m.bm.clear();
    m.cite.clear();
    for (const c of m.claims) c.clear();
  }

  // whether every editor place of `file` the server sent is for blob `sha` (none: trivially)
  placedFor(file, sha) {
    for (const c of this.cites) if (c.file === file && c.editor && c.editor.sha !== sha) return false;
    for (const u of this.unchecked.editor || []) if (u.file === file && u.sha !== sha) return false;
    return true;
  }

  // After a change to `doc`, each icon shows its citation's state in the text as it reads
  // now (texts compared with all whitespace removed):
  // - its \cite deleted: no icon;
  // - its key changed: the new key a placeholder (todo...): "placeholder", else "not checked";
  // - else a record whose claim (no span of it) is no longer as checked: "not checked";
  // - else as drawn. Edits elsewhere change nothing.
  // Then the lines the change wrote get local icons (addLocal); a whole new text (setValue:
  // the file reloaded from disk, the saved text back) none, the server's places come with it.
  restate(doc, change) {
    const marks = this.marks.get(doc);
    if (!marks) return;
    const kept = marks.filter((m) => {
      const at = m.cite.find();
      if (!at) { this.unmark(m); return false; }
      if (m.local) return true;
      const now = this.stateOf(m, doc.getRange(at.from, at.to), doc);
      if (now.state !== m.shows.state || now.key !== m.shows.key) {
        m.shows = now;
        m.bm.clear();
        m.bm = this.bookmark(doc, m);
      }
      return true;
    });
    if (change && change.origin !== 'setValue') this.addLocal(doc, kept, change.from.line, change.from.line + change.text.length - 1);
    this.marks.set(doc, kept);
  }

  // Local icons, for unsaved text: on lines lo..hi of `doc` every key of a live \cite (the
  // server's rules, liveCites) that no icon drawn from the server's places is on (its \cite
  // exactly that command, its key index that key's) gets one where the server would put it
  // (right after the \cite, the key's place in the list): the placeholder icon for a todo
  // key, else "not checked", unsaved (its popover asks to save first). A local icon there
  // whose \cite and key are no longer so goes. The server's icons replace them all once its
  // places are for the saved text (drawEditor). Only .tex files (the server's unchecked items).
  addLocal(doc, marks, lo, hi) {
    let file = null;
    for (const [name, e] of this.app.S.docs) if (e.doc === doc) file = name;
    if (!file || !file.endsWith('.tex')) return;
    const slot = (at, i) => at.from.line === at.to.line ? `${at.from.line}:${at.from.ch}:${at.to.ch}:${i}` : null;
    const server = new Set(), local = new Map();
    for (const m of marks) {
      const at = m.cite.find(), s = slot(at, m.keyIndex);
      if (at.from.line < lo || at.from.line > hi) continue;
      if (m.local) local.set(`${s}:${m.item.key}`, m); else server.add(s);
    }
    for (const c of liveCites(doc, lo, hi)) {
      c.keys.forEach((key, i) => {
        const s = `${c.line}:${c.from}:${c.ch}:${i}`;
        if (server.has(s) || local.delete(`${s}:${key}`)) return;
        const item = { state: isPlaceholder(key) ? 'placeholder' : 'unchecked', key, file, unsaved: true, local: true };
        const m = { item, keyIndex: i, cite: doc.markText({ line: c.line, ch: c.from }, { line: c.line, ch: c.ch }),
                    claims: [], shows: item, local: true };
        m.bm = this.bookmark(doc, m);
        marks.push(m);
      });
    }
    for (const m of local.values()) { this.unmark(m); marks.splice(marks.indexOf(m), 1); }
  }

  stateOf(m, citeText, doc) {
    const it = m.item;
    if (squeeze(citeText) !== m.citeText) {
      const match = CITE.exec(citeText);
      const key = match ? match[1].split(',').map((k) => k.trim()).filter(Boolean)[m.keyIndex] : null;
      if (key !== it.key) {
        return { state: key && /^todo/i.test(key) ? 'placeholder' : 'unchecked', key: key || it.key, file: it.file,
                 unsaved: true };
      }
    }
    if (m.claims.length && !m.claims.some((c, i) => { const r = c.find(); return r && squeeze(doc.getRange(r.from, r.to)) === m.claimTexts[i]; })) {
      return { state: 'unchecked', key: it.key, file: it.file, unsaved: true, previous: it };
    }
    return it;
  }

  // ---- PDF ----
  drawPdf() {
    for (const old of this.app.pdf.el.querySelectorAll('.gr-pdf')) old.remove();
    if (!this.on) return;
    for (let n = 1; n <= this.app.pdf.count; n++) this.drawPage(n);
  }

  // What the PDF shows: [item, at] for every typeset position of a record that grounds its
  // text as the build read it (rule a, not stale) and of every unchecked item of the bundle.
  pdfItems() {
    const out = [];
    for (const c of this.cites) if (c.rule === 'a' && !c.stale) for (const at of c.at || []) out.push([c, at]);
    for (const u of this.unchecked.pdf || []) for (const at of u.at || []) out.push([u, at]);
    return out;
  }

  // page n's view box [x0, y0, x1, y1] in PDF points, cached per document
  viewOf(n) {
    const doc = this.app.pdf.doc;
    if (!doc) return Promise.resolve(null);
    if (!this.viewCache || this.viewCache.doc !== doc) this.viewCache = { doc, map: new Map() };
    if (!this.viewCache.map.has(n)) this.viewCache.map.set(n, doc.getPage(n).then((p) => p.view).catch(() => null));
    return this.viewCache.map.get(n);
  }

  async drawPage(n) {
    const { pdf } = this.app;
    const pageEl = pdf.pageEl(n);
    if (!pageEl) return;
    const seq = (this.pageSeq.get(n) || 0) + 1;
    this.pageSeq.set(n, seq);
    const onPage = [];
    if (this.on) for (const [c, at] of this.pdfItems()) if (at.page === n) onPage.push([c, at]);
    const view = onPage.length ? await this.viewOf(n) : null;
    if (this.pageSeq.get(n) !== seq) return;      // a later draw of this page
    for (const old of pageEl.querySelectorAll('.gr-pdf')) old.remove();
    if (!view) return;
    const scale = pdf.scale, size = Math.max(12, SIZE * scale);
    for (const [c, at] of onPage) {
      const slot = c.cite ? c.cite.key_index : 0;     // a key list: the icons side by side after its label
      const el = this.icon(c, 'button');
      el.classList.add('gr-pdf');
      el.style.width = el.style.height = size + 'px';
      el.style.left = ((at.x - view[0]) * scale + 1 + slot * (size + 1)) + 'px';
      el.style.top = ((view[3] - at.y - 0.35 * at.size) * scale - size) + 'px';
      pageEl.appendChild(el);
    }
  }
}
