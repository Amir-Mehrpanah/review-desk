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
//   placements not yet polled) the icons drawn stay and move with the text: each icon's
//   \cite (the server's columns `from`..`ch`) and a record's claim (the server's
//   `claim_spans`) are tracked as text marks. A \cite deleted loses its icon at once;
//   every other state is the server's: ASK ms after the last edit the page posts the
//   unsaved text with each icon's tracked texts (as drawn, now) to grounding/unsaved
//   (grounding.py unsaved: restate, detect) and draws its reply: each icon's state, and a
//   local icon for every live \cite key on the lines edited that has none, where the
//   server will place its own, until the server's places for the saved text arrive (the
//   page reloads them after a save). The page itself applies no citation rule.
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
const DELAY = 1000;    // ms the pointer stays on an icon before its popover opens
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
const ASK = 100;       // ms after the last edit before its unsaved text goes to the server
const svg = (kind) => `<svg viewBox="0 0 24 24" width="100%" height="100%" aria-hidden="true" focusable="false">${PATHS[kind]}</svg>`;

// app: {cm, pdf, S, api, redo(record) -> promise, openThread(id), delay}: delay, when given, replaces DELAY (the browser tests)
export class Grounding {
  constructor(app) {
    this.app = app;
    this.delay = app.delay || DELAY;
    this.cites = [];
    this.cards = new Map();   // {record id: the card's HTML} of this stamp
    this.unchecked = { pdf: [], editor: [] };   // fetched per open file / rendered page (grounding/marks)
    this.gotFiles = new Set(); this.gotPages = new Set(); this.asked = new Set();
    this.marks = new WeakMap(); // per CodeMirror doc, its icons: [{item, shows, bm (bookmark), cite, claims (text marks), ...}]
    this.watched = new WeakSet(); // the docs whose change event runs edited
    this.asks = new WeakMap();    // per doc: {timer, version (its edits so far), touched (the line handles edited)}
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
  async load(project, given) {
    const seq = this.seq = (this.seq || 0) + 1;
    const data = await (given || this.app.api(`/api/p/${project}/grounding`));
    if (seq !== this.seq) return;           // a later load is on its way
    this.stamp = data && data.stamp;
    this.cites = (data && data.citations) || [];
    this.gotFiles.clear(); this.gotPages.clear(); this.asked.clear(); this.cards.clear();
    this.draw();
  }

  toggle() {
    this.on = !this.on;
    try { localStorage.setItem(KEY, this.on ? 'on' : 'off'); } catch (e) { /* private mode */ }
    if (this.button) this.button.setAttribute('aria-pressed', String(this.on));
    this.hidePop();
    this.draw();
  }

  // The not-yet-grounded citations of the open file (what: file) or of rendered pages (what: pages),
  // fetched once per stamp; items are rebuilt in the shape the drawing code reads.
  async fetchMarks(kind, key) {
    const got = kind === 'file' ? this.gotFiles : this.gotPages, id = kind + key;
    if (got.has(key) || this.asked.has(id) || !this.stamp) return false;
    this.asked.add(id);
    const seq = this.seq;
    let out = null;
    try { out = await this.app.api(`/api/p/${this.app.S.project}/grounding/marks?${kind}=${encodeURIComponent(key)}`); } catch (e) { /* retried at the next draw */ }
    this.asked.delete(id);
    if (!out || seq !== this.seq) return false;
    got.add(key);
    // the fetched part replaces what was kept from the earlier stamp (nothing blinks meanwhile)
    const n = Number(key), un = this.unchecked;
    if (kind === 'file') un.editor = un.editor.filter((x) => x.file !== key);
    else {
      for (const x of un.pdf) x.at = x.at.filter((a) => a.page !== n);
      un.pdf = un.pdf.filter((x) => x.at.length);
    }
    const list = kind === 'file' ? un.editor : un.pdf;
    for (const f of out.files || []) for (const i of f.items) {
      const ident = `${f.file}:${i.line}:${i.nth}:${i.key}`;
      const old = kind === 'pages' && list.find((x) => x.ident === ident);
      if (old) { old.at.push(...i.at.filter((a) => !old.at.some((b) => b.page === a.page && b.x === a.x && b.y === a.y))); continue; }
      list.push({ state: i.state, key: i.key, file: f.file, line: i.line, from: i.from, ch: i.ch, sha: f.sha, ident,
        cite: { nth: i.nth, key_index: i.ki }, ...(i.at ? { at: i.at } : {}), ...(i.previous ? { previous: i.previous } : {}) });
    }
    return true;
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
      this.app.bib();
      clearTimeout(this.hideTimer);
      if (this.popFor === el && !this.pop.hidden) return;
      clearTimeout(this.showTimer);
      this.showTimer = setTimeout(() => { if (el.isConnected && el.matches(':hover')) this.showPop(c, el); }, this.delay);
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
    // {key: entry} of this bundle: the head shows the paper's title; drawn again when it arrives
    this.app.bib().then((b) => { if (b !== this.bib) { this.bib = b; this.refreshPop(); } });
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

  // the cited paper's title as the build's bibliography has it, else the key; for a key the build did
  // not cite (a part left out, a key added since) the card's fragment brings the .bib title (fillTitle)
  paper(c) {
    const e = this.bib && this.bib[c.key];
    return e && e.title ? h('span', { class: 'gr-title' }, e.title) : h('code', { 'data-key': c.key }, c.key);
  }

  // the .bib title the fragment carries replaces the key in the card's head
  fillTitle(root) {
    const t = root.querySelector('[data-bib-title]');
    const code = this.pop.querySelector('.gr-head code[data-key]');
    if (t && code) code.replaceWith(h('span', { class: 'gr-title' }, t.textContent));
  }

  async fetchTitle(c) {
    const url = `/api/p/${this.app.S.project}/ui/grounding?key=${encodeURIComponent(c.key)}`;
    let html = null;
    try { const r = await fetch(url, { credentials: 'same-origin' }); if (r.ok) html = await r.text(); } catch (e) { /* the key stays */ }
    if (html === null) return;
    const box = document.createElement('div'); box.innerHTML = html;
    this.fillTitle(box);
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
    const head = h('div', { class: 'gr-head' }, h('span', { class: `gr-badge gr-${c.state}` }, STATE[c.state].label), ' ', this.paper(c));
    if (c.state === 'placeholder') {
      return [head, h('p', {}, 'A placeholder citation. Claude suggests candidates first; you choose one in the chat, then it is grounded.'),
        this.askButton(c)];
    }
    const pv = p && (VERDICT[p.verdict] || VERDICT.unavailable);
    if (!(this.bib && this.bib[c.key] && this.bib[c.key].title)) this.fetchTitle(c);
    return [head,
      p ? h('p', { class: 'gr-stale-note' }, 'Not checked since the text changed') : h('p', {}, 'This citation has not been grounded yet.'),
      p ? h('p', { class: 'gr-earlier' }, h('b', {}, 'Earlier: '), h('span', { class: `gr-badge gr-${p.verdict}` }, pv.label),
        p.checked ? h('span', { class: 'muted' }, ` (checked ${p.checked})`) : null) : null,
      p && p.quote ? h('p', { class: 'muted small' }, 'Earlier quote:') : null,
      p && p.quote ? h('blockquote', { class: 'gr-quote' }, p.quote, p.page ? h('span', { class: 'muted' }, ` (p. ${p.page})`) : null) : null,
      this.askButton(c)].filter(Boolean);
  }

  // The card of a record: the head and the Redo button are drawn at once, the rest (claim, quote,
  // explanation ...) is the server's fragment ui/grounding?id=, fetched when the card opens (kept per stamp).
  recordBody(c) {
    const v = VERDICT[c.verdict] || VERDICT.unavailable;
    const detail = h('div', { class: 'gr-card' });
    const known = c.id && this.cards.get(c.id);
    if (known !== undefined) { detail.innerHTML = known; setTimeout(() => this.fillTitle(detail)); }
    else if (c.id) this.fetchCard(c, detail);
    return [
      h('div', { class: 'gr-head' }, h('span', { class: `gr-badge gr-${c.verdict}${c.stale ? ' gr-stale' : ''}` }, v.label), ' ',
        this.paper(c)),
      detail,
      this.redoButton(c)];
  }

  async fetchCard(c, detail) {
    const seq = this.seq;
    let html = null;
    try {
      const r = await fetch(`/api/p/${this.app.S.project}/ui/grounding?id=${encodeURIComponent(c.id)}`, { credentials: 'same-origin' });
      if (r.ok) html = await r.text();
    } catch (e) { /* the card stays without its text */ }
    if (html === null || seq !== this.seq) return;
    this.cards.set(c.id, html);
    detail.innerHTML = html;
    this.fillTitle(detail);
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
  // state in the edited text as the server gives it (edited, ask).
  drawEditor() {
    const { cm, S } = this.app;
    const doc = cm.getDoc();
    const entry = S.current && S.docs.get(S.current);
    const shown = this.on && !!entry && entry.doc === doc;
    if (shown && !entry.dirty) this.fetchMarks('file', S.current).then((got) => { if (got) this.drawEditor(); });
    const placed = shown && !entry.dirty && this.placedFor(S.current, entry.sha);
    if (shown && !placed && this.marks.has(doc)) return;
    cm.operation(() => {
      for (const m of this.marks.get(doc) || []) this.unmark(m);
      this.marks.delete(doc);
      if (!shown) return;
      if (!this.watched.has(doc)) {        // the doc's own event: also its changes while another file is shown
        this.watched.add(doc);
        doc.on('change', (d, change) => this.edited(d, change));
      }
      const marks = [];
      this.marks.set(doc, marks);
      if (!placed) return;
      if (this.asks.has(doc)) this.asks.get(doc).touched.clear();   // the server's places now: no local icon owed
      // the \cite (its columns from..ch) and, for a record, every span of its claim
      // (claim_spans, the server's claim check), tracked by CodeMirror as the text is edited
      const mark = (item, place, keyIndex, spans) => {
        const line = place.line - 1;
        const cite = doc.markText({ line, ch: place.from }, { line, ch: place.ch });
        const claims = (spans || []).map(([a, b]) => doc.markText({ line: a.line - 1, ch: a.ch }, { line: b.line - 1, ch: b.ch }));
        const range = (x) => doc.getRange(x.find().from, x.find().to);   // the texts as drawn (the server compares)
        marks.push({ item, keyIndex, cite, citeWas: range(cite), claims, claimWas: claims.map(range), shows: item });
      };
      for (const c of this.cites) {
        const e = c.editor;
        if (c.file !== S.current || !e || e.line == null || e.sha !== entry.sha || e.rule !== 'a' || e.stale) continue;
        mark(c, e, e.key_index, e.claim_spans);
      }
      for (const u of this.unchecked.editor || []) if (u.file === S.current && u.sha === entry.sha) mark(u, u, u.cite.key_index, []);
      for (const m of [...marks].sort((a, b) => a.keyIndex - b.keyIndex)) m.bm = this.bookmark(doc, m);
    });
  }

  bookmark(doc, m) {
    return doc.setBookmark(m.cite.find().to, { widget: this.icon(m.shows, 'span', { role: 'img' }) });
  }

  // (Re)draw the icon of `m` in the key order of its \cite. CodeMirror shows bookmarks at
  // one place in the order they were set, so every icon of that \cite is set again, by key index.
  restack(doc, marks, m) {
    const at = m.cite.find();
    const same = at ? marks.filter((x) => { const p = x.cite.find(); return p && p.to.line === at.to.line && p.to.ch === at.to.ch; }) : [m];
    for (const x of same.sort((a, b) => a.keyIndex - b.keyIndex)) {
      if (x.bm) x.bm.clear();
      x.bm = this.bookmark(doc, x);
    }
  }

  unmark(m) {
    m.bm.clear();
    m.cite.clear();
    for (const c of m.claims) c.clear();
  }

  // whether every editor place of `file` the server sent is for blob `sha` (none: trivially)
  placedFor(file, sha) {
    if (!this.gotFiles.has(file)) return false;   // its not-checked icons are on their way (fetchMarks)
    for (const c of this.cites) if (c.file === file && c.editor && c.editor.sha !== sha) return false;
    for (const u of this.unchecked.editor || []) if (u.file === file && u.sha !== sha) return false;
    return true;
  }

  // After a change to `doc`: an icon whose \cite was deleted goes at once (its text mark
  // is gone); the lines the change wrote are noted, and ASK ms after the last change the
  // unsaved text goes to the server (ask). A whole new text (setValue: the file reloaded
  // from disk, the saved text back) asks nothing: the server's places come with it.
  edited(doc, change) {
    const marks = this.marks.get(doc);
    if (!marks) return;
    this.marks.set(doc, marks.filter((m) => { if (m.cite.find()) return true; this.unmark(m); return false; }));
    const st = this.asks.get(doc) || { timer: 0, version: 0, touched: new Set() };
    this.asks.set(doc, st);
    st.version++;
    clearTimeout(st.timer);
    if (change.origin === 'setValue') { st.touched.clear(); return; }
    for (let n = change.from.line; n < change.from.line + change.text.length; n++) st.touched.add(doc.getLineHandle(n));
    st.timer = setTimeout(() => this.ask(doc).catch(() => { /* no answer: the icons stay as drawn */ }), ASK);
  }

  // The server's answer for the unsaved text of `doc` (POST grounding/unsaved: grounding.py
  // unsaved): each icon drawn from its places shows the state it gives (restate: its key
  // changed, a placeholder or "not checked"; its claim reworded, "not checked"; else as
  // drawn), and on the lines edited since the last answer every live \cite key it lists
  // that no icon is on (that \cite, that key index) gets a local icon there, unsaved (its
  // popover asks to save first); a local icon there that it no longer lists goes. An answer
  // for a text edited since, or for icons redrawn since, is dropped (a newer one follows).
  async ask(doc) {
    const { S, api } = this.app;
    const marks = this.marks.get(doc), st = this.asks.get(doc);
    let file = null;
    for (const [name, e] of S.docs) if (e.doc === doc) file = name;
    if (!file || !marks || !st) return;
    const version = st.version;
    const text = (r) => (r ? doc.getRange(r.from, r.to) : null);
    const drawn = marks.filter((m) => !m.local);
    const out = await api(`/api/p/${S.project}/grounding/unsaved`, { path: file, text: doc.getValue(),
      marks: drawn.map((m) => ({ key: m.item.key, key_index: m.keyIndex, cite: [m.citeWas, text(m.cite.find())],
                                 claims: m.claims.map((c, i) => [m.claimWas[i], text(c.find())]) })) });
    if (st.version !== version || this.marks.get(doc) !== marks) return;
    const touched = new Set([...st.touched].map((h) => doc.getLineNumber(h)).filter((n) => n != null));
    st.touched.clear();
    this.answer(doc, file, marks, drawn, out, touched);
  }

  answer(doc, file, marks, drawn, out, touched) {
    drawn.forEach((m, i) => {
      const r = out.marks[i];
      if (!r || !marks.includes(m)) return;
      const now = !r.state ? m.item : { state: r.state, key: r.key, file, unsaved: true, ...(r.previous ? { previous: m.item } : {}) };
      const moved = r.key_index != null && r.key_index !== m.keyIndex;
      if (moved) m.keyIndex = r.key_index;
      if (moved || now.state !== m.shows.state || now.key !== m.shows.key) {
        m.shows = now;
        this.restack(doc, marks, m);
      }
    });
    const slot = (at, i) => (at.from.line === at.to.line ? `${at.from.line}:${at.from.ch}:${at.to.ch}:${i}` : null);
    const server = new Set(), local = new Map();
    for (const m of marks) {
      const at = m.cite.find();
      if (!at || !touched.has(at.from.line)) continue;
      if (m.local) local.set(`${slot(at, m.keyIndex)}:${m.item.key}`, m); else server.add(slot(at, m.keyIndex));
    }
    for (const c of out.cites) {
      const line = c.line - 1, s = `${line}:${c.from}:${c.ch}:${c.key_index}`;
      if (!touched.has(line) || server.has(s) || local.delete(`${s}:${c.key}`)) continue;
      const item = { state: c.state, key: c.key, file, unsaved: true, local: true };
      const m = { item, keyIndex: c.key_index, cite: doc.markText({ line, ch: c.from }, { line, ch: c.ch }), claims: [], shows: item, local: true };
      marks.push(m);
      this.restack(doc, marks, m);
    }
    for (const m of local.values()) { this.unmark(m); marks.splice(marks.indexOf(m), 1); }
  }

  // ---- PDF ----
  drawPdf() {
    for (const old of this.app.pdf.el.querySelectorAll('.gr-pdf')) old.remove();
    if (!this.on) return;
    for (let n = 1; n <= this.app.pdf.count; n++) {
      const el = this.app.pdf.pageEl(n);
      if (el && el.querySelector('canvas, .textLayer')) this.drawPage(n);   // the others draw when rendered
    }
  }

  // What the PDF shows: [item, at] for every typeset position of a record that grounds its
  // text as the build read it (rule a, not stale) and of every unchecked item of the bundle.
  pdfItems(n) {
    if (!this.pageIndex || this.pageIndex.cites !== this.cites) {
      const map = new Map();
      for (const c of this.cites) if (c.rule === 'a' && !c.stale) for (const at of c.at || []) {
        if (!map.has(at.page)) map.set(at.page, []);
        map.get(at.page).push([c, at]);
      }
      this.pageIndex = { cites: this.cites, map };
    }
    const out = n === undefined ? [...this.pageIndex.map.values()].flat() : (this.pageIndex.map.get(n) || []).slice();   // (no n: every page, for tests)
    for (const u of this.unchecked.pdf || []) for (const at of u.at || []) if (n === undefined || at.page === n) out.push([u, at]);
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
    if (this.on && !this.gotPages.has(String(n)) && pageEl.querySelector('canvas, .textLayer')) {
      this.fetchMarks('pages', String(n)).then((got) => { if (got) this.drawPage(n); });
    }
    const onPage = this.on ? this.pdfItems(n) : [];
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
