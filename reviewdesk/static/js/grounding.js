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
//   in the file on disk), right after its \cite. Nothing is searched for here.
// Both places follow grounding.py's find_cite rules; a record with no place has no icon.
// Green shield grounded, yellow warning partial, red danger ungrounded or unavailable;
// a stale record (its claim changed since the check) is greyed. Holding the pointer on an
// icon for DELAY ms (like citehover.js), keyboard focus or a click opens a popover with
// verdict, claim, quote and page, explanation and date; it stays while the pointer or
// focus is in it. Its "Redo check" button asks Claude to ground the citation again
// (app.redo: a Claude chat on exactly the record's \cite in the file on disk, opened in
// the comments pane); while such a request is pending the button opens that thread. A
// toolbar toggle hides the icons; the choice is kept per browser (`rd-grounding`).
import { h } from './dom.js';

const KEY = 'rd-grounding';
const DELAY = 2000;    // ms the pointer stays on an icon before its popover opens
const SIZE = 9;        // icon size in PDF points (at least 12 px)
const VERDICT = {
  grounded: { label: 'Grounded', icon: 'shield' }, partial: { label: 'Partly grounded', icon: 'warning' },
  ungrounded: { label: 'Not grounded', icon: 'danger' }, unavailable: { label: 'Unavailable', icon: 'danger' },
};
const PATHS = {
  shield: '<path fill="currentColor" d="M12 2 4 5v6c0 5.2 3.4 9.6 8 11 4.6-1.4 8-5.8 8-11V5z"/>' +
          '<path fill="none" stroke="#fff" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" d="m8.2 12.2 2.6 2.6 5-5.4"/>',
  warning: '<path fill="currentColor" d="M12 2.5 1.5 21h21z"/>' +
           '<path stroke="#1d1d1b" stroke-width="2.4" stroke-linecap="round" d="M12 9.5v5M12 17.8v.1"/>',
  danger: '<path fill="currentColor" d="M8 2h8l6 6v8l-6 6H8l-6-6V8z"/>' +
          '<path stroke="#fff" stroke-width="2.4" stroke-linecap="round" d="M12 7v6.5M12 16.8v.1"/>',
  redo: '<path fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" ' +
        'd="M20 12a8 8 0 1 1-2.34-5.66M20 4v5h-5"/>',
};
const svg = (kind) => `<svg viewBox="0 0 24 24" width="100%" height="100%" aria-hidden="true" focusable="false">${PATHS[kind]}</svg>`;

// app: {cm, pdf, S, api, redo(record) -> promise, openThread(id)}
export class Grounding {
  constructor(app) {
    this.app = app;
    this.cites = [];
    this.marks = [];            // the editor's bookmarks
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

  icon(c, tag, extra = {}) {
    const v = VERDICT[c.verdict] || VERDICT.unavailable;
    const el = h(tag, { class: `gr-mark gr-${c.verdict}${c.stale ? ' gr-stale' : ''}`, tabindex: '0',
      'aria-label': `Citation ${c.key}: ${v.label.toLowerCase()}${c.accepted ? ' (accepted by ' + c.accepted.by + ')' : ''}${c.stale ? ` (${c.stale_reason || 'claim changed since the check'})` : ''}`,
      dataset: { id: c.id || '', key: c.key, verdict: c.verdict, stale: c.stale ? 'true' : 'false' }, ...extra });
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
    const v = VERDICT[c.verdict] || VERDICT.unavailable;
    const quote = c.quote ? h('blockquote', { class: 'gr-quote' }, c.quote, c.page ? h('span', { class: 'muted' }, ` (p. ${c.page})`) : null) : null;
    this.pop.replaceChildren(...[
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
      this.redoButton(c)].filter(Boolean));
    this.popFor = el;
    this.pop.hidden = false;
    for (const other of document.querySelectorAll('[aria-describedby="gr-pop"]')) other.removeAttribute('aria-describedby');
    el.setAttribute('aria-describedby', 'gr-pop');
    const r = el.getBoundingClientRect(), w = this.pop.offsetWidth, ht = this.pop.offsetHeight;
    this.pop.style.left = Math.max(4, Math.min(r.left, window.innerWidth - w - 4)) + 'px';
    this.pop.style.top = (r.bottom + ht + 6 < window.innerHeight ? r.bottom + 4 : Math.max(4, r.top - ht - 4)) + 'px';
  }

  // An open Claude chat of an earlier redo of record `c` whose request is queued or being
  // worked on (the comments as last fetched), else null.
  pendingRedo(c) {
    return (this.app.S.threads || []).find((t) => c.id && t.grounding === c.id && t.claude_chat &&
      t.status === 'open' && t.request) || null;
  }

  // "Redo check": a Claude chat on the record's \cite asking for a new check; disabled
  // (the reason in its title) when the record has no exact place in the file on disk.
  redoButton(c) {
    const pending = this.pendingRedo(c);
    const e = c.editor;
    const reason = !c.id ? 'This record has no id to name in the request.'
      : !e || e.line == null ? `No exact place of this \cite in ${c.file} on disk (${(e && e.stale_reason) || 'not placed'}): nothing to anchor the request on.`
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
      const out = await this.app.redo(c);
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
  // blob, no unsaved edits); no place (rule c) or another text: no icon.
  drawEditor() {
    const { cm, S } = this.app;
    for (const m of this.marks) m.clear();
    this.marks = [];
    if (!this.on || !S.current) return;
    const entry = S.docs.get(S.current);
    if (!entry || entry.dirty || cm.getDoc() !== entry.doc) return;
    for (const c of this.cites) {
      const e = c.editor;
      if (c.file !== S.current || !e || e.line == null || e.sha !== entry.sha) continue;
      const shown = { ...c, stale: e.stale, stale_reason: e.stale_reason };
      this.marks.push(cm.setBookmark({ line: e.line - 1, ch: e.ch }, { widget: this.icon(shown, 'span', { role: 'img' }), insertLeft: true }));
    }
  }

  // ---- PDF ----
  drawPdf() {
    for (const old of this.app.pdf.el.querySelectorAll('.gr-pdf')) old.remove();
    if (!this.on) return;
    for (let n = 1; n <= this.app.pdf.count; n++) this.drawPage(n);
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
    if (this.on) for (const c of this.cites) for (const at of c.at || []) if (at.page === n) onPage.push([c, at]);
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
