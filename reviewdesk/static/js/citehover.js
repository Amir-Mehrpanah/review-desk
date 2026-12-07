// The citation hover card: holding the pointer on a citation link in the PDF (a
// hyperref link to cite.KEY or, with biblatex, cite.N@KEY) for DELAY ms shows the
// cited work as the bibliography has it: title, authors, venue and year, DOI.
// The data is the bundle's bib.json (reviewdesk/bib.py, from the build's .bbl),
// fetched once per bundle. The card stays while the pointer is on it (so its DOI
// link can be clicked) and goes on leaving, on scroll and on Esc; it shows only if
// the pointer is still on the link when the time is up. A citation link
// has an empty title, so the PDF pane's "Double-click ..." hint does not cover it.
// app: {pdf, S, api, delay}: delay, when given, replaces DELAY (the browser tests)
import { h } from './dom.js';

const DELAY = 2000;
const SHOWN_AUTHORS = 4;
const CITE = /^cite\.(?:\d+@)?(.+)$/;

export function citeKey(href) {
  if (!href || !href.includes('#')) return null;
  let dest = href.slice(href.indexOf('#') + 1);
  try { dest = decodeURIComponent(dest); } catch (e) { /* as it is */ }
  const m = CITE.exec(dest);
  return m ? m[1] : null;
}

export class CiteHover {
  constructor(app) {
    this.app = app;
    this.delay = app.delay || DELAY;
    this.bib = null;          // promise of {key: entry} for this.bundle
    this.bundle = null;
    this.timer = 0;
    this.hideTimer = 0;
    this.card = h('div', { id: 'cite-card', class: 'gr-pop cite-card', role: 'tooltip', hidden: true });
    this.card.addEventListener('mouseenter', () => clearTimeout(this.hideTimer));
    this.card.addEventListener('mouseleave', () => this.hideSoon());
    document.body.append(this.card);
    const el = app.pdf.el;
    el.addEventListener('mouseover', (ev) => {
      const a = ev.target.closest && ev.target.closest('.linkAnnotation > a');
      const key = a && citeKey(a.getAttribute('href'));
      if (!key) return;
      a.title = '';
      clearTimeout(this.hideTimer);
      if (this.link === a && !this.card.hidden) return;
      clearTimeout(this.timer);
      this.link = a;
      this.timer = setTimeout(() => this.show(key, a), this.delay);
    });
    el.addEventListener('mouseout', (ev) => {
      const a = ev.target.closest && ev.target.closest('.linkAnnotation > a');
      if (!a || a !== this.link || a.contains(ev.relatedTarget)) return;
      clearTimeout(this.timer);
      this.hideSoon();
    });
    el.addEventListener('scroll', () => { if (!this.card.hidden) this.hide(); }, true);
    document.addEventListener('keydown', (ev) => { if (ev.key === 'Escape') this.hide(); });
  }

  entries() {
    const { S, api } = this.app;
    const id = S.manifest && S.manifest.bundle_id;
    if (!this.bib || this.bundle !== id) {
      this.bundle = id;
      this.bib = api(`/api/p/${S.project}/bib`).catch(() => ({}));
    }
    return this.bib;
  }

  async show(key, a) {
    const entry = (await this.entries())[key];
    if (this.link !== a || !a.isConnected || !a.matches(':hover')) return;   // the pointer moved on (or the page scrolled under it)
    this.card.replaceChildren(...this.content(key, entry));
    this.card.hidden = false;
    a.setAttribute('aria-describedby', 'cite-card');
    const r = a.getBoundingClientRect(), w = this.card.offsetWidth, ht = this.card.offsetHeight;
    this.card.style.left = Math.max(4, Math.min(r.left, window.innerWidth - w - 4)) + 'px';
    this.card.style.top = (r.bottom + ht + 6 < window.innerHeight ? r.bottom + 4 : Math.max(4, r.top - ht - 4)) + 'px';
  }

  content(key, e) {
    if (!e) return [h('p', {}, h('code', {}, key)), h('p', { class: 'muted' }, 'Not in the bibliography of this build.')];
    if (e.text) return [h('p', {}, e.text), h('p', { class: 'muted small' }, h('code', {}, key))];
    const authors = e.authors || [];
    const names = authors.length > SHOWN_AUTHORS ? authors.slice(0, SHOWN_AUTHORS - 1).join(', ') + ', et al.' : authors.join(', ');
    const where = [e.venue, e.year].filter(Boolean).join(', ');
    const doi = e.doi ? h('a', { href: 'https://doi.org/' + e.doi, target: '_blank', rel: 'noopener' }, 'doi:' + e.doi)
      : e.url ? h('a', { href: e.url, target: '_blank', rel: 'noopener' }, 'link') : null;
    return [
      h('p', { class: 'cite-title' }, e.title || key),
      names ? h('p', {}, names) : null,
      where ? h('p', { class: 'muted' }, where) : null,
      h('p', { class: 'muted small' }, h('code', {}, key), doi ? ' · ' : '', doi)].filter(Boolean);
  }

  hideSoon() { clearTimeout(this.hideTimer); this.hideTimer = setTimeout(() => this.hide(), 250); }

  hide() {
    clearTimeout(this.timer);
    clearTimeout(this.hideTimer);
    this.card.hidden = true;
    if (this.link) this.link.removeAttribute('aria-describedby');
    this.link = null;
  }
}
